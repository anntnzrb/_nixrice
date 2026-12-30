# CLIProxyAPI maintenance

Maintainer procedure. Run it when the hourly job installs a new major or minor CLIProxyAPI version, when T3 Code, OpenCode or Claude Code changes how it identifies itself, when a model does worse through the proxy than natively, or when prompt cache hits drop.

Facts below were observed with CLIProxyAPI 8.1.37, Claude Code 2.1.358, Codex 0.180.0 and T3 Code 0.1.17. Reverify each one on the new version, then update this line; never carry a fact forward.

## Check the settings

1. Read the release notes and diff `config.example.yaml` between the old and new tags for renamed, removed or newly defaulted keys. `settings.nix` uses the legacy top-level layout.
2. Download the release binary into a temporary directory and run `cli-proxy-api -config <file> -check-config` on the evaluated `settings.nix`, without the `x-` markers that `configure.py` expands. It rejects bad values but silently accepts unknown keys, so confirm each key name in `internal/config/`.

## Check that requests reach the model unchanged

Use the release binary on loopback with placeholder keys and a local HTTP recorder as the `base-url` of one `claude-api-key` and one `codex-api-key` entry. Never use real accounts for this.

1. For each entry of `native-entrypoints`, run `claude -p` with `CLAUDE_CODE_ENTRYPOINT=<entry>` and an empty `CLAUDE_CONFIG_DIR`, first straight to the recorder, then through the proxy.
2. Do the same with `codex exec` and an empty `CODEX_HOME`.
3. Compare the recorded JSON bodies. Only per-run identifiers may differ. A changed `system`, `messages`, `tools`, `thinking`, `output_config` or `reasoning` field is a regression.

This covers API-key credentials. OAuth credentials share the client detection but were not replayed.

## Facts to reverify

| Fact | Depends on it | Verify in the CLIProxyAPI source |
| --- | --- | --- |
| Only listed entrypoints count as native Claude Code. Any other client gets a replaced identity block and its system prompt moved into a message | `claude-header-defaults.native-entrypoints` | `internal/runtime/executor/helps/claude_client_detection.go` |
| A listed entrypoint keeps the client's own cache markers and misses the one-hour lifetime that cloaked OAuth requests get. Claude Code then writes five-minute cache entries unless `CLAUDE_CODE_PROMPT_CACHE_TTL=1h` or `ENABLE_PROMPT_CACHING_1H=1` is set | `claude-header-defaults.native-entrypoints`; T3 Code (observed on 0.1.18) times `beforeCacheExpires` idle compaction from the reported lifetime | Comment above `native-entrypoints` in `config.example.yaml` |
| Claude Code versions outside the measured major/minor line are not treated as native | Claude Code updates | `plausibleClaudeCodeVersion` in the same directory |
| `session-affinity-rebind-on: quota` keeps a session on its account after transient errors | `routing` | `config.example.yaml` |
| TLS handshakes have no timeout by default | `tls-handshake-timeout-seconds` | `config.example.yaml` |
| Request compression is off by default | `upstream-request-compression` | `config.example.yaml` |

## Pins

- `opencode-go.nix` pins the quota plugin by commit and `native-quota.patch` applies to that commit. Move them together; the build runs the plugin's tests.
- The CLIProxyAPI release is deliberately not pinned: `cliproxyapi-update` follows the latest release. Pin it with `--version` in `nixos.nix` while a release is broken.
