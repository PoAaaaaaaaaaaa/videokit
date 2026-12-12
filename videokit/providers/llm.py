"""Chat-completions adapter. The model returns JSON; code validates it with Pydantic."""
from __future__ import annotations

import json
import urllib.request


class LLMError(RuntimeError):
    pass


def complete_json(system: str, user: str, base_url: str, api_key: str, model: str,
                  timeout: int = 120) -> dict:
    """Asks for one JSON object and rejects anything that is not a JSON object."""
    body = json.dumps({
        "model": model,
        "temperature": 0.3,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    }).encode()
    endpoint = base_url.rstrip("/")
    if not endpoint.endswith("/chat/completions"):
        endpoint = f"{endpoint}/chat/completions"
    request = urllib.request.Request(
        endpoint,
        data=body,
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8", "replace"))
    except Exception as exc:
        raise LLMError(f"LLM request failed: {exc}") from exc
    try:
        content = payload["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise LLMError("LLM response lacks choices[0].message.content") from exc
    content = content.strip()
    if content.startswith("```"):
        content = content.split("```")[1]
        content = content.removeprefix("json").strip()
    try:
        parsed = json.loads(content)
    except json.JSONDecodeError as exc:
        raise LLMError(f"LLM did not return JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise LLMError("LLM returned a non-object JSON value")
    return parsed
