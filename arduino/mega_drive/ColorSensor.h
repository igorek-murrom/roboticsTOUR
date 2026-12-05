#pragma once

#include <Arduino.h>

namespace ColorSensor {

constexpr uint8_t outputPin = 2;
constexpr uint8_t s0 = 22;
constexpr uint8_t s1 = 23;
constexpr uint8_t s2 = 24;
constexpr uint8_t s3 = 25;

inline void begin() {
  pinMode(outputPin, INPUT);
  pinMode(s0, OUTPUT);
  pinMode(s1, OUTPUT);
  pinMode(s2, OUTPUT);
  pinMode(s3, OUTPUT);
  digitalWrite(s0, HIGH);
  digitalWrite(s1, LOW);  // 20% frequency scaling.
}

inline unsigned long readPulse(uint8_t filterS2, uint8_t filterS3) {
  digitalWrite(s2, filterS2);
  digitalWrite(s3, filterS3);
  delayMicroseconds(150);
  return pulseIn(outputPin, LOW, 3000);
}

inline const char *read() {
  const unsigned long red = readPulse(LOW, LOW);
  const unsigned long green = readPulse(HIGH, HIGH);
  const unsigned long blue = readPulse(LOW, HIGH);
  if (!red || !green || !blue) return "unknown";

  // Stronger channels produce shorter pulses. Leave close readings unclassified.
  if (red * 5 < green * 4 && red * 5 < blue * 4) return "red";
  if (green * 5 < red * 4 && green * 5 < blue * 4) return "green";
  if (blue * 5 < red * 4 && blue * 5 < green * 4) return "blue";
  if (green * 5 < red * 4 && blue * 5 < red * 4) return "cyan";
  return "unknown";
}

}  // namespace ColorSensor
