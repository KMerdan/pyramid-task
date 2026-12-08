(() => {
  'use strict';
  const $ = selector => document.querySelector(selector);
  const $$ = selector => [...document.querySelectorAll(selector)];
  const text = (selector,value) => {$(selector).textContent=value;};
  const run = JSON.parse($('#recorded-run').textContent);
  const roles = ['plan', 'execute', 'check', 'advise'];
  const hostNames = {codex: 'Codex', claude: 'Claude Code'};
  const catalogs = new Map();
  let catalogRequest = 0;
  let host='codex', step='audit', verdict=null;
  const actions={
    audit:[],
    failed:[['claim','Claim repair task'],['advise','Investigate first']],
    advise:[['claim','Claim repair task'],['replan','Review the plan']],replan:[['claim','Keep the scope and repair']],repair:[['submit','Submit repaired implementation']],
    passed:[['gate','Claim joint gate']],gate:[]
  };
  function handoff() {
    if(step==='audit')return run.check;
    if(step==='advise'||step==='replan')return run[step];
    return run[verdict];
  }
  function chosenModel(role) {
    const catalog = catalogs.get(host);
    if (!catalog || !catalog.confirmed) return null;
    return catalog.models.find(model => model.value === catalog.confirmed[role]).label;
  }
  function syncFigure(){
    const record=handoff();
    const observation=step==='audit'?'pending':verdict;
    const labels={audit:'Check',failed:'Repair ready',repair:'Repair claimed',passed:'Gate ready',gate:'Gate claimed',advise:'Investigate',replan:'Review plan'};
    const role=record.role[0].toUpperCase()+record.role.slice(1);
    text('#layer-id',record.node);
    text('#layer-description',[role, chosenModel(record.role), step==='audit'?'Audit pending':labels[step]].filter(Boolean).join(' · '));
    $$('[data-observation]').forEach(button=>button.setAttribute('aria-pressed',String(button.dataset.observation===observation)));
    $$('[data-branch]').forEach(button=>button.setAttribute('aria-pressed',String(button.dataset.branch===observation)));
    $$('[data-branch-card]').forEach(card=>card.classList.toggle('selected',card.dataset.branchCard===observation));
    document.dispatchEvent(new CustomEvent('pyramid:route',{detail:{observation,node:record.node}}));
  }
  $$('[data-observation], [data-branch]').forEach(button=>button.addEventListener('click',()=>{
    const chosen=button.dataset.observation || button.dataset.branch;
    verdict=chosen==='pending'?null:chosen;
    step=verdict===null?'audit':verdict==='pass'?'passed':'failed';
    display();
    if (button.dataset.branch) $('#decision-title').focus();
  }));
  function display() {
    const checking=step==='audit';
    const record=handoff();
    const descriptions={
      audit:['Awaiting audit',verdict==='fail'?'Does the repair restore the original state?':'Does the executor restore the original state?',
        'Follow either test result above. The recorded verdict determines which node can be claimed and what evidence its worker receives.'],
      failed:['Recorded audit failure','The same task needs repair.',
        'The failed rollback check puts TASK-201 into rework. The coordinator can claim it for the model assigned to Execute.'],
      advise:['Advisory investigation','Ask Advise about the failure.',
        'The coordinator can request a task-scoped investigation. Advise receives the failed task and its dependency while the repair stays open.'],
      replan:['Replanning packet','What if the contract must change?',
        'Plan receives the current graph and primary task states to draft a revision. Previewing this packet leaves the existing plan and failed audit in place.'],
      repair:['Repair task claimed','Execute gets the failed check.',
        'The repair packet includes the previous verdict and its evidence. Submitting the repaired implementation triggers a fresh Check when prerequisites are ready.'],
      passed:['Recorded audit pass','The joint gate is ready.',
        'TASK-201 passed its audit. GATE-290 can now check whether the contract, executor and recovery behavior work together. The overall intent remains open.'],
      gate:['Joint gate claimed','Check receives the contributing work.',
        'The gate worker receives the task evidence and contract. Its own audit still needs evidence that the pieces work together.']
    };
    const [label,title,body]=descriptions[step];
    text('#decision-step',label);text('#decision-title',title);text('#decision-text',body);
    text('#packet-node',record.node);
    text('#packet-role',record.role[0].toUpperCase()+record.role.slice(1));
    text('#packet-model',chosenModel(record.role) || 'Chosen in your host');
    const packetStates={audit:'Implemented · pending audit',failed:'Needs rework · audit failed',repair:'Claimed for repair',advise:'Advisory request · rework open',replan:'Plan review · rework open',passed:'Implementation passed · gate ready',gate:'Joint gate claimed'};
    text('#packet-state',packetStates[step]);
    let context,fields;
    if(checking){
      context='Acceptance criteria and the implementation’s changed file.';
      fields={criteria:record.criteria,changed_files:record.files};
    }else if(step==='advise'){
      context=record.question;
      fields={question:record.question,verification:record.verification,context_nodes:record.context_nodes};
    }else if(step==='replan'){
      context='Current plan, original intent and the primary nodes’ states.';
      fields={plan_id:record.node,intent:record.intent,context_nodes:record.context_nodes};
    }else{
      context=record.audit.evidence[0]+' '+(verdict==='fail'?'Repair recommendation and failed check attached.':'Contract and implementation evidence available for the joint audit.');
      fields={audit_event:record.event,check:record.audit.id,result:record.audit.result,recommended_action:record.recommended_action,context_nodes:record.context_nodes};
    }
    text('#packet-context',context);
    text('#layer-context',context);
    text('#packet-fields',JSON.stringify(fields,null,2));
    text('[data-station="next"]',checking?'Next handoff':step==='advise'?'Investigate':step==='replan'?'Review plan':verdict==='fail'?'Repair task':'Joint gate');
    $$('[data-station]').forEach(station=>{
      const current=station.dataset.station===(checking?'check':'next');
      station.classList.toggle('current',current);
      if(current)station.setAttribute('aria-current','step');else station.removeAttribute('aria-current');
    });
    const target=$('#choices');
    target.replaceChildren();
    for(const [action,caption] of actions[step]){
      const button=document.createElement('button');button.type='button';button.className='action';button.dataset.action=action;button.textContent=caption;target.append(button);
    }
    $('#reset').hidden=checking && verdict===null;
    syncFigure();
  }
  function act(action){
    if(action==='claim')step='repair';
    if(action==='advise'||action==='replan')step=action;
    if(action==='submit')step='audit';
    if(action==='gate')step='gate';
    display();
    if (step==='audit') $('[data-branch]').focus();
    else $('#decision-title').focus({preventScroll:true});
  }
  $('#choices').addEventListener('click',event=>{
    const button=event.target.closest('[data-action]');if(button)act(button.dataset.action);
  });
  $('#reset').addEventListener('click',()=>{step='audit';verdict=null;display();$('[data-branch]').focus();});

  function renderCatalog() {
    const catalog = catalogs.get(host);
    text('#catalog-command','python3 plugins/pyramid-task/scripts/pyramid.py models catalog --host '+host+' --project /path/to/your/project --json > pyramid-models.json');
    $('#policy-picker').hidden = !catalog;
    let status = 'Open a catalog to see the four suggestions from your host.';
    if (catalog) {
      for (const select of $$('select[data-role]')) {
        const role = select.dataset.role;
        const options = catalog.models.map(model => {
          const suggested = model.value === catalog.suggestions[role];
          return new Option(model.label + (suggested ? ' · suggested' : ''), model.value);
        });
        select.replaceChildren(...options);
        select.value = catalog.draft[role];
      }
      status = catalog.models.length+' models from '+hostNames[host]+'. '+
        (catalog.confirmed ? 'Your last confirmed choices apply to the walkthrough.' : 'Review the four suggestions and confirm your choices.');
    }
    text('#catalog-status',status);
    display();
  }
  function readCatalog(data) {
    if (data?.host !== host) throw new Error('Open a catalog exported for '+hostNames[host]+', or switch hosts above.');
    const {models, suggestions} = data;
    if (!Array.isArray(models) || !models.length || !models.every(model =>
      typeof model?.value === 'string' && model.value.trim() && typeof model.label === 'string' && model.label.trim())) {
      throw new Error('The catalog needs a list of models with labels and values.');
    }
    const values = new Set(models.map(model => model.value));
    if (values.size !== models.length || !roles.every(role => values.has(suggestions?.[role]))) {
      throw new Error('Export a fresh catalog with distinct model IDs and a suggestion for every role.');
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
      text('#catalog-status', error instanceof SyntaxError ? 'This file could not be read as JSON. Open the output of the catalog command above.' : error.message);
    }
    event.target.value = '';
  });
  $('#policy-picker').addEventListener('change', event => {
    const select = event.target;
    catalogs.get(host).draft[select.dataset.role] = select.value;
    text('#catalog-status','Confirm these four choices to use them in the walkthrough.');
  });
  $('#policy-picker').addEventListener('submit', event => {
    event.preventDefault();
    const catalog = catalogs.get(host);
    if (host === 'claude' && roles.some(role => !catalog.models.find(model => model.value === catalog.draft[role]).resolved)) {
      text('#catalog-status','Claude Code must resolve all four selected models. Choose resolved entries or export the catalog again.');
      return;
    }
    catalog.confirmed = {...catalog.draft};
    renderCatalog();
  });
  $$('[data-reader]').forEach(button=>button.addEventListener('click',()=>{
    const builtin=button.dataset.reader==='builtin';
    const image='images/pyramid-task-explanation'+(builtin?'-builtin':'')+'.png';
    $('#report-image').src=image;$('#report-link').href=image;
    $('#report-image').alt=(builtin?'Built-in':'Answer me with HTML')+' recovery report with the audit path and the missing outcome check';
    $$('[data-reader]').forEach(b=>b.setAttribute('aria-pressed',String(button===b)));
  }));
  function switchInstall(){
    const selected=$('[name="install"]:checked').value;
    $$('[data-install]').forEach(panel=>{panel.hidden=panel.dataset.install!==selected;});
    text('#copy-status','');
  }
  $$('[name="install"]').forEach(input=>input.addEventListener('change',switchInstall));
  $('#copy').addEventListener('click',async()=>{
    const code=$('[data-install]:not([hidden]) code');
    try{
      await navigator.clipboard.writeText(code.textContent);
      text('#copy-status','Commands copied.');
    }catch{
      const range=document.createRange();range.selectNodeContents(code);
      const selection=window.getSelection();selection.removeAllRanges();selection.addRange(range);
      text('#copy-status','Commands selected. Use your device’s copy command.');
    }
  });
  renderCatalog();switchInstall();
  document.documentElement.classList.add('enhanced');
})();
