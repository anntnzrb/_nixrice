## AGENTS.md

Nix flake on [Clan](https://clan.lol) (`clan-core.lib.clan`) for a fleet of
NixOS and nix-darwin machines with Home Manager. This is the only AGENTS.md.
It describes structure and rules, never current state: which machines exist,
their tags, what they import, versions and counts live in the code. Read the
code for those; do not copy them here.

### Layout
```
identity.nix                 owner: user name, git identity, fleet SSH keys and port
clan.nix                     inventory: machines + tags, service instances
flake.nix                    inputs; flake-parts: systems, shared pkgs, Clan, exported modules
flake/                       flake-parts modules: dev.nix = formatter, hooks, checks, dev shell
lib/                         lib.liberion: default.nix (identity, module helpers) re-exports
                             discovery.nix, services.nix (user services/jobs and shared helpers),
                             fleet.nix, darwin.nix
modules/
├── base/<name>/             always imported (every machine of the class / every home)
├── features/<category>/<name>/   opt-in, imported by machines, profiles or other features
├── profiles/<tag>/          imported into machines carrying Clan tag <tag>
└── services/<name>/         in-repo Clan services (_class = "clan.service")
machines/<name>/             flat: configuration.nix, readme.md, optional home.nix, facter.json or hardware.nix, disk.nix, machine-only package files
homes/                       standalone Home Manager configs (hosts without a managed system)
overlays/                    the flake overlay
tests/                       `just test`; probe-errors.txt for `just probes`
scripts/ci/                  everything behind the `just` gates and CI
justfile                     tasks (`just` lists them)
.github/                     workflows, Dependabot
.agents/setup, .agents/resume   Amp orb (cloud sandbox) setup
sops/, vars/                 Clan secrets and generated vars; never print values
```

### Finding things
- Machines, their class and tags: `clan.nix` `inventory.machines`. Every
  directory under `machines/` is a machine
- What a machine runs: its class base + the profile of each of its tags +
  Clan service instances targeting it or its tags (`clan.nix`
  `inventory.instances`) + the features its `configuration.nix` and `home.nix`
  import. All plain text: grep a feature name to see who uses it
- What a tag does: `modules/profiles/<tag>/`. No directory = descriptive tag
- Available features: the directories under `modules/features/`
- A `liberion.*` option: grep `options.liberion.<path>`

### Where to edit
- A program for the owner: `modules/features/<category>/<name>/home.nix`
- System config: same directory, `nixos.nix`, `darwin.nix`, or `system.nix` for both
- Enable a feature on one machine: `imports` in `machines/<name>/configuration.nix` or `home.nix`
- Enable it in every home / every machine: `modules/base/common/home.nix` / a `modules/base/<name>/`
- What a trait means: `modules/profiles/<tag>/`
- Add a machine or change its tags: `clan.nix` `inventory.machines` + `machines/<name>/`;
  installing it is the "Installing a NixOS machine" section below
- Fleet services (sshd, users, remote builders, deploy agents, wifi, internet): `clan.nix`
  `inventory.instances`; in-repo ones in `modules/services/`
- User, git identity, SSH keys, SSH port: `identity.nix`
- Binary caches: `liberion.nix.caches` (`modules/base/nix/`)
- darwin GUI apps as Homebrew casks: `liberion.darwin.homebrew.apps`
- CI: `.github/workflows/`, `scripts/ci/`

### Tags
Tags are traits; profiles never import each other. Clan adds `all`, `nixos`,
`darwin` automatically (never list them by hand). Some tag names also carry
meaning outside their profile:
- `server`: fleet `sshd` and `users` instances target it; only tag a machine
  `server` after `clan vars` exist for it
- `archived`: retired machine kept as history; excluded from CI builds and
  Cachix (`scripts/ci/targets.nix`) and from fleet SSH peer lists
  (`network/sshd`).
  `clan machines update` without arguments skips them (`requireExplicitUpdate`)
- `admin`: the allowlist of devices that control the fleet. Its profile
  generates a per-device user SSH key (`user-ssh`) and age key (`admin-age`)
  as Clan vars; every machine authorizes the `user-ssh` keys of admin
  machines, and `sops/users/<user>` must hold exactly
  `identity.keys.adminAge` plus each admin's `admin-age` key (`tests/`
  enforces it). Grant: tag, `clan vars generate <m>`, `just admins`, deploy.
  Revoke: untag, `just admins`, regenerate the vars it could read, deploy.
  `identity.keys.admin` (SSH) and `identity.keys.adminAge` are the offline
  break-glass keys; no machine holds them by design

### Writing modules
Class files: `nixos.nix`, `darwin.nix`, `home.nix`, `system.nix` (NixOS and
nix-darwin alike). `lib/discovery.nix` discovers them and exports every feature
by directory name as `self.{nixos,darwin,home}Modules.<name>`. Other files in
a directory are helpers, imported explicitly; paths containing `/_` are
ignored. Directory names are unique across features and profiles.

Never delete a module under `modules/`, and never propose deleting one: a
module nothing imports is the archive, not dead code. Retire a module by
disconnecting its imports; unimported modules add no packages or services to a
machine. A refactor updates archived modules like any other, and only
`just probes` and `just drvdiff` evaluate them, so run `just drvdiff` when one
changes; CI runs the probes.
This applies to `modules/` only: a file under `machines/` that nothing
imports is dead and is deleted; git keeps the history.

Any two features may be imported together. An option that more than one feature
sets must merge (`listOf`, `attrsOf`), never a single-value type.

### Machine directories
A machine directory holds only what is unique to that machine; `tests/`
enforces the layout:
- Flat, lowercase names: `configuration.nix`, `readme.md`, optional
  `home.nix`, `disk.nix` (when no disko feature fits) and package files
  only this machine uses. darwin machines have no hardware files
- Hardware: `facter.json` detects it; without facter, one `hardware.nix`.
  Drivers and other hardware policy are features under
  `modules/features/hardware/` imported in `configuration.nix`; never copy a
  feature's body into a machine. A part only this box needs stays in
  `configuration.nix`
- A block two machines share moves to the profile of a tag both carry (or a
  feature) in the same change
- `home.stateVersion` and `system.stateVersion` come from base modules and
  the generated state-version var; machine files never set them
- Before adding a setting, `nix eval` it: no NixOS defaults, no values a
  profile or `mkForce` already overrides, no imports nothing reaches
- `readme.md` says what the machine is (a hardware table), its role, and
  where the hardware differs from its target state today. No dated logs,
  audits, benchmarks, research sources, IP addresses, `/tmp` paths or to-do
  lists: that evidence goes in the PR that produced it. Every readme in the
  repo except the root one is `readme.md`

**Importing a feature is enabling it** - there are no `enable` toggles:

```nix
# modules/features/cli/btop/home.nix
{
  programs.btop = {
    enable = true;
    settings.vim_keys = true;
  };
}
```

Then `imports = with inputs.self.homeModules; [ btop ];` wherever it is
wanted. A feature with both a system file and `home.nix` also hands the home
part to the owner's Home Manager configuration when a machine imports it.

Separate a headless core from its graphical client when machines may choose
them independently. Keep the core feature's name; name the graphical feature
`<name>-desktop` under `desktop/`. The desktop feature imports the core in each
applicable module class; it must not rely on a base profile supplying it.
Upstream package names, cask names and configuration paths stay unchanged.

Companion tools belong to their parent feature, not separate feature toggles.
Put substantial companion configuration in sibling modules (`./tool.nix`) and
import them from the class entry point. Keep each concern together; do not
turn every setting or dependency into a module. Independent choices remain
separate features even when they are often installed together.

A graphical application does not automatically depend on its CLI counterpart.
Import the headless feature only when the GUI actually uses that runtime.
Feature names and option namespaces describe ownership; upstream names remain
data. Empty machine `home.nix` files can deliberately opt into the base home
configuration through discovery and are not dead files.

Knobs a machine may tune are ordinary options whose namespace matches the
module directory: features use `liberion.<category>.<...>.<name>` (each nested
directory becomes one attribute); base modules use `liberion.<name>`. The
platform-scoped `liberion.darwin` reconciliation API is the deliberate exception.

For example:

```nix
{ config, lib, ... }:
let
  cfg = config.liberion.cli.ssh;
in
{
  options.liberion.cli.ssh.identityFile = lib.liberion.module.mkOpt' lib.types.str "~/.ssh/id_ed25519";
  config.programs.ssh.settings."*".IdentityFile = cfg.identityFile;
}
```

Module layout, so every file reads the same:
- Head: a bare attrset when no argument is used (never `_:`); otherwise the
  arguments in alphabetical order with `...` last. This holds for every
  attrset lambda head in the repo — modules, lib helpers, flake-parts modules
- Top-level keys in the order `_class`, `key`, `imports`, `disabledModules`,
  `options`, `config`; a module that declares `options` puts everything else
  under `config`. Clan services: `_class`, `manifest`, `roles`, `perMachine`
- `let`: `inherit` lines first, then `cfg = config.liberion.<path>;` (always
  named `cfg`), then the rest
- Bind repeated long attribute paths and noisy compound expressions once in
  the enclosing `let`; use descriptive intermediate values instead of nested
  interpolation. Prefer `inherit (path) name;` when the leaf name is clear.
  Module configuration bindings belong at module scope; helpers bind values
  inside the function that owns them. Do not hoist module arguments out of
  their scope or add aliases for short, single-use expressions.
- Helper and data files a module imports explicitly follow the head rule only
- `checks.style` (`scripts/style/`) enforces head and key ordering, that
  relative paths match file name case (macOS would accept a wrong one that
  fails on Linux), and that files under `modules/` do not start with their
  directory's name (`whatsapp/idle-guard.sh`, not `whatsapp/whatsapp-idle-guard.sh`),
  in `just check`. Abbreviated prefixes (`homebrew/brew-*`) are a review call;
  feature boundaries and extraction choices require review too
- Names that leave the repository (job, service and derivation names, launchd
  labels, logs, binaries) keep the module prefix (`whatsapp-idle-guard`):
  those namespaces are flat, so only the file name drops it

Helpers live in `lib/` (`lib.liberion`, assembled in `lib/default.nix`); read it before writing a
module, its exports are the list, not this file. Prefer precise types (`enum`,
`package`, `port`) over `str`. Before writing systemd env serialization, zsh
integration caching, SSH host/port formatting, fleet peer enumeration,
launchd labels or checkout jobs: grep `lib/services.nix` and `lib/fleet.nix`.
The helpers exist; reinventing them is a defect.

Shared code goes in `lib.liberion`, not in copies. Before writing a block, grep
`modules/` for the same shape: launchd agent, activation snippet, `defaults`
write, `launchctl asuser`, option boilerplate. When a second module repeats the
same policy, extract a helper into the matching `lib/` file and migrate every
equivalent caller in the same change. Pure helpers get behavioral cases in
`tests/default.nix` `libFailures`. Shell scripts read from a file take the
helper's output as an argument instead of re-typing it. Values that come from
`identity.nix`, another option or a package are referenced, never hardcoded.

Resolve Nix-managed executables with `lib.getExe` (or `lib.getExe'` for another
binary), bind the result in `let`, and interpolate that binding in commands.
Prefer the configured program's `package` option to a second package choice.
Shell builtins, documented OS binaries and `writeShellApplication` commands
covered by `runtimeInputs` do not need redundant store-path wrappers. A command
executed on another machine needs that machine's runtime contract, not a local
store path.

Promote shared policy, not merely similar syntax. Reuse a local helper within
one feature; move it into `lib.liberion` when separate features share the same
contract. Keep inputs explicit and migrate all equivalent callers together.
Do not add a wrapper that only renames an existing Nix or library operation.

Keep moves and their caller updates in one logical change. Do not split a
rename-only commit from import or namespace updates when the intermediate tree
would no longer evaluate. Verify refactors against a stable baseline captured
before editing, not snapshots taken while other agents mutate the tree.

Keep shared values authoritative across generated configuration and runtime
code. Pass them through a supported data or props boundary instead of repeating
constants in Nix and JavaScript. Do not template executable source to share data.

For external assets and mods, prefer a pinned `flake = false` source input
over copied upstream code. Keep customisation in supported configuration or
props; a local patch is an explicit maintenance commitment. Generate derived
JSON from Nix when bindings remove duplicated values, but keep executable
JavaScript and artwork as source files.

Paths never climb parent directories (the `no-parent-paths` hook rejects it in
`.nix` and `.sh`). Siblings use `./x`. Anything else is anchored at the
repo root: a feature through `inputs.self.<class>Modules.<name>`, any other
file through `self + "/path"` (`inputs.self` in Home Manager), `lib/` through
its `root` argument, scripts through a root argument or
`git rev-parse --show-toplevel`.

In-repo Clan services: `modules/services/<name>/default.nix`
(`_class = "clan.service"`), registered in `clan.nix` as
`modules.<name> = ./modules/services/<name>;` and instantiated under
`inventory.instances.<name>` with `module = { input = "self"; name = "<name>"; };`.

### Scripts
Scripts are Python; another language needs a reason written in its PR.
Agents maintain this repository, so scripts use the language whose gates
catch their mistakes: basedpyright, Ruff and branch coverage check Python,
shellcheck only lints shell. `checks.style` rejects every `.sh` except
`bin/nix-install.sh`, which installs Nix where no Nix Python exists yet.
Inline `writeShellScript` snippets of a few lines without branching stay in
Nix. A script lives beside the module that runs it; a tool several modules
share becomes its own package.

- Python runs only through `lib.liberion.pythonScript pkgs { name; script;
  libraries; runtimeInputs; runtimeEnv; }`: the nixpkgs `python3`,
  third-party packages from `python3Packages`, external executables on PATH
  through `runtimeInputs` and fixed configuration through named `runtimeEnv`
  values rather than long positional argument lists. A package missing from
  nixpkgs is the point to evaluate uv2nix, not a hand-pinned wheel
- `lib/liberion.py` ships beside every `pythonScript` as `import liberion`:
  JSON aliases and parsing, atomic writes, file locks and owned-state
  reconciliation. Grep it before writing any of those; a contract a second
  script repeats moves there with its callers in the same change
- Tests live in `tests/` beside the script and drive it through its real
  entry point; fakes stand in only for the network, the clock and external
  executables. Shared pytest fixtures and helpers (loopback servers,
  `load_module`, narrowers, `shell_script`, `free_port`, `static_get_server`)
  live in the root `conftest.py`; test files never define their own copies —
  extend `conftest.py` and migrate copies in the same change
- The root `pyproject.toml` holds tool configuration only. Ruff (`ALL`,
  preview) runs through treefmt; `checks.python` runs basedpyright (`all`)
  over every `.py`, then pytest under coverage with 100% branch coverage of
  `lib/`, `modules/`, `scripts/ci/` and `scripts/style/`. No `# type: ignore`,
  `# pyright: ignore` or `# pragma: no cover`; a `# noqa` names a real Ruff
  code and a reason; a new ignore goes in `pyproject.toml` with the reason in
  its PR. In the dev shell: `pytest`, `basedpyright`, `ruff check`
- CI entry points run on runners through Nix's interpreter
  (`nix run --inputs-from path:. nixpkgs#python3 -- scripts/ci/...`); never
  rely on a runner's system Python
- User services use `lib.liberion.userService`; scheduled one-shot jobs use
  `userJob`. Express lifecycle policy through their supported inputs rather than
  stripping generated module attributes. Keep service-specific conditions local.

### Gotchas
- Import order is merge order for list options. Harmless for package lists,
  but PATH (`home.sessionPath`) and script snippets are order-sensitive: pin
  them with `lib.mkBefore`/`lib.mkAfter`, never rely on import order
- darwin Nix: Determinate Nix owns `/etc/nix/nix.conf` and GC, so
  `nix.enable = false`. Daemon options go in `determinateNix.customSettings`,
  never `nix.settings`. `liberion.nix.caches` feeds whichever applies
- `modules/base/nixpkgs/` sets `nixpkgs.config`/overlays only when
  `nixpkgs.pkgs` is unset: Clan injects its own `pkgsFor` for vars
- `clan.core.enableRecommendedDefaults` is off in base; profiles opt in
- Boot loaders live in `features/boot/`; base only sets baselines
- SSH: `cli/ssh` is the personal `~/.ssh/config`. Fleet `Host` blocks come from
  `network/sshd` into `/etc/ssh/ssh_config` (read after the user file), built
  from Clan inventory metadata without evaluating peers. Base imports
  `network/sshd` everywhere: sshd listens on 22 and the fleet port
  (`identity.nix`, for networks that block 22) and trusts only declared keys
  (no `~/.ssh/authorized_keys`). Tailscale SSH is off (`--ssh=false`) so
  tailnet access obeys the same keys; everything SSH-related reads the port
  from `lib.liberion.identity`
- Transport: Tailscale is one network, not a dependency. Clan reaches
  machines through the `internet` (MagicDNS name) and `lan`
  (`<m>.local`, avahi) instances, and host certificates cover both domains.
  Replacing Tailscale means another network instance plus `meta.domain`
- `services.tailscale.extraUpFlags` only applies with `authKeyFile`; persistent
  flags go in `extraSetFlags`
- `desktop/session` exports `liberion.desktop.session.apps.*` as environment
  variables that window manager configs read; WM features import `session`
- X11 WM features add their alias name to `liberion.desktop.xsession.launchers`
  instead of hardcoding startx aliases; workspace 1-9 focus/move keybindings are generated with
  `lib.liberion.wm.forWorkspaces`, never enumerated by hand
- `shells/rex` (imported by no machine) peers derive from inventory via
  `lib.liberion.fleetMembers` excluding the `archived` and `wsl` tags; there is
  no peers file
- `network/dhcp` and NetworkManager are mutually exclusive (NM forces
  `networking.useDHCP = false`)
- `hardware/disko-xfs` wipes its target device on install; use `/dev/disk/by-id`
- Hardware on NixOS machines with `facter.json` comes from nixos-facter (Clan
  wires it). Don't hand-write kernel modules, microcode or `hostPlatform` there;
  switch off unwanted detections with `hardware.facter.detected.<x>.enable = false`.
  Regenerate with `clan machines update-hardware-config <m> --backend nixos-facter`
- Files deployed verbatim (scripts, WM configs) are compared by content: any
  edit, comments included, shows up in `just report`
- A machine home that must skip `modules/base` home (headless servers) is a
  `_home.nix` the machine imports itself: `machineModule` adds the base home to
  any `home.nix`, and `/_` paths are invisible to discovery
- Evaluate attributes with `nix eval path:.#nixosConfigurations.<m>.config.<opt>`
  (`darwinConfigurations`, `homeConfigurations."<user>@<host>"`, inventory under
  `clan.inventory`); `path:.` reads the working tree without the dirty-tree
  warning. Don't guess other flake attributes: `nix flake show path:.` lists them
- A machine's `clan.nix` entry and `machines/<name>/` describe the target
  state; its `readme.md` says when the hardware runs something else today

### darwin patterns
- launchd opens `StandardOutPath`/`StandardErrorPath` eagerly: create
  state/log dirs in a `home.activation` step first. User jobs and services
  log to `~/Library/Logs/<name>.log` through `lib.liberion.launchdLog`; the
  nightly `maintenance` task `logs` trims them in place (same inode, so
  launchd's open O_APPEND descriptor keeps working). Never rotate them by
  rename
- launchd agents need executables that survive generations: stage them at a
  stable path instead of a store path. Launch GUI apps via `/usr/bin/open -a`
- Wrap store executables in `/bin/wait4path /nix/store` (nix-darwin `command`)
  when a daemon can start before the store volume mounts. `wait4path` only
  rechecks on mount events, so a daemon waiting for a sops secret file polls
  for it instead: sops-nix mounts its ramfs before writing the files
- Removing a feature must undo what it wrote. `modules/base/reconcile`
  records what the configuration owns and, on the next switch, deletes what
  no module claims anymore. Preferences go through `system.defaults`
  (`CustomUserPreferences` for app domains) or
  `liberion.darwin.defaults.currentHost` (ByHost), which are tracked
  automatically. Anything an activation script writes itself must be claimed
  in `liberion.darwin.owned.defaults` (a key, or a nested `path` inside one)
  or `liberion.darwin.owned.files`. `liberion.darwin.owned.files` entries may set
  `recursive = true` to remove a directory tree; a launchd label a feature
  disables with `launchctl disable` is claimed in
  `liberion.darwin.owned.launchdDisabled`, and removing the claim runs
  `launchctl enable` for it. A login shell set through `users.knownUsers`
  is claimed in `liberion.darwin.owned.shell`; removing the claim resets it to
  `/bin/zsh` unless it was changed since. Unreadable domains are kept and retried.
  A new nix-darwin `system.defaults` scope fails evaluation until it is mapped.
  Only what the configuration claimed is ever removed: apps, preferences and
  grants the owner set up by hand are never touched. A failing reconcile warns
  and retries on the next switch instead of aborting activation
- Privacy grants (TCC) cannot be given declaratively: macOS requires MDM, and
  macOS 27 removed silent Accessibility grants even there. Claim the grants a
  feature needs in `liberion.darwin.owned.privacy` so removing it revokes them
  (`tccutil reset`); the owner grants them once per machine
- Stock sshd socket activation is fixed to port 22, so `network/sshd` runs its
  own launchd daemon for other ports
- GUI apps come from Homebrew casks (`liberion.darwin.homebrew.apps`) or a nixpkgs
  `-bin` package that ships the vendor's `.app`, never a nixpkgs source build.
  TCC binds a grant to the code signature: a vendor-signed app keeps it across
  updates, an ad-hoc signed store build loses it on every rebuild. Check with
  `codesign -dr - <App>.app`: `cdhash` in the requirement means ad-hoc
- HM's Firefox wrapper can't wrap `firefox-bin`: set `programs.firefox.package =
  null` and install the package separately

### Tools (run from the repo root; `just` lists them)
Evaluation reads the working tree through `path:.`, so new files count without
`git add`. None of these touch a machine; only `just fmt` edits files.

From a laptop, run `just remote test report check` instead of the local gates:
it copies the working tree to a Linux host (`GATE_HOST`, default in the `justfile`) and runs
them there. Gates that edit files, such as `just fmt`, run locally.

- `just test`: run `tests/` (lib discovery + every machine keeps fleet SSH access); fast
- `just report [ref]`: what your change does to each machine and home (packages, files, services, users, env, PATH order, and the names of derivations whose own text or sources changed) versus `ref`; empty = no behaviour change; minutes
- `just snap`: print every machine/home drvPath, archived and unbuilt ones included, a quick "does it still evaluate"; fast. Build exclusions are the default of `scripts/ci/targets.nix`; evaluation checks pass `all = true`
- `just probes`: locally import every feature into a real host with `nix-eval-jobs`; `probes.nix` takes `target`/`part`/`parts` so the run can shard (`ci.py probe <host>/<part>/<parts>`); fails if the set that does not evaluate differs from `tests/probe-errors.txt` (`PROBE_WORKERS`, default one per core capped so workers at `PROBE_MAX_MEMORY` fit in half of RAM; `PROBE_MAX_MEMORY`, default 2048 MiB); slow
- `just drvdiff [ref]`: prove a pure refactor, machine, home **and** per-feature drvPaths identical to `ref` (the only check covering features no machine uses); slow
- `just check [part...]`: the CI `check` parts, all of them by default: `flake` (flake-checker, `nix flake check` with `--all-systems` on Linux: formatting, lint hooks, tests), `hosts` (evaluates every darwin machine and home), `python` (basedpyright, and pytest with coverage of everything outside `modules/features/ai/`), `python-ai` (the same tests for `modules/features/ai/` except `cliproxyapi/`) and `python-cliproxyapi` (the same tests for `modules/features/ai/cliproxyapi/`), all x86_64-linux, so a Mac needs a Linux builder for them, `vars` (`clan vars check`); CI gives each part its own runner in `check-parts`, gated by the required `check` job, and `scripts/ci/tests/` fails when that matrix misses a part; minutes
- `just fmt`: treefmt (`flake/dev.nix`: nixfmt, shfmt, just); use this, not `nixpkgs#nixfmt`; fast
- `just build-all`: build every machine and home this platform can build, nothing is activated; very slow, needs disk
- `just closure <sub>`: closure and dependency facts as JSON (`scripts/ci/closure.py`); fast, never builds. Targets: a store path, `current`, or a name from `targets.nix` that is already built
  - `size <t>`: total bytes, largest paths, and `retaining`: bytes gone if every reference to that path vanished, an upper bound and not a removal estimate
  - `savings <t> <pkg>...`: bytes freed by dropping packages from the package lists, and who still keeps each one (`keptBy`). Answer "should we remove X" with this, never with a path's own or retained size
  - `why <t> <pkg> [--precise]`: shortest chain from the root and direct referrers; `--precise` adds the files holding each reference
  - `dupes <t>`: one name-version built several ways (`sameName`, differing inputs) and one package at several versions (`versions`), with wasted bytes
  - `graph <t> [--from pkg] [--depth n]`: nodes and edges below a path, for tree questions
  - `diff <old> <new>`: version and size changes between closures (`dix`), e.g. two `/nix/var/nix/profiles/system-*-link`
  - `inputs`: upstreams locked more than once in `flake.lock` and lock nodes per root input; a duplicate is a missing `follows`
- `just jobs list [--failed]` / `just jobs show <name>`: health of the launchd agents and daemons (Darwin) or user units (Linux) this repo installs on the current host, as JSON (`scripts/ci/jobs.py`): state, pid, runs, last exit, log path and size; `show` adds the last 40 log lines (journal on Linux). `--failed` means down after a nonzero exit, so a keepalive service that restarted is not listed. Start here for "is something broken on this machine"

- Before handing off any change: `just report` (state the result), then `just check`
- CI runs `just probes`, split across runners, on every push and PR. Run it
  before pushing only to debug a probe failure or after changing
  `scripts/ci/probes.nix`, module discovery or `tests/probe-errors.txt`
- Changes reach `dev` through a PR that merges once the required checks pass. A
  direct push bypasses the ruleset and can leave `dev` red. The task is not done
  until the PR is merged and the `ci.yml` run on `dev` is green
- A gate that cannot run (no Linux builder, builder offline) is a failed gate:
  say so, never push on the part that passed
- A script's tests change in the same commit as its environment variables,
  arguments or defaults; run every test that reads the value, shell tests in
  `tests/` included
- A refactor that should not change behaviour: `just report` must be empty; for
  changes to features no machine imports, also `just drvdiff`. Explain any drvPath
  diff with `nix run nixpkgs#nix-diff -- <old.drv> <new.drv>`.
  A change to a `lib.liberion` helper is byte-sensitive: `just report` must be
  empty before handoff, verified against a clean baseline (`drvdiff` on a dirty
  tree compares a `path:` copy, so source-hash noise makes identical drvs
  impossible for any content edit). Any diff means the helper is
  under-parameterized: fix the helper, not the diff
- `tests/probe-errors.txt` lists modules expected not to evaluate on their probe
  host (`scripts/ci/probes.nix`): genuine platform mismatches only, e.g. a
  Linux-only home feature probed on darwin. Add a line when your feature is one
- Lint hooks (`flake/dev.nix` pre-commit: treefmt, deadnix, statix, shellcheck,
  actionlint, zizmor, no-parent-paths) run on `git commit` in the dev shell
  (`nix develop`) and in `just check`; `git push` runs `just test` and
  `just snap` first
- The synthetic probe hosts (one Linux, one Darwin) are their own Clan instance
  rooted at `scripts/ci/`, so no real machine, tag, profile or feature leaks
  into probes. `just report`
  fingerprints repo files by content, so pure moves are invisible to it

### Installing a NixOS machine
Owner-run (it wipes a disk), but an agent prepares the repo and the commands.
Source: `clan-core` `pkgs/clan-cli/clan_lib/machines/install.py`,
`docs/src/getting-started/getting-started-physical.md`, nixos-anywhere `src/nixos-anywhere.sh`.

1. Repo: `inventory.machines.<m>` with tags, `machines/<m>/configuration.nix`,
   a `disk.nix` (or `hardware/disko-xfs`) whose device is a `/dev/disk/by-id/`
   path matched by serial, `readme.md`. Tag `server` only after step 4
2. Live ISO, on the console: `sudo passwd root`, `ip -br a`. Its sshd already
   accepts root; everything else runs remotely. Keep a laptop awake for the
   whole install: `ssh root@<ip> systemd-run --unit=keep-awake systemd-inhibit
   --what=sleep:idle:handle-lid-switch sleep infinity` (a transient unit
   survives the SSH session; NixOS `/etc` is read-only, so don't mask units or
   edit `sshd_config` there)
3. Hardware: `clan machines update-hardware-config <m> --target-host root@<ip>
   --backend nixos-facter` writes `facter.json` over plain SSH.
   `init-hardware-config` kexecs, which a live ISO does not need. Confirm the
   disk serial with `lsblk -o NAME,SIZE,MODEL,SERIAL` on the ISO and unplug or
   identify every other disk (installer USB included)
4. `clan vars generate <m>`
5. `CLAN_NO_COMMIT=1 clan machines install <m> --target-host
   'root@<ip>?ServerAliveInterval=15&ServerAliveCountMax=4' --phases disko,install
   --build-on local --update-hardware-config none`. `CLAN_NO_COMMIT` stops Clan's
   auto-commits so the change lands as a normal commit. nixos-anywhere forces
   `StrictHostKeyChecking=no` and `UserKnownHostsFile=/dev/null`, so known_hosts
   options passed to the install are ignored; the ISO's changing host key
   only matters to your own `ssh` calls. Don't run other SSH sessions against
   the ISO during the install: nixos-anywhere opens a fresh connection per
   command, and a burst can trip OpenSSH's per-source penalties
   (`kex_exchange_identification: ... Not allowed at this time`). The penalty
   expires; wait a few minutes and rerun the failed phase
6. Interrupted after disko: rerun with `--phases install` only if the ISO did
   not reboot (`findmnt /mnt` shows the target). After a reboot `/mnt` is gone
   and an install would land in the ISO's tmpfs: rerun from `disko`, or mount
   first with disko's `--mode mount`
7. First boot: `sudo tailscale up` on the console (the `tailscale` feature
   carries no auth key), then check `systemctl --failed`, `findmnt`, and that
   `ssh -p <identity sshPort> <m>` works. Later changes: `just deploy <m>`

### Deploying
Deploys are supervised: the owner agrees, agents may execute.
- An agent may run `just deploy <m>` (`clan machines update` arguments, e.g.
  `--tags server`) or start the `deploy` workflow without asking first only
  when the change is merged into `dev`, `just check` passes, and it is
  non-disruptive: no boot loader, kernel, disk, network, SSH access, user or
  secret-rotation change. Say which machines it touches before starting, then
  verify each one (`systemctl --failed`, SSH on the fleet port) and report
- Anything else waits for the owner's explicit go: disruptive or unmerged
  changes, the first deploy of a new access path, and a machine whose
  `readme.md` says it does not run its target system yet
- darwin: `clan machines update` needs non-interactive sudo on the Mac. Cachix
  Deploy agents switch without sudo once the owner approves the run in the
  `production` environment

### Not for agents
- `just switch`, `build`, `boot`, `home`: local `nh` runs on the owner's machine
- `just update`: flake inputs are updated by Dependabot PRs
- `just clean`, `optimise`, `repair`, `bin/nix-install.sh`: host maintenance
- Do not commit or push unless asked. Never print values from `sops/` or `vars/`;
  generate secrets with `clan vars generate <machine>`, never by hand

### CI (`.github/workflows/`)
- `ci.yml`: `just check` (Linux; it evaluates darwin too). `probe-shards`
  runs one `<host>/<part>/<parts>` probe target per runner (sorted module
  names alternate across shards), gated by the required
  `probes` job; on PRs the `just report` summary against the base branch.
  Each shard compares its output against the matching subset of
  `tests/probe-errors.txt`. The matrix is the only place that
  holds shard counts, and `scripts/ci/tests/` fails when it skips a part of
  a host. Pushes that only touch docs (`**/*.md`, `docs/`,
  `COPYING`) skip it; PRs always run it because the `dev` ruleset requires
  `check`, `probes` and `builds`, and a path-filtered required check never
  reports and blocks merge
- A push to `dev` whose files match a tree a pull request already passed skips
  the parts and probes: `record` uploads an artifact named after the tested tree
  and `tested` looks it up. Any miss or error runs everything
- `build.yml`: every entry of `scripts/ci/build-targets.json` gets a runner
  that evaluates its target, stops if the Cachix cache has it (`ci.py
  build-uncached`), and otherwise builds and pushes it. The list exists so no
  job has to evaluate the fleet before the builds start; `tests/` fails when
  it differs from `scripts/ci/targets.nix` and prints the right value. Dev
  shells are targets too so sandboxes substitute `clan-cli`
- `nix-store.yml`: on `dev`, packs Nix, the flake inputs and the tools CI runs
  into a squashfs image in the Actions cache, once per `flake.lock`. `ci.yml`
  jobs mount it as `/nix` (`setup-nix` with `image: "true"`); without an image
  they install Nix, and with an older one they fetch what changed. Pull requests
  can read it but not replace it. Jobs that push to Cachix always install Nix
- `deploy.yml`: after a successful `build.yml` push run on `dev` (or a manual
  dispatch), the `ci` job waits for the `ci.yml` push run of the same commit
  and stops the deploy unless it passed. `ci.py deploy-spec` maps each machine in the
  `cachix-deploy` `agent` role (`clan.nix`) to its target from
  `deploy-targets.nix` and fails if any is missing from the cache, so agents
  only ever substitute. The `activate` job waits for approval in the
  `production` environment, declared in `.github/settings.yml` (the Settings
  app deletes environments that file omits), then runs `cachix deploy
  activate`. A newer deploy run cancels one still awaiting approval
- Cachix Deploy agents: the `cachix-deploy` service (`modules/services/`).
  Each agent's token is a Clan var prompt (`clan vars generate <m>`); a new
  agent's first activation is a `just deploy`/`switch`, since no agent runs yet
- `dependabot.yml` + `auto-merge.yml`: grouped update PRs that merge themselves
  once the required checks pass, so updates land already built and cached.
  Dependabot's proxy blocks git.clan.lol and Dependabot does not track the rex
  tarball, so clan-core and rex are updated by hand. Do not add a `registries`
  entry without credentials: Dependabot appears to keep running the previous
  configuration when it cannot use the file. After changing `dependabot.yml`,
  check that a "Dependabot Updates" run starts and that its job definition has
  the change.
  `auto-merge.yml` runs on `pull_request` (GitHub blocks `pull_request_target`
  in public repositories by default) and never checks out PR code. The
  `home-manager` entry under `ignore` keeps Dependabot on the release that
  clan-core pins; raise it with every NixOS release migration
- `flake-checker` runs without `--check-outdated`: nixpkgs freshness belongs to
  Dependabot, not unrelated PRs
- `scripts/ci/ci.py` is one Python CLI (`ci.py <subcommand>`) that `justfile`
  and the workflows run through `nix run --inputs-from path:. nixpkgs#python3`;
  temporary state is removed by `try`/`finally` plus signal handlers that
  re-raise HUP/INT/TERM
- Waiting on a PR: one blocking `gh pr checks <N> --watch --interval 60`
  with a shell timeout, never sleep loops. Give checks a moment to register
  right after `gh pr create`. A run that looks stuck: inspect
  `gh run view <id> --json jobs` instead of waiting longer

### Upstream references
When unsure how something works, read the source rather than guessing. Check
the version pinned in `flake.lock` first
- Clan: `git.clan.lol/clan/clan-core` (`clanServices/`, `nixosModules/clanCore/`,
  `pkgs/clan-cli/`, `docs/`)
- Options and module source: `NixOS/nixpkgs` (`nixos/modules/`), `nix-darwin/nix-darwin`,
  `nix-community/home-manager`
- Nix CLI behaviour: `NixOS/nix` (`src/nix/`, release notes under `doc/manual/`)
- Clan fleets to copy patterns from: `Mic92/dotfiles`, `nix-community/infra`
- Server defaults: `nix-community/srvos`
- Tools used here: `nix-community/nix-eval-jobs`, `nix-community/nh`,
  `numtide/treefmt-nix`, `cachix/git-hooks.nix`, `nix-community/nixos-facter-modules`,
  `nix-community/nix-index-database`

### Conventions
- Skills: load nix and clan skills before writing Nix
- Comments: none by default. Structural knowledge goes in this file; a comment
  stays only where removing the line it guards would silently break something
  (upstream bug refs, opaque IDs, magic values)
- Module `readme.md`: optional, a bullet list of rules the code cannot show and
  that cause a real mistake when ignored (manual one-time steps, commands never
  to run by hand, safety invariants). Never a restatement of the code, history,
  rejected options, measurements or to-dos. A rule tied to one line is a
  comment on that line instead; a module without such rules has no readme
- Module `maintenance.md`: optional, for a module that relies on upstream
  behaviour no check here covers. Read it before updating or debugging that
  module against a new upstream version. It opens with the concrete trigger for
  running it, states the versions its facts were observed on, and maps each fact
  to the code that depends on it and to where to verify it upstream. Reverify
  every fact on the new version, and prefer a test here over a fact there
- This file holds no state. If an edit here would need updating when a machine,
  tag, import, version or count changes, point to the source file instead.
  No dates, PR numbers, timings or measurements either: they go in the PR
- `flake.nix` is flake-parts: Clan, treefmt-nix and git-hooks come in as
  their flake modules and are configured, not wired by hand. One `pkgs`
  per system (`perSystem._module.args.pkgs`, overlays + `allowUnfree`) feeds
  Clan (`clan.pkgs`), checks and the dev shell; other outputs reach it via
  `withSystem`. A new per-system output is a `perSystem` attribute in a
  `flake/` module, using `inputs'`/`self'` instead of `${system}` lookups.
  `lib.liberion` stays the module discovery; flake-parts' `flake.modules`
  does not replace it
- Inputs: `nixpkgs`, `flake-parts`, `treefmt-nix` and every `systems` follow
  clan-core, so `flake.lock` keeps one copy of each; a new input that
  brings its own copy gets a `follows`. The dev shell has no LSPs (editors
  bring their own)
- After editing `.agents/setup`, stale Amp snapshots stay until
  `amp projects snapshots delete anntnzrb/rice`
