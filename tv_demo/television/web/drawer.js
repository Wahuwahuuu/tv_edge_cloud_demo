// One overlay stack. Each panel owns its content and its input handlers.
import {$, fadeIn, focusTile, surface, visible} from './ui.js';

export let drawer = '', lastFocus;
const trail = [];
let panels, prepare, changed, panelData;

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

export function openPanel(key, trigger) {
  if (trail.at(-1)?.panel===key) return backDrawer();
  if ((['settings','developer','remote'].includes(drawer) && key!==drawer) ||
      (drawer==='picker' && key==='detail')) {
    trail.push({panel:drawer, data:panelData, item:trigger?.dataset.hand || key, film:trigger?.dataset.film,
      scroll:$('drawerContent').scrollTop});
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
  panelData = undefined;
  trail.length = 0;
  const shade = $('shade');
  surface(shade,false,()=>{
    shade.removeAttribute('data-panel');
    $('drawerContent').replaceChildren();
  });
  $('display').inert = false;
  $('dock').inert = !visible($('dock'));
  if (lastFocus?.isConnected && !lastFocus.closest('[hidden],[inert]')) lastFocus.focus({preventScroll:true});
  changed(previous);
}

export function showDrawer(key, {restore, data=restore?.data} = {}) {
  prepare();
  const content = $('drawerContent');
  const previous = drawer;
  const same = previous === key;
  if (!drawer) lastFocus = document.activeElement;
  drawer = key;
  panelData = data;
  changed(previous);
  $('display').inert = $('dock').inert = true;
  $('shade').dataset.panel = key;
  const {title, mount} = panels[key];
  $('drawerName').textContent = typeof title==='function' ? title(data) : title;
  const up = $('drawerBack');
  up.hidden = !trail.length;
  if (!up.hidden) {
    const parent = panels[trail.at(-1).panel];
    up.setAttribute('aria-label','返回' + (parent.backTitle || parent.title));
  }
  surface($('shade'),true);
  if (!same) {
    content.scrollTop = 0;
    (up.hidden ? $('drawer').querySelector('[data-ui=close]') : up).focus({preventScroll:true});
  }
  const result = mount(content,{same,data});
  if (previous && !same) fadeIn(content);
  if (restore) {
    content.scrollTop = restore.scroll;
    const trigger = restore.film ? content.querySelector(`[data-film="${CSS.escape(restore.film)}"]`)
      : content.querySelector(`[data-ui="${restore.item}"],[data-hand="${restore.item}"]`);
    if (trigger) focusTile(trigger);
  }
  return result;
}
