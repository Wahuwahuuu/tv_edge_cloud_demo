// TV settings and developer-only controls are separate panels.
import {openFolder, state, pictureOptions, platform, stations, library, configure, remote, subscribe} from './api.js';
import {$, $$, btn, message} from './ui.js';
import {closeDrawer} from './drawer.js';
import {modelName, refreshScope} from './assistant.js';
import {discover} from './browse.js';
import {esc} from './programmes.js';
import {icon} from './icons.js';
import {liveFormat} from './broadcast.js';
import {timerPanel, updateTimer} from './timer.js';
import {artworkPanel, mountArtwork} from './artwork.js';

export function updateSettings() {
  $$('[data-profile]').forEach(el=>{
    el.setAttribute('aria-pressed',String(state.profile[el.dataset.profile]===el.value));
  });
  $$('[data-picture-key]').forEach(el=>{
    el.setAttribute('aria-pressed',String(state[el.dataset.pictureKey]===el.value));
  });
  $$('[data-value]').forEach(b=>{ b.textContent = state[b.dataset.value]; });
  $$('[data-switch]').forEach(el=>{
    el.setAttribute('aria-checked', String(state[el.dataset.switch]));
  });
}
subscribe('profile',updateSettings);

function setting(key, title, image) {
  return `<label class="setting">${icon(image)}${title}<input data-setting="${key}" aria-label="${title}" type="range" min="0" max="100" value="${state[key]}" style="--level:${state[key]}%"><b data-value="${key}">${state[key]}</b></label>`;
}
function pictureSetting(key,title) {
  return `<section class="settingGroup"><h3>${title}</h3>
    <div role="group" aria-label="${title}">${pictureOptions[key].map(value=>
      `<button class="entry" data-picture-key="${key}" value="${esc(value)}">${esc(value)}${icon('check')}</button>`).join('')}</div></section>`;
}
function picture() {
  return pictureSetting('picture_mode','画面模式') + pictureSetting('picture_fit','播放比例');
}
function inputSetting(key,title,labels) {
  return `<section class="experiment"><h3>${title}</h3>
    <div role="group" aria-label="${title}">${Object.entries(labels).map(([value,label])=>
      `<button data-profile="${key}" value="${value}">${label}</button>`).join('')}</div></section>`;
}
function menuLink(key,label,glyph,value='') {
  return `<button class="entry menuLink" data-ui="${key}">${icon(glyph)}${label}
    <small>${value}</small>${icon('right')}</button>`;
}
function switchRow(key,label,glyph,field) {
  return `<button class="entry" data-ui="${key}" role="switch" data-switch="${field}">
    ${icon(glyph)}${label}<span class="switch" aria-hidden="true"></span></button>`;
}
function developer() {
  return `<div class="devModel">${icon('ai')}<b id="devStatus"></b></div>` +
    menuLink('records','操作记录','list') +
    `<section class="experiment"><h3>助手入口</h3><div role="group" aria-label="助手入口">
      <button data-scope="auto">控屏与问答</button><button data-scope="tv">仅控屏</button>
    </div><p class="fine">仅控屏跳过问答分类，沿用原始电视指令入口，便于复测。</p></section>` +
    inputSetting('observation','控屏时提供的电视状态',{legacy:'基础',compact:'精简',full:'完整'}) +
    inputSetting('history','对话上下文',{clarify:'仅追问',user:'上句原话',none:'不带上文'}) +
    `<details class="notes"><summary>选项说明</summary>
      <p>基础状态只含页面、暂停和静音状态。精简状态加入焦点和在播节目，完整状态还包含音量、画面、进度和定时。</p>
      <p>「仅追问」在助手追问后带入上轮对话。「上句原话」只带入上一条用户指令。「不带上文」每次单独处理。</p>
      <p>上文只取相邻的电视指令。使用遥控器或转入问答后，下一条指令不带上文。</p>
    </details>`;
}
function settings() {
  return `<section class="settingGroup"><h3>声音与画面</h3>
      ${setting('volume','音量','sound')}
      ${setting('brightness','亮度','sun')}
      ${switchRow('mute','静音','mute','muted')}
      ${menuLink('picture','画面设置','tv','<span data-value="picture_mode"></span> · <span data-value="picture_fit"></span>')}
    </section>
    <section class="settingGroup"><h3>设备与内容</h3>
      ${switchRow('wifi','电视 Wi-Fi','wifi','wifi_enabled')}
      ${menuLink('weather','天气城市','weather',esc(state.weather_city?.name || '未设置'))}
      ${menuLink('remote','遥控器','remote')}
      ${menuLink('import','添加本地影片','plus')}
      ${menuLink('credits','关于与节目来源','info')}
    </section>
    <section class="settingGroup"><h3>电源</h3>
      ${menuLink('timer','定时关机','timer','<span data-remaining></span>')}
      ${btn('standby','待机','moon')}${btn('off','关机','power')}
    </section>
    <div class="labLink">${menuLink('developer','开发者模式','code')}</div>`;
}
function addMedia() {
  const intro = platform.personal_import ?
    '把视频放进自用目录。你的影片会排在内置影片前面。' : '把视频放进当前片库目录。';
  return '<h3>本地影片</h3><p class="fine">'+intro+'</p>' +
    '<p class="fine">可以放入单部影片，或按「分类 / 剧名 / 季 / 视频」整理整部剧。只有一季时可省略季目录。推荐使用 H.264 编码的 MP4。</p>' +
    btn('folder', platform.os==='windows' ? '在文件资源管理器中打开片库' :
      platform.os==='macos' ? '在访达中打开片库' : '打开本机片库文件夹','tv') +
    '<p class="fine">'+(platform.artwork ? '新片复制完成后会自动出现，也可以立即查找。' : '复制完成后，点下方按钮即可选片，无需重启电视。')+'</p>' +
    btn('discover','查找新增影片','search') + (platform.artwork ? artworkPanel() : '');
}

function credits() {
  const os = {macos:'macOS',windows:'Windows',linux:'Linux'}[platform.os] || '本机';
  const format = liveFormat($('video'),platform);
  const decoder = {hls:'原生 HLS',mp4:'本机 FFmpeg · MP4',webm:'本机 FFmpeg · WebM'}[format];
  return `<h3>SparkLabTV · ${os}</h3><p class="fine">${decoder?'直播播放方式为 '+decoder+'。':'当前窗口不支持 HLS，请检查本机 FFmpeg 和浏览器。'}可用性受网络、地区和节目版权影响。标有 ↗ 的频道由央视频官方页面提供。本地轮播只使用片库素材。</p>
    <p class="fine">文字指令交给这台电脑上的 ${esc(modelName)}。播放进度和收藏保存在本机。</p>
    ${platform.artwork?'<p class="fine">自用片库可选联网配图。片名和版本由 Cinemeta 与 Wikidata 核对，图片来自 MetaHub，版权归各自权利人。</p>':''}
    <p class="fine">天气预报由 Open-Meteo 提供，城市数据来自 GeoNames，采用 CC BY 4.0 许可。预报及当前天气均为气象模型数据。open-meteo.com</p>
    <div class="divider"></div><h3>网络频道</h3>
    ${stations.filter(ch=>ch.streams.length).map(ch=>`<p class="fine">${esc(ch.name)}　·　${esc(ch.provider)}</p>`).join('')}
    <div class="divider"></div><h3>影片与音乐</h3>` +
    [...new Set(library.map(i=>i.credit))].map(c=>`<p class="fine">${esc(c)}</p>`).join('') +
    `<p class="fine">开放电影保留原片及片尾署名，转码并截取封面。CC BY 2.5、3.0、4.0 和 CC BY-SA 3.0 详见 creativecommons.org/licenses/。实拍选辑选用 Mixkit 免费许可素材，重新剪辑配乐。月球影像来自 svs.gsfc.nasa.gov/3874/。</p>`;
}

function schedule(minutes) {
  closeDrawer();
  return remote('set_sleep_timer', {minutes}, true);
}

function panel(title,render,onMount) {
  return {
    title,
    mount(content) {
      content.innerHTML = render();
      updateTimer(state);
      updateSettings();
      onMount?.();
    }
  };
}

export const settingsPanels = {
  settings:panel('电视设置',settings),
  picture:panel('画面设置',picture),
  developer:panel('开发者模式',developer,refreshScope),
  credits:panel('关于 SparkLabTV',credits),
  import:panel('添加影片',addMedia,mountArtwork),
  timer:panel('定时关机',timerPanel,()=>{
    $('setTimer').onsubmit = e=>{ e.preventDefault(); schedule(+$('minutes').value); };
  }),
};

export function settingsButton(el) {
  const d = el.dataset;
  if (d.minutes) return schedule(+d.minutes);
  if (d.pictureKey) return remote('set_picture',{[d.pictureKey]:el.value});
  if (d.profile) return configure(d.profile,el.value);
}

function power(action) {
  closeDrawer();
  return remote('power_control',{action});
}

export const settingsActions = {
  cancelTimer() {
    closeDrawer();
    return remote('cancel_sleep_timer',{},true);
  },
  folder:()=>openFolder().catch(e=>message(e.message,'片库',true,7500)),
  discover,
  wifi:()=>remote('toggle_wifi',{enabled:!state.wifi_enabled},true),
  off:()=>power('off'),
  standby:()=>power('standby'),
  wake:()=>power('on'),
};
