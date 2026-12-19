"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { prepareAgentDiff } = require("../src/lib/git-diff");

function hasGit() {
  try {
    execFileSync("git", ["--version"], { stdio: "ignore" });
    return true;
  } catch {
    return false;
  }
}

test("prepareAgentDiff 生成 HEAD 版本文件并可读取", { skip: !hasGit() }, async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "autodemo-ext-"));
  const file = path.join(dir, "demo.yaml");
  execFileSync("git", ["init", "-q"], { cwd: dir });
  execFileSync("git", ["config", "user.email", "test@example.com"], { cwd: dir });
  execFileSync("git", ["config", "user.name", "test"], { cwd: dir });
  fs.writeFileSync(file, "demo:\n  name: before\n", "utf8");
  execFileSync("git", ["add", "demo.yaml"], { cwd: dir });
  execFileSync("git", ["commit", "-q", "-m", "init"], { cwd: dir });

  // 无改动时提示 identical
  const unchanged = await prepareAgentDiff(dir, file);
  assert.equal(unchanged.ok, false);
  assert.equal(unchanged.identical, true);

  // Agent 修改 YAML 后应能拿到 HEAD 旧版本
  fs.writeFileSync(file, "demo:\n  name: after\n", "utf8");
  const result = await prepareAgentDiff(dir, file);
  assert.equal(result.ok, true, result.error || "");
  assert.equal(result.currentFile, file);
  assert.match(fs.readFileSync(result.headFile, "utf8"), /name: before/);
  fs.rmSync(result.headFile, { force: true });
  fs.rmSync(dir, { recursive: true, force: true });
});

test("prepareAgentDiff 非 git 仓库返回错误", { skip: !hasGit() }, async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "autodemo-nogit-"));
  const file = path.join(dir, "demo.yaml");
  fs.writeFileSync(file, "demo:\n  name: x\n", "utf8");
  const result = await prepareAgentDiff(dir, file);
  assert.equal(result.ok, false);
  assert.equal(result.identical, false);
  assert.ok(result.error);
  fs.rmSync(dir, { recursive: true, force: true });
});
