"""Compose a new executable model from library blocks.

A *composition* is an existing model artifact's IR plus a delta: add/remove
constraint blocks and/or switch the objective block.  The operation is
deliberately data-preserving — the base IR already carries entities and
parameters, so the caller only needs to supply data for blocks that read new
keys.  Structural validity is still decided by ``validate_problem_ir``; this
module only assembles the candidate.
"""

from __future__ import annotations

import copy
from typing import Any, Iterable

from .ir_catalog import load_block_catalog, load_model_bank
from .ir_validate import validate_problem_ir


def _as_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [item.strip() for item in value.split(",") if item.strip()]
    return [str(item) for item in value]


def match_template(blocks: list[str], objective_block: str | None) -> str | None:
    """Return the template whose effective blocks and objective match exactly."""
    bank = load_model_bank()
    wanted = set(blocks)
    for model in bank.get("models", []):
        if model.get("is_family"):
            continue
        model_id = str(model["id"])
        if set(bank.get("effective_blocks", {}).get(model_id, [])) != wanted:
            continue
        if str(model.get("objective_block") or "") == str(objective_block or ""):
            return model_id
    return None


def compose_ir(
    base_ir: dict[str, Any],
    *,
    add_blocks: Iterable[str] | None = None,
    remove_blocks: Iterable[str] | None = None,
    objective_block: str | None = None,
    parameters: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return a composed IR candidate (not yet validated or saved)."""
    ir = copy.deepcopy(base_ir)
    add = _as_list(add_blocks)
    remove = set(_as_list(remove_blocks))
    catalog = load_block_catalog()

    existing = {str(entry.get("block_id")): entry for entry in ir.get("constraint_blocks") or []}
    ordered: list[dict[str, Any]] = []
    for block_id, entry in existing.items():
        if block_id in remove:
            continue
        ordered.append(entry)
    for block_id in add:
        if block_id in existing:
            continue
        if block_id not in catalog["by_id"]:
            raise ValueError(f"模型库中没有约束块 {block_id!r}")
        entry = catalog["by_id"][block_id]
        if entry.get("category") == "objective":
            raise ValueError(f"{block_id!r} 是目标块，请用 objective_block 指定")
        ordered.append({"block_id": block_id, "parameters": {}})
    ir["constraint_blocks"] = ordered

    if parameters:
        ir.setdefault("parameters", {}).update(parameters)

    if objective_block:
        entry = catalog["by_id"].get(objective_block)
        if entry is None:
            raise ValueError(f"模型库中没有目标块 {objective_block!r}")
        if entry.get("category") != "objective":
            raise ValueError(f"{objective_block!r} 不是目标块")
        objective = dict(ir.get("objective") or {})
        objective["block_id"] = objective_block
        objective["sense"] = entry.get("sense") or objective.get("sense") or "minimize"
        ir["objective"] = objective

    matched = match_template(
        [str(entry.get("block_id")) for entry in ordered],
        str((ir.get("objective") or {}).get("block_id") or ""),
    )
    if matched:
        ir["problem_families"] = [{"id": matched}]
    return ir


def compose_and_validate(
    base_ir: dict[str, Any],
    *,
    add_blocks: Iterable[str] | None = None,
    remove_blocks: Iterable[str] | None = None,
    objective_block: str | None = None,
    parameters: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compose and run the standard IR validator; return its full report."""
    candidate = compose_ir(
        base_ir,
        add_blocks=add_blocks,
        remove_blocks=remove_blocks,
        objective_block=objective_block,
        parameters=parameters,
    )
    return validate_problem_ir(candidate)


__all__ = ["compose_and_validate", "compose_ir", "match_template"]
