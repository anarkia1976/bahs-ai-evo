import os
import re
import sys
import json
import shutil
import logging
import argparse
import threading
import subprocess
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.request import Request, urlopen

import cv2
from tqdm import tqdm

from bahs_core import (
    BOLD,
    CYAN,
    DIM,
    GREEN,
    MAGENTA,
    MODEL_EXTS,
    RED,
    RESET,
    YELLOW,
    build_reel_clip_name,
    check_ffmpeg_tools,
    cleanup_temp_paths,
    compute_system_resources,
    copy_file_buffered,
    detect_gpu_and_encoder,
    enable_ansi_console,
    ensure_project_dirs,
    normalize_format,
    sanitize_slug,
    setup_step_logger,
)

SCRIPT_NAME = "05_BAHS_convert-clips-REEL"
SPLIT_SCRIPT_NAME = "04_BAHS_split-original-ALL.py"
TARGET_W = 1080
TARGET_H = 1920
ASPECT_RATIO = TARGET_W / TARGET_H
MAX_LINE_WIDTH = 80

YOLO_MODEL_CHOICES = (
    "yolo26n.pt",
    "yolo26s.pt",
    "yolo26m.pt",
    "yolo26l.pt",
    "yolo26x.pt",
)
DEFAULT_MODEL = "yolo26n.pt"
DEFAULT_DEVICE = "auto"
DEFAULT_CONF = 0.18
DEFAULT_ALPHA = 0.04
DEFAULT_GAP_FRAMES = 90
DEFAULT_IMGSZ = 640
DEFAULT_BEFORE = 3.0
DEFAULT_AFTER = 3.0

BALL_CLASS_ID = 32
PERSON_CLASS_ID = 0

ULTRALYTICS_RELEASE_URLS = (
    "https://github.com/ultralytics/assets/releases/download/v8.3.0/{asset}",
    "https://github.com/ultralytics/assets/releases/download/v8.2.0/{asset}",
    "https://github.com/ultralytics/assets/releases/download/v0.0.0/{asset}",
)

os.environ.setdefault("YOLO_VERBOSE", "False")

_MODEL_LOCK = threading.Lock()
_LOADED_MODELS: dict[tuple[str, str], object] = {}


def _emit_progress(pct: int) -> None:
    clamped = max(0, min(100, int(pct)))
    print(f"[PROGRESS] {clamped}%", flush=True)


def normalize_yolo_model_name(model_arg: str | None) -> str:
    raw = (model_arg or "").strip()
    if not raw:
        return DEFAULT_MODEL
    base_name = Path(raw).name.strip().lower()
    if not base_name.endswith(".pt"):
        base_name = f"{base_name}.pt"
    if base_name not in YOLO_MODEL_CHOICES:
        raise ValueError(
            f"Modello non valido '{model_arg}'. Scegli uno tra: {', '.join(YOLO_MODEL_CHOICES)}"
        )
    return base_name


def format_clip_label(clip_path: Path) -> str:
    stem = clip_path.stem
    parts = stem.rsplit("_", 1)
    if len(parts) == 2 and parts[1].replace("-", "").isdigit() and "-" in parts[1]:
        return parts[0]
    return stem


def parse_imgsz_arg(val: str | int | None, fallback: int = DEFAULT_IMGSZ) -> int | None:
    if val is None:
        return fallback
    s = str(val).strip().lower()
    if s in ("", "none", "null", "auto"):
        return None
    try:
        n = int(float(s))
        return max(320, min(1920, n))
    except ValueError:
        return fallback


def _compress_frame_ranges(frame_indices: list[int]) -> list[str]:
    if not frame_indices:
        return []
    ordered = sorted(set(frame_indices))
    ranges: list[str] = []
    start = prev = ordered[0]
    for idx in ordered[1:]:
        if idx == prev + 1:
            prev = idx
        else:
            ranges.append(f"{start}-{prev}" if start != prev else f"{start}")
            start = prev = idx
    ranges.append(f"{start}-{prev}" if start != prev else f"{start}")
    return ranges


def _download_from_github_direct(asset_name: str, staged_file: Path, logger: logging.Logger) -> bool:
    for url_tpl in ULTRALYTICS_RELEASE_URLS:
        url = url_tpl.format(asset=asset_name)
        try:
            req = Request(url, headers={"User-Agent": "BAHS-YOLO-Downloader/1.0"})
            with urlopen(req, timeout=120) as resp:
                if getattr(resp, "status", 200) not in (200, None):
                    continue
                with open(staged_file, "wb") as f_out:
                    shutil.copyfileobj(resp, f_out, length=1024 * 1024)
            if staged_file.is_file() and staged_file.stat().st_size > 1024 * 100:
                logger.info(f"[{SCRIPT_NAME}] Scaricato '{asset_name}' direttamente da GitHub ({url}).")
                return True
        except Exception as exc:
            logger.debug(f"[{SCRIPT_NAME}] Tentativo GitHub '{url}' fallito: {exc}")
            cleanup_temp_paths([staged_file], logger)
    return False


def _download_single_weight(asset_name: str, dest_path: Path, tmp_dir: Path, logger: logging.Logger) -> bool:
    tmp_dir.mkdir(parents=True, exist_ok=True)
    dest_path.parent.mkdir(parents=True, exist_ok=True)

    staged_file = tmp_dir / f"{asset_name}.{os.getpid()}.{threading.get_ident()}.part"
    cleanup_temp_paths([staged_file], logger)

    if _download_from_github_direct(asset_name, staged_file, logger):
        try:
            os.replace(staged_file, dest_path)
            logger.info(
                f"[{SCRIPT_NAME}] Modello installato in '{dest_path}' "
                f"({dest_path.stat().st_size / (1024 * 1024):.1f} MB)."
            )
            return True
        except Exception as exc:
            logger.warning(f"[{SCRIPT_NAME}] Spostamento file scaricato fallito per '{asset_name}': {exc}")
            cleanup_temp_paths([staged_file], logger)

    dl_work_dir = tmp_dir / f"dl_{os.getpid()}_{threading.get_ident()}"
    dl_work_dir.mkdir(parents=True, exist_ok=True)
    prev_cwd = Path.cwd()
    try:
        from ultralytics.utils.downloads import attempt_download_asset  # type: ignore

        os.chdir(dl_work_dir)
        try:
            downloaded_raw = attempt_download_asset(asset_name)
        finally:
            os.chdir(prev_cwd)

        downloaded_path = Path(downloaded_raw) if downloaded_raw else (dl_work_dir / asset_name)
        if not downloaded_path.is_absolute():
            cand_in_dl = dl_work_dir / downloaded_path
            if cand_in_dl.is_file():
                downloaded_path = cand_in_dl
            elif (prev_cwd / downloaded_path).is_file():
                downloaded_path = prev_cwd / downloaded_path

        if not downloaded_path.is_file() or downloaded_path.stat().st_size == 0:
            return False

        copy_file_buffered(downloaded_path, staged_file)
        if not staged_file.is_file() or staged_file.stat().st_size == 0:
            return False

        os.replace(staged_file, dest_path)
        logger.info(
            f"[{SCRIPT_NAME}] Modello scaricato via Ultralytics in '{dest_path}' "
            f"({dest_path.stat().st_size / (1024 * 1024):.1f} MB)."
        )
        return True
    except Exception as exc:
        logger.warning(f"[{SCRIPT_NAME}] Download fallito per '{asset_name}': {exc}")
        return False
    finally:
        try:
            if Path.cwd() != prev_cwd:
                os.chdir(prev_cwd)
        except Exception:
            pass
        cleanup_temp_paths([staged_file, dl_work_dir], logger)


def scarica_modello_yolo(model_name: str, model_dir: Path, tmp_dir: Path, logger: logging.Logger) -> Path | None:
    clean_name = normalize_yolo_model_name(model_name)
    target_path = model_dir / clean_name

    print(
        f"[{SCRIPT_NAME}] Modello '{clean_name}' non trovato in 'EXTRA/MODEL/': "
        f"download diretto dal GitHub Ultralytics in corso...",
        flush=True,
    )
    logger.info(
        f"[{SCRIPT_NAME}] Modello '{clean_name}' assente in '{model_dir}': "
        f"avvio download diretto da GitHub Ultralytics."
    )

    if _download_single_weight(clean_name, target_path, tmp_dir, logger) and target_path.is_file() and target_path.stat().st_size > 0:
        print(f"[{SCRIPT_NAME}] Modello '{clean_name}' scaricato e pronto in 'EXTRA/MODEL/'.", flush=True)
        return target_path.resolve()

    return None


def trova_modello_yolo(
    model_arg: str,
    model_dir: Path,
    tmp_dir: Path,
    logger: logging.Logger,
    auto_download: bool = True,
) -> Path | None:
    clean_name = normalize_yolo_model_name(model_arg)
    in_model_dir = model_dir / clean_name
    if in_model_dir.is_file() and in_model_dir.stat().st_size > 0:
        logger.info(f"[{SCRIPT_NAME}] Modello '{clean_name}' trovato in '{in_model_dir}'.")
        return in_model_dir.resolve()

    if auto_download:
        return scarica_modello_yolo(clean_name, model_dir, tmp_dir, logger)

    return None


def get_yolo_model(model_path: Path, device_str: str, logger: logging.Logger):
    key = (str(model_path), device_str)
    with _MODEL_LOCK:
        mdl = _LOADED_MODELS.get(key)
        if mdl is None:
            from ultralytics import YOLO  # type: ignore

            mdl = YOLO(str(model_path))
            try:
                mdl.to(device_str)
            except Exception as exc:
                logger.warning(f"[{SCRIPT_NAME}] Impossibile spostare modello su '{device_str}' con .to(): {exc}")
            _LOADED_MODELS[key] = mdl
        return mdl


def trova_clip_1080p(out_dir: Path, tipo_slug: str) -> list[Path]:
    if not out_dir.is_dir():
        return []

    prefix = f"{tipo_slug}_1080P_clip_"
    uniform_clips: list[tuple[str, Path]] = []
    legacy_clips: list[tuple[str, Path]] = []

    for p in out_dir.iterdir():
        try:
            st = p.stat()
        except OSError:
            continue
        if not p.is_file() or p.suffix.lower() != ".mp4" or st.st_size <= 0:
            continue
        if p.name.startswith(prefix):
            uniform_clips.append((p.name, p))
        else:
            stem_low = p.stem.lower()
            if stem_low.startswith("canestro_") and not stem_low.endswith("_reel"):
                legacy_clips.append((p.name, p))

    if uniform_clips:
        uniform_clips.sort(key=lambda item: item[0])
        return [item[1] for item in uniform_clips]

    legacy_clips.sort(key=lambda item: item[0])
    return [item[1] for item in legacy_clips]


def crea_clip_1080p_se_mancano(
    base_dir: Path,
    out_dir: Path,
    tipo_raw: str,
    tipo_slug: str,
    sottotitolo: str,
    before_s: float,
    after_s: float,
    auto: bool,
    logger: logging.Logger,
) -> list[Path]:
    clips_1080 = trova_clip_1080p(out_dir, tipo_slug)
    if clips_1080:
        logger.info(
            f"[{SCRIPT_NAME}] Trovate {len(clips_1080)} clip 1080P già pronte in 'OUT/' per '{tipo_slug}': conversione REEL diretta."
        )
        return clips_1080

    split_script = base_dir / SPLIT_SCRIPT_NAME
    if not split_script.is_file():
        logger.error(f"[{SCRIPT_NAME}] Script di taglio '{SPLIT_SCRIPT_NAME}' non trovato in '{base_dir}'.")
        return []

    logger.info(
        f"[{SCRIPT_NAME}] Nessuna clip 1080P trovata in 'OUT/' per '{tipo_slug}': avvio '{SPLIT_SCRIPT_NAME}' per crearle."
    )
    print(f"{YELLOW}[!] [{SCRIPT_NAME}] Nessuna clip 1080P in 'OUT/': avvio '{SPLIT_SCRIPT_NAME}' prima della conversione REEL...{RESET}")

    cmd = [
        sys.executable,
        str(split_script),
        "--base-dir", str(base_dir),
        "--tipo", tipo_raw,
        "--sottotitolo", sottotitolo,
        "--formato", "1080P",
        "--before", str(before_s),
        "--after", str(after_s),
    ]
    if auto:
        cmd.append("--auto")

    proc = subprocess.Popen(
        cmd,
        cwd=str(base_dir),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            if line.strip().startswith("[PROGRESS]"):
                continue
            print(line, end="", flush=True)
        rc = proc.wait()
    finally:
        if proc.stdout is not None:
            proc.stdout.close()
        if proc.poll() is None:
            proc.kill()
            proc.wait()

    if rc != 0:
        logger.error(f"[{SCRIPT_NAME}] '{SPLIT_SCRIPT_NAME}' terminato con codice {rc}.")
        return []

    clips_1080 = trova_clip_1080p(out_dir, tipo_slug)
    logger.info(f"[{SCRIPT_NAME}] Clip 1080P disponibili dopo il taglio: {len(clips_1080)}.")
    return clips_1080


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


def probe_video_streams(path: Path) -> dict:
    info = {
        "width": 0,
        "height": 0,
        "fps": 30.0,
        "r_fps": 30.0,
        "avg_fps": 30.0,
        "is_vfr": False,
        "nb_frames": 0,
        "duration": 0.0,
        "has_audio": False,
    }
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration:stream=codec_type,width,height,r_frame_rate,avg_frame_rate,nb_frames,duration",
        "-of",
        "json",
        str(path),
    ]
    res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if res.returncode != 0 or not res.stdout.strip():
        return info

    try:
        data = json.loads(res.stdout)
    except json.JSONDecodeError:
        return info

    fmt = data.get("format") or {}
    try:
        info["duration"] = max(0.0, float(fmt.get("duration") or 0.0))
    except (TypeError, ValueError):
        info["duration"] = 0.0

    for st in data.get("streams") or []:
        ctype = st.get("codec_type")
        if ctype == "video" and info["width"] == 0:
            info["width"] = int(st.get("width") or 0)
            info["height"] = int(st.get("height") or 0)

            st_dur = 0.0
            try:
                st_dur = max(0.0, float(st.get("duration") or 0.0))
            except (TypeError, ValueError):
                st_dur = 0.0
            if st_dur > 0.0:
                info["duration"] = st_dur

            r_fps = _parse_ffprobe_rate(st.get("r_frame_rate"))
            avg_fps = _parse_ffprobe_rate(st.get("avg_frame_rate"))

            try:
                nb_f = int(st.get("nb_frames") or 0)
            except (TypeError, ValueError):
                nb_f = 0
            info["nb_frames"] = nb_f

            calc_fps = (nb_f / info["duration"]) if (nb_f > 0 and info["duration"] > 0.0) else 0.0

            chosen_fps = (
                avg_fps
                if avg_fps > 1.0
                else (calc_fps if calc_fps > 1.0 else (r_fps if r_fps > 1.0 else 30.0))
            )
            if r_fps > 1.0 and avg_fps > 1.0 and abs(r_fps - avg_fps) > 0.5:
                info["is_vfr"] = True
            if calc_fps > 1.0 and chosen_fps > 1.0 and abs(calc_fps - chosen_fps) > 0.5:
                info["is_vfr"] = True
                chosen_fps = calc_fps

            info["r_fps"] = r_fps if r_fps > 1.0 else chosen_fps
            info["avg_fps"] = avg_fps if avg_fps > 1.0 else chosen_fps
            info["fps"] = round(chosen_fps, 3)

        elif ctype == "audio":
            info["has_audio"] = True

    if info["nb_frames"] <= 0 and info["duration"] > 0 and info["fps"] > 0:
        info["nb_frames"] = int(round(info["duration"] * info["fps"]))

    return info


def prepare_cfr_input_clip(
    clip_path: Path,
    tmp_dir: Path,
    meta: dict,
    threads: int,
    logger: logging.Logger,
    verbose: bool = False,
) -> tuple[Path, Path | None, float]:
    raw_fps = float(meta.get("fps") or 30.0)
    cfr_fps = raw_fps if raw_fps > 1.0 else 30.0
    if not meta.get("is_vfr", False):
        return clip_path, None, cfr_fps

    cfr_tmp = tmp_dir / f"{clip_path.stem}_cfr_{os.getpid()}_{threading.get_ident()}.mp4"
    cleanup_temp_paths([cfr_tmp], logger)

    if verbose:
        logger.info(
            f"[{SCRIPT_NAME}] [VERBOSE] '{clip_path.name}' rilevato VFR "
            f"(r_fps={meta.get('r_fps'):.3f}, avg_fps={meta.get('avg_fps'):.3f}) -> "
            f"normalizzazione CFR a {cfr_fps:.3f} fps."
        )

    cmd = [
        "ffmpeg",
        "-nostdin",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(clip_path),
        "-vf",
        f"fps={cfr_fps:.6f}",
        "-fps_mode",
        "cfr",
        "-c:v",
        "libx264",
        "-crf",
        "14",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-an",
        "-threads",
        str(max(1, threads)),
        str(cfr_tmp),
    ]
    proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if proc.returncode != 0 or not cfr_tmp.is_file() or cfr_tmp.stat().st_size == 0:
        cleanup_temp_paths([cfr_tmp], logger)
        logger.warning(
            f"[{SCRIPT_NAME}] Normalizzazione CFR fallita per '{clip_path.name}', uso sorgente originale: "
            f"{proc.stderr.strip()}"
        )
        return clip_path, None, cfr_fps

    return cfr_tmp, cfr_tmp, cfr_fps


def compute_crop_box(center_x: float, frame_w: int, frame_h: int) -> tuple[int, int, int, int]:
    crop_h = frame_h
    crop_w = int(round(crop_h * ASPECT_RATIO))
    if crop_w > frame_w:
        crop_w = frame_w
        crop_h = int(round(crop_w / ASPECT_RATIO))
    crop_w = max(2, crop_w - (crop_w % 2))
    crop_h = max(2, crop_h - (crop_h % 2))

    half_w = crop_w * 0.5
    x1 = int(round(center_x - half_w))
    x1 = max(0, min(frame_w - crop_w, x1))
    y1 = max(0, (frame_h - crop_h) // 2)
    return x1, y1, crop_w, crop_h


def detect_centers_in_clip(
    clip_path: Path,
    model,
    device_str: str,
    conf_thresh: float,
    imgsz: int | None,
    gap_frames: int,
    fallback_w: int,
    logger: logging.Logger,
    verbose: bool = False,
) -> tuple[list[float], list, int, int, dict]:
    cap = cv2.VideoCapture(str(clip_path))
    if not cap.isOpened():
        raise RuntimeError(f"Impossibile aprire la clip '{clip_path.name}' con OpenCV.")

    try:
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or fallback_w or 1920)
        h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 1080)
        default_cx = w * 0.5

        frames_cache: list = []
        raw_ball_centers: dict[int, float] = {}
        raw_ball_confs: dict[int, float] = {}
        raw_person_centers: dict[int, float] = {}
        raw_person_counts: dict[int, int] = {}

        if verbose:
            logger.info(
                f"[{SCRIPT_NAME}] [VERBOSE] Avvio rilevamento su '{clip_path.name}' "
                f"(risoluzione={w}x{h}, frame_stimati={total_frames}, conf={conf_thresh}, imgsz={imgsz}, gap_frames={gap_frames})."
            )

        base_predict_kwargs = {
            "device": device_str,
            "conf": conf_thresh,
            "classes": [BALL_CLASS_ID, PERSON_CLASS_ID],
            "verbose": False,
        }
        if imgsz is not None:
            base_predict_kwargs["imgsz"] = imgsz

        frame_idx = 0
        while True:
            ok, frame = cap.read()
            if not ok or frame is None:
                break

            frames_cache.append(frame)

            results = model.predict(source=frame, **base_predict_kwargs)
            best_ball_x: float | None = None
            best_ball_conf = -1.0
            person_weighted_x = 0.0
            person_total_area = 0.0
            person_count_frame = 0

            if results:
                boxes = results[0].boxes
                if boxes is not None and len(boxes) > 0:
                    xyxy_arr = boxes.xyxy.cpu().numpy()
                    cls_arr = boxes.cls.cpu().numpy().astype(int)
                    conf_arr = boxes.conf.cpu().numpy()

                    for box, cls_id, c_val in zip(xyxy_arr, cls_arr, conf_arr):
                        x1_b, y1_b, x2_b, y2_b = float(box[0]), float(box[1]), float(box[2]), float(box[3])
                        cx_b = 0.5 * (x1_b + x2_b)
                        if cls_id == BALL_CLASS_ID:
                            c_f = float(c_val)
                            if c_f > best_ball_conf:
                                best_ball_conf = c_f
                                best_ball_x = cx_b
                        elif cls_id == PERSON_CLASS_ID:
                            area_p = max(1.0, (x2_b - x1_b) * (y2_b - y1_b))
                            person_weighted_x += cx_b * area_p
                            person_total_area += area_p
                            person_count_frame += 1

            if best_ball_x is not None:
                raw_ball_centers[frame_idx] = best_ball_x
                raw_ball_confs[frame_idx] = best_ball_conf
                if verbose and (frame_idx % 60 == 0 or frame_idx < 10):
                    logger.info(
                        f"[{SCRIPT_NAME}] [VERBOSE] '{clip_path.name}' frame {frame_idx}: "
                        f"ball_detections=OK (cx={best_ball_x:.1f}, conf={best_ball_conf:.2f})."
                    )
            elif person_count_frame > 0 and person_total_area > 0:
                p_cx = person_weighted_x / person_total_area
                raw_person_centers[frame_idx] = p_cx
                raw_person_counts[frame_idx] = person_count_frame
                if verbose and (frame_idx % 60 == 0 or frame_idx < 10):
                    logger.info(
                        f"[{SCRIPT_NAME}] [VERBOSE] '{clip_path.name}' frame {frame_idx}: "
                        f"palla non rilevata -> fallback persone ({person_count_frame} rilevate, cx={p_cx:.1f})."
                    )
            elif verbose and (frame_idx % 60 == 0):
                logger.info(
                    f"[{SCRIPT_NAME}] [VERBOSE] '{clip_path.name}' frame {frame_idx}: "
                    f"né palla né persone rilevate."
                )

            frame_idx += 1
    finally:
        cap.release()

    actual_frames = len(frames_cache) if frames_cache else max(total_frames, 1)
    detected_frames = sorted(raw_ball_centers.keys())

    interpolated: dict[int, float] = dict(raw_ball_centers)
    interpolated_frame_indices: list[int] = []
    max_gap = max(1, gap_frames)
    for i in range(len(detected_frames) - 1):
        f_start = detected_frames[i]
        f_end = detected_frames[i + 1]
        dist = f_end - f_start
        if 1 < dist <= max_gap:
            x_start = raw_ball_centers[f_start]
            x_end = raw_ball_centers[f_end]
            inv_dist = 1.0 / dist
            delta_x = x_end - x_start
            for f_mid in range(f_start + 1, f_end):
                interpolated[f_mid] = x_start + ((f_mid - f_start) * inv_dist) * delta_x
                interpolated_frame_indices.append(f_mid)

    centers: list[float] = []
    frame_sources: list[str] = []
    person_fallback_used_indices: list[int] = []
    hold_prev_indices: list[int] = []

    for f_i in range(actual_frames):
        if f_i in raw_ball_centers:
            centers.append(raw_ball_centers[f_i])
            frame_sources.append("BALL")
        elif f_i in interpolated:
            centers.append(interpolated[f_i])
            frame_sources.append("INTERPOLATED")
        elif f_i in raw_person_centers:
            centers.append(raw_person_centers[f_i])
            person_fallback_used_indices.append(f_i)
            frame_sources.append("PERSON_FALLBACK")
        elif centers:
            centers.append(centers[-1])
            hold_prev_indices.append(f_i)
            frame_sources.append("HOLD_PREV")
        else:
            centers.append(default_cx)
            hold_prev_indices.append(f_i)
            frame_sources.append("DEFAULT_CENTER")

    ball_count = len(raw_ball_centers)
    interp_count = len(interpolated_frame_indices)
    person_count = len(person_fallback_used_indices)
    hold_count = len(hold_prev_indices)

    interp_ranges = _compress_frame_ranges(interpolated_frame_indices)
    person_ranges = _compress_frame_ranges(person_fallback_used_indices)
    hold_ranges = _compress_frame_ranges(hold_prev_indices)

    stats = {
        "frames": actual_frames,
        "width": w,
        "height": h,
        "ball_detections": ball_count,
        "interpolated_frames": interp_count,
        "person_fallback_frames": person_count,
        "hold_prev_frames": hold_count,
        "avg_ball_conf": (sum(raw_ball_confs.values()) / ball_count) if ball_count > 0 else 0.0,
        "interp_ranges": ", ".join(interp_ranges),
        "person_ranges": ", ".join(person_ranges),
        "hold_ranges": ", ".join(hold_ranges),
    }

    if verbose:
        stats["frame_trace"] = [
            {
                "frame": f_i,
                "source": frame_sources[f_i],
                "ball_conf": raw_ball_confs.get(f_i),
                "persons_detected": raw_person_counts.get(f_i, 0),
                "raw_cx": centers[f_i],
            }
            for f_i in range(actual_frames)
        ]

    inv_actual = 100.0 / max(1, actual_frames)
    ball_pct = ball_count * inv_actual
    person_pct = person_count * inv_actual
    interp_pct = interp_count * inv_actual

    logger.info(
        f"[{SCRIPT_NAME}] Tracking '{clip_path.name}' ({w}x{h}, {actual_frames}f): "
        f"ball_detections={stats['ball_detections']} ({ball_pct:.1f}%), "
        f"interpolated_frames={stats['interpolated_frames']} ({interp_pct:.1f}%), "
        f"person_fallback_frames={stats['person_fallback_frames']} ({person_pct:.1f}%), "
        f"hold_prev_frames={stats['hold_prev_frames']}, "
        f"avg_ball_conf={stats['avg_ball_conf']:.2f}"
    )

    if person_count > 0 or interp_count > 0 or ball_pct < 40.0:
        logger.warning(
            f"[{SCRIPT_NAME}] [CHECK] '{clip_path.name}': rilevamenti diretti palla={ball_count}/{actual_frames}, "
            f"fallback persone={person_count}, interpolati={interp_count}. "
            f"Se noti tremolii o scatti quando la palla viene persa per un attimo, scendi verso alpha=0.04-0.05 "
            f"e verifica quanti rilevamenti della palla (ball_detections) o fallback sulle persone "
            f"(person_fallback_frames) avvengono nella clip."
        )

    if verbose:
        logger.info(
            f"[{SCRIPT_NAME}] [VERBOSE] '{clip_path.name}' riepilogo dettaglio: "
            f"ball_detections={ball_count}, person_fallback_frames={person_count}, "
            f"interpolated_frames={interp_count}, hold_prev_frames={hold_count}."
        )
        if interp_ranges:
            logger.info(
                f"[{SCRIPT_NAME}] [VERBOSE] '{clip_path.name}' frame interpolati (intervalli): {', '.join(interp_ranges[:25])}"
                + (" ..." if len(interp_ranges) > 25 else "")
            )
        if person_ranges:
            logger.info(
                f"[{SCRIPT_NAME}] [VERBOSE] '{clip_path.name}' frame fallback persone (intervalli): {', '.join(person_ranges[:25])}"
                + (" ..." if len(person_ranges) > 25 else "")
            )
        if hold_ranges:
            logger.info(
                f"[{SCRIPT_NAME}] [VERBOSE] '{clip_path.name}' frame hold ultimo centro (intervalli): {', '.join(hold_ranges[:25])}"
                + (" ..." if len(hold_ranges) > 25 else "")
            )

    return centers, frames_cache, w, h, stats


def smooth_centers(centers: list[float], alpha: float) -> list[float]:
    if not centers:
        return []
    a = max(0.01, min(1.0, float(alpha)))
    one_minus_a = 1.0 - a
    smoothed = [centers[0]]
    cur = centers[0]
    for val in centers[1:]:
        cur = a * val + one_minus_a * cur
        smoothed.append(cur)
    return smoothed


def export_verbose_troubleshoot_excel(
    log_dir: Path,
    all_clip_stats: list[tuple[str, dict]],
    run_meta: dict,
    logger: logging.Logger,
) -> Path | None:
    if not all_clip_stats:
        return None
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter
    except Exception as exc:
        logger.warning(
            f"[{SCRIPT_NAME}] [VERBOSE] Impossibile creare il report Excel (.xlsx): openpyxl non disponibile ({exc})."
        )
        return None

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    xlsx_path = log_dir / f"{SCRIPT_NAME}_troubleshoot_{ts}.xlsx"

    wb = Workbook()

    header_fill = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True, size=10)
    zebra_fill = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")
    warn_fill = PatternFill(start_color="FEF3C7", end_color="FEF3C7", fill_type="solid")
    alert_fill = PatternFill(start_color="FEE2E2", end_color="FEE2E2", fill_type="solid")
    ok_fill = PatternFill(start_color="DCFCE7", end_color="DCFCE7", fill_type="solid")

    def _style_header(ws, headers: list[str]) -> None:
        ws.append(headers)
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}1"
        for col_idx in range(1, len(headers) + 1):
            cell = ws.cell(row=1, column=col_idx)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        ws.row_dimensions[1].height = 24

    def _auto_fit_columns(ws, max_width: int = 48) -> None:
        for col in ws.columns:
            col_letter = get_column_letter(col[0].column)
            longest = 0
            for cell in col:
                val = str(cell.value or "")
                longest = max(longest, len(val))
            ws.column_dimensions[col_letter].width = min(max_width, max(12, longest + 3))

    ws_sum = wb.active
    ws_sum.title = "Riepilogo Clip"
    sum_headers = [
        "Clip",
        "Risoluzione",
        "FPS",
        "Frame Totali",
        "ball_detections",
        "Palla Diretta (%)",
        "interpolated_frames",
        "Interpolati (%)",
        "person_fallback_frames",
        "Fallback Persone (%)",
        "hold_prev_frames",
        "Conf Media Palla",
        "Max Salto Raw (px)",
        "Max Salto Smooth (px)",
        "Intervalli Interpolati",
        "Intervalli Fallback Persone",
        "Intervalli Hold",
        "Nota Troubleshoot",
    ]
    _style_header(ws_sum, sum_headers)

    ws_frames = wb.create_sheet(title="Dettaglio Frame")
    frame_headers = [
        "Clip",
        "Frame",
        "Tempo (s)",
        "Sorgente Tracking",
        "Conf Palla",
        "Persone Rilevate",
        "raw_cx (px)",
        "smoothed_cx (px)",
        "Delta Raw (px)",
        "Delta Smooth (px)",
        "crop_x1 (px)",
    ]
    _style_header(ws_frames, frame_headers)

    for clip_name, st in all_clip_stats:
        total_f = max(1, int(st.get("frames", 1)))
        fps_val = float(st.get("fps") or 30.0)
        inv_fps = 1.0 / max(1.0, fps_val)
        inv_total_pct = 100.0 / total_f
        ball_det = int(st.get("ball_detections", 0))
        interp_f = int(st.get("interpolated_frames", 0))
        person_f = int(st.get("person_fallback_frames", 0))
        hold_f = int(st.get("hold_prev_frames", 0))
        ball_pct = round(ball_det * inv_total_pct, 2)
        interp_pct = round(interp_f * inv_total_pct, 2)
        person_pct = round(person_f * inv_total_pct, 2)
        max_raw_step = round(float(st.get("max_raw_step_px", 0.0)), 2)
        max_smooth_step = round(float(st.get("max_smooth_step_px", 0.0)), 2)

        notes: list[str] = []
        if ball_pct < 40.0:
            notes.append("Bassa copertura palla: prova --conf 0.22-0.28 o --imgsz 1536")
        if person_pct > 20.0:
            notes.append("Alto fallback persone: verifica campo o --conf")
        if max_raw_step > 180.0 or person_f > 0:
            notes.append("Se noti tremolii/scatti: scendi verso --alpha 0.04-0.05")
        if not notes:
            notes.append("Tracking stabile")

        row_vals = [
            clip_name,
            f"{st.get('width', 0)}x{st.get('height', 0)}",
            round(fps_val, 2),
            total_f,
            ball_det,
            ball_pct,
            interp_f,
            interp_pct,
            person_f,
            person_pct,
            hold_f,
            round(float(st.get("avg_ball_conf", 0.0)), 3),
            max_raw_step,
            max_smooth_step,
            st.get("interp_ranges", ""),
            st.get("person_ranges", ""),
            st.get("hold_ranges", ""),
            " | ".join(notes),
        ]
        ws_sum.append(row_vals)
        cur_row = ws_sum.max_row
        status_cell = ws_sum.cell(row=cur_row, column=6)
        if ball_pct < 35.0:
            status_cell.fill = alert_fill
        elif ball_pct < 60.0:
            status_cell.fill = warn_fill
        else:
            status_cell.fill = ok_fill

        trace_rows = st.get("frame_trace") or []
        prev_raw: float | None = None
        prev_smooth: float | None = None
        for tr in trace_rows:
            f_idx = int(tr.get("frame", 0))
            raw_cx = round(float(tr.get("raw_cx", 0.0)), 2)
            sm_cx = round(float(tr.get("smoothed_cx", raw_cx)), 2)
            d_raw = round(abs(raw_cx - prev_raw), 2) if prev_raw is not None else 0.0
            d_sm = round(abs(sm_cx - prev_smooth), 2) if prev_smooth is not None else 0.0
            prev_raw = raw_cx
            prev_smooth = sm_cx
            src = str(tr.get("source", ""))
            conf_val = tr.get("ball_conf")

            ws_frames.append([
                clip_name,
                f_idx,
                round(f_idx * inv_fps, 3),
                src,
                round(float(conf_val), 3) if conf_val is not None else None,
                int(tr.get("persons_detected", 0)),
                raw_cx,
                sm_cx,
                d_raw,
                d_sm,
                int(tr.get("crop_x1", 0)),
            ])
            f_row = ws_frames.max_row
            src_cell = ws_frames.cell(row=f_row, column=4)
            if src == "PERSON_FALLBACK":
                src_cell.fill = warn_fill
            elif src in ("HOLD_PREV", "DEFAULT_CENTER"):
                src_cell.fill = alert_fill
            elif src == "BALL":
                src_cell.fill = ok_fill

    ws_cfg = wb.create_sheet(title="Parametri Run")
    _style_header(ws_cfg, ["Parametro", "Valore"])
    for idx_r, (k, v) in enumerate(run_meta.items(), start=2):
        ws_cfg.append([str(k), str(v)])
        if idx_r % 2 == 0:
            ws_cfg.cell(row=idx_r, column=1).fill = zebra_fill
            ws_cfg.cell(row=idx_r, column=2).fill = zebra_fill

    _auto_fit_columns(ws_sum, max_width=52)
    _auto_fit_columns(ws_frames, max_width=32)
    _auto_fit_columns(ws_cfg, max_width=64)

    wb.save(xlsx_path)
    return xlsx_path


def render_reel_clip(
    clip_path: Path,
    tmp_out_file: Path,
    frames_cache: list,
    centers: list[float],
    frame_w: int,
    frame_h: int,
    fps: float,
    has_audio: bool,
    encoder: str,
    preset: str,
    threads: int,
    logger: logging.Logger,
    verbose: bool = False,
) -> tuple[bool, str]:
    if not frames_cache:
        return False, f"Nessun frame letto in memoria per '{clip_path.name}'."

    safe_fps = fps if fps and fps > 1.0 else 30.0

    if verbose:
        logger.info(
            f"[{SCRIPT_NAME}] [VERBOSE] Rendering REEL '{clip_path.name}' -> {TARGET_W}x{TARGET_H} @ {safe_fps:.3f}fps "
            f"(encoder={encoder}, preset={preset}, threads={threads}, has_audio={has_audio})."
        )

    cmd = [
        "ffmpeg",
        "-nostdin",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "rawvideo",
        "-vcodec",
        "rawvideo",
        "-pix_fmt",
        "bgr24",
        "-s",
        f"{TARGET_W}x{TARGET_H}",
        "-r",
        f"{safe_fps:.6f}",
        "-i",
        "pipe:0",
    ]

    if has_audio:
        cmd.extend(["-i", str(clip_path), "-map", "0:v:0", "-map", "1:a:0?", "-c:a", "aac", "-b:a", "192k"])
    else:
        cmd.extend(["-map", "0:v:0", "-an"])

    if encoder == "h264_nvenc":
        cmd.extend(["-c:v", "h264_nvenc", "-rc", "vbr", "-cq", "20", "-pix_fmt", "yuv420p"])
    elif encoder == "h264_amf":
        cmd.extend([
            "-c:v", "h264_amf",
            "-quality", "quality",
            "-rc", "cqp",
            "-qp_i", "18",
            "-qp_p", "20",
            "-qp_b", "22",
            "-pix_fmt", "yuv420p",
        ])
    else:
        cmd.extend(["-c:v", "libx264", "-crf", "18", "-preset", preset, "-pix_fmt", "yuv420p"])

    cmd.extend([
        "-r",
        f"{safe_fps:.6f}",
        "-fps_mode",
        "cfr",
        "-shortest",
        "-threads",
        str(max(1, threads)),
        "-movflags",
        "+faststart",
        str(tmp_out_file),
    ])

    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )

    pipe_exc: Exception | None = None
    try:
        assert proc.stdin is not None
        default_cx = frame_w * 0.5
        interp_mode = cv2.INTER_AREA if (frame_h > TARGET_H or (frame_h * ASPECT_RATIO) > TARGET_W) else cv2.INTER_LINEAR
        for idx, frame in enumerate(frames_cache):
            cx = centers[idx] if idx < len(centers) else (centers[-1] if centers else default_cx)
            x1, y1, cw, ch = compute_crop_box(cx, frame_w, frame_h)
            cropped = frame[y1 : y1 + ch, x1 : x1 + cw]
            if cropped.shape[1] != TARGET_W or cropped.shape[0] != TARGET_H:
                resized = cv2.resize(cropped, (TARGET_W, TARGET_H), interpolation=interp_mode)
            else:
                resized = cropped
            if not resized.flags["C_CONTIGUOUS"]:
                resized = resized.copy()
            proc.stdin.write(resized.tobytes())
    except (BrokenPipeError, OSError) as exc:
        pipe_exc = exc
    except Exception as exc:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        cleanup_temp_paths([tmp_out_file], logger)
        return False, f"Errore preparazione frame per '{clip_path.name}': {exc}"
    finally:
        if proc.stdin is not None:
            try:
                proc.stdin.close()
            except Exception:
                pass

    stderr_bytes = b""
    if proc.stderr is not None:
        try:
            stderr_bytes = proc.stderr.read()
        finally:
            proc.stderr.close()
    rc = proc.wait()

    if rc != 0 or pipe_exc is not None or not tmp_out_file.is_file() or tmp_out_file.stat().st_size == 0:
        err_msg = stderr_bytes.decode("utf-8", errors="replace").strip()
        if not err_msg and pipe_exc is not None:
            err_msg = f"pipe interrotta ({pipe_exc})"
        elif not err_msg:
            err_msg = f"returncode={rc}"
        cleanup_temp_paths([tmp_out_file], logger)
        return False, f"Errore encoding FFmpeg per '{clip_path.name}': {err_msg}"

    return True, ""


def gestione_file_esistente(out_file: Path, auto: bool, logger: logging.Logger) -> str:
    if not out_file.is_file() or out_file.stat().st_size == 0:
        return "overwrite"
    size_mb = out_file.stat().st_size / (1024 * 1024)
    logger.warning(f"[{SCRIPT_NAME}] Clip REEL già esistente: '{out_file}' ({size_mb:.1f} MB)")
    if auto:
        return "skip"
    print(f"\n{YELLOW}[!] ATTENZIONE: Clip REEL esistente: 'OUT/{out_file.name}' ({size_mb:.1f} MB){RESET}")
    print("   1. Sovrascrivi e rigenera")
    print("   2. Salta (mantieni file esistente)")
    print("   3. Interrompi script")
    while True:
        sc = input("👉 Scelta [INVIO = 2 Salta]: ").strip()
        if sc in ("", "2"):
            return "skip"
        if sc == "1":
            return "overwrite"
        if sc == "3":
            return "abort"
        print(f"{RED}[!] Scelta non valida.{RESET}")


def main() -> None:
    enable_ansi_console()

    parser = argparse.ArgumentParser(description=f"{SCRIPT_NAME} - Conversione clip 1080P in REEL 9:16 con YOLO")
    parser.add_argument("--base-dir", default=".")
    parser.add_argument("--tipo", default="HIGHLIGHTS")
    parser.add_argument("--sottotitolo", default="CAMPIONATO - TEAM vs TEAM")
    parser.add_argument("--formato", default="REEL")
    parser.add_argument("--model", choices=list(YOLO_MODEL_CHOICES), default=DEFAULT_MODEL)
    parser.add_argument("--device", default=DEFAULT_DEVICE)
    parser.add_argument("--conf", type=float, default=DEFAULT_CONF)
    parser.add_argument("--alpha", type=float, default=DEFAULT_ALPHA)
    parser.add_argument("--gap-frames", type=int, default=DEFAULT_GAP_FRAMES)
    parser.add_argument("--imgsz", default=str(DEFAULT_IMGSZ))
    parser.add_argument("--before", type=float, default=DEFAULT_BEFORE)
    parser.add_argument("--after", type=float, default=DEFAULT_AFTER)
    parser.add_argument("-v", "--verbose", action="store_true", help="Abilita log diagnostici dettagliati ed esporta report Excel in LOG/")
    parser.add_argument("--auto", action="store_true")
    args = parser.parse_args()

    try:
        chosen_model = normalize_yolo_model_name(args.model)
    except ValueError as exc:
        print(f"[ERRORE] [{SCRIPT_NAME}] {exc}", file=sys.stderr)
        sys.exit(1)

    base_dir = Path(args.base_dir).resolve()
    dirs = ensure_project_dirs(base_dir, include_model_dir=True)
    logger, log_file = setup_step_logger(dirs["log"], SCRIPT_NAME)
    if args.verbose:
        logger.setLevel(logging.DEBUG)
        for handler in logger.handlers:
            if handler.level > logging.DEBUG:
                handler.setLevel(logging.DEBUG)

    res = compute_system_resources(profile="reel")
    gpu_info = detect_gpu_and_encoder(args.device, logger=logger)

    fmt_slug = normalize_format(args.formato)
    tipo_slug = sanitize_slug(args.tipo)
    imgsz_val = parse_imgsz_arg(args.imgsz, fallback=DEFAULT_IMGSZ)

    logger.info(
        f"[{SCRIPT_NAME}] Avvio | log_file='{log_file}' | base_dir='{base_dir}' | tipo='{args.tipo}' | "
        f"formato='{fmt_slug}' | model='{chosen_model}' | device='{gpu_info['primary_device']}' | "
        f"conf={args.conf} | alpha={args.alpha} | gap_frames={args.gap_frames} | imgsz={imgsz_val} | "
        f"before={args.before} | after={args.after} | verbose={args.verbose} | auto={args.auto}"
    )

    ffmpeg_ok, _ = check_ffmpeg_tools(require_ffprobe=True)
    if not ffmpeg_ok:
        plain_err = f"[ERRORE] [{SCRIPT_NAME}] FFmpeg o FFprobe non trovati nel PATH."
        print(plain_err, file=sys.stderr)
        logger.error(plain_err)
        sys.exit(1)

    model_path = trova_modello_yolo(
        chosen_model,
        dirs["model"],
        dirs["tmp"],
        logger,
        auto_download=True,
    )
    if not model_path or not model_path.is_file():
        plain_err = (
            f"[ERRORE] [{SCRIPT_NAME}] Impossibile reperire o scaricare il modello '{chosen_model}' "
            f"in 'EXTRA/MODEL/'."
        )
        print(plain_err, file=sys.stderr)
        logger.error(plain_err)
        sys.exit(1)

    clips_1080 = crea_clip_1080p_se_mancano(
        base_dir=base_dir,
        out_dir=dirs["out"],
        tipo_raw=args.tipo,
        tipo_slug=tipo_slug,
        sottotitolo=args.sottotitolo,
        before_s=float(args.before),
        after_s=float(args.after),
        auto=bool(args.auto),
        logger=logger,
    )
    if not clips_1080:
        plain_err = f"[ERRORE] [{SCRIPT_NAME}] Nessuna clip 1080P disponibile in 'OUT/' per '{tipo_slug}'."
        print(plain_err, file=sys.stderr)
        logger.error(plain_err)
        sys.exit(1)

    try:
        model = get_yolo_model(model_path, gpu_info["primary_device"], logger)
    except Exception as exc:
        plain_err = f"[ERRORE] [{SCRIPT_NAME}] Impossibile caricare modello '{model_path.name}': {exc}"
        print(plain_err, file=sys.stderr)
        logger.error(plain_err)
        sys.exit(1)

    active_clips: list[tuple[Path, Path, Path]] = []
    for clip_p in clips_1080:
        out_name = build_reel_clip_name(clip_p, tipo_slug)
        out_p = dirs["out"] / out_name
        tmp_p = dirs["tmp"] / f"{out_p.stem}_{os.getpid()}.part.mp4"
        azione = gestione_file_esistente(out_p, args.auto, logger)
        if azione == "abort":
            print(f"{YELLOW}[!] [{SCRIPT_NAME}] Elaborazione interrotta dall'utente.{RESET}")
            return
        if azione == "skip":
            logger.info(f"[{SCRIPT_NAME}] Saltata clip esistente '{out_p.name}'.")
            continue
        active_clips.append((clip_p, out_p, tmp_p))

    if not active_clips:
        _emit_progress(100)
        logger.info(f"[{SCRIPT_NAME}] Nessuna clip REEL da convertire (tutte esistenti o saltate).")
        return

    workers = 1 if gpu_info["primary_device"].startswith("cuda") else min(len(active_clips), max(1, res["max_workers"] // 2))
    bar_lock = threading.Lock()
    total_active = len(active_clips)
    inv_total = 1.0 / max(1, total_active)
    last_pct = -1
    stats_lock = threading.Lock()
    all_clip_stats: list[tuple[str, dict]] = []

    def _process_clip(item: tuple[Path, Path, Path]) -> tuple[str, str]:
        clip_p, out_p, tmp_p = item
        frames_cache: list = []
        cfr_tmp_p: Path | None = None
        try:
            meta = probe_video_streams(clip_p)
            read_clip_p, cfr_tmp_p, cfr_fps = prepare_cfr_input_clip(
                clip_path=clip_p,
                tmp_dir=dirs["tmp"],
                meta=meta,
                threads=res["threads_per_worker"],
                logger=logger,
                verbose=bool(args.verbose),
            )

            centers, frames_cache, det_w, det_h, clip_stats = detect_centers_in_clip(
                clip_path=read_clip_p,
                model=model,
                device_str=gpu_info["primary_device"],
                conf_thresh=float(args.conf),
                imgsz=imgsz_val,
                gap_frames=int(args.gap_frames),
                fallback_w=meta["width"],
                logger=logger,
                verbose=bool(args.verbose),
            )
            smoothed = smooth_centers(centers, float(args.alpha))
            eff_w = det_w or meta["width"] or 1920
            eff_h = det_h or meta["height"] or 1080

            clip_stats["fps"] = cfr_fps
            clip_stats["max_raw_step_px"] = max(
                (abs(centers[i] - centers[i - 1]) for i in range(1, len(centers))),
                default=0.0,
            )
            clip_stats["max_smooth_step_px"] = max(
                (abs(smoothed[i] - smoothed[i - 1]) for i in range(1, len(smoothed))),
                default=0.0,
            )
            if args.verbose and "frame_trace" in clip_stats:
                for idx_t, tr_row in enumerate(clip_stats["frame_trace"]):
                    sm_val = smoothed[idx_t] if idx_t < len(smoothed) else tr_row["raw_cx"]
                    tr_row["smoothed_cx"] = sm_val
                    tr_row["crop_x1"] = compute_crop_box(sm_val, eff_w, eff_h)[0]

            with stats_lock:
                all_clip_stats.append((clip_p.name, clip_stats))

            ok_r, err_r = render_reel_clip(
                clip_path=clip_p,
                tmp_out_file=tmp_p,
                frames_cache=frames_cache,
                centers=smoothed,
                frame_w=eff_w,
                frame_h=eff_h,
                fps=cfr_fps,
                has_audio=meta["has_audio"],
                encoder=gpu_info["ff_encoder"],
                preset=res["preset"],
                threads=res["threads_per_worker"],
                logger=logger,
                verbose=bool(args.verbose),
            )
            if not ok_r:
                cleanup_temp_paths([tmp_p], logger)
                return clip_p.name, err_r

            os.replace(tmp_p, out_p)
            return clip_p.name, ""
        except Exception as exc:
            cleanup_temp_paths([tmp_p], logger)
            return clip_p.name, str(exc)
        finally:
            frames_cache.clear()
            if cfr_tmp_p is not None:
                cleanup_temp_paths([cfr_tmp_p], logger)

    errors: list[tuple[str, str]] = []
    _emit_progress(0)
    with tqdm(
        total=total_active,
        desc="05 | Converti REEL",
        unit="clip",
        colour="magenta",
        ncols=MAX_LINE_WIDTH,
        bar_format="{desc}: {percentage:3.0f}%|{bar}| {n_fmt}/{total_fmt} - {postfix}",
    ) as bar:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = [pool.submit(_process_clip, item) for item in active_clips]
            for fut in as_completed(futs):
                c_name, err_msg = fut.result()
                if err_msg:
                    errors.append((c_name, err_msg))
                    logger.error(f"[{SCRIPT_NAME}] Errore su '{c_name}': {err_msg}")
                with bar_lock:
                    bar.set_postfix_str(c_name)
                    bar.update(1)
                    pct = int(round(bar.n * inv_total * 100.0))
                    if pct != last_pct:
                        last_pct = pct
                        _emit_progress(pct)

    tot_frames = sum(s.get("frames", 0) for _, s in all_clip_stats)
    tot_ball = sum(s.get("ball_detections", 0) for _, s in all_clip_stats)
    tot_interp = sum(s.get("interpolated_frames", 0) for _, s in all_clip_stats)
    tot_person = sum(s.get("person_fallback_frames", 0) for _, s in all_clip_stats)
    tot_hold = sum(s.get("hold_prev_frames", 0) for _, s in all_clip_stats)

    logger.info(
        f"[{SCRIPT_NAME}] Riepilogo batch in '{dirs['log']}': clip={len(all_clip_stats)}, "
        f"frames={tot_frames}, ball_detections={tot_ball}, interpolated_frames={tot_interp}, "
        f"person_fallback_frames={tot_person}, hold_prev_frames={tot_hold}."
    )
    logger.info(
        f"[{SCRIPT_NAME}] Nota check tracking: se noti tremolii o scatti quando la palla viene persa "
        f"per un attimo, scendi verso alpha=0.04-0.05 e controlla nel log i valori di "
        f"ball_detections e person_fallback_frames per ogni clip."
    )

    if args.verbose:
        all_clip_stats.sort(key=lambda pair: pair[0])
        xlsx_report = export_verbose_troubleshoot_excel(
            log_dir=dirs["log"],
            all_clip_stats=all_clip_stats,
            run_meta={
                "Data/Ora": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "Base Dir": base_dir,
                "Tipo": args.tipo,
                "Formato": fmt_slug,
                "Modello YOLO": chosen_model,
                "Device": gpu_info["primary_device"],
                "Encoder FFmpeg": gpu_info["ff_encoder"],
                "Conf": args.conf,
                "Alpha": args.alpha,
                "Gap Frames": args.gap_frames,
                "Imgsz": imgsz_val if imgsz_val is not None else "auto",
                "Before (s)": args.before,
                "After (s)": args.after,
                "Clip Elaborate": len(all_clip_stats),
                "File Log Testuale": log_file.name,
            },
            logger=logger,
        )
        if xlsx_report is not None:
            logger.info(f"[{SCRIPT_NAME}] [VERBOSE] Report Excel troubleshoot salvato in '{xlsx_report}'.")
            print(f"[{SCRIPT_NAME}] Report Excel troubleshoot salvato in: LOG/{xlsx_report.name}", flush=True)

    if errors:
        plain_err = f"[ERRORE] [{SCRIPT_NAME}] Errori su {len(errors)} clip (log: {log_file.name})."
        print(f"\n{plain_err}", file=sys.stderr)
        logger.error(plain_err)
        sys.exit(1)

    logger.info(f"[{SCRIPT_NAME}] Completato con successo ({len(active_clips)} clip REEL convertite). Log salvato in '{log_file}'.")


if __name__ == "__main__":
    main()