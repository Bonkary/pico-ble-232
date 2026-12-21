# pico-ble-232
Micropython scripts to turn a Pico W and MAX3232 into a BLE Serial Port adapter.

### Usage
**!!! DO NOT CONNECT VIA YOUR PC'S BLUETOOTH !!!**  
**The script will connect to the device itself.**

Plug the adapter into the PC and then run the `pico_terminal_ble.py` script or run `ble232.exe`, which will give you a terminal to interact with.

### LED
*Note: The MAX3232 has a red LED on it as well, it is always red when there is power.*

`Blinking Green`  
Waiting for a BLE connection.

`Solid Green`  
Connected.