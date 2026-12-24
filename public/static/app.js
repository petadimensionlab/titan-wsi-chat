const $ = id => document.getElementById(id);
const esc = value => String(value).replace(/[&<>"']/g, ch => ({
  '&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'
})[ch]);
let SLIDES = [], current, viewer, selected, ready, patchData, patchCluster, patchConch;
let CONCH, TISSUE, roi, analysis, drawing, start, busy, historyLog = [];
let publicModel = '';
let publicEngine = '';
let reference = null;
const referenceTypes = {
  inflammatory:['炎症性','#007356'], neoplastic:['腫瘍性','#b50045'],
  connective:['結合組織','#1548d4'], dead:['死細胞','#443846'], epithelial:['上皮','#a14b00']
};
const referenceHint = '参照 ROI を選ぶか、画像上で範囲を指定し、「選択範囲を解析」を押してください。';
const overlay = $('overlay');
const idle = '腫瘍を囲むか、CONCH 推定腫瘍パッチを使用します。';
async function api(path, body) {
  const res = await fetch(path, body ? {
    method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)
  } : {});
  const data = await res.json().catch(() => null);
  if (!res.ok || !data) {
    const message = data?.error || (res.status === 403 || res.redirected
      ? 'アクセスを確認できません。ページを再読み込みしてログイン状態を確認してください。'
      : `サーバーから応答を取得できませんでした（HTTP ${res.status}）。`);
    throw Object.assign(new Error(message), {status:res.status, code:data?.code});
  }
  return data;
}
async function init() {
  clearChat();
  const data = await api('/api/slides');
  window.titanLogScope?.(data.session_scope ?? 'local');
  $('native').closest('details').hidden = !data.native_apps;
  if (data.public_demo) {
    publicModel = data.public_model || '';
    publicEngine = data.public_engine || '';
    const engine = $('engine');
    engine.value = publicModel ? 'local' : 'offline';
    const modeStatus = $('chatModeStatus');
    if (modeStatus) modeStatus.hidden = false;
    if (!publicModel) {
      engine.querySelector('[value="auto"]').hidden = true;
      engine.querySelector('[value="local"]').hidden = true;
      if (modeStatus) modeStatus.textContent = 'このサーバーでは記録済みの解析結果を定型回答で確認できます。';
    }
    if (publicModel) {
      engine.querySelector('[value="auto"]').remove();
      engine.querySelector('[value="local"]').textContent = publicEngine === 'ollama' ? 'Ollama' : 'Strata';
      const fixed = document.createElement('small');
      fixed.textContent = 'サーバー固定モデル · ' + publicModel;
      engine.after(fixed);
      if (modeStatus) modeStatus.hidden = true;
    }
    $('lookupButton').disabled = true;
    $('preset').parentElement.hidden = $('model').hidden = true;
    $('colabVideo').hidden = true;
    $('native').closest('details').hidden = $('caption').parentElement.hidden = true;
    document.querySelectorAll('a[href="/rna"], #research, [data-format="zip"], #art + small, #lookup, #lookup + small')
      .forEach(el => el.hidden = true);
    $('lookupStatus').textContent = 'マーカーや文献の検索は、ローカル版の免疫細胞ナレッジベースで利用できます。';
    document.querySelector('header span.rounded-md').textContent = data.public_data ? '認証済み・研究用' : data.has_reference ? '認証済み・合成＋実画像' : '認証済み・合成デモ';
  }
  SLIDES = data.slides;
  $('uploadPanel').hidden = !data.uploads;
  if (data.uploads) configureUpload(data.upload_limit_mb);
  if (data.has_atlas) loadAtlas();
  $('summaryLink').hidden = !data.has_summary;
  $('counts').textContent = SLIDES.length + ' 件';
  if (!SLIDES.length) $('viewerPlaceholder').textContent =
    'スライドがありません。\n使い方を確認するか、--demo を付けて起動してください。';
  $('cohortFilter').add(new Option('全コホート',''));
  if (data.uploads) $('cohortFilter').add(new Option('一時アップロード','一時アップロード'));
  data.cohorts.forEach(c => $('cohortFilter').add(new Option(c,c)));
  $('cohortFilter').onchange = $('search').oninput = renderList;
  $('slideSel').onchange = async () => {
    const s = SLIDES.find(item => String(item.id) === $('slideSel').value);
    if (s) await selectSlide(s);
  };
  renderList();
  [TISSUE, CONCH] = await Promise.all(['/api/tissue','/api/conch'].map(p => api(p).catch(() => null)));
  applyOverlay();
}
function configureUpload(limit) {
  const status = $('uploadStatus'), fileInput = $('uploadFile');
  const send = $('uploadSend'), remove = $('uploadRemove');
  const refresh = () => {
    remove.hidden = !SLIDES.some(item => item.uploaded);
    $('counts').textContent = SLIDES.length + ' 件';
    renderList();
  };
  status.textContent = `1画像 ${limit} MBまで。30分で削除されます。`;
  remove.hidden = !SLIDES.some(item => item.uploaded);
  send.onclick = async () => {
    const file = fileInput.files[0], mpp = $('uploadMPP');
    if (!file) {status.textContent = '画像ファイルを選択してください。'; return;}
    if (!mpp.reportValidity()) return;
    if (file.size > limit * 1024**2) {status.textContent = '画像がアップロード上限を超えています。'; return;}
    send.disabled = remove.disabled = true;
    status.textContent = '画像を一時アップロード中…';
    try {
      const headers = {'Content-Type':'application/octet-stream'};
      if (mpp.value) headers['X-Titan-MPP'] = mpp.value;
      const response = await fetch('/api/uploads',{method:'POST',headers,body:file});
      const value = await response.json().catch(() => null);
      if (!response.ok || !value) throw new Error(value?.error || 'アップロードに失敗しました。');
      SLIDES = SLIDES.filter(item => !item.uploaded);
      SLIDES.push(value);
      $('search').value = $('cohortFilter').value = '';
      fileInput.value = mpp.value = '';
      refresh();
      status.textContent = '一時画像を開きました。30分間利用できます。';
      await selectSlide(value);
    } catch (error) { status.textContent = error.message; }
    finally {send.disabled = remove.disabled = false;}
  };
  remove.onclick = async () => {
    const image = SLIDES.find(item => item.uploaded);
    if (!image) return;
    send.disabled = remove.disabled = true;
    try {
      const response = await fetch('/api/uploads/'+image.id+'/remove',{method:'POST'});
      if (!response.ok && response.status !== 404) throw new Error('一時画像を削除できませんでした。');
      SLIDES = SLIDES.filter(item => !item.uploaded);
      if (selected === image) {
        const fallback = SLIDES[0];
        if (fallback) await selectSlide(fallback);
        else window.location.reload();
      }
      refresh();
      status.textContent = '一時画像を削除しました。';
    } catch (error) {status.textContent = error.message;}
    finally {send.disabled = remove.disabled = false;}
  };
}
function renderList() {
  const q = $('search').value.toLowerCase(), c = $('cohortFilter').value;
  const list = $('slideList');
  list.replaceChildren();
  const shown = SLIDES.filter(s => !(c && c !== s.cohort) &&
    (s.name+' '+(s.label||'')).toLowerCase().includes(q));
  const sel = $('slideSel');
  if (sel) {
    sel.replaceChildren();
    const groups = new Map();
    for (const s of shown) {
      if (!groups.has(s.cohort)) groups.set(s.cohort, document.createElement('optgroup'));
      const g = groups.get(s.cohort);
      g.label = s.cohort;
      const opt = new Option(s.name + (s.has_image ? '' : '（結果のみ）'), s.id);
      g.append(opt);
    }
    groups.forEach(g => sel.append(g));
    sel.value = selected != null ? String(selected.id) : '';
    if (!shown.length) sel.add(new Option('該当するスライドがありません',''));
  }
  for (const s of shown) {
    if ((c && c !== s.cohort) || !(s.name+' '+(s.label||'')).toLowerCase().includes(q)) continue;
    const btn = document.createElement('button');
    btn.className = 'slideItem';
    btn.classList.toggle('active', s === selected);
    btn.title = s.name;
    const flags = s.reference ? ['PanNuke','公開実画像','参照核あり'] : [s.cohort, s.label, s.n_patches && s.n_patches+' patches',
      !s.has_image && '画像なし', !s.has_h5 && 'h5 なし'].filter(Boolean);
    btn.innerHTML = '<div class="nm">'+esc(s.name)+'</div><div class="sub">'+esc(flags.join(' · '))+'</div>';
    btn.onclick = () => selectSlide(s);
    list.append(btn);
  }
  if (!list.children.length) list.textContent = '該当するスライドがありません';
}
let selectionVersion = 0;
async function selectSlide(s) {
  if (s === selected && current) return;
  const version = ++selectionVersion;
  selected = s;
  renderList();
  viewer?.destroy();
  viewer = current = patchData = patchCluster = patchConch = null;
  busy = ready = false;
  reference = null;
  $('showReference').checked = false;
  $('showReference').disabled = true;
  $('referenceCounts').textContent = '参照核を読み込み中…';
  $('referenceSource').textContent = '';
  $('sampleDownload').removeAttribute('href');
  if (s.reference) $('sampleDownload').href = '/api/slide/'+s.id+'/sample.zip';
  $('referenceTools').hidden = $('referenceLegend').hidden = $('referenceROI').hidden = !s.reference;
  $('patchTools').hidden = $('tumor').hidden = !!(s.reference || s.uploaded);
  $('legend').hidden = $('reportLink').hidden = true;
  $('togglePatches').disabled = true;
  $('togglePatches').checked = false;
  $('infoName').textContent = s.name;
  $('infoBody').replaceChildren();
  const placeholder = $('viewerPlaceholder');
  placeholder.hidden = false;
  placeholder.textContent = '読み込み中…';
  resetAnalysis();
  clearChat();
  try {
    const info = await api('/api/slide/'+s.id);
    if (version !== selectionVersion) return;
    info.reference = !!s.reference;
    current = info;
    configureCalibration(info);
    window.titanLog?.('slide',{slide:s.id,mode:s.reference?'reference':s.label==='DEMO'?'demo':undefined});
    placeholder.hidden = info.has_image;
    placeholder.textContent = '画像がありません。解析結果とチャットを利用できます。';
    $('reportLink').hidden = !info.has_report;
    $('reportLink').href = '/api/report/'+encodeURIComponent(info.cohort);
    renderInfo(info);
    openSlide(info);
    clearChat();
    if (!info.has_image) $('notice').textContent = '画像がないため候補探索は利用できません。';
    if (info.reference) {
      try {
        const data = await api('/api/slide/'+s.id+'/reference');
        if (current !== info) return;
        reference = data;
        window.titanLog?.('reference',{slide:s.id,reference:data.nuclei.length,
          inflammatory:data.nuclei.filter(n => n.type==='inflammatory').length});
        $('showReference').checked = true;
        $('showReference').disabled = false;
        showReferenceSource(data);
        controls();
        paint();
      } catch (error) {
        if (current === info) $('referenceCounts').textContent = '参照情報を取得できません。'+error.message;
      }
      return;
    }
    if (info.has_h5 && info.has_image) {
      const patches = await api('/api/slide/'+s.id+'/patches');
      if (current !== info) return;
      patchData = patches;
      $('togglePatches').disabled = false;
      $('togglePatches').checked = !analysis && !roi && !drawing;
      applyOverlay();
      for (const mode of ['cluster','conch']) {
        const data = await api('/api/slide/'+s.id+'/patches?mode='+mode);
        if (current !== info) return;
        if (mode === 'cluster') patchCluster = data;
        else patchConch = data;
        applyOverlay();
      }
    }
  } catch (err) {
    if (version !== selectionVersion) return;
    if (!current) placeholder.textContent = err.message;
    else $('notice').textContent = err.message;
  }
}
/* ---- アトラス (patch クローズアップ一覧) ---------------------------- */
let atlasFiles = null;  // {stem: manifest} を api_slides 時に読み込み

async function loadAtlas() {
  if (atlasFiles) return;
  try {
    const res = await fetch('/reports/atlas_manifest.json');
    if (res.ok) atlasFiles = await res.json();
  } catch (e) { /* 未生成なら非表示 */ }
  if (!atlasFiles) atlasFiles = {};
  if (current) renderInfo(current);
}

function atlasFor(info) {
  return atlasFiles && atlasFiles[info.key];
}

function renderAtlas(info) {
  const m = atlasFor(info);
  if (!m || !m.files || !m.files.length) return '';
  const groups = Object.create(null);
  for (const f of m.files) (groups[f.cls_ja] ||= []).push(f);
  const opts = Object.entries(groups).map(([cls, arr]) =>
    `<optgroup label="${esc(cls)} (${arr.length})">` +
    arr.map((f, i) =>
      `<option value="${esc(f.file)}">#${esc(f.rank + 1)} ${(f.score * 100).toFixed(1)}% ` +
      `x=${esc(f.x)} y=${esc(f.y)}</option>`).join('') +
    '</optgroup>').join('');
  return `<h3>アトラス <span class="muted">(patch クローズアップ ${m.files.length} 点)</span></h3>
    <select id="atlasSel" style="width:100%;margin-bottom:6px">${opts}</select>
    <div class="muted" id="atlasMeta" style="margin-bottom:6px"></div>
    <img id="atlasImg" alt="" style="width:100%;border:1px solid #444;background:#fff">
    <a id="atlasDl" href="#" download style="font-size:12px">画像ダウンロード</a>
    <div class="muted" style="margin-top:4px">「patch 色分け: アトラス patch」で位置を確認できます</div>`;
}

function refreshAtlasButtons() {
  const sel = $('atlasSel');
  if (!sel || !current) return;
  const m = atlasFor(current);
  if (!m || !m.files) return;
  const go = (f) => {
    if (!f) return;
    $('atlasImg').src = `/reports/${encodeURIComponent(f.file)}`;
    $('atlasMeta').textContent =
      `${esc(f.cls_ja)}・patch #${esc(f.patch_index)}・中心 (${(f.x * m.magnification).toFixed(0)}, ` +
      `${(f.y * m.magnification).toFixed(0)}) px @10x・score ${(f.score * 100).toFixed(1)}%`;
    $('atlasDl').href = `/reports/${encodeURIComponent(f.file)}`;
  };
  const pick = () => {
    go(m.files.find((f) => f.file === sel.value));
    if ($('togglePatches').checked) applyOverlay();
  };
  sel.onchange = pick;
  if (!sel.value) sel.value = m.files[0].file;
  pick();
}

function openSlide(info) {

  if (!info.has_image) return;
  const levels = info.levels;
  const w = levels[0].width, h = levels[0].height;
  const maxLevel = levels.length - 1;
  // OSD: level 0 = 最も縮小 / maxLevel = 原寸。server の level は downsample 指数なので反転
  const tsLevels = levels.map((l, i) => ({
    level: maxLevel - i,
    width: l.width,
    height: l.height,
    x: { min: 0, max: Math.max(0, Math.ceil(l.width / 256) - 1) },
    y: { min: 0, max: Math.max(0, Math.ceil(l.height / 256) - 1) },
  }));
  const ts = new OpenSeadragon.TileSource({
    width: w, height: h,
    tileWidth: 256, tileHeight: 256,
    minLevel: 0, maxLevel: maxLevel,
    levels: tsLevels,
    showNavigationControl: false,
  });
  ts.getTileUrl = (level, x, y) =>
    `/slide/${info.id}/tiles/${maxLevel - level}/${x}_${y}.png`;
  viewer = OpenSeadragon({ id: 'osd', showNavigationControl: false, tileSources: ts });
  viewer.addHandler('open', () => {
    if (info !== current) return;
    ready = true;
    controls();
    paint();
  });
  viewer.addHandler('update-viewport', paint);
  viewer.addHandler('resize', paint);
}

function renderInfo(info) {
  $('infoName').textContent = info.name;
  const rows = [];
  if (info.webui_model) rows.push(['Open WebUI', info.webui_model]);
  rows.push(['コホート', info.cohort]);
  if (info.label) rows.push(['label', info.label]);
  if (info.reference) {
    rows.push(['参照データ','PanNuke 公開実画像'],['TITAN / CONCH','解析記録なし']);
  } else {
    rows.push(['解析 status', info.status || '(なし)']);
    rows.push(['patch 数', info.n_patches || (patchData ? patchData.coords.length : '-')]);
  }
  if (info.size_mb) rows.push(['ファイルサイズ', info.size_mb + ' MB']);
  if (info.seconds) rows.push(['解析時間', info.seconds + ' s']);
  if (info.mpp) rows.push(['MPP', info.mpp.toFixed(4) + ' µm/px']);
  if (info.levels) rows.push(['サイズ(L0)', `${info.levels[0].width} × ${info.levels[0].height}`]);
  if (info.has_pt) rows.push(['埋め込み (.pt)', 'あり']);
  if (info.has_h5) rows.push(['特徴量 (.h5)', 'あり']);
  if (info.path) rows.push(['ファイル', info.path]);
  if (info.error) rows.push(['error', info.error]);

  let predHtml = '';
  if (!info.reference && info.pred_scores) {
    predHtml = '<h3>zeroshot 予測</h3><div class="pred">';
    for (const part of info.pred_scores.split('|')) {
      const [k, v] = part.split(':');
      const p = parseFloat(v) * 100;
      const hi = k === info.pred;
      predHtml += `<div class="bar"><span class="pk${hi?' hi':''}">${esc(k)}</span>
        <span class="bt"><i style="width:${p.toFixed(1)}%"></i></span><span>${esc(v)}</span></div>`;
    }
    predHtml += '</div>';
  }

  let tissueHtml = '';
  if (!info.reference && info.tissue) {
    const t = info.tissue;
    const pc = v => v == null || v === '' ? '-' : (parseFloat(v) * 100).toFixed(1) + ' %';
    tissueHtml = '<h3>組織構成・免疫浸潤 <span class="muted">(暫定判定)</span></h3><table>';
    tissueHtml += `<tr><th>リンパ球濃厚</th><td>${pc(t.frac_lymphoid)}</td></tr>`;
    tissueHtml += `<tr><th>腫瘍/上皮</th><td>${pc(t.frac_tumor)}</td></tr>`;
    tissueHtml += `<tr><th>線維間質</th><td>${pc(t.frac_stroma)}</td></tr>`;
    tissueHtml += `<tr><th>肺胞腔/空白</th><td>${pc(t.frac_empty)}</td></tr>`;
    tissueHtml += `<tr><th>腫瘍 patch にリンパ球隣接</th><td>${pc(t.tumor_adj_lymph)}</td></tr>`;
    tissueHtml += `<tr><th>リンパ球→腫瘍 最短距離(中央値)</th><td>${esc(t.lymph_to_tumor_med_um || '-')} µm</td></tr>`;
    tissueHtml += `<tr><th>浸潤パターン</th><td>${esc(t.pattern || '-')}</td></tr>`;
    tissueHtml += '</table>';
  }

  let conchHtml = '';
  if (!info.reference && info.conch) {
    const t = info.conch;
    const pc = v => v == null || v === '' ? '-' : (parseFloat(v) * 100).toFixed(1) + ' %';
    conchHtml = '<h3>CONCH zero-shot <span class="muted">(テキスト照合)</span></h3><table>';
    conchHtml += `<tr><th>肺腺癌</th><td>${pc(t.frac_LUAD)}</td></tr>`;
    conchHtml += `<tr><th>扁平上皮癌</th><td>${pc(t.frac_LUSC)}</td></tr>`;
    conchHtml += `<tr><th>リンパ球/炎症</th><td>${pc(t.frac_LYMPH)}</td></tr>`;
    conchHtml += `<tr><th>線維間質</th><td>${pc(t.frac_STROMA)}</td></tr>`;
    conchHtml += `<tr><th>肺胞腔/背景</th><td>${pc(t.frac_ALV)}</td></tr>`;
    conchHtml += `<tr><th>壊死</th><td>${pc(t.frac_NECR)}</td></tr>`;
    conchHtml += `<tr><th>血液</th><td>${pc(t.frac_BLD)}</td></tr>`;
    conchHtml += `<tr><th>腫瘍 (LUAD+LUSC)</th><td>${pc(t.frac_tumor)}</td></tr>`;
    conchHtml += `<tr><th>腫瘍 patch にリンパ球隣接</th><td>${pc(t.tumor_adj_lymph)}</td></tr>`;
    conchHtml += `<tr><th>リンパ球→腫瘍 最短距離(中央値)</th><td>${esc(t.lymph_to_tumor_med_um || '-')} µm</td></tr>`;
    conchHtml += `<tr><th>浸潤パターン</th><td>${esc(t.pattern || '-')}</td></tr>`;
    conchHtml += `<tr><th>LUAD/LUSC 判別</th><td>LUAD p=${t.luad_prob != null ? Number(t.luad_prob).toFixed(2) : '-'}</td></tr>`;
    conchHtml += '</table>';
  }
  $('infoBody').innerHTML =
    '<table>' + rows.map(([k, v]) => `<tr><th>${esc(k)}</th><td>${esc(v)}</td></tr>`).join('') +
    '</table>' + tissueHtml + conchHtml + predHtml + renderAtlas(info);
  refreshAtlasButtons();
}

function renderLegend(mode) {
  const lg = $('legend');
  if (mode === 'conch') {
    let html = '';
    if (patchConch && !patchConch.coords.length) {
      html = `<div class="lgNote">${esc(patchConch.note || 'CONCH 解析の対象外です')}</div>`;
    } else if (CONCH && CONCH.classes && CONCH.classes.length && patchConch) {
      const tot = (patchConch.counts || []).reduce((a, b) => a + b, 0) || 1;
      html = CONCH.classes.map((c, i) => {
        const n = (patchConch.counts || [])[i] || 0;
        return `<span class="lgItem"><i style="background:rgb(${c.color.map(Number).join(',')})"></i>` +
          `${esc(c.ja)} ${(100 * n / tot).toFixed(1)}% (${n})</span>`;
      }).join('');
    }
    lg.innerHTML = html;
    lg.hidden = !html;
    return;
  }
  if (mode === 'atlas') {
    const m = current && atlasFor(current);
    const sel = m && $('atlasSel');
    const f = m && sel && m.files.find((x) => x.file === sel.value);
    lg.innerHTML = f
      ? `<span class="lgItem"><i style="background:rgb(0,200,255)"></i>` +
        `${esc(f.cls_ja)} patch #${esc(f.patch_index)} (${(f.score * 100).toFixed(1)}%)</span>`
      : '<div class="lgNote">アトラス patch がありません</div>';
    lg.hidden = false;
    return;
  }
  if (mode !== 'cluster' || !current) { lg.hidden = true; return; }
  let html = '';
  if (patchCluster && !patchCluster.coords.length) {
    html = `<div class="lgNote">${esc(patchCluster.note || '組織クラスタ解析の対象外です')}</div>`;
  } else if (TISSUE && TISSUE.clusters && TISSUE.clusters.length) {
    html = TISSUE.clusters.map(c =>
      `<span class="lgItem"><i style="background:rgb(${c.color.map(Number).join(',')})"></i>` +
      `C${esc(c.cluster)} ${esc(c.cls_ja)} (${esc(c.n)})</span>`).join('');
  }
  lg.innerHTML = html;
  lg.hidden = !html;
}

function applyOverlay() {
  $('legend').hidden = true;
  if (current && $('togglePatches').checked) renderLegend($('patchMode').value);
  paint();
}

// Project level-0 geometry into the current viewport, including while zooming.
function paint() {
  const {clientWidth:w, clientHeight:h} = $('stage');
  if (overlay.width !== w || overlay.height !== h) {
    overlay.width = w;
    overlay.height = h;
  }
  const ctx = overlay.getContext('2d');
  ctx.clearRect(0,0,w,h);
  if (!ready || !viewer?.world.getItemAt(0)) return;
  const vp = viewer.viewport;
  const base = vp.pixelFromPoint(vp.imageToViewportCoordinates(0,0),true);
  const scale = (vp.pixelFromPoint(vp.imageToViewportCoordinates(1000,0),true).x - base.x)/1000;
  function box([x,y,a,b], fill) {
    x = x*scale+base.x;
    y = y*scale+base.y;
    if (x>w || y>h || x+a*scale<0 || y+b*scale<0) return;
    if (fill) {
      ctx.fillStyle = fill;
      ctx.fillRect(x,y,a*scale,b*scale);
    } else ctx.strokeRect(x,y,a*scale,b*scale);
  }
  if ($('togglePatches').checked) {
    const mode = $('patchMode').value;
    ctx.globalAlpha = $('opacity').value/100;
    ctx.strokeStyle = '#e43550';
    if (mode === 'atlas') {
      const f = atlasFor(current)?.files?.find(item => item.file === $('atlasSel')?.value);
      ctx.strokeStyle = '#00c8ff';
      if (f) box([f.x,f.y,f.size,f.size]);
    } else {
      const data = mode === 'cluster' ? patchCluster : mode === 'conch' ? patchConch : patchData;
      const size = data?.patch_size;
      data?.coords.forEach(([x,y],i) => box([x,y,size,size],mode === 'outline' ? null : 'rgb('+data.colors[i].join(',')+')'));
    }
    ctx.globalAlpha = 1;
  }
  if (reference && $('showReference').checked) {
    ctx.save();
    ctx.lineJoin = 'round';
    for (const nucleus of reference.nuclei) {
      const type = referenceTypes[nucleus.type];
      if (!type) continue;
      ctx.beginPath();
      for (const contour of nucleus.contours) {
        contour.forEach(([x,y],i) => {
          const px = x*scale+base.x, py = y*scale+base.y;
          if (i === 0) ctx.moveTo(px,py);
          else ctx.lineTo(px,py);
        });
        ctx.closePath();
      }
      ctx.fillStyle = type[1]+'12';
      ctx.fill('evenodd');
      ctx.strokeStyle = '#ffffffad';
      ctx.lineWidth = 2.5;
      ctx.stroke();
      ctx.strokeStyle = type[1];
      ctx.lineWidth = 1.5;
      ctx.stroke();
    }
    ctx.restore();
    ctx.setLineDash([6,3]);
  }
  ctx.strokeStyle = '#006e68';
  ctx.lineWidth = 2;
  if (roi) box(roi);
  if (!roi || analysis?.sampled_roi) analysis?.regions?.forEach(r => box(r));
  ctx.setLineDash([]);
  ctx.fillStyle = '#ffde4b';
  ctx.strokeStyle = '#4b2e10';
  ctx.lineWidth = 1;
  for (const [x,y] of analysis?.points || []) {
    ctx.beginPath();
    ctx.arc(x*scale+base.x,y*scale+base.y,3,0,Math.PI*2);
    ctx.fill();
    ctx.stroke();
  }
}
function renderMarkers() {
  const list = $('regionMarkers');
  list.replaceChildren();
  if (!analysis) return;
  if (!analysis.markers?.length) {
    list.textContent = analysis.marker_error || 'この範囲の対応マーカー記録はありません。';
    return;
  }
  const help = document.createElement('small');
  help.textContent = '数字はマーカーごとの細胞記録数（重複あり）です。CD16 単独で NK 細胞を同定することはできません。';
  if (!$('lookupButton').disabled) help.textContent += ' マーカーを押すと関連文献を検索できます。';
  list.append(help);
  for (const item of analysis.markers) {
    const button = document.createElement('button');
    const source = {demo:'架空例',GigaTIME:'仮想予測',IHC:'IHC 実測',mIF:'mIF 実測'}[item.source];
    button.textContent = source+' · '+item.marker+' ('+item.count+') → '+item.cell;
    button.disabled = $('lookupButton').disabled;
    button.onclick = () => {
      $('cell').value = item.cell;
      $('marker').value = item.marker;
      $('lookup').requestSubmit();
    };
    list.append(button);
  }
}
function showReferenceSource({source,row}) {
  const el = $('referenceSource');
  el.textContent = '炎症性核の多い肺画像から選んだ例です。参照 ROI は炎症性核の重心が最多の 128 × 128 px の矩形です。腫瘍域や免疫細胞種は確定できません。';
  const credits = document.createElement('div');
  function credit(label,url) {
    const a = document.createElement('a');
    a.textContent = label+' ↗';
    if (/^https:\/\//.test(url)) a.href = url;
    a.target = '_blank';
    a.rel = 'noopener noreferrer';
    return a;
  }
  credits.append('出典 ',credit(source.name,source.url),' · '+source.split+' 行 '+row+'（0始まり） · ',
    credit(source.attribution,source.paper_url),' · ',credit(source.license,source.license_url));
  el.append(credits);
}
function renderReferenceCounts() {
  if (!reference) return;
  const counts = {};
  for (const {x,y,type} of reference.nuclei) {
    if (roi && (x < roi[0] || y < roi[1] || x >= roi[0]+roi[2] || y >= roi[1]+roi[3])) continue;
    counts[type] = (counts[type] || 0) + 1;
  }
  const list = $('referenceCounts');
  list.textContent = roi ? '矩形内の参照核（重心で集計）' : '画像全体の参照核';
  for (const [type,[name,color]] of Object.entries(referenceTypes)) {
    const item = document.createElement('span');
    const dot = document.createElement('i');
    dot.style.borderColor = color;
    const n = analysis?.reference_counts?.[type] ?? counts[type] ?? 0;
    item.append(dot, name+' '+n+' 個');
    list.append(item);
  }
}
$('sampleDownload').onclick = () => window.titanLog?.('export',{slide:current?.id,format:'zip'});
$('referenceROI').onclick = () => {
  resetAnalysis();
  roi = reference.roi.slice();
  window.titanLog?.('roi',{slide:current.id,mode:'reference',roi});
  viewer.viewport.goHome();
  $('notice').textContent = '参照 ROI を選択しました。「選択範囲を解析」で矩形内の小型濃染核を探索します。';
  controls();
  paint();
};
$('showReference').onchange = paint;
function configureCalibration(slide) {
  const panel = $('roiCalibration');
  if (!panel) return;
  const axes = slide.mpp_axes ?? [slide.mpp ?? null, slide.mpp ?? null];
  panel.hidden = !slide.has_image || !axes.includes(null);
  for (const [i, id] of ['roiMppX','roiMppY'].entries()) {
    $(id).value = axes[i] ?? '';
    $(id).readOnly = axes[i] !== null;
  }
}
function calibration() {
  const panel = $('roiCalibration');
  if (!panel || panel.hidden) return undefined;
  const fields = ['roiMppX','roiMppY'].map($);
  const values = fields.map(field => field.valueAsNumber);
  const invalid = values.findIndex(v => !(v >= .1 && v <= 1));
  if (invalid !== -1) {
    fields[invalid].focus();
    throw new Error('画素サイズをX・Yとも 0.1〜1.0 µm/px の範囲で入力してください。');
  }
  return values;
}
function largeSelection(bounds) {
  return !!bounds && (Math.max(bounds[2], bounds[3]) > 4096 || bounds[2]*bounds[3] > 4194304);
}
function controls() {
  $('referenceROI').disabled = !ready || !reference || busy || drawing;
  renderReferenceCounts();
  if (typeof research !== 'undefined') research.setSlide(current?.id, analysis?.analysis_id);
  renderMarkers();
  $('openKnowledge').hidden = !analysis;
  $('candidateCount').textContent = analysis ? '小型濃染核の候補 '+analysis.count+' 個' : '候補探索は未実行です';
  for (const button of document.querySelectorAll('#exports button, #art button, #native button')) button.disabled = !current || busy || !!drawing;
  $('vision').disabled = !!publicModel || !roi || drawing || busy || $('engine').value === 'offline';
  if ($('vision').disabled) $('vision').checked = false;
  $('fit').disabled = !ready;
  $('draw').disabled = !ready || busy;
  $('draw').setAttribute('aria-pressed',String(!!drawing));
  $('draw').textContent = drawing ? '範囲指定を終了' : '範囲を指定';
  overlay.classList.toggle('paint', !!drawing);
  $('run').disabled = !roi || drawing || busy;
  $('run').textContent = largeSelection(roi) ? '選択範囲をサンプル解析' : '選択範囲を解析';
  const canAnalyzeConch = current?.conch_analysis ?? current?.has_conch_cache ?? current?.has_h5;
  $('tumor').disabled = !ready || busy || drawing || !canAnalyzeConch;
  const conchStatus = $('conchStatus');
  conchStatus.hidden = !current?.has_image || selected?.reference || current?.uploaded || !current?.conch_note;
  conchStatus.textContent = conchStatus.hidden ? '' : current.conch_note + ' 「範囲を指定」から手動で解析できます。';
  $('reset').disabled = busy || !(roi || analysis || drawing);
  $('send').disabled = $('question').disabled = !current || busy;
  for (const b of $('ideas').children) b.disabled = $('send').disabled;
  $('clear').disabled = busy;
}
function resetAnalysis() {
  $('exportStatus').textContent = '';
  if (analysis || roi) historyLog = [];
  drawing = false;
  analysis = roi = start = null;
  $('notice').textContent = selected?.reference ? referenceHint : idle;
  controls();
  paint();
}
$('draw').onclick = () => {
  const enable = !drawing;
  resetAnalysis();
  drawing = enable;
  if (enable) $('notice').textContent = '画像上をドラッグして解析範囲を囲んでください。';
  controls();
};
function point(event) {
  const bounds = overlay.getBoundingClientRect();
  const pixel = new OpenSeadragon.Point(event.clientX-bounds.left,event.clientY-bounds.top);
  const vp = viewer.viewport;
  const p = vp.viewportToImageCoordinates(vp.pointFromPixel(pixel,true));
  const size = current.levels[0];
  return [Math.max(0,Math.min(size.width,Math.round(p.x))),Math.max(0,Math.min(size.height,Math.round(p.y)))];
}
overlay.onpointerdown = e => {
  if (!drawing || !e.isPrimary || e.button !== 0) return;
  overlay.setPointerCapture(e.pointerId);
  start = point(e);
};
overlay.onpointermove = e => {
  if (!start || !e.isPrimary) return;
  const [x,y] = point(e), [a,b] = start;
  roi = [Math.min(a,x),Math.min(b,y),Math.abs(x-a),Math.abs(y-b)];
  renderReferenceCounts();
  paint();
};
overlay.onpointerup = e => {
  if (!start || !e.isPrimary) return;
  overlay.onpointermove(e);
  const [,,w,h] = roi;
  start = null;
  drawing = false;
  $('notice').textContent = w+' × '+h+' px';
  if (!w || !h) {
    roi = null;
    $('notice').textContent = '画像上をドラッグして、幅と高さのある範囲を指定してください。';
  } else if (largeSelection(roi)) {
    $('notice').textContent += '　広い範囲のため、一部を抽出して解析します。全体を解析したい場合は範囲を縮小してください。';
  }
  if (roi) window.titanLog?.('roi',{slide:current.id,mode:'roi',roi});
  controls();
  paint();
};
overlay.onpointercancel = () => { if (drawing) resetAnalysis(); };
async function analyze(tumor) {
  $('exportStatus').textContent = '';
  const slide = current;
  let mpp;
  try { mpp = calibration(); }
  catch (error) { $('notice').textContent = error.message; return; }
  busy = true;
  if (tumor) roi = null;
  if (analysis || roi) historyLog = [];
  analysis = null;
  controls();
  paint();
  $('notice').textContent = '候補を探索中…';
  try {
    const data = await api('/api/slide/'+slide.id+'/analyze',tumor ? {mode:'tumor',mpp} : {roi,mpp,sample_large:largeSelection(roi)});
    if (current !== slide) return;
    historyLog = [];
    analysis = data;
    window.titanLog?.('analyze',{slide:slide.id,mode:data.mode,roi:tumor?undefined:roi,
      candidates:data.count,reference:data.reference_counts?Object.values(data.reference_counts).reduce((a,b)=>a+b,0):undefined,
      inflammatory:data.reference_counts?.inflammatory,area_mm2:data.area_mm2,density:data.density,
      regions:data.regions?.length,sampled:data.sampled});
    message('候補探索',data.summary);
    $('notice').textContent = (reference ? '黄点は矩形内の候補です。参照核との一致数ではありません。' : '黄色の点が候補です。')+data.summary;
    $('togglePatches').checked = false;
    applyOverlay();
  } catch (err) {
    if (current === slide) $('notice').textContent = err.message;
  } finally {
    if (current === slide) { busy = false; controls(); }
  }
}
$('run').onclick = () => analyze(false);
$('tumor').onclick = () => analyze(true);
$('reset').onclick = resetAnalysis;
$('togglePatches').onchange = $('patchMode').onchange = applyOverlay;
$('opacity').oninput = paint;
$('fit').onclick = () => viewer?.viewport.goHome();
new ResizeObserver(paint).observe($('stage'));

function message(label, content, type='') {
  const el = document.createElement('div');
  el.className = 'message '+type;
  const source = document.createElement('small');
  source.textContent = label;
  el.append(source,content);
  $('messages').append(el);
  $('messages').scrollTop = $('messages').scrollHeight;
  return el;
}
function clearChat() {
  historyLog = [];
  $('messages').replaceChildren();
  $('question').value = '';
  if (current?.reference) {
    message('PanNuke','公開実画像です。参照核の輪郭と、矩形内で探索した小型濃染核の候補を比較できます。TITAN・CONCH の解析記録はありません。');
  } else message('TITAN',current ? '選択中のスライドの解析結果について質問できます。候補探索を実行すると、その集計も参照します。' : 'スライドを選ぶと、解析結果について質問できます。');
  controls();
}
$('clear').onclick = clearChat;
$('preset').onchange = () => { $('model').value = $('preset').value; };
$('model').oninput = () => { $('preset').value = ''; };
$('engine').onchange = () => {
  controls();
  $('preset').disabled = $('engine').value === 'offline'; $('model').disabled = $('engine').value === 'offline'; };
$('compose').onsubmit = async event => {
  event.preventDefault();
  const question = $('question').value.trim();
  if (!question || $('send').disabled) return;
  const slide = current;
  const image_roi = !publicModel && $('vision').checked ? roi : undefined;
  drawing = false;
  start = null;
  $('question').value = '';
  busy = true;
  controls();
  message(image_roi ? 'あなた · 選択画像付き' : 'あなた',question,'user');
  const pending = message('TITAN','回答を作成中…');
  try {
    const endpoint = '/api/slide/'+slide.id+'/chat';
    const request = {message:question,image_roi,history:historyLog.slice(-6),engine:$('engine').value,
      model:publicModel ? undefined : $('model').value.trim() || undefined,analysis_id:analysis?.analysis_id};
    let expired = false;
    let data;
    try {
      data = await api(endpoint,request);
    } catch (error) {
      if (error.code !== 'analysis_expired' || current !== slide) throw error;
      expired = true;
      data = await api(endpoint,{...request,analysis_id:undefined,history:[]});
    }
    if (slide !== current) return;
    pending.remove();
    window.titanLog?.('chat',{slide:slide.id,engine:publicModel && data.engine==='local'?publicEngine:data.engine});
    const localLabel = publicModel ? (publicEngine === 'ollama' ? 'Ollama' : 'Strata') + ' · ' + publicModel : 'ローカル LLM';
    message(data.engine === 'local' ? localLabel : 'オフライン（定型）',data.answer);
    if (expired) {
      historyLog = [];
      message('お知らせ','前回の範囲解析は期限切れのため、保存済みのスライド指標を参照しました。');
    }
    if (data.warning) message('お知らせ',data.warning);
    historyLog.push({role:'user',content:question},{role:'assistant',content:data.answer.slice(0,2000)});
  } catch (err) {
    if (current !== slide) return;
    pending.remove();
    message('送信できませんでした',err.message,'error');
    $('question').value = question;
  } finally {
    if (current === slide) { busy = false; controls(); }
  }
};
for (const button of $('ideas').children) button.onclick = () => {
  $('question').value = button.textContent;
  $('compose').requestSubmit();
};
$('question').onkeydown = e => {
  if (!e.isComposing && e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault();
    $('compose').requestSubmit();
  }
};
function tab(active) {
  for (const [panel,button] of [['chat','chatTab'],['details','infoTab'],['knowledge','knowledgeTab']]) {
    $(panel).hidden = panel !== active;
    $(button).setAttribute('aria-pressed',String(panel === active));
  }
}
$('chatTab').onclick = () => tab('chat');
$('infoTab').onclick = () => tab('details');
$('knowledgeTab').onclick = () => tab('knowledge');
$('openKnowledge').onclick = () => {
  tab('knowledge');
  $('cell').focus();
};

$('lookup').onsubmit = async event => {
  event.preventDefault();
  if ($('lookupButton').disabled) return;
  const cell = $('cell').value, query = $('marker').value.trim();
  const status = $('lookupStatus'), list = $('relations');
  $('lookupButton').disabled = true;
  renderMarkers();
  status.textContent = '検索中…';
  list.replaceChildren();
  try {
    const result = await api('/api/knowledge',{cell,query});
    window.titanLog?.('knowledge',{slide:current?.id,count:result.total});
    status.textContent = cell+' 細胞 '+query+' ・ '+result.total+' 件中 '+result.items.length+' 件を表示';
    for (const item of result.items) {
      const row = document.createElement('article');
      const name = document.createElement('strong');
      name.textContent = item.source+' → '+item.target;
      const details = document.createElement('div');
      details.textContent = item.relation+' ・ 重み '+item.weight;
      row.append(name,details);
      for (const id of item.pmids || []) {
        if (!/^[0-9]+$/.test(id)) continue;
        const a = document.createElement('a');
        a.href = 'https://pubmed.ncbi.nlm.nih.gov/'+id+'/';
        a.rel = 'noopener noreferrer';
        a.referrerPolicy = 'no-referrer';
        a.target = '_blank';
        a.textContent = 'PMID '+id+' ↗';
        row.append(a);
      }
      list.append(row);
    }
  } catch (err) {
    status.textContent = err.message;
  } finally {
    $('lookupButton').disabled = false;
    renderMarkers();
  }
};

async function saveSummary(format,open_in,video_backend) {
  const slide = current;
  if (!slide || busy || drawing) return;
  const confirm_colab = video_backend === 'colab' &&
    window.confirm('要約の文字を描いた画像と Irodori のナレーションを Google Colab に送ります。利用枠を消費する場合があります。実行しますか？');
  if (video_backend === 'colab' && !confirm_colab) return;
  busy = true;
  controls();
  const status = $('exportStatus');
  status.textContent = format.toUpperCase()+' を作成中…';
  try {
    const response = await fetch('/api/slide/'+slide.id+'/export/'+format,{
      method:'POST', headers:{'Content-Type':'application/json'},
      body:JSON.stringify({analysis_id:analysis?.analysis_id,
        session:['docx','xlsx','pptx'].includes(format) ? window.titanReportSession?.() : undefined,
        caption:['svg','zip'].includes(format) && $('caption').checked,open_in,video_backend,confirm_colab})
    });
    if (response.ok) window.titanLog?.('export',{slide:slide.id,format});
    if (response.ok && open_in) {
      const result = await response.json();
      if (slide === current) status.textContent = '保存しました　Downloads/TITAN/'+result.saved;
      return;
    }
    if (!response.ok || response.headers.get('Content-Type')?.includes('json')) {
      const error = await response.json().catch(() => null);
      throw new Error(error?.error || '要約を作成できませんでした。');
    }
    const blob = await response.blob();
    if (slide !== current) return;
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = 'titan-summary.'+format;
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href),60000);
    status.textContent = 'ダウンロードを開始しました。';
  } catch (err) {
    if (slide === current) status.textContent = err.message;
  } finally {
    if (slide === current) { busy = false; controls(); }
  }
}
for (const button of document.querySelectorAll('#exports button, #art button, #native button')) button.onclick = () => saveSummary(button.dataset.format,button.dataset.app,button.dataset.videoBackend);
init().catch(err => { $('viewerPlaceholder').textContent = err.message; });
