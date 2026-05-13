import argparse
import csv
import sys
import time as _t
from dataclasses import dataclass
from typing import Optional, Dict

import serial

# Common ESP32 boot/reset patterns that indicate the device has rebooted
REBOOT_PATTERNS = [
    "rst:0x",           # ESP32 reset reason
    "boot:0x",          # ESP32 boot mode
    "configsip:",       # ESP32 config
    "ets ",             # ESP32 ROM bootloader
    "Guru Meditation",  # ESP32 crash
    "Backtrace:",       # ESP32 crash backtrace
    "assert failed:",   # ESP32 assertion failure
    "abort()",          # ESP32 abort
    "panic_handler",    # ESP32 panic handler
    "LoadProhibited",   # ESP32 memory error
    "StoreProhibited",  # ESP32 memory error
    "IllegalInstruction",  # ESP32 illegal instruction
    "IntegerDivideByZero",  # ESP32 divide by zero
]

# Timeout in seconds before warning about no data received
TIMEOUT_WARNING_SECONDS = 5.0


def ts():
    """Return a timestamp string for logging."""
    return _t.strftime("%H:%M:%S") + f".{int((_t.time() % 1) * 1000):03d}"


def log_error(msg: str):
    """Print an error message with timestamp."""
    print(f"[{ts()}] ERROR: {msg}", file=sys.stderr)


def log_warning(msg: str):
    """Print a warning message with timestamp."""
    print(f"[{ts()}] WARNING: {msg}", file=sys.stderr)


def log_info(msg: str):
    """Print an info message with timestamp."""
    print(f"[{ts()}] INFO: {msg}")


def is_reboot_indicator(line: str) -> bool:
    """Check if a line indicates the device has rebooted."""
    for pattern in REBOOT_PATTERNS:
        if pattern in line:
            return True
    return False


@dataclass
class Sample:
    ts_ms: int
    idx: int
    addr: str
    connected: int
    x: float
    y: float
    z: float


def parse_line(line: str) -> Optional[Sample]:
    line = line.strip()
    if not line:
        return None
    if line.startswith("BEGIN_STREAM") or line.startswith("END_STREAM"):
        return None
    if not line.startswith("S,"):
        return None
    parts = line.split(",")
    if len(parts) != 8:
        return None
    try:
        _, ts_ms, idx, addr, conn, x, y, z = parts
        return Sample(
            ts_ms=int(ts_ms),
            idx=int(idx),
            addr=addr,                # e.g. "0x60"
            connected=int(conn),
            x=float(x),
            y=float(y),
            z=float(z),
        )
    except Exception:
        return None


def print_frame(frame_ts: int, samples_by_idx: Dict[int, Sample], units_label: str, is_float: bool):
    print(f"FRAME ts={frame_ts} ms ({units_label})")
    for i in range(9):
        s = samples_by_idx.get(i)
        if s:
            if is_float:
                print(
                    f"  idx={i} addr={s.addr} conn={s.connected} "
                    f"X={s.x:8.3f} Y={s.y:8.3f} Z={s.z:8.3f}"
                )
            else:
                print(
                    f"  idx={i} addr={s.addr} conn={s.connected} "
                    f"X={int(s.x):6d} Y={int(s.y):6d} Z={int(s.z):6d}"
                )
        else:
            print(f"  idx={i} MISSING")


def main():
    ap = argparse.ArgumentParser(description="Receive A31301 stream over serial.")
    ap.add_argument("--port", required=True, help="Serial port (e.g., COM5, /dev/ttyUSB0)")
    ap.add_argument("--baud", type=int, default=115200, help="Baud rate (default 115200)")
    ap.add_argument("--csv", type=str, default=None, help="Optional path to save CSV")
    ap.add_argument("--quiet", action="store_true", help="Suppress console printing of frames")
    # Optional units and throttling on the receiver side
    ap.add_argument("--units", choices=["raw", "mt", "g"], default="raw",
                    help="Scale X/Y/Z to these units before printing/CSV (default: raw)")
    ap.add_argument("--counts-per-mt", type=float, default=81.967213,
                    help="Counts per millitesla (required when --units is mt or g). Default 81.967213 for 1 tick = 0.122 G")
    ap.add_argument("--print-every", type=int, default=1,
                    help="Print only every Nth frame (default 1 = print all)")
    ap.add_argument("--csv-every", type=int, default=1,
                    help="Write to CSV only every Nth frame (default 1 = all)")
    # Optional device-side control
    ap.add_argument("--set-device-units", choices=["raw", "mt", "g"], default=None,
                    help="Ask device to stream in these units (raw/mT/G) before receiving.")
    ap.add_argument("--set-device-rate-hz", type=float, default=None,
                    help="Ask device to stream at this rate in Hz (max 100 Hz)")
    ap.add_argument("--set-device-period-ms", type=int, default=None,
                    help="Ask device to stream with this period in ms (min 10 ms)")
    args = ap.parse_args()

    try:
        # Hold handshake lines stable to avoid ESP32 auto-reset via EN/BOOT pulsing
        ser = serial.Serial(args.port, args.baud, timeout=1, rtscts=False, dsrdtr=False)
        try:
            ser.setDTR(True)  # keep DTR asserted (stable)
            ser.setRTS(True)  # keep RTS asserted (stable)
        except Exception:
            pass
    except Exception as e:
        print(f"Failed to open {args.port}: {e}")
        sys.exit(1)

    csv_writer = None
    csv_file = None
    if args.csv:
        csv_file = open(args.csv, "w", newline="")
        csv_writer = csv.writer(csv_file)
        csv_writer.writerow(["ts_ms", "idx", "addr", "connected", "x", "y", "z"]) 

    # Optional: configure device units/rate from PC side before receiving
    def send_cmd(line: str):
        try:
            ser.write((line + "\n").encode())
            t0 = _t.time()
            # Read a few quick response lines (ACK/ERR/STATE)
            while _t.time() - t0 < 0.25:
                if ser.in_waiting:
                    resp = ser.readline().decode(errors="ignore").strip()
                    if resp:
                        print(resp)
                else:
                    _t.sleep(0.01)
        except serial.SerialException as e:
            log_error(f"Serial error while sending command '{line}': {e}")
        except Exception as e:
            log_error(f"Unexpected error while sending command '{line}': {e}")

    if args.set_device_units:
        send_cmd(f"CMD,SET,UNITS,{args.set_device_units}")

    if args.set_device_period_ms is not None:
        # enforce minimum period 10 ms
        per = max(10, int(args.set_device_period_ms))
        send_cmd(f"CMD,SET,RATE_MS,{per}")
    elif args.set_device_rate_hz is not None:
        # clamp to 100 Hz max
        hz = int(args.set_device_rate_hz)
        if hz > 100:
            print(f"Requested rate {hz} Hz exceeds max 100 Hz. Clamping to 100 Hz.")
            hz = 100
        if hz < 1:
            hz = 1
        send_cmd(f"CMD,SET,RATE_HZ,{hz}")

    # Show current device state
    send_cmd("CMD,GET,STATE")

    print("Waiting for stream... Press BACK on device to stop. Press Ctrl+C to abort here.")
    started = False
    current_ts = None
    frame = {}
    frame_count = 0
    stream_units = "raw"  # from device header if present

    def scale_value(v: float) -> float:
        if args.units == "raw":
            return v
        if args.counts_per_mt <= 0:
            return 0.0
        if args.units == "mt":
            return v / args.counts_per_mt
        if args.units == "g":
            return (v / args.counts_per_mt) * 10.0
        return v

    def scaled_frame(src: Dict[int, Sample]) -> Dict[int, Sample]:
        if args.units == "raw":
            return src
        out: Dict[int, Sample] = {}
        for k, s in src.items():
            out[k] = Sample(
                ts_ms=s.ts_ms, idx=s.idx, addr=s.addr, connected=s.connected,
                x=scale_value(s.x), y=scale_value(s.y), z=scale_value(s.z)
            )
        return out

    def emit_frame(ts: int, data: Dict[int, Sample]):
        nonlocal frame_count
        frame_count += 1
        # Printing
        if not args.quiet and (frame_count % max(1, args.print_every) == 0):
            display_units = args.units if args.units != "raw" else stream_units
            is_float = (display_units in ("mt", "g"))
            label = display_units
            print_frame(ts, data if is_float else data, label, is_float)
        # CSV logging
        if csv_writer and (frame_count % max(1, args.csv_every) == 0):
            for i in range(9):
                s = data.get(i)
                if s is None:
                    continue
                csv_writer.writerow([s.ts_ms, s.idx, s.addr, s.connected, s.x, s.y, s.z])

    reboot_detected = False
    last_line_time = _t.time()
    
    try:
        while True:
            try:
                raw = ser.readline().decode(errors="ignore")
            except serial.SerialException as e:
                log_error(f"Serial read error: {e}")
                log_error("The device may have disconnected or experienced a hardware issue.")
                break
            except OSError as e:
                log_error(f"OS error during serial read: {e}")
                log_error("The device may have been unplugged or reset.")
                break
            except Exception as e:
                log_error(f"Unexpected error during serial read: {type(e).__name__}: {e}")
                break
                
            if not raw:
                # Check for timeout - if no data for extended period, warn user
                if _t.time() - last_line_time > TIMEOUT_WARNING_SECONDS and started:
                    log_warning(f"No data received for {TIMEOUT_WARNING_SECONDS}+ seconds. Device may have stopped streaming.")
                    last_line_time = _t.time()  # Reset to avoid repeated warnings
                continue
            
            last_line_time = _t.time()
            line_in = raw.strip()
            
            # Helper to reset frame state
            def reset_frame_state():
                nonlocal started, frame, current_ts, frame_count
                started = True
                frame = {}
                current_ts = None
                frame_count = 0
            
            # Check for device reboot indicators
            if is_reboot_indicator(line_in):
                if not reboot_detected:
                    log_error("Device reboot/crash detected!")
                    log_error(f"Reboot indicator line: {line_in}")
                    reboot_detected = True
                # Continue printing reboot-related lines for debugging
                print(f"[DEVICE] {line_in}")
                continue
            
            # If we detected a reboot, keep printing device output for debugging
            if reboot_detected:
                print(f"[DEVICE] {line_in}")
                # Reset reboot state if we see BEGIN_STREAM again (device recovered)
                if line_in.startswith("BEGIN_STREAM"):
                    log_info("Device appears to have recovered. Resuming stream capture.")
                    reboot_detected = False
                    reset_frame_state()
                continue
            
            if not started:
                if line_in.startswith("BEGIN_STREAM"):
                    reset_frame_state()
                    # Extract units and rate if present in header, e.g., ... units=mT,rate_ms=50
                    try:
                        if "units=" in line_in:
                            u = line_in.split("units=")[-1]
                            # If rate follows, split by comma
                            u = u.split(",")[0].strip()
                            stream_units = u.lower()
                        if "rate_ms=" in line_in:
                            rate_str = line_in.split("rate_ms=")[-1].split(",")[0].strip()
                            print(f"Device reports rate_ms={rate_str}")
                    except Exception:
                        stream_units = "raw"
                    log_info(f"Stream started: {line_in}")
                continue

            if line_in.startswith("END_STREAM"):
                if current_ts is not None and frame:
                    # finalize last frame
                    out = scaled_frame(frame)
                    emit_frame(current_ts, out)
                log_info(f"Stream ended: {line_in}")
                break

            sample = parse_line(line_in)
            if sample is None:
                continue

            if current_ts is None:
                current_ts = sample.ts_ms

            # New frame detected -> finalize previous
            if sample.ts_ms != current_ts:
                out = scaled_frame(frame)
                emit_frame(current_ts, out)
                frame = {}
                current_ts = sample.ts_ms

            frame[sample.idx] = sample

            # If we have a complete frame early, finalize
            if len(frame) == 9:
                out = scaled_frame(frame)
                emit_frame(current_ts, out)
                frame = {}
                current_ts = None

    except KeyboardInterrupt:
        log_info("Interrupted by user.")
    except serial.SerialException as e:
        log_error(f"Serial exception: {e}")
    except Exception as e:
        log_error(f"Unexpected exception: {type(e).__name__}: {e}")
    finally:
        if csv_file:
            csv_file.close()
        try:
            # Keep lines stable before closing to avoid triggering reset
            ser.setDTR(True)
            ser.setRTS(True)
        except Exception:
            pass
        _t.sleep(0.05)
        ser.close()
        log_info("Serial closed.")


if __name__ == "__main__":
    main()
