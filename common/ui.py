"""
Shared terminal helpers for the interactive scripts (questions, progress bars).
Every prompt shows its default in [brackets]; pressing Enter accepts it.
"""

import functools
import sys

print = functools.partial(print, flush=True)  # noqa: A001 - keep output in order with subprocesses


def ask(prompt, default=None, cast=str, validate=None):
    """Ask until the answer casts and validates. validate(value) returns an
    error message or None."""
    suffix = f" [{default}]" if default not in (None, "") else ""
    while True:
        try:
            raw = input(f"{prompt}{suffix}: > ").strip()
        except EOFError:
            print("\nNo input available (non-interactive terminal). Stopping.")
            raise SystemExit(1)
        if raw == "" and default is not None:
            raw = str(default)
        try:
            value = cast(raw)
        except (TypeError, ValueError):
            print(f"  Please enter a valid {getattr(cast, '__name__', 'value')}.")
            continue
        err = validate(value) if validate else None
        if err:
            print(f"  {err}")
            continue
        return value


def ask_yes_no(prompt, default=True):
    hint = "Y/n" if default else "y/N"
    while True:
        try:
            raw = input(f"{prompt} [{hint}] > ").strip().lower()
        except EOFError:
            print("\nNo input available (non-interactive terminal). Stopping.")
            raise SystemExit(1)
        if raw == "":
            return default
        if raw in ("y", "yes"):
            return True
        if raw in ("n", "no"):
            return False
        print("  Please answer y or n.")


def ask_letter(prompt, letters):
    """letters: dict like {'r': 'Recheck', 'p': 'Proceed anyway'}. Returns the letter."""
    options = " / ".join(f"[{k.upper()}] {v}" for k, v in letters.items())
    while True:
        try:
            raw = input(f"{prompt} {options} > ").strip().lower()
        except EOFError:
            print("\nNo input available (non-interactive terminal). Stopping.")
            raise SystemExit(1)
        if raw[:1] in letters:
            return raw[:1]
        print(f"  Please type one of: {', '.join(k.upper() for k in letters)}")


def ask_multi(prompt, options, default=None):
    """options: list of labels. Returns sorted 0-based indices. Empty answer
    allowed when default is '' (meaning none)."""
    for i, label in enumerate(options, 1):
        print(f"  {i}) {label}")
    while True:
        raw = ask(prompt + " (comma-separated numbers, empty for none)", default if default is not None else "")
        if raw.strip() == "":
            return []
        try:
            picks = sorted({int(x) - 1 for x in raw.replace(" ", "").split(",") if x})
        except ValueError:
            print("  Please enter numbers like 1,3")
            continue
        if all(0 <= p < len(options) for p in picks):
            return picks
        print(f"  Numbers must be between 1 and {len(options)}.")


def heading(text):
    print(f"\n{text}")


def progress(label, done, total, extra="", width=20):
    filled = int(width * min(done, total) / total) if total else width
    bar = "█" * filled + "░" * (width - filled)
    end = "\n" if done >= total else ""
    sys.stdout.write(f"\r  {label:<12} {bar} {int(done):>4}/{int(total)} s {extra}" + " " * 4 + end)
    sys.stdout.flush()
