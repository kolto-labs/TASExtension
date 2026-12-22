// A local, read-only view. Never pass route data to the stand-in simulator.
export async function openRoute(file) {
  const prefix = await file.slice(0,12).arrayBuffer();
  if (prefix.byteLength !== 12 || new TextDecoder().decode(prefix.slice(0,8)) !== 'TASROUT1')
    throw Error('Expected a Stasis route.');
  const size = new DataView(prefix).getUint32(8,true);
  if (!size || size > 1048576) throw Error('Invalid route header.');
  const start = size + 12;
  const {count,blocks,video,movie} = JSON.parse(await file.slice(12,start).text());
  if (!Number.isSafeInteger(count) || count < 1 || count > 5000000 ||
      !Number.isSafeInteger(video) || video < 1 || start + video >= file.size ||
      !Array.isArray(blocks) || blocks.length !== Math.ceil(count/256) ||
      !/^[0-9a-f]{64}$/.test(movie) || blocks.some(([offset,time],i) =>
        !Number.isSafeInteger(offset) || !Number.isSafeInteger(time) || time < 0 ||
        (i ? offset <= blocks[i-1][0] || time < blocks[i-1][1] : offset !== 0 || time !== 0) ||
        offset >= video || (blocks[i+1]?.[0] ?? video)-offset > 1048576))
    throw Error('Invalid route index.');

  const cache = new Map();
  async function load(i) {
    if (!cache.has(i)) {
      const end = blocks[i+1]?.[0] ?? video;
      const rows = JSON.parse(await file.slice(start+blocks[i][0],start+end).text());
      if (!Array.isArray(rows) || rows.length !== Math.min(256,count-i*256) ||
          rows.some(([us,hz,note],j) => !Number.isSafeInteger(us) ||
            (j ? us < rows[j-1][0] : us !== blocks[i][1]) ||
            (hz !== null && (!Number.isInteger(hz) || hz < 1 || hz > 1000)) ||
            typeof note !== 'string' || note.length > 4096))
        throw Error('Invalid route block.');
      cache.set(i,rows);
      if (cache.size > 4) cache.delete(cache.keys().next().value);
      return rows;
    }
    return cache.get(i);
  }
  await load(0);
  const dialog = document.createElement('dialog');
  dialog.id = 'route-panel';
  dialog.innerHTML = `
    <div class="live-row"><strong>Recorded route · unverified</strong><button>Close</button></div>
    <video controls playsinline preload="metadata"></video>
    <div class="live-row"><button aria-label="Previous frame">−1</button>
      <label>Movie frame <input type="number" min="0" value="0"></label>
      <button aria-label="Next frame">+1</button><output></output></div>
    <input type="range" min="0" value="0" aria-label="Route position">
    <pre></pre><small>Read only · Movie clock alignment is approximate. Opaque rows show original bytes.</small>`;
  const [close,prev,next] = dialog.querySelectorAll('button');
  const [number,slider] = dialog.querySelectorAll('input');
  const status = dialog.querySelector('output');
  const player = dialog.querySelector('video');
  const url = URL.createObjectURL(file.slice(start+video,file.size,'video/mp4'));
  const error = e => { status.textContent = e.message; };
  let current = 0, version = 0;
  number.max = slider.max = String(count-1);
  async function display(n,seek) {
    const id = ++version;
    n = Math.max(0,Math.min(count-1,Math.trunc(n || 0)));
    const lo = Math.max(0,n-4), hi = Math.min(count,n+5);
    const lines = [];
    let time;
    for (let i=lo; i<hi; i++) {
      const [us,hz,note] = (await load(Math.floor(i/256)))[i%256];
      if (id !== version) return;
      if (i === n) time=us/1e6;
      lines.push((i===n?'▶ ':'  ')+String(i).padStart(8)+'  '+String(hz ?? '?').padStart(4)+' Hz  '+note);
    }
    current=n;
    slider.value = String(n);
    if (document.activeElement !== number || seek) number.value = String(n);
    dialog.querySelector('pre').textContent = lines.join('\n');
    status.textContent = 'of '+(count-1)+' · '+time.toFixed(3)+' s';
    if (seek) { player.pause(); player.currentTime=time; }
  }
  const go = n => display(n,true).catch(error);
  prev.onclick = () => go(current-1);
  next.onclick = () => go(current+1);
  number.onchange = () => go(number.valueAsNumber);
  slider.oninput = () => go(slider.valueAsNumber);
  player.ontimeupdate = async () => {
    if (player.paused) return;
    const us=player.currentTime*1e6, id=version;
    let low=0, high=blocks.length;
    while (high-low>1) {
      const mid = (low+high)>>1;
      if (blocks[mid][1]<=us) low=mid; else high=mid;
    }
    try {
      const block = await load(low);
      if (id!==version || player.paused) return;
      const index=block.findLastIndex(row => row[0]<=us);
      await display(low*256+Math.max(0,index),false);
    } catch(e) { error(e); }
  };
  player.onerror = () => error(Error('Cannot decode H.264 capture.'));
  close.onclick = () => dialog.close();
  dialog.onclose = () => {
    version++;
    player.pause();
    player.removeAttribute('src');
    player.load();
    URL.revokeObjectURL(url);
    dialog.remove();
  };
  document.body.append(dialog);
  dialog.showModal();
  player.src = url;
  await display(0,false);
}
