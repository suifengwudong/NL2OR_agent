"""Model-bank audit and composition-space census.

Two different kinds of richness are reported separately:

- **maintenance richness** — what the library itself carries: block metadata,
  executable semantics, reference integrity, tests/benchmark coverage.
- **modelling richness** — what can be assembled from it: concrete templates,
  valid one-block compositions, alternative objectives and the resulting
  possibility space.

The census is intentionally conservative: a candidate is listed only when the
block references resolve and every block (including the objective) has an
executable PuLP builder.  Candidates are *not* silently written into
``models.json``; promotion is a reviewed proposal.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from .block_model import CONSTRAINT_BUILDERS, OBJECTIVE_BUILDERS
from .ir_catalog import load_block_catalog, load_model_bank

# Blocks that may legitimately coexist with another block of the same
# category.  ``forcing`` is data-level (forced_open + forced_closed can both be
# present), and ``coverage`` blocks are variants rather than alternatives in
# every model.
_SHARED_CATEGORIES = {"forcing"}


def _effective_blocks(bank: dict[str, Any], model_id: str) -> list[str]:
    return list(bank.get("effective_blocks", {}).get(model_id, []))


def _optional_blocks(bank: dict[str, Any], model_id: str) -> list[str]:
    model = bank["by_id"].get(model_id) or {}
    optional = list(model.get("optional_blocks") or [])
    family_id = model.get("inherits") or model.get("family")
    family = bank["by_id"].get(family_id) or {}
    optional += list(family.get("optional_blocks") or [])
    return list(dict.fromkeys(optional))


def _is_executable(blocks: list[str], objective: str | None) -> bool:
    if any(block not in CONSTRAINT_BUILDERS for block in blocks):
        return False
    return bool(objective) and objective in OBJECTIVE_BUILDERS


def _objective_compatible(blocks: list[str], objective_id: str, catalog: dict[str, Any]) -> bool:
    entry = catalog["by_id"].get(objective_id) or {}
    required = set(entry.get("requires_blocks") or [])
    if required and not required <= set(blocks):
        return False
    one_of = set(entry.get("requires_one_of_blocks") or [])
    if one_of and not (one_of & set(blocks)):
        return False
    return True


def _reference_errors(bank: dict[str, Any], catalog: dict[str, Any]) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    model_ids = {str(model.get("id")) for model in bank.get("models", [])}
    block_ids = set(catalog["by_id"])

    seen_models: set[str] = set()
    for model in bank.get("models", []):
        mid = str(model.get("id") or "")
        if not mid:
            errors.append("模型条目缺少 id")
            continue
        if mid in seen_models:
            errors.append(f"模型 id 重复：{mid}")
        seen_models.add(mid)
        if not model.get("name"):
            warnings.append(f"模型 {mid} 缺少 name")
        if not model.get("class"):
            warnings.append(f"模型 {mid} 缺少 class")

        for block in _effective_blocks(bank, mid):
            if block not in block_ids:
                errors.append(f"模型 {mid} 引用了不存在的约束块 {block}")
        objective = model.get("objective_block")
        if objective and objective not in block_ids:
            errors.append(f"模型 {mid} 引用了不存在的目标块 {objective}")
        family_id = model.get("inherits") or model.get("family")
        if family_id and family_id not in model_ids:
            errors.append(f"模型 {mid} 引用了不存在的族 {family_id}")
        if model.get("is_family") and not model.get("base_blocks"):
            warnings.append(f"族 {mid} 没有 base_blocks")
        if (
            not model.get("is_family")
            and not model.get("blocks")
            and not model.get("objective_block")
        ):
            warnings.append(f"模型 {mid} 没有块或目标块（可能只是库外模板）")

    seen_blocks: set[str] = set()
    for block in catalog.get("blocks", []):
        bid = str(block.get("id") or "")
        if not bid:
            errors.append("约束块条目缺少 id")
            continue
        if bid in seen_blocks:
            errors.append(f"约束块 id 重复：{bid}")
        seen_blocks.add(bid)
        if not block.get("category"):
            warnings.append(f"约束块 {bid} 缺少 category")
        if not block.get("description"):
            warnings.append(f"约束块 {bid} 缺少 description")
        for other in block.get("requires_one_of") or []:
            if other not in block_ids:
                errors.append(f"约束块 {bid} 的 requires_one_of 引用了不存在的 {other}")
        for model_id in block.get("typical_models") or []:
            if model_id not in model_ids:
                warnings.append(f"约束块 {bid} 的 typical_models 引用了不存在的模型 {model_id}")
        if block.get("category") == "objective" and not block.get("sense"):
            errors.append(f"目标块 {bid} 缺少 sense")

    return errors, warnings


def library_report() -> dict[str, Any]:
    """Static audit of the model bank and block catalog."""
    bank = load_model_bank()
    catalog = load_block_catalog()
    errors, warnings = _reference_errors(bank, catalog)

    models = [m for m in bank.get("models", []) if not m.get("is_family")]
    families = [m for m in bank.get("models", []) if m.get("is_family")]
    executable_models: list[str] = []
    non_executable_models: list[str] = []
    for model in models:
        mid = str(model["id"])
        blocks = _effective_blocks(bank, mid)
        objective = model.get("objective_block")
        if _is_executable(blocks, objective):
            executable_models.append(mid)
        else:
            non_executable_models.append(mid)

    block_categories = Counter(str(b.get("category") or "unknown") for b in catalog["blocks"])
    model_classes = Counter(str(m.get("class") or "unknown") for m in models)
    metadata_missing = [
        bid
        for bid, block in catalog["by_id"].items()
        if not block.get("name") or not block.get("description")
    ]

    return {
        "valid": not errors,
        "errors": errors,
        "warnings": warnings,
        "stats": {
            "models": len(models),
            "families": len(families),
            "blocks": len(catalog["blocks"]),
            "executable_models": len(executable_models),
            "non_executable_models": len(non_executable_models),
            "block_categories": dict(sorted(block_categories.items())),
            "model_classes": dict(sorted(model_classes.items())),
            "metadata_incomplete_blocks": metadata_missing,
        },
        "executable_models": executable_models,
        "non_executable_models": non_executable_models,
    }


def _block_conflicts(
    bank: dict[str, Any], catalog: dict[str, Any], base_blocks: list[str], extra: str
) -> str | None:
    """Return why *extra* cannot be added to *base_blocks*, else ``None``."""
    entry = catalog["by_id"].get(extra)
    if entry is None:
        return "块不存在"
    category = str(entry.get("category") or "")
    present_categories = {
        str((catalog["by_id"].get(block) or {}).get("category") or "") for block in base_blocks
    }
    if category and category in present_categories and category not in _SHARED_CATEGORIES:
        return f"类别 {category} 已有块"
    if extra in base_blocks:
        return "块已存在"
    for required in entry.get("requires_one_of") or []:
        if required not in base_blocks:
            return f"需要同时使用 {required} 之一"
    return None


def candidate_compositions(*, include_objective_alternatives: bool = True) -> list[dict[str, Any]]:
    """One-block additions and objective alternatives for every concrete model.

    The result is a *specification* (no data), so it can be inspected without a
    benchmark instance.  Duplicate specifications are collapsed by
    ``(base_model, blocks, objective)``.
    """
    bank = load_model_bank()
    catalog = load_block_catalog()
    models = [m for m in bank.get("models", []) if not m.get("is_family")]
    seen: set[tuple[str, tuple[str, ...], str]] = set()
    candidates: list[dict[str, Any]] = []

    for model in models:
        base_id = str(model["id"])
        base_blocks = _effective_blocks(bank, base_id)
        objective = str(model.get("objective_block") or "")
        if not _is_executable(base_blocks, objective):
            continue

        for extra in _optional_blocks(bank, base_id):
            reason = _block_conflicts(bank, catalog, base_blocks, extra)
            if reason:
                continue
            blocks = base_blocks + [extra]
            key = (base_id, tuple(blocks), objective)
            if key in seen:
                continue
            seen.add(key)
            candidates.append(
                {
                    "base_model": base_id,
                    "added_blocks": [extra],
                    "removed_blocks": [],
                    "blocks": blocks,
                    "objective_block": objective,
                    "executable": _is_executable(blocks, objective),
                    "label": f"{base_id} + {extra}",
                    "kind": "block_addition",
                }
            )

        if not include_objective_alternatives:
            continue
        base_class = str(model.get("class") or "")
        for objective_id, entry in catalog["by_id"].items():
            if entry.get("category") != "objective" or objective_id == objective:
                continue
            typical = set(entry.get("typical_models") or [])
            same_class = any(
                str((bank["by_id"].get(mid) or {}).get("class") or "") == base_class
                for mid in typical
            )
            if typical and base_id not in typical and not same_class:
                continue
            if not _objective_compatible(base_blocks, objective_id, catalog):
                continue
            key = (base_id, tuple(base_blocks), objective_id)
            if key in seen:
                continue
            seen.add(key)
            candidates.append(
                {
                    "base_model": base_id,
                    "added_blocks": [],
                    "removed_blocks": [],
                    "blocks": base_blocks,
                    "objective_block": objective_id,
                    "executable": _is_executable(base_blocks, objective_id),
                    "label": f"{base_id} -> {objective_id}",
                    "kind": "objective_alternative",
                }
            )
    candidates.sort(key=lambda item: (item["kind"], item["base_model"], item["label"]))
    return candidates


def richness_report() -> dict[str, Any]:
    """Maintenance vs modelling richness, with the possibility-space census."""
    audit = library_report()
    candidates = candidate_compositions()
    executable = [item for item in candidates if item["executable"]]
    block_additions = [item for item in executable if item["kind"] == "block_addition"]
    objectives = [item for item in executable if item["kind"] == "objective_alternative"]
    stats = dict(audit["stats"])
    stats.update(
        {
            "candidate_compositions": len(candidates),
            "executable_candidate_compositions": len(executable),
            "block_addition_candidates": len(block_additions),
            "objective_alternative_candidates": len(objectives),
        }
    )
    return {
        "valid": audit["valid"],
        "errors": audit["errors"],
        "warnings": audit["warnings"],
        "maintenance": {
            "blocks": stats["blocks"],
            "block_categories": stats["block_categories"],
            "metadata_incomplete_blocks": stats["metadata_incomplete_blocks"],
        },
        "modelling": {
            "templates": stats["models"],
            "executable_templates": stats["executable_models"],
            "candidate_compositions": len(candidates),
            "executable_candidate_compositions": len(executable),
            "block_addition_candidates": len(block_additions),
            "objective_alternative_candidates": len(objectives),
        },
        "stats": stats,
        "candidates": candidates,
    }


def render_richness_report(report: dict[str, Any] | None = None) -> str:
    """Markdown view used by docs/tests and the CLI audit script."""
    report = report or richness_report()
    stats = report["stats"]
    lines = [
        "# Model-bank richness",
        "",
        f"- valid: {report['valid']}",
        f"- models / families / blocks: {stats['models']} / {stats['families']} / {stats['blocks']}",
        f"- executable templates: {stats['executable_models']}",
        f"- candidate compositions: {stats['candidate_compositions']} "
        f"({stats['executable_candidate_compositions']} executable)",
        f"- block additions: {stats['block_addition_candidates']}",
        f"- objective alternatives: {stats['objective_alternative_candidates']}",
        "",
        "## Maintenance richness",
        "",
        "| block category | count |",
        "|---|---|",
    ]
    for category, count in stats["block_categories"].items():
        lines.append(f"| {category} | {count} |")
    lines.extend(
        [
            "",
            "## Errors",
            "",
            *(f"- {item}" for item in report["errors"]),
            "",
            "## Warnings",
            "",
            *(f"- {item}" for item in report["warnings"]),
            "",
        ]
    )
    return "\n".join(lines)


__all__ = [
    "candidate_compositions",
    "library_report",
    "render_richness_report",
    "richness_report",
]
