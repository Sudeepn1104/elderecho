# ElderEcho pendant (ESP32)

Pressing the button on the pendant starts the same emergency flow as "Simulate fall": Amma gets the "are you okay?" call, then Ravi, then Meena, then the ambulance (simulated).

| What you have | What works |
|---|---|
| ESP32 only (now) | **SOS**: press the board's **BOOT** button |
| + a push button on GPIO4 → GND | SOS from the bigger button too |
| + MPU6050 sensor | **Fall detection**: set `USE_MPU6050` to `1` in `pendant.ino` |

## One-time setup (about 15 minutes)

1. Install the **Arduino IDE** (arduino.cc → Software).
2. Add ESP32 support. Go to *File → Preferences → Additional boards manager URLs* and paste this link:
   `https://espressif.github.io/arduino-esp32/package_esp32_index.json`
   Then go to *Tools → Board → Boards Manager*, search **esp32** (by Espressif) and click Install.
3. Only when you have the MPU6050: go to *Tools → Manage Libraries*, search **Adafruit MPU6050** and install it. Say yes when it offers to install its dependencies.
4. If Windows doesn't see the board when you plug it in, install the USB driver: **CP2102** or **CH340** (the chip's name is printed near the USB port). Use a USB cable that carries **data**. Some cables only charge.

## Flash it

1. In this folder, copy `secrets.example.h` to `secrets.h` and fill it in:
   - `WIFI_SSID` / `WIFI_PASS`: your **phone hotspot** name and password. Set the hotspot to 2.4 GHz, because the ESP32 can't see 5 GHz networks.
   - `BACKEND_URL`: the cloudflared `https://...` link Sudeep's server is running on.
   - `DEVICE_KEY`: the same value as `DEVICE_KEY` in the backend's `.env` (ask Sudeep).

   `secrets.h` is ignored by git, so it never gets pushed.
2. Open `pendant.ino` in the Arduino IDE.
3. Choose *Tools → Board → esp32 → ESP32 Dev Module* and *Tools → Port → the COM port that appeared*.
4. Click **Upload** (→). If it stops at "Connecting....", hold the **BOOT** button until the upload starts.
5. Open *Tools → Serial Monitor* and set it to **115200** baud. You should see `Wi-Fi connected` and then `Ready`.

Don't hold BOOT while plugging the board in or pressing EN/reset. That puts it into upload mode instead of running the program.

## What the LED means

| LED | Meaning |
|---|---|
| slow blinking | connecting to Wi-Fi |
| off | ready |
| on | sending an alert |
| 3 long flashes | alert delivered, the call should start |
| 10 fast flashes | alert failed: read the Serial Monitor |

After an alert, the pendant ignores new presses for 10 seconds.

## Test without the full backend

The Serial Monitor prints the server's reply. `404` means Sudeep's `/api/device/event` endpoint isn't there yet. `401` or `403` means `DEVICE_KEY` doesn't match.

## Wiring for the MPU6050 (later)

| MPU6050 | ESP32 |
|---|---|
| VCC | 3V3 |
| GND | GND |
| SDA | GPIO 21 |
| SCL | GPIO 22 |

Optional SOS button: one leg to **GPIO 4**, the other to **GND**.

Fall rule (from the kit): free fall (under 0.4 g), then an impact (over 2.5 g) within 1 second, then lying still for 3 seconds. If she gets up and moves after the impact, it's not counted as a fall. For the demo, drop it on a cushion.
