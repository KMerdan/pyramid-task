(() => {
  'use strict';
  const $ = selector => document.querySelector(selector);
  const $$ = selector => [...document.querySelectorAll(selector)];
  const copy = JSON.parse($('#translations').textContent);
  const language = $('#language');
  const menu = $('.menu');
  const repos = $('.repo-menu');
  const tr = key => copy[language.value][key];
  let product = 'task';

  function setMenu(open) {
    $('.mast').classList.toggle('open', open);
    menu.setAttribute('aria-expanded', String(open));
  }
  menu.addEventListener('click', () => {
    const open = menu.getAttribute('aria-expanded') !== 'true';
    setMenu(open);
    if (open) $('#navigation a:not([hidden])').focus();
  });
  document.addEventListener('click', event => {
    if (!repos.contains(event.target)) repos.open = false;
    if (!menu.contains(event.target)) setMenu(false);
  });
  document.addEventListener('keydown', event => {
    if (event.key !== 'Escape') return;
    if (repos.open) {
      repos.open = false;
      $('summary.repo').focus();
    } else if ($('.mast.open')) {
      setMenu(false);
      menu.focus();
    }
  });

  function metadata() {
    document.title = tr(product + '.title');
    $('meta[name=description]').content = tr(product + '.intro');
  }

  // Use native fragment history. Direct links to sections also select their product.
  function route() {
    const target = document.getElementById(location.hash.slice(1));
    if (target?.id === 'content' && $('[data-product][aria-current]')) return;
    product = target?.closest('[data-page]')?.dataset.page || 'task';
    $$('[data-page]').forEach(el => { el.hidden = el.dataset.page !== product; });
    $$('[data-for]').forEach(el => { el.hidden = el.dataset.for !== product; });
    $$('[data-product]').forEach(el => {
      if (el.dataset.product === product) el.setAttribute('aria-current', 'page');
      else el.removeAttribute('aria-current');
    });
    metadata();
    if (target && !target.dataset.page) {
      // Keep WebKit from restoring the previous scroll position over a deep link.
      history.scrollRestoration = 'manual';
      const details = target.closest('details');
      if (details) details.open = true;
      target.scrollIntoView();
    } else {
      window.scrollTo(0, 0);
    }
  }
  function requestedLanguage() {
    const requested = new URLSearchParams(location.search).get('lang');
    return requested === 'zh-CN' ? 'zh' : ['zh', 'en'].includes(requested) ? requested : 'ja';
  }

  // A history entry can change the query and fragment together, without a hashchange.
  let lastUrl = location.href;
  function restoreLocation() {
    if (lastUrl === location.href) return;
    lastUrl = location.href;
    if (location.protocol !== 'file:' && requestedLanguage() !== language.value) {
      language.value = requestedLanguage();
      translate();
    }
    route();
  }
  window.addEventListener('popstate', restoreLocation);
  window.addEventListener('hashchange', restoreLocation);

  function translate() {
    const lang = language.value;
    document.documentElement.lang = lang === 'zh' ? 'zh-Hans' : lang;
    $$('[data-t]').forEach(el => { el.textContent = tr(el.dataset.t); });
    $$('[data-label]').forEach(el => el.setAttribute('aria-label', tr(el.dataset.label)));
    $$('[data-alt]').forEach(el => { el.alt = tr(el.dataset.alt); });
    const suffix = {ja: '', zh: '.zh-CN', en: '.en'}[lang];
    $$('[data-docs]').forEach(el => {
      el.href = 'https://github.com/KMerdan/pyramid-' + el.dataset.docs +
        (suffix ? '/blob/main/README' + suffix + '.md' : '#readme');
    });
    const map = 'readme/together' + suffix + '.svg';
    $('#system-map').href = map;
    $('#system-map img').src = map;
    $$('.copy-status').forEach(el => { el.textContent = ''; });
    metadata();
    document.dispatchEvent(new CustomEvent('pyramid:language', {detail: tr}));
  }
  language.addEventListener('change', () => {
    const url = new URL(location.href);
    if (language.value === 'ja') url.searchParams.delete('lang');
    else url.searchParams.set('lang', language.value);
    // Local file previews may forbid changing the query string with replaceState.
    if (url.protocol !== 'file:') history.replaceState(null, '', url);
    lastUrl = location.href;
    translate();
  });

  function label(el, key) {
    el.dataset.t = key;
    el.textContent = tr(key);
  }
  $('.assemble').addEventListener('click', event => {
    const stacked = $('#components').classList.toggle('stacked');
    event.currentTarget.setAttribute('aria-pressed', String(stacked));
    label($('.assemble span'), stacked ? 'separate' : 'stack');
  });

  // Both retries start at the same interruption. A row count alone misses the bad ID.
  const ids = Array.from({length: 100}, (_, i) => i + 1);
  const checkpoint = ids.slice(0, 50);
  const cells = ids.map(() => document.createElement('span'));
  $('.matrix').append(...cells);
  let rows;
  function showImport(saved) {
    rows = saved;
    const counts = new Map();
    for (const id of saved) counts.set(id, (counts.get(id) || 0) + 1);
    const stopped = rows.length < ids.length;
    const passed = ids.every(id => counts.get(id) === 1);
    for (const [index, id] of ids.entries()) {
      const count = counts.get(id);
      cells[index].className = count ? (count > 1 ? 'duplicate' : 'saved') : (stopped ? '' : 'missing');
    }
    $('#saved').textContent = rows.length;
    label($('#csv-verdict'), stopped ? 'csv.stop' : passed ? 'csv.pass' : 'csv.fail');
    label($('#csv-details'), stopped ? 'csv.retryHelp' : passed ? 'csv.passHelp' : 'csv.failHelp');
    label($('#retry span'), stopped ? 'csv.retry' : passed ? 'csv.again' : 'csv.repair');
  }
  $('#csv-reset').addEventListener('click', () => showImport(checkpoint));
  $('#retry').addEventListener('click', () => {
    if (rows === checkpoint) showImport([...checkpoint, 50, ...ids.slice(51)]);
    else if (new Set(rows).size !== ids.length) showImport([...new Set([...checkpoint, ...ids])]);
    else showImport(checkpoint);
  });

  function switches(name, change) {
    const buttons = $$('[data-' + name + ']');
    for (const button of buttons) {
      button.addEventListener('click', () => {
        for (const other of buttons) other.setAttribute('aria-pressed', String(other === button));
        change(button.dataset[name]);
      });
    }
  }
  switches('reader', reader => {
    const path = 'images/pyramid-task-explanation' + (reader === 'builtin' ? '-builtin' : '') + '.png';
    $('#report-link').href = path;
    $('#report-image').src = path;
  });
  switches('hour', hour => {
    // day.json contains eight rows, including one duplicate at the earliest cutoff.
    const events = $$('[data-time]');
    events.forEach(el => { el.hidden = el.dataset.time > hour; });
    const count = events.filter(el => !el.hidden).length;
    $('#cutoff').textContent = hour + ':00';
    $('#event-count').textContent = count;
    $('#excluded').textContent = 8 - 1 - count;
  });
  switches('view', view => {
    $$('[data-note]').forEach(el => { el.hidden = el.dataset.note !== view; });
    $$('[data-screen]').forEach(el => { el.hidden = el.dataset.screen !== view; });
    $('.screen').href = $('[data-screen]:not([hidden])').src;
  });

  const zoom = $('#zoom');
  if (zoom.showModal) {
    for (const link of $$('#system-map, #report-link, .screen')) {
      link.addEventListener('click', event => {
        if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
        event.preventDefault();
        const image = link.querySelector('img:not([hidden])');
        $('#zoom-title').textContent = image.alt;
        $('#zoom img').src = image.src;
        zoom.classList.toggle('portrait', link.classList.contains('screen'));
        zoom.showModal();
        $('#zoom div').scrollTo(0, 0);
      });
    }
    zoom.addEventListener('click', event => { if (event.target === zoom) zoom.close(); });
  }

  function switchInstall() {
    const selected = $('[name="install"]:checked').value;
    $$('[data-install]').forEach(el => { el.hidden = el.dataset.install !== selected; });
    $('#copy-status').textContent = '';
  }
  $$('[name="install"]').forEach(input => input.addEventListener('change', switchInstall));
  $$('[data-copy]').forEach(button => button.addEventListener('click', async () => {
    const box = button.closest('.commands');
    const code = box.querySelector('[data-install]:not([hidden]) code, .panel > pre code');
    const status = box.querySelector('.copy-status');
    try {
      await navigator.clipboard.writeText(code.textContent);
      status.textContent = tr('copied');
    } catch {
      const range = document.createRange();
      range.selectNodeContents(code);
      const selection = window.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
      status.textContent = tr('selected');
    }
  }));

  language.value = requestedLanguage();
  translate();
  showImport(checkpoint);
  switchInstall();
  document.documentElement.classList.add('enhanced');
  route();
})();
