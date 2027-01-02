import {icon} from './icons.js';
import {esc, pad} from './programmes.js';
import {dismissNotice, surface} from './ui.js';

const mp4Type = 'video/mp4; codecs="avc1.4d401f, mp4a.40.2"';
// Default fallback and explicit format overrides. The local endpoint only
// accepts a station ID and source index, never a caller-supplied URL.
export function liveFormat(video, {ffmpeg,live_format:mode='auto'}={}, native=true) {
  if ((mode==='hls' || mode==='auto') && native && (video.canPlayType('application/vnd.apple.mpegurl') ||
      video.canPlayType('application/x-mpegURL'))) return 'hls';
  if (!ffmpeg || mode==='hls') return '';
  if (mode!=='webm' && video.canPlayType(mp4Type)) return 'mp4';
  if (mode!=='mp4' && video.canPlayType('video/webm; codecs="vp8, opus"')) return 'webm';
  return '';
}

export const reception = {
  tuning:'正在连接', waiting:'正在缓冲', playing:'直播中', paused:'已暂停',
  failed:'信号暂不可用', offline:'电视 Wi-Fi 已关闭', portal:'前往央视频收看',
  unsupported:'当前浏览器不支持此直播格式', unlock:'按确认键继续播放'
};

export function sources(stations, ids) {
  return ids.map(id=>stations.find(s=>s.channel_id===id)).filter(Boolean);
}

// The connection belongs to the element. Moving it between the guide,
// full screen and standby must not restart either the fetch or the decoder.
const fragments = new WeakMap();
function accelerated(station) {
  const platform = station.platform;
  return platform?.live_format==='auto' && platform.fast_channels?.includes(station.channel_id)
    && window.MediaSource?.isTypeSupported(mp4Type);
}
function streamFragments(video, url) {
  const source = new MediaSource();
  const objectURL = URL.createObjectURL(source);
  const controller = new AbortController();
  const {signal} = controller;
  const fail = () => {
    if (signal.aborted) return;
    video.dataset.streamFailed = '1';
    video.dispatchEvent(new Event('error'));
    fragments.get(video)?.();
  };
  fragments.set(video,()=>{
    fragments.delete(video);
    controller.abort();
    URL.revokeObjectURL(objectURL);
  });
  source.addEventListener('sourceopen', async ()=>{
    try {
      const response = await fetch(url,{signal,cache:'no-store'});
      if (!response.ok) return fail();
      const reader = response.body.getReader();
      const buffer = source.addSourceBuffer(mp4Type);
      buffer.onerror = fail;
      const update = fn => new Promise(resolve=>{
        buffer.onupdateend = resolve;
        fn();
      });
      let started = false;
      while (!signal.aborted) {
        const {value,done} = await reader.read();
        if (done) return fail();
        await update(()=>buffer.appendBuffer(value));
        if (signal.aborted || !buffer.buffered.length) continue;
        const start = buffer.buffered.start(0);
        if (!started && start > .05 && !video.currentTime) video.currentTime = start;
        started = true;
        // WebKit may suspend a hidden, silent decoder. Keep a bounded live
        // window even when no playhead is advancing.
        const end = buffer.buffered.end(buffer.buffered.length-1);
        if (end-video.currentTime>32 && (document.hidden || video.paused)) video.currentTime = end-5;
        if (video.currentTime-start > 35) await update(()=>buffer.remove(0,video.currentTime-15));
      }
    } catch { fail(); }
  },{once:true});
  video.src = objectURL;
}

export function dropDecoder(node) {
  if (!node) return;
  fragments.get(node)?.();
  node.pause();
  node.removeAttribute('src');
  node.load();
  node.remove();
}

// A short trip back to the guide or home must not negotiate the same stream
// again. Keep one muted decoder, never a pool of tuned stations.
let held, expiry;
export function releaseBroadcast() {
  clearTimeout(expiry);
  dropDecoder(held);
  held = null;
}
export function holdBroadcast(player, switching=false) {
  const v = player?.video;
  if (!v || v.error || v.ended || v.dataset.streamFailed) return;
  if (switching && held?.readyState>=2 && v.readyState<2) return;
  releaseBroadcast();
  player.sound(true,0);
  held = player.detach();
  document.getElementById('standbyStream').append(held);
  expiry = setTimeout(releaseBroadcast,20000);
}
export function heldStation() {
  return held && !held.error && !held.ended && !held.dataset.streamFailed ? held.dataset.station : '';
}
export function resumeBroadcast(channel) {
  const v = held;
  if (!v) return;
  if (v.error || v.ended || v.dataset.streamFailed) {
    releaseBroadcast();
    return;
  }
  if (v.dataset.station!==channel?.channel_id) return;
  clearTimeout(expiry);
  held = null;
  return v;
}

export class BroadcastPlayer {
  constructor(host, report) {
    this.host = host;
    this.report = report;
  }
  // Transfer ownership when the user expands the guide's live preview.
  // The next player starts its own frame count and reports under a new key.
  detach() {
    clearTimeout(this.deadline);
    if (this.onVisibility) document.removeEventListener('visibilitychange',this.onVisibility);
    this.start = this.onVisibility = null;
    const old = this.video;
    if (old) {
      if (this.frame != null) old.cancelVideoFrameCallback?.(this.frame);
      old.onwaiting = old.onpause = old.onerror = old.onended = old.ontimeupdate = null;
    }
    this.frame = this.owner = null;
    this.video = null;
    this.key = '';
    return old;
  }
  close() {
    dropDecoder(this.detach());
  }
  sound(muted, volume) {
    this.muted = muted;
    this.volume = volume;
    if (this.video) {
      this.video.volume = volume/100;
      this.video.muted = muted;
    }
  }
  watch(station, key, {preview, index=0, reconnected=false, native=true, fast=true}={}) {
    this.close();
    this.key = key;
    if (preview) index = Number(preview.dataset.streamIndex);
    const v = preview || document.createElement('video');
    const format = preview?.dataset.streamFormat ||
      (fast && native && accelerated(station) ? 'fmp4' : liveFormat(v,station.platform,native));
    if (!format || !station.streams[index]) {
      this.report(key,'unsupported');
      return;
    }
    v.dataset.station = station.channel_id;
    v.dataset.streamIndex = String(index);
    v.dataset.streamFormat = format;
    const src = format==='hls' ? station.streams[index] :
      `/live/${encodeURIComponent(station.channel_id)}/${index}.${format}`;
    this.video = v;
    v.playsInline = true;
    v.setAttribute('aria-label',station.name);
    v.setAttribute('disablepictureinpicture','');
    this.sound(this.muted,this.volume);
    this.host.append(v);
    let previous = null, shown = false, status = '', last = 0, size = '';
    let initialFrame, presented, sampled = false, resumed = false;
    // The same HTMLVideoElement can return to this owner on a later tune.
    const owner = this.owner = Symbol();
    const alive = () => this.owner===owner;
    const send = signal => {
      if (!alive() || signal===status) return;
      status = signal;
      this.report(key,signal,v.videoWidth,v.videoHeight,presented);
    };
    const fail = () => {
      if (!alive()) return;
      if (format==='fmp4') {
        send(shown ? 'waiting' : 'tuning');
        return this.watch(station,key,{index,fast:false});
      }
      if (!shown && format==='hls' && v.error?.code===4 && liveFormat(v,station.platform,false)) {
        return this.watch(station,key,{index,native:false});
      }
      // After seeing a picture keep the same station, even for a random tune.
      if (shown && !reconnected) {
        send('waiting');
        return this.watch(station,key,{index,reconnected:true,native:format==='hls',fast:false});
      }
      if (index+1 < station.streams.length) return this.watch(station,key,{index:index+1,native:format==='hls'});
      this.close();
      this.report(key,'failed');
    };
    const arm = () => {
      clearTimeout(this.deadline);
      if (!document.hidden) this.deadline = setTimeout(fail, format==='fmp4' && !shown ? 8500 : 22000);
    };
    // A hidden WebKit window may stop receiving compositor callbacks.
    this.onVisibility = ()=>{
      if (!alive()) return;
      if (document.hidden) clearTimeout(this.deadline);
      else if (!v.paused) arm();
      else if (status!=='unlock') this.start?.();
    };
    document.addEventListener('visibilitychange',this.onVisibility);
    const progress = (time,frames)=>{
      if (!alive() || v.paused || v.readyState < 2 || !v.videoWidth || !Number.isFinite(time)) return;
      if (Number.isInteger(frames)) {
        initialFrame ??= frames;
        presented = frames - initialFrame;
      }
      if (previous===null || previous>time) previous = time;
      if (time-previous < .18) return;
      previous = time;
      // Require a moving *decoded* picture. A 200 response, a play promise,
      // loaded metadata or the first still frame alone is not reception.
      shown = true;
      resumed = false;
      if (performance.now()-last>900 || status!=='playing') {
        last = performance.now();
        arm();
        // One extra sample distinguishes continued playback from first paint.
        const quality = v.videoWidth+'x'+v.videoHeight;
        if (size!==quality || (!sampled && presented>=120)) status = '';
        size = quality;
        if (presented>=120) sampled = true;
        send('playing');
      }
    };
    if (v.requestVideoFrameCallback) {
      const sample = (_,info)=>{
        if (!alive()) return;
        progress(info.mediaTime,info.presentedFrames);
        if (alive()) this.frame = v.requestVideoFrameCallback(sample);
      };
      this.frame = v.requestVideoFrameCallback(sample);
    } else {
      v.ontimeupdate = ()=>progress(v.currentTime);
    }
    v.onwaiting = ()=>{ if (shown && !v.paused) send('waiting'); };
    v.onpause = ()=>{
      if (alive() && v.paused && !v.error && !v.ended) {
        clearTimeout(this.deadline);
        // Explicit TV pause detaches the element. A hidden window can
        // suspend it independently, without a remote command or a lock.
        if (document.hidden) return;
        if (!resumed && (v.muted || !v.volume)) {
          resumed = true;
          return this.start?.();
        }
        send('unlock');
      }
    };
    v.onerror = v.onended = fail;
    if (!preview) {
      if (format==='fmp4') streamFragments(v,src);
      else v.src = src;
    }
    this.start = () => {
      if (!alive()) return;
      arm();
      v.play().catch(err=>{
        if (!alive() || err.name==='AbortError') return;
        if (err.name==='NotAllowedError') {
          clearTimeout(this.deadline);
          send('unlock');
        } else fail();
      });
    };
    this.start();
  }
}

// A full-screen player is different from a muted channel preview. Only the
// former can report a signal to the television and update recent channels.
export function drawBroadcast(channel, signal, quality='') {
  const $ = id=>document.getElementById(id);
  $('nowType').textContent = pad(channel.number)+'　/　'+channel.provider;
  $('nowName').textContent = channel.name;
  $('signalBadge').textContent = signal==='playing' && channel.limited ? '信号已接通' : reception[signal];
  $('signalBadge').classList.toggle('onAir',signal==='playing');
  $('signalDetail').textContent = signal==='playing' && quality ?
    quality+(channel.limited?'　部分节目仅在电视端播出':'') : '';
  const notice = $('tunerNotice');
  const pending = signal==='tuning' || signal==='waiting';
  const actions = {
    portal:['portal','打开央视频','将打开央视频官方频道页，播放条件以平台为准。'],
    offline:['wifi','开启电视 Wi-Fi','连接网络后即可收看，电脑网络设置不受影响。'],
    failed:['goLive','重试','当前信号不可用，频道可能有地域或时段限制。'],
    unsupported:['channelList','选择频道',channel.platform?.ffmpeg ? '此浏览器缺少指定格式的解码支持，请换用新版浏览器或调整直播格式。' :
      '此浏览器不能直接播放 HLS。请配置本机 FFmpeg 后重启电视，或选择央视频与本地轮播。'],
    paused:['toggle','回到直播','继续时将收看当前正在播出的节目。'],
    unlock:['unlock','继续播放','']
  };
  if (signal==='playing') return dismissNotice(notice);
  surface(notice,true);
  notice.classList.toggle('pending',pending);
  notice.classList.toggle('buffering',signal==='waiting');
  if (pending) {
    notice.innerHTML = `<i class="spin"></i><span>${esc(channel.name)}　${reception[signal]}</span>`;
    return;
  }
  const [action,title,detail] = actions[signal];
  notice.innerHTML = `<div class="callSign">${esc(pad(channel.number))}</div>
    <h2>${esc(channel.name)}</h2><p>${esc(detail)}</p>
    <div class="actions"><button data-ui="${action}" class="basic primary">${esc(title)}</button>
    ${signal==='unsupported'?'':`<button data-ui="channelList" class="basic">${icon('list')}选台</button>`}
    <button data-ui="back" class="basic">返回</button></div>`;
}

export function visitProvider(station, bridge) {
  if (!station?.portal) return;
  const url = new URL(station.portal);
  if (url.origin!=='https://www.yangshipin.cn' || url.pathname!=='/tv/home') return;
  if (bridge) bridge.postMessage({yangshipin:url.searchParams.get('pid')});
  else window.open(url.href,'_blank','noopener,noreferrer');
}
