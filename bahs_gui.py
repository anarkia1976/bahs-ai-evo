import os
import re
import sys
import json
import math
import queue
import shutil
import threading
import subprocess
import logging
from datetime import datetime
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox

try:
    import ttkbootstrap as ttk
    from ttkbootstrap.constants import BOTH, EW, LEFT, NS, RIGHT, W, X, Y, DISABLED, NORMAL
    HAS_TTKB = True
except ImportError:
    from tkinter import ttk
    from tkinter.constants import BOTH, EW, LEFT, NS, RIGHT, W, X, Y, DISABLED, NORMAL
    HAS_TTKB = False

try:
    from PIL import Image, ImageDraw, ImageEnhance, ImageFont, ImageTk
    HAS_PIL = True
except ImportError:
    ImageEnhance = None
    ImageFont = None
    HAS_PIL = False

try:
    from tkinter_icons import MaterialIcon
    HAS_TK_ICONS = True
except ImportError:
    MaterialIcon = None
    HAS_TK_ICONS = False

from bahs_core import (
    DEFAULT_FORMAT,
    DEFAULT_SUB_TEXT,
    DEFAULT_SUMMARY_TEXT,
    DEFAULT_TOP_TEXT,
    FONT_EXTS,
    LOGO_EXTS,
    NO_MUSIC_TYPES,
    cleanup_temp_paths,
    compute_system_resources,
    copy_file_buffered,
    ensure_project_dirs,
    has_valid_timestamps,
    normalize_format,
    sanitize_slug,
    setup_step_logger,
)

DEFAULT_ICON_PACK = "lucide"
ICON_STYLE_CHOICES = ["Lineare", "Pieno", "Basket"]

YOLO_MODEL_CHOICES = [
    "yolo26n.pt",
    "yolo26s.pt",
    "yolo26m.pt",
    "yolo26l.pt",
    "yolo26x.pt",
]
DEFAULT_YOLO_MODEL = "yolo26x.pt"


def _sanitize_yolo_model_choice(raw_val: object) -> str:
    cleaned = str(raw_val or "").strip().lower()
    if cleaned and not cleaned.endswith(".pt"):
        cleaned = f"{cleaned}.pt"
    return cleaned if cleaned in YOLO_MODEL_CHOICES else DEFAULT_YOLO_MODEL


VIDEO_EXTS = {".mp4", ".mov", ".avi", ".mkv", ".m4v", ".webm"}
MUSIC_EXTS = {".mp3", ".wav", ".aac", ".m4a", ".ogg", ".flac"}

PROGRESS_RE = re.compile(r"^\[PROGRESS\]\s*(\d{1,3})%\s*$")
ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

LINE_COLOR_CHOICES: dict[str, str] = {
    "Verde Neon (#00FF66)": "#00FF66",
    "Arancione Basket (#F97316)": "#F97316",
    "Ciano Elettrico (#06B6D4)": "#06B6D4",
    "Blu Reale (#3B82F6)": "#3B82F6",
    "Rosso Fuoco (#EF4444)": "#EF4444",
    "Giallo Oro (#FACC15)": "#FACC15",
    "Magenta (#EC4899)": "#EC4899",
    "Viola (#A855F7)": "#A855F7",
    "Bianco Puro (#FFFFFF)": "#FFFFFF",
    "Grigio Chiaro (#CBD5E1)": "#CBD5E1",
    "Nero (#111827)": "#111827",
}
DEFAULT_LINE_COLOR_LABEL = "Verde Neon (#00FF66)"

TEXT_EFFECT_LABELS: dict[str, str] = {
    "A blocchi (stile Canva)": "a_blocchi",
    "Dissolvenza": "fade",
    "Scorri da sinistra + Dissolvenza": "fade_slide_left",
    "Scorri da sinistra": "slide_left",
    "Scorri da destra": "slide_right",
    "Scorri dal basso": "slide_up",
    "Scorri dall'alto": "slide_down",
    "Scorri dal basso + Dissolvenza": "fade_slide_up",
    "Statico (comparsa secca)": "static",
}
DEFAULT_TITLE_EFFECT_LABEL = "A blocchi (stile Canva)"
DEFAULT_SUBTITLE_EFFECT_LABEL = "A blocchi (stile Canva)"
DEFAULT_SUMMARY_EFFECT_LABEL = "A blocchi (stile Canva)"

FONT_SIZE_CHOICES = ["Auto", "28", "32", "36", "38", "42", "44", "48", "54", "58", "64", "72", "80", "90"]

TEMP_VIDEO_PATTERNS = (
    "*.part.mp4",
    "*_raw.mp4",
    "concat_*.txt",
    "font_*.ttf",
    "font_*.otf",
    "font_*.ttc",
    "font_title_*",
    "font_sub_title_*",
    "font_summary_*",
)

WIKI_XFADE_CHOICES: list[str] = [
    "fade",
    "fadeblack",
    "fadewhite",
    "fadegrays",
    "dissolve",
    "pixelize",
    "slideleft",
    "slideright",
    "slideup",
    "slidedown",
    "wipeleft",
    "wiperight",
    "wipeup",
    "wipedown",
    "wipetl",
    "wipetr",
    "wipebl",
    "wipebr",
    "smoothleft",
    "smoothright",
    "smoothup",
    "smoothdown",
    "circlecrop",
    "rectcrop",
    "circleopen",
    "circleclose",
    "horzopen",
    "horzclose",
    "vertopen",
    "vertclose",
    "diagtl",
    "diagtr",
    "diagbl",
    "diagbr",
    "hlslice",
    "hrslice",
    "vuslice",
    "vdslice",
    "squeezeh",
    "squeezev",
    "radial",
    "distance",
    "hblur",
    "coverleft",
    "coverright",
    "coverup",
    "coverdown",
    "revealleft",
    "revealright",
    "revealup",
    "revealdown",
    "zoomin",
]

TRANSITION_CHOICES: list[str] = WIKI_XFADE_CHOICES + [
    "cycle_mix",
    "basket_flash",
]

CYCLE_PREVIEW_POOL: list[str] = [
    "slideleft",
    "wipeleft",
    "smoothleft",
    "slideright",
    "circleopen",
    "dissolve",
]

ALL_STEP_SCRIPTS = [
    ("02_BAHS_merge-originals-ALL.py", "02", "#3b82f6", "Merge Originali", "Unisci i file video in IN/ in un unico flusso", False),
    ("03_BAHS_identify-timestamps-ALL.py", "03", "#f59e0b", "Identifica Timestamp", "Segna dal vivo i momenti canestro/azione", True),
    ("04_BAHS_split-original-ALL.py", "04", "#ef4444", "Taglio Clip", "Estrai le clip 1080P attorno ai timestamp salvati", False),
    ("05_BAHS_convert-clips-REEL.py", "05", "#a855f7", "Converti REEL (YOLO)", "Inquadratura dinamica 9:16 con tracking AI", False),
    ("06_BAHS_merge-clips-ALL.py", "06", "#10b981", "Unisci Clip", "Monta le clip in sequenza con transizioni", False),
    ("07_BAHS_add-music-overlay-ALL.py", "07", "#ec4899", "Mix Musica", "Aggiungi traccia audio e bilancia i volumi", False),
    ("11_BAHS_add-text-logo-overlay-ALL.py", "11", "#06b6d4", "Testo + Logo", "Applica titolo, sottotitolo, sommario e logo in uscita", False),
]

STATUS_STYLES = {
    "pronto": {"label": "Pronto", "core": "#64748b", "light": "#cbd5e1", "dark": "#334155", "glow": "#475569", "pulse": False},
    "in_corso": {"label": "In corso", "core": "#f59e0b", "light": "#fef3c7", "dark": "#b45309", "glow": "#f59e0b", "pulse": True},
    "errore": {"label": "Errore", "core": "#ef4444", "light": "#fee2e2", "dark": "#991b1b", "glow": "#ef4444", "pulse": True},
    "terminato": {"label": "Terminato", "core": "#22c55e", "light": "#dcfce7", "dark": "#166534", "glow": "#22c55e", "pulse": True},
}

BaseWindow = ttk.Window if HAS_TTKB else tk.Tk


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    if len(h) != 6:
        return (100, 116, 139)
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _blend_hex(c1: str, c2: str, t: float) -> str:
    t = max(0.0, min(1.0, t))
    r1, g1, b1 = _hex_to_rgb(c1)
    r2, g2, b2 = _hex_to_rgb(c2)
    r = int(r1 + (r2 - r1) * t)
    g = int(g1 + (g2 - g1) * t)
    b = int(b1 + (b2 - b1) * t)
    return f"#{r:02x}{g:02x}{b:02x}"


def _apply_icon_style_color(base_color: str, style_name: str) -> str:
    style = (style_name or "Lineare").strip().lower()
    if style == "basket":
        return _blend_hex(base_color, "#f97316", 0.55)
    return base_color


class TransitionPreviewBox(ttk.Frame):
    """Riquadro compatto in stile wiki Xfade che fa ciclare l'esempio della transizione scelta."""

    def __init__(
        self,
        parent,
        transition_var: tk.StringVar,
        flash_var: tk.BooleanVar | None = None,
        width: int = 136,
        height: int = 76,
    ):
        super().__init__(parent)
        self.transition_var = transition_var
        self.flash_var = flash_var
        self.w = width
        self.h = height
        self._phase = 0.0
        self._after_id: str | None = None
        self._photo: ImageTk.PhotoImage | None = None
        self._base_pair: tuple[Image.Image, Image.Image] | None = None
        self._last_eff: str | None = None
        self._last_flash: bool | None = None
        self._last_step_bucket: int | None = None
        self._last_rendered: Image.Image | None = None

        border_col = "#3e444a" if HAS_TTKB else "#94a3b8"
        bg_col = "#0f172a" if HAS_TTKB else "#1e293b"

        parent_bg = "#22252a" if HAS_TTKB else parent.cget("background")
        try:
            parent_bg = parent.winfo_toplevel()._get_panel_bg(parent)
        except Exception:
            pass

        self.canvas = tk.Canvas(
            self,
            width=self.w,
            height=self.h,
            bg=bg_col,
            highlightthickness=1,
            highlightbackground=border_col,
            bd=0,
        )
        self.canvas.pack()

        self.caption_lbl = tk.Label(
            self,
            text="",
            font=("Segoe UI", 7, "bold"),
            fg="#94a3b8" if HAS_TTKB else "#475569",
            bg=parent_bg,
        )
        self.caption_lbl.pack(pady=(2, 0))

        self.transition_var.trace_add("write", lambda *_: self._reset_loop())
        if self.flash_var is not None:
            self.flash_var.trace_add("write", lambda *_: self._reset_loop())

        self.bind("<Destroy>", self._on_destroy)
        self._tick()

    def _reset_loop(self) -> None:
        self._phase = 0.0
        self._last_eff = None
        self._last_flash = None
        self._last_step_bucket = None

    def _on_destroy(self, _event=None) -> None:
        if self._after_id is not None:
            try:
                self.after_cancel(self._after_id)
            except Exception:
                pass
            self._after_id = None

    def _make_clip_frames(self) -> tuple[Image.Image, Image.Image]:
        if self._base_pair is not None:
            return self._base_pair

        img_a = Image.new("RGB", (self.w, self.h), (30, 64, 175))
        img_b = Image.new("RGB", (self.w, self.h), (194, 65, 12))

        da = ImageDraw.Draw(img_a)
        db = ImageDraw.Draw(img_b)

        for x in range(16, self.w, 24):
            da.line([(x, 0), (x, self.h)], fill=(59, 130, 246), width=1)
            db.line([(x, 0), (x, self.h)], fill=(251, 146, 60), width=1)
        for y in range(16, self.h, 20):
            da.line([(0, y), (self.w, y)], fill=(59, 130, 246), width=1)
            db.line([(0, y), (self.w, y)], fill=(251, 146, 60), width=1)

        da.rectangle([6, 6, 54, 22], fill=(15, 23, 42))
        da.text((11, 9), "CLIP A", fill=(147, 197, 253))

        db.rectangle([self.w - 54, 6, self.w - 6, 22], fill=(15, 23, 42))
        db.text((self.w - 49, 9), "CLIP B", fill=(254, 215, 170))
        self._base_pair = (img_a, img_b)
        return self._base_pair

    def _render_transition(self, eff: str, p: float, flash_on: bool) -> Image.Image:
        img_a, img_b = self._make_clip_frames()
        p = max(0.0, min(1.0, p))
        eff = (eff or "fade").lower()

        if eff in ("fade", "dissolve"):
            out = Image.blend(img_a, img_b, p)
        elif eff == "fadeblack":
            black = Image.new("RGB", (self.w, self.h), (0, 0, 0))
            out = Image.blend(img_a, black, min(1.0, p * 2.0)) if p < 0.5 else Image.blend(black, img_b, min(1.0, (p - 0.5) * 2.0))
        elif eff == "fadewhite":
            white = Image.new("RGB", (self.w, self.h), (255, 255, 255))
            out = Image.blend(img_a, white, min(1.0, p * 2.0)) if p < 0.5 else Image.blend(white, img_b, min(1.0, (p - 0.5) * 2.0))
        elif eff == "fadegrays":
            gray = Image.new("RGB", (self.w, self.h), (128, 128, 128))
            out = Image.blend(img_a, gray, min(1.0, p * 2.0)) if p < 0.5 else Image.blend(gray, img_b, min(1.0, (p - 0.5) * 2.0))
        elif eff == "pixelize":
            blk = max(2, int(2 + 18 * math.sin(p * math.pi)))
            small_a = img_a.resize((max(1, self.w // blk), max(1, self.h // blk)), Image.Resampling.NEAREST).resize((self.w, self.h), Image.Resampling.NEAREST)
            small_b = img_b.resize((max(1, self.w // blk), max(1, self.h // blk)), Image.Resampling.NEAREST).resize((self.w, self.h), Image.Resampling.NEAREST)
            out = Image.blend(small_a, small_b, p)
        elif eff in ("slideleft", "coverleft", "revealleft", "smoothleft"):
            out = img_a.copy()
            dx = int(self.w * p)
            if eff == "revealleft":
                out.paste(img_b.crop((0, 0, dx, self.h)), (0, 0))
            else:
                out.paste(img_b.crop((0, 0, dx, self.h)), (self.w - dx, 0))
        elif eff in ("slideright", "coverright", "revealright", "smoothright"):
            out = img_a.copy()
            dx = int(self.w * p)
            if eff == "revealright":
                out.paste(img_b.crop((self.w - dx, 0, self.w, self.h)), (self.w - dx, 0))
            else:
                out.paste(img_b.crop((0, 0, dx, self.h)), (0, 0))
        elif eff in ("slideup", "coverup", "revealup", "smoothup"):
            out = img_a.copy()
            dy = int(self.h * p)
            if eff == "revealup":
                out.paste(img_b.crop((0, 0, self.w, dy)), (0, 0))
            else:
                out.paste(img_b.crop((0, 0, self.w, dy)), (0, self.h - dy))
        elif eff in ("slidedown", "coverdown", "revealdown", "smoothdown"):
            out = img_a.copy()
            dy = int(self.h * p)
            if eff == "revealdown":
                out.paste(img_b.crop((0, self.h - dy, self.w, self.h)), (0, self.h - dy))
            else:
                out.paste(img_b.crop((0, 0, self.w, dy)), (0, 0))
        elif eff.startswith("wipe"):
            out = img_a.copy()
            if "left" in eff:
                cut = int(self.w * p)
                out.paste(img_b.crop((self.w - cut, 0, self.w, self.h)), (self.w - cut, 0))
            elif "right" in eff:
                cut = int(self.w * p)
                out.paste(img_b.crop((0, 0, cut, self.h)), (0, 0))
            elif "up" in eff:
                cut = int(self.h * p)
                out.paste(img_b.crop((0, self.h - cut, self.w, self.h)), (0, self.h - cut))
            elif "down" in eff:
                cut = int(self.h * p)
                out.paste(img_b.crop((0, 0, self.w, cut)), (0, 0))
            else:
                mask = Image.new("L", (self.w, self.h), 0)
                poly = [(0, 0), (int(self.w * p * 1.5), 0), (0, int(self.h * p * 1.5))]
                ImageDraw.Draw(mask).polygon(poly, fill=255)
                out = Image.composite(img_b, img_a, mask)
        elif eff in ("circleopen", "circleclose", "circlecrop", "radial"):
            mask = Image.new("L", (self.w, self.h), 0)
            max_r = math.hypot(self.w, self.h) * 0.55
            factor = (1.0 - p) if eff == "circleclose" else p
            r = max(1, int(max_r * factor))
            cx, cy = self.w // 2, self.h // 2
            ImageDraw.Draw(mask).ellipse((cx - r, cy - r, cx + r, cy + r), fill=255)
            out = Image.composite(img_b, img_a, mask)
        elif eff == "rectcrop":
            mask = Image.new("L", (self.w, self.h), 0)
            rw = max(2, int(self.w * p))
            rh = max(2, int(self.h * p))
            x0 = (self.w - rw) // 2
            y0 = (self.h - rh) // 2
            ImageDraw.Draw(mask).rectangle((x0, y0, x0 + rw, y0 + rh), fill=255)
            out = Image.composite(img_b, img_a, mask)
        elif eff in ("horzopen", "horzclose"):
            mask = Image.new("L", (self.w, self.h), 0)
            factor = (1.0 - p) if eff == "horzclose" else p
            rw = max(2, int(self.w * factor))
            x0 = (self.w - rw) // 2
            ImageDraw.Draw(mask).rectangle((x0, 0, x0 + rw, self.h), fill=255)
            out = Image.composite(img_b, img_a, mask)
        elif eff in ("vertopen", "vertclose"):
            mask = Image.new("L", (self.w, self.h), 0)
            factor = (1.0 - p) if eff == "vertclose" else p
            rh = max(2, int(self.h * factor))
            y0 = (self.h - rh) // 2
            ImageDraw.Draw(mask).rectangle((0, y0, self.w, y0 + rh), fill=255)
            out = Image.composite(img_b, img_a, mask)
        elif eff == "zoomin":
            zw = max(8, int(self.w * (1.0 - 0.45 * p)))
            zh = max(8, int(self.h * (1.0 - 0.45 * p)))
            x0 = (self.w - zw) // 2
            y0 = (self.h - zh) // 2
            zoomed = img_a.crop((x0, y0, x0 + zw, y0 + zh)).resize((self.w, self.h), Image.Resampling.BILINEAR)
            out = Image.blend(zoomed, img_b, p)
        elif eff in ("hlslice", "hrslice", "vuslice", "vdslice"):
            out = img_a.copy()
            slices = 6
            if eff in ("hlslice", "hrslice"):
                sh = max(1, self.h // slices)
                for s in range(slices):
                    y0 = s * sh
                    y1 = self.h if s == slices - 1 else (s + 1) * sh
                    w_seg = int(self.w * p)
                    if eff == "hlslice":
                        out.paste(img_b.crop((self.w - w_seg, y0, self.w, y1)), (self.w - w_seg, y0))
                    else:
                        out.paste(img_b.crop((0, y0, w_seg, y1)), (0, y0))
            else:
                sw = max(1, self.w // slices)
                for s in range(slices):
                    x0 = s * sw
                    x1 = self.w if s == slices - 1 else (s + 1) * sw
                    h_seg = int(self.h * p)
                    if eff == "vuslice":
                        out.paste(img_b.crop((x0, self.h - h_seg, x1, self.h)), (x0, self.h - h_seg))
                    else:
                        out.paste(img_b.crop((x0, 0, x1, h_seg)), (x0, 0))
        else:
            out = Image.blend(img_a, img_b, p)

        if flash_on and p > 0.78:
            flash_strength = (p - 0.78) / 0.22
            white = Image.new("RGB", (self.w, self.h), (255, 255, 255))
            out = Image.blend(out, white, min(0.85, flash_strength * 0.85))

        return out

    def _tick(self) -> None:
        raw = (self.transition_var.get() or "fade").strip().lower()
        flash_on = bool(self.flash_var.get()) if self.flash_var is not None else False

        cycle_pos = self._phase % 1.35
        prog = cycle_pos if cycle_pos <= 1.0 else 1.0
        step_bucket = int(round(prog * 24.0))

        if raw == "cycle_mix":
            pool_idx = int(self._phase // 1.35) % len(CYCLE_PREVIEW_POOL)
            eff = CYCLE_PREVIEW_POOL[pool_idx]
            cap_text = f"cycle_mix · {eff}"
        elif raw == "basket_flash":
            eff = "fade"
            flash_on = True
            cap_text = "basket_flash (loop)"
        else:
            eff = raw
            cap_text = f"{raw} (loop)"

        if HAS_PIL:
            if (
                self._last_rendered is None
                or eff != self._last_eff
                or flash_on != self._last_flash
                or step_bucket != self._last_step_bucket
            ):
                self._last_rendered = self._render_transition(eff, step_bucket / 24.0, flash_on)
                self._photo = ImageTk.PhotoImage(self._last_rendered)
                self._last_eff = eff
                self._last_flash = flash_on
                self._last_step_bucket = step_bucket
                self.canvas.delete("all")
                self.canvas.create_image(0, 0, anchor="nw", image=self._photo)
        else:
            self.canvas.delete("all")
            self.canvas.create_rectangle(0, 0, int(self.w * (1.0 - prog)), self.h, fill="#1e40af", outline="")
            self.canvas.create_rectangle(int(self.w * (1.0 - prog)), 0, self.w, self.h, fill="#c2410c", outline="")

        self.caption_lbl.configure(text=cap_text)
        self._phase += 0.045
        self._after_id = self.after(55, self._tick)


class BahsGuiApp(BaseWindow):
    def __init__(self) -> None:
        if HAS_TTKB:
            super().__init__(themename="darkly")
        else:
            super().__init__()

        self.title("BAHS · Basketball Highlights Automation Suite")
        self.geometry("1180x880")
        self.minsize(720, 520)

        self._icon_cache: dict[tuple[str, str, int, str, str], tk.PhotoImage] = {}
        self._icon_buttons: list[tuple[ttk.Button, str, str, int]] = []
        self.icon_style_var = tk.StringVar(value="Lineare")

        self.base_dir_var = tk.StringVar(value=str(Path(__file__).resolve().parent))
        self.tipo_var = tk.StringVar(value=DEFAULT_TOP_TEXT)
        self.sottotitolo_var = tk.StringVar(value=DEFAULT_SUB_TEXT)
        self.sommario_var = tk.StringVar(value=DEFAULT_SUMMARY_TEXT)
        self.formato_var = tk.StringVar(value=DEFAULT_FORMAT)

        self.ts_speed_var = tk.StringVar(value="1.0")
        self.before_var = tk.StringVar(value="3.0")
        self.after_var = tk.StringVar(value="3.0")
        self.model_var = tk.StringVar(value=DEFAULT_YOLO_MODEL)
        self.device_var = tk.StringVar(value="auto")
        self.conf_var = tk.StringVar(value="0.22")
        self.alpha_var = tk.StringVar(value="0.04")
        self.gap_var = tk.StringVar(value="60")
        self.imgsz_var = tk.StringVar(value="1280")
        self.verbose_logs_var = tk.BooleanVar(value=False)
        self.transition_var = tk.StringVar(value="fade")
        self.flash_var = tk.BooleanVar(value=False)
        self.no_fade_var = tk.BooleanVar(value=False)
        self.duration_var = tk.StringVar(value="15.0")
        self.line_color_var = tk.StringVar(value=DEFAULT_LINE_COLOR_LABEL)
        self.title_effect_var = tk.StringVar(value=DEFAULT_TITLE_EFFECT_LABEL)
        self.subtitle_effect_var = tk.StringVar(value=DEFAULT_SUBTITLE_EFFECT_LABEL)
        self.summary_effect_var = tk.StringVar(value=DEFAULT_SUMMARY_EFFECT_LABEL)

        self.fhd_title_fontsize_var = tk.StringVar(value="Auto")
        self.fhd_subtitle_fontsize_var = tk.StringVar(value="Auto")
        self.fhd_summary_fontsize_var = tk.StringVar(value="Auto")
        self.reel_title_fontsize_var = tk.StringVar(value="Auto")
        self.reel_subtitle_fontsize_var = tk.StringVar(value="Auto")
        self.reel_summary_fontsize_var = tk.StringVar(value="Auto")

        self.gui_log_file: Path | None = None
        self.log_queue: queue.Queue[str] = queue.Queue()
        self.status_queue: queue.Queue[tuple[str, int | None, int | None, int | None]] = queue.Queue()
        self.current_proc: subprocess.Popen | None = None
        self.audio_proc: subprocess.Popen | None = None
        self.btn_play_music = None
        self.worker_thread: threading.Thread | None = None
        self.stop_requested = False

        self.status_state = "pronto"
        self.status_current_step: int | None = None
        self.status_total_steps: int | None = None
        self.status_progress_pct: int | None = None
        self._pulse_phase = 0.0
        self._blink_after_id: str | None = None

        self._window_icon_img: tk.PhotoImage | None = None
        self._header_ball_img: tk.PhotoImage | None = None
        self._extra_logo_img: tk.PhotoImage | None = None
        self._asset_tab_logo_img: tk.PhotoImage | None = None
        self._asset_tab_font_title_img: tk.PhotoImage | None = None
        self._asset_tab_font_sub_img: tk.PhotoImage | None = None
        self._asset_tab_font_sum_img: tk.PhotoImage | None = None
        self._last_normal_geometry: str = "1180x880"

        self._load_settings()
        self.bind("<Configure>", self._on_window_configure)
        self.protocol("WM_DELETE_WINDOW", self._on_close_save_settings)

        self._set_basketball_window_icon()
        self._build_ui()
        self._set_status_state("pronto")
        self._on_tipo_changed()
        self._refresh_system_info()
        self._refresh_in_videos_status()
        self._refresh_extra_logo()
        self._refresh_extra_assets_status()
        self._poll_log_queue()
        self._apply_windows_dark_titlebar()

    def _effective_line_color_hex(self) -> str:
        raw = self.line_color_var.get().strip()
        if raw in LINE_COLOR_CHOICES:
            return LINE_COLOR_CHOICES[raw]
        if "(" in raw and raw.endswith(")"):
            inside = raw.rsplit("(", 1)[-1][:-1].strip()
            if inside.startswith("#") and len(inside) == 7:
                return inside
        if raw.startswith("#") and len(raw) == 7:
            return raw
        return LINE_COLOR_CHOICES[DEFAULT_LINE_COLOR_LABEL]

    def _effective_text_effect(self, raw_val: str, default_code: str) -> str:
        cleaned = raw_val.strip()
        if cleaned in TEXT_EFFECT_LABELS:
            return TEXT_EFFECT_LABELS[cleaned]
        if cleaned in TEXT_EFFECT_LABELS.values():
            return cleaned
        return default_code

    def _active_font_size_triple(self, fmt_slug: str) -> tuple[str, str, str]:
        if fmt_slug == "REEL":
            return (
                self.reel_title_fontsize_var.get().strip(),
                self.reel_subtitle_fontsize_var.get().strip(),
                self.reel_summary_fontsize_var.get().strip(),
            )
        return (
            self.fhd_title_fontsize_var.get().strip(),
            self.fhd_subtitle_fontsize_var.get().strip(),
            self.fhd_summary_fontsize_var.get().strip(),
        )

    def _on_line_color_changed(self) -> None:
        hex_col = self._effective_line_color_hex()
        if hasattr(self, "asset_line_color_lbl"):
            self.asset_line_color_lbl.configure(text=f"Attuale: {self.line_color_var.get()}")
        if hasattr(self, "asset_line_color_preview"):
            self.asset_line_color_preview.delete("all")
            self.asset_line_color_preview.create_rectangle(
                6, 13, 94, 21, fill=hex_col, outline="#334155", width=1
            )

    def _on_window_configure(self, event) -> None:
        if event.widget is self:
            try:
                if self.state() == "normal":
                    self._last_normal_geometry = self.geometry()
            except Exception:
                pass

    def _settings_file_path(self) -> Path:
        root_str = self.base_dir_var.get().strip() if hasattr(self, "base_dir_var") else ""
        root = Path(root_str or Path(__file__).resolve().parent).resolve()
        return root / "EXTRA" / "gui_settings.json"

    def _collect_settings_dict(self) -> dict:
        try:
            win_state = self.state()
        except Exception:
            win_state = "normal"

        if win_state == "normal":
            try:
                self._last_normal_geometry = self.geometry()
            except Exception:
                pass

        return {
            "base_dir": self.base_dir_var.get().strip(),
            "window_geometry": self._last_normal_geometry,
            "window_state": win_state,
            "tipo": self.tipo_var.get(),
            "sottotitolo": self.sottotitolo_var.get(),
            "sommario": self.sommario_var.get(),
            "formato": self.formato_var.get(),
            "ts_speed": self.ts_speed_var.get(),
            "before": self.before_var.get(),
            "after": self.after_var.get(),
            "model": _sanitize_yolo_model_choice(self.model_var.get()),
            "device": self.device_var.get(),
            "conf": self.conf_var.get(),
            "alpha": self.alpha_var.get(),
            "gap": self.gap_var.get(),
            "imgsz": self.imgsz_var.get(),
            "verbose_logs": bool(self.verbose_logs_var.get()),
            "transition": self.transition_var.get(),
            "flash": bool(self.flash_var.get()),
            "no_fade": bool(self.no_fade_var.get()),
            "duration": self.duration_var.get(),
            "line_color": self.line_color_var.get(),
            "title_effect": self.title_effect_var.get(),
            "subtitle_effect": self.subtitle_effect_var.get(),
            "summary_effect": self.summary_effect_var.get(),
            "fhd_title_fontsize": self.fhd_title_fontsize_var.get(),
            "fhd_subtitle_fontsize": self.fhd_subtitle_fontsize_var.get(),
            "fhd_summary_fontsize": self.fhd_summary_fontsize_var.get(),
            "reel_title_fontsize": self.reel_title_fontsize_var.get(),
            "reel_subtitle_fontsize": self.reel_subtitle_fontsize_var.get(),
            "reel_summary_fontsize": self.reel_summary_fontsize_var.get(),
            "icon_style": self.icon_style_var.get(),
        }

    def _save_settings(self) -> None:
        try:
            cfg_path = self._settings_file_path()
            cfg_path.parent.mkdir(parents=True, exist_ok=True)
            data = self._collect_settings_dict()
            cfg_path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        except Exception as exc:
            self._append_log(f"[GUI][WARN] Impossibile salvare impostazioni: {exc}\n")

    def _apply_saved_window_geometry(self, geom: str, win_state: str = "normal") -> None:
        if not geom:
            return
        try:
            size_part = geom.split("+", 1)[0]
            w_str, h_str = size_part.lower().split("x", 1)
            w_val = max(720, int(w_str))
            h_val = max(520, int(h_str))
            rest = geom[len(size_part):]

            if rest.startswith("+"):
                coords = rest[1:].split("+")
                if len(coords) == 2:
                    x_val = int(coords[0])
                    y_val = int(coords[1])
                    scr_w = self.winfo_screenwidth()
                    scr_h = self.winfo_screenheight()
                    if 0 <= x_val < scr_w - 100 and 0 <= y_val < scr_h - 100:
                        sanitized = f"{w_val}x{h_val}+{x_val}+{y_val}"
                    else:
                        sanitized = f"{w_val}x{h_val}"
                else:
                    sanitized = f"{w_val}x{h_val}"
            else:
                sanitized = f"{w_val}x{h_val}"

            self._last_normal_geometry = sanitized
            self.geometry(sanitized)

            if win_state == "zoomed":
                self.after(50, lambda: self.state("zoomed"))
        except Exception:
            pass

    def _parse_saved_fontsize(self, raw_val: object) -> str | None:
        val = str(raw_val).strip()
        if val in FONT_SIZE_CHOICES or (val.isdigit() and 12 <= int(val) <= 240):
            return val
        return None

    def _load_settings(self) -> None:
        cfg_path = self._settings_file_path()
        if not cfg_path.is_file():
            return
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return

            if "base_dir" in data and data["base_dir"]:
                self.base_dir_var.set(str(data["base_dir"]))
            if "window_geometry" in data and data["window_geometry"]:
                self._apply_saved_window_geometry(
                    str(data["window_geometry"]),
                    str(data.get("window_state", "normal")),
                )
            if "tipo" in data:
                saved_tipo = str(data["tipo"]).strip().upper()
                if saved_tipo in ("HIGHLIGHTS", "GAMEDAY", "FRIENDLY MATCH"):
                    self.tipo_var.set(saved_tipo)
                else:
                    self.tipo_var.set(DEFAULT_TOP_TEXT)
            if "sottotitolo" in data:
                self.sottotitolo_var.set(str(data["sottotitolo"]))
            if "sommario" in data:
                self.sommario_var.set(str(data["sommario"]))
            if "formato" in data:
                self.formato_var.set(str(data["formato"]))
            if "ts_speed" in data:
                self.ts_speed_var.set(str(data["ts_speed"]))
            if "before" in data:
                self.before_var.set(str(data["before"]))
            if "after" in data:
                self.after_var.set(str(data["after"]))
            if "model" in data:
                self.model_var.set(_sanitize_yolo_model_choice(data["model"]))
            if "device" in data:
                self.device_var.set(str(data["device"]))
            if "conf" in data:
                self.conf_var.set(str(data["conf"]))
            if "alpha" in data:
                self.alpha_var.set(str(data["alpha"]))
            if "gap" in data:
                self.gap_var.set(str(data["gap"]))
            if "imgsz" in data:
                self.imgsz_var.set(str(data["imgsz"]))
            if "verbose_logs" in data:
                self.verbose_logs_var.set(bool(data["verbose_logs"]))
            if "transition" in data and str(data["transition"]) in TRANSITION_CHOICES:
                self.transition_var.set(str(data["transition"]))
            if "flash" in data:
                self.flash_var.set(bool(data["flash"]))
            if "no_fade" in data:
                self.no_fade_var.set(bool(data["no_fade"]))
            if "duration" in data:
                self.duration_var.set(str(data["duration"]))
            if "line_color" in data and str(data["line_color"]) in LINE_COLOR_CHOICES:
                self.line_color_var.set(str(data["line_color"]))
            if "title_effect" in data and str(data["title_effect"]) in TEXT_EFFECT_LABELS:
                self.title_effect_var.set(str(data["title_effect"]))
            if "subtitle_effect" in data and str(data["subtitle_effect"]) in TEXT_EFFECT_LABELS:
                self.subtitle_effect_var.set(str(data["subtitle_effect"]))
            if "summary_effect" in data and str(data["summary_effect"]) in TEXT_EFFECT_LABELS:
                self.summary_effect_var.set(str(data["summary_effect"]))

            legacy_top_fs = self._parse_saved_fontsize(data.get("title_fontsize"))
            legacy_sub_fs = self._parse_saved_fontsize(data.get("subtitle_fontsize"))
            legacy_sum_fs = self._parse_saved_fontsize(data.get("summary_fontsize"))

            fhd_top = self._parse_saved_fontsize(data.get("fhd_title_fontsize")) or legacy_top_fs
            fhd_sub = self._parse_saved_fontsize(data.get("fhd_subtitle_fontsize")) or legacy_sub_fs
            fhd_sum = self._parse_saved_fontsize(data.get("fhd_summary_fontsize")) or legacy_sum_fs
            reel_top = self._parse_saved_fontsize(data.get("reel_title_fontsize")) or legacy_top_fs
            reel_sub = self._parse_saved_fontsize(data.get("reel_subtitle_fontsize")) or legacy_sub_fs
            reel_sum = self._parse_saved_fontsize(data.get("reel_summary_fontsize")) or legacy_sum_fs

            if fhd_top is not None:
                self.fhd_title_fontsize_var.set(fhd_top)
            if fhd_sub is not None:
                self.fhd_subtitle_fontsize_var.set(fhd_sub)
            if fhd_sum is not None:
                self.fhd_summary_fontsize_var.set(fhd_sum)
            if reel_top is not None:
                self.reel_title_fontsize_var.set(reel_top)
            if reel_sub is not None:
                self.reel_subtitle_fontsize_var.set(reel_sub)
            if reel_sum is not None:
                self.reel_summary_fontsize_var.set(reel_sum)

            if "icon_style" in data and str(data["icon_style"]) in ICON_STYLE_CHOICES:
                self.icon_style_var.set(str(data["icon_style"]))
        except Exception as exc:
            self._append_log(f"[GUI][WARN] Impossibile caricare impostazioni: {exc}\n")

    def _on_close_save_settings(self) -> None:
        base_dir = Path(self.base_dir_var.get().strip() or ".").resolve()
        if self.current_proc is not None and self.current_proc.poll() is None:
            self._terminate_process_tree(self.current_proc)
            self._kill_project_ffmpeg_processes(base_dir)
        self._cleanup_video_temp_files(base_dir)
        self._stop_music_playback()
        self._save_settings()
        self.destroy()

    def _draw_supersampled_icon_pil(
        self,
        name: str,
        color: str,
        size: int = 18,
        style_name: str = "Lineare",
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

        styled_hex = _apply_icon_style_color(color, style)
        rgba = _hex_to_rgb(styled_hex) + (255,)
        cut_rgba = _hex_to_rgb("#181b20" if HAS_TTKB else "#ffffff") + (255,)
        stroke_w = max(4, round(canvas_px * 0.085))
        pad = canvas_px * 0.14

        x0, y0 = pad, pad
        x1, y1 = canvas_px - pad, canvas_px - pad
        w = x1 - x0
        h = y1 - y0
        cx = (x0 + x1) / 2.0
        cy = (y0 + y1) / 2.0

        icon_key = name.strip().lower().replace("-", "_")

        if icon_key in {"play_arrow", "play"}:
            pts = [
                (x0 + w * 0.22, y0 + h * 0.14),
                (x0 + w * 0.22, y1 - h * 0.14),
                (x1 - w * 0.10, cy),
            ]
            if filled_mode or style == "basket":
                draw.polygon(pts, fill=rgba)
            else:
                draw.polygon(pts, outline=rgba)
                for _ in range(max(1, stroke_w - 1)):
                    draw.polygon(pts, outline=rgba)

        elif icon_key == "play_circle":
            tri = [
                (cx - w * 0.10, cy - h * 0.22),
                (cx - w * 0.10, cy + h * 0.22),
                (cx + w * 0.24, cy),
            ]
            if filled_mode:
                draw.ellipse([x0, y0, x1, y1], fill=rgba)
                draw.polygon(tri, fill=cut_rgba)
            else:
                draw.ellipse([x0, y0, x1, y1], outline=rgba, width=stroke_w)
                draw.polygon(tri, fill=rgba)

        elif icon_key in {"stop", "square"}:
            inset = w * 0.18
            r = max(3, round(stroke_w * 0.7))
            box = [x0 + inset, y0 + inset, x1 - inset, y1 - inset]
            if filled_mode or style == "basket":
                draw.rounded_rectangle(box, radius=r, fill=rgba)
            else:
                draw.rounded_rectangle(box, radius=r, outline=rgba, width=stroke_w)

        elif icon_key in {"movie", "film", "video"}:
            r = max(3, round(stroke_w * 0.7))
            box = [x0, y0 + h * 0.12, x1, y1 - h * 0.12]
            tri = [
                (cx - w * 0.10, cy - h * 0.16),
                (cx - w * 0.10, cy + h * 0.16),
                (cx + w * 0.18, cy),
            ]
            if filled_mode:
                draw.rounded_rectangle(box, radius=r, fill=rgba)
                draw.polygon(tri, fill=cut_rgba)
            else:
                draw.rounded_rectangle(box, radius=r, outline=rgba, width=stroke_w)
                draw.polygon(tri, fill=rgba)

        elif icon_key in {"warning", "alert_triangle"}:
            pts = [
                (cx, y0 + h * 0.06),
                (x0, y1 - h * 0.06),
                (x1, y1 - h * 0.06),
            ]
            dr = max(2.5, stroke_w * 0.65)
            dy = y1 - h * 0.20
            if filled_mode:
                draw.polygon(pts, fill=rgba)
                draw.line([(cx, y0 + h * 0.36), (cx, y0 + h * 0.64)], fill=cut_rgba, width=stroke_w)
                draw.ellipse([cx - dr, dy - dr, cx + dr, dy + dr], fill=cut_rgba)
            else:
                draw.polygon(pts, outline=rgba)
                for _ in range(max(1, stroke_w - 1)):
                    draw.polygon(pts, outline=rgba)
                draw.line([(cx, y0 + h * 0.36), (cx, y0 + h * 0.64)], fill=rgba, width=stroke_w)
                draw.ellipse([cx - dr, dy - dr, cx + dr, dy + dr], fill=rgba)

        elif icon_key in {"folder", "folder_open", "create_new_folder"}:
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
                if icon_key == "create_new_folder":
                    draw.line([(cx, cy - h * 0.10), (cx, cy + h * 0.24)], fill=rgba, width=stroke_w)
                    draw.line([(cx - w * 0.17, cy + h * 0.07), (cx + w * 0.17, cy + h * 0.07)], fill=rgba, width=stroke_w)

        elif icon_key == "upload":
            draw.line([(cx, y1 - h * 0.14), (cx, y0 + h * 0.14)], fill=rgba, width=stroke_w)
            draw.line([(cx - w * 0.24, y0 + h * 0.36), (cx, y0 + h * 0.12)], fill=rgba, width=stroke_w)
            draw.line([(cx + w * 0.24, y0 + h * 0.36), (cx, y0 + h * 0.12)], fill=rgba, width=stroke_w)
            draw.line([(x0 + w * 0.06, y1), (x1 - w * 0.06, y1)], fill=rgba, width=stroke_w)

        elif icon_key in {"delete", "trash"}:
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

        elif icon_key in {"refresh", "rotate_cw"}:
            arc_box = [x0 + w * 0.08, y0 + h * 0.08, x1 - w * 0.08, y1 - h * 0.08]
            draw.arc(arc_box, start=30, end=315, fill=rgba, width=stroke_w)
            draw.polygon(
                [
                    (x1 - w * 0.04, y0 + h * 0.32),
                    (x1 - w * 0.32, y0 + h * 0.28),
                    (x1 - w * 0.08, y0 + h * 0.04),
                ],
                fill=rgba,
            )

        elif icon_key == "description":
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
                draw.polygon(pts, outline=rgba)
                for _ in range(max(1, stroke_w - 1)):
                    draw.polygon(pts, outline=rgba)
                for yf in (0.48, 0.70):
                    ly = y0 + h * yf
                    draw.line([(x0 + w * 0.28, ly), (x1 - w * 0.28, ly)], fill=rgba, width=max(2, stroke_w - 1))

        elif icon_key in {"cleaning_services", "auto_delete"}:
            r_c = max(3, round(stroke_w * 0.7))
            box_c = [x0 + w * 0.10, y0 + h * 0.14, x1 - w * 0.10, y1 - h * 0.14]
            if filled_mode:
                draw.rounded_rectangle(box_c, radius=r_c, fill=rgba)
            else:
                draw.rounded_rectangle(box_c, radius=r_c, outline=rgba, width=stroke_w)
                draw.line([(x0 + w * 0.24, cy), (x1 - w * 0.24, cy)], fill=rgba, width=stroke_w)
                draw.line([(cx, y0 + h * 0.28), (cx, y1 - h * 0.28)], fill=rgba, width=stroke_w)

        elif icon_key == "tune":
            for yf, xf in ((0.25, 0.35), (0.50, 0.65), (0.75, 0.42)):
                ly = y0 + h * yf
                kx = x0 + w * xf
                draw.line([(x0 + w * 0.06, ly), (x1 - w * 0.06, ly)], fill=rgba, width=stroke_w)
                kr = max(4.0, stroke_w * 1.15)
                draw.ellipse([kx - kr, ly - kr, kx + kr, ly + kr], fill=rgba)

        elif icon_key == "palette":
            if filled_mode:
                draw.ellipse([x0, y0 + h * 0.04, x1, y1 - h * 0.04], fill=rgba)
            else:
                draw.ellipse([x0, y0 + h * 0.04, x1, y1 - h * 0.04], outline=rgba, width=stroke_w)
                for dx, dy in ((0.35, 0.36), (0.63, 0.36), (0.35, 0.64), (0.63, 0.64)):
                    px = x0 + w * dx
                    py = y0 + h * dy
                    dr = max(2.5, stroke_w * 0.65)
                    draw.ellipse([px - dr, py - dr, px + dr, py + dr], fill=rgba)

        elif icon_key == "memory":
            r_m = max(2, round(stroke_w * 0.6))
            box_m = [x0 + w * 0.20, y0 + h * 0.20, x1 - w * 0.20, y1 - h * 0.20]
            if filled_mode:
                draw.rounded_rectangle(box_m, radius=r_m, fill=rgba)
            else:
                draw.rounded_rectangle(box_m, radius=r_m, outline=rgba, width=stroke_w)
                draw.rectangle(
                    [x0 + w * 0.36, y0 + h * 0.36, x1 - w * 0.36, y1 - h * 0.36],
                    fill=rgba,
                )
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
            if filled_mode:
                draw.rounded_rectangle(box_d, radius=r_d, fill=rgba)
            else:
                draw.rounded_rectangle(box_d, radius=r_d, outline=rgba, width=stroke_w)

        smooth_img = img.resize((target_px, target_px), Image.Resampling.LANCZOS)
        return ImageTk.PhotoImage(smooth_img)

    def _get_ui_icon(
        self,
        name: str,
        color: str = "#38bdf8",
        size: int = 18,
        pack: str = DEFAULT_ICON_PACK,
    ) -> tk.PhotoImage | None:
        style_name = self.icon_style_var.get() if hasattr(self, "icon_style_var") else "Lineare"
        key = (pack, name, size, color, style_name)
        if key in self._icon_cache:
            return self._icon_cache[key]

        img: tk.PhotoImage | None = None
        if HAS_PIL:
            try:
                img = self._draw_supersampled_icon_pil(
                    name=name,
                    color=color,
                    size=size,
                    style_name=style_name,
                )
            except Exception:
                img = None

        if img is not None:
            self._icon_cache[key] = img
        return img

    def _on_icon_style_changed(self, _event=None) -> None:
        self._icon_cache.clear()
        for btn, icon_name, icon_color, icon_size in self._icon_buttons:
            try:
                if btn.winfo_exists():
                    img = self._get_ui_icon(icon_name, color=icon_color, size=icon_size)
                    if img is not None:
                        btn.configure(image=img, compound=LEFT)
            except Exception:
                pass
        self._refresh_in_videos_status()
        self._refresh_system_info()
        self._refresh_extra_assets_status()
        self._save_settings()

    def _build_basketball_pil_image(self, size: int = 64):
        scale = 6
        canvas_sz = size * scale
        img = Image.new("RGBA", (canvas_sz, canvas_sz), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)

        pad = max(12, int(canvas_sz * 0.085))
        cx = cy = canvas_sz / 2.0
        r = (canvas_sz - 2 * pad) / 2.0
        line_w = max(8, int(canvas_sz * 0.044))

        # Alone splendente attorno al pallone
        for step in range(6, 0, -1):
            expand = step * (canvas_sz * 0.012)
            glow_alpha = int(14 * (7 - step))
            draw.ellipse(
                [pad - expand, pad - expand, canvas_sz - pad + expand, canvas_sz - pad + expand],
                fill=(251, 146, 60, glow_alpha),
            )

        # Sfera base arancio intenso
        draw.ellipse(
            [pad, pad, canvas_sz - pad, canvas_sz - pad],
            fill=(234, 88, 12, 255),
        )

        # Sfumatura sferica brillante e riflesso lucido
        layers = [
            (0.95, -0.04, -0.04, (249, 115, 22, 255)),
            (0.80, -0.10, -0.10, (251, 146, 60, 255)),
            (0.56, -0.18, -0.18, (253, 186, 116, 210)),
            (0.32, -0.24, -0.24, (254, 215, 170, 195)),
            (0.14, -0.29, -0.29, (255, 251, 235, 220)),
        ]
        for rad_ratio, dx_ratio, dy_ratio, col in layers:
            lr = r * rad_ratio
            lcx = cx + r * dx_ratio
            lcy = cy + r * dy_ratio
            draw.ellipse([lcx - lr, lcy - lr, lcx + lr, lcy + lr], fill=col)

        # Cuciture scure nette ritagliate dentro la sfera
        seam_layer = Image.new("RGBA", (canvas_sz, canvas_sz), (0, 0, 0, 0))
        seam_draw = ImageDraw.Draw(seam_layer)
        seam_col = (38, 11, 3, 255)

        seam_draw.line([(pad + 2, cy), (canvas_sz - pad - 2, cy)], fill=seam_col, width=line_w)
        seam_draw.line([(cx, pad + 2), (cx, canvas_sz - pad - 2)], fill=seam_col, width=line_w)

        left_pts = []
        right_pts = []
        for step in range(-48, 49):
            t = step / 48.0
            y = cy + t * (r * 0.96)
            curve_dx = math.cos(t * math.pi / 2.0) * (r * 0.56)
            left_pts.append((cx - curve_dx, y))
            right_pts.append((cx + curve_dx, y))

        seam_draw.line(left_pts, fill=seam_col, width=line_w, joint="curve")
        seam_draw.line(right_pts, fill=seam_col, width=line_w, joint="curve")

        mask = Image.new("L", (canvas_sz, canvas_sz), 0)
        mask_draw = ImageDraw.Draw(mask)
        mask_draw.ellipse([pad + 2, pad + 2, canvas_sz - pad - 2, canvas_sz - pad - 2], fill=255)
        img.paste(seam_layer, (0, 0), mask)

        # Anello interno chiaro per effetto rim-light
        rim_inset = pad + max(3, line_w // 2)
        draw.ellipse(
            [rim_inset, rim_inset, canvas_sz - rim_inset, canvas_sz - rim_inset],
            outline=(254, 215, 170, 145),
            width=max(4, line_w // 2),
        )

        # Contorno esterno definito
        draw.ellipse(
            [pad, pad, canvas_sz - pad, canvas_sz - pad],
            outline=(48, 14, 4, 255),
            width=max(6, line_w),
        )

        out_img = img.resize((size, size), Image.Resampling.LANCZOS)
        if ImageEnhance is not None:
            out_img = ImageEnhance.Sharpness(out_img).enhance(1.35)
        return out_img

    def _set_basketball_window_icon(self) -> None:
        if not HAS_PIL:
            return
        try:
            pil_icon = self._build_basketball_pil_image(64)
            self._window_icon_img = ImageTk.PhotoImage(pil_icon.resize((32, 32), Image.Resampling.LANCZOS))
            self.iconphoto(True, self._window_icon_img)

            if os.name == "nt":
                ico_path = Path(self.base_dir_var.get() or ".").resolve() / "TMP" / "_bahs_ball_icon.ico"
                ico_path.parent.mkdir(parents=True, exist_ok=True)
                pil_icon.save(
                    ico_path,
                    format="ICO",
                    sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64)],
                )
                self.iconbitmap(str(ico_path))
        except Exception:
            pass

    def _apply_windows_dark_titlebar(self) -> None:
        if os.name != "nt":
            return
        try:
            import ctypes
            self.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(self.winfo_id())
            if not hwnd:
                hwnd = self.winfo_id()
            value = ctypes.c_int(1)
            for attr in (20, 19):
                res = ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    hwnd,
                    attr,
                    ctypes.byref(value),
                    ctypes.sizeof(value),
                )
                if res == 0:
                    break
        except Exception:
            pass

    def _btn(
        self,
        parent,
        text: str,
        command,
        bootstyle: str = "secondary",
        icon_name: str | None = None,
        icon_color: str = "#e2e8f0",
        icon_size: int = 18,
        icon_pack: str = DEFAULT_ICON_PACK,
        **kwargs,
    ):
        icon_img = self._get_ui_icon(icon_name, color=icon_color, size=icon_size, pack=icon_pack) if icon_name else None
        extra = {}
        if icon_img is not None:
            extra["image"] = icon_img
            extra["compound"] = LEFT
        btn = (
            ttk.Button(parent, text=text, command=command, bootstyle=bootstyle, **extra, **kwargs)
            if HAS_TTKB
            else ttk.Button(parent, text=text, command=command, **extra, **kwargs)
        )
        if icon_name:
            self._icon_buttons.append((btn, icon_name, icon_color, icon_size))
        return btn

    def _make_step_badge(self, parent, code: str, color: str) -> tk.Canvas:
        bg_panel = self._get_panel_bg(parent)
        canvas = tk.Canvas(
            parent,
            width=30,
            height=30,
            bg=bg_panel,
            highlightthickness=0,
            bd=0,
        )
        canvas.create_oval(2, 2, 28, 28, fill=color, outline=color)
        canvas.create_text(
            15,
            15,
            text=code,
            fill="#ffffff",
            font=("Segoe UI", 8, "bold"),
        )
        return canvas

    def _get_panel_bg(self, widget) -> str:
        if HAS_TTKB:
            try:
                style_bg = self.style.colors.get("bg")
                if style_bg:
                    return style_bg
            except Exception:
                pass
            return "#22252a"
        try:
            bg = widget.cget("background")
            if bg and bg.startswith("#"):
                return bg
        except Exception:
            pass
        return "#f0f0f0"

    def _get_box_border_color(self) -> str:
        if HAS_TTKB:
            try:
                border_col = self.style.colors.get("border")
                if border_col:
                    return border_col
            except Exception:
                pass
            return "#3e444a"
        return "#cbd5e1"

    def _build_header_banner(self, parent: ttk.Frame) -> None:
        banner_bg = self._get_panel_bg(parent)
        accent_orange = "#f97316"
        accent_amber = "#fb923c"
        title_fg = "#f8fafc" if HAS_TTKB else "#0f172a"
        sub_fg = "#94a3b8" if HAS_TTKB else "#475569"

        banner = tk.Frame(
            parent,
            bg=banner_bg,
            highlightthickness=0,
            bd=0,
        )
        banner.pack(fill=X, pady=(0, 8))

        inner = tk.Frame(banner, bg=banner_bg, padx=6, pady=6)
        inner.pack(fill=X)

        if HAS_PIL:
            try:
                ball_pil = self._build_basketball_pil_image(62)
                bg_canvas = Image.new("RGBA", ball_pil.size, _hex_to_rgb(banner_bg) + (255,))
                comp = Image.alpha_composite(bg_canvas, ball_pil)
                self._header_ball_img = ImageTk.PhotoImage(comp)
                ball_lbl = tk.Label(
                    inner,
                    image=self._header_ball_img,
                    bg=banner_bg,
                    bd=0,
                    highlightthickness=0,
                )
                ball_lbl.pack(side=LEFT, padx=(0, 14))
            except Exception:
                self._header_ball_img = None

        title_block = tk.Frame(inner, bg=banner_bg)
        title_block.pack(side=LEFT, fill=X, expand=True)

        top_title_row = tk.Frame(title_block, bg=banner_bg)
        top_title_row.pack(anchor=W)

        tk.Label(
            top_title_row,
            text="BAHS",
            font=("Segoe UI", 17, "bold"),
            fg=title_fg,
            bg=banner_bg,
        ).pack(side=LEFT)

        tk.Label(
            top_title_row,
            text=" · ",
            font=("Segoe UI", 15, "bold"),
            fg=accent_orange,
            bg=banner_bg,
        ).pack(side=LEFT)

        tk.Label(
            top_title_row,
            text="Basketball Highlights Automation Suite",
            font=("Segoe UI", 12, "bold"),
            fg=accent_amber,
            bg=banner_bg,
        ).pack(side=LEFT, padx=(0, 10))

        pill = tk.Label(
            top_title_row,
            text=" AI TRACKING & AUTO-EDIT ",
            font=("Segoe UI", 7, "bold"),
            fg="#ffffff",
            bg="#ea580c",
            padx=6,
            pady=2,
        )
        pill.pack(side=LEFT)

        tk.Label(
            title_block,
            text="Estrazione automatica azioni, tracking YOLO 9:16, montaggio clip, audio mix e grafica overlay",
            font=("Segoe UI", 8),
            fg=sub_fg,
            bg=banner_bg,
        ).pack(anchor=W, pady=(2, 0))

    def _format_status_label(
        self,
        state: str,
        current_step: int | None = None,
        total_steps: int | None = None,
        progress_pct: int | None = None,
    ) -> str:
        base_label = STATUS_STYLES.get(state, STATUS_STYLES["pronto"])["label"]
        if current_step is not None and total_steps is not None and total_steps > 0:
            return f"{base_label} - Step {current_step}/{total_steps}"
        if total_steps is not None and total_steps > 0:
            return f"{base_label} - {total_steps} step"
        return base_label

    def _set_status_state(
        self,
        state: str,
        current_step: int | None = None,
        total_steps: int | None = None,
        progress_pct: int | None = None,
    ) -> None:
        if state not in STATUS_STYLES:
            state = "pronto"
        self.status_state = state
        self.status_current_step = current_step
        self.status_total_steps = total_steps
        self.status_progress_pct = (
            max(0, min(100, int(progress_pct))) if progress_pct is not None else None
        )
        self._pulse_phase = 0.0

        if self._blink_after_id is not None:
            try:
                self.after_cancel(self._blink_after_id)
            except Exception:
                pass
            self._blink_after_id = None

        info = STATUS_STYLES[state]
        if hasattr(self, "status_text_lbl"):
            self.status_text_lbl.configure(
                text=self._format_status_label(
                    state,
                    current_step,
                    total_steps,
                    self.status_progress_pct,
                ),
                fg="#ffffff",
            )

        self._redraw_status_circle(intensity=1.0)

        if info["pulse"]:
            self._schedule_status_pulse()

    def _schedule_status_pulse(self) -> None:
        info = STATUS_STYLES.get(self.status_state, STATUS_STYLES["pronto"])
        if not info["pulse"]:
            self._redraw_status_circle(intensity=1.0)
            return

        def _animate():
            self._blink_after_id = None
            if not STATUS_STYLES.get(self.status_state, {}).get("pulse", False):
                self._redraw_status_circle(intensity=1.0)
                return
            self._pulse_phase = (self._pulse_phase + 0.34) % (2.0 * math.pi)
            intensity = 0.15 + 0.85 * (0.5 * (1.0 + math.cos(self._pulse_phase)))
            self._redraw_status_circle(intensity=intensity)
            self._schedule_status_pulse()

        self._blink_after_id = self.after(55, _animate)

    def _redraw_status_circle(self, intensity: float = 1.0) -> None:
        if not hasattr(self, "status_canvas"):
            return

        info = STATUS_STYLES.get(self.status_state, STATUS_STYLES["pronto"])
        bg = self._get_panel_bg(self.status_canvas.master)
        self.status_canvas.configure(bg=bg)
        self.status_canvas.delete("all")

        cx, cy = 11.0, 11.0
        bezel_outer = "#0f172a" if HAS_TTKB else "#94a3b8"
        bezel_inner = "#334155" if HAS_TTKB else "#cbd5e1"
        off_base = "#1e293b" if HAS_TTKB else "#cbd5e1"

        if info["pulse"] and intensity > 0.2:
            glow_outer = _blend_hex(bg, info["glow"], 0.24 * intensity)
            glow_mid = _blend_hex(bg, info["glow"], 0.45 * intensity)
            r_glow1 = 10.0 + 0.8 * intensity
            r_glow2 = 9.0 + 0.5 * intensity
            self.status_canvas.create_oval(
                cx - r_glow1, cy - r_glow1, cx + r_glow1, cy + r_glow1,
                fill=glow_outer, outline=""
            )
            self.status_canvas.create_oval(
                cx - r_glow2, cy - r_glow2, cx + r_glow2, cy + r_glow2,
                fill=glow_mid, outline=""
            )

        self.status_canvas.create_oval(
            cx - 8.4, cy - 8.4, cx + 8.4, cy + 8.4,
            fill=bezel_outer, outline=bezel_inner, width=1
        )

        rim_col = _blend_hex(off_base, info["dark"], 0.35 + 0.65 * intensity)
        mid_col = _blend_hex(off_base, info["core"], 0.25 + 0.75 * intensity)
        hot_col = _blend_hex(mid_col, info["light"], 0.45 * intensity)

        self.status_canvas.create_oval(
            cx - 6.7, cy - 6.7, cx + 6.7, cy + 6.7,
            fill=rim_col, outline=""
        )
        self.status_canvas.create_oval(
            cx - 5.5, cy - 5.5, cx + 5.5, cy + 5.5,
            fill=mid_col, outline=""
        )
        self.status_canvas.create_oval(
            cx - 3.8, cy - 3.9, cx + 3.1, cy + 3.0,
            fill=hot_col, outline=""
        )

        spec_col = _blend_hex(hot_col, "#ffffff", 0.35 + 0.50 * intensity)
        self.status_canvas.create_oval(
            cx - 4.0, cy - 4.1, cx - 1.1, cy - 1.4,
            fill=spec_col, outline=""
        )

    def _build_adv_step_header(self, parent: ttk.Frame, code: str, color: str, title: str, desc: str) -> ttk.Frame:
        has_desc = bool(desc and desc.strip())
        header = ttk.Frame(parent)
        header.pack(fill=X, pady=(0, 4 if has_desc else 0))

        badge = self._make_step_badge(header, code, color)
        badge.pack(side=LEFT, padx=(0, 8))

        text_col = ttk.Frame(header)
        text_col.pack(side=LEFT, fill=X, expand=True)

        ttk.Label(text_col, text=title, font=("Segoe UI", 9, "bold")).pack(anchor=W)

        if has_desc:
            desc_color = "#9aa5b4" if HAS_TTKB else "#666666"
            bg_col = self._get_panel_bg(text_col)
            desc_lbl = tk.Label(
                text_col,
                text=desc,
                font=("Segoe UI", 8),
                fg=desc_color,
                bg=bg_col,
                anchor=W,
                justify=LEFT,
            )
            desc_lbl.pack(anchor=W, fill=X)
            text_col.bind(
                "<Configure>",
                lambda e, lbl=desc_lbl: lbl.configure(wraplength=max(200, e.width - 6)),
            )

        return header

    def _add_param_guide(self, parent: ttk.Frame, items: list[tuple[str, str, str]]) -> None:
        guide_frame = ttk.Frame(parent)
        guide_frame.pack(fill=X, padx=(38, 0), pady=(5, 0))
        fg_col = "#9aa5b4" if HAS_TTKB else "#555555"
        bg_col = self._get_panel_bg(guide_frame)
        labels: list[tk.Label] = []
        for label, desc, allowed in items:
            line = tk.Label(
                guide_frame,
                text=f"• {label}: {desc}  [{allowed}]",
                font=("Segoe UI", 8),
                fg=fg_col,
                bg=bg_col,
                anchor=W,
                justify=LEFT,
            )
            line.pack(anchor=W, fill=X, pady=0)
            labels.append(line)

        def _update_wrap(event):
            w = max(220, event.width - 8)
            for lbl in labels:
                lbl.configure(wraplength=w)

        guide_frame.bind("<Configure>", _update_wrap)

    def _list_in_videos(self, base_dir: Path) -> list[Path]:
        in_dir = base_dir / "IN"
        if not in_dir.is_dir():
            return []
        result: list[Path] = []
        for p in in_dir.iterdir():
            if p.suffix.lower() not in VIDEO_EXTS:
                continue
            try:
                if p.is_file() and p.stat().st_size > 0:
                    result.append(p)
            except OSError:
                continue
        result.sort()
        return result

    def _has_1080p_clips(self, base_dir: Path, tipo_raw: str) -> bool:
        out_dir = base_dir / "OUT"
        if not out_dir.is_dir():
            return False
        tipo_slug = sanitize_slug(tipo_raw)
        prefix = f"{tipo_slug}_1080P_clip_"
        for p in out_dir.iterdir():
            if p.suffix.lower() != ".mp4":
                continue
            try:
                if not p.is_file() or p.stat().st_size <= 0:
                    continue
            except OSError:
                continue
            if p.name.startswith(prefix):
                return True
            stem_low = p.stem.lower()
            if stem_low.startswith("canestro_") and not stem_low.endswith("_reel"):
                return True
        return False

    def _refresh_in_videos_status(self) -> None:
        root = Path(self.base_dir_var.get().strip() or ".").resolve()
        videos = self._list_in_videos(root)
        if not hasattr(self, "in_status_lbl"):
            return
        count = len(videos)
        if count > 0:
            voce = "video pronto e disponibile" if count == 1 else "video pronti e disponibili"
            icon_img = self._get_ui_icon("movie", color="#38bdf8", size=18)
            self.in_status_lbl.configure(
                text=f" Cartella IN: {count} {voce}",
                image=icon_img if icon_img else "",
                compound=LEFT if icon_img else "none",
            )
        else:
            icon_img = self._get_ui_icon("warning", color="#f59e0b", size=18)
            self.in_status_lbl.configure(
                text=" Cartella IN: 0 video pronti e disponibili",
                image=icon_img if icon_img else "",
                compound=LEFT if icon_img else "none",
            )

    def _upload_videos_to_in(self, auto_start_pipeline: bool = False) -> None:
        if self.worker_thread and self.worker_thread.is_alive():
            messagebox.showwarning(
                "Elaborazione in corso",
                "Attendi o interrompi l'esecuzione corrente prima di caricare video in IN/.",
            )
            return

        root = Path(self.base_dir_var.get().strip() or ".").resolve()
        ensure_project_dirs(root, include_model_dir=True)
        in_dir = root / "IN"
        in_dir.mkdir(parents=True, exist_ok=True)

        filetypes = [
            ("File Video", "*.mp4 *.mov *.avi *.mkv *.m4v *.webm"),
            ("Tutti i file", "*.*"),
        ]
        chosen = filedialog.askopenfilenames(title="Seleziona video da caricare in IN/", filetypes=filetypes)
        if not chosen:
            return

        files_to_copy = [Path(src_str) for src_str in chosen if Path(src_str).is_file()]
        if not files_to_copy:
            return

        self.btn_run_all.configure(state=DISABLED)
        self._set_status_state("in_corso")
        self.worker_thread = threading.Thread(
            target=self._copy_videos_worker,
            args=(in_dir, files_to_copy, auto_start_pipeline),
            daemon=True,
        )
        self.worker_thread.start()

    def _copy_videos_worker(self, in_dir: Path, files_to_copy: list[Path], auto_start_pipeline: bool = False) -> None:
        copied: list[str] = []
        has_error = False
        total_files = len(files_to_copy)
        try:
            for idx, src in enumerate(files_to_copy, start=1):
                pct = int(round(((idx - 1) / max(1, total_files)) * 100.0))
                self._set_status_from_worker("in_corso", progress_pct=pct)
                dest = in_dir / src.name
                self._append_log(f"[IN] Copia in corso ({idx}/{total_files}): {src.name}...\n")
                copy_file_buffered(src, dest)
                copied.append(dest.name)
                done_pct = int(round((idx / max(1, total_files)) * 100.0))
                self._set_status_from_worker("in_corso", progress_pct=done_pct)
        except Exception as exc:
            has_error = True
            self._append_log(f"[IN][ERRORE] Copia video fallita: {exc}\n")
        finally:
            if copied:
                self._append_log(f"[IN] Caricati in IN/: {', '.join(copied)}\n")
            next_state = "errore" if has_error else "pronto"
            self._set_status_from_worker(next_state, progress_pct=None)
            self.after(0, lambda: self._on_upload_finished(auto_start_pipeline and not has_error and bool(copied)))

    def _on_upload_finished(self, auto_start_pipeline: bool = False) -> None:
        self.btn_run_all.configure(state=NORMAL)
        self._refresh_in_videos_status()
        if auto_start_pipeline:
            self.after(50, self._start_full_pipeline)

    def _clear_in_folder(self) -> None:
        if self.worker_thread and self.worker_thread.is_alive():
            messagebox.showwarning(
                "Elaborazione in corso",
                "Attendi o interrompi l'esecuzione corrente prima di svuotare IN/.",
            )
            return

        root = Path(self.base_dir_var.get().strip() or ".").resolve()
        in_dir = root / "IN"
        in_dir.mkdir(parents=True, exist_ok=True)

        items = list(in_dir.iterdir())
        if not items:
            self._refresh_in_videos_status()
            self._append_log("[IN] La cartella IN/ è già vuota.\n")
            return

        confirm = messagebox.askyesno(
            "Pulizia cartella IN/",
            f"Vuoi rimuovere tutti i file e sottocartelle ({len(items)}) presenti in:\n{in_dir}?",
        )
        if not confirm:
            return

        cleanup_temp_paths(items, self._append_log_line)
        self._refresh_in_videos_status()
        self._append_log(f"[IN] Cartella IN/ svuotata ({len(items)} elementi elaborati).\n")

    def _append_log_line(self, msg: str) -> None:
        self._append_log(f"{msg}\n")

    def _clean_workspace_dirs(self) -> None:
        if self.worker_thread and self.worker_thread.is_alive():
            messagebox.showwarning(
                "Elaborazione in corso",
                "Attendi o interrompi l'esecuzione corrente prima di pulire le cartelle.",
            )
            return

        root = Path(self.base_dir_var.get().strip() or ".").resolve()
        ensure_project_dirs(root, include_model_dir=True)

        confirm = messagebox.askyesno(
            "Pulizia cartelle",
            f"Vuoi svuotare le cartelle di lavoro (TMP/, OUT/, FINAL/, LOG/) in:\n{root}\n\n"
            "I file in IN/ e EXTRA/ verranno mantenuti.",
        )
        if not confirm:
            return

        active_log_resolved = self.gui_log_file.resolve() if self.gui_log_file is not None else None
        skipped_active_log = False
        targets = ["TMP", "OUT", "FINAL", "LOG"]
        cleaned_count = 0

        for sub in targets:
            d = root / sub
            if not d.is_dir():
                d.mkdir(parents=True, exist_ok=True)
                continue
            to_remove: list[Path] = []
            for item in d.iterdir():
                try:
                    if active_log_resolved is not None and item.resolve() == active_log_resolved:
                        skipped_active_log = True
                        continue
                except OSError:
                    pass
                to_remove.append(item)
            cleanup_temp_paths(to_remove, self._append_log_line)
            cleaned_count += len(to_remove)
            d.mkdir(parents=True, exist_ok=True)

        msg = f"[CLEAN] Pulizia completata ({cleaned_count} elementi rimossi da TMP/, OUT/, FINAL/, LOG/)."
        if skipped_active_log and self.gui_log_file is not None:
            msg += f" Saltato log attivo: {self.gui_log_file.name}."
        self._append_log(msg + "\n")

    def _is_timestamp_txt_file(self, path: Path) -> bool:
        if not path.is_file() or path.suffix.lower() != ".txt":
            return False
        name_low = path.name.lower()
        return name_low == "timestamps.txt" or "timestamp" in name_low

    def _clean_workspace_dirs_keep_timestamps(self) -> None:
        if self.worker_thread and self.worker_thread.is_alive():
            messagebox.showwarning(
                "Elaborazione in corso",
                "Attendi o interrompi l'esecuzione corrente prima di pulire le cartelle.",
            )
            return

        root = Path(self.base_dir_var.get().strip() or ".").resolve()
        ensure_project_dirs(root, include_model_dir=True)

        confirm = messagebox.askyesno(
            "Pulizia cartelle (but not timestamps)",
            f"Vuoi svuotare le cartelle di lavoro (TMP/, OUT/, FINAL/, LOG/) in:\n{root}\n\n"
            "Verranno mantenuti i file .txt relativi ai timestamp, oltre a IN/ e EXTRA/.",
        )
        if not confirm:
            return

        active_log_resolved = self.gui_log_file.resolve() if self.gui_log_file is not None else None
        skipped_active_log = False
        kept_ts: list[str] = []
        targets = ["TMP", "OUT", "FINAL", "LOG"]
        cleaned_count = 0

        for sub in targets:
            d = root / sub
            if not d.is_dir():
                d.mkdir(parents=True, exist_ok=True)
                continue
            to_remove: list[Path] = []
            for item in d.iterdir():
                try:
                    if active_log_resolved is not None and item.resolve() == active_log_resolved:
                        skipped_active_log = True
                        continue
                except OSError:
                    pass
                if self._is_timestamp_txt_file(item):
                    kept_ts.append(f"{sub}/{item.name}")
                    continue
                to_remove.append(item)
            cleanup_temp_paths(to_remove, self._append_log_line)
            cleaned_count += len(to_remove)
            d.mkdir(parents=True, exist_ok=True)

        msg = (
            f"[CLEAN] Pulizia completata mantenendo i timestamp "
            f"({cleaned_count} elementi rimossi, {len(kept_ts)} file timestamp preservati)."
        )
        if skipped_active_log and self.gui_log_file is not None:
            msg += f" Saltato log attivo: {self.gui_log_file.name}."
        self._append_log(msg + "\n")

    def _scan_extra_folder(self, extra_dir: Path) -> tuple[
        Path | None,
        Path | None,
        dict[str, Path],
    ]:
        if not extra_dir.is_dir():
            return None, None, {}

        preferred_logo: Path | None = None
        exact_logos: list[Path] = []
        preferred_font: Path | None = None
        generic_fonts: list[Path] = []
        role_fonts: dict[str, Path] = {}

        for p in extra_dir.iterdir():
            try:
                if not p.is_file() or p.stat().st_size <= 0:
                    continue
            except OSError:
                continue

            suf_low = p.suffix.lower()
            stem_low = p.stem.lower()

            if suf_low in LOGO_EXTS and stem_low == "logo":
                if p.name.lower() == "logo.png":
                    preferred_logo = p
                exact_logos.append(p)

            if suf_low in FONT_EXTS:
                if p.name.lower() == "font.ttf":
                    preferred_font = p
                generic_fonts.append(p)
                if stem_low in ("font_title", "font_sub_title", "font_summary") and stem_low not in role_fonts:
                    role_fonts[stem_low] = p

        exact_logos.sort()
        generic_fonts.sort()

        logo_path = preferred_logo or (exact_logos[0] if exact_logos else None)
        fallback_font = preferred_font or (generic_fonts[0] if generic_fonts else None)
        return logo_path, fallback_font, role_fonts

    def _find_extra_logo(self, base_dir: Path) -> Path | None:
        logo_path, _, _ = self._scan_extra_folder(base_dir / "EXTRA")
        return logo_path

    def _resolve_role_fonts(self, extra_dir: Path) -> tuple[Path | None, Path | None, Path | None]:
        _, fallback, role_fonts = self._scan_extra_folder(extra_dir)
        return (
            role_fonts.get("font_title") or fallback,
            role_fonts.get("font_sub_title") or fallback,
            role_fonts.get("font_summary") or fallback,
        )

    def _find_extra_music(self, base_dir: Path) -> Path | None:
        music_dir = base_dir / "MUSIC"
        if not music_dir.is_dir():
            return None
        tracks: list[Path] = []
        for p in music_dir.iterdir():
            if p.suffix.lower() not in MUSIC_EXTS:
                continue
            try:
                if p.is_file() and p.stat().st_size > 0:
                    tracks.append(p)
            except OSError:
                continue
        tracks.sort()
        return tracks[0] if tracks else None

    def _load_scaled_photo(
        self,
        file_path: Path,
        max_w: int,
        max_h: int,
        bg_hex: str | None = None,
    ) -> tk.PhotoImage | None:
        if HAS_PIL:
            pil_img = Image.open(file_path)
            if pil_img.mode != "RGBA":
                pil_img = pil_img.convert("RGBA")
            pil_img.thumbnail((max_w, max_h), Image.Resampling.LANCZOS)
            if bg_hex:
                bg_rgba = _hex_to_rgb(bg_hex) + (255,)
                canvas_bg = Image.new("RGBA", pil_img.size, bg_rgba)
                pil_img = Image.alpha_composite(canvas_bg, pil_img)
            return ImageTk.PhotoImage(pil_img)

        tk_img = tk.PhotoImage(file=str(file_path))
        w, h = tk_img.width(), tk_img.height()
        scale = max(1, math.ceil(max(w / max_w, h / max_h)))
        if scale > 1:
            tk_img = tk_img.subsample(scale, scale)
        return tk_img

    def _build_font_preview_photo(
        self,
        font_path: Path,
        sample_text: str = "HIGHLIGHTS · Abc 123",
        box_w: int = 230,
        box_h: int = 40,
    ) -> tk.PhotoImage | None:
        if not HAS_PIL or ImageFont is None:
            return None
        try:
            bg_rgb = _hex_to_rgb("#181b20" if HAS_TTKB else "#f4f6f8") + (255,)
            border_rgb = _hex_to_rgb("#334155" if HAS_TTKB else "#cbd5e1") + (255,)
            fg_rgb = _hex_to_rgb("#f8fafc" if HAS_TTKB else "#111827") + (255,)
            sub_rgb = _hex_to_rgb("#38bdf8" if HAS_TTKB else "#0284c7") + (255,)

            canvas_img = Image.new("RGBA", (box_w, box_h), bg_rgb)
            draw = ImageDraw.Draw(canvas_img)
            draw.rounded_rectangle([0, 0, box_w - 1, box_h - 1], radius=6, outline=border_rgb, width=1)

            chosen_font = None
            for size in range(22, 9, -1):
                try:
                    candidate = ImageFont.truetype(str(font_path), size=size)
                    bbox = draw.textbbox((0, 0), sample_text, font=candidate)
                    tw = bbox[2] - bbox[0]
                    th = bbox[3] - bbox[1]
                    if tw <= box_w - 16 and th <= box_h - 8:
                        chosen_font = candidate
                        break
                except Exception:
                    continue

            if chosen_font is None:
                return None

            bbox = draw.textbbox((0, 0), sample_text, font=chosen_font)
            tw = bbox[2] - bbox[0]
            th = bbox[3] - bbox[1]
            tx = max(8, (box_w - tw) // 2 - bbox[0])
            ty = max(4, (box_h - th) // 2 - bbox[1])
            draw.text((tx, ty), sample_text, font=chosen_font, fill=fg_rgb)
            draw.rectangle([2, box_h - 3, box_w - 3, box_h - 2], fill=sub_rgb)
            return ImageTk.PhotoImage(canvas_img)
        except Exception:
            return None

    def _apply_font_preview_widget(
        self,
        label_widget: tk.Label,
        img_attr: str,
        font_file: Path | None,
        sample_text: str,
    ) -> None:
        if font_file and font_file.is_file():
            preview_img = self._build_font_preview_photo(font_file, sample_text=sample_text, box_w=230, box_h=38)
            if preview_img is not None:
                setattr(self, img_attr, preview_img)
                label_widget.configure(
                    image=preview_img,
                    text="",
                    width=preview_img.width(),
                    height=preview_img.height(),
                )
            else:
                setattr(self, img_attr, None)
                label_widget.configure(
                    image="",
                    text=f"Font: {font_file.name}",
                    font=("Segoe UI", 9, "bold"),
                    width=24,
                    height=2,
                )
        else:
            setattr(self, img_attr, None)
            label_widget.configure(
                image="",
                text="Nessun font",
                font=("Segoe UI", 8),
                width=24,
                height=2,
            )

    def _refresh_asset_tab_previews(
        self,
        logo_file: Path | None,
        font_title_file: Path | None,
        font_sub_file: Path | None,
        font_sum_file: Path | None,
    ) -> None:
        if hasattr(self, "asset_logo_preview_lbl"):
            bg_hex = self._get_panel_bg(self.asset_logo_preview_lbl.master)
            self.asset_logo_preview_lbl.configure(bg=bg_hex)
            if logo_file and logo_file.is_file():
                try:
                    self._asset_tab_logo_img = self._load_scaled_photo(
                        logo_file, max_w=135, max_h=68, bg_hex=bg_hex
                    )
                    if self._asset_tab_logo_img is not None:
                        self.asset_logo_preview_lbl.configure(
                            image=self._asset_tab_logo_img,
                            text="",
                            width=self._asset_tab_logo_img.width(),
                            height=self._asset_tab_logo_img.height(),
                        )
                    else:
                        self.asset_logo_preview_lbl.configure(image="", text=logo_file.name, width=16, height=3)
                except Exception:
                    self._asset_tab_logo_img = None
                    self.asset_logo_preview_lbl.configure(image="", text="Anteprima N/D", width=16, height=3)
            else:
                self._asset_tab_logo_img = None
                self.asset_logo_preview_lbl.configure(image="", text="Nessun logo", width=16, height=3)

        if hasattr(self, "asset_font_title_preview_lbl"):
            self._apply_font_preview_widget(
                self.asset_font_title_preview_lbl,
                "_asset_tab_font_title_img",
                font_title_file,
                "TITOLO · Abc 123",
            )

        if hasattr(self, "asset_font_sub_preview_lbl"):
            self._apply_font_preview_widget(
                self.asset_font_sub_preview_lbl,
                "_asset_tab_font_sub_img",
                font_sub_file,
                "Sottotitolo · Abc 123",
            )

        if hasattr(self, "asset_font_sum_preview_lbl"):
            self._apply_font_preview_widget(
                self.asset_font_sum_preview_lbl,
                "_asset_tab_font_sum_img",
                font_sum_file,
                "Sommario · Abc 123",
            )

    def _stop_music_playback(self) -> None:
        proc = self.audio_proc
        self.audio_proc = None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass
        if self.btn_play_music is not None:
            try:
                self.btn_play_music.configure(text="Ascolta")
            except Exception:
                pass

    def _watch_audio_proc(self, proc: subprocess.Popen) -> None:
        if proc.poll() is None:
            if self.audio_proc is proc:
                self.after(200, lambda: self._watch_audio_proc(proc))
            return
        if self.audio_proc is proc:
            self.audio_proc = None
            if self.btn_play_music is not None:
                try:
                    self.btn_play_music.configure(text="Ascolta")
                except Exception:
                    pass

    def _toggle_music_playback(self) -> None:
        if self.audio_proc is not None and self.audio_proc.poll() is None:
            self._stop_music_playback()
            self._append_log("[MUSIC] Riproduzione anteprima fermata.\n")
            return

        root = Path(self.base_dir_var.get().strip() or ".").resolve()
        music_file = self._find_extra_music(root)
        if not music_file or not music_file.is_file():
            messagebox.showinfo("Nessuna traccia", "Nessun file audio disponibile nella cartella MUSIC/.")
            return

        if shutil.which("ffplay"):
            creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            proc = subprocess.Popen(
                ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", str(music_file)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=creationflags,
            )
            self.audio_proc = proc
            if self.btn_play_music is not None:
                self.btn_play_music.configure(text="Stop")
            self._append_log(f"[MUSIC] Riproduzione anteprima: {music_file.name}\n")
            self.after(200, lambda p=proc: self._watch_audio_proc(p))
        elif os.name == "nt":
            os.startfile(str(music_file))  # type: ignore[attr-defined]
            self._append_log(f"[MUSIC] Aperta traccia con player di sistema: {music_file.name}\n")
        else:
            messagebox.showwarning(
                "Player non disponibile",
                "Installa 'ffplay' (incluso con FFmpeg) per ascoltare la traccia direttamente dalla GUI.",
            )

    def _refresh_extra_assets_status(self) -> None:
        root = Path(self.base_dir_var.get().strip() or ".").resolve()
        extra_dir = root / "EXTRA"

        logo_file, fallback_font, role_fonts = self._scan_extra_folder(extra_dir)
        font_title_file = role_fonts.get("font_title") or fallback_font
        font_sub_file = role_fonts.get("font_sub_title") or fallback_font
        font_sum_file = role_fonts.get("font_summary") or fallback_font
        music_file = self._find_extra_music(root)

        if hasattr(self, "asset_logo_lbl"):
            self.asset_logo_lbl.configure(text=f"Attuale: {logo_file.name}" if logo_file else "Attuale: nessuno")
        if hasattr(self, "asset_font_title_lbl"):
            self.asset_font_title_lbl.configure(
                text=f"Attuale: {font_title_file.name}" if font_title_file else "Attuale: nessuno"
            )
        if hasattr(self, "asset_font_sub_lbl"):
            self.asset_font_sub_lbl.configure(
                text=f"Attuale: {font_sub_file.name}" if font_sub_file else "Attuale: nessuno"
            )
        if hasattr(self, "asset_font_sum_lbl"):
            self.asset_font_sum_lbl.configure(
                text=f"Attuale: {font_sum_file.name}" if font_sum_file else "Attuale: nessuno"
            )
        if hasattr(self, "asset_music_lbl"):
            self.asset_music_lbl.configure(text=f"Attuale: {music_file.name}" if music_file else "Attuale: nessuno")

        self._refresh_asset_tab_previews(logo_file, font_title_file, font_sub_file, font_sum_file)
        self._on_line_color_changed()

        if self.btn_play_music is not None:
            has_music = music_file is not None and music_file.is_file()
            if not has_music:
                self._stop_music_playback()
            self.btn_play_music.configure(state=NORMAL if has_music else DISABLED)

    def _backup_existing_files(self, backup_dir: Path, files_to_backup: list[Path], stamp: str) -> list[str]:
        moved_names: list[str] = []
        seen: set[Path] = set()
        for src in files_to_backup:
            if src in seen or not src.is_file():
                continue
            seen.add(src)
            backup_dir.mkdir(parents=True, exist_ok=True)
            dest_name = f"{src.stem}_{stamp}{src.suffix}"
            dest = backup_dir / dest_name
            counter = 1
            while dest.exists():
                dest = backup_dir / f"{src.stem}_{stamp}_{counter}{src.suffix}"
                counter += 1
            shutil.move(str(src), str(dest))
            moved_names.append(dest.name)
        return moved_names

    def _install_custom_asset(self, kind: str) -> None:
        root = Path(self.base_dir_var.get().strip() or ".").resolve()
        ensure_project_dirs(root, include_model_dir=True)
        extra_dir = root / "EXTRA"
        music_dir = root / "MUSIC"

        if kind == "logo":
            filetypes = [
                ("Immagini Logo", "*.png *.jpg *.jpeg *.webp *.bmp"),
                ("Tutti i file", "*.*"),
            ]
            title_dlg = "Seleziona Logo"
        elif kind in ("font_title", "font_sub_title", "font_summary"):
            filetypes = [
                ("Font", "*.ttf *.otf *.ttc *.woff *.woff2"),
                ("Tutti i file", "*.*"),
            ]
            if kind == "font_title":
                title_dlg = "Seleziona Font Titolo"
            elif kind == "font_sub_title":
                title_dlg = "Seleziona Font Sottotitolo"
            else:
                title_dlg = "Seleziona Font Sommario"
        else:
            filetypes = [
                ("File Audio", "*.mp3 *.wav *.aac *.m4a *.ogg *.flac"),
                ("Tutti i file", "*.*"),
            ]
            title_dlg = "Seleziona Musica"

        chosen_str = filedialog.askopenfilename(title=title_dlg, filetypes=filetypes)
        if not chosen_str:
            return

        src_path = Path(chosen_str)
        if not src_path.is_file():
            return

        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")

        if kind == "logo":
            extra_dir.mkdir(parents=True, exist_ok=True)
            backup_dir = extra_dir / "BACKUP"
            existing_logos = [
                p for p in extra_dir.iterdir()
                if p.is_file() and (p.stem.lower() == "logo" or p.suffix.lower() in LOGO_EXTS)
            ]
            moved = self._backup_existing_files(backup_dir, existing_logos, stamp)
            ext = src_path.suffix.lower() if src_path.suffix.lower() in LOGO_EXTS else ".png"
            target_path = extra_dir / f"logo{ext}"
            copy_file_buffered(src_path, target_path)
            self._refresh_extra_logo()
            self._refresh_extra_assets_status()
            if moved:
                self._append_log(f"[EXTRA] Backup in EXTRA/BACKUP/: {', '.join(moved)}\n")
            self._append_log(f"[EXTRA] Caricato {kind}: {target_path.name}\n")
        elif kind in ("font_title", "font_sub_title", "font_summary"):
            extra_dir.mkdir(parents=True, exist_ok=True)
            backup_dir = extra_dir / "BACKUP"
            existing_role_fonts = [
                p for p in extra_dir.iterdir()
                if p.is_file() and p.stem.lower() == kind and p.suffix.lower() in FONT_EXTS
            ]
            moved = self._backup_existing_files(backup_dir, existing_role_fonts, stamp)
            ext = src_path.suffix.lower() if src_path.suffix.lower() in FONT_EXTS else ".ttf"
            target_path = extra_dir / f"{kind}{ext}"
            copy_file_buffered(src_path, target_path)
            self._refresh_extra_assets_status()
            if moved:
                self._append_log(f"[EXTRA] Backup in EXTRA/BACKUP/: {', '.join(moved)}\n")
            self._append_log(f"[EXTRA] Caricato {kind}: {target_path.name}\n")
        else:
            self._stop_music_playback()
            music_dir.mkdir(parents=True, exist_ok=True)
            old_mp3 = [
                p for p in music_dir.iterdir()
                if p.is_file() and p.suffix.lower() == ".mp3"
            ]
            removed_mp3 = [p.name for p in old_mp3]
            cleanup_temp_paths(old_mp3, self._append_log_line)
            target_path = music_dir / src_path.name
            copy_file_buffered(src_path, target_path)
            self._refresh_extra_assets_status()
            if removed_mp3:
                self._append_log(f"[MUSIC] Rimossi file .mp3 precedenti: {', '.join(removed_mp3)}\n")
            self._append_log(f"[MUSIC] Caricato {kind}: {target_path.name}\n")

    def _refresh_extra_logo(self) -> None:
        if not hasattr(self, "logo_preview_lbl"):
            return
        root = Path(self.base_dir_var.get().strip() or ".").resolve()
        logo_path = self._find_extra_logo(root)
        max_w, max_h = 230, 115
        bg_hex = self._get_panel_bg(self.logo_preview_lbl.master)
        self.logo_preview_lbl.configure(bg=bg_hex)

        if not logo_path:
            self._extra_logo_img = None
            self.logo_preview_lbl.configure(image="", text="No logo.png", width=22, height=5)
            return

        try:
            scaled_img = self._load_scaled_photo(logo_path, max_w=max_w, max_h=max_h, bg_hex=bg_hex)
            if scaled_img is not None:
                self._extra_logo_img = scaled_img
                self.logo_preview_lbl.configure(
                    image=self._extra_logo_img,
                    text="",
                    width=self._extra_logo_img.width(),
                    height=self._extra_logo_img.height(),
                )
            else:
                self._extra_logo_img = None
                self.logo_preview_lbl.configure(image="", text="Logo err", width=22, height=5)
        except Exception:
            self._extra_logo_img = None
            self.logo_preview_lbl.configure(image="", text="Logo err", width=22, height=5)

    def _build_scrollable_container(self, parent: ttk.Frame) -> ttk.Frame:
        panel_bg = self._get_panel_bg(parent)
        wrapper = ttk.Frame(parent)
        wrapper.pack(fill=BOTH, expand=True)

        canvas = tk.Canvas(wrapper, bg=panel_bg, highlightthickness=0, bd=0)
        v_scroll = ttk.Scrollbar(wrapper, orient=tk.VERTICAL, command=canvas.yview)
        h_scroll = ttk.Scrollbar(wrapper, orient=tk.HORIZONTAL, command=canvas.xview)
        canvas.configure(yscrollcommand=v_scroll.set, xscrollcommand=h_scroll.set)

        canvas.grid(row=0, column=0, sticky="nsew")
        v_scroll.grid(row=0, column=1, sticky=NS)
        h_scroll.grid(row=1, column=0, sticky=EW)
        wrapper.rowconfigure(0, weight=1)
        wrapper.columnconfigure(0, weight=1)

        inner = ttk.Frame(canvas)
        win_id = canvas.create_window((0, 0), window=inner, anchor="nw")

        scroll_state = {"needs_v": False, "needs_h": False}

        def _sync_scrollbars(_event=None):
            req_w = inner.winfo_reqwidth()
            req_h = inner.winfo_reqheight()
            vis_w = max(1, canvas.winfo_width())
            vis_h = max(1, canvas.winfo_height())

            target_w = max(vis_w, req_w)
            target_h = max(vis_h, req_h)
            canvas.itemconfigure(win_id, width=target_w, height=target_h)
            canvas.configure(scrollregion=(0, 0, target_w, target_h))

            needs_v = req_h > vis_h + 2
            needs_h = req_w > vis_w + 2
            scroll_state["needs_v"] = needs_v
            scroll_state["needs_h"] = needs_h

            if needs_v:
                v_scroll.grid(row=0, column=1, sticky=NS)
            else:
                v_scroll.grid_remove()
                canvas.yview_moveto(0.0)

            if needs_h:
                h_scroll.grid(row=1, column=0, sticky=EW)
            else:
                h_scroll.grid_remove()
                canvas.xview_moveto(0.0)

        inner.bind("<Configure>", _sync_scrollbars)
        canvas.bind("<Configure>", _sync_scrollbars)

        def _is_inside_log_widget(widget) -> bool:
            if not hasattr(self, "log_text"):
                return False
            cur = widget
            while cur is not None:
                if cur == self.log_text:
                    return True
                cur = getattr(cur, "master", None)
            return False

        def _on_mousewheel(event):
            if _is_inside_log_widget(event.widget):
                return
            if getattr(event, "num", None) == 4:
                delta = -1
            elif getattr(event, "num", None) == 5:
                delta = 1
            else:
                delta = -1 if event.delta > 0 else 1

            if event.state & 0x0001:
                if scroll_state["needs_h"]:
                    canvas.xview_scroll(delta, "units")
                    return "break"
            else:
                if scroll_state["needs_v"]:
                    canvas.yview_scroll(delta, "units")
                    return "break"

        def _bind_wheel(_e):
            canvas.bind_all("<MouseWheel>", _on_mousewheel)
            canvas.bind_all("<Button-4>", _on_mousewheel)
            canvas.bind_all("<Button-5>", _on_mousewheel)

        def _unbind_wheel(_e):
            canvas.unbind_all("<MouseWheel>")
            canvas.unbind_all("<Button-4>")
            canvas.unbind_all("<Button-5>")

        canvas.bind("<Enter>", _bind_wheel)
        canvas.bind("<Leave>", _unbind_wheel)
        inner.bind("<Enter>", _bind_wheel)
        inner.bind("<Leave>", _unbind_wheel)

        return inner

    def _build_ui(self) -> None:
        root_scroll = self._build_scrollable_container(self)
        main_pad = ttk.Frame(root_scroll, padding=10)
        main_pad.pack(fill=BOTH, expand=True)

        self._build_header_banner(main_pad)

        top_box = ttk.LabelFrame(main_pad, text="  Progetto & Risorse di Sistema  ", padding=8)
        top_box.pack(fill=X, pady=(0, 8))

        top_grid = ttk.Frame(top_box)
        top_grid.pack(fill=X)
        top_grid.columnconfigure(0, weight=1)

        left_info = ttk.Frame(top_grid)
        left_info.grid(row=0, column=0, sticky=EW, padx=(0, 14))

        row_dir = ttk.Frame(left_info)
        row_dir.pack(fill=X)
        ttk.Label(row_dir, text="Cartella Base:").pack(side=LEFT, padx=(0, 6))
        ttk.Entry(row_dir, textvariable=self.base_dir_var).pack(side=LEFT, fill=X, expand=True, padx=(0, 6))
        self._btn(
            row_dir,
            "Sfoglia...",
            self._choose_base_dir,
            bootstyle="info-outline",
            icon_name="folder_open",
            icon_color="#38bdf8",
        ).pack(side=LEFT, padx=(0, 4))
        self._btn(
            row_dir,
            "Crea Cartelle",
            self._init_dirs,
            bootstyle="secondary-outline",
            icon_name="create_new_folder",
            icon_color="#94a3b8",
        ).pack(side=LEFT, padx=(0, 8))

        ttk.Label(row_dir, text="Stile Icone:").pack(side=LEFT, padx=(0, 4))
        icon_style_combo = ttk.Combobox(
            row_dir,
            textvariable=self.icon_style_var,
            values=ICON_STYLE_CHOICES,
            state="readonly",
            width=9,
        )
        icon_style_combo.pack(side=LEFT)
        icon_style_combo.bind("<<ComboboxSelected>>", self._on_icon_style_changed)

        self.sys_label = ttk.Label(left_info, text="")
        self.sys_label.pack(anchor=W, pady=(5, 0))

        row_in = ttk.Frame(left_info)
        row_in.pack(fill=X, pady=(4, 0))
        self.in_status_lbl = ttk.Label(row_in, text="Cartella IN: -")
        self.in_status_lbl.pack(side=LEFT, fill=X, expand=True)
        self._btn(
            row_in,
            "Carica Video in IN...",
            self._upload_videos_to_in,
            bootstyle="success-outline",
            icon_name="upload",
            icon_color="#22c55e",
        ).pack(side=LEFT, padx=(0, 4))
        self._btn(
            row_in,
            "Pulisci IN/",
            self._clear_in_folder,
            bootstyle="danger-outline",
            icon_name="delete",
            icon_color="#ef4444",
        ).pack(side=LEFT, padx=(0, 4))
        self._btn(
            row_in,
            "Aggiorna",
            self._refresh_in_videos_status,
            bootstyle="secondary-outline",
            icon_name="refresh",
            icon_color="#94a3b8",
        ).pack(side=LEFT)

        bg_logo = self._get_panel_bg(top_grid)
        self.logo_preview_lbl = tk.Label(
            top_grid,
            text="Logo",
            bg=bg_logo,
            fg="#9aa5b4" if HAS_TTKB else "#555555",
            relief=tk.FLAT,
            bd=0,
            highlightthickness=0,
        )
        self.logo_preview_lbl.grid(row=0, column=1, sticky=NS, padx=(4, 2))

        notebook = ttk.Notebook(main_pad)
        notebook.pack(fill=BOTH, expand=True, pady=(0, 8))

        tab_pipe = ttk.Frame(notebook, padding=8)
        tab_adv = ttk.Frame(notebook, padding=8)
        tab_assets = ttk.Frame(notebook, padding=8)

        icon_pipe = self._get_ui_icon("play_circle", color="#f97316", size=18)
        icon_adv = self._get_ui_icon("tune", color="#38bdf8", size=18)
        icon_assets = self._get_ui_icon("palette", color="#ec4899", size=18)

        notebook.add(tab_pipe, text=" Pipeline & Step ", image=icon_pipe or "", compound=LEFT if icon_pipe else "none")
        notebook.add(tab_adv, text=" Parametri Avanzati ", image=icon_adv or "", compound=LEFT if icon_adv else "none")
        notebook.add(tab_assets, text=" Risorse Personalizzate ", image=icon_assets or "", compound=LEFT if icon_assets else "none")

        self._build_pipeline_tab(tab_pipe)
        self._build_advanced_tab(tab_adv)
        self._build_assets_tab(tab_assets)

        action_bar = ttk.Frame(main_pad)
        action_bar.pack(fill=X, pady=(0, 2))

        self.btn_run_all = self._btn(
            action_bar,
            "Avvia Pipeline Completa",
            self._start_full_pipeline,
            bootstyle="success",
            icon_name="play_arrow",
            icon_color="#ffffff",
        )
        self.btn_run_all.pack(side=LEFT, padx=(0, 6))

        self.btn_stop = self._btn(
            action_bar,
            "Interrompi Pipeline",
            self._stop_process,
            bootstyle="danger",
            icon_name="stop",
            icon_color="#ffffff",
        )
        self.btn_stop.configure(state=DISABLED)
        self.btn_stop.pack(side=LEFT, padx=(0, 12))

        self._btn(
            action_bar,
            "FINAL/",
            lambda: self._open_folder("FINAL"),
            bootstyle="info-outline",
            icon_name="folder",
            icon_color="#38bdf8",
        ).pack(side=LEFT, padx=(0, 4))
        self._btn(
            action_bar,
            "OUT/",
            lambda: self._open_folder("OUT"),
            bootstyle="secondary-outline",
            icon_name="folder",
            icon_color="#94a3b8",
        ).pack(side=LEFT, padx=(0, 4))
        self._btn(
            action_bar,
            "LOG/",
            lambda: self._open_folder("LOG"),
            bootstyle="secondary-outline",
            icon_name="description",
            icon_color="#94a3b8",
        ).pack(side=LEFT, padx=(0, 4))
        self._btn(
            action_bar,
            "Pulisci Cartelle (but not timestamps)",
            self._clean_workspace_dirs_keep_timestamps,
            bootstyle="warning-outline",
            icon_name="auto_delete",
            icon_color="#f59e0b",
        ).pack(side=LEFT, padx=(0, 4))
        self._btn(
            action_bar,
            "Pulisci Log",
            self._clear_log,
            bootstyle="warning-outline",
            icon_name="cleaning_services",
            icon_color="#f59e0b",
        ).pack(side=LEFT, padx=(0, 4))
        self._btn(
            action_bar,
            "Pulisci Cartelle",
            self._clean_workspace_dirs,
            bootstyle="warning-outline",
            icon_name="auto_delete",
            icon_color="#f59e0b",
        ).pack(side=LEFT)

        panel_bg = self._get_panel_bg(action_bar)
        status_holder = tk.Frame(action_bar, bg=panel_bg, bd=0, highlightthickness=0)
        status_holder.pack(side=RIGHT, padx=(8, 2))

        self.status_canvas = tk.Canvas(
            status_holder,
            width=22,
            height=22,
            bg=panel_bg,
            highlightthickness=0,
            bd=0,
        )
        self.status_canvas.pack(side=LEFT, padx=(0, 6))

        self.status_text_lbl = tk.Label(
            status_holder,
            text="Pronto",
            font=("Segoe UI", 9, "bold"),
            fg="#ffffff",
            bg=panel_bg,
        )
        self.status_text_lbl.pack(side=LEFT)

    def _build_pipeline_tab(self, parent: ttk.Frame) -> None:
        cfg = ttk.LabelFrame(parent, text="  Parametri Incontro  ", padding=8)
        cfg.pack(fill=X, pady=(0, 8))

        cfg.columnconfigure(1, weight=1)
        cfg.columnconfigure(3, weight=2)

        ttk.Label(cfg, text="Tipo Incontro:").grid(row=0, column=0, sticky=W, pady=3)
        tipo_combo = ttk.Combobox(
            cfg,
            textvariable=self.tipo_var,
            values=["HIGHLIGHTS", "GAMEDAY", "FRIENDLY MATCH"],
            state="readonly",
            width=24,
        )
        tipo_combo.grid(row=0, column=1, sticky=W, padx=(8, 16), pady=3)
        tipo_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_tipo_changed())

        ttk.Label(cfg, text="Formato Output:").grid(row=0, column=2, sticky=W, pady=3)
        fmt_row = ttk.Frame(cfg)
        fmt_row.grid(row=0, column=3, sticky=W, padx=(8, 0), pady=3)

        self.fmt_combo = ttk.Combobox(
            fmt_row,
            textvariable=self.formato_var,
            values=["1080P", "REEL"],
            state="readonly",
            width=12,
        )
        self.fmt_combo.pack(side=LEFT)

        self.fmt_hint_label = ttk.Label(fmt_row, text="")
        self.fmt_hint_label.pack(side=LEFT, padx=(6, 0))

        ttk.Label(cfg, text="Sottotitolo overlay:").grid(row=1, column=0, sticky=W, pady=3)
        ttk.Entry(cfg, textvariable=self.sottotitolo_var).grid(row=1, column=1, sticky=EW, padx=(8, 16), pady=3)

        ttk.Label(cfg, text="Sommario overlay:").grid(row=1, column=2, sticky=W, pady=3)
        ttk.Entry(cfg, textvariable=self.sommario_var).grid(row=1, column=3, sticky=EW, padx=(8, 0), pady=3)

        steps_box = ttk.LabelFrame(parent, text="  Esecuzione Singolo Step  ", padding=6)
        steps_box.pack(fill=X, pady=(0, 8))

        for idx, (script_name, code, color, title, desc, _is_interactive) in enumerate(ALL_STEP_SCRIPTS):
            r, c = divmod(idx, 2)
            row_frame = ttk.Frame(steps_box, padding=(4, 2))
            row_frame.grid(row=r, column=c, sticky=EW, padx=4, pady=2)
            row_frame.columnconfigure(1, weight=1)

            badge = self._make_step_badge(row_frame, code, color)
            badge.grid(row=0, column=0, rowspan=2, sticky=W, padx=(0, 8))

            title_lbl = ttk.Label(row_frame, text=title, font=("Segoe UI", 9, "bold"))
            title_lbl.grid(row=0, column=1, sticky=W)

            desc_color = "#9aa5b4" if HAS_TTKB else "#666666"
            desc_bg = self._get_panel_bg(row_frame)
            desc_lbl = tk.Label(
                row_frame,
                text=desc,
                font=("Segoe UI", 8),
                fg=desc_color,
                bg=desc_bg,
                anchor=W,
            )
            desc_lbl.grid(row=1, column=1, sticky=EW)

            self._btn(
                row_frame,
                "Esegui",
                command=lambda s=script_name: self._start_single_step(s),
                bootstyle="primary-outline",
                icon_name="play_arrow",
                icon_color="#38bdf8",
                icon_size=16,
            ).grid(row=0, column=2, rowspan=2, padx=(8, 0))

        steps_box.columnconfigure(0, weight=1, uniform="steps_col")
        steps_box.columnconfigure(1, weight=1, uniform="steps_col")

        log_box = ttk.LabelFrame(parent, text="  Output Elaborazione  ", padding=8)
        log_box.pack(fill=BOTH, expand=True)

        bg_log = "#0d1117" if HAS_TTKB else "#111111"
        fg_log = "#e6edf3" if HAS_TTKB else "#f0f0f0"

        self.log_text = tk.Text(
            log_box,
            height=9,
            wrap=tk.NONE,
            font=("Consolas", 9),
            bg=bg_log,
            fg=fg_log,
            insertbackground=fg_log,
            relief=tk.FLAT,
            state=DISABLED,
        )
        y_scroll = ttk.Scrollbar(log_box, orient=tk.VERTICAL, command=self.log_text.yview)
        x_scroll = ttk.Scrollbar(log_box, orient=tk.HORIZONTAL, command=self.log_text.xview)
        self.log_text.configure(yscrollcommand=y_scroll.set, xscrollcommand=x_scroll.set)

        self.log_text.grid(row=0, column=0, sticky="nsew")
        y_scroll.grid(row=0, column=1, sticky=NS)
        x_scroll.grid(row=1, column=0, sticky=EW)
        log_box.rowconfigure(0, weight=1)
        log_box.columnconfigure(0, weight=1)

    def _build_advanced_tab(self, parent: ttk.Frame) -> None:
        grid_wrap = ttk.Frame(parent)
        grid_wrap.pack(fill=BOTH, expand=True)
        grid_wrap.columnconfigure(0, weight=1, uniform="adv_col")
        grid_wrap.columnconfigure(1, weight=1, uniform="adv_col")

        ts_box = ttk.LabelFrame(grid_wrap, padding=8)
        ts_box.grid(row=0, column=0, sticky="nsew", padx=(0, 5), pady=(0, 6))
        self._build_adv_step_header(
            ts_box,
            "03",
            "#f59e0b",
            "Identifica Timestamp",
            "Velocità riproduzione durante la marcatura dal vivo",
        )
        ts_ctrls = ttk.Frame(ts_box)
        ts_ctrls.pack(fill=X, padx=(38, 0))
        ttk.Label(ts_ctrls, text="Velocità:").pack(side=LEFT)
        ttk.Combobox(
            ts_ctrls,
            textvariable=self.ts_speed_var,
            values=["1.0", "2.0", "4.0"],
            state="readonly",
            width=7,
        ).pack(side=LEFT, padx=(6, 0))
        self._add_param_guide(ts_box, [
            ("Velocità", "Moltiplica la velocità del player OpenCV", "1.0, 2.0, 4.0"),
        ])

        split_box = ttk.LabelFrame(grid_wrap, padding=8)
        split_box.grid(row=0, column=1, sticky="nsew", padx=(5, 0), pady=(0, 6))
        self._build_adv_step_header(
            split_box,
            "04",
            "#ef4444",
            "Taglio Clip",
            "Margine in secondi prima e dopo ogni timestamp salvato",
        )
        split_ctrls = ttk.Frame(split_box)
        split_ctrls.pack(fill=X, padx=(38, 0))
        ttk.Label(split_ctrls, text="Prima (s):").pack(side=LEFT)
        ttk.Entry(split_ctrls, textvariable=self.before_var, width=7).pack(side=LEFT, padx=(4, 14))
        ttk.Label(split_ctrls, text="Dopo (s):").pack(side=LEFT)
        ttk.Entry(split_ctrls, textvariable=self.after_var, width=7).pack(side=LEFT, padx=(4, 0))
        self._add_param_guide(split_box, [
            ("Prima / Dopo (s)", "Secondi di anticipo (>= 0.0, def. 3.0) e coda (> 0.0, def. 3.0) sul timestamp", "0.0 - 20.0"),
        ])

        yolo_box = ttk.LabelFrame(grid_wrap, padding=8)
        yolo_box.grid(row=1, column=0, columnspan=2, sticky="nsew", pady=(0, 6))
        self._build_adv_step_header(
            yolo_box,
            "05",
            "#a855f7",
            "Converti REEL (YOLO)",
            "Modello obbligatorio da menu a tendina, dispositivo, soglie, risoluzione inferenza, smoothing e log verbose su Excel in LOG/",
        )
        yolo_ctrls = ttk.Frame(yolo_box)
        yolo_ctrls.pack(fill=X, padx=(38, 0))
        ttk.Label(yolo_ctrls, text="Modello:").pack(side=LEFT)
        self.model_var.set(_sanitize_yolo_model_choice(self.model_var.get()))
        model_combo = ttk.Combobox(
            yolo_ctrls,
            textvariable=self.model_var,
            values=YOLO_MODEL_CHOICES,
            state="readonly",
            width=12,
        )
        model_combo.pack(side=LEFT, padx=(4, 10))
        model_combo.bind(
            "<<ComboboxSelected>>",
            lambda _e: self.model_var.set(_sanitize_yolo_model_choice(self.model_var.get())),
        )
        ttk.Label(yolo_ctrls, text="Device:").pack(side=LEFT)
        ttk.Entry(yolo_ctrls, textvariable=self.device_var, width=8).pack(side=LEFT, padx=(4, 10))
        ttk.Label(yolo_ctrls, text="Conf:").pack(side=LEFT)
        ttk.Entry(yolo_ctrls, textvariable=self.conf_var, width=6).pack(side=LEFT, padx=(4, 10))
        ttk.Label(yolo_ctrls, text="Alpha:").pack(side=LEFT)
        ttk.Entry(yolo_ctrls, textvariable=self.alpha_var, width=6).pack(side=LEFT, padx=(4, 10))
        ttk.Label(yolo_ctrls, text="Gap:").pack(side=LEFT)
        ttk.Entry(yolo_ctrls, textvariable=self.gap_var, width=5).pack(side=LEFT, padx=(4, 10))
        ttk.Label(yolo_ctrls, text="Imgsz:").pack(side=LEFT)
        ttk.Combobox(
            yolo_ctrls,
            textvariable=self.imgsz_var,
            values=["1280", "960", "640", "auto"],
            width=7,
        ).pack(side=LEFT, padx=(4, 12))
        if HAS_TTKB:
            ttk.Checkbutton(
                yolo_ctrls,
                text="Verbose logs (Excel in LOG/)",
                variable=self.verbose_logs_var,
                bootstyle="round-toggle",
            ).pack(side=LEFT)
        else:
            ttk.Checkbutton(
                yolo_ctrls,
                text="Verbose logs (Excel in LOG/)",
                variable=self.verbose_logs_var,
            ).pack(side=LEFT)
        self._add_param_guide(yolo_box, [
            (
                "Modello / Device",
                "Più grande il modello (n→x): +precisione, +tempi e VRAM; device (auto/cuda/cpu) sceglie GPU/CPU (scarica da GitHub se manca in EXTRA/MODEL/)",
                "yolo26n..x.pt | auto/cuda/cpu",
            ),
            (
                "Conf / Alpha / Gap",
                "+Conf: -falsi positivi, +buchi; +Alpha: camera +reattiva, -fluida; +Gap: copre buchi +lunghi, interpolazione -precisa",
                "Conf 0.01-1.0 (0.40) | Alpha 0.05-1.0 (0.10) | Gap >=1 (60)",
            ),
            (
                "Imgsz / Verbose logs",
                "Imgsz più alto: rileva meglio palloni piccoli/lontani ma più lento; Verbose logs genera log dettagliato e report .xlsx in LOG/",
                "320-1920 o auto (def. 1280) | Verbose logs ON/OFF",
            ),
        ])

        merge_box = ttk.LabelFrame(grid_wrap, padding=8)
        merge_box.grid(row=2, column=0, sticky="nsew", padx=(0, 5))
        self._build_adv_step_header(
            merge_box,
            "06",
            "#10b981",
            "Unisci Clip",
            "Effetto di transizione tra clip (wiki FFmpeg Xfade), anteprima in loop, flash e nome file",
        )

        merge_body = ttk.Frame(merge_box)
        merge_body.pack(fill=X, padx=(38, 0))

        merge_left = ttk.Frame(merge_body)
        merge_left.pack(side=LEFT, fill=X, expand=True)

        merge_ctrls = ttk.Frame(merge_left)
        merge_ctrls.pack(fill=X)
        ttk.Label(merge_ctrls, text="Effetto:").pack(side=LEFT)
        ttk.Combobox(
            merge_ctrls,
            textvariable=self.transition_var,
            values=TRANSITION_CHOICES,
            state="readonly",
            width=16,
        ).pack(side=LEFT, padx=(6, 0))

        merge_toggles = ttk.Frame(merge_left)
        merge_toggles.pack(fill=X, pady=(6, 0))
        if HAS_TTKB:
            ttk.Checkbutton(
                merge_toggles,
                text="Flash canestro",
                variable=self.flash_var,
                bootstyle="round-toggle",
            ).pack(side=LEFT, padx=(0, 10))
            ttk.Checkbutton(
                merge_toggles,
                text="No fade",
                variable=self.no_fade_var,
                bootstyle="round-toggle",
            ).pack(side=LEFT)
        else:
            ttk.Checkbutton(
                merge_toggles,
                text="Flash canestro",
                variable=self.flash_var,
            ).pack(side=LEFT, padx=(0, 10))
            ttk.Checkbutton(
                merge_toggles,
                text="No fade",
                variable=self.no_fade_var,
            ).pack(side=LEFT)

        self.transition_preview = TransitionPreviewBox(
            merge_body,
            transition_var=self.transition_var,
            flash_var=self.flash_var,
            width=136,
            height=74,
        )
        self.transition_preview.pack(side=RIGHT, padx=(10, 0))

        self._add_param_guide(merge_box, [
            ("Effetti Xfade", "Tutti gli effetti della wiki FFmpeg Xfade + cycle_mix e basket_flash", "54 effetti disponibili"),
            ("Anteprima loop", "Ciclo continuo dell'effetto selezionato (Clip A -> Clip B)", "aggiornamento live"),
        ])

        overlay_box = ttk.LabelFrame(grid_wrap, padding=8)
        overlay_box.grid(row=2, column=1, sticky="nsew", padx=(5, 0))
        self._build_adv_step_header(
            overlay_box,
            "11",
            "#06b6d4",
            "Testo + Logo",
            "Durata banner, dimensioni font separate (1080P / REEL) e animazioni",
        )

        overlay_body = ttk.Frame(overlay_box)
        overlay_body.pack(fill=X, padx=(38, 0))
        overlay_body.columnconfigure(1, weight=1)

        ttk.Label(overlay_body, text="Durata (s):").grid(row=0, column=0, sticky=W, pady=(0, 4))
        dur_row = ttk.Frame(overlay_body)
        dur_row.grid(row=0, column=1, sticky=EW, pady=(0, 4))
        ttk.Entry(dur_row, textvariable=self.duration_var, width=8).pack(side=LEFT)

        eff_specs = [
            ("Titolo:", self.title_effect_var),
            ("Sottotitolo:", self.subtitle_effect_var),
            ("Sommario:", self.summary_effect_var),
        ]
        for idx_eff, (lbl_txt, var_obj) in enumerate(eff_specs, start=1):
            ttk.Label(overlay_body, text=lbl_txt).grid(row=idx_eff, column=0, sticky=W, pady=(0, 4))
            ttk.Combobox(
                overlay_body,
                textvariable=var_obj,
                values=list(TEXT_EFFECT_LABELS.keys()),
                state="readonly",
            ).grid(row=idx_eff, column=1, sticky=EW, pady=(0, 4))

        fs_grid = ttk.Frame(overlay_body)
        fs_grid.grid(row=4, column=0, columnspan=2, sticky=EW, pady=(2, 0))
        for col_i in (1, 2, 3):
            fs_grid.columnconfigure(col_i, weight=1, uniform="fs_col")

        ttk.Label(fs_grid, text="Formato", font=("Segoe UI", 8, "bold")).grid(row=0, column=0, sticky=W, padx=(0, 6))
        ttk.Label(fs_grid, text="Titolo", font=("Segoe UI", 8, "bold")).grid(row=0, column=1, sticky=W, padx=3)
        ttk.Label(fs_grid, text="Sottotitolo", font=("Segoe UI", 8, "bold")).grid(row=0, column=2, sticky=W, padx=3)
        ttk.Label(fs_grid, text="Sommario", font=("Segoe UI", 8, "bold")).grid(row=0, column=3, sticky=W, padx=3)

        ttk.Label(fs_grid, text="1080P:").grid(row=1, column=0, sticky=W, padx=(0, 6), pady=(2, 0))
        ttk.Combobox(
            fs_grid,
            textvariable=self.fhd_title_fontsize_var,
            values=FONT_SIZE_CHOICES,
            width=6,
        ).grid(row=1, column=1, sticky=EW, padx=3, pady=(2, 0))
        ttk.Combobox(
            fs_grid,
            textvariable=self.fhd_subtitle_fontsize_var,
            values=FONT_SIZE_CHOICES,
            width=6,
        ).grid(row=1, column=2, sticky=EW, padx=3, pady=(2, 0))
        ttk.Combobox(
            fs_grid,
            textvariable=self.fhd_summary_fontsize_var,
            values=FONT_SIZE_CHOICES,
            width=6,
        ).grid(row=1, column=3, sticky=EW, padx=3, pady=(2, 0))

        ttk.Label(fs_grid, text="REEL:").grid(row=2, column=0, sticky=W, padx=(0, 6), pady=(3, 0))
        ttk.Combobox(
            fs_grid,
            textvariable=self.reel_title_fontsize_var,
            values=FONT_SIZE_CHOICES,
            width=6,
        ).grid(row=2, column=1, sticky=EW, padx=3, pady=(3, 0))
        ttk.Combobox(
            fs_grid,
            textvariable=self.reel_subtitle_fontsize_var,
            values=FONT_SIZE_CHOICES,
            width=6,
        ).grid(row=2, column=2, sticky=EW, padx=3, pady=(3, 0))
        ttk.Combobox(
            fs_grid,
            textvariable=self.reel_summary_fontsize_var,
            values=FONT_SIZE_CHOICES,
            width=6,
        ).grid(row=2, column=3, sticky=EW, padx=3, pady=(3, 0))

        self._add_param_guide(overlay_box, [
            ("Font 1080P / REEL", "Auto = default formato (1080P: 80/64/44, REEL: 80/54/38)", "Auto, 12-240"),
            ("Effetto testo", "Default: A blocchi (stile Canva); disponibili dissolvenze, scorrimento o statico", "def. 15.0s"),
        ])

    def _build_assets_tab(self, parent: ttk.Frame) -> None:
        specs = [
            ("logo", "LG", "#06b6d4", "Logo Squadra / Evento", "asset_logo_lbl", "asset_logo_preview_lbl"),
            ("font_title", "FT", "#a855f7", "Font Titolo (font_title)", "asset_font_title_lbl", "asset_font_title_preview_lbl"),
            ("font_sub_title", "FS", "#8b5cf6", "Font Sottotitolo (font_sub_title)", "asset_font_sub_lbl", "asset_font_sub_preview_lbl"),
            ("font_summary", "FM", "#6366f1", "Font Sommario (font_summary)", "asset_font_sum_lbl", "asset_font_sum_preview_lbl"),
            ("line_color", "LN", "#22c55e", "Colore Linea di Separazione", "asset_line_color_lbl", "asset_line_color_preview"),
            ("music", "MS", "#ec4899", "Musica di Sottofondo", "asset_music_lbl", None),
        ]

        muted_color = "#9aa5b4" if HAS_TTKB else "#666666"
        preview_bg = self._get_panel_bg(parent)

        for kind, code, color, title, lbl_attr, preview_attr in specs:
            box = ttk.LabelFrame(parent, padding=(10, 5))
            box.pack(fill=X, pady=(0, 5))

            row = ttk.Frame(box)
            row.pack(fill=X)

            badge = self._make_step_badge(row, code, color)
            badge.pack(side=LEFT, padx=(0, 10))

            info_col = ttk.Frame(row)
            info_col.pack(side=LEFT, fill=X, expand=True)

            ttk.Label(info_col, text=title, font=("Segoe UI", 9, "bold")).pack(anchor=W)

            status_lbl = tk.Label(
                info_col,
                text="Attuale: -",
                font=("Segoe UI", 8),
                fg=muted_color,
                bg=self._get_panel_bg(info_col),
                anchor=W,
            )
            status_lbl.pack(anchor=W, pady=(1, 0))
            setattr(self, lbl_attr, status_lbl)

            if kind == "line_color":
                color_combo = ttk.Combobox(
                    row,
                    textvariable=self.line_color_var,
                    values=list(LINE_COLOR_CHOICES.keys()),
                    state="readonly",
                    width=26,
                )
                color_combo.pack(side=RIGHT, padx=(8, 0))
                color_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_line_color_changed())

                line_prev = tk.Canvas(
                    row,
                    width=100,
                    height=34,
                    bg=preview_bg,
                    highlightthickness=0,
                    bd=0,
                )
                line_prev.pack(side=RIGHT, padx=(8, 4))
                setattr(self, preview_attr, line_prev)
                continue

            self._btn(
                row,
                "Carica...",
                command=lambda k=kind: self._install_custom_asset(k),
                bootstyle="info-outline",
                icon_name="upload",
                icon_color="#38bdf8",
            ).pack(side=RIGHT, padx=(8, 0))

            if preview_attr:
                prev_lbl = tk.Label(
                    row,
                    text="Anteprima",
                    bg=preview_bg,
                    fg=muted_color,
                    relief=tk.FLAT,
                    bd=0,
                    highlightthickness=0,
                )
                prev_lbl.pack(side=RIGHT, padx=(8, 4))
                setattr(self, preview_attr, prev_lbl)
            elif kind == "music":
                self.btn_play_music = self._btn(
                    row,
                    "Ascolta",
                    self._toggle_music_playback,
                    bootstyle="success-outline",
                    icon_name="play_arrow",
                    icon_color="#22c55e",
                )
                self.btn_play_music.pack(side=RIGHT, padx=(6, 4))

        self._refresh_extra_assets_status()

    def _on_tipo_changed(self) -> None:
        tipo = self.tipo_var.get()
        is_highlights = tipo == "HIGHLIGHTS"

        if is_highlights:
            self.fmt_combo.configure(state="readonly")
            self.fmt_hint_label.configure(text="")
        else:
            self.formato_var.set("1080P")
            self.fmt_combo.configure(state=DISABLED)
            self.fmt_hint_label.configure(text="(fisso 1080P)")

    def _effective_tipo(self) -> str:
        return self.tipo_var.get().strip() or DEFAULT_TOP_TEXT

    def _effective_formato(self) -> str:
        if self.tipo_var.get() != "HIGHLIGHTS":
            return "1080P"
        return normalize_format(self.formato_var.get())

    def _choose_base_dir(self) -> None:
        chosen = filedialog.askdirectory(initialdir=self.base_dir_var.get() or ".")
        if chosen:
            self._stop_music_playback()
            self.gui_log_file = None
            self.base_dir_var.set(chosen)
            self._load_settings()
            self._on_tipo_changed()
            self._refresh_system_info()
            self._refresh_in_videos_status()
            self._refresh_extra_logo()
            self._refresh_extra_assets_status()

    def _init_dirs(self) -> None:
        root = Path(self.base_dir_var.get().strip() or ".").resolve()
        ensure_project_dirs(root, include_model_dir=True)
        (root / "EXTRA" / "BACKUP").mkdir(parents=True, exist_ok=True)
        (root / "MUSIC").mkdir(parents=True, exist_ok=True)
        self._refresh_in_videos_status()
        self._refresh_extra_logo()
        self._refresh_extra_assets_status()
        self._append_log(f"[GUI] Cartelle inizializzate in: {root}\n")

    def _refresh_system_info(self) -> None:
        res = compute_system_resources()
        icon_cpu = self._get_ui_icon("memory", color="#38bdf8", size=17)
        extra = {"image": icon_cpu, "compound": LEFT} if icon_cpu else {}
        self.sys_label.configure(
            text=(
                f" CPU: {res['threads']} thread ({res['cores']} core)   ·   "
                f"RAM disp.: {res['ram_avail']}/{res['ram_tot']} GB   ·   "
                f"Worker: {res['max_workers']}   ·   "
                f"Preset: {res['preset']}"
            ),
            **extra,
        )

    def _open_folder(self, sub: str) -> None:
        root = Path(self.base_dir_var.get().strip() or ".").resolve()
        target = root / sub
        target.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            os.startfile(str(target))  # type: ignore[attr-defined]

    def _clear_log(self) -> None:
        self.log_text.configure(state=NORMAL)
        self.log_text.delete("1.0", tk.END)
        self.log_text.configure(state=DISABLED)
        if not (self.worker_thread and self.worker_thread.is_alive()):
            self._set_status_state("pronto")

        root = Path(self.base_dir_var.get().strip() or ".").resolve()
        log_dir = root / "LOG"
        log_dir.mkdir(parents=True, exist_ok=True)

        for h in list(logging.getLogger("BAHS_GUI").handlers):
            try:
                h.close()
                logging.getLogger("BAHS_GUI").removeHandler(h)
            except Exception:
                pass

        log_items = list(log_dir.iterdir())
        cleanup_temp_paths(log_items, self._append_log_line)
        removed_files = len(log_items)

        self.gui_log_file = None
        self._append_log(f"[GUI] Log pulito ({removed_files} file/elementi elaborati in LOG/).\n")

        try:
            logger, log_file = setup_step_logger(log_dir, "BAHS_GUI")
            self.gui_log_file = log_file
            logger.info("[BAHS_GUI] Log pulito dall'utente.")
        except Exception as exc:
            self._append_log(f"[GUI][WARN] Impossibile ricreare il file di log: {exc}\n")

    def _append_log(self, text: str) -> None:
        self.log_queue.put(text)

    def _set_status_from_worker(
        self,
        state: str,
        current_step: int | None = None,
        total_steps: int | None = None,
        progress_pct: int | None = None,
    ) -> None:
        self.status_queue.put((state, current_step, total_steps, progress_pct))

    def _poll_log_queue(self) -> None:
        try:
            while True:
                msg = self.log_queue.get_nowait()
                self.log_text.configure(state=NORMAL)
                self.log_text.insert(tk.END, msg)
                self.log_text.see(tk.END)
                self.log_text.configure(state=DISABLED)
        except queue.Empty:
            pass

        try:
            while True:
                st, cur_s, tot_s, pct = self.status_queue.get_nowait()
                self._set_status_state(st, cur_s, tot_s, pct)
        except queue.Empty:
            pass

        self.after(60, self._poll_log_queue)

    def _build_script_cmd(self, script_name: str, base_dir: Path) -> list[str]:
        script_path = Path(__file__).resolve().parent / script_name
        tipo_raw = self._effective_tipo()
        fmt_slug = self._effective_formato()
        sottotitolo = self.sottotitolo_var.get().strip() or DEFAULT_SUB_TEXT
        sommario = self.sommario_var.get().strip()

        cmd = [sys.executable, str(script_path), "--base-dir", str(base_dir)]

        if script_name == "02_BAHS_merge-originals-ALL.py":
            cmd.extend(["--tipo", tipo_raw, "--formato", fmt_slug, "--auto"])
        elif script_name == "03_BAHS_identify-timestamps-ALL.py":
            cmd.extend(["--tipo", tipo_raw, "--formato", fmt_slug, "--speed", self.ts_speed_var.get().strip() or "1.0"])
        elif script_name == "04_BAHS_split-original-ALL.py":
            cmd.extend([
                "--tipo", tipo_raw,
                "--formato", fmt_slug,
                "--before", self.before_var.get().strip() or "3.0",
                "--after", self.after_var.get().strip() or "3.0",
                "--auto",
            ])
        elif script_name == "05_BAHS_convert-clips-REEL.py":
            selected_model = _sanitize_yolo_model_choice(self.model_var.get())
            self.model_var.set(selected_model)
            cmd.extend([
                "--tipo", tipo_raw,
                "--model", selected_model,
                "--device", self.device_var.get().strip() or "auto",
                "--conf", self.conf_var.get().strip() or "0.40",
                "--alpha", self.alpha_var.get().strip() or "0.10",
                "--gap-frames", self.gap_var.get().strip() or "60",
                "--auto",
            ])
            imgsz_val = self.imgsz_var.get().strip().lower()
            if imgsz_val and imgsz_val != "auto":
                cmd.extend(["--imgsz", imgsz_val])
            if self.verbose_logs_var.get():
                cmd.append("--verbose")
        elif script_name == "06_BAHS_merge-clips-ALL.py":
            cmd.extend([
                "--tipo", tipo_raw,
                "--formato", fmt_slug,
                "--transition", self.transition_var.get().strip() or "fade",
                "--auto",
            ])
            if self.flash_var.get():
                cmd.append("--flash")
            if self.no_fade_var.get():
                cmd.append("--no-fade")
        elif script_name == "07_BAHS_add-music-overlay-ALL.py":
            cmd.extend(["--tipo", tipo_raw, "--formato", fmt_slug, "--auto"])
        elif script_name == "11_BAHS_add-text-logo-overlay-ALL.py":
            title_eff_code = self._effective_text_effect(self.title_effect_var.get(), "a_blocchi")
            sub_eff_code = self._effective_text_effect(self.subtitle_effect_var.get(), "a_blocchi")
            sum_eff_code = self._effective_text_effect(self.summary_effect_var.get(), "a_blocchi")
            cmd.extend([
                "--tipo", tipo_raw,
                "--sottotitolo", sottotitolo,
                "--sommario", sommario,
                "--formato", fmt_slug,
                "--duration", self.duration_var.get().strip() or "15.0",
                "--line-color", self._effective_line_color_hex(),
                "--title-effect", title_eff_code,
                "--subtitle-effect", sub_eff_code,
                "--summary-effect", sum_eff_code,
                "--auto",
            ])
            title_fs, sub_fs, sum_fs = self._active_font_size_triple(fmt_slug)
            if title_fs.isdigit() and int(title_fs) > 0:
                cmd.extend(["--title-fontsize", title_fs])
            if sub_fs.isdigit() and int(sub_fs) > 0:
                cmd.extend(["--subtitle-fontsize", sub_fs])
            if sum_fs.isdigit() and int(sum_fs) > 0:
                cmd.extend(["--summary-fontsize", sum_fs])

        return cmd

    def _compute_pipeline_steps(self, base_dir: Path) -> list[str]:
        tipo_raw = self._effective_tipo()
        fmt_slug = self._effective_formato()
        tipo_slug = sanitize_slug(tipo_raw)
        is_highlights = tipo_raw.upper() == "HIGHLIGHTS"
        skip_music = tipo_raw.upper() in NO_MUSIC_TYPES

        if not is_highlights:
            steps = ["02_BAHS_merge-originals-ALL.py"]
            if not skip_music:
                steps.append("07_BAHS_add-music-overlay-ALL.py")
            steps.append("11_BAHS_add-text-logo-overlay-ALL.py")
            return steps

        out_dir = base_dir / "OUT"
        ts_specific = out_dir / f"{tipo_slug}_{fmt_slug}_timestamps.txt"
        ts_generic = out_dir / "timestamps.txt"
        has_ts = has_valid_timestamps(ts_specific) or has_valid_timestamps(ts_generic)

        steps: list[str] = ["02_BAHS_merge-originals-ALL.py"]
        if not has_ts:
            steps.append("03_BAHS_identify-timestamps-ALL.py")
        steps.append("04_BAHS_split-original-ALL.py")
        if fmt_slug == "REEL":
            steps.append("05_BAHS_convert-clips-REEL.py")
        steps.append("06_BAHS_merge-clips-ALL.py")
        if not skip_music:
            steps.append("07_BAHS_add-music-overlay-ALL.py")
        steps.append("11_BAHS_add-text-logo-overlay-ALL.py")
        return steps

    def _ensure_in_videos_before_run(self, base_dir: Path, scripts: list[str]) -> bool:
        self._refresh_in_videos_status()
        if self._list_in_videos(base_dir):
            return True

        tipo_raw = self._effective_tipo()
        fmt_slug = self._effective_formato()

        if (
            len(scripts) == 1
            and scripts[0] == "05_BAHS_convert-clips-REEL.py"
            and fmt_slug == "REEL"
            and self._has_1080p_clips(base_dir, tipo_raw)
        ):
            self._append_log(
                "[IN] Cartella IN/ vuota, ma trovate clip 1080P pronte in OUT/: avvio diretto step 05 REEL.\n"
            )
            return True

        wants_upload = messagebox.askyesno(
            "Nessun video in IN/",
            "La cartella IN/ non contiene alcun video sorgente.\n\n"
            "Vuoi selezionare e caricare ora uno o più video in IN/ prima di avviare l'elaborazione?",
        )
        if not wants_upload:
            self._append_log("[GUI] Esecuzione annullata: nessun video presente in IN/.\n")
            return False

        self._upload_videos_to_in(auto_start_pipeline=True)
        return False

    def _start_single_step(self, script_name: str) -> None:
        base_dir = Path(self.base_dir_var.get().strip() or ".").resolve()
        if not self._ensure_in_videos_before_run(base_dir, [script_name]):
            return
        self._launch_steps([script_name], mode_label=f"STEP SINGOLO: {script_name}")

    def _start_full_pipeline(self) -> None:
        base_dir = Path(self.base_dir_var.get().strip() or ".").resolve()
        ensure_project_dirs(base_dir, include_model_dir=True)
        steps = self._compute_pipeline_steps(base_dir)
        if not self._ensure_in_videos_before_run(base_dir, steps):
            return
        self._launch_steps(steps, mode_label="PIPELINE COMPLETA")

    def _launch_steps(self, scripts: list[str], mode_label: str) -> None:
        if self.worker_thread and self.worker_thread.is_alive():
            messagebox.showwarning("Elaborazione in corso", "Attendi il completamento o premi 'Interrompi Pipeline'.")
            return

        self._save_settings()
        base_dir = Path(self.base_dir_var.get().strip() or ".").resolve()
        ensure_project_dirs(base_dir, include_model_dir=True)

        self.stop_requested = False
        self.btn_run_all.configure(state=DISABLED)
        self.btn_stop.configure(state=NORMAL)
        total_steps = len(scripts)
        self._set_status_state("in_corso", current_step=1, total_steps=total_steps, progress_pct=0)

        self._append_log(f"\n{'=' * 72}\n[GUI] Avvio {mode_label} | Tipo={self._effective_tipo()} | Formato={self._effective_formato()}\n{'=' * 72}\n")

        self.worker_thread = threading.Thread(
            target=self._run_worker,
            args=(scripts, base_dir),
            daemon=True,
        )
        self.worker_thread.start()

    def _terminate_process_tree(self, proc: subprocess.Popen | None) -> None:
        if proc is None or proc.poll() is not None:
            return
        try:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
            else:
                proc.terminate()
                try:
                    proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

    def _kill_project_ffmpeg_processes(self, base_dir: Path) -> int:
        killed = 0
        norm_root = str(base_dir.resolve()).lower().replace("\\", "/")
        if os.name == "nt":
            try:
                ps_cmd = (
                    "$procs = Get-CimInstance Win32_Process -Filter \"Name='ffmpeg.exe' OR Name='ffprobe.exe'\"; "
                    "$count = 0; "
                    "foreach ($p in $procs) { "
                    "  $cmd = ($p.CommandLine -replace '\\\\','/').ToLower(); "
                    f"  if ($cmd -like '*{norm_root}*') {{ "
                    "    Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue; "
                    "    $count++; "
                    "  } "
                    "} "
                    "Write-Output $count"
                )
                res = subprocess.run(
                    ["powershell", "-NoProfile", "-Command", ps_cmd],
                    capture_output=True,
                    text=True,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
                out_str = (res.stdout or "").strip().splitlines()
                if out_str and out_str[-1].isdigit():
                    killed = int(out_str[-1])
            except Exception:
                pass
        else:
            try:
                res = subprocess.run(
                    ["pkill", "-9", "-f", f"ffmpeg.*{base_dir.resolve()}"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                if res.returncode == 0:
                    killed = 1
            except Exception:
                pass
        return killed

    def _cleanup_video_temp_files(self, base_dir: Path) -> int:
        to_remove: list[Path] = []
        seen: set[Path] = set()
        target_dirs = [
            base_dir / "TMP",
            base_dir / "OUT",
            base_dir / "FINAL",
        ]
        for folder in target_dirs:
            if not folder.is_dir():
                continue
            for pattern in TEMP_VIDEO_PATTERNS:
                for item in folder.glob(pattern):
                    if item.is_file() and item not in seen:
                        seen.add(item)
                        to_remove.append(item)
            for sub in folder.glob("pil_blocks_*"):
                if sub.is_dir() and sub not in seen:
                    seen.add(sub)
                    to_remove.append(sub)
        cleanup_temp_paths(to_remove, self._append_log_line)
        return len(to_remove)

    def _stop_process(self) -> None:
        self.stop_requested = True
        base_dir = Path(self.base_dir_var.get().strip() or ".").resolve()
        self._append_log("\n[GUI] Interruzione richiesta: chiusura processi FFmpeg/Python e pulizia file temporanei...\n")

        self._terminate_process_tree(self.current_proc)
        killed_ff = self._kill_project_ffmpeg_processes(base_dir)
        removed_tmp = self._cleanup_video_temp_files(base_dir)

        self._append_log(
            f"[GUI] Stop completato (processi FFmpeg terminati: {killed_ff}, file temporanei rimossi: {removed_tmp}).\n"
        )
        self._set_status_state("errore")

    def _run_worker(self, scripts: list[str], base_dir: Path) -> None:
        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"

        final_state = "terminato"
        total_steps = len(scripts)

        try:
            for idx, script_name in enumerate(scripts, start=1):
                if self.stop_requested:
                    final_state = "errore"
                    break

                self._set_status_from_worker("in_corso", idx, total_steps, 0)
                cmd = self._build_script_cmd(script_name, base_dir)
                self._append_log(f"\n>>> [{idx}/{total_steps}] Avvio {script_name}...\n")

                creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
                proc = subprocess.Popen(
                    cmd,
                    cwd=str(base_dir),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                    env=env,
                    creationflags=creationflags,
                )
                self.current_proc = proc

                if proc.stdout:
                    for raw_line in iter(proc.stdout.readline, ""):
                        if self.stop_requested:
                            self._terminate_process_tree(proc)
                            break
                        clean_line = ANSI_RE.sub("", raw_line).rstrip("\r\n")
                        m_prog = PROGRESS_RE.match(clean_line.strip())
                        if m_prog:
                            pct_val = int(m_prog.group(1))
                            self._set_status_from_worker("in_corso", idx, total_steps, pct_val)
                            continue
                        if clean_line.strip():
                            self._append_log(clean_line + "\n")

                rc = proc.wait()
                self.current_proc = None

                if self.stop_requested:
                    self._kill_project_ffmpeg_processes(base_dir)
                    self._cleanup_video_temp_files(base_dir)
                    self._append_log("[GUI] Elaborazione interrotta e file temporanei ripuliti.\n")
                    final_state = "errore"
                    break

                if rc != 0:
                    self._cleanup_video_temp_files(base_dir)
                    self._append_log(f"\n[GUI][ERRORE] {script_name} terminato con codice {rc}.\n")
                    final_state = "errore"
                    break

                self._set_status_from_worker("in_corso", idx, total_steps, 100)
                self._append_log(f"<<< [{idx}/{total_steps}] {script_name} completato con successo.\n")
            else:
                self._append_log(f"\n{'=' * 72}\n[GUI] Elaborazione terminata! Controlla la cartella FINAL/.\n{'=' * 72}\n")
                final_state = "terminato"
        except Exception as exc:
            self._append_log(f"\n[GUI][ECCEZIONE] {exc}\n")
            final_state = "errore"
        finally:
            self.current_proc = None
            self._set_status_from_worker(final_state, None, total_steps, None)
            self.after(0, self._on_worker_finished)

    def _on_worker_finished(self) -> None:
        self.btn_run_all.configure(state=NORMAL)
        self.btn_stop.configure(state=DISABLED)
        self._refresh_in_videos_status()


def main() -> None:
    app = BahsGuiApp()
    app.mainloop()


if __name__ == "__main__":
    main()