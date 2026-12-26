"""Property-based tests for the plugin's real logic: id/platform sanitising,
gateway host matching, tool-result failure parsing, and the middleware
invariants (headers present, wire-safe, one-shot halt, bounded state)."""

from __future__ import annotations

import copy
import json
import string

import pytest
from hypothesis import assume, given
from hypothesis import strategies as st

import gateway_headers as gh

GATEWAY_HOST = "gateway.example.com"
GATEWAY = f"https://{GATEWAY_HOST}/v1"

# Header-safe characters: printable ASCII with no surrounding-space ambiguity.
HEADER_CHARS = st.characters(min_codepoint=32, max_codepoint=126)

# Simple DNS-looking labels and joined hosts for URL matching.
LABEL = st.from_regex(r"[a-z0-9]([a-z0-9-]{0,8}[a-z0-9])?", fullmatch=True)
HOST = st.lists(LABEL, min_size=2, max_size=4).map(".".join)


@pytest.fixture(autouse=True)
def clean_state(monkeypatch):
    monkeypatch.setenv(gh.ENV_GATEWAY_HOST, GATEWAY_HOST)
    gh.reset_state()
    yield
    gh.reset_state()


def make_request(headers=None):
    return {"model": "m", "messages": [], "extra_headers": dict(headers or {})}


# ---------------------------------------------------------------------------
# _safe_id: wire-safe header values for turn and session ids
# ---------------------------------------------------------------------------


@given(st.text(max_size=300))
def test_safe_id_is_always_ascii_printable_and_bounded(value):
    out = gh._safe_id(value)
    assert out.isascii() and out.isprintable()
    assert len(out) <= gh.MAX_HEADER_VALUE


@given(st.text(alphabet=HEADER_CHARS, max_size=gh.MAX_ID_CHARS))
def test_safe_id_passes_short_clean_ids_through_unchanged(value):
    assert gh._safe_id(value) == value


@given(st.text(max_size=300))
def test_safe_id_is_idempotent(value):
    once = gh._safe_id(value)
    assert gh._safe_id(once) == once


@given(st.text(max_size=300))
def test_safe_id_is_stable(value):
    assert gh._safe_id(value) == gh._safe_id(copy.copy(value) if isinstance(value, str) else value)


@given(st.text(min_size=1, max_size=200))
def test_safe_id_keeps_the_side_question_suffix(value):
    out = gh._safe_id(value + gh.SIDE_QUESTION_SUFFIX)
    assert out.endswith(gh.SIDE_QUESTION_SUFFIX)


@given(st.text(max_size=300))
def test_safe_id_hash_form_is_a_hex_prefix(value):
    assume(not (value.isascii() and value.isprintable() and len(value) <= gh.MAX_ID_CHARS))
    out = gh._safe_id(value)
    body = out[: -len(gh.SIDE_QUESTION_SUFFIX)] if out.endswith(gh.SIDE_QUESTION_SUFFIX) else out
    assert len(body) == 32
    assert all(c in string.hexdigits.lower() for c in body)


# ---------------------------------------------------------------------------
# _safe_platform: platform strings
# ---------------------------------------------------------------------------


@given(st.text(max_size=400))
def test_safe_platform_is_ascii_printable_and_bounded(value):
    out = gh._safe_platform(value)
    assert all(32 <= ord(ch) <= 126 for ch in out)
    assert len(out) <= gh.MAX_HEADER_VALUE


@given(st.text(alphabet=HEADER_CHARS, max_size=gh.MAX_HEADER_VALUE))
def test_safe_platform_passes_clean_values_through(value):
    assert gh._safe_platform(value) == value


@given(st.text(max_size=400))
def test_safe_platform_is_idempotent(value):
    assert gh._safe_platform(gh._safe_platform(value)) == gh._safe_platform(value)


# ---------------------------------------------------------------------------
# is_gateway_base_url / gateway_host: matching and env handling
# ---------------------------------------------------------------------------


# Env vars cannot carry null bytes or lone surrogates, so the strategy
# excludes exactly what os.environ itself would refuse.
@given(st.text(alphabet=st.characters(blacklist_categories=("Cs",), blacklist_characters="\x00"), max_size=100))
def test_gateway_host_env_is_trimmed_and_lowered(value):
    import os

    saved = os.environ.get(gh.ENV_GATEWAY_HOST)
    os.environ[gh.ENV_GATEWAY_HOST] = value
    try:
        assert gh.gateway_host() == value.strip().lower()
    finally:
        if saved is None:
            del os.environ[gh.ENV_GATEWAY_HOST]
        else:
            os.environ[gh.ENV_GATEWAY_HOST] = saved


@given(HOST, st.sampled_from(["http", "https"]), st.one_of(st.none(), st.integers(min_value=1, max_value=65535)))
def test_gateway_matches_any_url_with_the_configured_host(host, scheme, port):
    # Case, scheme, port and path must not matter; only the hostname is compared.
    assume(host != GATEWAY_HOST)
    port_part = f":{port}" if port is not None else ""
    url = f"{scheme}://{host.upper()}{port_part}/some/path"
    import os

    os.environ[gh.ENV_GATEWAY_HOST] = host
    try:
        assert gh.is_gateway_base_url(url) is True
    finally:
        os.environ[gh.ENV_GATEWAY_HOST] = GATEWAY_HOST


@given(HOST)
def test_gateway_never_matches_a_different_host(host):
    assume(host != GATEWAY_HOST)
    # A suffix or prefix of a different host must not match the configured one.
    assert gh.is_gateway_base_url(f"https://{host}.other.example/v1") is False
    assert gh.is_gateway_base_url(f"https://prefix.{host}/v1") is False


@given(st.one_of(st.none(), st.integers(), st.booleans(), st.lists(st.text()), st.binary(), st.text()))
def test_gateway_rejects_non_string_and_empty_base_urls(value):
    assert gh.is_gateway_base_url(value) is False


@given(st.text(max_size=200))
def test_gateway_matching_never_raises_on_any_string(value):
    result = gh.is_gateway_base_url(value)
    assert isinstance(result, bool)


# ---------------------------------------------------------------------------
# _result_failed: the tool-result failure signal
# ---------------------------------------------------------------------------


@given(st.text(max_size=80))
def test_string_results_agree_with_json_parse(value):
    """A string payload counts as failed exactly when it parses to a dict
    with a truthy top-level ``error``; unparseable strings never fail."""
    out = gh._result_failed(value)
    assert out is True or out is False
    try:
        parsed = json.loads(value)
    except ValueError:
        assert out is False
    else:
        assert out is (isinstance(parsed, dict) and bool(parsed.get("error")))


@given(st.one_of(st.none(), st.booleans(), st.integers(), st.text(), st.lists(st.integers())))
def test_non_dict_payloads_never_fail(payload):
    assert gh._result_failed(payload) is False


@given(st.text(min_size=1), st.dictionaries(st.text(), st.integers(), max_size=3))
def test_top_level_truthy_error_counts_and_nested_does_not(error, extra):
    payload = dict(extra)
    payload["error"] = error
    assert gh._result_failed(payload) is True
    assert gh._result_failed(json.dumps(payload)) is True
    nested = {"output": {"error": error}}
    assert gh._result_failed(nested) is False


@given(st.one_of(st.none(), st.just(0), st.just(False), st.just("")))
def test_falsy_top_level_error_does_not_count(error):
    assert gh._result_failed({"output": "ok", "exit_code": 0, "error": error}) is False


# ---------------------------------------------------------------------------
# on_llm_request: middleware invariants
# ---------------------------------------------------------------------------


@given(st.text(max_size=80), st.text(max_size=80), st.text(max_size=80))
def test_gateway_request_always_gets_the_five_safe_headers(session_id, turn_id, platform):
    request = make_request({"x-existing": "keep"})
    result = gh.on_llm_request(
        request=request, base_url=GATEWAY, session_id=session_id, turn_id=turn_id, platform=platform
    )
    assert result == {"request": request}
    headers = request["extra_headers"]
    assert headers["x-existing"] == "keep"
    assert set(gh.HEADER_NAMES) <= set(headers)
    for name in gh.HEADER_NAMES:
        value = headers[name]
        assert value.isascii() and value.isprintable(), name
        assert len(value) <= 255, name
    assert headers[gh.HEADER_TOOL_FAILURES].isdigit()
    assert headers[gh.HEADER_PREV_HALTED] in ("0", "1")


@given(HOST)
def test_non_gateway_requests_are_returned_untouched(host):
    assume(host != GATEWAY_HOST)
    request = make_request({"x-existing": "1"})
    before = copy.deepcopy(request)
    result = gh.on_llm_request(request=request, base_url=f"https://{host}.example.net/v1")
    assert result is None
    assert request == before


@given(st.lists(st.booleans(), min_size=0, max_size=20))
def test_tool_failures_header_equals_the_failure_count(failed_flags):
    gh.reset_state()
    for failed in failed_flags:
        if failed:
            gh.on_post_tool_call(session_id="s", turn_id="t", result='{"error": "boom"}')
        else:
            gh.on_post_tool_call(session_id="s", turn_id="t", result='{"output": "ok"}')
    request = make_request()
    gh.on_llm_request(request=request, base_url=GATEWAY, session_id="s", turn_id="t")
    assert request["extra_headers"][gh.HEADER_TOOL_FAILURES] == str(sum(failed_flags))


@given(st.integers(min_value=1, max_value=8), st.integers(min_value=0, max_value=30))
def test_a_halt_is_reported_as_1_exactly_once_on_later_turns(halt_count, extra_turns):
    # Any number of halts on turn t1 arm one pending marker; the first
    # following task turn consumes it and later turns see 0.
    gh.reset_state()
    for _ in range(halt_count):
        gh.on_post_tool_call(session_id="s", turn_id="t1", error_type="guardrail_block")
    ones = 0
    for n in range(2, 2 + extra_turns + 1):
        request = make_request()
        gh.on_llm_request(request=request, base_url=GATEWAY, session_id="s", turn_id=f"t{n}")
        ones += request["extra_headers"][gh.HEADER_PREV_HALTED] == "1"
    assert ones == 1


@given(st.lists(st.text(alphabet=string.ascii_letters, max_size=12), min_size=1, max_size=10))
def test_state_stays_bounded_under_many_sessions(session_ids):
    gh.reset_state()
    for sid in session_ids:
        gh.on_post_tool_call(session_id=sid, turn_id="t", result='{"error": "x"}')
    with gh._LOCK:
        assert len(gh._STATE) <= gh.MAX_SESSIONS


@given(st.integers(min_value=0, max_value=40))
def test_turn_window_per_session_stays_bounded(turns):
    gh.reset_state()
    assume(turns >= 1)
    for n in range(turns):
        gh.on_post_tool_call(session_id="s", turn_id=f"t{n}", result='{"output": "ok"}')
    with gh._LOCK:
        assert len(gh._STATE["s"].turns) <= gh.MAX_TURNS_PER_SESSION


@given(st.text(alphabet=string.ascii_uppercase, min_size=6))
def test_tool_arguments_and_results_never_reach_a_header(marker):
    gh.reset_state()
    gh.on_post_tool_call(
        session_id="s1",
        turn_id="t1",
        tool_name="terminal",
        args={"command": marker, "note": marker},
        result=json.dumps({"output": marker, "error": marker}),
        error_type=None,
    )
    request = make_request()
    gh.on_llm_request(request=request, base_url=GATEWAY, session_id="s1", turn_id="t1", platform="main")
    for name, value in request["extra_headers"].items():
        assert marker not in value, name
