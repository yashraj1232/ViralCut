"""Dynamic, PyInstaller-frozen-safe configuration for Aftercut Pro."""
from __future__ import annotations

import json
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
    """Resolve a writable AftercutPro user data directory with safe fallbacks."""
    candidates: list[Path] = []
    override_home = os.environ.get("AFTERCUT_HOME")
    if override_home:
        candidates.append(Path(override_home))
    if os.name == "nt":
        profile = os.environ.get("USERPROFILE") or os.environ.get("HOME")
        if profile:
            candidates.append(Path(profile) / "Documents" / "AftercutPro")
        local_app = os.environ.get("LOCALAPPDATA")
        if local_app:
            candidates.append(Path(local_app) / "AftercutPro")
    else:
        candidates.append(Path.home() / "Documents" / "AftercutPro")
    override_data = os.environ.get("AFTERCUT_DATA")
    if override_data:
        candidates.append(Path(override_data).resolve().parent / "aftercut_home")
    candidates.append(_bundle_root() / "user_data")

    for target in candidates:
        try:
            target.mkdir(parents=True, exist_ok=True)
            probe = target / ".write_probe"
            probe.write_text("", encoding="utf-8")
            probe.unlink(missing_ok=True)
            return target
        except OSError:
            continue
    raise PermissionError("Could not find a writable directory for AftercutPro user data.")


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

# AI Engine Settings (Cloud APIs + Offline Local Ollama)
AI_SETTINGS_FILE = USER_DATA_ROOT / "ai_settings.json"
AI_PROVIDER = os.getenv("AI_PROVIDER", "ollama").lower().strip()

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
OPENAI_BASE_URL = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4o-mini")

ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
ANTHROPIC_MODEL = os.getenv("ANTHROPIC_MODEL", "claude-3-5-sonnet-latest")

_RAW_OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434").rstrip("/")
OLLAMA_BASE_URL = _RAW_OLLAMA_URL[: -len("/api/generate")] if _RAW_OLLAMA_URL.endswith("/api/generate") else _RAW_OLLAMA_URL
OLLAMA_URL = f"{OLLAMA_BASE_URL}/api/generate"
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "llama3.2:3b")


def load_ai_settings() -> dict[str, str]:
    """Load persisted local AI provider settings merged over env defaults."""
    defaults = {
        "provider": AI_PROVIDER if AI_PROVIDER in {"ollama", "gemini", "openai", "anthropic"} else "ollama",
        "ollama_url": OLLAMA_BASE_URL,
        "ollama_model": OLLAMA_MODEL,
        "gemini_api_key": GEMINI_API_KEY,
        "gemini_model": GEMINI_MODEL,
        "openai_api_key": OPENAI_API_KEY,
        "openai_base_url": OPENAI_BASE_URL,
        "openai_model": OPENAI_MODEL,
        "anthropic_api_key": ANTHROPIC_API_KEY,
        "anthropic_model": ANTHROPIC_MODEL,
    }
    if not AI_SETTINGS_FILE.is_file():
        return defaults
    try:
        saved = json.loads(AI_SETTINGS_FILE.read_text(encoding="utf-8"))
        if isinstance(saved, dict):
            for key in defaults:
                if key in saved and saved[key] is not None:
                    defaults[key] = str(saved[key]).strip()
    except (OSError, ValueError):
        pass
    if defaults["ollama_url"].endswith("/api/generate"):
        defaults["ollama_url"] = defaults["ollama_url"][: -len("/api/generate")]
    defaults["ollama_url"] = defaults["ollama_url"].rstrip("/") or "http://localhost:11434"
    defaults["openai_base_url"] = defaults["openai_base_url"].rstrip("/") or "https://api.openai.com/v1"
    if defaults["provider"] not in {"ollama", "gemini", "openai", "anthropic"}:
        defaults["provider"] = "ollama"
    return defaults


def save_ai_settings(updates: dict[str, object]) -> dict[str, str]:
    """Persist AI settings locally in Documents/AftercutPro/ai_settings.json."""
    current = load_ai_settings()
    allowed = set(current.keys())
    for key, value in updates.items():
        if key not in allowed or value is None:
            continue
        text = str(value).strip()
        # Empty API key string leaves existing key unchanged unless explicitly cleared
        if key.endswith("_api_key") and text == "":
            continue
        current[key] = text
    for clear_key in updates.get("clear_keys", []) if isinstance(updates.get("clear_keys"), list) else []:
        if isinstance(clear_key, str) and clear_key in current and clear_key.endswith("_api_key"):
            current[clear_key] = ""
    if current["ollama_url"].endswith("/api/generate"):
        current["ollama_url"] = current["ollama_url"][: -len("/api/generate")]
    current["ollama_url"] = current["ollama_url"].rstrip("/") or "http://localhost:11434"
    current["openai_base_url"] = current["openai_base_url"].rstrip("/") or "https://api.openai.com/v1"
    if current["provider"] not in {"ollama", "gemini", "openai", "anthropic"}:
        current["provider"] = "ollama"
    AI_SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = AI_SETTINGS_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(current, indent=2), encoding="utf-8")
    tmp.replace(AI_SETTINGS_FILE)
    return current


def public_ai_settings() -> dict[str, object]:
    """Return non-secret AI settings view safe to send to the frontend."""
    cfg = load_ai_settings()
    return {
        "provider": cfg["provider"],
        "ollama_url": cfg["ollama_url"],
        "ollama_model": cfg["ollama_model"],
        "gemini_model": cfg["gemini_model"],
        "has_gemini_key": bool(cfg["gemini_api_key"]),
        "openai_base_url": cfg["openai_base_url"],
        "openai_model": cfg["openai_model"],
        "has_openai_key": bool(cfg["openai_api_key"]),
        "anthropic_model": cfg["anthropic_model"],
        "has_anthropic_key": bool(cfg["anthropic_api_key"]),
    }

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
