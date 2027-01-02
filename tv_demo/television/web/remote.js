// The on-screen handset and keyboard dispatch the same TV actions.
import {state, films, series, onPlayer, broadcast, channelByNumber, remote} from './api.js';
import {$, $$, screen, paint, message, focusables, focusTile} from './ui.js';
import {drawer, closeDrawer, showDrawer} from './drawer.js';
import {activeFilm, isCurrentFeature, navigate, openDetails, moveSelection, returnToBrowse, tune} from './browse.js';
import {wakeControls} from './player.js';
import {icon} from './icons.js';
import {episodeControls} from './series.js';

const input = $('command');
let typed = '', digitTimer;
let choose;
const back = () => choose('back');
export function installRemote(dispatch) {
  choose = dispatch;
  document.addEventListener('keydown',keydown);
}

export function mountRemote(content) {
  content.innerHTML = remoteUI();
  updateHand();
  if (!onPlayer()) handTarget()?.classList.add('handTarget');
}

export function updateHand() {
  const toggle = document.querySelector('.handset [data-hand=toggle]');
  if (toggle) paint(toggle, onPlayer() && !state.playing.paused ? 'pause' : 'play');
  if (drawer==='remote') {
    const controls = episodeControls(state,films,series);
    for (const name of ['prev','next','channels']) {
      const button = document.querySelector('.handset [data-hand='+name+']');
      if (!button) continue;
      const label = name==='channels'?'选':name==='next'?'下一':'上一';
      button.setAttribute('aria-label',label+(controls?'集':'台'));
      if (name==='channels') button.querySelector('small').textContent = controls?'选集':'频道表';
      button.disabled = name!=='channels' && !!controls && !controls[name];
      if (name==='next') button.parentElement.querySelector('span').textContent = controls?'剧集':'频道';
    }
    const film = activeFilm();
    const favorite = document.querySelector('.handset [data-hand=favorite]');
    if (favorite) {
      favorite.disabled = !film && !broadcast();
      favorite.setAttribute('aria-pressed',String(broadcast() ? state.saved_stations.includes(state.playing.station)
        : !!film && state.favorites.includes(film.id)));
    }
    if (toggle) toggle.disabled = !onPlayer() && !film && !handTarget()?.dataset.channel;
  }
  $$('[data-hand=forward],[data-hand=rewind]').forEach(el=>{el.disabled=!onPlayer() || broadcast();});
  const mute = document.querySelector('[data-hand=mute]');
  if (mute) mute.setAttribute('aria-pressed',String(state.muted));
}

function remoteUI() {
  const legends = {assistant:'语音',settings:'设置',back:'返回',home:'主页',channels:'频道表',
    mute:'静音',favorite:'收藏',rewind:'快退',forward:'快进'};
  const key = (name, image, label) => `<button data-hand="${name}" aria-label="${label}">${image ? icon(image) : 'OK'}${legends[name]?`<small aria-hidden="true">${legends[name]}</small>`:''}</button>`;
  return `<div class="handset">
    <div class="handRow">${key('off','power','关机')}${key('assistant','ai','电视助手')}${key('settings','settings','电视设置')}</div>
    <div class="directionPad" role="group" aria-label="方向与确认">
      ${key('up','up','向上')}${key('left','left','向左')}${key('ok','','确认')}${key('right','right','向右')}${key('down','down','向下')}
    </div>
    <div class="handRow">${key('back','back','返回')}${key('home','home','首页')}${key('channels','list','选台')}</div>
    <div class="handRockers">
      <div>${key('volUp','plus','音量加')}<span>音量</span>${key('volDown','minus','音量减')}</div>
      <section>${key('mute','mute','静音')}${key('favorite','heart','收藏')}</section>
      <div>${key('next','up','下一台')}<span>频道</span>${key('prev','down','上一台')}</div>
    </div>
    <div class="handRow">${key('rewind','rewind','快退十秒')}${key('toggle','play','播放或暂停')}${key('forward','forward','快进十秒')}</div>
    <div class="handBrand">SparkLab<b>TV</b></div>
  </div>`;
}

// Point the on-screen remote at the very same buttons as keyboard navigation.
// Only the hand-held key has keyboard focus while the overlay is visible.
function handTarget() {
  return document.querySelector('#display .handTarget') ||
    (state.page==='guide' ? document.querySelector('.stations .tuned') : null) ||
    document.querySelector('#browse .primary, #browse .filters .current, #browse .tile, #browse .grid button') ||
    document.querySelector('nav .current');
}
export function clearHandTarget() {
  document.querySelector('#display .handTarget')?.classList.remove('handTarget');
}
export function handKey(key) {
  if (key==='toggle' && !onPlayer() && handTarget()?.dataset.channel) return handKey('ok');
  if (['channels','next','prev'].includes(key) && episodeControls(state,films,series)) {
    return choose(key==='channels'?'channelList':key);
  }
  if (key==='next' || key==='prev') return remote('step_channel',{step:key==='next'?1:-1},true);
  if (key==='home') return remote('navigate',{page:'home'});
  if (key==='back') {
    if (onPlayer()) return returnToBrowse(true);
    if (state.page!=='home') return remote('navigate',{page:'home'});
    return closeDrawer();
  }
  const arrow = {up:'ArrowUp',left:'ArrowLeft',right:'ArrowRight',down:'ArrowDown'}[key];
  if (key!=='ok' && !arrow) return choose(key);
  if (onPlayer()) {
    if (key==='ok') return choose(broadcast()?'channels':'toggle');
    if (key==='up' || key==='down') return handKey(key==='up'?'next':'prev');
    if (broadcast()) return key==='left' ? choose('channels') : remote('return_channel',{},true);
    return choose(key==='left'?'rewind':'forward');
  }
  const here = handTarget();
  if (!here) return;
  if (key==='ok') {
    closeDrawer();
    return here.click();
  }
  const control = document.activeElement;
  const display = $('display');
  // Make the TV focusable just for the synchronous directional move. This
  // preserves native focusin handlers for the movie and documentary shelves.
  display.inert = false;
  try {
    here.focus({preventScroll:true});
    move(arrow,true);
    const next = document.activeElement;
    if (display.contains(next)) {
      clearHandTarget();
      next.classList.add('handTarget');
      updateHand();
    }
  } finally {
    display.inert = true;
    control?.focus({preventScroll:true});
  }
}

function move(key, fromHand=false) {
  const panel = drawer && !fromHand;
  const root = fromHand ? $('display') : panel ? $('drawer') : screen;
  const items = focusables(root).filter(el=>!el.matches('.cardInfo'));
  const here = document.activeElement;
  if (drawer==='picker') {
    const grid = root.querySelector('.libraryChoices');
    const cards = [...grid.children], index = cards.indexOf(here);
    if (index<0) {
      if (key==='ArrowDown' && cards.length) focusTile(cards[0]);
      return;
    }
    const columns = getComputedStyle(grid).gridTemplateColumns.split(' ').length;
    const col = index%columns, row = index-col;
    const target = {
      ArrowLeft:col ? cards[index-1] : null,
      ArrowRight:col+1<columns ? cards[index+1] : null,
      ArrowUp:row ? cards[index-columns] : root.querySelector('[data-ui=close]'),
      ArrowDown:row+columns<cards.length ? cards[Math.min(index+columns,cards.length-1)] : null
    }[key];
    if (target) focusTile(target);
    return;
  }
  if (panel && key==='ArrowRight' && here.matches('.menuLink')) return here.click();
  if (drawer==='detail' && !root.querySelector('.seriesDetail')) {
    const play = root.querySelector('.primary');
    if (key==='ArrowUp') return focusTile(here.matches('[data-restart]') ? play : root.querySelector('[data-ui=close]'));
    if (key==='ArrowDown') return focusTile(here.closest('.drawerTop') ? play : root.querySelector('[data-restart]') || here);
    if (here.closest('.actions')) focusTile(key==='ArrowRight' ? root.querySelector('[data-favorite]') : play);
    return;
  }
  if (drawer==='settings' || drawer==='picture') {
    // These rows form one vertical list, including the two range controls.
    if (key==='ArrowDown' || key==='ArrowUp') {
      const rows = focusables($('drawerContent'));
      const from = rows.indexOf(here);
      const top = !$('drawerBack').hidden ? $('drawerBack') : items[0];
      const target = key==='ArrowDown' ? rows[from+1] : rows[from-1] || top;
      if (target) focusTile(target);
      return;
    }
    if (!here.closest('.drawerTop')) {
      if (key==='ArrowLeft' && drawer==='picture') back();
      return;
    }
  }
  if (!panel && moveSelection(key,here)) return;
  if (!items.includes(here)) {
    const initial = panel ? items[0] : document.querySelector('#browse .primary, #browse .tile') ||
      document.querySelector('nav .current');
    return initial?.focus();
  }
  const source = here.getBoundingClientRect();
  const horizontal = key==='ArrowLeft' || key==='ArrowRight';
  const sign = key==='ArrowLeft' || key==='ArrowUp' ? -1 : 1;
  let score = Infinity, target;
  for (const el of items) {
    const rect = el.getBoundingClientRect();
    const x = rect.x - source.x + (rect.width-source.width)/2;
    const y = rect.y - source.y + (rect.height-source.height)/2;
    const dist = sign*(horizontal ? x : y), cross = Math.abs(horizontal ? y : x);
    if (dist < 6) continue;
    const cost = dist + cross*2 + cross*cross/dist;
    if (cost < score) { target = el; score = cost; }
  }
  if (target) focusTile(target);
}

export function cancelDigits() {
  if (!typed) return;
  clearTimeout(digitTimer);
  typed = '';
  message('');
  return true;
}
function digits(k) {
  clearTimeout(digitTimer);
  typed = (typed + k).slice(-2);
  message(typed, '选择频道',false,1100);
  digitTimer = setTimeout(()=>{
    const ch = channelByNumber(String(Number(typed)));
    if (ch) tune(ch.name);
    else message('没有 ' + typed + ' 号频道');
    typed = '';
  }, 750);
}

function keydown(e) {
  if (!state || e.isComposing || e.ctrlKey || e.altKey || e.metaKey) return;
  const k = e.key;
  const active = document.activeElement;
  wakeControls();
  if (!$('playChoices').hidden && k.startsWith('Arrow')) {
    const grid = $('choiceGrid'), choices = [...grid.children];
    if (active===input && k==='ArrowUp' && !input.value) {
      e.preventDefault();
      return focusTile(choices[0]);
    }
    if (grid.contains(active)) {
      e.preventDefault();
      const columns = getComputedStyle(grid).gridTemplateColumns.split(' ').length;
      const offset = {ArrowLeft:-1, ArrowRight:1, ArrowUp:-columns, ArrowDown:columns}[k];
      const next = choices[choices.indexOf(active)+offset];
      return focusTile(next || (k==='ArrowDown' ? input : active));
    }
  }
  if (k===' ' && active.closest('#choiceGrid')) return;
  if (active?.type==='number') {
    if (k==='Escape') { e.preventDefault(); back(); }
    return;
  }
  if (active?.type==='text') {
    if (k==='Escape') {
      e.preventDefault();
      if (active===input) choose('dismiss');
      else if (drawer) back();
      else active.blur();
    }
    if (k==='Enter' && active.id==='searchField') {
      e.preventDefault();
      $('matches').querySelector('button')?.focus();
    }
    return;
  }
  if (k==='Tab' && drawer) {
    const options = focusables($('drawer'));
    if ((e.shiftKey && active===options[0]) || (!e.shiftKey && active===options.at(-1))) {
      e.preventDefault(); options[e.shiftKey?options.length-1:0].focus();
    }
    return;
  }
  if (k==='Enter' && active.dataset.hero!==undefined && isCurrentFeature(+active.dataset.hero)) {
    e.preventDefault();
    document.querySelector('.hero .primary')?.click();
    return;
  }
  if (k==='Enter' && e.repeat && active.hasAttribute('data-station')) return e.preventDefault();
  if (k==='Enter' && ['BUTTON','SUMMARY'].includes(active.tagName)) return;
  if (active.type==='range' && ['ArrowLeft','ArrowRight','Home','End'].includes(k)) return;
  const run = task=>{ e.preventDefault(); task(); };
  if (k==='Escape' || k==='Backspace') return run(back);
  if (k==='/') return run(()=>choose('assistant'));
  if (state.power!=='ON') {
    if (k==='Enter' || k===' ') return run(()=>choose('wake'));
    return;
  }
  if (k==='Home') return run(()=>{
    if (!drawer && state.page==='home') $('browse').scrollTo({top:0,behavior:'smooth'});
    else navigate('home');
  });
  if (k.toLowerCase()==='i' && !drawer && !onPlayer() && activeFilm()) {
    return run(openDetails);
  }
  if (broadcast() && !drawer) {
    if (k==='Enter') return run(()=>{
      const confirm = $('tunerNotice').querySelector('.primary');
      if (confirm) confirm.click();
      else showDrawer('channels');
    });
    if (k==='ArrowLeft') return run(()=>showDrawer('channels'));
    if (k==='ArrowRight') return run(()=>remote('return_channel',{},true));
  }
  if (k.startsWith('Arrow') && (drawer || !onPlayer())) return run(()=>move(k));
  if (k==='Enter' && !drawer && !onPlayer()) {
    const selector = state.page==='guide' ? '.stations .tuned' : '#browse .primary, #browse .tile';
    return run(()=>document.querySelector(selector)?.click());
  }
  if (/^\d$/.test(k)) {
    if (drawer==='channels') {
      const field = $('dialQuery');
      return run(()=>{ field.focus(); field.value=k; field.dispatchEvent(new Event('input')); });
    }
    return run(()=>digits(k));
  }
  if (typed==='5' && k==='+') {
    return run(()=>{
      clearTimeout(digitTimer);
      typed = '';
      const target = channelByNumber('5+');
      if (target) tune(target.name);
    });
  }
  if (k===' ' && drawer && active.tagName==='BUTTON') return;
  const action = {arrowup:'next',arrowdown:'prev',arrowleft:'rewind',arrowright:'forward',
    m:'mute',f:'fullscreen','+':'volUp','=':'volUp','-':'volDown',' ':'toggle',enter:'toggle'}[k.toLowerCase()];
  if (action && (!e.repeat || action.startsWith('vol'))) run(()=>choose(action));
}
