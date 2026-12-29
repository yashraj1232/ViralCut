"""Aftercut Pro local HTTP & API server (127.0.0.1:8766)."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import math
import mimetypes
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
from threading import RLock, Thread
from time import time
from urllib.error import URLError
from urllib.parse import unquote, urlsplit
from urllib.request import urlopen
from uuid import uuid4
import webbrowser
import zipfile

import config
from core_engine import media_core
from viral_engine import ai_brain, fx_and_memes

IDENTIFIER = r"[0-9a-f]{32}"
CLIP_FILE = r"(?:clip-\d+|preview-[0-9a-f]{32}|export-[0-9a-f]{32})\.(?:mp4|jpg|srt)"
MIME_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".srt": "application/x-subrip; charset=utf-8",
    ".mp4": "video/mp4",
    ".ttf": "font/ttf",
    ".webp": "image/webp",
    ".png": "image/png",
    ".jpg": "image/jpeg",
}


class ApiError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _validate_num(value, low: float, high: float, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high:
        raise ApiError(f"{label} must be between {low} and {high}.", 400)
    return float(value)


def _parse_analysis_settings(values: dict) -> dict:
    if not isinstance(values, dict):
        raise ApiError("Invalid analysis settings.")
    length = _validate_num(values.get("length", 12), 5, 300, "Clip length")
    count = int(_validate_num(values.get("count", 3), 1, 15, "Clip count"))
    profile = str(values.get("profile", "balanced"))
    if profile not in {"balanced", "action", "reactions"}:
        raise ApiError("Choose a valid highlight focus profile.")
    aspect_ratio = str(values.get("aspect_ratio", values.get("aspectRatio", "9:16")))
    if aspect_ratio not in config.ASPECT_RATIOS:
        aspect_ratio = "9:16"
    captions = bool(values.get("captions", True))
    return {"length": length, "count": count, "profile": profile, "captions": captions, "aspect_ratio": aspect_ratio}


class StudioState:
    def __init__(self, data_dir: Path):
        self.data = data_dir
        self.data.mkdir(parents=True, exist_ok=True)
        self.support = media_core.capabilities()
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="aftercut-pro")
        self.lock = RLock()
        self.projects: dict[str, dict] = {}
        self.renders: dict[str, dict] = {}
        for meta in self.data.glob("*/project.json"):
            if not re.fullmatch(IDENTIFIER, meta.parent.name):
                continue
            try:
                project = json.loads(meta.read_text(encoding="utf-8"))
                if isinstance(project, dict) and project.get("id") == meta.parent.name:
                    if project.get("state") in {"queued", "analyzing", "downloading", "exporting"}:
                        project["state"] = "error"
                        project["message"] = "Processing was interrupted by a restart."
                    self.projects[project["id"]] = project
            except (OSError, ValueError):
                continue

    def _persist(self, project_id: str) -> None:
        target = self.data / project_id / "project.json"
        temp = target.with_suffix(".json.tmp")
        temp.write_text(json.dumps(self.projects[project_id], ensure_ascii=False), encoding="utf-8")
        temp.replace(target)

    def update(self, project_id: str, **fields) -> dict:
        with self.lock:
            self.projects[project_id].update(fields)
            self._persist(project_id)
            return dict(self.projects[project_id])

    def get(self, project_id: str) -> dict:
        with self.lock:
            if project_id not in self.projects:
                raise ApiError("Recording not found.", 404)
            return dict(self.projects[project_id])

    def history(self) -> list[dict]:
        with self.lock:
            items = sorted(self.projects.values(), key=lambda p: p.get("created", 0), reverse=True)[:100]
            return [{k: p.get(k) for k in ("id", "name", "state", "created", "demo")} for p in items]

    def create_project(self, project_id: str, name: str, source_name: str, params: dict, size: int, demo: bool = False, youtube_url: str = "") -> dict:
        with self.lock:
            self.projects[project_id] = {
                "id": project_id,
                "name": name,
                "source": source_name,
                "size": size,
                "demo": demo,
                "youtube": youtube_url,
                "settings": params,
                "created": time(),
                "state": "queued",
                "progress": 2,
                "message": "Queued for analysis",
            }
            self._persist(project_id)
            snapshot = dict(self.projects[project_id])
        self.pool.submit(self._run_analysis, project_id)
        return snapshot

    def _run_analysis(self, project_id: str) -> None:
        project = self.get(project_id)
        directory = self.data / project_id
        try:
            if project.get("youtube"):
                self.update(project_id, state="downloading", progress=3, message="Connecting to YouTube")
                saved, title, size = media_core.download_youtube(
                    project["youtube"],
                    directory,
                    lambda p, m: self.update(project_id, progress=p, message=m),
                )
                self.update(project_id, source=saved, name=title, size=size)
                project = self.get(project_id)

            self.update(project_id, state="analyzing", progress=10, message="Analyzing highlights")
            result = media_core.analyze_recording(
                directory,
                directory / project["source"],
                project["settings"],
                self.support,
                lambda p, m, **extras: self.update(project_id, progress=p, message=m, **extras),
            )
            self.update(project_id, state="ready", progress=100, message="Highlights ready", **result)
        except Exception as exc:
            print(f"[AftercutPro] Analysis {project_id}: {exc}", file=sys.stderr, flush=True)
            msg = str(exc) if isinstance(exc, (media_core.MediaError, RuntimeError, ValueError)) else "Could not analyze this recording."
            self.update(project_id, state="error", message=msg[:240])

    def queue_render(self, options: dict) -> dict:
        project_id = str(options.get("projectId") or options.get("project_id") or "")
        if not re.fullmatch(IDENTIFIER, project_id):
            raise ApiError("Valid projectId is required.", 400)
        project = self.get(project_id)
        if project["state"] != "ready":
            raise ApiError("Wait for analysis to finish before rendering.", 409)
        clip_id = int(options.get("clipId") or options.get("clip_id") or 1)
        clip = next((c for c in project.get("clips", []) if c["id"] == clip_id), None)
        if not clip:
            raise ApiError("Clip not found.", 404)

        duration = float(project["sourceInfo"]["duration"])
        start = _validate_num(options.get("start", clip["start"]), 0.0, duration, "Start")
        end = _validate_num(options.get("end", clip["end"]), 0.0, duration, "End")
        if not 0.49 <= end - start <= 300.01:
            raise ApiError("Select a clip between 0.5 seconds and 5 minutes.")

        mode = str(options.get("mode", clip.get("mode", "follow_motion")))
        if mode not in config.CROP_MODES:
            raise ApiError("Invalid crop mode.")
        aspect_ratio = str(options.get("aspect_ratio", options.get("aspectRatio", clip.get("aspect_ratio", "9:16"))))
        if aspect_ratio not in config.ASPECT_RATIOS:
            aspect_ratio = "9:16"
        style = str(options.get("style", clip.get("style", "clean")))
        if style not in config.VIRAL_PRESETS:
            raise ApiError("Invalid viral style preset.")
        caption_style = str(options.get("caption_style", options.get("captionStyle", clip.get("caption_style", "hormozi_bounce"))))
        if caption_style not in config.CAPTION_STYLES:
            caption_style = "hormozi_bounce"
        pan = _validate_num(options.get("pan", clip.get("pan", 0.5)), 0.0, 1.0, "Horizontal position")
        quality = int(options.get("quality", 1080))
        if quality not in {640, 720, 1080}:
            raise ApiError("Resolution must be 640, 720, or 1080.")
        burn = bool(options.get("burn", True))
        srt_text = str(options.get("srt", clip.get("srt", "")))
        if len(srt_text) > 14000:
            raise ApiError("Caption text is too long.")
        opening_hook = str(options.get("opening_hook", clip.get("opening_hook", "")))[:80]
        overlay = str(options.get("overlay", ""))[:120]
        meme_cues = options.get("meme_cues", clip.get("meme_cues", []))
        if not isinstance(meme_cues, list):
            meme_cues = []

        try:
            cues = media_core.parse_srt_cues(srt_text, end - start, strict=True) if srt_text.strip() else []
        except media_core.MediaError as exc:
            raise ApiError(str(exc), 400) from exc

        render_id = uuid4().hex
        preview = quality == 640
        op = {"id": render_id, "project": project_id, "state": "queued", "message": "Queued to render"}
        settings = {
            "start": start,
            "end": end,
            "mode": mode,
            "aspect_ratio": aspect_ratio,
            "pan": pan,
            "style": style,
            "caption_style": caption_style,
            "burn": burn,
            "srt": media_core.format_srt(cues),
            "cues": cues if burn else [],
            "opening_hook": opening_hook if burn else "",
            "overlay": overlay,
            "meme_cues": meme_cues,
        }
        with self.lock:
            self.renders[render_id] = op
        self.pool.submit(self._run_render, render_id, project, clip_id, settings, cues, quality, preview)
        return dict(op)

    def _run_render(self, render_id: str, project: dict, clip_id: int, settings: dict, cues: list, quality: int, preview: bool) -> None:
        project_id = project["id"]
        directory = self.data / project_id
        name = f"{'preview' if preview else 'export'}-{render_id}"
        with self.lock:
            self.renders[render_id].update(state="rendering", message="Encoding viral 9:16 video")
        try:
            track_file = directory / "track.json"
            energy_file = directory / "energy.json"
            track = json.loads(track_file.read_text(encoding="utf-8")) if track_file.is_file() else []
            energies = json.loads(energy_file.read_text(encoding="utf-8")) if energy_file.is_file() else []
            media_core.render_clip(
                directory,
                directory / project["source"],
                track,
                energies,
                settings,
                f"{name}.mp4",
                resolution=quality,
                preview=preview,
            )
            if preview:
                thumb = f"{name}.jpg"
                media_core.extract_poster(directory, f"{name}.mp4", min(0.4, (settings["end"] - settings["start"]) / 2), thumb)
                with self.lock:
                    updated = [
                        {
                            **c,
                            "start": settings["start"],
                            "end": settings["end"],
                            "mode": settings["mode"],
                            "aspect_ratio": settings["aspect_ratio"],
                            "pan": settings["pan"],
                            "style": settings["style"],
                            "caption_style": settings["caption_style"],
                            "burn": settings["burn"],
                            "opening_hook": settings["opening_hook"],
                            "preview": f"{name}.mp4",
                            "poster": thumb,
                        }
                        if c["id"] == clip_id
                        else c
                        for c in self.projects[project_id]["clips"]
                    ]
                    self.projects[project_id]["clips"] = updated
                    self._persist(project_id)
            srt_name = ""
            if cues and not preview:
                srt_name = f"{name}.srt"
                (directory / srt_name).write_text(settings["srt"], encoding="utf-8")
            with self.lock:
                self.renders[render_id].update(state="ready", message="Render complete", video=f"{name}.mp4", srt=srt_name)
        except Exception as exc:
            print(f"[AftercutPro] Render {render_id}: {exc}", file=sys.stderr, flush=True)
            with self.lock:
                self.renders[render_id].update(state="error", message="Rendering failed. Check your FFmpeg build and clip settings.")


class AftercutProHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "AftercutPro"

    @property
    def studio(self) -> StudioState:
        return self.server.studio  # type: ignore[attr-defined]

    def log_message(self, *_):
        pass

    def _send_json(self, payload, status: int = 200, head: bool = False) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if not head:
            self.wfile.write(body)

    def _read_json(self) -> dict:
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError as exc:
            raise ApiError("Invalid Content-Length.", 411) from exc
        if not 0 < size <= 64_000:
            raise ApiError("Invalid JSON request size.", 413)
        try:
            parsed = json.loads(self.rfile.read(size).decode("utf-8"))
        except (ValueError, UnicodeError) as exc:
            raise ApiError("Invalid JSON payload.", 400) from exc
        if not isinstance(parsed, dict):
            raise ApiError("JSON body must be an object.", 400)
        return parsed

    def _send_file(self, path: Path, head: bool = False, attachment: str | None = None) -> None:
        if not path.is_file():
            raise ApiError("File not found.", 404)
        total = path.stat().st_size
        first, last = 0, total - 1
        range_header = self.headers.get("Range")
        if range_header:
            match = re.fullmatch(r"bytes=(\d{0,19})-(\d{0,19})", range_header)
            if match and match.group(1):
                first = int(match.group(1))
                last = min(last, int(match.group(2))) if match.group(2) else last
            elif match and match.group(2):
                first = max(0, total - int(match.group(2)))
            else:
                first = total
            if first > last:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{total}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
        self.send_response(206 if range_header else 200)
        ctype = MIME_TYPES.get(path.suffix.lower()) or mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(last - first + 1))
        if range_header:
            self.send_header("Content-Range", f"bytes {first}-{last}/{total}")
        if attachment:
            self.send_header("Content-Disposition", f'attachment; filename="{attachment}"')
        self.end_headers()
        if not head:
            with path.open("rb") as fh:
                fh.seek(first)
                rem = last - first + 1
                while rem > 0:
                    chunk = fh.read(min(rem, 256 * 1024))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    rem -= len(chunk)

    def _handle_upload(self) -> dict:
        size = int(self.headers.get("Content-Length", "0"))
        if not 0 < size <= config.MAX_UPLOAD_BYTES:
            raise ApiError("Recording exceeds the upload size limit.", 413)
        name = unquote(self.headers.get("X-Filename", "")).replace("\\", "/").split("/")[-1]
        suffix = Path(name).suffix.lower()
        if suffix not in config.SUPPORTED_EXTENSIONS:
            raise ApiError("Choose an MP4, MOV, MKV, WebM, or M4V recording.")
        params = _parse_analysis_settings(json.loads(self.headers.get("X-Analysis", "{}")))
        project_id = uuid4().hex
        directory = self.studio.data / project_id
        directory.mkdir(parents=True, exist_ok=True)
        saved = f"source{suffix}"
        target = directory / saved
        try:
            with target.open("xb") as fh:
                rem = size
                while rem > 0:
                    chunk = self.rfile.read(min(rem, 1024 ** 2))
                    if not chunk:
                        raise ApiError("Upload ended early.")
                    fh.write(chunk)
                    rem -= len(chunk)
        except Exception:
            shutil.rmtree(directory, ignore_errors=True)
            raise
        return self.studio.create_project(project_id, name, saved, params, size, demo=False)

    def _dispatch(self, head: bool = False) -> None:
        parts = urlsplit(self.path)
        route = parts.path

        if self.command == "POST":
            if route == "/api/youtube":
                body = self._read_json()
                url = media_core.canonical_youtube_url(str(body.get("url") or ""))
                params = _parse_analysis_settings(body.get("settings") or {})
                project_id = uuid4().hex
                (self.studio.data / project_id).mkdir(parents=True, exist_ok=True)
                self._send_json(self.studio.create_project(project_id, "YouTube recording", "", params, 0, youtube_url=url), 202)
                return
            if route == "/api/upload":
                self._send_json(self._handle_upload(), 202)
                return
            if route == "/api/demo":
                params = _parse_analysis_settings(self._read_json())
                if not config.DEMO_VIDEO.is_file():
                    raise ApiError("Bundled demo video is missing.", 404)
                project_id = uuid4().hex
                directory = self.studio.data / project_id
                directory.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(config.DEMO_VIDEO, directory / "source.mp4")
                self._send_json(
                    self.studio.create_project(project_id, "Coastal Run · Sample Gameplay.mp4", "source.mp4", params, config.DEMO_VIDEO.stat().st_size, demo=True),
                    202,
                )
                return
            if route == "/api/ai/settings":
                body = self._read_json()
                config.save_ai_settings(body)
                self._send_json(config.public_ai_settings(), 200)
                return
            if route == "/api/ai/test":
                body = self._read_json()
                result = ai_brain.test_connection(
                    mode=body.get("provider") or body.get("mode") or None,
                    api_key=body.get("api_key") or None,
                    base_url=body.get("base_url") or body.get("openai_base_url") or None,
                    ollama_url=body.get("ollama_url") or None,
                    model=body.get("model") or None,
                )
                self._send_json(result, 200)
                return
            if route == "/api/ai-enhance":
                body = self._read_json()
                result = ai_brain.generate_viral_package(
                    english_srt=str(body.get("english_srt") or body.get("srt") or ""),
                    game_title=str(body.get("game_title") or "Gameplay"),
                    clip_duration=float(body.get("clip_duration") or 12.0),
                    mode=body.get("mode") or body.get("provider") or None,
                    api_key=body.get("api_key") or None,
                    ollama_url=body.get("ollama_url") or None,
                    base_url=body.get("base_url") or body.get("openai_base_url") or None,
                    model=body.get("model") or None,
                )
                project_id = str(body.get("project_id") or "")
                clip_id = body.get("clip_id")
                if re.fullmatch(IDENTIFIER, project_id) and isinstance(clip_id, int):
                    proj = self.studio.get(project_id)
                    updated = [
                        {**c, **result} if c["id"] == clip_id else c
                        for c in proj.get("clips", [])
                    ]
                    self.studio.update(project_id, clips=updated)
                self._send_json(result, 200)
                return
            if route == "/api/render":
                body = self._read_json()
                self._send_json(self.studio.queue_render(body), 202)
                return
            match = re.fullmatch(rf"/api/projects/({IDENTIFIER})/clips/(\d{{1,2}})/render", route)
            if match:
                body = self._read_json()
                body["projectId"] = match.group(1)
                body["clipId"] = int(match.group(2))
                self._send_json(self.studio.queue_render(body), 202)
                return
            raise ApiError("Endpoint not found.", 404)

        if route == "/api/health":
            ai_cfg = config.public_ai_settings()
            self._send_json(
                {
                    "app": "Aftercut Pro",
                    "available": bool(self.studio.support.get("ffmpeg")),
                    **self.studio.support,
                    "demo": config.DEMO_VIDEO.is_file(),
                    "maxBytes": config.MAX_UPLOAD_BYTES,
                    "ollamaUrl": ai_cfg["ollama_url"],
                    "ollamaModel": ai_cfg["ollama_model"],
                    "geminiModel": ai_cfg["gemini_model"],
                    "hasServerGeminiKey": bool(ai_cfg["has_gemini_key"]),
                    "ai": ai_cfg,
                    "assets": fx_and_memes.list_available_assets(),
                },
                head=head,
            )
            return
        if route == "/api/ai/status":
            ai_cfg = config.public_ai_settings()
            ollama = ai_brain.list_ollama_models(str(ai_cfg["ollama_url"]))
            self._send_json({"settings": ai_cfg, "ollama": ollama}, head=head)
            return
        if route == "/api/ai/settings":
            self._send_json(config.public_ai_settings(), head=head)
            return
        if route == "/api/account":
            self._send_json({"local": True, "signedIn": False, "user": None, "credits": None}, head=head)
            return
        if route == "/api/download-local":
            buf = io.BytesIO()
            skip_dirs = {".git", "node_modules", "__pycache__", "recordings", "dist", "build", ".venv", "venv"}
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
                for item in config.ROOT.rglob("*"):
                    if not item.is_file():
                        continue
                    rel = item.relative_to(config.ROOT)
                    if any(part in skip_dirs for part in rel.parts):
                        continue
                    if rel.name == ".env" or item.suffix == ".pyc":
                        continue
                    zf.write(item, arcname=f"Aftercut-Pro/{rel.as_posix()}")
            data = buf.getvalue()
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Disposition", 'attachment; filename="Aftercut-Pro-Local.zip"')
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            if not head:
                self.wfile.write(data)
            return
        if route == "/api/assets":
            self._send_json(fx_and_memes.list_available_assets(), head=head)
            return
        if route == "/api/projects":
            self._send_json(self.studio.history(), head=head)
            return
        if match := re.fullmatch(rf"/api/projects/({IDENTIFIER})", route):
            self._send_json(self.studio.get(match.group(1)), head=head)
            return
        if match := re.fullmatch(rf"/api/renders/({IDENTIFIER})", route):
            with self.studio.lock:
                op = dict(self.studio.renders.get(match.group(1), {}))
            if not op:
                raise ApiError("Render not found.", 404)
            self._send_json(op, head=head)
            return
        if match := re.fullmatch(rf"/media/({IDENTIFIER})/({CLIP_FILE})", route):
            project = self.studio.get(match.group(1))
            filename = match.group(2)
            attachment = None
            if parts.query == "download":
                stem = re.sub(r"[^a-z0-9]+", "-", Path(project["name"]).stem.lower()).strip("-")[:50] or "clip"
                attachment = f"aftercut-pro-{stem}-{filename}"
            self._send_file(self.studio.data / match.group(1) / filename, head=head, attachment=attachment)
            return
        if match := re.fullmatch(r"/static/([A-Za-z0-9._-]+)", route):
            self._send_file(config.STATIC_DIR / match.group(1), head=head)
            return
        if match := re.fullmatch(r"/src/services/([A-Za-z0-9._-]+\.js)", route):
            self._send_file(config.ROOT / "src" / "services" / match.group(1), head=head)
            return
        if route in {"/classic", "/aftercut-studio"}:
            self._send_file(config.STATIC_DIR / "index.html", head=head)
            return
        if route == "/site":
            self._send_file(config.STATIC_DIR / "site.html", head=head)
            return
        if route in {"/", "/studio", "/index.html"}:
            self._send_file(config.FRONTEND_DIR / "index.html", head=head)
            return
        raise ApiError("Page not found.", 404)

    def _run(self, head: bool = False) -> None:
        try:
            self._dispatch(head=head)
        except (ApiError, ai_brain.AIBrainError) as exc:
            status = exc.status if isinstance(exc, ApiError) else 502
            self._send_json({"error": str(exc)}, status=status, head=head)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=400, head=head)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            self.close_connection = True
        except Exception as exc:
            print(f"[AftercutPro] Server error: {exc}", file=sys.stderr, flush=True)
            self._send_json({"error": "Unexpected local error occurred."}, status=500, head=head)

    def do_GET(self) -> None:
        self._run(head=False)

    def do_HEAD(self) -> None:
        self._run(head=True)

    def do_POST(self) -> None:
        self._run(head=False)


def _is_aftercut_running(host: str, port: int) -> bool:
    try:
        with urlopen(f"http://{host}:{port}/api/health", timeout=1.5) as resp:
            return b"Aftercut Pro" in resp.read()
    except (URLError, OSError, ValueError):
        return False


def _pick_port(host: str, preferred: int) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind((host, preferred))
            return preferred
        except OSError:
            sock.bind((host, 0))
            return int(sock.getsockname()[1])


def _find_chromium_app_binary() -> str | None:
    if os.name == "nt":
        candidates = [
            Path(os.environ.get("ProgramFiles(x86)", "")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
            Path(os.environ.get("ProgramFiles", "")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
            Path(os.environ.get("ProgramFiles", "")) / "Google" / "Chrome" / "Application" / "chrome.exe",
            Path(os.environ.get("LocalAppData", "")) / "Google" / "Chrome" / "Application" / "chrome.exe",
        ]
        for path in candidates:
            if path.is_file():
                return str(path)
    for name in ("msedge", "microsoft-edge", "google-chrome", "chromium"):
        found = shutil.which(name)
        if found:
            return found
    return None


def _open_app_window(url: str, title: str = "Aftercut Pro") -> None:
    """Open URL as a standalone desktop app window (Edge/Chrome --app), falling back to browser."""
    browser = _find_chromium_app_binary()
    if browser:
        try:
            subprocess.Popen(
                [browser, f"--app={url}", "--window-size=1360,860", "--disable-extensions"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return
        except OSError:
            pass
    webbrowser.open(url)


def main() -> None:
    parser = argparse.ArgumentParser(description="Aftercut Pro Local Studio Server")
    parser.add_argument("--host", default=config.HOST)
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--open", action="store_true", help="Open the studio in the browser")
    parser.add_argument("--app", action="store_true", help="Open the studio as a standalone desktop app window")
    parser.add_argument("--classic", action="store_true", help="Open the classic Aftercut Studio UI (/classic)")
    args = parser.parse_args()

    requested_port = args.port if args.port is not None else config.PORT
    route_suffix = "/classic" if args.classic else "/"
    desktop_mode = args.app or config.IS_FROZEN

    if _is_aftercut_running(args.host, requested_port):
        url = f"http://{args.host}:{requested_port}{route_suffix}"
        print(f"Aftercut Pro is already running at {url}", flush=True)
        if desktop_mode:
            _open_app_window(url)
        elif args.open:
            webbrowser.open(url)
        return

    port = requested_port if args.port is not None else _pick_port(args.host, requested_port)
    studio = StudioState(config.RECORDINGS_DIR)
    server = ThreadingHTTPServer((args.host, port), AftercutProHandler)
    server.daemon_threads = True
    server.studio = studio  # type: ignore[attr-defined]

    url = f"http://{args.host}:{port}{route_suffix}"
    print(f"Aftercut Pro running at {url}", flush=True)
    print(f"Recordings folder: {config.RECORDINGS_DIR}", flush=True)
    print(f"FFmpeg: {'ready' if studio.support['ffmpeg'] else 'missing'} | Speech: {'ready' if studio.support['speech'] else 'manual only'}", flush=True)

    if desktop_mode:
        try:
            import webview  # type: ignore[import-not-found]
        except ImportError:
            webview = None
        if webview is not None:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                webview.create_window("Aftercut Pro", url, width=1360, height=860, min_size=(960, 640))
                webview.start()
            finally:
                server.shutdown()
                studio.pool.shutdown(wait=False)
                server.server_close()
            return
        _open_app_window(url)
    elif args.open:
        webbrowser.open(url)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nAftercut Pro stopped.")
    finally:
        studio.pool.shutdown(wait=False)
        server.server_close()


if __name__ == "__main__":
    main()
