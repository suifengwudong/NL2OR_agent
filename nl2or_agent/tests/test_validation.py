"""Validation layers: library audit, scenario checks, solve verification, answers."""

from __future__ import annotations

from benchmarks.run_benchmark import _load_cases
from core.block_model import SolveResult, solve_ir
from core.ir_validate import validate_problem_ir
from core.validation import (
    validate_answer,
    validate_library,
    validate_scenario,
    verify_solve,
)


def _ir(case_id: str) -> dict:
    case = next(c for c in _load_cases() if c["id"] == case_id)
    return validate_problem_ir(dict(case["input_ir"]))["normalized_ir"]


def test_library_audit_passes_and_counts_executable_models():
    report = validate_library()

    assert report["valid"], report["issues"]
    assert report["stats"]["models"] >= 19
    assert report["stats"]["executable_models"] >= 15


def test_verify_solve_accepts_a_real_solution():
    ir = _ir("p_median_community")
    result = solve_ir(ir)

    report = verify_solve(ir, result)

    assert report["valid"], report["issues"]
    assert report["applicable"] is True


def test_verify_solve_rejects_a_tampered_objective():
    ir = _ir("p_median_community")
    result = solve_ir(ir)
    tampered = SolveResult(
        objective=(result.objective or 0) + 1,
        status=result.status,
        variables=dict(result.variables),
    )

    report = verify_solve(ir, tampered)

    assert not report["valid"]
    assert any(issue["code"] == "V-SOLVE-OBJECTIVE" for issue in report["issues"])


def test_verify_solve_rejects_a_constraint_violation():
    ir = _ir("p_median_community")
    result = solve_ir(ir)
    installed = dict(result.variables)
    # Every demand point is assigned to every facility: assignment sum = |J|.
    n_i = ir["entities"]["I"]["size"]
    n_j = ir["entities"]["J"]["size"]
    for i in range(n_i):
        for j in range(n_j):
            installed[f"x2[{i},{j}]"] = 1.0
    for j in range(n_j):
        installed[f"y[{j}]"] = 1.0
    tampered = SolveResult(objective=result.objective, status="Optimal", variables=installed)

    report = verify_solve(ir, tampered)

    assert not report["valid"]
    assert any(issue["code"] == "V-SOLVE-CONSTRAINT" for issue in report["issues"])


def test_parameter_scenario_must_keep_the_skeleton():
    base = _ir("p_median_community")
    scenario = dict(base)
    scenario["constraint_blocks"] = list(base["constraint_blocks"]) + [
        {"block_id": "facility_capacity", "parameters": {}}
    ]

    report = validate_scenario(base, scenario, kind="parameter_patch", overrides={"p": 2})

    assert not report["valid"]
    assert any(issue["code"] == "V-SCEN-SKELETON" for issue in report["issues"])


def test_parameter_scenario_rejects_an_unread_key():
    base = _ir("p_median_community")

    report = validate_scenario(base, base, kind="parameter_patch", overrides={"not_a_key": 1})

    assert not report["valid"]
    assert any(issue["code"] == "V-SCEN-KEY" for issue in report["issues"])


def test_answer_claim_must_match_the_cited_solve():
    assert validate_answer(
        "Objective: 2210", objective_values=[2210.0], referenced_solves=["solve_x"]
    )["valid"]
    report = validate_answer(
        "Objective: 9999", objective_values=[2210.0], referenced_solves=["solve_x"]
    )
    assert not report["valid"]
    assert any(issue["code"] == "V-ANS-OBJECTIVE" for issue in report["issues"])


def test_answer_without_any_solve_is_rejected():
    report = validate_answer("Objective: 10", objective_values=[], referenced_solves=[])

    assert not report["valid"]
    assert any(issue["code"] == "V-ANS-NO-SOLVE" for issue in report["issues"])
