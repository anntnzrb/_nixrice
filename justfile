host := `hostname -s`

# pipe-operators reaches machine nix.conf only after the first switch carrying
# it; keep evaluation bootstrapped until then (and for fresh checkouts).
export NIX_CONFIG := env_var_or_default("NIX_CONFIG", "") + "\nextra-experimental-features = pipe-operators"

_default:
    @just --list

[macos]
build builder="":
    nh darwin build . {{ if builder == "" { "" } else if builder == "local" { "-- --builders ''" } else { "-- --builders @/etc/nix/builders/" + builder } }}

[linux]
build:
    nh os build .

[macos]
switch builder="":
    nh darwin switch . {{ if builder == "" { "" } else if builder == "local" { "-- --builders ''" } else { "-- --builders @/etc/nix/builders/" + builder } }}

[linux]
switch:
    nh os switch .

[linux]
boot:
    nh os boot .

home target="annt@wsl":
    nix build '.#homeConfigurations."{{ target }}".activationPackage'
    ./result/activate

deploy *args:
    nix develop -c clan machines update {{ args }}

admins:
    nix develop -c nix run --inputs-from path:. nixpkgs#python3 -- scripts/ci/ci.py admins

check *parts:
    nix run --inputs-from path:. nixpkgs#python3 -- scripts/ci/ci.py check {{ parts }}

test:
    nix build --no-link "path:.#checks.$(nix eval --raw --impure --expr builtins.currentSystem).tests"

report ref="HEAD":
    nix run --inputs-from path:. nixpkgs#python3 -- scripts/ci/ci.py report {{ ref }}

probes:
    nix run --inputs-from path:. nixpkgs#python3 -- scripts/ci/ci.py probes

# Run gates on a Linux host against this working tree: `just remote check probes`.
[positional-arguments]
remote +gates:
    ssh "${GATE_HOST:-oulu}" "rm -rf .cache/rice-gates"
    nix run --inputs-from path:. nixpkgs#rsync -- -a --no-perms --exclude-from=.gitignore ./ "${GATE_HOST:-oulu}:.cache/rice-gates/"
    ssh "${GATE_HOST:-oulu}" "cd .cache/rice-gates && for gate in $*; do nix run --inputs-from path:. nixpkgs#just -- \$gate || exit; done"

snap:
    nix run --inputs-from path:. nixpkgs#python3 -- scripts/ci/ci.py snap

drvdiff ref="HEAD":
    nix run --inputs-from path:. nixpkgs#python3 -- scripts/ci/ci.py drvdiff {{ ref }}

# Closure facts as JSON; `just closure --help` lists the subcommands.
closure *args:
    @nix shell --inputs-from path:. nixpkgs#python3 nixpkgs-unstable#dix -c python3 scripts/ci/closure.py {{ args }}

# Health of this host's managed jobs as JSON; `just jobs --help` lists the subcommands.
jobs *args:
    @nix run --inputs-from path:. nixpkgs#python3 -- scripts/ci/jobs.py {{ args }}

build-all:
    nix run --inputs-from path:. nixpkgs#python3 -- scripts/ci/ci.py build

fmt:
    nix fmt

update *inputs:
    nix flake update --commit-lock-file --option commit-lockfile-summary "flake: update lockfile" {{ inputs }}

clean:
    nh clean all

optimise:
    sudo nix store optimise

repair:
    sudo nix-store --verify --check-contents --repair
