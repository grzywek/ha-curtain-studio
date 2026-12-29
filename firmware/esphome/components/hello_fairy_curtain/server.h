#pragma once

#ifdef USE_ESP32

#include <memory>

#include <miniz.h>

#include "esphome/components/socket/socket.h"
#include "esphome/core/helpers.h"
#include "playback.h"

namespace esphome::hello_fairy_curtain {

/// Takes a song's pictures ahead of time from Curtain Studio (playback.h). One connection at a time: a new one takes the place of the old one, because
/// the board can learn late that the other side is gone.
class PictureServer {
 public:
  /// `size` is the memory for packed pictures. It takes 30 kB more to unpack them.
  bool setup(size_t size);
  /// `active`: the light runs the effect for pictures. Without it, nothing plays. Returns the picture to show now, or nullptr.
  const uint8_t *loop(bool active);
  size_t size() const { return this->playback_.size(); }
  bool listening() const { return this->listener_ != nullptr; }

 protected:
  static bool unpack_(void *self, const uint8_t *data, size_t length, const uint8_t *rest, size_t rest_length, uint8_t *to, size_t size);
  void listen_();
  void accept_();
  void read_();
  void answer_(bool active);
  bool send_(uint8_t kind, const uint8_t *body, size_t length);
  void close_(const char *why);

  Playback playback_;
  std::unique_ptr<socket::ListenSocket> listener_;
  std::unique_ptr<socket::Socket> client_;
  tinfl_decompressor *unpacker_{nullptr};
  HighFrequencyLoopRequester often_;  // the main loop runs every 16 ms otherwise, and a picture would be up to that late
  uint32_t told_at_{0};
  bool failed_{false};
};

}  // namespace esphome::hello_fairy_curtain

#endif  // USE_ESP32
