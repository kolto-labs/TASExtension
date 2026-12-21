// libTAS 1.4.8 movie writer. No network, game assets or simulator states.
import { initState, step } from './sim.js';
import { heldIn, KEY_ORDER, sameInput } from './score.js';
import { KEYSYMS } from './keysyms.js';
import { MAX_TICKS } from './holo.js';

const CLOCK = { initial_time_sec: 1076544000, initial_time_nsec: 0, initial_monotonic_time_sec: 3600, initial_monotonic_time_nsec: 0 };

function frame(note, hz, base) {
  const keys = KEY_ORDER.filter(k => heldIn(note, k));
  if (keys.length > 16) throw Error('libTAS supports at most 16 keys on one frame.');
  const keyboard = keys.length ? '|K' + keys.map(k => KEYSYMS[k].toString(16)).join(':') : '';
  const mouse = note.mouse ? note.mouse.join(':') + (note.relative ? ':R' : ':A') : '0:0:R';
  const mask = (heldIn(note, 'lmb') ? '1' : '.') + (heldIn(note, 'mmb') ? '2' : '.') + (heldIn(note, 'rmb') ? '3' : '.') + '..';
  return keyboard + '|M' + mouse + ':' + mask + ':' + (note.wheel || 0) + (hz === base ? '' : '|T' + hz + ':1') + '|\n';
}

// Fixed ASCII member names and zero timestamps make the tar repeatable.
async function archive(files) {
  const parts = [], encoder = new TextEncoder();
  for (const [name, text] of Object.entries(files)) {
    const bytes = encoder.encode(text), header = new Uint8Array(512);
    const put = (offset, value) => header.set(encoder.encode(value), offset);
    put(0, name);
    put(100, '0000600');
    put(108, '0000000');
    put(116, '0000000');
    put(124, bytes.length.toString(8).padStart(11, '0'));
    put(136, '00000000000');
    put(148, '        0');
    put(257, 'ustar');
    put(263, '00');
    put(148, header.reduce((a, b) => a + b, 0).toString(8).padStart(6, '0') + '\0 ');
    parts.push(header, bytes, new Uint8Array((512 - bytes.length % 512) % 512));
  }
  parts.push(new Uint8Array(1024));
  const gzip = new Blob(parts).stream().pipeThrough(new CompressionStream('gzip'));
  return new Response(gzip).blob();
}

export async function movieOf({ prog, cfg, name, nativeSettings }) {
  // Resolve waits against a fresh stand-in run, without moving the playhead,
  // invalidating a branch, or using a stale/truncated recording.
  if (prog.header.tier === 'hands-off') throw Error('libTAS controls the clock. Hands-off scores cannot be exported.');
  if (prog.header.save_ms || (prog.header.start && prog.header.start !== 'boot')) throw Error('Use a boot score without save-time overrides.');
  const g = initState(cfg), rows = [], markers = new Map();
  const add = label => markers.set(rows.length, [...(markers.get(rows.length) || []), label]);
  let duration = 0;
  let ip = 0, mark = 0, variable = false, waits = 0;
  function through(at) {
    while (ip <= at) {
      while (prog.marks[mark]?.at === ip) add(prog.marks[mark++].name);
      if (prog.ins[ip]?.op === 'seg') add(prog.ins[ip].name);
      ip++;
    }
  }
  while (!g.cur.end) {
    step(g, prog);
    if (g.cur.halt) throw Error(g.cur.halt);
    if (g.cur.src < 0) break;
    if (rows.length >= MAX_TICKS) throw Error('Movie exceeds the editor tick limit.');
    through(g.cur.src);
    if (g.cur.wait) waits++;
    duration = g.vt;
    variable ||= g.hz !== prog.hz0;
    rows.push(frame(prog.ins[g.cur.src], g.hz, prog.hz0));
  }
  if (!rows.length) throw Error('Add at least one frame before exporting.');
  through(prog.ins.length);
  const editor = ['[markers]', 'size=' + markers.size];
  let i = 0;
  for (const [pos, labels] of markers) {
    editor.push(++i + '\\frame=' + pos, i + '\\text=' + [...new Set(labels)].join(' / '));
  }
  const config = ['[General]', 'frame_count=' + rows.length, 'savestate_frame_count=' + rows.length,
    'framerate_num=' + prog.hz0, 'framerate_den=1', 'variable_framerate=' + variable,
    'length_sec=' + Math.floor(duration / 1e6), 'length_nsec=' + (duration % 1e6) * 1000,
    'mouse_support=true', 'nb_controllers=0'];
  if (['k1', 'k2'].includes(prog.header.game)) config.push('game_name=' + (prog.header.game === 'k1' ? 'swkotor.exe' : 'swkotor2.exe'));
  for (const [key, fallback] of Object.entries(CLOCK)) {
    const value = Number(prog.header[key] ?? fallback);
    if (!Number.isSafeInteger(value) || value < 0 || (key.endsWith('nsec') && value >= 1e9)) throw Error('Invalid clock field ' + key);
    config.push(key + '=' + value);
  }
  if (nativeSettings) config.push(...nativeSettings);
  const blob = await archive({
    inputs: rows.join(''), 'config.ini': config.join('\n') + '\n', 'editor.ini': editor.join('\n') + '\n',
    'annotations.txt': 'Telos stand-in input projection, branch ' + name + '. No game verification.\n',
  });
  return { blob, frames: rows.length, waits };
}

// Read the input and editor data. Never materialize archive paths or execute scripts.
async function unpack(blob) {
  const parts = [];
  let size = 0;
  for await (const part of blob.stream().pipeThrough(new DecompressionStream('gzip'))) {
    size += part.length;
    if (size > 8 * 1024 * 1024) throw Error('Expanded movie exceeds 8 MiB.');
    parts.push(part);
  }
  const bytes = new Uint8Array(await new Blob(parts).arrayBuffer());
  const decode = new TextDecoder('utf-8', { fatal: true });
  const files = new Map();
  for (let offset = 0; offset + 512 <= size; ) {
    const block = bytes.subarray(offset, offset + 512);
    if (!block.some(Boolean)) break;
    const field = (start, end) => decode.decode(block.subarray(start, end)).split('\0')[0];
    const name = field(0, 100);
    const length = Number.parseInt(field(124, 136), 8);
    const sum = block.reduce((s, b, i) => s + (i >= 148 && i < 156 ? 32 : b), 0);
    offset += 512;
    if (![0, 48].includes(block[156]) || sum !== Number.parseInt(field(148, 156), 8) ||
        !(length >= 0 && offset + length <= size) || files.has(name) || files.size >= 32) {
      throw Error('Invalid libTAS archive member.');
    }
    files.set(name, ['config.ini', 'inputs', 'editor.ini'].includes(name) ? decode.decode(bytes.subarray(offset, offset + length)) : '');
    offset += Math.ceil(length / 512) * 512;
  }
  if (!files.has('config.ini') || !files.has('inputs')) throw Error('Missing libTAS input or configuration file.');
  return files;
}

const keyNames = new Map(KEY_ORDER.map(k => [KEYSYMS[k], k]));
function parseFrame(line, base, number) {
  const keys = [], seen = new Set();
  let hz = base;
  const fail = () => { throw Error('Unsupported libTAS input at frame ' + number + '. Try telos libtas import.'); };
  if (!/^\|(?:[^|]+\|)*$/.test(line)) fail();
  for (const field of line.split('|').slice(1, -1)) {
    if (seen.has(field[0])) fail();
    seen.add(field[0]);
    if (/^K[\da-f]+(:[\da-f]+){0,15}$/i.test(field)) {
      for (const hex of field.slice(1).split(':')) {
        const key = keyNames.get(Number.parseInt(hex, 16));
        if (!key || keys.includes(key)) fail();
        keys.push(key);
      }
    } else if (/^M-?\d{1,9}:-?\d{1,9}:[AR]:[1.][2.][3.]\.\.(?::-?\d{1,9})?$/.test(field)) {
      const [x, y, mode, mask, wheel] = field.slice(1).split(':');
      if (mode === 'A') {
        if (+x < 0 || +y < 0) fail();
        keys.push('m@' + x + ',' + y);
      } else if (+x || +y) keys.push('md' + x + ',' + y);
      if (mask[0] === '1') keys.push('lmb');
      if (mask[1] === '2') keys.push('mmb');
      if (mask[2] === '3') keys.push('rmb');
      if (+wheel) keys.push('wh' + (+wheel > 0 ? '+' : '') + wheel);
    } else if (/^T\d{1,3}:1$/.test(field)) {
      hz = Number(field.slice(1, -2));
      if (hz < 10 || hz > 240) fail();
    } else fail();
  }
  return { hz, note: keys.join(' ') || '.' };
}

function safeMarkers(editor) {
  const fields = new Map(), marks = new Map(), seen = new Set();
  let active = false;
  for (const line of editor.split(/\r?\n/)) {
    if (line.startsWith('[')) active = line === '[markers]';
    const m = active && /^(\d+)\\(frame|text)=(.*)$/.exec(line);
    if (!m) continue;
    if (!fields.has(m[1])) fields.set(m[1], {});
    fields.get(m[1])[m[2]] = m[3];
  }
  for (const { frame, text } of fields.values()) {
    if (!/^\d+$/.test(frame)) continue;
    for (const name of (text || '').split(' / ')) {
      if (!/^[a-z0-9_][a-z0-9_.-]*$/i.test(name) || seen.has(name)) continue;
      if (!marks.has(+frame)) marks.set(+frame, []);
      marks.get(+frame).push('@mark ' + name);
      seen.add(name);
    }
  }
  return marks;
}

export async function scoreFromMovie(blob, metadata = {}) {
  const files = await unpack(blob);
  const config = files.get('config.ini');
  const marks = safeMarkers(files.get('editor.ini') || '');
  const track = config.split(/^\[mainthread_timetrack\]\r?$/m)[1]?.split(/^\[/m)[0];
  metadata.nativeSettings = [];
  if (/^auto_restart=true\r?$/m.test(config)) metadata.nativeSettings.push('auto_restart=true');
  if (track) metadata.nativeSettings.push('[mainthread_timetrack]', ...track.split(/\r?\n/).filter(line => /^\w+=-?\d+$/.test(line)));
  const value = key => Number(config.match(new RegExp('^' + key + '=(\\d+)$', 'm'))?.[1]);
  const base = value('framerate_num');
  if (!(base >= 10 && base <= 240 && value('framerate_den') === 1)) throw Error('Expected 10–240 integer fps.');
  if (value('frame_count') > MAX_TICKS) throw Error('Movie exceeds the editor tick limit.');
  const frames = files.get('inputs').replace(/\r?\n$/, '').split(/\r?\n/);
  if (frames.length > MAX_TICKS || frames.length !== value('frame_count')) throw Error('Frame count mismatch or editor limit exceeded.');
  const gameName = config.match(/^game_name=(swkotor2?\.exe)$/im)?.[1].toLowerCase();
  const game = gameName ? (gameName === 'swkotor.exe' ? 'k1' : 'k2') : 'standin';
  const header = ['#!score v1 game=' + game, 'hz=' + base];
  for (const [key, fallback] of Object.entries(CLOCK)) {
    const v = value(key);
    if (Number.isSafeInteger(v) && v !== fallback) header.push(key + '=' + v);
  }
  const score = [header.join(' ')];
  let rate = base, last = '', count = 0;
  for (const [i, line] of frames.entries()) {
    const { hz, note } = parseFrame(line, base, i);
    if (!marks.has(i) && rate === hz && last === note && !/wh[+-]/.test(note)) { count++; continue; }
    if (count) score.push(count + ' ' + last);
    if (marks.has(i)) score.push(...marks.get(i));
    if (rate !== hz) score.push('@segment frame_' + (i + 1) + ' hz=' + hz);
    rate = hz;
    last = note;
    count = 1;
  }
  score.push(count + ' ' + last);
  if (marks.has(frames.length)) score.push(...marks.get(frames.length));
  return score.join('\n') + '\n';
}

// Keep video data in the original File. Only decode the bounded header and input movie.
export async function readReview(file) {
  const prefix = await file.slice(0, 12).arrayBuffer();
  if (prefix.byteLength !== 12 || new TextDecoder().decode(prefix.slice(0, 8)) !== 'TASVIEW1') throw Error('Expected a Telos review file.');
  const size = new DataView(prefix).getUint32(8, true);
  if (!size || size > 1024 * 1024) throw Error('Invalid capture header length.');
  const { movieBytes, us } = JSON.parse(await file.slice(12, 12 + size).text());
  const start = 12 + size;
  if (!Number.isInteger(movieBytes) || movieBytes < 1 || movieBytes > 8 * 1024 * 1024 ||
      start + movieBytes >= file.size || !Array.isArray(us) || !us.length || us.length > MAX_TICKS ||
      us.some((v, i) => !Number.isSafeInteger(v) || v < 0 || (i && v < us[i - 1]))) throw Error('Invalid capture index.');
  return { movie: file.slice(start, start + movieBytes), us, video: file.slice(start + movieBytes, file.size, 'video/mp4') };
}

function* inputs(prog) {
  let hz = prog.hz0;
  for (const it of prog.ins) {
    if (it.op === 'seg') hz = it.hz || prog.hz0;
    else if (it.op === 'note') {
      for (let i = 0; i < it.count; i++) yield [hz, it];
    } else return;
  }
}

// Compare expanded frames so that splitting a held note does not invalidate its unchanged prefix.
export function capturePrefix(original, edited) {
  if (original.hz0 !== edited.hz0 || original.header.game !== edited.header.game ||
      Object.keys(CLOCK).some(k => original.header[k] !== edited.header[k])) return 0;
  const other = inputs(edited);
  let count = 0;
  for (const [hz, note] of inputs(original)) {
    const row = other.next().value;
    if (!row || row[0] !== hz || !sameInput(note, row[1])) break;
    count++;
  }
  return count;
}
