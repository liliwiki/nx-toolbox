/* 主题的布局：替换窗口里「布局」那一行、可选项，以及选布局的页面（布局商店）。

   布局包从下载站下到本机（core/store.py），之后没网也能用。
   每个布局带一张透明的预览图（深色、浅色系统主题各一张），盖在背景上看效果。
   选布局的页面就在替换窗口里切换显示，不另开窗口（窗口同时只能开一个）。 */

const LAY = { scheme: 'dark', ovl: new Map(), small: new Map(), list: new Map() };   // list：界面 → 布局列表，下载新的布局包后清掉
const CARD_W = 400, CARD_H = 225;

function overlaySrc(uuid) {
  const key = `${uuid}:${LAY.scheme}`;
  if (!LAY.ovl.has(key)) LAY.ovl.set(key, api.store_overlay(uuid, LAY.scheme).then(r => r.src || '').catch(() => ''));
  return LAY.ovl.get(key);
}

/* 卡片上用的小预览图。原图是 1280×720，几十张原图一起放在列表里太占内存，缩小一份 */
function overlaySmall(uuid) {
  const key = `${uuid}:${LAY.scheme}`;
  if (!LAY.small.has(key)) LAY.small.set(key, overlaySrc(uuid).then(async src => {
    if (!src) return '';
    try {
      const img = new Image(); img.src = src; await img.decode();
      const c = document.createElement('canvas'); c.width = CARD_W; c.height = CARD_H;
      const x = c.getContext('2d'); x.imageSmoothingQuality = 'high'; x.drawImage(img, 0, 0, CARD_W, CARD_H);
      return c.toDataURL('image/png');
    } catch (e) { return ''; }
  }));
  return LAY.small.get(key);
}

/* el 是替换窗口；item 是要改的主题（或新建主题）；target 是主题用在哪个界面；
   background() 给出现在的背景图（data URI 或空），用来垫在预览图下面；onChange() 布局变了时调用。 */
function layoutPanel(el, { item, target, background, onChange }) {
  const isNew = !!item.new;
  const row = $('#layRow', el), opts = $('#layOpts', el), ed = $('#ed', el), pk = $('#picker', el);
  const foot = $('.sheet-f', el), stage = $('#stage', el), ovl = $('#ovl', el);
  let choice = isNew ? { mode: 'none' } : { mode: 'keep' };
  let polling = 0;

  function paintRow() {
    let main, sub;
    if (choice.mode === 'store') { main = choice.layout.name; sub = choice.layout.author ? `作者 ${choice.layout.author}` : ''; }
    else if (choice.mode === 'import') { main = choice.name; sub = '导入的布局文件'; }
    else if (choice.mode === 'keep' && item.layout) { main = item.layout; sub = '现在的布局，不改'; }
    else if (choice.mode === 'none' && !isNew) { main = '系统默认'; sub = '去掉这个主题的布局'; }
    else { main = '系统默认'; sub = isNew ? '只换背景' : '这个主题没有布局'; }
    const fw = choice.mode === 'store' && choice.layout.firmware ? `<span class="tag">需要 ${esc(choice.layout.firmware)} 以上</span>` : '';
    row.innerHTML = `<span class="k">布局</span><div class="v"><strong>${esc(main)}</strong><span class="small muted">${esc(sub)}</span></div>${fw}
      <button class="btn" id="layPick" ${target ? '' : 'disabled title="这个主题没写用在哪个界面"'}>${choice.mode === 'store' || choice.mode === 'import' ? '换一个…' : '选择布局…'}</button>`;
    $('#layPick', row).onclick = openPicker;
  }

  /* ---- 可选项 ---- */
  const numText = n => String(+(+n).toFixed(4));
  /* 填的值不对时返回原因（和后端 layouts._parse_input 的说法一样），没问题返回空字符串 */
  function badValue(o, v) {
    if (v === undefined) return '';
    const ranged = o.low !== null && o.low !== undefined;
    if (o.kind === 'INTEGER' || o.kind === 'DECIMAL') {
      const s = String(v).trim(), n = Number(s);
      if (!s || !Number.isFinite(n)) return `「${o.name}」要填一个数字`;
      if (o.kind === 'INTEGER' && !Number.isInteger(n)) return `「${o.name}」要填整数`;
      if (ranged && (n < o.low || n > o.high)) return `「${o.name}」要在 ${numText(o.low)} 到 ${numText(o.high)} 之间`;
    } else if (o.kind === 'STRING' && ranged) {
      const len = [...String(v)].length;
      if (len < o.low || len > o.high) return `「${o.name}」要 ${numText(o.low)} 到 ${numText(o.high)} 个字`;
    }
    return '';
  }
  function mark(input, o) {
    const bad = !input.disabled && !!badValue(o, input.value);
    input.classList.toggle('bad', bad);
    if (bad) input.setAttribute('aria-invalid', 'true'); else input.removeAttribute('aria-invalid');
  }
  function optHtml(o, i) {
    const v = choice.choices[o.key], name = esc(o.name);
    if (o.kind === 'TOGGLE') return `<div class="opt"><span>${name}</span><button class="sw" role="switch" aria-checked="${!!v}" aria-label="${name}" data-i="${i}"></button></div>`;
    if (o.kind === 'SELECT') return `<div class="opt"><span>${name}</span><select class="inp" data-i="${i}" aria-label="${name}"><option value="">不改</option>
      ${o.choices.map(c => `<option value="${esc(c.uuid)}" ${v === c.uuid ? 'selected' : ''}>${esc(c.label)}</option>`).join('')}</select></div>`;
    const on = v !== undefined;
    let input;
    if (o.kind === 'COLOR') input = `<input type="color" class="clr" data-i="${i}" value="${esc(on ? v : '#ffffff')}" aria-label="${name}" ${on ? '' : 'disabled'}>`;
    else {
      const isNum = o.kind !== 'STRING', ranged = o.low !== null && o.low !== undefined;
      const hint = ranged ? `${numText(o.low)} – ${numText(o.high)}${isNum ? '' : ' 个字'}` : '';
      const attrs = isNum ? `type="number" step="${o.kind === 'INTEGER' ? 1 : 'any'}" ${ranged ? `min="${o.low}" max="${o.high}"` : ''}` : 'type="text"';
      input = `<input class="inp" ${attrs} data-i="${i}" value="${esc(on ? v : '')}" placeholder="${esc(hint)}" aria-label="${name}" ${on ? '' : 'disabled'}>`;
    }
    return `<div class="opt"><span>${name}</span>${input}<button class="sw" role="switch" aria-checked="${on}" aria-label="使用${name}" data-t="${i}"></button></div>`;
  }
  function paintOpts() {
    const list = choice.mode === 'store' ? choice.layout.options : [];
    opts.hidden = !list.length;
    if (!list.length) { opts.innerHTML = ''; return; }
    opts.innerHTML = `<div class="small muted">可选项（不选就是作者的默认样子）</div>${list.map(optHtml).join('')}`;
    $$('[data-i]', opts).forEach(c => {
      const o = list[+c.dataset.i];
      if (o.kind === 'TOGGLE') c.onclick = () => { const on = c.getAttribute('aria-checked') !== 'true'; c.setAttribute('aria-checked', on); if (on) choice.choices[o.key] = true; else delete choice.choices[o.key]; };
      else if (o.kind === 'SELECT') c.onchange = () => { if (c.value) choice.choices[o.key] = c.value; else delete choice.choices[o.key]; };
      else c.oninput = () => { choice.choices[o.key] = c.value; mark(c, o); };
    });
    $$('[data-t]', opts).forEach(t => t.onclick = () => {
      const o = list[+t.dataset.t], input = $(`[data-i="${t.dataset.t}"]`, opts), on = t.getAttribute('aria-checked') !== 'true';
      t.setAttribute('aria-checked', on); input.disabled = !on;
      if (on) {
        if (!input.value) input.value = o.kind === 'COLOR' ? '#ffffff' : o.kind === 'STRING' ? '' : numText(o.low ?? 0);
        choice.choices[o.key] = input.value; input.focus();
      } else delete choice.choices[o.key];
      mark(input, o);
    });
  }

  /* ---- 预览：选了商店里的布局，就把它的预览图盖在右边的图上 ---- */
  async function paintStage() {
    const want = choice;
    const src = choice.mode === 'store' ? await overlaySrc(choice.layout.uuid) : '';
    if (want !== choice) return;
    ovl.hidden = !src; if (src) ovl.src = src; else ovl.removeAttribute('src');
    stage.classList.toggle('has-lay', !!src);
  }

  function set(next) {
    choice = next;
    paintRow(); paintOpts(); paintStage(); onChange();
  }

  /* ---- 选布局的页面 ---- */
  function openPicker() {
    if (!target) return;
    ed.hidden = true; pk.hidden = false; if (foot) foot.hidden = true;
    pk.innerHTML = `<div class="pk-h"><button class="btn txt" id="pkBack">${ic('back', 16)}返回</button>
        <input class="inp" id="pkQ" placeholder="搜索布局名或作者" aria-label="搜索布局">
        <div class="seg" id="pkScheme" title="预览图按主机的深色或浅色系统主题"><span class="th"></span><button data-v="dark">深色</button><button data-v="light">浅色</button></div></div>
      <div id="pkBody" class="pk-b"></div><input type="file" id="pkFile" accept=".json,application/json" hidden>`;
    $('#pkBack', pk).onclick = closePicker;
    $('#pkQ', pk).oninput = filter;
    seg($('#pkScheme', pk), LAY.scheme, v => { LAY.scheme = v; $$('.lcard[data-u]', pk).forEach(b => { if (b.dataset.seen) want(b); }); paintStage(); });
    const file = $('#pkFile', pk);
    file.onchange = async () => { const f = file.files[0]; file.value = ''; if (f) importFile(f); };
    loadStore();
  }
  function closePicker() {
    polling++; queue.length = 0;
    pk.hidden = true; pk.innerHTML = ''; ed.hidden = false; if (foot) foot.hidden = false;
  }
  const body = () => $('#pkBody', pk);

  async function loadStore() {
    body().innerHTML = `<div class="pk-empty"><span class="spin"></span></div>`;
    const st = await api.store_state();
    if (pk.hidden) return;
    if (st.job && st.job.running) { watchJob(); return; }
    if (!st.have) { paintDownload(); return; }
    await paintList();
    if (!st.due) return;
    const r = await api.store_check();          // 隔一段时间问一下下载站有没有新的
    const slot = !pk.hidden && $('#pkUpd', pk);
    if (r.newer && slot) {
      slot.innerHTML = ` · 有新的布局 <button class="btn txt" id="pkUpdate">更新</button>`;
      $('#pkUpdate', pk).onclick = startDownload;
    }
  }

  function paintDownload(error = '') {
    body().innerHTML = `<div class="pk-empty">${ic('layers', 40)}<h3>${error ? '没能下载布局' : '先下载布局'}</h3>
      <p class="muted">${error ? esc(error) : '布局来自 Themezer 社区，一共 20 MB 左右。下载一次，以后没网也能用。'}</p>
      <div class="row"><button class="btn" id="pkImp2">导入布局文件…</button><button class="btn pri" id="pkDl">${error ? '重试' : '下载'}</button></div></div>`;
    $('#pkDl', pk).onclick = startDownload;
    $('#pkImp2', pk).onclick = () => $('#pkFile', pk).click();
  }

  async function startDownload() {
    const r = await api.store_update();
    if (r.error) { paintDownload(r.error); return; }
    watchJob();
  }

  async function watchJob() {
    const gen = ++polling;
    body().innerHTML = `<div class="pk-empty"><h3>正在下载布局…</h3><div class="pbar"><i id="pkBar"></i></div>
      <span class="small muted" id="pkDetail">正在连接下载站…</span><button class="btn" id="pkStop">停止</button></div>`;
    $('#pkStop', pk).onclick = () => api.store_cancel();
    for (;;) {
      const j = await api.store_job();
      if (gen !== polling || pk.hidden) return;
      if (!j) { loadStore(); return; }
      $('#pkBar', pk).style.width = `${Math.round(j.frac * 100)}%`;
      if (j.detail) $('#pkDetail', pk).textContent = j.detail;
      if (!j.running) {
        if (j.error) paintDownload(j.error);
        else if (j.cancelled) loadStore();
        else { LAY.list.clear(); LAY.ovl.clear(); LAY.small.clear(); toast(`已下载 ${j.result.count} 个布局`); await paintList(); }
        return;
      }
      await sleep(250);
    }
  }

  async function paintList() {
    let data = LAY.list.get(target);
    if (!data) {
      const r = await api.store_layouts(target);
      if (pk.hidden) return;
      if (r.error) { paintDownload(r.error); return; }
      LAY.list.set(target, data = r);
    }
    const bg = background(), on = choice.mode === 'store' ? choice.layout.uuid : '';
    const plain = (mode, title, sub, extra = '') => `<button class="lcard ${choice.mode === mode ? 'on' : ''}" data-m="${mode}">
      <div class="lshot">${extra}</div><div class="lmeta"><strong>${esc(title)}</strong><span class="d">${esc(sub)}</span></div></button>`;
    const special = [
      !isNew && plain('keep', item.layout ? '保留现在的布局' : '不改布局', item.layout || '系统默认'),
      (isNew || item.layout) && plain('none', isNew ? '不用布局' : '去掉布局', '系统默认的样子'),
      `<button class="lcard ${choice.mode === 'import' ? 'on' : ''}" data-m="import"><div class="lshot imp">${ic('file', 28)}</div>
        <div class="lmeta"><strong>导入布局文件…</strong><span class="d">${choice.mode === 'import' ? esc(choice.name) : 'Themezer 网站下载的 layout.json'}</span></div></button>`,
    ].filter(Boolean).join('');
    const cards = data.layouts.map(l => `<button class="lcard ${l.uuid === on ? 'on' : ''}" data-u="${esc(l.uuid)}" title="${esc(l.desc)}">
      <div class="lshot"><img alt="" hidden></div>
      <div class="lmeta"><strong>${esc(l.name)}</strong><span class="d">${esc(l.author ? '作者 ' + l.author : '')}</span></div>
      <div class="row">${l.firmware ? `<span class="tag">需要 ${esc(l.firmware)} 以上</span>` : ''}${l.options.length ? `<span class="tag info">${l.options.length} 个可选项</span>` : ''}</div></button>`).join('');
    body().innerHTML = `<div class="small muted">来自 Themezer 社区的 ${data.layouts.length} 个布局${data.fetched ? ` · ${esc(data.fetched)} 下载` : ''}<span id="pkUpd"></span></div>
      <div class="lgrid" style="${bg ? `--bg:url(${bg})` : ''}">${special}${cards}</div>
      <p class="small faint">布局由 Themezer 社区的作者制作，按 MPL-2.0 许可使用。换布局在主机上用 NXThemes Installer 安装主题后生效。</p>`;
    $$('.lcard', pk).forEach(b => b.onclick = () => {
      const m = b.dataset.m;
      if (m === 'import') { $('#pkFile', pk).click(); return; }
      if (m) { closePicker(); set({ mode: m }); return; }
      const l = data.layouts.find(x => x.uuid === b.dataset.u);
      closePicker(); set({ mode: 'store', layout: l, choices: {} });
    });
    const root = $('.sheet-b', el);
    const seen = new IntersectionObserver(es => es.forEach(e => {
      if (!e.isIntersecting) return;
      seen.unobserve(e.target); e.target.dataset.seen = 1; want(e.target);
    }), { root, rootMargin: '200px' });
    $$('.lcard[data-u]', pk).forEach(b => seen.observe(b));
    filter();
  }

  function filter() {
    const q = ($('#pkQ', pk)?.value || '').trim().toLowerCase();
    $$('.lcard[data-u]', pk).forEach(b => { b.hidden = !!q && !b.textContent.toLowerCase().includes(q); });
  }

  // 预览图一张张读：布局包里的 PNG 不小，一起要会卡住
  const queue = []; let pumping = false;
  function want(b) { queue.push(b); pump(); }
  async function pump() {
    if (pumping) return;
    pumping = true;
    while (queue.length) {
      const b = queue.shift();
      if (!b.isConnected) continue;
      const src = await overlaySmall(b.dataset.u), img = $('img', b);
      if (src && img) { img.src = src; img.hidden = false; }
    }
    pumping = false;
  }

  async function importFile(f) {
    if (f.size > 4 * 1024 * 1024) { toast('这个文件太大了，不像布局'); return; }
    const text = await f.text();
    // 在这里就检查是不是布局、是不是给这个界面用的，不用等到写入才报错
    const r = await api.check_layout_file(text, target);
    if (r.error) { toast(r.error); return; }
    if (pk.hidden) return;
    let d = {};
    try { d = JSON.parse(text) || {}; } catch (e) { /* Python 认得的写法（比如 NaN）这里不一定认得，只是拿不到名字 */ }
    closePicker();
    set({ mode: 'import', text, name: d.PatchName || f.name.replace(/\.json$/i, '') });
  }

  paintRow(); paintOpts();
  return {
    changed: () => isNew ? choice.mode === 'store' || choice.mode === 'import' : choice.mode !== 'keep',
    payload() {
      if (choice.mode === 'keep' || (choice.mode === 'none' && isNew)) return undefined;
      if (choice.mode === 'none') return { none: true };
      if (choice.mode === 'import') return { import: choice.text };
      return { uuid: choice.layout.uuid, choices: { ...choice.choices } };
    },
    /* 写入前检查可选项：第一个填得不对的，给出原因和它的输入框 */
    problem() {
      if (choice.mode !== 'store') return null;
      for (const [i, o] of choice.layout.options.entries()) {
        const msg = badValue(o, choice.choices[o.key]);
        if (msg) return { msg, input: $(`[data-i="${i}"]`, opts) };
      }
      return null;
    },
    setTarget(t) { target = t; if (choice.mode === 'store' || choice.mode === 'import') set({ mode: 'none' }); },
    picking: () => !pk.hidden,
  };
}
