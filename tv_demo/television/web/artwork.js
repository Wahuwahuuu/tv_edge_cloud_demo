// This drawer is the only place that can opt this local profile into lookups.
import {artworkStatus} from './api.js';
import {drawer} from './drawer.js';
import {icon} from './icons.js';
import {esc} from './programmes.js';
import {$} from './ui.js';

export function artworkPanel() {
  return `<section id="artworkPanel" class="settingGroup">
    <h3>海报、剧照与片名图</h3>
    <button class="entry" role="switch" id="artworkToggle" aria-checked="false" disabled>
      ${icon('globe')}自动联网配图<span class="switch" aria-hidden="true"></span></button>
    <p class="fine">只为缺图的自用影片查找图片。向 Cinemeta、Wikidata 查询片名和类型，按年份核对版本，从 MetaHub 获取图片。视频、路径和观看记录留在本机。</p>
    <p class="fine" id="artworkStatus" role="status"></p>
    <button class="entry" id="artworkRetry" hidden>${icon('search')}重试缺失图片</button>
    <div id="artworkChoices"></div>
  </section>`;
}

function summary(info) {
  if (!info.enabled) return '联网配图已关闭，仍会显示本机已有图片。';
  if (!info.online) return '电视联网后继续配图。';
  const lines = [];
  if (info.current) lines.push('正在为《'+info.current+'》配图');
  else if (info.pending) lines.push(info.pending+' 部等待配图');
  if (info.cached) lines.push(info.cached+' 部已配图');
  if (info.partial) lines.push(info.partial+' 部图片不全');
  if (info.failed) lines.push(info.failed+' 部暂时无法配图，稍后自动重试');
  if (info.unmatched) lines.push(info.unmatched+' 部未找到，可在片名后加年份');
  if (info.choices.length) lines.push(info.choices.length+' 部需要选择版本');
  return lines.join(' · ') || '已有图片优先，新片加入时自动补图。';
}

export function mountArtwork() {
  const panel = $('artworkPanel');
  if (!panel) return;
  const toggle = $('artworkToggle'), note = $('artworkStatus');
  const retry = $('artworkRetry'), choices = $('artworkChoices');
  const active = () => drawer==='import' && panel.isConnected;
  let timer, seq = 0, lastOptions;
  async function update(body) {
    if (!active()) return;
    clearTimeout(timer);
    const request = ++seq;
    try {
      const info = await artworkStatus(body);
      if (request!==seq || !active()) return;
      toggle.disabled = false;
      toggle.setAttribute('aria-checked', String(info.enabled));
      const text = summary(info);
      if (note.textContent!==text) note.textContent = text;
      retry.hidden = !info.online || !(info.failed || info.partial || info.unmatched);
      const options = JSON.stringify(info.choices);
      if (options!==lastOptions) {
        lastOptions = options;
        const focused = choices.contains(document.activeElement);
        choices.innerHTML = info.choices.map(group=>
          `<h3>《${esc(group.title)}》是哪一版？</h3>`+group.items.map(item=>
            `<button class="entry" data-match="${esc(group.key)}" data-version="${esc(item.id)}">
              ${esc(item.name)}<small>${esc(item.year || '年份未知')}</small></button>`).join('')
        ).join('');
        if (focused) (choices.querySelector('button') || toggle).focus();
      }
    } catch (error) {
      if (request===seq && active()) note.textContent = error.message;
    } finally {
      if (request===seq && active()) timer = setTimeout(()=>update(),2000);
    }
  }
  panel.onclick = e=>{
    const button = e.target.closest('button');
    if (!button) return;
    e.stopPropagation();
    if (button===toggle) update({enabled:toggle.getAttribute('aria-checked')!=='true'});
    else if (button===retry) update({retry:true});
    else if (button.dataset.match) update({key:button.dataset.match,id:button.dataset.version});
  };
  update();
}
