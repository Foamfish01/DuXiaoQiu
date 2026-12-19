#pragma once
#include "DeskClock.h"
#include "DialArt.h"
#include <Preferences.h>

static DeskClock desk;
static int imu_addr=0, gravity_mg=0;
static uint32_t bumps=0;
static bool react_enabled=true;
static bool last_dark=false, dial_visible=false;
static uint32_t dial_second=0xffffffffu;

static bool imu_read(uint8_t reg,uint8_t *dst,size_t n) {
  Wire.beginTransmission((uint8_t)imu_addr);
  Wire.write(reg);
  if (Wire.endTransmission(false)!=0 || Wire.requestFrom((uint8_t)imu_addr,n,true)!=n) return false;
  for (size_t i=0;i<n;i++) dst[i]=Wire.read();
  return true;
}

static bool imu_write(uint8_t reg,uint8_t value) {
  Wire.beginTransmission((uint8_t)imu_addr);
  Wire.write(reg);
  Wire.write(value);
  return Wire.endTransmission()==0;
}

static void init_companion() {
  Preferences prefs;
  if (prefs.begin("desk-hours",true)) {
    uint32_t saved=prefs.getUInt("night",0xffffffffu);
    int from=saved>>16, to=saved&0xffff;
    if (from<1440 && to<1440 && from!=to) desk.schedule(from,to);
    prefs.end();
  }
  desk.last=millis();
  // Configure the accelerometer only after a QMI8658 identity match.
  for (int addr : {0x6b,0x6a}) {
    uint8_t id=0;
    imu_addr=addr;
    if (!imu_read(0,&id,1) || id!=5) continue;
    if (imu_write(8,0) && imu_write(2,0x40) && imu_write(3,0x17) && imu_write(8,1)) return;
  }
  imu_addr=0;
}

static void sample_motion(uint32_t now) {
  static uint32_t sampled=0;
  static int prev[3]={0,0,0}, bad=0, strikes=0;
  static bool ready=false;
  if (reacting && (now-reaction_at>=1900 || act!=Quiet || desk.dial() || desk.quiet ||
                   !react_enabled || !lively || scene_fish || blank || int32_t(last_direct-reaction_at)>0)) {
    reacting=false;
    dirty=true;
  }
  if (!imu_addr || now-sampled<50 || desk.quiet || ota_active) return;
  sampled=now;
  uint8_t data[6];
  if (!imu_read(0x35,data,6)) {
    if (++bad>=5) imu_addr=0;
    return;
  }
  bad=0;
  float magnitude=0, change=0;
  for (int i=0;i<3;i++) {
    int v=(int16_t)(data[2*i] | (data[2*i+1]<<8));
    float d=v-prev[i];
    change+=d*d;
    prev[i]=v;
    magnitude+=float(v)*v;
  }
  gravity_mg=lroundf(sqrtf(magnitude)*1000.f/8192.f);
  if (ready && change>3200.f*3200.f && gravity_mg>180) strikes+=2;
  else strikes=max(0,strikes-1);
  ready=true;
  if (strikes<3) return;
  strikes=0;
  if (react_enabled && lively && act==Quiet && !desk.dial() && !scene_fish && !blank &&
      !gaze_circle && now-last_direct>1600 && now-reaction_at>5000) {
    reaction_at=now;
    reacting=true;
    bumps++;
    dirty=true;
  }
}

static void apply_dark() {
  if (last_dark==desk.quiet) return;
  last_dark=desk.quiet;
  if (desk.quiet) release_act();
  Set_Backlight(desk.quiet?0:cur_bright);
  dirty=true;
}

static void companion_tick(uint32_t now) {
  DeskClock::Phase before=desk.phase;
  desk.tick(now);
  if (before!=desk.phase) dirty=true;
  apply_dark();
  sample_motion(now);
}

static int desk_number(const String &s) {
  if (!s.length() || s.length()>5) return -1;
  int n=0;
  for (size_t i=0;i<s.length();i++) {
    if (s[i]<'0'||s[i]>'9') return -1;
    n=n*10+s[i]-'0';
  }
  return n;
}

static String desk_state() {
  String r="OK:DESK:";
  r.reserve(164);
  r+="p="+String((int)desk.phase)+",left="+String(desk.left())+",full="+String(desk.full/1000);
  r+=",pause="+String(desk.paused?1:0)+",rest="+String(desk.rest/1000);
  r+=",tod="+String(desk.synced?int(desk.wall/1000):-1)+",clock="+String(desk.clock?1:0);
  r+=",quiet="+String(desk.quiet?1:0)+",a="+String(desk.night_start)+",b="+String(desk.night_end);
  r+=",done="+String(desk.completed)+",sec="+String(desk.focused);
  r+=",imu="+String(imu_addr?1:0)+",move="+String(react_enabled?1:0)+",mg="+String(gravity_mg);
  r+=",hits="+String(bumps)+",shake="+String(reacting?1:0);
  return r;
}

static String desk_command(const String &cmd) {
  desk.tick(millis());
  apply_dark();
  if (cmd=="DESK") return desk_state();
  String op=cmd.substring(5);
  int split=op.indexOf(':');
  String arg=split<0?String(""):op.substring(split+1);
  int separator=arg.indexOf(':');
  int first=desk_number(separator<0?arg:arg.substring(0,separator));
  int second=separator<0?-1:desk_number(arg.substring(separator+1));
  if (op.startsWith("TIME:") && separator<0 && first>=0 && first<86400) desk.sync(first);
  else if (op.startsWith("START:") && first>=1 && first<=5940 && second>=0 && second<=3600) {
    if (desk.phase!=DeskClock::Idle) return "ERR:BUSY";
    desk.start(first,second);
  } else if (op=="STOP") desk.stop();
  else if (op=="SKIP" && desk.phase!=DeskClock::Idle) desk.next(false);
  else if (op=="PAUSE" && desk.phase!=DeskClock::Idle) desk.paused=true;
  else if (op=="RESUME" && desk.phase!=DeskClock::Idle) desk.paused=false;
  else if (op=="QUIET:1" || op=="QUIET:0") desk.quiet=op.endsWith("1");
  else if (op=="MOVE:1" || op=="MOVE:0") react_enabled=op.endsWith("1");
  else if (op=="CLOCK:1" || op=="CLOCK:0") {
    if (op.endsWith("1") && !desk.synced) return "ERR:TIME";
    desk.clock=op.endsWith("1");
  } else if (op=="NIGHT:OFF" || (op.startsWith("NIGHT:") && first>=0 && first<1440 &&
                                   second>=0 && second<1440 && first!=second)) {
    if (first!=desk.night_start || second!=desk.night_end) {
      Preferences prefs;
      if (!prefs.begin("desk-hours",false)) return "ERR:STORE";
      uint32_t saved=first<0?0xffffffffu:((uint32_t(first)<<16)|uint32_t(second));
      size_t bytes=prefs.putUInt("night",saved);
      prefs.end();
      if (bytes!=sizeof(saved)) return "ERR:STORE";
      desk.schedule(first,second);
    }
  } else return "ERR:DESK";
  apply_dark();
  dirty=true;
  return desk_state();
}

static void dial_dot(int cx,int cy,int radius,uint16_t color) {
  for (int dy=-radius;dy<=radius;dy++) for (int dx=-radius;dx<=radius;dx++) {
    int d=dy*dy+dx*dx;
    if (d>radius*radius) continue;
    uint16_t &dst=fb[(cy+dy)*SCR_W+cx+dx];
    dst=d<=(radius-1)*(radius-1)?color:mix565(color,dst,(radius*radius-d)*255/(2*radius-1));
  }
}

static void dial_line(int ax,int ay,int bx,int by,int radius,uint16_t c) {
  int n=max(1,max(abs(bx-ax),abs(by-ay)));
  for (int i=0;i<=n;i++) dial_dot(ax+(bx-ax)*i/n,ay+(by-ay)*i/n,radius,c);
}

static void dial_number(int value,int x) {
  for (int i=digit_index[value];i<digit_index[value+1];i++) {
    const uint8_t *r=digit_runs+4*i;
    uint16_t *out=fb+(200+r[1])*SCR_W+x+r[0];
    uint16_t color=mix565(0xffff,night,r[3]);
    for (int j=0;j<r[2];j++) out[j]=color;
  }
}

static void paint_dial(uint32_t seconds) {
  history[0].valid=history[1].valid=false;
  damage[0].valid=damage[1].valid=false;
  clear_screen();
  bool clock=desk.phase==DeskClock::Idle;
  bool rest=desk.phase==DeskClock::Rest;
  uint16_t accent=desk.paused?0xff13:(rest?0x76f9:0xb53f);
  float fraction=clock?(seconds%60)/60.f:(float)seconds*1000/desk.full;
  float angle=fraction*6.28318531f;
  int ex=lroundf(sinf(angle)*4096),ey=lroundf(-cosf(angle)*4096);
  // Visit the two narrow arc spans on each scanline, blending the two edge pixels.
  for (int dy=-221;dy<=221;dy++) {
    int square=dy*dy;
    int outer=(int)sqrtf(221*221-square);
    int inner=(int)sqrtf(max(0,211*211-square));
    uint16_t *row=fb+(240+dy)*480+240;
    for (int x=inner;x<=outer;x++) {
      int r2=square+x*x;
      int alpha=min(255,min((r2-211*211)*255/423,(221*221-r2)*255/441));
      if (alpha<=0) continue;
      for (int dx : {x,-x}) {
        bool before=dx*ey>=dy*ex;
        bool filled=fraction>0 && (fraction<=.5f?(dx>=0 && before):(dx>=0 || before));
        uint16_t c=filled?accent:0x2127;
        row[dx]=alpha==255?c:mix565(c,night,alpha);
      }
    }
  }
  for (int k=0;k<12;k++) {
    float a=k*.52359878f;
    dial_dot(240+lroundf(196*sinf(a)),240-lroundf(196*cosf(a)),3,0x7bcf);
  }
  dial_dot(240+ex*216/4096,240+ey*216/4096,9,accent);
  for (int sign : {-1,1}) {
    int cx=240+sign*48;
    if (rest || desk.paused) {
      dial_line(cx-11,124,cx,128,5,0xffff); dial_line(cx,128,cx+11,124,5,0xffff);
    } else dial_line(cx,108,cx,129,8,0xffff);
    int cheek=240+sign*71;
    dial_line(cheek-5,146,cheek+5,146,4,0xfb95);
  }
  for (int i=-19;i<=19;i++) dial_dot(240+i,156-i*i/41,4,0xffff);
  int a=clock?seconds/3600:seconds/60;
  int b=clock?(seconds/60)%60:seconds%60;
  dial_number(a/10,83); dial_number(a%10,152);
  dial_number(b/10,264); dial_number(b%10,333);
  dial_dot(240,232,7,accent); dial_dot(240,264,7,accent);
  if (desk.paused) {
    for (int i : {230,250}) dial_line(i,338,i,366,6,accent);
  } else if (clock) {
    for (int i=0;i<12;i++) {
      float theta=i*.5235988f;
      dial_dot(240+lroundf(sinf(theta)*24),352-lroundf(cosf(theta)*24),3,accent);
    }
    dial_line(240,339,240,352,3,accent); dial_line(240,352,250,358,3,accent);
  } else if (rest) {
    dial_line(215,345,255,345,3,accent); dial_line(215,345,220,369,3,accent);
    dial_line(220,369,250,369,3,accent); dial_line(250,369,255,345,3,accent);
    dial_line(255,349,266,349,3,accent);dial_line(266,349,266,360,3,accent);
    dial_line(266,360,253,360,3,accent);
    for (int i : {228,242}) dial_line(i,329,i-2,336,3,accent);
  } else {
    for (int sign : {-1,1}) {
      int x=240+sign*26;
      dial_line(240,340,x,334,3,accent); dial_line(x,334,x,363,3,accent);
      dial_line(240,369,x,363,3,accent);
    }
    dial_line(240,340,240,369,3,accent);
  }
}

static bool show_dial(uint32_t now) {
  if (desk.quiet) return true;
  bool visible=act==Quiet && desk.dial();
  if (dial_visible!=visible) { dirty=true;dial_visible=visible; }
  if (!visible) return false;
  uint32_t seconds=desk.phase==DeskClock::Idle?desk.wall/1000:desk.left();
  if (dirty || seconds!=dial_second) {
    uint32_t start=micros();
    paint_dial(seconds);
    present();
    dial_second=seconds;
    dirty=false;
    last_frame=now;
    frame_us=micros()-start;
    frame_max=max(frame_max,frame_us);
    ++frame_count;
  }
  return true;
}
