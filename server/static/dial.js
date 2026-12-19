'use strict'
// Keep the dial in the same 480-pixel coordinate system as the physical display.
function paintDial(d){
  if(!d || (!d.p&&(!d.clock||d.tod<0)))return false
  const sheet=img('dial'), clock=!d.p, rest=d.p===2
  const seconds=clock?d.tod:d.left
  const amount=clock?seconds%60/60:Math.max(0,Math.min(1,seconds/Math.max(1,d.full)))
  const accent=d.pause?'#ffdf9c':rest?'#74dfcf':'#b5a6ff'
  ctx.save()
  ctx.lineCap=ctx.lineJoin='round'
  const dot=(x,y,r,color)=>{
    ctx.beginPath();ctx.fillStyle=color;ctx.arc(x,y,r,0,Math.PI*2);ctx.fill()
  }
  const line=(x,y,u,v,w,color)=>{
    ctx.strokeStyle=color;ctx.lineWidth=w;ctx.beginPath();ctx.moveTo(x,y);ctx.lineTo(u,v);ctx.stroke()
  }
  const ring=(pct,color)=>{
    ctx.beginPath();ctx.strokeStyle=color;ctx.lineWidth=9
    ctx.arc(240,240,216,-Math.PI/2,Math.PI*2*pct-Math.PI/2)
    ctx.stroke()
  }
  ring(1,'#20243b')
  ring(amount,accent)
  dot(240+216*Math.sin(2*Math.PI*amount),240-216*Math.cos(2*Math.PI*amount),8.5,accent)
  for(let i=0;i<12;i++){
    const a=i*Math.PI/6
    dot(240+196*Math.sin(a),240+196*Math.cos(a),2.8,'#787a86')
    if(clock)dot(240+24*Math.sin(a),352+24*Math.cos(a),2.7,accent)
  }
  for(const sign of [-1,1]){
    const cx=240+48*sign,cheek=240+71*sign
    if(rest||d.pause){
      line(cx-11,124,cx,128,9,'white')
      line(cx,128,cx+11,124,9,'white')
    }else line(cx,108,cx,129,15,'white')
    line(cheek-5,146,cheek+5,146,7,'#ff73ac')
  }
  ctx.beginPath();ctx.strokeStyle='white';ctx.lineWidth=7
  ctx.moveTo(221,147);ctx.quadraticCurveTo(240,165,259,147);ctx.stroke()
  const a=clock?Math.floor(seconds/3600):Math.floor(seconds/60)
  const b=clock?Math.floor(seconds/60)%60:seconds%60
  const digits=[Math.floor(a/10),a%10,Math.floor(b/10),b%10]
  if(sheet.naturalWidth)digits.forEach((n,i)=>ctx.drawImage(sheet,n*64,0,64,96,[83,152,264,333][i],200,64,96))
  dot(240,232,6.5,accent)
  dot(240,264,6.5,accent)
  const icon=d.pause?'M230 338V366M250 338V366':clock?'M240 339V352L250 358':rest?
    'M215 345H255L250 369H220ZM255 349H266V360H253M228 329L226 336M242 329L240 336':
    'M240 340L214 334V363L240 369L266 363V334ZM240 340V369'
  ctx.strokeStyle=accent;ctx.lineWidth=d.pause?11:5.5
  ctx.stroke(new Path2D(icon))
  ctx.restore()
  return true
}
