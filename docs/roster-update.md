# Windows Roster 更新契約

## 發行

- 版本沿用 `build.ps1` 的 `release\vX.Y.Z`，建置會內嵌 `RosterVersion.txt`。發行前將至少 2048 位元的 RSA 公鑰放在專案根目錄 `release-public-key.xml`，只含 RSAKeyValue 的 Modulus、Exponent。未內嵌公鑰的開發版不檢查更新，也不轉向已安裝版本。
- 固定使用 `https://codexroster.tolanir.com/`，兩個 GET 均須直接回應 200。先上傳 `CodexRoster-X.Y.Z.zip`，再發布 UTF-8 無 BOM 的 `latest.json`。相同版本不可重發替換。
- JSON 欄位為 `version`（三段十進位，不帶 v、前導零或後綴）、`sha256`（ZIP 的小寫十六進位 SHA-256）、`size`（ZIP 位元組整數）、`signature`（Base64）。以 RSA PKCS#1 v1.5 SHA-256 簽署前三個值組成的 UTF-8 位元組，依序為版本、雜湊、十進位大小，兩處間隔各一個 LF，末尾無換行。
- 清單最多 16 KiB，ZIP 最多 128 MiB、4096 個項目、解壓總量 512 MiB。使用 Windows 合法的相對路徑，避免短檔名別名、連結、重複項目及過長路徑。
- ZIP 根層直接放 `build.ps1` 的完整 release 輸出、`bridge_cli.py`、完整 `ai_bridge/`、`Install.ps1` 和 `Start.cmd`。必備檔案見 `RosterUpdate.Required`。更新器只解壓這些腳本，不執行安裝或重新註冊。勿打包帳戶、金鑰或虛擬環境。

## 安裝、捷徑與 Bridge

以 `%LOCALAPPDATA%\CodexRoster` 為安裝根。初裝將完整版本放在 `versions\X.Y.Z\`，將版本字串以 UTF-8 無尾換行寫入 `current.txt`。舊版資料夾會保留。捷徑可直接指向初裝的含公鑰 `CodexRoster.exe`，不要帶參數。每次正常啟動它都會轉到指標指定的較新版。既有原始碼啟動器需先建置含更新功能和公鑰的版本。更早的舊程式沒有轉向功能，首次需由安裝器更新捷徑。

更新僅在確認後下載，先驗證整包，再在 versions 中暫存解壓並改名，最後原子替換 current.txt。Roster 關閉並釋放單例後以 `--updated` 啟動新版，該次略過桌面自動接管。若新版未能啟動，可直接以 `--current` 啟動保留的舊版，略過轉向。此參數不應寫入日常捷徑。

初裝請建立共用的 `.venv\Scripts\python.exe`。WPF 使用此 Python 和當版的 `bridge_cli.py`。若 Bridge 需要常駐註冊，請由安裝器建立穩定入口，在服務下次自然啟動時驗證並讀取 current.txt、解析對應版本的腳本。現有服務、Codex、帳戶儲存位置均沿用。Python 端呼叫 Roster 的 CLI 模式應直接使用同包根層的 exe，CLI 模式不轉向。
