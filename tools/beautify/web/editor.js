/* 替换窗口：左边是卡上现在的样子，右边放新图片，拖动调位置、滚轮或滑块缩放、可以旋转，然后写进存储卡。
   主题还能选布局（layouts.js），布局的预览图盖在右边的图上。

   图片在这里就裁成目标大小：横屏的界面 1280×720，图标 192×192。
   交给后端的是裁好的像素（RGBA）；主题背景交 JPEG，因为 .nxtheme 里存的就是 JPEG。 */

const OUT = { wide: [1280, 720], square: [192, 192] };
const ROTATE_ICON = flip => `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"${flip ? ' style="transform:scaleX(-1)"' : ''}><path d="M5 10a7.5 7.5 0 1 1 1.6 6.8"/><path d="M4.5 4.5V10H10"/></svg>`;

function openEditor(item) {
  const [W, H] = item.size || OUT[item.shape] || OUT.wide;
  const square = item.shape === 'square', isTheme = item.id.startsWith('theme:'), isNew = !!item.new;
  const now = S.thumbs.get(item.id);
  const nowHtml = isNew ? `<span>新主题</span>` : now?.src ? `<img src="${now.src}" alt="">` : `<span>${esc(now?.empty || '正在读取…')}</span>`;
  const baseSrc = isTheme && !isNew && now?.src ? now.src : '';
  const layRow = isTheme ? `<div class="lay"><div class="lay-row" id="layRow"></div><div class="lay-opts" id="layOpts" hidden></div></div>` : '';
  const form = isNew ? `<div class="form">
      <label for="tn">主题名称</label><input class="inp" id="tn" maxlength="60" value="我的主题">
      <label for="ta">作者</label><input class="inp" id="ta" maxlength="40" value="${esc(S.opts.author || '')}" placeholder="可以不填">
      <label for="tt">用在</label><select class="inp" id="tt">${item.targets.map(t => `<option value="${esc(t.key)}">${esc(t.label)}</option>`).join('')}</select></div>` : '';
  const notes = item.notes.length ? `<ul class="notes">${item.notes.map(n => `<li>${esc(n)}</li>`).join('')}</ul>` : '';
  const tip = isTheme ? '主题写到卡上的 themes 文件夹，开机后在 NXThemes Installer 里安装。' : '';
  const body = `<div class="ed" id="ed"><div class="cmp ${square ? 'square' : ''}">
      <div><div class="lbl">现在</div><div class="frame ${square ? 'checker' : ''}" id="now">${nowHtml}</div></div>
      <div><div class="lbl">替换后<span id="hint2"></span></div><div class="frame ${square ? 'checker' : ''}" id="stage">
        ${baseSrc ? `<img class="base" id="base" src="${baseSrc}" alt="">` : ''}<canvas id="cv" hidden></canvas>${isTheme ? '<img class="ovl" id="ovl" alt="" hidden>' : ''}
        <div class="hint" id="pickHint">${ic('file', 26)}<span>拖入图片，或</span><button class="btn" id="choose">选择图片…</button><span class="small faint">${W}×${H}</span></div></div></div></div>
    <div class="tools" id="tools" hidden>
      <button class="ibtn" id="rotL" title="向左转" aria-label="向左转">${ROTATE_ICON(false)}</button>
      <button class="ibtn" id="rotR" title="向右转" aria-label="向右转">${ROTATE_ICON(true)}</button>
      <div class="seg" id="fit"><span class="th"></span><button data-v="fill">填满</button><button data-v="fit">完整显示</button></div>
      <input type="range" id="zoom" min="1" max="4" step="0.01" value="1" aria-label="缩放">
      <button class="btn txt" id="other">换一张</button></div>
    ${layRow}${form}${notes}${tip ? `<p class="small muted">${tip}</p>` : ''}</div>
    ${isTheme ? '<div class="picker" id="picker" hidden></div>' : ''}
    <input type="file" id="file" accept="image/*" hidden>`;
  // 新建主题的"上次"是上一个新建的主题，在这里撤销会删掉它，容易误点；要撤销去修改记录里
  const foot = `<div class="ed-err" id="edErr" role="alert" hidden></div>${item.last && !isNew ? `<button class="btn txt" id="undo">撤销上次替换</button><span class="sp"></span>` : ''}
    <button class="btn" data-x>取消</button><button class="btn pri" id="write" disabled>写入存储卡</button>`;

  sheet({
    title: isNew ? '新建主题' : isTheme ? `修改：${item.title}` : `替换：${item.title}`, body, foot,
    onOpen(el, close) {
      if (isTheme) el.classList.add('wide');
      const crop = cropper($('#cv', el), W, H, square ? null : '#000');
      const file = $('#file', el), stage = $('#stage', el);
      let shown = false;
      // 主题：有新图或者布局变了就能写；新建主题背景和布局至少要有一样
      const canWrite = () => crop.loaded() || (lay ? lay.changed() : false);
      // 写入失败的原因显示在按钮上方：另开提示框会替掉这个窗口，选好的图片、布局就都没了
      const errBox = $('#edErr', el);
      const showErr = msg => { errBox.textContent = msg; errBox.hidden = false; };
      const refresh = () => { $('#write', el).disabled = !canWrite(); errBox.hidden = true; };
      const lay = isTheme ? layoutPanel(el, {
        item, target: isNew ? 'home' : item.target, onChange: refresh,
        background() {
          if (crop.loaded()) {
            const c = document.createElement('canvas'); c.width = 384; c.height = 216;
            c.getContext('2d').drawImage($('#cv', el), 0, 0, c.width, c.height);
            return c.toDataURL('image/jpeg', 0.8);
          }
          return baseSrc;
        },
      }) : null;
      if (isNew) $('#tt', el).onchange = e => lay.setTarget(e.target.value);
      const ready = () => {
        $('#cv', el).hidden = false; $('#pickHint', el).hidden = true; $('#tools', el).hidden = false; refresh();
        $('#hint2', el).textContent = '拖动调整位置，滚轮缩放';
        // 分段控件要在显示出来以后再初始化，不然量不出按钮的宽度
        if (!shown) { shown = true; seg($('#fit', el), 'fill', v => { crop.fit(v === 'fit'); $('#zoom', el).value = 1; }); }
      };
      async function take(f) {
        if (!f) return;
        try { await crop.load(f); ready(); $('#zoom', el).value = 1; }
        catch (e) { toast('这张图片打不开，请换成 JPG、PNG、WEBP 或 BMP'); }
      }
      $('#choose', el).onclick = $('#other', el).onclick = () => file.click();
      file.onchange = () => { take(file.files[0]); file.value = ''; };
      stage.addEventListener('dragover', e => { e.preventDefault(); stage.classList.add('over'); });
      stage.addEventListener('dragleave', () => stage.classList.remove('over'));
      stage.addEventListener('drop', e => { e.preventDefault(); stage.classList.remove('over'); take(e.dataTransfer.files[0]); });
      const onPaste = e => { const f = [...(e.clipboardData?.files || [])].find(x => x.type.startsWith('image/')); if (f) take(f); };
      document.addEventListener('paste', onPaste);
      $('#rotL', el).onclick = () => crop.rotate(-1);
      $('#rotR', el).onclick = () => crop.rotate(1);
      $('#zoom', el).oninput = e => crop.zoom(+e.target.value);
      crop.onzoom = z => { $('#zoom', el).value = z; };
      if (!now && !isNew) api.thumb(S.card.path, item.id).then(t => { S.thumbs.set(item.id, t); const box = $('#now', el); if (box) box.innerHTML = t.src ? `<img src="${t.src}" alt="">` : `<span>${esc(t.empty || '')}</span>`; });

      const scrim = $('#scrim'), prevClick = scrim.onclick;
      scrim.onclick = e => { prevClick(e); if (!sheetClose) document.removeEventListener('paste', onPaste); };
      if ($('#undo', el)) $('#undo', el).onclick = async () => { close(); document.removeEventListener('paste', onPaste); await undoRecord(item.last, item.title); };

      $('#write', el).onclick = async () => {
        if (S.job || !canWrite()) return;
        errBox.hidden = true;
        const bad = lay && lay.problem();
        if (bad) { showErr(bad.msg); bad.input?.focus(); return; }
        const btn = $('#write', el), payload = {};
        if (isTheme) {
          if (crop.loaded()) payload.jpeg = crop.jpeg();
          const layout = lay.payload();
          if (layout) payload.layout = layout;
        } else { payload.rgba = crop.rgba(); payload.w = W; payload.h = H; }
        if (isNew) { payload.name = $('#tn', el).value; payload.author = $('#ta', el).value; payload.target = $('#tt', el).value; }
        S.job = true; btn.disabled = true; btn.innerHTML = '<span class="spin"></span>正在写入';
        let r;
        try { r = await api.apply(S.card.path, item.id, payload); }
        finally { S.job = false; }
        if (r.error) { btn.disabled = false; btn.textContent = '写入存储卡'; showErr(`没能写入：${r.error}`); return; }
        if (isNew) S.opts.author = payload.author;
        document.removeEventListener('paste', onPaste);
        close();
        toast(isTheme ? `已写入 ${r.record.detail}，开机后在 NXThemes Installer 里安装` : `已写入：${r.record.title}`);
        await afterChange();
      };
    },
  });
}

/* 裁剪：画布就是输出的大小。图片按"填满"（盖住整个画布）或"完整显示"（整张放进去）作为 100%，
   在这个基础上放大、拖动。画布比图片大的方向图片不能拖出去，比图片小的方向画布不能露出空白。 */
function cropper(canvas, W, H, bg) {
  canvas.width = W; canvas.height = H;
  const ctx = canvas.getContext('2d', { willReadFrequently: true });
  ctx.imageSmoothingQuality = 'high';
  const st = { bmp: null, src: null, rot: 0, z: 1, fit: false, x: 0, y: 0 };
  const api2 = { onzoom: null };

  function rotated() {
    const b = st.bmp, q = st.rot % 2 !== 0, c = document.createElement('canvas');
    c.width = q ? b.height : b.width; c.height = q ? b.width : b.height;
    const x = c.getContext('2d');
    x.translate(c.width / 2, c.height / 2); x.rotate(st.rot * Math.PI / 2); x.drawImage(b, -b.width / 2, -b.height / 2);
    return c;
  }
  const base = () => st.fit ? Math.min(W / st.src.width, H / st.src.height) : Math.max(W / st.src.width, H / st.src.height);
  function clamp() {
    const s = base() * st.z, iw = st.src.width * s, ih = st.src.height * s;
    st.x = iw <= W ? Math.min(W - iw, Math.max(0, st.x)) : Math.min(0, Math.max(W - iw, st.x));
    st.y = ih <= H ? Math.min(H - ih, Math.max(0, st.y)) : Math.min(0, Math.max(H - ih, st.y));
  }
  function paint() {
    if (!st.src) return;
    clamp();
    const s = base() * st.z;
    ctx.clearRect(0, 0, W, H);
    if (bg) { ctx.fillStyle = bg; ctx.fillRect(0, 0, W, H); }
    ctx.imageSmoothingEnabled = true;
    ctx.drawImage(st.src, st.x, st.y, st.src.width * s, st.src.height * s);
  }
  function center() {
    st.z = 1;
    const s = base();
    st.x = (W - st.src.width * s) / 2; st.y = (H - st.src.height * s) / 2;
    paint(); api2.onzoom && api2.onzoom(1);
  }
  function zoomAt(z, cx = W / 2, cy = H / 2) {
    if (!st.src) return;
    z = Math.min(4, Math.max(1, z));
    const old = base() * st.z, px = (cx - st.x) / old, py = (cy - st.y) / old;
    st.z = z;
    const now = base() * st.z;
    st.x = cx - px * now; st.y = cy - py * now;
    paint(); api2.onzoom && api2.onzoom(z);
  }

  let drag = null;
  const scale = () => { const r = canvas.getBoundingClientRect(); return [W / r.width, H / r.height]; };
  canvas.addEventListener('pointerdown', e => { if (!st.src) return; drag = { id: e.pointerId, x: e.clientX, y: e.clientY, ox: st.x, oy: st.y }; canvas.setPointerCapture(e.pointerId); canvas.classList.add('drag'); });
  canvas.addEventListener('pointermove', e => { if (!drag || drag.id !== e.pointerId) return; const [sx, sy] = scale(); st.x = drag.ox + (e.clientX - drag.x) * sx; st.y = drag.oy + (e.clientY - drag.y) * sy; paint(); });
  const stop = e => { if (drag && drag.id === e.pointerId) { drag = null; canvas.classList.remove('drag'); } };
  canvas.addEventListener('pointerup', stop); canvas.addEventListener('pointercancel', stop);
  canvas.addEventListener('wheel', e => {
    if (!st.src) return;
    e.preventDefault();
    const r = canvas.getBoundingClientRect(), [sx, sy] = scale();
    zoomAt(st.z * Math.exp(-e.deltaY * 0.0015), (e.clientX - r.left) * sx, (e.clientY - r.top) * sy);
  }, { passive: false });

  return Object.assign(api2, {
    async load(file) {
      const bmp = await createImageBitmap(file);
      if (st.bmp && st.bmp.close) st.bmp.close();
      st.bmp = bmp; st.rot = 0; st.src = rotated(); center();
    },
    loaded: () => !!st.src,
    rotate(turn) { if (!st.bmp) return; st.rot = (st.rot + turn + 4) % 4; st.src = rotated(); center(); },
    zoom(z) { zoomAt(z); },
    fit(on) { st.fit = on; if (st.src) center(); },
    rgba() {
      const d = ctx.getImageData(0, 0, W, H).data;
      let s = '';
      for (let i = 0; i < d.length; i += 0x8000) s += String.fromCharCode.apply(null, d.subarray(i, i + 0x8000));
      return btoa(s);
    },
    jpeg() { return canvas.toDataURL('image/jpeg', 0.92).split(',')[1]; },
  });
}
