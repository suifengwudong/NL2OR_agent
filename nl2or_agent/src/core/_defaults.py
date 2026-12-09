"""Default data-file paths shared across core/ and tools/ modules."""

from __future__ import annotations

from pathlib import Path

PROJECT_ROOT: Path = Path(__file__).resolve().parents[2]

MODEL_BANK_PATH: Path = PROJECT_ROOT / "data" / "model_bank" / "models.json"
BLOCKS_CATALOG_PATH: Path = PROJECT_ROOT / "data" / "model_bank" / "constraint_blocks.json"
OBJECTIVE_CATALOG_PATH: Path = PROJECT_ROOT / "data" / "model_bank" / "objective_blocks.json"
WHAT_IF_PATTERNS_PATH: Path = PROJECT_ROOT / "data" / "model_bank" / "what_if_patterns.json"
