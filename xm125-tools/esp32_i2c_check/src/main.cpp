// Scans the I2C bus on GPIO21 (SDA) / GPIO22 (SCL), then, if the XM125 answers at 0x52,
// reads its first registers every 2 s. Read only: nothing is written to the radar's registers.
// Register access per "XM125 I2C Distance Detector User Guide" (a121-v1.14.0) section 3.2:
// write the 16 bit address big endian, I2C stop, then read 4 bytes big endian.
#include <Arduino.h>
#include <Wire.h>

const uint8_t XM125 = 0x52;
const int SDA_PIN = 21, SCL_PIN = 22;

bool readReg(uint16_t reg, uint32_t &value) {
  Wire.beginTransmission(XM125);
  Wire.write(reg >> 8);
  Wire.write(reg & 0xFF);
  if (Wire.endTransmission(true) != 0) return false;      // stop between write and read, as in the guide
  if (Wire.requestFrom(XM125, (uint8_t)4) != 4) return false;
  value = 0;
  for (int i = 0; i < 4; i++) value = (value << 8) | Wire.read();
  return true;
}

void scan() {
  Serial.println("SCAN start (SDA=21, SCL=22, 100 kHz)");
  int found = 0;
  for (uint8_t a = 1; a < 127; a++) {
    Wire.beginTransmission(a);
    if (Wire.endTransmission() == 0) {
      Serial.printf("SCAN found 0x%02X%s\n", a, a == XM125 ? "  <- XM125 address" : "");
      found++;
    }
  }
  Serial.printf("SCAN done, %d device(s)\n", found);
}

void setup() {
  Serial.begin(115200);
  delay(1500);
  Wire.begin(SDA_PIN, SCL_PIN, 100000);
  scan();
}

void loop() {
  // 0x0000 Version, 0x0001 Protocol Status, 0x0002 Measure Counter, 0x0003 Detector Status, 0xFFFF Application Id
  const uint16_t regs[] = {0x0000, 0x0001, 0x0002, 0x0003, 0xFFFF};
  Serial.print("REGS");
  uint32_t v;
  for (uint16_t r : regs) {
    if (readReg(r, v)) Serial.printf("  0x%04X=0x%08lX", r, (unsigned long)v);
    else Serial.printf("  0x%04X=no_answer", r);
  }
  Serial.println();
  if (readReg(0x0000, v))
    Serial.printf("INFO version %lu.%lu.%lu\n", (unsigned long)(v >> 16), (unsigned long)((v >> 8) & 0xFF), (unsigned long)(v & 0xFF));
  if (readReg(0xFFFF, v)) {
    const char *names[] = {"unknown", "DISTANCE_DETECTOR", "PRESENCE_DETECTOR", "REF_APP_BREATHING", "EXAMPLE_CARGO", "EXAMPLE_DOOR_OPEN_DETECTION"};
    Serial.printf("INFO application %s (%lu)\n", v <= 5 ? names[v] : "unknown", (unsigned long)v);
  }
  if (readReg(0x0003, v))
    Serial.printf("INFO detector status busy=%d error=%d\n", (int)((v >> 31) & 1), (int)((v >> 28) & 1));
  delay(2000);
}
