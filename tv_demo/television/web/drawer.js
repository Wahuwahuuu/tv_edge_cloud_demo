// One overlay stack. Each panel owns its content and its input handlers.
import {$, focusTile} from './ui.js';

export let drawer = '', lastFocus;
const trail = [];
let panels, prepare, changed;

export function installDrawers(routes, hooks) {
  panels = routes;
  prepare = hooks.prepare;
  changed = hooks.changed;
}
export function setReturnFocus(node) {
  lastFocus = node;
}
export function hasPanel(key) {
  return Object.hasOwn(panels,key);
}

export function openPanel(key) {
  if (trail.at(-1)?.panel===key) return backDrawer();
  if (['settings','developer','remote'].includes(drawer) && key!==drawer) {
    trail.push({panel:drawer, item:key, scroll:$('drawerContent').scrollTop});
  }
  return showDrawer(key);
}

export function backDrawer() {
  const parent = trail.pop();
  if (parent) return showDrawer(parent.panel, {restore:parent});
  closeDrawer();
}

export function closeDrawer() {
  if (!drawer) return;
  const previous = drawer;
  drawer = '';
  trail.length = 0;
  $('shade').hidden = true;
  $('shade').removeAttribute('data-panel');
  $('display').inert = $('dock').inert = false;
  if (lastFocus?.isConnected) lastFocus.focus({preventScroll:true});
  changed(previous);
}

export function showDrawer(key, {restore, weatherTrace} = {}) {
  prepare();
  const content = $('drawerContent');
  const previous = drawer;
  const same = previous === key;
  if (!drawer) lastFocus = document.activeElement;
  drawer = key;
  changed(previous);
  $('display').inert = $('dock').inert = true;
  $('shade').hidden = false;
  $('shade').dataset.panel = key;
  const {title, mount} = panels[key];
  $('drawerName').textContent = typeof title==='function' ? title(weatherTrace) : title;
  const up = $('drawerBack');
  up.hidden = !trail.length;
  if (!up.hidden) up.setAttribute('aria-label','返回' + panels[trail.at(-1).panel].title);
  if (!same) {
    content.scrollTop = 0;
    (up.hidden ? $('drawer').querySelector('[data-ui=close]') : up).focus({preventScroll:true});
  }
  const result = mount(content,{same,weatherTrace});
  if (restore) {
    content.scrollTop = restore.scroll;
    const trigger = content.querySelector(`[data-ui="${restore.item}"],[data-hand="${restore.item}"]`);
    if (trigger) focusTile(trigger);
  }
  return result;
}
