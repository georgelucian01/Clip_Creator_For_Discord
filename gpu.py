"""GPU detection and GPU-resident ("zero-copy") pipelines.

Everything here is vendor plumbing with no Flask or job state, so it can be
tested on any machine. app.py decides *when* to use a pipeline; the startup
probe decides *whether* a pipeline really works on this PC.
"""
from __future__ import annotations

import os
import re

VENDOR_IDS = {"10DE": "nvidia", "1002": "amd", "1022": "amd", "8086": "intel"}
VENDORS = ("nvidia", "amd", "intel")


def vendor_of(device_id: str, name: str = "") -> str:
    """Vendor from a PCI id such as `PCI\\VEN_10DE&DEV_2C05`, else the name."""
    m = re.search(r"VEN_([0-9A-F]{4})", (device_id or "").upper())
    if m:
        return VENDOR_IDS.get(m[1], "")
    low = (name or "").lower()
    if "nvidia" in low or "geforce" in low:
        return "nvidia"
    if "radeon" in low or low.startswith("amd"):
        return "amd"
    return "intel" if "intel" in low else ""


def friendly_driver(vendor: str, version: str) -> str:
    """NVIDIA's public version is the last five digits of the Windows one:
    32.0.15.7680 is what everybody calls 576.80."""
    digits = re.sub(r"\D", "", version or "")
    if vendor == "nvidia" and len(digits) >= 5:
        return f"{int(digits[-5:-2])}.{digits[-2:]}"
    return version or ""


def list_gpus() -> list[dict]:
    """Display adapters present right now: [{name, vendor, driver}]. Uses the
    Win32 API rather than WMI (instant, no PowerShell). Never raises."""
    if os.name != "nt":
        return []
    try:
        return _list_gpus_windows()
    except Exception:
        return []


def _list_gpus_windows() -> list[dict]:
    import ctypes
    import winreg
    from ctypes import wintypes

    class DisplayDevice(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD),
                    ("DeviceName", wintypes.WCHAR * 32),
                    ("DeviceString", wintypes.WCHAR * 128),
                    ("StateFlags", wintypes.DWORD),
                    ("DeviceID", wintypes.WCHAR * 128),
                    ("DeviceKey", wintypes.WCHAR * 128)]

    out: list[dict] = []
    seen: set[str] = set()
    for i in range(64):
        dev = DisplayDevice()
        dev.cb = ctypes.sizeof(dev)
        if not ctypes.windll.user32.EnumDisplayDevicesW(None, i, ctypes.byref(dev), 0):
            break
        vendor = vendor_of(dev.DeviceID, dev.DeviceString)
        # one entry per monitor output - and virtual displays have no vendor
        if not vendor or dev.DeviceID in seen:
            continue
        seen.add(dev.DeviceID)
        driver = ""
        key = re.sub(r"^\\Registry\\Machine\\", "", dev.DeviceKey, flags=re.I)
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as k:
                driver = str(winreg.QueryValueEx(k, "DriverVersion")[0])
        except OSError:
            pass
        out.append({"name": dev.DeviceString.strip(), "vendor": vendor,
                    "driver": friendly_driver(vendor, driver)})
    return out


def fingerprint(gpus: list[dict]) -> str:
    """Changes when a card is swapped or its driver updated - either one can
    turn an encoder on or off, so cached probe results must not survive it."""
    return "|".join(sorted(f"{g['name']}@{g['driver']}" for g in gpus)) or "none"


# ---------- zero-copy pipelines ----------
# Decode, scale and encode without the frames ever visiting system memory.
_PIPELINES = {
    "nvidia": (["-hwaccel", "cuda", "-hwaccel_output_format", "cuda"],
               "scale_cuda={w}:{h}:interp_algo=lanczos:format={fmt}"),
    "amd": (["-hwaccel", "amf", "-hwaccel_output_format", "amf"],
            "vpp_amf=w={w}:h={h}:format={fmt}:scale_type=bicubic"),
    "intel": (["-hwaccel", "qsv", "-hwaccel_output_format", "qsv"],
              "vpp_qsv=w={w}:h={h}:format={fmt}"),
}
# Codecs every supported vendor decodes in fixed-function hardware.
_GPU_DECODABLE = {"h264", "hevc", "av1", "vp9"}


def encoder_vendor(encoder: str) -> str:
    return {"nvenc": "nvidia", "amf": "amd", "qsv": "intel"}.get(
        encoder.rsplit("_", 1)[-1], "")


def pipeline_input_args(vendor: str) -> list[str]:
    return list(_PIPELINES[vendor][0])


def scale_filter(vendor: str, w: int, h: int, ten_bit: bool) -> str:
    return _PIPELINES[vendor][1].format(w=w, h=h, fmt="p010le" if ten_bit else "nv12")


def source_supported(info: dict) -> bool:
    """Only sources the fixed-function decoders take: 4:2:0, and no rotation
    flag (ffmpeg's auto-rotate is a CPU filter)."""
    pix = info.get("pix_fmt", "")
    if info.get("rotation") or info.get("codec") not in _GPU_DECODABLE:
        return False
    if pix not in ("yuv420p", "yuvj420p", "nv12", "yuv420p10le", "p010le"):
        return False
    return not (info.get("codec") == "h264" and "10" in pix)


def translate_filters(vfx: list[str], vendor: str, info: dict,
                      ten_bit: bool) -> list[str] | None:
    """The CPU filter chain rewritten for GPU frames, or None when a step has
    no GPU equivalent (crop, denoise, saturation, tone-mapping)."""
    out: list[str] = []
    scaled = False
    for f in vfx:
        name = f.split("=", 1)[0]
        if name in ("fps", "setsar"):
            out.append(f)
        elif name == "scale" and not scaled:
            w, h = (int(v) for v in f.split("=", 1)[1].split(":")[:2])
            if w < 0:       # -2: keep the aspect ratio, rounded to even
                w = max(2, round(info["width"] * h / info["height"] / 2) * 2)
            out.append(scale_filter(vendor, w, h, ten_bit))
            scaled = True
        else:
            return None
    if not scaled and ten_bit != bool(info.get("ten_bit")):
        # no resize, but the bit depth still has to change
        out.append(scale_filter(vendor, info["width"], info["height"], ten_bit))
    return out
