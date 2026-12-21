# pico-ble-232
Micropython scripts to turn a Pico W and MAX3232 into a BLE Serial Port adapter.

### Usage
**!!! DO NOT CONNECT VIA YOUR PC'S BLUETOOTH !!!**  
**The script will connect to the device itself.**

Windows:
Download the `ble232.exe` and run it. It will open a terminal for you to interact.
```
ble232.exe
    Options:
        [--baud] [-b]       Set the baud rate of the adapter.
        [--update] [-U]     Update the adapter's program from GitHub, if a newer version is there.
```

Linux/Mac:
```
python3 -m venv /path/to/venv
source /path/to/venv/bin/activate
pip install bleak
python /path/to/pico_terminal_ble.py
    Options:
        [--baud] [-b]       Set the baud rate of the adapter.
        [--update] [-U]     Update the adapter's program from GitHub, if a newer version is there.
```

### LED
*Note: The MAX3232 has a red LED on it as well, it is always red when there is power.*

`Blinking Green`  
Waiting for a BLE connection.

`Solid Green`  
Connected.