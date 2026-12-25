// Runs the curtain's signal on a computer, for tests/test_curtain_signal.py. It reads commands and writes every symbol
// as two numbers: how long the power is off and how long it is on, in steps of 0.1 us (a pause is "0 <on>").
//   show <seed>   write a picture whose colours follow from the seed; "busy" when there is no room for one yet
//   break <steps> how long the power is off in a 0
//   onebreak <steps> how long the power is off in a 1
//   zeropower <steps>, onepower <steps> how long the power is on in a 0 and in a 1
//   load <tenths> the load of the next pictures on the wires, in tenths
//   run <symbols> let the chip take that many symbols, in halves of its memory as the ESP32's driver does

#include <cstdio>
#include <cstring>

#include "../../firmware/esphome/components/hello_fairy_curtain/signal.h"

using namespace esphome::hello_fairy_curtain;

struct Symbol {
  uint32_t duration0 : 15;
  uint32_t level0 : 1;
  uint32_t duration1 : 15;
  uint32_t level1 : 1;
};

int main() {
  static Stream<Symbol> stream;
  static Symbol memory[512], spare[8];
  size_t spare_used = 0, spare_read = 0;
  char command[16];
  unsigned number;
  float load = 0;
  while (scanf("%15s %u", command, &number) == 2) {
    if (strcmp(command, "show") == 0) {
      if (!stream.ready()) {
        puts("busy");
        continue;
      }
      for (size_t i = 0; i < COLOR_BYTES; i++)
        stream.colors()[i] = number > 255 ? (i * 7 + number) % 32 : number;
      stream.show(load);
      continue;
    }
    if (strcmp(command, "break") == 0) {
      stream.set_break(number);
      continue;
    }
    if (strcmp(command, "load") == 0) {
      load = number / 10.0f;
      continue;
    }
    if (strcmp(command, "zeropower") == 0) {
      stream.set_zero_power(number);
      continue;
    }
    if (strcmp(command, "onepower") == 0) {
      stream.set_one_power(number);
      continue;
    }
    if (strcmp(command, "onebreak") == 0) {
      stream.set_one_break(number);
      continue;
    }
    for (unsigned sent = 0; sent < number; sent += 512) {
      size_t used = 0;
      while (used < 512) {
        if (spare_read < spare_used) {
          memory[used++] = spare[spare_read++];
          continue;
        }
        const size_t added = stream.fill(memory + used, 512 - used);
        used += added;
        if (added == 0) {
          spare_used = stream.fill(spare, 8);
          spare_read = 0;
          if (spare_used == 0)
            return 1;  // the driver gives up here
        }
      }
      for (const Symbol &symbol : memory) {
        if (symbol.level0)
          printf("%u %u\n", symbol.duration0, symbol.duration1);
        else
          printf("0 %u\n", symbol.duration0 + symbol.duration1);
      }
    }
  }
  return 0;
}
