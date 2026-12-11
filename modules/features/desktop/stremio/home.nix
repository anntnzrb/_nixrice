{ lib, pkgs, ... }:
let
  isDarwin = pkgs.stdenv.hostPlatform.isDarwin;
  cacheClean = lib.liberion.pythonScript pkgs {
    name = "streaming-cache-clean";
    script = ./cache-clean.py;
    runtimeInputs = lib.optional (!isDarwin) pkgs.procps;
    runtimeEnv = {
      PGREP = if isDarwin then "/usr/bin/pgrep" else "pgrep";
      CACHE_SUBDIR =
        if isDarwin then
          "Library/Application Support/stremio-server/stremio-cache"
        else
          ".stremio-server/stremio-cache";
    };
  };
in
{
  liberion.maintenance.tasks.stremio.command = [ (lib.getExe cacheClean) ];
}
