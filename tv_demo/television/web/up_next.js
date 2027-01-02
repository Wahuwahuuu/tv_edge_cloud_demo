// The playback clock drives both the count and its fill. Only the real ended
// event advances automatically, via the device's existing serial-checked path.
import {state, films, series, remote} from './api.js';
import {$, focusTile, surface, visible, reducedMotion} from './ui.js';
import {art, seasonTitle} from './programmes.js';
import {episodeName} from './series.js';
import {watchFrames} from './frames.js';

const box = $('upNext'), video = $('video'), fill = box.querySelector('i');
let stay = false, advancing = false, rewound = false, lastTime = 0;
let stopFrame, frame;
export function hideNext() {
  cancelAnimationFrame(frame);
  stopFrame?.();
  stopFrame = null;
  if (box.contains(document.activeElement)) $('playToggle').focus({preventScroll:true});
  box.querySelector('.handTarget')?.classList.remove('handTarget');
  surface(box,false);
}
export function resetNext() {
  hideNext();
  stay = advancing = rewound = false;
  lastTime = 0;
}

// Some local WebM containers have no finite header duration.
function duration() {
  return Number.isFinite(video.duration) ? video.duration : films.get(state?.playing.id)?.seconds;
}
function drawCount() {
  const left = Math.max(0,duration()-video.currentTime);
  const count = '下一集（'+Math.ceil(left)+'s）';
  if ($('nextCountdown').textContent!==count) $('nextCountdown').textContent = count;
  fill.style.transform = 'scaleX('+Math.max(0,1-left/10)+')';
  if (!reducedMotion.matches && !video.paused && !video.seeking && video.readyState>=3 && left>0) {
    frame = requestAnimationFrame(drawCount);
  }
}

export function syncNext() {
  const p = state?.playing;
  if (p?.mode!=='vod' || video.seeking || !duration()) return hideNext();
  const left = duration()-video.currentTime;
  if (left>10) rewound = false;
  else if (video.currentTime<lastTime-.2) rewound = true;
  lastTime = video.currentTime;
  if (left>10 || left<=0 || p.paused || video.paused || stay || rewound || advancing) return hideNext();
  const item = films.get(p.id);
  const ids = series[item?.show];
  const next = ids && films.get(ids[ids.indexOf(p.id)+1]);
  if (!next) return hideNext();
  if (!visible(box) || box.dataset.next!==next.id) {
    box.dataset.next = next.id;
    $('nextShow').textContent = next.series;
    $('nextEpisode').textContent = seasonTitle(next)+' · '+episodeName(next);
    const still = $('nextStill');
    still.innerHTML = next.cover || next.backdrop ? art(next,'still') : '';
    still.dataset.frame = next.id;
    surface(box,true);
    stopFrame?.();
    stopFrame = watchFrames(box,films);
  }
  cancelAnimationFrame(frame);
  drawCount();
}

export function nextAction(key) {
  if (!visible(box)) return;
  hideNext();
  if (key==='stay') {
    stay = true;
    return;
  }
  advancing = true;
  return remote('watch',{id:box.dataset.next,start_over:true}).finally(()=>{ advancing=false; });
}
export function finishEpisode() {
  hideNext();
  if (advancing) return;
  if (stay) return remote('pause');
  const {id,serial} = state.playing;
  return remote('ended',{id,serial});
}

export function nextKey(key) {
  if (!visible(box)) return false;
  if (!box.contains(document.activeElement) && key!=='ArrowUp') return false;
  if (key==='ArrowDown') focusTile($('playToggle'));
  else if (key.startsWith('Arrow')) focusTile(box.querySelector(key==='ArrowRight'?'[data-ui=stay]':'.primary'));
  else return false;
  return true;
}
