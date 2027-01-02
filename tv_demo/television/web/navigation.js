// Navigation follows visible rows. The page owns its selection and media.
import {state} from './api.js';
import {$, $$, focusables, focusTile, screen} from './ui.js';
import {guideTarget} from './guide.js';

// Expanded labels are an overlay. Remember the original tile so Right or
// Back can close the rail without losing the current movie or shelf offset.
const sidebar = document.querySelector('.sidebar');
const sideLayout = matchMedia('(min-width:681px)');
$$('nav button, .device button',sidebar).forEach((button,i)=>button.style.setProperty('--order',i));
let fromContent;
sidebar.addEventListener('pointerover',event=>{
  if (sideLayout.matches && event.pointerType==='mouse' && event.target.closest('button')) {
    sidebar.classList.add('expanded');
  }
});
sidebar.addEventListener('pointerleave',()=>sidebar.classList.remove('expanded'));
sidebar.addEventListener('click',()=>sidebar.classList.remove('expanded'));
sidebar.addEventListener('focusin',event=>{
  if (!sidebar.contains(event.relatedTarget)) {
    fromContent = event.relatedTarget?.closest('#browse') ? event.relatedTarget : null;
  }
});
export function enterContent(restore) {
  sidebar.classList.remove('expanded');
  const previous = restore && fromContent?.isConnected && fromContent.offsetWidth ? fromContent : null;
  const target = previous || $('browse').querySelector(
    '#searchField,.guideTabs .current,.primary,.filters .current,.tile'
  ) || $('browse').querySelector('button');
  if (target) focusTile(target);
  else document.activeElement.blur();
}
function moveSidebar(key, here) {
  const buttons = focusables(sidebar);
  if (key==='ArrowRight') return enterContent(true);
  const target = buttons[buttons.indexOf(here)+(key==='ArrowDown'?1:key==='ArrowUp'?-1:0)];
  if (target) target.focus({preventScroll:true});
}
function atLeftEdge(here) {
  if (here===document.body) return true;
  if (!here.closest('#browse')) return false;
  if (here.closest('.rail')) return here===here.closest('.rail').querySelector('.tile,[data-pick]');
  if (here.closest('.grid')) return gridPosition(here).col===0;
  if (here.id==='searchField') return !here.selectionStart && !here.selectionEnd;
  return here.matches('.actions button:first-child,.liveIntro button:first-of-type,.filters button:first-child,'+
    '.guideTabs button:first-child,.epgSide button');
}

export function markNavigation() {
  $$('nav button').forEach((b,i)=>{
    const current = b.dataset.page===state.page;
    b.classList.toggle('current', current);
    if (current) {
      b.setAttribute('aria-current','page');
      b.parentElement.style.setProperty('--selected',i);
    }
    else b.removeAttribute('aria-current');
  });
}
export function alignHeader() {
  screen.classList.toggle('scrolled', $('browse').scrollTop>20);
}
$('browse').addEventListener('scroll',alignHeader,{passive:true});
export function updateRails() {
  $$('.shelf').forEach(shelf=>{
    const rail = shelf.querySelector('.rail');
    const arrows = shelf.querySelector('.railArrows');
    if (!rail || !arrows) return;
    arrows.hidden = rail.scrollWidth<=rail.clientWidth+2;
    arrows.firstElementChild.disabled = rail.scrollLeft<=2;
    arrows.lastElementChild.disabled = rail.scrollLeft+rail.clientWidth>=rail.scrollWidth-2;
  });
}
$('browse').addEventListener('scroll',e=>{
  if (e.target.classList.contains('rail')) updateRails();
},true);
window.addEventListener('resize',updateRails);

// A refresh replaces the DOM. Keep the selected copy of a title (the same
// film may also be on the billboard and in a different row).
export function rememberTile(el) {
  if (!el?.closest('#browse')) return null;
  const prop = ['pick','channel','film','favorite','detail','genre','tab','subject','topic'].find(k=>el.dataset[k]);
  if (!prop) return null;
  return {id:el.dataset[prop],prop,rail:el.closest('.rail')?.id || '',keyboard:el.matches(':focus-visible')};
}
export function findTile(saved) {
  return $$('button',$('browse')).find(b=>b.dataset[saved.prop]===saved.id &&
    (b.closest('.rail')?.id || '')===saved.rail);
}

export function leaveSidebar() {
  if (!inSidebar(document.activeElement)) return false;
  enterContent(true);
  return true;
}
export function inSidebar(node) {
  return sideLayout.matches && sidebar.contains(node);
}

function shelfTarget(key,here) {
  const hero = here.closest('.hero');
  if (hero && key==='ArrowDown') {
    const options = $$('.tile',hero.nextElementSibling);
    const featured = hero.querySelector('.heroScene').dataset.art;
    return hero.nextElementSibling.querySelector('.subjects [aria-pressed=true]') ||
      options.find(el=>el.dataset.film===featured) || options[0];
  }
  if (hero && key==='ArrowUp') return document.querySelector(sideLayout.matches?'.indicators .askKey':'nav .current');
  if (hero && key==='ArrowRight') return here.nextElementSibling || here;
  if (hero && key==='ArrowLeft') return here.previousElementSibling || here;
  const rail = here.closest('.rail');
  if (!rail || !here.matches('.tile')) return;
  const row = $$('.tile',rail);
  if (key==='ArrowLeft' || key==='ArrowRight') {
    return row[row.indexOf(here)+(key==='ArrowLeft'?-1:1)] || here;
  }
  const group = rail.closest('.shelf');
  const sibling = key==='ArrowUp' ? group.previousElementSibling : group.nextElementSibling;
  if (sibling?.matches('.hero')) return group.querySelector('.subjects [aria-pressed=true]') || sibling.querySelector('.primary');
  if (!sibling) return here;
  const x = here.getBoundingClientRect().left;
  const distance = node=>Math.abs(node.getBoundingClientRect().left-x);
  const next = $$('.tile',sibling);
  return next.reduce((best,el)=>distance(el)<distance(best)?el:best,next[0]);
}

// Index by columns instead of measuring animated bounds. An enlarged card
// must not change which neighbour a repeated remote press will select.
function gridPosition(here) {
  const grid = here.closest('.grid,.libraryChoices');
  const cards = $$('.tile',grid);
  const columns = getComputedStyle(grid).gridTemplateColumns.split(' ').length;
  const index = cards.indexOf(here);
  return {cards,columns,index,col:index%columns};
}
export function gridTarget(key,here,above) {
  const {cards,columns,index,col} = gridPosition(here);
  if (key==='ArrowLeft') return col ? cards[index-1] : here;
  if (key==='ArrowRight') return col<columns-1 && cards[index+1] || here;
  if (key==='ArrowUp') return cards[index-columns] || above || here;
  return index-col+columns<cards.length ? cards[Math.min(index+columns,cards.length-1)] : here;
}
function libraryTarget(key,here) {
  const root = $('browse');
  const search = $('searchField');
  const filters = root.querySelector('.filters');
  const active = filters?.querySelector('.current,[aria-pressed=true]') || filters?.querySelector('button');
  if (here===search && key==='ArrowDown') return active || root.querySelector('.grid .tile') || here;
  if (here.closest('.grid') && here.matches('.tile')) return gridTarget(key,here,active || search);
  if (!here.closest('.filters')) return;
  if (key==='ArrowDown') return root.querySelector('.grid .tile,[data-pick][aria-pressed=true]') || here;
  if (key==='ArrowUp') return search || root.querySelector('.hero .primary,.addFilm') || document.querySelector('.askKey');
  return (key==='ArrowLeft' ? here.previousElementSibling : here.nextElementSibling) || here;
}

export function moveContent(key,here) {
  if (sideLayout.matches) {
    if (sidebar.contains(here)) {
      moveSidebar(key,here);
      return true;
    }
    if (key==='ArrowLeft' && atLeftEdge(here)) {
      focusTile(document.querySelector('nav .current'));
      return true;
    }
  }
  let target = state.page==='guide' ? guideTarget(key,here) : libraryTarget(key,here) || shelfTarget(key,here);
  if (!target && here.closest('header') && key==='ArrowDown') {
    target = document.querySelector('#browse #searchField,#browse .primary,#browse .filters .current,#browse .tile');
  }
  if (!target) return false;
  focusTile(target);
  return true;
}
