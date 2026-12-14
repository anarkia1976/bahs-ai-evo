import os
import sys
import logging
import argparse
import threading
import subprocess
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
from tqdm import tqdm

from bahs_core import (
    RED,
    RESET,
    VIDEO_EXTS,
    YELLOW,
    check_ffmpeg_tools,
    cleanup_temp_paths,
    compute_system_resources,
    disable_windows_quick_edit,
    enable_ansi_console,
    ensure_project_dirs,
    normalize_format,
    parse_time_to_seconds,
    read_timestamps_file,
    resolve_merged_orig_path,
    resolve_timestamp_files,
    sanitize_slug,
    setup_step_logger,
)

SCRIPT_NAME = "04_BAHS_split-original-ALL"
SOURCE_CLIP_FORMAT = "1080P"
DEFAULT_BUFFER_BEFORE = 3.0
DEFAULT_BUFFER_AFTER = 3.0


def _emit_progress(pct: int) -> None:
    clamped = max(0, min(100, int(pct)))
    print(f"[PROGRESS] {clamped}%", flush=True)


def get_video_duration(video_path: Path) -> float | None:
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(video_path),
    ]
    try:
        res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True)
        val = float((res.stdout or "").strip())
        return val if val > 0 else None
    except Exception:
        return None


def load_timestamps(dir_out: Path, tipo_slug: str, fmt_slug: str) -> tuple[list[str] | None, Path | None]:
    specific_txt, generic_txt = resolve_timestamp_files(dir_out, tipo_slug, fmt_slug)
    txt_path = next((p for p in (specific_txt, generic_txt) if p.is_file()), None)
    if not txt_path:
        return None, None
    times = read_timestamps_file(txt_path, validate_seconds=True)
    return (times if times else None), txt_path


def load_timestamps_with_fallback(
    dir_out: Path,
    tipo_slug: str,
    fmt_slug: str,
) -> tuple[list[str] | None, Path | None]:
    for cand_fmt in dict.fromkeys([fmt_slug, SOURCE_CLIP_FORMAT, "REEL"]):
        times, txt_path = load_timestamps(dir_out, tipo_slug, cand_fmt)
        if times:
            return times, txt_path
    return None, None


def resolve_source_video_with_fallback(
    dir_out: Path,
    tipo_slug: str,
    fmt_slug: str,
    requested_name: str | None = None,
) -> Path | None:
    if requested_name:
        return resolve_merged_orig_path(dir_out, tipo_slug, fmt_slug, requested_name)
    for cand_fmt in dict.fromkeys([fmt_slug, SOURCE_CLIP_FORMAT, "REEL"]):
        found = resolve_merged_orig_path(dir_out, tipo_slug, cand_fmt, None)
        if found and found.is_file():
            return found
    return None


def trova_clip_esistenti(dir_out: Path, tipo_slug: str, fmt_slug: str = SOURCE_CLIP_FORMAT) -> list[Path]:
    return sorted(
        (p for p in dir_out.glob(f"{tipo_slug}_{fmt_slug}_clip_*.mp4") if p.is_file() and p.suffix.lower() in VIDEO_EXTS),
        key=lambda p: p.name,
    )


def _parse_positive_float(raw: str, fallback: float, allow_zero: bool) -> float:
    cleaned = raw.strip().replace(",", ".")
    if not cleaned:
        return fallback
    try:
        val = float(cleaned)
    except ValueError:
        return fallback
    if allow_zero:
        return val if val >= 0 else fallback
    return val if val > 0 else fallback


def chiedi_tempi_taglio(
    default_before: float = DEFAULT_BUFFER_BEFORE,
    default_after: float = DEFAULT_BUFFER_AFTER,
) -> tuple[float, float]:
    raw_before = input(f"⏱️  Secondi PRIMA del timestamp [INVIO = {default_before:g}]: ")
    raw_after = input(f"⏱️  Secondi DOPO il timestamp  [INVIO = {default_after:g}]: ")

    before_val = _parse_positive_float(raw_before, default_before, allow_zero=True)
    after_val = _parse_positive_float(raw_after, default_after, allow_zero=False)
    return before_val, after_val


def _handle_existing_clips(
    existing_clips: list[Path],
    clip_fmt_slug: str,
    auto: bool,
    logger: logging.Logger,
) -> str:
    """Ritorna 'proceed' oppure 'stop'."""
    if not existing_clips:
        return "proceed"

    logger.warning(f"[{SCRIPT_NAME}] Trovate {len(existing_clips)} clip {clip_fmt_slug} già esistenti in OUT.")
    if auto:
        logger.info(f"[{SCRIPT_NAME}] Modalità AUTO: clip {clip_fmt_slug} esistenti mantenute, step saltato.")
        _emit_progress(100)
        return "stop"

    print(
        f"\n{YELLOW}[!] ATTENZIONE: Trovate {len(existing_clips)} clip {clip_fmt_slug} già presenti in 'OUT/'.{RESET}",
        flush=True,
    )
    print("   1. Sovrascrivi e rigenera tutte le clip")
    print("   2. Salta (mantieni clip esistenti)")
    print("   3. Interrompi script")
    while True:
        sc = input("👉 Scelta [INVIO = 2 Salta]: ").strip()
        if sc in ("", "2"):
            logger.info(f"[{SCRIPT_NAME}] Scelta utente: mantieni {len(existing_clips)} clip esistenti.")
            _emit_progress(100)
            return "stop"
        if sc == "1":
            logger.info(
                f"[{SCRIPT_NAME}] Scelta utente: rigenerazione clip (rimozione {len(existing_clips)} clip precedenti)."
            )
            for old_clip in existing_clips:
                old_clip.unlink(missing_ok=True)
            return "proceed"
        if sc == "3":
            print(f"{YELLOW}[!] [{SCRIPT_NAME}] Elaborazione interrotta dall'utente.{RESET}", flush=True)
            logger.info(f"[{SCRIPT_NAME}] Interrotto dall'utente.")
            return "stop"
        print(f"{RED}[!] Scelta non valida.{RESET}", flush=True)


def _parse_and_filter_timestamps(
    basket_times: list[str],
    vid_dur: float | None,
    logger: logging.Logger,
) -> list[tuple[str, float]]:
    parsed_items: list[tuple[str, float]] = []
    for ts in basket_times:
        sec = parse_time_to_seconds(ts)
        if sec is not None:
            parsed_items.append((ts, sec))

    if vid_dur is not None:
        filtered_items = [(ts, sec) for ts, sec in parsed_items if sec <= vid_dur]
        if len(filtered_items) != len(parsed_items):
            logger.warning(
                f"[{SCRIPT_NAME}] Scartati {len(parsed_items) - len(filtered_items)} timestamp "
                f"oltre durata video ({vid_dur:.2f}s)."
            )
        return filtered_items
    return parsed_items


def extract_clip(
    input_video: Path,
    timestamp: str,
    center_sec: float,
    out_clip: Path,
    tmp_dir: Path,
    buffer_before: float,
    duration: float,
    res: dict,
    logger: logging.Logger,
) -> tuple[bool, str]:
    start_sec = max(0.0, center_sec - buffer_before)
    tmp_clip = tmp_dir / f"{out_clip.stem}_{os.getpid()}_{threading.get_ident()}.part.mp4"

    cmd = [
        "ffmpeg",
        "-nostdin",
        "-loglevel",
        "error",
        "-ss",
        f"{start_sec:.3f}",
        "-i",
        str(input_video),
        "-t",
        f"{duration:.3f}",
        "-c:v",
        "libx264",
        "-preset",
        res["preset"],
        "-crf",
        "18",
        "-pix_fmt",
        "yuv420p",
        "-threads",
        str(res["threads_per_worker"]),
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-avoid_negative_ts",
        "make_zero",
        "-movflags",
        "+faststart",
        "-y",
        str(tmp_clip),
    ]
    try:
        proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if proc.returncode == 0 and tmp_clip.is_file() and tmp_clip.stat().st_size > 0:
            os.replace(tmp_clip, out_clip)
            logger.info(
                f"[{SCRIPT_NAME}] Clip creata: '{out_clip.name}' "
                f"(ts={timestamp}, start={start_sec:.2f}s, dur={duration:.2f}s)"
            )
            return True, ""
        err_detail = proc.stderr.strip() or f"returncode={proc.returncode}"
        logger.error(
            f"[{SCRIPT_NAME}] Errore taglio clip '{out_clip.name}' (ts={timestamp}, rc={proc.returncode}): {err_detail}"
        )
        return False, f"{out_clip.name}: {err_detail}"
    finally:
        cleanup_temp_paths([tmp_clip], logger)


def esegui_taglio_parallelo(
    video_path: Path,
    timed_items: list[tuple[str, float]],
    dirs: dict[str, Path],
    tipo_slug: str,
    fmt_slug: str,
    buffer_before: float,
    clip_duration: float,
    res: dict,
    logger: logging.Logger,
) -> tuple[int, int, list[str]]:
    ok_cnt = err_cnt = 0
    errors_list: list[str] = []
    bar_lock = threading.Lock()
    total_clips = len(timed_items)
    workers = min(res["norm_workers"], max(1, total_clips))
    inv_total = 1.0 / max(1, total_clips)
    last_pct = -1

    sys.stdout.flush()
    sys.stderr.flush()
    _emit_progress(0)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {}
        for idx, (ts, center_sec) in enumerate(timed_items, start=1):
            ts_slug = ts.replace(":", "-")
            out_clip = dirs["out"] / f"{tipo_slug}_{fmt_slug}_clip_{idx:02d}_{ts_slug}.mp4"
            fut = pool.submit(
                extract_clip,
                video_path,
                ts,
                center_sec,
                out_clip,
                dirs["tmp"],
                buffer_before,
                clip_duration,
                res,
                logger,
            )
            futures[fut] = out_clip.name

        with tqdm(
            total=total_clips,
            desc="04 | Taglio Clip",
            unit="clip",
            colour="blue",
            ncols=78,
            file=sys.stdout,
        ) as bar:
            for fut in as_completed(futures):
                ok, err_msg = fut.result()
                with bar_lock:
                    if ok:
                        ok_cnt += 1
                    else:
                        err_cnt += 1
                        errors_list.append(err_msg)
                    bar.set_postfix({"ok": ok_cnt, "err": err_cnt})
                    bar.update(1)
                    pct = int(round(bar.n * inv_total * 100.0))
                    if pct != last_pct:
                        last_pct = pct
                        _emit_progress(pct)

    sys.stdout.flush()
    return ok_cnt, err_cnt, errors_list


def main() -> None:
    enable_ansi_console()
    disable_windows_quick_edit()

    parser = argparse.ArgumentParser(description=f"{SCRIPT_NAME} - Taglio clip originali 1080P dai timestamp")
    parser.add_argument("--base-dir", default=".")
    parser.add_argument("--tipo", default="HIGHLIGHTS")
    parser.add_argument("--sottotitolo", default="CAMPIONATO - TEAM vs TEAM")
    parser.add_argument("--formato", default=SOURCE_CLIP_FORMAT)
    parser.add_argument("--before", type=float, default=DEFAULT_BUFFER_BEFORE)
    parser.add_argument("--after", type=float, default=DEFAULT_BUFFER_AFTER)
    parser.add_argument("--auto", action="store_true")
    args = parser.parse_args()

    base_dir = Path(args.base_dir).resolve()
    dirs = ensure_project_dirs(base_dir)
    logger, log_file = setup_step_logger(dirs["log"], SCRIPT_NAME)
    res = compute_system_resources()

    tipo_slug = sanitize_slug(args.tipo)
    requested_fmt_slug = normalize_format(args.formato)
    clip_fmt_slug = SOURCE_CLIP_FORMAT

    logger.info(
        f"[{SCRIPT_NAME}] Avvio | base_dir='{base_dir}' | tipo='{args.tipo}' | "
        f"requested_formato='{requested_fmt_slug}' | clip_formato='{clip_fmt_slug}' | "
        f"before={args.before} | after={args.after} | auto={args.auto} | risorse={res}"
    )

    ffmpeg_ok, _ = check_ffmpeg_tools(require_ffprobe=True)
    if not ffmpeg_ok:
        print(f"\n{RED}[X] [{SCRIPT_NAME}] FFmpeg o FFprobe non trovati nel PATH.{RESET}", file=sys.stderr, flush=True)
        logger.error(f"[{SCRIPT_NAME}] FFmpeg o FFprobe non trovati nel PATH.")
        sys.exit(1)

    existing_clips = trova_clip_esistenti(dirs["out"], tipo_slug, clip_fmt_slug)
    if _handle_existing_clips(existing_clips, clip_fmt_slug, args.auto, logger) == "stop":
        return

    default_v = resolve_source_video_with_fallback(dirs["out"], tipo_slug, requested_fmt_slug)
    if args.auto:
        video_path = default_v
    else:
        default_name = default_v.name if default_v else f"{tipo_slug}_{requested_fmt_slug}_merged_orig.mp4"
        raw_v = input(f"📁 Nome video in 'OUT/' [INVIO = {default_name}]: ").strip()
        video_path = resolve_source_video_with_fallback(dirs["out"], tipo_slug, requested_fmt_slug, raw_v or None)

    if not video_path or not video_path.is_file():
        print(f"\n{RED}[X] [{SCRIPT_NAME}] Video sorgente non trovato in 'OUT/'.{RESET}", file=sys.stderr, flush=True)
        logger.error(f"[{SCRIPT_NAME}] Video sorgente non trovato in '{dirs['out']}'.")
        sys.exit(1)

    basket_times, ts_source_path = load_timestamps_with_fallback(dirs["out"], tipo_slug, requested_fmt_slug)
    if not basket_times:
        print(
            f"\n{RED}[X] [{SCRIPT_NAME}] Nessun timestamp valido trovato in 'OUT/' ({tipo_slug}_timestamps.txt o timestamps.txt).{RESET}",
            file=sys.stderr,
            flush=True,
        )
        logger.error(f"[{SCRIPT_NAME}] Timestamp mancanti o non validi in '{dirs['out']}'.")
        sys.exit(1)

    vid_dur = get_video_duration(video_path)
    parsed_items = _parse_and_filter_timestamps(basket_times, vid_dur, logger)
    logger.info(
        f"[{SCRIPT_NAME}] Video sorgente='{video_path}' (durata={vid_dur}) | "
        f"file_ts='{ts_source_path}' (voci={len(parsed_items)})"
    )

    if not parsed_items:
        print(
            f"\n{RED}[X] [{SCRIPT_NAME}] Nessun timestamp valido rispetto alla durata del video.{RESET}",
            file=sys.stderr,
            flush=True,
        )
        logger.error(f"[{SCRIPT_NAME}] Nessun timestamp valido rispetto alla durata video ({vid_dur}).")
        sys.exit(1)

    if args.auto:
        buffer_before = max(0.0, float(args.before))
        buffer_after = float(args.after) if float(args.after) > 0 else DEFAULT_BUFFER_AFTER
    else:
        buffer_before, buffer_after = chiedi_tempi_taglio(args.before, args.after)

    clip_duration = buffer_before + buffer_after
    logger.info(
        f"[{SCRIPT_NAME}] Avvio taglio {len(parsed_items)} clip {clip_fmt_slug} "
        f"(prima={buffer_before}s, dopo={buffer_after}s, tot={clip_duration}s) "
        f"su {min(res['norm_workers'], max(1, len(parsed_items)))} worker (threads_per_worker={res['threads_per_worker']})."
    )

    ok_cnt, err_cnt, errors_list = esegui_taglio_parallelo(
        video_path=video_path,
        timed_items=parsed_items,
        dirs=dirs,
        tipo_slug=tipo_slug,
        fmt_slug=clip_fmt_slug,
        buffer_before=buffer_before,
        clip_duration=clip_duration,
        res=res,
        logger=logger,
    )

    logger.info(f"[{SCRIPT_NAME}] Completato: ok={ok_cnt}/{len(parsed_items)}, err={err_cnt}")

    if err_cnt > 0:
        print(
            f"\n{RED}[X] [{SCRIPT_NAME}] Errori durante il taglio di {err_cnt}/{len(parsed_items)} clip (log: {log_file.name}):{RESET}",
            file=sys.stderr,
            flush=True,
        )
        for e in errors_list[:5]:
            print(f"{RED}   • {e}{RESET}", file=sys.stderr, flush=True)

    if ok_cnt == 0:
        sys.exit(1)


if __name__ == "__main__":
    main()