// Runs the curtain's levels on a computer, for tests/test_curtain_levels.py. The argument is the current in mA. Each line
// of input is a colour for all LEDs (red green blue); each line of output has the 1200 levels.

#include <cstdio>
#include <cstdlib>

#include "../../firmware/esphome/components/hello_fairy_curtain/levels.h"

using namespace esphome::hello_fairy_curtain;

int main(int, char **argv) {
  Levels levels;
  levels.set_max_current(atoi(argv[1]));
  static uint8_t colors[COLOR_BYTES], out[COLOR_BYTES];
  unsigned r, g, b;
  while (scanf("%u %u %u", &r, &g, &b) == 3) {
    for (size_t i = 0; i < COLOR_BYTES; i += 3) {
      colors[i] = r;
      colors[i + 1] = g;
      colors[i + 2] = b;
    }
    levels.render(colors, out);
    for (const uint8_t level : out)
      printf("%u ", level);
    puts("");
  }
  return 0;
}
