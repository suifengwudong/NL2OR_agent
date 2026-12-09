"""Validation beyond the IR report.

The IR validator answers "is this a well-formed model?".  This module answers
the next questions:

- **library**: are the model-bank references and executable semantics sound?
- **scenario**: is a data-only patch really data-only, and is a structural
  scenario (a model modification) comparable with its base?
- **solution**: does the returned solution actually satisfy the model that was
  declared (objective recomputation, constraints, variable domains)?
- **answer**: do the numbers in the final prose come from the solve artifacts
  the answer references?

A *parameter_patch* changes data/parameters only; it is not a model
modification.  Only block/objective changes are model modifications.

Reports use one shape: ``{"valid": bool, "issues": [{level, code, message,
evidence}]}``.  ``error`` blocks a claim; ``warning`` is surfaced to the human
and recorded.
"""

from __future__ import annotations

import math
import re
from typing import Any

from .block_model import build_model, readable_keys
from .ir_catalog import load_block_catalog
from .problem_ir import fingerprint

_OBJECTIVE_RE = re.compile(r"Objective:\s*(-?\d+(?:\.\d+)?)")


def _issue(level: str, code: str, message: str, **evidence: Any) -> dict[str, Any]:
    return {"level": level, "code": code, "message": message, "evidence": evidence}


def _report(issues: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "valid": not any(issue["level"] == "error" for issue in issues),
        "issues": issues,
    }


def validate_library() -> dict[str, Any]:
    """Static model-bank audit (delegates to ``core.library_audit``)."""
    from .library_audit import library_report

    report = library_report()
    issues = [_issue("error", "V-LIB-REF", message) for message in report.get("errors") or []] + [
        _issue("warning", "V-LIB-META", message) for message in report.get("warnings") or []
    ]
    return {**_report(issues), "stats": report.get("stats") or {}}


def _skeleton(ir: dict[str, Any]) -> dict[str, Any]:
    entities = ir.get("entities") or {}
    return {
        "blocks": [str(item.get("block_id")) for item in ir.get("constraint_blocks") or []],
        "objective": str((ir.get("objective") or {}).get("block_id") or ""),
        "sense": str((ir.get("objective") or {}).get("sense") or ""),
        "sizes": {key: (entities.get(key) or {}).get("size") for key in ("I", "J")},
        "ids": {key: list((entities.get(key) or {}).get("ids") or []) for key in ("I", "J")},
    }


def validate_scenario(
    base_ir: dict[str, Any],
    scenario_ir: dict[str, Any],
    *,
    kind: str = "parameter_patch",
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Check that a scenario is legal *relative to its base*."""
    issues: list[dict[str, Any]] = []
    base = _skeleton(base_ir)
    scenario = _skeleton(scenario_ir)
    if kind == "parameter_patch":
        if set(base["blocks"]) != set(scenario["blocks"]):
            issues.append(
                _issue(
                    "error",
                    "V-SCEN-SKELETON",
                    "数据补丁改变了约束块集合；结构变化必须走 validate_problem_ir",
                    base_blocks=base["blocks"],
                    scenario_blocks=scenario["blocks"],
                )
            )
        if base["objective"] != scenario["objective"] or base["sense"] != scenario["sense"]:
            issues.append(
                _issue(
                    "error",
                    "V-SCEN-OBJECTIVE",
                    "数据补丁改变了目标块或优化方向",
                    base=base["objective"],
                    scenario=scenario["objective"],
                )
            )
        if base["sizes"] != scenario["sizes"] or base["ids"] != scenario["ids"]:
            issues.append(
                _issue(
                    "error",
                    "V-SCEN-ENTITIES",
                    "数据补丁改变了实体集合",
                    base=base["sizes"],
                    scenario=scenario["sizes"],
                )
            )
        readable = readable_keys(base_ir)
        for key in overrides or {}:
            if key not in readable:
                issues.append(
                    _issue("error", "V-SCEN-KEY", f"覆盖键 {key!r} 不属于该模型的可读参数")
                )
    else:
        if base["objective"] != scenario["objective"] or base["sense"] != scenario["sense"]:
            issues.append(
                _issue(
                    "warning",
                    "V-SCEN-INCOMPARABLE",
                    "结构情景的目标块或方向与基准不同，不应直接比较目标值",
                    base=base["objective"],
                    scenario=scenario["objective"],
                )
            )
        if fingerprint(base_ir) == fingerprint(scenario_ir):
            issues.append(
                _issue(
                    "warning",
                    "V-SCEN-SAME",
                    "结构情景与基准指纹相同，差异段会被跳过",
                )
            )
    return _report(issues)


def _set_values(ctx: Any, variables: dict[str, Any]) -> list[str]:
    """Assign solve values; keys omitted by the solver are zero by construction."""
    missing: list[str] = []
    for group, var in ctx.var.items():
        if not isinstance(var, dict):
            key = group
            value = variables.get(key)
            var.varValue = float(value) if value is not None else 0.0
            continue
        for key, item in var.items():
            if isinstance(item, dict):
                for sub_key, sub_item in item.items():
                    name = f"{group}[{key},{sub_key}]"
                    value = variables.get(name)
                    sub_item.varValue = float(value) if value is not None else 0.0
            else:
                name = f"{group}[{key}]"
                value = variables.get(name)
                item.varValue = float(value) if value is not None else 0.0
    return missing


def verify_solve(ir: dict[str, Any], result: Any) -> dict[str, Any]:
    """Recompute the objective and constraints from the returned variable values."""
    status = str(getattr(result, "status", "Unknown"))
    if status != "Optimal":
        return {
            "valid": True,
            "applicable": False,
            "issues": [
                _issue(
                    "warning",
                    "V-SOLVE-NO-SOLUTION",
                    f"状态为 {status}，没有可核对的可行解",
                    status=status,
                )
            ],
        }

    try:
        prob, ctx = build_model(ir)
    except Exception as exc:  # noqa: BLE001 - report the model error, do not crash a turn
        return {
            "valid": False,
            "applicable": True,
            "issues": [_issue("error", "V-SOLVE-BUILD", f"无法重建模型：{exc}")],
        }

    variables = getattr(result, "variables", None) or {}
    missing = _set_values(ctx, variables)
    issues: list[dict[str, Any]] = []
    if missing:
        issues.append(
            _issue(
                "error",
                "V-SOLVE-MISSING",
                "求解结果缺少变量值，无法核对可行性",
                variables=missing[:20],
            )
        )

    # Variable domains.
    for group, var in ctx.var.items():
        items = var.items() if isinstance(var, dict) else [(group, var)]
        for key, item in items:
            if isinstance(item, dict):
                leaves = item.items()
            else:
                leaves = [(key, item)]
            for leaf_key, leaf in leaves:
                value = leaf.varValue
                if value is None:
                    continue
                if leaf.cat == "Binary" and value not in (0, 1):
                    issues.append(
                        _issue(
                            "error",
                            "V-SOLVE-DOMAIN",
                            f"0-1 变量 {leaf.name} 取值 {value}",
                            variable=leaf.name,
                        )
                    )
                low = leaf.lowBound
                if low is not None and value < low - 1e-7:
                    issues.append(
                        _issue(
                            "error",
                            "V-SOLVE-BOUND",
                            f"变量 {leaf.name} 低于下界 {low}",
                            variable=leaf.name,
                            value=value,
                        )
                    )

    # Objective: recompute from the same builder that produced the solve.
    objective_value = prob.objective.value()
    reported = getattr(result, "objective", None)
    if isinstance(reported, (int, float)) and isinstance(objective_value, (int, float)):
        tolerance = 1e-6 * max(1.0, abs(float(reported)))
        if not math.isclose(float(objective_value), float(reported), abs_tol=tolerance):
            issues.append(
                _issue(
                    "error",
                    "V-SOLVE-OBJECTIVE",
                    "目标值重算与求解器返回值不一致",
                    reported=float(reported),
                    recomputed=float(objective_value),
                )
            )

    # Constraints are stored normalized as expression + constant <=/>=/= 0.
    for name, constraint in prob.constraints.items():
        value = constraint.value()
        if value is None:
            continue
        sense = int(constraint.sense)
        tolerance = 1e-6 * max(1.0, abs(float(value)))
        violated = (
            (sense < 0 and value > tolerance)
            or (sense > 0 and value < -tolerance)
            or (sense == 0 and abs(value) > tolerance)
        )
        if violated:
            issues.append(
                _issue(
                    "error",
                    "V-SOLVE-CONSTRAINT",
                    f"约束 {name} 被违反（标准化残差 {value:g}）",
                    constraint=str(constraint),
                )
            )

    return {"valid": _report(issues)["valid"], "applicable": True, "issues": issues}


def validate_answer(
    text: str,
    *,
    objective_values: list[float],
    referenced_solves: list[str],
) -> dict[str, Any]:
    """Check prose objective claims against the solve values the answer cites."""
    claims = [float(match.group(1)) for match in _OBJECTIVE_RE.finditer(text or "")]
    issues: list[dict[str, Any]] = []
    if claims and not objective_values:
        issues.append(
            _issue(
                "error",
                "V-ANS-NO-SOLVE",
                "答复写了 Objective 数字，但没有引用任何求解结果",
                claims=claims,
            )
        )
    for claim in claims:
        if not any(
            math.isclose(claim, value, rel_tol=1e-6, abs_tol=1e-6 * max(1.0, abs(value)))
            for value in objective_values
        ):
            issues.append(
                _issue(
                    "error",
                    "V-ANS-OBJECTIVE",
                    f"答复中的 Objective: {claim:g} 与引用求解结果不一致",
                    claim=claim,
                    solve_values=objective_values,
                )
            )
    if referenced_solves and not objective_values:
        issues.append(
            _issue(
                "warning",
                "V-ANS-NO-OBJECTIVE",
                "引用了求解结果，但答复没有给出 Objective 数字",
                solves=referenced_solves,
            )
        )
    return _report(issues)


def scenario_fingerprint_guard(
    base_ir: dict[str, Any], scenario_ir: dict[str, Any]
) -> dict[str, Any]:
    """Warn when a structural scenario accidentally reuses the base content."""
    same = fingerprint(base_ir) == fingerprint(scenario_ir)
    return {
        "same_fingerprint": same,
        "issues": (
            [
                _issue(
                    "warning",
                    "V-SCEN-SAME",
                    "结构情景与基准指纹相同，差异段会被跳过",
                )
            ]
            if same
            else []
        ),
    }


def catalog_objective_sense(block_id: str) -> str:
    """Small helper for callers that need the catalog's objective direction."""
    return str((load_block_catalog()["by_id"].get(block_id) or {}).get("sense") or "")


__all__ = [
    "catalog_objective_sense",
    "scenario_fingerprint_guard",
    "validate_answer",
    "validate_library",
    "validate_scenario",
    "verify_solve",
]
