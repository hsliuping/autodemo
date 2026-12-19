"use strict";

const path = require("node:path");

function normalizeSeverity(severity) {
  const value = String(severity || "").toLowerCase();
  if (value === "error" || value === "fatal") return "error";
  if (value === "warning" || value === "warn") return "warning";
  return "info";
}

function diagnosticSeverityName(severity) {
  const normalized = normalizeSeverity(severity);
  if (normalized === "error") return "Error";
  if (normalized === "warning") return "Warning";
  return "Information";
}

const IMAGE_EXTS = new Set([".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"]);
const VIDEO_EXTS = new Set([".webm", ".mp4", ".mov", ".mkv"]);
const LOG_EXTS = new Set([".log", ".txt", ".json", ".md", ".html", ".htm"]);

function classifyEvidencePath(filePath) {
  const ext = path.extname(String(filePath || "")).toLowerCase();
  if (IMAGE_EXTS.has(ext)) return "screenshot";
  if (VIDEO_EXTS.has(ext)) return "video";
  if (LOG_EXTS.has(ext)) return "log";
  return "file";
}

function resolveMaybeRelative(filePath, baseDir) {
  if (!filePath) return "";
  const isWindowsAbsolute = /^[A-Za-z]:[\\/]/.test(filePath);
  if (path.isAbsolute(filePath) || isWindowsAbsolute || !baseDir) return filePath;
  return path.resolve(baseDir, filePath);
}

/** report → 展示用证据清单（去重）。 */
function collectEvidence(report, baseDir = "") {
  const items = [];
  const seen = new Set();
  const push = (label, rawPath) => {
    if (typeof rawPath !== "string" || !rawPath.trim()) return;
    const resolved = resolveMaybeRelative(rawPath.trim(), baseDir);
    if (seen.has(resolved)) return;
    seen.add(resolved);
    items.push({ label, path: resolved, kind: classifyEvidencePath(resolved) });
  };

  const evidence = report && report.evidence;
  if (typeof evidence === "string") {
    push("证据目录", evidence);
  } else if (evidence && typeof evidence === "object") {
    for (const [name, value] of Object.entries(evidence)) {
      if (typeof value === "string") push(name, value);
      else if (Array.isArray(value)) value.forEach((item, idx) => push(`${name}[${idx}]`, item));
      else if (value && typeof value === "object") {
        for (const [sub, subValue] of Object.entries(value)) {
          if (typeof subValue === "string") push(`${name}.${sub}`, subValue);
        }
      }
    }
  }
  for (const finding of (report && report.findings) || []) {
    for (const item of (finding && finding.evidence) || []) {
      if (typeof item === "string") push(finding.code || "evidence", item);
    }
  }
  return items;
}

/**
 * findings → 编辑器诊断数据（不依赖 vscode，便于单测）。
 * 返回 { shotId, severity, code, message, suggestedAction, evidence, startLine, endLine, retryable }。
 */
function buildFindings(report, yamlText = "", shotLines = {}) {
  const findings = Array.isArray(report && report.findings) ? report.findings : [];
  const lines = String(yamlText || "").split(/\r?\n/);
  const items = [];
  for (const finding of findings) {
    if (!finding || typeof finding !== "object") continue;
    const shotId = finding.shot_id || null;
    const range = shotId && shotLines[shotId] ? shotLines[shotId] : null;
    const startLine = range ? Math.max(0, Math.min(range.start, lines.length - 1)) : 0;
    const endLine = range ? Math.max(startLine, Math.min(range.end, lines.length - 1)) : 0;
    const messageParts = [`[${finding.code || "FINDING"}]`, finding.message || ""];
    if (finding.suggested_action) messageParts.push(`建议：${finding.suggested_action}`);
    items.push({
      shotId,
      severity: normalizeSeverity(finding.severity),
      code: finding.code || "FINDING",
      message: messageParts.filter(Boolean).join(" "),
      suggestedAction: finding.suggested_action || "",
      evidence: Array.isArray(finding.evidence) ? finding.evidence : [],
      retryable: Boolean(finding.retryable),
      startLine,
      endLine,
    });
  }
  return items;
}

/** report.shots 与顶层 findings 汇总成每个镜头的构建状态。 */
function collectShotStatuses(report) {
  const statuses = {};
  const shots = Array.isArray(report && report.shots) ? report.shots : [];
  for (const shot of shots) {
    if (!shot || !shot.id) continue;
    let status = shot.status || "ok";
    if (shot.error) status = shot.status === "failed" || shot.status === "error" ? status : "failed";
    statuses[shot.id] = {
      status: status === "failed" || status === "error" ? "failed" : "ok",
      error: shot.error || null,
      findings: Array.isArray(shot.findings) ? shot.findings : [],
      index: shot.index,
      video: shot.video || null,
      audio: shot.audio || null,
      audioDuration: typeof shot.audio_duration === "number" ? shot.audio_duration : null,
    };
  }
  for (const finding of (report && report.findings) || []) {
    if (!finding || !finding.shot_id) continue;
    const entry = statuses[finding.shot_id] || { status: "ok", error: null, findings: [], index: null };
    if (!entry.findings.includes(finding)) entry.findings.push(finding);
    if (normalizeSeverity(finding.severity) === "error") entry.status = "failed";
    else if (entry.status === "ok" && entry.findings.length > 0) entry.status = "warning";
    statuses[finding.shot_id] = entry;
  }
  return statuses;
}

function loadReportFromPath(reportPath) {
  const fs = require("node:fs");
  try {
    return JSON.parse(fs.readFileSync(reportPath, "utf8"));
  } catch {
    return null;
  }
}

module.exports = {
  normalizeSeverity,
  diagnosticSeverityName,
  classifyEvidencePath,
  collectEvidence,
  buildFindings,
  collectShotStatuses,
  loadReportFromPath,
};
