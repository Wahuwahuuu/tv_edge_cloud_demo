// SparkLabTV entry point. Route page transitions and shared controls here.
import {state, connect, refresh, subscribe, broadcast, onPlayer} from './api.js';
import {$, $$, now, screen, paint, message, problem, surface, visible} from './ui.js';
import {drawer, installDrawers, hasPanel, openPanel, backDrawer, showDrawer, closeDrawer} from './drawer.js';
import {leaveSidebar} from './navigation.js';
import {navigate, returnToBrowse, mountChannels, mountDetails, changePanel,
  updateBrowse, browseButton, tickBars} from './browse.js';
import {preparePlayer, renderPlayer, videoAction, resumeIfPaused, transport, playhead, wakeControls, tickPlayer} from './player.js';
import {assistant, processing, voice, dismissChoices, mountWeatherPanel, mountRecords,
  assistantButton, tickAssistant} from './assistant.js';
import {installRemote, mountRemote, cancelDigits, clearHandTarget, updateHand, handKey} from './remote.js';
import {settingsPanels, settingsButton, settingsActions, updateSettings} from './settings.js';
import {clock} from './programmes.js';
import {guideSection, stopPreview} from './guide.js';
import {updateTimer} from './timer.js';
import {pickerPanel} from './library_picker.js';

$$('[data-icon]').forEach(el => paint(el, el.dataset.icon));
installRemote(choose);
installDrawers({
  ...settingsPanels,
  detail:{title:'影片详情', mount:mountDetails},
  picker:pickerPanel,
  channels:{title:'选台', mount:mountChannels},
  weather:{title:trace=>trace?.info.forecast?'天气预报':'天气城市', mount:mountWeatherPanel},
  records:{title:'助手与操作记录', mount:mountRecords},
  remote:{title:'遥控器', mount:mountRemote},
},{
  prepare() { cancelDigits(); dismissChoices(); },
  changed(previous) {
    if (previous==='remote') clearHandTarget();
    changePanel();
    wakeControls();
  }
});

subscribe('error',problem);
// Keep the catalogue text visible until the actual wordmark arrives.
document.addEventListener('load',e=>{
  if (e.target.matches?.('.titleArt>img')) e.target.classList.add('ready');
},true);
document.addEventListener('error',e=>{
  if (e.target.matches?.('.titleArt>img')) e.target.remove();
},true);
subscribe('reconnected',()=>message('电视已重新连接'));
subscribe('state',change=>{
  const {pageChanged,next} = change;
  if (pageChanged || next.power!=='ON') { dismissChoices(); clearHandTarget(); }
  const preview = preparePlayer(change);
  screen.classList.toggle('offline', !next.wifi_enabled);
  screen.classList.toggle('asleep', next.power !== 'ON');
  surface($('sleep'),next.power!=='ON');
  if (next.power !== 'ON') {
    closeDrawer();
    stopPreview();
  }
  updateTimer(state);
  paint($('net'), next.wifi_enabled ? 'wifi' : 'disconnected');
  surface($('cinema'),onPlayer());
  updateBrowse(change);
  renderPlayer(change,preview);
  if (drawer==='remote') updateHand();
  else if (drawer) updateSettings();
});

function back() {
  if (cancelDigits()) return;
  if (drawer) return backDrawer();
  if (visible($('dock'))) return assistant(false);
  if (leaveSidebar()) return;
  if (onPlayer()) return returnToBrowse();
  if (state.page!=='home') navigate('home');
}
window.tvProviderClosed = destination=>{
  if (!broadcast() || state.playing.signal!=='portal') return;
  if (destination==='channels') showDrawer('channels');
  else if (destination==='assistant') assistant(true);
  else back();
};

function choose(key) {
  if (hasPanel(key)) return openPanel(key);
  if (Object.hasOwn(settingsActions,key)) return settingsActions[key]();
  switch (key) {
    case 'assistant': return assistant(true);
    case 'dismiss': return assistant(false);
    case 'voice': return voice();
    case 'rotations':
      guideSection('local');
      return navigate('guide');
    case 'close': return closeDrawer();
    case 'back': return back();
    case 'home': return navigate('home');
    default: return transport(key);
  }
}

document.addEventListener('click', e=>{
  if (!state || e.target.closest('[inert],.closing')) return;
  wakeControls();
  if (visible($('dock')) && !e.target.closest('#dock,#shade') && !processing) assistant(false);
  if (e.target === $('shade')) return closeDrawer();
  const action = videoAction(e.target);
  if (action) return choose(action);
  const el = e.target.closest('button');
  if (!el || el.disabled) return;
  // WebKit does not focus buttons on mouse clicks. Preserve the originating
  // card for Back even when the viewer switches to a remote mid-session.
  if (e.detail && el.closest('#browse') && el!==document.activeElement && !el.hasAttribute('data-scroll')) {
    el.focus({preventScroll:true});
  }
  const d = el.dataset;
  if (d.followWeather) return assistantButton(el);
  if (d.hand) return handKey(d.hand);
  if (d.minutes || d.pictureKey || d.profile) return settingsButton(el);
  if (d.resumeSerial) return resumeIfPaused(d.resumeSerial);
  if (d.ui) return choose(d.ui);
  return browseButton(el, e.detail);
});

function tick() {
  tickAssistant();
  $('clock').textContent = clock(now());
  updateTimer(state);
  tickPlayer();
  tickBars();
}
tick();
connect(playhead);
setInterval(()=>{ tick(); refresh(); },1000);
