"""Location-problem coverage checklist.

The checklist lives in ``benchmarks/location_coverage.json``.  This script
checks every entry against the actual model bank:

- ``template``: listed models exist and are executable;
- ``composable``: a candidate composition adds the required blocks;
- ``component``: listed blocks exist and are executable;
- ``unsupported``: reported as a known gap.

Usage:
    uv run python benchmarks/location_coverage.py
    uv run python benchmarks/location_coverage.py
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from core.block_model import CONSTRAINT_BUILDERS, OBJECTIVE_BUILDERS  # noqa: E402
from core.ir_catalog import load_block_catalog, load_model_bank  # noqa: E402
from core.library_audit import candidate_compositions  # noqa: E402


def _checklist() -> list[dict]:
    import json

    path = Path(__file__).parent / "location_coverage.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema_version") != 2:
        raise ValueError("location_coverage.json schema_version must be 2")
    return list(data.get("items") or [])


def _executable_model(model: dict, bank: dict) -> bool:
    model_id = str(model["id"])
    blocks = list(bank["effective_blocks"].get(model_id, []))
    objective = model.get("objective_block")
    return all(b in CONSTRAINT_BUILDERS for b in blocks) and objective in OBJECTIVE_BUILDERS


def audit() -> dict:
    bank = load_model_bank()
    catalog = load_block_catalog()
    items = _checklist()
    candidates = candidate_compositions()
    rows: list[dict] = []
    for item in items:
        level = str(item.get("level") or "")
        status = "ok"
        detail = ""
        if level == "template":
            missing = [mid for mid in item.get("models") or [] if mid not in bank["by_id"]]
            unexecutable = [
                mid
                for mid in item.get("models") or []
                if mid in bank["by_id"] and not _executable_model(bank["by_id"][mid], bank)
            ]
            if missing or unexecutable:
                status = "bad"
                detail = f"missing={missing}, unexecutable={unexecutable}"
            else:
                detail = ", ".join(item.get("models") or [])
        elif level == "component":
            missing = [bid for bid in item.get("blocks") or [] if bid not in catalog["by_id"]]
            unexecutable = [
                bid for bid in item.get("blocks") or [] if bid not in CONSTRAINT_BUILDERS
            ]
            if missing or unexecutable:
                status = "bad"
                detail = f"missing={missing}, unexecutable={unexecutable}"
        elif level == "composable":
            base = item.get("base_model")
            needed = set(item.get("blocks") or [])
            found = any(
                c["base_model"] == base and needed.issubset(set(c.get("added_blocks") or []))
                for c in candidates
            )
            status = "ok" if found else "gap"
            detail = f"base={base}, blocks={sorted(needed)}"
        elif level == "unsupported":
            status = "gap"
            detail = str(item.get("reason") or "")
        rows.append({**item, "status": status, "detail": detail})

    summary = {
        "template": sum(1 for r in rows if r["level"] == "template"),
        "component": sum(1 for r in rows if r["level"] == "component"),
        "composable": sum(1 for r in rows if r["level"] == "composable"),
        "unsupported": sum(1 for r in rows if r["level"] == "unsupported"),
        "ok": sum(1 for r in rows if r["status"] == "ok"),
        "gap": sum(1 for r in rows if r["status"] == "gap"),
        "bad": sum(1 for r in rows if r["status"] == "bad"),
    }
    return {"rows": rows, "summary": summary}


def render(report: dict) -> str:
    rows = report["rows"]
    summary = report["summary"]
    lines = [
        "# Location 模型库覆盖清单",
        "",
        f"- template：{summary['template']} 项",
        f"- component：{summary['component']} 项",
        f"- composable：{summary['composable']} 项",
        f"- unsupported：{summary['unsupported']} 项",
        f"- 检查结果：ok={summary['ok']}，gap={summary['gap']}，bad={summary['bad']}",
        "",
        "| 问题 | 级别 | 状态 | 说明 |",
        "|---|---|---|---|",
    ]
    for row in rows:
        lines.append(f"| {row['name']} | {row['level']} | {row['status']} | {row['detail']} |")
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", type=Path, default=None)
    args = parser.parse_args()
    report = audit()
    text = render(report)
    if args.write:
        args.write.parent.mkdir(parents=True, exist_ok=True)
        args.write.write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
