#include "curtain.h"

#ifdef USE_ESP32

#include <esp_attr.h>

#include "esphome/core/hal.h"
#include "esphome/core/log.h"

namespace esphome::hello_fairy_curtain {

static const char *const TAG = "hello_fairy_curtain";

// A picture takes 40 to 100 ms. Without one for this long, the signal has stopped.
static constexpr uint32_t STOPPED_MS = 500;

// The effect that takes pictures from the network (curtain.yaml). Pictures that came ahead of their time play under the same one.
static constexpr const char *PICTURES_EFFECT = "Curtain Studio";

size_t IRAM_ATTR HelloFairyCurtain::encode_(const void *data, size_t size, size_t written, size_t space,
                                            rmt_symbol_word_t *symbols, bool *done, void *self) {
  // `done` stays false: the signal has no end.
  return static_cast<HelloFairyCurtain *>(self)->stream_.fill(symbols, space);
}

void HelloFairyCurtain::setup() {
  rmt_tx_channel_config_t channel{};
  channel.gpio_num = static_cast<gpio_num_t>(this->pin_);
  channel.clk_src = RMT_CLK_SRC_DEFAULT;
  channel.resolution_hz = STEPS_PER_SECOND;
  channel.mem_block_symbols = this->rmt_symbols_;
  channel.trans_queue_depth = 1;
  channel.flags.invert_out = true;  // at rest the pin is high, and the curtain has power
  channel.flags.with_dma = this->use_dma_;
  if (!this->setup_check(rmt_new_tx_channel(&channel, &this->channel_) == ESP_OK, LOG_STR("No RMT channel")))
    return;

  rmt_simple_encoder_config_t encoder{};
  encoder.callback = HelloFairyCurtain::encode_;
  encoder.arg = this;
  encoder.min_chunk_size = 8;
  if (!this->setup_check(rmt_new_simple_encoder(&encoder, &this->encoder_) == ESP_OK && this->start_(),
                         LOG_STR("RMT setup failed")))
    return;

  this->accessor_ = &this->pixels_;

  // Without it, the curtain still takes pictures one by one.
  if (this->buffer_ > 0 && !this->server_.setup(this->buffer_))
    this->buffer_ = 0;
}

void HelloFairyCurtain::play_() {
  if (this->buffer_ == 0 || this->state_parent_ == nullptr)
    return;
  const bool active = this->state_parent_->remote_values.is_on() && this->state_parent_->get_effect_name() == PICTURES_EFFECT;
  const uint8_t *picture = this->server_.loop(active);
  if (picture == nullptr)
    return;
  for (int32_t led = 0; led < LEDS; led++, picture += 3)
    (*this)[led].set(Color(picture[0], picture[1], picture[2]));
  this->schedule_show();
}

bool HelloFairyCurtain::start_() {
  this->last_pass_at_ = millis();
  this->stream_.restart();
  const rmt_transmit_config_t config{};
  // The driver wants to be given data; the encoder takes the pictures from the stream instead.
  return rmt_enable(this->channel_) == ESP_OK &&
         rmt_transmit(this->channel_, this->encoder_, &this->stream_, sizeof(this->stream_), &config) == ESP_OK;
}

void HelloFairyCurtain::loop() {
  this->play_();
  const uint32_t passes = this->stream_.passes();
  const uint32_t now = millis();
  if (passes != this->last_passes_) {
    this->last_passes_ = passes;
    this->last_pass_at_ = now;
    return;
  }
  if (now - this->last_pass_at_ < STOPPED_MS)
    return;
  // Writing to the flash can hold the interrupt back for so long that the chip runs out of data.
  ESP_LOGW(TAG, "The signal stopped; starting it again");
  if (rmt_disable(this->channel_) != ESP_OK || !this->start_()) {
    ESP_LOGE(TAG, "The signal did not start");
    this->status_set_warning(LOG_STR("The signal did not start"));
    return;
  }
  this->status_clear_warning();
}

void HelloFairyCurtain::write_state(light::LightState *state) {
  // Until the last picture is on its way there is no room for another; the next try takes the newest colours.
  if (!this->stream_.ready()) {
    this->schedule_show();
    return;
  }
  this->mark_shown_();
  this->stream_.show(this->levels_.render(this->pixels_.color_data, this->stream_.colors(), this->brightness_));
}

static float brightness_of(const light::LightColorValues &values) { return values.get_brightness() * values.get_state(); }

void HelloFairyCurtain::update_state(light::LightState *state) {
  this->brightness_ = brightness_of(state->current_values);
  AddressableLight::update_state(state);
}

std::unique_ptr<light::LightTransformer> HelloFairyCurtain::create_default_transition() {
  return make_unique<CurtainTransition>(*this);
}

void CurtainTransition::start() {
  // A fade that interrupts another one starts from where that one was, which the state does not know.
  this->from_ = this->curtain_.brightness_;
  AddressableLightTransformer::start();
}

optional<light::LightColorValues> CurtainTransition::apply() {
  const float to = brightness_of(this->get_target_values());
  this->curtain_.brightness_ = this->from_ + (to - this->from_) * smoothed_progress(this->get_progress_());
  return AddressableLightTransformer::apply();
}

void HelloFairyCurtain::dump_config() {
  ESP_LOGCONFIG(TAG,
                "Hello Fairy curtain:\n"
                "  Pin: %u\n"
                "  LEDs: %u\n"
                "  Highest level: %u of 255\n"
                "  Pause: %u us\n"
                "  Breaks: %.1f us, in a 1 %.1f us (0: set for each picture)\n"
                "  Power: %.1f us in a 0, %.1f us in a 1\n"
                "  Ends with power: %u\n"
                "  Memory for pictures ahead of time: %u bytes",
                this->pin_, LEDS, this->levels_.top(), static_cast<unsigned>(this->stream_.pause()), this->get_break(),
                this->get_one_break(), this->get_zero_power(), this->get_one_power(), this->levels_.feeds(),
                static_cast<unsigned>(this->buffer_));
}

}  // namespace esphome::hello_fairy_curtain

#endif  // USE_ESP32
