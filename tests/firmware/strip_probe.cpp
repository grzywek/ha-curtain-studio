// Runs what a strip on ESPHome understands on a computer, for tests/test_strip_firmware.py. It reads one command a line:
//   strip <pieces> <red> <green> <blue> <warm> <cold> <mA>   a strip with this order of the five bytes and this limit
//   ddp <ms> <hex>    a packet on DDP's port; writes 1 if it completes a picture
//   wled <hex>        a packet on WLED's port; writes 1 if it ends the stream
//   silent <ms>       writes 1 if the stream is over because nothing came
//   chips <ms>        the bytes that go to the strip then, as hex, or "own" while the strip shows its own light
//   settled <ms>      writes 1 if the strip shows the last picture and not one on the way to it
//   state <on> <bri> <red> <green> <blue> <white> <cold> <effect>, info <uptime> <live> <came> <shown> <longest>, cfg   the pages

#include <cstdio>
#include <iostream>
#include <sstream>
#include <string>
#include <vector>

#include "../../firmware/esphome/components/curtain_studio_strip/pages.h"
#include "../../firmware/esphome/components/curtain_studio_strip/stream.h"

using namespace esphome::curtain_studio_strip;

static std::vector<uint8_t> from_hex(const std::string &text) {
  std::vector<uint8_t> bytes;
  for (size_t i = 0; i + 1 < text.size(); i += 2)
    bytes.push_back(std::stoi(text.substr(i, 2), nullptr, 16));
  return bytes;
}

int main() {
  Stream stream;
  Order order{0, 1, 2, 3, 4};
  std::vector<uint8_t> pixels;
  unsigned count = 0, most_ma = 0;
  char page[PAGE_BYTES];
  std::string line;
  while (std::getline(std::cin, line)) {
    std::istringstream words(line);
    std::string command, hex;
    words >> command;
    if (command == "strip") {
      unsigned at[5];
      words >> count >> at[0] >> at[1] >> at[2] >> at[3] >> at[4] >> most_ma;
      order = {uint8_t(at[0]), uint8_t(at[1]), uint8_t(at[2]), uint8_t(at[3]), uint8_t(at[4])};
      pixels.assign(count * Stream::BYTES, 0xAA);  // as memory is before anybody has written to it
      stream = Stream();
      stream.begin(pixels.data(), count);
      puts("ok");
    } else if (command == "ddp") {
      uint32_t now;
      words >> now >> hex;
      const auto packet = from_hex(hex);
      printf("%d\n", stream.take(packet.data(), packet.size(), now, now * 1000));
    } else if (command == "wled") {
      words >> hex;
      const auto packet = from_hex(hex);
      printf("%d\n", stream.end(packet.data(), packet.size()));
    } else if (command == "silent") {
      uint32_t now;
      words >> now;
      printf("%d\n", stream.fell_silent(now));
    } else if (command == "chips") {
      if (!stream.active()) {
        puts("own");
        continue;
      }
      uint32_t now;
      words >> now;
      std::vector<uint8_t> chips(count * CHIP_BYTES), picture(count * Stream::PIXEL_BYTES);
      stream.picture(picture.data(), now * 1000);
      for (unsigned i = 0; i < count; i++) {
        const uint8_t *from = &picture[i * Stream::PIXEL_BYTES];
        put(&chips[i * CHIP_BYTES], order, from[0], from[1], from[2], from[3], from[3]);
      }
      limit(chips.data(), chips.size(), most_ma);
      for (const uint8_t byte : chips)
        printf("%02x", byte);
      puts("");
    } else if (command == "settled") {
      uint32_t now;
      words >> now;
      printf("%d\n", stream.settled(now * 1000));
    } else if (command == "state") {
      unsigned on, bri, red, green, blue, white, cold, effect;
      words >> on >> bri >> red >> green >> blue >> white >> cold >> effect;
      Light light;
      light.on = on;
      light.brightness = bri;
      light.red = red;
      light.green = green;
      light.blue = blue;
      light.white = white;
      light.cold = cold;
      light.effect = effect;
      const int length = state_page(page, sizeof(page), light, count);
      puts(length < int(sizeof(page)) ? page : "too long");
    } else if (command == "info") {
      unsigned long uptime;
      unsigned live;
      Flow flow;
      words >> uptime >> live >> flow.came >> flow.shown >> flow.longest;
      const int length = info_page(page, sizeof(page), "a-device-name-with-31-characters", count, uptime, live, flow);
      puts(length < int(sizeof(page)) ? page : "too long");
    } else if (command == "cfg") {
      const int length = config_page(page, sizeof(page), count, most_ma);
      puts(length < int(sizeof(page)) ? page : "too long");
    }
  }
}
