// Playback of the recorded example. No host commands run in this page.
(() => {
  'use strict';
  const $ = selector => document.querySelector(selector);
  const $$ = selector => [...document.querySelectorAll(selector)];
  const text = (selector, value) => { $(selector).textContent = value; };
  const tr = (en, zh) => document.documentElement.lang === 'en' ? en : zh;
  const run = JSON.parse($('#recorded-run').textContent);
  const roles = ['plan', 'execute', 'check', 'advise'];
  const hostNames = {codex: 'Codex', claude: 'Claude Code'};
  const catalogs = new Map();
  let catalogRequest = 0;
  let host = 'codex';
  let step = 'audit';
  const states = {
    audit: {
      record: run.check,
      status: ['Implemented · audit pending', '已实现 · 待审核'],
      title: ['Check verifies recovery.', '由 Check 验证恢复过程。'],
      body: ['The reviewer gets two acceptance criteria and the changed file. A passing audit unlocks the integration check.',
        '审核助手收到两个验收条件和改动的文件。通过审核后，才能继续联合验证。'],
    },
    fail: {
      record: run.fail,
      status: ['Failed · repair ready', '审核失败 · 等待修复'],
      title: ['Execute gets the failed check.', '由 Execute 修复原任务。'],
      body: [run.fail.audit.evidence[0] + ' The integration check waits while the agent repairs TASK-201.',
        '中断后仍有部分写入。助手需要修复 TASK-201，联合验证暂时等待。'],
      actions: [['repair', 'Claim repair', '接手修复'], ['advise', 'Investigate first', '先调查原因']],
    },
    repair: {
      record: run.fail,
      status: ['Repair in progress', '修复中'],
      title: ['Repair the rollback path.', '修复回滚逻辑。'],
      body: ['Execute has the failed check and its evidence. Submit the repair for a fresh audit.',
        'Execute 已收到失败记录和证据。提交修复后需要重新审核。'],
      actions: [['audit', 'Submit repair', '提交修复']],
    },
    advise: {
      record: run.advise,
      status: ['Investigation · repair open', '调查中 · 仍需修复'],
      title: ['Advise investigates the failure.', '由 Advise 调查原因。'],
      body: [run.advise.question + ' The advisor receives the task and its dependency.',
        '哪条失败路径留下了部分写入？顾问可以查看当前任务和它的依赖。'],
      actions: [['repair', 'Claim repair', '接手修复'], ['replan', 'Review plan', '检查计划']],
    },
    replan: {
      record: run.replan,
      status: ['Plan review · repair open', '复核计划 · 仍需修复'],
      title: ['Plan reviews the original goal.', '由 Plan 复核原始目标。'],
      body: ['The planner can propose a revision. The original plan and failed audit stay in place until a change is approved.',
        '规划助手可以提出修改建议。审批通过前，原计划和审核失败记录保持不变。'],
      actions: [['repair', 'Keep scope and repair', '按原范围修复']],
    },
    pass: {
      record: run.pass,
      status: ['Task passed · gate ready', '任务通过 · 等待联合验证'],
      title: ['Check can test the pieces together.', '由 Check 进行联合验证。'],
      body: [run.pass.audit.evidence[0] + ' TASK-201 passed. The reviewer can now test the executor against its contract at GATE-290.',
        '中断后数据已恢复原状。TASK-201 通过了审核，接下来可以在 GATE-290 验证执行器和契约是否一致。'],
      actions: [['gate', 'Claim integration check', '接手联合验证']],
    },
    gate: {
      record: run.pass,
      status: ['Integration check in progress', '联合验证中'],
      title: ['The overall goal is still open.', '整个目标尚未验收。'],
      body: ['Check receives evidence from the contributing tasks. The gate needs its own result before the outcome can pass.',
        'Check 已收到相关任务的证据。联合验证仍需独立的结果，之后才能验收成果。'],
    },
  };

  function display() {
    const { record, status, title, body, actions = [] } = states[step];
    const verdict = step === 'audit' ? 'pending' : record === run.pass ? 'pass' : 'fail';
    $('#run-detail').dataset.verdict = verdict;
    $$('[data-branch]').forEach(button => {
      button.setAttribute('aria-pressed', String(button.dataset.branch === verdict));
    });
    text('#packet-node', record.node);
    text('#packet-state', tr(...status));
    text('#decision-title', tr(...title));
    text('#packet-context', tr(...body));
    text('#packet-fields', JSON.stringify(record, null, 2));
    const catalog = catalogs.get(host);
    const model = catalog?.models.find(m => m.value === catalog.confirmed?.[record.role]);
    $('#packet-model').hidden = !model;
    text('#packet-model', model ? [record.role, model.label].join(' / ') : '');
    const choices = $('#choices');
    choices.replaceChildren();
    for (const [next, en, zh] of actions) {
      const button = document.createElement('button');
      button.type = 'button';
      button.textContent = tr(en, zh);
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
    let status = tr('Open a catalog to see the suggested models.', '打开模型目录，查看各角色的推荐模型。');
    if (catalog) {
      for (const select of $$('select[data-role]')) {
        const role = select.dataset.role;
        const options = catalog.models.map(model => {
          const suggested = model.value === catalog.suggestions[role];
          return new Option(model.label + (suggested ? tr(' · suggested',' · 推荐') : ''), model.value);
        });
        select.replaceChildren(...options);
        select.value = catalog.draft[role];
      }
      status = catalog.confirmed
        ? tr('The demo uses your last confirmed selection.', '示例已应用上次确认的选择。')
        : tr('Review the four suggestions and confirm your choices.', '请核对四个角色的推荐模型并确认选择。');
    }
    text('#catalog-status', status);
    display();
  }
  function readCatalog(data) {
    if (data?.host !== host) throw new Error(tr('Open a catalog for ' + hostNames[host] + ' or switch hosts.',
      '请打开 ' + hostNames[host] + ' 的模型目录，或切换宿主。'));
    const {models, suggestions} = data;
    if (!Array.isArray(models) || !models.length || !models.every(model =>
      typeof model?.value === 'string' && model.value.trim() && typeof model.label === 'string' && model.label.trim())) {
      throw new Error(tr('Export a catalog with model labels and values.', '请导出包含模型名称和标识的目录。'));
    }
    const values = new Set(models.map(model => model.value));
    if (values.size !== models.length || !roles.every(role => values.has(suggestions?.[role]))) {
      throw new Error(tr('Export a fresh catalog with distinct IDs and four suggestions.', '请重新导出含不同模型标识和四项推荐的目录。'));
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
        ? tr('Unable to read this file. Open the JSON exported by the command above.', '无法读取文件，请打开上面命令导出的 JSON。')
        : error.message);
    }
    event.target.value = '';
  });
  $('#policy-picker').addEventListener('change', event => {
    const select = event.target;
    catalogs.get(host).draft[select.dataset.role] = select.value;
    text('#catalog-status', tr('Confirm your choices to use them in the demo.', '确认选择后将在示例中使用。'));
  });
  $('#policy-picker').addEventListener('submit', event => {
    event.preventDefault();
    const catalog = catalogs.get(host);
    if (host === 'claude' && roles.some(role => !catalog.models.find(model => model.value === catalog.draft[role]).resolved)) {
      text('#catalog-status', tr('Choose resolved Claude Code entries or export the catalog again.', '请选用已解析的 Claude Code 模型，或重新导出目录。'));
      return;
    }
    catalog.confirmed = {...catalog.draft};
    renderCatalog();
  });
  document.addEventListener('pyramid:language', renderCatalog);
  renderCatalog();
})();
