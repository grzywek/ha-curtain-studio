#include "strip.h"

#ifdef USE_ESP32

#include <cerrno>
#include <cmath>

#include <esp_attr.h>
#include <esp_timer.h>

#include "esphome/components/network/util.h"
#include "esphome/core/application.h"
#include "esphome/core/hal.h"
#include "esphome/core/log.h"

namespace esphome::curtain_studio_strip {

static const char *const TAG = "curtain_studio_strip";

// The chip's datasheet allows 220 to 380 ns for the pulse of a 0 and 580 to 1000 ns for all other times, with at least 1250 ns for a bit and a pause of
// more than 280 us between two pictures. These lie well inside, and the owner's strip has run with them (2026-12-30).
static constexpr uint32_t STEPS_PER_SECOND = 40000000;  // of 25 ns
static constexpr uint16_t ZERO_HIGH = 12, ZERO_LOW = 39, ONE_HIGH = 32, ONE_LOW = 32;
static constexpr uint32_t PAUSE_US = 300;

static constexpr uint32_t STEP_US = 8000;  // between two steps of the way from one picture to the next: 125 a second

static constexpr uint32_t STUCK_MS = 200;  // a picture for 1000 pieces takes 64 ms
static constexpr uint32_t TELL_EVERY_MS = 100;
static constexpr int PACKETS_AT_ONCE = 8;  // the rest waits for the next loop, so nothing else on the board is late

void Strip::setup() {
  RAMAllocator<uint8_t> memory(RAMAllocator<uint8_t>::PREFER_INTERNAL);
  this->chip_bytes_ = size_t(this->count_) * CHIP_BYTES;
  this->chips_ = memory.allocate(this->chip_bytes_);
  this->picture_ = memory.allocate(size_t(this->count_) * Stream::PIXEL_BYTES);
  uint8_t *pictures = memory.allocate(size_t(this->count_) * Stream::BYTES);
  if (!this->setup_check(this->chips_ != nullptr && this->picture_ != nullptr && pictures != nullptr, LOG_STR("Not enough memory")))
    return;
  this->stream_.begin(pictures, this->count_);

  rmt_tx_channel_config_t channel{};
  channel.gpio_num = static_cast<gpio_num_t>(this->pin_);
  channel.clk_src = RMT_CLK_SRC_DEFAULT;
  channel.resolution_hz = STEPS_PER_SECOND;
  channel.mem_block_symbols = this->rmt_symbols_;
  channel.trans_queue_depth = 1;
  // The chip refills its memory in an interrupt. Behind the Wi-Fi's it could come too late, and the strip would flash.
  channel.intr_priority = 3;
  if (!this->setup_check(rmt_new_tx_channel(&channel, &this->channel_) == ESP_OK, LOG_STR("No RMT channel")))
    return;

  rmt_bytes_encoder_config_t encoder{};
  encoder.bit0.level0 = encoder.bit1.level0 = 1;
  encoder.bit0.duration0 = ZERO_HIGH;
  encoder.bit0.duration1 = ZERO_LOW;
  encoder.bit1.duration0 = ONE_HIGH;
  encoder.bit1.duration1 = ONE_LOW;
  encoder.flags.msb_first = 1;
  rmt_tx_event_callbacks_t events{};
  events.on_trans_done = Strip::sent_;
  if (!this->setup_check(rmt_new_bytes_encoder(&encoder, &this->encoder_) == ESP_OK &&
                             rmt_tx_register_event_callbacks(this->channel_, &events, this) == ESP_OK && rmt_enable(this->channel_) == ESP_OK,
                         LOG_STR("RMT setup failed")))
    return;

  this->accessor_ = &this->pixels_;
}

// ---------------------------------------------------------------- the light
light::LightTraits Strip::get_traits() {
  light::LightTraits traits;
  traits.set_supported_color_modes({light::ColorMode::RGB, light::ColorMode::COLD_WARM_WHITE});
  traits.set_min_mireds(this->cold_mireds_);
  traits.set_max_mireds(this->warm_mireds_);
  return traits;
}

static bool has_colour(const light::LightColorValues &values) { return values.get_color_mode() & light::ColorCapability::RGB; }

Strip::White Strip::white_of_(const light::LightColorValues &values) {
  White white;
  values.as_cwww(&white.cold, &white.warm);  // none in a colour
  return white;
}

void Strip::update_state(light::LightState *state) {
  this->white_ = white_of_(state->current_values);
  AddressableLight::update_state(state);
  // The values of a white still carry the last colour.
  if (!this->is_effect_active() && !has_colour(state->current_values))
    this->all() = Color::BLACK;
}

void Strip::write_state(light::LightState *state) {
  this->mark_shown_();
  this->fresh_ = true;
}

std::unique_ptr<light::LightTransformer> Strip::create_default_transition() { return make_unique<StripTransition>(*this); }

void StripTransition::start() {
  // A fade that interrupts another one starts from where that one was. An effect shows no white.
  this->from_ = this->strip_.is_effect_active() ? Strip::White{} : this->strip_.white_;
  AddressableLightTransformer::start();
  if (!has_colour(this->get_target_values()))
    this->target_color_ = Color::BLACK;
}

optional<light::LightColorValues> StripTransition::apply() {
  const Strip::White to = Strip::white_of_(this->get_target_values());
  const float progress = smoothed_progress(this->get_progress_());
  this->strip_.white_.cold = std::lerp(this->from_.cold, to.cold, progress);
  this->strip_.white_.warm = std::lerp(this->from_.warm, to.warm, progress);
  this->strip_.schedule_show();
  return AddressableLightTransformer::apply();
}

// ---------------------------------------------------------------- to the strip
bool IRAM_ATTR Strip::sent_(rmt_channel_handle_t channel, const rmt_tx_done_event_data_t *event, void *self) {
  auto *strip = static_cast<Strip *>(self);
  strip->sent_at_us_ = static_cast<uint32_t>(esp_timer_get_time());
  strip->busy_ = false;
  return false;
}

bool Strip::ready_() {
  if (!this->busy_)
    return static_cast<uint32_t>(esp_timer_get_time()) - this->sent_at_us_ >= PAUSE_US;
  if (millis() - this->began_at_ < STUCK_MS)
    return false;
  ESP_LOGW(TAG, "A picture did not get through; starting the output again");
  this->busy_ = false;
  if (rmt_disable(this->channel_) != ESP_OK || rmt_enable(this->channel_) != ESP_OK)
    this->status_set_warning(LOG_STR("The output did not start again"));
  return true;
}

void Strip::send_() {
  uint8_t *chip = this->chips_;
  const uint32_t us = micros();
  bool more = false;
  if (this->stream_.active()) {
    this->stream_.picture(this->picture_, us);
    more = !this->stream_.settled(us);
    this->counts_.shown++;
    // WLED shares the white between both kinds of white LEDs, with full light from each (its setting "CCT additive blending" at 100 %).
    for (uint16_t i = 0; i < this->count_; i++, chip += CHIP_BYTES) {
      const uint8_t *from = this->picture_ + size_t(i) * Stream::PIXEL_BYTES;
      put(chip, this->order_, from[0], from[1], from[2], from[3], from[3]);
    }
  } else {
    uint8_t warm = 0, cold = 0;
    if (!this->is_effect_active() && this->state_parent_ != nullptr) {
      warm = light::to_uint8_scale(this->state_parent_->gamma_correct_lut(this->white_.warm));
      cold = light::to_uint8_scale(this->state_parent_->gamma_correct_lut(this->white_.cold));
    }
    for (uint16_t i = 0; i < this->count_; i++, chip += CHIP_BYTES) {
      const Color colour = (*this)[i].get_raw();
      put(chip, this->order_, colour.red, colour.green, colour.blue, warm, cold);
    }
  }
  limit(this->chips_, this->chip_bytes_, this->max_current_);
  this->fresh_ = more;
  this->begun_us_ = us;
  this->busy_ = true;
  this->began_at_ = millis();
  const rmt_transmit_config_t config{};
  if (rmt_transmit(this->channel_, this->encoder_, this->chips_, this->chip_bytes_, &config) == ESP_OK) {
    this->status_clear_warning();
    return;
  }
  this->busy_ = false;
  this->status_set_warning(LOG_STR("A picture could not be sent"));
}

// ---------------------------------------------------------------- Curtain Studio
void Strip::loop() {
  const uint32_t now = App.get_loop_component_start_time();
  if (!this->serving_ && !this->failed_ && network::is_connected())
    this->serve_();
  this->receive_(now);
  if (this->stream_.fell_silent(now)) {
    ESP_LOGD(TAG, "The pictures stopped without an end");
    this->fresh_ = true;
  }
  this->often_.set(this->stream_.active());
  if (now - this->told_at_ >= TELL_EVERY_MS) {
    this->told_at_ = now;
    this->tell_();
  }
  if (this->fresh_ && this->ready_() && (!this->stream_.active() || micros() - this->begun_us_ >= STEP_US))
    this->send_();
}

void Strip::serve_() {
  this->pictures_ = this->open_(DDP_PORT);
  this->ends_ = this->open_(WLED_PORT);
  if (this->pictures_ == nullptr || this->ends_ == nullptr) {
    this->failed_ = true;
    this->status_set_error(LOG_STR("The network ports for Curtain Studio could not be opened"));
    return;
  }
  this->web_server_->init();
  this->web_server_->add_handler_without_auth(this);  // they only tell what the light does, as WLED's do
  this->serving_ = true;
}

std::unique_ptr<socket::UDPSocket> Strip::open_(uint16_t port) {
  auto opened = socket::socket_ip_udp(IPPROTO_IP);
  sockaddr_storage address{};
  const socklen_t length = socket::set_sockaddr_any(reinterpret_cast<sockaddr *>(&address), sizeof(address), port);
  if (opened == nullptr || length == 0 || opened->setblocking(false) != 0 || opened->bind(reinterpret_cast<sockaddr *>(&address), length) != 0) {
    ESP_LOGE(TAG, "Port %u could not be opened: errno %d", static_cast<unsigned>(port), errno);
    return nullptr;
  }
  return opened;
}

void Strip::receive_(uint32_t now) {
  if (!this->serving_)
    return;
  uint8_t packet[PACKET_BYTES];
  for (int n = 0; n < PACKETS_AT_ONCE; n++) {
    const ssize_t length = this->pictures_->read(packet, sizeof(packet));
    if (length <= 0)
      break;
    const uint32_t us = micros();
    const bool goes_on = this->stream_.active();
    if (!this->stream_.take(packet, length, now, us))
      continue;
    this->fresh_ = true;
    this->counts_.came++;
    if (goes_on)
      this->counts_.longest = std::max<uint32_t>(this->counts_.longest, std::min<uint32_t>((us - this->last_picture_us_) / 1000, UINT16_MAX));
    this->last_picture_us_ = us;
  }
  for (int n = 0; n < PACKETS_AT_ONCE; n++) {
    const ssize_t length = this->ends_->read(packet, sizeof(packet));
    if (length <= 0)
      break;
    if (this->stream_.end(packet, length))
      this->fresh_ = true;
  }
}

void Strip::tell_() {
  if (this->state_parent_ == nullptr)
    return;
  const auto &values = this->state_parent_->remote_values;  // where a fade goes, so that it does not look like many changes
  const White white = white_of_(values);
  const float level = std::max(white.cold, white.warm);
  Light light;
  light.on = values.is_on();
  light.brightness = light::to_uint8_scale(values.get_brightness());
  if (has_colour(values)) {
    light.red = light::to_uint8_scale(values.get_color_brightness() * values.get_red());
    light.green = light::to_uint8_scale(values.get_color_brightness() * values.get_green());
    light.blue = light::to_uint8_scale(values.get_color_brightness() * values.get_blue());
  } else {
    light.white = 255;
    if (level > 0)
      light.cold = light::to_uint8_scale((1.0f + (white.cold - white.warm) / level) / 2);
  }
  light.effect = this->state_parent_->get_current_effect_index();
  const uint32_t now = millis();
  const bool whole = now - this->second_at_ >= 1000;
  LockGuard guard(this->lock_);
  this->told_ = light;
  this->live_ = this->stream_.active();
  if (whole) {
    this->second_at_ = now;
    this->flow_ = this->counts_;
    this->counts_ = {};
  }
}

bool Strip::canHandle(AsyncWebServerRequest *request) const {
  char url[AsyncWebServerRequest::URL_BUF_SIZE];
  const StringRef path = request->url_to(url);
  return request->method() == HTTP_GET && (path == STATE_PAGE || path == INFO_PAGE || path == CONFIG_PAGE);
}

void Strip::handleRequest(AsyncWebServerRequest *request) {
  char url[AsyncWebServerRequest::URL_BUF_SIZE];
  const StringRef path = request->url_to(url);
  Light light;
  Flow flow;
  bool live;
  {
    LockGuard guard(this->lock_);
    light = this->told_;
    flow = this->flow_;
    live = this->live_;
  }
  char page[PAGE_BYTES];
  if (path == STATE_PAGE) {
    state_page(page, sizeof(page), light, this->count_);
  } else if (path == INFO_PAGE) {
    info_page(page, sizeof(page), App.get_name().c_str(), this->count_, esp_timer_get_time() / 1000000, live, flow);
  } else {
    config_page(page, sizeof(page), this->count_, this->max_current_);
  }
  request->send(200, "application/json", page);
}

void Strip::dump_config() {
  ESP_LOGCONFIG(TAG,
                "Strip for Curtain Studio:\n"
                "  Pin: %u\n"
                "  Pieces: %u\n"
                "  Current: at most %u mA\n"
                "  Pictures from the network: %s",
                this->pin_, this->count_, static_cast<unsigned>(this->max_current_), this->failed_ ? "no" : "yes");
}

}  // namespace esphome::curtain_studio_strip

#endif  // USE_ESP32
