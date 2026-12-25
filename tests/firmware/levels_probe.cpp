// Runs the curtain's levels on a computer, for tests/test_curtain_levels.py. The arguments are the current in mA and the
// boost. Each line of input is a colour (red green blue) and how many LEDs have it, the others being dark; each line of
// output has the 1200 levels.

#include <cstdio>
#include <cstdlib>

#include "../../firmware/esphome/components/hello_fairy_curtain/levels.h"

using namespace esphome::hello_fairy_curtain;

int main(int, char **argv) {
  Levels levels;
  levels.set_max_current(atoi(argv[1]));
  levels.set_boost(atof(argv[2]));
  static uint8_t colors[COLOR_BYTES], out[COLOR_BYTES];
  unsigned r, g, b, lit;
  while (scanf("%u %u %u %u", &r, &g, &b, &lit) == 4) {
    for (size_t i = 0; i < COLOR_BYTES; i += 3) {
      const bool on = i / 3 < lit;
      colors[i] = on ? r : 0;
      colors[i + 1] = on ? g : 0;
      colors[i + 2] = on ? b : 0;
    }
    levels.render(colors, out);
    for (const uint8_t level : out)
      printf("%u ", level);
    puts("");
  }
  return 0;
}
