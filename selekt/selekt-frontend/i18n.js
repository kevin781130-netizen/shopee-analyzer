/* SELEKT shared UI language runtime — zh-TW / en */
(() => {
  'use strict';
  const STORAGE_KEY = 'selekt.ui.language';
  const COOKIE_KEY = 'selekt_language';
  const supported = new Set(['zh-TW', 'en']);
  const translations = {
    '分析': 'Analytics',
    '儀表盤': 'Dashboard',
    '選品雷達': 'Product Radar',
    '趨勢分析': 'Trend Analysis',
    '競品監控': 'Competitor Monitoring',
    '利潤計算器': 'Profit Calculator',
    '採集整合': 'Collection & Integration',
    '商品採集': 'Product Collection',
    '權重設定': 'Weight Settings',
    '連接後端...': 'Connecting to backend...',
    '連線中...': 'Connecting...',
    '讀取中…': 'Loading…',
    '載入中…': 'Loading…',
    '計算中…': 'Calculating…',
    '重新整理': 'Refresh',
    '更新分析': 'Update Analysis',
    '查詢': 'Search',
    '匯入': 'Import',
    '匯出': 'Export',
    '儲存設定': 'Save Settings',
    '測試連線': 'Test Connection',
    '設定已儲存。切換模型不會改動選品排名。': 'Settings saved. Changing models does not affect product rankings.',
    '語言': 'Language',
    '繁體中文': 'Traditional Chinese',
    '英文': 'English'
  };
  const fragments = [
    ['跨境選品智能平台', 'Cross-border Product Intelligence Platform'],
    ['選品後台', 'Product Selection Admin'],
    ['Shopee 台灣居家類目', 'Shopee Taiwan Home & Living Category'],
    ['商品價格與銷量', 'Product Prices & Sales'],
    ['成本與競爭證據', 'Costs & Competitive Evidence'],
    ['價格追蹤與樣本分布', 'Price Tracking & Sample Distribution'],
    ['近期觀測漲跌', 'Recent Observed Price Changes'],
    ['單一商品歷史', 'Single Product History'],
    ['選品優先研究清單', 'Priority Product Research List'],
    ['AI 引擎設定', 'AI Engine Settings'],
    ['設定模型、API 與連線', 'Configure Model, API & Connection'],
    ['測試連線中', 'Testing connection'],
    ['儲存中', 'Saving'],
    ['儲存失敗', 'Save failed'],
    ['連線成功', 'Connection successful'],
    ['連線失敗', 'Connection failed'],
    ['試算失敗', 'Calculation failed'],
    ['試算結果', 'Calculation result'],
    ['授權已到期', 'License expired'],
    ['商品數據庫', 'Product Database'],
    ['潛力品收藏', 'Promising Products'],
    ['手動採集', 'Manual Collection'],
    ['採集紀錄', 'Collection History'],
    ['定時採集', 'Scheduled Collection'],
    ['數據看板', 'Data Dashboard'],
    ['數據', 'Data'],
    ['採集', 'Collection']
  ];
  fragments.sort((a, b) => b[0].length - a[0].length);
  const textOriginals = new WeakMap();
  const textRendered = new WeakMap();
  const attributeRendered = new WeakMap();
  const attributeOriginals = new WeakMap();
  const skipTags = new Set(['SCRIPT', 'STYLE', 'NOSCRIPT', 'TEXTAREA', 'CODE', 'PRE']);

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
  const explicit = document.documentElement.dataset.i18nMode === 'explicit';
  const pageMessages = window.SelektPageMessages || {};
  const normalize = value => value.trim().replace(/\s+/g, ' ');
  function choose(zh, en) { return language === 'en' ? en : zh; }
  function pageText(source) {
    if (typeof source !== 'string' || !source.trim()) return source;
    const key = normalize(source);
    const entry = Object.prototype.hasOwnProperty.call(pageMessages, key) ? pageMessages[key] : null;
    if (!entry) return source;
    return source.replace(source.trim(), entry[language === 'en' ? 0 : 1]);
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

  function translateText(source) {
    if (explicit) return pageText(source);
    if (language !== 'en' || !source) return source;
    const trimmed = source.trim();
    if (translations[trimmed]) return source.replace(trimmed, translations[trimmed]);
    let result = source;
    for (const pair of fragments) result = result.split(pair[0]).join(pair[1]);
    return result;
  }

  function translateTextNode(node) {
    if (node.parentElement?.closest('script,style,noscript,textarea,code,pre,[data-i18n-ignore]')) return;
    if (!textOriginals.has(node) || node.nodeValue !== textRendered.get(node)) textOriginals.set(node, node.nodeValue);
    const translated = translateText(textOriginals.get(node));
    textRendered.set(node, translated);
    if (node.nodeValue !== translated) node.nodeValue = translated;
  }

  function translateAttributes(element) {
    if (element.closest('[data-i18n-ignore]')) return;
    const names = ['placeholder', 'title', 'aria-label', 'alt'];
    let rendered = attributeRendered.get(element);
    if (!rendered) { rendered = Object.create(null); attributeRendered.set(element, rendered); }
    let originals = attributeOriginals.get(element);
    if (!originals) {
      originals = Object.create(null);
      attributeOriginals.set(element, originals);
    }
    for (const name of names) {
      if (!element.hasAttribute(name)) continue;
      if (!(name in originals) || element.getAttribute(name) !== rendered[name]) originals[name] = element.getAttribute(name);
      const translated = translateText(originals[name]);
      rendered[name] = translated;
      if (element.getAttribute(name) !== translated) element.setAttribute(name, translated);
    }
  }

  function walk(node) {
    if (!node) return;
    if (node.nodeType === Node.TEXT_NODE) {
      translateTextNode(node);
      return;
    }
    if (node.nodeType !== Node.ELEMENT_NODE && node.nodeType !== Node.DOCUMENT_NODE) return;
    if (node.nodeType === Node.ELEMENT_NODE) {
      if (skipTags.has(node.tagName) || node.hasAttribute('data-i18n-ignore')) return;
      translateAttributes(node);
    }
    for (const child of Array.from(node.childNodes)) walk(child);
  }

  function setLanguage(next) {
    if (!supported.has(next)) return;
    const changed = language !== next;
    language = next;
    try { localStorage.setItem(STORAGE_KEY, next); } catch (_) {}
    try {
      document.cookie = COOKIE_KEY + '=' + next + '; Path=/; Max-Age=31536000; SameSite=Lax';
    } catch (_) {}
    if (explicit) {
      if (changed) window.location.reload();
      else { const select = document.getElementById('selekt-language-select'); if (select) select.value = next; }
      return;
    }
    document.documentElement.lang = next === 'en' ? 'en' : 'zh-TW';
    if (document.title) {
      if (!window.__selektTitleOriginal) window.__selektTitleOriginal = document.title;
      document.title = translateText(window.__selektTitleOriginal);
    }
    walk(document.body || document.documentElement);
    const select = document.getElementById('selekt-language-select');
    if (select) select.value = next;
    window.dispatchEvent(new CustomEvent('selekt:languagechange', { detail: { language: next } }));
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
    if (explicit) {
      wrap.querySelector('label').textContent = choose('語言','Language');
      wrap.title = choose('切換語言會重新載入頁面，未儲存的輸入將遺失。','Changing language reloads the page; unsaved inputs will be lost.');
    }
    document.body.appendChild(wrap);
    document.getElementById('selekt-language-select').addEventListener('change', event => setLanguage(event.target.value));
  }

  function start() {
    mountSwitcher();
    setLanguage(language);
    if (explicit) return;
    const observer = new MutationObserver(records => {
      for (const record of records) {
        if (record.type === 'characterData') translateTextNode(record.target);
        else if (record.type === 'attributes') translateAttributes(record.target);
        else for (const node of record.addedNodes) walk(node);
      }
    });
    observer.observe(document.documentElement, {
      subtree: true,
      childList: true,
      characterData: true,
      attributes: true,
      attributeFilter: ['placeholder', 'title', 'aria-label', 'alt']
    });
  }

  window.SelektI18n = {
    getLanguage: () => language,
    setLanguage,
    t: translateText,
    choose,
    localizeStatic,
    locale: () => language === 'en' ? 'en-US' : 'zh-TW'
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start, { once: true });
  else start();
})();
