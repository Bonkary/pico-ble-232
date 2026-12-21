"""
A Bluetooth Low Energy serial link using the Nordic UART Service (NUS).

The Pico advertises under a name, a client (a PC running user/pico_terminal_ble.py, or a
phone app such as "Serial Bluetooth Terminal" or "nRF Connect") connects, writes bytes to
the RX characteristic and gets bytes back as notifications on the TX characteristic.
Only one client can be connected at a time; the Pico advertises again when it disconnects.

The Pico W's MicroPython has no classic Bluetooth (SPP), so BLE is the only option.
"""

import bluetooth
import struct
from micropython import const
from utime import sleep_ms

_IRQ_CENTRAL_CONNECT = const(1)
_IRQ_CENTRAL_DISCONNECT = const(2)
_IRQ_MTU_EXCHANGED = const(21)

_FLAG_READ = const(0x0002)
_FLAG_WRITE_NO_RESPONSE = const(0x0004)
_FLAG_WRITE = const(0x0008)
_FLAG_NOTIFY = const(0x0010)

_ADV_TYPE_FLAGS = const(0x01)
_ADV_TYPE_UUID128_COMPLETE = const(0x07)
_ADV_TYPE_NAME = const(0x09)
_ADV_TYPE_MANUFACTURER = const(0xFF)
_ADV_MAX_BYTES = const(31)      # the most a legacy advertising packet (or scan response) can hold
_ADV_INTERVAL_US = const(100_000)

_DEFAULT_MTU = const(23)        # what BLE starts with until the client asks for more
_NOTIFY_RETRIES = const(100)    # how often to retry a notification the stack has no room for
_NOTIFY_RETRY_MS = const(10)

_UART_UUID = bluetooth.UUID("6E400001-B5A3-F393-E0A9-E50E24DCCA9E")
_UART_TX = (bluetooth.UUID("6E400003-B5A3-F393-E0A9-E50E24DCCA9E"), _FLAG_READ | _FLAG_NOTIFY)
_UART_RX = (bluetooth.UUID("6E400002-B5A3-F393-E0A9-E50E24DCCA9E"), _FLAG_WRITE | _FLAG_WRITE_NO_RESPONSE)


def _adv_field(adv_type: int, value: bytes) -> bytes:
    return struct.pack("BB", len(value) + 1, adv_type) + value

class BleUart:
    """
    A BLE peripheral that passes bytes both ways.
    """

    def __init__(self, name: str, mtu: int = 256, rx_buffer_size: int = 512,
                 company_id: int = None, manufacturer_data: bytes = b""):
        """
        Start Bluetooth and begin advertising.

        Arguments:
            name - The name the Pico advertises; at most 26 characters (the service UUID
                    goes in the scan response, so the name has the packet to itself).
            mtu - The largest MTU to agree to if the client asks for a bigger one.
            rx_buffer_size - How many received bytes the stack holds between reads.
            company_id - With manufacturer_data: the company ID to broadcast them under.
            manufacturer_data - Bytes to broadcast in the scan response, after the service
                    UUID, for clients to recognise the device by; at most 9.
        """
        self._ble = bluetooth.BLE()
        self._ble.active(True)
        self._ble.config(gap_name=name, mtu=mtu)
        ((self._txHandle, self._rxHandle),) = self._ble.gatts_register_services(
            ((_UART_UUID, (_UART_TX, _UART_RX)),)
        )
        # True: the stack keeps appending writes until read() collects them with gatts_read
        self._ble.gatts_set_buffer(self._rxHandle, rx_buffer_size, True)

        self._connHandle = None
        self._mtu = _DEFAULT_MTU
        self._advData = _adv_field(_ADV_TYPE_FLAGS, b"\x06") + _adv_field(_ADV_TYPE_NAME, name.encode())
        # MicroPython's UUID supports the buffer protocol (bytes() gives its raw bytes); the
        # stubs don't say so, hence the ignore.
        self._respData = _adv_field(_ADV_TYPE_UUID128_COMPLETE, bytes(_UART_UUID))  # pyright: ignore[reportArgumentType]
        if company_id is not None:
            self._respData += _adv_field(_ADV_TYPE_MANUFACTURER,
                                         struct.pack("<H", company_id) + manufacturer_data)
        if len(self._respData) > _ADV_MAX_BYTES:
            raise ValueError("manufacturer_data is too long for the scan response")

        self._ble.irq(self._irq)
        self._advertise()

    def _advertise(self):
        self._ble.gap_advertise(_ADV_INTERVAL_US, self._advData, resp_data=self._respData)

    def _irq(self, event, data):
        if event == _IRQ_CENTRAL_CONNECT:
            self._connHandle = data[0]
            self._mtu = _DEFAULT_MTU
        elif event == _IRQ_CENTRAL_DISCONNECT:
            self._connHandle = None
            self._advertise()
        elif event == _IRQ_MTU_EXCHANGED:
            self._mtu = data[1]

    def is_connected(self) -> bool:
        return self._connHandle is not None

    def read(self) -> bytes:
        """
        Return the bytes received since the last call (b"" if none). Never waits.
        """
        data = self._ble.gatts_read(self._rxHandle)
        if self._connHandle is None:
            return b""      # drop anything a client that has gone left half-sent
        return data

    def write(self, data: bytes) -> bool:
        """
        Send `data` to the connected client, split into notifications that fit the MTU.
        Returns False if there is no client or it disconnected part way through.

        Arguments:
            data - The bytes to send.
        """
        chunkSize = self._mtu - 3   # 3 bytes of each packet are the ATT header
        for start in range(0, len(data), chunkSize):
            chunk = data[start : start + chunkSize]
            for _ in range(_NOTIFY_RETRIES):
                if self._connHandle is None:
                    return False
                try:
                    # Real signature: gatts_notify(conn_handle, value_handle, data=None). The
                    # stubs leave out conn_handle, hence the ignore.
                    self._ble.gatts_notify(self._connHandle, self._txHandle, chunk)  # pyright: ignore[reportCallIssue]
                    break
                except OSError:     # the stack's send queue is full: give it a moment
                    sleep_ms(_NOTIFY_RETRY_MS)
            else:
                return False
        return True
