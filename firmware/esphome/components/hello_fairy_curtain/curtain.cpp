#include "curtain.h"

#ifdef USE_ESP32

#include <cstring>

#include <esp_attr.h>
#include <esp_timer.h>

#include "esphome/core/log.h"

namespace esphome::hello_fairy_curtain {

static const char *const TAG = "hello_fairy_curtain";

// Times in steps of 0.1 us. A 0 is read up to 4.4 us of power and a 1 from 4.9 us, so both are well inside.
static constexpr uint32_t STEPS_PER_SECOND = 10000000;
static constexpr uint16_t BREAK = 15;
static constexpr uint16_t POWER_ZERO = 25;
static constexpr uint16_t POWER_ONE = 80;
// The curtain takes a picture as finished after 30 us of power.
static constexpr uint32_t PAUSE_US = 50;

static rmt_symbol_word_t bit(uint16_t power) {
  rmt_symbol_word_t symbol{};
  symbol.level0 = 1;  // a break: the output is inverted, so the pin is low and the MOSFET cuts the power
  symbol.duration0 = BREAK;
  symbol.level1 = 0;
  symbol.duration1 = power;
  return symbol;
}

void HelloFairyCurtain::setup() {
  this->frame_[1] = 0x01;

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

  rmt_bytes_encoder_config_t encoder{};
  encoder.bit0 = bit(POWER_ZERO);
  encoder.bit1 = bit(POWER_ONE);
  encoder.flags.msb_first = true;
  rmt_tx_event_callbacks_t callbacks{};
  callbacks.on_trans_done = HelloFairyCurtain::sent_;
  if (!this->setup_check(rmt_new_bytes_encoder(&encoder, &this->encoder_) == ESP_OK &&
                             rmt_tx_register_event_callbacks(this->channel_, &callbacks, this) == ESP_OK &&
                             rmt_enable(this->channel_) == ESP_OK,
                         LOG_STR("RMT setup failed")))
    return;

  this->accessor_ = &this->pixels_;
}

bool IRAM_ATTR HelloFairyCurtain::sent_(rmt_channel_handle_t channel, const rmt_tx_done_event_data_t *event, void *self) {
  auto *curtain = static_cast<HelloFairyCurtain *>(self);
  curtain->sent_at_ = static_cast<uint32_t>(esp_timer_get_time());
  curtain->sending_ = false;
  return false;
}

void HelloFairyCurtain::write_state(light::LightState *state) {
  // A picture takes 40 to 90 ms. The next one waits for it, and always shows the newest colours.
  if (this->sending_ || static_cast<uint32_t>(esp_timer_get_time()) - this->sent_at_ < PAUSE_US) {
    this->schedule_show();
    return;
  }
  this->mark_shown_();
  memcpy(this->frame_ + 2, this->pixels_.color_data, COLOR_BYTES);

  const rmt_transmit_config_t config{};
  this->sending_ = true;
  const esp_err_t error = rmt_transmit(this->channel_, this->encoder_, this->frame_, FRAME_BYTES, &config);
  if (error != ESP_OK) {
    this->sending_ = false;
    ESP_LOGE(TAG, "Sending a picture failed: %s", esp_err_to_name(error));
    this->status_set_warning(LOG_STR("Sending a picture failed"));
    this->schedule_show();
    return;
  }
  this->status_clear_warning();
}

void HelloFairyCurtain::dump_config() {
  ESP_LOGCONFIG(TAG,
                "Hello Fairy curtain:\n"
                "  Pin: %u\n"
                "  LEDs: %u",
                this->pin_, LEDS);
}

}  // namespace esphome::hello_fairy_curtain

#endif  // USE_ESP32
