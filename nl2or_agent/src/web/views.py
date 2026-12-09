"""Session-backed views for the web UI: 模型对照与代码文件.

Rendering and data access only. Each function reads the session identified by
``sid`` and returns either a Markdown document or plain data for the NiceGUI
layer; agent lifetime and the turn pipeline live in ``web/app.py``.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from core.answer_manifest import latest_answer_manifest
from core.ir_catalog import load_block_catalog, load_model_bank
from core.model_document import render_model_document
from core.proposals import ProposalStore
from utils.artifact_store import ArtifactNotFound, ArtifactStore, ModelArtifact, SolveArtifact
from utils.session import Session


def get_workspace_files(sid: str) -> str:
    """List solver files from all sessions on disk."""
    sessions = Session.list_all()
    if not sessions:
        return "(no sessions yet)"
    lines: list[str] = []
    for sid_iter in reversed(sessions):
        session = Session.load(sid_iter)
        if session is None:
            continue
        files = session.list_code_files()
        if files:
            marker = " ← 当前" if sid_iter == sid else ""
            lines.append(f"   [{sid_iter[:8]}]{marker}")
            lines.extend(f"      {f.name}" for f in files)
    return "\n".join(lines) or "(no solver files yet)"


# ---------------------------------------------------------------------------
# Model view: 归一化 IR 与模板要求的对照
# ---------------------------------------------------------------------------


def _fmt_value(value: Any) -> str:
    """Render a parameter value compactly."""
    if isinstance(value, list):
        if value and isinstance(value[0], list):
            return f"{len(value)}x{len(value[0])} 矩阵"
        return f"列表({len(value)})"
    if isinstance(value, dict):
        return f"对象({len(value)} 键)"
    return str(value)


def _fmt_params(params: dict) -> str:
    if not params:
        return "—"
    return "、".join(f"{k}={_fmt_value(v)}" for k, v in params.items())


def render_unvalidated_view(artifact: ModelArtifact) -> str:
    """Report for a direct file that never went through validate_problem_ir."""
    source = artifact.source or {}
    return "\n".join(
        [
            f"### 模型文件：{artifact.name}（未校验）",
            "",
            f"- Artifact ID：`{artifact.artifact_id}`",
            f"- 来源：{source.get('path') or source.get('type') or '直接写入'}",
            "",
            "该文件不是 `validate_problem_ir` 生成的模型报告，",
            "无法给出约束块对照、骨架校验或数学模型。",
        ]
    )


def render_model_view(
    payload: dict | None,
    *,
    artifact: ModelArtifact | None = None,
    is_baseline: bool = False,
    linked_solves: list[SolveArtifact] | None = None,
    effective_ir: dict | None = None,
    base_model: ModelArtifact | None = None,
    decorate: bool = False,
) -> str:
    """Markdown comparison between the validated IR and the template requirement.

    ``decorate=True`` adds emoji status markers for the NiceGUI view; the plain
    text stays available for tests and machine-readable callers.
    """
    if (
        artifact is not None
        and artifact.kind not in {"parameter_patch", "legacy"}
        and artifact.report is None
    ):
        return render_unvalidated_view(artifact)
    if not payload:
        return "### 尚未解析\n提交问题后，这里显示归一化后的 Problem IR 与模板要求的对照。"

    report = payload.get("report") or {}
    if artifact is not None and artifact.kind == "parameter_patch":
        report = {**(artifact.validation or {}), **report}
    ir = effective_ir or report.get("normalized_ir") or {}
    skeleton = report.get("skeleton") or {}
    families = ir.get("problem_families") or []
    entities = ir.get("entities") or {}
    objective = ir.get("objective") or {}
    present = {b["block_id"]: b for b in ir.get("constraint_blocks") or []}
    required = list(skeleton.get("required_blocks") or [])
    missing = set(skeleton.get("missing_required_blocks") or [])
    substituted = set(skeleton.get("substituted_blocks") or [])
    inconsistent = set(skeleton.get("inconsistent_blocks") or [])

    catalog = load_block_catalog()["by_id"] if decorate else {}
    bank = load_model_bank()["by_id"] if decorate else {}

    def block_label(block_id: str) -> str:
        if not decorate:
            return f"`{block_id}`"
        return str((catalog.get(block_id) or {}).get("name") or block_id)

    def family_label(family_id: str) -> str:
        if not decorate:
            return str(family_id)
        return str((bank.get(str(family_id)) or {}).get("name") or family_id)

    lines: list[str] = []
    verdict = "✅ 校验通过" if report.get("valid") else "❌ 校验未通过"
    if not decorate:
        verdict = "校验通过" if report.get("valid") else "校验未通过"
    if artifact is not None:
        lines.append(f"### 模型报告：{artifact.name}（{verdict}）")
        lines.append("")
        kind_label = (
            "baseline（当前基准）"
            if is_baseline
            else {
                "parameter_patch": "数据情景（参数）",
                "scenario": "模型修改（结构）",
                "legacy": "旧版模型",
            }.get(artifact.kind, artifact.kind)
        )
        lines.append(f"- 类型：{kind_label}")
        if not decorate:
            lines.append(f"- Artifact ID：`{artifact.artifact_id}`")
            lines.append(f"- 版本：v{artifact.revision}")
            lines.append(f"- 保存时间：{artifact.saved_at}")
            lines.append(f"- 指纹：`{artifact.fingerprint}`")
            if artifact.kind == "parameter_patch":
                base_label = base_model.name if base_model is not None else "未知"
                base_id = (
                    artifact.base_model_ref.artifact_id
                    if artifact.base_model_ref is not None
                    else "—"
                )
                lines.append(f"- 基座：{base_label}（`{base_id}`）")
                overrides = artifact.overrides or {}
                rendered = ", ".join(f"{key}={value!r}" for key, value in overrides.items())
                lines.append(f"- 参数覆盖：{rendered or '—'}")
    else:
        lines.append(f"### 模型对照（{verdict}）")
    lines.append("")
    lines.append(
        f"- 问题族：{', '.join(family_label(str(f.get('id'))) for f in families) or '未声明'}"
    )
    size_i = (entities.get("I") or {}).get("size")
    size_j = (entities.get("J") or {}).get("size")
    lines.append(
        f"- 索引集合：|I| = {size_i if size_i else '未声明'}，|J| = {size_j if size_j else '未声明'}"
    )
    lines.append("")

    lines.append("**约束块：模板要求 与 IR 实际**")
    lines.append("")
    if required:
        lines.append("| 约束块 | 状态 | 参数 |")
        lines.append("|--------|------|------|")
        for block_id in required:
            if block_id in present:
                status = "命中"
            elif block_id in substituted:
                status = "被同类别可选块替代"
            elif block_id in missing:
                status = "缺失"
            else:
                status = "未出现"
            if decorate:
                status = {
                    "命中": "✅ 命中",
                    "被同类别可选块替代": "⚠️ 被同类别可选块替代",
                    "缺失": "❌ 缺失",
                    "未出现": "➖ 未出现",
                }.get(status, status)
            lines.append(
                f"| {block_label(block_id)} | {status} | "
                f"{_fmt_params(present.get(block_id, {}).get('parameters') or {})} |"
            )
    else:
        lines.append("（未声明问题族，无法与模板对照）")
    for block_id, entry in present.items():
        if block_id in required:
            continue
        note = "与声明的族不一致" if block_id in inconsistent else "模板未要求"
        prefix = "➕ " if decorate else ""
        lines.append(
            f"| {block_label(block_id)} | {prefix}额外（{note}） | "
            f"{_fmt_params(entry.get('parameters') or {})} |"
        )
    lines.append("")

    lines.append("**目标函数**")
    lines.append("")
    objective_id = str(objective.get("block_id") or "")
    objective_sense = str(objective.get("sense") or "")
    if decorate:
        objective_sense = {
            "minimize": "最小化",
            "maximize": "最大化",
        }.get(objective_sense, objective_sense or "未声明")
    lines.append(
        f"- 目标块：{block_label(objective_id) if objective_id else '未声明'}"
        f"（方向 {objective_sense or '未声明'}，"
        f"{'在库中' if skeleton.get('objective_in_catalog') else '库外目标'}）"
    )
    unbound = skeleton.get("unbound_objective_params") or []
    if unbound:
        lines.append(f"- 未绑定参数：{', '.join(unbound)}")
    lines.append("")

    custom = ir.get("custom_constraints") or []
    missing_data = ir.get("missing_data") or []
    if custom or missing_data:
        lines.append("**库外规则与缺失数据**")
        lines.append("")
        for item in custom:
            lines.append(f"- {'📌 ' if decorate else ''}自定义约束：{item}")
        for item in missing_data:
            lines.append(f"- {'❓ ' if decorate else ''}缺失数据：{item}")
        lines.append("")

    errors = report.get("errors") or []
    warnings = report.get("warnings") or []
    if errors or warnings:
        lines.append("**校验信息**")
        lines.append("")
        for message in errors:
            lines.append(f"- {'❌ ' if decorate else ''}错误：{message}")
        for message in warnings:
            lines.append(f"- {'⚠️ ' if decorate else ''}提示：{message}")
        lines.append("")

    if ir:
        lines.append(render_model_document(ir))

    if artifact is not None:
        lines.append("")
        lines.append("**关联求解**")
        lines.append("")
        solves = linked_solves or []
        if not solves:
            lines.append("尚未求解。")
        elif decorate:
            lines.append("| 求解 | 状态 | 目标值 |")
            lines.append("|------|------|-------:|")
            for solve in solves:
                objective = (
                    solve.objective
                    if solve.status == "Optimal" and solve.objective is not None
                    else "—"
                )
                status = {
                    "Optimal": "最优",
                    "Infeasible": "不可行",
                    "Unbounded": "无界",
                    "Not Solved": "未求解",
                }.get(solve.status, solve.status)
                lines.append(f"| {solve.name} | {status} | {objective} |")
        else:
            lines.append("| 求解 | 状态 | 目标值 | 时间 |")
            lines.append("|------|------|-------:|------|")
            for solve in solves:
                objective = (
                    solve.objective
                    if solve.status == "Optimal" and solve.objective is not None
                    else "—"
                )
                lines.append(
                    f"| `{solve.artifact_id}` | {solve.status} | {objective} | {solve.saved_at} |"
                )
    return "\n".join(lines)


def render_model_json(payload: dict | None) -> str:
    """Normalized IR as pretty JSON (the machine-readable model of record)."""
    if not payload:
        return ""
    normalized = (payload.get("report") or {}).get("normalized_ir") or {}
    return json.dumps(normalized, ensure_ascii=False, indent=2)


def _imported_json(artifact: ModelArtifact) -> str:
    path = (artifact.source or {}).get("path")
    if not path:
        return ""
    try:
        return Path(str(path)).read_text(encoding="utf-8")
    except OSError:
        return ""


def render_model_summary(store: ArtifactStore, *, selected_id: str | None = None) -> str:
    """Session-level artifact summary: one row per current logical model."""
    models = store.list_models(current_only=True)
    if not models:
        return ""
    baseline = store.get_baseline_model()
    baseline_id = baseline.artifact_id if baseline is not None else None
    models = sorted(models, key=lambda item: (item.artifact_id != baseline_id, item.saved_at))
    solved = 0
    unvalidated = 0
    patch_count = 0
    rows: list[str] = []
    for model in models:
        solves = store.find_solves_by_model(model.artifact_id)
        if solves:
            solved += 1
        if model.validation_status != "valid":
            unvalidated += 1
        if model.is_patch:
            patch_count += 1
        latest = solves[-1] if solves else None
        solve_text = latest.status if latest is not None else "尚未求解"
        objective = (
            latest.objective
            if latest is not None and latest.status == "Optimal" and latest.objective is not None
            else "—"
        )
        selected_versions = {
            version.artifact_id for version in store.list_model_versions(model.name)
        }
        marker = (
            " **← 当前**"
            if selected_id == model.artifact_id or selected_id in selected_versions
            else ""
        )
        kind_label = (
            "当前基准"
            if model.artifact_id == baseline_id
            else {
                "parameter_patch": "数据情景（参数）",
                "scenario": "模型修改（结构）",
                "legacy": "旧版模型",
            }.get(model.kind, model.kind)
        )
        rows.append(
            f"| {model.name}{marker} | {kind_label} | {model.validation_status} | "
            f"{solve_text} | {objective} | {model.saved_at} |"
        )
    unassociated = [item for item in store.list_solves() if item.model_ref is None]
    lines = [
        f"### 会话模型（{len(models)} 个，其中补丁 {patch_count}，已求解 {solved}，"
        f"未关联 {len(unassociated)}，未校验 {unvalidated}）",
        "",
        "| 模型 | 类型 | 校验 | 求解 | 目标值 | 时间 |",
        "|------|------|------|------|-------:|------|",
        *rows,
    ]
    if unassociated:
        lines.extend(
            [
                "",
                "**未关联求解**（IR 与已校验模型不一致，未强行关联）",
                "",
                "| 求解 | 状态 | 目标值 | 时间 |",
                "|------|------|-------:|------|",
            ]
        )
        for solve in unassociated:
            objective = (
                solve.objective
                if solve.status == "Optimal" and solve.objective is not None
                else "—"
            )
            lines.append(
                f"| `{solve.artifact_id}`（{solve.name}） | {solve.status} | "
                f"{objective} | {solve.saved_at} |"
            )
    proposals = ProposalStore(store.workspace).list()
    if proposals:
        lines.extend(
            [
                "",
                "**待审方案**（HITL：批准后才执行）",
                "",
                "| 方案 | 类型 | 状态 | 摘要 |",
                "|------|------|------|------|",
            ]
        )
        for proposal in proposals[-8:]:
            lines.append(
                f"| `{proposal.proposal_id}` | {proposal.kind} | {proposal.status} | "
                f"{proposal.summary} |"
            )
    return "\n".join(lines)


def _default_model(store: ArtifactStore, models: list[ModelArtifact]) -> ModelArtifact:
    manifest = latest_answer_manifest(store)
    if manifest is not None:
        for artifact_id in manifest.model_refs.values():
            try:
                return store.load_model_artifact(artifact_id)
            except ArtifactNotFound:
                continue
    baseline = store.get_baseline_model()
    return baseline if baseline is not None else models[0]


def _existing_session(sid: str | None) -> Session | None:
    """Load a session without creating one for the placeholder id."""
    if not sid or sid == "0":
        return None
    return Session.load(sid)


def get_model_state(
    sid: str,
    name: str | None = None,
    *,
    decorate: bool = False,
    include_summary: bool = True,
) -> tuple[str, str]:
    """Read the selected model/patch artifact (or legacy model.json) and render it."""
    session = _existing_session(sid)
    if session is None:
        return render_model_view(None, decorate=decorate), ""
    store = ArtifactStore(session)
    models = store.list_models(current_only=True)
    if not models:
        payload = session.load_model()
        return (
            render_model_view(payload, decorate=decorate),
            render_model_json(payload),
        )

    if name:
        try:
            selected = store.resolve_model(name)
        except ArtifactNotFound as exc:
            return f"### 未找到模型\n\n{exc}", ""
    else:
        selected = _default_model(store, models)

    solves = store.find_solves_by_model(selected.artifact_id)
    baseline = store.get_baseline_model()
    is_baseline = baseline is not None and baseline.artifact_id == selected.artifact_id
    if selected.kind == "parameter_patch":
        effective_ir = store.effective_ir(selected)
        base_model = (
            store.load_model_artifact(selected.base_model_ref.artifact_id)
            if selected.base_model_ref is not None
            else None
        )
        detail = render_model_view(
            {"report": selected.validation or {}},
            artifact=selected,
            is_baseline=is_baseline,
            linked_solves=solves,
            effective_ir=effective_ir,
            base_model=base_model,
            decorate=decorate,
        )
        raw = json.dumps(effective_ir, ensure_ascii=False, indent=2)
    elif selected.report is None:
        detail = render_unvalidated_view(selected)
        raw = ""
    else:
        detail = render_model_view(
            {"report": selected.report},
            artifact=selected,
            is_baseline=is_baseline,
            linked_solves=solves,
            decorate=decorate,
        )
        raw = render_model_json({"report": selected.report})
    if not include_summary:
        return detail, raw
    summary = render_model_summary(store, selected_id=selected.artifact_id)
    return f"{summary}\n\n{detail}", raw


def model_summary_markdown(sid: str, selected_id: str | None = None) -> str:
    """Session artifact summary table for the model tab's disclosure."""
    session = _existing_session(sid)
    if session is None:
        return ""
    return render_model_summary(ArtifactStore(session), selected_id=selected_id)


def model_overview(sid: str) -> dict[str, Any]:
    """Session-level counters for the model tab's stat cards."""
    empty = {
        "has_session": False,
        "count": 0,
        "patches": 0,
        "solved": 0,
        "unvalidated": 0,
        "unassociated": 0,
        "legacy": False,
        "baseline_name": None,
    }
    session = _existing_session(sid)
    if session is None:
        return empty

    store = ArtifactStore(session)
    models = store.list_models(current_only=True)
    if not models:
        payload = session.load_model()
        if payload is None:
            return {**empty, "has_session": True}
        report = payload.get("report") or {}
        return {
            **empty,
            "has_session": True,
            "count": 1,
            "solved": 1 if session.solve_result_file.is_file() else 0,
            "unvalidated": 0 if report.get("valid") else 1,
            "legacy": True,
            "baseline_name": "baseline",
        }

    baseline = store.get_baseline_model()
    solved = sum(1 for model in models if store.find_solves_by_model(model.artifact_id))
    return {
        "has_session": True,
        "count": len(models),
        "patches": sum(1 for model in models if model.is_patch),
        "solved": solved,
        "unvalidated": sum(1 for model in models if model.validation_status != "valid"),
        "unassociated": sum(1 for solve in store.list_solves() if solve.model_ref is None),
        "legacy": False,
        "baseline_name": baseline.name if baseline is not None else None,
    }


def selected_model_info(sid: str, name: str | None = None) -> dict[str, Any] | None:
    """Metadata for the model detail header (or None when nothing is selected)."""
    session = _existing_session(sid)
    if session is None:
        return None
    store = ArtifactStore(session)
    models = store.list_models(current_only=True)
    if not models:
        payload = session.load_model()
        if payload is None:
            return None
        report = payload.get("report") or {}
        return {
            "artifact_id": "legacy",
            "name": "baseline",
            "kind": "legacy",
            "kind_label": "legacy",
            "revision": 1,
            "saved_at": str(payload.get("saved_at") or ""),
            "fingerprint": "",
            "validation_status": "valid" if report.get("valid") else "invalid",
            "is_baseline": True,
            "is_patch": False,
            "base_name": None,
            "overrides": {},
        }

    try:
        selected = store.resolve_model(name) if name else _default_model(store, models)
    except ArtifactNotFound:
        return None
    baseline = store.get_baseline_model()
    is_baseline = baseline is not None and baseline.artifact_id == selected.artifact_id
    base_name = None
    if selected.is_patch and selected.base_model_ref is not None:
        try:
            base_name = store.load_model_artifact(selected.base_model_ref.artifact_id).name
        except ArtifactNotFound:
            base_name = selected.base_model_ref.name
    return {
        "artifact_id": selected.artifact_id,
        "name": selected.name,
        "kind": selected.kind,
        "kind_label": "baseline（当前基准）" if is_baseline else selected.kind,
        "revision": selected.revision,
        "saved_at": selected.saved_at,
        "fingerprint": selected.fingerprint,
        "validation_status": selected.validation_status,
        "is_baseline": is_baseline,
        "is_patch": selected.is_patch,
        "base_name": base_name,
        "overrides": dict(selected.overrides or {}),
    }


def list_model_choices(sid: str) -> dict[str, Any]:
    """Refresh the model dropdown; every version is selectable, baseline first."""
    session = _existing_session(sid)
    if session is None:
        return {"choices": [], "value": None}
    store = ArtifactStore(session)
    baseline = store.get_baseline_model()
    baseline_id = baseline.artifact_id if baseline is not None else None
    names = sorted({model.name for model in store.list_models(current_only=True)})
    current_ids = {
        name: (model.artifact_id if (model := store.get_current_model(name)) else "")
        for name in names
    }
    names.sort(key=lambda value: (current_ids[value] != baseline_id, value))
    choices: list[tuple[str, str]] = []
    for name in names:
        versions = store.list_model_versions(name)
        current = versions[-1] if versions else None
        for artifact in versions:
            kind_label = "baseline" if artifact.artifact_id == baseline_id else artifact.kind
            marker = (
                " ← 当前"
                if current is not None and artifact.artifact_id == current.artifact_id
                else ""
            )
            choices.append(
                (f"{name} v{artifact.revision}{marker}（{kind_label}）", artifact.artifact_id)
            )
    if not choices:
        if session.load_model() is not None:
            return {
                "choices": [("baseline v1（legacy）", "baseline")],
                "value": "baseline",
            }
        return {"choices": [], "value": None}
    default = _default_model(store, store.list_models(current_only=True)).artifact_id
    return {"choices": choices, "value": default}


def _open_directory(path: Path) -> None:
    """Open *path* in the platform file manager."""
    if sys.platform == "win32":
        os.startfile(str(path))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


def open_model_session(sid: str) -> str:
    """Open the session workspace that holds model artifacts and solver scripts."""
    session = Session.load(sid) if sid and sid != "0" else None
    if session is None:
        return "当前会话尚未创建。"
    if not session.model_file.is_file() and not _artifact_model_count(session):
        return "当前会话尚未生成模型。"
    try:
        _open_directory(session.workspace)
    except OSError as exc:
        return f"无法打开会话目录：{exc}"
    return f"已打开模型会话目录：{session.workspace}"


# ---------------------------------------------------------------------------
# History view: previous sessions and their visible conversation
# ---------------------------------------------------------------------------


def _artifact_model_count(session: Session) -> int:
    """Count model/patch files on disk; legacy model.json counts as one."""
    artifacts = session.workspace / "artifacts"
    count = len(list(artifacts.glob("model_*.json")))
    count += len(list(artifacts.glob("patch_*.json")))
    if count == 0 and session.model_file.is_file():
        count = 1
    return count


def _artifact_solve_count(session: Session) -> int:
    """Count solve files on disk; legacy solve_result.json counts as one."""
    artifacts = session.workspace / "artifacts"
    count = len(list(artifacts.glob("solve_*.json")))
    if count == 0 and session.solve_result_file.is_file():
        count = 1
    return count


def history_items() -> list[dict[str, Any]]:
    """Structured history entries, newest activity first.

    Only sessions with a visible conversation are listed; artifact-only
    directories are not conversations and would clutter the sidebar.
    """
    items: list[dict[str, Any]] = []
    for sid in Session.list_all():
        session = Session.load(sid)
        if session is None:
            continue
        messages = session.load_conversation()
        if not messages:
            continue
        try:
            activity = session.last_conversation_activity() or session.last_activity()
        except OSError:
            continue
        code_files = session.list_code_files()
        preview = next(
            (
                str(message.get("content") or "")
                for message in messages
                if message.get("role") == "user"
            ),
            "",
        )
        preview = " ".join(preview.split())
        if len(preview) > 80:
            preview = preview[:79] + "…"
        items.append(
            {
                "sid": sid,
                "activity": activity,
                "stamp": datetime.fromtimestamp(activity).strftime("%Y-%m-%d %H:%M"),
                "short_stamp": datetime.fromtimestamp(activity).strftime("%m-%d %H:%M"),
                "message_count": len(messages),
                "model_count": _artifact_model_count(session),
                "solve_count": _artifact_solve_count(session),
                "code_count": len(code_files),
                "preview": preview or "（无文本）",
            }
        )
    items.sort(key=lambda item: item["activity"], reverse=True)
    return items


def history_choices() -> list[tuple[str, str]]:
    """Return ``(label, session_id)`` pairs, newest activity first."""
    choices: list[tuple[str, str]] = []
    for item in history_items():
        model_label = f"✓×{item['model_count']}" if item["model_count"] else "—"
        label = (
            f"{item['stamp']} · {item['sid'][:8]} · {item['message_count']} 条对话 · "
            f"模型 {model_label} · 求解 {item['solve_count']} · "
            f"代码 {item['code_count']}"
        )
        choices.append((label, item["sid"]))
    return choices


def refresh_history_choices() -> dict[str, Any]:
    """Refresh the history dropdown from disk."""
    return {"choices": history_choices()}


def load_history(sid: str | None, current_sid: str | None) -> tuple[Any, Any, str]:
    """Load one previous session's visible conversation.

    The selection becomes the active session, so the model and code views can
    follow it. A fresh agent in that session is hydrated by ``run_turn``. When
    no session is selected, the current session stays active; returning an empty
    update here used to clear the hidden state and create an empty session.
    """
    if not sid:
        return None, current_sid, "请选择历史会话。"
    session = Session.load(sid)
    if session is None:
        return None, current_sid, "该会话不存在。"
    messages = session.load_conversation()
    if not messages:
        return messages, sid, "该会话没有对话记录，已加载可用产物。"
    return messages, sid, f"已加载 {len(messages)} 条历史记录。"


def open_session_directory(sid: str | None) -> str:
    """Open a selected session's workspace in the platform file manager."""
    if not sid:
        return "请选择会话。"
    session = Session.load(sid)
    if session is None:
        return "该会话不存在。"
    try:
        _open_directory(session.workspace)
    except OSError as exc:
        return f"无法打开会话目录：{exc}"
    return f"已打开会话目录：{session.workspace}"


# ---------------------------------------------------------------------------
# Code view: agent 产出的求解脚本，可编辑后重跑
# ---------------------------------------------------------------------------


def list_code_choices(sid: str) -> dict[str, Any]:
    """Refresh the code file dropdown for the session."""
    session = _existing_session(sid)
    if session is None:
        return {"choices": [], "value": None}
    names = [f.name for f in reversed(session.list_code_files())]
    if not names:
        return {"choices": [], "value": None}
    return {"choices": names, "value": names[0]}


def load_code(sid: str, filename: str | None) -> str:
    """Read one solver file from the session workspace."""
    if not filename:
        return ""
    session = _existing_session(sid)
    if session is None:
        return ""
    path = session.code_dir / filename
    if not path.is_file():
        return ""
    return path.read_text(encoding="utf-8")


def save_code(sid: str, filename: str | None, code: str) -> str:
    """Write edited code back to the session workspace."""
    if not filename:
        return "未选择文件。"
    session = _existing_session(sid)
    if session is None:
        return "当前会话尚未创建。"
    path = session.save_code(code, filename)
    return f"已保存：{path.name}"


def run_code(sid: str, filename: str | None, code: str) -> str:
    """Re-run the (possibly edited) script through the real run_solver path."""
    from tools.solver_tool import RunSolverTool

    if not filename:
        return "未选择文件。"
    session = _existing_session(sid)
    if session is None:
        return "当前会话尚未创建。"
    return RunSolverTool(workspace_dir=session.code_dir).run_file(code, filename)
