// ElderEcho pendant — ADXL345 edition
//
// Hardware wiring:
//   ADXL345  SDA → GPIO 21,  SCL → GPIO 22  (I2C address 0x53)
//   SOS button (GPIO 4)  → short press = "sos"
//   OK  button (GPIO 5)  → press = "ok" (elder is fine, closes active incident)
//   Onboard BOOT button (GPIO 0) also sends SOS (convenient for testing)
//   LED  GPIO 2
//
// Fall detection sequence:
//   1. Free-fall (<0.4 g total acceleration)
//   2. Impact    (>2.5 g) within 1 s of free-fall
//   3. Still     (|total − 1g| < 0.3 g) for 2 s  → POST type=fall
//
// All alerts POST to:
//   BACKEND_URL/api/device/event
//   Header: X-Device-Key: DEVICE_KEY
//   Body:   {"type":"fall"|"sos"|"ok"}
//
// LED:  slow blink = connecting,  off = ready,
//       3 long flashes = delivered,  10 fast flashes = failed.

#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <Wire.h>
#include <Adafruit_Sensor.h>
#include <Adafruit_ADXL345_U.h>
#include "secrets.h"

// ---- Accelerometer ----------------------------------------------------------------
Adafruit_ADXL345_Unified adxl = Adafruit_ADXL345_Unified(12345);
bool accelOk = false;

// ---- Pins -------------------------------------------------------------------------
const int BOOT_BUTTON = 0;   // built-in BOOT button, LOW when pressed
const int SOS_BUTTON  = 4;   // external SOS button between GPIO4 and GND
const int OK_BUTTON   = 5;   // external OK  button between GPIO5 and GND
const int LED         = 2;   // onboard LED

// ---- Timing -----------------------------------------------------------------------
const unsigned long COOLDOWN_MS      = 10000;  // 10 s between alerts
const unsigned long DEBOUNCE_MS      = 50;

// Fall thresholds (matches comment in original)
const float          FREEFALL_G        = 0.4f;
const float          IMPACT_G          = 2.5f;
const unsigned long  IMPACT_WINDOW_MS  = 1000;
const unsigned long  STILL_MS          = 2000;  // 2 s still (tightened from 3 s)
const float          STILL_TOLERANCE_G = 0.3f;

unsigned long lastAlertMs = 0;
bool          alertedOnce = false;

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

bool sendAlert(const char *type) {
  connectWiFi();
  if (WiFi.status() != WL_CONNECTED) return false;

  WiFiClientSecure client;
  client.setInsecure();  // accept the tunnel certificate without chain verification
  HTTPClient http;
  String url = String(BACKEND_URL) + "/api/device/event";
  if (!http.begin(client, url)) {
    Serial.println("Could not open " + url);
    return false;
  }
  http.setTimeout(10000);
  http.addHeader("Content-Type", "application/json");
  http.addHeader("X-Device-Key", DEVICE_KEY);
  String body = String("{\"type\":\"") + type + "\"}";
  Serial.printf("POST %s %s\n", url.c_str(), body.c_str());
  int code = http.POST(body);
  String reply = http.getString();
  http.end();
  Serial.printf("Server replied %d: %s\n", code, reply.c_str());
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
  digitalWrite(LED, HIGH);
  bool ok = sendAlert(type);
  digitalWrite(LED, LOW);
  if (ok) blink(3, 600, 300);
  else    blink(10, 80, 80);
}

// ---- Buttons -----------------------------------------------------------------------

// Returns the type of button press: "sos", "ok", or nullptr.
const char *checkButtons() {
  static bool  lastSos = false, lastOk = false;
  static unsigned long sosAt = 0, okAt = 0;

  bool sosDn = digitalRead(BOOT_BUTTON) == LOW || digitalRead(SOS_BUTTON) == LOW;
  bool okDn  = digitalRead(OK_BUTTON)   == LOW;

  unsigned long now = millis();
  const char *result = nullptr;

  if (sosDn != lastSos && now - sosAt > DEBOUNCE_MS) {
    lastSos = sosDn; sosAt = now;
    if (sosDn) result = "sos";
  }
  if (okDn != lastOk && now - okAt > DEBOUNCE_MS) {
    lastOk = okDn; okAt = now;
    if (okDn) result = "ok";
  }
  return result;
}

// ---- Fall detection (ADXL345) -------------------------------------------------------

enum FallState { WATCHING, FREEFALL, WAIT_STILL };
FallState    fallState = WATCHING;
unsigned long stateAt  = 0;
unsigned long impactAt = 0;
unsigned long lastPrint = 0;

void checkFall() {
  if (!accelOk) return;
  sensors_event_t event;
  adxl.getEvent(&event);
  float ax = event.acceleration.x, ay = event.acceleration.y, az = event.acceleration.z;
  float total = sqrt(ax*ax + ay*ay + az*az) / 9.81f;  // convert m/s² → g

  unsigned long now = millis();
  if (now - lastPrint > 500) {
    Serial.printf("accel %.2f g  state %d\n", total, fallState);
    lastPrint = now;
  }

  switch (fallState) {
    case WATCHING:
      if (total < FREEFALL_G) { fallState = FREEFALL; stateAt = now; }
      break;
    case FREEFALL:
      if (total > IMPACT_G) {
        fallState = WAIT_STILL; impactAt = stateAt = now;
        Serial.println("Impact after free-fall");
      } else if (now - stateAt > IMPACT_WINDOW_MS) {
        fallState = WATCHING;
      }
      break;
    case WAIT_STILL:
      if (fabs(total - 1.0f) > STILL_TOLERANCE_G) {
        // Bounces in the first second after impact are normal
        if (now - impactAt > 1000) { fallState = WATCHING; Serial.println("Moving after impact — not a fall"); }
        else stateAt = now;
      } else if (now - stateAt > STILL_MS) {
        fallState = WATCHING;
        raiseAlert("fall");
      }
      break;
  }
}

// ---------------------------------------------------------------------------------

void setup() {
  Serial.begin(115200);
  delay(200);
  Serial.println("\nElderEcho pendant (ADXL345) starting");
  pinMode(LED, OUTPUT);
  pinMode(BOOT_BUTTON, INPUT_PULLUP);
  pinMode(SOS_BUTTON,  INPUT_PULLUP);
  pinMode(OK_BUTTON,   INPUT_PULLUP);

  Wire.begin(21, 22);  // SDA 21, SCL 22
  if (!adxl.begin()) {
    Serial.println("ADXL345 not found. Check wiring (VCC 3V3, GND, SDA 21, SCL 22, addr 0x53). SOS/OK buttons still work.");
  } else {
    accelOk = true;
    adxl.setRange(ADXL345_RANGE_16_G);  // wide range to catch >2.5 g impacts
    Serial.println("ADXL345 ready: fall detection ON");
  }

  connectWiFi();
  Serial.println("Ready. Press SOS button for SOS, OK button to signal you are fine.");
}

void loop() {
  const char *btn = checkButtons();
  if (btn) raiseAlert(btn);

  checkFall();

  if (WiFi.status() != WL_CONNECTED) {
    static unsigned long lastTry = 0;
    if (millis() - lastTry > 15000) { lastTry = millis(); connectWiFi(); }
  }
  delay(10);
}
