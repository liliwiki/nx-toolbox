/* 进度页：换卡和调整分区共用。每一步一行，正在做的那一步显示分区、文件和进度环。 */

const RING = '<svg class="ring" viewBox="0 0 24 24" aria-hidden="true"><circle class="tk" cx="12" cy="12" r="9.5" fill="none" stroke-width="2.5"/><circle class="ar" cx="12" cy="12" r="9.5" fill="none" stroke-width="2.5" stroke-linecap="round" transform="rotate(-90 12 12)"/><g class="ok"><circle cx="12" cy="12" r="11" fill="var(--green)"/><path d="m7.5 12.3 3 3 6-6.3" fill="none" stroke="#fff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></g></svg>';
function viewRun(pg) {
  const j = S.run;
  pg.innerHTML = `<h1>${esc(j.title)}</h1>
    <div class="card now-card" id="nowc">
      <div class="now-top"><div><div class="eb" id="eb"></div><h2 id="sn"></h2></div><div class="pct" id="pct">0<small>%</small></div></div>
      <div class="bar" role="progressbar" aria-valuemin="0" aria-valuemax="100" id="bar"><b></b></div>
      <div class="meta"><span id="amt"></span><span id="eta"></span></div>
      <div class="cur" id="cur" hidden><span class="gi" id="cico"></span><div><strong id="cnm"></strong><span id="cdir"></span></div></div>
    </div>
    <div class="sec">全部步骤 <span id="all"></span></div>
    <div class="card stl">${j.steps.map((s, n) => `<div class="sr" data-n="${n}">${RING}<span class="nm">${esc(s)}</span><span class="nt"></span></div>`).join('')}</div>
    <div class="row"><button class="btn" id="pause">暂停</button><button class="btn" id="stop">停止</button><span class="small faint">${esc(j.hint)}</span></div>`;
  $('#pause').onclick = async () => { S.paused = !S.paused; await api.pause(S.paused); $('#pause').textContent = S.paused ? '继续' : '暂停'; pg.classList.toggle('paused', S.paused); };
  $('#stop').onclick = async () => {
    const body = { '写入新卡': '新卡会停在写了一半的状态，之后重新开始一次即可。旧卡不受影响。',
      '调整分区': '还在存到电脑时停下，卡不受影响；已经开始重建卡之后停下，卡会停在写了一半的状态，内容都还存在电脑上，可以到「换卡」里写回这张卡。' }[j.title] || '已经存下的部分会留着，下次重新存。';
    if (!await ask({ title: '停止？', body, ok: '停止', danger: true })) return;
    await api.stop();
  };
}
/* 正在处理的东西：文件拆成文件名和所在的文件夹，分区直接显示名字 */
function showCurrent(st) {
  const cur = $('#cur');
  if (!cur) return;
  const path = st.path || '', item = st.item || '', slash = path.lastIndexOf('/');
  const isFile = slash >= 0 || /\.[A-Za-z0-9]{1,5}$/.test(path);
  // 文件：名字 + 所在文件夹，第几个文件放到数量那一行；分区：名字 + 正在做的阶段
  $('#amt').textContent = [isFile ? item : '', st.detail].filter(Boolean).join(' · ');
  cur.hidden = !path && !item;
  if (cur.hidden) return;
  $('#cico').innerHTML = ic(isFile ? 'file' : 'sd', 16);
  $('#cnm').textContent = path ? path.slice(slash + 1) : item;
  $('#cnm').title = path;
  const sub = isFile ? (slash >= 0 ? path.slice(0, slash) : '卡的根目录') : path ? item : '';
  $('#cdir').className = isFile ? 'dir' : '';
  $('#cdir').innerHTML = `<bdi>${esc(sub)}</bdi>`;
}
const eta = s => s < 60 ? '1 分钟' : s < 3600 ? Math.ceil(s / 60) + ' 分钟' : Math.floor(s / 3600) + ' 小时 ' + Math.ceil(s % 3600 / 60) + ' 分钟';
async function runJob(steps, title, hint, ended) {
  S.run = { steps, title, hint }; S.running = true; S.paused = false; drawSide(); draw();
  const pace = { step: -1, t0: 0, f0: 0 };
  const state = await follow(st => {
    if (!$('#nowc')) return;
    const finished = !st.running && st.result, frac = finished ? 1 : st.frac;
    if (pace.step !== st.step) Object.assign(pace, { step: st.step, t0: performance.now(), f0: st.frac });
    $('#eb').textContent = `第 ${st.step + 1} 步，共 ${st.steps.length} 步`;
    $('#sn').textContent = st.steps[st.step] || '';
    $('#pct').firstChild.textContent = Math.floor(frac * 100);
    $('#bar b').style.transform = `scaleX(${frac})`;
    $('#bar').setAttribute('aria-valuenow', Math.floor(frac * 100));
    const spent = (performance.now() - pace.t0) / 1000, gained = st.frac - pace.f0;
    $('#eta').textContent = S.paused ? '已暂停' : spent > 4 && gained > 0.01 ? '还要约 ' + eta((1 - st.frac) * spent / gained) : (st.frac < 1 ? '正在估算剩余时间…' : '');
    showCurrent(st);
    $('#all').textContent = '· 总进度 ' + Math.floor((finished ? 1 : (st.step + st.frac) / st.steps.length) * 100) + '%';
    $$('.sr').forEach(el => {
      const n = +el.dataset.n, cls = finished || n < st.step ? 'done' : n === st.step ? 'now' : '';
      el.className = 'sr ' + cls;
      $('.ar', el).style.strokeDashoffset = 59.7 * (1 - (cls === 'now' ? frac : 0));
      $('.nt', el).textContent = cls === 'done' ? (st.notes && st.notes[n]) || '' : cls === 'now' ? Math.floor(frac * 100) + '%' : '';
    });
  });
  S.running = false;
  await ended(state, title);
}
async function moveEnded(state, title) {
  if (state.error || state.cancelled) {
    S.phase = S.src.kind === 'stage' ? 'saved' : 'info'; S.target = null;
    S.stage = await api.stage(); draw();
    if (state.error) tell(title + '没有完成', esc(state.error) + (title === '写入新卡' ? '<br><br>旧卡没有被改动。新卡可能停在写了一半的状态，重新开始一次即可。' : ''));
    return;
  }
  if (state.result.saved) { S.stage = await api.stage(); S.src = { kind: 'stage' }; S.info = S.stage.saved; S.phase = 'saved'; draw(); return; }
  S.done = state.result; S.stage = await api.stage(); S.phase = 'done'; draw();
}
function viewSaved(pg) {
  const s = S.info;
  pg.innerHTML = `<h1>旧卡已经存在电脑上</h1><p class="lead">${esc(s.name)}，${gb(s.copy_bytes)}。现在把旧卡拔下来，插上新卡。</p>
    <div class="sec">选择新卡</div>
    ${cardList(S.cards, '正在等待新卡…', '插上新卡会自动出现在这里。新卡上现有的内容会被清除。')}
    <div class="row"><button class="btn txt" id="later">以后再写</button></div>`;
  $$('.pick', pg).forEach(b => b.onclick = () => pickTarget(S.cards.find(c => c.number === +b.dataset.n)));
  $('#later').onclick = () => { reset(); draw(); };
}
function viewDone(pg) {
  const d = S.done, saved = S.stage && S.stage.saved;
  pg.innerHTML = `${OK_MARK}<div><h1>换好了</h1><p class="lead" style="margin-top:6px">${ejectText(d, '新卡')}旧卡没有被改动，确认新卡没问题之前先别清空它。</p></div>
    <div class="card"><dl class="kv"><dt>新卡</dt><dd>${esc(d.name)} · ${gb(d.size)} · ${esc(d.letter.replace('\\', ''))}</dd><dt>文件</dt><dd>${fmt(d.files)} 个，${gb(d.bytes)}</dd>${d.parts ? `<dt>分区</dt><dd>搬了 ${d.parts} 个，已核对</dd>` : ''}${d.changed.length ? `<dt>虚拟系统的位置</dt><dd>已经改成新卡上的位置</dd>` : ''}${d.resized ? `<dt>虚拟系统的大小</dt><dd>已经按选的大小重建，${d.verified ? '内容核对过' : '检查过文件夹结构'}</dd>` : ''}${d.deleted ? `<dt>删掉的分区</dt><dd>${d.deleted} 个${d.emu_disabled ? '，虚拟系统已改成不启用' : ''}</dd>` : ''}<dt>放文件的空间</dt><dd>${gb(d.fat_bytes)}</dd></dl></div>
    ${d.staged && saved ? `<div class="card"><div class="li"><div><strong>电脑上还存着旧卡的内容</strong><span class="d">占 ${gb(saved.copy_bytes)}。确认新卡没问题之后可以删掉。</span></div><button class="btn" id="drop2">删除</button></div></div>` : ''}
    <div class="row"><button class="btn pri big" id="fin">完成</button></div>`;
  $('#fin').onclick = () => { reset(); draw(); };
  if ($('#drop2')) $('#drop2').onclick = async () => {
    if (!await ask({ title: '删除存在电脑上的旧卡内容？', body: `会释放 ${gb(saved.copy_bytes)}。`, ok: '删除', danger: true })) return;
    S.stage = await api.discard(); draw(true);
  };
}
