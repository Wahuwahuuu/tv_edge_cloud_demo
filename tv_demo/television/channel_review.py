"""Channel evidence for the optional review, scoped to one television's dial."""
from __future__ import annotations

import re

from tv_demo.runtime.tv_policy import (
    CHANNEL, CHANNEL_NAMES, CHANNEL_WORD, EXTERNAL, FUTURE, HOLD, IMMEDIATE, NEGATIVE, NUM,
    PAST, PREVIOUS, RESTORED, compact, inspect_request, number, question,
)


class ChannelNames:
    """Index only names accepted by this catalogue, including its legacy aliases.

    The model binder still looks up a whole argument. Only the opt-in reviewer
    looks for these names inside a sentence.
    """

    def __init__(self, catalog):
        self.aliases = {}
        self._names = {}
        self._numbers = {}
        for channel in (*catalog.stations, *catalog.channels.values()):
            self._numbers[channel.number] = channel.id
            self.aliases[channel.id] = list(getattr(channel, "aliases", ()))
            self._register(channel.name, channel.id)
            for label in self.aliases[channel.id]:
                self._register(label, channel.id)
        for label in CHANNEL_NAMES:
            channel = catalog.channel(label)
            if channel and compact(label) not in self._names:
                self.aliases[channel.id].append(label)
                self._register(label, channel.id)
        # Prefer full names over shorter aliases, especially different editions
        # of a station and one- vs two-digit channel numbers.
        labels = sorted(self._names, key=lambda name: (-len(name), name))
        patterns = [re.escape(name) + (r"(?![\d+])" if name[-1].isdigit() or name.endswith("+") else "")
                    for name in labels]
        patterns.extend((r"cctv-?\d+\+?", r"(?:中央|央视)(?P<set>" + NUM + r")套?",
                         r"(?:第)?(?P<set_number>" + NUM + r")套",
                         r"(?<!\d)(?P<number>\d{1,2}\+?)号?(?:频道|台)"))
        self._pattern = re.compile("|".join(patterns))

    def _register(self, label, channel_id):
        for name in {compact(label), compact(label).replace("-", "")}:
            if name and not name.isdecimal():
                old = self._names.setdefault(name, channel_id)
                if old != channel_id:
                    self._names[name] = None  # an ambiguous name grants no permission

    def mentions_channel(self, text):
        return self._pattern.search(text) is not None

    def _mentions(self, clause):
        for match in self._pattern.finditer(clause):
            if match["set"] or match["set_number"]:
                yield self._names.get("cctv-" + str(number(match["set"] or match["set_number"])))
            elif match["number"]:
                yield self._numbers.get(match["number"].lstrip("0"))
            else:
                yield self._names.get(match[0])

    def _target(self, text):
        """Return the sole authorised station ID, never a replacement command."""
        allowed, denied = set(), set()
        later = elsewhere = False
        for clause in re.split(r"[,。;!\n]+|但是|而是|不过|然后再", text):
            if not clause:
                continue
            if IMMEDIATE.search(clause):
                later = False
            if re.search("电视|本机|机顶盒", clause):
                elsewhere = False
            channels = set(self._mentions(clause))
            if NEGATIVE.search(clause) or "不看" in clause:
                if not channels and (HOLD.search(clause) or re.search("换|切|转台", clause)):
                    return None
                denied.update(channels)
                continue
            if FUTURE.search(clause):
                if allowed and FUTURE.fullmatch(clause):
                    return None
                later = not channels
                continue
            if EXTERNAL.search(clause):
                elsewhere = not channels
                continue
            if later or elsewhere or question(clause) or (PAST.search(clause) and not IMMEDIATE.search(clause)):
                continue
            if not channels:
                continue
            # Words inside a station label are neither a request to tune nor
            # a separate device action. Only inspect the surrounding command.
            command = self._pattern.sub("频道", clause)
            if not CHANNEL_WORD.search(command):
                continue
            scope = inspect_request(command)
            if scope.kind == "clarify" or scope.tool not in (None, CHANNEL):
                return None
            allowed.update(channels)
        return next(iter(allowed)) if len(allowed) == 1 and allowed.isdisjoint(denied) else None

    def permits(self, channel, query, previous):
        q = compact(query)
        if RESTORED.search(q) or re.search(r"如果|要是|等到|一旦|查完|确认后|再决定|节目单|节目表", q):
            return False
        if PREVIOUS.search(q) and not self.mentions_channel(q):
            return (channel.name == previous and not question(q)
                    and not any(rule.search(q) for rule in (EXTERNAL, FUTURE, NEGATIVE)))
        return self._target(q) == channel.id
