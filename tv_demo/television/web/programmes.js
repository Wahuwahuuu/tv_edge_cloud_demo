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

export function art(item, mode='cover') {
  const url = ((['hero','still'].includes(mode) || item.poster) && item.backdrop)
    || item.cover || item.backdrop || item.poster;
  const loading = mode==='hero' ? 'fetchpriority="high"' : mode==='visible' ? 'loading="eager"' : 'loading="lazy"';
  return url ? `<img ${loading} src="${esc(url)}" alt="" draggable="false">` :
    `<video src="${esc(item.video)}#t=0.1" aria-hidden="true" preload="metadata" muted playsinline></video>`;
}
export function bar(value) {
  return `<span class="bar"><i style="width:${Math.max(0, Math.min(100,value))}%"></i></span>`;
}
export function airBar(ch, item) {
  return `<span class="bar"><i data-air="${ch.start}" data-len="${item.seconds}"></i></span>`;
}
export function filmCard(item, resume, poster=false, visible=false) {
  const previous = item.previous || item;
  const progress = resume[previous.id];
  const caption = item.previous ? '上次看到 第'+previous.season+'季 第'+previous.episode+'集' :
    progress ? '已看 ' + timecode(progress) : genreLabel(item.genre);
  // Use the printed poster on the opening shelf. A clean still leaves room
  // for separate lettering, progress and episode numbers in the grid.
  const printed = poster && item.cover && !item.poster && !item.auto_title && item.backdrop && (!item.show || item.count);
  const image = visible ? 'visible' : poster ? 'cover' : 'still';
  const title = printed ? '' : poster || item.title_art ? filmTitle(item,!visible) : esc(screenTitle(item));
  const length = item.count ? `共 ${item.count} 集` : item.seconds > 0 ? timecode(item.seconds) : '';
  const inline = image==='still' && item.backdrop && length;
  return `<div class="cardFrame">
    <button class="tile${printed?' printed':''}" data-film="${esc(item.id)}" aria-label="${item.show?'选集':'播放'}${esc(item.title)}" title="${esc(printed?item.title:item.synopsis || item.summary)}">
    ${art(item,image)}<span class="tileInner">${length && !inline ? `<span class="timeTag">${length}</span>` : ''}
      ${title ? `<span class="tileTitle">${title}</span>` : ''}<span class="tileSub">${esc(caption)}${inline?' · '+length:''}</span>
      ${progress && previous.seconds ? bar(100*progress/previous.seconds) : ''}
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
  alps: ['THE ALPS','山地','旅行'], steel: ['TEARS OF STEEL','科幻','动作'],
  cosmos: ['COSMOS LAUNDROMAT','奇幻','动画'], dream: ['ELEPHANTS DREAM','科幻','冒险'],
  glass: ['GLASS HALF','动画','喜剧'], coffee: ['COFFEE RUN','动画','爱情']
};
// Keep grouped shows as single cards in both the billboard and the opening
// shelf. The editorial order is still used for the built-in titles.
function personalFirst(library, picks) {
  return [...new Set([...library.filter(p=>p.personal), ...picks])];
}
export function highlights(library, films) {
  const picks = Object.keys(spotlight).map(id=>films.get(id)).filter(Boolean);
  return personalFirst(library, [...picks,...library]).slice(0,5);
}

// A short silent sample belongs to the recommendation card. Never touch the
// television's playhead, favourites or watch history when browsing it.
// Start on the cover shot so the still can flow into motion. For short
// shots, start a moment earlier to leave time to recognise the characters.
const teaserStarts = {spring:232, wing:149, sintel:200, steel:422, cosmos:270,
  bunny:109, dream:124, glass:72, charge:82};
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
    clip.className = 'teaser';
    clip.setAttribute('aria-hidden','true');
    clip.muted = clip.defaultMuted = clip.playsInline = true;
    scene.append(clip);
    clip.onloadedmetadata = () => {
      if (clip!==teaser) return;
      const start = teaserStarts[item.id];
      clip.currentTime = start < clip.duration - 10 ? start : item.seconds * (item.seconds>120 ? .32 : .13);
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
  const year = item.art_year || item.tags.match(/\b(19|20)\d\d\b/)?.[0];
  const tags = spotlight[item.id]?.slice(1) || [genreLabel(item.genre)];
  return [year,...tags,item.summary || duration(item.seconds)].filter(Boolean).map(esc).join('<i></i>');
}

// Display lettering belongs to the artwork. Keep the catalogue title as text
// so the same cards work for screen readers, imports and translated titles.
const chargeWord = `<svg class="chargeWord" viewBox="0 0 412 72" aria-hidden="true" fill="currentColor" fill-rule="evenodd">
  <path d="M13 0h47v16H20v40h40v16H13L0 59V13Z"/>
  <path d="M69 0h20v27h22V0h20v72h-20V44H89v28H69Z"/>
  <path d="M158 0h30l21 72h-21l-3.4-12h-23.2L158 72h-21Zm7.5 45h15L173 17Z"/>
  <path d="M215 0h50l13 13v22l-12 11 15 26h-23l-19-36h19V16h-23v56h-20Z"/>
  <path d="M298 0h49v16h-42v40h23V44h-13V30h32v42h-49l-13-13V13Z"/>
  <path d="M356 0h56v16h-36v12h33v15h-33v13h36v16h-56Z"/>
</svg>`;

export function screenTitle(item) {
  return item.show && item.title!==item.series ? item.title : item.art_label || item.title;
}

export function filmTitle(item, lazy=false) {
  // Individual history rows still need their explicit season and episode.
  const label = screenTitle(item);
  if (item.title_art && (!item.show || item.title===item.series)) {
    const local = item.auto_title && /[\u3400-\u9fff]/u.test(label);
    return `<span class="titleArt${local?' bilingual':''}"><img ${lazy?'loading="lazy"':'fetchpriority="high"'} src="${esc(item.title_art)}"
      draggable="false" alt=""><span>${esc(label)}</span></span>`;
  }
  const word = spotlight[item.id]?.[0];
  const translated = item.id==='charge' ? chargeWord :
    word ? `<small aria-hidden="true">${esc(word)}</small>` : '';
  const style = item.personal ? ` data-genre="${esc(item.genre)}"` : '';
  return `<span class="lettering" data-title="${esc(item.id)}"${style}><span>${esc(label)}</span>${translated}</span>`;
}

export function detailPoster(item) {
  return item.poster ? `<span class="detailPoster"><img src="${esc(item.poster)}" alt="${esc(item.art_label || item.series || item.title)}海报" draggable="false"></span>` : '';
}

export function featureActions(item,state,detail=false) {
  const id = esc(item.id), saved = state.favorites.includes(item.id);
  const play = item.show?'选集':state.resume[item.id]?'继续播放':'播放';
  return `<div class="actions">
    <button class="basic primary" data-film="${id}" aria-label="${play}${esc(item.title)}">${icon('play')}${play}</button>
    ${detail?'':`<button class="basic info" data-detail="${id}" aria-label="${esc(item.title)}详情">${icon('info')}更多信息</button>`}
    <button class="circle" aria-label="收藏${esc(item.title)}" title="${saved?'取消收藏':'添加到收藏'}" aria-pressed="${saved}" data-favorite="${id}">${icon(saved?'check':'plus')}</button>
  </div>`;
}

export function hero(featured, item, state) {
  const choices = featured.map((p,i)=>`<button data-hero="${i}" aria-label="推荐 ${esc(p.title)}"
      aria-pressed="${p===item}" title="${esc(p.title)}"></button>`).join('');
  return `<section class="hero" aria-label="精选影片">
    <div class="heroScene" data-art="${esc(item.id)}"${item.backdrop?' data-still':''}>${art(item,'hero')}</div>
    <div class="heroText">
      <h1 class="${!item.title_art && item.title.length>7?'long':''}">${filmTitle(item)}</h1>
      <div class="meta">${metadata(item)}</div>
      ${item.synopsis?`<p>${esc(item.synopsis)}</p>`:''}
      ${featureActions(item,state)}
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
  const ids = Object.keys(state.resume).reverse().filter(id=>{
    const film = films.get(id);
    return film && (!film.show || state.last_episodes?.[film.show]===id);
  });
  const all = (field,label)=>`<button class="more" ${field}>${label}${icon('right')}</button>`;
  const direct = stations.filter(s=>s.surfable);
  const portalLinks = stations.some(s=>s.portal) ?
    '<button class="stationGroup" data-section="web">央视 ↗</button><button class="stationGroup" data-section="satellite">卫视 ↗</button>' : '';
  const live = shelf('电视直播','liveRail',direct.map(ch=>stationTile(ch,state.saved_stations.includes(ch.channel_id),films)).join(''),
    `<button class="surf" data-ui="surf">${icon('shuffle')}随便看</button>`+portalLinks+all('data-page="guide"','全部频道'),'live');
  const rotation = shelf('本地轮播','rotationRail',state.guide.map(ch=>liveCard(ch,films)).join(''),
    all('data-ui="rotations"','节目单'),'tv');
  // Fold short histories into the first shelf. Only watched titles have progress.
  const imported = library.some(p=>p.personal);
  const shortHistory = !imported && ids.length > 0 && ids.length < 5;
  const recent = shortHistory ? '' : shelf('继续观看','resumeRail',
    ids.map(id=>filmCard(films.get(id),state.resume)).join(''), all('data-history="true"','观看记录'),'time');
  const collections = [
    [imported?'精选片单':'精选电影',['电影']],['自然与星球',['纪实']], ['世界漫游',['旅行']],
    ['动画片',['动画']], ['电视剧',['电视剧']], ['少儿',['少儿']], ['一日三餐',['美食']], ['运动现场',['运动']], ['听见舞台',['音乐']]
  ];
  const lists = collections.map(([title,genres],i)=>{
    let entries = library.filter(item=>genres.includes(item.genre));
    if (i===0 && (entries.length || imported)) {
      // Keep a varied opening row even in the smaller starter collection.
      const picks = ['spring','wing','sintel','steel','cosmos','bunny','dream','glass','charge']
        .map(id=>films.get(id)).filter(p=>p && ['电影','动画'].includes(p.genre));
      entries = personalFirst(library, [...picks,...entries]);
    }
    if (shortHistory && i===0) {
      const picks = [...new Set([...ids.map(id=>films.get(id)),...entries])];
      return shelf('继续观看与精选电影','collection0',picks.map((item,k)=>filmCard(item,state.resume,true,k<6)).join(''),
        all('data-history="true"','观看记录')+all('data-page="library"','浏览片库'));
    }
    const destination = {'电影':'library','纪实':'documentaries'}[genres[0]];
    const link = destination ? `data-page="${destination}"` : `data-category="${genres[0]}"`;
    const shuffle = genres[0]==='动画' ? `<button class="surf" data-play-genre="动画">${icon('shuffle')}随便看</button>` : '';
    return shelf(title, 'collection'+i, entries.map((item,k)=>filmCard(item,state.resume,i===0,i===0 && k<6)).join(''),
      shuffle+all(link,'更多'));
  });
  const rest = library.filter(item=>!collections.some(([,genres])=>genres.includes(item.genre)));
  const opening = imported ? lists[0]+recent : recent+lists[0];
  return opening+live+lists[1]+rotation+lists.slice(2).join('')+shelf('本地影片','localRail',rest.map(item=>filmCard(item,state.resume)).join(''));
}

export function details(item, state) {
  const progress = state.resume[item.id];
  return `<div class="filmDetail">
    <div class="detailArt">
      ${art(item,'hero')}${detailPoster(item)}
      <h2 class="${!item.title_art && item.title.length>8?'long':''}">${filmTitle(item)}</h2>
      ${featureActions(item,state,true)}
    </div>
    <div class="detailBody">
      <div class="meta">${metadata(item)}</div>
      <p>${esc(item.synopsis)}</p>
      ${progress?`<button class="entry" data-restart="${esc(item.id)}">${icon('rewind')}从头播放<small>上次看到 ${timecode(progress)}</small></button>`:''}
      ${item.credit?`<p class="credit">片源　<span>${esc(item.credit)}</span></p>`:''}
    </div>
  </div>`;
}
