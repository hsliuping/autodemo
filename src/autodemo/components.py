"""YAML include 合并与参数化组件展开。

支持的顶层语法：

- ``include: [路径...]``：引入其它 YAML 的 ``components`` / ``setup`` / ``preflight``，
  路径相对当前文件解析，支持嵌套与循环检测。
- ``components``：命名组件，值为 ``{params?: [...], steps: [...]}``；步骤中用
  ``{{ args.参数名 }}`` 引用调用参数。
- 步骤 ``- use: 组件名`` 或 ``- use: {name: 组件名, args: {...}}``：展开为组件步骤。

合并与展开发生在 context 模板渲染之前，因此组件参数与步骤里的
``{{ env.NAME }}`` / ``{{ variables.x }}`` 仍由 ``context.render_value`` 统一处理。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

COMPONENT_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]*$")
_ARG_RE = re.compile(r"{{\s*args\.([A-Za-z_][A-Za-z0-9_]*)\s*}}")
_INCLUDE_ALLOWED_KEYS = {"include", "components", "setup", "preflight"}


def _read_yaml(path: Path) -> dict[str, Any]:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ValueError(f"demo 文件不存在: {path}") from exc
    except yaml.YAMLError as exc:
        raise ValueError(f"demo 文件不是合法 YAML: {path}\n{exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("demo 文件必须是 YAML 映射")
    return data


def _normalize_preflight_files(preflight: Any, base_dir: Path) -> Any:
    """include 文件中的 preflight.files 相对该 include 文件所在目录解析。"""
    if not isinstance(preflight, dict):
        return preflight
    files = preflight.get("files")
    if not isinstance(files, list):
        return preflight
    normalized: list[Any] = []
    for item in files:
        if isinstance(item, str) and item.strip() and "{{" not in item:
            candidate = Path(item)
            if not candidate.is_absolute():
                item = str((base_dir / candidate).resolve())
        normalized.append(item)
    merged = dict(preflight)
    merged["files"] = normalized
    return merged


def _merge_preflight(target: dict[str, Any], extra: Any, source: Path) -> None:
    if extra is None:
        return
    if not isinstance(extra, dict):
        raise ValueError(f"{source} 的 preflight 必须是映射")
    for key in ("env", "http", "tcp", "files"):
        values = extra.get(key)
        if values is None:
            continue
        if not isinstance(values, list):
            raise ValueError(f"{source} 的 preflight.{key} 必须是列表")
        target.setdefault(key, [])
        if not isinstance(target[key], list):
            raise ValueError(f"{source} 的 preflight.{key} 必须是列表")
        target[key].extend(values)


def _load_with_includes(
    path: Path,
    seen: tuple[Path, ...],
    *,
    is_root: bool,
) -> dict[str, Any]:
    resolved = path.resolve()
    if resolved in seen:
        chain = " → ".join(str(item) for item in (*seen, resolved))
        raise ValueError(f"include 存在循环引用：{chain}")
    data = _read_yaml(path)

    if not is_root:
        unknown = [key for key in data if key not in _INCLUDE_ALLOWED_KEYS]
        if unknown:
            raise ValueError(
                f"include 文件 {path} 包含不支持的顶层键：{', '.join(unknown)}"
                "（仅支持 components/setup/preflight/include）"
            )

    merged: dict[str, Any] = {
        "components": {},
        "setup": [],
        "preflight": {},
    }
    components_origin: dict[str, Path] = {}

    includes = data.get("include")
    if includes is not None:
        if not isinstance(includes, list) or any(not isinstance(i, str) or not i.strip() for i in includes):
            raise ValueError(f"{path} 的 include 必须是非空路径字符串列表")
        for entry in includes:
            include_path = Path(entry)
            if not include_path.is_absolute():
                include_path = path.parent / include_path
            child = _load_with_includes(include_path, (*seen, resolved), is_root=False)
            for name, component in child["components"].items():
                if name in merged["components"]:
                    origin = components_origin.get(name)
                    raise ValueError(
                        f"组件重复定义：{name}（{origin} 与 {child['component_origins'][name]}）"
                    )
                merged["components"][name] = component
                components_origin[name] = child["component_origins"][name]
            merged["setup"].extend(child["setup"])
            for key, values in child["preflight"].items():
                merged["preflight"].setdefault(key, []).extend(values)

    own_components = data.get("components")
    if own_components is not None:
        if not isinstance(own_components, dict):
            raise ValueError(f"{path} 的 components 必须是映射（组件名 → 定义）")
        for name, definition in own_components.items():
            if name in merged["components"]:
                raise ValueError(
                    f"组件重复定义：{name}（{components_origin[name]} 与 {path}）"
                )
            merged["components"][name] = definition
            components_origin[name] = path

    own_setup = data.get("setup")
    if own_setup is not None:
        if not isinstance(own_setup, list):
            raise ValueError(f"{path} 的 setup 必须是步骤列表")
        merged["setup"].extend(own_setup)

    own_preflight = _normalize_preflight_files(data.get("preflight"), path.parent)
    _merge_preflight(merged["preflight"], own_preflight, path)

    if is_root:
        result = {key: value for key, value in data.items() if key != "include"}
        if merged["components"]:
            result["components"] = merged["components"]
        if merged["setup"]:
            result["setup"] = merged["setup"]
        if merged["preflight"]:
            result["preflight"] = merged["preflight"]
        return result

    merged["component_origins"] = components_origin
    return merged


def load_document(path: str | Path) -> dict[str, Any]:
    """读取 demo YAML 并递归合并 include 的 components/setup/preflight。"""
    demo_path = Path(path)
    if not demo_path.is_file():
        raise ValueError(f"demo 文件不存在: {demo_path}")
    return _load_with_includes(demo_path, (), is_root=True)


def _parse_params(raw: Any, location: str) -> dict[str, dict[str, Any]]:
    """归一化组件参数定义：列表=必填，映射=带默认值。"""
    if raw is None:
        return {}
    result: dict[str, dict[str, Any]] = {}
    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, str) or not item.strip():
                raise ValueError(f"{location}.params 的列表项必须是非空参数名")
            name = item.strip()
            if name in result:
                raise ValueError(f"{location}.params 参数重复：{name}")
            result[name] = {"required": True}
        return result
    if isinstance(raw, dict):
        for name, default in raw.items():
            if not isinstance(name, str) or not name.strip():
                raise ValueError(f"{location}.params 的参数名必须是非空字符串")
            if default is None:
                result[name] = {"required": True}
            elif isinstance(default, (str, int, float, bool)):
                result[name] = {"required": False, "default": default}
            else:
                raise ValueError(f"{location}.params.{name} 默认值必须是字符串、数字或布尔值")
        return result
    raise ValueError(f"{location}.params 必须是参数名列表或（参数名 → 默认值）映射")


def _normalize_components(raw: Any) -> dict[str, dict[str, Any]]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("components 必须是映射（组件名 → 定义）")
    components: dict[str, dict[str, Any]] = {}
    for name, definition in raw.items():
        if not isinstance(name, str) or not COMPONENT_NAME_RE.fullmatch(name):
            raise ValueError(f"组件名不合法：{name}（只能包含字母、数字、下划线、点和连字符）")
        location = f"组件 {name}"
        if not isinstance(definition, dict):
            raise ValueError(f"{location} 必须是包含 steps 的映射")
        unknown = [key for key in definition if key not in {"params", "steps"}]
        if unknown:
            raise ValueError(f"{location} 包含未知字段：{', '.join(unknown)}")
        steps = definition.get("steps")
        if not isinstance(steps, list) or not steps:
            raise ValueError(f"{location}.steps 必须是非空步骤列表")
        components[name] = {
            "params": _parse_params(definition.get("params"), location),
            "steps": steps,
        }
    return components


def _stringify_arg(value: Any, name: str, component: str) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (str, int, float)):
        return str(value)
    raise ValueError(f"组件 {component} 的参数 {name} 必须是标量值（字符串、数字或布尔值）")


def _parse_use(raw: Any, where: str) -> tuple[str, dict[str, Any]]:
    if isinstance(raw, str) and raw.strip():
        return raw.strip(), {}
    if not isinstance(raw, dict):
        raise ValueError(f"{where} 的 use 必须是组件名或包含 name/args 的映射")
    unknown = [key for key in raw if key not in {"name", "args"}]
    if unknown:
        raise ValueError(f"{where} 的 use 包含未知字段：{', '.join(unknown)}")
    name = raw.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ValueError(f"{where} 的 use.name 必须是非空组件名")
    args = raw.get("args") or {}
    if not isinstance(args, dict):
        raise ValueError(f"{where} 的 use.args 必须是映射")
    return name.strip(), args


def _substitute_args(value: Any, args: dict[str, str], component: str) -> Any:
    if isinstance(value, str):
        def replace(match: re.Match[str]) -> str:
            key = match.group(1)
            if key not in args:
                raise ValueError(f"组件 {component} 使用了未提供的参数：args.{key}")
            return args[key]

        return _ARG_RE.sub(replace, value)
    if isinstance(value, list):
        return [_substitute_args(item, args, component) for item in value]
    if isinstance(value, dict):
        return {
            key: _substitute_args(item, args, component)
            for key, item in value.items()
        }
    return value


def _expand_steps(
    steps: list[Any],
    components: dict[str, dict[str, Any]],
    where: str,
    stack: tuple[str, ...],
) -> list[Any]:
    expanded: list[Any] = []
    for index, step in enumerate(steps, 1):
        location = f"{where} 第 {index} 步"
        if not isinstance(step, dict) or "use" not in step:
            expanded.append(step)
            continue
        if len(step) != 1:
            raise ValueError(f"{location} 的 use 步骤只能包含 use 字段")
        name, raw_args = _parse_use(step["use"], location)
        if name not in components:
            raise ValueError(f"{location} 引用了未定义的组件：{name}")
        if name in stack:
            chain = " → ".join((*stack, name))
            raise ValueError(f"组件存在循环引用：{chain}")
        definition = components[name]
        params: dict[str, dict[str, Any]] = definition["params"]
        if params:
            unknown_args = [key for key in raw_args if key not in params]
            if unknown_args:
                raise ValueError(
                    f"{location} 调用组件 {name} 时传入了未声明的参数：{', '.join(unknown_args)}"
                )
            missing = [
                key
                for key, spec in params.items()
                if spec["required"] and key not in raw_args
            ]
            if missing:
                raise ValueError(
                    f"{location} 调用组件 {name} 缺少必填参数：{', '.join(missing)}"
                )
        args: dict[str, str] = {}
        for key, spec in params.items():
            if key in raw_args:
                args[key] = _stringify_arg(raw_args[key], key, name)
            elif not spec["required"]:
                args[key] = _stringify_arg(spec.get("default"), key, name)
        for key, value in raw_args.items():
            if key not in args:
                args[key] = _stringify_arg(value, key, name)
        substituted = [
            _substitute_args(component_step, args, name)
            for component_step in definition["steps"]
        ]
        expanded.extend(
            _expand_steps(substituted, components, f"组件 {name}", (*stack, name))
        )
    return expanded


def expand_components(data: dict[str, Any]) -> dict[str, Any]:
    """把 setup 与各 shots.steps 中的 use 步骤展开为内联步骤。"""
    components = _normalize_components(data.pop("components", None))
    if isinstance(data.get("setup"), list):
        data["setup"] = _expand_steps(data["setup"], components, "setup", ())
    shots = data.get("shots")
    if isinstance(shots, list):
        for index, shot in enumerate(shots, 1):
            if isinstance(shot, dict) and isinstance(shot.get("steps"), list):
                shot_id = shot.get("id") if isinstance(shot.get("id"), str) else f"#{index}"
                shot["steps"] = _expand_steps(
                    shot["steps"], components, f"镜头 {shot_id}.steps", ()
                )
    return data
