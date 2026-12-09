"""Shared per-turn runtime for the CLI and the web UI.

The two interfaces differ only in how they present a turn. Session binding,
agent mode, conversation logging, output cleaning and artifact collection live
here so the same input produces the same session state in both places.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from core.answer_manifest import AnswerManifest
from core.output_format import expand_placeholders, format_agent_output
from core.validation import validate_answer
from utils.artifact_store import ArtifactError, ArtifactNotFound, ArtifactStore
from utils.session import get_session, resolve_session

from .nl2or_agent import apply_agent_mode

AgentFactory = Callable[[str], Any]
AgentGetter = Callable[[str, str], Any]


@dataclass(frozen=True)
class TurnEvent:
    """One visible agent step, independent of the UI framework."""

    kind: str  # plan | action | error
    title: str
    detail: str = ""
    step_number: int = 0
    tool_names: tuple[str, ...] = ()


def hydrate_agent_history(agent: Any, messages: list[dict[str, str]]) -> None:
    """Seed an empty agent memory with the visible user/assistant turns.

    The web UI restores the chat from ``conversation.jsonl``; a fresh agent in
    that session must see the same dialogue. Tool observations are not replayed,
    because replaying them would execute tools again.
    """
    from hamlet.core.memory import ActionStep, TaskStep
    from hamlet.core.monitoring import Timing

    memory = getattr(agent, "memory", None)
    steps = getattr(memory, "steps", None)
    if not isinstance(steps, list) or steps or not messages:
        return

    for entry in messages:
        role = entry.get("role")
        content = str(entry.get("content") or "").strip()
        if not content:
            continue
        if role == "user":
            steps.append(TaskStep(task=content))
        elif role == "assistant":
            steps.append(
                ActionStep(
                    step_number=len(steps) + 1,
                    timing=Timing(start_time=0.0, end_time=0.0),
                    model_output=content,
                    action_output=content,
                    is_final_answer=True,
                )
            )


@dataclass(frozen=True)
class TurnResult:
    """The outcome of one user turn, independent of the interface."""

    session_id: str
    answer: str
    error: str
    workspace: Path
    model_ready: bool
    code_files: tuple[Path, ...]


def _model_ready(session) -> bool:
    """True when the session has a model/patch artifact or a legacy model.json."""
    return ArtifactStore(session).has_models()


def _session_context(session) -> str:
    """Describe existing artifacts so a resumed agent does not ask for data again."""
    store = ArtifactStore(session)
    models = store.list_models(current_only=True)
    if not models:
        return ""
    baseline = store.get_baseline_model()
    lines = [
        "## Existing session context",
        "",
        "This is a resumed session. The following artifacts already exist; do not ask",
        "the user to restate the problem or the data. Reuse these ids with solve_ir /",
        "model_math / what_if.",
        "",
    ]
    if baseline is not None:
        ir = store.effective_ir(baseline)
        families = ", ".join(
            str(item.get("id")) for item in ir.get("problem_families") or [] if item.get("id")
        )
        objective = str((ir.get("objective") or {}).get("block_id") or "")
        lines.extend(
            [
                f"- baseline model: {baseline.name} (`{baseline.artifact_id}`), "
                f"kind={baseline.kind}, validation={baseline.validation_status}",
                f"  families: {families or '—'}; objective: {objective or '—'}",
            ]
        )
        baseline_solve = store.latest_solve_for_model(baseline.artifact_id)
        if baseline_solve is not None:
            lines.append(
                f"- baseline solve: {baseline_solve.name} (`{baseline_solve.artifact_id}`), "
                f"status={baseline_solve.status}, objective={baseline_solve.objective}"
            )
    else:
        lines.append("- no baseline model; recent model artifacts:")
    for model in models[-4:]:
        lines.append(
            f"  - {model.name} (`{model.artifact_id}`), kind={model.kind}, "
            f"validation={model.validation_status}"
        )
    return "\n".join(lines)


def _truncate(text: str, limit: int) -> str:
    text = text.strip()
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def _step_to_event(step: Any) -> TurnEvent | None:
    """Turn a HAMLET memory step into a compact UI event.

    The final answer step is skipped: the UI receives the expanded answer from
    ``TurnResult`` instead, so raw ``final_answer(...)`` calls never leak into
    the trace.
    """
    from hamlet.core.memory import ActionStep, PlanningStep

    if isinstance(step, PlanningStep):
        return TurnEvent(kind="plan", title="制定计划", detail=_truncate(step.plan, 2400))

    if not isinstance(step, ActionStep) or step.is_final_answer:
        return None

    tool_names = tuple(
        str(tool.name) for tool in (step.tool_calls or []) if getattr(tool, "name", "")
    )
    if tool_names:
        title = "调用工具 · " + "、".join(tool_names)
    elif step.code_action:
        title = "执行代码"
    else:
        title = "思考"

    parts: list[str] = []
    if step.model_output:
        parts.append("**模型输出**\n\n" + _truncate(str(step.model_output), 1200))
    if step.code_action:
        parts.append("**代码**\n\n```python\n" + _truncate(str(step.code_action), 1800) + "\n```")
    if step.observations:
        parts.append("**观察**\n\n```text\n" + _truncate(str(step.observations), 1800) + "\n```")
    if step.error:
        parts.append("**错误**\n\n" + _truncate(str(step.error), 800))

    return TurnEvent(
        kind="error" if step.error else "action",
        title=title,
        detail="\n\n".join(parts),
        step_number=int(getattr(step, "step_number", 0) or 0),
        tool_names=tool_names,
    )


def _run_streaming(
    agent: Any,
    message: str,
    on_event: Callable[[TurnEvent], None],
) -> Any:
    """Run the agent in streaming mode and report steps as they happen."""
    from hamlet.core.memory import FinalAnswerStep

    final_output: Any = None
    for step in agent.run(message, reset=False, stream=True):
        if isinstance(step, FinalAnswerStep) or type(step).__name__ == "FinalAnswerStep":
            final_output = step.output
            continue
        event = _step_to_event(step)
        if event is not None:
            on_event(event)

    if final_output is None:
        raise RuntimeError("agent 未返回最终答复")
    return final_output


_OBJECTIVE_CLAIM_RE = re.compile(r"Objective:\s*(-?\d+(?:\.\d+)?)")


def _check_objective_claims(raw_text: str, manifest: AnswerManifest, session: Any) -> None:
    """Reject a prose objective that does not match any solve this answer references."""
    store = ArtifactStore(session)
    objectives: list[float] = []
    for solve_id in manifest.solve_refs.values():
        try:
            solve = store.load_solve_artifact(solve_id)
        except ArtifactNotFound:
            continue
        if solve.objective is not None:
            objectives.append(float(solve.objective))
    report = validate_answer(
        raw_text,
        objective_values=objectives,
        referenced_solves=list(manifest.solve_refs.values()),
    )
    errors = [issue for issue in report["issues"] if issue["level"] == "error"]
    if errors:
        raise ValueError(errors[0]["message"])
    if _OBJECTIVE_CLAIM_RE.search(raw_text or "") and not objectives:
        raise ValueError("答复写了 Objective 数字，但本轮没有对应的求解结果；请先调用 solve_ir")


def _check_status_only_answer(raw_text: str, session: Any) -> None:
    """Reject a status sentence used as the final answer after a solve exists."""
    text = (raw_text or "").strip()
    if "正在求解" not in text:
        return
    if "[SOLVE_RESULT" in text or "[MODEL_MATH" in text:
        return
    if ArtifactStore(session).has_solves():
        raise ValueError(
            "已存在求解结果，但最终答复只有“正在求解”状态；请用 [SOLVE_RESULT] 给出完整结果"
        )


def _run_agent(
    active_agent: Any, message: str, on_event: Callable[[TurnEvent], None] | None
) -> str:
    if on_event is not None:
        raw = _run_streaming(active_agent, message, on_event)
    else:
        raw = active_agent.run(message, reset=False)
    return raw if isinstance(raw, str) else str(raw)


def _repair_prompt(exc: Exception) -> str:
    text = str(exc)
    if "Objective" in text:
        reason = "the Objective number in the answer does not match the solve result"
    else:
        reason = "the answer references a model or solve that is not linked"
    return (
        "Internal consistency check failed: "
        + reason
        + ". Fix it in this same turn, then answer again. "
        "Solve the exact model artifact you validated and reference that same artifact/solve. "
        "If you corrected the IR, use revise=True under the existing name; do not create a second "
        "model for the same problem. Copy the [RESULT] Objective value exactly. "
        "Do not mention this check or any internal ids in the final answer."
    )


def _log_turn_error(session: Any, exc: Exception) -> None:
    """Keep the internal failure on disk; the UI only sees a generic message."""
    try:
        path = Path(session.workspace) / "turn_errors.log"
        with path.open("a", encoding="utf-8") as handle:
            handle.write(f"{type(exc).__name__}: {exc}\n")
    except OSError:
        pass


def run_turn(
    message: str,
    *,
    session_id: str | None,
    mode: str,
    agent: Any | None = None,
    agent_factory: AgentFactory | None = None,
    get_agent: AgentGetter | None = None,
    on_event: Callable[[TurnEvent], None] | None = None,
) -> TurnResult:
    """Run one turn against the session identified by *session_id*.

    Exactly one of *agent*, *agent_factory* and *get_agent* is expected.
    ``get_agent`` is used by the web UI to reuse its per-session cache and
    receives ``(session_id, mode)`` so a lazily built agent starts in the
    mode the user actually selected; the CLI passes its single agent.

    When *on_event* is given the agent runs in streaming mode and each visible
    step is reported through the callback before the turn finishes.
    """
    providers = [
        name
        for name, value in (
            ("agent", agent),
            ("agent_factory", agent_factory),
            ("get_agent", get_agent),
        )
        if value is not None
    ]
    if len(providers) != 1:
        raise ValueError(
            "run_turn needs exactly one of agent, agent_factory, get_agent; "
            f"got {providers or 'none'}"
        )
    session = resolve_session(session_id)
    sid = session.session_id
    try:
        get_session(sid)
        ArtifactStore(session).set_approval_policy(
            "stepwise" if str(mode).strip().lower() == "interactive" else "end_to_end"
        )
        active_agent: Any = None
        if get_agent is not None:
            active_agent = get_agent(sid, mode)
        elif agent is not None:
            active_agent = agent
        elif agent_factory is not None:
            active_agent = agent_factory(mode)
        assert active_agent is not None

        hydrate_agent_history(active_agent, session.load_conversation())
        session_context = _session_context(session)
        if session_context:
            apply_agent_mode(active_agent, mode, session_context=session_context)
        else:
            apply_agent_mode(active_agent, mode)
        session.save_conversation_entry(role="user", content=message.strip())
        raw_text = _run_agent(active_agent, message.strip(), on_event)
        for attempt in range(2):
            try:
                _check_status_only_answer(raw_text, session)
                manifest = AnswerManifest(session_id=sid)
                answer = expand_placeholders(
                    format_agent_output(raw_text), session, manifest=manifest
                )
                _check_objective_claims(raw_text, manifest, session)
                session.save_conversation_entry(
                    role="assistant", content=answer, extra=manifest.entry_extra()
                )
                return TurnResult(
                    session_id=sid,
                    answer=answer,
                    error="",
                    workspace=session.workspace,
                    model_ready=_model_ready(session),
                    code_files=tuple(session.list_code_files()),
                )
            except (ArtifactError, ValueError) as exc:
                if attempt == 0:
                    raw_text = _run_agent(active_agent, _repair_prompt(exc), on_event)
                    continue
                raise
        raise RuntimeError("post-answer check did not return")
    except Exception as exc:  # noqa: BLE001
        _log_turn_error(session, exc)
        user_error = "这次没有生成可用的结果，请重试。"
        try:
            session.save_conversation_entry(role="assistant", content=f"[ERROR] {user_error}")
        except Exception:  # noqa: BLE001
            # The conversation log must not hide the original failure.
            pass
        return TurnResult(
            session_id=sid,
            answer="",
            error=user_error,
            workspace=session.workspace,
            model_ready=_model_ready(session),
            code_files=tuple(session.list_code_files()),
        )


__all__ = ["TurnEvent", "TurnResult", "hydrate_agent_history", "run_turn"]
