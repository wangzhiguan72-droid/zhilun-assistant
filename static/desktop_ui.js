/* Desktop window navigation. The existing tabs remain the source of truth. */
(() => {
  'use strict';
  if (!document.documentElement.hasAttribute('data-desktop')) return;

  const icon = {
    data: '<rect x="3" y="3" width="18" height="18" rx="3"/><path d="M7 15l3-3 2 2 4-5 2 2"/><path d="M7 18h10"/>',
    paper: '<path d="M6 2h9l4 4v15H6a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2z"/><path d="M14 2v5h5M8 12h8M8 16h8"/>',
    copilot: '<path d="M12 3l2.5 6.5L21 12l-6.5 2.5L12 21l-2.5-6.5L3 12l6.5-2.5L12 3z"/>',
    open: '<path d="M3 8V5a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><path d="M8 13h8m-4-4v8"/>',
    help: '<circle cx="12" cy="12" r="9"/><path d="M9.5 9a2.5 2.5 0 0 1 5 0c0 2-2.5 2-2.5 4m0 3h.01"/>'
  };
  const svg = name => '<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">' + icon[name] + '</svg>';
  const tabs = [
    {key: 'analyze', label: '数据分析', icon: 'data', hint: '数据体检与统计复算'},
    {key: 'check', label: '论文核查', icon: 'paper', hint: '格式、引用与内容'},
    {key: 'copilot', label: '论文副驾驶', icon: 'copilot', hint: '从研究到答辩'}
  ];
  const nav = document.createElement('aside');
  nav.className = 'desktop-nav';
  nav.setAttribute('aria-label', '工作区导航');
  nav.innerHTML = '<div class="desktop-nav-brand"><span class="desktop-brand-mark">智</span><span><strong>智论助手</strong><small>学术工作台</small></span></div>' +
    '<div class="desktop-nav-label">工作空间</div>' +
    tabs.map(t => '<button type="button" class="desktop-nav-item" data-desktop-tab="' + t.key + '" aria-label="' + t.label + '"><span class="desktop-nav-icon">' + svg(t.icon) + '</span><span class="desktop-nav-copy"><strong>' + t.label + '</strong><small>' + t.hint + '</small></span></button>').join('') +
    '<div class="desktop-nav-spacer"></div><div class="desktop-nav-label">快捷操作</div>' +
    '<button type="button" class="desktop-nav-item desktop-nav-action" data-desktop-action="open">' + svg('open') + '<span>打开文件</span><kbd>Ctrl O</kbd></button>' +
    '<button type="button" class="desktop-nav-item desktop-nav-action" data-desktop-action="help">' + svg('help') + '<span>使用指南</span><kbd>F1</kbd></button>' +
    '<div class="desktop-nav-foot">核心计算在本机完成</div>';
  document.body.prepend(nav);

  // The existing upload and analysis controls keep their handlers. Reorder only
  // the introductory elements in the desktop window.
  const landing = document.getElementById('landing');
  if (landing) {
    const heading = landing.querySelector('h1');
    const intro = landing.querySelector('.sub');
    const drop = document.getElementById('drop');
    const triage = document.getElementById('triageBox');
    if (heading) heading.textContent = '开始处理研究资料';
    if (intro) intro.textContent = '导入数据后，可先检查质量，再选择统计分析。';
    if (drop && triage) {
      landing.insertBefore(drop, triage);
      const more = document.createElement('details');
      more.className = 'desktop-more';
      const summary = document.createElement('summary');
      summary.textContent = '其他起点与 AI 设置';
      more.append(summary, triage);
      drop.after(more);
    }
    const hint = drop?.querySelector('.icon');
    if (hint) hint.textContent = '导入';
    const title = triage?.querySelector('.triage-title');
    if (title) title.textContent = '选择你的任务';
    const taskLabels = {lint: '检查论文格式', data: '检查数据质量', analyze: '开始统计分析'};
    triage?.querySelectorAll('.triage-card').forEach(card => {
      if (card.firstChild?.nodeType === 3 && taskLabels[card.dataset.triage]) {
        card.firstChild.nodeValue = taskLabels[card.dataset.triage];
      }
    });
  }

  const header = document.querySelector('header.site');
  const pageTitle = header && document.createElement('strong');
  if (pageTitle) {
    pageTitle.className = 'desktop-page-title';
    pageTitle.setAttribute('aria-live', 'polite');
    header.prepend(pageTitle);
  }

  const activeTab = () => document.querySelector('#tabbar .tab.active')?.dataset.tab || 'analyze';
  function sync() {
    const current = activeTab();
    nav.querySelectorAll('[data-desktop-tab]').forEach(button => {
      const active = button.dataset.desktopTab === current;
      button.classList.toggle('active', active);
      if (active) button.setAttribute('aria-current', 'page');
      else button.removeAttribute('aria-current');
    });
    document.documentElement.dataset.desktopWorkspace = current;
    if (pageTitle) pageTitle.textContent = tabs.find(tab => tab.key === current)?.label || '工作区';
  }
  function activate(key) {
    const original = document.querySelector('#tabbar .tab[data-tab="' + key + '"]');
    if (!original) return false;
    original.click();
    sync();
    window.scrollTo?.({top: 0, behavior: 'instant'});
    return true;
  }
  function open() {
    const key = activeTab();
    const id = key === 'check' ? 'paperLintInput' : key === 'copilot' ? 'cplFile' : 'fileInput';
    const input = document.getElementById(id);
    if (!input) return false;
    input.click();
    return true;
  }
  function command(name) {
    if (name === 'open') return open();
    if (name === 'help') {
      if (typeof window.openHelp === 'function') window.openHelp();
      else document.getElementById('zlHelp')?.classList.add('on');
      return true;
    }
    if (name === 'data') return activate('analyze');
    if (name === 'paper') return activate('check');
    if (name === 'copilot') return activate('copilot');
    return false;
  }
  window.zlDesktopCommand = command;
  nav.addEventListener('click', event => {
    const button = event.target.closest('button');
    if (!button) return;
    if (button.dataset.desktopTab) activate(button.dataset.desktopTab);
    else if (button.dataset.desktopAction) command(button.dataset.desktopAction);
  });
  document.getElementById('tabbar')?.addEventListener('click', () => queueMicrotask(sync));
  document.addEventListener('keydown', event => {
    if (event.key === 'F1') { event.preventDefault(); command('help'); }
    if (event.ctrlKey && !event.altKey && !event.shiftKey && event.key.toLowerCase() === 'o') {
      event.preventDefault(); command('open');
    }
  });
  sync();
})();
