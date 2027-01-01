"""Local model → typed TV tool. No test cases, mock planner or scripted replies."""
from __future__ import annotations

import http.client
import json
import time

from . import model_tools

PURE = "pure"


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

    def propose(self, query, observation, history):
        """One structured selection from the same menu for every control request."""
        messages = [{"role": "system", "content": model_tools.PROMPT}]
        messages.extend(history[-2:])
        messages.append({"role": "user", "content": observation + "\n用户：" + query})
        start = time.monotonic()
        result = self._request("/v1/chat/completions", {
            "model": self.model, "messages": messages, "temperature": 0, "seed": 42,
            "max_tokens": 100, "stream": False,
            "response_format": model_tools.RESPONSE_FORMAT,
        })
        raw = None
        try:
            raw = result["choices"][0]["message"]["content"]
            plan = json.loads(raw)
            if (not isinstance(plan, dict) or set(plan) != {"功能", "操作", "参数"}
                    or not all(isinstance(value, str) for value in plan.values())):
                raise ValueError
            kind, action = plan["功能"], plan["操作"]
            if (kind, action) not in model_tools.ARGUMENTS:
                raise ValueError
        except (IndexError, KeyError, TypeError, ValueError) as exc:
            raise InvalidPlan(raw) from exc
        usage = result.get("usage")
        return {"model": self.model, "id": result.get("id"), "plan": plan,
                "order": "操作优先",
                "ms": round((time.monotonic() - start) * 1000),
                "tokens": usage.get("completion_tokens") if isinstance(usage, dict) else None}
