"use strict";

const { execFile } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

function gitShowHead(workspaceRoot, filePath, gitBin = "git") {
  return new Promise((resolve) => {
    const rel = path.relative(workspaceRoot, filePath).split(path.sep).join("/");
    execFile(
      gitBin,
      ["show", `HEAD:${rel}`],
      { cwd: workspaceRoot, maxBuffer: 16 * 1024 * 1024, windowsHide: true },
      (error, stdout, stderr) => {
        if (error) {
          resolve({ ok: false, content: "", error: String(stderr || error.message || error).trim() });
          return;
        }
        resolve({ ok: true, content: stdout, error: null });
      }
    );
  });
}

/**
 * 生成“Agent 修改前(HEAD) vs 当前工作区”的 diff 对应文件，返回 {ok, headFile, currentFile, error}。
 * 不直接依赖 vscode，便于单测；extension.js 再把两个 URI 交给 vscode.diff。
 */
async function prepareAgentDiff(workspaceRoot, filePath, options = {}) {
  const { gitBin = "git", tempDir = os.tmpdir(), readFile = (p) => fs.readFileSync(p, "utf8") } = options;
  let current;
  try {
    current = readFile(filePath);
  } catch (error) {
    return { ok: false, identical: false, headFile: null, currentFile: filePath, error: `无法读取当前文件：${error}` };
  }
  const shown = await gitShowHead(workspaceRoot, filePath, gitBin);
  if (!shown.ok) {
    return { ok: false, identical: false, headFile: null, currentFile: filePath, error: shown.error || "git show HEAD 失败" };
  }
  if (shown.content === current) {
    return { ok: false, identical: true, headFile: null, currentFile: filePath, error: "当前 YAML 与 HEAD 没有差异" };
  }
  const safeName = path.basename(filePath).replace(/[^A-Za-z0-9._-]/g, "_");
  const headFile = path.join(tempDir, `autodemo-head-${process.pid}-${Date.now()}-${safeName}`);
  fs.writeFileSync(headFile, shown.content, "utf8");
  return { ok: true, identical: false, headFile, currentFile: filePath, error: null };
}

module.exports = { gitShowHead, prepareAgentDiff };
