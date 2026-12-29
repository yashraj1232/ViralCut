"use strict";

const { spawnSync } = require("node:child_process");
const crypto = require("node:crypto");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const express = require("express");
const media = require("./lib/pipeline");

const ROOT = __dirname;
const FRONTEND_DIR = path.join(ROOT, "frontend");
const STATIC_DIR = path.join(ROOT, "static");
const ASSETS_DIR = path.join(ROOT, "assets");
const DEMO_FILE = path.join(ROOT, "demo", "coastal-run.mp4");
const DATA_DIR = path.resolve(process.env.AFTERCUT_DATA || path.join(ROOT, "recordings"));
const PORT = 3000;
const HOST = "0.0.0.0";

const MAX_UPLOAD = 8 * 1024 ** 3;
const EXTENSIONS = new Set([".mp4", ".mov", ".mkv", ".webm", ".m4v"]);
const IDENTIFIER = /^[0-9a-f]{32}$/;
const CLIP_FILE = /^(?:clip-\d+|preview-[0-9a-f]{32}|export-[0-9a-f]{32})\.(?:mp4|jpg|srt)$/;
const PROFILES = new Set(["balanced", "action", "reactions"]);
const CROP_MODES = new Set(["follow_motion", "auto", "center", "manual", "blurred_fill", "fit"]);
const VIRAL_PRESETS = new Set(["clean", "vip_slowmo_4k", "attitude_phonk", "sad_cinematic"]);
const ACTIVE = new Set(["reserving", "queued", "analyzing", "downloading", "exporting", "settling"]);

const MIME_MAP = {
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
};

const AI_RESPONSE_SCHEMA = {
  type: "object",
  properties: {
    viral_titles: {
      type: "array",
      items: { type: "string" },
      description: "Exactly 3 punchy, high-CTR gaming YouTube Shorts titles.",
    },
    opening_hook: {
      type: "string",
      description: "Exactly 4 bold uppercase words for the first 3 seconds on screen.",
    },
    hinglish_srt: {
      type: "string",
      description: "Natural conversational Hinglish SRT preserving exact original timestamps.",
    },
    meme_cues: {
      type: "array",
      items: {
        type: "object",
        properties: {
          timestamp_sec: { type: "number" },
          mood: { type: "string", enum: ["fail", "shock", "epic_win", "funny"] },
          reason: { type: "string" },
        },
        required: ["timestamp_sec", "mood", "reason"],
      },
    },
  },
  required: ["viral_titles", "opening_hook", "hinglish_srt", "meme_cues"],
};

const AI_SYSTEM_INSTRUCTION =
  "You are an elite Indian & global gaming YouTube Shorts editor. Return strict JSON matching the schema. " +
  "Keep opening_hook strictly 4 punchy words. When translating SRT into Hinglish, keep every index and exact " +
  "SRT timestamp verbatim (HH:MM:SS,mmm --> HH:MM:SS,mmm) and write natural conversational Hinglish in Roman script. " +
  "Suggest at most 2 meme_cues with mood in ['fail', 'shock', 'epic_win', 'funny'].";

class HttpError extends Error {
  constructor(message, status = 400) {
    super(message);
    this.status = status;
  }
}

function uuidHex() {
  return crypto.randomBytes(16).toString("hex");
}

function checkNumber(value, low, high, label) {
  if (typeof value !== "number" || !Number.isFinite(value) || value < low || value > high) {
    throw new HttpError(`${label} must be between ${low} and ${high}.`, 400);
  }
  return value;
}

function parseAnalysisSettings(values) {
  if (!values || typeof values !== "object" || Array.isArray(values)) {
    throw new HttpError("Invalid analysis settings.", 400);
  }
  const length = checkNumber(values.length ?? 12, 5, 300, "Clip length");
  const count = checkNumber(values.count ?? 3, 1, 15, "Clip count");
  const profile = values.profile ?? "balanced";
  const aspectRatio = String(values.aspect_ratio ?? values.aspectRatio ?? "9:16") === "16:9" ? "16:9" : "9:16";
  const captions = values.captions ?? true;
  if (typeof profile !== "string" || !PROFILES.has(profile) || typeof captions !== "boolean") {
    throw new HttpError("Choose a valid analysis profile and caption option.", 400);
  }
  return { length: Number(length), count: Math.floor(count), profile, captions, aspect_ratio: aspectRatio };
}

function listAssets() {
  const result = { memes: [], overlays: [] };
  const memesDir = path.join(ASSETS_DIR, "memes");
  const overlaysDir = path.join(ASSETS_DIR, "overlays");
  if (fs.existsSync(memesDir)) {
    for (const name of fs.readdirSync(memesDir)) {
      if (/\.(mp4|mov|mkv|webm)$/i.test(name)) {
        result.memes.push({ name, mood: path.parse(name).name.split("_")[0].toLowerCase() });
      }
    }
  }
  if (fs.existsSync(overlaysDir)) {
    for (const name of fs.readdirSync(overlaysDir)) {
      if (/\.(mp4|mov|mkv|webm)$/i.test(name)) {
        result.overlays.push({ name, blend: name.toLowerCase().includes("green") ? "greenscreen" : "addition" });
      }
    }
  }
  return result;
}

let _geminiClientPromise = null;
async function getGeminiClient() {
  if (!process.env.GEMINI_API_KEY) {
    throw new HttpError("Gemini API key is not configured on the server. Set GEMINI_API_KEY in Secrets or switch to Ollama Local.", 503);
  }
  if (!_geminiClientPromise) {
    _geminiClientPromise = import("@google/genai").then(({ GoogleGenAI }) =>
      new GoogleGenAI({
        apiKey: process.env.GEMINI_API_KEY,
        apiVersion: "v1beta",
        httpOptions: { headers: { "User-Agent": "aistudio-build" } },
      })
    );
  }
  return _geminiClientPromise;
}

async function runAiEnhance({ englishSrt, gameTitle, clipDuration, mode }) {
  const transcript = (englishSrt || "").trim() || `1\n00:00:00,000 --> 00:00:03,000\n[High-energy gameplay highlight in ${gameTitle || "gaming"}]`;
  const prompt =
    `Game Title: ${gameTitle || "Gaming Highlight"}\n` +
    `Clip Duration: ${Number(clipDuration || 12).toFixed(1)} seconds\n\n` +
    `English SRT Transcript:\n${transcript}\n\n` +
    `Generate viral_titles (3), opening_hook (4 words), hinglish_srt (preserving exact timestamps), and up to 2 meme_cues.`;

  if (mode === "ollama") {
    let resp;
    try {
      resp = await fetch(process.env.OLLAMA_URL || "http://localhost:11434/api/generate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          model: process.env.OLLAMA_MODEL || "gemma4:2b",
          system: AI_SYSTEM_INSTRUCTION,
          prompt,
          format: "json",
          stream: false,
        }),
        signal: AbortSignal.timeout(45_000),
      });
    } catch {
      throw new HttpError("Local Ollama server is not reachable at http://localhost:11434. Switch to Cloud Gemini mode for hosted AI generation.", 503);
    }
    if (!resp.ok) throw new HttpError(`Ollama returned HTTP ${resp.status}.`, 502);
    const body = await resp.json();
    const parsed = JSON.parse(String(body.response || "{}"));
    return { ...normalizeAiResult(parsed, englishSrt, clipDuration), provider: "ollama", model: process.env.OLLAMA_MODEL || "gemma4:2b" };
  }

  const ai = await getGeminiClient();
  const interaction = await ai.interactions.create({
    model: "gemini-helium",
    system_instruction: AI_SYSTEM_INSTRUCTION,
    input: prompt,
    store: false,
    response_format: {
      type: "text",
      mime_type: "application/json",
      schema: AI_RESPONSE_SCHEMA,
    },
  });
  const text = (interaction.output_text || "").trim();
  let parsed;
  try {
    parsed = JSON.parse(text);
  } catch {
    throw new HttpError("Gemini returned an unreadable JSON payload.", 502);
  }
  return { ...normalizeAiResult(parsed, englishSrt, clipDuration), provider: "gemini", model: "gemini-helium" };
}

function normalizeAiResult(data, fallbackSrt, clipDuration) {
  const allowedMoods = new Set(["fail", "shock", "epic_win", "funny"]);
  const titles = Array.isArray(data?.viral_titles) ? data.viral_titles.map((t) => String(t).trim()).filter(Boolean).slice(0, 3) : [];
  const hookWords = String(data?.opening_hook || "WAIT FOR THIS ENDING").trim().split(/\s+/).slice(0, 4);
  const memeCues = Array.isArray(data?.meme_cues)
    ? data.meme_cues
        .filter((m) => m && allowedMoods.has(String(m.mood)))
        .slice(0, 2)
        .map((m) => ({
          timestamp_sec: Number(Math.max(0, Math.min(Math.max(0, (clipDuration || 12) - 2), Number(m.timestamp_sec) || 0)).toFixed(2)),
          mood: String(m.mood),
          reason: String(m.reason || "Reaction beat").slice(0, 120),
        }))
    : [];
  return {
    viral_titles: titles,
    opening_hook: hookWords.join(" ").toUpperCase(),
    hinglish_srt: String(data?.hinglish_srt || fallbackSrt || "").trim(),
    meme_cues: memeCues,
  };
}

class Studio {
  constructor(dataDir) {
    this.data = dataDir;
    fs.mkdirSync(this.data, { recursive: true });
    this.support = { available: false, speech: false };
    this.projects = new Map();
    this.renders = new Map();
    this.controllers = new Map();
    this.queue = Promise.resolve();
    this.loadExisting();
  }

  loadExisting() {
    let entries;
    try {
      entries = fs.readdirSync(this.data, { withFileTypes: true });
    } catch {
      return;
    }
    for (const entry of entries) {
      if (!entry.isDirectory() || !IDENTIFIER.test(entry.name)) continue;
      const metaPath = path.join(this.data, entry.name, "project.json");
      if (!fs.existsSync(metaPath)) continue;
      try {
        const project = JSON.parse(fs.readFileSync(metaPath, "utf8"));
        if (!project || typeof project !== "object" || project.id !== entry.name) continue;
        this.projects.set(project.id, project);
        if (ACTIVE.has(project.state)) {
          this.update(project.id, { state: "error", message: "Processing was interrupted by a restart." });
        }
      } catch {
        // ignore corrupted project
      }
    }
  }

  enqueue(fn) {
    this.queue = this.queue.then(fn, fn);
  }

  update(id, fields) {
    const existing = this.projects.get(id);
    if (!existing) return null;
    Object.assign(existing, fields);
    const dir = path.join(this.data, id);
    const target = path.join(dir, "project.json");
    const tmp = path.join(dir, "project.json.tmp");
    fs.writeFileSync(tmp, JSON.stringify(existing), "utf8");
    fs.renameSync(tmp, target);
    return existing;
  }

  get(id) {
    const project = this.projects.get(id);
    if (!project) throw new HttpError("Recording not found.", 404);
    return { ...project };
  }

  history() {
    return Array.from(this.projects.values())
      .sort((a, b) => (b.created || 0) - (a.created || 0))
      .slice(0, 100)
      .map((p) => ({ id: p.id, name: p.name, state: p.state, created: p.created, demo: Boolean(p.demo) }));
  }

  start(id, name, savedName, params, size, demo) {
    const project = {
      id,
      name,
      source: savedName,
      size,
      demo,
      settings: { ...params, max_duration: 180 * 60 },
      created: Date.now() / 1000,
      state: "queued",
      progress: 2,
      message: "Queued for analysis",
    };
    this.projects.set(id, project);
    this.update(id, {});
    const controller = new AbortController();
    this.controllers.set(id, controller);
    this.enqueue(() => this.runAnalysis(id, controller));
    return { ...project };
  }

  async runAnalysis(id, controller) {
    const directory = path.join(this.data, id);
    try {
      const project = this.get(id);
      this.update(id, { state: "analyzing", started_at: Date.now() / 1000 });
      const result = await media.analyze(
        directory,
        path.join(directory, project.source),
        project.settings,
        this.support,
        (progress, message, extras = {}) => this.update(id, { progress, message, ...extras }),
        controller.signal
      );
      this.update(id, { state: "ready", progress: 100, message: "Highlights ready", ...result });
    } catch (err) {
      if (err instanceof media.CancelledError) {
        this.update(id, { state: "cancelled", message: err.message });
      } else {
        console.error(`Analysis ${id}:`, err);
        this.update(id, { state: "error", message: (err instanceof media.MediaError ? err.message : "Could not analyze recording.").slice(0, 230) });
      }
    } finally {
      this.controllers.delete(id);
    }
  }

  queueRender(options) {
    const projectId = String(options.projectId || options.project_id || "");
    if (!IDENTIFIER.test(projectId)) throw new HttpError("Valid projectId is required.", 400);
    const project = this.get(projectId);
    if (project.state !== "ready") throw new HttpError("Wait for analysis to finish before rendering.", 409);
    const clipId = Number(options.clipId || options.clip_id || 1);
    const clip = (project.clips || []).find((c) => c.id === clipId);
    if (!clip) throw new HttpError("Clip not found.", 404);

    const duration = project.sourceInfo.duration;
    const start = Number(checkNumber(options.start ?? clip.start, 0, duration, "Start"));
    const end = Number(checkNumber(options.end ?? clip.end, 0, duration, "End"));
    if (end - start < 0.49 || end - start > 300.01) throw new HttpError("Select a clip between 0.5 seconds and 5 minutes.", 400);

    const mode = String(options.mode ?? clip.mode ?? "follow_motion");
    const aspectRatio = String(options.aspect_ratio ?? options.aspectRatio ?? clip.aspect_ratio ?? "9:16") === "16:9" ? "16:9" : "9:16";
    const style = String(options.style ?? clip.style ?? "clean");
    const captionStyle = media.normalizeCaptionStyle(options.caption_style ?? options.captionStyle ?? clip.caption_style ?? "hormozi_bounce");
    const pan = checkNumber(options.pan ?? clip.pan ?? 0.5, 0, 1, "Horizontal position");
    const quality = Number(options.quality ?? 1080);
    const burn = Boolean(options.burn ?? true);
    const text = String(options.srt ?? clip.srt ?? "");
    const openingHook = String(options.opening_hook ?? clip.opening_hook ?? "").slice(0, 80);

    if (!CROP_MODES.has(mode) || !VIRAL_PRESETS.has(style) || ![640, 720, 1080].includes(quality) || text.length > 14000) {
      throw new HttpError("Invalid render settings.", 400);
    }

    let cues = [];
    if (text.trim()) {
      try {
        cues = media.srtCues(text, end - start, true);
      } catch (err) {
        throw new HttpError(err.message, 400);
      }
    }

    const renderId = uuidHex();
    const preview = quality === 640;
    const settings = {
      start,
      end,
      mode,
      aspect_ratio: aspectRatio,
      style,
      caption_style: captionStyle,
      pan,
      burn,
      opening_hook: burn ? openingHook : "",
      srt: media.subtitleText(cues),
      hasAudio: Boolean(project.sourceInfo?.audio),
    };
    const operation = { id: renderId, project: projectId, state: "queued", message: "Queued to render" };
    this.renders.set(renderId, operation);
    this.enqueue(() => this.runRender(renderId, projectId, clipId, settings, burn ? cues : [], cues, quality, preview));
    return { ...operation };
  }

  async runRender(renderId, projectId, clipId, settings, burnCues, allCues, quality, preview) {
    const op = this.renders.get(renderId);
    if (!op) return;
    op.state = "rendering";
    op.message = "Encoding viral 9:16 video";
    try {
      const project = this.get(projectId);
      const directory = path.join(this.data, projectId);
      const name = `${preview ? "preview" : "export"}-${renderId}`;
      const trackPath = path.join(directory, "track.json");
      const energyPath = path.join(directory, "energy.json");
      const track = fs.existsSync(trackPath) ? JSON.parse(fs.readFileSync(trackPath, "utf8")) : [];
      const energies = fs.existsSync(energyPath) ? JSON.parse(fs.readFileSync(energyPath, "utf8")) : [];
      await media.render(directory, path.join(directory, project.source), track, energies, settings, burnCues, `${name}.mp4`, quality, preview);
      if (preview) {
        const thumb = `${name}.jpg`;
        await media.poster(directory, `${name}.mp4`, Math.min(0.4, (settings.end - settings.start) / 2), thumb);
        const current = this.projects.get(projectId);
        if (current) {
          const clips = current.clips.map((c) =>
            c.id === clipId
              ? { ...c, start: settings.start, end: settings.end, mode: settings.mode, aspect_ratio: settings.aspect_ratio, style: settings.style, caption_style: settings.caption_style, pan: settings.pan, burn: settings.burn, opening_hook: settings.opening_hook, preview: `${name}.mp4`, poster: thumb }
              : c
          );
          this.update(projectId, { clips });
        }
      } else if (allCues.length) {
        fs.writeFileSync(path.join(directory, `${name}.srt`), settings.srt, "utf8");
      }
      op.state = "ready";
      op.message = "Render complete";
      op.video = `${name}.mp4`;
      op.srt = allCues.length && !preview ? `${name}.srt` : "";
    } catch (err) {
      console.error(`Render ${renderId}:`, err);
      op.state = "error";
      op.message = "Rendering failed. Check the clip settings and try again.";
    }
  }
}

const studio = new Studio(DATA_DIR);
const app = express();
app.disable("x-powered-by");

app.use((req, res, next) => {
  res.setHeader("X-Content-Type-Options", "nosniff");
  res.setHeader("Referrer-Policy", "no-referrer");
  next();
});
app.use(express.json({ limit: "128kb", type: "application/json" }));

app.get("/api/health", (req, res) => {
  res.json({
    app: "Aftercut Pro",
    ffmpeg: Boolean(studio.support.available),
    speech: Boolean(studio.support.speech),
    demo: fs.existsSync(DEMO_FILE),
    maxBytes: MAX_UPLOAD,
    hasServerGeminiKey: Boolean(process.env.GEMINI_API_KEY),
    assets: listAssets(),
  });
});

app.get("/api/assets", (req, res) => res.json(listAssets()));
app.get("/api/projects", (req, res) => res.json(studio.history()));

app.get(/^\/api\/projects\/([0-9a-f]{32})$/, (req, res, next) => {
  try { res.json(studio.get(req.params[0])); } catch (err) { next(err); }
});

app.get(/^\/api\/renders\/([0-9a-f]{32})$/, (req, res) => {
  const op = studio.renders.get(req.params[0]);
  if (!op) return res.status(404).json({ error: "Render not found." });
  res.json({ ...op });
});

app.post("/api/demo", (req, res, next) => {
  try {
    const params = parseAnalysisSettings(req.body || {});
    if (!fs.existsSync(DEMO_FILE)) throw new HttpError("Bundled demo video is missing.", 404);
    const id = uuidHex();
    const dir = path.join(studio.data, id);
    fs.mkdirSync(dir, { recursive: true });
    fs.copyFileSync(DEMO_FILE, path.join(dir, "source.mp4"));
    const stat = fs.statSync(DEMO_FILE);
    res.status(202).json(studio.start(id, "Coastal Run · Sample Gameplay.mp4", "source.mp4", params, stat.size, true));
  } catch (err) { next(err); }
});

app.post("/api/youtube", (req, res, next) => {
  next(new HttpError("YouTube downloading requires yt-dlp in the local Windows app (AftercutPro.exe). Use Web Cloud Preview or upload a local video recording here.", 503));
});

const YT_FALLBACK_SCHEMA = {
  type: "object",
  properties: {
    clips: {
      type: "array",
      items: {
        type: "object",
        properties: {
          startTime: { type: "number" },
          endTime: { type: "number" },
          viralTitle: { type: "string" },
          signalScore: { type: "number" },
          hookText: { type: "string" },
          englishSrt: { type: "string" },
          hinglishSrt: { type: "string" },
        },
        required: ["startTime", "endTime", "viralTitle", "signalScore", "hookText", "englishSrt", "hinglishSrt"],
      },
      description: "Exactly 3 realistic highlight segments tailored to the YouTube video's title and creator.",
    },
  },
  required: ["clips"],
};

app.post("/api/youtube-fallback-ai", async (req, res, next) => {
  try {
    const body = req.body || {};
    const title = String(body.title || "Gaming Highlight").slice(0, 140);
    const author = String(body.author || "Creator").slice(0, 80);
    const clipLen = Math.max(10, Math.min(300, Number(body.clipLength || 20)));
    const ai = await getGeminiClient();
    const prompt =
      `YouTube Video Title: "${title}"\n` +
      `Channel / Author: "${author}"\n` +
      `Target Highlight Clip Length: ${clipLen} seconds\n\n` +
      `Create 3 realistic highlight segments tailored to this video's actual topic/game. ` +
      `Pick plausible non-overlapping timestamps (startTime, endTime = startTime + ${clipLen}), ` +
      `signalScore between 84 and 98, a punchy 4-word uppercase hookText, a high-CTR viralTitle, ` +
      `a short 3-cue englishSrt (relative to clip start: 00:00:00,000 .. 00:00:10,000), ` +
      `and a matching conversational Hinglish hinglishSrt in Roman script preserving exact timestamps.`;

    const interaction = await ai.interactions.create({
      model: "gemini-helium",
      system_instruction:
        "You are an elite YouTube Shorts producer. Return strictly valid JSON matching the schema with exactly 3 clips.",
      input: prompt,
      store: false,
      response_format: {
        type: "text",
        mime_type: "application/json",
        schema: YT_FALLBACK_SCHEMA,
      },
    });
    const parsed = JSON.parse(String(interaction.output_text || "{}"));
    const clips = (Array.isArray(parsed.clips) ? parsed.clips : []).slice(0, 3).map((c, idx) => {
      const startTime = Math.max(0, Math.round(Number(c.startTime) || (idx === 0 ? 12 : idx === 1 ? 48 : 95)));
      const endTime = Math.max(startTime + 5, Math.round(Number(c.endTime) || startTime + clipLen));
      return {
        id: idx + 1,
        startTime,
        endTime,
        viralTitle: String(c.viralTitle || `${title} #${idx + 1}`).slice(0, 120),
        signalScore: Math.max(70, Math.min(99, Math.round(Number(c.signalScore) || 92 - idx * 3))),
        hookText: String(c.hookText || "WAIT FOR THIS MOMENT").trim().toUpperCase().split(/\s+/).slice(0, 4).join(" "),
        englishSrt: String(c.englishSrt || "").trim(),
        hinglishSrt: String(c.hinglishSrt || "").trim(),
      };
    });
    if (!clips.length) throw new HttpError("Gemini returned no highlight clips.", 502);
    res.json({ clips, provider: "gemini", model: "gemini-helium" });
  } catch (err) {
    next(err);
  }
});

app.post("/api/upload", (req, res, next) => {
  if (!req.is("application/octet-stream")) return next(new HttpError("Choose a recording to upload.", 415));
  const len = Number(req.headers["content-length"]);
  if (!Number.isFinite(len) || len <= 0 || len > MAX_UPLOAD) return next(new HttpError("Invalid upload size.", 413));
  let name = "";
  try { name = decodeURIComponent(String(req.headers["x-filename"] || "")).replace(/\\/g, "/").split("/").pop() || ""; }
  catch { return next(new HttpError("Invalid filename.", 400)); }
  const suffix = path.extname(name).toLowerCase();
  if (!EXTENSIONS.has(suffix)) return next(new HttpError("Choose an MP4, MOV, MKV, WebM, or M4V recording.", 400));
  let params;
  try { params = parseAnalysisSettings(JSON.parse(String(req.headers["x-analysis"] || "{}"))); }
  catch (err) { return next(err instanceof HttpError ? err : new HttpError("Invalid analysis settings.", 400)); }

  const id = uuidHex();
  const dir = path.join(studio.data, id);
  fs.mkdirSync(dir, { recursive: true });
  const saved = `source${suffix}`;
  const out = fs.createWriteStream(path.join(dir, saved), { flags: "wx" });
  let failed = false;
  const fail = (err) => {
    if (failed) return;
    failed = true;
    out.destroy();
    fs.rmSync(dir, { recursive: true, force: true });
    next(err);
  };
  req.on("error", () => fail(new HttpError("Upload interrupted.", 400)));
  out.on("error", () => fail(new HttpError("Could not save recording.", 500)));
  req.pipe(out);
  out.on("finish", () => {
    if (failed) return;
    try { res.status(202).json(studio.start(id, name, saved, params, len, false)); }
    catch (err) { fail(err); }
  });
});

app.post("/api/ai-enhance", async (req, res, next) => {
  try {
    const body = req.body || {};
    const result = await runAiEnhance({
      englishSrt: String(body.english_srt || body.srt || ""),
      gameTitle: String(body.game_title || "Gameplay"),
      clipDuration: Number(body.clip_duration || 12),
      mode: String(body.mode || "cloud"),
    });
    const projectId = String(body.project_id || "");
    const clipId = Number(body.clip_id);
    if (IDENTIFIER.test(projectId) && Number.isInteger(clipId) && studio.projects.has(projectId)) {
      const proj = studio.get(projectId);
      const clips = (proj.clips || []).map((c) => (c.id === clipId ? { ...c, ...result } : c));
      studio.update(projectId, { clips });
    }
    res.json(result);
  } catch (err) {
    next(err);
  }
});

app.post("/api/render", (req, res, next) => {
  try { res.status(202).json(studio.queueRender(req.body || {})); } catch (err) { next(err); }
});

app.post(/^\/api\/projects\/([0-9a-f]{32})\/clips\/(\d{1,2})\/render$/, (req, res, next) => {
  try { res.status(202).json(studio.queueRender({ ...(req.body || {}), projectId: req.params[0], clipId: Number(req.params[1]) })); }
  catch (err) { next(err); }
});

app.get(/^\/media\/([0-9a-f]{32})\/([A-Za-z0-9._-]+)$/, (req, res, next) => {
  try {
    const id = req.params[0];
    const filename = req.params[1];
    if (!CLIP_FILE.test(filename)) throw new HttpError("File not found.", 404);
    const project = studio.get(id);
    const filePath = path.join(studio.data, id, filename);
    if (!fs.existsSync(filePath)) throw new HttpError("File not found.", 404);
    const ext = path.extname(filename).toLowerCase();
    if (MIME_MAP[ext]) res.setHeader("Content-Type", MIME_MAP[ext]);
    res.setHeader("Cache-Control", "private, no-store");
    if (Object.prototype.hasOwnProperty.call(req.query, "download")) {
      const stem = path.basename(project.name || "clip", path.extname(project.name || "")).toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 50) || "clip";
      res.setHeader("Content-Disposition", `attachment; filename="aftercut-pro-${stem}-${filename}"`);
    }
    res.sendFile(filePath);
  } catch (err) { next(err); }
});

app.get("/api/download-local", (_req, res, next) => {
  try {
    const outZip = path.join(os.tmpdir(), "Aftercut-Pro-Local.zip");
    const pyScript = [
      "import os, sys, zipfile",
      "root, out = sys.argv[1], sys.argv[2]",
      "items = [",
      "  'app.py', 'config.py', 'Launch Aftercut.cmd', 'build_windows.ps1',",
      "  'installer.iss', 'START_HERE.txt', 'README.md',",
      "  'core_engine', 'viral_engine', 'frontend', 'static', 'src', 'demo',",
      "  'models', 'tools', '.github/workflows/build-windows.yml'",
      "]",
      "tmp = out + '.tmp'",
      "with zipfile.ZipFile(tmp, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:",
      "  for rel in items:",
      "    full = os.path.join(root, rel)",
      "    if not os.path.exists(full):",
      "      continue",
      "    if os.path.isfile(full):",
      "      zf.write(full, arcname='AftercutPro/' + rel)",
      "    else:",
      "      for dirpath, dirnames, filenames in os.walk(full):",
      "        dirnames[:] = [d for d in dirnames if d != '__pycache__']",
      "        for fn in filenames:",
      "          if fn.endswith('.pyc'): continue",
      "          fp = os.path.join(dirpath, fn)",
      "          arc = 'AftercutPro/' + os.path.relpath(fp, root).replace(os.sep, '/')",
      "          zf.write(fp, arcname=arc)",
      "os.replace(tmp, out)",
    ].join("\n");
    const run = spawnSync("python3", ["-c", pyScript, ROOT, outZip], { encoding: "utf8" });
    if (run.status !== 0 || !fs.existsSync(outZip)) {
      throw new HttpError("Could not build local download archive.", 500);
    }
    res.setHeader("Cache-Control", "no-store");
    res.download(outZip, "Aftercut-Pro-Local.zip");
  } catch (err) {
    next(err);
  }
});

app.use("/static", express.static(STATIC_DIR, { index: false, fallthrough: false }));
app.use("/src", express.static(path.join(ROOT, "src"), { index: false, fallthrough: false }));

app.get(["/", "/studio", "/index.html"], (req, res) => {
  res.sendFile(path.join(FRONTEND_DIR, "index.html"));
});

app.use((req, res) => {
  if (req.path.startsWith("/api/")) return res.status(404).json({ error: "Endpoint not found." });
  res.sendFile(path.join(FRONTEND_DIR, "index.html"));
});

app.use((err, req, res, _next) => {
  if (err instanceof HttpError) return res.status(err.status).json({ error: err.message });
  console.error("Server error:", err?.message || err);
  res.status(502).json({ error: "AI service is currently unavailable. Try again later or use offline fallback mode." });
});

async function start() {
  studio.support = await media.capabilities();
  app.listen(PORT, HOST, () => {
    console.log(`Aftercut Pro running at http://${HOST}:${PORT}`);
    console.log(`FFmpeg: ${studio.support.available ? "ready (libx264 + libass)" : "unavailable"}`);
  });
}

start();
