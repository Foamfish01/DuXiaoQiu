#pragma once
#include <miniz.h>

// Z3 uses independent zlib blocks. The BLE offset counts wire bytes while Update
// receives the uncompressed image. Failed blocks never reach the boot selection.
struct OtaBlocks {
  static constexpr size_t block=16384, limit=block+128;
  uint8_t *memory=nullptr;
  size_t length=0, buffered=0, written=0;
  bool packed=false;

  bool begin(size_t bytes, bool use_zlib) {
    length=bytes;
    written=buffered=0;
    packed=use_zlib;
    if (packed && !memory)
      memory=(uint8_t*)heap_caps_malloc(limit+2+block,MALLOC_CAP_SPIRAM|MALLOC_CAP_8BIT);
    return !packed || memory;
  }

  bool feed(uint8_t *data,size_t n) {
    if (!packed) return Update.write(data,n)==n;
    while (n) {
      if (written>=length) return false;
      if (buffered<2) {
        memory[buffered++]=*data++;
        --n;
        continue;
      }
      size_t compressed=memory[0]|(memory[1]<<8);
      if (compressed<8 || compressed>limit) return false;
      size_t take=min(n,compressed+2-buffered);
      memcpy(memory+buffered,data,take);
      buffered+=take;
      n-=take;
      data+=take;
      if (buffered==compressed+2) {
        size_t expected=min(block,length-written);
        uint8_t *raw=memory+limit+2;
        size_t got=tinfl_decompress_mem_to_mem(raw,expected,memory+2,compressed,TINFL_FLAG_PARSE_ZLIB_HEADER);
        if (got!=expected || Update.write(raw,expected)!=expected) return false;
        written+=expected;
        buffered=0;
      }
    }
    return true;
  }

  bool complete() const { return !packed || (!buffered && written==length); }
};
static OtaBlocks ota_blocks;
