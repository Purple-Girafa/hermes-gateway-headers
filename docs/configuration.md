# Configuration reference

The plugin has exactly one setting. This page documents every value the code
reads, the matching rules, the headers it adds, the hard-coded limits, and
troubleshooting.

## HERMES_GATEWAY_HOST

The only configuration the plugin reads (`gateway_headers.py`,
`ENV_GATEWAY_HOST`). It names the LLM gateway that should receive the routing
headers.

| Property | Value |
| --- | --- |
| Required | Yes. Unset, blank or whitespace-only means the plugin does nothing. |
| Format | A bare host name, for example `models.example.com`. Not a URL. |
| Matching | Exact host-name comparison, case-insensitive. |
| Default | None. There is no hardcoded fallback host. |

### Matching rules (from the code)

- The configured value is trimmed and lowercased (`gateway_host()`).
- The request's `base_url` is parsed with `urllib.parse.urlsplit`; only its
  hostname is compared, lowercased. Scheme, port, path, query and fragment in
  `base_url` are ignored. So `https://Gateway.Example.com:8443/v1` matches a
  configured `gateway.example.com`.
- The match is exact: `gateway.example.com.evil.example` and
  `sub.gateway.example.com` do not match a configured `gateway.example.com`.
- A `base_url` that is not a string, is blank, or fails to parse (for example
  an invalid port) never matches; `is_gateway_base_url()` returns `False`
  instead of raising.
- When the configured value is empty, every request is left untouched
  (fail closed).

## Wiring up a Purple Girafa Models key

Purple Girafa issues access keys at https://login.purplegirafa.com (device
approval by a person, one key per service). This plugin concerns the Models
service:

1. Request a Models key. A person approves the request on the login site; the
   key page then shows the Models address (OpenAI and Anthropic compatible).
2. Put the key in an environment variable of your choosing, for example
   `PG_MODELS_KEY`.
3. In the Hermes model config for that provider: provider `custom`,
   `base_url` set to the Models address plus `/v1` (example:
   `https://models.example.com/v1`), and `key_env` set to
   `PG_MODELS_KEY` (the variable name, not the value).
4. Set `HERMES_GATEWAY_HOST` to the host name of the Models address
   (example: `models.example.com`), in the environment of the Hermes process.

The workspace (https://workspace.purplegirafa.com) is the web app for people,
sign-in required, early alpha; nothing in this plugin connects to it. Tools,
Knowledge and Messaging connections to Purple Girafa are not documented as
available with these plugins today; those need a compatible server that you
run or are given access to.

## Headers the plugin adds

Only on requests whose `base_url` host equals `HERMES_GATEWAY_HOST`:

| Header | Value |
| --- | --- |
| `x-hermes-turn-id` | The turn id, or a 32-character sha256 prefix when it is not short printable ASCII. The `:side_question` suffix is preserved. |
| `x-hermes-platform` | The platform name, non-printable characters replaced with `_`, truncated to 255 characters. |
| `x-hermes-agent-session` | The session id, same hashing rule as the turn id. |
| `x-hermes-tool-failures` | Failed tool calls counted on this turn so far, as a decimal integer. |
| `x-hermes-prev-halted` | `1` when the previous task turn of this session ended in a loop-guardrail halt that has not been reported yet, otherwise `0`. |

Existing `extra_headers` entries are preserved.

## Hard-coded limits (not configurable)

These are module constants in `gateway_headers.py`, not settings. They bound
memory and keep values wire-safe; change them in the source only if you
understand the comments around them.

| Constant | Value | Purpose |
| --- | --- | --- |
| `MAX_SESSIONS` | 1024 | Least-recently-used bound on the session map. |
| `MAX_TURNS_PER_SESSION` | 16 | Turns remembered per session. |
| `MAX_REPORTED_HALTS` | 32 | Reported halts remembered per session, so a late duplicate hook cannot re-arm a halt. |
| `MAX_HEADER_VALUE` | 255 | Upper bound for any header value (the gateway drops values over 256 characters). |
| `MAX_ID_CHARS` | 128 | Ids longer than this are replaced by their 32-character sha256 prefix. |

State is kept in memory only and is dropped by `reset_state()` (used by tests
and on plugin reload). Nothing is written to disk and nothing is logged.

## Troubleshooting

### No headers reach the gateway

Check, in order:

1. `HERMES_GATEWAY_HOST` is exported in the environment of the Hermes process
   (not just your shell), and is not blank.
2. The value is a bare host name that equals the `base_url` host exactly
   (case-insensitive, port ignored). Subdomains and lookalikes do not match.
3. The plugin is enabled (`hermes plugins list`) and the plugin directory name
   equals the manifest name `hermes-plugin-gateway-headers`; Hermes drops a
   plugin whose directory name differs.
4. Hermes is at least 0.21.6 (`hermes --version`). Older versions lack the
   per-callback request-copy semantics this plugin relies on.

### x-hermes-prev-halted is always 0

- The marker arms only for `error_type == "guardrail_block"` on a tool call.
  Other error types only increase the failure count.
- The marker is consumed by the first following task turn of the same session.
  Auxiliary calls with an empty turn id and ids ending in `:side_question` do
  not consume it.
- A fork turn (background review, `/btw`) can consume the marker; see Known
  gaps in the README.

### Tests

- `tests/test_plugin.py`: unit tests, no external dependencies beyond pytest.
- `tests/test_properties.py`: property-based tests, needs hypothesis
  (`uv pip install hypothesis`).
- `tests/test_hermes_contract.py`: pins the plugin against the real Hermes
  middleware chain. It skips itself unless the Hermes source and its
  `site-packages` are importable, so a plain checkout runs the other two.
