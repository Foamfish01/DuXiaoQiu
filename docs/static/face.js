'use strict'
const reduced=matchMedia('(prefers-reduced-motion: reduce)')
const art={}, ctx=document.getElementById('screen').getContext('2d',{alpha:false})
const color='#080c18'
let drawHandle=0, frameTime=0, blinkAt=performance.now()+4200, current=[0,0], lastExpr=''
function paintSoon(){if(!drawHandle&&!document.hidden)drawHandle=requestAnimationFrame(draw)}
function img(key){
  if(!art[key]){
    const image=art[key]=new Image()
    image.onload=paintSoon
    image.src='./static/art/'+key+'.png'
  }
  return art[key]
}
function place(key,x,y,flip=false,ratio=1){
  const im=img(key)
  if(!im.naturalWidth)return
  ctx.save()
  ctx.translate(Math.round(x),Math.round(y))
  ctx.scale(flip?-1:1,ratio)
  ctx.drawImage(im,-im.naturalWidth/2,-im.naturalHeight/2)
  ctx.restore()
}
let idleBlink
function draw(t){
  drawHandle=0
  const s=state||{},motion=window.voiceMotion
  const name=motion?motion.mood:s.desk?.shake?'surprised':(s.expr||'happy'),eyes=!!s.eyes_only&&!motion
  const delta=Math.min(80,t-frameTime)
  frameTime=t
  ctx.fillStyle=color
  ctx.fillRect(0,0,480,480)
  clearTimeout(idleBlink)
  if(s.desk?.quiet)return
  if(!motion&&window.paintDial?.(s.desk))return
  if(name==='fish'){
    if(!img('reef').naturalWidth){place('fish',240,240);return}
    place('reef',240,240)
    const time=reduced.matches?0:t*.001
    const fish=[[158,140,30],[330,208,-26],[210,263,38],[365,312,-24],[126,335,32],[45,195,49],[85,211,46],[102,184,44],[320,285,-47]]
    fish.forEach(([x,y,v],i)=>{
      const phase=time*(i<5?6.4:10)+i
      const dx=((x+68+v*time)%1232+1232)%1232
      place('fin'+Math.min(5,i)+'_'+(1+Math.round(Math.sin(phase))),548-Math.abs(616-dx),
        y+Math.sin(phase*.27)*(i<5?13:6),(v<0)!==(dx>616))
    })
    if(!reduced.matches) idleBlink=setTimeout(paintSoon,30)
    return
  }
  const id=Math.max(0,names.indexOf(name))
  const circle=s.gaze?.circle&&!reduced.matches
  const target=circle?[70*Math.sin(t/1400),45*Math.cos(t/1750)]:point
  const ease=reduced.matches?1:1-Math.exp(-delta*.019)
  current=current.map((v,k)=>Math.abs(v-target[k])<.6?target[k]:v+(target[k]-v)*ease)
  let x=current[0]*(eyes?.85:.58),y=current[1]*(eyes?1.46:.4),tilt=0,ratio=1
  const time=reduced.matches?0:Math.max(0,t-(motion?.since||0))*.001
  if(motion?.stage==='listen'){
    x=5*Math.sin(time*2.2);y=-7+4*Math.sin(time*3.3);tilt=7;ratio+=.056*Math.cos(time*2.5)
  }else if(motion?.stage==='think'){
    x=26*Math.sin(time*2.35);y=-22+4*Math.cos(time*4)
  }else if(motion){
    x=8*Math.sin(time*2.1);y=4*Math.sin(time*5.2)+6*motion.level
    tilt=id===1?-5:id===4?4:0
  }
  const lively=s.life!==false&&!reduced.matches&&!motion&&!circle&&!eyes&&[0,4,6].includes(id)
  if(lively){
    if(t>=blinkAt+1000)blinkAt=t+2600+Math.random()*2800
    const dt=t-blinkAt
    if(dt>=0&&dt<=200)ratio=.12+.88*Math.abs(dt-100)/100
    if(dt>200&&dt<1000&&target.every(v=>!v)){
      const look=Math.sin((dt-200)*Math.PI/800)
      x+=Math.floor(blinkAt)%2?look*12:-look*12;y-=look*5
    }
    if(dt<0)idleBlink=setTimeout(paintSoon,-dt)
  }
  const ey=(eyes?236:172)+y
  const limit=Math.sqrt(Math.max(1,173**2-(ey-240)**2))
  const span=Math.min(eyes?92:104,Math.max(69,limit-Math.abs(x)))
  x=Math.sign(x)*Math.min(Math.abs(x),Math.max(0,limit-span))
  place('eye'+id,240-span+x,ey-tilt,false,ratio)
  place('eye'+id,240+span+x,ey+tilt,true,ratio)
  if(!eyes){
    const cy=278+Math.max(0,y*.75)
    if(![1,5,6].includes(id)){place('cheek',76,cy);place('cheek',404,cy)}
    if(motion?.stage==='think')place('thought'+(Math.floor(time/.29)%3),240,313)
    else if(motion?.stage==='speak'&&motion.level>.08)place('talk',240+x/2,320+y/2,false,(34+70*motion.level)/104)
    else place('mouth'+id,240+x/2,322+y/2)
  }
  if(circle||(!reduced.matches&&motion)||(lively&&t>=blinkAt)||current.some((v,i)=>v!==target[i]))paintSoon()
}
