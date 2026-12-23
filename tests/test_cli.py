from unittest.mock import MagicMock, patch
import typer
from typer.testing import CliRunner
from agentl.cli import app
from agentl.main import AuthenticationError, MaxStepsError, NetworkError
from agentl.session.SessionStore import SessionError

runner = CliRunner()

def test_chat_single_mode():

    with patch("agentl.cli.LLMChannel"), patch("agentl.cli.ReActAgent") as MockAgent:
        mock_agent = MagicMock()
        mock_agent.chat.return_value = MagicMock(content="你好")
        mock_agent.trace = []
        MockAgent.return_value = mock_agent

        result = runner.invoke(app, ["chat", "测试问题"])

        assert result.exit_code == 0
        assert "你好" in result.stdout
        mock_agent.chat.assert_called_once()
        assert mock_agent.chat.call_args.kwargs["tools"]


@app.callback()
def main(ctx: typer.Context): ...


def test_chat_missing_config_exits_cleanly():
    with patch("agentl.cli.LLMChannel", side_effect=ValueError("API key is required")):
        result = runner.invoke(app, ["chat", "hi"])

    assert result.exit_code == 1
    assert "配置错误" in result.output
    assert "Traceback" not in result.output


def test_chat_auth_error_is_reported_without_traceback():
    with patch("agentl.cli.LLMChannel"), patch("agentl.cli.ReActAgent") as MockAgent:
        mock_agent = MagicMock()
        mock_agent.chat.side_effect = AuthenticationError("unauthorized", status_code=401)
        MockAgent.return_value = mock_agent

        result = runner.invoke(app, ["chat", "hi"])

    assert result.exit_code == 1
    assert "鉴权失败" in result.output
    assert "Traceback" not in result.output


def test_chat_network_error_is_reported_without_traceback():
    with patch("agentl.cli.LLMChannel"), patch("agentl.cli.ReActAgent") as MockAgent:
        mock_agent = MagicMock()
        mock_agent.chat.side_effect = NetworkError("connection refused")
        MockAgent.return_value = mock_agent

        result = runner.invoke(app, ["chat", "hi"])

    assert result.exit_code == 1
    assert "网络错误" in result.output
    assert "Traceback" not in result.output


def test_chat_session_option_resumes_existing_session():
    with patch("agentl.cli.LLMChannel"), patch("agentl.cli.ReActAgent") as MockAgent:
        mock_agent = MagicMock()
        mock_agent.chat.return_value = MagicMock(content="继续")
        mock_agent.session.id = "abc123"
        MockAgent.return_value = mock_agent

        result = runner.invoke(app, ["chat", "接着聊", "--session", "abc123"])

    assert result.exit_code == 0
    assert MockAgent.call_args.kwargs["session"] == "abc123"
    assert "已恢复会话 abc123" in result.output


def test_chat_without_session_reports_new_session_id():
    with patch("agentl.cli.LLMChannel"), patch("agentl.cli.ReActAgent") as MockAgent:
        mock_agent = MagicMock()
        mock_agent.chat.return_value = MagicMock(content="你好")
        mock_agent.session.id = "new-session-id"
        MockAgent.return_value = mock_agent

        result = runner.invoke(app, ["chat", "hi"])

    assert result.exit_code == 0
    assert MockAgent.call_args.kwargs["session"] is None
    assert "新会话 new-session-id" in result.output


def test_chat_unknown_session_is_reported_without_traceback():
    with patch("agentl.cli.LLMChannel"), patch(
        "agentl.cli.ReActAgent", side_effect=SessionError("Session with id missing does not exist.")
    ):
        result = runner.invoke(app, ["chat", "hi", "--session", "missing"])

    assert result.exit_code == 1
    assert "会话错误" in result.output
    assert "Traceback" not in result.output


def test_chat_max_steps_error_is_reported_without_traceback():
    with patch("agentl.cli.LLMChannel"), patch("agentl.cli.ReActAgent") as MockAgent:
        mock_agent = MagicMock()
        mock_agent.chat.side_effect = MaxStepsError(2)
        MockAgent.return_value = mock_agent

        result = runner.invoke(app, ["chat", "hi"])

    assert result.exit_code == 1
    assert "最大步数" in result.output
    assert "Traceback" not in result.output
