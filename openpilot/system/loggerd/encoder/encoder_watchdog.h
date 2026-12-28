/**
 * Copyright (c) 2026-, Zeph Leggett.
 *
 * This file is part of zoompilot and is licensed under the MIT License.
 * See the LICENSE.md file in the root directory for more details.
 */

#pragma once

#include <algorithm>
#include <atomic>
#include <cstdint>

// How long an encoder has kept us waiting. It owes output while frames are queued, or while encoder_close waits for
// the end of stream; the wait counts from the last output or from when it began to owe, whichever is later. With no
// input nothing is owed, so a lost camera is not a hang.
// output() and silent_for() are for the dequeue thread, the rest for the camera thread. Times are monotonic, in ns.
class EncoderWatchdog {
public:
  // the longest stall that recovered by itself took 3.1 s
  static constexpr uint64_t TIMEOUT = 5000000000ULL;

  // before a frame is queued
  void input(uint64_t now) {
    begin(now);
    ++in_flight;
  }

  // anything out of the encoder; is_frame for the packet of a queued frame, not a header or the end of stream
  void output(uint64_t now, bool is_frame) {
    last_output = now;
    if (is_frame) --in_flight;
  }

  // around encoder_close
  void close(uint64_t now) {
    begin(now);
    closing = true;
  }
  void closed() { closing = false; }

  // 0 while nothing is owed
  uint64_t silent_for(uint64_t now) const {
    if (!owed()) return 0;
    const uint64_t since = std::max(owed_since.load(), last_output.load());
    return now > since ? now - since : 0;  // the camera thread may have read its clock after ours
  }
  bool stuck(uint64_t now) const { return silent_for(now) >= TIMEOUT; }

  int frames_waiting() const { return in_flight; }

private:
  bool owed() const { return in_flight > 0 || closing; }

  // the time first: once owed() is true, owed_since is this wait's
  void begin(uint64_t now) {
    if (!owed()) owed_since = now;
  }

  std::atomic<int> in_flight = 0;
  std::atomic<bool> closing = false;
  std::atomic<uint64_t> owed_since = 0;
  std::atomic<uint64_t> last_output = 0;
};
