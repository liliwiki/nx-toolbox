/* 美化：页面状态、框架、存储卡、启动。
   其余几个文件：screens.js 界面一览，editor.js 替换窗口（选图、裁剪、写入），layouts.js 主题的布局，history.js 修改记录。 */

let api;
const S = { page: 'screens', cards: [], card: null, data: null, thumbs: new Map(), gen: 0, notice: '', skip: null, job: false, opts: {} };
const VIEW = {};
const POLL_CARDS_MS = 1500, POLL_CARD_MS = 2500;   // 没选卡时 1.5 秒找一次卡；选了卡 2.5 秒看一次它还在不在

/* ---------- 框架 ---------- */
const { drawSide, nav, draw } = toolShell({ state: S, api: () => api, brand: '美化', views: VIEW, pages: [
  { id: 'screens', name: '界面', title: '美化', icon: 'brush' },
  { id: 'history', name: '修改记录', title: '修改记录', icon: 'clock' }] });

/* ---------- 存储卡 ---------- */
async function watchCards() {
  for (;;) {
    try {
      if (S.job) { /* 正在写入，不打扰 */ }
      else if (S.card) {
        const card = S.card, r = await api.card(card.path);
        if (r.error && S.card === card && !S.job) { S.notice = '存储卡已断开。再插上会自动识别。'; if (sheetClose) sheetClose(); reset(); }
      } else {
        const cards = await api.cards();
        // 用户点过"换一张卡"的那张不自动选回去；它被拔掉之后，下次插上照常识别
        if (S.skip && !cards.some(c => c.path === S.skip)) S.skip = null;
        if (JSON.stringify(cards.map(c => c.path)) !== JSON.stringify(S.cards.map(c => c.path))) {
          S.cards = cards;
          if (cards.length === 1 && cards[0].path !== S.skip) pick(cards[0]);
          else draw(true);
        }
      }
    } catch (e) { /* 读卡偶尔失败不要紧，下一轮再试 */ }
    await sleep(S.card ? POLL_CARD_MS : POLL_CARDS_MS);
  }
}
function pick(card) { S.card = card; S.data = null; S.thumbs.clear(); S.notice = ''; draw(); load(); }
function reset() { S.gen++; S.card = null; S.data = null; S.thumbs.clear(); S.cards = []; draw(); }
async function pickFolder() {
  const r = await api.pick_card();
  if (r.cancelled) return;
  if (r.error) { tell('不能用这个位置', esc(r.error)); return; }
  if (!r.card.looks_like_sd && !await ask({ title: '这里不像 Switch 存储卡', body: `<span class="mono">${esc(r.card.path)}</span> 里没有 atmosphere、bootloader、emuMMC 或 Nintendo 文件夹。确定要用它吗？`, ok: '仍然使用' })) return;
  pick(r.card);
}

/* 读卡上有哪些界面。thumbs 为 true 时连缩略图一起重新读（卡上的文件可能被改过） */
async function load(thumbs = true) {
  const card = S.card; if (!card) return;
  const gen = ++S.gen;
  const r = await api.overview(card.path);
  if (S.card !== card || S.gen !== gen) return;
  if (r.error) { await tell('这张卡用不了', esc(r.error)); reset(); return; }
  if (thumbs) S.thumbs.clear();
  S.data = r;
  if (S.page === 'screens') draw(true);
  loadThumbs(card, gen);
}

/* 缩略图一个个读，读到一个换上一个。旧格式的主题要解压，慢的不挡住快的 */
async function loadThumbs(card, gen) {
  const items = (S.data?.sections || []).flatMap(s => s.items).filter(i => !i.soon && !i.new && i.shape !== 'action' && !S.thumbs.has(i.id) && (i.ok || i.file));
  for (const item of items) {
    if (S.card !== card || S.gen !== gen) return;
    const t = await api.thumb(card.path, item.id);
    if (S.card !== card || S.gen !== gen) return;
    S.thumbs.set(item.id, t);
    paintThumb(item.id);
  }
}

/* 写入或撤销之后：卡上的信息（剩余空间）和界面都重新读 */
async function afterChange() {
  const card = S.card; if (!card) return;
  const r = await api.card(card.path);
  if (r.card && S.card === card) S.card = r.card;
  await load();
}

/* 撤销一次修改。文件在那之后又被改过的话先问一下 */
async function undoRecord(id, title) {
  if (!S.card) return false;
  let r = await api.undo(S.card.path, id, false);
  if (r.changed) {
    const list = r.changed.map(f => `<div class="mono">${esc(f)}</div>`).join('');
    if (!await ask({ title: '这些文件在那之后又被改过', body: `${list}<p style="margin-top:8px">可能又替换过一次，或者换过包。撤销会把它们改回「${esc(title)}」之前的样子，之后的改动会丢掉。</p>`, ok: '仍然撤销', danger: true })) return false;
    r = await api.undo(S.card.path, id, true);
  }
  if (r.error) { tell('没能撤销', esc(r.error)); return false; }
  toast(`已撤销：${r.record.title}`);
  await afterChange();
  return true;
}

window.addEventListener('pywebviewready', async () => {
  api = window.pywebview.api;
  const info = await api.ready();
  applyTheme(info.settings.theme);
  S.opts = await api.options();
  drawSide(); draw();
  watchCards();
});
