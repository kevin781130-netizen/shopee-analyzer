# Knife 17-B — Intelligence bilingual UI

- Supported /ui page now uses the shared explicit localization runtime, with zh-TW default and English selectable. All authored controls, status messages, table headings, AI settings, pricing labels and known AI provider error codes are localized.
- Language switch reloads the page and persists the preference. Unsaved form inputs are not retained. Product names, IDs, source URLs, imported data, model IDs, and raw AI output are not translated. Unknown backend errors are retained for diagnosis.
- Corrected the UI wording to reflect local and cloud providers, and evidence-dependent research rankings.
- Custom file-picker label is localized; operating-system file chooser and native browser validation messages follow system/browser locale.
- No AI provider, scoring, pricing, data-source, authorization, or storage logic is changed. No paid API calls.
- Existing real-server browser test now exercises English/Traditional Chinese switching, persisted model settings, history, ranking, and unchanged Chinese product data. The retained donor test waits for initial empty data rendering before injecting its fixture (previous macOS Intel race).
- Final validation requires CI evidence and physical-machine acceptance. The retained legacy dashboard is a separate Knife 17-C.
