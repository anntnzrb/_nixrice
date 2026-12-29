# T3 Code maintenance

Maintainer procedure. Run it when T3 Code releases a new minor version, when `t3-update`, `t3-sync` or `t3-links` fails, or when a setting reverts to its default.

Facts below were observed in the source of T3 Code 0.1.17. Reverify each one on the new version, then update this line; never carry a fact forward.

## Check a release

1. Read the release notes and diff the files in the table between the old and new tags of `pingdotgg/t3code`.
2. Check every key in `settings.nix` against the settings schema. T3 replaces an invalid `settings.json` with its defaults.
3. Delete a workaround here once upstream covers it.
4. Run `pytest modules/features/ai/t3`, then after deploying `just jobs show` for `t3-update`, `t3-sync` and `t3-links`.

## Facts to reverify

| Fact | Depends on it | Verify in the T3 Code source |
| --- | --- | --- |
| Run states that count as busy | `BUSY_RUN_STATES` in `cli.py`; a missing state lets an update or prune interrupt a thread | `OrchestrationV2RunStatus` in `packages/contracts/src/orchestrationV2.ts` |
| Runs live in `orchestration_v2_projection_runs` in `statev2.sqlite` | `busy_threads` in `cli.py` | `apps/server/src/background/KeepAwake.ts`, `apps/server/src/config.ts` |
| Work that outlives its run is in `pendingBackgroundTasks` in the `payload_json` of `orchestration_v2_projection_provider_threads`, and in `orchestration_v2_projection_subagents` rows with the origin `provider_native`. T3 settles both, and unsettled runs, when they end and when the server restarts, but not in threads with `deleted_at` set in `orchestration_v2_projection_threads` | `busy_threads` in `cli.py`; work that never settles blocks updates, pruning and Claude models | `apps/server/src/background/KeepAwake.ts`, `reconcileProjection` in `apps/server/src/orchestration-v2/ProviderRuntimeRecoveryService.ts` |
| `provider_instance_id` is `claudeAgent` for Claude in the three tables above | `claude_is_idle` in `cli.py` | `apps/server/src/orchestration-v2/ProjectionStore.ts` |
| A changed Claude model list closes idle Claude sessions, which can drop a background wake ([#63602](https://github.com/pingdotgg/t3code/pull/63602)). Once the stable release has the fix, remove `claude_is_idle`; keep the background tasks in `busy_threads`, which protect updates | `claude_is_idle` in `cli.py` | `catalogOnly` in `apps/server/src/provider/ProviderInstanceRegistry.ts`, `checkWhenIdle` in `apps/server/src/orchestration-v2/ProviderSessionManager.ts` |
| Layout of `service-state.json`, `versions/` and `.install-complete` | `installed_binary` and `prune` in `cli.py` | `apps/server/src/serviceLauncher.ts` |
| Service name `com.t3tools.t3code.service` | `runtime_references` in `cli.py` | `apps/server/src/cloud/bootService.ts` |
| The launcher loads `~/.t3/service.env` | Darwin telemetry opt-out in `home.nix` | `apps/server/src/serviceLauncher.ts` |
| Usage-limit source shape, with the key redacted after T3 stores it | `declare_quota_source` in `cli.py` | `usageLimitSources` in `packages/contracts/src/settings.ts` |
| Claude runs with the entrypoint `t3-code` | `claude-header-defaults.native-entrypoints` in the `cliproxyapi` module | `apps/server/src/provider/Drivers/ClaudeHome.ts` |
| Sessions with the subject `mcp-client` are accepted on `/mcp` | `refresh_links` in `cli.py` | `MCP_CLIENT_SUBJECT` in `apps/server/src/auth/EnvironmentAuth.ts` |
| An authenticated call over a link moves its end to 30 days later, at most once a day; the lifetime has no setting | `call_links` and `LINK_MARGIN` in `cli.py`, the `t3-links` schedule in `home.nix` | `renewPeerLinkSession`, `MCP_CLIENT_SESSION_TTL` and `PEER_LINK_RENEWAL_STEP` in `apps/server/src/auth/EnvironmentAuth.ts` |
| Links are in `peer_environment_links` in `statev2.sqlite`, with `environment_id`, `label` and `expires_at` | `peer_links` in `cli.py` | `apps/server/src/peer/PeerLinks.ts` |
| The local address is `origin` in `userdata/server-runtime.json` | `refresh_links` in `cli.py` | `readLiveServerRuntimeState`, used in `apps/server/src/cli/thread.ts` |
| `t3_environment_read` accepts `environmentId`, only reads, and reports an unreachable machine as a result with `isError` | `call_links` in `cli.py` | `apps/server/src/mcp/toolkits/environment/tools.ts`, `apps/server/src/peer/PeerMcpClient.ts` |

## Link two machines again

On the machine that links to the other one, remove the old link first. `t3 environment link --from` leaves a link that has not expired as it is, and does not use the code:

```sh
t3 environment list
t3 environment unlink <environment-id>
```

On the machine to reach, create a pairing code:

```sh
t3 auth pairing create --ttl 5m --scope orchestration:read --scope orchestration:operate \
  --scope settings:write --scope source-control:write
```

On the machine that links to it, pass its Tailscale address on port 8443 and the code through stdin, which keeps the code out of the process list:

```sh
t3 environment link --from - --access full-access <<< "<url> <pairing-code>"
```
