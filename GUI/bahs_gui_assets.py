import math
import os
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox

try:
    from PIL import Image, ImageTk
    HAS_PIL = True
except ImportError:
    Image = None
    ImageTk = None
    HAS_PIL = False

from bahs_core import FONT_EXTS, LOGO_EXTS, cleanup_temp_paths, copy_file_buffered, ensure_project_dirs
from bahs_gui_icons import build_font_preview_photo
from bahs_gui_preview import hex_to_rgb

MUSIC_EXTS = {".mp3", ".wav", ".aac", ".m4a", ".ogg", ".flac"}


class AssetsManager:
    def __init__(
        self,
        app,
        base_dir_var: tk.StringVar,
        line_color_var: tk.StringVar,
        line_color_choices: dict[str, str],
        default_line_color_label: str,
        is_dark_theme: bool = True,
    ) -> None:
        self.app = app
        self.base_dir_var = base_dir_var
        self.line_color_var = line_color_var
        self.line_color_choices = line_color_choices
        self.default_line_color_label = default_line_color_label
        self.is_dark_theme = is_dark_theme

        self.audio_proc: subprocess.Popen | None = None
        self.btn_play_music = None

        self._extra_logo_img: tk.PhotoImage | None = None
        self._asset_tab_logo_img: tk.PhotoImage | None = None
        self._asset_tab_font_title_img: tk.PhotoImage | None = None
        self._asset_tab_font_sub_img: tk.PhotoImage | None = None
        self._asset_tab_font_sum_img: tk.PhotoImage | None = None

    def root_dir(self) -> Path:
        return Path(self.base_dir_var.get().strip() or ".").resolve()

    def effective_line_color_hex(self) -> str:
        raw = self.line_color_var.get().strip()
        if raw in self.line_color_choices:
            return self.line_color_choices[raw]
        if "(" in raw and raw.endswith(")"):
            inside = raw.rsplit("(", 1)[-1][:-1].strip()
            if inside.startswith("#") and len(inside) == 7:
                return inside
        if raw.startswith("#") and len(raw) == 7:
            return raw
        return self.line_color_choices[self.default_line_color_label]

    def on_line_color_changed(self) -> None:
        if hasattr(self.app, "asset_line_color_lbl"):
            self.app.asset_line_color_lbl.configure(text=f"Attuale: {self.line_color_var.get()}")
        if hasattr(self.app, "asset_line_color_preview"):
            self.app.asset_line_color_preview.delete("all")
            self.app.asset_line_color_preview.create_rectangle(
                6, 13, 94, 21, fill=self.effective_line_color_hex(), outline="#334155", width=1
            )

    def scan_extra_folder(self, extra_dir: Path) -> tuple[Path | None, Path | None, dict[str, Path]]:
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
        return (
            preferred_logo or (exact_logos[0] if exact_logos else None),
            preferred_font or (generic_fonts[0] if generic_fonts else None),
            role_fonts,
        )

    def find_extra_music(self, base_dir: Path | None = None) -> Path | None:
        root = (base_dir or self.root_dir()).resolve()
        music_dir = root / "MUSIC"
        if not music_dir.is_dir():
            return None
        tracks = []
        for p in music_dir.iterdir():
            if p.suffix.lower() in MUSIC_EXTS:
                try:
                    if p.is_file() and p.stat().st_size > 0:
                        tracks.append(p)
                except OSError:
                    continue
        tracks.sort()
        return tracks[0] if tracks else None

    def load_scaled_photo(self, file_path: Path, max_w: int, max_h: int, bg_hex: str | None = None) -> tk.PhotoImage | None:
        if HAS_PIL and Image is not None and ImageTk is not None:
            pil_img = Image.open(file_path)
            if pil_img.mode != "RGBA":
                pil_img = pil_img.convert("RGBA")
            pil_img.thumbnail((max_w, max_h), Image.Resampling.LANCZOS)
            if bg_hex:
                pil_img = Image.alpha_composite(
                    Image.new("RGBA", pil_img.size, hex_to_rgb(bg_hex) + (255,)),
                    pil_img,
                )
            return ImageTk.PhotoImage(pil_img)

        tk_img = tk.PhotoImage(file=str(file_path))
        scale = max(1, math.ceil(max(tk_img.width() / max_w, tk_img.height() / max_h)))
        return tk_img.subsample(scale, scale) if scale > 1 else tk_img

    def _apply_font_preview_widget(
        self,
        label_widget: tk.Label,
        img_attr: str,
        font_file: Path | None,
        sample_text: str,
    ) -> None:
        if font_file and font_file.is_file():
            preview_img = build_font_preview_photo(
                font_file,
                sample_text=sample_text,
                box_w=230,
                box_h=38,
                is_dark_theme=self.is_dark_theme,
            )
            if preview_img is not None:
                setattr(self, img_attr, preview_img)
                label_widget.configure(
                    image=preview_img,
                    text="",
                    width=preview_img.width(),
                    height=preview_img.height(),
                )
                return
            setattr(self, img_attr, None)
            label_widget.configure(image="", text=f"Font: {font_file.name}", font=("Segoe UI", 9, "bold"), width=24, height=2)
            return

        setattr(self, img_attr, None)
        label_widget.configure(image="", text="Nessun font", font=("Segoe UI", 8), width=24, height=2)

    def refresh_asset_tab_previews(
        self,
        logo_file: Path | None,
        font_title_file: Path | None,
        font_sub_file: Path | None,
        font_sum_file: Path | None,
    ) -> None:
        if hasattr(self.app, "asset_logo_preview_lbl"):
            bg_hex = self.app._get_panel_bg(self.app.asset_logo_preview_lbl.master)
            self.app.asset_logo_preview_lbl.configure(bg=bg_hex)
            if logo_file and logo_file.is_file():
                try:
                    self._asset_tab_logo_img = self.load_scaled_photo(logo_file, max_w=135, max_h=68, bg_hex=bg_hex)
                    if self._asset_tab_logo_img is not None:
                        self.app.asset_logo_preview_lbl.configure(
                            image=self._asset_tab_logo_img,
                            text="",
                            width=self._asset_tab_logo_img.width(),
                            height=self._asset_tab_logo_img.height(),
                        )
                    else:
                        self.app.asset_logo_preview_lbl.configure(image="", text=logo_file.name, width=16, height=3)
                except Exception:
                    self._asset_tab_logo_img = None
                    self.app.asset_logo_preview_lbl.configure(image="", text="Anteprima N/D", width=16, height=3)
            else:
                self._asset_tab_logo_img = None
                self.app.asset_logo_preview_lbl.configure(image="", text="Nessun logo", width=16, height=3)

        for attr_lbl, attr_img, f_path, txt in (
            ("asset_font_title_preview_lbl", "_asset_tab_font_title_img", font_title_file, "TITOLO · Abc 123"),
            ("asset_font_sub_preview_lbl", "_asset_tab_font_sub_img", font_sub_file, "Sottotitolo · Abc 123"),
            ("asset_font_sum_preview_lbl", "_asset_tab_font_sum_img", font_sum_file, "Sommario · Abc 123"),
        ):
            if hasattr(self.app, attr_lbl):
                self._apply_font_preview_widget(getattr(self.app, attr_lbl), attr_img, f_path, txt)

    def refresh_extra_logo(self) -> None:
        if not hasattr(self.app, "logo_preview_lbl"):
            return
        logo_path, _, _ = self.scan_extra_folder(self.root_dir() / "EXTRA")
        bg_hex = self.app._get_panel_bg(self.app.logo_preview_lbl.master)
        self.app.logo_preview_lbl.configure(bg=bg_hex)

        if not logo_path:
            self._extra_logo_img = None
            self.app.logo_preview_lbl.configure(image="", text="No logo.png", width=22, height=5)
            return

        try:
            scaled_img = self.load_scaled_photo(logo_path, max_w=230, max_h=115, bg_hex=bg_hex)
            if scaled_img is not None:
                self._extra_logo_img = scaled_img
                self.app.logo_preview_lbl.configure(
                    image=self._extra_logo_img,
                    text="",
                    width=self._extra_logo_img.width(),
                    height=self._extra_logo_img.height(),
                )
            else:
                self._extra_logo_img = None
                self.app.logo_preview_lbl.configure(image="", text="Logo err", width=22, height=5)
        except Exception:
            self._extra_logo_img = None
            self.app.logo_preview_lbl.configure(image="", text="Logo err", width=22, height=5)

    def refresh_extra_assets_status(self) -> None:
        root = self.root_dir()
        logo_file, fallback_font, role_fonts = self.scan_extra_folder(root / "EXTRA")
        font_title_file = role_fonts.get("font_title") or fallback_font
        font_sub_file = role_fonts.get("font_sub_title") or fallback_font
        font_sum_file = role_fonts.get("font_summary") or fallback_font
        music_file = self.find_extra_music(root)

        updates = [
            ("asset_logo_lbl", logo_file),
            ("asset_font_title_lbl", font_title_file),
            ("asset_font_sub_lbl", font_sub_file),
            ("asset_font_sum_lbl", font_sum_file),
            ("asset_music_lbl", music_file),
        ]
        for attr_name, path_obj in updates:
            if hasattr(self.app, attr_name):
                getattr(self.app, attr_name).configure(
                    text=f"Attuale: {path_obj.name}" if path_obj else "Attuale: nessuno"
                )

        self.refresh_asset_tab_previews(logo_file, font_title_file, font_sub_file, font_sum_file)
        self.on_line_color_changed()

        if self.btn_play_music is not None:
            has_music = music_file is not None and music_file.is_file()
            if not has_music:
                self.stop_music_playback()
            self.btn_play_music.configure(state=tk.NORMAL if has_music else tk.DISABLED)

    def _backup_existing_files(self, backup_dir: Path, files_to_backup: list[Path], stamp: str) -> list[str]:
        moved_names: list[str] = []
        seen: set[Path] = set()
        for src in files_to_backup:
            if src in seen or not src.is_file():
                continue
            seen.add(src)
            backup_dir.mkdir(parents=True, exist_ok=True)
            dest = backup_dir / f"{src.stem}_{stamp}{src.suffix}"
            counter = 1
            while dest.exists():
                dest = backup_dir / f"{src.stem}_{stamp}_{counter}{src.suffix}"
                counter += 1
            shutil.move(str(src), str(dest))
            moved_names.append(dest.name)
        return moved_names

    def install_custom_asset(self, kind: str) -> None:
        root = self.root_dir()
        ensure_project_dirs(root, include_model_dir=True)
        extra_dir = root / "EXTRA"
        music_dir = root / "MUSIC"

        if kind == "logo":
            filetypes = [("Immagini Logo", "*.png *.jpg *.jpeg *.webp *.bmp"), ("Tutti i file", "*.*")]
            title_dlg = "Seleziona Logo"
        elif kind in ("font_title", "font_sub_title", "font_summary"):
            filetypes = [("Font", "*.ttf *.otf *.ttc *.woff *.woff2"), ("Tutti i file", "*.*")]
            title_dlg = {
                "font_title": "Seleziona Font Titolo",
                "font_sub_title": "Seleziona Font Sottotitolo",
            }.get(kind, "Seleziona Font Sommario")
        else:
            filetypes = [("File Audio", "*.mp3 *.wav *.aac *.m4a *.ogg *.flac"), ("Tutti i file", "*.*")]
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
            existing = [
                p for p in extra_dir.iterdir()
                if p.is_file() and (p.stem.lower() == "logo" or p.suffix.lower() in LOGO_EXTS)
            ]
            moved = self._backup_existing_files(extra_dir / "BACKUP", existing, stamp)
            ext = src_path.suffix.lower() if src_path.suffix.lower() in LOGO_EXTS else ".png"
            target_path = extra_dir / f"logo{ext}"
            copy_file_buffered(src_path, target_path)
            self.refresh_extra_logo()
            self.refresh_extra_assets_status()
            if moved:
                self.app._append_log(f"[EXTRA] Backup in EXTRA/BACKUP/: {', '.join(moved)}\n")
            self.app._append_log(f"[EXTRA] Caricato {kind}: {target_path.name}\n")
        elif kind in ("font_title", "font_sub_title", "font_summary"):
            extra_dir.mkdir(parents=True, exist_ok=True)
            existing = [
                p for p in extra_dir.iterdir()
                if p.is_file() and p.stem.lower() == kind and p.suffix.lower() in FONT_EXTS
            ]
            moved = self._backup_existing_files(extra_dir / "BACKUP", existing, stamp)
            ext = src_path.suffix.lower() if src_path.suffix.lower() in FONT_EXTS else ".ttf"
            target_path = extra_dir / f"{kind}{ext}"
            copy_file_buffered(src_path, target_path)
            self.refresh_extra_assets_status()
            if moved:
                self.app._append_log(f"[EXTRA] Backup in EXTRA/BACKUP/: {', '.join(moved)}\n")
            self.app._append_log(f"[EXTRA] Caricato {kind}: {target_path.name}\n")
        else:
            self.stop_music_playback()
            music_dir.mkdir(parents=True, exist_ok=True)
            old_mp3 = [p for p in music_dir.iterdir() if p.is_file() and p.suffix.lower() == ".mp3"]
            cleanup_temp_paths(old_mp3, self.app._append_log_line)
            target_path = music_dir / src_path.name
            copy_file_buffered(src_path, target_path)
            self.refresh_extra_assets_status()
            if old_mp3:
                self.app._append_log(f"[MUSIC] Rimossi file .mp3 precedenti: {', '.join(p.name for p in old_mp3)}\n")
            self.app._append_log(f"[MUSIC] Caricato {kind}: {target_path.name}\n")

    def stop_music_playback(self) -> None:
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
                self.app.after(200, lambda: self._watch_audio_proc(proc))
            return
        if self.audio_proc is proc:
            self.audio_proc = None
            if self.btn_play_music is not None:
                try:
                    self.btn_play_music.configure(text="Ascolta")
                except Exception:
                    pass

    def toggle_music_playback(self) -> None:
        if self.audio_proc is not None and self.audio_proc.poll() is None:
            self.stop_music_playback()
            self.app._append_log("[MUSIC] Riproduzione anteprima fermata.\n")
            return

        music_file = self.find_extra_music(self.root_dir())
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
            self.app._append_log(f"[MUSIC] Riproduzione anteprima: {music_file.name}\n")
            self.app.after(200, lambda p=proc: self._watch_audio_proc(p))
        elif os.name == "nt":
            os.startfile(str(music_file))  # type: ignore[attr-defined]
            self.app._append_log(f"[MUSIC] Aperta traccia con player di sistema: {music_file.name}\n")
        else:
            messagebox.showwarning(
                "Player non disponibile",
                "Installa 'ffplay' (incluso con FFmpeg) per ascoltare la traccia direttamente dalla GUI.",
            )