"""Unit tests for the gateway routing headers plugin (routing v3, spec section 8)."""

from __future__ import annotations

import copy

import pytest

import gateway_headers as gh

GATEWAY = "https://gateway.example.com/v1"
MARKER = "PROMPT-MARKER-9c1f4a"


@pytest.fixture(autouse=True)
def clean_state(monkeypatch):
    monkeypatch.setenv("HERMES_GATEWAY_HOST", "gateway.example.com")
    gh.reset_state()
    yield
    gh.reset_state()


def make_request(headers=None):
    return {"model": "kb-llm", "messages": [], "extra_headers": dict(headers or {})}


def call_middleware(request, *, base_url=GATEWAY, session_id="s1", turn_id="t1", platform="main"):
    return gh.on_llm_request(
        request=request, base_url=base_url, session_id=session_id, turn_id=turn_id, platform=platform
    )


def tool(*, session_id="s1", turn_id="t1", result='{"output": "ok"}', error_type=None):
    gh.on_post_tool_call(
        session_id=session_id,
        turn_id=turn_id,
        tool_name="terminal",
        args={},
        result=result,
        error_type=error_type,
    )


def test_non_gateway_request_is_untouched():
    request = make_request({"x-existing": "1"})
    before = copy.deepcopy(request)
    assert call_middleware(request, base_url="https://api.openai.com/v1") is None
    assert request == before


def test_missing_base_url_is_untouched():
    request = make_request({"x-existing": "1"})
    before = copy.deepcopy(request)
    assert call_middleware(request, base_url=None) is None
    assert request == before


def test_gateway_request_gets_all_five_headers():
    request = make_request()
    result = call_middleware(request)
    # Hermes only adopts a returned payload; a bare in-place edit is discarded.
    assert result == {"request": request}
    headers = result["request"]["extra_headers"]
    assert headers == {
        "x-hermes-turn-id": "t1",
        "x-hermes-platform": "main",
        "x-hermes-agent-session": "s1",
        "x-hermes-tool-failures": "0",
        "x-hermes-prev-halted": "0",
    }


def test_existing_extra_headers_are_preserved():
    request = make_request({"x-existing": "1", "authorization": "kept"})
    call_middleware(request)
    assert request["extra_headers"]["x-existing"] == "1"
    assert request["extra_headers"]["authorization"] == "kept"


def test_request_without_extra_headers_gets_a_dict():
    request = {"model": "kb-llm"}
    call_middleware(request)
    assert request["extra_headers"]["x-hermes-turn-id"] == "t1"


def test_gateway_host_match_ignores_case_and_port():
    request = make_request()
    call_middleware(request, base_url="https://GATEWAY.example.com:8443/v1")
    assert request["extra_headers"]["x-hermes-turn-id"] == "t1"


def test_unset_gateway_host_fails_closed(monkeypatch):
    monkeypatch.delenv("HERMES_GATEWAY_HOST", raising=False)
    assert gh.gateway_host() == ""
    request = make_request({"x-existing": "1"})
    before = copy.deepcopy(request)
    assert call_middleware(request, base_url=GATEWAY) is None
    assert request == before


def test_blank_gateway_host_fails_closed(monkeypatch):
    monkeypatch.setenv("HERMES_GATEWAY_HOST", "   ")
    assert gh.gateway_host() == ""
    request = make_request()
    assert call_middleware(request, base_url=GATEWAY) is None
    assert "x-hermes-turn-id" not in request["extra_headers"]


def test_no_hardcoded_default_gateway_host():
    assert not hasattr(gh, "DEFAULT_GATEWAY_HOST")


def test_gateway_host_env_override(monkeypatch):
    monkeypatch.setenv("HERMES_GATEWAY_HOST", "gw.example.com")
    other = make_request()
    call_middleware(other, base_url=GATEWAY)
    assert "x-hermes-turn-id" not in other["extra_headers"]
    request = make_request()
    call_middleware(request, base_url="https://gw.example.com/v1")
    assert request["extra_headers"]["x-hermes-turn-id"] == "t1"


def test_tool_failures_accumulate_within_a_turn():
    tool()  # clean result, not a failure
    tool(result='{"error": "boom"}')
    tool(error_type="timeout")
    request = make_request()
    call_middleware(request)
    assert request["extra_headers"]["x-hermes-tool-failures"] == "2"


def test_non_json_and_nested_error_results_are_not_failures():
    tool(result="plain text, not JSON")
    tool(result='{"output": {"error": "nested does not count"}}')
    request = make_request()
    call_middleware(request)
    assert request["extra_headers"]["x-hermes-tool-failures"] == "0"


def test_dict_result_with_top_level_error_counts():
    tool(result={"error": "boom"})
    request = make_request()
    call_middleware(request)
    assert request["extra_headers"]["x-hermes-tool-failures"] == "1"


def test_failure_count_resets_on_a_new_turn():
    tool(result='{"error": "boom"}')
    tool(result='{"error": "boom again"}')
    first = make_request()
    call_middleware(first, turn_id="t1")
    assert first["extra_headers"]["x-hermes-tool-failures"] == "2"

    second = make_request()
    call_middleware(second, turn_id="t2")
    assert second["extra_headers"]["x-hermes-tool-failures"] == "0"

    tool(turn_id="t2", result='{"error": "new turn failure"}')
    third = make_request()
    call_middleware(third, turn_id="t2")
    assert third["extra_headers"]["x-hermes-tool-failures"] == "1"


def test_prev_halted_is_sent_once_on_the_next_turn():
    tool(error_type="guardrail_block")
    same_turn = make_request()
    call_middleware(same_turn, turn_id="t1")
    assert same_turn["extra_headers"]["x-hermes-prev-halted"] == "0"

    next_turn = make_request()
    call_middleware(next_turn, turn_id="t2")
    assert next_turn["extra_headers"]["x-hermes-prev-halted"] == "1"

    later_turn = make_request()
    call_middleware(later_turn, turn_id="t3")
    assert later_turn["extra_headers"]["x-hermes-prev-halted"] == "0"


def test_other_error_types_do_not_set_prev_halted():
    tool(error_type="timeout")
    request = make_request()
    call_middleware(request, turn_id="t2")
    assert request["extra_headers"]["x-hermes-prev-halted"] == "0"


def test_sessions_are_isolated():
    tool(session_id="other", result='{"error": "boom"}')
    request = make_request()
    call_middleware(request, session_id="s1")
    assert request["extra_headers"]["x-hermes-tool-failures"] == "0"


def test_late_halt_from_an_older_turn_is_not_reported_twice():
    tool(turn_id="t1", error_type="guardrail_block")
    next_turn = make_request()
    call_middleware(next_turn, turn_id="t2")
    assert next_turn["extra_headers"]["x-hermes-prev-halted"] == "1"

    tool(turn_id="t1", error_type="guardrail_block")  # late delivery of the old turn's hook
    later_turn = make_request()
    call_middleware(later_turn, turn_id="t3")
    assert later_turn["extra_headers"]["x-hermes-prev-halted"] == "0"


def test_late_failure_does_not_reset_the_current_turn_count():
    call_middleware(make_request(), turn_id="t1")
    call_middleware(make_request(), turn_id="t2")
    tool(turn_id="t2", result='{"error": "a"}')
    tool(turn_id="t2", result='{"error": "b"}')
    tool(turn_id="t1", result='{"error": "late"}')
    request = make_request()
    call_middleware(request, turn_id="t2")
    assert request["extra_headers"]["x-hermes-tool-failures"] == "2"


def test_late_request_for_an_older_turn_does_not_consume_the_halt():
    call_middleware(make_request(), turn_id="t1")
    call_middleware(make_request(), turn_id="t2")
    tool(turn_id="t2", error_type="guardrail_block")

    late = make_request()
    call_middleware(late, turn_id="t1")
    assert late["extra_headers"]["x-hermes-prev-halted"] == "0"

    following = make_request()
    call_middleware(following, turn_id="t3")
    assert following["extra_headers"]["x-hermes-prev-halted"] == "1"


def test_side_question_does_not_consume_the_halt():
    tool(turn_id="t1", error_type="guardrail_block")
    side = make_request()
    call_middleware(side, turn_id="t1:side_question")
    assert side["extra_headers"]["x-hermes-prev-halted"] == "0"

    next_turn = make_request()
    call_middleware(next_turn, turn_id="t2")
    assert next_turn["extra_headers"]["x-hermes-prev-halted"] == "1"

    later = make_request()
    call_middleware(later, turn_id="t3")
    assert later["extra_headers"]["x-hermes-prev-halted"] == "0"


def test_empty_turn_id_does_not_consume_the_halt():
    tool(turn_id="t1", error_type="guardrail_block")
    auxiliary = make_request()
    call_middleware(auxiliary, turn_id="")
    assert auxiliary["extra_headers"]["x-hermes-prev-halted"] == "0"

    next_turn = make_request()
    call_middleware(next_turn, turn_id="t2")
    assert next_turn["extra_headers"]["x-hermes-prev-halted"] == "1"


def test_no_prompt_text_reaches_a_header():
    gh.on_post_tool_call(
        session_id="s1",
        turn_id="t1",
        tool_name="terminal",
        args={"command": MARKER},
        result='{"error": "' + MARKER + '"}',
        error_type=None,
    )
    request = make_request()
    call_middleware(request)
    assert request["extra_headers"]["x-hermes-tool-failures"] == "1"
    for key, value in request["extra_headers"].items():
        assert MARKER not in str(value), key


def test_successful_terminal_result_shape_does_not_count_as_failure():
    # tools/terminal_tool_result.py always ships the error key: None on success.
    # Presence of the key is not the failure signal; a truthy value is.
    tool(result='{"output": "ok", "exit_code": 0, "error": null, "cwd": "/tmp"}')
    tool(result={"output": "ok", "exit_code": 0, "error": None})
    request = make_request()
    call_middleware(request)
    assert request["extra_headers"]["x-hermes-tool-failures"] == "0"


def test_failed_terminal_result_shape_counts():
    tool(result='{"output": "boom", "exit_code": 1, "error": "Command failed", "hint": "check the path"}')
    request = make_request()
    call_middleware(request)
    assert request["extra_headers"]["x-hermes-tool-failures"] == "1"


def test_header_values_are_printable_ascii_and_bounded():
    long_id = "x" * 300
    for bad in ("töurn", "a\r\nb", "c\x00d", long_id, long_id + ":side_question", "p" * 300):
        request = make_request()
        call_middleware(request, turn_id=bad, session_id=bad, platform=bad)
        for key, value in request["extra_headers"].items():
            assert value.isascii() and value.isprintable(), key
            assert len(value) <= 255, key


def test_long_ids_hash_stably_and_keep_the_side_suffix():
    long_id = "y" * 300
    first = make_request()
    call_middleware(first, turn_id=long_id)
    second = make_request()
    call_middleware(second, turn_id=long_id)
    assert first["extra_headers"]["x-hermes-turn-id"] == second["extra_headers"]["x-hermes-turn-id"]
    assert len(first["extra_headers"]["x-hermes-turn-id"]) == 32

    suffixed = make_request()
    call_middleware(suffixed, turn_id=long_id + ":side_question")
    assert suffixed["extra_headers"]["x-hermes-turn-id"].endswith(":side_question")
    assert len(suffixed["extra_headers"]["x-hermes-turn-id"]) == 32 + len(gh.SIDE_QUESTION_SUFFIX)


def test_lookalike_hosts_are_rejected():
    for base in (
        "https://evil-gateway.example.com/v1",
        "https://gateway.example.com.evil.example/v1",
        "https://sub.gateway.example.com/v1",
    ):
        request = make_request()
        assert call_middleware(request, base_url=base) is None
        assert "x-hermes-turn-id" not in request["extra_headers"]


def test_session_map_bounded_by_least_recently_used(monkeypatch):
    monkeypatch.setattr(gh, "MAX_SESSIONS", 2)
    for sid in ("a", "b", "c", "d"):
        gh.on_post_tool_call(session_id=sid, turn_id="t", result='{"error": "x"}')
    with gh._LOCK:
        keys = list(gh._STATE)
        failures = {sid: gh._STATE[sid].turns["t"].failures for sid in keys}
    assert keys == ["c", "d"]
    assert failures == {"c": 1, "d": 1}


def test_late_duplicate_halt_for_an_evicted_turn_cannot_rearm():
    # t1 halts, the halt is reported on t2, then t1 falls out of the 16-turn
    # window and a late duplicate of its hook arrives.
    tool(turn_id="t1", error_type="guardrail_block")
    next_turn = make_request()
    call_middleware(next_turn, turn_id="t2")
    assert next_turn["extra_headers"]["x-hermes-prev-halted"] == "1"

    for n in range(3, 20):  # 17 more turns push t1 out of the window
        gh.on_post_tool_call(session_id="s1", turn_id=f"t{n}", result='{"output": "ok"}')

    tool(turn_id="t1", error_type="guardrail_block")  # late duplicate, turn evicted

    following = make_request()
    call_middleware(following, turn_id="t20")
    assert following["extra_headers"]["x-hermes-prev-halted"] == "0"


def test_reported_halt_memory_is_bounded(monkeypatch):
    monkeypatch.setattr(gh, "MAX_REPORTED_HALTS", 3)
    for n in range(6):
        gh.on_post_tool_call(session_id="s1", turn_id=f"h{n}", error_type="guardrail_block")
        gh.on_llm_request(request=make_request(), base_url=GATEWAY, session_id="s1", turn_id=f"r{n}")
    with gh._LOCK:
        state = gh._STATE["s1"]
        assert state.pending_halt_turn == ""
        assert list(state.reported_halts) == ["h3", "h4", "h5"]
