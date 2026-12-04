# Shopee Intelligence — Knife 03：最小接線與資料信任規格

基準：1b6a36f10bc33ee39e847b0b1b6a2df72a30ce73。保留 MIT LICENSE、原始 Scout 與 SELEKT；不變更 main、不新增服務或第三方依賴。

## 目標架構
授權 API / 合規資料供應商 / 人工 CSV → 唯一資料驗證入口 → SQLite 歷史快照 → 單一分析 FastAPI → 選品、定價與競品 UI → 選配 LM Studio。先沿用 selekt/selekt-frontend 的分析後端，逐步收斂 selekt/shopee-backend 的資料層；現階段不啟用爬蟲或擴充自動採集。

## P0 資料契約
- 第一版市場僅 TW/TWD，價格為實際觀察售價（非自動視作結帳價），以 Decimal 表達；保留商品 ID、來源 URL、證據 ID、UTC 觀測時間。
- 資料來源只接受標明已授權 API、授權供應商或人工觀測的記錄；實際授權及證據核對由外部可信驗證流程完成，禁止採集器自行宣稱通過。缺乏證據、未驗證、未授權、示範資料、時間戳異常一律不能進入推薦。
- 銷量分別記錄累計、30 天或未知；累計不能直接當月銷量，缺值不是零。未具備真實 30 天銷量只允許價格研究，不允許需求排名。
- 預設鮮度窗口 24 小時（可由呼叫端設定），過期快照只供歷史分析，不列為即時。
- 成本、匯率、平台費率、物流、退貨及稅務均須可追溯；缺少必要成本時不給利潤推薦。此階段尚未實作成本引擎。
- 生產與示範資料分離；舊資料沒有 provenance 不可自動升級為可信。
- 不要求 AI 生成價格、銷量或成本；AI 僅解讀已計算結果。

## 本刀
intelligence/data_gate.py：標準庫、純函式，輸出機器可讀拒絕原因；accepted 僅代表通過傳入資料規則，不保證外部資料真實。
tests/test_intelligence_data_gate.py：離線單元測試。執行 python -m unittest discover -s tests -p 'test_intelligence_data_gate.py' -v。

## 後續驗收
Knife 04：接入既有分析後端唯一匯入邊界，移除正式資料庫自動 seed，遷移舊資料至未驗證狀態；未完成前原有 UI/API 不受本 gate 保護。
Knife 05：統一價格/費用/利潤 Decimal 計算、測試缺值。
Knife 06：SQLite 價格快照、競品趨勢，移除 mock API。
Knife 07：選品排序、LM Studio 可選解讀、簡化 UI。
Knife 08：Windows/macOS 原生一鍵啟動及端到端驗收。

不自動上架、下單、購買或繞過平台限制。無合法授權資料時呈現 unavailable，不用模擬值補齊。
