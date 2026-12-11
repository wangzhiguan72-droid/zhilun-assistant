// Local report until the reader explicitly requests one DOI from Crossref.
(function () {
  'use strict';
  function node(tag, text) {
    const element = document.createElement(tag);
    element.textContent = text;
    return element;
  }
  function identifiers(text) {
    const matches = text.match(/\b10\.\d{4,9}\/[^\s"'，。；、【】［］\u3400-\u9fff]+/gi) || [];
    return [...new Set(matches.map(value => {
      let doi = value.replace(/[.,;:\]}）]+$/g, '');
      while (doi.endsWith(')') && doi.split(')').length > doi.split('(').length) doi = doi.slice(0, -1);
      return doi.toLowerCase();
    }))];
  }
  const canonical = text => text.normalize('NFKC').toLowerCase().replace(/[^\p{L}\p{N}]/gu, '');
  function compare(entry, doi, record) {
    const title = record.title?.[0] || '';
    const years = [...new Set(['published', 'published-online', 'published-print', 'issued']
      .map(key => record[key]?.['date-parts']?.[0]?.[0]).filter(Number.isInteger))];
    const manuscript = entry.toLowerCase().split(doi).join(' ');
    const titleKey = canonical(title);
    const yearMatch = years.some(y => new RegExp('\\b' + y + '\\b').test(manuscript));
    const lines = ['Crossref 题名：' + (title || '未提供'), '出版年：' + (years.join('、') || '未提供')];
    if (record['container-title']?.[0]) lines.push('来源：' + record['container-title'][0]);
    const titleMatch = titleKey && canonical(manuscript).includes(titleKey);
    lines.push('题名：' + (!titleKey ? '待核验' : titleMatch ? '在稿件条目中找到' : '未匹配，请核对译名或题名差异'));
    lines.push('年份：' + (!years.length ? '待核验' : yearMatch ? '稿件中有相同年份' : '未匹配，请核对出版年'));
    return lines.join('\n');
  }
  window.showDoiChecks = function (host, entries) {
    const panel = document.createElement('details');
    panel.append(node('summary', '参考文献 DOI 核验（可选）'),
      node('p', '点击条目旁的按钮后，仅将该 DOI 发送至 Crossref。可逐条核对题名和出版年。'));
    for (const entry of entries) {
      panel.append(node('p', '[' + entry.num + '] ' + entry.raw));
      const dois = identifiers(entry.raw);
      if (dois.length !== 1) {
        panel.append(node('p', dois.length ? '待核验 · 条目含多个 DOI，请确认对应关系。' : '待核验 · 条目中未识别到 DOI。'));
        continue;
      }
      const doi = dois[0];
      if (/[?#]/.test(doi)) {
        panel.append(node('p', '待核验 · 链接含查询参数或片段，请确认 DOI 的完整边界。'));
        continue;
      }
      const button = node('button', '查询 ' + doi);
      button.type = 'button';
      const output = node('div', '');
      output.style.whiteSpace = 'pre-wrap';
      output.setAttribute('aria-live', 'polite');
      panel.append(button, output);
      button.onclick = async () => {
        button.disabled = true;
        output.textContent = '查询中…';
        const controller = new AbortController();
        const timeout = setTimeout(() => controller.abort(), 10000);
        try {
          const response = await fetch('https://api.crossref.org/works/' + encodeURIComponent(doi), {
            credentials:'omit', referrerPolicy:'no-referrer', redirect:'error', signal:controller.signal
          });
          if (response.status === 404) {
            output.textContent = '待核验 · Crossref 未收录此 DOI 或标识有误。';
            return;
          }
          if (!response.ok) throw new Error();
          const {message} = await response.json();
          if (message?.DOI?.toLowerCase() !== doi) throw new Error();
          output.textContent = compare(entry.raw, doi, message);
        } catch {
          output.textContent = '待核验 · 查询未完成，可稍后重试。';
          button.disabled = false;
        } finally { clearTimeout(timeout); }
      };
    }
    host.append(panel);
  };
})();
