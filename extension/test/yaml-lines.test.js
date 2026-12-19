"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const { findShotLines, findLineOf } = require("../src/lib/yaml-lines");

const YAML = `demo:
  name: sample
  base_url: http://127.0.0.1:9156

setup:
  - goto: /dashboard
  - wait: 1

shots:
  - id: open
    narration: 打开首页
    steps:
      - goto: /dashboard
      - wait: 2

  - id: search
    narration: 搜索订单
    steps:
      - fill: {selector: "#q", text: "订单"}
      - wait: 1

  - id: detail
    narration: 查看详情
    fresh_context: true
    steps:
      - click: ".row"
`;

test("findShotLines 定位每个镜头的起止行", () => {
  const result = findShotLines(YAML, ["open", "search", "detail"]);
  const lineOf = (needle) => YAML.split("\n").findIndex((line) => line.includes(needle));
  assert.equal(result.open.start, lineOf("- id: open"));
  assert.equal(result.open.end, lineOf("- id: search") - 2);
  assert.equal(result.search.start, lineOf("- id: search"));
  assert.equal(result.detail.start, lineOf("- id: detail"));
  assert.equal(result.detail.end, YAML.split("\n").length - 2);
});

test("findShotLines 传入空 id 列表时返回全部镜头", () => {
  const result = findShotLines(YAML);
  assert.deepEqual(Object.keys(result), ["open", "search", "detail"]);
});

test("findShotLines 支持单独一行的 - 再写 id 的写法", () => {
  const yaml = `shots:
  -
    id: alpha
    narration: a
    steps: []
  -
    id: beta
    narration: b
`;
  const result = findShotLines(yaml, ["alpha", "beta"]);
  assert.equal(result.alpha.start, 1);
  assert.equal(result.beta.start, 5);
});

test("findShotLines 忽略注释与空行并对未知 id 返回空", () => {
  const result = findShotLines(YAML, ["missing"]);
  assert.deepEqual(result, {});
});

test("findLineOf 返回首个匹配行", () => {
  assert.equal(findLineOf(YAML, /^demo:/), 0);
  assert.equal(findLineOf(YAML, /^\s*base_url:/), 2);
  assert.equal(findLineOf(YAML, /not-there/), 0);
});
