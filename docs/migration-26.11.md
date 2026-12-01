# Migration to NixOS 26.11 — playbook

Written 2026-12-01, before the transition. Everything here is verified fact or is
explicitly marked as estimate. If you are picking this up with zero context: read
the whole thing before touching anything.

## Status snapshot (as of writing)

- NixOS **26.11 releases 2026-12-03** (delayed from Nov 30). Until then the
  26.11 channels are beta. Current stable is 26.05.
- **NixOS 26.05 support ends 2026-12-31.** This deadline drives the whole timing
  question — see "The squeeze" below.
- rice is currently on the 26.05 line everywhere and fully green. Nothing in
  the repo needs changing before the transition; all pre-work is in this file.

## How rice's version pins actually work

This is the load-bearing mental model. Do not skim it.

```
clan-core (flake input, ref=26.05)
  └── pins nixpkgs        (rice: nixpkgs.follows = "clan-core/nixpkgs")
  └── pins nix-darwin     (transitive — rice has no direct darwin input)
  └── pins sops-nix       (transitive)
  └── pins flake-parts, treefmt-nix (followed by rice)

rice pins directly:
  home-manager  = github:nix-community/home-manager/release-26.05
  nixvim        = github:nix-community/nixvim/nixos-26.05   (nested in neovim-annt input)

rolling (no migration action needed):
  nix-index-database, git-hooks, fenix, nixos-hardware, nixos-wsl,
  determinate, nix-homebrew, zen-browser, firefox-addons, betterfox-nix, themes
```

So the entire transition is **three pins**: clan-core `ref`, home-manager
branch, nixvim branch. nix-darwin rides along inside clan-core.

`nixpkgs-unstable` is a separate input used only by zen-browser; it is not the
fleet's nixpkgs and needs no migration.

## The blocker and the squeeze

**The transition is blocked on clan-core cutting a `26.11` branch.** As of
2026-12-01 only branch `26.05` exists (plus main). Historical lag: clan 26.05
landed ~26 days after NixOS 26.05. Extrapolating, clan 26.11 arrives late
December 2026 or early January 2027 — while 26.05 goes EOL 2026-12-31. Expect a
window of days-to-weeks running an EOL nixpkgs, or a decision to override.

**Decision: wait for clan-core 26.11. Do not override clan's nixpkgs.**

Proof this is correct, not opinion (probe branch, eval-tested 2026-12-01):

- Linux survives a 26.11 bump: solna and oulu both evaluate cleanly against
  `nixos-26.11` — zero fatal errors, only the rename warnings listed below.
- **Darwin hard-breaks when nixpkgs moves without clan**: unfollowing
  `clan-core/nixpkgs` and pinning `nixos-26.11` directly produces an infinite
  recursion during `darwinConfigurations.beirut` evaluation — even with
  home-manager left at 26.05. The trace shows 26.05 nixpkgs still in the eval
  through clan's darwin wiring. The coupling is load-bearing.
- Additionally nix-darwin hard-errors (`enableNixpkgsReleaseCheck`) when its
  branch is paired with a mismatched nixpkgs release, and clan controls that
  pin too.

## Checking whether it's time

Run these live checks (no guessing, no cached knowledge):

```sh
# clan-core — THE blocker. When a bare '26.11' appears, the path is open:
git ls-remote --heads https://git.clan.lol/clan/clan-core '26*'

# home-manager — release-26.11 already existed as of 2026-12-01:
git ls-remote --heads https://github.com/nix-community/home-manager 'release-26*'

# nixvim — needs nixos-26.11:
git ls-remote --heads https://github.com/nix-community/nixvim 'nixos-26*'

# confirm NixOS 26.11 actually released (announcement post):
# https://nixos.org/blog/announcements/ — and channels flipped stable:
# https://github.com/NixOS/infra/blob/main/channels.nix  (status should be "stable", not "beta")
```

If clan has not moved by ~2026-12-15, reassess: options are (a) keep waiting
past EOL — low practical risk for a personal fleet, (b) override
`clan-core.inputs.nixpkgs` — clan documents this but their CI doesn't cover it
and the darwin breakage above probably applies, (c) track clan main — don't.

## Migration procedure

When the blocker clears:

1. Edit `flake.nix`:
   - clan-core url: `ref=26.05` → `ref=26.11`
   - home-manager: `release-26.05` → `release-26.11`
   - nixvim (inside the `neovim-annt` input): `nixos-26.05` → `nixos-26.11`
     — only if that branch exists by then; if not, eval will still work with a
     version-mismatch warning, decide then
2. `nix flake update clan-core home-manager neovim-annt` (plus whatever else the
   diff reviewer wants fresh)
3. Apply the rename inventory below (mechanical, all verified by probe eval).
4. `nix eval` every machine before building — cheapest failure surface:

   ```sh
   for m in solna oulu accra zadar; do
     nix eval --raw path:.#nixosConfigurations.$m.config.system.build.toplevel.drvPath >/dev/null && echo "$m ok"
   done
   nix eval --raw path:.#darwinConfigurations.beirut.system.drvPath >/dev/null && echo "beirut ok"
   ```

5. `just check` — full local gate.
6. Read the final 26.11 release notes diff since 2026-12-01 — the notes were
   still draft when this was written; late ZHF additions are normal:
   - NixOS: `nixos/doc/manual/release-notes/rl-2611.section.md` in nixpkgs
   - nixpkgs: `doc/release-notes/rl-2611.section.md`
   - home-manager: `docs/release-notes/rl-2611.md`
7. Deploy order: **zadar first** (spare headless), then solna, then oulu
   (work machine — needs owner sign-off anyway), **beirut dead last** (darwin
   support is the long pole every cycle, and it's the interactive machine).
   WSL/accra whenever. Use the standard `just deploy <machine>` flow and verify
   per machine before moving on.
8. Podman machines (oulu, zadar — the runner profile): use `nixos-rebuild boot`
   + reboot for the switch, then run `podman system migrate` — podman 6 dropped
   slirp4netns/iptables and existing containers need migration.

## Breakage inventory (probe-verified, mechanical)

These are the complete rename warnings from evaluating solna/oulu against
nixos-26.11. New option names may already exist in 26.05 — verify with a quick
eval before applying if you want to pre-apply; otherwise apply during the bump.

`modules/features/cli/fzf/home.nix` — five renames:

| old | new |
|---|---|
| `programs.fzf.historyWidgetOptions` | `programs.fzf.historyWidget.options` |
| `programs.fzf.changeDirWidgetOptions` | `programs.fzf.changeDirWidget.options` |
| `programs.fzf.changeDirWidgetCommand` | `programs.fzf.changeDirWidget.command` |
| `programs.fzf.fileWidgetOptions` | `programs.fzf.fileWidget.options` |
| `programs.fzf.fileWidgetCommand` | `programs.fzf.fileWidget.command` |

Also in home-manager 26.11: fzf shell integrations now source packaged scripts —
if `programs.fzf.package` is overridden anywhere, the wrapper must ship
`share/fzf` or integrations break. (Grep showed no override in rice as of
writing; re-verify.)

`modules/profiles/server/nixos.nix` — three avahi changes:

| old | new |
|---|---|
| `services.avahi.publish.workstation` | `services.avahi.settings.publish.publish-workstation` |
| `services.avahi.publish.addresses` | `services.avahi.settings.publish.publish-addresses` |
| `services.avahi.publish.enable` | obsolete → `services.avahi.settings.publish."disable-publishing" = false` |

Expected non-fatal noise: nixvim version-mismatch warning (until nixvim cuts
`nixos-26.11`), `stdenv.isLinux/isDarwin` deprecation warnings (upstream
transitives, zero hits in rice's own code — verified by grep).

## Machine-specific release-notes hits

From the 26.11 draft release notes, filtered to what actually touches this fleet:

- **Kernel**: `linuxPackages_latest` jumps to **7.3** (new major line).
  oulu and zadar use `kernel-latest` — expect a real smoke test after upgrade.
- **Podman 6** (oulu, zadar — runner profile, rootless + dockerCompat):
  BoltDB gone (auto-migrates), iptables backend gone (nftables only — check
  firewall rules for rootful custom-network DNS), slirp4netns gone for rootless
  (pasta only — hence `podman system migrate`), config format rewritten.
  Upgrade with `nixos-rebuild boot` + reboot.
- **Scripted initrd removed** — systemd initrd has been default since 26.05.
  Verify no machine sets `boot.initrd.systemd.enable = false` (grep before
  upgrading; failures here surface at reboot, worst possible time).
- **`networking.firewall.checkReversePath` default is now `"loose"`** — set
  `"strict"` explicitly anywhere the strict behavior is load-bearing.
- **systemd-boot boot counting** — ESP entries renamed
  `nixos-generation-N.conf` → `nixos-<hash>.conf`, auto-migrates on first
  rebuild; new `boot.loader.systemd-boot.bootCounting` options exist.
- **Activation-script unit restarts removed** — sops-nix `restartUnits` /
  `reloadUnits` behavior changed (sops-nix handles it internally when run as a
  systemd unit). Grep sops/vars config for `restartUnits` if used.
- **openssh** now generates hybrid post-quantum ML-DSA-44/Ed25519 host keys on
  new installs — existing machines unaffected.
- **nginx** if used anywhere: `worker_processes` now defaults to `auto` — a
  manual `worker_processes` in appendConfig becomes a duplicate-directive
  fatal; the dav module is no longer built-in.
- **x86_64-darwin dropped** — irrelevant, all darwin hosts are aarch64.
- Python 2 and legacy `python`/`pythonPackages` aliases fully removed — eval
  will tell if anything transitively referenced them (probe said no).
- `postgresql_14` removed.

## Explicit don'ts

- **Do not unfollow `clan-core/nixpkgs`** — proven broken on darwin (above).
- **Do not bump `home.stateVersion` or `system.stateVersion`** as part of this
  migration — separate decision, read the notes first. rice pins `22.05` in
  `modules/base/core/home.nix`.
- **Do not point home-manager or nixvim at master** as a permanent bridge —
  wait for their release branches instead.
- **Do not approve the fleet-wide deploy gate** in GitHub Actions unless the
  intent is really to activate oulu+solna+beirut at once — per-machine
  `just deploy` is the flow.
- **Do not restart the paseo daemon on beirut** casually — it's service-owned;
  the migration deploy handles it.

## Related operational context

- The CI hash-instability bug is fixed as of 2026-12-01 (commits on dev:
  `1506d4bb` git+file eval, `a5dce7e5` stderr visibility, `38be648c`
  full-depth checkouts). Build/spec now agree because `git+file:` flake copies
  contain only tracked content. If deploy-spec ever fails "not in the binary
  cache" again, suspect eval-method drift first — the error output is now
  visible in CI logs.
- Deploy workflow skips when the triggering build wasn't a push; manual
  validation path: `gh workflow run "Nix build" --ref dev`, then
  `gh workflow run "Deploy" --ref dev` once it finishes.
- The Nix build workflow only triggers on pushes touching
  flake/clan/lib/modules/machines/homes/overlays — script-only or docs-only
  pushes need manual dispatch if you want the cache warm.

## Link rot insurance

If any referenced upstream document 404s, the fallback is the vendored nixpkgs
checkout or a fresh shallow clone of the repo in question — release notes live
in-tree, branch existence checks are in the "Checking whether it's time"
section and need no documentation at all.
