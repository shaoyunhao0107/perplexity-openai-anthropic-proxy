import json
import os
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

load_dotenv()

try:
    import perplexity
except ImportError as e:
    raise RuntimeError(
        "perplexity package not found. Install upstream first: pip install -e ../perplexity-ai or pip install perplexity-api"
    ) from e


app = FastAPI(title="Perplexity OpenAI Proxy", version="0.1.0")


def _parse_cookies() -> Dict[str, str]:
    raw = os.getenv("PERPLEXITY_COOKIES", "").strip()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("PERPLEXITY_COOKIES must decode to a JSON object")
        return {str(k): str(v) for k, v in data.items()}
    except json.JSONDecodeError as e:
        raise RuntimeError("Invalid PERPLEXITY_COOKIES JSON") from e


def _build_client():
    return perplexity.Client(_parse_cookies())


LANGUAGE = os.getenv("PPLX_LANGUAGE", "en-US")
ENABLE_STREAM = os.getenv("PPLX_ENABLE_STREAM", "true").lower() in {"1", "true", "yes", "on"}


MODEL_MAP: Dict[str, Tuple[str, Optional[str]]] = {
    "pplx-auto": ("auto", None),
    "pplx-pro": ("pro", None),
    "pplx-reasoning": ("reasoning", None),
    "pplx-deep-research": ("deep research", None),
    "sonar": ("pro", "sonar"),
    "gpt-5.2": ("pro", "gpt-5.2"),
    "claude-4.5-sonnet": ("pro", "claude-4.5-sonnet"),
    "grok-4.1": ("pro", "grok-4.1"),
    "gpt-5.2-thinking": ("reasoning", "gpt-5.2-thinking"),
    "claude-4.5-sonnet-thinking": ("reasoning", "claude-4.5-sonnet-thinking"),
    "gemini-3.0-pro": ("reasoning", "gemini-3.0-pro"),
    "kimi-k2-thinking": ("reasoning", "kimi-k2-thinking"),
    "grok-4.1-reasoning": ("reasoning", "grok-4.1-reasoning"),
}


class ChatMessage(BaseModel):
    role: str
    content: Any


class ChatCompletionRequest(BaseModel):
    model: str = Field(default="pplx-auto")
    messages: List[ChatMessage]
    stream: bool = False
    temperature: Optional[float] = None
    top_p: Optional[float] = None
    max_tokens: Optional[int] = None
    user: Optional[str] = None


@app.get("/health")
def health():
    return {"ok": True, "service": "perplexity-openai-proxy"}


@app.get("/v1/models")
def list_models():
    models = []
    now = int(time.time())
    for name in MODEL_MAP:
        models.append(
            {
                "id": name,
                "object": "model",
                "created": now,
                "owned_by": "perplexity-proxy",
            }
        )
    return {"object": "list", "data": models}


def _message_content_to_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        out = []
        for item in content:
            if isinstance(item, dict):
                if item.get("type") == "text":
                    out.append(item.get("text", ""))
            else:
                out.append(str(item))
        return "\n".join([x for x in out if x])
    return str(content)


def _messages_to_prompt(messages: List[ChatMessage]) -> str:
    parts: List[str] = []
    for msg in messages:
        text = _message_content_to_text(msg.content).strip()
        if not text:
            continue
        role = msg.role.lower().strip()
        if role == "system":
            parts.append(f"[System]\n{text}")
        elif role == "user":
            parts.append(f"[User]\n{text}")
        elif role == "assistant":
            parts.append(f"[Assistant]\n{text}")
        else:
            parts.append(f"[{role}]\n{text}")
    return "\n\n".join(parts).strip()


def _resolve_model(model_name: str) -> Tuple[str, Optional[str]]:
    if model_name not in MODEL_MAP:
        supported = ", ".join(sorted(MODEL_MAP.keys()))
        raise HTTPException(status_code=400, detail=f"Unsupported model '{model_name}'. Supported: {supported}")
    return MODEL_MAP[model_name]


def _extract_answer(resp: Dict[str, Any]) -> str:
    if not isinstance(resp, dict):
        return str(resp)
    if isinstance(resp.get("answer"), str) and resp["answer"].strip():
        return resp["answer"]
    if isinstance(resp.get("text"), str) and resp["text"].strip():
        return resp["text"]
    return json.dumps(resp, ensure_ascii=False)


def _chat_completion_payload(model: str, content: str) -> Dict[str, Any]:
    now = int(time.time())
    completion_id = f"chatcmpl-{uuid.uuid4().hex}"
    prompt_tokens = 0
    completion_tokens = max(1, len(content) // 4) if content else 0
    total_tokens = prompt_tokens + completion_tokens
    return {
        "id": completion_id,
        "object": "chat.completion",
        "created": now,
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": total_tokens,
        },
    }


def _sse_chunk(data: Dict[str, Any]) -> bytes:
    return f"data: {json.dumps(data, ensure_ascii=False)}\n\n".encode("utf-8")


@app.post("/v1/chat/completions")
def chat_completions(req: ChatCompletionRequest):
    mode, upstream_model = _resolve_model(req.model)
    prompt = _messages_to_prompt(req.messages)
    if not prompt:
        raise HTTPException(status_code=400, detail="messages must contain usable text content")

    try:
        client = _build_client()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    if req.stream:
        if not ENABLE_STREAM:
            raise HTTPException(status_code=400, detail="streaming disabled by server config")

        def event_stream():
            stream_id = f"chatcmpl-{uuid.uuid4().hex}"
            created = int(time.time())

            yield _sse_chunk(
                {
                    "id": stream_id,
                    "object": "chat.completion.chunk",
                    "created": created,
                    "model": req.model,
                    "choices": [{"index": 0, "delta": {"role": "assistant"}, "finish_reason": None}],
                }
            )

            sent = ""
            try:
                for chunk in client.search(
                    prompt,
                    mode=mode,
                    model=upstream_model,
                    stream=True,
                    language=LANGUAGE,
                ):
                    full = _extract_answer(chunk)
                    if not full.startswith(sent):
                        delta = full
                    else:
                        delta = full[len(sent):]
                    if delta:
                        sent = full
                        yield _sse_chunk(
                            {
                                "id": stream_id,
                                "object": "chat.completion.chunk",
                                "created": created,
                                "model": req.model,
                                "choices": [{"index": 0, "delta": {"content": delta}, "finish_reason": None}],
                            }
                        )
            except Exception as e:
                err = {
                    "error": {
                        "message": str(e),
                        "type": "proxy_error",
                    }
                }
                yield _sse_chunk(err)
                yield b"data: [DONE]\n\n"
                return

            yield _sse_chunk(
                {
                    "id": stream_id,
                    "object": "chat.completion.chunk",
                    "created": created,
                    "model": req.model,
                    "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                }
            )
            yield b"data: [DONE]\n\n"

        return StreamingResponse(event_stream(), media_type="text/event-stream")

    try:
        resp = client.search(
            prompt,
            mode=mode,
            model=upstream_model,
            stream=False,
            language=LANGUAGE,
        )
    except AssertionError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    content = _extract_answer(resp)
    return JSONResponse(_chat_completion_payload(req.model, content))
