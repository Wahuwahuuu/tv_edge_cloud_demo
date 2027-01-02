import {clock, timecode} from './programmes.js';
import {icon} from './icons.js';
import {surface} from './ui.js';

export function timerPanel() {
  return `<div class="timerBody">
    <div class="timerStatus">${icon('timer')}<b data-remaining></b><p data-endtime></p></div>
    <div class="durations">${[15,30,45,60,90,120].map(n=>
      `<button data-minutes="${n}">${n}<small> 分钟</small></button>`).join('')}</div>
    <form id="setTimer"><label>自定义 <input id="minutes" type="number" min="1" max="720" required step="1"
      inputmode="numeric" placeholder="1–720" aria-label="定时分钟数"> 分钟</label><button class="basic primary">设定</button></form>
    <button class="entry cancelTimer" data-ui="cancelTimer">${icon('close')}取消定时关机</button>
    <p class="fine">到点自动停止播放并关闭模拟电视。重新设定会替换上次的时间。手动关机、待机或退出电视服务会取消计时。</p>
  </div>`;
}

export function updateTimer(state) {
  if (!state) return;
  const active = state.sleep_at!=null && state.power==='ON';
  const remaining = active ? Math.max(0,Math.ceil(state.sleep_at-Date.now()/1000)) : 0;
  const end = active ? clock(state.sleep_at)+' 关机' : '';
  const label = timecode(remaining);
  document.querySelectorAll('.timerBadge').forEach(b=>{
    b.hidden = !active;
    if (active) {
      if (!b.firstChild) b.innerHTML = icon('timer')+'<span></span>';
      b.lastChild.textContent = label;
      b.setAttribute('aria-label','定时关机，剩余 '+label);
    }
  });
  document.querySelectorAll('[data-remaining]').forEach(v=>{ v.textContent = active ? label : '未设置'; });
  document.querySelectorAll('[data-endtime]').forEach(v=>{ v.textContent = end || '选择关机前的等待时间'; });
  document.querySelectorAll('.cancelTimer').forEach(b=>{ b.hidden=!active; });
  const warning = document.getElementById('countdown');
  const warn = active && remaining<=60;
  surface(warning,warn);
  if (warn) {
    const value = document.getElementById('timerWarning');
    const text = remaining ? remaining+' 秒后关机' : '正在关机';
    if (value.textContent!==text) value.textContent = text;
  }
}
