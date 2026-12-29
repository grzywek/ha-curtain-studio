// Runs the board's store of pictures on a computer, for tests/test_curtain_playback.py. It reads commands and answers each with a line:
//   take <hex>       bytes from the connection: "ok", or "closed" if they make no sense
//   connect          a new connection opens: "ok"
//   due <us>         the picture that is due then: its first byte and whether all its bytes are the same, or "none"
//   asked            whether somebody asked for the time: the token, or "none"
//   news             whether there is something to tell: 1 or 0
//   state <active>   the state message in hex
//   end              "ok"

#include <zlib.h>

#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

#include "../../firmware/esphome/components/hello_fairy_curtain/playback.h"

using namespace esphome::hello_fairy_curtain;

static bool unpack(void *, const uint8_t *data, size_t length, const uint8_t *rest, size_t rest_length, uint8_t *to, size_t size) {
  z_stream stream{};
  inflateInit(&stream);
  stream.next_in = const_cast<uint8_t *>(data);
  stream.avail_in = length;
  stream.next_out = to;
  stream.avail_out = size;
  int status = inflate(&stream, Z_NO_FLUSH);
  if (status == Z_OK && rest_length > 0 && stream.avail_out > 0) {
    stream.next_in = const_cast<uint8_t *>(rest);
    stream.avail_in = rest_length;
    status = inflate(&stream, Z_NO_FLUSH);
  }
  inflateEnd(&stream);
  return (status == Z_OK || status == Z_STREAM_END) && stream.avail_out == 0;
}

int main(int argc, char **argv) {
  const size_t size = argc > 1 ? atoi(argv[1]) : 64000;
  std::vector<uint8_t> buffer(size);  // of exactly this size, so the sanitizer sees a byte too many
  std::vector<uint8_t> pictures(PART_BYTES);
  static Playback playback;
  playback.begin(buffer.data(), size, pictures.data(), unpack, nullptr);
  setvbuf(stdout, nullptr, _IOLBF, 0);  // each answer leaves at once
  static char line[200000];
  while (fgets(line, sizeof(line), stdin) != nullptr) {
    line[strcspn(line, "\n")] = 0;
    char *rest = strchr(line, ' ');
    if (rest != nullptr)
      *rest++ = 0;
    const std::string command = line;
    if (command == "take") {
      std::vector<uint8_t> data;
      const auto digit = [](char c) { return c <= '9' ? c - '0' : c - 'a' + 10; };
      for (; rest != nullptr && *rest != 0; rest += 2)
        data.push_back(digit(rest[0]) << 4 | digit(rest[1]));
      puts(playback.take(data.data(), data.size()) ? "ok" : "closed");
    } else if (command == "connect") {
      playback.connected();
      puts("ok");
    } else if (command == "due") {
      const uint8_t *picture = playback.due(atoll(rest));
      if (picture == nullptr) {
        puts("none");
        continue;
      }
      bool same = true;
      for (size_t i = 0; i < COLOR_BYTES; i++)
        same = same && picture[i] == picture[0];
      printf("%u %d\n", picture[0], same);
    } else if (command == "asked") {
      uint32_t token;
      if (playback.asked(&token))
        printf("%u\n", token);
      else
        puts("none");
    } else if (command == "news") {
      printf("%d\n", playback.news());
    } else if (command == "state") {
      uint8_t state[STATE_BYTES];
      playback.write_state(state, atoi(rest) != 0);
      for (const uint8_t byte : state)
        printf("%02x", byte);
      puts("");
    } else if (command == "end") {
      playback.end();
      puts("ok");
    }
  }
}
