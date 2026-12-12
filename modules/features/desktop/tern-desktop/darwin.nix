{ lib, ... }: {
  liberion.darwin.owned.privacy =
    lib.liberion.darwin.ownedPrivacyGrants "so.stencil.tern"
      [ "SystemPolicyAllFiles" ];
}
