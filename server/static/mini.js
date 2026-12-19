'use strict'
const $=id=>document.getElementById(id)
const names=['happy','sad','angry','surprised','love','sleep','neutral','blink','stretch','drink']
const label=['开心','难过','生气','惊讶','喜欢','睡觉','待机','眨眼','伸懒腰','喝水']
let state={},point=[0,0],localMood=0,busy=false,syncing=false,view='',nextPoll
const miniChannel=window.BroadcastChannel?new BroadcastChannel('deskpet-movement'):null
let motionTimeout
if(miniChannel)miniChannel.onmessage=({data})=>{
  clearTimeout(motionTimeout)
  window.voiceMotion=data?{...data,since:performance.now()-(data.age||0)}:null
  if(data)motionTimeout=setTimeout(()=>{window.voiceMotion=null;paintSoon()},12500)
  paintSoon()
}
const pair=n=>String(n).padStart(2,'0')
function render(){
  const d=state.desk||{},active=!!d.p,online=state.connected
  document.body.classList.toggle('online',!!online)
  document.body.classList.toggle('quiet',!!d.quiet)
  $('miniStatus').textContent=!online?'桌面分身 · 设备离线':d.quiet?'安静模式':active?
    (d.pause?'暂停':d.p===1?'专注':'休息')+' · '+pair(Math.floor(d.left/60))+':'+pair(d.left%60):
    d.clock?'时钟表盘':window.voiceMotion?.label||'笃小球 · '+(label[names.indexOf(state.expr)]||'鱼缸')
  $('miniMain').textContent=active?'结束':d.clock?'回到表情':'换表情'
  $('miniMain').title=$('miniMain').textContent
  $('miniClock').textContent=active?(d.pause?'继续':'暂停'):'专注'
  $('miniClock').title=active?$('miniClock').textContent:'开始 25 分钟专注和 5 分钟休息'
  $('miniClock').disabled=busy||!d.available||d.quiet
  $('miniQuiet').disabled=busy||!d.available
  $('miniQuiet').title=d.quiet?'唤醒屏幕':'安静熄屏'
  $('miniQuiet').setAttribute('aria-label',$('miniQuiet').title)
  $('miniMain').disabled=busy||d.quiet
  const key=[state.expr,state.eyes_only,state.life,state.gaze?.circle,...point,d.quiet,d.p,d.pause,d.left,d.clock,d.clock?d.tod:0,d.shake].join()
  if(view!==key){view=key;paintSoon()}
}
async function sync(){
  if(syncing)return
  syncing=true
  clearTimeout(nextPoll)
  try{
    const response=await fetch('/api/status',{signal:AbortSignal.timeout(3000),cache:'no-store'})
    if(!response.ok)throw Error()
    state=await response.json()
  }catch{state={}}
  if(!state.connected)state={expr:names[localMood],connected:false}
  point=[state.gaze?.x||0,state.gaze?.y||0]
  render()
  syncing=false
  nextPoll=setTimeout(sync,document.hidden?4000:state.desk?.p?600:950)
}
async function action(url,payload={}){
  if(busy)return
  busy=true
  render()
  try{
    const reply=await fetch('/api/'+url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload),signal:AbortSignal.timeout(8000)})
    if(!reply.ok)throw Error((await reply.json()).error||'请检查设备')
  }catch(e){$('miniStatus').textContent=e.message}
  finally{busy=false;sync()}
}
$('miniMain').onclick=()=>{
  if(!state.connected){localMood=(localMood+1)%names.length;state.expr=names[localMood];render();return}
  if(state.desk?.p)return action('desk',{action:'stop'})
  if(state.desk?.clock)return action('desk',{action:'clock',enabled:false})
  action('next')
}
$('screen').ondblclick=()=>{if(!state.desk?.p)$('miniMain').click()}
$('screen').onkeydown=e=>{if(e.key==='Enter'&&!state.desk?.p)$('miniMain').click()}
$('miniClock').onclick=()=>action('desk',state.desk.p?{action:state.desk.pause?'resume':'pause'}:{action:'start',seconds:1500,rest:300})
$('miniQuiet').onclick=()=>action('desk',{action:'quiet',enabled:!state.desk.quiet})
document.addEventListener('visibilitychange',()=>{if(!document.hidden){sync();paintSoon()}})
sync()
