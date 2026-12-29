"""Multi-provider Cloud API (Gemini, OpenAI-compatible, Anthropic) + Offline Local Ollama AI brain."""
from __future__ import annotations

import json
import os
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote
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
    """Raised when a Cloud AI API or Local Ollama cannot generate a response."""


def _normalize_ollama_base(url: str | None) -> str:
    base = (url or config.OLLAMA_BASE_URL or "http://localhost:11434").strip().rstrip("/")
    for suffix in ("/api/generate", "/api/tags", "/api/chat"):
        if base.endswith(suffix):
            base = base[: -len(suffix)].rstrip("/")
    return base or "http://localhost:11434"


def _http_json(url: str, method: str = "GET", payload: dict[str, Any] | None = None, headers: dict[str, str] | None = None, timeout: int = 90) -> dict[str, Any]:
    req_headers = {"Accept": "application/json", **(headers or {})}
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")
    req = Request(url, data=data, headers=req_headers, method=method)
    try:
        with urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
            return json.loads(raw) if raw.strip() else {}
    except HTTPError as exc:
        detail = ""
        try:
            body = exc.read().decode("utf-8", "replace")[:320]
            if body:
                detail = f" — {body}"
        except Exception:
            pass
        raise AIBrainError(f"HTTP {exc.code} from {url}{detail}") from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise AIBrainError(f"Could not connect to {url}: {exc}") from exc
    except ValueError as exc:
        raise AIBrainError(f"Invalid JSON returned from {url}") from exc


def list_ollama_models(base_url: str | None = None, timeout: int = 3) -> dict[str, Any]:
    """Probe local Ollama and return running status + installed model names."""
    base = _normalize_ollama_base(base_url)
    try:
        body = _http_json(f"{base}/api/tags", method="GET", timeout=timeout)
        models = [
            str(m.get("name") or "").strip()
            for m in (body.get("models") or [])
            if isinstance(m, dict) and str(m.get("name") or "").strip()
        ]
        return {"online": True, "url": base, "models": models, "error": ""}
    except AIBrainError as exc:
        return {"online": False, "url": base, "models": [], "error": str(exc)}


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


def _call_ollama(prompt: str, base_url: str, model: str, system_prompt: str = SYSTEM_PROMPT, json_mode: bool = True, timeout: int = 120) -> str:
    base = _normalize_ollama_base(base_url)
    payload: dict[str, Any] = {
        "model": model,
        "system": system_prompt,
        "prompt": prompt,
        "stream": False,
    }
    if json_mode:
        payload["format"] = "json"
    try:
        body = _http_json(f"{base}/api/generate", method="POST", payload=payload, timeout=timeout)
    except AIBrainError as exc:
        raise AIBrainError(
            f"Local Ollama ({base}) failed for model '{model}'. Ensure Ollama is running and run: ollama pull {model}. ({exc})"
        ) from exc
    return str(body.get("response") or "")


def _call_gemini(prompt: str, api_key: str, model: str, system_prompt: str = SYSTEM_PROMPT, json_mode: bool = True, timeout: int = 60) -> str:
    if not api_key:
        raise AIBrainError("Gemini API key is missing. Add it in AI Settings or switch to Offline Ollama mode.")
    used_model = (model or "gemini-2.5-flash").strip()
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{quote(used_model, safe='')}:generateContent?key={quote(api_key, safe='')}"
    gen_config: dict[str, Any] = {"temperature": 0.7}
    if json_mode:
        gen_config["responseMimeType"] = "application/json"
    payload = {
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": gen_config,
    }
    body = _http_json(url, method="POST", payload=payload, timeout=timeout)
    candidates = body.get("candidates") or []
    if not candidates:
        raise AIBrainError("Gemini returned no candidates.")
    parts = ((candidates[0].get("content") or {}).get("parts")) or []
    return "".join(str(p.get("text") or "") for p in parts)


def _call_openai_compat(prompt: str, api_key: str, base_url: str, model: str, system_prompt: str = SYSTEM_PROMPT, json_mode: bool = True, timeout: int = 60) -> str:
    base = (base_url or "https://api.openai.com/v1").rstrip("/")
    is_local = any(h in base for h in ("localhost", "127.0.0.1", "0.0.0.0"))
    if not api_key and not is_local:
        raise AIBrainError(f"API key is missing for {base}. Add it in AI Settings or switch to Offline Ollama mode.")
    headers: dict[str, str] = {}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    payload: dict[str, Any] = {
        "model": model or "gpt-4o-mini",
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.7,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    url = base if base.endswith("/chat/completions") else f"{base}/chat/completions"
    try:
        body = _http_json(url, method="POST", payload=payload, headers=headers, timeout=timeout)
    except AIBrainError:
        # Some OpenAI-compatible servers reject response_format=json_object
        if json_mode:
            payload.pop("response_format", None)
            body = _http_json(url, method="POST", payload=payload, headers=headers, timeout=timeout)
        else:
            raise
    choices = body.get("choices") or []
    if not choices:
        raise AIBrainError("API returned no completion choices.")
    return str(((choices[0].get("message") or {}).get("content")) or "")


def _call_anthropic(prompt: str, api_key: str, model: str, system_prompt: str = SYSTEM_PROMPT, timeout: int = 60) -> str:
    if not api_key:
        raise AIBrainError("Anthropic API key is missing. Add it in AI Settings or switch to Offline Ollama mode.")
    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
    }
    payload = {
        "model": model or "claude-3-5-sonnet-latest",
        "max_tokens": 2048,
        "system": system_prompt,
        "messages": [{"role": "user", "content": prompt}],
    }
    body = _http_json("https://api.anthropic.com/v1/messages", method="POST", payload=payload, headers=headers, timeout=timeout)
    content = body.get("content") or []
    return "".join(str(block.get("text") or "") for block in content if isinstance(block, dict))


def _resolve_provider(mode: str | None, settings: dict[str, str]) -> str:
    m = (mode or settings.get("provider") or "ollama").lower().strip()
    if m in {"ollama", "local", "offline"}:
        return "ollama"
    if m in {"cloud", "gemini"}:
        return "gemini"
    if m in {"openai", "openai_compat", "groq", "openrouter", "lmstudio"}:
        return "openai"
    if m in {"anthropic", "claude"}:
        return "anthropic"
    return "ollama"


def test_connection(
    mode: str | None = None,
    api_key: str | None = None,
    base_url: str | None = None,
    ollama_url: str | None = None,
    model: str | None = None,
) -> dict[str, Any]:
    """Quick connectivity check for the selected AI provider."""
    settings = config.load_ai_settings()
    provider = _resolve_provider(mode, settings)
    if provider == "ollama":
        url = _normalize_ollama_base(ollama_url or base_url or settings["ollama_url"])
        info = list_ollama_models(url, timeout=4)
        if not info["online"]:
            raise AIBrainError(f"Ollama is offline at {url}. Start Ollama and try again.")
        target_model = (model or settings["ollama_model"]).strip()
        return {
            "ok": True,
            "provider": "ollama",
            "url": url,
            "model": target_model,
            "models": info["models"],
            "message": f"Ollama connected ({len(info['models'])} local model(s) installed).",
        }
    if provider == "gemini":
        key = (api_key or os.getenv("GEMINI_API_KEY") or settings["gemini_api_key"]).strip()
        used_model = (model or settings["gemini_model"]).strip()
        _call_gemini("Reply with OK.", key, used_model, system_prompt="Reply OK.", json_mode=False, timeout=20)
        return {"ok": True, "provider": "gemini", "model": used_model, "message": f"Gemini ({used_model}) connected."}
    if provider == "openai":
        key = (api_key or os.getenv("OPENAI_API_KEY") or settings["openai_api_key"]).strip()
        url = (base_url or settings["openai_base_url"]).strip()
        used_model = (model or settings["openai_model"]).strip()
        _call_openai_compat("Reply with OK.", key, url, used_model, system_prompt="Reply OK.", json_mode=False, timeout=20)
        return {"ok": True, "provider": "openai", "model": used_model, "url": url, "message": f"OpenAI-compatible ({used_model}) connected."}
    key = (api_key or os.getenv("ANTHROPIC_API_KEY") or settings["anthropic_api_key"]).strip()
    used_model = (model or settings["anthropic_model"]).strip()
    _call_anthropic("Reply with OK.", key, used_model, system_prompt="Reply OK.", timeout=20)
    return {"ok": True, "provider": "anthropic", "model": used_model, "message": f"Anthropic ({used_model}) connected."}


def generate_viral_package(
    english_srt: str,
    game_title: str = "Gameplay",
    clip_duration: float = 12.0,
    mode: str | None = None,
    api_key: str | None = None,
    ollama_url: str | None = None,
    model: str | None = None,
    base_url: str | None = None,
) -> dict[str, Any]:
    """Generate viral_titles, opening_hook, hinglish_srt, and meme_cues using Ollama or Cloud APIs."""
    settings = config.load_ai_settings()
    provider = _resolve_provider(mode, settings)
    prompt = _build_user_prompt(english_srt, game_title, clip_duration)

    if provider == "ollama":
        used_model = (model or settings["ollama_model"]).strip()
        used_url = _normalize_ollama_base(ollama_url or base_url or settings["ollama_url"])
        text = _call_ollama(prompt, used_url, used_model)
    elif provider == "gemini":
        used_model = (model or settings["gemini_model"]).strip()
        resolved_key = (api_key or os.getenv("GEMINI_API_KEY") or settings["gemini_api_key"]).strip()
        text = _call_gemini(prompt, resolved_key, used_model)
    elif provider == "openai":
        used_model = (model or settings["openai_model"]).strip()
        used_url = (base_url or settings["openai_base_url"]).strip()
        resolved_key = (api_key or os.getenv("OPENAI_API_KEY") or settings["openai_api_key"]).strip()
        text = _call_openai_compat(prompt, resolved_key, used_url, used_model)
    else:
        used_model = (model or settings["anthropic_model"]).strip()
        resolved_key = (api_key or os.getenv("ANTHROPIC_API_KEY") or settings["anthropic_api_key"]).strip()
        text = _call_anthropic(prompt, resolved_key, used_model)

    raw = _extract_json_object(text)
    normalized = _normalize_result(raw, english_srt, clip_duration)
    normalized["provider"] = provider
    normalized["model"] = used_model
    return normalized
