"use strict";

const vscode = require("vscode");
const path = require("node:path");
const fs = require("node:fs");
const http = require("node:http");
const childProcess = require("node:child_process");
const { runCli, resolvePython, buildCliEnv, resolveWorkDir } = require("./lib/cli");
const { findShotLines } = require("./lib/yaml-lines");
const {
  buildFindings,
  collectEvidence,
  collectShotStatuses,
  loadReportFromPath,
  normalizeSeverity,
} = require("./lib/report");
const { prepareAgentDiff } = require("./lib/git-diff");

// 审片台服务子进程：扩展激活期间常驻，窗口关闭时结束
let studioProcess = null;

/** 探测审片台是否已就绪（GET /api/catalog 返回 200 即视为可用）。 */
function probeStudio(url, timeoutMs = 800) {
  return new Promise((resolve) => {
    const req = http.get(`${url}/api/catalog`, { timeout: timeoutMs }, (res) => {
      res.resume();
      resolve(res.statusCode === 200);
    });
    req.on("error", () => resolve(false));
    req.on("timeout", () => {
      req.destroy();
      resolve(false);
    });
  });
}

function activate(context, api) {
  const vscodeApi = api || vscode;
  const diagnostics = vscodeApi.languages.createDiagnosticCollection("autodemo");
  const output = vscodeApi.window.createOutputChannel("autodemo");
  const statusBar = vscodeApi.window.createStatusBarItem(vscodeApi.StatusBarAlignment.Left, 100);

  let lastReport = null;
  let lastDemoPath = null;
  let treeData = { demoPath: null, shots: [], statuses: {}, reportPath: null };
  const changeEmitter = new vscodeApi.EventEmitter();
  statusBar.command = "autodemo.openReport";

  const getConfig = () => vscodeApi.workspace.getConfiguration("autodemo");
  const getPython = () => getConfig().get("pythonPath", "");
  const getWorkspaceRoot = () => vscodeApi.workspace.workspaceFolders?.[0]?.uri?.fsPath || process.cwd();

  function safeResolveDemo() {
    try {
      return resolveDemoFile();
    } catch {
      return null;
    }
  }

  function resolveDemoFile() {
    const editor = vscodeApi.window.activeTextEditor;
    const activePath = editor?.document?.uri?.fsPath;
    if (activePath && /demo\.ya?ml$/i.test(activePath)) return activePath;
    const root = getWorkspaceRoot();
    for (const candidate of [path.join(root, "demo.yaml"), path.join(root, "demo.yml")]) {
      if (fs.existsSync(candidate)) return candidate;
    }
    if (activePath && /\.ya?ml$/i.test(activePath)) return activePath;
    throw new Error("请先在编辑器中打开 demo.yaml，再执行该命令");
  }

  function reportPathFor(demoPath) {
    const workDir = resolveWorkDir(demoPath, getWorkspaceRoot(), getConfig().get("workDir", "build_demo"));
    return path.join(workDir, "report.json");
  }

  function setStatus(report, demoPath) {
    const ok = report?.status === "ok";
    statusBar.text = `$(video) autodemo: ${ok ? "构建通过" : "存在失败"}${report?.demo ? ` · ${report.demo}` : ""}`;
    statusBar.tooltip = report?.error?.message || `报告：${reportPathFor(demoPath)}`;
    statusBar.backgroundColor = ok
      ? undefined
      : new vscodeApi.ThemeColor("statusBarItem.errorBackground");
    statusBar.show();
  }

  function applyFindingsToEditor(demoPath, report) {
    let yamlText = "";
    try {
      yamlText = fs.readFileSync(demoPath, "utf8");
    } catch {
      return;
    }
    const shotIds = Array.isArray(report?.shots) ? report.shots.map((shot) => shot.id) : [];
    const shotLines = findShotLines(yamlText, shotIds);
    const findings = buildFindings(report, yamlText, shotLines);
    if (report?.error && report.error.message) {
      findings.unshift({
        shotId: null,
        severity: "error",
        code: report.error.code || "ERROR",
        message: `[顶层错误] ${report.error.message}`,
        suggestedAction: "",
        evidence: [],
        startLine: 0,
        endLine: 0,
      });
    }
    const items = findings.map((finding) => {
      const start = Math.max(0, finding.startLine);
      const end = Math.max(start, finding.endLine);
      const range = new vscodeApi.Range(start, 0, end, Number.MAX_SAFE_INTEGER);
      const severity = normalizeSeverity(finding.severity);
      const diag = new vscodeApi.Diagnostic(
        range,
        finding.message,
        severity === "error"
          ? vscodeApi.DiagnosticSeverity.Error
          : severity === "warning"
            ? vscodeApi.DiagnosticSeverity.Warning
            : vscodeApi.DiagnosticSeverity.Information
      );
      diag.source = "autodemo";
      diag.code = finding.code;
      return diag;
    });
    diagnostics.clear();
    diagnostics.set(vscodeApi.Uri.file(demoPath), items);
  }

  async function runCliCommand(args, { title, demoPath }) {
    const python = resolvePython(getPython());
    const env = buildCliEnv(getWorkspaceRoot());
    const context = getConfig().get("contextFile", "");
    const fullArgs = context ? [...args, "--context", context] : args;
    output.appendLine(`$ ${python} -m autodemo.cli ${fullArgs.join(" ")} --json`);
    const result = await runCli(fullArgs, { python, cwd: getWorkspaceRoot(), env });
    if (result.stderr) output.appendLine(result.stderr.trim());
    if (!result.ok) {
      const message = `${title} 失败：${result.error || "未知错误"}`;
      output.appendLine(message);
      vscodeApi.window.showErrorMessage(message, "打开报告").then((choice) => {
        if (choice === "打开报告") openReport();
      });
      return result;
    }
    lastReport = result.report;
    lastDemoPath = demoPath;
    setStatus(result.report, demoPath);
    applyFindingsToEditor(demoPath, result.report);
    refreshTree();
    const errors = (result.report?.findings || []).filter(
      (finding) => normalizeSeverity(finding.severity) === "error"
    ).length;
    if (errors > 0) {
      vscodeApi.window.showWarningMessage(
        `${title} 完成，但存在 ${errors} 条 error 级 findings（见 Problems 面板与报告）`,
        "打开报告"
      ).then((choice) => {
        if (choice === "打开报告") openReport();
      });
    } else {
      vscodeApi.window.showInformationMessage(`${title} 完成：${result.report?.demo || demoPath}`);
    }
    return result;
  }

  function runBuild(args, title, demoPath) {
    return runCliCommand([...args, "--report", reportPathFor(demoPath)], { title, demoPath });
  }

  function openReport() {
    const demoPath = lastDemoPath || safeResolveDemo();
    if (!demoPath) {
      vscodeApi.window.showWarningMessage("尚未打开 demo.yaml");
      return;
    }
    const reportPath = reportPathFor(demoPath);
    if (!fs.existsSync(reportPath)) {
      vscodeApi.window.showWarningMessage(`报告不存在：${reportPath}`);
      return;
    }
    vscodeApi.workspace.openTextDocument(vscodeApi.Uri.file(reportPath)).then((doc) => {
      vscodeApi.window.showTextDocument(doc);
    });
  }

  async function previewEvidence() {
    const demoPath = safeResolveDemo();
    if (!demoPath) return;
    const reportPath = reportPathFor(demoPath);
    const report = loadReportFromPath(reportPath);
    const evidence = collectEvidence(report, path.dirname(reportPath));
    if (!evidence.length) {
      vscodeApi.window.showInformationMessage("当前报告没有证据条目");
      return;
    }
    const picked = await vscodeApi.window.showQuickPick(
      evidence.map((item) => ({
        label: `${item.kind === "screenshot" ? "$(file-media)" : item.kind === "video" ? "$(play-circle)" : "$(file-text)"} ${item.label}`,
        description: item.path,
        evidence: item,
      })),
      { placeHolder: "选择要预览的证据（截图 / 日志 / 视频）" }
    );
    if (!picked) return;
    const target = picked.evidence.path;
    if (!fs.existsSync(target)) {
      vscodeApi.window.showWarningMessage(`证据文件不存在：${target}`);
      return;
    }
    if (fs.statSync(target).isDirectory()) {
      vscodeApi.commands.executeCommand("revealFileInOS", vscodeApi.Uri.file(target));
    } else if (picked.evidence.kind === "screenshot" || picked.evidence.kind === "video") {
      vscodeApi.commands.executeCommand("vscode.open", vscodeApi.Uri.file(target));
    } else {
      vscodeApi.workspace.openTextDocument(vscodeApi.Uri.file(target)).then((doc) => {
        vscodeApi.window.showTextDocument(doc);
      });
    }
  }

  async function showAgentDiff() {
    const demoPath = safeResolveDemo();
    if (!demoPath) return;
    const prepared = await prepareAgentDiff(getWorkspaceRoot(), demoPath);
    if (!prepared.ok) {
      vscodeApi.window.showWarningMessage(
        prepared.identical ? "当前 YAML 与 HEAD 没有差异" : prepared.error || "无法生成 Agent diff"
      );
      return;
    }
    vscodeApi.commands.executeCommand(
      "vscode.diff",
      vscodeApi.Uri.file(prepared.headFile),
      vscodeApi.Uri.file(prepared.currentFile),
      `Agent diff：${path.basename(demoPath)}（HEAD → 工作区）`,
      { preview: true }
    );
  }

  async function refreshTree() {
    const demoPath = safeResolveDemo();
    treeData = { demoPath, shots: [], statuses: {}, reportPath: demoPath ? reportPathFor(demoPath) : null };
    if (demoPath) {
      const report = lastReport && lastDemoPath === demoPath
        ? lastReport
        : loadReportFromPath(treeData.reportPath);
      if (report) {
        treeData.shots = (report.shots || []).map((shot) => ({ ...shot }));
        treeData.statuses = collectShotStatuses(report);
      } else {
        try {
          const result = await runCli(["validate", demoPath], {
            python: resolvePython(getPython()),
            cwd: getWorkspaceRoot(),
            env: buildCliEnv(getWorkspaceRoot()),
          });
          if (result.ok && result.report) {
            treeData.shots = result.report.shots || [];
          }
        } catch {
          // 校验失败时镜头树留空，错误由校验命令呈现
        }
      }
    }
    changeEmitter.fire();
  }

  const treeProvider = {
    onDidChangeTreeData: changeEmitter.event,
    getTreeItem(element) {
      if (element.kind === "root") {
        const item = new vscodeApi.TreeItem(
          treeData.demoPath ? path.basename(treeData.demoPath) : "未打开 demo.yaml",
          vscodeApi.TreeItemCollapsibleState.Expanded
        );
        item.description = treeData.shots.length ? `${treeData.shots.length} 个镜头` : "";
        return item;
      }
      if (element.kind === "empty") {
        const item = new vscodeApi.TreeItem(element.label, vscodeApi.TreeItemCollapsibleState.None);
        item.iconPath = new vscodeApi.ThemeIcon("info");
        return item;
      }
      const shot = element.shot;
      const status = treeData.statuses[shot.id];
      const statusText = status
        ? status.status === "failed"
          ? "失败"
          : status.status === "warning"
            ? "有告警"
            : "通过"
        : "未构建";
      const item = new vscodeApi.TreeItem(
        `${shot.index ?? "?"}. ${shot.id}`,
        vscodeApi.TreeItemCollapsibleState.None
      );
      item.description = `${statusText} · ${shot.step_count ?? shot.actions?.length ?? 0} 步`;
      item.contextValue = "autodemoShot";
      item.iconPath = new vscodeApi.ThemeIcon(
        status?.status === "failed" ? "error" : status?.status === "warning" ? "warning" : "play"
      );
      item.tooltip = [
        shot.id,
        `旁白：${shot.narration || ""}`,
        `动作：${(shot.actions || []).join(" → ") || "（无）"}`,
        status?.error ? `错误：${status.error}` : "",
      ].filter(Boolean).join("\n");
      return item;
    },
    getChildren(element) {
      if (!element) return [{ kind: "root" }];
      if (element.kind === "root") {
        if (!treeData.demoPath) {
          return [{ kind: "empty", label: "请打开 demo.yaml" }];
        }
        if (!treeData.shots.length) {
          return [{ kind: "empty", label: "暂无镜头（点击刷新执行校验）" }];
        }
        return treeData.shots.map((shot) => ({ kind: "shot", shot }));
      }
      return [];
    },
  };

  const runShotCommand = async (arg) => {
    const demoPath = resolveDemoFile();
    let shotId = arg?.kind === "shot" ? arg.shot.id : null;
    if (!shotId) {
      if (!treeData.shots.length) await refreshTree();
      const picked = await vscodeApi.window.showQuickPick(
        treeData.shots.map((shot) => ({ label: `${shot.index}. ${shot.id}`, shotId: shot.id })),
        { placeHolder: "选择要运行的镜头（录制 + 配音 + 质检）" }
      );
      if (!picked) return;
      shotId = picked.shotId;
    }
    return runBuild(["build", demoPath, "--only", shotId], `运行镜头 ${shotId}`, demoPath);
  };

  async function openStudio() {
    const root = getWorkspaceRoot();
    const port = Number(getConfig().get("studioPort", 8899)) || 8899;
    const url = `http://127.0.0.1:${port}`;
    output.appendLine(`$ 打开审片台：${url}（根目录 ${root}）`);
    if (!(await probeStudio(url))) {
      const python = resolvePython(getPython());
      const args = ["-m", "autodemo.cli", "studio", "--root", root, "--port", String(port), "--no-open"];
      output.appendLine(`$ ${python} ${args.join(" ")}`);
      studioProcess = childProcess.spawn(python, args, {
        cwd: root,
        env: buildCliEnv(root),
        stdio: ["ignore", "pipe", "pipe"],
      });
      studioProcess.stdout.on("data", (chunk) => output.appendLine(chunk.toString().trim()));
      studioProcess.stderr.on("data", (chunk) => output.appendLine(chunk.toString().trim()));
      // 轮询等待服务就绪（最长约 20 秒）
      for (let attempt = 0; attempt < 40; attempt += 1) {
        await new Promise((resolve) => setTimeout(resolve, 500));
        if (await probeStudio(url)) break;
      }
    }
    if (!(await probeStudio(url))) {
      vscodeApi.window.showWarningMessage("审片台未就绪，请检查端口占用或 Python 环境后重试");
      return;
    }
    await vscodeApi.env.openExternal(vscodeApi.Uri.parse(url));
  }

  const commands = [
    ["autodemo.validateDemo", async () => {
      const demoPath = resolveDemoFile();
      await refreshTree();
      const result = await runCliCommand(["validate", demoPath], { title: "校验 demo.yaml", demoPath });
      if (result.ok) {
        vscodeApi.window.showInformationMessage(
          `校验通过：${result.report?.platform} · ${result.report?.shots?.length ?? 0} 个镜头`
        );
      }
      return result;
    }],
    ["autodemo.runShot", runShotCommand],
    ["autodemo.retryFailed", async () => {
      const demoPath = resolveDemoFile();
      return runBuild(["build", demoPath, "--retry-failed"], "重试失败镜头", demoPath);
    }],
    ["autodemo.buildAll", async () => {
      const demoPath = resolveDemoFile();
      return runBuild(["build", demoPath], "构建全部镜头", demoPath);
    }],
    ["autodemo.openReport", openReport],
    ["autodemo.previewEvidence", previewEvidence],
    ["autodemo.showAgentDiff", showAgentDiff],
    ["autodemo.openStudio", openStudio],
  ];
  for (const [command, handler] of commands) {
    context.subscriptions.push(vscodeApi.commands.registerCommand(command, handler));
  }

  const treeView = vscodeApi.window.createTreeView("autodemo.shots", {
    treeDataProvider: treeProvider,
    showCollapseAll: false,
  });

  const statusListener = vscodeApi.workspace.onDidChangeConfiguration((event) => {
    if (event.affectsConfiguration("autodemo")) refreshTree();
  });
  const saveListener = vscodeApi.workspace.onDidSaveTextDocument((doc) => {
    if (/demo\.ya?ml$/i.test(doc.uri.fsPath)) refreshTree();
  });

  context.subscriptions.push(diagnostics, output, statusBar, changeEmitter, treeView, statusListener, saveListener);
  refreshTree();
}

function deactivate() {
  if (studioProcess) {
    studioProcess.kill();
    studioProcess = null;
  }
}

module.exports = { activate, deactivate };
