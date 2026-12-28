#include "server.h"

#ifdef USE_ESP32

#include <cerrno>

#include <esp_timer.h>

#include "esphome/core/application.h"
#include "esphome/core/hal.h"
#include "esphome/core/log.h"

namespace esphome::hello_fairy_curtain {

static const char *const TAG = "hello_fairy_curtain.server";

static constexpr uint32_t TELL_EVERY_MS = 500;
static constexpr size_t READ_AT_ONCE = 1460;
static constexpr int READS_AT_ONCE = 3;  // the rest waits for the next loop, so nothing else on the board is late

bool PictureServer::setup(size_t size) {
  RAMAllocator<uint8_t> memory;
  RAMAllocator<uint8_t> fast(RAMAllocator<uint8_t>::PREFER_INTERNAL);
  uint8_t *buffer = memory.allocate(size);
  uint8_t *pictures = fast.allocate(PART_BYTES);
  auto *unpacker = reinterpret_cast<tinfl_decompressor *>(fast.allocate(sizeof(tinfl_decompressor)));
  if (buffer == nullptr || pictures == nullptr || unpacker == nullptr) {
    ESP_LOGE(TAG, "Not enough memory for a buffer of %u bytes", static_cast<unsigned>(size));
    memory.deallocate(buffer, size);
    fast.deallocate(pictures, PART_BYTES);
    fast.deallocate(reinterpret_cast<uint8_t *>(unpacker), sizeof(tinfl_decompressor));
    return false;
  }
  this->unpacker_ = unpacker;
  this->playback_.begin(buffer, size, pictures, PictureServer::unpack_, this);
  return true;
}

bool PictureServer::unpack_(void *self, const uint8_t *data, size_t length, const uint8_t *rest, size_t rest_length, uint8_t *to, size_t size) {
  tinfl_decompressor *unpacker = static_cast<PictureServer *>(self)->unpacker_;
  tinfl_init(unpacker);
  size_t done = 0;
  const uint32_t flags = TINFL_FLAG_PARSE_ZLIB_HEADER | TINFL_FLAG_USING_NON_WRAPPING_OUTPUT_BUF;
  size_t in = length, out = size;
  tinfl_status status = tinfl_decompress(unpacker, data, &in, to, to, &out, flags | (rest_length > 0 ? TINFL_FLAG_HAS_MORE_INPUT : 0));
  done += out;
  if (status == TINFL_STATUS_NEEDS_MORE_INPUT && rest_length > 0) {
    in = rest_length;
    out = size - done;
    status = tinfl_decompress(unpacker, rest, &in, to, to + done, &out, flags);
    done += out;
  }
  if (status < TINFL_STATUS_DONE || done != size) {
    ESP_LOGW(TAG, "Pictures could not be unpacked: %d, %u of %u bytes", static_cast<int>(status), static_cast<unsigned>(done),
             static_cast<unsigned>(size));
    return false;
  }
  return true;
}

void PictureServer::listen_() {
  auto listener = socket::socket_ip_loop_monitored(SOCK_STREAM, 0);
  sockaddr_storage address{};
  const socklen_t length = socket::set_sockaddr_any(reinterpret_cast<sockaddr *>(&address), sizeof(address), PLAYBACK_PORT);
  int again = 1;
  if (listener != nullptr)
    listener->setsockopt(SOL_SOCKET, SO_REUSEADDR, &again, sizeof(again));
  if (listener == nullptr || length == 0 || listener->setblocking(false) != 0 ||
      listener->bind(reinterpret_cast<sockaddr *>(&address), length) != 0 || listener->listen(1) != 0) {
    ESP_LOGE(TAG, "Port %u could not be opened: errno %d", static_cast<unsigned>(PLAYBACK_PORT), errno);
    this->failed_ = true;
    return;
  }
  this->listener_ = std::move(listener);
}

void PictureServer::accept_() {
  if (!this->listener_->ready())
    return;
  sockaddr_storage address{};
  socklen_t length = sizeof(address);
  auto client = this->listener_->accept_loop_monitored(reinterpret_cast<sockaddr *>(&address), &length);
  if (client == nullptr)
    return;
  int now = 1;
  if (client->setblocking(false) != 0 || client->setsockopt(IPPROTO_TCP, TCP_NODELAY, &now, sizeof(now)) != 0)
    return;
  this->client_ = std::move(client);
  this->playback_.connected();
  uint8_t hello[7];
  uint8_t *to = put_number<uint8_t>(hello, PLAYBACK_VERSION);
  to = put_number<uint16_t>(to, LEDS);
  put_number<uint32_t>(to, this->playback_.size());
  this->send_(HELLO, hello, sizeof(hello));
}

void PictureServer::read_() {
  uint8_t data[READ_AT_ONCE];
  for (int n = 0; n < READS_AT_ONCE && this->client_ != nullptr && this->client_->ready(); n++) {
    const ssize_t length = this->client_->read(data, sizeof(data));
    if (length < 0) {
      if (errno != EWOULDBLOCK && errno != EAGAIN)
        this->close_("the connection broke");
      return;
    }
    if (length == 0) {
      this->close_("the other side closed the connection");
      return;
    }
    if (!this->playback_.take(data, length)) {
      this->close_("a message made no sense");
      return;
    }
    uint32_t token;
    if (this->playback_.asked(&token)) {
      uint8_t answer[12];
      put_number<uint64_t>(put_number<uint32_t>(answer, token), esp_timer_get_time());
      this->send_(TELL_TIME, answer, sizeof(answer));
    }
  }
}

void PictureServer::answer_(bool active) {
  const uint32_t now = App.get_loop_component_start_time();
  if (this->client_ == nullptr || (!this->playback_.news() && now - this->told_at_ < TELL_EVERY_MS))
    return;
  this->told_at_ = now;
  uint8_t state[STATE_BYTES];
  this->playback_.write_state(state, active);
  this->send_(STATE, state, sizeof(state));
}

bool PictureServer::send_(uint8_t kind, const uint8_t *body, size_t length) {
  uint8_t message[MESSAGE_HEAD + STATE_BYTES];
  message[0] = kind;
  message[1] = 0;
  put_number<uint16_t>(message + 2, length);
  memcpy(message + MESSAGE_HEAD, body, length);
  if (this->client_ == nullptr)
    return false;
  // These few bytes only find no room when nobody has read the last hundred messages.
  if (this->client_->write(message, MESSAGE_HEAD + length) != static_cast<ssize_t>(MESSAGE_HEAD + length)) {
    this->close_("an answer could not be sent");
    return false;
  }
  return true;
}

void PictureServer::close_(const char *why) {
  ESP_LOGD(TAG, "Connection closed: %s", why);
  this->client_.reset();  // what is stored goes on playing
}

const uint8_t *PictureServer::loop(bool active) {
  if (this->playback_.size() == 0 || this->failed_)
    return nullptr;
  if (this->listener_ == nullptr) {
    if (App.is_setup_complete())  // the network is not up before
      this->listen_();
    return nullptr;
  }
  this->accept_();
  this->read_();
  if (!active && this->playback_.playing())
    this->playback_.end();
  const uint8_t *picture = this->playback_.due(esp_timer_get_time());
  this->often_.set(this->playback_.playing());
  this->answer_(active);
  return picture;
}

}  // namespace esphome::hello_fairy_curtain

#endif  // USE_ESP32
