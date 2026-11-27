import argparse
import asyncio
import re
import struct
import sys
from pathlib import Path

from bleak import BleakClient, BleakScanner
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError

# shortcut: assumes the firmware's service0010/char0011 suffixes are ATT handles; use UUID lookup if hardware disproves this.
SERVICE_HANDLE = 0x0010
CHARACTERISTIC_HANDLE = 0x0011
FINGERBOT_USB_PRODUCT = "FGB01-Dongle"
SCAN_SECONDS = 10
STATUS_SIZE = 12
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


async def scan_devices(adapter: str, address: str | None) -> list[tuple[BLEDevice, str | None, int]]:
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
        await asyncio.sleep(SCAN_SECONDS)

    return list(devices.values())


async def find_device(adapter: str, address: str | None) -> BLEDevice:
    devices = await scan_devices(adapter, address)
    if not devices:
        if address:
            raise ToebotError(f"device {address} was not found; check that it is powered and advertising")
        raise ToebotError("no Fingerbot advertising as FGB was found; pass its address with --device")
    if len(devices) > 1:
        found = ", ".join(device.address for device, _, _ in devices)
        raise ToebotError(f"multiple Fingerbots found ({found}); choose one with --device")
    return devices[0][0]


async def run(args: argparse.Namespace) -> None:
    adapter = args.adapter or find_fingerbot_adapter()
    if not adapter:
        raise ToebotError(f"could not find the {FINGERBOT_USB_PRODUCT} Bluetooth adapter; pass --adapter hciN")

    if args.command == "discover":
        devices = await scan_devices(adapter, args.device)
        if not devices:
            print("No matching devices discovered.")
        for device, name, rssi in devices:
            display_name = name.encode("unicode_escape").decode("ascii") if name else "(unknown)"
            print(f"Address: {device.address}  Adapter: {adapter}  Name: {display_name}  RSSI: {rssi} dBm")
        return

    device = await find_device(adapter, args.device)
    async with BleakClient(device, bluez={"adapter": adapter}) as client:
        service = client.services.get_service(SERVICE_HANDLE)
        if service is None:
            raise ToebotError(f"Fingerbot GATT service handle 0x{SERVICE_HANDLE:04x} was not found")
        characteristic = next(
            (item for item in service.characteristics if item.handle == CHARACTERISTIC_HANDLE),
            None,
        )
        if characteristic is None:
            raise ToebotError(
                f"Fingerbot characteristic handle 0x{CHARACTERISTIC_HANDLE:04x} was not found"
            )

        can_write = "write" in characteristic.properties or "write-without-response" in characteristic.properties
        if not can_write:
            raise ToebotError("Fingerbot characteristic does not support writes")
        response = "write" in characteristic.properties

        if args.command == "get-battery":
            if "read" not in characteristic.properties:
                raise ToebotError("Fingerbot characteristic does not support reads")
            await client.write_gatt_char(characteristic, b"\x0a", response=response)
            status = await client.read_gatt_char(characteristic)
            if len(status) != STATUS_SIZE:
                raise ToebotError(f"expected {STATUS_SIZE} status bytes, received {len(status)}")
            battery, *_ = struct.unpack("<6H", status)
            if battery > 100:
                raise ToebotError(f"invalid battery percentage: {battery}")
            print(f"Battery: {battery}%")
        else:
            await client.write_gatt_char(characteristic, COMMANDS[args.command], response=response)
            print(f"{args.command} command sent to {device.address}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Control a GL.iNet Fingerbot over its USB Bluetooth adapter.")
    parser.add_argument("--adapter", help="Bluetooth adapter (auto-detected from the USB product by default)")
    parser.add_argument("--device", type=bluetooth_address, help="Fingerbot Bluetooth address (otherwise scan for FGB)")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("discover", help="list nearby Fingerbots")
    for name in ("get-battery", *COMMANDS):
        commands.add_parser(name, help=f"{name.replace('-', ' ')} the Fingerbot")

    args = parser.parse_args()
    try:
        asyncio.run(run(args))
    except (BleakError, OSError, TimeoutError, ToebotError) as error:
        print(f"toebot: {error}", file=sys.stderr)
        return 1
    return 0
