import os
import sys
import shutil
import logging
import argparse
import subprocess
from pathlib import Path
from tqdm import tqdm

from bahs_core import (
    VIDEO_EXTS,
    RED,
    YELLOW,
    RESET,
    check_ffmpeg_tools,
    cleanup_temp_paths,
    compute_system_resources,
    copy_file_buffered,
    enable_ansi_console,
    ensure_project_dirs,
    normalize_format,
    sanitize_slug,
    setup_step_logger,
)

SCRIPT_NAME = "02_BAHS_merge-originals-ALL"


def _emit_progress(pct: int) -> None:
    clamped = max(0, min(100, int(pct)))
    print(f"[PROGRESS] {clamped}%", flush=True)


def _escape_concat_path(path: Path) -> str:
    """Esegue l'escape sicuro di un percorso POSIX per il demuxer `concat` di FFmpeg."""
    posix_path = path.resolve().as_posix()
    return posix_path.replace("'", "'\\''")


def _probe_duration_seconds(media_path: Path) -> float | None:
    """Recupera la durata totale del media tramite `ffprobe`, se disponibile."""
    if shutil.which("ffprobe") is None:
        return None
    try:
        proc = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(media_path),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            return None
        val = float((proc.stdout or "").strip())
        return val if val > 0 else None
    except Exception:
        return None


def _run_ffmpeg_with_progress(
    cmd: list[str],
    desc: str,
    total_duration_sec: float | None,
    logger: logging.Logger,
    log_file: Path,
    error_context: str,
) -> None:
    """Esegue un comando FFmpeg leggendo il progresso reale su stdout (`-progress pipe:1`)."""
    full_cmd = [
        cmd[0],
        "-nostats",
        "-progress",
        "pipe:1",
        *cmd[1:],
    ]
    logger.info(f"[{SCRIPT_NAME}] Esecuzione comando FFmpeg: {full_cmd}")

    proc = subprocess.Popen(
        full_cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )

    last_pct = 0
    _emit_progress(0)

    with tqdm(total=100, desc=desc, unit="%", colour="green", ncols=78) as bar:
        if proc.stdout is not None:
            for raw_line in proc.stdout:
                line = raw_line.strip()
                if not line or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                if key == "out_time_us" and total_duration_sec and total_duration_sec > 0:
                    try:
                        elapsed_sec = int(val) / 1_000_000.0
                        pct = max(0, min(99, int((elapsed_sec / total_duration_sec) * 100)))
                        if pct > last_pct:
                            bar.update(pct - last_pct)
                            last_pct = pct
                            _emit_progress(pct)
                    except ValueError:
                        pass
                elif key == "out_time_ms" and total_duration_sec and total_duration_sec > 0:
                    try:
                        # In alcuni build FFmpeg `out_time_ms` è in microsecondi
                        raw_num = float(val)
                        elapsed_sec = raw_num / 1_000_000.0 if raw_num > total_duration_sec * 1000 else raw_num / 1000.0
                        pct = max(0, min(99, int((elapsed_sec / total_duration_sec) * 100)))
                        if pct > last_pct:
                            bar.update(pct - last_pct)
                            last_pct = pct
                            _emit_progress(pct)
                    except ValueError:
                        pass
                elif key == "progress" and val == "end":
                    if 100 > last_pct:
                        bar.update(100 - last_pct)
                        last_pct = 100
                    _emit_progress(100)

        stderr_out = proc.stderr.read() if proc.stderr is not None else ""
        rc = proc.wait()

        if rc == 0 and last_pct < 100:
            bar.update(100 - last_pct)
            last_pct = 100
            _emit_progress(100)

    if rc != 0:
        err_msg = stderr_out.strip() or f"returncode={rc}"
        print(f"\n{RED}[X] [{SCRIPT_NAME}] Errore durante {error_context} con FFmpeg (log: {log_file.name}).{RESET}", file=sys.stderr)
        logger.error(f"[{SCRIPT_NAME}] Errore FFmpeg {error_context} (rc={rc}): {err_msg}")
        sys.exit(1)


def _same_filesystem(p1: Path, p2: Path) -> bool:
    try:
        return p1.resolve().stat().st_dev == p2.resolve().stat().st_dev
    except OSError:
        return False


def gestione_file_esistente(out_file: Path, auto: bool, logger: logging.Logger) -> str:
    if not out_file.is_file() or out_file.stat().st_size == 0:
        return "overwrite"

    size_mb = out_file.stat().st_size / (1024 * 1024)
    logger.warning(f"[{SCRIPT_NAME}] File di output già esistente: '{out_file}' ({size_mb:.1f} MB)")

    if auto:
        logger.info(f"[{SCRIPT_NAME}] Modalità AUTO: file già presente, step saltato.")
        return "skip"

    print(f"\n{YELLOW}[!] ATTENZIONE: File di output già esistente: '{out_file.name}' ({size_mb:.1f} MB){RESET}")
    print("   1. Sovrascrivi e rigenera")
    print("   2. Salta (mantieni file esistente e prosegui)")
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
        print(f"{RED}[!] Scelta non valida (1, 2 o 3).{RESET}")


def main() -> None:
    enable_ansi_console()

    parser = argparse.ArgumentParser(description=f"{SCRIPT_NAME} - Preparazione o unione video originali da IN a OUT")
    parser.add_argument("--base-dir", default=".")
    parser.add_argument("--tipo", default="HIGHLIGHTS")
    parser.add_argument("--sottotitolo", default="CAMPIONATO - TEAM vs TEAM")
    parser.add_argument("--formato", default="1080P")
    parser.add_argument("--auto", action="store_true")
    args = parser.parse_args()

    base_dir = Path(args.base_dir).resolve()
    dirs = ensure_project_dirs(base_dir)
    logger, log_file = setup_step_logger(dirs["log"], SCRIPT_NAME)
    res = compute_system_resources()

    tipo_slug = sanitize_slug(args.tipo)
    fmt_slug = normalize_format(args.formato)

    pid = os.getpid()
    out_file = dirs["out"] / f"{tipo_slug}_{fmt_slug}_merged_orig.mp4"
    legacy_named = dirs["out"] / f"merged_orig_{tipo_slug}_{fmt_slug}.mp4"
    tmp_out_file = dirs["tmp"] / f"{out_file.stem}_{pid}.part.mp4"
    list_file = dirs["tmp"] / f"concat_orig_{tipo_slug}_{fmt_slug}_{pid}.txt"

    logger.info(
        f"[{SCRIPT_NAME}] Avvio | base_dir='{base_dir}' | tipo='{args.tipo}' | formato='{fmt_slug}' | "
        f"auto={args.auto} | out_file='{out_file}' | risorse={res}"
    )

    videos = sorted([p for p in dirs["in"].iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXTS])
    if not videos:
        print(f"{RED}[X] [{SCRIPT_NAME}] Nessun video trovato in '{dirs['in']}'.{RESET}", file=sys.stderr)
        logger.error(f"[{SCRIPT_NAME}] Nessun video trovato in '{dirs['in']}'.")
        sys.exit(1)

    target_check = out_file if out_file.is_file() else (legacy_named if legacy_named.is_file() else out_file)
    azione = gestione_file_esistente(target_check, args.auto, logger)
    if azione == "abort":
        print(f"{YELLOW}[!] [{SCRIPT_NAME}] Elaborazione interrotta dall'utente.{RESET}")
        return
    if azione == "skip":
        if not out_file.is_file() and target_check.is_file():
            if _same_filesystem(target_check, out_file):
                os.replace(target_check, out_file)
                logger.info(f"[{SCRIPT_NAME}] Spostato file legacy '{target_check}' in '{out_file}'.")
            else:
                copy_file_buffered(target_check, out_file)
                logger.info(f"[{SCRIPT_NAME}] Copiato file legacy '{target_check}' in '{out_file}'.")
        _emit_progress(100)
        logger.info(f"[{SCRIPT_NAME}] Completato (SKIP): mantenuto '{out_file}'.")
        return

    logger.info(f"[{SCRIPT_NAME}] Trovati {len(videos)} video originali in IN: {[v.name for v in videos]}")
    _emit_progress(0)

    try:
        if len(videos) == 1:
            single_vid = videos[0]
            if single_vid.suffix.lower() == ".mp4":
                direct_to_out = _same_filesystem(single_vid, out_file)
                dest_path = out_file if direct_to_out else tmp_out_file
                logger.info(
                    f"[{SCRIPT_NAME}] Singolo video MP4 rilevato: copia buffered '{single_vid.name}' -> '{dest_path.name}' "
                    f"(direct_to_out={direct_to_out})."
                )
                with tqdm(total=100, desc="02 | Copia Originale", unit="%", colour="green", ncols=78) as bar:
                    _emit_progress(10)
                    bar.update(10)
                    copy_file_buffered(single_vid, dest_path)
                    bar.update(90)
                    _emit_progress(100)

                if not dest_path.is_file() or dest_path.stat().st_size == 0:
                    raise RuntimeError(f"File copiato non valido: '{dest_path}'")
                if not direct_to_out:
                    os.replace(tmp_out_file, out_file)
            else:
                ffmpeg_ok, _ = check_ffmpeg_tools(require_ffprobe=False)
                if not ffmpeg_ok:
                    print(f"{RED}[X] [{SCRIPT_NAME}] FFmpeg non trovato nel PATH.{RESET}", file=sys.stderr)
                    logger.error(f"[{SCRIPT_NAME}] FFmpeg non trovato nel PATH.")
                    sys.exit(1)

                duration_sec = _probe_duration_seconds(single_vid)
                cmd = [
                    "ffmpeg",
                    "-loglevel",
                    "error",
                    "-y",
                    "-i",
                    str(single_vid),
                    "-c",
                    "copy",
                    "-movflags",
                    "+faststart",
                    str(tmp_out_file),
                ]
                _run_ffmpeg_with_progress(
                    cmd=cmd,
                    desc="02 | Remux Originale",
                    total_duration_sec=duration_sec,
                    logger=logger,
                    log_file=log_file,
                    error_context="il remux",
                )
                if not tmp_out_file.is_file() or tmp_out_file.stat().st_size == 0:
                    raise RuntimeError(f"File temporaneo non valido: '{tmp_out_file}'")
                os.replace(tmp_out_file, out_file)
        else:
            ffmpeg_ok, _ = check_ffmpeg_tools(require_ffprobe=False)
            if not ffmpeg_ok:
                print(f"{RED}[X] [{SCRIPT_NAME}] FFmpeg non trovato nel PATH.{RESET}", file=sys.stderr)
                logger.error(f"[{SCRIPT_NAME}] FFmpeg non trovato nel PATH.")
                sys.exit(1)

            total_duration = 0.0
            durations = [_probe_duration_seconds(v) for v in videos]
            if all(d is not None and d > 0 for d in durations):
                total_duration = sum(d for d in durations if d is not None)

            with open(list_file, "w", encoding="utf-8") as f:
                for v in videos:
                    f.write(f"file '{_escape_concat_path(v)}'\n")
            logger.info(f"[{SCRIPT_NAME}] Generata lista concat in '{list_file}' ({len(videos)} file).")

            cmd = [
                "ffmpeg",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(list_file),
                "-c",
                "copy",
                "-movflags",
                "+faststart",
                str(tmp_out_file),
            ]
            _run_ffmpeg_with_progress(
                cmd=cmd,
                desc="02 | Unione Originali",
                total_duration_sec=total_duration if total_duration > 0 else None,
                logger=logger,
                log_file=log_file,
                error_context="l'unione",
            )
            if not tmp_out_file.is_file() or tmp_out_file.stat().st_size == 0:
                raise RuntimeError(f"File temporaneo non valido: '{tmp_out_file}'")
            os.replace(tmp_out_file, out_file)

        size_mb = out_file.stat().st_size / (1024 * 1024)
        logger.info(f"[{SCRIPT_NAME}] Completato con successo: '{out_file}' ({size_mb:.2f} MB)")

    except Exception as e:
        if not isinstance(e, SystemExit):
            print(f"\n{RED}[X] [{SCRIPT_NAME}] Errore durante la preparazione del video in OUT (log: {log_file.name}).{RESET}", file=sys.stderr)
            logger.exception(f"[{SCRIPT_NAME}] Errore imprevisto: {e}")
            sys.exit(1)
        raise

    finally:
        cleanup_temp_paths([list_file, tmp_out_file], logger)


if __name__ == "__main__":
    main()