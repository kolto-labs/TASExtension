// libTAS 1.4.8 movie writer. No network, game assets or simulator states.
import { initState, step } from './sim.js';
import { heldIn, KEY_ORDER } from './score.js';
import { MAX_TICKS } from './holo.js';

const SPECIAL = { space: 32, esc: 0xff1b, tab: 0xff09, enter: 0xff0d, f4: 0xffc1, f5: 0xffc2 };

function frame(note, hz, base) {
  const keys = KEY_ORDER.filter(k => heldIn(note, k));
  if (keys.length > 16) throw Error('libTAS supports at most 16 keys on one frame.');
  const keyboard = keys.length ? '|K' + keys.map(k => (SPECIAL[k] ?? k.charCodeAt(0)).toString(16)).join(':') : '';
  const mouse = note.mouse ? note.mouse.join(':') + ':A' : '0:0:R';
  const mask = (heldIn(note, 'lmb') ? '1' : '.') + '.' + (heldIn(note, 'rmb') ? '3' : '.') + '..';
  return keyboard + '|M' + mouse + ':' + mask + ':0' + (hz === base ? '' : '|T' + hz + ':1') + '|\n';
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

export async function movieOf({ prog, cfg, name }) {
  // Resolve waits against a fresh stand-in run, without moving the playhead,
  // invalidating a branch, or using a stale/truncated recording.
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
    editor.push(++i + '\\frame=' + pos, i + '\\text=' + labels.join(' / '));
  }
  const config = ['[General]', 'frame_count=' + rows.length, 'savestate_frame_count=' + rows.length,
    'framerate_num=' + prog.hz0, 'framerate_den=1', 'variable_framerate=' + variable,
    'length_sec=' + Math.floor(duration / 1e6), 'length_nsec=' + (duration % 1e6) * 1000,
    'mouse_support=true', 'nb_controllers=0', 'initial_time_sec=1', 'initial_monotonic_time_sec=3600'];
  const blob = await archive({
    inputs: rows.join(''), 'config.ini': config.join('\n') + '\n', 'editor.ini': editor.join('\n') + '\n',
    'annotations.txt': 'Telos stand-in input projection, branch ' + name + '. No game verification.\n',
  });
  return { blob, frames: rows.length, waits };
}

// Read only the two input files. Never materialize archive paths or execute scripts.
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
    files.set(name, ['config.ini', 'inputs'].includes(name) ? decode.decode(bytes.subarray(offset, offset + length)) : '');
    offset += Math.ceil(length / 512) * 512;
  }
  if (!files.has('config.ini') || !files.has('inputs')) throw Error('Missing libTAS input or configuration file.');
  return files;
}

const keyNames = new Map(KEY_ORDER.map(k => [SPECIAL[k] ?? k.charCodeAt(0), k]));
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
    } else if (/^M\d{1,4}:\d{1,4}:[AR]:[1.]\.[3.]\.\.(?::0)?$/.test(field)) {
      const [x, y, mode, mask] = field.slice(1).split(':');
      if (mode === 'A') keys.push('m@' + x + ',' + y);
      else if (+x || +y) fail();
      if (mask[0] === '1') keys.push('lmb');
      if (mask[2] === '3') keys.push('rmb');
    } else if (/^T\d{1,3}:1$/.test(field)) {
      hz = Number(field.slice(1, -2));
      if (hz < 10 || hz > 240) fail();
    } else fail();
  }
  return { hz, note: keys.join(' ') || '.' };
}

export async function scoreFromMovie(blob) {
  const files = await unpack(blob);
  const config = files.get('config.ini');
  const value = key => Number(config.match(new RegExp('^' + key + '=(\\d+)$', 'm'))?.[1]);
  const base = value('framerate_num');
  if (!(base >= 10 && base <= 240 && value('framerate_den') === 1)) throw Error('Expected 10–240 integer fps.');
  const frames = files.get('inputs').replace(/\r?\n$/, '').split(/\r?\n/);
  if (frames.length > MAX_TICKS || frames.length !== value('frame_count')) throw Error('Frame count mismatch or editor limit exceeded.');
  const score = ['#!score v1 game=standin hz=' + base];
  let rate = base, last = '', count = 0;
  for (const [i, line] of frames.entries()) {
    const { hz, note } = parseFrame(line, base, i);
    if (rate === hz && last === note) { count++; continue; }
    if (count) score.push(count + ' ' + last);
    if (rate !== hz) score.push('@segment frame_' + (i + 1) + ' hz=' + hz);
    rate = hz;
    last = note;
    count = 1;
  }
  score.push(count + ' ' + last);
  return score.join('\n') + '\n';
}
