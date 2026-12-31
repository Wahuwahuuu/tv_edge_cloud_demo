import {icon} from './icons.js';
import {esc, pad} from './programmes.js';

// Native HLS only. One decoder per view. Neither the TV service nor the
// language model downloads, relays or rewrites the broadcaster's media.
export const reception = {
  tuning:'正在连接', waiting:'正在缓冲', playing:'直播中', paused:'已暂停',
  failed:'信号暂不可用', offline:'电视 Wi-Fi 已关闭', portal:'前往央视频收看',
  unsupported:'当前浏览器不支持此直播格式', unlock:'按确认键继续播放'
};

export function sources(stations, ids) {
  return ids.map(id=>stations.find(s=>s.channel_id===id)).filter(Boolean);
}

export function dropDecoder(node) {
  if (!node) return;
  node.pause();
  node.removeAttribute('src');
  node.load();
  node.remove();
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
  watch(station, key, {preview, index=0, reconnected=false}={}) {
    this.close();
    this.key = key;
    if (preview) index = station.streams.indexOf(preview.src);
    const src = station.streams[index];
    const v = preview || document.createElement('video');
    if (!v.canPlayType('application/vnd.apple.mpegurl') && !v.canPlayType('application/x-mpegURL')) {
      this.report(key,'unsupported');
      return;
    }
    this.video = v;
    v.playsInline = true;
    v.setAttribute('aria-label',station.name);
    v.setAttribute('disablepictureinpicture','');
    this.sound(this.muted,this.volume);
    this.host.append(v);
    let previous = null, shown = false, status = '', last = 0, size = '';
    let initialFrame, presented, sampled = false;
    const alive = () => this.video===v;
    const send = signal => {
      if (!alive() || signal===status) return;
      status = signal;
      this.report(key,signal,v.videoWidth,v.videoHeight,presented);
    };
    const fail = () => {
      if (!alive()) return;
      // After seeing a picture keep the same station, even for a random tune.
      if (shown && !reconnected) {
        send('waiting');
        return this.watch(station,key,{index,reconnected:true});
      }
      if (index+1 < station.streams.length) return this.watch(station,key,{index:index+1});
      this.close();
      this.report(key,'failed');
    };
    const arm = () => {
      clearTimeout(this.deadline);
      if (!document.hidden) this.deadline = setTimeout(fail, 22000);
    };
    // A hidden WebKit window may stop receiving compositor callbacks.
    this.onVisibility = ()=>{
      if (!alive()) return;
      if (document.hidden) clearTimeout(this.deadline);
      else if (!v.paused) arm();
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
        v.requestVideoFrameCallback(sample);
      };
      v.requestVideoFrameCallback(sample);
    } else {
      v.ontimeupdate = ()=>progress(v.currentTime);
    }
    v.onwaiting = ()=>{ if (shown && !v.paused) send('waiting'); };
    v.onpause = ()=>{
      if (alive() && v.paused && !v.error && !v.ended) {
        clearTimeout(this.deadline);
        send('unlock');
      }
    };
    v.onerror = v.onended = fail;
    if (!preview) v.src = src;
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
    unsupported:['channelList','选择频道','请使用 SparkLabTV 桌面版或 Safari 收看网络直播。'],
    paused:['toggle','回到直播','继续时将收看当前正在播出的节目。'],
    unlock:['unlock','继续播放','']
  };
  notice.hidden = signal==='playing';
  notice.classList.toggle('pending',pending);
  notice.classList.toggle('buffering',signal==='waiting');
  if (notice.hidden) {
    notice.replaceChildren();
    return;
  }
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
