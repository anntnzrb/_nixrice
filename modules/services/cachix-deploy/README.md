Cachix Deploy agents that activate systems CI already built and cached.

Every machine with the `agent` role runs a Cachix Deploy agent named after
itself, so the deploy pipeline can push activations without a source checkout
on the target. The agent token is a hidden per-machine vars prompt rendered
into an env file; enter it once per machine with `clan vars update`.

On NixOS the stock `services.cachix-agent` module is used. On nix-darwin there
is no usable upstream module (it asserts `nix.enable`, which Determinate Nix
disables), so a launchd daemon runs the agent directly: it waits for the vars
env file to appear before starting, because secrets are materialized after the
daemon itself. The agent profile is `system`, matching darwin-rebuild's system
profile.
