"""NL2OR Agent — entry point.

Interfaces
----------
CLI (default)
    uv run python src/main.py
    uv run python src/main.py --mode cli

Web (NiceGUI)
    uv run python src/main.py --mode web

Agent modes
-----------
`--agent-mode interactive` (default) advances one workflow step per user turn.
`--agent-mode automatic` runs the whole pipeline in a single turn.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from dotenv import load_dotenv

# Allow imports from the project root when running directly
sys.path.insert(0, str(Path(__file__).parent))

load_dotenv()


def _run_cli(agent_mode: str = "interactive") -> None:
    """Interactive CLI loop: read user input, run the agent, print the result."""
    from agents import build_nl2or_agent
    from agents.runtime import run_turn
    from utils.session import get_session, prune_old_sessions

    # 与 Web 一致：启动时回收过期会话
    prune_old_sessions(max_age_days=30)

    print("=" * 60)
    print(f"  NL2OR Agent  [{agent_mode}]  (输入 'quit' 或 'exit' 退出)")
    print("=" * 60)
    print()

    agent = build_nl2or_agent(mode=agent_mode, verbosity_level=0)
    session_id = get_session().session_id
    while True:
        try:
            user_input = input("用户 > ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n再见！")
            break

        if not user_input:
            continue
        if user_input.lower() in {"quit", "exit", "q", "退出"}:
            print("再见！")
            break

        result = run_turn(
            user_input,
            session_id=session_id,
            mode=agent_mode,
            agent=agent,
        )
        if result.error:
            print(f"\n[错误] {result.error}\n")
            continue

        print(f"\nNL2OR > {result.answer}\n")
        model_status = "已生成" if result.model_ready else "未生成"
        print(
            f"[产物] 模型：{model_status}；"
            f"代码：{len(result.code_files)} 个文件；"
            f"会话目录：{result.workspace}"
        )
        if result.code_files:
            print("[代码文件] " + ", ".join(str(path) for path in result.code_files))


def _run_web(
    agent_mode: str = "interactive",
    *,
    host: str = "127.0.0.1",
    port: int = 8080,
    show: bool = True,
) -> None:
    """Launch the NL2OR web GUI.

    Each browser tab gets its own agent instance (keyed by the page's session
    state) so conversation history and solver artifacts are isolated per user.
    The mode selector in the UI starts on *agent_mode*.
    """
    from agents import build_nl2or_agent
    from web import launch_web
    from utils.session import prune_old_sessions

    prune_old_sessions(max_age_days=30)

    def agent_factory(mode: str):
        return build_nl2or_agent(mode=mode, verbosity_level=0)

    launch_web(
        agent_factory,
        default_mode=agent_mode,
        host=host,
        port=port,
        show=show,
    )


def main() -> None:
    from core.prompt_loader import AGENT_MODES

    parser = argparse.ArgumentParser(
        description="NL2OR Agent — 将自然语言运筹学问题转化为数学模型并自动求解"
    )
    parser.add_argument(
        "--mode",
        choices=["cli", "web"],
        default="cli",
        help="运行界面：cli（命令行，默认）或 web（NiceGUI 界面）",
    )
    parser.add_argument(
        "--agent-mode",
        choices=list(AGENT_MODES),
        default="interactive",
        help=("Agent 工作模式：interactive（逐步，默认）或 automatic（自动，一次完成建模与求解）"),
    )
    parser.add_argument("--host", default="127.0.0.1", help="Web 监听地址（默认 127.0.0.1）")
    parser.add_argument("--port", type=int, default=8080, help="Web 端口（默认 8080）")
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Web 模式启动时不自动打开浏览器",
    )
    args = parser.parse_args()

    if args.mode == "web":
        _run_web(
            args.agent_mode,
            host=args.host,
            port=args.port,
            show=not args.no_browser,
        )
    else:
        _run_cli(args.agent_mode)


if __name__ == "__main__":
    main()
