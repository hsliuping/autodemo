"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const Module = require("node:module");

const REPO_ROOT = path.resolve(__dirname, "..", "..");
const VENV_PYTHON = path.join(
  REPO_ROOT,
  ".venv",
  process.platform === "win32" ? "Scripts/python.exe" : "bin/python"
);

class EventEmitter {
  constructor() {
    this._listeners = [];
    this.event = (listener) => {
      this._listeners.push(listener);
      return { dispose: () => {} };
    };
  }
  fire(value) {
    for (const listener of this._listeners) listener(value);
  }
  dispose() {}
}

class TreeItem {
  constructor(label, collapsibleState) {
    this.label = label;
    this.collapsibleState = collapsibleState;
  }
}

function createStub(options = {}) {
  const registered = new Map();
  const diagnostics = new Map();
  let treeProvider = null;
  const messages = [];
  const stub = {
    registered,
    diagnostics,
    messages,
    getTreeProvider: () => treeProvider,
    EventEmitter,
    TreeItem,
    TreeItemCollapsibleState: { None: 0, Collapsed: 1, Expanded: 2 },
    ThemeIcon: class { constructor(id) { this.id = id; } },
    ThemeColor: class { constructor(id) { this.id = id; } },
    StatusBarAlignment: { Left: 1, Right: 2 },
    DiagnosticSeverity: { Error: 0, Warning: 1, Information: 2, Hint: 3 },
    Range: class { constructor(startLine, startChar, endLine, endChar) { Object.assign(this, { startLine, startChar, endLine, endChar }); } },
    Diagnostic: class { constructor(range, message, severity) { Object.assign(this, { range, message, severity }); } },
    DiagnosticRelatedInformation: class { constructor(location, message) { Object.assign(this, { location, message }); } },
    Location: class { constructor(uri, range) { Object.assign(this, { uri, range }); } },
    Uri: {
      file: (fsPath) => ({ fsPath, path: fsPath.replace(/\\/g, "/").replace(/^[A-Za-z]:/, "") }),
      parse: (value) => ({ fsPath: value, path: value, toString: () => value }),
    },
    env: { openExternal: () => Promise.resolve(true) },
    commands: {
      registerCommand: (command, handler) => {
        registered.set(command, handler);
        return { dispose: () => {} };
      },
      executeCommand: () => Promise.resolve(),
    },
    languages: {
      createDiagnosticCollection: () => ({
        clear: () => diagnostics.clear(),
        set: (uri, items) => diagnostics.set(uri.fsPath || String(uri), items),
        keys: () => Array.from(diagnostics.keys()),
        dispose: () => {},
      }),
    },
    window: {
      activeTextEditor: undefined,
      createOutputChannel: () => ({ appendLine: () => {}, dispose: () => {} }),
      createStatusBarItem: () => ({ show: () => {}, hide: () => {}, dispose: () => {} }),
      createTreeView: (_id, opts) => {
        treeProvider = opts.treeDataProvider;
        return { onDidChangeTreeData: opts.treeDataProvider.onDidChangeTreeData, dispose: () => {} };
      },
      showInformationMessage: (message) => {
        messages.push(message);
        return Promise.resolve(undefined);
      },
      showWarningMessage: (message) => {
        messages.push(message);
        return Promise.resolve(undefined);
      },
      showErrorMessage: (message) => {
        messages.push(message);
        return Promise.resolve(undefined);
      },
      showQuickPick: () => Promise.resolve(undefined),
      showTextDocument: () => Promise.resolve(),
    },
    workspace: {
      workspaceFolders: [{ uri: { fsPath: options.workspaceRoot } }],
      getConfiguration: () => ({ get: (key) => (options.config || {})[key] }),
      onDidChangeConfiguration: () => ({ dispose: () => {} }),
      onDidSaveTextDocument: () => ({ dispose: () => {} }),
      openTextDocument: () => Promise.resolve({}),
    },
  };
  return stub;
}

function loadExtensionWithStub(stub) {
  const originalLoad = Module._load;
  delete require.cache[require.resolve("../src/extension")];
  Module._load = function patched(request, parent, isMain) {
    if (request === "vscode") return stub;
    return originalLoad.call(this, request, parent, isMain);
  };
  try {
    return require("../src/extension");
  } finally {
    Module._load = originalLoad;
  }
}

test("扩展激活：注册命令、构建镜头树、校验写入诊断", { skip: !fs.existsSync(VENV_PYTHON) }, async () => {
  const workspaceRoot = fs.mkdtempSync(path.join(os.tmpdir(), "autodemo-ext-ws-"));
  fs.writeFileSync(
    path.join(workspaceRoot, "demo.yaml"),
    "demo:\n  name: ext-demo\n  base_url: http://example.test\n"
      + "shots:\n  - id: open\n    narration: 打开页面\n    steps:\n      - goto: /dashboard\n      - wait: 1\n"
      + "  - id: search\n    narration: 搜索内容\n    steps:\n      - wait: 1\n",
    "utf8"
  );
  const stub = createStub({
    workspaceRoot,
    config: { pythonPath: VENV_PYTHON, workDir: "build_demo" },
  });
  const extension = loadExtensionWithStub(stub);
  const subscriptions = [];
  extension.activate({ subscriptions }, stub);

  for (const command of [
    "autodemo.validateDemo",
    "autodemo.runShot",
    "autodemo.retryFailed",
    "autodemo.buildAll",
    "autodemo.openReport",
    "autodemo.previewEvidence",
    "autodemo.showAgentDiff",
    "autodemo.openStudio",
  ]) {
    assert.ok(stub.registered.has(command), `缺少命令注册：${command}`);
  }

  // 等待激活时的异步 refreshTree（validate CLI）完成
  await new Promise((resolve) => setTimeout(resolve, 1500));
  const provider = stub.getTreeProvider();
  const roots = await provider.getChildren(undefined);
  assert.equal(roots.length, 1);
  const shots = await provider.getChildren(roots[0]);
  assert.deepEqual(shots.map((node) => node.shot.id), ["open", "search"]);
  const item = provider.getTreeItem(shots[0]);
  assert.equal(item.label, "1. open");
  assert.equal(item.contextValue, "autodemoShot");

  const result = await stub.registered.get("autodemo.validateDemo")();
  assert.equal(result.ok, true, result.error || "");
  assert.equal(result.report.shots.length, 2);
  assert.ok(Array.from(stub.diagnostics.values()).some((items) => Array.isArray(items) && items.length === 0));

  for (const disposable of subscriptions) disposable?.dispose?.();
  delete require.cache[require.resolve("../src/extension")];
  fs.rmSync(workspaceRoot, { recursive: true, force: true });
});
