"""Coverage checklist and new location templates (budgeted covering, k-coverage)."""

from __future__ import annotations

from benchmarks.location_coverage import audit
from core.block_model import solve_ir
from core.ir_validate import validate_problem_ir


def _solve(ir: dict):
    report = validate_problem_ir(ir)
    assert report["valid"], report["errors"]
    return solve_ir(report["normalized_ir"])


def test_location_coverage_checklist_has_no_broken_entries():
    report = audit()

    assert report["summary"]["bad"] == 0, report
    assert report["summary"]["template"] >= 10
    assert any(row["id"] == "k_coverage" and row["status"] == "ok" for row in report["rows"])


def test_budgeted_set_covering_template_solves():
    ir = {
        "problem_families": [{"id": "set_covering_budget"}],
        "entities": {"I": {"size": 2}, "J": {"size": 2}},
        "parameters": {
            "coverage_matrix": [[1, 1], [1, 1]],
            "fixed_cost": [1, 1],
            "opening_budget": 1,
        },
        "constraint_blocks": [
            {"block_id": "cover_each_demand_at_least_once", "parameters": {}},
            {"block_id": "opening_budget", "parameters": {}},
        ],
        "objective": {"block_id": "facility_opening_cost_objective", "sense": "minimize"},
    }

    result = _solve(ir)

    assert result.status == "Optimal"
    assert result.objective == 1


def test_k_coverage_requires_at_least_k_facilities_per_demand():
    ir = {
        "problem_families": [{"id": "k_coverage"}],
        "entities": {"I": {"size": 2}, "J": {"size": 3}},
        "parameters": {
            "coverage_matrix": [[1, 1, 1], [1, 1, 1]],
            "coverage_requirement": 2,
            "fixed_cost": [1, 1, 1],
        },
        "constraint_blocks": [{"block_id": "cover_each_demand_k_times", "parameters": {}}],
        "objective": {"block_id": "facility_opening_cost_objective", "sense": "minimize"},
    }

    result = _solve(ir)

    assert result.status == "Optimal"
    assert result.objective == 2
