# Knife 17-C — Retained Shopee dashboard localization

- The legacy dashboard uses the shared explicit zh-TW/en language runtime. The six retained views, filter labels, charts, job states, collection progress, schedule controls, CSV headers and known prompts are localized.
- Category, verdict filter values, job status keys, cron expressions, user keywords, product names, URLs and CSV data values remain unchanged. Chart keywords are not translated. Switching language reloads the page; unsaved inputs are not retained.
- The retained interface is labeled as legacy; no launcher, crawler, scheduler, authorization or data-source changes. No old service is started or re-enabled by this change.
- Offline Playwright regression uses intercepted fixtures and a chart stub (no external requests, no actual collector, no backend writes). The active Intelligence /ui has separate real-local-server browser coverage.
- Prior Knife 17-B CI at 81995fb8: all four platform jobs succeeded. Knife 17-C requires separate CI verification and Knife 17-D integration review; physical acceptance remains pending.
