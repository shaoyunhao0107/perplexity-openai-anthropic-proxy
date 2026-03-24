from __future__ import annotations

import json
import time
import uuid
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse

from app.backend import DISPLAY_MODELS, PerplexityBackend, flatten_content
from app.models import (
    AnthropicMessagesRequest,
    ChatCompletionRequest,
    ChatMessage,
    ModelCard,
    ModelList,
)
from app.settings import settings

app = FastAPI(title=settings.app_name)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["*"],
)


MODELS = [ModelCard(id=model_id, created=int(time.time())) for model_id in DISPLAY_MODELS]


def parse_api_keys() -> set[str]:
    if isinstance(settings.api_keys, str):
        return {k.strip() for k in settings.api_keys.split(",") if k.strip()}
    return {str(k).strip() for k in settings.api_keys if str(k).strip()}


def _validate_api_key(token: str | None, missing_detail: str = "Missing API key") -> str:
    valid_keys = parse_api_keys()
    if not valid_keys:
        return ""
    # Local desktop clients are inconsistent about whether they send API keys
    # for custom/self-hosted providers. Since this proxy binds to 127.0.0.1 by
    # default, allow missing keys for local use instead of hard-failing.
    if not token:
        return ""
    if token not in valid_keys:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid API key",
        )
    return token


def require_bearer(authorization: str | None = Header(default=None)) -> str:
    token: str | None = None
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    return _validate_api_key(token, missing_detail="Missing bearer token")


def require_anthropic_auth(
    x_api_key: str | None = Header(default=None, alias="x-api-key"),
    api_key: str | None = Header(default=None, alias="api-key"),
    authorization: str | None = Header(default=None),
) -> str:
    token = x_api_key or api_key
    if not token and authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    return _validate_api_key(token)


def require_any_api_key(
    x_api_key: str | None = Header(default=None, alias="x-api-key"),
    api_key: str | None = Header(default=None, alias="api-key"),
    authorization: str | None = Header(default=None),
) -> str:
    token = x_api_key or api_key
    if not token and authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    return _validate_api_key(token)


@app.get("/health")
def healthcheck() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/v1/models")
def list_models(
    request: Request,
    _: str = Depends(require_any_api_key),
):
    anthropic_style = bool(
        request.headers.get("anthropic-version")
        or request.headers.get("x-api-key")
        or request.headers.get("api-key")
    )
    if anthropic_style:
        return JSONResponse(
            {
                "data": [
                    {
                        "type": "model",
                        "id": model_id,
                        "display_name": model_id,
                        "created_at": "2026-03-24T00:00:00Z",
                    }
                    for model_id in DISPLAY_MODELS
                ],
                "first_id": DISPLAY_MODELS[0] if DISPLAY_MODELS else None,
                "has_more": False,
                "last_id": DISPLAY_MODELS[-1] if DISPLAY_MODELS else None,
            }
        )
    return ModelList(data=MODELS)


@app.post("/v1/messages")
async def anthropic_messages(
    payload: AnthropicMessagesRequest,
    _: str = Depends(require_anthropic_auth),
):
    model_name = payload.model or settings.default_model
    message_id = f"msg_{uuid.uuid4().hex}"
    created = int(time.time())

    try:
        backend = PerplexityBackend()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    messages = _anthropic_to_chat_messages(payload)
    if not messages:
        raise HTTPException(status_code=400, detail="messages must contain usable text content")

    if payload.stream:
        if not settings.enable_stream:
            raise HTTPException(status_code=400, detail="streaming disabled by server config")

        def event_generator():
            previous_answer = ""
            input_tokens = 0
            yield _anthropic_sse(
                "message_start",
                {
                    "type": "message_start",
                    "message": _build_anthropic_message_payload(
                        message_id,
                        model_name,
                        created,
                        "",
                        input_tokens,
                        0,
                        stop_reason=None,
                    ),
                },
            )
            yield _anthropic_sse(
                "content_block_start",
                {
                    "type": "content_block_start",
                    "index": 0,
                    "content_block": {"type": "text", "text": ""},
                },
            )
            try:
                for raw_chunk in backend.stream(messages, requested_model=model_name):
                    answer = str(raw_chunk.get("answer", ""))
                    delta = answer[len(previous_answer):] if answer.startswith(previous_answer) else answer
                    previous_answer = answer
                    if delta:
                        yield _anthropic_sse(
                            "content_block_delta",
                            {
                                "type": "content_block_delta",
                                "index": 0,
                                "delta": {"type": "text_delta", "text": delta},
                            },
                        )
            except (ValueError, AssertionError) as e:
                yield _anthropic_sse("error", {"type": "error", "error": {"type": "invalid_request_error", "message": str(e)}})
                return
            except Exception as e:
                yield _anthropic_sse("error", {"type": "error", "error": {"type": "api_error", "message": str(e)}})
                return

            final_answer = previous_answer
            output_tokens = max(1, len(final_answer) // 4) if final_answer else 0
            yield _anthropic_sse(
                "content_block_stop",
                {"type": "content_block_stop", "index": 0},
            )
            yield _anthropic_sse(
                "message_delta",
                {
                    "type": "message_delta",
                    "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                    "usage": {"output_tokens": output_tokens},
                },
            )
            yield _anthropic_sse(
                "message_stop",
                {"type": "message_stop"},
            )

        return StreamingResponse(event_generator(), media_type="text/event-stream")

    try:
        response = backend.complete(messages, requested_model=model_name)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except AssertionError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    answer = str(response.get("answer", ""))
    output_tokens = max(1, len(answer) // 4) if answer else 0
    return JSONResponse(
        _build_anthropic_message_payload(
            message_id,
            model_name,
            created,
            answer,
            0,
            output_tokens,
            stop_reason="end_turn",
        )
    )


@app.post("/v1/chat/completions")
def chat_completions(
    payload: ChatCompletionRequest,
    _: str = Depends(require_bearer),
):
    model_name = payload.model or settings.default_model
    completion_id = f"chatcmpl-{uuid.uuid4().hex}"
    created = int(time.time())

    try:
        backend = PerplexityBackend()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    if payload.stream:
        if not settings.enable_stream:
            raise HTTPException(status_code=400, detail="streaming disabled by server config")

        def event_generator():
            previous_answer = ""
            yield _sse_bytes(
                {
                    "id": completion_id,
                    "object": "chat.completion.chunk",
                    "created": created,
                    "model": model_name,
                    "choices": [
                        {
                            "index": 0,
                            "delta": {"role": "assistant"},
                            "finish_reason": None,
                        }
                    ],
                }
            )
            try:
                for raw_chunk in backend.stream(payload.messages, requested_model=model_name):
                    answer = str(raw_chunk.get("answer", ""))
                    delta = answer[len(previous_answer):] if answer.startswith(previous_answer) else answer
                    previous_answer = answer
                    if delta:
                        yield _sse_bytes(
                            {
                                "id": completion_id,
                                "object": "chat.completion.chunk",
                                "created": created,
                                "model": model_name,
                                "choices": [
                                    {
                                        "index": 0,
                                        "delta": {"content": delta},
                                        "finish_reason": None,
                                    }
                                ],
                            }
                        )
            except ValueError as e:
                yield _sse_bytes({"error": {"message": str(e), "type": "invalid_request_error"}})
                yield b"data: [DONE]\n\n"
                return
            except AssertionError as e:
                yield _sse_bytes({"error": {"message": str(e), "type": "upstream_assertion_error"}})
                yield b"data: [DONE]\n\n"
                return
            except Exception as e:
                yield _sse_bytes({"error": {"message": str(e), "type": "proxy_error"}})
                yield b"data: [DONE]\n\n"
                return

            yield _sse_bytes(
                {
                    "id": completion_id,
                    "object": "chat.completion.chunk",
                    "created": created,
                    "model": model_name,
                    "choices": [
                        {
                            "index": 0,
                            "delta": {},
                            "finish_reason": "stop",
                        }
                    ],
                }
            )
            yield b"data: [DONE]\n\n"

        return StreamingResponse(event_generator(), media_type="text/event-stream")

    try:
        response = backend.complete(payload.messages, requested_model=model_name)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except AssertionError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    answer = str(response.get("answer", ""))
    usage = {
        "prompt_tokens": 0,
        "completion_tokens": max(1, len(answer) // 4) if answer else 0,
        "total_tokens": max(1, len(answer) // 4) if answer else 0,
    }
    return JSONResponse(
        {
            "id": completion_id,
            "object": "chat.completion",
            "created": created,
            "model": model_name,
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": answer},
                    "finish_reason": "stop",
                }
            ],
            "usage": usage,
        }
    )


@app.post("/v1/responses")
def responses_api(
    payload: dict[str, Any],
    _: str = Depends(require_bearer),
):
    model_name = str(payload.get("model") or settings.default_model)
    created = int(time.time())
    response_id = f"resp_{uuid.uuid4().hex}"

    input_value = payload.get("input", "")
    messages = _responses_input_to_messages(input_value)
    if not messages:
        raise HTTPException(status_code=400, detail="input must contain usable text content")

    try:
        backend = PerplexityBackend()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    if bool(payload.get("stream")):
        if not settings.enable_stream:
            raise HTTPException(status_code=400, detail="streaming disabled by server config")

        def event_generator():
            previous_answer = ""
            output_message_id = f"msg_{uuid.uuid4().hex}"
            part = {"type": "output_text", "text": "", "annotations": []}
            item = {
                "id": output_message_id,
                "object": "message",
                "type": "message",
                "status": "in_progress",
                "role": "assistant",
                "content": [part],
            }
            yield _responses_sse(
                "response.created",
                {
                    "type": "response.created",
                    "response": _build_responses_payload(
                        response_id,
                        model_name,
                        created,
                        "",
                        0,
                        output_message_id,
                        status="in_progress",
                    ),
                },
            )
            yield _responses_sse(
                "response.output_item.added",
                {
                    "type": "response.output_item.added",
                    "response_id": response_id,
                    "output_index": 0,
                    "item": item,
                },
            )
            yield _responses_sse(
                "response.content_part.added",
                {
                    "type": "response.content_part.added",
                    "response_id": response_id,
                    "item_id": output_message_id,
                    "output_index": 0,
                    "content_index": 0,
                    "part": part,
                },
            )
            try:
                for raw_chunk in backend.stream(messages, requested_model=model_name):
                    answer = str(raw_chunk.get("answer", ""))
                    delta = answer[len(previous_answer):] if answer.startswith(previous_answer) else answer
                    previous_answer = answer
                    if delta:
                        yield _responses_sse(
                            "response.output_text.delta",
                            {
                                "type": "response.output_text.delta",
                                "response_id": response_id,
                                "item_id": output_message_id,
                                "output_index": 0,
                                "content_index": 0,
                                "delta": delta,
                            },
                        )
            except (ValueError, AssertionError, Exception) as e:
                yield _responses_sse("error", {"type": "error", "message": str(e)})
                return

            final_answer = previous_answer
            output_tokens = max(1, len(final_answer) // 4) if final_answer else 0
            final_part = {"type": "output_text", "text": final_answer, "annotations": []}
            final_item = {
                "id": output_message_id,
                "object": "message",
                "type": "message",
                "status": "completed",
                "role": "assistant",
                "content": [final_part],
            }
            yield _responses_sse(
                "response.output_text.done",
                {
                    "type": "response.output_text.done",
                    "response_id": response_id,
                    "item_id": output_message_id,
                    "output_index": 0,
                    "content_index": 0,
                    "text": final_answer,
                },
            )
            yield _responses_sse(
                "response.content_part.done",
                {
                    "type": "response.content_part.done",
                    "response_id": response_id,
                    "item_id": output_message_id,
                    "output_index": 0,
                    "content_index": 0,
                    "part": final_part,
                },
            )
            yield _responses_sse(
                "response.output_item.done",
                {
                    "type": "response.output_item.done",
                    "response_id": response_id,
                    "output_index": 0,
                    "item": final_item,
                },
            )
            yield _responses_sse(
                "response.completed",
                {
                    "type": "response.completed",
                    "response": _build_responses_payload(
                        response_id,
                        model_name,
                        created,
                        final_answer,
                        output_tokens,
                        output_message_id,
                        status="completed",
                    ),
                },
            )
            yield b"data: [DONE]\n\n"

        return StreamingResponse(event_generator(), media_type="text/event-stream")

    try:
        response = backend.complete(messages, requested_model=model_name)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except AssertionError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    answer = str(response.get("answer", ""))
    output_tokens = max(1, len(answer) // 4) if answer else 0
    return JSONResponse(_build_responses_payload(response_id, model_name, created, answer, output_tokens))


def _build_anthropic_message_payload(
    message_id: str,
    model_name: str,
    created: int,
    answer: str,
    input_tokens: int,
    output_tokens: int,
    stop_reason: str | None,
) -> dict[str, Any]:
    return {
        "id": message_id,
        "type": "message",
        "role": "assistant",
        "model": model_name,
        "content": [{"type": "text", "text": answer}],
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": {
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
        },
    }


def _anthropic_system_to_messages(system_value: Any) -> list[ChatMessage]:
    if system_value is None:
        return []
    if isinstance(system_value, str):
        text = system_value.strip()
        return [ChatMessage(role="system", content=text)] if text else []
    if isinstance(system_value, list):
        texts: list[str] = []
        for item in system_value:
            if isinstance(item, dict):
                if item.get("type") == "text":
                    text = str(item.get("text", "")).strip()
                    if text:
                        texts.append(text)
                else:
                    text = flatten_content(item).strip()
                    if text:
                        texts.append(text)
            else:
                text = str(item).strip()
                if text:
                    texts.append(text)
        if texts:
            return [ChatMessage(role="system", content="\n\n".join(texts))]
    return []


def _anthropic_content_to_chat_content(content: Any) -> str | list[dict[str, Any]] | None:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        blocks: list[dict[str, Any]] = []
        texts: list[str] = []
        for item in content:
            if not isinstance(item, dict):
                text = str(item).strip()
                if text:
                    texts.append(text)
                continue
            item_type = item.get("type")
            if item_type == "text":
                text = str(item.get("text", "")).strip()
                if text:
                    blocks.append({"type": "text", "text": text})
            elif item_type == "tool_result":
                tool_use_id = item.get("tool_use_id")
                body = item.get("content")
                blocks.append(
                    {
                        "type": "text",
                        "text": f"[tool_result {tool_use_id}]\n{flatten_content(body)}",
                    }
                )
            elif item_type == "tool_use":
                name = item.get("name") or "tool"
                blocks.append(
                    {
                        "type": "text",
                        "text": f"[assistant_tool_use {name}]\n{json.dumps(item.get('input') or {}, ensure_ascii=False)}",
                    }
                )
        if blocks:
            return blocks
        if texts:
            return "\n".join(texts)
        return None
    return str(content)


def _anthropic_to_chat_messages(payload: AnthropicMessagesRequest) -> list[ChatMessage]:
    messages: list[ChatMessage] = []
    messages.extend(_anthropic_system_to_messages(payload.system))
    for item in payload.messages:
        content = _anthropic_content_to_chat_content(item.content)
        if content is None:
            continue
        text = flatten_content(content).strip()
        if not text:
            continue
        messages.append(ChatMessage(role=item.role, content=content))
    return messages


def _anthropic_sse(event_name: str, payload: dict[str, Any]) -> bytes:
    return f"event: {event_name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")


def _build_responses_payload(
    response_id: str,
    model_name: str,
    created: int,
    answer: str,
    output_tokens: int,
    output_message_id: str | None = None,
    status: str = "completed",
) -> dict[str, Any]:
    output_message_id = output_message_id or f"msg_{uuid.uuid4().hex}"
    return {
        "id": response_id,
        "object": "response",
        "created_at": created,
        "status": status,
        "model": model_name,
        "output": [
            {
                "id": output_message_id,
                "object": "message",
                "type": "message",
                "status": status,
                "role": "assistant",
                "content": [
                    {
                        "type": "output_text",
                        "text": answer,
                        "annotations": [],
                    }
                ],
            }
        ],
        "output_text": answer,
        "text": answer,
        "usage": {
            "input_tokens": 0,
            "output_tokens": output_tokens,
            "total_tokens": output_tokens,
        },
    }


def _responses_input_to_messages(input_value: Any) -> list[ChatMessage]:
    if isinstance(input_value, str):
        return [ChatMessage(role="user", content=input_value)] if input_value.strip() else []

    if isinstance(input_value, list):
        messages: list[ChatMessage] = []
        for item in input_value:
            if isinstance(item, dict):
                role = str(item.get("role") or "user")
                normalized_role = role if role in {"system", "user", "assistant", "tool"} else "user"
                if "content" in item:
                    messages.append(ChatMessage(role=normalized_role, content=item.get("content")))
                    continue
                if item.get("type") == "message":
                    content = item.get("content")
                    if isinstance(content, list):
                        flattened: list[dict[str, Any]] = []
                        for block in content:
                            if isinstance(block, dict) and block.get("type") in {"input_text", "output_text", "text"}:
                                flattened.append({"type": "text", "text": block.get("text", "")})
                        messages.append(ChatMessage(role=normalized_role, content=flattened))
                    else:
                        messages.append(ChatMessage(role=normalized_role, content=content))
        return [m for m in messages if str(m.content or "").strip()]

    if isinstance(input_value, dict):
        role = str(input_value.get("role") or "user")
        normalized_role = role if role in {"system", "user", "assistant", "tool"} else "user"
        content = input_value.get("content") or input_value.get("text") or ""
        return [ChatMessage(role=normalized_role, content=content)] if str(content).strip() else []

    return []


def _sse_bytes(payload: dict[str, Any]) -> bytes:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")


def _responses_sse(event_name: str, payload: dict[str, Any]) -> bytes:
    return f"event: {event_name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")
