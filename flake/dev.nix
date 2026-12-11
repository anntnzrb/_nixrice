{ lib, self, ... }: {
  perSystem =
    {
      config,
      inputs',
      pkgs,
      ...
    }:
    let
      # nix-community/tree-sitter-nix cannot parse pipe operators yet;
      # pin mightyiam's unmerged PR head until upstream merges support
      # (https://github.com/nix-community/tree-sitter-nix/pull/159)
      styleLibraries = ps: [
        ps.tree-sitter
        (ps.tree-sitter-grammars.tree-sitter-nix.override {
          grammarDrv = pkgs.tree-sitter-grammars.tree-sitter-nix.overrideAttrs {
            src = pkgs.fetchFromGitHub {
              owner = "molybdenumsoftware";
              repo = "tree-sitter-nix";
              rev = "0bc17591265c0ad7466c91e25d047600f14cd77a";
              hash = "sha256-730bOLFHoaAtNpyGjOtenH/QaHjNJAPAEd6cFtmIupQ=";
            };
          };
        })
      ];
      moduleStyle = lib.liberion.pythonScript pkgs {
        name = "module-style";
        script = self + "/scripts/style/check.py";
        libraries = styleLibraries;
      };
      python = pkgs.python3.withPackages (
        ps:
        [
          ps.coverage
          ps.hypothesis
          ps.pytest
          ps.pytest-timeout
          ps.pytest-xdist
          ps.pyyaml
          ps.types-pyyaml
        ]
        ++ styleLibraries ps
      );
      pythonCheck =
        pkgs.runCommand "liberion-python"
          {
            nativeBuildInputs = [
              pkgs.basedpyright
              pkgs.git
              pkgs.openssl
            ];
          }
          ''
            cd ${self}
            basedpyright --pythonpath ${lib.getExe python}
            export COVERAGE_FILE=$TMPDIR/.coverage
            ${lib.getExe python} -m coverage run -m pytest
            ${lib.getExe python} -m coverage combine --quiet
            ${lib.getExe python} -m coverage report
            touch $out
          '';
    in
    {
      treefmt = {
        programs = {
          nixfmt = {
            enable = true;
            strict = true;
            width = 80;
          };
          shfmt = {
            enable = true;
            indent_size = 4;
            excludes = [ ".envrc" ];
          };
          just.enable = true;
          nixf-diagnose = {
            enable = true;
            ignore = [ "sema-primop-unknown" ];
          };
          ruff-check.enable = true;
          ruff-format.enable = true;
        };
        settings.formatter.shfmt.options = [
          "-ln"
          "posix"
          "-bn"
          "-ci"
        ];
      };

      pre-commit.settings.hooks = {
        treefmt.enable = true;

        deadnix = {
          enable = true;
          args = [ "--warn-used-underscore" ];
          settings.edit = true;
        };

        statix.enable = true;

        no-parent-paths = {
          enable = true;
          name = "no-parent-paths";
          description = "Reach other directories from the repo root (self, inputs.self, root), never through parent directories";
          files = "\\.(nix|sh)$";
          entry = toString (
            pkgs.writeShellScript "no-parent-paths" ''
              if ${pkgs.gnugrep}/bin/grep -nE '\.\./|/\.\.(["/)]|$)' "$@"; then
                echo "parent-relative paths are not allowed; anchor them at the repo root" >&2
                exit 1
              fi
            ''
          );
        };

        shellcheck = {
          enable = true;
          args = [
            "--enable=all"
            "-a"
            "-x"
            "-P"
            "SCRIPTDIR"
          ];
        };

        actionlint.enable = true;

        zizmor = {
          enable = true;
          args = [ "--no-exit-codes" ];
        };

        eval = {
          enable = true;
          name = "eval";
          description = "Run the lib tests and evaluate every machine and home before pushing";
          stages = [ "pre-push" ];
          pass_filenames = false;
          always_run = true;
          entry = toString (
            pkgs.writeShellScript "pre-push-eval" ''
              ${lib.getExe pkgs.just} test
              ${lib.getExe pkgs.just} snap >/dev/null
            ''
          );
        };
      };

      checks = {
        style = pkgs.runCommand "liberion-module-style" { } ''
          ${lib.getExe moduleStyle} ${self}
          touch $out
        '';
        tests =
          let
            failures = import "${self}/tests" { inherit lib self; };
            vendoredUpdater = import (self + "/modules/base/vendored/package.nix") {
              inherit pkgs;
            };
          in
          if failures == [ ] then
            pkgs.runCommand "liberion-tests"
              {
                nativeBuildInputs = [
                  pkgs.jq
                  pkgs.git
                  pkgs.flock
                ];
              }
              ''
                bash ${self}/tests/reconcile.sh ${self}/modules/base/reconcile/reconcile.sh
                bash ${self}/tests/reconcile-darwin.sh ${self}/modules/base/reconcile/reconcile.sh
                bash ${self}/tests/vendored.sh ${lib.getExe vendoredUpdater}
                bash ${self}/modules/features/network/tailscale/tests/reconcile.sh ${self}/modules/features/network/tailscale/reconcile.sh
                bash ${self}/tests/gatekeeper-approval.sh ${self}/lib/gatekeeper-approval.sh
                touch $out
              ''
          else
            throw "tests failed:\n${lib.concatStringsSep "\n" failures}";
      }
      // lib.optionalAttrs pkgs.stdenv.hostPlatform.isLinux { python = pythonCheck; };

      devShells.default = pkgs.mkShellNoCC {
        name = "liberion-shell";
        inherit (config.pre-commit) shellHook;
        nativeBuildInputs = config.pre-commit.settings.enabledPackages ++ [
          inputs'.clan-core.packages.clan-cli
          pkgs.basedpyright
          pkgs.just
          pkgs.ruff
          python
        ];
      };
    };
}
