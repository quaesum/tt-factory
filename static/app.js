import {projects,projectStatus,projectVideoCount,updateNavigation,stopMedia,installMediaLifecycle,shouldPoll} from './studio.js';
import {clipChatTools} from './clip_tools.js';
import {renderProjectRows,initProjectDeletion} from './project_list.js';
import { renderClips, initClips, clipsDirty, clipsNeedRender, sourceActions, updateClipsStatus } from './clips.js';
import { runtimePanel, initRuntime, runtimeDirty, updateRuntime } from './runtime.js';
const $ = (s, root = document) => root.querySelector(s);
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const main = $('#main');
let state = {workflows:[], assets:[], settings:{}, dependencies:{}};
let filter = 'all', search = '', toastTimer, pollBusy = false, selectedPart = null;
const localTransfers = new Map();
const materialFolders = new Map();
const inspectedMetadata = new Map();
function metadataInspection(id){const result=inspectedMetadata.get(id);return !result?'':result.items.map(item=>`<details><summary>Часть ${item.part} · ${item.kind==='video'?'Видео':'Обложка'}</summary><pre style="white-space:pre-wrap;overflow-wrap:anywhere">${esc(JSON.stringify(item.tags,null,2))}</pre></details>`).join('')||'<p>Готовых видео и обложек пока нет.</p>';}
function materialFolderResult(id){const result=materialFolders.get(id);return result?`<p>${esc(result.error||'Папка материалов подготовлена.')}</p><label>Путь к папке<input readonly value="${esc(result.path)}"></label>`:'';}
const pendingTransfer = t => !['ready','failed','cancelled'].includes(t.status);
const transferId = () => [...crypto.getRandomValues(new Uint8Array(8))].map(x=>x.toString(16).padStart(2,'0')).join('');
const byteSize = n => n >= 1024**3 ? `${(n/1024**3).toFixed(2)} ГБ` : n >= 1024**2 ? `${(n/1024**2).toFixed(1)} МБ` : `${Math.round(n/1024)} КБ`;
function libraryTransfers() {
  const list = new Map([...localTransfers.values()].map(t=>[t.id,t]));
  for(const t of state.transfers || []) list.set(t.id,t);
  return [...list.values()].sort((a,b)=>b.created-a.created);
}
function transferError(message) {
  return String(message||'').includes('No such file or directory')
    ? 'Источник не передал видеофайл. Проверьте ссылку, доступность видео и ограничение размера 2 ГБ.'
    : message||'Повторите загрузку';
}
function transferMarkup() {
  const labels={preparing:'Подготовка ссылки',uploading:'Загрузка файла',downloading:'Скачивание видео',checking:'Проверка видео',ready:'Добавлено в медиатеку',failed:'Ошибка загрузки',cancelling:'Останавливаем скачивание',cancelled:'Скачивание остановлено'};
  return libraryTransfers().map(t=>{
    const done=t.status==='ready',failed=t.status==='failed',cancelled=t.status==='cancelled';
    const percent=done?100:t.total?Math.min(100,Math.floor((t.downloaded||0)/t.total*100)):null;
    const details=[t.total?`${byteSize(t.downloaded||0)} из ${byteSize(t.total)}`:t.downloaded?byteSize(t.downloaded):'',t.speed?`${byteSize(t.speed)}/с`:'',t.eta!=null?`Осталось ${duration(t.eta)}`:''].filter(Boolean).join(' · ');
    return `<article class="transfer-card ${done?'ready':failed?'failed':''}"><div class="transfer-heading"><strong>${esc(t.name)}</strong><span class="badge ${done?'green':failed?'red':'purple'}">${esc(labels[t.status]||t.status)}${percent!=null&&!done&&!failed&&!cancelled&&t.status!=='checking'?` · ${percent}%`:''}</span></div>${!failed&&!cancelled?`<progress max="100" ${percent!=null?`value="${percent}"`:''} aria-label="${esc(t.name)}: ${esc(labels[t.status])}"></progress>`:''}<p>${cancelled?'Недокачанные файлы удалены. Можно скачать видео заново.':failed?esc(transferError(t.error)):t.status==='checking'?'Файл передан. Проверяем видеодорожку и длительность…':esc(details||'Ожидаем данные от источника…')}</p>${t.kind==='url'&&pendingTransfer(t)?`<button type="button" class="btn small" data-action="cancel-download" data-id="${t.id}" ${t.status==='cancelling'?'disabled':''}>${t.status==='cancelling'?'Останавливаем…':'Остановить скачивание'}</button>`:''}</article>`;
  }).join('');
}
function updateLibraryTransfers() {
  const node=$('#library-transfers');if(!node)return;
  node.innerHTML=transferMarkup();
  const uploading=libraryTransfers().some(t=>t.kind==='file'&&pendingTransfer(t));
  const downloading=libraryTransfers().some(t=>t.kind==='url'&&pendingTransfer(t));
  const upload=$('[data-action="choose-file"]'),download=$('#download-form button');
  if(upload){upload.disabled=uploading;upload.textContent=uploading?'Загрузка файла…':'Выбрать файл';}
  if(download){download.disabled=downloading||!state.dependencies['yt-dlp'];download.textContent=downloading?'Скачивание…':'Скачать в медиатеку';}
}
function uploadVideo(file, category, tid) {
  return new Promise((resolve,reject)=>{
    const xhr=new XMLHttpRequest();
    xhr.open('POST','/api/assets/upload');
    xhr.setRequestHeader('X-Studio-Token',state.csrf);
    xhr.setRequestHeader('X-Filename',encodeURIComponent(file.name));
    xhr.setRequestHeader('X-Category',category);
    xhr.setRequestHeader('X-Transfer-Id',tid);
    xhr.upload.onprogress=e=>{const t=localTransfers.get(tid);if(t){t.downloaded=e.loaded;t.total=e.lengthComputable?e.total:file.size;if(e.lengthComputable&&e.loaded>=e.total)t.status='checking';updateLibraryTransfers();}};
    xhr.onload=()=>{try{const result=JSON.parse(xhr.responseText);if(xhr.status>=200&&xhr.status<300)resolve(result);else reject(new Error(result.error||'Не удалось загрузить видео'));}catch(err){reject(err);}};
    xhr.onerror=()=>reject(new Error('Соединение прервано. Проверьте статус загрузки перед повтором.'));
    xhr.onabort=()=>reject(new Error('Загрузка прервана'));
    xhr.send(file);
  });
}
async function transferVideo(kind, name, action) {
  const id=transferId();
  localTransfers.set(id,{id,name,kind,status:kind==='file'?'uploading':'preparing',downloaded:0,total:null,created:Date.now()/1000});
  updateLibraryTransfers();
  try {
    const asset=await action(id);
    Object.assign(localTransfers.get(id),{status:'ready',asset_id:asset.id});
    await refresh(false);
    if(location.hash==='#library') route();
    return asset;
  } catch(err) {
    try{await refresh(false);}catch{}
    const stopped=state.transfers?.find(t=>t.id===id)?.status==='cancelled';
    Object.assign(localTransfers.get(id),{status:stopped?'cancelled':'failed',error:stopped?'':err.message});
    updateLibraryTransfers();
    throw err;
  }
}
const stages = [['generate','✧','История'],['speech','≋','Озвучка'],['check','◈','Проверка'],['render','▧','Монтаж'],['export','▤','Экспорт']];
const plural = (n,one,few,many) => n%100>=11&&n%100<=14?many:n%10===1?one:n%10>=2&&n%10<=4?few:many;
const category = c => c === 'clips' ? 'Исходник Smart Clips' : c === 'repair' ? 'Восстановление косметики' : 'Распаковка косметики';
const time = t => new Date(t * 1000).toLocaleTimeString('ru', {hour:'2-digit',minute:'2-digit'});
const date = t => new Date(t * 1000).toLocaleDateString('ru', {day:'numeric',month:'short'});
const duration = d => `${Math.floor(d / 60)}:${String(Math.floor(d % 60)).padStart(2,'0')}`;
const currentWorkflow = () => state.workflows.find(w => w.id === location.hash.split('/')[1]);
const media = f => `/media/${encodeURIComponent(f)}`;
function toast(message) { const node = $('#toast'); node.textContent = message; node.classList.add('show'); clearTimeout(toastTimer); toastTimer = setTimeout(() => node.classList.remove('show'), 6500); }
async function api(path, body) {
  const response = await fetch(path, body === undefined ? {} : {method:'POST',headers:{'Content-Type':'application/json','X-Studio-Token':state.csrf},body:JSON.stringify(body)});
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || 'Ошибка запроса');
  return result;
}
let stateRefreshVersion=0;
async function refresh(render = true) {
  const version=++stateRefreshVersion;
  const next=await api('/api/state');
  if(version!==stateRefreshVersion)return state;
  state=next;updateNavigation(state,document);if(render)route();return state;
}
function countStage(w, s) { if(s==='generate'&&!w.parts.length)return (w.generation_drafts||[]).length;if(s==='export')s='draft';return w.parts.filter(p => s === 'generate' ? (!p.timing||p.timing.status==='ok') : s === 'speech' ? p.audio : s === 'check' ? p.check?.approved : s === 'render' ? p.video : p.draft).length; }
function stageDone(w,key) { return w.count>0 && w.parts.length===w.count && countStage(w,key)===w.count; }
function workflowComplete(w) { return stages.every(([key])=>stageDone(w,key)) && Boolean(w.creation_export); }
function continueButton(w) { return workflowComplete(w)?'':`<button class="btn primary" data-action="run" data-id="${w.id}" data-stage="pipeline" ${w.running?'disabled':''}>${w.running?'<span class="spin">◌</span> В работе':'▷ Продолжить'}</button>`; }
function stageControls(w) {
  return stages.map(([key,icon,title])=>{const done=stageDone(w,key);return `<div class="stage-control"><button class="btn ${done?'stage-complete':''}" data-action="run" data-id="${w.id}" data-stage="${key}" ${w.running||done||(key==='generate'&&w.parts.length)?'disabled':''}>${done?'✓':icon} ${title}</button>${done&&['speech','render'].includes(key)?`<button class="btn small stage-repeat" data-action="repeat-stage" data-id="${w.id}" data-stage="${key}" aria-label="${key==='speech'?'Повторить озвучку':'Повторить монтаж'}" ${w.running?'disabled':''} title="Повторить">↻</button>`:''}</div>`;}).join('');
}

function textTiming(w,value) {
  const words=(value.replace(/\[[^\]\r\n]{1,100}\]/g,'').match(/[\p{L}\p{N}]+(?:[-’'][\p{L}\p{N}]+)*/gu)||[]).length;
  const limits=w.story_limits||{min_words:Math.ceil(w.seconds*2.2*.85),max_words:Math.floor(w.seconds*2.2*1.15),words_per_minute:132};
  return {...limits,words,estimated_seconds:Math.round(words/limits.words_per_minute*60),status:words<limits.min_words?'short':words>limits.max_words?'long':'ok'};
}
function timingMarkup(w,value) {
  const t=textTiming(w,value);
  return `<span class="${t.status==='ok'?'muted':'length-warning'}">${t.words} ${plural(t.words,'слово','слова','слов')} · ≈${t.estimated_seconds} с / цель ${w.seconds} с${t.status!=='ok'?` · ${t.status==='short'?'Текст слишком короткий':'Текст слишком длинный'}`:''}</span><small>Нужно ${t.min_words}–${t.max_words} слов при оценочном темпе ${Math.round(t.words_per_minute)} слов/мин. Точная длительность станет известна после озвучки.</small>`;
}
function storyLengthNotice(w) {
  const bad=w.parts.filter(p=>textTiming(w,p.text).status!=='ok');
  if(!bad.length)return '';
  return `<div class="notice"><strong>Объём ${bad.length} ${plural(bad.length,'части','частей','частей')} не соответствует длительности.</strong><p>Для ~${w.seconds} с в каждой части нужно ${textTiming(w,'').min_words}–${textTiming(w,'').max_words} слов. Исправление перепишет только части с неподходящей длиной и сбросит их озвучку и монтаж. Исходные тексты сохраняются в истории изменений.</p><button class="btn purple" data-action="run" data-id="${w.id}" data-stage="repair_story" ${w.running?'disabled':''}>Исправить длину частей</button></div>`;
}
const previewSample='Я вернулась домой немного раньше обычного и поставила чайник. За окном начинался дождь. В комнате было тихо, но вдруг кто-то осторожно постучал в дверь. Я подошла ближе и услышала знакомый голос: кажется, эта история только начинается.';
function voiceResult(v) {
  const labels={reference_ready:'Образец сохранён',running:'Создаётся пробная озвучка',ready:'Голос готов',failed:'Ошибка озвучки'};
  return `${badge(v.status==='ready'?'green':v.status==='failed'?'orange':'purple',labels[v.status]||v.status)}${v.audition?`<p class="hint">${v.audition.status==='approved'?'Разговорная подача одобрена после прослушивания.':'Пробный голос: оцените естественность, ударения и тембр по записи ниже.'}</p>`:''}${v.progress&&v.status==='running'?`<p class="hint">${esc(v.progress.message)}</p>`:''}${v.error?`<div class="error-box">${esc(v.error)}</div>`:''}${v.preview?`<audio controls preload="metadata" src="${media(v.preview.audio)}"></audio><p class="hint">Проба: ${v.preview.duration.toFixed(1)} с · оценочный темп ${v.words_per_minute} слов/мин</p>`:''}`;
}
function voiceCards() {
  return (state.voices||[]).map(v=>`<article class="panel voice-card"><div class="section-toolbar"><h3 style="margin:0">${esc(v.name)}</h3><span class="badge">Base 1.7B</span></div><p class="hint">Образец ${v.reference_seconds.toFixed(1)} с · WAV, 24 кГц, моно</p><details><summary>Образец и расшифровка</summary><audio controls preload="metadata" src="${media(v.reference_file)}"></audio><p class="hint">${esc(v.reference_text)}</p></details><button class="btn small" data-action="create-with-voice" data-voice="${v.id}" ${v.status==='running'&&!v.preview?'disabled':''}>Создать workflow с этим голосом</button><div id="voice-result-${v.id}" class="voice-result">${voiceResult(v)}</div><form class="voice-preview-form" data-voice="${v.id}"><label>Текст пробной озвучки<textarea name="text" rows="4" required maxlength="1200">${esc(v.preview?.text||previewSample)}</textarea></label><button class="btn purple" ${v.status==='running'?'disabled':''}>${v.status==='running'?'Озвучиваем…':'Создать пробную озвучку'}</button></form></article>`).join('')||'<div class="empty"><h3>Ваш первый голос</h3>Добавьте образец речи и его точную расшифровку. Qwen Base создаст пробную озвучку с этим голосом.</div>';
}
function updateVoices() {
  for(const v of state.voices||[]) {
    const result=$(`#voice-result-${v.id}`);if(result){const signature=JSON.stringify([v.status,v.error,v.preview,v.words_per_minute,v.progress?.message]);if(result.dataset.signature!==signature){stopMedia(result);result.innerHTML=voiceResult(v);result.dataset.signature=signature;}}
    const create=$(`[data-action="create-with-voice"][data-voice="${v.id}"]`);if(create)create.disabled=v.status==='running'&&!v.preview;
    const button=$(`.voice-preview-form[data-voice="${v.id}"] button`);if(button){button.disabled=v.status==='running';button.textContent=v.status==='running'?'Озвучиваем…':'Создать пробную озвучку';}
  }
}
function voicesPage() {
  return `${heading('Голоса озвучки','Создавайте голоса по аудиообразцу в Qwen3-TTS Base 1.7B.')}<div class="settings-grid"><section class="panel"><h3>Новый голос</h3><form id="voice-create-form"><label>Название голоса<input name="name" required maxlength="100" placeholder="Например, Рассказчица Анна"></label><label>Источник образца<select name="source" id="voice-source"><option value="studio">Текущий образец Voice Studio</option><option value="upload">Загрузить свою запись</option></select></label><label id="voice-file-label" hidden>Образец речи · 3–30 секунд<input type="file" name="sample" id="voice-sample" accept="audio/wav,audio/flac,audio/mpeg,audio/mp4,.m4a"></label><label>Точная расшифровка образца<textarea name="reference_text" rows="4" required maxlength="2000">${esc(state.settings.reference_text)}</textarea></label><p class="hint">Один голос, без музыки и шума. WAV, FLAC, MP3 или M4A, до 25 МБ. Для своего файла замените расшифровку на точные слова из записи. Base перенимает голос и манеру из образца.</p><button class="btn primary" type="submit">Создать голос и озвучить пробу</button></form></section><section id="voice-list">${voiceCards()}</section></div>`;
}
function voiceProfileSelector(w,disabled=false) {
  return `<label>Сохранённый голос<select id="voice-profile-select" data-id="${w.id}" ${disabled?'disabled':''}><option value="">Настройки Voice Studio</option>${(state.voices||[]).map(v=>`<option value="${v.id}" ${(w.pending_voice||w.voice).profile_id===v.id?'selected':''}>${esc(v.name)} · Base 1.7B</option>`).join('')}</select></label><a class="btn small" href="#voices">Создать голос по образцу</a>`;
}
function wfStatus(w) {
  if(w.running) return ['purple', `В работе · ${stages.find(s => s[0] === w.stage)?.[2] || (w.stage==='repair_story'?'Исправление длины':'workflow')}`];
  if(w.error) return ['orange','Требует внимания'];
  if(w.parts.length && w.parts.every(p=>p.draft)) return ['green','Экспорт готов'];
  return ['', (w.parts.length||w.generation_drafts?.length) ? 'В процессе' : 'Новый workflow'];
}
function badge(color, title) { return `<span class="badge ${color}"><span class="dot"></span>${esc(title)}</span>`; }
function pipeline(w) {
  return `<div class="pipeline">${stages.map(([key,icon,title]) => {const n=countStage(w,key), done=stageDone(w,key), current=w.running && w.stage===key;return `<button class="pipeline-step ${done?'done':''} ${current?'current':''}" ${done||w.running?'disabled':''} data-action="open-stage" data-id="${w.id}" data-stage="${key}" aria-label="${title}: ${n} из ${w.count}"><div class="step-title"><span class="step-icon ${current?'spin':''}">${done?'✓':icon}</span>${title}</div><span class="step-count">${n}/${w.count}</span><div class="step-meta">${current?'Обработка…':done?'Завершено':n?`${n} из ${w.count} частей`:key==='generate'?'Идея и сценарий':key==='speech'?'Qwen Voice Studio':key==='check'?'ASR + субтитры':key==='render'?'Уникальный фон':'Локальные файлы'}</div></button>`;}).join('')}</div>`;
}
function workflowCard(w) {
  const [color,status] = wfStatus(w);
  return `<article class="workflow-card"><div class="workflow-top"><div class="wf-icon">${w.category==='repair'?'◉':'✧'}</div><div><h3><a href="#workflow/${w.id}">${esc(w.title)}</a></h3><div class="wf-meta"><span>${w.count} ${plural(w.count,'часть','части','частей')}</span><i></i><span>~${w.seconds} сек / часть</span><i></i><span>${date(w.created)}</span></div></div>${badge(color,status)}<a class="icon-btn" href="#workflow/${w.id}" aria-label="Открыть ${esc(w.title)}">⋯</a></div>${pipeline(w)}<div class="workflow-bottom"><span class="info"><span class="mini-icon">▧</span>${category(w.category)}</span><span class="info"><span class="mini-icon">≋</span>${esc(w.voice.voice)} · Qwen</span><div class="actions"><a class="btn" href="#workflow/${w.id}">Открыть workflow</a><button class="btn ${w.running?'':'purple'}" data-action="run" data-id="${w.id}" data-stage="pipeline" ${w.running?'disabled':''}>${w.running?'<span class="spin">◌</span> Выполняется':'▷ Продолжить'}</button></div></div></article>`;
}
function heading(title, sub, action = '') {return `<div class="page-heading"><div><h1>${title}</h1><p>${sub}</p></div>${action}</div>`;}
function createButton() {return '<button class="btn primary" data-action="create"><span class="plus">+</span> Новый workflow</button>';}
function dashboard(storiesOnly=false) {
  const all=projects(state).filter(w=>!storiesOnly||w.type==='stories');
  const labels={all:'Все',active:'В работе',waiting:'Ожидают',errors:'Ошибки',ready:'Готовые'};
  const list=all.filter(w=>(!search||w.title.toLowerCase().includes(search.toLowerCase()))&&(filter==='all'||projectStatus(w,state)===filter));
  return `${heading(storiesOnly?'True Stories':'Workflows',storiesOnly?'Истории: сценарий, голос, монтаж и локальный экспорт.':'Все проекты студии: истории и нарезки.',storiesOnly?createButton():'')}
  <div class="section-toolbar"><div class="filter-tabs">${Object.entries(labels).map(([key,label])=>`<button data-filter="${key}" class="${filter===key?'selected':''}">${label} <small>${all.filter(w=>key==='all'||projectStatus(w,state)===key).length}</small></button>`).join('')}</div><label class="search"><input id="search" aria-label="Поиск проектов" placeholder="Найти проект…" value="${esc(search)}"></label></div>
  ${renderProjectRows(list,state,esc)}`;
}
function generationDrafts(w) {
  return `<p class="hint">Подготовленные части сохранены. Они станут доступны для редактирования после завершения всей истории.</p>${w.generation_drafts.map((p,i)=>`<div class="part-row"><span class="part-index">${i+1}</span><div><div class="part-name">${esc(p.title)}</div><div class="part-length">${timingMarkup(w,p.text)}</div></div>${badge('purple','Подготовлена')}</div>`).join('')}<button class="btn purple" data-action="run" data-id="${w.id}" data-stage="generate" ${w.running?'disabled':''}>${w.running?'Генерация продолжается…':'Продолжить генерацию'}</button>`;
}
function storyRevisionsMarkup(w) {
  if(!w.story_revisions?.length)return '';
  return `<details class="panel story-revisions"><summary>Исходные версии текста · ${w.story_revisions.length}</summary>${[...w.story_revisions].reverse().map(r=>`<details><summary>${date(r.time)} · ${time(r.time)}</summary>${r.parts.map((p,i)=>`<h3>Часть ${i+1}. ${esc(p.title)}</h3><p>${esc(p.text)}</p>`).join('')}</details>`).join('')}</details>`;
}
function chatPanel(w) {
  if(stageDone(w,'speech')&&stageDone(w,'render'))return '';
  const jobs=Object.values(w.chat_jobs||{});
  return `<div class="panel"><h3>ChatGPT через чат</h3><label>Генерация истории<select id="story-provider" data-id="${w.id}" ${w.running?'disabled':''}><option value="local" ${w.story_provider!=='chatgpt'?'selected':''}>Локальная модель / API</option><option value="chatgpt" ${w.story_provider==='chatgpt'?'selected':''}>ChatGPT · WebMCP</option></select></label><p class="hint">Генерацию запускает агент по вашей команде в чате с доступом к этой открытой странице. Подписка и лимиты действуют в чате. Сайт не обращается к API ChatGPT и не запускает чат в фоне.</p><button class="btn purple" data-action="chat-covers" data-id="${w.id}" ${w.running||!w.parts.length?'disabled':''}>Подготовить обложки в ChatGPT</button>${jobs.map(j=>`<div class="review-box"><strong>${j.kind==='story'?'История':'Обложки'}</strong> · ${j.status==='waiting'?'Ожидает команды в чате':j.status==='completed'?'Результат сохранён':'Отменено'}${j.kind==='covers'?` · ${(j.completed_parts||[]).length}/${w.parts.length}`:''}${j.status==='waiting'?`<p class="hint">Напишите агенту: «Выполни задание ${j.kind==='story'?'истории':'обложек'} для workflow ${esc(w.title)} (${w.id}) через WebMCP». Если инструменты страницы недоступны, скопируйте задание и импортируйте результат.</p><details><summary>Задание для ChatGPT</summary><pre style="white-space:pre-wrap;overflow-wrap:anywhere">${esc(j.prompt)}</pre></details><div class="draft-actions"><button class="btn small" data-action="copy-chat-job" data-id="${w.id}" data-kind="${j.kind}">Скопировать задание</button>${j.kind==='story'?`<button class="btn small" data-action="import-chat-story" data-id="${w.id}">Импорт JSON истории</button>`:''}<button class="btn small" data-action="cancel-chat-job" data-id="${w.id}" data-kind="${j.kind}">Отменить задание</button></div>`:''}</div>`).join('')}<p class="hint">Обложки сохраняются отдельно в формате 9:16. Их можно скачать в редакторе части; в TikTok они автоматически не отправляются.</p></div>`;
}
function coverMarkup(w,p) {
  return `<div class="review-box"><h3>Обложка части</h3>${p.cover?`<img src="${media(p.cover)}" alt="Обложка части ${p.index}" style="display:block;width:180px;max-width:100%;border-radius:12px;margin-bottom:12px"><a class="btn small" href="${media(p.cover)}" download>Скачать обложку</a>`:'<p>Загрузите своё изображение с компьютера.</p>'}<label class="cover-upload-label">${p.cover?'Заменить обложку':'Загрузить обложку'} · перетащите PNG/JPEG сюда или выберите файл · до 8 МБ<input type="file" class="cover-upload" data-id="${w.id}" data-part="${p.id}" accept="image/png,image/jpeg" ${w.running?'disabled':''}></label><p class="hint">Сохраним в 1080×1920 без обрезки изображения. Задание ChatGPT не требуется.</p><p class="cover-upload-status" role="status" aria-live="polite"></p></div>`;
}
function creationPanel(w){return w.creation_export?`<div class="draft-actions publication-export"><button class="btn" data-action="open-creation-export" data-id="${w.id}" ${w.running?'disabled':''}>Открыть export</button></div>`:'';}

function preparedNotice(w){return w.parts.length===w.count&&w.parts.every(p=>p.video&&p.draft)?`<section class="notice" role="status"><div><strong>Все ${w.count} видео готовы.</strong><p>Локальные публикации подготовлены. ${w.browser_upload?.enabled?'При продолжении workflow готовые части будут отправлены через браузер.':'Включите автоматическую загрузку выше, чтобы отправить части в TikTok.'}</p><a class="btn" href="#materials/${w.id}">Открыть видео и подписи</a></div></section>`:'';}

function outputSpeedPanel(w){const speed=w.output_speed||1;return `<section class="panel"><h3>Скорость итоговой истории</h3><form id="output-speed-form" data-id="${w.id}"><label>Скорость видео · базовая 1.0×<input name="output_speed" type="number" min="0.5" max="2" step="0.05" required value="${speed}" ${w.running?'disabled':''}></label><p class="hint">Например, 1.3×: 120 секунд превратятся примерно в 92 секунды. Видео, голос и субтитры ускоряются вместе; высота голоса сохраняется. Озвучка Qwen остаётся исходной.</p><p class="hint">После изменения запустите «Монтаж» повторно. Готовые видео и локальные публикации будут пересобраны; исходная озвучка и проверка сохраняются.</p><button class="btn" ${w.running?'disabled':''}>Сохранить скорость</button></form></section>`;}
function metadataPanel(w) {
  const meta=w.file_metadata||{};
  const fields=[['title','Название'],['artist','Автор / название канала'],['description','Описание'],['comment','Комментарий'],['copyright','Авторские права']];
  return `<section class="panel"><h3>Метаданные файлов</h3><p class="hint">Пользовательские поля внутри MP4 и JPEG. Сохранение обновит готовые файлы всех частей и настройки для будущих файлов. Видео и звук не перекодируются, пиксели JPEG не меняются; исходники сохраняются. Подписи TikTok редактируются отдельно.</p><form id="metadata-form" data-id="${w.id}"><div class="settings-grid">${fields.map(([key,label])=>`<label>${label}<input name="${key}" maxlength="2000" value="${esc(meta[key]||'')}"></label>`).join('')}<label>Дата создания · UTC<input name="creation_time" type="datetime-local" step="1" value="${esc((meta.creation_time||'').replace('Z',''))}"></label></div><p class="hint">Пустые поля удаляют прежние описательные значения. Системные поля кодеков и контейнера могут сохраняться. Изменение метаданных не гарантирует рост просмотров.</p><div class="draft-actions"><button class="btn primary" ${w.running?'disabled':''}>Применить ко всем частям</button><button type="button" class="btn" data-action="inspect-metadata" data-id="${w.id}">Показать фактические метаданные</button></div><p class="metadata-status" role="status" aria-live="polite"></p></form><div id="metadata-inspection">${metadataInspection(w.id)}</div></section>`;
}
function materialsPage(w) {
  if(!w)return '<div class="empty">Workflow не найден</div>';
  const link=(file,label)=>file?`<a class="btn small" href="${media(file)}" download>${label}</a>`:'';
  const asset=state.assets.find(a=>a.id===w.asset_id);
  return `<div class="detail-nav"><a href="#workflow/${w.id}">${esc(w.title)}</a><span>/</span>Материалы</div>${heading('Материалы истории',esc(w.title),`<button class="btn primary" data-action="open-materials-folder" data-id="${w.id}" ${w.running?'disabled':''}>Открыть папку на компьютере</button>`)}<section class="panel"><h3>Все материалы в одной папке</h3><p class="hint">Кнопка соберёт тексты, подписи, обложки, WAV, MP4, субтитры, образец голоса и выбранный фон. Папка — снимок текущих материалов: изменения создают новую версию.</p><div id="materials-folder-result" role="status" aria-live="polite">${materialFolderResult(w.id)}</div><div class="draft-actions"><button class="btn small" data-action="download-story-text" data-id="${w.id}">Скачать текст истории</button>${link(asset?.file,'Скачать исходный фон')}${link(w.voice.reference_file,'Скачать образец голоса')}</div></section>${creationPanel(w)}${outputSpeedPanel(w)}${metadataPanel(w)}${w.parts.map(p=>`<article class="panel"><div class="section-toolbar"><h3>Часть ${p.index}. ${esc(p.title)}</h3><button class="btn small" data-action="part" data-id="${w.id}" data-part="${p.id}">Редактировать часть</button></div><div class="materials-part"><div class="review-box"><h3>Готовая озвучка</h3><label>Загрузить аудио · до 50 МБ<input type="file" class="narration-upload" data-id="${w.id}" data-part="${p.id}" accept="audio/*,.mp3,.wav,.m4a,.flac" ${locked?'disabled':''}></label><p class="hint">Загрузка заменит озвучку и сбросит проверку произношения и монтаж.</p><p class="narration-status" role="status"></p></div>${coverMarkup(w,p)}<div><div class="draft-actions">${link(p.audio,'Скачать WAV')}${link(p.video,'Скачать MP4')}${link(p.subtitles,'Скачать субтитры')}</div><details><summary>Текст для озвучки</summary><p style="white-space:pre-wrap">${esc(p.text)}</p></details><h4>Подпись публикации</h4><p>${esc(p.caption)}</p></div></div></article>`).join('')||'<div class="empty">Части истории ещё не созданы.</div>'}`;
}

function detail(w) {
  if(!w) return '<div class="empty">Workflow не найден. <a href="#workflows">К списку</a></div>';
  const audioCreated=w.parts.some(p=>p.audio), rendered=w.parts.some(p=>p.video);
  return `<div class="detail-nav"><a href="#workflows">Все workflows</a><span>/</span>${esc(w.title)}</div>${heading(esc(w.title),`${w.count} ${plural(w.count,'часть','части','частей')} · ~${w.seconds} секунд на часть · ${category(w.category)}`,continueButton(w))}${w.progress&&w.running?`<div class="notice"><span class="spin">◌</span> ${esc(w.progress.message)}${w.progress.rank!=null?` · место в очереди: ${w.progress.rank+1}`:''}</div>`:''}${w.error?`<div class="error-box">${esc(w.error)}</div>`:''}<div class="draft-actions" style="margin-bottom:20px"><a class="btn" href="#materials/${w.id}">▧ Все материалы истории</a><button class="btn" data-action="open-materials-folder" data-id="${w.id}" ${w.running?'disabled':''}>Открыть папку на компьютере</button></div><div id="materials-folder-result" role="status" aria-live="polite">${materialFolderResult(w.id)}</div>${storyLengthNotice(w)}${creationPanel(w)}${outputSpeedPanel(w)}${chatPanel(w)}<article class="workflow-card" style="padding-top:22px">${pipeline(w)}</article><div class="detail-grid"><section><div class="panel"><div class="section-toolbar"><h3 style="margin:0">Части истории</h3><span class="badge">${w.parts.length||(w.generation_drafts||[]).length} / ${w.count}</span></div>${w.parts.length?w.parts.map(p=>`<div class="part-row"><span class="part-index">${String(p.index).padStart(2,'0')}</span><div><div class="part-name">${esc(p.title)}</div><div class="part-snippet">${esc(p.text)}</div><div class="part-length">${timingMarkup(w,p.text)}</div><div class="part-badges">${p.audio?badge('purple','Озвучено'):''}${p.check?.approved?badge('green','Проверено'):p.check?badge('orange','Прослушать'):''}${p.video?badge('green','Смонтировано'):''}${p.draft?badge('green','Публикация готова'):''}</div></div><button class="btn small" data-action="part" data-id="${w.id}" data-part="${p.id}">Редактировать</button></div>`).join(''):w.generation_drafts?.length?generationDrafts(w):`<div class="empty"><h3>У каждой истории есть начало</h3><p>Сгенерируйте сценарий по вашей идее.<br>Части появятся здесь, и их можно будет отредактировать.</p><button class="btn purple" style="margin-top:18px" data-action="run" data-id="${w.id}" data-stage="generate" ${w.running?'disabled':''}>✧ Сгенерировать историю</button><button class="btn" style="margin-top:10px" data-action="manual-story" data-id="${w.id}" ${w.running?'disabled':''}>Добавить свой текст</button></div>`}</div><div class="panel"><h3>Управление этапами</h3><div class="draft-actions">${stageControls(w)}</div><p class="hint" style="margin-bottom:0">${w.automatic_review!==false?'Озвучка проверяется автоматически. Успешная проверка разрешает монтаж; ошибки останавливают обработку.':'Включён ручной режим: перед монтажом подтвердите произношение каждой части.'} Уже завершённые этапы пропускаются.</p></div><div class="panel"><div class="section-toolbar"><h3 style="margin:0">Идея истории</h3><button class="btn small" data-action="clone" data-id="${w.id}">Создать копию</button></div><p class="side-info" style="white-space:pre-wrap">${esc(w.prompt)}</p></div>${storyRevisionsMarkup(w)}</section><aside><div class="panel"><h3>Голос истории</h3>${voiceProfileSelector(w,w.running)}<form id="voice-form" data-id="${w.id}"><label>Голос<input name="voice" value="${esc(w.voice.voice)}" ${audioCreated?'disabled':''} required></label><label>Подача<textarea name="instructions" rows="3" ${audioCreated||w.voice.profile_id?'disabled':''}>${esc(w.voice.instructions)}</textarea></label>${state.settings.tts_adapter==='openai'?`<label>Скорость<input name="speed" type="number" step="0.05" min="0.5" max="2" value="${w.voice.speed}" ${audioCreated?'disabled':''}></label>`:`<input type="hidden" name="speed" value="${w.voice.speed}"><p class="hint">Gradio · ${esc(state.settings.gradio_model)}<br>Seed ${state.settings.gradio_seed} · ${esc(state.settings.gradio_profile)} · ${esc(state.settings.gradio_device)}<br>Паузы: [pause 300ms]. Base использует образец голоса.</p>`}<button class="btn small" ${audioCreated||w.running?'disabled':''}>Сохранить голос</button></form></div><div class="panel"><h3>Фоновое видео</h3><label>Источник<select id="asset-select" data-id="${w.id}" ${w.running?'disabled':''}><option value="">Автоматически · использовать свободные остатки</option>${state.assets.filter(a=>a.file&&a.file_state!=='deleted'&&['repair','unboxing'].includes(a.category)).map(a=>`<option value="${a.id}" ${w.asset_id===a.id?'selected':''}>${esc(a.name)} · ${a.usage?`свободно ${duration(a.usage.free_seconds)}`:duration(a.duration)}</option>`).join('')}</select></label><p class="hint">9:16 · 1080×1920 · субтитры. Без звука фона. Фрагменты не повторяются между частями и workflow. В автоматическом режиме сначала используем остатки видео этой категории, затем следующий исходник. Каждая часть получает непрерывный фрагмент.</p><a class="btn small" href="#library">Открыть медиатеку</a></div><div class="panel"><h3>Журнал обработки</h3><div class="events">${[...w.events].reverse().map(e=>`<div class="event"><time>${date(e.time)} · ${time(e.time)}</time>${esc(e.message)}</div>`).join('')||'<p class="hint">Здесь появится история выполнения.</p>'}</div></div></aside></div>`;
}
function assetUsage(a){if(a.usage&&(!a.file||a.file_state==='deleted'))return 'Недоступно · файл исходника удалён';return a.usage?`Свободно ${duration(a.usage.free_seconds)} из ${duration(a.duration)} · крупнейший фрагмент ${duration(a.usage.largest_free_seconds)}`:'';}
function updateLibraryUsage(){for(const a of state.assets){const node=document.querySelector(`[data-asset-usage="${a.id}"]`);if(node)node.textContent=assetUsage(a);}}
function libraryAssetMarkup() {
  return `<div class="section-toolbar"><h3>Все видео <span class="muted">${state.assets.length}</span></h3><span class="badge">Уникальные фрагменты</span></div><div class="asset-grid">${state.assets.map(a=>`<article class="asset-card">${a.file?`<video src="${media(a.file)}" controls muted preload="metadata"></video>`:'<p class="hint">Исходник удалён</p>'}<div class="asset-info"><h3 title="${esc(a.name)}">${esc(a.name)}</h3><p>${category(a.category)} · ${duration(a.duration)}</p><p class="hint" data-asset-usage="${a.id}">${esc(assetUsage(a))}</p>${a.category==='clips'?sourceActions(a):a.file?`<button class="btn small project-delete" data-action="delete-library-video" data-id="${a.id}">Удалить видео</button>`:''}</div></article>`).join('')}</div>${!state.assets.length?'<div class="empty"><h3>Пока без фона</h3>Загрузите первое видео — затем выберите его в workflow.</div>':''}`;
}
function library() {
  return `${heading('Медиатека','Залипательный фон для ваших историй. При монтаже исходный звук удаляется.')}<div class="panel upload-panel"><div class="upload-area"><span style="font-size:26px;color:#9daf7d">⊞</span><h3>Добавьте своё видео</h3><p>MP4, MOV, WebM, MKV · до 2 ГБ</p><label style="width:100%;max-width:260px">Категория<select id="upload-category"><option value="unboxing">Распаковка косметики</option><option value="repair">Восстановление косметики</option><option value="clips">Исходник Smart Clips (со звуком)</option></select></label><button class="btn" data-action="choose-file">Выбрать файл</button><input type="file" id="file-input" accept="video/mp4,video/quicktime,video/webm,.mkv" hidden style="display:none"></div><form id="download-form"><h3>Скачать по ссылке</h3><p class="hint">Ссылка на видео с распаковкой или восстановлением косметики. Загрузчик: yt-dlp.</p><label>Ссылка на видео<input name="url" type="url" required placeholder="https://…"></label><div class="form-row"><label>Название<input name="name" placeholder="Мой бьюти-фон"></label><label>Категория<select name="category"><option value="unboxing">Распаковка</option><option value="repair">Восстановление</option><option value="clips">Smart Clips (со звуком)</option></select></label></div><button class="btn primary" ${!state.dependencies['yt-dlp']?'disabled':''}>Скачать в медиатеку</button>${!state.dependencies['yt-dlp']?'<p class="hint">Установите yt-dlp, чтобы скачивать видео. См. README.</p>':''}</form></div><section id="library-transfers" aria-label="Статусы загрузки видео" aria-live="polite" aria-atomic="false">${transferMarkup()}</section>${!state.dependencies.ffmpeg||!state.dependencies.ffprobe?'<div class="notice">Для загрузки, анализа и монтажа видео нужны ffmpeg и ffprobe. Установите их и обновите страницу.</div>':''}<section id="library-assets">${libraryAssetMarkup()}</section>`;
}

function field(key,label,type='text',extra='') {return `<label>${label}<input name="${key}" type="${type}" value="${esc(state.settings[key])}" ${extra}></label>`;}
function settings() {
  const s=state.settings;
  return `${runtimePanel()}${heading('Модели и сервисы','Подключите локальные модели и настройте параметры генерации.')}<form id="settings-form"><div class="settings-grid"><section class="panel"><h3>✧ Генерация историй</h3><p class="hint">OpenAI-compatible Chat Completions, например Ollama.</p>${field('llm_url','Базовый URL','url','required')}${field('llm_model','Модель историй','text','required')}${field('clip_llm_model','Модель Smart Clips','text','placeholder="Пусто — использовать модель историй"')}<label>Формат ответа<select name="llm_format"><option value="schema" ${s.llm_format==='schema'?'selected':''}>JSON Schema · строгая структура</option><option value="json" ${s.llm_format==='json'?'selected':''}>JSON Object</option><option value="text" ${s.llm_format==='text'?'selected':''}>Текст · для совместимости</option></select></label><h3 style="margin-top:25px">◈ Проверка речи</h3><p class="hint">Локальный Whisper проверяет текст и создаёт временные метки слов для обязательных субтитров. HTTP API должен поддерживать verbose_json и words.</p><label>Режим ASR<select name="asr_adapter"><option value="local" ${s.asr_adapter==='local'?'selected':''}>Локальный Whisper · CPU</option><option value="http" ${s.asr_adapter==='http'?'selected':''}>Whisper-compatible HTTP API</option></select></label>${field('asr_python','Python локального Whisper')}${field('whisper_model','Модель локального Whisper')}${field('asr_url','URL транскрибации','url','required')}${field('asr_model','ASR-модель','text','required')}<div class="form-row">${field('language','Язык','text','required')}${field('wer_threshold','Допустимая доля ошибок WER','number','min="0" max="0.5" step="0.01" required')}</div><p class="hint">WER выявляет замены и пропуски слов. Ударения и естественность подтвердите при прослушивании.</p><h3 style="margin-top:25px">Системные зависимости</h3>${Object.entries(state.dependencies).map(([k,v])=>`<div class="dependency"><span>${k}</span>${badge(v?'green':'orange',v?'Установлен':'Не установлен')}</div>`).join('')}<p class="hint">Секреты: LLM_API_KEY, TTS_API_KEY, ASR_API_KEY. Задаются в окружении сервера.</p></section><section class="panel"><h3>≋ Qwen Voice Studio</h3><label>Адаптер<select name="tts_adapter" id="tts-adapter"><option value="gradio" ${s.tts_adapter==='gradio'?'selected':''}>Gradio /synthesize · Voice Studio</option><option value="openai" ${s.tts_adapter==='openai'?'selected':''}>OpenAI-compatible /audio/speech</option></select></label>${field('tts_url','Адрес Voice Studio / speech endpoint','url','required')}<div id="gradio-fields" ${s.tts_adapter!=='gradio'?'hidden':''}>${field('gradio_python','Python окружения Qwen','text','required')}${field('reference_audio','Абсолютный путь к образцу WAV','text','required')}<label>Точная расшифровка образца<textarea name="reference_text" rows="3" required>${esc(s.reference_text)}</textarea></label>${field('gradio_model','Режим модели','text','required')}<div class="form-row">${field('gradio_device','Устройство','text','required')}${field('gradio_seed','Seed','number','min="0" max="2147483647" required')}</div><div class="form-row">${field('gradio_mode','Режим озвучки','text','required')}${field('gradio_profile','Профиль нагрузки','text','required')}</div>${field('voice_description','Описание VoiceDesign')}<p class="hint">Порядок аргументов соответствует вашему /synthesize. Base 1.7B использует образец и его расшифровку; поле голоса игнорируется. Паузы задаются в тексте: [pause 300ms].</p></div><div id="openai-fields" ${s.tts_adapter!=='openai'?'hidden':''}>${field('tts_model','TTS-модель','text','required')}${field('speed','Скорость по умолчанию','number','min="0.5" max="2" step="0.05" required')}</div>${field('voice','Голос по умолчанию','text','required')}<label>Инструкция подачи<textarea name="instructions" rows="3">${esc(s.instructions)}</textarea></label><p class="hint">Новые workflow получают эти параметры голоса. Параметры подключения используются при запуске этапов.</p></section></div><div class="settings-actions"><button class="btn primary" type="submit">Сохранить настройки</button></div></form>`;
}
function route() {
  stopMedia(main);
  const view=location.hash.slice(1).split('/')[0] || 'workflows';
  const names={stories:'True Stories',clips:'Smart Clips',clip:'Smart Clips',workflows:'Workflows',workflow:'Workflows',materials:'Материалы истории',library:'Медиатека',voices:'Голоса озвучки',settings:'Модели и сервисы'};
  $('#breadcrumb').textContent=names[view]||'Workflows';
  $$('[data-nav]').forEach(a=>a.classList.toggle('active',a.dataset.nav===(['workflow','materials'].includes(view)?'stories':view==='clip'?'clips':view)));
  updateNavigation(state,document);

  main.innerHTML=['clips','clip'].includes(view)?renderClips():view==='stories'?dashboard(true):view==='workflow'?detail(currentWorkflow()):view==='materials'?materialsPage(currentWorkflow()):view==='library'?library():view==='voices'?voicesPage():view==='settings'?settings():dashboard();
  if(view==='library')updateLibraryTransfers();
}
function $$(s,root=document){return [...root.querySelectorAll(s)];}
function openCreate(cat='unboxing') { if(location.hash!=='#stories'){location.hash='stories';route();} const f=$('#create-form');f.reset();f.elements.category.value=cat;$('#create-voice-profile').innerHTML='<option value="">Настройки Voice Studio</option>'+(state.voices||[]).map(v=>`<option value="${v.id}">${esc(v.name)} · Base 1.7B</option>`).join('');$('#create-dialog').showModal(); }
function partContent(w,p) {
  const locked=w.running||p.draft&&p.draft.status!=='local';
  return `<div class="dialog-heading"><div><span class="eyebrow">ЧАСТЬ ${p.index} / ${w.count}</span><h2 id="part-title">${esc(p.title)}</h2></div><button class="icon-btn" data-close type="button" aria-label="Закрыть">×</button></div><form id="part-form" data-id="${w.id}" data-part="${p.id}"><label>Текст для озвучки<textarea name="text" rows="7" required maxlength="10000" ${locked?'disabled':''}>${esc(p.text)}</textarea></label><div class="part-length" id="part-timing">${timingMarkup(w,p.text)}</div><label>Подпись публикации<textarea name="caption" rows="2" required maxlength="2200" ${locked?'disabled':''}>${esc(p.caption)}</textarea></label><p class="hint">Изменение текста сбросит озвучку, проверку и монтаж этой части.</p><button class="btn small" ${locked?'disabled':''}>Сохранить изменения</button></form><div class="review-box"><h3>Готовая озвучка</h3><label>Загрузить аудио · до 50 МБ<input type="file" class="narration-upload" data-id="${w.id}" data-part="${p.id}" accept="audio/*,.mp3,.wav,.m4a,.flac" ${locked?'disabled':''}></label><p class="hint">Загрузка заменит озвучку и сбросит проверку произношения и монтаж.</p><p class="narration-status" role="status"></p></div>${coverMarkup(w,p)}<div class="review-box"><h3>Проверка произношения</h3>${p.audio&&Number.isFinite(p.duration)?`<p>Текущая запись: ${p.duration.toFixed(1)} с · цель ${w.seconds} с</p>`:''}${p.audio?`<audio src="${media(p.audio)}" controls preload="metadata"></audio>${p.check?.wer!==undefined?`<p>WER: ${(p.check.wer*100).toFixed(1)}% · ${p.check.passed?'Текст совпадает в пределах порога':'Есть расхождения'}</p><details><summary>Распознанный текст</summary><p>${esc(p.check.transcript)}</p></details>`:'<p>Запустите ASR-проверку: временные метки нужны для обязательных субтитров.</p>'}<p>Прослушайте ударения, окончания слов и паузы. ASR не заменяет проверку произношения.</p>${p.check?.approved?badge('green',p.check.approval_source==='asr'?'Автоматическая проверка пройдена':'Произношение подтверждено'):`<button class="btn purple" data-action="approve" data-id="${w.id}" data-part="${p.id}" ${w.running?'disabled':''}>✓ Прослушано, произношение верное</button>`}`:'<p>Сначала создайте озвучку этой части.</p>'}</div>${p.video?`<div class="review-box"><h3>Готовое видео · ${p.render_speed||1}×${p.video_duration?` · ${p.video_duration.toFixed(1)} с`:""}</h3><video src="${media(p.video)}" controls preload="metadata"></video><p>Фрагмент фона ${p.clip.start.toFixed(1)}–${(p.clip.start+p.clip.duration).toFixed(1)} с · исходный звук удалён · субтитры вшиты</p></div>`:''}<div class="draft-actions">${p.audio?`<button class="btn small" data-action="reset-audio" data-id="${w.id}" data-part="${p.id}" ${locked?'disabled':''}>Сбросить озвучку</button>`:''}${stages.filter(s=>s[0]!=='generate').map(([key,icon,title])=>`<button class="btn small" data-action="run" data-id="${w.id}" data-part="${p.id}" data-stage="${key}" ${w.running?'disabled':''}>${icon} ${title}</button>`).join('')}</div>`;
}
async function uploadCoverFile(input,file) {
  if(input.disabled)return;
  const pid=input.dataset.part,wid=input.dataset.id,status=input.closest('.review-box').querySelector('.cover-upload-status');input.disabled=true;try{if(!['image/png','image/jpeg'].includes(file.type)&&! /\.(png|jpe?g)$/i.test(file.name))throw Error('Выберите PNG или JPEG');if(!file.size||file.size>8*1024**2)throw Error('Обложка должна быть до 8 МБ');if(status)status.textContent='Загрузка и подготовка обложки…';const response=await fetch(`/api/workflows/${wid}/parts/${pid}/cover`,{method:'POST',headers:{'X-Studio-Token':state.csrf,'Content-Type':file.type||'application/octet-stream'},body:file});const result=await response.json();if(!response.ok)throw Error(result.error||'Не удалось загрузить обложку');await refresh();if($('#part-dialog').open&&selectedPart?.wid===wid)openPart(wid,pid);toast('Обложка сохранена');}catch(err){if(status?.isConnected)status.textContent=err.message;throw err;}finally{input.disabled=false;input.value='';}
}
function coverDropZone(event) {
  return event.target.closest?.('.cover-upload-label');
}
document.addEventListener('dragover',event=>{
  const zone=coverDropZone(event);
  if(!zone)return;
  event.preventDefault();
  const enabled=!zone.querySelector('.cover-upload').disabled;
  event.dataTransfer.dropEffect=enabled?'copy':'none';
  zone.classList.toggle('drag-over',enabled);
});
document.addEventListener('dragleave',event=>{
  const zone=coverDropZone(event);
  if(zone&&!zone.contains(event.relatedTarget))zone.classList.remove('drag-over');
});
document.addEventListener('drop',async event=>{
  const zone=coverDropZone(event);
  if(!zone)return;
  event.preventDefault();
  zone.classList.remove('drag-over');
  const input=zone.querySelector('.cover-upload');
  if(input.disabled)return;
  const files=event.dataTransfer.files;
  if(files.length!==1){toast('Перетащите одно изображение PNG или JPEG');return;}
  try{await uploadCoverFile(input,files[0]);}catch(error){toast(error.message);}
});

function openPart(wid,pid) { const w=state.workflows.find(w=>w.id===wid),p=w?.parts.find(p=>p.id===pid);if(!p)throw Error('Часть не найдена');selectedPart={wid,pid};stopMedia($('#part-content'));$('#part-content').innerHTML=partContent(w,p);if(!$('#part-dialog').open)$('#part-dialog').showModal(); }
async function runStage(wid, stage, part, repeat=false) {
  if(repeat&&!(await api('/api/capabilities')).repeat_stages)throw Error('Для повторения этапов перезапустите tt-factory и обновите страницу.');
  const result=await api(`/api/workflows/${wid}/run`,{stage,...(repeat?{repeat:true}:{}),...(part?{part_ids:[part]}:{})});
  await refresh();
  toast(result.run_message||(result.running?'Этап запущен. Результат появится после обработки.':'Задание подготовлено. Запустите его командой в чате.'));
  if(result.run_status==='already_prepared'){await api(`/api/workflows/${wid}/export`,{open_folder:true});}
  if($('#part-dialog').open && selectedPart?.wid===wid) openPart(wid,selectedPart.pid);
  return {id:result.id,running:result.running,status:result.run_status||(result.running?'running':'waiting_for_chat'),stage,part_ids:part?[part]:result.parts.map(p=>p.id)};
}
document.addEventListener('click',async e=>{
  const close=e.target.closest('[data-close]');if(close){close.closest('dialog').close();return;}
  const f=e.target.closest('[data-filter]');if(f){filter=f.dataset.filter;route();return;}
  const b=e.target.closest('[data-action]');if(!b||b.disabled)return;
  try{
    const {action,id,part,stage}=b.dataset;
    if(action==='cancel-download'){b.disabled=true;try{const result=await api(`/api/transfers/${validId(id)}/cancel`,{});const local=localTransfers.get(id);if(local)Object.assign(local,result);await refresh(false);updateLibraryTransfers();toast(result.status==='ready'?'Видео уже скачано':'Остановка скачивания запрошена');}finally{if(b.isConnected)b.disabled=false;}}
    if(action==='chat-covers'){await api(`/api/workflows/${id}/chat-job`,{kind:'covers'});await refresh();toast('Задание обложек подготовлено. Дайте команду агенту в чате.');}
    if(action==='copy-chat-job'){const j=state.workflows.find(w=>w.id===id).chat_jobs[b.dataset.kind];await navigator.clipboard.writeText(j.prompt);toast('Задание скопировано');}
    if(action==='cancel-chat-job'){await api(`/api/workflows/${id}/chat-cancel`,{kind:b.dataset.kind});await refresh();}
    if(action==='import-chat-story'){stopMedia($('#part-content'));$('#part-content').innerHTML=`<div class="dialog-heading"><h2 id="part-title">Результат ChatGPT</h2><button class="icon-btn" data-close type="button">×</button></div><form id="chat-story-form" data-id="${id}"><label>JSON с массивом parts<textarea name="result" rows="14" required placeholder='{"parts":[{"title":"…","text":"…","caption":"…"}]}'></textarea></label><p class="hint">Все части проверяются по объёму. При ошибке история не сохраняется.</p><button class="btn primary">Проверить и сохранить</button></form>`;$('#part-dialog').showModal();}
    if(action==='open-materials-folder'){b.disabled=true;try{const result=await api(`/api/workflows/${id}/materials`,{open_folder:true});materialFolders.set(id,result);const node=$('#materials-folder-result');if(node)node.innerHTML=materialFolderResult(id);toast(result.opened?'Папка материалов открыта':result.error||'Папка материалов подготовлена');}finally{b.disabled=false;}}
    if(action==='download-story-text'){const w=state.workflows.find(w=>w.id===id),blob=new Blob([w.title+'\n\n'+w.parts.map(p=>`Часть ${p.index}. ${p.title}\n\n${p.text}\n\nПодпись: ${p.caption}`).join('\n\n')],{type:'text/plain;charset=utf-8'}),url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download='story-'+w.id+'.txt';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}
    if(action==='inspect-metadata'){const result=await api(`/api/workflows/${id}/metadata`);inspectedMetadata.set(id,result);const node=$('#metadata-inspection');if(node)node.innerHTML=metadataInspection(id);}
    if(action==='create')openCreate();
    if(action==='create-with-voice'){openCreate();$('#create-form').elements.voice_profile_id.value=b.dataset.voice;}
    if(action==='manual-story'){const w=state.workflows.find(w=>w.id===id);stopMedia($('#part-content'));$('#part-content').innerHTML=`<div class="dialog-heading"><div><span class="eyebrow">ВАШ СЦЕНАРИЙ</span><h2 id="part-title">Добавить части истории</h2></div><button class="icon-btn" data-close type="button">×</button></div><form id="manual-story-form" data-id="${w.id}">${Array.from({length:w.count},(_,i)=>`<label>Часть ${i+1}<textarea name="part_${i}" rows="4" required maxlength="10000" placeholder="Текст части…"></textarea></label>`).join('')}<button class="btn primary" type="submit">Сохранить историю</button></form>`;$('#part-dialog').showModal();}
    if(action==='template')openCreate(b.dataset.category);
    if(action==='part')openPart(id,part);
    if(action==='open-stage'){location.hash=`workflow/${id}`;}
    if(action==='open-creation-export'){const r=await api(`/api/workflows/${id}/export`,{open_folder:true});toast(r.path);}
    if(action==='repeat-stage'){if(stage==='generate'&&!confirm('Создать историю заново? Текущая версия сохранится в истории изменений. Озвучка, обложки и монтаж для новой истории потребуются заново.'))return;b.disabled=true;await runStage(id,stage,null,true);}
    if(action==='delete-library-video'){if(!confirm('Удалить скачанный видеофайл? Ссылка и готовые ролики сохранятся.'))return;b.disabled=true;await api(`/api/clip-sources/${id}/delete`,{mode:'file'});await refresh();toast('Видео удалено с диска. Ссылка сохранена.');}
    if(action==='run'){b.disabled=true;await runStage(id,stage,part);}
    if(action==='approve'){await api(`/api/workflows/${id}/edit`,{part_id:part,approve:true});await refresh();openPart(id,part);toast('Произношение подтверждено. Можно переходить к монтажу.');}
    if(action==='choose-file')$('#file-input').click();
    if(action==='clone'){const copy=await api(`/api/workflows/${id}/clone`,{});await refresh(false);location.hash=`workflow/${copy.id}`;route();toast('Создана копия истории. Можно выбрать новый голос и фон.');}
    if(action==='reset-audio'){await api(`/api/workflows/${id}/edit`,{part_id:part,reset_audio:true});await refresh();openPart(id,part);toast('Озвучка сброшена. Запустите её повторно.');}
    if(action==='copy-caption'){const p=state.workflows.find(w=>w.id===id).parts.find(p=>p.id===part);await navigator.clipboard.writeText(p.draft.caption);toast('Подпись скопирована. Используйте её при ручной публикации.');}
  }catch(err){toast(err.message);b.disabled=false;}
});
document.addEventListener('input',e=>{if(e.target.name==='text'&&e.target.closest('#part-form')){const form=e.target.closest('form'),w=state.workflows.find(w=>w.id===form.dataset.id);if(w&&$('#part-timing'))$('#part-timing').innerHTML=timingMarkup(w,e.target.value);}
if(e.target.id==='search'){search=e.target.value;const pos=e.target.selectionStart;route();const input=$('#search');input.focus();input.setSelectionRange(pos,pos);}});
document.addEventListener('change',async e=>{
  try{
    if(e.target.id==='story-provider'){await api(`/api/workflows/${e.target.dataset.id}/edit`,{story_provider:e.target.value});await refresh();}
    if(e.target.classList.contains('narration-upload')&&e.target.files[0]){
      const input=e.target,file=input.files[0],wid=input.dataset.id,pid=input.dataset.part;
      const status=input.closest('.review-box').querySelector('.narration-status');
      input.disabled=true;
      try{
        if(!file.size||file.size>50*1024**2)throw Error('Аудиофайл должен быть до 50 МБ');
        status.textContent='Загрузка и проверка аудио…';
        const response=await fetch(`/api/workflows/${wid}/parts/${pid}/audio`,{method:'POST',headers:{'X-Studio-Token':state.csrf,'Content-Type':'application/octet-stream'},body:file});
        const result=await response.json();
        if(!response.ok)throw Error(result.error||'Не удалось загрузить аудио');
        await refresh();
        if($('#part-dialog').open&&selectedPart?.wid===wid)openPart(wid,pid);
        toast('Озвучка сохранена');
      }catch(err){if(status.isConnected)status.textContent=err.message;throw err;}
      finally{input.disabled=false;input.value='';}
    }
    if(e.target.classList.contains('cover-upload')&&e.target.files[0])await uploadCoverFile(e.target,e.target.files[0]);

    if(e.target.id==='voice-source'){$('#voice-file-label').hidden=e.target.value!=='upload';$('#voice-sample').required=e.target.value==='upload';$('#voice-create-form textarea').value=e.target.value==='upload'?'':state.settings.reference_text;}
    if(e.target.id==='voice-profile-select'){await api(`/api/workflows/${e.target.dataset.id}/edit`,{voice_profile_id:e.target.value});await refresh();toast('Голос выбран. Для готовой истории нажмите повтор озвучки.');}
    if(e.target.id==='asset-select'){await api(`/api/workflows/${e.target.dataset.id}/edit`,{asset_id:e.target.value});await refresh();toast('Фон выбран');}
    if(e.target.id==='tts-adapter'){const gradio=e.target.value==='gradio';$('#gradio-fields').hidden=!gradio;$('#openai-fields').hidden=gradio;}
    if(e.target.id==='file-input'&&e.target.files[0]){
      const file=e.target.files[0];if(file.size>2*1024**3)throw Error('Файл должен быть не больше 2 ГБ');
      const cat=$('#upload-category').value;e.target.value='';
      await transferVideo('file',file.name,id=>uploadVideo(file,cat,id));toast('Видео добавлено в медиатеку');
    }
  }catch(err){toast(err.message);}
});
document.addEventListener('submit',async e=>{
  const form=e.target;if(!['create-form','settings-form','voice-form','part-form','download-form','manual-story-form','voice-create-form','chat-story-form','metadata-form','output-speed-form','unused-legacy-form'].includes(form.id)&&!form.classList.contains('voice-preview-form'))return;
  e.preventDefault();const submit=$('button[type="submit"], button:not([type])',form);if(submit)submit.disabled=true;
  try{
    const body=Object.fromEntries(new FormData(form));
    if(form.id==='voice-create-form'){
      let v;
      if(body.source==='upload'){
        const file=$('#voice-sample').files[0];if(!file)throw Error('Выберите образец голоса');if(file.size>25*1024**2)throw Error('Образец должен быть до 25 МБ');
        const response=await fetch('/api/voices/upload',{method:'POST',headers:{'X-Studio-Token':state.csrf,'X-Voice-Name':encodeURIComponent(body.name),'X-Reference-Text':encodeURIComponent(body.reference_text)},body:file});
        v=await response.json();if(!response.ok)throw Error(v.error);
      }else v=await api('/api/voices/from-studio',{name:body.name,reference_text:body.reference_text});
      await api(`/api/voices/${v.id}/preview`,{text:previewSample});await refresh();toast('Образец сохранён. Qwen создаёт пробную озвучку.');
    }
    if(form.classList.contains('voice-preview-form')){await api(`/api/voices/${form.dataset.voice}/preview`,{text:body.text});await refresh(false);updateVoices();toast('Пробная озвучка запущена');}
    if(form.id==='manual-story-form'){const w=state.workflows.find(w=>w.id===form.dataset.id);await api(`/api/workflows/${w.id}/edit`,{story_parts:Array.from({length:w.count},(_,i)=>({text:body[`part_${i}`]}))});$('#part-dialog').close();await refresh();toast('История сохранена. Можно создавать озвучку.');}
    if(form.id==='chat-story-form'){const w=state.workflows.find(w=>w.id===form.dataset.id);const result=JSON.parse(body.result);await api(`/api/workflows/${w.id}/chat-result`,{kind:'story',job_id:w.chat_jobs.story.id,parts:result.parts});$('#part-dialog').close();await refresh();toast('История сохранена. Объём каждой части проверен.');}
    if(form.id==='create-form'){const w=await api('/api/workflows',body);$('#create-dialog').close();await refresh(false);location.hash=`workflow/${w.id}`;route();toast('Workflow создан');}
    if(form.id==='output-speed-form'){const before=state.workflows.find(w=>w.id===form.dataset.id)?.output_speed||1;await api(`/api/workflows/${form.dataset.id}/edit`,{output_speed:Number(body.output_speed)});await refresh();toast(Number(body.output_speed)===before?'Скорость сохранена':'Скорость сохранена. Запустите монтаж повторно.');}
    if(form.id==='metadata-form'){const status=form.querySelector('.metadata-status');if(status)status.textContent='Обновляем файлы…';const result=await api(`/api/workflows/${form.dataset.id}/metadata`,{metadata:body});inspectedMetadata.delete(form.dataset.id);await refresh();toast(`Метаданные сохранены. Обновлено файлов: ${result.updated_files}`);}
    if(form.id==='settings-form'){await api('/api/settings',body);await refresh();toast('Настройки сохранены');}
    if(form.id==='voice-form'){if(body.instructions===undefined)body.instructions='';await api(`/api/workflows/${form.dataset.id}/edit`,{voice:body});await refresh();toast('Параметры голоса сохранены');}
    if(form.id==='part-form'){await api(`/api/workflows/${form.dataset.id}/edit`,{part_id:form.dataset.part,...body});await refresh();openPart(form.dataset.id,form.dataset.part);toast('Часть сохранена');}
    if(form.id==='download-form'){await transferVideo('url',body.name||'Видео по ссылке',id=>api('/api/assets/download',{...body,transfer_id:id}));toast('Видео скачано');}
  }catch(err){toast(err.message);if(form.id==='metadata-form'){const status=form.querySelector('.metadata-status');if(status)status.textContent=err.message;}}finally{if(form.classList.contains('voice-preview-form'))updateVoices();else if(form.id==='download-form')updateLibraryTransfers();else if(submit?.isConnected)submit.disabled=false;}
});
installMediaLifecycle(document);
window.addEventListener('hashchange',()=>{stopMedia($('#part-dialog'));$('#part-dialog').close();route();window.scrollTo(0,0);});
for(const dialog of $$('dialog'))dialog.addEventListener('click',e=>{if(e.target===dialog){const r=dialog.getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)dialog.close();}});

// WebMCP uses the same HTTP operations as the visible UI. No parallel hidden state.
let lifecycle;
function registerTools(){
  const context=document.modelContext;if(!context?.registerTool)return;
  lifecycle=new AbortController();
  const schema=(properties={},required=[])=>({type:'object',properties,required,additionalProperties:false});
  const str={type:'string'}, wid={type:'string',description:'Existing workflow ID'};
  const tools=[
    ...clipChatTools({api,refresh}),
    {name:'read_workflow_studio',title:'Прочитать состояние студии',description:'Read workflows, parts, stage status, assets and missing dependencies. No changes.',inputSchema:schema(),annotations:{readOnlyHint:true,untrustedContentHint:true},execute:async()=>{await refresh();return {workflows:state.workflows,assets:state.assets,transfers:state.transfers||[],voices:state.voices||[],dependencies:state.dependencies,manual_export_only:true,clip_workflows:state.clip_workflows||[]};}},
    {name:'navigate_workflow_studio',title:'Открыть раздел студии',description:'Navigate the visible interface to workflows, True Stories, Smart Clips, library, settings or an existing workflow. Does not start processing.',inputSchema:schema({view:{enum:['workflows','library','voices','stories','clips','settings','workflow']},workflow_id:wid},['view']),execute:async input=>{const v=validateInput(input,['view','workflow_id']);if(!['workflows','library','voices','stories','clips','settings','workflow'].includes(v.view))throw Error('Неизвестный раздел');if(v.view==='workflow'&&!state.workflows.some(w=>w.id===v.workflow_id))throw Error('Workflow не найден');location.hash=v.view==='workflow'?`workflow/${v.workflow_id}`:v.view;route();return {view:v.view,workflow_id:v.workflow_id||null};}},
    {name:'create_content_workflow',title:'Создать workflow',description:'Create and persist a workflow from an idea. Does not generate stories or upload to TikTok.',inputSchema:schema({title:str,prompt:str,count:{type:'integer',minimum:1,maximum:20},seconds:{type:'integer',minimum:10,maximum:180},category:{enum:['unboxing','repair']},voice_profile_id:str,story_provider:{enum:['local','chatgpt']}},['title','prompt']),execute:async input=>{const v=validateInput(input,['title','prompt','count','seconds','category','voice_profile_id','story_provider']);const w=await api('/api/workflows',v);await refresh(false);location.hash=`workflow/${w.id}`;route();return {id:w.id,title:w.title,count:w.count,status:'created'};}},
    {name:'prepare_chatgpt_job',title:'Подготовить задание ChatGPT',description:'Persist a story or cover generation brief, status waiting for a chat agent. Does not invoke ChatGPT or generate content. Covers require existing story; story requires no existing parts. Read workflow chat_jobs for job ID, prompt and snapshot.',inputSchema:schema({workflow_id:wid,kind:{enum:['story','covers']}},['workflow_id','kind']),execute:async input=>{const v=validateInput(input,['workflow_id','kind']);const w=await api(`/api/workflows/${validId(v.workflow_id)}/chat-job`,{kind:v.kind});await refresh();return {workflow_id:w.id,job:w.chat_jobs[v.kind]};}},
    {name:'complete_chatgpt_story',title:'Сохранить историю из чата',description:'Persist all newly generated story parts atomically into a waiting story job. Agent writes the story itself; no model API call. Actual word count must fit snapshot limits for EVERY part; rejects stale jobs, existing stories or invalid lengths. Never synthesizes or publishes.',inputSchema:schema({workflow_id:wid,job_id:str,parts:{type:'array',minItems:1,maxItems:20,items:schema({title:str,text:str,caption:str},['title','text','caption'])}},['workflow_id','job_id','parts']),execute:async input=>{const v=validateInput(input,['workflow_id','job_id','parts']);const w=await api(`/api/workflows/${validId(v.workflow_id)}/chat-result`,{kind:'story',job_id:validId(v.job_id),parts:v.parts});await refresh();return {id:w.id,status:'saved',parts:w.parts.map(p=>({id:p.id,index:p.index,title:p.title}))};}},
    {name:'read_prepared_workflow_covers',title:'Прочитать подготовленные обложки',description:'List PNG/JPEG filenames staged in output/generated-covers/<workflow_id>/ within this project, with sizes. Read-only; no file import or image generation. Never reads arbitrary paths.',inputSchema:schema({workflow_id:wid},['workflow_id']),annotations:{readOnlyHint:true,untrustedContentHint:true},execute:async input=>{const v=validateInput(input,['workflow_id']);return api(`/api/workflows/${validId(v.workflow_id)}/prepared-covers`);}},
    {name:'import_prepared_workflow_covers',title:'Сохранить подготовленные обложки частей',description:'Import a batch of already generated local PNG/JPEG files into the waiting cover job. Files MUST be staged in project output/generated-covers/<workflow_id>/; pass basenames only, never paths or base64. Validates job snapshot and part IDs, normalizes to 1080x1920 JPEG, saves all or none, refreshes visible previews. Does not generate images, alter videos, or upload to TikTok.',inputSchema:schema({workflow_id:wid,job_id:str,items:{type:'array',minItems:1,maxItems:20,items:schema({part_id:str,filename:str},['part_id','filename'])}},['workflow_id','job_id','items']),execute:async input=>{const v=validateInput(input,['workflow_id','job_id','items']);const result=await api(`/api/workflows/${validId(v.workflow_id)}/prepared-covers`,{job_id:validId(v.job_id),items:v.items});await refresh();if($('#part-dialog').open&&selectedPart?.wid===v.workflow_id)openPart(v.workflow_id,selectedPart.pid);return result;}},
    {name:'complete_chatgpt_cover',title:'Сохранить обложку из чата',description:'Store a PNG/JPEG generated by the agent image tool for one part of a waiting covers job. Pass raw base64 without data URL prefix, maximum 8 MB decoded. Normalizes to 1080x1920 JPEG; updates visible preview and download. Repeat for each distinct cover. Does not generate images, render video, or send covers to TikTok.',inputSchema:schema({workflow_id:wid,job_id:str,part_id:str,image_base64:str},['workflow_id','job_id','part_id','image_base64']),execute:async input=>{const v=validateInput(input,['workflow_id','job_id','part_id','image_base64']);const w=await api(`/api/workflows/${validId(v.workflow_id)}/chat-result`,{kind:'covers',job_id:validId(v.job_id),part_id:validId(v.part_id),image_base64:v.image_base64});await refresh();if($('#part-dialog').open&&selectedPart?.wid===w.id)openPart(w.id,selectedPart.pid);const p=w.parts.find(p=>p.id===v.part_id);return {id:w.id,part_id:p.id,cover_url:media(p.cover),status:w.chat_jobs.covers.status};}},
    {name:'configure_workflow_output_speed',title:'Настроить скорость итогового видео',description:'Set final playback speed for every part, default 1.0, range 0.5–2.0. Changing it resets rendered video and local draft references, preserves source narration, pronunciation checks, covers and allocated background segments. Original renders stay on disk. Does not render automatically: start render afterwards. Refuses workflows already uploaded to TikTok.',inputSchema:schema({workflow_id:wid,speed:{type:'number',minimum:0.5,maximum:2}},['workflow_id','speed']),execute:async input=>{const v=validateInput(input,['workflow_id','speed']);const w=await api(`/api/workflows/${validId(v.workflow_id)}/edit`,{output_speed:v.speed});await refresh();return {id:w.id,output_speed:w.output_speed,status:'configured',next_stage:'render'};}},
    {name:'configure_workflow_background',title:'Выбрать фон workflow',description:'Stage an existing library video as background. Does not render or download media.',inputSchema:schema({workflow_id:wid,asset_id:str},['workflow_id','asset_id']),execute:async input=>{const v=validateInput(input,['workflow_id','asset_id']);const w=await api(`/api/workflows/${validId(v.workflow_id)}/edit`,{asset_id:v.asset_id});await refresh();return {id:w.id,asset_id:w.asset_id};}},
    {name:'configure_workflow_voice',title:'Настроить голос workflow',description:'Save voice and delivery settings before speech exists. Gradio Base uses the configured reference audio; speed only applies to the OpenAI adapter. Does not synthesize audio.',inputSchema:schema({workflow_id:wid,voice:str,speed:{type:'number',minimum:0.5,maximum:2},instructions:str},['workflow_id','voice','speed','instructions']),execute:async input=>{const v=validateInput(input,['workflow_id','voice','speed','instructions']);const w=await api(`/api/workflows/${validId(v.workflow_id)}/edit`,{voice:{voice:v.voice,speed:v.speed,instructions:v.instructions}});await refresh();return {id:w.id,voice:w.voice};}},
    {name:'update_story_part',title:'Сохранить текст части',description:'Save revised narration and/or caption of an existing part. Changing narration invalidates its audio, review, render and local draft. Cannot edit a part already sent to TikTok.',inputSchema:schema({workflow_id:wid,part_id:str,text:str,caption:str},['workflow_id','part_id']),execute:async input=>{const v=validateInput(input,['workflow_id','part_id','text','caption']);if(v.text===undefined&&v.caption===undefined)throw Error('Укажите текст или подпись');const w=await api(`/api/workflows/${validId(v.workflow_id)}/edit`,{part_id:v.part_id,...(v.text!==undefined?{text:v.text}:{}),...(v.caption!==undefined?{caption:v.caption}:{})});await refresh();return {id:w.id,part_id:v.part_id,status:'saved'};}},
    {name:'cancel_video_download',title:'Остановить скачивание видео',description:'Stop an active URL download and remove its partial files. Read transfers for ID and terminal status. Does not remove completed assets.',inputSchema:schema({transfer_id:str},['transfer_id']),execute:async input=>{const v=validateInput(input,['transfer_id']);const result=await api(`/api/transfers/${validId(v.transfer_id)}/cancel`,{});await refresh();return result;}},
    {name:'download_background_video',title:'Скачать фоновое видео',description:'Download a specific video URL with yt-dlp into the local media library. Waits until the download and video inspection finish. Does not choose or render a workflow background.',inputSchema:schema({url:str,name:str,category:{enum:['unboxing','repair']}},['url','category']),execute:async input=>{const v=validateInput(input,['url','name','category']);const a=await transferVideo('url',v.name||'Видео по ссылке',id=>api('/api/assets/download',{...v,transfer_id:id}));await refresh();return {id:a.id,name:a.name,duration:a.duration,category:a.category,status:'downloaded'};}},
    {name:'clone_content_workflow',title:'Создать копию истории',description:'Create and persist a new workflow copying story parts, voice and background selection. Generated media and uploads are reset, so the copy can use a different voice or fresh video segments.',inputSchema:schema({workflow_id:wid},['workflow_id']),execute:async input=>{const v=validateInput(input,['workflow_id']);const w=await api(`/api/workflows/${validId(v.workflow_id)}/clone`,{});await refresh(false);location.hash=`workflow/${w.id}`;route();return {id:w.id,title:w.title,status:'created'};}},
    {name:'start_story_length_repair',title:'Исправить длину частей',description:'Start rewriting only parts whose word count does not fit their target duration. Preserve originals in revisions and invalidate audio, checks, video and local draft for changed parts. Refuses already uploaded publications. Returns running; read studio for completion.',inputSchema:schema({workflow_id:wid},['workflow_id']),execute:async input=>{const v=validateInput(input,['workflow_id']);return runStage(validId(v.workflow_id),'repair_story');}},
    {name:'create_voice_from_studio_reference',title:'Создать голос Base по текущему образцу',description:'Create and persist a Qwen3-TTS Base 1.7B voice profile using a snapshot of the configured Voice Studio reference audio and its exact transcript. Does not synthesize a preview.',inputSchema:schema({name:str,reference_text:str},['name','reference_text']),execute:async input=>{const v=validateInput(input,['name','reference_text']);const voice=await api('/api/voices/from-studio',v);await refresh();return {id:voice.id,name:voice.name,status:voice.status};}},
    {name:'start_voice_preview',title:'Создать пробную озвучку голоса',description:'Start Qwen Base 1.7B synthesis with a saved voice reference. Saves a playable preview and measures narration speed when complete. Returns running; read studio for result.',inputSchema:schema({voice_id:str,text:str},['voice_id','text']),execute:async input=>{const v=validateInput(input,['voice_id','text']);const voice=await api(`/api/voices/${validId(v.voice_id)}/preview`,{text:v.text});await refresh();return {id:voice.id,status:'running'};}},
    {name:'configure_workflow_voice_profile',title:'Выбрать сохранённый голос',description:'Assign a saved Qwen Base reference voice and its measured narration speed to a workflow before audio exists. Does not synthesize.',inputSchema:schema({workflow_id:wid,voice_id:str},['workflow_id','voice_id']),execute:async input=>{const v=validateInput(input,['workflow_id','voice_id']);const w=await api(`/api/workflows/${validId(v.workflow_id)}/edit`,{voice_profile_id:validId(v.voice_id)});await refresh();return {id:w.id,voice:w.voice};}},
    {name:'start_workflow_processing',title:'Запустить этапы обработки',description:'Start generation, speech, ASR check, rendering or local draft preparation for all or selected parts. Returns running for model/service jobs, or waiting_for_chat for ChatGPT story mode (agent must generate and submit). Pipeline generates locally, synthesizes, automatically checks ASR, renders all parts and exports part N.mp4 plus descriptions.txt. Never uploads to TikTok.',inputSchema:schema({workflow_id:wid,stage:{enum:['generate','speech','check','render','export','pipeline']},part_ids:{type:'array',items:str,minItems:1}},['workflow_id','stage']),execute:async input=>{const v=validateInput(input,['workflow_id','stage','part_ids']);if(!['generate','speech','check','render','export','pipeline'].includes(v.stage))throw Error('Неизвестный этап');const w=await api(`/api/workflows/${validId(v.workflow_id)}/run`,{stage:v.stage,...(v.part_ids?{part_ids:v.part_ids}:{})});await refresh();return {id:w.id,stage:v.stage,status:w.run_status||(w.running?'running':'waiting_for_chat'),message:w.run_message||(w.running?'Poll read_workflow_studio for completion':'Read chat_jobs; agent must generate content and submit result. The site does not call ChatGPT.')};}},
  ];
  for(const tool of tools){try{Promise.resolve(context.registerTool({annotations:{readOnlyHint:false,untrustedContentHint:true},...tool},{signal:lifecycle.signal})).catch(e=>console.warn(`WebMCP ${tool.name}:`,e.message));}catch(e){console.warn(`WebMCP ${tool.name}:`,e.message);}}
}
function validId(id){if(typeof id!=='string'||!/^[a-f0-9]{16}$/.test(id))throw Error('Некорректный ID');return id;}
function validateInput(input,keys){if(!input||typeof input!=='object'||Array.isArray(input)||Object.keys(input).some(k=>!keys.includes(k)))throw Error('Некорректные аргументы');return input;}
window.addEventListener('pagehide',()=>lifecycle?.abort());
window.addEventListener('pageshow',e=>{if(e.persisted)registerTools();});
initProjectDeletion({getState:()=>state,api,refresh,toast},document,location);
initClips({getState:()=>state,esc,media,api,refresh,toast,transferVideo,transferMarkup});
initRuntime({getState:()=>state,esc,api,refresh,toast});
try{await refresh();registerTools();}catch(err){main.innerHTML='<div class="error-box">Не удалось подключиться к локальному серверу. Запустите python3 server.py и обновите страницу.</div>';toast(err.message);}
setInterval(async()=>{
  if(pollBusy||!shouldPoll(state,location.hash,libraryTransfers().some(pendingTransfer)))return;
  pollBusy=true;
  try{const before=new Map(state.workflows.map(w=>[w.id,w.running]));const editing=$('input:focus,textarea:focus,select:focus')||clipsDirty()||runtimeDirty();const inLibrary=location.hash==='#library';const inVoices=location.hash==='#voices';const assetCount=state.assets.length;const clipView=location.hash.startsWith('#clip/');const playing=$$('video',main).some(v=>!v.paused&&!v.ended);await refresh(!inLibrary&&!inVoices&&!editing&&!$('dialog[open]')&&!clipView);if(clipView&&clipsNeedRender({playing,editing}))route();updateRuntime();updateClipsStatus();if(inVoices)updateVoices();updateLibraryTransfers();if(inLibrary){updateLibraryUsage();if(assetCount!==state.assets.length&&$('#library-assets'))$('#library-assets').innerHTML=libraryAssetMarkup();}const completed=state.workflows.filter(w=>before.get(w.id)&&!w.running);if(completed.length){for(const w of completed)toast(w.error||'Обработка завершена');if($('#part-dialog').open&&selectedPart&&completed.some(w=>w.id===selectedPart.wid))openPart(selectedPart.wid,selectedPart.pid);}}catch(err){toast(err.message);}finally{pollBusy=false;}
},2000);
