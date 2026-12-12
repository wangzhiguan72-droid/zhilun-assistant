const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

async function probe() {
  const calls = [];
  let response;
  const createElement = tag => ({tag, style:{}, children:[], setAttribute() {},
    append(...children) { this.children.push(...children); }});
  const window = {};
  const fetch = async (url, options) => { calls.push([url, options]); return response; };
  const root = path.resolve(__dirname, '..');
  const html = fs.readFileSync(path.join(root, 'templates/index.html'), 'utf8');
  assert.ok(html.includes('/static/doi_checks.js') && html.includes("showDoiChecks($('paperLintResult'), d.reference_entries)"));
  vm.runInNewContext(fs.readFileSync(path.join(root, 'static/doi_checks.js'), 'utf8'),
    {window, document:{createElement}, fetch, AbortController, setTimeout, clearTimeout});
  const host = createElement('div');
  window.showDoiChecks(host, [
    {num:1, raw:'Smith J. Test title. Journal of Tests, 2020. (DOI:10.1234/Ab(1999)).'},
    {num:8, raw:'Wang. Other title. 2022. https://doi.org/10.1234/ab(1999)'},
    {num:9, raw:'10.5555/one and 10.5555/two'},
    {num:2, raw:'学位论文，无标识。'}
  ]);
  const children = host.children[0].children;
  assert.equal(calls.length, 0);
  assert.match(children[0].textContent, /1 组重复 DOI/);
  assert.match(children[2].textContent, /\[1\].*\[8\]/);
  assert.equal(children.filter(n => n.tag === 'button').length, 2);
  const button = children.find(n => n.tag === 'button');
  const output = children.find(n => n.tag === 'div');
  assert.match(children.at(-1).textContent, /待核验/);
  response = {status:429, ok:false};
  await button.onclick();
  assert.equal(calls[0][0], 'https://api.crossref.org/works/10.1234%2Fab(1999)');
  assert.equal(calls[0][1].credentials, 'omit');
  assert.equal(calls[0][1].referrerPolicy, 'no-referrer');
  assert.equal(button.disabled, false);
  response = {ok:true, json:async () => ({message:{DOI:'10.1234/ab(1999)', title:['Test title'],
    author:[{family:'Smith'}], 'container-title':['Journal of Tests'],
    'published-print':{'date-parts':[[1999]]}}})};
  await button.onclick();
  assert.match(output.textContent, /题名：在稿件条目中找到/);
  assert.match(output.textContent, /年份：未匹配/);
  assert.match(output.textContent, /首位作者姓氏：Smith.*条目开头/);
  assert.match(output.textContent, /来源：Journal of Tests.*找到/);
  await children.filter(n => n.tag === 'button')[1].onclick();
  const other = children.filter(n => n.tag === 'div')[1];
  assert.match(other.textContent, /首位作者姓氏：Smith.*请核对/);
  assert.match(other.textContent, /来源：Journal of Tests.*请核对/);
  response = {ok:true, json:async () => ({message:{DOI:'10.1234/ab(1999)'}})};
  await button.onclick();
  assert.match(output.textContent, /首位作者姓氏：待核验/);
  assert.match(output.textContent, /来源：待核验/);
  response = {status:404, ok:false};
  await button.onclick();
  assert.match(output.textContent, /待核验.*Crossref/);
}
probe().then(() => console.log('DOI opt-in and comparison OK')).catch(error => {console.error(error); process.exitCode = 1;});
