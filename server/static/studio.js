'use strict'
const $ = id => document.getElementById(id)
const text = (id,value) => { if ($(id).textContent!==String(value)) $(id).textContent=value }
const names = ['happy','sad','angry','surprised','love','sleep','neutral','blink','stretch','drink']
const titles = ['开心','难过','生气','惊讶','喜欢','睡觉','待机','眨眼','伸懒腰','喝水']
const labels = Object.fromEntries(names.map((n,i)=>[n,titles[i]]))
labels.fish='鱼缸'
let state, tab, toastTimer, polling=false, queued=false, ready=null, uploading=false, audioCtx
let point=[0,0], pendingGaze=null, moving=false, dragging=false, gazeHold=0
let brightHold=0, brightTimer, busyBright=false, nextBright=null, busyLink=false
function toast(message){
  text('toast',message)
  clearTimeout(toastTimer)
  toastTimer=setTimeout(()=>text('toast',''),3300)
}
async function request(path,body){
  const config={signal:AbortSignal.timeout(35000)}
  if(body!==undefined){
    config.method='POST'
    if(body instanceof FormData)config.body=body
    else{config.headers={'Content-Type':'application/json'};config.body=JSON.stringify(body)}
  }
  const resp=await fetch('/api/'+path,config)
  const data=await resp.json()
  if(!resp.ok||data.ok===false)throw Error(data.error||data.msg||data.resp||'操作失败')
  return data
}
async function action(path,body={}){
  if(/^(expr\/|scene\/|eyes\/|life\/|next$)/.test(path))window.endTrick?.()
  try{return await request(path,body)}
  catch(e){toast(e.message)}
  finally{refresh()}
}
async function refresh(){
  if(polling){queued=true;return}
  polling=true
  try{state=await request('status');render(state)}
  catch(e){
    text('statusText','服务未响应')
    $('link').classList.remove('online')
    text('err','请运行「一键启动桌宠」，再检查本地服务。')
    if(!(e instanceof TypeError))console.error(e)
  }finally{
    polling=false
    if(queued){queued=false;refresh()}
  }
}
function navigate(){
  tab=['home','talk','focus','watch','care','device'].includes(location.hash.slice(1))?location.hash.slice(1):'home'
  document.querySelectorAll('.glass section').forEach(el=>el.hidden=el.id!==tab)
  document.querySelectorAll('nav a').forEach(el=>{
    if(el.hash==='#'+tab)el.setAttribute('aria-current','page')
    else el.removeAttribute('aria-current')
  })
  if(tab!=='talk')window.endTalk?.()
  if(tab!=='home')window.endTrick?.()
  if(state)render(state)
}
document.querySelectorAll('a[href^="#"]').forEach(a=>a.onclick=e=>{
  e.preventDefault()
  history.pushState(null,'',a.hash)
  navigate()
  if(innerWidth<=760&&a.hash!=='#home')$(tab).scrollIntoView({block:'nearest'})
})
addEventListener('popstate',navigate)
names.forEach((n,i)=>{
  const b=document.createElement('button')
  b.innerHTML='<img alt="" src="/static/art/'+n+'.png">'+titles[i]
  b.onclick=()=>action('expr/'+n)
  b.dataset.expr=n
  $('exprGrid').append(b)
})
document.querySelectorAll('[data-action]').forEach(b=>b.onclick=()=>{
  gazeHold=0
  action(b.dataset.action)
})
const owners={manual:'手动',agent:'任务状态灯',face:'人脸跟随',mouse:'鼠标跟随'}
const modes={fake:'演示',ble:'蓝牙',serial:'串口',wifi:'无线网络'}
function render(s){
  const connected=s.connected,mode=modes[s.mode]||'设备'
  $('link').classList.toggle('online',connected&&!s.paused)
  text('statusText',s.paused?'已让出连接':connected?mode+'已连接':busyLink?'正在连接':'未连接')
  text('mode',mode)
  text('deviceName',connected?'DeskPet　'+(s.device||''):'请确认设备已开机，并已断开手机连接。')
  text('connToggle',connected?'断开并让给手机':'重新连接')
  for(const name of ['Ble','Serial'])$('conn'+name).classList.toggle('active',connected&&s.mode===name.toLowerCase())
  $('autoReconnect').checked=s.auto_reconnect
  text('err',s.last_error||'')
  const a=s.agent
  text('agentNow',a.name+' · '+Math.floor(a.since)+' 秒')
  text('agentLabel',[a.label,a.error].filter(Boolean).join(' · ')||'WorkBuddy 的任务进度会自动同步。')
  text('agentChipText',a.name)
  $('agentDot').className=a.state
  const label=labels[s.expr]||'开心'
  text('curBig',window.voiceMotion?.label||(s.eyes_only?'纯眼睛':label))
  text('owner',owners[s.gaze.owner]||'自由')
  text('gazeText',!connected?'连接设备后即可控制':s.scene==='fish'?'轻触表情，返回小球':s.gaze.circle?'视线转圈中':owners[s.gaze.owner]||'拖动小球，改变视线')
  if(!dragging&&performance.now()>gazeHold)showPoint(s.gaze.x,s.gaze.y)
  if(lastExpr!==[s.expr,s.eyes_only,s.gaze.circle,s.life].join()){
    lastExpr=[s.expr,s.eyes_only,s.gaze.circle,s.life].join()
    for(const b of $('exprGrid').children)b.setAttribute('aria-pressed',String(s.expr===b.dataset.expr))
    paintSoon()
  }
  $('life').checked=s.life!==false
  $('eyes').checked=!!s.eyes_only
  $('fish').checked=s.scene==='fish'
  if(!busyBright&&nextBright===null&&performance.now()>brightHold)slider('bright',s.brightness)
  $('mouse').checked=s.mouse.running
  text('mousePos',s.mouse.running?'鼠标位置　'+s.mouse.cursor.x+'，'+s.mouse.cursor.y:'')
  const cam=!!s.camera?.running,track=!!s.tracker?.running
  text('camBtn',cam?'关闭摄像头':'开启摄像头')
  text('trackBtn',track?'停止跟随':'开启人脸跟随')
  text('frameInfo',(track?(s.tracker.face?'已发现人脸':'未发现人脸')+'　':'')+(track?s.tracker.fps:s.camera?.fps||0)+' fps')
  $('video').hidden=$('photo').hidden=!cam
  if(!videoBusy&&cam)videoFrame()
  renderCare(s.reminders)
  renderOta(s.ota)
  window.renderDesk?.(s)
  window.updateTricks?.(s)
}
function slider(id,v){
  const el=$(id)
  el.value=v
  el.style.setProperty('--p',100*(el.value-el.min)/(el.max-el.min)+'%')
  el.nextElementSibling.value=id==='bright'?Math.round(v)+'%':Number(v).toFixed(1)
  if(id==='bright')$('screen').style.filter='brightness('+(0.23+.0077*v)+')'
}
async function sendBright(){
  if(busyBright||nextBright===null)return
  busyBright=true
  const v=nextBright
  nextBright=null
  await action('brightness/'+v)
  busyBright=false
  if(nextBright!==null)sendBright()
}
for(const id of ['bright','gain','sens']){
  const el=$(id)
  slider(id,+el.value)
  el.oninput=()=>{
    slider(id,+el.value)
    if(id==='bright'){
      brightHold=performance.now()+650
      nextBright=+el.value
      clearTimeout(brightTimer)
      brightTimer=setTimeout(sendBright,60)
    }
  }
  el.onchange=()=>id==='bright'?sendBright():action((id==='gain'?'mouse/gain/':'track/sens/')+Number(el.value).toFixed(1))
}
$('life').onchange=e=>action('life/'+Number(e.target.checked))
$('eyes').onchange=e=>action('eyes/'+Number(e.target.checked))
$('fish').onchange=e=>action('scene/'+(e.target.checked?'fish':'face'))
$('mouse').onchange=e=>action('mouse/'+(e.target.checked?'start':'stop'))
$('autoReconnect').onchange=e=>action('autoreconnect/'+Number(e.target.checked))
function showPoint(x,y){
  if(x!==point[0]||y!==point[1]){point=[x,y];paintSoon()}
  $('knob').style.left=50+x*.335+'%'
  $('knob').style.top=50+y*.335+'%'
  text('coords','X '+x+'　Y '+y)
}
async function aim(x,y){
  window.endTrick?.()
  if(!state?.connected||state.ota.running)return
  const norm=Math.max(1,Math.hypot(x,y)/100)
  x=Math.round(x/norm);y=Math.round(y/norm)
  showPoint(x,y)
  state.gaze.circle=false
  gazeHold=performance.now()+550
  pendingGaze=[x,y]
  if(moving)return
  moving=true
  try{
    while(pendingGaze){
      const [gx,gy]=pendingGaze
      pendingGaze=null
      await Promise.all([request('gaze/'+gx+'/'+gy,{}),new Promise(r=>setTimeout(r,40))])
    }
  }catch(e){toast(e.message)}finally{moving=false;refresh()}
}
for(const el of [$('pad'),$('screen')]){
  const update=e=>{
    const r=el.getBoundingClientRect(),gain=el.id==='pad'?295:200
    aim(((e.clientX-r.left)/r.width-.5)*gain,((e.clientY-r.top)/r.height-.5)*gain)
  }
  el.onpointerdown=e=>{dragging=true;el.setPointerCapture(e.pointerId);update(e)}
  el.onpointermove=e=>{if(el.hasPointerCapture(e.pointerId))update(e)}
  el.onlostpointercapture=()=>{dragging=false}
  el.onkeydown=e=>{
    const d={ArrowLeft:[-10,0],ArrowRight:[10,0],ArrowUp:[0,-10],ArrowDown:[0,10]}[e.key]
    if(d){e.preventDefault();aim(point[0]+d[0],point[1]+d[1])}
    if(e.key==='Home')aim(0,0)
  }
}
let videoBusy=false
function videoFrame(){
  if(document.hidden||tab!=='watch'||!state?.camera?.running){videoBusy=false;return}
  videoBusy=true
  const cam=$('cam')
  cam.onload=cam.onerror=()=>setTimeout(videoFrame,70)
  cam.src='/api/camera/frame?t='+Date.now()
}
$('devices').onclick=async()=>{
  const b=$('devices')
  if(state?.camera?.running)return toast('请先关闭摄像头，再检测其他设备')
  b.disabled=true;b.textContent='检测中…'
  try{
    const {devices}=await request('camera/devices')
    if(devices.length)$('camSelect').replaceChildren(...devices.map(d=>new Option('摄像头 '+d.index+'　'+d.width+' × '+d.height,d.index)))
    else toast('没有发现可用摄像头')
  }catch(e){toast(e.message)}finally{b.disabled=false;b.textContent='检测设备'}
}
$('camSelect').onchange=()=>{if(state?.camera?.running)action('camera/start',{index:+$('camSelect').value})}
$('camBtn').onclick=()=>action('camera/'+(state?.camera?.running?'stop':'start'),{index:+$('camSelect').value})
$('trackBtn').onclick=async()=>{
  if(!state?.tracker?.running&&!state?.camera?.running){
    if(!state?.connected)return toast('请先连接桌宠')
    if(!await action('camera/start',{index:+$('camSelect').value}))return
  }
  action('track/'+(state?.tracker?.running?'stop':'start'))
}
$('photo').onclick=async()=>{
  const r=await action('camera/photo')
  if(r)text('photoMsg','已保存到 '+r.path)
}
const seen={}
function renderCare(items){
  const active=[]
  for(const [k,r] of Object.entries(items)){
    if(!$(k+'-on')){
      const box=document.createElement('div')
      box.innerHTML=`<div class="line"></div><label class="row"><h3>${k==='sit'?'久坐提醒':'喝水提醒'}</h3><input id="${k}-on" type="checkbox" role="switch"></label>
      <div class="row"><span class="count" id="${k}-clock"></span><select aria-label="提醒间隔" id="${k}-minutes"></select></div>
      <progress max="1" id="${k}-bar"></progress><div class="actions"><button id="${k}-now">立即提醒</button><button id="${k}-later">延后 10 分钟</button><button id="${k}-done">${k==='sit'?'已活动':'已喝水'}</button></div><p id="${k}-info"></p>`
      $('reminders').append(box)
      const path='reminders/'+k
      $(k+'-on').onchange=e=>action(path,{enabled:e.target.checked})
      $(k+'-minutes').onchange=e=>action(path,{interval:+e.target.value})
      $(k+'-now').onclick=()=>action(path+'/trigger')
      $(k+'-done').onclick=async()=>{if(await action(path+'/done'))toast('已记录，从现在重新计时')}
      $(k+'-later').onclick=()=>action(path+'/snooze')
      for(const v of r.presets)$(k+'-minutes').add(new Option('每 '+v+' 分钟',v))
    }
    const select=$(k+'-minutes')
    if(![...select.options].some(opt=>+opt.value===r.interval))select.add(new Option('每 '+r.interval+' 分钟',r.interval))
    select.value=r.interval
    $(k+'-on').checked=r.enabled
    $(k+'-later').disabled=$(k+'-done').disabled=!r.enabled
    $(k+'-now').disabled=!!r.hold||!state.connected
    $(k+'-now').title=r.hold||(!state.connected?'请先连接桌宠':'')
    const n=Math.max(0,Math.ceil(r.next_in||0))
    const time=Math.floor(n/60)+' 分 '+String(n%60).padStart(2,'0')+' 秒'
    text(k+'-clock',!r.enabled?'已关闭':r.hold&&n===0?'等候提醒':time)
    $(k+'-bar').value=r.enabled?Math.max(0,1-n/(r.interval*60)):0
    const stats=[r.hold,r.count?'已提醒 '+r.count+' 次':'',r.completed?'已完成 '+r.completed+' 次':''].filter(Boolean)
    text(k+'-info',stats.join(' · '))
    if(r.enabled)active.push([n,r.name,r.hold])
    if(seen[k]!==undefined&&r.last_trigger>seen[k]&&!state.desk?.quiet&&state.desk?.p!==1){
      toast(r.desc)
      if(window.Notification&&Notification.permission==='granted')new Notification(r.name,{body:r.desc})
      if(audioCtx?.state==='running'){
        const osc=audioCtx.createOscillator(),gain=audioCtx.createGain()
        osc.connect(gain).connect(audioCtx.destination)
        gain.gain.setValueAtTime(.055,audioCtx.currentTime)
        gain.gain.exponentialRampToValueAtTime(.0001,audioCtx.currentTime+.45)
        osc.frequency.value=622;osc.start();osc.stop(audioCtx.currentTime+.5)
      }
    }
    seen[k]=r.last_trigger
  }
  const next=active.sort((a,b)=>a[0]-b[0])[0]
  text('careInfo',next?(next[0]===0?(next[2]||'即将提醒'):Math.ceil(next[0]/60)+' 分钟后')+' · '+next[1]:'提醒已关闭')
  text('notify',window.Notification&&Notification.permission==='granted'?'桌面通知已开启':'开启桌面通知')
}
$('notify').onclick=async()=>{
  if(!window.Notification)return toast('当前浏览器不支持桌面通知')
  if(await Notification.requestPermission()!=='granted')toast('请在浏览器中允许桌面通知')
  refresh()
}
addEventListener('pointerdown',()=>{if(window.AudioContext)audioCtx=new AudioContext()},{once:true})
for(const id of ['connBle','connSerial','connToggle'])$(id).onclick=async()=>{
  if(busyLink)return
  busyLink=true
  const path=id==='connBle'?'connect/ble':id==='connSerial'?'connect/serial':state.connected?'disconnect':'reconnect'
  renderOta(state.ota)
  await action(path)
  busyLink=false
  refresh()
}
function renderOta(o){
  const active=o.running
  for(const id of ['connBle','connSerial','connToggle'])$(id).disabled=active||busyLink
  $('rewrite').disabled=$('otaFile').disabled=$('otaUploadBtn').disabled=active||uploading
  $('otaStartBtn').disabled=active||uploading||!ready||!state.connected
  $('otaCancelBtn').hidden=!active||o.phase==='checking'
  $('otaBar').value=o.pct
  text('otaStatusText',active?o.pct+'%':({done:'已完成',cancelled:'已取消',error:'升级失败'}[o.phase]||'空闲'))
  const speed=o.speed&&active?o.speed+' KB/s':''
  const eta=active&&o.eta?'约剩 '+o.eta+' 秒':o.ok&&o.elapsed?'用时 '+o.elapsed+' 秒':''
  const amount=o.saved?'少传 '+Math.round(100*o.saved/o.original)+'%':''
  text('otaMsg',[o.msg,o.protocol,amount,speed,eta].filter(Boolean).join(' · '))
}
$('otaFile').onchange=()=>{ready=false;text('otaFileInfo','');renderOta(state.ota)}
$('otaUploadBtn').onclick=async()=>{
  const f=$('otaFile').files[0]
  if(!f)return toast('请选择应用固件')
  uploading=true
  ready=null
  renderOta(state.ota)
  text('otaFileInfo','正在检查文件…')
  const form=new FormData()
  form.append('file',f)
  const result=await action('ota/upload',form)
  uploading=false
  ready=result?.md5||null
  if(!ready)text('otaFileInfo','请重新选择有效的应用固件')
  if(result)text('otaFileInfo',result.filename+' · '+(result.size/1048576).toFixed(2)+' MB · MD5 '+result.md5)
  renderOta(state.ota)
}
$('otaStartBtn').onclick=async()=>{
  if(!ready||uploading||!confirm('升级写入后设备会重启，当前计时和今日统计会清空。请保持供电。'))return
  uploading=true
  const md5=ready
  ready=null
  renderOta(state.ota)
  const result=await action('ota/start',{rewrite:$('rewrite').checked,md5})
  uploading=false
  $('rewrite').checked=false
  if(!result)text('otaFileInfo','请重新上传并检查设备连接')
  renderOta(state.ota)
}
$('otaCancelBtn').onclick=()=>action('ota/cancel')
document.addEventListener('visibilitychange',()=>{if(!document.hidden){paintSoon();refresh()}})
function poll(){
  if(!document.hidden)refresh()
  setTimeout(poll,document.hidden?5000:state?.ota.running?420:tab==='watch'?360:950)
}
navigate()
paintSoon()
poll()
