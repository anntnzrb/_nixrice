# Migration to NixOS 26.11 — playbook

Written 2026-12-01, last verified 2026-12-29. Claims are sourced or
eval-tested; anything reasoned but not run is marked **inference**. Evaluation
is not a build or a boot: no 26.11 system has been built or activated yet. Read
the whole file before touching anything.

## Status (2026-12-29)

**Not ready: clan-core has no `26.11` branch.** Everything else has shipped.

| Piece | State | Evidence |
|---|---|---|
| NixOS 26.11 "Zokor" | Released 2026-12-03, supported until 2027-06-30 | [announcement][nixos-2611] |
| NixOS 26.05 | Deprecated; **no security updates after 2026-12-31** | [announcement][nixos-2611], [channels.nix][channels] |
| clan-core | **Blocked.** Only `26.05` and `main`; no 26.11 branch, release issue or ETA found | [branches][clan-branches] |
| nix-darwin | `nix-darwin-26.11` exists | [branch][darwin-2611] |
| home-manager | `release-26.11` exists, declared stable. `release-26.05` has had no commits since 2026-11-30 | [notes][hm-notes], [26.05 branch][hm-2605] |
| nixvim | `nixos-26.11` exists | [branch][nixvim-2611] |

rice is still on 26.05 everywhere.

**Decision: wait for clan 26.11, with a review on 2027-01-09.** That is NixOS
26.11 plus 37 days, the longer of clan's last two lags. If there is still no
branch, choose a bridge from "If clan is still late". Expect some days on an EOL
nixpkgs either way.

## Do now, before 2026-12-31

1. **Refresh the 26.05 pins.** Dependabot has not been moving clan-core, which
   pins nixpkgs, so update it by hand:

   ```sh
   nix flake update clan-core home-manager
   ```

   On 2026-12-29 this moved nixpkgs from 2026-12-21 to 2026-12-27
   (`505a3d0e`), the head of the [nixos-26.05 channel][channel-2605] that day.
   Repeat it if the channel moves again before the end of support, then
   `just check` and deploy.
2. **Keep home-manager on `release-26.05` in Dependabot PRs.** Dependabot moved
   it alone to `release-26.11`, in both `flake.nix` and `flake.lock`, while
   clan-core and nixpkgs stayed on 26.05, which fails evaluation (PRs #400, #408
   and #420). The `ignore` entry in `.github/dependabot.yml` blocks 26.11 and
   later; commits on `release-26.05` still update.

   PR #420 came after that entry because Dependabot was not reading the file:
   the [2026-12-28 job][dependabot-job] ran with `"ignore-conditions":[]` and
   the commit prefix that `12c341ce` had replaced on 2026-11-10. That is the
   configuration from before `7b960356` added a `registries` block without
   credentials, and no push that changed the file since then started a job.
   **Inference:** GitHub rejected the block and kept the last valid file. The
   block is gone, so clan-core and rex are updated by hand, as they already were
   in practice.

## How rice's version pins work

```
clan-core (flake input, ref=26.05)
  ├── nixpkgs                  (rice: nixpkgs.follows = "clan-core/nixpkgs")
  ├── nix-darwin               (transitive; rice has no direct input)
  ├── sops-nix, disko          (transitive)
  └── flake-parts, treefmt-nix (followed by rice)

rice pins directly:
  home-manager = github:nix-community/home-manager/release-26.05
  nixvim       = github:nix-community/nixvim/nixos-26.05  (inside neovim-annt)

rolling, no release branch to change:
  nix-index-database, git-hooks, fenix, nixos-hardware, nixos-wsl, determinate,
  nix-homebrew, zen-browser, firefox-addons, betterfox-nix, themes
```

The normal migration changes **three pins**: the clan-core `ref`, the
home-manager branch and the nixvim branch.

`nixpkgs-unstable` is separate and needs no migration. zen-browser follows it,
and `pkgs.unstable` (`overlays/default.nix`) supplies aerospace, bun, lazygit,
vscode, zed-editor and others.

## When will clan be ready?

| Release | NixOS released | Clan branch started | Lag | Release notes |
|---|---|---|---|---|
| 25.11 | 2025-11-30 | 2026-01-06 | 37 days | merged 2026-01-07 |
| 26.05 | 2026-05-30 | 2026-06-05 (`799cb1176` "26.05: init") | 6 days | on the site 2026-06-23 |

The ~26 days quoted here before was closer to when the 26.05 notes were
published than to when the branch appeared. Two releases are too few to predict
a date.

Signals to watch:

- A prep branch. `gather-breakage-26-05` carried "nixpkgs: set up to track
  26-05" a week before the 26.05 branch started
- A `26.11: init` commit, or [`next.md`][clan-next] renamed to `26-11.md`

On 2026-12-29 none of these existed: the only release branch was `26.05`, and
`next.md` still said "not-yet-scheduled".

`main` is not a substitute for the release: its nixpkgs is already
27.05pre ([flake.lock][clan-lock], since 2026-12-21).

### Checks

```sh
# The blocker. A bare refs/heads/26.11 means the path is open:
git ls-remote --heads https://git.clan.lol/clan/clan-core '26*' '*26-11*'

# When it appears, confirm it pins nixos-26.11 and nix-darwin-26.11:
git clone --depth 1 -b 26.11 https://git.clan.lol/clan/clan-core /tmp/clan-2611
grep -nE 'nixpkgs.url|nix-darwin.url' /tmp/clan-2611/flake.nix
```

## Eval probes (2026-12-22)

Run on scratch copies of `8e428f78` with nixpkgs `1fbe61b`, nix-darwin
`3b80bdb`, home-manager `9119e11` and nixvim `ab37930`.

| Combination | NixOS machines | beirut | Dev shell (`clan-cli`) |
|---|---|---|---|
| clan 26.05, only nixpkgs moved to 26.11 | not run | **fails** | not run |
| clan 26.05, nixpkgs **and** nix-darwin 26.11 | ok | ok with the two darwin fixes | **fails** |
| Same, with `clan-cli` from an untouched clan 26.05 input | same systems | same systems | ok |
| clan main (`79bbe23de`), nixpkgs and nix-darwin 26.11 | ok | ok with the two darwin fixes | ok |

"NixOS machines" is solna, oulu, zadar and accra. In the second row, munich,
incheon and the standalone `@wsl` home evaluated too.

This corrects the earlier conclusion that darwin breaks unless clan moves first:

- Darwin breaks when **nixpkgs moves without nix-darwin**. Pointing rice's
  `nixpkgs` at 26.11 alone reproduces the infinite recursion. Overriding
  `clan-core/nixpkgs` alone gives nix-darwin's explicit "branches in use must
  match" error. Moving both removes both failures
- The real problem with clan 26.05 on 26.11 is its **CLI**: it uses `nix_2_31`
  ([source][clan-cli-nix]), which 26.11 removed. `just deploy` runs
  `nix develop -c clan …`, so it stops working. Cachix Deploy agents do not run
  `clan-cli`, but the dev shells are CI build targets, so the build that triggers
  that workflow would fail too (**inference**). Clan fixed the CLI on `main`
  (`868c070a4`), not on `26.05`

## If clan is still late

Clan documents [using your own nixpkgs][clan-nixpkgs], at the cost of "a
combination that Clan's CI does not cover".

| Option | For | Against |
|---|---|---|
| A. Stay on 26.05 past EOL | Tested by clan, no work | No security updates; exposure grows weekly |
| **B. clan 26.05 + 26.11 overrides + separate CLI input** (preferred bridge) | Keeps clan's stable modules; small and easy to undo | Untested by clan; one more input |
| C. clan main + 26.11 overrides | Has the 26.11 fixes; CLI evaluates | Moving target; brings unreleased breaking changes |

Option B, on top of the migration edits below:

```nix
clan-core = {
  url = "git+https://git.clan.lol/clan/clan-core?ref=26.05&shallow=1";
  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.11";
  inputs.nix-darwin.url = "github:nix-darwin/nix-darwin/nix-darwin-26.11";
  # keep the existing flake-parts and treefmt-nix follows
};
# CLI only, on its own 26.05 nixpkgs. Remove with the overrides.
clan-tools.url = "git+https://git.clan.lol/clan/clan-core?ref=26.05&shallow=1";
```

In `flake/dev.nix`, take `clan-cli` from `inputs'.clan-tools`. The shell
evaluates this way, but a deploy with it is untested. Clan 26.05's installer ISO
module still reads `boot.initrd.systemd.enable`, which 26.11 removed
([clan #8467][clan-8467]), so do not build installer images from this
combination.

## Migration procedure

When clan 26.11 exists:

1. Edit `flake.nix`:
   - clan-core: `ref=26.05` → `ref=26.11`
   - home-manager: `release-26.05` → `release-26.11`
   - nixvim, inside `neovim-annt`: `nixos-26.05` → `nixos-26.11`
   - in `.github/dependabot.yml`, raise the home-manager `ignore` to `>= 27.05`
   - remove any bridge overrides and the `clan-tools` input
   - in `overlays/default.nix`, drop `cloud-hypervisor`: 26.11 has 55.0, which
     is [not marked insecure][ch-2611]. 26.05 has 53.1, which is, and that broke
     munich's evaluation
2. `nix flake update clan-core home-manager neovim-annt`
3. Apply every change in "Required code changes" **in the same commit**. The new
   fzf and avahi options do not exist in 26.05.
4. Evaluate before building:

   ```sh
   for m in solna oulu zadar accra; do
     nix eval --raw path:.#nixosConfigurations.$m.config.system.build.toplevel.drvPath >/dev/null && echo "$m ok"
   done
   nix eval --raw path:.#darwinConfigurations.beirut.system.drvPath >/dev/null && echo "beirut ok"
   # Catches clan-cli breakage, which the machine evals miss:
   nix eval --raw path:.#devShells.x86_64-linux.default.drvPath >/dev/null && echo "shell ok"
   nix eval --raw path:.#devShells.aarch64-darwin.default.drvPath >/dev/null && echo "mac shell ok"
   ```

5. `just report`, `just check` and `just probes`. Archived modules are only
   evaluated by the probes and may need more renames.
6. Re-read the release notes, plus clan's 26.11 notes:
   [NixOS][nixos-notes], [nixpkgs][nixpkgs-notes], [home-manager][hm-notes],
   [nix-darwin][darwin-changelog].
7. Deploy one machine at a time and verify each: **zadar** (spare), **solna**,
   **oulu** (work-owned, needs the owner's authorization), **beirut** last.
   accra whenever.
8. On NixOS, install for next boot and reboot; **do not live-switch**. The
   release managers' [retrospective][retro] recommends `nixos-rebuild boot` for
   major upgrades, and Podman 6 asks for it too. `just deploy` cannot do this:
   clan 26.05's `clan machines update` registers the boot entry and then always
   runs `switch`, with no boot-only flag ([source][clan-update]). For this
   upgrade the owner runs `just boot` from a checkout on each machine, then
   reboots. `main` had [no such flag][clan-update-args] on 2026-12-29; recheck
   when clan 26.11 is cut. Have console access for the
   first reboot.
9. On oulu and zadar, as each user with containers, run `podman system migrate`
   after the reboot if any container used slirp4netns.

## Required code changes

With all of these applied, every machine and the `@wsl` home evaluated on 26.11
with no rename warnings.

### Breaks beirut's evaluation

- `modules/base/reconcile/darwin.nix`: nix-darwin 26.11 adds a
  `system.defaults.desktopservices` scope and our assertion rejects unmapped
  scopes. Add to `userDomains`:
  `desktopservices = [ "com.apple.desktopservices" ];`
- `modules/features/cli/fastfetch/home.nix`: `pkgs.fastfetch` is now a wrapper
  without `postInstall`, so the darwin override fails. This replacement built
  and ran on aarch64-darwin, with the same 1.5 GiB closure as today:

  ```nix
  pkgs.fastfetch.override {
    runtimeDependencies = lib.remove pkgs.apple-sdk_15 pkgs.fastfetch.runtimeDependencies;
  }
  ```

  Neither version keeps every Apple SDK out of the closure, so check whether the
  override is still worth having.

### Renames that only warn

`modules/features/cli/fzf/home.nix`:

| Old | New |
|---|---|
| `programs.fzf.historyWidgetOptions` | `programs.fzf.historyWidget.options` |
| `programs.fzf.changeDirWidgetOptions` | `programs.fzf.changeDirWidget.options` |
| `programs.fzf.changeDirWidgetCommand` | `programs.fzf.changeDirWidget.command` |
| `programs.fzf.fileWidgetOptions` | `programs.fzf.fileWidget.options` |
| `programs.fzf.fileWidgetCommand` | `programs.fzf.fileWidget.command` |

`modules/profiles/server/nixos.nix`, under `services.avahi`:

| Old | New |
|---|---|
| `publish.enable = true` | `settings.publish.disable-publishing = false` (inverted) |
| `publish.addresses` | `settings.publish.publish-addresses` |
| `publish.workstation` | `settings.publish.publish-workstation` |

home-manager 26.11 also turned many long-deprecated aliases into errors. None
affects the machines above.

## What changes on this fleet

Values come from evaluating each machine on both releases. The kernel and Podman
rows were updated on 2026-12-29: 26.05 from the lock, 26.11 from the package
files at the head of its channel (`c0e0185d`).

| Area | 26.05 (current lock) | 26.11 | Action |
|---|---|---|---|
| Kernel, oulu and zadar (`kernel-latest`) | 7.3.11 | **7.4** | See below |
| Kernel, solna | 6.18.71 | 6.18.71 | None, same version |
| Podman, oulu and zadar | 5.8.11 | **6.2.1** | Boot, reboot, check containers |
| `checkReversePath` | loose | loose | None |
| systemd initrd | on | the only option | None; nothing in rice sets it |
| D-Bus | broker | broker | None |
| `programs.fuse` | on | **off** | Enable if a tool needs `fusermount3`; no rice module refers to FUSE |
| Boot counting | — | off by default | Optional |

- **Kernel**: 7.3 is already running, but 26.11 now jumps to **7.4**: its
  channel has [`linux_latest = linux_7_4`][kernel-2611]. Test Wi-Fi and Ethernet
  on oulu and zadar after the reboot.
- **Podman 6** ([notes][nixos-notes]): BoltDB, the iptables backend and
  slirp4netns are gone; pasta is the only rootless network. The config format is
  now split into common, rootful and rootless files. Rootful custom networks
  need a DNS firewall rule unless the interface name starts with `podman`; ours
  are rootless.
- **systemd-boot**: entries become `nixos-<hash>.conf` and migrate on the next
  `boot` or `switch`. The fix for invalid version strings in entries was
  merged into `release-26.11` on 2026-12-29 ([#602448][pr-602448]) but was not
  in the `nixos-26.11` channel that day. Migrate from a revision that has it.
- **Unit restarts from activation scripts**: 26.05 announced their removal for
  26.11, but `release-26.11` still contains the code and only warns. sops-nix
  still uses that path here, but no secret on solna, oulu or zadar sets
  `restartUnits` or `reloadUnits`, so nothing is affected.
- **SSH host keys**: 26.11 adds an ML-DSA-44/Ed25519 host key by default, on
  existing machines too. Our servers set `hostKeys` to the clan-managed key
  only, so they do not get one.
- **Tailscale**: `tailscaled-set` may not run on `nixos-rebuild switch`
  ([#570148][issue-570148], open). We rely on `extraSetFlags`; check them after
  the upgrade.
- **Avahi**: open cache-poisoning report against 0.9-rc5
  ([#603702][issue-603702]), about wide-area lookups, still open on 2026-12-29.
  Recheck before deploying.

Not applicable: LVM thin pools failing to activate at boot
([#596182][issue-596182]; rice has no LVM), nginx, `postgresql_14`, Python 2
aliases, and `x86_64-darwin`.

### Clan changes so far

From the unreleased [`next.md`][clan-next]; recheck when 26.11 is cut.

- `users`: `prompt` now defaults to `false`. rice already sets that
- `clan state` and the up-to-date check in `clan machines generations` are gone
- New clans default to age-backed vars; existing clans are unaffected
- `boot.initrd.systemd.enable` must not be set
- `monitoring` splits its Alloy config into several files, and `yggdrasil` turns
  multicast discovery on by default; rice uses neither

## Don'ts

- **Do not move nixpkgs without nix-darwin**, or home-manager ahead of both.
- **Do not change `home.stateVersion` or `system.stateVersion`** in this
  migration. rice's home default is `22.05` in `modules/base/core/home.nix`.
- **Do not point home-manager or nixvim at their main branches**; the release
  branches exist.
- **Do not approve the fleet-wide deploy gate** in GitHub Actions. It activates
  every Cachix agent at once. Go machine by machine.
- **Do not restart the paseo daemon on beirut** casually; the migration deploy
  handles it.

## Related operational context

- The CI hash-instability bug was fixed on 2026-12-01 (`1506d4bb` git+file eval,
  `a5dce7e5` stderr visibility, `38be648c` full-depth checkouts). If deploy-spec
  fails with "not in the binary cache" again, suspect a difference in how the
  flake is evaluated first.
- The Deploy workflow skips when the triggering build was not a push. Manual
  path: `gh workflow run "Nix build" --ref dev`, then
  `gh workflow run "Deploy" --ref dev` once it finishes.
- The Nix build workflow only triggers on pushes touching
  flake/clan/lib/modules/machines/homes/overlays. Dispatch it by hand to warm
  the cache after other pushes.

## Known gaps

- Nothing on 26.11 has been built or booted except the fastfetch package.
- `just check`, `just report` and `just probes` have not run against 26.11.
- No clan ETA was found in its branches, issue tracker, docs or blog, or by web
  search. Clan's Matrix rooms were not searched.

If a link dies, release notes live in-tree in each repository.

[nixos-2611]: https://nixos.org/blog/announcements/2026/nixos-2611
[channels]: https://github.com/NixOS/infra/blob/main/channels.nix
[channel-2605]: https://channels.nixos.org/nixos-26.05
[hm-2605]: https://github.com/nix-community/home-manager/commits/release-26.05
[dependabot-job]: https://github.com/anntnzrb/_nixrice/actions/runs/52366194658
[ch-2611]: https://github.com/NixOS/nixpkgs/blob/c0e0185d28c3/pkgs/by-name/cl/cloud-hypervisor/package.nix
[kernel-2611]: https://github.com/NixOS/nixpkgs/blob/c0e0185d28c3/pkgs/top-level/linux-kernels.nix#L712
[clan-update-args]: https://git.clan.lol/clan/clan-core/src/branch/main/pkgs/clan-cli/clan_cli/machines/update.py
[retro]: https://discourse.nixos.org/t/nixos-26-11-release-retrospective/81763
[nixos-notes]: https://github.com/NixOS/nixpkgs/blob/release-26.11/nixos/doc/manual/release-notes/rl-2611.section.md
[nixpkgs-notes]: https://github.com/NixOS/nixpkgs/blob/release-26.11/doc/release-notes/rl-2611.section.md
[hm-notes]: https://github.com/nix-community/home-manager/blob/release-26.11/docs/release-notes/rl-2611.md
[darwin-2611]: https://github.com/nix-darwin/nix-darwin/tree/nix-darwin-26.11
[darwin-changelog]: https://github.com/nix-darwin/nix-darwin/blob/nix-darwin-26.11/CHANGELOG
[nixvim-2611]: https://github.com/nix-community/nixvim/tree/nixos-26.11
[clan-branches]: https://git.clan.lol/clan/clan-core/branches
[clan-next]: https://git.clan.lol/clan/clan-core/src/branch/main/docs/src/releases/next.md
[clan-lock]: https://git.clan.lol/clan/clan-core/src/branch/main/flake.lock
[clan-cli-nix]: https://git.clan.lol/clan/clan-core/src/branch/26.05/pkgs/clan-cli/flake-module.nix#L59
[clan-update]: https://git.clan.lol/clan/clan-core/src/branch/26.05/pkgs/clan-cli/clan_lib/machines/update.py
[clan-nixpkgs]: https://git.clan.lol/clan/clan-core/src/branch/main/docs/src/guides/nixpkgs-flake-input/index.md
[clan-8467]: https://git.clan.lol/clan/clan-core/issues/8467
[pr-602448]: https://github.com/NixOS/nixpkgs/pull/602448
[issue-570148]: https://github.com/NixOS/nixpkgs/issues/570148
[issue-596182]: https://github.com/NixOS/nixpkgs/issues/596182
[issue-603702]: https://github.com/NixOS/nixpkgs/issues/603702
