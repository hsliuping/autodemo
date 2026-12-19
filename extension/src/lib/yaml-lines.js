"use strict";

/**
 * 在 demo.yaml 文本中定位 `shots` 下每个镜头的行范围（0 起始）。
 * 只做轻量行扫描，不依赖 YAML 解析器，用于把 findings 定位到编辑器行。
 */
function findShotLines(text, shotIds = []) {
  const lines = String(text || "").split(/\r?\n/);
  const result = {};
  const wanted = new Set(shotIds);
  let inShots = false;
  let shotsIndent = -1;
  let current = null;

  const finalize = (endIndex) => {
    if (current) {
      let end = endIndex;
      while (end > current.start && !lines[end].trim()) end -= 1;
      current.end = end;
    }
    current = null;
  };

  const lookaheadId = (startIndex) => {
    for (let j = startIndex + 1; j < lines.length; j += 1) {
      const next = lines[j].trim();
      if (!next || next.startsWith("#")) continue;
      const match = next.match(/^id\s*:\s*["']?([A-Za-z0-9_-]+)["']?\s*(#.*)?$/);
      return match ? match[1] : null;
    }
    return null;
  };

  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i];
    const stripped = line.trim();
    if (!stripped || stripped.startsWith("#")) continue;
    const indent = line.length - line.trimStart().length;

    if (!inShots) {
      if (/^shots\s*:\s*(#.*)?$/.test(stripped) && indent === 0) {
        inShots = true;
        shotsIndent = indent;
      }
      continue;
    }

    // shots 段结束：出现顶格的新键
    if (indent <= shotsIndent && !stripped.startsWith("-")) {
      finalize(i - 1);
      inShots = false;
      if (/^shots\s*:\s*(#.*)?$/.test(stripped) && indent === 0) {
        inShots = true;
        shotsIndent = indent;
      }
      continue;
    }

    const itemMatch = stripped.match(/^-\s+id\s*:\s*["']?([A-Za-z0-9_-]+)["']?\s*(#.*)?$/);
    if (itemMatch && indent >= shotsIndent) {
      finalize(i - 1);
      const id = itemMatch[1];
      current = { id, start: i, end: i };
      if (wanted.size === 0 || wanted.has(id)) result[id] = current;
      continue;
    }
    // 兼容 `-` 单独一行、下一行再写 id 的写法
    if (stripped === "-" && indent >= shotsIndent) {
      finalize(i - 1);
      const id = lookaheadId(i);
      if (id) {
        current = { id, start: i, end: i };
        if (wanted.size === 0 || wanted.has(id)) result[id] = current;
      }
      continue;
    }
    if (current) current.end = i;
  }
  finalize(lines.length - 1);
  return result;
}

function findLineOf(text, pattern) {
  const lines = String(text || "").split(/\r?\n/);
  for (let i = 0; i < lines.length; i += 1) {
    if (pattern.test(lines[i])) return i;
  }
  return 0;
}

module.exports = { findShotLines, findLineOf };
