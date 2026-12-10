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
const STEP = 256 * 1048576;        // 滑杆一格 256 MB
const DOT = { emummc: 'c-emummc', emufile: 'c-emummc', linux: 'c-linux', android: 'c-android' };
/* 卡上所有分区：放文件的空间自动算；虚拟系统可以调大小；能删的可以删（大小调成 0）。
   S.sys 关着时（改动系统的功能放到以后的「系统工具」）只列出来，原样搬，不能调也不能删。
   t 是 check 的结果，sizes 是现在选的（id → 字节），onChange(新的 sizes) 由页面去重新检查 */
function partsList(t, sizes, onChange) {
  const rows = t.parts.map(g => {
    const gone = !g.new_bytes, changed = g.new_bytes !== g.bytes;
    let sub = S.sys ? `原来 ${gb(g.bytes)}` : '原样搬过去';
    if (g.resizable && S.sys) sub += ` · 系统空间用了 ${gb(g.user_used)}`;
    if (g.kind === 'emufile') sub += ' · 在放文件的空间里';
    if (!S.sys) return `<div class="pr"><div class="hd"><span class="dot ${DOT[g.kind]}"></span>
      <div class="tt"><strong>${esc(g.label)}</strong><span>${sub}</span></div><span class="v">${gb(g.new_bytes)}</span></div></div>`;
    const min = g.resizable ? Math.ceil(g.min_bytes / STEP) * STEP : 0, max = g.resizable ? Math.max(min, Math.floor(g.max_bytes / STEP) * STEP, g.bytes) : 0;
    const slider = g.resizable && !gone ? `<div class="sz"><input class="range" type="range" min="${min}" max="${max}" step="${STEP}" value="${g.new_bytes}" aria-label="${esc(g.label)}的大小" ${max <= min ? 'disabled' : ''}>
      <div class="ends"><span>最小 ${gb(min)}</span><span>最大 ${gb(max)}</span></div></div>` : '';
    const hint = !g.resizable && !gone && (g.kind === 'emummc' || g.kind === 'emufile')
      ? `<div class="hint">要调整大小，需要这台机器的密钥：在 hekate 里选 Payloads → Lockpick_RCM 导出一次，卡上会多出 switch/prod.keys。${g.reason ? '<br>' + esc(g.reason) : ''}</div>`
      : !g.resizable && !gone && g.reason ? `<div class="hint">${esc(g.reason)}</div>` : '';
    const acts = [changed && !gone ? '<button class="btn txt" data-act="reset">恢复原大小</button>' : '',
      g.deletable ? (gone ? '<button class="btn txt" data-act="keep">保留</button>' : '<button class="btn txt red" data-act="del">删除</button>') : ''].join('');
    return `<div class="pr ${gone ? 'gone' : ''}" data-id="${esc(g.id)}"><div class="hd"><span class="dot ${DOT[g.kind]}"></span>
      <div class="tt"><strong>${esc(g.label)}</strong><span>${sub}</span></div>
      <span class="v ${gone ? 'del' : ''}" data-v>${gone ? '将删除' : gb(g.new_bytes)}</span><span class="acts">${acts}</span></div>${slider}${hint}</div>`;
  }).join('');
  const html = `<div class="sec">分区 <span>· ${S.sys ? '虚拟系统可以调大小，分区可以删除' : '全部原样搬到新卡'}</span></div><div class="card pl">
    <div class="pr"><div class="hd"><span class="dot c-fat"></span><div class="tt"><strong>放文件的空间（FAT32）</strong><span>剩下的空间都给它</span></div><span class="v">${gb(t.fat_bytes)}</span></div></div>${rows}</div>`;
  const bind = root => $$('.pr[data-id]', root).forEach(row => {
    const id = row.dataset.id, g = t.parts.find(x => x.id === id), input = $('.range', row);
    const set = value => { const next = { ...sizes, [id]: value }; if (value === g.bytes) delete next[id]; onChange(next); };
    if (input) {
      paintRange(input);
      input.oninput = () => { paintRange(input); $('[data-v]', row).textContent = gb(+input.value); };
      input.onchange = () => set(+input.value);
    }
    $$('[data-act]', row).forEach(b => b.onclick = () => set(b.dataset.act === 'del' ? 0 : g.bytes));
  });
  return { html, bind };
}
function paintRange(input) { input.style.setProperty('--fill-to', (input.max > input.min ? (input.value - input.min) / (input.max - input.min) * 100 : 0) + '%'); }
/* 开始前的确认：列出改了什么，删掉的用红字 */
function changesText(t) {
  const items = t.parts.filter(g => g.new_bytes !== g.bytes).map(g => !g.new_bytes
    ? `<li class="d">删除 ${esc(g.label)}（${gb(g.bytes)}），里面的东西会丢失</li>` : `<li>${esc(g.label)}：${gb(g.bytes)} → ${gb(g.new_bytes)}</li>`);
  return items.length ? `<ul class="chg">${items.join('')}</ul>` : '';
}
function viewTarget(pg) {
  const i = S.info, t = S.target, c = t.target, staged = S.src.kind === 'stage';
  const delta = t.fat_bytes - i.fat_bytes;
  const list = partsList(t, S.sizes, async sizes => {
    const r = await api.check(S.src, c.number, sizes);
    if (r.error) { toast(r.error); draw(true); return; }
    S.sizes = sizes; S.target = r; draw(true);
  });
  pg.innerHTML = `<h1>确认新卡</h1>
    ${staged ? '' : `<div class="card box"><h3>旧卡 <span class="small muted" style="font-weight:400">${esc(i.name)} · ${gb(i.size)}</span></h3>${storage(i.size, i.files.bytes, i.fat_bytes, i.extras)}</div><div class="arrowdown">${ic('arrow', 20)}</div>`}
    <div class="card box"><h3>新卡 <span class="small muted" style="font-weight:400">${esc(c.name)} · ${cardLine(c)}</span></h3>${storage(c.size, t.files_bytes, t.fat_bytes, t.extras)}
      <p class="small muted">放文件的空间${delta >= 0 ? '多出' : '减少'} ${gb(Math.abs(delta))}。</p></div>
    ${t.parts.length ? list.html : ''}
    <div class="warn">${ic('lock', 18)}<div><b>新卡上现有的内容会全部清除。</b>请确认上面这张是新卡。${staged ? '' : '旧卡不会被改动。'}</div></div>
    <div class="row"><button class="btn pri big" id="go">开始换卡</button><span class="small faint">${S.opts.verify ? '写完会把每个文件再核对一遍。' : '写完不核对文件，可以在设置里打开。'}</span></div>`;
  list.bind(pg);
  $('#go').onclick = async () => {
    if (!await ask({ title: `清除 ${esc(c.name)} 并开始？`, body: `${cardLine(c)} 上现有的内容会全部清除，这一步不能撤销。${changesText(t)}`, ok: '清除并开始', danger: true })) return;
    const r = await api.start_write(S.src, c.number, c.size, S.sizes);
    if (r.error) { tell('现在开始不了', esc(r.error)); return; }
    runJob(r.steps, '写入新卡', '请不要拔出存储卡。', moveEnded);
  };
}
