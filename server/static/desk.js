'use strict'
;(()=>{
  const two=n=>String(n).padStart(2,'0')
  const duration=s=>two(Math.floor(s/60))+':'+two(s%60)
  const hours=s=>duration(Math.floor(s/60)%1440)
  const minute=value=>{const [h,m]=value.split(':').map(Number);return h*60+m}
  const presets=[...document.querySelectorAll('#presets button')]
  let waiting=false,editing=false,previous,painting='',mini=null
  function values(){
    return [+$('workMinutes').value,+$('restMinutes').value]
  }
  function setup(){
    const [work,rest]=values()
    for(const b of presets)b.setAttribute('aria-pressed',String(b.dataset.interval===work+','+rest))
    if(!state?.desk?.p){
      text('timerLeft',work>=1&&work<=99&&Number.isInteger(work)?two(work)+':00':'--:--')
      text('timerHint',rest>0?'结束后休息 '+rest+' 分钟':'结束后回到原画面')
    }
  }
  function choose(w,r){
    $('workMinutes').value=w
    $('restMinutes').value=r
    setup()
  }
  for(const b of presets)b.onclick=()=>choose(...b.dataset.interval.split(','))
  $('timerSetup').oninput=setup
  function controls(){
    const d=state?.desk
    const blocked=!d?.available||state?.ota.running||waiting
    for(const k of ['quietBtn','startFocus','skipWork','stopFocus','togglePause','clockFace','syncTime','motionOn','nightOn','saveNight'])$(k).disabled=blocked
    $('nightTimes').hidden=!$('nightOn').checked
    $('nightFrom').disabled=$('nightTo').disabled=!$('nightOn').checked
  }
  function render(s){
    const d=s.desk
    if(!d)return
    const available=d.available, running=!!d.p, quiet=!!d.quiet
    document.body.classList.toggle('darkScreen',quiet)
    window.voiceQuiet?.(quiet)
    $('quietBtn').setAttribute('aria-pressed',String(quiet))
    $('quietBtn').querySelector('span').textContent=quiet?'唤醒屏幕':'安静熄屏'
    $('timerActions').hidden=!running
    $('timerSetup').hidden=running
    $('timerSurface').classList.toggle('resting',d.p===2)
    $('timerSurface').classList.toggle('paused',!!d.pause)
    $('timerBar').style.setProperty('--progress',(running?100*(1-d.left/Math.max(1,d.full)):0)+'%')
    const label=d.p===1?'专注':d.p===2?'休息':'时钟'
    text('timerLabel',!running?'准备专注':label+(d.pause?'已暂停':'中'))
    if(running){
      text('timerLeft',duration(d.left))
      text('timerHint',d.pause?'继续后从这里接着走':d.p===2?'放松一下，看看远处':d.rest?'本轮结束后休息 '+duration(d.rest):'本轮结束后回到原画面')
      text('togglePause',d.pause?'继续':'暂停')
      $('skipWork').hidden=d.p!==1||!d.rest
    }else setup()
    if(previous?.available&&available&&!quiet){
      if(previous.p===1&&d.p===2)toast('休息时间到了，伸个懒腰吧')
      else if(previous.p&&previous.left<=2&&!d.p)toast('本轮已结束')
      if(d.hits>previous.hits)toast('小球感受到了晃动')
    }
    previous=d
    text('focusTotal',d.done+' 轮　'+Math.floor(d.sec/60)+' 分钟')
    text('clockStatus',!s.connected?'连接设备后即可开始专注':!available?'正在读取表盘，请确认固件支持专注功能':quiet?'安静模式中，计时继续。点「唤醒屏幕」恢复。':'板上时间 '+hours(d.tod)+' · 断开蓝牙后继续运行，断电后本轮和统计清零。')
    $('clockFace').checked=!!d.clock
    if(!editing&&available){
      $('nightOn').checked=d.a>=0
      $('nightFrom').value=d.a<0?'23:00':duration(d.a)
      $('nightTo').value=d.b<0?'07:00':duration(d.b)
    }
    text('nightState',!available?'请先连接桌宠':d.a<0?'未安排':duration(d.a)+' 至 '+(d.a>d.b?'次日 ':'')+duration(d.b))
    $('motionRow').hidden=!available
    $('motionOn').checked=!!d.move
    text('motionInfo',!d.imu?'未检测到加速度计':!s.life?'请先打开「自然动作」':quiet?'安静时暂停感应':'加速度 '+(d.mg/1000).toFixed(2)+' g　已回应 '+d.hits+' 次')
    controls()
    if(!d.imu||!s.life)$('motionOn').disabled=true
    const paintingNow=[quiet,running,d.clock,d.p,d.left,d.pause,d.clock?d.tod:0,d.shake].join()
    if(painting!==paintingNow){painting=paintingNow;paintSoon()}
    if(quiet){
      text('curBig','安静模式')
      text('gazeText','屏幕已熄灭，语音和提醒暂停')
    }else if(!window.voiceMotion&&(running||d.clock)){
      text('curBig',label+(d.pause?'已暂停':running?'中':''))
      text('gazeText',running?'板载计时 · '+duration(d.left):'点「专注」可关闭时钟表盘')
    }
  }
  window.renderDesk=render
  async function send(action,options={},notice=''){
    if(waiting)return
    waiting=true
    controls()
    try{
      const data=await request('desk',{action,...options})
      if(action==='night')editing=false
      if(state){
        state.desk=data.desk
        window.renderDesk(state)
        paintSoon()
      }
      if(notice)toast(notice)
      return true
    }catch(e){toast(e.message)}
    finally{
      waiting=false
      controls()
      refresh()
    }
  }
  $('timerSetup').onsubmit=async e=>{
    e.preventDefault()
    const [work,rest]=values()
    if(await send('start',{seconds:work*60,rest:rest*60})){
      try{localStorage.setItem('deskDurations',JSON.stringify([work,rest]))}catch{}
    }
  }
  $('skipWork').onclick=()=>send('skip')
  $('togglePause').onclick=()=>send(state.desk.pause?'resume':'pause')
  $('stopFocus').onclick=()=>send('stop')
  $('syncTime').onclick=()=>send('sync',{},'已同步电脑时间')
  $('clockFace').onchange=e=>send('clock',{enabled:e.target.checked})
  $('quietBtn').onclick=()=>send('quiet',{enabled:!state.desk.quiet})
  $('motionOn').onchange=e=>send('move',{enabled:e.target.checked})
  $('nightForm').oninput=()=>{editing=true;controls()}
  $('nightForm').onsubmit=e=>{
    e.preventDefault()
    const enabled=$('nightOn').checked,start=minute($('nightFrom').value),end=minute($('nightTo').value)
    if(enabled&&start===end){toast('开始和结束时间要不同');return}
    send('night',{enabled,start,end},enabled?'安静时段已保存到板子':'定时安静已关闭')
  }
  $('miniBtn').onclick=async()=>{
    if(mini&&!mini.closed){mini.focus();return}
    if(window.documentPictureInPicture){
      try{
        mini=await documentPictureInPicture.requestWindow({width:280,height:342})
        const frame=mini.document.createElement('iframe')
        frame.title='笃小球小窗'
        frame.setAttribute('src',new URL('/static/mini.html',location.href).href)
        Object.assign(frame.style,{display:'block',width:'100vw',height:'100vh',border:0})
        mini.document.body.style.margin='0'
        mini.document.body.append(frame)
        return
      }catch{}
    }
    mini=window.open('/static/mini.html','deskpetMini','popup,width=290,height=365')
    if(!mini)toast('请允许本机控制台打开小窗')
    else toast('已打开独立小窗，当前浏览器没有启用置顶功能')
  }
  try{
    const [w,r]=JSON.parse(localStorage.getItem('deskDurations'))
    if(Number.isInteger(w)&&w>=1&&w<=99&&Number.isInteger(r)&&r>=0&&r<=60)choose(w,r)
  }catch{}
  if(state)render(state)
  else controls()
})()
