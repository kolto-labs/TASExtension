// X11 keysyms used by libTAS. Keep score names aligned with kptas.score.keys.
const symbols = {
  backspace: 0xff08, tab: 0xff09, enter: 0xff0d, pause: 0xff13, scrolllock: 0xff14,
  esc: 0xff1b, home: 0xff50, left: 0xff51, up: 0xff52, right: 0xff53, down: 0xff54,
  pgup: 0xff55, pgdn: 0xff56, end: 0xff57, prtsc: 0xff61, ins: 0xff63, del: 0xffff,
  numlock: 0xff7f, numenter: 0xff8d, nummul: 0xffaa, numadd: 0xffab, numsub: 0xffad,
  numdec: 0xffae, numdiv: 0xffaf, lshift: 0xffe1, rshift: 0xffe2, lctrl: 0xffe3,
  rctrl: 0xffe4, capslock: 0xffe5, lalt: 0xffe9, ralt: 0xffea,
  space: 32, minus: 45, equals: 61, lbracket: 91, rbracket: 93, backslash: 92,
  semicolon: 59, apostrophe: 39, grave: 96, comma: 44, period: 46, slash: 47,
};
for (const k of 'abcdefghijklmnopqrstuvwxyz0123456789') symbols[k] = k.charCodeAt(0);
for (let i = 0; i < 10; i++) symbols['num' + i] = 0xffb0 + i;
for (let i = 1; i <= 12; i++) symbols['f' + i] = 0xffbd + i;
export const KEYSYMS = Object.freeze(symbols);
