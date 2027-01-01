// Small DOM helpers shared by the TV surface and its overlays.
import {icon} from './icons.js';
import {esc} from './programmes.js';

export const $ = id => document.getElementById(id);
export const $$ = (s, root = document) => [...root.querySelectorAll(s)];
export const screen = $('screen');
export const now = () => Date.now()/1000;
export const bridge = window.webkit?.messageHandlers?.television;
export const btn = (key, label, glyph = '') => `<button class="entry" data-ui="${key}">${icon(glyph)}${label}</button>`;
export const paint = (node, glyph) => { node.innerHTML = icon(glyph); };

let feedbackTimer;
export function keepMessage() {
  clearTimeout(feedbackTimer);
}
export function message(text, detail = '', error = false, ms = 3100) {
  keepMessage();
  const box = $('feedback');
  $('playChoices').hidden = true;
  $('response').innerHTML = (detail ? `<small>${esc(detail)}</small>` : '') + esc(text);
  box.hidden = !text;
  box.classList.toggle('bad', error);
  if (ms) feedbackTimer = setTimeout(() => { box.hidden = true; }, ms);
}

export function problem(error) {
  message(error instanceof TypeError ? '电视服务已断开，正在重新连接' : error.message, '', true);
}

// Arrow navigation follows the layout so custom libraries work at any window size.
export function focusables(root) {
  return $$('button:not(:disabled), input, summary',root).filter(el=>el.offsetWidth && !el.closest('[inert]'));
}
export function focusTile(target) {
  target.focus({preventScroll:true});
  // Repeated remote presses must never leave the highlighted row off screen.
  const behavior = (!$('shade').hidden || matchMedia('(prefers-reduced-motion: reduce)').matches) ? 'auto' : 'smooth';
  target.scrollIntoView({block:'nearest',inline:'nearest',behavior});
}
