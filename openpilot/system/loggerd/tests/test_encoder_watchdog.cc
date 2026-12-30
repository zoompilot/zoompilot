/**
 * Copyright (c) 2026-, Zeph Leggett.
 *
 * This file is part of zoompilot and is licensed under the MIT License.
 * See the LICENSE.md file in the root directory for more details.
 */

#include "common/tests/native_test.h"
#include "system/loggerd/encoder/encoder_watchdog.h"

namespace {

constexpr uint64_t MS = 1000000ULL;
constexpr uint64_t FRAME = 50 * MS;
constexpr uint64_t TIMEOUT = EncoderWatchdog::TIMEOUT;
constexpr uint64_t START = 100000 * MS;  // the clock counts from boot, not from the first frame

// a healthy stream: every frame comes out 20 ms after it went in
uint64_t encode(EncoderWatchdog &w, uint64_t now, int frames) {
  for (int i = 0; i < frames; ++i, now += FRAME) {
    w.input(now);
    CHECK(!w.stuck(now));
    w.output(now + 20 * MS, true);
    CHECK(w.frames_waiting() == 0);
  }
  return now;
}

void test_no_input_never_trips() {
  EncoderWatchdog w;
  CHECK(!w.stuck(START + 1000 * TIMEOUT));  // start-up, no camera yet
  const uint64_t now = encode(w, START, 20);
  CHECK(!w.stuck(now + 1000 * TIMEOUT));    // camera lost
}

void test_counts_from_the_first_frame_after_a_gap() {
  EncoderWatchdog w;
  const uint64_t now = encode(w, START, 20) + 100 * TIMEOUT;
  w.input(now);
  CHECK(!w.stuck(now));
  w.input(now + FRAME);  // later frames do not restart the wait
  CHECK(!w.stuck(now + TIMEOUT - 1));
  CHECK(w.stuck(now + TIMEOUT));
  CHECK(w.silent_for(now + TIMEOUT) == TIMEOUT);
  CHECK(w.frames_waiting() == 2);
}

void test_counts_from_the_last_output() {
  EncoderWatchdog w;
  for (int i = 0; i < 9; ++i) w.input(START + i * FRAME);
  uint64_t now = START;
  for (int i = 0; i < 6; ++i) {  // slow, but alive
    now += TIMEOUT - MS;
    CHECK(!w.stuck(now));
    w.output(now, true);
  }
  CHECK(w.frames_waiting() == 3);
  CHECK(!w.stuck(now + TIMEOUT - 1));
  CHECK(w.stuck(now + TIMEOUT));
}

void test_a_header_is_output_but_not_a_frame() {
  EncoderWatchdog w;
  w.input(START);
  w.output(START + TIMEOUT - MS, false);
  CHECK(w.frames_waiting() == 1);
  CHECK(!w.stuck(START + TIMEOUT));
  CHECK(w.stuck(START + 2 * TIMEOUT));
}

void test_a_recovered_stall_does_not_trip() {
  EncoderWatchdog w;
  for (int i = 0; i < 9; ++i) w.input(START + i * FRAME);
  uint64_t now = START + 3200 * MS;
  CHECK(!w.stuck(now));
  for (int i = 0; i < 9; ++i) w.output(now, true);
  now = encode(w, now, 100);
  CHECK(!w.stuck(now + 10 * TIMEOUT));
}

void test_close_waits_for_the_end_of_stream() {
  EncoderWatchdog w;
  const uint64_t now = encode(w, START, 20) + 10 * TIMEOUT;
  w.close(now);  // nothing queued
  CHECK(!w.stuck(now + TIMEOUT - 1));
  CHECK(w.stuck(now + TIMEOUT));
  CHECK(w.frames_waiting() == 0);
}

void test_close_does_not_restart_the_wait() {
  EncoderWatchdog w;
  w.input(START);
  w.close(START + TIMEOUT / 2);
  CHECK(w.stuck(START + TIMEOUT));
  w.output(START + TIMEOUT, true);  // the last frame, then no end of stream
  CHECK(!w.stuck(START + 2 * TIMEOUT - 1));
  CHECK(w.stuck(START + 2 * TIMEOUT));
}

void test_rotation_starts_clean() {
  EncoderWatchdog w;
  uint64_t now = START;
  for (int segment = 0; segment < 3; ++segment) {
    now = encode(w, now, 20);
    w.close(now);
    w.output(now + MS, false);
    w.closed();
    CHECK(!w.stuck(now + 100 * TIMEOUT));
    now += 10 * TIMEOUT;
  }
}

void test_a_clock_read_before_the_input_is_not_an_overflow() {
  EncoderWatchdog w;
  w.input(START + MS);
  CHECK(w.silent_for(START) == 0);
  CHECK(!w.stuck(START));
}

}  // namespace

int main() {
  return run_native_test([] {
    test_no_input_never_trips();
    test_counts_from_the_first_frame_after_a_gap();
    test_counts_from_the_last_output();
    test_a_header_is_output_but_not_a_frame();
    test_a_recovered_stall_does_not_trip();
    test_close_waits_for_the_end_of_stream();
    test_close_does_not_restart_the_wait();
    test_rotation_starts_clean();
    test_a_clock_read_before_the_input_is_not_an_overflow();
  });
}
