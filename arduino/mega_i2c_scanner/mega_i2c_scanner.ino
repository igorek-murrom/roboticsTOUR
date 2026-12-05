#include <Wire.h>

namespace {

constexpr uint8_t standbyPin = 30;
constexpr uint8_t firstAddress = 0x08;
constexpr uint8_t lastAddress = 0x77;
constexpr uint8_t firstMuxAddress = 0x70;
constexpr unsigned long serialBaud = 115200;

void printAddress(uint8_t address) {
  Serial.print(F("0x"));
  if (address < 0x10) Serial.print('0');
  Serial.print(address, HEX);
}

uint8_t probe(uint8_t address) {
  Wire.beginTransmission(address);
  return Wire.endTransmission();
}

bool setMuxChannels(uint8_t address, uint8_t mask) {
  Wire.beginTransmission(address);
  Wire.write(mask);
  const uint8_t result = Wire.endTransmission();
  if (result == 0) return true;

  printAddress(address);
  Serial.print(F(": mux write failed, Wire status "));
  Serial.println(result);
  return false;
}

void scanAddresses(bool *upstream, bool scanMainBus) {
  uint8_t count = 0;
  for (uint8_t address = firstAddress; address <= lastAddress; ++address) {
    if (!scanMainBus && upstream[address]) continue;

    const uint8_t result = probe(address);
    if (result == 0) {
      if (scanMainBus) upstream[address] = true;
      Serial.print(F("  "));
      printAddress(address);
      Serial.println();
      ++count;
    } else if (result != 2) {
      Serial.print(F("  Scan interrupted at "));
      printAddress(address);
      Serial.print(F(", Wire status "));
      Serial.println(result);
      return;
    }
  }
  if (count == 0) Serial.println(F("  No devices"));
}

void scan() {
  bool muxes[lastAddress - firstMuxAddress + 1]{};
  for (uint8_t address = firstMuxAddress; address <= lastAddress; ++address) {
    if (probe(address) == 0) muxes[address - firstMuxAddress] = setMuxChannels(address, 0);
  }

  bool upstream[lastAddress + 1]{};
  Serial.println(F("\nMain I2C bus, SDA D20 / SCL D21:"));
  scanAddresses(upstream, true);

  for (uint8_t address = firstMuxAddress; address <= lastAddress; ++address) {
    if (!muxes[address - firstMuxAddress]) continue;

    Serial.print(F("TCA9548A-compatible mux candidate "));
    printAddress(address);
    Serial.println(F(", downstream addresses:"));
    for (uint8_t channel = 0; channel < 8; ++channel) {
      if (!setMuxChannels(address, static_cast<uint8_t>(1U << channel))) break;
      Serial.print(F(" Channel "));
      Serial.println(channel);
      scanAddresses(upstream, false);
    }
    if (!setMuxChannels(address, 0)) break;
  }
}

}  // namespace

void setup() {
  digitalWrite(standbyPin, LOW);
  pinMode(standbyPin, OUTPUT);
  Serial.begin(serialBaud);
  Wire.begin();
  Wire.setWireTimeout(2500, true);
}

void loop() {
  scan();
  delay(3000);
}
