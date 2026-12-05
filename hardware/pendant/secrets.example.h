// Copy this file to secrets.h (same folder) and fill in your values.
// secrets.h is ignored by git, so your Wi-Fi password never gets pushed.

#define WIFI_SSID   "your-phone-hotspot-name"
#define WIFI_PASS   "your-hotspot-password"

// Address of the backend, no slash at the end. Either:
//   the cloudflared link the server is running on:  "https://example.trycloudflare.com"
//   or the laptop on the same hotspot:              "http://192.168.43.10:8000"
#define BACKEND_URL "https://example.trycloudflare.com"
