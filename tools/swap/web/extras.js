/* 附加功能：整合包菜单里能在电脑上做的设置和下载内容（见 core/extras.py）。分三层：
   第一层只列分类；点进分类看里面的设置；有些设置自成一页（自定义风扇曲线、单游戏金手指记忆、自建虚拟系统入口），再点进去。
   设置（开关、选项、滑块）：一改就写进存储卡，同时记下来，以后换包装好整合包后自动改回这样。
   下载内容：勾选的每次换包都会一起装上最新的，也可以在这里直接装进存储卡。
   列表由 app.js 的 loadExtras 读好放在 S.extras：{ groups: [{ name, items }], skipped, error, settings, card, saved }
   S.exPath 是现在在哪一层：[] 分类列表，[分类]，[分类, 页名]。 */

const DOWNLOADS = '额外功能下载', APPS = '应用管理', ENTRIES = 'entries', STORE = '软件商店';
const GROUP_ICONS = { 大气层设置: 'chip', [DOWNLOADS]: 'box', [APPS]: 'list', 游戏和相册: 'grid', [STORE]: 'grid' };
const TINTS = { chip: '#5e5ce6', box: '#30b0c7', list: '#8e8e93', grid: '#0a84ff' };
S.exPath = [];
S.exDraft = {};       // 滑块页里拖过、还没写进卡的值：id → 值
S.store = null;       // 软件商店：{ apps, loading, error, q, busyName }

/* 返回按钮：在分类或分页里时能返回上一层 */
const extrasBack = () => S.page !== 'extras' || !S.exPath.length ? '' : S.exPath.length === 1 ? '附加功能' : S.exPath[0];
function extrasUp() { S.exPath.pop(); S.exDraft = {}; closeChoices(); draw(); }
function extrasOpen(...path) { S.exPath = path; S.exDraft = {}; closeChoices(); draw(); }

VIEW.extras = pg => {
  // 选项菜单挂在 body 上：放在页面里会被页面的动画层盖住、位置也会跟着页面偏
  if (!$('#exm')) document.body.insertAdjacentHTML('beforeend', '<div class="menu" id="exm" style="position:fixed;z-index:50"></div>');
  const [group, sub] = S.exPath;
  const title = sub || group || '附加功能';
  const lead = sub ? '' : group ? '' : '和整合包里的菜单一样分类。改设置会直接写进存储卡，重启主机后生效；以后换包也会自动改回你的设置。';
  pg.innerHTML = `${pageHead(esc(title), lead, '', '')}
    ${group ? '' : '<div class="row"><span class="small muted" id="ext"></span><span class="sp"></span><button class="btn txt" id="exf">换包后恢复默认</button><button class="btn txt" id="exr">刷新</button></div>'}
    <div id="exl" style="display:flex;flex-direction:column;gap:20px"></div><p class="small muted" id="exn" style="margin:0 4px"></p>`;
  if (!group) { $('#exr').onclick = () => loadExtras(true); $('#exf').onclick = forgetTweaks; }
  paintExtras();
  // 切到这一页、换一层时重新读一下卡上现在的设置（换包、在主机上改过以后不会显示旧的）
  if (S.extras && !S.extras.loading && !exBusy() && Date.now() - (S.exAt || 0) > 1500) loadExtras();
};

const exBusy = () => !!(S.job || (S.extras && (S.extras.installing || S.extras.writing)) || (S.store && S.store.busyName));
const exValue = it => it.value === undefined || it.value === null ? null : it.value;
const exCanEdit = () => { const x = S.extras; return !exBusy() && x.card && x.settings; };
const exSaved = it => it.saved !== undefined;
const fanText = (it, v) => it.high === 255 ? `${Math.round(v / 255 * 100)}%` : String(v);

function exControl(it, i) {
  const x = S.extras, off = !exCanEdit() || exValue(it) === null && it.kind === 'toggle';
  if (x.writing === it.id) return `<span class="small muted" id="exw">正在写入…</span>`;
  if (it.kind === 'toggle') return `<button class="sw" role="switch" aria-checked="${!!it.value}" aria-label="${esc(it.title)}" data-i="${i}" ${off ? 'disabled' : ''}></button>`;
  const cur = it.choices.find(c => c.value === it.value);
  const label = cur ? cur.label : typeof it.value === 'string' ? it.value : x.card ? '默认' : '—';
  return `<button class="btn ch" data-i="${i}" data-menu aria-haspopup="true" ${off ? 'disabled' : ''}>${esc(label)}${ic('down', 14)}</button>`;
}

function exRow(it, i) {
  const tag = exSaved(it) ? ' <span class="tag info" title="以后换包装好整合包后，会自动改回这样">换包后保持</span>' : '';
  const desc = it.desc ? `<span class="d">${esc(it.desc)}</span>` : '';
  if (it.remove) return `<div class="li rm" data-i="${i}"><div><strong>${esc(it.title)}${/^有新版本/.test(it.desc) ? ' <span class="tag info">有新版本</span>' : ''}</strong>${desc}</div>
      ${S.extras.writing === it.id ? '<span class="small muted" id="exw">正在删除…</span>' : `<button class="btn txt exrm" data-i="${i}" style="color:var(--red)" ${exCanEdit() ? '' : 'disabled'}>删除</button>`}</div>`;
  if (it.kind === 'action') return `<div class="li ex" data-i="${i}"><button class="cb" role="checkbox" aria-checked="${!!it.on}" aria-label="勾选 ${esc(it.title)}" data-i="${i}" ${exBusy() ? 'disabled' : ''}>${ic('check', 13, 'ck')}</button>
      <div><strong>${esc(it.title)}${it.have ? ' <span class="tag info" title="卡上已经有这些文件了；换包时清理会清掉的话，会自动装回去">卡上已有</span>' : ''}</strong>${desc}</div>${it.size ? `<span class="small faint">${esc(it.size)}</span>` : ''}</div>`;
  return `<div class="li tw" data-i="${i}"><div><strong>${esc(it.title)}${tag}</strong>${desc}</div>${exControl(it, i)}</div>`;
}

/* 进下一层的一行：名字、一句概况、箭头 */
function exLink(name, line, path, icon) {
  return `<button class="pick exgo" data-go="${esc(JSON.stringify(path))}">${icon ? tile(icon, TINTS[icon] || '#8e8e93') : ''}<div style="flex:1"><strong style="font-weight:500">${esc(name)}</strong><div class="small muted">${esc(line)}</div></div>${ic('chev', 16, 'faint')}</button>`;
}

function groupLine(g) {
  if (g.name === APPS) { const up = g.items.filter(i => /^有新版本/.test(i.desc)).length; return `${g.items.length} 个软件${up ? `，${up} 个有新版本` : ''}`; }
  if (g.name === DOWNLOADS) { const on = g.items.filter(i => i.on).length, have = g.items.filter(i => i.have).length; return `${g.items.length} 项${have ? `，卡上已有 ${have} 项` : ''}${on ? `，已勾选 ${on} 项，换包时一起装` : ''}`; }
  const saved = g.items.filter(exSaved).length, subs = new Set(g.items.filter(i => i.sub).map(i => i.sub));
  const count = g.items.filter(i => !i.sub).length + subs.size, heads = [...new Set(g.items.map(i => i.head).filter(Boolean))];
  return `${heads.length > 1 ? heads.join('、') + '，' : ''}${count} 项${saved ? `，改过 ${saved} 项` : ''}`;
}

function paintExtras() {
  const list = $('#exl'), x = S.extras; if (!list || !x) return;
  if (x.loading) { list.innerHTML = '<div class="card"><div class="li"><div><span class="d">正在读取整合包的菜单…</span></div></div></div>'; return; }
  const all = (x.groups || []).flatMap(g => g.items), busy = exBusy();
  x.all = all;
  const [groupName, sub] = S.exPath;
  if (groupName === STORE) { paintStore(list); return; }
  const group = (x.groups || []).find(g => g.name === groupName);
  if (groupName && !group) { S.exPath = []; draw(); return; }      // 刷新后这个分类没了
  let html = '';
  if (!groupName) {
    html += x.error ? `<div class="card"><div class="li"><div><span class="d sel">${esc(x.error)}</span></div></div></div>` : '';
    if (x.card && !x.settings) html += '<div class="card"><div class="li"><div><span class="d">卡上还没有整合包，装好整合包后才能改设置。之前改过的设置，换包时会自动写进去。</span></div></div></div>';
    const cats = (x.groups || []).filter(g => g.name !== APPS);   // 应用管理并进了软件商店，第一层不再单列
    if (cats.length) html += `<div class="card">${cats.map(g => exLink(g.name, groupLine(g), [g.name], GROUP_ICONS[g.name] || 'list')).join('')}</div>`;
    html += `<div class="card">${exLink(STORE, storeLine(), [STORE], GROUP_ICONS[STORE])}</div>`;
    list.innerHTML = html;
    $('#ext').textContent = !x.card ? (x.settings ? '这些是整合包自带的设置。插上存储卡后才能看到卡上现在是什么、改成你要的。' : '连接存储卡后才能改设置（要先读出卡上现在是什么）。')
      : x.defaults_next ? `下次换包，设置会恢复成整合包默认的${x.saved ? `（你之后改过的 ${x.saved} 项照样改回来）` : ''}。`
      : x.saved ? `你改过的 ${x.saved} 项设置，换包后会自动改回来；卡上其余的设置也会保留。` : '换包后会保留卡上现在的设置。改设置会直接写进存储卡。';
    $('#exf').hidden = !x.card || !x.settings; $('#exf').disabled = busy; $('#exr').disabled = busy;
    $('#exf').textContent = x.defaults_next ? '撤销' : '换包后恢复默认';
    $('#exn').textContent = x.skipped && x.skipped.length ? `「${x.skipped.join('」「')}」要在 Switch 上操作，这里没有列出来。` : '';
  } else if (!sub) {
    // 照整合包菜单里的小标题（常用、系统、功能开关）分成几块
    const index = it => all.indexOf(it), subs = [], heads = [], rows = {};
    for (const it of group.items) {
      const h = it.head || '';
      if (!rows[h]) { rows[h] = []; heads.push(h); }
      if (it.kind === ENTRIES) rows[h].push(exLink(it.title, entriesLine(it), [groupName, it.title]));
      else if (it.sub) { if (!subs.includes(it.sub)) { subs.push(it.sub); rows[h].push(exLink(it.sub, subLine(group.items.filter(i => i.sub === it.sub)), [groupName, it.sub])); } }
      else rows[h].push(exRow(it, index(it)));
    }
    if (groupName === APPS) html += '<p class="small muted" style="margin:0 4px">卡上装了的软件和插件。版本是从软件商店装的时候记下的；要安装或更新，到「软件商店」里操作。删除前会按设置先存快照。</p>';
    if (groupName === DOWNLOADS) html += `<div class="row" style="margin:0 4px -8px"><span class="small muted" id="exc" style="flex:1"></span><button class="btn pri" id="exi">装进存储卡</button></div>`;
    html += heads.map(h => `<div style="display:flex;flex-direction:column;gap:8px">${h && heads.length > 1 ? `<div class="sec">${esc(h)}</div>` : ''}<div class="card">${rows[h].join('')}</div></div>`).join('');
    list.innerHTML = html;
    if (!x.card) $('#exn').textContent = '插上存储卡后才能改。';
  } else {
    const entries = group.items.find(i => i.kind === ENTRIES && i.title === sub);
    if (entries) paintEntries(list, entries);
    else paintSub(list, group.items.filter(i => i.sub === sub), all);
  }
  const picked = all.filter(i => i.kind === 'action' && i.on).length;
  const c = $('#exc'); if (c) c.textContent = picked ? `已勾选 ${picked} 项，换包时会一起装` : '勾选的每次换包都会一起装上最新的';
  const go = $('#exi');
  if (go && !x.installing) { go.disabled = !S.card || !picked || busy; go.title = S.card ? '' : '先在「更新」里连接存储卡'; }
  if (go) go.onclick = installExtras;
  $$('.exgo', list).forEach(b => b.onclick = () => extrasOpen(...JSON.parse(b.dataset.go)));
  $$('.ex .cb', list).forEach(b => b.onclick = async () => {
    const it = all[+b.dataset.i], on = b.getAttribute('aria-checked') !== 'true';
    b.setAttribute('aria-checked', on); it.on = on;
    await api.set_extra(it.id, on); paintExtras(); replan();
  });
  $$('.exrm', list).forEach(b => b.onclick = () => removeApp(all[+b.dataset.i]));
  $$('.tw .sw', list).forEach(b => b.onclick = () => { const it = all[+b.dataset.i], on = b.getAttribute('aria-checked') !== 'true'; b.setAttribute('aria-checked', on); setTweaks({ [it.id]: on }, it.title); });
  $$('.tw .ch', list).forEach(b => b.onclick = e => {
    const it = all[+b.dataset.i];
    openChoices(e.currentTarget, it.id, it.choices.map(c => ({ value: c.value, label: c.label })), it.value, v => setTweaks({ [it.id]: v }, it.title));
  });
}

function subLine(items) {
  if (items[0].kind === 'number') return items.some(exSaved) ? '用的是你调过的曲线' : `${items.length} 个温度点，可以自己调`;
  const on = items.filter(i => i.value).length;
  return `${items.length} 个游戏${on ? `，${on} 个已开` : ''}`;
}
const entriesLine = it => !S.extras.card ? '插上存储卡后才能看' : it.value && it.value.length ? it.value.map(e => e.name).join('、') : '还没有';

/* 一页滑块（自定义风扇曲线）或一页开关（单游戏金手指记忆） */
function paintSub(list, items, all) {
  const x = S.extras, numbers = items[0] && items[0].kind === 'number';
  if (!numbers) {
    list.innerHTML = `<p class="small muted" style="margin:0 4px">${items.length ? '打开后，大气层会记住这个游戏上次开了哪些金手指。只列出卡上放了金手指的游戏。' : ''}</p><div class="card">${items.map(it => exRow(it, all.indexOf(it))).join('')}</div>`;
    return;
  }
  const parts = [...new Set(items.map(i => i.part))], edit = exCanEdit();
  const val = it => S.exDraft[it.id] ?? exValue(it) ?? it.low;
  const changed = Object.keys(S.exDraft).length;
  list.innerHTML = `<p class="small muted" style="margin:0 4px">风扇在每个温度转多快。调好后点「写进存储卡」，「风扇曲线」会变成「自定义」。</p>`
    + parts.map(p => `<div style="display:flex;flex-direction:column;gap:8px">${p ? `<div class="sec">${esc(p)}</div>` : ''}<div class="card">${items.filter(i => i.part === p).map(it => `
      <div class="li"><div><strong>${esc(it.title)}</strong></div>
        <input type="range" class="rng" min="${it.low}" max="${it.high}" value="${val(it)}" data-id="${esc(it.id)}" aria-label="${esc((p ? p + ' ' : '') + it.title)}" ${edit ? '' : 'disabled'}>
        <span class="small mono rv" style="width:42px;text-align:right">${fanText(it, val(it))}</span></div>`).join('')}</div></div>`).join('')
    + `<div class="row"><span class="sp"></span>${x.writing === 'sub' ? '<span class="small muted" id="exw">正在写入…</span>' : ''}<button class="btn txt" id="exu" ${changed && !exBusy() ? '' : 'disabled'}>还原</button><button class="btn pri" id="exs" ${changed && edit ? '' : 'disabled'}>写进存储卡</button></div>`;
  $$('.rng', list).forEach(r => r.oninput = () => {
    const it = items.find(i => i.id === r.dataset.id), v = parseInt(r.value, 10);
    if (v === exValue(it)) delete S.exDraft[it.id]; else S.exDraft[it.id] = v;
    r.nextElementSibling.textContent = fanText(it, v);
    const n = Object.keys(S.exDraft).length; $('#exu').disabled = !n; $('#exs').disabled = !n || !exCanEdit();
  });
  $('#exu').onclick = () => { S.exDraft = {}; paintExtras(); };
  $('#exs').onclick = () => setTweaks({ ...S.exDraft }, items[0].sub, 'sub');
}

/* 自建虚拟系统入口：列出现有的，可以删；选文件夹、填名字添加 */
function paintEntries(list, it) {
  const x = S.extras, edit = exCanEdit(), have = it.value || [];
  const free = (it.folders || []).filter(f => !have.some(e => e.folder === f));
  S.exNew = S.exNew || {};
  if (!it.folders.includes(S.exNew.folder)) S.exNew.folder = free[0] || it.folders[0] || '';
  list.innerHTML = `<p class="small muted" style="margin:0 4px">卡上的 emuMMC 文件夹里有好几个虚拟系统时，给每个在 hekate 里加一个启动项。改完重启主机，在 hekate 的启动列表里就能看到。</p>
    <div class="card">${have.length ? have.map((e, i) => `<div class="li"><div><strong>${esc(e.name)}</strong><span class="d mono">emuMMC/${esc(e.folder)}</span></div><button class="btn txt exdel" data-i="${i}" ${edit ? '' : 'disabled'}>删除</button></div>`).join('')
      : `<div class="li"><div><span class="d">${x.card ? '还没有自建的入口' : '插上存储卡后才能看'}</span></div></div>`}</div>
    <div class="sec" style="margin:0 4px">添加一个</div>
    <div class="card"><div class="li"><div><strong>虚拟系统</strong><span class="d">${it.folders.length ? 'emuMMC 下的哪个文件夹' : x.card ? '卡上的 emuMMC 里没有虚拟系统' : ''}</span></div>
      <button class="btn ch" id="exfo" aria-haspopup="true" ${edit && it.folders.length ? '' : 'disabled'}>${esc(S.exNew.folder || '—')}${ic('down', 14)}</button></div>
      <div class="li"><div><strong>入口名字</strong><span class="d">hekate 里显示的名字</span></div>
      <input class="inp" id="exna" list="exnl" maxlength="24" value="${esc(S.exNew.name || '')}" placeholder="比如 2号虚拟" style="flex:0 1 200px" ${edit ? '' : 'disabled'}>
      <datalist id="exnl">${(it.names || []).map(n => `<option value="${esc(n)}">`).join('')}</datalist></div></div>
    <div class="row"><span class="sp"></span>${x.writing === 'entries' ? '<span class="small muted" id="exw">正在写入…</span>' : ''}<button class="btn pri" id="exad" ${edit && it.folders.length ? '' : 'disabled'}>添加</button></div>`;
  $('#exfo').onclick = e => openChoices(e.currentTarget, 'folder', it.folders.map(f => ({ value: f, label: f })), S.exNew.folder, v => { S.exNew.folder = v; paintExtras(); });
  $('#exna').oninput = e => { S.exNew.name = e.target.value; };
  $('#exad').onclick = () => {
    const name = (S.exNew.name || '').trim();
    if (!name) { tell('没有添加', '先填一个入口名字。'); return; }
    if (/[\[\]'"=\\]/.test(name)) { tell('没有添加', '名字里不能有 [ ] \' " = \\ 这些符号。'); return; }
    if (have.some(e => e.name === name)) { tell('没有添加', `已经有叫「${esc(name)}」的入口了。`); return; }
    const draft = S.exNew; S.exNew = {};        // 加好后输入框清空；没加成就放回去
    setTweaks({ [it.id]: [...have, { name, folder: draft.folder }] }, `入口「${name}」`, 'entries').then(ok => { if (!ok) { S.exNew = draft; paintExtras(); } });
  };
  $$('.exdel', list).forEach(b => b.onclick = async () => {
    const e = have[+b.dataset.i];
    if (!await ask({ title: `删除入口「${e.name}」？`, ok: '删除', danger: true, body: `只从 hekate 的启动列表里去掉，emuMMC/${esc(e.folder)} 里的虚拟系统不动。` })) return;
    setTweaks({ [it.id]: have.filter(h => h !== e) }, `入口「${e.name}」`, 'entries');
  });
}

/* 选项菜单：从 button 下面弹出来，滚动时跟着按钮走 */
let exAnchor = null;
function placeChoices() {
  const m = $('#exm'); if (!m || !exAnchor) return;
  const r = exAnchor.getBoundingClientRect(), h = m.offsetHeight;
  if (!exAnchor.isConnected || r.bottom < 0 || r.top > innerHeight) { closeChoices(); return; }
  m.style.top = (r.bottom + 6 + h > innerHeight - 12 ? Math.max(12, r.top - 6 - h) : r.bottom + 6) + 'px';
  m.style.left = Math.max(12, r.right - m.offsetWidth) + 'px';
}
function openChoices(button, key, choices, current, onPick) {
  const m = $('#exm');
  if (m.classList.contains('show') && m.dataset.id === key) { closeChoices(); return; }
  m.dataset.id = key; exAnchor = button;
  m.innerHTML = choices.map((c, i) => `<button class="mi" data-c="${i}"><i>${c.value === current ? '✓' : ''}</i>${esc(c.label)}</button>`).join('');
  placeChoices(); m.classList.add('show');
  $$('.mi', m).forEach(b => b.onclick = () => { closeChoices(); const c = choices[+b.dataset.c]; if (c.value !== current) onPick(c.value); });
}
const closeChoices = () => { exAnchor = null; const m = $('#exm'); if (m) m.classList.remove('show'); };
document.addEventListener('scroll', placeChoices, true);
addEventListener('resize', placeChoices);
document.addEventListener('click', e => { if (!e.target.closest('#exm, .btn.ch')) closeChoices(); });

/* 改设置：记下来；连着卡就马上写进去，写完重新读卡上的状态。where：「正在写入」显示在哪（一项的 id、'sub' 或 'entries'）。返回改成了没有 */
async function setTweaks(changes, what, where) {
  const x = S.extras;
  const r = await api.set_tweaks(S.card ? S.card.path : null, changes);
  if (r.error) { await tell('没有改', esc(r.error)); paintExtras(); return false; }
  if (!r.job) { await loadExtras(); replan(); return true; }
  cardBusy(); x.writing = where || Object.keys(changes)[0]; paintExtras();
  const state = await follow(st => { const w = $('#exw'); if (w) w.textContent = st.item ? `正在写入：${st.detail || ''}` : '正在写入…'; });
  x.writing = null;
  let ok = false;
  if (state.error) await tell('没有改', esc(state.error));
  else if (state.cancelled) toast('已停止');
  else { toast(`已改好「${what}」，重启主机后生效`); S.exDraft = {}; ok = true; }
  await loadExtras(); refreshCard();
  return ok;
}

async function removeApp(it) {
  const c = S.card; if (!c) return;
  if (!await ask({ title: `删除「${it.title}」？`, ok: '删除', danger: true,
    body: `会照整合包菜单里「删除应用」的做法，删掉它在卡上的文件。${S.opts.snapshot ? '<br>删之前会先存进快照，之后可以恢复。' : '<br><span style="color:var(--red)">没有开快照，删了就恢复不了。</span>'}` })) return;
  const r = await api.remove_app(c.path, it.id);
  if (r.error) { tell('没有删', esc(r.error)); return; }
  const x = S.extras; cardBusy(); x.writing = it.id; paintExtras();
  const state = await follow(() => {});
  x.writing = null;
  if (state.error) await tell('没有删干净', esc(state.error));
  else if (state.cancelled) toast('已停止');
  else toast(`已删除「${it.title}」`);
  await loadExtras(); refreshCard();
}

async function forgetTweaks() {
  if (S.extras.defaults_next) { await api.forget_tweaks(true); await loadExtras(); replan(); return; }
  if (!await ask({ title: '下次换包恢复成整合包默认的设置？', ok: '恢复默认',
    body: '工具箱不再记住你改过的设置，卡上现在的设置（包括在 Switch 上设的）下次换包也不保留。存储卡上现在的设置先不变。' })) return;
  await api.forget_tweaks(); await loadExtras(); replan();
}

async function installExtras() {
  const x = S.extras, items = (x.all || []).filter(i => i.kind === 'action' && i.on), c = S.card;
  if (!c || !items.length) return;
  const where = `<span class="mono sel">${esc(c.letter)}</span> ${esc(c.label)}`;
  if (!await ask({ title: '把下载内容装进存储卡？', ok: '开始安装',
    body: `位置：${where}<br>会装上：<b>${items.map(i => esc(i.title)).join('、')}</b>。<br>不装整合包，也不清理别的文件。${S.opts.snapshot ? '<br>被覆盖的文件会先存进快照。' : ''}` })) return;
  const r = await api.extras_install(c.path);
  if (r.error) { tell('没有开始', esc(r.error)); return; }
  cardBusy(); x.installing = true; paintExtras();
  const state = await follow(st => {
    const go = $('#exi'), pct = Math.round((st.step + st.frac) / st.steps.length * 100);
    if (go) { go.textContent = [`${pct}%`, st.steps[st.step] || '', etaText(st, true)].filter(Boolean).join(' · '); go.disabled = true; }
  });
  x.installing = false; paintExtras(); const go = $('#exi'); if (go) go.textContent = '装进存储卡';
  refreshCard();
  if (state.cancelled) { toast('已停止'); return; }
  if (state.error) { tell('没有装好', `${esc(state.error)}${state.danger ? '<br><br>卡上的文件已经改动了一部分，可以再装一次' + (S.opts.snapshot ? '，或者在「快照」里恢复' : '') + '。' : '<br><br>存储卡没有被改动。'}`); return; }
  const got = state.result.extras;
  tell('已装进存储卡', got.length ? `装上了 ${got.map(esc).join('、')}，共 ${fmt(state.result.files)} 个文件。` : '卡上已经是最新的，没有要写的。');
}


/* ---------- 软件商店（hb-appstore）：浏览、安装、更新（见 core/store.py、main.store_list/store_install） ---------- */
function storeLine() {
  const s = S.store;
  if (s && s.apps) { const u = s.apps.filter(a => a.update).length; return `${s.apps.length} 个软件${u ? `，${u} 个可更新` : ''}`; }
  return '浏览、安装、更新软件商店里的软件';
}

async function loadStore(reload) {
  const prev = S.store || {}, q = prev.q || '', filter = prev.filter || 'all';
  const scanned = reload === 'rescan' ? false : !!prev.scanned;    // 手动刷新时重新核对卡上已装
  if (!S.store || reload) { S.store = { loading: true, q, filter, apps: null, scanned, scanning: prev.scanning }; if (S.page === 'extras' && S.exPath[0] === STORE) paintExtras(); }
  const no = S.stNo = (S.stNo || 0) + 1, card = S.card;
  let r;
  try { r = await api.store_list(card ? card.path : null, reload === 'rescan' ? true : !!reload); }
  catch (e) { r = { error: '读取软件商店出错', apps: [] }; }
  if (no !== S.stNo) return;
  S.store = { apps: r.apps || [], error: r.error || '', q, filter, loading: false, busyName: null, busyAct: null, scanned, scanning: !!prev.scanning };
  if (S.page === 'extras' && S.exPath[0] === STORE) paintExtras();
  if (card && !scanned && !S.store.scanning) scanStore();          // 首次进来核对一次「装了但没记录」的
}

// 核对卡上已装：解密那些没记录、也没靠 binary 认出来的小包，看文件在不在卡上（后台跑，完了再刷一次列表）
async function scanStore() {
  if (!S.card || !S.store || S.store.scanned || S.store.scanning) return;
  S.store.scanning = true; S.store.scanned = true;
  if (S.page === 'extras' && S.exPath[0] === STORE) paintExtras();
  try { await api.store_scan(S.card.path); } catch (e) {}
  if (!S.store) return;
  S.store.scanning = false;
  await loadStore(true);
}

function storeState(a) {
  if (a.gone) return { tag: '<span class="tag">卡上已装（商店里已没有）</span>', btn: '', pri: false };
  if (a.update) return { tag: `<span class="tag info">可更新 → ${esc(a.version || '')}</span>`, btn: '更新', pri: true };
  if (a.installed && !a.known) return { tag: '<span class="tag">已装 · 版本未知</span>', btn: '更新', pri: true };
  if (a.installed) return { tag: `<span class="tag">已安装${a.have ? ' ' + esc(a.have) : ''}</span>`, btn: '重装', pri: false };
  return { tag: '', btn: '安装', pri: true };
}

function storeRow(a) {
  const s = S.store, busy = exBusy(), st = storeState(a);
  const meta = [a.author ? esc(a.author) : '', a.version ? 'v' + esc(a.version) : '', a.category ? esc(a.category) : ''].filter(Boolean).join(' · ');
  const desc = a.description ? `<span class="d">${esc(a.description)}</span>` : '';
  const icon = a.icon ? `<img class="sic" src="${esc(a.icon)}" alt="" style="width:40px;height:40px;border-radius:9px;object-fit:cover;flex:0 0 auto">` : '';
  const body = `<div class="stbody" data-n="${esc(a.name)}" style="flex:1;min-width:0;cursor:pointer"><strong>${esc(a.title || a.name)}${st.tag ? ' ' + st.tag : ''}</strong>${meta ? `<span class="d">${meta}</span>` : ''}${desc}</div>`;
  let act;
  if (s.busyName === a.name) {
    act = `<span class="small muted">正在${s.busyAct || '装'}…</span>`;
  } else {
    const can = S.card && !busy ? '' : 'disabled';
    const main = st.btn ? `<button class="btn ${st.pri ? 'pri' : ''} stin" data-n="${esc(a.name)}" ${can}>${st.btn}</button>` : '';
    const del = a.installed && a.removable ? `<button class="btn txt strm" data-n="${esc(a.name)}" style="color:var(--red)" ${can}>删除</button>` : '';
    act = `<div class="row" style="gap:8px;align-items:center">${del}${main}</div>`;
  }
  return `<div class="li">${icon}${body}${act}</div>`;
}

function storeFilter(apps) {
  const f = S.store.filter || 'all';
  if (f === 'installed') return apps.filter(a => a.installed);
  if (f === 'update') return apps.filter(a => a.update);
  return apps;
}

function storeRows() {
  const s = S.store, q = (s.q || '').trim().toLowerCase();
  let apps = storeFilter(s.apps || []);
  if (q) apps = apps.filter(a => [a.title, a.name, a.author].some(v => (v || '').toLowerCase().includes(q)));
  if (apps.length) return apps.map(storeRow).join('');
  const empty = q ? '没有匹配的软件' : S.store.filter === 'installed' ? '卡上还没有商店装的软件' : S.store.filter === 'update' ? '没有可更新的软件' : '商店里没有软件';
  return `<div class="li"><div><span class="d">${empty}</span></div></div>`;
}

function storeTabs() {
  const apps = S.store.apps || [], f = S.store.filter || 'all';
  const inst = apps.filter(a => a.installed).length, up = apps.filter(a => a.update).length;
  const chip = (k, label) => `<button class="btn ${f === k ? 'pri' : 'txt'} stf" data-f="${k}">${label}</button>`;
  return `<div class="row" style="margin:0 4px;gap:8px">${chip('all', `全部 ${apps.length}`)}${chip('installed', `已安装 ${inst}`)}${up ? chip('update', `可更新 ${up}`) : ''}</div>`;
}

function wireStoreRows(box) {
  $$('.stin', box).forEach(b => b.onclick = () => storeInstall(b.dataset.n));
  $$('.strm', box).forEach(b => b.onclick = () => storeRemove(b.dataset.n));
  $$('.stbody', box).forEach(b => b.onclick = () => storeDetail(b.dataset.n));
  $$('.sic', box).forEach(im => im.onerror = () => { im.style.visibility = 'hidden'; });
}

function paintStore(list) {
  const s = S.store;
  if (!s || s.loading) { if (!s) loadStore(); list.innerHTML = '<div class="card"><div class="li"><div><span class="d">正在读取软件商店…</span></div></div></div>'; return; }
  if (s.error && !(s.apps && s.apps.length)) {
    list.innerHTML = `<div class="card"><div class="li"><div><span class="d sel">${esc(s.error)}</span></div></div><div class="li"><span class="sp"></span><button class="btn txt" id="stre">重试</button></div></div>`;
    $('#stre').onclick = () => loadStore(true);
    return;
  }
  const busy = exBusy(), updates = (s.apps || []).filter(a => a.update).length;
  list.innerHTML =
    `<p class="small muted" style="margin:0 4px">Switch 软件商店里的软件和插件。${S.card ? '点「安装」装进存储卡，装过的可以「更新」或「删除」，点一行看截图和介绍。' : '先在「更新」里连接存储卡，才能安装。'}${S.card && S.opts.snapshot ? '被覆盖或删掉的文件会先存进快照。' : ''}</p>
     <div class="row" style="margin:0 4px">${searchBox('stq', '搜索名字、作者', s.q || '')}<button class="btn txt" id="strr" ${busy ? 'disabled' : ''}>刷新</button></div>
     ${storeTabs()}
     ${s.scanning ? '<p class="small muted" style="margin:0 4px">正在核对卡上已装的软件…</p>' : ''}
     ${updates ? `<div class="row" style="margin:0 4px -8px"><span class="small muted" style="flex:1">${updates} 个可更新</span><button class="btn pri" id="stall" ${S.card && !busy ? '' : 'disabled'}>全部更新</button></div>` : ''}
     <div class="card" id="stlist">${storeRows()}</div>`;
  const qi = $('#stq');
  qi.oninput = () => { S.store.q = qi.value; const l = $('#stlist'); if (l) { l.innerHTML = storeRows(); wireStoreRows(l); } };
  $('#strr').onclick = () => loadStore('rescan');
  $$('.stf').forEach(b => b.onclick = () => { S.store.filter = b.dataset.f; paintStore($('#exl')); });
  const all = $('#stall'); if (all) all.onclick = updateAllStore;
  wireStoreRows($('#stlist'));
}

function imgOk(src) {
  return new Promise(res => { const i = new Image(); i.onload = () => res(true); i.onerror = () => res(false); i.src = src; });
}

async function storeDetail(name) {
  const a = (S.store.apps || []).find(x => x.name === name);
  if (!a) return;
  const meta = [a.author ? '作者 ' + esc(a.author) : '', a.version ? '版本 ' + esc(a.version) : '', a.category ? esc(a.category) : ''].filter(Boolean).join(' · ');
  const shot = a.screen && await imgOk(a.screen) ? `<img src="${esc(a.screen)}" alt="" style="width:100%;border-radius:12px;margin:0 0 12px;display:block">` : '';
  const intro = a.details ? `<div style="white-space:pre-wrap;line-height:1.6">${esc(a.details)}</div>`
    : a.description ? `<div>${esc(a.description)}</div>` : '<div class="muted">没有更多介绍。</div>';
  tell(esc(a.title || name), `${shot}${meta ? `<p class="small muted" style="margin:0 0 10px">${meta}</p>` : ''}${intro}`);
}

async function runStore(name) {
  const r = await api.store_install(S.card.path, name);
  if (r.error) { tell('没有开始', esc(r.error)); return null; }
  cardBusy(); S.store.busyName = name; S.store.busyAct = '装'; paintStore($('#exl'));
  const state = await follow(st => {
    const b = [...document.querySelectorAll('.stin')].find(x => x.dataset.n === name);
    if (b) { const pct = Math.round((st.step + st.frac) / st.steps.length * 100); b.textContent = [`${pct}%`, st.steps[st.step] || '', etaText(st, true)].filter(Boolean).join(' · '); b.disabled = true; }
  });
  S.store.busyName = null; S.store.busyAct = null; refreshCard();
  return state;
}

async function runStoreRemove(name) {
  const r = await api.store_remove(S.card.path, name);
  if (r.error) { tell('没有开始', esc(r.error)); return null; }
  cardBusy(); S.store.busyName = name; S.store.busyAct = '删'; paintStore($('#exl'));
  const state = await follow(st => {
    const b = [...document.querySelectorAll('.strm')].find(x => x.dataset.n === name);
    if (b) { b.textContent = [`${st.steps[st.step] || '删除中'}…`, etaText(st, true)].filter(Boolean).join(' · '); b.disabled = true; }
  });
  S.store.busyName = null; S.store.busyAct = null; refreshCard();
  return state;
}

async function storeRemove(name) {
  const c = S.card; if (!c) return;
  const a = (S.store.apps || []).find(x => x.name === name); if (!a) return;
  if (!await ask({ title: `删除「${esc(a.title || name)}」？`, ok: '删除',
    body: `会从 <span class="mono sel">${esc(c.letter)}</span> ${esc(c.label)} 删掉这个软件装的文件（按安装记录，标记为保留的会留着）。${S.opts.snapshot ? '删掉的文件会先存进快照，装坏了能在「快照」里恢复。' : '<br><span style="color:var(--red)">没有开快照，删了恢复不了。</span>'}` })) return;
  const state = await runStoreRemove(name);
  if (!state) return;
  if (state.cancelled) { toast('已停止'); await loadStore(true); return; }
  if (state.error) { tell('没有删掉', `${esc(state.error)}${state.danger ? '<br><br>卡上的文件已经改动了一部分' + (S.opts.snapshot ? '，可以在「快照」里恢复' : '') + '。' : ''}`); await loadStore(true); return; }
  const res = state.result || {};
  toast(`已删除「${esc(a.title || name)}」${res.removed ? '（' + res.removed + ' 个文件）' : ''}`);
  await loadStore(true);
}

async function storeInstall(name) {
  const c = S.card; if (!c) return;
  const a = (S.store.apps || []).find(x => x.name === name); if (!a) return;
  const act = a.update ? '更新' : a.installed ? (a.known ? '重装' : '更新') : '安装';
  const note = a.update ? `从 ${esc(a.have || '?')} 更新到 ${esc(a.version || '')}。`
    : (a.installed && !a.removable && a.known) ? `卡上已经有 ${esc(a.have || '')}，重装一遍并纳入商店管理（之后能更新/删除）。`
    : (a.installed && !a.known) ? `卡上已经有，更新到最新版 ${esc(a.version || '')} 并纳入商店管理（之后能更新/删除）。`
    : `版本 ${esc(a.version || '')}。`;
  if (!await ask({ title: `${act}「${esc(a.title || name)}」？`, ok: `开始${act}`,
    body: `位置：<span class="mono sel">${esc(c.letter)}</span> ${esc(c.label)}<br>${note}不装整合包，也不清理别的文件。${S.opts.snapshot ? '<br>被覆盖的文件会先存进快照。' : '<br><span style="color:var(--red)">没有开快照，装坏了恢复不了。</span>'}` })) return;
  const state = await runStore(name);
  if (!state) return;
  if (state.cancelled) { toast('已停止'); await loadStore(true); return; }
  if (state.error) { tell(`没有${act}好`, `${esc(state.error)}${state.danger ? '<br><br>卡上的文件已经改动了一部分' + (S.opts.snapshot ? '，可以在「快照」里恢复' : '') + '。' : ''}`); await loadStore(true); return; }
  const res = state.result || {};
  toast(`已${act}「${esc(a.title || name)}」${res.version ? ' ' + esc(res.version) : ''}`);
  await loadStore(true);
}

async function updateAllStore() {
  const names = (S.store.apps || []).filter(a => a.update).map(a => a.name);
  if (!S.card || !names.length) return;
  if (!await ask({ title: `更新全部 ${names.length} 个软件？`, ok: '全部更新',
    body: `会逐个从软件商店下载、解密、装进存储卡。${S.opts.snapshot ? '被覆盖的文件会先存进快照。' : ''}` })) return;
  let done = 0;
  for (const name of names) {
    if (!S.card) break;
    const a = (S.store.apps || []).find(x => x.name === name);
    if (!a || !a.update) continue;
    const state = await runStore(name);
    if (!state || state.error) { if (state && state.error) tell('有一个没更新好', esc(state.error)); break; }
    if (state.cancelled) { toast('已停止'); break; }
    done++;
    a.have = (state.result && state.result.version) || a.version; a.update = false; a.installed = true;
    paintStore($('#exl'));
  }
  await loadStore(true);
  if (done) toast(`更新了 ${done} 个软件`);
}
