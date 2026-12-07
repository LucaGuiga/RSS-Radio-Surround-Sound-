// XM125 distance readout (I2C distance detector app, SDK a121-v1.14.0).
// Sequence from "XM125 I2C Distance Detector User Guide" sections 2.3 and 5.2.
// Serial output: one line per reading. First token: distance in mm as an integer, or NONE.
// Then key=value diagnostics: strength (dB), peaks, edge (near start edge flag), temp (C),
// speed (m/s, negative = moving toward the sensor; only when the previous reading was also a distance).
// Lines starting with '#' are setup/diagnostic messages (skip them when parsing).
#include <Arduino.h>
#include <Wire.h>

const uint8_t XM125 = 0x52;
const int SDA_PIN = 21, SCL_PIN = 22;

// Registers (guide section 6.1)
const uint16_t REG_DETECTOR_STATUS = 0x0003, REG_DISTANCE_RESULT = 0x0010, REG_PEAK0_DISTANCE = 0x0011,
               REG_PEAK0_STRENGTH = 0x001b,
               REG_START = 0x0040, REG_END = 0x0041, REG_COMMAND = 0x0100;
// Commands (6.2.40)
const uint32_t CMD_APPLY_CONFIG_AND_CALIBRATE = 1, CMD_MEASURE_DISTANCE = 2, CMD_RECALIBRATE = 5,
               CMD_RESET_MODULE = 1381192737UL;
// Detector status bits (6.2.4)
const uint32_t STATUS_BUSY = 0x80000000UL, STATUS_DETECTOR_ERROR = 0x10000000UL, STATUS_ERROR_BITS = 0x13FF0000UL,
               STATUS_CONFIG_OK = 0x000003FFUL,  // all ten *_OK bits, as in the guide's configuration_ok()
               STATUS_CONFIG_APPLY_OK = 0x00000080UL;
// Distance result fields (6.2.5)
const uint32_t RESULT_NUM_DISTANCES = 0x0000000FUL, RESULT_NEAR_START_EDGE = 0x00000100UL,
               RESULT_CALIBRATION_NEEDED = 0x00000200UL,
               RESULT_MEASURE_ERROR = 0x00000400UL;

const uint32_t START_MM = 250, END_MM = 3000;   // the detector defaults (6.2.26, 6.2.27)
const uint32_t PERIOD_MS = 250;                 // about 4 readings per second

// Speed from change in distance between readings, smoothed (exponential moving average).
// Reset on NONE, errors, gaps, or a jump too big to be motion (the detector switched to another object).
const float SPEED_ALPHA = 0.5f;                 // 1 = no smoothing; lower = smoother but slower to react
const uint32_t SPEED_MAX_GAP_MS = 1000;         // older previous reading: start over
const float SPEED_MAX_MPS = 5.0f;               // faster than this between two readings: treat as a jump
float lastMm = NAN, speedAvg = NAN;
uint32_t lastMs = 0;
void speedReset() { lastMm = NAN; speedAvg = NAN; }

bool readReg(uint16_t reg, uint32_t &value) {
  Wire.beginTransmission(XM125);
  Wire.write(reg >> 8);
  Wire.write(reg & 0xFF);
  if (Wire.endTransmission(true) != 0) return false;
  if (Wire.requestFrom(XM125, (uint8_t)4) != 4) return false;
  value = 0;
  for (int i = 0; i < 4; i++) value = (value << 8) | Wire.read();
  return true;
}

bool writeReg(uint16_t reg, uint32_t value) {
  Wire.beginTransmission(XM125);
  Wire.write(reg >> 8);
  Wire.write(reg & 0xFF);
  for (int shift = 24; shift >= 0; shift -= 8) Wire.write((value >> shift) & 0xFF);
  return Wire.endTransmission(true) == 0;
}

// Poll Detector Status until Busy clears. Returns false on I2C failure or timeout.
bool waitNotBusy(uint32_t &status, uint32_t timeoutMs = 5000) {
  uint32_t t0 = millis();
  do {
    if (!readReg(REG_DETECTOR_STATUS, status)) return false;
    if (!(status & STATUS_BUSY)) return true;
    delay(2);
  } while (millis() - t0 < timeoutMs);
  return false;
}

bool setup_detector() {
  uint32_t status;
  // Always start from a clean module: configuration can't be changed after APPLY_CONFIG_AND_CALIBRATE
  // without RESET_MODULE (guide 2.3.3), and the ESP32 may restart while the XM125 keeps its old setup.
  writeReg(REG_COMMAND, CMD_RESET_MODULE);
  uint32_t t0 = millis();
  bool up = false;
  while (millis() - t0 < 3000) {          // wait until the module answers again and is idle
    delay(50);
    // Really reset = answering, idle, and CONFIG_APPLY_OK (bit 7) cleared again (fresh module reads 0x00000007).
    if (readReg(REG_DETECTOR_STATUS, status) && !(status & STATUS_BUSY) && !(status & STATUS_CONFIG_APPLY_OK)) { up = true; break; }
  }
  if (!up) { Serial.printf("# error: module did not reset (status 0x%08lX)\n", (unsigned long)status); return false; }
  Serial.printf("# module reset in %lu ms, status 0x%08lX\n", (unsigned long)(millis() - t0), (unsigned long)status);
  if (status & STATUS_ERROR_BITS) {
    Serial.printf("# error: detector error bits 0x%08lX after reset\n", (unsigned long)status);
    return false;
  }
  if (!writeReg(REG_START, START_MM) || !writeReg(REG_END, END_MM)) { Serial.println("# error: could not write range"); return false; }
  Serial.printf("# range %lu to %lu mm, calibrating...\n", (unsigned long)START_MM, (unsigned long)END_MM);
  t0 = millis();
  if (!writeReg(REG_COMMAND, CMD_APPLY_CONFIG_AND_CALIBRATE)) { Serial.println("# error: could not send calibrate"); return false; }
  if (!waitNotBusy(status, 10000)) { Serial.println("# error: calibration timed out"); return false; }
  if (status != STATUS_CONFIG_OK) {
    Serial.printf("# error: configuration not OK, status 0x%08lX\n", (unsigned long)status);
    return false;
  }
  Serial.printf("# calibrated in %lu ms, status 0x%08lX\n", (unsigned long)(millis() - t0), (unsigned long)status);
  return true;
}

bool ready = false;   // (speedReset() is also called whenever setup runs again)

void setup() {
  Serial.begin(115200);
  delay(1500);
  Wire.begin(SDA_PIN, SCL_PIN, 100000);
  Serial.println("# XM125 distance readout");
  ready = setup_detector();
}

void loop() {
  if (!ready) {             // retry setup every 3 s until it works
    speedReset();
    delay(3000);
    ready = setup_detector();
    return;
  }
  uint32_t t0 = millis(), status, result;
  if (!writeReg(REG_COMMAND, CMD_MEASURE_DISTANCE) || !waitNotBusy(status)) {
    Serial.println("# error: measure command failed (I2C)");
    ready = false;
    return;
  }
  if (status & STATUS_ERROR_BITS) {
    Serial.printf("# error: detector status 0x%08lX\n", (unsigned long)status);
    ready = false;
    return;
  }
  if (!readReg(REG_DISTANCE_RESULT, result)) { Serial.println("# error: could not read result"); return; }
  if (result & RESULT_MEASURE_ERROR) { Serial.println("# error: measurement failed"); speedReset(); }
  else if (result & RESULT_CALIBRATION_NEEDED) {
    Serial.println("# recalibrating");
    speedReset();
    writeReg(REG_COMMAND, CMD_RECALIBRATE);
    waitNotBusy(status, 10000);
  } else {
    // Line format: first token is the distance in mm or NONE (the handoff format), then diagnostics:
    //   peaks = NUM_DISTANCES, edge = NEAR_START_EDGE (object at the start of the range, no clear peak),
    //   strength = Peak0 strength in dB (register / 1000), temp = sensor temperature in C (relative only).
    uint32_t peaks = result & RESULT_NUM_DISTANCES;
    int edge = (result & RESULT_NEAR_START_EDGE) ? 1 : 0;
    int temp = (int16_t)(result >> 16);
    uint32_t mm, rawStrength;
    if (peaks > 0) {
      if (readReg(REG_PEAK0_DISTANCE, mm) && readReg(REG_PEAK0_STRENGTH, rawStrength)) {
        Serial.printf("%lu strength=%.1f peaks=%lu edge=%d temp=%d", (unsigned long)mm,
                      (int32_t)rawStrength / 1000.0, (unsigned long)peaks, edge, temp);
        // mm per ms is the same as m/s. t0 is when this measurement was started.
        if (!isnan(lastMm) && t0 - lastMs <= SPEED_MAX_GAP_MS && t0 != lastMs) {
          float raw = ((float)mm - lastMm) / (float)(t0 - lastMs);
          if (fabsf(raw) > SPEED_MAX_MPS) speedAvg = NAN;          // jump, not motion
          else {
            speedAvg = isnan(speedAvg) ? raw : SPEED_ALPHA * raw + (1 - SPEED_ALPHA) * speedAvg;
            Serial.printf(" speed=%.3f", speedAvg);
          }
        }
        Serial.println();
        lastMm = (float)mm; lastMs = t0;
      } else { Serial.println("# error: could not read peak 0"); speedReset(); }
    } else {
      Serial.printf("NONE peaks=0 edge=%d temp=%d\n", edge, temp);
      speedReset();
    }
  }
  uint32_t spent = millis() - t0;
  if (spent < PERIOD_MS) delay(PERIOD_MS - spent);
}
