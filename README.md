# Shopee Intelligence — 台灣選品研究工具

基於 MIT Shopee Scout × SELEKT；原始授權與 donor 原始碼保留。此分支僅啟用一個本機分析服務，不啟用舊爬蟲、瀏覽器擴充或假資料 API。

## 一鍵啟動
- Windows：雙擊 Start.bat
- macOS：雙擊 Start.command（若系統不允許開啟，於終端機執行 bash Start.command）
- 已安裝 Python 3.12 或 3.13 即可。首次安裝僅使用專案內 venv，需要 PyPI 網路；不安裝系統軟體。
- 預設 http://127.0.0.1:8002/ui，自動開啟瀏覽器，Ctrl-C 停止。
- 本機 SQLite：selekt/selekt-frontend/selekt.db；舊表保留，不參與推薦。可用 --db 指定路徑。

## 操作
1. 啟動後展開「匯入已審查的資料」，選取商品觀測 JSON，確認證據與使用權限，再匯入。
2. 查看價格、歷史、樣本分布與漲跌。
3. 使用成本試算表，或匯入已審查成本與競品分群 JSON，查詢分群 TOP 20。
4. 在「AI 引擎設定」選擇 LM Studio、OpenAI、Claude、Gemini 或 OpenAI 相容 API，輸入精確 Model ID，儲存後可測試連線。LM Studio 預設連線 127.0.0.1:1234；雲端 API Key 存入作業系統憑證管理員（Windows Credential Manager / macOS Keychain / Linux Secret Service），不回傳瀏覽器、不寫入 SQLite。自訂遠端端點只接受 HTTPS；HTTP 僅允許 loopback。切換不會自動備援或把資料送到其他供應商。
5. 在「匯入已審查的資料」內展開「管理資料來源 API」，可新增、啟用／停用、手動刷新、查看刷新紀錄及刪除授權 Feed。只有已實作的 normalized JSON v1 Feed 可選；Shopee Open Platform 原生 Adapter 仍未完成。Bearer Token 存入作業系統憑證管理員，不回傳瀏覽器、不寫入 SQLite。
   - Windows PowerShell：`$env:SHOPEE_FEED_ALLOWED_HOSTS="api.provider.example"; .\\Start.bat`
   - macOS：`export SHOPEE_FEED_ALLOWED_HOSTS=api.provider.example && ./Start.command`
   - 只填精確 DNS 主機名，可用逗號分隔多個主機；不可填 URL、路徑、連接埠、IP 或萬用字元。此白名單會在連線前檢查，Feed 端點必須是 HTTPS。
   - 新增及既有來源預設手動。確認費用與授權後按「啟用排程」，首次執行在一個更新間隔後。服務運行時每 15 秒掃描，依序處理；關閉期間不採集，重啟後每個過期來源只補一次。手動刷新會重新計算下次時間。暫停不取消在途請求，停用來源會清除排程，重新啟用需再次設定。
   - 排程遇 HTTP 429、503 最多加試三次，約 1、2、4 分鐘，遵守有效 Retry-After。逾時、授權或契約錯誤不加試。執行紀錄可在「紀錄」查閱。

## JSON 匯入格式
商品觀測：陣列，每筆包含 product_id（穩定店鋪+商品+規格識別）、name、price（十進位字串 TWD）、source_url（HTTPS）、evidence_id、observed_at（ISO 8601 含時區）、sales_period（30d / lifetime / unknown）、sales（非負整數；unknown 填 null）。禁止用累計銷量代替月銷量。觀測需在 24 小時內。

成本競品：陣列，每筆包含 product_id、cohort、comparable_count（非負整數）、competition_reference、competition_as_of、snapshot_evidence_id、snapshot_observed_at、quote。quote 欄位與定價表一致，數值均使用十進位字串：
sale_price, purchase_price_cny, fx_twd_per_cny, inbound_shipping, outbound_shipping, packaging, fixed_order_fee, ad_cost, return_reserve, other_cost, platform_fee_pct, payment_fee_pct, tax_pct, target_margin_pct, cost_reference, cost_as_of（ISO 8601 含時區）。所有成本與費率明確填寫，無費用才填 0。報價須與最近商品觀測價格一致。詳見 docs/INTELLIGENCE_KNIFE07.md。

匯入者必須實際審查證據與資料權限；不提供假資料、已驗證行情或自動採購保證。目前無已核實的即時蝦皮來源，不能當成全站即時選品系統。

## 授權資料來源介面
支援從本機 UI 管理經授權、符合 normalized JSON v1 契約的 HTTPS Feed，可手動刷新或逐一啟用排程；不自動呼叫未公開的蝦皮 API。需先取得資料供應商或官方資料的市場研究使用權限，並確認來源回傳欄位符合契約。端點 DNS 主機須加入 SHOPEE_FEED_ALLOWED_HOSTS 白名單。設定方式及欄位規格見 [Knife 09](docs/INTELLIGENCE_KNIFE09.md)。尚未取得真實端點、帳號或資料，不能宣稱已接通蝦皮。

## 驗證
python -m pip install -r selekt/selekt-frontend/requirements.txt -r requirements-uat.txt
python -m intelligence.uat

## 授權
MIT，見 LICENSE。原 donor README 歷史保留於基準 commit 1b6a36f10bc33ee39e847b0b1b6a2df72a30ce73。

## Nexscope（試接、尚未通過真實資料驗證）
先取得資料研究及儲存許可，才可執行本機資格檢查 CLI。詳見 [Knife 11](docs/INTELLIGENCE_KNIFE11.md)。每次最多一頁 20 筆，不自動入庫、不自動扣費、不提供即時性保證。金鑰僅讀取本機 NEXSCOPE_API_KEY 環境變數。

## 交付狀態
目前為離線功能候選版，未宣稱已具備蝦皮即時行情。合併前須檢查同一 commit 的四平台 CI、實機啟動及瀏覽器操作，並分開驗收真實資料供應商。詳見 [Knife 12](docs/INTELLIGENCE_KNIFE12.md)。

## 一鍵實機驗收（離線）
Windows：雙擊 Verify.bat；macOS：雙擊 Verify.command（或 bash Verify.command）。首次需要 PyPI 安裝專案內依賴、Playwright 與 Chromium 測試瀏覽器（Linux 另安裝瀏覽器系統相依套件）。輸出 .uat-evidence/<timestamp>/report.json、瀏覽器安裝及各組測試日誌。Headless Chromium 會實際操作本機 UI；驗收不讀寫正式 DB、不呼叫付費 API 或 LM Studio。系統預設瀏覽器整合、實際外部資料與真實帳號仍需另驗。詳見 [Knife 13](docs/INTELLIGENCE_KNIFE13.md)。

## Windows x64 EXE（Beta）

Windows 可攜式版本會以 GitHub Pre-release 發布。下載後解壓縮整個 `ShopeeAnalyzer` 資料夾，再執行 `ShopeeAnalyzer.exe`；不需要另裝 Python。SQLite 預設保存在 `%LOCALAPPDATA%\\ShopeeAnalyzer\\selekt.db`，API 憑證保存在 Windows Credential Manager。請勿只複製 EXE，更新程式時保留 LocalAppData 資料。

版本限制、驗收範圍及安裝步驟見 [Windows Beta Release Notes](docs/RELEASE_NOTES_v0.1.0-beta.1.md)。下載入口：[GitHub Releases](https://github.com/kevin781130-netizen/shopee-analyzer/releases/tag/v0.1.0-beta.1)。
