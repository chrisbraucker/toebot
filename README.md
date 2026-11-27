# Toebot

Toebot controls the GL.iNet Fingerbot using its FGB01 USB Bluetooth adapter and the GATT commands found in the GL.iNet KVM firmware.

## Install

Run `./install.sh` from this directory to create `.venv` and install the `toebot` command with its dependencies.
The host needs Python 3.10 or newer, BlueZ, and a running system D-Bus.

## Use

Use `toebot [GLOBAL OPTIONS] COMMAND [ARGUMENTS]`.
Each invocation accepts one subcommand.

| Command       | Arguments                        | Function                                                                                                                                                              |
|---------------|----------------------------------|-----------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| `discover`    | None                             | Scan for 10 seconds and list matching devices with Bluetooth address, adapter, advertised name, and RSSI. By default, matches names containing `FGB`.                 |
| `get-battery` | `-s`, `--script` (optional)      | Refresh the battery reading and print `Battery: N%`; with `-s` or `--script`, print only the integer `N` from 0 to 100.                                               |
| `extend`      | None                             | Fully extend the actuator.                                                                                                                                            |
| `retract`     | None                             | Fully retract the actuator.                                                                                                                                           |
| `press`       | None                             | Run the Fingerbot's currently configured press action.                                                                                                                |
| `exec`        | `PUSH_MS [HOLD_MS] [RETRACT_MS]` | Send a timed action. Push duration is required; hold defaults to 500 ms and retract defaults to push + 3 ms. An 800 ms push is a soft press; 1000 ms is a hard press. |

Global options must appear before the subcommand.

| Option                             | Function                                                                                                                                         |
|------------------------------------|--------------------------------------------------------------------------------------------------------------------------------------------------|
| `--adapter hciN`                   | Select a Bluetooth adapter; by default Toebot detects the FGB01 USB adapter from its USB product string.                                         |
| `--device ADDRESS`                 | Select or filter by Bluetooth address. If omitted, `discover` matches names containing `FGB` and control commands use the first matching device. |
| `--gatt-path serviceXXXX/charXXXX` | Select the GATT service and characteristic handles; defaults to `service0010/char0011`.                                                          |

Control commands stop scanning when their first match appears; use `--device` when multiple Fingerbots are nearby.
