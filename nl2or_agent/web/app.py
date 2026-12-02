"""NiceGUI web GUI for NL2OR Agent.

Holds agent lifetime, the chat turn pipeline and the UI wiring; the
session-backed views it feeds live in ``web/views.py``.  The layout is a modern
app shell: a history drawer on the left, a chat workspace in the middle and
separate model/code inspectors in the same page.

Three views over one session:

对话  聊天与模式选择（interactive / automatic）
模型  归一化 Problem IR 与模板要求的对照（内容层，与代码写法无关）
代码  agent 写出的求解脚本，可编辑后原地重跑
"""

from __future__ import annotations

import asyncio
import threading
from collections import OrderedDict
from datetime import datetime
from typing import Any
from urllib.parse import quote

from nicegui import run, ui

from agents import AGENT_MODES
from agents.runtime import AgentFactory, TurnEvent, run_turn
from utils.session import Session

from .markdown import MathMarkdown
from .theme import install_theme
from .views import (
    get_model_state,
    get_workspace_files,
    history_items,
    list_code_choices,
    list_model_choices,
    load_code,
    model_overview,
    model_summary_markdown,
    open_model_session,
    open_session_directory,
    run_code,
    save_code,
    selected_model_info,
)

_MAX_AGENTS = 100

_MODE_INFO = {
    "interactive": "逐步：先给出解析结果，确认后再查库与求解。",
    "automatic": "自动：粘贴完整需求，一次运行完成解析、查库、建模与求解。",
}

_AVATAR_USER = "data:image/svg+xml," + quote(
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
    '<circle cx="32" cy="32" r="32" fill="#4f46e5"/>'
    '<circle cx="32" cy="25" r="9" fill="#fff"/>'
    '<path d="M14 54c2.5-11 9.5-16 18-16s15.5 5 18 16" fill="#fff"/></svg>',
    safe="",
)
_AVATAR_BOT = "data:image/svg+xml," + quote(
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
    '<circle cx="32" cy="32" r="32" fill="#0d9488"/>'
    '<rect x="17" y="23" width="30" height="23" rx="7" fill="#fff"/>'
    '<circle cx="26" cy="33" r="3" fill="#0d9488"/>'
    '<circle cx="38" cy="33" r="3" fill="#0d9488"/>'
    '<rect x="29" y="15" width="6" height="7" rx="3" fill="#fff"/></svg>',
    safe="",
)

# Per-session agent cache (sid → agent instance).
# Evict the least recently used entry when exceeding _MAX_AGENTS.
_agents: OrderedDict[str, Any] = OrderedDict()
_agents_lock = threading.Lock()

# One lock per real session so two browser tabs cannot run the same agent at
# the same time.  The placeholder id "0" means "new session", so it is not
# locked here.
_session_locks: dict[str, threading.Lock] = {}
_session_locks_guard = threading.Lock()


def _get_or_create_agent(sid: str, mode: str, agent_factory: AgentFactory) -> Any:
    """Thread-safely get or create an agent instance for *sid*, evicting LRU.

    The first build uses the mode of the turn that created it, so the agent
    never starts with a prompt for a mode the user did not select.
    """
    with _agents_lock:
        if sid in _agents:
            _agents.move_to_end(sid)
            return _agents[sid]
        if len(_agents) >= _MAX_AGENTS:
            _agents.popitem(last=False)
        _agents[sid] = agent_factory(mode)
        return _agents[sid]


def _get_session_lock(sid: str) -> threading.Lock:
    with _session_locks_guard:
        return _session_locks.setdefault(sid, threading.Lock())


def run_agent_turn(
    agent_factory: AgentFactory,
    message: str,
    history: list,
    sid: str,
    mode: str,
) -> tuple[list, str, str]:
    """Run one chat turn in *mode* and append the exchange to *history*.

    Returns the updated ``(history, cleared_input, session_id)``.  This
    synchronous helper is kept for tests and non-streaming callers; the NiceGUI
    page uses :func:`_stream_turn` so intermediate steps can be displayed.
    """
    if not message or not message.strip():
        return history, "", sid
    result = run_turn(
        message,
        session_id=sid,
        mode=mode,
        get_agent=lambda session_id, selected: _get_or_create_agent(
            session_id, selected, agent_factory
        ),
    )
    history.append({"role": "user", "content": message})
    if result.error:
        history.append({"role": "assistant", "content": f"❌ Error: {result.error}"})
    else:
        history.append({"role": "assistant", "content": result.answer})
    return history, "", result.session_id


# ---------------------------------------------------------------------------
# Small formatting helpers
# ---------------------------------------------------------------------------


def _fmt_time(value: str) -> str:
    """Format an ISO timestamp compactly; leave unknown values untouched."""
    if not value:
        return ""
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return value


def _validation_badge(status: str) -> None:
    mapping = {
        "valid": ("校验通过", "positive"),
        "invalid": ("校验未通过", "negative"),
        "unvalidated": ("未校验", "warning"),
    }
    label, color = mapping.get(status, (status or "未知", "grey-6"))
    ui.badge(label, color=color).props("rounded")


def _stat_card(label: str, value: Any, icon: str, color: str) -> None:
    with ui.card().classes("nl2or-stat"):
        with ui.row().classes("items-center gap-3 no-wrap"):
            ui.icon(icon).classes(f"text-2xl {color}")
            with ui.column().classes("gap-0"):
                ui.label(str(value)).classes("nl2or-stat-value")
                ui.label(label).classes("nl2or-stat-label")


def _empty_panel(title: str, text: str, icon: str) -> None:
    with ui.column().classes("w-full items-center text-center py-16 gap-3"):
        ui.icon(icon).classes("text-5xl nl2or-muted")
        ui.label(title).classes("text-xl font-semibold")
        ui.label(text).classes("nl2or-muted max-w-lg")


def _message_stamp(entry: dict[str, Any]) -> str:
    value = entry.get("timestamp")
    if not isinstance(value, str):
        return ""
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).strftime("%H:%M")
    except ValueError:
        return ""


# ---------------------------------------------------------------------------
# Pending assistant message: live trace + final answer
# ---------------------------------------------------------------------------


class _PendingAssistant:
    """A chat bubble that grows while the agent is running."""

    def __init__(self, parent: ui.column) -> None:
        self.step_count = 0
        self.status_row: ui.row | None = None
        self.status_label: ui.label | None = None
        self.answer_box: ui.column | None = None
        self.trace: ui.expansion | None = None
        self.steps_column: ui.column | None = None

        with parent:
            with ui.chat_message(
                avatar=_AVATAR_BOT,
                sent=False,
                stamp=datetime.now().strftime("%H:%M"),
            ).classes("nl2or-msg"):
                with ui.column().classes("w-full gap-2"):
                    self.status_row = ui.row().classes("items-center gap-2")
                    with self.status_row:
                        ui.spinner("dots", size="18px", color="primary")
                        self.status_label = ui.label("正在解析问题…").classes("text-sm nl2or-muted")
                    self.trace = ui.expansion("执行过程", icon="account_tree").classes("w-full")
                    self.trace.set_visibility(False)
                    with self.trace:
                        self.steps_column = ui.column().classes("w-full gap-1")
                    self.answer_box = ui.column().classes("w-full gap-2")

    def add_step(self, event: TurnEvent) -> None:
        if self.trace is None or self.steps_column is None:
            return
        self.step_count += 1
        self.trace.set_visibility(True)
        self.trace.set_text(f"执行过程 · {self.step_count} 步")
        if self.status_label is not None:
            self.status_label.set_text(event.title)

        icon = {"plan": "route", "error": "error_outline"}.get(event.kind, "terminal")
        color = {"plan": "text-primary", "error": "text-negative"}.get(event.kind, "text-teal-600")
        with self.steps_column:
            with ui.column().classes("nl2or-step w-full gap-1"):
                with ui.row().classes("items-center gap-2 no-wrap"):
                    ui.icon(icon).classes(f"text-base {color}")
                    ui.label(event.title).classes("nl2or-step-title")
                    if event.step_number:
                        ui.label(f"#{event.step_number}").classes("text-xs nl2or-muted")
                if event.detail:
                    with ui.expansion("查看详情").classes("w-full"):
                        MathMarkdown(event.detail).classes("nl2or-step-detail")

    def finish(self, result) -> None:
        if self.status_row is not None:
            self.status_row.delete()
            self.status_row = None
        if self.answer_box is None:
            return
        with self.answer_box:
            if result.error:
                with ui.card().classes("nl2or-soft-card w-full p-3"):
                    with ui.row().classes("items-center gap-2"):
                        ui.icon("error_outline").classes("text-negative")
                        ui.label("本次运行失败").classes("font-semibold text-negative")
                    ui.label(result.error).classes("text-sm text-negative whitespace-pre-wrap")
                return
            MathMarkdown(result.answer).classes("w-full")
            if result.model_ready or result.code_files:
                with ui.row().classes("items-center gap-2 flex-wrap pt-1"):
                    if result.model_ready:
                        ui.badge("模型已生成", color="positive").props("outline rounded")
                    if result.code_files:
                        ui.badge(f"{len(result.code_files)} 个求解脚本", color="primary").props(
                            "outline rounded"
                        )


# ---------------------------------------------------------------------------
# Page
# ---------------------------------------------------------------------------


def create_ui(agent_factory: AgentFactory, default_mode: str = "interactive"):
    """Register the NiceGUI page and return its builder."""

    @ui.page("/")
    def index() -> None:
        build_page(agent_factory, default_mode)

    return index


def build_page(agent_factory: AgentFactory, default_mode: str) -> None:
    """Build one browser tab's page. State is per client, not global."""
    install_theme()
    ui.colors(
        primary="#4f46e5",
        secondary="#0d9488",
        accent="#f59e0b",
        positive="#059669",
        negative="#dc2626",
        warning="#d97706",
    )
    dark = ui.dark_mode(False)

    state: dict[str, Any] = {
        "sid": "0",
        "mode": default_mode if default_mode in AGENT_MODES else "interactive",
        "model_id": None,
        "code_file": None,
        "busy": False,
    }

    # ---------------------------------------------------------------- layout
    with (
        ui.left_drawer(value=True, bordered=False)
        .classes("nl2or-drawer")
        .props("width=310 breakpoint=1024") as drawer
    ):
        with ui.column().classes("w-full h-full p-4 gap-4 no-wrap"):
            with ui.row().classes("items-center gap-3"):
                with ui.element("div").classes("nl2or-brand-mark"):
                    ui.label("NL")
                ui.label("NL2OR Agent").classes("nl2or-brand-title")
            ui.button(
                "新建会话",
                icon="add",
                on_click=lambda: _new_chat(),
            ).props("unelevated rounded no-caps").classes("w-full")
            ui.separator()
            with ui.row().classes("w-full items-center justify-between"):
                ui.label("历史会话").classes("text-xs font-semibold nl2or-muted")
                ui.button(icon="refresh", on_click=lambda: history_list.refresh()).props(
                    "flat round dense size=sm"
                ).tooltip("刷新历史")
            history_search = (
                ui.input(placeholder="搜索会话").props("outlined dense clearable").classes("w-full")
            )
            history_container = (
                ui.column()
                .classes("w-full gap-1 nl2or-scroll-y")
                .style("max-height: calc(100vh - 250px)")
            )

    with ui.header(elevated=False).classes("nl2or-topbar"):
        with ui.row().classes("w-full max-w-[1240px] mx-auto items-center gap-3 px-4"):
            ui.button(icon="menu", on_click=lambda: drawer.toggle()).props(
                "flat round dense"
            ).classes("lg:hidden").tooltip("历史会话")
            with ui.row().classes("items-center gap-3 flex lg:hidden"):
                with ui.element("div").classes("nl2or-brand-mark"):
                    ui.label("NL")
                ui.label("NL2OR Agent").classes("nl2or-brand-title")
            ui.space()
            with ui.row().classes("items-center gap-2 no-wrap"):
                session_label = ui.badge("新会话", color="grey-6").props("outline rounded")
                model_chip = (
                    ui.chip("0", icon="schema", color="primary")
                    .props("outline dense")
                    .tooltip("模型")
                )
                solve_chip = (
                    ui.chip("0", icon="check_circle", color="secondary")
                    .props("outline dense")
                    .tooltip("求解")
                )
                model_chip.set_visibility(False)
                solve_chip.set_visibility(False)
                ui.separator().props("vertical")
                mode_toggle = ui.toggle(
                    {"interactive": "逐步", "automatic": "自动"},
                    value=state["mode"],
                ).props("unelevated rounded dense")
                mode_toggle.tooltip(" ".join(_MODE_INFO.values()))
                ui.button(icon="dark_mode", on_click=dark.toggle).props("flat round dense").tooltip(
                    "切换深色模式"
                )

    with ui.column().classes("nl2or-main w-full gap-4 px-4 pt-4 pb-8"):
        tabs = ui.tabs().classes("nl2or-tabs")
        with tabs:
            chat_tab = ui.tab("对话", icon="chat")
            model_tab = ui.tab("模型", icon="schema")
            code_tab = ui.tab("代码", icon="code")

        with ui.tab_panels(tabs, value=chat_tab).classes("w-full bg-transparent"):
            with ui.tab_panel(chat_tab).classes("p-0"):
                chat_scroll = ui.scroll_area().classes("nl2or-chat-scroll w-full")
                with chat_scroll:
                    chat_inner = ui.column().classes("nl2or-chat-inner nl2or-chat w-full gap-4")
                with ui.card().classes("nl2or-composer w-full p-3"):
                    with ui.row().classes("w-full items-end gap-2 no-wrap"):
                        composer = (
                            ui.textarea(placeholder="描述你的运筹学问题…")
                            .props("borderless autogrow")
                            .classes("flex-1 text-base")
                        )
                        send_btn = (
                            ui.button(icon="send")
                            .props("round unelevated size=lg")
                            .tooltip("发送（Ctrl+Enter）")
                        )

            with ui.tab_panel(model_tab).classes("p-0"):
                model_container = ui.column().classes("w-full gap-4")

            with ui.tab_panel(code_tab).classes("p-0"):
                code_container = ui.column().classes("w-full gap-4")

    # ---------------------------------------------------------------- chat
    def _scroll_bottom() -> None:
        ui.run_javascript(
            "setTimeout(() => {"
            "  const el = document.querySelector("
            "    '.nl2or-chat-scroll .q-scrollarea__container');"
            "  if (el) { el.scrollTop = el.scrollHeight; }"
            "}, 250);"
        )

    def _add_message(role: str, content: str, stamp: str = "") -> None:
        sent = role == "user"
        with ui.chat_message(
            avatar=_AVATAR_USER if sent else _AVATAR_BOT,
            sent=sent,
            stamp=stamp,
        ).classes("nl2or-msg"):
            MathMarkdown(content).classes("w-full")

    def _render_empty_state() -> None:
        with ui.column().classes("w-full items-center text-center py-12 gap-4"):
            ui.icon("hub").classes("nl2or-empty-icon text-3xl")
            ui.label("从问题到方案").classes("text-2xl font-bold")
            ui.label("把问题变成模型，把结果讲成方案。").classes("nl2or-muted")

    def _fill_composer(text: str) -> None:
        composer.value = text
        composer.run_method("focus")

    def _render_chat(entries: list[dict[str, Any]]) -> None:
        chat_inner.clear()
        if not entries:
            with chat_inner:
                _render_empty_state()
            return
        with chat_inner:
            for entry in entries:
                role = str(entry.get("role") or "assistant")
                content = str(entry.get("content") or "")
                if not content.strip():
                    continue
                _add_message(role, content, stamp=_message_stamp(entry))
        _scroll_bottom()

    def _update_header() -> None:
        sid = state["sid"]
        if sid == "0":
            session_label.set_text("新会话")
            model_chip.set_visibility(False)
            solve_chip.set_visibility(False)
            return
        session_label.set_text(f"会话 {sid[:8]}")
        overview = model_overview(sid)
        model_chip.set_visibility(overview["count"] > 0)
        model_chip.set_text(str(overview["count"]))
        solve_chip.set_visibility(overview["solved"] > 0)
        solve_chip.set_text(str(overview["solved"]))

    def _new_chat() -> None:
        if state["busy"]:
            ui.notify("当前回合尚未结束", type="warning")
            return
        state["sid"] = "0"
        state["model_id"] = None
        state["code_file"] = None
        composer.value = ""
        _render_chat([])
        _update_header()
        model_panel.refresh()
        code_panel.refresh()
        history_list.refresh()

    async def _load_session(sid: str) -> None:
        if state["busy"]:
            ui.notify("当前回合尚未结束", type="warning")
            return
        session = Session.load(sid)
        if session is None:
            ui.notify("该会话不存在", type="negative")
            return
        state["sid"] = sid
        state["model_id"] = None
        state["code_file"] = None
        entries = session.load_conversation_entries()
        _render_chat(entries)
        _update_header()
        model_panel.refresh()
        code_panel.refresh()
        history_list.refresh()

    # ---------------------------------------------------------------- drawer
    def _open_history(sid: str):
        async def _handle(_event: Any = None) -> None:
            await _load_session(sid)

        return _handle

    @ui.refreshable
    def history_list() -> None:
        query = (history_search.value or "").strip().lower()
        items = history_items()
        if query:
            items = [
                item
                for item in items
                if query in item["preview"].lower() or query in item["sid"].lower()
            ]
        if not items:
            ui.label("暂无历史会话").classes("text-xs nl2or-muted p-2")
            return
        with ui.column().classes("w-full gap-1"):
            for item in items:
                active = item["sid"] == state["sid"]
                classes = "nl2or-history-card" + (" nl2or-history-card--active" if active else "")
                card = ui.card().classes(classes).on("click", _open_history(item["sid"]))
                card.tooltip(f"{item['message_count']} 条对话 · {item['code_count']} 个代码文件")
                with card:
                    with ui.row().classes("w-full items-center justify-between no-wrap"):
                        ui.label(item["short_stamp"]).classes("nl2or-history-meta")
                        with ui.row().classes("items-center gap-1 no-wrap"):
                            if item["model_count"]:
                                ui.chip(
                                    str(item["model_count"]),
                                    icon="schema",
                                    color="primary",
                                ).props("outline dense").tooltip(f"{item['model_count']} 个模型")
                            if item["solve_count"]:
                                ui.chip(
                                    str(item["solve_count"]),
                                    icon="check_circle",
                                    color="secondary",
                                ).props("outline dense").tooltip(f"{item['solve_count']} 个求解")
                    ui.label(item["preview"]).classes("nl2or-history-preview")

    _history_timer: dict[str, Any] = {"handle": None}

    def _on_history_search(_event: Any = None) -> None:
        handle = _history_timer.get("handle")
        if handle is not None:
            handle.cancel()
        _history_timer["handle"] = ui.timer(0.25, history_list.refresh, once=True, immediate=False)

    history_search.on_value_change(_on_history_search)

    # ---------------------------------------------------------------- model
    @ui.refreshable
    def model_panel() -> None:
        overview = model_overview(state["sid"])
        if not overview["has_session"] or overview["count"] == 0:
            _empty_panel(
                "尚未解析模型",
                "提交问题后显示模型与求解。",
                "schema",
            )
            return

        with ui.row().classes("w-full flex-wrap gap-3"):
            _stat_card("模型", overview["count"], "schema", "text-primary")
            _stat_card("已求解", overview["solved"], "check_circle", "text-teal-600")
            if overview["patches"]:
                _stat_card("参数补丁", overview["patches"], "tune", "text-amber-600")
            if overview["unvalidated"]:
                _stat_card("校验异常", overview["unvalidated"], "warning", "text-negative")
            if overview["unassociated"]:
                _stat_card("未关联求解", overview["unassociated"], "link_off", "text-negative")

        choice_data = list_model_choices(state["sid"])
        options = {value: label for label, value in choice_data["choices"]}
        selected = state["model_id"] if state["model_id"] in options else choice_data.get("value")
        if selected is None and options:
            selected = next(iter(options))
        state["model_id"] = selected

        with ui.row().classes("w-full items-center gap-2 flex-wrap"):
            ui.select(options, label="模型版本", value=selected).props("outlined dense").classes(
                "min-w-[280px]"
            ).on_value_change(lambda event: _select_model(event.value))
            ui.button(icon="refresh", on_click=lambda: model_panel.refresh()).props(
                "flat round dense"
            ).tooltip("刷新")
            ui.button(
                icon="folder_open",
                on_click=lambda: _notify(open_model_session(state["sid"])),
            ).props("flat round dense").tooltip("打开会话目录")

        info = selected_model_info(state["sid"], selected)
        if info is not None:
            with ui.card().classes("nl2or-card w-full p-4"):
                with ui.row().classes("w-full items-center gap-2 flex-wrap"):
                    ui.label(info["name"]).classes("text-xl font-bold")
                    _validation_badge(info["validation_status"])
                    if info["is_baseline"]:
                        ui.badge("baseline", color="primary").props("outline rounded")
                    if info["is_patch"]:
                        ui.badge("参数补丁", color="warning").props("rounded")
                with ui.row().classes("w-full flex-wrap items-center gap-x-3 gap-y-1 pt-1"):
                    ui.label(f"v{info['revision']}").classes("text-xs nl2or-muted")
                    if info["saved_at"]:
                        ui.label(_fmt_time(info["saved_at"])).classes("text-xs nl2or-muted")
                    details = [f"artifact {info['artifact_id']}"]
                    if info["fingerprint"]:
                        details.append(f"指纹 {info['fingerprint'][:12]}")
                    ui.icon("info_outline").classes("text-sm nl2or-muted").tooltip(
                        "\n".join(details)
                    )
                if info["is_patch"]:
                    ui.chip(
                        f"{len(info['overrides'])} 个参数",
                        icon="tune",
                        color="warning",
                    ).props("outline").tooltip(f"基座：{info['base_name'] or '未知'}")

        detail, raw = get_model_state(state["sid"], selected, decorate=True, include_summary=False)
        with ui.card().classes("nl2or-card w-full p-4"):
            MathMarkdown(detail)

        with ui.expansion("归一化 Problem IR（JSON）", icon="data_object").classes(
            "w-full nl2or-soft-card"
        ):
            if raw:
                ui.code(raw, language="json").classes("w-full max-h-[420px] overflow-auto")
            else:
                ui.label("该模型没有可读的归一化 IR。").classes("nl2or-muted text-sm")

        summary = model_summary_markdown(state["sid"], selected)
        if summary:
            with ui.expansion("会话模型汇总", icon="table_view").classes("w-full nl2or-soft-card"):
                MathMarkdown(summary)

    def _select_model(value: str | None) -> None:
        state["model_id"] = value
        ui.timer(0.05, model_panel.refresh, once=True, immediate=False)

    # ---------------------------------------------------------------- code
    @ui.refreshable
    def code_panel() -> None:
        data = list_code_choices(state["sid"])
        names: list[str] = list(data["choices"])
        if not names:
            _empty_panel(
                "暂无求解脚本",
                "求解后显示可编辑脚本。",
                "code",
            )
            return

        selected = state["code_file"] if state["code_file"] in names else data["value"]
        state["code_file"] = selected
        editor_holder: dict[str, Any] = {}

        def _open_code(name: str):
            def _handle(_event: Any = None) -> None:
                _select_code_file(name)

            return _handle

        with ui.row().classes("w-full items-center gap-2 flex-wrap"):
            file_select = (
                ui.select(names, label="求解脚本", value=selected)
                .props("outlined dense")
                .classes("min-w-[260px]")
            )
            ui.button(icon="refresh", on_click=lambda: code_panel.refresh()).props(
                "flat round dense"
            ).tooltip("刷新")
            ui.button(
                icon="folder_open",
                on_click=lambda: _notify(open_session_directory(state["sid"])),
            ).props("flat round dense").tooltip("打开会话目录")

        with ui.row().classes("w-full gap-4 items-start flex-wrap"):
            with ui.column().classes("w-full lg:w-[220px] gap-1"):
                for name in names:
                    active = name == selected
                    row_classes = "nl2or-file-row w-full items-center gap-2 no-wrap" + (
                        " nl2or-file-row--active" if active else ""
                    )
                    with ui.row().classes(row_classes).on("click", _open_code(name)):
                        ui.icon("description").classes("text-sm nl2or-muted")
                        ui.label(name).classes("text-sm nl2or-mono")
            with ui.column().classes("flex-1 min-w-[320px] gap-2"):
                editor = (
                    ui.codemirror(
                        load_code(state["sid"], selected),
                        language="Python",
                        theme="githubDark",
                    )
                    .classes("w-full")
                    .style("height: 420px")
                )
                editor_holder["editor"] = editor
                with ui.row().classes("items-center gap-2 flex-wrap"):
                    save_btn = ui.button(icon="save").props("flat round").tooltip("保存")
                    run_btn = ui.button(icon="play_arrow").props("unelevated round").tooltip("运行")
                    status_label = ui.label("").classes("text-xs nl2or-muted")
                with ui.row().classes("items-center gap-1 nl2or-muted"):
                    ui.icon("terminal").classes("text-sm")
                    ui.label("输出").classes("text-xs")
                output = ui.code("", language="text").classes("nl2or-code-output w-full")

                async def _save() -> None:
                    message = await run.io_bound(
                        save_code, state["sid"], state["code_file"], editor.value
                    )
                    status_label.set_text(message)
                    if "已保存" not in message:
                        ui.notify(message, type="warning")

                async def _run() -> None:
                    if not state["code_file"]:
                        return
                    run_btn.disable()
                    status_label.set_text("运行中…")
                    try:
                        text = await run.io_bound(
                            run_code, state["sid"], state["code_file"], editor.value
                        )
                        output.set_content(text)
                        status_label.set_text(
                            "运行完成" if "[RESULT]" in text else "运行结束（未找到目标值）"
                        )
                        if "[RESULT]" in text:
                            ui.notify("运行完成", type="positive")
                    finally:
                        run_btn.enable()

                save_btn.on_click(_save)
                run_btn.on_click(_run)

                def _on_file_change(event: Any) -> None:
                    if state.get("_syncing_code_select"):
                        return
                    _select_code_file(event.value)

                file_select.on_value_change(_on_file_change)

        with ui.expansion("全部会话的求解文件", icon="folder").classes("w-full nl2or-soft-card"):
            files_box = ui.code(get_workspace_files(state["sid"]), language="text").classes(
                "nl2or-code-output w-full"
            )
            ui.button(
                icon="refresh",
                on_click=lambda: files_box.set_content(get_workspace_files(state["sid"])),
            ).props("flat round dense").tooltip("刷新文件列表")

        def _select_code_file(name: str) -> None:
            state["code_file"] = name
            state["_syncing_code_select"] = True
            file_select.value = name
            state["_syncing_code_select"] = False
            editor_holder["editor"].value = load_code(state["sid"], name)
            output.set_content("")
            status_label.set_text("")

    # ---------------------------------------------------------------- send
    def _notify(message: str) -> None:
        if "已打开" not in message:
            ui.notify(message, type="warning")

    def _on_mode_change(event: Any) -> None:
        state["mode"] = event.value

    mode_toggle.on_value_change(_on_mode_change)

    async def _send() -> None:
        text = (composer.value or "").strip()
        if not text:
            return
        if state["busy"]:
            ui.notify("当前回合尚未结束", type="warning")
            return

        state["busy"] = True
        send_btn.disable()
        composer.value = ""
        chat_inner.clear()
        # Re-render the visible history plus the new turn.  Keeping the DOM in
        # sync here is cheap and avoids a second source of truth for messages.
        session = Session.load(state["sid"]) if state["sid"] != "0" else None
        entries = session.load_conversation_entries() if session is not None else []
        with chat_inner:
            for entry in entries:
                role = str(entry.get("role") or "assistant")
                content = str(entry.get("content") or "")
                if content.strip():
                    _add_message(role, content, stamp=_message_stamp(entry))
            _add_message("user", text, stamp=datetime.now().strftime("%H:%M"))
            pending = _PendingAssistant(chat_inner)
        _scroll_bottom()

        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()

        def _forward_event(event: TurnEvent) -> None:
            loop.call_soon_threadsafe(queue.put_nowait, ("event", event))

        def worker() -> None:
            try:
                lock = _get_session_lock(state["sid"]) if state["sid"] != "0" else threading.Lock()
                with lock:
                    result = run_turn(
                        text,
                        session_id=state["sid"],
                        mode=state["mode"],
                        get_agent=lambda sid, mode: _get_or_create_agent(sid, mode, agent_factory),
                        on_event=_forward_event,
                    )
                loop.call_soon_threadsafe(queue.put_nowait, ("done", result))
            except Exception as exc:  # noqa: BLE001 - report to the UI
                loop.call_soon_threadsafe(queue.put_nowait, ("crash", exc))

        threading.Thread(target=worker, daemon=True).start()

        try:
            while True:
                kind, payload = await queue.get()
                if kind == "event":
                    pending.add_step(payload)
                    _scroll_bottom()
                elif kind == "done":
                    state["sid"] = payload.session_id
                    pending.finish(payload)
                    _update_header()
                    break
                else:
                    pending.finish(type("_Failure", (), {"error": str(payload), "answer": ""})())
                    ui.notify(f"运行异常：{payload}", type="negative")
                    break
        finally:
            state["busy"] = False
            send_btn.enable()
            composer.run_method("focus")
            model_panel.refresh()
            code_panel.refresh()
            history_list.refresh()
            _update_header()
            _scroll_bottom()

    send_btn.on_click(_send)

    async def _on_composer_key(event: Any) -> None:
        args = event.args or {}
        if args.get("key") == "Enter" and (args.get("ctrlKey") or args.get("metaKey")):
            await _send()

    composer.on(
        "keydown",
        _on_composer_key,
        args=["key", "ctrlKey", "metaKey"],
    )

    # ---------------------------------------------------------------- initial
    with history_container:
        history_list()
    with model_container:
        model_panel()
    with code_container:
        code_panel()
    _render_chat([])
    _update_header()


def launch_web(
    agent_factory: AgentFactory,
    default_mode: str = "interactive",
    *,
    host: str = "127.0.0.1",
    port: int = 8080,
    show: bool = True,
    **kwargs: Any,
):
    """Launch the NL2OR web GUI."""
    create_ui(agent_factory, default_mode=default_mode)
    ui.run(
        host=host,
        port=port,
        title="NL2OR Agent",
        favicon="🧭",
        language="zh-CN",
        dark=False,
        show=show,
        reload=False,
        **kwargs,
    )


__all__ = ["build_page", "create_ui", "launch_web", "run_agent_turn"]
