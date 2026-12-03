import {projects,projectStatus,projectVideoCount} from './studio.js';

export function renderProjectRows(items,state,esc){
  const labels={active:'В работе',waiting:'Ожидает',errors:'Ошибка',ready:'Готово',new:'Новый проект'};
  return `<div class="project-list">${items.map(w=>{
    const status=projectStatus(w,state),type=w.type==='stories'?'True Stories':'Smart Clips';
    return `<article class="workflow-card project-row"><span class="wf-icon" aria-hidden="true">${w.type==='stories'?'✧':'✂'}</span><div class="project-row-content"><h3><a href="${esc(w.href)}">${esc(w.title)}</a></h3><div class="wf-meta"><span>${type}</span><i></i><span>Готовых видео: ${projectVideoCount(w)}</span></div>${w.error?`<p class="project-row-error">${esc(w.error)}</p>`:''}</div><span class="project-status ${status}">${labels[status]}</span><div class="project-row-actions"><a class="btn small" href="${esc(w.href)}">Открыть</a><button class="btn small project-delete" data-project-delete data-kind="${w.type}" data-id="${esc(w.id)}" ${w.running?'disabled':''}>${w.deleting?'Повторить удаление':'Удалить'}</button></div></article>`;
  }).join('')||'<p class="empty">Проектов по этому фильтру нет.</p>'}</div>`;
}

export function initProjectDeletion({getState,api,refresh,toast},document,location){
  document.addEventListener('click',e=>{
    const button=e.target.closest('[data-project-delete]');if(!button||button.disabled)return;
    const w=projects(getState()).find(w=>w.id===button.dataset.id&&w.type===button.dataset.kind);if(!w)return;
    const dialog=document.querySelector('#project-delete-dialog');
    const error=document.querySelector('#project-delete-error');if(error){error.hidden=true;error.textContent='';}
    dialog.dataset.kind=w.type;dialog.dataset.id=w.id;
    document.querySelector('#project-delete-title').textContent='Удалить «'+w.title+'»?';
    const checkbox=document.querySelector('#project-delete-files');checkbox.checked=Boolean(w.deleting_with_files);checkbox.disabled=Boolean(w.deleting);
    dialog.showModal();
  });
  document.addEventListener('submit',async e=>{
    if(e.target.id!=='project-delete-form')return;e.preventDefault();
    const dialog=document.querySelector('#project-delete-dialog'),button=e.target.querySelector('[type="submit"]');button.disabled=true;
    const error=document.querySelector('#project-delete-error');if(error){error.hidden=true;error.textContent='';}
    try{
      const restartMessage='Запущена версия сервера без удаления workflow. Перезапустите tt-factory, обновите страницу и повторите удаление.';
      let capabilities;
      try{capabilities=await api('/api/capabilities');}
      catch(err){if(/Маршрут не найден|Файл не найден|Not Found/i.test(err.message))throw Error(restartMessage);throw err;}
      if(!capabilities.project_deletion)throw Error(restartMessage);
      await api(`/api/projects/${dialog.dataset.kind}/${dialog.dataset.id}/delete`,{confirmed:true,delete_files:document.querySelector('#project-delete-files').checked});
      dialog.close();toast('Workflow удалён');
      const target=dialog.dataset.kind==='stories'?'workflow':'clip';
      if(location.hash===`#${target}/${dialog.dataset.id}`)location.hash='workflows';
      await refresh();
    }catch(err){
      if(error){error.textContent=err.message;error.hidden=false;}
      try{
        await refresh();
        const w=projects(getState()).find(w=>w.id===dialog.dataset.id&&w.type===dialog.dataset.kind);
        if(w?.deleting){const checkbox=document.querySelector('#project-delete-files');checkbox.checked=true;checkbox.disabled=true;}
      }catch{/* Preserve the original deletion error if refreshing also fails. */}
    }finally{if(button.isConnected)button.disabled=false;}
  });
}
