"""Clip Creator - Flask backend.

Three-mode pipeline that avoids re-encoding whenever possible:
  PASSTHROUGH      - copy the file untouched (no cut, no filters, fits target)
  STREAM_COPY_CUT  - lossless keyframe cut via -c copy (near-instant)
  FULL_ENCODE      - real re-encode, size-targeted, with auto resolution/encoder/
                     audio scaling and optional two-pass.

Background jobs with polling, concurrency cap, cancellation. Discord upload via
user token, Bearer, Bot, or webhook URL.
"""
from __future__ import annotations

import bisect
import contextlib
import hashlib
import json
import logging
import math
import os
import random
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from array import array
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

import gpu
from flask import (Flask, jsonify, render_template, request, send_file,
                   send_from_directory)
from werkzeug.utils import secure_filename

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("clip")

# When frozen by PyInstaller:
#   - bundled assets (templates/, static/) live in sys._MEIPASS (temp dir)
#   - user data (uploads/, output/, config.json, ffmpeg/) lives next to the .exe
# In dev mode both are the script dir.
FROZEN = getattr(sys, "frozen", False)
BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
PROGRAM_DIR = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent
# Everything the app writes lives here. CLIPCREATOR_DATA_DIR moves it elsewhere:
# the tests use that to stay out of the real uploads, clips and settings.
_DATA_OVERRIDE = os.environ.get("CLIPCREATOR_DATA_DIR", "").strip()
BASE_DIR = Path(_DATA_OVERRIDE).resolve() if _DATA_OVERRIDE else PROGRAM_DIR

APP_VERSION = "6.0.0"
# Filled by the optional one-shot GitHub Releases check (D1).
UPDATE_STATE: dict = {"latest": None, "url": None, "checked": 0.0, "error": None}

UPLOAD_DIR = BASE_DIR / "uploads"
OUTPUT_DIR = BASE_DIR / "output"
CONFIG_FILE = BASE_DIR / "config.json"
# Human names / captions for outputs, keyed by filename. A JSON sidecar keeps
# output/ itself free of dotfiles and stays trivially deletable.
OUTPUT_META_FILE = BASE_DIR / "output_meta.json"
# User-saved custom presets - a sidecar next to config.json (never shares the
# secrets-bearing config file).
CUSTOM_PRESETS_FILE = BASE_DIR / "custom_presets.json"
# Settings that must never live in a saved preset: credentials and machine-specific
# paths. Everything else goes through the same validation as config.json.
PRESET_EXCLUDED = ("hardware", "ffmpegPath", "discordToken", "discordWebhook",
                   "discordTokenPrefix", "discordChannelId", "recordingsDir")
# Validated-encoder cache - so the test encodes only run once per ffmpeg build.
ENCODER_CACHE_FILE = BASE_DIR / "encoder_cache.json"
# Thumbnail cache lives in the system temp dir - keeps output/ layout untouched.
THUMB_DIR = (BASE_DIR if _DATA_OVERRIDE else Path(tempfile.gettempdir())) / "clip_creator_thumbs"

for d in (UPLOAD_DIR, OUTPUT_DIR, THUMB_DIR):
    d.mkdir(parents=True, exist_ok=True)

# Fixed export caps. Legacy tier identifiers are retained in saved settings.
DISCORD_TIERS = {"free": 20, "basic": 50, "nitro": 500}

DEFAULT_CONFIG = {
    "ffmpegPath": "ffmpeg/bin",
    "hardware": "auto",                # auto | cpu | nvidia | amd | intel
    "codec": "av1",                    # auto | h264 | hevc | av1
    "container": "mp4",                # mp4 | mkv | webm
    "targetSizeMb": 20,                # 0 = no size cap (CRF/CQ quality mode)
    "vibrance": 1.0,
    "stretch": False,
    "discordMode": "webhook",          # webhook | token
    "discordToken": "",
    "discordTokenPrefix": "",          # "" | "Bearer" | "Bot"
    "discordChannelId": "",
    "discordWebhook": "",
    # --- smart pipeline (new) ---
    "frameAccurateCut": False,         # true forces FULL_ENCODE for exact cuts
    "frameAccurateCutMode": "auto",    # auto | always | never - see decide_mode()
    "outputHeight": "source",          # auto | source | 1440 | 1080 | 720 | 540 | 480
    "encoderQualityMode": "auto",      # auto | hardware_always | software_always
    "encodeSpeed": "quality",          # quality | balanced | fast - encoder preset
    "audioBitrateMode": "auto",        # "auto" or a numeric kbps value
    "audioCodec": "aac",               # aac | opus
    "twoPass": True,                   # applies only when targetSizeMb > 0
    "tenBit": False,                   # 10-bit output for hevc/av1
    "maxConcurrentJobs": 2,
    "lowBitrateDenoise": True,         # mild denoise when video_kbps < 1500
    "discordTier": "free",             # custom | free | basic | nitro
    "autoRetryOnDiscordReject": False,
    # --- phase 2 ---
    "hwaccelDecode": True,             # -hwaccel auto for FULL_ENCODE input
    "fpsMode": "auto",                 # auto | source | 60 | 48 | 30 | custom
    "fpsCustom": 48,                   # manual fps target when fpsMode=custom
    "hdrToneMap": True,                # tone-map HDR->SDR when needed
    "normalizeAudio": True,            # EBU R128 loudness normalization
    "denoiseStrength": "light",        # light | medium | strong
    "crfMaxrateMultiplier": 2.0,       # maxrate ceiling multiplier for CRF mode
    # --- phase 3 ---
    "doneAction": "process",           # DONE button default: process | process_send
    # --- phase 4 ---
    "volumeBoost": "none",             # none | low | medium | high | numeric dB
    "cleanupDays": 14,                 # delete uploads/output older than N days (0=never)
    # --- phase 5 / plan rewrite ---
    "retainUploadsDays": 2,            # uploads live this long after use (0 = manual only)
    "updateCheck": True,               # check GitHub Releases once on startup (opt-out)
    # --- v6 ---
    "recordingsDir": "",               # library folder ("" = the Windows Videos folder)
    "audioTracks": "first",            # first | all (mixed) | 1..8 - for multi-track recordings
}

app = Flask(__name__,
            static_folder=str(BUNDLE_DIR / "static"),
            template_folder=str(BUNDLE_DIR / "templates"))
app.config["MAX_CONTENT_LENGTH"] = 4 * 1024 * 1024 * 1024  # 4 GB upload cap

# Per-process secret injected into index.html. Mutating API calls must echo it
# in X-Api-Token: a page on another origin cannot read the token, so even a
# DNS-rebinding read of the UI is not enough to drive the API.
API_TOKEN = secrets.token_urlsafe(24)
_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _origin_allowed() -> bool:
    """Allow only same-origin (or origin-less, e.g. curl) mutating requests.
    The *origin* host must itself be a loopback name - never just the request's
    own Host header, which an attacker can forge."""
    origin = request.headers.get("Origin")
    if not origin:
        return True
    try:
        scheme, rest = origin.split("://", 1)
    except ValueError:
        return False
    scheme = scheme.lower()
    if scheme not in ("http", "https"):
        return False
    host, _, port = rest.rstrip("/").partition(":")
    host = host.lower()
    if host not in _LOCAL_HOSTS:
        return False
    req_host, _, req_port = request.host.partition(":")
    req_host = req_host.lower()
    if host != req_host:
        # 127.0.0.1 and localhost are the same machine; nothing else is.
        if {host, req_host} != {"127.0.0.1", "localhost"}:
            return False
    want_port = port or ("443" if scheme == "https" else "80")
    have_port = req_port or ("443" if request.scheme == "https" else "80")
    return want_port == have_port


@app.before_request
def _guard_api_requests():
    """B-SEC1: local-origin + API-token hardening for every mutating API call.
    GETs stay open (they only read local files), which keeps <img>/<video>
    tags working without headers."""
    if not request.path.startswith("/api/"):
        return None
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return None
    if not _origin_allowed():
        return jsonify({"error": "cross-origin request rejected"}), 403
    if app.config.get("TESTING"):
        return None
    supplied = request.headers.get("X-Api-Token", "")
    if not secrets.compare_digest(supplied, API_TOKEN):
        return jsonify({"error": "missing or invalid API token"}), 403
    return None


@app.after_request
def _security_headers(resp):
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "no-referrer")
    return resp

MB = 1_000_000
VIDEO_FLOOR_KBPS = 150
# AV1 NVENC: clips up to this long never encode twice; longer ones aim to use
# the whole size budget and may need a second pass.
LONG_CLIP_S = 60


# ---------- atomic sidecar writes ----------
def _atomic_write_text(path: Path, text: str) -> None:
    """Write `text` to `path` atomically: a crash/power loss leaves either the
    old or the new file, never a truncated one. Best-effort fsync; a read-only
    directory degrades to a warning instead of raising into a request."""
    tmp = path.with_name(path.name + ".tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            with contextlib.suppress(OSError):
                os.fsync(f.fileno())
        os.replace(tmp, path)
    except OSError as e:
        log.warning("could not write %s: %s", path.name, e)
        with contextlib.suppress(OSError):
            tmp.unlink(missing_ok=True)


# ---------- config ----------
def migrate_config(old_cfg: dict) -> tuple[dict, int]:
    """Deep-merge an existing config over DEFAULT_CONFIG. Preserves user values,
    fills any missing keys with defaults. Returns (merged, n_new) where n_new is
    the count of keys that were absent and had to be defaulted. Key renames go
    in the marked block below as the schema evolves."""
    merged = DEFAULT_CONFIG.copy()
    n_new = 0
    for key in DEFAULT_CONFIG:
        if key in old_cfg:
            merged[key] = old_cfg[key]
        else:
            n_new += 1

    # --- schema migrations (old key -> new key / normalized value) ---
    # C2c: the old boolean cut-precision switch becomes a three-state policy.
    # Only configs that predate the policy key are remapped - a config already
    # carrying `frameAccurateCutMode` is left alone.
    if "frameAccurateCutMode" not in old_cfg and "frameAccurateCut" in old_cfg:
        merged["frameAccurateCutMode"] = "always" if old_cfg["frameAccurateCut"] else "never"

    return merged, n_new


def load_output_meta() -> dict:
    """{filename: {display_name, caption}}; unreadable/malformed loads empty."""
    try:
        with open(OUTPUT_META_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return {str(k): v for k, v in data.items() if isinstance(v, dict)}
    except FileNotFoundError:
        pass
    except Exception as e:
        log.warning("output metadata read failed: %s", e)
    return {}


def save_output_meta(meta: dict) -> None:
    _atomic_write_text(OUTPUT_META_FILE, json.dumps(meta, indent=2))


def load_config() -> dict:
    """Merge config.json over DEFAULT_CONFIG - existing keys preserved, new keys
    take defaults, so old config files load cleanly."""
    if CONFIG_FILE.exists():
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                merged, _ = migrate_config(json.load(f))
                # The legacy boolean is superseded by frameAccurateCutMode for
                # global settings; the bool survives only as a per-clip flag
                # (the editor's "Make exact" button).
                merged["frameAccurateCut"] = False
                return merged
        except Exception as e:
            log.warning("config read failed: %s", e)
    cfg = DEFAULT_CONFIG.copy()
    cfg["frameAccurateCut"] = False
    return cfg


def save_config(cfg: dict) -> None:
    _atomic_write_text(CONFIG_FILE, json.dumps(cfg, indent=2))


def load_custom_presets() -> dict:
    """{name: {key: value}}. Anything unreadable or malformed loads as empty."""
    try:
        with open(CUSTOM_PRESETS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return {str(k): v for k, v in data.items() if isinstance(v, dict)}
    except Exception as e:
        log.warning("custom presets read failed: %s", e)
    return {}


def save_custom_presets(presets: dict) -> None:
    _atomic_write_text(CUSTOM_PRESETS_FILE, json.dumps(presets, indent=2))


def migrate_config_file() -> None:
    """On startup, rewrite config.json with any new keys filled in so the user
    sees and can hand-edit every available option."""
    if not CONFIG_FILE.exists():
        save_config(DEFAULT_CONFIG.copy())
        log.info("Config created with defaults")
        return
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            old = json.load(f)
    except Exception as e:
        log.warning("config migration skipped: %s", e)
        return
    merged, n_new = migrate_config(old)
    if n_new:
        save_config(merged)
        log.info("Config migrated: added %d new keys with defaults", n_new)


# ---------- ffmpeg helpers ----------
_WARNED_FFMPEG_DIRS: set[str] = set()


def get_bins() -> tuple[str, str]:
    # ffmpeg must exist to do anything. Prefer the configured folder when it
    # actually contains a usable binary; otherwise fall back to PATH ("",
    # a missing folder, or a stale entry from an older config should never
    # silently disable every encoder with no explanation).
    p = load_config().get("ffmpegPath", "") or ""
    ff_exe = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    probe_exe = "ffprobe.exe" if os.name == "nt" else "ffprobe"
    if p:
        if not os.path.isabs(p):
            p = str(PROGRAM_DIR / p)
        fdir = Path(p)
        if (fdir / ff_exe).is_file() and (fdir / probe_exe).is_file():
            return str(fdir / ff_exe), str(fdir / probe_exe)
        if str(fdir) not in _WARNED_FFMPEG_DIRS:    # get_bins runs on every request
            _WARNED_FFMPEG_DIRS.add(str(fdir))
            log.warning("configured folder %s lacks ffmpeg or ffprobe - using PATH", fdir)
    return "ffmpeg", "ffprobe"


def normalize_codec(name: str) -> str:
    """Map ffprobe codec_name to our codec family."""
    n = (name or "").lower()
    if n in ("h264", "avc", "avc1"):
        return "h264"
    if n in ("hevc", "h265"):
        return "hevc"
    if n == "av1":
        return "av1"
    return n


# Probe cache - keyed by (filename, mtime, size). Invalidated automatically when
# any of those change. No eviction needed: one entry per uploaded file.
_PROBE_CACHE: dict[tuple, dict] = {}
_PROBE_LOCK = threading.Lock()


def probe_video(path: Path) -> dict:
    st = path.stat()
    key = (path.resolve(), st.st_mtime_ns, st.st_size)
    with _PROBE_LOCK:
        cached = _PROBE_CACHE.get(key)
    if cached:
        return cached

    _, ffprobe = get_bins()
    cmd = [ffprobe, "-v", "quiet", "-print_format", "json",
           "-show_format", "-show_streams", str(path)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"ffprobe failed: {r.stderr}")
    data = json.loads(r.stdout)
    fmt = data.get("format", {})
    streams = data.get("streams", [])
    vstream = next((s for s in streams if s["codec_type"] == "video"
                    and not s.get("disposition", {}).get("attached_pic")), None)
    astreams = [s for s in streams if s["codec_type"] == "audio"]
    astream = astreams[0] if astreams else None
    if not vstream:
        raise RuntimeError("no video stream")

    duration = float(fmt.get("duration", 0) or 0)
    if not math.isfinite(duration) or duration <= 0:
        raise RuntimeError("video has no usable duration")
    size = int(fmt.get("size", 0) or 0)

    # total bitrate (kbps): container value, or estimated from size/duration
    total_kbps = 0.0
    if fmt.get("bit_rate"):
        total_kbps = float(fmt["bit_rate"]) / 1000
    elif duration > 0:
        total_kbps = (size * 8) / duration / 1000

    a_kbps = 0.0
    if astream and astream.get("bit_rate"):
        a_kbps = float(astream["bit_rate"]) / 1000
    elif astream:
        a_kbps = 128.0  # rough guess when the stream omits a bitrate

    if vstream.get("bit_rate"):
        v_kbps = float(vstream["bit_rate"]) / 1000
    else:
        v_kbps = max(0.0, total_kbps - a_kbps)

    # frame rate from r_frame_rate ("60/1")
    fps = 30.0
    rfr = vstream.get("r_frame_rate", "30/1")
    try:
        num, den = rfr.split("/")
        fps = float(num) / float(den) if float(den) else 30.0
    except Exception:
        pass

    # HDR detection - PQ (smpte2084) / HLG (arib-std-b67) transfer, or BT.2020.
    color_transfer = (vstream.get("color_transfer") or "").lower()
    color_space = (vstream.get("color_space") or "").lower()
    is_hdr = (color_transfer in ("smpte2084", "arib-std-b67")
              or color_space in ("bt2020nc", "bt2020c"))

    sw = int(vstream.get("width", 0))
    sh = int(vstream.get("height", 0))
    sar = 1.0
    try:
        num, den = (vstream.get("sample_aspect_ratio") or "1:1").split(":")
        sar = int(num) / int(den) or 1.0
    except (ValueError, ZeroDivisionError):
        pass
    rotation = next((s["rotation"] for s in vstream.get("side_data_list", [])
                     if "rotation" in s), 0)
    if abs(rotation) % 180 == 90:
        sw, sh = sh, sw
        sar = 1 / sar
    aspect = (sw * sar / sh) if sh else (16 / 9)
    suggest_stretch = abs(aspect - 16 / 9) > 0.05

    info = {
        "duration": duration,
        "width": sw,
        "height": sh,
        "suggest_stretch": suggest_stretch,
        "display_aspect": aspect,
        "size": size,
        "codec": vstream.get("codec_name", ""),
        "vbitrate": v_kbps,                       # kbps
        "abitrate": a_kbps,                       # kbps
        "total_bitrate": total_kbps or (v_kbps + a_kbps),
        "fps": fps,
        "ten_bit": (int(vstream.get("bits_per_raw_sample") or 0) >= 10
                    if str(vstream.get("bits_per_raw_sample", "")).isdigit()
                    else bool(re.search(r"p0?10|p12", vstream.get("pix_fmt", "")))),
        "has_audio": astream is not None,
        "acodec": astream.get("codec_name", "") if astream else "",
        "channels": int(astream.get("channels") or 2) if astream else 0,
        # OBS and ShadowPlay can record game, mic and chat as separate tracks
        "audio_tracks": [{
            "title": str((a.get("tags") or {}).get("title")
                         or (a.get("tags") or {}).get("handler_name") or ""),
            "codec": a.get("codec_name", ""),
            "channels": int(a.get("channels") or 2),
        } for a in astreams],
        "pix_fmt": vstream.get("pix_fmt", ""),
        "rotation": rotation,
        "is_hdr": is_hdr,
        "color_transfer": color_transfer,
    }
    # black-bar detection is deferred (lazy): cropdetect costs ~2s and is only
    # needed when stretch is actually enabled. ensure_crop() fills these on
    # demand from the FULL_ENCODE path. See ensure_crop().
    info["detected_crop"] = None
    info["crop_checked"] = False
    # keyframe map is deferred too - filled the first time a cut is predicted or
    # processed, never on upload. See keyframe_offset().
    info["keyframes"] = None
    info["keyframes_checked"] = False
    with _PROBE_LOCK:
        _PROBE_CACHE[key] = info
    return info


# Keyframe timestamps per (path, mtime, size) - filled lazily, never at upload
# time, so an upload response never waits on a packet scan.
_KEYFRAME_CACHE: dict[tuple, list[float]] = {}
_KEYFRAME_LOCK = threading.Lock()
KEYFRAME_CACHE_CAP = 20_000


def probe_keyframes(path: Path) -> list[float]:
    """Timestamps (seconds) of the video stream's keyframes, without decoding.

    `ffprobe -show_packets` reads packet headers only, so this is cheap even for
    long recordings. Any failure (exotic container, missing ffprobe, corrupt
    file) degrades to an empty list - callers must never raise on this.
    """
    try:
        st = path.stat()
    except OSError:
        return []
    key = (path.resolve(), st.st_mtime_ns, st.st_size)
    with _KEYFRAME_LOCK:
        cached = _KEYFRAME_CACHE.get(key)
    if cached is not None:
        return cached
    _, ffprobe = get_bins()
    try:
        r = subprocess.run(
            [ffprobe, "-v", "error", "-select_streams", "v:0", "-show_packets",
             "-show_entries", "packet=pts_time,flags", "-of", "csv=p=0", str(path)],
            capture_output=True, text=True, timeout=120)
    except Exception as e:
        log.warning("keyframe probe failed for %s: %s", path.name, e)
        return []
    if r.returncode != 0:
        return []
    out: list[float] = []
    for line in (r.stdout or "").splitlines():
        parts = line.split(",")
        if len(parts) < 2:
            continue
        t, flags = parts[0].strip(), parts[-1].strip()
        if "K" not in flags:
            continue
        try:
            out.append(float(t))
        except ValueError:
            pass
    out.sort()
    if len(out) > KEYFRAME_CACHE_CAP:
        # keep a uniform sample plus the exact head/tail - offsets stay accurate
        # near the ends, and a 20k-entry list is still tiny in memory.
        step = math.ceil(len(out) / KEYFRAME_CACHE_CAP)
        out = out[::step]
    with _KEYFRAME_LOCK:
        _KEYFRAME_CACHE[key] = out
    return out


_LOCAL_KEYFRAMES: dict[tuple, float] = {}


def probe_previous_keyframe(path: Path, start: float) -> float | None:
    """The keyframe at or before `start`, found by seeking there and reading one
    packet - about 0.1 s however long the file is, where the full map reads all
    of it. None means "unsure": the caller then uses the full map."""
    try:
        st = path.stat()
    except OSError:
        return None
    key = (path.resolve(), st.st_mtime_ns, st.st_size, round(start, 3))
    with _KEYFRAME_LOCK:
        if key in _LOCAL_KEYFRAMES:
            return _LOCAL_KEYFRAMES[key]
    _, ffprobe = get_bins()
    try:
        r = subprocess.run(
            [ffprobe, "-v", "error", "-select_streams", "v:0",
             "-read_intervals", f"{start:.3f}%+#1",
             "-show_entries", "packet=pts_time,flags", "-of", "csv=p=0", str(path)],
            capture_output=True, text=True, timeout=20)
        t, flags = (r.stdout or "").strip().splitlines()[0].split(",")[:2]
        found = float(t)
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None
    if "K" not in flags or found > start + 1e-6:
        return None
    with _KEYFRAME_LOCK:
        if len(_LOCAL_KEYFRAMES) > 500:
            _LOCAL_KEYFRAMES.clear()
        _LOCAL_KEYFRAMES[key] = found
    return found


def keyframe_offset(path: Path, start: float, info: dict | None = None) -> float:
    """How much earlier than `start` the nearest preceding keyframe sits, in
    seconds. 0.0 when unknown or when the requested start is itself a keyframe."""
    if start <= 0:
        return 0.0
    frames = None
    if info is not None:
        frames = info.get("keyframes")
        if frames is None:
            previous = probe_previous_keyframe(path, start)
            if previous is not None:
                return max(0.0, start - previous)
            frames = probe_keyframes(path)
            with contextlib.suppress(Exception):
                info["keyframes"] = frames
                info["keyframes_checked"] = True
    else:
        frames = probe_keyframes(path)
    if not frames:
        return 0.0
    i = bisect.bisect_right(frames, start + 1e-6) - 1
    if i < 0:
        return 0.0
    return max(0.0, start - frames[i])


def detect_crop(path: Path, duration: float) -> tuple[int, int, int, int] | None:
    """Sample 2 s at the clip midpoint and report ffmpeg's suggested crop, or
    None if cropdetect produced nothing usable. The caller decides whether the
    crop is significant enough (>8 px from source) to actually apply."""
    ffmpeg, _ = get_bins()
    midpoint = max(0.0, duration / 2 - 1.0)
    cmd = [ffmpeg, "-hide_banner", "-ss", f"{midpoint:.3f}", "-i", str(path),
           "-t", "2", "-map", "0:V:0", "-vf", "cropdetect=24:2:0",
           "-an", "-f", "null", "-"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    except Exception:
        return None
    crop = None
    for line in r.stderr.split("\n"):
        if "crop=" in line:
            crop = line.split("crop=")[-1].split(" ")[0].strip()
    if not crop:
        return None
    try:
        w, h, x, y = map(int, crop.split(":"))
    except ValueError:
        return None
    return w, h, x, y


def ensure_crop(path: Path, info: dict) -> None:
    """Lazily run black-bar detection and store the result on `info`. Called from
    the FULL_ENCODE path only when stretch is enabled, so the ~2s cropdetect
    cost is never paid on a plain upload. `info` is the cached probe dict, so
    the result persists for the process lifetime; the crop_checked flag stops
    a clip with genuinely no bars from being re-probed on every encode."""
    if info.get("crop_checked"):
        return
    try:
        info["detected_crop"] = detect_crop(path, info.get("duration", 0.0))
    except Exception:
        info["detected_crop"] = None
    info["crop_checked"] = True


# Vendor -> the encoders that select its family. Used by resolve_hardware()
# to pick a concrete vendor when the configured hardware is "auto".
_HW_FAMILY_ENCODERS = {
    "nvidia": ["h264_nvenc", "hevc_nvenc", "av1_nvenc"],
    "amd": ["h264_amf", "hevc_amf", "av1_amf"],
    "intel": ["h264_qsv", "hevc_qsv", "av1_qsv"],
}


def resolve_hardware(hw: str | None, codec: str | None = None) -> str:
    """Turn the configured hardware preference ("auto" or a vendor) into a
    concrete vendor. Auto prefers whichever family this machine actually
    validated as usable - the startup probe fills AVAILABLE_ENCODERS. When
    nothing is validated (e.g. tests), fall back to CPU - never assume a GPU
    encoder works without evidence."""
    if hw and hw != "auto":
        return hw
    for fam, encoders in _HW_FAMILY_ENCODERS.items():
        if codec:
            encoders = [encoder_for(codec, fam)]
        if any(AVAILABLE_ENCODERS.get(e) for e in encoders):
            return fam
    return "cpu"


def encoder_for(codec: str, hardware: str) -> str:
    table = {
        "nvidia": {"h264": "h264_nvenc", "hevc": "hevc_nvenc", "av1": "av1_nvenc"},
        "amd":    {"h264": "h264_amf",   "hevc": "hevc_amf",   "av1": "av1_amf"},
        "intel":  {"h264": "h264_qsv",   "hevc": "hevc_qsv",   "av1": "av1_qsv"},
        "cpu":    {"h264": "libx264",    "hevc": "libx265",    "av1": "libsvtav1"},
    }
    return table.get(hardware, table["cpu"]).get(codec, "libx264")


# Encoders this ffmpeg build supports AND that actually produce usable output
# on this machine - validated once at startup, cached in encoder_cache.json.
AVAILABLE_ENCODERS: dict[str, bool] = {}
# O2: the expensive test encodes run in a background thread. `pending` means the
# server is already serving requests and verify_encoder() trusts the configured
# encoder until the probe reports back.
ENCODER_PROBE_STATE: dict = {"status": "pending", "error": None}
_ENCODER_PROBE_LOCK = threading.Lock()
_ENCODER_PROBED = threading.Event()
CPU_ENCODERS = ["libsvtav1", "libx265", "libx264"]
_CPU_CODEC = {"libsvtav1": "av1", "libx265": "hevc", "libx264": "h264"}
HW_ENCODERS = ["hevc_amf", "h264_amf", "av1_amf", "hevc_nvenc", "h264_nvenc",
               "av1_nvenc", "hevc_qsv", "h264_qsv", "av1_qsv"]
CPU_FALLBACK = {
    "hevc_amf": "libx265", "h264_amf": "libx264", "av1_amf": "libsvtav1",
    "hevc_nvenc": "libx265", "h264_nvenc": "libx264", "av1_nvenc": "libsvtav1",
    "hevc_qsv": "libx265", "h264_qsv": "libx264", "av1_qsv": "libsvtav1",
}
# Encoders assumed to take 10-bit before the probe has run. AMF is left out
# because support depends on the card; see supports_ten_bit().
TEN_BIT_ENCODERS = {"libx265", "libsvtav1", "hevc_nvenc", "av1_nvenc",
                    "hevc_qsv", "av1_qsv"}


# What the startup probe learned about each GPU encoder, beyond "it works":
#   ten_bit    encoder -> takes 10-bit input
#   enhanced   encoder -> opens with the quality tuning in bitrate_mode_args()
#   uhq        encoder -> supports NVENC's UHQ tune
#   zero_copy  vendor  -> decode, scale and encode all stay on the GPU
# A missing entry means "not probed": the static defaults apply and the retry
# ladder in process_clip() covers a wrong guess.
HW_FEATURES: dict[str, dict[str, bool]] = {
    "ten_bit": {}, "enhanced": {}, "uhq": {}, "zero_copy": {}}
GPUS: list[dict] = []


def supports_ten_bit(encoder: str) -> bool:
    return HW_FEATURES["ten_bit"].get(encoder, encoder in TEN_BIT_ENCODERS)


CODEC_NAMES = {"h264": "H.264", "hevc": "HEVC", "av1": "AV1"}


def encoder_listed(encoder: str) -> bool:
    """False only when the probe found this encoder missing or broken. With no
    result at all (not probed yet, or the probe failed) nothing is ruled out."""
    return AVAILABLE_ENCODERS.get(encoder, True) or not any(AVAILABLE_ENCODERS.values())


def codec_usable(codec: str) -> bool:
    """Whether anything here can encode it. Smaller FFmpeg builds ("essentials")
    leave out SVT-AV1, so without an AV1-capable GPU nothing can."""
    return (encoder_listed(encoder_for(codec, "cpu"))
            or any(AVAILABLE_ENCODERS.get(encoder_for(codec, v)) for v in gpu.VENDORS))


def missing_codec_note(opts: dict, codec: str) -> str | None:
    """Why the codec is not the one asked for, or why the encode cannot run."""
    asked = opts.get("codec", "h264")
    if not codec_usable(codec):
        name = CODEC_NAMES[codec]
        where = (f", and WebM needs {name}. Pick MP4 or MKV, or install"
                 if opts.get("container") == "webm" else ". Install")
        return f"This FFmpeg can't encode {name} on this PC{where} the full FFmpeg build."
    if asked not in ("auto", codec):
        return (f"This FFmpeg can't encode {CODEC_NAMES[asked]} on this PC, so this clip "
                f"uses {CODEC_NAMES[codec]}. The full FFmpeg build adds {CODEC_NAMES[asked]}.")
    return None


def resolve_codec(opts: dict) -> str:
    """The codec a re-encode produces: the one asked for, or the best one this
    machine can encode when it is "auto" or cannot be encoded here."""
    codec = opts.get("codec", "h264")
    if codec != "auto" and (opts.get("container") == "webm" or codec_usable(codec)):
        return codec
    if opts.get("container") == "webm":
        return "av1"
    hardware = opts.get("hardware", "auto")
    if hardware != "cpu" and opts.get("encoderQualityMode") != "software_always":
        for candidate in ("av1", "hevc", "h264"):
            vendor = resolve_hardware(hardware, candidate)
            if vendor != "cpu" and AVAILABLE_ENCODERS.get(encoder_for(candidate, vendor)):
                return candidate
    for candidate in ("av1", "hevc", "h264"):
        if AVAILABLE_ENCODERS.get(encoder_for(candidate, "cpu"), not AVAILABLE_ENCODERS):
            return candidate
    return "h264"


def _ffmpeg_fingerprint(ffmpeg: str) -> str:
    # ffmpeg may be a bare command name (PATH lookup) - resolve it so the
    # encoder-validation cache can't be reused across different binaries.
    resolved = shutil.which(ffmpeg) or ffmpeg
    try:
        st = os.stat(resolved)
        return f"{resolved}:{st.st_size}:{int(st.st_mtime)}"
    except OSError:
        return ffmpeg


_TEST_SOURCE = "testsrc2=s=640x480:r=30:d=1"


def _looks_like_source(ffmpeg: str, out: Path, reference: list[str],
                       ref_filter: str = "null", min_db: float = 22.0) -> bool:
    """Decode `out`, require zero decode errors, and compare the picture with
    the reference. A bad driver can write a stream that decodes cleanly yet
    shows green or scrambled frames - only looking at the picture catches it."""
    r = subprocess.run(
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-i", str(out), *reference,
         "-lavfi", f"[0:v]format=yuv420p[a];[1:v]{ref_filter},format=yuv420p[b];"
                   "[a][b]psnr=stats_file=-", "-f", "null", "-"],
        capture_output=True, text=True, timeout=45)
    if r.returncode != 0 or (r.stderr or "").strip():
        return False
    values = [99.0 if v == "inf" else float(v)
              for v in re.findall(r"psnr_avg:(inf|[\d.]+)", r.stdout or "")]
    return bool(values) and sum(values) / len(values) >= min_db


def _encodes(ffmpeg: str, enc: str, extra: list[str]) -> bool:
    """Whether `enc` opens with `extra` and its output matches the source."""
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=THUMB_DIR, prefix=f"_enctest_{enc}_",
                                         suffix=".mp4", delete=False) as f:
            tmp = Path(f.name)
        r = subprocess.run(
            [ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
             "-f", "lavfi", "-i", _TEST_SOURCE, "-c:v", enc, *extra,
             "-b:v", "6M", "-frames:v", "24", str(tmp)],
            capture_output=True, text=True, timeout=45)
        return (r.returncode == 0 and tmp.stat().st_size >= 512
                and _looks_like_source(ffmpeg, tmp, ["-f", "lavfi", "-i", _TEST_SOURCE]))
    except Exception:
        return False
    finally:
        if tmp:
            with contextlib.suppress(OSError):
                tmp.unlink(missing_ok=True)


def _test_hw_encoder(ffmpeg: str, enc: str) -> bool:
    """Encode a few synthetic frames, decode them back and compare. Catches the
    common trap where an encoder is listed by `ffmpeg -encoders` but the GPU
    silicon can't do it - e.g. av1_amf on a pre-RDNA3 AMD GPU, which encodes to
    visible garbage."""
    return _encodes(ffmpeg, enc, ["-pix_fmt", "yuv420p" if not enc.endswith("_qsv")
                                  else "nv12"])


def _test_zero_copy(ffmpeg: str, vendor: str, enc: str, ten_bit: bool) -> bool:
    """Run the whole GPU-resident chain (decode, resize, encode) on a tiny H.264
    file and compare the picture with a CPU resize of the same frames."""
    src = out = None
    try:
        with tempfile.NamedTemporaryFile(dir=THUMB_DIR, prefix=f"_zc_{vendor}_",
                                         suffix=".mp4", delete=False) as f:
            src = Path(f.name)
        out = src.with_name(src.stem + "_out.mp4")
        subprocess.run(
            [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
             "-i", "testsrc2=s=1280x720:r=30:d=1", "-c:v", "libx264",
             "-preset", "ultrafast", "-crf", "12", "-pix_fmt", "yuv420p", str(src)],
            capture_output=True, timeout=45, check=True)
        subprocess.run(
            [ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
             *gpu.pipeline_input_args(vendor), "-i", str(src),
             "-vf", gpu.scale_filter(vendor, 640, 360, ten_bit),
             "-c:v", enc, "-b:v", "6M", "-an", str(out)],
            capture_output=True, timeout=45, check=True)
        return _looks_like_source(ffmpeg, out, ["-i", str(src)],
                                  "scale=640:360:flags=lanczos")
    except Exception:
        return False
    finally:
        for p in (src, out):
            if p:
                with contextlib.suppress(OSError):
                    p.unlink(missing_ok=True)


def _probe_vendor(ffmpeg: str, vendor: str, listed: set[str]) -> dict:
    """Every hardware fact about one vendor, worked out by really encoding."""
    found: dict = {"encoders": {}, "ten_bit": {}, "enhanced": {}, "uhq": {},
                   "zero_copy": {}}
    for enc in (e for e in HW_ENCODERS if gpu.encoder_vendor(e) == vendor):
        ok = enc in listed and _test_hw_encoder(ffmpeg, enc)
        found["encoders"][enc] = ok
        if not ok:
            continue
        ten = not enc.startswith("h264") and _encodes(ffmpeg, enc, ["-pix_fmt", "p010le"])
        found["ten_bit"][enc] = ten
        pix = ["-pix_fmt", "p010le" if ten else "nv12"]
        if enc == "av1_nvenc":
            found["uhq"][enc] = _encodes(ffmpeg, enc, ["-preset", "p7", "-tune", "uhq",
                                                       "-rc", "vbr", *pix])
        tuned = bitrate_mode_args(enc, "balanced")
        found["enhanced"][enc] = _encodes(ffmpeg, enc, tuned + pix)
    # av1_amf is excluded from GPU decoding entirely - see do_encode()
    usable = [e for e, ok in found["encoders"].items() if ok and e != "av1_amf"]
    if usable:
        enc = next((e for e in usable if e.startswith("hevc")), usable[0])
        found["zero_copy"][vendor] = _test_zero_copy(
            ffmpeg, vendor, enc, found["ten_bit"].get(enc, False))
    return found


def probe_encoders(force: bool = False) -> dict[str, bool]:
    """Determine which encoders are usable on this machine. CPU encoders are
    trusted from the `ffmpeg -encoders` list; hardware encoders are validated
    with real test encodes, one thread per vendor. Results are cached until the
    FFmpeg build, the graphics card or its driver changes."""
    ffmpeg, _ = get_bins()
    listed: set[str] = set()
    try:
        r = subprocess.run([ffmpeg, "-hide_banner", "-encoders"],
                           capture_output=True, text=True, timeout=15)
        listed = set((r.stdout or "").split()) & set(CPU_ENCODERS + HW_ENCODERS)
    except Exception as e:
        log.warning("encoder list probe failed: %s", e)

    GPUS[:] = gpu.list_gpus()
    fp = f"v3:{_ffmpeg_fingerprint(ffmpeg)}:{gpu.fingerprint(GPUS)}"
    found: dict = {}
    if not force:
        try:
            blob = json.loads(ENCODER_CACHE_FILE.read_text(encoding="utf-8"))
            if blob.get("fingerprint") == fp and isinstance(blob.get("encoders"), dict):
                found = blob
        except (OSError, ValueError, AttributeError):
            pass
    if not found:
        log.info("validating hardware encoders (one-time per FFmpeg/GPU driver)")
        found = {"fingerprint": fp, "encoders": {}, "ten_bit": {}, "enhanced": {},
                 "uhq": {}, "zero_copy": {}}
        if listed:
            with ThreadPoolExecutor(len(gpu.VENDORS)) as pool:
                for part in pool.map(lambda v: _probe_vendor(ffmpeg, v, listed), gpu.VENDORS):
                    for key, values in part.items():
                        found[key].update(values)
            _atomic_write_text(ENCODER_CACHE_FILE, json.dumps(found, indent=2))
    for key, store in HW_FEATURES.items():
        store.clear()
        store.update({k: bool(v) for k, v in (found.get(key) or {}).items()})

    result = {n: (n in listed) for n in CPU_ENCODERS}
    result.update({n: n in listed and bool(found["encoders"].get(n)) for n in HW_ENCODERS})
    log.info("graphics: %s", ", ".join(g["name"] for g in GPUS) or "none detected")
    log.info("usable encoders: %s",
             ", ".join(n for n, ok in result.items() if ok) or "none")
    return result


def ensure_encoders_probed(force: bool = False) -> dict[str, bool]:
    """Run probe_encoders() once (thread-safe, idempotent). Called from a
    background thread at startup so the first HTTP request never waits on up to
    nine sequential test encodes."""
    if _ENCODER_PROBED.is_set() and not force:
        return AVAILABLE_ENCODERS
    with _ENCODER_PROBE_LOCK:
        if _ENCODER_PROBED.is_set() and not force:
            return AVAILABLE_ENCODERS
        try:
            result = probe_encoders(force)
            with _PROBE_LOCK:
                AVAILABLE_ENCODERS.clear()
                AVAILABLE_ENCODERS.update(result)
            ENCODER_PROBE_STATE["status"] = "ready"
            ENCODER_PROBE_STATE["error"] = None
        except Exception as e:
            log.warning("encoder probe failed: %s", e)
            ENCODER_PROBE_STATE["status"] = "error"
            ENCODER_PROBE_STATE["error"] = str(e)
        finally:
            _ENCODER_PROBED.set()
    return AVAILABLE_ENCODERS


_FFMPEG_HEALTH = {"at": 0.0, "ok": False, "version": "", "path": ""}


def ffmpeg_status(force: bool = False) -> dict:
    """Cached `ffmpeg -version` check - drives /api/health and the setup card."""
    now = time.time()
    if not force and now - _FFMPEG_HEALTH["at"] < 15:
        return dict(_FFMPEG_HEALTH)
    ffmpeg, _ = get_bins()
    ok, version = False, ""
    try:
        r = subprocess.run([ffmpeg, "-version"], capture_output=True, text=True,
                           timeout=8)
        ok = r.returncode == 0
        version = ((r.stdout or "").splitlines() or [""])[0].strip()
    except Exception:
        ok = False
    _FFMPEG_HEALTH.update({"at": now, "ok": ok, "version": version, "path": ffmpeg})
    return dict(_FFMPEG_HEALTH)


def verify_encoder(encoder: str) -> tuple[str, str | None]:
    """If the chosen encoder is not usable on this machine (not in this ffmpeg
    build, or previously found to produce corrupt output), use a GPU that does
    this codec, else the CPU equivalent. A CPU encoder with no GPU to take over
    is returned as-is: resolve_codec() has already picked a codec that works."""
    if AVAILABLE_ENCODERS.get(encoder, True):
        return encoder, None
    # A swapped card, a second GPU, or an FFmpeg without this CPU encoder.
    codec = _CPU_CODEC.get(encoder) or encoder.split("_", 1)[0]
    for vendor in gpu.VENDORS:
        other = encoder_for(codec, vendor)
        if AVAILABLE_ENCODERS.get(other):
            return other, f"encoder {encoder} unavailable - using {other} instead"
    if encoder in CPU_ENCODERS:
        return encoder, None
    fallback = CPU_FALLBACK.get(encoder, "libx264")
    return fallback, f"encoder {encoder} unavailable - falling back to {fallback}"


def output_decodes_ok(path: Path) -> bool:
    """Decode the whole file and return False if ffmpeg reports stream errors.
    A flaky hardware encoder can write a file that looks fine by size but is
    corrupt garbage on playback - this catches that."""
    ffmpeg, _ = get_bins()
    try:
        r = subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error",
                            "-i", str(path), "-f", "null", "-"],
                           capture_output=True, text=True, timeout=240)
    except Exception as e:
        log.warning("output decode-verify could not run: %s", e)
        return True  # don't block delivery on a verifier failure
    if r.returncode != 0:
        return False
    return not (r.stderr or "").strip()


# ---------- decision helpers ----------
def normalize_segments(item: dict) -> list[tuple[float, float]]:
    """Keep-segments as (start, end) tuples in playback order. Accepts the new
    {segments: [{start, end}, ...]} shape, or the legacy flat {start, end} as a
    single-segment fallback so nothing breaks mid-migration."""
    raw = item.get("segments")
    if raw is None:
        return [(float(item["start"]), float(item["end"]))]
    if not isinstance(raw, list) or not raw:
        raise ValueError("segments must be a non-empty list")
    out: list[tuple[float, float]] = []
    for seg in raw:
        out.append((float(seg["start"]), float(seg["end"])))
    return out


def decide_mode(input_path: Path, info: dict, opts: dict,
                segments: list[tuple[float, float]]) -> tuple[str, str, dict]:
    """Classify a job into PASSTHROUGH / STREAM_COPY_CUT / FULL_ENCODE.

    The order matters: anything that *requires* pixels to be touched (filters,
    codec/container change, frame-accurate cut) forces FULL_ENCODE first. Only
    then do we consider whether a copy-based path fits the size budget.
    """
    duration = info["duration"]
    # multi-segment joins always re-encode - the trim+concat needs a filtergraph.
    if len(segments) > 1:
        return ("FULL_ENCODE",
                f"multi-segment join ({len(segments)} keep-segments)", {})
    start, end = segments[0]
    cut_duration = max(0.0, end - start)
    # Match the millisecond precision passed to FFmpeg.
    cut_needed = round(start, 3) > 0 or round(duration - end, 3) > 0

    vibrance = float(opts.get("vibrance", 1.0))
    filters = bool(opts.get("stretch")) or abs(vibrance - 1.0) > 0.01

    src_family = normalize_codec(info.get("codec", ""))
    want_codec = resolve_codec(opts)
    src_container = input_path.suffix.lower().lstrip(".")
    want_container = opts.get("container", "mp4")
    # A source already in the codec asked for needs no encoder: copy it even
    # when this FFmpeg could not encode that codec.
    codec_change = src_family not in (want_codec, opts.get("codec"))
    container_change = src_container != want_container

    target_mb = float(opts.get("targetSizeMb", 0) or 0)
    frame_accurate = bool(opts.get("frameAccurateCut", False))

    if frame_accurate and cut_needed:
        return "FULL_ENCODE", "frameAccurateCut=true forces re-encode for an exact cut", {}
    if filters:
        return "FULL_ENCODE", "filters required (stretch/vibrance)", {}
    if codec_change:
        return "FULL_ENCODE", f"codec change {src_family or '?'} -> {want_codec}", {}
    if container_change:
        return "FULL_ENCODE", f"container change {src_container or '?'} -> {want_container}", {}
    fps, _ = resolve_target_fps(opts, info.get("fps", 30.0), None)
    if fps or (info.get("has_audio") and abs(resolve_volume_db(opts.get("volumeBoost"))) > 0.01):
        return "FULL_ENCODE", "frame rate or volume adjustment requested", {}
    height = info.get("height", 0)
    if height and pick_resolution(None, height, opts.get("outputHeight", "source"))[0] < height:
        return "FULL_ENCODE", "output resolution override", {}
    if opts.get("tenBit") and want_codec in ("hevc", "av1") and not info.get("ten_bit"):
        return "FULL_ENCODE", "10-bit output requested", {}

    if not cut_needed:
        if target_mb <= 0 or info["size"] <= target_mb * MB:
            return "PASSTHROUGH", "passthrough: file already meets all criteria", {}
        return ("FULL_ENCODE",
                f"file {info['size']/MB:.1f}MB exceeds {target_mb}MB target", {})

    # A stream-copy cut can only start on a keyframe: ffmpeg seeks back to the
    # nearest preceding one, silently including footage the timeline showed as
    # deleted. Probe the keyframe map so the decision can say how far back.
    kf_offset = keyframe_offset(input_path, start, info)
    fps = float(info.get("fps", 30.0) or 30.0)
    two_frames = 2.0 / max(1.0, fps)
    policy = str(opts.get("frameAccurateCutMode", "auto"))
    if policy == "always":
        return ("FULL_ENCODE",
                "cut precision policy is always - exact cut requested",
                {"keyframe_offset_s": kf_offset})
    if policy == "auto" and cut_duration <= 120 and kf_offset > two_frames:
        return ("FULL_ENCODE",
                f"short cut starts up to {kf_offset:.2f}s after a keyframe - "
                "re-encoding for an exact cut",
                {"keyframe_offset_s": kf_offset})

    # cut only, no filters, no codec/container change - estimate copy output size.
    # input_bitrate x cut_duration + audio overhead, x1.05 for container overhead.
    total_kbps = info["vbitrate"] + info["abitrate"]
    predicted_bytes = (total_kbps * 1000 / 8) * cut_duration * 1.05
    extra = {"predicted_mb": predicted_bytes / MB,
             "keyframe_offset_s": kf_offset}
    if target_mb <= 0 or predicted_bytes <= target_mb * MB:
        return ("STREAM_COPY_CUT",
                f"cut only - predicted ~{predicted_bytes/MB:.1f}MB fits target", extra)
    return ("FULL_ENCODE",
            f"predicted copy ~{predicted_bytes/MB:.1f}MB exceeds {target_mb}MB target", extra)


def pick_resolution(video_kbps: float | None, source_height: int,
                    override: str, codec: str = "h264",
                    fps: float = 30.0) -> tuple[int, str]:
    """Pick output height. Source height is the ceiling - never upscale.

    Low bitrates encode much cleaner at a lower resolution: a 1 Mbps stream
    looks blocky at 1440p but acceptable at 540p. The table maps the available
    video bitrate to the highest resolution that still encodes cleanly.
    """
    if override and override != "auto":
        if override == "source":
            return source_height, "outputHeight=source"
        try:
            h = int(override)
            return min(h, source_height), f"outputHeight override -> {min(h, source_height)}p"
        except ValueError:
            pass
    if video_kbps is None:
        return source_height, "no size target -> source resolution"
    if codec == "av1":
        # Scored at 1440p, downscaling to 1080p lost from 0.8 to 9 Mbps
        # (benchmarks/results/REPORT.md), so keep the source while we can.
        # shortcut: the steps below 750 are unmeasured at 1440p.
        load = video_kbps * (60 / max(30, fps)) ** 0.5
        h = next((h for floor, h in ((750, source_height), (250, 1080))
                  if load >= floor), 720)
        h = min(h, source_height)
        return h, f"auto: video_kbps={video_kbps/1000:.1f} Mbps -> {h}p"
    equivalent_kbps = (video_kbps * (1.12 if codec == "hevc" else 1)
                       * 30 / max(30, fps))
    if equivalent_kbps >= 6000:
        h = source_height
    elif equivalent_kbps >= 3500:
        h = 1080
    elif equivalent_kbps >= 1800:
        h = 720
    elif equivalent_kbps >= 1000:
        h = 540
    elif equivalent_kbps >= 550:
        h = 480
    else:
        h = 360
    h = min(h, source_height)
    return h, f"auto: video_kbps={video_kbps/1000:.1f} Mbps -> {h}p"


def pick_encoder(codec: str, hardware: str,
                 quality_mode: str) -> tuple[str, bool, str]:
    """The GPU encoder, unless software encoding is asked for or the machine has
    no GPU encoder for this codec. SVT-AV1 gets more out of each bit but takes
    several times as long, so it is opt-in."""
    hardware = resolve_hardware(hardware, codec)
    hw_enc = encoder_for(codec, hardware)
    cpu_enc = encoder_for(codec, "cpu")
    if quality_mode == "software_always":
        return cpu_enc, (hw_enc != cpu_enc), "software_always"
    return hw_enc, False, "GPU" if hardware != "cpu" else "CPU"


def pick_audio_bitrate(total_kbps: float | None, mode) -> int:
    """Adaptive audio bitrate - at tight total budgets, fixed 128k steals bits
    that the video needs far more."""
    if mode not in (None, "", "auto"):
        try:
            return int(float(mode))
        except (TypeError, ValueError):
            pass
    if total_kbps is None:
        return 128
    if total_kbps > 4000:
        return 192
    if total_kbps >= 2000:
        return 128
    if total_kbps >= 1500:
        return 96
    if total_kbps >= 550:
        return 64
    return 48


def size_budget(target_mb: float, duration: float, has_audio: bool,
                audio_mode) -> tuple[float, int, float | None]:
    total = target_mb * MB * 8 * 0.97 / 1000 / duration
    audio = pick_audio_bitrate(total if target_mb else None, audio_mode) if has_audio else 0
    return total, audio, total - audio if target_mb else None


# Rough bits needed for equal quality, relative to H.264.
_CODEC_EFFICIENCY = {"h264": 1.0, "hevc": 1.5, "av1": 1.8}


def plan_video_rate(info: dict, opts: dict, codec: str, kept: float,
                    video_kbps: float | None
                    ) -> tuple[float | None, float | None, int, str]:
    """(video kbps, new fps, output height, reason) for a re-encode.

    The size budget is an upper limit, not a goal: past a point more bits only
    make the file bigger. Used by both the encoder and /api/predict, so the size
    shown in the editor is the size the encoder aims for."""
    fps = float(info.get("fps") or 30.0)
    target_fps, _ = resolve_target_fps(opts, fps, video_kbps)
    height, reason = pick_resolution(
        video_kbps, int(info.get("height") or 1080), str(opts.get("outputHeight", "auto")),
        codec, target_fps or fps)
    if video_kbps is None:
        return None, target_fps, height, reason
    # implausible bitrates on very short clips
    ceiling = min(50000, max(
        3000, round(24000 * (height / 1080) ** 2 * max(target_fps or fps, 30) / 60)))
    # A re-encode cannot add detail the source never had. The headroom is wider
    # for a cut: a recording's average rate says little about its busiest scene.
    source_kbps = float(info.get("vbitrate") or 0)
    if source_kbps > 0:
        whole = kept >= float(info.get("duration") or 0) * 0.98
        gain = (_CODEC_EFFICIENCY.get(normalize_codec(info.get("codec", "")), 1.0)
                / _CODEC_EFFICIENCY.get(codec, 1.0))
        ceiling = min(ceiling, max(3000, source_kbps * max(1.0, gain) * (1.5 if whole else 3)))
    return min(video_kbps, ceiling), target_fps, height, reason


def predict_encode_mb(info: dict, opts: dict, kept: float) -> float:
    """The size a size-capped re-encode aims for, in MB."""
    target_mb = float(opts.get("targetSizeMb", 0) or 0)
    _, audio, video = size_budget(target_mb, max(0.001, kept), info.get("has_audio"),
                                  opts.get("audioBitrateMode", "auto"))
    video = plan_video_rate(info, opts, resolve_codec(opts), kept, video)[0] or 0
    return min(target_mb, (video + audio) * kept * 1000 / 8 / MB / 0.97)


def resolve_audio_codec(cfg_codec: str, container: str,
                        audio_kbps: int) -> tuple[str, str]:
    """Return (ffmpeg_encoder_name, label). Opus beats AAC at low bitrates, so
    switch to it for webm or when the audio budget drops below 96 kbps."""
    if cfg_codec == "opus":
        return "libopus", "opus"
    if container == "webm" or audio_kbps < 96:
        return "libopus", "opus (auto: webm/low-bitrate)"
    return "aac", "aac"


SPEED_LEVELS = ("quality", "balanced", "fast")

# Per-encoder -preset / -quality value for each encode-speed level.
_SPEED_PRESET = {
    "libx264":   {"quality": "slow",    "balanced": "medium",  "fast": "veryfast"},
    "libx265":   {"quality": "slow",    "balanced": "medium",  "fast": "fast"},
    "libsvtav1": {"quality": "4",       "balanced": "6",       "fast": "9"},
    "amf":       {"quality": "quality", "balanced": "balanced","fast": "speed"},
    "nvenc":     {"quality": "p7",      "balanced": "p5",      "fast": "p3"},
    "qsv":       {"quality": "slower",  "balanced": "medium",  "fast": "veryfast"},
}


# When the CPU only stands in for a GPU that has no AV1 encoder, preset 4 would
# take about six times the clip's length at 1440p60 on a fast 8-core. Preset 7
# is four times quicker and measured the same PSNR on that test clip.
_SVT_STANDIN = {"quality": "7", "balanced": "8", "fast": "9"}


def speed_preset(encoder: str, speed: str, standin: bool = False) -> str:
    """The encoder-specific -preset / -quality value for the chosen speed."""
    speed = speed if speed in SPEED_LEVELS else "quality"
    if standin and encoder == "libsvtav1":
        return _SVT_STANDIN[speed]
    if encoder in _SPEED_PRESET:
        return _SPEED_PRESET[encoder][speed]
    for fam in ("amf", "nvenc", "qsv"):
        if fam in encoder:
            return _SPEED_PRESET[fam][speed]
    return _SPEED_PRESET["libx264"][speed]


def quality_args(encoder: str, speed: str = "quality",
                 standin: bool = False) -> list[str]:
    """CRF/CQ args - used when no size target is set."""
    p = speed_preset(encoder, speed, standin)
    if encoder == "libx265":
        return ["-preset", p, "-crf", "22"]
    if encoder == "libx264":
        return ["-preset", p, "-crf", "20"]
    if encoder == "libsvtav1":
        return ["-preset", p, "-crf", "28"]
    if encoder in ("hevc_amf", "h264_amf", "av1_amf"):
        return ["-rc", "cqp", "-qp_i", "20", "-qp_p", "22", "-qp_b", "24",
                "-quality", p]
    if encoder in ("hevc_nvenc", "h264_nvenc"):
        return ["-preset", p, "-tune", "hq", "-rc", "vbr", "-cq", "20"]
    if encoder == "av1_nvenc":
        return ["-preset", p, "-tune", "hq", "-rc", "vbr", "-cq", "28"]
    if "qsv" in encoder:
        return ["-preset", p, "-global_quality", "23"]
    return ["-preset", p, "-crf", "22"]


def bitrate_mode_args(encoder: str, speed: str = "quality",
                      multipass: bool = True, enhanced: bool = True,
                      standin: bool = False) -> list[str]:
    """Per-encoder tuning for bitrate-targeted (size-capped) encoding."""
    p = speed_preset(encoder, speed, standin)
    if encoder == "libx265":
        return ["-preset", p,
                "-x265-params", "aq-mode=3:psy-rd=2.0:psy-rdoq=1.0"]
    if encoder == "libx264":
        return ["-preset", p, "-tune", "film"]
    if encoder == "libsvtav1":
        return ["-preset", p, "-svtav1-params", "tune=0"]
    if encoder.endswith("_nvenc"):
        # UHQ needed ~11% fewer bits than HQ in VMAF tests. GPUs without it
        # fail to open the encoder and the retry (enhanced=False) uses HQ.
        uhq = (encoder == "av1_nvenc" and enhanced and speed == "quality"
               and HW_FEATURES["uhq"].get(encoder, True))
        args = ["-preset", p, "-tune", "uhq" if uhq else "hq", "-rc", "vbr"]
        if enhanced and speed != "fast":
            args += ["-rc-lookahead", "24" if speed == "quality" else "12",
                     "-spatial-aq", "1", "-temporal-aq", "1",
                     "-b_ref_mode", "middle"]
            if encoder == "av1_nvenc" and not uhq:
                # ~11% fewer bits at the Fast preset; UHQ already includes it
                args += ["-lookahead_level", "3"]
            if multipass:
                args += ["-multipass", "fullres" if speed == "quality" else "qres"]
        return args
    if encoder.endswith("_amf"):
        args = ["-quality", p, "-usage", "transcoding", "-rc", "vbr_peak"]
        if enhanced and speed != "fast":
            # AMD's recommended transcoding set (AMF wiki, "Recommended FFmpeg
            # Encoder Settings"): adaptive quantization, then pre-analysis.
            args += (["-aq_mode", "caq"] if encoder == "av1_amf" else ["-vbaq", "1"])
            args += ["-high_motion_quality_boost_enable", "1"]
            if multipass:
                args += ["-preanalysis", "1", "-pa_taq_mode", "2",
                         "-pa_lookahead_buffer_depth",
                         "40" if speed == "quality" else "16"]
        return args
    if encoder.endswith("_qsv") and enhanced and speed != "fast" and multipass:
        return ["-preset", p, "-extbrc", "1", "-look_ahead_depth",
                "24" if speed == "quality" else "12", "-adaptive_i", "1"]
    return ["-preset", p]


def gop_seconds(codec: str) -> int:
    return 5 if codec == "av1" else 2


def structural_args(encoder: str, codec: str, opts: dict,
                    fps: float, duration: float,
                    ten_bit: bool = False) -> list[str]:
    """pix_fmt, GOP and B-frame args shared by both encode modes. `ten_bit` is
    the EFFECTIVE 10-bit decision (already checked against TEN_BIT_ENCODERS)."""
    args: list[str] = []
    # 10-bit at the same bitrate has noticeably less banding (hevc/av1 only).
    if ten_bit:
        args += ["-pix_fmt", "p010le" if encoder in HW_ENCODERS else "yuv420p10le"]
    elif encoder.endswith("_qsv"):
        args += ["-pix_fmt", "nv12"]
    else:
        args += ["-pix_fmt", "yuv420p"]

    # GOP: AV1 gets 5 s keyframes (about 5% fewer bits than 2 s in VMAF tests),
    # others 2 s. Very short clips are one GOP.
    if duration < 3.0:
        total_frames = max(1, int(fps * duration))
        args += ["-g", str(total_frames)]
    else:
        # Scene-aware placement: capped GOP, 1s min interval so the encoder can
        # still insert a keyframe on a scene change without over-spending.
        # Note: the generic -sc_threshold AVOption is NOT honored by libx264/
        # libx265/libsvtav1/hardware encoders (they run their own scene-cut by
        # default - x264's default scenecut is already 40), and passing it just
        # emits an "option not used" warning. -keyint_min IS honored.
        args += ["-g", str(max(1, int(fps * gop_seconds(codec)))),
                 "-keyint_min", str(max(1, int(fps)))]

    # B-frames where supported. av1_amf has limited B-frame support; av1_nvenc
    # picks its own (UHQ tune refuses to open with -bf 3).
    if codec in ("h264", "hevc") and encoder != "hevc_amf":   # AMF HEVC has none
        args += ["-bf", "3"]
        if encoder in ("libx264", "libx265"):
            args += ["-refs", "4"]
    elif encoder == "av1_amf":
        args += ["-bf", "2"]
    return args


# ---------- job system ----------
JOBS: dict[str, dict] = {}
JOBS_LOCK = threading.Lock()
JOBS_CAP = 50
DURATION_RE = re.compile(r"time=(\d+):(\d+):(\d+\.\d+)")
SPEED_RE = re.compile(r"speed=\s*([\d.]+)x")

# Concurrency cap - limits how many jobs encode at once. Sized once at startup.
_MAX_CONCURRENT = int(load_config().get("maxConcurrentJobs", 2) or 2)
JOB_SEMAPHORE = threading.BoundedSemaphore(max(1, _MAX_CONCURRENT))


class JobCancelled(Exception):
    """Raised when a running job was cancelled via the API."""


# ---------- queue persistence (graceful shutdown / restart) ----------
# Pending job specs are mirrored to disk so an unfinished queue survives an app
# restart. No DB - just a small JSON sidecar next to config.json.
JOBS_STATE_FILE = BASE_DIR / "jobs_state.json"
_STATE_LOCK = threading.Lock()


def _read_state() -> dict:
    if not JOBS_STATE_FILE.exists():
        return {}
    try:
        return json.loads(JOBS_STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _write_state(data: dict) -> None:
    try:
        _atomic_write_text(JOBS_STATE_FILE, json.dumps(data, indent=2))
    except Exception as e:
        log.warning("could not persist job state: %s", e)


def persist_pending(job_id: str, items: list, opts: dict, details: dict) -> None:
    with _STATE_LOCK:
        data = _read_state()
        data[job_id] = {"items": items, "opts": opts, "details": details,
                        "created": time.time()}
        _write_state(data)


def unpersist_pending(job_id: str) -> None:
    with _STATE_LOCK:
        data = _read_state()
        if job_id in data:
            del data[job_id]
            _write_state(data)


def _register_job(job_id: str, items: list, opts: dict,
                   details: dict, signature: str = "") -> None:
    with JOBS_LOCK:
        JOBS[job_id] = {
            "status": "queued", "stage": "queued", "progress": 0.0, "done": 0,
            "total": len(items), "outputs": [], "errors": [], "summaries": [],
            "captions": {}, "items": list(items),
            "proc": None, "cancel_requested": False, "log": [],
            "started": None, "speed": None,
            "created": time.time(), "signature": signature, "details": details,
        }


def restore_jobs() -> None:
    """On startup, re-queue any job that didn't finish before the last shutdown.
    Running jobs simply restart from the top - outputs are overwritten."""
    data = _read_state()
    if not data:
        return
    for job_id, spec in list(data.items()):
        items = spec.get("items") or []
        opts = spec.get("opts") or {}
        details = spec.get("details") or {}
        if not items:
            unpersist_pending(job_id)
            continue
        _register_job(job_id, items, opts, details)
        log.info("restored job %s (%d item(s)) from previous session",
                 job_id, len(items))
        threading.Thread(target=run_job, args=(job_id, items, opts),
                         daemon=True).start()


def update_job(job_id: str, **kw):
    with JOBS_LOCK:
        if job_id in JOBS:
            JOBS[job_id].update(kw)


def set_stage(job_id: str, stage: str):
    with JOBS_LOCK:
        if job_id in JOBS:
            JOBS[job_id]["stage"] = stage


def job_append_output(job_id: str, name: str):
    with JOBS_LOCK:
        if job_id in JOBS:
            JOBS[job_id]["outputs"].append(name)


def job_append_error(job_id: str, msg: str):
    with JOBS_LOCK:
        if job_id in JOBS:
            JOBS[job_id]["errors"].append(msg)


def job_cancelled(job_id: str) -> bool:
    with JOBS_LOCK:
        return bool(JOBS.get(job_id, {}).get("cancel_requested"))


def evict_old_jobs():
    """Cap JOBS at JOBS_CAP - drop the oldest finished entries when over."""
    with JOBS_LOCK:
        if len(JOBS) <= JOBS_CAP:
            return
        finished = sorted(
            (jid for jid, j in JOBS.items()
             if j.get("status") in ("done", "cancelled")),
            key=lambda jid: JOBS[jid].get("created", 0),
        )
        while len(JOBS) > JOBS_CAP and finished:
            del JOBS[finished.pop(0)]


def run_ffmpeg_with_progress(job_id: str, cmd: list[str], duration: float,
                             on_progress) -> None:
    """Run ffmpeg, stream progress, capture stderr. Registers the process on the
    job dict so the cancel endpoint can terminate it."""
    with JOBS_LOCK:
        if JOBS.get(job_id, {}).get("cancel_requested"):
            raise JobCancelled()
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                text=True, encoding="utf-8", errors="replace")
        if job_id in JOBS:
            JOBS[job_id]["proc"] = proc
    last_err: list[str] = []
    assert proc.stderr is not None
    for line in proc.stderr:
        last_err.append(line)
        if len(last_err) > 200:
            last_err = last_err[-200:]
        m = DURATION_RE.search(line)
        if m and duration > 0:
            t = int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3])
            on_progress(min(1.0, t / duration))
            sp = SPEED_RE.search(line)
            if sp:
                update_job(job_id, speed=float(sp[1]))
    proc.wait()
    with JOBS_LOCK:
        if job_id in JOBS:
            JOBS[job_id]["proc"] = None
            JOBS[job_id]["log"] = list(last_err)
    if proc.returncode != 0:
        if job_cancelled(job_id):
            raise JobCancelled()
        raise RuntimeError("".join(last_err)[-1200:])


def input_args(ffmpeg: str, windows: list[tuple[float, float]], input_path: Path,
               decode: list[str] | None = None) -> list[str]:
    """Common ffmpeg prefix: one seeked input per window. -ss before -i = fast
    seek. -fflags +genpts repairs bad PTS from some game-capture tools.

    `decode` holds the decoder options for each input: ["-hwaccel", "auto"]
    decodes on the GPU and downloads the frames (falling back to software
    silently), gpu.pipeline_input_args() keeps the frames on the GPU."""
    args = [ffmpeg, "-y", "-hide_banner", "-loglevel", "warning", "-stats",
            "-fflags", "+genpts"]
    for start, end in windows:
        args += [*(decode or []), "-ss", f"{start:.3f}", "-t", f"{end - start:.3f}",
                 "-i", str(input_path)]
    return args


MAX_INPUTS = 8


def plan_windows(segments: list[tuple[float, float]], join_gap: float = 3.0,
                 max_inputs: int = MAX_INPUTS) -> tuple[
                     list[tuple[float, float]], list[tuple[int, float, float]]]:
    """Group keep-segments into the parts of the file worth opening, so joining
    two moments of an hour-long recording doesn't decode the hour between them.

    Returns (windows, placed): windows are (start, end) in the source; placed is
    (window index, start, end) per segment, relative to its window. Segments
    closer than `join_gap` share a window, and the narrowest gaps are bridged
    once there are more than `max_inputs`."""
    windows: list[list[float]] = []
    for s, e in sorted(segments):
        if windows and s - windows[-1][1] <= join_gap:
            windows[-1][1] = max(windows[-1][1], e)
        else:
            windows.append([s, e])
    while len(windows) > max(1, max_inputs):
        i = min(range(len(windows) - 1), key=lambda k: windows[k + 1][0] - windows[k][1])
        windows[i][1] = windows.pop(i + 1)[1]
    placed = []
    for s, e in segments:
        i = next(k for k, w in enumerate(windows) if w[0] <= s and e <= w[1])
        placed.append((i, s - windows[i][0], e - windows[i][0]))
    # a little slack after each window: the trim filter makes the exact cut
    return [(w[0], w[1] + 0.25) for w in windows], placed


def audio_track_indices(opts: dict, info: dict) -> list[int]:
    """Which source audio tracks the clip uses, as 0-based indices."""
    count = len(info.get("audio_tracks") or []) or (1 if info.get("has_audio") else 0)
    choice = str(opts.get("audioTracks", "first"))
    if choice == "all":
        return list(range(count))
    if choice.isdigit() and 1 <= int(choice) <= count:
        return [int(choice) - 1]
    return [0] if count else []


def audio_source(input_index: int, tracks: list[int] | tuple[int, ...]) -> str:
    """The start of an audio chain: one track, or several mixed at full level."""
    pads = "".join(f"[{input_index}:a:{t}]" for t in tracks)
    return pads + (f"amix=inputs={len(tracks)}:normalize=0," if len(tracks) > 1 else "")


def audio_chain_args(tracks: list[int], afx: list[str]) -> list[str]:
    """Mapping plus filters for the audio of a single-input encode."""
    if len(tracks) > 1:
        return ["-filter_complex", audio_source(0, tracks) + ",".join(afx or ["anull"])
                + "[aout]", "-map", "[aout]"]
    args = ["-map", f"0:a:{tracks[0]}"] if tracks else []
    return args + (["-af", ",".join(afx)] if tracks and afx else [])


def build_video_graph(segments: list[tuple[float, float]], vfx: list[str],
                      placed: list[tuple[int, float, float]] | None = None
                      ) -> tuple[str, list[str]]:
    """Video-only -filter_complex: trim each keep-segment, concat them, then run
    the FULL_ENCODE video filter chain. Returns (graph, ["-map", "[vout]"])."""
    placed = placed or [(0, s, e) for s, e in segments]
    parts: list[str] = []
    ins: list[str] = []
    for n, (i, s, e) in enumerate(placed):
        parts.append(f"[{i}:V:0]trim={s:.3f}:{e:.3f},setpts=PTS-STARTPTS[v{n}]")
        ins.append(f"[v{n}]")
    parts.append("".join(ins) + f"concat=n={len(placed)}:v=1:a=0[cv]")
    parts.append("[cv]" + (",".join(vfx) if vfx else "null") + "[vout]")
    return ";".join(parts), ["-map", "[vout]"]


def build_av_graph(segments: list[tuple[float, float]], vfx: list[str],
                   afx: list[str],
                   placed: list[tuple[int, float, float]] | None = None,
                   tracks: list[int] | tuple[int, ...] = (0,)
                   ) -> tuple[str, list[str], list[str]]:
    """Video+audio -filter_complex: trim+concat both streams, run the video
    filter chain, and run the audio filter chain `afx` (loudnorm, volume boost).
    The audio chain has to live in the graph because -af cannot coexist with
    -filter_complex. Returns (graph, video_map, audio_map)."""
    placed = placed or [(0, s, e) for s, e in segments]
    parts: list[str] = []
    ins: list[str] = []
    for n, (i, s, e) in enumerate(placed):
        parts.append(f"[{i}:V:0]trim={s:.3f}:{e:.3f},setpts=PTS-STARTPTS[v{n}]")
        parts.append(f"{audio_source(i, tracks)}atrim={s:.3f}:{e:.3f},"
                     f"asetpts=PTS-STARTPTS[a{n}]")
        ins.append(f"[v{n}][a{n}]")
    parts.append("".join(ins) + f"concat=n={len(placed)}:v=1:a=1[cv][ca]")
    parts.append("[cv]" + (",".join(vfx) if vfx else "null") + "[vout]")
    if afx:
        parts.append("[ca]" + ",".join(afx) + "[aout]")
        return ";".join(parts), ["-map", "[vout]"], ["-map", "[aout]"]
    return ";".join(parts), ["-map", "[vout]"], ["-map", "[ca]"]


# Volume-booster presets, in dB of gain. A numeric volumeBoost value is taken
# as raw dB; "none" / "" / 0 disables the boost.
VOLUME_PRESETS = {"low": 3.0, "medium": 6.0, "high": 10.0}


def resolve_volume_db(value) -> float:
    """dB of gain for a volumeBoost setting: a preset name, a numeric dB value,
    or none/off (0 dB)."""
    if value in (None, "", "none", "off"):
        return 0.0
    if isinstance(value, str) and value in VOLUME_PRESETS:
        return VOLUME_PRESETS[value]
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def audio_filters(normalize_audio: bool, volume_db: float) -> list[str]:
    """The audio filter chain shared by every encode path: EBU R128 loudness
    normalization first, then an optional manual volume boost on top. The boost
    rides AFTER loudnorm so it can push the clip louder than the -16 LUFS
    target rather than being flattened back to it. A positive boost is followed
    by a -2.5 dB peak limiter, otherwise the boosted peaks clip."""
    afx: list[str] = []
    if normalize_audio:
        afx.append("loudnorm=I=-16:TP=-1.5:LRA=11")
    if abs(volume_db) > 0.01:
        afx.append(f"volume={volume_db:.1f}dB")
        if volume_db > 0:
            afx.append("alimiter=limit=0.75:level=false")
    return afx


def audio_output_args(info: dict) -> list[str]:
    """48 kHz (loudnorm otherwise leaves AAC at 96 kHz) and at most stereo
    (libopus rejects 5.1(side) game-capture audio)."""
    args = ["-ar", "48000"]
    if info.get("channels", 2) > 2:
        args += ["-ac", "2"]
    return args


DENOISE_PRESETS = {
    "light": "hqdn3d=1.2:1.0:2.4:2.0",
    "medium": "hqdn3d=2.0:1.5:4.0:3.0",
    "strong": "hqdn3d=3.0:2.5:6.0:5.0",
}

# Tone-map PQ/HLG HDR to BT.709 SDR (Hable operator, no extra desaturation).
HDR_TONEMAP = ("zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,"
               "tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv,format=yuv420p")

def resolve_target_fps(opts: dict, source_fps: float,
                       video_kbps: float | None) -> tuple[int | None, str | None]:
    """Decide the output frame rate. Returns (fps, note); fps None means keep
    the source rate untouched.

      auto    - drop a high-fps source toward 30 when the bitrate is tight
      source  - never change the frame rate
      60/48/30/custom - a fixed manual target

    The output is never above the source rate."""
    mode = str(opts.get("fpsMode", "auto"))
    if mode in ("source", "keep", "", "none"):
        return None, None

    if mode == "auto":
        if video_kbps is None or source_fps <= 30 or video_kbps >= 1500:
            return None, None
        # Halve 50/60 fps for an even cadence (60 -> 48 judders).
        target = 25 if 49 <= source_fps <= 51 else 30
        return target, f"fps auto: dropped to {target} (very tight budget)"

    # manual numeric target
    raw = opts.get("fpsCustom", 48) if mode == "custom" else mode
    try:
        target = int(round(float(raw)))
    except (TypeError, ValueError):
        return None, None
    target = max(1, target)
    if target >= source_fps - 0.01:
        return None, (f"fps target {target} >= source {source_fps:.0f} "
                      f"- keeping source")
    return target, f"fps set to {target} (manual target)"


def build_filters(opts: dict, info: dict, source_height: int,
                   target_height: int, video_kbps: float | None,
                   codec: str, ten_bit: bool = False) -> tuple[list[str], list[str]]:
    """Assemble the -vf chain for FULL_ENCODE. Returns (filters, notes).
    `ten_bit` is the EFFECTIVE 10-bit decision made by the caller."""
    vf: list[str] = []
    notes: list[str] = []
    vibrance = float(opts.get("vibrance", 1.0))
    source_fps = float(info.get("fps", 30.0) or 30.0)
    is_hdr = bool(info.get("is_hdr"))

    # HDR -> SDR tone mapping. 10-bit hevc/av1 keeps HDR; otherwise tone-map.
    if is_hdr:
        if opts.get("hdrToneMap", True):
            if ten_bit:
                notes.append("HDR detected: passing through 10-bit HDR")
            else:
                vf.append(HDR_TONEMAP)
                notes.append("HDR detected: tone-mapping PQ->BT.709 (Hable)")
        else:
            notes.append("HDR detected: tone mapping disabled (hdrToneMap=false)")

    # frame rate - resolved before any scale filter so we scale fewer frames.
    target_fps, fps_note = resolve_target_fps(opts, source_fps, video_kbps)
    if target_fps:
        vf.append(f"fps={target_fps}")
    if fps_note:
        notes.append(fps_note)

    target_height = max(2, target_height // 2 * 2)
    if opts.get("stretch"):
        crop = info.get("detected_crop")
        sw = int(info.get("width", 0) or 0)
        if (crop and crop[0] > 0 and crop[1] > 0 and crop[2] >= 0 and crop[3] >= 0
                and crop[0] + crop[2] <= sw and crop[1] + crop[3] <= source_height
                and (sw - crop[0] > 8 or source_height - crop[1] > 8)):
            cw, ch, cx, cy = crop
            vf.append(f"crop={cw}:{ch}:{cx}:{cy}")
            notes.append(f"cropped black bars to {cw}x{ch}")
            target_height = min(target_height, ch)
        # Square pixels and even 4:2:0 dimensions at an exact 16:9 ratio.
        scale = max(1, target_height // 18)
        out_w, out_h = scale * 32, scale * 18
        vf += [f"scale={out_w}:{out_h}:flags=lanczos", "setsar=1"]
        notes.append(f"stretched to 16:9 ({out_w}×{out_h})")
    elif source_height > target_height or info.get("width", 0) % 2:
        vf.append(f"scale=-2:{target_height}:flags=lanczos")

    # mild denoise at low bitrates: the encoder otherwise wastes bits trying to
    # preserve capture noise. Trades a little detail for a cleaner result.
    if (opts.get("lowBitrateDenoise", True) and video_kbps is not None
            and video_kbps < 1500):
        strength = str(opts.get("denoiseStrength", "light"))
        vf.append(DENOISE_PRESETS.get(strength, DENOISE_PRESETS["light"]))
        notes.append(f"denoise: {strength} (hqdn3d params)")

    if abs(vibrance - 1.0) > 0.01:
        vf.append(f"eq=saturation={vibrance:.3f}")
    return vf, notes


def process_clip(job_id: str, input_path: Path, output_path: Path,
                 segments: list[tuple[float, float]], opts: dict, info: dict,
                 temp_dir: Path, on_progress) -> str:
    """Process one clip. `segments` is a list of (start, end) keep-ranges in
    playback order; >1 segment is always a FULL_ENCODE trim+concat join.
    Returns a short human-readable summary of what it did."""
    ffmpeg, _ = get_bins()
    multi = len(segments) > 1
    total_kept = sum(max(0.0, e - s) for s, e in segments)
    duration = max(0.1, total_kept)
    start, end = segments[0]   # single-segment copy paths use the first range
    target_mb = float(opts.get("targetSizeMb", 0) or 0)
    limit_bytes = int(target_mb * MB)
    candidate = temp_dir / output_path.name

    mode, reason, decision_extra = decide_mode(input_path, info, opts, segments)
    log.info("[%s] mode=%s - %s", job_id, mode, reason)

    volume_db = resolve_volume_db(opts.get("volumeBoost", "none"))
    afx = audio_filters(bool(opts.get("normalizeAudio", True)), volume_db)
    tracks = audio_track_indices(opts, info)
    if len(tracks) > 1 and not afx:
        afx = ["alimiter=limit=0.95:level=false"]     # summed tracks can clip

    # ---- PASSTHROUGH / STREAM_COPY_CUT: the video is never re-encoded ----
    if mode in ("PASSTHROUGH", "STREAM_COPY_CUT"):
        passthrough = mode == "PASSTHROUGH"
        label = "passthrough" if passthrough else "stream-copy cut"
        set_stage(job_id, "passthrough" if passthrough else "stream_copy")
        redo_audio = bool(info.get("has_audio") and (afx or tracks != [0]))
        source = input_path
        base = [ffmpeg, "-y", "-hide_banner", "-loglevel", "warning", "-stats"]
        if not passthrough:
            # cut snaps to the nearest preceding keyframe (typically <1-2s off
            # for game capture). avoid_negative_ts make_zero => plays from frame 1.
            cut = temp_dir / f"cut-{output_path.name}" if redo_audio else candidate
            cmd = base + ["-ss", f"{start:.3f}", "-to", f"{end:.3f}", "-i", str(input_path),
                          "-map", "0:V:0", "-map", "0:a?" if redo_audio else "0:a:0?",
                          "-c", "copy",
                          "-avoid_negative_ts", "make_zero", str(cut)]
            log.info("[%s] ffmpeg: %s", job_id, " ".join(cmd))
            run_ffmpeg_with_progress(job_id, cmd, duration, on_progress)
            source = cut
        if redo_audio:
            # loudness / volume apply here too: copy the video, re-encode the audio.
            # A separate step after the cut keeps audio and video in sync.
            _, kbps, _ = size_budget(target_mb, duration, True,
                                     opts.get("audioBitrateMode", "auto"))
            container = opts.get("container", "mp4")
            aud_enc, _ = resolve_audio_codec(opts.get("audioCodec", "aac"),
                                             container, kbps)
            cmd = (base + ["-i", str(source), "-map", "0:V:0"]
                   + audio_chain_args(tracks, afx)
                   + ["-c:v", "copy", "-c:a", aud_enc, "-b:a", f"{kbps}k"]
                   + audio_output_args(info)
                   + (["-movflags", "+faststart"] if container == "mp4" else [])
                   + [str(candidate)])
            log.info("[%s] ffmpeg: %s", job_id, " ".join(cmd))
            run_ffmpeg_with_progress(job_id, cmd, duration, on_progress)
            reason += "; audio re-encoded for loudness/volume/tracks"
        elif passthrough:
            shutil.copy2(input_path, candidate)
        if job_cancelled(job_id):
            raise JobCancelled()
        if not limit_bytes or candidate.stat().st_size <= limit_bytes:
            candidate.replace(output_path)
            # The output is new even when its bytes are old: shutil.copy2
            # preserved the source mtime, which buried fresh passthroughs in
            # "Newest" sorting and let cleanup delete them prematurely.
            with contextlib.suppress(OSError):
                os.utime(output_path, None)
            if mode == "STREAM_COPY_CUT":
                offset = float(decision_extra.get("keyframe_offset_s") or 0.0)
                if offset > 0.05:
                    reason += (f"; the cut starts up to {offset:.2f}s before the "
                               "requested in-point (keyframe-aligned)")
            on_progress(1.0)
            return f"{label} - {reason}"
        reason = ("stream copy" if not passthrough else "passthrough") + " exceeded the size limit"

    # ---- FULL_ENCODE ----
    set_stage(job_id, "probing")
    codec = resolve_codec(opts)
    codec_note = missing_codec_note(opts, codec)
    if not codec_usable(codec):
        raise RuntimeError(codec_note)
    container = opts.get("container", "mp4")
    fps = info.get("fps", 30.0)
    source_height = info.get("height", 0) or 1080

    # lazy black-bar detection - only pay the cropdetect cost when stretch is on
    if opts.get("stretch"):
        ensure_crop(input_path, info)

    notes: list[str] = [codec_note] if codec_note else []
    # Auditability: say which cut-precision policy produced this re-encode.
    if bool(opts.get("frameAccurateCut")):
        notes.append("cut precision: exact (per-clip 'Make exact')")
    else:
        notes.append(f"cut precision: {opts.get('frameAccurateCutMode', 'auto')}")
    if multi:
        notes.append(f"multi-segment: {len(segments)} keep-segments joined "
                     f"(total {total_kept:.1f}s kept)")
    total_kbps, audio_kbps, video_kbps = size_budget(
        target_mb, duration, info.get("has_audio"), opts.get("audioBitrateMode", "auto"))
    if video_kbps is not None:
        if video_kbps < VIDEO_FLOOR_KBPS:
            raise RuntimeError(
                f"Cannot fit {duration:.0f}s into {target_mb:.0f}MB at acceptable "
                f"quality (would need {video_kbps:.0f}kbps video, floor is "
                f"{VIDEO_FLOOR_KBPS}kbps). Keep less footage or raise the size limit.")
        notes.append(f"budget: total={total_kbps:.0f}kbps "
                     f"video={video_kbps:.0f}kbps audio={audio_kbps}kbps")

    # resolution and final rate
    video_kbps, target_fps, target_height, res_reason = plan_video_rate(
        info, opts, codec, duration, video_kbps)
    notes.append(f"resolution {res_reason}")

    # encoder
    encoder, _, enc_reason = pick_encoder(
        codec, opts.get("hardware", "cpu"),
        opts.get("encoderQualityMode", "auto"))
    encoder, verify_note = verify_encoder(encoder)
    if verify_note:
        notes.append(verify_note)
    notes.append(f"selected encoder {encoder} ({enc_reason})")
    # The CPU is only standing in for a GPU: don't also give it the slowest preset.
    cpu_wanted = (opts.get("encoderQualityMode") == "software_always"
                  or opts.get("hardware") == "cpu")
    windows, placed = plan_windows(segments)

    # audio codec + args - EBU R128 loudness normalization keeps clips at a
    # consistent volume across different source games.
    aud_enc, aud_label = resolve_audio_codec(
        opts.get("audioCodec", "aac"), container, audio_kbps)
    # audio filter chain: loudnorm + optional volume boost. The single-segment
    # path rides it on -af; multi-segment cannot (-af and -filter_complex are
    # mutually exclusive) so it goes into the filtergraph on the [ca] pad
    # instead - see build_av_graph().
    if info.get("has_audio"):
        aargs = ["-c:a", aud_enc, "-b:a", f"{audio_kbps}k"] + audio_output_args(info)
        if len(tracks) > 1:
            notes.append(f"audio: {len(tracks)} tracks mixed")
        elif tracks != [0]:
            notes.append(f"audio: source track {tracks[0] + 1}")
        if opts.get("normalizeAudio", True):
            notes.append("audio: applying EBU R128 loudness normalization "
                         "(-16 LUFS)")
        if abs(volume_db) > 0.01:
            notes.append(f"audio: volume boost {volume_db:+.1f} dB")
    else:
        aargs = ["-an"]

    movflags = ["-movflags", "+faststart"] if container == "mp4" else []
    if movflags:
        notes.append("container: MP4 faststart enabled")

    is_hdr = bool(info.get("is_hdr"))

    tight_peak = duration <= LONG_CLIP_S

    def do_encode(enc: str, rate: float | None,
                  enhanced: bool = True, allow_hw_decode: bool = True,
                  allow_file_passes: bool = True,
                  allow_zero_copy: bool = True) -> list[str]:
        """Run FULL_ENCODE with encoder `enc`, writing the candidate. Returns a
        list of notes. Every encoder-dependent choice (10-bit, hwaccel, filter
        graph, rate-control, two-pass) is rebuilt here so the CPU-fallback
        re-encode below is fully correct."""
        en: list[str] = []

        # effective 10-bit: requested AND hevc/av1 AND this encoder supports it.
        # Forcing yuv420p10le on an encoder that can't (e.g. av1_amf) yields a
        # pixel-format error or a corrupt stream.
        ten = (bool(opts.get("tenBit")) and codec in ("hevc", "av1")
               and supports_ten_bit(enc))
        if opts.get("tenBit") and codec in ("hevc", "av1") and not ten:
            en.append(f"10-bit requested but encoder {enc} does not support "
                      f"it - using 8-bit")

        # hwaccel decode - skipped in two cases:
        #  1. encoder is av1_amf: confirmed ffmpeg/AMF bug - hwaccel-decoded
        #     frames feeding the AMF AV1 encoder produce a corrupt bitstream.
        #     av1_amf is perfectly fine with software decode. hevc_amf /
        #     h264_amf / CPU encoders are unaffected and keep hwaccel.
        #  2. tone-mapping HDR->SDR: some hwaccel paths choke on the
        #     linear-light color conversion.
        use_hw = bool(opts.get("hwaccelDecode", True)) and allow_hw_decode
        if use_hw and enc == "av1_amf":
            use_hw = False
            en.append("hwaccel skipped: av1_amf + hwaccel decode is broken "
                      "(software decode used instead)")
        elif use_hw and is_hdr and not ten and opts.get("hdrToneMap", True):
            use_hw = False
            en.append("hwaccel skipped: HDR->SDR tone mapping active")

        vfx, vfx_notes = build_filters(opts, info, source_height,
                                       target_height, video_kbps, codec, ten)
        en += vfx_notes

        # When no step needs the CPU, keep the frames on the GPU end to end.
        decode = ["-hwaccel", "auto"] if use_hw else []
        zero_copy = None
        vendor = gpu.encoder_vendor(enc)
        if (use_hw and allow_zero_copy and not multi
                and HW_FEATURES["zero_copy"].get(vendor) and gpu.source_supported(info)):
            zero_copy = gpu.translate_filters(vfx, vendor, info, ten)
        if zero_copy is not None:
            vfx, decode = zero_copy, gpu.pipeline_input_args(vendor)
            en.append("GPU pipeline: decode, scale and encode on the graphics card")
        elif use_hw:
            en.append("hwaccel: auto")

        speed = str(opts.get("encodeSpeed", "quality"))
        if speed not in SPEED_LEVELS:
            speed = "quality"
        standin = enc == "libsvtav1" and not cpu_wanted
        en.append(f"encode speed: {speed} (preset {speed_preset(enc, speed, standin)}"
                  + (", quicker because the CPU stands in for the GPU)" if standin else ")"))
        multipass = bool(opts.get("twoPass", True))
        if rate is not None:
            va = bitrate_mode_args(enc, speed, multipass, enhanced, standin) + ["-b:v", f"{int(rate)}k"]
            en.append(f"video rate target {rate:.0f} kbps")
            # SVT-AV1 rejects -maxrate outside CRF mode ("Max Bitrate only
            # supported with CRF mode"); it does its own VBR rate control from
            # -b:v alone. Every other encoder takes the peak-rate cap.
            if enc != "libsvtav1":
                # A 2x peak is ~6% more efficient and fills the cap better, but
                # lands up to 16% over on some content. Short clips cap the peak
                # at the target (within 1%); long ones use 2x and only retry
                # capped if over (benchmarks/results/peak_probe.log).
                capped = tight_peak and enc == "av1_nvenc"
                peak, buffer = (1, 1) if capped else (2, 4)
                va += ["-maxrate", f"{int(rate * peak)}k",
                       "-bufsize", f"{int(rate * buffer)}k"]
        else:
            va = quality_args(enc, speed, standin)
            # CRF/CQP mode: cap peak bitrate so a complex clip can't balloon.
            mult = min(5.0, max(1.0, float(
                opts.get("crfMaxrateMultiplier", 2.0) or 2.0)))
            mr = max(200, int(8000 * (target_height / 1080) ** 2 * mult))
            va += ["-maxrate", f"{mr}k", "-bufsize", f"{mr * 2}k"]
            en.append(f"CRF mode: maxrate ceiling = {mr} kbps "
                      f"(multiplier={mult})")
        va += structural_args(enc, codec, opts, target_fps or fps, duration, ten)
        if zero_copy is not None:
            # the frames are GPU surfaces: -pix_fmt would drag them back to the CPU
            at = va.index("-pix_fmt")
            del va[at:at + 2]
        if duration >= 3.0:
            en.append(f"keyframe: {gop_seconds(codec)}s GOP, 1s min interval "
                      "(encoder scene-cut)")

        # real 2-pass only for CPU encoders; <5s clips stay single-pass.
        tp = (multipass and allow_file_passes and rate is not None
              and duration >= 5.0
              and enc in ("libx264", "libx265", "libsvtav1"))

        # Filter args differ per mode: single-segment uses a plain -vf chain;
        # Keep audio timing in both trim graphs so the video has identical
        # timestamps in each pass, including when concat pads a gap.
        vf_arg = ["-vf", ",".join(vfx)] if vfx else []
        if multi:
            if info.get("has_audio"):
                pass_graph, pass_map, _ = build_av_graph(
                    segments, vfx, [], placed, tracks)
                pass1_filter = ["-filter_complex", pass_graph + ";[ca]anullsink"] + pass_map
                avgraph, avvmap, avamap = build_av_graph(
                    segments, vfx, afx, placed, tracks)
                final_filter = ["-filter_complex", avgraph] + avvmap
                final_amap = avamap
            else:
                vgraph, vmap = build_video_graph(segments, vfx, placed)
                pass1_filter = ["-filter_complex", vgraph] + vmap
                final_filter, final_amap = pass1_filter, []
        else:
            pass1_filter = final_filter = ["-map", "0:V:0"] + vf_arg
            final_amap = audio_chain_args(tracks, afx) if info.get("has_audio") else []

        sources = windows if multi else [(start, start + duration)]
        if tp:
            passlog = str(temp_dir / f"{output_path.stem}-ffpass")
            set_stage(job_id, "pass1")
            cmd1 = (input_args(ffmpeg, sources, input_path, decode)
                    + pass1_filter + ["-c:v", enc] + va
                    + ["-pass", "1", "-passlogfile", passlog,
                       "-an", "-f", "null", os.devnull])
            log.info("[%s] ffmpeg pass1: %s", job_id, " ".join(cmd1))
            run_ffmpeg_with_progress(job_id, cmd1, duration,
                                     lambda f: on_progress(f * 0.5))
            if enc == "libsvtav1":
                stats = Path(f"{passlog}-0.log")
                if not stats.exists() or not stats.stat().st_size:
                    raise RuntimeError("this FFmpeg/SVT-AV1 build did not produce two-pass statistics")
            if job_cancelled(job_id):
                raise JobCancelled()
            set_stage(job_id, "pass2")
            cmd2 = (input_args(ffmpeg, sources, input_path, decode)
                    + final_filter + ["-c:v", enc] + va
                    + ["-pass", "2", "-passlogfile", passlog]
                    + final_amap + aargs + movflags + [str(candidate)])
            log.info("[%s] ffmpeg pass2: %s", job_id, " ".join(cmd2))
            run_ffmpeg_with_progress(job_id, cmd2, duration,
                                     lambda f: on_progress(0.5 + f * 0.5))
            en.append("two-pass encode")
        else:
            set_stage(job_id, "single_pass")
            cmd = (input_args(ffmpeg, sources, input_path, decode)
                   + final_filter + ["-c:v", enc] + va
                   + final_amap + aargs + movflags + [str(candidate)])
            log.info("[%s] ffmpeg single-pass: %s", job_id, " ".join(cmd))
            run_ffmpeg_with_progress(job_id, cmd, duration, on_progress)
            if rate is not None:
                if enc.endswith("_nvenc") and "-multipass" in va:
                    en.append(f"NVENC {va[va.index('-multipass') + 1]} multipass")
                elif enc.endswith("_amf") and "-preanalysis" in va:
                    en.append("AMF pre-analysis")
                elif enc.endswith("_qsv") and "-extbrc" in va:
                    en.append("QSV extended bitrate control")
                else:
                    en.append("single-pass encode")
        return en

    rate = video_kbps
    size_retries = 0
    enhanced = HW_FEATURES["enhanced"].get(encoder, True)
    zero_copy_ok = True
    hw_decode = bool(opts.get("hwaccelDecode", True)) and encoder != "av1_amf"
    file_passes = True
    while True:
        candidate.unlink(missing_ok=True)
        try:
            attempt = do_encode(encoder, rate, enhanced, hw_decode, file_passes,
                                zero_copy_ok)
            if job_cancelled(job_id):
                raise JobCancelled()
            size = candidate.stat().st_size if candidate.exists() else 0
            if not size:
                raise RuntimeError("FFmpeg produced no output")
            fits = rate is None or size <= limit_bytes
            if fits and encoder in HW_ENCODERS:
                set_stage(job_id, "verifying")
                if not output_decodes_ok(candidate):
                    raise RuntimeError("output failed decode verification")
        except RuntimeError as exc:
            log.warning("[%s] %s attempt failed: %s", job_id, encoder, str(exc)[-400:])
            if (zero_copy_ok and hw_decode and not multi
                    and HW_FEATURES["zero_copy"].get(gpu.encoder_vendor(encoder))):
                zero_copy_ok = False
                notes.append("retry without the GPU-only pipeline")
            elif hw_decode:
                hw_decode = False
                notes.append("retry with software decoding")
            elif encoder in HW_ENCODERS:
                speed = str(opts.get("encodeSpeed", "quality"))
                if (enhanced and rate is not None
                        and bitrate_mode_args(encoder, speed, bool(opts.get("twoPass", True)))
                        != bitrate_mode_args(encoder, speed, enhanced=False)):
                    enhanced = False
                    notes.append(f"retry {encoder} with compatible rate-control settings")
                elif not encoder_listed(CPU_FALLBACK[encoder]):
                    raise        # the GPU's own error beats "Unknown encoder"
                else:
                    encoder = CPU_FALLBACK[encoder]
                    rate = video_kbps
                    size_retries = 0
                    notes.append(f"hardware encode failed, retrying with {encoder}")
            elif (rate is not None and file_passes and duration >= 5
                  and opts.get("twoPass", True)):
                file_passes = False
                notes.append("two-pass failed, retrying in one pass")
            else:
                raise
            on_progress(0.0)
            continue
        if fits:
            break
        if encoder == "av1_nvenc" and not tight_peak:
            # same rate, capped peak: fits without giving up bits elsewhere
            tight_peak = True
            notes.append(f"size retry: {size / MB:.2f} MB exceeded the limit - "
                         "capping the peak at the target")
            on_progress(0.0)
            continue
        if ((size_retries >= 3 or rate <= 24) and encoder in HW_ENCODERS
                and encoder_listed(CPU_FALLBACK[encoder])):
            encoder = CPU_FALLBACK[encoder]
            rate = video_kbps
            size_retries = 0
            notes.append(f"hardware output exceeded the cap, retrying with {encoder}")
            on_progress(0.0)
            continue
        if size_retries >= 3 or rate <= 24:
            raise RuntimeError(f"Could not fit this clip under {target_mb:g} MB. "
                               "Keep less footage or raise the size limit.")
        notes.append(f"size retry: {size / MB:.2f} MB exceeded the limit")
        # Estimate the video portion so the rate correction leaves the audio budget intact.
        fixed_bytes = duration * audio_kbps * 1000 / 8
        ratio = (limit_bytes * 0.985 - fixed_bytes) / max(1, size - fixed_bytes)
        rate = max(24, rate * min(0.97, ratio))
        size_retries += 1
        on_progress(0.0)

    if job_cancelled(job_id):
        raise JobCancelled()
    candidate.replace(output_path)
    on_progress(1.0)
    notes += [f"encoded with {encoder}", *attempt]

    # transparency: predicted vs actual
    if output_path.exists() and target_mb > 0:
        actual_mb = output_path.stat().st_size / MB
        notes.append(f"output {actual_mb:.2f}MB (target {target_mb:.0f}MB)")
    notes.append(f"audio: {aud_label} @ {audio_kbps}kbps" if audio_kbps else "no audio stream")
    summary = f"full encode - {reason}; " + "; ".join(notes)
    log.info("[%s] %s", job_id, summary)
    return summary


def clean_output_stem(raw: str) -> str:
    """A human-readable stem: drop what _upload_filename added (leading unix-ms
    timestamp, random suffix) and sanitize to a portable character set."""
    stem = Path(str(raw or "clip")).stem
    stem = re.sub(r"^\d{13}_(.+)_[0-9a-f]{6}$", r"\1", stem)
    stem = re.sub(r"^\d{10,}_", "", stem)
    stem = re.sub(r"[^A-Za-z0-9._ -]+", "_", stem).strip(" ._")
    return stem[:80] or "clip"


def human_output_name(stem: str, kept_s: float, output_path: Path) -> str:
    """`sample_cut_12s_4.2MB_ab12cd34.mp4` - readable in the drawer and Discord."""
    try:
        size_mb = output_path.stat().st_size / MB
    except OSError:
        size_mb = 0.0
    suffix = output_path.suffix or ".mp4"
    return (f"{stem}_{kept_s:g}s_{size_mb:.1f}MB_"
            f"{output_path.stem.rsplit('_', 1)[-1][:8]}{suffix}")


def _unique_output_path(name: str) -> Path:
    """Collision-safe: `x.mp4` -> `x_2.mp4` -> `x_3.mp4`."""
    candidate = OUTPUT_DIR / name
    if not candidate.exists():
        return candidate
    stem, suffix = candidate.stem, candidate.suffix
    for n in range(2, 1000):
        alt = OUTPUT_DIR / f"{stem}_{n}{suffix}"
        if not alt.exists():
            return alt
    return candidate


def run_job(job_id: str, items: list[dict], opts: dict) -> None:
    """Job worker thread. Waits on the concurrency semaphore (status 'queued'
    until a slot frees), then processes every item."""
    n = len(items)
    set_stage(job_id, "queued")
    JOB_SEMAPHORE.acquire()
    temp_dir: Path | None = None
    try:
        if job_cancelled(job_id):
            update_job(job_id, status="cancelled", stage="cancelled")
            return
        update_job(job_id, status="running", started=time.time())
        if ENCODER_PROBE_STATE["status"] == "pending":
            # Right after startup: wait for the encoder tests, or the job would
            # be planned around encoders this machine may not have.
            set_stage(job_id, "probing")
            ensure_encoders_probed()
        temp_dir = Path(tempfile.mkdtemp(prefix=f".clip_{job_id}_", dir=OUTPUT_DIR))

        for i, item in enumerate(items):
            if job_cancelled(job_id):
                update_job(job_id, status="cancelled", stage="cancelled")
                return
            try:
                input_path = safe_inside(UPLOAD_DIR, str(item.get("filename", "")))
                if not input_path or not input_path.exists():
                    raise FileNotFoundError(str(item.get("filename", "?")))
                info = probe_video(input_path)
                stem = clean_output_stem(item["filename"])
                merged = {**opts, **(item.get("opts") or {})}
                container = merged.get("container", "mp4")
                ts = int(time.time() * 1000)
                output_path = OUTPUT_DIR / f"{stem}_{i+1}_{ts}_{job_id}.{container}"

                segments = normalize_segments(item)
                total_kept = sum(e - s for s, e in segments)
                if total_kept < 1.0:
                    log.warning("[%s] clip %d keeps %.2fs (<1s) - encoder "
                                "behaviour is unreliable at this scale",
                                job_id, i + 1, total_kept)

                def on_progress(frac, _i=i):
                    with JOBS_LOCK:
                        if job_id in JOBS:
                            JOBS[job_id]["progress"] = (_i + frac) / n

                summary = process_clip(job_id, input_path, output_path,
                                        segments, merged, info, temp_dir,
                                        on_progress)
                # Rename to a human name now that the real size is known.
                try:
                    final = _unique_output_path(
                        human_output_name(stem, total_kept, output_path))
                    if final != output_path:
                        output_path.replace(final)
                        output_path = final
                except OSError as e:
                    log.warning("[%s] could not rename output: %s", job_id, e)
                job_append_output(job_id, output_path.name)
                caption = str(item.get("caption") or "").strip()
                if caption:
                    with JOBS_LOCK:
                        if job_id in JOBS:
                            JOBS[job_id].setdefault("captions", {})[output_path.name] = caption[:1000]
                with JOBS_LOCK:
                    if job_id in JOBS:
                        JOBS[job_id].setdefault("summaries", []).append(summary)
            except JobCancelled:
                update_job(job_id, status="cancelled", stage="cancelled")
                return
            except Exception as e:
                log.exception("job %s item %d failed", job_id, i)
                job_append_error(job_id, f"{item.get('filename','?')}: {e}")
            with JOBS_LOCK:
                if job_id in JOBS:
                    JOBS[job_id]["done"] = i + 1
                    JOBS[job_id]["progress"] = (i + 1) / n
        if not job_cancelled(job_id):
            update_job(job_id, status="done", stage="done")
    except OSError as exc:
        log.exception("job %s could not prepare its output directory", job_id)
        job_append_error(job_id, f"Could not prepare the output directory: {exc}")
        update_job(job_id, status="done", stage="error")
    finally:
        JOB_SEMAPHORE.release()
        unpersist_pending(job_id)
        if temp_dir and temp_dir.exists():
            shutil.rmtree(temp_dir, ignore_errors=True)


# ---------- pre-flight validation ----------
def check_input_integrity(path: Path) -> str | None:
    """Reject files that are incomplete/corrupt before queuing. Catches the case
    where a user clips a recording OBS/ShadowPlay is still writing."""
    try:
        age = time.time() - path.stat().st_mtime
        if age < 5:
            log.warning("%s modified %.1fs ago - may still be writing",
                        path.name, age)
    except OSError:
        pass
    ffmpeg, _ = get_bins()
    try:
        r = subprocess.run([ffmpeg, "-hide_banner", "-v", "error",
                            "-t", "1", "-i", str(path), "-f", "null", "-"],
                           capture_output=True, text=True, timeout=30)
    except Exception as e:
        return f"input test decode failed: {e}"
    if r.returncode != 0:
        return ("input file appears incomplete or corrupted "
                "(ffmpeg test decode failed)")
    return None


def validate_items(items: list[dict], opts: dict) -> str | None:
    """Return an error string if any item is invalid, else None."""
    total_input = 0
    integrity_checked: set[str] = set()
    for item in items:
        fname = item.get("filename", "?")
        merged = {**opts, **(item.get("opts") or {})}
        target_mb = float(merged.get("targetSizeMb", 0) or 0)
        codec = resolve_codec(merged)
        if merged.get("container") == "webm" and codec != "av1":
            return (f"WebM container supports only AV1 video, not {codec.upper()}. "
                    "Switch the codec to AV1, or pick the MP4 or MKV container.")
        input_path = safe_inside(UPLOAD_DIR, str(fname))
        if not input_path or not input_path.exists():
            return f"{fname}: upload not found"
        try:
            info = probe_video(input_path)
        except Exception as e:
            return f"{fname}: probe failed: {e}"
        total_input += info["size"]

        if str(fname) not in integrity_checked:
            integrity_checked.add(str(fname))
            integrity_err = check_input_integrity(input_path)
            if integrity_err:
                return f"{fname}: {integrity_err}"

        duration = info["duration"]
        try:
            segments = normalize_segments(item)
        except (KeyError, TypeError, ValueError) as e:
            return f"{fname}: missing/invalid segments ({e})"
        if not segments:
            return f"{fname}: no keep-segments"
        # validate every segment: 0 <= start < end <= duration (100 ms tol.)
        for si, (start, end) in enumerate(segments):
            if (not math.isfinite(start) or not math.isfinite(end)
                    or start < 0 or end > duration + 0.1 or start >= end):
                return (f"{fname}: invalid segment {si+1} range "
                        f"{start:.2f}-{end:.2f}s (source is {duration:.2f}s)")
        # cut_dur is the SUM of kept segments - dropping the boring middle buys
        # bitrate, so the size-floor check uses the total kept duration.
        cut_dur = sum(e - s for s, e in segments)

        # only enforce the size floor when this item would actually re-encode
        mode, _, _ = decide_mode(input_path, info, merged, segments)
        if mode == "FULL_ENCODE" and target_mb > 0:
            _, _, video = size_budget(target_mb, max(0.1, cut_dur),
                                      info.get("has_audio"), merged.get("audioBitrateMode", "auto"))
            if video is not None and video < VIDEO_FLOOR_KBPS:
                return (f"{fname}: cannot fit {cut_dur:.0f}s into {target_mb:g} MB "
                        f"at acceptable quality (would need <{VIDEO_FLOOR_KBPS}kbps "
                        "video). Keep less footage or raise the size limit.")

    # free disk space >= 2x total input size
    try:
        free = shutil.disk_usage(OUTPUT_DIR).free
        if free < total_input * 2:
            return (f"Not enough free disk space: need ~{total_input*2/MB:.0f}MB, "
                    f"have {free/MB:.0f}MB free")
    except Exception:
        pass
    return None


def safe_inside(base: Path, filename: str) -> Path | None:
    """Resolve `filename` inside `base` and return it, or None if the request
    escapes the base directory (e.g. `../../config.json`). The filename comes
    straight from the URL, so never trust it - resolve and check containment."""
    try:
        candidate = (base / filename).resolve()
        base_r = base.resolve()
        if candidate == base_r or base_r not in candidate.parents:
            return None
        return candidate
    except Exception:
        return None



# ---- config / per-clip opts validation ----
DEFAULT_BOOL_KEYS = {
    "stretch", "frameAccurateCut", "twoPass", "tenBit", "lowBitrateDenoise",
    "hwaccelDecode", "hdrToneMap", "normalizeAudio", "autoRetryOnDiscordReject",
    "updateCheck",
}


def _coerce_config_value(key, value):
    """Validate and coerce one config value. Returns (value, error|None).
    Unknown keys are left untouched (the caller filters them out later), so
    this never raises - a bad value just yields an error string."""
    if key == "targetSizeMb":
        try:
            v = float(value)
        except (TypeError, ValueError):
            return None, "targetSizeMb must be a number"
        if not 0 <= v <= 10000:
            return None, "targetSizeMb must be between 0 and 10000"
        return v, None
    if key == "vibrance":
        try:
            v = float(value)
        except (TypeError, ValueError):
            return None, "vibrance must be a number"
        if not 0.25 <= v <= 3.5:
            return None, "vibrance must be between 0.25 and 3.5"
        return v, None
    if key == "maxConcurrentJobs":
        try:
            v = int(value)
        except (TypeError, ValueError):
            return None, "maxConcurrentJobs must be an integer"
        if not 1 <= v <= 8:
            return None, "maxConcurrentJobs must be between 1 and 8"
        return v, None
    if key in ("cleanupDays", "retainUploadsDays"):
        try:
            v = int(value)
        except (TypeError, ValueError):
            return None, f"{key} must be an integer"
        if v < 0 or v > 3650:
            return None, f"{key} must be between 0 and 3650"
        return v, None
    if key == "fpsCustom":
        try:
            v = int(round(float(value)))
        except (TypeError, ValueError):
            return None, "fpsCustom must be a number"
        if not 1 <= v <= 240:
            return None, "fpsCustom must be between 1 and 240"
        return v, None
    if key == "crfMaxrateMultiplier":
        try:
            v = float(value)
        except (TypeError, ValueError):
            return None, "crfMaxrateMultiplier must be a number"
        if not 0.5 <= v <= 10.0:
            return None, "crfMaxrateMultiplier must be between 0.5 and 10"
        return v, None
    if key == "fpsMode":
        s = str(value)
        if s in ("auto", "source", "60", "48", "30", "custom"):
            return s, None
        return None, "fpsMode must be auto/source/60/48/30/custom"
    if key == "outputHeight":
        s = str(value)
        if s in ("auto", "source"):
            return s, None
        try:
            v = int(s)
        except (TypeError, ValueError):
            return None, "outputHeight must be auto/source/1440/1080/720/540/480/360"
        if v not in (1440, 1080, 720, 540, 480, 360):
            return None, "outputHeight must be auto/source/1440/1080/720/540/480/360"
        return s, None
    if key == "denoiseStrength":
        if value in DENOISE_PRESETS:
            return value, None
        return None, "denoiseStrength must be light/medium/strong"
    if key == "audioBitrateMode":
        if value is None or value == "" or str(value) == "auto":
            return "auto", None
        try:
            v = int(float(value))
        except (TypeError, ValueError):
            return None, "audioBitrateMode must be auto or a kbps number"
        if not 16 <= v <= 640:
            return None, "audioBitrateMode must be between 16 and 640 kbps"
        return v, None
    if key == "volumeBoost":
        if value is None or str(value).strip() == "":
            return "none", None
        s = str(value).strip().lower()
        if s in ("none", "off", "low", "medium", "high"):
            return s, None
        try:
            float(s)
            return s, None
        except (TypeError, ValueError):
            return None, "volumeBoost must be none/low/medium/high or numeric dB"
    if key == "discordTier":
        if value == "custom" or (isinstance(value, str) and value in DISCORD_TIERS):
            return value, None
        return None, "discordTier must be custom/free/basic/nitro"
    if key == "doneAction":
        if value in ("process", "process_send"):
            return value, None
        return None, "doneAction must be process or process_send"
    if key == "hardware":
        if value in ("auto", "cpu", "amd", "nvidia", "intel"):
            return value, None
        return None, "hardware must be auto/cpu/amd/nvidia/intel"
    if key == "codec":
        if value in ("auto", "h264", "hevc", "av1"):
            return value, None
        return None, "codec must be auto/h264/hevc/av1"
    if key == "container":
        if value in ("mp4", "mkv", "webm"):
            return value, None
        return None, "container must be mp4/mkv/webm"
    if key == "audioCodec":
        if value in ("aac", "opus"):
            return value, None
        return None, "audioCodec must be aac/opus"
    if key == "encoderQualityMode":
        # "hardware_always" is a legacy value: accepted, normalized on read, and
        # never written back (the UI exposes auto/software_always only).
        if value == "hardware_always":
            return "auto", None
        if value in ("auto", "software_always"):
            return value, None
        return None, "encoderQualityMode must be auto/software_always"
    if key == "frameAccurateCutMode":
        if value in ("auto", "always", "never"):
            return value, None
        return None, "frameAccurateCutMode must be auto/always/never"
    if key == "encodeSpeed":
        if value in SPEED_LEVELS:
            return value, None
        return None, "encodeSpeed must be quality/balanced/fast"
    if key == "discordMode":
        if value in ("webhook", "token"):
            return value, None
        return None, "discordMode must be webhook/token"
    if key == "discordTokenPrefix":
        if value in ("", "Bearer", "Bot"):
            return value, None
        return None, "discordTokenPrefix must be empty, Bearer or Bot"
    if key in DEFAULT_BOOL_KEYS:
        # accept real booleans plus unambiguous strings - reject anything
        # else so "maybe"/"yes-plz" can't silently flip the switch
        if isinstance(value, bool):
            return value, None
        s = str(value).strip().lower()
        if s in ("true", "1", "yes", "on"):
            return True, None
        if s in ("false", "0", "no", "off", ""):
            return False, None
        return None, f"{key} must be a boolean"
    if key == "audioTracks":
        v = str(value).strip().lower()
        if v in ("first", "all") or (v.isdigit() and 1 <= int(v) <= 8):
            return v, None
        return None, "audioTracks must be first/all or a track number 1-8"
    if key in ("discordChannelId", "discordWebhook", "discordToken", "ffmpegPath",
               "recordingsDir"):
        return str(value) if value is not None else "", None
    return value, None


def coerce_config_values(new):
    """Validate/coerce a dict of config values (or per-clip opts). Unknown keys
    are silently dropped (same behaviour as before); known keys with bad values
    are dropped and reported. Returns (cleaned, errors: list[str]) - a single
    bad value must never throw away the rest of a valid config."""
    cleaned = {}
    errors: list[str] = []
    for k, v in (new or {}).items():
        if k not in DEFAULT_CONFIG:
            continue
        pv, err = _coerce_config_value(k, v)
        if err:
            errors.append(err)
            continue
        cleaned[k] = pv
    return cleaned, errors


# ---------- routes ----------
@app.route("/")
def index():
    return render_template("index.html", api_token=API_TOKEN,
                           app_version=APP_VERSION)


def _upload_filename(raw_name: str) -> str | None:
    """Timestamp + short random suffix, kept BEFORE the extension so the input
    container is still detected from the real suffix. Two files uploaded in the
    same millisecond must not collide."""
    safe_name = secure_filename(raw_name or "")
    if not safe_name:
        return None
    ext = Path(safe_name).suffix.lower()
    stem = Path(safe_name).stem
    return f"{int(time.time() * 1000)}_{stem}_{secrets.token_hex(3)}{ext}"


def _store_request_body(path: Path) -> None:
    """Stream the raw request body straight to `path` in 1 MB chunks. One disk
    write instead of Werkzeug's spool-then-copy, and a dropped connection never
    leaves a partial file behind."""
    try:
        with open(path, "wb") as out:
            while True:
                chunk = request.stream.read(1024 * 1024)
                if not chunk:
                    break
                out.write(chunk)
            out.flush()
    except Exception:
        with contextlib.suppress(OSError):
            path.unlink(missing_ok=True)
        raise


def _has_room_for(need: int) -> bool:
    if need <= 0:
        return True
    try:
        return shutil.disk_usage(UPLOAD_DIR).free >= int(need * 1.05)
    except OSError:
        return True


def _ffmpeg_missing_response():
    return jsonify({
        "error": "ffmpeg_missing",
        "detail": "FFmpeg was not found. Install it, then use Detect in the "
                  "setup card or set the FFmpeg path in Settings.",
    }), 503


@app.post("/api/upload")
def api_upload():
    # Without FFmpeg an upload can never be probed or encoded - say why.
    if not ffmpeg_status()["ok"]:
        return _ffmpeg_missing_response()

    if request.mimetype == "application/octet-stream":
        # Streaming path (the UI uses this): the filename travels in a header so
        # the body can be written once, untouched.
        raw = (request.headers.get("X-Filename")
               or request.args.get("filename") or "")
        name = _upload_filename(raw)
        if not name:
            return jsonify({"error": "invalid filename"}), 400
        path = UPLOAD_DIR / name
        need = int(request.content_length or 0)
        if not _has_room_for(need):
            return jsonify({"error": "not enough free disk space on the "
                                      "uploads volume"}), 507
        try:
            _store_request_body(path)
        except Exception as e:
            return jsonify({"error": f"upload failed: {e}"}), 400
    else:
        if "file" not in request.files:
            return jsonify({"error": "no file"}), 400
        f = request.files["file"]
        if not f.filename:
            return jsonify({"error": "empty filename"}), 400
        name = _upload_filename(f.filename)
        if not name:
            return jsonify({"error": "invalid filename"}), 400
        path = UPLOAD_DIR / name
        if not _has_room_for(int(request.content_length or 0)):
            return jsonify({"error": "not enough free disk space on the "
                                      "uploads volume"}), 507
        f.save(path)

    try:
        info = probe_video(path)
    except Exception as e:
        path.unlink(missing_ok=True)
        if not ffmpeg_status(force=True)["ok"]:
            return _ffmpeg_missing_response()
        return jsonify({"error": f"probe failed: {e}"}), 400
    return jsonify({"filename": name, "info": info})


def planned_encoder(opts: dict) -> tuple[str, str | None]:
    """The encoder a re-encode would start with, and a note worth showing when
    the work lands on the CPU although a GPU was expected."""
    codec = resolve_codec(opts)
    encoder, _, _ = pick_encoder(codec, opts.get("hardware", "auto"),
                                 opts.get("encoderQualityMode", "auto"))
    encoder, _ = verify_encoder(encoder)
    note = missing_codec_note(opts, codec)
    if note:
        return encoder, note
    if (encoder in HW_ENCODERS and (opts.get("encoderQualityMode") == "software_always"
                                    or opts.get("hardware") == "cpu")):
        return encoder, (f"This FFmpeg has no {CODEC_NAMES[codec]} encoder for the CPU, so "
                         "this clip uses the graphics card.")
    if (encoder in CPU_ENCODERS and _ENCODER_PROBED.is_set()
            and opts.get("encoderQualityMode") != "software_always"
            and opts.get("hardware") != "cpu"):
        return encoder, (f"No GPU on this PC encodes {CODEC_NAMES[codec]}, so this clip uses the "
                         "CPU and takes longer.")
    return encoder, None


@app.post("/api/predict")
def api_predict():
    """Read-only mode/size prediction for the editor. Uses the same config
    stitching and decision engine as /api/process - the UI never guesses."""
    if not request.is_json:
        return jsonify({"error": "expected JSON body"}), 400
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "expected a JSON object"}), 400
    items = data.get("items") or []
    if not isinstance(items, list) or not items:
        return jsonify({"error": "no items"}), 400

    cfg, _ = loaded_config()
    try:
        base = build_job_opts(cfg, data.get("opts"))
    except ValueError as e:
        return jsonify({"error": f"invalid opts: {e}"}), 400

    out = []
    for it in items:
        if not isinstance(it, dict):
            return jsonify({"error": "each item must be an object"}), 400
        fname = str(it.get("filename") or "")
        path = safe_inside(UPLOAD_DIR, fname)
        if not path or not path.is_file():
            return jsonify({"error": f"{fname or '?'}: upload not found"}), 404
        try:
            info = probe_video(path)
        except Exception as e:
            return jsonify({"error": f"{fname}: probe failed: {e}"}), 400
        try:
            segments = normalize_segments(it)
        except (KeyError, TypeError, ValueError) as e:
            return jsonify({"error": f"{fname}: invalid segments ({e})"}), 400
        merged = dict(base)
        item_opts = it.get("opts")
        if item_opts is not None:
            cleaned, errors = coerce_config_values(item_opts)
            if errors:
                return jsonify({"error": f"{fname}: invalid opts: "
                                         + "; ".join(errors)}), 400
            merged.update(cleaned)
        mode, reason, extra = decide_mode(path, info, merged, segments)
        target_mb = float(merged.get("targetSizeMb", 0) or 0)
        predicted = extra.get("predicted_mb")
        if mode == "PASSTHROUGH":
            predicted = info["size"] / MB
        elif mode == "FULL_ENCODE" and target_mb > 0:
            predicted = predict_encode_mb(info, merged, sum(e - s for s, e in segments))
        fits = (predicted <= target_mb) if (predicted is not None and target_mb > 0) else None
        encoder = note = None
        if mode == "FULL_ENCODE":
            encoder, note = planned_encoder(merged)
        out.append({
            "filename": fname,
            "encoder": encoder,
            "encoder_note": note,
            "mode": mode,
            "reason": reason,
            "predicted_mb": round(float(predicted), 2) if predicted is not None else None,
            "target_mb": target_mb,
            "fits": fits,
            "keyframe_offset_s": round(
                float(extra.get("keyframe_offset_s") or 0.0), 3),
        })
    return jsonify({"items": out})


@app.get("/api/keyframes/<path:filename>")
def api_keyframes(filename):
    """Keyframe timestamps for an upload - the UI's cut-precision warning."""
    path = safe_inside(UPLOAD_DIR, filename)
    if not path or not path.is_file():
        return jsonify({"error": "upload not found"}), 404
    try:
        info = probe_video(path)
    except Exception as e:
        return jsonify({"error": f"probe failed: {e}"}), 400
    return jsonify({"filename": filename,
                    "duration": info.get("duration", 0),
                    "keyframes": probe_keyframes(path)})


@app.get("/api/preview/<path:filename>")
def api_preview(filename):
    return send_from_directory(UPLOAD_DIR, filename, conditional=True)


@app.get("/api/output/<path:filename>")
def api_output(filename):
    return send_from_directory(OUTPUT_DIR, filename,
                               conditional=True, as_attachment=False)


@app.get("/api/outputs")
def api_outputs():
    """Output listing. `?limit=` switches to the paged envelope the drawer uses;
    without it the legacy bare array is returned for one release."""
    q = (request.args.get("q") or "").strip().lower()
    sort = request.args.get("sort") or "newest"
    meta = load_output_meta()
    files = []
    for p in OUTPUT_DIR.iterdir():
        if not p.is_file() or p.name.startswith("."):
            continue
        try:
            st = p.stat()
        except OSError:
            continue
        entry = meta.get(p.name, {})
        display = str(entry.get("display_name") or "")
        caption = str(entry.get("caption") or "")
        label = display or p.name
        if q and q not in p.name.lower() and q not in label.lower() and q not in caption.lower():
            continue
        files.append({
            "filename": p.name,
            "size": st.st_size,
            "mtime": st.st_mtime,
            "display_name": label,
            "caption": caption,
            "renamed": bool(display),
        })
    if sort == "oldest":
        files.sort(key=lambda f: f["mtime"])
    elif sort == "name":
        files.sort(key=lambda f: f["display_name"].lower())
    elif sort == "size":
        files.sort(key=lambda f: f["size"], reverse=True)
    else:
        files.sort(key=lambda f: f["mtime"], reverse=True)

    if "limit" not in request.args:
        return jsonify(files)
    try:
        limit = max(1, min(200, int(request.args.get("limit", 50))))
    except (TypeError, ValueError):
        limit = 50
    try:
        offset = max(0, int(request.args.get("offset", 0)))
    except (TypeError, ValueError):
        offset = 0
    return jsonify({"items": files[offset:offset + limit], "total": len(files),
                    "offset": offset, "limit": limit})


@app.patch("/api/output/<path:filename>/meta")
def api_output_meta(filename):
    """Set a human display name and/or caption for an output. Cosmetic only -
    the on-disk filename is never changed, so existing links keep working."""
    path = safe_inside(OUTPUT_DIR, filename)
    if not path or not path.is_file():
        return jsonify({"error": "not found"}), 404
    if not request.is_json:
        return jsonify({"error": "expected JSON body"}), 400
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"error": "expected a JSON object"}), 400
    meta = load_output_meta()
    entry = dict(meta.get(path.name, {}))
    if "display_name" in body:
        name = str(body.get("display_name") or "").strip()
        if len(name) > 120:
            return jsonify({"error": "display_name too long (max 120)"}), 400
        if name:
            entry["display_name"] = name
        else:
            entry.pop("display_name", None)
    if "caption" in body:
        caption = str(body.get("caption") or "").strip()
        if len(caption) > 1000:
            return jsonify({"error": "caption too long (max 1000)"}), 400
        if caption:
            entry["caption"] = caption
        else:
            entry.pop("caption", None)
    if entry:
        meta[path.name] = entry
    else:
        meta.pop(path.name, None)
    save_output_meta(meta)
    return jsonify({"ok": True, "filename": path.name})


@app.delete("/api/output/<path:filename>")
def api_delete_output(filename):
    p = safe_inside(OUTPUT_DIR, filename)
    if not p or not p.is_file():
        return jsonify({"error": "not found"}), 404
    p.unlink()
    meta = load_output_meta()
    if meta.pop(p.name, None) is not None:
        save_output_meta(meta)
    return jsonify({"ok": True})


@app.delete("/api/outputs")
def api_delete_all_outputs():
    deleted = 0
    errors = []
    for p in OUTPUT_DIR.iterdir():
        if not p.is_file():
            continue
        try:
            p.unlink()
            deleted += 1
        except Exception as e:
            errors.append(f"{p.name}: {e}")
    if deleted:
        save_output_meta({})
    return jsonify({"ok": True, "deleted": deleted, "errors": errors})


@app.delete("/api/uploads")
def api_delete_all_uploads():
    """Manual cleanup of retained source uploads (F3)."""
    deleted, errors = 0, []
    for p in UPLOAD_DIR.iterdir():
        if not p.is_file():
            continue
        try:
            p.unlink()
            deleted += 1
        except Exception as e:
            errors.append(f"{p.name}: {e}")
    return jsonify({"ok": True, "deleted": deleted, "errors": errors})


@app.delete("/api/upload/<path:filename>")
def api_delete_upload(filename):
    p = safe_inside(UPLOAD_DIR, filename)
    if not p or not p.is_file():
        return jsonify({"error": "not found"}), 404
    p.unlink()
    return jsonify({"ok": True})


def loaded_config() -> tuple[dict, list[str]]:
    """The stored config with invalid keys reported and per-key defaults applied.
    Never discards a valid key because another one was bad."""
    coerced, errors = coerce_config_values(load_config())
    return ({**DEFAULT_CONFIG, **coerced} if coerced else DEFAULT_CONFIG.copy(),
            errors)


def build_job_opts(cfg: dict, data_opts: dict | None = None) -> dict:
    """The single source of truth for a job's options: the stored config (with
    the size preset applied), then explicit per-job overrides. `/api/process`
    and `/api/predict` both build options here so they can never disagree."""
    target_mb = float(cfg.get("targetSizeMb", 0) or 0)
    tier = cfg.get("discordTier", "free")
    if tier in DISCORD_TIERS:
        target_mb = DISCORD_TIERS[tier]
    opts = {
        "codec": cfg.get("codec", "h264"),
        "hardware": cfg.get("hardware", "auto"),
        "container": cfg.get("container", "mp4"),
        "targetSizeMb": target_mb,
        "vibrance": float(cfg.get("vibrance", 1.0) or 1.0),
        "stretch": bool(cfg.get("stretch", False)),
        # Global exactness is expressed by frameAccurateCutMode. The boolean is
        # a per-clip override only ("Make exact"), never inherited from config.
        "frameAccurateCut": False,
        "frameAccurateCutMode": cfg.get("frameAccurateCutMode", "auto"),
        "outputHeight": cfg.get("outputHeight", "auto"),
        "encoderQualityMode": cfg.get("encoderQualityMode", "auto"),
        "encodeSpeed": cfg.get("encodeSpeed", "quality"),
        "audioBitrateMode": cfg.get("audioBitrateMode", "auto"),
        "audioCodec": cfg.get("audioCodec", "aac"),
        "twoPass": bool(cfg.get("twoPass", True)),
        "tenBit": bool(cfg.get("tenBit", False)),
        "lowBitrateDenoise": bool(cfg.get("lowBitrateDenoise", True)),
        "hwaccelDecode": bool(cfg.get("hwaccelDecode", True)),
        "fpsMode": cfg.get("fpsMode", "auto"),
        "fpsCustom": cfg.get("fpsCustom", 48),
        "hdrToneMap": bool(cfg.get("hdrToneMap", True)),
        "normalizeAudio": bool(cfg.get("normalizeAudio", True)),
        "denoiseStrength": cfg.get("denoiseStrength", "light"),
        "crfMaxrateMultiplier": float(cfg.get("crfMaxrateMultiplier", 2.0) or 2.0),
        "volumeBoost": cfg.get("volumeBoost", "none"),
        "audioTracks": cfg.get("audioTracks", "first"),
        "discordTier": tier,
    }
    if data_opts is not None:
        if not isinstance(data_opts, dict):
            raise ValueError("opts must be an object")
        cleaned, errors = coerce_config_values(data_opts)
        if errors:
            raise ValueError("; ".join(errors))
        opts.update(cleaned)
    return opts


@app.post("/api/process")
def api_process():
    if not request.is_json:
        return jsonify({"error": "expected JSON body"}), 400
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "expected a JSON object"}), 400
    items = data.get("items") or []
    if not isinstance(items, list) or not items:
        return jsonify({"error": "no items"}), 400
    if not all(isinstance(it, dict) for it in items):
        return jsonify({"error": "each item must be an object"}), 400

    cfg, cfg_errors = loaded_config()
    if cfg_errors:
        log.warning("config has invalid values - using defaults for those keys: %s",
                    "; ".join(cfg_errors))
    try:
        opts = build_job_opts(cfg, data.get("opts"))
    except ValueError as e:
        return jsonify({"error": f"invalid opts: {e}"}), 400
    tier = opts.get("discordTier", "free")
    # per-item opts are merged in run_job - validate them up front so a
    # malformed value rejects the whole submit instead of failing one file.
    for it in items:
        ist = it.get("opts")
        if ist is None:
            continue
        if not isinstance(ist, dict):
            return jsonify({"error": f"{it.get('filename','?')}: invalid opts"}), 400
        opts_ok, errs = coerce_config_values(ist)
        if errs:
            return jsonify({"error": f"{it.get('filename','?')}: invalid opts: "
                                     + "; ".join(errs)}), 400
        it["opts"] = opts_ok

    # duplicate detection - a double-submit of the identical job within 5s
    # returns the original job id instead of starting a second encode.
    sig = hashlib.sha1(
        json.dumps({"items": items, "opts": opts}, sort_keys=True,
                   default=str).encode()).hexdigest()
    now = time.time()
    with JOBS_LOCK:
        for jid, j in JOBS.items():
            if (j.get("signature") == sig
                    and now - j.get("created", 0) < 5
                    and j.get("status") in ("queued", "running")):
                log.info("duplicate submit - returning existing job %s", jid)
                return jsonify({"job_id": jid})

    # pre-flight validation - reject before queuing
    err = validate_items(items, opts)
    if err:
        return jsonify({"error": err}), 400

    job_opts = {**opts, **(items[0].get("opts") or {})} if len(items) == 1 else opts
    job_codec = resolve_codec(job_opts)
    details = {
        "codec": job_codec,
        "container": job_opts["container"],
        "targetMb": job_opts["targetSizeMb"],
        "hardware": (gpu.encoder_vendor(planned_encoder(job_opts)[0]) or "cpu"),
        "encoderQualityMode": job_opts["encoderQualityMode"],
        "twoPass": job_opts["twoPass"],
        "outputHeight": job_opts["outputHeight"],
        "audioCodec": job_opts["audioCodec"],
        "tier": job_opts.get("discordTier", tier),
        # total keep-segments across all items (validation already passed, so
        # normalize_segments cannot raise here)
        "segments": sum(len(normalize_segments(it)) for it in items),
    }
    job_id = uuid.uuid4().hex[:10]
    _register_job(job_id, items, opts, details, sig)
    evict_old_jobs()
    persist_pending(job_id, items, opts, details)
    threading.Thread(target=run_job, args=(job_id, items, opts), daemon=True).start()
    return jsonify({"job_id": job_id})


def _job_view(j: dict) -> dict:
    """JSON-safe copy of a job dict (drop the Popen handle, verbose log and the
    raw item list - re-editing goes through /api/job/<id>/reopen). `label` names
    the job after its first source, for a page that did not start it itself."""
    first = str(next((it.get("filename") for it in j.get("items") or []), "") or "")
    label = clean_output_stem(first) + Path(first).suffix if first else "Clip"
    return {"label": label,
            **{k: v for k, v in j.items() if k not in ("proc", "log", "items")}}


@app.get("/api/jobs")
def api_jobs():
    """All tracked jobs, newest first. Lets a reloaded page see jobs that were
    restored from a previous session instead of silently dropping them."""
    with JOBS_LOCK:
        rows = [{"id": jid, **_job_view(j)} for jid, j in JOBS.items()]
    rows.sort(key=lambda j: j.get("created", 0), reverse=True)
    return jsonify({"jobs": rows[:JOBS_CAP]})


@app.get("/api/job/<job_id>")
def api_job(job_id):
    with JOBS_LOCK:
        j = JOBS.get(job_id)
        if not j:
            return jsonify({"error": "unknown job"}), 404
        return jsonify({"id": job_id, **_job_view(j)})


@app.post("/api/job/<job_id>/reopen")
def api_job_reopen(job_id):
    """Return the original items so the client can re-edit a finished job.
    Uploads are retained (F3); if they are gone the caller gets a clear 409."""
    with JOBS_LOCK:
        j = JOBS.get(job_id)
        if not j:
            return jsonify({"error": "unknown job"}), 404
        items = [dict(it) for it in j.get("items", [])]
    available = []
    for it in items:
        p = safe_inside(UPLOAD_DIR, str(it.get("filename", "")))
        if not p or not p.is_file():
            continue
        entry = dict(it)
        try:
            entry["info"] = probe_video(p)
        except Exception:
            entry["info"] = None
        available.append(entry)
    if not available:
        return jsonify({"error": "the source uploads for this job are gone"}), 409
    return jsonify({"items": available})


@app.post("/api/job/<job_id>/cancel")
def api_job_cancel(job_id):
    with JOBS_LOCK:
        j = JOBS.get(job_id)
        if not j:
            return jsonify({"error": "unknown job"}), 404
        # An already-finished job has no slot to release or process to kill;
        # leave its final status alone (idempotent cancel).
        if j.get("status") in ("done", "cancelled"):
            return jsonify({"ok": True})
        j["cancel_requested"] = True
        proc = j.get("proc")
    if proc and proc.poll() is None:
        proc.terminate()

        def _kill_later(p):
            time.sleep(3)
            if p.poll() is None:
                p.kill()
        threading.Thread(target=_kill_later, args=(proc,), daemon=True).start()
    update_job(job_id, status="cancelled", stage="cancelled")
    return jsonify({"ok": True})


@app.get("/api/job/<job_id>/log")
def api_job_log(job_id):
    with JOBS_LOCK:
        j = JOBS.get(job_id)
        if not j:
            return jsonify({"error": "unknown job"}), 404
        lines = list(j.get("log", []))[-200:]
    return jsonify({"job_id": job_id, "log": "".join(lines)})


_SINGLE_FLIGHT: dict[str, threading.Lock] = {}
_SINGLE_FLIGHT_GUARD = threading.Lock()


@contextlib.contextmanager
def _single_flight(key: str):
    """Serialise work for one cache key: the second caller waits for the first
    result instead of launching a duplicate ffmpeg job."""
    with _SINGLE_FLIGHT_GUARD:
        lock = _SINGLE_FLIGHT.setdefault(key, threading.Lock())
    with lock:
        yield


# A folder of recordings asks for dozens of thumbnails at once.
_THUMB_SLOTS = threading.BoundedSemaphore(4)


def _thumbnail_for(src: Path) -> Path | None:
    """Extract (and cache) a single JPG frame from a video. Cache key includes
    mtime + size so a regenerated output gets a fresh thumbnail."""
    st = src.stat()
    # ms-resolution mtime: a same-second re-encode must not hit a stale cache.
    out = THUMB_DIR / f"{src.stem}_{int(st.st_mtime * 1000)}_{st.st_size}.jpg"
    if out.exists() and out.stat().st_size > 0:
        return out
    with _single_flight(f"thumb:{out.name}"):
        if out.exists() and out.stat().st_size > 0:
            return out
        tmp = out.with_suffix(".tmp.jpg")  # keep .jpg so ffmpeg can detect the format
        ffmpeg, _ = get_bins()
        for seek in ("1", "0"):  # 1s in; fall back to frame 0 for very short clips
            tmp.unlink(missing_ok=True)  # clear any partial file from the previous attempt
            cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                   "-ss", seek, "-i", str(src), "-frames:v", "1",
                   "-vf", "scale=320:-2", str(tmp)]
            try:
                with _THUMB_SLOTS:
                    r = subprocess.run(cmd, capture_output=True, timeout=30)
            except Exception:
                tmp.unlink(missing_ok=True)
                return None
            if r.returncode == 0 and tmp.exists() and tmp.stat().st_size > 0:
                os.replace(tmp, out)  # rename atomically - readers never see a partial
                return out
            tmp.unlink(missing_ok=True)  # don't serve a partial/empty thumbnail
        return None


# ---------- waveform ----------
WAVE_POINTS = 2400
_WAVE_RATE = 8000


def _waveform_for(src: Path, duration: float) -> list[int] | None:
    """Peak level (0-100) of the first audio track in evenly spaced buckets.
    Cached as JSON next to the thumbnails."""
    st = src.stat()
    out = THUMB_DIR / f"wave_{src.stem}_{int(st.st_mtime * 1000)}_{st.st_size}.json"
    with _single_flight(f"wave:{out.name}"):
        try:
            return json.loads(out.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        ffmpeg, _ = get_bins()
        # at least 5 ms per bucket, so a very short clip still has samples in each
        points = max(1, min(WAVE_POINTS, int(duration * 200)))
        step = max(1, math.ceil(duration * _WAVE_RATE / points))
        peaks: list[int] = []
        try:
            proc = subprocess.Popen(
                [ffmpeg, "-hide_banner", "-loglevel", "error", "-vn", "-i", str(src),
                 "-map", "0:a:0", "-ac", "1", "-ar", str(_WAVE_RATE),
                 "-f", "s16le", "-"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            assert proc.stdout is not None
            with proc:
                while chunk := proc.stdout.read(step * 2):
                    samples = array("h", chunk[:len(chunk) // 2 * 2])
                    if samples:
                        peaks.append(round(max(max(samples), -min(samples)) / 327.68))
            if proc.returncode != 0 or not peaks:
                return None
        except (OSError, ValueError):
            return None
        _atomic_write_text(out, json.dumps(peaks))
        return peaks


@app.get("/api/waveform/<path:filename>")
def api_waveform(filename):
    """Audio peaks for the timeline. An empty list means there is no audio."""
    src = safe_inside(UPLOAD_DIR, filename)
    if not src or not src.is_file():
        return jsonify({"error": "upload not found"}), 404
    try:
        info = probe_video(src)
    except Exception as e:
        return jsonify({"error": f"probe failed: {e}"}), 400
    peaks = _waveform_for(src, info["duration"]) if info["has_audio"] else []
    return jsonify({"duration": info["duration"], "peaks": peaks or []})


# ---------- recordings library ----------
VIDEO_EXTS = {".mp4", ".mkv", ".mov", ".webm", ".avi", ".flv", ".ts", ".m4v"}
_LIBRARY_MAX_FILES = 5000


def _windows_videos_dir() -> Path:
    """The real Videos folder, which OneDrive or the user may have moved."""
    if os.name == "nt":
        import winreg
        with contextlib.suppress(OSError), winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as k:
            return Path(os.path.expandvars(winreg.QueryValueEx(k, "My Video")[0]))
    return Path.home() / "Videos"


def library_dir() -> Path:
    configured = str(load_config().get("recordingsDir", "") or "").strip()
    return Path(configured) if configured else _windows_videos_dir()


def _scan_recordings(root: Path, depth: int = 4) -> list[dict]:
    """Video files under `root`, newest first. Bounded in depth and count, so
    pointing it at a whole drive cannot hang the page."""
    found: list[dict] = []
    own = {UPLOAD_DIR.resolve(), OUTPUT_DIR.resolve()}
    stack = [(root, 0)]
    while stack and len(found) < _LIBRARY_MAX_FILES:
        folder, level = stack.pop()
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        for e in entries:
            try:
                if e.is_dir(follow_symlinks=False):
                    if (level < depth and not e.name.startswith((".", "$"))
                            and Path(e.path).resolve() not in own):
                        stack.append((Path(e.path), level + 1))
                elif Path(e.name).suffix.lower() in VIDEO_EXTS:
                    st = e.stat()
                    if st.st_size:
                        rel = Path(e.path).relative_to(root)
                        found.append({"path": rel.as_posix(), "name": e.name,
                                      "folder": rel.parent.as_posix().strip("."),
                                      "size": st.st_size, "mtime": st.st_mtime})
            except OSError:
                continue
    found.sort(key=lambda f: f["mtime"], reverse=True)
    return found


@app.get("/api/library")
def api_library():
    """Recent recordings from the configured folder."""
    root = library_dir()
    if not root.is_dir():
        return jsonify({"dir": str(root), "exists": False, "items": [], "total": 0})
    q = (request.args.get("q") or "").strip().lower()
    items = [f for f in _scan_recordings(root) if q in f["path"].lower()]
    limit = max(1, min(200, request.args.get("limit", 24, type=int)))
    offset = max(0, request.args.get("offset", 0, type=int))
    return jsonify({"dir": str(root), "exists": True, "total": len(items),
                    "items": items[offset:offset + limit]})


def _library_file(rel) -> Path | None:
    path = safe_inside(library_dir(), str(rel or ""))
    ok = path and path.is_file() and path.suffix.lower() in VIDEO_EXTS
    return path if ok else None


@app.get("/api/library/thumb/<path:rel>")
def api_library_thumb(rel):
    src = _library_file(rel)
    if not src:
        return jsonify({"error": "recording not found"}), 404
    thumb = _thumbnail_for(src)
    if not thumb:
        return jsonify({"error": "thumbnail generation failed"}), 500
    return send_file(thumb, mimetype="image/jpeg", max_age=86400)


@app.post("/api/library/import")
def api_library_import():
    """Open a recording without uploading it. On the same drive this is a hard
    link - instant, no extra space, and removing it later never touches the
    original. On another drive the file is copied."""
    if not ffmpeg_status()["ok"]:
        return _ffmpeg_missing_response()
    body = request.get_json(silent=True)
    src = _library_file(body.get("path")) if isinstance(body, dict) else None
    if not src:
        return jsonify({"error": "recording not found"}), 404
    name = _upload_filename(src.name) or _upload_filename("recording" + src.suffix)
    dest = UPLOAD_DIR / name
    linked = True
    try:
        os.link(src, dest)
    except OSError:
        linked = False
        if not _has_room_for(src.stat().st_size):
            return jsonify({"error": "not enough free disk space on the "
                                     "uploads volume"}), 507
        try:
            shutil.copy2(src, dest)
        except OSError as e:
            dest.unlink(missing_ok=True)
            return jsonify({"error": f"could not copy the recording: {e}"}), 400
    try:
        info = probe_video(dest)
    except Exception as e:
        dest.unlink(missing_ok=True)
        return jsonify({"error": f"probe failed: {e}"}), 400
    return jsonify({"filename": name, "info": info, "linked": linked})


# ---------- Windows shell actions ----------
@app.post("/api/output/<path:filename>/reveal")
def api_output_reveal(filename):
    """Show a finished clip in Explorer."""
    path = safe_inside(OUTPUT_DIR, filename)
    if not path or not path.is_file():
        return jsonify({"error": "not found"}), 404
    if os.name != "nt":
        return jsonify({"error": "only available on Windows"}), 501
    # Explorer parses its own command line, so this cannot be an argument list.
    # A Windows filename cannot contain a quote, and the path is ours.
    subprocess.Popen(f'explorer.exe /select,"{path}"')
    return jsonify({"ok": True})


@app.post("/api/output/<path:filename>/copy")
def api_output_copy(filename):
    """Put the file itself on the clipboard: Ctrl+V in Discord attaches it."""
    path = safe_inside(OUTPUT_DIR, filename)
    if not path or not path.is_file():
        return jsonify({"error": "not found"}), 404
    if os.name != "nt":
        return jsonify({"error": "only available on Windows"}), 501
    try:
        # the path travels in the environment, so nothing in it can be run
        subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                        "Set-Clipboard -LiteralPath $env:CLIP_FILE"],
                       env={**os.environ, "CLIP_FILE": str(path)}, check=True,
                       capture_output=True, timeout=15,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.SubprocessError) as e:
        log.warning("clipboard copy failed: %s", e)
        return jsonify({"error": "Windows refused the clipboard copy"}), 500
    return jsonify({"ok": True})


@app.get("/api/job/<job_id>/thumbnail")
def api_job_thumbnail(job_id):
    with JOBS_LOCK:
        j = JOBS.get(job_id)
        if not j:
            return jsonify({"error": "unknown job"}), 404
        outputs = list(j.get("outputs", []))
    if not outputs:
        return jsonify({"error": "no output yet"}), 404
    src = safe_inside(OUTPUT_DIR, outputs[0])
    if not src or not src.exists():
        return jsonify({"error": "output missing"}), 404
    thumb = _thumbnail_for(src)
    if not thumb or not thumb.exists():
        return jsonify({"error": "thumbnail generation failed"}), 500
    resp = send_file(thumb, mimetype="image/jpeg")
    resp.headers["Cache-Control"] = "no-cache"
    return resp


def _filmstrip_for(src: Path) -> Path | None:
    """Build (and cache) a horizontal sprite of 15 frames sampled evenly across
    the clip. Each input seeks to its own timestamp, so only ~15 frames are
    decoded instead of the whole file (the old `fps` filter decoded everything,
    blocking a Flask worker for a long time on 1440p recordings). Single-flight:
    concurrent requests for the same file wait instead of spawning ffmpeg twice."""
    st = src.stat()
    out = THUMB_DIR / f"strip_{src.stem}_{int(st.st_mtime * 1000)}_{st.st_size}.jpg"
    if out.exists() and out.stat().st_size > 0:
        return out
    with _single_flight(f"strip:{out.name}"):
        if out.exists() and out.stat().st_size > 0:
            return out
        try:
            info = probe_video(src)
            duration = max(0.1, info["duration"])
        except Exception:
            return None
        n = 15
        ffmpeg, _ = get_bins()
        tmp = out.with_suffix(".tmp.jpg")
        times = [duration * i / n for i in range(n)]
        cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error"]
        for t in times:
            cmd += ["-ss", f"{t:.3f}", "-i", str(src)]
        flt = [f"[{i}:v]scale=160:-2,setsar=1,setpts=PTS-STARTPTS[v{i}]"
               for i in range(n)]
        flt.append("".join(f"[v{i}]" for i in range(n)) +
                   f"hstack=inputs={n}[out]")
        cmd += ["-filter_complex", ";".join(flt), "-map", "[out]",
                "-frames:v", "1", str(tmp)]
        tmp.unlink(missing_ok=True)
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=60)
        except Exception:
            tmp.unlink(missing_ok=True)
            return None
        if r.returncode == 0 and tmp.exists() and tmp.stat().st_size > 0:
            os.replace(tmp, out)
            return out
        tmp.unlink(missing_ok=True)
        return None


@app.get("/api/filmstrip/<path:filename>")
def api_filmstrip(filename):
    """Filmstrip sprite JPG for an uploaded file - the timeline editor background."""
    src = safe_inside(UPLOAD_DIR, filename)
    if not src or not src.exists():
        return jsonify({"error": "upload not found"}), 404
    strip = _filmstrip_for(src)
    if not strip or not strip.exists():
        return jsonify({"error": "filmstrip generation failed"}), 500
    resp = send_file(strip, mimetype="image/jpeg")
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.get("/api/upload-thumb/<path:filename>")
def api_upload_thumb(filename):
    """Single-frame JPG thumbnail of an uploaded file - for the pending strip."""
    src = safe_inside(UPLOAD_DIR, filename)
    if not src or not src.exists():
        return jsonify({"error": "upload not found"}), 404
    thumb = _thumbnail_for(src)
    if not thumb or not thumb.exists():
        return jsonify({"error": "thumbnail generation failed"}), 500
    resp = send_file(thumb, mimetype="image/jpeg")
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.get("/api/output-thumb/<path:filename>")
def api_output_thumb(filename):
    """Cached JPG frame for the Output drawer - a still image instead of a
    <video> per row, so the list doesn't load/decode every clip at once."""
    src = safe_inside(OUTPUT_DIR, filename)
    if not src or not src.is_file():
        return jsonify({"error": "output not found"}), 404
    thumb = _thumbnail_for(src)
    if not thumb or not thumb.exists():
        return jsonify({"error": "thumbnail generation failed"}), 500
    resp = send_file(thumb, mimetype="image/jpeg")
    resp.headers["Cache-Control"] = "no-cache"
    return resp


def _capabilities() -> dict:
    return {"status": ENCODER_PROBE_STATE["status"],
            "encoders": dict(AVAILABLE_ENCODERS),
            "gpus": [dict(g) for g in GPUS],
            "features": {k: dict(v) for k, v in HW_FEATURES.items()}}


@app.get("/api/capabilities")
def api_capabilities():
    """Graphics cards, usable encoders and what each one supports. `status` is
    `pending` until the background probe finishes (see O2)."""
    return jsonify(_capabilities())


@app.post("/api/capabilities/retest")
def api_capabilities_retest():
    """Repeat the encoder tests, ignoring the cache."""
    ensure_encoders_probed(force=True)
    return jsonify(_capabilities())


# ---------- discord ----------
def _discord_error_message(resp) -> str:
    """Pull a human-readable message out of Discord's JSON error response.
    Capped at 300 chars - an error string is rendered into the UI."""
    raw = ""
    try:
        body = resp.json()
        if isinstance(body, dict):
            msg = body.get("message")
            if msg:
                code = body.get("code")
                raw = f"{msg}" + (f" (code {code})" if code else "")
    except Exception:
        pass
    if not raw:
        raw = (resp.text or "").strip() or f"HTTP {resp.status_code}"
    return raw[:300] + ("…" if len(raw) > 300 else "")


def _is_size_reject(resp) -> bool:
    txt = (resp.text or "").lower()
    return resp.status_code in (413,) or "too large" in txt or "max size" in txt


def _shrink_output(path: Path, target_mb: float) -> Path:
    """Re-encode an existing output file to fit a tighter size budget. Used by
    the optional Discord auto-retry path. AV1 if this machine can encode it; WebM
    only carries Opus."""
    ffmpeg, _ = get_bins()
    info = probe_video(path)
    duration = max(0.1, info["duration"])
    _, audio_kbps, video_kbps = size_budget(target_mb, duration, info["has_audio"], "auto")
    video_kbps = max(VIDEO_FLOOR_KBPS, video_kbps)
    out = path.with_name(path.stem + "_retry" + path.suffix)

    container = path.suffix.lower().lstrip(".")
    if audio_kbps:
        aud_enc, _ = resolve_audio_codec("aac", container, audio_kbps)
        aargs = ["-c:a", aud_enc, "-b:a", f"{audio_kbps}k"] + audio_output_args(info)
    else:
        aargs = ["-an"]
    if container == "mp4":
        aargs += ["-movflags", "+faststart"]

    hardware = load_config().get("hardware")
    wanted = {"codec": "av1", "container": container, "hardware": hardware}
    codec = resolve_codec(wanted)
    if not codec_usable(codec):
        raise RuntimeError(missing_codec_note(wanted, codec))
    first, _ = verify_encoder(encoder_for(codec, resolve_hardware(hardware, codec)))
    cpu = encoder_for(codec, "cpu")
    encoders = list(dict.fromkeys((first, cpu) if encoder_listed(cpu) else (first,)))
    error = ""
    for enc in encoders:
        if enc == "libsvtav1":
            # SVT-AV1 rejects -maxrate outside CRF mode, so -b:v alone sets the rate.
            vargs = ["-c:v", enc, "-preset", "6", "-pix_fmt", "yuv420p10le",
                     "-b:v", f"{int(video_kbps)}k"]
        else:
            # compatible rate control plus a tight peak cap: this retry must fit
            vargs = (["-c:v", enc] + bitrate_mode_args(enc, "balanced", enhanced=False)
                     + ["-pix_fmt", ("yuv420p" if enc not in TEN_BIT_ENCODERS
                                     else "p010le" if enc in HW_ENCODERS else "yuv420p10le"),
                        "-b:v", f"{int(video_kbps * 0.9)}k",
                        "-maxrate", f"{int(video_kbps)}k",
                        "-bufsize", f"{int(video_kbps)}k"])
        cmd = ([ffmpeg, "-y", "-hide_banner", "-loglevel", "warning", "-i", str(path)]
               + vargs + aargs + [str(out)])
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            error = r.stderr[-400:]
        elif enc == encoders[-1] or out.stat().st_size <= target_mb * MB:
            return out
        else:
            error = "output exceeded the size limit"
    raise RuntimeError(f"retry re-encode failed: {error}")


def _guess_mime(filename: str) -> str:
    """Content-type for a Discord attachment, by extension - so a .webm clip
    isn't mislabelled as video/mp4."""
    return {".webm": "video/webm", ".mkv": "video/x-matroska",
            ".mp4": "video/mp4"}.get(Path(filename).suffix.lower(), "video/mp4")


def _discord_upload(path: Path, filename: str, content: str,
                    mode: str, cfg: dict, data: dict):
    """Perform a single Discord upload. Returns the requests.Response."""
    mime = _guess_mime(filename)
    with open(path, "rb") as fp:
        if mode == "webhook":
            url = data.get("webhook") or cfg.get("discordWebhook", "")
            if not url:
                raise ValueError("no webhook configured")
            files = {"files[0]": (filename, fp, mime)}
            # always send an explicit payload - an empty one is still valid and
            # avoids a files-only body that may be rejected by Discord.
            payload = {"content": content} if content else {}
            return requests.post(url, data={"payload_json": json.dumps(payload)},
                                files=files, timeout=300)
        token = cfg.get("discordToken", "")
        if not token:
            raise ValueError("no token configured")
        channel_id = data.get("channel_id") or cfg.get("discordChannelId", "")
        if not channel_id:
            raise ValueError("no channel id")
        prefix = cfg.get("discordTokenPrefix", "")
        auth = f"{prefix} {token}".strip() if prefix else token
        url = f"https://discord.com/api/v10/channels/{channel_id}/messages"
        files = {"files[0]": (filename, fp, mime)}
        form = {"payload_json": json.dumps({"content": content})}
        return requests.post(url, headers={"Authorization": auth},
                             data=form, files=files, timeout=300)


def _retry_after_seconds(resp) -> float:
    raw = resp.headers.get("Retry-After") or resp.headers.get("X-RateLimit-Reset-After")
    try:
        return max(0.5, min(20.0, float(raw)))
    except (TypeError, ValueError):
        return 2.0


def _discord_upload_with_retry(path: Path, filename: str, content: str,
                               mode: str, cfg: dict, data: dict,
                               max_attempts: int = 3):
    """Upload with Discord-aware backoff: honour Retry-After on 429 and retry
    transient 5xx. Returns the last response (success or final failure)."""
    last = None
    for attempt in range(max_attempts):
        r = _discord_upload(path, filename, content, mode, cfg, data)
        last = r
        if r.status_code != 429 and not (500 <= r.status_code < 600):
            return r
        if attempt == max_attempts - 1:
            break
        wait = _retry_after_seconds(r) if r.status_code == 429 else 2.0 * (attempt + 1)
        wait *= 0.85 + random.random() * 0.3       # jitter, so two files don't sync
        log.info("discord %s for %s - retrying in %.1fs (attempt %d/%d)",
                 r.status_code, filename, wait, attempt + 2, max_attempts)
        time.sleep(wait)
    return last


@app.post("/api/discord/batch")
def api_discord_batch():
    """Send several outputs, returning one result per file so the UI can render
    per-file state without guessing which upload failed."""
    if not request.is_json:
        return jsonify({"error": "expected JSON body"}), 400
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"error": "expected a JSON object"}), 400
    filenames = data.get("filenames") or []
    if not isinstance(filenames, list) or not filenames:
        return jsonify({"error": "no filenames"}), 400
    cfg = load_config()
    content = str(data.get("content") or "")
    mode = data.get("mode") or cfg.get("discordMode", "webhook")
    results = []
    for fn in filenames[:50]:
        entry = {"filename": str(fn), "ok": False, "error": None}
        path = safe_inside(OUTPUT_DIR, str(fn))
        if not path or not path.is_file():
            entry["error"] = "file not found"
            results.append(entry)
            continue
        try:
            r = _discord_upload_with_retry(path, path.name, content, mode, cfg, data)
        except ValueError as e:
            entry["error"] = str(e)
            results.append(entry)
            continue
        except Exception as e:
            entry["error"] = f"upload failed: {e}"
            results.append(entry)
            continue
        entry["status"] = r.status_code
        if r.status_code >= 300:
            entry["error"] = _discord_error_message(r)
        else:
            entry["ok"] = True
        results.append(entry)
    return jsonify({"results": results})


@app.post("/api/discord")
def api_discord():
    if not request.is_json:
        return jsonify({"error": "expected JSON body"}), 400
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"error": "expected a JSON object"}), 400
    cfg = load_config()
    filename = data.get("filename")
    content = data.get("content", "")

    if not filename:
        return jsonify({"error": "filename required"}), 400
    path = safe_inside(OUTPUT_DIR, str(filename))
    if not path or not path.exists():
        return jsonify({"error": "file not found"}), 404

    mode = data.get("mode") or cfg.get("discordMode", "webhook")
    try:
        r = _discord_upload_with_retry(path, filename, content, mode, cfg, data)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    # optional one-shot auto-retry on a size rejection
    retry_file: Path | None = None
    if (r.status_code >= 300 and _is_size_reject(r)
            and cfg.get("autoRetryOnDiscordReject", False)):
        try:
            cur_mb = path.stat().st_size / MB
            tighter = cur_mb * 0.8
            log.info("discord size reject - auto-retry at %.1fMB target", tighter)
            retry_file = _shrink_output(path, tighter)
            r = _discord_upload_with_retry(retry_file, retry_file.name, content,
                                           mode, cfg, data)
        except Exception as e:
            log.warning("discord auto-retry failed: %s", e)
        finally:
            if retry_file and retry_file.exists():
                retry_file.unlink(missing_ok=True)

    if r.status_code >= 300:
        return jsonify({"error": _discord_error_message(r),
                        "status": r.status_code}), 502
    try:
        body = r.json()
    except Exception:
        body = {"raw": r.text}
    return jsonify({"ok": True, "response": body})


# ---------- config routes ----------
@app.get("/api/config")
def api_get_config():
    cfg = load_config()
    safe = dict(cfg)
    if safe.get("discordToken"):
        safe["discordToken"] = "••••••••"
    if safe.get("discordWebhook"):
        # redact token portion of webhook
        safe["discordWebhook"] = re.sub(r"(/webhooks/\d+/)[^/?]+",
                                        r"\1••••••••", safe["discordWebhook"])
    return jsonify(safe)


@app.post("/api/config")
def api_save_config():
    if not request.is_json:
        return jsonify({"error": "expected JSON body"}), 400
    new = request.get_json(silent=True) or {}
    if not isinstance(new, dict):
        return jsonify({"error": "expected a JSON object"}), 400
    cfg = load_config()
    # don't overwrite secrets with the masked placeholder the UI sends for
    # untouched fields (the raw value is never sent back to the browser)
    if str(new.get("discordToken") or "") == "••••••••":
        new["discordToken"] = cfg.get("discordToken", "")
    # empty string = the user cleared the field, so clear the stored token
    # (the webhook behaves the same way)
    if str(new.get("discordWebhook") or "") and "••••••••" in str(new.get("discordWebhook")):
        new["discordWebhook"] = cfg.get("discordWebhook", "")
    new, errors = coerce_config_values(new)
    if errors:
        return jsonify({"error": "invalid settings: " + "; ".join(errors),
                        "errors": errors}), 400
    cfg.update(new)
    save_config(cfg)
    return jsonify({"ok": True})



# Browser token capture was removed: it scraped the user's real Discord
# session token, stored it in plaintext and violated Discord's ToS.
# Token paste (discordMode=token) remains the supported path.


# ---------- custom presets ----------
@app.get("/api/custom-presets")
def api_get_custom_presets():
    return jsonify({"presets": load_custom_presets()})


@app.post("/api/custom-presets")
def api_save_custom_preset():
    if not request.is_json:
        return jsonify({"error": "expected JSON body"}), 400
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return jsonify({"error": "expected a JSON object"}), 400
    name = str(body.get("name") or "").strip()
    if not name or len(name) > 60:
        return jsonify({"error": "name required (1-60 characters)"}), 400
    values = body.get("values")
    if not isinstance(values, dict):
        return jsonify({"error": "values must be an object"}), 400
    cleaned, errors = coerce_config_values(values)
    if errors:
        return jsonify({"error": "; ".join(errors)}), 400
    # credentials/machine-specific paths never survive into a saved preset
    for k in PRESET_EXCLUDED:
        cleaned.pop(k, None)
    if not cleaned:
        return jsonify({"error": "nothing savable in values"}), 400
    presets = load_custom_presets()
    presets[name] = cleaned
    save_custom_presets(presets)
    return jsonify({"ok": True})


@app.delete("/api/custom-presets/<name>")
def api_delete_custom_preset(name):
    presets = load_custom_presets()
    if name not in presets:
        return jsonify({"error": "preset not found"}), 404
    del presets[name]
    save_custom_presets(presets)
    return jsonify({"ok": True})


@app.get("/api/health")
def api_health():
    """FFmpeg availability plus encoder-probe progress. The UI blocks on this:
    without FFmpeg the app is dead, so the reason must be visible."""
    st = ffmpeg_status(force=request.args.get("force") == "1")
    return jsonify({
        "ffmpeg": st["ok"],
        "ffmpeg_path": st["path"],
        "ffmpeg_version": st["version"],
        "encoders": {"status": ENCODER_PROBE_STATE["status"],
                     **AVAILABLE_ENCODERS},
    })


def _candidate_ffmpeg_dirs() -> list[Path]:
    """Every plausible place ffmpeg lives on Windows, in preference order."""
    out: list[Path] = []

    def add(p) -> None:
        if not p:
            return
        try:
            path = Path(p)
        except (TypeError, ValueError):
            return
        if path not in out:
            out.append(path)

    which = shutil.which("ffmpeg")
    if which:
        add(Path(which).parent)
    cfg_path = str(load_config().get("ffmpegPath", "") or "")
    if cfg_path:
        p = Path(cfg_path)
        add(p if p.is_absolute() else PROGRAM_DIR / p)
    add(PROGRAM_DIR / "ffmpeg" / "bin")
    add(PROGRAM_DIR / "ffmpeg")
    local = os.environ.get("LOCALAPPDATA")
    if local:
        packages = Path(local) / "Microsoft" / "WinGet" / "Packages"
        try:
            for base in packages.glob("Gyan.FFmpeg*"):
                for sub in base.glob("**/bin"):
                    add(sub)
        except OSError:
            pass
    add(Path("C:/ffmpeg/bin"))
    pf = os.environ.get("ProgramFiles")
    if pf:
        add(Path(pf) / "ffmpeg" / "bin")
    return out


@app.post("/api/ffmpeg/detect")
def api_ffmpeg_detect():
    """Find FFmpeg installs and validate each one. The browser cannot return an
    arbitrary folder path, so Detect + a text field is the only honest UX."""
    ff_exe = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    probe_exe = "ffprobe.exe" if os.name == "nt" else "ffprobe"
    candidates = []
    for d in _candidate_ffmpeg_dirs():
        ff = d / ff_exe
        if not ff.is_file():
            continue
        valid, version = False, ""
        try:
            r = subprocess.run([str(ff), "-version"], capture_output=True,
                               text=True, timeout=8)
            valid = r.returncode == 0
            version = ((r.stdout or "").splitlines() or [""])[0].strip()
        except Exception:
            valid = False
        candidates.append({
            "path": str(d),
            "valid": valid and (d / probe_exe).is_file(),
            "version": version,
        })
    current = get_bins()[0]
    return jsonify({"candidates": candidates, "current": current})


def check_for_update() -> None:
    """One-shot GitHub Releases check (opt-out via `updateCheck`). Never raises -
    offline machines must not see a startup delay or an error."""
    if not load_config().get("updateCheck", True):
        return
    try:
        r = requests.get(
            "https://api.github.com/repos/georgelucian01/Clip_Creator_For_Discord"
            "/releases/latest",
            timeout=6, headers={"Accept": "application/vnd.github+json"})
        if r.status_code != 200:
            return
        tag = str(r.json().get("tag_name") or "").lstrip("vV")
        if not tag:
            return
        UPDATE_STATE.update({"latest": tag, "url": r.json().get("html_url"),
                             "checked": time.time(), "error": None})
    except Exception as e:
        UPDATE_STATE["error"] = str(e)


def _version_tuple(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v)[:3])


@app.get("/api/version")
def api_version():
    latest = UPDATE_STATE.get("latest")
    newer = bool(latest and _version_tuple(latest) > _version_tuple(APP_VERSION))
    return jsonify({"version": APP_VERSION, "latest": latest,
                    "update_available": newer,
                    "url": UPDATE_STATE.get("url"),
                    "checked": UPDATE_STATE.get("checked")})


def _stored_at(p: Path) -> float:
    """When a file entered the app. A recording imported from the library is a
    hard link that keeps its original (old) mtime, so uploads are dated by the
    millisecond timestamp their name starts with."""
    m = re.match(r"(\d{13})_", p.name)
    return int(m[1]) / 1000 if m else p.stat().st_mtime


def _prune_stale_work_dirs() -> None:
    """Remove encode folders left behind by a crash. A day of slack keeps clear
    of another running copy of the app."""
    for p in OUTPUT_DIR.glob(".clip_*"):
        with contextlib.suppress(OSError):
            if p.is_dir() and p.stat().st_mtime < time.time() - 86400:
                shutil.rmtree(p, ignore_errors=True)


def _prune_dir(d: Path, cutoff: float, removed: list[int]) -> None:
    try:
        entries = list(d.iterdir())
    except OSError:
        return
    for p in entries:
        try:
            if p.is_file() and (_stored_at(p) if d == UPLOAD_DIR
                                else p.stat().st_mtime) < cutoff:
                p.unlink()
                removed[0] += 1
        except OSError:
            pass


def cleanup_old_files() -> None:
    """Delete stale files. Outputs/thumbnails follow `cleanupDays`; uploads follow
    the shorter `retainUploadsDays` (default 2, 0 = keep until manual cleanup)
    because a retained source is only useful for a quick re-edit."""
    cfg = load_config()
    _prune_stale_work_dirs()
    removed = [0]
    out_days = int(cfg.get("cleanupDays", 14) or 0)
    if out_days > 0:
        cutoff = time.time() - out_days * 86400
        for d in (OUTPUT_DIR, THUMB_DIR):
            _prune_dir(d, cutoff, removed)
    up_days = int(cfg.get("retainUploadsDays", 2) or 0)
    if up_days > 0:
        _prune_dir(UPLOAD_DIR, time.time() - up_days * 86400, removed)
    if removed[0]:
        log.info("cleanup: removed %d stale file(s)", removed[0])


def startup_fast() -> None:
    """Cheap, synchronous startup: config migration, cleanup, restored jobs."""
    migrate_config_file()
    cleanup_old_files()
    restore_jobs()


def startup_async() -> None:
    """Start the slow work (encoder validation, update check) off the request
    path so the server binds and answers immediately."""
    def _run() -> None:
        ensure_encoders_probed()
        check_for_update()
    threading.Thread(target=_run, daemon=True, name="startup-probe").start()


def startup() -> None:
    """Back-compat entry point: the fast half synchronously, the slow half in
    the background. Called by main()/launcher, never at import time."""
    startup_fast()
    startup_async()


def create_app(testing: bool = False) -> Flask:
    if testing:
        app.config["TESTING"] = True
    return app


def _preferred_port(host: str, preferred: int) -> int:
    """Same fallback logic as launcher.py: use the preferred port if it is
    free, otherwise let the OS assign one."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((host, preferred))
            return preferred
        except OSError:
            pass
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((host, 0))
        return s.getsockname()[1]


def main(host: str = "127.0.0.1", preferred: int = 5000,
         open_browser: bool = False) -> None:
    startup()
    port = _preferred_port(host, preferred)
    print(f"Clip Creator running at http://{host}:{port}/ (Ctrl+C to stop)")
    if port != preferred:
        print(f"  (port {preferred} was in use - using port {port} instead)")
    if open_browser:
        import webbrowser
        threading.Timer(1.0, lambda: webbrowser.open(f"http://{host}:{port}/")).start()
    if FROZEN:
        # The shipped exe must not expose the Werkzeug development server.
        try:
            from waitress import serve
            serve(app, host=host, port=port, threads=8)
            return
        except ImportError:
            log.warning("waitress not installed - falling back to the dev server")
    app.run(host=host, port=port, debug=False, threaded=True, use_reloader=False)


if __name__ == "__main__":
    main()
