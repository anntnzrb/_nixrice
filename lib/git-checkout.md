# Git source checkouts

Rules for working with `lib.liberion.gitCheckout` checkouts:

- A checkout must have exactly one updater. If `update` tooling is configured, it must not schedule its own fetching on top.
- Git authentication must already be available without an interactive prompt.
- Only fast-forward updates are allowed, with a clean tree (no untracked files). Manual edits, working branches, or local commits in a checkout break updates — they are left untouched and the update fails visibly.
- On Linux, persistent operation after logout requires lingering configured separately.
