// The directory handle is the authority. Never request the prefix or game folder.
const panel = document.createElement('dialog');
panel.id = 'live-panel';
panel.innerHTML = `
  <div class="live-row"><strong>Stasis / libTAS</strong>
    <button id="live-close">Close</button></div>
  <p>Movie frames · unverified · simulated timeline stays separate</p>
  <output aria-live="polite"></output>
  <div class="live-row">
    <button data-op="pause">Pause</button><button data-op="step">+1 frame</button>
    <button data-op="play">Play</button>
    <label>Frame <input id="target" type="number" min="2"></label>
    <button data-op="seek">Seek</button>
  </div>
  <small></small><p id="live-sample"></p>
  <pre></pre>
  <div class="live-row">
    <label>Key <input id="live-key" value="enter"></label>
    <label>From <input id="old" type="number" min="1"></label>
    <label>To <input id="new" type="number" min="1"></label>
    <label>Length <input id="live-length" type="number" min="1" value="1"></label>
    <button data-op="move">Move input</button>
  </div>
  <div class="live-row">
    <button data-op="undo">Undo</button><select aria-label="Child branch"></select>
    <button data-op="redo">Redo</button>
  </div>
  <p>Pause and rewind before both taps. Only saved slots have frontend acknowledgements.
  Resume within five minutes or playback resumes automatically.</p>`;
document.body.append(panel);
const el = selector => panel.querySelector(selector);
let directory, view, sending = false, timer;
const showError = e => { el('output').textContent = e.message; };
document.querySelector('#open-live').onclick = async () => {
  try {
    if (!window.showDirectoryPicker) throw Error('Use a Chromium browser with directory access.');
    const folder = await window.showDirectoryPicker({mode:'readwrite'});
    if (folder.name !== 'control') throw Error('Choose the control subdirectory inside the live session.');
    directory = folder;
    view = null;
    panel.showModal();
    refresh();
  } catch (e) { if (e.name !== 'AbortError') window.alert(e.message); }
};
el('#live-close').onclick = () => panel.close();
panel.onclose = () => { clearTimeout(timer); directory = null; };
async function refresh() {
  const current = directory;
  try {
    const file = await (await current.getFileHandle('status.json')).getFile();
    if (file.size > 65536) throw Error('Oversized controller response');
    const next = JSON.parse(await file.text());
    if (current !== directory) return;
    view = next;
    if (view.state === 'closed') {
      el('output').textContent = 'Session closed';
      return;
    }
    el('output').textContent = view.error || 
      `Frame ${view.frame} / ${view.count-1} · ${view.state} · branch ${view.branch} · ${view.result}`;
    el('small').textContent = (view.confirmations === 'acknowledged' ? 'Saved slots  ' : 'Requested slots  ') + Object.entries(view.slots).map(([i,n])=>i+' @ '+n).join('  ');
    el('pre').textContent = view.rows.map(([n,hz,text]) =>
      (n === view.frame ? '▶ ' : '  ') + String(n).padStart(8) + '   ' + hz + ' Hz   ' + text).join('\n');
    const s = view.sample;
    el('#live-sample').textContent = s?.mapped
      ? 'K1 sample at '+s.frame+' · Reinitializing '+s.reinitializing+' · VSync '+s.vsync+
        ' · Ambient words '+(s.ambient_available ? s.ambient0+' / '+s.ambient1 : 'unavailable')
      : 'No mapped K1 sample';
    const select = el('select');
    if (select.dataset.branch !== String(view.branch)) {
      select.replaceChildren(...view.children.map(i=>new Option('Branch '+i, i)));
      select.dataset.branch = view.branch;
    }
  } catch(e) { showError(e); }
  if (directory === current) timer = setTimeout(refresh, 120);
}
panel.querySelectorAll('[data-op]').forEach(button => button.onclick = async () => {
  if (!view || sending || view.busy || view.state === 'closed') return;
  sending = true;
  try {
    const cmd = {id:view.id+1, op:button.dataset.op, key:el('#live-key').value.trim(),
      length:el('#live-length').value, old:el('#old').value, new:el('#new').value, target:el('#target').value,
      branch:el('select').value};
    const handle = await directory.getFileHandle('command.json',{create:true});
    const out = await handle.createWritable();
    await out.write(JSON.stringify(cmd));
    await out.close();
    view = null;
  } catch(e) { showError(e); }
  finally { sending = false; }
});
