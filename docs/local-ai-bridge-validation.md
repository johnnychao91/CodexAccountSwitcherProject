# Local AI bridge validation

Validated on native Windows 10 build 19045 with Python 3.12.4. Tests used temporary projects. The desktop Roster account-switching workflow was not invoked. The bridge did not copy credentials or log into another account automatically.

## Live results

| Agent | Observed result |
|---|---|
| Primary Codex | The bundled 0.174.0-alpha.17 CLI reported a ChatGPT login. A fresh ephemeral read-only invocation used the registered MCP server, submitted a task to Antigravity, retrieved the answer and returned the correct random marker. The bridge history contained the corresponding completed task. |
| Antigravity | Installed `agy` 1.5.3 completed a real read-only file task and an explicit conversation follow-up under the existing account. A separate request to create a file under read-only mode left the disposable directory unchanged. That observation alone does not establish which individual tool call the model attempted. |
| Secondary Codex | After manual sign-in, concurrent probes reported both Codex profiles authenticated. A live read-only task, a follow-up with the same session ID and an isolated Git edit all passed through the desktop chat's MCP tools. |
| Gemini CLI | No supported executable was found. The adapter has fixture coverage. Live authentication, execution and continuation remain unverified. |

The primary config received one MCP entry. Its other values and both pre-existing server entries were preserved. The primary credential file's digest was unchanged across registration. Both a fresh primary CLI invocation and the desktop chat successfully called the registered tools.

The native Codex sandbox was also tested without a model call at the bridge's default worktree location. A normal process wrote a control file. Codex read a file in read-only mode and denied a write there. Workspace mode wrote inside its assigned directory and denied a sibling-directory write. An earlier probe beneath owner-only credential storage denied the positive control. The default worktree location was moved outside that storage and retested. Network isolation was not tested.

## Acceptance checklist

| # | Validation | Status | Evidence or limit |
|---|---|---|---|
| 1 | Primary account preserved | Passed | Primary login still works. Primary auth was unchanged across registration. Concurrent status checks preserved both profiles' auth/config contents. Normal activity in a running desktop app prevents a whole-home immutability claim. |
| 2 | Secondary account isolation | Passed for both signed-in profiles | Distinct private homes and concurrent login probes with unchanged auth and configuration digests. Account identities were not compared. |
| 3 | Real read-only provider task | Passed for secondary Codex and Antigravity, blocked for Gemini | Both returned the random on-disk marker. Source folder unchanged. |
| 4 | Primary Codex calls provider through MCP | Passed for secondary Codex and Antigravity, blocked for Gemini | Desktop MCP returned task IDs, terminal results and correct marker contents for both providers. |
| 5 | Nonblocking submission | Passed | A real MCP client accepted a task ID and disconnected before a delayed fixture CLI finished. |
| 6 | Independent provider concurrency | Passed live | Secondary Codex and Antigravity had overlapping execution intervals. A separate fixture test verified the per-agent queue limit. |
| 7 | Status and result retrieval | Passed | Live task ID, terminal state, final answer and session ID retrieved through MCP. |
| 8 | Process-tree cancellation | Passed on Windows | Real process and Job Object tests, including child processes and abrupt worker termination. |
| 9 | Timeout | Passed | Bounded wait returned while a task ran. A provider process timed out and its descendant did not survive. |
| 10 | Auth and quota errors | Passed with live signed-out detection and synthetic provider errors | Separate error classifications. No live quota was intentionally exhausted. |
| 11 | Session continuation | Passed for secondary Codex and Antigravity, blocked for Gemini | Both returned the prior marker on follow-up. The Codex session ID matched. Cross-agent resume rejected in tests. |
| 12 | Independent write worktrees | Passed live | Secondary Codex edited a tracked file and added another on a dedicated branch from the temporary repository's recorded HEAD. |
| 13 | Original tree preserved | Passed live | The bridge reported a dirty base. Direct inspection confirmed the source edit was intact and the added file existed only in the worktree. |
| 14 | Change review | Passed live | MCP review returned one modified file, one addition and both expected diffs. No merge or push. |
| 15 | History and restart | Passed on Windows | Separate stdio clients retrieved a result across disconnect. Real worker termination followed by restart marked an in-flight task interrupted and did not repeat it. |
| 16 | Credential hygiene | Passed for delivered files | Only source, public templates, documentation and synthetic fixtures are included. Runtime profiles, task history and diagnostic output stay outside the repository. |

Offline tests can be rerun with the commands in the [setup guide](local-ai-bridge.md). The profile symlink test skips when Windows does not grant the test process permission to create a directory symlink. On POSIX the worker crash test does not assert Windows Job Object behavior.
