import random
import subprocess
import sys

import emoji
import regex

_EMOJI_RE = regex.compile(r"\p{Emoji_Presentation}|\p{Emoji}\uFE0F")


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

    # Match whole grapheme clusters: an emoji can span several code points (joined emoji,
    # flags, keycaps, skin tones), and in pieces it would never equal a pick
    clusters = regex.findall(r"\X", result.stdout)
    # Preserve first-appearance order so output is deterministic, and strip the space that
    # a skin tone on its own forms a cluster with
    off_limits = list(dict.fromkeys(c.strip() for c in clusters if _EMOJI_RE.search(c)))
    # Other statuses are bare or partial spellings, which the off-limits list can miss
    pool = [
        char
        for char, data in emoji.EMOJI_DATA.items()
        if data["status"] == emoji.STATUS["fully_qualified"]
    ]

    pick = None
    for _ in range(3):
        pick = random.choice(pool)
        if pick not in off_limits:
            break

    line = f"seed: {pick}"
    if off_limits:
        line += f"  off-limits: {' '.join(off_limits)}"
    print(line)
