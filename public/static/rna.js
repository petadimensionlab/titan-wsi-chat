const $ = id => document.getElementById(id);
const local = ['localhost','127.0.0.1','[::1]'].includes(location.hostname);
const hints = {
  h5ad:'X に生カウント、obs.cell_type に細胞種を指定します。',
  deconvolved:'行は遺伝子、列は細胞種。対数変換前の線形値を指定します。',
  bulk:'行は遺伝子、列はサンプル。生カウントを指定します。'
};
function toggle(row,input,shown) {
  $(row).hidden = $(input).disabled = !shown;
}
function configure() {
  const source = $('source').value, bulk = source === 'bulk';
  const prism = bulk && $('method').value === 'bayesprism';
  const canPredict = !bulk || prism;
  const mode = canPredict ? $('mode').value : '';
  const activation = mode === 'activation', knockdown = mode === 'knockdown';
  $('hint').textContent = hints[source];
  $('file').accept = source === 'h5ad' ? '.h5ad' : '.csv';
  $('groupLabel').textContent = bulk ? 'サンプル' : '細胞種';
  toggle('methodRow','method',bulk);
  toggle('refRow','reference',bulk);
  $('reference').required = bulk;
  toggle('typeRow','cell_type',prism);
  toggle('perturb','mode',canPredict);
  toggle('geneRow','gene',!!mode);
  $('colab').hidden = !(activation || knockdown);
  toggle('panelRow','panel',activation || knockdown);
  toggle('foldRow','fold',mode === 'overexpression');
  toggle('datasetRow','dataset',activation || knockdown);
  for (const opt of $('dataset').options) opt.hidden = (opt.value === 'norman') !== activation;
  if (activation) $('dataset').value = 'norman';
  if (knockdown && $('dataset').value === 'norman') $('dataset').value = 'jurkat';
  $('modeHint').textContent = !mode ? '' : activation || knockdown
    ? '学習に使われた細胞と入力の細胞種が異なる場合、予測には特に注意してください。'
    : 'モデルを使わず対象遺伝子だけを変更します。他の遺伝子への影響は計算しません。';
}
configure();
$('rnaForm').oninput = event => {
  const id = event.target.id;
  if (id === 'colabConsent' || id === 'gpu') return;
  clearColab();
  if (id === 'source') $('file').value = $('reference').value = '';
  if (['source','file','reference'].includes(id)) {
    $('group').value = $('cell_type').value = '';
    $('groups').replaceChildren();
  }
  configure();
  research.setRNA(null);
  $('feedback').textContent = '';
  $('result').textContent = '設定を変更しました。再度実行してください。';
};
async function request(path,options) {
  const res = await fetch(path,options);
  const data = await res.json().catch(() => null);
  if (!res.ok || !data || data.error) throw new Error(data?.error ||
    (res.status === 413 ? 'ファイルが大きすぎます。' : '解析サーバーを確認してください。'));
  return data;
}
let allowed = false;
async function checkStatus() {
  const status = await request('/api/rna/status');
  allowed = local && status.local === true;
  $('inputs').disabled = !allowed;
  $('status').textContent = !allowed ? 'アップロードは localhost からのみ可能です'
    : status.ready ? 'CellGemma 利用可能' : 'CellGemma 未準備 • 集計・仮定計算は利用可能';
}
checkStatus().catch(err => { $('status').textContent = err.message; });

function append(parent,tag,label,cls='') {
  const el = document.createElement(tag);
  el.className = cls;
  el.textContent = label;
  parent.append(el);
  return el;
}
const fmt = n => Number(n).toLocaleString('ja-JP',{maximumSignificantDigits:5});
const result = $('result');
function marker(row,gene) {
  const b = append(row,'button',gene);
  b.type = 'button';
  b.onclick = () => {
    $('query').value = gene;
    previewSearch();
    $('query').focus();
  };
}
function metrics(title,items,ratio=false) {
  append(result,'h3',title);
  if (!items?.length) {
    append(result,'small','該当する項目はありません。');
    return;
  }
  const max = ratio ? 1 : items.reduce((m,r) => Math.max(m,Math.abs(r.lfc)),0) || 1;
  for (const {gene,lfc} of items) {
    const row = append(result,'div','','entry metric'+(lfc<0?' negative':''));
    if (ratio) append(row,'span',gene);
    else marker(row,gene);
    const bar = append(row,'progress','');
    bar.max = max;
    bar.value = Math.abs(lfc);
    bar.setAttribute('aria-hidden','true');
    append(row,'span',ratio ? fmt(lfc*100)+'%' : (lfc>0?'+':'')+fmt(lfc));
  }
}
function render(data) {
  research.setRNA(data);
  $('groups').replaceChildren(...data.groups.map(g => new Option(g,g)));
  result.replaceChildren();
  append(result,'strong',[data.group,data.cell_type,data.genes ? data.genes+' 遺伝子' : '',
    data.source === 'h5ad' ? data.n+' 細胞' : ''].filter(Boolean).join(' · '));
  if (data.fractions) {
    const nnls = $('method').value === 'nnls';
    metrics(nnls ? '推定 RNA 寄与率' : 'BayesPrism 推定比率',
      Object.entries(data.fractions).map(([gene,lfc])=>({gene,lfc})),true);
    if (nnls) append(result,'small','RNA の寄与率から細胞数の割合は確定できません。');
  }
  if (data.scenario) {
    const {gene,before,after} = data.scenario;
    append(result,'h3','仮定計算（log1p CP10K）');
    marker(result,gene);
    append(result,'p',fmt(before)+' → '+fmt(after)+'　対象遺伝子だけを変更しました。');
  }
  const predicted = data.prediction;
  if (predicted) {
    append(result,'h3','CellGemma の予測');
    if (predicted.warning) append(result,'p',predicted.warning);
    if (predicted.note) append(result,'small',predicted.note);
    append(result,'small','LFC の正の値は増加、負の値は減少を表します。棒は各一覧の最大変化に対する大きさです。');
    if (predicted.panel?.length) metrics('指定した遺伝子（LFC）',predicted.panel);
    metrics('発現変化（LFC）',predicted.changes);
  }
  result.scrollTop = 0;
}
$('rnaForm').onsubmit = async event => {
  event.preventDefault();
  if (!allowed || $('inputs').disabled) return;
  clearColab();
  const body = new FormData(event.currentTarget);
  if (!body.get('mode')) body.delete('mode');
  $('inputs').disabled = true;
  $('feedback').textContent = '';
  research.setRNA(null);
  result.textContent = '解析中…';
  try {
    const data = await request('/api/rna',{method:'POST',body});
    render(data);
    window.titanLog?.('rna',{mode:body.get('source'),count:data.genes,total:data.n});
    if (body.get('source')==='bulk') window.titanLog?.('rna',{mode:body.get('method')});
    if (body.get('mode')) window.titanLog?.('rna',{mode:body.get('mode')});
    if (body.get('gene')) { $('query').value = body.get('gene'); previewSearch(); }
  } catch (err) {
    result.textContent = '解析を完了できませんでした。';
    $('feedback').textContent = err.message;
  } finally {
    $('inputs').disabled = !allowed;
  }
};
let searchVersion = 0;
for (const button of $('cells').children) button.onclick = async () => {
  const version = ++searchVersion, list = $('relations');
  const cell = button.dataset.cell, query = $('query').value.trim();
  list.textContent = '検索中…';
  try {
    const data = await request('/api/knowledge',{
      method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({cell,query})
    });
    if (version !== searchVersion) return;
    window.titanLog?.('knowledge',{count:data.total});
    list.textContent = cell+' 細胞 '+query+' ・ '+data.total+' 件中 '+data.items.length+' 件';
    for (const item of data.items) {
      const row = append(list,'div','','entry');
      append(row,'strong',item.source+' → '+item.target);
      append(row,'small',item.relation+' ・ 重み '+item.weight);
      for (const id of item.pmids || []) {
        if (!/^[0-9]+$/.test(id)) continue;
        const link = append(row,'a','PMID '+id+' ↗');
        link.href = 'https://pubmed.ncbi.nlm.nih.gov/'+id+'/';
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        link.referrerPolicy = 'no-referrer';
      }
    }
  } catch (err) {
    if (version === searchVersion) list.textContent = err.message;
  }
};

let literatureVersion = 0;
function previewSearch() {
  research.reset();
  ++literatureVersion;
  ++searchVersion;
  $('papers').replaceChildren();
  $('relations').replaceChildren();
  const gene = $('query').value.trim();
  const valid = /^[a-zA-Z0-9][a-zA-Z0-9.-]{0,31}$/.test(gene);
  $('preview').textContent = valid ? gene+' tumor immunity' : '遺伝子名を入力してください';
  for (const b of $('providers').children) b.disabled = !valid;
}
$('query').oninput = previewSearch;
previewSearch();
for (const button of $('providers').children) button.onclick = async () => {
  const version = ++literatureVersion;
  const gene = $('query').value.trim(), provider = button.dataset.provider;
  const list = $('papers');
  list.textContent = '文献を検索中…';
  try {
    const data = await request('/api/literature',{
      method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({gene,provider})
    });
    if (version !== literatureVersion) return;
    window.titanLog?.('literature',{count:data.items.length});
    list.textContent = data.query+' ・ '+data.items.length+' 件';
    for (const item of data.items) {
      const row = append(list,'div','','entry');
      if (item.year) append(row,'small',item.year);
      if (/^https?:\/\//i.test(item.url)) {
        const a = append(row,'a',item.title+' ↗');
        a.href = item.url;
        a.target = '_blank';
        a.rel = 'noopener noreferrer';
        a.referrerPolicy = 'no-referrer';
      } else append(row,'span',item.title);
      const excerpt = item.abstract || item.snippet;
      if (excerpt) {
        const section = append(row,'details','');
        append(section,'summary',item.abstract ? '抄録' : '検索結果の抜粋');
        append(section,'p',excerpt);
      }
      const actions = append(row,'div','','paperActions');
      const select = append(actions,'button',item.abstract ? 'タイトル・抄録を原文に設定' :
        item.snippet ? 'タイトル・抜粋を原文に設定' : 'タイトルを原文に設定');
      select.onclick = () => choosePaper(item,false);
      if (/^[0-9]+$/.test(item.pmid)) {
        const fetchBody = append(actions,'button','公開本文の取得 ↗');
        fetchBody.onclick = () => choosePaper(item,true);
      }
      for (const control of actions.children) control.disabled = !!job;
    }
  } catch (err) {
    if (version === literatureVersion) list.textContent = err.message;
  }
};

// Bound request sizes without dropping punctuation, whitespace or surrogate pairs.
function splitPaper(text, limit = 1200) {
  const chunks = [];
  let offset = 0;
  while (offset < text.length) {
    let end = Math.min(offset + limit, text.length);
    if (end < text.length) {
      const segment = text.slice(offset,end);
      const sentences = segment.matchAll(/[.!?。！？](?=\s)|[。！？]|\n/g);
      let boundary = 0;
      for (const match of sentences) boundary = match.index + 1;
      if (boundary < limit / 3) boundary = segment.lastIndexOf(' ') + 1;
      if (boundary >= limit / 3) end = offset + boundary;
      if (/[\uD800-\uDBFF]/.test(text[end-1])) --end;
    }
    chunks.push(text.slice(offset,end));
    offset = end;
  }
  return chunks;
}

let job = null;
const original = $('original'), translated = $('translated'), progress = $('translationStatus');
function updateTranslator() {
  for (const button of document.querySelectorAll('.paperActions button')) button.disabled = !!job;
  original.readOnly = !!job;
  $('translatorEngine').disabled = $('register').disabled = !!job;
  $('stopTranslation').disabled = !job;
  $('translate').disabled = !!job || !original.value.trim() || !local;
}
function resetTranslation() {
  translated.value = progress.textContent = $('copyStatus').textContent = '';
  $('copyTranslation').disabled = $('downloadTranslation').disabled = true;
  updateTranslator();
}
original.oninput = () => {
  $('paperLabel').textContent = '';
  resetTranslation();
};
function postText(url,body) {
  return request(url,{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify(body),signal:job.signal});
}
async function choosePaper(item,full) {
  if (job) return;
  if ((original.value || translated.value) && !confirm('原文と訳文を選択した文献で置き換えますか？')) return;
  $('translator').scrollIntoView({block:'start'});
  const excerpt = item.abstract || item.snippet;
  let text = [item.title,excerpt].filter(Boolean).join('\n\n');
  if (full) {
    job = new AbortController();
    updateTranslator();
    progress.textContent = 'Europe PMC から公開本文を取得中…';
    try {
      const data = await postText('/api/fulltext',{pmid:String(item.pmid)});
      if (job.signal.aborted) throw new Error('取得を中止しました。');
      if (!data.text?.trim()) throw new Error('本文は取得できませんでした。');
      text = data.text;
    } catch (err) {
      progress.textContent = (job.signal.aborted ? '取得を中止しました。' : err.message)+' 原文は更新していません。';
      return;
    } finally {
      job = null;
      updateTranslator();
    }
  }
  original.value = text;
  $('paperLabel').textContent = (full ? '公開本文' : item.abstract ? 'タイトル・抄録' :
    excerpt ? 'タイトル・抜粋' : 'タイトルのみ')+' ｜ '+item.title;
  resetTranslation();
}
$('stopTranslation').onclick = () => job?.abort();
$('translate').onclick = async () => {
  if (job || !local || !original.value.trim()) return;
  const chunks = splitPaper(original.value);
  const engine = $('translatorEngine').value, form = $('register').value;
  job = new AbortController();
  resetTranslation();
  let done = 0;
  try {
    for (const text of chunks) {
      progress.textContent = '翻訳中　'+done+' / '+chunks.length+' 区間完了';
      if (text.trim()) {
        const data = await postText('/api/translate',{text,engine,form});
        if (job.signal.aborted || typeof data.translation !== 'string' || !data.translation.trim()) {
          throw new Error('訳文が空です。');
        }
        translated.value += (done ? '\n' : '') + data.translation;
      } else translated.value += text;
      ++done;
    }
    window.titanLog?.('translation',{count:done});
    progress.textContent = '翻訳完了　'+done+' / '+chunks.length+' 区間';
    $('copyTranslation').disabled = $('downloadTranslation').disabled = false;
  } catch (err) {
    progress.textContent = '翻訳未完了　'+done+' / '+chunks.length+' 区間。'+
      (job.signal.aborted ? '中止しました。' : err.message)+' 表示中の訳文は途中までです。';
  } finally {
    job = null;
    updateTranslator();
  }
};
$('copyTranslation').onclick = async () => {
  try {
    await navigator.clipboard.writeText(translated.value);
    $('copyStatus').textContent = 'コピーしました。';
  } catch {
    translated.select();
    $('copyStatus').textContent = '選択した訳文を手動でコピーしてください。';
  }
};
$('downloadTranslation').onclick = () => {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([translated.value],{type:'text/plain;charset=utf-8'}));
  a.download = 'translation-ja.txt';
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href),60000);
};
if (!local) progress.textContent = '翻訳は localhost からご利用ください。';
updateTranslator();

let colabPath = '';
function resetConsent() {
  $('colabConsent').checked = false;
  $('runColab').disabled = true;
}
function clearColab() {
  resetConsent();
  colabPath = '';
  $('prepared').hidden = true;
  $('notebook').removeAttribute('href');
  $('colabStatus').textContent = '';
}
clearColab();
$('gpu').onchange = resetConsent;
$('colabConsent').onchange = () => {
  $('runColab').disabled = !colabPath || !$('colabConsent').checked;
};
$('prepareColab').onclick = async () => {
  if (!allowed || $('inputs').disabled || $('colab').hidden || !$('rnaForm').reportValidity()) return;
  clearColab();
  const body = new FormData($('rnaForm'));
  body.set('prepare','colab');
  $('inputs').disabled = true;
  $('feedback').textContent = '';
  $('colabStatus').textContent = 'この端末で準備中…';
  try {
    const data = await request('/api/rna',{method:'POST',body});
    if (!data.token) throw new Error('ノートブックを準備できませんでした。');
    colabPath = '/api/colab/'+encodeURIComponent(data.token);
    $('notebook').href = colabPath+'/notebook';
    $('colabSummary').textContent = [data.gene,data.mode,data.dataset,data.genes+' 遺伝子'].join(' · ');
    $('prepared').hidden = false;
    $('colabStatus').textContent = 'ノートブックを準備しました。Google への送信はまだ行っていません。';
  } catch (err) {
    $('colabStatus').textContent = err.message;
  } finally {
    $('inputs').disabled = !allowed;
  }
};
$('runColab').onclick = async () => {
  if (!allowed || $('inputs').disabled || !colabPath || !$('colabConsent').checked) return;
  const gpu = $('gpu').value;
  resetConsent();
  if (!confirm($('colabWarning').textContent+'\n\n'+$('colabSummary').textContent+'\n'+gpu+' で今回の解析を実行しますか？')) {
    $('colabStatus').textContent = '送信をキャンセルしました。';
    return;
  }
  $('inputs').disabled = true;
  research.setRNA(null);
  $('colabStatus').textContent = result.textContent = 'Google Colab で実行中…';
  try {
    const data = await request(colabPath+'/run',{
      method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({confirm:true,gpu})
    });
    render(data);
    $('query').value = $('gene').value.trim();
    previewSearch();
    window.titanLog?.('colab',{engine:'gpu',count:data.genes});
    $('colabStatus').textContent = 'Colab の解析結果を表示しました。';
  } catch (err) {
    $('colabStatus').textContent = err.message;
    result.textContent = 'Colab の結果を取得できませんでした。再実行前にジョブの状態をご確認ください。';
  } finally {
    $('inputs').disabled = !allowed;
  }
};
