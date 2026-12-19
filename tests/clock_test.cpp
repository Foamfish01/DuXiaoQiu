// g++ -std=c++17 tests/clock_test.cpp -o clock_test
#include <cassert>
#include <cstdio>
#include "../DeskPetFirmware/DeskClock.h"
int main() {
  DeskClock d;
  d.sync(22*3600+59*60+59);
  d.schedule(1380,420);
  d.start(1500,300);
  d.tick(1000);
  assert(d.quiet && d.left()==1499);
  d.quiet=false;
  d.sync(23*3600+10);
  assert(!d.quiet && d.left()==1499);
  d.paused=true;
  d.tick(21000);
  assert(d.left()==1499);
  d.paused=false;
  d.tick(1520000);
  assert(d.phase==DeskClock::Rest && d.left()==300 && d.completed==1 && d.focused==1500);
  d.tick(1820030);
  assert(!d.dial() && !d.paused);
  d.start(10,5);
  d.next(false);
  assert(d.completed==1 && d.phase==DeskClock::Rest);
  d.stop();
  d.clock=true;
  assert(d.dial());
  d.last=0xfffffff0u;
  d.start(2,2);
  d.tick(984u);
  assert(d.left()==1);
  d.tick(5500u);
  assert(d.phase==DeskClock::Idle && d.completed==2);
  d.sync(86398);
  d.start(1,60);
  d.tick(8500u);
  assert(d.completed==0 && d.focused==0 && d.left()==58);
  d.sync(420*60-1);
  d.quiet=true;
  d.tick(9500);
  assert(!d.quiet);
  d.schedule(410,500);
  assert(d.quiet);
  d.schedule(-1,-1);
  assert(!d.quiet);
  d.sync(86398);
  d.start(4,0);
  d.tick(14500);
  assert(d.completed==1 && d.focused==4 && d.phase==DeskClock::Idle);
  for (int sec=1;sec<=5940;sec+=7) {
    DeskClock timer;
    timer.start(sec,90);
    timer.tick(sec*1000-1);
    assert(timer.phase==DeskClock::Work && timer.left()==1);
    timer.tick(sec*1000);
    assert(timer.phase==DeskClock::Rest && timer.left()==90 && timer.completed==1);
    timer.tick((sec+91)*1000);
    assert(timer.phase==DeskClock::Idle && timer.focused==(unsigned)sec);
  }
  puts("Clock transitions, quiet hours, midnight, pause, wrap and 849 durations OK");
}
