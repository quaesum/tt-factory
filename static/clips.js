let ctx, dirty=false, renderedSignature='';
export const clipsDirty=()=>dirty;
const state=()=>ctx.getState();
const esc=v=>ctx.esc(v);
const statuses={awaiting_chatgpt:'Ожидает ChatGPT',new:'Новый',running:'Обработка',transcribed:'Речь распознана',awaiting_selection:'Выберите моменты',selected:'Моменты выбраны',rendered:'Клипы готовы',ready:'Экспорт готов',failed:'Ошибка',interrupted:'Прервано'};
const safeLink=url=>/^https?:\/\//i.test(url||'')?`<a href="${esc(url)}" target="_blank" rel="noreferrer">Оригинал видео ↗</a>`:'';
export function sourceActions(a){
  const related=(state().clip_workflows||[]).filter(w=>w.source_asset_id===a.id),busy=related.some(w=>w.running);
  const disabled=busy?'disabled':'';
  return `<div class="clip-source-actions">${safeLink(a.source_url)}<div class="draft-actions">${a.file&&a.file_state!=='deleting'?`<button type="button" class="btn small" data-clip-action="delete-file" data-id="${a.id}" ${disabled}>Удалить</button>`:`<span class="badge">${a.file_state==='deleting'?'Удаление не завершено':'Исходник удалён'}</span>${a.source_url&&a.file_state!=='deleting'?`<button type="button" class="btn small" data-clip-action="redownload" data-id="${a.id}" ${disabled}>Скачать заново</button>`:''}`}<button type="button" class="btn small clip-danger" data-clip-action="delete-permanent" data-id="${a.id}" ${disabled}>${a.file_state==='deleting'?'Повторить удаление навсегда':'Удалить навсегда'}</button></div><p class="hint">«Удалить» освобождает место и сохраняет нарезки. «Удалить навсегда» удаляет все связанные материалы из tt-factory.</p></div>`;
}
function clipSignature(w){
  if(!w)return '';
  const a=state().assets.find(a=>a.id===w.source_asset_id);
  return JSON.stringify([w.id,w.status,w.stage,w.running,w.error,w.analysis_stale,w.candidates,w.selected,w.options,w.outputs,w.export_path,w.analysis_provider,w.chat_analysis,w.pending_analysis,a?.file,a?.file_state]);
}
export function clipsNeedRender({playing=false,editing=false}={}){
  const w=(state().clip_workflows||[]).find(w=>w.id===location.hash.split('/')[1]);
  return !playing&&!editing&&!dirty&&clipSignature(w)!==renderedSignature;
}
export function renderClips(){
  const s=state(),id=location.hash.split('/')[1],w=(s.clip_workflows||[]).find(w=>w.id===id);
  if(location.hash.startsWith('#clip/')){renderedSignature=clipSignature(w);return w?detail(w):'<div class="empty">Workflow не найден. <a href="#clips">К Smart Clips</a></div>';}
  renderedSignature='';
  const sources=s.assets.filter(a=>a.category==='clips'||(s.clip_workflows||[]).some(w=>w.source_asset_id===a.id));
  return `<div class="section-heading"><h1>Smart Clips</h1><p>Исходное видео → интересные моменты → вертикальные клипы с субтитрами и bouncing ball. Публикация вручную.</p></div>
  <section id="library-transfers" aria-label="Статусы загрузки видео" aria-live="polite">${ctx.transferMarkup?.()||''}</section><div class="settings-grid"><section class="panel"><h3>Добавить исходник</h3><form id="clip-download-form" data-clip-form><label>Ссылка<input name="url" type="url" required placeholder="https://…"></label><label>Название<input name="name" maxlength="180" placeholder="Название видео"></label><button class="btn">Скачать видео со звуком</button></form><hr><label>Или загрузить файл<input id="clip-upload-file" type="file" accept="video/mp4,video/quicktime,video/webm,.mkv"></label><p class="hint">До 2 ГБ. Для распознавания нужна исходная речь.</p></section>
  <section class="panel"><h3>Создать workflow</h3><form id="clip-create-form" data-clip-form><label>Исходное видео<select name="asset_id" required><option value="">Выберите видео</option>${s.assets.filter(a=>a.file&&a.file_state!=='deleting').map(a=>`<option value="${a.id}">${esc(a.name)}</option>`).join('')}</select></label><label>Название<input name="title" maxlength="200"></label><label>Автор источника<input name="source_author" maxlength="200"></label><div class="form-row"><label>Минимум, сек<input name="min_seconds" type="number" min="1" max="600" value="20" required></label><label>Максимум, сек<input name="max_seconds" type="number" min="1" max="600" value="90" required></label></div><label>Количество клипов<input name="max_candidates" type="number" min="1" max="20" value="5" required></label><label>Поиск моментов<select name="analysis_provider"><option value="local">Локальная модель</option><option value="chatgpt">ChatGPT · WebMCP</option></select></label><label>Язык<input name="language" value="ru" required></label><label class="clip-check"><input name="auto_select" type="checkbox">Автоматически выбрать моменты и перейти к монтажу</label><button class="btn primary">Создать</button></form></section></div>
  <h2>Исходные видео</h2><div class="asset-grid">${sources.map(a=>`<article class="panel">${a.file&&a.file_state!=='deleting'?`<video src="${ctx.media(a.file)}" controls preload="metadata" style="width:100%"></video>`:''}<h3>${esc(a.name||'Исходник')}</h3>${sourceActions(a)}</article>`).join('')||'<p class="hint">Добавьте первый исходник.</p>'}</div>
  <h2>Нарезки</h2><div class="asset-grid">${(s.clip_workflows||[]).map(w=>`<a class="panel" href="#clip/${w.id}"><h3>${esc(w.title)}</h3><span class="badge">${esc(statuses[w.status]||w.status)}</span><p>${w.outputs.length} готовых клипов</p>${w.error?`<p class="error-box">${esc(w.error)}</p>`:''}</a>`).join('')||'<p class="hint">Создайте workflow из выбранного источника.</p>'}</div>`;
}
const stageNames={pipeline:'Подготовка workflow',transcribe:'Распознавание речи',suggest:'Поиск моментов',render:'Монтаж',export:'Экспорт'};
const sourceTime=value=>{const n=Math.max(0,Math.floor(value)),h=Math.floor(n/3600),m=Math.floor(n/60)%60,s=n%60;return h?`${h}:${String(m).padStart(2,'0')}:${String(s).padStart(2,'0')}`:`${m}:${String(s).padStart(2,'0')}`;};
export function clipProgressMarkup(w){
  const waiting=(state().runtime?.queue?.waiting||[]).length,p=w.analysis_progress;
  let analysis='';
  if(p?.total){
    let action='';
    if(p.state==='analyzing'){
      const elapsed=p.request_started_at?Math.max(0,Math.floor(Date.now()/1000-p.request_started_at)):0;
      action=`Анализ фрагмента ${p.current} из ${p.total} · текущий запрос: ${sourceTime(elapsed)}`;
    }else if(p.state==='waiting')action=`Ожидание модели и свободных ресурсов${p.current?` · фрагмент ${p.current} из ${p.total}`:''}`;
    else if(p.state==='waiting_chatgpt')action='Ожидает поиска через ChatGPT в чате';
    else if(p.state==='failed')action='Анализ остановлен. Завершённые фрагменты сохранены; продолжение начнётся с необработанного.';
    else if(p.state==='completed')action='Анализ завершён';
    else action='Сохранение промежуточных предложений';
    const range=Number.isFinite(p.source_start)&&Number.isFinite(p.source_end)&&p.state==='analyzing'?`<p class="hint">Сейчас анализируется участок исходника ${sourceTime(p.source_start)}–${sourceTime(p.source_end)}.</p>`:'';
    analysis=`<div class="panel clip-analysis-progress"><p><strong>Обработано: ${p.completed} из ${p.total}</strong> · Предложений: ${p.found||0}${p.rejected?` · Отброшено некорректных: ${p.rejected}`:''}</p><progress value="${p.completed}" max="${p.total}" aria-label="Проанализированные фрагменты"></progress><p>${esc(action)}</p>${range}</div>`;
  }else if(w.running&&w.stage==='suggest')analysis='<p class="notice">Модель ищет моменты в расшифровке. Если счётчик фрагментов не появился, этот запуск использует предыдущую версию сервера: предложения появятся после полного анализа.</p>';
  const automatic=w.analysis_provider==='chatgpt'?'<p class="hint">ChatGPT сохраняет предложения через WebMCP. После выбора запустите монтаж отдельно.</p>':w.options?.auto_select?'<p class="hint">Автоматический выбор включён: после анализа система выберет моменты и продолжит монтаж. Промежуточные предложения могут меняться.</p>':'<p class="hint">После анализа выберите моменты, сохраните выбор и продолжите workflow.</p>';
  return `<span class="badge">${esc(statuses[w.status]||w.status)}</span> ${w.running?`Этап: ${esc(stageNames[w.stage]||w.stage)}${waiting?` · В очереди задач: ${waiting}`:''}`:''}${analysis}${automatic}${w.error?`<p class="error-box">${esc(w.error)}</p>`:''}${w.analysis_stale?'<p class="notice">Исходник изменился после скачивания. Повторите распознавание.</p>':''}`;
}
export function updateClipsStatus(){
  const node=document.querySelector('#clip-progress'),w=(state().clip_workflows||[]).find(w=>w.id===location.hash.split('/')[1]);
  if(node&&w){node.innerHTML=clipProgressMarkup(w);document.querySelectorAll('[data-clip-action="run"]').forEach(b=>b.disabled=w.running);}
}
function chatAnalysisPanel(w){
  const job=w.chat_analysis,pending=w.pending_analysis;
  const options=`<label>Поиск моментов<select id="clip-analysis-provider" data-id="${w.id}" ${w.running?'disabled':''}><option value="local" ${w.analysis_provider!=='chatgpt'?'selected':''}>Локальная модель</option><option value="chatgpt" ${w.analysis_provider==='chatgpt'?'selected':''}>ChatGPT · WebMCP</option></select></label>`;
  const task=job?`<p>${job.status==='waiting'?'Ожидает ChatGPT':job.status==='completed'?'Поиск завершён':'Задание отменено'} · ${job.completed}/${job.total} окон</p>${job.status==='waiting'?`<p>Напишите в чате: «Найди интересные моменты для Smart Clips ${esc(w.title)} (${w.id}) через WebMCP».</p><details><summary>Задание</summary><p>${esc(job.prompt)}</p></details><ol>${(job.preview||[]).map(c=>`<li>${esc(c.title)} · ${c.score}/10 (промежуточное)</li>`).join('')}</ol>`:''}${(job.status==='waiting'||pending)?`<button class="btn" data-clip-action="chat-cancel" data-id="${w.id}" data-job="${job.id}">Отменить результат нового поиска</button>`:''}`:'';
  const replacement=pending?`<h3>Новые предложения</h3><p>Прежние клипы сохраняются до применения нового выбора.</p><form id="clip-replace-form" data-clip-form data-id="${w.id}" data-job="${pending.job_id}">${pending.candidates.map(c=>`<fieldset data-candidate="${c.id}"><label><input type="checkbox" name="selected" ${(pending.suggested_ids||[]).includes(c.id)?'checked':''}>${esc(c.title)} · ${c.score}/10</label><p>${esc(c.reason)}</p><label>Начало<input name="start" type="number" value="${c.start}" step="any" required></label><label>Конец<input name="end" type="number" value="${c.end}" step="any" required></label></fieldset>`).join('')}<button class="btn primary">Применить новый выбор</button></form>`:'';
  return `<section class="panel">${options}${task}${replacement}</section>`;
}
function renderOptionsPanel(w){
  return `<section class="panel"><h3>Настройки монтажа</h3><form id="clip-render-options" data-clip-form data-id="${w.id}"><fieldset ${w.running?'disabled':''}><label class="clip-check"><input type="checkbox" name="bouncing_ball" ${w.options?.bouncing_ball!==false?'checked':''}>Bouncing ball</label><label class="clip-check"><input type="checkbox" name="subtitles" ${w.options?.subtitles!==false?'checked':''}>Субтитры</label><p class="hint">Настройки применяются при следующем монтаже. С bouncing ball исходное видео и анимация расположены вплотную.</p><button class="btn" ${w.running?'disabled':''}>Сохранить настройки</button></fieldset></form></section>`;
}
async function saveRenderOptions(form=document.querySelector('#clip-render-options')){
  if(!form)return;
  await ctx.api(`/api/clip-workflows/${form.dataset.id}/render-options`,{bouncing_ball:form.elements.bouncing_ball.checked,subtitles:form.elements.subtitles.checked});
}
function detail(w){
  const a=state().assets.find(a=>a.id===w.source_asset_id),disabled=w.running?'disabled':'';
  return `<a href="#clips">← Smart Clips</a><h1>${esc(w.title)}</h1><section id="clip-progress" aria-live="polite">${clipProgressMarkup(w)}</section>${chatAnalysisPanel(w)}${renderOptionsPanel(w)}
  <div class="draft-actions clip-toolbar">${[['pipeline','Продолжить workflow'],['transcribe','Распознать заново'],['suggest','Найти моменты'],['render','Смонтировать'],['export','Подготовить экспорт']].map(([stage,title])=>`<button class="btn" data-clip-action="run" data-id="${w.id}" data-stage="${stage}" ${disabled}>${title}</button>`).join('')}</div>
  ${a?`<details class="panel"><summary>Исходное видео</summary>${a.file?`<video id="clip-source-preview" src="${ctx.media(a.file)}" controls preload="metadata" style="max-width:100%;max-height:400px"></video>`:''}${sourceActions(a)}</details>`:''}
  <section class="panel"><h3>Предложенные моменты</h3><p class="hint">Измени границы и сохрани выбор перед монтажом. Оценка LLM не является прогнозом просмотров.</p><form id="clip-select-form" data-clip-form data-id="${w.id}">${w.candidates.map(c=>{const selected=w.selected.find(x=>x.id===c.id),v=selected||c;return `<fieldset data-candidate="${c.id}" ${disabled}><label class="clip-check"><input name="selected" type="checkbox" ${selected?'checked':''}>${esc(c.title)} · ${c.score}/10</label><p>${esc(c.hook)}</p><p class="hint">${esc(c.reason)}</p><div class="form-row"><label>Начало, сек<input name="start" type="number" min="0" max="${w.source_duration}" step="0.01" value="${v.start}" required></label><label>Конец, сек<input name="end" type="number" min="0" max="${w.source_duration}" step="0.01" value="${v.end}" required></label></div><button type="button" class="btn small" data-clip-action="preview" data-start="${v.start}" data-end="${v.end}">Прослушать фрагмент</button></fieldset>`;}).join('')||'<p>Сначала запустите поиск моментов.</p>'}${w.candidates.length?`<button class="btn primary" ${disabled}>Сохранить выбор</button>`:''}</form></section>
  <div class="section-toolbar"><h2>Готовые клипы</h2>${w.outputs.length?`<button class="btn" data-clip-action="open-folder" data-id="${w.id}" ${disabled}>Открыть папку с готовыми видео</button>`:''}</div><div class="asset-grid">${w.outputs.map(o=>`<article class="panel"><video src="${ctx.media(o.video)}" controls preload="metadata" class="clip-output"></video><h3>${esc(o.title||w.title)}</h3>${(o.warnings||[]).map(x=>`<p class="hint">${esc(x)}</p>`).join('')}<a class="btn" href="${ctx.media(o.video)}" download>Скачать MP4</a></article>`).join('')||'<p class="hint">Здесь появятся смонтированные видео.</p>'}</div>${w.export_path?`<section class="panel"><h3>Материалы для публикации</h3><p>${esc(w.export_path)}</p><a class="btn" href="/api/clip-workflows/${w.id}/descriptions" download="descriptions.txt">Скачать описания</a></section>`:''}`;
}
function selectionItems(form){return [...form.querySelectorAll('[data-candidate]')].filter(el=>el.querySelector('[name="selected"]').checked).map(el=>({id:el.dataset.candidate,start:Number(el.querySelector('[name="start"]').value),end:Number(el.querySelector('[name="end"]').value)}));}
async function saveSelection(form,requireSelection=false){
  const items=selectionItems(form);
  if(items.some(x=>!Number.isFinite(x.start)||!Number.isFinite(x.end)||x.start>=x.end))throw Error('Начало должно быть раньше конца');
  if(requireSelection&&!items.length)throw Error('Выберите хотя бы один момент для монтажа');
  await ctx.api(`/api/clip-workflows/${form.dataset.id}/select`,{items});
}
export function initClips(context){
  ctx=context;
  window.addEventListener('hashchange',()=>{dirty=false;});
  document.addEventListener('input',e=>{if(e.target.closest('[data-clip-form]'))dirty=true;});
  document.addEventListener('submit',async e=>{
    const f=e.target;if(!f.matches('[data-clip-form]'))return;e.preventDefault();const button=f.querySelector('button:not([type="button"])');if(button)button.disabled=true;
    try{
      const body=Object.fromEntries(new FormData(f));let result;
      if(f.id==='clip-create-form'){
        for(const k of ['min_seconds','max_seconds','max_candidates'])body[k]=Number(body[k]);body.auto_select=f.elements.auto_select.checked;
        if(body.min_seconds>body.max_seconds)throw Error('Минимальная длина больше максимальной');
        result=await ctx.api('/api/clip-workflows',body);dirty=false;location.hash='clip/'+result.id;
      }else if(f.id==='clip-download-form'){
        await ctx.transferVideo('url',body.name||'Исходник Smart Clips',id=>ctx.api('/api/assets/download',{...body,category:'clips',transfer_id:id}));
      }else if(f.id==='clip-replace-form'){
        await ctx.api(`/api/clip-workflows/${f.dataset.id}/chat/apply`,{job_id:f.dataset.job,items:selectionItems(f)});ctx.toast('Новый выбор применён. Запустите монтаж.');
      }else if(f.id==='clip-render-options'){
        await saveRenderOptions(f);ctx.toast('Настройки монтажа сохранены');return;
      }else if(f.id==='clip-select-form'){
        await saveSelection(f);ctx.toast('Выбор сохранён');
      }
      dirty=false;await ctx.refresh();
    }catch(err){ctx.toast(err.message);}finally{if(button?.isConnected)button.disabled=false;}
  });
  document.addEventListener('change',async e=>{
    if(e.target.id==='clip-analysis-provider'){try{await ctx.api(`/api/clip-workflows/${e.target.dataset.id}/chat/provider`,{analysis_provider:e.target.value});dirty=false;await ctx.refresh();}catch(err){ctx.toast(err.message);}return;}
    if(e.target.id!=='clip-upload-file')return;const file=e.target.files[0];if(!file)return;
    try{
      if(file.size>2*1024**3)throw Error('Файл должен быть до 2 ГБ');
      await ctx.transferVideo('file',file.name,async id=>{
        const r=await fetch('/api/assets/upload',{method:'POST',headers:{'X-Studio-Token':state().csrf,'X-Filename':encodeURIComponent(file.name),'X-Category':'clips','X-Transfer-Id':id},body:file});
        const body=await r.json();if(!r.ok)throw Error(body.error);return body;
      });await ctx.refresh();
    }catch(err){ctx.toast(err.message);}
  });
  document.addEventListener('click',async e=>{
    const b=e.target.closest('[data-clip-action]');if(!b||b.disabled)return;const {clipAction:action,id}=b.dataset;
    if(action==='preview'){
      const video=document.querySelector('#clip-source-preview');if(!video){ctx.toast('Скачайте исходник заново для предпросмотра');return;}
      const row=b.closest('[data-candidate]'),start=Number(row.querySelector('[name="start"]').value),end=Number(row.querySelector('[name="end"]').value);
      video.closest('details').open=true;video.currentTime=start;video.ontimeupdate=()=>{if(video.currentTime>=end){video.pause();video.ontimeupdate=null;}};
      video.play().catch(err=>ctx.toast(err.message));return;
    }
    if(action==='delete-permanent'){
      const related=(state().clip_workflows||[]).filter(w=>w.source_asset_id===id),count=related.reduce((n,w)=>n+w.outputs.length,0);
      if(!confirm(`Удалить исходник и все связанные нарезки навсегда?\nWorkflow: ${related.length}. Готовых нарезок: ${count}.\nБудут удалены данные и экспорт внутри tt-factory.`))return;
    }
    b.disabled=true;
    try{
      if(action==='chat-cancel')await ctx.api(`/api/clip-workflows/${id}/chat/cancel`,{job_id:b.dataset.job});
      if(action==='run'){
        if(['render','pipeline'].includes(b.dataset.stage)&&!state().clip_workflows.find(w=>w.id===id)?.pending_analysis){
          const form=document.querySelector('#clip-select-form');
          if(form&&form.dataset.id===id&&state().clip_workflows.find(w=>w.id===id)?.candidates.length){
            await saveSelection(form,b.dataset.stage==='render');
          }
        }
        if(['render','pipeline'].includes(b.dataset.stage))await saveRenderOptions();
        await ctx.api(`/api/clip-workflows/${id}/run`,{stage:b.dataset.stage});
        ctx.toast(b.dataset.stage==='render'?'Монтаж запущен. Готовые выбранные клипы будут использованы повторно.':'Этап запущен');
      }
      if(action==='open-folder'){const result=await ctx.api(`/api/clip-workflows/${id}/open-folder`,{});ctx.toast(result.opened?'Папка с готовыми видео открыта':`Папка с готовыми видео: ${result.path}`);}
      if(action==='delete-file'||action==='delete-permanent'){
        await ctx.api(`/api/clip-sources/${id}/delete`,{mode:action==='delete-file'?'file':'permanent',confirmed:action==='delete-permanent'});
        if(action==='delete-permanent'&&location.hash.startsWith('#clip/'))location.hash='clips';
      }
      if(action==='redownload')await ctx.transferVideo('url','Повторное скачивание',tid=>ctx.api('/api/assets/download',{replace_asset_id:id,transfer_id:tid}));
      dirty=false;await ctx.refresh();
    }catch(err){ctx.toast(action==='open-folder'&&/Маршрут не найден|Файл не найден/.test(err.message)?'Перезапустите tt-factory и обновите страницу, чтобы открыть папку с готовыми видео.':err.message);}finally{if(b.isConnected)b.disabled=false;}
  });
}
