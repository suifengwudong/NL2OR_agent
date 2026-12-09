"""Audit the model bank and print its maintenance/modelling richness.

Usage:
    uv run python benchmarks/library_audit.py
    uv run python benchmarks/library_audit.py --json
    uv run python benchmarks/library_audit.py --write ../report/library_richness.md
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from src.core.library_audit import render_richness_report, richness_report  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--write", type=Path, default=None)
    parser.add_argument(
        "--candidates", action="store_true", help="list every composition candidate"
    )
    args = parser.parse_args()
    report = richness_report()
    if args.json:
        text = json.dumps(report, ensure_ascii=False, indent=2)
    else:
        text = render_richness_report(report)
        if args.candidates:
            text += "\n## Candidates\n\n"
            text += "\n".join(
                f"- {item['label']} ({item['kind']})" for item in report["candidates"]
            )
            text += "\n"
    if args.write:
        args.write.parent.mkdir(parents=True, exist_ok=True)
        args.write.write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
