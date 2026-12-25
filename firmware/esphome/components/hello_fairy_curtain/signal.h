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
/// One bit: a break in the power, then power. How long the power stays on tells a 1 from a 0: up to 4.4 us is a 0, and
/// from 4.9 us it is a 1. The LEDs get current only while the power is on, so both bits have it on for the same share
/// of their time (62.5 %). Otherwise the whole curtain would flicker with the picture's data.
struct Bit {
  uint16_t cut;
  uint16_t power;
};
static constexpr Bit ZERO{15, 25};
static constexpr Bit ONE{39, 65};
static_assert(ZERO.cut * ONE.power == ONE.cut * ZERO.power, "both bits must be on for the same share of their time");
/// The first LEDs of a picture get a 1 that is almost twice as long. On the owner's curtain the first three read a 1 as a
/// 0: they stayed dark or flickered. Their data follows the pause, in which the curtain takes more current, so the 5 V is
/// probably still recovering. A 1 may last up to 17.6 us.
static constexpr Bit FIRST_ONE{72, 120};
static constexpr size_t FIRST_BYTES = HEADER_BYTES + 12 * 3;
static_assert(ZERO.cut * FIRST_ONE.power == FIRST_ONE.cut * ZERO.power, "and so must the first ones");
// The curtain takes a picture as finished after 30 us of power.
static constexpr uint16_t PAUSE = 500;

/// Sends the picture again and again, without a gap. A curtain at rest takes more than twice the current of one that is
/// receiving, and is as much brighter, so a signal that stops makes it flicker and can pull its 5 V down.
///
/// The main loop writes a picture, the chip's interrupt reads it. Each has a buffer of its own, and `waiting_` hands
/// them over.
template<typename Symbol> class Stream {
 public:
  Stream() {
    this->bits_[0] = symbol_(1, ZERO.cut, ZERO.power);
    this->bits_[1] = symbol_(1, ONE.cut, ONE.power);
    this->first_one_ = symbol_(1, FIRST_ONE.cut, FIRST_ONE.power);
    this->pause_ = symbol_(0, PAUSE / 2, PAUSE / 2);
    this->frames_[0][1] = this->frames_[1][1] = 0x01;
  }

  // For the main loop
  /// Whether the last picture is on its way, so there is room for the next one.
  bool ready() const { return !this->waiting_.load(std::memory_order_acquire); }
  /// Where to write the next picture's colours, while ready().
  uint8_t *colors() { return this->frames_[this->front_ ^ 1] + HEADER_BYTES; }
  void show() { this->waiting_.store(true, std::memory_order_release); }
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
          symbols[used++] = this->bits_[0];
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
      const Symbol &one = this->position_ < FIRST_BYTES ? this->first_one_ : this->bits_[1];
      const uint8_t byte = this->frames_[this->front_][this->position_++];
      for (uint8_t mask = 0x80; mask != 0; mask >>= 1)
        symbols[used++] = (byte & mask) != 0 ? one : this->bits_[0];
    }
    return used;
  }

 protected:
  static Symbol symbol_(uint16_t level, uint16_t first, uint16_t second) {
    Symbol symbol{};
    symbol.level0 = level;  // 1 is a break: the output is inverted, so the pin is low and the MOSFET cuts the power
    symbol.duration0 = first;
    symbol.level1 = 0;
    symbol.duration1 = second;
    return symbol;
  }

  Symbol bits_[2];
  Symbol first_one_;
  Symbol pause_;
  size_t position_{0};
  bool repeating_{false};
  uint8_t front_{0};
  std::atomic<bool> waiting_{false};
  std::atomic<uint32_t> passes_{0};
  uint8_t frames_[2][FRAME_BYTES]{};
};

}  // namespace esphome::hello_fairy_curtain
