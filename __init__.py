"""Hermes plugin entry point: register the routing-v3 header middleware and hook."""

from __future__ import annotations

try:
    from .gateway_headers import on_llm_request, on_post_tool_call, reset_state
except ImportError:  # loaded as a standalone module with the plugin dir on sys.path
    from gateway_headers import on_llm_request, on_post_tool_call, reset_state

__all__ = ["on_llm_request", "on_post_tool_call", "register", "reset_state"]


def register(ctx):
    """Hermes calls this with the plugin context when the plugin is enabled."""
    ctx.register_middleware("llm_request", on_llm_request)
    ctx.register_hook("post_tool_call", on_post_tool_call)
