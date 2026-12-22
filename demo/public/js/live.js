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
    <button data-op="stop" disabled>Stop take</button>
    <label>Frame <input id="target" type="number" min="1"></label>
    <button data-op="seek">Seek</button>
    <button data-op="restart" hidden title="Add or remove a scripted relaunch on a blank held frame">Toggle restart</button>
    <button data-op="focus" hidden title="Insert or remove a focus transition on the held frame">Toggle focus edge</button>
    <button data-op="save" hidden>Save machine</button>
  </div>
  <figure hidden><img alt="Guest desktop"><figcaption></figcaption></figure>
  <section id="live-events" hidden>
    <div class="live-row">
      <select id="rule" aria-label="Game event"></select>
      <label>Timeout <input id="limit" type="number" min="1" value="120"></label>
      <button data-op="until">Run to event</button>
    </div>
    <div class="live-row">
      <select id="milestone" aria-label="Observed frame"></select>
      <label>Offset <input id="offset" type="number" value="-1"></label>
      <button id="use-event">Set seek and edit frame</button>
    </div>
  </section>
  <small></small><p id="live-sample"></p>
  <p id="game-activity" hidden></p>
  <pre></pre>
  <div class="live-row">
    <label>Key <input id="live-key" value="enter"></label>
    <label>From <input id="old" type="number" min="1"></label>
    <label>To <input id="new" type="number" min="1"></label>
    <label>Length <input id="live-length" type="number" min="1" value="1"></label>
    <button data-op="move">Move input</button>
    <button data-op="hold" hidden>Record hold</button>
    <button data-op="lift" hidden>Record release</button>
    <button data-op="finish" hidden>Finish recording</button>
    <button data-op="record" title="Add this key to one frame during playback">Record tap</button>
  </div>
  <div class="live-row">
    <label>Edit frame <input id="live-at" type="number" min="1" placeholder="Current"></label>
    <button data-op="press">Press key</button><button data-op="release">Release key</button>
  </div>
  <div class="live-row">
    <select id="pointer-mode" aria-label="Pointer mode"><option value="R">Relative</option><option value="A">Absolute</option></select>
    <label>X <input id="pointer-x" type="number" value="0"></label>
    <label>Y <input id="pointer-y" type="number" value="0"></label>
    <button data-op="pointer">Set pointer</button>
    <button data-op="motion" hidden title="Apply X and Y each frame until recording finishes">Record pointer</button>
    <label>Wheel <input id="wheel" type="number" value="0"></label>
    <button data-op="wheel" disabled>Set wheel</button>
  </div>
  <div class="live-row">
    <button data-op="undo">Undo</button><select id="child" aria-label="Child branch"></select>
    <button data-op="redo">Redo</button>
  </div>
  <p id="live-help">Pause and rewind before both taps. Only saved slots have frontend acknowledgements.
  Resume within five minutes or playback resumes automatically.</p>`;
document.body.append(panel);
const el = selector => panel.querySelector(selector);
let directory, view, sending = false, timer, waitingFor = 0;
const remoteToken = document.querySelector('#remote-token');
async function remote(session, cmd) {
  const response = await fetch(cmd ? '/command' : '/status', {
    method: cmd ? 'POST' : 'GET',
    headers: {Authorization:'Bearer ' + session.token, 'Content-Type':'application/json'},
    body: cmd ? JSON.stringify(cmd) : undefined, credentials:'omit',
    cache:'no-store', redirect:'error', signal:AbortSignal.timeout(5000)
  });
  if (response.status === 401) throw Error('Session token rejected.');
  if (response.status === 409) throw Error('Position changed. Check the current branch before retrying.');
  if (response.status === 503) throw Error('Waiting for the first libTAS frame.');
  if (!response.ok) throw Error('Controller returned HTTP ' + response.status);
  return response.json();
}
const showError = e => { el('output').textContent = e.message; };
document.querySelector('#open-live').onclick = async () => {
  try {
    waitingFor = 0;
    if (remoteToken) {
      const token = remoteToken.value.trim();
      if (!token || location.protocol !== 'https:') throw Error('Enter a session token over HTTPS.');
      directory = {token};
      remoteToken.value = '';
      view = null;
      panel.showModal();
      refresh();
      return;
    }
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
let screenUrl, screenHash, fetching = false;
function clearScreen() {
  if (screenUrl) URL.revokeObjectURL(screenUrl);
  screenUrl = screenHash = null;
  el('figure').hidden = true;
  el('img').removeAttribute('src');
}
panel.onclose = () => { clearTimeout(timer); directory = null; clearScreen(); };
async function display(current, screen) {
  if (!screen) { clearScreen(); return; }
  if (fetching) return;
  if (screenHash !== screen.sha256) {
    fetching = true;
    try {
      let blob;
      if (current.token) {
        const r = await fetch('/display',{headers:{Authorization:'Bearer '+current.token},
          credentials:'omit',redirect:'error',cache:'no-store',signal:AbortSignal.timeout(5000)});
        if (!r.ok) return;
        blob = await r.blob();
      } else blob = await (await current.getFileHandle('display.png')).getFile();
      if (blob.size > 16777216) return;
      const buffer = await blob.arrayBuffer();
      const hash = await crypto.subtle.digest('SHA-256',buffer);
      const hex = Array.from(new Uint8Array(hash),x=>x.toString(16).padStart(2,'0')).join('');
      if (hex !== screen.sha256 || current !== directory || view?.screen?.sha256 !== hex) return;
      clearScreen();
      screenHash = hex;
      screenUrl = URL.createObjectURL(new Blob([buffer],{type:'image/png'}));
      el('img').src = screenUrl;
    } finally { fetching = false; }
  }
  el('figure').hidden = false;
  el('figcaption').textContent = 'Guest display sampled at movie frame '+screen.frame;
}
async function refresh() {
  const current = directory;
  try {
    let next;
    if (current.token) {
      next = await remote(current);
    } else {
      const file = await (await current.getFileHandle('status.json')).getFile();
      if (file.size > 65536) throw Error('Oversized controller response');
      next = JSON.parse(await file.text());
    }
    if (current !== directory) return;
    view = next;
    display(current,view.screen).catch(showError);
    if (view.id >= waitingFor) waitingFor = 0;
    if (view.state === 'rebooting') {
      el('output').textContent = 'No compatible slot. Replaying from boot to frame '+view.target;
      timer = setTimeout(refresh,500);
      return;
    }
    if (view.state === 'closed') {
      el('output').textContent = view.error || 'Session closed';
      return;
    }
    el('output').textContent = view.error ||
      `Boot ${view.boot} · Frame ${view.frame} / ${view.count-1} · ${view.state} · branch ${view.branch} · ${view.result}`;
    el('[data-op="stop"]').disabled = !view.stop;
    el('[data-op="wheel"]').disabled = !view.wheel;
    for (const op of ['save','hold','lift','motion','finish','focus']) el('[data-op="'+op+'"]').hidden = !view.machine;
    el('[data-op="restart"]').hidden = !view.can_restart;
    if (view.recording) el('output').textContent += ' · Recording ' +
      Object.entries(view.recording).map(([key,v]) => key === 'motion' ? v.join(' ') : key + (v ? ' ↓' : ' ↑')).join(' ');
    el('#live-help').textContent = view.machine
      ? 'Whole guest paused on hold. Seek to replay from a compatible machine checkpoint.'
      : 'Pause and rewind before both taps. Resume within five minutes or playback resumes automatically.';
    el('small').textContent = (view.machine ? 'Machine generation ' : 'File generation ')+view.generation+' · '+view.checked + ' matching samples · ' + (view.confirmations === 'acknowledged' ? 'Saved slots  ' : 'Requested slots  ') + Object.entries(view.slots).map(([i,n])=>i+' @ '+n).join('  ');
    el('pre').textContent = view.rows.map(([n,hz,text]) =>
      (n === view.frame ? '▶ ' : '  ') + String(n).padStart(8) + '   ' + hz + ' Hz   ' + text).join('\n');
    const s = view.sample;
    el('#live-sample').textContent = s?.mapped
      ? 'K1 sample at '+s.frame+' · Reinitializing '+s.reinitializing+' · VSync '+s.vsync+
        ' · Ambient words '+(s.ambient_available ? s.ambient0+' / '+s.ambient1 : 'unavailable') +
        (s.client ? ' · Module '+s.cmod+' · Player '+s.cpid : '') +
        (s.server ? ' · Pause '+s.pause+' · MTM '+s.mtm : '')
      : 'No mapped K1 sample';
    const engine = s?.engine;
    const activity = el('#game-activity');
    activity.hidden = !view.machine;
    if (view.machine) {
      const pieces = [s.draw ? s.width+'×'+s.height : 'No draw',s.samples+' PCM samples at '+s.rate+' Hz'];
      if (Number.isInteger(s.epoch)) pieces.unshift('Process '+(s.epoch+1));
      if (engine && engine !== '-') {
        pieces.push('Gate '+engine.gates,engine.polls+' device reads',
          engine.join_mode === '1' ? engine.joins+' worker joins' : 'Free workers');
        if (engine.player_present === '1') {
          const coord = key => {
            const bytes = new DataView(new ArrayBuffer(4));
            bytes.setUint32(0,Number(engine[key+'_bits']));
            return bytes.getFloat32(0).toFixed(4);
          };
          pieces.push('Area '+engine.area,'XYZ '+['x','y','z'].map(coord).join(', '));
        }
      }
      activity.textContent = pieces.join(' · ');
    }
    el('#live-events').hidden = !view.rules?.length;
    if (view.rules?.length) {
      for (const [name,items] of [['#rule',view.rules.map(label=>[label,label])],
        ['#milestone',view.markers.map(([frame,label])=>[frame+' · '+label,frame])]]) {
        const box = el(name);
        if (box.dataset.items !== JSON.stringify(items)) {
          box.replaceChildren(...items.map(([label,value])=>new Option(label,value)));
          box.dataset.items = JSON.stringify(items);
        }
      }
      el('#use-event').disabled = !view.markers.length;
    }
    const select = el('#child');
    if (select.dataset.branch !== JSON.stringify([view.branch,view.children])) {
      select.replaceChildren(...view.children.map(i=>new Option('Branch '+i, i)));
      select.dataset.branch = JSON.stringify([view.branch,view.children]);
    }
  } catch(e) { showError(e); }
  if (directory === current) timer = setTimeout(refresh, 120);
}
el('#use-event').onclick = () => {
  const n = Number(el('#milestone').value) + Number(el('#offset').value);
  if (!view || !Number.isInteger(n) || n < 1 || n >= view.count) return showError(Error('Choose a playable frame.'));
  el('#target').value = el('#live-at').value = n;
};
panel.querySelectorAll('[data-op]').forEach(button => button.onclick = async () => {
  if (!view || waitingFor || sending || view.busy || view.state === 'closed') return;
  sending = true;
  try {
    const cmd = {id:view.id+1, op:button.dataset.op, key:el('#live-key').value.trim(),
      length:el('#live-length').value, old:el('#old').value, new:el('#new').value, target:el('#target').value,
      at:el('#live-at').value || view.frame, mode:el('#pointer-mode').value,
      wheel:el('#wheel').value, x:el('#pointer-x').value, y:el('#pointer-y').value, branch:el('#child').value};
    if (cmd.op === 'until') Object.assign(cmd,{event:el('#rule').value,limit:el('#limit').value});
    if (new TextEncoder().encode(JSON.stringify(cmd)).length > 2048) throw Error("Command too large");
    if (directory.token) {
      await remote(directory, cmd);
    } else {
      const handle = await directory.getFileHandle('command.json',{create:true});
      const out = await handle.createWritable();
      await out.write(JSON.stringify(cmd));
      await out.close();
    }
    waitingFor = cmd.id;
    view = null;
  } catch(e) { showError(e); }
  finally { sending = false; }
});
