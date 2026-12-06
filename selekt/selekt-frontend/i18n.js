/* SELEKT shared UI language runtime — zh-TW / en */
(() => {
  'use strict';
  const STORAGE_KEY = 'selekt.ui.language';
  const COOKIE_KEY = 'selekt_language';
  const supported = new Set(['zh-TW', 'en']);
  function readPreference() {
    try {
      const cookie = document.cookie.split(';').map(part => part.trim())
        .find(part => part.startsWith(COOKIE_KEY + '='));
      const saved = cookie ? cookie.slice(COOKIE_KEY.length + 1) : '';
      if (supported.has(saved)) return saved;
    } catch (_) {}
    try {
      const saved = localStorage.getItem(STORAGE_KEY);
      if (supported.has(saved)) return saved;
    } catch (_) {}
    return 'zh-TW';
  }

  let language = readPreference();
  const pageMessages = window.SelektPageMessages || {};
  const normalize = value => value.trim().replace(/\s+/g, ' ');
  function choose(zh, en) { return language === 'en' ? en : zh; }
  function pageText(source) {
    if (typeof source !== 'string' || !source.trim()) return source;
    const key = normalize(source);
    const entry = Object.prototype.hasOwnProperty.call(pageMessages, key) ? pageMessages[key] : null;
    if (!entry) return source;
    return source.replace(source.trim(), () => entry[language === 'en' ? 0 : 1]);
  }
  function localizeStatic() {
    document.documentElement.lang = language;
    document.title = pageText(document.title);
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    let node;
    while ((node = walker.nextNode())) {
      if (!node.parentElement.closest('script,style,textarea,code,pre,[data-i18n-ignore]')) node.nodeValue = pageText(node.nodeValue);
    }
    for (const element of document.body.querySelectorAll('[placeholder],[title],[aria-label]')) {
      for (const name of ['placeholder','title','aria-label']) if (element.hasAttribute(name)) element.setAttribute(name,pageText(element.getAttribute(name)));
    }
  }

  function setLanguage(next) {
    if (!supported.has(next)) return;
    const changed = language !== next;
    language = next;
    try { localStorage.setItem(STORAGE_KEY, next); } catch (_) {}
    try {
      document.cookie = COOKIE_KEY + '=' + next + '; Path=/; Max-Age=31536000; SameSite=Lax';
    } catch (_) {}
    if (changed) window.location.reload();
    else { const select = document.getElementById('selekt-language-select'); if (select) select.value = next; }
  }

  function mountSwitcher() {
    if (!document.body || document.getElementById('selekt-language-switcher')) return;
    const style = document.createElement('style');
    style.textContent = [
      '#selekt-language-switcher{position:fixed;top:12px;right:16px;z-index:2147483000;display:flex;align-items:center;gap:7px;padding:6px 9px;border:1px solid rgba(80,80,80,.2);border-radius:10px;background:rgba(255,255,255,.96);box-shadow:0 3px 14px rgba(0,0,0,.12);color:#20242a;font:12px/1.2 system-ui,-apple-system,sans-serif;backdrop-filter:blur(8px)}',
      '#selekt-language-switcher label{font-weight:600;white-space:nowrap}',
      '#selekt-language-select{border:0;background:transparent;color:inherit;font:inherit;cursor:pointer;outline-offset:3px}',
      '@media(max-width:600px){#selekt-language-switcher{top:8px;right:8px;padding:5px 7px}}'
    ].join('');
    document.head.appendChild(style);
    const wrap = document.createElement('div');
    wrap.id = 'selekt-language-switcher';
    wrap.setAttribute('data-i18n-ignore', '');
    wrap.innerHTML = '<label for="selekt-language-select">語言</label><select id="selekt-language-select" aria-label="Language"><option value="zh-TW">繁體中文</option><option value="en">English</option></select>';
    wrap.querySelector('label').textContent = choose('語言','Language');
    wrap.querySelector('select').setAttribute('aria-label', choose('介面語言','Interface language'));
    wrap.title = choose('切換語言會重新載入頁面，未儲存的輸入將遺失。','Changing language reloads the page; unsaved inputs will be lost.');
    document.body.appendChild(wrap);
    document.getElementById('selekt-language-select').addEventListener('change', event => setLanguage(event.target.value));
  }

  function start() {
    mountSwitcher();
    setLanguage(language);
  }

  window.SelektI18n = {
    getLanguage: () => language,
    setLanguage,
    t: pageText,
    choose,
    localizeStatic,
    locale: () => language === 'en' ? 'en-US' : 'zh-TW'
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start, { once: true });
  else start();
})();
