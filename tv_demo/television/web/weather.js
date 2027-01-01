import {icon} from './icons.js';
import {esc} from './programmes.js';

function forecast(trace) {
  const {city,region,day,forecast:w} = trace.info;
  const local = w.time.split('T')[1];
  const note = w.offline ? '已离线，显示上次查询结果' : w.cached ? '最近查询' : '当地时间';
  return `<section class="forecast">
    <div class="weatherNow">
      <div class="weatherPlace"><b>${esc(city)}</b><span>${esc(region)}</span></div>
      <div class="weatherTemp">${esc(w.temperature)}°<span>${icon(w.condition==='晴'?'sun':'weather')}${esc(w.condition)}</span></div>
      <small>${note} · ${esc(local)} · 摄氏度</small>
    </div>
    <p class="weatherSummary">${esc(trace.reply)}</p>
    <div class="days">${w.days.map(item=>`
      <div class="weatherDay ${item.day===day?'requested':''}">
        <b>${esc(item.day)}<small>${esc(item.date.slice(5).replace('-','/'))}</small></b>
        <span>${esc(item.condition)}</span>
        <span class="rain" aria-label="最高降水概率">${item.rain===null?'':icon('drop')+esc(item.rain)+'%'}</span>
        <span>${esc(item.low)}° ~ ${esc(item.high)}°</span>
      </div>`).join('')}</div>
    <p class="fine">天气数据由 Open-Meteo 提供 · CC BY 4.0</p>
    <div class="weatherActions">
      <button class="basic" data-repick>切换城市</button>
      <button class="basic primary" data-ui="assistant" data-follow-weather="${esc(city)}">继续提问</button>
    </div>
  </section>`;
}

// Search submits only text from this visible form. Loading the drawer never looks up a city.
export function mountWeather(host, trace, saved, findCities, pick) {
  if (trace?.info.forecast) {
    host.innerHTML = forecast(trace);
    host.querySelector('[data-repick]').onclick = ()=>mountWeather(host,{query:trace.query,info:{}},saved,findCities,pick);
    return;
  }
  const question = trace ? '想查哪个城市的天气？' : '选择常用城市';
  host.innerHTML = `<section class="weatherChooser">
    ${!trace && saved ? `<div class="weatherPlace"><b>${esc(saved.name)}</b><span>${esc(saved.region)}</span>
      <button data-forget>清除</button></div><div class="divider"></div>` : ''}
    <h3>${question}</h3>
    <form id="cityForm"><input type="text" maxlength="40" placeholder="输入城市名" aria-label="天气城市" autocomplete="off"
        value="${esc(trace?.info.proposed)}" required>
      <button type="submit" class="basic primary">查找</button></form>
    ${trace ? `<button type="button" class="rememberCity" aria-pressed="false"><i></i>设为常用天气城市</button>`:''}
    <p class="fine">查找时只把城市名发送给 Open-Meteo。选定后按城市中心坐标查询天气，不获取设备定位。${trace?'':'选择结果后会在本机记住该城市。'}</p>
    <div role="status" id="cityStatus" class="fine"></div><div id="cityResults"></div>
  </section>`;
  const form = host.querySelector('form'), field = form.querySelector('input');
  const rows = host.querySelector('#cityResults'), status = host.querySelector('#cityStatus');
  const remember = host.querySelector('.rememberCity');
  const forget = host.querySelector('[data-forget]');
  if (forget) forget.onclick = ()=>pick(null,true);
  if (remember) remember.onclick = ()=>remember.setAttribute('aria-pressed',String(remember.getAttribute('aria-pressed')!=='true'));
  form.onsubmit = async e=>{
    e.preventDefault();
    const city = field.value.trim();
    if (!city || field.disabled) return;
    field.disabled = form.querySelector('button').disabled = true;
    rows.replaceChildren();
    status.textContent = '正在查找…';
    try {
      const {cities} = await findCities(city);
      if (!form.isConnected) return;
      status.textContent = cities.length ? '请选择城市' : '没有找到，可以试试城市全名或英文名';
      for (const place of cities) {
        const button = document.createElement('button');
        button.className='entry weatherPlace';
        button.innerHTML = `<b>${esc(place.name)}</b><span>${esc(place.region)}</span>`;
        button.onclick = ()=>pick(place.id,!remember || remember.getAttribute('aria-pressed')==='true');
        rows.appendChild(button);
      }
    } catch (e) { status.textContent = e.message; }
    finally {
      field.disabled = form.querySelector('button').disabled = false;
      if (form.isConnected) (rows.firstElementChild || field).focus();
    }
  };
  field.focus({preventScroll:true});
  field.select();
}
