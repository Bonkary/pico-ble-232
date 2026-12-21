"""
The terminal's own settings on this PC (not the Pico's): config.json in the usual place
for each system's per-user settings. For now it holds the default adapter name, set with
--default-name.
"""

import json
import os
import sys

APP_FOLDER = "ble232"
CONFIG_FILE = "config.json"

class ConfigError(Exception):
    pass


def config_path() -> str:
    """
    Return where config.json lives:
        Windows   %APPDATA%\\ble232\\config.json
        macOS     ~/Library/Application Support/ble232/config.json
        others    $XDG_CONFIG_HOME/ble232/config.json, or ~/.config/ble232/config.json
    """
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
    Return the saved settings ({} if there are none). A file that can't be read is
    reported and treated as empty.
    """
    path = config_path()
    try:
        with open(path, encoding="utf-8") as configFile:
            config = json.load(configFile)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        print(f"Ignoring {path}: it could not be read ({e})", file=sys.stderr)
        return {}
    if not isinstance(config, dict):
        print(f"Ignoring {path}: it is not a JSON object", file=sys.stderr)
        return {}
    return config

def save_config(changes: dict) -> str:
    """
    Save settings, keeping any others already in the file. Returns the file's path.
    Raises ConfigError if it can't be written.

    Arguments:
        changes - The settings to save, e.g. {"default_name": "Lab-PC"}.
    """
    path = config_path()
    config = load_config()
    config.update(changes)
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
