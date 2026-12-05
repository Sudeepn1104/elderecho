# ElderEcho pendant (ESP32 + ADXL345)

When the pendant detects a fall, or you press its button, it starts the same emergency flow as the dashboard's "Simulate fall" button: Amma gets the "are you okay?" call, then the family, then the ambulance (simulated).

| Trigger | How |
|---|---|
| **Fall detection** | ADXL345 (GY-291) sensor: free fall, then an impact, then lying still for 3 seconds |
| **SOS / backup** | Press the board's **BOOT** button (or an optional button on GPIO4 → GND) |

The pendant calls `POST /api/demo/fall` on the backend. No device key is needed.

## Wiring (GY-291 board)

| ADXL345 (GY-291) | ESP32 |
|---|---|
| VCC | 3V3 |
| GND | GND |
| SDA | GPIO 21 |
| SCL | GPIO 22 |
| CS, SDO, INT1, INT2 | leave unconnected |

Use **3V3**, not 5V. Optional SOS button: one leg to **GPIO 4**, the other to **GND**.

## One-time setup (about 15 minutes)

1. Install the **Arduino IDE** (arduino.cc → Software).
2. Add ESP32 support. Go to *File → Preferences → Additional boards manager URLs* and paste this link:
   `https://espressif.github.io/arduino-esp32/package_esp32_index.json`
   Then go to *Tools → Board → Boards Manager*, search **esp32** (by Espressif) and click Install.
3. No extra library is needed: the code reads the ADXL345 directly.
4. If Windows doesn't see the board when you plug it in, install the USB driver: **CP2102** or **CH340** (the chip's name is printed near the USB port). Use a USB cable that carries **data**. Some cables only charge.

## Flash it

1. In this folder, copy `secrets.example.h` to `secrets.h` and fill it in:
   - `WIFI_SSID` / `WIFI_PASS`: your **phone hotspot** name and password. Set the hotspot to 2.4 GHz, because the ESP32 can't see 5 GHz networks.
   - `BACKEND_URL`: where the server is running. Either the cloudflared `https://...` link, or the laptop's address on the same hotspot, like `http://192.168.43.10:8000` (start the server with `--host 0.0.0.0` for that one).

   `secrets.h` is ignored by git, so it never gets pushed.
2. Open `pendant.ino` in the Arduino IDE.
3. Choose *Tools → Board → esp32 → ESP32 Dev Module* and *Tools → Port → the COM port that appeared*.
4. Click **Upload** (→). If it stops at "Connecting....", hold the **BOOT** button until the upload starts.
5. Open *Tools → Serial Monitor* and set it to **115200** baud. You should see `ADXL345 found`, `Wi-Fi connected` and then `Ready`. While it rests on the table, it prints `accel 1.00 g` (roughly) every second.

Don't hold BOOT while plugging the board in or pressing EN/reset. That puts it into upload mode instead of running the program.

## What the LED means

| LED | Meaning |
|---|---|
| slow blinking | connecting to Wi-Fi |
| off | ready |
| on | sending an alert |
| 3 long flashes | alert delivered, the call should start |
| 10 fast flashes | alert failed: read the Serial Monitor |

After an alert, the pendant ignores new alerts for 10 seconds.

## Fall demo on stage

1. Before the demo, check the Serial Monitor shows `ADXL345 found` and `Ready`, and the dashboard is open.
2. Hold the pendant about 50 cm to 1 m above the table and **let go** onto a folded towel or a thin mat.
3. Leave it lying still. After 3 seconds the Serial Monitor shows `FALL`, the LED gives 3 long flashes, and Amma's "are you okay?" call starts.
4. If the drop isn't detected, press **BOOT**. It starts the same flow.

The fall rule: free fall (under 0.4 g), then an impact (over 2.5 g) within 1 second, then lying still for 3 seconds. Picking it up within those 3 seconds cancels it, the same as someone getting up after a stumble.

**Practise the drop before the demo.** After every drop the Serial Monitor prints the impact, for example `No hard impact (peak 1.80 g, needs > 2.5 g)`. A thick cushion absorbs the hit; if that happens, use a thinner towel, drop it from higher, or lower `IMPACT_G` at the top of `pendant.ino` to `2.0` and upload again.

## What the Serial Monitor replies mean

| Reply | Meaning |
|---|---|
| `200` | Alert delivered, the emergency flow started |
| `409` | An emergency is already running. Close it on the dashboard first |
| `500` | The server is missing `HEYKOALA_API_KEY` or `PUBLIC_BASE_URL` in its `.env` |
| `-1` or a connection error | Wrong `BACKEND_URL`, the tunnel is down, or the laptop isn't on the same hotspot |
