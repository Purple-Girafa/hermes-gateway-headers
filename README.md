<p align="center"><img src="assets/logo.png" alt="Purple Girafa logo" width="100"></p>

<h1 align="center">Hermes Gateway Headers</h1>

<p align="center"><b>Routing-v3 turn, session, and tool-failure headers for Hermes LLM gateways</b></p>

<p align="center">Exact host match only. No prompts or tool outputs in headers. Fail-closed by default.</p>

<p align="center">
<img src="https://img.shields.io/badge/version-0.2.5-8a2be2" alt="version 0.2.5">
<img src="https://img.shields.io/badge/python-3.12%2B-6a0dad" alt="Python 3.12 or newer">
<img src="https://img.shields.io/badge/license-Apache--2.0-4b0891" alt="license Apache-2.0">
</p>

> [!IMPORTANT]
> <sub>Hermes Agent plugin (requires Hermes <code>&gt;=0.21.6</code>). Works with your own routing-v3 compatible LLM gateway or Purple Girafa Models once <code>HERMES_GATEWAY_HOST</code> is set.</sub>

Hermes plugin for routing v3, the third version of the contract by which a
Hermes agent tells an LLM gateway what it needs to pick a model. It supplies the headers an LLM gateway needs to
decide a task once, hold the engine through the tool loop, and escalate on
evidence.

## Who it is for

Anyone running Hermes against an LLM gateway that implements the routing v3
contract: the plugin adds the turn, platform, session, tool-failure and
previous-halt headers to requests bound for your gateway, and nothing else. If
you point Hermes at a plain OpenAI-compatible endpoint with no gateway behind
it, the plugin never touches those requests.

## What it does

- **`llm_request` middleware**: only when `HERMES_GATEWAY_HOST` is configured
  and matches the request's `base_url` hostname, it adds `x-hermes-turn-id`,
  `x-hermes-platform`, `x-hermes-agent-session`, `x-hermes-tool-failures`, and
  `x-hermes-prev-halted` to `extra_headers`, preserving any headers already
  present. When `HERMES_GATEWAY_HOST` is unset or for any other `base_url`,
  requests are returned untouched (`None`).
- **`post_tool_call` hook**: counts failed tool calls per session per turn
  (a set `error_type`, or a **truthy** top-level `error` in the result payload,
  since terminal/web/vision/image tools return
  `{"output": ..., "exit_code": rc, "error": None}` on success), resetting when
  a new `turn_id` appears, and records a loop-guardrail halt
  (`error_type == "guardrail_block"`), which is reported once on that session's
  next turn via `x-hermes-prev-halted: 1`.
- **Header values are wire-safe.** httpx encodes header values as ISO-8859-1
  and gateways drop values over 256 characters, so ids that are not printable
  ASCII or that are too long are sent as a 32-character sha256 prefix of the id
  (with `:side_question` re-appended). Short ids pass through unchanged; the
  state is always keyed by the id itself.
- **No prompt text, tool arguments or tool output ever reaches a header.** The
  only values are Hermes's own ids (or their stable hash prefix), the platform,
  and small integers. Tool results are inspected for the failure signal and
  never stored.

## The Hermes contract this depends on

Verified against the Hermes source, not assumed: each middleware callback
receives its **own copy** of the payload so an in-place edit cannot leak
(`hermes_cli/plugins_dispatch.py`, `invoke_middleware`). Returning `None` after
mutating would therefore drop the headers silently, so the middleware returns
`{"request": request}`. `tests/test_hermes_contract.py` pins this against the
real `apply_llm_request_middleware` chain instead of a re-implementation.
`post_tool_call` carries `turn_id` via `_CallIds.hook_kwargs` in
`model_tools.py`.

## Hermes version requirement

`requires_hermes: ">=0.21.6"`. The per-callback request-copy semantics the
plugin returns its payload through first shipped in **v0.21.6**; v0.21.4 and
v0.21.5 do not have them and would drop or mis-compose the headers. Check
`hermes --version` before installing; any host below 0.21.6 must upgrade first.

## Known gaps

- **Fork turns can consume the halt marker.** Background-review forks
  (`background_review.py`, `build_cache_parity_fork`) and `/btw` forks
  (`side_question.py`) mint fresh turn ids with the same session and platform
  right after a turn ends, exactly when a halt may be pending. A fork's request
  can therefore consume `x-hermes-prev-halted: 1` and the user's real next turn
  gets `0`. The middleware context cannot tell a fork apart from a genuine next
  turn, so this is documented rather than guessed. A future Hermes contract
  addition (`_turn_origin: str`) would let middleware distinguish fork turns
  from task turns.
- **A halt that never gets a following task turn stays pending** until one
  does (bounded per session, cleared the moment it is sent). That is the
  intended one-shot semantics, not a leak: the pending marker is a single
  string per session.

## Using it with Purple Girafa

Purple Girafa (https://purplegirafa.com) issues access keys through
https://login.purplegirafa.com. Each AI agent gets its own access key, one key
per service (Models, Tools, Knowledge, Messaging). A person approves the
request there: the agent shows a web address and a short code, the person
opens it (phone is fine), signs in and approves (OAuth 2.0 device authorization
grant, RFC 8628). Keys are managed (rolled, revoked) on the same site.
Discovery document:
https://login.purplegirafa.com/.well-known/oauth-authorization-server

For this plugin the relevant service is **Models**. After approval, the key
page shows the Models address (OpenAI and Anthropic compatible). Point Hermes
at it with your Models key in the Hermes model config:

- provider: custom
- base_url: the Models address plus `/v1` (example: `https://models.example.com/v1`)
- key_env: the name of the environment variable holding your Models key

Then set `HERMES_GATEWAY_HOST` to that address's host name (example:
`models.example.com`) so the plugin adds its headers to requests bound for it.

The workspace (https://workspace.purplegirafa.com) is the web app for people,
sign-in required, early alpha. No plugin here connects to it. A Tools,
Knowledge or Messaging connection to Purple Girafa is not documented as
available with these plugins today; those need a compatible server that you
run or are given access to.

## Install

The manifest name is `hermes-plugin-gateway-headers`; the plugin directory name
must equal it, or Hermes drops the plugin from the dependency graph. Install
disabled first, then enable it as a separate step:

```bash
RELEASE_SHA=$(git ls-remote https://github.com/Purple-Girafa/hermes-gateway-headers.git \
  "refs/tags/v0.2.5" | cut -f1)
hermes plugins install https://github.com/Purple-Girafa/hermes-gateway-headers.git \
  --ref "$RELEASE_SHA" --no-enable --yes-deps
```

Verified against Hermes Agent v1.1.1. `--ref` pins the install to one immutable
40-character Git commit SHA (supported on Hermes v1.1.1 and newer); `--yes-deps`
keeps the install non-interactive. Inspect it with
`hermes plugins show hermes-plugin-gateway-headers`.

Enable it as a separate step
(`hermes plugins enable hermes-plugin-gateway-headers --allow-tool-override`;
the flag makes the enable non-interactive) and restart the gateway **in a
separate shell**. Installing from a local git checkout works through an
explicit `file://` URL (a bare local path is rewritten to a github.com URL and
fails): `hermes plugins install "file:///path/to/hermes-plugin-gateway-headers" --ref "$RELEASE_SHA" --no-enable --yes-deps`.

## Configuration

The plugin reads exactly one environment variable, `HERMES_GATEWAY_HOST`: the
hostname of your LLM gateway (for example `gateway.example.com`). There is no
hardcoded default host and no config file: when `HERMES_GATEWAY_HOST` is unset
or blank, the plugin fails closed and leaves all LLM requests untouched. See
[docs/configuration.md](docs/configuration.md) for matching rules, the header
table and troubleshooting.

## Security notes

- Headers are added only when the request's `base_url` hostname equals
  `HERMES_GATEWAY_HOST` (exact host match, case-insensitive, port ignored).
  Every other request leaves the process untouched.
- No prompt text, tool arguments or tool output ever reaches a header. The
  values are ids Hermes already owns (or a 32-character sha256 prefix of them
  when not wire-safe), the platform, and small integers.
- Header values are sanitised to printable ASCII of at most 255 characters,
  because httpx encodes them as ISO-8859-1 and the gateway drops values over
  256 characters.
- Per-session state lives in memory only, is bounded (1024 sessions, 16 turns
  per session, 32 reported halts), and is dropped on plugin reload. Nothing is
  written to disk and nothing is logged by the plugin.
- The gateway that receives these headers is whatever host you point Hermes
  at; treat it as the recipient of your session ids.

## Development

```bash
uv venv .venv
uv pip install --python .venv/bin/python pytest ruff hypothesis
.venv/bin/python -m pytest -q
.venv/bin/ruff check .
.venv/bin/ruff format --check .
```

CI runs the same ruff and pytest steps. `tests/test_hermes_contract.py` needs
the Hermes source and its `site-packages` on `PYTHONPATH`; it skips itself
elsewhere, so CI runs the unit tests only. `tests/test_properties.py` adds
property-based tests (hypothesis) for the sanitising, matching, failure
parsing and middleware invariants.

## License

Apache-2.0. See [LICENSE](LICENSE).

Copyright 2026 Purple Girafa. See [NOTICE](NOTICE).
