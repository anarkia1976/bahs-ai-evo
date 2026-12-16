import math
import tkinter as tk

try:
    import ttkbootstrap as ttk
    from ttkbootstrap.constants import BOTH, EW, LEFT, NS, RIGHT, W, X
    HAS_TTKB = True
except ImportError:
    from tkinter import ttk
    from tkinter.constants import BOTH, EW, LEFT, NS, RIGHT, W, X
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


def _metric_card_palette() -> tuple[str, str, str, str, str]:
    if HAS_TTKB:
        return "#161b22", "#30363d", "#f8fafc", "#94a3b8", "#262c36"
    return "#ffffff", "#cbd5e1", "#0f172a", "#475569", "#e2e8f0"


class SystemStatsStrip(ttk.Frame):
    """Striscia grafica a 4 card identiche per CPU, RAM (con mini-barra), Worker e Preset."""

    CARD_HEIGHT = 76

    def __init__(self, parent, app_style=None, icon_getter=None) -> None:
        super().__init__(parent)
        self.app_style = app_style
        self.icon_getter = icon_getter
        self._last_res: dict = {}
        self._cards: dict[str, dict] = {}
        self._build_cards()

    def _build_cards(self) -> None:
        bg_card, border_col, fg_main, fg_sub, track_col = _metric_card_palette()
        specs = [
            ("cpu", "CPU", "#38bdf8", "memory", 0),
            ("ram", "RAM DISP.", "#22c55e", "tune", 1),
            ("worker", "WORKER", "#a855f7", "play_circle", 2),
            ("preset", "PRESET", "#f97316", "palette", 3),
        ]

        self.rowconfigure(0, weight=1, minsize=self.CARD_HEIGHT)

        for key, title, accent, ic_name, col_idx in specs:
            self.columnconfigure(col_idx, weight=1, uniform="sys_stat")

            outer = tk.Frame(
                self,
                bg=border_col,
                height=self.CARD_HEIGHT,
                padx=1,
                pady=1,
                highlightthickness=0,
            )
            outer.grid(
                row=0,
                column=col_idx,
                sticky="nsew",
                padx=(0 if col_idx == 0 else 4, 4 if col_idx < 3 else 0),
            )
            outer.grid_propagate(False)
            outer.pack_propagate(False)
            outer.rowconfigure(0, weight=1)
            outer.columnconfigure(0, weight=1)

            inner = tk.Frame(outer, bg=bg_card, padx=8, pady=5)
            inner.grid(row=0, column=0, sticky="nsew")
            inner.pack_propagate(False)

            tk.Frame(inner, bg=accent, height=2).pack(fill=X, pady=(0, 3))

            top_row = tk.Frame(inner, bg=bg_card)
            top_row.pack(fill=X)

            ic_lbl = tk.Label(top_row, bg=bg_card, bd=0, highlightthickness=0)
            ic_lbl.pack(side=LEFT, padx=(0, 5))

            tk.Label(
                top_row,
                text=title,
                font=("Segoe UI", 7, "bold"),
                fg=accent,
                bg=bg_card,
            ).pack(side=LEFT)

            val_lbl = tk.Label(
                inner,
                text="-",
                font=("Segoe UI", 10, "bold"),
                fg=fg_main,
                bg=bg_card,
                anchor=W,
            )
            val_lbl.pack(fill=X, pady=(1, 0))

            sub_lbl = tk.Label(
                inner,
                text="",
                font=("Segoe UI", 7),
                fg=fg_sub,
                bg=bg_card,
                anchor=W,
            )
            sub_lbl.pack(fill=X)

            ram_bar = None
            if key == "ram":
                ram_bar = tk.Canvas(
                    inner,
                    height=4,
                    bg=track_col,
                    highlightthickness=0,
                    bd=0,
                )
                ram_bar.pack(fill=X, pady=(3, 0))
                ram_bar.bind("<Configure>", lambda _e: self._redraw_ram_bar())

            self._cards[key] = {
                "outer": outer,
                "icon_lbl": ic_lbl,
                "icon_name": ic_name,
                "icon_img": None,
                "val": val_lbl,
                "sub": sub_lbl,
                "bar": ram_bar,
                "accent": accent,
            }

        self.refresh_icons()

    def refresh_icons(self) -> None:
        if not callable(self.icon_getter):
            return
        for card in self._cards.values():
            ic_img = self.icon_getter(card["icon_name"], color=card["accent"], size=15)
            card["icon_img"] = ic_img
            ic_lbl = card["icon_lbl"]
            if ic_img is not None:
                ic_lbl.configure(image=ic_img, text="")
            else:
                ic_lbl.configure(image="", text="")

    def _redraw_ram_bar(self) -> None:
        res = self._last_res or {}
        ram_avail = float(res.get("ram_avail", 0.0) or 0.0)
        ram_tot = max(0.1, float(res.get("ram_tot", 1.0) or 1.0))
        ratio = max(0.0, min(1.0, ram_avail / ram_tot))
        pct = int(round(ratio * 100))
        ram_color = "#22c55e" if pct >= 45 else ("#f59e0b" if pct >= 20 else "#ef4444")

        bar: tk.Canvas | None = self._cards.get("ram", {}).get("bar")
        if bar is None:
            return
        w = max(20, bar.winfo_width() or 120)
        bar.delete("all")
        bar.create_rectangle(0, 0, int(round(w * ratio)), 4, fill=ram_color, outline="")

    def update_stats(self, res: dict) -> None:
        self._last_res = dict(res or {})

        threads = self._last_res.get("threads", "-")
        cores = self._last_res.get("cores", "-")
        ram_avail = float(self._last_res.get("ram_avail", 0.0) or 0.0)
        ram_tot = max(0.1, float(self._last_res.get("ram_tot", 1.0) or 1.0))
        workers = self._last_res.get("max_workers", "-")
        norm_workers = self._last_res.get("norm_workers")
        preset = str(self._last_res.get("preset", "-")).upper()
        imgsz_def = self._last_res.get("imgsz_default")

        c_cpu = self._cards["cpu"]
        c_cpu["val"].configure(text=f"{threads} thread")
        c_cpu["sub"].configure(text=f"{cores} core fisici")

        ratio = max(0.0, min(1.0, ram_avail / ram_tot))
        pct = int(round(ratio * 100))
        c_ram = self._cards["ram"]
        c_ram["val"].configure(text=f"{ram_avail:.1f} / {ram_tot:.1f} GB")
        c_ram["sub"].configure(text=f"{pct}% disponibile")
        self._redraw_ram_bar()

        c_wrk = self._cards["worker"]
        c_wrk["val"].configure(text=f"{workers} attivi")
        c_wrk["sub"].configure(text=f"Norm: {norm_workers} · Pool" if norm_workers is not None else "Pool elaborazione")

        c_pre = self._cards["preset"]
        c_pre["val"].configure(text=preset)
        c_pre["sub"].configure(text=f"Imgsz: {imgsz_def}" if imgsz_def else "Profilo automatico")


class InFolderCard(ttk.Frame):
    """Card coordinata per lo stato della cartella IN/ e i relativi pulsanti azione."""

    CARD_HEIGHT = 76

    def __init__(self, parent, icon_getter=None, on_upload=None, on_clear=None, on_refresh=None, btn_factory=None) -> None:
        super().__init__(parent)
        self.icon_getter = icon_getter
        self.on_upload = on_upload
        self.on_clear = on_clear
        self.on_refresh = on_refresh
        self.btn_factory = btn_factory

        self._count: int = 0
        self._icon_img: tk.PhotoImage | None = None
        self._build_ui()

    def _build_ui(self) -> None:
        bg_card, border_col, fg_main, fg_sub, _ = _metric_card_palette()
        accent = "#22c55e"

        self.rowconfigure(0, weight=1, minsize=self.CARD_HEIGHT)
        self.columnconfigure(0, weight=1)

        outer = tk.Frame(
            self,
            bg=border_col,
            height=self.CARD_HEIGHT,
            padx=1,
            pady=1,
            highlightthickness=0,
        )
        outer.grid(row=0, column=0, sticky="nsew")
        outer.grid_propagate(False)
        outer.pack_propagate(False)
        outer.rowconfigure(0, weight=1)
        outer.columnconfigure(0, weight=1)

        inner = tk.Frame(outer, bg=bg_card, padx=8, pady=5)
        inner.grid(row=0, column=0, sticky="nsew")
        inner.pack_propagate(False)

        self._accent_bar = tk.Frame(inner, bg=accent, height=2)
        self._accent_bar.pack(fill=X, pady=(0, 3))

        body = tk.Frame(inner, bg=bg_card)
        body.pack(fill=BOTH, expand=True)

        left_col = tk.Frame(body, bg=bg_card)
        left_col.pack(side=LEFT, fill=BOTH, expand=True)

        top_row = tk.Frame(left_col, bg=bg_card)
        top_row.pack(fill=X)

        self._ic_lbl = tk.Label(top_row, bg=bg_card, bd=0, highlightthickness=0)
        self._ic_lbl.pack(side=LEFT, padx=(0, 5))

        self._title_lbl = tk.Label(
            top_row,
            text="CARTELLA IN/",
            font=("Segoe UI", 7, "bold"),
            fg=accent,
            bg=bg_card,
        )
        self._title_lbl.pack(side=LEFT)

        self._val_lbl = tk.Label(
            left_col,
            text="0 video",
            font=("Segoe UI", 10, "bold"),
            fg=fg_main,
            bg=bg_card,
            anchor=W,
        )
        self._val_lbl.pack(fill=X, pady=(1, 0))

        self._sub_lbl = tk.Label(
            left_col,
            text="In attesa di sorgenti",
            font=("Segoe UI", 7),
            fg=fg_sub,
            bg=bg_card,
            anchor=W,
        )
        self._sub_lbl.pack(fill=X)

        btn_col = tk.Frame(body, bg=bg_card)
        btn_col.pack(side=RIGHT, padx=(8, 0))

        self._btns: list[ttk.Button] = []
        actions = [
            ("Carica Video in IN...", self.on_upload, "success-outline", "upload", "#22c55e"),
            ("Pulisci IN/", self.on_clear, "danger-outline", "delete", "#ef4444"),
            ("Aggiorna", self.on_refresh, "secondary-outline", "refresh", "#94a3b8"),
        ]
        for idx, (txt, cmd, style, ic_name, ic_col) in enumerate(actions):
            if callable(self.btn_factory):
                b = self.btn_factory(btn_col, txt, cmd, bootstyle=style, icon_name=ic_name, icon_color=ic_col)
            else:
                b = ttk.Button(btn_col, text=txt, command=cmd)
            b.pack(side=LEFT, padx=(0 if idx == 0 else 4, 0))
            self._btns.append(b)

        self.update_status(0)

    def _active_accent(self) -> tuple[str, str]:
        if self._count > 0:
            return "#22c55e", "movie"
        return "#f59e0b", "warning"

    def refresh_icons(self) -> None:
        accent, ic_name = self._active_accent()
        self._accent_bar.configure(bg=accent)
        self._title_lbl.configure(fg=accent)
        ic_img = self.icon_getter(ic_name, color=accent, size=15) if callable(self.icon_getter) else None
        self._icon_img = ic_img
        if ic_img is not None:
            self._ic_lbl.configure(image=ic_img, text="")
        else:
            self._ic_lbl.configure(image="", text="")

    def set_actions_enabled(self, enabled: bool) -> None:
        st = "normal" if enabled else "disabled"
        for b in self._btns:
            try:
                b.configure(state=st)
            except Exception:
                pass

    def update_status(self, count: int) -> None:
        self._count = max(0, int(count))
        if self._count == 1:
            self._val_lbl.configure(text="1 video pronto")
            self._sub_lbl.configure(text="Sorgente disponibile in IN/")
        elif self._count > 1:
            self._val_lbl.configure(text=f"{self._count} video pronti")
            self._sub_lbl.configure(text="Sorgenti disponibili in IN/")
        else:
            self._val_lbl.configure(text="0 video pronti")
        self.refresh_icons()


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