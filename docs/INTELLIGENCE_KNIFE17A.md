# Knife 17-A — SELEKT bilingual UI

- Traditional Chinese (Taiwan) default, English selectable. The retained index.html donor uses explicit presentation-only localization, rather than translating product text by substring.
- Language persists via the shared preference. Switching this page reloads it; unsaved inputs are not retained.
- Localizes seven page sections, license/edit dialogs, chart labels, form labels, known status enums, tooltips, CSV headings and known UI messages. Original product/shop names, keywords, category API values and user-supplied data remain unchanged. Free-form backend content and unknown provider error strings remain in their original language.
- The supported Intelligence launcher still serves intelligence.html, not the donor index. No old backend or collection path was enabled. Intelligence and legacy dashboard full localization are separate steps.
- Browser regression uses intercepted fixture responses only, without running donor backends or making external calls.
