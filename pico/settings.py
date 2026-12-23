"""
The Pico's settings file: settings.json, read once at startup.

If the file doesn't exist it is created with the defaults, so there is always one to
edit. A setting that is missing or not valid falls back to its default; the file itself
is only rewritten to add settings it doesn't have yet, so a typo never wipes it out.
"""

import json

SETTINGS_FILE = "settings.json"


def _valid(key: str, value) -> bool:
    """Whether `value` can be used for the setting `key`."""
    if key == "name":
        return isinstance(value, str) and 0 < len(value.encode()) <= 26     # fits the advertising packet
    if key == "baud":
        return isinstance(value, int) and not isinstance(value, bool) and value > 0
    return True

def _write(settings: dict):
    with open(SETTINGS_FILE, "w") as settingsFile:
        json.dump(settings, settingsFile)

def save_settings(new_values: dict, defaults: dict):
    """
    Change settings in settings.json. Raises ValueError, and changes nothing, if any of
    them is unknown or not valid.

    Arguments:
        new_values - The settings to change, e.g. {"baud": 9600}; others keep their values.
        defaults - Every setting with its default value.
    """
    if not isinstance(new_values, dict):
        raise ValueError("the settings must be a JSON object")
    for key, value in new_values.items():
        if key not in defaults:
            raise ValueError(f"unknown setting '{key}'")
        if not _valid(key, value):
            raise ValueError(f"'{value}' is not a valid {key}")
    settings = load_settings(defaults)
    settings.update(new_values)
    _write(settings)

def reset_settings(defaults: dict):
    """
    Put every setting in settings.json back to its default.

    Arguments:
        defaults - Every setting with its default value.
    """
    _write(dict(defaults))

def load_settings(defaults: dict) -> dict:
    """
    Return the settings from settings.json, with defaults for anything missing or not
    valid. Creates the file if there is none.

    Arguments:
        defaults - Every setting with its default value, e.g. {"name": "PicoSerial"}.
    """
    try:
        with open(SETTINGS_FILE) as settingsFile:
            stored = json.load(settingsFile)
    except OSError:
        print("No", SETTINGS_FILE, "- creating it with the defaults")
        _write(defaults)
        return dict(defaults)
    except ValueError:
        print(SETTINGS_FILE, "is not valid JSON - using the defaults (the file is left as it is)")
        return dict(defaults)
    if not isinstance(stored, dict):
        print(SETTINGS_FILE, "is not a JSON object - using the defaults")
        return dict(defaults)

    settings = dict(defaults)
    for key in defaults:
        if key not in stored:
            continue
        if _valid(key, stored[key]):
            settings[key] = stored[key]
        else:
            print("Ignoring", key, "in", SETTINGS_FILE, "- not a valid value:", stored[key])

    missing = [key for key in defaults if key not in stored]
    if missing:
        stored.update({key: defaults[key] for key in missing})
        _write(stored)
    return settings
