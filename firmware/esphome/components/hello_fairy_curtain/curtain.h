#pragma once

#ifdef USE_ESP32

#include <driver/rmt_tx.h>

#include "esphome/components/light/addressable_light.h"
#include "esphome/components/light/channel_colors.h"

namespace esphome::hello_fairy_curtain {

static constexpr uint16_t LEDS = 400;
static constexpr size_t COLOR_BYTES = LEDS * 3;
// A picture starts with 00 01. The curtain takes the last bit only when another one follows, hence the byte at the end.
static constexpr size_t FRAME_BYTES = 2 + COLOR_BYTES + 1;

/// Sends whole pictures to the curtain. Power and data share its two wires: the pin holds a MOSFET in the return wire
/// open or closed, and short breaks in the power carry the bits. How long the power stays on after a break tells a 1
/// from a 0. The times come from measurements in https://github.com/wled/WLED/issues/6012.
class HelloFairyCurtain final : public light::AddressableLight {
 public:
  void setup() override;
  void dump_config() override;
  void write_state(light::LightState *state) override;
  float get_setup_priority() const override { return setup_priority::HARDWARE; }

  int32_t size() const override { return LEDS; }
  light::LightTraits get_traits() override { return this->pixels_.channel_colors.traits(); }
  void clear_effect_data() override { this->pixels_.clear_effect_data(LEDS); }

  void set_pin(uint8_t pin) { this->pin_ = pin; }
  void set_rmt(uint32_t symbols, bool use_dma) {
    this->rmt_symbols_ = symbols;
    this->use_dma_ = use_dma;
  }
  void set_led_data(uint8_t *data) { this->pixels_.set_buffer(data, LEDS); }

 protected:
  static bool sent_(rmt_channel_handle_t channel, const rmt_tx_done_event_data_t *event, void *self);

  light::CorrectedBufferColorAccessor pixels_{nullptr, nullptr, {0, 1, 2}, &this->correction_};
  rmt_channel_handle_t channel_{nullptr};
  rmt_encoder_handle_t encoder_{nullptr};
  uint32_t rmt_symbols_{0};
  uint8_t pin_{0};
  bool use_dma_{false};
  volatile bool sending_{false};
  volatile uint32_t sent_at_{0};
  uint8_t frame_[FRAME_BYTES]{};
};

}  // namespace esphome::hello_fairy_curtain

#endif  // USE_ESP32
