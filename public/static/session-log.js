// This tab only. Apply the same allowlist to callers and restored browser state.
(() => {
  const key = 'titan.sessionLog.v1';
  const limit = 500;
  const labels = {
    slide: 'スライド選択', roi: '範囲指定', analyze: '核候補の解析', chat: 'チャット',
    export: '出力', reference: '参照核', knowledge: '免疫細胞ナレッジベース', rna: 'RNA 解析',
    simulation: '浸潤モデル', research: '文献調査', literature: '文献検索',
    translation: '翻訳', colab: 'Colab'
  };
  const counters = {
    reference: '参照核', candidates: '候補核', inflammatory: '炎症性核',
    matched: '一致', total: '総数', count: '件数', seed: '乱数シード', regions: '解析区画数'
  };
  const enums = {
    engine: ['local', 'auto', 'offline', 'strata', 'ollama', 'webui', 'cpu', 'gpu'],
    mode: ['roi', 'tumor', 'demo', 'reference', 'bulk', 'h5ad', 'deconvolved',
           'activation', 'knockdown', 'overexpression', 'deletion', 'nnls', 'bayesprism'],
    format: ['docx', 'xlsx', 'csv', 'pptx', 'pdf', 'svg', 'zip', 'mp3', 'mp4', 'json', 'ipynb']
  };
  const measures = {area_mm2: '解析面積（mm²）', density: '候補密度（個/mm²）'};
  const columns = ['time', 'event', 'slide', 'roi', ...Object.keys(counters), ...Object.keys(measures), 'sampled', ...Object.keys(enums)];
  const uint = n => Number.isInteger(n) && n >= 0 && n <= 0xffffffff;
  function clean(event, data, time) {
    if (typeof event !== 'string' || !Object.hasOwn(labels, event)) return null;
    if (typeof time !== 'string' || !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$/.test(time) ||
        !Number.isFinite(Date.parse(time))) return null;
    const row = {time, event};
    for (const field of ['slide', ...Object.keys(counters)]) {
      if (uint(data[field])) row[field] = data[field];
      if (field === 'slide' && Number.isSafeInteger(data.slide) && data.slide >= 0) row.slide = data.slide;
    }
    for (const field of Object.keys(measures)) {
      if (typeof data[field] === 'number' && data[field] >= 0 && data[field] <= 1e12) row[field] = data[field];
    }
    if (typeof data.sampled === 'boolean') row.sampled = data.sampled;
    const roi = data.roi;
    if (Array.isArray(roi) && roi.length === 4 && Array.from(roi).every(uint) && roi[2] && roi[3]) {
      row.roi = Array.from(roi);
    }
    for (const [field, allowed] of Object.entries(enums)) {
      if (allowed.includes(data[field])) row[field] = data[field];
    }
    return row;
  }

  let memoryOnly = false;
  let rows = [];
  function restore() {
    if (memoryOnly) return;
    try {
      const saved = JSON.parse(sessionStorage.getItem(key) || '[]');
      rows = Array.isArray(saved) ? saved.slice(-limit)
        .map(r => clean(r?.event, r, r?.time)).filter(Boolean) : [];
    } catch {
      memoryOnly = true;
    }
  }
  function save() {
    try {
      if (rows.length) sessionStorage.setItem(key, JSON.stringify(rows));
      else sessionStorage.removeItem(key);
      memoryOnly = false;
    } catch {
      memoryOnly = true;
    }
  }
  restore();
  let dialog;
  window.titanReportSession = () => ({events: rows.map(row => clean(row.event, row, row.time))});
  window.titanLogScope = scope => {
    try {
      const previous = sessionStorage.getItem(key + '.scope');
      if (previous !== scope) {
        rows = [];
        sessionStorage.setItem(key + '.scope', scope);
        save();
      }
    } catch { memoryOnly = true; }
  };
  document.getElementById('logout')?.addEventListener('click', () => {
    if (document.getElementById('logout').hidden) return;
    rows = [];
    save();
    try { sessionStorage.removeItem(key + '.scope'); } catch { /* No storage available. */ }
  });
  window.titanLog = (event, details = {}) => {
    const row = clean(event, details ?? {}, new Date().toISOString());
    if (!row) return;
    rows.push(row);
    if (rows.length > limit) rows.shift();
    save();
    if (dialog?.open) render();
  };
  window.addEventListener('pageshow', e => {
    if (e.persisted) {
      restore();
      if (dialog?.open) render();
    }
  });

  function download(format) {
    const csv = format === 'csv';
    // Values can only be timestamps, fixed tokens, integers or four integers.
    const content = csv
      ? '\uFEFF' + [columns.join(','), ...rows.map(r => columns.map(k => {
          const value = r[k];
          return Array.isArray(value) ? value.join(' ') : value ?? '';
        }).join(','))].join('\r\n') + '\r\n'
      : JSON.stringify(rows, null, 2);
    const link = document.createElement('a');
    link.href = URL.createObjectURL(new Blob([content], {
      type: csv ? 'text/csv;charset=utf-8' : 'application/json'
    }));
    link.download = 'titan-session-' + new Date().toISOString().slice(0, 10) + '.' + format;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  }

  function render() {
    dialog.querySelector('[role=status]').textContent = (memoryOnly
      ? 'ブラウザ保存を利用できません。このページ内だけに記録します。'
      : 'このタブの最新 ' + limit + ' 件までを保持します。') + ' 現在 ' + rows.length + ' 件';
    const body = dialog.querySelector('tbody');
    body.replaceChildren();
    const clock = new Intl.DateTimeFormat('ja-JP', {dateStyle: 'short', timeStyle: 'medium'});
    for (const row of [...rows].reverse()) {
      const tr = body.insertRow();
      const metrics = Object.entries({...counters,...measures}).filter(([k]) => k in row)
        .map(([k, label]) => label + ' ' + row[k]);
      const context = [row.mode, row.engine, row.format].filter(Boolean);
      for (const value of [clock.format(new Date(row.time)), labels[row.event], row.slide,
                           row.roi?.join(', '), metrics.join(' · '), context.join(' · ')]) {
        tr.insertCell().textContent = value === 0 ? '0' : value || '—';
      }
    }
    dialog.querySelector('table').hidden = !rows.length;
    dialog.querySelector('.log-empty').hidden = !!rows.length;
    for (const button of dialog.querySelectorAll('.log-actions button')) button.disabled = !rows.length;
  }

  function bind() {
    const trigger = document.getElementById('sessionLogButton');
    if (!trigger) return;
    trigger.setAttribute('aria-haspopup', 'dialog');
    dialog = document.createElement('dialog');
    dialog.id = 'sessionLogDialog';
    dialog.setAttribute('aria-labelledby', 'sessionLogHeading');
    dialog.innerHTML = `
      <div class="log-title"><h2 id="sessionLogHeading">解析履歴</h2>
        <button type="button" class="log-close">閉じる</button></div>
      <p role="status"></p>
      <p>画像・ファイル名・会話・検索語・遺伝子名は記録しません。表示時刻は端末の現地時間、保存時刻は UTC です。</p>
      <div class="log-scroll" tabindex="0" aria-label="解析履歴の一覧">
        <p class="log-empty">まだ記録はありません。</p>
        <table><thead><tr><th>日時</th><th>操作</th><th>スライド番号</th>
          <th>ROI（x, y, 幅, 高さ）</th><th>集計・設定</th><th>方式・形式</th>
        </tr></thead><tbody></tbody></table>
      </div>
      <div class="log-actions">
        <button type="button" class="log-csv">CSV を保存</button>
        <button type="button" class="log-json">JSON を保存</button>
        <button type="button" class="log-clear">履歴をクリア</button>
      </div>`;
    document.body.append(dialog);
    trigger.addEventListener('click', e => {
      e.preventDefault();
      render();
      dialog.showModal();
    });
    dialog.querySelector('.log-close').onclick = () => dialog.close();
    dialog.querySelector('.log-csv').onclick = () => download('csv');
    dialog.querySelector('.log-json').onclick = () => download('json');
    dialog.querySelector('.log-clear').onclick = () => {
      if (!window.confirm('このタブの解析履歴をすべて削除しますか？ 保存済みのファイルは残ります。')) return;
      rows = [];
      save();
      render();
    };
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', bind);
  else bind();
})();
