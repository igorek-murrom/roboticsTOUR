#include <Arduino.h>

#include "Sensors.h"

namespace {

struct Motor {
  uint8_t pwm;
  uint8_t in1;
  uint8_t in2;
  bool reversed;
};

struct Powers {
  int left;
  int right;
};

// Each driver uses channel A. Both STBY pins are connected to D30.
constexpr Motor leftMotor{5, 26, 27, false};
constexpr Motor rightMotor{6, 28, 29, true};
constexpr uint8_t standbyPin = 30;
constexpr uint32_t serialBaud = 115200;
constexpr uint32_t commandTimeoutMs = 500;
constexpr uint32_t telemetryPeriodMs = 100;
constexpr uint32_t buttonDebounceMs = 20;
constexpr int maxPower = 100;
constexpr int maxDuty = 255;

struct Button {
  explicit Button(uint8_t inputPin) : pin(inputPin) {}

  void begin() {
    pinMode(pin, INPUT_PULLUP);
    rawPressed = pressed = digitalRead(pin) == LOW;
  }

  void poll(uint32_t now) {
    const bool reading = digitalRead(pin) == LOW;
    if (reading != rawPressed) {
      rawPressed = reading;
      changedAt = now;
    }
    if (now - changedAt >= buttonDebounceMs) pressed = rawPressed;
  }

  uint8_t pin;
  uint32_t changedAt = 0;
  bool rawPressed = false;
  bool pressed = false;
};

Button button31(31);
Button button32(32);
Powers applied{};
uint32_t lastCommandMs = 0;
bool commandActive = false;
uint32_t lastTelemetryMs = 0;
char commandLine[sizeof("-100,-100\r") - 1];
size_t commandLength = 0;
bool discardLine = false;

void configureMotor(const Motor &motor) {
  pinMode(motor.in1, OUTPUT);
  pinMode(motor.in2, OUTPUT);
  digitalWrite(motor.in1, LOW);
  digitalWrite(motor.in2, LOW);
  analogWrite(motor.pwm, maxDuty);
}

void setMotor(const Motor &motor, int before, int power) {
  if (before == power) return;

  if ((before > 0) != (power > 0) || (before < 0) != (power < 0)) {
    analogWrite(motor.pwm, 0);
    digitalWrite(motor.in1, LOW);
    digitalWrite(motor.in2, LOW);
    if (power != 0) {
      const bool forward = (power > 0) != motor.reversed;
      digitalWrite(forward ? motor.in1 : motor.in2, HIGH);
    }
  }

  // With both direction inputs low, PWM high lets the stopped motor coast.
  const int magnitude = power < 0 ? -power : power;
  const int duty = power == 0 ? maxDuty : (magnitude * maxDuty + maxPower / 2) / maxPower;
  analogWrite(motor.pwm, duty);
}

void applyPowers(Powers powers) {
  if (powers.left == applied.left && powers.right == applied.right) return;

  const bool moving = powers.left != 0 || powers.right != 0;
  if (!moving) digitalWrite(standbyPin, LOW);
  setMotor(leftMotor, applied.left, powers.left);
  setMotor(rightMotor, applied.right, powers.right);
  if (moving) digitalWrite(standbyPin, HIGH);
  applied = powers;
}

bool readPower(const char *&cursor, const char *end, int &power) {
  bool negative = false;
  if (cursor != end && (*cursor == '-' || *cursor == '+')) {
    negative = *cursor++ == '-';
  }
  const char *digits = cursor;
  int magnitude = 0;
  while (cursor != end && *cursor >= '0' && *cursor <= '9') {
    magnitude = magnitude * 10 + (*cursor++ - '0');
    if (magnitude > maxPower) return false;
  }
  power = negative ? -magnitude : magnitude;
  return cursor != digits;
}

bool readCommand(Powers &powers) {
  const char *cursor = commandLine;
  const char *end = commandLine + commandLength;
  if (end != cursor && end[-1] == '\r') --end;
  return readPower(cursor, end, powers.left) && cursor != end && *cursor++ == ',' &&
         readPower(cursor, end, powers.right) && cursor == end;
}

void receiveByte(char byte) {
  if (byte == '\n') {
    Powers powers{};
    if (!discardLine && readCommand(powers)) {
      lastCommandMs = millis();
      commandActive = true;
      digitalWrite(LED_BUILTIN, HIGH);  // Latch the Pi link indicator until reset.
      applyPowers(powers);
    }
    commandLength = 0;
    discardLine = false;
  } else if (!discardLine) {
    if (commandLength < sizeof(commandLine)) {
      commandLine[commandLength++] = byte;
    } else {
      discardLine = true;
    }
  }
}

void sendTelemetry() {
  const uint32_t now = millis();
  if (now - lastTelemetryMs < telemetryPeriodMs || Serial.availableForWrite() < 28) return;
  lastTelemetryMs = now;
  const auto values = Sensors::read();
  Serial.print(values.color);
  Serial.print(',');
  Serial.print(values.distance1);
  Serial.print(',');
  Serial.print(values.distance2);
  Serial.print(',');
  Serial.print(button31.pressed ? 1 : 0);
  Serial.print(',');
  Serial.println(button32.pressed ? 1 : 0);
}

}  // namespace

void setup() {
  digitalWrite(LED_BUILTIN, LOW);
  pinMode(LED_BUILTIN, OUTPUT);

  digitalWrite(standbyPin, LOW);
  pinMode(standbyPin, OUTPUT);
  configureMotor(leftMotor);
  configureMotor(rightMotor);
  button31.begin();
  button32.begin();
  Serial.begin(serialBaud);
  Sensors::begin();
}

void loop() {
  const uint32_t now = millis();
  if (commandActive && now - lastCommandMs >= commandTimeoutMs) {
    commandActive = false;
    applyPowers({0, 0});
    // Drop any half-received command from before the interruption.
    discardLine = discardLine || commandLength != 0;
    commandLength = 0;
  }
  button31.poll(now);
  button32.poll(now);

  // A bounded batch lets the timeout run even when data keeps arriving.
  for (int pending = Serial.available(); pending > 0; --pending) {
    receiveByte(static_cast<char>(Serial.read()));
  }
  Sensors::poll();
  sendTelemetry();
}
