"""Loopback model transport and per-turn inference measurements."""
from __future__ import annotations

from copy import deepcopy
import http.client
import json
import time


class ModelUnavailable(RuntimeError):
    pass


class InvalidPlan(ModelUnavailable):
    """The model answered, but the output was not a supported JSON plan."""
    def __init__(self, raw):
        super().__init__("模型返回的工具格式无效，电视保持原状")
        self.raw = raw


class LocalAgent:
    """Only talks to the configured loopback port. No fallback on model errors."""
    def __init__(self, port, model="Qwen3-0.6B-Q8_0", process=None):
        self.port = port
        self.model = model
        self._starting = process

    @property
    def loading(self):
        process = self._starting
        return process is not None and process.poll() is None

    def _request(self, path, data=None, timeout=35):
        if not self.port:
            raise ModelUnavailable("本机模型未启动，可使用遥控器")
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            body = json.dumps(data, ensure_ascii=False).encode() if data else None
            conn.request("POST" if data else "GET", path, body, {"Content-Type": "application/json"})
            res = conn.getresponse()
            if res.status != 200:
                if res.status == 503 and self.loading:
                    raise ModelUnavailable("本机模型正在加载，就绪后请重新发送")
                raise ModelUnavailable(f"本机推理服务返回 {res.status}，未执行")
            response = json.loads(res.read())
            self._starting = None
            return response
        except (OSError, http.client.HTTPException, ValueError) as exc:
            if self.loading:
                raise ModelUnavailable("本机模型正在加载，就绪后请重新发送") from exc
            raise ModelUnavailable("本机模型暂未连接，可继续使用遥控器") from exc
        finally:
            conn.close()

    def online(self):
        try:
            models = self._request("/v1/models", timeout=1)
            return any(item.get("id") == self.model for item in models.get("data", []))
        except (ModelUnavailable, TypeError, AttributeError):
            return False


class ModelClient:
    """One per decision. Count requests at the transport, never from the returned plan."""

    def __init__(self, transport):
        self.model = transport.model
        self._send = transport._request
        self.calls = []

    def complete(self, messages, *, schema=None, step="answer", max_tokens=128, temperature=0, seed=42):
        sampling = dict(temperature=temperature, seed=seed, max_tokens=max_tokens)
        payload = dict(model=self.model, messages=messages, stream=False, **sampling)
        if schema is not None:
            payload["response_format"] = dict(type="json_schema", json_schema={
                "name": "tv_action" if step in ("planner", "raw") else "choice",
                "strict": True, "schema": schema})
        call = dict(step=step, messages=deepcopy(messages), sampling=sampling)
        began = time.monotonic()
        result = self._send("/v1/chat/completions", payload)
        # An unavailable engine is not a generation. Invalid model output still is.
        call["ms"] = round((time.monotonic() - began) * 1000, 2)
        self.calls.append(call)
        usage = result.get("usage", {}) if isinstance(result, dict) else {}
        for key in ("prompt_tokens", "completion_tokens"):
            value = usage.get(key) if isinstance(usage, dict) else None
            call[key] = value if type(value) is int and value >= 0 else None
        try:
            choice = result["choices"][0]
            content = choice["message"]["content"]
            call.update(content=content, finish_reason=choice.get("finish_reason"))
            if not isinstance(content, str) or not content.strip() or "<think>" in content:
                raise InvalidPlan(content)
            return content
        except (TypeError, KeyError, IndexError):
            call["invalid_response"] = True
            raise InvalidPlan(None) from None
