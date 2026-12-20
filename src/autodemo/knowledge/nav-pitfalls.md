# 界面交互与等待条件踩坑

这份知识包沉淀的是「录制时怎么点、怎么等」这一类反复踩坑的经验，
尤其针对 Element Plus 等组件库的菜单/页签，以及「等什么才算页面好了」的判断。
它不改变引擎能力：autodemo 提供 `click` / `wait_gone` / `wait_function` / `wait_text` /
`wait_enabled` / `ready` 等原语，怎么组合由写 `demo.yaml` 的 Agent/人来决定。

> 获取方式：CLI `autodemo knowledge nav-pitfalls`，或 MCP 工具
> `get_knowledge(topic="nav-pitfalls")`。写录制步骤前先读一遍。
> 导航该走菜单还是 goto 直跳，见 `shot-design` 主题；数据相关见 `data-prep`。

## 1. 导航方式：先看产品原则

- **进功能页一律走左侧菜单点击**，不要用 `goto` 直跳。观众要看到「从哪进」，
  直跳会丢掉产品层级感。
- **例外只有三类**：登录页、`/dashboard` 落地页、8765 静态图卡。
- 没有对应菜单项的功能（如个股详情页）：从仪表板「最近研究」卡片进入，再点页签切换。
- 改了导航方式，必须同步改旁白措辞（如「在左侧菜单点击 XX」），否则声画对不上。

## 2. Element Plus 菜单：不要重复点已展开的 sub-menu

- 坑：`.el-sub-menu__title` 是折叠开关，**重复点已展开的分组会把它折叠**，
  后续找子菜单项必然超时。
- 稳妥做法：在**单个 eval 步骤**里完成判断与点击——

  ```js
  // 伪代码：按分组标题限定容器，消除「工作台」等同名歧义
  const title = [...document.querySelectorAll('.el-sub-menu__title')]
    .find((el) => el.textContent.trim() === '分组名');
  const group = title.closest('.el-sub-menu');
  const item = [...group.querySelectorAll('.el-menu-item')]
    .find((el) => el.textContent.trim() === '子项名' && el.offsetParent !== null);
  if (item && item.offsetParent !== null) {
    item.click();               // 已展开：直接点可见子项
  } else {
    title.click();              // 未展开：先展开
  }
  ```

  展开后再用 `wait_text` / `click` 精确点目标项（`text-is` 精确匹配 + `offsetParent !== null` 过滤掉隐藏项）。
- 多个分组同名或文案包含关系（「工作台」出现在别处）：必须用 `closest('.el-sub-menu')`
  或 `text-is` 精确匹配，避免点到第一个「看起来像」的元素。

## 3. 等待条件要稳定：等结构，别等空态文案

- 坑：复用真实试用库时数据已存在（如「我的研究」已有 3 条日志），
  等「暂无数据」这类空态文案必然超时。
- 正确顺序：**等结构选择器出现 →（有页签就）点目标页签 → 等目标内容出现**。
  - 例：详情页先等 `.el-tabs__item`，点「财务」页签，再等指标卡片/表格内容。
  - 不同页面骨架不同：有的页面没有页签（如电池/猪周期数据页），
    应等正文里的稳定标题（如「采集健康」），而不是固定等某个页签类名。
- 等「内容出现」优先用可见文本（`wait_text`）或业务元素（表格行、卡片标题），
  不要依赖容易变化的空态/加载文案。
- 等待原语能表达的条件，尽量不要用固定 `wait: 1.5` 硬撑；硬等待只作兜底，
  且累计显式等待超过 15 秒应考虑拆镜（见 `shot-design`）。

## 4. 自检清单

- [ ] 进功能页走的是左侧菜单点击（不是 goto 直跳，三类例外除外）？
- [ ] 改过导航的话，旁白措辞同步改了？
- [ ] 点菜单分组前判断过是否已展开，没有重复点 `.el-sub-menu__title`？
- [ ] 同名元素用容器限定（`closest`）或 `text-is` 精确匹配？
- [ ] 等待条件等的是结构/内容，不是空态或加载文案？
- [ ] 页签/骨架不同的页面分别确认过选择器？
- [ ] 单镜没有依赖「数据为空」这种不可控前提？
