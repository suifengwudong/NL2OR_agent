"""Forward/reverse paths, proposals, composition and context audit."""

from __future__ import annotations

import json

from benchmarks.run_benchmark import _load_cases
from benchmarks.context_audit import audit_prompt, audit_retrieval
from core.ir_validate import validate_problem_ir
from core.library_audit import candidate_compositions, richness_report
from core.proposals import ProposalStore
from core.what_if_plan import check_assertions, pattern_catalog, plan_forward
from tools import ComposeModelTool, ReviewProposalTool, SolveIrTool, WhatIfTool
from utils.artifact_store import ArtifactStore


def _ir(case_id: str) -> dict:
    case = next(c for c in _load_cases() if c["id"] == case_id)
    return validate_problem_ir(dict(case["input_ir"]))["normalized_ir"]


def _baseline(tmp_path, case_id: str):
    report = validate_problem_ir(_ir(case_id))
    store = ArtifactStore(tmp_path)
    base = store.save_model_artifact(report, name="baseline", kind="baseline")
    SolveIrTool(workspace_dir=tmp_path).forward(model_artifact_id=base.artifact_id, name="baseline")
    return store, base


# ---------------------------------------------------------------------------
# Forward: software-authored patterns
# ---------------------------------------------------------------------------


def test_forward_pattern_catalog_has_data_and_structural_entries():
    patterns = pattern_catalog()
    kinds = {item["kind"] for item in patterns}

    assert "data" in kinds and "structural" in kinds
    assert any(item["id"] == "p_sweep" for item in patterns)


def test_standard_plan_is_bounded_and_pattern_tagged():
    ir = _ir("p_median_community")
    specs = plan_forward(ir, max_scenarios=8)

    assert specs
    assert len(specs) <= 8
    assert all(spec.get("pattern") for spec in specs)
    data = [spec for spec in specs if spec["kind"] == "parameter"]
    assert data and all(spec["overrides"] for spec in data)
    assert any("p" in spec["overrides"] for spec in data)


def test_standard_plan_can_add_a_structural_pattern():
    import copy

    ir = copy.deepcopy(_ir("p_median_community"))
    ir["parameters"]["facility_capacity"] = [100] * ir["entities"]["J"]["size"]

    specs = plan_forward(ir, max_scenarios=8)

    structural = [spec for spec in specs if spec["kind"] == "structural"]
    assert any(spec["id"] == "add_capacity_block" for spec in structural)
    assert all("ir" in spec for spec in structural)


def test_direction_assertion_flags_a_violation():
    issues = check_assertions(
        [
            {
                "axis": "p",
                "axis_value": 1,
                "status": "Optimal",
                "objective": 10,
                "label": "p=1",
                "assertion_direction": "nonincreasing",
            },
            {
                "axis": "p",
                "axis_value": 2,
                "status": "Optimal",
                "objective": 12,
                "label": "p=2",
                "assertion_direction": "nonincreasing",
            },
        ]
    )

    assert issues and issues[0]["code"] == "V-WHATIF-DIRECTION"


def test_forward_proposal_requires_approval_then_runs(tmp_path):
    store, base = _baseline(tmp_path, "p_median_community")
    tool = WhatIfTool(workspace_dir=tmp_path)

    planned = json.loads(
        tool.forward(action="plan_forward", base_model_id=base.artifact_id, max_scenarios=4)
    )
    assert planned["ok"] and planned["status"] == "pending"
    proposal_id = planned["proposal_id"]

    blocked = json.loads(tool.forward(action="run_forward", proposal_id=proposal_id))
    assert not blocked["ok"]

    ReviewProposalTool(workspace_dir=tmp_path).forward(proposal_id, "approved")
    result = json.loads(tool.forward(action="run_forward", proposal_id=proposal_id))

    assert result["ok"], result
    assert "基准" in result["table"]
    assert len(result["rows"]) == 4
    assert all(row["status"] in {"Optimal", "Infeasible"} for row in result["rows"])
    assert ProposalStore(tmp_path).load(proposal_id).status == "applied"


def test_automatic_policy_allows_a_pending_forward_proposal(tmp_path):
    store, base = _baseline(tmp_path, "p_median_community")
    store.set_approval_policy("end_to_end")
    tool = WhatIfTool(workspace_dir=tmp_path)

    planned = json.loads(
        tool.forward(action="plan_forward", base_model_id=base.artifact_id, max_scenarios=2)
    )
    result = json.loads(tool.forward(action="run_forward", proposal_id=planned["proposal_id"]))

    assert result["ok"], result
    assert len(result["rows"]) == 2


# ---------------------------------------------------------------------------
# Reverse: LLM-authored what-if model, proposal-first
# ---------------------------------------------------------------------------


def test_data_only_proposal_is_a_patch_not_a_model_modification(tmp_path):
    store, base = _baseline(tmp_path, "p_median_community")
    tool = ComposeModelTool(workspace_dir=tmp_path)

    proposed = json.loads(
        tool.forward(
            base_model_id=base.artifact_id,
            change_type="data_only",
            parameters_json={"p": 2},
            intent="p 降到 2",
            rationale="用户想看少开一个设施的代价",
            name="llm_p2",
        )
    )
    assert proposed["ok"], proposed
    assert proposed["change_type"] == "data_only"
    assert proposed["preview"]["model_modified"] is False
    proposal_id = proposed["proposal_id"]

    blocked = json.loads(tool.forward(proposal_id=proposal_id, apply=True))
    assert not blocked["ok"]

    ReviewProposalTool(workspace_dir=tmp_path).forward(proposal_id, "approved")
    applied = json.loads(tool.forward(proposal_id=proposal_id, apply=True))

    assert applied["ok"], applied
    assert applied["artifact_kind"] == "patch"
    assert applied["model_modified"] is False
    assert "Objective:" in applied["solve_output"]
    assert store.load_model_artifact(applied["artifact_id"]).is_patch


def test_structural_proposal_requires_approval_and_modifies_the_model(tmp_path):
    store, base = _baseline(tmp_path, "p_median_community")
    tool = ComposeModelTool(workspace_dir=tmp_path)

    proposed = json.loads(
        tool.forward(
            base_model_id=base.artifact_id,
            change_type="structural",
            add_blocks_json=["facility_capacity"],
            parameters_json={"facility_capacity": [100, 100, 100, 100, 100]},
            intent="加入容量约束",
            rationale="题面设施有容量上限",
            expected_effect="可能抬高总距离或不可行",
            name="llm_capacity",
        )
    )
    assert proposed["ok"], proposed
    assert proposed["change_type"] == "structural"
    assert proposed["preview"]["model_modified"] is True
    assert "facility_capacity" in proposed["preview"]["blocks_added"]
    proposal_id = proposed["proposal_id"]

    blocked = json.loads(tool.forward(proposal_id=proposal_id, apply=True))
    assert not blocked["ok"]

    ReviewProposalTool(workspace_dir=tmp_path).forward(proposal_id, "approved")
    applied = json.loads(tool.forward(proposal_id=proposal_id, apply=True))

    assert applied["ok"], applied
    assert applied["artifact_kind"] == "model"
    assert applied["model_modified"] is True
    model = store.load_model_artifact(applied["artifact_id"])
    assert not model.is_patch
    assert any(
        item["block_id"] == "facility_capacity"
        for item in model.report["normalized_ir"]["constraint_blocks"]
    )


def test_data_only_must_not_change_blocks(tmp_path):
    store, base = _baseline(tmp_path, "p_median_community")
    result = json.loads(
        ComposeModelTool(workspace_dir=tmp_path).forward(
            base_model_id=base.artifact_id,
            change_type="data_only",
            parameters_json={"p": 2},
            add_blocks_json=["facility_capacity"],
        )
    )

    assert not result["ok"]
    assert "data_only" in result["error"]


def test_rejected_proposal_cannot_be_applied(tmp_path):
    store, base = _baseline(tmp_path, "p_median_community")
    tool = ComposeModelTool(workspace_dir=tmp_path)
    proposed = json.loads(
        tool.forward(
            base_model_id=base.artifact_id,
            change_type="data_only",
            parameters_json={"p": 2},
            name="llm_reject",
        )
    )
    ReviewProposalTool(workspace_dir=tmp_path).forward(proposed["proposal_id"], "rejected")

    applied = json.loads(tool.forward(proposal_id=proposed["proposal_id"], apply=True))

    assert not applied["ok"]


def test_structural_promotion_is_a_pending_library_proposal(tmp_path):
    store, base = _baseline(tmp_path, "p_median_community")
    tool = ComposeModelTool(workspace_dir=tmp_path)
    proposed = json.loads(
        tool.forward(
            base_model_id=base.artifact_id,
            change_type="structural",
            add_blocks_json=["facility_capacity"],
            parameters_json={"facility_capacity": [100, 100, 100, 100, 100]},
            name="llm_promote",
        )
    )
    ReviewProposalTool(workspace_dir=tmp_path).forward(proposed["proposal_id"], "approved")
    applied = json.loads(
        tool.forward(proposal_id=proposed["proposal_id"], apply=True, promote=True)
    )

    assert applied["ok"], applied
    promotion = ProposalStore(tmp_path).load(applied["promotion_proposal_id"])
    assert promotion.kind == "library_promotion"
    assert promotion.status == "pending"
    assert not (tmp_path / "models.json").exists()


# ---------------------------------------------------------------------------
# Composition space and library richness
# ---------------------------------------------------------------------------


def test_candidate_compositions_are_executable_and_deduplicated():
    candidates = candidate_compositions()
    labels = [(item["base_model"], item["label"]) for item in candidates]

    assert candidates
    assert all(item["executable"] for item in candidates)
    assert len(labels) == len(set(labels))


def test_richness_report_separates_maintenance_and_modelling():
    report = richness_report()

    assert report["valid"], report["errors"]
    assert report["maintenance"]["blocks"] >= 26
    assert report["modelling"]["templates"] >= 19
    assert report["modelling"]["candidate_compositions"] >= 100


# ---------------------------------------------------------------------------
# Context audit
# ---------------------------------------------------------------------------


def test_prompt_does_not_contain_the_catalog_but_names_retrieval_tools():
    interactive = audit_prompt("interactive")
    automatic = audit_prompt("automatic")

    for item in (interactive, automatic):
        assert item["has_search_tool"] and item["has_describe_tool"]
        assert not item["catalog_listed_in_prompt"]
        assert not item["has_catalog_formula"]
        assert item["distinct_block_ids_in_prompt"] < item["blocks_in_bank"]
        assert item["distinct_model_ids_in_prompt"] < item["models_in_bank"]


def test_retrieval_probe_returns_a_candidate_and_a_skeleton():
    probe = audit_retrieval("选址 容量")

    assert "capacitated_facility_location" in probe["search"]
    assert "facility_capacity" in probe["describe"]
    assert "required" not in probe["search"].lower()
