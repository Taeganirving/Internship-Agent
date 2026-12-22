// Execute the dashboard's actual renderers with an inert DOM and no network.
const assert = require('node:assert/strict');
const source = require('node:fs').readFileSync(process.argv[2], 'utf8');
const document = new EventTarget(), window = new EventTarget();
document.createElement = tag => ({
  tag, children:[], isConnected:true,
  set innerHTML(_) { throw Error('HTML sink'); },
  setAttribute() {},
  append(...items) { this.children.push(...items); }
});
const payload = '<img src=x onerror="alert(1)"><script>alert(2)</script>';
const renderers = source.slice(0,source.indexOf('async function api(')) +
  source.slice(source.indexOf('function sourceLabel('),source.indexOf('function render('));
const {listing,draft,revealButton} = new Function('document','window','api','setTimeout',
  renderers + 'return {listing,draft,revealButton}')(document,window,async () => ({value:payload}),()=>0);
function all(el) {
  return [el,...el.children.filter(x => typeof x === 'object').flatMap(all)];
}
const card = url => all(listing({title:payload,company:payload,description:payload,
  source:'manual',missing_skills:[],url}));
for (const url of ['javascript:alert(1)','data:text/html,'+payload,'https://user@fixture.invalid/',payload]) {
  const elements = card(url);
  assert.equal(elements.find(e=>e.tag==='h3').textContent,payload+' at '+payload);
  assert.equal(elements.find(e=>e.tag==='pre').textContent,payload);
  assert(!elements.some(e=>e.tag==='a'));
}
const link = card('https://fixture.invalid/?q='+payload).find(e=>e.tag==='a');
assert.equal(link.href,new URL('https://fixture.invalid/?q='+payload).href);
assert.equal(link.rel,'noopener noreferrer');
assert.equal(all(draft({kind:'cover_letter',text:payload,source_facts:[],warnings:[],flagged_skills:[]}))
  .find(e=>e.tag==='pre').textContent,payload);
const [button,value] = revealButton('/fixture').children;
assert.equal(value.textContent,'');
button.onclick();
queueMicrotask(()=>assert.equal(value.textContent,payload));
