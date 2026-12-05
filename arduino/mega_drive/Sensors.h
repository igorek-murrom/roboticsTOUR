#pragma once

// Enable only the drivers that match the modules on the robot.
#ifndef MEGA_USE_TCS3200
#define MEGA_USE_TCS3200 0
#endif
#ifndef MEGA_USE_VL53L0X_MUX
#define MEGA_USE_VL53L0X_MUX 1
#endif
#ifndef MEGA_USE_WIT_IMU
#define MEGA_USE_WIT_IMU 0
#endif

#if MEGA_USE_TCS3200
#include "ColorSensor.h"
#endif
#if MEGA_USE_VL53L0X_MUX
#include "DistanceSensors.h"
#endif
#if MEGA_USE_WIT_IMU
#include "ImuSensor.h"
#endif

namespace Sensors {

struct Telemetry {
  const char *color;
  int distance1;
  int distance2;
};

#if MEGA_USE_VL53L0X_MUX
// Both VL53L0X devices keep the factory address on separate mux channels.
DistanceSensors::Sensor firstDistance(2);
DistanceSensors::Sensor secondDistance(3);
#endif
#if MEGA_USE_WIT_IMU
ImuSensor::Reader imu;
#endif

inline void begin() {
#if MEGA_USE_TCS3200
  ColorSensor::begin();
#endif
#if MEGA_USE_VL53L0X_MUX
  Wire.begin();  // Mega SDA D20, SCL D21.
  Wire.setWireTimeout(2500, true);
  DistanceSensors::begin(firstDistance);
  DistanceSensors::begin(secondDistance);
#endif
#if MEGA_USE_WIT_IMU
  imu.begin();
#endif
}

inline void poll() {
#if MEGA_USE_WIT_IMU
  imu.poll();
#endif
}

inline Telemetry read() {
  Telemetry values{"unknown", -1, -1};
#if MEGA_USE_TCS3200
  values.color = ColorSensor::read();
#endif
#if MEGA_USE_VL53L0X_MUX
  values.distance1 = DistanceSensors::readMillimeters(firstDistance);
  values.distance2 = DistanceSensors::readMillimeters(secondDistance);
#endif
  return values;
}

}  // namespace Sensors
