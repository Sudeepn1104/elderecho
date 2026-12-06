// Copy this file to secrets.h (same folder) and fill in your values.
// secrets.h is ignored by git so your Wi-Fi password and device key never get pushed.

#define WIFI_SSID   "your-phone-hotspot-name"
#define WIFI_PASS   "your-hotspot-password"

// Public HTTPS address of the backend (cloudflared / ngrok link), no trailing slash.
#define BACKEND_URL "https://example.trycloudflare.com"

// Must match DEVICE_KEY in the backend's .env.
// The pendant sends this in the X-Device-Key header on every POST.
#define DEVICE_KEY  "change-me"

// Hardware notes (ADXL345 edition):
//   ADXL345 wired I2C: SDA → GPIO 21, SCL → GPIO 22, I2C address 0x53
//   SOS button: GPIO 4 to GND  (or use the built-in BOOT button on GPIO 0)
//   OK  button: GPIO 5 to GND  (press to close an active incident — "elder is fine")
