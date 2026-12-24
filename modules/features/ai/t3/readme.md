# T3 Code

- Never pass `--tailscale` to T3 commands; publish through `liberion.network.tailscale.expose`.
- After regenerating the `cliproxyapi-management` var and deploying, delete the `cliproxy` usage provider in every T3 server; the next sync adds it back with the new key.
- Darwin: grant **Full Disk Access** and **Accessibility** once to `~/.t3/runtime/launcher/t3`.
