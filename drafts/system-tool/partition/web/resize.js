/* 调整分区页：单卡调整虚拟系统大小、删掉不要的分区。先存到电脑并核对，再清空重建。
   从换卡工具 tools/partition/web/resize.js 整个搬出来的，以后放进「系统工具」。
   用到换卡里的 cardList、viewLoading、storage、stageOk、stageNeed、stageWarn、viewRun、runJob、ejectText，
   以及 parts_edit.js 里的 partsList、changesText；接口是 api_resize.py 里的 resize_check、start_resize。 */

VIEW.resize = pg => S.running ? viewRun(pg) : ({ pick: rPick, loading: viewLoading, edit: rEdit, done: rDone }[S.R.phase](pg));
function rPick(pg) {
  pg.innerHTML = `<h1>调整分区</h1><p class="lead">调整一张卡上虚拟系统的大小，或者删掉不要的分区。会先把整张卡存到电脑并核对，再清空这张卡按新的分区重建。</p>
    <div class="sec">选择存储卡</div>
    ${cardList(S.cards, S.R.notice ? esc(S.R.notice) : (S.notice || '正在等待存储卡…'), '把要调整的卡插到电脑上，会自动出现在这里。')}`;
  $$('.pick', pg).forEach(b => b.onclick = () => rOpen(S.cards.find(c => c.number === +b.dataset.n)));
}
async function rOpen(card) {
  S.R = { phase: 'loading', number: card.number, sizes: {} }; draw();
  const info = await api.inspect(card.number);
  if (S.R.phase !== 'loading' || S.R.number !== card.number) return;
  if (info.error) { S.R = { phase: 'pick' }; draw(); tell('读不了这张卡', esc(info.error)); return; }
  const t = await api.resize_check(card.number, {});
  if (S.R.phase !== 'loading') return;
  if (t.error) { S.R = { phase: 'pick' }; draw(); tell('这张卡调整不了', esc(t.error)); return; }
  Object.assign(S.R, { phase: 'edit', info, t }); draw();
}
function rEdit(pg) {
  const { info: i, t } = S.R, st = t.stage, enough = stageOk(i, st);
  const changed = Object.keys(S.R.sizes).length > 0, delta = t.fat_bytes - i.fat_bytes;
  const list = partsList(t, S.R.sizes, async sizes => {
    const r = await api.resize_check(S.R.number, sizes);
    if (r.error) { toast(r.error); draw(true); return; }
    S.R.sizes = sizes; S.R.t = r; draw(true);
  });
  pg.innerHTML = `<h1>调整分区</h1>
    <div class="card box"><div class="dev"><span class="ico">${ic('sd', 22)}</span><div><strong>${esc(i.name)}</strong><span class="small muted">${gb(i.size)}${i.letter ? ' · ' + esc(i.letter.replace('\\', '')) : ''}</span></div></div>
      <div class="small muted">现在</div>${storage(i.size, i.files.bytes, i.fat_bytes, i.extras)}
      <div class="small muted" style="margin-top:4px">调整之后</div>${storage(i.size, t.files_bytes, t.fat_bytes, t.extras)}
      <p class="small muted">${changed ? `放文件的空间${delta >= 0 ? '多出' : '减少'} ${gb(Math.abs(delta))}。` : '还没有改动。在下面调整虚拟系统的大小，或者删掉不要的分区。'}</p></div>
    ${t.parts.length ? list.html : '<div class="card box"><p class="muted">这张卡上只有放文件的空间，没有可以调整的分区。</p></div>'}
    <div class="sec">先存到电脑</div>
    <div class="card"><div class="li"><div><strong>需要 ${gb(stageNeed(i, st))}，这个位置还剩 ${gb(st.free)}</strong><span class="d mono">${esc(st.dir)}</span>${stageWarn(i, st)}</div><button class="btn" id="chdir">更改…</button></div></div>
    <div class="warn">${ic('lock', 18)}<div><b>这张卡会被清空，再按新的分区重建。</b>开始前会把整张卡完整存到电脑并核对一遍；中途出了问题，内容也都还在电脑上。</div></div>
    <div class="row"><button class="btn pri big" id="go" ${changed && enough ? '' : 'disabled'}>开始调整</button><span class="small faint">${changed ? '' : '先在上面做些改动'}</span></div>`;
  list.bind(pg);
  $('#chdir').onclick = async () => { const r = await api.pick_stage_dir(); if (!r.cancelled) { S.R.t.stage = r; draw(true); } };
  $('#go').onclick = async () => {
    if (!await ask({ title: `调整 ${esc(i.name)}？`, body: `会先把整张卡存到电脑并核对，然后清空这张卡按新的分区重建：${changesText(t)}`, ok: '开始调整', danger: true })) return;
    const r = await api.start_resize(S.R.number, i.size, S.R.sizes);
    if (r.error) { tell('现在开始不了', esc(r.error)); return; }
    runJob(r.steps, '调整分区', '请不要拔出存储卡。', resizeEnded);
  };
}
async function resizeEnded(state) {
  S.stage = await api.stage();
  if (state.error || state.cancelled) {
    const wiped = state.danger;
    S.R = { phase: 'pick' }; draw();
    const tail = wiped ? '<br><br>卡已经开始重建了，但卡上原来的内容都完整地存在电脑上。到「换卡」里，用"存在电脑上的旧卡 → 写入新卡"把它写回这张卡即可。' : '<br><br>卡还没有被改动。';
    if (state.error) tell('调整没有完成', esc(state.error) + tail);
    else if (wiped) tell('已停止', tail.slice(8));
    return;
  }
  S.R = { phase: 'done', d: state.result }; draw();
}
function rDone(pg) {
  const d = S.R.d, saved = S.stage && S.stage.saved;
  pg.innerHTML = `${OK_MARK}<div><h1>调整好了</h1><p class="lead" style="margin-top:6px">${ejectText(d, '这张卡')}确认没问题之前，先别删电脑上存的那份。</p></div>
    <div class="card"><dl class="kv"><dt>存储卡</dt><dd>${esc(d.name)} · ${gb(d.size)} · ${esc(d.letter.replace('\\', ''))}</dd><dt>文件</dt><dd>${fmt(d.files)} 个，${gb(d.bytes)}${d.verified ? '，都核对过' : ''}</dd>
      ${d.parts ? `<dt>分区</dt><dd>${d.parts} 个，已核对</dd>` : ''}${d.resized ? `<dt>调整了大小</dt><dd>${d.resized} 个虚拟系统，${d.verified ? '内容核对过' : '检查过文件夹结构'}</dd>` : ''}
      ${d.deleted ? `<dt>删掉的分区</dt><dd>${d.deleted} 个${d.emu_disabled ? '，虚拟系统已改成不启用' : ''}</dd>` : ''}<dt>放文件的空间</dt><dd>${gb(d.fat_bytes)}</dd></dl></div>
    ${saved ? `<div class="card"><div class="li"><div><strong>电脑上还存着调整前的内容</strong><span class="d">占 ${gb(saved.copy_bytes)}。确认卡没问题之后可以删掉。</span></div><button class="btn" id="drop3">删除</button></div></div>` : ''}
    <div class="row"><button class="btn pri big" id="fin">完成</button></div>`;
  $('#fin').onclick = () => { S.R = { phase: 'pick' }; draw(); };
  if ($('#drop3')) $('#drop3').onclick = async () => {
    if (!await ask({ title: '删除电脑上存的那份？', body: `会释放 ${gb(saved.copy_bytes)}。`, ok: '删除', danger: true })) return;
    S.stage = await api.discard(); draw(true);
  };
}
