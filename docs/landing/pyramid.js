// Playback of the recorded example. No host commands run in this page.
(() => {
  'use strict';
  const $ = selector => document.querySelector(selector);
  const $$ = selector => [...document.querySelectorAll(selector)];
  const text = (selector, value) => { $(selector).textContent = value; };
  let tr;
  const run = JSON.parse($('#recorded-run').textContent);
  const roles = ['plan', 'execute', 'check', 'advise'];
  const hostNames = {codex: 'Codex', claude: 'Claude Code'};
  const catalogs = new Map();
  let catalogRequest = 0;
  let host = 'codex';
  let step = 'audit';
  const states = {
    audit: {record: run.check},
    fail: {record: run.fail, actions: ['repair', 'advise']},
    repair: {record: run.fail, actions: ['audit']},
    advise: {record: run.advise, actions: ['repair', 'replan']},
    replan: {record: run.replan, actions: ['repair']},
    pass: {record: run.pass, actions: ['gate']},
    gate: {record: run.pass},
  };

  function display() {
    const { record, actions = [] } = states[step];
    const verdict = step === 'audit' ? 'pending' : record === run.pass ? 'pass' : 'fail';
    $('#run-detail').dataset.verdict = verdict;
    $$('[data-branch]').forEach(button => {
      button.setAttribute('aria-pressed', String(button.dataset.branch === verdict));
    });
    text('#packet-node', record.node);
    text('#packet-state', tr(step + '.status'));
    text('#decision-title', tr(step + '.title'));
    text('#packet-context', tr(step + '.body'));
    text('#packet-fields', JSON.stringify(record, null, 2));
    const catalog = catalogs.get(host);
    const model = catalog?.models.find(m => m.value === catalog.confirmed?.[record.role]);
    $('#packet-model').hidden = !model;
    text('#packet-model', model ? [record.role, model.label].join(' / ') : '');
    const choices = $('#choices');
    choices.replaceChildren();
    for (const next of actions) {
      const button = document.createElement('button');
      button.type = 'button';
      button.textContent = tr('action.' + (step === 'replan' ? 'keep' : next));
      button.addEventListener('click', () => move(next));
      choices.append(button);
    }
  }
  function move(next) {
    step = next;
    display();
    if (next === 'audit') {
      $('[data-branch]').focus();
    } else {
      $('#decision-title').focus({preventScroll:true});
      const bounds = $('#run-detail').getBoundingClientRect();
      if (bounds.bottom > innerHeight || bounds.top < 0) $('#run-detail').scrollIntoView({block:'nearest'});
    }
  }
  $$('[data-branch]').forEach(button => button.addEventListener('click', () => move(button.dataset.branch)));
  $('#reset').addEventListener('click', () => move('audit'));

  function renderCatalog() {
    const catalog = catalogs.get(host);
    text('#catalog-command', 'python3 plugins/pyramid-task/scripts/pyramid.py models catalog --host ' + host +
      ' --project /path/to/your/project --json > pyramid-models.json');
    $('#policy-picker').hidden = !catalog;
    let status = tr('catalog.start');
    if (catalog) {
      for (const select of $$('select[data-role]')) {
        const role = select.dataset.role;
        const options = catalog.models.map(model => {
          const suggested = model.value === catalog.suggestions[role];
          return new Option(model.label + (suggested ? tr('catalog.suggested') : ''), model.value);
        });
        select.replaceChildren(...options);
        select.value = catalog.draft[role];
      }
      status = catalog.confirmed
        ? tr('catalog.confirmed')
        : tr('catalog.review');
    }
    text('#catalog-status', status);
    display();
  }
  function readCatalog(data) {
    if (data?.host !== host) throw new Error(tr('catalog.wrong').replace('{host}', hostNames[host]));
    const {models, suggestions} = data;
    if (!Array.isArray(models) || !models.length || !models.every(model =>
      typeof model?.value === 'string' && model.value.trim() && typeof model.label === 'string' && model.label.trim())) {
      throw new Error(tr('catalog.labels'));
    }
    const values = new Set(models.map(model => model.value));
    if (values.size !== models.length || !roles.every(role => values.has(suggestions?.[role]))) {
      throw new Error(tr('catalog.ids'));
    }
    return {models, suggestions, draft:{...suggestions}, confirmed:null};
  }
  $$('[name="host"]').forEach(input => input.addEventListener('change', () => {
    host = input.value;
    catalogRequest++;
    $('#catalog-file').value = '';
    renderCatalog();
  }));
  $('#catalog-file').addEventListener('change', async event => {
    const file = event.target.files[0];
    const request = ++catalogRequest;
    if (!file) return;
    try {
      const contents = await file.text();
      if (request !== catalogRequest) return;
      catalogs.set(host, readCatalog(JSON.parse(contents)));
      renderCatalog();
    } catch (error) {
      if (request !== catalogRequest) return;
      text('#catalog-status', error instanceof SyntaxError || error instanceof DOMException
        ? tr('catalog.invalid')
        : error.message);
    }
    event.target.value = '';
  });
  $('#policy-picker').addEventListener('change', event => {
    const select = event.target;
    catalogs.get(host).draft[select.dataset.role] = select.value;
    text('#catalog-status', tr('catalog.confirm'));
  });
  $('#policy-picker').addEventListener('submit', event => {
    event.preventDefault();
    const catalog = catalogs.get(host);
    if (host === 'claude' && roles.some(role => !catalog.models.find(model => model.value === catalog.draft[role]).resolved)) {
      text('#catalog-status', tr('catalog.resolve'));
      return;
    }
    catalog.confirmed = {...catalog.draft};
    renderCatalog();
    $('#handoff').open = true;
    $('#decision-title').focus();
  });
  document.addEventListener('pyramid:language', event => {
    tr = event.detail;
    renderCatalog();
  });
})();
