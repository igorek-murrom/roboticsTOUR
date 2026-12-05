#pragma once

#include <VL53L0X.h>
#include <Wire.h>

namespace DistanceSensors {

constexpr uint8_t muxAddress = 0x70;
constexpr uint8_t sensorAddress = 0x29;
constexpr uint8_t modelIdRegister = 0xC0;
constexpr uint8_t vl53l0xModelId = 0xEE;
constexpr uint8_t rangeCompleteStatus = 11;
constexpr uint32_t sampleTimeoutMs = 500;
enum ResultCode : int {
  ok = 0,
  muxMissing = -2,
  sensorMissing = -3,
  notInitialized = -4,
  busError = -5,
  samplePending = -6,
  invalidRange = -7,
  sampleTimeout = -8,
  wrongModel = -9,
  startFailed = -10,
};

struct Sensor {
  VL53L0X device;
  uint8_t channel;
  ResultCode startupStatus = notInitialized;
  uint32_t lastSampleAt = 0;

  explicit Sensor(uint8_t channelNumber) : channel(channelNumber) {}
};

inline ResultCode selectSensor(uint8_t channel) {
  Wire.clearWireTimeoutFlag();
  Wire.beginTransmission(muxAddress);
  Wire.write(static_cast<uint8_t>(1U << channel));
  const uint8_t muxStatus = Wire.endTransmission();
  if (Wire.getWireTimeoutFlag()) return busError;
  if (muxStatus == 2) return muxMissing;  // Wire status 2 means address NACK.
  if (muxStatus != 0) return busError;

  Wire.beginTransmission(sensorAddress);
  const uint8_t sensorStatus = Wire.endTransmission();
  if (Wire.getWireTimeoutFlag()) return busError;
  if (sensorStatus == 2) return sensorMissing;
  return sensorStatus == 0 ? ok : busError;
}

inline void diagnosticPrefix(const Sensor &sensor) {
  Serial.print(F("# VL53L0X CH"));
  Serial.print(sensor.channel);
  Serial.print(' ');
}

inline ResultCode start(Sensor &sensor) {
  const auto status = selectSensor(sensor.channel);
  if (status != ok) return status;

  Wire.beginTransmission(sensorAddress);
  Wire.write(modelIdRegister);
  if (Wire.endTransmission(false) != 0 ||
      Wire.requestFrom(sensorAddress, static_cast<uint8_t>(3)) != 3 ||
      Wire.getWireTimeoutFlag()) {
    return busError;
  }
  const int model = Wire.read();
  Wire.read();  // Register 0xC1 is the module type.
  const int revision = Wire.read();
  diagnosticPrefix(sensor);
  Serial.print(F("model=0x"));
  Serial.print(model, HEX);
  Serial.print(F(" revision=0x"));
  Serial.println(revision, HEX);
  if (model != vl53l0xModelId) return wrongModel;

  sensor.device.setTimeout(100);
  const bool initialized = sensor.device.init();
  if (Wire.getWireTimeoutFlag()) return busError;
  if (!initialized) return notInitialized;

  sensor.device.startContinuous();
  if (Wire.getWireTimeoutFlag()) return busError;
  if (sensor.device.last_status != 0) return startFailed;
  sensor.device.setTimeout(15);
  sensor.lastSampleAt = millis();
  return ok;
}

inline void begin(Sensor &sensor) {
  sensor.startupStatus = start(sensor);
  diagnosticPrefix(sensor);
  Serial.print(F("startup="));
  if (sensor.startupStatus == notInitialized || sensor.startupStatus == startFailed) {
    Serial.print(static_cast<int>(sensor.startupStatus));
    Serial.print(F(" Pololu Wire status="));
    Serial.println(sensor.device.last_status);
  } else {
    Serial.println(static_cast<int>(sensor.startupStatus));
  }
}

inline int readMillimeters(Sensor &sensor) {
  const auto status = selectSensor(sensor.channel);
  if (status != ok) return status;
  // A device plugged in after setup has not run the initialization sequence.
  if (sensor.startupStatus == muxMissing || sensor.startupStatus == sensorMissing) return notInitialized;
  if (sensor.startupStatus != ok) return sensor.startupStatus;

  const uint8_t interruptStatus = sensor.device.readReg(VL53L0X::RESULT_INTERRUPT_STATUS);
  if (Wire.getWireTimeoutFlag() || sensor.device.last_status != 0 || interruptStatus == 0xFF) return busError;
  if ((interruptStatus & 0x07) == 0) {
    return millis() - sensor.lastSampleAt >= sampleTimeoutMs ? sampleTimeout : samplePending;
  }

  const uint8_t rangeStatus = sensor.device.readReg(VL53L0X::RESULT_RANGE_STATUS);
  if (Wire.getWireTimeoutFlag() || sensor.device.last_status != 0 || rangeStatus == 0xFF) return busError;

  const uint16_t range = sensor.device.readRangeContinuousMillimeters();
  if (Wire.getWireTimeoutFlag() || sensor.device.last_status != 0) return busError;
  if (sensor.device.timeoutOccurred()) return sampleTimeout;
  if (range == UINT16_MAX) return busError;

  sensor.lastSampleAt = millis();
  // RESULT_RANGE_STATUS bits 6:3 contain the sensor's internal range status.
  if (range >= 8190 || ((rangeStatus >> 3) & 0x0F) != rangeCompleteStatus) return invalidRange;
  return static_cast<int>(range);
}

}  // namespace DistanceSensors
