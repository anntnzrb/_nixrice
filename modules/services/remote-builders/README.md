x86_64-linux remote Nix builders for the fleet's Macs.

The `builder` role goes on a NixOS machine that accepts builds over ssh-ng; the
`client` role goes on a nix-darwin machine that offloads x86_64-linux builds to
them. Clients authenticate with their admin user's `user-ssh` vars key, so a
client machine must carry the `admin` tag — the module asserts this.

Builders are reached at `<name>.<clan domain>` on the fleet SSH port, with host
keys pinned into `programs.ssh.knownHosts` from the builder's vars. Client
settings:

- `defaultBuilders`: builder names Nix uses when a command does not pick any.
  Empty means no distributed builds. Every name must have the builder role.
- `maxJobs` (builder side): concurrent jobs a client may run on that builder.

Per-builder static machine lines also land in `/etc/nix/builders/<name>` for
tooling that reads them directly.
