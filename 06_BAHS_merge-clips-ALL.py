import os
import re
import sys
import json
import random
import logging
import argparse
import threading
import subprocess
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from tqdm import tqdm

from bahs_core import (
    RED,
    RESET,
    YELLOW,
    build_effect_slug,
    build_stage_name,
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

SCRIPT_NAME = "06_BAHS_merge-clips-ALL"
FADE_DURATION = 1.15
FLASH_DURATION = 0.14
FLASH_XFADE_DURATION = 1.15
MAX_LINE_WIDTH = 80

WIKI_XFADE_TRANSITIONS: tuple[str, ...] = (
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
)

SUPPORTED_TRANSITIONS: tuple[str, ...] = WIKI_XFADE_TRANSITIONS + (
    "zoomin",
    "cycle_mix",
    "basket_flash",
)

CYCLE_MIX_LIST: tuple[str, ...] = (
    "slideleft",
    "wipeleft",
    "smoothleft",
    "zoomin",
    "slideright",
    "circleopen",
    "dissolve",
)

_XFADE_AVAILABLE_CACHE: set[str] | None = None
_XFADE_RESOLVED_CACHE: dict[str, str] = {}


def query_available_xfade_transitions(use_cache: bool = True) -> set[str]:
    """Interroga `ffmpeg -h filter=xfade` per restituire i nomi transizione supportati."""
    global _XFADE_AVAILABLE_CACHE
    if use_cache and _XFADE_AVAILABLE_CACHE is not None:
        return set(_XFADE_AVAILABLE_CACHE)
    try:
        proc = subprocess.run(
            ["ffmpeg", "-hide_banner", "-h", "filter=xfade"],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            check=False,
        )
        text = proc.stdout or ""
        found: set[str] = set()
        for line in text.splitlines():
            m = re.match(r"^\s*([a-z0-9_]+)\s+\d+\s+\(", line.strip(), flags=re.IGNORECASE)
            if m:
                found.add(m.group(1).strip().lower())
        if found:
            if use_cache:
                _XFADE_AVAILABLE_CACHE = set(found)
            return found
    except Exception:
        pass
    fallback_set = set(WIKI_XFADE_TRANSITIONS)
    if use_cache:
        _XFADE_AVAILABLE_CACHE = set(fallback_set)
    return fallback_set


def resolve_xfade_transition_name(requested: str, available: set[str], logger: logging.Logger | None = None) -> str:
    tr = (requested or "fade").strip().lower()
    cache_key = f"{tr}|{','.join(sorted(available))}"
    if cache_key in _XFADE_RESOLVED_CACHE:
        return _XFADE_RESOLVED_CACHE[cache_key]

    if tr == "zoomin" and "zoomin" not in available:
        fallback = "circleopen" if "circleopen" in available else "fade"
        if logger:
            logger.warning(f"[{SCRIPT_NAME}] Transizione '{tr}' non presente in questa build FFmpeg; uso '{fallback}'.")
        _XFADE_RESOLVED_CACHE[cache_key] = fallback
        return fallback
    if tr in available:
        _XFADE_RESOLVED_CACHE[cache_key] = tr
        return tr
    if logger:
        logger.warning(f"[{SCRIPT_NAME}] Transizione '{tr}' non supportata dalla build FFmpeg; uso 'fade'.")
    resolved = "fade" if "fade" in available else next(iter(available), "fade")
    _XFADE_RESOLVED_CACHE[cache_key] = resolved
    return resolved


def _build_cycle_mix_sequence(
    num_transitions: int,
    available_xfade: set[str],
    logger: logging.Logger,
    pool: tuple[str, ...] = CYCLE_MIX_LIST,
    pool_mode: str = "curated",
) -> tuple[list[str], int]:
    """Genera una sequenza pseudo-casuale per-run senza ripetizioni consecutive."""
    seed = random.SystemRandom().randrange(1, 2**31 - 1)
    rng = random.Random(seed)

    if pool_mode == "all_xfade":
        candidates = [t for t in WIKI_XFADE_TRANSITIONS if t in available_xfade] or list(pool)
    else:
        candidates = list(pool)

    sequence: list[str] = []
    bag: list[str] = []
    prev_tr: str | None = None

    for _ in range(max(0, num_transitions)):
        if not bag:
            bag = candidates.copy()
            rng.shuffle(bag)
            if prev_tr is not None and len(bag) > 1 and bag[0] == prev_tr:
                bag[0], bag[1] = bag[1], bag[0]
        chosen = bag.pop()
        if chosen == prev_tr and len(candidates) > 1:
            alternatives = [c for c in candidates if c != prev_tr]
            chosen = rng.choice(alternatives)
        sequence.append(chosen)
        prev_tr = chosen

    logger.info(
        f"[{SCRIPT_NAME}] cycle_mix randomizzato (seed={seed}, mode={pool_mode}): {sequence}"
    )
    return sequence, seed


def _emit_progress(pct: int) -> None:
    clamped = max(0, min(100, int(pct)))
    print(f"[PROGRESS] {clamped}%", flush=True)


def format_clip_label(clip_path: Path) -> str:
    stem = clip_path.stem
    parts = stem.rsplit("_", 1)
    if len(parts) == 2 and parts[1].replace("-", "").isdigit() and "-" in parts[1]:
        return parts[0]
    return stem


def _parse_ffprobe_rate(rate_str: str | None) -> float:
    raw = str(rate_str or "").strip()
    if not raw or raw == "0/0":
        return 0.0
    if "/" in raw:
        num_s, den_s = raw.split("/", 1)
        try:
            num_f, den_f = float(num_s), float(den_s)
            return (num_f / den_f) if den_f > 0 else 0.0
        except ValueError:
            return 0.0
    try:
        return float(raw)
    except ValueError:
        return 0.0


def probe_media_info(path: Path) -> tuple[float, bool, float]:
    """Restituisce (durata_sec, has_audio, fps) rilevati tramite ffprobe."""
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration:stream=codec_type,r_frame_rate,avg_frame_rate,nb_frames,duration",
        "-of",
        "json",
        str(path),
    ]
    res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if res.returncode != 0 or not res.stdout.strip():
        return 0.0, False, 30.0

    try:
        data = json.loads(res.stdout)
    except json.JSONDecodeError:
        return 0.0, False, 30.0

    fmt = data.get("format") or {}
    try:
        duration = max(0.0, float(fmt.get("duration") or 0.0))
    except (TypeError, ValueError):
        duration = 0.0

    has_audio = False
    chosen_fps = 0.0
    found_video = False

    for st in data.get("streams") or []:
        ctype = st.get("codec_type")
        if ctype == "video" and not found_video:
            found_video = True
            try:
                st_dur = max(0.0, float(st.get("duration") or 0.0))
            except (TypeError, ValueError):
                st_dur = 0.0
            if st_dur > 0.0:
                duration = st_dur

            r_fps = _parse_ffprobe_rate(st.get("r_frame_rate"))
            avg_fps = _parse_ffprobe_rate(st.get("avg_frame_rate"))

            try:
                nb_f = int(st.get("nb_frames") or 0)
            except (TypeError, ValueError):
                nb_f = 0

            calc_fps = (nb_f / duration) if (nb_f > 0 and duration > 0.0) else 0.0
            chosen_fps = (
                avg_fps
                if avg_fps > 1.0
                else (calc_fps if calc_fps > 1.0 else (r_fps if r_fps > 1.0 else 30.0))
            )
            if calc_fps > 1.0 and chosen_fps > 1.0 and abs(calc_fps - chosen_fps) > 0.5:
                chosen_fps = calc_fps
        elif ctype == "audio":
            has_audio = True

    fps_out = round(chosen_fps, 6) if chosen_fps > 1.0 else 30.0
    return duration, has_audio, fps_out


def trova_clip_formato(out_dir: Path, tipo_slug: str, fmt_slug: str) -> list[Path]:
    if not out_dir.is_dir():
        return []
    uniform_prefix = f"{tipo_slug}_{fmt_slug}_clip_"
    uniform_clips: list[tuple[str, Path]] = []
    legacy_clips: list[tuple[str, Path]] = []

    for p in out_dir.iterdir():
        try:
            st = p.stat()
        except OSError:
            continue
        if not p.is_file() or p.suffix.lower() != ".mp4" or st.st_size <= 0:
            continue
        if p.name.startswith(uniform_prefix):
            uniform_clips.append((p.name, p))
        else:
            stem_low = p.stem.lower()
            if stem_low.startswith("canestro_"):
                if fmt_slug == "REEL":
                    if stem_low.endswith("_reel"):
                        legacy_clips.append((p.name, p))
                elif not stem_low.endswith("_reel"):
                    legacy_clips.append((p.name, p))

    target_list = uniform_clips if uniform_clips else legacy_clips
    target_list.sort(key=lambda item: item[0])
    return [item[1] for item in target_list]


def build_encode_args(preset: str, threads: int, faststart: bool = False) -> list[str]:
    args = [
        "-c:v",
        "libx264",
        "-crf",
        "18",
        "-preset",
        preset,
        "-pix_fmt",
        "yuv420p",
        "-threads",
        str(max(1, threads)),
        "-c:a",
        "aac",
        "-b:a",
        "192k",
    ]
    if faststart:
        args.extend(["-movflags", "+faststart"])
    return args


def normalize_clip(
    src: Path,
    dst: Path,
    is_first: bool,
    is_last: bool,
    duration: float,
    has_audio: bool,
    fps: float,
    use_fade: bool,
    use_flash: bool,
    res: dict,
    logger: logging.Logger,
) -> tuple[bool, float, str]:
    safe_dur = max(0.05, duration)
    safe_fps = float(fps) if fps and fps > 1.0 else 30.0
    fade_d = min(FADE_DURATION, safe_dur * 0.45)

    vf = f"fps={safe_fps:.6f},format=yuv420p"
    af = "aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo"

    if use_fade and is_first and fade_d > 0.05:
        vf += f",fade=t=in:st=0:d={fade_d:.3f}"
        af += f",afade=t=in:st=0:d={fade_d:.3f}"
    if use_fade and is_last and fade_d > 0.05:
        st_out = max(0.0, safe_dur - fade_d)
        vf += f",fade=t=out:st={st_out:.3f}:d={fade_d:.3f}"
        af += f",afade=t=out:st={st_out:.3f}:d={fade_d:.3f}"

    cmd = ["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-i", str(src)]
    if not has_audio:
        cmd.extend(["-f", "lavfi", "-t", f"{safe_dur:.3f}", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000"])
        cmd.extend(["-map", "0:v:0", "-map", "1:a:0"])

    cmd.extend([
        "-vf",
        vf,
        "-af",
        af,
        "-r",
        f"{safe_fps:.6f}",
        "-fps_mode",
        "cfr",
        *build_encode_args(res["preset"], res["threads_per_worker"], faststart=False),
        str(dst),
    ])

    proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if proc.returncode == 0 and dst.is_file() and dst.stat().st_size > 0:
        logger.info(
            f"[{SCRIPT_NAME}] Normalizzata clip '{src.name}' -> '{dst.name}' "
            f"(fps={safe_fps:.3f}, dur={safe_dur:.2f}s, audio={has_audio}, flash={use_flash and not is_last})"
        )
        return True, safe_dur, ""

    err_detail = proc.stderr.strip() or f"returncode={proc.returncode}"
    logger.error(f"[{SCRIPT_NAME}] Errore normalizzazione '{src.name}' (rc={proc.returncode}): {err_detail}")
    return False, safe_dur, err_detail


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
        print(f"{RED}[!] Scelta non valida.{RESET}")


def _same_filesystem(p1: Path, p2: Path) -> bool:
    try:
        return p1.resolve().stat().st_dev == p2.resolve().stat().st_dev
    except OSError:
        return False


def _prompt_format(default_fmt: str, auto: bool) -> str:
    if auto:
        return default_fmt
    print("Formato clip da unire:")
    print("  1. 1080P [Default]")
    print("  2. REEL")
    sc_f = input("👉 Scelta [INVIO = mantieni/1080P]: ").strip().lower()
    if sc_f in ("2", "reel"):
        return "REEL"
    if sc_f in ("1", "1080p"):
        return "1080P"
    return default_fmt


def _normalize_clips_parallel(
    selected_clips: list[Path],
    step_tmp_dir: Path,
    use_fade: bool,
    use_flash: bool,
    res: dict,
    logger: logging.Logger,
    bar: tqdm,
    inv_steps: float,
) -> list[dict]:
    total_n = len(selected_clips)
    norm_results: list[dict | None] = [None] * total_n
    workers = min(total_n, res["norm_workers"])
    bar_lock = threading.Lock()
    last_pct = -1

    def _worker_norm(idx: int, clip_p: Path) -> tuple[int, Path, Path, float, float]:
        dst_p = step_tmp_dir / f"norm_{idx:03d}.mp4"
        dur, has_audio, clip_fps = probe_media_info(clip_p)
        ok_norm, out_dur, err_norm = normalize_clip(
            clip_p,
            dst_p,
            idx == 0,
            idx == total_n - 1,
            dur,
            has_audio,
            clip_fps,
            use_fade,
            use_flash,
            res,
            logger,
        )
        if not ok_norm:
            raise RuntimeError(f"Errore normalizzazione clip '{clip_p.name}': {err_norm}")
        return idx, clip_p, dst_p, out_dur, clip_fps

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {
            pool.submit(_worker_norm, idx, clip_p): clip_p
            for idx, clip_p in enumerate(selected_clips)
        }
        for fut in as_completed(futures):
            idx, clip_p, dst_p, out_dur, clip_fps = fut.result()
            norm_results[idx] = {"path": dst_p, "duration": out_dur, "fps": clip_fps}
            with bar_lock:
                bar.set_postfix_str(format_clip_label(clip_p))
                bar.update(1)
                pct = int(round(bar.n * inv_steps * 100.0))
                if pct != last_pct:
                    last_pct = pct
                    _emit_progress(pct)

    return [item for item in norm_results if item is not None]


def _merge_without_fade(
    norm_items: list[dict],
    step_tmp_dir: Path,
    tmp_out_file: Path,
    logger: logging.Logger,
    log_file: Path,
) -> None:
    concat_txt = step_tmp_dir / "concat_nofade.txt"
    with open(concat_txt, "w", encoding="utf-8") as f:
        for it in norm_items:
            escaped = it["path"].resolve().as_posix().replace("'", "'\\''")
            f.write(f"file '{escaped}'\n")
    cmd = [
        "ffmpeg",
        "-nostdin",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(concat_txt),
        "-c",
        "copy",
        "-movflags",
        "+faststart",
        str(tmp_out_file),
    ]
    logger.info(f"[{SCRIPT_NAME}] Esecuzione FFmpeg nofade (stream copy): {cmd}")
    proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if proc.returncode != 0 or not tmp_out_file.is_file() or tmp_out_file.stat().st_size == 0:
        print(
            f"\n{RED}[X] [{SCRIPT_NAME}] Errore durante l'unione senza fade con FFmpeg (log: {log_file.name}).{RESET}",
            file=sys.stderr,
        )
        logger.error(f"[{SCRIPT_NAME}] Errore FFmpeg nofade (rc={proc.returncode}): {proc.stderr.strip()}")
        sys.exit(1)


def _build_xfade_step(
    step_idx: int,
    total_clips: int,
    cur_dur: float,
    nxt_dur: float,
    transition_name: str,
    use_flash: bool,
    available_xfade: set[str],
    logger: logging.Logger,
    cycle_mix_seq: list[str] | None = None,
) -> tuple[list[str], float]:
    cycle_len = len(CYCLE_MIX_LIST)
    if transition_name == "cycle_mix":
        if cycle_mix_seq and step_idx < len(cycle_mix_seq):
            raw_tr = cycle_mix_seq[step_idx]
        else:
            raw_tr = CYCLE_MIX_LIST[step_idx % cycle_len]
        tr_step = resolve_xfade_transition_name(raw_tr, available_xfade, logger)
        base_d = FADE_DURATION
    elif transition_name == "basket_flash":
        tr_step = resolve_xfade_transition_name("fade", available_xfade, logger)
        base_d = 0.55
    else:
        tr_step = resolve_xfade_transition_name(transition_name, available_xfade, logger)
        base_d = FADE_DURATION

    fade_d = min(base_d, cur_dur * 0.45, nxt_dur * 0.45)
    offset = max(0.0, cur_dur - fade_d)
    v1 = "[vt0]" if step_idx == 0 else f"[v{step_idx}]"
    v2 = f"[vt{step_idx + 1}]"
    is_last_step = step_idx == total_clips - 2
    vo_raw = f"[vraw{step_idx + 1}]"
    vo = "[vout]" if is_last_step else f"[v{step_idx + 1}]"
    a1 = f"[{step_idx}:a]" if step_idx == 0 else f"[a{step_idx}]"
    a2 = f"[{step_idx + 1}:a]"
    ao = f"[a{step_idx + 1}]" if step_idx < total_clips - 2 else "[aout]"

    parts = [f"{v1}{v2}xfade=transition={tr_step}:duration={fade_d:.3f}:offset={offset:.3f}{vo_raw}"]
    if use_flash and fade_d > 0.04:
        pulse_dur = min(FLASH_DURATION, fade_d * 0.45)
        flash_start = offset + (fade_d - pulse_dur) * 0.50
        flash_end = flash_start + pulse_dur
        soft_start = max(offset, flash_start - pulse_dur * 0.45)
        soft_end = min(offset + fade_d, flash_end + pulse_dur * 0.45)
        parts.append(
            f"{vo_raw}"
            f"drawbox=x=0:y=0:w=iw:h=ih:color=white@0.45:t=fill:enable='between(t,{soft_start:.3f},{soft_end:.3f})',"
            f"drawbox=x=0:y=0:w=iw:h=ih:color=white@0.90:t=fill:enable='between(t,{flash_start:.3f},{flash_end:.3f})'"
            f"{vo}"
        )
    else:
        parts.append(f"{vo_raw}null{vo}")

    parts.append(f"{a1}{a2}acrossfade=d={fade_d:.3f}{ao}")
    return parts, offset + nxt_dur


def _merge_with_xfade(
    norm_items: list[dict],
    transition_name: str,
    use_flash: bool,
    effect_slug: str,
    available_xfade: set[str],
    tmp_out_file: Path,
    res: dict,
    logger: logging.Logger,
    log_file: Path,
) -> None:
    target_fps = max((float(it.get("fps") or 30.0) for it in norm_items), default=30.0)
    cmd = ["ffmpeg", "-nostdin", "-loglevel", "error", "-y"]
    for item in norm_items:
        cmd.extend(["-i", str(item["path"])])

    cycle_mix_seq: list[str] | None = None
    if transition_name == "cycle_mix" and len(norm_items) > 1:
        cycle_mix_seq, _ = _build_cycle_mix_sequence(
            num_transitions=len(norm_items) - 1,
            available_xfade=available_xfade,
            logger=logger,
            pool_mode="curated",
        )

    fc_parts = [f"[{idx}:v]fps={target_fps:.6f},settb=AVTB[vt{idx}]" for idx in range(len(norm_items))]
    cur_dur = norm_items[0]["duration"]
    for i in range(len(norm_items) - 1):
        step_parts, cur_dur = _build_xfade_step(
            step_idx=i,
            total_clips=len(norm_items),
            cur_dur=cur_dur,
            nxt_dur=norm_items[i + 1]["duration"],
            transition_name=transition_name,
            use_flash=use_flash,
            available_xfade=available_xfade,
            logger=logger,
            cycle_mix_seq=cycle_mix_seq,
        )
        fc_parts.extend(step_parts)

    cmd.extend([
        "-filter_complex",
        ";".join(fc_parts),
        "-map",
        "[vout]",
        "-map",
        "[aout]",
        "-r",
        f"{target_fps:.6f}",
        "-fps_mode",
        "cfr",
        *build_encode_args(res["preset"], res["threads"], faststart=True),
        str(tmp_out_file),
    ])
    logger.info(f"[{SCRIPT_NAME}] Esecuzione FFmpeg xfade ({effect_slug}, {len(norm_items)} clip, fps={target_fps:.3f}).")

    proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if proc.returncode != 0 or not tmp_out_file.is_file() or tmp_out_file.stat().st_size == 0:
        print(
            f"\n{RED}[X] [{SCRIPT_NAME}] Errore durante l'unione finale con FFmpeg (log: {log_file.name}).{RESET}",
            file=sys.stderr,
        )
        logger.error(f"[{SCRIPT_NAME}] Errore FFmpeg xfade (rc={proc.returncode}): {proc.stderr.strip()}")
        sys.exit(1)


def main() -> None:
    enable_ansi_console()

    parser = argparse.ArgumentParser(description=f"{SCRIPT_NAME} - Unione clip 1080P o REEL con transizioni")
    parser.add_argument("--base-dir", default=".")
    parser.add_argument("--tipo", default="HIGHLIGHTS")
    parser.add_argument("--sottotitolo", default="CAMPIONATO - TEAM vs TEAM")
    parser.add_argument("--formato", default="1080P")
    parser.add_argument("--transition", type=str.lower, default="fade", choices=SUPPORTED_TRANSITIONS)
    parser.add_argument("--flash", action="store_true", help="Aggiunge flash bianco rapido sul punto di transizione")
    parser.add_argument("--no-fade", action="store_true")
    parser.add_argument("--auto", action="store_true")
    args = parser.parse_args()

    base_dir = Path(args.base_dir).resolve()
    dirs = ensure_project_dirs(base_dir)
    logger, log_file = setup_step_logger(dirs["log"], SCRIPT_NAME)
    res = compute_system_resources(profile="merge")

    fmt_slug = _prompt_format(normalize_format(args.formato), args.auto)
    transition_name = (args.transition or "fade").strip().lower()
    if transition_name not in SUPPORTED_TRANSITIONS:
        transition_name = "fade"

    use_fade = not args.no_fade
    use_flash = use_fade and (bool(args.flash) or transition_name == "basket_flash")
    tipo_slug = sanitize_slug(args.tipo)
    effect_slug = build_effect_slug(transition=transition_name, flash=use_flash, fade=use_fade)
    stage_name = build_stage_name(tipo_slug, fmt_slug, fade=use_fade, effect_slug=effect_slug)
    out_file = dirs["final"] / stage_name
    tmp_out_file = dirs["tmp"] / f"{out_file.stem}_{os.getpid()}.part.mp4"

    logger.info(
        f"[{SCRIPT_NAME}] Avvio | base_dir='{base_dir}' | tipo='{args.tipo}' | formato='{fmt_slug}' | "
        f"fade={use_fade} | transition='{transition_name}' | flash={use_flash} | effect='{effect_slug}' | "
        f"auto={args.auto} | out_file='{out_file}' | risorse={res}"
    )

    ffmpeg_ok, _ = check_ffmpeg_tools(require_ffprobe=True)
    if not ffmpeg_ok:
        print(f"{RED}[X] [{SCRIPT_NAME}] FFmpeg o FFprobe non trovati nel PATH.{RESET}", file=sys.stderr)
        logger.error(f"[{SCRIPT_NAME}] FFmpeg o FFprobe non trovati nel PATH.")
        sys.exit(1)

    available_xfade = query_available_xfade_transitions()
    logger.info(f"[{SCRIPT_NAME}] Transizioni xfade rilevate in FFmpeg: {len(available_xfade)}")

    azione = gestione_file_esistente(out_file, args.auto, logger)
    if azione == "abort":
        print(f"{YELLOW}[!] [{SCRIPT_NAME}] Elaborazione interrotta dall'utente.{RESET}")
        return
    if azione == "skip":
        _emit_progress(100)
        logger.info(f"[{SCRIPT_NAME}] Completato (SKIP): mantenuto '{out_file}'.")
        return

    selected_clips = trova_clip_formato(dirs["out"], tipo_slug, fmt_slug)
    if not selected_clips:
        print(f"{RED}[X] [{SCRIPT_NAME}] Nessuna clip {fmt_slug} per '{tipo_slug}' trovata in 'OUT/'.{RESET}", file=sys.stderr)
        logger.error(f"[{SCRIPT_NAME}] Nessuna clip {fmt_slug} per '{tipo_slug}' trovata in '{dirs['out']}'.")
        sys.exit(1)

    logger.info(f"[{SCRIPT_NAME}] Trovate {len(selected_clips)} clip {fmt_slug} da unire: {[c.name for c in selected_clips]}")

    step_tmp_dir = dirs["tmp"] / f"merge_{tipo_slug}_{fmt_slug}_{os.getpid()}"
    step_tmp_dir.mkdir(parents=True, exist_ok=True)

    try:
        total_steps = len(selected_clips) + 1
        inv_steps = 1.0 / max(1, total_steps)
        _emit_progress(0)

        with tqdm(
            total=total_steps,
            desc=f"06 | Unione Clip {fmt_slug}",
            unit="step",
            colour="green",
            ncols=MAX_LINE_WIDTH,
            bar_format="{desc}: {percentage:3.0f}%|{bar}| {n_fmt}/{total_fmt} - {postfix}",
        ) as bar:
            try:
                norm_items = _normalize_clips_parallel(
                    selected_clips=selected_clips,
                    step_tmp_dir=step_tmp_dir,
                    use_fade=use_fade,
                    use_flash=use_flash,
                    res=res,
                    logger=logger,
                    bar=bar,
                    inv_steps=inv_steps,
                )
            except SystemExit:
                raise
            except Exception as e:
                print(f"\n{RED}[X] [{SCRIPT_NAME}] {e} (log: {log_file.name}).{RESET}", file=sys.stderr)
                sys.exit(1)

            bar.set_postfix_str(stage_name)

            if len(norm_items) == 1:
                if _same_filesystem(norm_items[0]["path"], tmp_out_file):
                    os.replace(norm_items[0]["path"], tmp_out_file)
                else:
                    copy_file_buffered(norm_items[0]["path"], tmp_out_file)
                logger.info(f"[{SCRIPT_NAME}] Singola clip trasferita in '{tmp_out_file}'.")
            elif not use_fade:
                _merge_without_fade(norm_items, step_tmp_dir, tmp_out_file, logger, log_file)
            else:
                _merge_with_xfade(
                    norm_items=norm_items,
                    transition_name=transition_name,
                    use_flash=use_flash,
                    effect_slug=effect_slug,
                    available_xfade=available_xfade,
                    tmp_out_file=tmp_out_file,
                    res=res,
                    logger=logger,
                    log_file=log_file,
                )

            bar.update(1)
            _emit_progress(100)

        os.replace(tmp_out_file, out_file)
        size_mb = out_file.stat().st_size / (1024 * 1024)
        logger.info(f"[{SCRIPT_NAME}] Completato con successo: '{out_file}' ({size_mb:.2f} MB)")

    finally:
        cleanup_temp_paths([tmp_out_file, step_tmp_dir], logger)


if __name__ == "__main__":
    main()