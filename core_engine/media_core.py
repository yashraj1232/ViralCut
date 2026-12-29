"""Core media tools for Aftercut Pro: YouTube import, highlight scoring, 9:16 reframing, and local Whisper."""
from __future__ import annotations

from array import array
from contextlib import contextmanager
from fractions import Fraction
import json
import math
import os
from pathlib import Path
import re
import shutil
import statistics
import subprocess
import tempfile
from typing import Any, Callable
from urllib.parse import parse_qs, urlsplit

import config

SAMPLE_RATE_FPS = 4
FRAME_W = 64
FRAME_H = 36
AUDIO_SAMPLE_RATE = 4000
_NVENC_AVAILABLE: bool | None = None


class MediaError(Exception):
    """Raised when media inspection, analysis, transcription, or rendering fails."""


def _creation_flags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def run_command(executable: str, args: list[Any], cwd: Path | None = None, timeout: int = 2400) -> bytes:
    """Execute a media subprocess safely with bounded timeout and stderr capture."""
    result = subprocess.run(
        [executable, *map(str, args)],
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        timeout=timeout,
        creationflags=_creation_flags(),
        check=False,
    )
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", "replace").strip()[-1600:]
        raise MediaError(detail or f"{Path(executable).name} exited with code {result.returncode}.")
    return result.stdout


def source_options(source_path: str | Path) -> list[str]:
    return [
        "-protocol_whitelist",
        "file,pipe",
        "-format_whitelist",
        config.SUPPORTED_FORMATS,
        "-i",
        str(source_path),
    ]


def ffmpeg(args: list[Any], cwd: Path | None = None, timeout: int = 2400) -> bytes:
    if not config.FFMPEG_BIN:
        raise MediaError("FFmpeg was not found. Place ffmpeg.exe in bin/ or install it on PATH.")
    return run_command(config.FFMPEG_BIN, ["-hide_banner", "-nostdin", "-loglevel", "error", "-y", *args], cwd=cwd, timeout=timeout)


def capabilities() -> dict[str, Any]:
    """Detect available FFmpeg filters, H.264 encoder, yt-dlp binary, and Whisper models."""
    if not config.FFMPEG_BIN or not config.FFPROBE_BIN:
        return {"ffmpeg": False, "speech": False, "youtube": False, "nvenc": False}
    try:
        filters = run_command(config.FFMPEG_BIN, ["-hide_banner", "-filters"], timeout=20).decode("utf-8", "replace")
        encoders = run_command(config.FFMPEG_BIN, ["-hide_banner", "-encoders"], timeout=20).decode("utf-8", "replace")
    except (MediaError, subprocess.TimeoutExpired):
        return {"ffmpeg": False, "speech": False, "youtube": False, "nvenc": False}

    has_ass = bool(re.search(r"\bass\s+V->V", filters))
    has_x264 = "libx264 " in encoders
    has_whisper = bool(config.WHISPER_MODEL.is_file() and re.search(r"\bwhisper\s+A->A", filters))
    return {
        "ffmpeg": has_ass and has_x264,
        "speech": has_whisper,
        "youtube": bool(config.YTDLP_BIN),
        "nvenc": nvenc_available() if has_x264 else False,
    }


def nvenc_available() -> bool:
    global _NVENC_AVAILABLE
    if _NVENC_AVAILABLE is None:
        try:
            ffmpeg(["-f", "lavfi", "-i", "color=s=128x128:d=0.1", "-c:v", "h264_nvenc", "-f", "null", os.devnull], timeout=15)
            _NVENC_AVAILABLE = True
        except (MediaError, subprocess.TimeoutExpired):
            _NVENC_AVAILABLE = False
    return _NVENC_AVAILABLE


# ---------------------------------------------------------------------------
# YouTube Importer (yt-dlp up to 1080p)
# ---------------------------------------------------------------------------

def canonical_youtube_url(value: str) -> str:
    """Validate and normalize a single public YouTube video link."""
    if not isinstance(value, str) or len(value) > 2000:
        raise ValueError("Paste a valid YouTube video link.")
    raw = value.strip()
    if "://" not in raw:
        raw = "https://" + raw
    parts = urlsplit(raw)
    if parts.scheme not in {"http", "https"} or parts.username or parts.password or parts.port:
        raise ValueError("Paste a valid YouTube video link.")
    host = parts.hostname or ""
    if host == "youtu.be":
        video_id = parts.path.strip("/")
    elif host in {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"}:
        segments = parts.path.strip("/").split("/")
        video_id = (
            parse_qs(parts.query).get("v", [""])[0]
            if parts.path == "/watch"
            else segments[1]
            if len(segments) == 2 and segments[0] in {"shorts", "live", "embed"}
            else ""
        )
    else:
        raise ValueError("Use a youtube.com or youtu.be video link.")
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
        raise ValueError("The link must point to a single YouTube video.")
    return f"https://www.youtube.com/watch?v={video_id}"


def download_youtube(
    url: str,
    directory: Path,
    progress_cb: Callable[[int, str], None],
    max_duration: int = config.MAX_DURATION_SEC,
    max_bytes: int = config.MAX_YOUTUBE_BYTES,
) -> tuple[str, str, int]:
    """Download a completed public YouTube video (up to 1080p) into directory/source.mkv."""
    if not config.YTDLP_BIN:
        raise RuntimeError("yt-dlp is missing from tools/ and PATH.")
    url = canonical_youtube_url(url)
    ffmpeg_dir = str(Path(config.FFMPEG_BIN).parent) if config.FFMPEG_BIN else ""
    base = [
        config.YTDLP_BIN,
        "--ignore-config",
        "--no-playlist",
        "--no-colors",
        "--socket-timeout",
        "25",
        "--retries",
        "2",
        "--fragment-retries",
        "2",
        "--js-runtimes",
        "node",
    ]
    if ffmpeg_dir:
        base.extend(["--ffmpeg-location", ffmpeg_dir])

    progress_cb(3, "Reading YouTube video metadata")
    meta_proc = subprocess.run(
        [*base, "--skip-download", "--dump-single-json", url],
        capture_output=True,
        timeout=150,
        creationflags=_creation_flags(),
        check=False,
    )
    if meta_proc.returncode != 0:
        raise RuntimeError("Could not read this YouTube video. It may be private, restricted, or require sign-in.")
    details = json.loads(meta_proc.stdout.decode("utf-8", "replace"))
    duration = details.get("duration")
    if details.get("is_live") or details.get("live_status") == "is_upcoming":
        raise RuntimeError("Live and upcoming streams cannot be imported yet.")
    if not duration or not 0.5 <= float(duration) <= min(config.MAX_DURATION_SEC, max_duration):
        raise RuntimeError("The video exceeds the configured duration limit.")
    if shutil.disk_usage(directory).free < max_bytes + 512 * 1024 ** 2:
        raise RuntimeError("Insufficient disk space to download this YouTube video.")

    progress_cb(8, "Downloading YouTube video (up to 1080p)")
    dl_proc = subprocess.run(
        [
            *base,
            "--no-progress",
            "--max-filesize",
            str(max_bytes),
            "--format",
            "bv*[height<=1080]+ba/b[height<=1080]",
            "--merge-output-format",
            "mkv",
            "--remux-video",
            "mkv",
            "--output",
            str(directory / "source.%(ext)s"),
            url,
        ],
        capture_output=True,
        timeout=3600,
        creationflags=_creation_flags(),
        check=False,
    )
    source = directory / "source.mkv"
    if dl_proc.returncode != 0 or not source.is_file():
        raise RuntimeError("YouTube download failed. Try again or use another public video link.")
    size = source.stat().st_size
    if size > max_bytes:
        source.unlink(missing_ok=True)
        raise RuntimeError("Downloaded file exceeds the configured size limit.")
    title = str(details.get("title") or "YouTube recording")[:240]
    return source.name, title, size


# ---------------------------------------------------------------------------
# Metadata Probe & Signal Extraction
# ---------------------------------------------------------------------------

def describe(path: Path) -> dict[str, Any]:
    """Probe duration, rotated dimensions, FPS, and audio presence via FFprobe."""
    if not config.FFPROBE_BIN:
        raise MediaError("FFprobe is required to inspect video files.")
    try:
        raw = run_command(
            config.FFPROBE_BIN,
            ["-v", "error", *source_options(path), "-show_streams", "-show_format", "-of", "json"],
            timeout=45,
        )
        data = json.loads(raw.decode("utf-8", "replace"))
        streams = data["streams"]
        video = next(s for s in streams if s["codec_type"] == "video" and not s.get("disposition", {}).get("attached_pic"))
        duration = float(video.get("duration") or data["format"]["duration"])
        width, height = int(video["width"]), int(video["height"])
    except (KeyError, ValueError, StopIteration, MediaError, subprocess.TimeoutExpired) as exc:
        raise MediaError("This file could not be read as a supported video recording.") from exc

    if not 0.5 <= duration <= config.MAX_DURATION_SEC or min(width, height) < 2 or max(width, height) > 8192:
        raise MediaError("Use a video between 0.5 seconds and 3 hours, up to 8192px per side.")

    rotation = next((s.get("rotation", 0) for s in video.get("side_data_list", []) if "rotation" in s), 0)
    try:
        sar = float(Fraction(video.get("sample_aspect_ratio", "1:1").replace(":", "/")))
        fps = float(Fraction(video.get("avg_frame_rate", "0")))
    except (ValueError, ZeroDivisionError):
        sar, fps = 1.0, 0.0
    if sar <= 0:
        sar = 1.0
    width = round(width * sar)
    if abs(round(rotation / 90)) % 2:
        width, height = height, width
    return {
        "duration": round(duration, 3),
        "width": width,
        "height": height,
        "fps": round(fps, 1),
        "audio": any(s.get("codec_type") == "audio" for s in streams),
    }


@contextmanager
def _stream_samples(path: Path, options: list[str], chunk_size: int):
    with tempfile.TemporaryFile() as log, subprocess.Popen(
        [
            config.FFMPEG_BIN,
            "-hide_banner",
            "-nostdin",
            "-loglevel",
            "error",
            *source_options(path),
            "-t",
            str(config.MAX_DURATION_SEC),
            *options,
            "pipe:1",
        ],
        stdout=subprocess.PIPE,
        stderr=log,
        creationflags=_creation_flags(),
    ) as process:
        try:
            yield iter(lambda: process.stdout.read(chunk_size), b"")
            if process.wait(timeout=30) != 0:
                log.seek(0)
                raise MediaError(log.read().decode("utf-8", "replace")[-1000:])
        finally:
            if process.poll() is None:
                process.kill()


def motion_track(path: Path) -> list[tuple[float, float, float]]:
    """Extract (motion, cut_score, horizontal_anchor) at 4fps ignoring HUD edge strips."""
    events: list[tuple[float, float, float]] = []
    prior: bytes | None = None
    position = 0.5
    frame_size = FRAME_W * FRAME_H
    counts = [104, 208, 208, 208, 208, 208, 208, 104]
    options = ["-map", "0:V:0", "-an", "-vf", f"fps={SAMPLE_RATE_FPS},scale={FRAME_W}:{FRAME_H}:flags=area,format=gray", "-f", "rawvideo"]

    with _stream_samples(path, options, frame_size) as frames:
        for frame in frames:
            if len(frame) != frame_size:
                break
            if prior is None:
                prior = frame
                events.append((0.0, 0.0, position))
                continue
            changes = [0] * 8
            for y in range(5, FRAME_H - 5):
                row = y * FRAME_W
                for x in range(4, FRAME_W - 4):
                    changes[x // 8] += abs(frame[row + x] - prior[row + x])
            density = [total / count for total, count in zip(changes, counts)]
            delta = sum(changes) / sum(counts)
            mean_shift = abs(sum(frame) - sum(prior)) / frame_size
            cut = min(1.0, max(0.0, (delta - 23.0) / 30.0))
            motion = max(0.0, delta - mean_shift * 0.68) * (1.0 - 0.55 * cut)
            floor = statistics.median(density)
            weights = [max(0.0, value - floor - 2.0) * (0.72 ** abs(i - 3.5)) for i, value in enumerate(density)]
            total = sum(weights)
            anchor = sum((i + 0.5) / 8.0 * w for i, w in enumerate(weights)) / total if total > 8.0 and cut < 0.5 else 0.5
            position += min(0.065, max(-0.065, (anchor - position) * 0.22))
            events.append((motion, cut, round(position, 3)))
            prior = frame
    if not events:
        raise MediaError("No decodable video frames were found.")
    return events


def audio_track(path: Path) -> list[float]:
    """Extract normalized RMS audio energy at 4Hz for spike detection and slow-mo syncing."""
    energies: list[float] = []
    chunk_size = (AUDIO_SAMPLE_RATE // SAMPLE_RATE_FPS) * 2
    with _stream_samples(path, ["-map", "0:a:0", "-vn", "-ac", "1", "-ar", str(AUDIO_SAMPLE_RATE), "-f", "s16le"], chunk_size) as chunks:
        for chunk in chunks:
            pcm = array("h", chunk[: len(chunk) // 2 * 2])
            if pcm:
                energies.append(math.sqrt(sum(v * v for v in pcm) / len(pcm)) / 32768.0)
    return energies


def _percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    return ordered[round((len(ordered) - 1) * fraction)]


def score_highlights(
    track: list[tuple[float, float, float]],
    energies: list[float],
    duration: float,
    length: float,
    count: int,
    profile: str = "balanced",
) -> tuple[list[dict[str, Any]], list[float]]:
    """Rank non-overlapping highlight windows from motion, cut, and audio spike signals."""
    motion = [entry[0] for entry in track]
    motion_base = _percentile(motion, 0.5)
    motion_scale = max(7.0, _percentile(motion, 0.9) - motion_base)
    audio = [energies[i] if i < len(energies) else 0.0 for i in range(len(track))]
    audio_base = _percentile(audio, 0.5)
    audio_scale = max(0.05, _percentile(audio, 0.9) - audio_base)

    weights = {
        "balanced": (0.52, 0.35, 0.13),
        "action": (0.68, 0.24, 0.08),
        "reactions": (0.32, 0.58, 0.10),
    }
    wm, wa, wc = weights.get(profile, weights["balanced"])

    scores: list[float] = []
    signals: list[tuple[float, float, float]] = []
    for i, (movement, cut, _) in enumerate(track):
        baseline = audio[max(0, i - SAMPLE_RATE_FPS * 2) : i]
        local_audio = statistics.median(baseline) if baseline else audio_base
        visual = min(1.3, max(0.0, movement - motion_base * 0.67) / motion_scale)
        loudness = max(0.0, audio[i] - audio_base * 0.75)
        onset = max(0.0, audio[i] - max(0.012, local_audio))
        sound = min(1.3, (0.52 * loudness + 0.48 * onset) / audio_scale)
        scores.append(visual * wm + sound * wa + cut * wc)
        signals.append((visual, sound, cut))

    smoothed = [
        0.34 * score
        + 0.43 * statistics.fmean(scores[max(0, i - 3) : i + 4])
        + 0.23 * statistics.fmean(scores[max(0, i - SAMPLE_RATE_FPS) : i + SAMPLE_RATE_FPS + 1])
        for i, score in enumerate(scores)
    ]

    indices = sorted(range(len(track)), key=lambda i: smoothed[i], reverse=True)
    clips: list[dict[str, Any]] = []
    clip_len = min(length, duration)
    threshold = max(0.105, _percentile(smoothed, 0.55) * 1.33)

    for idx in indices:
        if len(clips) >= count or smoothed[idx] < threshold:
            break
        peak = min(duration, idx / SAMPLE_RATE_FPS)
        start = max(0.0, min(duration - clip_len, peak - clip_len * 0.34))
        end = min(duration, start + clip_len)
        if any(max(0.0, min(end, c["end"]) - max(start, c["start"])) > clip_len * 0.28 for c in clips):
            continue
        moment = signals[max(0, idx - 3) : idx + 4]
        visual, sound, cut = (max(part) for part in zip(*moment))
        if visual >= 0.32 and sound >= 0.35:
            title = "Motion + audio spike"
        elif sound * wa > visual * wm and sound * wa >= cut * wc:
            title = "Audio spike"
        else:
            title = "Scene change" if cut * wc > visual * wm else "Fast movement"
        reasons = [label for val, label in [(visual, "Motion burst"), (sound, "Audio spike"), (cut, "Scene change")] if val >= 0.32]
        clips.append(
            {
                "start": round(start, 3),
                "end": round(end, 3),
                "peak": round(peak, 2),
                "score": round(100 * min(1.0, smoothed[idx] / 1.1)),
                "title": title,
                "reasons": reasons,
            }
        )

    if not clips:
        clips.append(
            {
                "start": 0.0,
                "end": round(clip_len, 3),
                "peak": round(min(clip_len / 2.0, duration), 2),
                "score": 0,
                "title": "Manual review",
                "reasons": ["No strong signal"],
            }
        )

    for index, clip in enumerate(clips, 1):
        clip["id"] = index

    bins = min(120, len(smoothed))
    envelope = [round(max(smoothed[i * len(smoothed) // bins : (i + 1) * len(smoothed) // bins]), 3) for i in range(bins)]
    return clips, envelope


# ---------------------------------------------------------------------------
# SRT Helpers & Local Whisper Tiny + Silero VAD Transcription
# ---------------------------------------------------------------------------

def clock_value(text: str) -> float:
    hours, minutes, seconds = text.replace(",", ".").split(":")
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def format_timestamp(seconds: float, vtt: bool = False) -> str:
    ms = max(0, round(seconds * 1000))
    hours, ms = divmod(ms, 3_600_000)
    minutes, ms = divmod(ms, 60_000)
    sec, ms = divmod(ms, 1000)
    sep = "." if vtt else ","
    return f"{hours:02d}:{minutes:02d}:{sec:02d}{sep}{ms:03d}"


def parse_srt_cues(content: str, duration: float, strict: bool = False) -> list[tuple[float, float, str]]:
    clean = (content or "").strip().lstrip("\ufeff")
    cues: list[tuple[float, float, str]] = []
    for block in re.split(r"\n\s*\n", clean.replace("\r", "")):
        if not block.strip():
            continue
        lines = block.splitlines()
        has_index = len(lines) > 1 and lines[0].strip().isdigit()
        timing_line = lines[1].strip() if has_index else lines[0].strip()
        timing = re.fullmatch(r"(\d{2}:\d{2}:\d{2}[,.]\d{3})\s+-->\s+(\d{2}:\d{2}:\d{2}[,.]\d{3})", timing_line)
        if not timing:
            if strict:
                raise MediaError("Each caption needs an SRT timestamp followed by its text.")
            continue
        start, end = clock_value(timing.group(1)), clock_value(timing.group(2))
        text = " ".join(lines[2:] if has_index else lines[1:]).strip()
        if start >= end or start >= duration or (strict and end > duration + 0.05):
            if strict:
                raise MediaError("Caption timestamps must be in order and inside the clip duration.")
            continue
        if text:
            cues.append((start, min(end, duration), text[:240]))
    return sorted(cues)


def format_srt(cues: list[tuple[float, float, str]], vtt: bool = False) -> str:
    body = "\n\n".join(
        f"{idx}\n{format_timestamp(start, vtt)} --> {format_timestamp(end, vtt)}\n{text}"
        for idx, (start, end, text) in enumerate(cues, 1)
    )
    prefix = "WEBVTT\n\n" if vtt else ""
    return prefix + body + ("\n" if body else "")


def transcribe_clip(source: Path, start: float, length: float) -> list[tuple[float, float, str]]:
    """Run local Whisper Tiny English with Silero VAD via FFmpeg's whisper audio filter."""
    if not config.WHISPER_MODEL.is_file():
        return []
    model_path = config.WHISPER_MODEL.as_posix().replace(":", "\\:")
    vad_clause = ""
    if config.SILERO_VAD_MODEL.is_file():
        vad_path = config.SILERO_VAD_MODEL.as_posix().replace(":", "\\:")
        vad_clause = f":vad_model={vad_path}"
    raw = ffmpeg(
        [
            "-filter_threads",
            "4",
            "-ss",
            f"{start:.3f}",
            "-t",
            f"{length:.3f}",
            *source_options(source),
            "-map",
            "0:a:0",
            "-vn",
            "-af",
            f"whisper=model={model_path}:language=en:queue=20:use_gpu=false:format=srt:destination=-{vad_clause}",
            "-f",
            "null",
            os.devnull,
        ],
        timeout=300,
    )
    return parse_srt_cues(raw.decode("utf-8-sig", "replace"), length)


def refine_caption_onsets(cues: list[tuple[float, float, str]], energies: list[float], clip_start: float) -> list[tuple[float, float, str]]:
    adjusted: list[tuple[float, float, str]] = []
    for start, end, text in cues:
        first = math.ceil((clip_start + start) * SAMPLE_RATE_FPS)
        last = min(len(energies), math.ceil((clip_start + end) * SAMPLE_RATE_FPS))
        audible = next((i for i in range(first, last) if energies[i] > 0.009), None)
        if audible is not None and audible - first >= 2:
            start = max(start, audible / SAMPLE_RATE_FPS - clip_start - 0.125)
        adjusted.append((start, end, text))
    return adjusted


# ---------------------------------------------------------------------------
# 9:16 Portrait Crop Filter Builder
# ---------------------------------------------------------------------------

def crop_curve(track: list[float], start: float, length: float) -> str:
    """Build smoothed FFmpeg horizontal crop expression from tracked motion anchors."""
    if not track:
        return ".5"
    step = 1.5
    points = [min(length, i * step) for i in range(math.ceil(length / step) + 1)]
    positions = []
    for moment in points:
        idx = min(len(track) - 1, round((start + moment) * SAMPLE_RATE_FPS))
        positions.append(statistics.fmean(track[max(0, idx - 3) : idx + 4]))
    expr = f"{positions[0]:.3f}"
    for i, (a, b) in enumerate(zip(points, points[1:])):
        delta = positions[i + 1] - positions[i]
        if abs(delta) >= 0.004 and b > a:
            expr += f"+({delta:.4f})*clip((t-{a:.3f})/{b - a:.3f}\\,0\\,1)"
    return expr


def build_reframe_filter(
    mode: str,
    width: int,
    height: int,
    track: list[float],
    start: float,
    length: float,
    pan: float = 0.5,
    aspect_ratio: str = "9:16",
) -> str:
    """Return the FFmpeg video filtergraph fragment for the requested 9:16 or 16:9 crop mode."""
    normalized = config.normalize_crop_mode(mode)
    base = "scale=trunc(iw*sar/2)*2:trunc(ih/2)*2,setsar=1"
    if normalized == "blurred_fill":
        return (
            f"{base},split[full][fg];"
            f"[full]scale={width}:{height}:force_original_aspect_ratio=increase:"
            f"force_divisible_by=2,crop={width}:{height},gblur=sigma=18,eq=brightness=-0.18[bg];"
            f"[fg]scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2[front];"
            "[bg][front]overlay=(W-w)/2:(H-h)/2,setsar=1,fps=30"
        )
    anchor = (
        crop_curve(track, start, length)
        if normalized == "follow_motion"
        else f"{max(0.0, min(1.0, pan)):.4f}"
        if normalized == "manual"
        else ".5"
    )
    rw, rh = ("16", "9") if aspect_ratio == "16:9" else ("9", "16")
    return (
        f"{base},crop=w='max(2,trunc(min(iw,ih*{rw}/{rh})/2)*2)':"
        f"h='max(2,trunc(min(ih,iw*{rh}/{rw})/2)*2)':"
        f"x='clip(iw*({anchor})-ow/2,0,iw-ow)':y='(ih-oh)/2',scale={width}:{height},setsar=1,fps=30"
    )


def extract_poster(directory: Path, video_filename: str, time_sec: float, output_filename: str) -> None:
    ffmpeg(["-ss", f"{max(0.0, time_sec):.3f}", *source_options(video_filename), "-frames:v", "1", "-q:v", "4", output_filename], cwd=directory)


def render_clip(
    directory: Path,
    source: Path,
    track: list[float],
    energies: list[float],
    settings: dict[str, Any],
    output_filename: str,
    resolution: int = 1080,
    preview: bool = False,
) -> None:
    """Render a vertical 9:16 clip with optional viral FX, Shining Hook, ASS captions, memes, and overlays."""
    from viral_engine import fx_and_memes

    aspect_ratio = "16:9" if str(settings.get("aspect_ratio") or "9:16").strip() == "16:9" else "9:16"
    if aspect_ratio == "16:9":
        width, height = {640: (640, 360), 720: (1280, 720), 1080: (1920, 1080)}[resolution]
        play_x, play_y = 960, 540
    else:
        width, height = {640: (360, 640), 720: (720, 1280), 1080: (1080, 1920)}[resolution]
        play_x, play_y = 540, 960
    start = float(settings["start"])
    end = float(settings["end"])
    length = end - start
    mode = settings.get("mode", "follow_motion")
    pan = float(settings.get("pan", 0.5))
    preset = settings.get("style", "clean")
    cues: list[tuple[float, float, str]] = settings.get("cues", [])
    opening_hook = str(settings.get("opening_hook") or "").strip()
    caption_style = str(settings.get("caption_style") or "hormozi_bounce").strip()
    meme_cues = settings.get("meme_cues") or []
    overlay_name = settings.get("overlay") or ""

    reframe_fg = build_reframe_filter(mode, width, height, track, start, length, pan, aspect_ratio=aspect_ratio)
    fx_fg, audio_fx = fx_and_memes.build_viral_style_filter(preset, energies, start, length, width, height)

    filtergraph = f"[0:V:0]{reframe_fg}"
    if fx_fg:
        filtergraph += f",{fx_fg}"

    ass_file = output_filename.replace(".mp4", ".ass")
    ass_path = directory / ass_file
    if cues or opening_hook:
        ass_content = fx_and_memes.generate_ass_with_shining_hook(
            cues,
            opening_hook=opening_hook,
            caption_style=caption_style,
            play_res_x=play_x,
            play_res_y=play_y,
        )
        ass_path.write_text(ass_content, encoding="utf-8")
        filtergraph += f",ass={ass_file}"

    # Optional green-screen or black-screen overlay
    extra_inputs: list[str] = []
    overlay_filter, overlay_input = fx_and_memes.resolve_overlay_filter(overlay_name, width, height)
    if overlay_filter and overlay_input:
        extra_inputs.extend(["-stream_loop", "-1", "-i", str(overlay_input)])
        filtergraph += f"[base];{overlay_filter.replace('[BASE]', '[base]').replace('[OVR]', '[1:v]')}[out]"
    else:
        filtergraph += ",format=yuv420p[out]"

    audio_map = "[aout]" if audio_fx else "0:a:0?"
    if audio_fx:
        filtergraph += f";[0:a:0]{audio_fx}[aout]"

    temp_name = output_filename.replace(".mp4", ".part.mp4")
    encoding = ["-c:v", "libx264", "-threads", "4", "-preset", "ultrafast" if preview else "veryfast", "-crf", "23" if preview else "20"]
    if not preview and config.ENCODER in {"auto", "nvenc"} and nvenc_available():
        encoding = ["-c:v", "h264_nvenc", "-preset", "p4", "-rc", "vbr", "-cq", "23", "-b:v", "0"]

    try:
        ffmpeg(
            [
                "-ss",
                f"{start:.3f}",
                *source_options(source.name),
                *extra_inputs,
                "-t",
                f"{length:.3f}",
                "-filter_complex_threads",
                "2",
                "-filter_complex",
                filtergraph,
                "-map",
                "[out]",
                "-map",
                audio_map,
                *encoding,
                "-c:a",
                "aac",
                "-b:a",
                "128k",
                "-movflags",
                "+faststart",
                "-map_metadata",
                "-1",
                "-map_chapters",
                "-1",
                temp_name,
            ],
            cwd=directory,
        )
        # Optional post-render meme injection with xfade zoomin transitions
        rendered_path = directory / temp_name
        if not preview and meme_cues:
            meme_out = directory / output_filename.replace(".mp4", ".meme.mp4")
            injected = fx_and_memes.inject_memes_with_xfade(rendered_path, meme_out, meme_cues, width, height)
            if injected and meme_out.is_file():
                meme_out.replace(directory / output_filename)
                rendered_path.unlink(missing_ok=True)
            else:
                rendered_path.replace(directory / output_filename)
        else:
            rendered_path.replace(directory / output_filename)
    finally:
        (directory / temp_name).unlink(missing_ok=True)
        ass_path.unlink(missing_ok=True)


def analyze_recording(
    directory: Path,
    source: Path,
    params: dict[str, Any],
    support: dict[str, Any],
    progress_cb: Callable[..., None],
) -> dict[str, Any]:
    """Full pipeline: probe, motion/audio scan, highlight scoring, Whisper captions, and 9:16 previews."""
    info = describe(source)
    if info["duration"] > params.get("max_duration", config.MAX_DURATION_SEC):
        raise MediaError("Recording exceeds the configured duration limit.")

    progress_cb(12, "Scanning frame motion and scene cuts", sourceInfo=info)
    track = motion_track(source)
    progress_cb(40, "Measuring audio energy spikes")
    energies = audio_track(source) if info["audio"] else []

    clips, envelope = score_highlights(
        track,
        energies,
        info["duration"],
        float(params.get("length", 12)),
        int(params.get("count", 3)),
        str(params.get("profile", "balanced")),
    )
    track_positions = [row[2] for row in track]
    (directory / "track.json").write_text(json.dumps(track_positions), encoding="utf-8")
    (directory / "energy.json").write_text(json.dumps([round(e, 5) for e in energies]), encoding="utf-8")

    for idx, clip in enumerate(clips):
        progress = 51 + round(idx * 46 / len(clips))
        label = f"highlight {idx + 1} of {len(clips)}"
        clip_len = clip["end"] - clip["start"]
        cues: list[tuple[float, float, str]] = []
        note = ""
        if params.get("captions", True) and support.get("speech") and info["audio"]:
            progress_cb(progress, f"Transcribing {label}")
            try:
                cues = refine_caption_onsets(transcribe_clip(source, clip["start"], clip_len), energies, clip["start"])
                if not cues:
                    note = "No speech was detected in this cut."
            except (MediaError, subprocess.TimeoutExpired):
                note = "Automatic captions failed for this cut. You can add captions manually."
        elif params.get("captions", True):
            note = "This recording has no audio track." if not info["audio"] else "Local Whisper model unavailable. Add captions manually or run AI Enhance."

        clip["srt"] = format_srt(cues)
        clip["hinglish_srt"] = ""
        clip["viral_titles"] = []
        clip["opening_hook"] = ""
        clip["meme_cues"] = []
        clip["captionNote"] = note
        clip["mode"] = "follow_motion"
        clip["aspect_ratio"] = "16:9" if str(params.get("aspect_ratio") or "9:16") == "16:9" else "9:16"
        clip["pan"] = 0.5
        clip["burn"] = True
        clip["style"] = "clean"
        clip["caption_style"] = "hormozi_bounce"
        clip["preview"] = f"clip-{clip['id']}.mp4"
        clip["poster"] = f"clip-{clip['id']}.jpg"

        progress_cb(progress + 5, f"Reframing {label}")
        render_clip(
            directory,
            source,
            track_positions,
            energies,
            {**clip, "cues": cues, "style": "clean"},
            clip["preview"],
            resolution=640,
            preview=True,
        )
        extract_poster(directory, clip["preview"], min(max(0.02, clip_len - 0.15), clip["peak"] - clip["start"]), clip["poster"])

    return {"clips": clips, "envelope": envelope, "sourceInfo": info}
