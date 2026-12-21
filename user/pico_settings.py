"""
Editing the Pico's settings.json over Bluetooth (the terminal's --settings option).

Shows a menu of the settings with their current values; pick one to change it, as often
as you like, then save. Saving writes the changes to the Pico and offers to restart it,
since the Pico reads its settings only when it starts (see the Pico's settings.py).
"""

import asyncio
import json

MAX_NAME_BYTES = 26     # must match the name check in the Pico's settings.py

# What each setting is, in the order they appear in the menu.
DESCRIPTIONS = {
    "name": "Name",
    "baud": "Baud rate",
}

class SettingsError(Exception):
    pass


def parse_value(key: str, text: str):
    """
    Turn what was typed for a setting into its value. Raises SettingsError if it isn't valid.

    Arguments:
        key - The setting, e.g. "baud".
        text - What was typed, e.g. "9600".
    """
    if key == "name":
        if not text or len(text.encode()) > MAX_NAME_BYTES:
            raise SettingsError(f"the name must be 1 to {MAX_NAME_BYTES} characters")
        return text
    if key == "baud":
        try:
            baud = int(text)
        except ValueError:
            baud = 0
        if baud <= 0:
            raise SettingsError(f"'{text}' is not a baud rate")
        return baud
    return text

async def ask_user(prompt: str) -> str:
    """Read a line from the keyboard without stopping the Bluetooth link."""
    return (await asyncio.to_thread(input, prompt)).strip()

def show_menu(keys: list, current: dict, changes: dict):
    """
    Print the numbered list of settings with their values; changed ones are marked *.

    Arguments:
        keys - The settings, in menu order.
        current - The values on the Pico.
        changes - The values changed so far but not yet saved.
    """
    width = max(len(DESCRIPTIONS.get(key, key)) for key in keys)
    print()
    print("The Pico's settings:")
    for number, key in enumerate(keys, 1):
        value = changes.get(key, current[key])
        marker = "  * (not saved yet)" if key in changes else ""
        print(f"  {number}) {DESCRIPTIONS.get(key, key):<{width}}  {value}{marker}")

async def choose_changes(keys: list, current: dict) -> dict:
    """
    Let the user pick settings from a menu and change them until they save or quit.
    Returns the changes to save ({} for none).

    Arguments:
        keys - The settings, in menu order.
        current - The values on the Pico.
    """
    changes = {}
    while True:
        show_menu(keys, current, changes)
        choice = (await ask_user(f"Setting to change (1-{len(keys)}), S to save, Q to quit: ")).lower()
        if choice == "s":
            return changes
        if choice == "q":
            if not changes or (await ask_user("Throw away your changes? [y/N]: ")).lower() in ("y", "yes"):
                return {}
            continue
        if not choice.isdigit() or not 1 <= int(choice) <= len(keys):
            print(f"  Type a number from 1 to {len(keys)}, S or Q.")
            continue

        key = keys[int(choice) - 1]
        label = DESCRIPTIONS.get(key, key)
        while True:
            text = await ask_user(f"  {label} - new value (Enter to keep {changes.get(key, current[key])}): ")
            if not text:
                break
            try:
                value = parse_value(key, text)
            except SettingsError as e:
                print(f"    {e}")
                continue
            if value == current[key]:
                changes.pop(key, None)      # back to what the Pico has
            else:
                changes[key] = value
            break

async def edit_settings(ask) -> int:
    """
    Let the user change the Pico's settings. Returns the exit code for the terminal.

    Arguments:
        ask - An async function that sends a control message to the Pico and returns its
              reply (None if it didn't answer).
    """
    try:
        reply = await ask("getsettings")
        if reply is None:
            raise SettingsError("the Pico did not answer")
        if reply.startswith("ERROR"):
            raise SettingsError("the Pico's program is too old to have settings; "
                                "update it with --update first")
        try:
            current = json.loads(reply)
        except ValueError:
            raise SettingsError(f"the Pico sent settings that could not be read: {reply}")

        keys = [key for key in DESCRIPTIONS if key in current] + \
               [key for key in current if key not in DESCRIPTIONS]
        changes = await choose_changes(keys, current)
        if not changes:
            print("Nothing changed.")
            return 0

        reply = await ask("setsettings " + json.dumps(changes))
        if reply is None:
            raise SettingsError("the Pico did not answer, so the settings may not have been saved")
        if reply.startswith("ERROR"):
            raise SettingsError(f"the Pico said: {reply}")
        print("Saved. The Pico uses the new settings after it restarts.")

        answer = await ask_user("Restart the Pico now? [Y/n]: ")
        if answer.lower() in ("", "y", "yes"):
            await ask("restart")
            name = changes.get("name")
            print("The Pico is restarting." +
                  (f" Its Bluetooth name is now '{name}': connect with that name." if name else ""))
        return 0
    except SettingsError as e:
        print(f"Settings not changed: {e}")
        return 1
