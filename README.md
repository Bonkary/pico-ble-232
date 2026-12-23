# pico-ble-232
Micropython scripts to turn a Pico W and MAX3232 into a BLE Serial Port adapter.

## Usage
**!!! DO NOT CONNECT VIA YOUR PC'S BLUETOOTH !!!**  
**The script will connect to the device itself.**
1. Plug the adapter into a PC's serial port. 
2. Plug the Power cable into a PC's USB Port.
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
        [--reset]                       Reset all of the adapter's settings to their defaults.
```

## "Installation"
### Windows EXE:
Download the `ble232.exe` from `Releases` and run from your terminal.  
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

## Hardware
### LED
`Blinking Green`  
Waiting for a BLE connection.

`Solid Green`  
Connected to the Terminal app.

*Note: The MAX3232 has a red LED on it as well, it is always red when there is power.*

### Power Cable
Plug the USB power cable into a PC's USB port to power the device. (Ideally, the same PC you are connected to via the adapter)  

You can also use the Pico's MicroUSB port, but then a device will get registered as "plugged in."  
**However**, if you use the USB power cable, then no device is *ever* registered by the system you're connecting to...

### NFC Tag
You can scan the NFC tag that's inside the case to get a link back to this repo :)

## Debugging
#### Windows
To see the Pico's own messages (e.g. `Advertising as PicoSerial`, `Bluetooth client connected`) on Windows:
1. Plug a USB data cable into the Pico's **MicroUSB port** and your PC. (The power cable won't work for this, it only carries power.)
2. Open **Device Manager** and expand **Ports (COM & LPT)**. The Pico shows up as `USB Serial Device (COM#)`. Note the `COM#`.
3. Install [PuTTY](https://www.chiark.greenend.org.uk/~sgtatham/putty/latest.html) and open it.
4. Set **Connection type** to `Serial`, **Serial line** to your `COM#`, and **Speed** to `115200`, then click **Open**.
5. Messages appear as they happen. To see them from startup, press `Ctrl-C` (stops the program) then `Ctrl-D` (restarts it).

Close PuTTY and unplug the MicroUSB cable when you're done.
