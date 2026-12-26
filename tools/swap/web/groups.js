/* 更新页里的文件分组：按类别、按文件夹层级列出卡上的东西，勾选保留或清除；还有规则浮层 */

/* 正版系统、虚拟系统、密钥和证书可以取消保留，但要再确认一次 */
const GUARD_WARNING = {
  emu: '这是正版系统的数据（Nintendo）和虚拟系统（emuMMC），里面有已安装的游戏。体积太大，<b>不会存进快照</b>，清掉之后无法恢复。',
  games: '这些是放在卡上的游戏安装包。体积太大，<b>不会存进快照</b>，清掉之后无法恢复，只能重新拷贝。',
  media: '这些是放在卡上的视频和音乐。体积太大，<b>不会存进快照</b>，清掉之后无法恢复。',
  emus: '这些是模拟器、ROM 和模拟器里的存档。体积太大，<b>不会存进快照</b>，清掉之后无法恢复。',
  ports: '这些是移植游戏，里面有游戏文件，可能还有存档。体积太大，<b>不会存进快照</b>，清掉之后无法恢复，只能重新拷贝。',
  keys: '联网证书是给真实系统刷机用的。<br><br>大气层只有在能正常进入真实系统或虚拟系统时才会提取它，进不去就提取不了。虚拟系统又是从真实系统复制出来的，所以两个系统都进不去时，想修复真实系统只能刷机；那时如果没有联网证书，就只能刷成被封禁（ban）的机器。<br><br>除非你在别处另有备份，否则不要清掉。',
};
async function confirmDrop(group, what) {
  if (group.kind !== 'guard') return true;
  return ask({ title: `不保留「${what}」？`, danger: true, ok: '不保留', body: GUARD_WARNING[group.id] });
}

/* 类别里的文件按文件夹层级显示，可以一层层点进去 */
const INDENT = 22, ROW_PAD = 18, CARD_ROOT = '';
function buildTree(items) {
  const root = { kids: new Map() };
  for (const item of items) {
    const parts = item.path.split('/');
    let node = root;
    parts.forEach((part, i) => {
      if (!node.kids.has(part)) node.kids.set(part, { name: part, path: parts.slice(0, i + 1).join('/'), kids: new Map() });
      node = node.kids.get(part);
    });
    node.item = item;
  }
  return root;
}
const leavesOf = node => node.item ? [node.item] : [...node.kids.values()].flatMap(leavesOf);

function rowHtml(r) {
  return `<div class="sub ${r.fresh ? 'fresh' : ''}" style="padding-left:${ROW_PAD + r.depth * INDENT}px" data-k="${esc(r.key)}" data-p="${esc(r.path)}" data-t="${r.type}">
    ${r.expandable ? `<button class="disc ${r.open ? 'on' : ''}" aria-expanded="${r.open}" aria-label="展开 ${esc(r.label)}">${ic('chev', 13)}</button>` : '<span class="disc-sp"></span>'}
    <button class="cb" role="checkbox" aria-checked="${r.checked}" aria-label="保留 ${esc(r.path)}" ${r.fixed ? 'disabled' : ''}>${ic('check', 13, 'ck')}${ic('dash', 13, 'mx')}</button>
    <span class="fi ${r.dir ? '' : 'f'}">${r.app && S.icons.get(r.path) ? `<img class="ai" src="${S.icons.get(r.path)}" alt="">` : ic(r.dir ? 'folder' : 'file', 15)}</span>
    <span class="mono sel nm">${r.hint ? `<b class="tn">${esc(r.hint)}</b><em>${esc(r.label)}</em>` : esc(r.label)}</span><span class="why ${r.cls === 'keep' ? '' : r.cls}">${r.text}</span></div>`;
}
/* 软件的图标在卡上的程序文件里，列出来以后再一个个读，读好了直接换上，不重画整个列表 */
async function loadIcon(path) {
  if (S.icons.has(path)) return;
  S.icons.set(path, '');
  const card = S.card, src = await api.app_icon(card.path, path).catch(() => '');
  if (!src || S.card !== card) return;
  S.icons.set(path, src);
  $$(`.sub[data-p="${CSS.escape(path)}"][data-t="item"] .fi`).forEach(el => { el.innerHTML = `<img class="ai" src="${src}" alt="">`; });
}
/* 卡上真实存在的一项：文件，或者整个处理方式一致的文件夹（点开时再去读里面的内容） */
function itemRows(item, gid, depth, label, fresh) {
  const key = gid + '|' + item.path, open = item.dir && S.openDirs.has(key), kids = open ? S.lazy.get(item.path) : null;
  let html = rowHtml({ key, path: item.path, type: 'item', depth, label, dir: item.dir, expandable: item.dir, open, fresh,
    checked: item.keep, cls: item.cls, text: item.text, hint: item.hint, fixed: item.fixed, app: item.app });
  if (item.app) loadIcon(item.path);
  if (open) {
    const inner = fresh || S.justOpened === key;
    html += kids ? (kids.map(k => itemRows(k, gid, depth + 1, k.path.split('/').pop(), inner)).join('') || `<div class="sub faint" style="padding-left:${ROW_PAD + (depth + 1) * INDENT + 22}px">空文件夹</div>`)
      : `<div class="sub faint" style="padding-left:${ROW_PAD + (depth + 1) * INDENT + 22}px">正在读取…</div>`;
  }
  return html;
}
function treeRows(node, gid, depth, fresh) {
  return [...node.kids.values()].map(start => {
    let n = start, label = n.name;
    while (!n.item && n.kids.size === 1) { n = [...n.kids.values()][0]; label += '/' + n.name; }   // 只有一个子项的连成一行
    if (n.item) return itemRows(n.item, gid, depth, label, fresh);
    const key = gid + '|' + n.path, open = S.openDirs.has(key), all = leavesOf(n), kept = all.filter(i => i.keep).length;
    return rowHtml({ key, path: n.path, type: 'folder', depth, label, dir: true, expandable: true, open, fresh, fixed: all.every(i => i.fixed),
      checked: kept === all.length ? 'true' : kept ? 'mixed' : 'false', cls: kept === all.length ? 'keep' : kept ? 'mix' : 'del',
      text: kept === all.length ? `${all.length} 项 · 保留` : kept ? `保留 ${kept} 项 · 清除 ${all.length - kept} 项` : `${all.length} 项 · 清除` })
      + (open ? treeRows(n, gid, depth + 1, fresh || S.justOpened === key) : '');
  }).join('');
}

function paintGroups() {
  const box = $('#groups'); if (!box) return;
  if (!S.plan) { box.innerHTML = `<div class="card pad muted">正在检查这张卡上的内容…</div>`; return; }
  const trees = new Map(S.plan.groups.map(g => [g.id, buildTree(g.items)]));
  const row = g => `<div class="grp ${S.open.has(g.id) ? 'open' : ''}" data-g="${g.id}" data-c="${g.cls}"><div class="grp-h">
      <button class="disc" aria-expanded="${S.open.has(g.id)}" aria-label="展开 ${g.name}">${ic('chev', 14)}</button>
      <button class="cb" role="checkbox" aria-checked="${g.checked}" aria-label="保留 ${g.name}" ${g.fixed ? 'disabled' : ''}>${ic('check', 13, 'ck')}${ic('dash', 13, 'mx')}</button>
      <span class="gi">${ic(g.icon, 17)}</span>
      <div class="grp-t"><strong>${g.name}</strong><span>${S.phase === 'done' ? '' : g.desc + ' · '}${fmt(g.count)} 项</span></div>
      <span class="pill ${g.cls}" data-t="${esc(g.text)}">${g.text}</span></div>
      <div class="grp-b"><div class="grp-in">${S.open.has(g.id) ? treeRows(trees.get(g.id), g.id, 0, false) : ''}${g.more ? `<div class="sub faint">还有 ${fmt(g.more)} 项没有列出</div>` : ''}</div></div></div>`;
  // 刚更新完：只列出卡上现在有什么，不谈下次更新会怎样
  const plain = S.phase === 'done';
  box.classList.toggle('plain', plain);
  const keep = S.plan.groups.filter(g => g.kind !== 'clear'), clear = S.plan.groups.filter(g => g.kind === 'clear');
  box.innerHTML = plain
    ? `<div class="sec">卡上现在的文件</div><div class="card">${S.lazy.has(CARD_ROOT) ? S.lazy.get(CARD_ROOT).map(k => itemRows(k, 'card', 0, k.path, false)).join('') : '<div class="sub faint">正在读取…</div>'}</div>`
    : `${keep.length ? `<div class="sec">会保留 <span>白名单里的，和认出来的移植游戏、ROM。取消勾选就会清掉</span></div><div class="card">${keep.map(row).join('')}</div>` : ''}
    ${clear.length ? `<div class="sec">会清除 <span>${S.source.kind === 'online' || S.source.kind === 'local' ? '清掉后装上新的整合包。' : ''}想留下的可以勾上</span></div><div class="card">${clear.map(row).join('')}</div>` : ''}`;
  S.justOpened = null;
  if (plain) {
    for (const sub of $$('.sub[data-k]', box)) {
      const key = sub.dataset.k, open = () => { if (S.openDirs.has(key)) S.openDirs.delete(key); else { S.openDirs.add(key); S.justOpened = key; } paintGroups(); };
      if (sub.querySelector('.disc')) for (const el of ['.disc', '.nm', '.fi']) sub.querySelector(el).onclick = open;
    }
    if (!S.lazy.has(CARD_ROOT) && !S.loading.has(CARD_ROOT)) {
      S.loading.add(CARD_ROOT);
      api.children(S.card.path, CARD_ROOT).then(kids => { S.loading.delete(CARD_ROOT); S.lazy.set(CARD_ROOT, Array.isArray(kids) ? kids : []); paintGroups(); });
    }
  }
  $$('.grp', box).forEach(el => {
    const id = el.dataset.g, group = S.plan.groups.find(g => g.id === id);
    const toggle = () => { S.open.has(id) ? S.open.delete(id) : S.open.add(id); paintGroups(); };
    el.querySelector('.grp-h .disc').onclick = toggle; el.querySelector('.grp-t').onclick = toggle;
    const cb = el.querySelector('.grp-h .cb');
    cb.onclick = async () => { const on = cb.getAttribute('aria-checked') !== 'true'; if (!on && !await confirmDrop(group, group.name)) return; cb.setAttribute('aria-checked', on); await api.set_group(id, on, S.card.path); replan(); };
    $$('.sub[data-k]', el).forEach(sub => {
      const key = sub.dataset.k, path = sub.dataset.p, disc = sub.querySelector('.disc');
      const open = () => { if (S.openDirs.has(key)) S.openDirs.delete(key); else { S.openDirs.add(key); S.justOpened = key; } paintGroups(); };
      if (disc) { disc.onclick = open; sub.querySelector('.nm').onclick = open; sub.querySelector('.fi').onclick = open; }
      const box = sub.querySelector('.cb');
      box.onclick = async () => {
        const keep = box.getAttribute('aria-checked') !== 'true';
        if (!keep && !await confirmDrop(group, path)) return;
        box.setAttribute('aria-checked', keep);
        // 虚拟的上层文件夹只改这个类别里属于它的那些项，不会连带改到别的类别
        const node = sub.dataset.t === 'folder' ? path.split('/').reduce((n, part) => n.kids.get(part), trees.get(id)) : null;
        const r = await api.set_rules(S.card.path, node ? leavesOf(node).map(i => i.path) : [path], keep);
        if (r.error) toast(r.error);
        replan();
      };
    });
  });
  // 点开的真实文件夹，里面的内容现读
  for (const key of S.openDirs) {
    const path = key.slice(key.indexOf('|') + 1);
    if (S.lazy.has(path) || S.loading.has(path) || !$(`.sub[data-k="${CSS.escape(key)}"][data-t="item"]`)) continue;
    S.loading.add(path);
    api.children(S.card.path, path).then(kids => { S.loading.delete(path); S.lazy.set(path, Array.isArray(kids) ? kids : []); paintGroups(); });
  }
}

/* ---------- 规则 ---------- */
function openRules() {
  let filter = 'all', query = '', rows = [];
  sheet({
    title: '规则', body: `<div class="card" style="box-shadow:inset 0 0 0 1px var(--hair)"><div class="li"><div><strong>读取存储卡上的名单</strong><span class="d">atmosphere 文件夹或根目录里的 whitelist.txt、blacklist.txt</span></div><button class="sw" role="switch" aria-checked="${!!S.opts.read_sd}" id="r-sd" aria-label="读取存储卡上的名单"></button></div></div>
    <div class="row"><input class="inp" id="r-q" placeholder="搜索路径，例如 JKSV" aria-label="搜索路径"><div class="chips" id="r-f"><button class="chip on" data-f="all">全部</button><button class="chip" data-f="keep">保留</button><button class="chip" data-f="del">清除</button><button class="chip" data-f="hit">本卡命中</button></div></div>
    <p class="small faint" id="r-n">正在读取…</p><div id="r-l"></div>`,
    async onOpen() {
      const paint = () => {
        const shown = rows.filter(r => (filter === 'all' || (filter === 'hit' ? r.hit : r.act === filter)) && (!query || r.path.toLowerCase().includes(query)));
        $('#r-n').textContent = `共 ${rows.length} 条规则，这张卡命中 ${rows.filter(r => r.hit).length} 条。先看你的设置，再看黑名单，再看白名单，移植游戏按文件夹里的内容认，其余清除。`;
        $('#r-l').innerHTML = shown.map(r => `<div class="rl ${r.hit ? '' : 'miss'}"><span class="tag ${r.act === 'keep' ? 'ok' : 'bad'}">${r.act === 'keep' ? '保留' : '清除'}</span><span class="mono sel">${esc(r.path)}</span>${r.hit ? '<span class="tag info">命中</span>' : ''}<span class="tag ${r.src === '你的设置' ? 'info' : r.src === '内置' ? '' : 'warn'}">${r.src}</span>${r.src === '你的设置' ? `<button class="btn txt" data-rm="${esc(r.path)}">移除</button>` : ''}</div>`).join('') || '<p class="muted">没有符合的规则。</p>';
        $$('[data-rm]').forEach(b => b.onclick = async () => { await api.clear_rule(b.dataset.rm); await reload(); loadPlan(); });
      };
      const reload = async () => { rows = await api.rule_list(S.card.path); paint(); };
      $('#r-q').oninput = e => { query = e.target.value.trim().toLowerCase(); paint(); };
      $$('#r-f .chip').forEach(c => c.onclick = () => { filter = c.dataset.f; $$('#r-f .chip').forEach(x => x.classList.toggle('on', x === c)); paint(); });
      $('#r-sd').onclick = async e => { const b = e.currentTarget, on = b.getAttribute('aria-checked') !== 'true'; b.setAttribute('aria-checked', on); S.opts = await api.set_option('read_sd', on); await reload(); loadPlan(); };
      await reload();
    },
  });
}
