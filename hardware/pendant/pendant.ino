// ElderEcho pendant (Build Kit Step 9)
//
// Today:  press the ESP32's BOOT button (or a button on GPIO4 to GND)  ->  "sos" alert.
// Later:  plug in an MPU6050 (SDA 21, SCL 22), set USE_MPU6050 to 1     ->  "fall" alerts too.
//
// An alert blinks the onboard LED and sends:
//   POST BACKEND_URL/api/device/event
//   header X-Device-Key: DEVICE_KEY
//   body   {"type": "sos"}  or  {"type": "fall"}
// The backend then starts the "Amma, are you okay?" emergency call.
//
// LED (GPIO2):  slow blink = connecting to Wi-Fi,  off = ready,
//               3 long flashes = alert delivered,  10 fast flashes = alert failed.
// Open Tools > Serial Monitor at 115200 baud to see what it is doing.

#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include "secrets.h"

// ---- Switch fall detection on when the MPU6050 is wired up --------------------
#define USE_MPU6050 0

#if USE_MPU6050
#include <Wire.h>
#include <Adafruit_MPU6050.h>
#include <Adafruit_Sensor.h>
Adafruit_MPU6050 mpu;
#endif

// ---- Pins ---------------------------------------------------------------------
const int BOOT_BUTTON = 0;   // built-in BOOT button, reads LOW when pressed
const int SOS_BUTTON  = 4;   // optional external button between GPIO4 and GND
const int LED         = 2;   // onboard LED

// ---- Timing (kit values) ------------------------------------------------------
const unsigned long COOLDOWN_MS  = 10000;  // wait 10 s before another alert
const unsigned long DEBOUNCE_MS  = 50;

// Fall = free fall (< 0.4 g), then an impact (> 2.5 g) within 1 s, then lying still for 3 s.
const float FREEFALL_G = 0.4;
const float IMPACT_G   = 2.5;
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

bool sendAlert(const char *type) {
  connectWiFi();
  if (WiFi.status() != WL_CONNECTED) return false;

  WiFiClientSecure client;
  client.setInsecure();  // hackathon shortcut: accept the tunnel's certificate without checking it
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

// ---- Fall detection ---------------------------------------------------------------

#if USE_MPU6050
enum FallState { WATCHING, FREEFALL, WAIT_STILL };
FallState fallState = WATCHING;
unsigned long stateAt = 0;    // when free fall started / when she was last seen moving
unsigned long impactAt = 0;
unsigned long lastPrint = 0;
bool mpuOk = false;

void checkFall() {
  if (!mpuOk) return;
  sensors_event_t a, g, temp;
  mpu.getEvent(&a, &g, &temp);
  float total = sqrt(a.acceleration.x * a.acceleration.x +
                     a.acceleration.y * a.acceleration.y +
                     a.acceleration.z * a.acceleration.z) / 9.81;  // in g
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
      if (total > IMPACT_G) { fallState = WAIT_STILL; impactAt = stateAt = now; Serial.println("Impact after free fall"); }
      else if (now - stateAt > IMPACT_WINDOW_MS) fallState = WATCHING;
      break;
    case WAIT_STILL:
      if (fabs(total - 1.0) > STILL_TOLERANCE_G) {
        // Bounces in the first second after impact are normal; moving after that means she is up.
        if (now - impactAt > 1000) { fallState = WATCHING; Serial.println("Moving after impact: not a fall"); }
        else stateAt = now;
      } else if (now - stateAt > STILL_MS) {
        fallState = WATCHING;
        raiseAlert("fall");
      }
      break;
  }
}
#endif

// ---------------------------------------------------------------------------------

void setup() {
  Serial.begin(115200);
  delay(200);
  Serial.println("\nElderEcho pendant starting");
  pinMode(LED, OUTPUT);
  pinMode(BOOT_BUTTON, INPUT_PULLUP);
  pinMode(SOS_BUTTON, INPUT_PULLUP);

#if USE_MPU6050
  Wire.begin(21, 22);
  if (!mpu.begin()) {
    Serial.println("MPU6050 not found. Check wiring (VCC 3V3, GND, SDA 21, SCL 22). SOS button still works.");
  } else {
    mpuOk = true;
    mpu.setAccelerometerRange(MPU6050_RANGE_8_G);  // impacts go above 2.5 g
    mpu.setFilterBandwidth(MPU6050_BAND_21_HZ);
    Serial.println("MPU6050 ready: fall detection on");
  }
#else
  Serial.println("Fall detection off (USE_MPU6050 = 0). SOS button only.");
#endif

  connectWiFi();
  Serial.println("Ready. Press BOOT for SOS.");
}

void loop() {
  if (buttonPressed()) raiseAlert("sos");
#if USE_MPU6050
  checkFall();
#endif
  if (WiFi.status() != WL_CONNECTED) {
    static unsigned long lastTry = 0;
    if (millis() - lastTry > 15000) { lastTry = millis(); connectWiFi(); }
  }
  delay(10);
}
