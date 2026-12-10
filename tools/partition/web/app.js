/* 换卡：页面状态、框架、存储卡、容量条、设置、启动。
   其余几个文件按页面分：move.js 换卡页，resize.js 调整分区页，run.js 两页共用的进度页。 */

let api;
/* phase：old 选旧卡 → loading → info 看旧卡、选去处 → target 确认新卡 → run → saved 存好了，等新卡 / done */
const S = { page: 'move', phase: 'old', cards: [], src: null, info: null, stage: null, target: null, sizes: {}, done: null, run: null, running: false, sys: false, R: { phase: 'pick' }, job: false, paused: false, opts: {}, notice: '' };
const VIEW = {};
const POLL_CARDS_MS = 1500, GB = 1073741824;
const KIND = { emummc: '虚拟系统', emufile: '虚拟系统', linux: 'Linux', android: 'Android' };
const BACK = { info: '换卡', target: '返回' }, RBACK = { edit: '调整分区' };
// 不到 1 GB 的用 MB，免得显示成 0.0 GB
const gb = n => n < GB ? Math.max(1, Math.round(n / 1048576)) + ' MB' : (n / GB >= 100 ? Math.round(n / GB) : (n / GB).toFixed(1)) + ' GB';
// 存到电脑要占多少：NTFS 上只占有内容的部分（稀疏文件），别的格式要占满整个分区
const stageNeed = (i, st) => st.sparse ? i.copy_bytes : i.full_bytes;
const stageOk = (i, st) => !st.problem && st.free > stageNeed(i, st) + 128 * 1048576;
const stageWarn = (i, st) => st.problem ? `<span class="d" style="color:var(--red)">${esc(st.problem)}</span>`
  : st.free > stageNeed(i, st) + 128 * 1048576 ? '' : '<span class="d" style="color:var(--red)">空间不够，请换一个位置</span>';
// 写完之后：卡已经弹出就可以直接拔；没弹出要提醒先安全删除，不然最后写的东西可能还没进卡
const ejectText = (d, what) => d.ejected ? `${what}已经安全弹出，可以直接拔下来插回 Switch。`
  : `${what}没能自动弹出${d.eject_message ? `（${esc(d.eject_message)}）` : ''}。请先在任务栏右下角的「安全删除硬件」里弹出它，再拔下来插回 Switch。`;
const cardLine = c => `${gb(c.size)}${c.letters && c.letters.length ? ' · ' + c.letters.map(l => l.replace('\\', '')).join(' ') : ''}`;

/* ---------- 框架 ---------- */
function reset(notice = '') { S.phase = 'old'; S.src = S.info = S.target = S.done = null; S.sizes = {}; S.notice = notice; }
/* S.sys：改动系统的功能（调整虚拟系统大小、删除分区、「调整分区」页）以后放到「系统工具」，后端 SYSTEM_EDIT 关着时这里都不显示 */
const PAGES = [{ id: 'move', name: '换卡', title: '换卡', icon: 'sd' }, { id: 'resize', name: '调整分区', title: '调整分区', icon: 'layers' },
  { id: 'settings', name: '设置', title: '设置', icon: 'gear', bottom: true }];
const { drawSide, draw, follow } = toolShell({ state: S, api: () => api, brand: '换卡', views: VIEW, pages: PAGES,
  back: () => S.running ? '' : S.page === 'move' ? BACK[S.phase] : S.page === 'resize' ? RBACK[S.R.phase] : '',
  onBack: () => {
    if (S.page === 'resize') { S.R = { phase: 'pick' }; draw(); return; }
    if (S.phase === 'target') { S.target = null; S.phase = S.src.kind === 'stage' ? 'saved' : 'info'; } else reset();
    draw();
  } });

/* ---------- 存储卡 ---------- */
async function watchCards() {
  for (;;) {
    try {
      if (!S.job) {
        const cards = await api.cards();
        const changed = JSON.stringify(cards.map(c => [c.number, c.size])) !== JSON.stringify(S.cards.map(c => [c.number, c.size]));
        S.cards = cards;
        const has = n => cards.some(c => c.number === n);
        if (S.src && S.src.kind === 'disk' && ['info', 'target', 'loading'].includes(S.phase) && !has(S.src.number)) { reset('旧卡已断开。再插上会自动识别。'); if (S.page === 'move') draw(); }
        else if (S.phase === 'target' && !has(S.target.target.number)) { S.target = null; S.phase = S.src.kind === 'stage' ? 'saved' : 'info'; if (S.page === 'move') draw(); toast('新卡已断开'); }
        else if (changed && S.page === 'move' && ['old', 'info', 'saved'].includes(S.phase)) draw(true);
        if (S.R.number != null && ['edit', 'loading'].includes(S.R.phase) && !has(S.R.number)) { S.R = { phase: 'pick', notice: '这张卡已断开。再插上会自动识别。' }; if (S.page === 'resize') draw(); }
        else if (changed && S.page === 'resize' && S.R.phase === 'pick') draw(true);
      }
    } catch (e) { /* 下一轮再试 */ }
    await sleep(POLL_CARDS_MS);
  }
}
async function pickOld(card) {
  S.src = { kind: 'disk', number: card.number }; S.phase = 'loading'; S.notice = ''; draw();
  const [info, stage] = await Promise.all([api.inspect(card.number), api.stage()]);
  if (S.phase !== 'loading' || S.src.number !== card.number) return;
  if (info.error) { reset(); draw(); tell('读不了这张卡', esc(info.error)); return; }
  S.info = info; S.stage = stage; S.phase = 'info'; draw();
}
async function pickTarget(card) {
  S.sizes = {};
  const r = await api.check(S.src, card.number, S.sizes);
  if (r.error) { tell('这张卡不能用', esc(r.error)); return; }
  S.target = r; S.phase = 'target'; draw();
}

/* ---------- 容量条 ---------- */
function storage(total, files, fat, extras) {
  const segs = [['files', '文件', files], ['free', '空闲', Math.max(0, fat - files)], ...extras.map(e => [e.kind, KIND[e.kind], e.bytes])];
  const merged = [];
  segs.forEach(([k, n, v]) => { const m = merged.find(x => x[0] === k); m ? m[2] += v : merged.push([k, n, v]); });
  return `<div class="stor" role="img" aria-label="${merged.map(([, n, v]) => `${n} ${gb(v)}`).join('，')}">${segs.map(([k, , v]) => `<i class="c-${k}" style="flex-grow:${Math.max(v / total, 0.004)}"></i>`).join('')}</div>
    <div class="lg">${merged.map(([k, n, v]) => `<span><i class="c-${k}"></i>${n} ${gb(v)}</span>`).join('')}</div>`;
}
const emuText = i => [i.emu_raw ? `分区形式${i.emu_raw > 1 ? ` × ${i.emu_raw}` : ''}` : '', i.emu_file.length ? `文件形式${i.emu_file.length > 1 ? ` × ${i.emu_file.length}` : ''}` : ''].filter(Boolean).join('，') || '没有';

/* ---------- 设置 ---------- */
VIEW.settings = async pg => {
  pg.innerHTML = `<h1>设置</h1>
    <div class="sec">写入</div><div class="card"><div class="li"><div><strong>写完后核对文件</strong><span class="d">把新卡上的每个文件再读一遍，确认和旧卡一致。复制文件的时间大约多一倍</span></div><button class="sw" role="switch" aria-checked="${!!S.opts.verify}" id="verify" aria-label="写完后核对文件"></button></div></div>
    <div class="sec">只有一个读卡器时</div><div class="card"><div class="li"><div><strong>旧卡先存到这里</strong><span class="d mono" id="sdir"></span><span class="d" id="sfree"></span></div><button class="btn" id="chdir">更改…</button></div></div>`;
  $('#verify').onclick = async e => { S.opts = await api.set_option('verify', !S.opts.verify); e.currentTarget.setAttribute('aria-checked', !!S.opts.verify); };
  const show = st => { S.stage = st; if ($('#sdir')) { $('#sdir').textContent = st.dir; $('#sfree').textContent = st.problem || `还剩 ${gb(st.free)}`; $('#sfree').style.color = st.problem ? 'var(--red)' : ''; } };
  $('#chdir').onclick = async () => { const r = await api.pick_stage_dir(); if (!r.cancelled) show(r); };
  show(await api.stage());
};

window.addEventListener('pywebviewready', async () => {
  api = window.pywebview.api;
  const info = await api.ready();
  applyTheme(info.settings.theme);
  S.opts = await api.options();
  S.sys = !!(await api.features()).system_edit;
  if (!S.sys) PAGES.splice(PAGES.findIndex(p => p.id === 'resize'), 1);
  if (!info.admin) S.notice = '没有管理员权限，读不了存储卡。请从工具箱首页打开换卡。';
  drawSide(); draw(); watchCards();
});
