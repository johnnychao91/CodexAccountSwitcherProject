# Local AI bridge

Use a primary Codex chat to delegate to a signed-in CLI and retrieve its answer while continuing other work. The bridge uses Python 3.11 or newer and the standard library. It runs on native Windows. Git is required for write tasks. Each provider still contacts its own service under its subscription and quota.

## Set up in PowerShell

Run from the checkout. Choose a Python interpreter whose `--version` reports 3.11 or newer. On the validation host `python` is 3.12 and the Windows `py` launcher defaults to 3.10.

```powershell
python -m venv --without-pip .venv
$bridge = (Resolve-Path .\bridge_cli.py).Path
$python = (Resolve-Path .\.venv\Scripts\python.exe).Path
& $python -I $bridge init
& $python -I $bridge doctor
& $python -I $bridge auth codex-secondary
& $python -I $bridge register-mcp
```

There are no runtime packages to download for the source checkout. For a conventional package installation, use a pip-enabled virtual environment and `python -m pip install .`. Its console command is `ai-bridge`.

`init` creates a private `agents.toml` without replacing an existing file. The default directory is `%LOCALAPPDATA%\AI Bridge` on Windows. Set `AI_BRIDGE_HOME` before initialization and registration to select another private directory outside repositories. Authentication, SQLite history, logs and provider sessions belong outside version control. Only the public example profiles ship in this repository.

During secondary Codex login, choose **Sign in with ChatGPT** and verify the account in the browser yourself. Do not copy a primary or Roster auth file. The command sets the secondary home only in the child process and uses the isolated file credential store. Use `auth antigravity` to open Antigravity's interactive CLI and sign in with Google. Antigravity uses your existing provider state by default and can use the OS keyring. Verify the signed-in Google account in Antigravity.

Registration calls the official `codex mcp add` command for `local-ai-bridge`. It verifies the resulting entry and compares other configuration values. A conflicting entry with that name is preserved and reported. Keep the checkout and virtual environment at those paths. Open a fresh primary chat if an existing chat has not loaded the server. To unregister only this entry, use `codex mcp remove local-ai-bridge` with your primary CLI. The optional [primary instructions](../config/delegation-instructions.md) can be appended manually to your existing primary `AGENTS.md`. Registration does not install or overwrite instructions.

## Native Claude Code

Windows prefers the standalone native install, WinGet link and PATH. If none is available, the bridge checks `%LOCALAPPDATA%\Claude-Data\claude_pzs8sxrjxfjjc\claude-code\<version>\<build>\claude.exe` in descending version order. Only a valid Anthropic, PBC Authenticode signature is accepted there. Desktop and CLI sign-in can differ. The bridge never imports desktop credentials, installs the CLI or signs in automatically. For the bundled CLI, use the login button and bridge doctor below even when `claude` is absent from PATH.

Install [Claude Code for Windows](https://code.claude.com/docs/en/setup) with `winget install Anthropic.ClaudeCode` or the official native installer. Install Git for Windows if required by the CLI. Restart your terminal and Roster after PATH changes. The bridge checks `%USERPROFILE%\.local\bin\claude.exe` and native executables on PATH. Shell wrappers are rejected.

New configurations include the optional `claude` agent. For an older configuration, open **模型與規則 → 加入 Claude Code 到 Bridge** or run `& $python -I $bridge add-agent claude claude` once. This appends a profile and preserves existing rules. If the ID is taken, use another ID and replace the prefix in the commands and targets below.

Choose **開啟 Claude Code 官方登入** or run `& $python -I $bridge auth claude`. This starts `claude auth login` using the current user's Claude home. Complete the official browser login with your Claude subscription. Check `claude auth status` locally and run `& $python -I $bridge doctor`. Keep status output and credential files private. If the CLI is missing, the login is unconfirmed or the required safety options are unavailable, native Claude targets stay unavailable. Other agents keep their defaults.

For a smoke test that uses subscription quota, run these commands from a project directory. Replace placeholders with the returned IDs.

```powershell
& $python -I $bridge run claude "Summarize the supplied document" --context-file README.md
& $python -I $bridge wait TASK_ID
& $python -I $bridge result TASK_ID
& $python -I $bridge message claude SESSION_UUID "Give me the key point"
```

MCP `route_task` accepts `kind=gpt`, `execution_mode=read_only`, an absolute working directory, a prompt and `target=claude:sonnet`, `claude:opus` or `claude:haiku`. Include approved relative UTF-8 files in `context_files`. The CLI runs in a separate directory with tools, hooks, slash commands and MCP disabled. Claude Code keeps local session history for follow-ups. Use `send_message` with the returned session UUID. Only bridge-owned sessions in the original workspace can resume.

**額度總覽** shows login and capability status. Model aliases follow the CLI and actual access depends on your subscription. Claude Code has no reported quota percentage here. In **模型與規則**, use a measured quota such as primary Codex weekly remaining as the condition and Claude Code as the target. The Google-backed `antigravity:opus` and `antigravity:sonnet` continue to use their separate Google login and shared Claude/GPT quota.

## Roster model preferences

Open **我的帳號 → 主副設定檔** to choose the primary and secondary Codex roles by saved Roster account name. Roster matches the account and workspace to the current desktop login or an enabled, independently signed-in Bridge profile. A saved vault entry alone does not authorize a worker. Sign in through the isolated profile if needed. The two automatic selections follow the desktop and the original `codex-secondary` respectively. A pinned choice uses the same identity hash as Roster, so changing the label or list order has no effect. A missing pinned identity stops routing until corrected. No credentials are copied into settings or between profiles.

New installations prefer the configured secondary Codex for ordinary GPT work when it has quota. Existing saved rules retain their order. The primary role handles the fallback. If it points to an isolated profile the bridge returns a delegated task ID. If either role points to the desktop, the current chat performs that work. Changing roles never restarts the desktop, changes its login or moves existing sessions. Queued delegated tasks check the pinned identity again before launch.

Open **模型與規則** and save an image default or add ordered GPT rules. The page and the MCP server use the same user-local `routing.json` beside `agents.toml`. The file contains option IDs, optional account identity hashes, and structured comparisons. No account tokens or prompts are saved in it. The CLI command `& $python -I $bridge routing` shows the catalog and current read-only decision. Opening the page or saving settings queries current availability. Each new routed GPT request evaluates fresh quota data.

While Roster is open, it checks the weekly balance of each selected Codex account every minute. An account with a verified weekly window and no five-hour window receives a warning at or below 12% times the estimated number of wake-ups before the weekly reset, using local 08:00 for future wake-ups. Confirming the warning silences that account for its active budget day. The primary remains eligible. The secondary pauses for the day unless you choose **今天允許使用副帳號** in **額度總覽**. A new routed request checks the same daily state. A new local date takes effect on return from an observed break of at least four hours, or on the first Roster launch or Windows unlock at or after 08:00. Roster observes lock, suspend and last-input timestamps while running. Background polling alone never starts a new day. Each local date can activate only once.

After upgrading, open the new Roster version and reconnect the MCP server or start a fresh Codex chat to load the updated routing code.

With a fresh primary chat, ask “依 Roster 設定產生一張原創圖” or “照 Roster 的 GPT 規則分派這項檢查”. The MCP server advertises `route_task` and its usage instructions. If your client ignores server instructions, use the [optional primary instructions](../config/delegation-instructions.md). The bridge cannot intercept calls made directly to another tool or change the model of an active chat.

- Call `route_task` with `kind` set to `image` or `gpt`. Omit the prompt to preview. To run, provide a prompt and an absolute project directory in `working_directory`. By default the mode is `read_only`. Images are always read-only with respect to the project. The provider can produce separate image artifacts. Verify the actual returned file before relying on it.
- Omit `target` to use settings. To override once, pass an ID like `primary:image`, `codex-secondary:image`, `antigravity:image`, `primary:gpt`, `codex-secondary:gpt` or `antigravity:gpt`. The names `primary` and `codex-secondary` refer to the selected roles. Other names refer to configured agents. Explicitly requested unavailable providers fail without substitution.
- The actions `primary_image_tool` and `primary` ask the current chat to perform the work. Only `delegate` with a prompt queues a worker and returns a task ID. Use normal wait and result tools. Direct `submit_task` and follow-ups keep their designated provider.
- Rules run top to bottom. The default condition compares the lowest reported remaining percentage across windows. A missing selected window or an invalid value cannot satisfy a condition. The target must support the requested mode and have positive known quota. A matching but unusable target is skipped. No match returns control to primary. There is no cross-account retry after failure.
- For large frontend jobs, select `antigravity:orchestrator-neon` as the quota source and the target. It uses Gemini quota and pins the Orchestrator planner to Gemini 4 Neon Extra High for the initial job and follow-ups. To reserve the shared Claude/GPT quota for Opus, use `antigravity:opus` for the Opus rule and remove any automatic GPT or Sonnet targets.
- Antigravity shares its Claude and GPT budget. The first exact GPT model ID from `agy models` is pinned to the delegated request and follow-ups. Select an explicit Opus or Sonnet rule target to use its Medium model when the installed CLI lists it. Rules can apply to all text tasks or only when the orchestrator supplies `task_fit=opus_preferred` or `large_frontend`. The Antigravity Orchestrator (Carbon) target uses Gemini quota and returns implementation proposals in read-only mode. The primary reviews the changes and applies authorized edits. Rules without this condition apply to all tasks. [Nano Banana 2](https://antigravity.google/docs/models/) is an image tool in Antigravity. Codex uses its built-in tool without a selectable backend version. Secondary profiles are listed for images when authenticated and their CLI reports the stable image generation feature enabled. Availability checks do not spend an image turn or guarantee remaining image quota.

## Delegate a task

To view quota in Codex Roster, open **額度總覽** in the sidebar. The source checkout's virtual environment runs `bridge_cli.py quota --overview` when you open the page, refresh it, or leave it visible for another minute. The original account list still uses Roster's own usage reader. Bridge profiles are display-only and do not enter Roster's switch order. You can also run `& $python -I $bridge quota` in PowerShell.

Codex uses the official app-server rate-limit request. Antigravity reports its own groups through the [usage command](https://antigravity.google/docs/cli/commands/usage/). The installed CLI returns a Gemini group and a shared Claude/GPT group. Missing reset times are shown as unavailable. These queries do not ask a model to generate a response. The image tool uses [Nano Banana 2](https://antigravity.google/docs/models/), and the returned groups do not expose a separate image counter.

In a primary Codex chat, try **“Use local-ai-bridge to ask Antigravity for a read-only review of this project's README. Retrieve its answer and tell me which suggestions you agree with.”**

For a direct CLI test, set `$python` and `$bridge` as above.

```powershell
$task = (& $python -I $bridge run antigravity "Summarize the README in two sentences." --cwd .) | ConvertFrom-Json
& $python -I $bridge wait $task.task_id --timeout 15
& $python -I $bridge result $task.task_id
& $python -I $bridge history --agent-id antigravity
```

Additional commands include `agents`, `status ID`, `cancel ID`, `review ID` and `message AGENT SESSION MESSAGE`. Start the stdio server with `serve`. The worker starts automatically on submission and exits after about 90 idle seconds. `worker` runs it in the foreground for diagnosis. A lock prevents duplicate schedulers for the same private root.

Register another profile with `add-agent my-codex codex`, then use `auth my-codex`. Edit its entry in the private TOML file to configure its display name, explicit executable path, optional model, enabled flag, timeout in seconds, concurrent task count, modes and provider options. Each additional Codex profile gets its own subdirectory under `profiles`. Changes apply on subsequent requests. A queued task fails if its bound provider identity changes.

| MCP tool | Result |
|---|---|
| `list_agents` | Installed version, configured and enforceable modes, login probe, resume capability and queued/running counts |
| `route_task` | Evaluate a Roster preference, handle locally or queue the selected provider. |
| `submit_task` | Task ID after admission and worker startup. Provider completion happens asynchronously. |
| `get_task_status`, `wait_for_task` | State, timestamps, elapsed seconds, progress and errors. Waits accept 0–60 seconds. |
| `get_task_result` | Final response, exit code, provider session ID, workspace, changed files and diff summary |
| `send_message` | New task ID for an explicit bridge-owned read-only session in the original workspace |
| `cancel_task` | Immediate queued cancellation or a termination request for the active process tree |
| `list_tasks` | Latest 100 matching records, optionally filtered by agent, absolute project directory or state |
| `review_changes` | Review data for a terminal task, including added, modified and deleted paths, text diff and commits |

`submit_task` takes `agent_id`, `prompt`, an absolute `working_directory`, `task_name` and `execution_mode`. Optional arguments are `timeout`, an explicit `session_id` and `context_files` (relative UTF-8 paths, 32 files and 128 KiB combined). For writes, context comes from the checked-out base revision. Google CLIs may offer no independent non-interactive login-status command. In that case the bridge reports `unknown` and can show the time of the last successful execution.

## Provider boundaries

| Provider | How the bridge invokes it | Modes and limitations |
|---|---|---|
| Codex | Bundled executable or a configured native CLI, `exec --json` with stdin and an explicit sandbox | Separate `CODEX_HOME`, home paths and file credentials for each account. Unattended workers disable approval escalation, external tools and network-enabled workspace writes. Read-only session resumption requires a compatible `exec resume`. |
| Claude Code | Official native CLI and Claude subscription | Text only via stdin, JSON result and explicit UUID resume. |
| Antigravity | Official `agy` CLI with Gemini models available to the signed-in Google account, stream-JSON input/output, and working directory set on the process | Read-only plan mode with explicit permission denies for writes, commands, MCP and URL tools. Continuation uses an explicit conversation UUID. A conflicting active customization blocks execution. |

No adapter runs a shell wrapper or takes arbitrary extra CLI arguments. Model prompts go through stdin. The adapter checks the installed version and help. Configuration can narrow available modes. The built-in agent list includes secondary Codex, Antigravity and Claude Code. Existing custom Gemini CLI profiles remain readable through the legacy adapter. There is no automatic API-key fallback, account rotation or quota retry.

Provider references include [Codex non-interactive execution](https://developers.openai.com/codex/noninteractive), [Windows sandbox support](https://developers.openai.com/codex/windows), [Codex MCP](https://developers.openai.com/codex/mcp), [Antigravity headless mode](https://antigravity.google/docs/cli/headless/), [Antigravity permissions](https://antigravity.google/docs/cli-permissions/) and [model selection in Antigravity](https://antigravity.google/docs/models/).

## Execution, privacy and recovery

The stdio server communicates with a single detached local worker through short SQLite transactions. There is no network listener. Tasks move from `queued` to `running` and finish as `completed`, `failed`, `cancelled` or `timed_out`. A replacement worker marks abandoned running records `interrupted`. It can start queued work that has never run. It never replays an interrupted edit. On Windows, providers enter a kill-on-close Job Object before execution. On POSIX, cancellation uses a process group. Abrupt worker death on POSIX does not give the same descendant cleanup guarantee.

For writes, the worker creates a unique branch `ai/<agent-id>/<task-id>` and a new worktree under a sibling of the private state directory (by default `AI Bridge Worktrees`). This lets the Windows restricted token reach the worktree while credentials keep their private permissions. To change the destination, add a top-level `[bridge]` table with an absolute `worktree_root` in the private TOML. Choose a local directory outside repositories and protected provider state.

The source branch, staged changes and untracked files stay in place. `dirty_base` reports when uncommitted work was excluded. A dirty or untracked subdirectory may be absent from the base commit. Independent worktrees can still produce conflicting edits. Review and integrate changes yourself. The bridge never merges, pushes, resets, deletes worktrees or removes branches. A write-enabled follow-up must start a new task from a reviewed commit. Read-only tasks can use non-Git directories and never attribute other people's changes to the worker.

Review captures the final tree relative to the recorded base, including commits and untracked text. The stored diff is bounded to 1 MiB. Binary, sensitive and linked content may be withheld. Use the retained worktree to inspect larger changes. The task database contains prompts and responses, so give only your OS account access. It is not encrypted by the bridge. Recognizable keys, credentials and environment secret values are redacted. Arbitrary prose may still contain personal information. Never submit credentials as task context. By default the bridge discards raw CLI streams after parsing. To diagnose an individual profile, set `provider_options = { save_diagnostics = true }` in its private entry. This saves bounded, redacted stdout and stderr outside the repository.

Providers may maintain their own logs and sessions. Read-only refers to the delegated project. Provider authentication and session state can still change normally. Use trusted CLI installations and private bridge configuration. The bridge is designed for one local OS user. It does not defend against another process running with that same user's full privileges.

## Troubleshooting and verification

- The `Codex cannot safely use .codex/config.toml` error means the project-level configuration blocks startup. If the file contains only TokenEconomizer's optional `goals = false` setting, rename it to `.codex/config.toml.tokeneconomizer-backup`, then verify startup by dispatching a read-only task to read `pyproject.toml` in the same project.
- If a provider is absent, configure its official executable and run `doctor` again. Never point a profile at an editor executable or at another provider to suppress a missing-tool error.
- For a login error, sign in to that profile. For a rate limit, wait for the provider's reset. Unsupported isolation, conflicting hooks or external tools are grounds to reject a task. Do not turn off organizational policy or enable unrestricted execution.
- If a task is interrupted, inspect its retained worktree and result before choosing whether to submit a new one. Preserve the SQLite database if you need task history.
- Run the offline suite with `python -m unittest discover -s tests -p "test_bridge_*.py"`. It uses temporary Git repositories, mock providers and disposable subprocesses. Node enables the black-box worker test.
- Probe the registered stdio server without a model call with `python -I scripts/bridge_smoke.py`. Add an agent ID to submit a real disposable marker task and a session follow-up. `python -I scripts/bridge_primary_smoke.py antigravity` also consumes a primary Codex turn and verifies the delegated task record and answer.
- See the [validation report](local-ai-bridge-validation.md) for the checks actually run on this host.
