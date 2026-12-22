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

async function pages(path) {
  const rows = [];
  const separator = path.includes('?') ? '&' : '?';
  while (true) {
    const page = await api(path + separator + 'limit=100&offset=' + rows.length);
    rows.push(...page);
    if (page.length < 100) return rows;
  }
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
  if (!job) return node('article','Listing unavailable. Application retained.','panel');
  const card = node('article','','panel');
  const row = node('div','','row');
  row.append(node('h3',job.title + ' at ' + job.company),
    node('span',job.match_score == null ? 'Unscored' : job.match_score + ' / 100','score'));
  card.append(row);
  const meta = node('p',[job.location || 'Location unknown',sourceLabel(job.source),
    (job.discovered_at || job.date_found || '').slice(0,10)].filter(Boolean).join(' - '));
  card.append(meta);
  if (job.possibly_closed) card.append(node('strong','Possibly closed – missing from board.'));
  if (job.eligible === false) card.append(node('p','Ineligible: graduate degree required or targeted.'));
  appendListingLink(meta,job.url);
  for (const warning of job.url_warnings || []) meta.append(node('span',warning,'error'));
  if (job.recommendation_only) meta.append(' - Recommendation only');
  return card;
}

function appendListingLink(meta,raw) {
  let url;
  try { url = new URL(raw); } catch { return; }
  if (!['http:','https:'].includes(url.protocol) || url.username || url.password) return;
  const link = node('a','Open listing');
  link.href = url.href;
  link.target = '_blank';
  link.rel = 'noopener noreferrer';
  meta.append(' - ',link);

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
  copy.disabled = data.blocked;
  if (data.blocked) copy.textContent = 'Blocked - unsupported claims';
  copy.onclick = async () => {
    if (data.blocked || !confirm('Have you reviewed the warnings and verified every claim against the source facts?')) return;
    try {
      await navigator.clipboard.writeText(data.text);
      copy.textContent = 'Copied';
    } catch { copy.textContent = 'Select text and copy manually'; }
  };
  box.append(node('strong',pretty(data.kind || 'unknown') + ' #' + data.id + ' - ' + data.created_at +
    (data.stale ? ' (stale or unknown version)' : ' (current)')),node('p',provenance(data)),
    node('pre',data.text),copy,node('p','Source facts: ' + data.source_facts.join('; ')),
    node('p','Warnings: ' + ([...data.warnings,...data.flagged_skills].join('; ') || 'None')),
    node('p','Verify every claim before using this draft.'));
  return box;
}

function checkbox(box, text) {
  const label = node('label');
  const input = node('input');
  input.type = 'checkbox';
  label.append(input, ' ' + text);
  box.append(label);
  return input;
}

async function applyOptions(path) {
  const box = node('div');
  box.append(node('h3','Share for this session only'),
    node('p','Leave unchecked to skip. The site can save information immediately. Files and letters may include other personal details.'));
  const choices = new Map();
  for (const key of ['contact','links','education','work_authorization','demographics','resume']) {
    const text = {work_authorization:'Work authorization, sponsorship, relocation and availability',
      demographics:'Use saved demographic answers', resume:'Upload saved resume PDF'};
    choices.set(key,checkbox(box,text[key] || pretty(key)));
  }
  const letter = (await pages(path + '/drafts')).find(d => d.kind === 'cover_letter');
  if (letter) {
    box.append(draft(letter));
    if (!letter.stale && !letter.blocked) choices.set('cover_letter',checkbox(box,'I verified the facts and warnings. Fill draft #' + letter.id + '.'));
  }
  const start = node('button','Review destination');
  const status = node('p');
  start.onclick = () => run(status,async () => {
    const categories = [...choices].filter(([,input]) => input.checked).map(([key]) => key);
    const options = {categories};
    if (categories.includes('cover_letter')) options.reviewed_draft_id = letter.id;
    const info = await api(path + '/apply/preview','POST',options);
    const question = info.known_ats ? 'Open this ATS form?' : 'Trust this domain for this session only?';
    if (!confirm([question, info.scheme + '://' + info.host, 'Registrable domain: ' + info.registrable_domain,
      'Sharing: ' + (categories.map(pretty).join(', ') || 'nothing'),
      'Company from listing: ' + info.company].join('\n'))) return;
    if (info.challenge) options.trust_this_domain = info.challenge;
    showSession(await api(path + '/apply','POST',options));
    box.remove();
    location.hash = 'review';
    $('review').scrollIntoView();
  },start);
  box.append(start,status);
  return box;
}

function revealButton(path, screenshot = false) {
  const box = node('div');
  const button = node('button',screenshot ? 'Reveal sensitive screenshot for 30 seconds' : 'Reveal for 30 seconds');
  button.type = 'button';
  const value = node('div');
  button.onclick = () => {
    button.disabled = true;
    let expired = false;
    const hide = () => {
      expired = true;
      value.replaceChildren();
      button.disabled = false;
      document.removeEventListener('visibilitychange',hide);
      window.removeEventListener('hashchange',hide);
      window.removeEventListener('pagehide',hide);
      clearTimeout(timer);
    };
    const timer = setTimeout(hide,30000);
    document.addEventListener('visibilitychange',hide);
    window.addEventListener('hashchange',hide);
    window.addEventListener('pagehide',hide);
    if (screenshot) {
      const image = node('img');
      image.alt = 'Application after filling. May contain private information.';
      image.src = path;
      value.append(image);
    } else {
      api(path,'POST').then(data => {
        if (!expired && box.isConnected && !document.hidden) value.textContent = data.value;
      }).catch(hide);
    }
  };
  box.append(button,value);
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
  const displayDraft = data => draft(data);
  if (job.recommendation_only) {
    actions.append(node('small','Recommendation only. Open the listing manually.'));
  } else action('Apply',() => applyOptions(path));
  action('Analyze',async () => analysis(await api(path + '/analyze','POST')));
  action('Re-analyze',async () => analysis(await api(path + '/analyze','POST',{force:true})));
  action('Cover letter',async () => displayDraft(await api(path + '/draft','POST',{kind:'cover_letter'})));
  action('Resume bullets',async () => displayDraft(await api(path + '/draft','POST',{kind:'resume_bullets'})));
  action('Analysis & drafts',async () => {
    const [cached,history] = await Promise.all([api(path + '/analysis'),pages(path + '/drafts')]);
    const box = node('div');
    box.append(analysis(cached),node('h3','Prior drafts: ' + history.length),...history.map(displayDraft));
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
  if (!job || record.stage === 'unknown') {
    card.append(node('p','Application #' + record.id + ' – check listing or stage.'));
    return card;
  }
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
    const [jobs,records] = await Promise.all([pages('/internships?include_ineligible=true'),pages('/applications')]);
    listings = jobs.filter(j => j.eligible && !j.possibly_closed);
    for (const record of records) if (!stages.includes(record.stage)) record.stage = 'unknown';
    tracked = new Map(records.map(r => [r.internship_id,r]));
    const index = new Map(jobs.map(j => [j.id,j]));
    const source = $('source'), previous = source.value;
    source.length = 1;
    for (const s of new Set(listings.map(j => j.source))) source.add(new Option(sourceLabel(s),s));
    source.value = previous;
    ready = true;
    render();
    $('stages').replaceChildren();
    for (const s of [...stages,'unknown']) {
      const group = records.filter(r => r.stage === s);
      if (s === 'unknown' && !group.length) continue;
      $('stages').append(node('h3',pretty(s) + ': ' + group.length));
      for (const r of group) $('stages').append(application(index.get(r.internship_id),r));
      if (!group.length) $('stages').append(node('p','No applications in this stage.'));
    }
    await run($('waiting'),async () => {
      const reminders = await pages('/reminders');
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
  if (report.warning) return report.warning;
  const {fetched,accepted,new:added,duplicate,rejected,errors} = report.totals;
  return [added + ' new', fetched + ' checked', accepted + ' accepted',
    duplicate + (duplicate === 1 ? ' duplicate' : ' duplicates'), rejected + ' rejected',
    errors + (errors === 1 ? ' error' : ' errors')].join(', ');
}
let discoveryTimer, checkingDiscovery = false, completedJob;
async function checkDiscovery(start = false) {
  if (checkingDiscovery) return;
  checkingDiscovery = true;
  clearTimeout(discoveryTimer);
  const button = $('run'), report = $('report');
  button.disabled = true;
  if (start) {
    button.textContent = 'Starting search...';
    report.textContent = 'Starting discovery...';
  }
  let running = false;
  try {
    const {job,configured_sources:n,last_run:last} = start
      ? await api('/discover','POST') : await api('/discover/status');
    if (!start) {
      $('last').textContent = n + (n === 1 ? ' public job board' : ' public job boards') +
        (last ? '. Last search on ' + date(last.finished_at) + ': ' + summary(last) : '. No searches yet.');
    }
    if (job.state === 'idle') {
      report.textContent = '';
      return;
    }
    running = job.state === 'running';
    const errors = job.sources.filter(s => s.error)
      .map(s => s.company + ': ' + s.error.replace(/([a-z])([A-Z])/g,'$1 $2'));
    const progress = job.boards_completed + '/' + job.total_boards + ' boards in ' + job.elapsed_seconds + 's';
    const label = running ? (job.current_board ? 'Checking ' + job.current_board : 'Finishing search')
      : job.state === 'failed' ? 'Search failed: ' + job.error : 'Search completed';
    report.textContent = [label,progress,job.totals && summary(job),...errors].filter(Boolean).join('. ');
    if (job.state === 'completed' && completedJob !== job.id) {
      completedJob = job.id;
      if (job.summary.totals.new) {
        for (const id of ['search','source','stage']) $(id).value = '';
        $('sort').value = 'new';
      }
      await refresh();
    }
  } catch (error) {
    report.textContent = (start ? 'Could not start search: ' : 'Could not check search: ') + error.message;
    if (!start) $('last').textContent = 'Search status unavailable. Reload to retry.';
  } finally {
    checkingDiscovery = false;
    button.disabled = running;
    button.textContent = running ? 'Discovering jobs...' : 'Discover jobs';
    if (running) discoveryTimer = setTimeout(checkDiscovery, 1500);
  }
}
$('run').onclick = () => checkDiscovery(true);
window.addEventListener('hashchange', () => {
  if (!$('listings').hidden) checkDiscovery();
});
window.addEventListener('pageshow', event => {
  if (event.persisted) checkDiscovery();
});
$('import').onsubmit = event => {
  event.preventDefault();
  const form = event.target, manual = event.submitter?.value === 'manual';
  const fields = Object.fromEntries([...new FormData(form)].filter(([,v]) => v.trim()));
  run(form.querySelector('[role=status]'),async () => {
    if (manual && !(fields.title && fields.company)) throw new Error('Enter a job title and company name');
    const url = new URL(fields.url);
    if (url.username || url.password) throw new Error('Remove URL credentials');
    if (url.protocol === 'http:' && !manual) throw new Error('Use HTTPS for imports');
    if (url.protocol === 'http:' && !confirm('HTTP is insecure and cannot be used for Apply. Save manually?')) return;
    if (url.search && !confirm('Query parameters can contain access tokens. Remove private values first. Continue with this URL?')) return;
    const data = await api(manual ? '/internships' : '/internships/import','POST',fields);
    form.reset();
    await refresh();
    const saved = data.listing || data;
    if (saved.recommendation_only) return saved.title + ' - Recommendation only. Open the listing manually.';
    return (data.duplicate ? 'Already listed - ' : 'Saved - ') + saved.title +
      ' - ' + ({extracted:'Details imported', failed:'Could not import details',
        not_fetched_hands_off:'Page not fetched'}[data.extraction_status] || 'Added manually');
  },event.submitter);
};
for (const id of ['logout','logout-all']) {
  const button = $(id);
  if (button) button.onclick = async () => {
    if (id === 'logout-all' && !confirm('Sign out on all devices, including this one?')) return;
    try { await api('/' + id,'POST'); location.replace('/login'); }
    catch { button.textContent = 'Sign out failed. Retry'; }
  };
}
async function providerStatus() {
  const data = await api('/llm/status');
  $('rulesOnly').hidden = data.rules_only;
  $('restoreProvider').hidden = !data.rules_only;
  const sharing = data.provider === 'gemini' ? 'Google hosted' : 'Local';
  return provenance(data) + ' - ' + pretty(data.state) + ' - ' + sharing;
}
run($('model'),providerStatus);
for (const [id,enabled] of [['rulesOnly',true],['restoreProvider',false]]) {
  $(id).onclick = () => run($('model'),async () => {
    await api('/llm/rules?enabled=' + enabled,'PUT');
    return providerStatus();
  },$(id));
}
checkDiscovery();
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
    input.oninput = () => { input.dataset.edited = 'true'; };
    if (value) label.append(' (saved)');
    label.append(input);
    const field = node('div');
    field.append(label);
    if (value) field.append(revealButton('/vault/reveal/' + key));
    $('answers').append(field);
  }
  $('saveDemographics').checked = false;
  $('vault').querySelector('.primary').disabled = false;
}
run($('vaultMessage'),async () => vaultState(await api('/vault')));
$('vault').onsubmit = event => {
  event.preventDefault();
  const answers = {save_demographics:$('saveDemographics').checked};
  for (const field of event.target.querySelectorAll('[data-edited]')) answers[field.name] = field.value;
  run($('vaultMessage'),async () => {
    vaultState(await api('/vault','PUT',answers));
    return 'Answers saved.';
  },event.submitter);
};
$('clear').onclick = () => {
  if (confirm('Delete saved answers and resume, discard any open Apply review and close its browser?')) run($('vaultMessage'),async () => {
    reviewGeneration++;
    showSession(null);
    vaultState(await api('/vault','DELETE'));
    showSession(null);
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

let shown = '', timer, reviewGeneration = 0;
function showSession(data) {
  clearTimeout(timer);
  if (!data) { shown = ''; $('session').textContent = 'No active session.'; return; }
  const active = ['filling','ready_for_review'].includes(data.status);
  if (active) timer = setTimeout(checkSession,2500);
  if (shown === data.id + data.status) return;
  shown = data.id + data.status;
  const box = $('session');
  box.replaceChildren(node('h3',data.company + ' - ' + data.title),node('b',pretty(data.status)));
  if (data.message) box.append(node('p',data.message));
  if (data.status === 'failed') {
    const job = listings.find(item => item.id === data.internship_id);
    if (job) appendListingLink(box,job.url);
    else {
      const link = node('a','Return to Listings');
      link.href = '#listings';
      box.append(link);
    }
  }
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
    if (data.captcha && !data.message) box.append(node('p','CAPTCHA detected. Filling stopped. Complete the form manually.','error'));
    box.append(node('p','Review the open browser on the PC or via Remote Desktop. Check every answer and press Submit yourself. Mark applied only after submitting. Both controls close Chromium, as does the 30 minute timeout.'));
    box.append(node('strong','Confirm manually before submission - demographics, work authorization, sponsorship, salary and legal attestations.'));
    control('Mark applied','mark');
  }
  control('Discard session','discard');
  box.append(controls);
  if (data.status !== 'ready_for_review') return;
  box.append(node('h3','Unanswered'),node('pre',data.unanswered.join('\n') || 'None detected. Check for other questions.'));
  box.append(node('h3','Entered'));
  data.entered.forEach((field,index) => {
    box.append(node('p',field.label + ' ****'),revealButton('/apply/' + data.id + '/reveal/' + index));
  });
  if (data.screenshot_available) box.append(revealButton('/apply/' + data.id + '/screenshot',true));
}
async function checkSession() {
  const generation = reviewGeneration;
  try {
    const session = await api('/apply');
    if (generation === reviewGeneration) showSession(session);
  }
  catch {
    showSession(null);
    $('applyMessage').textContent = 'Could not check the browser. Retrying.';
    timer = setTimeout(checkSession,5000);
  }
}
checkSession();
