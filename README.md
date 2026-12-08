# AutoRx BLE Telemetry Broadcaster

A lightweight Python script for Raspberry Pi that listens for [radiosonde_auto_rx](https://github.com) JSON telemetry packets over UDP and rebroadcasts the data locally via Bluetooth Low Energy (BLE) advertisements. Questions or comments? [Email me](mailto:gregg@invisiblemountainllc.com)

## Features
- **Compact 27-Byte Binary Payload:** Packs 9 key telemetry fields (`callsign`, `latitude`, `longitude`, `altitude`, `speed`, `heading`, `time`, `vel_v`, `vel_h`) into a standard 31-byte BLE manufacturer-specific advertisement packet (`0x3027`).
- **Smart Power & Duty-Cycle Management:**
  - **Active Mode:** Broadcasts every **100–150 ms** (updating payload every **1.0 s**) while the sonde is actively moving.
  - **Slow Mode:** Drops to a **10-second** broadcast interval after **15 minutes** of no movement or lost signal.
  - **Auto-Stop:** Halts BLE advertising completely after **2 hours** stationary/lost, automatically waking back up if a new callsign is detected.
- **Zero External Python Dependencies:** Uses only the Python 3 standard library (`socket`, `struct`, `json`, `subprocess`) alongside native Linux BlueZ tools (`hciconfig` and `hcitool`).

## Requirements
- **Hardware:** Raspberry Pi with onboard Bluetooth (`hci0`)
- **OS & Tools:** Raspberry Pi OS (or Linux) with `bluez` utilities installed (`hcitool`, `hciconfig`)
- **Python:** Python 3.7+
- **Permissions:** `sudo` privileges (required to stop the `bluetooth` service and write raw HCI commands to `hci0`)

### Verifying & Installing BlueZ Utilities
1. Check if `hcitool` and `hciconfig` are installed:
   ```bash
   which hcitool hciconfig
   ```
2. If either command is missing, install the `bluez` package:
   ```bash
   sudo apt update && sudo apt install -y bluez
   ```
3. Verify your Bluetooth adapter (`hci0`) is detected:
   ```bash
   hciconfig -a
   ```
### Check and Unblock Bluetooth (`rfkill`)

On headless or fresh Raspberry Pi OS (Trixie) installations, Bluetooth is often soft-blocked at the kernel level until a wireless regulatory country code is configured.

#### Quick One-Liner (Unblock & Persist)
Replace `US` with your two-letter ISO country code (e.g., `GB`, `CA`, `DE`) and run:
```bash
sudo raspi-config nonint do_wifi_country US && sudo rfkill unblock bluetooth && rfkill list bluetooth
```

#### If you didn't execute the Quick One-Liner, do this Step-by-Step Verification instead
1. **Check the current block status:**
   ```bash
   rfkill list bluetooth
   ```
   If the output shows `Soft blocked: yes`, the kernel is blocking the radio.

2. **Unblock the Bluetooth radio immediately:**
   ```bash
   sudo rfkill unblock bluetooth
   ```

3. **Prevent re-blocking on reboot:**
   Set your wireless country code non-interactively (or via `sudo raspi-config` > **Localisation Options** > **WLAN Country**):
   ```bash
   sudo raspi-config nonint do_wifi_country US
   ```

   
## Configuration
Edit the constants at the top of the script to adjust network or timing behavior:

| Variable | Default | Description |
| :--- | :--- | :--- |
| `UDP_IP` | `"0.0.0.0"` | Interface IP to listen on (or use "127.0.0.1" for local only) |
| `UDP_PORT` | `55673` | UDP port matching AutoRx `PAYLOAD_SUMMARY` output |
| `ACTIVE_UPDATE_INTERVAL` | `1.0` | Payload refresh rate (seconds) during active tracking |
| `SLOW_UPDATE_INTERVAL` | `10.0` | Payload refresh rate (seconds) in slow mode |
| `SLOW_THRESHOLD` | `900` (15m) | Stationary/lost time before switching to slow mode |
| `STOP_THRESHOLD` | `7200` (2h) | Stationary/lost time before stopping BLE broadcasts |

## BLE Payload Specification (`27 Bytes`)
Packed in native little-endian format (`=9siiHHBHhB`) inside a `0xFF` Manufacturer Specific Data header (`0x3027`):

| Offset | Type | Field | Scaling / Notes |
| :--- | :--- | :--- | :--- |
| `0–8` | `9s` | Callsign | Null-padded ASCII (`DFM-` prefix stripped, max 8 chars) |
| `9–12` | `int32` | Latitude | Degrees × `1,000,000` |
| `13–16` | `int32` | Longitude | Degrees × `1,000,000` |
| `17–18` | `uint16` | Altitude | Meters (`0` to `65535`) |
| `19–20` | `uint16` | Speed | m/s × `100` |
| `21` | `uint8` | Heading | Mapped `0–360°` to `0–255` |
| `22–23` | `uint16` | Time | Seconds of day divided by `2` (`0` to `43199`) |
| `24–25` | `int16` | Vertical Velocity | cm/s (`vel_v` × `100`) |
| `26` | `uint8` | Horizontal Velocity | `vel_h` × `2` |

## Usage

1. **Configure AutoRx:** Ensure `radiosonde_auto_rx` is configured to send `PAYLOAD_SUMMARY` UDP packets to port `55673`.
2. **Create ble_broadcaster.py** Create the ble_broadcaster.py file on your Raspberry Pi.
   ```bash
   sudo nano ble_broadcaster.py
   ```   
3. **Make the script executable:**
   ```bash
   sudo chmod +x ble_broadcaster.py
   ```
4. **Run the broadcaster:** Make sure the ble_broadcaster.py runs with no errors.
   ```bash
   sudo python3 ble_broadcaster.py
   ```
   *(Note: The script automatically stops the system `bluetooth` daemon on startup so it can take exclusive control of `hci0`.)*

## Running on Boot (Optional)
To run automatically in the background as a `systemd` service, (replacing '/home/pi' with the location of the ble_broadcaster.py script):
1. Create a service file with `sudo nano /etc/systemd/system/autorx-ble.service`:
   ```ini
   [Unit]
   Description=AutoRx UDP JSON to BLE Broadcaster Service
   # Force systemd to wait until the network is up, but ignore the bluetooth target state
   After=network-online.target
   Wants=network-online.target
   # Explicitly stop or prevent standard bluetooth managers from conflicting
   Conflicts=bluetooth.service

   [Service]
   Type=simple
   User=root
   WorkingDirectory=/home/pi/ble_broadcaster
   # Give the Linux kernel 5 seconds to load the hcitool/hci0 hardware stack before executing
   ExecStartPre=/bin/sleep 5
   # FIX: Points to your copied working script asset
   ExecStart=/usr/bin/python3 /home/pi/ble_broadcaster.py
   Restart=always
   RestartSec=5
   StandardOutput=journal
   StandardError=journal

   [Install]
   WantedBy=multi-user.target
   ```
2. Enable and start the service:
   ```bash
   sudo systemctl daemon-reload
   sudo systemctl enable --now autorx-ble.service
   ```

