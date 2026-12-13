const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const root = path.resolve(__dirname, '..');
const js = fs.readFileSync(path.join(root, 'static/desktop_ui.js'), 'utf8');
const css = fs.readFileSync(path.join(root, 'static/desktop_ui.css'), 'utf8');
assert.match(css, /html\[data-desktop\]/);
assert.match(css, /@media \(max-width: 980px\)/);
assert.match(js, /window\.zlDesktopCommand = command/);

const calls = [];
const classList = () => ({toggle(name, state) { calls.push(['class', name, state]); },
  add() {}, remove() {}});
const originalTabs = ['analyze', 'check', 'copilot'].map(key => ({
  dataset: {tab: key}, classList: classList(),
  click() { active = key; calls.push(['tab', key]); }
}));
let active = 'analyze';
const navButtons = originalTabs.map(tab => ({
  dataset: {desktopTab: tab.dataset.tab}, classList: classList(),
  setAttribute(name, value) { calls.push(['aria', tab.dataset.tab, name, value]); },
  removeAttribute(name) { calls.push(['aria-remove', tab.dataset.tab, name]); }
}));
const nav = {className: '', innerHTML: '', attributes: {},
  setAttribute(name, value) { this.attributes[name] = value; },
  addEventListener(name, callback) { this[name] = callback; },
  querySelectorAll() { return navButtons; }};
const heading = {textContent: 'old'};
const intro = {textContent: 'old'};
const dropIcon = {textContent: 'old'};
const triageTitle = {textContent: 'old'};
const landing = {items: ['triage', 'drop'],
  querySelector(selector) { return selector === 'h1' ? heading : selector === '.sub' ? intro : null; },
  insertBefore(item, before) { calls.push(['reorder', item, before]); }};
const drop = {querySelector: selector => selector === '.icon' ? dropIcon : null,
  after(item) { calls.push(['after', item]); }};
const cards = ['lint', 'data', 'analyze'].map(key => ({
  dataset: {triage: key}, firstChild: {nodeType: 3, nodeValue: 'old'}
}));
const triage = {querySelector: selector => selector === '.triage-title' ? triageTitle : null,
  querySelectorAll: selector => selector === '.triage-card' ? cards : []};
const header = {prepend(item) { calls.push(['header', item]); }};
const created = [];
const createElement = tag => {
  if (tag === 'aside') return nav;
  const element = {tag, textContent: '', className: '', attributes: {},
    setAttribute(name, value) { this.attributes[name] = value; },
    append(...items) { this.children = items; }};
  created.push(element);
  return element;
};
const inputs = Object.fromEntries(['fileInput','paperLintInput','cplFile'].map(id => [id, {
  click() { calls.push(['file', id]); }
}]));
const events = {};
const doc = {
  documentElement: {hasAttribute: name => name === 'data-desktop', dataset: {}},
  body: {prepend(node) { assert.equal(node, nav); }},
  createElement,
  getElementById: id => id === 'tabbar' ? {addEventListener() {}} :
    id === 'landing' ? landing : id === 'drop' ? drop : id === 'triageBox' ? triage : inputs[id],
  querySelector: selector => {
    if (selector === 'header.site') return header;
    if (selector === '#tabbar .tab.active') return originalTabs.find(tab => tab.dataset.tab === active);
    if (selector === 'main') return {scrollIntoView() {}};
    return originalTabs.find(tab => selector.includes('data-tab="' + tab.dataset.tab + '"'));
  },
  addEventListener(name, handler) { events[name] = handler; }
};
const window = {openHelp() { calls.push(['help']); }};
vm.runInNewContext(js, {document:doc, window, queueMicrotask:callback => callback()});
assert.equal(nav.attributes['aria-label'], '工作区导航');
assert.match(nav.innerHTML, /数据分析/);
assert.match(nav.innerHTML, /<svg/);
assert.equal(heading.textContent, '开始处理研究资料');
assert.equal(intro.textContent, '导入数据后，可先检查质量，再选择统计分析。');
assert.equal(dropIcon.textContent, '导入');
assert.equal(triageTitle.textContent, '选择你的任务');
assert.deepEqual(cards.map(card => card.firstChild.nodeValue),
  ['检查论文格式', '检查数据质量', '开始统计分析']);
const details = created.find(item => item.tag === 'details');
assert.deepEqual(details.children[1], triage);
assert.equal(details.children[0].textContent, '其他起点与 AI 设置');
const pageTitle = created.find(item => item.tag === 'strong');
assert.equal(pageTitle.textContent, '数据分析');
assert.equal(doc.documentElement.dataset.desktopWorkspace, 'analyze');
assert.equal(window.zlDesktopCommand('open'), true);
assert.deepEqual(calls.at(-1), ['file', 'fileInput']);
assert.equal(window.zlDesktopCommand('paper'), true);
assert.equal(doc.documentElement.dataset.desktopWorkspace, 'check');
assert.equal(pageTitle.textContent, '论文核查');
window.zlDesktopCommand('open');
assert.deepEqual(calls.at(-1), ['file', 'paperLintInput']);
window.zlDesktopCommand('copilot');
window.zlDesktopCommand('open');
assert.deepEqual(calls.at(-1), ['file', 'cplFile']);
window.zlDesktopCommand('help');
assert.deepEqual(calls.at(-1), ['help']);
assert.equal(window.zlDesktopCommand('unknown'), false);
const sidebarPaper = navButtons[1];
sidebarPaper.closest = () => sidebarPaper;
nav.click({target:sidebarPaper});
assert.equal(doc.documentElement.dataset.desktopWorkspace, 'check');
events.keydown({key:'F1', preventDefault() {}, ctrlKey:false});
assert.deepEqual(calls.at(-1), ['help']);
events.keydown({key:'o', preventDefault() {}, ctrlKey:true, altKey:false, shiftKey:false});
assert.deepEqual(calls.at(-1), ['file', 'paperLintInput']);
console.log('Desktop navigation and native command bridge OK');
