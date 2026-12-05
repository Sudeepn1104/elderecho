// Copy this file to secrets.h (same folder) and fill in your values.
// secrets.h is ignored by git, so your Wi-Fi password and device key never get pushed.

#define WIFI_SSID   "your-phone-hotspot-name"
#define WIFI_PASS   "your-hotspot-password"

// Public HTTPS address of the backend (the cloudflared link), no slash at the end.
#define BACKEND_URL "https://example.trycloudflare.com"

// Must match DEVICE_KEY in the backend's .env
#define DEVICE_KEY  "change-me"
