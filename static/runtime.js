let ctx,dirty=false;
export const runtimeDirty=()=>dirty;
const esc=v=>ctx.esc(v);
const labels={ready:'Сервис готов',starting:'Запускается',stopped:'Остановлен',failed:'Ошибка',missing:'Нет модели',unknown:'Нет данных о весах',unloaded:'Ожидает задачу',loaded:'Веса загружены',loading:'Загрузка весов',unloading:'Выгрузка',busy:'Выполняет задачу'};
function live(){
  const r=ctx.getState().runtime;if(!r)return '<p class="hint">Менеджер запустится вместе с сервером.</p>';
  const h=r.hardware,mb=x=>x==null?'нет данных':`${Math.round(x)} МБ`;
  return `<p>CPU: ${esc(h.cpu)} · RAM: ${mb(h.ram_available_mb)} свободно / ${mb(h.ram_total_mb)}</p>${h.gpus.map(g=>`<p>${esc(g.name)} · VRAM: ${mb(g.available_mb)} / ${mb(g.total_mb)} · поддержка проверяется движком</p>`).join('')||'<p>GPU не обнаружен; доступен CPU.</p>'}<p>Тяжёлых задач: ${r.queue.active}, ожидает: ${r.queue.waiting.length}</p><div class="runtime-models">${r.services.map(s=>{const m=r.models.find(m=>m.service_id===s.id);return `<article><h4>${esc(s.id)}</h4><span class="badge">${esc(labels[s.state]||s.state)}</span> <span class="badge">${s.ownership==='owned'?'Запущен tt-factory':'Внешний'}</span><p>${esc(labels[m?.state]||m?.state||'Нет данных')}${m?.device?' · '+esc(m.device):''}</p><p class="hint">${s.capabilities.unload?'Выгрузка поддерживается':'API выгрузки недоступен'}</p>${s.error||m?.error?`<p class="error-box">${esc(s.error||m.error)}</p>`:''}</article>`;}).join('')}</div><p class="hint">Для моделей без оценки памяти вместимость не гарантируется. Доступность HTTP-сервиса не означает, что веса загружены.</p>`;
}
export function updateRuntime(){const node=document.querySelector('#runtime-live');if(node)node.innerHTML=live();}
export function runtimePanel(){
  const c=ctx.getState().settings.runtime||{};
  const bools={autostart:'Автозапуск сервисов',reuse_models:'Переиспользовать веса',heavy_queue_enabled:'Очередь тяжёлых задач',stop_owned_on_exit:'Останавливать собственные сервисы при выходе',allow_model_download:'Разрешить скачивание отсутствующих моделей при задаче'};
  const ints={idle_timeout_seconds:['Выгрузка при простое, сек (0 — выключить)',0,86400],max_heavy_tasks:['Параллельных тяжёлых задач',1,8],queue_timeout_seconds:['Ожидание ресурсов, сек',1,86400],restart_limit:['Повторных запусков сервиса',0,10],restart_stable_seconds:['Стабильная готовность для сброса счётчика, сек',1,3600],shutdown_grace_seconds:['Ожидание завершения, сек',1,120],ram_reserve_mb:['Резерв RAM, МБ',0,1048576],vram_reserve_mb:['Резерв VRAM, МБ',0,1048576]};
  return `<section class="panel"><h2>Model Manager · гибридный режим</h2><div id="runtime-live" aria-live="polite">${live()}</div><details><summary>Управление ресурсами</summary><form id="runtime-form">${Object.entries(bools).map(([k,t])=>`<label class="clip-check"><input type="checkbox" name="${k}" ${c[k]?'checked':''}>${t}</label>`).join('')}<label>Устройство<input name="device" value="${esc(c.device||'auto')}" required></label><div class="runtime-settings">${Object.entries(ints).map(([k,[title,min,max]])=>`<label>${title}<input name="${k}" type="number" min="${min}" max="${max}" value="${c[k]}" required></label>`).join('')}</div><label>Интервалы перезапуска, сек, через запятую<input name="restart_backoff_seconds" value="${esc((c.restart_backoff_seconds||[1,2,4]).join(','))}" required></label><p class="hint">Команды запуска и пути задаются в runtime.services через конфигурацию локального сервера. Внешние процессы приложение не завершает.</p><button class="btn primary">Сохранить параметры менеджера</button></form></details></section>`;
}
export function initRuntime(context){
  ctx=context;window.addEventListener('hashchange',()=>{dirty=false;});
  document.addEventListener('input',e=>{if(e.target.closest('#runtime-form'))dirty=true;});
  document.addEventListener('submit',async e=>{
    const f=e.target;if(f.id!=='runtime-form')return;e.preventDefault();const b=f.querySelector('button');b.disabled=true;
    try{
      const c=structuredClone(ctx.getState().settings.runtime),body=Object.fromEntries(new FormData(f));
      for(const k of ['autostart','reuse_models','heavy_queue_enabled','stop_owned_on_exit','allow_model_download'])c[k]=f.elements[k].checked;
      for(const k of ['idle_timeout_seconds','max_heavy_tasks','queue_timeout_seconds','restart_limit','restart_stable_seconds','shutdown_grace_seconds','ram_reserve_mb','vram_reserve_mb'])c[k]=Number(body[k]);
      c.device=body.device;c.restart_backoff_seconds=body.restart_backoff_seconds.split(',').map(x=>Number(x.trim()));
      await ctx.api('/api/runtime/settings',c);dirty=false;await ctx.refresh();ctx.toast('Параметры менеджера сохранены');
    }catch(err){ctx.toast(err.message);}finally{if(b.isConnected)b.disabled=false;}
  });
}
