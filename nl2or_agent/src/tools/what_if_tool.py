"""Forward what-if tool: software-authored scenarios from fixed patterns.

``what_if`` is one tool with explicit actions:

- ``plan_forward`` — build a bounded, pattern-derived scenario plan and write a
  pending proposal (no solving);
- ``run_forward`` — execute an approved plan through the existing patch/solve
  artifacts;
- ``list_proposals`` — show pending/approved proposals.

This is the **forward** path: software composes what-if models from fixed
patterns, then the LLM reads/explains the results.  LLM-authored what-if models
(the reverse path) live in ``compose_model``.

The existing ``create_model_patch`` + ``solve_ir`` interface remains the
low-level API and is what ``run_forward`` uses internally.  A patch changes
data/parameters only; it is not a model modification.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from hamlet.core.tools import Tool

from core.block_model import prepare_overrides
from core.ir_validate import validate_problem_ir
from core.problem_ir import ProblemIR, fingerprint
from core.proposals import END_TO_END, ProposalStore, require_approved
from core.validation import validate_scenario
from core.what_if_plan import check_assertions, plan_forward, render_plan
from utils.artifact_store import ArtifactError, ArtifactStore
from utils.session import get_session

from .solve_ir_tool import SolveIrTool

_STATUS_LINE = re.compile(r"状态：([^\n]+)")
_OBJECTIVE_LINE = re.compile(r"\[RESULT\] Objective:\s*(-?\d+(?:\.\d+)?)")
_ARTIFACT_LINE = re.compile(r"求解 artifact：(solve_[0-9a-f]+)")
_SAFE_NAME = re.compile(r"[^0-9A-Za-z_\-\u4e00-\u9fff]+")


def _safe_name(value: str) -> str:
    cleaned = _SAFE_NAME.sub("_", value).strip("_")
    return cleaned or "scenario"


def _load(value: Any, default: Any) -> Any:
    if value is None or value == "":
        return default
    if isinstance(value, (dict, list)):
        return value
    return json.loads(value)


def _status_from_text(text: str) -> str:
    match = _STATUS_LINE.search(text)
    if not match:
        return "Unknown"
    label = match.group(1).strip()
    return {
        "最优": "Optimal",
        "不可行": "Infeasible",
        "无界": "Unbounded",
        "未求解": "Not Solved",
        "未定义": "Undefined",
    }.get(label, label)


def _objective_from_text(text: str) -> float | None:
    match = _OBJECTIVE_LINE.search(text)
    return float(match.group(1)) if match else None


def _artifact_from_text(text: str) -> str | None:
    match = _ARTIFACT_LINE.search(text)
    return match.group(1) if match else None


def _json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2)


class WhatIfTool(Tool):
    """Plan/run forward (software-authored) what-if scenarios."""

    name = "what_if"
    description = (
        "Forward what-if analysis on a model artifact: software composes scenarios from "
        "fixed patterns, then the LLM explains them. action=plan_forward builds a bounded "
        "plan (p, capacity, budget, distance limit, demand, fixed cost; structural patterns "
        "when their data exists) and returns a pending proposal; the user must approve it "
        "before run_forward executes it. action=run_forward executes the approved plan via "
        "patch/solve artifacts and returns a comparison table plus direction assertions. "
        "A patch changes data/parameters only; it is not a model modification. For an "
        "LLM-authored what-if model (constraints, objective or data), use compose_model."
    )
    inputs = {
        "action": {
            "type": "string",
            "description": "plan_forward | run_forward | list_proposals",
        },
        "base_model_id": {
            "type": "string",
            "nullable": True,
            "description": "Model/patch artifact id; omit for the session baseline.",
        },
        "profile": {
            "type": "string",
            "nullable": True,
            "description": "standard (fixed patterns) or custom (use scenarios_json).",
        },
        "scenarios_json": {
            "type": "string",
            "nullable": True,
            "description": "Custom list of {id,label,kind,overrides|ir} scenario specs.",
        },
        "max_scenarios": {
            "type": "integer",
            "nullable": True,
            "description": "Maximum number of standard scenarios (default 8).",
        },
        "proposal_id": {
            "type": "string",
            "nullable": True,
            "description": "Proposal to execute (must be approved).",
        },
        "name": {
            "type": "string",
            "nullable": True,
            "description": "Optional scenario name prefix.",
        },
    }
    output_type = "string"

    def __init__(self, workspace_dir: str | Path | None = None) -> None:
        super().__init__()
        self._workspace: Path | None = Path(workspace_dir) if workspace_dir else None

    # ------------------------------------------------------------------
    # Dispatch
    # ------------------------------------------------------------------

    def forward(
        self,
        action: str,
        base_model_id: str | None = None,
        profile: str | None = "standard",
        scenarios_json: str | None = None,
        max_scenarios: int | None = 8,
        proposal_id: str | None = None,
        name: str | None = None,
    ) -> str:
        try:
            action = str(action or "").strip()
            if action == "plan_forward":
                return self._plan_forward(
                    base_model_id, profile or "standard", scenarios_json, max_scenarios or 8
                )
            if action == "run_forward":
                return self._run_forward(proposal_id, name)
            if action == "list_proposals":
                return self._list_proposals()
            return _json({"ok": False, "error": f"未知 action：{action}"})
        except (ArtifactError, ValueError, FileNotFoundError) as exc:
            return _json({"ok": False, "error": str(exc)})

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _root(self) -> Path:
        return self._workspace if self._workspace is not None else get_session().workspace

    def _store(self) -> ArtifactStore:
        return ArtifactStore(self._root())

    def _base(self, base_model_id: str | None):
        store = self._store()
        if base_model_id:
            artifact = store.load_model_artifact(base_model_id)
        else:
            artifact = store.get_baseline_model()
            if artifact is None:
                raise ValueError(
                    "会话没有 baseline 模型；请先 validate_problem_ir 或指定 base_model_id"
                )
        return artifact, store.effective_ir(artifact)

    def _summary(self, base) -> dict[str, Any]:
        return {
            "artifact_id": base.artifact_id,
            "name": base.name,
            "fingerprint": base.fingerprint,
        }

    # ------------------------------------------------------------------
    # Forward
    # ------------------------------------------------------------------

    def _plan_forward(
        self,
        base_model_id: str | None,
        profile: str,
        scenarios_json: str | None,
        max_scenarios: int,
    ) -> str:
        base, base_ir = self._base(base_model_id)
        custom = _load(scenarios_json, None)
        if custom is not None:
            specs = list(custom)
            profile = "custom"
        else:
            specs = plan_forward(base_ir, profile=profile, max_scenarios=max_scenarios)

        issues: list[dict[str, Any]] = []
        for spec in specs:
            kind = str(spec.get("kind") or "parameter")
            if kind == "parameter":
                try:
                    overrides = prepare_overrides(base_ir, spec.get("overrides") or {})
                except ValueError as exc:
                    issues.append(
                        {
                            "level": "error",
                            "code": "V-SCEN-OVERRIDE",
                            "message": f"{spec.get('id')}: {exc}",
                        }
                    )
                    continue
                candidate = ProblemIR(base_ir).with_overrides(overrides).data
                report = validate_scenario(
                    base_ir, candidate, kind="parameter_patch", overrides=overrides
                )
                issues.extend(report["issues"])
            elif kind == "structural":
                report = validate_problem_ir(spec.get("ir") or {})
                if not report["valid"]:
                    issues.append(
                        {
                            "level": "error",
                            "code": "V-SCEN-STRUCTURAL",
                            "message": f"{spec.get('id')}: " + "；".join(report["errors"]),
                        }
                    )
            else:
                issues.append(
                    {
                        "level": "error",
                        "code": "V-SCEN-KIND",
                        "message": f"未知情景类型 {kind}",
                    }
                )
        blocking = [issue for issue in issues if issue["level"] == "error"]
        if blocking:
            return _json({"ok": False, "errors": blocking})

        proposal = ProposalStore(self._root()).create(
            kind="forward_what_if",
            summary=f"正向 What-if：{len(specs)} 个情景（{base.name}）",
            payload={
                "profile": profile,
                "base_model_id": base.artifact_id,
                "base_fingerprint": fingerprint(base_ir),
                "specs": specs,
            },
            base_model_id=base.artifact_id,
            validation={"valid": True, "issues": issues},
        )
        return _json(
            {
                "ok": True,
                "proposal_id": proposal.proposal_id,
                "status": proposal.status,
                "base": self._summary(base),
                "plan": render_plan(specs, base_label=base.name),
                "issues": issues,
                "next": (
                    "把计划和 proposal_id 展示给用户；用户批准后调用 "
                    "review_proposal(decision='approved')，再调用 "
                    "what_if(action='run_forward', proposal_id=...)。"
                ),
            }
        )

    def _run_forward(self, proposal_id: str | None, name: str | None) -> str:
        if not proposal_id:
            raise ValueError("run_forward 需要 proposal_id")
        store = self._store()
        proposal = require_approved(
            self._root(),
            proposal_id,
            allow_pending=store.get_approval_policy() == END_TO_END,
        )
        if proposal.kind != "forward_what_if":
            raise ValueError(f"方案 {proposal_id} 不是正向 What-if 方案")
        base_id = str(proposal.payload.get("base_model_id") or "")
        base, base_ir = self._base(base_id)
        if proposal.payload.get("base_fingerprint") and (
            proposal.payload["base_fingerprint"] != fingerprint(base_ir)
        ):
            raise ValueError("基准模型在方案批准后发生变化；请重新生成计划")

        solver = SolveIrTool(workspace_dir=self._root())
        baseline_solve = store.latest_solve_for_model(base.artifact_id)
        baseline_output = ""
        if baseline_solve is None:
            baseline_output = solver.forward(model_artifact_id=base.artifact_id, name="baseline")
            baseline_solve = store.latest_solve_for_model(base.artifact_id)
        baseline_objective = (
            baseline_solve.objective if baseline_solve else _objective_from_text(baseline_output)
        )
        baseline_status = (
            baseline_solve.status if baseline_solve else _status_from_text(baseline_output)
        )

        rows: list[dict[str, Any]] = []
        for spec in proposal.payload.get("specs") or []:
            spec_id = str(spec.get("id") or "scenario")
            spec_name = _safe_name(f"{name or 'wf'}_{spec_id}" if name else spec_id)
            kind = str(spec.get("kind") or "parameter")
            if kind == "parameter":
                patch = store.save_model_patch(
                    base.artifact_id,
                    dict(spec.get("overrides") or {}),
                    name=spec_name,
                    revise=True,
                    source={"type": "what_if_forward", "authoring": "software_pattern"},
                )
                model_id = patch.artifact_id
            else:
                report = validate_problem_ir(spec.get("ir") or {})
                if not report["valid"]:
                    rows.append(
                        {
                            "id": spec_id,
                            "label": spec.get("label") or spec_id,
                            "status": "Invalid",
                            "objective": None,
                            "error": "；".join(report["errors"]),
                        }
                    )
                    continue
                artifact = store.save_model_artifact(
                    report,
                    name=spec_name,
                    kind="scenario",
                    revise=True,
                    source={
                        "type": "what_if_structural",
                        "authoring": "software_pattern",
                        "base_model_id": base.artifact_id,
                        "pattern": spec.get("pattern") or spec_id,
                    },
                )
                model_id = artifact.artifact_id
            output = solver.forward(model_artifact_id=model_id, name=spec_name)
            objective = _objective_from_text(output)
            status = _status_from_text(output)
            solve_id = _artifact_from_text(output)
            row = {
                "id": spec_id,
                "label": spec.get("label") or spec_id,
                "kind": kind,
                "pattern": spec.get("pattern") or spec_id,
                "overrides": spec.get("overrides") or {},
                "axis": spec.get("axis"),
                "axis_value": spec.get("axis_value"),
                "assertion_direction": (spec.get("assertion") or {}).get("direction"),
                "status": status,
                "objective": objective,
                "delta": (
                    round(objective - baseline_objective, 10)
                    if objective is not None and baseline_objective is not None
                    else None
                ),
                "model_artifact_id": model_id,
                "solve_artifact_id": solve_id,
            }
            rows.append(row)

        issues = check_assertions(rows)
        table = self._render_table(base, baseline_objective, baseline_status, rows, issues)
        applied_artifact = next(
            (row["solve_artifact_id"] for row in rows if row.get("solve_artifact_id")),
            None,
        )
        if applied_artifact:
            ProposalStore(self._root()).mark_applied(
                proposal_id,
                artifact_id=applied_artifact,
                allow_pending=store.get_approval_policy() == END_TO_END,
            )
        return _json(
            {
                "ok": True,
                "proposal_id": proposal_id,
                "base": self._summary(base),
                "baseline": {"status": baseline_status, "objective": baseline_objective},
                "rows": rows,
                "issues": issues,
                "table": table,
            }
        )

    @staticmethod
    def _render_table(
        base,
        baseline_objective: float | None,
        baseline_status: str,
        rows: list[dict[str, Any]],
        issues: list[dict[str, Any]],
    ) -> str:
        lines = [
            f"### 正向 What-if 结果（基准：{base.name}，{baseline_status}，"
            f"目标值 {baseline_objective}）",
            "",
            "| 情景 | 状态 | 目标值 | 与基准差 | 变化 |",
            "|---|---|---|---|---|",
        ]
        lines.append(
            f"| 基准 | {baseline_status} | {baseline_objective if baseline_objective is not None else '—'} | — | — |"
        )
        for row in rows:
            changes = ", ".join(f"{key}" for key in (row.get("overrides") or {})) or (
                "结构变化" if row.get("kind") == "structural" else "—"
            )
            delta = row.get("delta")
            delta_text = f"{delta:+g}" if isinstance(delta, (int, float)) else "—"
            objective = row.get("objective")
            lines.append(
                f"| {row.get('label')} | {row.get('status')} | "
                f"{objective if objective is not None else '—'} | {delta_text} | {changes} |"
            )
        if issues:
            lines.extend(["", "**方向断言提示**", ""])
            for issue in issues:
                lines.append(f"- {issue.get('message')}")
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # Proposals
    # ------------------------------------------------------------------

    def _list_proposals(self) -> str:
        proposals = ProposalStore(self._root()).list()
        return _json(
            {
                "ok": True,
                "proposals": [
                    {
                        "proposal_id": item.proposal_id,
                        "kind": item.kind,
                        "status": item.status,
                        "summary": item.summary,
                        "created_at": item.created_at,
                    }
                    for item in proposals
                ],
            }
        )


__all__ = ["WhatIfTool"]
