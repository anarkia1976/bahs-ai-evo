import os
import sys
import json
import shutil
import logging
import argparse
import threading
import subprocess
from pathlib import Path
from tqdm import tqdm

try:
    from PIL import Image, ImageDraw, ImageFont
    HAS_PIL = True
except ImportError:
    Image = None
    ImageDraw = None
    ImageFont = None
    HAS_PIL = False

from bahs_core import (
    BOLD,
    DEFAULT_SUB_TEXT,
    DEFAULT_TOP_TEXT,
    FONT_EXTS,
    LOGO_EXTS,
    RED,
    RESET,
    YELLOW,
    build_stage_name,
    check_ffmpeg_tools,
    cleanup_temp_paths,
    compute_system_resources,
    enable_ansi_console,
    ensure_project_dirs,
    extract_stage_effect,
    find_stage_candidates,
    normalize_format,
    sanitize_slug,
    setup_step_logger,
)

SCRIPT_NAME = "11_BAHS_add-text-logo-overlay-ALL"

# Formato 1080P (1920x1080)
FHD_WIDTH = 1920
FHD_HEIGHT = 1080
FHD_LOGO_WIDTH = 125
FHD_LOGO_MARGIN_X = 40
FHD_LOGO_MARGIN_Y = 36

# Formato REEL (1080x1920 verticale 9:16)
REEL_WIDTH = 1080
REEL_HEIGHT = 1920
REEL_LOGO_WIDTH = 98
REEL_LOGO_MARGIN_X = 36
REEL_LOGO_MARGIN_Y = 48

TEXT_DISPLAY_DURATION_SEC = 15.0
DEFAULT_LINE_COLOR = "#00FF66"

TEXT_EFFECT_CHOICES = (
    "fade",
    "fade_slide_left",
    "slide_left",
    "slide_right",
    "slide_up",
    "slide_down",
    "fade_slide_up",
    "static",
)
DEFAULT_TITLE_EFFECT = "fade"
DEFAULT_SUBTITLE_EFFECT = "fade_slide_left"


def normalize_text_effect(raw_effect: str | None, fallback: str) -> str:
    val = (raw_effect or "").strip().lower()
    if val in TEXT_EFFECT_CHOICES:
        return val
    return fallback


def build_motion_expressions(
    effect: str,
    target_x: int | str,
    target_y: int | str,
    start_x: int,
    start_y: int,
    trans_time: float,
    hold_end: float,
    duration_sec: float,
) -> tuple[str, str, str]:
    """Restituisce (x_expr, y_expr, alpha_expr) escapati per filter_complex FFmpeg."""
    eff = normalize_text_effect(effect, "fade")

    ease_in = f"sin((t/{trans_time})*1.570796)"
    ease_out = f"sin(((t-{hold_end})/{trans_time})*1.570796)"

    alpha_fade = (
        f"if(lt(t\\,{trans_time})\\,t/{trans_time}\\,"
        f"if(lt(t\\,{hold_end})\\,1\\,"
        f"max(0\\,({duration_sec}-t)/{trans_time})))"
    )
    alpha_solid = f"if(between(t\\,0\\,{duration_sec})\\,1\\,0)"

    if eff == "static":
        return str(target_x), str(target_y), alpha_solid

    if eff == "fade":
        return str(target_x), str(target_y), alpha_fade

    if eff in ("slide_left", "slide_right", "fade_slide_left"):
        x_expr = (
            f"if(lt(t\\,{trans_time})\\,"
            f"{start_x}+({target_x}-({start_x}))*{ease_in}\\,"
            f"if(lt(t\\,{hold_end})\\,"
            f"{target_x}\\,"
            f"{target_x}+({start_x}-{target_x})*{ease_out}))"
        )
        a_expr = alpha_fade if eff == "fade_slide_left" else alpha_solid
        return x_expr, str(target_y), a_expr

    if eff in ("slide_up", "slide_down", "fade_slide_up"):
        y_expr = (
            f"if(lt(t\\,{trans_time})\\,"
            f"{start_y}+({target_y}-({start_y}))*{ease_in}\\,"
            f"if(lt(t\\,{hold_end})\\,"
            f"{target_y}\\,"
            f"{target_y}+({start_y}-{target_y})*{ease_out}))"
        )
        a_expr = alpha_fade if eff == "fade_slide_up" else alpha_solid
        return str(target_x), y_expr, a_expr

    return str(target_x), str(target_y), alpha_fade


def normalize_ffmpeg_color(raw_color: str, fallback: str = DEFAULT_LINE_COLOR) -> str:
    val = (raw_color or "").strip()
    if val.lower().startswith("0x") and len(val) == 8:
        hex_part = val[2:]
        if all(c in "0123456789abcdefABCDEF" for c in hex_part):
            return f"0x{hex_part.upper()}"
    if val.startswith("#") and len(val) == 7:
        hex_part = val[1:]
        if all(c in "0123456789abcdefABCDEF" for c in hex_part):
            return f"0x{hex_part.upper()}"
    fb = fallback.lstrip("#")
    return f"0x{fb.upper()}"


def is_non_highlights_mode(tipo_raw: str) -> bool:
    return tipo_raw.strip().upper() != "HIGHLIGHTS"


def parse_video_flags(video_path: Path) -> tuple[bool, bool, str]:
    fade, effect_slug = extract_stage_effect(video_path, default_fade=True)
    has_music = "_music" in video_path.name.lower()
    return fade, has_music, effect_slug


def escape_drawtext(text: str) -> str:
    escaped = text.replace("\\", "\\\\")
    escaped = escaped.replace(":", "\\:")
    escaped = escaped.replace("'", "’")
    escaped = escaped.replace("%", "\\%")
    return escaped


def escape_drawtext_fontfile(font_path: Path) -> str:
    posix_path = font_path.resolve().as_posix()
    return posix_path.replace(":", "\\:").replace("'", "\\'")


def probe_media_dimensions(media_path: Path, is_video: bool = True) -> dict:
    info = {
        "duration_ms": 0,
        "width": 0,
        "height": 0,
        "pix_fmt": "",
        "sar": "",
        "has_audio": False,
        "audio_codec": "",
    }
    entries = (
        "format=duration:stream=codec_type,codec_name,width,height,pix_fmt,sample_aspect_ratio"
        if is_video
        else "stream=codec_type,width,height"
    )
    cmd = ["ffprobe", "-v", "error", "-show_entries", entries, "-of", "json", str(media_path)]
    res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if res.returncode != 0 or not res.stdout.strip():
        return info

    try:
        data = json.loads(res.stdout)
    except json.JSONDecodeError:
        return info

    if is_video:
        fmt = data.get("format") or {}
        try:
            info["duration_ms"] = max(0, int(round(float(fmt.get("duration", 0)) * 1000.0)))
        except (TypeError, ValueError):
            info["duration_ms"] = 0

    for stream in data.get("streams") or []:
        ctype = stream.get("codec_type")
        if ctype == "video" and info["width"] == 0:
            info["width"] = int(stream.get("width") or 0)
            info["height"] = int(stream.get("height") or 0)
            info["pix_fmt"] = str(stream.get("pix_fmt") or "")
            info["sar"] = str(stream.get("sample_aspect_ratio") or "")
        elif ctype == "audio" and not info["has_audio"]:
            info["has_audio"] = True
            info["audio_codec"] = str(stream.get("codec_name") or "").lower()

    return info


def get_scaled_logo_height(logo_path: Path, target_w: int) -> int:
    meta = probe_media_dimensions(logo_path, is_video=False)
    orig_w, orig_h = meta["width"], meta["height"]
    if orig_w > 0 and orig_h > 0:
        scaled_h = max(2, int(round((orig_h * target_w) / orig_w)))
        if scaled_h % 2 != 0:
            scaled_h += 1
        return scaled_h
    return target_w


def measure_text_width_px(text: str, font_path: Path | None, font_size: int) -> int:
    clean_text = text.strip()
    if not clean_text:
        return 0

    if HAS_PIL and ImageFont is not None and font_path and font_path.is_file():
        try:
            pil_font = ImageFont.truetype(str(font_path), size=int(font_size))
            if Image is not None and ImageDraw is not None:
                dummy_img = Image.new("L", (16, 16), 0)
                draw = ImageDraw.Draw(dummy_img)
                bbox = draw.textbbox((0, 0), clean_text, font=pil_font)
                measured = int(round(bbox[2] - bbox[0]))
            else:
                bbox = pil_font.getbbox(clean_text)
                measured = int(round(bbox[2] - bbox[0]))
            if measured > 0:
                return measured + 6
        except Exception:
            pass

    return int(round(len(clean_text) * font_size * 0.58)) + 6


def compute_dynamic_line_width(
    top_text: str,
    dynamic_text: str,
    top_font_path: Path | None,
    sub_font_path: Path | None,
    top_fontsize: int,
    sub_fontsize: int,
    min_width: int,
    max_width: int,
    extra_padding: int,
) -> tuple[int, int, int]:
    top_w = measure_text_width_px(top_text, top_font_path, top_fontsize)
    sub_w = measure_text_width_px(dynamic_text, sub_font_path, sub_fontsize)
    longest_text_w = max(top_w, sub_w)
    raw_line_w = longest_text_w + max(0, int(extra_padding))
    clamped_w = max(int(min_width), min(int(max_width), raw_line_w))
    if clamped_w % 2 != 0:
        clamped_w += 1
    return clamped_w, top_w, sub_w


def is_video_already_normalized(vid_info: dict, target_w: int, target_h: int) -> bool:
    return (
        vid_info["width"] == target_w
        and vid_info["height"] == target_h
        and vid_info["pix_fmt"] == "yuv420p"
        and vid_info["sar"] in ("", "0:1", "1:1")
    )


def parse_progress_ms(line: str) -> int | None:
    if line.startswith("out_time_us=") or line.startswith("out_time_ms="):
        v = line.split("=", 1)[1].strip()
        if v.lstrip("-").isdigit():
            return max(0, int(v) // 1000)
    elif line.startswith("out_time="):
        val = line.split("=", 1)[1].strip()
        if val and val != "N/A":
            try:
                h, m, s = val.split(":")
                return int(round((float(h) * 3600.0 + float(m) * 60.0 + float(s)) * 1000.0))
            except ValueError:
                return None
    return None


def find_font_by_stem(extra_dir: Path, stem_target: str) -> Path | None:
    if not extra_dir.is_dir():
        return None
    stem_low = stem_target.strip().lower()
    matches = sorted([
        p for p in extra_dir.iterdir()
        if p.is_file()
        and p.stem.lower() == stem_low
        and p.suffix.lower() in FONT_EXTS
        and p.stat().st_size > 0
    ])
    return matches[0] if matches else None


def find_generic_font(extra_dir: Path) -> Path | None:
    if not extra_dir.is_dir():
        return None
    preferred_font = extra_dir / "font.ttf"
    if preferred_font.is_file() and preferred_font.stat().st_size > 0:
        return preferred_font
    font_files = sorted([
        f for f in extra_dir.iterdir()
        if f.is_file() and f.suffix.lower() in FONT_EXTS and f.stat().st_size > 0
    ])
    return font_files[0] if font_files else None


def resolve_font_for_role(extra_dir: Path, role_stem: str) -> Path | None:
    dedicated = find_font_by_stem(extra_dir, role_stem)
    if dedicated is not None:
        return dedicated
    return find_generic_font(extra_dir)


def attendi_font_in_cartella_extra(
    extra_dir: Path,
    logger: logging.Logger,
    required: bool = True,
) -> tuple[Path | None, Path | None]:
    while True:
        title_font = resolve_font_for_role(extra_dir, "font_title")
        sub_font = resolve_font_for_role(extra_dir, "font_sub_title")

        if title_font is not None or sub_font is not None:
            return title_font or sub_font, sub_font or title_font

        if not required:
            return None, None

        logger.warning(
            f"[{SCRIPT_NAME}] Nessun font ('font_title.*', 'font_sub_title.*' o 'font.ttf') trovato in 'EXTRA/'."
        )
        print(
            f"\n{RED}{BOLD}[X] [{SCRIPT_NAME}] Nessun file font trovato nella cartella 'EXTRA/'.{RESET}",
            file=sys.stderr,
        )
        print(
            f"{YELLOW}[!] Inserisci 'font_title.ttf' / 'font_sub_title.ttf' (oppure 'font.ttf') nella cartella 'EXTRA/' prima di proseguire.{RESET}"
        )
        sc = input("\n👉 Premi [INVIO] per riavviare lo script (oppure '0' per uscire): ").strip().lower()
        if sc in ("0", "q", "quit", "exit"):
            print(f"{YELLOW}[!] [{SCRIPT_NAME}] Elaborazione interrotta dall'utente.{RESET}")
            logger.info(f"[{SCRIPT_NAME}] Uscita richiesta dall'utente per mancanza font in EXTRA/.")
            sys.exit(1)

        script_file = str(Path(__file__).resolve())
        os.execv(sys.executable, [sys.executable, script_file] + sys.argv[1:])


def find_logo(extra_dir: Path) -> Path | None:
    logos = sorted([
        p for p in extra_dir.iterdir()
        if p.is_file() and p.stem.lower() == "logo" and p.suffix.lower() in LOGO_EXTS and p.stat().st_size > 0
    ])
    return logos[0] if logos else None


def attendi_logo_in_cartella_extra(extra_dir: Path, logger: logging.Logger) -> Path:
    avvisato_log = False
    while True:
        logo_path = find_logo(extra_dir)
        if logo_path:
            return logo_path

        if not avvisato_log:
            logger.warning(f"[{SCRIPT_NAME}] Nessun file 'logo.*' trovato in 'EXTRA/' ({', '.join(LOGO_EXTS)}).")
            avvisato_log = True

        print(
            f"\n{RED}{BOLD}[X] [{SCRIPT_NAME}] Nessun file 'logo.*' trovato nella cartella 'EXTRA/' ({', '.join(LOGO_EXTS)}).{RESET}",
            file=sys.stderr,
        )
        print(f"{YELLOW}[!] Inserisci un file 'logo.*' nella cartella 'EXTRA/' prima di proseguire.{RESET}")
        sc = input("\n👉 Premi [INVIO] per riavviare lo script (oppure '0' per uscire): ").strip().lower()
        if sc in ("0", "q", "quit", "exit"):
            print(f"{YELLOW}[!] [{SCRIPT_NAME}] Elaborazione interrotta dall'utente.{RESET}")
            logger.info(f"[{SCRIPT_NAME}] Uscita richiesta dall'utente per mancanza logo in EXTRA/.")
            sys.exit(1)

        script_file = str(Path(__file__).resolve())
        os.execv(sys.executable, [sys.executable, script_file] + sys.argv[1:])


def gestione_file_esistente(out_file: Path, auto: bool, logger: logging.Logger) -> str:
    if not out_file.is_file() or out_file.stat().st_size == 0:
        return "overwrite"
    size_mb = out_file.stat().st_size / (1024 * 1024)
    logger.warning(f"[{SCRIPT_NAME}] File già esistente: '{out_file}' ({size_mb:.1f} MB)")
    if auto:
        logger.info(f"[{SCRIPT_NAME}] Modalità AUTO: file esistente mantenuto, step saltato.")
        return "skip"
    print(f"\n{YELLOW}[!] ATTENZIONE: File esistente: 'FINAL/{out_file.name}' ({size_mb:.1f} MB){RESET}")
    print("   1. Sovrascrivi e rigenera")
    print("   2. Salta (mantieni file esistente)")
    print("   3. Interrompi script")
    while True:
        sc = input("👉 Scelta [INVIO = 2 Salta]: ").strip()
        if sc in ("", "2"):
            logger.info(f"[{SCRIPT_NAME}] Scelta utente: mantieni file esistente.")
            return "skip"
        if sc == "1":
            logger.info(f"[{SCRIPT_NAME}] Scelta utente: sovrascrivi file esistente.")
            return "overwrite"
        if sc == "3":
            logger.info(f"[{SCRIPT_NAME}] Scelta utente: interrompi script.")
            return "abort"
        print(f"{RED}[!] Scelta non valida.{RESET}")


def select_input_video(
    out_dir: Path,
    final_dir: Path,
    tmp_dir: Path,
    tipo_raw: str,
    tipo_slug: str,
    fmt_slug: str,
    auto: bool,
) -> Path | None:
    existing = find_stage_candidates(
        [tmp_dir, final_dir],
        tipo_slug,
        fmt_slug,
        music=None,
        text=False,
        logo=False,
    )
    if is_non_highlights_mode(tipo_raw):
        merged_orig = out_dir / f"{tipo_slug}_1080P_merged_orig.mp4"
        if merged_orig.is_file() and merged_orig.resolve() not in {p.resolve() for p in existing}:
            existing.append(merged_orig)

    if not existing:
        return None
    if len(existing) == 1 or auto:
        return existing[0]

    print("\n--- SELEZIONE VIDEO SORGENTE ---")
    for idx, p in enumerate(existing, start=1):
        print(f"  {idx}. {p.parent.name}/{p.name}")
    while True:
        sc = input(f"👉 Scegli video (1-{len(existing)}) [INVIO = 1]: ").strip()
        if sc == "":
            return existing[0]
        if sc.isdigit() and 1 <= int(sc) <= len(existing):
            return existing[int(sc) - 1]
        print(f"{RED}[!] Scelta non valida.{RESET}")


def append_audio_output_args(cmd: list[str], vid_info: dict) -> None:
    if not vid_info["has_audio"]:
        return
    if vid_info["audio_codec"] == "aac":
        cmd.extend(["-map", "0:a?", "-c:a", "copy"])
    else:
        cmd.extend(["-map", "0:a?", "-c:a", "aac", "-b:a", "192k"])


def _font_clause_for(font_file: Path | None) -> str:
    if font_file and font_file.is_file():
        return f"fontfile='{escape_drawtext_fontfile(font_file)}':"
    return ""


def _slide_start_x(effect: str, base_x: int, frame_w: int, text_w: int, default_left_x: int) -> int:
    eff = normalize_text_effect(effect, "fade")
    if eff == "slide_right":
        return frame_w + max(80, text_w + 60)
    if eff in ("slide_left", "fade_slide_left"):
        return min(default_left_x, -(max(200, text_w + 80)))
    return base_x


def _slide_start_y(effect: str, base_y: int, frame_h: int, font_size: int) -> int:
    eff = normalize_text_effect(effect, "fade")
    if eff in ("slide_up", "fade_slide_up"):
        return frame_h + max(80, font_size * 2)
    if eff == "slide_down":
        return -(max(120, font_size * 2))
    return base_y


def build_combined_cmd(
    fmt_slug: str,
    in_video: Path,
    logo_path: Path,
    tmp_out_file: Path,
    tmp_title_font: Path | None,
    tmp_subtitle_font: Path | None,
    top_text: str,
    dynamic_text: str,
    line_color_hex: str,
    title_effect: str,
    subtitle_effect: str,
    duration_sec: float,
    vid_info: dict,
    res: dict,
    logger: logging.Logger,
) -> list[str]:
    title_font_clause = _font_clause_for(tmp_title_font)
    subtitle_font_clause = _font_clause_for(tmp_subtitle_font)
    ffmpeg_line_color = normalize_ffmpeg_color(line_color_hex)
    eff_title = normalize_text_effect(title_effect, DEFAULT_TITLE_EFFECT)
    eff_sub = normalize_text_effect(subtitle_effect, DEFAULT_SUBTITLE_EFFECT)

    safe_top_text = escape_drawtext(top_text)
    safe_dynamic_text = escape_drawtext(dynamic_text)

    trans_time = min(1.5 if fmt_slug == "1080P" else 1.2, duration_sec / 3.0)
    hold_end = max(trans_time, duration_sec - trans_time)

    if fmt_slug == "REEL":
        tw, th = REEL_WIDTH, REEL_HEIGHT
        lw = REEL_LOGO_WIDTH if REEL_LOGO_WIDTH % 2 == 0 else REEL_LOGO_WIDTH + 1
        mx, my = REEL_LOGO_MARGIN_X, REEL_LOGO_MARGIN_Y
        base_x = 48
        line_height = 5
        line_y = 1380
        base_y = line_y - 70
        dynamic_y = line_y + 22
        top_fontsize = 58
        sub_fontsize = 42
        max_line_w = REEL_WIDTH - (base_x * 2)
        line_width, top_w_px, sub_w_px = compute_dynamic_line_width(
            top_text=top_text,
            dynamic_text=dynamic_text,
            top_font_path=tmp_title_font,
            sub_font_path=tmp_subtitle_font,
            top_fontsize=top_fontsize,
            sub_fontsize=sub_fontsize,
            min_width=220,
            max_width=max_line_w,
            extra_padding=28,
        )
        default_left_x = -1120
        border_color = "black@0.85"
        pad_extra = ":color=black,setsar=1"
        extra_mux_args = ["-movflags", "+faststart"]
    else:
        tw, th = FHD_WIDTH, FHD_HEIGHT
        lw = FHD_LOGO_WIDTH if FHD_LOGO_WIDTH % 2 == 0 else FHD_LOGO_WIDTH + 1
        mx, my = FHD_LOGO_MARGIN_X, FHD_LOGO_MARGIN_Y
        logo_scaled_h = get_scaled_logo_height(logo_path, lw)
        logo_top_y = FHD_HEIGHT - FHD_LOGO_MARGIN_Y - logo_scaled_h
        logo_center_y = int(round(logo_top_y + (logo_scaled_h / 2.0)))
        base_x = 60
        line_height = 4
        line_y = logo_center_y - (line_height // 2)
        base_y = line_y - 72
        dynamic_y = line_y + 24
        top_fontsize = 64
        sub_fontsize = 58
        max_line_w = FHD_WIDTH - base_x - (lw + mx + 40)
        line_width, top_w_px, sub_w_px = compute_dynamic_line_width(
            top_text=top_text,
            dynamic_text=dynamic_text,
            top_font_path=tmp_title_font,
            sub_font_path=tmp_subtitle_font,
            top_fontsize=top_fontsize,
            sub_fontsize=sub_fontsize,
            min_width=260,
            max_width=max_line_w,
            extra_padding=36,
        )
        default_left_x = -1600
        border_color = "black"
        pad_extra = ""
        extra_mux_args = []

    target_x = base_x
    skip_scale = is_video_already_normalized(vid_info, tw, th)

    top_start_x = _slide_start_x(eff_title, base_x, tw, top_w_px, default_left_x)
    top_start_y = _slide_start_y(eff_title, base_y, th, top_fontsize)
    top_x_expr, top_y_expr, top_alpha_expr = build_motion_expressions(
        effect=eff_title,
        target_x=target_x,
        target_y=base_y,
        start_x=top_start_x,
        start_y=top_start_y,
        trans_time=trans_time,
        hold_end=hold_end,
        duration_sec=duration_sec,
    )

    sub_start_x = _slide_start_x(eff_sub, base_x, tw, sub_w_px, default_left_x)
    sub_start_y = _slide_start_y(eff_sub, dynamic_y, th, sub_fontsize)
    sub_x_expr, sub_y_expr, sub_alpha_expr = build_motion_expressions(
        effect=eff_sub,
        target_x=target_x,
        target_y=dynamic_y,
        start_x=sub_start_x,
        start_y=sub_start_y,
        trans_time=trans_time,
        hold_end=hold_end,
        duration_sec=duration_sec,
    )

    logger.info(
        f"[{SCRIPT_NAME}] Singolo passaggio {fmt_slug} | skip_scale={skip_scale} | "
        f"title_font='{tmp_title_font.name if tmp_title_font else 'default'}' ({eff_title}) | "
        f"sub_font='{tmp_subtitle_font.name if tmp_subtitle_font else 'default'}' ({eff_sub}) | "
        f"top_w={top_w_px}px, sub_w={sub_w_px}px, line_width={line_width}px, line_color={ffmpeg_line_color} | "
        f"line_y={line_y}, base_y={base_y}, dynamic_y={dynamic_y} | "
        f"logo_size={lw}px, margin=({mx},{my}) | audio_codec='{vid_info['audio_codec']}' | end_sec={duration_sec}"
    )

    if skip_scale:
        norm_stage = "[0:v]null[v_norm];"
    else:
        norm_stage = (
            f"[0:v]scale={tw}:{th}:force_original_aspect_ratio=decrease,"
            f"pad={tw}:{th}:(ow-iw)/2:(oh-ih)/2{pad_extra},format=yuv420p[v_norm];"
        )

    filter_complex = (
        f"{norm_stage}"
        f"[v_norm]drawtext={title_font_clause}text='{safe_top_text}':"
        f"fontcolor=white:fontsize={top_fontsize}:borderw=3:bordercolor={border_color}:"
        f"x='{top_x_expr}':y='{top_y_expr}':alpha='{top_alpha_expr}':"
        f"enable='between(t,0,{duration_sec})'[txt_top];"
        f"[txt_top]drawbox=x={base_x}:y={line_y}:w={line_width}:h={line_height}:color={ffmpeg_line_color}:t=fill:"
        f"enable='between(t,0,{duration_sec})'[line_sep];"
        f"[line_sep]drawtext={subtitle_font_clause}text='{safe_dynamic_text}':"
        f"fontcolor=white:fontsize={sub_fontsize}:borderw=3:bordercolor={border_color}:"
        f"x='{sub_x_expr}':y='{sub_y_expr}':alpha='{sub_alpha_expr}':"
        f"enable='between(t,0,{duration_sec})'[v_text];"
        f"[1:v]scale={lw}:-2:flags=lanczos,format=rgba,colorchannelmixer=aa=0.75[logo_s];"
        f"[v_text][logo_s]overlay=x=W-w-{mx}:y=H-h-{my}:format=auto:shortest=1[v_final]"
    )

    cmd = [
        "ffmpeg",
        "-loglevel", "error",
        "-i", str(in_video),
        "-loop", "1",
        "-i", str(logo_path),
        "-filter_complex", filter_complex,
        "-map", "[v_final]",
    ]
    append_audio_output_args(cmd, vid_info)
    cmd.extend([
        "-c:v", "libx264",
        "-preset", res["preset"],
        "-crf", "18",
        "-pix_fmt", "yuv420p",
        *extra_mux_args,
        "-threads", str(res["threads"]),
        "-progress", "pipe:1",
        "-nostats",
        "-y",
        str(tmp_out_file),
    ])
    return cmd


def _copy_font_to_tmp(src_font: Path | None, tmp_dir: Path, prefix: str, pid: int, logger: logging.Logger) -> Path | None:
    if not src_font or not src_font.is_file():
        return None
    ext = src_font.suffix.lower() if src_font.suffix.lower() in FONT_EXTS else ".ttf"
    tmp_path = tmp_dir / f"{prefix}_{pid}{ext}"
    shutil.copy2(src_font, tmp_path)
    logger.info(f"[{SCRIPT_NAME}] Copiato '{src_font.name}' in TMP come '{tmp_path.name}'.")
    return tmp_path


def main() -> None:
    enable_ansi_console()

    parser = argparse.ArgumentParser(description=f"{SCRIPT_NAME} - Sovraimpressione testo e logo in singolo passaggio")
    parser.add_argument("--base-dir", default=".")
    parser.add_argument("--tipo", default=DEFAULT_TOP_TEXT)
    parser.add_argument("--sottotitolo", default=DEFAULT_SUB_TEXT)
    parser.add_argument("--formato", default="1080P")
    parser.add_argument("--duration", type=float, default=TEXT_DISPLAY_DURATION_SEC)
    parser.add_argument("--line-color", default=DEFAULT_LINE_COLOR)
    parser.add_argument("--title-effect", default=DEFAULT_TITLE_EFFECT, choices=TEXT_EFFECT_CHOICES)
    parser.add_argument("--subtitle-effect", default=DEFAULT_SUBTITLE_EFFECT, choices=TEXT_EFFECT_CHOICES)
    parser.add_argument("--auto", action="store_true")
    args = parser.parse_args()

    base_dir = Path(args.base_dir).resolve()
    dirs = ensure_project_dirs(base_dir)
    logger, log_file = setup_step_logger(dirs["log"], SCRIPT_NAME)
    res = compute_system_resources()

    fmt_slug = normalize_format(args.formato)
    tipo_slug = sanitize_slug(args.tipo)
    pid = os.getpid()

    logger.info(
        f"[{SCRIPT_NAME}] Avvio | base_dir='{base_dir}' | tipo='{args.tipo}' | "
        f"sottotitolo='{args.sottotitolo}' | formato='{fmt_slug}' | duration={args.duration} | "
        f"line_color='{args.line_color}' | title_effect='{args.title_effect}' | "
        f"subtitle_effect='{args.subtitle_effect}' | auto={args.auto} | risorse={res}"
    )

    ffmpeg_ok, _ = check_ffmpeg_tools(require_ffprobe=True)
    if not ffmpeg_ok:
        print(f"{RED}[X] [{SCRIPT_NAME}] FFmpeg o FFprobe non trovati nel PATH.{RESET}", file=sys.stderr)
        logger.error(f"[{SCRIPT_NAME}] FFmpeg o FFprobe non trovati nel PATH.")
        sys.exit(1)

    title_font_path, subtitle_font_path = attendi_font_in_cartella_extra(
        dirs["extra"], logger, required=(fmt_slug == "1080P")
    )
    logo_path = attendi_logo_in_cartella_extra(dirs["extra"], logger)
    logger.info(
        f"[{SCRIPT_NAME}] Font titolo='{title_font_path or 'default'}' | "
        f"Font sottotitolo='{subtitle_font_path or 'default'}' | Logo='{logo_path}'"
    )

    in_video = select_input_video(dirs["out"], dirs["final"], dirs["tmp"], args.tipo, tipo_slug, fmt_slug, args.auto)
    if not in_video or not in_video.is_file():
        print(f"{RED}[X] [{SCRIPT_NAME}] Nessun video {fmt_slug} di input trovato in 'FINAL/', 'TMP/' o 'OUT/'.{RESET}", file=sys.stderr)
        logger.error(f"[{SCRIPT_NAME}] Nessun video {fmt_slug} di input trovato.")
        sys.exit(1)

    fade_flag, has_music_flag, effect_slug = parse_video_flags(in_video)
    stage_name = build_stage_name(
        tipo_slug,
        fmt_slug,
        fade=fade_flag,
        music=has_music_flag,
        text=True,
        logo=True,
        effect_slug=effect_slug,
    )
    out_file = dirs["final"] / stage_name
    tmp_out_file = dirs["tmp"] / f"{Path(stage_name).stem}_{pid}.part.mp4"

    logger.info(
        f"[{SCRIPT_NAME}] Video input='{in_video}' | fade={fade_flag} | effect='{effect_slug}' | "
        f"music={has_music_flag} | out_file='{out_file}'"
    )

    azione = gestione_file_esistente(out_file, args.auto, logger)
    if azione == "abort":
        print(f"{YELLOW}[!] [{SCRIPT_NAME}] Elaborazione interrotta dall'utente.{RESET}")
        return
    if azione == "skip":
        logger.info(f"[{SCRIPT_NAME}] Completato (SKIP): mantenuto '{out_file}'.")
        return

    top_text = args.tipo.strip() or DEFAULT_TOP_TEXT
    dynamic_text = args.sottotitolo.strip() or DEFAULT_SUB_TEXT

    if not args.auto and fmt_slug == "REEL":
        raw_top = input(f"🔝 Prima riga overlay [INVIO = {top_text}]: ").strip()
        if raw_top:
            top_text = raw_top
        raw_sub = input(f"📝 Seconda riga overlay [INVIO = {dynamic_text}]: ").strip()
        if raw_sub:
            dynamic_text = raw_sub

    tmp_title_font = _copy_font_to_tmp(title_font_path, dirs["tmp"], "font_title", pid, logger)
    tmp_subtitle_font = _copy_font_to_tmp(subtitle_font_path, dirs["tmp"], "font_sub_title", pid, logger)

    vid_info = probe_media_dimensions(in_video, is_video=True)
    total_ms = vid_info["duration_ms"]
    overlay_end_sec = float(args.duration) if args.duration and args.duration > 0 else TEXT_DISPLAY_DURATION_SEC

    cmd = build_combined_cmd(
        fmt_slug=fmt_slug,
        in_video=in_video,
        logo_path=logo_path,
        tmp_out_file=tmp_out_file,
        tmp_title_font=tmp_title_font,
        tmp_subtitle_font=tmp_subtitle_font,
        top_text=top_text,
        dynamic_text=dynamic_text,
        line_color_hex=args.line_color,
        title_effect=args.title_effect,
        subtitle_effect=args.subtitle_effect,
        duration_sec=overlay_end_sec,
        vid_info=vid_info,
        res=res,
        logger=logger,
    )
    bar_col = "cyan" if fmt_slug == "REEL" else "green"
    logger.info(f"[{SCRIPT_NAME}] Esecuzione FFmpeg singolo passaggio (durata_video_ms={total_ms}): {cmd}")

    stderr_lines: list[str] = []

    def _drain(pipe):
        try:
            for l in iter(pipe.readline, ""):
                if l:
                    stderr_lines.append(l.rstrip())
        finally:
            try:
                pipe.close()
            except Exception:
                pass

    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
        t_err = threading.Thread(target=_drain, args=(proc.stderr,), daemon=True)
        if proc.stderr:
            t_err.start()

        last_ms = 0
        with tqdm(total=max(1, total_ms), desc=f"11 | Testo+Logo {fmt_slug}", unit="ms", unit_scale=True, colour=bar_col, ncols=78) as bar:
            if proc.stdout:
                for raw in iter(proc.stdout.readline, ""):
                    line = raw.strip()
                    cur_ms = parse_progress_ms(line)
                    if cur_ms is not None and total_ms > 0:
                        clamped = min(total_ms, cur_ms)
                        if clamped > last_ms:
                            bar.update(clamped - last_ms)
                            last_ms = clamped
                    elif line == "progress=end" and total_ms > 0 and last_ms < total_ms:
                        bar.update(total_ms - last_ms)
                        last_ms = total_ms

        rc = proc.wait()
        t_err.join(timeout=5.0)

        if rc != 0 or not tmp_out_file.is_file() or tmp_out_file.stat().st_size == 0:
            err_msg = " ".join(stderr_lines[-8:]) or f"returncode={rc}"
            print(f"\n{RED}[X] [{SCRIPT_NAME}] Errore durante overlay testo+logo ({fmt_slug}) con FFmpeg (log: {log_file.name}).{RESET}", file=sys.stderr)
            logger.error(f"[{SCRIPT_NAME}] Errore FFmpeg (rc={rc}): {err_msg}")
            sys.exit(1)

        os.replace(tmp_out_file, out_file)
        size_mb = out_file.stat().st_size / (1024 * 1024)
        logger.info(f"[{SCRIPT_NAME}] Completato con successo: '{out_file}' ({size_mb:.2f} MB)")
    finally:
        cleanup_temp_paths(
            [p for p in (tmp_title_font, tmp_subtitle_font, tmp_out_file) if p is not None],
            logger,
        )


if __name__ == "__main__":
    main()