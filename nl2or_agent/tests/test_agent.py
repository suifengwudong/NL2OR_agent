"""Tests for agents/nl2or_agent.py build_nl2or_agent and helpers."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from agents.nl2or_agent import (
    _guard_project_imports,
    apply_agent_mode,
    build_nl2or_agent,
)
from core.ir_catalog import load_block_catalog
from core.prompt_loader import AGENT_MODES, load_system_prompt
from hamlet.core import CodeAgent

# 提示词预算：what-if 协议收敛后 interactive 约 15.7k 字符、automatic 约 15.6k，
# 留少量余量；超过预算说明又有规则被重复写进提示词。
_INTERACTIVE_PROMPT_BUDGET = 19_800
_AUTOMATIC_PROMPT_BUDGET = 19_400


def _what_if_section(prompt: str) -> str:
    """Return the single authoritative What-if section of *prompt*."""
    start = prompt.index("## What-if")
    end = prompt.index("\n## ", start + 1)
    return prompt[start:end]


# ---------------------------------------------------------------------------
# load_system_prompt tests
# ---------------------------------------------------------------------------


class TestLoadSystemPrompt:
    def test_returns_content_when_file_exists(self, tmp_path: Path):
        prompts_dir = tmp_path / "prompts"
        prompts_dir.mkdir()
        prompt_file = prompts_dir / "system.prompt.md"
        prompt_file.write_text("You are an OR agent.", encoding="utf-8")

        with patch("core.prompt_loader._PROMPTS_DIR", prompts_dir):
            result = load_system_prompt()

        assert result.startswith("You are an OR agent.")

    def test_returns_empty_string_when_file_missing(self, tmp_path: Path):
        empty_dir = tmp_path / "no_prompts"
        empty_dir.mkdir()

        with patch("core.prompt_loader._PROMPTS_DIR", empty_dir):
            result = load_system_prompt()

        # 没有提示词文件时返回空串；目录与 what_if 附录不再拼进提示词
        assert result == ""

    def test_each_mode_selects_its_own_workflow(self):
        interactive = load_system_prompt("interactive")
        automatic = load_system_prompt("automatic")

        assert "one step per user turn" in interactive
        assert "complete the whole pipeline in one turn" in automatic
        assert "one step per user turn" not in automatic
        assert "complete the whole pipeline in one turn" not in interactive

    def test_modes_share_core_and_ir_appendix_without_the_catalog(self):
        for mode in AGENT_MODES:
            prompt = load_system_prompt(mode)
            assert prompt.startswith("You are NL2OR")
            assert "## Compositional modeling" in prompt
            assert "Appendix: problem_ir_format" in prompt
            # 模型库不再静态展开进提示词：块定义只能来自检索工具
            assert "Canonical block_id catalog" not in prompt
            assert "需求唯一分配" not in prompt
            assert "典型模型" not in prompt
            assert "search_model_library" in prompt
            assert "describe_model" in prompt

    def test_prompt_size_is_independent_of_the_block_catalog(self, tmp_path: Path):
        """把积木块目录换成上百个条目，提示词长度必须不变。"""
        import json as _json

        big = tmp_path / "constraint_blocks.json"
        blocks = [
            {
                "id": f"synthetic_block_{i}",
                "category": "synthetic",
                "name": f"块{i}",
                "description": "x" * 80,
                "math": "\\sum x",
                "parameters": [],
            }
            for i in range(150)
        ]
        big.write_text(
            _json.dumps({"schema_version": 2, "blocks": blocks}, ensure_ascii=False),
            encoding="utf-8",
        )

        plain = load_system_prompt("automatic")
        with patch("core.ir_catalog._BLOCKS_PATH", big):
            loaded = load_block_catalog(big)
            assert len(loaded["blocks"]) == 150
        assert load_system_prompt("automatic") == plain

    def test_unknown_mode_raises(self):
        with pytest.raises(ValueError, match="interactive"):
            load_system_prompt("nonsense")

    def test_prompts_route_solving_through_solve_ir_first(self):
        """求解默认走确定性快路径，run_solver 只作为库外块的退路。"""
        for mode in AGENT_MODES:
            prompt = load_system_prompt(mode)
            assert "solve_ir" in prompt
            assert "solve_ir" in prompt.split("Fall back to `run_solver")[0]
            assert "without executable semantics" in prompt

    def test_what_if_protocol_is_stated_once_and_follows_the_patch_flow(self):
        for mode in AGENT_MODES:
            prompt = load_system_prompt(mode)
            assert prompt.count("## What-if") == 1
            assert prompt.count("create_model_patch(base_model_id=") == 1
            section = _what_if_section(prompt)
            assert "Baseline first (`solve_ir(ir)`)" in section
            assert "create_model_patch(base_model_id=" in section
            assert "solve_ir(model_artifact_id=<patch_id>" in section
            assert 'validate_problem_ir(ir, name="cap400", kind="scenario")' in section
            assert "solve_ir(model_artifact_id=<model_id>" in section
            assert "Do not re-validate the baseline" in section
            assert "those solves are unassociated" in section
            assert "[MODEL_MATH:name]" in section
            assert "An infeasible scenario gets no objective value" in section
            assert "Never compare across baseline versions or different objective blocks" in section

    def test_what_if_protocol_is_not_repeated_in_the_workflows(self):
        for mode in AGENT_MODES:
            workflow = load_system_prompt(mode).split("## Workflow", 1)[-1]
            assert "create_model_patch(" not in workflow
            assert "solve_ir(model_artifact_id=" not in workflow

    def test_outdated_what_if_advice_is_gone(self):
        for mode in AGENT_MODES:
            prompt = load_system_prompt(mode)
            assert "once per override set" not in prompt
            assert "tabulate the `[RESULT]` values yourself" not in prompt
            assert "Use that only for throwaway comparisons" not in prompt
            assert "what_if manual" not in prompt
            assert "Appendix: what_if" not in prompt
            assert "what-if manual" not in prompt.lower()

    def test_interactive_what_if_turn_rules(self):
        prompt = load_system_prompt("interactive")

        assert "Several scenarios given in one turn" in prompt
        assert "do not confirm them one by one" in prompt
        assert "ask for the parameter and value first" in prompt
        assert "reuses the baseline solve" in prompt
        assert "validate_problem_ir(ir, baseline=True)" in prompt
        assert "revise=True" in prompt
        assert "[SOLVE_RESULT:name]" in prompt

    def test_automatic_what_if_finishes_in_one_turn(self):
        assert "finish them in this same turn" in load_system_prompt("automatic")

    def test_what_if_prompt_budget(self):
        interactive = load_system_prompt("interactive")
        automatic = load_system_prompt("automatic")

        assert len(interactive) <= _INTERACTIVE_PROMPT_BUDGET
        assert len(automatic) <= _AUTOMATIC_PROMPT_BUDGET
        assert 2700 <= len(_what_if_section(interactive)) <= 3000


# ---------------------------------------------------------------------------
# _guard_project_imports tests
# ---------------------------------------------------------------------------


class TestProjectImportGuard:
    @pytest.mark.parametrize(
        "code",
        [
            "from tools import solve_ir",
            "import tools",
            "import core.block_model",
            "from core.prompt_loader import load_system_prompt",
            "import utils.helpers",
            "import agents.nl2or_agent",
            "import benchmarks.bench_suite",
            "from benchmarks import runner",
            "import web.server",
            "from web import app",
            "import main",
            "import json\nimport tools",
            "from tools import *",
        ],
    )
    def test_project_package_imports_are_rejected(self, code: str):
        with pytest.raises(ValueError, match="solve_ir"):
            _guard_project_imports(code)

    @pytest.mark.parametrize(
        "code",
        [
            "import json\nimport pulp",
            "import gurobipy\nimport numpy\nimport pandas\nimport scipy.optimize",
            "from math import sqrt\nfrom collections import Counter",
            "import importlib\nimportlib.import_module('json')",
            "from importlib import import_module\nimport_module('math')",
            "value = 1 + 1",
        ],
    )
    def test_other_imports_pass(self, code: str):
        _guard_project_imports(code)

    def test_importlib_import_module_is_rejected(self):
        code = "import importlib\nimportlib.import_module('tools')"
        with pytest.raises(ValueError, match="solve_ir"):
            _guard_project_imports(code)

    def test_aliased_importlib_is_rejected(self):
        code = "import importlib as il\nil.import_module(name='agents.nl2or_agent')"
        with pytest.raises(ValueError, match="solve_ir"):
            _guard_project_imports(code)

    def test_from_importlib_import_module_is_rejected(self):
        code = "from importlib import import_module\nimport_module('core')"
        with pytest.raises(ValueError, match="solve_ir"):
            _guard_project_imports(code)

    def test_builtin_import_is_rejected(self):
        with pytest.raises(ValueError, match="solve_ir"):
            _guard_project_imports("__import__('utils')")

    def test_error_does_not_echo_internal_package_names(self):
        with pytest.raises(ValueError) as excinfo:
            _guard_project_imports("import core.block_model")
        message = str(excinfo.value)
        for name in ("tools", "core", "utils", "agents", "benchmarks", "web", "main"):
            assert name not in message
        assert "pulp" not in message

    def test_benchmarks_web_main_error_is_neutral(self):
        for code in ("import benchmarks.bench_suite", "import web.server", "import main"):
            with pytest.raises(ValueError, match="solve_ir") as excinfo:
                _guard_project_imports(code)
            message = str(excinfo.value)
            for name in ("tools", "core", "utils", "agents", "benchmarks", "web", "main"):
                assert name not in message

    def test_dynamic_module_name_is_not_guessed(self):
        _guard_project_imports("import importlib\nname = 'tools'\nimportlib.import_module(name)")

    def test_syntax_error_is_left_to_the_interpreter(self):
        _guard_project_imports("from tools import")


# ---------------------------------------------------------------------------
# build_nl2or_agent tests
# ---------------------------------------------------------------------------


class TestBuildNl2orAgent:
    @pytest.fixture(autouse=True)
    def _ensure_model_env(self, monkeypatch) -> None:
        monkeypatch.setenv("HAMLET_MODEL_ID", "openai/gpt-4o-mini")

    def test_returns_code_agent(self):
        agent = build_nl2or_agent(verbosity_level=0)
        assert isinstance(agent, CodeAgent)

    def test_agent_name(self):
        agent = build_nl2or_agent(verbosity_level=0)
        assert agent.name == "NL2OR"

    def test_tools_loaded(self):
        agent = build_nl2or_agent(verbosity_level=0)
        tool_names = [t.name for t in agent.tools.values()]
        # 十个项目工具（检索、描述、校验、补丁、文档、执行、求解、what-if、审批、组合）+ final_answer
        assert sorted(tool_names) == [
            "compose_model",
            "create_model_patch",
            "describe_model",
            "final_answer",
            "model_math",
            "review_proposal",
            "run_solver",
            "search_model_library",
            "solve_ir",
            "validate_problem_ir",
            "what_if",
        ]

    def test_executor_rejects_project_imports(self):
        agent = build_nl2or_agent(verbosity_level=0)
        with pytest.raises(ValueError, match="solve_ir") as excinfo:
            agent.python_executor("from tools import solve_ir")
        message = str(excinfo.value)
        for name in ("tools", "core", "utils", "agents", "benchmarks", "web", "main"):
            assert name not in message

    def test_executor_rejects_benchmarks_web_main(self):
        agent = build_nl2or_agent(verbosity_level=0)
        for code in ("import benchmarks.bench_suite", "import web.server", "import main"):
            with pytest.raises(ValueError, match="solve_ir"):
                agent.python_executor(code)

    def test_executor_still_allows_standard_imports(self):
        agent = build_nl2or_agent(verbosity_level=0)
        output = agent.python_executor("import json\nvalue = json.dumps([1, 2])")
        assert output.is_final_answer is False

    def test_model_id_from_env(self, monkeypatch):
        monkeypatch.setenv("HAMLET_MODEL_ID", "openai/gpt-4o-mini")
        agent = build_nl2or_agent(verbosity_level=0)
        assert isinstance(agent, CodeAgent)

    def test_reasoning_off_goes_through_extra_body(self, monkeypatch):
        """思考 token 占 completion 的八成，HAMLET_REASONING=off 时关掉。

        litellm 不认识这个模型 id，reasoning_effort 会在过滤阶段被丢掉，
        所以只能走 extra_body。
        """
        monkeypatch.setenv("HAMLET_REASONING", "off")
        agent = build_nl2or_agent(verbosity_level=0)
        assert agent.model.kwargs["extra_body"] == {"reasoning": {"enabled": False}}

    def test_reasoning_left_to_the_provider_by_default(self, monkeypatch):
        monkeypatch.delenv("HAMLET_REASONING", raising=False)
        agent = build_nl2or_agent(verbosity_level=0)
        assert "extra_body" not in agent.model.kwargs

    def test_raises_when_no_env(self, monkeypatch):
        monkeypatch.delenv("HAMLET_MODEL_ID", raising=False)
        with pytest.raises(ValueError, match="HAMLET_MODEL_ID"):
            build_nl2or_agent(verbosity_level=0)

    @pytest.mark.parametrize("lib", ["numpy", "scipy.optimize", "pulp", "pandas"])
    def test_authorized_imports_include_required_libs(self, lib: str):
        agent = build_nl2or_agent(verbosity_level=0)
        assert lib in agent.additional_authorized_imports

    def test_no_prompt_templates_when_prompt_file_missing(self, tmp_path: Path):
        empty_dir = tmp_path / "empty_prompts"
        empty_dir.mkdir()
        with patch("core.prompt_loader._PROMPTS_DIR", empty_dir):
            agent = build_nl2or_agent(verbosity_level=0)
        assert isinstance(agent, CodeAgent)

    def test_uses_markdown_code_block_tags(self):
        """Agent must parse markdown ```python fences (deepseek-native), not
        HAMLET's default ``<code>`` XML tags."""
        agent = build_nl2or_agent(verbosity_level=0)
        assert agent.code_block_tags == ("```python", "```")

    def test_bare_code_fallback_parses(self):
        """Regression: deepseek sometimes emits a bare ``final_answer(...)``
        with no code fences; HAMLET appends the closing fence and fails to
        parse.  Our patch must fall back to treating the bare code as valid."""
        import ast

        import hamlet.core.agents as hamlet_agents

        build_nl2or_agent(verbosity_level=0)
        parse_fn = hamlet_agents.parse_several_code_blobs

        # Simulate the exact failure: model emits bare final_answer without
        # opening fence, and HAMLET auto-appends the closing fence.
        bare = 'final_answer("""请确认：\np-中位问题，p=2""")'
        raw = bare + "```"
        actions, strategy, _ = parse_fn(raw, ("```python", "```"))

        assert strategy is None
        assert len(actions) == 1
        # Recovered code must be syntactically valid Python and call final_answer.
        ast.parse(actions[0])
        assert "final_answer" in actions[0]

    def test_markdown_fenced_block_parses(self):
        """A well-formed markdown code fence must still parse via the fallback
        path (i.e. patch must not break normal HAMLET parsing)."""
        import hamlet.core.agents as hamlet_agents

        build_nl2or_agent(verbosity_level=0)
        parse_fn = hamlet_agents.parse_several_code_blobs

        raw = "```python\nprint(1 + 1)\n```"
        actions, strategy, _ = parse_fn(raw, ("```python", "```"))
        assert "print(1 + 1)" in actions[0]

    def test_several_blocks_without_early_stop_are_merged(self):
        """模型把每次工具调用各写一块时，按顺序合并成同一段程序。"""
        import hamlet.core.agents as hamlet_agents

        build_nl2or_agent(verbosity_level=0)
        parse_fn = hamlet_agents.parse_several_code_blobs

        raw = (
            "```python\nprint(search_model_library('选址'))\n```\n\n"
            "```python\nprint(search_model_library('容量'))\n```\n\n"
            "```python\nprint(describe_model('facility_location'))\n```"
        )
        actions, strategy, _ = parse_fn(raw, ("```python", "```"))

        assert strategy is None
        assert len(actions) == 1
        assert "search_model_library('选址')" in actions[0]
        assert "search_model_library('容量')" in actions[0]
        assert "describe_model('facility_location')" in actions[0]

    def test_single_block_with_empty_early_stop_is_accepted(self):
        """单块后面跟一个空的 Early Stop Code，不应被当成协议冲突。"""
        import hamlet.core.agents as hamlet_agents

        build_nl2or_agent(verbosity_level=0)
        parse_fn = hamlet_agents.parse_several_code_blobs

        raw = (
            "```python\nprint(1 + 1)\n```\n\nEarly Stop Strategy: code\nEarly Stop Code:\n```\n```"
        )
        actions, strategy, _ = parse_fn(raw, ("```python", "```"))

        assert strategy is None
        assert actions == ["print(1 + 1)"]

    def test_dsml_native_tool_call_is_unwrapped(self):
        """DeepSeek 原生工具调用标记里的 code 参数按单个动作执行。"""
        import hamlet.core.agents as hamlet_agents

        build_nl2or_agent(verbosity_level=0)
        parse_fn = hamlet_agents.parse_several_code_blobs

        raw = (
            "<｜DSML｜ calls>\n"
            '<｜DSML｜ invoke name="python_interpreter">\n'
            '<｜DSML｜ parameter name="code" string="true">import json\nprint(1)\n'
            "</｜DSML｜ parameter>\n"
            "</｜DSML｜ invoke>\n"
            "</｜DSML｜ calls>"
        )
        actions, strategy, _ = parse_fn(raw, ("```python", "```"))

        assert strategy is None
        assert actions == ["import json\nprint(1)"]

    def test_plain_prose_with_a_placeholder_is_rejected(self):
        """纯文本答复属于提示词违约，由解析器回喂错误让模型重试，不猜测包裹。"""
        import hamlet.core.agents as hamlet_agents

        build_nl2or_agent(verbosity_level=0)
        parse_fn = hamlet_agents.parse_several_code_blobs

        raw = (
            "请确认以下模型是否符合你的问题：\n\n[MODEL_MATH\\]\n\n"
            "以上就是本问题的数学模型。\n\n请回复确认。```"
        )
        with pytest.raises(Exception, match="regex pattern"):
            parse_fn(raw, ("```python", "```"))

    def test_valid_early_stop_flow_is_untouched(self):
        """原生的多块 + Early Stop 协议保持 HAMLET 的语义，不被合并。"""
        import hamlet.core.agents as hamlet_agents

        build_nl2or_agent(verbosity_level=0)
        parse_fn = hamlet_agents.parse_several_code_blobs

        raw = (
            "Code#1:\n```python\nx = 1\n```\n"
            "Code#2:\n```python\nprint(x)\n```\n"
            "Early Stop Strategy: code\nEarly Stop Code:\n```python\nprint(x)\n```"
        )
        actions, strategy, _ = parse_fn(raw, ("```python", "```"))

        assert strategy == "code"
        assert actions == ["x = 1", "print(x)"]

    def test_default_mode_is_interactive(self):
        agent = build_nl2or_agent(verbosity_level=0)
        assert "one step per user turn" in agent.prompt_templates["system_prompt"]

    def test_automatic_mode_prompt(self):
        agent = build_nl2or_agent(mode="automatic", verbosity_level=0)
        assert "complete the whole pipeline in one turn" in agent.prompt_templates["system_prompt"]

    def test_apply_agent_mode_switches_workflow(self):
        agent = build_nl2or_agent(verbosity_level=0)
        interactive_prompt = agent.prompt_templates["system_prompt"]

        # 同模式的回合不再重建提示词
        apply_agent_mode(agent, "interactive")
        assert agent.prompt_templates["system_prompt"] == interactive_prompt

        apply_agent_mode(agent, "automatic")
        assert "complete the whole pipeline in one turn" in agent.prompt_templates["system_prompt"]

        apply_agent_mode(agent, "interactive")
        assert "one step per user turn" in agent.prompt_templates["system_prompt"]

    def test_build_and_prompt_evaluation_are_silent(self, capsys):
        """HAMLET 在 initialize_system_prompt 里残留 print，补丁必须把它静音。"""
        agent = build_nl2or_agent(verbosity_level=0)

        assert agent.system_prompt  # 求值仍然成功
        assert capsys.readouterr().out == ""

    def test_startup_banner_follows_verbosity(self, capsys):
        build_nl2or_agent(verbosity_level=0)
        assert capsys.readouterr().out == ""

        build_nl2or_agent(verbosity_level=1)
        assert "Using model" in capsys.readouterr().out

    def test_unknown_mode_raises(self):
        with pytest.raises(ValueError, match="interactive"):
            build_nl2or_agent(mode="nonsense", verbosity_level=0)
