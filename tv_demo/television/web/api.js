// One device snapshot for every view. Only the local TV service creates state.
import {groupLibrary} from './series.js';
export let state, firstScreen;
export let series = {};
let metadataVersion = 0, libraryInfo;
export let stations = [], library = [], films = new Map(), pictureOptions, genreAliases = {}, platform = {};
let desktopWindow, readPlayhead;
let polling = false, reconnecting = false;
let commands = Promise.resolve();
const subscribers = new Map();

export function subscribe(event, listener) {
  if (!subscribers.has(event)) subscribers.set(event,new Set());
  const listeners = subscribers.get(event);
  listeners.add(listener);
  return () => listeners.delete(listener);
}
function publish(event, value) {
  subscribers.get(event)?.forEach(listener=>listener(value));
}

async function api(endpoint, body, keepalive = false) {
  const options = body === undefined ? {} : {
    method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body), keepalive
  };
  const res = await fetch('/api/' + endpoint, options);
  if (!res.ok && !res.headers.get('content-type')?.includes('application/json')) throw Error('电视服务暂时不可用');
  const data = await res.json();
  if (!res.ok) throw Error(data.error || '操作没有完成');
  return data;
}

// Remote input, focus and player reports are ordered. The assistant waits for
// earlier commands, but never holds this queue while the model is thinking.
function enqueue(task) {
  commands = commands.then(task).catch(error=>publish('error',error));
  return commands;
}

export const readModel = () => api('model');
export const readEvents = () => api('events');

export const openFolder = () => api('folder',{});
export const artworkStatus = body => api('artwork',body);
export const findCities = city => api('weather',{city});
export const savePosition = info => api('position',info,true);

export async function selectCity(id) {
  accept((await api('weather',{default:id})).state);
}

export async function askAgent(request, getFocus) {
  await commands;
  const data = await api('agent',{...request,focus:getFocus(),playhead:readPlayhead()});
  accept(data.state);
  return data;
}

export function remote(name, args = {}, notify = false) {
  return enqueue(async ()=>{
    const data = await api('remote', {name, args, playhead:readPlayhead()});
    const oldSerial = state?.playing.serial;
    accept(data.state);
    publish('remote',{name, reply:notify ? data.reply : '', changed:oldSerial!==state.playing.serial});
  });
}

export function configure(key, value) {
  return enqueue(async ()=>{
    state.profile = await api('profile',{[key]:value});
    publish('profile',state.profile);
  });
}

export const onPlayer = () => state?.page === 'player' && state?.power === 'ON';
export const broadcast = () => onPlayer() && state.playing.mode==='broadcast';
export const station = () => stations.find(ch=>ch.channel_id===state?.playing.station);
export const channelByNumber = n => [...stations,...state.guide].find(c=>c.number===n);

// Send only a visible catalogue id. Coalesce repeats from fast arrow-key moves,
// and serialize with remote actions so a late selection cannot replace a new page.
let queuedFocus = false;
export function requestFocus(getId) {
  if (queuedFocus) return;
  queuedFocus = true;
  enqueue(async ()=>{
    queuedFocus = false;
    if (onPlayer() || state?.power!=='ON') return;
    const id = getId(), rev = state.rev;
    if (id===state.focus) return;
    const result = await api('focus',{id,rev});
    if (result.ok && rev===state.rev) state.focus = result.focus;
  });
}

function scheduleChanged(next) {
  return next.guide.length!==state?.guide.length || next.guide.some((ch,i)=>
    ch.id!==state.guide[i].id || Math.abs(ch.start-state.guide[i].start)>.2);
}
function accept(next, refresh = false) {
  if (state && next.rev < state.rev && !reconnecting) return;
  const prev = state;
  const pageChanged = prev?.page !== next.page;
  const sourceChanged = prev?.playing.id !== next.playing.id ||
    (next.playing.mode==='live' && Math.abs(prev?.playing.start-next.playing.start)>.2) ||
    prev?.playing.serial !== next.playing.serial || prev?.channel !== next.channel;
  const favoritesChanged = JSON.stringify(prev?.favorites) !== JSON.stringify(next.favorites) ||
    JSON.stringify(prev?.saved_stations) !== JSON.stringify(next.saved_stations);
  const guideChanged = scheduleChanged(next);
  state = next;
  if (next.last_episodes && JSON.stringify(prev?.last_episodes)!==JSON.stringify(next.last_episodes)) {
    library = groupLibrary(films,series,next.last_episodes);
    publish('library',libraryInfo);
  }
  publish('state',{prev, next, pageChanged, sourceChanged, favoritesChanged, guideChanged, refresh});
}

// An old decoder can report a frame after a channel switch. Check its serial
// before sending, then again before applying the response.
export function reportSignal(body) {
  const current = () => body.serial===state.playing.serial &&
    (body.id===undefined || body.id===state.playing.id);
  return enqueue(async ()=>{
    if (!current() || (body.station && !broadcast())) return;
    const data = await api('signal',body);
    if (!data.ok || !current()) return;
    accept(data.state);
    if (data.receipt) publish('receipt',data);
  });
}

export async function reloadState() {
  accept(await api('state'),true);
}

function setLibrary(info) {
  libraryInfo = info;
  pictureOptions = info.picture;
  platform = info.platform || {};
  if (platform.managed_window && !desktopWindow && window.EventSource) {
    desktopWindow = new EventSource('/api/window');
  }
  stations = (info.stations || []).map(ch=>({...ch,platform}));
  series = info.series || {};
  metadataVersion = info.library_version || 0;
  genreAliases = info.genre_aliases || {};
  films = new Map(info.programmes.map(i=>[i.id,i]));
  library = groupLibrary(films,series,state?.last_episodes);
  publish('library',info);
}
export async function scanLibrary() {
  const info = await api('discover',{});
  const changed = info.library_version!==metadataVersion || info.programmes.length!==films.size;
  setLibrary(info);
  return {added:info.added,changed};
}

export async function refresh() {
  if (polling) return;
  polling = true;
  try {
    if (reconnecting || !state) {
      setLibrary(await api('library'));
      publish('connected');
    }
    const next = await api('state');
    const changed = next.library_size !== films.size || (next.library_version || 0)!==metadataVersion;
    if (changed) setLibrary(await api('library'));
    if (reconnecting || !state || changed || next.rev > state.rev || next.playing.id !== state.playing.id ||
        next.profile.strategy!==state.profile.strategy ||
        next.profile.observation!==state.profile.observation || next.profile.history!==state.profile.history ||
        scheduleChanged(next)) accept(next,reconnecting || !state);
    if (changed && !onPlayer()) publish('rediscovered');
    if (reconnecting) publish('reconnected');
    reconnecting = false;
  } catch (e) {
    if (!reconnecting) publish('error',e);
    reconnecting = true;
  } finally { polling = false; }
}

export function connect(playhead) {
  readPlayhead = playhead;
  firstScreen = refresh();
  window.addEventListener('pagehide',()=>{
    desktopWindow?.close();
    desktopWindow = undefined;
  });
  window.addEventListener('pageshow',e=>{ if (e.persisted) { reconnecting=true; refresh(); } });
}
