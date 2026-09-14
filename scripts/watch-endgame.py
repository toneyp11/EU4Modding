#!/usr/bin/env python3
"""Watch the EU4 save folder and record a run the moment it reaches the end date.

    python scripts/watch-endgame.py            # poll forever, record at 1821.1.3
    python scripts/watch-endgame.py --once     # check once and exit
    python scripts/watch-endgame.py --end 1900.1.1 --every 60

WHY A WATCHER AND NOT A HOOK IN THE MOD
---------------------------------------
EU4 cannot launch anything. A mod has no file I/O and no way to shell out, so nothing
inside the game can trigger a script. The save file is the artifact we actually need,
so this polls for it directly rather than going via a log marker - which means it also
works without restarting the game, and catches runs that ended while it was not running.

ONE RECORD PER GAME
-------------------
Every autosave after the end date is still the same finished game, so date alone would
re-record the same run over and over. Each save carries `campaign_id`, a per-game uuid
that survives reloads and autosave rotation; a campaign already on the leaderboard is
skipped. That is enforced in leaderboard.py too, so a manual `record` cannot double up
either.
"""
from __future__ import annotations
import argparse, datetime, glob, json, os, re, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
STORE = os.path.join(ROOT, "leaderboard.json")
SAVE_DIR = (r"C:/Users/isaac/OneDrive/Documents/Paradox Interactive"
            r"/Europa Universalis IV/save games")
sys.path.insert(0, HERE)
from leaderboard import header  # noqa: E402  (same folder, shared save parsing)


def as_tuple(d: str) -> tuple[int, int, int]:
    parts = (d.split(".") + ["1", "1"])[:3]
    try:
        return tuple(int(p) for p in parts)          # type: ignore[return-value]
    except ValueError:
        return (0, 0, 0)


def recorded_campaigns() -> set[str]:
    if not os.path.exists(STORE):
        return set()
    try:
        with open(STORE, encoding="utf-8") as f:
            return {r.get("campaign", "") for r in json.load(f).get("runs", [])} - {""}
    except (json.JSONDecodeError, OSError):
        return set()


def stamp() -> str:
    return datetime.datetime.now().strftime("%H:%M:%S")


def sweep(end: tuple[int, int, int], verbose: bool) -> int:
    """Record any save at/after the end date whose campaign is not yet on the board."""
    done = recorded_campaigns()
    hits = 0
    for path in sorted(glob.glob(os.path.join(SAVE_DIR, "*.eu4")),
                       key=os.path.getmtime, reverse=True):
        try:
            date, campaign = header(path)
        except (OSError, SystemExit):
            continue                                  # mid-write; try again next poll
        if not date or as_tuple(date) < end:
            continue
        if campaign and campaign in done:
            if verbose:
                print(f"  [{stamp()}] {os.path.basename(path)} {date} - campaign already recorded")
            continue
        print(f"\n[{stamp()}] END DATE REACHED - {os.path.basename(path)} at {date}")
        r = subprocess.run([sys.executable, os.path.join(HERE, "leaderboard.py"),
                            "record", path], capture_output=True, text=True)
        sys.stdout.write(r.stdout)
        if r.returncode != 0:
            sys.stderr.write(r.stderr)
        else:
            hits += 1
            done = recorded_campaigns()
            sub = subprocess.run([sys.executable, os.path.join(HERE, "leaderboard.py"),
                                  "show", "-n", "10"], capture_output=True, text=True)
            sys.stdout.write(sub.stdout)
    return hits


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--end", default="1821.1.3",
                    help="game date that counts as the end (default 1821.1.3, EU4's own)")
    ap.add_argument("--every", type=int, default=30, help="seconds between polls (default 30)")
    ap.add_argument("--once", action="store_true", help="check once and exit")
    ap.add_argument("-v", "--verbose", action="store_true", help="say what is being skipped")
    args = ap.parse_args()

    end = as_tuple(args.end)
    if not os.path.isdir(SAVE_DIR):
        sys.exit(f"save folder not found: {SAVE_DIR}")

    if args.once:
        n = sweep(end, args.verbose)
        print(f"[{stamp()}] {n} run(s) recorded." if n else
              f"[{stamp()}] nothing to record (no save at or past {args.end}).")
        return

    print(f"watching {SAVE_DIR}")
    print(f"  end date {args.end}, polling every {args.every}s, one record per campaign.")
    print("  Ctrl+C to stop.\n")
    try:
        while True:
            sweep(end, args.verbose)
            time.sleep(args.every)
    except KeyboardInterrupt:
        print(f"\n[{stamp()}] stopped.")


if __name__ == "__main__":
    main()
