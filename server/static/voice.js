'use strict'
;(()=>{
  let config={}, history=[], turn=null, continuous=false, nextTimer, context, armed=false
  let silent=false
  const miniChannel=window.BroadcastChannel?new BroadcastChannel('deskpet-movement'):null
  function mirror(){
    const m=window.voiceMotion
    miniChannel?.postMessage(m?{...m,age:performance.now()-m.since}:null)
  }
  let commands=Promise.resolve(), levelPending=false, silenceCount=0
  const fields=['base','model','wake','prompt','stt','tts','voice']
  const feed=$('voiceFeed'), room=$('voiceRoom'), settings=$('voiceSettings')
  const status=msg=>text('talkState',msg)
  const warn=msg=>text('voiceError',msg)
  const abort=()=>new DOMException('已停止','AbortError')
  const alive=t=>{if(turn!==t||t.signal.aborted)throw abort()}
  function showSettings(show){
    settings.hidden=!show
    room.hidden=show
    text('editVoice',show?'返回对话':config.ready?'对话设置':'配置 API')
    $('editVoice').setAttribute('aria-expanded',String(show))
    warn('')
    if(!show)$('vkey').value=''
  }
  function intro(){
    feed.replaceChildren()
    const box=document.createElement('div')
    box.className='intro'
    box.innerHTML='<img src="/static/art/happy.png" alt=""><h3>今天想聊点什么？</h3><small></small>'
    box.lastChild.textContent=config.ready?'试试说「我想专注 25 分钟」。如有操作建议，点按钮才会执行。':'先填写服务商的 API 地址、模型名和密钥。'
    if(!config.ready){
      const setup=document.createElement('button')
      setup.textContent='配置 API'
      setup.onclick=()=>showSettings(true)
      box.append(setup)
    }
    feed.append(box)
  }
  function apply(c){
    config=c
    fields.forEach(k=>$('v'+k).value=c[k]||'')
    $('vkey').value=''
    $('vkey').placeholder=c.ready?'已配置 · 留空沿用':'在这里粘贴'
    $('vremember').checked=!!c.remember
    text('wakeHelp','连续唤醒时，请说「'+c.wake+'」再提问。'+(c.stt?'开启期间每段语音会先交给服务商转写。':'听写可能使用浏览器厂商的在线服务。')+'离开此页即停。')
    showSettings(false)
    status(c.ready?c.model:'尚未配置')
    intro()
    controls()
  }
  $('vspeed').oninput=e=>text('speedValue',e.target.value+'×')
  $('editVoice').onclick=()=>{stop();showSettings(settings.hidden)}
  settings.onsubmit=async e=>{
    e.preventDefault()
    const data=Object.fromEntries(fields.map(k=>[k,$('v'+k).value.trim()]))
    if(data.tts&&!data.voice){warn('请填写音色名');return}
    data.key=$('vkey').value.trim()
    data.remember=$('vremember').checked
    $('saveVoice').disabled=true
    try{
      const saved=await request('voice/settings',data)
      history=[]
      apply(saved)
      toast('配置已应用，发送一句话即可试用')
    }catch(e){warn(e.message)}
    finally{$('saveVoice').disabled=false}
  }
  $('forgetVoice').onclick=async()=>{
    try{
      const r=await fetch('/api/voice/settings',{method:'DELETE'})
      if(!r.ok)throw Error('无法清除配置，请检查后台')
      history=[]
      apply(await r.json())
      toast('配置和本页对话已清空')
    }catch(e){warn(e.message)}
  }
  function controls(){
    const active=!!turn||continuous
    $('micBtn').disabled=active||silent||!config.ready
    $('loopBtn').hidden=active
    $('loopBtn').disabled=silent||!config.ready
    $('stopTalk').hidden=!active
    $('sendQuestion').disabled=!config.ready
    $('readAloud').disabled=active||silent
    text('micText',continuous?'连续唤醒':'说一句')
  }
  function command(t,stage,extra={}){
    if(silent&&stage!=='off')return
    if(!state?.connected||state.paused||state.mode==='wifi')return
    if(stage==='level'&&levelPending)return
    if(stage==='level')levelPending=true
    commands=commands.then(async()=>{
      if(turn!==t&&stage!=='off')return
      const res=await request('voice/act',{stage,session:t.id,...extra})
      if(turn===t&&!res.delivered&&['listen','think','speak'].includes(stage))warn('桌宠动作未同步，请检查固件。对话可继续。')
    }).catch(()=>{}).finally(()=>{if(stage==='level')levelPending=false})
  }
  function stage(t,phase,mood='happy',caption=''){
    alive(t)
    const label=caption||{listen:'正在听',think:'思考中',speak:labels[mood]+' · 回应中'}[phase]
    window.voiceMotion={stage:phase,mood,level:0,label,since:performance.now()}
    mirror()
    text('curBig',label)
    status(phase==='listen'&&continuous?(armed?'请继续说':'等待「'+config.wake+'」'):label)
    command(t,phase,{mood})
    paintSoon()
  }
  function begin(){
    for(const key of ['talk','thought0','thought1','thought2'])img(key)
    const controller=new AbortController()
    const t=turn={id:crypto.randomUUID(),controller,signal:controller.signal,mood:'happy'}
    t.keep=setInterval(()=>command(t,'keep'),4000)
    warn('')
    controls()
    return t
  }
  function finish(t,again=true){
    if(turn!==t)return
    turn=null
    clearInterval(t.keep)
    if(t.trick){
      clearTimeout(t.advance)
      t.trick.setAttribute('aria-pressed','false')
      t.trick.textContent=t.trick.dataset.label
    }
    t.controller.abort()
    command(t,'off')
    window.voiceMotion=null
    mirror()
    if(state)render(state)
    paintSoon()
    controls()
    status(config.ready?config.model:'尚未配置')
    if(continuous&&again)nextTimer=setTimeout(()=>listen(),520)
  }
  function stop(){
    continuous=armed=false
    clearTimeout(nextTimer)
    if(turn)finish(turn,false)
    controls()
  }
  window.voiceQuiet=on=>{
    if(on===silent)return
    silent=on
    if(on)stop()
    controls()
    status(on?'安静中 · 仅文字对话':config.ready?config.model:'尚未配置')
  }
  window.endTalk=stop
  $('stopTalk').onclick=stop
  $('clearTalk').onclick=()=>{stop();warn('');history=[];intro()}
  document.addEventListener('visibilitychange',()=>{if(document.hidden)stop()})
  addEventListener('pagehide',stop)
  function fail(t,e){
    if(turn!==t)return
    stop()
    warn(e.name==='TimeoutError'?'请求超时，请稍后重试':e.message||'请检查网络和 API 设置')
  }
  // These short, silent routines share temporary poses with the round display.
  // They do not create chat messages or start an audio/network session.
  const tricks={
    hello:[
      ['listen','happy','听到你啦',1000],['speak','blink','眨眨眼',430],
      ['speak','happy','你好呀',1200],['speak','love','很高兴见到你',1600]],
    pat:[
      ['speak','surprised','咦？',720],['speak','blink','再摸一下',650],
      ['speak','love','好舒服',1900],['speak','happy','开心',1100]],
    tease:[
      ['listen','happy','嗯？',950],['think','neutral','让我猜猜',2200],
      ['speak','surprised','原来是这样',970],['speak','angry','哼！',800],
      ['speak','blink','开玩笑的',380],['speak','happy','逗你的',1400]],
    nap:[
      ['speak','blink','有点困',700],['speak','sleep','眯一会儿',3000],
      ['speak','stretch','伸个懒腰',1450],['speak','drink','喝口水',1500],
      ['speak','happy','精神啦',1200]]
  }
  function playTrick(button){
    const key=button.dataset.trick
    const cancel=turn?.trick===button
    stop()
    if(cancel||silent||state?.ota.running||state?.desk?.p===1)return
    const t=begin()
    t.trick=button
    button.setAttribute('aria-pressed','true')
    button.textContent='停止'
    let i=0
    function next(){
      if(turn!==t)return
      if(i===tricks[key].length){finish(t);return}
      const [phase,mood,label,ms]=tricks[key][i++]
      stage(t,phase,mood,label)
      t.advance=setTimeout(next,ms)
    }
    next()
  }
  const trickButtons=[...document.querySelectorAll('#tricks button')]
  for(const b of trickButtons){
    b.dataset.label=b.textContent
    b.setAttribute('aria-pressed','false')
    b.onclick=()=>playTrick(b)
  }
  window.endTrick=()=>{if(turn?.trick)stop()}
  window.updateTricks=s=>{
    const disabled=s.desk?.quiet||s.ota.running||s.desk?.p===1
    for(const b of trickButtons)b.disabled=!!disabled
    if(disabled)window.endTrick()
    else if(turn?.trick)text('gazeText',s.connected?'小动作 · 点「停止」恢复画面':'离线预览 · 点「停止」恢复画面')
  }
  if(state)window.updateTricks(state)
  function message(content,mine=false){
    feed.querySelector('.intro')?.remove()
    const line=document.createElement('div')
    if(mine)line.className='mine'
    line.textContent=content
    feed.append(line)
    while(feed.children.length>40)feed.firstChild.remove()
    feed.scrollTop=feed.scrollHeight
    return line
  }
  function unlock(){
    if(!config.tts&&!config.stt)return
    context??=new AudioContext()
    context.resume().catch(()=>{})
  }
  function animate(t,analyser){
    const buf=analyser&&new Uint8Array(analyser.fftSize)
    const sample=()=>{
      if(turn!==t)return
      let level
      if(analyser){
        analyser.getByteTimeDomainData(buf)
        level=Math.min(1,Math.sqrt(buf.reduce((v,x)=>v+(x-128)**2,0)/buf.length)/21)
      }else{
        const time=performance.now()
        level=(.52+.42*Math.sin(time*.023))*(.68+.32*Math.sin(time*.011))
      }
      window.voiceMotion.level=level
      mirror()
      paintSoon()
      command(t,'level',{level:Math.round(level*100)})
    }
    sample()
    const timer=setInterval(sample,115)
    return ()=>{
      clearInterval(timer)
      if(turn===t){
        window.voiceMotion.level=0
        mirror()
        command(t,'level',{level:0})
        paintSoon()
      }
    }
  }
  async function post(t,path,body,mime='application/json'){
    const res=await fetch('/api/voice/'+path,{method:'POST',headers:{'Content-Type':mime},
      body:mime==='application/json'?JSON.stringify(body):body,
      signal:AbortSignal.any([t.signal,AbortSignal.timeout(90000)])})
    alive(t)
    if(!res.ok)throw Error((await res.json()).error||'请检查 API 设置')
    return res
  }
  function systemSpeech(t,words){
    return new Promise((resolve,reject)=>{
      if(!window.speechSynthesis){reject(Error('浏览器不支持朗读'));return}
      const say=new SpeechSynthesisUtterance(words)
      say.lang='zh-CN'
      say.rate=+$('vspeed').value
      let reset,done=false
      const end=err=>{
        if(done)return
        done=true
        clearTimeout(timer)
        t.signal.removeEventListener('abort',cancel)
        reset?.()
        if(err)reject(err)
        else resolve()
      }
      const cancel=()=>{end(abort());speechSynthesis.cancel()}
      const timer=setTimeout(()=>{end(Error('朗读超时'));speechSynthesis.cancel()},Math.max(12000,words.length*600))
      say.onstart=()=>{if(!done&&turn===t)reset=animate(t)}
      say.onend=()=>end()
      say.onerror=()=>end(Error('浏览器朗读失败，可在设置中填写语音合成模型'))
      t.signal.addEventListener('abort',cancel,{once:true})
      speechSynthesis.speak(say)
    })
  }
  async function cloudSpeech(t,words){
    const res=await post(t,'speak',{text:words})
    const buffer=await context.decodeAudioData(await res.arrayBuffer())
    alive(t)
    const source=context.createBufferSource(), analyser=context.createAnalyser()
    source.buffer=buffer
    source.playbackRate.value=+$('vspeed').value
    analyser.fftSize=512
    source.connect(analyser).connect(context.destination)
    const reset=animate(t,analyser)
    const cancel=()=>source.stop()
    try{
      await new Promise(resolve=>{
        source.onended=resolve
        t.signal.addEventListener('abort',cancel,{once:true})
        source.start()
      })
    }finally{
      t.signal.removeEventListener('abort',cancel)
      source.disconnect()
      analyser.disconnect()
      reset()
    }
  }
  async function speak(t,words){
    alive(t)
    if(window.voiceMotion?.stage!=='speak')stage(t,'speak',t.mood)
    if(config.tts)await cloudSpeech(t,words)
    else await systemSpeech(t,words)
  }
  function voiceQueue(t){
    let queue=Promise.resolve(), pending='', failed=false
    return (piece,flush=false)=>{
      pending+=piece
      while(pending){
        const end=pending.search(/[。！？!?\n]/)
        if(end<0&&!flush&&pending.length<110)break
        const len=end<0?Math.min(110,pending.length):Math.min(110,end+1)
        const words=pending.slice(0,len).trim()
        pending=pending.slice(len)
        if(!words)continue
        queue=queue.then(()=>{if(!failed)return speak(t,words)}).catch(e=>{
          failed=true
          if(turn===t)warn('已保留文字回复。'+e.message)
        })
      }
      return queue
    }
  }
  function moodFor(words){
    if(/累|困|晚安|睡/.test(words))return 'sleep'
    if(/伤心|难过|失落|哭|焦虑/.test(words))return 'sad'
    if(/喜欢|爱|谢谢|抱抱/.test(words))return 'love'
    if(/真的|居然|惊/.test(words))return 'surprised'
    if(/生气|愤怒/.test(words))return 'angry'
    if(/水|渴/.test(words))return 'drink'
    return 'happy'
  }
  function addSuggestion(line,hint){
    const {kind,work,rest,level}=hint
    const inRange=(n,lo,hi)=>Number.isInteger(n)&&n>=lo&&n<=hi
    let label, api='desk', data={}
    if(kind==='focus'&&inRange(work,1,99)&&inRange(rest,0,60)){
      label='开始专注 '+work+' 分钟'+(rest?' · 休息 '+rest+' 分钟':'')
      data={action:'start',seconds:work*60,rest:rest*60}
    }else if(kind==='bright'&&inRange(level,5,100)){
      label='亮度调至 '+level+'%'
      api='brightness/'+level
    }else if(kind==='pause'||kind==='resume'){
      label=kind==='pause'?'暂停计时':'继续计时'
      data={action:kind}
    }else if(kind==='clock'||kind==='face'){
      label=kind==='clock'?'开启时钟表盘':'关闭时钟表盘'
      data={action:'clock',enabled:kind==='clock'}
    }else if(kind==='quiet'){
      label='安静熄屏'
      data={action:'quiet',enabled:true}
    }else return
    const button=document.createElement('button')
    button.className='suggestion'
    button.type='button'
    button.textContent=label
    button.onclick=async()=>{
      if(!state?.connected)return toast('请先连接桌宠')
      if(state.ota?.running)return toast('升级期间暂时不能操作')
      if(api==='desk'&&!state.desk?.available)return toast('请检查连接和固件版本')
      if((kind==='pause'||kind==='resume')&&(!state.desk?.p||!!state.desk.pause===(kind==='pause')))
        return toast('当前计时状态已改变')
      stop()
      button.disabled=true
      const result=await action(api,data)
      if(!result){button.disabled=false;return}
      button.textContent='已确认 · '+label
      button.classList.add('applied')
    }
    line.append(button)
  }
  async function ask(t,words){
    feed.querySelectorAll('button.suggestion:not(.applied)').forEach(b=>b.remove())
    const question={role:'user',content:words}
    message(words,true)
    stage(t,'think','neutral')
    t.mood=moodFor(words)
    const res=await post(t,'chat',{messages:[...history.slice(-12),question]})
    const reader=res.body.pipeThrough(new TextDecoderStream()).getReader()
    const enqueue=voiceQueue(t), read=!silent&&$('readAloud').checked
    let raw='',full='',line,complete=false,hint=null
    while(true){
      const {done,value}=await reader.read()
      alive(t)
      if(done)break
      raw+=value
      const packets=raw.split('\n')
      raw=packets.pop()
      for(const part of packets){
        const item=JSON.parse(part)
        if(item.error)throw Error(item.error)
        if(item.done)complete=true
        if(item.suggestion)hint=item.suggestion
        if(names.includes(item.mood))t.mood=item.mood
        if(!item.text)continue
        if(!line)line=message('')
        full+=item.text
        line.textContent=full
        feed.scrollTop=feed.scrollHeight
        if(read)enqueue(item.text)
        else if(window.voiceMotion?.stage!=='speak')stage(t,'speak',t.mood)
      }
    }
    if(!complete||!full)throw Error('连接中断，请重新提问')
    history=[...history.slice(-10),question,{role:'assistant',content:full}]
    const replay=document.createElement('button')
    replay.textContent='重播'
    replay.className='text replay'
    const mood=t.mood
    replay.onclick=async()=>{
      if(silent){warn("安静模式中，唤醒屏幕后可重播");return}
      stop()
      const repeat=begin()
      repeat.mood=mood
      try{unlock();await voiceQueue(repeat)(full,true);finish(repeat)}
      catch(e){fail(repeat,e)}
    }
    if(hint)addSuggestion(line,hint)
    line.append(replay)
    feed.scrollTop=feed.scrollHeight
    if(read)await enqueue('',true)
    else await new Promise(resolve=>setTimeout(resolve,1300))
    finish(t)
  }
  $('askForm').onsubmit=e=>{
    e.preventDefault()
    const words=$('question').value.trim()
    if(!config.ready){showSettings(true);return}
    if(!words)return
    stop()
    $('question').value=''
    const t=begin()
    try{unlock();ask(t,words).catch(e=>fail(t,e))}
    catch(e){fail(t,e)}
  }
  function browserListen(t){
    return new Promise((resolve,reject)=>{
      const Recognition=window.SpeechRecognition||window.webkitSpeechRecognition
      if(!Recognition){reject(Error('此浏览器不支持听写，可设置转写模型或改用文字'));return}
      const rec=new Recognition()
      rec.lang='zh-CN'
      rec.interimResults=true
      let settled=false
      const done=(words,err)=>{
        if(settled)return
        settled=true
        clearTimeout(timer)
        t.signal.removeEventListener('abort',cancel)
        rec.abort()
        if(err)reject(err)
        else resolve(words)
      }
      const cancel=()=>done('',abort())
      const timer=setTimeout(()=>done(''),30000)
      t.signal.addEventListener('abort',cancel,{once:true})
      rec.onresult=e=>{
        const result=e.results[e.resultIndex]
        const words=result[0].transcript.trim()
        if(result.isFinal)done(words)
        else if(turn===t&&!continuous)status(words)
      }
      rec.onerror=e=>e.error==='no-speech'?done(''):done('',Error(
        e.error==='not-allowed'?'麦克风未授权，可在浏览器设置中允许或打字提问':
          '浏览器听写不可用，请检查网络、麦克风或配置语音转文字模型'))
      rec.onend=()=>done('')
      try{rec.start()}catch(e){done('',e)}
    })
  }
  async function recorded(t){
    const input=await navigator.mediaDevices.getUserMedia({audio:{echoCancellation:true,noiseSuppression:true}})
    let streamNode,monitor
    try{
      alive(t)
      const type=['audio/webm','audio/mp4','audio/ogg'].find(s=>MediaRecorder.isTypeSupported(s))
      if(!type)throw Error('浏览器不支持所需录音格式')
      const rec=new MediaRecorder(input,{mimeType:type}), parts=[]
      streamNode=context.createMediaStreamSource(input)
      monitor=context.createAnalyser()
      streamNode.connect(monitor)
      monitor.fftSize=1024
      const samples=new Float32Array(monitor.fftSize)
      let last=0,loud=0,heard=false
      const start=performance.now()
      await new Promise((resolve,reject)=>{
        const end=()=>{if(rec.state==='recording')rec.stop()}
        const timer=setInterval(()=>{
          monitor.getFloatTimeDomainData(samples)
          const rms=Math.sqrt(samples.reduce((a,x)=>a+x*x,0)/samples.length)
          const now=performance.now()
          loud=rms>.019?loud+1:0
          if(loud>=2){last=now;heard=true}
          if((heard&&now-last>1050)||now-start>(heard?25000:9500))end()
        },55)
        const cleanup=()=>{clearInterval(timer);t.signal.removeEventListener('abort',end)}
        rec.ondataavailable=e=>parts.push(e.data)
        rec.onstop=()=>{cleanup();resolve()}
        rec.onerror=()=>{cleanup();reject(Error('录音中断'))}
        t.signal.addEventListener('abort',end,{once:true})
        try{rec.start()}catch(e){cleanup();reject(e)}
      })
      alive(t)
      if(!heard)return ''
      return new Blob(parts,{type})
    }finally{
      input.getTracks().forEach(track=>track.stop())
      streamNode?.disconnect()
      monitor?.disconnect()
    }
  }
  async function listen(){
    if(turn||tab!=='talk'||document.hidden)return
    const t=begin()
    try{
      unlock()
      stage(t,'listen')
      let words=''
      if(config.stt){
        const recording=await recorded(t)
        if(recording){
          status('正在转写…')
          const res=await post(t,'transcribe',recording,recording.type)
          words=(await res.json()).text.trim()
        }
      }else words=await browserListen(t)
      alive(t)
      if(!words){
        armed=false
        if(!continuous||++silenceCount>=8){
          stop()
          status('没有听到声音，已停止')
        }else finish(t)
        return
      }
      silenceCount=0
      if(continuous){
        const clean=words.replace(/^[\s，,。！!？?]+/u,'')
        const aliases=config.wake==='笃小球'?['笃小球','杜小球','读小球','小球']:[config.wake]
        const wake=aliases.find(w=>clean.toLowerCase().startsWith(w.toLowerCase()))
        if(!wake&&!armed){finish(t);return}
        words=clean.slice(wake?.length||0).replace(/^[\s，,。！!？?、：:]+/u,'')
        armed=!words
        if(armed){finish(t);status('听到啦，请继续说');return}
      }
      await ask(t,words)
    }catch(e){fail(t,e)}
  }
  $('micBtn').onclick=()=>{continuous=false;listen()}
  $('loopBtn').onclick=()=>{continuous=true;armed=false;silenceCount=0;listen()}
  controls()
  request('voice/settings').then(apply).catch(e=>{intro();warn(e.message)})
})()
