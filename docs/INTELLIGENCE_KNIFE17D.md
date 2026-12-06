# Knife 17-D — Three-page i18n convergence

- Previous 17-C commit bbbc0644: four-platform offline CI and Pylint passed.
- All three pages now share one explicit dictionary runtime; removed unused substring/MutationObserver fallback. Product data is never automatically scanned or translated after initial static localization.
- Added localized known import/validation/pricing errors and field labels to the active UI; raw diagnostic codes are retained and unknown backend text remains original.
- Added cross-page, cross-port language cookie regression and static Han-label dictionary coverage. Each prior page-specific browser test remains. Active UI test includes actual local-server quote validation errors.
- Donor pages tested only with intercepted fixture requests, not launched as production services. No dependencies, data providers, ranking or backend logic changes.
- Language selection persists for the same browser profile and hostname (cookies are shared across ports); localhost and 127.0.0.1 are different origins/hosts. Switching reloads the page and loses unsaved inputs.
- Physical Windows/macOS Monterey acceptance, actual API credentials, local-model inference and licensed real market data remain pending. No claims of Release Ready or production live data.
