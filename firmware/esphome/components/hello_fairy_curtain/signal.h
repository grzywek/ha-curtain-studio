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
// The curtain takes a picture as finished after 30 us of power. In this pause it takes 1.6 times the current, which pulls
// its 5 V down. A longer pause only makes the curtain flicker.
static constexpr uint32_t PAUSE_US = 50;
static constexpr uint32_t MIN_PAUSE_US = 40;
static constexpr uint32_t MAX_PAUSE_US = 6000;
/// The start of a picture has long breaks, so the curtain takes little current and the 5 V can recover before the first
/// LED's data. Without them, the first LEDs of the owner's curtain stayed dark from 450 mA on, one more for every 50 mA.
/// A break in a 0 may last up to 14 us. The long breaks cover the header and, if that is not enough, some of the first LEDs.
static constexpr uint16_t START_CUT = 100;
static constexpr uint16_t MAX_START_CUT = 140;
static constexpr uint16_t MAX_START_LEDS = 40;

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
    this->set_pause(PAUSE_US);
    this->set_start(START_CUT, 0);
    this->frames_[0][1] = this->frames_[1][1] = 0x01;
  }

  // For the main loop
  /// Whether the last picture is on its way, so there is room for the next one.
  bool ready() const { return !this->waiting_.load(std::memory_order_acquire); }
  /// Where to write the next picture's colours, while ready().
  uint8_t *colors() { return this->frames_[this->front_ ^ 1] + HEADER_BYTES; }
  void show() { this->waiting_.store(true, std::memory_order_release); }
  /// The time with power between two pictures. It may change while the signal runs: a symbol is written in one piece.
  void set_pause(uint32_t us) {
    this->pause_us_ = us < MIN_PAUSE_US ? MIN_PAUSE_US : us > MAX_PAUSE_US ? MAX_PAUSE_US : us;
    const uint16_t half = this->pause_us_ * (STEPS_PER_SECOND / 1000000) / 2;
    this->pause_ = symbol_(0, half, half);
  }
  uint32_t pause() const { return this->pause_us_; }
  /// How long the breaks are at the start of a picture, in steps of 0.1 us, and how many LEDs after the header get them.
  void set_start(uint16_t cut, uint16_t leds) {
    this->start_cut_ = cut > MAX_START_CUT ? MAX_START_CUT : cut;
    this->start_leds_ = leds > MAX_START_LEDS ? MAX_START_LEDS : leds;
    this->start_[0] = symbol_(1, this->start_cut_ > ZERO.cut ? this->start_cut_ : ZERO.cut, ZERO.power);
    this->start_[1] = symbol_(1, this->start_cut_ > ONE.cut ? this->start_cut_ : ONE.cut, ONE.power);
    this->start_bytes_ = HEADER_BYTES + this->start_leds_ * 3;
  }
  uint16_t start_cut() const { return this->start_cut_; }
  uint16_t start_leds() const { return this->start_leds_; }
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
      const Symbol *bits = this->position_ < this->start_bytes_ ? this->start_ : this->bits_;
      const uint8_t byte = this->frames_[this->front_][this->position_++];
      for (uint8_t mask = 0x80; mask != 0; mask >>= 1)
        symbols[used++] = bits[(byte & mask) != 0];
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
  Symbol start_[2];
  size_t start_bytes_{0};
  uint16_t start_cut_{0};
  uint16_t start_leds_{0};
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
