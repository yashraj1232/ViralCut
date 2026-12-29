(function (global) {
  "use strict";

  const LOCAL_HEALTH_URL = "http://127.0.0.1:8766/api/health";
  const DEFAULT_COBALT_KEY = "aftercut_cobalt_endpoint";

  /**
   * Extract an 11-character YouTube video ID from standard watch, youtu.be, shorts, embed, or live URLs.
   */
  function extractYoutubeVideoId(input) {
    const raw = String(input || "").trim();
    if (!raw) return null;
    if (/^[A-Za-z0-9_-]{11}$/.test(raw)) return raw;
    try {
      const url = new URL(/^https?:\/\//i.test(raw) ? raw : `https://${raw}`);
      const host = url.hostname.replace(/^www\./i, "").replace(/^m\./i, "").toLowerCase();
      if (host === "youtu.be") {
        const id = url.pathname.split("/").filter(Boolean)[0] || "";
        return /^[A-Za-z0-9_-]{11}$/.test(id) ? id : null;
      }
      if (host === "youtube.com" || host === "music.youtube.com" || host === "youtube-nocookie.com") {
        const vParam = url.searchParams.get("v") || "";
        if (/^[A-Za-z0-9_-]{11}$/.test(vParam)) return vParam;
        const parts = url.pathname.split("/").filter(Boolean);
        const markerIdx = parts.findIndex((p) => ["shorts", "embed", "live", "v"].includes(p.toLowerCase()));
        if (markerIdx >= 0 && /^[A-Za-z0-9_-]{11}$/.test(parts[markerIdx + 1] || "")) {
          return parts[markerIdx + 1];
        }
      }
    } catch {
      // Fall through to regex fallback
    }
    const match = raw.match(/(?:v=|youtu\.be\/|shorts\/|embed\/|live\/)([A-Za-z0-9_-]{11})/);
    return match ? match[1] : null;
  }

  /**
   * Check whether the local Windows/Python Aftercut Pro backend (127.0.0.1:8766) is running.
   */
  async function probeLocalDesktopBackend(timeoutMs = 1200) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    try {
      const res = await fetch(LOCAL_HEALTH_URL, {
        method: "GET",
        mode: "cors",
        signal: controller.signal,
      });
      if (!res.ok) return false;
      const data = await res.json().catch(() => null);
      return Boolean(data && data.ffmpeg !== false && String(data.app || "").includes("Aftercut"));
    } catch {
      return false;
    } finally {
      clearTimeout(timer);
    }
  }

  /**
   * Fetch real video metadata (title, author, thumbnail) via CORS-friendly noembed.com.
   */
  async function fetchYoutubeMetadata(videoId) {
    const watchUrl = `https://www.youtube.com/watch?v=${encodeURIComponent(videoId)}`;
    const fallbackThumb = `https://i.ytimg.com/vi/${videoId}/hqdefault.jpg`;
    try {
      const resp = await fetch(`https://noembed.com/embed?url=${encodeURIComponent(watchUrl)}`, {
        signal: AbortSignal.timeout(7000),
      });
      if (!resp.ok) throw new Error(`noembed HTTP ${resp.status}`);
      const data = await resp.json();
      if (data && !data.error) {
        return {
          videoId,
          watchUrl,
          title: String(data.title || "YouTube Gaming Highlight").trim(),
          author: String(data.author_name || "Creator").trim(),
          thumbnail: String(data.thumbnail_url || fallbackThumb).trim(),
        };
      }
    } catch {
      // Graceful fallback when metadata service is blocked
    }
    return {
      videoId,
      watchUrl,
      title: `YouTube Video (${videoId})`,
      author: "YouTube Creator",
      thumbnail: fallbackThumb,
    };
  }

  /**
   * Format seconds to SRT timestamp HH:MM:SS,mmm
   */
  function fmtSrtTime(sec) {
    const ms = Math.max(0, Math.round(sec * 1000));
    const h = Math.floor(ms / 3600000);
    const m = Math.floor((ms % 3600000) / 60000);
    const s = Math.floor((ms % 60000) / 1000);
    const r = ms % 1000;
    return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")},${String(r).padStart(3, "0")}`;
  }

  /**
   * Deterministic topic-aware sample highlights used if the server AI endpoint is unavailable (e.g. pure static hosting).
   */
  function buildTopicFallbackHighlights(meta, clipLength) {
    const len = Math.max(10, Math.min(300, Number(clipLength) || 20));
    const cleanTitle = String(meta.title || "Gameplay").replace(/[^\w\s-]/g, "").trim().slice(0, 42) || "Gameplay";
    const segments = [
      {
        id: 1,
        startTime: 12,
        endTime: 12 + len,
        viralTitle: `${cleanTitle} — INSANE Opening Moment!`,
        signalScore: 96,
        hookText: "WAIT FOR THIS SHOT",
        englishSrt:
          `1\n00:00:00,000 --> 00:00:02,600\nNo way this actually starts like that\n\n` +
          `2\n00:00:02,600 --> 00:00:05,800\nWatch the crosshair lock on right here\n\n` +
          `3\n00:00:05,800 --> 00:00:09,500\nThat timing was completely unreal bro\n`,
        hinglishSrt:
          `1\n00:00:00,000 --> 00:00:02,600\nBhai ye shuru hote hi kya hogaya\n\n` +
          `2\n00:00:02,600 --> 00:00:05,800\nDekho yahan aim kitna insane lock hua\n\n` +
          `3\n00:00:05,800 --> 00:00:09,500\nYe timing literally next level thi yaar\n`,
      },
      {
        id: 2,
        startTime: 48,
        endTime: 48 + len,
        viralTitle: `Nobody Expected This In ${cleanTitle} 😱`,
        signalScore: 92,
        hookText: "OH NO HE PUSHED",
        englishSrt:
          `1\n00:00:00,000 --> 00:00:02,800\nHold on someone just rushed the corner\n\n` +
          `2\n00:00:02,800 --> 00:00:06,200\nOne HP left and he still hits it\n\n` +
          `3\n00:00:06,200 --> 00:00:09,800\nChat is going absolutely crazy now\n`,
        hinglishSrt:
          `1\n00:00:00,000 --> 00:00:02,800\nRuko bhai side se koi rush kar gaya\n\n` +
          `2\n00:00:02,800 --> 00:00:06,200\nBas ek HP bacha tha aur phir bhi maar diya\n\n` +
          `3\n00:00:06,200 --> 00:00:09,800\nPoori chat ab pagal ho rahi hai bro\n`,
      },
      {
        id: 3,
        startTime: 95,
        endTime: 95 + len,
        viralTitle: `Final Clutch Breakdown | ${cleanTitle}`,
        signalScore: 89,
        hookText: "CLUTCH OR KICK TIME",
        englishSrt:
          `1\n00:00:00,000 --> 00:00:02,700\nLast round everything is on the line\n\n` +
          `2\n00:00:02,700 --> 00:00:06,000\nSlow motion edit hits so hard here\n\n` +
          `3\n00:00:06,000 --> 00:00:09,600\nDrop a like if you saw that coming\n`,
        hinglishSrt:
          `1\n00:00:00,000 --> 00:00:02,700\nLast round hai bhai sab kuch daav pe hai\n\n` +
          `2\n00:00:02,700 --> 00:00:06,000\nYahan slow motion edit kya khatarnaak lagta hai\n\n` +
          `3\n00:00:06,000 --> 00:00:09,600\nLike thok do agar ye clutch pasand aaya\n`,
      },
    ];
    return { clips: segments, provider: "web-fallback", model: "topic-template" };
  }

  /**
   * Generate 3 realistic highlight segments + Hinglish SRT via server-side Gemini proxy (/api/youtube-fallback-ai).
   * Falls back gracefully on pure static deployments with no backend.
   */
  async function generateYoutubeHighlights(meta, opts) {
    const clipLength = Number((opts && opts.length) || 20);
    try {
      const resp = await fetch("/api/youtube-fallback-ai", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          videoId: meta.videoId,
          title: meta.title,
          author: meta.author,
          clipLength,
          aspectRatio: (opts && opts.aspect_ratio) || "9:16",
        }),
        signal: AbortSignal.timeout(25000),
      });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const data = await resp.json();
      if (Array.isArray(data.clips) && data.clips.length) {
        return {
          clips: data.clips,
          provider: data.provider || "gemini",
          model: data.model || "gemini-helium",
        };
      }
    } catch {
      // Fall back to deterministic topic-aware sample highlights
    }
    return buildTopicFallbackHighlights(meta, clipLength);
  }

  /**
   * Optional Cobalt API stream resolver with configurable endpoint.
   * Gracefully returns null if blocked, CORS-limited, or rate-limited.
   */
  async function tryCobaltStream(youtubeUrl, cobaltEndpoint) {
    const endpoint = String(cobaltEndpoint || getSavedCobaltEndpoint() || "").trim().replace(/\/+$/, "");
    if (!endpoint) return null;
    try {
      const targetUrl = endpoint.endsWith("/api/json") ? endpoint : `${endpoint}/`;
      const resp = await fetch(targetUrl, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json",
        },
        body: JSON.stringify({
          url: youtubeUrl,
          videoQuality: "720",
        }),
        signal: AbortSignal.timeout(9000),
      });
      if (!resp.ok) return null;
      const data = await resp.json().catch(() => null);
      if (data && typeof data.url === "string" && /^https?:\/\//i.test(data.url)) {
        return { streamUrl: data.url, status: data.status || "stream" };
      }
    } catch {
      // Rate-limited, CORS-blocked, or endpoint unreachable
    }
    return null;
  }

  function getSavedCobaltEndpoint() {
    try {
      return localStorage.getItem(DEFAULT_COBALT_KEY) || "";
    } catch {
      return "";
    }
  }

  function saveCobaltEndpoint(val) {
    try {
      const clean = String(val || "").trim();
      if (clean) localStorage.setItem(DEFAULT_COBALT_KEY, clean);
      else localStorage.removeItem(DEFAULT_COBALT_KEY);
    } catch {
      // Ignore storage quota errors
    }
  }

  function downloadBlob(filename, content, mimeType) {
    const blob = new Blob([content], { type: mimeType || "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1200);
  }

  function downloadTitlesPack(project, clip, format) {
    const safeStem = String(project?.name || "youtube-clip")
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-+|-+$/g, "")
      .slice(0, 48) || "youtube-clip";
    const titles = Array.isArray(clip?.viral_titles) && clip.viral_titles.length
      ? clip.viral_titles
      : [clip?.title || project?.name || "Viral Short"];
    const payload = {
      sourceUrl: project?.youtubeUrl || "",
      videoTitle: project?.name || "",
      selectedClip: {
        id: clip?.id || 1,
        startSec: clip?.start || 0,
        endSec: clip?.end || 0,
        signalScore: clip?.score || 0,
        openingHook: clip?.opening_hook || "",
        captionStyle: clip?.caption_style || "hormozi_bounce",
      },
      viralTitles: titles,
      hinglishSrt: clip?.hinglish_srt || "",
      englishSrt: clip?.srt || "",
    };
    if (format === "json") {
      downloadBlob(`aftercut-${safeStem}-titles.json`, JSON.stringify(payload, null, 2), "application/json;charset=utf-8");
      return;
    }
    const txt = [
      `AFTERCUT PRO - VIRAL SHORTS PACKAGE`,
      `Video: ${payload.videoTitle}`,
      `URL: ${payload.sourceUrl}`,
      `Segment: ${fmtSrtTime(payload.selectedClip.startSec)} --> ${fmtSrtTime(payload.selectedClip.endSec)}`,
      `Opening Hook (3s): ${payload.selectedClip.openingHook}`,
      `Caption Style: ${payload.selectedClip.captionStyle}`,
      ``,
      `VIRAL TITLES:`,
      ...titles.map((t, i) => `${i + 1}. ${t}`),
      ``,
      `HINGLISH SRT:`,
      payload.hinglishSrt || "(not generated)",
    ].join("\n");
    downloadBlob(`aftercut-${safeStem}-titles.txt`, txt, "text/plain;charset=utf-8");
  }

  function launchDesktopDeepLink(youtubeUrl, onFallback) {
    const deepLink = `aftercut://import?url=${encodeURIComponent(String(youtubeUrl || ""))}`;
    const a = document.createElement("a");
    a.href = deepLink;
    a.style.display = "none";
    document.body.appendChild(a);
    a.click();
    a.remove();
    if (typeof onFallback === "function") {
      setTimeout(onFallback, 900);
    }
  }

  global.AftercutWebFallback = {
    extractYoutubeVideoId,
    probeLocalDesktopBackend,
    fetchYoutubeMetadata,
    generateYoutubeHighlights,
    tryCobaltStream,
    getSavedCobaltEndpoint,
    saveCobaltEndpoint,
    downloadBlob,
    downloadTitlesPack,
    launchDesktopDeepLink,
  };
})(typeof window !== "undefined" ? window : globalThis);
