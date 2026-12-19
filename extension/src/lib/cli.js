"use strict";

const { spawn } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");

const MAX_BUFFER = 16 * 1024 * 1024;

/**
 * 从 CLI 混合输出（日志 + JSON）里提取最后一个完整 JSON 对象。
 * 找不到时返回 null。
 */
function extractJson(text) {
  if (typeof text !== "string") return null;
  const trimmed = text.trim();
  if (!trimmed) return null;
  try {
    return JSON.parse(trimmed);
  } catch {
    // 继续尝试从混合输出中定位
  }
  let start = -1;
  let depth = 0;
  let inString = false;
  let escaped = false;
  let candidate = null;
  for (let i = 0; i < text.length; i += 1) {
    const ch = text[i];
    if (inString) {
      if (escaped) {
        escaped = false;
      } else if (ch === "\\") {
        escaped = true;
      } else if (ch === '"') {
        inString = false;
      }
      continue;
    }
    if (ch === '"') {
      inString = true;
      continue;
    }
    if (ch === "{") {
      if (depth === 0) start = i;
      depth += 1;
    } else if (ch === "}" && depth > 0) {
      depth -= 1;
      if (depth === 0 && start >= 0) {
        try {
          const parsed = JSON.parse(text.slice(start, i + 1));
          if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) candidate = parsed;
        } catch {
          // 忽略不完整的片段，继续找下一个
        }
        start = -1;
      }
    }
  }
  return candidate;
}

function resolvePython(configPython) {
  if (configPython && String(configPython).trim()) return String(configPython).trim();
  return process.platform === "win32" ? "python" : "python3";
}

function buildCliEnv(workspaceRoot, baseEnv = process.env) {
  const env = { ...baseEnv };
  const srcDir = workspaceRoot ? path.join(workspaceRoot, "src") : "";
  if (srcDir && fs.existsSync(path.join(srcDir, "autodemo"))) {
    env.PYTHONPATH = env.PYTHONPATH ? `${srcDir}${path.delimiter}${env.PYTHONPATH}` : srcDir;
  }
  env.PYTHONIOENCODING = "utf-8";
  return env;
}

/**
 * 运行 `python -m autodemo.cli <args> --json` 并解析 JSON 报告。
 * 不抛出异常：返回 { ok, exitCode, report, stdout, stderr, error }。
 */
function runCli(args, options = {}) {
  const { python, cwd, env, timeoutMs = 600000 } = options;
  const argv = ["-m", "autodemo.cli", ...args, "--json"];
  return new Promise((resolve) => {
    let child;
    try {
      child = spawn(python || resolvePython(""), argv, {
        cwd: cwd || process.cwd(),
        env: env || process.env,
        shell: false,
        windowsHide: true,
      });
    } catch (error) {
      resolve({ ok: false, exitCode: -1, report: null, stdout: "", stderr: "", error: String(error) });
      return;
    }
    let stdout = "";
    let stderr = "";
    let settled = false;
    const timer = setTimeout(() => {
      if (settled) return;
      try {
        child.kill();
      } catch {
        // 忽略终止失败
      }
    }, timeoutMs);

    child.stdout.on("data", (chunk) => {
      if (stdout.length < MAX_BUFFER) stdout += chunk.toString("utf8");
    });
    child.stderr.on("data", (chunk) => {
      if (stderr.length < MAX_BUFFER) stderr += chunk.toString("utf8");
    });
    child.on("error", (error) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      resolve({
        ok: false,
        exitCode: -1,
        report: null,
        stdout,
        stderr,
        error: error && error.code === "ENOENT"
          ? `找不到 Python 解释器：${python || resolvePython("")}（可通过 autodemo.pythonPath 配置）`
          : String(error),
      });
    });
    child.on("close", (code) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      const report = extractJson(stdout);
      const exitCode = typeof code === "number" ? code : 1;
      const ok = exitCode === 0 && Boolean(report) && report.status !== "failed";
      let error = null;
      if (!ok) {
        if (report && report.error && report.error.message) error = report.error.message;
        else if (stderr.trim()) error = stderr.trim().split(/\r?\n/).slice(-3).join("\n");
        else if (!report) error = "CLI 未输出可解析的 JSON 报告";
        else error = `exit code ${exitCode}`;
      }
      resolve({ ok, exitCode, report, stdout, stderr, error });
    });
  });
}

/** demo.yaml → 默认构建工作目录（相对 demo 所在目录） */
function resolveWorkDir(demoPath, workspaceRoot, configuredWorkDir) {
  const workDir = configuredWorkDir && String(configuredWorkDir).trim() ? String(configuredWorkDir).trim() : "build_demo";
  if (path.isAbsolute(workDir)) return workDir;
  const base = demoPath ? path.dirname(demoPath) : workspaceRoot || process.cwd();
  return path.resolve(base, workDir);
}

module.exports = {
  extractJson,
  resolvePython,
  buildCliEnv,
  runCli,
  resolveWorkDir,
};
