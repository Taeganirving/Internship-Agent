'use strict';
const $ = id => document.getElementById(id);
const stages = ['saved','applied','interviewing','offer','rejected'];
const pretty = value => value.replaceAll('_',' ').replace(/^./, c => c.toUpperCase());
const dollars = n => '$' + n.toLocaleString('en-US');
const date = value => new Date(value).toLocaleDateString('en-US', {timeZone:'UTC',dateStyle:'medium'});
let listings = [], tracked = new Map(), ready = false;

function node(tag, text = '', cls = '') {
  const el = document.createElement(tag);
  el.textContent = text;
  el.className = cls;
  return el;
}

async function api(path, method = 'GET', body) {
  const response = await fetch(path, {
    method, headers:{'X-Requested-With':'fetch','Content-Type':body instanceof File ? 'application/pdf' : 'application/json'},
    body:body instanceof File ? body : JSON.stringify(body)
  });
  if (response.status === 401) location.assign('/login');
  if (response.status === 204) return;
  const data = await response.json();
  if (!response.ok) {
    const detail = Array.isArray(data.detail)
      ? data.detail.map(e => pretty(e.loc.slice(1).join('.') || 'Request') + ': ' + e.msg.replace(/^Value error, /, '')).join(', ')
      : data.detail;
    throw new Error(detail || 'Request failed');
  }
  return data;
}

async function run(out, work, control) {
  if (control) control.disabled = true;
  out.textContent = 'Working...';
  try {
    const result = await work();
    out.replaceChildren(result ?? '');
  } catch (error) {
    out.replaceChildren(node('span', error.message.replace(/[.]+$/, '') + '. Check the details and try again.', 'error'));
  } finally {
    if (control) control.disabled = false;
  }
}

function navigate() {
  const active = [...document.querySelectorAll('nav a')].find(a => a.hash === location.hash)
    || document.querySelector('nav a');
  for (const a of document.querySelectorAll('nav a')) {
    $(a.hash.slice(1)).hidden = a !== active;
    if (a === active) a.setAttribute('aria-current','page');
    else a.removeAttribute('aria-current');
  }
}
window.addEventListener('hashchange', navigate);
navigate();

function objective(data) {
  const counts = data.counts_by_stage;
  const remaining = node('div');
  remaining.append(node('b',data.days_remaining), (data.days_remaining === 1 ? ' day until ' : ' days until ') + date(data.target_date));
  $('objective').replaceChildren(remaining, 'Graduation: ' + new Date(data.graduation)
    .toLocaleDateString('en-US',{month:'long',year:'numeric',timeZone:'UTC'}));
  $('metrics').replaceChildren();
  for (const [label,n] of [['Tracked',data.total_applications],['Sent',data.applications_sent],
    ['Interviewing',counts.interviewing],['Offers',counts.offer]]) {
    const metric = node('div',label);
    metric.prepend(node('strong',n));
    $('metrics').append(metric);
  }
  $('metrics').append(node('p',stages.map(s => pretty(s) + ': ' + counts[s]).join(', ')));
  const saved = data.move_fund_saved_usd, target = data.move_fund_target_usd;
  $('goal').textContent = dollars(saved) + ' of ' + dollars(target);
  $('progress').max = target;
  $('progress').value = saved;
  $('saved').value = saved;
  $('fund').querySelector('button').disabled = false;
}

$('fund').onsubmit = event => {
  event.preventDefault();
  run($('fund').querySelector('[role=status]'), async () => {
    objective(await api('/objective/fund','PUT',{saved_usd:$('saved').valueAsNumber}));
    return 'Saved';
  }, event.submitter);
};

function sourceLabel(source) {
  return {manual_url:'Imported URL', manual_linkedin:'LinkedIn', manual_indeed:'Indeed',
    greenhouse:'Greenhouse', lever:'Lever', ashby:'Ashby'}[source] || pretty(source);
}

function heading(job) {
  const card = node('article','','panel');
  const row = node('div','','row');
  row.append(node('h3',job.title + ' at ' + job.company),
    node('span',job.match_score == null ? 'Unscored' : job.match_score + ' / 100','score'));
  card.append(row);
  const meta = node('p',[job.location || 'Location unknown',sourceLabel(job.source),
    (job.discovered_at || job.date_found || '').slice(0,10)].filter(Boolean).join(' - '));
  card.append(meta);
  let url;
  try { url = new URL(job.url); } catch { return card; }
  if (!['http:','https:'].includes(url.protocol) || url.username || url.password) return card;
  const link = node('a','Open listing');
  link.href = url.href;
  link.target = '_blank';
  link.rel = 'noopener noreferrer';
  meta.append(' - ',link);
  if (/(^|\.)(linkedin|indeed|lnkd)\./i.test(url.hostname) || /^manual_(linkedin|indeed)$/.test(job.source))
    meta.append(' - Recommendation only');
  return card;
}

function provenance(data) {
  return [data.provider,data.model,data.cached ? 'Cached' : '',data.fallback ? 'Fallback' : '',data.reason && pretty(data.reason)]
    .filter(Boolean).join(' - ');
}

function analysis(data) {
  if (!data) return node('p','No analysis yet. Choose Analyze to review this listing.');
  const box = node('div');
  box.append(node('strong',pretty(data.verdict) + ' - ' + data.fit_score + '/100'),
    node('p',provenance(data) + ' - ' + date(data.analyzed_at)));
  for (const field of ['why_it_fits','why_it_might_not','missing_skills','eligibility_flags'])
    box.append(node('p',pretty(field) + ': ' + (data[field].join('; ') || 'None')));
  return box;
}

function draft(data) {
  const box = node('div');
  const copy = node('button','Copy draft');
  copy.onclick = async () => {
    try {
      await navigator.clipboard.writeText(data.text);
      copy.textContent = 'Copied';
    } catch { copy.textContent = 'Select text and copy manually'; }
  };
  box.append(node('strong',pretty(data.kind) + ' - ' + data.created_at),node('p',provenance(data)),
    node('pre',data.text),copy,node('p','Source facts: ' + data.source_facts.join('; ')),
    node('p','Warnings: ' + ([...data.warnings,...data.flagged_skills].join('; ') || 'None')),
    node('p','Verify every claim before using this draft.'));
  return box;
}

function listing(job) {
  const card = heading(job);
  const path = '/internships/' + job.id;
  const record = tracked.get(job.id);
  const details = node('details');
  details.append(node('summary','Description'),node('pre',job.description || 'No description provided.'));
  const actions = node('fieldset','','row actions'), out = node('div','','output');
  out.setAttribute('role','status');
  function action(label, work, cls) {
    const button = node('button',label,cls);
    button.onclick = () => run(out,work,actions);
    actions.append(button);
  }
  if (record) actions.append(node('b',pretty(record.stage)));
  else action('Save',async () => {
    await api('/applications','POST',{internship_id:job.id});
    await refresh();
  },'primary');
  let host = '';
  try { host = new URL(job.url).hostname.replace(/\.$/, ''); } catch { /* Legacy URL. */ }
  if (/(^|[.])(linkedin|indeed)[.]|(^|[.])(lnkd[.]in|indeedjobs[.]com)$/.test(host) ||
      /^manual_(linkedin|indeed)$/.test(job.source)) {
    const blocked = node('button','Apply');
    blocked.disabled = true;
    actions.append(blocked,node('small','LinkedIn and Indeed are recommendation-only.'));
  } else action('Apply',async () => {
    if (!confirm('Fill this site with saved answers, resume and latest cover letter? The site may save them immediately. Check the address first.\n' + job.url)) return;
    showSession(await api(path + '/apply','POST'));
    location.hash = 'review';
    $('review').scrollIntoView();
  });
  action('Analyze',async () => analysis(await api(path + '/analyze','POST')));
  action('Cover letter',async () => draft(await api(path + '/draft','POST',{kind:'cover_letter'})));
  action('Resume bullets',async () => draft(await api(path + '/draft','POST',{kind:'resume_bullets'})));
  action('Analysis & drafts',async () => {
    const [cached,history] = await Promise.all([api(path + '/analysis'),api(path + '/drafts')]);
    const box = node('div');
    box.append(analysis(cached),node('h3','Prior drafts: ' + history.length),...history.map(draft));
    return box;
  });
  card.append(node('p',job.explanation || 'No explanation recorded.'),
    node('p','Missing skills: ' + (job.missing_skills.join(', ') || 'None flagged')),details,actions,out);
  return card;
}

function render() {
  if (!ready) return;
  const query = $('search').value.trim().toLowerCase();
  const matches = listings.filter(j =>
    (!$('source').value || j.source === $('source').value) &&
    (!$('stage').value || (tracked.get(j.id)?.stage || 'untracked') === $('stage').value) &&
    [j.title,j.company,j.location,j.description].join(' ').toLowerCase().includes(query));
  if ($('sort').value === 'new') matches.sort((a,b) => b.id - a.id);
  $('count').textContent = matches.length + ' of ' + listings.length + (listings.length === 1 ? ' listing' : ' listings');
  $('results').replaceChildren(...matches.map(listing));
  if (!matches.length) $('results').textContent = listings.length
    ? 'No matches. Try clearing filters.' : 'No listings yet. Choose Discover jobs to search public job boards or Add listing to enter a link.';
}
for (const id of ['sort','search','source','stage']) $(id).oninput = render;
for (const s of ['untracked',...stages]) $('stage').add(new Option(pretty(s),s));

function application(job, record) {
  const card = heading(job);
  const form = node('form','','row'), status = node('span');
  status.setAttribute('role','status');
  const select = node('select'), input = node('input');
  for (const s of stages) select.add(new Option(pretty(s),s));
  select.value = record.stage;
  input.type = 'date';
  input.value = record.date_applied || '';
  select.onchange = () => { input.disabled = select.value === 'saved'; };
  select.onchange();
  const stage = node('label','Stage'), applied = node('label','Date applied');
  stage.append(select);
  applied.append(input);
  form.append(stage,applied,node('button','Update'),status);
  form.onsubmit = event => {
    event.preventDefault();
    const body = {stage:select.value};
    if (!input.disabled && input.value) body.date_applied = input.value;
    run(status,async () => {
      await api('/applications/' + record.id,'PATCH',body);
      await refresh();
    },event.submitter);
  };
  card.append(form);
  return card;
}

async function refresh() {
  api('/objective').then(objective).catch(() => {
    for (const id of ['objective','metrics','goal']) $(id).textContent = 'Objective unavailable. Reload to retry.';
  });
  try {
    const [jobs,records] = await Promise.all([api('/internships'),api('/applications')]);
    listings = jobs;
    tracked = new Map(records.map(r => [r.internship_id,r]));
    const index = new Map(jobs.map(j => [j.id,j]));
    const source = $('source'), previous = source.value;
    source.length = 1;
    for (const s of new Set(jobs.map(j => j.source))) source.add(new Option(sourceLabel(s),s));
    source.value = previous;
    ready = true;
    render();
    $('stages').replaceChildren();
    for (const s of stages) {
      const group = records.filter(r => r.stage === s);
      $('stages').append(node('h3',pretty(s) + ': ' + group.length));
      for (const r of group) $('stages').append(application(index.get(r.internship_id),r));
      if (!group.length) $('stages').append(node('p','No applications in this stage.'));
    }
    await run($('waiting'),async () => {
      const reminders = await api('/reminders');
      if (!reminders.length) return 'All caught up. No follow-ups due.';
      const box = node('div');
      for (const r of reminders) {
        const card = heading(index.get(r.internship_id));
        const stamp = /Z|[+-]\d\d:\d\d$/.test(r.updated_at) ? r.updated_at : r.updated_at.slice(0,10) + 'T00:00:00Z';
        card.append(node('b',Math.floor((Date.now()-Date.parse(stamp))/86400000) + ' days waiting'));
        box.append(card);
      }
      return box;
    });
  } catch {
    ready = false;
    for (const id of ['results','stages','waiting']) $(id).textContent = 'Could not load records. Reload to retry.';
  }
}

function summary(report) {
  const {fetched,accepted,new:added,duplicate,rejected,errors} = report.totals;
  return [added + ' new', fetched + ' checked', accepted + ' accepted',
    duplicate + (duplicate === 1 ? ' duplicate' : ' duplicates'), rejected + ' rejected',
    errors + (errors === 1 ? ' error' : ' errors')].join(', ');
}
function lastRun() {
  return run($('last'),async () => {
    const {configured_sources:n,last_run:last} = await api('/discover/status');
    return n + (n === 1 ? ' public job board' : ' public job boards') +
      (last ? '. Last search on ' + date(last.finished_at) + ': ' + summary(last) : '. No searches yet.');
  });
}
$('run').onclick = () => run($('report'),async () => {
  const report = await api('/discover','POST');
  if (report.totals.new) {
    for (const id of ['search','source','stage']) $(id).value = '';
    $('sort').value = 'new';
  }
  await refresh();
  location.hash = 'listings';
  navigate();
  $('listing-title').focus({preventScroll:true});
  $('listing-title').scrollIntoView();
  $('last').textContent = 'Search completed on ' + date(report.finished_at);
  const errors = report.sources.filter(s => s.error)
    .map(s => s.company + ': ' + s.error.replace(/([a-z])([A-Z])/g,'$1 $2'));
  return [summary(report),...errors].join('. ');
},$('run'));
$('import').onsubmit = event => {
  event.preventDefault();
  const form = event.target, manual = event.submitter?.value === 'manual';
  const fields = Object.fromEntries([...new FormData(form)].filter(([,v]) => v.trim()));
  run(form.querySelector('[role=status]'),async () => {
    if (manual && !(fields.title && fields.company)) throw new Error('Enter a job title and company name');
    const data = await api(manual ? '/internships' : '/internships/import','POST',fields);
    form.reset();
    await refresh();
    return (data.duplicate ? 'Already listed - ' : 'Saved - ') + (data.listing || data).title +
      ' - ' + ({extracted:'Details imported', failed:'Could not import details',
        not_fetched_hands_off:'Page not fetched'}[data.extraction_status] || 'Added manually');
  },event.submitter);
};
if ($('logout')) $('logout').onclick = async () => {
  try { await api('/logout','POST'); location.replace('/login'); }
  catch { $('logout').textContent = 'Sign out failed. Retry'; }
};
run($('model'),async () => {
  const data = await api('/llm/status');
  return provenance(data) + (data.configured ? ' - Configured' : ' - Using rules');
});
lastRun();
refresh();

function vaultState(data, reset = true) {
  $('complete').textContent = data.completed + ' of ' + data.total + ' answers saved, including defaults.';
  $('resumeState').textContent = data.resume ? 'Resume uploaded. Upload again to replace it.' : 'No resume uploaded.';
  if (!reset) return;
  const titles = {linkedin_url:'LinkedIn URL',github_url:'GitHub URL',portfolio_url:'Portfolio URL',
    race_ethnicity:'Race or ethnicity',school:'School',gender:'Gender'};
  $('answers').replaceChildren();
  for (const [key,value] of Object.entries(data.answers)) {
    const choice = ['work_authorization','sponsorship_needed','willing_to_relocate'].includes(key);
    const label = node('label',titles[key] || pretty(key));
    const input = node(choice ? 'select' : 'input');
    if (choice) input.append(new Option('Choose',''),new Option('Yes'),new Option('No'));
    else {
      input.type = key.endsWith('_date') ? 'date' : key.endsWith('_url') ? 'url' :
        key === 'email' ? 'email' : key === 'phone' ? 'tel' : 'text';
      input.maxLength = 500;
    }
    input.name = key;
    input.value = value;
    label.append(input);
    $('answers').append(label);
  }
  $('vault').querySelector('button').disabled = false;
}
run($('vaultMessage'),async () => vaultState(await api('/vault')));
$('vault').onsubmit = event => {
  event.preventDefault();
  const answers = Object.fromEntries(new FormData(event.target));
  run($('vaultMessage'),async () => {
    vaultState(await api('/vault','PUT',answers));
    return 'Answers saved.';
  },event.submitter);
};
$('clear').onclick = () => {
  if (confirm('Delete saved answers and resume from the PC?')) run($('vaultMessage'),async () => {
    vaultState(await api('/vault','DELETE'));
    $('resume').reset();
    return 'Vault cleared.';
  },$('clear'));
};
$('resume').onsubmit = event => {
  event.preventDefault();
  const form = event.target;
  run(form.querySelector('[role=status]'),async () => {
    vaultState(await api('/vault/resume','PUT',form.querySelector('input').files[0]),false);
    form.reset();
    return 'Resume saved.';
  },event.submitter);
};

let shown = '', timer;
function showSession(data) {
  clearTimeout(timer);
  if (!data) return;
  const active = ['filling','ready_for_review'].includes(data.status);
  if (active) timer = setTimeout(checkSession,2500);
  if (shown === data.id + data.status) return;
  shown = data.id + data.status;
  const box = $('session');
  box.replaceChildren(node('h3',data.company + ' - ' + data.title),node('b',pretty(data.status)));
  if (data.message) box.append(node('p',data.message));
  if (data.status === 'submitted_by_user') refresh();
  if (!active) return;
  const controls = node('div','','row');
  function control(label, action) {
    const button = node('button',label);
    button.onclick = () => run($('applyMessage'),async () => {
      showSession(await api('/apply/' + data.id + '/' + action,'POST'));
    },button);
    controls.append(button);
  }
  if (data.status === 'ready_for_review') {
    if (data.captcha) box.append(node('p','CAPTCHA detected. Filling stopped. Complete the form manually.','error'));
    box.append(node('p','Review the open browser on the PC or via Remote Desktop. Check every answer and press Submit yourself. Mark applied only after submitting. Both controls close Chromium, as does the 30 minute timeout.'));
    control('Mark applied','mark');
  }
  control('Discard session','discard');
  box.append(controls);
  if (data.status !== 'ready_for_review') return;
  box.append(node('h3','Unanswered'),node('pre',data.unanswered.join('\n') || 'None detected. Check for other questions.'));
  box.append(node('h3','Entered'),node('pre',data.entered.map(f => f.label + ': ' + f.value).join('\n') || 'No recognized fields.'));
  const image = node('img');
  image.alt = 'Application at the end of automatic filling';
  image.src = '/apply/' + data.id + '/screenshot';
  box.append(image);
}
async function checkSession() {
  try { showSession(await api('/apply')); }
  catch {
    $('applyMessage').textContent = 'Could not check the browser. Retrying.';
    timer = setTimeout(checkSession,5000);
  }
}
checkSession();
