"""Locations used by the source checkout and by the packaged onedir app."""
from __future__ import annotations

import ctypes
import os
import sys
import tempfile
from ctypes import wintypes
from pathlib import Path


APP_NAME = "实时转写"
_DATA_DIR: Path | None = None


def resource_dir() -> Path:
    """Directory that contains bundled read-only resources."""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parent


def data_dir() -> Path:
    """Writable per-user data (settings and imported model registry)."""
    global _DATA_DIR
    if _DATA_DIR is not None:
        return _DATA_DIR
    override = os.environ.get("LIVE_TRANSCRIBE_DATA_DIR")
    if override:
        path = Path(override)
        path.mkdir(parents=True, exist_ok=True)
    elif getattr(sys, "frozen", False):
        base = os.environ.get("LOCALAPPDATA") or str(Path.home())
        candidates = [
            Path(base) / "LiveTranscribe",
            Path(os.environ.get("APPDATA") or str(Path.home())) / "LiveTranscribe",
            Path(tempfile.gettempdir()) / "LiveTranscribe",
        ]
        path = None
        last_error: OSError | None = None
        for candidate in candidates:
            try:
                candidate.mkdir(parents=True, exist_ok=True)
                probe = candidate / f".write_test_{os.getpid()}"
                probe.write_text("ok", encoding="utf-8")
                probe.unlink()
                path = candidate
                break
            except OSError as exc:
                last_error = exc
        if path is None:
            raise last_error or OSError("找不到可写的设置目录")
    else:
        path = Path(__file__).resolve().parent / "userdata"
        path.mkdir(parents=True, exist_ok=True)
    _DATA_DIR = path
    return path


def documents_dir() -> Path:
    """The user's real Documents folder (works with redirected folders)."""
    buf = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
    try:
        # CSIDL_PERSONAL = 5, SHGFP_TYPE_CURRENT = 0
        if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0 and buf.value:
            return Path(buf.value)
    except Exception:
        pass
    return Path.home() / "Documents"


def transcripts_dir() -> Path:
    override = os.environ.get("LIVE_TRANSCRIPTS_DIR")
    if override:
        path = Path(override)
        path.mkdir(parents=True, exist_ok=True)
        return path
    preferred = documents_dir() / "实时转写记录"
    try:
        preferred.mkdir(parents=True, exist_ok=True)
        return preferred
    except OSError:
        # Restricted or redirected Documents folder: keep records with app data.
        fallback = data_dir() / "transcripts"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback


def builtin_model_dir() -> Path:
    return resource_dir() / "models" / "sensevoice-int8"


def vad_model_path() -> Path:
    return resource_dir() / "models" / "silero_vad.onnx"
