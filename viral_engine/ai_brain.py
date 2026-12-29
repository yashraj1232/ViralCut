"""Hybrid Cloud Gemini (BYOK) + Offline Local Ollama AI brain for Aftercut Pro."""
from __future__ import annotations

import json
import os
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import config

RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "viral_titles": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Exactly 3 punchy, high-CTR YouTube Shorts gaming titles (under 70 characters each).",
        },
        "opening_hook": {
            "type": "string",
            "description": "Exactly 4 uppercase-ready impactful words for the first 3 seconds on screen.",
        },
        "hinglish_srt": {
            "type": "string",
            "description": "Natural conversational Hinglish (Hindi in Latin script mixed with gaming English) SRT preserving exact original timestamps.",
        },
        "meme_cues": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "timestamp_sec": {"type": "number", "description": "Timestamp in seconds inside the clip."},
                    "mood": {"type": "string", "enum": ["fail", "shock", "epic_win", "funny"]},
                    "reason": {"type": "string", "description": "Short reason why a meme lands well here."},
                },
                "required": ["timestamp_sec", "mood", "reason"],
            },
        },
    },
    "required": ["viral_titles", "opening_hook", "hinglish_srt", "meme_cues"],
}

SYSTEM_PROMPT = (
    "You are an elite Indian & global gaming YouTube Shorts editor and viral packaging strategist. "
    "Return ONLY strict JSON matching the requested schema. "
    "Keep opening_hook strictly 4 punchy words. "
    "When translating SRT to Hinglish, preserve every cue index and exact timestamp line verbatim "
    "(HH:MM:SS,mmm --> HH:MM:SS,mmm) and write energetic, natural conversational Hinglish in Roman script "
    "(e.g., 'Bhai dekho kya clutch hua!'). "
    "Suggest at most 2 meme_cues with mood strictly in ['fail', 'shock', 'epic_win', 'funny']."
)


class AIBrainError(Exception):
    """Raised when Cloud Gemini or Local Ollama cannot generate enhancement JSON."""


def _build_user_prompt(english_srt: str, game_title: str, clip_duration: float) -> str:
    transcript = (english_srt or "").strip() or (
        "1\n00:00:00,000 --> 00:00:03,000\n"
        f"[High-action gameplay highlight in {game_title or 'open-world gameplay'}]"
    )
    return (
        f"Game Title: {game_title or 'Gaming Highlight'}\n"
        f"Clip Duration: {clip_duration:.1f} seconds\n\n"
        "English SRT Transcript:\n"
        f"{transcript}\n\n"
        "Generate JSON with:\n"
        "- viral_titles: 3 punchy high-CTR YouTube Shorts titles\n"
        "- opening_hook: exactly 4 words for the first 3 seconds on-screen overlay\n"
        "- hinglish_srt: natural conversational Hinglish SRT keeping exact original timestamps\n"
        "- meme_cues: up to 2 objects with {timestamp_sec, mood, reason} within 0 to clip duration."
    )


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    text = (raw_text or "").strip()
    if text.startswith("```"):
        parts = text.split("```")
        text = parts[1].removeprefix("json").strip() if len(parts) >= 2 else text
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise AIBrainError("AI engine returned invalid JSON.")
    try:
        parsed = json.loads(text[start : end + 1])
    except json.JSONDecodeError as exc:
        raise AIBrainError("Could not parse AI JSON response.") from exc
    if not isinstance(parsed, dict):
        raise AIBrainError("AI response must be a JSON object.")
    return parsed


def _normalize_result(data: dict[str, Any], english_srt: str, clip_duration: float) -> dict[str, Any]:
    titles_raw = data.get("viral_titles")
    titles = [str(t).strip()[:90] for t in titles_raw if str(t).strip()][:3] if isinstance(titles_raw, list) else []
    while len(titles) < 3:
        titles.append(f"INSANE CLUTCH MOMENT #{len(titles) + 1} #shorts")

    hook_words = str(data.get("opening_hook") or "WAIT FOR THIS ENDING").strip().split()
    opening_hook = " ".join(hook_words[:4]).upper() if hook_words else "WAIT FOR THIS MOMENT"

    hinglish_srt = str(data.get("hinglish_srt") or english_srt or "").strip()

    allowed_moods = {"fail", "shock", "epic_win", "funny"}
    cues_out: list[dict[str, Any]] = []
    if isinstance(data.get("meme_cues"), list):
        for cue in data["meme_cues"][:2]:
            if not isinstance(cue, dict):
                continue
            mood = str(cue.get("mood") or "").lower().strip()
            if mood not in allowed_moods:
                continue
            try:
                ts = float(cue.get("timestamp_sec", 0))
            except (TypeError, ValueError):
                continue
            ts = max(0.0, min(max(0.0, clip_duration - 2.0), ts))
            cues_out.append(
                {
                    "timestamp_sec": round(ts, 2),
                    "mood": mood,
                    "reason": str(cue.get("reason") or f"{mood.replace('_', ' ').title()} reaction").strip()[:120],
                }
            )

    return {
        "viral_titles": titles,
        "opening_hook": opening_hook,
        "hinglish_srt": hinglish_srt,
        "meme_cues": cues_out,
    }


def _enhance_with_gemini(prompt: str, api_key: str, model: str) -> dict[str, Any]:
    if not api_key:
        raise AIBrainError("Gemini API key is missing. Set GEMINI_API_KEY or switch to Offline Ollama mode.")
    try:
        from google import genai
        from google.genai import types
    except ImportError as exc:
        raise AIBrainError("Install google-genai to use Cloud Gemini mode.") from exc

    client = genai.Client(api_key=api_key)
    try:
        response = client.models.generate_content(
            model=model or config.GEMINI_MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_PROMPT,
                response_mime_type="application/json",
                response_schema=RESPONSE_SCHEMA,
                temperature=0.7,
            ),
        )
        return _extract_json_object(getattr(response, "text", "") or "")
    except Exception as exc:
        raise AIBrainError(f"Gemini request failed: {exc}") from exc


def _enhance_with_ollama(prompt: str, endpoint: str, model: str) -> dict[str, Any]:
    payload = json.dumps(
        {
            "model": model or config.OLLAMA_MODEL,
            "system": SYSTEM_PROMPT,
            "prompt": prompt,
            "format": "json",
            "stream": False,
        }
    ).encode("utf-8")
    req = Request(endpoint or config.OLLAMA_URL, data=payload, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urlopen(req, timeout=90) as resp:
            body = json.loads(resp.read().decode("utf-8", "replace"))
    except HTTPError as exc:
        raise AIBrainError(f"Ollama returned HTTP {exc.code}. Ensure {model or config.OLLAMA_MODEL} is pulled.") from exc
    except (URLError, TimeoutError, ValueError) as exc:
        raise AIBrainError(
            "Local Ollama server is unreachable at http://localhost:11434. Start Ollama or switch to Cloud Gemini mode."
        ) from exc
    return _extract_json_object(str(body.get("response") or ""))


def generate_viral_package(
    english_srt: str,
    game_title: str = "Gameplay",
    clip_duration: float = 12.0,
    mode: str = "cloud",
    api_key: str | None = None,
    ollama_url: str | None = None,
    model: str | None = None,
) -> dict[str, Any]:
    """Generate viral_titles, opening_hook, hinglish_srt, and meme_cues using Gemini or Ollama."""
    prompt = _build_user_prompt(english_srt, game_title, clip_duration)
    selected_mode = (mode or "cloud").lower().strip()

    if selected_mode in {"ollama", "local", "offline"}:
        used_model = model or config.OLLAMA_MODEL
        raw = _enhance_with_ollama(prompt, ollama_url or config.OLLAMA_URL, used_model)
        provider = "ollama"
    else:
        used_model = model or config.GEMINI_MODEL
        resolved_key = (api_key or os.getenv("GEMINI_API_KEY") or config.GEMINI_API_KEY).strip()
        raw = _enhance_with_gemini(prompt, resolved_key, used_model)
        provider = "gemini"

    normalized = _normalize_result(raw, english_srt, clip_duration)
    normalized["provider"] = provider
    normalized["model"] = used_model
    return normalized
