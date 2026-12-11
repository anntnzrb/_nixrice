# Paseo

- Control the daemon through its service, never `paseo daemon start` or `stop`:
  a second supervisor takes `~/.paseo` and the service crash-loops.
- The daemon and the desktop app rewrite their JSON configuration themselves,
  so never manage those files as store symlinks: the first write replaces the
  symlink with a plain file and the configuration silently detaches. Declare
  settings in `liberion.ai.paseo.settings`; the sync job merges them into the
  live file and removals of declared keys do not propagate.
- Enable providers, OMP included, in each host's **Settings → Providers**.
  `paseo daemon config set agents …` replaces every provider.
- Connect directly over the tailnet (**Add host → Direct connection**, port
  6767, SSL on); never pair through the relay.
- Never point a Paseo and a T3 agent at the same checkout at once. Paseo
  worktrees live in `~/.paseo/worktrees`, T3's in `~/.t3/worktrees`.
- Pick a metadata model the gateway serves under
  **Settings → Host → Metadata → Manual**.
- Do not install Paseo's skills from its settings; agents sync owns those
  directories.
