/* 固件、快照、设置三个页面 */

/* ---------- 固件 ---------- */
VIEW.fw = async pg => {
  let tab = 'online', data = null;
  pg.innerHTML = `${pageHead('固件', `${S.card ? `把系统固件放进存储卡，再用 Daybreak 安装。${S.card.hos ? `卡上的大气层 ${S.card.ams} 最高支持系统 ${S.card.hos}。` : ''}` : '先在「更新」里连接存储卡，才能安装固件。'}`, '', '')}
    <div class="row"><div class="seg" id="fwt"><span class="th"></span><button data-v="online">在线</button><button data-v="local">本地</button></div><span class="sp"></span><button class="btn" id="fwa">添加本地固件…</button><button class="btn txt" id="fwr">刷新</button></div>
    <div class="card" id="fwl"><div class="li"><div><span class="d">正在读取固件列表…</span></div></div></div>`;
  const paint = () => {
    const items = data[tab], note = tab === 'online' && data.online_error ? data.online_error : items.length ? '' : tab === 'local' ? '还没有本地固件。' : '在线列表是空的。';
    $('#fwl').innerHTML = note ? `<div class="li"><div><span class="d sel">${esc(note)}</span></div></div>` : items.map((f, i) => `<div class="li" data-i="${i}">${tile('chip', '#5e5ce6')}<div><strong>${esc(f.name)}</strong><span class="d">${[f.mb ? f.mb + ' MB' : tab === 'online' ? (f.downloaded ? '已经下载好了' : '在线') : '', f.compatible === false ? `高于卡上大气层支持的 ${data.hos}` : ''].filter(Boolean).join(' · ')}</span></div>${f.compatible == null ? '' : `<span class="tag ${f.compatible ? 'ok' : 'warn'}">${f.compatible ? '兼容' : '可能不兼容'}</span>`}${tab === 'local' ? '<button class="btn txt" data-del>删除</button>' : ''}<button class="btn" data-ins ${S.card ? '' : 'disabled'}>安装</button></div>`).join('');
    $$('[data-del]', pg).forEach(b => b.onclick = async () => {
      const f = data.local[+b.closest('.li').dataset.i];
      if (!await ask({ title: '删除这个固件？', danger: true, ok: '删除', body: `会从电脑上删掉 ${esc(f.name)}，之后要用得重新添加或下载。已经放进存储卡的不受影响。` })) return;
      const r = await api.firmware_delete(f.path); if (r.error) tell('没有删除', esc(r.error)); load();
    });
    $$('[data-ins]', pg).forEach(b => b.onclick = () => install(b.closest('.li'), items[+b.closest('.li').dataset.i]));
  };
  const load = async () => { data = await api.firmware_list(S.card ? S.card.path : null); if (document.body.contains(pg)) paint(); };
  const install = async (li, item) => {
    if (item.compatible === false && !await ask({ title: '可能不兼容', danger: true, ok: '仍然安装', body: `${esc(item.name)} 高于卡上大气层 ${S.card.ams} 支持的最高版本 ${data.hos}。建议先更新整合包再装这个固件。` })) return;
    const r = await api.firmware_install(S.card.path, item);
    if (r.error) { tell('没有开始', esc(r.error)); return; }
    cardBusy();
    $$('[data-ins],[data-del]', pg).forEach(x => x.disabled = true);
    li.insertAdjacentHTML('beforeend', '<div class="pbar"><b></b></div>');
    const bar = li.querySelector('.pbar b'), d = li.querySelector('.d'), btn = li.querySelector('[data-ins]');
    // 安装按钮变成停止：没有快照可恢复，但新建的固件文件夹停下来会整个删掉，卡上不留半套固件
    btn.textContent = '停止'; btn.disabled = false;
    btn.onclick = async () => { btn.disabled = true; btn.textContent = '正在停止…'; await api.stop(); };
    const state = await follow(st => { const pct = Math.round((st.step + st.frac) / st.steps.length * 100); bar.style.transform = `scaleX(${pct / 100})`; d.textContent = [`${pct}%`, `${st.steps[st.step] || ''} ${st.detail}`, etaText(st)].filter(Boolean).join(' · '); });
    refreshCard();     // 卡上多了固件（没装好也可能已经复制了一部分），更新页马上重新计算
    const where = `<span class="mono sel">${esc(S.card.letter)}${S.card.is_drive ? '' : '\\'}${esc(item.name)}\\</span>`;
    const left = state.danger ? `<br><br>卡上本来就有 ${where} 这个文件夹，里面的固件现在不完整，请不要用它安装。重新安装一次就好了。` : '';
    if (state.cancelled) {
      await load();
      if (state.danger) tell('已停止', `固件没有装完。${left}`); else toast('已停止，存储卡没有被改动');
      return;
    }
    if (state.error) {
      await load();
      const kept = item.url && data.online.some(f => f.url === item.url && f.downloaded);
      tell('固件没有装好', `${esc(state.error)}${left || '<br><br>存储卡没有被改动。'}${kept ? '<br><br>固件已经下载好了，重试不用再下载。' : ''}`); return;
    }
    await load();
    tell('固件已放进存储卡', `<span class="mono sel">${esc(S.card.letter)}${S.card.is_drive ? '' : '\\'}${esc(state.result.folder)}\\</span><br><br>这一步只是把固件文件复制到卡上，系统还没有升级。把卡插回 Switch，打开 Daybreak，选择这个文件夹安装。`);
  };
  seg($('#fwt'), tab, v => { tab = v; if (data) paint(); });
  $('#fwr').onclick = load;
  $('#fwa').onclick = async () => {
    const b = $('#fwa'); b.disabled = true; b.textContent = '正在添加…';
    const r = await api.firmware_add();
    b.disabled = false; b.textContent = '添加本地固件…';
    if (r.error) tell('不能添加', esc(r.error));
    if (!r.path) return;
    tab = 'local'; seg($('#fwt'), tab, v => { tab = v; paint(); }); load();
    // 整合包和固件放在一起的包：固件已经加好了，问一下要不要顺便用里面的整合包
    if (r.package && await ask({ title: '里面还有整合包', body: `已经把固件 ${r.names.map(n => `<b>${esc(n)}</b>`).join('、')} 加到「固件」了。这个压缩包里还有整合包，要用它更新存储卡上的大气层吗？`, ok: '用这个整合包', cancel: '不用' })) {
      nav('update'); loadSource('local', r.source);
    }
  };
  load();
};

/* ---------- 快照 ---------- */
VIEW.snaps = async pg => {
  pg.innerHTML = `${pageHead('快照', '每次更新前清掉和覆盖的文件都会存一份，出问题可以放回去。', '', '')}
    <div class="row"><span class="small muted" id="snt"></span><span class="sp"></span><button class="btn" id="sna">全部删除</button></div><div class="card" id="snl"></div>`;
  const paint = data => {
    if (!document.body.contains(pg)) return;
    $('#snl').innerHTML = data.items.length ? data.items.map(s => `<div class="li" data-id="${s.id}">${tile('clock', '#ff9500')}<div><strong>${esc(s.title)}</strong><span class="d">${s.time} · ${s.files} 个文件 · ${s.mb} MB · 来自 ${esc(s.sd)}</span></div><button class="btn txt" data-d>删除</button><button class="btn" data-r>恢复</button></div>`).join('') : '<div class="li"><div><span class="d">还没有快照。</span></div></div>';
    $('#snt').textContent = `${data.items.length} 个快照，共 ${data.mb} MB，${data.kept ? `最多保留 ${data.max} 个` : '关掉换包后只留最近的'}`; $('#sna').disabled = !data.items.length;
    $$('[data-d]', pg).forEach(b => b.onclick = async () => {
      const s = data.items.find(x => x.id === b.closest('.li').dataset.id);
      if (!await ask({ title: '删除这个快照？', danger: true, ok: '删除', body: `「${esc(s.title)}」（${s.time}，${s.files} 个文件）删除后，里面的文件就无法恢复了。` })) return;
      paint(await api.snapshot_delete(s.id));
    });
    $$('[data-r]', pg).forEach(b => b.onclick = async () => {
      if (!S.card) { toast('先在「更新」里连接存储卡'); return; }
      const li = b.closest('.li'), s = data.items.find(x => x.id === li.dataset.id);
      if (!await ask({ title: '恢复这个快照？', ok: '恢复', body: `会把 ${s.files} 个文件放回 <span class="mono">${esc(S.card.letter)}</span>，同名文件会被覆盖。` })) return;
      const r = await api.snapshot_restore(s.id, S.card.path);
      if (r.error) { tell('没有开始', esc(r.error)); return; }
      cardBusy();
      $$('[data-r],[data-d]', pg).forEach(x => x.disabled = true);
      const state = await follow(st => { b.textContent = [Math.round(st.frac * 100) + '%', etaText(st, true)].filter(Boolean).join(' · '); });
      if (state.error) await tell('没有恢复完', esc(state.error)); else toast(`已恢复 ${state.result.files} 个文件`);
      const fresh = await api.card(S.card.path); if (fresh.card) S.card = fresh.card;
      S.plan = null; S.phase = 'ready'; loadPlan(); paint(await api.snapshots());
    });
  };
  $('#sna').onclick = async () => { if (await ask({ title: '删除全部快照？', danger: true, ok: '全部删除', body: '删除后，之前清掉的文件就无法恢复了。' })) paint(await api.snapshot_delete_all()); };
  paint(await api.snapshots());
};

/* ---------- 设置 ---------- */
VIEW.settings = pg => {
  pg.innerHTML = `${pageHead('设置', '只对换包这个工具生效。', '', '')}
    <div class="sec">整合包</div><div class="card"><div class="li"><div><strong>在线下载地址</strong><span class="d">${S.opts.url ? '正在使用自定义地址' : '正在使用默认地址。想换成别的再填'}</span></div><input class="inp mono" id="url" value="${esc(S.opts.url)}" placeholder="自定义地址（可不填）" spellcheck="false" aria-label="自定义在线下载地址"><button class="btn txt" id="urld" ${S.opts.url ? '' : 'disabled'}>恢复默认</button></div></div>
    <div class="sec">安全</div><div class="card">
      <div class="li"><div><strong>更新前先创建快照</strong><span class="d">清掉和覆盖的文件可以恢复</span></div><button class="sw" role="switch" aria-checked="${!!S.opts.snapshot}" data-k="snapshot" aria-label="更新前先创建快照"></button></div>
      <div class="li"><div><strong>读取存储卡上的名单</strong><span class="d">把卡上的 whitelist.txt、blacklist.txt 加进规则</span></div><button class="sw" role="switch" aria-checked="${!!S.opts.read_sd}" data-k="read_sd" aria-label="读取存储卡上的名单"></button></div></div>`;
  const setUrl = async v => { S.opts = await api.set_option('url', v); toast(S.opts.url ? '已保存' : '已恢复默认地址'); draw(true); if (S.source.kind !== 'local') loadSource('online'); };
  $('#url').onchange = e => setUrl(e.target.value); $('#urld').onclick = () => setUrl('');
  $$('.sw[data-k]', pg).forEach(b => b.onclick = async () => { const on = b.getAttribute('aria-checked') !== 'true'; b.setAttribute('aria-checked', on); S.opts = await api.set_option(b.dataset.k, on); if (S.card && S.phase === 'ready') { S.plan = null; loadPlan(); } });
};
