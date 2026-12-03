# T3 server settings merged into ~/.t3/userdata/settings.json on every update
# run. Keys not set here keep whatever a client chose. Check every new key
# against packages/contracts/src/settings.ts upstream: T3 replaces an invalid
# settings.json with its defaults.
let
  disabled = driver: {
    inherit driver;
    enabled = false;
  };
in
{
  defaultThreadEnvMode = "worktree";
  addProjectBaseDirectory = "~/src";
  defaultAutoPull = true;
  defaultRuntimeMode = "full-access";
  continueThreadsAfterServerUpdate = true;
  # A thread that hits a provider quota pauses instead of failing, then resumes
  # when the quota resets.
  snoozeLimitedThreads = true;
  autoResumeLimitedThreads = true;
  pullRequestMergeMethod = "squash";
  branchNamingMode = "custom";
  branchNameInstructions = "Follow repository branch-naming rules; otherwise use `work/<8-lowercase-hex>`";
  sourceControlWritingStyle = {
    mode = "repo_conventions";
    followChangeRequestTemplates = true;
  };
  sourceControlWriterModelSelection = null;

  # Free through the gateway's Antigravity quota; the opencode free tier is
  # rate-limited hard enough that branch naming kept failing. Hydrogen pins
  # its reasoning effort in the slug.
  textGenerationModelSelection = {
    instanceId = "opencode";
    model = "cliproxy/gemini-4-hydrogen-high";
    # Empty on purpose: the merge can only overwrite, so this clears the
    # reasoning effort the deepseek model wanted and hydrogen does not use.
    options = [ ];
  };

  backgroundActivity = {
    profile = "custom";
    baseProfile = "balanced";
    overrides.pauseWhenHostLocked = false;
  };

  storageCleanup = {
    worktreeOnMerge = true;
    worktreeOnDelete = true;
    worktreeAfterDays = 30;
    logsAfterDays = 14;
    browserArtifactsAfterDays = 14;
  };

  providerInstances = {
    acpRegistry_devin = {
      driver = "acpRegistry";
      displayName = "Devin";
      enabled = true;
      config = {
        agentId = "devin";
        commandPath = "devin";
      };
    };
    pi = {
      driver = "pi";
      enabled = true;
    };
    codex = {
      driver = "codex";
      enabled = true;
    };
    # Keep config.homePath unset: it moves CLAUDE_CONFIG_DIR off the
    # agents-managed ~/.claude, dropping its hooks and Bash timeout cap.
    claudeAgent = {
      driver = "claudeAgent";
      enabled = true;
    };
    cursor = disabled "cursor";
    grok = disabled "grok";
    opencode = {
      driver = "opencode";
      enabled = true;
    };
    antigravity = disabled "antigravity";
  };
}
