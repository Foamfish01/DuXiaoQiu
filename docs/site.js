'use strict'
const $=id=>document.getElementById(id)
const names=['happy','sad','angry','surprised','love','sleep','neutral','blink','stretch','drink']
const titles=['开心','难过','生气','惊讶','喜欢','睡觉','待机','眨眼','伸懒腰','喝水']
const state={expr:'happy',life:true}, screenEl=$('screen'), pair=$('pair')
let point=[0,0], page=0, linked=false, timer, greeting, pairing=false, afterPair, resetGaze
const samples=[
  ['love','太棒了，给你一颗小红心！'],
  ['stretch','一起伸个懒腰，放松一下吧。'],
  ['drink','咕嘟咕嘟，干杯！']
]
const groups=[[0,4,3,7,5],[1,2,6,8,9]]
function bubble(words,duration=0){
  clearTimeout(greeting)
  $('bubble').hidden=!words
  $('bubble').textContent=words
  if(duration)greeting=setTimeout(()=>bubble(''),duration)
}
function reset(){
  clearTimeout(timer)
  window.voiceMotion=null
  bubble('')
  $('caption').textContent='预设对话演示，不调用真实 API。'
  paintSoon()
}
function motion(stage,mood){
  window.voiceMotion={stage,mood,since:performance.now(),level:0}
  paintSoon()
}
function choose(i){
  window.endDemoTimer?.()
  reset()
  state.expr=names[i]
  page=groups.findIndex(g=>g.includes(i))
  point=[0,0]
  dock()
  paintSoon()
  $('hint').textContent=titles[i]+' · 拖动小球，改变视线'
}
function faceButton(i,large){
  const button=document.createElement('button'), pic=new Image()
  pic.src='static/art/'+names[i]+'.png'
  pic.alt=''
  button.title=titles[i]
  button.setAttribute('aria-label',titles[i])
  button.append(pic)
  if(large)button.append(titles[i])
  else button.setAttribute('aria-pressed',String(names[i]===state.expr))
  button.onclick=()=>{
    choose(i)
    if(large)$('play').scrollIntoView({block:'center'})
    else $('faces').querySelector('[aria-pressed=true]').focus({preventScroll:true})
  }
  return button
}
function dock(){
  $('faces').replaceChildren(...groups[page].map(i=>faceButton(i,false)))
}
$('nextSet').onclick=()=>{page=1-page;dock()}
names.forEach((_,i)=>$('gallery').append(faceButton(i,true)))
dock()
function gaze(x,y){
  if(window.voiceMotion||state.desk||document.body.classList.contains('exhibiting'))return
  clearTimeout(resetGaze)
  point=[x,y].map(v=>Math.min(100,Math.max(-100,v)))
  paintSoon()
}
function move(e){
  const r=screenEl.getBoundingClientRect()
  gaze(((e.clientX-r.left)/r.width-.5)*200,((e.clientY-r.top)/r.height-.5)*200)
}
screenEl.onpointerdown=e=>{
  if(state.desk||document.body.classList.contains('exhibiting'))return
  if(window.voiceMotion)reset()
  screenEl.setPointerCapture(e.pointerId)
  move(e)
}
screenEl.onpointermove=e=>{if(screenEl.hasPointerCapture(e.pointerId)||e.pointerType==='mouse')move(e)}
screenEl.onpointerleave=screenEl.onlostpointercapture=()=>{resetGaze=setTimeout(()=>gaze(0,0),900)}
screenEl.onkeydown=e=>{
  const arrow={ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,-1],ArrowDown:[0,1],Home:[0,0]}[e.key]
  if(!arrow)return
  e.preventDefault()
  gaze(...(e.key==='Home'?arrow:arrow.map((d,i)=>point[i]+d*30)))
}
function closeChat(){
  window.endDemoTimer?.()
  reset()
  $('dialogue').hidden=true
  $('play').classList.remove('chatting')
}
function demo(){
  closeChat()
  $('dialogue').hidden=false
  $('play').classList.add('chatting')
  if(innerWidth<=760)requestAnimationFrame(()=>{
    const top=document.querySelector('.scene').getBoundingClientRect().top-58
    const bottom=$('dialogue').getBoundingClientRect().bottom-innerHeight+16
    if(top<0||bottom>0)window.scrollBy({top:Math.min(top,bottom>0?bottom:top),behavior:'instant'})
  })
  bubble('想和我说点什么？',2200)
}
function connect(next){
  window.endDemoTimer?.()
  pairing=false
  afterPair=next
  $('pairTitle').textContent='正在寻找模拟设备…'
  $('device').disabled=true
  $('device').lastElementChild.textContent='搜索中'
  pair.showModal()
  timer=setTimeout(()=>{
    $('pairTitle').textContent='发现一只笃小球'
    $('device').disabled=false
    $('device').lastElementChild.textContent='连接'
    $('device').focus()
  },850)
}
$('device').onclick=()=>{
  if(pairing)return
  pairing=true
  $('device').disabled=true
  $('device').lastElementChild.textContent='配对中…'
  $('pairTitle').textContent='正在模拟蓝牙握手…'
  timer=setTimeout(()=>{
    linked=true
    document.body.classList.add('connected')
    $('connect').lastElementChild.textContent='断开模拟'
    $('note').textContent='模拟已连接 · DeskPet · 未访问真实蓝牙'
    pair.close()
    choose(0)
    if(afterPair)afterPair()
    else bubble('连接成功，见到你啦！',2600)
  },920)
}
pair.oncancel=()=>clearTimeout(timer)
$('cancel').onclick=()=>{clearTimeout(timer);pair.close()}
$('connect').onclick=()=>{
  closeChat()
  if(!linked){connect();return}
  linked=false
  document.body.classList.remove('connected')
  $('connect').lastElementChild.textContent='模拟连接'
  $('note').textContent='模拟已断开。你仍然可以试用表情和视线。'
}
$('chatBtn').onclick=()=>{
  if(!$('dialogue').hidden){closeChat();return}
  if(linked)demo()
  else connect(demo)
}
$('endChat').onclick=closeChat
Array.from($('samples').children).forEach((button,i)=>{
  button.onclick=()=>{
    reset()
    const [mood,line]=samples[i]
    motion('listen','happy')
    bubble('在听呢…')
    $('caption').textContent='模拟提问 · '+button.textContent
    timer=setTimeout(()=>{
      motion('think','neutral')
      bubble('让我想想…')
      timer=setTimeout(()=>{
        motion('speak',mood)
        bubble(line)
        $('caption').textContent='模拟回答 · '+line
        const until=performance.now()+2800
        const tick=()=>{
          if(performance.now()<until){
            window.voiceMotion.level=.55+.42*Math.sin(performance.now()*.023)
            paintSoon()
            timer=setTimeout(tick,75)
          }else{
            choose(names.indexOf(mood))
            $('caption').textContent='模拟回答 · '+line
          }
        }
        tick()
      },1400)
    },950)
  }
})
document.addEventListener('visibilitychange',()=>{if(!document.hidden)paintSoon()})
paintSoon()
