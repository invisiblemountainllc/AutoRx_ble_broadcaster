#!/usr/bin/env python3
import json
import socket
import struct
import subprocess
import sys
import time

# ==========================================
# Configuration
# ==========================================
UDP_IP = "0.0.0.0"
UDP_PORT = 55673

# Broadcast intervals (seconds)
ACTIVE_UPDATE_INTERVAL = 1.0  # Normal update rate
SLOW_UPDATE_INTERVAL = 10.0  # Rate after 15 mins stationary / lost signal

# Stationary / signal-loss thresholds (seconds)
SLOW_THRESHOLD = 15 * 60  # 15 minutes
STOP_THRESHOLD = 1 * 3600  # 1 hour

# Coordinate change tolerance (~0.11 meters at 1e-6 degrees)
COORD_EPSILON = 1e-6

# 27-byte tight-packed format (=9siiHHBHhB)
STRUCT_FORMAT = "=9siiHHBHhB"

# Track current hardware advertising state ('active', 'slow', 'stopped', None)
current_hw_mode = None


def set_ble_advertising_mode(mode):
  """Adjusts hardware BLE advertising interval or disables radio based on state."""
  global current_hw_mode
  if current_hw_mode == mode:
    return

  # 1. Disable advertising before changing parameters
  subprocess.run(
      "sudo hcitool -i hci0 cmd 0x08 0x000A 00", shell=True, capture_output=True
  )

  if mode == "stopped":
    current_hw_mode = "stopped"
    print("BLE Hardware: Advertising STOPPED (2 hours stationary/lost).")
    return

  if mode == "slow":
    # Min/Max interval = 10.0s (10000ms / 0.625ms = 16000 = 0x3E80 -> little-endian: 80 3E)
    interval_hex = "80 3E 80 3E"
    label = "SLOW (10s interval)"
  else:
    # Active mode: Min 100ms (0x00A0), Max 150ms (0x00F0)
    interval_hex = "A0 00 F0 00"
    label = "ACTIVE (100-150ms interval)"

  subprocess.run(
      f"sudo hcitool -i hci0 cmd 0x08 0x0006 {interval_hex} 03 00 00 00 00 00"
      " 00 00 00 07 00",
      shell=True,
      capture_output=True,
  )
  subprocess.run(
      "sudo hcitool -i hci0 cmd 0x08 0x000A 01", shell=True, capture_output=True
  )
  current_hw_mode = mode
  print(f"BLE Hardware: Switched to {label}.")


def setup_ble_hardware():
  """Pre-cleans hardware state and initializes primary BLE advertising on hci0."""
  print("Initializing Raspberry Pi BLE hardware...")

  subprocess.run(
      "sudo systemctl stop bluetooth", shell=True, capture_output=True
  )
  subprocess.run("sudo hciconfig hci0 down", shell=True, capture_output=True)
  subprocess.run("sudo hciconfig hci0 up", shell=True, capture_output=True)

  # Start stopped until the first telemetry packet arrives
  set_ble_advertising_mode("stopped")
  print("BLE Transmitter ready (waiting for first packet)!")


def update_primary_advertisement_data(payload_bytes, mode="active"):
  """Writes 27-byte Telemetry payload into primary advertisement register (0x0008)."""
  set_ble_advertising_mode(mode)
  if mode == "stopped":
    return

  # Header format: Length (30 / 0x1E) + AD Type (0xFF) + Company ID (0x3027 -> 0x27, 0x30)
  header = bytes([30, 0xFF, 0x27, 0x30])
  full_packet = header + payload_bytes  # 4 + 27 = 31 bytes total

  # Prepend payload length byte (31 / 0x1F) for HCI command parameter
  final_payload = bytes([31]) + full_packet

  # Pad out buffer to 32 bytes for HCI command format
  if len(final_payload) < 32:
    final_payload += b"\x00" * (32 - len(final_payload))

  hex_str = " ".join(f"{b:02x}" for b in final_payload)

  try:
    # Disable advertising before writing register (Bluetooth Spec 7.8.7)
    subprocess.run(
        "sudo hcitool -i hci0 cmd 0x08 0x000A 00",
        shell=True,
        capture_output=True,
    )

    # Write 31-byte packet to register 0x0008
    subprocess.run(
        f"sudo hcitool -i hci0 cmd 0x08 0x0008 {hex_str}",
        shell=True,
        capture_output=True,
        text=True,
    )

    # Re-enable advertising
    subprocess.run(
        "sudo hcitool -i hci0 cmd 0x08 0x000A 01",
        shell=True,
        capture_output=True,
    )

  except Exception as e:
    print(f"Hardware Write Error: {e}")


def clean_callsign(raw_callsign):
  """Strips 'DFM-' prefix if present and truncates to 8 characters."""
  cs = str(raw_callsign)
  if cs.startswith("DFM-"):
    cs = cs[4:]
  return cs[:8]


def pack_telemetry(payload):
  """Packs the 9 selected AutoRx JSON fields into exactly 27 bytes."""
  callsign = (
      clean_callsign(payload.get("callsign", "UNKNOWN"))
      .encode("ascii", errors="ignore")
      .ljust(9, b"\x00")
  )
  lat_e6 = int(round(float(payload.get("latitude", 0.0)) * 1_000_000))
  lon_e6 = int(round(float(payload.get("longitude", 0.0)) * 1_000_000))
  alt_m = max(0, min(65535, int(round(float(payload.get("altitude", 0.0))))))
  speed_x100 = max(
      0, min(65535, int(round(float(payload.get("speed", 0.0)) * 100)))
  )
  heading_256 = (
      int(round((float(payload.get("heading", 0.0)) % 360.0) * 256.0 / 360.0))
      & 0xFF
  )

  time_str = str(payload.get("time", "00:00:00"))
  try:
    parts = [int(x) for x in time_str.split(":")]
    raw_sec = max(0, min(86399, parts[0] * 3600 + parts[1] * 60 + parts[2]))
    sec_of_day = raw_sec // 2  # Scales 0-86399 to 0-43199 to fit uint16 ('H')
  except (ValueError, IndexError):
    sec_of_day = 0

  vel_v_cms = max(
      -32768, min(32767, int(round(float(payload.get("vel_v", 0.0)) * 100)))
  )
  vel_h_half = max(0, min(255, int(round(float(payload.get("vel_h", 0.0)) * 2))))

  return struct.pack(
      STRUCT_FORMAT,
      callsign,
      lat_e6,
      lon_e6,
      alt_m,
      speed_x100,
      heading_256,
      sec_of_day,
      vel_v_cms,
      vel_h_half,
  )


def main():
  assert (
      struct.calcsize(STRUCT_FORMAT) == 27
  ), "STRUCT_FORMAT must be exactly 27 bytes!"
  setup_ble_hardware()

  sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
  sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
  sock.bind((UDP_IP, UDP_PORT))
  # Wake up every 1.0 second if no UDP packets arrive so timers still run
  sock.settimeout(1.0)
  print(f"Listening for AutoRx UDP packets on port {UDP_PORT}...")

  # State per callsign:
  # {callsign: {"lat": float, "lon": float, "last_moved": float, "last_tx": float, "stopped": bool}}
  sonde_states = {}
  active_callsign = None

  while True:
    try:
      data = None
      try:
        data, addr = sock.recvfrom(2048)
      except socket.timeout:
        pass

      now = time.monotonic()

      # 1. Process incoming UDP packet if one arrived
      if data is not None:
        payload = json.loads(data.decode("utf-8"))

        if payload.get("type") in (None, "PAYLOAD_SUMMARY"):
          callsign = clean_callsign(payload.get("callsign", "UNKNOWN"))
          lat = float(payload.get("latitude", 0.0))
          lon = float(payload.get("longitude", 0.0))

          if callsign not in sonde_states:
            # New callsign detected: initialize state and set as current transmitter
            sonde_states[callsign] = {
                "lat": lat,
                "lon": lon,
                "last_moved": now,
                "last_tx": 0.0,
                "stopped": False,
            }
            active_callsign = callsign
            print(f"[{callsign}] New callsign detected. Resuming ACTIVE mode.")
          else:
            state = sonde_states[callsign]
            if not state["stopped"]:
              active_callsign = callsign
              lat_changed = abs(lat - state["lat"]) >= COORD_EPSILON
              lon_changed = abs(lon - state["lon"]) >= COORD_EPSILON

              if lat_changed or lon_changed:
                state["lat"] = lat
                state["lon"] = lon
                state["last_moved"] = now  # Reset both 15m and 2h timers

          state = sonde_states[callsign]
          if not state["stopped"]:
            stationary_duration = now - state["last_moved"]

            if stationary_duration >= STOP_THRESHOLD:
              state["stopped"] = True
              set_ble_advertising_mode("stopped")
              print(f"[{callsign}] Stationary for 2 hours. Halting BLE.")
            else:
              if stationary_duration >= SLOW_THRESHOLD:
                mode = "slow"
                update_interval = SLOW_UPDATE_INTERVAL
              else:
                mode = "active"
                update_interval = ACTIVE_UPDATE_INTERVAL

              if now - state["last_tx"] >= update_interval:
                state["last_tx"] = now
                packed_bytes = pack_telemetry(payload)
                update_primary_advertisement_data(packed_bytes, mode=mode)

                print(
                    f"Broadcast ({mode.upper()}) [{callsign} @"
                    f" {payload.get('time', '00:00:00')}] -> "
                    f"Lat: {lat:.5f}, Lon: {lon:.5f}, "
                    f"Alt: {float(payload.get('altitude', 0.0)):.1f}m"
                )

      # 2. Check elapsed time for the active callsign even when NO packets arrive
      if active_callsign and active_callsign in sonde_states:
        state = sonde_states[active_callsign]
        if not state["stopped"]:
          idle_duration = now - state["last_moved"]

          if idle_duration >= STOP_THRESHOLD:
            state["stopped"] = True
            set_ble_advertising_mode("stopped")
            print(
                f"[{active_callsign}] No movement/signal for 2 hours. Halting"
                " BLE broadcasts."
            )
          elif idle_duration >= SLOW_THRESHOLD and current_hw_mode != "slow":
            set_ble_advertising_mode("slow")
            print(
                f"[{active_callsign}] No movement/signal for 15 mins. Switched"
                " to SLOW (10s) broadcasts."
            )

      # Prune very old entries (> 6 hours)
      if len(sonde_states) > 16:
        sonde_states = {
            cs: st
            for cs, st in sonde_states.items()
            if now - st["last_moved"] < 21600.0
        }

    except json.JSONDecodeError:
      print("Failed to decode UDP packet as valid JSON.")
    except KeyboardInterrupt:
      print("\nExiting script safely.")
      set_ble_advertising_mode("stopped")
      break
    except Exception as e:
      print(f"Error processing loop: {e}")


if __name__ == "__main__":
  main()
