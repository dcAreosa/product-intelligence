"""Loopback-only HTTP adapter for llama.cpp (`llama-server`) OpenAI-compatible tool calling."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, cast
from urllib.parse import urlparse

import httpx

from product_intelligence.domain.ai_analyst import (
    DEFAULT_ANALYST_TIMEOUT_SECONDS,
    DEFAULT_CONTEXT_WINDOW_TOKENS,
    AiChatMessage,
    AiToolDefinition,
    LlmClient,
    LlmCompletionResponse,
    LlmMalformedResponseError,
    LlmProposedToolCall,
    LlmProviderCapabilities,
    LlmTimeoutError,
    LlmUnavailableError,
)

_LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})


def validate_loopback_base_url(base_url: str) -> str:
    """Validate that the local LLM runtime binds exclusively to loopback HTTP(S)."""
    cleaned = base_url.strip().rstrip("/")
    parsed = urlparse(cleaned)
    host = (parsed.hostname or "").strip().lower()
    if parsed.scheme not in {"http", "https"} or host not in _LOOPBACK_HOSTS:
        raise ValueError(
            "Local LLM base_url must use a loopback host (127.0.0.1, localhost, ::1); "
            f"got {base_url!r}."
        )
    return cleaned


@dataclass(frozen=True, slots=True)
class LlamaCppClientConfig:
    """Configuration for loopback llama.cpp OpenAI-compatible `/v1/chat/completions`."""

    base_url: str = "http://127.0.0.1:8081"
    model_id: str | None = None
    seed: int = 42
    timeout_seconds: float = DEFAULT_ANALYST_TIMEOUT_SECONDS
    max_context_tokens: int = DEFAULT_CONTEXT_WINDOW_TOKENS
    verify_ssl: bool = True

    def validated_base_url(self) -> str:
        """Validate and return normalized loopback base URL."""
        return validate_loopback_base_url(self.base_url)


def _serialize_message(msg: AiChatMessage) -> dict[str, object]:
    out: dict[str, object] = {"role": msg.role, "content": msg.content}
    if msg.role == "assistant" and msg.tool_calls:
        out["tool_calls"] = [
            {
                "id": tc.call_id,
                "type": "function",
                "function": {
                    "name": tc.tool_name,
                    "arguments": (
                        tc.raw_arguments
                        if tc.raw_arguments is not None
                        else json.dumps(
                            dict(tc.arguments), ensure_ascii=False, separators=(",", ":")
                        )
                    ),
                },
            }
            for tc in msg.tool_calls
        ]
    if msg.role == "tool":
        if msg.tool_call_id:
            out["tool_call_id"] = msg.tool_call_id
        if msg.name:
            out["name"] = msg.name
    return out


def _serialize_tool(tool: AiToolDefinition) -> dict[str, object]:
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": tool.description,
            "parameters": dict(tool.parameters_json_schema),
        },
    }


def _parse_tool_call(raw_call: object, idx: int) -> LlmProposedToolCall:
    if not isinstance(raw_call, dict):
        raise LlmMalformedResponseError("Model response tool_calls entry must be a JSON object.")
    typed = cast(dict[str, object], raw_call)
    call_id = str(typed.get("id") or f"call_{idx + 1}")
    fn = typed.get("function")
    if not isinstance(fn, dict):
        raise LlmMalformedResponseError("Model response tool_call missing 'function' object.")
    fn_map = cast(dict[str, object], fn)
    raw_name = fn_map.get("name")
    if not isinstance(raw_name, str) or not raw_name.strip():
        raise LlmMalformedResponseError("Model response tool_call missing function name.")
    tool_name = raw_name.strip()
    raw_args = fn_map.get("arguments")

    if isinstance(raw_args, dict):
        return LlmProposedToolCall(
            call_id=call_id,
            tool_name=tool_name,
            arguments=cast(Mapping[str, object], raw_args),
            raw_arguments=json.dumps(raw_args, ensure_ascii=False, separators=(",", ":")),
        )
    if raw_args is None or raw_args == "":
        return LlmProposedToolCall(
            call_id=call_id,
            tool_name=tool_name,
            arguments={},
            raw_arguments="{}",
        )
    if not isinstance(raw_args, str):
        return LlmProposedToolCall(
            call_id=call_id,
            tool_name=tool_name,
            arguments={},
            raw_arguments=str(raw_args),
            parse_error=f"Tool '{tool_name}' arguments must be a JSON object or JSON string.",
        )

    try:
        decoded: object = json.loads(raw_args)
    except json.JSONDecodeError as exc:
        return LlmProposedToolCall(
            call_id=call_id,
            tool_name=tool_name,
            arguments={},
            raw_arguments=raw_args,
            parse_error=f"Malformed JSON arguments for tool '{tool_name}': {exc.msg}",
        )

    if not isinstance(decoded, dict):
        return LlmProposedToolCall(
            call_id=call_id,
            tool_name=tool_name,
            arguments={},
            raw_arguments=raw_args,
            parse_error=f"Tool '{tool_name}' arguments JSON must decode to an object.",
        )
    return LlmProposedToolCall(
        call_id=call_id,
        tool_name=tool_name,
        arguments=cast(Mapping[str, object], decoded),
        raw_arguments=raw_args,
    )


class LlamaCppHttpClient(LlmClient):
    """Async HTTPX client for local `llama-server` `/v1/chat/completions` endpoint."""

    def __init__(
        self,
        config: LlamaCppClientConfig | None = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._config = config or LlamaCppClientConfig()
        self._base_url = self._config.validated_base_url()
        self._transport = transport

    @property
    def provider_name(self) -> str:
        """Identifier of this local runtime adapter."""
        return "llama_cpp_http"

    @property
    def capabilities(self) -> LlmProviderCapabilities:
        """Explicit capability metadata for the loopback llama.cpp adapter."""
        return LlmProviderCapabilities(
            provider_kind="local_llama_cpp",
            supports_tool_calling=True,
            supports_structured_outputs=False,
            max_context_tokens=self._config.max_context_tokens,
            is_remote=False,
        )

    async def chat_completion(
        self,
        *,
        messages: Sequence[AiChatMessage],
        tools: Sequence[AiToolDefinition],
        max_tokens: int,
        temperature: float = 0.0,
        timeout_seconds: float = 30.0,
    ) -> LlmCompletionResponse:
        """Send one chat completion request to loopback `llama-server` and parse tool calls."""
        effective_timeout = max(0.1, min(timeout_seconds, self._config.timeout_seconds))
        body: dict[str, Any] = {
            "messages": [_serialize_message(m) for m in messages],
            "temperature": temperature,
            "max_tokens": max_tokens,
            "seed": self._config.seed,
            "stream": False,
        }
        if self._config.model_id:
            body["model"] = self._config.model_id
        if tools:
            body["tools"] = [_serialize_tool(t) for t in tools]
            body["tool_choice"] = "auto"

        endpoint = f"{self._base_url}/v1/chat/completions"
        try:
            async with httpx.AsyncClient(
                timeout=effective_timeout,
                verify=self._config.verify_ssl,
                transport=self._transport,
            ) as client:
                response = await client.post(endpoint, json=body)
        except asyncio.CancelledError:
            raise
        except httpx.TimeoutException as exc:
            raise LlmTimeoutError(
                f"Local llama.cpp server at {self._base_url} timed out "
                f"after {effective_timeout:.1f}s."
            ) from exc
        except httpx.HTTPError as exc:
            raise LlmUnavailableError(
                f"Local llama.cpp server at {self._base_url} is unreachable ({type(exc).__name__})."
            ) from exc

        if response.status_code >= 500 or response.status_code == 404:
            raise LlmUnavailableError(
                f"Local llama.cpp server returned HTTP {response.status_code}."
            )
        if response.status_code >= 400:
            raise LlmMalformedResponseError(
                f"Local llama.cpp server rejected request with HTTP {response.status_code}."
            )

        try:
            payload: object = response.json()
        except ValueError as exc:
            raise LlmMalformedResponseError(
                "Local llama.cpp server returned invalid JSON response body."
            ) from exc

        if not isinstance(payload, dict):
            raise LlmMalformedResponseError("Local llama.cpp response body must be a JSON object.")
        payload_map = cast(dict[str, object], payload)
        choices = payload_map.get("choices")
        if not isinstance(choices, list) or not choices:
            raise LlmMalformedResponseError("Local llama.cpp response missing non-empty 'choices'.")
        choices_list = cast(list[object], choices)
        first_choice = choices_list[0]
        if not isinstance(first_choice, dict):
            raise LlmMalformedResponseError("Local llama.cpp choice entry must be a JSON object.")
        choice_map = cast(dict[str, object], first_choice)
        message_raw = choice_map.get("message")
        if not isinstance(message_raw, dict):
            raise LlmMalformedResponseError("Local llama.cpp choice missing 'message' object.")
        message_map = cast(dict[str, object], message_raw)

        raw_content = message_map.get("content")
        content: str | None
        if raw_content is None:
            content = None
        elif isinstance(raw_content, str):
            content = raw_content
        else:
            raise LlmMalformedResponseError("Model message 'content' must be a string or null.")

        raw_tool_calls = message_map.get("tool_calls")
        parsed_calls: list[LlmProposedToolCall] = []
        if raw_tool_calls is not None:
            if not isinstance(raw_tool_calls, list):
                raise LlmMalformedResponseError("Model message 'tool_calls' must be an array.")
            for idx, item in enumerate(cast(list[object], raw_tool_calls)):
                parsed_calls.append(_parse_tool_call(item, idx))

        usage_raw = payload_map.get("usage")
        prompt_tokens: int | None = None
        completion_tokens: int | None = None
        if isinstance(usage_raw, dict):
            usage_map = cast(dict[str, object], usage_raw)
            pt = usage_map.get("prompt_tokens")
            ct = usage_map.get("completion_tokens")
            if isinstance(pt, int) and not isinstance(pt, bool) and pt >= 0:
                prompt_tokens = pt
            if isinstance(ct, int) and not isinstance(ct, bool) and ct >= 0:
                completion_tokens = ct

        model_val = payload_map.get("model")
        return LlmCompletionResponse(
            content=content,
            tool_calls=tuple(parsed_calls),
            finish_reason=str(choice_map.get("finish_reason") or "stop"),
            model_id=model_val if isinstance(model_val, str) else self._config.model_id,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
        )
