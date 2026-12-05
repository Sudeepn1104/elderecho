// ElderEcho pendant (Build Kit Step 9): ESP32 + ADXL345 (GY-291) accelerometer
//
// Two ways to raise an alert:
//   1. Fall detection: free fall, then an impact, then lying still for 3 s.
//   2. SOS / backup: press the ESP32's BOOT button (or a button on GPIO4 to GND).
//
// An alert blinks the onboard LED and sends
//   POST BACKEND_URL/api/demo/fall
// which starts the same emergency flow as the dashboard's "Simulate fall" button:
// the "Amma, are you okay?" call, then family, then the ambulance (simulated).
//
// LED (GPIO2):  slow blink = connecting to Wi-Fi,  off = ready,  on = sending,
//               3 long flashes = alert delivered,  10 fast flashes = alert failed.
// Open Tools > Serial Monitor at 115200 baud to see what it is doing.
//
// Wiring (GY-291):  VCC -> 3V3,  GND -> GND,  SDA -> GPIO21,  SCL -> GPIO22.
// No extra Arduino library is needed: the sensor is read directly over I2C.

#include <WiFi.h>
#include <WiFiClient.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <Wire.h>
#include "secrets.h"

// ---- Pins ---------------------------------------------------------------------
const int BOOT_BUTTON = 0;   // built-in BOOT button, reads LOW when pressed
const int SOS_BUTTON  = 4;   // optional external button between GPIO4 and GND
const int LED         = 2;   // onboard LED
const int SDA_PIN     = 21;
const int SCL_PIN     = 22;

// ---- Timing ---------------------------------------------------------------------
const unsigned long COOLDOWN_MS = 10000;  // wait 10 s before another alert
const unsigned long DEBOUNCE_MS = 50;

// ---- Fall rule (kit values; tune here if the demo drop isn't detected) -----------
// Fall = free fall (< 0.4 g), then an impact (> 2.5 g) within 1 s, then lying still for 3 s.
// The Serial Monitor prints the peak g of every drop, so you can see how hard it landed.
// On a soft cushion the impact can stay under 2.5 g: drop it on a folded towel on the
// table instead, or lower IMPACT_G to 2.0.
const float FREEFALL_G               = 0.4;
const float IMPACT_G                 = 2.5;
const unsigned long IMPACT_WINDOW_MS = 1000;
const unsigned long STILL_MS         = 3000;
const float STILL_TOLERANCE_G        = 0.3;   // |total - 1 g| below this counts as still

unsigned long lastAlertMs = 0;
bool alertedOnce = false;

// ---------------------------------------------------------------------------------

void blink(int times, int onMs, int offMs) {
  for (int i = 0; i < times; i++) {
    digitalWrite(LED, HIGH); delay(onMs);
    digitalWrite(LED, LOW);  delay(offMs);
  }
}

void connectWiFi() {
  if (WiFi.status() == WL_CONNECTED) return;
  Serial.printf("Connecting to Wi-Fi \"%s\"", WIFI_SSID);
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  unsigned long start = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - start < 20000) {
    digitalWrite(LED, !digitalRead(LED));
    delay(250);
    Serial.print(".");
  }
  digitalWrite(LED, LOW);
  if (WiFi.status() == WL_CONNECTED) {
    Serial.printf("\nWi-Fi connected, IP %s\n", WiFi.localIP().toString().c_str());
  } else {
    Serial.println("\nWi-Fi failed. Check the hotspot name/password in secrets.h. Will retry.");
  }
}

// Works with an https:// tunnel link or a plain http://<laptop-ip>:8000 address.
bool sendAlert(const char *type) {
  connectWiFi();
  if (WiFi.status() != WL_CONNECTED) return false;

  String url = String(BACKEND_URL) + "/api/demo/fall";
  WiFiClientSecure secureClient;
  WiFiClient plainClient;
  HTTPClient http;
  bool opened;
  if (url.startsWith("https://")) {
    secureClient.setInsecure();  // hackathon shortcut: accept the tunnel's certificate without checking it
    opened = http.begin(secureClient, url);
  } else {
    opened = http.begin(plainClient, url);
  }
  if (!opened) {
    Serial.println("Could not open " + url);
    return false;
  }
  http.setTimeout(10000);
  http.addHeader("Content-Type", "application/json");
  String body = String("{\"source\":\"pendant\",\"type\":\"") + type + "\"}";
  Serial.printf("POST %s %s\n", url.c_str(), body.c_str());
  int code = http.POST(body);
  String reply = http.getString();
  http.end();
  Serial.printf("Server replied %d: %s\n", code, reply.c_str());
  if (code == 409) {
    Serial.println("An emergency is already in progress: nothing new to start.");
    return true;
  }
  return code >= 200 && code < 300;
}

void raiseAlert(const char *type) {
  unsigned long now = millis();
  if (alertedOnce && now - lastAlertMs < COOLDOWN_MS) {
    Serial.printf("Ignoring %s: still in the 10 s cooldown\n", type);
    return;
  }
  alertedOnce = true;
  lastAlertMs = now;
  Serial.printf(">>> ALERT: %s\n", type);
  digitalWrite(LED, HIGH);  // LED stays on while sending
  bool ok = sendAlert(type);
  digitalWrite(LED, LOW);
  if (ok) blink(3, 600, 300);
  else    blink(10, 80, 80);
}

// ---- Buttons ----------------------------------------------------------------------

bool buttonPressed() {
  static bool lastDown = false;
  static unsigned long changedAt = 0;
  bool down = digitalRead(BOOT_BUTTON) == LOW || digitalRead(SOS_BUTTON) == LOW;
  if (down != lastDown && millis() - changedAt > DEBOUNCE_MS) {
    lastDown = down;
    changedAt = millis();
    return down;  // true only at the moment of pressing
  }
  return false;
}

// ---- ADXL345 (direct I2C, no library) ---------------------------------------------

uint8_t adxlAddr = 0;  // 0x53 on most GY-291 boards (SDO to GND), 0x1D if SDO is high

bool adxlWrite(uint8_t reg, uint8_t val) {
  Wire.beginTransmission(adxlAddr);
  Wire.write(reg);
  Wire.write(val);
  return Wire.endTransmission() == 0;
}

bool adxlRead(uint8_t reg, uint8_t *buf, uint8_t len) {
  Wire.beginTransmission(adxlAddr);
  Wire.write(reg);
  if (Wire.endTransmission(false) != 0) return false;
  if (Wire.requestFrom(adxlAddr, len) != len) return false;
  for (uint8_t i = 0; i < len; i++) buf[i] = Wire.read();
  return true;
}

bool adxlBegin() {
  const uint8_t addrs[] = {0x53, 0x1D};
  for (uint8_t a : addrs) {
    adxlAddr = a;
    uint8_t id = 0;
    if (adxlRead(0x00, &id, 1) && id == 0xE5) {   // DEVID register: 0xE5 for an ADXL345
      adxlWrite(0x2D, 0x00);   // POWER_CTL: standby while configuring
      adxlWrite(0x31, 0x0B);   // DATA_FORMAT: full resolution, +-16 g (impacts go above 2.5 g)
      adxlWrite(0x2C, 0x0B);   // BW_RATE: 200 samples per second
      adxlWrite(0x2D, 0x08);   // POWER_CTL: start measuring
      Serial.printf("ADXL345 found at 0x%02X: fall detection on\n", a);
      return true;
    }
  }
  adxlAddr = 0;
  return false;
}

// Total acceleration in g (1.0 when lying still). Returns a negative value on a read error.
float adxlTotalG() {
  uint8_t b[6];
  if (!adxlRead(0x32, b, 6)) return -1;
  int16_t x = (int16_t)(b[1] << 8 | b[0]);
  int16_t y = (int16_t)(b[3] << 8 | b[2]);
  int16_t z = (int16_t)(b[5] << 8 | b[4]);
  const float G_PER_LSB = 0.0039;  // full-resolution mode: 3.9 mg per step
  return sqrt((float)x * x + (float)y * y + (float)z * z) * G_PER_LSB;
}

// ---- Fall detection ---------------------------------------------------------------

enum FallState { WATCHING, FREEFALL, WAIT_STILL };
FallState fallState = WATCHING;
unsigned long stateAt = 0;    // when free fall started / when it last moved
unsigned long impactAt = 0;
unsigned long lastPrint = 0;
float peakG = 0;              // hardest hit seen since the free fall started
bool sensorOk = false;
int readErrors = 0;

void checkFall() {
  if (!sensorOk) return;
  float total = adxlTotalG();
  if (total < 0) {
    if (++readErrors == 50) Serial.println("ADXL345 stopped answering. Check the SDA/SCL wires. SOS button still works.");
    return;
  }
  readErrors = 0;
  unsigned long now = millis();

  if (now - lastPrint > 1000 && fallState == WATCHING) {
    Serial.printf("accel %.2f g\n", total);
    lastPrint = now;
  }

  switch (fallState) {
    case WATCHING:
      if (total < FREEFALL_G) { fallState = FREEFALL; stateAt = now; peakG = 0; Serial.println("Free fall..."); }
      break;
    case FREEFALL:
      if (total > peakG) peakG = total;
      if (total > IMPACT_G) {
        fallState = WAIT_STILL; impactAt = stateAt = now;
        Serial.printf("Impact %.2f g after free fall. Waiting 3 s to see if it lies still\n", total);
      } else if (now - stateAt > IMPACT_WINDOW_MS) {
        fallState = WATCHING;
        Serial.printf("No hard impact (peak %.2f g, needs > %.1f g): not a fall\n", peakG, IMPACT_G);
      }
      break;
    case WAIT_STILL:
      if (fabs(total - 1.0) > STILL_TOLERANCE_G) {
        // Bounces in the first second after impact are normal; moving after that means she is up.
        if (now - impactAt > 1000) { fallState = WATCHING; Serial.println("Moving after impact: not a fall"); }
        else stateAt = now;
      } else if (now - stateAt > STILL_MS) {
        fallState = WATCHING;
        Serial.println("Lying still after the impact: FALL");
        raiseAlert("fall");
      }
      break;
  }
}

// ---------------------------------------------------------------------------------

void setup() {
  Serial.begin(115200);
  delay(200);
  Serial.println("\nElderEcho pendant starting");
  pinMode(LED, OUTPUT);
  pinMode(BOOT_BUTTON, INPUT_PULLUP);
  pinMode(SOS_BUTTON, INPUT_PULLUP);

  Wire.begin(SDA_PIN, SCL_PIN);
  Wire.setClock(400000);
  sensorOk = adxlBegin();
  if (!sensorOk) {
    Serial.println("ADXL345 not found. Check wiring (VCC 3V3, GND, SDA 21, SCL 22). SOS button still works.");
  }

  connectWiFi();
  Serial.println(sensorOk ? "Ready. Drop it on a towel to test a fall, or press BOOT for SOS."
                          : "Ready. Press BOOT for SOS.");
}

void loop() {
  if (buttonPressed()) raiseAlert("sos");
  checkFall();
  if (WiFi.status() != WL_CONNECTED) {
    static unsigned long lastTry = 0;
    if (millis() - lastTry > 15000) { lastTry = millis(); connectWiFi(); }
  }
  delay(5);  // ~200 readings per second, matching the sensor
}
