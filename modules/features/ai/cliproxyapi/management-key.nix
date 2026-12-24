{ lib, ... }: {
  clan.core.vars.generators.cliproxyapi-management = {
    share = true;
    prompts.key = {
      description = "CLIProxyAPI management key";
      type = "hidden";
      persist = true;
    };
    files.key.owner = lib.liberion.identity.user;
  };
}
