(() => {
  'use strict';
  const $ = selector => document.querySelector(selector);
  const $$ = selector => [...document.querySelectorAll(selector)];
  const translatable = $$('[data-zh]').map(el => [el, el.innerHTML]);
  const labels = $$('[data-zh-label]').map(el => [el, el.getAttribute('aria-label')]);
  const englishTitle = document.title;
  const language = $('#language');
  const toggle = $('.assemble');
  const figure = $('#components');
  const menu = $('.menu');
  const nav = $('#navigation');
  let zh = new URLSearchParams(location.search).get('lang') === 'zh';
  const tr = (en, cn) => zh ? cn : en;

  function setMenu(open) {
    $('.mast').classList.toggle('open', open);
    menu.setAttribute('aria-expanded', String(open));
  }
  menu.addEventListener('click', () => {
    const open = menu.getAttribute('aria-expanded') !== 'true';
    setMenu(open);
    if (open) nav.querySelector('a').focus();
  });
  nav.addEventListener('click', () => setMenu(false));
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && menu.getAttribute('aria-expanded') === 'true') {
      setMenu(false);
      menu.focus();
    }
  });
  $('.mast').addEventListener('focusout', event => {
    if (event.relatedTarget && !$('.mast').contains(event.relatedTarget)) setMenu(false);
  });
  function labelLayers() {
    toggle.querySelector('span').textContent = figure.classList.contains('stacked')
      ? tr('Separate layers', '展开') : tr('Stack layers', '合拢');
  }
  toggle.addEventListener('click', () => {
    toggle.setAttribute('aria-pressed', String(figure.classList.toggle('stacked')));
    labelLayers();
  });

  function updateLanguage() {
    document.documentElement.lang = zh ? 'zh-Hans' : 'en';
    document.title = tr(englishTitle, 'Pyramid Task — 换个会话，接着上次做');
    for (const [el, original] of translatable) {
      if (zh) el.textContent = el.dataset.zh;
      else el.innerHTML = original;
    }
    for (const [el, original] of labels) el.setAttribute('aria-label', tr(original, el.dataset.zhLabel));
    const target = language.querySelector('span');
    target.lang = zh ? 'en' : 'zh-Hans';
    target.textContent = tr('中文', 'EN');
    $$('[data-docs]').forEach(a => {
      a.href = 'https://github.com/KMerdan/pyramid-task' + tr('#readme','/blob/main/README.zh-CN.md');
    });
    $('#report-image').alt = tr('Open the full recovery report showing the task and its pending checks', '打开完整的恢复报告，查看任务和待审核项');
    $('#copy-status').textContent = '';
    labelLayers();
    document.dispatchEvent(new Event('pyramid:language'));
  }
  language.addEventListener('click', () => {
    zh = !zh;
    updateLanguage();
    const url = new URL(location.href);
    if (zh) url.searchParams.set('lang', 'zh');
    else url.searchParams.delete('lang');
    history.replaceState(null, '', url);
  });

  $$('[data-reader]').forEach(button => button.addEventListener('click', () => {
    const builtin = button.dataset.reader === 'builtin';
    const image = 'images/pyramid-task-explanation' + (builtin ? '-builtin' : '') + '.png';
    $('#report-image').src = image;
    $('#report-link').href = image;
    $$('[data-reader]').forEach(b => b.setAttribute('aria-pressed', String(button === b)));
  }));
  function switchInstall() {
    const selected = $('[name="install"]:checked').value;
    $$('[data-install]').forEach(panel => { panel.hidden = panel.dataset.install !== selected; });
    $('#copy-status').textContent = '';
  }
  $$('[name="install"]').forEach(input => input.addEventListener('change', switchInstall));
  $('#copy').addEventListener('click', async () => {
    const code = $('[data-install]:not([hidden]) code');
    try {
      await navigator.clipboard.writeText(code.textContent);
      $('#copy-status').textContent = tr('Commands copied.', '命令已复制。');
    } catch {
      const range = document.createRange();
      range.selectNodeContents(code);
      const selection = window.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
      $('#copy-status').textContent = tr('Commands selected. Use your device’s copy command.', '已选中命令，请使用设备的复制功能。');
    }
  });
  switchInstall();
  if (zh) updateLanguage();
  document.documentElement.classList.add('enhanced');
})();
