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

export const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)');
export const scrollBehavior = () => reducedMotion.matches ? 'auto' : 'smooth';
export const visible = node => !node.hidden && !node.classList.contains('closing');

// A closing surface immediately leaves keyboard navigation. The last frame
// stays mounted until its fade ends, even if a new panel interrupts it.
const exits = new WeakMap();
export function surface(node, show, afterClose) {
  if (show === visible(node)) return;
  exits.get(node)?.();
  if (show) {
    node.inert = false;
    node.hidden = false;
    node.classList.remove('closing');
    // Commit the initial style once. No layout reads on animation frames.
    if (!reducedMotion.matches) void node.offsetWidth;
    node.classList.add('open');
    return;
  }
  node.inert = true;
  node.classList.remove('open');
  node.classList.add('closing');
  let timer;
  const cancel = () => {
    clearTimeout(timer);
    node.removeEventListener('transitionend', finish);
    exits.delete(node);
  };
  function finish(event) {
    if (event && (event.target!==node || event.propertyName!=='opacity')) return;
    cancel();
    node.hidden = true;
    node.classList.remove('closing');
    afterClose?.();
  }
  if (reducedMotion.matches) return finish();
  exits.set(node,cancel);
  node.addEventListener('transitionend',finish);
  timer = setTimeout(finish, 260);
}

// Status cards can hold actionable buttons. Remove those controls after
// exit so a later media source cannot inherit the previous shortcuts.
export function dismissNotice(node) {
  surface(node,false,()=>node.replaceChildren());
}

export function animate(node, keyframes, duration) {
  if (!node || reducedMotion.matches) return;
  return node.animate(keyframes,{duration,easing:getComputedStyle(screen).getPropertyValue('--ease-cinema').trim()});
}

export function fadeIn(node) {
  animate(node,[{opacity:0,transform:'translateY(8px)'},{opacity:1,transform:'none'}],220);
}

export function favoriteButton(button, saved) {
  const prior = button.getAttribute('aria-pressed');
  button.setAttribute('aria-pressed',String(saved));
  if (saved && prior==='false') {
    animate(button.querySelector('.icon'),[{transform:'scale(.72)'},{transform:'scale(1.26)',offset:.55},
      {transform:'scale(.95)',offset:.8},{transform:'scale(1)'}],280);
  }
}

let feedbackTimer;
export function keepMessage() {
  clearTimeout(feedbackTimer);
}
export function message(text, detail = '', error = false, ms = 3100) {
  keepMessage();
  const box = $('feedback');
  $('playChoices').hidden = true;
  if (!text) return surface(box,false);
  $('response').innerHTML = (detail ? `<small>${esc(detail)}</small>` : '') + esc(text);
  if (visible(box)) fadeIn($('response'));
  surface(box,true);
  box.classList.toggle('bad', error);
  if (ms) feedbackTimer = setTimeout(() => surface(box,false), ms);
}

export function problem(error) {
  message(error instanceof TypeError ? '电视服务已断开，正在重新连接' : error.message, '', true);
}

// Arrow navigation follows the layout so custom libraries work at any window size.
export function focusables(root) {
  return $$('button:not(:disabled), input, summary',root).filter(el=>el.offsetWidth && !el.closest('[inert]'));
}
export function focusTile(target) {
  if (!target || target.disabled) return;
  target.focus({preventScroll:true});
  // Repeated remote presses must never leave the highlighted row off screen.
  const rect = target.getBoundingClientRect();
  const far = rect.left>innerWidth || rect.right<0 || rect.top>innerHeight || rect.bottom<0;
  const behavior = visible($('shade')) || far ? 'auto' : scrollBehavior();
  target.scrollIntoView({block:'nearest',inline:'nearest',behavior});
}
