export function projects(state){
  return [...(state.workflows||[]).map(w=>({...w,type:'stories',key:'stories:'+w.id,href:'#workflow/'+w.id})),
    ...(state.clip_workflows||[]).map(w=>({...w,type:'clips',key:'clips:'+w.id,href:'#clip/'+w.id}))]
    .sort((a,b)=>(b.created||0)-(a.created||0));
}
export function projectVideoCount(w){
  return w.type==='clips'?(w.outputs||[]).filter(o=>o.video).length:(w.parts||[]).filter(p=>p.video).length;
}
export function projectStatus(w,state={}){
  if(w.error||w.status==='failed')return 'errors';
  const queued=w.analysis_progress?.state==='waiting'||w.progress?.status==='IN_QUEUE';
  if(w.running)return queued?'waiting':'active';
  if(w.status==='awaiting_chatgpt'||w.analysis_progress?.state==='waiting_chatgpt'||Object.values(w.chat_jobs||{}).some(j=>j.status==='waiting'))return 'waiting';
  if(w.type==='clips')return w.status==='ready'?'ready':['awaiting_selection','selected','rendered'].includes(w.status)||w.pending_analysis?'waiting':'new';
  if(w.parts?.length&&w.parts.every(p=>p.video&&p.draft))return 'ready';
  if(w.parts?.some(p=>p.check&&!p.check.approved))return 'waiting';
  return 'new';
}
export function sectionStatus(type,state){
  const counts={errors:0,active:0,waiting:0};
  for(const w of projects(state).filter(w=>w.type===type)){
    const status=projectStatus(w,state);if(status in counts)counts[status]++;
    if(status!=='waiting'&&(w.chat_analysis?.status==='waiting'||Object.values(w.chat_jobs||{}).some(j=>j.status==='waiting')))counts.waiting++;
  }
  const color=counts.errors?'red':counts.active?'green':counts.waiting?'orange':'neutral';
  return {color,...counts,label:`Ошибок: ${counts.errors}. В работе: ${counts.active}. Ожидают: ${counts.waiting}.`};
}
export function updateNavigation(state,document){
  for(const type of ['stories','clips']){
    const node=document.querySelector(`[data-section-status="${type}"]`);if(!node)continue;
    const status=sectionStatus(type,state);node.className='section-indicator '+status.color;
    node.title=status.label;node.setAttribute('aria-label',status.label);
  }
  const count=document.querySelector('#nav-count');if(count)count.textContent=projects(state).length;
}
export function stopMedia(root){
  for(const player of root?.querySelectorAll?.('audio,video')||[])player.pause();
}
export function installMediaLifecycle(document){
  for(const event of ['close','cancel'])document.addEventListener(event,e=>stopMedia(e.target),true);
}
export function shouldPoll(state,hash,transfersPending=false){
  return ['workflows','stories','clips','clip','settings'].includes(hash.slice(1).split('/')[0])||transfersPending||projects(state).some(w=>w.running||w.chat_analysis?.status==='waiting'||Object.values(w.chat_jobs||{}).some(j=>j.status==='waiting'))||(state.voices||[]).some(v=>v.status==='running');
}
