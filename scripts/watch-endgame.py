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

# Windows pops a console window for every console program a subprocess starts, even
# when the parent is pythonw with no window of its own. This watcher shells out to
# tasklist on every poll, so without this flag it flashes a cmd prompt at the user
# once or twice a minute, forever. CREATE_NO_WINDOW suppresses it.
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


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
            db = json.load(f)
            # Ignored campaigns count as "already handled" - a game that was already
            # past the end date when this first ran must not be swept onto the board.
            return ({r.get("campaign", "") for r in db.get("runs", [])}
                    | set(db.get("ignored", []))) - {""}
    except (json.JSONDecodeError, OSError):
        return set()


def stamp() -> str:
    return datetime.datetime.now().strftime("%H:%M:%S")


# A new game is a save from an era far earlier than the run we last recorded. 100 years
# is the discriminator: autosave rotation spans a decade or so of the SAME run, while a
# fresh game starts ~380 years before an 1821 finish. Anything in between does not occur.
NEW_GAME_GAP_YEARS = 100


def store_state() -> tuple[bool, int]:
    """(armed, year of the last recorded run)."""
    if not os.path.exists(STORE):
        return True, 0
    try:
        with open(STORE, encoding="utf-8") as f:
            db = json.load(f)
        runs = db.get("runs", [])
        last = int(runs[-1]["date"].split(".")[0]) if runs else 0
        return bool(db.get("armed", True)), last
    except (json.JSONDecodeError, OSError, ValueError, KeyError):
        return True, 0


def rearm_if_new_game(end: tuple[int, int, int]) -> None:
    """Re-arm once a genuinely new game appears.

    Needed because campaign_id is NOT stable: EU4 issues a new one when a save is
    reloaded, so it cannot be trusted to tell "the run I already recorded" from "a new
    run". Recording disarms; only a save from a much earlier era re-arms."""
    armed, last_year = store_state()
    if armed or not last_year:
        return
    for path in glob.glob(os.path.join(SAVE_DIR, "*.eu4")):
        try:
            date, _ = header(path)
        except (OSError, SystemExit):
            continue
        y = as_tuple(date)[0]
        if y and y <= last_year - NEW_GAME_GAP_YEARS:
            print(f"[{stamp()}] new game detected ({os.path.basename(path)} at {date}, "
                  f"last recorded run ended {last_year}) - re-arming.")
            subprocess.run([sys.executable, os.path.join(HERE, "leaderboard.py"), "rearm"],
                           capture_output=True, text=True, creationflags=NO_WINDOW)
            return


def sweep(end: tuple[int, int, int], verbose: bool) -> int:
    """Record one save per campaign: the EARLIEST one at or after the end date.

    Not the newest. The point is a snapshot OF the end date, and the save folder
    usually holds several rotated autosaves - taking the newest would record whatever
    the game had drifted to by the time this happened to look, which for a session
    already running past 1821 could be decades of extra play."""
    rearm_if_new_game(end)
    done = recorded_campaigns()
    eligible: dict[str, tuple[tuple[int, int, int], str, str]] = {}
    for path in glob.glob(os.path.join(SAVE_DIR, "*.eu4")):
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
        key = campaign or path                        # no campaign id -> treat per file
        cand = (as_tuple(date), path, date)
        if key not in eligible or cand[0] < eligible[key][0]:
            eligible[key] = cand

    hits = 0
    for _, path, date in eligible.values():
        print(f"\n[{stamp()}] END DATE REACHED - {os.path.basename(path)} at {date}")
        r = subprocess.run([sys.executable, os.path.join(HERE, "leaderboard.py"),
                            "record", path], capture_output=True, text=True,
                           creationflags=NO_WINDOW)
        sys.stdout.write(r.stdout)
        if r.returncode != 0:
            sys.stderr.write(r.stderr)
        else:
            hits += 1
            sub = subprocess.run([sys.executable, os.path.join(HERE, "leaderboard.py"),
                                  "show", "-n", "10"], capture_output=True, text=True,
                                 creationflags=NO_WINDOW)
            sys.stdout.write(sub.stdout)
    return hits


def game_running() -> bool:
    """Is EU4 up? Uses tasklist so there is no third-party dependency to install -
    this runs unattended at logon and must not break because a package is missing."""
    try:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq eu4.exe", "/NH"],
                             capture_output=True, text=True, timeout=15,
                             creationflags=NO_WINDOW)
        return "eu4.exe" in out.stdout.lower()
    except (OSError, subprocess.SubprocessError):
        return True          # can't tell -> assume yes, so we never stop recording


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--end", default="1821.1.3",
                    help="game date that counts as the end (default 1821.1.3, EU4's own)")
    ap.add_argument("--every", type=int, default=30,
                    help="seconds between polls WHILE the game is running (default 30)")
    ap.add_argument("--idle-every", type=int, default=60,
                    help="seconds between checks for the game starting (default 60)")
    ap.add_argument("--once", action="store_true", help="check once and exit")
    ap.add_argument("--always", action="store_true",
                    help="poll even when EU4 is not running (default: idle until it starts)")
    ap.add_argument("--log", help="append output to this file (for unattended runs)")
    ap.add_argument("-v", "--verbose", action="store_true", help="say what is being skipped")
    args = ap.parse_args()

    if args.log:
        os.makedirs(os.path.dirname(os.path.abspath(args.log)) or ".", exist_ok=True)
        f = open(args.log, "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stderr = f
        print(f"\n=== watcher started {datetime.datetime.now():%Y-%m-%d %H:%M:%S} ===")

    end = as_tuple(args.end)
    if not os.path.isdir(SAVE_DIR):
        sys.exit(f"save folder not found: {SAVE_DIR}")

    if args.once:
        n = sweep(end, args.verbose)
        print(f"[{stamp()}] {n} run(s) recorded." if n else
              f"[{stamp()}] nothing to record (no save at or past {args.end}).")
        return

    print(f"watching {SAVE_DIR}")
    print(f"  end date {args.end}, one record per campaign, "
          + ("polling always." if args.always else "active only while EU4 is running."))
    try:
        # One sweep up front, so a run that finished while this was not running is
        # still picked up rather than waiting for the next game.
        sweep(end, args.verbose)
        was_running = False
        while True:
            if args.always:
                sweep(end, args.verbose)
                time.sleep(args.every)
                continue
            running = game_running()
            if running:
                if not was_running:
                    print(f"[{stamp()}] EU4 started - watching for the end date.")
                sweep(end, args.verbose)
                time.sleep(args.every)
            else:
                if was_running:
                    # Final sweep on exit: the last autosave may land as EU4 closes,
                    # and once it is gone nothing would look at the save folder again.
                    print(f"[{stamp()}] EU4 closed - final check.")
                    sweep(end, args.verbose)
                time.sleep(args.idle_every)
            was_running = running
    except KeyboardInterrupt:
        print(f"\n[{stamp()}] stopped.")


if __name__ == "__main__":
    main()
