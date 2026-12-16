import os
import queue
import sys
from pathlib import Path
import tkinter as tk
from tkinter import filedialog

try:
    import ttkbootstrap as ttk
    from ttkbootstrap.constants import BOTH, EW, LEFT, NS, RIGHT, W, X, DISABLED, NORMAL
    HAS_TTKB = True
except ImportError:
    from tkinter import ttk
    from tkinter.constants import BOTH, EW, LEFT, NS, RIGHT, W, X, DISABLED, NORMAL
    HAS_TTKB = False

try:
    from PIL import Image, ImageTk
except ImportError:
    Image = None
    ImageTk = None

_PROJECT_ROOT = Path(__file__).resolve().parent
_GUI_DIR = _PROJECT_ROOT / "GUI"
for _p in (_PROJECT_ROOT, _GUI_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from bahs_core import (
    DEFAULT_FORMAT,
    DEFAULT_SUB_TEXT,
    DEFAULT_SUMMARY_TEXT,
    DEFAULT_TOP_TEXT,
    compute_system_resources,
    ensure_project_dirs,
)
from bahs_gui_assets import AssetsManager
from bahs_gui_icons import (
    HAS_PIL,
    IconRegistry,
    build_basketball_pil_image,
    load_header_banner_photo,
    load_window_icon_pil,
    make_step_badge,
    resolve_custom_ico_path,
)
from bahs_gui_preview import (
    TRANSITION_CHOICES,
    TransitionPreviewBox,
)
from bahs_gui_runner import PipelineRunner
from bahs_gui_settings import SettingsManager, build_setting_specs
from bahs_gui_widgets import (
    StatusLedController,
    add_param_guide,
    build_adv_step_header,
    build_header_banner,
    build_scrollable_container,
    get_panel_bg,
)

DEFAULT_ICON_PACK = "lucide"
ICON_STYLE_CHOICES = ["Lineare", "Pieno", "Basket"]
WINDOWS_APP_USER_MODEL_ID = "BAHS.BasketballHighlightsAutomationSuite.GUI"

YOLO_MODEL_CHOICES = [
    "yolo26n.pt",
    "yolo26s.pt",
    "yolo26m.pt",
    "yolo26l.pt",
    "yolo26x.pt",
]
DEFAULT_YOLO_MODEL = "yolo26n.pt"


def _sanitize_yolo_model_choice(raw_val: object) -> str:
    cleaned = str(raw_val or "").strip().lower()
    if cleaned and not cleaned.endswith(".pt"):
        cleaned = f"{cleaned}.pt"
    return cleaned if cleaned in YOLO_MODEL_CHOICES else DEFAULT_YOLO_MODEL


def _set_windows_app_user_model_id(app_id: str = WINDOWS_APP_USER_MODEL_ID) -> None:
    if os.name != "nt":
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
    except Exception:
        pass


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

ALL_STEP_SCRIPTS = [
    ("02_BAHS_merge-originals-ALL.py", "02", "#3b82f6", "Merge Originali", "Unisci i file video in IN/ in un unico flusso", False),
    ("03_BAHS_identify-timestamps-ALL.py", "03", "#f59e0b", "Identifica Timestamp", "Segna dal vivo i momenti canestro/azione", True),
    ("04_BAHS_split-original-ALL.py", "04", "#ef4444", "Taglio Clip", "Estrai le clip 1080P attorno ai timestamp salvati", False),
    ("05_BAHS_convert-clips-REEL.py", "05", "#a855f7", "Converti REEL (YOLO)", "Inquadratura dinamica 9:16 con tracking AI", False),
    ("06_BAHS_merge-clips-ALL.py", "06", "#10b981", "Unisci Clip", "Monta le clip in sequenza con transizioni", False),
    ("07_BAHS_add-music-overlay-ALL.py", "07", "#ec4899", "Mix Musica", "Aggiungi traccia audio e bilancia i volumi", False),
    ("11_BAHS_add-text-logo-overlay-ALL.py", "11", "#06b6d4", "Testo + Logo", "Applica titolo, sottotitolo, sommario e logo in uscita", False),
]

BaseWindow = ttk.Window if HAS_TTKB else tk.Tk


class BahsGuiApp(BaseWindow):
    def __init__(self, project_root: Path | None = None, scripts_dir: Path | None = None) -> None:
        _set_windows_app_user_model_id()

        if HAS_TTKB:
            super().__init__(themename="darkly")
        else:
            super().__init__()

        self.title("BAHS · Basketball Highlights Automation Suite")
        self.geometry("1180x880")
        self.minsize(720, 520)

        self.project_root = Path(__file__).resolve().parent
        self.gui_dir = self.project_root / "GUI"
        default_root = (project_root or self.project_root).resolve()
        resolved_scripts_dir = (scripts_dir or self.project_root).resolve()

        app_style = self.style if HAS_TTKB else None

        self.base_dir_var = tk.StringVar(value=str(default_root))
        self.tipo_var = tk.StringVar(value=DEFAULT_TOP_TEXT)
        self.sottotitolo_var = tk.StringVar(value=DEFAULT_SUB_TEXT)
        self.sommario_var = tk.StringVar(value=DEFAULT_SUMMARY_TEXT)
        self.formato_var = tk.StringVar(value=DEFAULT_FORMAT)

        self.ts_speed_var = tk.StringVar(value="1.0")
        self.before_var = tk.StringVar(value="3.0")
        self.after_var = tk.StringVar(value="3.0")
        self.model_var = tk.StringVar(value=DEFAULT_YOLO_MODEL)
        self.device_var = tk.StringVar(value="auto")
        self.conf_var = tk.StringVar(value="0.18")
        self.alpha_var = tk.StringVar(value="0.04")
        self.gap_var = tk.StringVar(value="90")
        self.imgsz_var = tk.StringVar(value="640")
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

        self.icon_style_var = tk.StringVar(value="Lineare")
        self.icons = IconRegistry(style_var=self.icon_style_var, is_dark_theme=HAS_TTKB, default_pack=DEFAULT_ICON_PACK)
        self.assets = AssetsManager(
            app=self,
            base_dir_var=self.base_dir_var,
            line_color_var=self.line_color_var,
            line_color_choices=LINE_COLOR_CHOICES,
            default_line_color_label=DEFAULT_LINE_COLOR_LABEL,
            is_dark_theme=HAS_TTKB,
        )
        self.runner = PipelineRunner(
            app=self,
            scripts_dir=resolved_scripts_dir,
            sanitize_yolo_model_fn=_sanitize_yolo_model_choice,
        )
        self.status_led = StatusLedController(owner=self, app_style=app_style)

        self.log_queue: queue.Queue[str] = queue.Queue()
        self.status_queue: queue.Queue[tuple[str, int | None, int | None, int | None]] = queue.Queue()

        self._window_icon_img: tk.PhotoImage | None = None
        self._header_ball_img: tk.PhotoImage | None = None
        self._header_banner_img: tk.PhotoImage | None = None
        self._header_container: ttk.Frame | None = None
        self._last_normal_geometry: str = "1180x880"

        self.settings_mgr = SettingsManager(
            specs=build_setting_specs(
                default_top_text=DEFAULT_TOP_TEXT,
                default_sub_text=DEFAULT_SUB_TEXT,
                default_summary_text=DEFAULT_SUMMARY_TEXT,
                default_format=DEFAULT_FORMAT,
                default_yolo_model=DEFAULT_YOLO_MODEL,
                default_line_color_label=DEFAULT_LINE_COLOR_LABEL,
                default_title_effect_label=DEFAULT_TITLE_EFFECT_LABEL,
                default_subtitle_effect_label=DEFAULT_SUBTITLE_EFFECT_LABEL,
                default_summary_effect_label=DEFAULT_SUMMARY_EFFECT_LABEL,
                sanitize_yolo_model=_sanitize_yolo_model_choice,
                transition_choices=TRANSITION_CHOICES,
                line_color_choices=LINE_COLOR_CHOICES,
                text_effect_labels=TEXT_EFFECT_LABELS,
                font_size_choices=FONT_SIZE_CHOICES,
                icon_style_choices=ICON_STYLE_CHOICES,
            ),
            fallback_root=default_root,
        )

        self._load_settings()
        self.bind("<Configure>", self._on_window_configure)
        self.protocol("WM_DELETE_WINDOW", self._on_close_save_settings)

        self._set_basketball_window_icon()
        self._build_ui()
        self._set_status_state("pronto")
        self._on_tipo_changed()
        self._refresh_all_panels()
        self._poll_log_queue()
        self._apply_windows_dark_titlebar()

    def _get_panel_bg(self, widget) -> str:
        return get_panel_bg(widget, self.style if HAS_TTKB else None)

    def _render_header_banner(self) -> None:
        if self._header_container is None:
            return

        for child in self._header_container.winfo_children():
            child.destroy()

        try:
            base_root = self.runner.root_dir()
        except Exception:
            base_root = None

        banner_photo = load_header_banner_photo(
            project_root=self.project_root,
            base_dir=base_root,
            max_height=140,
            max_width=646,
        )
        self._header_banner_img = banner_photo

        if banner_photo is not None:
            panel_bg = self._get_panel_bg(self._header_container)
            lbl = tk.Label(
                self._header_container,
                image=banner_photo,
                bg=panel_bg,
                bd=0,
                highlightthickness=0,
            )
            lbl.pack(anchor=W, pady=(0, 6))
            self._header_ball_img = None
            return

        app_style = self.style if HAS_TTKB else None
        self._header_ball_img = build_header_banner(self._header_container, app_style=app_style)

    def _refresh_all_panels(self) -> None:
        self._refresh_system_info()
        self.runner.refresh_in_videos_status()
        self.assets.refresh_extra_logo()
        self.assets.refresh_extra_assets_status()

    def _effective_text_effect(self, raw_val: str, default_code: str) -> str:
        cleaned = raw_val.strip()
        return TEXT_EFFECT_LABELS.get(cleaned, cleaned if cleaned in TEXT_EFFECT_LABELS.values() else default_code)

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

    def _on_window_configure(self, event) -> None:
        if event.widget is self:
            try:
                if self.state() == "normal":
                    self._last_normal_geometry = self.geometry()
            except Exception:
                pass

    def _apply_saved_window_geometry(self, geom: str, win_state: str = "normal") -> None:
        if not geom:
            return
        try:
            size_part = geom.split("+", 1)[0]
            w_val = max(720, int(size_part.lower().split("x", 1)[0]))
            h_val = max(520, int(size_part.lower().split("x", 1)[1]))
            rest = geom[len(size_part):]

            sanitized = f"{w_val}x{h_val}"
            if rest.startswith("+"):
                coords = rest[1:].split("+")
                if len(coords) == 2:
                    x_val, y_val = int(coords[0]), int(coords[1])
                    if 0 <= x_val < self.winfo_screenwidth() - 100 and 0 <= y_val < self.winfo_screenheight() - 100:
                        sanitized = f"{w_val}x{h_val}+{x_val}+{y_val}"

            self._last_normal_geometry = sanitized
            self.geometry(sanitized)
            if win_state == "zoomed":
                self.after(50, lambda: self.state("zoomed"))
        except Exception:
            pass

    def _load_settings(self) -> None:
        self.settings_mgr.load(self, apply_geometry=self._apply_saved_window_geometry, on_warning=self._append_log)

    def _save_settings(self) -> None:
        try:
            win_state = self.state()
        except Exception:
            win_state = "normal"
        if win_state == "normal":
            try:
                self._last_normal_geometry = self.geometry()
            except Exception:
                pass
        self.settings_mgr.save(self, last_normal_geometry=self._last_normal_geometry, win_state=win_state, on_warning=self._append_log)

    def _on_close_save_settings(self) -> None:
        base_dir = self.runner.root_dir()
        if self.runner.current_proc is not None and self.runner.current_proc.poll() is None:
            self.runner.terminate_process_tree(self.runner.current_proc)
            self.runner.kill_project_ffmpeg_processes(base_dir)
        self.runner.cleanup_video_temp_files(base_dir)
        self.assets.stop_music_playback()
        self._save_settings()
        self.destroy()

    def _get_ui_icon(self, name: str, color: str = "#38bdf8", size: int = 18, pack: str = DEFAULT_ICON_PACK) -> tk.PhotoImage | None:
        return self.icons.get(name, color=color, size=size, pack=pack)

    def _on_icon_style_changed(self, _event=None) -> None:
        self.icons.refresh_registered_buttons(compound=LEFT)
        self.runner.refresh_in_videos_status()
        self._refresh_system_info()
        self.assets.refresh_extra_assets_status()
        self._save_settings()

    def _set_basketball_window_icon(self) -> None:
        if not HAS_PIL or ImageTk is None:
            return
        try:
            try:
                base_root = self.runner.root_dir()
            except Exception:
                base_root = None

            custom_ico = resolve_custom_ico_path(
                project_root=self.project_root,
                base_dir=base_root,
                filename="bahs_icon.ico",
            )
            if custom_ico is not None and os.name == "nt":
                try:
                    self.iconbitmap(default=str(custom_ico))
                    self.iconbitmap(str(custom_ico))
                except Exception:
                    pass

            pil_icon = load_window_icon_pil(
                size=64,
                project_root=self.project_root,
                base_dir=base_root,
                filename="bahs_icon.ico",
            )
            if pil_icon is None:
                pil_icon = build_basketball_pil_image(64)
            if pil_icon is None:
                return

            resample = Image.Resampling.LANCZOS if (Image is not None and hasattr(Image, "Resampling")) else Image.LANCZOS
            self._window_icon_img = ImageTk.PhotoImage(pil_icon.resize((32, 32), resample))
            self.iconphoto(True, self._window_icon_img)

            if custom_ico is None and os.name == "nt" and base_root is not None:
                ico_path = base_root / "TMP" / "_bahs_ball_icon.ico"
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
            hwnd = ctypes.windll.user32.GetParent(self.winfo_id()) or self.winfo_id()
            value = ctypes.c_int(1)
            for attr in (20, 19):
                if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(value), ctypes.sizeof(value)) == 0:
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
        extra = {"image": icon_img, "compound": LEFT} if icon_img is not None else {}
        btn = (
            ttk.Button(parent, text=text, command=command, bootstyle=bootstyle, **extra, **kwargs)
            if HAS_TTKB
            else ttk.Button(parent, text=text, command=command, **extra, **kwargs)
        )
        if icon_name:
            self.icons.register_button(btn, icon_name, icon_color, icon_size)
        return btn

    def _make_step_badge(self, parent, code: str, color: str) -> tk.Canvas:
        return make_step_badge(parent, code, color, self._get_panel_bg(parent))

    def _set_status_state(self, state: str, current_step: int | None = None, total_steps: int | None = None, progress_pct: int | None = None) -> None:
        self.status_led.set_state(state, current_step=current_step, total_steps=total_steps, progress_pct=progress_pct)

    def _append_log_line(self, msg: str) -> None:
        self._append_log(f"{msg}\n")

    def _is_inside_log(self, widget) -> bool:
        if not hasattr(self, "log_text"):
            return False
        cur = widget
        while cur is not None:
            if cur == self.log_text:
                return True
            cur = getattr(cur, "master", None)
        return False

    def _build_ui(self) -> None:
        app_style = self.style if HAS_TTKB else None

        bottom_bar = ttk.Frame(self, padding=(10, 4, 10, 8))
        bottom_bar.pack(side=tk.BOTTOM, fill=X)

        root_scroll = build_scrollable_container(self, app_style=app_style, is_log_widget_fn=self._is_inside_log)
        main_pad = ttk.Frame(root_scroll, padding=10)
        main_pad.pack(fill=BOTH, expand=True)

        self._header_container = ttk.Frame(main_pad)
        self._header_container.pack(fill=X)
        self._render_header_banner()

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
        self._btn(row_dir, "Sfoglia...", self._choose_base_dir, bootstyle="info-outline", icon_name="folder_open", icon_color="#38bdf8").pack(side=LEFT, padx=(0, 4))
        self._btn(row_dir, "Crea Cartelle", self._init_dirs, bootstyle="secondary-outline", icon_name="create_new_folder", icon_color="#94a3b8").pack(side=LEFT, padx=(0, 8))

        ttk.Label(row_dir, text="Stile Icone:").pack(side=LEFT, padx=(0, 4))
        icon_style_combo = ttk.Combobox(row_dir, textvariable=self.icon_style_var, values=ICON_STYLE_CHOICES, state="readonly", width=9)
        icon_style_combo.pack(side=LEFT)
        icon_style_combo.bind("<<ComboboxSelected>>", self._on_icon_style_changed)

        self.sys_label = ttk.Label(left_info, text="")
        self.sys_label.pack(anchor=W, pady=(5, 0))

        row_in = ttk.Frame(left_info)
        row_in.pack(fill=X, pady=(4, 0))
        self.in_status_lbl = ttk.Label(row_in, text="Cartella IN: -")
        self.in_status_lbl.pack(side=LEFT, fill=X, expand=True)
        self._btn(row_in, "Carica Video in IN...", lambda: self.runner.upload_videos_to_in(), bootstyle="success-outline", icon_name="upload", icon_color="#22c55e").pack(side=LEFT, padx=(0, 4))
        self._btn(row_in, "Pulisci IN/", self.runner.clear_in_folder, bootstyle="danger-outline", icon_name="delete", icon_color="#ef4444").pack(side=LEFT, padx=(0, 4))
        self._btn(row_in, "Aggiorna", self.runner.refresh_in_videos_status, bootstyle="secondary-outline", icon_name="refresh", icon_color="#94a3b8").pack(side=LEFT)

        self.logo_preview_lbl = tk.Label(
            top_grid,
            text="Logo",
            bg=self._get_panel_bg(top_grid),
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

        for tab_frame, label, icon_key, icon_col in (
            (tab_pipe, " Pipeline & Step ", "play_circle", "#f97316"),
            (tab_adv, " Parametri Avanzati ", "tune", "#38bdf8"),
            (tab_assets, " Risorse Personalizzate ", "palette", "#ec4899"),
        ):
            ic = self._get_ui_icon(icon_key, color=icon_col, size=18)
            notebook.add(tab_frame, text=label, image=ic or "", compound=LEFT if ic else "none")

        self._build_pipeline_tab(tab_pipe)
        self._build_advanced_tab(tab_adv)
        self._build_assets_tab(tab_assets)

        action_bar = ttk.Frame(bottom_bar)
        action_bar.pack(fill=X)

        self.btn_run_all = self._btn(
            action_bar,
            "Avvia Pipeline Singola",
            self.runner.start_full_pipeline,
            bootstyle="success",
            icon_name="play_arrow",
            icon_color="#ffffff",
        )
        self.btn_run_all.pack(side=LEFT, padx=(0, 6))

        self.btn_run_full_seq = self._btn(
            action_bar,
            "Avvia Pipeline Completa",
            self.runner.start_multi_stage_pipeline,
            bootstyle="danger",
            icon_name="play_arrow",
            icon_color="#ffffff",
        )
        self.btn_run_full_seq.pack(side=LEFT, padx=(0, 6))

        self.btn_stop = self._btn(action_bar, "Interrompi Pipeline", self.runner.stop_process, bootstyle="danger", icon_name="stop", icon_color="#ffffff")
        self.btn_stop.configure(state=DISABLED)
        self.btn_stop.pack(side=LEFT, padx=(0, 12))

        for btn_text, cmd, style, ic_name, ic_col in (
            ("FINAL/", lambda: self._open_folder("FINAL"), "info-outline", "folder", "#38bdf8"),
            ("OUT/", lambda: self._open_folder("OUT"), "secondary-outline", "folder", "#94a3b8"),
            ("LOG/", lambda: self._open_folder("LOG"), "secondary-outline", "description", "#94a3b8"),
            ("Pulisci Cartelle (but not timestamps)", self.runner.clean_workspace_dirs_keep_timestamps, "warning-outline", "auto_delete", "#f59e0b"),
            ("Pulisci Logs", self.runner.clear_log, "warning-outline", "cleaning_services", "#f59e0b"),
            ("Pulisci Cartelle (all)", self.runner.clean_workspace_dirs, "warning-outline", "auto_delete", "#f59e0b"),
        ):
            self._btn(action_bar, btn_text, cmd, bootstyle=style, icon_name=ic_name, icon_color=ic_col).pack(side=LEFT, padx=(0, 4))

        panel_bg = self._get_panel_bg(action_bar)
        status_holder = tk.Frame(action_bar, bg=panel_bg, bd=0, highlightthickness=0)
        status_holder.pack(side=RIGHT, padx=(8, 2))

        self.status_canvas = tk.Canvas(status_holder, width=22, height=22, bg=panel_bg, highlightthickness=0, bd=0)
        self.status_canvas.pack(side=LEFT, padx=(0, 6))

        self.status_text_lbl = tk.Label(status_holder, text="Pronto", font=("Segoe UI", 9, "bold"), fg="#ffffff", bg=panel_bg)
        self.status_text_lbl.pack(side=LEFT)

    def _build_pipeline_tab(self, parent: ttk.Frame) -> None:
        cfg = ttk.LabelFrame(parent, text="  Parametri Incontro  ", padding=8)
        cfg.pack(fill=X, pady=(0, 8))
        cfg.columnconfigure(1, weight=1)
        cfg.columnconfigure(3, weight=2)

        ttk.Label(cfg, text="Tipo Incontro:").grid(row=0, column=0, sticky=W, pady=3)
        tipo_combo = ttk.Combobox(cfg, textvariable=self.tipo_var, values=["HIGHLIGHTS", "GAMEDAY", "FRIENDLY MATCH"], state="readonly", width=24)
        tipo_combo.grid(row=0, column=1, sticky=W, padx=(8, 16), pady=3)
        tipo_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_tipo_changed())

        ttk.Label(cfg, text="Formato Output:").grid(row=0, column=2, sticky=W, pady=3)
        fmt_row = ttk.Frame(cfg)
        fmt_row.grid(row=0, column=3, sticky=W, padx=(8, 0), pady=3)
        self.fmt_combo = ttk.Combobox(fmt_row, textvariable=self.formato_var, values=["1080P", "REEL"], state="readonly", width=12)
        self.fmt_combo.pack(side=LEFT)
        self.fmt_hint_label = ttk.Label(fmt_row, text="")
        self.fmt_hint_label.pack(side=LEFT, padx=(6, 0))

        ttk.Label(cfg, text="Sottotitolo overlay:").grid(row=1, column=0, sticky=W, pady=3)
        ttk.Entry(cfg, textvariable=self.sottotitolo_var).grid(row=1, column=1, sticky=EW, padx=(8, 16), pady=3)

        ttk.Label(cfg, text="Sommario overlay:").grid(row=1, column=2, sticky=W, pady=3)
        ttk.Entry(cfg, textvariable=self.sommario_var).grid(row=1, column=3, sticky=EW, padx=(8, 0), pady=3)

        steps_box = ttk.LabelFrame(parent, text="  Esecuzione Singolo Step  ", padding=6)
        steps_box.pack(fill=X, pady=(0, 8))
        steps_box.columnconfigure(0, weight=1, uniform="steps_col")
        steps_box.columnconfigure(1, weight=1, uniform="steps_col")

        desc_color = "#9aa5b4" if HAS_TTKB else "#666666"
        for idx, (script_name, code, color, title, desc, _is_interactive) in enumerate(ALL_STEP_SCRIPTS):
            r, c = divmod(idx, 2)
            row_frame = ttk.Frame(steps_box, padding=(4, 2))
            row_frame.grid(row=r, column=c, sticky=EW, padx=4, pady=2)
            row_frame.columnconfigure(1, weight=1)

            self._make_step_badge(row_frame, code, color).grid(row=0, column=0, rowspan=2, sticky=W, padx=(0, 8))
            ttk.Label(row_frame, text=title, font=("Segoe UI", 9, "bold")).grid(row=0, column=1, sticky=W)
            tk.Label(row_frame, text=desc, font=("Segoe UI", 8), fg=desc_color, bg=self._get_panel_bg(row_frame), anchor=W).grid(row=1, column=1, sticky=EW)
            self._btn(
                row_frame,
                "Esegui",
                command=lambda s=script_name: self.runner.start_single_step(s),
                bootstyle="primary-outline",
                icon_name="play_arrow",
                icon_color="#38bdf8",
                icon_size=16,
            ).grid(row=0, column=2, rowspan=2, padx=(8, 0))

        log_box = ttk.LabelFrame(parent, text="  Output Elaborazione  ", padding=8)
        log_box.pack(fill=BOTH, expand=False)

        self.log_text = tk.Text(
            log_box,
            height=14,
            wrap=tk.NONE,
            font=("Consolas", 9),
            bg="#0d1117" if HAS_TTKB else "#111111",
            fg="#e6edf3" if HAS_TTKB else "#f0f0f0",
            insertbackground="#e6edf3" if HAS_TTKB else "#f0f0f0",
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
        app_style = self.style if HAS_TTKB else None
        grid_wrap = ttk.Frame(parent)
        grid_wrap.pack(fill=BOTH, expand=True)
        grid_wrap.columnconfigure(0, weight=1, uniform="adv_col")
        grid_wrap.columnconfigure(1, weight=1, uniform="adv_col")

        ts_box = ttk.LabelFrame(grid_wrap, padding=8)
        ts_box.grid(row=0, column=0, sticky="nsew", padx=(0, 5), pady=(0, 6))
        build_adv_step_header(ts_box, "03", "#f59e0b", "Identifica Timestamp", "Velocità riproduzione durante la marcatura dal vivo", app_style=app_style)
        ts_ctrls = ttk.Frame(ts_box)
        ts_ctrls.pack(fill=X, padx=(38, 0))
        ttk.Label(ts_ctrls, text="Velocità:").pack(side=LEFT)
        ttk.Combobox(ts_ctrls, textvariable=self.ts_speed_var, values=["1.0", "2.0", "4.0"], state="readonly", width=7).pack(side=LEFT, padx=(6, 0))
        add_param_guide(ts_box, [("Velocità", "Moltiplica la velocità del player OpenCV", "1.0, 2.0, 4.0")], app_style=app_style)

        split_box = ttk.LabelFrame(grid_wrap, padding=8)
        split_box.grid(row=0, column=1, sticky="nsew", padx=(5, 0), pady=(0, 6))
        build_adv_step_header(split_box, "04", "#ef4444", "Taglio Clip", "Margine in secondi prima e dopo ogni timestamp salvato", app_style=app_style)
        split_ctrls = ttk.Frame(split_box)
        split_ctrls.pack(fill=X, padx=(38, 0))
        ttk.Label(split_ctrls, text="Prima (s):").pack(side=LEFT)
        ttk.Entry(split_ctrls, textvariable=self.before_var, width=7).pack(side=LEFT, padx=(4, 14))
        ttk.Label(split_ctrls, text="Dopo (s):").pack(side=LEFT)
        ttk.Entry(split_ctrls, textvariable=self.after_var, width=7).pack(side=LEFT, padx=(4, 0))
        add_param_guide(split_box, [("Prima / Dopo (s)", "Secondi di anticipo (>= 0.0, def. 3.0) e coda (> 0.0, def. 3.0) sul timestamp", "0.0 - 20.0")], app_style=app_style)

        yolo_box = ttk.LabelFrame(grid_wrap, padding=8)
        yolo_box.grid(row=1, column=0, columnspan=2, sticky="nsew", pady=(0, 6))
        build_adv_step_header(
            yolo_box,
            "05",
            "#a855f7",
            "Converti REEL (YOLO)",
            "Modello obbligatorio da menu a tendina, dispositivo, soglie, risoluzione inferenza, smoothing e log verbose su Excel in LOG/",
            app_style=app_style,
        )
        yolo_ctrls = ttk.Frame(yolo_box)
        yolo_ctrls.pack(fill=X, padx=(38, 0))
        ttk.Label(yolo_ctrls, text="Modello:").pack(side=LEFT)
        self.model_var.set(_sanitize_yolo_model_choice(self.model_var.get()))
        model_combo = ttk.Combobox(yolo_ctrls, textvariable=self.model_var, values=YOLO_MODEL_CHOICES, state="readonly", width=12)
        model_combo.pack(side=LEFT, padx=(4, 10))
        model_combo.bind("<<ComboboxSelected>>", lambda _e: self.model_var.set(_sanitize_yolo_model_choice(self.model_var.get())))

        for lbl, var, w in (("Device:", self.device_var, 8), ("Conf:", self.conf_var, 6), ("Alpha:", self.alpha_var, 6), ("Gap:", self.gap_var, 5)):
            ttk.Label(yolo_ctrls, text=lbl).pack(side=LEFT)
            ttk.Entry(yolo_ctrls, textvariable=var, width=w).pack(side=LEFT, padx=(4, 10))

        ttk.Label(yolo_ctrls, text="Imgsz:").pack(side=LEFT)
        ttk.Combobox(yolo_ctrls, textvariable=self.imgsz_var, values=["1280", "960", "640", "auto"], width=7).pack(side=LEFT, padx=(4, 12))

        cb_kwargs = {"text": "Verbose logs (Excel in LOG/)", "variable": self.verbose_logs_var}
        if HAS_TTKB:
            cb_kwargs["bootstyle"] = "round-toggle"
        ttk.Checkbutton(yolo_ctrls, **cb_kwargs).pack(side=LEFT)

        add_param_guide(
            yolo_box,
            [
                (
                    "Modello",
                    "Dimensione del peso YOLO (n → x): maggiore precisione, ma più tempi di calcolo e VRAM. Se assente in EXTRA/MODEL/, viene scaricato da GitHub.",
                    "yolo26n.pt .. yolo26x.pt",
                ),
                (
                    "Device",
                    "Hardware su cui eseguire l'inferenza (selezione automatica, GPU NVIDIA o CPU).",
                    "auto | cuda | cpu",
                ),
                (
                    "Conf",
                    "Soglia minima di confidenza rilevamento: valori più alti riducono i falsi positivi ma aumentano i buchi di rilevamento.",
                    "0.01 - 1.0 (def. 0.40)",
                ),
                (
                    "Alpha",
                    "Fattore di smoothing del tracking camera: valori più alti rendono l'inquadratura più reattiva ma meno fluida.",
                    "0.05 - 1.0 (def. 0.10)",
                ),
                (
                    "Gap",
                    "Numero massimo di frame consecutivi senza rilevamento coperti per interpolazione: valori più alti coprono buchi più lunghi ma con interpolazione meno precisa.",
                    ">= 1 (def. 60)",
                ),
                (
                    "Imgsz",
                    "Risoluzione di inferenza: valori più alti aiutano a rilevare palloni piccoli o lontani, ma rallentano l'elaborazione.",
                    "320 - 1920 o auto (def. 1280)",
                ),
                (
                    "Verbose logs",
                    "Abilita il log dettagliato e salva il report Excel (.xlsx) nella cartella LOG/.",
                    "ON / OFF",
                ),
            ],
            app_style=app_style,
        )

        merge_box = ttk.LabelFrame(grid_wrap, padding=8)
        merge_box.grid(row=2, column=0, sticky="nsew", padx=(0, 5))
        build_adv_step_header(merge_box, "06", "#10b981", "Unisci Clip", "Effetto di transizione tra clip (wiki FFmpeg Xfade), anteprima in loop, flash e nome file", app_style=app_style)

        merge_body = ttk.Frame(merge_box)
        merge_body.pack(fill=X, padx=(38, 0))
        merge_left = ttk.Frame(merge_body)
        merge_left.pack(side=LEFT, fill=X, expand=True)

        merge_ctrls = ttk.Frame(merge_left)
        merge_ctrls.pack(fill=X)
        ttk.Label(merge_ctrls, text="Effetto:").pack(side=LEFT)
        ttk.Combobox(merge_ctrls, textvariable=self.transition_var, values=TRANSITION_CHOICES, state="readonly", width=16).pack(side=LEFT, padx=(6, 0))

        merge_toggles = ttk.Frame(merge_left)
        merge_toggles.pack(fill=X, pady=(6, 0))
        for txt, var in (("Flash canestro", self.flash_var), ("No fade", self.no_fade_var)):
            kwargs = {"text": txt, "variable": var}
            if HAS_TTKB:
                kwargs["bootstyle"] = "round-toggle"
            ttk.Checkbutton(merge_toggles, **kwargs).pack(side=LEFT, padx=(0, 10))

        self.transition_preview = TransitionPreviewBox(merge_body, transition_var=self.transition_var, flash_var=self.flash_var, width=136, height=74, is_dark=HAS_TTKB)
        self.transition_preview.pack(side=RIGHT, padx=(10, 0))

        add_param_guide(merge_box, [
            ("Effetti Xfade", "Tutti gli effetti della wiki FFmpeg Xfade + cycle_mix e basket_flash", "54 effetti disponibili"),
            ("Anteprima loop", "Ciclo continuo dell'effetto selezionato (Clip A -> Clip B)", "aggiornamento live"),
        ], app_style=app_style)

        overlay_box = ttk.LabelFrame(grid_wrap, padding=8)
        overlay_box.grid(row=2, column=1, sticky="nsew", padx=(5, 0))
        build_adv_step_header(overlay_box, "11", "#06b6d4", "Testo + Logo", "Durata banner, dimensioni font separate (1080P / REEL) e animazioni", app_style=app_style)

        overlay_body = ttk.Frame(overlay_box)
        overlay_body.pack(fill=X, padx=(38, 0))
        overlay_body.columnconfigure(1, weight=1)

        ttk.Label(overlay_body, text="Durata (s):").grid(row=0, column=0, sticky=W, pady=(0, 4))
        dur_row = ttk.Frame(overlay_body)
        dur_row.grid(row=0, column=1, sticky=EW, pady=(0, 4))
        ttk.Entry(dur_row, textvariable=self.duration_var, width=8).pack(side=LEFT)

        for idx_eff, (lbl_txt, var_obj) in enumerate((
            ("Titolo:", self.title_effect_var),
            ("Sottotitolo:", self.subtitle_effect_var),
            ("Sommario:", self.summary_effect_var),
        ), start=1):
            ttk.Label(overlay_body, text=lbl_txt).grid(row=idx_eff, column=0, sticky=W, pady=(0, 4))
            ttk.Combobox(overlay_body, textvariable=var_obj, values=list(TEXT_EFFECT_LABELS.keys()), state="readonly").grid(row=idx_eff, column=1, sticky=EW, pady=(0, 4))

        fs_grid = ttk.Frame(overlay_body)
        fs_grid.grid(row=4, column=0, columnspan=2, sticky=EW, pady=(2, 0))
        for col_i in (1, 2, 3):
            fs_grid.columnconfigure(col_i, weight=1, uniform="fs_col")

        for col_i, h_txt in enumerate(("Formato", "Titolo", "Sottotitolo", "Sommario")):
            ttk.Label(fs_grid, text=h_txt, font=("Segoe UI", 8, "bold")).grid(row=0, column=col_i, sticky=W, padx=(0 if col_i == 0 else 3, 6 if col_i == 0 else 3))

        for row_i, (fmt_lbl, triple) in enumerate((
            ("1080P:", (self.fhd_title_fontsize_var, self.fhd_subtitle_fontsize_var, self.fhd_summary_fontsize_var)),
            ("REEL:", (self.reel_title_fontsize_var, self.reel_subtitle_fontsize_var, self.reel_summary_fontsize_var)),
        ), start=1):
            ttk.Label(fs_grid, text=fmt_lbl).grid(row=row_i, column=0, sticky=W, padx=(0, 6), pady=(2 if row_i == 1 else 3, 0))
            for col_i, f_var in enumerate(triple, start=1):
                ttk.Combobox(fs_grid, textvariable=f_var, values=FONT_SIZE_CHOICES, width=6).grid(row=row_i, column=col_i, sticky=EW, padx=3, pady=(2 if row_i == 1 else 3, 0))

        add_param_guide(overlay_box, [
            ("Font 1080P / REEL", "Auto = default formato (1080P: 80/64/44, REEL: 80/54/38)", "Auto, 12-240"),
            ("Effetto testo", "Default: A blocchi (stile Canva); disponibili dissolvenze, scorrimento o statico", "def. 15.0s"),
        ], app_style=app_style)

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
            self._make_step_badge(row, code, color).pack(side=LEFT, padx=(0, 10))

            info_col = ttk.Frame(row)
            info_col.pack(side=LEFT, fill=X, expand=True)
            ttk.Label(info_col, text=title, font=("Segoe UI", 9, "bold")).pack(anchor=W)

            status_lbl = tk.Label(info_col, text="Attuale: -", font=("Segoe UI", 8), fg=muted_color, bg=self._get_panel_bg(info_col), anchor=W)
            status_lbl.pack(anchor=W, pady=(1, 0))
            setattr(self, lbl_attr, status_lbl)

            if kind == "line_color":
                color_combo = ttk.Combobox(row, textvariable=self.line_color_var, values=list(LINE_COLOR_CHOICES.keys()), state="readonly", width=26)
                color_combo.pack(side=RIGHT, padx=(8, 0))
                color_combo.bind("<<ComboboxSelected>>", lambda _e: self.assets.on_line_color_changed())
                line_prev = tk.Canvas(row, width=100, height=34, bg=preview_bg, highlightthickness=0, bd=0)
                line_prev.pack(side=RIGHT, padx=(8, 4))
                setattr(self, preview_attr, line_prev)
                continue

            self._btn(
                row,
                "Carica...",
                command=lambda k=kind: self.assets.install_custom_asset(k),
                bootstyle="info-outline",
                icon_name="upload",
                icon_color="#38bdf8",
            ).pack(side=RIGHT, padx=(8, 0))

            if preview_attr:
                prev_lbl = tk.Label(row, text="Anteprima", bg=preview_bg, fg=muted_color, relief=tk.FLAT, bd=0, highlightthickness=0)
                prev_lbl.pack(side=RIGHT, padx=(8, 4))
                setattr(self, preview_attr, prev_lbl)
            elif kind == "music":
                self.assets.btn_play_music = self._btn(
                    row,
                    "Ascolta",
                    self.assets.toggle_music_playback,
                    bootstyle="success-outline",
                    icon_name="play_arrow",
                    icon_color="#22c55e",
                )
                self.assets.btn_play_music.pack(side=RIGHT, padx=(6, 4))

        self.assets.refresh_extra_assets_status()

    def _on_tipo_changed(self) -> None:
        if self.tipo_var.get() == "HIGHLIGHTS":
            self.fmt_combo.configure(state="readonly")
            self.fmt_hint_label.configure(text="")
        else:
            self.formato_var.set("1080P")
            self.fmt_combo.configure(state=DISABLED)
            self.fmt_hint_label.configure(text="(fisso 1080P)")

    def _effective_tipo(self) -> str:
        return self.tipo_var.get().strip() or DEFAULT_TOP_TEXT

    def _effective_formato(self) -> str:
        return "1080P" if self.tipo_var.get() != "HIGHLIGHTS" else (self.formato_var.get().strip().upper() or DEFAULT_FORMAT)

    def _choose_base_dir(self) -> None:
        chosen = filedialog.askdirectory(initialdir=self.base_dir_var.get() or ".")
        if chosen:
            self.assets.stop_music_playback()
            self.runner.gui_log_file = None
            self.base_dir_var.set(chosen)
            self._load_settings()
            self._set_basketball_window_icon()
            self._render_header_banner()
            self._on_tipo_changed()
            self._refresh_all_panels()

    def _init_dirs(self) -> None:
        root = self.runner.root_dir()
        ensure_project_dirs(root, include_model_dir=True)
        (root / "EXTRA" / "BACKUP").mkdir(parents=True, exist_ok=True)
        (root / "MUSIC").mkdir(parents=True, exist_ok=True)
        self.runner.refresh_in_videos_status()
        self.assets.refresh_extra_logo()
        self.assets.refresh_extra_assets_status()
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
        target = self.runner.root_dir() / sub
        target.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            os.startfile(str(target))  # type: ignore[attr-defined]

    def _append_log(self, text: str) -> None:
        self.log_queue.put(text)

    def _set_status_from_worker(self, state: str, current_step: int | None = None, total_steps: int | None = None, progress_pct: int | None = None) -> None:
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

    def _on_worker_finished(self) -> None:
        self.btn_run_all.configure(state=NORMAL)
        if hasattr(self, "btn_run_full_seq"):
            self.btn_run_full_seq.configure(state=NORMAL)
        self.btn_stop.configure(state=DISABLED)
        self.runner.refresh_in_videos_status()


def main() -> None:
    _set_windows_app_user_model_id()
    app = BahsGuiApp()
    app.mainloop()


if __name__ == "__main__":
    main()