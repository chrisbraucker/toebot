# Toebot

Toebot controls the GL.iNet Fingerbot using its FGB01 USB Bluetooth adapter and the GATT commands found in the GL.iNet KVM firmware.

## Install

Run `./install.sh` from this directory to create `.venv` and install the `toebot` command with its dependencies.
The host needs Python 3.10 or newer, BlueZ, and a running system D-Bus.

## Use

The adapter is found from its USB product string by default; `--adapter` overrides it.
Without `--device`, Toebot scans for a nearby device advertising a name containing `FGB`.
The firmware uses BlueZ paths `service0010/char0011`; Toebot treats those suffixes as GATT handles, which still needs confirmation against the presser.

```sh
.venv/bin/toebot discover
.venv/bin/toebot get-battery
.venv/bin/toebot extend
.venv/bin/toebot retract
.venv/bin/toebot press
.venv/bin/toebot exec 800
.venv/bin/toebot exec 1000 3000
.venv/bin/toebot exec 800 500 900
.venv/bin/toebot --device 01:23:45:67:89:AB discover
.venv/bin/toebot --adapter hci1 --device 01:23:45:67:89:AB press
```

`discover` lists matching devices with their Bluetooth address, adapter, advertised name, and signal strength.
By default it lists devices advertising a name containing `FGB`; `--device` filters by address.
Control commands stop scanning when the first match appears; use `--device` to select an address if multiple Fingerbots are nearby.
Each invocation accepts one operation.
`press` runs the Fingerbot's currently configured press action.
`get-battery` asks the Fingerbot to refresh its status, then prints the reported battery percentage.
`exec PUSH_MS [HOLD_MS] [RETRACT_MS]` sends an explicit timed action; hold defaults to 500 ms and retract defaults to push + 3 ms.
An 800 ms push is a soft press, while a 1000 ms push is a hard press.
