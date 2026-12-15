"""Direct USB / MTP discovery and file extraction for DJI RC 2 and DJI Air 3S."""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.config import settings

# Known DJI USB Vendor/Product IDs
DJI_USB_VID = "2ca3"
DJI_RC2_PID = "1021"  # DJI RC 2 (KATMAI-IDP) MTP + ADB

RC2_RELATIVE_FLIGHTRECORD = Path("Android/data/dji.go.v5/files/FlightRecord")
LOG_EXTENSIONS = {".txt", ".srt", ".csv"}
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}


@dataclass
class DetectedDevice:
    kind: str  # "rc2_mtp", "rc2_mounted", "air3s_storage"
    label: str
    connection: str  # "MTP (libmtp)", "USB Storage / Mount"
    path: str | None = None
    usb_id: str | None = None
    available_logs: int = 0
    available_images: int = 0
    details: str = ""


@dataclass
class SyncResult:
    device_label: str
    copied_logs: list[Path] = field(default_factory=list)
    copied_images: list[Path] = field(default_factory=list)
    skipped_existing: int = 0
    errors: list[str] = field(default_factory=list)


def _candidate_mount_roots() -> list[Path]:
    """Return candidate removable/MTP mount roots across Linux, macOS, and Windows."""
    roots: list[Path] = []
    sys_name = platform.system()

    if sys_name == "Linux":
        user = os.getenv("USER", "")
        for base in (
            Path(f"/media/{user}"),
            Path(f"/run/media/{user}"),
            Path(f"/run/user/{os.getuid()}/gvfs"),
            Path("/mnt"),
        ):
            if base.exists():
                try:
                    roots.extend([p for p in base.iterdir() if p.is_dir()])
                except PermissionError:
                    pass
    elif sys_name == "Darwin":
        vol = Path("/Volumes")
        if vol.exists():
            roots.extend([p for p in vol.iterdir() if p.is_dir()])
    elif sys_name == "Windows":
        for letter in "DEFGHIJKLMNOPQRSTUVWXYZ":
            drive = Path(f"{letter}:/")
            if drive.exists():
                roots.append(drive)

    return roots


def _find_rc2_flightrecord_dir(root: Path) -> Path | None:
    direct = root / RC2_RELATIVE_FLIGHTRECORD
    if direct.is_dir():
        return direct
    for sub in ("Internal shared storage", "Internal storage", "Almacenamiento interno compartido"):
        cand = root / sub / RC2_RELATIVE_FLIGHTRECORD
        if cand.is_dir():
            return cand
    return None


def _find_air3s_dcim_dir(root: Path) -> Path | None:
    dcim = root / "DCIM"
    if dcim.is_dir():
        # Verify DJI media folders or DJI_* files exist
        try:
            for item in dcim.iterdir():
                if item.is_dir() and ("DJI" in item.name.upper() or "MEDIA" in item.name.upper()):
                    return dcim
        except PermissionError:
            pass
    return None


def _detect_rc2_via_lsusb() -> str | None:
    """Detect DJI RC 2 (2ca3:1021) or other DJI USB devices via lsusb on Linux."""
    if not shutil.which("lsusb"):
        return None
    try:
        out = subprocess.check_output(["lsusb"], text=True, timeout=4, stderr=subprocess.DEVNULL)
        for line in out.splitlines():
            if f"{DJI_USB_VID}:{DJI_RC2_PID}" in line.lower():
                return line.strip()
            if f"{DJI_USB_VID}:" in line.lower():
                return line.strip()
    except Exception:
        return None
    return None


def _list_mtp_flightrecords() -> list[tuple[str, str]]:
    """Use libmtp's mtp-files to enumerate FlightRecord_*.txt IDs on a USB-connected DJI RC 2."""
    if not shutil.which("mtp-files"):
        return []
    try:
        out = subprocess.check_output(
            ["mtp-files"], text=True, timeout=20, stderr=subprocess.DEVNULL
        )
    except Exception:
        return []

    found: list[tuple[str, str]] = []
    current_id: str | None = None
    for line in out.splitlines():
        id_m = re.search(r"File ID:\s*(\d+)", line)
        if id_m:
            current_id = id_m.group(1)
            continue
        name_m = re.search(r"Filename:\s*(.+)", line)
        if name_m and current_id:
            fname = name_m.group(1).strip()
            if fname.startswith("FlightRecord_") and fname.endswith(".txt"):
                found.append((current_id, fname))
            current_id = None
    return found


def detect_connected_devices() -> list[DetectedDevice]:
    """Scan USB/MTP, configured folders, and mounted drives for DJI RC 2 and DJI Air 3S."""
    devices: list[DetectedDevice] = []
    seen_paths: set[str] = set()

    # 1. Explicit configured paths (.env)
    if settings.rc2_flight_record_path:
        p = Path(settings.rc2_flight_record_path).expanduser()
        if p.is_dir():
            logs = [f for f in p.iterdir() if f.is_file() and f.suffix.lower() in LOG_EXTENSIONS]
            devices.append(
                DetectedDevice(
                    kind="rc2_mounted",
                    label="DJI RC 2 (Ruta configurada)",
                    connection="Carpeta local / Montaje USB",
                    path=str(p),
                    available_logs=len(logs),
                    details="Ruta definida en RC2_FLIGHT_RECORD_PATH",
                )
            )
            seen_paths.add(str(p.resolve()))

    if settings.air3s_dcim_path:
        p = Path(settings.air3s_dcim_path).expanduser()
        if p.is_dir():
            imgs = [f for f in p.rglob("*") if f.is_file() and f.suffix.lower() in IMAGE_EXTENSIONS]
            srts = [f for f in p.rglob("*") if f.is_file() and f.suffix.lower() == ".srt"]
            devices.append(
                DetectedDevice(
                    kind="air3s_storage",
                    label="DJI Air 3S (Ruta DCIM configurada)",
                    connection="Almacenamiento USB / microSD",
                    path=str(p),
                    available_logs=len(srts),
                    available_images=len(imgs),
                    details="Ruta definida en AIR3S_DCIM_PATH",
                )
            )
            seen_paths.add(str(p.resolve()))

    # 2. Auto-mounted volumes / SD cards
    for root in _candidate_mount_roots():
        rc2_dir = _find_rc2_flightrecord_dir(root)
        if rc2_dir and str(rc2_dir.resolve()) not in seen_paths:
            logs = [
                f
                for f in rc2_dir.iterdir()
                if f.is_file() and f.name.startswith("FlightRecord_") and f.suffix.lower() == ".txt"
            ]
            devices.append(
                DetectedDevice(
                    kind="rc2_mounted",
                    label=f"DJI RC 2 ({root.name})",
                    connection="USB / MTP montado",
                    path=str(rc2_dir),
                    available_logs=len(logs),
                    details="Carpeta FlightRecord detectada automáticamente",
                )
            )
            seen_paths.add(str(rc2_dir.resolve()))

        dcim_dir = _find_air3s_dcim_dir(root)
        if dcim_dir and str(dcim_dir.resolve()) not in seen_paths:
            imgs = [
                f for f in dcim_dir.rglob("*") if f.is_file() and f.suffix.lower() in IMAGE_EXTENSIONS
            ]
            srts = [f for f in dcim_dir.rglob("*") if f.is_file() and f.suffix.lower() == ".srt"]
            devices.append(
                DetectedDevice(
                    kind="air3s_storage",
                    label=f"DJI Air 3S / microSD ({root.name})",
                    connection="Almacenamiento USB / microSD",
                    path=str(dcim_dir),
                    available_logs=len(srts),
                    available_images=len(imgs),
                    details="Carpeta DCIM del DJI Air 3S detectada automáticamente",
                )
            )
            seen_paths.add(str(dcim_dir.resolve()))

    # 3. Direct Linux MTP detection (when GVFS cannot mount DJI RC 2 2ca3:1021)
    usb_line = _detect_rc2_via_lsusb()
    if usb_line and not any(d.kind == "rc2_mounted" for d in devices):
        has_mtp = bool(shutil.which("mtp-files") and shutil.which("mtp-getfile"))
        mtp_logs = _list_mtp_flightrecords() if has_mtp else []
        devices.append(
            DetectedDevice(
                kind="rc2_mtp",
                label="DJI RC 2 (USB MTP directo)",
                connection="MTP (libmtp)" if has_mtp else "USB detectado (instalar mtp-tools)",
                usb_id=f"{DJI_USB_VID}:{DJI_RC2_PID}",
                available_logs=len(mtp_logs),
                details=usb_line,
            )
        )

    return devices


def sync_from_folder(
    source_path: str,
    dest_logs_dir: Path,
    dest_media_dir: Path,
) -> SyncResult:
    """Copy new FlightRecord_*.txt, .SRT, .CSV and aerial images from a mounted RC 2 or Air 3S folder."""
    src = Path(source_path).expanduser()
    if not src.exists():
        raise FileNotFoundError(f"La ruta '{source_path}' no existe o el dispositivo fue desconectado.")

    result = SyncResult(device_label=str(src))
    dest_logs_dir.mkdir(parents=True, exist_ok=True)
    dest_media_dir.mkdir(parents=True, exist_ok=True)

    for item in src.rglob("*"):
        if not item.is_file():
            continue
        # Skip massive aircraft black-box .DAT folders
        if "MCDatFlightRecords" in item.parts or "si_cache" in item.parts:
            continue

        ext = item.suffix.lower()
        if ext in LOG_EXTENSIONS:
            target = dest_logs_dir / item.name
            if target.exists() and target.stat().st_size == item.stat().st_size:
                result.skipped_existing += 1
                continue
            try:
                shutil.copy2(item, target)
                result.copied_logs.append(target)
            except Exception as exc:
                result.errors.append(f"{item.name}: {exc}")
        elif ext in IMAGE_EXTENSIONS:
            target = dest_media_dir / item.name
            if target.exists() and target.stat().st_size == item.stat().st_size:
                result.skipped_existing += 1
                continue
            try:
                shutil.copy2(item, target)
                result.copied_images.append(target)
            except Exception as exc:
                result.errors.append(f"{item.name}: {exc}")

    return result


def sync_rc2_via_libmtp(dest_logs_dir: Path) -> SyncResult:
    """Download new FlightRecord_*.txt files directly from DJI RC 2 over libmtp (Linux)."""
    if not shutil.which("mtp-getfile"):
        raise RuntimeError(
            "No se encontró 'mtp-getfile'. Instalá libmtp en Linux con: sudo apt-get install mtp-tools"
        )

    result = SyncResult(device_label="DJI RC 2 (USB MTP)")
    dest_logs_dir.mkdir(parents=True, exist_ok=True)
    files = _list_mtp_flightrecords()

    for file_id, fname in files:
        target = dest_logs_dir / fname
        if target.exists() and target.stat().st_size > 0:
            result.skipped_existing += 1
            continue
        try:
            subprocess.run(
                ["mtp-getfile", file_id, str(target)],
                check=True,
                timeout=60,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
            )
            result.copied_logs.append(target)
        except Exception as exc:
            result.errors.append(f"{fname}: {exc}")

    return result


def device_to_dict(d: DetectedDevice) -> dict[str, Any]:
    return {
        "kind": d.kind,
        "label": d.label,
        "connection": d.connection,
        "path": d.path,
        "usb_id": d.usb_id,
        "available_logs": d.available_logs,
        "available_images": d.available_images,
        "details": d.details,
    }
