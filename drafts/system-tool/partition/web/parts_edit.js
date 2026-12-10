/* 从换卡工具 tools/partition/web/move.js 摘出来的：能调虚拟系统大小、能删分区的分区列表。
   换卡里留的是只读的列表。以后放进「系统工具」，resize.js（调整分区页）也用它。样式见 parts_edit.css。 */

const STEP = 256 * 1048576;        // 滑杆一格 256 MB
const DOT = { emummc: 'c-emummc', emufile: 'c-emummc', linux: 'c-linux', android: 'c-android' };
/* 卡上所有分区：放文件的空间自动算；虚拟系统可以调大小；能删的可以删（大小调成 0）。
   t 是 check 的结果，sizes 是现在选的（id → 字节），onChange(新的 sizes) 由页面去重新检查 */
function partsList(t, sizes, onChange) {
  const rows = t.parts.map(g => {
    const gone = !g.new_bytes, changed = g.new_bytes !== g.bytes;
    let sub = `原来 ${gb(g.bytes)}`;
    if (g.resizable) sub += ` · 系统空间用了 ${gb(g.user_used)}`;
    if (g.kind === 'emufile') sub += ' · 在放文件的空间里';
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
  const html = `<div class="sec">分区 <span>· 虚拟系统可以调大小，分区可以删除</span></div><div class="card pl">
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

/* 换卡确认页里原来能改分区（换卡现在都原样搬，这一段留给系统工具）：
function viewTarget(pg) {
  ...
  const list = partsList(t, S.sizes, async sizes => {
    const r = await api.check(S.src, c.number, sizes);
    if (r.error) { toast(r.error); draw(true); return; }
    S.sizes = sizes; S.target = r; draw(true);
  });
  ... ${t.parts.length ? list.html : ''} ...
  list.bind(pg);
  确认框的正文后面接 ${changesText(t)}，开始时 api.start_write(S.src, c.number, c.size, S.sizes)
}
pickTarget 里先 S.sizes = {}，再 api.check(S.src, card.number, S.sizes)；reset() 里也清空 S.sizes。
*/

/* 完成页（run.js 的 viewDone）原来还有这两行：
  ${d.resized ? `<dt>虚拟系统的大小</dt><dd>已经按选的大小重建，${d.verified ? '内容核对过' : '检查过文件夹结构'}</dd>` : ''}
  ${d.deleted ? `<dt>删掉的分区</dt><dd>${d.deleted} 个${d.emu_disabled ? '，虚拟系统已改成不启用' : ''}</dd>` : ''}
停止时的确认框（run.js 的 viewRun）原来还有「调整分区」的说法：
  '调整分区': '还在存到电脑时停下，卡不受影响；已经开始重建卡之后停下，卡会停在写了一半的状态，内容都还存在电脑上，可以到「换卡」里写回这张卡。'
app.js 原来的页面列表里还有 { id: 'resize', name: '调整分区', title: '调整分区', icon: 'layers' }，返回按钮用 RBACK = { edit: '调整分区' }，
状态里有 R: { phase: 'pick' }；watchCards 里卡断开时：
  if (S.R.number != null && ['edit', 'loading'].includes(S.R.phase) && !has(S.R.number)) { S.R = { phase: 'pick', notice: '这张卡已断开。再插上会自动识别。' }; if (S.page === 'resize') draw(); }
  else if (changed && S.page === 'resize' && S.R.phase === 'pick') draw(true);
*/
