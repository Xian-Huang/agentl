import json
from typing import Optional

import typer
from rich.prompt import Prompt

from .main import (
    AuthenticationError,
    LLMChannel,
    MaxStepsError,
    NetworkError,
    ProviderError,
    ProviderTimeoutError,
    RateLimitError,
    ReActAgent,
)
from .register import get_tools_schema, _TOOLS

app = typer.Typer(no_args_is_help=True)


@app.callback()
def main() -> None:
    """Agentl command line interface."""


def _show_error(message: str, error: Exception | None = None, verbose: bool = False) -> None:
    typer.secho(message, fg=typer.colors.RED, err=True)
    if verbose and error is not None:
        typer.secho(f"{type(error).__name__}: {error}", fg=typer.colors.YELLOW, err=True)


def _create_agent() -> ReActAgent:
    try:
        return ReActAgent(channel=LLMChannel())
    except ValueError as exc:
        _show_error(f"配置错误：{exc}", exc)
        raise typer.Exit(1) from exc


def _chat_once(agent: ReActAgent, user_input: str, tools: list[dict], verbose: bool) -> bool:
    try:
        response = agent.chat(input=user_input, tools=tools)
    except AuthenticationError as exc:
        _show_error("鉴权失败：请检查 DEEPSEEK_API_KEY 是否正确，并确认账号有模型访问权限。", exc, verbose)
        return False
    except RateLimitError as exc:
        _show_error("请求被限流：请稍后重试。", exc, verbose)
        return False
    except ProviderTimeoutError as exc:
        _show_error("模型请求超时：请检查网络后重试。", exc, verbose)
        return False
    except NetworkError as exc:
        _show_error("网络错误：无法连接到模型服务。", exc, verbose)
        return False
    except MaxStepsError as exc:
        _show_error(f"达到最大步数（{exc.max_steps}）仍未得到最终回答，已停止本次运行。", exc, verbose)
        return False
    except ProviderError as exc:
        _show_error(f"模型服务错误：{exc}", exc, verbose)
        return False
    except RuntimeError as exc:
        _show_error(f"运行错误：{exc}", exc, verbose)
        return False
    except Exception as exc:
        _show_error(f"运行失败：{exc}", exc, verbose)
        return False

    print(response.get("content") or "[模型未返回文本内容]")
    return True


@app.command()
def chat(input_value: Optional[str] = typer.Argument(None), verbose: bool = typer.Option(False, "-v")):
    """Chat to agent"""

    agent = _create_agent()
    tools = get_tools_schema()

    if input_value:
        if not _chat_once(agent, input_value, tools, verbose):
            raise typer.Exit(1)
        return

    while True:
        try:
            user_input = Prompt.ask("[green]You[/green]")
        except (EOFError, KeyboardInterrupt):
            break

        if user_input.lower() in ["exit", "q", "quit"]:
            break

        _chat_once(agent, user_input, tools, verbose)


tools_app = typer.Typer()
app.add_typer(tools_app, name="tools", help="Tools management commands")


@tools_app.command("list")
def list_tools():
    """List all tools"""
    for name, tool in _TOOLS.items():
        print(f"{name}: {tool.get_description()}")
        print(f"  parameters: {json.dumps(tool.get_parameters(), ensure_ascii=False)}")
