/* 界面一览：按类别列出卡上现在的界面，点一个就打开替换窗口（editor.js） */

VIEW.screens = pg => {
  if (!S.card) { paintEmpty(pg); return; }
  const c = S.card;
  pg.innerHTML = `<div class="dev"><span class="ico">${ic('sd', 22)}</span><div><strong>${esc(c.label)}</strong><span class="small muted">${esc(c.letter)}${c.fs ? ' · ' + esc(c.fs) : ''} · 可用 ${c.free_gb} GB</span></div>
      <span class="sp"></span><button class="btn" id="refresh">刷新</button>${c.is_drive ? `<button class="btn" id="eject">${ic('eject', 15)}弹出</button>` : ''}<button class="btn" id="chg">换一张卡</button></div>
    <div id="sections" style="display:contents"></div>`;
  $('#refresh').onclick = () => load();
  $('#chg').onclick = () => { S.skip = S.card.path; reset(); };
  if ($('#eject')) $('#eject').onclick = ejectCard;
  paintSections();
};

function paintEmpty(pg) {
  pg.innerHTML = `<div><h2>美化</h2><p class="lead">换开机画面、hekate 背景和启动项图标，做主题、给主题换背景和布局。选好图片直接写进存储卡，不用自己找位置。</p></div>
    <div class="card empty"><div class="slot">${ic('sd', 48)}</div><div><h3>${S.notice ? esc(S.notice) : '正在等待存储卡…'}</h3><p class="muted" style="margin-top:4px">${S.notice ? '正在等待存储卡…' : '会自动识别，不用点刷新。'}</p></div>
      <button class="btn" id="manual">手动选择文件夹…</button></div>
    ${S.cards.length ? `<div class="sec">检测到的存储卡</div><div class="card">${S.cards.map((c, i) => `<button class="pick" data-i="${i}"><span class="gi">${ic('sd')}</span><div style="flex:1"><strong style="font-weight:500">${esc(c.label)}</strong><div class="small muted">${esc(c.letter)}${c.fs ? ' · ' + esc(c.fs) : ''}</div></div><span class="small faint">已用 ${c.used_gb} / ${c.total_gb} GB</span>${ic('chev', 16)}</button>`).join('')}</div>` : ''}
    <div class="sec">怎么把卡连到电脑</div>
    <div class="card pad"><div class="how">
      <div><b>1</b><p><strong>hekate 挂载：</strong>关机后按住音量减再按电源进入 hekate，用数据线连电脑，点「工具」「USB 工具」「SD 卡」。</p></div>
      <div><b>2</b><p><strong>读卡器：</strong>拔出存储卡，插进读卡器。</p></div></div></div>`;
  $('#manual').onclick = pickFolder;
  $$('.pick', pg).forEach(b => b.onclick = () => pick(S.cards[+b.dataset.i]));
}

function allItems() { return (S.data?.sections || []).flatMap(s => s.items); }
function findItem(id) { return allItems().find(i => i.id === id); }

function paintSections() {
  const box = $('#sections'); if (!box) return;
  if (!S.data) { box.innerHTML = `<div class="card pad row"><span class="spin"></span><span class="muted">正在读卡上的界面…</span></div>`; return; }
  const reverted = allItems().find(i => i.reverted);
  box.innerHTML = (reverted ? `<div class="banner"><div><strong>大气层开机画面被还原了</strong><span class="small muted">多半是换包时被新的 package3 覆盖了。可以把上次的图重新写进去。</span></div>
      <button class="btn" id="forget">不用了</button><button class="btn pri" id="reapply">重新写入</button></div>` : '')
    + S.data.sections.map(sec => {
      const icons = sec.items.filter(i => i.shape === 'square'), acts = sec.items.filter(i => i.shape === 'action');
      const wide = sec.items.filter(i => i.shape !== 'square' && i.shape !== 'action');
      return `<div class="sec">${esc(sec.title)}<span>${esc(sec.desc)}</span></div>
        ${wide.length ? `<div class="grid">${wide.map(tile).join('')}</div>` : ''}
        ${icons.length ? `<div class="grid sq">${icons.map(tile).join('')}</div>` : ''}
        ${acts.map(actRow).join('')}`;
    }).join('');
  $$('.scr', box).forEach(b => b.onclick = () => { const item = findItem(b.dataset.id); if (item && item.ok) openEditor(item); });
  $$('[data-act]', box).forEach(b => b.onclick = () => restoreDefault(findItem(b.dataset.act)));
  $$('[data-undo]', box).forEach(b => b.onclick = () => { const item = findItem(b.dataset.undo); if (item) undoRecord(item.last, item.title); });
  if (reverted) {
    $('#reapply').onclick = reapplySplash;
    $('#forget').onclick = async () => { await api.forget_splash(S.card.path); load(false); };
  }
  allItems().forEach(i => paintThumb(i.id));
}

function tile(item) {
  if (item.new) return `<button class="scr add" data-id="${esc(item.id)}">${ic('spark', 26)}<strong>${esc(item.title)}</strong><span class="d">${esc(item.desc)}</span></button>`;
  const tag = item.tag ? `<span class="tag ${esc(item.tag.kind || '')}">${esc(item.tag.text)}</span>` : '';
  const off = !item.ok;
  return `<button class="scr ${item.shape} ${off ? 'off' : ''}" data-id="${esc(item.id)}" ${off ? `title="${esc(item.reason)}" aria-disabled="true"` : ''}>
    <div class="shot ${item.shape === 'square' ? 'checker' : ''}"></div>
    <div><strong title="${esc(item.title)}">${esc(item.title)}</strong><span class="d" title="${esc(item.desc)}">${esc(off ? item.reason : item.desc)}</span></div>
    <div class="row">${tag}${item.notes.length && !off ? `<span class="tag" title="${esc(item.notes.join('\n'))}">说明</span>` : ''}</div></button>`;
}

/* 不换图的操作（恢复系统默认主题）：一行说明加按钮 */
function actRow(item) {
  const tag = item.tag ? `<span class="tag ${esc(item.tag.kind || '')}">${esc(item.tag.text)}</span>` : '';
  return `<div class="card act"><div><strong>${esc(item.title)}</strong><span class="small muted">${esc(item.ok ? item.desc : item.reason)}</span></div>${tag}
    ${item.last ? `<button class="btn txt" data-undo="${esc(item.id)}">撤销上次恢复</button>` : ''}
    <button class="btn" data-act="${esc(item.id)}" ${item.ok ? '' : 'disabled'}>恢复默认…</button></div>`;
}

async function restoreDefault(item) {
  if (!item || !item.ok || S.job) return;
  if (!await ask({ title: '恢复系统默认主题？', danger: true, ok: '恢复默认',
    body: `会删掉 NXThemes Installer 装到系统上的 ${item.files} 个文件，主机重启后主菜单、锁屏等界面变回系统自带的样子。<p style="margin-top:8px">卡上 themes 文件夹里的主题不受影响，之后还能重新安装；删掉的文件也会备份，可以在「修改记录」里撤销。</p>` })) return;
  S.job = true;
  let r;
  try { r = await api.apply(S.card.path, item.id, {}); }
  finally { S.job = false; }
  if (r.error) { tell('没能恢复', esc(r.error)); return; }
  toast(`已恢复系统默认主题（${r.record.detail}），重启主机后生效`);
  await afterChange();
}

function paintThumb(id) {
  const shot = $(`.scr[data-id="${CSS.escape(id)}"] .shot`); if (!shot) return;
  const item = findItem(id), t = S.thumbs.get(id);
  if (item && item.soon) { shot.innerHTML = `<span class="ph">${ic('clock', 22)}</span>`; return; }
  if (item && !item.ok && !item.file) { shot.innerHTML = `<span class="ph">${ic('x', 20)}</span>`; return; }
  if (!t) { shot.classList.add('load'); shot.innerHTML = ''; return; }
  shot.classList.remove('load');
  shot.innerHTML = t.src ? `<img src="${t.src}" alt="">` : `<span class="ph">${esc(t.empty || '')}</span>`;
}

async function reapplySplash() {
  if (S.job) return;
  S.job = true;
  try {
    const r = await api.reapply_splash(S.card.path);
    if (r.error) { tell('没能写入', esc(r.error)); return; }
    toast('已重新写入大气层开机画面');
  } finally { S.job = false; }
  await afterChange();
}

async function ejectCard() {
  const r = await api.eject(S.card.path);
  if (r.ok) { toast(r.message); S.notice = '存储卡已弹出，可以拔下来了。'; reset(); }
  else tell('没能弹出', esc(r.message));
}
