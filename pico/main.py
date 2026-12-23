from constants import *
from logic import *
from ble_uart import BleUart
from utime import ticks_ms, ticks_diff, sleep_ms
from ubinascii import hexlify

def run_ble_server():
    """
    Advertise over Bluetooth and act as a cable between the client and the PC's serial
    console: every byte the client sends goes to the PC, and everything the PC prints
    goes back to the client as it arrives. Never returns.
    """
    marker = adapter_marker()
    bleUart = BleUart(BLE_NAME, company_id=MARKER_COMPANY_ID, manufacturer_data=marker)
    print("Connectable as:", BLE_NAME)
    stream = ClientStream()
    wasConnected = False
    LED.on()
    lastBlink = ticks_ms()

    while True:
        connected = bleUart.is_connected()
        if connected != wasConnected:
            wasConnected = connected
            LED.on()    # solid while connected; blinking restarts from on after a disconnect
            lastBlink = ticks_ms()
            if connected:
                UART.read()             # don't replay output from before the client connected
                stream = ClientStream()
            print("Bluetooth client connected" if connected else "Bluetooth client disconnected")

        if not connected and ticks_diff(ticks_ms(), lastBlink) >= LED_BLINK_MS:
            LED.toggle()
            lastBlink = ticks_ms()

        busy = False

        incoming = bleUart.read()
        if incoming:
            busy = True
            for kind, value in stream.feed(incoming):
                if kind == "data":
                    UART.write(value)
                else:
                    reply = handle_control(value)
                    print("Control:", value, "->", reply)
                    bleUart.write(encode_control_reply(reply))

        if connected and UART.any():
            busy = True
            sleep_ms(STREAM_BATCH_MS)   # let a few more bytes arrive, to send them together
            output = UART.read()
            if output:
                bleUart.write(encode_for_client(output))

        if not busy:
            sleep_ms(2)

def main():
    print("Get the ble232 terminal app at", REPO_URL)
    print("Starting Bluetooth service...")
    run_ble_server()


if __name__ == "__main__":
    main()
