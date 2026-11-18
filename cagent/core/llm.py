import json
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Self

import httpx2

LOCAL_MODEL = "Qwen3.6-35B-A3B-UD-Q4_K_M"
LOCAL_API_BASE = "http://localhost:9931/v1"


class Agent:
    def __init__(self, model: str = LOCAL_MODEL, base_url: str = LOCAL_API_BASE, api_key: str = "local", **defaults: Any):
        self.model = model
        self.defaults = {"reasoning_effort": "none", **defaults}
        timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
        self.log_path = Path("log") / f"{timestamp}.jsonl"
        print(f"日志：{self.log_path}")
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
            self._write(prompt, repr(error))
            raise
        content = str(data["choices"][0]["message"].get("content") or "")
        self._write(prompt, content)
        return data

    def chat_json(self, prompt: str, max_tokens: int = 1024) -> dict[str, Any]:
        result = self.chat(messages=[{"role": "user", "content": prompt}], max_tokens=max_tokens, response_format={"type": "json_object"})
        return json.loads(result["choices"][0]["message"]["content"] or "{}")

    def _write(self, prompt: str, response: str) -> None:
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


if __name__ == "__main__":
    agent = Agent()
    completion = agent.chat(messages=[{"role": "user", "content": "用一句话解释什么是现金流。"}], max_tokens=512)
    print(completion["choices"][0]["message"]["content"])
