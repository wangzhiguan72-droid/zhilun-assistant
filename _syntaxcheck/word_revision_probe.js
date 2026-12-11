const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const root = path.resolve(__dirname, '..');
const load = file => fs.readFileSync(path.join(root, file), 'utf8');

async function probe() {
  const nodes = new Map();
  const element = () => ({
    children: [], addEventListener(event, fn) { this[event] = fn; },
    appendChild(node) { this.children.push(node); }, append(node) { this.children.push(node); },
    prepend(...nodes) { this.children.unshift(...nodes); }, replaceChildren() { this.children = []; },
    setAttribute() {}, click() { this.clicked = true; }
  });
  const get = id => {
    if (!nodes.has(id)) nodes.set(id, element());
    return nodes.get(id);
  };
  const document = {getElementById: get, createElement: element};
  const window = {_lastPaperLintMarkdown: ''};
  const calls = [];
  const fetch = async (url, {body}) => {
    assert.equal(url, '/api/format_check');
    calls.push(body);
    return {ok: true, blob: async () => new Blob(), json: async () => body.has('action')
      ? {recheck:[{status:'fixed', location:'第2段', field:'字号', previous_actual:10, actual:[12]}]}
      : {ok:true, findings:[{status:'noncompliant', anchor:{}}]}};
  };
  vm.runInNewContext(load('static/school_rules_ui.js'), {document, window, fetch, URL, FormData, setTimeout() {}});
  const paper = new Blob(['original']);
  paper.name = '初稿.docx';
  await window.SchoolRules.check(paper, {profile:{confirmed:true}, files:[]});
  const [download, revise, input, output] = get('paperLintResult').children[0].children;
  await download.onclick();
  assert.equal(calls[1].get('action'), 'annotate');
  assert.match(output.textContent, /已生成/);
  revise.onclick();
  assert.ok(input.clicked);
  input.files = [new Blob(['revised'])];
  input.onchange();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(calls[2].get('action'), 'recheck');
  assert.equal(await calls[2].get('original').text(), 'original');
  assert.equal(await calls[2].get('paper').text(), 'revised');
  assert.match(output.children[0].textContent, /已修复.*10 → 12/);

  const html = load('templates/index.html');
  const demo = html.match(/\$\('regressionDemo'\)\.addEventListener[\s\S]*?\n  \}\);/)[0];
  vm.runInNewContext(demo, {$:get, fetch:async url => {
    assert.equal(url, '/api/sample_regression_evidence');
    return {ok:true, json:async () => ({sentence:'原句', predictors:['年龄'], outcome:'收入',
      total:5, used:4, r2:0.75, adjusted:0.7})};
  }});
  const panel = get('regressionDemo');
  panel.dataset = {};
  panel.open = true;
  await panel.toggle();
  assert.match(get('regressionDemoResult').textContent, /排除上述列有缺失的 1 行，实际纳入 4 行/);
  assert.match(get('regressionDemoResult').textContent, /0\.7500.*0\.7000/);
}

probe().then(() => console.log('Word revision and regression demo OK')).catch(e => {console.error(e); process.exitCode = 1;});
