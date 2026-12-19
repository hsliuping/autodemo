"""Generic build context and YAML value templating.

The context is intentionally business-neutral. External systems may generate
JSON containing ``base_url`` and arbitrary ``variables``; autodemo only performs
placeholder replacement and does not interpret variable meanings.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

_PLACEHOLDER_RE = re.compile(
    r"{{\s*([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)\s*}}"
)
_ENV_PLACEHOLDER_RE = re.compile(r"{{\s*env\.[A-Za-z_][A-Za-z0-9_]*\s*}}")


class ContextError(ValueError):
    """Raised when a context file or template variable is invalid."""


def load_context(path: str | Path | None) -> dict[str, Any]:
    """Load an optional JSON context file.

    Supported top-level keys:
    - ``base_url``: optional override for ``demo.base_url``
    - ``variables``: arbitrary key/value pairs available to YAML templates
    """
    if path is None:
        return {"base_url": None, "variables": {}}

    context_path = Path(path)
    try:
        data = json.loads(context_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ContextError(f"context 文件不存在: {context_path}") from exc
    except json.JSONDecodeError as exc:
        raise ContextError(f"context 文件不是合法 JSON: {context_path}（{exc}）") from exc

    if not isinstance(data, dict):
        raise ContextError("context 文件必须是 JSON 对象")

    variables = data.get("variables")
    if variables is None:
        variables = {}
    if not isinstance(variables, dict):
        raise ContextError("context.variables 必须是 JSON 对象")

    base_url = data.get("base_url")
    if base_url is not None and not isinstance(base_url, str):
        raise ContextError("context.base_url 必须是字符串")

    return {"base_url": base_url, "variables": variables}


def _stringify(value: Any, name: str) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (str, int, float)):
        return str(value)
    raise ContextError(f"变量 {name} 必须是标量值（字符串、数字或布尔值）")


def _resolve_placeholder(name: str, variables: dict[str, Any], env: dict[str, str]) -> str:
    parts = name.split(".")

    if parts[0] == "env":
        if len(parts) != 2:
            raise ContextError("环境变量占位符格式必须是 {{ env.NAME }}")
        key = parts[1]
        if key not in env:
            raise ContextError(f"环境变量 {key} 未设置")
        return env[key]

    if parts[0] == "variables":
        current: Any = variables
        for part in parts[1:]:
            if not isinstance(current, dict) or part not in current:
                raise ContextError(f"变量 {name} 不存在")
            current = current[part]
        return _stringify(current, name)

    if len(parts) == 1 and name in variables:
        return _stringify(variables[name], name)

    raise ContextError(
        f"无法解析占位符 {{{{{name}}}}}；可用格式：{{{{ variables.key }}}}、{{{{ key }}}}、{{{{ env.NAME }}}}"
    )


def render_value(
    value: Any,
    variables: dict[str, Any],
    env: dict[str, str] | None = None,
    *,
    missing_env: str = "error",
) -> Any:
    """Recursively render ``{{ placeholder }}`` tokens in YAML values.

    ``missing_env="keep"`` leaves unresolved ``{{ env.NAME }}`` tokens intact;
    this is useful for voice/compose commands that do not execute setup steps.
    """
    if env is None:
        env = dict(os.environ)
    if missing_env not in {"error", "keep"}:
        raise ValueError("missing_env 必须是 'error' 或 'keep'")

    if isinstance(value, str):
        def replace(match: re.Match[str]) -> str:
            name = match.group(1)
            try:
                return _resolve_placeholder(name, variables, env)
            except ContextError:
                if missing_env == "keep" and name.startswith("env."):
                    return match.group(0)
                raise

        rendered = _PLACEHOLDER_RE.sub(replace, value)
        # A lone closing brace is valid in JavaScript/CSS. In keep mode,
        # complete env placeholders are intentionally left for later execution.
        if "{{" in rendered:
            without_kept_env = _ENV_PLACEHOLDER_RE.sub("", rendered) if missing_env == "keep" else rendered
            if "{{" in without_kept_env:
                raise ContextError(f"存在无法识别或不完整的模板占位符: {rendered}")
        return rendered

    if isinstance(value, list):
        return [render_value(item, variables, env, missing_env=missing_env) for item in value]

    if isinstance(value, dict):
        return {
            key: render_value(item, variables, env, missing_env=missing_env)
            for key, item in value.items()
        }

    return value
