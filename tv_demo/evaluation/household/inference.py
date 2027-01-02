"""Batch-only transport. Never used by the TV app."""
from __future__ import annotations

import http.client
import json
import os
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


def config(args, policy):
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
                strategy=policy.name, protocol=policy.protocol, observation=args.observation, history=args.history,
                sample_catalog=args.sample_catalog)
