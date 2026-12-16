import math
import tkinter as tk

try:
    import ttkbootstrap as ttk
    from ttkbootstrap.constants import BOTH, EW, LEFT, NS, W, X
    HAS_TTKB = True
except ImportError:
    from tkinter import ttk
    from tkinter.constants import BOTH, EW, LEFT, NS, W, X
    HAS_TTKB = False

try:
    from PIL import Image, ImageTk
    HAS_PIL = True
except ImportError:
    Image = None
    ImageTk = None
    HAS_PIL = False

from bahs_gui_icons import build_basketball_pil_image, make_step_badge
from bahs_gui_preview import blend_hex, hex_to_rgb

STATUS_STYLES = {
    "pronto": {"label": "Pronto", "core": "#64748b", "light": "#cbd5e1", "dark": "#334155", "glow": "#475569", "pulse": False},
    "in_corso": {"label": "In corso", "core": "#f59e0b", "light": "#fef3c7", "dark": "#b45309", "glow": "#f59e0b", "pulse": True},
    "errore": {"label": "Errore", "core": "#ef4444", "light": "#fee2e2", "dark": "#991b1b", "glow": "#ef4444", "pulse": True},
    "terminato": {"label": "Terminato", "core": "#22c55e", "light": "#dcfce7", "dark": "#166534", "glow": "#22c55e", "pulse": True},
}


def get_panel_bg(widget, app_style=None) -> str:
    if HAS_TTKB and app_style is not None:
        try:
            return app_style.colors.get("bg") or "#22252a"
        except Exception:
            return "#22252a"
    try:
        bg = widget.cget("background")
        if bg and bg.startswith("#"):
            return bg
    except Exception:
        pass
    return "#f0f0f0"


def build_scrollable_container(
    parent: ttk.Frame,
    app_style=None,
    is_log_widget_fn=None,
    side: str | None = None,
) -> ttk.Frame:
    wrapper = ttk.Frame(parent)
    if side is not None:
        wrapper.pack(side=side, fill=BOTH, expand=True)
    else:
        wrapper.pack(fill=BOTH, expand=True)

    canvas = tk.Canvas(wrapper, bg=get_panel_bg(parent, app_style), highlightthickness=0, bd=0)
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
        req_w, req_h = inner.winfo_reqwidth(), inner.winfo_reqheight()
        vis_w, vis_h = max(1, canvas.winfo_width()), max(1, canvas.winfo_height())
        target_w, target_h = max(vis_w, req_w), max(vis_h, req_h)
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

    def _on_mousewheel(event):
        if callable(is_log_widget_fn) and is_log_widget_fn(event.widget):
            return
        delta = -1 if getattr(event, "num", None) == 4 else (1 if getattr(event, "num", None) == 5 else (-1 if event.delta > 0 else 1))
        if event.state & 0x0001:
            if scroll_state["needs_h"]:
                canvas.xview_scroll(delta, "units")
                return "break"
        elif scroll_state["needs_v"]:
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

    for w in (canvas, inner):
        w.bind("<Enter>", _bind_wheel)
        w.bind("<Leave>", _unbind_wheel)

    return inner


def build_header_banner(parent: ttk.Frame, app_style=None) -> tk.PhotoImage | None:
    banner_bg = get_panel_bg(parent, app_style)
    title_fg = "#f8fafc" if HAS_TTKB else "#0f172a"
    sub_fg = "#94a3b8" if HAS_TTKB else "#475569"

    banner = tk.Frame(parent, bg=banner_bg, highlightthickness=0, bd=0)
    banner.pack(fill=X, pady=(0, 8))
    inner = tk.Frame(banner, bg=banner_bg, padx=6, pady=6)
    inner.pack(fill=X)

    header_ball_img: tk.PhotoImage | None = None
    if HAS_PIL and Image is not None and ImageTk is not None:
        try:
            ball_pil = build_basketball_pil_image(62)
            if ball_pil is not None:
                comp = Image.alpha_composite(
                    Image.new("RGBA", ball_pil.size, hex_to_rgb(banner_bg) + (255,)),
                    ball_pil,
                )
                header_ball_img = ImageTk.PhotoImage(comp)
                tk.Label(inner, image=header_ball_img, bg=banner_bg, bd=0, highlightthickness=0).pack(side=LEFT, padx=(0, 14))
        except Exception:
            header_ball_img = None

    title_block = tk.Frame(inner, bg=banner_bg)
    title_block.pack(side=LEFT, fill=X, expand=True)

    top_row = tk.Frame(title_block, bg=banner_bg)
    top_row.pack(anchor=W)
    tk.Label(top_row, text="BAHS", font=("Segoe UI", 17, "bold"), fg=title_fg, bg=banner_bg).pack(side=LEFT)
    tk.Label(top_row, text=" · ", font=("Segoe UI", 15, "bold"), fg="#f97316", bg=banner_bg).pack(side=LEFT)
    tk.Label(top_row, text="Basketball Highlights Automation Suite", font=("Segoe UI", 12, "bold"), fg="#fb923c", bg=banner_bg).pack(side=LEFT, padx=(0, 10))
    tk.Label(top_row, text=" AI TRACKING & AUTO-EDIT ", font=("Segoe UI", 7, "bold"), fg="#ffffff", bg="#ea580c", padx=6, pady=2).pack(side=LEFT)

    tk.Label(
        title_block,
        text="Estrazione automatica azioni, tracking YOLO 9:16, montaggio clip, audio mix e grafica overlay",
        font=("Segoe UI", 8),
        fg=sub_fg,
        bg=banner_bg,
    ).pack(anchor=W, pady=(2, 0))

    return header_ball_img


def build_adv_step_header(parent: ttk.Frame, code: str, color: str, title: str, desc: str, app_style=None) -> ttk.Frame:
    has_desc = bool(desc and desc.strip())
    header = ttk.Frame(parent)
    header.pack(fill=X, pady=(0, 4 if has_desc else 0))
    make_step_badge(header, code, color, get_panel_bg(header, app_style)).pack(side=LEFT, padx=(0, 8))

    text_col = ttk.Frame(header)
    text_col.pack(side=LEFT, fill=X, expand=True)
    ttk.Label(text_col, text=title, font=("Segoe UI", 9, "bold")).pack(anchor=W)

    if has_desc:
        desc_lbl = tk.Label(
            text_col,
            text=desc,
            font=("Segoe UI", 8),
            fg="#9aa5b4" if HAS_TTKB else "#666666",
            bg=get_panel_bg(text_col, app_style),
            anchor=W,
            justify=LEFT,
        )
        desc_lbl.pack(anchor=W, fill=X)
        text_col.bind("<Configure>", lambda e, lbl=desc_lbl: lbl.configure(wraplength=max(200, e.width - 6)))
    return header


def add_param_guide(parent: ttk.Frame, items: list[tuple[str, str, str]], app_style=None) -> None:
    guide_frame = ttk.Frame(parent)
    guide_frame.pack(fill=X, padx=(38, 0), pady=(5, 0))
    fg_col = "#9aa5b4" if HAS_TTKB else "#555555"
    bg_col = get_panel_bg(guide_frame, app_style)
    labels = []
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
        line.pack(anchor=W, fill=X)
        labels.append(line)
    guide_frame.bind("<Configure>", lambda e: [lbl.configure(wraplength=max(220, e.width - 8)) for lbl in labels])


class StatusLedController:
    def __init__(self, owner, app_style=None) -> None:
        self.owner = owner
        self.app_style = app_style
        self.state = "pronto"
        self.current_step: int | None = None
        self.total_steps: int | None = None
        self.progress_pct: int | None = None
        self._pulse_phase = 0.0
        self._blink_after_id: str | None = None

    @staticmethod
    def format_label(state: str, current_step: int | None = None, total_steps: int | None = None) -> str:
        base_label = STATUS_STYLES.get(state, STATUS_STYLES["pronto"])["label"]
        if current_step is not None and total_steps is not None and total_steps > 0:
            return f"{base_label} - Step {current_step}/{total_steps}"
        if total_steps is not None and total_steps > 0:
            return f"{base_label} - {total_steps} step"
        return base_label

    def set_state(
        self,
        state: str,
        current_step: int | None = None,
        total_steps: int | None = None,
        progress_pct: int | None = None,
    ) -> None:
        if state not in STATUS_STYLES:
            state = "pronto"
        self.state = state
        self.current_step = current_step
        self.total_steps = total_steps
        self.progress_pct = max(0, min(100, int(progress_pct))) if progress_pct is not None else None
        self._pulse_phase = 0.0

        if self._blink_after_id is not None:
            try:
                self.owner.after_cancel(self._blink_after_id)
            except Exception:
                pass
            self._blink_after_id = None

        info = STATUS_STYLES[state]
        if hasattr(self.owner, "status_text_lbl"):
            self.owner.status_text_lbl.configure(
                text=self.format_label(state, current_step, total_steps),
                fg="#ffffff",
            )

        self.redraw(intensity=1.0)
        if info["pulse"]:
            self._schedule_pulse()

    def _schedule_pulse(self) -> None:
        info = STATUS_STYLES.get(self.state, STATUS_STYLES["pronto"])
        if not info["pulse"]:
            self.redraw(intensity=1.0)
            return

        def _animate():
            self._blink_after_id = None
            if not STATUS_STYLES.get(self.state, {}).get("pulse", False):
                self.redraw(intensity=1.0)
                return
            self._pulse_phase = (self._pulse_phase + 0.34) % (2.0 * math.pi)
            intensity = 0.15 + 0.85 * (0.5 * (1.0 + math.cos(self._pulse_phase)))
            self.redraw(intensity=intensity)
            self._schedule_pulse()

        self._blink_after_id = self.owner.after(55, _animate)

    def redraw(self, intensity: float = 1.0) -> None:
        if not hasattr(self.owner, "status_canvas"):
            return

        info = STATUS_STYLES.get(self.state, STATUS_STYLES["pronto"])
        bg = get_panel_bg(self.owner.status_canvas.master, self.app_style)
        self.owner.status_canvas.configure(bg=bg)
        self.owner.status_canvas.delete("all")

        cx, cy = 11.0, 11.0
        bezel_outer = "#0f172a" if HAS_TTKB else "#94a3b8"
        bezel_inner = "#334155" if HAS_TTKB else "#cbd5e1"
        off_base = "#1e293b" if HAS_TTKB else "#cbd5e1"

        if info["pulse"] and intensity > 0.2:
            self.owner.status_canvas.create_oval(
                cx - (10.0 + 0.8 * intensity),
                cy - (10.0 + 0.8 * intensity),
                cx + (10.0 + 0.8 * intensity),
                cy + (10.0 + 0.8 * intensity),
                fill=blend_hex(bg, info["glow"], 0.24 * intensity),
                outline="",
            )
            self.owner.status_canvas.create_oval(
                cx - (9.0 + 0.5 * intensity),
                cy - (9.0 + 0.5 * intensity),
                cx + (9.0 + 0.5 * intensity),
                cy + (9.0 + 0.5 * intensity),
                fill=blend_hex(bg, info["glow"], 0.45 * intensity),
                outline="",
            )

        self.owner.status_canvas.create_oval(cx - 8.4, cy - 8.4, cx + 8.4, cy + 8.4, fill=bezel_outer, outline=bezel_inner, width=1)
        rim_col = blend_hex(off_base, info["dark"], 0.35 + 0.65 * intensity)
        mid_col = blend_hex(off_base, info["core"], 0.25 + 0.75 * intensity)
        hot_col = blend_hex(mid_col, info["light"], 0.45 * intensity)
        spec_col = blend_hex(hot_col, "#ffffff", 0.35 + 0.50 * intensity)

        self.owner.status_canvas.create_oval(cx - 6.7, cy - 6.7, cx + 6.7, cy + 6.7, fill=rim_col, outline="")
        self.owner.status_canvas.create_oval(cx - 5.5, cy - 5.5, cx + 5.5, cy + 5.5, fill=mid_col, outline="")
        self.owner.status_canvas.create_oval(cx - 3.8, cy - 3.9, cx + 3.1, cy + 3.0, fill=hot_col, outline="")
        self.owner.status_canvas.create_oval(cx - 4.0, cy - 4.1, cx - 1.1, cy - 1.4, fill=spec_col, outline="")