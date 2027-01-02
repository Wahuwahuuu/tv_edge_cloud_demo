// Catalogue pages, channel list, and focus restoration across player transitions.
import {state, stations, library, films, series, genreAliases, onPlayer, requestFocus, remote, scanLibrary, subscribe} from './api.js';
import {$, $$, now, focusTile, message, problem} from './ui.js';
import {drawer, lastFocus, setReturnFocus, closeDrawer, showDrawer, openPanel} from './drawer.js';
import {icon} from './icons.js';
import {seriesDetails} from './series.js';
import {details, esc, filmCard, genreLabel, hero, highlights, liveCard,
  shelves, stationTile} from './programmes.js';
import {collection, resetCollections, selectedProgramme, selectSubject} from './collections.js';
import {alignHeader, enterContent, findTile, inSidebar, markNavigation, moveContent, rememberTile,
  updateRails} from './navigation.js';
import {sources} from './broadcast.js';
import {guideSection, mountGuide, selectStation, stopPreview, updateGuide} from './guide.js';
import {matchesChannel, mountChannelPicker} from './channel_picker.js';

let featured = [], featureId = '';
let lastBrowse = 'home', genre = '', myTab = 'favorites', search = '';
let updateDial;
let browseOffset = 0, railOffsets = {}, selectedFilm = '', detailId = '';
let nextGenre = '', nextTab = '', previousTile = null;
const browseItem = id => library.find(item=>item.id===id) || films.get(id);
const currentFeature = () => browseItem(featureId) || featured[0];
export const isCurrentFeature = index => featured[index]===currentFeature();

subscribe('library',()=>{
  featured = highlights(library,films);
  if (!films.has(featureId)) featureId = '';
});
subscribe('rediscovered',()=>{
  if (drawer==='detail' && films.has(detailId)) {
    // A download may finish while the viewer is choosing a season. Preserve
    // both the current selection and keyboard focus as the artwork arrives.
    const pane = $('drawerContent'), row = films.get(detailId);
    const season = +pane.querySelector('[data-season][aria-pressed=true]')?.dataset.season;
    const selected = $$('button',pane).indexOf(document.activeElement);
    const top = pane.scrollTop;
    pane.innerHTML = row.show ? seriesDetails(row,films,series[row.show],state,season) : details(row,state);
    if (selected>=0) $$('button',pane)[selected]?.focus({preventScroll:true});
    pane.scrollTop = top;
  }
  // Importing poster metadata must not rebuild the guide under the pointer.
  if (state?.page==='guide') return updateGuide(state,films,stations);
  const here = document.activeElement;
  const keep = rememberTile(here);
  if (here?.id==='searchField') return renderSearch();
  renderBrowse();
  if (keep?.keyboard) findTile(keep)?.focus({preventScroll:true});
});

export const activeFilm = () => {
  if (state?.power!=='ON' || state.playing.mode==='broadcast') return;
  if (state?.playing?.id) return films.get(state.playing.id);
  if (drawer==='detail') return films.get(detailId);
  const selection = selectedProgramme(state?.page);
  if (selection) return films.get(selection);
  if (selectedFilm===null) return; // A channel tile has focus, not the home feature.
  const list = $$('#browse [data-film]');
  const current = list.find(el=>el.dataset.film === selectedFilm);
  if (current) return films.get(current.dataset.film);
  if (state?.page === 'home') return currentFeature();
  if (list.length === 1 && state.page!=='guide') return films.get(list[0].dataset.film);
};
const syncFocus = () => requestFocus(()=>activeFilm()?.id || '');

export function changePanel() {
  updateDial = null;
  syncFocus();
}
export function mountChannels(content) {
  updateDial = mountChannelPicker(content,state,stations,films);
  tickBars();
}
export function openDetails() {
  detailId = activeFilm().id;
  showDrawer('detail');
}
export function mountDetails(content,{same}) {
  const item = films.get(detailId);
  content.innerHTML = item.show ? seriesDetails(item,films,series[item.show],state) : details(item,state);
  if (!same) content.querySelector('.primary').focus({preventScroll:true});
}

const card = item=>filmCard(item,state.resume);
const channelCard = channel=>liveCard(channel,films);

function home() {
  if (!featured.length) return `<section class="liveIntro"><h1>电视直播</h1>
    <button class="basic primary" data-page="guide">${icon('tv')}查看频道</button>
    <button class="basic" data-ui="import">${icon('plus')}添加本地影片</button></section>` +
    shelves(state,library,films,stations);
  return hero(featured,currentFeature(),state) + shelves(state,library,films,stations);
}

function empty(title, detail) {
  return `<div class="empty"><h2>${esc(title)}</h2><p>${esc(detail)}</p></div>`;
}
function tabs(items, field, selected) {
  return `<div class="filters">${items.map(([k,label])=>`<button class="${selected===k?'current':''}" data-${field}="${esc(k)}">${esc(label)}</button>`).join('')}</div>`;
}
function stationCard(ch) {
  return stationTile(ch,state.saved_stations.includes(ch.channel_id));
}
function renderSearch() {
  syncFocus();
  const normalize = s=>s.normalize('NFKC').replace(/\s+/g,'').toLowerCase();
  const q = normalize(search);
  const matches = library.filter(item=>item.genre===genreAliases[q] ||
    normalize([item.title,item.genre,item.tags,item.synopsis].join(' ')).includes(q));
  const network = stations.filter(ch=>matchesChannel(ch,q));
  const channels = state.guide.filter(ch=>matchesChannel(ch,q));
  const topics = ['动画','科幻','旅行','体育','美食','海洋','太空','音乐']
    .filter(key=>library.some(item=>[item.tags,item.genre].join(' ').includes(key)));
  const topicsRow = q ? '' : `<div class="filters suggestions">${topics.map(k=>`<button data-topic="${k}">${k}</button>`).join('')}</div>`;
  const results = matches.filter(item=>item.personal).map(card).join('') +
    (q ? network.map(stationCard).join('')+channels.map(channelCard).join('') : '') +
    matches.filter(item=>!item.personal).map(card).join('');
  $('matches').innerHTML = topicsRow + `<div class="grid">${results}</div>` +
    (!matches.length && !channels.length && !network.length ? empty('没有匹配的节目', '可以换个片名、频道名或类型再试。') : '');
}
function renderBrowse(focusSearch = false) {
  const root = $('browse'), page = state.page;
  syncFocus();
  let title, detail, content;
  stopPreview(!onPlayer() && state.power==='ON' && state.wifi_enabled);
  markNavigation();
  if (page === 'player') return;
  if (page === 'movies' || page === 'documentaries') {
    collection(root,state,library);
    updateRails();
    return;
  }
  if (page === 'home') {
    const offsets = Object.fromEntries($$('.rail',root).map(rail=>[rail.id,rail.scrollLeft]));
    root.innerHTML = home();
    $$('.rail',root).forEach(rail=>{ rail.scrollLeft = offsets[rail.id] || 0; });
    updateRails();
  } else {
    if (page === 'guide') {
      if (state.guide.length || stations.length) {
        mountGuide(root,state,films,stations);
        tickBars();
        return;
      }
      title='电视直播'; detail='';
      content=empty('暂无频道','可先到片库点播本地视频。');
    } else if (page === 'library') {
      title = '片库';
      const genres = [['','全部'],...[...new Set(library.map(i=>i.genre))].map(g=>[g,genreLabel(g)])];
      const list = library.filter(item=>!genre || genre===item.genre);
      detail = list.length + ' 部影片 <button class="addFilm" data-ui="import">' + icon('plus') + '添加影片</button>';
      content = tabs(genres,'genre',genre) + `<div class="grid">${list.map(card).join('')}</div>`;
    } else if (page === 'saved') {
      title = '我的'; detail = '';
      const fave = myTab === 'favorites';
      const seen = new Set();
      const ids = (fave ? state.favorites : Object.keys(state.resume).reverse()).filter(id=>{
        const item = films.get(id);
        if (!item?.show) return !!item;
        if (seen.has(item.show) || (!fave && state.last_episodes?.[item.show]!==id)) return false;
        seen.add(item.show);
        return true;
      });
      const saved = myTab==='stations', recent = myTab==='recent';
      const cards = saved || recent ? sources(stations,saved?state.saved_stations:state.recent_stations)
        .map(stationCard) :
        ids.map(k=>card(browseItem(series[films.get(k).show]?.[0] || k)));
      content = tabs([['favorites','收藏影片'],['stations','收藏频道'],['history','继续观看'],['recent','最近收看']], 'tab',myTab) +
        (cards.length ? `<div class="grid">${cards.join('')}</div>` :
          empty(fave||saved?'还没有收藏':'还没有观看记录',fave||saved?'播放时点按爱心即可收藏。':'收看的节目会出现在这里。'));
    } else {
      title = '搜索'; detail = '';
      content = `<label class="searchbox">${icon('search')}<input type="text" id="searchField" autocomplete="off" maxlength="100" value="${esc(search)}" aria-label="搜索片名或频道" placeholder="搜索片名、题材、频道"></label><div id="matches"></div>`;
    }
    root.innerHTML = `<section class="section"><div class="lead"><h2>${title}</h2><span>${detail}</span></div>${content}</section>`;
    if (page === 'search') {
      $('searchField').oninput = e => { search = e.target.value; renderSearch(); };
      renderSearch();
      if (focusSearch && !search) $('searchField').focus();
    }
  }
  tickBars();
}
export function tickBars() {
  $$('[data-air]').forEach(el => {
    const pct = Math.max(0,Math.min(100,(now()-Number(el.dataset.air))*100/Number(el.dataset.len)));
    el.style.width = pct + '%';
  });
}

export function updateBrowse({prev,next,pageChanged,favoritesChanged,guideChanged,refresh}) {
  if (pageChanged && onPlayer()) {
    if (document.activeElement?.closest('#browse,header')) document.activeElement.blur();
    lastBrowse = next.browse_page || prev?.page || 'home';
    browseOffset = $('browse').scrollTop;
    railOffsets = Object.fromEntries($$('#browse .rail').map(r=>[r.id,r.scrollLeft]));
  }
  const returning = pageChanged && prev?.page==='player' && next.page===lastBrowse;
  if (pageChanged) {
    $('browse').scrollTop = 0;
    if (!returning && next.page === 'library') genre = nextGenre;
    if (!returning && next.page === 'saved') myTab = nextTab || 'favorites';
    if (!onPlayer() && !returning) selectedFilm = '';
  }
  const subsetChanged = (nextGenre && next.page==='library') || (nextTab && next.page==='saved');
  if (subsetChanged) {
    if (nextGenre) genre = nextGenre;
    if (nextTab) myTab = nextTab;
    nextGenre = nextTab = '';
    $('browse').scrollTop = 0;
  }
  // After a film ends the server remembers its original search, but the viewer
  // may have narrowed those results locally before starting playback.
  if (next.page==='search' && ((!returning && pageChanged) || prev?.keyword !== next.keyword)) search = next.keyword;
  markNavigation();
  const rebuild = prev?.power!==next.power || (next.page==='guide' && prev?.wifi_enabled!==next.wifi_enabled) ||
    pageChanged || subsetChanged || favoritesChanged || prev?.keyword !== next.keyword || refresh;
  if (rebuild) {
    const keep = favoritesChanged && !pageChanged && rememberTile(drawer==='detail'?lastFocus:document.activeElement);
    if (next.power==='ON') renderBrowse(pageChanged);
    if (keep) {
      const el = findTile(keep);
      if (drawer==='detail') setReturnFocus(el);
      else if (keep.keyboard) el?.focus({preventScroll:true});
    }
    if (returning) {
      $('browse').scrollTop = browseOffset;
      $$('#browse .rail').forEach(r=>{ r.scrollLeft = railOffsets[r.id] || 0; });
      if (previousTile?.keyboard) {
        const el = findTile(previousTile);
        if (el) focusTile(el);
      }
      previousTile = null;
    }
  } else if (guideChanged && !onPlayer() && state.power==='ON') {
    if (next.page==='guide') updateGuide(next,films,stations);
    else if (next.page==='home' || next.page==='search') {
      for (const button of $$('[data-channel]',$('browse'))) {
        const ch = next.guide.find(c=>c.name===button.dataset.channel);
        if (!ch) continue;
        const old = prev?.guide.find(c=>c.name===ch.name);
        if (ch.id!==old?.id || Math.abs(ch.start-old.start)>.2) {
          const template = document.createElement('template');
          template.innerHTML = channelCard(ch);
          const fresh = template.content.firstElementChild;
          button.innerHTML = fresh.innerHTML;
          button.setAttribute('aria-label',fresh.getAttribute('aria-label'));
        }
      }
    }
    tickBars();
  }
  alignHeader();
  if (drawer==='channels' && (guideChanged || favoritesChanged || prev?.channel!==next.channel || pageChanged)) {
    updateDial?.(state);
    tickBars();
  }
}

export function navigate(page) {
  closeDrawer();
  return remote('navigate', {page, keyword:page==='search' && state.page==='player' ? search : ''});
}
export function returnToBrowse(keepRemote = false) {
  if (keepRemote) return remote('navigate',{page:lastBrowse,keyword:lastBrowse==='search'?search:''});
  return navigate(lastBrowse);
}

export function tune(channel) {
  closeDrawer();
  remote('switch_channel', {channel}, true);
}

function showFeature(item) {
  const block = document.querySelector('.hero');
  if (!block || !item) return;
  featureId = item.id;
  if (block.querySelector('.heroScene').dataset.art!==item.id) block.outerHTML = hero(featured,item,state);
}
function pickFeature(i, focus) {
  const index = (i + featured.length)%featured.length;
  selectedFilm = '';
  showFeature(featured[index]);
  syncFocus();
  if (focus) document.querySelector('.steps [aria-pressed=true]').focus({preventScroll:true});
}
export function moveSelection(key,here) {
  return moveContent(key,here,featureId,pickFeature);
}

const previewCards = '.hero + .shelf .cardFrame, #collection0 .cardFrame, [data-pick]';
let previewTimer, firstTap;

function trackSelection(el) {
  const d = el.dataset;
  if (el.closest('.cardFrame') && el.closest(previewCards) && !$('display').inert) {
    showFeature(browseItem(d.film || d.detail));
  }
  selectedFilm = d.channel ? null : d.film || d.detail || d.favorite || featured[d.hero]?.id || '';
  syncFocus();
}
$('browse').addEventListener('focusin',e=>{
  clearTimeout(previewTimer);
  trackSelection(e.target);
});
$('browse').addEventListener('pointerover',e=>{
  if (e.pointerType!=='mouse') return;
  const card = e.target.closest(previewCards);
  if (card && !card.contains(e.relatedTarget)) {
    // A deliberate pause previews a still using the same focus path as the remote.
    clearTimeout(previewTimer);
    previewTimer = setTimeout(()=>{
      if (!card.isConnected || drawer || $('display').inert || !$('dock').hidden) return;
      const button = card.matches('[data-pick]') ? card : card.querySelector('[data-film]');
      button.focus({preventScroll:true});
    },220);
    return;
  }
  const el = e.target.closest('.grid [data-film],.grid [data-detail],.grid [data-channel]');
  if (el && !el.contains(e.relatedTarget)) trackSelection(el);
});
$('browse').addEventListener('pointerout',e=>{
  const card = e.target.closest(previewCards);
  if (card && !card.contains(e.relatedTarget)) clearTimeout(previewTimer);
});
$('browse').addEventListener('pointerdown',e=>{
  clearTimeout(previewTimer);
  // Remember the visible feature before the browser focuses a tapped card.
  const button = e.target.closest('[data-film]');
  const current = selectedProgramme(state.page) || currentFeature()?.id;
  firstTap = button?.closest(previewCards) && button.dataset.film!==current ? button : null;
});

export function browseButton(el, clicks) {
  const d = el.dataset;
  if (d.station!==undefined && selectStation(el,clicks)) return;
  if (d.scroll) {
    const rail = el.closest('.shelf').querySelector('.rail');
    return rail.scrollBy({left:+d.scroll*rail.clientWidth*.78,behavior:'smooth'});
  }
  if (d.film && el.closest(previewCards)) {
    const previewOnly = (clicks && firstTap===el) ||
      (d.pick===undefined && d.film!==currentFeature()?.id);
    firstTap = null;
    trackSelection(el);
    if (previewOnly) return;
  }
  if (d.subject!==undefined) {
    const keyboard = el.matches(':focus-visible');
    selectSubject(d.subject);
    renderBrowse();
    if (keyboard) document.querySelector('.docFilters [aria-pressed=true]')?.focus();
    return;
  }
  if (d.section) {
    guideSection(d.section);
    return navigate('guide');
  }
  if (d.category || d.history) {
    nextGenre = d.category || '';
    nextTab = d.history ? 'history' : '';
    return navigate(d.category?'library':'saved');
  }
  if (d.topic) {
    $('searchField').value = search = d.topic;
    renderSearch();
    $('matches').querySelector('button')?.focus();
    return;
  }
  if (d.season) {
    const item = films.get(detailId);
    $('drawerContent').innerHTML = seriesDetails(item,films,series[item.show],state,+d.season);
    const tab = $('drawerContent').querySelector('[aria-pressed=true][data-season]');
    tab.focus({preventScroll:true});
    tab.scrollIntoView({block:'nearest',inline:'nearest'});
    return;
  }
  if (d.detail || (drawer==='picker' && d.film && films.get(d.film)?.show)) {
    detailId = d.detail || d.film;
    if (drawer==='picker') return openPanel('detail',el);
    selectedFilm = detailId;
    return showDrawer('detail');
  }
  if (d.favorite) {
    const origin = drawer, keyboard = el.matches(':focus-visible');
    return remote('favorite',{id:d.favorite,enabled:!state.favorites.includes(d.favorite)},true).then(()=>{
      if (origin==='detail' && drawer==='detail') {
        showDrawer('detail');
        if (keyboard) $('drawerContent').querySelector('[data-favorite]')?.focus({preventScroll:true});
      }
    });
  }
  if (d.film || d.channel || d.restart || d.episode) {
    if (!onPlayer()) previousTile = rememberTile(drawer==='detail'?lastFocus:el);
    closeDrawer();
  }
  if (d.episode) return remote('watch',{id:d.episode});
  if (d.restart) return remote('watch',{id:d.restart,start_over:true});
  if (d.page) {
    const enter = inSidebar(el) && el.matches(':focus-visible');
    if (d.page==='guide' && state.page!=='guide') guideSection();
    if (d.page===state.page) {
      $('browse').scrollTo({top:0,behavior:'smooth'});
      if (d.page==='library' && genre) { genre=''; renderBrowse(); }
      if (enter) enterContent(false);
      return;
    }
    return navigate(d.page).then(()=>{
      if (enter && !drawer && state.page===d.page && inSidebar(document.activeElement)) enterContent(false);
    });
  }
  if (d.film) return remote('watch',{id:el.dataset.resumeId || d.film});
  if (d.channel) return tune(d.channel);
  if (d.hero!==undefined) return pickFeature(+d.hero, el.matches(':focus-visible'));
  if (d.genre!==undefined || d.tab) {
    const keyboard = el.matches(':focus-visible');
    if (d.tab) myTab = d.tab;
    else genre = d.genre;
    renderBrowse();
    if (keyboard) document.querySelector('.filters .current')?.focus();
  }
}

export async function discover() {
  try {
    const {added,changed} = await scanLibrary();
    closeDrawer();
    if (added) {
      genre = '';
      featureId = selectedFilm = '';
      resetCollections();
      $('browse').scrollTop = 0;
      if (state.page==='library') renderBrowse();
      else navigate('library');
      message('已添加 ' + added + ' 个视频');
    } else {
      if (changed && state.page==='library') renderBrowse();
      message(changed ? '已更新影片信息' : '片库已是最新');
    }
  } catch (e) { problem(e); }
}
