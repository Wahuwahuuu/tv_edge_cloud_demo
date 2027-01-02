// Keep media elements and decoder lifetime independent of page re-renders.
import {state, films, series, remote, onPlayer, station, broadcast, refresh, subscribe,
  savePosition, reportSignal, reloadState} from './api.js';
import {$, $$, screen, now, paint, bridge, message, problem, animate, dismissNotice, favoriteButton, surface, visible} from './ui.js';
import {drawer, closeDrawer, showDrawer} from './drawer.js';
import {activeFilm, tune, openDetails} from './browse.js';
import {finishEpisode, hideNext, nextAction, resetNext, syncNext} from './up_next.js';
import {episodeControls} from './series.js';
import {bar, clock, esc, genreLabel, timecode} from './programmes.js';
import {icon} from './icons.js';
import {BroadcastPlayer, drawBroadcast, holdBroadcast, releaseBroadcast, resumeBroadcast, visitProvider} from './broadcast.js';
import {stopPreview, takePreview} from './guide.js';

const video = $('video'), input = $('command');
let playbackRequest = 0, mutedByBrowser = false;
let dragging = false, idleTimer, meterTimer;

export function playhead() {
  if (state?.playing.mode !== 'vod' || video.readyState < 1 || !Number.isFinite(video.currentTime)) return;
  return {id:state.playing.id, serial:state.playing.serial, position:video.currentTime};
}
function saveProgress() {
  const info = playhead();
  if (info) savePosition(info).catch(() => {});
}

// Transfer the existing preview before the guide drops its DOM.
export function preparePlayer({prev,next,pageChanged,sourceChanged,refresh}) {
  const receiving = broadcast() && station()?.streams.length && !next.playing.paused;
  let preview;
  if (!next.wifi_enabled || next.power!=='ON' || (onPlayer() && !receiving)) {
    releaseBroadcast();
  } else if (!onPlayer() && prev?.playing.mode==='broadcast') {
    holdBroadcast(player);
  } else if (receiving && (pageChanged || sourceChanged || refresh)) {
    // Retrieve the requested decoder before parking the one we just left.
    preview = takePreview(station()) || resumeBroadcast(station());
    if (player.video && player.video.dataset.station!==next.playing.station) holdBroadcast(player,true);
  }
  if (prev?.playing.signal==='portal' && (sourceChanged || !next.wifi_enabled)) {
    bridge?.postMessage('closeProvider');
  }
  screen.dataset.picture = next.picture_mode;
  screen.dataset.fit = next.picture_fit;
  $('display').style.filter = next.brightness === 65 ? '' : 'brightness(' + (.35 + next.brightness/100) + ')';
  return preview;
}
function favoriteKey(id) {
  return series[films.get(id)?.show]?.[0] || id;
}
function updateEpisodeKeys() {
  const controls = episodeControls(state,films,series);
  const cinema = $('cinema');
  const picker = cinema.querySelector('.transport [data-ui=channelList]');
  picker.hidden = !controls && state.playing.mode!=='live' && !broadcast();
  picker.textContent = controls ? '选集' : '频道';
  const active = cinema.classList.contains('episodic');
  if (!controls && !active) return;
  cinema.classList.toggle('episodic',!!controls);
  for (const button of $$('.channelStep',cinema)) {
    const prev = button.dataset.ui==='prev';
    button.textContent = controls ? (prev?'上一集':'下一集') : (prev?'CH−':'CH+');
    button.setAttribute('aria-label',controls?button.textContent:prev?'上一台':'下一台');
    button.disabled = !!controls && !controls[button.dataset.ui];
  }
}

export function renderPlayer({prev,next,pageChanged,sourceChanged,refresh},preview) {
  syncSound();
  updateEpisodeKeys();
  if (pageChanged || prev?.playing.id!==next.playing.id || prev?.playing.mode!==next.playing.mode) {
    dragging = false;
    $('seek').parentElement.classList.remove('dragging');
    resetNext();
  } else if (onPlayer() && next.playing.paused!==prev?.playing.paused) {
    if (next.playing.paused) hideNext();
    if (!video.ended) cue(next.playing.paused?'pause':'play');
  }
  if (onPlayer()) {
    const net = broadcast();
    if (net && (sourceChanged || refresh || player.key!==state.playing.serial && state.playing.signal==='tuning')) {
      clearLocal();
      tuneNetwork(preview);
    }
    if (!net && (sourceChanged || refresh)) {
      clearNetwork();
      loadVideo();
    }
    paint($('playToggle'),state.playing.paused || suspended()?'play':'pause');
    const saved = net ? state.saved_stations.includes(state.playing.station) :
      state.favorites.includes(favoriteKey(state.playing.id));
    $('playerHeart').classList.toggle('saved',saved);
    if (!$('playerHeart').firstElementChild) paint($('playerHeart'),'heart');
    favoriteButton($('playerHeart'),saved);
    $('playerHeart').setAttribute('aria-label',saved ? '取消收藏' : '收藏');
  } else {
    clearLocal();
    clearNetwork();
  }
  if (pageChanged || sourceChanged || prev?.power!==next.power) wakeControls();
}
export function tickPlayer() {
  if (onPlayer() && state.playing.mode==='live' && state.playing.paused && now()-state.time>1) {
    $('goLive').hidden = false;
  }
}

subscribe('remote',({name,reply,changed})=>{
  if (['set_volume','set_brightness','mute'].includes(name)) meter(name);
  else if (reply) message(reply, '', false, 1900);
  if (changed) wakeControls();
});

let receptionStatus='';
const player = new BroadcastPlayer($('signalHost'), (serial,signal,width,height,frames)=>{
  if (!broadcast() || serial!==state.playing.serial) return;
  const channel = station();
  if (signal==='playing' && signal!==receptionStatus) wakeControls();
  receptionStatus = signal;
  drawBroadcast(channel,signal,width ? `${width} × ${height}` : '');
  reportSignal({serial,signal,width,height,frames,station:channel.channel_id});
});

let localReception = '', frameWatch = 0;
function localSignal(signal,frames) {
  if (!onPlayer() || broadcast() || state.playing.paused || signal===localReception) return;
  const {id,serial} = state.playing;
  const body = {id,serial,signal,frames,width:video.videoWidth,height:video.videoHeight};
  if (state.playing.mode==='vod' && video.readyState>=1 && !video.seeking && Number.isFinite(video.currentTime)) {
    body.position = video.currentTime;
  }
  if (signal==='playing' && (video.paused || !body.width || !body.height || video.seeking)) return;
  localReception = signal;
  reportSignal(body);
}

function confirmFrame() {
  if (!video.requestVideoFrameCallback || frameWatch || localReception==='playing') return;
  const token = playbackRequest;
  frameWatch = video.requestVideoFrameCallback((_,info)=>{
    frameWatch = 0;
    if (token===playbackRequest && info.presentedFrames>0) localSignal('playing',info.presentedFrames);
  });
}
function clearFrame() {
  if (frameWatch) video.cancelVideoFrameCallback(frameWatch);
  frameWatch = 0;
  localReception = '';
}
function clearLocal() {
  clearFrame();
  if (video.hasAttribute('src')) {
    ++playbackRequest;
    video.onloadedmetadata = null;
    video.pause();
    video.removeAttribute('src');
    video.removeAttribute('poster');
    video.load();
  }
  dismissNotice($('videoNotice'));
}
function clearNetwork() {
  if (player.video) player.close();
  screen.classList.remove('broadcasting');
  $('signalHost').hidden = true;
  dismissNotice($('tunerNotice'));
  video.hidden = false;
  $('playToggle').disabled = false;
  receptionStatus='';
}
function tuneNetwork(preview) {
  const p = state.playing;
  player.close();
  const ch = station();
  if (!ch) return videoNote('频道信息已变化，请重新选台');
  screen.classList.add('broadcasting');
  video.hidden = $('station').hidden = $('goLive').hidden = true;
  $('signalHost').hidden = false;
  $('playToggle').disabled = !ch.streams.length || !state.wifi_enabled;
  mutedByBrowser = false;
  player.sound(state.muted,state.volume);
  if (!ch.streams.length || !state.wifi_enabled || p.paused) {
    receptionStatus=p.signal;
    return drawBroadcast(ch,p.signal);
  }
  receptionStatus='tuning';
  drawBroadcast(ch,'tuning');
  if (preview?.readyState>=2 && !preview.paused) dismissNotice($('tunerNotice'));
  player.watch(ch,p.serial,{preview});
}

function syncSound() {
  player.sound(state.muted,state.volume);
  video.volume = state.volume / 100;
  video.muted = state.muted || mutedByBrowser;
  paint($('soundToggle'), (broadcast()?state.muted:video.muted) || !state.volume ? 'mute' : 'sound');
  $$('input[data-setting]').forEach(el => {
    if (document.activeElement !== el) el.value = state[el.dataset.setting];
    el.style.setProperty('--level',el.value+'%');
  });
}
function videoNote(text, action) {
  if (!text) return dismissNotice($('videoNotice'));
  surface($('videoNotice'),true);
  $('videoNotice').innerHTML = action ? `<button data-ui="${action}">${icon('play')}${esc(text)}</button>` : esc(text);
}

function loadVideo() {
  const token = ++playbackRequest;
  clearFrame();
  const p = state.playing, item = films.get(p.id);
  if (!item) {
    localSignal('failed');
    return videoNote('节目暂不可用');
  }
  const isLive = p.mode === 'live';
  const nextShow = isLive && films.get(p.next);
  $('nowType').textContent = isLive ? state.channel + '　·　本地轮播' + (nextShow && nextShow.id!==p.id ?
    '　/　下档 '+clock(p.start+item.seconds)+' '+nextShow.title : '') : genreLabel(item.genre);
  $('station').hidden = !isLive;
  $('station').textContent = isLive ? state.channel + (p.behind?'　时移':'　本地轮播') : '';
  $('nowName').textContent = item.title;
  $('goLive').hidden = !isLive || !p.behind;
  videoNote('');
  const receivedAt = state.time;
  const start = async () => {
    if (token !== playbackRequest) return;
    const pos = p.position + (p.paused ? 0 : Math.max(0, now() - receivedAt));
    if (Math.abs(video.currentTime - pos) > .22) video.currentTime = Math.min(pos, Math.max(0, video.duration-.05));
    if (p.paused) {
      video.pause();
      renderPosition();
      return;
    }
    try {
      await video.play();
      if (token===playbackRequest) confirmFrame();
    } catch (e) {
      if (token !== playbackRequest || e.name === 'AbortError') return;
      if (e.name === 'NotAllowedError') {
        mutedByBrowser = true;
        syncSound();
        try {
          await video.play();
          videoNote('点击开启声音', 'unlock');
        } catch {
          if (token!==playbackRequest) return;
          localSignal('unlock');
          videoNote('点击开始播放', 'unlock');
        }
      } else {
        localSignal('failed');
        videoNote('视频无法播放，请检查媒体格式');
      }
    }
  };
  if (video.getAttribute('src') !== item.video) {
    positionSlider(p.position,item.seconds || 1);
    $('elapsed').textContent = timecode(p.position);
    $('total').textContent = item.seconds ? timecode(item.seconds) : '--:--';
    video.poster = item.cover || '';
    video.src = item.video;
    video.load();
  }
  if (video.readyState >= 1) start();
  else video.onloadedmetadata = start;
}

video.onerror = () => {
  if (!video.hasAttribute('src') || !video.error) return;
  localSignal('failed');
  videoNote('节目文件无法打开，请切换节目');
};
video.onwaiting = () => {
  if (!video.paused && !video.error && localReception==='playing') localSignal('waiting');
};
// WebViews can suspend media independently of the simulated TV (for instance
// when its window is minimised). Do not report playing over a frozen frame.
function suspended() {
  return onPlayer() && !broadcast() && !state.playing.paused && video.paused && !video.ended &&
    !video.error && video.readyState>=1;
}
video.onseeking = hideNext;
video.onpause = () => {
  hideNext();
  if (suspended()) {
    localSignal('unlock');
    paint($('playToggle'),'play');
    videoNote('继续观看','unlock');
  }
};
video.onplaying = () => {
  syncNext();
  if (onPlayer() && !broadcast() && !state.playing.paused) {
    confirmFrame();
    paint($('playToggle'),'pause');
    if (!mutedByBrowser) videoNote('');
  }
};
document.addEventListener('visibilitychange', async () => {
  if (document.hidden) return;
  await refresh();
  if (broadcast() && player.video?.paused && !state.playing.paused) player.start?.();
  if (suspended()) {
    if (state.playing.mode==='live') loadVideo();
    else video.play().catch(()=>videoNote('继续观看','unlock'));
  }
});
video.onended = async () => {
  if (!onPlayer()) return;
  if (state.playing.mode === 'live') {
    // A broadcast boundary may precede the rounded container length by a fraction.
    const serial = state.playing.serial;
    setTimeout(async () => {
      if (state.playing.serial === serial && video.ended) {
        try { await reloadState(); } catch (e) { problem(e); }
      }
    }, 250);
  } else if (state.playing.mode === 'vod') finishEpisode();
};

function positionSlider(position, duration) {
  const seek = $('seek');
  seek.max = duration;
  seek.value = position;
  seek.parentElement.style.setProperty('--played',seek.value/seek.max);
}
function renderPosition() {
  if (!onPlayer() || broadcast() || dragging) return;
  const len = Number.isFinite(video.duration) ? video.duration : films.get(state.playing.id)?.seconds;
  if (!len || !Number.isFinite(len)) return;
  const t = video.currentTime;
  positionSlider(t,len);
  $('elapsed').textContent = timecode(t);
  $('total').textContent = timecode(len);
}
video.ontimeupdate = () => {
  renderPosition();
  if (!dragging) syncNext();
  if (video.readyState>=2 && !video.paused && localReception!=='playing') {
    if (video.requestVideoFrameCallback) confirmFrame();
    else if (video.currentTime>0) localSignal('playing');
  }
};
const seek = $('seek');
function showTime(position) {
  const bubble = $('seekTime');
  bubble.textContent = timecode(position);
  bubble.style.left = 100*position/seek.max+'%';
}
seek.onpointermove = event=>{
  if (dragging) return;
  const rect = seek.getBoundingClientRect();
  showTime(Math.min(1,Math.max(0,(event.clientX-rect.left)/rect.width))*seek.max);
};
seek.oninput = ()=>{
  dragging = true;
  hideNext();
  seek.parentElement.classList.add('dragging');
  seek.parentElement.style.setProperty('--played',seek.value/seek.max);
  showTime(+seek.value);
  $('elapsed').textContent = timecode(+seek.value);
  wakeControls();
};
seek.onchange = ()=>{
  dragging = false;
  seek.parentElement.classList.remove('dragging');
  remote('seek', {position:Math.floor(+seek.value)});
};
seek.onpointercancel = ()=>{
  dragging = false;
  seek.parentElement.classList.remove('dragging');
  renderPosition();
};

function cue(name) {
  const node = $('transportCue');
  paint(node,name);
  node.getAnimations().forEach(animation=>animation.cancel());
  animate(node,[{opacity:0,transform:'scale(.85)'},{opacity:1,transform:'scale(1)',offset:.26},
    {opacity:0,transform:'scale(1.08)'}],380);
  if (name==='forward' || name==='rewind') {
    animate(document.querySelector(`.transport [data-ui="${name}"] .icon`),
      [{transform:'scale(.78)'},{transform:'scale(1.12)',offset:.6},{transform:'none'}],150);
  }
}

export function wakeControls() {
  screen.classList.remove('idle');
  clearTimeout(idleTimer);
  if (!onPlayer() || state.playing.paused || visible($('dock')) || drawer || $('talk').matches('.busy,.recording') || document.activeElement===input) return;
  idleTimer = setTimeout(() => {
    if (!dragging && !drawer && onPlayer() && !state.playing.paused && document.activeElement !== input) {
      if ($('playerUI').contains(document.activeElement)) document.activeElement.blur();
      screen.classList.add('idle');
    }
  }, 4200);
}
export function meter(name) {
  clearTimeout(meterTimer);
  const light = name === 'set_brightness', value = light ? state.brightness : state.volume;
  const key = light ? 'sun' : (state.muted || !value ? 'mute' : 'sound');
  const label = key==='mute' && state.muted ? '静音' : String(value);
  $('meter').innerHTML = icon(key) + bar(value) + label;
  surface($('meter'),true);
  meterTimer = setTimeout(()=>surface($('meter'),false),1650);
}

async function fullscreen() {
  if (bridge) return bridge.postMessage('fullscreen');
  try {
    if (document.fullscreenElement) await document.exitFullscreen();
    else await document.documentElement.requestFullscreen();
  } catch { message('可以在应用窗口的左上角进入全屏'); }
}
function unlock() {
  mutedByBrowser = false;
  syncSound();
  videoNote('');
  if (broadcast()) return player.start?.();
  if (suspended() && state.playing.mode==='live') return loadVideo();
  if (onPlayer() && !state.playing.paused) video.play().catch(()=>videoNote('点击开始播放','unlock'));
}

export function transport(key) {
  const item = activeFilm();
  switch (key) {
    case 'portal':
      if (broadcast() && state.wifi_enabled) return visitProvider(station(),bridge);
      break;
    case 'favorite':
      if (broadcast()) return remote('favorite',{enabled:!state.saved_stations.includes(state.playing.station)},true);
      if (item) return remote('favorite',{id:item.id,enabled:!state.favorites.includes(favoriteKey(item.id))},true);
      break;
    case 'fullscreen': return fullscreen();
    case 'channelList':
      return episodeControls(state,films,series) ? openDetails() : showDrawer('channels');
    case 'next': case 'prev':
      if (episodeControls(state,films,series)) return remote('watch',{step:key==='next'?1:-1});
      closeDrawer();
      return remote('step_channel',{step:key==='next'?1:-1}, true);
    case 'goLive': return tune(state.channel);
    case 'playNext': case 'stay': return nextAction(key);
    case 'forward': case 'rewind':
      if (onPlayer() && !broadcast()) {
        hideNext();
        cue(key);
      }
      return remote('skip',{seconds:key==='forward'?10:-10});
    case 'toggle':
      if (broadcast() && receptionStatus==='unlock') return unlock();
      if (broadcast() && ['failed','unsupported'].includes(receptionStatus)) return tune(state.channel);
      if (suspended()) return unlock();
      if (onPlayer() && video.ended && !broadcast()) {
        resetNext();
        return remote('restart');
      }
      if (onPlayer()) return remote(state.playing.paused?'resume':'pause');
      if (item) { closeDrawer(); return remote('watch',{id:item.id}); }
      break;
    case 'volUp': case 'volDown':
      if (mutedByBrowser) unlock();
      return remote('set_volume',{delta:key==='volUp'?2:-2});
    case 'mute':
      if (mutedByBrowser) {
        unlock();
        if (!state.muted) return;
      }
      return remote('mute',{enabled:!state.muted});
    case 'unlock': return unlock();
  }
}

export function resumeIfPaused(serial) {
  if (Number(serial)===state.playing.serial && state.playing.paused) return remote('resume',{},true);
  message('播放状态已改变，请重新选择');
}

export function videoAction(target) {
  if (screen.dataset.justWoke) return;
  if (target===player.video) return 'channels';
  if (target===video) return 'toggle';
}

document.addEventListener('input', e=>{
  const k = e.target.dataset.setting;
  if (!k) return;
  const value = +e.target.value;
  e.target.style.setProperty('--level',value+'%');
  if (k==='volume') { video.volume = value/100; player.sound(state.muted,value); }
  if (k==='brightness') $('display').style.filter = 'brightness(' + (.35 + value/100) + ')';
  $$('[data-value]').filter(x=>x.dataset.value===k).forEach(x=>{ x.textContent = value; });
  wakeControls();
});
document.addEventListener('change', e=>{
  const k = e.target.dataset.setting;
  if (!k) return;
  if (k==='volume' && mutedByBrowser) unlock();
  remote('set_' + k, {level:+e.target.value});
});
document.addEventListener('pointermove', e=>{ if (e.pointerType!=='touch' && onPlayer()) wakeControls(); });
document.addEventListener('pointerdown', e=>{
  if (e.pointerType==='touch' && screen.classList.contains('idle')) {
    screen.dataset.justWoke = '1';
    setTimeout(()=>{ delete screen.dataset.justWoke; },400);
  }
  wakeControls();
});
$('shade').addEventListener('wheel', wakeControls, {passive:true});

setInterval(saveProgress, 4500);
window.addEventListener('pagehide',saveProgress);
window.addEventListener('pagehide',()=>{
  stopPreview();
  releaseBroadcast();
  player.close();
});
