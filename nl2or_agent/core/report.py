"""Strict mapping from the model structure to the result tables.

The block set decides which tables a model can produce. ``resolve_report_profile``
names the profile, ``default_report_spec`` lists its required tables, and
``render_report`` renders them from one solve result. There is no agent-writable
spec: the profile always follows the active blocks.
"""

from __future__ import annotations

from typing import Any, Callable

from .block_model import (
    SolveResult,
    constraint_block_ids,
    format_number,
    model_sizes,
    objective_block_id,
)
from .ir_catalog import load_block_catalog
from .problem_ir import ProblemIR

PROFILES: dict[str, tuple[str, ...]] = {
    "location": ("opened_facilities", "assignments", "objective_breakdown"),
    "set_covering": ("opened_facilities", "objective_breakdown"),
    "covering": ("opened_facilities", "coverage", "objective_breakdown"),
    "knapsack": ("selected_items", "objective_breakdown"),
    "dispersion": ("opened_facilities", "pairwise_distance", "objective_breakdown"),
    "capacity": (
        "opened_facilities",
        "assignments",
        "facility_load",
        "objective_breakdown",
    ),
    "covering_capacity": (
        "opened_facilities",
        "coverage",
        "facility_load",
        "objective_breakdown",
    ),
    "general": ("objective_breakdown",),
}

TABLE_TITLES = {
    "opened_facilities": "开设设施",
    "assignments": "分配关系",
    "coverage": "覆盖状态",
    "facility_load": "设施负荷",
    "selected_items": "选中物品",
    "pairwise_distance": "最小设施间距",
    "objective_breakdown": "目标项",
}

MAX_ROWS = 40
_SENSE_TEXT = {"minimize": "最小化", "maximize": "最大化"}


def resolve_report_profile(ir: dict[str, Any]) -> str:
    """Pick the report profile from the active blocks."""
    active = set(constraint_block_ids(ir)) | {objective_block_id(ir)}
    if active & {"knapsack_capacity", "total_value_objective"}:
        return "knapsack"
    if active & {
        "min_pairwise_distance_bound",
        "maximize_min_pairwise_distance_objective",
    }:
        return "dispersion"

    has_coverage = bool(
        active
        & {
            "demand_coverage_activation",
            "assignment_coverage_activation",
            "covered_demand_objective",
        }
    )
    if "cover_each_demand_at_least_once" in active and not has_coverage:
        return "set_covering"

    has_capacity = "facility_capacity" in active
    if has_coverage and has_capacity:
        return "covering_capacity"
    if has_coverage:
        return "covering"
    if has_capacity:
        return "capacity"
    if active & {
        "assign_each_demand_once",
        "link_assignment_to_open",
        "opening_budget",
        "cardinality_open_p_facilities",
    }:
        return "location"
    return "general"


def default_report_spec(ir: dict[str, Any]) -> dict[str, Any]:
    profile = resolve_report_profile(ir)
    return {"profile": profile, "tables": list(PROFILES[profile])}


def render_report(
    ir: dict[str, Any],
    result: SolveResult,
    *,
    spec: dict[str, Any] | None = None,
) -> str:
    """Render the derived report tables for one solve result."""
    if spec is None:
        spec = default_report_spec(ir)
    lines = ["## 结果报表"]
    tables = list(spec["tables"])
    if result.status != "Optimal":
        lines.append("")
        lines.append("以下只保留目标项。")
        tables = [table for table in tables if table == "objective_breakdown"]
    for table in tables:
        rendered = _TABLE_RENDERERS[table](ir, result)
        if rendered:
            lines.append("")
            lines.append(rendered)
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Table renderers
# ---------------------------------------------------------------------------


def _ids(ir: dict[str, Any], key: str, size: int) -> list[str]:
    ids = (ir.get("entities") or {}).get(key, {}).get("ids") or []
    if ids:
        return [str(item) for item in ids]
    return [str(index + 1) for index in range(size)]


def _value(result: SolveResult, name: str) -> float:
    return result.variables.get(name, 0.0)


def _parameters(ir: dict[str, Any]) -> dict[str, Any]:
    return ProblemIR(ir).parameters


def _table(headers: list[str], rows: list[list[Any]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "|" + "|".join(["---"] * len(headers)) + "|"]
    for row in rows:
        lines.append("| " + " | ".join(str(item) for item in row) + " |")
    return "\n".join(lines)


def _opened_facilities(ir: dict[str, Any], result: SolveResult) -> str:
    n_i, n_j = model_sizes(ir)
    if not any(key.startswith("y[") for key in result.variables) and n_j == 0:
        return ""
    names = _ids(ir, "J", n_j)
    fixed = _parameters(ir).get("fixed_cost")
    rows: list[list[Any]] = []
    for j, name in enumerate(names):
        opened = _value(result, f"y[{j}]") > 0.5
        cost = fixed[j] if isinstance(fixed, list) and j < len(fixed) else "—"
        rows.append([name, "是" if opened else "否", cost])
    return f"**{TABLE_TITLES['opened_facilities']}**\n\n" + _table(
        ["设施", "开设", "固定成本"], rows
    )


def _assignments(ir: dict[str, Any], result: SolveResult) -> str:
    n_i, n_j = model_sizes(ir)
    names_i = _ids(ir, "I", n_i)
    names_j = _ids(ir, "J", n_j)
    params = _parameters(ir)
    unit = params.get("unit_service_cost")
    distance = params.get("distance")
    service = params.get("service_cost")
    demand = params.get("demand")

    if isinstance(unit, list):
        headers = ["需求点", "设施", "数量", "单位服务成本", "整笔服务成本"]
    elif isinstance(distance, list):
        headers = ["需求点", "设施", "距离"]
    elif isinstance(service, list):
        headers = ["需求点", "设施", "服务成本"]
    else:
        headers = ["需求点", "设施", "成本"]

    rows: list[list[Any]] = []
    for i in range(n_i):
        for j in range(n_j):
            if _value(result, f"x2[{i},{j}]") <= 0.5:
                continue
            if isinstance(unit, list) and i < len(unit) and j < len(unit[i]):
                if isinstance(demand, list) and i < len(demand):
                    qty: Any = demand[i]
                elif isinstance(demand, dict):
                    qty = demand.get(names_i[i])
                else:
                    qty = "—"
                per = unit[i][j]
                total = qty * per if isinstance(qty, (int, float)) else "—"
                row = [names_i[i], names_j[j], qty, per, total]
            elif isinstance(distance, list) and i < len(distance) and j < len(distance[i]):
                row = [names_i[i], names_j[j], distance[i][j]]
            elif isinstance(service, list) and i < len(service) and j < len(service[i]):
                row = [names_i[i], names_j[j], service[i][j]]
            else:
                row = [names_i[i], names_j[j], "—"]
            rows.append(row)
            if len(rows) >= MAX_ROWS:
                break
        if len(rows) >= MAX_ROWS:
            break
    if not rows:
        return ""
    text = f"**{TABLE_TITLES['assignments']}**\n\n" + _table(headers, rows)
    if len(rows) >= MAX_ROWS:
        text += f"\n\n仅显示前 {MAX_ROWS} 条分配。"
    return text


def _coverage(ir: dict[str, Any], result: SolveResult) -> str:
    n_i, _ = model_sizes(ir)
    names = _ids(ir, "I", n_i)
    demand = _parameters(ir).get("demand")
    rows: list[list[Any]] = []
    for i, name in enumerate(names):
        covered = _value(result, f"z[{i}]") > 0.5
        weight = demand[i] if isinstance(demand, list) and i < len(demand) else "—"
        rows.append([name, "是" if covered else "否", weight])
    return f"**{TABLE_TITLES['coverage']}**\n\n" + _table(["需求点", "覆盖", "权重"], rows)


def _facility_load(ir: dict[str, Any], result: SolveResult) -> str:
    n_i, n_j = model_sizes(ir)
    params = _parameters(ir)
    demand = params.get("demand")
    capacity = params.get("facility_capacity")
    if not isinstance(demand, list) or not isinstance(capacity, list):
        return ""
    names = _ids(ir, "J", n_j)
    rows: list[list[Any]] = []
    for j, name in enumerate(names):
        load = sum(float(demand[i]) * _value(result, f"x2[{i},{j}]") for i in range(n_i))
        cap = capacity[j] if j < len(capacity) else 0
        used = f"{load / cap:.1%}" if cap else "—"
        rows.append([name, format_number(load), cap, used])
    return f"**{TABLE_TITLES['facility_load']}**\n\n" + _table(
        ["设施", "负荷", "容量", "利用率"], rows
    )


def _selected_items(ir: dict[str, Any], result: SolveResult) -> str:
    n_i, _ = model_sizes(ir)
    names = _ids(ir, "I", n_i)
    params = _parameters(ir)
    value = params.get("value")
    weight = params.get("weight")
    rows: list[list[Any]] = []
    for i, name in enumerate(names):
        selected = _value(result, f"x1[{i}]") > 0.5
        shown_value = value[i] if isinstance(value, list) and i < len(value) else "—"
        shown_weight = weight[i] if isinstance(weight, list) and i < len(weight) else "—"
        rows.append([name, "是" if selected else "否", shown_value, shown_weight])
    return f"**{TABLE_TITLES['selected_items']}**\n\n" + _table(
        ["物品", "选中", "价值", "重量"], rows
    )


def _pairwise_distance(ir: dict[str, Any], result: SolveResult) -> str:
    n_i, n_j = model_sizes(ir)
    names = _ids(ir, "J", n_j)
    distance = _parameters(ir).get("facility_distance")
    if not isinstance(distance, list):
        return ""
    opened = [j for j in range(n_j) if _value(result, f"y[{j}]") > 0.5]
    if len(opened) < 2:
        return f"**{TABLE_TITLES['pairwise_distance']}**\n\n已开设设施少于 2 个。"
    rows = [
        [f"{names[j]} - {names[k]}", distance[j][k]]
        for index, j in enumerate(opened)
        for k in opened[index + 1 :]
    ]
    rows.sort(key=lambda row: row[1])
    return f"**{TABLE_TITLES['pairwise_distance']}**\n\n" + _table(["设施对", "距离"], rows)


def _objective_breakdown(ir: dict[str, Any], result: SolveResult) -> str:
    objective = ir.get("objective") or {}
    block_id = str(objective.get("block_id") or "")
    entry = load_block_catalog()["by_id"].get(block_id) or {}
    name = entry.get("name") or "库外目标"
    sense = str(objective.get("sense") or entry.get("sense") or "")
    sense = _SENSE_TEXT.get(sense, sense or "—")
    shown = (
        format_number(result.objective)
        if result.status == "Optimal" and result.objective is not None
        else "—"
    )
    return f"**{TABLE_TITLES['objective_breakdown']}**\n\n" + _table(
        ["目标", "方向", "目标值"], [[name, sense, shown]]
    )


# ---------------------------------------------------------------------------
# Scenario diff
# ---------------------------------------------------------------------------

_SCENARIO_STATUS_TEXT = {
    "Optimal": "最优",
    "Not Solved": "未求解",
    "Infeasible": "不可行",
    "Unbounded": "无界",
    "Undefined": "未定义",
}

_MAX_DIFF_NAMES = 8


def render_scenario_diff(
    base_ir: dict[str, Any],
    scen_ir: dict[str, Any],
    base_vars: dict[str, float],
    scen_vars: dict[str, float],
    *,
    base_objective: float | None,
    scen_objective: float | None,
    status: str,
) -> str:
    """Render the decision and objective changes of a scenario vs its baseline."""
    lines = ["**情景差异（相对基准）**", ""]
    if status != "Optimal":
        shown = _SCENARIO_STATUS_TEXT.get(status, status or "未求解")
        lines.append(f"状态：{shown}；无目标值，不计算差异。")
        return "\n".join(lines)

    lines.append(_objective_diff_line(base_ir, scen_ir, base_objective, scen_objective))
    lines.extend(_decision_diff_lines(base_ir, scen_ir, base_vars, scen_vars) or ["- 决策：无变化"])
    return "\n".join(lines)


def _objective_diff_line(
    base_ir: dict[str, Any],
    scen_ir: dict[str, Any],
    base_objective: float | None,
    scen_objective: float | None,
) -> str:
    base_objective_meta = base_ir.get("objective") or {}
    scen_objective_meta = scen_ir.get("objective") or {}
    base_key = (
        str(base_objective_meta.get("block_id") or ""),
        str(base_objective_meta.get("sense") or ""),
    )
    scen_key = (
        str(scen_objective_meta.get("block_id") or ""),
        str(scen_objective_meta.get("sense") or ""),
    )
    if base_key != scen_key:
        return "- 目标值：目标块不同，目标值不可直接比较"
    if base_objective is None or scen_objective is None:
        return "- 目标值：缺少基准或情景目标值，不计算差异"

    delta = float(scen_objective) - float(base_objective)
    detail = (
        f"{format_number(float(base_objective))} → "
        f"{format_number(float(scen_objective))}（{_signed_number(delta)}"
    )
    if base_objective:
        detail += f"，{_signed_percent(delta / float(base_objective) * 100)}"
    detail += "）"
    return f"- 目标值：{detail}"


def _decision_diff_lines(
    base_ir: dict[str, Any],
    scen_ir: dict[str, Any],
    base_vars: dict[str, float],
    scen_vars: dict[str, float],
) -> list[str]:
    lines: list[str] = []
    for name, entity_key, label, remove_word in (
        ("y", "J", "开设", "关闭"),
        ("x1", "I", "选中", "取消"),
        ("z", "I", "覆盖需求", "取消"),
    ):
        if not _has_family(base_vars, name) and not _has_family(scen_vars, name):
            continue
        base_set = _active_indices(_indexed_values(base_vars, name))
        scen_set = _active_indices(_indexed_values(scen_vars, name))
        if base_set == scen_set:
            continue
        n_i, n_j = model_sizes(scen_ir)
        size = n_j if entity_key == "J" else n_i
        labels = {
            index: _index_label(scen_ir, entity_key, index, size) for index in base_set | scen_set
        }
        lines.append(
            _set_diff_line(
                label,
                remove_word,
                base_set,
                scen_set,
                labels,
            )
        )

    assignment = _assignment_diff_line(scen_ir, base_vars, scen_vars)
    if assignment:
        lines.append(assignment)
    return lines


def _set_diff_line(
    label: str,
    remove_word: str,
    base_set: set[int],
    scen_set: set[int],
    labels: dict[int, str],
) -> str:
    changes: list[str] = []
    added = sorted(scen_set - base_set)
    removed = sorted(base_set - scen_set)
    if added:
        changes.append(f"新增 {_names_text([labels[index] for index in added])}")
    if removed:
        changes.append(f"{remove_word} {_names_text([labels[index] for index in removed])}")
    base_text = _names_text([labels[index] for index in sorted(base_set)])
    scen_text = _names_text([labels[index] for index in sorted(scen_set)])
    return f"- {label}：{'；'.join(changes)}（基准 {base_text} → 情景 {scen_text}）"


def _assignment_diff_line(
    ir: dict[str, Any],
    base_vars: dict[str, float],
    scen_vars: dict[str, float],
) -> str | None:
    if not _has_family(base_vars, "x2") and not _has_family(scen_vars, "x2"):
        return None
    base_assignments = _assignment_map(base_vars)
    scen_assignments = _assignment_map(scen_vars)
    changed = sorted(
        index
        for index in set(base_assignments) | set(scen_assignments)
        if base_assignments.get(index) != scen_assignments.get(index)
    )
    if not changed:
        return None
    n_i, _ = model_sizes(ir)
    names = [_index_label(ir, "I", index, n_i) for index in changed]
    return f"- 分配：{len(changed)} 个需求点改派（{_names_text(names)}）"


def _has_family(variables: dict[str, float], name: str) -> bool:
    prefix = f"{name}["
    return any(key.startswith(prefix) for key in variables)


def _indexed_values(variables: dict[str, float], name: str) -> dict[int, float]:
    prefix = f"{name}["
    values: dict[int, float] = {}
    for key, value in variables.items():
        if not key.startswith(prefix) or not key.endswith("]"):
            continue
        entry = key[len(prefix) : -1]
        if "," in entry:
            continue
        try:
            values[int(entry)] = float(value)
        except (TypeError, ValueError):
            continue
    return values


def _active_indices(values: dict[int, float]) -> set[int]:
    return {index for index, value in values.items() if value > 0.5}


def _assignment_map(variables: dict[str, float]) -> dict[int, int]:
    prefix = "x2["
    assignments: dict[int, int] = {}
    for key, value in variables.items():
        if not key.startswith(prefix) or not key.endswith("]"):
            continue
        entry = key[len(prefix) : -1]
        if "," not in entry:
            continue
        demand, facility = entry.split(",", 1)
        try:
            if float(value) > 0.5:
                assignments[int(demand)] = int(facility)
        except (TypeError, ValueError):
            continue
    return assignments


def _index_label(ir: dict[str, Any], key: str, index: int, size: int) -> str:
    names = _ids(ir, key, size)
    if 0 <= index < len(names):
        return names[index]
    return str(index + 1)


def _names_text(names: list[str]) -> str:
    if not names:
        return "无"
    if len(names) > _MAX_DIFF_NAMES:
        return "、".join(names[:_MAX_DIFF_NAMES]) + " 等"
    return "、".join(names)


def _signed_number(value: float) -> str:
    if value > 0:
        return "+" + format_number(value)
    if value < 0:
        return "−" + format_number(-value)
    return "0"


def _signed_percent(value: float) -> str:
    rounded = round(value, 1)
    if rounded > 0:
        return f"+{rounded:.1f}%"
    if rounded < 0:
        return f"−{abs(rounded):.1f}%"
    return "0.0%"


_TABLE_RENDERERS: dict[str, Callable[[dict[str, Any], SolveResult], str]] = {
    "opened_facilities": _opened_facilities,
    "assignments": _assignments,
    "coverage": _coverage,
    "facility_load": _facility_load,
    "selected_items": _selected_items,
    "pairwise_distance": _pairwise_distance,
    "objective_breakdown": _objective_breakdown,
}


__all__ = [
    "PROFILES",
    "TABLE_TITLES",
    "default_report_spec",
    "render_report",
    "render_scenario_diff",
    "resolve_report_profile",
]
