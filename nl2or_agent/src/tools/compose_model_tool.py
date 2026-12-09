"""LLM-authored what-if models: propose, validate, approve, apply.

This is the **reverse** path in the project's terminology:

    LLM -> model -> LLM

The LLM reads the problem and the retrieved library, then writes a structured
``WhatIfModelProposal``: which constraint blocks to add/remove, which objective
to switch to, and which parameters/data to change.  Software validates the
proposal and, only after human approval, materializes it as a ``patch_*``
(data-only) or ``model_*`` (structural) artifact and solves it.

A patch changes data/parameters only; it is **not** a model modification.
Structural changes (constraint blocks, objective) are model modifications and
must pass ``validate_problem_ir``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from hamlet.core.tools import Tool

from core.block_model import constraint_block_ids, prepare_overrides
from core.model_assembly import compose_and_validate
from core.ir_validate import validate_problem_ir
from core.problem_ir import ProblemIR, fingerprint
from core.proposals import END_TO_END, ProposalStore, require_approved
from core.validation import validate_scenario
from utils.artifact_store import ArtifactError, ArtifactStore
from utils.session import get_session

from .solve_ir_tool import SolveIrTool


def _load(value: Any, default: Any) -> Any:
    if value is None or value == "":
        return default
    if isinstance(value, (dict, list)):
        return value
    return json.loads(value)


def _json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2)


def _safe_name(value: str) -> str:
    import re

    cleaned = re.sub(r"[^0-9A-Za-z_\-\u4e00-\u9fff]+", "_", value).strip("_")
    return cleaned or "generated_what_if"


def _objective_id(ir: dict[str, Any]) -> str:
    return str((ir.get("objective") or {}).get("block_id") or "")


class ComposeModelTool(Tool):
    """Propose/apply an LLM-authored what-if model."""

    name = "compose_model"
    description = (
        "Reverse what-if path: the LLM authors a what-if model. Without proposal_id, "
        "it validates a structured proposal (constraints/objective/parameters) and "
        "returns a pending proposal; nothing is written. After the user approves, call "
        "again with proposal_id and apply=True to create a patch (data_only) or a "
        "composed model (structural) and solve it. Use change_type='data_only' for "
        "parameter/data covers (patch, not a model modification) and 'structural' when "
        "constraint blocks or the objective change. Only library blocks are legal."
    )
    inputs = {
        "base_model_id": {
            "type": "string",
            "nullable": True,
            "description": "Base model/patch artifact id; required when proposing.",
        },
        "intent": {
            "type": "string",
            "nullable": True,
            "description": "User-facing intent of this what-if model.",
        },
        "change_type": {
            "type": "string",
            "nullable": True,
            "description": "data_only | structural; inferred when omitted.",
        },
        "parameters_json": {
            "type": "string",
            "nullable": True,
            "description": "Object of parameter/data changes (patch overrides or structural data).",
        },
        "add_blocks_json": {
            "type": "string",
            "nullable": True,
            "description": "Constraint block ids to add (structural only).",
        },
        "remove_blocks_json": {
            "type": "string",
            "nullable": True,
            "description": "Constraint block ids to remove (structural only).",
        },
        "objective_block": {
            "type": "string",
            "nullable": True,
            "description": "Objective block id to switch to (structural only).",
        },
        "rationale": {
            "type": "string",
            "nullable": True,
            "description": "Why this change follows from the problem text.",
        },
        "expected_effect": {
            "type": "string",
            "nullable": True,
            "description": "Expected impact on objective/feasibility/decisions.",
        },
        "comparability": {
            "type": "string",
            "nullable": True,
            "description": "Whether the result is comparable with the baseline and why.",
        },
        "name": {
            "type": "string",
            "nullable": True,
            "description": "Logical name for the patch/model when applied.",
        },
        "proposal_id": {
            "type": "string",
            "nullable": True,
            "description": "Approved proposal to apply (requires apply=True).",
        },
        "apply": {
            "type": "boolean",
            "nullable": True,
            "description": "Apply the approved proposal; without this, only propose.",
        },
        "promote": {
            "type": "boolean",
            "nullable": True,
            "description": "After applying a structural model, create a pending library-promotion proposal.",
        },
    }
    output_type = "string"

    def __init__(self, workspace_dir: str | Path | None = None) -> None:
        super().__init__()
        self._workspace: Path | None = Path(workspace_dir) if workspace_dir else None

    def forward(
        self,
        base_model_id: str | None = None,
        intent: str | None = None,
        change_type: str | None = None,
        parameters_json: str | None = None,
        add_blocks_json: str | None = None,
        remove_blocks_json: str | None = None,
        objective_block: str | None = None,
        rationale: str | None = None,
        expected_effect: str | None = None,
        comparability: str | None = None,
        name: str | None = None,
        proposal_id: str | None = None,
        apply: bool | None = False,
        promote: bool | None = False,
    ) -> str:
        try:
            if apply:
                return self._apply(proposal_id, name, promote=bool(promote))
            return self._propose(
                base_model_id=base_model_id,
                intent=intent,
                change_type=change_type,
                parameters=_load(parameters_json, {}),
                add_blocks=_load(add_blocks_json, []),
                remove_blocks=_load(remove_blocks_json, []),
                objective_block=objective_block,
                rationale=rationale,
                expected_effect=expected_effect,
                comparability=comparability,
                name=name,
            )
        except (ArtifactError, ValueError, json.JSONDecodeError, FileNotFoundError) as exc:
            return _json({"ok": False, "error": str(exc)})

    # ------------------------------------------------------------------
    # Propose
    # ------------------------------------------------------------------

    def _propose(
        self,
        *,
        base_model_id: str | None,
        intent: str | None,
        change_type: str | None,
        parameters: dict[str, Any],
        add_blocks: list[str],
        remove_blocks: list[str],
        objective_block: str | None,
        rationale: str | None,
        expected_effect: str | None,
        comparability: str | None,
        name: str | None,
    ) -> str:
        if not base_model_id:
            raise ValueError("compose_model 提议阶段需要 base_model_id")
        store = ArtifactStore(self._root())
        base = store.load_model_artifact(base_model_id)
        base_ir = store.effective_ir(base)

        structural = bool(add_blocks or remove_blocks or objective_block)
        declared = str(change_type or "").strip()
        if declared and declared not in {"data_only", "structural"}:
            raise ValueError("change_type 必须是 data_only 或 structural")
        if declared == "data_only" and structural:
            raise ValueError("data_only 不允许增删块或换目标；请用 structural")
        if declared == "structural" and not structural:
            raise ValueError("structural 变更需要至少一个块/目标变化")
        actual_type = "structural" if structural else "data_only"

        changes = {
            "parameters": parameters,
            "add_blocks": add_blocks,
            "remove_blocks": remove_blocks,
            "objective_block": objective_block,
        }
        if actual_type == "data_only":
            validation = self._validate_data_only(base_ir, parameters)
        else:
            validation = self._validate_structural(
                base_ir,
                add_blocks=add_blocks,
                remove_blocks=remove_blocks,
                objective_block=objective_block,
                parameters=parameters,
            )
        if not validation["valid"]:
            return _json(
                {
                    "ok": False,
                    "change_type": actual_type,
                    "base": {"artifact_id": base.artifact_id, "name": base.name},
                    "validation": validation,
                }
            )

        proposal = ProposalStore(self._root()).create(
            kind="model_generation",
            summary=intent or f"{actual_type} what-if：{name or 'generated'}",
            payload={
                "base_model_id": base.artifact_id,
                "base_fingerprint": fingerprint(base_ir),
                "change_type": actual_type,
                "changes": changes,
                "intent": intent or "",
                "rationale": rationale or "",
                "expected_effect": expected_effect or "",
                "comparability": comparability or "",
                "name": name or "",
                "validation": validation,
            },
            base_model_id=base.artifact_id,
            validation=validation,
        )
        return _json(
            {
                "ok": True,
                "proposal_id": proposal.proposal_id,
                "status": proposal.status,
                "change_type": actual_type,
                "base": {"artifact_id": base.artifact_id, "name": base.name},
                "preview": validation.get("preview"),
                "validation": validation,
                "next": (
                    "把 proposal_id、变更预览和理由展示给用户；用户批准后调用 "
                    "review_proposal(decision='approved')，再调用 "
                    "compose_model(proposal_id=..., apply=True)。"
                ),
            }
        )

    def _validate_data_only(
        self, base_ir: dict[str, Any], parameters: dict[str, Any]
    ) -> dict[str, Any]:
        if not parameters:
            raise ValueError("data_only 至少需要一个参数/数据变更")
        overrides = prepare_overrides(base_ir, parameters)
        candidate = ProblemIR(base_ir).with_overrides(overrides).data
        report = validate_problem_ir(candidate)
        scenario = validate_scenario(
            base_ir, report.get("normalized_ir") or {}, kind="parameter_patch", overrides=overrides
        )
        issues = scenario["issues"] + [
            {"level": "error", "code": "V-IR", "message": message, "evidence": {}}
            for message in report.get("errors") or []
        ]
        valid = report["valid"] and scenario["valid"]
        return {
            "valid": valid,
            "change_type": "data_only",
            "errors": report.get("errors") or [],
            "warnings": report.get("warnings") or [],
            "issues": issues,
            "preview": self._preview(
                base_ir, report.get("normalized_ir") or {}, actual_type="data_only"
            ),
        }

    def _validate_structural(
        self,
        base_ir: dict[str, Any],
        *,
        add_blocks: list[str],
        remove_blocks: list[str],
        objective_block: str | None,
        parameters: dict[str, Any],
    ) -> dict[str, Any]:
        report = compose_and_validate(
            base_ir,
            add_blocks=add_blocks,
            remove_blocks=remove_blocks,
            objective_block=objective_block,
            parameters=parameters,
        )
        scenario = validate_scenario(base_ir, report.get("normalized_ir") or {}, kind="structural")
        issues = scenario["issues"] + [
            {"level": "error", "code": "V-IR", "message": message, "evidence": {}}
            for message in report.get("errors") or []
        ]
        valid = bool(report["valid"]) and scenario["valid"]
        return {
            "valid": valid,
            "change_type": "structural",
            "errors": report.get("errors") or [],
            "warnings": report.get("warnings") or [],
            "issues": issues,
            "preview": self._preview(
                base_ir, report.get("normalized_ir") or {}, actual_type="structural"
            ),
        }

    @staticmethod
    def _preview(
        base_ir: dict[str, Any], candidate_ir: dict[str, Any], *, actual_type: str
    ) -> dict[str, Any]:
        base_blocks = constraint_block_ids(base_ir)
        candidate_blocks = constraint_block_ids(candidate_ir)
        base_objective = _objective_id(base_ir)
        candidate_objective = _objective_id(candidate_ir)
        base_params = set(ProblemIR(base_ir).parameters)
        candidate_params = set(ProblemIR(candidate_ir).parameters)
        return {
            "change_type": actual_type,
            "blocks_added": [b for b in candidate_blocks if b not in base_blocks],
            "blocks_removed": [b for b in base_blocks if b not in candidate_blocks],
            "objective": {
                "from": base_objective,
                "to": candidate_objective,
                "changed": base_objective != candidate_objective,
            },
            "parameters_changed": sorted(candidate_params - base_params),
            "fingerprint_changed": fingerprint(base_ir) != fingerprint(candidate_ir),
            "model_modified": actual_type == "structural",
        }

    # ------------------------------------------------------------------
    # Apply
    # ------------------------------------------------------------------

    def _apply(self, proposal_id: str | None, name: str | None, *, promote: bool) -> str:
        if not proposal_id:
            raise ValueError("apply=True 需要 proposal_id")
        store = ArtifactStore(self._root())
        proposal = require_approved(
            self._root(),
            proposal_id,
            allow_pending=store.get_approval_policy() == END_TO_END,
        )
        if proposal.kind != "model_generation":
            raise ValueError(f"方案 {proposal_id} 不是 LLM 生成模型方案")

        payload = proposal.payload
        base_id = str(payload.get("base_model_id") or "")
        base = store.load_model_artifact(base_id)
        base_ir = store.effective_ir(base)
        if payload.get("base_fingerprint") and payload["base_fingerprint"] != fingerprint(base_ir):
            raise ValueError("基准模型在方案批准后发生变化；请重新生成提案")

        change_type = str(payload.get("change_type") or "")
        changes = dict(payload.get("changes") or {})
        logical_name = _safe_name(name or str(payload.get("name") or "generated_what_if"))
        solver = SolveIrTool(workspace_dir=self._root())

        if change_type == "data_only":
            patch = store.save_model_patch(
                base.artifact_id,
                dict(changes.get("parameters") or {}),
                name=logical_name,
                revise=True,
                source={"type": "llm_what_if", "authoring": "llm_semantic"},
            )
            artifact_id = patch.artifact_id
            artifact_kind = "patch"
        else:
            report = compose_and_validate(
                base_ir,
                add_blocks=changes.get("add_blocks"),
                remove_blocks=changes.get("remove_blocks"),
                objective_block=changes.get("objective_block"),
                parameters=changes.get("parameters") or {},
            )
            if not report["valid"]:
                raise ValueError("提案应用时校验失败：" + "；".join(report["errors"]))
            artifact = store.save_model_artifact(
                report,
                name=logical_name,
                kind="composed",
                revise=True,
                source={
                    "type": "llm_what_if",
                    "authoring": "llm_semantic",
                    "base_model_id": base.artifact_id,
                    "intent": payload.get("intent") or "",
                    "rationale": payload.get("rationale") or "",
                },
            )
            artifact_id = artifact.artifact_id
            artifact_kind = "model"

        output = solver.forward(model_artifact_id=artifact_id, name=logical_name)
        ProposalStore(self._root()).mark_applied(
            proposal_id,
            artifact_id=artifact_id,
            allow_pending=store.get_approval_policy() == END_TO_END,
        )
        result: dict[str, Any] = {
            "ok": True,
            "proposal_id": proposal_id,
            "change_type": change_type,
            "artifact_id": artifact_id,
            "artifact_kind": artifact_kind,
            "model_modified": change_type == "structural",
            "solve_output": output,
        }
        if promote and change_type == "structural":
            promotion = ProposalStore(self._root()).create(
                kind="library_promotion",
                summary=f"模型库晋升候选：{logical_name}",
                payload={
                    "base_model_id": base.artifact_id,
                    "changes": changes,
                    "name": logical_name,
                    "validation": payload.get("validation") or {},
                },
                base_model_id=base.artifact_id,
                validation=payload.get("validation") or {},
            )
            result["promotion_proposal_id"] = promotion.proposal_id
        return _json(result)

    def _root(self) -> Path:
        return self._workspace if self._workspace is not None else get_session().workspace


__all__ = ["ComposeModelTool"]
