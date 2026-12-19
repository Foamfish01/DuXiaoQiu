'use strict'
;(()=>{
  const two=n=>String(n).padStart(2,'0')
  const demo=$('play').querySelector('.demoTimer')
  let demoTick,remaining=0,at=0,paused=false
  function endDemo(){
    clearInterval(demoTick)
    if(demo.hidden)return
    demo.hidden=true
    state.desk=null
    $('play').classList.remove('timing')
    paintSoon()
  }
  window.endDemoTimer=endDemo
  function timerTick(){
    const now=performance.now()
    if(!paused)remaining-=now-at
    at=now
    if(remaining<=0){
      endDemo()
      bubble('这一轮结束啦！',2300)
      return
    }
    const rest=remaining<=5000, seconds=Math.ceil((remaining-(rest?0:5000))/1000)
    if(state.desk?.left!==seconds||state.desk?.pause!==paused||state.desk?.p!==(rest?2:1)){
      state.desk={p:rest?2:1,left:seconds,full:rest?5:15,pause:paused}
      $('demoPause').textContent=paused?'继续':'暂停'
      $('demoTime').textContent=(rest?'休息':'专注')+' · 00:'+two(seconds)
      paintSoon()
    }
  }
  $('demoStart').onclick=()=>{
    closeChat()
    demo.hidden=false
    $('play').classList.add('timing')
    paused=false
    remaining=20000
    at=performance.now()
    bubble('体验版 · 专注 15 秒，休息 5 秒',2800)
    timerTick()
    demoTick=setInterval(timerTick,180)
  }
  $('demoPause').onclick=()=>{timerTick();paused=!paused;timerTick()}
  $('demoStop').onclick=()=>{bubble('');endDemo()}

  const scenes=[
    ['你好，我是笃小球。','一只悬浮在桌面的圆屏桌宠。电脑和手机都能通过蓝牙与我打招呼。',6200],
    ['看向你指的方向。','在圆屏上轻轻拖动，我的目光就会跟过去。实物还可以跟随鼠标和人脸。',6400],
    ['一句话，三种神态。','你说「我今天拿奖了！」，我会听一听，想一想，再把开心写在脸上。',8600],
    ['一起专注一会儿。','把这一轮交给小球。即使断开蓝牙，板子上的计时也会继续。',7200],
    ['别忘了休息。','专注结束，提醒你站起身，伸个懒腰，再喝口水。',6400],
    ['小小一只，开源可玩。','扫一扫二维码，试试我的十种表情。网站是模拟体验，无需硬件或 API。',6800]
  ]
  const stage=document.querySelector('.tourCopy'),bar=document.querySelector('.tourBar')
  let active=false,index=0,elapsed=0,running=false,frame,last,previousKey='',prior={},autoResume=false
  const buttons=scenes.map(([title],i)=>{
    const b=document.createElement('button')
    b.title=title;b.setAttribute('aria-label',title)
    b.onclick=()=>select(i)
    $('steps').append(b)
    return b
  })
  function select(n){
    elapsed=0;index=(n+scenes.length)%scenes.length;last=performance.now();previousKey=''
    $('chapter').textContent='模拟演示   /   '+two(index+1)+' — '+two(scenes.length)
    $('sceneTitle').textContent=scenes[index][0]
    $('sceneText').textContent=scenes[index][1]
    buttons.forEach((b,i)=>b.setAttribute('aria-pressed',String(index===i)))
    point=[0,0]
    state.desk=null
    state.life=false
    window.voiceMotion=null
    drawStep()
  }
  function drawStep(){
    const ms=elapsed
    let mood='happy',say='',phase='',desk
    if(index===0){
      mood=ms<1550?'neutral':'happy'
      say=ms<1550?'正在寻找小球…':'模拟连接成功'
    }else if(index===1){
      point=[Math.round(88*Math.sin(ms*.00175)),Math.round(61*Math.sin(ms*.0025))]
      say='眼神跟随'
    }else if(index===2){
      if(ms<2100){phase='listen';say='在听呢…'}
      else if(ms<4500){phase='think';mood='neutral';say='让我想想…'}
      else{mood='love';phase=ms<7750?'speak':'';say='好棒！送你一颗小红心。'}
    }else if(index===3){
      const s=Math.max(1,Math.ceil(25*60*(1-ms/scenes[index][2])))
      desk={p:1,left:s,full:1500}
      say='25 分钟 · 加速演示'
    }else if(index===4){
      mood=ms<3400?'stretch':'drink'
      say=ms<3400?'伸个懒腰':'喝水时间到'
    }else{
      mood=['surprised','blink','happy','love'][Math.min(3,Math.floor(ms/1700))]
      say='轮到你来试试啦'
    }
    const key=[index,mood,phase,say,desk?.left].join('|')
    if(previousKey!==key){
      previousKey=key
      if($('bubble').textContent!==say)bubble(say)
      state.expr=mood
      state.desk=desk
      if(phase)motion(phase,mood)
      else window.voiceMotion=null
      paintSoon()
    }
    if(phase==='speak'&&window.voiceMotion){
      window.voiceMotion.level=.45+.4*Math.sin(ms*.019)
      paintSoon()
    }
    if(index===1)paintSoon()
  }
  function cycle(now){
    if(!active||!running)return
    elapsed+=Math.max(0,Math.min(300,now-last))
    last=now
    if(elapsed>=scenes[index][2])select(index+1)
    else drawStep()
    frame=requestAnimationFrame(cycle)
  }
  function toggle(on){
    cancelAnimationFrame(frame)
    running=on
    $('pauseScene').textContent=on?'暂停':'继续'
    last=performance.now()
    if(on)frame=requestAnimationFrame(cycle)
  }
  function openShow(){
    if(active)return
    closeChat();clearTimeout(resetGaze)
    prior={expr:state.expr,page,life:state.life}
    active=true
    stage.hidden=bar.hidden=false
    document.body.classList.add('exhibiting')
    window.scrollTo({top:0,behavior:'instant'})
    select(0)
    toggle(true)
    $('pauseScene').focus({preventScroll:true})
  }
  function exit(){
    if(!active)return
    active=false
    toggle(false)
    stage.hidden=bar.hidden=true
    document.body.classList.remove('exhibiting')
    reset()
    point=[0,0]
    state.desk=null
    state.expr=prior.expr
    state.life=prior.life
    page=prior.page;dock()
    if(document.fullscreenElement)document.exitFullscreen().catch(()=>{})
    if(new URLSearchParams(location.search).get('show')==='1')history.replaceState(null,'',location.pathname)
    $('playShow').focus({preventScroll:true})
  }
  $('playShow').onclick=openShow
  $('exitShow').onclick=exit
  $('prevScene').onclick=()=>select(index-1)
  $('nextScene').onclick=()=>select(index+1)
  $('pauseScene').onclick=()=>toggle(!running)
  $('fullShow').hidden=!document.fullscreenEnabled
  $('fullShow').onclick=async()=>{
    try{
      if(document.fullscreenElement)await document.exitFullscreen()
      else await document.documentElement.requestFullscreen()
    }catch{$('fullShow').hidden=true}
  }
  document.addEventListener('fullscreenchange',()=>{$('fullShow').textContent=document.fullscreenElement?'还原':'全屏'})
  document.addEventListener('keydown',e=>{
    if(!active)return
    if(e.key==='Escape')exit()
    if(e.key==='ArrowRight'||e.key==='ArrowLeft'){e.preventDefault();select(index+(e.key==='ArrowRight'?1:-1))}
  })
  document.addEventListener('visibilitychange',()=>{
    if(!active)return
    if(document.hidden){autoResume=running;toggle(false)}
    else if(autoResume){autoResume=false;toggle(true)}
  })
  if(new URLSearchParams(location.search).get('show')==='1')openShow()
})()
