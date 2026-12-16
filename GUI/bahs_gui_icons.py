import math
import os
from pathlib import Path
import tkinter as tk

try:
    from PIL import Image, ImageDraw, ImageEnhance, ImageFont, ImageTk
    HAS_PIL = True
except ImportError:
    Image = None
    ImageDraw = None
    ImageEnhance = None
    ImageFont = None
    ImageTk = None
    HAS_PIL = False

from bahs_gui_preview import blend_hex, hex_to_rgb


def apply_icon_style_color(base_color: str, style_name: str) -> str:
    if (style_name or "Lineare").strip().lower() == "basket":
        return blend_hex(base_color, "#f97316", 0.55)
    return base_color


def resolve_custom_ico_path(
    project_root: str | Path | None = None,
    base_dir: str | Path | None = None,
    filename: str = "bahs_icon.ico",
) -> Path | None:
    candidates: list[Path] = []
    for root in (base_dir, project_root):
        if root is not None:
            candidates.append(Path(root) / "EXTRA" / filename)

    seen: set[Path] = set()
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except Exception:
            continue
        if resolved in seen:
            continue
        seen.add(resolved)
        if resolved.is_file():
            return resolved
    return None


def load_window_icon_pil(
    size: int = 64,
    project_root: str | Path | None = None,
    base_dir: str | Path | None = None,
    filename: str = "bahs_icon.ico",
):
    if not HAS_PIL or Image is None:
        return None

    ico_path = resolve_custom_ico_path(
        project_root=project_root,
        base_dir=base_dir,
        filename=filename,
    )
    if ico_path is not None:
        try:
            with Image.open(ico_path) as im:
                rgba_img = im.convert("RGBA").copy()
            resample = Image.Resampling.LANCZOS if hasattr(Image, "Resampling") else Image.LANCZOS
            if rgba_img.size != (size, size):
                rgba_img = rgba_img.resize((size, size), resample)
            return rgba_img
        except Exception:
            pass

    return build_basketball_pil_image(size=size)


def resolve_header_banner_path(
    project_root: str | Path | None = None,
    base_dir: str | Path | None = None,
    rel_parts: tuple[str, ...] = ("EXTRA", "README-IMG", "bahs_ui_header.png"),
) -> Path | None:
    candidates: list[Path] = []
    for root in (base_dir, project_root):
        if root is not None:
            candidates.append(Path(root).joinpath(*rel_parts))

    seen: set[Path] = set()
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except Exception:
            continue
        if resolved in seen:
            continue
        seen.add(resolved)
        if resolved.is_file():
            return resolved
    return None


def load_header_banner_photo(
    project_root: str | Path | None = None,
    base_dir: str | Path | None = None,
    max_height: int = 74,
    max_width: int = 640,
) -> tk.PhotoImage | None:
    if not HAS_PIL or Image is None or ImageTk is None:
        return None

    banner_path = resolve_header_banner_path(
        project_root=project_root,
        base_dir=base_dir,
    )
    if banner_path is None:
        return None

    try:
        with Image.open(banner_path) as im:
            rgba = im.convert("RGBA").copy()

        orig_w, orig_h = rgba.size
        if orig_w <= 0 or orig_h <= 0:
            return None

        scale_h = max_height / float(orig_h)
        scale_w = max_width / float(orig_w)
        scale = min(scale_h, scale_w)

        new_w = max(1, int(round(orig_w * scale)))
        new_h = max(1, int(round(orig_h * scale)))

        if (new_w, new_h) != (orig_w, orig_h):
            resample = Image.Resampling.LANCZOS if hasattr(Image, "Resampling") else Image.LANCZOS
            rgba = rgba.resize((new_w, new_h), resample)

        return ImageTk.PhotoImage(rgba)
    except Exception:
        return None


def draw_supersampled_icon_pil(
    name: str,
    color: str,
    size: int = 18,
    style_name: str = "Lineare",
    is_dark_theme: bool = True,
):
    if not HAS_PIL:
        return None

    target_px = max(14, int(size))
    scale = 4
    canvas_px = target_px * scale
    style = (style_name or "Lineare").strip().lower()
    filled_mode = style == "pieno"

    img = Image.new("RGBA", (canvas_px, canvas_px), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    rgba = hex_to_rgb(apply_icon_style_color(color, style)) + (255,)
    cut_rgba = hex_to_rgb("#181b20" if is_dark_theme else "#ffffff") + (255,)
    stroke_w = max(4, round(canvas_px * 0.085))
    pad = canvas_px * 0.14

    x0, y0 = pad, pad
    x1, y1 = canvas_px - pad, canvas_px - pad
    w = x1 - x0
    h = y1 - y0
    cx = (x0 + x1) / 2.0
    cy = (y0 + y1) / 2.0
    key = name.strip().lower().replace("-", "_")

    if key in {"play_arrow", "play"}:
        pts = [(x0 + w * 0.22, y0 + h * 0.14), (x0 + w * 0.22, y1 - h * 0.14), (x1 - w * 0.10, cy)]
        if filled_mode or style == "basket":
            draw.polygon(pts, fill=rgba)
        else:
            for _ in range(max(1, stroke_w)):
                draw.polygon(pts, outline=rgba)
    elif key == "play_circle":
        tri = [(cx - w * 0.10, cy - h * 0.22), (cx - w * 0.10, cy + h * 0.22), (cx + w * 0.24, cy)]
        if filled_mode:
            draw.ellipse([x0, y0, x1, y1], fill=rgba)
            draw.polygon(tri, fill=cut_rgba)
        else:
            draw.ellipse([x0, y0, x1, y1], outline=rgba, width=stroke_w)
            draw.polygon(tri, fill=rgba)
    elif key in {"stop", "square"}:
        inset = w * 0.18
        r = max(3, round(stroke_w * 0.7))
        box = [x0 + inset, y0 + inset, x1 - inset, y1 - inset]
        if filled_mode or style == "basket":
            draw.rounded_rectangle(box, radius=r, fill=rgba)
        else:
            draw.rounded_rectangle(box, radius=r, outline=rgba, width=stroke_w)
    elif key in {"movie", "film", "video"}:
        r = max(3, round(stroke_w * 0.7))
        box = [x0, y0 + h * 0.12, x1, y1 - h * 0.12]
        tri = [(cx - w * 0.10, cy - h * 0.16), (cx - w * 0.10, cy + h * 0.16), (cx + w * 0.18, cy)]
        if filled_mode:
            draw.rounded_rectangle(box, radius=r, fill=rgba)
            draw.polygon(tri, fill=cut_rgba)
        else:
            draw.rounded_rectangle(box, radius=r, outline=rgba, width=stroke_w)
            draw.polygon(tri, fill=rgba)
    elif key in {"warning", "alert_triangle"}:
        pts = [(cx, y0 + h * 0.06), (x0, y1 - h * 0.06), (x1, y1 - h * 0.06)]
        dr = max(2.5, stroke_w * 0.65)
        dy = y1 - h * 0.20
        fg_tri = cut_rgba if filled_mode else rgba
        if filled_mode:
            draw.polygon(pts, fill=rgba)
        else:
            for _ in range(max(1, stroke_w)):
                draw.polygon(pts, outline=rgba)
        draw.line([(cx, y0 + h * 0.36), (cx, y0 + h * 0.64)], fill=fg_tri, width=stroke_w)
        draw.ellipse([cx - dr, dy - dr, cx + dr, dy + dr], fill=fg_tri)
    elif key in {"folder", "folder_open", "create_new_folder"}:
        tab_h = h * 0.16
        tab_w = w * 0.42
        body_top = y0 + tab_h
        r = max(3, round(stroke_w * 0.7))
        if filled_mode:
            draw.rounded_rectangle([x0, y0 + h * 0.06, x0 + tab_w, body_top + r], radius=r, fill=rgba)
            draw.rounded_rectangle([x0, body_top, x1, y1], radius=r, fill=rgba)
        else:
            draw.rounded_rectangle([x0, body_top, x1, y1], radius=r, outline=rgba, width=stroke_w)
            draw.line([(x0, body_top), (x0 + tab_w, body_top)], fill=rgba, width=stroke_w)
            if key == "create_new_folder":
                draw.line([(cx, cy - h * 0.10), (cx, cy + h * 0.24)], fill=rgba, width=stroke_w)
                draw.line([(cx - w * 0.17, cy + h * 0.07), (cx + w * 0.17, cy + h * 0.07)], fill=rgba, width=stroke_w)
    elif key == "upload":
        draw.line([(cx, y1 - h * 0.14), (cx, y0 + h * 0.14)], fill=rgba, width=stroke_w)
        draw.line([(cx - w * 0.24, y0 + h * 0.36), (cx, y0 + h * 0.12)], fill=rgba, width=stroke_w)
        draw.line([(cx + w * 0.24, y0 + h * 0.36), (cx, y0 + h * 0.12)], fill=rgba, width=stroke_w)
        draw.line([(x0 + w * 0.06, y1), (x1 - w * 0.06, y1)], fill=rgba, width=stroke_w)
    elif key in {"delete", "trash"}:
        lid_y = y0 + h * 0.22
        draw.line([(x0 + w * 0.08, lid_y), (x1 - w * 0.08, lid_y)], fill=rgba, width=stroke_w)
        draw.line(
            [
                (x0 + w * 0.34, lid_y),
                (x0 + w * 0.34, y0 + h * 0.06),
                (x1 - w * 0.34, y0 + h * 0.06),
                (x1 - w * 0.34, lid_y),
            ],
            fill=rgba,
            width=stroke_w,
        )
        r_bin = max(2, round(stroke_w * 0.5))
        box_bin = [x0 + w * 0.18, lid_y, x1 - w * 0.18, y1]
        if filled_mode:
            draw.rounded_rectangle(box_bin, radius=r_bin, fill=rgba)
        else:
            draw.rounded_rectangle(box_bin, radius=r_bin, outline=rgba, width=stroke_w)
            draw.line([(cx - w * 0.10, lid_y + h * 0.18), (cx - w * 0.10, y1 - h * 0.16)], fill=rgba, width=stroke_w)
            draw.line([(cx + w * 0.10, lid_y + h * 0.18), (cx + w * 0.10, y1 - h * 0.16)], fill=rgba, width=stroke_w)
    elif key in {"refresh", "rotate_cw"}:
        draw.arc([x0 + w * 0.08, y0 + h * 0.08, x1 - w * 0.08, y1 - h * 0.08], start=30, end=315, fill=rgba, width=stroke_w)
        draw.polygon(
            [(x1 - w * 0.04, y0 + h * 0.32), (x1 - w * 0.32, y0 + h * 0.28), (x1 - w * 0.08, y0 + h * 0.04)],
            fill=rgba,
        )
    elif key == "description":
        fold = w * 0.26
        pts = [
            (x0 + w * 0.14, y0),
            (x1 - w * 0.14 - fold, y0),
            (x1 - w * 0.14, y0 + fold),
            (x1 - w * 0.14, y1),
            (x0 + w * 0.14, y1),
        ]
        if filled_mode:
            draw.polygon(pts, fill=rgba)
        else:
            for _ in range(max(1, stroke_w)):
                draw.polygon(pts, outline=rgba)
            for yf in (0.48, 0.70):
                ly = y0 + h * yf
                draw.line([(x0 + w * 0.28, ly), (x1 - w * 0.28, ly)], fill=rgba, width=max(2, stroke_w - 1))
    elif key in {"cleaning_services", "auto_delete"}:
        r_c = max(3, round(stroke_w * 0.7))
        box_c = [x0 + w * 0.10, y0 + h * 0.14, x1 - w * 0.10, y1 - h * 0.14]
        if filled_mode:
            draw.rounded_rectangle(box_c, radius=r_c, fill=rgba)
        else:
            draw.rounded_rectangle(box_c, radius=r_c, outline=rgba, width=stroke_w)
            draw.line([(x0 + w * 0.24, cy), (x1 - w * 0.24, cy)], fill=rgba, width=stroke_w)
            draw.line([(cx, y0 + h * 0.28), (cx, y1 - h * 0.28)], fill=rgba, width=stroke_w)
    elif key == "tune":
        for yf, xf in ((0.25, 0.35), (0.50, 0.65), (0.75, 0.42)):
            ly = y0 + h * yf
            kx = x0 + w * xf
            draw.line([(x0 + w * 0.06, ly), (x1 - w * 0.06, ly)], fill=rgba, width=stroke_w)
            kr = max(4.0, stroke_w * 1.15)
            draw.ellipse([kx - kr, ly - kr, kx + kr, ly + kr], fill=rgba)
    elif key == "palette":
        draw.ellipse(
            [x0, y0 + h * 0.04, x1, y1 - h * 0.04],
            fill=rgba if filled_mode else None,
            outline=None if filled_mode else rgba,
            width=stroke_w,
        )
        if not filled_mode:
            for dx, dy in ((0.35, 0.36), (0.63, 0.36), (0.35, 0.64), (0.63, 0.64)):
                px, py = x0 + w * dx, y0 + h * dy
                dr = max(2.5, stroke_w * 0.65)
                draw.ellipse([px - dr, py - dr, px + dr, py + dr], fill=rgba)
    elif key == "memory":
        r_m = max(2, round(stroke_w * 0.6))
        box_m = [x0 + w * 0.20, y0 + h * 0.20, x1 - w * 0.20, y1 - h * 0.20]
        if filled_mode:
            draw.rounded_rectangle(box_m, radius=r_m, fill=rgba)
        else:
            draw.rounded_rectangle(box_m, radius=r_m, outline=rgba, width=stroke_w)
            draw.rectangle([x0 + w * 0.36, y0 + h * 0.36, x1 - w * 0.36, y1 - h * 0.36], fill=rgba)
        for frac in (0.32, 0.50, 0.68):
            p = x0 + w * frac
            draw.line([(p, y0), (p, y0 + h * 0.20)], fill=rgba, width=max(2, stroke_w - 1))
            draw.line([(p, y1 - h * 0.20), (p, y1)], fill=rgba, width=max(2, stroke_w - 1))
            py = y0 + h * frac
            draw.line([(x0, py), (x0 + w * 0.20, py)], fill=rgba, width=max(2, stroke_w - 1))
            draw.line([(x1 - w * 0.20, py), (x1, py)], fill=rgba, width=max(2, stroke_w - 1))
    else:
        r_d = max(4, round(w * 0.25))
        box_d = [x0 + w * 0.10, y0 + h * 0.10, x1 - w * 0.10, y1 - h * 0.10]
        draw.rounded_rectangle(
            box_d,
            radius=r_d,
            fill=rgba if filled_mode else None,
            outline=None if filled_mode else rgba,
            width=stroke_w,
        )

    return ImageTk.PhotoImage(img.resize((target_px, target_px), Image.Resampling.LANCZOS))


def build_basketball_pil_image(size: int = 64):
    if not HAS_PIL:
        return None

    scale = 6
    canvas_sz = size * scale
    img = Image.new("RGBA", (canvas_sz, canvas_sz), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    pad = max(12, int(canvas_sz * 0.085))
    cx = cy = canvas_sz / 2.0
    r = (canvas_sz - 2 * pad) / 2.0
    line_w = max(8, int(canvas_sz * 0.044))

    for step in range(6, 0, -1):
        expand = step * (canvas_sz * 0.012)
        draw.ellipse(
            [pad - expand, pad - expand, canvas_sz - pad + expand, canvas_sz - pad + expand],
            fill=(251, 146, 60, int(14 * (7 - step))),
        )

    draw.ellipse([pad, pad, canvas_sz - pad, canvas_sz - pad], fill=(234, 88, 12, 255))
    for rad_ratio, dx_ratio, dy_ratio, col in (
        (0.95, -0.04, -0.04, (249, 115, 22, 255)),
        (0.80, -0.10, -0.10, (251, 146, 60, 255)),
        (0.56, -0.18, -0.18, (253, 186, 116, 210)),
        (0.32, -0.24, -0.24, (254, 215, 170, 195)),
        (0.14, -0.29, -0.29, (255, 251, 235, 220)),
    ):
        lr = r * rad_ratio
        lcx, lcy = cx + r * dx_ratio, cy + r * dy_ratio
        draw.ellipse([lcx - lr, lcy - lr, lcx + lr, lcy + lr], fill=col)

    seam_layer = Image.new("RGBA", (canvas_sz, canvas_sz), (0, 0, 0, 0))
    seam_draw = ImageDraw.Draw(seam_layer)
    seam_col = (38, 11, 3, 255)
    seam_draw.line([(pad + 2, cy), (canvas_sz - pad - 2, cy)], fill=seam_col, width=line_w)
    seam_draw.line([(cx, pad + 2), (cx, canvas_sz - pad - 2)], fill=seam_col, width=line_w)

    left_pts, right_pts = [], []
    for step in range(-48, 49):
        t = step / 48.0
        y = cy + t * (r * 0.96)
        curve_dx = math.cos(t * math.pi / 2.0) * (r * 0.56)
        left_pts.append((cx - curve_dx, y))
        right_pts.append((cx + curve_dx, y))

    seam_draw.line(left_pts, fill=seam_col, width=line_w, joint="curve")
    seam_draw.line(right_pts, fill=seam_col, width=line_w, joint="curve")

    mask = Image.new("L", (canvas_sz, canvas_sz), 0)
    ImageDraw.Draw(mask).ellipse([pad + 2, pad + 2, canvas_sz - pad - 2, canvas_sz - pad - 2], fill=255)
    img.paste(seam_layer, (0, 0), mask)

    rim_inset = pad + max(3, line_w // 2)
    draw.ellipse(
        [rim_inset, rim_inset, canvas_sz - rim_inset, canvas_sz - rim_inset],
        outline=(254, 215, 170, 145),
        width=max(4, line_w // 2),
    )
    draw.ellipse([pad, pad, canvas_sz - pad, canvas_sz - pad], outline=(48, 14, 4, 255), width=max(6, line_w))

    out_img = img.resize((size, size), Image.Resampling.LANCZOS)
    if ImageEnhance is not None:
        out_img = ImageEnhance.Sharpness(out_img).enhance(1.35)
    return out_img


def build_font_preview_photo(
    font_path,
    sample_text: str = "HIGHLIGHTS · Abc 123",
    box_w: int = 230,
    box_h: int = 40,
    is_dark_theme: bool = True,
):
    if not HAS_PIL or ImageFont is None:
        return None
    try:
        bg_rgb = hex_to_rgb("#181b20" if is_dark_theme else "#f4f6f8") + (255,)
        border_rgb = hex_to_rgb("#334155" if is_dark_theme else "#cbd5e1") + (255,)
        fg_rgb = hex_to_rgb("#f8fafc" if is_dark_theme else "#111827") + (255,)
        sub_rgb = hex_to_rgb("#38bdf8" if is_dark_theme else "#0284c7") + (255,)

        canvas_img = Image.new("RGBA", (box_w, box_h), bg_rgb)
        draw = ImageDraw.Draw(canvas_img)
        draw.rounded_rectangle([0, 0, box_w - 1, box_h - 1], radius=6, outline=border_rgb, width=1)

        chosen_font = None
        for size in range(22, 9, -1):
            try:
                cand = ImageFont.truetype(str(font_path), size=size)
                bbox = draw.textbbox((0, 0), sample_text, font=cand)
                if (bbox[2] - bbox[0]) <= box_w - 16 and (bbox[3] - bbox[1]) <= box_h - 8:
                    chosen_font = cand
                    break
            except Exception:
                continue
        if chosen_font is None:
            return None

        bbox = draw.textbbox((0, 0), sample_text, font=chosen_font)
        tx = max(8, (box_w - (bbox[2] - bbox[0])) // 2 - bbox[0])
        ty = max(4, (box_h - (bbox[3] - bbox[1])) // 2 - bbox[1])
        draw.text((tx, ty), sample_text, font=chosen_font, fill=fg_rgb)
        draw.rectangle([2, box_h - 3, box_w - 3, box_h - 2], fill=sub_rgb)
        return ImageTk.PhotoImage(canvas_img)
    except Exception:
        return None


def make_step_badge(parent, code: str, color: str, panel_bg: str) -> tk.Canvas:
    canvas = tk.Canvas(parent, width=30, height=30, bg=panel_bg, highlightthickness=0, bd=0)
    canvas.create_oval(2, 2, 28, 28, fill=color, outline=color)
    canvas.create_text(15, 15, text=code, fill="#ffffff", font=("Segoe UI", 8, "bold"))
    return canvas


class IconRegistry:
    def __init__(self, style_var: tk.StringVar, is_dark_theme: bool = True, default_pack: str = "lucide") -> None:
        self.style_var = style_var
        self.is_dark_theme = is_dark_theme
        self.default_pack = default_pack
        self._cache: dict[tuple[str, str, int, str, str], tk.PhotoImage] = {}
        self._buttons: list[tuple[object, str, str, int]] = []

    def register_button(self, btn, icon_name: str, icon_color: str, icon_size: int) -> None:
        self._buttons.append((btn, icon_name, icon_color, icon_size))

    def get(self, name: str, color: str = "#38bdf8", size: int = 18, pack: str | None = None) -> tk.PhotoImage | None:
        style_name = self.style_var.get() if self.style_var is not None else "Lineare"
        key = (pack or self.default_pack, name, size, color, style_name)
        if key not in self._cache and HAS_PIL:
            try:
                img = draw_supersampled_icon_pil(
                    name=name,
                    color=color,
                    size=size,
                    style_name=style_name,
                    is_dark_theme=self.is_dark_theme,
                )
                if img is not None:
                    self._cache[key] = img
            except Exception:
                pass
        return self._cache.get(key)

    def refresh_registered_buttons(self, compound=tk.LEFT) -> None:
        for btn, icon_name, icon_color, icon_size in self._buttons:
            try:
                if btn.winfo_exists():
                    img = self.get(icon_name, color=icon_color, size=icon_size)
                    if img is not None:
                        btn.configure(image=img, compound=compound)
            except Exception:
                pass