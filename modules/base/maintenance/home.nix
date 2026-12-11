{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (lib.liberion.module) mkOpt' mkReq';

  cfg = config.liberion.maintenance;

  scratch = lib.liberion.pythonScript pkgs {
    name = "scratch";
    script = ./scratch.py;
  };

  logs = lib.liberion.pythonScript pkgs {
    name = "logs";
    script = ./logs.py;
  };

  runner = pkgs.writeShellScript "maintenance-runner" ''
    set -u
    failed=0
    ${
      builtins.attrNames cfg.tasks
      |> map (name: ''
        echo "maintenance: [${name}] running..."
        if ${lib.escapeShellArgs cfg.tasks.${name}.command}; then
          echo "maintenance: [${name}] ok"
        else
          echo "maintenance: [${name}] failed (exit $?)" >&2
          failed=1
        fi
      '')
      |> lib.concatStringsSep "\n"
    }
    exit "$failed"
  '';
in
{
  imports = [
    (lib.liberion.userJob {
      name = "maintenance";
      description = "Reclaim package caches and stale scratch";
      command = [ "${runner}" ];
      schedule = "nightly";
      timeout = 1800;
    })
  ];

  options.liberion.maintenance = {
    tasks = mkOpt' (lib.types.attrsOf (
      lib.types.submodule {
        options = {
          command = mkReq' (lib.types.listOf lib.types.str);
        };
      }
    )) { };

    logs = {
      maxBytes = mkOpt' lib.types.ints.positive (5 * 1024 * 1024);
      keepBytes = mkOpt' lib.types.ints.positive (1024 * 1024);
    };
  };

  config.liberion.maintenance.tasks.scratch.command = [ (lib.getExe scratch) ];

  config.liberion.maintenance.tasks.logs =
    lib.mkIf pkgs.stdenv.hostPlatform.isDarwin
      {
        command = [
          (lib.getExe logs)
          "${config.home.homeDirectory}/Library/Logs"
          "--max-bytes"
          (toString cfg.logs.maxBytes)
          "--keep-bytes"
          (toString cfg.logs.keepBytes)
        ];
      };
}
