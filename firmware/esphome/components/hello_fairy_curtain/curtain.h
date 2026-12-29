#pragma once

#ifdef USE_ESP32

#include <driver/rmt_tx.h>

#include "esphome/components/light/addressable_light.h"
#include "esphome/components/light/channel_colors.h"
#include "levels.h"
#include "server.h"
#include "signal.h"

namespace esphome::hello_fairy_curtain {

/// Sends whole pictures to the curtain. Power and data share its two wires: the pin holds a MOSFET in the return wire
/// open or closed, and short breaks in the power carry the bits (signal.h). The times and the currents come from
/// measurements in https://github.com/wled/WLED/issues/6012.
class HelloFairyCurtain final : public light::AddressableLight {
 public:
  void setup() override;
  void loop() override;
  void dump_config() override;
  void write_state(light::LightState *state) override;
  void update_state(light::LightState *state) override;
  std::unique_ptr<light::LightTransformer> create_default_transition() override;
  float get_setup_priority() const override { return setup_priority::HARDWARE; }

  int32_t size() const override { return LEDS; }
  light::LightTraits get_traits() override { return this->pixels_.channel_colors.traits(); }
  void clear_effect_data() override { this->pixels_.clear_effect_data(LEDS); }

  void set_pin(uint8_t pin) { this->pin_ = pin; }
  void set_rmt(uint32_t symbols, bool use_dma) {
    this->rmt_symbols_ = symbols;
    this->use_dma_ = use_dma;
  }
  // These may change while the curtain is lit (tuning.yaml).
  void set_max_current(uint32_t ma) {
    this->levels_.set_max_current(ma);
    if (this->state_parent_ != nullptr)  // not set yet when the configuration sets the current
      this->schedule_show();
  }
  uint32_t get_max_current() const { return this->levels_.max_current(); }
  void set_boost(float boost) {
    this->levels_.set_boost(boost);
    if (this->state_parent_ != nullptr)
      this->schedule_show();
  }
  float get_boost() const { return this->levels_.boost(); }
  void set_pause(uint32_t us) { this->stream_.set_pause(us); }
  uint32_t get_pause() const { return this->stream_.pause(); }
  void set_break(float us) {
    this->stream_.set_break(us * (STEPS_PER_SECOND / 1000000) + 0.5f);
    if (this->state_parent_ != nullptr)
      this->schedule_show();
  }
  float get_break() const { return this->stream_.get_break() / float(STEPS_PER_SECOND / 1000000); }
  /// 0 for the length that suits each picture
  void set_one_break(float us) {
    this->stream_.set_one_break(us * (STEPS_PER_SECOND / 1000000) + 0.5f);
    if (this->state_parent_ != nullptr)
      this->schedule_show();
  }
  float get_one_break() const { return this->stream_.get_one_break() / float(STEPS_PER_SECOND / 1000000); }
  void set_zero_power(float us) {
    this->stream_.set_zero_power(us * (STEPS_PER_SECOND / 1000000) + 0.5f);
    if (this->state_parent_ != nullptr)
      this->schedule_show();
  }
  float get_zero_power() const { return this->stream_.get_zero_power() / float(STEPS_PER_SECOND / 1000000); }
  void set_one_power(float us) {
    this->stream_.set_one_power(us * (STEPS_PER_SECOND / 1000000) + 0.5f);
    if (this->state_parent_ != nullptr)
      this->schedule_show();
  }
  float get_one_power() const { return this->stream_.get_one_power() / float(STEPS_PER_SECOND / 1000000); }
  void set_feeds(uint8_t feeds) { this->levels_.set_feeds(feeds); }
  /// Memory for pictures that come ahead of their time (playback.h); 0 for none.
  void set_buffer(size_t bytes) { this->buffer_ = bytes; }
  void set_led_data(uint8_t *data) { this->pixels_.set_buffer(data, LEDS); }

 protected:
  friend class CurtainTransition;
  static size_t encode_(const void *data, size_t size, size_t written, size_t space, rmt_symbol_word_t *symbols,
                        bool *done, void *self);
  bool start_();
  void play_();

  light::CorrectedBufferColorAccessor pixels_{nullptr, nullptr, {0, 1, 2}, &this->correction_};
  Levels levels_;
  PictureServer server_;
  size_t buffer_{0};
  float brightness_{0};  // that the pixels have now, also halfway through a fade
  Stream<rmt_symbol_word_t> stream_;
  rmt_channel_handle_t channel_{nullptr};
  rmt_encoder_handle_t encoder_{nullptr};
  uint32_t rmt_symbols_{0};
  uint32_t last_passes_{0};
  uint32_t last_pass_at_{0};
  uint8_t pin_{0};
  bool use_dma_{false};
};

/// ESPHome's fade, which changes the pixels but does not tell how bright they are on the way.
class CurtainTransition final : public light::AddressableLightTransformer {
 public:
  explicit CurtainTransition(HelloFairyCurtain &curtain) : AddressableLightTransformer(curtain), curtain_(curtain) {}
  void start() override;
  optional<light::LightColorValues> apply() override;

 protected:
  HelloFairyCurtain &curtain_;
  float from_{0};
};

}  // namespace esphome::hello_fairy_curtain

#endif  // USE_ESP32
