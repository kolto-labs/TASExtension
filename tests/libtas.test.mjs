import test from 'node:test';
import assert from 'node:assert/strict';
import { parseScore, EXAMPLE } from '../demo/public/js/score.js';
import { movieOf, scoreFromMovie } from '../demo/public/js/libtas.js';

function branch(text) {
  const { prog, errors } = parseScore(text);
  assert.deepEqual(errors, []);
  return { prog, cfg: { budget: 32 }, name: 'correction' };
}

test('waits resolve to explicit frames without mutating the branch', async () => {
  const b = branch(EXAMPLE);
  const before = structuredClone(b);
  const { blob, frames, waits } = await movieOf(b);
  assert.deepEqual(b, before);
  assert.equal(frames, 1165);
  assert.equal(waits, 63);
  const text = await scoreFromMovie(blob);
  assert.doesNotMatch(text, /@sync/);
  assert.match(text, /@segment frame_324 hz=120/);
  assert.equal((await movieOf(branch(text))).frames, frames);
});

test('corrected Enter, save, load and pointer survive export and import', async () => {
  const text = '#!score v1 game=standin hz=60\n5 .\n1 enter\n1 f4\n2 m@24,32 lmb rmb\n1 f5\n';
  const { blob } = await movieOf(branch(text));
  assert.equal(await scoreFromMovie(blob), text);
});

test('unreached waits and malformed archives fail closed', async () => {
  await assert.rejects(movieOf(branch('1 .\n@sync load.done timeout=3\n')), /waited/);
  await assert.rejects(scoreFromMovie(new Blob(['invalid'])));
});
