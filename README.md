# pico-ble-232
Micropython scripts to turn a Pico W and MAX3232 into a BLE Serial Port adapter.

### Usage
**!!! DO NOT CONNECT VIA YOUR PC'S BLUETOOTH !!!**  
**The script will connect to the device itself.**

#### Windows:
Download the `ble232.exe` and run it from the terminal. You can also click it, but then you lose options.
```
ble232.exe [NameOfDevice] [Options]
    Options:
        [-b] [--baud] BAUD              Set the baud rate of the adapter. (Default: 115200)
        [-s] [--scan]                   List all connectable adapters.

        [-D] [--default-name] NAME      Set the adapter name to look for when none is given.
        [-U] [--update]                 Update the adapter's program from GitHub, if a newer version is there.
        [-S] [--settings]               View and change the adapter's settings.
```

#### Linux/Mac:
```
# Create the venv
python3 -m venv /path/to/venv
source /path/to/venv/bin/activate

# Download package
cd /path/where/saving/package
git clone https://github.com/Bonkary/pico-ble-232.git
cd pico-ble-232
pip install -e .        # -e allows for easy updating via ble232

ble232 [NameOfDevice]
    Options:
        [-b] [--baud] BAUD              Set the baud rate of the adapter. (Default: 115200)
        [-s] [--scan]                   List all connectable adapters.

        [-D] [--default-name] NAME      Set the adapter name to look for when none is given.
        [-U] [--update]                 Update the adapter's program from GitHub, if a newer version is there.
        [-S] [--settings]               View and change the adapter's settings.
```
*NOTE: You'll need to reactivate the venv whenever you want to use the adapter, unless you install with something like `pipx` instead.*

### LED
*Note: The MAX3232 has a red LED on it as well, it is always red when there is power.*

`Blinking Green`  
Waiting for a BLE connection.

`Solid Green`  
Connected.