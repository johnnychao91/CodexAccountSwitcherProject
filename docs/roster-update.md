# Windows Roster 更新契約

## 維護者發行步驟

使用 Windows x64、.NET Framework 4.8、Windows PowerShell 5.1、Git 和 Python 3.11 以上 x64。在專案根目錄操作。建置與驗證全程離線。部署另需 npm、受權的 Cloudflare 環境及該網域管理權限。

### 僅首次建立發行身分

先提交發行工具並確認工作樹乾淨。在指定的發行機器與 Windows 使用者下執行一次。

```powershell
py -3 -I scripts/release.py init-key
git add -- release-public-key.xml
git diff --cached -- release-public-key.xml
git commit -m "chore(release): pin Roster update public key"
```

工具新建 3072 位元 RSA 金鑰。私鑰只以 CurrentUser DPAPI 密文存入 `%LOCALAPPDATA%\CodexRosterPublisher\signing.dpapi`，不寫入專案。只提交包含 Modulus 和 Exponent 的 RSAKeyValue 公鑰。已有公鑰或發行者目錄時拒絕初始化。請妥善保護發行機器和使用者設定檔。遺失金鑰時停止發行，另行安排信任遷移，勿刪除目錄重建。舊客戶端無法信任新金鑰。

### 每版建置與驗證

1. 同步修改 build.ps1 的 release 目錄、原始碼啟動 CMD、README 和版本測試。審查將發布的 Bridge 模組和範本，提交變更。已發布版號不可重用。將舊 dist 封存到專案外，工具拒絕覆蓋。
2. 執行下列指令，每步確認成功才繼續。工具拒絕未提交的變更，固定 Git HEAD 後用 git archive 建立乾淨快照，從快照執行 build.ps1，使用內嵌的 RosterVersion.txt 同步產生 ZIP 版號。僅用既有私鑰，公鑰必須符合該提交。

```powershell
py -3 -I scripts/release.py package
py -3 -I scripts/release.py smoke
Get-ChildItem -Force .\dist
Get-FileHash .\dist\CodexRoster-1.7.0.zip -Algorithm SHA256
```

打包已內建 smoke。單獨執行 smoke 可在相同提交重新建置，無需私鑰。它核對發布目錄與 ZIP 檔名清單，再載入剛建置的 CodexRoster.exe，以內嵌公鑰呼叫實際 RosterUpdate.Verify 和 Install，模擬從 0.0.0 更新至目標版，在臨時目錄檢查 current.txt 和解壓後的 RosterVersion.txt。它不會開啟桌面程式或更動使用者安裝。若驗證失敗，停止部署並檢查錯誤。

### 部署靜態網站

核對 dist 僅有 index.html、RosterIcon.ico、_headers、latest.json 和當版 ZIP，並核對頁面 SHA-256。Worker 靜態單檔上限為 25 MiB。確認使用指定的 Cloudflare 帳戶，從根目錄執行以下唯一的部署步驟，網站和 ZIP、清單一起發布。

```powershell
npx --yes wrangler@4.157.0 deploy --config deploy/wrangler.jsonc
```

獨立 Worker 名稱為 codexroster，僅綁定 codexroster.tolanir.com 自訂網域，停用 workers.dev 和預覽網址。部署後確認根頁顯示正確版本、兩個下載端點直接回應 200、latest.json 回應含 Cache-Control: no-store，並比對線上 ZIP 和本機 SHA-256。保留該次提交與發布物以便稽核。

## 更新契約

- 未內嵌公鑰的開發版不檢查更新，也不轉向已安裝版本。
- 固定使用 `https://codexroster.tolanir.com/`，兩個 GET 均須直接回應 200。同步發布 `CodexRoster-X.Y.Z.zip` 和 UTF-8 無 BOM 的 `latest.json`。相同版本不可重發替換。
- JSON 欄位為 `version`（三段十進位，不帶 v、前導零或後綴）、`sha256`（ZIP 的小寫十六進位 SHA-256）、`size`（ZIP 位元組整數）、`signature`（Base64）。以 RSA PKCS#1 v1.5 SHA-256 簽署前三個值組成的 UTF-8 位元組，依序為版本、雜湊、十進位大小，兩處間隔各一個 LF，末尾無換行。
- 清單最多 16 KiB，ZIP 最多 128 MiB、4096 個項目、解壓總量 512 MiB。使用 Windows 合法的相對路徑，避免短檔名別名、連結、重複項目及過長路徑。
- ZIP 根層直接放四個 EXE 及各自 .config、desktop-start.ps1、VSIX、RosterVersion.txt、Setup-Roster.cmd、bridge_cli.py、pyproject.toml 及 docs/roster-setup.md。Bridge 僅收錄 Git 追蹤的 ai_bridge/ 與 ai_bridge/providers/ 直屬 Python 模組、agents.example.toml 和 providers/gemini-settings.json。禁止加入其他源碼、帳戶、機密、虛擬環境和測試輸出。更新器檢查 RosterUpdate.Required，不執行安裝腳本或重新註冊。

## 安裝、捷徑與 Bridge

首次依[設定指南](roster-setup.md)解壓縮並雙擊 Setup-Roster.cmd。初裝直接使用解壓縮的資料夾，不建立 current.txt 或 .venv。WPF 使用 `%LOCALAPPDATA%\CodexRoster\bridge-python.txt` 記錄的 Python 與當版同層的 bridge_cli.py。保留原資料夾，日常捷徑直接指向其中含公鑰的 CodexRoster.exe，不帶參數。正常啟動會轉到指標指定的較新版。

更新以 `%LOCALAPPDATA%\CodexRoster` 為根目錄。更新僅在確認後下載，先驗證整包，再在 versions 中暫存解壓並改名，最後原子替換 current.txt。Roster 關閉並釋放單例後以 `--updated` 啟動新版，該次略過桌面自動接管。若新版未能啟動，可直接以 `--current` 啟動保留的舊版，略過轉向。此參數不應寫入日常捷徑。

自 1.7.0 起，只有可攜版的 `bridge_cli.py serve` 會讀取同層 RosterVersion.txt，依數字比較 current.txt，僅轉入 versions 下標記相符的較新版。指標為無換行的三段 ASCII 版本號。遇到不合法路徑、連結、缺檔或載入例外時沿用原版。原始碼 checkout 不包含此根層標記。已啟動的服務保持原狀。Python 呼叫 Roster CLI 直接使用同包 EXE，CLI 模式不轉向。
