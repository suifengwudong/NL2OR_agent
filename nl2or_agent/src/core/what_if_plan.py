"""Forward what-if planning from the external pattern catalog.

The pattern definitions live in ``data/model_bank/what_if_patterns.json``.  This
module is only the executor: it loads declarations, applies a small set of
strategies (integer window, vector/scalar scaling, add-block), and returns a
bounded plan.  It does not decide the pattern list in code.
"""

from __future__ import annotations

import json
from typing import Any, Callable

from .block_model import CONSTRAINT_BUILDERS, objective_block_id
from .model_assembly import compose_ir
from .ir_catalog import load_what_if_patterns
from .ir_validate import validate_problem_ir
from .problem_ir import ProblemIR

_NONINCREASING = "nonincreasing"
_NONDECREASING = "nondecreasing"


def pattern_catalog() -> list[dict[str, Any]]:
    """Return the external forward pattern catalog."""
    return load_what_if_patterns()


def _dedupe(specs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for spec in specs:
        key = json.dumps(
            {"overrides": spec.get("overrides") or {}, "ir": spec.get("ir") or {}},
            ensure_ascii=False,
            sort_keys=True,
        )
        if key in seen:
            continue
        seen.add(key)
        out.append(spec)
    return out


def _spec(
    *,
    spec_id: str,
    label: str,
    pattern: dict[str, Any],
    overrides: dict[str, Any],
    axis: str,
    axis_value: float,
    direction: str,
    kind: str = "parameter",
    ir: dict[str, Any] | None = None,
) -> dict[str, Any]:
    spec: dict[str, Any] = {
        "id": spec_id,
        "label": label,
        "kind": kind,
        "pattern": str(pattern.get("id") or ""),
        "overrides": overrides,
        "axis": axis,
        "axis_value": axis_value,
        "assertion": {"metric": "objective", "direction": direction},
    }
    if ir is not None:
        spec["ir"] = ir
    return spec


def _direction(pattern: dict[str, Any], ir: dict[str, Any]) -> str:
    objective = objective_block_id(ir)
    by_objective = pattern.get("direction_by_objective") or {}
    return str(by_objective.get(objective) or pattern.get("direction") or _NONINCREASING)


def _int_window_specs(
    ir: dict[str, Any], pattern: dict[str, Any], n_j: int
) -> list[dict[str, Any]]:
    key = str((pattern.get("requires") or {}).get("parameter") or "")
    base = ProblemIR(ir).parameters.get(key)
    if not isinstance(base, int):
        return []
    lower = int(pattern.get("min") or 1)
    values = sorted(
        {
            base + int(delta)
            for delta in pattern.get("deltas") or []
            if lower <= base + int(delta) <= n_j
        }
        - {base}
    )
    return [
        _spec(
            spec_id=f"{key}_{value}",
            label=f"{key}={value}",
            pattern=pattern,
            overrides={key: value},
            axis=key,
            axis_value=value,
            direction=_direction(pattern, ir),
        )
        for value in values
    ]


def _scale_list_specs(ir: dict[str, Any], pattern: dict[str, Any]) -> list[dict[str, Any]]:
    key = str((pattern.get("requires") or {}).get("parameter") or "")
    values = ProblemIR(ir).parameters.get(key)
    if not isinstance(values, list) or not values:
        return []
    objectives = pattern.get("objectives")
    if objectives and objective_block_id(ir) not in objectives:
        return []
    specs: list[dict[str, Any]] = []
    for factor in pattern.get("factors") or []:
        try:
            scaled = [round(float(value) * float(factor), 10) for value in values]
        except (TypeError, ValueError):
            continue
        specs.append(
            _spec(
                spec_id=f"{key}_x{factor:g}",
                label=f"{key} ×{factor:g}",
                pattern=pattern,
                overrides={key: scaled},
                axis=key,
                axis_value=float(factor),
                direction=_direction(pattern, ir),
            )
        )
    return specs


def _scale_scalar_specs(ir: dict[str, Any], pattern: dict[str, Any]) -> list[dict[str, Any]]:
    key = str((pattern.get("requires") or {}).get("parameter") or "")
    base = ProblemIR(ir).parameters.get(key)
    if not isinstance(base, (int, float)) or isinstance(base, bool) or base <= 0:
        return []
    objectives = pattern.get("objectives")
    if objectives and objective_block_id(ir) not in objectives:
        return []
    return [
        _spec(
            spec_id=f"{key}_x{factor:g}",
            label=f"{key} ×{factor:g}",
            pattern=pattern,
            overrides={key: round(float(base) * float(factor), 10)},
            axis=key,
            axis_value=float(factor),
            direction=_direction(pattern, ir),
        )
        for factor in pattern.get("factors") or []
    ]


def _add_block_specs(ir: dict[str, Any], pattern: dict[str, Any]) -> list[dict[str, Any]]:
    block_id = str(pattern.get("block_id") or "")
    if not block_id or block_id not in CONSTRAINT_BUILDERS:
        return []
    data = ProblemIR(ir).parameters
    present = {str(item.get("block_id")) for item in ir.get("constraint_blocks") or []}
    requires = pattern.get("requires") or {}
    if block_id in present:
        return []
    if any(block in present for block in requires.get("absent_blocks") or []):
        return []
    if any(key not in data for key in requires.get("parameters") or []):
        return []
    try:
        candidate = compose_ir(ir, add_blocks=[block_id])
        report = validate_problem_ir(candidate)
    except ValueError:
        return []
    if not report["valid"]:
        return []
    return [
        _spec(
            spec_id=str(pattern.get("id") or f"add_{block_id}"),
            label=str(pattern.get("description") or f"加入 {block_id}"),
            pattern=pattern,
            overrides={},
            axis=str(pattern.get("id") or block_id),
            axis_value=0.0,
            direction="",
            kind="structural",
            ir=report["normalized_ir"],
        )
    ]


_EXECUTORS: dict[str, Callable[..., list[dict[str, Any]]]] = {
    "int_window": _int_window_specs,
    "scale_list": _scale_list_specs,
    "scale_scalar": _scale_scalar_specs,
    "add_block": _add_block_specs,
}


def plan_forward(
    ir: dict[str, Any], *, profile: str = "standard", max_scenarios: int = 8
) -> list[dict[str, Any]]:
    """Return a bounded plan from the external pattern catalog."""
    if profile not in {"standard", "custom"}:
        raise ValueError("profile 必须是 standard 或 custom")
    if profile == "custom":
        return []

    entities = ir.get("entities") or {}
    n_j = int((entities.get("J") or {}).get("size") or 0) or 1
    specs: list[dict[str, Any]] = []
    for pattern in pattern_catalog():
        strategy = str(pattern.get("strategy") or "")
        executor = _EXECUTORS.get(strategy)
        if executor is None:
            continue
        try:
            if strategy == "int_window":
                specs.extend(executor(ir, pattern, n_j))
            else:
                specs.extend(executor(ir, pattern))
        except (TypeError, ValueError):
            continue

    specs = _dedupe(specs)
    if len(specs) > max_scenarios:
        by_axis: dict[str, list[dict[str, Any]]] = {}
        for spec in specs:
            by_axis.setdefault(str(spec.get("axis") or ""), []).append(spec)
        picked: list[dict[str, Any]] = []
        while len(picked) < max_scenarios and any(by_axis.values()):
            for axis in list(by_axis):
                if by_axis[axis] and len(picked) < max_scenarios:
                    picked.append(by_axis[axis].pop(0))
        specs = picked
    return specs


def check_assertions(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Check direction assertions across a solved forward plan."""
    issues: list[dict[str, Any]] = []
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in results:
        if row.get("status") != "Optimal" or row.get("objective") is None:
            continue
        groups.setdefault(str(row.get("axis") or ""), []).append(row)
    for axis, rows in groups.items():
        rows = sorted(rows, key=lambda item: float(item.get("axis_value") or 0))
        if len(rows) < 2:
            continue
        direction = rows[0].get("assertion_direction") or ""
        for left, right in zip(rows, rows[1:]):
            if left["objective"] is None or right["objective"] is None:
                continue
            tolerance = 1e-6 * max(1.0, abs(float(left["objective"])))
            if direction == _NONINCREASING and right["objective"] > left["objective"] + tolerance:
                issues.append(
                    {
                        "level": "warning",
                        "code": "V-WHATIF-DIRECTION",
                        "message": (
                            f"{axis} 增大时目标值上升，与预期的非增方向不一致："
                            f"{left['label']} → {right['label']}"
                        ),
                        "axis": axis,
                    }
                )
            if direction == _NONDECREASING and right["objective"] < left["objective"] - tolerance:
                issues.append(
                    {
                        "level": "warning",
                        "code": "V-WHATIF-DIRECTION",
                        "message": (
                            f"{axis} 增大时目标值下降，与预期的非减方向不一致："
                            f"{left['label']} → {right['label']}"
                        ),
                        "axis": axis,
                    }
                )
    return issues


def render_plan(specs: list[dict[str, Any]], *, base_label: str = "基准") -> str:
    """Compact markdown preview for the HITL approval turn."""
    if not specs:
        return "没有可自动推导的固定情景；请显式给出 overrides。"
    lines = [
        f"### 正向 What-if 计划（{len(specs)} 个情景，基准：{base_label}）",
        "",
        "| # | 情景 | 类型 | 变更 | 方向断言 |",
        "|---|---|---|---|---|",
    ]
    for index, spec in enumerate(specs, start=1):
        kind = "模型修改" if spec.get("kind") == "structural" else "数据"
        if spec.get("kind") == "structural":
            changes = " +block"
        else:
            changes = ", ".join(f"`{key}`" for key in (spec.get("overrides") or {}))
        direction = (spec.get("assertion") or {}).get("direction") or "—"
        lines.append(f"| {index} | {spec['label']} | {kind} | {changes} | {direction} |")
    lines.extend(
        [
            "",
            "`数据` 情景只改参数（patch，不是模型修改）；"
            "`模型修改` 情景会增删约束块（model）。批准后逐个求解并与基准比较。",
        ]
    )
    return "\n".join(lines)


__all__ = ["check_assertions", "pattern_catalog", "plan_forward", "render_plan"]
