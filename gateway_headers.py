"""Routing-v3 headers for gateway-bound LLM requests.

The headers tell an LLM gateway which turn, session and platform a request
belongs to and how its tools are doing, so it can choose a model once per task
and escalate on evidence.

Two Hermes entry points share a small per-session state:

- the ``llm_request`` middleware adds the turn, platform, session, tool-failure
  and previous-halt headers, but only when the request's ``base_url`` host is the
  gateway. Hermes hands every middleware callback its own copy of the request so
  an in-place edit cannot leak (hermes_cli/plugins_dispatch.py invoke_middleware),
  so mutating alone would be silently discarded: the callback returns
  ``{"request": request}`` with the headers set. Non-gateway requests return
  None and pay no copy beyond the one Hermes already made.
- the ``post_tool_call`` hook counts failed tool calls per session per turn and
  remembers a loop-guardrail halt, which is sent once on the session's next turn.

No prompt text, tool arguments or tool output ever reaches a header: the only
values are the ids Hermes already owns (sent as a 32-character sha256 prefix
when too long or non-ASCII for a header value), the platform, and small
integers.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
from collections import OrderedDict
from typing import Any
from urllib.parse import urlsplit

ENV_GATEWAY_HOST = "HERMES_GATEWAY_HOST"

HEADER_TURN_ID = "x-hermes-turn-id"
HEADER_PLATFORM = "x-hermes-platform"
HEADER_AGENT_SESSION = "x-hermes-agent-session"
HEADER_TOOL_FAILURES = "x-hermes-tool-failures"
HEADER_PREV_HALTED = "x-hermes-prev-halted"
HEADER_NAMES = (
    HEADER_TURN_ID,
    HEADER_PLATFORM,
    HEADER_AGENT_SESSION,
    HEADER_TOOL_FAILURES,
    HEADER_PREV_HALTED,
)

# Sessions are short-lived routing state, not a history; bound the map so a host
# that sees many transient sessions cannot grow it without limit.
MAX_SESSIONS = 1024
MAX_TURNS_PER_SESSION = 16
MAX_REPORTED_HALTS = 32
# Header values are sent through httpx, which encodes them as ISO-8859-1: a
# non-ASCII id would raise UnicodeEncodeError on every request of the session,
# outside this middleware's reach. The gateway drops values over 256 chars,
# which would cost the turn suffix and the ":side_question" marker. Both
# limits are enforced on the client so an id Hermes accepts can never break
# the session's requests.
MAX_HEADER_VALUE = 255
MAX_ID_CHARS = 128


class _Turn:
    """Evidence for one turn, keyed by its id so a late hook cannot rewind it."""

    __slots__ = ("failures", "halt_reported", "seen_by_middleware")

    def __init__(self) -> None:
        self.failures = 0
        self.halt_reported = False
        self.seen_by_middleware = False


class _Session:
    __slots__ = ("pending_halt_turn", "reported_halts", "turns")

    def __init__(self) -> None:
        # The turn whose halt still has to be reported. Kept apart from the turn
        # counters so that reporting it does not depend on which turn the
        # middleware happened to observe, and is cleared the moment it is sent.
        self.pending_halt_turn = ""
        self.turns: OrderedDict[str, _Turn] = OrderedDict()
        # Turns whose halt already left, remembered even after the turn drops
        # out of the bounded window: a late duplicate hook for an evicted turn
        # must not re-arm the one-shot marker.
        self.reported_halts: OrderedDict[str, None] = OrderedDict()

    def note_reported_halt(self, turn_id: str) -> None:
        self.reported_halts[turn_id] = None
        self.reported_halts.move_to_end(turn_id)
        while len(self.reported_halts) > MAX_REPORTED_HALTS:
            self.reported_halts.popitem(last=False)

    def halt_already_reported(self, turn_id: str) -> bool:
        return turn_id in self.reported_halts

    def turn(self, turn_id: str) -> _Turn:
        turn = self.turns.get(turn_id)
        if turn is None:
            turn = _Turn()
            self.turns[turn_id] = turn
            while len(self.turns) > MAX_TURNS_PER_SESSION:
                self.turns.popitem(last=False)
        else:
            self.turns.move_to_end(turn_id)
        return turn


_STATE: OrderedDict[str, _Session] = OrderedDict()
_LOCK = threading.Lock()


def reset_state() -> None:
    """Drop all per-session state (used by tests and on plugin reload)."""
    with _LOCK:
        _STATE.clear()


def gateway_host() -> str:
    return (os.environ.get(ENV_GATEWAY_HOST) or "").strip().lower()


def is_gateway_base_url(base_url: Any) -> bool:
    """True only for a parseable URL whose host matches the configured gateway."""
    configured = gateway_host()
    if not configured or not isinstance(base_url, str) or not base_url.strip():
        return False
    try:
        host = urlsplit(base_url).hostname
    except ValueError:
        return False
    return bool(host) and host.lower() == configured


SIDE_QUESTION_SUFFIX = ":side_question"


def _is_task_turn(turn_id: str) -> bool:
    """Only a real task turn may consume the one-shot halt marker.

    Hermes suffixes side-question turn ids, and auxiliary calls can arrive with
    no turn id at all. Both reach the gateway as side/auxiliary requests, whose
    routing ignores prev_halted: reporting the marker there would destroy the
    escalation signal instead of delivering it to the next task.
    """
    return bool(turn_id) and not turn_id.endswith(SIDE_QUESTION_SUFFIX)


def _safe_id(value: str) -> str:
    """An id as a header value: printable ASCII, bounded, hashed when it would not fit.

    httpx encodes header values as ISO-8859-1, so a non-ASCII id would raise
    UnicodeEncodeError on every request of the session, and the gateway drops
    values over 256 characters (losing the turn suffix with them). Short ids
    pass through unchanged; anything else becomes a 32-character sha256 prefix
    of the id with the side-question suffix re-appended - the gateway only
    needs a stable token, not the id text.
    """
    if value.isascii() and value.isprintable() and len(value) <= MAX_ID_CHARS:
        return value
    suffix = SIDE_QUESTION_SUFFIX if value.endswith(SIDE_QUESTION_SUFFIX) else ""
    body = value[: -len(suffix)] if suffix else value
    return hashlib.sha256(body.encode("utf-8", "surrogatepass")).hexdigest()[:32] + suffix


def _safe_platform(value: str) -> str:
    """Platform as a header value: printable ASCII under the gateway limit."""
    cleaned = "".join(ch if 32 <= ord(ch) <= 126 else "_" for ch in value)
    return cleaned[:MAX_HEADER_VALUE]


def _session(session_id: str) -> _Session:
    """Return the session's state, creating and LRU-evicting as needed."""
    state = _STATE.get(session_id)
    if state is None:
        state = _Session()
        _STATE[session_id] = state
        while len(_STATE) > MAX_SESSIONS:
            _STATE.popitem(last=False)
    else:
        _STATE.move_to_end(session_id)
    return state


def _result_failed(result: Any) -> bool:
    """A tool result failed when its payload has a truthy top-level ``error``.

    Hermes' terminal, web, vision and image tools all return
    ``{"output": ..., "exit_code": rc, "error": None}`` on success, so the key
    is always present and its presence proves nothing. Hermes itself
    (model_tools.py, ``_tool_result_observer_fields``) only counts a result as
    failed when ``error`` is truthy, which is what this mirrors.
    """
    payload = result
    if isinstance(result, str):
        try:
            payload = json.loads(result)
        except ValueError:
            return False
    return isinstance(payload, dict) and bool(payload.get("error"))


def on_post_tool_call(
    *,
    session_id: str = "",
    turn_id: str = "",
    result: Any = None,
    error_type: str | None = None,
    **_kwargs: Any,
) -> None:
    """Track failed tool calls and loop-guardrail halts, per session and per turn.

    ``turn_id`` is supplied by Hermes through ``_CallIds.hook_kwargs``. Counts
    live on the turn they belong to and the current turn is never advanced here,
    so a hook delivered late for an older turn can neither reset the live turn's
    failure count nor re-arm a halt that was already reported. Tool arguments
    and results are inspected for the failure signal only, never stored.
    """
    session_id = str(session_id or "")
    turn_id = str(turn_id or "")
    failed = bool(error_type) or _result_failed(result)
    halted = error_type == "guardrail_block"
    with _LOCK:
        session = _session(session_id)
        turn = session.turn(turn_id)
        if failed:
            turn.failures += 1
        if halted and not turn.halt_reported and not session.halt_already_reported(turn_id):
            # A halt reported on a later turn stays reported: a late redelivery
            # of the same turn's hook must not arm a second x-hermes-prev-halted,
            # whether or not the turn is still in the bounded window.
            session.pending_halt_turn = turn_id


def on_llm_request(
    *,
    request: dict[str, Any],
    base_url: Any = None,
    session_id: str = "",
    turn_id: str = "",
    platform: str = "",
    **_kwargs: Any,
) -> dict[str, Any] | None:
    """Add the five routing headers on gateway requests; leave every other request alone.

    Returns the request so Hermes adopts it; returning None here would drop the
    headers, because each callback receives a private copy of the payload.
    """
    if not is_gateway_base_url(base_url):
        return None
    session_id = str(session_id or "")
    turn_id = str(turn_id or "")
    with _LOCK:
        state = _session(session_id)
        turn = state.turn(turn_id)
        prev_halted = False
        if not turn.seen_by_middleware:
            # Only the first request of a turn can report a halt. A late request
            # for an already-observed older turn must not consume the marker:
            # the halt belongs to the turn that genuinely comes after it.
            turn.seen_by_middleware = True
            if state.pending_halt_turn and state.pending_halt_turn != turn_id and _is_task_turn(turn_id):
                prev_halted = True
                previous = state.turns.get(state.pending_halt_turn)
                if previous is not None:
                    previous.halt_reported = True
                state.note_reported_halt(state.pending_halt_turn)
                state.pending_halt_turn = ""
        failures = turn.failures
    headers = request.get("extra_headers")
    if not isinstance(headers, dict):
        headers = {}
        request["extra_headers"] = headers
    headers[HEADER_TURN_ID] = _safe_id(turn_id)
    headers[HEADER_PLATFORM] = _safe_platform(str(platform or ""))
    headers[HEADER_AGENT_SESSION] = _safe_id(session_id)
    headers[HEADER_TOOL_FAILURES] = str(failures)
    headers[HEADER_PREV_HALTED] = "1" if prev_halted else "0"
    return {"request": request}
