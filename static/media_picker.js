const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const duration=seconds=>{const s=Math.max(0,Math.floor(seconds||0));return `${Math.floor(s/60)}:${String(s%60).padStart(2,'0')}`;};
export function availableVideos(assets){
  return assets.filter(a=>a.file&&(!a.file_state||a.file_state==='available'))
    .sort((a,b)=>(b.created||0)-(a.created||0)||String(a.id).localeCompare(String(b.id)));
}
export function videoPicker(assets,{selected='',workflowId='',disabled=false}={}){
  const videos=availableVideos(assets);
  return `<fieldset class="video-picker" ${disabled?'disabled':''} ${workflowId?`data-workflow="${esc(workflowId)}"`:''}><legend>Фоновое видео</legend><p class="hint">Новые загрузки — первыми. Выберите карточку или просмотрите ролик.</p><label class="video-auto"><input type="radio" name="asset_id" value="" ${selected===''?'checked':''}><span>Автоматически<span class="video-meta">Использовать свободные остатки всех видео</span></span></label>${selected&&!videos.some(a=>a.id===selected)?'<p class="hint">Выбранное видео недоступно. Выберите другой фон.</p>':''}<div class="video-picker-grid">${videos.map(a=>`<article class="video-choice"><video src="/media/${encodeURIComponent(a.file)}" controls muted playsinline preload="metadata" aria-label="Превью: ${esc(a.name)}"></video><label><input type="radio" name="asset_id" value="${esc(a.id)}" ${selected===a.id?'checked':''}><span><strong>${esc(a.name)}</strong><span class="video-meta">Загружено ${a.created?new Date(a.created*1000).toLocaleString('ru-RU',{day:'2-digit',month:'2-digit',year:'numeric',hour:'2-digit',minute:'2-digit'}):'—'}</span><span class="video-meta">${duration(a.duration)}${a.usage?` · Свободно ${duration(a.usage.free_seconds)}`:''}</span></span></label></article>`).join('')}</div>${!videos.length?'<p class="hint">Загрузите видео в медиатеку, чтобы выбрать фон.</p>':''}</fieldset>`;
}

// Keep the scroll container and video elements alive during workflow polling.
export function retainVideoPicker(previous,replacement,scroll){
  if(!previous||!replacement||previous.dataset.workflow!==replacement.dataset.workflow)return;
  const oldGrid=previous.querySelector('.video-picker-grid'),newGrid=replacement.querySelector('.video-picker-grid');
  if(!oldGrid||!newGrid)return;
  const top=scroll?.top??oldGrid.scrollTop,left=scroll?.left??oldGrid.scrollLeft;
  const catalogue=picker=>JSON.stringify([...picker.querySelectorAll('.video-choice')].map(card=>[
    card.querySelector('input').value,card.querySelector('video').getAttribute('src')]));
  if(catalogue(previous)!==catalogue(replacement)){
    newGrid.scrollTop=top;newGrid.scrollLeft=left;
    return;
  }
  previous.disabled=replacement.disabled||previous.dataset.saving==='true';
  if(previous.dataset.saving!=='true'){
    const selected=replacement.querySelector('input:checked')?.value;
    for(const input of previous.querySelectorAll('input[name="asset_id"]'))input.checked=input.value===selected;
  }
  const metadata=[...replacement.querySelectorAll('.video-meta')];
  previous.querySelectorAll('.video-meta').forEach((node,index)=>{
    if(metadata[index]&&node.textContent!==metadata[index].textContent)node.textContent=metadata[index].textContent;
  });
  replacement.replaceWith(previous);
  oldGrid.scrollTop=top;oldGrid.scrollLeft=left;
}
