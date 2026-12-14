import os
import re
import sys
import logging
import argparse
import threading
import subprocess
from pathlib import Path
from tqdm import tqdm

from bahs_core import (
    AUDIO_EXTS,
    BOLD,
    NO_MUSIC_TYPES,
    RED,
    RESET,
    VIDEO_EXTS,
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

SCRIPT_NAME = "07_BAHS_add-music-overlay-ALL"
MUSIC_VOLUME = 0.6
ORIGINAL_AUDIO_VOLUME = 0.4
MUSIC_FADE_OUT_SEC = 1.0


def _emit_progress(pct: int) -> None:
    clamped = max(0, min(100, int(pct)))
    print(f"[PROGRESS] {clamped}%", flush=True)


def is_non_highlights_mode(tipo_raw: str) -> bool:
    return tipo_raw.strip().upper() != "HIGHLIGHTS"


def probe_media_info(video_path: Path) -> tuple[int, bool]:
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration:stream=codec_type",
        "-of",
        "default=noprint_wrappers=1",
        str(video_path),
    ]
    res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if res.returncode != 0:
        return 0, False
    duration_ms = 0
    has_audio = False
    for line in res.stdout.splitlines():
        line = line.strip()
        if line.startswith("duration="):
            try:
                duration_ms = max(0, int(round(float(line.split("=", 1)[1]) * 1000.0)))
            except ValueError:
                duration_ms = 0
        elif line == "codec_type=audio":
            has_audio = True
    return duration_ms, has_audio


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


def build_music_filter_complex(total_ms: int, has_orig_audio: bool, apply_fade_out: bool = True) -> tuple[str, str | None]:
    mus_chain = f"[1:a]volume={MUSIC_VOLUME}"
    fade_desc: str | None = None

    if apply_fade_out and total_ms > 100:
        total_sec = total_ms / 1000.0
        fade_dur = min(MUSIC_FADE_OUT_SEC, total_sec * 0.45)
        if fade_dur > 0.05:
            start_sec = max(0.0, total_sec - fade_dur)
            mus_chain += f",afade=t=out:st={start_sec:.3f}:d={fade_dur:.3f}"
            fade_desc = f"st={start_sec:.2f}s,d={fade_dur:.2f}s"

    mus_chain += "[mus]"

    if has_orig_audio:
        fc = (
            f"[0:a]volume={ORIGINAL_AUDIO_VOLUME}[orig];"
            f"{mus_chain};"
            f"[orig][mus]amix=inputs=2:duration=first:normalize=0:dropout_transition=2[aout]"
        )
    else:
        fc = f"{mus_chain.replace('[mus]', '[aout]')}"

    return fc, fade_desc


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
        sc = input("Scelta [INVIO = 2 Salta]: ").strip()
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


def _list_valid_videos(folder: Path) -> list[Path]:
    if not folder.is_dir():
        return []
    items: list[tuple[float, Path]] = []
    for p in folder.iterdir():
        if ".part" in p.name.lower() or p.suffix.lower() not in VIDEO_EXTS:
            continue
        try:
            st = p.stat()
        except OSError:
            continue
        if p.is_file() and st.st_size > 0:
            items.append((st.st_mtime, p))
    items.sort(key=lambda pair: pair[0], reverse=True)
    return [pair[1] for pair in items]


def _prompt_video_choice(candidates: list[Path], title: str) -> Path:
    print(f"\n--- {title} ---")
    for idx, p in enumerate(candidates, start=1):
        print(f"  {idx}. {p.parent.name}/{p.name}")
    while True:
        sc = input(f"Scegli video (1-{len(candidates)}) [INVIO = 1]: ").strip()
        if sc == "":
            return candidates[0]
        if sc.isdigit() and 1 <= int(sc) <= len(candidates):
            return candidates[int(sc) - 1]
        print(f"{RED}[!] Scelta non valida.{RESET}")


def select_input_video(
    out_dir: Path,
    final_dir: Path,
    tmp_dir: Path,
    tipo_raw: str,
    tipo_slug: str,
    fmt_slug: str,
    auto: bool,
    explicit_input: str = "",
) -> Path | None:
    if explicit_input.strip():
        custom_path = Path(explicit_input.strip()).expanduser().resolve()
        try:
            if custom_path.is_file() and custom_path.stat().st_size > 0:
                return custom_path
        except OSError:
            return None
        return None

    if is_non_highlights_mode(tipo_raw):
        candidates_non_hl = [
            out_dir / f"{tipo_slug}_{fmt_slug}_merged_orig.mp4",
            out_dir / f"{tipo_slug}_1080P_merged_orig.mp4",
        ]
        for cand in candidates_non_hl:
            try:
                if cand.is_file() and cand.stat().st_size > 0:
                    return cand
            except OSError:
                continue
    else:
        existing = find_stage_candidates(
            [tmp_dir, final_dir],
            tipo_slug,
            fmt_slug,
            music=False,
            text=False,
            logo=False,
        )
        if existing:
            if len(existing) == 1 or auto:
                return existing[0]
            return _prompt_video_choice(existing, "SELEZIONE VIDEO SORGENTE (STEP 06)")

    out_videos = _list_valid_videos(out_dir)
    if not out_videos:
        return None
    if len(out_videos) == 1 or auto:
        return out_videos[0]
    return _prompt_video_choice(out_videos, "SELEZIONE VIDEO SORGENTE DA OUT/")


def _build_output_stage_name(in_video: Path, tipo_slug: str, fmt_slug: str) -> tuple[str, bool, str]:
    if re.search(r"_with_[a-z0-9_-]+$", in_video.stem, re.IGNORECASE):
        fade_flag, effect_slug = extract_stage_effect(in_video, default_fade=True)
        stage_name = build_stage_name(tipo_slug, fmt_slug, fade=fade_flag, music=True, effect_slug=effect_slug)
        return stage_name, fade_flag, effect_slug

    stem_clean = re.sub(
        rf"^(?:{re.escape(tipo_slug)}_)?(?:1080P_|REEL_)?",
        "",
        in_video.stem,
        flags=re.IGNORECASE,
    )
    effect_slug = sanitize_slug(stem_clean, fallback="standalone").lower()
    stage_name = build_stage_name(tipo_slug, fmt_slug, fade=True, music=True, effect_slug=effect_slug)
    return stage_name, True, effect_slug


def attendi_brani_in_cartella_music(music_dir: Path, logger: logging.Logger) -> list[Path]:
    avvisato_log = False
    while True:
        music_files: list[Path] = []
        for f in music_dir.iterdir():
            if f.suffix.lower() not in AUDIO_EXTS:
                continue
            try:
                if f.is_file() and f.stat().st_size > 0:
                    music_files.append(f)
            except OSError:
                continue
        music_files.sort()
        if music_files:
            return music_files

        if not avvisato_log:
            logger.warning(f"[{SCRIPT_NAME}] Nessun file audio valido trovato in 'MUSIC/' ({', '.join(AUDIO_EXTS)}).")
            avvisato_log = True

        print(
            f"\n{RED}{BOLD}[X] [{SCRIPT_NAME}] Nessun brano trovato nella cartella 'MUSIC/' ({', '.join(AUDIO_EXTS)}).{RESET}",
            file=sys.stderr,
        )
        print(f"{YELLOW}[!] Inserisci almeno un file audio nella cartella 'MUSIC/' prima di proseguire.{RESET}")
        sc = input("\nPremi [INVIO] per ricontrollare 'MUSIC/' (oppure '0' per uscire): ").strip().lower()
        if sc in ("0", "q", "quit", "exit"):
            print(f"{YELLOW}[!] [{SCRIPT_NAME}] Elaborazione interrotta dall'utente.{RESET}")
            logger.info(f"[{SCRIPT_NAME}] Uscita richiesta dall'utente per mancanza brani in MUSIC/.")
            sys.exit(1)


def _run_music_mix_ffmpeg(
    cmd: list[str],
    tmp_out_file: Path,
    total_ms: int,
    logger: logging.Logger,
    log_file: Path,
) -> None:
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

    proc = None
    t_err = None
    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        t_err = threading.Thread(target=_drain, args=(proc.stderr,), daemon=True)
        if proc.stderr:
            t_err.start()

        last_ms = 0
        last_pct = -1
        inv_total_ms = (100.0 / total_ms) if total_ms > 0 else 0.0
        _emit_progress(0)
        with tqdm(
            total=max(1, total_ms),
            desc="07 | Mix Musica",
            unit="ms",
            unit_scale=True,
            colour="green",
            ncols=78,
        ) as bar:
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
            print(
                f"\n{RED}[X] [{SCRIPT_NAME}] Errore durante il mix audio con FFmpeg (log: {log_file.name}).{RESET}",
                file=sys.stderr,
            )
            logger.error(f"[{SCRIPT_NAME}] Errore FFmpeg (rc={rc}): {err_msg}")
            sys.exit(1)

        if last_pct != 100:
            _emit_progress(100)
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


def main() -> None:
    enable_ansi_console()

    parser = argparse.ArgumentParser(description=f"{SCRIPT_NAME} - Mix musica di sottofondo sul video")
    parser.add_argument("--base-dir", default=".")
    parser.add_argument("--tipo", default="HIGHLIGHTS")
    parser.add_argument("--sottotitolo", default="CAMPIONATO - TEAM vs TEAM")
    parser.add_argument("--formato", default="1080P")
    parser.add_argument("--input", default="", help="Percorso opzionale a un file video sorgente specifico")
    parser.add_argument("--auto", action="store_true")
    args = parser.parse_args()

    base_dir = Path(args.base_dir).resolve()
    dirs = ensure_project_dirs(base_dir)
    logger, log_file = setup_step_logger(dirs["log"], SCRIPT_NAME)
    res = compute_system_resources()

    explicit_input = args.input.strip()
    tipo_slug = sanitize_slug(args.tipo)
    fmt_slug = normalize_format(args.formato)

    logger.info(
        f"[{SCRIPT_NAME}] Avvio | base_dir='{base_dir}' | tipo='{args.tipo}' | formato='{fmt_slug}' | "
        f"input='{explicit_input}' | auto={args.auto} | vol_music={MUSIC_VOLUME} | "
        f"vol_orig={ORIGINAL_AUDIO_VOLUME} | risorse={res}"
    )

    if not explicit_input and args.tipo.strip().upper() in NO_MUSIC_TYPES:
        _emit_progress(100)
        logger.info(f"[{SCRIPT_NAME}] Tipo '{args.tipo}' in NO_MUSIC_TYPES: step musica saltato.")
        return

    ffmpeg_ok, _ = check_ffmpeg_tools(require_ffprobe=True)
    if not ffmpeg_ok:
        print(f"{RED}[X] [{SCRIPT_NAME}] FFmpeg o FFprobe non trovati nel PATH.{RESET}", file=sys.stderr)
        logger.error(f"[{SCRIPT_NAME}] FFmpeg o FFprobe non trovati nel PATH.")
        sys.exit(1)

    in_video = select_input_video(
        dirs["out"],
        dirs["final"],
        dirs["tmp"],
        args.tipo,
        tipo_slug,
        fmt_slug,
        args.auto,
        explicit_input=explicit_input,
    )
    if not in_video or not in_video.is_file():
        if explicit_input:
            msg = f"File video specificato in --input non trovato o vuoto: '{explicit_input}'."
        else:
            msg = "Nessun video sorgente trovato in 'TMP/', 'FINAL/' o 'OUT/'."
        print(f"{RED}[X] [{SCRIPT_NAME}] {msg}{RESET}", file=sys.stderr)
        logger.error(f"[{SCRIPT_NAME}] {msg}")
        sys.exit(1)

    stage_name, fade_flag, effect_slug = _build_output_stage_name(in_video, tipo_slug, fmt_slug)
    out_file = dirs["final"] / stage_name
    tmp_out_file = dirs["tmp"] / f"{Path(stage_name).stem}_{os.getpid()}.part.mp4"

    logger.info(f"[{SCRIPT_NAME}] Video input='{in_video}' | fade={fade_flag} | effect='{effect_slug}' | out_file='{out_file}'")

    azione = gestione_file_esistente(out_file, args.auto, logger)
    if azione == "abort":
        print(f"{YELLOW}[!] [{SCRIPT_NAME}] Elaborazione interrotta dall'utente.{RESET}")
        return
    if azione == "skip":
        _emit_progress(100)
        logger.info(f"[{SCRIPT_NAME}] Completato (SKIP): mantenuto '{out_file}'.")
        return

    music_files = attendi_brani_in_cartella_music(dirs["music"], logger)
    selected_music = music_files[0]
    total_ms, has_orig_audio = probe_media_info(in_video)
    filter_complex, fade_desc = build_music_filter_complex(total_ms, has_orig_audio, apply_fade_out=True)
    logger.info(
        f"[{SCRIPT_NAME}] Traccia audio selezionata='{selected_music}' | "
        f"durata_video_ms={total_ms} | orig_has_audio={has_orig_audio} | music_fade_out={fade_desc or 'off'}"
    )

    cmd = [
        "ffmpeg",
        "-nostdin",
        "-loglevel",
        "error",
        "-i",
        str(in_video),
        "-stream_loop",
        "-1",
        "-i",
        str(selected_music),
        "-filter_complex",
        filter_complex,
        "-map",
        "0:v:0",
        "-map",
        "[aout]",
        "-c:v",
        "copy",
        "-threads",
        str(res["threads"]),
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-movflags",
        "+faststart",
        "-shortest",
        "-progress",
        "pipe:1",
        "-nostats",
        "-y",
        str(tmp_out_file),
    ]
    logger.info(f"[{SCRIPT_NAME}] Esecuzione FFmpeg: {cmd}")

    try:
        _run_music_mix_ffmpeg(cmd, tmp_out_file, total_ms, logger, log_file)
        os.replace(tmp_out_file, out_file)
        size_mb = out_file.stat().st_size / (1024 * 1024)
        logger.info(
            f"[{SCRIPT_NAME}] Completato con successo: '{out_file}' ({size_mb:.2f} MB, musica='{selected_music.name}')"
        )
    finally:
        cleanup_temp_paths([tmp_out_file], logger)


if __name__ == "__main__":
    main()