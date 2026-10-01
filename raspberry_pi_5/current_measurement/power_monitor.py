import argparse
import asyncio
import csv
import os
import time
from datetime import datetime
from bleak import BleakClient, BleakScanner

DEVICE_NAME = "ESP32_INA260"
CHARACTERISTIC_UUID = "beb5483e-36e1-4688-b7f5-ea07361b26a8"

async def main(file_path, duration):
    print(f"Scanning for BLE device: {DEVICE_NAME}...")
    device = await BleakScanner.find_device_by_name(DEVICE_NAME)

    if not device:
        print(f"Could not find {DEVICE_NAME}. Is the ESP32 powered on?")
        return

    print(f"Found {DEVICE_NAME} at {device.address}. Connecting...")

    # Anchor line, same format as platform_monitor.py (see Edge_Device_Experiment_Guidelines.md SS4d) -
    # wall-clock timestamps alone are already enough to correlate with other scripts on this host;
    # mono_start/elapsed_s just protect this script's own timeline against a mid-run system clock
    # adjustment (e.g. an NTP correction), for consistency with the other profiling scripts.
    wall_clock_start = datetime.now().isoformat()
    mono_start = time.monotonic()
    print(f"Anchor: wall_clock_start={wall_clock_start} mono_start={mono_start:.6f}")

    with open(file_path, mode='w', newline='') as file:
        file.write(f"# anchor: wall_clock_start={wall_clock_start} mono_start={mono_start:.6f}\n")
        writer = csv.writer(file)
        writer.writerow(["Timestamp", "Elapsed (s)", "Current (mA)", "Voltage (mV)", "Power (mW)"])

        # Define the callback function to handle incoming BLE data
        def notification_handler(sender, data):
            # ISO format, matching platform_monitor.py's timestamp column exactly -
            # avoids needing two different timestamp parsers when merging the two CSVs.
            timestamp = datetime.now().isoformat()
            elapsed = round(time.monotonic() - mono_start, 3)
            try:
                # Decode the byte array to string and split
                decoded_data = data.decode('utf-8').strip()
                current, voltage, power = decoded_data.split(',')

                writer.writerow([timestamp, elapsed, current, voltage, power])
                file.flush()
                os.fsync(file.fileno())

                print(f"[{timestamp}] Current: {float(current):.2f} mA | Voltage: {float(voltage):.2f} mV | Power: {float(power):.2f} mW")
            except Exception as e:
                print(f"Error parsing data: {data} - {e}")

        async with BleakClient(device) as client:
            print(f"Connected! Logging data to: {file_path}")
            print("-" * 40)
            
            # Subscribe to the characteristic
            await client.start_notify(CHARACTERISTIC_UUID, notification_handler)
            
            try:
                if duration:
                    await asyncio.sleep(duration)
                else:
                    # Keep the script running forever to catch notifications
                    while True:
                        await asyncio.sleep(1)
            except asyncio.CancelledError:
                pass
            except KeyboardInterrupt:
                print("\nMeasurement stopped by user.")
            finally:
                await client.stop_notify(CHARACTERISTIC_UUID)
                print("CSV file securely saved and BLE disconnected.")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="External ESP32+INA260 power/current/voltage logger (BLE)")
    parser.add_argument("--out", type=str, default="esp32_ble_power_log.csv", help="Path to output CSV file")
    parser.add_argument("--duration", type=int, default=0, help="Duration in seconds (0 = infinite, stop with Ctrl+C)")
    args = parser.parse_args()

    csv_path = os.path.abspath(args.out)
    os.makedirs(os.path.dirname(csv_path), exist_ok=True) if os.path.dirname(csv_path) else None

    try:
        asyncio.run(main(csv_path, args.duration))
    except KeyboardInterrupt:
        pass
