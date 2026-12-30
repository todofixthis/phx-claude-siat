import random
import subprocess
import sys

import emoji
import regex

# Asks for the emoji form of a character that can also be plain text. Some tools omit it
_VARIATION_SELECTOR = "\ufe0f"

_EMOJI_RE = regex.compile(rf"\p{{Emoji_Presentation}}|\p{{Emoji}}{_VARIATION_SELECTOR}")


def main() -> None:
    try:
        result = subprocess.run(
            ["git", "log", "--oneline", "-25"],
            capture_output=True,
            # A non-zero exit is handled below, so don't raise on it
            check=False,
            text=True,
        )
    except OSError as exc:
        print(f"Failed to run git: {exc}", file=sys.stderr)
        sys.exit(1)

    no_commits = result.returncode != 0 and "does not have any commits" in result.stderr
    if result.returncode != 0 and not no_commits:
        print(f"git log failed: {result.stderr.strip()}", file=sys.stderr)
        sys.exit(1)

    pool = [
        char
        for char, data in emoji.EMOJI_DATA.items()
        if data["status"] == emoji.STATUS["fully_qualified"]
    ]
    full_spellings = {char.replace(_VARIATION_SELECTOR, ""): char for char in pool}

    used = []
    # Match whole grapheme clusters: an emoji can span several code points (joined emoji,
    # flags, keycaps, skin tones), and in pieces it would never equal a pick
    for cluster in regex.findall(r"\X", result.stdout):
        full = full_spellings.get(cluster.replace(_VARIATION_SELECTOR, ""))
        if full:
            used.append(full)
        elif _EMOJI_RE.search(cluster):
            # Not in the pool, but still used. A skin tone on its own forms a cluster with
            # the space before it, hence the strip
            used.append(cluster.strip())
    # Preserve first-appearance order so output is deterministic
    off_limits = list(dict.fromkeys(used))

    pick = None
    for _ in range(3):
        pick = random.choice(pool)
        if pick not in off_limits:
            break

    line = f"seed: {pick}"
    if off_limits:
        line += f"  off-limits: {' '.join(off_limits)}"
    print(line)
