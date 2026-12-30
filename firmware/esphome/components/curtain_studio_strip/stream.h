#pragma once

#include <cstddef>
#include <cstdint>
#include <cstring>

namespace esphome::curtain_studio_strip {

// The pictures that Curtain Studio sends to WLED, taken the way WLED takes them (wled_protocol.py on the other side). This file uses nothing of
// ESPHome, so tests/test_strip_firmware.py runs it on a computer.

static constexpr uint16_t DDP_PORT = 4048;    // the pictures: http://www.3waylabs.com/ddp/
static constexpr uint16_t WLED_PORT = 21324;  // WLED's own protocols, of which only the end of a stream counts here
static constexpr size_t PACKET_BYTES = 1472;  // the largest that goes through a network in one piece
static constexpr uint32_t SILENCE_MS = 2500;  // without a picture for so long, the strip returns to its own light
static constexpr size_t DDP_HEAD = 10;

// Curtain Studio sends 30 pictures a second. On the owner's 5 m strip, a light that runs along jumps by half a metre from one to the next, and he saw the
// steps (2026-12-30). So the strip goes over from each picture to the next one until that is due, in as many steps as it can show.
static constexpr uint32_t FADE_US = 33333;

/// Red, green, blue and white of every piece of the strip as linear light, while a stream comes in.
class Stream {
 public:
  static constexpr size_t PIXEL_BYTES = 4;
  static constexpr size_t BYTES = 3 * PIXEL_BYTES;  // of memory for each piece

  /// `memory`: BYTES for each of `count` pieces.
  void begin(uint8_t *memory, uint16_t count) {
    const size_t size = size_t(count) * PIXEL_BYTES;
    this->pixels_ = memory;
    this->to_ = memory + size;
    this->from_ = memory + 2 * size;
    this->count_ = count;
  }

  /// A packet from DDP_PORT, at `now` milliseconds and `us` microseconds. True when it completes a picture.
  bool take(const uint8_t *packet, size_t length, uint32_t now, uint32_t us) {
    if (length < DDP_HEAD || (packet[0] & VERSION_BITS) != VERSION_1 || (packet[0] & (QUERY | REPLY | STORAGE)) != 0 ||
        packet[3] != DISPLAY)
      return false;
    const size_t head = DDP_HEAD + ((packet[0] & TIMECODE) != 0 ? 4 : 0);
    const size_t bytes = size_t(packet[8]) << 8 | packet[9];
    if (length < head + bytes)
      return false;
    if (!this->active_) {
      memset(this->pixels_, 0, size_t(this->count_) * PIXEL_BYTES);
      this->active_ = true;
      this->first_ = true;
      this->last_ = 0;
    }
    this->heard_at_ = now;
    const uint8_t number = packet[1] & 0x0F;  // 1 to 15 in a circle, or 0 for none
    if (number != 0 && this->last_ != 0) {
      const uint8_t behind = (this->last_ + 15 - number) % 15;
      if (behind != 0 && behind <= LATE)
        return false;  // the network has overtaken it
    }
    if (number != 0)
      this->last_ = number;
    const size_t channels = (packet[2] >> 3 & 7) == 3 ? 4 : 3;
    const size_t offset = size_t(packet[4]) << 24 | size_t(packet[5]) << 16 | size_t(packet[6]) << 8 | packet[7];
    const uint8_t *data = packet + head;
    for (size_t at = 0; at < bytes; at++) {
      const size_t pixel = (offset + at) / channels, channel = (offset + at) % channels;
      if (pixel >= this->count_)
        break;
      uint8_t *to = this->pixels_ + pixel * PIXEL_BYTES;
      to[channel] = data[at];
      if (channels == 3)
        to[3] = 0;
    }
    if ((packet[0] & PUSH) == 0)
      return false;
    const size_t size = size_t(this->count_) * PIXEL_BYTES;
    if (this->first_) {  // there is nothing to come from
      memcpy(this->from_, this->pixels_, size);
    } else {
      const uint32_t gone = this->gone_(us);
      for (size_t i = 0; i < size; i++)
        this->from_[i] = this->mixed_(i, gone);
    }
    memcpy(this->to_, this->pixels_, size);
    this->first_ = false;
    this->since_ = us;
    return true;
  }

  /// A packet from WLED_PORT. True when it ended the stream: one of WLED's own kinds with a time of 0 seconds.
  bool end(const uint8_t *packet, size_t length) {
    if (!this->active_ || length < 2 || packet[0] < 1 || packet[0] > 5 || packet[1] != 0)
      return false;
    this->active_ = false;
    return true;
  }

  /// True once when nothing has come for so long that the stream is over.
  bool fell_silent(uint32_t now) {
    if (!this->active_ || now - this->heard_at_ < SILENCE_MS)
      return false;
    this->active_ = false;
    return true;
  }

  bool active() const { return this->active_; }
  /// Whether the last picture is reached.
  bool settled(uint32_t us) const { return this->gone_(us) >= WHOLE; }
  /// Four bytes for each piece, as the strip looks at `us`.
  void picture(uint8_t *to, uint32_t us) const {
    const uint32_t gone = this->gone_(us);
    for (size_t i = 0; i < size_t(this->count_) * PIXEL_BYTES; i++)
      to[i] = this->mixed_(i, gone);
  }

 protected:
  static constexpr uint32_t WHOLE = 256;

  uint32_t gone_(uint32_t us) const {
    const uint32_t since = us - this->since_;
    return since >= FADE_US ? WHOLE : since * WHOLE / FADE_US;
  }
  uint8_t mixed_(size_t i, uint32_t gone) const { return (this->from_[i] * (WHOLE - gone) + this->to_[i] * gone + WHOLE / 2) / WHOLE; }

  static constexpr uint8_t VERSION_BITS = 0xC0, VERSION_1 = 0x40, TIMECODE = 0x10, STORAGE = 0x08, REPLY = 0x04, QUERY = 0x02, PUSH = 0x01;
  static constexpr uint8_t DISPLAY = 1;
  static constexpr uint8_t LATE = 5;  // a number further back means that the other side has started again

  uint8_t *pixels_{nullptr};  // the picture that comes in
  uint8_t *to_{nullptr};      // the last whole one
  uint8_t *from_{nullptr};    // how the strip looked when that was there
  uint32_t heard_at_{0};
  uint32_t since_{0};
  uint16_t count_{0};
  uint8_t last_{0};
  bool active_{false}, first_{true};
};

/// Which of a chip's five bytes carries which colour.
struct Order {
  uint8_t red, green, blue, warm, cold;
};

static constexpr size_t CHIP_BYTES = 5;
static constexpr uint32_t CHANNEL_MA = 16;  // what one colour of one piece takes at full light (datasheet of the WS2805)

inline void put(uint8_t *chip, const Order &order, uint8_t red, uint8_t green, uint8_t blue, uint8_t warm, uint8_t cold) {
  chip[order.red] = red;
  chip[order.green] = green;
  chip[order.blue] = blue;
  chip[order.warm] = warm;
  chip[order.cold] = cold;
}

/// Dims a whole picture so that it takes no more than `most_ma`, 0 for no limit. Returns what it would have taken.
inline uint32_t limit(uint8_t *chips, size_t bytes, uint32_t most_ma) {
  uint32_t sum = 0;
  for (size_t i = 0; i < bytes; i++)
    sum += chips[i];
  const uint32_t ma = uint64_t(sum) * CHANNEL_MA / 255;
  if (most_ma == 0 || ma <= most_ma)
    return ma;
  const uint32_t share = most_ma * 65536ULL / ma;
  for (size_t i = 0; i < bytes; i++)
    chips[i] = chips[i] * share >> 16;
  return ma;
}

}  // namespace esphome::curtain_studio_strip
