"""
The terminal's own settings on this PC (not the Pico's): config.json in the usual place
for each system's per-user settings. It holds the default adapter name, set with
--default-name, and the version of the terminal that last saved it, so a later version
can tell an older file apart.

Portable use: when running as the exe, a config.json in the same folder as the exe is
used instead, so the terminal and its settings can travel together (e.g. on a USB stick).
Create an empty config.json next to the exe to switch to it.
"""

import json
import os
import sys

APP_FOLDER = "ble232"
CONFIG_FILE = "config.json"

class ConfigError(Exception):
    pass


def portable_config_path():
    """
    Return the path of config.json next to the exe, or None when not running as the exe
    (as a script, "next to it" would be inside the source folder or site-packages).
    """
    if not getattr(sys, "frozen", False):
        return None
    # sys.executable is the exe itself; __file__ would be PyInstaller's temporary folder.
    return os.path.join(os.path.dirname(os.path.abspath(sys.executable)), CONFIG_FILE)

def config_path() -> str:
    """
    Return where config.json lives: next to the exe if there is one there (see
    portable_config_path), otherwise in the usual place:
        Windows   %APPDATA%\\ble232\\config.json
        macOS     ~/Library/Application Support/ble232/config.json
        others    $XDG_CONFIG_HOME/ble232/config.json, or ~/.config/ble232/config.json
    """
    portablePath = portable_config_path()
    if portablePath is not None and os.path.isfile(portablePath):
        return portablePath
    home = os.path.expanduser("~")
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.path.join(home, "AppData", "Roaming")
    elif sys.platform == "darwin":
        base = os.path.join(home, "Library", "Application Support")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(home, ".config")
    return os.path.join(base, APP_FOLDER, CONFIG_FILE)

def load_config() -> dict:
    """
    Return the saved settings ({} if there are none, or the file is empty). A file that
    can't be read is reported and treated as empty.
    """
    path = config_path()
    try:
        with open(path, encoding="utf-8") as configFile:
            text = configFile.read()
        if not text.strip():
            return {}       # e.g. an empty file just created to turn on portable use
        config = json.loads(text)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        print(f"Ignoring {path}: it could not be read ({e})", file=sys.stderr)
        return {}
    if not isinstance(config, dict):
        print(f"Ignoring {path}: it is not a JSON object", file=sys.stderr)
        return {}
    return config

def save_config(changes: dict, terminal_version: str) -> str:
    """
    Save settings, keeping any others already in the file, and record which version of
    the terminal saved them. Returns the file's path. Raises ConfigError if it can't be
    written.

    Arguments:
        changes - The settings to save, e.g. {"default_name": "Lab-PC"}.
        terminal_version - The terminal's version, e.g. "0.1.0", stored as "version".
    """
    path = config_path()
    config = load_config()
    config.update(changes)
    config["version"] = terminal_version
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as configFile:
            json.dump(config, configFile, indent=4)
            configFile.write("\n")
    except OSError as e:
        raise ConfigError(f"could not save {path}: {e}")
    return path

def load_default_name():
    """Return the default adapter name saved with --default-name, or None."""
    name = load_config().get("default_name")
    return name if isinstance(name, str) and name else None
