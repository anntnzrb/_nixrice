{
  config,
  inputs,
  lib,
  pkgs,
  ...
}:
let
  account = "cliproxyapi";
  stateDir = "/var/lib/${account}";
  releases = "${stateDir}/releases";
  secretsFile = "${stateDir}/secrets.json";
  modelsCache = "${stateDir}/models.json";
  runtimeConfig = "/run/${account}/config.yaml";
  managementKey =
    config.clan.core.vars.generators.cliproxyapi-management.files.key.path;
  authPort = 8318;

  quotaCredential = pkgs.writeText "opencode-go-quota.json" (
    builtins.toJSON { type = "opencode-go"; }
  );
  opencodeGo = pkgs.callPackage ./opencode-go.nix { };
  settings = lib.recursiveUpdate (import ./settings.nix { inherit stateDir; }) {
    plugins = {
      enabled = true;
      dir = "${opencodeGo}/lib";
      configs.opencode-go-quota = {
        enabled = true;
        config_path = runtimeConfig;
      };
    };
  };
  baseConfig = (pkgs.formats.yaml { }).generate "cliproxyapi-base.yaml" settings;
  release = lib.getExe (
    lib.liberion.pythonScript pkgs {
      name = "cliproxyapi-release";
      script = ./release.py;
    }
  );
  configureScript = lib.getExe (
    lib.liberion.pythonScript pkgs {
      name = "cliproxyapi-configure";
      script = ./configure.py;
      libraries = ps: [ ps.pyyaml ];
    }
  );
  authGateway = lib.getExe (
    lib.liberion.pythonScript pkgs {
      name = "cliproxy-auth-gateway";
      script = ./auth-gateway.py;
    }
  );

  install = "${release} install --state ${releases} --version latest";
  configure = "${configureScript} --settings ${baseConfig} --models-cache ${modelsCache} --management-key ${managementKey}";

  installIfMissing = pkgs.writeShellScript "cliproxyapi-install" ''
    [ -x "${releases}/current/cli-proxy-api" ] || exec ${install}
  '';

  update = lib.liberion.pythonScript pkgs {
    name = "cliproxyapi-update";
    script = ./update.py;
    runtimeInputs = [
      pkgs.coreutils
      pkgs.iproute2
      pkgs.systemd
      pkgs.util-linux
    ];
    runtimeEnv = {
      CPA_ACCOUNT = account;
      CPA_RELEASES = releases;
      CPA_RELEASE = release;
      CPA_CONFIGURE = configureScript;
      CPA_SETTINGS = baseConfig;
      CPA_MODELS_CACHE = modelsCache;
      CPA_RUNTIME_CONFIG = runtimeConfig;
      CPA_SECRETS = secretsFile;
      CPA_MANAGEMENT_KEY = managementKey;
      CPA_PORT = toString settings.port;
    };
  };
in
{
  imports = [
    inputs.self.nixosModules.tailscale
    (inputs.self + "/modules/features/ai/cliproxyapi/management-key.nix")
  ];

  clan.core.vars.generators.cliproxyapi-management.files.key = {
    group = account;
    mode = "0440";
  };

  programs.nix-ld.enable = true;

  users.users.${account} = {
    isSystemUser = true;
    group = account;
    home = stateDir;
  };
  users.groups.${account} = { };

  networking.firewall.interfaces.tailscale0.allowedTCPPorts = [ settings.port ];

  liberion.network.tailscale.expose.cliproxyapi-amp = {
    port = 443;
    target = "http://127.0.0.1:${toString authPort}";
    funnel = true;
  };

  systemd = {
    services = {
      cliproxyapi = {
        description = "CLIProxyAPI";
        after = [ "network-online.target" ];
        wants = [ "network-online.target" ];
        wantedBy = [ "multi-user.target" ];
        unitConfig.ConditionPathExists = secretsFile;
        serviceConfig = {
          User = account;
          Group = account;
          StateDirectory = [
            account
            "${account}/auth"
          ];
          StateDirectoryMode = "0700";
          RuntimeDirectory = account;
          RuntimeDirectoryMode = "0700";
          UMask = "0077";
          LoadCredential = "secrets.json:${secretsFile}";
          ExecStartPre = [
            installIfMissing
            (lib.escapeShellArgs [
              "${pkgs.coreutils}/bin/install"
              "-m"
              "0600"
              quotaCredential
              "${stateDir}/auth/opencode-go-quota.json"
            ])
            "${configure} --secrets %d/secrets.json --out ${runtimeConfig}"
          ];
          ExecStart = "${release} run --state ${releases} --config ${runtimeConfig}";
          TimeoutStartSec = "10min";
          Restart = "always";
          NoNewPrivileges = true;
          PrivateTmp = true;
          ProtectSystem = "strict";
          ProtectHome = true;
          ReadWritePaths = [ stateDir ];
        };
      };

      cliproxyapi-update = {
        description = "Update CLIProxyAPI release and model catalog";
        after = [ "network-online.target" ];
        wants = [ "network-online.target" ];
        serviceConfig = {
          Type = "oneshot";
          ExecStart = lib.getExe update;
          TimeoutStartSec = "10min";
          Nice = 19;
        };
      };

      cliproxy-auth-gateway = {
        description = "CLIProxyAPI token gate for Amp";
        after = [ "cliproxyapi.service" ];
        wants = [ "cliproxyapi.service" ];
        wantedBy = [ "multi-user.target" ];
        unitConfig.ConditionPathExists = secretsFile;
        serviceConfig = {
          User = account;
          Group = account;
          LoadCredential = "secrets.json:${secretsFile}";
          Environment = [
            "CLIPROXY_UPSTREAM=http://127.0.0.1:${toString settings.port}"
            "GATEWAY_PORT=${toString authPort}"
          ];
          ExecStart = authGateway;
          Restart = "always";
          NoNewPrivileges = true;
          PrivateTmp = true;
          ProtectSystem = "strict";
          ProtectHome = true;
        };
      };
    };

    timers.cliproxyapi-update = {
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnCalendar = "hourly";
        Persistent = true;
      };
    };
  };
}
