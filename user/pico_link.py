"""
The connection to the Pico over Bluetooth: finding it, connecting, sending bytes and
control messages, and sorting what it sends back into console output and control replies.
Used by the terminal (pico_terminal_ble.py), --update (update.py) and --settings
(pico_settings.py). Needs `pip install bleak`.

Why Linux does not go through bleak for the connection itself: MicroPython's Pico W
Bluetooth stack (btstack) adds a "Service Changed" characteristic that cannot be
subscribed to. BlueZ insists on subscribing to it, fails, and throws away the whole
service list, so bleak reports that the UART characteristics do not exist. On Linux this
script therefore talks ATT (the protocol under GATT) itself over an L2CAP socket, which
needs no root. bleak is still used to find the Pico, and for everything on Windows/macOS.
"""

import asyncio
import ctypes
import os
import socket
import struct
import sys

from bleak import BleakClient, BleakScanner

from pico_common import IAC, IAC_CONTROL, encode_control

RX_UUID = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"   # we write keystrokes here
TX_UUID = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"   # the Pico notifies console output here
SCAN_TIMEOUT_S = 10
CONTROL_REPLY_TIMEOUT_S = 5     # how long to wait for the Pico to answer a control message
ATT_TIMEOUT_S = 10              # how long to wait for the Pico to answer one ATT request
WANTED_MTU = 247                # the Pico agrees to at most 256 (BleUart's mtu argument)
SCAN_LIST_S = 5                 # how long scan_adapters listens for broadcasts
MARKER_COMPANY_ID = 0xFFFF      # must match MARKER_COMPANY_ID in the Pico's constants.py
MARKER_MAGIC = b"B232"          # must match MARKER_MAGIC in the Pico's constants.py


class BleakLink:
    """
    The connection through bleak: used everywhere except Linux.
    """

    def __init__(self, device, on_notify, on_disconnect):
        self._client = BleakClient(device, disconnected_callback=lambda _: on_disconnect())
        self._onNotify = on_notify
        self.mtu = 23

    async def connect(self):
        await self._client.connect()
        await self._client.start_notify(TX_UUID, lambda _, data: self._onNotify(bytes(data)))
        self.mtu = self._client.mtu_size

    async def write(self, data: bytes):
        await self._client.write_gatt_char(RX_UUID, data, response=True)

    async def close(self):
        await self._client.disconnect()


# ATT opcodes (Bluetooth Core spec, Vol 3 Part F, 3.4)
_ATT_ERROR_RSP = 0x01
_ATT_MTU_REQ = 0x02
_ATT_FIND_INFO_REQ = 0x04
_ATT_READ_BY_TYPE_REQ = 0x08
_ATT_WRITE_REQ = 0x12
_ATT_NOTIFY = 0x1B
_ATT_INDICATE = 0x1D
_ATT_CONFIRM = 0x1E
_ATT_ERR_NOT_FOUND = 0x0A

_ATT_CID = 4                    # the fixed L2CAP channel ATT runs on
_BDADDR_LE_PUBLIC = 1
_BDADDR_LE_RANDOM = 2
_UUID_CHARACTERISTIC = 0x2803
_UUID_CCCD = 0x2902             # the descriptor a client writes to turn notifications on

class AttError(Exception):
    pass

class RawAttLink:
    """
    The connection on Linux: ATT over an L2CAP socket, bypassing BlueZ's GATT client.
    """

    def __init__(self, device, on_notify, on_disconnect):
        self._address = device.address
        props = (device.details or {}).get("props", {}) if isinstance(device.details, dict) else {}
        self._addressType = _BDADDR_LE_RANDOM if props.get("AddressType") == "random" else _BDADDR_LE_PUBLIC
        self._onNotify = on_notify
        self._onDisconnect = on_disconnect
        self._sock = None
        self._readerTask = None
        self._responses = asyncio.Queue()   # replies to our requests, in order
        self._txHandle = None
        self.mtu = 23

    def _sockaddr(self, address: str, address_type: int) -> bytes:
        # struct sockaddr_l2 { sa_family_t; __le16 psm; bdaddr_t (reversed); __le16 cid; __u8 type; }
        bdaddr = bytes(int(part, 16) for part in reversed(address.split(":")))
        return struct.pack("<HH6sHB", socket.AF_BLUETOOTH, 0, bdaddr, _ATT_CID, address_type)

    def _sys_call(self, func, address: bytes):
        # Python's socket module can't express an LE address or a CID, so call libc directly.
        buffer = ctypes.create_string_buffer(address, len(address))
        if func(self._sock.fileno(), buffer, len(address)) != 0:
            errorNumber = ctypes.get_errno()
            raise OSError(errorNumber, os.strerror(errorNumber))

    async def connect(self):
        libc = ctypes.CDLL(None, use_errno=True)
        self._sock = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_SEQPACKET, socket.BTPROTO_L2CAP)
        self._sys_call(libc.bind, self._sockaddr("00:00:00:00:00:00", _BDADDR_LE_PUBLIC))
        await asyncio.to_thread(self._sys_call, libc.connect, self._sockaddr(self._address, self._addressType))
        self._sock.setblocking(False)
        self._readerTask = asyncio.create_task(self._reader())

        reply = await self._request(struct.pack("<BH", _ATT_MTU_REQ, WANTED_MTU))
        self.mtu = min(WANTED_MTU, struct.unpack_from("<H", reply, 1)[0])

        characteristics = await self._discover_characteristics()
        try:
            self._txHandle = characteristics[TX_UUID]
            self._rxHandle = characteristics[RX_UUID]
        except KeyError:
            raise AttError("the Pico does not offer the Nordic UART characteristics")
        cccdHandle = await self._find_cccd(self._txHandle)
        await self._request(struct.pack("<BHH", _ATT_WRITE_REQ, cccdHandle, 0x0001))

    async def _reader(self):
        loop = asyncio.get_running_loop()
        try:
            while True:
                pdu = await loop.sock_recv(self._sock, 1024)
                if not pdu:
                    break
                opcode = pdu[0]
                if opcode in (_ATT_NOTIFY, _ATT_INDICATE):
                    if opcode == _ATT_INDICATE:
                        self._sock.send(bytes([_ATT_CONFIRM]))
                    if struct.unpack_from("<H", pdu, 1)[0] == self._txHandle:
                        self._onNotify(pdu[3:])
                else:
                    self._responses.put_nowait(pdu)
        except OSError:
            pass
        self._onDisconnect()
        self._responses.put_nowait(b"")     # wake anything waiting for a reply

    async def _request(self, pdu: bytes) -> bytes:
        """Send one ATT request and return its reply; raises AttError on an error reply."""
        self._sock.send(pdu)
        reply = await asyncio.wait_for(self._responses.get(), ATT_TIMEOUT_S)
        if not reply:
            raise ConnectionError("the Pico disconnected")
        if reply[0] == _ATT_ERROR_RSP:
            raise AttError(f"request 0x{pdu[0]:02x} failed with ATT error 0x{reply[4]:02x}", reply[4])
        return reply

    async def _discover_characteristics(self) -> dict:
        """Return {uuid string: value handle} for every 128-bit characteristic."""
        found = {}
        start = 0x0001
        wanted = {_uuid_bytes(TX_UUID): TX_UUID, _uuid_bytes(RX_UUID): RX_UUID}
        while start <= 0xFFFF:
            try:
                reply = await self._request(
                    struct.pack("<BHHH", _ATT_READ_BY_TYPE_REQ, start, 0xFFFF, _UUID_CHARACTERISTIC)
                )
            except AttError as e:
                if e.args[1] == _ATT_ERR_NOT_FOUND:
                    break
                raise
            entryLength = reply[1]
            for offset in range(2, len(reply) - entryLength + 1, entryLength):
                declHandle, _props, valueHandle = struct.unpack_from("<HBH", reply, offset)
                uuid = reply[offset + 5 : offset + entryLength]
                if uuid in wanted:
                    found[wanted[uuid]] = valueHandle
                start = declHandle + 1
        return found

    async def _find_cccd(self, value_handle: int) -> int:
        reply = await self._request(struct.pack("<BHH", _ATT_FIND_INFO_REQ, value_handle + 1, 0xFFFF))
        if reply[1] == 0x01:    # format 1: pairs of (handle, 16-bit UUID)
            for offset in range(2, len(reply) - 3, 4):
                handle, uuid = struct.unpack_from("<HH", reply, offset)
                if uuid == _UUID_CCCD:
                    return handle
                if uuid == _UUID_CHARACTERISTIC:
                    break       # reached the next characteristic
        raise AttError("the TX characteristic has no notification descriptor")

    async def write(self, data: bytes):
        await self._request(struct.pack("<BH", _ATT_WRITE_REQ, self._rxHandle) + data)

    async def close(self):
        if self._readerTask:
            self._readerTask.cancel()
        if self._sock:
            self._sock.close()


def _uuid_bytes(uuid: str) -> bytes:
    """A 128-bit UUID as it appears on the air: little-endian."""
    return bytes.fromhex(uuid.replace("-", ""))[::-1]

# ---- talking to the Pico -------------------------------------------------------

class Session:
    """
    One Bluetooth connection to the Pico. Decodes what the Pico sends: console output
    goes to `on_output`, answers to control messages go to `controlReplies`.
    """

    _DATA = 0
    _AFTER_IAC = 1
    _CONTROL = 2

    def __init__(self, on_output):
        """
        Arguments:
            on_output - Called with each piece of the PC's console output, as bytes.
        """
        self._onOutput = on_output
        self.controlReplies = asyncio.Queue()
        self.disconnected = asyncio.Event()
        self.outputSeen = asyncio.Event()   # set whenever console output arrives; clear it to watch for more
        self.closing = False        # we are closing the link ourselves
        self._state = self._DATA
        self._control = bytearray()

    def on_notify(self, data: bytes):
        if self._state == self._DATA and IAC not in data:
            self.outputSeen.set()
            self._onOutput(data)    # the usual case: plain console output
            return
        out = bytearray()
        for byte in data:
            if self._state == self._DATA:
                if byte == IAC:
                    self._state = self._AFTER_IAC
                else:
                    out.append(byte)
            elif self._state == self._AFTER_IAC:
                if byte == IAC:
                    out.append(IAC)
                    self._state = self._DATA
                elif byte == IAC_CONTROL:
                    self._control = bytearray()
                    self._state = self._CONTROL
                else:
                    self._state = self._DATA
            elif byte == 10:
                self.controlReplies.put_nowait(self._control.decode("utf-8", "replace"))
                self._state = self._DATA
            else:
                self._control.append(byte)
        if out:
            self.outputSeen.set()
            self._onOutput(bytes(out))

    def on_disconnect(self):
        if not self.closing:
            self.disconnected.set()

async def send(link, data: bytes):
    """Send bytes to the Pico in pieces that fit one Bluetooth packet."""
    chunkSize = max(20, link.mtu - 3)
    for start in range(0, len(data), chunkSize):
        await link.write(data[start : start + chunkSize])

async def send_control(link, session: Session, text: str) -> str | None:
    """
    Send a control message to the Pico (e.g. "baud 9600") and return its answer, or None
    if it didn't answer in time.
    """
    await send(link, encode_control(text))
    try:
        return await asyncio.wait_for(session.controlReplies.get(), CONTROL_REPLY_TIMEOUT_S)
    except asyncio.TimeoutError:
        return None

class Adapter:
    """A PicoBLE-232 found by scan_adapters."""

    def __init__(self, name: str, address: str, version: str, unit_id: str, rssi: int):
        """
        Arguments:
            name - Its Bluetooth name.
            address - Its Bluetooth address.
            version - The firmware version it broadcasts, e.g. "0.1.0".
            unit_id - Its unit ID as 4 hex digits, from the chip's serial number.
            rssi - Signal strength in dBm (closer to 0 is stronger).
        """
        self.name = name
        self.address = address
        self.version = version
        self.unitId = unit_id
        self.rssi = rssi

def parse_marker(manufacturer_data: dict):
    """
    Return (version, unit ID) from a device's broadcast manufacturer data if it carries the
    PicoBLE-232 marker (see adapter_marker in the Pico's logic.py), otherwise None.

    Arguments:
        manufacturer_data - {company ID: bytes}, as bleak's AdvertisementData has it.
    """
    data = manufacturer_data.get(MARKER_COMPANY_ID, b"")
    if len(data) < 9 or not data.startswith(MARKER_MAGIC):
        return None
    version = ".".join(str(number) for number in data[4:7])
    return version, data[7:9].hex()

async def scan_adapters(timeout: float = SCAN_LIST_S) -> list:
    """
    Listen for broadcasts and return the PicoBLE-232 adapters heard, strongest signal
    first. An adapter that something is connected to doesn't broadcast, so every one
    returned is free to connect to. Adapters on firmware older than the marker aren't found.

    Arguments:
        timeout - How long to listen, in seconds.
    """
    found = await BleakScanner.discover(timeout=timeout, return_adv=True)
    adapters = []
    for device, advertisement in found.values():
        marker = parse_marker(advertisement.manufacturer_data)
        if marker is None:
            continue
        name = advertisement.local_name or device.name or "(no name)"
        adapters.append(Adapter(name, device.address, marker[0], marker[1], advertisement.rssi))
    adapters.sort(key=lambda adapter: -adapter.rssi)
    return adapters

async def connect(name: str, session: Session):
    """
    Find the Pico and connect to it once. Returns the connected link, or None if the Pico
    was not found. Raises if it was found but the connection failed.
    """
    device = await BleakScanner.find_device_by_name(name, timeout=SCAN_TIMEOUT_S)
    if device is None:
        return None
    linkClass = RawAttLink if sys.platform.startswith("linux") else BleakLink
    link = linkClass(device, session.on_notify, session.on_disconnect)
    try:
        await link.connect()
    except BaseException:
        session.closing = True
        try:
            await link.close()
        except Exception:
            pass
        raise
    return link
