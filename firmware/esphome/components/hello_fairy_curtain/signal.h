#pragma once

#include <atomic>
#include <cstddef>
#include <cstdint>

// The curtain's signal, without anything of the ESP32, so tests/test_curtain_signal.py can run it on a computer.

namespace esphome::hello_fairy_curtain {

static constexpr uint16_t LEDS = 400;
static constexpr size_t COLOR_BYTES = LEDS * 3;
// A picture starts with 00 01. The curtain takes the last bit only when another one follows, hence the byte at the end.
static constexpr size_t HEADER_BYTES = 2;
static constexpr size_t FRAME_BYTES = HEADER_BYTES + COLOR_BYTES + 1;

static constexpr uint32_t STEPS_PER_SECOND = 10000000;  // the times below are in steps of 0.1 us
// One bit: a break in the power, then power. How long the power stays on tells a 1 from a 0: up to 4.4 us is a 0, and from
// 4.9 us it is a 1.
static constexpr uint16_t ZERO_POWER = 25;
static constexpr uint16_t ONE_POWER = 65;
static constexpr uint16_t BREAK = 10;
/// The LEDs give no light at the start of each time with power, and the farther from the cable the light is, the longer. A 1
/// therefore needs a longer break than its share of the time: otherwise the whole curtain is brighter while many 1s are
/// sent, and a picture with one bright side flickers as often as it is sent. Found by eye on the owner's curtain on
/// 2026-12-25, with breaks of 1 us in a 0: a 1 needs 5 to 5.5 us when the light is at strand 7 on average (half white, half
/// red), and 6.7 us at strand 16 (only the five farthest strands lit). In between, this is a straight line.
static constexpr float LOST = 5.96f;
static constexpr float LOST_PER_STRAND = 0.284f;
static constexpr float MIDDLE = 9.5f;
// The curtain takes a picture as finished after 30 us of power. In a longer pause it is brighter, so it flickers.
static constexpr uint32_t PAUSE_US = 50;
static constexpr uint32_t MIN_PAUSE_US = 40;
static constexpr uint32_t MAX_PAUSE_US = 6000;
// The curtain sees a break from 0.35 us. It may last up to 14 us in a 0 and up to 29 us in a 1.
static constexpr uint16_t MIN_BREAK = 5;
static constexpr uint16_t MAX_BREAK = 50;
static constexpr uint16_t MAX_ONE_BREAK = 120;

/// Sends the picture again and again, without a gap. A curtain at rest takes more than twice the current of one that is
/// receiving, and is as much brighter, so a signal that stops makes it flicker and can pull its 5 V down.
///
/// The main loop writes a picture, the chip's interrupt reads it. Each has a buffer of its own, and `waiting_` hands
/// them over.
template<typename Symbol> class Stream {
 public:
  Stream() {
    this->set_break(BREAK);
    this->ones_[0] = this->ones_[1] = symbol_(1, this->one_break_at_(MIDDLE), ONE_POWER);
    this->set_pause(PAUSE_US);
    this->frames_[0][1] = this->frames_[1][1] = 0x01;
  }

  // For the main loop
  /// Whether the last picture is on its way, so there is room for the next one.
  bool ready() const { return !this->waiting_.load(std::memory_order_acquire); }
  /// Where to write the next picture's colours, while ready().
  uint8_t *colors() { return this->frames_[this->front_ ^ 1] + HEADER_BYTES; }
  /// `strand` is where the picture's light is on average, from 0 next to the cable to 19.
  void show(float strand = MIDDLE) {
    this->ones_[this->front_ ^ 1] = symbol_(1, this->one_break_at_(strand), ONE_POWER);
    this->waiting_.store(true, std::memory_order_release);
  }
  /// The time with power between two pictures. It may change while the signal runs: a symbol is written in one piece.
  void set_pause(uint32_t us) {
    this->pause_us_ = us < MIN_PAUSE_US ? MIN_PAUSE_US : us > MAX_PAUSE_US ? MAX_PAUSE_US : us;
    const uint16_t half = this->pause_us_ * (STEPS_PER_SECOND / 1000000) / 2;
    this->pause_ = symbol_(0, half, half);
  }
  uint32_t pause() const { return this->pause_us_; }
  /// How long the power is off in a 0, in steps of 0.1 us. The breaks of the 1s follow with the next picture. Longer breaks give
  /// a diode across the curtain's wires time to take their current (README.md). With shorter ones, more pictures fit into a
  /// second and there is more light.
  void set_break(uint16_t steps) {
    this->break_ = steps < MIN_BREAK ? MIN_BREAK : steps > MAX_BREAK ? MAX_BREAK : steps;
    this->zero_ = symbol_(1, this->break_, ZERO_POWER);
  }
  uint16_t get_break() const { return this->break_; }
  /// How long the power is off in a 1, from the next picture on; 0 for the length at which a 1 gives as much light as a 0 in
  /// the same time, for each picture.
  void set_one_break(uint16_t steps) {
    this->one_break_ = steps == 0 ? 0 : steps < MIN_BREAK ? MIN_BREAK : steps > MAX_ONE_BREAK ? MAX_ONE_BREAK : steps;
  }
  uint16_t get_one_break() const { return this->one_break_; }
  /// How many times a picture was sent.
  uint32_t passes() const { return this->passes_.load(std::memory_order_relaxed); }
  /// Begin with a whole picture. Only while nothing is being sent.
  void restart() {
    this->position_ = 0;
    this->repeating_ = false;
  }

  // For the interrupt
  /// Fill the chip's memory with the next part of the signal. Returns the number of symbols, 0 when fewer than 8 fit.
  __attribute__((always_inline)) inline size_t fill(Symbol *symbols, size_t space) {
    size_t used = 0;
    while (space - used >= 8) {
      const bool whole = this->position_ == FRAME_BYTES;
      // A repeated picture gives way to a new one at once. The LEDs it did not reach keep the same colours anyway.
      const bool cut = !whole && this->repeating_ && this->position_ >= HEADER_BYTES &&
                       (this->position_ - HEADER_BYTES) % 3 == 0 && this->waiting_.load(std::memory_order_acquire);
      if (whole || cut) {
        if (cut)
          symbols[used++] = this->zero_;
        symbols[used++] = this->pause_;
        this->position_ = 0;
        this->repeating_ = !this->waiting_.load(std::memory_order_acquire);
        if (!this->repeating_) {
          this->front_ ^= 1;
          this->waiting_.store(false, std::memory_order_release);
        }
        this->passes_.store(this->passes_.load(std::memory_order_relaxed) + 1, std::memory_order_relaxed);
        continue;
      }
      const uint8_t byte = this->frames_[this->front_][this->position_++];
      for (uint8_t mask = 0x80; mask != 0; mask >>= 1)
        symbols[used++] = (byte & mask) != 0 ? this->ones_[this->front_] : this->zero_;
    }
    return used;
  }

 protected:
  uint16_t one_break_at_(float strand) const {
    if (this->one_break_ != 0)
      return this->one_break_;
    const float lost = LOST + LOST_PER_STRAND * strand;
    return (ONE_POWER - lost) * (this->break_ + ZERO_POWER) / (ZERO_POWER - lost) - ONE_POWER + 0.5f;
  }
  static Symbol symbol_(uint16_t level, uint16_t first, uint16_t second) {
    Symbol symbol{};
    symbol.level0 = level;  // 1 is a break: the output is inverted, so the pin is low and the MOSFET cuts the power
    symbol.duration0 = first;
    symbol.level1 = 0;
    symbol.duration1 = second;
    return symbol;
  }

  Symbol zero_;
  Symbol ones_[2];  // for each of the two pictures
  uint16_t break_{0};
  uint16_t one_break_{0};
  Symbol pause_;
  uint32_t pause_us_{0};
  size_t position_{0};
  bool repeating_{false};
  uint8_t front_{0};
  std::atomic<bool> waiting_{false};
  std::atomic<uint32_t> passes_{0};
  uint8_t frames_[2][FRAME_BYTES]{};
};

}  // namespace esphome::hello_fairy_curtain
