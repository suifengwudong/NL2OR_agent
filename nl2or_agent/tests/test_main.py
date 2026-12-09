"""Tests for main.py CLI and web entry points."""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest


# ---------------------------------------------------------------------------
# _run_cli tests
# ---------------------------------------------------------------------------


class TestRunCli:
    @pytest.fixture(autouse=True)
    def _isolate_sessions(self, tmp_path, monkeypatch):
        """CLI 测试不得写入真实 data/workspace/sessions。"""
        import utils.session as session_mod

        monkeypatch.setattr(session_mod, "_SESSIONS_ROOT", tmp_path / "sessions")
        session_mod.reset_session()

    @pytest.mark.parametrize("exit_word", ["quit", "exit", "q", "退出"])
    def test_exit_words_break_loop(self, exit_word: str):
        from main import _run_cli

        mock_agent = MagicMock()
        with (
            patch("agents.build_nl2or_agent", return_value=mock_agent),
            patch("builtins.input", side_effect=[exit_word]),
            patch("builtins.print"),
        ):
            _run_cli()
        mock_agent.run.assert_not_called()

    def test_cli_eof_exits_cleanly(self):
        """EOFError (e.g., piped input ends) should exit gracefully."""
        from main import _run_cli

        mock_agent = MagicMock()
        with (
            patch("agents.build_nl2or_agent", return_value=mock_agent),
            patch("builtins.input", side_effect=EOFError),
            patch("builtins.print"),
        ):
            _run_cli()
        mock_agent.run.assert_not_called()

    def test_cli_keyboard_interrupt_exits(self):
        from main import _run_cli

        mock_agent = MagicMock()
        with (
            patch("agents.build_nl2or_agent", return_value=mock_agent),
            patch("builtins.input", side_effect=KeyboardInterrupt),
            patch("builtins.print"),
        ):
            _run_cli()
        mock_agent.run.assert_not_called()

    def test_cli_empty_input_skipped(self):
        """Empty input should be ignored; only quit should stop the loop."""
        from main import _run_cli

        mock_agent = MagicMock()
        with (
            patch("agents.build_nl2or_agent", return_value=mock_agent),
            patch("builtins.input", side_effect=["", "  ", "quit"]),
            patch("builtins.print"),
        ):
            _run_cli()
        mock_agent.run.assert_not_called()

    def test_cli_runs_agent_on_input(self):
        from main import _run_cli

        mock_agent = MagicMock()
        mock_agent.run.return_value = (
            '{"conclusion":"ok","key_evidence":["x"],'
            '"constraints_assumptions":["x"],"actionable_steps":["x"]}'
        )
        with (
            patch("agents.build_nl2or_agent", return_value=mock_agent),
            patch("builtins.input", side_effect=["我有一个背包问题", "quit"]),
            patch("builtins.print"),
        ):
            _run_cli()
        mock_agent.run.assert_called_once_with("我有一个背包问题", reset=False)

    def test_cli_displays_saved_artifact_status(self, tmp_path, monkeypatch):
        import utils.session as session_mod

        monkeypatch.setattr(session_mod, "_SESSIONS_ROOT", tmp_path / "sessions")
        session = session_mod.get_session()
        session_mod.write_model_of_record(session.model_file, {"valid": True})
        session.save_code("print('Objective: 1')", "solve.py")

        from main import _run_cli

        mock_agent = MagicMock()
        mock_agent.run.return_value = "模型求解完成"
        printed_messages = []
        with (
            patch("agents.build_nl2or_agent", return_value=mock_agent),
            patch("builtins.input", side_effect=["question", "quit"]),
            patch(
                "builtins.print",
                side_effect=lambda *a, **kw: printed_messages.append(a[0] if a else ""),
            ),
        ):
            _run_cli()

        assert any(
            "[产物]" in message and "模型：已生成" in message for message in printed_messages
        )
        assert any(
            "[代码文件]" in message and "solve.py" in message for message in printed_messages
        )

    def test_cli_logs_the_conversation_turn(self):
        """CLI 与 Web 一致：每轮写入 user/assistant 两条会话记录。"""
        import utils.session as session_mod
        from main import _run_cli

        mock_agent = MagicMock()
        mock_agent.run.return_value = "模型求解完成"
        with (
            patch("agents.build_nl2or_agent", return_value=mock_agent),
            patch("builtins.input", side_effect=["我有一个背包问题", "quit"]),
            patch("builtins.print"),
        ):
            _run_cli()

        log = session_mod.get_session().conversation_file
        entries = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
        assert [entry["role"] for entry in entries] == ["user", "assistant"]
        assert entries[0]["content"] == "我有一个背包问题"
        assert entries[1]["content"] == "模型求解完成"

    def test_cli_intercepts_invalid_final_answer_format(self):
        from main import _run_cli

        mock_agent = MagicMock()
        mock_agent.run.return_value = "not-json"
        printed_messages = []
        with (
            patch("agents.build_nl2or_agent", return_value=mock_agent),
            patch("builtins.input", side_effect=["question", "quit"]),
            patch(
                "builtins.print",
                side_effect=lambda *a, **kw: printed_messages.append(a[0] if a else ""),
            ),
        ):
            _run_cli()
        assert any("not-json" in m for m in printed_messages)
        assert not any("FINAL_ANSWER_FORMAT_ERROR" in m for m in printed_messages)

    def test_cli_handles_agent_exception(self):
        """Agent raising an exception should print an error and continue."""
        from main import _run_cli

        mock_agent = MagicMock()
        mock_agent.run.side_effect = RuntimeError("agent failed")
        printed_messages = []
        with (
            patch("agents.build_nl2or_agent", return_value=mock_agent),
            patch("builtins.input", side_effect=["question", "quit"]),
            patch(
                "builtins.print",
                side_effect=lambda *a, **kw: printed_messages.append(a[0] if a else ""),
            ),
        ):
            _run_cli()
        assert any("错误" in m or "agent failed" in m for m in printed_messages)

    def test_cli_builds_agent_with_given_mode(self):
        from main import _run_cli

        with (
            patch("agents.build_nl2or_agent") as mock_build,
            patch("builtins.input", side_effect=["quit"]),
            patch("builtins.print"),
        ):
            _run_cli(agent_mode="automatic")

        assert mock_build.call_args.kwargs["mode"] == "automatic"


# ---------------------------------------------------------------------------
# _run_web tests
# ---------------------------------------------------------------------------


class TestRunWeb:
    def test_run_web_launches_nicegui(self):
        """Verify _run_web calls launch_web with a mode-aware agent factory."""
        from main import _run_web

        mock_agent = MagicMock()
        with (
            patch("agents.build_nl2or_agent", return_value=mock_agent) as mock_build,
            patch("web.launch_web") as mock_launch,
            patch("utils.session.prune_old_sessions", return_value=0),
        ):
            _run_web()
        # launch_web is called with a callable (agent factory), not an agent
        mock_launch.assert_called_once()
        factory_arg = mock_launch.call_args[0][0]
        assert callable(factory_arg)
        # Invoke the factory to verify it builds in the requested mode
        agent = factory_arg("automatic")
        assert agent is mock_agent
        assert mock_build.call_args.kwargs["mode"] == "automatic"
        assert mock_launch.call_args.kwargs["default_mode"] == "interactive"

    def test_run_web_forwards_agent_mode(self):
        from main import _run_web

        with (
            patch("agents.build_nl2or_agent", return_value=MagicMock()),
            patch("web.launch_web") as mock_launch,
            patch("utils.session.prune_old_sessions", return_value=0),
        ):
            _run_web(agent_mode="automatic")
        assert mock_launch.call_args.kwargs["default_mode"] == "automatic"


# ---------------------------------------------------------------------------
# web/app.py helpers tests
# ---------------------------------------------------------------------------


class TestDisplayAnswer:
    def test_passes_through_plain_answer(self):
        from core.output_format import format_agent_output as _display_answer

        result = _display_answer("请确认：\n已解析为 p-中位问题，p=2")
        assert "请确认" in result
        assert "p-中位问题" in result

    def test_fallback_on_invalid_format(self):
        from core.output_format import format_agent_output as _display_answer

        raw = "Thought: let me think\nCode: print('hi')\n```\nsome code```\nraw output"
        result = _display_answer(raw)
        assert result  # should not crash
        assert "raw output" in result

    def test_empty_fallback(self):
        from core.output_format import format_agent_output as _display_answer

        result = _display_answer("")
        assert isinstance(result, str)


class TestGetWorkspaceFiles:
    def test_no_sessions_returns_message(self, tmp_path, monkeypatch):
        import utils.session as mod
        from web.views import get_workspace_files

        monkeypatch.setattr(mod, "_SESSIONS_ROOT", tmp_path / "nosessions")
        from utils.session import Session

        assert Session.list_all() == []
        result = get_workspace_files("")
        assert "no sessions" in result or "(no sessions yet)" in result

    def test_with_session_files(self, tmp_path, monkeypatch):
        import utils.session as session_mod

        monkeypatch.setattr(session_mod, "_SESSIONS_ROOT", tmp_path / "sessions")
        from utils.session import Session

        s = Session(session_id="test123")
        s.save_code("print(1)", "solve.py")
        from web.views import get_workspace_files

        result = get_workspace_files("test123")
        assert "test123" in result or "solve" in result


# ---------------------------------------------------------------------------
# web/app.py mode selector tests
# ---------------------------------------------------------------------------


class TestRunAgentTurn:
    def test_applies_selected_mode(self, tmp_path, monkeypatch):
        import utils.session as session_mod
        from web.app import run_agent_turn

        monkeypatch.setattr(session_mod, "_SESSIONS_ROOT", tmp_path / "sessions")
        mock_agent = MagicMock()
        mock_agent.run.return_value = "最优目标值 220"
        factory = MagicMock(return_value=mock_agent)

        with patch("agents.runtime.apply_agent_mode") as mock_apply:
            history, cleared, sid = run_agent_turn(factory, "背包问题", [], "0", "automatic")

        mock_apply.assert_called_once_with(mock_agent, "automatic")
        assert cleared == ""
        assert sid
        assert history[0] == {"role": "user", "content": "背包问题"}
        assert "220" in history[1]["content"]

    def test_empty_message_returns_history_unchanged(self):
        from web.app import run_agent_turn

        history: list = []
        factory = MagicMock()
        result = run_agent_turn(factory, "   ", history, "0", "interactive")

        assert result == ([], "", "0")
        factory.assert_not_called()


class TestCreateUi:
    def test_create_ui_registers_a_page_builder(self):
        from web.app import create_ui

        builder = create_ui(lambda mode: None, default_mode="automatic")

        assert callable(builder)

    def test_markdown_keeps_latex_and_code(self):
        from web.markdown import render_markdown

        rendered = render_markdown(
            "约束 $x_{ij} \\in \\{0,1\\}$\n\n"
            "$$\n\\min \\sum_{i \\in I} d_i x_i\n$$\n\n"
            "```python\nprint('$not math$')\n```"
        )

        assert 'class="nl2or-math-inline"' in rendered
        assert "\\{0,1\\}" in rendered
        assert 'class="nl2or-math-block"' in rendered
        assert "$not math$" in rendered

    def test_history_items_expose_metadata(self, tmp_path, monkeypatch):
        import utils.session as session_mod
        from web.views import history_items

        monkeypatch.setattr(session_mod, "_SESSIONS_ROOT", tmp_path / "sessions")
        session = session_mod.Session(session_id="histitems")
        session.save_conversation_entry("user", "一个带仓库和需求点的选址问题")
        session.save_conversation_entry("assistant", "已解析")
        session.save_code("print(1)", "solve.py")

        items = history_items()

        assert items[0]["sid"] == "histitems"
        assert items[0]["message_count"] == 2
        assert items[0]["code_count"] == 1
        assert "选址" in items[0]["preview"]

    def test_model_overview_counts_artifacts(self, tmp_path, monkeypatch):
        import utils.session as session_mod
        from core.ir_validate import validate_problem_ir
        from utils.artifact_store import ArtifactStore
        from web.views import model_overview

        monkeypatch.setattr(session_mod, "_SESSIONS_ROOT", tmp_path / "sessions")
        session = session_mod.Session(session_id="overview01")
        report = validate_problem_ir(
            {
                "problem_families": [{"id": "p_median"}],
                "entities": {"I": {"size": 2}, "J": {"size": 2}},
                "parameters": {"p": 1, "distance": [[1, 2], [2, 1]]},
                "constraint_blocks": [
                    {"block_id": "assign_each_demand_once"},
                    {"block_id": "link_assignment_to_open"},
                    {"block_id": "cardinality_open_p_facilities"},
                ],
                "objective": {"block_id": "weighted_service_distance_objective"},
            }
        )
        ArtifactStore(session).save_model_artifact(report, name="baseline", kind="baseline")

        overview = model_overview("overview01")

        assert overview["count"] == 1
        assert overview["solved"] == 0
        assert overview["baseline_name"] == "baseline"


class TestHistory:
    def _session(self, tmp_path, monkeypatch):
        import utils.session as session_mod
        from utils.session import write_model_of_record

        monkeypatch.setattr(session_mod, "_SESSIONS_ROOT", tmp_path / "sessions")
        session = session_mod.Session(session_id="history01")
        session.save_conversation_entry("user", "你好")
        session.save_conversation_entry("assistant", "你好，有什么问题？")
        write_model_of_record(session.model_file, {"valid": True, "normalized_ir": {}})
        session.save_code("print('ok')", "solve.py")
        return session

    def test_history_choices_include_metadata(self, tmp_path, monkeypatch):
        from web.views import history_choices

        session = self._session(tmp_path, monkeypatch)
        choices = history_choices()

        assert choices
        label, sid = choices[0]
        assert sid == session.session_id
        assert "2 条对话" in label
        assert "模型 ✓" in label
        assert "代码 1" in label

    def test_skips_sessions_without_conversation(self, tmp_path, monkeypatch):
        import utils.session as session_mod
        from web.views import history_choices

        monkeypatch.setattr(session_mod, "_SESSIONS_ROOT", tmp_path / "sessions")
        session = session_mod.Session(session_id="artifact_only")
        session.model_file.write_text("{}", encoding="utf-8")

        assert history_choices() == []

    def test_listing_history_does_not_create_artifacts(self, tmp_path, monkeypatch):
        from web.views import history_choices

        session = self._session(tmp_path, monkeypatch)
        assert not (session.workspace / "artifacts").exists()

        history_choices()

        assert not (session.workspace / "artifacts").exists()

    def test_load_history_returns_messages_and_session(self, tmp_path, monkeypatch):
        from web.views import load_history

        session = self._session(tmp_path, monkeypatch)
        messages, sid, status = load_history(session.session_id, "0")

        assert sid == session.session_id
        assert messages == [
            {"role": "user", "content": "你好"},
            {"role": "assistant", "content": "你好，有什么问题？"},
        ]
        assert "已加载 2 条历史记录" in status

    def test_load_history_without_conversation(self, tmp_path, monkeypatch):
        import utils.session as session_mod
        from web.views import load_history

        monkeypatch.setattr(session_mod, "_SESSIONS_ROOT", tmp_path / "sessions")
        session = session_mod.Session(session_id="empty01")

        messages, sid, status = load_history(session.session_id, "0")

        assert messages == []
        assert sid == session.session_id
        assert "没有对话记录" in status

    def test_load_history_rejects_unknown_or_missing_selection(self, tmp_path, monkeypatch):
        import utils.session as session_mod
        from web.views import load_history

        monkeypatch.setattr(session_mod, "_SESSIONS_ROOT", tmp_path / "sessions")

        _, sid, status = load_history(None, "keep01")
        assert sid == "keep01"
        assert "请选择" in status
        _, sid, status = load_history("missing", "keep01")
        assert sid == "keep01"
        assert "不存在" in status

    def test_load_without_selection_does_not_create_a_session(self, tmp_path, monkeypatch):
        import utils.session as session_mod
        from web.views import load_history

        monkeypatch.setattr(session_mod, "_SESSIONS_ROOT", tmp_path / "sessions")
        before = set(session_mod.Session.list_all())

        _, sid, _ = load_history(None, "keep01")

        assert sid == "keep01"
        assert set(session_mod.Session.list_all()) == before

    def test_open_session_directory_uses_the_selected_session(self, tmp_path, monkeypatch):
        import utils.session as session_mod
        from web.views import open_session_directory

        monkeypatch.setattr(session_mod, "_SESSIONS_ROOT", tmp_path / "sessions")
        session = session_mod.Session(session_id="open01")
        opened: list[str] = []
        monkeypatch.setattr("web.views._open_directory", lambda path: opened.append(str(path)))

        message = open_session_directory("open01")

        assert opened == [str(session.workspace)]
        assert str(session.workspace) in message
        assert "请选择" in open_session_directory(None)
        assert "不存在" in open_session_directory("missing")


class TestOpenModelSession:
    def test_requires_an_existing_model(self, tmp_path, monkeypatch):
        import utils.session as session_mod
        from web.views import open_model_session

        monkeypatch.setattr(session_mod, "_SESSIONS_ROOT", tmp_path / "sessions")
        session = session_mod.Session()

        assert "尚未生成模型" in open_model_session(session.session_id)
        assert "尚未创建" in open_model_session("0")

    def test_opens_the_session_workspace(self, tmp_path, monkeypatch):
        import utils.session as session_mod
        from web.views import open_model_session

        monkeypatch.setattr(session_mod, "_SESSIONS_ROOT", tmp_path / "sessions")
        session = session_mod.Session()
        session.model_file.write_text("{}", encoding="utf-8")
        opened: list[str] = []

        monkeypatch.setattr("web.views._open_directory", lambda path: opened.append(str(path)))
        message = open_model_session(session.session_id)

        assert opened == [str(session.workspace)]
        assert str(session.workspace) in message


# ---------------------------------------------------------------------------
# Model view (IR vs template requirement)
# ---------------------------------------------------------------------------


def _model_payload() -> dict:
    from core.ir_validate import validate_problem_ir

    ir = {
        "problem_families": [{"id": "p_median"}],
        "entities": {"I": {"size": 6}, "J": {"size": 5}},
        "parameters": {
            "p": 3,
            "demand": [80, 120, 100, 90, 110, 70],
            "distance": [
                [4, 6, 9, 7, 8],
                [5, 3, 8, 6, 7],
                [9, 7, 4, 5, 6],
                [8, 6, 5, 3, 4],
                [6, 5, 7, 4, 3],
                [7, 8, 6, 5, 4],
            ],
        },
        "constraint_blocks": [
            {"block_id": "assignment", "parameters": {}},
            {"block_id": "cardinality", "parameters": {"p": 3}},
        ],
        "objective": {
            "block_id": "weighted_service_distance_objective",
            "parameters": {"distance": "给定"},
        },
    }
    report = validate_problem_ir(ir)
    return {"report": report}


class TestModelView:
    def test_empty_state_prompts_the_user(self):
        from web.views import render_model_view

        assert "尚未解析" in render_model_view(None)

    def test_shows_missing_template_block(self):
        from web.views import render_model_view

        view = render_model_view(_model_payload())

        assert "校验未通过" in view
        assert "| `link_assignment_to_open` | 缺失 |" in view
        assert "`assign_each_demand_once` | 命中" in view
        assert "weighted_service_distance_objective" in view

    def test_shows_validation_messages(self):
        from web.views import render_model_view

        view = render_model_view(_model_payload())

        assert "错误：" in view

    def test_json_view_is_the_normalized_ir(self):
        import json

        from web.views import render_model_json

        payload = _model_payload()
        rendered = json.loads(render_model_json(payload))

        assert rendered == payload["report"]["normalized_ir"]
        assert render_model_json(None) == ""


def test_agent_cache_evicts_the_least_recently_used(monkeypatch):
    from collections import OrderedDict

    import web.app as app

    monkeypatch.setattr(app, "_MAX_AGENTS", 2)
    monkeypatch.setattr(app, "_agents", OrderedDict())

    def factory(mode: str):
        return object()

    first = app._get_or_create_agent("a", "interactive", factory)
    second = app._get_or_create_agent("b", "interactive", factory)
    assert app._get_or_create_agent("a", "automatic", factory) is first
    third = app._get_or_create_agent("c", "interactive", factory)

    assert list(app._agents) == ["a", "c"]
    assert first is app._agents["a"]
    assert third is app._agents["c"]
    assert second not in app._agents.values()


def test_first_agent_build_uses_the_selected_mode(monkeypatch):
    from collections import OrderedDict

    import web.app as app

    monkeypatch.setattr(app, "_agents", OrderedDict())
    built: list[str] = []

    def factory(mode: str):
        built.append(mode)
        return object()

    app._get_or_create_agent("sid1", "automatic", factory)
    app._get_or_create_agent("sid1", "interactive", factory)

    # 只构造一次，且用首轮选中的模式；后续回合交给 apply_agent_mode 切换
    assert built == ["automatic"]


class TestModelStateFromSession:
    def test_reads_the_session_model_of_record(self, tmp_path, monkeypatch):
        import utils.session as session_mod
        from web.views import get_model_state

        monkeypatch.setattr(session_mod, "_SESSIONS_ROOT", tmp_path / "sessions")
        payload = _model_payload()
        session = session_mod.Session(session_id="web01")
        session_mod.write_model_of_record(session.model_file, payload["report"])

        view, raw = get_model_state("web01")

        assert "校验未通过" in view
        assert "assign_each_demand_once" in raw

    def test_unknown_session_is_empty(self, tmp_path, monkeypatch):
        import utils.session as session_mod
        from web.views import get_model_state

        monkeypatch.setattr(session_mod, "_SESSIONS_ROOT", tmp_path / "sessions")
        before = session_mod.Session.list_all()
        view, raw = get_model_state("0")

        assert "尚未解析" in view
        assert raw == ""
        assert session_mod.Session.list_all() == before

    def _artifact_session(self, tmp_path, monkeypatch):
        import utils.session as session_mod
        from core.ir_validate import validate_problem_ir
        from utils.artifact_store import ArtifactStore

        monkeypatch.setattr(session_mod, "_SESSIONS_ROOT", tmp_path / "sessions")
        session = session_mod.Session(session_id="web02")
        store = ArtifactStore(session)

        def add(name: str, distance: list[list[int]], objective: float) -> None:
            report = validate_problem_ir(
                {
                    "problem_families": [{"id": "p_median"}],
                    "entities": {"I": {"size": 2}, "J": {"size": 2}},
                    "parameters": {"p": 1, "distance": distance},
                    "constraint_blocks": [
                        {"block_id": "assign_each_demand_once"},
                        {"block_id": "link_assignment_to_open"},
                        {"block_id": "cardinality_open_p_facilities"},
                    ],
                    "objective": {"block_id": "weighted_service_distance_objective"},
                }
            )
            store.save_model_artifact(
                report, name=name, kind="baseline" if name == "baseline" else "scenario"
            )
            store.save_solve_artifact(
                report["normalized_ir"],
                status="Optimal",
                objective=objective,
                text=f"状态：最优\n[RESULT] Objective: {objective}",
            )

        add("baseline", [[1, 2], [2, 1]], 2210)
        add("cap400", [[1, 5], [5, 1]], 42)
        return session

    def test_reads_the_baseline_artifact_and_summary(self, tmp_path, monkeypatch):
        from web.views import get_model_state

        self._artifact_session(tmp_path, monkeypatch)

        view, raw = get_model_state("web02")

        assert "会话模型（2 个" in view
        assert "模型报告：baseline" in view
        assert "关联求解" in view
        assert "cap400" in view
        assert "problem_families" in raw

    def test_summary_uses_chinese_kind_labels(self, tmp_path, monkeypatch):
        from web.views import model_summary_markdown

        self._artifact_session(tmp_path, monkeypatch)

        summary = model_summary_markdown("web02")

        assert "| baseline | 当前基准 |" in summary
        assert "| cap400 | 模型修改（结构） |" in summary

    def test_selects_a_named_scenario(self, tmp_path, monkeypatch):
        from web.views import get_model_state

        self._artifact_session(tmp_path, monkeypatch)

        view, raw = get_model_state("web02", "cap400")

        assert "模型报告：cap400" in view
        assert "42" in view
        assert "problem_families" in raw

    def test_model_choices_list_versions_and_default_baseline(self, tmp_path, monkeypatch):
        from utils.artifact_store import ArtifactStore
        from web.views import list_model_choices

        session = self._artifact_session(tmp_path, monkeypatch)
        store = ArtifactStore(session)
        baseline = store.get_baseline_model()

        update = list_model_choices("web02")

        values = [value for _, value in update["choices"]]
        current_baseline = store.get_current_model("baseline")
        current_cap400 = store.get_current_model("cap400")
        assert baseline is not None
        assert current_baseline is not None
        assert current_cap400 is not None
        assert update["value"] == baseline.artifact_id
        assert current_baseline.artifact_id in values
        assert current_cap400.artifact_id in values
        assert len(values) == 2

    def test_baseline_pointer_is_labeled_even_when_kind_is_scenario(self, tmp_path, monkeypatch):
        import utils.session as session_mod
        from core.ir_validate import validate_problem_ir
        from utils.artifact_store import ArtifactStore
        from web.views import get_model_state

        monkeypatch.setattr(session_mod, "_SESSIONS_ROOT", tmp_path / "sessions")
        session = session_mod.Session(session_id="web03")
        store = ArtifactStore(session)
        report = validate_problem_ir(
            {
                "problem_families": [{"id": "p_median"}],
                "entities": {"I": {"size": 2}, "J": {"size": 2}},
                "parameters": {"p": 1, "distance": [[1, 2], [2, 1]]},
                "constraint_blocks": [
                    {"block_id": "assign_each_demand_once"},
                    {"block_id": "link_assignment_to_open"},
                    {"block_id": "cardinality_open_p_facilities"},
                ],
                "objective": {"block_id": "weighted_service_distance_objective"},
            }
        )
        store.save_model_artifact(report, name="cflp_base", kind="scenario", baseline=True)

        view, _ = get_model_state("web03")

        assert "baseline（当前基准）" in view

    def test_summary_shows_unassociated_solves(self, tmp_path, monkeypatch):
        from core.ir_validate import validate_problem_ir
        from utils.artifact_store import ArtifactStore
        from web.views import get_model_state

        session = self._artifact_session(tmp_path, monkeypatch)
        store = ArtifactStore(session)
        report = validate_problem_ir(
            {
                "problem_families": [{"id": "p_median"}],
                "entities": {"I": {"size": 2}, "J": {"size": 2}},
                "parameters": {"p": 1, "distance": [[2, 3], [3, 2]]},
                "constraint_blocks": [
                    {"block_id": "assign_each_demand_once"},
                    {"block_id": "link_assignment_to_open"},
                    {"block_id": "cardinality_open_p_facilities"},
                ],
                "objective": {"block_id": "weighted_service_distance_objective"},
            }
        )
        store.save_solve_artifact(
            report["normalized_ir"],
            status="Optimal",
            objective=99,
            text="scenario only",
            name="unlinked",
        )

        view, _ = get_model_state("web02")

        assert "未关联求解" in view
        assert "unlinked" in view
        assert "99" in view


class TestAgentSessionBinding:
    def test_agent_turn_persists_artifacts_in_browser_session(self, tmp_path, monkeypatch):
        import utils.session as session_mod
        from web.app import run_agent_turn

        monkeypatch.setattr(session_mod, "_SESSIONS_ROOT", tmp_path / "sessions")
        session_mod.Session(session_id="browser01")

        agent = MagicMock()

        def run_agent(*_args, **_kwargs):
            current = session_mod.get_session()
            session_mod.write_model_of_record(current.model_file, {"valid": True})
            current.save_code("print('Objective: 1')", "solve.py")
            return "模型求解完成"

        agent.run.side_effect = run_agent

        def factory(mode: str):
            return agent

        history, _, sid = run_agent_turn(factory, "question", [], "browser01", "interactive")

        assert sid == "browser01"
        assert history[-1]["content"] == "模型求解完成"
        session = session_mod.Session.load("browser01")
        assert session is not None
        assert session.load_model() is not None
        assert [path.name for path in session.list_code_files()] == ["solve.py"]


# ---------------------------------------------------------------------------
# Code view (edit and re-run the artifact in place)
# ---------------------------------------------------------------------------


class TestCodeView:
    def _prepare(self, tmp_path, monkeypatch) -> str:
        import utils.session as session_mod

        monkeypatch.setattr(session_mod, "_SESSIONS_ROOT", tmp_path / "sessions")
        session_mod.Session(session_id="code01").save_code("print('Objective: 1')", "a.py")
        return "code01"

    def test_list_choices_puts_newest_first(self, tmp_path, monkeypatch):
        from web.views import list_code_choices

        sid = self._prepare(tmp_path, monkeypatch)
        import utils.session as session_mod

        session_mod.Session(session_id=sid).save_code("print('Objective: 2')", "b.py")

        update = list_code_choices(sid)
        assert update["choices"] == ["b.py", "a.py"]

    def test_load_and_save_round_trip(self, tmp_path, monkeypatch):
        from web.views import load_code, save_code

        sid = self._prepare(tmp_path, monkeypatch)

        assert load_code(sid, "a.py") == "print('Objective: 1')"
        assert "已保存" in save_code(sid, "a.py", "print('Objective: 9')")
        assert load_code(sid, "a.py") == "print('Objective: 9')"

    def test_run_code_executes_the_edited_script(self, tmp_path, monkeypatch):
        from web.views import run_code

        sid = self._prepare(tmp_path, monkeypatch)
        output = run_code(sid, "a.py", "print('Objective: 2210')")

        assert "[RESULT] Objective: 2210" in output

    def test_missing_selection_is_reported(self, tmp_path, monkeypatch):
        from web.views import load_code, run_code, save_code

        sid = self._prepare(tmp_path, monkeypatch)

        assert load_code(sid, None) == ""
        assert "未选择文件" in save_code(sid, None, "print(1)")
        assert "未选择文件" in run_code(sid, None, "print(1)")


# ---------------------------------------------------------------------------
# main() argument parsing tests
# ---------------------------------------------------------------------------


class TestMain:
    def test_main_default_mode_is_cli(self):
        from main import main

        with (
            patch("main._run_cli") as mock_cli,
            patch("main._run_web") as mock_web,
            patch("sys.argv", ["main.py"]),
        ):
            main()
        mock_cli.assert_called_once()
        mock_web.assert_not_called()

    def test_main_cli_mode(self):
        from main import main

        with (
            patch("main._run_cli") as mock_cli,
            patch("main._run_web") as mock_web,
            patch("sys.argv", ["main.py", "--mode", "cli"]),
        ):
            main()
        mock_cli.assert_called_once()
        mock_web.assert_not_called()

    def test_main_web_mode(self):
        from main import main

        with (
            patch("main._run_cli") as mock_cli,
            patch("main._run_web") as mock_web,
            patch("sys.argv", ["main.py", "--mode", "web"]),
        ):
            main()
        mock_web.assert_called_once()
        mock_cli.assert_not_called()

    def test_main_default_agent_mode_is_interactive(self):
        from main import main

        with (
            patch("main._run_cli") as mock_cli,
            patch("sys.argv", ["main.py"]),
        ):
            main()
        assert mock_cli.call_args[0][0] == "interactive"

    def test_main_forwards_automatic_agent_mode(self):
        from main import main

        with (
            patch("main._run_cli") as mock_cli,
            patch("main._run_web") as mock_web,
            patch("sys.argv", ["main.py", "--mode", "web", "--agent-mode", "automatic"]),
        ):
            main()
        assert mock_web.call_args.args == ("automatic",)
        assert mock_web.call_args.kwargs["host"] == "127.0.0.1"
        assert mock_web.call_args.kwargs["port"] == 8080
        assert mock_web.call_args.kwargs["show"] is True
        mock_cli.assert_not_called()
