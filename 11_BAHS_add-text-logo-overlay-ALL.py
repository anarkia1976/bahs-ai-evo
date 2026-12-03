import os
import re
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
    NO_MUSIC_TYPES,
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
# Circa 3/4 dell'altezza (1920 * 0.75 = 1440): partendo da 1380 il blocco cade intorno ai 3/4
REEL_WIDTH = 1080
REEL_HEIGHT = 1920
REEL_LOGO_WIDTH = 98
REEL_LOGO_MARGIN_X = 36
REEL_LOGO_MARGIN_Y = 120
REEL_THREE_QUARTER_Y = 1380

# 1.0 = mantiene solo l'eventuale trasparenza nativa del file logo; < 1.0 aggiunge semitrasparenza extra
LOGO_OPACITY = 0.70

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


def _emit_progress(pct: int) -> None:
    clamped = max(0, min(100, int(pct)))
    print(f"[PROGRESS] {clamped}%", flush=True)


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


def parse_video_flags(video_path: Path, tipo_raw: str = "HIGHLIGHTS") -> tuple[bool, bool, str]:
    fade, effect_slug = extract_stage_effect(video_path, default_fade=True)
    if tipo_raw.strip().upper() in NO_MUSIC_TYPES:
        return fade, False, effect_slug
    stem_low = video_path.stem.lower()
    has_music_stage = bool(re.search(r"_with_[a-z0-9_-]+_music(?:_|$)", stem_low))
    return fade, has_music_stage, effect_slug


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
    font_candidates = sorted([
        p for p in extra_dir.iterdir()
        if p.is_file() and p.suffix.lower() in FONT_EXTS and p.stat().st_size > 0
    ])
    return font_candidates[0] if font_candidates else None


def find_extra_assets(extra_dir: Path) -> tuple[Path | None, Path | None, Path | None]:
    logo_path: Path | None = None
    if extra_dir.is_dir():
        preferred_logo = extra_dir / "logo.png"
        if preferred_logo.is_file() and preferred_logo.stat().st_size > 0:
            logo_path = preferred_logo
        else:
            logo_candidates = sorted([
                p for p in extra_dir.iterdir()
                if p.is_file()
                and p.stem.lower() == "logo"
                and p.suffix.lower() in LOGO_EXTS
                and p.stat().st_size > 0
            ])
            if not logo_candidates:
                logo_candidates = sorted([
                    p for p in extra_dir.iterdir()
                    if p.is_file() and p.suffix.lower() in LOGO_EXTS and p.stat().st_size > 0
                ])
            if logo_candidates:
                logo_path = logo_candidates[0]

    fallback_font = find_generic_font(extra_dir)
    font_title_path = find_font_by_stem(extra_dir, "font_title") or fallback_font
    font_sub_title_path = find_font_by_stem(extra_dir, "font_sub_title") or fallback_font
    return logo_path, font_title_path, font_sub_title_path


def resolve_system_fallback_font() -> Path | None:
    if os.name == "nt":
        win_dir = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
        for name in ("arialbd.ttf", "arial.ttf", "segoeui.ttf", "calibrib.ttf", "tahoma.ttf"):
            cand = win_dir / name
            if cand.is_file() and cand.stat().st_size > 0:
                return cand
    else:
        for cand_str in (
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
            "/System/Library/Fonts/Helvetica.ttc",
        ):
            cand = Path(cand_str)
            if cand.is_file() and cand.stat().st_size > 0:
                return cand
    return None


def prepare_runtime_font(
    src_font: Path | None,
    tmp_dir: Path,
    role_prefix: str,
    pid: int,
    logger: logging.Logger,
) -> Path | None:
    selected = src_font if (src_font and src_font.is_file() and src_font.stat().st_size > 0) else resolve_system_fallback_font()
    if not selected:
        return None
    ext = selected.suffix.lower() if selected.suffix else ".ttf"
    staged = tmp_dir / f"{role_prefix}_{pid}{ext}"
    shutil.copy2(selected, staged)
    logger.info(f"[{SCRIPT_NAME}] Font '{role_prefix}' preparato: '{selected}' -> '{staged.name}'")
    return staged


def build_overlay_filter_complex(
    fmt_slug: str,
    top_text: str,
    dynamic_text: str,
    has_logo: bool,
    logo_h: int,
    top_fontfile_escaped: str | None,
    sub_fontfile_escaped: str | None,
    already_normalized: bool,
    duration_sec: float = TEXT_DISPLAY_DURATION_SEC,
    line_color: str = DEFAULT_LINE_COLOR,
    top_font_path: Path | None = None,
    sub_font_path: Path | None = None,
    title_effect: str = DEFAULT_TITLE_EFFECT,
    subtitle_effect: str = DEFAULT_SUBTITLE_EFFECT,
    logo_opacity: float = LOGO_OPACITY,
) -> tuple[str, str]:
    escaped_top = escape_drawtext(top_text.strip())
    escaped_sub = escape_drawtext(dynamic_text.strip())
    ffmpeg_line_col = normalize_ffmpeg_color(line_color)
    title_eff = normalize_text_effect(title_effect, DEFAULT_TITLE_EFFECT)
    sub_eff = normalize_text_effect(subtitle_effect, DEFAULT_SUBTITLE_EFFECT)
    clamped_opacity = max(0.0, min(1.0, float(logo_opacity)))

    trans_time = min(0.8, max(0.25, duration_sec * 0.2))
    hold_end = max(trans_time, duration_sec - trans_time)

    top_font_opt = f":fontfile='{top_fontfile_escaped}'" if top_fontfile_escaped else ""
    sub_font_opt = f":fontfile='{sub_fontfile_escaped}'" if sub_fontfile_escaped else ""

    if fmt_slug == "REEL":
        target_w, target_h = REEL_WIDTH, REEL_HEIGHT
        logo_w = REEL_LOGO_WIDTH
        margin_x = REEL_LOGO_MARGIN_X
        logo_margin_y = REEL_LOGO_MARGIN_Y
        top_fontsize = 58
        sub_fontsize = 42
        line_h = 3
        line_gap_top = 10
        line_gap_sub = 10
        max_line_w = max(240, target_w - (margin_x * 2) - (logo_w + 24 if has_logo else 0))
        line_w, _, _ = compute_dynamic_line_width(
            top_text=top_text,
            dynamic_text=dynamic_text,
            top_font_path=top_font_path,
            sub_font_path=sub_font_path,
            top_fontsize=top_fontsize,
            sub_fontsize=sub_fontsize,
            min_width=240,
            max_width=max_line_w,
            extra_padding=16,
        )
    else:
        target_w, target_h = FHD_WIDTH, FHD_HEIGHT
        logo_w = FHD_LOGO_WIDTH
        margin_x = FHD_LOGO_MARGIN_X
        logo_margin_y = FHD_LOGO_MARGIN_Y
        top_fontsize = 64
        sub_fontsize = 58
        line_h = 4
        line_gap_top = 8
        line_gap_sub = 10
        max_line_w = max(320, target_w - (margin_x * 2) - (logo_w + 28 if has_logo else 0))
        line_w, _, _ = compute_dynamic_line_width(
            top_text=top_text,
            dynamic_text=dynamic_text,
            top_font_path=top_font_path,
            sub_font_path=sub_font_path,
            top_fontsize=top_fontsize,
            sub_fontsize=sub_fontsize,
            min_width=320,
            max_width=max_line_w,
            extra_padding=20,
        )

    filters: list[str] = []

    if already_normalized:
        base_label = "[0:v]"
    else:
        filters.append(
            f"[0:v]scale={target_w}:{target_h}:force_original_aspect_ratio=decrease,"
            f"pad={target_w}:{target_h}:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p[vbase]"
        )
        base_label = "[vbase]"

    if has_logo:
        effective_logo_h = logo_h if logo_h > 0 else logo_w
        logo_x = max(0, target_w - margin_x - logo_w)
        logo_y = max(0, target_h - logo_margin_y - effective_logo_h)
        if clamped_opacity < 1.0:
            filters.append(
                f"[1:v]format=rgba,scale={logo_w}:-1,colorchannelmixer=aa={clamped_opacity:.3f}[logo]"
            )
        else:
            filters.append(f"[1:v]format=rgba,scale={logo_w}:-1[logo]")
        filters.append(f"{base_label}[logo]overlay=x={logo_x}:y={logo_y}:format=auto[v_logo]")
        cur_label = "[v_logo]"
    else:
        cur_label = base_label

    text_x = margin_x

    if fmt_slug == "REEL":
        # Posizionato circa ai 3/4 dell'altezza dello schermo (1920 * 0.75 = 1440)
        top_y = REEL_THREE_QUARTER_Y
        line_y = top_y + top_fontsize + line_gap_top
        sub_y = line_y + line_h + line_gap_sub
    else:
        sub_y = max(logo_margin_y, target_h - logo_margin_y - sub_fontsize)
        line_y = max(logo_margin_y, sub_y - line_gap_sub - line_h)
        top_y = max(logo_margin_y, line_y - line_gap_top - top_fontsize)

    top_start_x = -line_w if title_eff in ("slide_left", "fade_slide_left") else target_w + 40
    top_start_y = -top_fontsize - 20 if title_eff == "slide_down" else target_h + 20
    top_x_expr, top_y_expr, top_alpha = build_motion_expressions(
        effect=title_eff,
        target_x=text_x,
        target_y=top_y,
        start_x=top_start_x,
        start_y=top_start_y,
        trans_time=trans_time,
        hold_end=hold_end,
        duration_sec=duration_sec,
    )

    sub_start_x = -line_w if sub_eff in ("slide_left", "fade_slide_left") else target_w + 40
    sub_start_y = -sub_fontsize - 20 if sub_eff == "slide_down" else target_h + 20
    sub_x_expr, sub_y_expr, sub_alpha = build_motion_expressions(
        effect=sub_eff,
        target_x=text_x,
        target_y=sub_y,
        start_x=sub_start_x,
        start_y=sub_start_y,
        trans_time=trans_time,
        hold_end=hold_end,
        duration_sec=duration_sec,
    )

    filters.append(
        f"{cur_label}drawtext=text='{escaped_top}'{top_font_opt}:fontcolor=white:fontsize={top_fontsize}:"
        f"shadowcolor=black@0.85:shadowx=2:shadowy=2:"
        f"x='{top_x_expr}':y='{top_y_expr}':alpha='{top_alpha}':enable='between(t\\,0\\,{duration_sec})'[v_top]"
    )

    filters.append(
        f"[v_top]drawbox=x={text_x}:y={line_y}:w={line_w}:h={line_h}:color={ffmpeg_line_col}@0.95:t=fill:"
        f"enable='between(t\\,0\\,{duration_sec})'[v_line]"
    )

    filters.append(
        f"[v_line]drawtext=text='{escaped_sub}'{sub_font_opt}:fontcolor=white:fontsize={sub_fontsize}:"
        f"shadowcolor=black@0.85:shadowx=2:shadowy=2:"
        f"x='{sub_x_expr}':y='{sub_y_expr}':alpha='{sub_alpha}':enable='between(t\\,0\\,{duration_sec})'[vout]"
    )

    return ";".join(filters), "[vout]"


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
    if is_non_highlights_mode(tipo_raw):
        candidates: list[Path] = []
        if tipo_raw.strip().upper() not in NO_MUSIC_TYPES:
            music_final = find_stage_candidates(
                [final_dir],
                tipo_slug,
                fmt_slug,
                music=True,
                text=False,
                logo=False,
            )
            candidates.extend(music_final)
        for cand in (
            out_dir / f"{tipo_slug}_{fmt_slug}_merged_orig.mp4",
            out_dir / f"{tipo_slug}_1080P_merged_orig.mp4",
        ):
            if cand.is_file() and cand not in candidates:
                candidates.append(cand)
        if not candidates:
            return None
        if len(candidates) == 1 or auto:
            return candidates[0]
        print("\n--- SELEZIONE VIDEO SORGENTE ---")
        for idx, p in enumerate(candidates, start=1):
            print(f"  {idx}. {p.parent.name}/{p.name}")
        while True:
            sc = input(f"👉 Scegli video (1-{len(candidates)}) [INVIO = 1]: ").strip()
            if sc == "":
                return candidates[0]
            if sc.isdigit() and 1 <= int(sc) <= len(candidates):
                return candidates[int(sc) - 1]
            print(f"{RED}[!] Scelta non valida.{RESET}")

    existing: list[Path] = []
    for music_flag in (True, False):
        found = find_stage_candidates(
            [final_dir, tmp_dir],
            tipo_slug,
            fmt_slug,
            music=music_flag,
            text=False,
            logo=False,
        )
        for p in found:
            if p not in existing:
                existing.append(p)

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


def main() -> None:
    enable_ansi_console()

    parser = argparse.ArgumentParser(description=f"{SCRIPT_NAME} - Overlay dinamico testo e logo su 1080P/REEL")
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

    top_text = (args.tipo or DEFAULT_TOP_TEXT).strip() or DEFAULT_TOP_TEXT
    dynamic_text = (args.sottotitolo or DEFAULT_SUB_TEXT).strip() or DEFAULT_SUB_TEXT
    tipo_slug = sanitize_slug(top_text)
    fmt_slug = normalize_format(args.formato)
    display_sec = max(1.0, float(args.duration))
    line_color = args.line_color or DEFAULT_LINE_COLOR
    title_effect = normalize_text_effect(args.title_effect, DEFAULT_TITLE_EFFECT)
    subtitle_effect = normalize_text_effect(args.subtitle_effect, DEFAULT_SUBTITLE_EFFECT)

    logger.info(
        f"[{SCRIPT_NAME}] Avvio | base_dir='{base_dir}' | top_text='{top_text}' | sottotitolo='{dynamic_text}' | "
        f"formato='{fmt_slug}' | duration={display_sec}s | line_color='{line_color}' | "
        f"title_effect='{title_effect}' | subtitle_effect='{subtitle_effect}'"
    )

    ffmpeg_ok, _ = check_ffmpeg_tools(require_ffprobe=True)
    if not ffmpeg_ok:
        print(f"{RED}[X] [{SCRIPT_NAME}] FFmpeg o FFprobe non trovati nel PATH.{RESET}", file=sys.stderr)
        logger.error(f"[{SCRIPT_NAME}] FFmpeg o FFprobe non trovati nel PATH.")
        sys.exit(1)

    in_video = select_input_video(dirs["out"], dirs["final"], dirs["tmp"], top_text, tipo_slug, fmt_slug, args.auto)
    if not in_video or not in_video.is_file():
        print(f"{RED}[X] [{SCRIPT_NAME}] Nessun video di input compatibile trovato.{RESET}", file=sys.stderr)
        logger.error(f"[{SCRIPT_NAME}] Nessun video di input compatibile trovato per tipo='{tipo_slug}', fmt='{fmt_slug}'.")
        sys.exit(1)

    fade_flag, music_flag, effect_slug = parse_video_flags(in_video, tipo_raw=top_text)
    logo_path, raw_title_font, raw_sub_font = find_extra_assets(dirs["extra"])
    has_logo = logo_path is not None

    stage_name = build_stage_name(
        tipo_slug,
        fmt_slug,
        fade=fade_flag,
        music=music_flag,
        text=True,
        logo=has_logo,
        effect_slug=effect_slug,
    )
    out_file = dirs["final"] / stage_name
    pid = os.getpid()
    tmp_out_file = dirs["tmp"] / f"{Path(stage_name).stem}_{pid}.part.mp4"

    logger.info(
        f"[{SCRIPT_NAME}] Input='{in_video}' | fade={fade_flag} | music={music_flag} | effect='{effect_slug}' | "
        f"logo='{logo_path}' | font_title='{raw_title_font}' | font_sub_title='{raw_sub_font}' | out='{out_file}'"
    )

    azione = gestione_file_esistente(out_file, args.auto, logger)
    if azione == "abort":
        print(f"{YELLOW}[!] [{SCRIPT_NAME}] Elaborazione interrotta dall'utente.{RESET}")
        return
    if azione == "skip":
        _emit_progress(100)
        logger.info(f"[{SCRIPT_NAME}] Completato (SKIP): mantenuto '{out_file}'.")
        return

    runtime_title_font: Path | None = None
    runtime_sub_font: Path | None = None
    try:
        runtime_title_font = prepare_runtime_font(raw_title_font, dirs["tmp"], "font_title", pid, logger)
        runtime_sub_font = prepare_runtime_font(raw_sub_font, dirs["tmp"], "font_sub_title", pid, logger)
        top_font_escaped = escape_drawtext_fontfile(runtime_title_font) if runtime_title_font else None
        sub_font_escaped = escape_drawtext_fontfile(runtime_sub_font) if runtime_sub_font else None

        target_w, target_h = (REEL_WIDTH, REEL_HEIGHT) if fmt_slug == "REEL" else (FHD_WIDTH, FHD_HEIGHT)
        logo_target_w = REEL_LOGO_WIDTH if fmt_slug == "REEL" else FHD_LOGO_WIDTH

        vid_meta = probe_media_dimensions(in_video, is_video=True)
        total_ms = vid_meta["duration_ms"]
        already_norm = is_video_already_normalized(vid_meta, target_w, target_h)
        logo_h = get_scaled_logo_height(logo_path, logo_target_w) if logo_path else 0

        filter_complex, v_out_label = build_overlay_filter_complex(
            fmt_slug=fmt_slug,
            top_text=top_text,
            dynamic_text=dynamic_text,
            has_logo=has_logo,
            logo_h=logo_h,
            top_fontfile_escaped=top_font_escaped,
            sub_fontfile_escaped=sub_font_escaped,
            already_normalized=already_norm,
            duration_sec=display_sec,
            line_color=line_color,
            top_font_path=runtime_title_font,
            sub_font_path=runtime_sub_font,
            title_effect=title_effect,
            subtitle_effect=subtitle_effect,
            logo_opacity=LOGO_OPACITY,
        )

        cmd = ["ffmpeg", "-nostdin", "-loglevel", "error", "-i", str(in_video)]
        if logo_path:
            cmd.extend(["-i", str(logo_path)])

        cmd.extend([
            "-filter_complex", filter_complex,
            "-map", v_out_label,
        ])

        if vid_meta["has_audio"]:
            cmd.extend(["-map", "0:a:0"])
            if vid_meta["audio_codec"] == "aac":
                cmd.extend(["-c:a", "copy"])
            else:
                cmd.extend(["-c:a", "aac", "-b:a", "192k"])
        else:
            cmd.append("-an")

        cmd.extend([
            "-c:v", "libx264",
            "-crf", "18",
            "-preset", res["preset"],
            "-pix_fmt", "yuv420p",
            "-threads", str(res["threads"]),
            "-movflags", "+faststart",
            "-progress", "pipe:1",
            "-nostats",
            "-y",
            str(tmp_out_file),
        ])

        logger.info(
            f"[{SCRIPT_NAME}] Avvio FFmpeg (already_norm={already_norm}, total_ms={total_ms}, "
            f"preset='{res['preset']}', threads={res['threads']}, out='{out_file.name}')"
        )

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

        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
        t_err = threading.Thread(target=_drain, args=(proc.stderr,), daemon=True)
        if proc.stderr:
            t_err.start()

        last_ms = 0
        last_pct = -1
        _emit_progress(0)
        with tqdm(total=max(1, total_ms), desc=f"11 | Overlay {fmt_slug}", unit="ms", unit_scale=True, colour="cyan", ncols=78) as bar:
            if proc.stdout:
                for raw in iter(proc.stdout.readline, ""):
                    line = raw.strip()
                    cur_ms = parse_progress_ms(line)
                    if cur_ms is not None and total_ms > 0:
                        clamped = min(total_ms, cur_ms)
                        if clamped > last_ms:
                            bar.update(clamped - last_ms)
                            last_ms = clamped
                            pct = int(round((last_ms / total_ms) * 100.0))
                            if pct != last_pct:
                                last_pct = pct
                                _emit_progress(pct)
                    elif line == "progress=end" and total_ms > 0 and last_ms < total_ms:
                        bar.update(total_ms - last_ms)
                        last_ms = total_ms
                        if last_pct != 100:
                            last_pct = 100
                            _emit_progress(100)

        rc = proc.wait()
        t_err.join(timeout=5.0)

        if rc != 0 or not tmp_out_file.is_file() or tmp_out_file.stat().st_size == 0:
            err_msg = " ".join(stderr_lines[-8:]) or f"returncode={rc}"
            print(f"\n{RED}[X] [{SCRIPT_NAME}] Errore durante overlay con FFmpeg (log: {log_file.name}).{RESET}", file=sys.stderr)
            logger.error(f"[{SCRIPT_NAME}] Errore FFmpeg (rc={rc}): {err_msg}")
            sys.exit(1)

        if last_pct != 100:
            _emit_progress(100)

        os.replace(tmp_out_file, out_file)
        size_mb = out_file.stat().st_size / (1024 * 1024)
        logger.info(f"[{SCRIPT_NAME}] Completato con successo: '{out_file}' ({size_mb:.2f} MB)")
    finally:
        cleanup_temp_paths([tmp_out_file, runtime_title_font, runtime_sub_font], logger)


if __name__ == "__main__":
    main()