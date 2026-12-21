"""
The terminal's --update option: updates the terminal itself, then the Pico's program.

Both compare a VERSION.txt with the one on GitHub and only update when GitHub's is newer:
  - The terminal: user/VERSION.txt. The Windows exe downloads the ble232.exe attached to
    the GitHub Release tagged v<version> (built by .github/workflows/build-exe.yml) and
    puts it in place of itself. Run from source (installed with `pip install -e .`), it
    replaces its files in the folder they are in.
  - The Pico: pico/VERSION.txt. Every file in the 'pico' folder is sent over Bluetooth;
    the Pico swaps them in and restarts (see Updater in the Pico's logic.py).

Files are read through GitHub's API rather than raw.githubusercontent.com, which can serve
copies up to 5 minutes old and so mix old and new files just after a push. Uses only the
standard library.
"""

import base64
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

GITHUB_REPO = "Bonkary/pico-ble-232"
GITHUB_BRANCH = "main"
VERSION_FILE = "VERSION.txt"        # must match VERSION_FILE in the Pico's constants.py
HTTP_TIMEOUT_S = 30

PICO_FOLDER = "pico"                # the folder in the repository that goes on the Pico
PICO_SKIPPED_FILES = ("settings.json",)     # the Pico's own settings: never replaced by an update
CHUNK_BYTES = 240                   # file bytes per fdata message (320 in base64, under the Pico's limit)

TERMINAL_FOLDER = "user"            # the folder in the repository the terminal runs from
RELEASE_ASSET = "ble232.exe"        # the exe attached to each GitHub Release

class UpdateError(Exception):
    pass

class NotFoundError(UpdateError):
    pass


# ---- versions and downloads -----------------------------------------------------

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

def _http_get(url: str, accept: str = None) -> bytes:
    headers = {"User-Agent": "ble232-updater"}
    if accept:
        headers["Accept"] = accept
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT_S) as response:
            return response.read()
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise NotFoundError(f"{url} was not found")
        if e.code == 403:
            raise UpdateError("GitHub refused the request; it allows about 60 an hour "
                              "from one address, so try again later")
        raise UpdateError(f"could not download {url}: {e}")
    except (urllib.error.URLError, OSError) as e:
        raise UpdateError(f"could not download {url}: {e}")

def _github_api(path: str):
    """Return the JSON GitHub's API gives for repos/<repo>/<path>."""
    data = _http_get(f"https://api.github.com/repos/{GITHUB_REPO}/{path}", "application/vnd.github+json")
    try:
        return json.loads(data)
    except ValueError:
        raise UpdateError("GitHub sent an answer that could not be read")

def _github_file(repo_path: str) -> bytes:
    """Return the current contents of a file in the repository, e.g. "pico/main.py"."""
    url = (f"https://api.github.com/repos/{GITHUB_REPO}/contents/{urllib.parse.quote(repo_path)}"
           f"?ref={GITHUB_BRANCH}")
    return _http_get(url, "application/vnd.github.raw")

def _github_version(folder: str) -> tuple:
    """Return (text, parsed) of VERSION.txt in a folder on GitHub; raises if it's empty."""
    text = _github_file(f"{folder}/{VERSION_FILE}").decode("utf-8", "replace").strip()
    version = parse_version(text)
    if version == (0,):
        raise UpdateError(f"{folder}/{VERSION_FILE} on GitHub is empty")
    return text, version

def _download_folder(folder: str, skipped: tuple = ()) -> list:
    """
    Return [(name, contents)] for the files in a folder on GitHub. Sub-folders, hidden
    files (such as .micropico) and `skipped` are left out, and VERSION.txt comes last, so
    the version only changes once everything else is in place.

    Arguments:
        folder - The folder in the repository, e.g. "pico".
        skipped - File names to leave out.
    """
    entries = _github_api(f"contents/{folder}?ref={GITHUB_BRANCH}")
    names = [entry["name"] for entry in entries
             if entry.get("type") == "file" and not entry["name"].startswith(".")
             and entry["name"] not in skipped]
    if VERSION_FILE not in names:
        raise UpdateError(f"the '{folder}' folder on GitHub has no {VERSION_FILE}")
    names.sort(key=lambda name: name == VERSION_FILE)
    return [(name, _github_file(f"{folder}/{name}")) for name in names]

# ---- the terminal ----------------------------------------------------------------

def _terminal_folder() -> str:
    """The folder the terminal's own files are in (inside the exe: where it unpacked them)."""
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))

def terminal_version() -> str:
    """Return this terminal's version from its VERSION.txt, or "0" if it has none."""
    try:
        with open(os.path.join(_terminal_folder(), VERSION_FILE), encoding="utf-8") as versionFile:
            return versionFile.read().strip() or "0"
    except OSError:
        return "0"

def cleanup_old_exe():
    """Delete the exe a previous update left behind (it can't be deleted while it runs)."""
    if getattr(sys, "frozen", False):
        try:
            os.remove(os.path.abspath(sys.executable) + ".old")
        except OSError:
            pass

def _replace_exe(version_text: str, on_progress):
    """
    Download the exe from the GitHub Release for a version and put it in place of the
    running one. Windows won't overwrite a running exe but will rename it, so the running
    one becomes "<name>.old" (deleted at the next start) and the new one takes its name.

    Call this last: a one-file PyInstaller exe reads its modules from its own file as they
    are first imported, so after the swap any new import reads the new exe and fails.

    Arguments:
        version_text - The version to install, e.g. "0.2.0"; its release is tagged v0.2.0.
        on_progress - Called with each line of text to show.
    """
    tag = "v" + version_text.lstrip("vV")
    try:
        release = _github_api(f"releases/tags/{tag}")
    except NotFoundError:
        raise UpdateError(f"version {version_text} has no release on GitHub yet. A new release "
                          "takes a few minutes to build after it is published: try again shortly")
    asset = next((item for item in release.get("assets", []) if item.get("name") == RELEASE_ASSET), None)
    if asset is None:
        raise UpdateError(f"the {tag} release has no {RELEASE_ASSET} yet: try again in a few minutes")

    on_progress(f"Downloading {RELEASE_ASSET} {version_text}...")
    data = _http_get(asset["browser_download_url"])
    if not data.startswith(b"MZ"):
        raise UpdateError(f"the downloaded {RELEASE_ASSET} is not a Windows program")

    exePath = os.path.abspath(sys.executable)
    newPath = exePath + ".new"
    oldPath = exePath + ".old"
    pageUrl = release.get("html_url", f"https://github.com/{GITHUB_REPO}/releases")
    try:
        with open(newPath, "wb") as newFile:
            newFile.write(data)
    except OSError as e:
        raise UpdateError(f"could not write next to {exePath} ({e}). Download the new version "
                          f"yourself from {pageUrl}")
    try:
        if os.path.exists(oldPath):
            os.remove(oldPath)
        os.replace(exePath, oldPath)
    except OSError as e:
        raise UpdateError(f"could not replace {exePath} ({e}). The new version is saved as {newPath}: "
                          "rename it over the old one once this window is closed")
    try:
        os.replace(newPath, exePath)
    except OSError as e:
        os.replace(oldPath, exePath)    # put the running one back
        raise UpdateError(f"could not put the new version in place ({e}). It is saved as {newPath}")

def _replace_source_files(on_progress):
    """
    Download the terminal's files from GitHub and put them in place of these. Meant for
    `pip install -e .`, where the files run from where they were cloned.

    Arguments:
        on_progress - Called with each line of text to show.
    """
    folder = _terminal_folder()
    parts = os.path.normcase(folder).split(os.sep)
    if "site-packages" in parts or "dist-packages" in parts:
        raise UpdateError(f"the terminal was installed without -e, so its files ({folder}) "
                          "can't be updated in place. Update the clone it came from and run "
                          "`pip install .` again, or reinstall with `pip install -e .`")

    on_progress("Downloading the new version...")
    files = _download_folder(TERMINAL_FOLDER)
    try:
        for name, contents in files:    # write every file first, so a failure changes nothing
            with open(os.path.join(folder, name + ".new"), "wb") as newFile:
                newFile.write(contents)
        for name, _ in files:           # then swap them in, VERSION.txt last
            on_progress(f"  updating {name}")
            os.replace(os.path.join(folder, name + ".new"), os.path.join(folder, name))
    except OSError as e:
        raise UpdateError(f"could not write to {folder}: {e}")
    finally:
        for name, _ in files:
            try:
                os.remove(os.path.join(folder, name + ".new"))
            except OSError:
                pass

def run_terminal_update(on_progress=print) -> int:
    """
    Update the terminal if GitHub has a newer version. Returns the exit code. The update
    takes effect the next time the terminal starts.

    Arguments:
        on_progress - Called with each line of text to show.
    """
    try:
        localText = terminal_version()
        githubText, githubVersion = _github_version(TERMINAL_FOLDER)
        on_progress(f"Terminal version: {localText}   Version on GitHub: {githubText}")
        if githubVersion <= parse_version(localText):
            on_progress("The terminal is up to date.")
            return 0
        if getattr(sys, "frozen", False):
            if sys.platform != "win32":
                raise UpdateError("only the Windows exe can update itself; get the new version from GitHub")
            _replace_exe(githubText, on_progress)
        else:
            _replace_source_files(on_progress)
        on_progress(f"The terminal is updated to {githubText}; the new version runs from the next start.")
        return 0
    except UpdateError as e:
        on_progress(f"Terminal update failed: {e}")
        return 1

# ---- the Pico --------------------------------------------------------------------

class ProgressBar:
    """
    A progress bar on one line of the screen, redrawn in place:
        [##############----------------]  47%  12.6 / 26.8 KB
    Draws nothing when the output isn't a terminal (e.g. redirected to a file).
    """

    WIDTH = 30      # characters between the brackets

    def __init__(self, total_bytes: int):
        """
        Arguments:
            total_bytes - The amount that 100% stands for.
        """
        self._total = max(total_bytes, 1)
        self._enabled = sys.stdout.isatty()
        self._drawn = False

    def show(self, done_bytes: int):
        """
        Redraw the bar.

        Arguments:
            done_bytes - How much is done so far.
        """
        if not self._enabled:
            return
        fraction = min(done_bytes / self._total, 1.0)
        filled = int(fraction * self.WIDTH)
        bar = "#" * filled + "-" * (self.WIDTH - filled)
        sys.stdout.write(f"\r  [{bar}] {fraction:4.0%}  {done_bytes / 1024:.1f} / {self._total / 1024:.1f} KB")
        sys.stdout.flush()
        self._drawn = True

    def finish(self):
        """End the bar's line, so the next message starts on a fresh one."""
        if self._drawn:
            sys.stdout.write("\n")
            sys.stdout.flush()
            self._drawn = False

async def send_files(ask, files: list):
    """
    Send files to the Pico, showing a progress bar, and have it swap them in and restart.

    Arguments:
        ask - An async function that sends a control message to the Pico and returns its
              reply (None if it didn't answer).
        files - [(name, contents)] in the order to send them.
    """
    async def command(text: str) -> str:
        reply = await ask(text)
        if reply is None:
            raise UpdateError(f"the Pico did not answer '{text.split()[0]}'")
        if reply.startswith("ERROR"):
            raise UpdateError(f"the Pico said: {reply}")
        return reply

    progressBar = ProgressBar(sum(len(contents) for _, contents in files))
    sentBytes = 0
    try:
        progressBar.show(0)
        await command("fbegin")
        for name, contents in files:
            await command(f"fopen {name}")
            for start in range(0, len(contents), CHUNK_BYTES):
                piece = contents[start : start + CHUNK_BYTES]
                await command(f"fdata {base64.b64encode(piece).decode('ascii')}")
                sentBytes += len(piece)
                progressBar.show(sentBytes)
            await command("fclose")
    finally:
        progressBar.finish()    # also when it fails, so the error starts on its own line
    return await command("commit")

async def run_pico_update(ask, on_progress=print) -> int:
    """
    Update the Pico if GitHub has a newer version. Returns the exit code for the terminal.

    Arguments:
        ask - An async function that sends a control message to the Pico and returns its
              reply (None if it didn't answer).
        on_progress - Called with each line of text to show.
    """
    try:
        githubText, githubVersion = _github_version(PICO_FOLDER)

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
        files = _download_folder(PICO_FOLDER, PICO_SKIPPED_FILES)
        on_progress(f"Sending {len(files)} files to the Pico...")
        reply = await send_files(ask, files)
        on_progress(reply)
        on_progress("Update finished. The Pico is restarting; connect again in a few seconds.")
        return 0
    except UpdateError as e:
        on_progress(f"Pico update failed: {e}")
        return 1
