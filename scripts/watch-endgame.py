#!/usr/bin/env python3
"""Watch the EU4 save folder and record each run when it reaches ITS end date.

    python scripts/watch-endgame.py            # poll forever
    python scripts/watch-endgame.py --once     # check once and exit
    python scripts/watch-endgame.py --end 2000.1.1   # override every profile's end date

WHY A WATCHER AND NOT A HOOK IN THE MOD
---------------------------------------
EU4 cannot launch anything. A mod has no file I/O and no way to shell out, so nothing
inside the game can trigger a script. The save file is the artifact we need, so this
polls for it directly rather than going via a log marker - which means it needs no mod
change, survives a restart, and catches runs that ended while it was not running.

ONE BOARD PER MOD SETUP
-----------------------
Every save names the mods that produced it, so each run is filed under that setup and
checked against THAT profile's end date. A total conversion running to 2000 and a
vanilla game ending in 1821 are watched at the same time without interfering.

ONE RECORD PER RUN
------------------
campaign_id groups the rotated autosaves of one sitting, but it does NOT survive a
reload - EU4 issues a fresh one. So recording also disarms a profile, and only a save
from an era far earlier than the last recorded run re-arms it.
"""
from __future__ import annotations
import argparse, datetime, glob, os, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
SAVE_DIR = (r"C:/Users/isaac/OneDrive/Documents/Paradox Interactive"
            r"/Europa Universalis IV/save games")
sys.path.insert(0, HERE)
from leaderboard import header, load_profile, profile_for, as_tuple  # noqa: E402

# Windows pops a console window for every console program a subprocess starts, even
# when the parent is pythonw with no window of its own. This shells out to tasklist on
# every poll, so without this flag it flashes a cmd prompt once or twice a minute,
# forever. CREATE_NO_WINDOW suppresses it.
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

# A new game is a save from an era far earlier than the run we last recorded. 100 years
# is the discriminator: autosave rotation spans a decade or so of the SAME run, while a
# fresh game starts centuries before its end date. Nothing falls in between.
NEW_GAME_GAP_YEARS = 100


def stamp() -> str:
    return datetime.datetime.now().strftime("%H:%M:%S")


def lb(*argv: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, os.path.join(HERE, "leaderboard.py"), *argv],
                          capture_output=True, text=True, creationflags=NO_WINDOW)


def scan() -> list[tuple[str, str, str, str, dict]]:
    """[(path, date, campaign, slug, profile), ...] for every readable save."""
    out = []
    for path in glob.glob(os.path.join(SAVE_DIR, "*.eu4")):
        try:
            date, campaign, _mods = header(path)
            # The end date is READ FROM THE MODS: vanilla keeps it in
            # common/defines.lua and a mod overrides it in common/defines/*.lua. So a
            # board for a timeline mod is right the first time without being told -
            # Voltaire's Nightmare declares 1871.5.11, Extended Timeline 9999.12.31.
            slug, mods, end, src = profile_for(path)
        except (OSError, SystemExit, ValueError):
            continue                                   # mid-write; try again next poll
        if not date:
            continue
        out.append((path, date, campaign, slug, load_profile(slug, mods, end, src)))
    return out


def sweep(override_end: str | None, verbose: bool) -> int:
    saves = scan()

    # Re-arm any profile that has clearly started a new game.
    for slug in {s[3] for s in saves}:
        db = next(s[4] for s in saves if s[3] == slug)
        if db["armed"] or not db["runs"]:
            continue
        last_year = as_tuple(db["runs"][-1]["date"])[0]
        for path, date, _c, sl, _db in saves:
            if sl != slug:
                continue
            if as_tuple(date)[0] and as_tuple(date)[0] <= last_year - NEW_GAME_GAP_YEARS:
                print(f"[{stamp()}] [{slug}] new game detected ({os.path.basename(path)} "
                      f"at {date}, last run ended {last_year}) - re-arming.")
                lb("--profile", slug, "rearm")
                break

    # Pick, per profile, the EARLIEST save at or after that profile's end date. Not the
    # newest: the point is a snapshot OF the end date, and the folder holds several
    # rotated autosaves, so the newest could be decades of extra play.
    best: dict[str, tuple[tuple[int, int, int], str, str]] = {}
    for path, date, campaign, slug, db in scan():
        end = as_tuple(override_end or db["end_date"])
        if as_tuple(date) < end:
            continue
        if not db["armed"]:
            if verbose:
                print(f"  [{stamp()}] [{slug}] {os.path.basename(path)} {date} - disarmed")
            continue
        seen = {r.get("campaign") for r in db["runs"]} | set(db["ignored"])
        if campaign and campaign in seen:
            if verbose:
                print(f"  [{stamp()}] [{slug}] {os.path.basename(path)} {date} - already handled")
            continue
        cand = (as_tuple(date), path, date)
        if slug not in best or cand[0] < best[slug][0]:
            best[slug] = cand

    hits = 0
    for slug, (_t, path, date) in best.items():
        print(f"\n[{stamp()}] [{slug}] END DATE REACHED - {os.path.basename(path)} at {date}")
        r = lb("record", path)
        sys.stdout.write(r.stdout)
        if r.returncode != 0:
            sys.stderr.write(r.stderr)
        else:
            hits += 1
            sys.stdout.write(lb("--profile", slug, "show", "-n", "10").stdout)
            # Refresh the page so it is current the next time it is opened. The data is
            # baked into the HTML (a file:// page cannot read a sibling .json), so it
            # has to be rewritten rather than just re-read.
            lb("html", "--quiet")
    return hits


def game_running() -> bool:
    """Is EU4 up? Uses tasklist so there is no third-party dependency to install - this
    runs unattended at logon and must not break because a package is missing."""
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
    ap.add_argument("--end", help="override every profile's end date (default: each profile's own)")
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

    if not os.path.isdir(SAVE_DIR):
        sys.exit(f"save folder not found: {SAVE_DIR}")

    if args.once:
        n = sweep(args.end, args.verbose)
        print(f"[{stamp()}] {n} run(s) recorded." if n else
              f"[{stamp()}] nothing to record.")
        return

    print(f"watching {SAVE_DIR}")
    print("  one board per mod setup, each with its own end date"
          + (f" (overridden to {args.end})" if args.end else "")
          + ("; polling always." if args.always else "; active only while EU4 is running."))
    try:
        # One sweep up front, so a run that finished while this was down is still caught.
        sweep(args.end, args.verbose)
        was_running = False
        while True:
            if args.always:
                sweep(args.end, args.verbose)
                time.sleep(args.every)
                continue
            running = game_running()
            if running:
                if not was_running:
                    print(f"[{stamp()}] EU4 started - watching for the end date.")
                sweep(args.end, args.verbose)
                time.sleep(args.every)
            else:
                if was_running:
                    # Final sweep on exit: the last autosave can land as EU4 closes, and
                    # once it is gone nothing would look at the save folder again.
                    print(f"[{stamp()}] EU4 closed - final check.")
                    sweep(args.end, args.verbose)
                time.sleep(args.idle_every)
            was_running = running
    except KeyboardInterrupt:
        print(f"\n[{stamp()}] stopped.")


if __name__ == "__main__":
    main()
