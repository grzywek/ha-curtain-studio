#pragma once

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <utility>

#include "signal.h"

// A song's pictures that the board shows by its own clock (docs/adr/032), without anything of the ESP32, so tests/test_curtain_playback.py can run it
// on a computer.
//
// Curtain Studio connects to TCP port 21325 and sends the pictures some seconds before their time. Each message is a kind (1 byte), a zero (1 byte), the
// length of what follows (2 bytes) and its content. Numbers are little endian.
//
//   to the board
//     1 TIME      token u32                                     The board answers at once, so the other side learns its clock.
//     2 CLOCK     stream u32, zero i64, step u32                Picture 0 is due at `zero` (us of the board's clock), and each one `step` ns after
//                                                               the last. Another stream forgets what is stored.
//     3 PICTURES  first u32, count u8, zlib data                `count` pictures (1 to 15) from number `first`, each 1200 bytes: the LEDs strand by strand
//     4 FROM      first u32                                     Forget this picture and all after it: they will come again, changed.
//     5 END                                                     Forget everything. The curtain keeps its picture.
//   from the board
//     128 HELLO   version u8, LEDs u16, buffer u32              after a connection opens
//     129 TIME    token u32, clock u64
//     130 STATE   stream u32, next u32, last i32, taken u32, freed u32, shown u32, missed u32, flags u8
//                 after every message but TIME, and twice a second. `next`: the number after the last stored picture. `last`: the one that was shown
//                 last, or -1. `taken` and `freed`: bytes of zlib data that were ever stored and forgotten, which tell how much room there is.
//                 `flags`: 1 plays, 2 the light runs the effect for pictures.

namespace esphome::hello_fairy_curtain {

static constexpr uint8_t PLAYBACK_VERSION = 1;
static constexpr uint16_t PLAYBACK_PORT = 21325;
static constexpr size_t MESSAGE_HEAD = 4;
static constexpr uint8_t PART_PICTURES = 15;
static constexpr size_t PART_BYTES = PART_PICTURES * COLOR_BYTES;  // what a message's pictures take when they are unpacked
static constexpr size_t PARTS = 64;                                // so many messages fit, however small they are
static constexpr size_t PARTS_HEAD = 5;                            // `first` and `count`
static constexpr size_t LONGEST_ORDER = 16;                        // of the messages without pictures
static constexpr size_t STATE_BYTES = 29;
static constexpr int64_t FARTHEST_ZERO = int64_t(1) << 51;  // 71 years; due() calculates in nanoseconds

enum Message : uint8_t { ASK_TIME = 1, SET_CLOCK = 2, PICTURES = 3, FORGET_FROM = 4, END = 5, HELLO = 128, TELL_TIME = 129, STATE = 130 };

template<typename T> T number_at(const uint8_t *data) {
  T value;
  memcpy(&value, data, sizeof(T));  // the ESP32 and computers are little endian, too
  return value;
}
template<typename T> uint8_t *put_number(uint8_t *to, T value) {
  memcpy(to, &value, sizeof(T));
  return to + sizeof(T);
}

/// Unpacks the first `size` bytes of zlib data, which lies in two pieces if it went over the end of the buffer. False if it holds fewer.
using Unpack = bool (*)(void *self, const uint8_t *data, size_t length, const uint8_t *rest, size_t rest_length, uint8_t *to, size_t size);

/// Stores the pictures and says which one is due.
class Playback {
 public:
  /// `buffer` keeps the packed pictures, `pictures` (PART_BYTES) those that are shown next.
  void begin(uint8_t *buffer, size_t size, uint8_t *pictures, Unpack unpack, void *self) {
    this->buffer_ = buffer;
    this->size_ = size;
    this->pictures_ = pictures;
    this->unpack_ = unpack;
    this->self_ = self;
  }
  size_t size() const { return this->size_; }
  bool playing() const { return this->playing_; }

  /// A connection opens. What is stored stays: the other side may only have lost the connection.
  void connected() {
    this->head_used_ = this->body_used_ = 0;
    this->asked_ = false;
    this->news_ = true;
  }
  /// Bytes from the connection. False if they make no sense: then the connection has to be closed.
  bool take(const uint8_t *data, size_t length) {
    while (length > 0) {
      if (this->head_used_ < MESSAGE_HEAD) {
        this->head_[this->head_used_++] = *data++;
        length--;
        if (this->head_used_ < MESSAGE_HEAD)
          continue;
        this->body_length_ = number_at<uint16_t>(this->head_ + 2);
        this->body_used_ = 0;
        if (!this->fits_())
          return false;
      } else {
        const size_t used = this->put_body_(data, length);
        data += used;
        length -= used;
      }
      if (this->body_used_ == this->body_length_) {
        this->head_used_ = 0;
        if (!this->obey_())
          return false;
      }
    }
    return true;
  }
  /// Whether somebody asked for the time.
  bool asked(uint32_t *token) {
    *token = this->token_;
    return std::exchange(this->asked_, false);
  }
  /// Whether something changed that the other side waits for.
  bool news() { return std::exchange(this->news_, false); }
  void write_state(uint8_t *to, bool active) const {
    to = put_number<uint32_t>(to, this->stream_);
    to = put_number<uint32_t>(to, this->next_());
    to = put_number<int32_t>(to, this->last_);
    to = put_number<uint32_t>(to, this->taken_);
    to = put_number<uint32_t>(to, this->freed_);
    to = put_number<uint32_t>(to, this->shown_);
    to = put_number<uint32_t>(to, this->missed_);
    *to = (this->playing_ ? 1 : 0) | (active ? 2 : 0);
  }

  /// The picture to show now, or nullptr if the one on the curtain stays.
  const uint8_t *due(int64_t now) {
    if (!this->playing_ || now < this->zero_)
      return nullptr;
    const int64_t number = (now - this->zero_) * 1000 / this->step_;
    if (number <= this->last_ || number > INT32_MAX)
      return nullptr;
    while (!this->open_has_(number)) {
      if (this->count_ == 0 || this->parts_[this->front_].first > number)
        return nullptr;  // it did not come in time, or its time has not come
      this->open_next_(number);
    }
    if (this->last_ >= 0)
      this->missed_ += number - this->last_ - 1;
    this->last_ = number;
    this->shown_++;
    return this->pictures_ + (number - this->open_first_) * COLOR_BYTES;
  }

  void end() {
    this->forget_from_(0);
    this->playing_ = false;
    this->last_ = -1;
    this->news_ = true;
  }

 protected:
  struct Part {
    uint32_t first;
    uint32_t at;
    uint16_t length;
    uint8_t count;
  };

  Part &part_(size_t n) { return this->parts_[(this->front_ + n) % PARTS]; }
  const Part &part_(size_t n) const { return this->parts_[(this->front_ + n) % PARTS]; }
  size_t used_() const { return this->taken_ - this->freed_; }
  uint32_t next_() const {
    if (this->count_ > 0)
      return this->part_(this->count_ - 1).first + this->part_(this->count_ - 1).count;
    return this->open_count_ > 0 ? this->open_first_ + this->open_count_ : 0;
  }
  bool open_has_(uint32_t number) const { return number >= this->open_first_ && number - this->open_first_ < this->open_count_; }

  /// Whether a message of this kind may be as long as it says.
  bool fits_() const {
    switch (this->head_[0]) {
      case ASK_TIME:
      case FORGET_FROM:
        return this->body_length_ == 4;
      case SET_CLOCK:
        return this->body_length_ == 16;
      case END:
        return this->body_length_ == 0;
      case PICTURES:
        return this->body_length_ > PARTS_HEAD && this->count_ < PARTS && this->used_() + this->body_length_ - PARTS_HEAD <= this->size_;
      default:
        return false;
    }
  }
  /// Packed pictures go to their place at once, everything else to `order_`. Returns how many bytes it took.
  size_t put_body_(const uint8_t *data, size_t length) {
    length = std::min(length, this->body_length_ - this->body_used_);
    const bool pictures = this->head_[0] == PICTURES;
    if (pictures && this->body_used_ >= PARTS_HEAD) {
      const size_t at = (this->write_ + this->body_used_ - PARTS_HEAD) % this->size_;
      length = std::min(length, this->size_ - at);
      memcpy(this->buffer_ + at, data, length);
    } else {
      length = std::min(length, (pictures ? PARTS_HEAD : LONGEST_ORDER) - this->body_used_);
      memcpy(this->order_ + this->body_used_, data, length);
    }
    this->body_used_ += length;
    return length;
  }
  bool obey_() {
    if (this->head_[0] == ASK_TIME) {
      this->token_ = number_at<uint32_t>(this->order_);
      this->asked_ = true;
      return true;
    }
    this->news_ = true;
    switch (this->head_[0]) {
      case SET_CLOCK: {
        const uint32_t stream = number_at<uint32_t>(this->order_), step = number_at<uint32_t>(this->order_ + 12);
        const int64_t zero = number_at<int64_t>(this->order_ + 4);
        if (step == 0 || zero > FARTHEST_ZERO || zero < -FARTHEST_ZERO)
          return false;
        if (stream != this->stream_)
          this->end();
        this->stream_ = stream;
        this->zero_ = zero;
        this->step_ = step;
        this->playing_ = true;
        return true;
      }
      case PICTURES: {
        const Part part{number_at<uint32_t>(this->order_), uint32_t(this->write_), uint16_t(this->body_length_ - PARTS_HEAD), this->order_[4]};
        if (part.count == 0 || part.count > PART_PICTURES || part.first > INT32_MAX || part.first < this->next_())
          return false;
        this->parts_[(this->front_ + this->count_++) % PARTS] = part;
        this->write_ = (this->write_ + part.length) % this->size_;
        this->taken_ += part.length;
        return true;
      }
      case FORGET_FROM:
        this->forget_from_(number_at<uint32_t>(this->order_));
        return true;
      default:
        this->end();
        return true;
    }
  }
  void forget_from_(uint32_t number) {
    while (this->count_ > 0) {
      Part &last = this->part_(this->count_ - 1);
      if (last.first < number) {
        last.count = std::min<uint32_t>(last.count, number - last.first);
        break;
      }
      this->write_ = last.at;
      this->freed_ += last.length;
      this->count_--;
    }
    this->open_count_ = number <= this->open_first_ ? 0 : std::min<uint32_t>(this->open_count_, number - this->open_first_);
  }
  /// Unpack the next part, or forget it if picture `number` comes after it.
  void open_next_(uint32_t number) {
    const Part part = this->part_(0);
    this->open_count_ = 0;
    if (number - part.first < part.count) {
      const size_t length = std::min<size_t>(part.length, this->size_ - part.at);
      this->open_first_ = part.first;
      if (this->unpack_(this->self_, this->buffer_ + part.at, length, this->buffer_, part.length - length, this->pictures_, part.count * COLOR_BYTES))
        this->open_count_ = part.count;
    }
    this->freed_ += part.length;
    this->front_ = (this->front_ + 1) % PARTS;
    this->count_--;
    this->news_ = true;
  }

  uint8_t *buffer_{nullptr};
  size_t size_{0};
  uint8_t *pictures_{nullptr};
  Unpack unpack_{nullptr};
  void *self_{nullptr};

  // The message that is coming in
  uint8_t head_[MESSAGE_HEAD];
  uint8_t order_[LONGEST_ORDER];
  size_t head_used_{0};
  size_t body_length_{0};
  size_t body_used_{0};

  // What is stored: packed parts one after another, going round in the buffer, and the pictures of the one that plays
  Part parts_[PARTS];
  size_t front_{0};
  size_t count_{0};
  size_t write_{0};
  uint32_t taken_{0};
  uint32_t freed_{0};
  uint32_t open_first_{0};
  uint32_t open_count_{0};

  uint32_t stream_{0};
  int64_t zero_{0};
  uint32_t step_{0};
  int32_t last_{-1};
  uint32_t shown_{0};
  uint32_t missed_{0};
  uint32_t token_{0};
  bool playing_{false};
  bool asked_{false};
  bool news_{false};
};

}  // namespace esphome::hello_fairy_curtain
