#pragma once

#include <cstddef>
#include <cstdint>
#include <cstdio>

namespace esphome::curtain_studio_strip {

// What Curtain Studio reads from a WLED controller: whether it is there, how it is set up, and whether somebody uses the light. The names and numbers
// are WLED's (wled00/json.cpp). Nothing here depends on ESPHome; tests/test_strip_firmware.py reads the pages with Curtain Studio's own code.

static constexpr const char *STATE_PAGE = "/json/state", *INFO_PAGE = "/json/info", *CONFIG_PAGE = "/json/cfg";
static constexpr size_t PAGE_BYTES = 512;
static constexpr int WS2805 = 32;  // WLED's number of the chip
static constexpr int DUAL = 3;     // WLED's name for "takes a white that comes with the colours"

/// The strip's own light, which a stream does not change.
struct Light {
  bool on{false};
  uint8_t brightness{0};
  uint8_t red{0}, green{0}, blue{0}, white{0};
  uint8_t cold{127};  // 0 warm to 255 cold
  uint16_t effect{0};

  bool operator==(const Light &other) const {
    return this->on == other.on && this->brightness == other.brightness && this->red == other.red && this->green == other.green &&
           this->blue == other.blue && this->white == other.white && this->cold == other.cold && this->effect == other.effect;
  }
};

/// How the pictures came through in one second, to see from afar why a strip stutters.
struct Flow {
  uint16_t came{0};      // whole pictures from the network
  uint16_t shown{0};     // pictures that went to the strip, with the steps in between
  uint16_t longest{0};  // milliseconds between two that came
};

inline int state_page(char *to, size_t size, const Light &light, uint16_t count) {
  const char *on = light.on ? "true" : "false";
  return snprintf(to, size,
                  "{\"on\":%s,\"bri\":%u,\"ps\":-1,\"pl\":-1,\"lor\":0,\"mainseg\":0,\"seg\":[{\"id\":0,\"start\":0,\"stop\":%u,\"len\":%u,"
                  "\"on\":true,\"bri\":255,\"cct\":%u,\"col\":[[%u,%u,%u,%u]],\"fx\":%u,\"pal\":0}]}",
                  on, light.brightness, count, count, light.cold, light.red, light.green, light.blue, light.white, light.effect);
}

/// `name`: the device's name, which has only letters, digits and hyphens.
inline int info_page(char *to, size_t size, const char *name, uint16_t count, uint32_t uptime_s, bool live, const Flow &flow) {
  return snprintf(to, size,
                  "{\"ver\":\"ESPHome\",\"brand\":\"Curtain Studio\",\"product\":\"curtain_studio_strip\",\"name\":\"%s\",\"udpport\":21324,"
                  "\"live\":%s,\"uptime\":%lu,\"leds\":{\"count\":%u,\"fps\":%u,\"rgbw\":true,\"cct\":true},"
                  "\"pictures\":{\"came\":%u,\"longest_ms\":%u}}",
                  name, live ? "true" : "false", static_cast<unsigned long>(uptime_s), count, flow.shown, flow.came, flow.longest);
}

inline int config_page(char *to, size_t size, uint16_t count, uint32_t most_ma) {
  return snprintf(to, size,
                  "{\"hw\":{\"led\":{\"total\":%u,\"maxpwr\":%lu,\"rgbwm\":255,\"ins\":[{\"start\":0,\"len\":%u,\"type\":%d,\"rgbwm\":%d}]}},"
                  "\"light\":{\"gc\":{\"col\":1.0}},"
                  "\"if\":{\"live\":{\"en\":true,\"mso\":false,\"timeout\":25,\"maxbri\":true,\"no-gc\":true,\"offset\":0,\"dmx\":{\"addr\":1}}}}",
                  count, static_cast<unsigned long>(most_ma), count, WS2805, DUAL);
}

}  // namespace esphome::curtain_studio_strip
