{
  identity,
  lib,
  root,
}:
let
  isAdmin = machine: builtins.elem "admin" machine.tags;
  isArchived = machine: builtins.elem "archived" machine.tags;
  mdnsDomain = "local";

  fleetPeers =
    machines: self:
    removeAttrs machines [ self ]
    |> lib.filterAttrs (_: machine: !(isArchived machine));

  fleetMembers =
    machines: excludedTags:
    machines
    |> lib.filterAttrs (
      _: machine:
      !builtins.any (tag: builtins.elem tag (machine.tags or [ ])) excludedTags
    )
    |> lib.attrNames
    |> lib.sort builtins.lessThan;

  varValue =
    path:
    let
      file = root + "/vars/${path}/value";
    in
    if builtins.pathExists file then
      file |> builtins.readFile |> lib.trim
    else
      null;

  adminValues =
    machines: file:
    machines
    |> lib.filterAttrs (_: isAdmin)
    |> lib.mapAttrsToList (name: _: varValue "per-machine/${name}/${file}")
    |> lib.filter (value: value != null);

  adminAgeKeys =
    machines:
    [ identity.keys.adminAge ] ++ adminValues machines "admin-age/key.pub";

  hostName = domain: name: "${name}.${domain}";

  sshEndpoint =
    {
      domain,
      name,
      port,
      scheme ? "ssh",
      user,
    }:
    "${scheme}://${user}@${hostName domain name}:${toString port}";

  bracketedHostPort =
    {
      domain,
      name,
      port,
    }:
    "[${hostName domain name}]:${toString port}";
in
{
  inherit
    isArchived
    fleetPeers
    fleetMembers
    mdnsDomain
    varValue
    adminValues
    adminAgeKeys
    hostName
    sshEndpoint
    bracketedHostPort
    ;

  authorizedKeys = [
    identity.keys.admin
  ]
  ++ identity.keys.devices
  ++ [ identity.keys.rexIPhone ];

  tailscaleExpose =
    tailscale: name: mapping:
    let
      mode = if mapping.funnel then "funnel" else "serve";
      command = "${tailscale} ${mode}";
    in
    {
      description = "Tailscale ${
        if mapping.funnel then "Funnel" else "Serve"
      } mapping ${name}";
      start = "${command} --bg --https=${toString mapping.port} ${mapping.target}";
      stop = "${command} --https=${toString mapping.port} off";
    };
}
