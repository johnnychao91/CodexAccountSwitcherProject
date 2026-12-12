# Windows x64 首次使用與換機

1. 從 [Codex Roster 下載頁](https://codexroster.tolanir.com/) 取得完整 ZIP，解壓縮到固定資料夾，例如 `%LOCALAPPDATA%\我的工具\Codex Roster`。請勿直接在壓縮檔裡執行。每位 Windows 使用者各自操作，無須建立或複製 .venv。
2. 雙擊 **Setup-Roster.cmd**。需要 .NET Framework 4.8 和 [Python 3.11 以上 x64](https://www.python.org/downloads/windows/)。安裝 Python 時勾選 launcher 與加入 PATH，或執行 `winget install -e --id Python.Python.3.12`。裝好再雙擊。腳本先測試 py -3，再測試 python。Bridge 只用標準函式庫。
3. 腳本自動初始化，保留既有 agents.toml。檢查畫面列出的工具。安裝 Codex 桌面版或原生 codex.exe，寫入任務另需 Git for Windows。選用 Claude Code 可執行 `winget install Anthropic.ClaudeCode`。安裝後重新開啟腳本。
4. 按 Enter 開啟 Roster，在本機重新登入。Claude Code 可在模型路由頁新增並登入。副 Codex 請在發行資料夾開 PowerShell，依下方指令登入，在瀏覽器確認副帳號。Antigravity 使用官方 agy.exe 登入 Google。請勿搬移 DPAPI 帳戶、auth.json、私人 profiles、金鑰、工作紀錄或整個 AI Bridge 資料夾。
5. 需要從 Codex 呼叫 Bridge 時，關閉會改寫設定的程式，再雙擊腳本按 **M**，完成後重啟 Codex 並開新對話。按 **Q** 可直接離開。未選 M 不修改 Codex 設定。

```powershell
$python = Get-Content -Raw -Encoding UTF8 "$env:LOCALAPPDATA\CodexRoster\bridge-python.txt"
& $python -I .\bridge_cli.py auth codex-secondary
& $python -I .\bridge_cli.py doctor
```

## 只搬移模型偏好

舊機按 **E** 輸入新的 JSON 完整檔名，僅複製該檔。新機按 **I** 指定檔案並輸入 YES，再重新開啟路由頁。也可明確執行以下命令，匯入指令會直接套用。

```powershell
& $python -I .\bridge_cli.py export-routing ".\模型.json"
& $python -I .\bridge_cli.py import-routing ".\模型.json"
```

格式版本 1，最多 64 KiB、32 條規則。僅接受 Image、Rules 和內建模型識別碼，規則僅可含 Enabled、Source、Window、Operator、Percent、Target 和選用的 TaskFit。自訂代理請在新機手動重設。本機帳戶對應保留。匯出拒絕覆寫，匯入變更前會在 routing.json 旁建立唯一 .bak。還原時先關閉程式，將備份複製回原檔名。備份含本機設定，請勿上傳。

## 修復與版本更新

- 腳本將 Python 絕對路徑寫入每位使用者的 `%LOCALAPPDATA%\CodexRoster\bridge-python.txt`。Python 重裝或路徑失效時重新執行。Bridge 預設使用 `%LOCALAPPDATA%\AI Bridge`。自訂 AI_BRIDGE_HOME 應為儲存庫外的獨立絕對路徑，桌面及腳本環境須一致。
- 保留原解壓縮資料夾，日常開啟 CodexRoster.exe，按「檢查更新」並確認。驗證成功後 Roster 會重新啟動。新版存放在 `%LOCALAPPDATA%\CodexRoster\versions`，原捷徑可繼續使用。
- WPF 使用當版同層的 Bridge。從 1.7.0 可攜版註冊的 MCP 在下次啟動時會跟隨更新，現有服務可繼續使用到重啟。若搬移或要移除原資料夾，請先更新捷徑並在新位置執行 Setup-Roster.cmd，已啟用 MCP 者再按 **M**。更早版本或原始碼註冊也需重新登記。
- 註冊會驗證並更新 CODEX_HOME（預設使用者目錄下 .codex）的 config.toml。僅修復同一 Bridge 設定目錄下符合上次登記指紋或已知舊版 .venv 格式的 local-ai-bridge。其他設定需通過完整 TOML 比對。變更前會在旁邊留唯一 .bak。遇到衝突、停用或非標準格式請先核對原項目，勿直接刪除。

## 網站封裝契約

每個版本根目錄保留 CodexRoster.exe、三個輔助 EXE、各自的 .config、desktop-start.ps1 和 VSIX。另在同層放置 RosterVersion.txt、Setup-Roster.cmd、bridge_cli.py、pyproject.toml、ai_bridge/ 與 providers/ 的執行模組、agents.example.toml、gemini-settings.json 及 docs/roster-setup.md。排除快取、.venv 與私人資料。

首次入口為 Setup-Roster.cmd，平日直接啟動 CodexRoster.exe。WPF 以版本根目錄為工作目錄，使用已記錄的 Python 執行 `-I "<根目錄>\bridge_cli.py" <命令>`。舊開發版 release/vX.Y.Z 可回查專案根目錄與原 .venv。開發版腳本優先開啟同層 EXE，否則選版本號最高的建置。
