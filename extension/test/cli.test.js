"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { extractJson, resolvePython, buildCliEnv, resolveWorkDir, runCli } = require("../src/lib/cli");

const REPO_ROOT = path.resolve(__dirname, "..", "..");
const VENV_PYTHON = path.join(
  REPO_ROOT,
  ".venv",
  process.platform === "win32" ? "Scripts/python.exe" : "bin/python"
);

test("extractJson 解析纯 JSON 与混合日志", () => {
  assert.deepEqual(extractJson('{"status":"ok"}'), { status: "ok" });
  const mixed = "[录屏] 1/2 open\n[完成] out.mp4\n{\n  \"status\": \"ok\",\n  \"shots\": [{\"id\": \"open\"}]\n}\n";
  const parsed = extractJson(mixed);
  assert.equal(parsed.status, "ok");
  assert.equal(parsed.shots[0].id, "open");
  assert.equal(extractJson("no json here"), null);
  assert.equal(extractJson(""), null);
});

test("resolvePython 使用配置值或默认解释器", () => {
  assert.equal(resolvePython("/custom/python"), "/custom/python");
  assert.equal(resolvePython("  "), process.platform === "win32" ? "python" : "python3");
});

test("buildCliEnv 在存在 src/autodemo 时注入 PYTHONPATH", () => {
  const env = buildCliEnv(REPO_ROOT, { PATH: "x" });
  assert.ok(env.PYTHONPATH.split(path.delimiter).includes(path.join(REPO_ROOT, "src")));
  assert.equal(env.PYTHONIOENCODING, "utf-8");
  const other = buildCliEnv(path.join(REPO_ROOT, "docs"), { PATH: "x" });
  assert.equal(other.PYTHONPATH, undefined);
});

test("resolveWorkDir 相对 demo 所在目录解析工作目录", () => {
  const demo = path.join(REPO_ROOT, "examples", "example.yaml");
  assert.equal(resolveWorkDir(demo, REPO_ROOT, "build_demo"), path.join(REPO_ROOT, "examples", "build_demo"));
  assert.equal(resolveWorkDir(demo, REPO_ROOT, ""), path.join(REPO_ROOT, "examples", "build_demo"));
  assert.equal(resolveWorkDir(demo, REPO_ROOT, path.join(REPO_ROOT, "out")), path.join(REPO_ROOT, "out"));
});

test("runCli 调用真实 autodemo validate 返回镜头清单", { skip: !fs.existsSync(VENV_PYTHON) }, async () => {
  const demo = path.join(REPO_ROOT, "examples", "example.yaml");
  const result = await runCli(["validate", demo], {
    python: VENV_PYTHON,
    cwd: REPO_ROOT,
    env: buildCliEnv(REPO_ROOT),
  });
  assert.equal(result.ok, true, result.error || result.stderr);
  assert.equal(result.report.status, "ok");
  assert.equal(result.report.platform, "web");
  assert.deepEqual(result.report.shots.map((shot) => shot.id), ["open", "search", "detail"]);
  assert.deepEqual(result.report.shots[0].actions, ["goto", "wait"]);
  assert.ok(result.report.quality.min_text_length >= 1);
});

test("runCli 校验失败时返回结构化错误", { skip: !fs.existsSync(VENV_PYTHON) }, async () => {
  const missing = path.join(REPO_ROOT, "examples", "does-not-exist.yaml");
  const result = await runCli(["validate", missing], {
    python: VENV_PYTHON,
    cwd: REPO_ROOT,
    env: buildCliEnv(REPO_ROOT),
  });
  assert.equal(result.ok, false);
  assert.equal(result.exitCode, 2);
  assert.equal(result.report.status, "failed");
  assert.equal(result.report.error.code, "VALIDATION");
  assert.match(result.error, /不存在/);
});

test("runCli 找不到解释器时给出可读错误", async () => {
  const result = await runCli(["validate", "x.yaml"], {
    python: "definitely-not-a-python-binary-xyz",
    cwd: REPO_ROOT,
  });
  assert.equal(result.ok, false);
  assert.match(result.error, /Python 解释器/);
});
