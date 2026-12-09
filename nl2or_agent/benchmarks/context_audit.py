"""Context audit: what the LLM actually sees about OR models.

The project moved the model bank out of the system prompt on 2026-11-12.  The
LLM now learns candidate models through two natural-language retrieval calls:

    search_model_library("选址 容量") -> candidate index
    describe_model("capacitated_facility_location") -> required skeleton

This module makes that claim checkable.  It measures the assembled prompt, looks
for every concrete model id / block id / LaTeX formula from the bank, and prints
the retrieval view for a sample query.  The companion log evidence
(``.scratch/latency_probe.json``) shows the agent actually issuing those calls.
"""

from __future__ import annotations

from typing import Any

from core.ir_catalog import load_block_catalog, load_model_bank
from core.model_library import describe_model, search_entries
from core.prompt_loader import AGENT_MODES, load_system_prompt


def audit_prompt(mode: str = "interactive") -> dict[str, Any]:
    """Return size and leakage counts for one assembled system prompt."""
    if mode not in AGENT_MODES:
        raise ValueError(f"未知模式 {mode!r}")
    prompt = load_system_prompt(mode)
    bank = load_model_bank()
    catalog = load_block_catalog()
    model_ids = [str(model["id"]) for model in bank.get("models", []) if not model.get("is_family")]
    family_ids = [str(model["id"]) for model in bank.get("models", []) if model.get("is_family")]
    block_ids = list(catalog["by_id"])
    objective_ids = list(catalog["objective_block_ids"])

    def count_tokens(tokens: list[str]) -> dict[str, int]:
        return {token: prompt.count(token) for token in tokens if prompt.count(token)}

    model_hits = count_tokens(model_ids + family_ids)
    block_hits = count_tokens(block_ids)
    return {
        "mode": mode,
        "prompt_chars": len(prompt),
        "prompt_lines": len(prompt.splitlines()),
        "models_in_bank": len(model_ids),
        "families_in_bank": len(family_ids),
        "blocks_in_bank": len(block_ids),
        "objective_blocks_in_bank": len(objective_ids),
        "model_id_occurrences": model_hits,
        "block_id_occurrences": block_hits,
        "distinct_model_ids_in_prompt": len(model_hits),
        "distinct_block_ids_in_prompt": len(block_hits),
        "catalog_listed_in_prompt": (
            len(model_hits) >= len(model_ids) and len(block_hits) >= len(block_ids)
        ),
        "has_search_tool": "search_model_library" in prompt,
        "has_describe_tool": "describe_model" in prompt,
        "has_catalog_formula": any(marker in prompt for marker in ("\\sum", "\\min", "\\max")),
    }


def audit_retrieval(keyword: str = "选址 容量") -> dict[str, Any]:
    """Return the two-stage retrieval view for a sample keyword query."""
    return {
        "keyword": keyword,
        "search": search_entries(keyword),
        "describe": describe_model("capacitated_facility_location"),
        "search_chars": len(search_entries(keyword)),
        "describe_chars": len(describe_model("capacitated_facility_location")),
    }


def audit() -> dict[str, Any]:
    return {
        "prompts": {mode: audit_prompt(mode) for mode in AGENT_MODES},
        "retrieval": audit_retrieval(),
    }


def render_audit(report: dict[str, Any] | None = None) -> str:
    report = report or audit()
    lines = ["# Context audit", ""]
    for mode, item in report["prompts"].items():
        lines.extend(
            [
                f"## {mode}",
                "",
                f"- prompt: {item['prompt_chars']} chars / {item['prompt_lines']} lines",
                f"- bank: {item['models_in_bank']} concrete models, "
                f"{item['families_in_bank']} families, {item['blocks_in_bank']} blocks",
                f"- model ids named in prompt: {item['distinct_model_ids_in_prompt']} "
                f"({item['model_id_occurrences'] or '0'})",
                f"- block ids named in prompt: {item['distinct_block_ids_in_prompt']} "
                f"({item['block_id_occurrences'] or '0'})",
                f"- full catalog in prompt: {item['catalog_listed_in_prompt']}",
                f"- retrieval tools named: search={item['has_search_tool']}, "
                f"describe={item['has_describe_tool']}",
                f"- catalog formula leaked: {item['has_catalog_formula']}",
                "",
            ]
        )
    retrieval = report["retrieval"]
    lines.extend(
        [
            "## Retrieval probe",
            "",
            f"query: `{retrieval['keyword']}`",
            "",
            "```text",
            retrieval["search"],
            "```",
            "",
            "```text",
            retrieval["describe"],
            "```",
            "",
        ]
    )
    return "\n".join(lines)


__all__ = ["audit", "audit_prompt", "audit_retrieval", "render_audit"]
