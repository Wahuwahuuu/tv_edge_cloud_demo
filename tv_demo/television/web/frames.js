import {timecode} from './programmes.js';

// A series can share one cover. Read a single frame from each visible local
// file, one decoder at a time. Never play the source or write a thumbnail.
export function watchFrames(root,films) {
  const queue = new Set();
  let cancel, stopped = false;
  const observer = new IntersectionObserver(entries=>{
    for (const entry of entries) {
      if (entry.isIntersecting) queue.add(entry.target);
      else queue.delete(entry.target);
    }
    next();
  });
  function next() {
    if (cancel || stopped || !queue.size) return;
    const [target] = queue;
    queue.delete(target);
    observer.unobserve(target);
    const item = films.get(target.dataset.frame);
    if (!target.isConnected || !item?.video) return next();
    const video = document.createElement('video');
    video.preload = 'metadata';
    video.muted = video.playsInline = true;
    const timeout = setTimeout(finish,4500);
    function finish() {
      clearTimeout(timeout);
      video.onloadedmetadata = video.onseeked = video.onerror = null;
      video.removeAttribute('src');
      video.load();
      cancel = null;
      next();
    }
    cancel = video.onerror = finish;
    video.onloadedmetadata = ()=>{
      if (!Number.isFinite(video.duration) || !video.duration) return finish();
      const time = target.closest('[data-episode]')?.querySelector('time');
      if (time && !time.textContent) time.textContent = timecode(video.duration);
      video.currentTime = Math.min(120,video.duration*.28);
    };
    video.onseeked = ()=>{
      if (target.isConnected && video.videoWidth && video.readyState>=2) {
        const canvas = document.createElement('canvas');
        canvas.width = 320;
        canvas.height = Math.round(canvas.width*video.videoHeight/video.videoWidth);
        canvas.getContext('2d').drawImage(video,0,0,canvas.width,canvas.height);
        target.prepend(canvas);
      }
      finish();
    };
    video.src = item.video;
  }
  root.querySelectorAll('[data-frame]').forEach(target=>observer.observe(target));
  return ()=>{
    stopped = true;
    observer.disconnect();
    cancel?.();
  };
}
