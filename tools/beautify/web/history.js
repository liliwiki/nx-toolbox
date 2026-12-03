/* 修改记录：这张卡上每次替换改了哪些文件，可以撤销（把原来的文件放回去） */

VIEW.history = pg => {
  pg.innerHTML = `<div><h2>修改记录</h2><p class="lead">每次替换前，原来的文件都存了一份。撤销就是把它放回存储卡。</p></div><div id="recs"></div>`;
  paintHistory();
};

async function paintHistory() {
  const box = $('#recs'); if (!box) return;
  if (!S.card) { box.innerHTML = `<div class="card pad muted">插上存储卡后，这里显示这张卡的修改记录。</div>`; return; }
  const card = S.card, list = await api.history(card.path);
  if (S.card !== card || !$('#recs')) return;
  if (!list.length) { box.innerHTML = `<div class="card pad muted">这张卡还没有用「美化」改过。</div>`; return; }
  box.innerHTML = `<div class="card">${list.map((r, i) => `<div class="li rec"><span class="gi">${ic('brush', 16)}</span>
      <div><strong>${esc(r.title)}</strong><span class="d">${esc(r.time)}</span><div class="files">${r.files.map(esc).join('<br>')}</div></div>
      <button class="btn" data-undo="${i}">撤销</button><button class="btn txt" data-del="${i}" title="只删掉记录，不改卡上的文件">删除记录</button></div>`).join('')}</div>`;
  $$('[data-undo]', box).forEach(b => b.onclick = async () => {
    const r = list[+b.dataset.undo];
    if (!await ask({ title: '撤销这次修改？', body: `把「${esc(r.title)}」之前的文件放回存储卡：<div class="mono" style="margin-top:6px">${r.files.map(esc).join('<br>')}</div>`, ok: '撤销' })) return;
    if (await undoRecord(r.id, r.title)) paintHistory();
  });
  $$('[data-del]', box).forEach(b => b.onclick = async () => {
    const r = list[+b.dataset.del];
    if (!await ask({ title: '删除这条记录？', body: `卡上的文件不会变，只是以后不能再撤销「${esc(r.title)}」了。`, ok: '删除', danger: true })) return;
    await api.forget(r.id);
    paintHistory();
  });
}
