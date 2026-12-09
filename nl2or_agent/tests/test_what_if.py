"""Tests for the what-if flow: 单情景求解、结果渲染与本地 manual。

循环与对照表由 skill 层承担，因此这里只测原语：一份 IR 加一组覆盖，算一个解。
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from core.block_model import (
    CONSTRAINT_BUILDERS,
    OBJECTIVE_BUILDERS,
    describe_model,
    format_solution,
    prepare_overrides,
    readable_keys,
    solve_ir,
    summarize_decisions,
)
from core.ir_validate import validate_problem_ir
from core.problem_ir import ProblemIR
from core.report import render_scenario_diff
from core.model_library import supported_models
from tools import CreateModelPatchTool, RunSolverTool, SolveIrTool
from utils.artifact_store import ArtifactStore

_BASE = Path(__file__).parent.parent


def _model_ir(case_id: str) -> dict:
    from benchmarks.run_benchmark import _load_cases

    case = next(c for c in _load_cases() if c["id"] == case_id)
    return validate_problem_ir(dict(case["input_ir"]))["normalized_ir"]


def _solve(case_id: str, overrides: dict | None = None):
    return solve_ir(ProblemIR(_model_ir(case_id)).with_overrides(overrides).data)


def _solve_patch_scenario(
    tmp_path: Path, case_id: str, overrides: dict, *, name: str
) -> tuple[str, ArtifactStore]:
    """Baseline model + baseline solve + patch, then solve the patch."""
    report = validate_problem_ir(_model_ir(case_id))
    store = ArtifactStore(tmp_path)
    base = store.save_model_artifact(report, name="baseline", kind="baseline")
    SolveIrTool(workspace_dir=tmp_path).forward(model_artifact_id=base.artifact_id, name="baseline")
    patch = json.loads(
        CreateModelPatchTool(workspace_dir=tmp_path).forward(base.artifact_id, overrides, name=name)
    )["patch"]
    output = SolveIrTool(workspace_dir=tmp_path).forward(
        model_artifact_id=patch["artifact_id"], name=name
    )
    return output, store


def _nested_patch_chain(
    tmp_path: Path,
    case_id: str,
    parent_overrides: dict,
    child_overrides: dict,
    *,
    parent_name: str,
    child_name: str,
) -> tuple[ArtifactStore, dict, dict]:
    """Baseline model + baseline solve, then a parent patch and a patch on it."""
    report = validate_problem_ir(_model_ir(case_id))
    store = ArtifactStore(tmp_path)
    base = store.save_model_artifact(report, name="baseline", kind="baseline")
    SolveIrTool(workspace_dir=tmp_path).forward(model_artifact_id=base.artifact_id, name="baseline")
    parent = json.loads(
        CreateModelPatchTool(workspace_dir=tmp_path).forward(
            base.artifact_id, parent_overrides, name=parent_name
        )
    )["patch"]
    child = json.loads(
        CreateModelPatchTool(workspace_dir=tmp_path).forward(
            parent["artifact_id"], child_overrides, name=child_name
        )
    )["patch"]
    return store, parent, child


# ---------------------------------------------------------------------------
# 结果渲染
# ---------------------------------------------------------------------------


class TestFormatSolution:
    def test_optimal_solution_carries_a_result_line(self):
        text = format_solution(_solve("p_median_community", {"p": 2}), {"p": 2})

        assert "[RESULT] Objective: 2400" in text
        assert "状态：最优" in text
        assert "应用的覆盖：p=2" in text

    def test_baseline_says_no_overrides(self):
        assert "应用的覆盖：无（基准）" in format_solution(_solve("p_median_community"), None)

    def test_infeasible_scenario_is_flagged_instead_of_numbered(self):
        text = format_solution(_solve("p_median_community", {"p": 6}), {"p": 6})

        assert "状态：不可行" in text
        assert "[RESULT]" not in text
        assert "不要为它编造目标值" in text


def test_summarize_decisions_groups_by_variable():
    text = summarize_decisions({"y[0]": 1.0, "y[2]": 1.0, "x2[0,0]": 1.0, "x2[1,2]": 1.0})

    assert "开设 [1, 3]" in text
    assert "分配 2 条" in text


def test_summarize_decisions_uses_entity_ids_when_present():
    ir = {
        "entities": {
            "I": {"size": 2, "ids": ["N1", "N2"]},
            "J": {"size": 3, "ids": ["A", "B", "C"]},
        }
    }
    text = summarize_decisions({"y[0]": 1.0, "y[2]": 1.0, "z[1]": 1.0, "x1[0]": 1.0}, ir)

    assert "开设 [A, C]" in text
    assert "覆盖需求 [N2]" in text
    assert "选中 [N1]" in text


def test_summarize_decisions_falls_back_to_one_based_without_ids():
    ir = {"entities": {"I": {"size": 3}, "J": {"size": 3}}}
    text = summarize_decisions({"y[0]": 1.0, "y[2]": 1.0, "z[1]": 1.0}, ir)

    assert "开设 [1, 3]" in text
    assert "覆盖需求 [2]" in text


def test_describe_model_reports_family_and_objective():
    text = describe_model(_model_ir("p_median_community"))

    assert "p_median" in text
    assert "weighted_service_distance_objective" in text


# ---------------------------------------------------------------------------
# 情景差异（纯函数）
# ---------------------------------------------------------------------------


def test_render_scenario_diff_falls_back_to_one_based_without_ids():
    ir = {
        "entities": {"I": {"size": 3}, "J": {"size": 5}},
        "objective": {
            "block_id": "weighted_service_distance_objective",
            "sense": "minimize",
        },
    }
    text = render_scenario_diff(
        ir,
        ir,
        {"y[1]": 1.0, "y[2]": 1.0, "y[4]": 1.0},
        {"y[0]": 1.0, "y[1]": 1.0, "y[2]": 1.0},
        base_objective=2210.0,
        scen_objective=2050.0,
        status="Optimal",
    )

    assert "2210 → 2050" in text
    assert "−160" in text
    assert "−7.2%" in text
    assert "新增 1" in text
    assert "关闭 5" in text
    assert "基准 2、3、5 → 情景 1、2、3" in text


def test_render_scenario_diff_refuses_to_subtract_different_objectives():
    base_ir = {
        "entities": {"J": {"size": 2, "ids": ["A", "B"]}},
        "objective": {"block_id": "objective_a", "sense": "minimize"},
    }
    scen_ir = {
        "entities": {"J": {"size": 2, "ids": ["A", "B"]}},
        "objective": {"block_id": "objective_b", "sense": "minimize"},
    }
    text = render_scenario_diff(
        base_ir,
        scen_ir,
        {"y[0]": 1.0},
        {"y[1]": 1.0},
        base_objective=100.0,
        scen_objective=80.0,
        status="Optimal",
    )

    assert "目标块不同，目标值不可直接比较" in text
    assert "100 → 80" not in text
    assert "新增 B" in text
    assert "关闭 A" in text


def test_render_scenario_diff_omits_numbers_when_not_optimal():
    ir = {"objective": {"block_id": "objective_a", "sense": "minimize"}}

    text = render_scenario_diff(
        ir,
        ir,
        {"y[0]": 1.0},
        {"y[0]": 0.0},
        base_objective=10.0,
        scen_objective=None,
        status="Infeasible",
    )

    assert "状态：不可行；无目标值，不计算差异。" in text
    assert "目标值：" not in text


def test_cflp_demand_override_is_priced_by_the_unit_rate():
    """CFLP 的服务成本按单位需求计：需求 +1 必须增加对应线路的单位运费。"""
    report = validate_problem_ir(
        {
            "problem_families": [{"id": "capacitated_facility_location"}],
            "entities": {
                "I": {"size": 4, "ids": ["C1", "C2", "C3", "C4"]},
                "J": {"size": 3, "ids": ["W1", "W2", "W3"]},
            },
            "parameters": {
                "fixed_cost": [100, 120, 90],
                "unit_service_cost": [
                    [1, 4, 6],
                    [4, 1, 2],
                    [6, 3, 1],
                    [3, 5, 2],
                ],
                "facility_capacity": [8, 8, 8],
                "demand": [4, 3, 3, 2],
            },
            "constraint_blocks": [
                {"block_id": "assign_each_demand_once"},
                {"block_id": "link_assignment_to_open"},
                {
                    "block_id": "facility_capacity",
                    "parameters": {
                        "facility_capacity": [8, 8, 8],
                        "demand": [4, 3, 3, 2],
                    },
                },
            ],
            "objective": {
                "block_id": "fixed_plus_unit_service_cost_objective",
                "sense": "minimize",
            },
        }
    )
    assert report["valid"], report["errors"]
    ir = report["normalized_ir"]
    assert solve_ir(ir).objective == pytest.approx(207.0)

    bumped = ProblemIR(ir).with_overrides({"demand": [5, 3, 3, 2]}).data
    assert solve_ir(bumped).objective == pytest.approx(208.0)


# ---------------------------------------------------------------------------
# 可执行模型清单（库派生）
# ---------------------------------------------------------------------------


class TestSupportedModels:
    def test_supported_models_are_executable(self):
        models = supported_models()

        assert {m["id"] for m in models} >= {"p_median", "facility_location", "knapsack"}
        for model in models:
            assert all(b in CONSTRAINT_BUILDERS for b in model["blocks"])
            assert model["objective"] in OBJECTIVE_BUILDERS


# ---------------------------------------------------------------------------
# 工具入口：一次调用算一个情景，不碰会话状态
# ---------------------------------------------------------------------------


class TestSolveIrTool:
    def test_solves_the_baseline_without_a_session(self, tmp_path):
        output = SolveIrTool(workspace_dir=tmp_path).forward(_model_ir("p_median_community"))

        assert "[RESULT] Objective: 2210" in output
        assert "应用的覆盖：无（基准）" in output

    def test_baseline_solve_links_to_a_validated_model_artifact(self, tmp_path):
        report = validate_problem_ir(_model_ir("p_median_community"))
        store = ArtifactStore(tmp_path)
        model = store.save_model_artifact(report, name="baseline", kind="baseline")

        output = SolveIrTool(workspace_dir=tmp_path).forward(report["normalized_ir"])

        assert "[RESULT] Objective: 2210" in output
        assert "求解 artifact" in output
        solve = store.list_solves()[0]
        assert solve.model_ref is not None
        assert solve.model_ref.artifact_id == model.artifact_id

    def test_solve_accepts_an_explicit_model_artifact_id(self, tmp_path):
        report = validate_problem_ir(_model_ir("p_median_community"))
        store = ArtifactStore(tmp_path)
        model = store.save_model_artifact(report, name="baseline", kind="baseline")

        SolveIrTool(workspace_dir=tmp_path).forward(
            report["normalized_ir"], model_artifact_id=model.artifact_id
        )

        solve = store.list_solves()[0]
        assert solve.model_ref is not None
        assert solve.model_ref.artifact_id == model.artifact_id

    def test_solve_reports_an_artifact_link_error(self, tmp_path):
        baseline = validate_problem_ir(_model_ir("p_median_community"))
        other_ir = ProblemIR(baseline["normalized_ir"]).with_overrides({"p": 2}).data
        other = validate_problem_ir(other_ir)
        store = ArtifactStore(tmp_path)
        model = store.save_model_artifact(baseline, name="baseline", kind="baseline")

        output = SolveIrTool(workspace_dir=tmp_path).forward(
            other["normalized_ir"], model_artifact_id=model.artifact_id
        )

        assert "无法求解" in output
        assert "指纹不一致" in output

    def test_create_model_patch_then_solve_it(self, tmp_path):
        report = validate_problem_ir(_model_ir("p_median_community"))
        store = ArtifactStore(tmp_path)
        base = store.save_model_artifact(report, name="baseline", kind="baseline")

        out = json.loads(
            CreateModelPatchTool(workspace_dir=tmp_path).forward(
                base.artifact_id, {"p": 2}, name="p2"
            )
        )
        assert out["ok"] is True
        assert set(out["patch"]) == {"artifact_id", "name", "revision"}
        patch_id = out["patch"]["artifact_id"]

        assert patch_id.startswith("patch_")
        assert (tmp_path / "artifacts" / f"{patch_id}.json").is_file()
        solve_out = SolveIrTool(workspace_dir=tmp_path).forward(
            model_artifact_id=patch_id, name="p2"
        )
        assert "[RESULT] Objective: 2400" in solve_out
        assert "应用的覆盖：p=2" in solve_out
        assert "无（基准）" not in solve_out
        linked = [
            item
            for item in store.list_solves()
            if item.model_ref is not None and item.model_ref.artifact_id == patch_id
        ]
        assert linked
        assert linked[-1].overrides == {"p": 2}

    def test_patch_on_patch_is_stored_flat_against_the_baseline(self, tmp_path):
        """p4 基于 baseline、p5 基于 p4：p5 落盘时直接指向 baseline，不再依赖 p4。"""
        store, parent, child = _nested_patch_chain(
            tmp_path,
            "p_median_community",
            {"p": 4},
            {"p": 5},
            parent_name="p4",
            child_name="p5",
        )

        baseline = store.get_baseline_model()
        stored = store.load_model_artifact(child["artifact_id"])

        assert baseline is not None
        assert stored.base_model_ref is not None
        assert stored.base_model_ref.artifact_id == baseline.artifact_id
        assert stored.base_model_ref.artifact_id != parent["artifact_id"]
        assert stored.overrides == {"p": 5}

    def test_flat_child_patch_applies_merged_overrides(self, tmp_path):
        """p5 求解时从扁平 overrides 回填“应用的覆盖”，不再走补丁链。"""
        store, _, child = _nested_patch_chain(
            tmp_path,
            "p_median_community",
            {"p": 4},
            {"p": 5},
            parent_name="p4",
            child_name="p5",
        )

        output = SolveIrTool(workspace_dir=tmp_path).forward(
            model_artifact_id=child["artifact_id"], name="p5"
        )

        assert "应用的覆盖：p=5" in output
        assert "[RESULT] Objective: 1960" in output
        solve = store.list_solves()[-1]
        assert solve.overrides == {"p": 5}

    def test_flat_child_patch_merges_parent_and_child_keys(self, tmp_path):
        """父补丁的 service_distance_limit 保留，子补丁的同名键 p 覆盖父值。"""
        store, _, child = _nested_patch_chain(
            tmp_path,
            "p_median_service_limit",
            {"p": 2, "service_distance_limit": 6},
            {"p": 3},
            parent_name="p2_limit6",
            child_name="p3_limit6",
        )

        baseline = store.get_baseline_model()
        stored = store.load_model_artifact(child["artifact_id"])
        assert baseline is not None
        assert stored.base_model_ref is not None
        assert stored.base_model_ref.artifact_id == baseline.artifact_id
        assert stored.overrides == {"p": 3, "service_distance_limit": 6}

        output = SolveIrTool(workspace_dir=tmp_path).forward(
            model_artifact_id=child["artifact_id"], name="p3_limit6"
        )

        assert "应用的覆盖：p=3、service_distance_limit=6" in output
        solve = store.list_solves()[-1]
        assert solve.overrides == {"p": 3, "service_distance_limit": 6}

    def test_flat_child_patch_diff_compares_against_the_baseline(self, tmp_path):
        """扁平化后 p5 直接与 baseline 比较，而不是相对 p4 的 2050。"""
        _, parent, child = _nested_patch_chain(
            tmp_path,
            "p_median_community",
            {"p": 4},
            {"p": 5},
            parent_name="p4",
            child_name="p5",
        )
        SolveIrTool(workspace_dir=tmp_path).forward(
            model_artifact_id=parent["artifact_id"], name="p4"
        )

        output = SolveIrTool(workspace_dir=tmp_path).forward(
            model_artifact_id=child["artifact_id"], name="p5"
        )

        assert "2210 → 1960" in output
        assert "−250" in output
        assert "2050 → 1960" not in output

    def test_patch_scenario_reports_overrides_and_skips_the_assignment_table(self, tmp_path):
        """cappmed_1 的 p=6 补丁：覆盖回填、报表按情景裁剪、决策摘要用 1-based。"""
        report = validate_problem_ir(_model_ir("cappmed_1"))
        store = ArtifactStore(tmp_path)
        base = store.save_model_artifact(report, name="baseline", kind="baseline")
        patch_out = json.loads(
            CreateModelPatchTool(workspace_dir=tmp_path).forward(
                base.artifact_id, {"p": 6}, name="p6"
            )
        )

        output = SolveIrTool(workspace_dir=tmp_path).forward(
            model_artifact_id=patch_out["patch"]["artifact_id"], name="p6"
        )

        assert len(output) < 500
        assert "应用的覆盖：p=6" in output
        assert "无（基准）" not in output
        assert "[RESULT] Objective: 591" in output
        assert "分配关系" not in output
        assert "开设 [3, 12, 19, 21, 38, 48]" in output
        solve = store.list_solves()[-1]
        assert solve.overrides == {"p": 6}

    def test_patch_scenario_diff_uses_entity_ids(self, tmp_path):
        """p=3 → p=4：只新增 A；A/E 是 J 的实体名，对应 1-based 第 1/5 个设施。"""
        output, store = _solve_patch_scenario(tmp_path, "p_median_community", {"p": 4}, name="p4")

        assert "**情景差异（相对基准）**" in output
        assert "2210 → 2050" in output
        assert "−160" in output
        assert "−7.2%" in output
        assert "- 开设：新增 A（基准 B、C、E → 情景 A、B、C、E）" in output
        assert "分配：1 个需求点改派（1）" in output
        solve = next(item for item in store.list_solves() if item.overrides == {"p": 4})
        assert "2210 → 2050" in solve.result["text"]

    def test_patch_scenario_diff_on_the_orlib_instance(self, tmp_path):
        """cappmed_1 没有实体 id，差异按 1-based 名称列出。"""
        output, _ = _solve_patch_scenario(tmp_path, "cappmed_1", {"p": 6}, name="p6")

        assert "713 → 591" in output
        assert "新增 3、38" in output
        assert "关闭 10" in output
        assert "分配：14 个需求点改派（3、7、10、11、13、17、23、25 等）" in output

    def test_infeasible_patch_scenario_has_no_diff_numbers(self, tmp_path):
        output, _ = _solve_patch_scenario(tmp_path, "cappmed_1", {"p": 4}, name="p4")

        assert "状态：不可行；无目标值，不计算差异。" in output
        assert "目标值：" not in output

    def test_structural_scenario_gets_a_diff_against_the_baseline(self, tmp_path):
        """结构情景（新增 forcing 块）同样生成相对 baseline 的差异。"""
        base_report = validate_problem_ir(_model_ir("p_median_community"))
        force_report = validate_problem_ir(_model_ir("p_median_force_open"))
        store = ArtifactStore(tmp_path)
        base = store.save_model_artifact(base_report, name="baseline", kind="baseline")
        SolveIrTool(workspace_dir=tmp_path).forward(
            model_artifact_id=base.artifact_id, name="baseline"
        )
        scenario = store.save_model_artifact(force_report, name="force_open", kind="scenario")

        output = SolveIrTool(workspace_dir=tmp_path).forward(
            model_artifact_id=scenario.artifact_id, name="force_open"
        )

        assert "**情景差异（相对基准）**" in output
        assert "2210 → 2240" in output
        assert "新增 A、D" in output
        assert "关闭 C、E" in output
        solve = next(
            item
            for item in store.list_solves()
            if item.model_ref is not None and item.model_ref.artifact_id == scenario.artifact_id
        )
        assert "2210 → 2240" in solve.result["text"]

    def test_structural_scenario_with_a_different_objective_does_not_subtract(self, tmp_path):
        """结构情景换了目标块：仍出差异段，但目标值写明不可直接比较。"""
        base_report = validate_problem_ir(_model_ir("p_median_community"))
        scen_ir = copy.deepcopy(base_report["normalized_ir"])
        scen_ir["objective"]["block_id"] = "total_service_distance_objective"
        scen_ir["parameters"].pop("demand", None)
        scen_report = validate_problem_ir(scen_ir)
        assert scen_report["valid"], scen_report["errors"]
        store = ArtifactStore(tmp_path)
        base = store.save_model_artifact(base_report, name="baseline", kind="baseline")
        SolveIrTool(workspace_dir=tmp_path).forward(
            model_artifact_id=base.artifact_id, name="baseline"
        )
        scenario = store.save_model_artifact(scen_report, name="total_distance", kind="scenario")

        output = SolveIrTool(workspace_dir=tmp_path).forward(
            model_artifact_id=scenario.artifact_id, name="total_distance"
        )

        assert "**情景差异（相对基准）**" in output
        assert "目标块不同，目标值不可直接比较" in output
        assert "2210 →" not in output
        assert "新增 D" in output

    def test_invalid_patch_output_keeps_valid_and_errors(self, tmp_path):
        report = validate_problem_ir(_model_ir("p_median_community"))
        base = ArtifactStore(tmp_path).save_model_artifact(report, name="baseline", kind="baseline")

        out = json.loads(
            CreateModelPatchTool(workspace_dir=tmp_path).forward(
                base.artifact_id, {"p": 6}, name="p6"
            )
        )

        assert set(out["patch"]) == {
            "artifact_id",
            "name",
            "revision",
            "valid",
            "errors",
        }
        assert out["patch"]["valid"] is False
        assert out["patch"]["errors"] == ["p=6 超过候选设施数 |J|=5"]

    def test_rejects_solving_the_base_model_under_a_patch_name(self, tmp_path):
        report = validate_problem_ir(_model_ir("p_median_community"))
        store = ArtifactStore(tmp_path)
        base = store.save_model_artifact(report, name="baseline", kind="baseline")
        CreateModelPatchTool(workspace_dir=tmp_path).forward(base.artifact_id, {"p": 2}, name="p2")

        output = SolveIrTool(workspace_dir=tmp_path).forward(
            model_artifact_id=base.artifact_id, name="p2"
        )

        assert "无法求解" in output
        assert "参数补丁" in output
        assert "不能求解它的基座模型" in output

    def test_applies_overrides_written_as_a_python_dict(self, tmp_path):
        """代码块里直接传 Python dict 是正常写法，不必先 json.dumps。"""
        tool = SolveIrTool(workspace_dir=tmp_path)
        ir = _model_ir("p_median_community")

        assert "[RESULT] Objective: 2400" in tool.forward(ir, {"p": 2})
        assert "[RESULT] Objective: 2050" in tool.forward(ir, {"p": 4})

    def test_accepts_json_strings_for_both_arguments(self, tmp_path):
        ir = _model_ir("p_median_community")

        output = SolveIrTool(workspace_dir=tmp_path).forward(json.dumps(ir), json.dumps({"p": 2}))

        assert "[RESULT] Objective: 2400" in output

    def test_matches_the_documented_capacity_sweep(self, tmp_path):
        tool = SolveIrTool(workspace_dir=tmp_path)
        ir = _model_ir("knapsack_gadget")

        assert "[RESULT] Objective: 180" in tool.forward(ir, {"capacity": 40})
        assert "[RESULT] Objective: 280" in tool.forward(ir, {"capacity": 60})

    def test_reports_unparsable_json(self, tmp_path):
        assert "无法解析 ir_json" in SolveIrTool(workspace_dir=tmp_path).forward("{not json")

    def test_reports_a_non_object_argument(self, tmp_path):
        assert "必须是一个对象" in SolveIrTool(workspace_dir=tmp_path).forward(json.dumps([1, 2]))

    def test_reports_an_unsupported_override_key(self, tmp_path):
        output = SolveIrTool(workspace_dir=tmp_path).forward(
            _model_ir("p_median_community"), {"nope": 1}
        )

        assert "无法求解" in output
        assert "可覆盖的键" in output

    def test_reports_a_key_this_model_does_not_read(self, tmp_path):
        """别的模型读的键不能静默放过：p-median 上没有容量块。"""
        output = SolveIrTool(workspace_dir=tmp_path).forward(
            _model_ir("p_median_community"), {"capacity": 10}
        )

        assert "无法求解" in output
        assert "capacity" in output

    def test_rejects_an_incomplete_skeleton(self, tmp_path):
        ir = _model_ir("p_median_community")
        ir["constraint_blocks"] = [
            block
            for block in ir["constraint_blocks"]
            if block["block_id"] != "link_assignment_to_open"
        ]

        output = SolveIrTool(workspace_dir=tmp_path).forward(ir)

        assert "无法求解" in output
        assert "骨架缺少" in output

    def test_reports_a_block_without_executable_semantics(self, tmp_path):
        """库外目标块要如实报错，agent 才能按 appendix 回退到 run_solver。"""
        ir = {
            "problem_families": [{"id": "p_median"}],
            "entities": {"I": {"size": 2}, "J": {"size": 2}},
            "parameters": {"p": 1, "distance": [[1, 2], [3, 4]]},
            "constraint_blocks": [
                {"block_id": "assign_each_demand_once"},
                {"block_id": "link_assignment_to_open"},
                {"block_id": "cardinality_open_p_facilities"},
            ],
            "objective": {"block_id": "not_in_the_catalog", "sense": "minimize"},
        }

        output = SolveIrTool(workspace_dir=tmp_path).forward(ir)

        assert "无法求解" in output
        assert "没有可执行语义" in output

    def test_baseline_saves_a_runnable_script(self, tmp_path):
        """快路径也要留下脚本：与 run_solver 的产物同一条落盘路径，且可回放。"""
        output = SolveIrTool(workspace_dir=tmp_path).forward(_model_ir("p_median_community"))
        script = tmp_path / "solver_from_ir.py"

        assert script.is_file()
        assert "solver_from_ir.py" in output
        replay = RunSolverTool(workspace_dir=tmp_path).run_file(
            script.read_text(encoding="utf-8"), "replay.py"
        )
        assert "[RESULT] Objective: 2210" in replay

    def test_scenario_solves_do_not_write_scripts(self, tmp_path):
        SolveIrTool(workspace_dir=tmp_path).forward(_model_ir("p_median_community"), {"p": 2})

        assert not list(tmp_path.glob("solver_*.py"))

    def test_registered_on_the_agent(self, monkeypatch):
        monkeypatch.setenv("HAMLET_MODEL_ID", "openai/gpt-4o-mini")
        from agents import build_nl2or_agent

        agent = build_nl2or_agent(verbosity_level=0)

        assert "solve_ir" in agent.tools
        assert "what_if" in agent.tools
        assert "review_proposal" in agent.tools
        assert "compose_model" in agent.tools
        assert "Appendix: what_if" not in agent.system_prompt
        assert "solve_ir" in agent.system_prompt

    def test_baseline_saves_a_solve_result_artifact(self, tmp_path):
        """基准求解落盘 solve_result.json，供 [SOLVE_RESULT] 原样展开。"""
        import json as _json

        SolveIrTool(workspace_dir=tmp_path).forward(_model_ir("p_median_community"))
        artifact = tmp_path / "solve_result.json"

        assert artifact.is_file()
        payload = _json.loads(artifact.read_text(encoding="utf-8"))
        assert payload["ir_fingerprint"]
        assert "[RESULT] Objective: 2210" in payload["text"]
        assert "## 结果报表" in payload["text"]

    def test_scenario_solves_do_not_overwrite_the_artifact(self, tmp_path):
        tool = SolveIrTool(workspace_dir=tmp_path)
        tool.forward(_model_ir("p_median_community"))
        tool.forward(_model_ir("p_median_community"), {"p": 4})

        payload_text = (tmp_path / "solve_result.json").read_text(encoding="utf-8")
        assert "Objective: 2210" in payload_text
        assert "Objective: 2050" not in payload_text


# ---------------------------------------------------------------------------
# 覆盖校验：键按模型取，值按维度查
# ---------------------------------------------------------------------------


class TestOverrideValidation:
    def test_readable_keys_follow_the_active_blocks(self):
        assert readable_keys(_model_ir("p_median_community")) == {"p", "distance", "demand"}

    def test_key_of_another_model_is_rejected(self):
        with pytest.raises(ValueError, match="capacity"):
            prepare_overrides(_model_ir("p_median_community"), {"capacity": 10})

    def test_wrong_list_length_is_rejected(self):
        with pytest.raises(ValueError, match="长度 3"):
            prepare_overrides(_model_ir("knapsack_gadget"), {"weight": [10, 20]})

    def test_matrix_shape_is_checked(self):
        with pytest.raises(ValueError, match="6x5"):
            prepare_overrides(_model_ir("p_median_community"), {"distance": [[1]]})

    def test_p_must_be_an_integer(self):
        with pytest.raises(ValueError, match="非负整数"):
            prepare_overrides(_model_ir("p_median_community"), {"p": 2.5})
