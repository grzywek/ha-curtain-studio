// Runs the curtain's levels on a computer, for tests/test_curtain_levels.py. The arguments are the current in mA, the
// boost, the light's brightness (0 to 1), which the colours do not have yet, and how many ends of the cable get the power. Each line of input is a colour (red green blue) and the first and the last LED that have it, the others being dark; each line of
// output has the 1200 levels, then the load on the wires, in hundredths.

#include <cstdio>
#include <cstdlib>

#include "../../firmware/esphome/components/hello_fairy_curtain/levels.h"

using namespace esphome::hello_fairy_curtain;

int main(int, char **argv) {
  Levels levels;
  levels.set_max_current(atoi(argv[1]));
  levels.set_boost(atof(argv[2]));
  const float brightness = atof(argv[3]);
  levels.set_feeds(atoi(argv[4]));
  static uint8_t colors[COLOR_BYTES], out[COLOR_BYTES];
  unsigned r, g, b, first, last;
  while (scanf("%u %u %u %u %u", &r, &g, &b, &first, &last) == 5) {
    for (size_t i = 0; i < COLOR_BYTES; i += 3) {
      const bool on = i / 3 >= first && i / 3 <= last;
      colors[i] = on ? r * brightness + 0.5f : 0;
      colors[i + 1] = on ? g * brightness + 0.5f : 0;
      colors[i + 2] = on ? b * brightness + 0.5f : 0;
    }
    const float load = levels.render(colors, out, brightness);
    for (const uint8_t level : out)
      printf("%u ", level);
    printf("%d\n", int(load * 100 + 0.5f));
  }
  return 0;
}
