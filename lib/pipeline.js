"use strict";

const { spawn } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");
const os = require("node:os");

const ROOT = path.resolve(__dirname, "..");
const MODEL = path.join(ROOT, "models", "ggml-tiny.en-q5_1.bin");
const FORMATS = "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm";
const MAX_DURATION = 3 * 60 * 60;
const RATE = 4;
const WIDTH = 64;
const HEIGHT = 36;
const SAMPLE_RATE = 4000;

class MediaError extends Error {
  constructor(message) {
    super(message);
    this.name = "MediaError";
  }
}

class CancelledError extends Error {
  constructor(message = "Processing cancelled.") {
    super(message);
    this.name = "CancelledError";
  }
}

function which(binary) {
  const dirs = (process.env.PATH || "").split(path.delimiter);
  for (const dir of dirs) {
    if (!dir) continue;
    const candidate = path.join(dir, binary);
    try {
      fs.accessSync(candidate, fs.constants.X_OK);
      if (fs.statSync(candidate).isFile()) return candidate;
    } catch {
      // continue
    }
  }
  return null;
}

const FFMPEG = which("ffmpeg");
const FFPROBE = which("ffprobe");

function runBinary(executable, args, { cwd, timeout = 2400_000, signal } = {}) {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      return reject(new CancelledError(signal.reason || "Processing cancelled."));
    }
    const child = spawn(executable, args.map(String), {
      cwd,
      stdio: ["ignore", "pipe", "pipe"],
    });
    const stdoutChunks = [];
    const stderrChunks = [];
    let settled = false;

    const cleanup = () => {
      if (timer) clearTimeout(timer);
      if (signal && onAbort) signal.removeEventListener("abort", onAbort);
    };
    const killChild = () => {
      try {
        child.kill("SIGKILL");
      } catch {
        // already exited
      }
    };
    const onAbort = signal
      ? () => {
          if (settled) return;
          settled = true;
          killChild();
          cleanup();
          reject(new CancelledError(signal.reason || "Processing cancelled."));
        }
      : null;

    if (signal) signal.addEventListener("abort", onAbort, { once: true });

    const timer = setTimeout(() => {
      if (settled) return;
      settled = true;
      killChild();
      cleanup();
      reject(new MediaError("Media processing timed out."));
    }, timeout);

    child.stdout.on("data", (chunk) => stdoutChunks.push(chunk));
    child.stderr.on("data", (chunk) => stderrChunks.push(chunk));
    child.on("error", (err) => {
      if (settled) return;
      settled = true;
      cleanup();
      reject(new MediaError(err.message));
    });
    child.on("close", (code) => {
      if (settled) return;
      settled = true;
      cleanup();
      if (code !== 0) {
        const stderr = Buffer.concat(stderrChunks).toString("utf8").trim().slice(-1600);
        return reject(new MediaError(stderr || `${path.basename(executable)} exited with code ${code}`));
      }
      resolve(Buffer.concat(stdoutChunks));
    });
  });
}

function sourceOptions(filePath) {
  return ["-protocol_whitelist", "file,pipe", "-format_whitelist", FORMATS, "-i", filePath];
}

function ffmpeg(args, options) {
  return runBinary(FFMPEG, ["-hide_banner", "-nostdin", "-loglevel", "error", "-y", ...args], options);
}

async function capabilities() {
  if (!FFMPEG || !FFPROBE) {
    return { available: false, speech: false, encoder: "none" };
  }
  try {
    const [filtersBuf, encodersBuf] = await Promise.all([
      runBinary(FFMPEG, ["-hide_banner", "-filters"], { timeout: 20_000 }),
      runBinary(FFMPEG, ["-hide_banner", "-encoders"], { timeout: 20_000 }),
    ]);
    const filters = filtersBuf.toString("utf8");
    const encoders = encodersBuf.toString("utf8");
    const hasAss = /\bass\s+V->V/.test(filters);
    const hasX264 = encoders.includes("libx264 ");
    const hasWhisper = fs.existsSync(MODEL) && /\bwhisper\s+A->A/.test(filters);
    return { available: hasAss && hasX264, speech: hasWhisper, encoder: hasX264 ? "libx264" : "none" };
  } catch {
    return { available: false, speech: false, encoder: "none" };
  }
}

function parseFraction(text) {
  if (!text || typeof text !== "string") return 0;
  const parts = text.replace(":", "/").split("/");
  if (parts.length === 1) {
    const n = Number(parts[0]);
    return Number.isFinite(n) ? n : 0;
  }
  const num = Number(parts[0]);
  const den = Number(parts[1]);
  if (!Number.isFinite(num) || !Number.isFinite(den) || den === 0) return 0;
  return num / den;
}

async function describe(filePath, signal) {
  let data;
  try {
    const out = await runBinary(
      FFPROBE,
      ["-v", "error", ...sourceOptions(filePath), "-show_streams", "-show_format", "-of", "json"],
      { timeout: 45_000, signal }
    );
    data = JSON.parse(out.toString("utf8"));
  } catch (err) {
    if (err instanceof CancelledError) throw err;
    throw new MediaError("This file could not be read as a supported video recording.");
  }
  const streams = Array.isArray(data?.streams) ? data.streams : [];
  const video = streams.find((s) => s.codec_type === "video" && !(s.disposition && s.disposition.attached_pic));
  if (!video) throw new MediaError("This file could not be read as a supported video recording.");
  const duration = Number(video.duration ?? data?.format?.duration);
  let width = Number(video.width);
  let height = Number(video.height);
  if (!Number.isFinite(duration) || duration < 0.5 || duration > MAX_DURATION || Math.min(width, height) < 2 || Math.max(width, height) > 8192) {
    throw new MediaError("Use a video between 0.5 seconds and 3 hours, up to 8192 pixels on either side.");
  }
  const rotEntry = (video.side_data_list || []).find((s) => s && typeof s.rotation === "number");
  const rotation = rotEntry ? rotEntry.rotation : 0;
  let sar = parseFraction(video.sample_aspect_ratio || "1:1");
  if (!sar || sar <= 0) sar = 1;
  const fps = parseFraction(video.avg_frame_rate || "0");
  width = Math.round(width * sar);
  if (Math.abs(Math.round(rotation / 90)) % 2 === 1) [width, height] = [height, width];
  return {
    duration: Number(duration.toFixed(3)),
    width,
    height,
    fps: Number(fps.toFixed(1)),
    audio: streams.some((s) => s.codec_type === "audio"),
  };
}

function streamChunks(filePath, options, chunkSize, onChunk, signal) {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) return reject(new CancelledError(signal.reason || "Processing cancelled."));
    const child = spawn(
      FFMPEG,
      ["-hide_banner", "-nostdin", "-loglevel", "error", ...sourceOptions(filePath), "-t", String(MAX_DURATION), ...options, "pipe:1"],
      { stdio: ["ignore", "pipe", "pipe"] }
    );
    const stderrChunks = [];
    let pending = Buffer.alloc(0);
    let settled = false;
    const cleanup = () => {
      if (signal && onAbort) signal.removeEventListener("abort", onAbort);
    };
    const onAbort = signal
      ? () => {
          if (settled) return;
          settled = true;
          try {
            child.kill("SIGKILL");
          } catch {
            // ignore
          }
          cleanup();
          reject(new CancelledError(signal.reason || "Processing cancelled."));
        }
      : null;
    if (signal) signal.addEventListener("abort", onAbort, { once: true });
    child.stdout.on("data", (data) => {
      pending = pending.length ? Buffer.concat([pending, data]) : data;
      while (pending.length >= chunkSize) {
        const chunk = pending.subarray(0, chunkSize);
        pending = pending.subarray(chunkSize);
        onChunk(chunk);
      }
    });
    child.stderr.on("data", (data) => stderrChunks.push(data));
    child.on("error", (err) => {
      if (settled) return;
      settled = true;
      cleanup();
      reject(new MediaError(err.message));
    });
    child.on("close", (code) => {
      if (settled) return;
      settled = true;
      cleanup();
      if (code !== 0) return reject(new MediaError(Buffer.concat(stderrChunks).toString("utf8").slice(-1000) || "Decode failed."));
      if (pending.length > 0) onChunk(pending);
      resolve();
    });
  });
}

function median(values) {
  if (!values.length) return 0;
  const sorted = [...values].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 === 1 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
}

function fmean(values) {
  if (!values.length) return 0;
  let total = 0;
  for (let i = 0; i < values.length; i += 1) total += values[i];
  return total / values.length;
}

function percentile(values, fraction) {
  const ordered = [...values].sort((a, b) => a - b);
  return ordered[Math.round((ordered.length - 1) * fraction)];
}

async function motionTrack(filePath, signal) {
  const frameSize = WIDTH * HEIGHT;
  const events = [];
  let prior = null;
  let position = 0.5;
  const counts = [104, 208, 208, 208, 208, 208, 208, 104];
  const totalCount = 1456;
  await streamChunks(
    filePath,
    ["-map", "0:V:0", "-an", "-vf", `fps=${RATE},scale=${WIDTH}:${HEIGHT}:flags=area,format=gray`, "-f", "rawvideo"],
    frameSize,
    (frame) => {
      if (frame.length !== frameSize) return;
      const current = Buffer.from(frame);
      if (!prior) {
        prior = current;
        events.push([0, 0, position]);
        return;
      }
      const changes = [0, 0, 0, 0, 0, 0, 0, 0];
      for (let y = 5; y < HEIGHT - 5; y += 1) {
        const row = y * WIDTH;
        for (let x = 4; x < WIDTH - 4; x += 1) changes[x >> 3] += Math.abs(current[row + x] - prior[row + x]);
      }
      const density = changes.map((total, i) => total / counts[i]);
      let changeSum = 0;
      for (let i = 0; i < 8; i += 1) changeSum += changes[i];
      const delta = changeSum / totalCount;
      let curSum = 0;
      let prevSum = 0;
      for (let i = 0; i < frameSize; i += 1) {
        curSum += current[i];
        prevSum += prior[i];
      }
      const meanShift = Math.abs(curSum - prevSum) / frameSize;
      const cut = Math.min(1, Math.max(0, (delta - 23) / 30));
      const motion = Math.max(0, delta - meanShift * 0.68) * (1 - 0.55 * cut);
      const floor = median(density);
      const weights = density.map((val, i) => Math.max(0, val - floor - 2) * 0.72 ** Math.abs(i - 3.5));
      const weightSum = weights.reduce((a, b) => a + b, 0);
      let anchor = 0.5;
      if (weightSum > 8 && cut < 0.5) {
        let weighted = 0;
        for (let i = 0; i < 8; i += 1) weighted += ((i + 0.5) / 8) * weights[i];
        anchor = weighted / weightSum;
      }
      position += Math.min(0.065, Math.max(-0.065, (anchor - position) * 0.22));
      events.push([motion, cut, Number(position.toFixed(3))]);
      prior = current;
    },
    signal
  );
  if (!events.length) throw new MediaError("No decodable video frames were found.");
  return events;
}

async function audioTrack(filePath, signal) {
  const energies = [];
  const chunkSize = (SAMPLE_RATE / RATE) * 2;
  await streamChunks(
    filePath,
    ["-map", "0:a:0", "-vn", "-ac", "1", "-ar", String(SAMPLE_RATE), "-f", "s16le"],
    chunkSize,
    (chunk) => {
      const sampleCount = Math.floor(chunk.length / 2);
      if (!sampleCount) return;
      let sumSq = 0;
      for (let i = 0; i < sampleCount; i += 1) {
        const sample = chunk.readInt16LE(i * 2);
        sumSq += sample * sample;
      }
      energies.push(Math.sqrt(sumSq / sampleCount) / 32768);
    },
    signal
  );
  return energies;
}

function makeCandidates(track, energies, duration, lengthInput, count, profile) {
  const motion = track.map((e) => e[0]);
  const motionBase = percentile(motion, 0.5);
  const motionScale = Math.max(7, percentile(motion, 0.9) - motionBase);
  const audio = track.map((_, i) => (i < energies.length ? energies[i] : 0));
  const audioBase = percentile(audio, 0.5);
  const audioScale = Math.max(0.05, percentile(audio, 0.9) - audioBase);
  const [wm, wa, wc] = { balanced: [0.52, 0.35, 0.13], action: [0.68, 0.24, 0.08], reactions: [0.32, 0.58, 0.1] }[profile];

  const scores = [];
  const signals = [];
  for (let i = 0; i < track.length; i += 1) {
    const [movement, cut] = track[i];
    const baseline = audio.slice(Math.max(0, i - RATE * 2), i);
    const localAudio = baseline.length ? median(baseline) : audioBase;
    const visual = Math.min(1.3, Math.max(0, movement - motionBase * 0.67) / motionScale);
    const loudness = Math.max(0, audio[i] - audioBase * 0.75);
    const onset = Math.max(0, audio[i] - Math.max(0.012, localAudio));
    const sound = Math.min(1.3, (0.52 * loudness + 0.48 * onset) / audioScale);
    scores.push(visual * wm + sound * wa + cut * wc);
    signals.push([visual, sound, cut]);
  }
  const smoothed = scores.map((score, i) => 0.34 * score + 0.43 * fmean(scores.slice(Math.max(0, i - 3), i + 4)) + 0.23 * fmean(scores.slice(Math.max(0, i - RATE), i + RATE + 1)));
  const indices = Array.from({ length: track.length }, (_, i) => i).sort((a, b) => smoothed[b] - smoothed[a]);
  const clips = [];
  const length = Math.min(lengthInput, duration);
  const threshold = Math.max(0.105, percentile(smoothed, 0.55) * 1.33);

  for (const idx of indices) {
    if (clips.length >= count || smoothed[idx] < threshold) break;
    const peak = Math.min(duration, idx / RATE);
    const start = Math.max(0, Math.min(duration - length, peak - length * 0.34));
    const end = Math.min(duration, start + length);
    if (clips.some((c) => Math.max(0, Math.min(end, c.end) - Math.max(start, c.start)) > length * 0.28)) continue;
    const moment = signals.slice(Math.max(0, idx - 3), idx + 4);
    const visual = Math.max(...moment.map((m) => m[0]));
    const sound = Math.max(...moment.map((m) => m[1]));
    const cut = Math.max(...moment.map((m) => m[2]));
    const title = visual >= 0.32 && sound >= 0.35 ? "Motion + audio spike" : sound * wa > visual * wm && sound * wa >= cut * wc ? "Audio spike" : cut * wc > visual * wm ? "Scene change" : "Fast movement";
    const reasons = [
      [visual, "Motion burst"],
      [sound, "Audio spike"],
      [cut, "Scene change"],
    ]
      .filter(([v]) => v >= 0.32)
      .map(([, label]) => label);
    clips.push({ start: Number(start.toFixed(3)), end: Number(end.toFixed(3)), peak: Number(peak.toFixed(2)), score: Math.round(100 * Math.min(1, smoothed[idx] / 1.1)), title, reasons });
  }
  if (!clips.length) clips.push({ start: 0, end: length, peak: Math.min(length / 2, duration), score: 0, title: "Manual review", reasons: ["No strong signal"] });
  clips.forEach((clip, idx) => { clip.id = idx + 1; });
  const bins = Math.min(120, smoothed.length);
  const envelope = [];
  for (let i = 0; i < bins; i += 1) {
    const slice = smoothed.slice(Math.floor((i * smoothed.length) / bins), Math.floor(((i + 1) * smoothed.length) / bins));
    envelope.push(Number(Math.max(...slice).toFixed(3)));
  }
  return { clips, envelope };
}

function clockValue(text) {
  const [hours, minutes, seconds] = text.replace(",", ".").split(":");
  return Number(hours) * 3600 + Number(minutes) * 60 + Number(seconds);
}

function srtCues(content, duration, strict = false) {
  const clean = String(content || "").trim().replace(/^\uFEFF/, "");
  const cues = [];
  for (const block of clean.replace(/\r/g, "").split(/\n\s*\n/)) {
    if (!block.trim()) continue;
    const lines = block.split("\n");
    const hasIndex = lines.length > 1 && /^\d+$/.test(lines[0].trim());
    const timingLine = (hasIndex ? lines[1] : lines[0]).trim();
    const timing = timingLine.match(/^(\d{2}:\d{2}:\d{2}[,.]\d{3})\s+-->\s+(\d{2}:\d{2}:\d{2}[,.]\d{3})$/);
    if (!timing) {
      if (strict) throw new MediaError("Each caption needs an SRT timestamp, followed by its text.");
      continue;
    }
    const start = clockValue(timing[1]);
    const end = clockValue(timing[2]);
    const text = lines.slice(hasIndex ? 2 : 1).join(" ").trim();
    if (start >= end || start >= duration || (strict && end > duration + 0.05)) {
      if (strict) throw new MediaError("Caption times must be in order and inside the selected clip.");
      continue;
    }
    if (text) cues.push([start, Math.min(end, duration), text.slice(0, 200)]);
  }
  return cues.sort((a, b) => a[0] - b[0]);
}

function timestamp(seconds, vtt = false) {
  let ms = Math.max(0, Math.round(seconds * 1000));
  const hours = Math.floor(ms / 3600000);
  ms %= 3600000;
  const minutes = Math.floor(ms / 60000);
  ms %= 60000;
  const sec = Math.floor(ms / 1000);
  ms %= 1000;
  return `${String(hours).padStart(2, "0")}:${String(minutes).padStart(2, "0")}:${String(sec).padStart(2, "0")}${vtt ? "." : ","}${String(ms).padStart(3, "0")}`;
}

function subtitleText(cues, vtt = false) {
  const content = cues.map(([start, end, text], i) => `${i + 1}\n${timestamp(start, vtt)} --> ${timestamp(end, vtt)}\n${text}`).join("\n\n");
  return (vtt ? "WEBVTT\n\n" : "") + content + (content ? "\n" : "");
}

function wrapText(text, width) {
  const words = text.split(/\s+/).filter(Boolean);
  const lines = [];
  let line = "";
  for (const word of words) {
    if (!line) line = word;
    else if (line.length + 1 + word.length <= width) line += " " + word;
    else { lines.push(line); line = word; }
  }
  if (line) lines.push(line);
  return lines;
}

function assEscape(val) {
  return String(val || "").replace(/\\/g, "＼").replace(/\{/g, "｛").replace(/\}/g, "｝").replace(/\n/g, " ");
}

const CAPTION_STYLES = new Set([
  "hormozi_bounce",
  "karaoke_highlight",
  "neon_gaming_glow",
  "impact_shake",
  "minimal_box",
]);

function normalizeCaptionStyle(stylePreset) {
  const key = String(stylePreset || "hormozi_bounce").trim().toLowerCase();
  if (CAPTION_STYLES.has(key)) return key;
  const aliases = {
    hormozi: "hormozi_bounce",
    karaoke: "karaoke_highlight",
    neon: "neon_gaming_glow",
    gaming: "neon_gaming_glow",
    shake: "impact_shake",
    impact: "impact_shake",
    minimal: "minimal_box",
    pill: "minimal_box",
    minimal_pill: "minimal_box",
  };
  return aliases[key] || "hormozi_bounce";
}

function formatAssTime(seconds) {
  let cs = Math.max(0, Math.round(seconds * 100));
  const hours = Math.floor(cs / 360000);
  cs %= 360000;
  const minutes = Math.floor(cs / 6000);
  cs %= 6000;
  const secs = Math.floor(cs / 100);
  const centis = cs % 100;
  return `${hours}:${String(minutes).padStart(2, "0")}:${String(secs).padStart(2, "0")}.${String(centis).padStart(2, "0")}`;
}

function chunkWords(words, maxWords) {
  const out = [];
  for (let i = 0; i < words.length; i += maxWords) out.push(words.slice(i, i + maxWords));
  return out;
}

function buildViralAssFromCues(cues, stylePreset = "hormozi_bounce", openingHook = "", playResX = 540, playResY = 960) {
  const preset = normalizeCaptionStyle(stylePreset);
  const isWide = playResX > playResY;
  const capMarginV = isWide ? 62 : 148;
  const hookMarginV = isWide ? 44 : 112;
  const header = `[Script Info]
ScriptType: v4.00+
PlayResX: ${playResX}
PlayResY: ${playResY}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Hormozi,DejaVu Sans,36,&H00FFFFFF,&H0015CCFA,&H0009090B,&HA0000000,-1,0,0,0,100,100,0.6,0,1,4,2.5,2,34,34,${capMarginV},1
Style: Karaoke,DejaVu Sans,34,&H0015CCFA,&H00FFFFFF,&H0009090B,&H90000000,-1,0,0,0,100,100,0.5,0,1,3.5,2,2,34,34,${capMarginV},1
Style: NeonGlow,DejaVu Sans,35,&H00ED3A7C,&H00EED322,&H00ED3A7C,&H00000000,-1,0,0,0,100,100,0.8,0,1,6,0,2,34,34,${capMarginV},1
Style: NeonFront,DejaVu Sans,35,&H00FFFFFF,&H00FFFFFF,&H00120D1A,&H80000000,-1,0,0,0,100,100,0.8,0,1,2,1.5,2,34,34,${capMarginV},1
Style: ImpactShake,DejaVu Sans,37,&H00FFFFFF,&H004444EF,&H0009090B,&HC0000000,-1,0,0,0,100,100,0.6,0,1,4.5,3,2,34,34,${capMarginV},1
Style: MinimalBox,DejaVu Sans,28,&H00FFFFFF,&H00FFFFFF,&H9909090B,&H9909090B,-1,0,0,0,100,100,0.2,0,3,10,0,2,44,44,${capMarginV},1
Style: HookGlow,DejaVu Sans,40,&H00ED3A7C,&H00EED322,&H00A832F0,&H00000000,-1,0,0,0,100,100,1.0,0,1,7,0,8,34,34,${hookMarginV},1
Style: HookFront,DejaVu Sans,40,&H00FFFFFF,&H00FFFFFF,&H00120D1A,&H80000000,-1,0,0,0,100,100,1.0,0,1,2.5,2,8,34,34,${hookMarginV},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
`;
  const lines = [];
  const hook = assEscape(openingHook.trim().toUpperCase());
  if (hook) {
    const wrappedHook = wrapText(hook, 16).slice(0, 2).join("\\N");
    lines.push(`Dialogue: 2,0:00:00.00,0:00:03.00,HookGlow,,0,0,0,,{\\an8\\blur8\\fad(120,250)\\t(0,180,\\fscx108\\fscy108)\\t(180,320,\\fscx100\\fscy100)}${wrappedHook}\n`);
    lines.push(`Dialogue: 3,0:00:00.00,0:00:03.00,HookFront,,0,0,0,,{\\an8\\fad(120,250)\\t(0,180,\\fscx108\\fscy108)\\t(180,320,\\fscx100\\fscy100)}${wrappedHook}\n`);
  }

  let chunkIdx = 0;
  for (const [start, end, value] of cues) {
    const plain = assEscape(value);
    if (!plain || end <= start) continue;
    const words = plain.split(/\s+/).filter(Boolean);
    if (!words.length) continue;

    if (preset === "minimal_box") {
      const wrapped = wrapText(plain, 26);
      const pairs = [];
      for (let i = 0; i < wrapped.length; i += 2) pairs.push(wrapped.slice(i, i + 2));
      for (let i = 0; i < pairs.length; i += 1) {
        const a = formatAssTime(start + ((end - start) * i) / pairs.length);
        const b = formatAssTime(start + ((end - start) * (i + 1)) / pairs.length);
        if (a !== b) lines.push(`Dialogue: 1,${a},${b},MinimalBox,,0,0,0,,{\\fad(80,100)}${pairs[i].join("\\N")}\n`);
      }
      chunkIdx += 1;
      continue;
    }

    const perChunk = preset === "karaoke_highlight" ? 4 : 3;
    const chunks = chunkWords(words, perChunk);
    const totalSpan = Math.max(0.05, end - start);

    for (let i = 0; i < chunks.length; i += 1) {
      const chunk = chunks[i];
      const sT = start + (totalSpan * i) / chunks.length;
      const eT = start + (totalSpan * (i + 1)) / chunks.length;
      const a = formatAssTime(sT);
      const b = formatAssTime(eT);
      if (a === b) continue;

      if (preset === "hormozi_bounce") {
        const anim = "{\\fscx75\\fscy75\\t(0,70,\\fscx112\\fscy112)\\t(70,130,\\fscx100\\fscy100)}";
        const body = chunk
          .map((w, idx) => {
            const mod = (idx + chunkIdx) % 3;
            const color = mod === 1 ? "&H0015CCFA&" : mod === 2 ? "&H005EFE39&" : "&H00FFFFFF&";
            return `{\\c${color}}${assEscape(w).toUpperCase()}`;
          })
          .join(" ");
        lines.push(`Dialogue: 1,${a},${b},Hormozi,,0,0,0,,${anim}${body}\n`);
      } else if (preset === "karaoke_highlight") {
        const anim = "{\\fscx92\\fscy92\\t(0,65,\\fscx100\\fscy100)}";
        const totalCs = Math.max(12, Math.round((eT - sT) * 100));
        const weights = chunk.map((w) => Math.max(2, w.length));
        const sumW = weights.reduce((acc, v) => acc + v, 0) || 1;
        let used = 0;
        const body = chunk
          .map((w, idx) => {
            let cs;
            if (idx === chunk.length - 1) cs = Math.max(6, totalCs - used);
            else {
              cs = Math.max(6, Math.round((totalCs * weights[idx]) / sumW));
              used += cs;
            }
            return `{\\k${cs}}${assEscape(w).toUpperCase()}`;
          })
          .join(" ");
        lines.push(`Dialogue: 1,${a},${b},Karaoke,,0,0,0,,${anim}${body}\n`);
      } else if (preset === "neon_gaming_glow") {
        const glowColor = chunkIdx % 2 === 0 ? "&H00ED3A7C&" : "&H00EED322&";
        const up = chunk.map((w) => assEscape(w).toUpperCase()).join(" ");
        const glowTag = `{\\blur10\\c${glowColor}\\3c${glowColor}\\fscx86\\fscy86\\t(0,80,\\fscx106\\fscy106)\\t(80,150,\\fscx100\\fscy100)}`;
        const frontTag = "{\\fscx86\\fscy86\\t(0,80,\\fscx106\\fscy106)\\t(80,150,\\fscx100\\fscy100)}";
        lines.push(`Dialogue: 0,${a},${b},NeonGlow,,0,0,0,,${glowTag}${up}\n`);
        lines.push(`Dialogue: 1,${a},${b},NeonFront,,0,0,0,,${frontTag}${up}\n`);
      } else if (preset === "impact_shake") {
        const tilt = chunkIdx % 2 === 0 ? -3 : 3;
        const anim = `{\\frz${tilt}\\fscx128\\fscy128\\t(0,55,\\fscx96\\fscy96)\\t(55,110,\\fscx102\\fscy102)\\t(110,160,\\fscx100\\fscy100)}`;
        const body = chunk
          .map((w, idx) => {
            const color = (idx + chunkIdx) % 2 === 1 ? "&H004444EF&" : "&H00FFFFFF&";
            return `{\\c${color}}${assEscape(w).toUpperCase()}`;
          })
          .join(" ");
        lines.push(`Dialogue: 1,${a},${b},ImpactShake,,0,0,0,,${anim}${body}\n`);
      }
      chunkIdx += 1;
    }
  }
  return header + lines.join("");
}

function assText(cues, openingHook = "", captionStyle = "hormozi_bounce", playResX = 540, playResY = 960) {
  return buildViralAssFromCues(cues, captionStyle, openingHook, playResX, playResY);
}

function peakWindow(energies, start, length) {
  if (!energies || !energies.length || length <= 1.8) {
    const t0 = Math.max(0, length * 0.35);
    return [t0, Math.min(length, t0 + 1.6)];
  }
  const first = Math.max(0, Math.floor(start * RATE));
  const last = Math.min(energies.length, Math.floor((start + length) * RATE));
  if (last - first < 4) {
    const t0 = Math.max(0, length * 0.35);
    return [t0, Math.min(length, t0 + 1.6)];
  }
  let peakIdx = 0;
  let peakVal = -1;
  for (let i = first; i < last; i += 1) {
    if (energies[i] > peakVal) {
      peakVal = energies[i];
      peakIdx = i - first;
    }
  }
  const peakSec = peakIdx / RATE;
  const wStart = Math.max(0.2, Math.min(length - 1.5, peakSec - 0.6));
  const wEnd = Math.min(length - 0.2, wStart + 1.6);
  return [Number(wStart.toFixed(2)), Number(wEnd.toFixed(2))];
}

function viralStyleFilters(style, energies, start, length, width, height) {
  const [s0, s1] = peakWindow(energies, start, length);
  if (style === "vip_slowmo_4k") {
    return {
      vfx:
        `split=3[sa][sb][sc];` +
        `[sa]trim=0:${s0},setpts=PTS-STARTPTS[va];` +
        `[sb]trim=${s0}:${s1},setpts=1.5*(PTS-STARTPTS),minterpolate=fps=30:mi_mode=blend[vb];` +
        `[sc]trim=${s1}:${length.toFixed(2)},setpts=PTS-STARTPTS[vc];` +
        `[va][vb][vc]concat=n=3:v=1:a=0,unsharp=5:5:1.2:5:5:0.0,eq=contrast=1.12:saturation=1.18:brightness=0.02`,
      afx:
        `asplit=3[aa_s][ab_s][ac_s];` +
        `[aa_s]atrim=0:${s0},asetpts=PTS-STARTPTS[aa];` +
        `[ab_s]atrim=${s0}:${s1},asetpts=PTS-STARTPTS,atempo=0.667[ab];` +
        `[ac_s]atrim=${s1}:${length.toFixed(2)},asetpts=PTS-STARTPTS[ac];` +
        `[aa][ab][ac]concat=n=3:v=0:a=1`,
    };
  }
  if (style === "attitude_phonk") {
    const zoomExpr = `if(between(t,${s0},${s1}),1.12,1.0)`;
    return {
      vfx:
        `colorbalance=rs=-0.08:gs=0.03:bs=0.11:rh=0.06:gh=-0.02:bh=0.08,` +
        `eq=contrast=1.18:saturation=1.08:brightness=-0.05,` +
        `tmix=frames=2:weights='1 0.65',` +
        `scale=w='trunc(iw*${zoomExpr}/2)*2':h='trunc(ih*${zoomExpr}/2)*2':eval=frame,` +
        `crop=${width}:${height}:(iw-${width})/2:(ih-${height})/2,vignette=PI/4.2`,
      afx: "",
    };
  }
  if (style === "sad_cinematic") {
    return {
      vfx:
        `setpts=1.2*PTS,minterpolate=fps=30:mi_mode=blend,` +
        `colorbalance=rs=-0.10:gs=-0.02:bs=0.14:rm=-0.06:gm=0.0:bm=0.09,` +
        `eq=contrast=1.08:saturation=0.58:brightness=-0.06,vignette=PI/3.8`,
      afx: "atempo=0.833",
    };
  }
  return { vfx: "", afx: "" };
}

function cropCurve(track, start, length) {
  if (!track || !track.length) return ".5";
  const step = 1.5;
  const count = Math.ceil(length / step);
  const points = Array.from({ length: count + 1 }, (_, i) => Math.min(length, i * step));
  const positions = points.map((moment) => {
    const index = Math.min(track.length - 1, Math.round((start + moment) * RATE));
    return fmean(track.slice(Math.max(0, index - 3), index + 4));
  });
  let expr = positions[0].toFixed(3);
  for (let i = 0; i < points.length - 1; i += 1) {
    const a = points[i];
    const b = points[i + 1];
    const delta = positions[i + 1] - positions[i];
    if (Math.abs(delta) >= 0.004 && b > a) {
      expr += `+(${delta.toFixed(4)})*clip((t-${a.toFixed(3)})/${(b - a).toFixed(3)}\\,0\\,1)`;
    }
  }
  return expr;
}

function normalizeCropMode(mode) {
  if (mode === "auto" || mode === "follow_motion") return "follow_motion";
  if (mode === "fit" || mode === "blurred_fill") return "blurred_fill";
  if (mode === "manual") return "manual";
  return "center";
}

async function render(directory, sourcePath, track, energies, settings, cues, output, resolution, preview = false, signal) {
  const aspectRatio = String(settings.aspect_ratio || "9:16").trim() === "16:9" ? "16:9" : "9:16";
  const dims = aspectRatio === "16:9"
    ? { 640: [640, 360], 720: [1280, 720], 1080: [1920, 1080] }[resolution]
    : { 640: [360, 640], 720: [720, 1280], 1080: [1080, 1920] }[resolution];
  const [playX, playY] = aspectRatio === "16:9" ? [960, 540] : [540, 960];
  const [width, height] = dims;
  const start = settings.start;
  const end = settings.end;
  const length = end - start;
  const mode = normalizeCropMode(settings.mode);
  const style = settings.style || "clean";
  const openingHook = settings.opening_hook || "";
  const captionStyle = settings.caption_style || "hormozi_bounce";

  let filtergraph = "[0:V:0]scale=trunc(iw*sar/2)*2:trunc(ih/2)*2,setsar=1";
  if (mode === "blurred_fill") {
    filtergraph +=
      `,split[full][fg];[full]scale=${width}:${height}:force_original_aspect_ratio=increase:force_divisible_by=2,crop=${width}:${height},gblur=sigma=18,eq=brightness=-0.18[bg];` +
      `[fg]scale=${width}:${height}:force_original_aspect_ratio=decrease:force_divisible_by=2[front];[bg][front]overlay=(W-w)/2:(H-h)/2`;
  } else {
    const anchor = mode === "follow_motion" ? cropCurve(track, start, length) : mode === "manual" ? Number(settings.pan ?? 0.5).toFixed(4) : ".5";
    const rw = aspectRatio === "16:9" ? "16" : "9";
    const rh = aspectRatio === "16:9" ? "9" : "16";
    filtergraph +=
      `,crop=w='max(2,trunc(min(iw,ih*${rw}/${rh})/2)*2)':` +
      `h='max(2,trunc(min(ih,iw*${rh}/${rw})/2)*2)':` +
      `x='clip(iw*(${anchor})-ow/2,0,iw-ow)':y='(ih-oh)/2',scale=${width}:${height}`;
  }
  filtergraph += ",setsar=1,fps=30";

  const { vfx, afx } = viralStyleFilters(style, energies, start, length, width, height);
  if (vfx) filtergraph += `,${vfx}`;

  const assFile = output.replace(/\.mp4$/, ".ass");
  const assPath = path.join(directory, assFile);
  const temporary = output.replace(/\.mp4$/, ".part.mp4");
  const tempPath = path.join(directory, temporary);
  const outPath = path.join(directory, output);

  if ((cues && cues.length) || openingHook) {
    fs.writeFileSync(assPath, assText(cues || [], openingHook, captionStyle, playX, playY), "utf8");
    filtergraph += `,ass=${assFile}`;
  }
  filtergraph += ",format=yuv420p[out]";

  const useAfx = Boolean(afx && settings.hasAudio !== false);
  if (useAfx) {
    filtergraph += `;[0:a:0]${afx}[aout]`;
  }

  const encoding = ["-c:v", "libx264", "-threads", "4", "-preset", preview ? "ultrafast" : "veryfast", "-crf", preview ? "23" : "20"];

  try {
    await ffmpeg(
      [
        "-ss", start.toFixed(3),
        ...sourceOptions(path.basename(sourcePath)),
        "-t", length.toFixed(3),
        "-filter_complex_threads", "2",
        "-filter_complex", filtergraph,
        "-map", "[out]",
        "-map", useAfx ? "[aout]" : "0:a:0?",
        ...encoding,
        "-c:a", "aac",
        "-b:a", "128k",
        "-movflags", "+faststart",
        "-map_metadata", "-1",
        "-map_chapters", "-1",
        temporary,
      ],
      { cwd: directory, signal }
    );
    fs.renameSync(tempPath, outPath);
  } finally {
    fs.rmSync(tempPath, { force: true });
    fs.rmSync(assPath, { force: true });
  }
}

async function poster(directory, output, timeSec, filename, signal) {
  await ffmpeg(["-ss", Math.max(0, timeSec).toFixed(3), ...sourceOptions(output), "-frames:v", "1", "-q:v", "4", filename], { cwd: directory, signal });
}

async function analyze(directory, sourcePath, params, support, update, signal) {
  const data = await describe(sourcePath, signal);
  if (data.duration > (params.max_duration || MAX_DURATION)) {
    throw new MediaError("Recording exceeds the configured duration limit.");
  }
  update(12, "Scanning frame motion and cuts", { sourceInfo: data });
  const track = await motionTrack(sourcePath, signal);
  update(40, "Measuring audio peaks");
  const energies = data.audio ? await audioTrack(sourcePath, signal) : [];
  const { clips, envelope } = makeCandidates(track, energies, data.duration, params.length, params.count, params.profile);
  const trackPositions = track.map((row) => row[2]);
  fs.writeFileSync(path.join(directory, "track.json"), JSON.stringify(trackPositions), "utf8");
  fs.writeFileSync(path.join(directory, "energy.json"), JSON.stringify(energies.map((e) => Number(e.toFixed(5)))), "utf8");

  for (let i = 0; i < clips.length; i += 1) {
    if (signal?.aborted) throw new CancelledError(signal.reason || "Processing cancelled.");
    const clip = clips[i];
    const progress = 51 + Math.round((i * 46) / clips.length);
    const length = clip.end - clip.start;
    clip.srt = "";
    clip.hinglish_srt = "";
    clip.viral_titles = [];
    clip.opening_hook = "";
    clip.meme_cues = [];
    clip.captionNote = !data.audio ? "This recording has no audio track." : "Click Generate Hinglish SRT & Viral Titles or add captions manually.";
    clip.mode = "follow_motion";
    clip.aspect_ratio = String(params.aspect_ratio || "9:16") === "16:9" ? "16:9" : "9:16";
    clip.style = "clean";
    clip.caption_style = "hormozi_bounce";
    clip.pan = 0.5;
    clip.burn = true;
    clip.preview = `clip-${clip.id}.mp4`;
    clip.poster = `clip-${clip.id}.jpg`;
    update(progress + 5, `Reframing highlight ${i + 1} of ${clips.length}`);
    await render(directory, sourcePath, trackPositions, energies, { ...clip, hasAudio: data.audio }, [], clip.preview, 640, true, signal);
    await poster(directory, clip.preview, Math.min(Math.max(0.02, length - 0.15), clip.peak - clip.start), clip.poster, signal);
  }
  return { clips, envelope, sourceInfo: data };
}

module.exports = {
  ROOT,
  MediaError,
  CancelledError,
  CAPTION_STYLES,
  capabilities,
  describe,
  analyze,
  render,
  poster,
  srtCues,
  subtitleText,
  normalizeCropMode,
  normalizeCaptionStyle,
  buildViralAssFromCues,
};
