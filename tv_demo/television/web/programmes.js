import {icon} from './icons.js';

export const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
export const pad = n => String(n).padStart(2, '0');
export const genreLabel = genre => genre === '纪实' ? '纪录片' : genre === '动画' ? '动画片' : genre;
export function clock(epoch) {
  const date = new Date(epoch * 1000);
  return pad(date.getHours()) + ':' + pad(date.getMinutes());
}
export function timecode(t) {
  const s = Math.floor(Math.max(0, t || 0));
  return (s >= 3600 ? Math.floor(s/3600) + ':' : '') + pad(Math.floor(s/60)%60) + ':' + pad(s%60);
}
function duration(seconds) {
  const s = Math.floor(seconds);
  return s ? (s >= 60 ? Math.floor(s/60) + ' 分 ' : '') + (s%60 ? s%60 + ' 秒' : '') : '';
}

export function art(item) {
  return item.cover ? `<img loading="lazy" src="${esc(item.cover)}" alt="" draggable="false">` :
    `<video src="${esc(item.video)}#t=0.1" aria-hidden="true" preload="metadata" muted playsinline></video>`;
}
export function bar(value) {
  return `<span class="bar"><i style="width:${Math.max(0, Math.min(100,value))}%"></i></span>`;
}
export function airBar(ch, item) {
  return `<span class="bar"><i data-air="${ch.start}" data-len="${item.seconds}"></i></span>`;
}
export function filmCard(item, resume) {
  const progress = resume[item.id];
  const caption = progress ? '已看 ' + timecode(progress) : genreLabel(item.genre);
  const length = item.seconds > 0 ? `<span class="timeTag">${timecode(item.seconds)}</span>` : '';
  return `<div class="cardFrame">
    <button class="tile" data-film="${esc(item.id)}" aria-label="播放${esc(item.title)}" title="${esc(item.synopsis)}">
    ${art(item)}<span class="tileInner">${length}
      <span class="tileTitle">${esc(item.title)}</span><span class="tileSub">${esc(caption)}</span>
      ${progress && item.seconds ? bar(100*progress/item.seconds) : ''}
    </span></button>
    <button class="cardInfo" data-detail="${esc(item.id)}" title="影片详情 · I"
      aria-label="${esc(item.title)}详情">${icon('info')}</button>
    </div>`;
}
// Channel idents are fixed artwork, never presented as a programme still.
const identCovers = {cctv4:'shanghai',gstv:'dunes',vtibet:'snow',cgtn:'earth',cgdoc:'wild',
  jiangning:'china',tdm:'night',tdmnews:'shore',tdmsport:'pitch',tdmshow:'stage',
  ysp_1:'night',ysp_2:'shanghai',ysp_3:'stage',ysp_20:'china',ysp_5:'hoops','ysp_5+':'tennis',
  ysp_6:'sintel',ysp_7:'luna',ysp_8:'spring',ysp_9:'reef',ysp_10:'earth',ysp_11:'dance',
  ysp_12:'london',ysp_13:'tokyo',ysp_14:'bunny',ysp_15:'keys',ysp_16:'pitch',ysp_17:'tea',
  ysp_21:'dance',ysp_22:'falls',ysp_24:'shanghai'};
export function stationTile(station, saved=false, films) {
  const {name,channel_id:id,number,portal} = station;
  const cover = films?.get(identCovers[id])?.cover || (id==='tdmnews' && films?.get('reef')?.cover);
  const label = name.split(' ');
  const primary = label[0], secondary = label.slice(1).join(' ');
  // Mark the source type, without connecting to any station while browsing.
  const tag = portal ? '央视频 ↗' : station.limited ? '分时播出' : '';
  const direct = !tag && station.surfable && station.streams?.length;
  return `<button class="tile stationCard${primary.length>8?' longName':''}" data-service="${esc(id)}" data-channel="${esc(name)}"
    title="${esc(station.provider)}" aria-label="${portal?'央视频入口 ':'收看'}${esc(name)}${id==='cctv4'?'美洲版':''}">
    ${cover?`<img class="identCover" src="${esc(cover)}" alt="" draggable="false">`:''}
    <span class="dial">${esc(pad(number))}${id==='cctv4'?' · 美洲版':''}</span>
    <span class="stationWord">${esc(primary)}${secondary?` <small>${esc(secondary)}</small>`:''}</span>
    ${saved?`<span class="saved">${icon('heart')}</span>`:''}
    ${tag?`<span class="externalTag">${tag}</span>`:''}
    ${direct?'<span class="liveMark" aria-hidden="true" title="直连直播">LIVE</span>':''}
  </button>`;
}

export function liveCard(ch, films) {
  const item = films.get(ch.id);
  return `<button class="tile broadcast" data-channel="${esc(ch.name)}" aria-label="收看${esc(ch.name)}"
      title="正在播出《${esc(item.title)}》　下档《${esc(films.get(ch.next).title)}》">
    ${art(item)}<span class="tileInner">
      <span class="channelTag">${esc(ch.name)}</span><span class="tileTitle">${esc(item.title)}</span>
      ${airBar(ch,item)}
    </span></button>`;
}

// Editorial groupings use catalogue IDs only. Without optional media they shrink or disappear.
const spotlight = {
  charge: ['CHARGE','科幻','动作'], spring: ['SPRING','奇幻','冒险'],
  shanghai: ['SHANGHAI','旅行','城市'], sintel: ['SINTEL','奇幻','冒险'],
  wing: ['WING IT!','喜剧','动画'], iceland: ['ICELAND','旅行','自然'],
  earth: ['UNDER THE STARS','自然','星空'], bunny: ['BIG BUCK BUNNY','喜剧','动画'],
  alps: ['THE ALPS','山地','旅行']
};
export function highlights(library, films) {
  const picks = Object.keys(spotlight).map(id=>films.get(id)).filter(Boolean);
  return [...new Set([...picks,...library])].slice(0,5);
}

// A short silent sample belongs to the recommendation card. Never touch the
// television's playhead, favourites or watch history when browsing it.
let teaser, teaserTimer;
export function stopTeaser() {
  clearTimeout(teaserTimer);
  if (!teaser) return;
  teaser.closest('.hero')?.classList.remove('previewing');
  teaser.pause();
  teaser.removeAttribute('src');
  teaser.load();
  teaser.remove();
  teaser = null;
}
export function previewFeature(item) {
  stopTeaser();
  const scene = document.querySelector('.heroScene');
  if (!scene || item.seconds < 6 || matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  teaserTimer = setTimeout(()=>{
    if (!scene.isConnected || document.hidden) return;
    const clip = document.createElement('video');
    teaser = clip;
    clip.setAttribute('aria-hidden','true');
    clip.muted = clip.defaultMuted = clip.playsInline = true;
    scene.append(clip);
    clip.onloadedmetadata = () => {
      if (clip!==teaser) return;
      clip.currentTime = item.seconds * (item.seconds>120 ? .32 : .13);
      clip.play().catch(()=>{ if (clip===teaser) stopTeaser(); });
    };
    clip.onplaying = () => {
      if (clip===teaser) scene.closest('.hero')?.classList.add('previewing');
    };
    clip.onended = clip.onerror = () => { if (clip===teaser) stopTeaser(); };
    clip.src = item.video;
    teaserTimer = setTimeout(()=>{
      scene.closest('.hero')?.classList.remove('previewing');
      teaserTimer = setTimeout(stopTeaser,500);
    },10000);
  },450);
}
export function metadata(item) {
  const year = item.tags.match(/\b(19|20)\d\d\b/)?.[0];
  const tags = spotlight[item.id]?.slice(1) || [genreLabel(item.genre)];
  return [year,...tags,duration(item.seconds)].filter(Boolean).map(esc).join('<i></i>');
}

export function hero(featured, index, state) {
  const item = featured[index];
  const progress = state.resume[item.id];
  const saved = state.favorites.includes(item.id);
  const title = spotlight[item.id]?.[0] || item.genre;
  const choices = featured.map((p,i)=>`<button data-hero="${i}" aria-label="推荐 ${esc(p.title)}"
      aria-pressed="${i===index}" title="${esc(p.title)}">${art(p)}<span>${esc(p.title)}</span></button>`).join('');
  return `<section class="hero" aria-label="精选影片">
    <div class="heroScene" data-art="${esc(item.id)}" ${item.cover?`style="background-image:url('${esc(item.cover)}')"`:''}></div>
    <div class="heroText">
      <div class="kicker">精选影片<i></i><span>${esc(title)}</span></div>
      <h1 data-title="${esc(item.id)}" class="${item.title.length>7?'long':''}">${esc(item.title)}</h1>
      <div class="meta">${metadata(item)}</div>
      <p>${esc(item.synopsis)}</p><div class="actions">
        <button class="basic primary" data-film="${esc(item.id)}">${icon('play')}${progress?'继续播放':'立即播放'}</button>
        <button class="basic ${saved?'saved':''}" aria-pressed="${saved}" data-favorite="${esc(item.id)}">${icon('heart')}${saved?'已收藏':'收藏'}</button>
        <button class="circle" aria-label="影片详情" title="影片详情" data-detail="${esc(item.id)}">${icon('info')}</button>
      </div>
    </div>
    ${featured.length>1?`<div class="steps" aria-label="切换推荐">${choices}</div>`:''}
  </section>`;
}

function shelf(name, id, content, extra='', glyph='') {
  if (!content) return '';
  return `<section class="shelf" aria-label="${name}">
    <div class="rowTitle"><h2>${glyph?icon(glyph):''}${name}</h2>${extra}
      <div class="railArrows">
        <button data-scroll="-1" aria-label="${name}上一组">${icon('left')}</button>
        <button data-scroll="1" aria-label="${name}下一组">${icon('right')}</button>
      </div>
    </div>
    <div class="rail" id="${id}">${content}</div>
  </section>`;
}
export function shelves(state, library, films, stations) {
  const ids = Object.keys(state.resume).reverse().filter(id=>films.has(id));
  const all = (field,label)=>`<button class="more" ${field}>${label}${icon('right')}</button>`;
  const direct = stations.filter(s=>s.surfable);
  const portalLinks = stations.some(s=>s.portal) ?
    '<button class="stationGroup" data-section="web">央视 ↗</button><button class="stationGroup" data-section="satellite">卫视 ↗</button>' : '';
  const live = shelf('电视直播','liveRail',direct.map(ch=>stationTile(ch,state.saved_stations.includes(ch.channel_id),films)).join(''),
    `<button class="surf" data-ui="surf">${icon('shuffle')}随便看</button>`+portalLinks+all('data-page="guide"','全部频道'),'live');
  const rotation = shelf('本地轮播','rotationRail',state.guide.map(ch=>liveCard(ch,films)).join(''),
    all('data-ui="rotations"','节目单'),'tv');
  // Fold short histories into the first shelf. Only watched titles have progress.
  const shortHistory = ids.length > 0 && ids.length < 5;
  const recent = shortHistory ? '' : shelf('继续观看','resumeRail',
    ids.map(id=>filmCard(films.get(id),state.resume)).join(''), all('data-history="true"','观看记录'),'time');
  const collections = [
    ['电影放映厅',['电影']],['自然与星球',['纪实']], ['世界漫游',['旅行']],
    ['动画片',['动画']], ['少儿',['少儿']], ['一日三餐',['美食']], ['运动现场',['运动']], ['听见舞台',['音乐']]
  ];
  const lists = collections.map(([title,genres],i)=>{
    const entries = library.filter(item=>genres.includes(item.genre));
    if (shortHistory && i===0) {
      const picks = [...new Set([...ids.map(id=>films.get(id)),...entries])];
      return shelf('接着看 · 电影精选','collection0',picks.map(item=>filmCard(item,state.resume)).join(''),
        all('data-history="true"','观看记录')+all('data-page="movies"','全部电影'));
    }
    const destination = {'电影':'movies','纪实':'documentaries'}[genres[0]];
    const link = destination ? `data-page="${destination}"` : `data-category="${genres[0]}"`;
    const shuffle = genres[0]==='动画' ? `<button class="surf" data-play-genre="动画">${icon('shuffle')}随便看</button>` : '';
    return shelf(title, 'collection'+i, entries.map(item=>filmCard(item,state.resume)).join(''),
      shuffle+all(link,'更多'));
  });
  const rest = library.filter(item=>!collections.some(([,genres])=>genres.includes(item.genre)));
  return live+recent+lists.slice(0,2).join('')+rotation+lists.slice(2).join('')+shelf('本地影片','localRail',rest.map(item=>filmCard(item,state.resume)).join(''));
}

export function details(item, state) {
  const saved = state.favorites.includes(item.id);
  const progress = state.resume[item.id];
  return `<div class="filmDetail">
    <div class="detailArt">${art(item)}</div>
    <h2>${esc(item.title)}</h2><div class="meta">${metadata(item)}</div>
    <p>${esc(item.synopsis)}</p><div class="actions">
    <button class="basic primary" data-film="${esc(item.id)}">${icon('play')}${progress?'继续播放':'立即播放'}</button>
    <button class="basic ${saved?'saved':''}" aria-pressed="${saved}" data-favorite="${esc(item.id)}">${icon('heart')}${saved?'已收藏':'收藏'}</button></div>
    ${progress?`<button class="entry" data-restart="${esc(item.id)}">${icon('rewind')}从头播放<small>上次看到 ${timecode(progress)}</small></button>`:''}
    <div class="divider"></div><h3>片源</h3><p class="fine">${esc(item.credit)}</p></div>`;
}
