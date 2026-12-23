const research = (() => {
  const el = id => document.getElementById('research'+id);
  const isRNA = !el('Gene');
  const input = el('Gene') || document.getElementById('query');
  const gene = () => input.value.trim();
  const cell = () => el('Cell').value;
  let context = {}, active = null, markdown = '';

  function reset() {
    active?.abort();
    active = null;
    markdown = '';
    el('Save').hidden = el('Progress').hidden = true;
    el('Report').replaceChildren();
    el('Status').textContent = '';
    const value = gene();
    const valid = /^[A-Za-z0-9][A-Za-z0-9.-]{0,31}$/.test(value);
    el('Context').textContent = isRNA
      ? (context.rna ? '現在の RNA 解析結果を参照します。' : 'RNA 解析結果なし。文献のみ調査します。')
      : context.sid == null ? 'スライドを選択してください。'
      : context.analysis_id ? 'スライド指標と候補探索の結果を参照します。' : 'スライド指標を参照します。';
    el('Queries').textContent = valid
      ? ['tumor immunity','expression cancer','immunotherapy resistance']
        .map(term => value+' '+cell()+' cell '+term).join('\n')
      : (isRNA ? '上の検索欄に' : '')+'遺伝子名を一つ入力してください。';
    el('Start').disabled = !valid || (!isRNA && context.sid == null);
  }
  function link(source, label) {
    try {
      const url = new URL(source.url);
      if (url.protocol !== 'https:' && url.protocol !== 'http:') return label;
      const a = document.createElement('a');
      a.textContent = label;
      a.title = source.title || label;
      a.href = url.href;
      a.target = '_blank';
      a.rel = 'noopener noreferrer';
      a.referrerPolicy = 'no-referrer';
      return a;
    } catch {
      return label;
    }
  }
  function display({report,sources}) {
    const output = el('Report');
    if (!report?.trim() || !Array.isArray(sources)) throw new Error('レポートを取得できませんでした。');
    const fragment = document.createDocumentFragment();
    for (const line of report.split('\n')) {
      const heading = line.match(/^#{1,6}\s+(.*)/);
      const row = document.createElement(heading ? 'h3' : 'div');
      const content = (heading ? heading[1] : line).replace(
        /\[([^\]\n]+)\]\((https?:\/\/[^)\s]+)\)/g, (raw,label,url) => {
          const i = sources.findIndex(s => s.url === url ||
            s.url?.replaceAll('(', '%28').replaceAll(')', '%29') === url);
          if (i < 0) return raw;
          return (/^\d+$/.test(label) ? '' : label+' ')+'['+(i+1)+']';
        });
      for (const part of content.split(/(\[\d+\])/)) {
        const match = part.match(/^\[(\d+)\]$/);
        const source = match && sources[Number(match[1])-1];
        row.append(source ? link(source,part) : part);
      }
      fragment.append(row);
    }
    if (sources.length) {
      fragment.append('\nReferences\n');
      sources.forEach((source,index) => {
        fragment.append(link(source,'['+(index+1)+'] '+source.title),'\n');
      });
    }
    output.replaceChildren(fragment);
    output.scrollTop = 0;
    markdown = report;
    el('Save').hidden = false;
  }
  el('Start').onclick = async () => {
    if (active || el('Start').disabled) return;
    reset();
    if (el('Start').disabled) return;
    const task = active = new AbortController();
    el('Start').disabled = true;
    el('Progress').hidden = false;
    el('Status').textContent = '文献検索と英語レポートの作成中…';
    try {
      const response = await fetch('/api/deep-research',{
        method:'POST',headers:{'Content-Type':'application/json'},signal:task.signal,
        body:JSON.stringify({...context,gene:gene(),cell:cell(),model:el('Model').value.trim() || undefined})
      });
      const data = await response.json().catch(() => null);
      if (active !== task) return;
      if (!response.ok || !data || data.error) throw new Error(data?.error || '調査に失敗しました。');
      display(data);
      window.titanLog?.('research',{count:data.sources.length});
      el('Status').textContent = '作成完了 ・ 参照文献 '+data.sources.length+' 件';
    } catch (error) {
      if (active === task) el('Status').textContent = error.message;
    } finally {
      if (active === task) {
        active = null;
        el('Progress').hidden = true;
        el('Start').disabled = false;
      }
    }
  };
  el('Save').onclick = () => {
    if (!markdown) return;
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([markdown],{type:'text/markdown;charset=utf-8'}));
    a.download = 'deep-research.md';
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href),60000);
  };
  el('Model').oninput = el('Cell').onchange = reset;
  if (!isRNA) input.oninput = reset;
  reset();
  return {
    reset,
    setRNA(data) {
      context = {};
      if (data) {
        const {groups,...rna} = data;
        context = {rna};
      }
      reset();
    },
    setSlide(sid,analysis_id) {
      if (context.sid === sid && context.analysis_id === analysis_id) return;
      context = {sid,analysis_id};
      reset();
    }
  };
})();
