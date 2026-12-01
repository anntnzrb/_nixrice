# Paseo desktop

- **Manage built-in daemon** must stay off, or the app replaces the service's
daemon on a version mismatch; the sync job merges `manageBuiltInDaemon = false`
into the desktop settings and turns it back off when the app flips it.
