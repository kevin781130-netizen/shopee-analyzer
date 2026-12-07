# Shopee Analyzer v0.1.0-beta.1 — Windows x64

這是 Windows x64 可攜式 Beta 預發布版本，提供 Shopee Intelligence 本機研究看板。

## 安裝與啟動

1. 下載並解壓縮 `ShopeeAnalyzer-Windows-x64-v0.1.0-beta.1.zip`。
2. **保留整個 `ShopeeAnalyzer` 資料夾及 `_internal` 子資料夾**，不要只複製 EXE。
3. 雙擊 `ShopeeAnalyzer.exe`。
4. 程式會在本機啟動服務並開啟瀏覽器，預設網址為 `http://127.0.0.1:8002/ui`。
5. 關閉 EXE 的主控台視窗即可停止服務。

不需要另外安裝 Python。程式只綁定 loopback，不提供區域網路或公網服務。

## 資料與安全

- SQLite 資料庫預設位置：`%LOCALAPPDATA%\ShopeeAnalyzer\selekt.db`。
- AI API Key 與資料來源 Bearer Token 使用 Windows Credential Manager 保存，不寫入 SQLite。
- 每次啟動會產生新的本機操作 Token。
- 使用者資料與程式資料夾分離；更新程式時請保留 LocalAppData 資料。
- 這是尚未程式碼簽章的 Beta，Windows SmartScreen 可能顯示未知發行者提示。

## 本版功能

- Shopee Intelligence 本機分析與研究 UI。
- AI 供應商設定：LM Studio、OpenAI、Claude、Gemini、OpenAI 相容 API。
- 管理已授權的 normalized JSON v1 HTTPS Feed：新增、啟用／停用、手動刷新、查看紀錄及刪除。
- SQLite 本機持久化與作業系統憑證管理。
- 中英文 UI。

## 明確限制

- **尚未實作 Shopee Open Platform 原生 Adapter**，因此本版不宣稱可直接採集蝦皮全站商品或即時行情。
- 目前只支援符合 normalized JSON v1 契約、且使用者有權存取的授權 Feed。
- 更新間隔目前只保存設定，**自動排程尚未啟用**；刷新需由操作員手動觸發。
- 未附帶任何第三方 API 帳號、API Key 或資料授權。
- 真實外部資料品質、供應商契約與實際帳號仍須由使用者自行驗證。

## 驗收範圍

發布工作流程會先執行 Ubuntu、Windows、macOS ARM、macOS Intel 四平台離線驗收，再建立 Windows x64 onedir 套件。封裝後另以乾淨資料目錄測試 EXE 啟動、UI、SQLite 重啟持久化，以及 Windows Credential Manager 寫入／讀取。這些測試不等同於真實蝦皮資料源驗收。
