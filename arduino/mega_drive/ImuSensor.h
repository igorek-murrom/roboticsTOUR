#pragma once

#include <Arduino.h>

namespace ImuSensor {

constexpr uint32_t baud = 9600;
constexpr uint8_t frameStart = 0x55;
constexpr uint8_t angleFrame = 0x53;

struct Angles {
  int16_t roll;
  int16_t pitch;
  int16_t yaw;
  uint32_t sampledAt;
  bool valid;
};

class Reader {
 public:
  void begin() { Serial1.begin(baud); }  // Mega RX1 D19, TX1 D18.

  void poll() {
    for (int pending = Serial1.available(); pending > 0; --pending) {
      const uint8_t byte = static_cast<uint8_t>(Serial1.read());
      if (length == 0 && byte != frameStart) continue;
      frame[length++] = byte;
      if (length != sizeof(frame)) continue;
      length = 0;

      uint8_t checksum = 0;
      for (uint8_t index = 0; index < sizeof(frame) - 1; ++index) checksum += frame[index];
      if (checksum == frame[10] && frame[1] == angleFrame) {
        angles = {readAxis(2), readAxis(4), readAxis(6), millis(), true};
      }
    }
  }

  // The WIT wire format represents each angle as raw * 180 / 32768 degrees.
  Angles latestAngles() const { return angles; }

 private:
  int16_t readAxis(uint8_t index) const {
    return static_cast<int16_t>(frame[index] | (static_cast<uint16_t>(frame[index + 1]) << 8));
  }

  uint8_t frame[11]{};
  uint8_t length = 0;
  Angles angles{};
};

}  // namespace ImuSensor
