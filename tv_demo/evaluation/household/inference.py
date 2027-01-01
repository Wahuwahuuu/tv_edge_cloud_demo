"""Batch-only transport and per-completion measurements. Never used by the TV app."""
from __future__ import annotations

from contextlib import contextmanager
import http.client
from importlib import import_module
import json
import os
import time
from urllib.parse import urlsplit

from tv_demo.television.agent import LocalAgent, ModelUnavailable


def endpoint(base):
    try:
        url = urlsplit(base)
        if (url.scheme in ("http", "https") and url.hostname and url.username is None
                and "?" not in base and "#" not in base and url.port != 0
                and not any(ch.isspace() for ch in base)):
            return url
    except ValueError:
        pass
    raise ValueError("api_base 需要 HTTP(S) 服务根路径，不能包含凭据、查询串或片段")


def api_path(url):
    return url.path.rstrip("/") or "/v1"


class ApiAgent(LocalAgent):
    """A Chat Completions service need not expose a model listing endpoint."""
    def __init__(self, args):
        super().__init__(None, args.model)
        self.url = endpoint(args.api_base)
        self.key = os.environ.get(args.api_key_env or "SPARKLABTV_API_KEY", "")
        if args.api_key_env and not self.key:
            raise ValueError("指定的 API 凭据环境变量为空")
        if self.key and self.key in args.api_base:
            raise ValueError("请勿将 API 凭据写入服务地址")

    def _request(self, path, data=None, timeout=35):
        if path != "/v1/chat/completions" or not data:
            raise ModelUnavailable("实验端点仅支持 Chat Completions")
        url = self.url
        cls = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
        conn = cls(url.hostname, url.port, timeout=timeout)
        headers = {"Content-Type": "application/json"}
        if self.key:
            headers["Authorization"] = "Bearer " + self.key
        try:
            # No redirects, ambient proxies, fallback model or unconstrained retry.
            conn.request("POST", api_path(url) + "/chat/completions",
                         json.dumps(data, ensure_ascii=False).encode(), headers)
            response = conn.getresponse()
            if response.status != 200:
                raise ModelUnavailable(f"评测端点 HTTP {response.status}，请核对模型和结构化输出支持")
            payload = response.read().decode("utf-8")
            if self.key and self.key in payload:
                raise ModelUnavailable("响应中含凭据，已停止记录")
            result = json.loads(payload)
            if not isinstance(result, dict):
                raise ValueError
            if result.get("error"):
                raise ModelUnavailable("评测服务返回错误，请检查模型与请求格式")
            return result
        except (OSError, ValueError, http.client.HTTPException):
            # An upstream error body or malformed header can contain credentials.
            raise ModelUnavailable("评测端点请求失败或未返回 JSON 对象") from None
        finally:
            conn.close()


def factory(spec):
    """Only explicitly selected local Python code is loaded, never data from replay."""
    if not spec:
        return None
    module, _, name = spec.partition(":")
    if not module or not name.isidentifier():
        raise ValueError("--adapter 应为 模块名:工厂函数")
    try:
        fn = getattr(import_module(module), name)
    except (ImportError, AttributeError):
        raise ValueError("找不到指定的实验适配器") from None
    if not callable(fn):
        raise ValueError("实验适配器工厂不可调用")
    return fn


def config(args):
    base = getattr(args, "api_base", None)
    if base:
        url = endpoint(base)
        backend = {"type": "api_base", "origin": f"{url.scheme}://{url.netloc}",
                   "base_path": api_path(url)}
    elif args.connect_port:
        backend = {"type": "loopback", "port": args.connect_port}
    else:
        backend = {"type": "local", "weights": args.weights.name,
                   "engine": args.engine.name if args.engine else "llama-server"}
    return dict(backend=backend, model=args.model, adapter=getattr(args, "adapter", None),
                scope=args.scope, observation=args.observation, history=args.history,
                sample_catalog=args.sample_catalog)


def _step(data):
    schema = data.get("response_format", {}).get("json_schema", {})
    if schema.get("name") == "tv_action":
        return "planner"
    fields = schema.get("schema", {}).get("properties", {})
    return next(iter(fields), schema.get("name", "answer"))


@contextmanager
def measure(agent):
    """Observe the private batch agent, including routing, control plans and free answers."""
    calls = []
    original = vars(agent).get("_request")
    if original is None and not hasattr(type(agent), "_request"):
        # Planner-only clients have no HTTP interface to measure.
        yield calls
        return
    request = agent._request

    def observed(path, data=None, **options):
        if not data or path != "/v1/chat/completions":
            return request(path, data, **options)
        call = {"step": _step(data), "messages": data["messages"],
                "sampling": {k: data[k] for k in ("temperature", "seed", "max_tokens") if k in data}}
        calls.append(call)
        start = time.perf_counter()
        try:
            result = request(path, data, **options)
        finally:
            call["ms"] = round((time.perf_counter() - start) * 1000, 2)
        usage = result.get("usage") or {}
        for key in ("prompt_tokens", "completion_tokens"):
            n = usage.get(key) if isinstance(usage, dict) else None
            call[key] = n if type(n) is int and n >= 0 else None
        try:
            choice = result["choices"][0]
            call.update(content=choice["message"]["content"], finish_reason=choice.get("finish_reason"))
        except (IndexError, KeyError, TypeError):
            call["invalid_response"] = True
        return result

    agent._request = observed
    try:
        yield calls
    finally:
        if original is None:
            del agent._request
        else:
            agent._request = original
