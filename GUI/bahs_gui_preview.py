import math
import tkinter as tk
from tkinter import ttk

try:
    from PIL import Image, ImageDraw, ImageTk
    HAS_PIL = True
except ImportError:
    Image = None
    ImageDraw = None
    ImageTk = None
    HAS_PIL = False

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


def hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    if len(h) != 6:
        return (100, 116, 139)
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def blend_hex(c1: str, c2: str, t: float) -> str:
    t = max(0.0, min(1.0, t))
    r1, g1, b1 = hex_to_rgb(c1)
    r2, g2, b2 = hex_to_rgb(c2)
    r = int(r1 + (r2 - r1) * t)
    g = int(g1 + (g2 - g1) * t)
    b = int(b1 + (b2 - b1) * t)
    return f"#{r:02x}{g:02x}{b:02x}"


class TransitionPreviewBox(ttk.Frame):
    """Riquadro compatto in stile wiki Xfade che fa ciclare l'esempio della transizione scelta."""

    def __init__(
        self,
        parent,
        transition_var: tk.StringVar,
        flash_var: tk.BooleanVar | None = None,
        width: int = 136,
        height: int = 76,
        is_dark: bool = True,
    ):
        super().__init__(parent)
        self.transition_var = transition_var
        self.flash_var = flash_var
        self.w = width
        self.h = height
        self._is_dark = is_dark
        self._phase = 0.0
        self._after_id: str | None = None
        self._photo = None
        self._base_pair = None
        self._last_eff: str | None = None
        self._last_flash: bool | None = None
        self._last_step_bucket: int | None = None
        self._last_rendered = None

        border_col = "#3e444a" if is_dark else "#94a3b8"
        bg_col = "#0f172a" if is_dark else "#1e293b"

        parent_bg = "#22252a" if is_dark else parent.cget("background")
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
            fg="#94a3b8" if is_dark else "#475569",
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

    def _make_clip_frames(self):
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

    def _render_transition(self, eff: str, p: float, flash_on: bool):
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

        if HAS_PIL and ImageTk is not None:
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