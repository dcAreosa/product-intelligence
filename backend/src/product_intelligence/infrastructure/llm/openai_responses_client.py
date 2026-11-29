"""Minimal HTTPS adapter for OpenAI's Responses API (`POST /v1/responses`)."""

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
    AiChatMessage,
    AiToolDefinition,
    LlmClient,
    LlmCompletionResponse,
    LlmMalformedResponseError,
    LlmProposedToolCall,
    LlmProviderCapabilities,
    LlmRateLimitError,
    LlmTimeoutError,
    LlmUnavailableError,
)

_RETRYABLE_STATUS_CODES: frozenset[int] = frozenset({429, 500, 502, 503, 504})
_DEFAULT_REMOTE_BASE_URL: str = "https://api.openai.com/v1"


def validate_remote_openai_base_url(base_url: str) -> str:
    """Validate that remote OpenAI inference strictly uses HTTPS without embedded credentials."""
    cleaned = base_url.strip().rstrip("/")
    parsed = urlparse(cleaned)
    host = (parsed.hostname or "").strip().lower()
    if (
        parsed.scheme != "https"
        or not host
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError(
            "Remote OpenAI base_url must be a clean https:// URL without embedded credentials; "
            f"got {base_url!r}."
        )
    return cleaned


@dataclass(frozen=True, slots=True)
class OpenAiResponsesClientConfig:
    """Server-side configuration for OpenAI Responses API adapter."""

    api_key: str
    model_id: str
    base_url: str = _DEFAULT_REMOTE_BASE_URL
    max_context_tokens: int = 128_000
    supports_tool_calling: bool = True
    supports_structured_outputs: bool = True
    timeout_seconds: float = DEFAULT_ANALYST_TIMEOUT_SECONDS
    max_retries: int = 2
    store_responses: bool = False
    verify_ssl: bool = True
    include_temperature: bool | None = None

    def __post_init__(self) -> None:
        if not self.api_key or not self.api_key.strip():
            raise ValueError("Remote OpenAI api_key must not be blank.")
        if not self.model_id or not self.model_id.strip():
            raise ValueError("Remote OpenAI model_id must not be blank.")
        if self.max_context_tokens < 1024:
            raise ValueError("Remote OpenAI max_context_tokens must be >= 1024.")
        if self.max_retries < 0 or self.max_retries > 5:
            raise ValueError("Remote OpenAI max_retries must be between 0 and 5.")

    def __repr__(self) -> str:
        return (
            "OpenAiResponsesClientConfig("
            f"model_id={self.model_id!r}, "
            f"base_url={self.base_url!r}, "
            f"max_context_tokens={self.max_context_tokens}, "
            f"store_responses={self.store_responses}, "
            "api_key='***REDACTED***')"
        )

    def validated_base_url(self) -> str:
        """Validate and return normalized HTTPS endpoint base URL."""
        return validate_remote_openai_base_url(self.base_url)


def _should_send_temperature(config: OpenAiResponsesClientConfig) -> bool:
    if config.include_temperature is not None:
        return config.include_temperature
    lowered = config.model_id.strip().lower()
    return not lowered.startswith(("o1", "o3", "o4", "gpt-5"))


def _serialize_responses_tool(tool: AiToolDefinition) -> dict[str, object]:
    # Responses API expects flat `name`/`description`/`parameters` under `type="function"`.
    return {
        "type": "function",
        "name": tool.name,
        "description": tool.description,
        "parameters": dict(tool.parameters_json_schema),
        "strict": False,
    }


def _serialize_responses_payload_parts(
    messages: Sequence[AiChatMessage],
) -> tuple[str | None, list[dict[str, object]]]:
    instructions_parts: list[str] = []
    input_items: list[dict[str, object]] = []

    for msg in messages:
        if msg.role == "system":
            if msg.content.strip():
                instructions_parts.append(msg.content.strip())
            continue
        if msg.role == "user":
            input_items.append(
                {
                    "role": "user",
                    "content": [{"type": "input_text", "text": msg.content}],
                }
            )
            continue
        if msg.role == "assistant":
            raw_reasoning = msg.metadata.get("provider_reasoning_items")
            if isinstance(raw_reasoning, (list, tuple)):
                for item in cast(Sequence[object], raw_reasoning):
                    if isinstance(item, dict):
                        input_items.append(dict(cast(dict[str, object], item)))
            if msg.content:
                input_items.append({"role": "assistant", "content": msg.content})
            for tc in msg.tool_calls:
                args_str = (
                    tc.raw_arguments
                    if tc.raw_arguments is not None
                    else json.dumps(dict(tc.arguments), ensure_ascii=False, separators=(",", ":"))
                )
                input_items.append(
                    {
                        "type": "function_call",
                        "call_id": tc.call_id,
                        "name": tc.tool_name,
                        "arguments": args_str,
                    }
                )
            continue
        if msg.role == "tool":
            input_items.append(
                {
                    "type": "function_call_output",
                    "call_id": msg.tool_call_id or "",
                    "output": msg.content,
                }
            )

    instructions = "\n\n".join(instructions_parts) if instructions_parts else None
    return instructions, input_items


def _parse_responses_function_call(item_map: Mapping[str, object], idx: int) -> LlmProposedToolCall:
    call_id_raw = item_map.get("call_id") or item_map.get("id")
    call_id = str(call_id_raw).strip() if call_id_raw else f"call_{idx + 1}"
    name_raw = item_map.get("name")
    if not isinstance(name_raw, str) or not name_raw.strip():
        raise LlmMalformedResponseError("OpenAI function_call item missing 'name'.")
    tool_name = name_raw.strip()
    raw_args = item_map.get("arguments")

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
            parse_error=f"Tool '{tool_name}' arguments must be a JSON object string.",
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


def _extract_nonneg_int(mapping: Mapping[str, object], key: str) -> int | None:
    raw = mapping.get(key)
    if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 0:
        return raw
    return None


def _parse_retry_after_seconds(headers: httpx.Headers) -> float | None:
    raw = headers.get("Retry-After")
    if raw is None:
        return None
    try:
        val = float(raw.strip())
    except ValueError:
        return None
    if val < 0:
        return None
    return min(val, 5.0)


class OpenAiResponsesHttpClient(LlmClient):
    """Async HTTPX adapter for OpenAI's `/v1/responses` endpoint."""

    def __init__(
        self,
        config: OpenAiResponsesClientConfig,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._config = config
        self._base_url = self._config.validated_base_url()
        self._transport = transport

    @property
    def provider_name(self) -> str:
        """Identifier of this remote OpenAI Responses adapter."""
        return "openai_responses_http"

    @property
    def capabilities(self) -> LlmProviderCapabilities:
        """Explicit capability metadata declared for the configured remote model."""
        return LlmProviderCapabilities(
            provider_kind="remote_api",
            supports_tool_calling=self._config.supports_tool_calling,
            supports_structured_outputs=self._config.supports_structured_outputs,
            max_context_tokens=self._config.max_context_tokens,
            is_remote=True,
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
        """Execute one bounded turn against OpenAI `/v1/responses` and normalize outputs."""
        effective_timeout = max(0.1, min(timeout_seconds, self._config.timeout_seconds))
        instructions, input_items = _serialize_responses_payload_parts(messages)
        body: dict[str, Any] = {
            "model": self._config.model_id,
            "input": input_items,
            "max_output_tokens": max_tokens,
            "store": self._config.store_responses,
            "stream": False,
        }
        if instructions is not None:
            body["instructions"] = instructions
        if _should_send_temperature(self._config):
            body["temperature"] = temperature
        if tools:
            body["tools"] = [_serialize_responses_tool(t) for t in tools]
            body["tool_choice"] = "auto"

        endpoint = f"{self._base_url}/responses"
        headers = {
            "Authorization": f"Bearer {self._config.api_key}",
            "Content-Type": "application/json",
        }

        response: httpx.Response | None = None
        last_exc: Exception | None = None
        max_attempts = 1 + self._config.max_retries
        for attempt in range(max_attempts):
            try:
                async with httpx.AsyncClient(
                    timeout=effective_timeout,
                    verify=self._config.verify_ssl,
                    transport=self._transport,
                ) as client:
                    response = await client.post(endpoint, headers=headers, json=body)
            except asyncio.CancelledError:
                raise
            except httpx.TimeoutException as exc:
                last_exc = exc
                if attempt + 1 < max_attempts:
                    await asyncio.sleep(0.05 * (2**attempt))
                    continue
                raise LlmTimeoutError(
                    f"Remote OpenAI Responses request timed out after {effective_timeout:.1f}s."
                ) from exc
            except httpx.HTTPError as exc:
                last_exc = exc
                if attempt + 1 < max_attempts:
                    await asyncio.sleep(0.05 * (2**attempt))
                    continue
                raise LlmUnavailableError(
                    f"Remote OpenAI Responses API is unreachable ({type(exc).__name__})."
                ) from exc

            if response.status_code in _RETRYABLE_STATUS_CODES and attempt + 1 < max_attempts:
                delay = _parse_retry_after_seconds(response.headers)
                await asyncio.sleep(delay if delay is not None else 0.05 * (2**attempt))
                continue
            break

        if response is None:  # pragma: no cover - defensive loop guard
            raise LlmUnavailableError("Remote OpenAI Responses request failed.") from last_exc

        if response.status_code == 429:
            raise LlmRateLimitError("Remote OpenAI Responses API rate limit exceeded (HTTP 429).")
        if response.status_code in {401, 403}:
            raise LlmUnavailableError(
                f"Remote OpenAI Responses API authentication failed (HTTP {response.status_code})."
            )
        if response.status_code >= 500 or response.status_code == 404:
            raise LlmUnavailableError(
                f"Remote OpenAI Responses API returned HTTP {response.status_code}."
            )
        if response.status_code >= 400:
            raise LlmMalformedResponseError(
                f"Remote OpenAI Responses API rejected request with HTTP {response.status_code}."
            )

        try:
            payload: object = response.json()
        except ValueError as exc:
            raise LlmMalformedResponseError(
                "Remote OpenAI Responses API returned invalid JSON body."
            ) from exc

        if not isinstance(payload, dict):
            raise LlmMalformedResponseError("Remote OpenAI Responses body must be a JSON object.")
        payload_map = cast(dict[str, object], payload)
        status_val = str(payload_map.get("status") or "completed")
        if status_val == "failed":
            raise LlmMalformedResponseError("Remote OpenAI Responses reported status='failed'.")

        output_raw = payload_map.get("output")
        if not isinstance(output_raw, list):
            raise LlmMalformedResponseError("Remote OpenAI Responses missing 'output' array.")

        text_parts: list[str] = []
        parsed_calls: list[LlmProposedToolCall] = []
        reasoning_items: list[dict[str, object]] = []
        for idx, raw_item in enumerate(cast(list[object], output_raw)):
            if not isinstance(raw_item, dict):
                raise LlmMalformedResponseError("OpenAI Responses output item must be a dict.")
            item_map = cast(dict[str, object], raw_item)
            item_type = item_map.get("type")
            if item_type == "function_call":
                parsed_calls.append(_parse_responses_function_call(item_map, idx))
            elif item_type == "message":
                raw_content = item_map.get("content")
                if isinstance(raw_content, list):
                    for block in cast(list[object], raw_content):
                        if not isinstance(block, dict):
                            continue
                        block_map = cast(dict[str, object], block)
                        if block_map.get("type") == "output_text" and isinstance(
                            block_map.get("text"), str
                        ):
                            text_parts.append(cast(str, block_map["text"]))
            elif item_type == "reasoning":
                reasoning_items.append(dict(item_map))

        content: str | None = "\n".join(p for p in text_parts if p) if text_parts else None
        if content is None and isinstance(payload_map.get("output_text"), str):
            content = cast(str, payload_map["output_text"])

        prompt_tokens: int | None = None
        completion_tokens: int | None = None
        cached_prompt_tokens: int | None = None
        reasoning_tokens: int | None = None
        usage_raw = payload_map.get("usage")
        if isinstance(usage_raw, dict):
            usage_map = cast(dict[str, object], usage_raw)
            prompt_tokens = _extract_nonneg_int(usage_map, "input_tokens")
            completion_tokens = _extract_nonneg_int(usage_map, "output_tokens")
            in_details = usage_map.get("input_tokens_details")
            if isinstance(in_details, dict):
                cached_prompt_tokens = _extract_nonneg_int(
                    cast(dict[str, object], in_details), "cached_tokens"
                )
            out_details = usage_map.get("output_tokens_details")
            if isinstance(out_details, dict):
                reasoning_tokens = _extract_nonneg_int(
                    cast(dict[str, object], out_details), "reasoning_tokens"
                )

        model_val = payload_map.get("model")
        resp_id = payload_map.get("id")
        metadata: dict[str, object] = {}
        if reasoning_items:
            metadata["provider_reasoning_items"] = reasoning_items

        return LlmCompletionResponse(
            content=content,
            tool_calls=tuple(parsed_calls),
            finish_reason="tool_calls" if parsed_calls else status_val,
            model_id=model_val if isinstance(model_val, str) else self._config.model_id,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cached_prompt_tokens=cached_prompt_tokens,
            reasoning_tokens=reasoning_tokens,
            provider_response_id=resp_id if isinstance(resp_id, str) else None,
            metadata=metadata,
        )
