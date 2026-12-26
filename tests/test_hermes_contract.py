"""Pin the plugin against the real Hermes middleware chain, not a re-implementation.

Skipped where Hermes is not importable (CI); run on a host with the Hermes source.
"""

from __future__ import annotations

import pytest

middleware = pytest.importorskip("hermes_cli.middleware")
plugins = pytest.importorskip("hermes_cli.plugins")
gh = pytest.importorskip("gateway_headers")

GATEWAY = "https://gateway.example.com/v1"


@pytest.fixture(autouse=True)
def clean_state(monkeypatch):
    monkeypatch.setenv("HERMES_GATEWAY_HOST", "gateway.example.com")
    gh.reset_state()
    yield
    gh.reset_state()


def test_returned_payload_is_what_hermes_sends():
    """Each callback gets a private copy, so the headers must come back in the payload."""
    manager = plugins._delivery_manager()
    callbacks = manager._middleware.setdefault("llm_request", [])
    callbacks.append(gh.on_llm_request)
    try:
        request = {"model": "kb-llm", "messages": [], "extra_headers": {"x-existing": "1"}}
        result = middleware.apply_llm_request_middleware(
            request,
            task_id="task",
            turn_id="turn-1",
            session_id="session-1",
            platform="main",
            base_url=GATEWAY,
            api_call_count=1,
        )
        headers = result.payload["extra_headers"]
        assert headers["x-hermes-turn-id"] == "turn-1"
        assert headers["x-hermes-agent-session"] == "session-1"
        assert headers["x-hermes-tool-failures"] == "0"
        assert headers["x-hermes-prev-halted"] == "0"
        assert headers["x-existing"] == "1"
        # Hermes adopted our returned payload and recorded the replacement...
        assert result.changed is True
        assert result.trace == [{"source": "plugin"}]
        # ...while the caller's own dict was never touched (per-callback isolation).
        assert request["extra_headers"] == {"x-existing": "1"}
    finally:
        callbacks.remove(gh.on_llm_request)
