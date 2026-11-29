import argparse
import asyncio
import math
import re
import struct
import sys
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from bleak import BleakClient, BleakScanner
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError

# shortcut: treats the BlueZ path suffixes as ATT handles; use UUID lookup if another device layout disproves this.
DEFAULT_GATT_PATH = "service0010/char0011"
FINGERBOT_USB_PRODUCT = "FGB01-Dongle"
SCAN_SECONDS = 10
STATUS_SIZE = 12
MAX_DURATION_MS = 0xFFFF
COMMANDS = {
    "extend": b"\x01",
    "retract": b"\x02",
    "press": b"\x04",
}


class ToebotError(Exception):
    pass


def bluetooth_address(value: str) -> str:
    if not re.fullmatch(r"[0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5}", value):
        raise argparse.ArgumentTypeError("expected a Bluetooth address such as 01:23:45:67:89:AB")
    return value.upper()


def duration_ms(value: str) -> int:
    try:
        duration = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("duration must be an integer number of milliseconds") from error
    if not 0 <= duration <= MAX_DURATION_MS:
        raise argparse.ArgumentTypeError(f"duration must be between 0 and {MAX_DURATION_MS} ms")
    return duration


def runtime_ms(value: str) -> int:
    try:
        runtime = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("runtime must be an integer number of milliseconds") from error
    if runtime < 0:
        raise argparse.ArgumentTypeError("runtime must be zero or more milliseconds")
    try:
        runtime_seconds = runtime / 1000
    except OverflowError as error:
        raise argparse.ArgumentTypeError("runtime is too large") from error
    if not math.isfinite(runtime_seconds):
        raise argparse.ArgumentTypeError("runtime is too large")
    return runtime


def timeout_seconds(value: str) -> float:
    try:
        timeout = float(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("timeout must be a number of seconds") from error
    if not math.isfinite(timeout) or timeout <= 0:
        raise argparse.ArgumentTypeError("timeout must be a positive number of seconds")
    return timeout


def gatt_path(value: str) -> tuple[int, int]:
    match = re.fullmatch(r"service([0-9a-fA-F]{4})/char([0-9a-fA-F]{4})", value)
    if not match:
        raise argparse.ArgumentTypeError("expected a path suffix such as service0010/char0011")
    return int(match.group(1), 16), int(match.group(2), 16)


def find_fingerbot_adapter() -> str | None:
    matches = []
    for adapter in Path("/sys/class/bluetooth").glob("hci*"):
        for parent in (adapter / "device").resolve().parents:
            try:
                product = (parent / "product").read_text().strip()
            except OSError:
                continue
            if product == FINGERBOT_USB_PRODUCT:
                matches.append(adapter.name)
                break

    if len(matches) > 1:
        raise ToebotError(f"multiple {FINGERBOT_USB_PRODUCT} adapters found; choose one with --adapter")
    return matches[0] if matches else None


async def scan_devices(
    adapter: str, address: str | None, timeout: float
) -> list[tuple[BLEDevice, str | None, int]]:
    devices: dict[str, tuple[BLEDevice, str | None, int]] = {}

    def on_device(device: BLEDevice, advertisement) -> None:
        name = advertisement.local_name or device.name
        if address:
            matched = device.address.casefold() == address.casefold()
        else:
            matched = "fgb" in (name or "").casefold()
        if matched:
            devices[device.address.casefold()] = (device, name, advertisement.rssi)

    async with BleakScanner(on_device, bluez={"adapter": adapter}):
        await asyncio.sleep(timeout)

    return list(devices.values())


async def find_device(adapter: str, address: str | None) -> BLEDevice:
    bluez = {"adapter": adapter}
    if address:
        device = await BleakScanner.find_device_by_address(address, timeout=SCAN_SECONDS, bluez=bluez)
    else:
        device = await BleakScanner.find_device_by_filter(
            lambda item, advertisement: "fgb"
            in (advertisement.local_name or item.name or "").casefold(),
            timeout=SCAN_SECONDS,
            bluez=bluez,
        )
    if device is None:
        if address:
            raise ToebotError(f"device {address} was not found; check that it is powered and advertising")
        raise ToebotError("no Fingerbot advertising as FGB was found; pass its address with --device")
    return device


@asynccontextmanager
async def connected_device(adapter: str, address: str | None, try_cached_path: bool):
    if try_cached_path and address:
        adapter_path = f"/org/bluez/{adapter}"
        path = f"{adapter_path}/dev_{address.replace(':', '_')}"
        device = BLEDevice(
            address,
            address,
            {"path": path, "props": {"Adapter": adapter_path, "Alias": address}},
        )
        client = BleakClient(device, timeout=SCAN_SECONDS, bluez={"adapter": adapter})
        try:
            await client.connect()
        except (BleakError, OSError, TimeoutError):
            with suppress(BleakError, OSError, TimeoutError):
                await client.disconnect()
        else:
            try:
                yield device, client
            finally:
                await client.disconnect()
            return

    device = await find_device(adapter, address)
    async with BleakClient(device, bluez={"adapter": adapter}) as client:
        yield device, client


async def run(args: argparse.Namespace) -> None:
    adapter = args.adapter or find_fingerbot_adapter()
    if not adapter:
        raise ToebotError(f"could not find the {FINGERBOT_USB_PRODUCT} Bluetooth adapter; pass --adapter hciN")

    if args.command == "discover":
        devices = await scan_devices(adapter, args.device, args.timeout)
        if not devices:
            print("No matching devices discovered.")
        for device, name, rssi in devices:
            display_name = name.encode("unicode_escape").decode("ascii") if name else "(unknown)"
            print(f"Address: {device.address}  Adapter: {adapter}  Name: {display_name}  RSSI: {rssi} dBm")
        return

    async with connected_device(
        adapter, args.device, try_cached_path=bool(args.adapter and args.device)
    ) as (device, client):
        service_handle, characteristic_handle = args.gatt_path
        service = client.services.get_service(service_handle)
        if service is None:
            raise ToebotError(f"GATT service handle 0x{service_handle:04x} was not found")
        characteristic = next(
            (item for item in service.characteristics if item.handle == characteristic_handle),
            None,
        )
        if characteristic is None:
            raise ToebotError(
                f"GATT characteristic handle 0x{characteristic_handle:04x} was not found"
            )

        can_write = "write" in characteristic.properties or "write-without-response" in characteristic.properties
        if args.command != "get-press" and not can_write:
            raise ToebotError("Fingerbot characteristic does not support writes")
        response = "write" in characteristic.properties

        if args.command in {"extend", "retract"}:
            try:
                await client.write_gatt_char(characteristic, COMMANDS[args.command], response=response)
                await asyncio.sleep(args.runtime_ms / 1000)
            finally:
                await client.write_gatt_char(characteristic, b"\x00", response=response)
            print(f"{args.command.capitalize()} command stopped after {args.runtime_ms} ms on {device.address}")
        elif args.command in {"exec", "set-press"}:
            retract_ms = args.retract_ms if args.retract_ms is not None else args.push_ms + 3
            if retract_ms > MAX_DURATION_MS:
                raise ToebotError(
                    "default retract duration exceeds the 16-bit limit; use a shorter push or specify retract"
                )
            payload = b"\x03\x00" + struct.pack("<HHH", args.push_ms, args.hold_ms, retract_ms)
            await client.write_gatt_char(characteristic, payload, response=response)
            print(
                f"{args.command}: push {args.push_ms} ms, hold {args.hold_ms} ms, "
                f"retract {retract_ms} ms to {device.address}"
            )
        elif args.command in {"get-battery", "get-press"}:
            if "read" not in characteristic.properties:
                raise ToebotError("Fingerbot characteristic does not support reads")
            if args.command == "get-battery":
                await client.write_gatt_char(characteristic, b"\x0a", response=response)
            status = await client.read_gatt_char(characteristic)
            if len(status) != STATUS_SIZE:
                raise ToebotError(f"expected {STATUS_SIZE} status bytes, received {len(status)}")
            battery, push_ms, hold_ms, retract_ms, *_ = struct.unpack("<6H", status)
            if args.command == "get-press":
                print(f"Press: push {push_ms} ms, hold {hold_ms} ms, retract {retract_ms} ms")
            else:
                if battery > 100:
                    raise ToebotError(f"invalid battery percentage: {battery}")
                print(battery if args.script else f"Battery: {battery}%")
        else:
            await client.write_gatt_char(characteristic, COMMANDS[args.command], response=response)
            print(f"{args.command} command sent to {device.address}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Control a GL.iNet Fingerbot over its USB Bluetooth adapter.")
    parser.add_argument("--adapter", help="Bluetooth adapter (auto-detected from the USB product by default)")
    parser.add_argument("--device", type=bluetooth_address, help="Fingerbot Bluetooth address (otherwise scan for FGB)")
    parser.add_argument(
        "--gatt-path",
        type=gatt_path,
        default=gatt_path(DEFAULT_GATT_PATH),
        metavar="serviceXXXX/charXXXX",
        help=f"BlueZ GATT path suffix (default: {DEFAULT_GATT_PATH})",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    discover = commands.add_parser("discover", help="list nearby Fingerbots")
    discover.add_argument(
        "-t",
        "--timeout",
        type=timeout_seconds,
        default=SCAN_SECONDS,
        metavar="SECONDS",
        help="scan duration in seconds (default: 10)",
    )
    battery = commands.add_parser("get-battery", help="get the battery percentage")
    battery.add_argument("-s", "--script", action="store_true", help="print only the percentage number")
    for name in COMMANDS:
        if name in {"extend", "retract"}:
            direction = commands.add_parser(name, help=f"{name} for the requested runtime, then stop")
            direction.add_argument(
                "runtime_ms",
                nargs="?",
                type=runtime_ms,
                default=1100,
                metavar="RUNTIME_MS",
                help=f"{name} runtime in ms before sending stop (default: 1100)",
            )
        else:
            help_text = "run the configured press action" if name == "press" else f"{name} the Fingerbot"
            commands.add_parser(name, help=help_text)
    execute = commands.add_parser("exec", help="run a press with explicit push, hold, and retract timings")
    set_press = commands.add_parser("set-press", help="set and run the press action with explicit timings")
    for action_parser in (execute, set_press):
        action_parser.add_argument(
            "push_ms",
            type=duration_ms,
            metavar="PUSH_MS",
            help="push duration in ms; 800 ms is a soft press, 1000 ms is a hard press",
        )
        action_parser.add_argument(
            "hold_ms",
            nargs="?",
            type=duration_ms,
            default=500,
            metavar="HOLD_MS",
            help="hold duration in ms (default: 500)",
        )
        action_parser.add_argument(
            "retract_ms",
            nargs="?",
            type=duration_ms,
            metavar="RETRACT_MS",
            help="retract duration in ms (default: PUSH_MS + 3)",
        )
    commands.add_parser("get-press", help="read the configured press timings from the device")

    args = parser.parse_args()
    try:
        asyncio.run(run(args))
    except (BleakError, OSError, TimeoutError, ToebotError) as error:
        print(f"toebot: {error}", file=sys.stderr)
        return 1
    return 0
