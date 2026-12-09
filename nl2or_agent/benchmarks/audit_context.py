"""Print the context audit used as evidence in issues/2026-12-09-what-if/context-audit.md.

Usage:
    uv run python benchmarks/audit_context.py
    uv run python benchmarks/audit_context.py --write ../report/context_audit.md
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from context_audit import audit, render_audit  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", action="store_true", help="print raw JSON")
    parser.add_argument("--write", type=Path, default=None, help="write markdown to this path")
    args = parser.parse_args()
    report = audit()
    text = json.dumps(report, ensure_ascii=False, indent=2) if args.json else render_audit(report)
    if args.write:
        args.write.parent.mkdir(parents=True, exist_ok=True)
        args.write.write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
