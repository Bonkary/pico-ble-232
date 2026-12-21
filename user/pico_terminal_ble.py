#!/usr/bin/env python3
"""
Terminal for the PicoBLE-232: makes the Pico a wireless serial cable to the PC's console.

Every key you press goes straight to the PC and everything the PC prints comes straight
back, so it behaves like a terminal plugged into the serial port: the PC's own prompt
(with its current directory), echo, Tab completion, arrow-key history, Ctrl-C, hidden
passwords, and full-screen programs all work as they would there.

Usage:
    python3 pico_terminal_ble.py [name] [--baud RATE]
    python3 pico_terminal_ble.py [name] --update

The name defaults to PicoSerial. --baud makes the Pico change the speed of its serial
link to the PC (it keeps that speed until it restarts); without it the Pico keeps
whatever speed it has. --update (-U) compares the Pico's program with the newest one on
GitHub, installs it over Bluetooth if it is newer, and exits (see update.py).
Needs `pip install bleak`.

On connecting it presses Enter once, so the console shows its prompt.
To leave, press Ctrl-] (or type ~. at the start of a line, as in ssh); Ctrl-C and
Ctrl-D go to the PC like every other key. If the Bluetooth connection drops, a message
says so and the script keeps trying to reconnect (Ctrl-] or Ctrl-C quits while it waits).

Full-screen programs (vim, top, less) use the console's idea of the window size, which
for a serial port is usually 80x24. To match your window, run on the PC:
    stty rows <lines> cols <columns>

Why Linux does not go through bleak for the connection itself: MicroPython's Pico W
Bluetooth stack (btstack) adds a "Service Changed" characteristic that cannot be
subscribed to. BlueZ insists on subscribing to it, fails, and throws away the whole
service list, so bleak reports that the UART characteristics do not exist. On Linux this
script therefore talks ATT (the protocol under GATT) itself over an L2CAP socket, which
needs no root. bleak is still used to find the Pico, and for everything on Windows/macOS.
"""

import argparse
import asyncio
import ctypes
import os
import socket
import struct
import sys
import threading

from bleak import BleakClient, BleakScanner

import update

DEFAULT_NAME = "PicoSerial"     # must match BLE_NAME in the Pico's constants.py
RX_UUID = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"   # we write keystrokes here
TX_UUID = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"   # the Pico notifies console output here
IAC = 0xFF                      # must match IAC in the Pico's constants.py
IAC_CONTROL = 0x43              # must match IAC_CONTROL in the Pico's constants.py
QUIT_KEY = 0x1D                 # Ctrl-]
CTRL_C = 0x03
SCAN_TIMEOUT_S = 10
RECONNECT_DELAY_S = 2           # pause between reconnect attempts
CONTROL_REPLY_TIMEOUT_S = 5     # how long to wait for the Pico to answer a control message
DEVICE_LABEL = "PicoBLE-232"    # what the device is called in messages
ATT_TIMEOUT_S = 10              # how long to wait for the Pico to answer one ATT request
WANTED_MTU = 247                # the Pico agrees to at most 256 (BleUart's mtu argument)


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

# ---- the screen and keyboard ---------------------------------------------------

def say(text: str, new_line_first: bool = False):
    """
    Print one of this script's own messages (the terminal may be in raw mode).

    Arguments:
        text - The message.
        new_line_first - True to start on a fresh line, e.g. when the cursor is at a prompt.
    """
    sys.stdout.buffer.write((("\r\n" if new_line_first else "") + text + "\r\n").encode())
    sys.stdout.flush()

def show_output(data: bytes):
    """Write the PC's output to the screen exactly as it came."""
    sys.stdout.buffer.write(data)
    sys.stdout.flush()


class RawTerminal:
    """
    Puts the local terminal in raw mode while in use: keys are passed on one at a time
    and unchanged (Ctrl-C included), and nothing is echoed locally, because the PC does
    the echoing. Restores the terminal on exit.
    """

    def __enter__(self):
        self._saved = None
        self._savedWindows = []     # (console handle, mode) pairs to put back
        if not sys.stdin.isatty():
            return self
        if os.name == "nt":
            # Output: let the console understand the PC's colour and cursor codes.
            self._set_windows_mode(_STD_OUTPUT_HANDLE, set_bits=_ENABLE_VIRTUAL_TERMINAL_PROCESSING)
            # Input: pass Ctrl-C on as a key (for the PC) instead of stopping this script.
            self._set_windows_mode(_STD_INPUT_HANDLE, clear_bits=_ENABLE_PROCESSED_INPUT)
        else:
            import termios
            import tty
            self._saved = termios.tcgetattr(sys.stdin.fileno())
            tty.setraw(sys.stdin.fileno())
        return self

    def __exit__(self, *exc):
        if self._saved is not None:
            import termios
            termios.tcsetattr(sys.stdin.fileno(), termios.TCSADRAIN, self._saved)
        for handle, mode in self._savedWindows:
            ctypes.windll.kernel32.SetConsoleMode(handle, mode)

    def _set_windows_mode(self, which: int, set_bits: int = 0, clear_bits: int = 0):
        """
        Change a Windows console mode, remembering the old one for __exit__.

        Arguments:
            which - _STD_INPUT_HANDLE or _STD_OUTPUT_HANDLE.
            set_bits - Mode flags to turn on.
            clear_bits - Mode flags to turn off.
        """
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(which)
        mode = ctypes.c_uint32()
        if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            self._savedWindows.append((handle, mode.value))
            kernel32.SetConsoleMode(handle, (mode.value | set_bits) & ~clear_bits)

_STD_INPUT_HANDLE = -10
_STD_OUTPUT_HANDLE = -11
_ENABLE_PROCESSED_INPUT = 0x0001
_ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004

# Windows console key codes (after a 0x00 or 0xE0 prefix) and what a terminal sends for them.
_WINDOWS_KEYS = {"H": b"\x1b[A", "P": b"\x1b[B", "M": b"\x1b[C", "K": b"\x1b[D",
                 "G": b"\x1b[H", "O": b"\x1b[F", "S": b"\x1b[3~", "R": b"\x1b[2~",
                 "I": b"\x1b[5~", "Q": b"\x1b[6~"}

def start_key_reader(loop: asyncio.AbstractEventLoop, keys: asyncio.Queue):
    """
    Read the keyboard on a background thread and put each batch of bytes in `keys`
    (None at end of input).

    Arguments:
        loop - The event loop that owns `keys`.
        keys - Where the bytes go.
    """
    def put(data):
        loop.call_soon_threadsafe(keys.put_nowait, data)

    def read_posix():
        fd = sys.stdin.fileno()
        piped = not sys.stdin.isatty()
        while True:
            data = os.read(fd, 1024)
            if not data:
                put(None)
                return
            put(data.replace(b"\n", b"\r") if piped else data)   # Enter is \r on a terminal

    def read_windows():
        import msvcrt
        while True:
            char = msvcrt.getwch()
            # A special key (arrow, Home...) arrives as a prefix and its code together, so the
            # code is already waiting; a typed "à" is also "\xe0" but has nothing after it.
            if char == "\x00" or (char == "\xe0" and msvcrt.kbhit()):
                put(_WINDOWS_KEYS.get(msvcrt.getwch(), b""))
            elif char == "\x08":
                put(b"\x7f")    # Backspace: Linux consoles expect DEL, not Ctrl-H
            else:
                if "\ud800" <= char <= "\udbff":     # first half of e.g. an emoji
                    char += msvcrt.getwch()
                    char = char.encode("utf-16", "surrogatepass").decode("utf-16", "replace")
                put(char.encode("utf-8", "replace"))

    reader = read_windows if os.name == "nt" and sys.stdin.isatty() else read_posix
    threading.Thread(target=reader, daemon=True).start()

class QuitFilter:
    """
    Watches the typed bytes for the ways to leave: Ctrl-] anywhere, or ~. at the start of
    a line (~~ there sends a single ~). Everything else passes through unchanged.
    """

    def __init__(self):
        self._atLineStart = True
        self._pendingTilde = False

    def filter(self, data: bytes) -> tuple[bytes, bool]:
        """
        Return (bytes to send, whether to quit).

        Arguments:
            data - Bytes typed since the last call.
        """
        out = bytearray()
        for byte in data:
            if byte == QUIT_KEY:
                return bytes(out), True
            if self._pendingTilde:
                self._pendingTilde = False
                if byte == ord("."):
                    return bytes(out), True
                out.append(ord("~"))
                if byte == ord("~"):
                    self._atLineStart = False
                    continue
            elif self._atLineStart and byte == ord("~"):
                self._pendingTilde = True
                continue
            out.append(byte)
            self._atLineStart = byte in (10, 13)
        return bytes(out), False

# ---- the link to the Pico ------------------------------------------------------

class Session:
    """
    One Bluetooth connection to the Pico. Decodes what the Pico sends: console output
    goes to the screen, answers to control messages go to `controlReplies`.
    """

    _DATA = 0
    _AFTER_IAC = 1
    _CONTROL = 2

    def __init__(self):
        self.controlReplies = asyncio.Queue()
        self.disconnected = asyncio.Event()
        self.closing = False        # we are closing the link ourselves
        self._state = self._DATA
        self._control = bytearray()

    def on_notify(self, data: bytes):
        if self._state == self._DATA and IAC not in data:
            show_output(data)       # the usual case: plain console output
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
            show_output(bytes(out))

    def on_disconnect(self):
        if not self.closing:
            self.disconnected.set()

def encode_keys(data: bytes) -> bytes:
    """Double any 0xFF in typed bytes, so the Pico doesn't take it as a control message."""
    return data.replace(bytes([IAC]), bytes([IAC, IAC]))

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
    await send(link, bytes([IAC, IAC_CONTROL]) + text.encode() + b"\n")
    try:
        return await asyncio.wait_for(session.controlReplies.get(), CONTROL_REPLY_TIMEOUT_S)
    except asyncio.TimeoutError:
        return None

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

async def wait_for_quit_key(keys: asyncio.Queue):
    """Return once Ctrl-], Ctrl-C or the end of input is typed; other keys are ignored."""
    while True:
        data = await keys.get()
        if data is None or QUIT_KEY in data or CTRL_C in data:
            return

async def reconnect(name: str, keys: asyncio.Queue):
    """
    Keep trying to connect until it works. Returns (link, session), or None if the user
    quit while waiting.
    """
    say(f"Trying to reconnect to '{name}'... (Ctrl-] or Ctrl-C to quit)")
    quitTask = asyncio.create_task(wait_for_quit_key(keys))
    try:
        while True:
            session = Session()
            attempt = asyncio.create_task(connect(name, session))
            done, _ = await asyncio.wait({attempt, quitTask}, return_when=asyncio.FIRST_COMPLETED)
            if quitTask in done:
                attempt.cancel()
                await asyncio.gather(attempt, return_exceptions=True)
                return None
            try:
                link = attempt.result()
            except Exception:
                link = None
            if link is not None:
                return link, session
            done, _ = await asyncio.wait({quitTask}, timeout=RECONNECT_DELAY_S)
            if done:
                return None
    finally:
        quitTask.cancel()

async def run_session(link, session: Session, args: argparse.Namespace, keys: asyncio.Queue,
                      first: bool) -> int | None:
    """
    Pass keys to the Pico and its output to the screen until the user quits (returns the
    exit code) or the connection drops (returns None).

    Arguments:
        link - The connected link.
        session - The state for this connection.
        args - The command-line arguments.
        keys - Typed bytes, from start_key_reader.
        first - True for the first connection, False after a reconnect.
    """
    getKey = None
    lostWait = asyncio.create_task(session.disconnected.wait())
    try:
        if args.baud is not None:
            # Sent again after a reconnect: if the Pico restarted, it is back at its default speed.
            reply = await send_control(link, session, f"baud {args.baud}")
            if reply is None:
                say("The Pico did not answer the baud rate request.")
                return 1
            say(reply)
            if reply.startswith("ERROR"):
                return 1

        if first:
            say(f"Connected to the {DEVICE_LABEL}. Press Ctrl-] to quit.")
        else:
            say("*** Reconnected. ***")
        await send(link, b"\r")     # press Enter so the console shows its prompt

        quitFilter = QuitFilter()
        while True:
            if getKey is None:
                getKey = asyncio.create_task(keys.get())
            done, _ = await asyncio.wait({getKey, lostWait}, return_when=asyncio.FIRST_COMPLETED)
            if lostWait in done:
                return None
            data = getKey.result()
            getKey = None
            ended = data is None
            while not ended and not keys.empty():   # send pasted text in as few packets as possible
                more = keys.get_nowait()
                if more is None:
                    ended = True
                else:
                    data += more
            data, quit = quitFilter.filter(data or b"")
            if data:
                await send(link, encode_keys(data))
            if quit or ended:
                return 0
    except Exception:
        if session.closing:
            raise
        return None     # a write failed: the connection is gone
    finally:
        for task in (getKey, lostWait):
            if task is not None:
                task.cancel()
        session.closing = True
        try:
            await link.close()
        except Exception:
            pass

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Terminal for the PicoBLE-232 Bluetooth serial bridge.")
    parser.add_argument("name", nargs="?", default=DEFAULT_NAME,
                        help=f"the Pico's Bluetooth name (default {DEFAULT_NAME})")
    parser.add_argument("-b", "--baud", type=int,
                        help="baud rate for the Pico's serial link to the PC, e.g. 9600")
    parser.add_argument("-U", "--update", action="store_true",
                        help="update the Pico's program from GitHub if there is a newer version, then exit")
    args = parser.parse_args()
    if args.update and args.baud is not None:
        parser.error("--update and --baud can't be used together")
    if args.baud is not None and args.baud <= 0:
        parser.error("--baud must be a positive number")
    return args


async def main() -> int:
    args = parse_args()

    print(f"Looking for '{args.name}'...")
    session = Session()
    link = await connect(args.name, session)
    if link is None:
        print("Not found. Is the Pico in Bluetooth mode and not connected to anything else?")
        return 1

    if args.update:
        try:
            return await update.run_update(lambda text: send_control(link, session, text))
        finally:
            session.closing = True
            try:
                await link.close()
            except Exception:
                pass

    keys = asyncio.Queue()
    with RawTerminal():
        start_key_reader(asyncio.get_running_loop(), keys)
        first = True
        while True:
            exitCode = await run_session(link, session, args, keys, first)
            if exitCode is not None:
                say("Disconnected.", new_line_first=True)
                return exitCode
            say(f"*** Connection lost. Please reconnect the {DEVICE_LABEL}. ***", new_line_first=True)
            first = False
            result = await reconnect(args.name, keys)
            if result is None:
                say("Stopped.")
                return 1
            link, session = result

def cli():
    """Entry point for the installed `ble232` command."""
    try:
        sys.exit(asyncio.run(main()))
    except KeyboardInterrupt:   # Ctrl-C while looking for the Pico, before raw mode
        print()
        sys.exit(1)

if __name__ == "__main__":
    cli()
