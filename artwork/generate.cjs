// Node 18+, @resvg/resvg-js 2.6.2. 所有尺寸以 480 × 480 的实际面板为准。
const fs = require('node:fs'), path = require('node:path'), zlib = require('node:zlib')
const { Resvg } = require('@resvg/resvg-js')
const root = path.join(__dirname,'..')
const dir = path.join(root,'server','static','art')
fs.mkdirSync(dir,{recursive:true})
const defs = `<defs>
 <linearGradient id="ice" x2="0" y2="1"><stop stop-color="#ffffff"/><stop offset=".48" stop-color="#fdfcff"/><stop offset="1" stop-color="#e1defa"/></linearGradient>
 <linearGradient id="peach" x2="0" y2="1"><stop stop-color="#ffdee0"/><stop offset="1" stop-color="#ff718f"/></linearGradient>
 <linearGradient id="water" x1=".3" y1="0" x2=".6" y2="1"><stop stop-color="#79ede4"/><stop offset=".22" stop-color="#1da8c3"/><stop offset=".64" stop-color="#135393"/><stop offset="1" stop-color="#10214d"/></linearGradient>
 <radialGradient id="light"><stop stop-color="#e2ffef" stop-opacity=".85"/><stop offset="1" stop-color="#8ff6fc" stop-opacity="0"/></radialGradient>
 <radialGradient id="rose"><stop stop-color="#ff8295" stop-opacity=".52"/><stop offset="1" stop-color="#f45679" stop-opacity="0"/></radialGradient>
 <filter id="halo" x="-80%" y="-80%" width="260%" height="260%"><feGaussianBlur stdDeviation="6"/></filter>
</defs>`
const svg = (w,h,content)=>`<svg xmlns="http://www.w3.org/2000/svg" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}">${defs}${content}</svg>`
const render=(w,h,content)=>new Resvg(svg(w,h,content)).render()
const save=(name,image)=>fs.writeFileSync(path.join(dir,name+'.png'),image.asPng())
const star=(x,y,r,c='#fff')=>`<path transform="translate(${x} ${y}) scale(${r/10})" fill="${c}" d="M0 -10 Q1 -1 10 0 Q1 1 0 10 Q-1 1 -10 0 Q-1 -1 0 -10"/>`
const stroke=(d,width,c='url(#ice)')=>`<path d="${d}" fill="none" stroke="${c}" stroke-width="${width}" stroke-linecap="round" stroke-linejoin="round"/>`
const circle=(x,y,r,c='#fff')=>`<circle cx="${x}" cy="${y}" r="${r}" fill="${c}"/>`
const glow=s=>`<g filter="url(#halo)" opacity=".23">${s}</g>${s}`
const layers=[], pieces=[]
let bytes=0
// 将透明度、RGB565 分开存放，减少解压开销。整张背景无需透明度。
function layer(name,w,h,s,alpha=true) {
 const image=render(w,h,s)
 save(name,image)
 const px=image.pixels, n=w*h, data=Buffer.alloc(n*(alpha?3:2))
 for(let i=0;i<n;i++) {
   const j=i*4,a=px[j+3]
   // resvg 的原始像素已预乘透明度
   const channel=k=>a?Math.min(255, Math.round(px[j+k]*255/a)):0
   data.writeUInt16LE((channel(0)>>3)<<11 | (channel(1)>>2)<<5 | channel(2)>>3,i*2)
   if(alpha)data[n*2+i]=a
 }
 layers.push({name,w,h,s,offset:bytes})
 pieces.push(data)
 bytes+=data.length
}
const heart='M62 106 C50 96 14 75 14 49 C14 20 46 11 62 34 C78 11 110 20 110 49 C110 75 74 96 62 106Z'
const open=(w,h,color='ice')=>`<rect x="${62-w/2}" y="${68-h/2}" rx="${w/2}" width="${w}" height="${h}" fill="url(#${color})"/>`
const eyes=[
 open(57,99),
 open(55,81)+stroke('M31 38 Q63 34 83 16',10,'#080c18')+'<path fill="#78cfff" d="M20 87 Q0 111 20 113 Q40 111 20 87"/>',
 '<path fill="url(#peach)" d="M24 35 Q24 26 34 31 L98 63 Q99 108 63 108 Q23 108 24 35Z"/>',
 open(76,100)+stroke('M32 15 Q53 5 70 9',7,'#c1f7ff'),
 `<path d="${heart}" fill="url(#peach)"/>`+star(38,41,11),
 stroke('M24 68 Q61 98 100 68',15),
 open(49,86),
 stroke('M25 78 Q61 30 99 78',16),
 stroke('M27 47 L91 68 L27 89',14),
 open(51,88)+star(101,22,8)
]
const mouths=[
 stroke('M38 38 Q94 111 150 38',19),
 stroke('M55 72 Q94 34 133 72',16),
 stroke('M54 56 Q94 55 134 56',16,'#ffafad'),
 '<ellipse cx="94" cy="56" rx="23" ry="29" stroke="url(#ice)" fill="none" stroke-width="14"/>',
 stroke('M32 41 Q51 91 94 58 Q137 91 156 41',15,'#ffc1cd'),
 circle(94,56,11,'#b6e4ff')+stroke('M134 40 L156 40 L134 62 L156 62',5,'#86caff'),
 stroke('M63 57 Q94 64 125 57',15),
 stroke('M48 43 Q94 97 140 43',17),
 '<ellipse cx="94" cy="54" rx="34" ry="42" fill="url(#ice)"/><ellipse cx="94" cy="55" rx="21" ry="28" fill="#1d3152"/>',
 stroke('M60 29 Q78 50 97 29 L117 57',10,'#bdfbff')+'<path d="M83 52H151L143 104H91Z" fill="#62caf6"/>'+stroke('M81 52H153',7,'#fff')+star(117,77,10)
]
const scale=(s,x,y=x)=>'<g transform="scale('+x+' '+y+')">'+s+'</g>'
eyes.forEach((s,i)=>layer('eye'+i,160,176,scale(glow(s),160/124,176/136)))
mouths.forEach((s,i)=>layer('mouth'+i,232,144,scale(glow(s),232/188,144/116)))
layer('cheek',108,68,scale('<ellipse cx="43" cy="27" rx="43" ry="27" fill="url(#rose)"/>'+[26,43,60].map(x=>stroke(`M${x-4} 33 l8 -12`,6,'#ff9baf')).join(''),108/86,68/54))
// 海底插画的所有随机数来自固定种子，使每次打包都能复现。
let seed=412
const rnd=()=>((seed=Math.imul(1664525,seed)+1013904223>>>0)/4294967296)
let sea='<rect width="480" height="480" fill="url(#water)"/><ellipse cx="177" cy="5" rx="239" ry="165" fill="url(#light)"/>'
for(let i=0;i<14;i++){
 const x=50+rnd()*435
 sea+=`<path d="M${x} 0 l${28*rnd()} 0 l-187 380 l-86 0Z" fill="#c3fff4" opacity="${.02+rnd()*.065}"/>`
}
for(let i=0;i<110;i++){
 const x=rnd()*490,y=3+rnd()*72
 sea+=stroke(`M${x} ${y} q14 -6 ${rnd()*56} -2`,1+rnd()*3,'#d4ffff').replace('<path','<path opacity=".26"')
}
for(let i=0;i<220;i++)sea+=circle(480*rnd(),480*rnd(),rnd()*1.9,'#99fbff').replace('<circle','<circle opacity=".42"')
for(let i=0;i<13;i++){
 const x=252+rnd()*180,y=70+rnd()*78
 sea+=`<path fill="#216e93" opacity=".6" transform="translate(${x} ${y}) rotate(-18)" d="M-10 0Q-3 -7 6 0L11 -5V5L6 0Q-3 7 -10 0Z"/>`
}
sea+='<path fill="#154474" d="M0 204Q65 211 94 312T202 380Q389 288 480 223V480H0Z"/><path fill="#152e5f" d="M0 266Q80 254 125 380Q249 438 480 289V480H0Z"/>'
function coral(x,y,angle,length,w,c,depth){
 const xx=x+Math.sin(angle)*length,yy=y-Math.cos(angle)*length
 let s=stroke(`M${x} ${y} Q${x} ${yy} ${xx} ${yy}`,w,c)
 if(depth>0)for(let side of [-1,1])s+=coral(xx,yy,angle+side*(.3+rnd()*.68),length*.75,w*.72,c,depth-1)
 else s+=circle(xx,yy,w*.8,'#ffceb3')
 return s
}
for(let x of [33,80,365,416,452]){
 for(let j=0;j<8;j++){
   const h=50+rnd()*130,b=rnd()*80-40
   sea+=`<path fill="${['#147989','#20acaa','#105979','#1cd4b8'][j%4]}" transform="translate(${x} 427) rotate(${b})" d="M0 0 C-29 -37 17 -53 0 -${h} C50 -56 4 -43 0 0"/>`
 }
}
sea+=coral(89,399,-.3,49,13,'#ff817b',4)+coral(396,405,.4,52,12,'#ef6696',4)
sea+='<path d="M0 372 Q113 349 211 394 T480 363 V480H0Z" fill="#246499"/><path d="M0 393 Q107 373 218 416 T480 385V480H0Z" fill="#173761"/>'
for(let j=0;j<65;j++){
 let x=rnd()*480,y=392+Math.sin((x-140)/88)*22+rnd()*65
 sea+=`<ellipse cx="${x}" cy="${y}" rx="${4+rnd()*18}" ry="${3+rnd()*9}" fill="${['#285984','#132d52','#367092','#1d4976'][j%4]}"/>`
}
for(let x of [158,328])sea+=`<path fill="#ff976d" transform="translate(${x} ${x===158?414:394}) rotate(-20)" d="M0 -19L6 -5L21 -5L8 4L13 17L0 10L-14 17L-9 2L-20 -6L-5 -6Z"/>`+circle(x,x===158?414:394,3,'#ffd27f')
layer('reef',480,480,sea,false)
const colors=[['#ffbb39','#ff6240'],['#ff96b1','#bf4b8b'],['#7fffe6','#209bd1'],['#c3b8ff','#8465e3'],['#ffe576','#f28c42'],['#a8faff','#5daaca']]
for(let [i,[body,fin]] of colors.entries()){
 for(let j of [-1,0,1]){
  let s=`<path fill="${fin}" d="M47 40Q18 ${16+j*6} 7 ${20+j*9} Q16 41 7 ${64+j*9}Q21 ${64+j*6} 47 44Z M45 30Q56 3 87 13L93 31 M49 55Q49 77 85 67L95 54Z"/>
  <path fill="${body}" d="M29 42Q59 -4 108 26 Q134 45 103 58 Q61 81 29 42Z"/>
  <path fill="#fff" opacity=".38" d="M38 50Q83 64 116 49Q99 78 51 60Z"/>`
  if(i%2===0)s+=stroke('M60 23 Q50 42 64 60 M88 20 Q78 43 89 60',8,'#fff6dd')
  else for(let k=0;k<5;k++) s+=circle(54+k*7,28+k%2*6,3,'#fff6d6')
  s+=`<path fill="${fin}" d="M81 42Q54 35 54 ${53+j*4} Q64 63 81 42Z"/>`+circle(103,37,8.5)+circle(105,37,6.2,'#142a52')+circle(107,34,2.4)+stroke('M109 48 Q113 52 117 47',2,'#8f4156')
  const w=[108,88,128,76,94,36][i],h=2*Math.round(w*42/128)
  layer('fin'+i+'_'+(j+1),w,h,`<g transform="scale(${w/128} ${h/84})">${s}</g>`)
 }
}
// 40 为语音口型，41–43 为思考时轮流亮起的点。保留 21–39 的水族箱图层编号。
layer('talk',152,104,glow('<path d="M21 28 Q76 43 131 28 C124 107 29 107 21 28Z" fill="#51253e" stroke="#f8efff" stroke-width="10" stroke-linejoin="round"/><path d="M44 65 Q76 45 108 65 Q76 97 44 65Z" fill="url(#peach)"/>'))
for(let n=0;n<3;n++){
 let content=''
 for(let i=0;i<3;i++)content+=circle(32+44*i,i===n?25:34,i===n?13:9,i===n?'#fff9ff':'#948ebd')
 layer('thought'+n,152,66,glow(content))
}
const names=['happy','sad','angry','surprised','love','sleep','neutral','blink','stretch','drink']
const place=(i,x,y,flip=1,k=1)=>`<g transform="translate(${x} ${y}) scale(${flip*k} ${k}) translate(${-layers[i].w/2} ${-layers[i].h/2})">${layers[i].s}</g>`
const bg='<rect width="480" height="480" fill="#080c18"/>'
const faces=names.map((name,i)=>{
 let f=bg+place(i,136,172)+place(i,344,172,-1)+place(10+i,240,322)
 if(![1,5,6].includes(i))f+=place(20,76,278)+place(20,404,278)
 return f
})
faces.push(sea+place(23,158,144,1)+place(26,329,211,-1)+place(29,186,266,1)+place(32,331,311,-1)+place(35,140,335,1))
;[...names,'fish'].forEach((name,i)=>save(name,render(480,480,faces[i])))
save('icon',render(192,192,'<rect width="192" height="192" fill="#e6e4f7"/><circle cx="96" cy="96" r="80" fill="#080c18"/><g transform="translate(16 16) scale(.333)">'+faces[0].slice(bg.length)+'</g>'))
fs.copyFileSync(path.join(dir,"icon.png"),path.join(root,"android","res","drawable","ic_launcher.png"))
const packed=zlib.deflateSync(Buffer.concat(pieces),{level:9})
const lines=packed.toString('hex').match(/.{1,64}/g).map(s=>'  "'+s.replace(/../g,v=>'\\x'+v)+'"')
fs.writeFileSync(path.join(root,'DeskPetFirmware','Artwork.h'),`// Generated by artwork/generate.cjs. RGB565 + A8, little endian.
#pragma once
struct Layer { uint32_t offset; uint16_t w, h; };
constexpr Layer layers[] = {
${layers.map(l=>`  {${l.offset}, ${l.w}, ${l.h}}, // ${l.name}`).join('\n')}
};
constexpr size_t art_bytes = ${bytes};
static const char packed_art[] =
${lines.join('\n')};
`)
console.log({bytes,compressed:packed.length})
