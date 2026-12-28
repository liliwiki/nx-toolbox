/* 更新页：存储卡、整合包、开始更新、进度、完成。文件分组在 groups.js */

/* ---------- 更新页 ---------- */
VIEW.update = pg => {
  if (S.phase === 'empty') {
    pg.innerHTML = `${pageHead('换包', '插上 Switch 的存储卡，其余的交给它。')}
    <div class="card empty"><div class="slot">${ic('sd', 48)}</div><div><h3>${S.notice ? esc(S.notice) : '正在等待存储卡…'}</h3><p class="muted" style="margin-top:4px">${S.notice ? '正在等待存储卡…' : '会自动识别，不用点刷新。'}</p></div>
      <button class="btn" id="manual">手动选择文件夹…</button></div>
    ${S.cards.length ? `<div class="sec">检测到的存储卡</div><div class="card">${S.cards.map((c, i) => `<button class="pick" data-i="${i}">${tile('sd', '#0a84ff')}<div style="flex:1"><strong style="font-weight:500">${esc(c.label)}</strong><div class="small muted">${esc(c.letter)}${c.place ? ` · ${esc(c.place)}` : ''} · ${esc(c.fs)}${c.ams ? ` · 大气层 ${c.ams}` : ''}</div></div><span class="small faint">已用 ${c.used_gb} / ${c.total_gb} GB</span>${ic('chev', 16)}</button>`).join('')}</div>` : ''}
    <div class="sec">怎么把卡连到电脑</div>
    <div class="card pad"><div class="how">
      <div><b>1</b><p><strong>hekate 挂载：</strong>关机后按住音量减再按电源进入 hekate，用数据线连电脑，点「工具」「USB 工具」「SD 卡」。</p></div>
      <div><b>2</b><p><strong>读卡器：</strong>拔出存储卡，插进读卡器。</p></div>
      <div><b>3</b><p><strong>特斯拉菜单：</strong>菜单里有「SD 卡挂载」的话，挂载后直接连电脑。</p></div></div></div>`;
    $('#manual').onclick = pickFolder;
    $$('.pick', pg).forEach(b => b.onclick = () => pick(S.cards[+b.dataset.i]));
    return;
  }
  const c = S.card;
  pg.innerHTML = `<div class="hero" id="hero"></div>
    <div class="card dev">${tile('sd', '#0a84ff')}<div class="who"><strong>${esc(c.label)}</strong><span class="small muted">${esc(c.letter)}${c.fs ? ' · ' + esc(c.fs) : ''}</span>${c.place ? `<span class="small muted" style="display:block">${esc(c.place)}</span>` : ''}<span class="small muted" style="display:block" id="emu" hidden></span></div>
      <div class="use"><div class="meter"><b id="mt"></b></div><div class="small faint" style="margin-top:4px" id="mtt"></div></div>
      <button class="btn" id="ej2">${ic('eject', 15)}安全弹出</button><button class="btn" id="chg">换一张卡</button></div>
    <div id="groups" style="display:contents"></div>`;
  paintDevice();
  $('#chg').onclick = () => { if (S.job) return; S.skip = S.card.path; reset(); };
  $('#ej2').onclick = ejectCard;
  paintGroups();
  if (S.phase === 'done') paintDone(); else paintHero();
};

/* 存储卡那一栏的已用和剩余空间，还有虚拟系统的版本（认不出来就不显示） */
function paintDevice() {
  const c = S.card, el = $('#mtt'); if (!el || !c) return;
  const text = `可用 ${c.free_gb} GB，共 ${c.total_gb} GB`, pct = c.total_gb ? Math.round(c.used_gb / c.total_gb * 100) : 0;
  if (el.textContent !== text) el.textContent = text;
  const emu = $('#emu'), now = S.emu && S.emu.version;
  emu.hidden = !now; emu.textContent = now ? `虚拟系统 ${now}` : '';
  requestAnimationFrame(() => requestAnimationFrame(() => $('#mt') && ($('#mt').style.width = pct + '%')));
}

/* 这次做的是什么（安装、更新、重装、清理）由后端的计划决定（plan.mode，见 core/plan.py），这里只管各处怎么说 */
const MODE = {
  install:   { eyebrow: '可以安装', go: v => `安装 ${v}`, ask: '确认安装到这个位置？', ok: '开始安装', okDel: '清掉并安装', doing: '正在安装', again: '再安装一次', done: v => `已安装大气层 ${v}` },
  update:    { eyebrow: '可以更新', go: v => `更新到 ${v}`, ask: '确认更新这个位置？', ok: '开始更新', okDel: '清掉并更新', doing: '正在更新', again: '再更新一次', done: v => `已更新到大气层 ${v}` },
  reinstall: { eyebrow: '卡上已经是这个版本，可以重装', go: v => `重新安装 ${v}`, ask: '确认重装这个位置？', ok: '开始重装', okDel: '清掉并重装', doing: '正在重装', again: '再重装一次', done: v => `已重装大气层 ${v}` },
  clean:     { eyebrow: '只清理', go: () => '开始清理', ask: '确认清理这个位置？', ok: '开始清理', okDel: '开始清理', doing: '正在清理', again: '', done: () => '清理完成' },
  extras:    { eyebrow: '只装下载内容', go: () => '安装下载内容', ask: '确认把下载内容装到这个位置？', ok: '开始安装', okDel: '开始安装', doing: '正在安装下载内容', again: '再安装一次', done: () => '下载内容已装好' },
};
/* "，再加上 N 项附加功能" */
/* 附加功能那一句：只装下载内容时是「装上 A、B」，跟着换包时是「，附加功能：A、改回你改过的 N 项设置」 */
const extrasLine = (list, only) => list && list.length ? `${only ? '装上 ' : '，附加功能：'}${list.map(esc).join('、')}` : '';
/* "清掉 N 个旧文件，装入 M 个新文件"：没有要清的就不提清理；ids 给数字滚动用 */
function countLine(del, ins, has, ids) {
  const b = (cls, id, v) => ids ? `<b class="${cls}" id="${id}"></b>` : `<b>${fmt(v)}</b>`;
  return [del || !has ? `清掉 ${b('d', 'n-d', del)} 个旧文件` : '', has ? `装入 ${b('i', 'n-i', ins)} 个${del ? '新' : ''}文件` : ''].filter(Boolean).join('，');
}

/* 整合包的大气层还不支持虚拟系统现在的版本 */
const tooNew = () => S.emu && S.emu.too_new && (S.source.kind === 'online' || S.source.kind === 'local');
function paintHero() {
  const h = $('#hero'); if (!h || S.phase !== 'ready') return;
  $('#page').classList.remove('locked');
  if ($('#ej2')) $('#ej2').hidden = false;
  const c = S.card, s = S.source, t = S.plan ? S.plan.totals : null, has = s.kind === 'online' || s.kind === 'local';
  const srcName = S.sourceBusy ? '读取中…' : has ? esc(s.name) : '不安装';
  const mode = S.plan ? S.plan.mode : null, m = MODE[mode];     // 计划还没算出来时 m 是空的
  let head;
  if (S.sourceBusy) head = `<div class="eyebrow">正在读取整合包的内容…</div><h1 data-nav="换包">大气层 ${c.ams || ''}</h1><p class="lead">只读取文件清单，不会下载整个包。</p>`;
  else if (has) head = `<div class="eyebrow">${m ? m.eyebrow : '正在检查这张卡…'}</div>
      <h1 class="ver" data-nav="换包">大气层 ${mode === 'update' ? `<span class="old">${c.ams}</span>${ic('arrow', 26)}` : ''}<span>${s.ams || '新版本'}</span></h1>
      <p class="lead">${s.hos ? `支持系统 ${s.hos} 及以下，` : ''}${fmt(s.files)} 个文件，${s.mb} MB${s.downloaded ? '，已经下载好了' : ''}。</p>`;
  else if (s.error) head = `<div class="eyebrow warn">读不到在线整合包</div><h1 data-nav="换包">大气层 ${c.ams || ''}</h1><p class="lead sel">${esc(s.error)}</p>`;
  else if (mode === 'extras') head = `<div class="eyebrow">${m.eyebrow}</div><h1>安装下载内容</h1><p class="lead">不安装整合包，只装「附加功能」里勾选的下载内容。</p>`;
  else head = `<div class="eyebrow">只清理</div><h1>清理这张卡</h1><p class="lead">不安装整合包，只按下面的勾选清掉文件${t && t.extras ? '，再装上勾选的下载内容' : ''}。</p>`;
  const goText = has ? (m ? m.go(s.ams || '新版本') : '请稍候') : s.error ? '重试' : (m || MODE.clean).go();
  const warn = !c.looks_like_sd ? '这个位置不像 Switch 存储卡，请确认选对了'
    : S.plan && !S.plan.card_mode ? '这里不是可移动存储卡，只写入整合包里的文件，不清理别的' : '';
  h.innerHTML = `<div class="head"><div class="head-t">${warn ? `<div class="eyebrow warn">${warn}</div>` : ''}${head}
    ${tooNew() && !S.sourceBusy ? `<p class="lead warn">你的虚拟系统是 ${S.emu.version}，这个整合包还不支持，换了很可能进不去。</p>` : ''}
    ${t ? `<p class="sumline">${mode === 'extras' ? extrasLine(S.plan.extras, true) : countLine(t.delete, t.install, has, true) + extrasLine(S.plan.extras)}。${t.delete ? '白名单里的内容保留。' : ''}</p>` : ''}
    <div class="row" id="act"><button class="btn pri big" id="go" data-main ${S.sourceBusy || !t || (!s.error && !t.delete && !t.install && !t.extras) ? 'disabled' : ''}>${goText}</button>
      <button class="src" id="src" data-menu aria-haspopup="true">整合包：${srcName}${ic('down', 14)}</button><button class="btn txt" id="rules" ${S.plan ? '' : 'disabled'}>规则</button></div>
    ${t && !t.backup ? '' : `<label class="row small muted" id="snaprow" style="gap:8px;cursor:pointer"><button class="cb" role="checkbox" aria-checked="${!!S.opts.snapshot}" id="snap" aria-label="先创建快照">${ic('check', 13, 'ck')}</button><span>先创建快照${t && t.snapshot_mb ? `，约 ${t.snapshot_mb} MB` : ''}。被清掉和被覆盖的文件之后可以恢复</span></label>`}</div>${appIcon(TOOL_ICON)}</div>
    <div class="menu" id="srcm">
      <button class="mi" data-s="online"><i>${s.kind === 'online' ? '✓' : ''}</i>在线最新</button>
      <button class="mi" data-s="local"><i>${s.kind === 'local' ? '✓' : ''}</i>选择本地压缩包…</button>
      <button class="mi" data-s="none"><i>${!has && !s.error ? '✓' : ''}</i>不安装，只清理</button></div>`;
  if (t) { for (const [id, v] of [['n-d', t.delete], ['n-i', t.install]]) { const n = $('#' + id); if (n) { n._v = paintHero.last?.[id] ?? v; num(n, v); } } paintHero.last = { 'n-d': t.delete, 'n-i': t.install }; }
  $('#go').onclick = () => s.error && !has ? loadSource('online') : start();
  $('#rules').onclick = openRules;
  if ($('#snap')) $('#snap').onclick = async e => { const b = e.currentTarget, on = b.getAttribute('aria-checked') !== 'true'; b.setAttribute('aria-checked', on); S.opts = await api.set_option('snapshot', on); };
  $('#src').onclick = e => { const m = $('#srcm'), b = e.currentTarget; m.style.top = (b.offsetTop + b.offsetHeight + 6) + 'px'; m.style.left = b.offsetLeft + 'px'; m.classList.toggle('show'); };
  $$('#srcm .mi').forEach(b => b.onclick = () => { $('#srcm').classList.remove('show'); loadSource(b.dataset.s); });
}

function pillRun(stage) {
  for (const el of $$('.grp')) {
    const p = el.querySelector('.pill'), c = el.dataset.c;
    let cls = c, text = p.dataset.t, busy = false;
    if (c === 'keep') text = stage === 'done' ? '已保留' : '保留';
    else if (stage === 'wait') { cls = 'wait'; text = '等待中'; }
    else if (stage === 'clean') { busy = true; text = '清理中'; }
    else if (stage === 'install' || stage === 'done') text = c === 'del' ? '已清除' : '已处理';
    p.className = 'pill ' + cls + (busy ? ' busy' : ''); p.textContent = text;
  }
}

async function start() {
  const plan = S.plan, has = S.source.kind === 'online' || S.source.kind === 'local', t = plan.totals;
  await loadEmu();                                 // 刚插上就点了开始：等版本读出来，该提醒的不漏掉
  if (!S.card || S.phase !== 'ready' || S.plan !== plan) return;
  const m = MODE[plan.mode], snap = S.opts.snapshot && t.backup;
  const off = plan.groups.filter(g => g.kind !== 'clear' && !g.fixed && g.checked !== 'true').map(g => g.name);
  const lost = plan.groups.find(g => g.id === 'unknown' && g.checked !== 'true' && !g.fixed);
  const c = S.card, where = `<span class="mono sel">${esc(c.letter)}</span> ${esc(c.label)}${c.total_gb ? `（${c.total_gb} GB，已用 ${c.used_gb} GB）` : ''}${c.place ? `<br>${esc(c.place)}。只动这个分区里的文件，正版系统不受影响。` : ''}`;
  // 每次开始前都确认一遍位置和数量，免得选错了盘
  const ok = await ask({ title: m.ask, danger: true, ok: t.delete ? m.okDel : m.ok,
    body: `位置：${where}<br>${plan.card_mode ? '' : '这里不是可移动存储卡，只覆盖整合包里的文件，白名单以外的也不清理。<br>'}`
      + `${tooNew() ? `<b style="color:var(--red)">虚拟系统现在是 ${S.emu.version}，这个整合包最高支持 ${S.source.hos}，换完很可能进不去虚拟系统。</b>建议等整合包更新了再换。<br>` : ''}`
      + `会${plan.mode === 'extras' ? extrasLine(plan.extras, true) : countLine(t.delete, t.install, has, false) + extrasLine(plan.extras)}。`
      + `${lost ? `<br>其中有<b>认不出来的软件</b>（${lost.checked === 'mixed' ? lost.text : `${lost.count} 项`}），可能是很小的游戏，想留的先在列表里勾上。` : ''}`
      + `${off.length && t.delete ? `<br>没有全部保留：<b>${off.join('、')}</b>。` : ''}${!has && t.delete ? '<br>大气层本身也会被清掉，之后要再装一次整合包才能开机。' : ''}`
      + `${S.source.downloaded ? '<br>整合包已经下载好了，不用再下载。' : ''}`
      + `${!t.backup ? '' : `<br>${snap ? '会先创建快照，之后可以恢复。' : `<span style="color:var(--red)">没有开快照，${t.delete ? '清掉' : '覆盖'}后无法恢复。</span>`}`}` });
  if (!ok) return;
  const r = await api.start(S.card.path, plan.totals.delete);
  if (r.error) { tell('没有开始', esc(r.error)); if (r.replan) loadPlan(); return; }
  S.phase = 'run'; cardBusy(); $('#page').classList.add('locked'); $('#srcm')?.classList.remove('show'); $('#snaprow')?.remove();
  $('#act').outerHTML = `<div class="prog" id="prog"><div class="row"><strong id="pl">准备中</strong><span class="sp"></span><span class="small muted" id="ps" style="font-variant-numeric:tabular-nums"></span></div><div class="pbar"><b id="pb"></b></div><div class="row now"><div class="path" id="px"></div>${ETA}</div><div class="row"><button class="btn" id="stop">停止</button><span class="small faint">请不要拔出存储卡。</span></div></div>`;
  const eyebrow = $('#hero .eyebrow:not(.warn)'); if (eyebrow) eyebrow.textContent = m.doing;
  // 停下来或失败时，卡上是什么情况、怎么补救
  const hurt = t.delete ? '旧文件已经清掉一部分' : '文件已经写入一部分';
  const fix = [m.again ? `可以${m.again}` : '', snap ? '在「快照」里恢复' : ''].filter(Boolean).join('，或者');
  let danger = false;
  $('#stop').onclick = async () => {
    if (!danger) { api.stop(); return; }
    await api.pause(true);
    const sure = await ask({ title: '现在停止？', danger: true, ok: '仍然停止', cancel: '继续', body: `${hurt}，现在停止的话卡上的大气层可能不完整，Switch 可能开不了机。${fix ? fix + '。' : ''}` });
    sure ? await api.stop() : await api.pause(false);
  };
  pillRun('wait');
  const state = await follow(st => {
    const name = st.steps[st.step] || '';
    danger = st.danger;
    $('#pl').textContent = `${name}（第 ${st.step + 1} 步，共 ${st.steps.length} 步）`;
    $('#pb').style.transform = `scaleX(${(st.step + st.frac) / st.steps.length})`;
    $('#ps').textContent = st.detail; $('#px').textContent = st.path; showEta(st);
    pillRun(name === STEP_CLEAN ? 'clean' : name === STEP_INSTALL || name === STEP_VERIFY || name === STEP_EXTRAS ? 'install' : 'wait');
  });
  if (state.error || state.cancelled) {
    const fresh = await api.card(S.card.path); if (fresh.card) S.card = fresh.card;
    const kept = (await api.source()).downloaded;     // 下载好的整合包留着，重试不用再下
    S.phase = 'ready'; S.plan = null; draw(); loadPlan();
    const keptText = kept ? '整合包已经下载好了，重试不用再下载。' : '';
    if (state.error) tell('没有完成', `${esc(state.error)}<br><br>${state.danger ? `卡上的文件已经改动了一部分。${fix ? fix + '。' : ''}` : '存储卡没有被改动。'}${keptText ? '<br>' + keptText : ''}`);
    else toast(state.danger ? `已停止。${hurt}${fix ? '，' + fix : ''}` : `已停止，存储卡没有被改动。${keptText}`);
    return;
  }
  S.done = state.result; if (state.result.card) S.card = state.result.card;
  S.phase = 'done'; S.plan = null; S.lazy.clear(); S.openDirs.clear(); $('#page').classList.remove('locked');
  paintDone(); paintDevice(); paintGroups(); loadPlan(); loadExtras();     // 换包改了设置，附加功能里也要跟着变
}

/* 不换包也能弹出：只进来改了设置、装了下载内容的时候用 */
async function ejectCard(e) {
  const b = e.currentTarget, c = S.card;
  if (S.job || !c) return;
  b.disabled = true; b.textContent = '正在弹出…';
  const r = await ejectFlow(force => api.eject(c.path, force));
  if (r.ok) { S.notice = `${r.message}，可以拔出存储卡了。`; reset(); return; }
  b.disabled = false; b.innerHTML = ic('eject', 15) + '安全弹出';
  if (!r.cancelled) tell('没有弹出', esc(r.message));
}

function paintDone() {
  const h = $('#hero'), d = S.done, c = S.card;
  if ($('#ej2')) $('#ej2').hidden = true;      // 完成页有自己的大「安全弹出」
  h.innerHTML = pageHead(MODE[d.mode].done(d.ams || c.ams || ''),
    `${d.package && d.hos ? `支持系统 ${d.hos} 及以下。` : ''}${[d.deleted ? `清掉了 ${fmt(d.deleted)} 个旧文件` : '', d.package ? `装入并校验了 ${fmt(d.installed)} 个文件` : '', d.extras && d.extras.length ? `附加功能写好了：${d.extras.map(esc).join("、")}` : ""].filter(Boolean).join('，')}${d.deleted ? '，白名单里的内容都还在' : ''}。`,
    `<div class="row"><button class="btn pri big" id="ej" data-main>${ic('eject', 16)}安全弹出</button><button class="btn" id="tofw">接着装固件</button>${d.snapshot ? '<button class="btn" id="tosn">查看快照</button>' : ''}<button class="btn txt" id="dback">返回</button></div>`, OK_MARK);
  if (!RM) h.animate([{ opacity: 0, transform: 'scale(.98)' }, { opacity: 1, transform: 'none' }], { duration: 480, easing: EASE });
  $('#ej').onclick = async e => {
    const b = e.currentTarget; b.disabled = true; b.textContent = '正在弹出…';
    const r = await ejectFlow(force => api.eject(c.path, force));
    if (r.ok) { S.notice = `${r.message}，可以拔出存储卡了。`; reset(); return; }
    b.disabled = false; b.innerHTML = ic('eject', 16) + '安全弹出';
    if (!r.cancelled) tell('没有弹出', esc(r.message));
  };
  $('#tofw').onclick = () => nav('fw'); $('#tosn') && ($('#tosn').onclick = () => nav('snaps')); $('#dback').onclick = () => { S.phase = 'ready'; S.done = null; draw(true); };
}
