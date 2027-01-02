"""A policy sees a snapshot and may propose one action. Only the TV executes it."""
from __future__ import annotations

from dataclasses import dataclass, field
from importlib import import_module
import json
import time
from types import MappingProxyType
from typing import Callable, Mapping, Optional, Protocol

from . import model_tools
from .agent import InvalidPlan, ModelClient, ModelUnavailable
from .assistant import Assistant, plan_series
from .catalog import Catalog
from .observation import InputProfile, observe, render
from .tools import BadArguments, Command, Unavailable, catalogue


@dataclass(frozen=True)
class CatalogView:
    """Frozen programme/channel records, without a writable catalogue or file map."""
    items: Mapping
    series: Mapping
    channels: Mapping
    stations: tuple
    genre_labels: Mapping

    @classmethod
    def from_catalog(cls, source):
        def snapshot(data):
            return MappingProxyType(dict(data))
        return cls(snapshot(source.items), snapshot(source.series), snapshot(source.channels),
                   tuple(source.stations), snapshot(source.genre_labels))

    channel = Catalog.channel
    genre = Catalog.genre
    works = Catalog.works
    title_matches = Catalog.title_matches
    search_library = Catalog.search_library


@dataclass(frozen=True)
class WeatherView:
    select: Callable
    recent: Callable
    forecast: Callable


@dataclass(frozen=True)
class Services:
    clock: Callable
    timer_status: Callable
    weather: WeatherView


@dataclass(frozen=True)
class Request:
    query: str
    state: dict
    events: tuple  # Oldest first. Detached copies, excluding this turn.
    tools: dict
    catalog: CatalogView
    services: Services
    agent: ModelClient
    profile: InputProfile

    def inputs(self):
        """Optional projection for policies that honor the TV's input settings."""
        view = self.profile.observation
        observation = render(view, observe(self.catalog, self.state, view))
        context = self.profile.context(self.events[-1] if self.events else None)
        return observation, self.profile.messages(context)


@dataclass
class Decision:
    command: Optional[Command] = None
    answer: Optional[str] = None
    details: dict = field(default_factory=dict)
    result: str = "answer"
    # The runner stamps provenance and actual model traffic, including failures.
    strategy: str = field(init=False, default="")
    protocol: str = field(init=False, default="")
    inference: list = field(init=False, default_factory=list)
    ms: int = field(init=False, default=0)

    def trace(self):
        """Keep policy evidence, but only the device can attest to actions and effects."""
        fields = {"plan", "route", "decisions", "series_decisions", "series_ms", "order",
                  "info", "failure", "raw", "observation", "input_history"}
        result = {k: v for k, v in self.details.items() if k in fields}
        extra = {k: v for k, v in self.details.items() if k not in fields | {"query", "stage", "ms"}}
        if extra:
            result["strategy_details"] = extra
        result.update(strategy=self.strategy, protocol=self.protocol, inference=self.inference,
                      model_calls=len(self.inference), ms=self.ms)
        return result


class Policy(Protocol):
    name: str
    protocol: str

    def decide(self, request: Request) -> Decision: ...


def decide(policy: Policy, request: Request) -> Decision:
    began = time.monotonic()
    try:
        decision = policy.decide(request)
        if not isinstance(decision, Decision) or not isinstance(decision.details, dict):
            raise InvalidPlan(None)
        if decision.command is not None:
            if not isinstance(decision.command, Command) or decision.answer is not None:
                raise InvalidPlan(None)
        elif (not isinstance(decision.answer, str) or not decision.answer.strip()
              or decision.result not in ("answer", "ask", "hold", "blocked")):
            raise InvalidPlan(None)
    except InvalidPlan as error:
        decision = Decision(answer=str(error), result="invalid", details=dict(stage="format", raw=error.raw))
    except ModelUnavailable as error:
        decision = Decision(answer=str(error), result="offline", details=dict(stage="connection"))
    except Unavailable as error:
        decision = Decision(answer=str(error), result="blocked", details=dict(stage="arguments", failure=error.code))
    decision.strategy, decision.protocol = policy.name, policy.protocol
    decision.inference = request.agent.calls
    decision.ms = round((time.monotonic() - began) * 1000)
    return decision


@dataclass(frozen=True)
class AppPolicy:
    """The shipped product's multi-step catalogue, information and control flow."""
    name = "app"
    protocol = "app-v1"
    # A card click belongs to just this invocation, never to the shared request.
    city_id: Optional[int] = None
    followup: bool = False

    def decide(self, request):
        state, catalog, agent = request.state, request.catalog, request.agent
        observation, history = request.inputs()
        details = dict(query=request.query, observation=observation, input_history=history)
        proposal = None
        if self.city_id is None:
            titles = tuple(catalog.items[ids[0]].series for ids in catalog.series.values())
            proposal = plan_series(agent, request.query, titles, details)
        if proposal is None:
            previous = None
            if self.followup and request.events and request.profile.history != "none":
                last = request.events[-1]
                if last.get("result") == "answer" and last.get("info", {}).get("forecast"):
                    previous = last["info"]
            services = request.services
            answer = Assistant(services.weather).respond(
                agent, details, lambda: state, services.clock, services.timer_status,
                state.get("weather_city"), self.city_id, previous)
            if answer is not None:
                return Decision(answer=answer[1], result=answer[0], details=details)
            proposal = model_tools.propose(agent, request.query, observation, history)
        details.update(proposal)
        try:
            command = model_tools.resolve(proposal["plan"], catalog, state["focus"])
        except Unavailable as error:
            details.update(stage="arguments", failure="invalid_arguments")
            return Decision(answer="未执行 · " + str(error), result="blocked", details=details)
        return Decision(command, details=details)


def bind_interaction(policy: Policy, options: dict) -> Policy:
    """Bind explicit App card actions without changing the selected policy or its history."""
    if not options:
        return policy
    if options.keys() - {"weather_id", "weather_followup"}:
        raise BadArguments("未知助手参数，请在开发者模式选择策略")
    if "weather_id" in options and type(options["weather_id"]) is not int:
        raise BadArguments("未知天气城市")
    followup = options.get("weather_followup", False)
    if type(followup) is not bool or (followup and "weather_id" in options):
        raise BadArguments("天气卡片操作无效")
    if not followup and "weather_id" not in options:
        return policy
    if not isinstance(policy, AppPolicy):
        raise BadArguments("请在默认助手中重新打开天气卡片")
    return AppPolicy(city_id=options.get("weather_id"), followup=followup)


def _raw_contract():
    """Build one fixed menu directly from the device definitions. No catalogue data."""
    tools = catalogue()
    tools["answer"] = dict(label="只读回答", arguments={
        "type": "object", "properties": {"text": {"type": "string", "minLength": 1}},
        "required": ["text"], "additionalProperties": False})
    menu, branches = [], []
    for name, tool in tools.items():
        args = tool["arguments"]
        variants = args.get("oneOf", [args])
        signatures = ["(" + ",".join(v["properties"]) + ")" for v in variants]
        menu.append(name + " " + tool["label"] + " " + "/".join(signatures))
        branches.append({"type": "object", "properties": {"name": {"const": name}, "args": args},
                         "required": ["name", "args"], "additionalProperties": False})
    prompt = ("你是电视助手。根据用户请求和可见状态选择一个工具，返回 name 和 args。"
              "参数使用工具定义的类型；无参数时传空对象。\n" + "\n".join(menu))
    return prompt, {"oneOf": branches}


RAW_PROMPT, RAW_SCHEMA = _raw_contract()


class RawPolicy:
    """Exactly one structured completion; no retries, routing or argument repair."""
    name = "raw"
    protocol = "tv-tools-v1"

    def decide(self, request):
        observation, history = request.inputs()
        messages = [{"role": "system", "content": RAW_PROMPT}, *history,
                    {"role": "user", "content": observation + "\n用户：" + request.query}]
        raw = request.agent.complete(messages, schema=RAW_SCHEMA, step="raw")
        decision = decode_tool(raw)
        decision.details.update(observation=observation, input_history=history)
        return decision


def decode_tool(raw):
    """Parse the public single-step protocol. The TV validates the actual command."""
    try:
        plan = json.loads(raw)
        if (not isinstance(plan, dict) or set(plan) != {"name", "args"}
                or not isinstance(plan["name"], str) or not isinstance(plan["args"], dict)):
            raise ValueError
    except ValueError as exc:
        raise InvalidPlan(raw) from exc
    details = dict(plan=plan)
    if plan["name"] == "answer":
        args = plan["args"]
        if set(args) != {"text"} or not isinstance(args["text"], str) or not args["text"].strip():
            raise InvalidPlan(raw)
        return Decision(answer=args["text"], details=dict(details, info={"kind": "chat"}))
    return Decision(Command(**plan), details=details)


BUILTINS = {"app": AppPolicy, "raw": RawPolicy}


def add_policy_args(parser, default):
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--strategy", choices=tuple(BUILTINS), help=f"内置助手策略，默认 {default}")
    group.add_argument("--adapter", help="本地可信 Python 模块:工厂，返回一个 Policy 实例")
    parser.set_defaults(strategy=default)


def factory(strategy, adapter=None):
    """Resolve only an explicitly selected trusted module, never one from a recording."""
    if not adapter:
        if strategy not in BUILTINS:
            raise BadArguments("未知助手策略")
        return BUILTINS[strategy]
    module, _, name = adapter.partition(":")
    if not module or not name.isidentifier():
        raise ValueError("--adapter 应为 模块名:工厂函数")
    try:
        build = getattr(import_module(module), name)
    except (ImportError, AttributeError):
        raise ValueError("找不到指定的策略工厂") from None
    if not callable(build):
        raise ValueError("策略工厂不可调用")

    def create():
        policy = build()
        if (not callable(getattr(policy, "decide", None))
                or not all(isinstance(getattr(policy, key, None), str) and getattr(policy, key).strip()
                           for key in ("name", "protocol")) or policy.name in BUILTINS):
            raise ValueError("自定义策略需要独立的 name、protocol 和 decide(request)")
        return policy
    return create
