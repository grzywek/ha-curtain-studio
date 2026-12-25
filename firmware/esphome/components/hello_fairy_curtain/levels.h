#pragma once

#include <algorithm>
#include <cstddef>
#include <cstdint>

#include "signal.h"

// How bright each LED gets, without anything of the ESP32, so tests/test_curtain_levels.py can run it on a computer.

namespace esphome::hello_fairy_curtain {

// Measured on another curtain of this type: 17 mA for an LED all white at level 255, in proportion to the level, and
// 0.13 A for a dark curtain.
static constexpr uint32_t COLOR_UA = 5700;
static constexpr uint32_t DARK_MA = 130;
static constexpr size_t STRANDS = 20;
static constexpr size_t STRAND_BYTES = COLOR_BYTES / STRANDS;
// The first LEDs go dark when the strands far from the cable take too much current. With four 1N4148 at the MOSFET, all LEDs
// were right up to 750 mA with the whole curtain white, 1000 mA with strands 2 to 6 lit and 750 mA with 9 to 13, but only up
// to 400 mA with 16 to 20 (the owner's curtain, 2026-12-25). A strand that counts by the square of its place fits all four. This
// is the mean of 1 to 20 squared, so a curtain lit all over counts as it is.
static constexpr float MEAN_SQUARE = 143.5f;

/// Turns the light's colours into the levels the curtain gets, within the current it may take.
///
/// Without a boost, a colour of 255 becomes the level at which all LEDs in pure red, green or blue take the whole current.
/// Most pictures need less, so the boost makes every LED that many times as bright. A picture that needs more than the whole
/// current is dimmed as a whole. So is one with too much light far from the cable (MEAN_SQUARE). What is left over between two levels decides how many LEDs get the higher one. They
/// are spread over the curtain and always the same, so a slow change passes from LED to LED, and a still picture is still.
class Levels {
 public:
  void set_max_current(uint32_t ma) {
    this->max_current_ = ma;
    // The levels of all LEDs together that this current is enough for
    this->most_ = uint64_t(ma > DARK_MA ? ma - DARK_MA : 0) * 1000 * 255 / COLOR_UA;
    this->update_();
  }
  uint32_t max_current() const { return this->max_current_; }
  void set_boost(float boost) {
    this->boost_ = boost;
    this->update_();
  }
  float boost() const { return this->boost_; }
  /// The level a colour of 255 gets when the picture is not dimmed.
  uint8_t top() const { return (255 * this->full_) >> 16; }

  /// `brightness` (0 to 1) is how much of their full brightness the colours have already lost. The picture gets that share of
  /// the current: otherwise a white curtain would stay as bright until the brightness is down to a fifth. Returns the strand
  /// where the light is on average.
  float render(const uint8_t *colors, uint8_t *levels, float brightness) const {
    uint32_t sum = 0, places = 0, squares = 0;
    for (uint32_t strand = 0; strand < STRANDS; strand++) {
      uint32_t light = 0;
      for (size_t i = 0; i < STRAND_BYTES; i++)
        light += colors[strand * STRAND_BYTES + i];
      sum += light;
      places += light * strand;
      squares += light * (strand + 1) * (strand + 1);
    }
    const uint32_t scale = std::min(this->full_, this->scale_(std::max<uint32_t>(sum, squares / MEAN_SQUARE), brightness));
    for (size_t i = 0; i < COLOR_BYTES; i++)
      levels[i] = (colors[i] * scale + (uint32_t(threshold_(i / 3, i % 3)) << 8)) >> 16;
    return sum == 0 ? MIDDLE : float(places) / sum;
  }

 protected:
  void update_() { this->full_ = std::min<float>(65536, this->scale_(LEDS * 255) * this->boost_); }
  /// How much of a level one step of a colour is, in 1/65536, so that a picture with this sum takes the whole current.
  uint32_t scale_(uint32_t sum, float share = 1) const {
    return sum == 0 ? 65536 : uint32_t(std::min<float>(65536, this->most_ * share * 65536 / sum));
  }
  /// 193/256 and 146/256 spread the LEDs evenly for any share (the R2 sequence). The three colours change on different LEDs.
  static uint8_t threshold_(size_t led, size_t color) { return (led / 20) * 193 + (led % 20) * 146 + color * 85; }

  uint32_t max_current_{0};
  float boost_{1};
  uint64_t most_{0};
  uint32_t full_{0};
};

}  // namespace esphome::hello_fairy_curtain
