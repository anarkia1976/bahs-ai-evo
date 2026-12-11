import os
import re
import sys
import json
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
    DEFAULT_SUMMARY_TEXT,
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
    copy_file_buffered,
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
FHD_DEFAULT_TOP_FONTSIZE = 80
FHD_DEFAULT_SUB_FONTSIZE = 64
FHD_DEFAULT_SUMMARY_FONTSIZE = 44

# Formato REEL (1080x1920 verticale 9:16)
REEL_WIDTH = 1080
REEL_HEIGHT = 1920
REEL_LOGO_WIDTH = 98
REEL_LOGO_MARGIN_X = 36
REEL_TEXT_MARGIN_X = 84
REEL_LOGO_MARGIN_Y = 120
REEL_THREE_QUARTER_Y = 1380
REEL_DEFAULT_TOP_FONTSIZE = 80
REEL_DEFAULT_SUB_FONTSIZE = 54
REEL_DEFAULT_SUMMARY_FONTSIZE = 38

# 1.0 = mantiene solo l'eventuale trasparenza nativa del file logo; < 1.0 aggiunge semitrasparenza extra
LOGO_OPACITY = 0.70

TEXT_DISPLAY_DURATION_SEC = 15.0
DEFAULT_LINE_COLOR = "#00FF66"
BLOCKS_ANIM_FPS = 30

TEXT_EFFECT_CHOICES = (
    "a_blocchi",
    "fade",
    "fade_slide_left",
    "slide_left",
    "slide_right",
    "slide_up",
    "slide_down",
    "fade_slide_up",
    "static",
)
DEFAULT_TITLE_EFFECT = "a_blocchi"
DEFAULT_SUBTITLE_EFFECT = "a_blocchi"
DEFAULT_SUMMARY_EFFECT = "a_blocchi"


def _emit_progress(pct: int) -> None:
    clamped = max(0, min(100, int(pct)))
    print(f"[PROGRESS] {clamped}%", flush=True)


def normalize_text_effect(raw_effect: str | None, fallback: str) -> str:
    val = (raw_effect or "").strip().lower().replace(" ", "_")
    if val in ("a_blocchi", "blocchi", "block", "blocks_reveal"):
        return "a_blocchi"
    if val in TEXT_EFFECT_CHOICES:
        return val
    return fallback


def resolve_font_sizes(
    fmt_slug: str,
    title_fontsize: int | None = None,
    subtitle_fontsize: int | None = None,
    summary_fontsize: int | None = None,
) -> tuple[int, int, int]:
    if fmt_slug == "REEL":
        default_top = REEL_DEFAULT_TOP_FONTSIZE
        default_sub = REEL_DEFAULT_SUB_FONTSIZE
        default_sum = REEL_DEFAULT_SUMMARY_FONTSIZE
    else:
        default_top = FHD_DEFAULT_TOP_FONTSIZE
        default_sub = FHD_DEFAULT_SUB_FONTSIZE
        default_sum = FHD_DEFAULT_SUMMARY_FONTSIZE

    top_fs = int(title_fontsize) if title_fontsize and int(title_fontsize) > 0 else default_top
    sub_fs = int(subtitle_fontsize) if subtitle_fontsize and int(subtitle_fontsize) > 0 else default_sub
    sum_fs = int(summary_fontsize) if summary_fontsize and int(summary_fontsize) > 0 else default_sum
    return top_fs, sub_fs, sum_fs


def get_text_left_margin(fmt_slug: str) -> int:
    return REEL_TEXT_MARGIN_X if fmt_slug == "REEL" else FHD_LOGO_MARGIN_X


def compute_overlay_vertical_layout(
    fmt_slug: str,
    target_h: int,
    margin_y: int,
    top_fontsize: int,
    sub_fontsize: int,
    sum_fontsize: int,
    line_h: int,
    line_gap_top: int,
    line_gap_sub: int,
    has_summary: bool,
) -> dict[str, int]:
    """
    Calcola la posizione verticale adattiva delle righe (Titolo, Linea, Sottotitolo, Sommario)
    nello scenario 1080P oppure REEL.
    """
    sum_gap = 10 if fmt_slug == "REEL" else 8

    if fmt_slug == "REEL":
        top_y = REEL_THREE_QUARTER_Y
        line_y = top_y + top_fontsize + line_gap_top
        sub_y = line_y + line_h + line_gap_sub
        sum_y = sub_y + sub_fontsize + sum_gap

        if has_summary:
            bottom_limit = target_h - margin_y
            sum_bottom = sum_y + int(round(sum_fontsize * 1.15))
            if sum_bottom > bottom_limit:
                shift_up = sum_bottom - bottom_limit
                top_y = max(margin_y, top_y - shift_up)
                line_y = top_y + top_fontsize + line_gap_top
                sub_y = line_y + line_h + line_gap_sub
                sum_y = sub_y + sub_fontsize + sum_gap
    else:
        if has_summary:
            sum_y = max(margin_y, target_h - margin_y - sum_fontsize)
            sub_y = max(margin_y, sum_y - sum_gap - sub_fontsize)
        else:
            sum_y = max(margin_y, target_h - margin_y - sum_fontsize)
            sub_y = max(margin_y, target_h - margin_y - sub_fontsize)
        line_y = max(margin_y, sub_y - line_gap_sub - line_h)
        top_y = max(margin_y, line_y - line_gap_top - top_fontsize)

    return {
        "top_y": top_y,
        "line_y": line_y,
        "sub_y": sub_y,
        "sum_y": sum_y,
    }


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


def _ease_out_cubic(u: float) -> float:
    x = max(0.0, min(1.0, u))
    inv = 1.0 - x
    return 1.0 - (inv * inv * inv)


def _ease_in_cubic(u: float) -> float:
    x = max(0.0, min(1.0, u))
    return x * x * x


def _load_pil_font(font_path: Path | None, size: int):
    if HAS_PIL and ImageFont is not None and font_path and font_path.is_file():
        try:
            return ImageFont.truetype(str(font_path), size=int(size))
        except Exception:
            pass
    if HAS_PIL and ImageFont is not None:
        return ImageFont.load_default()
    return None


def _draw_text_with_shadow(
    draw,
    pos: tuple[int, int],
    text: str,
    font,
    fill=(255, 255, 255, 255),
    shadow_color=(0, 0, 0, 215),
    shadow_offset=(2, 2),
) -> None:
    x, y = pos
    sx, sy = shadow_offset
    if shadow_color and shadow_color[3] > 0:
        draw.text((x + sx, y + sy), text, font=font, fill=shadow_color)
    draw.text((x, y), text, font=font, fill=fill)


def _render_blocks_reveal_band(
    width: int,
    height: int,
    text_x: int,
    text_y: int,
    text: str,
    font,
    block_w: int,
    block_h: int,
    block_y: int,
    t: float,
    t0: float,
    t_reveal_end: float,
    t_out_start: float,
    t_out_mid: float,
    t_out_end: float,
    fps: int,
    empty_rgba,
    full_mask_l,
    zero_mask_l,
):
    """
    Genera un singolo frame RGBA trasparente per una fascia (titolo, sottotitolo o sommario)
    con animazione 'Blocks Reveal' in stile Canva.
    """
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img, "RGBA")

    box_left = None
    box_right = None
    reveal_frontier_x = float(text_x - 10)

    if t < t0:
        box_left = float(text_x)
        box_right = float(text_x + block_w)
        reveal_frontier_x = float(text_x - 10)
    elif t < t_reveal_end:
        dur = max(1.0 / fps, t_reveal_end - t0)
        p = _ease_out_cubic((t - t0) / dur)
        box_left = float(text_x) + float(block_w) * p
        box_right = float(text_x + block_w)
        reveal_frontier_x = box_left + 8.0
    elif t < t_out_start:
        box_left = None
        box_right = None
        reveal_frontier_x = float(text_x + block_w + 50)
    elif t < t_out_mid:
        dur = max(1.0 / fps, t_out_mid - t_out_start)
        p = _ease_in_cubic((t - t_out_start) / dur)
        box_left = float(text_x)
        box_right = float(text_x) + float(block_w) * p
        reveal_frontier_x = float(text_x + block_w + 50)
    elif t < t_out_end:
        dur = max(1.0 / fps, t_out_end - t_out_mid)
        p = _ease_out_cubic((t - t_out_mid) / dur)
        box_left = float(text_x) + float(block_w) * p
        box_right = float(text_x + block_w)
        reveal_frontier_x = float(text_x + block_w + 50)
    else:
        box_left = None
        box_right = None
        reveal_frontier_x = float(text_x + block_w + 50)

    if t >= t0:
        if t < t_reveal_end:
            txt_layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
            txt_draw = ImageDraw.Draw(txt_layer, "RGBA")
            _draw_text_with_shadow(txt_draw, (text_x, text_y), text, font)
            clip_x = max(text_x, min(width, int(round(reveal_frontier_x))))
            mask = Image.new("L", (width, height), 0)
            mask_draw = ImageDraw.Draw(mask)
            mask_draw.rectangle([0, 0, clip_x, height], fill=255)
            img = Image.alpha_composite(
                img,
                Image.composite(txt_layer, empty_rgba, mask),
            )
            draw = ImageDraw.Draw(img, "RGBA")
        elif t < t_out_mid:
            _draw_text_with_shadow(draw, (text_x, text_y), text, font)
        elif t < t_out_end and box_left is not None:
            txt_layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
            txt_draw = ImageDraw.Draw(txt_layer, "RGBA")
            _draw_text_with_shadow(txt_draw, (text_x, text_y), text, font)
            img = Image.alpha_composite(img, txt_layer)
            draw = ImageDraw.Draw(img, "RGBA")

    if t_out_start <= t < t_out_mid:
        dur = max(1.0 / fps, t_out_mid - t_out_start)
        p = _ease_in_cubic((t - t_out_start) / dur)
        cover_right = int(round(float(text_x) + float(block_w) * p))
        if cover_right > text_x:
            hide_mask = Image.new("L", (width, height), 0)
            hide_draw = ImageDraw.Draw(hide_mask)
            hide_draw.rectangle([text_x, block_y, cover_right, block_y + block_h], fill=255)
            cur_a = img.split()[3]
            new_a = Image.composite(zero_mask_l, cur_a, hide_mask)
            img.putalpha(new_a)
            draw = ImageDraw.Draw(img, "RGBA")

    if box_left is not None and box_right is not None:
        x0 = max(0, min(width, int(round(box_left))))
        x1 = max(0, min(width, int(round(box_right))))
        y0 = max(0, min(height, int(round(block_y))))
        y1 = max(0, min(height, int(round(block_y + block_h))))
        if x1 > x0 and y1 > y0:
            draw.rectangle([x0, y0, x1, y1], fill=(255, 255, 255, 255))

    return img


def generate_blocks_reveal_sequence(
    out_frames_dir: Path,
    width: int,
    height: int,
    duration_sec: float,
    fps: int,
    top_enabled: bool,
    top_text: str,
    top_font_path: Path | None,
    top_fontsize: int,
    top_x: int,
    top_y: int,
    top_block_w: int,
    top_block_h: int,
    top_block_y: int,
    sub_enabled: bool,
    sub_text: str,
    sub_font_path: Path | None,
    sub_fontsize: int,
    sub_x: int,
    sub_y: int,
    sub_block_w: int,
    sub_block_h: int,
    sub_block_y: int,
    sum_enabled: bool,
    sum_text: str,
    sum_font_path: Path | None,
    sum_fontsize: int,
    sum_x: int,
    sum_y: int,
    sum_block_w: int,
    sum_block_h: int,
    sum_block_y: int,
    logger: logging.Logger,
) -> Path | None:
    """
    Genera una sequenza di frame PNG trasparenti (RGBA) con l'animazione 'Blocks Reveal'
    di Canva per titolo, sottotitolo e/o sommario. Restituisce il pattern path `frame_%04d.png`.
    """
    if not HAS_PIL or Image is None or ImageDraw is None:
        logger.warning(f"[{SCRIPT_NAME}] Pillow non disponibile: impossibile generare sequenza a_blocchi.")
        return None

    out_frames_dir.mkdir(parents=True, exist_ok=True)
    num_frames = max(1, int(round(duration_sec * fps)))
    inv_fps = 1.0 / float(fps)

    trans_time = min(0.85, max(0.30, duration_sec * 0.22))
    hold_end = max(trans_time + 0.10, duration_sec - trans_time)

    top_font = _load_pil_font(top_font_path, top_fontsize) if top_enabled else None
    sub_font = _load_pil_font(sub_font_path, sub_fontsize) if sub_enabled else None
    sum_font = _load_pil_font(sum_font_path, sum_fontsize) if sum_enabled else None

    t0_top = 0.0
    t_rev_top = t0_top + max(0.22, trans_time * 0.70)
    t_out_s_top = max(t_rev_top + 0.05, hold_end)
    t_out_m_top = min(duration_sec, t_out_s_top + max(0.20, trans_time * 0.55))
    t_out_e_top = min(duration_sec, t_out_m_top + max(0.18, trans_time * 0.45))

    t0_sub = 0.14 if top_enabled else 0.0
    t_rev_sub = min(duration_sec, t0_sub + max(0.24, trans_time * 0.75))
    t_out_s_sub = max(t_rev_sub + 0.05, hold_end + 0.08)
    t_out_m_sub = min(duration_sec, t_out_s_sub + max(0.22, trans_time * 0.55))
    t_out_e_sub = min(duration_sec, t_out_m_sub + max(0.18, trans_time * 0.45))

    t0_sum = (t0_sub + 0.14) if sub_enabled else (0.14 if top_enabled else 0.0)
    t_rev_sum = min(duration_sec, t0_sum + max(0.24, trans_time * 0.75))
    t_out_s_sum = max(t_rev_sum + 0.05, hold_end + 0.14)
    t_out_m_sum = min(duration_sec, t_out_s_sum + max(0.22, trans_time * 0.55))
    t_out_e_sum = min(duration_sec, t_out_m_sum + max(0.18, trans_time * 0.45))

    empty_rgba = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    full_mask_l = Image.new("L", (width, height), 255)
    zero_mask_l = Image.new("L", (width, height), 0)

    for idx in range(num_frames):
        t = idx * inv_fps
        frame = Image.new("RGBA", (width, height), (0, 0, 0, 0))

        if top_enabled:
            top_layer = _render_blocks_reveal_band(
                width=width,
                height=height,
                text_x=top_x,
                text_y=top_y,
                text=top_text,
                font=top_font,
                block_w=top_block_w,
                block_h=top_block_h,
                block_y=top_block_y,
                t=t,
                t0=t0_top,
                t_reveal_end=t_rev_top,
                t_out_start=t_out_s_top,
                t_out_mid=t_out_m_top,
                t_out_end=t_out_e_top,
                fps=fps,
                empty_rgba=empty_rgba,
                full_mask_l=full_mask_l,
                zero_mask_l=zero_mask_l,
            )
            frame = Image.alpha_composite(frame, top_layer)

        if sub_enabled:
            sub_layer = _render_blocks_reveal_band(
                width=width,
                height=height,
                text_x=sub_x,
                text_y=sub_y,
                text=sub_text,
                font=sub_font,
                block_w=sub_block_w,
                block_h=sub_block_h,
                block_y=sub_block_y,
                t=t,
                t0=t0_sub,
                t_reveal_end=t_rev_sub,
                t_out_start=t_out_s_sub,
                t_out_mid=t_out_m_sub,
                t_out_end=t_out_e_sub,
                fps=fps,
                empty_rgba=empty_rgba,
                full_mask_l=full_mask_l,
                zero_mask_l=zero_mask_l,
            )
            frame = Image.alpha_composite(frame, sub_layer)

        if sum_enabled:
            sum_layer = _render_blocks_reveal_band(
                width=width,
                height=height,
                text_x=sum_x,
                text_y=sum_y,
                text=sum_text,
                font=sum_font,
                block_w=sum_block_w,
                block_h=sum_block_h,
                block_y=sum_block_y,
                t=t,
                t0=t0_sum,
                t_reveal_end=t_rev_sum,
                t_out_start=t_out_s_sum,
                t_out_mid=t_out_m_sum,
                t_out_end=t_out_e_sum,
                fps=fps,
                empty_rgba=empty_rgba,
                full_mask_l=full_mask_l,
                zero_mask_l=zero_mask_l,
            )
            frame = Image.alpha_composite(frame, sum_layer)

        frame_path = out_frames_dir / f"frame_{idx:04d}.png"
        frame.save(frame_path, format="PNG", compress_level=1)

    logger.info(
        f"[{SCRIPT_NAME}] Sequenza Pillow 'a_blocchi' generata: {num_frames} frame ({fps} fps) in '{out_frames_dir}'"
    )
    return out_frames_dir / "frame_%04d.png"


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
    summary_text: str,
    top_font_path: Path | None,
    sub_font_path: Path | None,
    sum_font_path: Path | None,
    top_fontsize: int,
    sub_fontsize: int,
    sum_fontsize: int,
    min_width: int,
    max_width: int,
    extra_padding: int,
) -> tuple[int, int, int, int]:
    top_w = measure_text_width_px(top_text, top_font_path, top_fontsize)
    sub_w = measure_text_width_px(dynamic_text, sub_font_path, sub_fontsize)
    sum_w = measure_text_width_px(summary_text, sum_font_path, sum_fontsize)
    longest_text_w = max(top_w, sub_w, sum_w)
    raw_line_w = longest_text_w + max(0, int(extra_padding))
    clamped_w = max(int(min_width), min(int(max_width), raw_line_w))
    if clamped_w % 2 != 0:
        clamped_w += 1
    return clamped_w, top_w, sub_w, sum_w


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
            parts = val.split(":")
            if len(parts) == 3:
                try:
                    h, m, s = parts
                    return int(round((float(h) * 3600.0 + float(m) * 60.0 + float(s)) * 1000.0))
                except ValueError:
                    return None
    return None


def find_font_by_stem(extra_dir: Path, stem_target: str) -> Path | None:
    if not extra_dir.is_dir():
        return None
    stem_low = stem_target.strip().lower()
    matches: list[Path] = []
    for p in extra_dir.iterdir():
        if p.stem.lower() != stem_low or p.suffix.lower() not in FONT_EXTS:
            continue
        try:
            if p.is_file() and p.stat().st_size > 0:
                matches.append(p)
        except OSError:
            continue
    matches.sort()
    return matches[0] if matches else None


def find_generic_font(extra_dir: Path) -> Path | None:
    if not extra_dir.is_dir():
        return None
    preferred_font = extra_dir / "font.ttf"
    try:
        if preferred_font.is_file() and preferred_font.stat().st_size > 0:
            return preferred_font
    except OSError:
        pass
    font_candidates: list[Path] = []
    for p in extra_dir.iterdir():
        if p.suffix.lower() not in FONT_EXTS:
            continue
        try:
            if p.is_file() and p.stat().st_size > 0:
                font_candidates.append(p)
        except OSError:
            continue
    font_candidates.sort()
    return font_candidates[0] if font_candidates else None


def find_extra_assets(extra_dir: Path) -> tuple[Path | None, Path | None, Path | None, Path | None]:
    logo_path: Path | None = None
    if extra_dir.is_dir():
        preferred_logo = extra_dir / "logo.png"
        try:
            if preferred_logo.is_file() and preferred_logo.stat().st_size > 0:
                logo_path = preferred_logo
        except OSError:
            pass

        if logo_path is None:
            exact_logos: list[Path] = []
            fallback_logos: list[Path] = []
            for p in extra_dir.iterdir():
                if p.suffix.lower() not in LOGO_EXTS:
                    continue
                try:
                    if not p.is_file() or p.stat().st_size <= 0:
                        continue
                except OSError:
                    continue
                if p.stem.lower() == "logo":
                    exact_logos.append(p)
                else:
                    fallback_logos.append(p)
            exact_logos.sort()
            fallback_logos.sort()
            if exact_logos:
                logo_path = exact_logos[0]
            elif fallback_logos:
                logo_path = fallback_logos[0]

    fallback_font = find_generic_font(extra_dir)
    font_title_path = find_font_by_stem(extra_dir, "font_title") or fallback_font
    font_sub_title_path = find_font_by_stem(extra_dir, "font_sub_title") or fallback_font
    font_summary_path = find_font_by_stem(extra_dir, "font_summary") or fallback_font
    return logo_path, font_title_path, font_sub_title_path, font_summary_path


def resolve_system_fallback_font() -> Path | None:
    if os.name == "nt":
        win_dir = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
        for name in ("arialbd.ttf", "arial.ttf", "segoeui.ttf", "calibrib.ttf", "tahoma.ttf"):
            cand = win_dir / name
            try:
                if cand.is_file() and cand.stat().st_size > 0:
                    return cand
            except OSError:
                continue
    else:
        for cand_str in (
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
            "/System/Library/Fonts/Helvetica.ttc",
        ):
            cand = Path(cand_str)
            try:
                if cand.is_file() and cand.stat().st_size > 0:
                    return cand
            except OSError:
                continue
    return None


def prepare_runtime_font(
    src_font: Path | None,
    tmp_dir: Path,
    role_prefix: str,
    pid: int,
    logger: logging.Logger,
) -> Path | None:
    selected = src_font if (src_font and src_font.is_file()) else resolve_system_fallback_font()
    if not selected:
        return None
    ext = selected.suffix.lower() if selected.suffix else ".ttf"
    staged = tmp_dir / f"{role_prefix}_{pid}{ext}"
    copy_file_buffered(selected, staged)
    logger.info(f"[{SCRIPT_NAME}] Font '{role_prefix}' preparato: '{selected}' -> '{staged.name}'")
    return staged


def build_overlay_filter_complex(
    fmt_slug: str,
    top_text: str,
    dynamic_text: str,
    summary_text: str,
    has_logo: bool,
    logo_h: int,
    top_fontfile_escaped: str | None,
    sub_fontfile_escaped: str | None,
    sum_fontfile_escaped: str | None,
    already_normalized: bool,
    duration_sec: float = TEXT_DISPLAY_DURATION_SEC,
    line_color: str = DEFAULT_LINE_COLOR,
    top_font_path: Path | None = None,
    sub_font_path: Path | None = None,
    sum_font_path: Path | None = None,
    title_effect: str = DEFAULT_TITLE_EFFECT,
    subtitle_effect: str = DEFAULT_SUBTITLE_EFFECT,
    summary_effect: str = DEFAULT_SUMMARY_EFFECT,
    top_fontsize: int | None = None,
    sub_fontsize: int | None = None,
    sum_fontsize: int | None = None,
    logo_opacity: float = LOGO_OPACITY,
    pil_anim_input_idx: int | None = None,
    pil_anim_duration_sec: float = 0.0,
    skip_top_drawtext: bool = False,
    skip_sub_drawtext: bool = False,
    skip_sum_drawtext: bool = False,
) -> tuple[str, str]:
    clean_sum = summary_text.strip()
    has_summary = bool(clean_sum)

    escaped_top = escape_drawtext(top_text.strip())
    escaped_sub = escape_drawtext(dynamic_text.strip())
    escaped_sum = escape_drawtext(clean_sum)
    ffmpeg_line_col = normalize_ffmpeg_color(line_color)
    title_eff = normalize_text_effect(title_effect, DEFAULT_TITLE_EFFECT)
    sub_eff = normalize_text_effect(subtitle_effect, DEFAULT_SUBTITLE_EFFECT)
    sum_eff = normalize_text_effect(summary_effect, DEFAULT_SUMMARY_EFFECT)
    clamped_opacity = max(0.0, min(1.0, float(logo_opacity)))

    trans_time = min(0.8, max(0.25, duration_sec * 0.2))
    hold_end = max(trans_time, duration_sec - trans_time)

    top_font_opt = f":fontfile='{top_fontfile_escaped}'" if top_fontfile_escaped else ""
    sub_font_opt = f":fontfile='{sub_fontfile_escaped}'" if sub_fontfile_escaped else ""
    sum_font_opt = f":fontfile='{sum_fontfile_escaped}'" if sum_fontfile_escaped else ""

    eff_top_fs, eff_sub_fs, eff_sum_fs = resolve_font_sizes(
        fmt_slug, top_fontsize, sub_fontsize, sum_fontsize
    )
    text_x = get_text_left_margin(fmt_slug)
    right_margin = REEL_LOGO_MARGIN_X if fmt_slug == "REEL" else FHD_LOGO_MARGIN_X

    if fmt_slug == "REEL":
        target_w, target_h = REEL_WIDTH, REEL_HEIGHT
        logo_w = REEL_LOGO_WIDTH
        logo_margin_y = REEL_LOGO_MARGIN_Y
        line_h = 3
        line_gap_top = 10
        line_gap_sub = 10
        max_line_w = max(240, target_w - text_x - right_margin - (logo_w + 24 if has_logo else 0))
        line_w, _, _, _ = compute_dynamic_line_width(
            top_text=top_text,
            dynamic_text=dynamic_text,
            summary_text=clean_sum,
            top_font_path=top_font_path,
            sub_font_path=sub_font_path,
            sum_font_path=sum_font_path,
            top_fontsize=eff_top_fs,
            sub_fontsize=eff_sub_fs,
            sum_fontsize=eff_sum_fs,
            min_width=240,
            max_width=max_line_w,
            extra_padding=16,
        )
    else:
        target_w, target_h = FHD_WIDTH, FHD_HEIGHT
        logo_w = FHD_LOGO_WIDTH
        logo_margin_y = FHD_LOGO_MARGIN_Y
        line_h = 4
        line_gap_top = 8
        line_gap_sub = 10
        max_line_w = max(320, target_w - text_x - right_margin - (logo_w + 28 if has_logo else 0))
        line_w, _, _, _ = compute_dynamic_line_width(
            top_text=top_text,
            dynamic_text=dynamic_text,
            summary_text=clean_sum,
            top_font_path=top_font_path,
            sub_font_path=sub_font_path,
            sum_font_path=sum_font_path,
            top_fontsize=eff_top_fs,
            sub_fontsize=eff_sub_fs,
            sum_fontsize=eff_sum_fs,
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
        logo_x = max(0, target_w - right_margin - logo_w)
        logo_y = max(0, target_h - logo_margin_y - effective_logo_h)
        logo_in_idx = 1
        if clamped_opacity < 1.0:
            filters.append(
                f"[{logo_in_idx}:v]format=rgba,scale={logo_w}:-1,colorchannelmixer=aa={clamped_opacity:.3f}[logo]"
            )
        else:
            filters.append(f"[{logo_in_idx}:v]format=rgba,scale={logo_w}:-1[logo]")
        filters.append(f"{base_label}[logo]overlay=x={logo_x}:y={logo_y}:format=auto[v_logo]")
        cur_label = "[v_logo]"
    else:
        cur_label = base_label

    layout_y = compute_overlay_vertical_layout(
        fmt_slug=fmt_slug,
        target_h=target_h,
        margin_y=logo_margin_y,
        top_fontsize=eff_top_fs,
        sub_fontsize=eff_sub_fs,
        sum_fontsize=eff_sum_fs,
        line_h=line_h,
        line_gap_top=line_gap_top,
        line_gap_sub=line_gap_sub,
        has_summary=has_summary,
    )
    top_y = layout_y["top_y"]
    line_y = layout_y["line_y"]
    sub_y = layout_y["sub_y"]
    sum_y = layout_y["sum_y"]

    top_start_x = -line_w if title_eff in ("slide_left", "fade_slide_left") else target_w + 40
    top_start_y = -eff_top_fs - 20 if title_eff == "slide_down" else target_h + 20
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
    sub_start_y = -eff_sub_fs - 20 if sub_eff == "slide_down" else target_h + 20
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

    sum_start_x = -line_w if sum_eff in ("slide_left", "fade_slide_left") else target_w + 40
    sum_start_y = -eff_sum_fs - 20 if sum_eff == "slide_down" else target_h + 20
    sum_x_expr, sum_y_expr, sum_alpha = build_motion_expressions(
        effect=sum_eff,
        target_x=text_x,
        target_y=sum_y,
        start_x=sum_start_x,
        start_y=sum_start_y,
        trans_time=trans_time,
        hold_end=hold_end,
        duration_sec=duration_sec,
    )

    if not skip_top_drawtext:
        filters.append(
            f"{cur_label}drawtext=text='{escaped_top}'{top_font_opt}:fontcolor=white:fontsize={eff_top_fs}:"
            f"shadowcolor=black@0.85:shadowx=2:shadowy=2:"
            f"x='{top_x_expr}':y='{top_y_expr}':alpha='{top_alpha}':enable='between(t\\,0\\,{duration_sec})'[v_top]"
        )
        cur_label = "[v_top]"

    filters.append(
        f"{cur_label}drawbox=x={text_x}:y={line_y}:w={line_w}:h={line_h}:color={ffmpeg_line_col}@0.95:t=fill:"
        f"enable='between(t\\,0\\,{duration_sec})'[v_line]"
    )
    cur_label = "[v_line]"

    if not skip_sub_drawtext:
        filters.append(
            f"{cur_label}drawtext=text='{escaped_sub}'{sub_font_opt}:fontcolor=white:fontsize={eff_sub_fs}:"
            f"shadowcolor=black@0.85:shadowx=2:shadowy=2:"
            f"x='{sub_x_expr}':y='{sub_y_expr}':alpha='{sub_alpha}':enable='between(t\\,0\\,{duration_sec})'[v_sub]"
        )
        cur_label = "[v_sub]"

    if has_summary and not skip_sum_drawtext:
        filters.append(
            f"{cur_label}drawtext=text='{escaped_sum}'{sum_font_opt}:fontcolor=white:fontsize={eff_sum_fs}:"
            f"shadowcolor=black@0.85:shadowx=2:shadowy=2:"
            f"x='{sum_x_expr}':y='{sum_y_expr}':alpha='{sum_alpha}':enable='between(t\\,0\\,{duration_sec})'[v_sum]"
        )
        cur_label = "[v_sum]"

    if pil_anim_input_idx is not None and pil_anim_duration_sec > 0:
        filters.append(
            f"[{pil_anim_input_idx}:v]format=rgba,setpts=PTS-STARTPTS[pil_anim]"
        )
        filters.append(
            f"{cur_label}[pil_anim]overlay=x=0:y=0:format=auto:enable='between(t\\,0\\,{pil_anim_duration_sec})'[vout]"
        )
        cur_label = "[vout]"

    filters.append(f"{cur_label}null[vfinal]")
    return ";".join(filters), "[vfinal]"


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


def _append_unique_paths(target: list[Path], items: list[Path], seen: set[Path]) -> None:
    for p in items:
        try:
            rp = p.resolve()
        except OSError:
            rp = p
        if rp not in seen:
            seen.add(rp)
            target.append(p)


def select_input_video(
    out_dir: Path,
    final_dir: Path,
    tmp_dir: Path,
    tipo_raw: str,
    tipo_slug: str,
    fmt_slug: str,
    auto: bool,
) -> Path | None:
    candidates: list[Path] = []
    seen: set[Path] = set()

    if is_non_highlights_mode(tipo_raw):
        if tipo_raw.strip().upper() not in NO_MUSIC_TYPES:
            music_final = find_stage_candidates(
                [final_dir],
                tipo_slug,
                fmt_slug,
                music=True,
                text=False,
                logo=False,
            )
            _append_unique_paths(candidates, music_final, seen)
        for cand in (
            out_dir / f"{tipo_slug}_{fmt_slug}_merged_orig.mp4",
            out_dir / f"{tipo_slug}_1080P_merged_orig.mp4",
        ):
            try:
                if cand.is_file() and cand.stat().st_size > 0:
                    _append_unique_paths(candidates, [cand], seen)
            except OSError:
                continue
    else:
        for music_flag in (True, False):
            found = find_stage_candidates(
                [final_dir, tmp_dir],
                tipo_slug,
                fmt_slug,
                music=music_flag,
                text=False,
                logo=False,
            )
            _append_unique_paths(candidates, found, seen)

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


def main() -> None:
    enable_ansi_console()

    parser = argparse.ArgumentParser(description=f"{SCRIPT_NAME} - Overlay dinamico testo e logo su 1080P/REEL")
    parser.add_argument("--base-dir", default=".")
    parser.add_argument("--tipo", default=DEFAULT_TOP_TEXT)
    parser.add_argument("--sottotitolo", default=DEFAULT_SUB_TEXT)
    parser.add_argument("--sommario", default=DEFAULT_SUMMARY_TEXT)
    parser.add_argument("--formato", default="1080P")
    parser.add_argument("--duration", type=float, default=TEXT_DISPLAY_DURATION_SEC)
    parser.add_argument("--line-color", default=DEFAULT_LINE_COLOR)
    parser.add_argument("--title-effect", default=DEFAULT_TITLE_EFFECT, choices=TEXT_EFFECT_CHOICES)
    parser.add_argument("--subtitle-effect", default=DEFAULT_SUBTITLE_EFFECT, choices=TEXT_EFFECT_CHOICES)
    parser.add_argument("--summary-effect", default=DEFAULT_SUMMARY_EFFECT, choices=TEXT_EFFECT_CHOICES)
    parser.add_argument("--title-fontsize", type=int, default=0)
    parser.add_argument("--subtitle-fontsize", type=int, default=0)
    parser.add_argument("--summary-fontsize", type=int, default=0)
    parser.add_argument("--auto", action="store_true")
    args = parser.parse_args()

    base_dir = Path(args.base_dir).resolve()
    dirs = ensure_project_dirs(base_dir)
    logger, log_file = setup_step_logger(dirs["log"], SCRIPT_NAME)
    res = compute_system_resources()

    top_text = (args.tipo or DEFAULT_TOP_TEXT).strip() or DEFAULT_TOP_TEXT
    dynamic_text = (args.sottotitolo or DEFAULT_SUB_TEXT).strip() or DEFAULT_SUB_TEXT
    summary_text = (args.sommario or "").strip()
    has_summary = bool(summary_text)
    tipo_slug = sanitize_slug(top_text)
    fmt_slug = normalize_format(args.formato)
    display_sec = max(1.0, float(args.duration))
    line_color = args.line_color or DEFAULT_LINE_COLOR
    title_effect = normalize_text_effect(args.title_effect, DEFAULT_TITLE_EFFECT)
    subtitle_effect = normalize_text_effect(args.subtitle_effect, DEFAULT_SUBTITLE_EFFECT)
    summary_effect = normalize_text_effect(args.summary_effect, DEFAULT_SUMMARY_EFFECT)
    top_fontsize, sub_fontsize, sum_fontsize = resolve_font_sizes(
        fmt_slug,
        title_fontsize=args.title_fontsize,
        subtitle_fontsize=args.subtitle_fontsize,
        summary_fontsize=args.summary_fontsize,
    )

    logger.info(
        f"[{SCRIPT_NAME}] Avvio | base_dir='{base_dir}' | top_text='{top_text}' | sottotitolo='{dynamic_text}' | "
        f"sommario='{summary_text}' | formato='{fmt_slug}' | duration={display_sec}s | line_color='{line_color}' | "
        f"title_effect='{title_effect}' | subtitle_effect='{subtitle_effect}' | summary_effect='{summary_effect}' | "
        f"title_fontsize={top_fontsize} | subtitle_fontsize={sub_fontsize} | summary_fontsize={sum_fontsize}"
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
    logo_path, raw_title_font, raw_sub_font, raw_sum_font = find_extra_assets(dirs["extra"])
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
    pil_frames_dir = dirs["tmp"] / f"pil_blocks_{pid}"

    logger.info(
        f"[{SCRIPT_NAME}] Input='{in_video}' | fade={fade_flag} | music={music_flag} | effect='{effect_slug}' | "
        f"logo='{logo_path}' | font_title='{raw_title_font}' | font_sub_title='{raw_sub_font}' | "
        f"font_summary='{raw_sum_font}' | out='{out_file}'"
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
    runtime_sum_font: Path | None = None
    proc = None
    t_err = None
    try:
        runtime_title_font = prepare_runtime_font(raw_title_font, dirs["tmp"], "font_title", pid, logger)
        runtime_sub_font = prepare_runtime_font(raw_sub_font, dirs["tmp"], "font_sub_title", pid, logger)
        runtime_sum_font = prepare_runtime_font(raw_sum_font, dirs["tmp"], "font_summary", pid, logger) if has_summary else None
        top_font_escaped = escape_drawtext_fontfile(runtime_title_font) if runtime_title_font else None
        sub_font_escaped = escape_drawtext_fontfile(runtime_sub_font) if runtime_sub_font else None
        sum_font_escaped = escape_drawtext_fontfile(runtime_sum_font) if runtime_sum_font else None

        target_w, target_h = (REEL_WIDTH, REEL_HEIGHT) if fmt_slug == "REEL" else (FHD_WIDTH, FHD_HEIGHT)
        logo_target_w = REEL_LOGO_WIDTH if fmt_slug == "REEL" else FHD_LOGO_WIDTH

        vid_meta = probe_media_dimensions(in_video, is_video=True)
        total_ms = vid_meta["duration_ms"]
        already_norm = is_video_already_normalized(vid_meta, target_w, target_h)
        logo_h = get_scaled_logo_height(logo_path, logo_target_w) if logo_path else 0
        text_x = get_text_left_margin(fmt_slug)
        right_margin = REEL_LOGO_MARGIN_X if fmt_slug == "REEL" else FHD_LOGO_MARGIN_X

        if fmt_slug == "REEL":
            logo_margin_y = REEL_LOGO_MARGIN_Y
            logo_w = REEL_LOGO_WIDTH
            line_h = 3
            line_gap_top = 10
            line_gap_sub = 10
            max_line_w = max(240, target_w - text_x - right_margin - (logo_w + 24 if has_logo else 0))
            line_w, top_measured_w, sub_measured_w, sum_measured_w = compute_dynamic_line_width(
                top_text=top_text,
                dynamic_text=dynamic_text,
                summary_text=summary_text,
                top_font_path=runtime_title_font,
                sub_font_path=runtime_sub_font,
                sum_font_path=runtime_sum_font,
                top_fontsize=top_fontsize,
                sub_fontsize=sub_fontsize,
                sum_fontsize=sum_fontsize,
                min_width=240,
                max_width=max_line_w,
                extra_padding=16,
            )
        else:
            logo_margin_y = FHD_LOGO_MARGIN_Y
            logo_w = FHD_LOGO_WIDTH
            line_h = 4
            line_gap_top = 8
            line_gap_sub = 10
            max_line_w = max(320, target_w - text_x - right_margin - (logo_w + 28 if has_logo else 0))
            line_w, top_measured_w, sub_measured_w, sum_measured_w = compute_dynamic_line_width(
                top_text=top_text,
                dynamic_text=dynamic_text,
                summary_text=summary_text,
                top_font_path=runtime_title_font,
                sub_font_path=runtime_sub_font,
                sum_font_path=runtime_sum_font,
                top_fontsize=top_fontsize,
                sub_fontsize=sub_fontsize,
                sum_fontsize=sum_fontsize,
                min_width=320,
                max_width=max_line_w,
                extra_padding=20,
            )

        layout_y = compute_overlay_vertical_layout(
            fmt_slug=fmt_slug,
            target_h=target_h,
            margin_y=logo_margin_y,
            top_fontsize=top_fontsize,
            sub_fontsize=sub_fontsize,
            sum_fontsize=sum_fontsize,
            line_h=line_h,
            line_gap_top=line_gap_top,
            line_gap_sub=line_gap_sub,
            has_summary=has_summary,
        )
        top_y = layout_y["top_y"]
        line_y = layout_y["line_y"]
        sub_y = layout_y["sub_y"]
        sum_y = layout_y["sum_y"]

        use_pil_top = (title_effect == "a_blocchi")
        use_pil_sub = (subtitle_effect == "a_blocchi")
        use_pil_sum = has_summary and (summary_effect == "a_blocchi")
        pil_pattern: Path | None = None

        if use_pil_top or use_pil_sub or use_pil_sum:
            top_block_w = max(180, min(max_line_w, top_measured_w + 28))
            top_block_h = top_fontsize + 12
            top_block_y = max(0, top_y - 4)

            sub_block_w = max(200, min(max_line_w, sub_measured_w + 28))
            sub_block_h = int(round(sub_fontsize * 1.45)) if has_summary else int(round(sub_fontsize * 2.15))
            sub_block_y = max(0, sub_y - 4)

            sum_block_w = max(180, min(max_line_w, sum_measured_w + 28))
            sum_block_h = int(round(sum_fontsize * 1.45))
            sum_block_y = max(0, sum_y - 4)

            pil_pattern = generate_blocks_reveal_sequence(
                out_frames_dir=pil_frames_dir,
                width=target_w,
                height=target_h,
                duration_sec=display_sec,
                fps=BLOCKS_ANIM_FPS,
                top_enabled=use_pil_top,
                top_text=top_text,
                top_font_path=runtime_title_font,
                top_fontsize=top_fontsize,
                top_x=text_x,
                top_y=top_y,
                top_block_w=top_block_w,
                top_block_h=top_block_h,
                top_block_y=top_block_y,
                sub_enabled=use_pil_sub,
                sub_text=dynamic_text,
                sub_font_path=runtime_sub_font,
                sub_fontsize=sub_fontsize,
                sub_x=text_x,
                sub_y=sub_y,
                sub_block_w=sub_block_w,
                sub_block_h=sub_block_h,
                sub_block_y=sub_block_y,
                sum_enabled=use_pil_sum,
                sum_text=summary_text,
                sum_font_path=runtime_sum_font,
                sum_fontsize=sum_fontsize,
                sum_x=text_x,
                sum_y=sum_y,
                sum_block_w=sum_block_w,
                sum_block_h=sum_block_h,
                sum_block_y=sum_block_y,
                logger=logger,
            )
            if pil_pattern is None:
                use_pil_top = False
                use_pil_sub = False
                use_pil_sum = False

        filter_complex, v_out_label = build_overlay_filter_complex(
            fmt_slug=fmt_slug,
            top_text=top_text,
            dynamic_text=dynamic_text,
            summary_text=summary_text,
            has_logo=has_logo,
            logo_h=logo_h,
            top_fontfile_escaped=top_font_escaped,
            sub_fontfile_escaped=sub_font_escaped,
            sum_fontfile_escaped=sum_font_escaped,
            already_normalized=already_norm,
            duration_sec=display_sec,
            line_color=line_color,
            top_font_path=runtime_title_font,
            sub_font_path=runtime_sub_font,
            sum_font_path=runtime_sum_font,
            title_effect=title_effect,
            subtitle_effect=subtitle_effect,
            summary_effect=summary_effect,
            top_fontsize=top_fontsize,
            sub_fontsize=sub_fontsize,
            sum_fontsize=sum_fontsize,
            logo_opacity=LOGO_OPACITY,
            pil_anim_input_idx=(2 if has_logo else 1) if pil_pattern else None,
            pil_anim_duration_sec=display_sec if pil_pattern else 0.0,
            skip_top_drawtext=use_pil_top,
            skip_sub_drawtext=use_pil_sub,
            skip_sum_drawtext=use_pil_sum,
        )

        cmd = ["ffmpeg", "-nostdin", "-loglevel", "error", "-i", str(in_video)]
        if logo_path:
            cmd.extend(["-i", str(logo_path)])
        if pil_pattern:
            cmd.extend(["-framerate", str(BLOCKS_ANIM_FPS), "-i", str(pil_pattern)])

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
        inv_total_ms = (100.0 / total_ms) if total_ms > 0 else 0.0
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
                            pct = int(round(last_ms * inv_total_ms))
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
        if t_err is not None:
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
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
                proc.wait(timeout=5.0)
            except Exception:
                pass
        if proc is not None and proc.stdout is not None:
            try:
                proc.stdout.close()
            except Exception:
                pass
        if t_err is not None and t_err.is_alive():
            t_err.join(timeout=2.0)
        cleanup_temp_paths([tmp_out_file, runtime_title_font, runtime_sub_font, runtime_sum_font, pil_frames_dir], logger)


if __name__ == "__main__":
    main()