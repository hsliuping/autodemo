"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const {
  normalizeSeverity,
  diagnosticSeverityName,
  classifyEvidencePath,
  collectEvidence,
  buildFindings,
  collectShotStatuses,
} = require("../src/lib/report");

test("severity 归一化与诊断级别映射", () => {
  assert.equal(normalizeSeverity("ERROR"), "error");
  assert.equal(normalizeSeverity("fatal"), "error");
  assert.equal(normalizeSeverity("WARN"), "warning");
  assert.equal(normalizeSeverity("info"), "info");
  assert.equal(normalizeSeverity(undefined), "info");
  assert.equal(diagnosticSeverityName("fatal"), "Error");
  assert.equal(diagnosticSeverityName("warning"), "Warning");
  assert.equal(diagnosticSeverityName("notice"), "Information");
});

test("classifyEvidencePath 按扩展名分类", () => {
  assert.equal(classifyEvidencePath("a/b/shot.blank.PNG"), "screenshot");
  assert.equal(classifyEvidencePath("clip.webm"), "video");
  assert.equal(classifyEvidencePath("run.log"), "log");
  assert.equal(classifyEvidencePath("data.bin"), "file");
});

test("collectEvidence 汇总顶层证据与 finding 证据并去重", () => {
  const report = {
    evidence: {
      screenshot: "work/e2e/01-open.png",
      log: "C:/tmp/run.log",
      console: { errors: "work/e2e/console.txt" },
      empty: "",
    },
    findings: [
      { code: "BLANK_PAGE", evidence: ["work/e2e/01-open.png", "work/e2e/01-open.blank.png"] },
    ],
  };
  const items = collectEvidence(report, "C:/proj");
  const paths = items.map((item) => item.path);
  assert.ok(paths.includes(path.resolve("C:/proj", "work/e2e/01-open.png")));
  assert.ok(paths.includes(path.resolve("C:/proj", "work/e2e/01-open.blank.png")));
  assert.ok(paths.includes("C:/tmp/run.log"));
  assert.ok(paths.includes(path.resolve("C:/proj", "work/e2e/console.txt")));
  const duplicates = paths.filter((p) => p.endsWith("01-open.png"));
  assert.equal(duplicates.length, 1);
  const kinds = Object.fromEntries(items.map((item) => [path.basename(item.path), item.kind]));
  assert.equal(kinds["01-open.blank.png"], "screenshot");
  assert.equal(kinds["run.log"], "log");
});

test("buildFindings 生成带镜头行范围的诊断消息", () => {
  const yaml = `shots:\n  - id: open\n    narration: a\n  - id: search\n    narration: b\n`;
  const report = {
    findings: [
      {
        severity: "warning",
        code: "BLACK_FRAME",
        shot_id: "search",
        message: "检测到黑帧",
        evidence: ["clip.mp4"],
        retryable: true,
        suggested_action: "检查该镜头是否黑屏",
      },
      { severity: "error", code: "SILENCE", shot_id: "open", message: "静音", evidence: [] },
    ],
  };
  const lines = { open: { start: 1, end: 2 }, search: { start: 3, end: 4 } };
  const items = buildFindings(report, yaml, lines);
  assert.equal(items.length, 2);
  assert.equal(items[0].severity, "warning");
  assert.equal(items[0].startLine, 3);
  assert.equal(items[0].endLine, 4);
  assert.match(items[0].message, /\[BLACK_FRAME\] 检测到黑帧/);
  assert.match(items[0].message, /建议：检查该镜头是否黑屏/);
  assert.equal(items[0].retryable, true);
  assert.equal(items[1].severity, "error");
  assert.equal(items[1].startLine, 1);
});

test("collectShotStatuses 合并 shots 与顶层 findings", () => {
  const report = {
    shots: [
      { index: 1, id: "open", video: "v1.webm", status: "ok" },
      { index: 2, id: "search", status: "failed", error: "点击超时" },
    ],
    findings: [
      { severity: "warning", code: "SILENCE", shot_id: "open", message: "静音" },
      { severity: "error", code: "BLANK_PAGE", shot_id: "detail", message: "空白页" },
    ],
  };
  const statuses = collectShotStatuses(report);
  assert.equal(statuses.open.status, "warning");
  assert.equal(statuses.open.findings.length, 1);
  assert.equal(statuses.search.status, "failed");
  assert.equal(statuses.search.error, "点击超时");
  assert.equal(statuses.detail.status, "failed");
  assert.equal(statuses.detail.findings.length, 1);
});
