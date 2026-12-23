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
    python3 pico_terminal_ble.py [name] --settings
    python3 pico_terminal_ble.py [name] --reset
    python3 pico_terminal_ble.py --scan
    python3 pico_terminal_ble.py --default-name NAME

The name defaults to the one saved with --default-name, or else PicoSerial. --baud makes the Pico change the speed of its serial
link to the PC (it keeps that speed until it restarts); without it the Pico keeps
whatever speed it has. --update (-U) updates this terminal and then the Pico's program from
GitHub, wherever GitHub has a newer version, and exits (see update.py).
--settings (-S) shows the Pico's settings (its name and default baud rate), lets you
change them, and exits (see pico_settings.py). --reset puts all of the Pico's settings back
to their defaults, after asking, and exits. --scan (-s) lists the adapters nearby that
are free to connect to, and exits. --default-name (-D) saves the name to look for when
none is given (see terminal_config.py), and exits.
Needs `pip install bleak`. The Bluetooth side is in pico_link.py.

On connecting it presses Enter once, so the console shows its prompt.
To leave, press Ctrl-] (or type ~. at the start of a line, as in ssh); Ctrl-C and
Ctrl-D go to the PC like every other key. If the Bluetooth connection drops, a message
says so and the script keeps trying to reconnect (Ctrl-] or Ctrl-C quits while it waits).

Full-screen programs (vim, top, less) use the console's idea of the window size, which
for a serial port is usually 80x24. To match your window, run on the PC:
    stty rows <lines> cols <columns>
"""

import argparse
import asyncio
import ctypes
import os
import sys
import threading

import pico_settings
import terminal_config
import update
from pico_common import DEFAULT_NAME, DEVICE_LABEL, MAX_NAME_BYTES, encode_keys
from pico_link import SCAN_LIST_S, Session, connect, scan_adapters, send, send_control

__version__ = update.terminal_version()     # from user/VERSION.txt, as pyproject.toml reads it

QUIT_KEY = 0x1D                 # Ctrl-]
CTRL_C = 0x03
RECONNECT_DELAY_S = 2           # pause between reconnect attempts
RESPONSE_TIMEOUT_S = 3          # warn if the PC hasn't answered the first Enter by then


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

# ---- connecting and running a session -----------------------------------------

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
            session = Session(show_output)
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

async def warn_if_no_response(session: Session):
    """
    Wait for the PC to answer the Enter pressed on connecting; if it says nothing within
    RESPONSE_TIMEOUT_S, tell the user it may be frozen. Typing carries on meanwhile.

    Arguments:
        session - The state for this connection, with outputSeen cleared just before Enter was sent.
    """
    try:
        await asyncio.wait_for(session.outputSeen.wait(), RESPONSE_TIMEOUT_S)
    except asyncio.TimeoutError:
        say(f"*** The PC has not responded after {RESPONSE_TIMEOUT_S} seconds. It may be frozen or busy, "
            "the baud rate may not match (see --baud and --settings), or the serial cable may be "
            "loose. Keys you type are still sent. ***", new_line_first=True)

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
    responseCheck = None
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
        session.outputSeen.clear()
        await send(link, b"\r")     # press Enter so the console shows its prompt
        responseCheck = asyncio.create_task(warn_if_no_response(session))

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
        for task in (getKey, lostWait, responseCheck):
            if task is not None:
                task.cancel()
        session.closing = True
        try:
            await link.close()
        except Exception:
            pass

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Terminal for the PicoBLE-232 Bluetooth serial bridge.")
    parser.add_argument("name", nargs="?",
                        help=f"the Pico's Bluetooth name (default: the one saved with --default-name, "
                             f"else {DEFAULT_NAME})")
    parser.add_argument("-b", "--baud", type=int,
                        help="baud rate for the Pico's serial link to the PC, e.g. 9600")
    parser.add_argument("-U", "--update", action="store_true",
                        help="update this terminal and the Pico's program from GitHub where there "
                             "is a newer version, then exit")
    parser.add_argument("-S", "--settings", action="store_true",
                        help="view and change the Pico's settings (name, default baud rate), then exit")
    parser.add_argument("--reset", action="store_true",
                        help="reset all of the Pico's settings to their defaults, then exit")
    parser.add_argument("-s", "--scan", action="store_true",
                        help="list the adapters nearby that are free to connect to, then exit")
    parser.add_argument("-D", "--default-name", metavar="NAME",
                        help="save NAME as the adapter to look for when no name is given, then exit")
    args = parser.parse_args()
    chosen = [flag for flag, used in (("--baud", args.baud is not None), ("--update", args.update),
                                      ("--settings", args.settings), ("--scan", args.scan),
                                      ("--default-name", args.default_name is not None),
                                      ("--reset", args.reset)) if used]
    if len(chosen) > 1:
        parser.error(f"{' and '.join(chosen)} can't be used together")
    if args.baud is not None and args.baud <= 0:
        parser.error("--baud must be a positive number")
    if args.default_name is not None:
        if args.name is not None:
            parser.error("give the name once, after --default-name")
        if not args.default_name or len(args.default_name.encode()) > MAX_NAME_BYTES:
            parser.error(f"the name must be 1 to {MAX_NAME_BYTES} characters")
    if args.name is None:
        args.name = terminal_config.load_default_name() or DEFAULT_NAME
    return args

def save_default_name(name: str) -> int:
    """Save the name to look for when none is given. Returns the exit code."""
    try:
        path = terminal_config.save_config({"default_name": name}, __version__)
    except terminal_config.ConfigError as e:
        print(f"Default name not saved: {e}")
        return 1
    print(f"Saved. The terminal now looks for '{name}' when no name is given ({path}).")
    return 0


async def list_adapters() -> int:
    """Scan for adapters and print them as a table. Returns the exit code."""
    print(f"Scanning for {DEVICE_LABEL} adapters ({SCAN_LIST_S} seconds)...")
    adapters = await scan_adapters()
    if not adapters:
        print("None found. Adapters that are connected to something else don't show up, and "
              "ones on older firmware can't be found this way: update them with --update.")
        return 1
    width = max(len("NAME"), *(len(adapter.name) for adapter in adapters))
    print(f"Found {len(adapters)}:")
    print(f"  {'NAME':<{width}}  VERSION  UNIT  SIGNAL")
    for adapter in adapters:
        print(f"  {adapter.name:<{width}}  {adapter.version:<7}  {adapter.unitId}  {adapter.rssi} dBm")
    names = [adapter.name for adapter in adapters]
    if len(set(names)) < len(names):
        print("Some adapters share a name, so connecting by name may reach the wrong one. "
              "Give each its own name with --settings.")
    print("To connect: ble232 <NAME>")
    return 0

async def with_pico(name: str, action) -> int:
    """
    Connect to the Pico, run one job that talks to it with control messages, and
    disconnect. Returns the job's exit code, or 1 if the Pico wasn't found.

    Arguments:
        name - The Pico's Bluetooth name.
        action - An async function taking `ask` (see send_control) and returning an exit code.
    """
    print(f"Looking for '{name}'...")
    session = Session(show_output)
    link = await connect(name, session)
    if link is None:
        print("Not found. Is the Pico in Bluetooth mode and not connected to anything else?")
        return 1
    try:
        return await action(lambda text: send_control(link, session, text))
    finally:
        session.closing = True
        try:
            await link.close()
        except Exception:
            pass

async def main() -> int:
    args = parse_args()
    if args.scan:
        return await list_adapters()
    if args.default_name is not None:
        return save_default_name(args.default_name)
    if args.settings:
        return await with_pico(args.name, pico_settings.edit_settings)
    if args.reset:
        return await with_pico(args.name, pico_settings.reset_settings)
    if args.update:
        picoCode = await with_pico(args.name, update.run_pico_update)
        print()
        # The terminal goes last, even though it needs no Pico: the Windows exe loads its
        # code from its own file as it goes, so once the new exe has replaced that file this
        # process must not need anything else from it (doing so crashed with a zlib error).
        terminalCode = update.run_terminal_update()
        return max(picoCode, terminalCode)

    print(f"Looking for '{args.name}'...")
    session = Session(show_output)
    link = await connect(args.name, session)
    if link is None:
        print("Not found. Is the Pico in Bluetooth mode and not connected to anything else?")
        return 1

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
    update.cleanup_old_exe()
    try:
        sys.exit(asyncio.run(main()))
    except KeyboardInterrupt:   # Ctrl-C while looking for the Pico, before raw mode
        print()
        sys.exit(1)

if __name__ == "__main__":
    cli()
