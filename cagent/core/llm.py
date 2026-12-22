import json
import threading
from dataclasses import fields, is_dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, Self, get_args, get_origin, get_type_hints

import httpx2
from pydantic import TypeAdapter, ValidationError

LOCAL_MODEL = "Qwen3.6-35B-A3B"
LOCAL_API_BASE = "http://localhost:9931/v1"
LOCAL_N_CTX = 65536


class Agent:
    def __init__(self, model: str = LOCAL_MODEL, base_url: str = LOCAL_API_BASE, api_key: str = "local", **defaults: Any):
        self.model = model
        self.server_url = base_url.removesuffix("/v1")
        self.defaults = {"reasoning_effort": "none", "chat_template_kwargs": {"enable_thinking": False}, **defaults}
        timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
        self.log_path = Path("log") / f"{timestamp}.jsonl"
        print(f"log: {self.log_path}")
        self.lock = threading.Lock()
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self.client = httpx2.Client(base_url=base_url, headers=headers, timeout=600, trust_env=False)

    def chat(self, *, messages: list[dict[str, Any]], model: str | None = None, **kwargs: Any) -> dict[str, Any]:
        prompt = "\n".join(f"{message.get('role', 'user')}: {message.get('content') or ''}" for message in messages)
        body = {"model": model or self.model, "messages": messages, **self.defaults, **kwargs}
        try:
            response = self.client.post("/chat/completions", json=body)
            response.raise_for_status()
            data: dict[str, Any] = response.json()
        except Exception as error:
            self._write_trace(prompt, repr(error))
            raise
        message = data["choices"][0]["message"]
        content = json.dumps(message, ensure_ascii=False) if message.get("tool_calls") else str(message.get("content") or "")
        self._write_trace(prompt, content)
        return data

    def chat_text(self, prompt: str, max_tokens: int = 2048) -> str:
        response = self.chat(messages=[{"role": "user", "content": prompt}], max_tokens=max_tokens, temperature=0)
        return str(response["choices"][0]["message"].get("content") or "").strip()

    def chat_parsed[T](self, prompt: str, response_format: type[T], max_tokens: int = 2048) -> T:
        adapter = TypeAdapter(response_format)
        wrapped = not is_dataclass(response_format)
        schema: dict[str, Any] = adapter.json_schema()
        if wrapped:
            defs = schema.pop("$defs", None)
            schema = {"type": "object", "properties": {"value": schema}, "required": ["value"], "additionalProperties": False}
            if defs is not None:
                schema["$defs"] = defs

        messages = [{"role": "user", "content": prompt}]

        descriptions = _field_descriptions(response_format)
        for name, description in descriptions.items():
            schema["properties"][name]["description"] = description
        if descriptions:
            messages = [*messages, {"role": "user", "content": "字段说明：\n" + "\n".join(f"{name}: {text}" for name, text in descriptions.items())}]

        for attempt in range(2):
            result = self.chat(
                messages=messages,
                max_tokens=max_tokens if attempt == 0 else max(max_tokens * 8, 1024),
                response_format={"type": "json_schema", "json_schema": {"name": response_format.__name__, "strict": True, "schema": schema}},
            )
            try:
                content = json.loads(result["choices"][0]["message"]["content"] or "{}")
                if wrapped:
                    if not isinstance(content, dict):
                        raise TypeError("wrapped response 必须是 JSON 对象")
                    payload = content["value"]
                else:
                    payload = content
                return adapter.validate_python(payload)
            except (KeyError, IndexError, TypeError, ValueError, ValidationError):
                if attempt == 1:
                    raise
                messages = [*messages, {"role": "user", "content": "上一次输出为空或不符合 schema，请严格按指定 JSON schema 重新输出。"}]
        raise AssertionError("unreachable")

    def n_ctx(self) -> int:
        return LOCAL_N_CTX

    def count_tokens(self, text: str) -> int:
        response = self.client.post(f"{self.server_url}/tokenize", json={"content": text})
        response.raise_for_status()
        return len(response.json()["tokens"])

    def _write_trace(self, prompt: str, response: str) -> None:
        record = {
            "prompt": self._short(prompt),
            "response": self._short(response),
            "prompt_length": len(prompt),
            "response_length": len(response),
        }
        with self.lock:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open("a", encoding="utf-8") as file:
                file.write(json.dumps(record, ensure_ascii=False) + "\n")
                file.flush()

    @staticmethod
    def _short(text: str) -> str:
        if len(text) <= 200:
            return text
        return f"{text[:100]}……{text[-100:]}"

    def close(self) -> None:
        self.client.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()


def _field_descriptions(output_type: type) -> dict[str, str]:
    if not is_dataclass(output_type):
        return {}
    descriptions = {}
    hints = get_type_hints(output_type, include_extras=True)
    for field in fields(output_type):
        field_type = hints[field.name]
        if get_origin(field_type) is Annotated:
            _, *metadata = get_args(field_type)
            descriptions[field.name] = "；".join(str(item) for item in metadata)
    return descriptions


if __name__ == "__main__":
    agent = Agent()
    completion = agent.chat(messages=[{"role": "user", "content": "用一句话解释什么是现金流。"}], max_tokens=512)
    print(completion["choices"][0]["message"]["content"])
