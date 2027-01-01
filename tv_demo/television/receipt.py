"""Business completion is separate from accepting a device command."""

FAILURES = {"format": "invalid_format", "connection": "offline", "state": "stale",
            "arguments": "invalid_arguments", "review": "review_blocked", "device": "unavailable"}
SIGNALS = {"tuning": "connecting", "waiting": "buffering", "portal": "external",
           "unlock": "needs_confirmation", "unsupported": "unsupported", "offline": "network_offline",
           "playing": "playing", "pending": "opening"}


def receipt(trace):
    """completed is null when action needs another participant (viewer or player)."""
    result = trace["result"]
    if result == "answer":
        return {"code": "answer", "executed": False, "completed": True}
    if result != "done":
        if result in ("ask", "hold"):
            return {"code": result, "executed": False, "completed": None}
        code = trace.get("failure") or FAILURES.get(trace.get("stage"), "unavailable")
        return {"code": code, "executed": False, "completed": False}
    change = trace.get("changes", {}).get("playing")
    if (change and change[1]["mode"] and not change[1]["paused"]
            and trace["tool"]["name"] != "toggle_wifi"):
        playing = trace.get("reception", change[1])
        signal = playing.get("signal", "pending")
        if signal == "failed":
            code = "signal_failed" if playing["mode"] == "broadcast" else "media_failed"
        else:
            code = SIGNALS.get(signal, "opening")
        complete = (True if signal == "playing" else False
                    if signal in ("failed", "unsupported", "offline") else None)
        return {"code": code, "executed": True, "completed": complete}
    return {"code": "success", "executed": True, "completed": True}
