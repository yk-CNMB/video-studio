'use strict'
const $=q=>document.querySelector(q),dialog=$('dialog'),form=$('#form')
const stages=['1A','1B','2','3','4','5'], titles=['分镜导演','提示词','首帧生图','视频生成','选秀配音','总装硬检']
const icons={disk:'M3 13l3-9h12l3 9v6H3zM3 13h18m-5 3h1',sd:'M5 21V8l5-5h9v18zM12 6v3m4-3v3',film:'M3 4h18v16H3zM8 4v16M16 4v16M3 9h5m8 0h5M3 15h5m8 0h5',person:'M16 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0M4 21a8 7 0 1 1 16 0',book:'M12 6Q7 3 2 5v14q5-2 10 1 5-3 10-1V5q-5-2-10 1v14'}
const icon=k=>'<svg viewBox="0 0 24 24" aria-hidden="true"><path d="'+icons[k]+'"/></svg>'
const kinds={feedback_agent:'审片修改助手',storyboard:'分镜导演',prompt:'提示词',image:'生图',vision:'视觉审查',repair:'修复',inpaint:'局部重绘',video:'视频生成',tts:'语音合成',listening:'听审'}
const routes=[['storyboard'],['prompt'],['image','vision','repair','inpaint'],['video'],['vision','tts','listening'],[]]
const modes={local_only:'仅本地',local_first:'本地优先',api_first:'API 优先',api_only:'仅 API',custom:'自定义顺序'}
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>'&#'+c.charCodeAt(0)+';')
const list=(xs,f)=>xs.map(f).join('')
const opt=(o,v)=>Object.entries(o).map(([k,t])=>`<option value="${esc(k)}" ${String(v)===k?'selected':''}>${esc(t)}</option>`).join('')
const select=(key,label,o,v)=>`<label>${label}<select name="${key}">${opt(o,v)}</select></label>`
const field=(key,label,value='',type='text',extra='required')=>`<label>${label}<input type="${type}" name="${key}" value="${esc(value)}" ${extra}></label>`
const area=(key,label,value='',req='required')=>`<label>${label}<textarea name="${key}" ${req}>${esc(value)}</textarea></label>`
const check=(key,label,on)=>`<div><input id="f-${key}" type="checkbox" name="${key}" ${on?'checked':''}> <label for="f-${key}" class="group">${label}</label></div>`
const btn=(a,t,id='',cls='')=>`<button type="button" class="${cls}" data-a="${a}" data-id="${esc(id)}">${esc(t)}</button>`
const primary=(a,t,id)=>btn(a,t,id,'primary')
const group=(...x)=>'<div class="group">'+x.join('')+'</div>'
const line=(x,y='')=>'<div class="line">'+x+y+'</div>'
const card=x=>'<div class="card stack">'+x+'</div>'
const small=x=>'<small>'+esc(x)+'</small>'
const json=(s,d={})=>{try{return s?JSON.parse(s):d}catch{return s}}
const pretty=x=>'<pre>'+esc(typeof x==='string'?x:JSON.stringify(x,null,2))+'</pre>'
const empty=(title,desc,action='')=>'<div class="empty">'+icon('film')+'<h2>'+esc(title)+'</h2>'+small(desc)+action+'</div>'
const state=(type,text)=>'<span class="status '+type+'">'+esc(text)+'</span>'
let pid=0,sid=0,eid='',index=0,projects=[],project,detail,tools,providers,archive={},stats={},cfg={},view='shot',seq=0,timer
const base=()=>'/projects/'+pid,shotUrl=()=>base()+'/shots/'+sid
const play=(kind,id)=>base()+'/play/'+kind+'/'+id
const active=()=>projects.find(p=>p.id==pid&&!p.deleted_at)
const stage=()=>stages[index]
const selected=()=>detail?.config[stage()]||{}
function notice(t){const b=$('#toast');b.textContent=t;b.hidden=false;clearTimeout(timer);timer=setTimeout(()=>b.hidden=true,4500)}
async function api(url,body,method=body===undefined?'GET':'POST'){
 const headers={'X-Studio':'1'}
 if(body!=null&&typeof body==='object'&&!(body instanceof Blob)){headers['Content-Type']='application/json';body=JSON.stringify(body)}
 const r=await fetch(url,{headers,method,body,signal:AbortSignal.timeout(method==='GET'?9000:body instanceof Blob?1800000:300000)})
 const data=await r.json().catch(()=>null)
 if(!r.ok)throw Error(typeof data?.detail==='string'?data.detail:data?.detail?.[0]?.msg||'HTTP '+r.status+' · 操作未完成')
 return data
}
const post=(url,body=null)=>api(url,body,'POST')
function edit(title,html,save,label='保存'){
 $('dialog h2').textContent=title
 form.innerHTML=html+'<p class="danger" role="alert"></p>'+(save?'<button class="primary">'+label+'</button>':'')
 form.oninput=null
 form.onsubmit=async e=>{
  e.preventDefault();if(!save)return
  const b=form.querySelector('button.primary');if(b.disabled)return;b.disabled=true
  try{const r=await save(Object.fromEntries(new FormData(form)));await refresh();if(b.isConnected)dialog.close();notice(r?.message||'已保存')}
  catch(err){if(b.isConnected)form.querySelector('[role=alert]').textContent=err.message;else report(err)}
  finally{b.disabled=false}
 }
 if(!dialog.open)dialog.showModal()
}
function hardware(){
 const used=+(100-stats.free).toFixed(1)
 $('#devices').innerHTML=btn('storage','磁盘已用 '+used+'%')
}
async function system(){
 stats=await api('/status');hardware()

}
function rail(){
 const rails=project?project.shots.filter(s=>s.story_episode===eid):[]
 $('#rail').innerHTML='<div class="stack">'+line('<b>项目空间</b>',btn('new','＋ 新建','','ghost'))+
 (active()?'<select aria-label="切换项目" id="project">'+opt(Object.fromEntries(projects.filter(x=>!x.deleted_at).map(x=>[x.id,x.title])),pid)+'</select>'+
 (active().description?'<small class="brief">'+esc(active().description)+'</small>':'')+'<button class="ghost" data-a="people">'+icon('person')+'实体状态圣经</button><button class="ghost" data-a="rules">'+icon('book')+'导演风格手册</button><hr>'+
 line('<b>分集与镜头</b>',small(rails.length+' 镜'))+'<select aria-label="切换分集" id="episode">'+opt(Object.fromEntries(project.episodes.map(e=>[e.id,'第 '+e.seq+' 集 · '+e.title.slice(0,20)])),eid)+'</select>'+
 (eid?btn('original','查看整集原文'):'')+
 (rails.length?group(btn('episode-play','▶ 整集开始','1'),btn('episode-play','Ⅱ 整集暂停','0')):'')+
 (rails.length>80?select('jumpShot','按序号定位',Object.fromEntries(rails.map(s=>[s.id,'镜头 '+s.shot_no])),sid):'')+btn('import','导入小说')+primary('inject','＋ 新建单镜头')+list(rails.length>80?rails.slice(Math.max(0,rails.findIndex(s=>s.id===sid)-35),Math.max(0,rails.findIndex(s=>s.id===sid)-35)+80):rails,s=>`<button class="shot ${s.id===sid&&view==='shot'?'active':''}" data-a="shot" data-id="${s.id}"><b>${s.scene?'场 '+s.scene+' · ':''}镜头 ${String(s.shot_no).padStart(3,'0')}　${s.final_id?'✓':''}</b><small>${esc(s.input_type==='text'?s.excerpt:s.input_type==='image'?'图片导入':'视频导入')}</small></button>`)+
 (rails.length?btn('board','整集分镜板')+group(btn('episode','整集合成'),btn('library','成片库')):'')+'<hr>'+btn('delete','删除当前项目','','ghost danger'):'')+
 (projects.some(p=>p.deleted_at)?btn('trash','已删除项目','','ghost'):'')+'</div>'
 if($('[name=jumpShot]'))$('[name=jumpShot]').onchange=e=>act('shot',e.target.value).catch(report)
 if($('#project'))$('#project').onchange=e=>switchProject(+e.target.value)
 if($('#episode'))$('#episode').onchange=e=>{eid=e.target.value;sid=0;view='shot';refresh(true).catch(report)}
}
function statusAt(i){
 const k=stages[i],s=detail.shot,c=detail.config[k],now=stages.indexOf(detail.stage)
 if(i<stages.indexOf(s.entry_stage)||c.enabled===false)return ['skip','已跳过']
 if(i<now||s.final_id||s.status==='SKIPPED'||s.status==='COMPOSED')return ['done','已完成']
 const last=detail.logs.find(x=>x.stage===k&&!['event','review'].includes(x.status))
 if(last?.status==='error')return ['error','报错']
 if(i>now)return ['idle','未开始']
 if(s.needs_review||s.status.endsWith('_REVIEW')||i===0&&detail.board?.state==='approval'||detail.board?.state==='review'&&i===0)return ['manual','等待人工确认']
 const jobs=detail.jobs.filter(x=>String(x.stage)===k)
 if(jobs.some(j=>['failed','unknown'].includes(j.state)))return ['error','报错']
 const running=jobs.find(j=>j.state==='running'||['running','downloading','submitting'].includes(j.phase))
 if(running||last?.status==='running'){
  const pos=json(running?.progress,[])
  const value=Array.isArray(pos)&&pos[2]>0&&Number.isFinite(pos[1])?' · '+Math.min(100,Math.round(100*pos[1]/pos[2]))+'%':''
  return ['running',(running?.label||'运行中')+value]
 }
 if(!detail.automation.mode&&detail.automation.note==='已暂停')return ['manual','已暂停']
 if(i===3&&!jobs.some(j=>j.manual)&&(detail.config['3'].pause_before_video||!detail.automation.mode))return ['manual','等待播放']
 if(i===3&&detail.video_wait)return ['waiting','等待图片和分镜']
 if(last?.status==='waiting'||s.status.endsWith('WAITING'))return ['waiting','等待工具']
 return ['idle','待执行']
}
const reviews=['分镜审查','','首帧审查','视频审查','配音审查','成片审查']
const shortTitles=['分镜','提示词','首帧','视频','配音','总装']
const kindsByStep=['board','','image','video','audio','master']
let screening=false
const previewIds=new Map()
const stagePath=()=> '#/projects/'+pid+'/shots/'+sid+'/stages/'+stage()+(screening?'/review':'')
const canReview=i=>!!reviews[i]&&i>=stages.indexOf(detail.shot.entry_stage)
function currentSamples(i){
 if(i===0)return (detail.drafts||[]).map(d=>({...d,id:d.version}))
 if(i===5)return detail.masters
 return assets(kindsByStep[i])
}
function progressState(){
 const states=stages.map((k,i)=>statusAt(i))
 const enabled=states.filter(x=>x[0]!=='skip')
 const done=enabled.filter(x=>x[0]==='done').length
 const live=states.findIndex(x=>!['skip','done'].includes(x[0]))
 return {states,done,total:enabled.length,live}
}
function steps(){
 const {states,done,total,live}=progressState()
 const nav=$('#steps')
 if(!nav.querySelector('.flow')){
  nav.innerHTML='<div class="flow-info"><div id="transport"></div><div><b>制作进度</b> <span id="tally"></span></div><div class="live-stage"></div></div>'+
   '<div class="flow">'+list(stages,(k,i)=>`<div class="stop">
    <div class="connection"><div class="travel"></div></div>
    <button class="station" data-a="step" data-id="${i}"><span class="pin"></span><b><span>${titles[i]}</span><em>${shortTitles[i]}</em></b><small></small></button>
    ${reviews[i]?`<button class="checkpoint" data-a="review" data-id="${i}" aria-label="${reviews[i]}"><span>${reviews[i]}</span><em>审查</em><i></i></button>`:''}
   </div>`)+'</div>'
 }
 $('#tally').textContent=done+' / '+total+' 步完成'
 $('.live-stage').innerHTML=live<0?state('done',total?'已完成':'全部跳过'):state(states[live][0],stages[live]+' '+titles[live]+' · '+states[live][1])
 nav.querySelectorAll('.stop').forEach((el,i)=>{
  const [type,label]=states[i],active=i===index&&view==='shot',main=el.querySelector('.station'),sub=el.querySelector('.checkpoint')
  el.className='stop '+type+(i===live?' current':'')+(active?' chosen':'')
  main.classList.toggle('active',active)
  main.setAttribute('aria-current',active&&!screening?'step':'false')
  main.querySelector('.pin').textContent=type==='done'?'✓':type==='skip'?'–':stages[i]
  main.querySelector('small').textContent=label
  main.title=stages[i]+' '+titles[i]+' · '+label
  const match=label.match(/(\d+)%/)
  const progress=match?Math.min(100,+match[1]):0
  el.querySelector('.travel').style.width=(live<0||i<live?100:type==='running'?progress:0)+'%'
  if(sub){
   sub.hidden=!canReview(i)
   const n=currentSamples(i).length
   sub.querySelector('i').textContent=n||''
   sub.classList.toggle('selected',active&&screening)
   sub.setAttribute('aria-pressed',String(active&&screening))
  }
 })
}
function goStage(i,review){
 index=i;view='shot';screening=review&&canReview(i)
 if(location.hash!==stagePath())history.pushState(null,'',stagePath())
 render()
 if(!matchMedia('(prefers-reduced-motion: reduce)').matches)$('#desk').animate([{opacity:.7},{opacity:1}],{duration:160})
 window.scrollTo({top:0,behavior:'instant'})
 // The browser may restore the previous dialog trigger's scroll anchor after layout.
 requestAnimationFrame(()=>{if(index===i&&view==='shot'&&!dialog.open)window.scrollTo({top:0,behavior:'instant'})})
}
let drag=null
const strip=$('#steps')
function clearDrag(){
 strip.querySelectorAll('.aim').forEach(el=>el.classList.remove('aim'))
 drag=null
}
strip.addEventListener('pointerdown',e=>{
 const target=e.target.closest('.station')
 if(!target||e.button!==0)return
 drag={x:e.clientX,from:+target.dataset.id,to:+target.dataset.id,ptr:e.pointerId}
})
strip.addEventListener('pointermove',e=>{
 if(!drag||drag.ptr!==e.pointerId||Math.abs(e.clientX-drag.x)<6&&!drag.moved)return
 if(!drag.moved)strip.setPointerCapture(e.pointerId)
 drag.moved=true
 const area=$('.flow').getBoundingClientRect()
 drag.to=Math.max(0,Math.min(5,Math.floor((e.clientX-area.left)*6/area.width)))
 strip.querySelectorAll('.stop').forEach((el,i)=>el.classList.toggle('aim',i===drag.to))
})
strip.addEventListener('pointerup',e=>{
 if(drag?.moved&&drag.ptr===e.pointerId)goStage(drag.to,false)
 clearDrag()
})
strip.addEventListener('pointercancel',clearDrag)
strip.addEventListener('keydown',e=>{
 const button=e.target.closest('.station')
 if(!button||!['ArrowLeft','ArrowRight'].includes(e.key))return
 e.preventDefault()
 const i=Math.min(5,Math.max(0,+button.dataset.id+(e.key==='ArrowRight'?1:-1)))
 goStage(i,false);strip.querySelectorAll('.station')[i].focus({preventScroll:true})
})
function boardView(board){
 const shots=board.shots||[board]
 return list(shots,x=>card(line('<h3>'+esc(x.framing||'分镜')+' · '+esc(x.camera)+'</h3>',small((x.duration_ms||0)/1000+' 秒'))+
 '<p class="text">'+esc(x.action)+'</p>'+small('光线 '+(x.lighting||'—')+' · 转场 '+(x.transition||'—'))+
 list(x.dialogue||[],l=>'<p>'+esc(l.text)+'　'+small(l.emotion)+'</p>')+
 (x.continuity?'<div class="api-guide"><b>镜头衔接 · 本镜结束时</b><p class="text">'+esc(x.continuity)+'</p></div>':'')+
 '<b>实体状态变化</b>'+(list(x.changes||[],v=>line(esc(project.people.find(p=>p.id===v.entity)?.entity_name||v.entity),esc(v.state)))||small('无变化'))+
 '<details><summary>结构化分镜</summary>'+pretty(x)+'</details>'))
}
function render(){
 rail()
 const has=!!detail&&view==='shot'
 $('#steps').hidden=!detail
 if(detail)steps()
 if(!has||!canReview(index))screening=false
 $('#agentTab').hidden=!has||!canReview(index)
 $('#agentTab').textContent=screening?'对话':'审查'
 $('#agent').hidden=!screening
 $('#desk').classList.toggle('screening',screening)
 if(!has)$('#agent').innerHTML=''
 $('#logs').hidden=!has;$('#settings').hidden=!has||screening
 $('#desk').classList.toggle('wide',!has)
 $('#crumb').innerHTML=line('<div>'+small(active()?.title||'VIDEO STUDIO')+'<h1>'+esc(view==='people'?'实体状态圣经':view==='rules'?'导演风格手册':has?'镜头 '+String(detail.shot.shot_no).padStart(3,'0'):'制片工作台')+'</h1></div>',
 group(eid?btn('original','原文'):'',view!=='shot'?btn('back','返回流水线'):'',btn('preflight','检查工具'),btn('refresh','刷新'),active()?primary('inject','＋ 新建单镜头'):primary('new','＋ 新建项目')))
 automatic()
 if(view==='people')return people()
 if(view==='rules')return rules()
 if(!has){
  $('#output').innerHTML='<div class="stack landing"><span class="eyebrow">PROJECT　/　'+(active()?'01':'00')+'</span><h1>'+(active()?'添加第一个镜头':'建立制片项目')+'</h1><p class="muted">'+(active()?'从文本、图片或视频开始。选择入口后，前面的步骤会自动标记为已跳过。':'每个项目有独立的角色、参考图、导演手册和镜头。')+'</p>'+
   (active()?'<div class="grid">'+list([['1A','小说文本','分镜导演'],['2','上传图片','首帧质检或视频生成'],['4','上传视频','选秀配音或总装硬检']],([k,t,d])=>`<button class="card stack" data-a="inject" data-id="${k}"><span class="eyebrow">${k} →</span><b>${t}</b><small>${d}</small></button>`)+'</div>':primary('new','创建第一个项目'))+'</div>';return
 }
 output();logs();panel()
 const route=stagePath()
 if(location.hash!==route)history.replaceState(null,'',route)
 document.title=titles[index]+' · 镜头 '+detail.shot.shot_no+' · 映序'
 if(screening)loadAgent().catch(report)
 else $('#agent').innerHTML=''
}
function people(){
 $('#output').innerHTML=line('<h2>角色 · 道具 · 场景</h2>',primary('entity','＋ 添加实体'))+'<div class="grid">'+
 (list(project.people,p=>card((p.ref?'<img alt="参考图" src="'+play('ref',p.ref)+'">':'')+line('<h2>'+esc(p.entity_name)+'</h2>',small(p.entity_type))+'<p class="text">'+esc(p.physical_state)+'</p>'+small(p.voice||'未指定音色')+group(btn('entity','编辑',p.id),btn('character-log','状态变化',p.id),btn('ref',p.ref?'替换参考图':'上传参考图',p.id))))||empty('暂无实体','添加角色、道具或场景设定。'))+'</div>'
}
function rules(){
 $('#output').innerHTML=line('<h2>项目规则与模板</h2>',group(btn('style-image','从图片提取画风'),primary('rule','＋ 新增条目')))+'<div class="grid">'+list(['visual','audio'],k=>'<div class="stack"><b>'+(k==='visual'?'视觉':'音频')+'</b>'+
 (list(project.rules.filter(r=>r.category===k),r=>card(line(small(r.template?'Prompt 模板':'导演规则'),state(r.enabled?'done':'skip',r.enabled?'已启用':'已停用'))+'<p class="text">'+esc(r.rule_text)+'</p>'+group(btn('rule','编辑',r.id),btn('toggle',r.enabled?'停用':'启用',r.id))))||small('暂无规则'))+'</div>')+'</div>'
}
function assets(kind){return detail.assets.filter(a=>a.asset_type===kind&&a.cleanup_status==='kept')}
function sampleName(a){
 if(index===0)return '分镜稿 R'+a.version
 if(index===5)return '成片 R'+a.revision+(a.final_asset?' · #'+a.final_asset:'')
 return (a.variant_label||'版本 '+a.version_no)+' · #'+a.id
}
function currentSample(){
 const rows=currentSamples(index)
 const id=previewIds.get(agentUrl())
 return rows.find(x=>x.id===id)||rows.find(x=>!x.is_final_selected&&x.id!==detail.shot.final_id)||rows[0]
}
function targetName(t){
 if(!t)return '通用描述'
 return [t.platform==='API'?t.provider:t.platform,t.model||'未知型号 · 通用描述',...(t.loras||[]).map(l=>'LoRA '+l.name)].filter(Boolean).join(' · ')
}
function generatorLabel(a){
 const info=json(a?.generator,null)
 if(!info)return ''
 const names=[...new Set((Array.isArray(info)?info:[info]).flatMap(x=>Object.values(x).map(targetName)))]
 return names.length?small('实际生成 · '+names.join(' / ')):''
}
function player(a,kind,role){
 const source=play(kind==='master'?'master':'asset',a.id)
 const title=role+' · '+sampleName(a)
 let media=''
 if(kind==='board')return boardView(json(a.board))
 if(kind==='image')media=`<img alt="${esc(title)}" src="${source}">`
 else if(kind==='audio')media=`<audio aria-label="${esc(title)}" controls preload="metadata" src="${source}"></audio>`
 else if(kind==='master'&&a.state!=='passed')return empty(a.state==='hold'?'硬检未通过':'等待合成','请查看下方硬检报告。')
 else media=`<video aria-label="${esc(title)}" playsinline controls preload="metadata" src="${source}"></video>`
 return '<div class="monitor '+kind+'">'+media+
  (kind==='image'?btn('enlarge','放大',a.id,'zoom'):'')+'</div>'+generatorLabel(a)
}
function qualityLabel(a){
 if(index===0)return small(a.version?'R'+a.version:'已确认')
 if(index===5)return state(a.state==='passed'?'done':a.state==='hold'?'error':'waiting',a.state==='passed'?'硬检通过':a.state==='hold'?'未通过':'待合成')
 if(a.hard_check_passed===0)return state('error','存在硬伤')
 return state(a.hard_check_passed?'done':'waiting',a.hard_check_passed?(a.is_final_selected?'已选定':a.is_best_so_far?'当前优胜':'无硬伤'):'待审')
}
function screeningRoom(){
 const d=detail,s=d.shot,kind=kindsByStep[index],rows=currentSamples(index),a=currentSample()
 if(a)previewIds.set(agentUrl(),a.id)
 const chosen=index===5?rows.find(x=>x.id===s.final_id&&x.confirmed_at):
  index===0?(s.storyboard_json?{board:s.storyboard_json,version:d.board?.state==='approved'?d.board.version:null}:null):
  rows.find(x=>x.is_final_selected)
 const locked=!!s.final_id
 const title=['已确认分镜','','已选首帧','主干视频','已选配音','最终成片'][index]
 const pickName=['确认放行','','采用此首帧','采用此主干视频','采用此配音','确认成片并清理候选'][index]
 const same=!!chosen&&!!a&&(index===0?chosen.version===a.version:chosen.id===a.id)
 const canPick=a&&!locked&&!same&&selected().enabled!==false&&
  (index===0?d.board?.state==='approval'&&a.version===d.board.version:index===5?a.state==='passed':
    a.hard_check_passed!==0&&(index!==2||a.hard_check_passed))
 const report=d.review_reports.find(r=>r.stage===stage()&&r.sample===a?.id)
 const audit=report&&JSON.parse(report.report)
 const blocked=index===5&&audit&&(audit.hard_fault||audit.winner==='A')
 const choose=blocked?small('审查未通过，修改后请重新合成'):canPick?primary(index===0?'approve':index===5?'confirm':'select',pickName,a.id):''
 const choices=list(rows,x=>btn('sample',sampleName(x)+(x.is_best_so_far?' ★':''),x.id,x.id===a?.id?'focused':''))
 const left='<div class="bin samples">'+line('<h3>样片区 <small>'+rows.length+'</small></h3>',a?qualityLabel(a):small('暂无版本'))+
  (a?player(a,kind,'样片')+line('<b>'+esc(sampleName(a))+'</b>',a.is_best_so_far?'<span class="best">★ 当前优胜</span>':'')+
  '<div class="take-list">'+choices+'</div>'+(same?state('done','当前样片已选定'):choose):'<div class="monitor">'+empty('还没有样片','执行本步后，在这里切换候选版本。',btn('step','前往制作',index))+'</div>')+'</div>'
 const right='<div class="bin finished">'+line('<h3>成品区</h3>',chosen?state('done',index===5?'已锁定':'已选定'):small('等待确认'))+
  (chosen?player(chosen,kind,'成品')+line('<b>'+title+'</b>',index===0?small('正式分镜'):small(sampleName(chosen))):
  '<div class="monitor">'+empty('尚未选定'+title.replace(/^已(确认|选)/,''),index===5?'通过硬检并确认后，成片将锁定在这里。':'在样片区比较后，选择本步的正式版本。')+'</div>')+
  (chosen&&index!==0?qualityLabel(chosen):'')+'</div>'
 const reports=[]
 if(index===2)reports.push(small('版本按本镜头图片顺序编号，# 是全库素材编号。首轮胜者有硬伤时，依次复查其他候选。'))
 if(a?.qc_feedback_json)reports.push(pretty(json(a.qc_feedback_json)))
 if(index===2){
  const words={generate:'生成图片',compare:'两张对比',check:'检查',reference:'角色与参考图',physics:'物理设定',anatomy:'手部与人体',atmosphere:'光影氛围',repair:'修复方案',rewrite:'改写提示词',camera:'调整机位',prompt:'整理提示词',weights:'调整权重',inpaint:'局部重绘'}
  reports.push(list(d.reviews,r=>{
   const value=json(r.result),name=words[r.criterion]||words[r.step]||r.step
   const score=value.winner?state('done','本次对比选择 #'+value.winner):value.hard_fault!=null?state(value.hard_fault?'error':'done',value.hard_fault?'存在硬伤':'无硬伤'):''
   const explanation=value.reason||value.instruction||value.invalid
   return '<details><summary>第 '+r.round+' 轮 · '+esc(name)+(r.candidate?' · 图 #'+r.candidate+(r.opponent?' 对 #'+r.opponent:''):'')+' '+score+'</summary>'+
    (value.action?small(words[value.action]||value.action):'')+(explanation?'<p>'+esc(explanation)+'</p>':pretty(value))+'</details>'
  }))
 }
 if(index===4){
  const vs=json(d.audition[0]?.videos,[])
  reports.push(list(vs.filter(v=>v.proxy),v=>'<details><summary>480p 选秀样片 #'+v.id+'</summary><video controls preload="none" src="'+play('proxy',v.id)+'"></video></details>'))
  reports.push(list(d.dialogue,l=>line(small(l.start_ms+' – '+l.end_ms+' ms'),'<span>'+esc(l.text)+'</span>')))
 }
 if(index===5&&a)reports.push(list(d.checks.filter(r=>r.composition===a.id),r=>'<details><summary>硬检报告 · 第 '+r.attempt+' 次</summary>'+pretty(json(r.report))+'</details>'))
 const tools=index===2?group(btn('revert','回到 1B 改词','1B'),btn('revert','回到 1A 换机位','1A'),btn('redo','打回重跑')):index===0&&d.board?.state==='approval'?btn('reject','修改重跑'):''
 $('#output').innerHTML=line(group('<h2>'+reviews[index]+'</h2>',state(...statusAt(index))),btn('step','返回制作',index))+
  '<div class="compare">'+left+right+'</div>'+
  (a&&!canPick&&!locked&&!same&&index===2?small('完整检查后才能手动选用，存在硬伤的图片不能放行。'):'')+
  (tools&&!locked?'<div class="review-actions">'+tools+'</div>':'')+
  (reports.join('')?'<div class="stack findings"><b>审查记录</b>'+reports.join('')+'</div>':'')

}
function reviewLink(){
 const count=currentSamples(index).length
 return '<button class="inspect" data-a="review" data-id="'+index+'"><span>'+reviews[index]+'</span><span>'+count+' 个样片 · 对比成品 · 修改对话　→</span></button>'
}
function output(){
 if(screening)return screeningRoom()
 const d=detail,s=d.shot,b=d.board,off=selected().enabled===false,prior=index<stages.indexOf(s.entry_stage)
 let html=''
 if(index===0){
  const board=json(b?.board||s.storyboard_json,null)
  html=card(line('<h3>'+(d.planning.scene?'场景 '+d.planning.scene+' · 第 '+d.planning.beat+' 镜 · 约 '+d.planning.seconds+' 秒':'单镜头')+'</h3>',small('镜头衔接 · AI 自动生成'))+
   (d.planning.previous_notes?small('上一镜结束时 · '+d.planning.previous_notes):'')+
   (d.planning.notes&&!board?.continuity&&!board?.shots?.[0]?.continuity?small('已确认的衔接 · '+d.planning.notes):'')+small('原文')+'<p class="text">'+esc(s.input_source)+'</p>')+
   (board?boardView(board):small('生成分镜时，AI 会同时记录本镜结束时的状态，确认后自动交给下一镜。'))+(b?.feedback?pretty(b.feedback):'')+
   (b?.state==='approval'?group(primary('approve','确认放行'),btn('reject','修改重跑')):group(d.automation.mode?'':primary('run','执行分镜'),btn('redo','修改重跑')))
 }
 if(index===1){
  const p=json(s.prompt_json)
  html=card(small(d.prompt_target?'写词时 · '+targetName(d.prompt_target):'当前候选 · '+targetName(d.targets?.image))+(p.description?small('通用画面描述')+pretty(p.description):'')+small('正向 Prompt')+pretty(p.positive||'尚未生成')+small('负面词')+pretty(p.negative||'—')+small('LoRA / 参考图')+pretty({loras:p.loras||[],references:p.references||[]}))+
   group(d.automation.mode?'':primary('run','生成提示词'),btn('prompt','微调并重跑'),btn('prompt-history','历史与恢复'),btn('redo','重写提示词'))
 }
 if(index===2){
  html=card(line('<h3>首帧生成与精修</h3>',state(...statusAt(2)))+
   small('优先生图 · '+targetName(d.targets?.image))+small('已生成 '+assets('image').length+' 张 · '+d.reviews.length+' 条审查记录')+
   group(d.automation.mode?'':primary('run','手动执行一次'),btn('tail','上一镜尾帧'),btn('revert','返回提示词','1B')))
 }
 if(index===3){
  const jobs=d.jobs.filter(j=>j.stage===3&&j.label)
  html=card(line('<h3>视频队列</h3>',state(...statusAt(3)))+
   small('优先视频 · '+targetName(d.targets?.video))+(d.video_wait?small(d.video_wait+'。'):'')+
   (list(jobs,j=>line('<b>'+esc(j.label)+'</b>',small([j.name,j.phase||j.state,j.progress].filter(Boolean).join(' · '))))||small('选定首帧后生成 V1、V2、V3 三个候选。')))
 }
 if(index===4)html=card(line('<h3>选秀与配音</h3>',state(...statusAt(4)))+small('优先配音 · '+targetName(d.targets?.tts))+small('已生成 '+assets('audio').length+' 个配音版本')+
   group(d.automation.mode?'':primary('run','手动执行一次'),small(d.audition[0]?.phase||'暂无听审结果')))
 if(index===5){
  const choices=k=>Object.fromEntries(assets(k).map(a=>[a.id,(a.variant_label||k)+' · #'+a.id]))
  const picked=k=>assets(k).find(a=>a.is_final_selected)?.id
  html=(s.final_id?'':card(select('video','视频',choices('video'),picked('video'))+select('audio','音轨',{'':'自动 / 原生音轨',...choices('audio')},picked('audio')||'')+primary('mix','合成并硬检')))+
  (d.cleanup.length?card('<b>清理记录</b>'+list(d.cleanup,c=>small('#'+c.asset+' · '+(c.error||c.state)))+(d.cleanup.some(c=>c.error)?btn('retry_cleanup','重试清理'):'')):'')
 }
 $('#output').innerHTML=line('<h2>'+stage()+'　'+titles[index]+'</h2>',prior||s.final_id?state('done',prior?'入口前已跳过':'成片锁定'):btn('switch',off?'已跳过':'已开启','','switch '+(off?'':'on')))+
 '<div class="stack">'+(prior?empty('入口前步骤','本镜头从阶段 '+s.entry_stage+' 开始。'):off?empty('该步骤已关闭','重新开启后可以继续制作。'):html+(canReview(index)?reviewLink():''))+'</div>'
}

function logs(){
 const names={run:'执行',approve:'确认放行',reject:'打回修改',redo:'重跑排队',save:'保存提示词',select:'手动选择',release:'视频放行',mix:'合成',confirm:'成片确认',retry_cleanup:'重新清理'}
 const labels={done:'完成',event:'记录',waiting:'等待工具',running:'运行中',error:'错误',review:'审查',submitted:'已提交',skipped:'已跳过'}
 const events=[...detail.logs.filter(x=>x.stage===stage()),...detail.events.filter(x=>String(x.stage)===stage()).map(x=>({...x,action:'任务 #'+x.job_id,status:x.state==='failed'?'error':x.state,detail_json:JSON.stringify({描述:x.detail,重试:x.retries})}))].sort((a,b)=>b.created_at-a.created_at)
 const lastError=events.find(e=>e.status==='error'&&e.error_message)
 const headline=lastError&&lastError.error_message
 const tip=
  headline==='invalid'?'旧版只保存了校验失败标记。本次已兼容带 Markdown 标记的 JSON。':
  headline?.includes('429')?'服务商限流，请等待冷却结束。':''
 const waiting=events[0]?.status==='waiting'&&events.find(e=>e.status==='waiting'&&e.error_message&&events[0].created_at-e.created_at<605)
 const waitInfo=waiting?card('<b>正在等待</b><p class="text">'+esc(waiting.error_message)+'</p>'):''
 const banner=lastError?'<div class="event error"><b>最近一次报错 · '+esc(new Date(lastError.created_at*1000).toLocaleString())+'</b><p class="text">'+esc(headline)+'</p>'+small(tip)+'</div>':''
 const html=waitInfo+banner+line('<h2>执行时间线</h2>',small(events.length+' 条记录'))+'<div class="events">'+(list(events,l=>{
  const x=json(l.detail_json),err=l.status==='error',meta=[l.provider,l.model,x.ms!=null?x.ms+' ms':'',x.round?'第 '+x.round+' 轮':'',x.cooldown?'已冷却，尝试其他工具':''].filter(Boolean).join(' · ')
  return '<div class="event '+(err?'error':'')+'">'+line('<b>'+esc(names[l.action]||l.action)+' · '+esc(labels[l.status]||l.status)+'</b>',small(new Date(l.created_at*1000).toLocaleString()))+small(meta)+(x.code?small('错误码 '+x.code):'')+(x.advice?small(x.advice):'')+(x.preview?'<details><summary>模型回复片段</summary><p class="text">'+esc(x.preview)+'</p></details>':'')+(l.error_message?'<p class="text">'+esc(l.error_message)+'</p>':'')+(Object.keys(x).length?'<details '+(err?'open':'')+'><summary>执行详情</summary>'+pretty(x)+'</details>':'')+'</div>'
 })||'')+'</div>'
 if($('#logs').dataset.key!==html){$('#logs').innerHTML=events.length?html:'<h2>执行时间线</h2>'+small('暂无执行记录，运行后将在这里显示调用详情。');$('#logs').dataset.key=html}
}
function panel(){
 const c=selected(),labels=['人工分镜确认','干净 Prompt 重写','图片最多审查几轮','允许视频 API 兜底','音色与听审','分离人声保留环境音']
 const val=[c.require_storyboard_approval??!!cfg.require_storyboard_approval,null,c.max_qc_rounds??cfg.max_qc_rounds,c.allow_cloud_video_fallback??false,null,c.separate??false][index]
 $('#panel').innerHTML='<div class="stack">'+([0,2,4,5].includes(index)?line('<b>审查轮数</b>',state(c.limit_rounds===false?'waiting':'done',c.limit_rounds===false?'不限 · 直到通过':'上限 '+(c.max_qc_rounds??cfg.max_qc_rounds??4)+' 轮')):'')+(index!==2&&val!=null?line('<b>'+labels[index]+'</b>',state(val?'done':'skip',typeof val==='boolean'?(val?'开启':'关闭'):val+' 轮')):'')+
 group(btn('config','只改此镜头'),btn('default','修改整个项目'),btn('reset','恢复项目设置'))+
 ([2,3].includes(index)?videoSettings():'')+
 (index===5?small('总装和硬检在本地使用 FFmpeg，无需填写 API。保留环境音需要先接入人声分离工具。'):'')+
 (routes[index].length?'<hr><b>本步工具和 API</b>'+small('每个项目都能用，改动会同步到所有项目。')+
 list(routes[index],toolCard):'')+
 '</div>'
 countdown()
}
function videoSettings(){
 const pause=!!detail.config['3'].pause_before_video
 return card('<h3>图片和视频的制作顺序</h3>'+small('先反复审图和修改，合格后再做视频。')+btn('priority',priorities[detail.config['3'].image_priority||'all'])+
 '<div class="order">'+list(['图片合格后自动做视频','图片合格后暂停，等我按播放'],(t,i)=>btn('order',(+pause===i?'✓  ':'')+t,i,+pause===i?'primary':''))+'</div>'+
 small('生图和视频页共用这个选择。视频 API 通常很贵，推荐本地显卡。视频接口需单独确认。本地优先和自定义顺序还需在本步设置允许兜底。'))
}
function automatic(){
 const box=$('#automatic')
 box.hidden=view!=='shot'||!detail||!!detail.shot.final_id||['COMPOSED','SKIPPED'].includes(detail.shot.status)
 if($('#transport'))$('#transport').hidden=box.hidden
 if(box.hidden)return
 const {mode,note}=detail.automation
 const play=$('#transport')
 const label=mode?'暂停':'播放'
 const path=mode?'M6 4h4v16H6zM14 4h4v16h-4z':'M6 3l15 9-15 9z'
 if(play.dataset.mode!==String(mode))play.innerHTML='<button data-a="continuous" data-id="'+(mode?0:1)+'" aria-label="'+label+'" title="'+label+'"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="'+path+'"/></svg></button>'
 play.dataset.mode=String(mode)
 const message=note==='unknown prompt task'?'缺少分镜，请回到分镜导演修改重跑，或在提示词页手动填写。':note||'已暂停，按播放继续'
 box.textContent=message
}
function countdown(){
 document.querySelectorAll('[data-until]').forEach(n=>{const secs=Math.ceil(+n.dataset.until-Date.now()/1000);n.textContent=secs>0?'冷却 '+secs+' 秒':''})
}
setInterval(countdown,1000)
async function refresh(focus=false){
 const ticket=++seq
 const [catalog,originals,graphs,ready,ps,t,p,c,reviewConfig]=await Promise.all(['/api-presets','/imports','/workflows','/readiness','/projects','/tools','/api_providers','/system_settings','/reviews'].map(x=>api(x)))
 if(ticket!==seq)return
 apiPresets=catalog;imports=originals;reviewPolicies=reviewConfig;workflows=graphs;readiness=ready;projects=ps;tools=t;providers=p;cfg=Object.fromEntries(c.map(x=>[x.key,x.value]))
 if(!active()){pid=projects.find(x=>!x.deleted_at)?.id||0;view='shot'}
 const data=pid?await api(base()):null
 if(ticket!==seq)return
 project=data
 if(sid&&!eid)eid=data?.shots.find(s=>s.id===sid)?.story_episode||''
 if(!data?.episodes.some(e=>e.id===eid))eid=data?.episodes[0]?.id||''
 if(!data?.shots.some(s=>s.id===sid&&s.story_episode===eid))sid=data?.shots.find(s=>s.story_episode===eid)?.id||0
 const d=sid?await api(shotUrl()):null
 if(ticket!==seq)return
 detail=d
 if(focus&&d){
  index=stages.indexOf(d.stage)
  screening=canReview(index)&&(d.board?.state==='approval'&&index===0||d.shot.status.endsWith('_REVIEW')||!!d.shot.final_id||d.shot.status==='COMPOSED')
 }
 render()
}
function report(err){
 if(err.name==='TimeoutError'||err instanceof TypeError&&/fetch|network/i.test(err.message)){
  $('#offline').hidden=false;$('#offline').textContent='连接中断，正在重连。写入不会自动重试，请恢复后核对。'
 }else notice(err.message)
}
async function poll(){
 if(!document.hidden)try{
  const ticket=seq
  await system()
  if(!$('#offline').hidden){await refresh();$('#offline').hidden=true}
  else if(detail){
   const next=await api(shotUrl())
   if(ticket===seq&&next.shot.id===sid){
    const changed=JSON.stringify(next)!==JSON.stringify(detail)
    detail=next;steps();automatic()
    if(changed&&view==='shot'&&!dialog.open){
     logs()
     if(screening&&$('#agent').dataset.path!==threadKey())loadAgent().catch(report)
     if(![...document.querySelectorAll('video,audio')].some(x=>!x.paused)&&!document.activeElement.closest('input,textarea,select,#agent'))output()
    }
   }
  }
 }catch(e){report(e)}
 setTimeout(poll,detail?.jobs.some(j=>j.phase==='running')?2000:5500)
}
function switchProject(id){pid=id;sid=0;eid='';view='shot';$('#rail').classList.remove('open');refresh(true).catch(report)}
let apiPresets=[]
function presetFor(id){
 return apiPresets.find(p=>p.ids.includes(+id))
}
function presetPicker(kind,purpose=''){
 return '<div class="stack preset-box"><label>'+(purpose?'选择审查预设':'API 预设')+
 '<select data-preset="'+esc(kind)+'" data-purpose="'+purpose+'"><option value="">选择已有预设…</option>'+
 list(apiPresets,p=>'<option value="'+p.id+'">'+esc(p.name+(!p.enabled?' · 已停用':''))+'</option>')+
 '<option value="new">＋ 新建预设</option></select></label>'+
 group(btn('addapi','新建预设',purpose?kind+'|'+purpose:kind),btn('api-manage','管理预设',kind))+'</div>'
}
function managePresets(k){
 edit('API 预设',small('修改会同步到使用此预设的所有项目和步骤。删除会移除全部引用。')+
  (list(apiPresets,p=>card(line('<b>'+esc(p.name)+'</b>',state(p.enabled?'done':'skip',p.enabled?'启用':'停用'))+
   small(p.model+' · '+p.base_url)+small('用于 '+Object.keys(p.members).map(s=>kinds[s]||s).join('、'))+
   group(btn('provider','编辑',p.uid),btn('preset-copy','复制为新预设',p.id+'|'+k),btn('drop','删除',p.id,'danger'))))||small('还没有 API 预设'))+btn('addapi','＋ 新建预设',k))
}
function arrows(){
 return '<span class="rank-buttons"><button type="button" data-shift="-1" aria-label="上移">↑ 上移</button><button type="button" data-shift="1" aria-label="下移">↓ 下移</button></span>'
}
function reviewItem(p,purpose){
 return '<div class="line rank-row" data-chosen="'+purpose+'" data-pid="'+p.id+'"><div><b>'+esc(p.name)+'</b>'+
 small(p.model+(!p.enabled?' · 已停用':''))+'</div>'+arrows()+'<button type="button" data-unpick>移除</button></div>'
}
function chosenReview(purpose,ids){
 const selected=[...new Set(ids.map(presetFor).filter(Boolean))]
 return '<div data-picked="'+purpose+'">'+list(selected,p=>reviewItem(p,purpose))+'</div>'+presetPicker('review_'+stage(),purpose)
}
async function reviewIds(box,purpose,k){
 const result=[]
 for(const el of box.querySelectorAll('[data-chosen="'+purpose+'"]')){
  const p=apiPresets.find(x=>x.id===+el.dataset.pid)
  if(!p)throw Error('预设已变化，请刷新')
  const old=reviewPolicies[k][purpose].find(id=>p.ids.includes(id))
  const id=old||p.members['review_'+k]||(await post('/api-presets/'+p.id+'/use/review_'+k)).id
  if(!result.includes(id))result.push(id)
 }
 return result
}
function toolCard(k){
 const mode=tools.policies.find(p=>p.kind===k)?.mode||'api_only'
 const local=['image','video','inpaint'].includes(k)
 const bound=tools.routes.filter(r=>r.kind===k)
 const saved=bound.map(r=>providers.find(p=>p.id===r.provider_id)).filter(Boolean)
 const use=local?'<label>使用方式<select data-mode="'+k+'">'+opt(modes,mode)+'</select></label>':''
 const entries=list(saved,(p,i)=>{
  const preset=presetFor(p.id)
  const moves=saved.length<2?'':group(i?btn('move-api','↑ 上移',k+'|'+i+'|-1'):'',i+1<saved.length?btn('move-api','↓ 下移',k+'|'+i+'|1'):'')
  return '<div class="api-row">'+line('<b>'+esc(preset?.name||p.provider)+'</b>',state(p.enabled?'done':'skip',p.enabled?'已启用':'停用'))+
   small(p.model_name)+moves+'<small data-until="'+p.cooldown_until+'"></small>'+
   group(btn('provider','编辑预设',p.id),btn('api-limit',p.daily_calls?'每日 '+p.daily_calls+' 次':'每日上限',p.id),btn('unuse','从本步移除',p.id))+'</div>'
 })
 return card(line('<h3>'+kinds[k]+'</h3>',btn('route','调整顺序',k))+use+
  (k==='video'&&mode!=='local_only'&&bound.some(r=>r.provider_id&&!r.video_consent)?btn('route','有视频预设未授权 · 查看并确认',k):'')+
  (local&&mode!=='api_only'?workflowPanel(k):'')+
  (mode!=='local_only'?apiGuide(k)+presetPicker(k)+(saved.length?small('从上到下依次尝试，停用和冷却中的预设会跳过。'):'')+entries:'')+
  small((k==='vision'&&reviewPolicies[index===2?'2':'3'].auto.length)||(k==='listening'&&reviewPolicies['4'].auto.length)?'已改用审查页选定的模型。':readiness.routes[k]?.length?'配置就绪 · 未验证连接':'暂不可用，请检查使用方式和预设。'))
}
async function saveOrder(k,mode,ordered){
 let confirm_video=false
 if(k==='video'&&mode!=='local_only'&&ordered.some(([type])=>type==='api')){
  if(!confirm('将允许使用所选视频接口，可能产生高额费用。确认授权这组视频预设？'))throw Error('已取消，未授权视频接口')
  confirm_video=true
 }
 return api('/policy/'+k,{mode,ordered,confirm_video},'PUT')
}
function orderFor(k,exclude){
 return tools.routes.filter(r=>r.kind===k&&r.provider_id!==exclude).map(r=>r.node_id?['local',r.node_id]:['api',r.provider_id])
}
document.addEventListener('click',e=>{
 const move=e.target.closest('[data-shift]')
 if(move){
  const row=move.closest('.rank-row'),up=move.dataset.shift==='-1'
  const other=up?row.previousElementSibling:row.nextElementSibling
  if(other){if(up)other.before(row);else other.after(row)}
  return
 }
 if(e.target.matches('[data-unpick]'))e.target.closest('[data-chosen]').remove()
})
document.addEventListener('change',async e=>{
 const el=e.target
 if(!el.matches('[data-preset],[data-mode],[data-workflow]')||!el.value)return
 const value=el.value,k=el.dataset.preset||el.dataset.mode||el.dataset.workflow
 try{
  if(el.dataset.mode){
   if(k==='video'&&value!=='local_only'&&!confirm('视频 API 可能收费，建议优先使用本地 ComfyUI。继续切换？')){el.value=tools.policies.find(p=>p.kind===k).mode;return}
   await saveOrder(k,value,orderFor(k))
  }else if(el.dataset.workflow){
   if(value==='import'){el.value='';return graphEditor(k)}
   if(+value<0){el.value='';return localImagePanel(+value)}
   await api('/workflows/'+value,null,'PUT')
  }else{
   el.value=''
   if(value==='new')return provider('',k,null,el.dataset.purpose)
   if(el.dataset.purpose){
    const target=el.closest('#agent-settings').querySelector('[data-picked="'+el.dataset.purpose+'"]')
    if(!target.querySelector('[data-pid="'+value+'"]'))target.insertAdjacentHTML('beforeend',reviewItem(apiPresets.find(p=>p.id===+value),el.dataset.purpose))
    return
   }
   await post('/api-presets/'+value+'/use/'+k)
  }
  await refresh();notice('本步设置已保存')
 }catch(err){report(err);await refresh()}
})

function routeEditor(id){
 const selected=tools.routes.filter(x=>x.kind===id).map(x=>x.node_id?'local:'+x.node_id:'api:'+x.provider_id)
 const choices=new Map([...tools.nodes.map(n=>['local:'+n.id,'本地 · '+n.name]),...providers.filter(p=>p.stage===id).map(p=>['api:'+p.id,'API · '+(presetFor(p.id)?.name||p.provider)])])
 const allowLocal=['image','video','inpaint'].includes(id)
 const others=[...choices.keys()].filter(key=>!selected.includes(key)&&(allowLocal||key.startsWith('api:')))
 const rows=list([...selected,...others],key=>'<div class="line rank-row"><label><input type="checkbox" data-route="'+esc(key)+'" '+(selected.includes(key)?'checked':'')+'> '+esc(choices.get(key)||key)+'</label>'+arrows()+'</div>')
 edit(kinds[id],select('mode','使用方式',modes,tools.policies.find(p=>p.kind===id).mode)+
  small('勾选要用的工具，靠前的先用。本地优先或 API 优先时，先按类型，再按列表顺序。')+
  '<div class="route-list">'+rows+'</div>',f=>{
   const ordered=[...form.querySelectorAll('[data-route]:checked')].map(el=>{
    const [type,n]=el.dataset.route.split(':');return [type,+n]
   })
   return saveOrder(id,f.mode,ordered)
 })
}
const apiGuides={
 storyboard:['能写分镜的文字大模型','读取小说和前镜状态，返回分镜、人物变化和镜头衔接。建议选擅长长文本的模型。','chat/completions','openai/模型名'],
 prompt:['能输出 JSON 的文字大模型','把分镜整理成正面词、负面词、LoRA 和参考图参数。轻量模型即可。','chat/completions','openai/模型名'],
 image:['文生图接口','使用图片接口时需支持 Base64 返回图片，参考图需要 images/edits。','images/generations','生图模型名'],
 vision:['能看图的多模态模型','需支持一次读取多张图片并返回 JSON。视频审查会先抽帧，无需上传整段视频。','chat/completions','视觉模型名'],
 repair:['能看图并制定修复方案的模型','根据图片和扣分原因选择改词、调整权重、重绘或换机位，返回 JSON。','chat/completions','多模态模型名'],
 inpaint:['支持图片编辑的接口','上传原图和修改意见，返回 Base64 图片。通用 API 不传精确遮罩。本地重绘请在本步选择独立工作流。','images/edits','图片编辑模型名'],
 video:['图生视频 API','需兼容 /videos 异步任务、首帧上传和成品下载。视频 API 通常较贵，推荐本地生成。','videos','视频模型名'],
 tts:['文字转语音接口（TTS）','输入台词和音色 ID，需返回 WAV 音频。请在实体状态圣经里绑定角色音色。','audio/speech','语音合成模型名'],
 listening:['能听音频的多模态模型','需支持 input_audio 读取 WAV，并用 JSON 评价发音、情绪和节奏。仅支持语音转文字的接口不够。','chat/completions','音频理解模型名'],
 feedback_agent:['能对话并输出 JSON 的文字大模型','根据修改意见和产物摘要提出重跑方案，整理两本手册。当前只发送文字，无需看图或听音频。','chat/completions','openai/模型名']
}
for(const [k,title,desc] of [
 ['1A','文字大模型','读取分镜、角色状态与上下文。'],
 ['2','能看图的视觉大模型','发送选中的图片和相关角色参考图，需要支持 image_url。'],
 ['3','能看图或视频的多模态模型','发送画面和相关参考图，抽帧需要 image_url，整段或复看还需 video_url。'],
 ['4','能听音频的大模型','发送选中配音的 WAV 音频，需要支持 input_audio。'],
 ['5','能同时看画面和听声音的多模态模型','发送成片画面、参考图和 WAV 音轨，需要 image_url、input_audio，整段或复看还需 video_url。']
]){
 kinds['review_'+k]=k+' 审查'
 apiGuides['review_'+k]=[title,desc,'chat/completions','模型 ID']
}
function apiGuide(k,full=false){
 const [title,desc,endpoint,model]=apiGuides[k]
 const usage=k==='video'?'视频 API 费用较高，推荐本地 ComfyUI。':'使用兼容接口，Base URL 填到版本号即可。连接后请选择支持上述能力的模型。'
 return '<div class="api-guide"><b>'+esc(title)+'</b>'+small(desc)+(full?small(usage):'')+'</div>'
}
function provider(id,kind,copy=null,purpose=''){
 const p=providers.find(x=>x.id==(copy?.uid||id))||{},k=kind||p.stage, shared=copy||presetFor(p.id)
 const compatible=['storyboard','prompt','feedback_agent'].includes(k)
 const services={
  custom:['自定义 · OpenAI 兼容',''],
  openai:['OpenAI','https://api.openai.com/v1'],
  deepseek:['DeepSeek','https://api.deepseek.com'],
  openrouter:['OpenRouter','https://openrouter.ai/api/v1']
 }
 const selected=Object.keys(services).find(key=>services[key][1]===p.base_url?.replace(/\/$/,''))||'custom'
 const raw=p.model_name||'',native=compatible&&!!raw&&!raw.startsWith('openai/')
 const existing=shared?.model??(compatible&&!native?raw.replace(/^openai\//,''):raw)
 const source=()=>({uid:p.id||null,base_url:form.elements.base_url.value.trim(),key:form.elements.secret.value.trim(),clear:!!form.elements.clear?.checked})
 const status=shared?.has_key||p.api_key_ref?'已有密钥 · 留空继续使用':'没有密钥的本地接口可留空'
 edit(id?'编辑 API 预设':'新建 API 预设',field('preset_name','预设名称',copy?copy.name+' 副本':shared?.name||'','text','required maxlength="90" placeholder="例如：日常写作、看图审查"')+apiGuide(k,true)+
  select('service','接口类型',Object.fromEntries(Object.entries(services).map(([v,[label]])=>[v,label])),selected)+
  field('base_url','服务地址',p.base_url||'','url','required placeholder="https://api.example.com/v1"')+
  field('secret','API 密钥','','password','autocomplete="new-password" placeholder="'+status+'"')+
  (p.api_key_ref?check('clear','清除已保存的密钥',false):'')+
  '<button type="button" id="fetch-models">连接并获取模型</button><small id="connection-status" role="status">只读取模型列表，不发送创作内容。</small>'+
  '<div id="available-models" class="stack" hidden></div>'+
  field('model_name','使用的模型',existing,'text','required placeholder="连接后选择，也可以直接填写"')+
  select('enabled','启用',{0:'关闭',1:'启用'},p.enabled??0)+
  (compatible?'<details><summary>高级设置</summary>'+check('native','使用完整的 LiteLLM 模型名',shared?.native??native)+'</details>':'')+
  small(id?'编辑会同步到所有使用该预设的步骤。':'启用后将按服务商规则计费。请在可信网络填写密钥。'),
  async f=>{
   const args={...source(),name:f.preset_name.trim(),stage:k,model_name:f.model_name.trim(),
     native:!!f.native,enabled:f.enabled==='1'}
   if(!args.name)throw Error('请输入预设名称')
   if(copy){args.copy_uid=args.uid;args.uid=null}
   const saved=await post('/connections',args)
   if(!id&&k.startsWith('review_')){
    const st=k.slice(7),cfg=reviewPolicies[st],target=purpose||'auto'
    const box=$('#agent-settings')
    const draft=box?{auto:await reviewIds(box,'auto',st),chat:await reviewIds(box,'chat',st),shared:box.querySelector('[name=shared]').checked,mode:box.querySelector('[name=mode]')?.value||'frames'}:{...cfg}
    draft[target]=[...new Set([...draft[target],saved.id])]
    await api('/reviews/'+st,draft,'PUT')
   }
   return {message:'已保存预设 '+args.name}
  })
 const fields=form.elements,button=$('#fetch-models'),listBox=$('#available-models'),msg=$('#connection-status')
 let serial=0
 function reset(){
  serial++;listBox.replaceChildren();listBox.hidden=true;button.disabled=false
  msg.textContent='请连接以更新模型列表，或手动输入模型名。'
 }
 fields.service.onchange=()=>{
  fields.base_url.value=services[fields.service.value][1]
  fields.secret.value='';fields.model_name.value=''
  if(fields.native)fields.native.checked=false
  reset()
 }
 fields.base_url.oninput=()=>{
  fields.service.value='custom';fields.secret.value='';reset()
 }
 fields.secret.oninput=()=>{if(fields.clear)fields.clear.checked=false;reset()}
 if(fields.clear)fields.clear.onchange=()=>{if(fields.clear.checked)fields.secret.value='';reset()}
 button.onclick=async()=>{
  if(!fields.base_url.reportValidity())return
  const stamp=++serial
  button.disabled=true;msg.textContent='正在读取模型…'
  try{
   const {models}=await post('/connections/models',source())
   if(stamp!==serial||!button.isConnected)return
   msg.textContent='已连接 · '+models.length+' 个模型。请按本步所需能力选择。'
   listBox.hidden=false
   listBox.innerHTML='<label>搜索模型<input type="search" placeholder="输入名称筛选"></label><label>模型列表<select id="choose-model"></select></label>'
   const search=listBox.querySelector('input'),pick=listBox.querySelector('select')
   function show(){
    const items=models.filter(v=>v.toLowerCase().includes(search.value.toLowerCase()))
    pick.innerHTML=opt(Object.fromEntries([['','请选择模型'],...items.map(v=>[v,v])]),fields.model_name.value)
   }
   search.oninput=show
   pick.onchange=()=>{if(pick.value){fields.model_name.value=pick.value;if(fields.native)fields.native.checked=false}}
   if(!fields.model_name.value&&models.length===1)fields.model_name.value=models[0]
   show()
  }catch(e){if(stamp===serial)msg.textContent=e.message}
  finally{if(stamp===serial)button.disabled=false}
 }
}
function run(action,data={},k=stage()){
 return post(shotUrl()+'/'+k,{action,revision:detail.shot.edit_seq,...data})
}
function setConfig(data,scope=false){
 return api(base()+'/settings/'+stage()+(scope?'':'?sid='+sid),data,'PUT')
}
function configure(scope){
 const def=project.defaults.find(x=>x.stage===stage()),c=scope?{...json(def?.options),enabled:def?.enabled!==0}:selected()
 const hasRounds=[0,2,4,5].includes(index)
 const key=['require_storyboard_approval',null,null,'allow_cloud_video_fallback',null,'separate'][index]
 const label=['人工分镜确认','','','本地优先或自定义时，允许视频 API 兜底','','分离人声，保留环境音'][index]
 const cap=c.limit_rounds!==false
 const rounds=hasRounds?card(check('limit_rounds','限制审查轮数',cap)+
  '<div id="round-budget">'+field('rounds',index===5?'合成最多尝试几次':'最多审查几轮',c.max_qc_rounds??cfg.max_qc_rounds??4,'number','min="2" max="100" required')+small('可设 2–100 轮。')+'</div>'+
  '<div id="round-warning" class="waiting">不限轮数 · 通过后继续。可能持续消耗额度和磁盘空间，可随时暂停。</div>'):''
 edit((scope?'整个项目':'只改此镜头')+' · '+titles[index],check('enabled','执行本步',c.enabled!==false)+(key?check('v',label,c[key]??cfg[key]):'')+rounds+(index===3?select('scopePriority','先做哪些图片',priorities,c.image_priority||'all')+check('pause_video','图片合格后先暂停，等我按播放',!!c.pause_before_video):'')+small('关闭会跳过此步骤。后续缺少素材时需人工补充。'),f=>{
  const options=key?{[key]:!!f.v}:{}
  if(hasRounds){
   options.limit_rounds=!!f.limit_rounds
   options.max_qc_rounds=+f.rounds||c.max_qc_rounds||cfg.max_qc_rounds||4
  }
  if(index===3){options.pause_before_video=!!f.pause_video;options.image_priority=f.scopePriority}
  if(options.allow_cloud_video_fallback&&(!confirm('确认允许本范围的视频云端兜底？')||!confirm('云端视频可能产生费用。再次确认保存授权？')))throw Error('未开启云视频')
  return setConfig({enabled:!!f.enabled,options,confirmed:!!options.allow_cloud_video_fallback},scope)
 })
 if(hasRounds){
  const toggle=form.elements.limit_rounds
  const sync=()=>{
   $('#round-budget').hidden=!toggle.checked
   $('#round-warning').hidden=toggle.checked
   form.elements.rounds.disabled=!toggle.checked
  }
  toggle.onchange=sync
  sync()
 }
}
function storage(){edit('存储管理',small('媒体目录 · '+(stats.storage?.ready?'可写':'请检查权限和剩余空间'))+btn('backup','备份数据库'))}







async function episodeBoard(){
 const url=base(),episode=eid,openedShot=sid,oldBoard=dialog.open&&form.querySelector(".board-list")
 const rows=await api(url+'/storyboard?episode='+encodeURIComponent(episode))
 if(base()!==url||eid!==episode||sid!==openedShot)return
 if(oldBoard&&(!dialog.open||!oldBoard.isConnected))return
 const changed=rows.filter(x=>x.changed).length
 const durations=rows.map(x=>x.duration||x.goal_ms).filter(Boolean)
 const time=durations.length?' · 预计 '+(durations.reduce((a,b)=>a+b,0)/1000).toFixed(1)+' 秒'+(durations.length<rows.length?'（部分镜头）':''):''
 const cards=rows.map((x,i)=>{
  const pending=y=>y?.input_type==='text'&&y.status==='STORYBOARD_PENDING'
  const editCut=pending(x)?group(btn('split','拆分',x.id),pending(rows[i+1])?btn('merge','合并下镜',x.id):''):''
  const label=x.final_id?'已锁定':x.status==='COMPOSED'?'已合成':x.status==='SKIPPED'?'已跳过':titles[stages.indexOf(x.stage)]
  const intro=x.action||x.excerpt||(x.input_type==='image'?'图片导入':'视频导入')
  const preview=x.image?'<img loading="lazy" src="'+play('asset',x.image)+'" alt="首帧预览">':'<span>'+esc(x.framing||'暂无首帧')+'</span>'
  const timing=x.duration||x.goal_ms
  const heading=(x.scene?'场 '+x.scene+' · ':'')+'镜头 '+String(x.shot_no).padStart(3,'0')
  const info=[x.framing,x.camera,x.transition,timing?(timing/1000).toFixed(1)+' 秒':''].filter(Boolean).join(' · ')
  const notes=(title,value)=>value?'<div><small>'+title+'</small><p>'+esc(value)+'</p></div>':''
  const warning=x.changed?state('waiting','前镜已改 · 待复核'):x.scene_change?state('done','转场'):''
  return '<article class="board-row'+(x.id===sid?' here':'')+'" data-changed="'+x.changed+'">'+
   '<div class="board-preview">'+preview+'</div><div class="board-info">'+
   line('<b>'+esc(heading)+'</b>',warning||small(label))+'<p>'+esc(intro)+'</p>'+small(info)+
   (x.previous||x.notes||x.original?'<details '+(x.changed?'open':'')+'><summary>前后镜衔接</summary>'+
    (x.inherit?notes('上一镜现在的结尾',x.previous||'暂无记录'):'<small>本镜独立开始</small>')+
    (x.changed?notes('制作本镜时采用的结尾',x.original||'当时没有衔接记录'):'')+notes('本镜结束',x.notes)+'</details>':'')+
    editCut+'</div>'+btn('board-shot',x.changed?'复核分镜':'进入镜头',x.id)+'</article>'
 }).join('')
 edit('整集分镜板','<div class="board-list">'+line('<b>'+rows.length+' 镜'+time+'</b>',btn('board','刷新'))+
 (changed?'<label><input type="checkbox" id="board-filter"> 只看需要复核的 '+changed+' 镜</label>':'')+
 small('按故事顺序展示已选首帧或历史最佳图。衔接提示只比较文字记录，不会自动重跑。')+cards+'</div>')
 const filter=$('#board-filter')
 if(filter)filter.onchange=()=>form.querySelectorAll('[data-changed="false"]').forEach(el=>el.hidden=filter.checked)
 form.querySelectorAll('.board-preview img').forEach(img=>img.onerror=()=>img.replaceWith('预览不可用'))
 dialog.scrollTop=0
}
async function recut(id,merge){
 const projectPath=base(),path=projectPath+'/shots/'+id
 const seq=project.shots.filter(x=>x.story_episode===eid)
 const next=seq[seq.findIndex(x=>x.id===+id)+1]
 const source=(await api(path)).shot.input_source
 const other=merge?(await api(projectPath+'/shots/'+next.id)).shot.input_source:''
 const html=merge?card('<p class="text">'+esc(source)+'</p><hr><p class="text">'+esc(other)+'</p>')+
  small('保留前镜设置，合并为一个镜头。后续镜头保留原来的素材和编号关联。'):
  small('点击原文中要分开的地方，光标前后各为一镜。')+area('text','原文',source,'readonly')+'<div id="cut-pair"></div>'
 edit(merge?'合并相邻两镜':'拆成两镜',html,async()=>{
  const text=form.elements.text
  if(!merge&&(!text.selectionStart||text.selectionStart===source.length))throw Error('请选择原文中间的位置')
  await post(path+'/cut',{operation:merge?'merge':'split',source,left:merge?'':source.slice(0,text.selectionStart),following:merge?next.id:null,next_text:other})
  sid=+id;index=0;screening=false
 },merge?'确认合并':'确认拆分')
 if(!merge){
  const el=form.elements.text
  const show=()=>$('#cut-pair').innerHTML=card(small('第一镜')+'<p class="text">'+esc(source.slice(0,el.selectionStart))+'</p>')+
   card(small('第二镜')+'<p class="text">'+esc(source.slice(el.selectionStart))+'</p>')
  el.focus();el.setSelectionRange(Math.floor(source.length/2),Math.floor(source.length/2))
  el.onclick=el.onkeyup=el.onselect=show;show()
 }
}
async function styleImage(){
 const available=providers.filter(n=>['review_2','review_3','review_5','vision','repair','feedback_agent'].includes(n.stage)&&n.enabled)
 const nodes=available.filter((n,i)=>available.findIndex(m=>presetFor(m.id)?.id===presetFor(n.id)?.id)===i)
 if(!nodes.length)return edit('从图片提取画风',small('请先在首帧审查页配置并启用能看图的模型。'))
 const url=base()
 edit('从图片提取画风',field('image','参考图','','file','accept="image/png,image/jpeg,image/webp" required')+
  select('provider','视觉模型',Object.fromEntries(nodes.map(n=>[n.id,n.provider+' · '+n.model_name])),nodes[0].id)+
  small('只把压缩图发给这里选中的模型，原图不入库。确认后才写入手册。')+
  '<canvas id="style-preview" hidden></canvas>'+btn('extract','分析画风')+
  area('text','画风规则 · 可修改','','required maxlength="3000"'),async f=>{
   if(project.rules.some(r=>r.category==='visual'&&r.rule_text.trim()===f.text.trim()))throw Error('手册里已有这条规则')
   await post(url+'/rules',{category:'visual',text:f.text.trim(),enabled:true,template:false})
  },'确认写入视觉手册')
 const canvas=$('#style-preview'),go=$('#form [data-a=extract]')
 go.disabled=true
 form.elements.image.onchange=async e=>{
  const file=e.target.files[0];go.disabled=true;canvas.hidden=true
  if(!file)return
  try{
   if(file.size>20*1024*1024)throw Error('请选择 20 MB 内的图片')
   const pic=await createImageBitmap(file)
   const scale=Math.min(1,1024/Math.max(pic.width,pic.height))
   canvas.width=Math.max(1,Math.round(pic.width*scale));canvas.height=Math.max(1,Math.round(pic.height*scale))
   canvas.getContext('2d').drawImage(pic,0,0,canvas.width,canvas.height);pic.close()
   canvas.hidden=false;go.disabled=false
  }catch(e){form.querySelector('[role=alert]').textContent=e.message}
 }
}
async function promptHistory(){
 const url=shotUrl(),versions=await api(url+'/prompts')
 if(url!==shotUrl())return
 if(!versions.length)return edit('提示词历史',small('首次生成或保存提示词后，这里会保留版本。'))
 const now=json(detail.shot.prompt_json)
 const keys={description:'通用画面描述',positive:'正向词',negative:'负面词',loras:'LoRA',references:'参考图'}
 edit('对比提示词',select('version','历史版本',Object.fromEntries(versions.map(x=>[x.version,'版本 '+x.version+' · '+(x.note||'自动生成')])),versions[1]?.version||versions[0].version)+
  small('恢复会创建新版本并重新排队生图，旧记录保留。')+'<div id="diff"></div>',detail.shot.final_id?null:async f=>{
    const v=versions.find(x=>String(x.version)===f.version)
    await run('save',{prompt:v.prompt,message:'恢复版本 '+v.version},'1B');index=2
  },'恢复这个版本并重排')
 const draw=()=>{
  const old=versions.find(x=>String(x.version)===form.elements.version.value).prompt
  $('#diff').innerHTML=list(Object.entries(keys),([k,title])=>card(line('<b>'+title+'</b>',JSON.stringify(old[k])===JSON.stringify(now[k])?small('相同'):state('waiting','有变化'))+
   '<div class="prompt-pair"><div>'+small('历史')+pretty(old[k]||'—')+'</div><div>'+small('现在')+pretty(now[k]||'—')+'</div></div>'))
 }
 form.elements.version.onchange=draw;draw()
}
async function videoPattern(id){
 const w=(await api('/video-patterns')).find(w=>w.id===+id)
 const examples={motion:'{action}，{positive}，{camera}，{lighting}',camera:'{framing}，{camera}。{action}。{positive}',speech:'{positive}。动作：{action}。对白：{dialogue}。时长：{duration_ms} 毫秒'}
 edit(w.name+' · 视频提示词',field('model','模型名',w.model||'','text','maxlength="100"')+
  select('format','套用写法',{custom:'自定义',motion:'动作优先',camera:'镜头优先',speech:'对白与时间'},'custom')+
  area('pattern','模板',w.pattern||'','maxlength="4000"')+small('可用 {positive} {action} {camera} {framing} {lighting} {transition} {duration_ms} {dialogue}。清空模板恢复默认。')+
  small('对使用此工作流的所有项目生效，已提交的渲染保持原样。')+'<div id="pattern-preview"></div>',
  f=>api('/video-patterns/'+id,{model:f.model,pattern:f.pattern},'PUT'))
 const b=json(detail.shot.storyboard_json),p=json(detail.shot.prompt_json)
 const values={...b,positive:p.positive,dialogue:(b.dialogue||[]).map(x=>x.text).join(' / ')}
 const show=()=>$('#pattern-preview').innerHTML=small('本镜预览')+pretty(form.elements.pattern.value.replace(/\{(\w+)\}/g,(_,k)=>values[k]||'')||'使用原提示词和运镜')
 form.elements.format.onchange=e=>{form.elements.pattern.value=examples[e.target.value]||w.pattern||'';show()}
 form.elements.pattern.oninput=show;show()
}
async function act(a,id){
 if(a==='split'||a==='merge')return recut(id,a==='merge')
 if(a==='prompt-history')return promptHistory()
 if(a==='style-image')return styleImage()
 if(a==='extract'){
  const button=$('#form [data-a=extract]'),canvas=$('#style-preview'),path=base()
  button.disabled=true;button.textContent='分析中…'
  try{
   const provider=form.elements.provider.value
   const blob=await new Promise(r=>canvas.toBlob(r,'image/jpeg',.9))
   const data=await post(path+'/style?provider='+provider,blob)
   if(canvas.isConnected)form.elements.text.value=data.text
  }finally{button.disabled=false;button.textContent='分析画风'}
  return
 }
 if(a==='pattern')return videoPattern(id)
 if(a==='tail'){
  const path=base()+'/tail',cfg=await api(path)
  edit('上一镜尾帧',select('mode','本项目首帧参考方式',{off:'不使用尾帧',local:'仅限本地生成',all:'允许发给已配置的生图接口'},cfg.mode)+
   small('同场景上一镜有选定视频时自动取尾帧。没有就正常生图，不等视频。优先保留人物参考图，ComfyUI 可单独绑定尾帧输入。'),
   f=>api(path+'?mode='+f.mode,null,'PUT'))
  return
 }
 if(a==='character-log'){
  const who=project.people.find(p=>p.id===+id),log=await api(base()+'/characters/'+id+'/history')
  edit(who.entity_name+' · 状态变化',card(small('初始设定')+pretty(who.physical_state))+
   (list(log,(r,i)=>card(line('<b>第 '+r.seq+' 集 · 镜头 '+r.shot_no+' 起</b>',r.retired||log.slice(i+1).some(x=>!x.retired&&x.seq===r.seq&&x.shot_no===r.shot_no)?small('已修订'):small('状态记录'))+pretty(r.description)))||small('分镜确认后，角色的衣着、持物与位置变化会逐镜记录。')))
  return
 }
 if(a==='board')return episodeBoard()
 if(a==='board-shot'){
  const check=form.querySelector('[data-a=board-shot][data-id="'+id+'"]').closest('article').dataset.changed==='true'
  dialog.close();$('#rail').classList.remove('open')
  await act('shot',id)
  if(check&&canReview(0))await act('review','0')
  return
 }
 if(a==='close'){dialog.close();return}
 if(a==='rail'){$('#rail').classList.toggle('open');return}
 $('#rail').classList.remove('open')
 if(a==='anchor'){if(id==='settings'){if(screening)goStage(index,false);$('#settings').open=true}$('#'+id).scrollIntoView();return}
 if(a.startsWith('agent-'))return agentAction(a,id)
 if(a==='order'){
  const {enabled,...options}=detail.config['3']
  if(!!options.pause_before_video===!!+id)return
  await api(base()+'/settings/3?sid='+sid,{enabled,options:{...options,pause_before_video:!!+id},confirmed:!!options.allow_cloud_video_fallback},'PUT')
  await refresh();return
 }
 if(a==='original'){
  const url=base()+'/episodes/'+encodeURIComponent(eid)+'/source'
  const original=await api(url)
  const focus=original.shots.find(x=>x.id===sid)
  const text=t=>'<p class="text source-reading">'+esc(t)+'</p>'
  edit('第 '+original.seq+' 集 · 输入原文',
   (focus?'<details><summary>当前镜头 · 第 '+focus.shot_no+' 镜</summary>'+text(focus.input_source)+'</details>':'')+
   '<h3>整集原文</h3>'+text(original.body||'未保存整集文本')+
   (original.shots.length?'<details><summary>按镜头查看输入 · '+original.shots.length+' 镜</summary>'+
    list(original.shots,x=>'<b>第 '+x.shot_no+' 镜</b>'+text(x.input_source))+'</details>':''))
  return
 }
 if(a==='episode-play'){
  const on=id==='1'
  const result=await api(base()+'/episodes/'+encodeURIComponent(eid)+'/automatic?enabled='+on,null,'PUT')
  await refresh()
  notice(on?'整集开始 · '+result.changed+' 镜加入队列，跳过 '+result.skipped+' 镜':'整集已暂停 · 已提交的任务可能继续完成')
  return
 }
 if(a==='continuous'){
  await api(shotUrl()+'/automatic?enabled='+(id==='1'),null,'PUT')
  await refresh();return
 }
 if(a==='storage')return storage()
 if(a==='backup'){
  if(!confirm('确定执行此操作？'+id))return
  const result=await post('/backup')
  dialog.close();notice(result.message);await system();return
 }
 if(a==='new')return edit('新建项目',field('title','项目名称')+area('description','项目简介（可选）','',''),async f=>{
  pid=(await post('/projects',f)).id;sid=0;eid='';index=0;view='shot'
 },'创建项目')
 if(a==='preflight'){
  const ready=await api('/readiness')
  const labels={storyboard:'分镜导演',prompt:'提示词',image:'首帧生图',vision:'原流程视觉审查',repair:'修复方案',inpaint:'局部重绘',video:'本地视频工作流',tts:'角色配音',listening:'原流程听审'}
  return edit('制作前检查',small('只检查配置、顺序、授权和冷却情况，不向外部服务提交任务。缺少工具时，前序步骤可以继续。')+
   list(Object.entries(labels),([k,v])=>line(esc(v),ready.routes[k]?.length?state('done',ready.routes[k].length+' 项配置可用'):state('waiting','待配置或暂不可用')))+
   '<hr><b>各步审查</b>'+list(Object.entries(reviewPolicies),([k,c])=>{
    const names=(ids,empty)=>ids.length?ids.map(id=>{
     const node=providers.find(p=>p.id===id)
     return (node?.model_name||'未知模型')+(ready.review_ready.includes(id)?'':'（暂不可用）')
    }).join(' → '):empty
    return card('<b>'+esc(kinds['review_'+k])+'</b>'+small('自动 · '+names(c.auto,'原流程'))+small('对话 · '+names(c.shared?c.auto:c.chat,'仅文字助手')))
   })+
   line('人声分离（可选）',small(ready.separator?'已接入':'未接入'))+
   line('媒体目录',small(stats.storage?.ready?'可写':'请检查权限和空间'))+
   small('配置检查不代表真实模型可用。实际连接需在各步骤中另行验证。'))
 }
 if(a==='queue')return showQueue(+id||0)
 if(a==='batch'){
  const shots=new FormData(form).getAll('sid').map(Number)
  if(!shots.length)throw Error('请先勾选镜头')
  await post('/queue',{action:id,shots});await refresh();return showQueue()
 }
 if(a==='limit')return edit('每日 API 调用上限',field('calls','全部项目共用，0 表示不限制次数',id,'number','min="0" max="1000000" required')+small('按 UTC 日期统计。'),f=>api('/queue/limit?calls='+Number(f.calls),null,'PUT'))
 if(a==='library')return library()
 if(a==='master')return showMaster(+id)
 if(a==='confirm-master'){
  if(!confirm('将这版整集设为归档版本？原有版本仍保留。'))return
  await post(base()+'/library/'+id+'/confirm');return library()
 }
 if(a==='seek'){$('#film').currentTime=+id/1000;return}
 if(a==='jump'){
  dialog.close();sid=+id;eid='';view='shot';index=5;screening=true
  await refresh();window.scrollTo(0,0);return
 }
 if(a==='export'){
  const data=await api(base()+'/library/'+id)
  const link=document.createElement('a')
  link.href=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json'}))
  link.download='episode-'+id+'.json';link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1000);return
 }
 if(a==='api-limit')return edit('这个接口的调用上限',field('calls','每日次数（UTC），0 表示不限次数',providers.find(p=>p.id==id)?.daily_calls||0,'number','min="0" max="1000000" required')+small('和整个工作台的上限同时生效。'),f=>api('/queue/providers/'+id+'/limit?calls='+Number(f.calls),null,'PUT'))
 if(a==='dependencies'&&confirm('现在连接该电脑读取 ComfyUI 节点清单？不会开始渲染。')){
  const result=await post('/inspect/workflows/'+id)
  return edit('工作流节点检查',result.missing.length?small('缺少以下节点类型')+pretty(result.missing):small('节点类型齐全，模型文件和显存仍需实际验证。'))
 }
 if(a==='local-image')return localImagePanel(Number(id))
 if(a==='remove-import'&&confirm('移除这个原始模板？已保存的预设不受影响。')){
  await api('/imports/'+id,null,'DELETE');return refresh()
 }
 if(a==='workflow')return graphEditor(id)
 if(a==='activate'){
  await api('/workflows/'+id,null,'PUT');await refresh();return
 }
 if(a==='import')return importNovel()
 if(a==='plan')return outline()
 if(a==='priority')return edit('图片先做，视频何时可以排队',select('value','这个镜头要等哪些图片',priorities,detail.config['3'].image_priority||'all')+
 small('选择第三项时，暂停、等待工具和等待人工确认的镜头可以暂时让路。已提交的渲染不会被抢占。'),f=>{
  const {enabled,...options}=detail.config['3']
  return api(base()+'/settings/3?sid='+sid,{enabled,options:{...options,image_priority:f.value},confirmed:!!options.allow_cloud_video_fallback},'PUT')
 })
 if(a==='delete'){
  if(!confirm('删除项目「'+active().title+'」？项目将移入已删除列表，保留素材。'))return
  await api(base(),undefined,'DELETE');pid=sid=0;view='shot'
 }
 if(a==='trash')return edit('已删除项目',list(projects.filter(p=>p.deleted_at),p=>line(esc(p.title),btn('restore','恢复',p.id))))
 if(a==='restore'){await post('/projects/'+id+'/restore');dialog.close();pid=+id;eid='';view='shot'}
 if(a==='inject'){
  edit('新建单镜头',select('entry','起始步骤',{'1A':'小说文本 · 从 1A 开始','2':'上传图片 · 阶段 2 质检','3':'上传图片 · 直接生视频','4':'上传视频 · 选秀配音','5':'上传视频 · 直接总装'},id||'1A')+'<div id="source"></div>'+small('提交后自动开始。随时可以在进度条旁暂停。'),async f=>{
   const media=f.entry==='1A'?f.text:f.media
   if(!media)throw Error('请选择文件或输入文本')
   sid=(await post(base()+'/shots?eid='+eid+'&entry='+f.entry,media)).id
   index=stages.indexOf(f.entry);view='shot';screening=false
  },'添加并开始制作')
  const s=form.elements.entry
  s.onchange=()=>$('#source').innerHTML=s.value==='1A'?area('text','镜头原文'):field('media','选择素材','','file','required accept="'+(['2','3'].includes(s.value)?'image/*':'video/*')+'"')
  s.onchange();return
 }
 if(['people','rules','back'].includes(a)){view=a==='back'?'shot':a;render();return}
 if(a==='shot'){sid=+id;view='shot';await refresh(true);window.scrollTo(0,0);return}
 if(a==='step'||a==='review'){goStage(+id,a==='review');return}
 if(a==='screen-tab'){
  if(screening&&view==='shot')$('#agent').scrollIntoView()
  else goStage(index,true)
  return
 }
 if(a==='enlarge'){
  const img=assets('image').find(x=>x.id===+id)
  if(img)edit('查看首帧 · '+sampleName(img),'<img class="enlarged" alt="首帧" src="'+play('asset',img.id)+'">')
  return
 }
 if(a==='sample'){
  previewIds.set(agentUrl(),+id)
  screeningRoom();if($('#agent').dataset.path!==threadKey())await loadAgent();return
 }
 if(a==='entity'){
  const p=project.people.find(x=>x.id==id)||{}
  return edit('实体设定',field('name','名称',p.entity_name)+field('kind','类型',p.entity_type||'角色')+area('description','外形与状态',p.physical_state||'','')+field('voice','音色 ID',p.voice||'','text',''),f=>post(base()+'/entities'+(id?'?who='+id:''),f))
 }
 if(a==='ref')return edit('上传或替换参考图',field('file','图片','','file','required accept="image/*"'),f=>post(base()+'/shots?entry=2&eid='+eid+'&who='+id,f.file))
 if(a==='rule'||a==='toggle'){
  const r=project.rules.find(x=>x.id==id)||{}
  const url=base()+'/rules'+(id?'?rid='+id:'')
  if(a==='rule')return edit('导演手册条目',select('category','分类',{visual:'视觉',audio:'音频'},r.category)+area('text','规则或完整 Prompt 模板',r.rule_text)+check('template','作为 Prompt 模板',r.template)+check('enabled','启用',r.enabled??true),f=>post(url,{...f,enabled:!!f.enabled,template:!!f.template}))
  await post(url,{category:r.category,text:r.rule_text,template:r.template,enabled:!r.enabled})
 }
 if(a==='config'||a==='default')return configure(a==='default')
 if(a==='switch'){
  const {enabled,...options}=selected()
  if(enabled!==false&&!confirm('关闭并跳过当前步骤？'))return
  await setConfig({enabled:enabled===false,options,confirmed:!!options.allow_cloud_video_fallback})
 }
 if(a==='reset'&&confirm('取消这个镜头在本步的单独设置？以后会跟着项目设置变化。'))await setConfig({reset:true})
 if(a==='provider')return provider(id,null)
 if(a==='addapi'){const [kind,purpose]=id.split('|');return provider('',kind,null,purpose)}
 if(a==='api-manage')return managePresets(id)
 if(a==='preset-copy'){const [pid,k]=id.split('|');return provider('',k,apiPresets.find(x=>x.id===+pid))}
 if(a==='move-api'){
  const [k,i,delta]=id.split('|')
  const ids=orderFor(k).filter(([family])=>family==='api').map(([,uid])=>uid)
  const pos=Number(i),next=pos+Number(delta)
  if(ids[next]===undefined)return
  ;[ids[pos],ids[next]]=[ids[next],ids[pos]]
  await api('/policy/'+k+'/preset-order',ids,'PUT')
  await refresh()
  notice('本步顺序已保存')
  return
 }
 if(a==='unuse'){
  const k=providers.find(p=>p.id===+id).stage
  await saveOrder(k,tools.policies.find(p=>p.kind===k).mode,orderFor(k,+id))
 }
 if(a==='drop'){
  const pre=apiPresets.find(p=>p.id===+id)
  if(!confirm('删除预设「'+pre.name+'」并从以下环节移除？'+Object.keys(pre.members).map(k=>kinds[k]).join('、')))return
  await api('/api-presets/'+id,undefined,'DELETE');dialog.close()
 }
 if(a==='drop-workflow'){
  const w=workflows.find(w=>w.id===+id)
  if(!confirm('删除「'+w.name+'」？'+(w.active?'此预设正在使用，删除后需另选工作流。':'')+'已提交的任务保留。'))return
  await api('/workflows/'+id,undefined,'DELETE')
 }
 if(a==='route')return routeEditor(id)
 if(a==='node')return edit('添加本地电脑',small('生图和视频需要运行 ComfyUI 的电脑，默认端口为 8188。')+field('name','名称')+field('address','电脑 IP')+field('port','端口',8188,'number'),f=>post('/nodes',f))
 if(a==='prompt'){
  const p=json(detail.shot.prompt_json)
  return edit('微调完整 Prompt',area('positive','正向 Prompt',p.positive)+area('negative','负面词',p.negative,'')+area('loras','LoRA 数组',JSON.stringify(p.loras||[]))+area('references','参考图参数数组',JSON.stringify(p.references||[])),async f=>{
   await run('save',{prompt:{...f,loras:JSON.parse(f.loras),references:JSON.parse(f.references)}});index=2
  },'保存并重新排队')
 }
 if(['redo','reject','revert'].includes(a))return edit('修改意见',area('message','描述需要调整的地方')+check('to_rule','整理为项目规则草稿，审核后启用',false),async f=>{
  const k=id||stage()
  await run(a==='reject'?'reject':'redo',{message:f.message,to_rule:!!f.to_rule,version:detail.board?.version},k);index=stages.indexOf(k);screening=false
 },'打回重跑')
 if(a==='episode'&&confirm('按镜头顺序合成当前分集？')){
  const m=await post(base()+'/episodes/'+eid+'/assemble')
  return m.state==='passed'?showMaster(m.id):edit('整集版本 #'+m.id,small('未通过硬检'))
 }
 if(['approve','run','release','select','mix','confirm','retry_cleanup'].includes(a)){
  if(a==='confirm'&&!confirm('确认锁定此版本？将永久清理此镜头可核验的生成候选文件，保留成片、上传原件、Prompt 和 Seed。'))return
  const params={approve:{version:detail.board?.version},select:{asset:+id},confirm:{composition:+id}}
  if(a==='mix')params.mix={video:+$('#output [name=video]').value||null,audio:+$('#output [name=audio]').value||null}
  const origin=stagePath(),result=await run(a,params[a])
  // A late response from another step must not redraw an open review editor.
  if(view!=='shot'||origin!==stagePath())return
  if(a==='mix'||result.result==='approval')screening=true
  notice(result.message||({waiting:'没有可用工具或额度，请检查本步的工具和 API',blocked:'请先完成前置步骤',approval:'等待人工确认',queued:'视频已排队，请查看队列状态',locked:'成片已锁定',passed:'硬检通过',hold:'硬检未通过',invalid:'模型回复校验未通过，请查看具体字段'})[result.result]||'操作已记录')
 }
 await refresh()
}
const pending=new Set()
document.addEventListener('click',async e=>{
 const b=e.target.closest('button[data-a]')
 if(!b||b.disabled)return
 const action=b.dataset.a
 const writing=['move-api','episode-play','batch','confirm-master','activate','run','release','approve','select','mix','confirm','retry_cleanup','agent-save','agent-send','agent-confirm','agent-cancel','continuous','order','reset','switch','episode','sync','bind','eject','backup'].includes(action)
 const key=['sync','bind','eject','backup'].includes(action)?'shared':pid+'/'+sid+(action==='continuous'?'/play':'')
 if(writing&&pending.has(key)){notice('操作还在进行，请稍等');return}
 if(writing){pending.add(key);b.disabled=true}
 try{await act(b.dataset.a,b.dataset.id)}
 catch(err){
  if(dialog.open&&dialog.contains(b))form.querySelector('[role=alert]').textContent=err.message
  else {report(err);await refresh().catch(()=>{})}
 }finally{if(writing){pending.delete(key);b.disabled=false}}
})
dialog.onclose=()=>{if(!dialog.open)form.innerHTML=''}
const priorities={all:'等全部项目的图片',project:'只等本项目的图片',available:'优先做现在能做的图片'}
let imports=[],workflows=[],readiness={routes:{}}
function timeOf(ms){
 const sec=Math.floor(ms/1000)
 return Math.floor(sec/60)+':'+String(sec%60).padStart(2,'0')
}
async function novelBody(f){
 let text=f.text
 if(!text&&f.file.size){
  if(f.file.size>12000000)throw Error('请按卷拆分文件')
  const raw=await f.file.arrayBuffer()
  try{text=new TextDecoder('utf-8',{fatal:true}).decode(raw)}catch{text=new TextDecoder('gb18030').decode(raw)}
 }
 if(!text.trim())throw Error('请选择文件或粘贴小说')
 const {density,dialogue,freedom}=f
 return {title:active().title,text,pace:{seconds:+f.seconds,minutes:+f.minutes,narration:+f.narration,density,dialogue,freedom}}
}
function importNovel(){
 edit('小说拆成多个镜头',small('每章默认一集。空行分场，句子和动作拆成镜头。只想做一镜，请用「新建单镜头」。')+
 field('file','选择 TXT','','file','accept=".txt"')+area('text','或粘贴小说','','')+
 '<div class="grid">'+select('density','镜头密度',{detail:'细分长句',normal:'按句拆分',compact:'合并短句'},'normal')+
 field('seconds','每镜目标秒数',6,'number','min="2" max="30" required')+
 field('minutes','每集目标分钟数（0 按章节）',0,'number','min="0" max="60" required')+'</div>'+
 '<details><summary>对白、旁白和改编</summary>'+select('dialogue','对白',{保留对白:'保留对白',精简对白:'精简对白',少对白:'少对白'},'保留对白')+
 field('narration','建议旁白占比 %',20,'number','min="0" max="100" required')+
 select('freedom','改编程度',{忠于原文:'忠于原文',适度改编:'适度改编',自由改编:'自由改编'},'忠于原文')+'</details>'+
 btn('plan','预览拆分，不启动制作')+'<div id="outline" class="stack"></div>',async f=>{
  const result=await post(base()+'/import',await novelBody(f))
  eid=result.eid;sid=result.sid;view='shot';index=0;screening=false
 },'按顺序导入并开始')
 form.oninput=()=>{if($('#outline'))$('#outline').replaceChildren()}
}
async function outline(){
 const box=$('#outline')
 if(!form.reportValidity())return
 const result=await post('/plan',await novelBody(Object.fromEntries(new FormData(form))))
 box.innerHTML='<b>共 '+result.count+' 镜 · 预计 '+timeOf(1000*result.seconds)+'</b>'+small('最多预览前 40 集，每集前 12 镜。时长由实际分镜和配音决定。')+
 list(result.episodes,e=>card(line('<b>'+esc(e.title)+'</b>',small(e.count+' 镜'))+list(e.shots,([s,n,t],i)=>line(small('场 '+s+' · 镜 '+(i+1)),esc(t)))))
}
async function localImagePanel(uid){
 const source=uid<0?imports.find(w=>w.id===-uid):workflows.find(w=>w.id===uid)
 if(!source)throw Error('工作流已移除，请刷新')
 const main=tools.nodes.find(n=>n.id===source.node)||tools.nodes.find(n=>n.name==='ComfyUI')||tools.nodes[0]
 const url=n=>n?'http://'+n.address+':'+n.port:''
 const body=card('<b>连接 ComfyUI</b><div class="local-connect">'+
  field('host','ComfyUI 地址',url(main),'text','required placeholder="http://127.0.0.1:8188"')+
  '<button type="button" id="local-read">连接并读取 LoRA</button></div><small>填写运行 ComfyUI 的主机地址，仅在连接时读取模型列表。</small><small id="local-result" role="status"></small>')+
  '<div id="local-params" class="stack"></div>'+
  field('preset','预设名称',source.name.replace(/ · [a-f0-9]{8}$/,'').slice(0,42),'text','required maxlength="42"')+
  small('所有项目共用。保存并选用新预设，原始模板保持不变。')+
  '<details><summary>多台电脑</summary>'+group(btn('node','添加本地电脑'))+'</details>'
 let catalog=[],data,version=0
 function address(){
  const raw=form.elements.host.value.trim()
  const m=raw.match(/^(?:http:\/\/)?(\d{1,3}(?:\.\d{1,3}){3})(?::(\d{1,5}))?\/?$/i)
  if(!m)throw Error('请填写 ComfyUI 地址和端口，例如 127.0.0.1:8188')
  return {ip:m[1],port:+(m[2]||8188)}
 }
 edit('编辑 · '+source.name,body,async f=>{
  if(!data)throw Error('请先加载工作流')
  const values={}
  for(const [id,control] of Object.entries(data.controls)){
   values[id]={}
   for(const name of Object.keys(control.fields)){
    const value=f[id+'_'+name]
    if(value==null||!value.trim())throw Error('请填写完整生图参数')
    if(name==='lora_name'&&catalog.length&&!catalog.includes(value))throw Error('这台电脑找不到 '+value+'，请重新选择 LoRA')
    values[id][name]=name==='lora_name'?value:+value
   }
  }
  await post('/local-image',{...address(),values,name:f.preset.trim(),workflow:uid,mask:false})
  return {message:'已保存并选用工作流预设'}
 },'保存并选用')
 const box=$('#local-params'),status=$('#local-result'),connect=$('#local-read'),host=form.elements.host

 const labels={strength_model:'模型权重',strength_clip:'文本权重',width:'宽度',height:'高度',steps:'步数',cfg:'提示词引导强度',scale_by:'放大倍数'}
 const title={EmptyLatentImage:'基础尺寸',EmptySD3LatentImage:'基础尺寸',LatentUpscaleBy:'二次精修'}
 function fill(){
  for(const el of box.querySelectorAll('select[data-lora]')){
   const current=el.value
   const term=box.querySelector('#local-search')?.value.trim().toLowerCase()||''
   el.innerHTML=opt(Object.fromEntries([...new Set([current,...catalog.filter(s=>s.toLowerCase().includes(term))])].map(x=>[x,x])),current)
  }
 }

 host.oninput=()=>{catalog=[];fill();status.textContent='地址已改变，请重新连接'}
 connect.onclick=async()=>{
  const current=host.value
  connect.disabled=true;status.textContent='正在读取 LoRA…'
  try{
   const r=await post('/local-image/connect',address())
   if(!box.isConnected||current!==host.value)return
   catalog=r.loras;fill();status.textContent='已连接 · 找到 '+catalog.length+' 个 LoRA'
  }catch(e){if(current===host.value)status.textContent=e.message}
  finally{connect.disabled=false}
 }
 function recalc(){
  if(!data?.builtin)return
  const get=k=>Number(form.elements[k].value)
  const size=k=>Math.round(get('8_'+k)*get('14_scale_by')/8)*8
  $('#local-size').textContent='精修后约 '+size('width')+' × '+size('height')
 }
 async function loadFields(){
  const ticket=++version
  data=null;box.textContent='读取参数…'
  try{
   const result=await api('/local-image/'+uid)
   if(ticket!==version||!box.isConnected)return
   data=result
   let loras='',sizes='',samplers='',count=0
   for(const [id,c] of Object.entries(data.controls)){
    const key=x=>id+'_'+x
    const numeric=Object.keys(c.fields).filter(k=>k!=='lora_name')
    const inputs='<div class="local-pair">'+list(numeric,k=>field(esc(key(k)),labels[k],c.fields[k],'number',
     'required step="'+(['width','height'].includes(k)?8:k==='steps'?1:'any')+'"'))+'</div>'
    const heading='<b>'+esc(title[c.type]||c.title)+'</b>'
    if(c.fields.lora_name!==undefined){
     const n=c.fields.lora_name
     loras+=card('<b>槽位 '+(++count)+' · '+esc(c.title)+'</b>'+'<label>LoRA 文件<select data-lora name="'+esc(key('lora_name'))+'">'+opt({[n]:n},n)+'</select></label>'+inputs+
       '<button type="button" data-zero="'+esc(id)+'">关闭这个 LoRA</button>')
    }else if(c.type==='KSampler')samplers+=heading+inputs
    else sizes+=heading+inputs
   }
   box.innerHTML=(loras?'<b>LoRA · '+count+' 个槽位</b><label>搜索 LoRA<input type="search" id="local-search" placeholder="输入文件名筛选"></label>'+small('选文件后设置权重。两项均为 0 时关闭，换文件后可分别调整。')+loras:small('未识别到可编辑的 LoRA 槽位。'))+
    (sizes?card((data.builtin?'<div class="group">'+['横屏 16:9','竖屏 9:16','方图 1:1'].map((t,i)=>'<button type="button" data-aspect="'+i+'">'+t+'</button>').join('')+'</div>':'')+sizes+
     (data.builtin?'<strong class="done" id="local-size"></strong>':'')):small('尺寸由工作流内部控制。'))+
    (data.kind==='inpaint'?small('自动从本镜头最佳图片生成透明蒙版。'):'' )+
    (samplers?'<details><summary>采样参数</summary><div class="stack">'+samplers+'</div></details>':'')
   fill();recalc()
  }catch(e){if(ticket===version)box.textContent=e.message}
 }
 box.oninput=e=>{if(e.target.id==='local-search')fill();else recalc()}
 box.onchange=e=>{
  if(e.target.matches('[data-lora]')){
   const weights=[...e.target.closest('.card').querySelectorAll('input')]
   if(weights.every(w=>+w.value===0))weights.forEach(w=>w.value=1)
  }
 }
 box.onclick=e=>{
  if(e.target.dataset.zero!==undefined)e.target.closest('.card').querySelectorAll('input').forEach(w=>w.value=0)
  if(e.target.dataset.aspect!==undefined){
   const [w,h]=[[1024,576],[576,1024],[1024,1024]][+e.target.dataset.aspect]
   form.elements['8_width'].value=w;form.elements['8_height'].value=h;recalc()
  }
 }

 await loadFields()
}

function workflowPanel(k){
 const matches=workflows.filter(w=>w.kind===k),originals=imports.filter(w=>w.kind===k)
 return card(line('<b>本地 · ComfyUI</b>',primary('workflow','导入工作流',k))+
  '<label>'+esc(kinds[k])+'工作流<select data-workflow="'+k+'"><option value="">选择工作流…</option>'+
  list(matches,w=>'<option value="'+w.id+'" '+(w.active?'selected':'')+'>'+esc(w.name)+'</option>')+
  list(originals,w=>'<option value="-'+w.id+'">'+esc(w.name)+' · 编辑模板</option>')+'<option value="import">＋ 导入工作流</option></select></label>'+
  (k==='inpaint'?small('使用原图和自动生成的透明蒙版，仅重绘选区。'):'')+
  (!originals.length&&!matches.length?small('先导入工作流，识别后即可编辑地址、LoRA 和生成参数。'):'')+
  list(originals,w=>line('<div><b>'+esc(w.name)+'</b>'+small('原始模板 · '+w.slots+' 个 LoRA 槽位')+'</div>',
   group(btn('local-image','编辑',-w.id),btn('remove-import','移除',w.id))))+
  (matches.length?'<hr><b>已保存的预设</b>':'')+
  list(matches,w=>line('<div>'+esc(w.name)+small(tools.nodes.find(n=>n.id===w.node)?.name)+'</div>',
   group(w.active?state('done','使用中'):btn('activate','选用',w.id),btn('local-image','编辑',w.id),k==='video'?btn('pattern','模型模板',w.id):'',btn('dependencies','检查节点',w.id),btn('drop-workflow','删除预设',w.id,'danger')))))
}
function graphEditor(k){
 let fileGraph,manual=false,slots=[]
 const names={positive:'提示词',negative:'负面词',seed:'随机种子',reference:'参考图',tail:'上一镜尾帧',lora:'LoRA 名称',weight:'LoRA 权重',image:'首帧图片',duration_ms:'时长（毫秒）',camera:'机位',action:'动作'}
 const keys=k==='inpaint'?['image','seed','positive','negative']:k==='image'?['positive','seed','negative','reference','tail','lora','weight']:['image','seed','positive','negative','duration_ms','camera','action']
 function advanced(){
  if(!fileGraph||manual)return
  const graph=fileGraph.prompt?.inputs?fileGraph:(fileGraph.prompt||fileGraph)
  if(Array.isArray(graph.nodes)||!Object.values(graph).every(n=>n?.inputs&&n?.class_type))return
  const outputs={},opts={'':'使用原值'}
  for(const [id,n] of Object.entries(graph)){
   outputs[id]=(n._meta?.title||n.class_type)+' · '+id
   for(const [field,value] of Object.entries(n.inputs))if(['string','number'].includes(typeof value)){
    slots.push([id,field]);opts[String(slots.length)]=outputs[id]+' / '+field
   }
  }
  manual=true
  $('#manual-sockets').innerHTML='<details><summary>无法自动识别时，可手动指定</summary>'+
    select('output','成品出口',outputs,Object.keys(outputs).find(id=>/save|videocombine/i.test(graph[id].class_type)))+
    list(keys,(key,i)=>select(key,names[key]+(i<2?'（必填）':''),opts,''))+'</details>'
 }
 edit('导入 ComfyUI 工作流',small('使用 ComfyUI 的「导出 API 格式」JSON。只导入你信任且不含密钥的文件。')+

  '<div id="import-file">'+field('file','工作流文件','','file','accept=".json,application/json"')+'</div>'+
  field('name','工作流名称','','text','required maxlength="64"')+
  '<div id="manual-sockets"></div>',async f=>{
   const body={name:f.name.trim(),kind:k}
   {
    const file=f.file
    if(!file?.size||file.size>2000000)throw Error('请选择不超过 2 MB 的 JSON 文件')
    try{fileGraph=JSON.parse(await file.text())}catch{throw Error('文件内容无法解析，请重新导出 JSON')}
    body.graph=fileGraph
    if(manual&&$('#manual-sockets details')?.open){
     body.output=f.output;body.mapping={}
     for(const key of keys)if(f[key])body.mapping[key]=slots[+f[key]-1]
    }
   }
   try{return await post('/imports',body)}
   catch(e){if(e.message.includes('高级设置'))advanced();throw e}
  },'导入并识别')
 const fields=form.elements
 function changed(){
  manual=false;slots=[];fileGraph=null;$('#manual-sockets').replaceChildren()


  fields.namedItem('name').value=(fields.file.files[0]?.name||'').replace(/\.json$/i,'').slice(0,64)
 }
 fields.file.onchange=changed

}
async function showQueue(offset=0){
 const q=await api('/queue?offset='+offset)
 edit('制作队列',small('勾选镜头后批量操作。撤出会保留已完成的内容，已提交的渲染不会被中断。')+
 group(btn('queue','刷新',offset),btn('batch','优先','first'),btn('batch','正常顺序','normal'),btn('batch','暂停','pause'),btn('batch','恢复','resume'),btn('batch','撤出','cancel'))+
 '<div class="queue-list">'+(list(q.items,i=>'<label class="queue-item"><input type="checkbox" name="sid" value="'+i.id+'"><span>'+esc(i.title)+' · 第 '+i.seq+' 集 · 镜 '+i.shot_no+(i.priority===0?' ★':'')+'<br>'+small(i.stage+' '+titles[stages.indexOf(i.stage)]+' · '+(i.note||'尚未开始'))+'</span></label>')||small('没有未完成的任务'))+'</div>'+
 group(offset?btn('queue','上一页',offset-100):'',q.more?btn('queue','下一页',offset+100):'')+
 '<hr>'+line('<h3>今日 API 用量 · UTC</h3>',btn('limit',q.limit?'每日上限 '+q.limit+' 次':'设置每日次数上限',q.limit))+
 (list(q.usage,u=>card(line(esc(u.provider),small(u.calls+' 次 · '+(u.tokens??'未知')+' Token'))+small((u.unpriced?'有 '+u.unpriced+' 次未返回价格':'费用 '+(u.cost_micros/1000000))+' · 待核对 '+u.uncertain+' 次')))||small('今天还没有 API 调用'))+
 (q.metrics.length?'<details><summary>各镜头用量 · 前 100 项</summary>'+list(q.metrics,m=>line(esc(m.title)+' · 第 '+m.seq+' 集 · 镜 '+m.shot_no,small(m.calls+' 次 · '+(m.tokens??'未知')+' Token · '+(m.unpriced?'部分价格未知':'费用 '+m.cost/1000000))))+'</details>':'')+
 (q.performance.length?'<details><summary>工具表现</summary>'+list(q.performance,m=>line(esc(m.provider),small('成功提交 '+m.successes+' / '+m.attempts+' · 平均 '+m.ms+' ms')))+'</details>':'')+small('只统计已知费用。未返回价格不代表免费，请以服务商账单为准。'))
}
async function library(){
 const rows=await api(base()+'/library')
 edit('整集成片库',small('合成后在这里回看不同版本。选择版本可下载视频、字幕和剪辑清单。')+
 (list(rows,r=>card(line('<b>第 '+r.seq+' 集 · 版本 '+r.revision+'</b>',small(r.confirmed_at?'已确认':r.state==='passed'?timeOf(r.duration_ms):'未通过或尚未完成'))+
 small(r.title)+(r.state==='passed'?btn('master','查看成片',r.id):'')))||small('尚未合成整集')))
}
async function showMaster(id){
 const url=base()+'/library/'+id,src=play('master',id),data=await api(url)
 edit('整集审片',line(btn('library','返回成片库'),primary('confirm-master','确认此版整集',id))+
 '<video id="film" controls preload="metadata" src="'+src+'"></video>'+
 group('<a download href="'+src+'">下载 MP4</a>',data.subtitles?'<a download href="'+url+'/subtitles">下载字幕</a>':'',btn('export','导出剪辑清单',id))+
 list(data.cuts,c=>line(btn('seek',timeOf(c.start)+' · 镜头 '+c.number,c.start),btn('jump','回到镜头',c.shot))))
}
const agentUrl=()=>shotUrl()+'/stages/'+stage()+'/feedback'
const notes=new Map()
let turnTicket=0
let reviewPolicies={}
const threadKey=()=>agentUrl()+'?sample='+(currentSample()?.id||0)
function agentProviders(){
 const k=stage(),cfg=reviewPolicies[k]
 const choices=purpose=>chosenReview(purpose,cfg[purpose])
 return '<details id="agent-settings"><summary>本步审查 API</summary><div class="stack">'+
 apiGuide('review_'+k)+small('设置对所有项目的这一步生效。上面的预设先用，不可用时尝试下一个。移动后点击保存。模型需支持所选媒体和 JSON 回复。')+
 (['3','5'].includes(k)?select('mode','视频怎么送审',{frames:'抽帧 · 省流量',full:'整段 · 480p，最多两分钟',hybrid:'先抽帧，可疑处再看 4 秒视频'},cfg.mode):'')+
 '<b>自动审查</b>'+choices('auto')+small('未选择时沿用原流程，分镜和成片不额外调用大模型。')+
 '<label class="review-choice"><input name="shared" type="checkbox" '+(cfg.shared?'checked':'')+'>使用自动审查模型进行对话</label>'+
 '<section id="chat-options" '+(cfg.shared?'hidden':'')+'><b>单独选择对话模型</b>'+choices('chat')+'</section>'+
 primary('agent-save','保存审查设置')+small('选择预设后保存。移除不会删除预设。')+'</div></details>'
}
function reviewSummary(){
 const k=stage(),cfg=reviewPolicies[k],ids=cfg.shared?cfg.auto:cfg.chat
 const names=ids=>[...new Set(ids.map(id=>presetFor(id)?.name||providers.find(p=>p.id===id)?.model_name))].join(' → ')
 const report=detail.review_reports.find(r=>r.stage===k&&r.sample===currentSample()?.id)
 const score=report&&JSON.parse(report.report)
 return line(small('自动审查 · '+(names(cfg.auto)||'原流程')),small('对话 · '+(names(ids)||'仅文字助手')))+
 small(({'1A':'开启自动审查后，首稿只做检查。新稿逐轮挑战优胜稿，最后采用胜者。','2':'首轮多图两两对比，之后每轮新图挑战当前胜者。有硬伤不能入选。','3':'视频逐个对比，胜者保留。','4':'配音逐条试听对比，超时或有硬伤会重试。','5':'成片先过本地硬检。开启自动审查后，新版与上次优胜版对比，最终由你确认。'})[k])+
 (score?card(state(score.hard_fault?'error':score.opponent?'done':'waiting',score.selected_from?'采用 R'+score.selected_from:score.hard_fault?'审查未通过':score.opponent?'胜出版本 #'+score.champion:score.champion?'首版检查':'历史记录')+small(score.reason)+list(score.checks||[],(c,i)=>line('<b>'+esc(score.axes[i])+'</b>',small(c.evidence)))):'')+
 small(ids.length?apiGuides['review_'+k][1]+(['3','5'].includes(k)?' 当前方式：'+({frames:'抽帧',full:'整段视频',hybrid:'抽帧后按需复看'})[cfg.mode]+'。可在对话中指定时间，如第 3 秒。':''):'只发送文字和审查摘要，不上传媒体。')
}
function draftRows(type,items){
 const isEntity=type==='entities'
 return '<div class="stack"><b>'+(isEntity?'实体状态圣经':'导演风格手册')+'</b>'+
 (list(items,(x,i)=>{
  const old=isEntity?project.people.find(p=>p.entity_name===x.name&&p.entity_type===x.kind):project.rules.find(r=>r.id===x.id)
  const id='proposed-'+type+i
  return `<div class="card stack" data-book="${type}" data-row="${i}" data-rule="${x.id||0}">`+
    check(id,old?'更新已有条目':'写入或合并重复条目',true)+
    (old?small('当前内容 · '+(isEntity?old.physical_state:old.rule_text)):'')+
    (isEntity?field('name','名称',x.name)+field('kind','类型',x.kind)+area('description','新设定',x.description):
     select('category','分类',{visual:'视觉',audio:'音频'},x.category)+area('text','新规则',x.text))+'</div>'
 })||small('无需写入'))+'</div>'
}
function preview(turn){
 const p=turn.plan
 const meta=[p.duration_ms?'时长 '+p.duration_ms+' ms':'',p.video?'视频 #'+p.video:'',p.audio?'音频 #'+p.audio:'',p.gain!=null?'混音增益 '+p.gain+'×':''].filter(Boolean).join(' · ')
 return '<div class="card stack proposal">'+line('<b>重生成方案</b>',state('waiting','待确认'))+
 '<h2>回到 '+p.target+' · '+titles[stages.indexOf(p.target)]+'</h2><p class="text">'+esc(p.instruction)+'</p>'+
 (meta?small(meta):'')+(p.prompt?pretty(p.prompt):'')+
 '<hr>'+small('勾选要写入的条目。取消勾选仅跳过该条手册更新。')+
 '<div class="grid">'+draftRows('entities',p.entities)+draftRows('rules',p.rules)+'</div>'+
 group(primary('agent-confirm','确认重生成并写入手册',turn.id),btn('agent-cancel','取消方案',turn.id))+'</div>'
}
async function loadAgent(){
 const path=threadKey(),ticket=++turnTicket,box=$('#agent')
 if(box.dataset.path!==path)box.innerHTML=small('正在读取审片记录…')
 box.dataset.path=path
 const turns=await api(path)
 if(ticket!==turnTicket||path!==threadKey()||box.hidden)return
 const last=turns.at(-1),waiting=last?.state==='draft'
 const labels={draft:'待确认',superseded:'已微调',executed:'已提交',queued:'已排队',failed:'执行失败',cancelled:'已取消'}
 const nodes=providers.filter(p=>p.stage==='feedback_agent'||p.stage.startsWith('review_'))
 const text=notes.get(path)||''
 box.innerHTML=line('<h2>审片修改对话</h2>',group(currentSample()?btn('agent-history','早期对话'):'',btn('agent-settings','配置 API')))+
 '<div class="stack">'+agentProviders()+reviewSummary()+
 (!nodes.length?small('尚未配置审片模型。可在上方设置独立的模型、地址和密钥。'):'')+
 '<div id="thread" aria-live="polite">'+list(turns,t=>'<article><p class="text usernote">'+esc(t.message)+'</p>'+
 line('<b>审片助手</b>',small(t.result==='answer'?'仅回复':labels[t.state]))+'<p class="text">'+esc(t.plan.reply)+'</p>'+
 (t.applied?'<details><summary>执行记录</summary>'+pretty(t.applied)+'</details>':'')+'</article>')+'</div>'+
 (detail.shot.final_id?small('成片已锁定，对话仅供查阅。'):
 '<div class="scope-label">正在讨论　<b id="chat-version">'+esc(currentSample()?sampleName(currentSample()):titles[index])+'</b></div>'+
 area('comment','修改意见',text,'maxlength="4000" placeholder="例如：保持角色蓝色外套，镜头推进慢一点。"')+
 line(small('确认方案后才会重跑并更新手册。'),primary('agent-send',waiting?'继续微调':'发送意见',last?.id||''))+
 (waiting?preview(last):''))+'</div>'
 const share=$('#agent-settings [name=shared]')
 share.onchange=()=>$('#chat-options').hidden=share.checked
 const input=$('#agent textarea[name=comment]')
 if(input)input.oninput=()=>notes.set(path,input.value)
 $('#thread').scrollTop=$('#thread').scrollHeight
 countdown()
}
function collectChanges(){
 const edits={entities:[],rules:[]}
 for(const row of document.querySelectorAll('#agent [data-book]')){
  if(!row.querySelector('input[type=checkbox]').checked)continue
  const get=k=>row.querySelector('[name="'+k+'"]').value.trim()
  const book=row.dataset.book
  if(book==='entities')edits.entities.push({name:get('name'),kind:get('kind'),description:get('description')})
  else {
   const category=get('category'),id=+row.dataset.rule
   edits.rules.push({category,text:get('text'),id:id&&project.rules.find(r=>r.id===id)?.category===category?id:null})
  }
 }
 return edits
}
async function agentAction(a,id){
 const path=threadKey()
 if($('#agent').dataset.path!==path)throw Error('样片已更新，请重新选择版本')
 if(a==='agent-history'){
  const history=await api(agentUrl())
  if(path===threadKey())edit('未指定版本的早期对话',list(history,t=>card('<p class="text">'+esc(t.message)+'</p><p class="text">'+esc(t.plan.reply)+'</p>'))||small('暂无记录'))
  return
 }
 if(a==='agent-save'){
  const box=$('#agent-settings')
  const ids=n=>reviewIds(box,n,k)
  const k=stage()
  reviewPolicies[k]=await api('/reviews/'+k,{auto:await ids('auto'),chat:await ids('chat'),shared:box.querySelector('[name=shared]').checked,mode:box.querySelector('[name=mode]')?.value||'frames'},'PUT')
  ;[apiPresets,providers]=await Promise.all([api('/api-presets'),api('/api_providers')])
  if(path===threadKey())await loadAgent()
  notice('已保存本步审查设置');return
 }
 if(a==='agent-settings'){
  const el=$('#agent-settings');el.open=!el.open;el.scrollIntoView({block:'nearest'});return
 }
 if(a==='agent-send'){
  const message=$('#agent textarea[name=comment]').value.trim()
  if(!message)throw Error('请先描述修改意见')
  const button=$('#agent [data-a=agent-send]')
  button.textContent='正在生成方案…'
  try{
   const a=currentSample(),prefix=a?'【'+sampleName(a)+'】':''
   await post(path,{message:prefix+message,previous:+id||null});notes.delete(path)
  }
  finally{button.textContent='发送意见'}
 }else if(a==='agent-confirm'){
  const changes=collectChanges()
  const v=await post(agentUrl()+'/'+id+'/confirm?'+path.split('?')[1],changes)
  if(view==='shot'&&path===threadKey())index=stages.indexOf(v.target)
  notice('已写入 '+v.updates.length+' 条设定 · '+({waiting:'等待工具',queued:'视频已排队',passed:'硬检通过',hold:'硬检未通过',review:'待人工复核'}[v.result]||'已触发重生成'))
  window.scrollTo(0,0)
 }else if(a==='agent-cancel'){
  await post(agentUrl()+'/'+id+'/cancel?'+path.split('?')[1])
 }
 await refresh()
}
function openLocation(){
 const match=location.hash.match(/^#\/projects\/(\d+)\/shots\/(\d+)\/stages\/(1A|1B|2|3|4|5)(\/review)?$/)
 if(match){screening=!!match[4];pid=+match[1];sid=+match[2];eid='';index=stages.indexOf(match[3]);view='shot'}
 refresh(!match).catch(report)
}
window.addEventListener('popstate',openLocation)
openLocation()
poll()
