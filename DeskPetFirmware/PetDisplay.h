#pragma once
#include <miniz.h>
#include "Artwork.h"

// 所有命令、绘制和 OTA 写入都在 loopTask 执行。BLE 回调只负责入队。
static uint16_t *fb = nullptr;
static uint8_t *art = nullptr;
static const uint16_t night = 0x0863;  // #080c18
static bool scene_fish = false, eyes_only = false, gaze_circle = false, blank = false;
static bool dirty = true;
static int gaze_tx = 0, gaze_ty = 0, cur_bright = 100;
static float gaze_cx = 0, gaze_cy = 0;
static const char *EXPR_NAMES[] = {
  "happy", "sad", "angry", "surprised", "love", "sleep", "neutral", "blink", "stretch", "drink"
};
static constexpr int EXPR_COUNT = sizeof(EXPR_NAMES) / sizeof(EXPR_NAMES[0]);
static int expression = 0;
static const char *cur_expr = EXPR_NAMES[0];
static uint32_t last_frame, frame_count, frame_us, frame_max, next_blink;
static int last_blink_step = 0;
static uint32_t last_present_ms = 0;

static bool load_art() {
  art = (uint8_t *)heap_caps_malloc(art_bytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
  if (!art) return false;
  if (tinfl_decompress_mem_to_mem(art, art_bytes, packed_art, sizeof(packed_art)-1,
                                 TINFL_FLAG_PARSE_ZLIB_HEADER) != art_bytes) {
    free(art); art = nullptr;
    return false;
  }
  return true;
}

static inline uint16_t mix565(uint16_t fg, uint16_t bg, uint8_t alpha) {
  // 两组独立通道同时做定点混色，避免 RGB565 通道间溢出。
  uint32_t a = (alpha + 4) >> 3;
  uint32_t f = (fg | (uint32_t(fg) << 16)) & 0x07E0F81F;
  uint32_t b = (bg | (uint32_t(bg) << 16)) & 0x07E0F81F;
  uint32_t v = (b + (((f-b) * a) >> 5)) & 0x07E0F81F;
  return (uint16_t)(v | (v >> 16));
}

// 面部图层只在启动时混色一次。行首尾裁掉透明区域，镜像眼睛也直接按行复制。
static uint16_t *flipped[10];
static uint8_t edges[25][176][2];
static int face_slot(int id) { return id<21?id:id-19; }
static uint16_t clean_line[SCR_W];

static void cache_face() {
  for (auto &pixel : clean_line) pixel=night;
  for (int id=0;id<=43;id++) {
    if (id>20 && id<40) continue;
    const Layer &l=layers[id];
    uint16_t *pixels=(uint16_t *)(art+l.offset);
    const uint8_t *alpha=(const uint8_t *)(pixels+l.w*l.h);
    if (id<10) flipped[id]=(uint16_t *)heap_caps_malloc(l.w*l.h*2, MALLOC_CAP_SPIRAM);
    for (int y=0;y<l.h;++y) {
      int first=l.w, last=0;
      for (int x=0;x<l.w;++x) {
        int k=y*l.w+x;
        pixels[k]=mix565(pixels[k],night,alpha[k]);
        if (id<10 && flipped[id]) flipped[id][y*l.w+l.w-1-x]=pixels[k];
        if (alpha[k]>=5) { first=min(first,x); last=x+1; }
      }
      edges[face_slot(id)][y][0]=first;
      edges[face_slot(id)][y][1]=last;
    }
  }
}

// 每块后台缓冲只擦掉上次眼睛、嘴和腮红所在的包围盒。
struct FaceHistory {
  struct Region {int x,y,w,h;} boxes[5];
  int count=0;
  bool valid=false;
};
static FaceHistory history[2];
static FaceHistory *previous_face;
static void face_sprite(int id,int cx,int cy,bool mirror=false,int height=0) {
  const Layer &l=layers[id];
  const uint16_t *src=(const uint16_t *)(art+l.offset);
  if (mirror && !flipped[id]) mirror=false;
  if (mirror) src=flipped[id];
  int h=height?height:l.h, x0=cx-l.w/2, y0=cy-h/2;
  int left=max(x0,0), top=max(y0,0);
  if (previous_face->count<5)
    previous_face->boxes[previous_face->count++]={left,top,min(x0+l.w,SCR_W)-left,min(y0+h,SCR_H)-top};
  for (int y=max(0,-y0); y<h && y+y0<SCR_H; ++y) {
    int row=y*l.h/h;
    const uint8_t *span=edges[face_slot(id)][row];
    int a=max(-x0,mirror?l.w-span[1]:(int)span[0]);
    int b=min(SCR_W-x0,mirror?l.w-span[0]:(int)span[1]);
    if (a<b) memcpy(fb+(y0+y)*SCR_W+x0+a,src+row*l.w+a,(b-a)*2);
  }
}

static void clear_screen() {
  for (int y=0;y<SCR_H;y++) memcpy(fb+y*SCR_W,clean_line,sizeof(clean_line));
}

static void sprite(int id, int cx, int cy, bool mirror = false, int height = 0) {
  const Layer &l = layers[id];
  const uint16_t *src = (const uint16_t *)(art + l.offset);
  const uint8_t *alpha = (const uint8_t *)(src + l.w*l.h);
  int h = height > 0 ? height : l.h;
  int x0 = cx - l.w/2, y0 = cy - h/2;
  int start = max(0,-x0), end = min((int)l.w, SCR_W-x0);
  if (start >= end) return;
  for (int y=max(0,-y0); y<h && y+y0<SCR_H; ++y) {
    int row = (y*l.h/h)*l.w;
    int idx = row + (mirror ? l.w-1-start : start);
    uint16_t *dst = fb + (y+y0)*SCR_W + x0 + start;
    for (int x=start; x<end; ++x, ++dst, idx+=mirror?-1:1) {
      uint8_t a = alpha[idx];
      if (a >= 252) *dst = src[idx];
      else if (a >= 4) *dst = mix565(src[idx], *dst, a);
    }
  }
}

static void present() {
  LCD_Present(fb);
  uint16_t *other = LCD_GetFrameBufferAt(fb == LCD_GetFrameBufferAt(0) ? 1 : 0);
  if (other) fb = other;
  last_present_ms = millis();
}

// 对话是临时叠层，保留原来的表情、纯眼睛、视线和鱼缸。网页意外关闭时自行退出。
enum Interaction { Quiet, Listening, Thinking, Speaking };
static Interaction act=Quiet;
static uint32_t act_start=0, act_seen=0, last_sound=0, last_direct=0;
static int talk_mood=0, voice_level=0;
static float lip=0;
static bool lively=true, reacting=false;
static uint32_t reaction_at=0;
static uint32_t next_look=0;
static int look_direction=1;

static void release_act() {
  if (act==Quiet) return;
  act=Quiet;
  dirty=true;
  last_direct=millis();
}

static String act_command(const String &s) {
  uint32_t now=millis();
  if (s=="ACT:OFF") { release_act(); return "OK:ACT:OFF"; }
  if (s=="ACT:KEEP") {
    if (act==Quiet) return "ERR:ACT:IDLE";
    act_seen=now;
    return "OK:ACT:KEEP";
  }
  if (s.startsWith("ACT:V:")) {
    if (act!=Speaking) return "ERR:ACT:IDLE";
    voice_level=constrain(s.substring(6).toInt(),0L,100L);
    last_sound=act_seen=now;
    return "OK:ACT:V";
  }
  if (s=="ACT:L") act=Listening;
  else if (s=="ACT:T") act=Thinking;
  else if (s.startsWith("ACT:S:")) {
    int m=-1;
    for (int i=0;i<EXPR_COUNT;++i) if (s.substring(6)==EXPR_NAMES[i]) { m=i; break; }
    if (m<0) return "ERR:ACT:MOOD";
    talk_mood=m; act=Speaking;
    lip=voice_level=0; last_sound=now;
  } else return "ERR:ACT:ARGS";
  act_start=act_seen=now;
  dirty=true;
  return "OK:ACT";
}

static int look_x=0, look_y=0;
static bool idle_motion(uint32_t now) {
  int old_x=look_x,old_y=look_y;
  look_x=look_y=0;
  if (lively && !gaze_circle && !eyes_only && !gaze_tx && !gaze_ty &&
      expression!=5 && expression!=7 && now-last_direct>4800) {
    if (!next_look) next_look=now+random(1400,3400);
    int32_t t=(int32_t)(now-next_look);
    if (t>=1350) { next_look=now+random(5700,11800); look_direction=-look_direction; }
    else if (t>=0) {
      float f=sinf(t*.0023271f);
      look_x=lroundf(look_direction*17*f*f);
      look_y=lroundf(-6*f);
    }
  }
  return old_x!=look_x || old_y!=look_y;
}

static void paint_face(int step, uint32_t now) {
  previous_face=&history[fb==LCD_GetFrameBufferAt(0)?0:1];
  if (!previous_face->valid) clear_screen();
  else for (int i=0;i<previous_face->count;i++) {
    auto b=previous_face->boxes[i];
    for (int y=b.y;y<b.y+b.h;++y) memcpy(fb+y*SCR_W+b.x,clean_line,b.w*2);
  }
  previous_face->valid=true;
  previous_face->count=0;
  bool only=eyes_only && act==Quiet;
  int mood=expression, vx=0, vy=0, tilt=0, h=176;
  uint32_t ms=now-act_start;
  float t=ms*.001f;
  if (act==Listening) {
    mood=0;
    tilt=7;
    vy=-7+lroundf(4*sinf(t*3.3f));
    vx=lroundf(5*sinf(t*2.2f));
    h+=int(10*cosf(t*2.5f));
  } else if (act==Thinking) {
    mood=6; vx=lroundf(26*sinf(t*2.35f)); vy=-22+lroundf(4*cosf(t*4));
  } else if (act==Speaking) {
    mood=talk_mood;
    float target=now-last_sound<330 ? voice_level*.01f : 0.f;
    lip+=(target-lip)*.55f;
    vx=lroundf(8*sinf(t*2.1f));
    vy=lroundf(4*sinf(t*5.2f)+lip*6);
    tilt=mood==1?-5:(mood==4?4:0);
  } else if (reacting) {
    uint32_t ago=now-reaction_at;
    mood=ago<720?3:4;
    float bounce=sinf(ago*.015f)*(1.f-min(1.f,ago/1900.f));
    vx=lroundf(13*bounce);
    vy=lroundf(-11*fabsf(bounce));
    tilt=lroundf(8*bounce);
  } else {
    vx=lroundf(gaze_cx*(only?.85f:.58f))+look_x;
    vy=lroundf(gaze_cy*(only?1.46f:.4f))+look_y;
  }

  // 在 480 的圆内给眼形和光晕保留余量。向四角看时先适当收拢双眼。
  int ey=(only?236:172)+vy;
  int limit=(int)sqrtf(max(1,173*173-(ey-240)*(ey-240)));
  int span=min(only?92:104,max(69,limit-abs(vx)));
  vx=constrain(vx,-max(0,limit-span),max(0,limit-span));
  h=max(16,h*(100-22*step)/100);
  face_sprite(mood,240-span+vx,ey-tilt,false,h);
  face_sprite(mood,240+span+vx,ey+tilt,true,h);
  if (only) return;
  if (mood!=1 && mood!=5 && mood!=6) {
    int y=278+max(0,vy*3/4);
    face_sprite(20,76,y); face_sprite(20,404,y);
  }
  if (act==Thinking) face_sprite(41+(ms/290)%3,240,313);
  else if (act==Speaking && lip>.08f)
    face_sprite(40,240+vx/2,320+vy/2,false,34+(int)(70*lip));
  else face_sprite(10+mood,240+vx/2,322+vy/2);
}

// 每个物理缓冲独立记录上次绘制的动态区域。静态水面、岩礁和珊瑚只在入场时整屏复制。
struct Damage {
  struct Box { int16_t x, y, w, h; } boxes[64];
  int count = 0;
  bool valid = false;
  void add(int x,int y,int w,int h) {
    int x0=max(0,x), y0=max(0,y);
    int x1=min(SCR_W,x+w), y1=min(SCR_H,y+h);
    if (x0>=x1 || y0>=y1) return;
    if (count >= 64) { valid=false; return; }
    boxes[count++] = {(int16_t)x0,(int16_t)y0,(int16_t)(x1-x0),(int16_t)(y1-y0)};
  }
  void restore() {
    const uint16_t *bg = (const uint16_t *)(art+layers[21].offset);
    if (!valid) memcpy(fb,bg,SCR_W*SCR_H*2);
    else for (int i=0;i<count;++i) {
      Box &b=boxes[i];
      for (int j=0;j<b.h;++j) {
        int at=(b.y+j)*SCR_W+b.x;
        memcpy(fb+at,bg+at,b.w*2);
      }
    }
    count=0; valid=true;
  }
};
static Damage damage[2];
struct Swimmer { float x, y, speed, phase; int kind; };
static Swimmer school[] = {
  {158,140,30,0,0},{330,208,-26,1,1},{210,263,38,2,2},{365,312,-24,3,3},{126,335,32,4,4},
  {45,195,49,1,5},{85,211,46,2,5},{102,184,44,3,5},{320,285,-47,4,5}
};

static void paint_fish(uint32_t now, float dt) {
  Damage &d=damage[fb==LCD_GetFrameBufferAt(0)?0:1];
  d.restore();
  float t=now*.001f;
  // 浮游微粒和气泡用连续时间采样，低速运动不会因逐帧取整而停滞。
  for (int k=0;k<44;k++) {
    int x=18+(k*193)%441+(int)(sinf(k+t*1.35f)*8);
    int y=489-(int)(k*83+t*(k<18?21+k%17:6+k%10))%500;
    int r=k<18 ? 3+k%5 : 1;
    d.add(x-r,y-r,2*r+1,2*r+1);
    for (int iy=-r;iy<=r;++iy) for(int ix=-r;ix<=r;++ix) {
      int a=ix*ix+iy*iy;
      if (a>r*r || a<(r-1)*(r-1) || y+iy<0 || y+iy>=SCR_H) continue;
      uint16_t &pixel=fb[(y+iy)*SCR_W+x+ix];
      pixel=mix565(0xe7ff,pixel,ix<0 && iy<0 ? 215 : 89);
    }
  }
  for (Swimmer &f: school) {
    f.x+=dt*f.speed;
    f.phase+=dt*(f.kind==5?10.0f:6.4f);
    if (f.x>548 || f.x<-68) f.speed=-f.speed;
    int x=lroundf(f.x), y=lroundf(f.y+sinf(f.phase*.27f)*(f.kind==5?6:13));
    int id=22+f.kind*3+1+(int)roundf(sinf(f.phase));
    const Layer &l=layers[id];
    d.add(x-l.w/2,y-l.h/2,l.w,l.h);
    sprite(id,x,y,f.speed<0);
  }
}

static bool expr_valid(const char *name) {
  for (auto n : EXPR_NAMES) if (!strcmp(n,name)) return true;
  return false;
}
static void face_mode() {
  scene_fish=false; blank=false; dirty=true;
  cur_expr=EXPR_NAMES[expression];
}
static void set_expr(const char *name) {
  for (int i=0;i<EXPR_COUNT;++i) if (!strcmp(name,EXPR_NAMES[i])) {
    expression=i;
    gaze_circle=false;
    face_mode();
    return;
  }
}
static void set_scene(const char *name) {
  eyes_only=false;
  if (!strcmp(name,"fish")) {
    scene_fish=true; blank=false; dirty=true; cur_expr="fish";
    gaze_circle=false; gaze_tx=gaze_ty=0; gaze_cx=gaze_cy=0;
  } else set_expr("happy");
}
static void draw_pair_cue() {
  if (!fb) return;
  history[0].valid=history[1].valid=false;
  clear_screen();
  for (int y=-100;y<=100;y++) for (int x=-188;x<=188;x++) {
    int r2=x*x+y*y;
    if (r2<484 || (abs(y)*3<abs(x)*2 &&
        ((r2>=62*62 && r2<=78*78) || (r2>=112*112 && r2<=128*128) || (r2>=162*162 && r2<=178*178))))
      fb[(240+y)*480+240+x]=0xefff;
  }
  damage[0].valid=damage[1].valid=false;
  present();
}

#include "DeskMode.h"

static void render_frame(uint32_t now) {
  if (!art || !fb) return;
  if (act!=Quiet && now-act_seen>12000) release_act();
  if (show_dial(now)) return;
  bool overlay=act!=Quiet || reacting;
  uint32_t elapsed=now-last_frame;
  if (!dirty && ((!overlay && blank) || elapsed<(overlay?33u:(scene_fish?33u:25u)))) return;
  float dt=min(elapsed,uint32_t(100))*.001f;
  int step=0;
  if (overlay || (!scene_fish && !blank)) {
    bool shifted=!overlay && idle_motion(now);
    if (gaze_circle && !overlay) {
      gaze_tx=(int)(sinf(now/1400.f)*70);
      gaze_ty=(int)(cosf(now/1750.f)*45);
    }
    if (!next_blink) next_blink=now+4500;
    int32_t blink_ms=(int32_t)(now-next_blink);
    if (blink_ms>=200) next_blink=now+random(3300,6500);
    else if (blink_ms>=0 && (lively || overlay) && ((overlay && act!=Thinking) || (!overlay && (expression==0 || expression==6 || expression==9))))
      step=4-abs(blink_ms/25-4);
    if (!dirty && !overlay && !shifted && !gaze_circle && step==last_blink_step &&
        gaze_tx==gaze_cx && gaze_ty==gaze_cy) return;
    float ease=1.f-expf(-min(dt,.04f)*18.f);
    gaze_cx+=(gaze_tx-gaze_cx)*ease;
    gaze_cy+=(gaze_ty-gaze_cy)*ease;
    if (fabsf(gaze_tx-gaze_cx)<.8f) gaze_cx=gaze_tx;
    if (fabsf(gaze_ty-gaze_cy)<.8f) gaze_cy=gaze_ty;
  }
  uint32_t start=micros();
  if (!overlay && (scene_fish || blank)) history[0].valid=history[1].valid=false;
  if (scene_fish && !overlay) paint_fish(now,dt);
  else {
    damage[0].valid=damage[1].valid=false;
    if (blank && !overlay) clear_screen(); else paint_face(step,now);
  }
  present();
  last_frame=now; last_blink_step=step; dirty=false;
  frame_us=micros()-start;
  frame_max=max(frame_max,frame_us);
  ++frame_count;
}
