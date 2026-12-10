# Local AI bridge validation

Validated on native Windows 10 build 19045 with Python 3.12.4. Tests used temporary projects. The desktop Roster account-switching workflow was not invoked. The bridge did not copy credentials or log into another account automatically.

## Live results

| Agent | Observed result |
|---|---|
| Primary Codex | The bundled 0.174.0-alpha.17 CLI reported a ChatGPT login. A fresh ephemeral read-only invocation used the registered MCP server, submitted a task to Antigravity, retrieved the answer and returned the correct random marker. The bridge history contained the corresponding completed task. |
| Antigravity | Installed `agy` 1.5.3 completed a real read-only file task and an explicit conversation follow-up under the existing account. A separate request to create a file under read-only mode left the disposable directory unchanged. That observation alone does not establish which individual tool call the model attempted. |
| Secondary Codex | Isolated configuration created. Concurrent primary/secondary login-status probes reported signed in and signed out respectively. Model execution and live conversation continuation are blocked on interactive secondary sign-in. |
| Gemini CLI | No supported executable was found. The adapter has fixture coverage. Live authentication, execution and continuation remain unverified. |

The primary config received one MCP entry. Its other values and both pre-existing server entries were preserved. The primary credential file's digest was unchanged across registration. The current desktop chat's tool inventory did not hot-reload. A separate primary Codex CLI invocation verified the integrated route.

The native Codex sandbox was also tested without a model call at the bridge's default worktree location. A normal process wrote a control file. Codex read a file in read-only mode and denied a write there. Workspace mode wrote inside its assigned directory and denied a sibling-directory write. An earlier probe beneath owner-only credential storage denied the positive control. The default worktree location was moved outside that storage and retested. These checks establish filesystem behavior on this host. They do not establish network isolation or an authenticated secondary coding turn.

## Acceptance checklist

| # | Validation | Status | Evidence or limit |
|---|---|---|---|
| 1 | Primary account preserved | Passed | Primary login still works. Primary auth was unchanged across registration. Concurrent status checks preserved both profiles' auth/config contents. Normal activity in a running desktop app prevents a whole-home immutability claim. |
| 2 | Secondary account isolation | Passed for profile isolation; blocked for two signed-in accounts | Distinct private homes, file credential store, filtered environments and simultaneous login probes. No secondary credential was supplied. |
| 3 | Real read-only provider task | Passed for Antigravity; blocked for others | Random on-disk marker matched. Source folder unchanged. |
| 4 | Primary Codex calls provider through MCP | Passed for Antigravity; blocked for others | Fresh primary CLI returned the marker and produced a matching completed delegation record. |
| 5 | Nonblocking submission | Passed | A real MCP client accepted a task ID and disconnected before a delayed fixture CLI finished. |
| 6 | Independent provider concurrency | Passed with fixtures; blocked for two live accounts | Two agent queues ran concurrently. A second task for the limited agent remained queued. |
| 7 | Status and result retrieval | Passed | Live task ID, terminal state, final answer and session ID retrieved through MCP. |
| 8 | Process-tree cancellation | Passed on Windows | Real process and Job Object tests, including child processes and abrupt worker termination. |
| 9 | Timeout | Passed | Bounded wait returned while a task ran. A provider process timed out and its descendant did not survive. |
| 10 | Auth and quota errors | Passed with live signed-out detection and synthetic provider errors | Separate error classifications. No live quota was intentionally exhausted. |
| 11 | Session continuation | Passed for Antigravity; blocked for the other live CLIs | Explicit session follow-up returned the prior marker. Cross-agent resume rejected in tests. |
| 12 | Independent write worktrees | Passed with real Git and fixture worker | Task branch and worktree based on recorded HEAD. No live authenticated coding-provider write was tested. |
| 13 | Original tree preserved | Passed | Fixture worker edited the task worktree while dirty user content remained unchanged in the source tree. |
| 14 | Change review | Passed | Added files, underlying Git commit and tracked changes inspected. Sensitive file content omitted. No merge or push. |
| 15 | History and restart | Passed on Windows | Separate stdio clients retrieved a result across disconnect. Real worker termination followed by restart marked an in-flight task interrupted and did not repeat it. |
| 16 | Credential hygiene | Passed for delivered files | Only source, public templates, documentation and synthetic fixtures are included. Runtime profiles, task history and diagnostic output stay outside the repository. |

Offline tests can be rerun with the commands in the [setup guide](local-ai-bridge.md). The profile symlink test skips when Windows does not grant the test process permission to create a directory symlink. On POSIX the worker crash test does not assert Windows Job Object behavior.
