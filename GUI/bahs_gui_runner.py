import logging
import os
import re
import subprocess
import sys
import threading
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox

from bahs_core import (
    DEFAULT_SUB_TEXT,
    NO_MUSIC_TYPES,
    cleanup_temp_paths,
    copy_file_buffered,
    ensure_project_dirs,
    has_valid_timestamps,
    sanitize_slug,
    setup_step_logger,
)

VIDEO_EXTS = {".mp4", ".mov", ".avi", ".mkv", ".m4v", ".webm"}
PROGRESS_RE = re.compile(r"^\[PROGRESS\]\s*(\d{1,3})%\s*$")
ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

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


class PipelineRunner:
    def __init__(self, app, scripts_dir: Path, sanitize_yolo_model_fn) -> None:
        self.app = app
        self.scripts_dir = scripts_dir
        self.sanitize_yolo_model_fn = sanitize_yolo_model_fn

        self.gui_log_file: Path | None = None
        self.current_proc: subprocess.Popen | None = None
        self.worker_thread: threading.Thread | None = None
        self.stop_requested = False

    def is_busy(self) -> bool:
        return bool(self.worker_thread and self.worker_thread.is_alive())

    def root_dir(self) -> Path:
        return Path(self.app.base_dir_var.get().strip() or ".").resolve()

    def _set_run_buttons_state(self, state: str) -> None:
        self.app.btn_run_all.configure(state=state)
        if hasattr(self.app, "btn_run_full_seq"):
            self.app.btn_run_full_seq.configure(state=state)

    def list_in_videos(self, base_dir: Path | None = None) -> list[Path]:
        in_dir = (base_dir or self.root_dir()) / "IN"
        if not in_dir.is_dir():
            return []
        result = []
        for p in in_dir.iterdir():
            if p.suffix.lower() in VIDEO_EXTS:
                try:
                    if p.is_file() and p.stat().st_size > 0:
                        result.append(p)
                except OSError:
                    continue
        result.sort()
        return result

    def has_1080p_clips(self, base_dir: Path, tipo_raw: str) -> bool:
        out_dir = base_dir / "OUT"
        if not out_dir.is_dir():
            return False
        prefix = f"{sanitize_slug(tipo_raw)}_1080P_clip_"
        for p in out_dir.iterdir():
            if p.suffix.lower() != ".mp4":
                continue
            try:
                if not p.is_file() or p.stat().st_size <= 0:
                    continue
            except OSError:
                continue
            stem_low = p.stem.lower()
            if p.name.startswith(prefix) or (stem_low.startswith("canestro_") and not stem_low.endswith("_reel")):
                return True
        return False

    def refresh_in_videos_status(self) -> None:
        count = len(self.list_in_videos(self.root_dir()))
        if hasattr(self.app, "in_card"):
            self.app.in_card.update_status(count)
            return
        if not hasattr(self.app, "in_status_lbl"):
            return
        if count > 0:
            voce = "video pronto e disponibile" if count == 1 else "video pronti e disponibili"
            icon_img = self.app._get_ui_icon("movie", color="#38bdf8", size=18)
        else:
            voce = "video pronti e disponibili"
            icon_img = self.app._get_ui_icon("warning", color="#f59e0b", size=18)
        self.app.in_status_lbl.configure(
            text=f" Cartella IN: {count} {voce}",
            image=icon_img if icon_img else "",
            compound=tk.LEFT if icon_img else "none",
        )

    def upload_videos_to_in(self, auto_start_pipeline: bool = False, auto_start_multi_stage: bool = False) -> None:
        if self.is_busy():
            messagebox.showwarning("Elaborazione in corso", "Attendi o interrompi l'esecuzione corrente prima di caricare video in IN/.")
            return

        root = self.root_dir()
        ensure_project_dirs(root, include_model_dir=True)
        in_dir = root / "IN"
        in_dir.mkdir(parents=True, exist_ok=True)

        chosen = filedialog.askopenfilenames(
            title="Seleziona video da caricare in IN/",
            filetypes=[("File Video", "*.mp4 *.mov *.avi *.mkv *.m4v *.webm"), ("Tutti i file", "*.*")],
        )
        files_to_copy = [Path(p) for p in chosen if Path(p).is_file()]
        if not files_to_copy:
            return

        self._set_run_buttons_state(tk.DISABLED)
        self.app._set_status_state("in_corso")
        self.worker_thread = threading.Thread(
            target=self._copy_videos_worker,
            args=(in_dir, files_to_copy, auto_start_pipeline, auto_start_multi_stage),
            daemon=True,
        )
        self.worker_thread.start()

    def _copy_videos_worker(
        self,
        in_dir: Path,
        files_to_copy: list[Path],
        auto_start_pipeline: bool = False,
        auto_start_multi_stage: bool = False,
    ) -> None:
        copied: list[str] = []
        has_error = False
        total_files = len(files_to_copy)
        try:
            for idx, src in enumerate(files_to_copy, start=1):
                self.app._set_status_from_worker("in_corso", progress_pct=int(round(((idx - 1) / max(1, total_files)) * 100.0)))
                dest = in_dir / src.name
                self.app._append_log(f"[IN] Copia in corso ({idx}/{total_files}): {src.name}...\n")
                copy_file_buffered(src, dest)
                copied.append(dest.name)
                self.app.after(0, self.refresh_in_videos_status)
                self.app._set_status_from_worker("in_corso", progress_pct=int(round((idx / max(1, total_files)) * 100.0)))
        except Exception as exc:
            has_error = True
            self.app._append_log(f"[IN][ERRORE] Copia video fallita: {exc}\n")
        finally:
            if copied:
                self.app._append_log(f"[IN] Caricati in IN/: {', '.join(copied)}\n")
            self.app._set_status_from_worker("errore" if has_error else "pronto", progress_pct=None)
            should_start_single = auto_start_pipeline and not has_error and bool(copied)
            should_start_multi = auto_start_multi_stage and not has_error and bool(copied)
            self.app.after(0, lambda: self._on_upload_finished(should_start_single, should_start_multi))

    def _on_upload_finished(self, auto_start_pipeline: bool = False, auto_start_multi_stage: bool = False) -> None:
        self._set_run_buttons_state(tk.NORMAL)
        self.refresh_in_videos_status()
        if auto_start_multi_stage:
            self.app.after(50, self.start_multi_stage_pipeline)
        elif auto_start_pipeline:
            self.app.after(50, self.start_full_pipeline)

    def clear_in_folder(self) -> None:
        if self.is_busy():
            messagebox.showwarning("Elaborazione in corso", "Attendi o interrompi l'esecuzione corrente prima di svuotare IN/.")
            return

        in_dir = self.root_dir() / "IN"
        in_dir.mkdir(parents=True, exist_ok=True)
        items = list(in_dir.iterdir())
        if not items:
            self.refresh_in_videos_status()
            self.app._append_log("[IN] La cartella IN/ è già vuota.\n")
            return

        if messagebox.askyesno(
            "Pulizia cartella IN/",
            f"Vuoi rimuovere tutti i file e sottocartelle ({len(items)}) presenti in:\n{in_dir}?",
        ):
            cleanup_temp_paths(items, self.app._append_log_line)
            self.refresh_in_videos_status()
            self.app._append_log(f"[IN] Cartella IN/ svuotata ({len(items)} elementi elaborati).\n")

    @staticmethod
    def _is_timestamp_txt_file(path: Path) -> bool:
        if not path.is_file() or path.suffix.lower() != ".txt":
            return False
        name_low = path.name.lower()
        return name_low == "timestamps.txt" or "timestamp" in name_low

    def _clean_work_folders(self, keep_timestamps: bool, dialog_title: str, dialog_body: str, log_prefix_msg: str) -> None:
        if self.is_busy():
            messagebox.showwarning("Elaborazione in corso", "Attendi o interrompi l'esecuzione corrente prima di pulire le cartelle.")
            return

        root = self.root_dir()
        ensure_project_dirs(root, include_model_dir=True)
        if not messagebox.askyesno(dialog_title, dialog_body.format(root=root)):
            return

        active_log_resolved = self.gui_log_file.resolve() if self.gui_log_file is not None else None
        skipped_active_log = False
        kept_ts: list[str] = []
        cleaned_count = 0

        for sub in ("TMP", "OUT", "FINAL", "LOG"):
            d = root / sub
            d.mkdir(parents=True, exist_ok=True)
            to_remove: list[Path] = []
            for item in d.iterdir():
                try:
                    if active_log_resolved is not None and item.resolve() == active_log_resolved:
                        skipped_active_log = True
                        continue
                except OSError:
                    pass
                if keep_timestamps and self._is_timestamp_txt_file(item):
                    kept_ts.append(f"{sub}/{item.name}")
                    continue
                to_remove.append(item)
            cleanup_temp_paths(to_remove, self.app._append_log_line)
            cleaned_count += len(to_remove)

        msg = f"{log_prefix_msg} ({cleaned_count} elementi rimossi"
        if keep_timestamps:
            msg += f", {len(kept_ts)} file timestamp preservati"
        msg += ")."
        if skipped_active_log and self.gui_log_file is not None:
            msg += f" Saltato log attivo: {self.gui_log_file.name}."
        self.app._append_log(msg + "\n")

    def clean_workspace_dirs(self) -> None:
        self._clean_work_folders(
            keep_timestamps=False,
            dialog_title="Pulizia cartelle",
            dialog_body=(
                "Vuoi svuotare le cartelle di lavoro (TMP/, OUT/, FINAL/, LOG/) in:\n{root}\n\n"
                "I file in IN/ e EXTRA/ verranno mantenuti."
            ),
            log_prefix_msg="[CLEAN] Pulizia completata",
        )

    def clean_workspace_dirs_keep_timestamps(self) -> None:
        self._clean_work_folders(
            keep_timestamps=True,
            dialog_title="Pulizia cartelle (but not timestamps)",
            dialog_body=(
                "Vuoi svuotare le cartelle di lavoro (TMP/, OUT/, FINAL/, LOG/) in:\n{root}\n\n"
                "Verranno mantenuti i file .txt relativi ai timestamp, oltre a IN/ e EXTRA/."
            ),
            log_prefix_msg="[CLEAN] Pulizia completata mantenendo i timestamp",
        )

    def clear_log(self) -> None:
        self.app.log_text.configure(state=tk.NORMAL)
        self.app.log_text.delete("1.0", tk.END)
        self.app.log_text.configure(state=tk.DISABLED)
        if not self.is_busy():
            self.app._set_status_state("pronto")

        log_dir = self.root_dir() / "LOG"
        log_dir.mkdir(parents=True, exist_ok=True)

        for h in list(logging.getLogger("BAHS_GUI").handlers):
            try:
                h.close()
                logging.getLogger("BAHS_GUI").removeHandler(h)
            except Exception:
                pass

        log_items = list(log_dir.iterdir())
        cleanup_temp_paths(log_items, self.app._append_log_line)
        self.gui_log_file = None
        self.app._append_log(f"[GUI] Log pulito ({len(log_items)} file/elementi elaborati in LOG/).\n")

        try:
            logger, log_file = setup_step_logger(log_dir, "BAHS_GUI")
            self.gui_log_file = log_file
            logger.info("[BAHS_GUI] Log pulito dall'utente.")
        except Exception as exc:
            self.app._append_log(f"[GUI][WARN] Impossibile ricreare il file di log: {exc}\n")

    def build_script_cmd(
        self,
        script_name: str,
        base_dir: Path,
        tipo_override: str | None = None,
        formato_override: str | None = None,
    ) -> list[str]:
        script_path = self.scripts_dir / script_name
        tipo_raw = (tipo_override or self.app._effective_tipo()).strip()
        fmt_slug = (
            "1080P"
            if tipo_raw.upper() != "HIGHLIGHTS"
            else ((formato_override or self.app._effective_formato()).strip().upper())
        )
        sottotitolo = self.app.sottotitolo_var.get().strip() or DEFAULT_SUB_TEXT
        sommario = self.app.sommario_var.get().strip()

        cmd = [sys.executable, str(script_path), "--base-dir", str(base_dir)]

        if script_name == "02_BAHS_merge-originals-ALL.py":
            cmd.extend(["--tipo", tipo_raw, "--formato", fmt_slug, "--auto"])
        elif script_name == "03_BAHS_identify-timestamps-ALL.py":
            cmd.extend(["--tipo", tipo_raw, "--formato", fmt_slug, "--speed", self.app.ts_speed_var.get().strip() or "1.0"])
        elif script_name == "04_BAHS_split-original-ALL.py":
            cmd.extend([
                "--tipo", tipo_raw,
                "--formato", fmt_slug,
                "--before", self.app.before_var.get().strip() or "3.0",
                "--after", self.app.after_var.get().strip() or "3.0",
                "--auto",
            ])
        elif script_name == "05_BAHS_convert-clips-REEL.py":
            selected_model = self.sanitize_yolo_model_fn(self.app.model_var.get())
            self.app.model_var.set(selected_model)
            cmd.extend([
                "--tipo", tipo_raw,
                "--model", selected_model,
                "--device", self.app.device_var.get().strip() or "auto",
                "--conf", self.app.conf_var.get().strip() or "0.40",
                "--alpha", self.app.alpha_var.get().strip() or "0.10",
                "--gap-frames", self.app.gap_var.get().strip() or "60",
                "--auto",
            ])
            imgsz_val = self.app.imgsz_var.get().strip().lower()
            if imgsz_val and imgsz_val != "auto":
                cmd.extend(["--imgsz", imgsz_val])
            if self.app.verbose_logs_var.get():
                cmd.append("--verbose")
        elif script_name == "06_BAHS_merge-clips-ALL.py":
            cmd.extend(["--tipo", tipo_raw, "--formato", fmt_slug, "--transition", self.app.transition_var.get().strip() or "fade", "--auto"])
            if self.app.flash_var.get():
                cmd.append("--flash")
            if self.app.no_fade_var.get():
                cmd.append("--no-fade")
        elif script_name == "07_BAHS_add-music-overlay-ALL.py":
            cmd.extend(["--tipo", tipo_raw, "--formato", fmt_slug, "--auto"])
        elif script_name == "11_BAHS_add-text-logo-overlay-ALL.py":
            cmd.extend([
                "--tipo", tipo_raw,
                "--sottotitolo", sottotitolo,
                "--sommario", sommario,
                "--formato", fmt_slug,
                "--duration", self.app.duration_var.get().strip() or "15.0",
                "--line-color", self.app.assets.effective_line_color_hex(),
                "--title-effect", self.app._effective_text_effect(self.app.title_effect_var.get(), "a_blocchi"),
                "--subtitle-effect", self.app._effective_text_effect(self.app.subtitle_effect_var.get(), "a_blocchi"),
                "--summary-effect", self.app._effective_text_effect(self.app.summary_effect_var.get(), "a_blocchi"),
                "--auto",
            ])
            title_fs, sub_fs, sum_fs = self.app._active_font_size_triple(fmt_slug)
            for flag, val in (("--title-fontsize", title_fs), ("--subtitle-fontsize", sub_fs), ("--summary-fontsize", sum_fs)):
                if val.isdigit() and int(val) > 0:
                    cmd.extend([flag, val])

        return cmd

    def compute_pipeline_steps(
        self,
        base_dir: Path,
        tipo_override: str | None = None,
        formato_override: str | None = None,
    ) -> list[str]:
        tipo_raw = (tipo_override or self.app._effective_tipo()).strip()
        fmt_slug = (
            "1080P"
            if tipo_raw.upper() != "HIGHLIGHTS"
            else ((formato_override or self.app._effective_formato()).strip().upper())
        )
        tipo_slug = sanitize_slug(tipo_raw)
        skip_music = tipo_raw.upper() in NO_MUSIC_TYPES

        if tipo_raw.upper() != "HIGHLIGHTS":
            steps = ["02_BAHS_merge-originals-ALL.py"]
            if not skip_music:
                steps.append("07_BAHS_add-music-overlay-ALL.py")
            steps.append("11_BAHS_add-text-logo-overlay-ALL.py")
            return steps

        out_dir = base_dir / "OUT"
        has_ts = has_valid_timestamps(out_dir / f"{tipo_slug}_{fmt_slug}_timestamps.txt") or has_valid_timestamps(out_dir / "timestamps.txt")

        steps = ["02_BAHS_merge-originals-ALL.py"]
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

    def _ensure_in_videos_before_run(
        self,
        base_dir: Path,
        scripts: list[str],
        multi_stage: bool = False,
    ) -> bool:
        self.refresh_in_videos_status()
        if self.list_in_videos(base_dir):
            return True

        if (
            len(scripts) == 1
            and scripts[0] == "05_BAHS_convert-clips-REEL.py"
            and self.app._effective_formato() == "REEL"
            and self.has_1080p_clips(base_dir, self.app._effective_tipo())
        ):
            self.app._append_log("[IN] Cartella IN/ vuota, ma trovate clip 1080P pronte in OUT/: avvio diretto step 05 REEL.\n")
            return True

        if not messagebox.askyesno(
            "Nessun video in IN/",
            "La cartella IN/ non contiene alcun video sorgente.\n\nVuoi selezionare e caricare ora uno o più video in IN/ prima di avviare l'elaborazione?",
        ):
            self.app._append_log("[GUI] Esecuzione annullata: nessun video presente in IN/.\n")
            return False

        self.upload_videos_to_in(
            auto_start_pipeline=not multi_stage,
            auto_start_multi_stage=multi_stage,
        )
        return False

    def start_single_step(self, script_name: str) -> None:
        base_dir = self.root_dir()
        if self._ensure_in_videos_before_run(base_dir, [script_name]):
            self.launch_steps([script_name], mode_label=f"STEP SINGOLO: {script_name}")

    def start_full_pipeline(self) -> None:
        base_dir = self.root_dir()
        ensure_project_dirs(base_dir, include_model_dir=True)
        steps = self.compute_pipeline_steps(base_dir)
        if self._ensure_in_videos_before_run(base_dir, steps):
            self.launch_steps(steps, mode_label="PIPELINE SINGOLA")

    def start_multi_stage_pipeline(self) -> None:
        if self.is_busy():
            messagebox.showwarning("Elaborazione in corso", "Attendi il completamento o premi 'Interrompi Pipeline'.")
            return

        base_dir = self.root_dir()
        ensure_project_dirs(base_dir, include_model_dir=True)
        if not self._ensure_in_videos_before_run(base_dir, ["MULTI_STAGE"], multi_stage=True):
            return

        stages = [
            ("Highlights 1080p", "HIGHLIGHTS", "1080P"),
            ("Highlights Reel", "HIGHLIGHTS", "REEL"),
            ("Gameday", "GAMEDAY", "1080P"),
        ]

        self.app._save_settings()
        self.stop_requested = False
        self._set_run_buttons_state(tk.DISABLED)
        self.app.btn_stop.configure(state=tk.NORMAL)
        self.app._set_status_state("in_corso", current_step=1, total_steps=len(stages), progress_pct=0)

        self.app._append_log(
            f"\n{'=' * 100}\n"
            f"[GUI] Avvio PIPELINE COMPLETA (Highlights 1080p -> Highlights Reel -> Gameday)\n"
            f"{'=' * 100}\n"
        )
        self.worker_thread = threading.Thread(
            target=self._run_multi_stage_worker,
            args=(stages, base_dir),
            daemon=True,
        )
        self.worker_thread.start()

    def launch_steps(self, scripts: list[str], mode_label: str) -> None:
        if self.is_busy():
            messagebox.showwarning("Elaborazione in corso", "Attendi il completamento o premi 'Interrompi Pipeline'.")
            return

        self.app._save_settings()
        base_dir = self.root_dir()
        ensure_project_dirs(base_dir, include_model_dir=True)

        self.stop_requested = False
        self._set_run_buttons_state(tk.DISABLED)
        self.app.btn_stop.configure(state=tk.NORMAL)
        self.app._set_status_state("in_corso", current_step=1, total_steps=len(scripts), progress_pct=0)

        self.app._append_log(
            f"\n{'=' * 100}\n"
            f"[GUI] Avvio {mode_label} | Tipo={self.app._effective_tipo()} | Formato={self.app._effective_formato()}\n"
            f"{'=' * 100}\n"
        )
        self.worker_thread = threading.Thread(target=self._run_worker, args=(scripts, base_dir), daemon=True)
        self.worker_thread.start()

    def terminate_process_tree(self, proc: subprocess.Popen | None) -> None:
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

    def kill_project_ffmpeg_processes(self, base_dir: Path) -> int:
        killed = 0
        norm_root = str(base_dir.resolve()).lower().replace("\\", "/")
        if os.name == "nt":
            try:
                ps_cmd = (
                    "$procs = Get-CimInstance Win32_Process -Filter \"Name='ffmpeg.exe' OR Name='ffprobe.exe'\"; "
                    "$count = 0; "
                    "foreach ($p in $procs) { "
                    "  $cmd = ($p.CommandLine -replace '\\\\','/').ToLower(); "
                    f"  if ($cmd -like '*{norm_root}*') {{ Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue; $count++; }} "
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
                res = subprocess.run(["pkill", "-9", "-f", f"ffmpeg.*{base_dir.resolve()}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                if res.returncode == 0:
                    killed = 1
            except Exception:
                pass
        return killed

    def cleanup_video_temp_files(self, base_dir: Path) -> int:
        to_remove: list[Path] = []
        seen: set[Path] = set()
        for folder in (base_dir / "TMP", base_dir / "OUT", base_dir / "FINAL"):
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
        cleanup_temp_paths(to_remove, self.app._append_log_line)
        return len(to_remove)

    def stop_process(self) -> None:
        self.stop_requested = True
        base_dir = self.root_dir()
        self.app._append_log("\n[GUI] Interruzione richiesta: chiusura processi FFmpeg/Python e pulizia file temporanei...\n")

        self.terminate_process_tree(self.current_proc)
        killed_ff = self.kill_project_ffmpeg_processes(base_dir)
        removed_tmp = self.cleanup_video_temp_files(base_dir)

        self.app._append_log(f"[GUI] Stop completato (processi FFmpeg terminati: {killed_ff}, file temporanei rimossi: {removed_tmp}).\n")
        self.app._set_status_state("errore")

    def _apply_stage_ui_state(self, tipo_val: str, fmt_val: str) -> None:
        self.app.tipo_var.set(tipo_val)
        self.app._on_tipo_changed()
        if tipo_val == "HIGHLIGHTS":
            self.app.formato_var.set(fmt_val)

    def _restore_stage_ui_state(self, prev_tipo: str, prev_fmt: str) -> None:
        self.app.tipo_var.set(prev_tipo)
        self.app._on_tipo_changed()
        if prev_tipo == "HIGHLIGHTS":
            self.app.formato_var.set(prev_fmt)

    def _execute_script_list(
        self,
        scripts: list[str],
        base_dir: Path,
        tipo_override: str | None = None,
        formato_override: str | None = None,
        stage_idx: int | None = None,
        total_stages: int | None = None,
    ) -> bool:
        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        total_steps = len(scripts)
        creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0

        for idx, script_name in enumerate(scripts, start=1):
            if self.stop_requested:
                return False

            step_counter = stage_idx if stage_idx is not None else idx
            step_total = total_stages if total_stages is not None else total_steps
            self.app._set_status_from_worker("in_corso", step_counter, step_total, 0)

            cmd = self.build_script_cmd(
                script_name,
                base_dir,
                tipo_override=tipo_override,
                formato_override=formato_override,
            )
            self.app._append_log(f"\n>>> [{idx}/{total_steps}] Avvio {script_name}...\n")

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
                        self.terminate_process_tree(proc)
                        break
                    clean_line = ANSI_RE.sub("", raw_line).rstrip("\r\n")
                    m_prog = PROGRESS_RE.match(clean_line.strip())
                    if m_prog:
                        self.app._set_status_from_worker("in_corso", step_counter, step_total, int(m_prog.group(1)))
                        continue
                    if clean_line.strip():
                        self.app._append_log(clean_line + "\n")

            rc = proc.wait()
            self.current_proc = None

            if self.stop_requested:
                self.kill_project_ffmpeg_processes(base_dir)
                self.cleanup_video_temp_files(base_dir)
                self.app._append_log("[GUI] Elaborazione interrotta e file temporanei ripuliti.\n")
                return False

            if rc != 0:
                self.cleanup_video_temp_files(base_dir)
                self.app._append_log(f"\n[GUI][ERRORE] {script_name} terminato con codice {rc}.\n")
                return False

            self.app._set_status_from_worker("in_corso", step_counter, step_total, 100)
            self.app._append_log(f"<<< [{idx}/{total_steps}] {script_name} completato con successo.\n")

        return True

    def _run_multi_stage_worker(self, stages: list[tuple[str, str, str]], base_dir: Path) -> None:
        prev_tipo = self.app.tipo_var.get()
        prev_fmt = self.app.formato_var.get()
        final_state = "terminato"

        try:
            for stage_idx, (stage_label, tipo_val, fmt_val) in enumerate(stages, start=1):
                if self.stop_requested:
                    final_state = "errore"
                    break

                self.app.after(0, lambda t=tipo_val, f=fmt_val: self._apply_stage_ui_state(t, f))
                steps = self.compute_pipeline_steps(base_dir, tipo_override=tipo_val, formato_override=fmt_val)

                self.app._append_log(
                    f"\n{'-' * 72}\n"
                    f"[GUI][STAGE {stage_idx}/{len(stages)}] {stage_label} (Tipo={tipo_val}, Formato={fmt_val}) -> {len(steps)} step\n"
                    f"{'-' * 72}\n"
                )

                stage_ok = self._execute_script_list(
                    scripts=steps,
                    base_dir=base_dir,
                    tipo_override=tipo_val,
                    formato_override=fmt_val,
                    stage_idx=stage_idx,
                    total_stages=len(stages),
                )
                if not stage_ok:
                    final_state = "errore"
                    break
            else:
                self.app._append_log(
                    f"\n{'=' * 100}\n"
                    f"[GUI] PIPELINE COMPLETA terminata (Highlights 1080p, Highlights Reel, Gameday)! Controlla FINAL/.\n"
                    f"{'=' * 100}\n"
                )
                final_state = "terminato"
        except Exception as exc:
            self.app._append_log(f"\n[GUI][ECCEZIONE] {exc}\n")
            final_state = "errore"
        finally:
            self.app.after(0, lambda t=prev_tipo, f=prev_fmt: self._restore_stage_ui_state(t, f))
            self.current_proc = None
            self.app._set_status_from_worker(final_state, None, len(stages), None)
            self.app.after(0, self.app._on_worker_finished)

    def _run_worker(self, scripts: list[str], base_dir: Path) -> None:
        final_state = "terminato"
        try:
            ok = self._execute_script_list(scripts=scripts, base_dir=base_dir)
            if ok:
                self.app._append_log(f"\n{'=' * 100}\n[GUI] Elaborazione terminata! Controlla la cartella FINAL/.\n{'=' * 100}\n")
                final_state = "terminato"
            else:
                final_state = "errore"
        except Exception as exc:
            self.app._append_log(f"\n[GUI][ECCEZIONE] {exc}\n")
            final_state = "errore"
        finally:
            self.current_proc = None
            self.app._set_status_from_worker(final_state, None, len(scripts), None)
            self.app.after(0, self.app._on_worker_finished)