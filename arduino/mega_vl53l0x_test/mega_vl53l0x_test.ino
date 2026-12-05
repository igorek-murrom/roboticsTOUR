#include <Wire.h>
#include "Adafruit_VL53L0X.h"

namespace {

constexpr uint8_t muxAddress = 0x70;
constexpr uint8_t muxChannel = 2;  // SD2 / SC2, mask 0x04.
constexpr uint8_t sensorAddress = 0x29;
constexpr uint8_t motorStandbyPin = 30;

Adafruit_VL53L0X lox;
bool ready = false;

}  // namespace

void setup() {
  digitalWrite(motorStandbyPin, LOW);
  pinMode(motorStandbyPin, OUTPUT);

  Serial.begin(115200);
  Wire.begin();  // Mega SDA = D20, SCL = D21.
  Wire.setWireTimeout(2500, true);

  Serial.println(F("Adafruit VL53L0X test: mux 0x70, channel 2, sensor 0x29"));
  Wire.beginTransmission(muxAddress);
  Wire.write(static_cast<uint8_t>(1U << muxChannel));
  const uint8_t muxStatus = Wire.endTransmission();
  if (muxStatus != 0) {
    Serial.print(F("Failed to select mux channel. Wire status: "));
    Serial.println(muxStatus);
    return;
  }

  ready = lox.begin(sensorAddress, true, &Wire);
  if (!ready) {
    Serial.print(F("Failed to boot VL53L0X. Adafruit status: "));
    Serial.println(static_cast<int>(lox.Status));
  }
}

void loop() {
  if (ready) {
    VL53L0X_RangingMeasurementData_t measure{};
    const auto status = lox.rangingTest(&measure, false);
    if (Wire.getWireTimeoutFlag()) {
      Serial.println(F("Measurement failed: I2C timeout"));
      Wire.clearWireTimeoutFlag();
    } else if (status != VL53L0X_ERROR_NONE) {
      Serial.print(F("Measurement failed. Adafruit status: "));
      Serial.println(static_cast<int>(status));
    } else if (measure.RangeStatus != 0) {
      Serial.print(F("Invalid range. RangeStatus: "));
      Serial.println(measure.RangeStatus);
    } else {
      Serial.print(F("Distance (mm): "));
      Serial.println(measure.RangeMilliMeter);
    }
  }
  delay(100);
}
