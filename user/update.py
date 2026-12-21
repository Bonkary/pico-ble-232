"""
Updating the Pico's program over Bluetooth (the terminal's --update option).

The newest program is the 'pico' folder of the GitHub repository. Its VERSION.txt is
compared with the one on the Pico; if GitHub's is newer, every file in the folder is
downloaded and sent to the Pico, which swaps them in and restarts (see Updater in the
Pico's logic.py). Uses only the standard library.
"""

import base64
import json
import urllib.error
import urllib.request

GITHUB_REPO = "Bonkary/pico-ble-232"
GITHUB_BRANCH = "main"
PICO_FOLDER = "pico"                # the folder in the repository that goes on the Pico
VERSION_FILE = "VERSION.txt"        # must match VERSION_FILE in the Pico's constants.py
SKIPPED_FILES = ("settings.json",)  # the Pico's own settings: never replaced by an update
HTTP_TIMEOUT_S = 15
CHUNK_BYTES = 240                   # file bytes per fdata message (320 in base64, under the Pico's limit)

class UpdateError(Exception):
    pass


def parse_version(version_text: str) -> tuple:
    """
    Turn "1.2.3" into (1, 2, 3) so versions compare in the right order. An empty text
    means no version (0,). Raises UpdateError if it isn't numbers separated by dots.

    Arguments:
        version_text - The version, e.g. "1.2.3" or "v1.2.3".
    """
    text = version_text.strip().lstrip("vV")
    if not text:
        return (0,)
    try:
        numbers = [int(part) for part in text.split(".")]
    except ValueError:
        raise UpdateError(f"'{version_text.strip()}' is not a version number")
    while len(numbers) > 1 and numbers[-1] == 0:
        numbers.pop()       # so 1.2 and 1.2.0 are equal
    return tuple(numbers)

def _http_get(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "ble232-updater"})
    try:
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT_S) as response:
            return response.read()
    except (urllib.error.URLError, OSError) as e:
        raise UpdateError(f"could not download {url}: {e}")

def fetch_github_version() -> str:
    """Return the text of VERSION.txt in the 'pico' folder on GitHub."""
    url = f"https://raw.githubusercontent.com/{GITHUB_REPO}/{GITHUB_BRANCH}/{PICO_FOLDER}/{VERSION_FILE}"
    return _http_get(url).decode("utf-8", "replace").strip()

def list_github_files() -> list:
    """
    Return [(name, download URL)] for the files in the 'pico' folder on GitHub. Folders,
    hidden files (such as .micropico) and SKIPPED_FILES are left out, and VERSION.txt comes last, so the
    Pico's version only changes once everything else has arrived.
    """
    url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/{PICO_FOLDER}?ref={GITHUB_BRANCH}"
    try:
        entries = json.loads(_http_get(url))
    except ValueError:
        raise UpdateError("GitHub sent a file list that could not be read")
    files = [(entry["name"], entry["download_url"]) for entry in entries
             if entry.get("type") == "file" and not entry["name"].startswith(".")
             and entry["name"] not in SKIPPED_FILES]
    files.sort(key=lambda file: file[0] == VERSION_FILE)
    if not any(name == VERSION_FILE for name, _ in files):
        raise UpdateError(f"the '{PICO_FOLDER}' folder on GitHub has no {VERSION_FILE}")
    return files

def download_files() -> list:
    """Return [(name, contents)] for every file in the 'pico' folder on GitHub, in sending order."""
    return [(name, _http_get(url)) for name, url in list_github_files()]

async def send_files(ask, files: list, on_progress=print):
    """
    Send files to the Pico and have it swap them in and restart.

    Arguments:
        ask - An async function that sends a control message to the Pico and returns its
              reply (None if it didn't answer).
        files - [(name, contents)] in the order to send them.
        on_progress - Called with a line of text for each file.
    """
    async def command(text: str) -> str:
        reply = await ask(text)
        if reply is None:
            raise UpdateError(f"the Pico did not answer '{text.split()[0]}'")
        if reply.startswith("ERROR"):
            raise UpdateError(f"the Pico said: {reply}")
        return reply

    await command("fbegin")
    for name, contents in files:
        on_progress(f"  sending {name} ({len(contents)} bytes)")
        await command(f"fopen {name}")
        for start in range(0, len(contents), CHUNK_BYTES):
            chunk = base64.b64encode(contents[start : start + CHUNK_BYTES]).decode("ascii")
            await command(f"fdata {chunk}")
        await command("fclose")
    return await command("commit")

async def run_update(ask, on_progress=print) -> int:
    """
    Update the Pico if GitHub has a newer version. Returns the exit code for the terminal.

    Arguments:
        ask - An async function that sends a control message to the Pico and returns its
              reply (None if it didn't answer).
        on_progress - Called with each line of text to show.
    """
    try:
        githubText = fetch_github_version()
        githubVersion = parse_version(githubText)
        if githubVersion == (0,):
            raise UpdateError(f"{VERSION_FILE} on GitHub is empty")

        picoText = await ask("version")
        if picoText is None:
            raise UpdateError("the Pico did not answer the version request")
        if picoText.startswith("ERROR"):
            raise UpdateError("the Pico's program is too old to be updated over Bluetooth; "
                              "copy the 'pico' folder to it over USB once")
        picoVersion = parse_version(picoText)

        on_progress(f"Version on the Pico: {picoText}   Version on GitHub: {githubText}")
        if githubVersion <= picoVersion:
            on_progress("The Pico is up to date.")
            return 0

        on_progress("Downloading the new version...")
        files = download_files()
        on_progress(f"Sending {len(files)} files to the Pico...")
        reply = await send_files(ask, files, on_progress)
        on_progress(reply)
        on_progress("Update finished. The Pico is restarting; connect again in a few seconds.")
        return 0
    except UpdateError as e:
        on_progress(f"Update failed: {e}")
        return 1
