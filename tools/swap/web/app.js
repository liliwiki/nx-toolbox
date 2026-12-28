/* 换包：页面状态、框架、存储卡和整合包来源、启动。
   其余几个文件按页面分：update.js 更新页，groups.js 更新页里的文件分组和规则，pages.js 固件、快照、设置，extras.js 附加功能。 */

let api;
// 一开始就展开的：认不出来的软件要让人看到；它和移植游戏都在 switch 里，里面这一层也不用再点一次
const OPEN_GROUPS = ['unknown'], OPEN_DIRS = ['unknown|switch', 'ports|switch'];
const S = { page: 'update', phase: 'empty', cards: [], card: null, plan: null, source: { kind: 'none' }, sourceBusy: true,
  open: new Set(OPEN_GROUPS), openDirs: new Set(OPEN_DIRS), lazy: new Map(), icons: new Map(), loading: new Set(), justOpened: null, opts: {}, done: null, extras: null, job: false, skip: null, notice: '', stamp: null, planNo: 0, emu: null };
const VIEW = {};
const POLL_CARDS_MS = 1500, POLL_STAMP_MS = 3000;   // 认卡 1.5 秒一次；卡上内容 3 秒看一次，变了就重新计算
const STEP_CLEAN = '清理旧文件', STEP_INSTALL = '安装新文件', STEP_VERIFY = '校验', STEP_EXTRAS = '写入附加功能';

/* ---------- 框架 ---------- */
const { drawSide, nav, draw, follow } = toolShell({ state: S, api: () => api, brand: '换包', views: VIEW, look: 2, pages: [
  { id: 'update', name: '更新', title: '换包', icon: 'swap', tint: '#34c759' }, { id: 'fw', name: '固件', title: '固件', icon: 'chip', tint: '#5e5ce6' },
  { id: 'snaps', name: '快照', title: '快照', icon: 'clock', tint: '#ff9500' }, { id: 'extras', name: '附加功能', title: '附加功能', icon: 'box', tint: '#30b0c7' },
  { id: 'settings', name: '设置', title: '设置', icon: 'gear', bottom: true }],
  back: () => extrasBack(), onBack: () => extrasUp() });

/* ---------- 存储卡 ---------- */
async function watchCards() {
  let lastStamp = 0, seen = null;     // seen：上次看到的、和 S.stamp 不一样的指纹
  for (;;) {
    try {
      if (S.job) { /* 任务进行中不打扰 */ }
      else if (S.card) {
        const card = S.card, r = await api.card(card.path);
        if (r.error && S.card === card && !S.job) { S.notice = '存储卡已断开。再插上会自动识别。'; reset(); }
        else if (r.card && S.plan && S.phase !== 'run' && Date.now() - lastStamp >= POLL_STAMP_MS) {
          lastStamp = Date.now();
          const base = S.stamp, no = S.planNo, st = await api.card_stamp(card.path);
          // 取指纹的时候做过任务或者重新算过，这个指纹就过时了，不能拿来比
          if (!st.stamp || S.card !== card || S.job || S.planNo !== no || S.stamp !== base) seen = null;
          else if (!base) S.stamp = st.stamp;
          else if (st.stamp === base) seen = null;
          // 有人在外面改了卡（比如在资源管理器里拷文件）：等两次看到的一样，也就是改完了，再重新计算
          else if (st.stamp !== seen) seen = st.stamp;
          else { seen = null; await refreshCard(); loadExtras(); }     // 附加功能里的设置也跟着卡上现在的样子
        }
      } else {
        const cards = await api.cards();
        // 用户点过"换一张卡"的那张不自动选回去；它被拔掉之后，下次插上照常识别
        if (S.skip && !cards.some(c => c.path === S.skip)) S.skip = null;
        if (JSON.stringify(cards.map(c => c.path)) !== JSON.stringify(S.cards.map(c => c.path))) {
          S.cards = cards;
          if (cards.length === 1 && cards[0].path !== S.skip) pick(cards[0]);
          else if (S.page === 'update') draw(true);
        }
      }
    } catch (e) { /* 读卡偶尔失败不要紧，下一轮再试 */ }
    await sleep(POLL_CARDS_MS);
  }
}
/* 卡上的内容变了：重新读卡、重新计算，原地更新页面。停在"完成"页的话只更新文件列表，不离开完成页 */
async function refreshCard() {
  const card = S.card; if (!card) return;
  const r = await api.card(card.path);
  if (S.card !== card) return;
  if (r.card) S.card = r.card;
  await loadPlan();
  if (S.emu && !S.emu.version) loadEmu(true);     // 刚放了密钥进去，可能就认得出来了
}
/* 虚拟系统的版本，还有选的整合包支不支持它。要读一会儿卡，读好了再补上 */
async function loadEmu(again) {
  const card = S.card; if (!card) return;
  const r = await api.emu_system(card.path, !!again);
  if (S.card !== card) return;
  S.emu = r; paintDevice();
  if (S.phase === 'ready') paintHero();
}
/* 任务开始了：之前取的指纹和正在算的计划都作废 */
function cardBusy() { S.planNo++; S.stamp = null; }
function pick(card) { S.icons.clear(); S.card = card; S.phase = 'ready'; S.plan = null; S.done = null; S.notice = ''; S.emu = null; if (S.page === 'update') draw(); loadPlan(); loadExtras(); loadEmu(true); }
/* 用户改了勾选：如果还停在"完成"页，就回到可以再次更新的状态 */
function replan() { if (S.phase === 'done') { S.phase = 'ready'; S.done = null; paintHero(); } loadPlan(); }
function reset() { S.planNo++; S.card = null; S.emu = null; S.plan = null; S.stamp = null; S.done = null; S.phase = 'empty'; S.cards = []; S.open = new Set(OPEN_GROUPS); S.openDirs = new Set(OPEN_DIRS); S.lazy.clear(); S.icons.clear(); draw(); }
async function pickFolder() {
  const r = await api.pick_card();
  if (r.cancelled) return;
  if (r.error) { tell('不能用这个位置', esc(r.error)); return; }
  if (!r.card.looks_like_sd && !await ask({ title: '这里不像 Switch 存储卡', body: `<span class="mono">${esc(r.card.path)}</span> 里没有 atmosphere、bootloader、emuMMC 或 Nintendo 文件夹。确定要对它操作吗？`, ok: '仍然使用', danger: true })) return;
  pick(r.card);
}

/* ---------- 整合包来源 ---------- */
async function loadSource(kind, path) {
  S.sourceBusy = true; paintHero();
  const r = await api.use_source(kind, path || null);
  S.sourceBusy = false;
  if (r.firmware) {
    S.source = r; paintHero();
    if (await ask({ title: '这是一个固件包', body: `<span class="mono">${esc(r.firmware.split(/[\\/]/).pop())}</span> 是系统固件，不是整合包。要把它加到「固件」里吗？`, ok: '加到固件' })) {
      const a = await addFirmware(r.firmware); if (a.path) nav('fw');
    }
    return;
  }
  S.source = r; loadEmu();
  if (r.error && kind === 'local') tell('不能用这个压缩包', esc(r.error));
  if (S.card && S.phase === 'ready') await loadPlan(); else paintHero();
  loadExtras();     // 下载菜单的地址写在整合包里，换了整合包可能要重新读
  // 整合包和固件放在一起的包：整合包已经用上了，固件问一下要不要也加进「固件」
  if (r.also_firmware && r.also_firmware.length) {
    const names = r.also_firmware.map(n => `<b>${esc(n)}</b>`).join('、');
    if (await ask({ title: '里面还有固件', body: `这个压缩包里除了整合包，还有系统固件 ${names}。已经用里面的整合包了，要把固件也加到「固件」里吗？之后可以在「固件」里放进存储卡。`, ok: '加到固件', cancel: '不用' })) {
      const a = await addFirmware(r.archive); if (a.path) toast(`已加到「固件」：${a.names.join('、')}`);
    }
  }
}
/* 加到本地固件：大的包要拿出固件那部分，会花一点时间 */
async function addFirmware(path) {
  toast('正在加到「固件」…');
  const r = await api.firmware_add(path);
  if (r.error) tell('没有加进去', esc(r.error));
  return r;
}
/* 附加功能：整合包菜单里的设置和下载内容（见 core/extras.py）。读好了重新计算一次，勾了的会算进步骤 */
async function loadExtras(reload) {
  if (!S.extras || reload) { S.extras = { loading: true }; paintExtras(); }
  const no = S.exNo = (S.exNo || 0) + 1, card = S.card;
  S.exAt = Date.now();
  const r = await api.extras(card ? card.path : null, !!reload);
  if (no !== S.exNo || S.card !== card) return;      // 读的时候又读了一次或者换了卡：用后读的
  S.extras = r; paintExtras();
  if (S.card && S.phase === 'ready') loadPlan();
}
async function loadPlan() {
  if (!S.card) return;
  const card = S.card, no = ++S.planNo, st = await api.card_stamp(card.path), plan = await api.plan(card.path);
  if (S.card !== card || S.planNo !== no) return;
  if (plan.error) { await tell('这张卡用不了', esc(plan.error)); reset(); return; }
  // 点开过的文件夹先读好新内容再换上，免得列表闪一下"正在读取"
  const dirs = new Map();
  for (const path of S.lazy.keys()) { const kids = await api.children(card.path, path); dirs.set(path, Array.isArray(kids) ? kids : []); }
  if (S.card !== card || S.planNo !== no) return;
  if (st.stamp) S.stamp = st.stamp;     // 先取指纹再算：算的过程中卡又变了，下一轮还会再算一次
  S.plan = plan; S.lazy = dirs; S.source = plan.source.kind === 'none' && S.source.error ? { ...plan.source, error: S.source.error } : plan.source;
  if (S.page !== 'update' || !$('#groups')) return;
  const main = $('#main'), top = main.scrollTop;
  paintDevice(); paintHero(); paintGroups();
  main.scrollTop = top;
}

window.addEventListener('pywebviewready', async () => {
  api = window.pywebview.api;
  const info = await api.ready();
  applyTheme(info.settings.theme);
  S.opts = await api.options();
  drawSide(); draw();
  loadSource('online'); watchCards();
});
