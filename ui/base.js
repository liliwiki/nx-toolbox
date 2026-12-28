// 启动器和所有工具共用的小工具：图标、提示、弹层、分段控件。
const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
const RM = matchMedia('(prefers-reduced-motion: reduce)').matches, EASE = 'cubic-bezier(.32,.72,0,1)';
const sleep = ms => new Promise(r => setTimeout(r, ms)), fmt = n => Number(n).toLocaleString('en-US');
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

const ICONS = {
  sd: '<path d="M7 3h8l4 4v12a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z"/><path d="M9 7v3M12 7v3M15 8v2"/>',
  swap: '<path d="M4 8h13m0 0-3-3m3 3-3 3M20 16H7m0 0 3-3m-3 3 3 3"/>',
  chip: '<rect x="7" y="7" width="10" height="10" rx="2"/><path d="M10 3v4M14 3v4M10 17v4M14 17v4M3 10h4M3 14h4M17 10h4M17 14h4"/>',
  clock: '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>',
  list: '<path d="M8 7h11M8 12h11M8 17h11M4.5 7h.01M4.5 12h.01M4.5 17h.01"/>',
  gear: '<circle cx="12" cy="12" r="3"/><path d="M12 3v2M12 19v2M3 12h2M19 12h2M5.6 5.6l1.4 1.4M17 17l1.4 1.4M5.6 18.4 7 17M17 7l1.4-1.4"/>',
  chev: '<path d="m9 6 6 6-6 6"/>', down: '<path d="m6 9 6 6 6-6"/>', back: '<path d="m15 6-6 6 6 6"/>',
  check: '<path d="m5 12.5 4.5 4.5L19 7.5"/>', dash: '<path d="M6 12h12"/>', x: '<path d="M6 6l12 12M18 6 6 18"/>',
  arrow: '<path d="M4 12h15m0 0-5-5m5 5-5 5"/>',
  lock: '<rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/>',
  game: '<rect x="3" y="7" width="18" height="10" rx="5"/><path d="M8 10v4M6 12h4M15.5 11h.01M17.5 13h.01"/>',
  key: '<circle cx="8" cy="15" r="4"/><path d="m11 12 8-8m-3 3 2 2"/>',
  save: '<path d="M5 4h11l3 3v13H5z"/><path d="M8 4v5h7V4M8 20v-6h8v6"/>',
  spark: '<path d="M12 3l2 6 6 2-6 2-2 6-2-6-6-2 6-2z"/>',
  pad: '<rect x="4" y="4" width="16" height="16" rx="3"/><path d="M9 9h6v6H9z"/>',
  tag: '<path d="M4 4h7l9 9-7 7-9-9z"/><path d="M8 8h.01"/>',
  layers: '<path d="m12 4 8 4-8 4-8-4zM4 12l8 4 8-4M4 16l8 4 8-4"/>',
  brush: '<path d="M14 4l6 6-8 8H6v-6z"/><path d="M4 20h4"/>',
  folder: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
  file: '<path d="M7 3h7l4 4v12a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z"/><path d="M14 3v4h4"/>',
  plug: '<path d="M9 3v5M15 3v5M7 8h10v3a5 5 0 0 1-10 0zM12 16v5"/>',
  eject: '<path d="M12 5 5 14h14zM5 18h14"/>',
  disk: '<circle cx="12" cy="12" r="8.5"/><circle cx="12" cy="12" r="2.2"/><path d="M12 3.5v3"/>',
  bolt: '<path d="M13 3 5 13h6l-1 8 8-10h-6z"/>',
  grid: '<rect x="4" y="4" width="7" height="7" rx="1.5"/><rect x="13" y="4" width="7" height="7" rx="1.5"/><rect x="4" y="13" width="7" height="7" rx="1.5"/><rect x="13" y="13" width="7" height="7" rx="1.5"/>',
  find: '<circle cx="11" cy="11" r="6"/><path d="m20 20-4.5-4.5"/>',
  warn: '<path d="M12 4 2.8 19.5h18.4z"/><path d="M12 10v4.5M12 17h.01"/>',
  box: '<path d="m4 8 8-4 8 4v8l-8 4-8-4z"/><path d="m4 8 8 4 8-4M12 12v8"/>',
};
const ic = (n, s = 18, c = '') => `<svg class="${c}" width="${s}" height="${s}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[n] || ICONS.box}</svg>`;

// 工具的应用图标。做法参照苹果自己的图标：一个色相的饱满渐变做底，
// 前景是几块半透明、互相叠压的实心形状，靠透明度分出前后，不加高光条和描边。
// 图标的内容由工具自己提供（工具文件夹里的 icon.json）：
//   { from, to 底色渐变, shade 投影的颜色, layers: [{ d 形状, opacity, shadow 带投影, front 最前面那层, move 平移 }] }
// 没有提供的显示成三个点。
const NO_ICON = { from: '#C7C7CC', to: '#8E8E93', shade: '#5B5B60', layers: [] };
let appIconCount = 0;
function appIcon(icon, small) {
  icon = icon && icon.layers ? icon : NO_ICON;
  const id = 'ai' + (++appIconCount);
  // 形状用同色粗描边把尖角磨圆
  const art = icon.layers.length ? icon.layers.map(l => {
    const fill = l.front ? `url(#${id}g)` : '#fff';
    return `<g${l.opacity ? ` opacity="${+l.opacity}"` : ''}${l.shadow ? ` filter="url(#${id}s)"` : ''}${l.move ? ` transform="translate(${esc(l.move)})"` : ''}><path d="${esc(l.d)}" fill="${fill}" stroke="#fff" stroke-width="7" stroke-linejoin="round"/></g>`;
  }).join('') : '<g opacity=".9" fill="#fff"><circle cx="40" cy="60" r="7"/><circle cx="60" cy="60" r="7"/><circle cx="80" cy="60" r="7"/></g>';
  return `<span class="ti ${small ? 'sm' : ''}" style="--i3:${esc(icon.to)}"><svg viewBox="0 0 120 120" aria-hidden="true">
    <defs>
      <linearGradient id="${id}b" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${esc(icon.from)}"/><stop offset="1" stop-color="${esc(icon.to)}"/></linearGradient>
      <radialGradient id="${id}h" cx=".28" cy=".12" r=".95"><stop offset="0" stop-color="#fff" stop-opacity=".3"/><stop offset=".6" stop-color="#fff" stop-opacity="0"/></radialGradient>
      <linearGradient id="${id}g" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#fff"/><stop offset="1" stop-color="#fff" stop-opacity=".86"/></linearGradient>
      <filter id="${id}s" x="-30%" y="-30%" width="160%" height="170%"><feDropShadow dx="0" dy="3" stdDeviation="3" flood-color="${esc(icon.shade)}" flood-opacity=".32"/></filter>
    </defs>
    <rect width="120" height="120" rx="27" fill="url(#${id}b)"/><rect width="120" height="120" rx="27" fill="url(#${id}h)"/>
    ${art}</svg></span>`;
}

// 这个工具自己的图标（icon.json），打开页面时由 host.render_page 填进来；启动器里是空的
const TOOL_ICON = null/*TOOL_ICON*/;

/* 新版外观的页头：大标题、一句说明、主按钮，右边是工具自己的图标。title、lead、body 都是 HTML，外面来的文字先 esc。
   主按钮加上 data-main，页面往下滚、它看不见了，导航栏右边会出现同一个按钮；
   按下去要清空东西的，再加 data-warn="会清空游戏和存档"，这句话跟着按钮一起出现在导航栏里。
   art 是右边的图，不写就是工具图标，完成页用 OK_MARK。 */
const pageHead = (title, lead = '', body = '', art = TOOL_ICON ? appIcon(TOOL_ICON) : '') => `<header class="head"><div class="head-t"><h1>${title}</h1>${lead ? `<p class="lead">${lead}</p>` : ''}${body}</div>${art}</header>`;
// 列表里的彩色小图标，和侧栏的是一套
const tile = (icon, tint) => `<span class="gi tint" style="--tint:${esc(tint)}">${ic(icon)}</span>`;
// 要在主机上一步一步做的事：[[标题, 说明]…]，都是 HTML
const stepList = list => `<div class="card">${list.map(([title, text], i) => `<div class="li nth"><span class="no">${i + 1}</span><div><strong>${title}</strong>${text ? `<span class="d">${text}</span>` : ''}</div></div>`).join('')}</div>`;
// 工具要用密钥、卡上又没有时，在主机上怎么提取（NX_Extract 由工具放到卡上）
const KEY_STEPS = [
  ['在 hekate 里打开 Payloads，点 NX_Extract', '卡是从读卡器连的，先插回主机。数据线也连上电脑'],
  ['点「单独提取」，再点「提取正版系统密钥」', '虚拟系统用的也是这一份。只读取主机，不改动系统'],
  ['做完点「把卡连到电脑」', '也可以关机，把卡插回读卡器。连上以后这里自动接着做'],
];
const warnLine = text => `<p class="warnline">${ic('warn', 19)}<span>${text}</span></p>`;
const searchBox = (id, hint, value = '') => `<label class="fld">${ic('find', 15)}<input id="${id}" placeholder="${esc(hint)}" value="${esc(value)}"></label>`;

function applyTheme(theme) {
  theme === 'light' || theme === 'dark' ? document.documentElement.dataset.scheme = theme : delete document.documentElement.dataset.scheme;
}

function toast(text) {
  let el = $('#toast');
  if (!el) { el = document.createElement('div'); el.id = 'toast'; el.className = 'toast'; el.setAttribute('role', 'status'); document.body.append(el); }
  el.textContent = text; el.classList.add('show');
  clearTimeout(toast.timer); toast.timer = setTimeout(() => el.classList.remove('show'), 3000);
}

function num(el, to) {
  if (!el) return;
  const from = el._v ?? to; el._v = to;
  if (RM || from === to) { el.textContent = fmt(to); return; }
  const t0 = performance.now();
  (function frame(t) {
    const p = Math.min(1, (t - t0) / 450), e = 1 - Math.pow(1 - p, 4);
    el.textContent = fmt(Math.round(from + (to - from) * e));
    if (p < 1 && el._v === to) requestAnimationFrame(frame);
  })(t0);
}

function seg(el, value, onChange) {
  const th = el.querySelector('.th');
  const place = () => { const b = el.querySelector('button.on'); if (b) { th.style.width = b.offsetWidth + 'px'; th.style.transform = `translateX(${b.offsetLeft}px)`; } };
  $$('button', el).forEach(b => {
    b.classList.toggle('on', b.dataset.v === value);
    b.onclick = () => { if (b.classList.contains('on')) return; $$('button', el).forEach(x => x.classList.toggle('on', x === b)); place(); onChange(b.dataset.v); };
  });
  th.style.transition = 'none'; place(); requestAnimationFrame(() => { place(); th.style.transition = ''; });
}

let sheetClose = null;
function sheet({ title, body, foot = '', sm = false, onOpen }) {
  let sc = $('#scrim');
  if (!sc) { sc = document.createElement('div'); sc.id = 'scrim'; sc.className = 'scrim'; document.body.append(sc); }
  sc.hidden = false;
  sc.innerHTML = `<div class="sheet ${sm ? 'sm' : ''}" role="dialog" aria-modal="true" aria-label="${esc(title)}"><div class="sheet-h"><h3>${esc(title)}</h3><button class="x" data-x aria-label="关闭">${ic('x', 14)}</button></div><div class="sheet-b">${body}</div>${foot ? `<div class="sheet-f">${foot}</div>` : ''}</div>`;
  requestAnimationFrame(() => requestAnimationFrame(() => sc.classList.add('show')));
  const close = () => { sc.classList.remove('show'); sheetClose = null; setTimeout(() => { if (!sc.classList.contains('show')) { sc.hidden = true; sc.innerHTML = ''; } }, RM ? 0 : 320); };
  sheetClose = close;
  sc.onclick = e => { if (e.target === sc || e.target.closest('[data-x]')) close(); };
  onOpen && onOpen(sc.firstElementChild, close);
  return close;
}

function ask({ title, body, ok = '确定', cancel = '取消', danger = false }) {
  return new Promise(resolve => {
    let done = false; const finish = v => { if (!done) { done = true; resolve(v); } };
    sheet({
      title, sm: true, body: `<div class="muted">${body}</div>`,
      foot: `${cancel ? `<button class="btn" data-no>${cancel}</button>` : ''}<button class="btn ${danger ? 'red' : 'pri'}" data-ok>${ok}</button>`,
      onOpen(el, close) {
        el.querySelector('[data-ok]').onclick = () => { finish(true); close(); };
        const no = el.querySelector('[data-no]'); if (no) no.onclick = () => { finish(false); close(); };
        const sc = $('#scrim'), prev = sc.onclick; sc.onclick = e => { prev(e); if (!sheetClose) finish(false); };
      },
    });
  });
}
const tell = (title, body) => ask({ title, body, ok: '好', cancel: '' });

/* 弹出存储卡：eject(force) 调后端。被别的程序占着时说明可能是谁在用，用户同意了再强制弹出。
   返回最后一次的结果，用户取消了是 { cancelled: true } */
async function ejectFlow(eject) {
  let r = await eject(false);
  if (!r.busy) return r;
  if (!await ask({ title: '这张卡正在被别的程序使用', danger: true, ok: '强制弹出', cancel: '先不弹出',
    body: `常见的是：资源管理器里开着这张卡的窗口、别的程序打开了卡上的文件、杀毒软件或搜索索引正在扫描。关掉它们后再点一次「弹出」就能正常弹出。
      <p style="margin-top:8px">也可以强制弹出：那些程序手上开着的文件会失效，它们还没保存的内容会丢。工具箱自己写的内容都已经写完了，不受影响。</p>` })) return { ok: false, cancelled: true };
  return await eject(true);
}

document.addEventListener('keydown', e => { if (e.key === 'Escape') { if (sheetClose) $('#scrim [data-x]')?.click(); $$('.menu.show').forEach(m => m.classList.remove('show')); } });
document.addEventListener('click', e => { if (!e.target.closest('.menu,[data-menu]')) $$('.menu.show').forEach(m => m.classList.remove('show')); });
document.addEventListener('contextmenu', e => { if (!e.target.closest('input,.sel')) e.preventDefault(); });

// 做完时画出来的对勾
const OK_MARK = '<svg class="okmark" viewBox="0 0 56 56" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="28" cy="28" r="26" transform="rotate(-90 28 28)"/><path d="m18 29 7 7 14-15"/></svg>';

/* 工具窗口的框架：侧栏切页、导航栏的标题和返回、跟着后台任务走。页面只管往 views 里填内容。
   state 是页面自己的状态对象，这里只用它的 page 和 job。
   pages：[{ id, name 侧栏上的名字, title 页面标题, icon, bottom 放在侧栏底部 }]
   back()：现在能返回的话给出按钮上的字，不能就返回空；onBack()：点了返回之后做什么。

   新版外观（浮起来的侧栏、彩色小图标、大标题、圆角列表）写 look: 2 就用上，不写的还是原来的样子。用了以后：
   - pages 每一项多一个 tint（小图标的底色）。pages 也可以是函数，侧栏内容跟着状态变；某一项写了 on 就按它决定是不是选中；
   - onNav(id)：侧栏上点的不是页面时自己处理，处理了返回 true；
   - steps()：一步接一步的工具在侧栏里写清楚走到哪了，返回 [{ name, state: 'past' | 'now' | '' }]，只看不能点；
   - 导航栏里的标题自动跟当前页的大标题一样，想写别的就在 h1 上加 data-nav；
   - 页头用 pageHead，危险的提醒用 warnLine，搜索框用 searchBox，都在上面。 */
function toolShell({ state, api, brand, pages, views, back = () => '', onBack = () => {}, look = 1, onNav = () => false, steps = () => [] }) {
  const HIDE_TITLE_AT = 44, UNDER_BAR_AT = 4, POLL_JOB_MS = 150;
  const main = $('#main'), navbar = $('#navbar'), backBtn = $('#back');
  const v2 = look === 2, slot = navbar.lastElementChild;
  const listed = () => typeof pages === 'function' ? pages() : pages;
  // under：内容已经滑到导航栏底下了，这时就要有毛玻璃，不然大标题会和返回按钮叠在一起
  const settle = () => { navbar.classList.toggle('under', main.scrollTop > UNDER_BAR_AT); navbar.classList.toggle('scrolled', main.scrollTop > HIDE_TITLE_AT); if (v2) mirror(); };
  /* 主按钮滚出去了，就在导航栏右边放一个一样的，点它等于点原来那个 */
  function mirror() {
    const h1 = $('#page h1'), name = h1 && (h1.dataset.nav || h1.textContent);
    if (name && $('#navtitle').textContent !== name) $('#navtitle').textContent = name;
    const b = $('#page [data-main]'), gone = !!b && !state.job && b.getBoundingClientRect().bottom < navbar.getBoundingClientRect().bottom;
    const html = gone ? `${b.dataset.warn ? `<span class="navwarn">${esc(b.dataset.warn)}</span>` : ''}<button class="${esc(b.className.replace(/\bbig\b/, ''))}" ${b.disabled ? 'disabled' : ''}>${esc(b.textContent.trim())}</button>` : '';
    navbar.classList.toggle('warned', gone && !!b.dataset.warn);
    if (slot._html === html) return;
    slot._html = html; slot.innerHTML = html;
    if (gone) slot.querySelector('button').onclick = () => $('#page [data-main]')?.click();
  }
  if (v2) {
    $('#shell').classList.add('v2'); slot.classList.add('navgo');
    let waiting = false;
    new MutationObserver(() => { if (waiting) return; waiting = true; requestAnimationFrame(() => { waiting = false; mirror(); }); })
      .observe(main, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ['disabled', 'class', 'data-warn'] });
  }
  const isOn = p => p.on ?? state.page === p.id;
  const navIcon = p => v2 ? `<span class="nt" style="--tint:${esc(p.tint || '#8e8e93')}">${ic(p.icon, 15)}</span>` : ic(p.icon);
  const stepRow = (s, i) => `<li class="nav step ${s.state === 'now' ? 'on' : s.state}" title="${esc(s.name)}" ${s.state === 'now' ? 'aria-current="step"' : ''}><span class="nt">${s.state === 'past' ? ic('check', 14) : i + 1}</span><span>${esc(s.name)}</span></li>`;
  function drawSide() {
    const list = steps(), flow = list.length ? `<ol class="steps">${list.map(stepRow).join('')}</ol>` : '';
    const rows = listed().map(p =>
      `${p.bottom ? '<span class="sp"></span>' : ''}<button class="nav ${isOn(p) ? 'on' : ''}" data-p="${esc(p.id)}" title="${esc(p.name)}" aria-label="${esc(p.name)}" ${isOn(p) ? 'aria-current="page"' : ''}>${navIcon(p)}<span>${esc(p.name)}</span></button>`);
    const end = listed().findIndex(p => p.bottom);
    rows.splice(end < 0 ? rows.length : end, 0, flow);
    $('#side').innerHTML = `<div class="brand">${esc(brand)}</div>` + rows.join('');
    $$('#side button.nav').forEach(x => x.onclick = () => nav(x.dataset.p));
  }
  async function nav(p) {
    if (onNav(p)) return;
    if (p === state.page) return;
    if (state.job) { toast('有任务在进行，完成后再切换'); return; }
    if (!RM) await Promise.race([$('#page').animate([{ opacity: 1 }, { opacity: 0 }], { duration: 130, fill: 'forwards' }).finished, sleep(180)]);
    state.page = p; drawSide(); draw();
  }
  function draw(still) {
    const old = $('#page'), pg = document.createElement('div'), top = main.scrollTop;
    pg.className = 'page' + (still ? ' still' : ''); pg.id = 'page'; old.replaceWith(pg);
    $('#navtitle').textContent = listed().find(p => p.id === state.page)?.title || brand;
    if (backBtn) {
      const label = state.job ? '' : back();
      backBtn.hidden = !label;
      backBtn.innerHTML = label ? ic('chev', 20).replace('<svg', '<svg style="transform:rotate(180deg)"') + esc(label) : '';
    }
    views[state.page](pg);
    main.scrollTop = still ? top : 0;
    settle();
  }
  // 每次进度变化调一次 onTick，结束后返回最后的状态
  async function follow(onTick) {
    state.job = true;
    let last;
    try {
      for (;;) { last = await api().progress(); onTick(last); if (!last.running) break; await sleep(POLL_JOB_MS); }
    } finally { state.job = false; }
    return last;
  }
  const goBack = () => { if (!state.job && back()) onBack(); };
  if (backBtn) backBtn.onclick = goBack;
  main.addEventListener('scroll', settle, { passive: true });
  // 键盘和鼠标侧键也能返回
  document.addEventListener('keydown', e => { if ((e.altKey && e.key === 'ArrowLeft') || e.key === 'BrowserBack') goBack(); });
  document.addEventListener('mouseup', e => { if (e.button === 3) goBack(); });
  return { drawSide, nav, draw, follow };
}

/* 剩余时间：所有工具同一种说法，话是 nxsdk/eta.py 写好的，这里只管显示。
   把 ETA 放进进度条旁边，follow 每次回来调一次 showEta(st)；st 是 progress() 返回的状态。
   没有地方单独放的（按钮、一行小字）用 etaText(st, 要短的吗)，没有数的时候是空的。 */
const ETA = '<span class="eta"></span>';
const etaText = (st, short) => (st && st.running !== false && st.eta && st.eta[short ? 'short' : 'text']) || '';
const showEta = (st, root = document) => $$('.eta', root).forEach(el => { const t = etaText(st); if (el.textContent !== t) el.textContent = t; });

/* 收费工具还能用几次。freeNote 放在页面里要显示的地方，showFree 问一次服务器再填进去；买断过的不显示。
   text：{ temp: 按次买的或临时码还剩 n 次时怎么说（一句话，或者 n => 一句话）, left: n => 还剩 n 次时怎么说（没有免费次数的工具不写）, over: 用完了、要激活时怎么说, held: 这一次留给别的事了怎么说, again: 线刷同一台 30 天内再刷不扣时怎么说 } */
const freeNote = '<p class="small muted freenote" role="status" hidden></p>';
let freeLeft = null;
async function showFree(api, text) {
  const paint = () => {
    const r = freeLeft; if (!r) return;
    const say = r.full ? '' : r.offline && (text.left || r.temp) ? '使用次数记在服务器上，现在连不上激活服务器。开始前要能联网' : r.held ? text.held : r.again ? text.again : r.temp && text.temp ? (typeof text.temp === 'function' ? text.temp(r.temp) : text.temp) : r.left ? text.left(r.left) : text.over;
    $$('.freenote').forEach(p => { p.textContent = say; p.hidden = !say; });
  };
  paint();
  freeLeft = await api.free_left(); paint();
}
