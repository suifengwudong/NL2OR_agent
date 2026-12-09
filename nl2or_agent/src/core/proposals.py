"""Human-in-the-loop proposals.

A proposal is the boundary between *analysis* and *application*.  Analysis
(planning a scenario sweep, searching for an inverse change, composing a new
model) is read-only with respect to the baseline; applying it creates model /
solve artifacts.  The proposal records what the agent intends to do, what the
validator said about it, and who approved it.

Turn-based approval is deliberate: HAMLET tools are synchronous, so blocking
inside a tool would freeze the UI.  Instead the agent writes a proposal, the
user replies "批准 proposal_…", and the next turn calls ``review_proposal``.
"""

from __future__ import annotations

import json
import os
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_PROPOSAL_PREFIX = "proposal_"
STEPWISE = "stepwise"
END_TO_END = "end_to_end"


def policy_for_mode(mode: str) -> str:
    """Map the user-facing agent mode to the structured approval policy."""
    return STEPWISE if str(mode).strip().lower() == "interactive" else END_TO_END


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _atomic_write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


@dataclass
class Proposal:
    proposal_id: str
    kind: str  # forward_what_if | model_generation | library_promotion
    status: str  # pending | approved | rejected | applied
    created_at: str
    summary: str
    payload: dict[str, Any] = field(default_factory=dict)
    base_model_id: str | None = None
    validation: dict[str, Any] = field(default_factory=dict)
    decision: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Proposal":
        return cls(
            proposal_id=str(data["proposal_id"]),
            kind=str(data.get("kind") or "unknown"),
            status=str(data.get("status") or "pending"),
            created_at=str(data.get("created_at") or ""),
            summary=str(data.get("summary") or ""),
            payload=dict(data.get("payload") or {}),
            base_model_id=(str(data["base_model_id"]) if data.get("base_model_id") else None),
            validation=dict(data.get("validation") or {}),
            decision=dict(data.get("decision") or {}),
        )


class ProposalStore:
    """Flat ``artifacts/proposal_<id>.json`` store, next to model/solve files."""

    def __init__(self, workspace: str | Path) -> None:
        self.root = Path(workspace) / "artifacts"

    def _path(self, proposal_id: str) -> Path:
        if not proposal_id.startswith(_PROPOSAL_PREFIX):
            raise ValueError("proposal_id 必须以 proposal_ 开头")
        return self.root / f"{proposal_id}.json"

    def create(
        self,
        *,
        kind: str,
        summary: str,
        payload: dict[str, Any],
        base_model_id: str | None = None,
        validation: dict[str, Any] | None = None,
    ) -> Proposal:
        proposal = Proposal(
            proposal_id=f"{_PROPOSAL_PREFIX}{uuid.uuid4().hex[:8]}",
            kind=kind,
            status="pending",
            created_at=_now(),
            summary=summary,
            payload=payload,
            base_model_id=base_model_id,
            validation=dict(validation or {}),
        )
        _atomic_write(self._path(proposal.proposal_id), proposal.to_dict())
        return proposal

    def load(self, proposal_id: str) -> Proposal:
        path = self._path(proposal_id)
        if not path.is_file():
            raise FileNotFoundError(f"方案 {proposal_id} 不存在")
        data = json.loads(path.read_text(encoding="utf-8"))
        return Proposal.from_dict(data)

    def list(self, *, status: str | None = None) -> list[Proposal]:
        items: list[Proposal] = []
        for path in sorted(self.root.glob(f"{_PROPOSAL_PREFIX}*.json")):
            try:
                proposal = Proposal.from_dict(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError):
                continue
            if status is None or proposal.status == status:
                items.append(proposal)
        return items

    def decide(self, proposal_id: str, *, decision: str, note: str = "") -> Proposal:
        if decision not in {"approved", "rejected"}:
            raise ValueError("decision 必须是 approved 或 rejected")
        proposal = self.load(proposal_id)
        proposal.status = decision
        proposal.decision = {"at": _now(), "note": note, "decision": decision}
        _atomic_write(self._path(proposal_id), proposal.to_dict())
        return proposal

    def mark_applied(
        self, proposal_id: str, *, artifact_id: str, allow_pending: bool = False
    ) -> Proposal:
        proposal = self.load(proposal_id)
        if proposal.status == "pending" and allow_pending:
            proposal.status = "approved"
            proposal.decision = {
                **proposal.decision,
                "decision": "approved",
                "note": "automatic end_to_end policy",
                "at": _now(),
            }
        if proposal.status != "approved":
            raise ValueError(f"方案 {proposal_id} 尚未批准，不能应用")
        proposal.status = "applied"
        proposal.decision = {
            **proposal.decision,
            "applied_at": _now(),
            "artifact_id": artifact_id,
        }
        _atomic_write(self._path(proposal_id), proposal.to_dict())
        return proposal


def create_proposal(
    workspace: str | Path, *, kind: str, summary: str, payload: dict[str, Any], **kwargs: Any
) -> Proposal:
    return ProposalStore(workspace).create(kind=kind, summary=summary, payload=payload, **kwargs)


def load_proposal(workspace: str | Path, proposal_id: str) -> Proposal:
    return ProposalStore(workspace).load(proposal_id)


def require_approved(
    workspace: str | Path, proposal_id: str, *, allow_pending: bool = False
) -> Proposal:
    proposal = ProposalStore(workspace).load(proposal_id)
    if proposal.status == "pending" and allow_pending:
        return proposal
    if proposal.status not in {"approved", "applied"}:
        raise ValueError(
            f"方案 {proposal_id} 当前状态是 {proposal.status}；"
            "请先把方案展示给用户，得到批准后调用 review_proposal"
        )
    return proposal


__all__ = [
    "END_TO_END",
    "Proposal",
    "ProposalStore",
    "STEPWISE",
    "create_proposal",
    "load_proposal",
    "policy_for_mode",
    "require_approved",
]
