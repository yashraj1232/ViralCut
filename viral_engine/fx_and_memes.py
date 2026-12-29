"""CapCut-style FFmpeg viral presets, Shining Hook + Pop-Up ASS captions, and meme/overlay injector."""
from __future__ import annotations

from pathlib import Path
import random
import subprocess
from textwrap import wrap
from typing import Any

import config
from core_engine.media_core import format_timestamp


def _peak_window(energies: list[float], start: float, length: float, sample_rate: int = 4) -> tuple[float, float]:
    """Locate the strongest 2-second audio energy spike inside the clip for beat/slow-mo sync."""
    if not energies or length <= 1.5:
        t0 = max(0.0, length * 0.35)
        return t0, min(length, t0 + 1.8)
    first = max(0, int(start * sample_rate))
    last = min(len(energies), int((start + length) * sample_rate))
    if last - first < 4:
        t0 = max(0.0, length * 0.35)
        return t0, min(length, t0 + 1.8)
    segment = energies[first:last]
    peak_idx = max(range(len(segment)), key=lambda i: segment[i])
    peak_sec = peak_idx / sample_rate
    w_start = max(0.0, min(length - 1.5, peak_sec - 0.6))
    w_end = min(length, w_start + 1.8)
    return round(w_start, 2), round(w_end, 2)


def build_viral_style_filter(
    preset: str,
    energies: list[float],
    start: float,
    length: float,
    width: int,
    height: int,
) -> tuple[str, str]:
    """Return (video_filtergraph_fragment, optional_audio_filtergraph_fragment)."""
    style = (preset or "clean").strip().lower()
    spike_start, spike_end = _peak_window(energies, start, length)

    if style == "vip_slowmo_4k":
        # Optical-flow smooth slow-mo synced around audio energy spike + crisp 4K-style unsharp/eq
        video_fg = (
            f"split[s_pre][s_mid];"
            f"[s_pre]trim=0:{spike_start:.2f},setpts=PTS-STARTPTS[v_a];"
            f"[s_mid]trim={spike_start:.2f}:{spike_end:.2f},setpts=1.6*(PTS-STARTPTS),"
            f"minterpolate=fps=30:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1[v_b];"
            f"[v_a][v_b]concat=n=2:v=1:a=0,"
            f"unsharp=5:5:1.2:5:5:0.0,eq=contrast=1.12:saturation=1.18:brightness=0.02"
        )
        # Keep trailing duration gentle and audio pitched cleanly during slow-mo
        audio_fg = (
            f"asplit[a_pre][a_mid];"
            f"[a_pre]atrim=0:{spike_start:.2f},asetpts=PTS-STARTPTS[aa];"
            f"[a_mid]atrim={spike_start:.2f}:{spike_end:.2f},asetpts=PTS-STARTPTS,atempo=0.625[ab];"
            f"[aa][ab]concat=n=2:v=0:a=1"
        )
        # Ensure we don't drop the tail of the clip after spike_end
        if spike_end < length - 0.3:
            video_fg = (
                f"split=3[s_a][s_b][s_c];"
                f"[s_a]trim=0:{spike_start:.2f},setpts=PTS-STARTPTS[va];"
                f"[s_b]trim={spike_start:.2f}:{spike_end:.2f},setpts=1.6*(PTS-STARTPTS),"
                f"minterpolate=fps=30:mi_mode=blend[vb];"
                f"[s_c]trim={spike_end:.2f}:{length:.2f},setpts=PTS-STARTPTS[vc];"
                f"[va][vb][vc]concat=n=3:v=1:a=0,"
                f"unsharp=5:5:1.2:5:5:0.0,eq=contrast=1.12:saturation=1.18:brightness=0.02"
            )
            audio_fg = (
                f"asplit=3[aa_src][ab_src][ac_src];"
                f"[aa_src]atrim=0:{spike_start:.2f},asetpts=PTS-STARTPTS[aa];"
                f"[ab_src]atrim={spike_start:.2f}:{spike_end:.2f},asetpts=PTS-STARTPTS,atempo=0.625[ab];"
                f"[ac_src]atrim={spike_end:.2f}:{length:.2f},asetpts=PTS-STARTPTS[ac];"
                f"[aa][ab][ac]concat=n=3:v=0:a=1"
            )
        return video_fg, audio_fg

    if style == "attitude_phonk":
        # Moody dark/teal grading + beat punch-in zoom on spike + tmix motion blur
        zoom_expr = f"if(between(t,{spike_start:.2f},{spike_end:.2f}),1.12,1.0)"
        video_fg = (
            f"colorbalance=rs=-0.08:gs=0.03:bs=0.11:rh=0.06:gh=-0.02:bh=0.08,"
            f"eq=contrast=1.18:saturation=1.08:brightness=-0.05,"
            f"tmix=frames=2:weights='1 0.65',"
            f"scale=w='trunc(iw*{zoom_expr}/2)*2':h='trunc(ih*{zoom_expr}/2)*2':eval=frame,"
            f"crop={width}:{height}:(iw-{width})/2:(ih-{height})/2,"
            f"vignette=PI/4.2"
        )
        return video_fg, ""

    if style == "sad_cinematic":
        # Desaturated cool blue grading + gentle slow-mo + vignette
        video_fg = (
            "setpts=1.22*PTS,minterpolate=fps=30:mi_mode=blend,"
            "colorbalance=rs=-0.10:gs=-0.02:bs=0.14:rm=-0.06:gm=0.0:bm=0.09,"
            "eq=contrast=1.08:saturation=0.58:brightness=-0.06,"
            "vignette=PI/3.8"
        )
        audio_fg = "atempo=0.82"
        return video_fg, audio_fg

    return "", ""


def _ass_escape(value: str) -> str:
    return value.replace("\\", "＼").replace("{", "｛").replace("}", "｝").replace("\n", " ")


def generate_ass_with_shining_hook(
    cues: list[tuple[float, float, str]],
    opening_hook: str = "",
    caption_style: str = "hormozi_bounce",
    play_res_x: int = 540,
    play_res_y: int = 960,
) -> str:
    """Create viral ASS captions using the chosen preset plus a 2-layer Shining Hook for 0-3s."""
    from viral_engine.ass_styler import build_viral_ass_from_cues

    return build_viral_ass_from_cues(
        cues,
        style_preset=caption_style,
        hook_text=opening_hook,
        play_res_x=play_res_x,
        play_res_y=play_res_y,
    )


def list_available_assets() -> dict[str, list[dict[str, str]]]:
    """Enumerate optional meme clips and green/black-screen overlays inside assets/."""
    memes: list[dict[str, str]] = []
    if config.MEMES_DIR.is_dir():
        for file in sorted(config.MEMES_DIR.iterdir()):
            if file.is_file() and file.suffix.lower() in {".mp4", ".mov", ".mkv", ".webm"}:
                memes.append({"name": file.name, "mood": file.stem.split("_")[0].lower()})

    overlays: list[dict[str, str]] = []
    if config.OVERLAYS_DIR.is_dir():
        for file in sorted(config.OVERLAYS_DIR.iterdir()):
            if file.is_file() and file.suffix.lower() in {".mp4", ".mov", ".mkv", ".webm"}:
                blend = "greenscreen" if "green" in file.stem.lower() else "addition"
                overlays.append({"name": file.name, "blend": blend})
    return {"memes": memes, "overlays": overlays}


def resolve_overlay_filter(overlay_name: str, width: int, height: int) -> tuple[str | None, Path | None]:
    """Return a filtergraph fragment using chromakey (green-screen) or addition blend (black-screen)."""
    if not overlay_name or not config.OVERLAYS_DIR.is_dir():
        return None, None
    safe_name = Path(overlay_name).name
    target = (config.OVERLAYS_DIR / safe_name).resolve()
    if target.parent != config.OVERLAYS_DIR.resolve() or not target.is_file():
        return None, None

    if "green" in safe_name.lower():
        frag = f"[OVR]scale={width}:{height},chromakey=0x00FF00:0.15:0.1[ovr_k];[BASE][ovr_k]overlay=0:0:shortest=1"
    else:
        frag = f"[OVR]scale={width}:{height},format=gbrp[ovr_b];[BASE]format=gbrp[base_b];[base_b][ovr_b]blend=all_mode=addition:shortest=1,format=yuv420p"
    return frag, target


def _pick_meme_file(mood: str) -> Path | None:
    if not config.MEMES_DIR.is_dir():
        return None
    candidates = [p for p in config.MEMES_DIR.iterdir() if p.is_file() and p.suffix.lower() in {".mp4", ".mov", ".mkv", ".webm"}]
    if not candidates:
        return None
    matched = [p for p in candidates if mood in p.stem.lower()]
    return random.choice(matched or candidates)


def inject_memes_with_xfade(
    main_video: Path,
    output_video: Path,
    meme_cues: list[dict[str, Any]],
    width: int,
    height: int,
) -> bool:
    """Splice a short 2-second meme clip with an FFmpeg xfade zoomin transition while keeping audio in sync."""
    if not config.FFMPEG_BIN or not meme_cues:
        return False
    cue = meme_cues[0]
    meme_file = _pick_meme_file(str(cue.get("mood") or "shock").lower())
    if not meme_file:
        return False

    try:
        probe_out = subprocess.check_output(
            [
                config.FFPROBE_BIN,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(main_video),
            ],
            timeout=20,
        )
        duration = float(probe_out.decode().strip())
    except (subprocess.SubprocessError, ValueError, TypeError):
        return False

    insert_at = max(0.5, min(max(0.5, duration - 1.0), float(cue.get("timestamp_sec") or duration * 0.5)))
    fade_d = 0.25
    filter_complex = (
        f"[0:v]fps=30,scale={width}:{height},setsar=1,split[mv1][mv2];"
        f"[mv1]trim=0:{insert_at:.2f},setpts=PTS-STARTPTS[v0];"
        f"[1:v]trim=0:2,fps=30,scale={width}:{height}:force_original_aspect_ratio=increase,"
        f"crop={width}:{height},setsar=1,setpts=PTS-STARTPTS[vm];"
        f"[mv2]trim={insert_at:.2f}:{duration:.2f},setpts=PTS-STARTPTS[v2];"
        f"[v0][vm]xfade=transition=zoomin:duration={fade_d}:offset={max(0.1, insert_at - fade_d):.2f}[vx1];"
        f"[vx1][v2]xfade=transition=zoomin:duration={fade_d}:offset={max(0.2, insert_at + 2.0 - 2 * fade_d):.2f},format=yuv420p[vout];"
        f"[0:a]asplit[ma1][ma2];"
        f"[ma1]atrim=0:{insert_at:.2f},asetpts=PTS-STARTPTS[a0];"
        f"[1:a]atrim=0:2,asetpts=PTS-STARTPTS,aresample=48000[am];"
        f"[ma2]atrim={insert_at:.2f}:{duration:.2f},asetpts=PTS-STARTPTS[a2];"
        f"[a0][am][a2]concat=n=3:v=0:a=1[aout]"
    )
    proc = subprocess.run(
        [
            config.FFMPEG_BIN,
            "-hide_banner",
            "-nostdin",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(main_video),
            "-i",
            str(meme_file),
            "-filter_complex",
            filter_complex,
            "-map",
            "[vout]",
            "-map",
            "[aout]",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "20",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-movflags",
            "+faststart",
            str(output_video),
        ],
        capture_output=True,
        timeout=300,
        check=False,
    )
    return proc.returncode == 0 and output_video.is_file()
