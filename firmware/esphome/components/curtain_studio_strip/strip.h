#pragma once

#ifdef USE_ESP32

#include <memory>

#include <driver/rmt_tx.h>

#include "esphome/components/light/addressable_light.h"
#include "esphome/components/light/channel_colors.h"
#include "esphome/components/socket/socket.h"
#include "esphome/components/web_server_base/web_server_base.h"
#include "esphome/core/helpers.h"
#include "pages.h"
#include "stream.h"

namespace esphome::curtain_studio_strip {

/// A WS2805 strip that is a light in Home Assistant and that Curtain Studio plays as if it hung on WLED. A stream of pictures lies above the light:
/// while one comes in, it is shown instead, also when the light is off, and the light itself stays as it is.
class Strip final : public light::AddressableLight, public AsyncWebHandler {
 public:
  void setup() override;
  void loop() override;
  void dump_config() override;
  float get_setup_priority() const override { return setup_priority::HARDWARE; }

  int32_t size() const override { return this->count_; }
  light::LightTraits get_traits() override;
  void clear_effect_data() override { this->pixels_.clear_effect_data(this->count_); }
  void update_state(light::LightState *state) override;
  void write_state(light::LightState *state) override;
  std::unique_ptr<light::LightTransformer> create_default_transition() override;

  // Pages for Curtain Studio. The web server calls these from a task of its own.
  bool canHandle(AsyncWebServerRequest *request) const override;  // NOLINT(readability-identifier-naming)
  void handleRequest(AsyncWebServerRequest *request) override;    // NOLINT(readability-identifier-naming)

  void set_web_server(web_server_base::WebServerBase *server) { this->web_server_ = server; }
  void set_pin(uint8_t pin) { this->pin_ = pin; }
  void set_rmt_symbols(uint32_t symbols) { this->rmt_symbols_ = symbols; }
  void set_max_current(uint32_t ma) { this->max_current_ = ma; }
  void set_order(uint8_t red, uint8_t green, uint8_t blue, uint8_t warm, uint8_t cold) { this->order_ = {red, green, blue, warm, cold}; }
  void set_white_temperatures(float cold_mireds, float warm_mireds) {
    this->cold_mireds_ = cold_mireds;
    this->warm_mireds_ = warm_mireds;
  }
  void set_led_data(uint8_t *data, uint16_t count) {
    this->count_ = count;
    this->pixels_.set_buffer(data, count);
  }

 protected:
  friend class StripTransition;
  struct White {
    float cold{0}, warm{0};  // before gamma, like all values of a light
  };

  static bool sent_(rmt_channel_handle_t channel, const rmt_tx_done_event_data_t *event, void *self);
  static White white_of_(const light::LightColorValues &values);
  bool ready_();
  void send_();
  void serve_();
  std::unique_ptr<socket::UDPSocket> open_(uint16_t port);
  void receive_(uint32_t now);
  void tell_();

  light::CorrectedBufferColorAccessor pixels_{nullptr, nullptr, {0, 1, 2}, &this->correction_};  // the light's own colours
  White white_;                                                                                  // and its whites, also halfway through a fade
  Stream stream_;
  uint8_t *picture_{nullptr};  // of the stream, at the moment
  uint8_t *chips_{nullptr};    // what goes to the strip
  size_t chip_bytes_{0};
  Order order_{0, 1, 2, 3, 4};

  rmt_channel_handle_t channel_{nullptr};
  rmt_encoder_handle_t encoder_{nullptr};
  volatile bool busy_{false};
  volatile uint32_t sent_at_us_{0};
  uint32_t began_at_{0};
  uint32_t begun_us_{0};
  bool fresh_{true};  // there is something to show that the strip does not have yet

  web_server_base::WebServerBase *web_server_{nullptr};
  std::unique_ptr<socket::UDPSocket> pictures_, ends_;
  HighFrequencyLoopRequester often_;  // the main loop runs every 16 ms otherwise, and a picture would be up to that late
  bool serving_{false}, failed_{false};

  Mutex lock_;  // for `told_`, `live_` and `flow_`, which the web server's task reads
  Light told_;
  bool live_{false};
  Flow flow_, counts_;  // of the last whole second, and of the one that runs
  uint32_t second_at_{0}, last_picture_us_{0};
  uint32_t told_at_{0};

  float cold_mireds_{154}, warm_mireds_{370};
  uint32_t max_current_{0};
  uint32_t rmt_symbols_{0};
  uint16_t count_{0};
  uint8_t pin_{0};
};

/// ESPHome's fade for red, green and blue, together with the whites that it does not know.
class StripTransition final : public light::AddressableLightTransformer {
 public:
  explicit StripTransition(Strip &strip) : AddressableLightTransformer(strip), strip_(strip) {}
  void start() override;
  optional<light::LightColorValues> apply() override;

 protected:
  Strip &strip_;
  Strip::White from_;
};

}  // namespace esphome::curtain_studio_strip

#endif  // USE_ESP32
