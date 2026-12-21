# pico-ble-232
Micropython scripts to turn a Pico W and MAX3232 into a BLE Serial Port adapter.

## Usage
**!!! DO NOT CONNECT VIA YOUR PC'S BLUETOOTH !!!**  
**The script will connect to the device itself.**
1. Plug the adapter into a PC's serial port. 
2. Open a terminal
3. Run `ble232`
4. Start using the remote terminal!
```
# Windows EXE
ble232.exe [NameOfDevice] [Options]

# Linux / Mac / Non-EXE
ble232 [NameOfDevice] [Options]

Options:
        [-b] [--baud] BAUD              Set the baud rate of the adapter. (Default: 115200)
        [-s] [--scan]                   List all connectable adapters.

        [-D] [--default-name] NAME      Set the adapter name to look for when none is given.
        [-U] [--update]                 Update the adapter's program from GitHub, if a newer version is there.
        [-S] [--settings]               View and change the adapter's settings.
```

## "Installation"
### Windows EXE:
Download the `ble232.exe` and run from your terminal.  
If you double-click, then it will open a terminal using the default options currently set.

Using the `.exe` let's you skip setting up a virtual environment.

**Portable Mode**: You can place an empty `config.json` file next to the `.exe` to prevent any preferences from being saved to the local PC's `APPDATA`

### Linux / Mac / No EXE:
```
# Create the venv
python3 -m venv /path/to/venv
source /path/to/venv/bin/activate

# Download package
cd /folder/where/saving/package
git clone https://github.com/Bonkary/pico-ble-232.git
cd pico-ble-232
pip install -e .        # -e allows for easy updating via ble232
```
*NOTE: You'll need to reactivate the venv whenever you want to use the adapter, unless you install with something like `pipx` instead.*

## LED
`Blinking Green`  
Waiting for a BLE connection.

`Solid Green`  
Connected to the Terminal app.

*Note: The MAX3232 has a red LED on it as well, it is always red when there is power.*

## NFC Tag
You can scan the NFC tag that's inside the case to get a link back to this repo :)