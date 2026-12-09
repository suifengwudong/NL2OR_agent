"""Tool: record a human decision on a pending proposal."""

from __future__ import annotations

import json
from pathlib import Path

from hamlet.core.tools import Tool

from core.proposals import ProposalStore
from utils.session import get_session


class ReviewProposalTool(Tool):
    """Approve or reject a what-if / composition proposal."""

    name = "review_proposal"
    description = (
        "Record the user's decision on a proposal created by what_if or compose_model. "
        "decision='approved' unlocks what_if(action='run_forward') or "
        "compose_model(proposal_id=..., apply=True); decision='rejected' closes it. "
        "Call only after the user has seen the proposal and explicitly approved/rejected it."
    )
    inputs = {
        "proposal_id": {
            "type": "string",
            "description": "proposal_… id returned by what_if/compose_model.",
        },
        "decision": {
            "type": "string",
            "description": "approved or rejected.",
        },
        "note": {
            "type": "string",
            "nullable": True,
            "description": "Optional user note recorded with the decision.",
        },
    }
    output_type = "string"

    def __init__(self, workspace_dir: str | Path | None = None) -> None:
        super().__init__()
        self._workspace: Path | None = Path(workspace_dir) if workspace_dir else None

    def forward(self, proposal_id: str, decision: str, note: str | None = None) -> str:
        try:
            proposal = ProposalStore(self._root()).decide(
                proposal_id, decision=str(decision).strip().lower(), note=note or ""
            )
        except (ValueError, FileNotFoundError) as exc:
            return json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False)
        return json.dumps(
            {
                "ok": True,
                "proposal_id": proposal.proposal_id,
                "status": proposal.status,
                "kind": proposal.kind,
                "summary": proposal.summary,
            },
            ensure_ascii=False,
            indent=2,
        )

    def _root(self) -> Path:
        return self._workspace if self._workspace is not None else get_session().workspace


__all__ = ["ReviewProposalTool"]
