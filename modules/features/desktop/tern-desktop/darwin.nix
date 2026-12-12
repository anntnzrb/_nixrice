{ lib, ... }: {
  liberion.darwin.owned.privacy =
    lib.liberion.darwin.ownedPrivacyGrants "so.stencil.tern"
      [
        "Accessibility"
        "AppleEvents"
        "Calendar"
        "Camera"
        "Contacts"
        "DeveloperTool"
        "ListenEvent"
        "Microphone"
        "Photos"
        "PostEvent"
        "Reminders"
        "ScreenCapture"
        "SystemPolicyAllFiles"
      ];
}
