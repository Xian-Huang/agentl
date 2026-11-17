from dataclasses import dataclass
from enum import Enum
import json
import os
from typing import Any
import httpx

from .session.SessionStore import Session, SessionStore
from .provider import ChatChannel
from .register import get_tool, ToolExecuteError
from . import tools
import uuid

deepseek_api_key = os.getenv("DEEPSEEK_API_KEY")
BASE_URL = os.getenv("OPENAI_BASE_URL", "https://api.deepseek.com")
MODEL = os.getenv("MODEL", "deepseek-chat")


class ProviderError(Exception):
    """Error returned by the model provider."""

    def __init__(self, message: str, *, status_code: int | None = None, retryable: bool = False):
        super().__init__(message)
        self.status_code = status_code
        self.retryable = retryable


class AuthenticationError(ProviderError):
    """The provider rejected the credentials."""


class RateLimitError(ProviderError):
    """The provider asked the client to slow down."""


class ProviderTimeoutError(ProviderError):
    """The model request timed out."""


class NetworkError(ProviderError):
    """The model request failed before receiving a response."""


class MaxStepsError(RuntimeError):
    """The agent reached its step limit before producing a final answer."""

    def __init__(self, max_steps: int):
        super().__init__(f"Agent reached max_steps={max_steps} before producing a final answer")
        self.max_steps = max_steps


class StopReason(str, Enum):
    """Why an agent run stopped."""

    FINAL_ANSWER = "final_answer"
    MAX_STEPS_REACHED = "max_steps_reached"
    ERROR = "error"


@dataclass
class RunResult:
    session_id: str
    run_id: str
    content: str | None
    step: int
    trace: list[dict]
    stop_reason: StopReason

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "run_id": self.run_id,
            "content": self.content,
            "step": self.step,
            "trace": self.trace,
            "stop_reason": self.stop_reason.value,
        }


class LLMChannel:

    def __init__(
        self,
        api_key: str | None = deepseek_api_key,
        base_url: str = BASE_URL,
        model: str = MODEL,
    ):

        if not api_key or not api_key.strip():
            raise ValueError("API key is required. Set DEEPSEEK_API_KEY or pass api_key explicitly.")

        if not base_url:
            raise ValueError("base_url can not be empty")

        if not model:
            raise ValueError("model name can not be empty")

        self.api_key = api_key
        self.base_url = base_url
        self.model = model

    def send_request(
        self,
        messages: list,
        tools: list | None = None,
        temperature: float = 0.7,
        max_tokens: int = 150,
    ):

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.model,
            "temperature": temperature,
            "messages": messages,
            "max_tokens": max_tokens,
        }

        if tools:
            payload["tools"] = tools

        try:
            resp = httpx.post(
                url=f"{self.base_url.rstrip('/')}/v1/chat/completions",
                headers=headers,
                json=payload,
                timeout=30,
            )
        except httpx.TimeoutException as exc:
            raise ProviderTimeoutError(
                "Model request timed out after 30 seconds",
                retryable=True,
            ) from exc
        except httpx.RequestError as exc:
            raise NetworkError(
                f"Could not reach model provider: {exc}",
                retryable=True,
            ) from exc

        if resp.status_code != 200:
            body = (resp.text or "")[:500]
            message = f"Request failed with status code {resp.status_code}: {body}"
            if resp.status_code in (401, 403):
                raise AuthenticationError(message, status_code=resp.status_code, retryable=False)
            if resp.status_code == 429:
                raise RateLimitError(message, status_code=resp.status_code, retryable=True)
            if resp.status_code >= 500:
                raise ProviderError(message, status_code=resp.status_code, retryable=True)
            raise ProviderError(message, status_code=resp.status_code, retryable=False)

        try:
            return resp.json()["choices"][0]["message"]
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise ProviderError("Provider returned an invalid response payload", retryable=False) from exc


class ReActAgent:

    def __init__(self, channel: ChatChannel, session: str | None = None, max_steps: int = 8, max_retry: int = 3):
        if max_steps < 1:
            raise ValueError("max_steps must be at least 1")

        if max_retry < 1:
            raise ValueError("max_retry must be at least 1")

        self._max_retry = max_retry
        self._max_steps = max_steps
        self.store = SessionStore()
        if session:
            self.session = self.store.load(session)
        else:
            self.session = Session()

        self.store.save(self.session)
        self.channel = channel
        self.trace = []

    def send_messages(
        self,
        messages: list,
        tools: list | None = None,
        temperature: float = 0.7,
        max_tokens: int = 150,
    ):
        """
        Send a request to the LLM channel and return the response.
        """
        if self._max_retry < 1:
            raise ValueError("max_retry must be at least 1")

        for attempt in range(self._max_retry):
            try:
                response = self.channel.send_request(
                    messages=messages,
                    tools=tools,
                    temperature=temperature,
                    max_tokens=max_tokens,
                )
                if response is None:
                    raise ProviderError("Provider returned an empty response", retryable=True)
                return response
            except Exception as exc:
                retryable = getattr(exc, "retryable", True)
                if not retryable or attempt == self._max_retry - 1:
                    raise exc

        raise AssertionError("unreachable")

    def _execute_tool(self, tool_call: dict):
        """
        Execute the tool call and return the result.
        """
        function_data = tool_call.get("function", {})
        function_name = function_data.get("name", None)
        function_args = function_data.get("arguments", None)
        trace = {
            "tool_call": tool_call,
            "function_name": function_name,
        }
        try:
            if not isinstance(function_args, str):
                raise ValueError("tool arguments must be a JSON string")
            function_args = json.loads(function_args)
            trace["function_args"] = function_args
        except (json.JSONDecodeError, ValueError) as exc:
            trace["tool_result"] = json.dumps(
                {
                    "ok": False,
                    "error": {
                        "type": "invalid_tool_arguments",
                        "message": str(exc),
                        "retryable": False,
                    },
                },
                ensure_ascii=False,
            )
            return trace

        try:
            function = get_tool(fnname=function_name)
            tool_result = function.execute(**function_args)
            trace["tool_result"] = str(tool_result)
        except KeyError as e:
            trace["tool_result"] = f"Not Found the tool:{function_name}"
        except ToolExecuteError as e:
            trace["tool_result"] = f"Tool Execute Error:{e}"
        except Exception as e:
            trace["tool_result"] = f"Error:{e}"

        return trace

    def chat(self, input, tools: list | None = None, temperature: float = 0.7, max_tokens: int = 150) -> RunResult:
        """
        Chat with the ReAct agent using the provided messages and tools.
        """

        self.trace = []
        self.run_id = uuid.uuid4().hex

        self.session.messages.append({"role": "user", "content": input})
        try:
            for step in range(self._max_steps):

                response = self.send_messages(
                    messages=self.session.messages,
                    tools=tools,
                    temperature=temperature,
                    max_tokens=max_tokens,
                )
                step_trace = {
                    "step": step,
                    "model": response,
                    "tools": [],
                }
                self.trace.append(step_trace)
                
                self.session.messages.append(response)
                tool_calls = response.get("tool_calls")
                
                if not tool_calls:
                    return RunResult(
                        content=response.get("content"),
                        step=step,
                        trace=list(self.trace),
                        stop_reason=StopReason.FINAL_ANSWER,
                        session_id=self.session.id,
                        run_id=self.run_id,
                    )

                for tool_call in tool_calls:
                    tool_trace = self._execute_tool(tool_call)
                    step_trace["tools"].append(tool_trace)
                    self.session.messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tool_call["id"],
                            "content": tool_trace['tool_result'],
                        }
                    )
            raise MaxStepsError(self._max_steps)
        finally:
            self.store.save(self.session)
