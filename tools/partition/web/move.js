/* 换卡页：选旧卡 → 看旧卡、选去处 → 确认新卡 → 写入；只有一个读卡器时先存到电脑。 */

VIEW.move = pg => S.running ? viewRun(pg) : ({ old: viewOld, loading: viewLoading, info: viewInfo, target: viewTarget, saved: viewSaved, done: viewDone }[S.phase](pg));

function cardList(cards, emptyTitle, emptyText) {
  if (!cards.length) return `<div class="card empty"><div class="slot">${ic('sd', 44)}</div><div><h3>${emptyTitle}</h3><p class="muted" style="margin-top:4px">${emptyText}</p></div></div>`;
  return `<div class="card">${cards.map(c => `<button class="pick" data-n="${c.number}"><span class="gi">${ic('sd')}</span><div style="flex:1"><strong style="font-weight:500">${esc(c.name)}</strong><div class="small muted">${cardLine(c)}</div></div>${ic('chev', 16, 'faint')}</button>`).join('')}</div>`;
}
function savedCard() {
  const s = S.stage && S.stage.saved;
  if (!s) return '';
  const at = new Date(s.saved_at * 1000), when = `${at.getMonth() + 1} 月 ${at.getDate()} 日 ${String(at.getHours()).padStart(2, '0')}:${String(at.getMinutes()).padStart(2, '0')}`;
  return `<div class="sec">存在电脑上的旧卡</div><div class="card"><div class="li"><div><strong>${esc(s.name)}</strong><span class="d">${when} 保存 · ${gb(s.copy_bytes)} · ${fmt(s.files.files)} 个文件</span></div><button class="btn" id="drop">删除</button><button class="btn pri" id="resume">写入新卡</button></div></div>`;
}
function bindSaved() {
  if (!$('#resume')) return;
  $('#resume').onclick = () => { S.src = { kind: 'stage' }; S.info = S.stage.saved; S.phase = 'saved'; draw(); };
  $('#drop').onclick = async () => {
    if (!await ask({ title: '删除存在电脑上的旧卡内容？', body: `会释放 ${gb(S.stage.saved.copy_bytes)}。旧卡本身不受影响。`, ok: '删除', danger: true })) return;
    S.stage = await api.discard(); draw(true);
  };
}
async function viewOld(pg) {
  pg.innerHTML = `<h1>换卡</h1><p class="lead">把旧卡上的全部内容搬到新卡，包括虚拟系统。旧卡不会被改动。</p>
    <span id="sv"></span>
    <div class="sec">选择旧卡</div>
    ${cardList(S.cards, S.notice ? esc(S.notice) : '正在等待存储卡…', '把旧卡插到电脑上，会自动出现在这里。')}`;
  $$('.pick', pg).forEach(b => b.onclick = () => pickOld(S.cards.find(c => c.number === +b.dataset.n)));
  S.stage = await api.stage();
  if ($('#sv') && S.phase === 'old') { $('#sv').outerHTML = savedCard(); bindSaved(); }
}
function viewLoading(pg) {
  pg.innerHTML = `<h1>换卡</h1><div class="card empty"><span class="busy"></span><div><h3>正在读取这张卡…</h3><p class="muted" style="margin-top:4px">要数一遍卡上的文件，文件多的话需要一会儿。</p></div></div>`;
}
function oldBox(i) {
  return `<div class="card box"><div class="dev"><span class="ico">${ic('sd', 22)}</span><div><strong>${esc(i.name)}</strong><span class="small muted">${i.size ? gb(i.size) : ''}${i.letter ? ' · ' + esc(i.letter.replace('\\', '')) : ''}</span></div></div>
    ${storage(i.size, i.files.bytes, i.fat_bytes, i.extras)}
    <dl class="kv"><dt>文件</dt><dd>${fmt(i.files.files)} 个，${gb(i.files.bytes)}</dd><dt>虚拟系统</dt><dd>${emuText(i)}</dd><dt>新卡至少要</dt><dd>${gb(i.min_bytes)}</dd></dl></div>`;
}
function viewInfo(pg) {
  const i = S.info, st = S.stage, others = S.cards.filter(c => c.number !== S.src.number), enough = stageOk(i, st);
  pg.innerHTML = `<h1>旧卡</h1>${oldBox(i)}
    <div class="sec">搬到新卡</div>
    ${cardList(others, '把新卡插到另一个读卡器上', '会自动出现在这里。新卡上现有的内容会被清除。')}
    <div class="sec">只有一个读卡器</div>
    <div class="card"><div class="li"><div><strong>先存到电脑，再换上新卡</strong><span class="d">需要 ${gb(stageNeed(i, st))}，这个位置还剩 ${gb(st.free)}</span><span class="d mono">${esc(st.dir)}</span>${stageWarn(i, st)}</div><button class="btn" id="chdir">更改…</button><button class="btn pri" id="save" ${enough ? '' : 'disabled'}>存到电脑</button></div></div>`;
  $$('.pick', pg).forEach(b => b.onclick = () => pickTarget(others.find(c => c.number === +b.dataset.n)));
  $('#chdir').onclick = async () => { const r = await api.pick_stage_dir(); if (!r.cancelled) { S.stage = r; draw(true); } };
  $('#save').onclick = async () => {
    if (st.saved && !await ask({ title: '电脑上已经存着一张旧卡', body: `${esc(st.saved.name)} 的内容会被这次的替换掉。`, ok: '替换', danger: true })) return;
    const r = await api.start_save(S.src.number);
    if (r.error) { tell('现在开始不了', esc(r.error)); return; }
    runJob(r.steps, '把旧卡存到电脑', '请不要拔出旧卡。', moveEnded);
  };
}
const DOT = { emummc: 'c-emummc', emufile: 'c-emummc', linux: 'c-linux', android: 'c-android' };
/* 卡上 FAT32 后面的分区：都原样搬到新卡，放文件的空间自动算。t 是 check 的结果 */
function partsList(t) {
  const rows = t.parts.map(g => `<div class="pr"><div class="hd"><span class="dot ${DOT[g.kind]}"></span>
      <div class="tt"><strong>${esc(g.label)}</strong>${g.kind === 'emufile' ? '<span>在放文件的空间里</span>' : ''}</div><span class="v">${gb(g.bytes)}</span></div></div>`).join('');
  return `<div class="sec">分区 <span>· 原样搬到新卡</span></div><div class="card pl">
    <div class="pr"><div class="hd"><span class="dot c-fat"></span><div class="tt"><strong>放文件的空间（FAT32）</strong><span>剩下的空间都给它</span></div><span class="v">${gb(t.fat_bytes)}</span></div></div>${rows}</div>`;
}
function viewTarget(pg) {
  const i = S.info, t = S.target, c = t.target, staged = S.src.kind === 'stage';
  const delta = t.fat_bytes - i.fat_bytes;
  pg.innerHTML = `<h1>确认新卡</h1>
    ${staged ? '' : `<div class="card box"><h3>旧卡 <span class="small muted" style="font-weight:400">${esc(i.name)} · ${gb(i.size)}</span></h3>${storage(i.size, i.files.bytes, i.fat_bytes, i.extras)}</div><div class="arrowdown">${ic('arrow', 20)}</div>`}
    <div class="card box"><h3>新卡 <span class="small muted" style="font-weight:400">${esc(c.name)} · ${cardLine(c)}</span></h3>${storage(c.size, t.files_bytes, t.fat_bytes, t.extras)}
      <p class="small muted">放文件的空间${delta >= 0 ? '多出' : '减少'} ${gb(Math.abs(delta))}。</p></div>
    ${t.parts.length ? partsList(t) : ''}
    <div class="warn">${ic('lock', 18)}<div><b>新卡上现有的内容会全部清除。</b>请确认上面这张是新卡。${staged ? '' : '旧卡不会被改动。'}</div></div>
    <div class="row"><button class="btn pri big" id="go">开始换卡</button><span class="small faint">${S.opts.verify ? '写完会把每个文件再核对一遍。' : '写完不核对文件，可以在设置里打开。'}</span></div>`;
  $('#go').onclick = async () => {
    if (!await ask({ title: `清除 ${esc(c.name)} 并开始？`, body: `${cardLine(c)} 上现有的内容会全部清除，这一步不能撤销。`, ok: '清除并开始', danger: true })) return;
    const r = await api.start_write(S.src, c.number, c.size);
    if (r.error) { tell('现在开始不了', esc(r.error)); return; }
    runJob(r.steps, '写入新卡', '请不要拔出存储卡。', moveEnded);
  };
}
