#pragma once
#include <stdint.h>

// The board owns the timer. Wall-clock sync must never shorten an active session.
struct DeskClock {
  enum Phase : uint8_t { Idle=0, Work=1, Rest=2 };
  static constexpr uint32_t DAY=86400000u;
  uint32_t last=0, wall=0, full=0, remaining=0, rest=0;
  uint32_t completed=0, focused=0;
  Phase phase=Idle;
  bool synced=false, paused=false, clock=false, quiet=false;
  int night_start=-1, night_end=-1;

  bool in_night() const {
    if (!synced || night_start<0 || night_end<0) return false;
    int m=wall/60000;
    return night_start<night_end ? (m>=night_start && m<night_end) :
                                   (m>=night_start || m<night_end);
  }
  void sync(uint32_t seconds) {
    bool before=in_night(), first=!synced;
    wall=seconds*1000;
    synced=true;
    if (night_start>=0 && (before!=in_night() || (first && in_night()))) quiet=in_night();
  }
  void schedule(int start, int end) {
    bool was=in_night();
    night_start=start;
    night_end=end;
    if (start>=0 || was) quiet=in_night();
  }
  void start(uint32_t seconds, uint32_t rest_seconds) {
    phase=Work;
    full=remaining=seconds*1000;
    rest=rest_seconds*1000;
    paused=false;
  }
  void stop() {
    phase=Idle;
    paused=false;
    full=remaining=rest=0;
  }
  void next(bool count) {
    if (phase==Work && count) {
      ++completed;
      focused+=full/1000;
    }
    if (phase==Work && rest) {
      phase=Rest;
      full=remaining=rest;
      paused=false;
    } else stop();
  }
  void tick(uint32_t now) {
    uint32_t d=now-last;   // unsigned subtraction also handles millis() wrap
    last=now;
    if (synced) {
      bool before=in_night();
      uint64_t next_wall=(uint64_t)wall+d;
      if (next_wall>=DAY) {
        // Credit work finishing before midnight to the day that just ended.
        if (phase!=Idle && !paused && remaining<DAY-wall) {
          d-=remaining;
          next(true);
        }
        completed=focused=0;
      }
      wall=next_wall%DAY;
      if (before!=in_night()) quiet=in_night();
    }
    if (paused || phase==Idle) return;
    while (phase!=Idle && d>=remaining) {
      d-=remaining;
      next(true);
    }
    if (phase!=Idle) remaining-=d;
  }
  uint32_t left() const { return (remaining+999)/1000; }
  bool dial() const { return phase!=Idle || (clock && synced); }
};
