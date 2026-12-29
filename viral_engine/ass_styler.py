"""Viral Shorts/Reels ASS caption styler with 5 trending presets and 3-second Shining Hook."""
from __future__ import annotations

import re
from textwrap import wrap

CAPTION_STYLES = (
    "hormozi_bounce",
    "karaoke_highlight",
    "neon_gaming_glow",
    "impact_shake",
    "minimal_box",
)

# ASS colors use &HAABBGGRR& format (alpha 00 = opaque)
_WHITE = "&H00FFFFFF&"
_YELLOW = "&H0015CCFA&"      # #FACC15
_NEON_GREEN = "&H005EFE39&"  # #39FE5E
_VIOLET = "&H00ED3A7C&"      # #7C3AED
_CYAN = "&H00EED322&"        # #22D3EE
_RED = "&H004444EF&"         # #EF4444

_SRT_TIME_RE = re.compile(r"^(\d{2}:\d{2}:\d{2}[,.]\d{3})\s+-->\s+(\d{2}:\d{2}:\d{2}[,.]\d{3})$")


def _ass_escape(value: str) -> str:
    return (
        str(value or "")
        .replace("\\", "＼")
        .replace("{", "｛")
        .replace("}", "｝")
        .replace("\n", " ")
        .strip()
    )


def _clock_to_seconds(text: str) -> float:
    h, m, s = text.replace(",", ".").split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)


def _format_ass_time(seconds: float) -> str:
    cs = max(0, int(round(seconds * 100)))
    hours, rem = divmod(cs, 360000)
    minutes, rem = divmod(rem, 6000)
    secs, centis = divmod(rem, 100)
    return f"{hours}:{minutes:02d}:{secs:02d}.{centis:02d}"


def parse_srt_to_cues(srt_text: str) -> list[tuple[float, float, str]]:
    """Parse standard SRT text into sorted (start_sec, end_sec, text) tuples."""
    clean = str(srt_text or "").strip().lstrip("\ufeff")
    if not clean:
        return []
    cues: list[tuple[float, float, str]] = []
    for block in re.split(r"\n\s*\n", clean.replace("\r", "")):
        lines = [ln.strip() for ln in block.split("\n") if ln.strip()]
        if not lines:
            continue
        has_index = len(lines) > 1 and lines[0].isdigit()
        timing_line = lines[1] if has_index else lines[0]
        match = _SRT_TIME_RE.match(timing_line)
        if not match:
            continue
        start = _clock_to_seconds(match.group(1))
        end = _clock_to_seconds(match.group(2))
        text = " ".join(lines[2:] if has_index else lines[1:]).strip()
        if start < end and text:
            cues.append((start, end, text[:240]))
    cues.sort(key=lambda item: item[0])
    return cues


def normalize_caption_style(style_preset: str) -> str:
    key = str(style_preset or "hormozi_bounce").strip().lower()
    if key in CAPTION_STYLES:
        return key
    aliases = {
        "hormozi": "hormozi_bounce",
        "karaoke": "karaoke_highlight",
        "neon": "neon_gaming_glow",
        "gaming": "neon_gaming_glow",
        "shake": "impact_shake",
        "impact": "impact_shake",
        "minimal": "minimal_box",
        "pill": "minimal_box",
        "minimal_pill": "minimal_box",
    }
    return aliases.get(key, "hormozi_bounce")


def _chunk_words(words: list[str], max_words: int) -> list[list[str]]:
    if not words:
        return []
    return [words[i : i + max_words] for i in range(0, len(words), max_words)]


def _build_header(play_res_x: int, play_res_y: int) -> str:
    is_wide = play_res_x > play_res_y
    cap_margin_v = 62 if is_wide else 148
    hook_margin_v = 44 if is_wide else 112
    return f"""[Script Info]
ScriptType: v4.00+
PlayResX: {play_res_x}
PlayResY: {play_res_y}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Hormozi,Impact,40,&H00FFFFFF,&H0015CCFA,&H0009090B,&HA0000000,-1,0,0,0,100,100,0.8,0,1,4,2.5,2,34,34,{cap_margin_v},1
Style: Karaoke,Impact,37,&H0015CCFA,&H00FFFFFF,&H0009090B,&H90000000,-1,0,0,0,100,100,0.6,0,1,3.5,2,2,34,34,{cap_margin_v},1
Style: NeonGlow,Impact,38,&H00ED3A7C,&H00EED322,&H00ED3A7C,&H00000000,-1,0,0,0,100,100,0.9,0,1,6,0,2,34,34,{cap_margin_v},1
Style: NeonFront,Impact,38,&H00FFFFFF,&H00FFFFFF,&H00120D1A,&H80000000,-1,0,0,0,100,100,0.9,0,1,2,1.5,2,34,34,{cap_margin_v},1
Style: ImpactShake,Impact,41,&H00FFFFFF,&H004444EF,&H0009090B,&HC0000000,-1,0,0,0,100,100,0.7,0,1,4.5,3,2,34,34,{cap_margin_v},1
Style: MinimalBox,Arial,29,&H00FFFFFF,&H00FFFFFF,&H9909090B,&H9909090B,-1,0,0,0,100,100,0.2,0,3,10,0,2,44,44,{cap_margin_v},1
Style: HookGlow,Impact,44,&H00ED3A7C,&H00EED322,&H00A832F0,&H00000000,-1,0,0,0,100,100,1.2,0,1,7,0,8,34,34,{hook_margin_v},1
Style: HookFront,Impact,44,&H00FFFFFF,&H00FFFFFF,&H00120D1A,&H80000000,-1,0,0,0,100,100,1.2,0,1,2.5,2,8,34,34,{hook_margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def _append_shining_hook(events: list[str], hook_text: str) -> None:
    clean = _ass_escape(hook_text).upper()
    if not clean:
        return
    wrapped = r"\N".join(wrap(clean, width=16)[:2])
    glow_tag = r"{\an8\blur8\fad(120,250)\t(0,180,\fscx108\fscy108)\t(180,320,\fscx100\fscy100)}"
    front_tag = r"{\an8\fad(120,250)\t(0,180,\fscx108\fscy108)\t(180,320,\fscx100\fscy100)}"
    events.append(f"Dialogue: 2,0:00:00.00,0:00:03.00,HookGlow,,0,0,0,,{glow_tag}{wrapped}\n")
    events.append(f"Dialogue: 3,0:00:00.00,0:00:03.00,HookFront,,0,0,0,,{front_tag}{wrapped}\n")


def _style_hormozi_words(words: list[str], chunk_idx: int) -> str:
    styled: list[str] = []
    for i, word in enumerate(words):
        up = _ass_escape(word).upper()
        if not up:
            continue
        if (i + chunk_idx) % 3 == 1:
            color = _YELLOW
        elif (i + chunk_idx) % 3 == 2:
            color = _NEON_GREEN
        else:
            color = _WHITE
        styled.append(f"{{\\c{color}}}{up}")
    return " ".join(styled)


def _style_karaoke_words(words: list[str], seg_duration: float) -> str:
    total_cs = max(12, int(round(seg_duration * 100)))
    weights = [max(2, len(w)) for w in words]
    weight_sum = sum(weights) or 1
    allocated = 0
    parts: list[str] = []
    for idx, (word, w) in enumerate(zip(words, weights)):
        up = _ass_escape(word).upper()
        if not up:
            continue
        if idx == len(words) - 1:
            dur_cs = max(6, total_cs - allocated)
        else:
            dur_cs = max(6, int(round(total_cs * w / weight_sum)))
            allocated += dur_cs
        parts.append(f"{{\\k{dur_cs}}}{up}")
    return " ".join(parts)


def _style_impact_words(words: list[str], chunk_idx: int) -> str:
    styled: list[str] = []
    for i, word in enumerate(words):
        up = _ass_escape(word).upper()
        if not up:
            continue
        color = _RED if (i + chunk_idx) % 2 == 1 else _WHITE
        styled.append(f"{{\\c{color}}}{up}")
    return " ".join(styled)


def build_viral_ass_from_cues(
    cues: list[tuple[float, float, str]],
    style_preset: str = "hormozi_bounce",
    hook_text: str = "",
    play_res_x: int = 540,
    play_res_y: int = 960,
) -> str:
    """Generate ASS subtitle script from parsed (start, end, text) cues."""
    preset = normalize_caption_style(style_preset)
    events: list[str] = []
    _append_shining_hook(events, hook_text)

    chunk_idx = 0
    for start, end, raw_text in cues:
        clean = _ass_escape(raw_text)
        if not clean or end <= start:
            continue
        words = [w for w in clean.split() if w]
        if not words:
            continue

        if preset == "minimal_box":
            wrapped_lines = wrap(clean, width=26)
            pairs = [wrapped_lines[i : i + 2] for i in range(0, len(wrapped_lines), 2)] or [[clean]]
            for p_idx, pair in enumerate(pairs):
                s_t = start + ((end - start) * p_idx) / len(pairs)
                e_t = start + ((end - start) * (p_idx + 1)) / len(pairs)
                a, b = _format_ass_time(s_t), _format_ass_time(e_t)
                if a == b:
                    continue
                joined = r"\N".join(pair)
                events.append(f"Dialogue: 1,{a},{b},MinimalBox,,0,0,0,,{{\\fad(80,100)}}{joined}\n")
            chunk_idx += 1
            continue

        # Short high-retention word chunks for viral presets
        words_per_chunk = 4 if preset == "karaoke_highlight" else 3
        chunks = _chunk_words(words, words_per_chunk)
        total_span = max(0.05, end - start)

        for c_idx, chunk in enumerate(chunks):
            s_t = start + (total_span * c_idx) / len(chunks)
            e_t = start + (total_span * (c_idx + 1)) / len(chunks)
            a, b = _format_ass_time(s_t), _format_ass_time(e_t)
            if a == b:
                continue

            if preset == "hormozi_bounce":
                anim = r"{\fscx75\fscy75\t(0,70,\fscx112\fscy112)\t(70,130,\fscx100\fscy100)}"
                body = _style_hormozi_words(chunk, chunk_idx)
                events.append(f"Dialogue: 1,{a},{b},Hormozi,,0,0,0,,{anim}{body}\n")
            elif preset == "karaoke_highlight":
                anim = r"{\fscx92\fscy92\t(0,65,\fscx100\fscy100)}"
                body = _style_karaoke_words(chunk, e_t - s_t)
                events.append(f"Dialogue: 1,{a},{b},Karaoke,,0,0,0,,{anim}{body}\n")
            elif preset == "neon_gaming_glow":
                glow_color = _VIOLET if chunk_idx % 2 == 0 else _CYAN
                plain_up = " ".join(_ass_escape(w).upper() for w in chunk)
                glow_tag = (
                    f"{{\\blur10\\c{glow_color}\\3c{glow_color}"
                    r"\fscx86\fscy86\t(0,80,\fscx106\fscy106)\t(80,150,\fscx100\fscy100)}"
                )
                front_tag = r"{\fscx86\fscy86\t(0,80,\fscx106\fscy106)\t(80,150,\fscx100\fscy100)}"
                events.append(f"Dialogue: 0,{a},{b},NeonGlow,,0,0,0,,{glow_tag}{plain_up}\n")
                events.append(f"Dialogue: 1,{a},{b},NeonFront,,0,0,0,,{front_tag}{plain_up}\n")
            elif preset == "impact_shake":
                tilt = -3 if chunk_idx % 2 == 0 else 3
                anim = (
                    f"{{\\frz{tilt}\\fscx128\\fscy128"
                    r"\t(0,55,\fscx96\fscy96)\t(55,110,\fscx102\fscy102)\t(110,160,\fscx100\fscy100)}"
                )
                body = _style_impact_words(chunk, chunk_idx)
                events.append(f"Dialogue: 1,{a},{b},ImpactShake,,0,0,0,,{anim}{body}\n")

            chunk_idx += 1

    return _build_header(play_res_x, play_res_y) + "".join(events)


def build_viral_ass(
    srt_text: str,
    style_preset: str = "hormozi_bounce",
    hook_text: str = "",
    play_res_x: int = 540,
    play_res_y: int = 960,
) -> str:
    """Create a complete viral ASS subtitle script from an SRT string and preset name."""
    cues = parse_srt_to_cues(srt_text)
    return build_viral_ass_from_cues(
        cues,
        style_preset=style_preset,
        hook_text=hook_text,
        play_res_x=play_res_x,
        play_res_y=play_res_y,
    )
