import {projects,projectStatus} from './studio.js';
import {renderProjectRows} from './project_list.js';
import {availableVideos} from './media_picker.js';
let ctx, renderedSignature='';
const dirtyForms=new Set();
const liveMarkup=new WeakMap();
let projectFilter='all', projectSearch='';
export const clipsDirty=()=>dirtyForms.size>0;
const state=()=>ctx.getState();
const esc=v=>ctx.esc(v);
const safeLink=url=>/^https?:\/\//i.test(url||'')?`<a href="${esc(url)}" target="_blank" rel="noreferrer">Оригинал видео ↗</a>`:'';
export function sourceActions(a){
  const related=(state().clip_workflows||[]).filter(w=>w.source_asset_id===a.id),busy=related.some(w=>w.running);
  const disabled=busy?'disabled':'';
  return `<div class="clip-source-actions">${safeLink(a.source_url)}<div class="draft-actions">${a.file&&a.file_state!=='deleting'?`<button type="button" class="btn small" data-clip-action="delete-file" data-id="${a.id}" ${disabled}>Удалить</button>`:`<span class="badge">${a.file_state==='deleting'?'Удаление не завершено':'Исходник удалён'}</span>${a.source_url&&a.file_state!=='deleting'?`<button type="button" class="btn small" data-clip-action="redownload" data-id="${a.id}" ${disabled}>Скачать заново</button>`:''}`}<button type="button" class="btn small clip-danger" data-clip-action="delete-permanent" data-id="${a.id}" ${disabled}>${a.file_state==='deleting'?'Повторить удаление навсегда':'Удалить навсегда'}</button></div><p class="hint">«Удалить» освобождает место и сохраняет нарезки. «Удалить навсегда» удаляет все связанные материалы из tt-factory.</p></div>`;
}
function clipSignature(w){
  if(!w)return '';
  const a=state().assets.find(a=>a.id===w.source_asset_id);
  return JSON.stringify([w.id,w.title,w.status,w.stage,w.running,w.error,w.analysis_stale,w.analysis_progress?.state,w.candidates,w.selected,w.options,w.outputs,w.export_path,w.analysis_provider,w.chat_analysis,w.pending_analysis,a?.name,a?.file,a?.file_state]);
}
export function clipsNeedRender({playing=false,editing=false}={}){
  const w=(state().clip_workflows||[]).find(w=>w.id===location.hash.split('/')[1]);
  const selecting=Boolean(window.getSelection?.()?.toString());
  return !playing&&!editing&&!selecting&&!clipsDirty()&&clipSignature(w)!==renderedSignature;
}
function clipProjectRows(){
  const s=state();
  const list=projects(s).filter(w=>w.type==='clips'&&
    (!projectSearch||w.title.toLowerCase().includes(projectSearch.toLowerCase()))&&
    (projectFilter==='all'||projectStatus(w,s)===projectFilter));
  return renderProjectRows(list,s,esc);
}
export function renderClips(){
  const s=state(),id=location.hash.split('/')[1],w=(s.clip_workflows||[]).find(w=>w.id===id);
  if(location.hash.startsWith('#clip/')){
    renderedSignature=clipSignature(w);
    if(!w)return '<div class="empty">Проект не найден. <a href="#clips">К Smart Clips</a></div>';
    const previous=document.querySelector('.clips-page');
    const expanded=previous?.dataset.project===w.id
      ? new Map([...previous.querySelectorAll('details[id]')].map(node=>[node.id,node.open]))
      : new Map();
    return `<div class="clips-page" data-project="${esc(w.id)}">${detail(w,expanded)}</div>`;
  }
  renderedSignature='';
  const all=projects(s).filter(w=>w.type==='clips');
  const labels={all:'Все',active:'В работе',waiting:'Ожидают',errors:'Ошибки',ready:'Готовые'};
  return `<div class="page-heading"><div><h1>Smart Clips</h1><p>Превратите длинное видео в короткие вертикальные клипы.</p></div><button type="button" class="btn primary" data-clip-action="open-create"><span class="plus">+</span> Новый проект</button></div>
  <div class="section-toolbar"><div class="filter-tabs">${Object.entries(labels).map(([key,label])=>`<button data-clip-filter="${key}" class="${projectFilter===key?'selected':''}">${label} <small>${all.filter(w=>key==='all'||projectStatus(w,s)===key).length}</small></button>`).join('')}</div><label class="search"><input id="clip-project-search" aria-label="Поиск проектов" placeholder="Найти проект…" value="${esc(projectSearch)}"></label></div>
  <div id="clip-project-rows">${clipProjectRows()}</div>${createDialog(s.assets)}`;
}
const sourceTime=value=>{const n=Math.max(0,Math.floor(value)),h=Math.floor(n/3600),m=Math.floor(n/60)%60,s=n%60;return h?`${h}:${String(m).padStart(2,'0')}:${String(s).padStart(2,'0')}`:`${m}:${String(s).padStart(2,'0')}`;};
function createDialog(assets){
  const videos=availableVideos(assets);
  return `<dialog id="clip-create-dialog" aria-labelledby="clip-create-title">
    <div class="dialog-heading"><h2 id="clip-create-title">Новый проект Smart Clips</h2><button type="button" class="icon-btn" data-clip-action="close-create" aria-label="Закрыть">×</button></div>
    ${videos.length?`<form id="clip-create-form" data-clip-form>
      <label>Исходное видео<select name="asset_id" required><option value="">Выберите видео из медиатеки</option>${videos.map(a=>`<option value="${esc(a.id)}">${esc(a.name)}${a.duration?` · ${sourceTime(a.duration)}`:''}</option>`).join('')}</select></label>
      <label>Название проекта<input name="title" maxlength="200" placeholder="По умолчанию — название видео"></label>
      <label>Сколько клипов нужно<input name="max_candidates" type="number" min="1" max="20" value="5" required></label>
      <details class="settings-group"><summary><strong>Дополнительные настройки</strong></summary><div class="settings-group-body">
        <label>Автор исходного видео<input name="source_author" maxlength="200"></label>
        <label>Поиск моментов<select name="analysis_provider"><option value="local">Локальная модель</option><option value="chatgpt">ChatGPT · WebMCP</option></select></label>
        <label>Язык речи<input name="language" value="ru" required></label>
        <label class="clip-check"><input name="auto_select" type="checkbox">Автоматически выбрать моменты</label>
        <p class="hint">При локальном поиске автоматический выбор сразу запускает монтаж. При поиске через ChatGPT монтаж запускается вручную.</p>
      </div></details>
      <div class="dialog-actions"><button type="button" class="btn" data-clip-action="close-create">Отмена</button><button class="btn primary">Создать проект</button></div>
    </form>`:'<p>Сначала добавьте исходное видео в медиатеку.</p><div class="dialog-actions"><a class="btn primary" href="#library">Открыть медиатеку</a></div>'}
  </dialog>`;
}
const clipStages=[
  ['transcribe','≋','Расшифровка'],
  ['suggest','◈','Поиск моментов'],
  ['select','✓','Выбор клипов'],
  ['render','▧','Монтаж'],
  ['export','▤','Экспорт']
];
const runClip=(w,stage,title,style='primary',disabled=false)=>`<button type="button" class="btn ${style}" data-clip-action="run" data-id="${esc(w.id)}" data-stage="${stage}" ${w.running||disabled?'disabled':''}>${title}</button>`;
const jumpTo=(target,title,style='primary')=>`<button type="button" class="btn ${style}" data-clip-action="jump" data-id="${target}">${title}</button>`;
const openFolder=w=>`<button type="button" class="btn primary" data-clip-action="open-folder" data-id="${esc(w.id)}" ${w.running?'disabled':''}>Открыть папку с клипами</button>`;
function clipSteps(w){
  const selected=w.selected||[],outputs=w.outputs||[];
  const rendered=selected.filter(c=>outputs.some(o=>o.id===c.id&&o.video)).length;
  const progress=w.analysis_progress?.state;
  const chat=w.chat_analysis?.status==='waiting';
  const found=!chat&&(!progress||progress==='completed')&&Boolean(w.candidates?.length);
  const transcript=Boolean(w.transcript&&!w.analysis_stale);
  const done=[transcript,transcript&&found,transcript&&found&&selected.length&&!w.pending_analysis,
    transcript&&found&&selected.length&&rendered===selected.length&&!w.pending_analysis,
    transcript&&found&&selected.length&&rendered===selected.length&&!w.pending_analysis&&w.export_path&&w.status==='ready'];
  const active=w.running&&w.stage!=='pipeline'?clipStages.findIndex(([key])=>key===w.stage):done.findIndex(value=>!value);
  return {done,active,rendered};
}
function clipPipeline(w){
  const {done,active,rendered}=clipSteps(w);
  const labels=[done[0]?'Речь распознана':'Речь из видео',w.candidates?.length?`Найдено: ${w.candidates.length}`:'Предложения модели',
    `Выбрано: ${w.selected?.length||0}`,`Готово: ${w.render_progress?.completed??rendered} из ${w.selected?.length||0}`,done[4]?'Файлы готовы':'Видео и описания'];
  return `<div class="pipeline clip-pipeline">${clipStages.map(([key,icon,title],i)=>{
    const current=i===active,complete=done[i]&&!current;
    return `<div class="pipeline-step ${current?'current':complete?'done':''}" ${current?'aria-current="step"':''}><div class="step-title"><span class="step-icon" aria-hidden="true">${complete?'✓':icon}</span>${title}</div><div class="step-meta">${labels[i]}</div></div>`;
  }).join('')}</div>`;
}
export function clipProgressMarkup(w){
  const {done,active}=clipSteps(w),job=w.chat_analysis;
  const card=(index,title,text,actions='',tone='')=>`<div class="next-step ${tone}"><div class="next-step-text">
    <span class="eyebrow">${index<0?'Готово':`Этап ${index+1} из ${clipStages.length} · ${clipStages[index][2]}`}</span>
    <h2>${w.running?'<span class="spin" aria-hidden="true">◌</span> ':''}${title}</h2>${text}
  </div>${actions?`<div class="next-step-actions">${actions}</div>`:''}</div>`;
  const error=w.error?`<p class="error-box">${esc(w.error)}</p>`:'';
  const result=(()=>{
    if(w.running){
      if(w.stage==='pipeline')return card(Math.max(active,0),'Запускаем обработку','<p>Проверяем, какие этапы уже готовы.</p>');
      if(active===0)return card(0,'Распознаём речь','<p>Готовим расшифровку и отмечаем время каждой реплики.</p>');
      if(active===1){
        const next=w.analysis_provider==='chatgpt'?'Дальше: поиск в чате через ChatGPT.':w.options?.auto_select
          ? 'Автоматический выбор включён. При полном запуске после поиска начнётся монтаж.'
          : 'Дальше: выберите моменты для клипов.';
        return card(1,'Ищем интересные моменты',`${analysisProgress(w.analysis_progress)}<p>${next}</p>`);
      }
      if(active===3){
        const p=w.render_progress;
        const progress=p?.total?`<p><strong>Готово: ${p.completed} из ${p.total}</strong>${p.title?` · ${esc(p.title)}`:''}</p><progress value="${p.completed}" max="${p.total}" aria-label="Смонтированные клипы"></progress>`:'';
        return card(3,'Монтируем клипы',`${progress}<p>Дальше: соберём видео и описания в папку экспорта.</p>`);
      }
      return card(4,'Готовим файлы для публикации','<p>Собираем готовые видео и описания в одну папку.</p>');
    }
    if(job?.status==='waiting')return card(1,'Поиск ждёт команды в ChatGPT',
      `<p>Выполнено в чате: ${job.completed} из ${job.total} фрагментов.</p>`,jumpTo('clip-analysis','Открыть задание'),'warn');
    if(w.pending_analysis)return card(2,'Проверьте новые предложения',
      '<p>Прежние клипы сохранятся, пока вы не примените новый выбор.</p>',jumpTo('clip-analysis','Посмотреть предложения'),'warn');
    if(done[4])return card(-1,'Клипы готовы к публикации','<p>Скачайте отдельные видео ниже или откройте общую папку с клипами и описаниями.</p>',openFolder(w),'done');
    if(active===4)return card(4,'Подготовьте файлы','<p>Все выбранные клипы смонтированы. Осталось собрать видео и описания в одну папку.</p>',runClip(w,'export','Подготовить экспорт'));
    const source=state().assets.find(a=>a.id===w.source_asset_id);
    if(!source?.file||['deleted','deleting'].includes(source.file_state))return card(Math.max(active,0),'Исходное видео недоступно',
      '<p>Для нового поиска или монтажа нужен исходный файл.</p>',source?jumpTo('clip-source','Открыть исходник'):'<a class="btn primary" href="#library">Открыть медиатеку</a>','warn');
    if(active===0)return card(0,w.analysis_stale?'Исходное видео изменилось':'Начните с исходного видео',
      '<p>Smart Clips распознает речь и подготовит список интересных моментов.</p>',runClip(w,'pipeline','Начать поиск'));
    if(active===1)return card(1,w.analysis_progress?.state==='failed'?'Продолжите поиск':'Найдите интересные моменты',
      `${w.analysis_progress?.state==='failed'?analysisProgress(w.analysis_progress):'<p>Найдём в расшифровке фрагменты, которые можно превратить в короткие клипы.</p>'}`,
      runClip(w,'pipeline',w.analysis_progress?.state==='failed'?'Продолжить поиск':'Найти моменты'));
    if(active===2)return card(2,'Выберите моменты для клипов',
      '<p>Посмотрите предложения, отметьте нужные и при желании уточните границы.</p>',jumpTo('clip-moments','Перейти к моментам'));
    return card(3,'Смонтируйте выбранные клипы',
      `<p>Выбрано: ${w.selected.length}. После монтажа видео и описания будут готовы к скачиванию.</p>`,runClip(w,'pipeline','Смонтировать клипы'));
  })();
  return error+result;
}
function analysisProgress(p){
  if(!p?.total)return '<p>Готовим расшифровку к поиску моментов.</p>';
  const states={analyzing:`Анализ фрагмента ${p.current} из ${p.total}`,waiting:'Ожидаем доступную модель',
    waiting_chatgpt:'Поиск ждёт выполнения в чате',failed:'Обработанные фрагменты сохранены.',completed:'Поиск завершён',between_windows:'Сохраняем предложения'};
  const range=Number.isFinite(p.source_start)&&Number.isFinite(p.source_end)&&p.state==='analyzing'
    ? ` · ${sourceTime(p.source_start)}–${sourceTime(p.source_end)}`:'';
  return `<p><strong>Обработано: ${p.completed} из ${p.total}</strong> · Предложений: ${p.found||0}</p>
    <progress value="${p.completed}" max="${p.total}" aria-label="Проанализированные фрагменты"></progress>
    <p>${esc(states[p.state]||'Подготовка поиска')}${range}</p>`;
}
export function updateClipsStatus(){
  if(!location.hash.startsWith('#clip/'))return;
  const w=(state().clip_workflows||[]).find(w=>w.id===location.hash.split('/')[1]);
  if(!w)return;
  for(const [selector,markup] of [['#clip-progress',clipProgressMarkup(w)],['#clip-pipeline',clipPipeline(w)]]){
    const node=document.querySelector(selector);
    if(node&&liveMarkup.get(node)!==markup){
      if(node.innerHTML.trim()!==markup.trim())node.innerHTML=markup;
      liveMarkup.set(node,markup);
    }
  }
}
function chatAnalysisPanel(w){
  const job=w.chat_analysis,pending=w.pending_analysis;
  const options=`<label>Поиск моментов<select id="clip-analysis-provider" data-id="${w.id}" ${w.running?'disabled':''}><option value="local" ${w.analysis_provider!=='chatgpt'?'selected':''}>Локальная модель</option><option value="chatgpt" ${w.analysis_provider==='chatgpt'?'selected':''}>ChatGPT · WebMCP</option></select></label>`;
  const task=job?`<div class="review-box"><p>${job.status==='waiting'?'Ожидает ChatGPT':job.status==='completed'?'Поиск завершён':'Задание отменено'} · ${job.completed} из ${job.total} фрагментов</p>${job.status==='waiting'?`<p>Напишите в чате: «Найди интересные моменты для Smart Clips ${esc(w.title)} (${w.id}) через WebMCP».</p><details id="clip-chat-prompt"><summary>Показать задание</summary><p>${esc(job.prompt)}</p></details>${job.preview?.length?`<ol>${job.preview.map(c=>`<li>${esc(c.title)} · ${c.score}/10 (предварительно)</li>`).join('')}</ol>`:''}`:''}${(job.status==='waiting'||pending)?`<button class="btn" data-clip-action="chat-cancel" data-id="${w.id}" data-job="${job.id}" ${w.running?'disabled':''}>${pending?'Отклонить новые предложения':'Отменить задание'}</button>`:''}</div>`:'';
  const replacement=pending?`<h3>Новые предложения</h3><p>Прежние клипы сохраняются до применения нового выбора.</p><form id="clip-replace-form" data-clip-form data-id="${w.id}" data-job="${pending.job_id}">${pending.candidates.map(c=>`<fieldset class="clip-candidate" data-candidate="${c.id}"><label><input type="checkbox" name="selected" ${(pending.suggested_ids||[]).includes(c.id)?'checked':''}>${esc(c.title)} · ${c.score}/10</label><p>${esc(c.reason)}</p>${candidateBounds(c,w.source_duration)}</fieldset>`).join('')}<button class="btn primary">Применить новый выбор</button></form>`:'';
  return options+task+replacement;
}
function renderOptionsPanel(w){
  return `<form id="clip-render-options" data-clip-form data-id="${w.id}"><fieldset ${w.running?'disabled':''}>
    <label class="clip-check"><input type="checkbox" name="subtitles" ${w.options?.subtitles!==false?'checked':''}>Субтитры</label>
    <label class="clip-check"><input type="checkbox" name="bouncing_ball" ${w.options?.bouncing_ball!==false?'checked':''}>Bouncing ball <span class="hint">· анимация под видео</span></label>
    <label>Вид анимации<select name="ball_style"><option value="rings" ${w.options?.ball_style!=='infection'?'selected':''}>Разрушение колец</option><option value="infection" ${w.options?.ball_style==='infection'?'selected':''}>Заражение</option></select></label>
    <p class="hint">Изменения применятся при следующем монтаже. Чтобы обновить готовые клипы, нажмите «Перемонтировать» в разделе «Этапы по отдельности».</p>
    <button class="btn" ${w.running?'disabled':''}>Сохранить настройки</button>
  </fieldset></form>`;
}
async function saveRenderOptions(form=document.querySelector('#clip-render-options')){
  if(!form)return;
  await ctx.api(`/api/clip-workflows/${form.dataset.id}/render-options`,{bouncing_ball:form.elements.bouncing_ball.checked,subtitles:form.elements.subtitles.checked,ball_style:form.elements.ball_style?.value||'rings'});
}
function outputMedia(output){
  const url=ctx.media(output.video),revision=output.render_revision||output.fingerprint;
  return revision?`${url}${url.includes('?')?'&':'?'}v=${encodeURIComponent(revision)}`:url;
}
function detail(w,expanded){
  const source=state().assets.find(a=>a.id===w.source_asset_id);
  const {done}=clipSteps(w);
  const outputs=w.outputs.filter(o=>o.video);
  const group=(id,title,hint,body,initial=false)=>`<details id="${id}" class="settings-group" ${(expanded.get(id)??initial)?'open':''}>
    <summary><strong>${title}</strong><span>${hint}</span></summary><div class="settings-group-body">${body}</div>
  </details>`;
  const sourceDetails=source?`${source.file?`<video id="clip-source-preview" src="${ctx.media(source.file)}" controls playsinline preload="none"></video>${w.candidates.length?jumpTo('clip-moments','К списку моментов','small'):''}`:''}${sourceActions(source)}`:'<p class="hint">Исходное видео отсутствует в медиатеке.</p>';
  const chatOpen=Boolean(w.pending_analysis||w.chat_analysis?.status==='waiting');
  const advanced=[
    source?.file?runClip(w,'transcribe','Распознать заново',''): '',
    source?.file?runClip(w,'suggest','Повторить поиск',''): '',
    source?.file&&done[2]?runClip(w,'render','Перемонтировать',''): '',
    outputs.length?runClip(w,'export','Обновить экспорт',''): ''
  ].filter(Boolean).join('');
  return `<div class="detail-nav"><a href="#clips">Smart Clips</a><span>/</span>${esc(w.title)}</div>
  <div class="page-heading"><div><h1>${esc(w.title)}</h1><p>${source?`${esc(source.name)} · `:''}${w.source_duration?`${sourceTime(w.source_duration)} · `:''}Готовых клипов: ${outputs.length}</p></div></div>
  <section id="clip-progress" aria-live="polite">${clipProgressMarkup(w)}</section>
  <div id="clip-pipeline" class="workflow-card">${clipPipeline(w)}</div>
  <div class="detail-grid clip-detail-grid">
    <div>
      ${outputs.length?outputPanel(w,outputs,done[4]):''}
      ${momentPanel(w,Boolean(source?.file),expanded)}
    </div>
    <aside aria-label="Настройки проекта">
      ${group('clip-source','Исходное видео',source?esc(source.name):'Медиатека',sourceDetails)}
      ${group('clip-analysis','Поиск и ChatGPT',w.analysis_provider==='chatgpt'?'ChatGPT · WebMCP':'Локальная модель',chatAnalysisPanel(w),chatOpen)}
      ${group('clip-montage','Настройки монтажа','Субтитры и анимация',renderOptionsPanel(w))}
      ${advanced?group('clip-advanced','Этапы по отдельности','Повтор запуска или обновление файлов',`<div class="draft-actions">${advanced}</div>`):''}
    </aside>
  </div>`;
}
function outputPanel(w,outputs,exported){
  return `<section class="panel"><div class="section-toolbar"><h2>Готовые клипы</h2>${exported?`<a class="btn small" href="/api/clip-workflows/${esc(w.id)}/descriptions" download="descriptions.txt">Скачать описания</a>`:''}</div>
    <div class="clip-output-grid">${outputs.map(o=>`<article class="clip-output-card">
      <video src="${outputMedia(o)}" controls playsinline preload="none" class="clip-output"></video>
      <div><h3>${esc(o.title||w.title)}</h3>${(o.warnings||[]).map(x=>`<p class="hint">${esc(x)}</p>`).join('')}<a class="btn small" href="${outputMedia(o)}" download>Скачать MP4</a></div>
    </article>`).join('')}</div>
  </section>`;
}
function momentPanel(w,sourceAvailable,expanded){
  const {done}=clipSteps(w);
  const locked=w.running||!done[1]||Boolean(w.pending_analysis);
  const canRender=!locked&&sourceAvailable;
  const cards=w.candidates.map(c=>{
    const saved=w.selected.find(selected=>selected.id===c.id),v=saved||c;
    const boundsId=`clip-bounds-${esc(c.id)}`;
    const ranges=v.segments||[v];
    const seconds=ranges.reduce((total,s)=>total+s.end-s.start,0);
    return `<fieldset class="clip-candidate" data-candidate="${esc(c.id)}" ${locked?'disabled':''}>
      <label class="clip-check clip-candidate-title"><input name="selected" type="checkbox" ${saved?'checked':''}><span>${esc(c.title)}</span></label>
      <p class="clip-moment-meta">${sourceTime(v.start)}–${sourceTime(v.end)} · ${Math.round(seconds)} с${ranges.length>1?` · Склейка из ${ranges.length} фрагментов`:''} <span class="badge" title="Оценка модели">${c.score}/10</span></p>
      ${c.hook?`<div class="clip-candidate-text">${esc(c.hook)}</div>`:''}
      ${c.reason?`<p class="hint clip-candidate-reason">${esc(c.reason)}</p>`:''}
      ${sourceAvailable?'<button type="button" class="btn small" data-clip-action="preview">Посмотреть фрагмент</button>':''}
      <details class="clip-bounds" id="${boundsId}" ${expanded.get(boundsId)?'open':''}><summary>Уточнить границы</summary>${candidateBounds(v,w.source_duration)}</details>
    </fieldset>`;
  }).join('');
  return `<section id="clip-moments" class="panel" tabindex="-1">
    <div class="section-toolbar"><h2>Предложенные моменты</h2>${cards?`<span class="badge" id="clip-selected-count">Выбрано: ${w.selected.length} из ${w.candidates.length}</span>`:''}</div>
    ${cards?`<p class="hint">${w.pending_analysis?'Сначала примените или отклоните новые предложения в разделе «Поиск и ChatGPT».':w.running?'Редактирование будет доступно после завершения текущего этапа.':locked?'Чтобы редактировать моменты, сначала завершите поиск.':'Отметьте моменты для монтажа. Оценка модели помогает сравнить варианты.'}</p>
    <form id="clip-select-form" data-clip-form data-id="${esc(w.id)}">
      ${cards}
      ${locked?'':`<div class="draft-actions"><button class="btn">Сохранить выбор</button>${canRender?runClip(w,'render','Сохранить и смонтировать','primary',!w.selected.length):''}</div>`}
    </form>`:'<p class="hint">После поиска здесь появятся фрагменты с таймкодами и предпросмотром.</p>'}
  </section>`;
}
function candidateBounds(candidate, duration){
  const segments=candidate.segments;
  if(segments?.length)return `<div class="clip-cut-list"><p class="hint">Склейка · ${segments.length} фрагмента · ${segments.reduce((sum,s)=>sum+s.end-s.start,0).toFixed(1)} с</p>${segments.map((s,i)=>`<div class="form-row" data-clip-segment><label>Фрагмент ${i+1} · начало, сек<input name="segment-start" type="number" min="0" max="${duration}" step="0.01" value="${s.start}" required></label><label>Конец, сек<input name="segment-end" type="number" min="0" max="${duration}" step="0.01" value="${s.end}" required></label></div>`).join('')}</div>`;
  return `<div class="form-row"><label>Начало, сек<input name="start" type="number" min="0" max="${duration}" step="0.01" value="${candidate.start}" required></label><label>Конец, сек<input name="end" type="number" min="0" max="${duration}" step="0.01" value="${candidate.end}" required></label></div>`;
}
function selectionItems(form){
  return [...form.querySelectorAll('[data-candidate]')].filter(el=>el.querySelector('[name="selected"]').checked).map(el=>{
    const segments=[...(el.querySelectorAll?.('[data-clip-segment]')||[])].map(row=>({
      start:Number(row.querySelector('[name="segment-start"]').value),end:Number(row.querySelector('[name="segment-end"]').value)}));
    return {id:el.dataset.candidate,
      start:segments.length?segments[0].start:Number(el.querySelector('[name="start"]').value),
      end:segments.length?segments.at(-1).end:Number(el.querySelector('[name="end"]').value),
      ...(segments.length?{segments}:{})};
  });
}

async function saveSelection(form,requireSelection=false){
  const items=selectionItems(form);
  if(items.some(x=>!Number.isFinite(x.start)||!Number.isFinite(x.end)||x.start>=x.end))throw Error('Начало должно быть раньше конца');
  if(requireSelection&&!items.length)throw Error('Выберите хотя бы один момент для монтажа');
  await ctx.api(`/api/clip-workflows/${form.dataset.id}/select`,{items});
}
export function initClips(context){
  ctx=context;
  window.addEventListener('hashchange',()=>dirtyForms.clear());
  document.addEventListener('close',e=>{
    if(e.target.id==='clip-create-dialog')dirtyForms.delete('clip-create-form');
  },true);
  document.addEventListener('input',e=>{
    if(e.target.id==='clip-project-search'){
      projectSearch=e.target.value;
      document.querySelector('#clip-project-rows').innerHTML=clipProjectRows();
    }
    const form=e.target.closest('[data-clip-form]');
    if(form)dirtyForms.add(form.id);
    if(form?.id==='clip-select-form'&&e.target.name==='selected'){
      const count=document.querySelector('#clip-selected-count');
      const selected=form.querySelectorAll('[name="selected"]:checked').length;
      if(count)count.textContent=`Выбрано: ${selected} из ${form.querySelectorAll('[name="selected"]').length}`;
      const render=form.querySelector('[data-stage="render"]');
      if(render)render.disabled=selected===0;
    }
  });
  document.addEventListener('submit',async e=>{
    const f=e.target;if(!f.matches('[data-clip-form]'))return;e.preventDefault();const button=f.querySelector('button:not([type="button"])');if(button)button.disabled=true;
    try{
      const body=Object.fromEntries(new FormData(f));let result;
      if(f.id==='clip-create-form'){
        body.max_candidates=Number(body.max_candidates);body.auto_select=f.elements.auto_select.checked;
        result=await ctx.api('/api/clip-workflows',body);document.querySelector('#clip-create-dialog')?.close();location.hash='clip/'+result.id;
      }else if(f.id==='clip-download-form'){
        await ctx.transferVideo('url',body.name||'Исходник Smart Clips',id=>ctx.api('/api/assets/download',{...body,transfer_id:id}));
      }else if(f.id==='clip-replace-form'){
        await ctx.api(`/api/clip-workflows/${f.dataset.id}/chat/apply`,{job_id:f.dataset.job,items:selectionItems(f)});ctx.toast('Новый выбор применён. Запустите монтаж.');
      }else if(f.id==='clip-render-options'){
        await saveRenderOptions(f);ctx.toast('Настройки монтажа сохранены');
      }else if(f.id==='clip-select-form'){
        await saveSelection(f);ctx.toast('Выбор сохранён');
      }
      dirtyForms.delete(f.id);
      await ctx.refresh(!clipsDirty());
    }catch(err){ctx.toast(err.message);}finally{if(button?.isConnected)button.disabled=false;}
  });
  document.addEventListener('change',async e=>{
    if(e.target.id==='clip-analysis-provider'){try{await ctx.api(`/api/clip-workflows/${e.target.dataset.id}/chat/provider`,{analysis_provider:e.target.value});await ctx.refresh(!clipsDirty());}catch(err){ctx.toast(err.message);}return;}
    if(e.target.id!=='clip-upload-file')return;const file=e.target.files[0];if(!file)return;
    try{
      if(file.size>5*1024**3)throw Error('Файл должен быть до 5 ГБ');
      await ctx.transferVideo('file',file.name,async id=>{
        const r=await fetch('/api/assets/upload',{method:'POST',headers:{'X-Studio-Token':state().csrf,'X-Filename':encodeURIComponent(file.name),'X-Transfer-Id':id},body:file});
        const body=await r.json();if(!r.ok)throw Error(body.error);return body;
      });await ctx.refresh();
    }catch(err){ctx.toast(err.message);}
  });
  document.addEventListener('click',async e=>{
    const filterButton=e.target.closest('[data-clip-filter]');
    if(filterButton){
      projectFilter=filterButton.dataset.clipFilter;
      document.querySelectorAll('[data-clip-filter]').forEach(button=>button.classList.toggle('selected',button===filterButton));
      document.querySelector('#clip-project-rows').innerHTML=clipProjectRows();return;
    }
    const b=e.target.closest('[data-clip-action]');if(!b||b.disabled)return;const {clipAction:action,id}=b.dataset;
    if(action==='open-create'){
      document.querySelector('#clip-create-dialog').showModal();return;
    }
    if(action==='close-create'){
      document.querySelector('#clip-create-dialog').close();return;
    }
    if(action==='jump'){
      const target=document.getElementById(id);
      if(target instanceof HTMLDetailsElement)target.open=true;
      (target?.querySelector(':scope > summary')||target)?.focus({preventScroll:true});
      target?.scrollIntoView({block:'start'});
      return;
    }
    if(action==='preview'){
      const video=document.querySelector('#clip-source-preview');if(!video){ctx.toast('Скачайте исходник заново для предпросмотра');return;}
      const row=b.closest('[data-candidate]');
      const segments=[...row.querySelectorAll('[data-clip-segment]')].map(part=>({
        start:Number(part.querySelector('[name="segment-start"]').value),end:Number(part.querySelector('[name="segment-end"]').value)}));
      const ranges=segments.length?segments:[{start:Number(row.querySelector('[name="start"]').value),end:Number(row.querySelector('[name="end"]').value)}];
      if(ranges.some(r=>!Number.isFinite(r.start)||!Number.isFinite(r.end)||r.start<0||r.end<=r.start)){
        ctx.toast('Проверьте границы: конец должен быть после начала.');return;
      }
      let index=0;
      video.closest('details').open=true;video.currentTime=ranges[0].start;
      video.scrollIntoView({block:'nearest'});
      video.ontimeupdate=()=>{
        if(video.currentTime>=ranges[index].end){
          if(++index<ranges.length)video.currentTime=ranges[index].start;
          else{video.pause();video.ontimeupdate=null;}
        }
      };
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
        const stage=b.dataset.stage,w=state().clip_workflows.find(w=>w.id===id);
        if(!w||w.running)return;
        const resetsOutputs=stage==='transcribe'||(stage==='suggest'&&w.analysis_provider!=='chatgpt');
        if(resetsOutputs&&(w.selected.length||w.outputs.length)&&!confirm('Текущий выбор и готовые клипы будут сброшены. Продолжить?'))return;
        if(!w.pending_analysis&&(stage==='render'||(stage==='pipeline'&&clipSteps(w).done[1]))){
          const form=document.querySelector('#clip-select-form');
          if(form&&form.dataset.id===id&&w.candidates.length&&(stage==='render'||dirtyForms.has(form.id))){
            await saveSelection(form,stage==='render'||clipSteps(w).done[2]);
            dirtyForms.delete(form.id);
          }
        }
        if(['render','pipeline'].includes(stage)){
          await saveRenderOptions();
          dirtyForms.delete('clip-render-options');
        }
        await ctx.api(`/api/clip-workflows/${id}/run`,{stage});
        ctx.toast(stage==='render'?'Монтаж запущен. Экспорт обновится автоматически.':'Этап запущен');
      }
      if(action==='open-folder'){const result=await ctx.api(`/api/clip-workflows/${id}/open-folder`,{});ctx.toast(result.opened?'Папка с готовыми видео открыта':`Папка с готовыми видео: ${result.path}`);}
      if(action==='delete-file'||action==='delete-permanent'){
        await ctx.api(`/api/clip-sources/${id}/delete`,{mode:action==='delete-file'?'file':'permanent',confirmed:action==='delete-permanent'});
        if(action==='delete-permanent'&&location.hash.startsWith('#clip/'))location.hash='clips';
      }
      if(action==='redownload')await ctx.transferVideo('url','Повторное скачивание',tid=>ctx.api('/api/assets/download',{replace_asset_id:id,transfer_id:tid}));
      if(action==='chat-cancel')dirtyForms.delete('clip-replace-form');
      if(action==='run'){
        dirtyForms.clear();
        await ctx.refresh();
      }else await ctx.refresh(!clipsDirty());
    }catch(err){ctx.toast(action==='open-folder'&&/Маршрут не найден|Файл не найден/.test(err.message)?'Перезапустите tt-factory и обновите страницу, чтобы открыть папку с готовыми видео.':err.message);}finally{if(b.isConnected)b.disabled=false;}
  });
}
