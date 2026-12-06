import os
import re
import sys
import json
import time
import shutil
import logging
import argparse
import threading
import subprocess
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.request import Request, urlopen

import cv2
import numpy as np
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
DEFAULT_MODEL = "yolo26x.pt"
DEFAULT_DEVICE = "auto"
DEFAULT_CONF = 0.40
DEFAULT_ALPHA = 0.10
DEFAULT_GAP_FRAMES = 60
DEFAULT_IMGSZ = 1280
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

        shutil.copy2(str(downloaded_path), str(staged_file))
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
    uniform_clips = sorted([
        p for p in out_dir.iterdir()
        if p.is_file() and p.suffix.lower() == ".mp4" and p.name.startswith(prefix) and p.stat().st_size > 0
    ])
    if uniform_clips:
        return uniform_clips

    return sorted([
        p for p in out_dir.iterdir()
        if p.is_file()
        and p.suffix.lower() == ".mp4"
        and p.stat().st_size > 0
        and p.stem.lower().startswith("canestro_")
        and not p.stem.lower().endswith("_reel")
    ])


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
    assert proc.stdout is not None
    for line in proc.stdout:
        if line.strip().startswith("[PROGRESS]"):
            continue
        print(line, end="", flush=True)
    rc = proc.wait()

    if rc != 0:
        logger.error(f"[{SCRIPT_NAME}] '{SPLIT_SCRIPT_NAME}' terminato con codice {rc}.")
        return []

    clips_1080 = trova_clip_1080p(out_dir, tipo_slug)
    logger.info(f"[{SCRIPT_NAME}] Clip 1080P disponibili dopo il taglio: {len(clips_1080)}.")
    return clips_1080


def probe_video_streams(path: Path) -> dict:
    info = {
        "width": 0,
        "height": 0,
        "fps": 30.0,
        "nb_frames": 0,
        "duration": 0.0,
        "has_audio": False,
    }
    cmd = ["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height,r_frame_rate,nb_frames", "-of", "json", str(path)]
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
            rfr = str(st.get("r_frame_rate") or "30/1")
            if "/" in rfr:
                num_s, den_s = rfr.split("/", 1)
                try:
                    num_f, den_f = float(num_s), float(den_s)
                    if den_f > 0:
                        info["fps"] = num_f / den_f
                except ValueError:
                    pass
            else:
                try:
                    info["fps"] = max(1.0, float(rfr))
                except ValueError:
                    pass
            try:
                info["nb_frames"] = int(st.get("nb_frames") or 0)
            except (TypeError, ValueError):
                info["nb_frames"] = 0
        elif ctype == "audio":
            info["has_audio"] = True

    if info["nb_frames"] <= 0 and info["duration"] > 0 and info["fps"] > 0:
        info["nb_frames"] = int(round(info["duration"] * info["fps"]))

    return info


def compute_crop_box(center_x: float, frame_w: int, frame_h: int) -> tuple[int, int, int, int]:
    crop_h = frame_h
    crop_w = int(round(crop_h * ASPECT_RATIO))
    if crop_w > frame_w:
        crop_w = frame_w
        crop_h = int(round(crop_w / ASPECT_RATIO))
    crop_w = max(2, crop_w - (crop_w % 2))
    crop_h = max(2, crop_h - (crop_h % 2))

    half_w = crop_w / 2.0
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
) -> tuple[list[float], list, int, int, dict]:
    cap = cv2.VideoCapture(str(clip_path))
    if not cap.isOpened():
        raise RuntimeError(f"Impossibile aprire la clip '{clip_path.name}' con OpenCV.")

    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or fallback_w or 1920)
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 1080)
    default_cx = w / 2.0

    frames_cache: list = []
    raw_ball_centers: dict[int, float] = {}
    raw_person_centers: dict[int, float] = {}

    frame_idx = 0
    while True:
        ok, frame = cap.read()
        if not ok or frame is None:
            break

        frames_cache.append(frame)

        predict_kwargs = {
            "source": frame,
            "device": device_str,
            "conf": conf_thresh,
            "classes": [BALL_CLASS_ID, PERSON_CLASS_ID],
            "verbose": False,
        }
        if imgsz is not None:
            predict_kwargs["imgsz"] = imgsz

        results = model.predict(**predict_kwargs)
        best_ball_x: float | None = None
        best_ball_conf = -1.0
        person_xs: list[tuple[float, float]] = []

        if results:
            boxes = results[0].boxes
            if boxes is not None and len(boxes) > 0:
                xyxy_arr = boxes.xyxy.cpu().numpy()
                cls_arr = boxes.cls.cpu().numpy().astype(int)
                conf_arr = boxes.conf.cpu().numpy()

                for box, cls_id, c_val in zip(xyxy_arr, cls_arr, conf_arr):
                    x1_b, y1_b, x2_b, y2_b = float(box[0]), float(box[1]), float(box[2]), float(box[3])
                    cx_b = 0.5 * (x1_b + x2_b)
                    if cls_id == BALL_CLASS_ID and float(c_val) > best_ball_conf:
                        best_ball_conf = float(c_val)
                        best_ball_x = cx_b
                    elif cls_id == PERSON_CLASS_ID:
                        area_p = max(1.0, (x2_b - x1_b) * (y2_b - y1_b))
                        person_xs.append((cx_b, area_p))

        if best_ball_x is not None:
            raw_ball_centers[frame_idx] = best_ball_x
        elif person_xs:
            tot_area = sum(a for _, a in person_xs)
            raw_person_centers[frame_idx] = sum(x * a for x, a in person_xs) / tot_area

        frame_idx += 1

    cap.release()

    actual_frames = max(len(frames_cache), total_frames, 1)
    detected_frames = sorted(raw_ball_centers.keys())

    interpolated: dict[int, float] = dict(raw_ball_centers)
    for i in range(len(detected_frames) - 1):
        f_start = detected_frames[i]
        f_end = detected_frames[i + 1]
        dist = f_end - f_start
        if 1 < dist <= max(1, gap_frames):
            x_start = raw_ball_centers[f_start]
            x_end = raw_ball_centers[f_end]
            for f_mid in range(f_start + 1, f_end):
                ratio = (f_mid - f_start) / dist
                interpolated[f_mid] = x_start + ratio * (x_end - x_start)

    centers: list[float] = []
    for f_i in range(actual_frames):
        if f_i in interpolated:
            centers.append(interpolated[f_i])
        elif f_i in raw_person_centers:
            centers.append(raw_person_centers[f_i])
        elif centers:
            centers.append(centers[-1])
        else:
            centers.append(default_cx)

    stats = {
        "frames": actual_frames,
        "ball_detections": len(raw_ball_centers),
        "interpolated_frames": max(0, len(interpolated) - len(raw_ball_centers)),
        "person_fallback_frames": len(raw_person_centers),
    }
    logger.info(
        f"[{SCRIPT_NAME}] Tracking '{clip_path.name}' ({w}x{h}, {actual_frames}f): "
        f"palla={stats['ball_detections']}, interp={stats['interpolated_frames']}, persone={stats['person_fallback_frames']}"
    )
    return centers, frames_cache, w, h, stats


def smooth_centers(centers: list[float], alpha: float) -> list[float]:
    if not centers:
        return []
    a = max(0.05, min(1.0, float(alpha)))
    smoothed = [centers[0]]
    cur = centers[0]
    for val in centers[1:]:
        cur = a * val + (1.0 - a) * cur
        smoothed.append(cur)
    return smoothed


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
) -> tuple[bool, str]:
    if not frames_cache:
        return False, f"Nessun frame letto in memoria per '{clip_path.name}'."

    safe_fps = fps if fps and fps > 1.0 else 30.0
    raw_video_tmp = tmp_out_file.with_name(f"{tmp_out_file.stem}_raw.mp4")

    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(str(raw_video_tmp), fourcc, safe_fps, (TARGET_W, TARGET_H))
    if not writer.isOpened():
        return False, f"Impossibile inizializzare VideoWriter per '{raw_video_tmp.name}'."

    default_cx = frame_w / 2.0
    for idx, frame in enumerate(frames_cache):
        cx = centers[idx] if idx < len(centers) else (centers[-1] if centers else default_cx)
        x1, y1, cw, ch = compute_crop_box(cx, frame_w, frame_h)
        cropped = frame[y1 : y1 + ch, x1 : x1 + cw]
        if cropped.shape[1] != TARGET_W or cropped.shape[0] != TARGET_H:
            resized = cv2.resize(cropped, (TARGET_W, TARGET_H), interpolation=cv2.INTER_LANCZOS4)
        else:
            resized = cropped
        writer.write(resized)

    writer.release()

    if not raw_video_tmp.is_file() or raw_video_tmp.stat().st_size == 0:
        cleanup_temp_paths([raw_video_tmp], logger)
        return False, f"Rendering OpenCV vuoto per '{clip_path.name}'."

    cmd = ["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-i", str(raw_video_tmp)]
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

    cmd.extend(["-threads", str(max(1, threads)), "-movflags", "+faststart", str(tmp_out_file)])
    proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    cleanup_temp_paths([raw_video_tmp], logger)

    if proc.returncode != 0 or not tmp_out_file.is_file() or tmp_out_file.stat().st_size == 0:
        err_msg = proc.stderr.strip() or f"returncode={proc.returncode}"
        return False, f"Errore mux FFmpeg per '{clip_path.name}': {err_msg}"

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
    res = compute_system_resources(profile="reel")
    gpu_info = detect_gpu_and_encoder(args.device, logger=logger)

    fmt_slug = normalize_format(args.formato)
    tipo_slug = sanitize_slug(args.tipo)
    imgsz_val = parse_imgsz_arg(args.imgsz, fallback=DEFAULT_IMGSZ)

    logger.info(
        f"[{SCRIPT_NAME}] Avvio | base_dir='{base_dir}' | tipo='{args.tipo}' | formato='{fmt_slug}' | "
        f"model='{chosen_model}' | device='{gpu_info['primary_device']}' | conf={args.conf} | "
        f"alpha={args.alpha} | gap_frames={args.gap_frames} | imgsz={imgsz_val} | "
        f"before={args.before} | after={args.after} | auto={args.auto}"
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
    last_pct = -1

    def _process_clip(item: tuple[Path, Path, Path]) -> tuple[str, str]:
        clip_p, out_p, tmp_p = item
        frames_cache: list = []
        try:
            meta = probe_video_streams(clip_p)
            centers, frames_cache, det_w, det_h, _ = detect_centers_in_clip(
                clip_path=clip_p,
                model=model,
                device_str=gpu_info["primary_device"],
                conf_thresh=float(args.conf),
                imgsz=imgsz_val,
                gap_frames=int(args.gap_frames),
                fallback_w=meta["width"],
                logger=logger,
            )
            smoothed = smooth_centers(centers, float(args.alpha))
            ok_r, err_r = render_reel_clip(
                clip_path=clip_p,
                tmp_out_file=tmp_p,
                frames_cache=frames_cache,
                centers=smoothed,
                frame_w=det_w or meta["width"] or 1920,
                frame_h=det_h or meta["height"] or 1080,
                fps=meta["fps"],
                has_audio=meta["has_audio"],
                encoder=gpu_info["ff_encoder"],
                preset=res["preset"],
                threads=res["threads_per_worker"],
                logger=logger,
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
                    pct = int(round((bar.n / max(1, total_active)) * 100.0))
                    if pct != last_pct:
                        last_pct = pct
                        _emit_progress(pct)

    if errors:
        plain_err = f"[ERRORE] [{SCRIPT_NAME}] Errori su {len(errors)} clip (log: {log_file.name})."
        print(f"\n{plain_err}", file=sys.stderr)
        logger.error(plain_err)
        sys.exit(1)

    logger.info(f"[{SCRIPT_NAME}] Completato con successo ({len(active_clips)} clip REEL convertite).")


if __name__ == "__main__":
    main()