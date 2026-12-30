# Check every new key against packages/contracts/src/settings.ts upstream: T3
# replaces an invalid settings.json with its defaults.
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
  threadGroupsEnabled = true;
  snoozeLimitedThreads = true;
  autoResumeLimitedThreads = true;
  idleCompaction = "onReturn";
  compactIdleThreads = false;
  pullRequestMergeMethod = "squash";
  branchNamingMode = "custom";
  branchNameInstructions = "Follow repository branch-naming rules; otherwise use `work/<8-lowercase-hex>`";
  sourceControlWritingStyle = {
    mode = "repo_conventions";
    followChangeRequestTemplates = true;
  };
  sourceControlWriterModelSelection = null;

  textGenerationModelSelection = {
    instanceId = "opencode";
    model = "opencode/deepseek-v4.1-flash-free";
    options = [
      {
        id = "variant";
        value = "max";
      }
    ];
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
      enabled = false;
      config = {
        agentId = "devin";
        commandPath = "devin";
      };
    };
    pi = disabled "pi";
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
