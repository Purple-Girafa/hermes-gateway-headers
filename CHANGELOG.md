# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

## [0.2.5] - 2026-12-26

### Fixed
- Declared `provides_middleware: [llm_request]` in `plugin.yaml` and removed the stale comment claiming Hermes has no `provides_middleware` field; `hermes plugins validate` on Hermes Agent v1.1.1 now passes.
- README: replaced the stale Hermes v0.19.0 install wording with the verified Hermes Agent v1.1.1 install flow (`--ref <40-char-sha>` pinning, `--no-enable`, `--yes-deps`, `hermes plugins show`, `enable --allow-tool-override`, `file://` URL for local git checkouts).
- README: corrected the `file://` install example to use the manifest directory name `hermes-plugin-gateway-headers` (the README's own rule: the plugin directory name must equal the manifest name).

## [0.2.4] - 2026-12-26

### Fixed
- README: replaced the invalid `--ref` install flag with the verified Hermes v0.19.0 install command; documented `--allow-tool-override` for non-interactive enable and local-path install for version pinning.

## [0.2.3] - 2026-12-26

### Changed
- Normalized the public GitHub repository name to `Purple-Girafa/hermes-gateway-headers`, updated the README install URL, `NOTICE`, and version metadata.

## [0.2.2] - 2026-12-26

### Fixed
- Replace paraphrased `LICENSE` text with the verbatim OSI Apache License 2.0 text.

## [0.2.1] - 2026-12-26

- Added the Purple Girafa logo (`assets/logo.png`), root `NOTICE` file, and
  standardized README header, badges, and license footer.

## [0.2.0] - 2026-12-22

- Added property-based tests for sanitising, host matching, failure parsing and
  the middleware invariants.
- Added `docs/configuration.md` and expanded the README.
- Breaking configuration change: removed the hardcoded `DEFAULT_GATEWAY_HOST` from
  `gateway_headers.py`. `HERMES_GATEWAY_HOST` must now be set explicitly; when unset
  or blank, `is_gateway_base_url()` fails closed and leaves requests untouched.
- Relicensed under Apache-2.0 (`LICENSE` added, `plugin.yaml` and `pyproject.toml`
  updated) for public release under Purple Girafa.

## [0.1.0] - 2026-11-29

- Initial release of routing-v3 gateway headers plugin (`llm_request` middleware and
  `post_tool_call` hook) and repository documentation baseline.
