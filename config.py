"""Dynamic, PyInstaller-frozen-safe configuration for Aftercut Pro."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import sys


def _bundle_root() -> Path:
    """Resolve bundled read-only assets whether running from source or PyInstaller."""
    frozen_base = getattr(sys, "_MEIPASS", None)
    if frozen_base:
        return Path(frozen_base).resolve()
    return Path(__file__).resolve().parent


def _user_documents_dir() -> Path:
    """Resolve the user's writable Documents/AftercutPro directory cleanly across OSes."""
    if os.name == "nt":
        profile = os.environ.get("USERPROFILE") or os.environ.get("HOME")
        base = Path(profile) / "Documents" if profile else Path.home() / "Documents"
    else:
        base = Path.home() / "Documents"
    target = base / "AftercutPro"
    target.mkdir(parents=True, exist_ok=True)
    return target


def _load_env_file(env_path: Path) -> None:
    if not env_path.is_file():
        return
    try:
        for raw in env_path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
    except OSError:
        pass


ROOT = _bundle_root()
IS_FROZEN = bool(getattr(sys, "frozen", False))

# Read-only bundled directories (safe inside sys._MEIPASS)
MODELS_DIR = ROOT / "models"
TOOLS_DIR = ROOT / "tools"
ASSETS_DIR = ROOT / "assets"
MEMES_DIR = ASSETS_DIR / "memes"
OVERLAYS_DIR = ASSETS_DIR / "overlays"
BIN_DIR = ROOT / "bin"
FRONTEND_DIR = ROOT / "frontend"
STATIC_DIR = ROOT / "static"
DEMO_VIDEO = ROOT / "demo" / "coastal-run.mp4"

# Writable per-user workspace directories
USER_DATA_ROOT = _user_documents_dir()
RECORDINGS_DIR = Path(os.environ.get("AFTERCUT_DATA") or (USER_DATA_ROOT / "recordings")).resolve()
RUNTIME_DIR = USER_DATA_ROOT / "runtime"
EXPORTS_DIR = USER_DATA_ROOT / "exports"

for _folder in (RECORDINGS_DIR, RUNTIME_DIR, EXPORTS_DIR):
    _folder.mkdir(parents=True, exist_ok=True)

# Load .env from either user folder or source root (never override explicit env vars)
_load_env_file(USER_DATA_ROOT / ".env")
_load_env_file(Path(__file__).resolve().parent / ".env")


def resolve_binary(name: str, bundled_filename: str | None = None) -> str | None:
    """Locate a tool inside bundled bin/ or tools/ first, falling back to system PATH."""
    exe_name = bundled_filename or (f"{name}.exe" if os.name == "nt" else name)
    for folder in (BIN_DIR, TOOLS_DIR):
        candidate = folder / exe_name
        if candidate.is_file():
            return str(candidate.resolve())
        plain = folder / name
        if plain.is_file():
            return str(plain.resolve())
    return shutil.which(name)


FFMPEG_BIN = resolve_binary("ffmpeg", "ffmpeg.exe" if os.name == "nt" else "ffmpeg")
FFPROBE_BIN = resolve_binary("ffprobe", "ffprobe.exe" if os.name == "nt" else "ffprobe")
YTDLP_BIN = resolve_binary("yt-dlp", "yt-dlp.exe" if os.name == "nt" else "yt-dlp")

# Whisper Tiny English + Silero VAD models
WHISPER_MODEL = MODELS_DIR / "ggml-tiny.en-q5_1.bin"
SILERO_VAD_MODEL = MODELS_DIR / "ggml-silero-v5.1.2.bin"

# Server & Media Limits
HOST = os.getenv("AFTERCUT_HOST", "127.0.0.1")
PORT = int(os.getenv("AFTERCUT_PORT", "8766"))
MAX_UPLOAD_BYTES = int(os.getenv("MAX_UPLOAD_BYTES", str(8 * 1024 ** 3)))
MAX_YOUTUBE_BYTES = int(os.getenv("MAX_YOUTUBE_BYTES", str(2 * 1024 ** 3)))
MAX_DURATION_SEC = int(os.getenv("MAX_DURATION_SEC", str(3 * 60 * 60)))
ENCODER = os.getenv("VIDEO_ENCODER", "auto").lower()

# AI Engine Settings (BYOK Cloud Gemini + Offline Local Ollama)
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-helium")
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434/api/generate")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "gemma4:2b")

SUPPORTED_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm", ".m4v"}
SUPPORTED_FORMATS = "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm"
CROP_MODES = {"follow_motion", "auto", "center", "manual", "blurred_fill", "fit"}
VIRAL_PRESETS = {"clean", "vip_slowmo_4k", "attitude_phonk", "sad_cinematic"}
CAPTION_STYLES = {"hormozi_bounce", "karaoke_highlight", "neon_gaming_glow", "impact_shake", "minimal_box"}
ASPECT_RATIOS = {"9:16", "16:9"}


def normalize_crop_mode(mode: str) -> str:
    """Accept both Aftercut Pro names and legacy studio aliases."""
    mapping = {
        "follow_motion": "follow_motion",
        "auto": "follow_motion",
        "center": "center",
        "manual": "manual",
        "blurred_fill": "blurred_fill",
        "fit": "blurred_fill",
    }
    if mode not in mapping:
        raise ValueError(f"Unsupported crop mode: {mode}")
    return mapping[mode]
