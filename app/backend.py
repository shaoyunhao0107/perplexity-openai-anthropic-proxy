from __future__ import annotations

import json
import time
from typing import Any, Iterable

from app.models import ChatMessage
from app.settings import settings

try:
    import perplexity  # type: ignore
except Exception:  # pragma: no cover
    perplexity = None


MODEL_MAP: dict[str, tuple[str, str | None]] = {
    "pplx-auto": ("auto", None),
    "pplx-pro": ("pro", None),
    "pplx-reasoning": ("reasoning", None),
    "pplx-deep-research": ("deep research", None),
    "sonar": ("pro", "sonar"),
    # Public-facing aliases for newer Perplexity UI names.
    # They are mapped to the closest identifiers used by the current upstream package.
    "gpt-5.4": ("pro", "gpt-5.2"),
    "claude-sonnet-4.6": ("pro", "claude-4.5-sonnet"),
    "claude-4.6-sonnet": ("pro", "claude-4.5-sonnet"),
    "gemini-3.1-pro": ("reasoning", "gemini-3.0-pro"),
    "grok-4.1": ("pro", "grok-4.1"),
    # Raw upstream names kept for compatibility/debugging.
    "gpt-5.2": ("pro", "gpt-5.2"),
    "claude-4.5-sonnet": ("pro", "claude-4.5-sonnet"),
    "gpt-5.2-thinking": ("reasoning", "gpt-5.2-thinking"),
    "claude-4.5-sonnet-thinking": ("reasoning", "claude-4.5-sonnet-thinking"),
    "gemini-3.0-pro": ("reasoning", "gemini-3.0-pro"),
    "kimi-k2-thinking": ("reasoning", "kimi-k2-thinking"),
    "grok-4.1-reasoning": ("reasoning", "grok-4.1-reasoning"),
}

DISPLAY_MODELS: list[str] = [
    "pplx-auto",
    "pplx-pro",
    "pplx-reasoning",
    "pplx-deep-research",
    "sonar",
    "gpt-5.4",
    "claude-sonnet-4.6",
    "gemini-3.1-pro",
    "grok-4.1",
]


def parse_cookies() -> dict[str, str]:
    raw = settings.perplexity_cookies.strip()
    if not raw:
        return {}
    if raw.startswith("{"):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as e:  # pragma: no cover
            raise RuntimeError("PROXY_PERPLEXITY_COOKIES must be valid JSON") from e
        if not isinstance(data, dict):  # pragma: no cover
            raise RuntimeError("PROXY_PERPLEXITY_COOKIES must decode to a JSON object")
        return {str(k): str(v) for k, v in data.items()}

    cookies: dict[str, str] = {}
    for part in raw.split(";"):
        item = part.strip()
        if not item or "=" not in item:
            continue
        key, value = item.split("=", 1)
        cookies[key.strip()] = value.strip()
    return cookies


def flatten_content(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                if item.get("type") == "text":
                    parts.append(str(item.get("text", "")))
                else:
                    parts.append(str(item))
            else:
                parts.append(str(item))
        return "\n".join(p for p in parts if p)
    return str(content)


def messages_to_prompt(messages: list[ChatMessage]) -> str:
    parts: list[str] = []
    for message in messages:
        content = flatten_content(message.content).strip()
        if not content:
            continue
        role = message.role.lower().strip()
        if role == "system":
            parts.append(f"[System]\n{content}")
        elif role == "user":
            parts.append(f"[User]\n{content}")
        elif role == "assistant":
            parts.append(f"[Assistant]\n{content}")
        else:
            parts.append(f"[{role}]\n{content}")
    return "\n\n".join(parts).strip()


def _extract_text_from_blocks(payload: dict[str, Any]) -> str:
    blocks = payload.get("blocks")
    if not isinstance(blocks, list):
        return ""

    preferred_usages = payload.get("structured_answer_block_usages")
    preferred_usage = preferred_usages[0] if isinstance(preferred_usages, list) and preferred_usages else None

    candidates: list[str] = []
    for block in blocks:
        if not isinstance(block, dict):
            continue

        usage = block.get("intended_usage")
        markdown_block = block.get("markdown_block")
        if not isinstance(markdown_block, dict):
            continue

        chunks = markdown_block.get("chunks")
        if not isinstance(chunks, list):
            continue

        text = "".join(str(chunk) for chunk in chunks if chunk is not None)
        if not text:
            continue

        if preferred_usage and usage == preferred_usage:
            return text
        if usage == "ask_text_0_markdown":
            return text
        if usage == "ask_text":
            candidates.append(text)
        elif usage and "markdown" in str(usage):
            candidates.append(text)

    return candidates[0] if candidates else ""


def extract_answer(payload: dict[str, Any]) -> str:
    answer = payload.get("answer")
    if isinstance(answer, str) and answer.strip():
        return answer
    text = payload.get("text")
    if isinstance(text, str) and text.strip():
        return text

    block_text = _extract_text_from_blocks(payload)
    if block_text.strip():
        return block_text

    return ""


class PerplexityBackend:
    def __init__(self) -> None:
        if perplexity is None:
            raise RuntimeError(
                "perplexity-ai dependency is not installed. Install upstream first: pip install -e ../perplexity-ai or pip install perplexity-api"
            )
        self.client = perplexity.Client(parse_cookies())

    def list_models(self) -> list[str]:
        return list(MODEL_MAP.keys())

    def resolve_model(self, requested_model: str) -> tuple[str, str | None]:
        try:
            return MODEL_MAP[requested_model]
        except KeyError:
            supported = ", ".join(sorted(MODEL_MAP.keys()))
            raise ValueError(f"Unsupported model '{requested_model}'. Supported: {supported}")

    def complete(self, messages: list[ChatMessage], requested_model: str) -> dict[str, Any]:
        prompt = messages_to_prompt(messages)
        if not prompt:
            raise ValueError("messages must contain usable text content")
        mode, model = self.resolve_model(requested_model)
        response = self.client.search(
            prompt,
            mode=mode,
            model=model,
            stream=False,
            language=settings.language,
        )
        if not isinstance(response, dict):
            response = {"answer": str(response)}
        response.setdefault("created", int(time.time()))
        response.setdefault("answer", extract_answer(response))
        return response

    def stream(self, messages: list[ChatMessage], requested_model: str) -> Iterable[dict[str, Any]]:
        prompt = messages_to_prompt(messages)
        if not prompt:
            raise ValueError("messages must contain usable text content")
        mode, model = self.resolve_model(requested_model)
        for chunk in self.client.search(
            prompt,
            mode=mode,
            model=model,
            stream=True,
            language=settings.language,
        ):
            if isinstance(chunk, dict):
                if "answer" not in chunk:
                    chunk["answer"] = extract_answer(chunk)
                yield chunk
            else:
                yield {"answer": str(chunk)}
