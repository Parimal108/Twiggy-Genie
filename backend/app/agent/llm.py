from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from typing import Any, Protocol

from backend.app.core.config import Settings
from backend.app.core.errors import AppError

LLM_TIMEOUT_SECONDS = 45.0


@dataclass(frozen=True, slots=True)
class ToolSpec:
    name: str
    description: str
    input_schema: dict[str, Any]


@dataclass(frozen=True, slots=True)
class LLMToolCall:
    call_id: str
    name: str
    arguments: dict[str, Any]
    # Opaque Gemini 3.x reasoning state bytes; kept strictly in RAM for the current turn.
    thought_signature: bytes | None = None


@dataclass(frozen=True, slots=True)
class LLMResponse:
    text: str
    tool_calls: list[LLMToolCall] = field(default_factory=list)
    prompt_tokens: int = 0
    completion_tokens: int = 0
    model: str = ""


@dataclass(frozen=True, slots=True)
class AgentMessage:
    """Provider-agnostic conversation message for multi-step tool loops."""

    role: str  # "user" | "assistant" | "tool"
    content: str = ""
    tool_calls: list[LLMToolCall] = field(default_factory=list)
    tool_call_id: str | None = None
    tool_name: str | None = None


class LLMClient(Protocol):
    model_name: str

    async def generate(
        self,
        *,
        system_prompt: str,
        messages: list[AgentMessage],
        tools: list[ToolSpec],
    ) -> LLMResponse: ...


def _sanitize_schema_for_gemini(schema: Any) -> Any:
    """Convert JSON Schema from FastMCP into Gemini-compatible schema (drop unsupported keys)."""
    if isinstance(schema, list):
        return [_sanitize_schema_for_gemini(item) for item in schema]
    if not isinstance(schema, dict):
        return schema

    # Collapse Pydantic anyOf: [{type: X}, {type: "null"}] into single nullable type X.
    any_of = schema.get("anyOf")
    if isinstance(any_of, list):
        non_null = [
            branch
            for branch in any_of
            if isinstance(branch, dict) and branch.get("type") != "null"
        ]
        if len(non_null) == 1:
            merged = dict(non_null[0])
            if "description" in schema and "description" not in merged:
                merged["description"] = schema["description"]
            merged["nullable"] = True
            return _sanitize_schema_for_gemini(merged)

    cleaned: dict[str, Any] = {}
    skip_keys = {
        "title",
        "additionalProperties",
        "$defs",
        "$schema",
        "default",
        "exclusiveMinimum",
        "exclusiveMaximum",
    }
    for key, val in schema.items():
        if key in skip_keys:
            if (
                key == "exclusiveMinimum"
                and isinstance(val, int)
                and schema.get("type") == "integer"
                and "minimum" not in schema
            ):
                cleaned["minimum"] = val + 1
            elif (
                key == "exclusiveMaximum"
                and isinstance(val, int)
                and schema.get("type") == "integer"
                and "maximum" not in schema
            ):
                cleaned["maximum"] = val - 1
            continue
        cleaned[key] = _sanitize_schema_for_gemini(val)
    return cleaned


class GoogleGeminiClient:
    """Gemini tool-calling client using the official google-genai SDK."""

    def __init__(self, *, api_key: str, model_name: str) -> None:
        from google import genai

        self.model_name = model_name
        self._client = genai.Client(api_key=api_key)

    async def generate(
        self,
        *,
        system_prompt: str,
        messages: list[AgentMessage],
        tools: list[ToolSpec],
    ) -> LLMResponse:
        from google.genai import types

        contents: list[types.Content] = []
        idx = 0
        while idx < len(messages):
            msg = messages[idx]
            if msg.role == "user":
                contents.append(
                    types.Content(role="user", parts=[types.Part.from_text(text=msg.content)])
                )
                idx += 1
            elif msg.role == "assistant":
                parts: list[types.Part] = []
                if msg.content:
                    parts.append(types.Part.from_text(text=msg.content))
                for tc in msg.tool_calls:
                    parts.append(
                        types.Part(
                            function_call=types.FunctionCall(
                                name=tc.name, args=dict(tc.arguments)
                            ),
                            thought_signature=tc.thought_signature,
                        )
                    )
                if parts:
                    contents.append(types.Content(role="model", parts=parts))
                idx += 1
            elif msg.role == "tool":
                # Group consecutive tool responses into one user Content per google-genai docs.
                tool_parts: list[types.Part] = []
                while idx < len(messages) and messages[idx].role == "tool":
                    tmsg = messages[idx]
                    try:
                        parsed = json.loads(tmsg.content) if tmsg.content else {}
                    except json.JSONDecodeError:
                        parsed = {"result": tmsg.content}
                    resp_dict = parsed if isinstance(parsed, dict) else {"result": parsed}
                    tool_parts.append(
                        types.Part.from_function_response(
                            name=tmsg.tool_name or "tool",
                            response=resp_dict,
                        )
                    )
                    idx += 1
                contents.append(types.Content(role="user", parts=tool_parts))
            else:
                idx += 1

        declarations = [
            types.FunctionDeclaration(
                name=t.name,
                description=t.description,
                parameters=_sanitize_schema_for_gemini(t.input_schema),
            )
            for t in tools
        ]
        tool_cfg: types.ToolListUnion | None = (
            [types.Tool(function_declarations=declarations)] if declarations else None
        )
        config = types.GenerateContentConfig(
            system_instruction=system_prompt,
            temperature=0.1,
            tools=tool_cfg,
        )

        resp = await asyncio.wait_for(
            self._client.aio.models.generate_content(
                model=self.model_name,
                contents=contents,
                config=config,
            ),
            timeout=LLM_TIMEOUT_SECONDS,
        )

        text_parts: list[str] = []
        calls: list[LLMToolCall] = []
        candidates = resp.candidates or []
        if candidates and candidates[0].content and candidates[0].content.parts:
            for idx, part in enumerate(candidates[0].content.parts):
                # Never expose Gemini 2.5 internal thinking parts to end users.
                if getattr(part, "thought", False):
                    continue
                if getattr(part, "text", None):
                    text_parts.append(str(part.text))
                fn_call = getattr(part, "function_call", None)
                if fn_call is not None and getattr(fn_call, "name", None):
                    raw_args = getattr(fn_call, "args", None) or {}
                    raw_sig = getattr(part, "thought_signature", None)
                    sig_bytes = raw_sig if isinstance(raw_sig, bytes) else None
                    calls.append(
                        LLMToolCall(
                            call_id=getattr(fn_call, "id", None) or f"gem_{idx}_{fn_call.name}",
                            name=str(fn_call.name),
                            arguments=dict(raw_args),
                            thought_signature=sig_bytes,
                        )
                    )

        usage = getattr(resp, "usage_metadata", None)
        prompt_toks = int(getattr(usage, "prompt_token_count", 0) or 0)
        comp_toks = int(getattr(usage, "candidates_token_count", 0) or 0)
        return LLMResponse(
            text="".join(text_parts),
            tool_calls=calls,
            prompt_tokens=prompt_toks,
            completion_tokens=comp_toks,
            model=self.model_name,
        )


class OpenAICompatClient:
    """OpenAI-compatible tool-calling client for Groq and OpenRouter."""

    def __init__(self, *, api_key: str, base_url: str, model_name: str) -> None:
        from openai import AsyncOpenAI

        self.model_name = model_name
        self._client = AsyncOpenAI(
            api_key=api_key,
            base_url=base_url,
            timeout=LLM_TIMEOUT_SECONDS,
        )

    async def generate(
        self,
        *,
        system_prompt: str,
        messages: list[AgentMessage],
        tools: list[ToolSpec],
    ) -> LLMResponse:
        oa_messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
        for msg in messages:
            if msg.role == "user":
                oa_messages.append({"role": "user", "content": msg.content})
            elif msg.role == "assistant":
                entry: dict[str, Any] = {"role": "assistant", "content": msg.content or None}
                if msg.tool_calls:
                    entry["tool_calls"] = [
                        {
                            "id": tc.call_id,
                            "type": "function",
                            "function": {
                                "name": tc.name,
                                "arguments": json.dumps(tc.arguments),
                            },
                        }
                        for tc in msg.tool_calls
                    ]
                oa_messages.append(entry)
            elif msg.role == "tool":
                oa_messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": msg.tool_call_id or "tool_0",
                        "content": msg.content,
                    }
                )

        oa_tools: list[dict[str, Any]] = [
            {
                "type": "function",
                "function": {
                    "name": t.name,
                    "description": t.description,
                    "parameters": t.input_schema,
                },
            }
            for t in tools
        ]

        kwargs: dict[str, Any] = {
            "model": self.model_name,
            "messages": oa_messages,
            "temperature": 0.1,
        }
        if oa_tools:
            kwargs["tools"] = oa_tools

        resp = await self._client.chat.completions.create(**kwargs)
        choice = resp.choices[0].message
        calls: list[LLMToolCall] = []
        for tc in choice.tool_calls or []:
            try:
                args = json.loads(tc.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {}
            calls.append(
                LLMToolCall(
                    call_id=tc.id,
                    name=tc.function.name,
                    arguments=args if isinstance(args, dict) else {},
                )
            )

        usage = resp.usage
        return LLMResponse(
            text=choice.content or "",
            tool_calls=calls,
            prompt_tokens=int(usage.prompt_tokens) if usage else 0,
            completion_tokens=int(usage.completion_tokens) if usage else 0,
            model=self.model_name,
        )


def create_llm_client(settings: Settings) -> LLMClient:
    """Instantiate the configured LLM provider or fail safely with HTTP 503."""
    provider = settings.llm_provider
    if provider == "google":
        key = settings.google_api_key.get_secret_value() if settings.google_api_key else ""
        if not key:
            raise AppError(
                "LLM_NOT_CONFIGURED",
                "GOOGLE_API_KEY is not configured on the server.",
                http_status=503,
            )
        return GoogleGeminiClient(api_key=key, model_name=settings.llm_model)
    if provider == "groq":
        key = settings.groq_api_key.get_secret_value() if settings.groq_api_key else ""
        if not key:
            raise AppError(
                "LLM_NOT_CONFIGURED",
                "GROQ_API_KEY is not configured on the server.",
                http_status=503,
            )
        return OpenAICompatClient(
            api_key=key,
            base_url="https://api.groq.com/openai/v1",
            model_name=settings.llm_model,
        )
    key = settings.openrouter_api_key.get_secret_value() if settings.openrouter_api_key else ""
    if not key:
        raise AppError(
            "LLM_NOT_CONFIGURED",
            "OPENROUTER_API_KEY is not configured on the server.",
            http_status=503,
        )
    return OpenAICompatClient(
        api_key=key,
        base_url="https://openrouter.ai/api/v1",
        model_name=settings.llm_model,
    )
