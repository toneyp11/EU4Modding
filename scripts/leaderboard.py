#!/usr/bin/env python3
"""All-time nation leaderboard across many AutomationTools runs.

WHY THIS IS A SCRIPT AND NOT PART OF THE MOD
--------------------------------------------
EU4 mods cannot write files - there is no file I/O in the scripting language - and
`log` must never contain a scope command (`.GetName` / `.GetValue`), which is a
stack-overflow crash in this engine. So the mod can neither emit the data nor store
it. Reading the save from outside is the only mechanism that persists across runs.

USAGE
    python scripts/leaderboard.py record [SAVE]   # snapshot a finished run
    python scripts/leaderboard.py show [-n 25]    # print the all-time table
    python scripts/leaderboard.py runs            # list recorded runs
    python scripts/leaderboard.py undo            # drop the most recent run

SAVE defaults to the newest .eu4 in the EU4 save folder.

SCORING
    A nation's score is the SUM of its development over every recorded run, which is
    what "most successful across many runs" means here: surviving often with a large
    realm beats one lucky game. `raw_development` is the metric - the plain sum of
    base tax/production/manpower, the same number the mod's own tools rank on.
    Autonomy-adjusted `development` is recorded too but not scored, because a large
    colonial realm reads as much smaller under it.

    COLONIAL nations are folded into their master's score - they are an extension of
    it, not nations in their own right. Vassals, marches and personal unions are NOT:
    those are real nations and keep their own entry. A colonial nation that won its
    independence also keeps its own entry, even though it still carries a
    colonial_parent field pointing at the master it broke away from.
"""
from __future__ import annotations
import io, json, os, re, sys, glob, argparse, datetime, zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STORE = os.path.join(ROOT, "leaderboard.json")
SAVE_DIR = (r"C:/Users/isaac/OneDrive/Documents/Paradox Interactive"
            r"/Europa Universalis IV/save games")
# Colonial nations get an arbitrary tag from a recycled pool (C01, C02, ...), so the
# same tag is a different nation in a different run. Key those by NAME instead.
DYNAMIC_TAG = re.compile(r"^[CDKE]\d{2}$")


def newest_save() -> str:
    files = glob.glob(os.path.join(SAVE_DIR, "*.eu4"))
    if not files:
        sys.exit(f"no .eu4 saves found in {SAVE_DIR}")
    return max(files, key=os.path.getmtime)


def read_save(path: str) -> str:
    if zipfile.is_zipfile(path):                      # ironman / compressed
        with zipfile.ZipFile(path) as z:
            name = next((n for n in z.namelist() if n.endswith("gamestate")), None)
            if not name:
                sys.exit(f"{os.path.basename(path)} is compressed and has no gamestate member")
            return z.read(name).decode("latin-1", "ignore")
    return io.open(path, encoding="latin-1", errors="ignore").read()


def header(path: str) -> tuple[str, str]:
    """(date, campaign_id) read from the save header.

    campaign_id groups the rotated autosaves of one sitting, which is what stops every
    autosave after 1821 looking like another finished game. It does NOT survive a
    reload, though - EU4 issues a fresh one, observed directly when a crash-and-reload
    turned campaign 31af1474 into b7c5c58f mid-run - so it cannot be the only guard.
    The armed latch in leaderboard.py is what actually enforces one record per run."""
    s = read_save(path)[:8000]
    d = re.search(r"^date=([0-9.]+)", s, re.M)
    c = re.search(r'^campaign_id="([^"]*)"', s, re.M)
    return (d.group(1) if d else ""), (c.group(1) if c else "")


def parse(path: str) -> tuple[str, str, list[dict]]:
    """Return (game date, campaign id, [nation, ...]) for every nation still holding land."""
    s = read_save(path)
    m = re.search(r"^date=([0-9.]+)", s, re.M)
    if not m:
        sys.exit(f"{os.path.basename(path)} does not look like an EU4 save (no date=)")
    date = m.group(1)
    cm = re.search(r'^campaign_id="([^"]*)"', s, re.M)
    campaign = cm.group(1) if cm else ""

    cs = s.find("\ncountries={")
    # active_advisors also contains TAG={ blocks at the same depth; stopping here
    # keeps them out (they otherwise show up as phantom duplicate countries).
    ce = s.find("\nactive_advisors=")
    if ce == -1:
        ce = len(s)
    body = s[cs:ce]

    heads = [(x.group(1), x.start(), x.end())
             for x in re.finditer(r"\n\t([A-Z0-9-]{3})=\{", body)]
    out = []
    for i, (tag, _, e) in enumerate(heads):
        g = body[e: heads[i + 1][1] if i + 1 < len(heads) else len(body)]
        owned = re.search(r"owned_provinces=\{([^}]*)\}", g)
        ids = owned.group(1).split() if owned and owned.group(1).split() else []
        if not ids:
            continue                                   # dead tag
        def num(field):
            mm = re.search(rf"^\t\t{field}=([\d.]+)", g, re.M)
            return float(mm.group(1)) if mm else 0.0
        nm = re.search(r'^\t\tname="([^"]*)"', g, re.M)
        def tagfield(field):
            mm = re.search(rf'^\t\t{field}="?([A-Z0-9-]{{3}})"?', g, re.M)
            return mm.group(1) if mm else ""
        out.append(dict(tag=tag,
                        name=nm.group(1) if nm else "",
                        raw=num("raw_development"),
                        dev=num("development"),
                        provinces=len(ids),
                        # A colonial nation usually has BOTH. overlord is the live
                        # relationship; colonial_parent outlives it (that is the
                        # dangling reference that crashed the 1879 game).
                        overlord=tagfield("overlord"),
                        parent=tagfield("colonial_parent")))
    return date, campaign, out


def key_of(n: dict) -> str:
    """Stable identity across runs. Dynamic colonial tags are recycled, so a C-tag
    means nothing between games - fall back to the nation's name for those."""
    if DYNAMIC_TAG.match(n["tag"]) and n["name"]:
        return n["name"]
    return n["tag"]


def load() -> dict:
    if not os.path.exists(STORE):
        return {"runs": [], "ignored": []}
    with open(STORE, encoding="utf-8") as f:
        db = json.load(f)
    db.setdefault("runs", [])
    db.setdefault("ignored", [])          # campaigns deliberately kept off the board
    db.setdefault("armed", True)          # False once a run is recorded, until a new game
    return db


def save(db: dict) -> None:
    with open(STORE, "w", encoding="utf-8") as f:
        json.dump(db, f, indent=1, ensure_ascii=False)


def cmd_record(args) -> None:
    path = args.save or newest_save()
    date, campaign, nations = parse(path)
    if not nations:
        sys.exit("no surviving nations found - is this a valid save?")

    year = int(date.split(".")[0])
    if year < args.min_year and not args.force:
        sys.exit(f"save is {date}, before the {args.min_year} cutoff. "
                 f"Use --force to record it anyway, or --min-year to change the cutoff.")

    db = load()
    run_id = f"{date}#{os.path.basename(path)}"
    if campaign and campaign in db["ignored"] and not args.force:
        sys.exit(f"campaign {campaign[:8]} is on the ignore list - not recording.")
    # THE ARMED LATCH. campaign_id is NOT stable for a run: EU4 issues a new one when a
    # save is reloaded, so a crash-and-reload past the end date would otherwise look
    # like a second finished game and record the same run twice. Observed directly -
    # 1720 and 1725 shared campaign 31af1474, the 1730 save after a reload had
    # b7c5c58f. So recording also disarms, and only a genuinely NEW game re-arms
    # (see rearm, which the watcher calls when it sees a save from a much earlier era).
    if not db.get("armed", True) and not args.force:
        last = db["runs"][-1]["date"] if db["runs"] else "?"
        sys.exit(f"already recorded a run ending {last}, and no new game has started since. "
                 f"Use --force to record anyway.")
    # Dedupe on CAMPAIGN, not on date+filename: every autosave after the end date
    # belongs to the same finished game and must not each count as a separate run.
    if campaign and any(r.get("campaign") == campaign for r in db["runs"]) and not args.force:
        prior = next(r for r in db["runs"] if r.get("campaign") == campaign)
        sys.exit(f"this campaign is already on the leaderboard (recorded at {prior['date']}). "
                 f"Use --force to record it again.")
    if any(r["run_id"] == run_id for r in db["runs"]) and not args.force:
        sys.exit(f"already recorded: {run_id}  (use --force to record again)")

    db["runs"].append({
        "run_id": run_id,
        "campaign": campaign,
        "date": date,
        "source": os.path.basename(path),
        "recorded": datetime.datetime.now().isoformat(timespec="seconds"),
        "label": args.label or "",
        "nations": nations,
    })
    db["armed"] = False
    save(db)
    nations.sort(key=lambda n: -n["raw"])
    print(f"recorded run {len(db['runs'])}: {date} from {os.path.basename(path)}"
          + (f'  [{args.label}]' if args.label else ""))
    print(f"  {len(nations)} surviving nations, total development "
          f"{sum(n['raw'] for n in nations):,.0f}")
    print("  top 5 this run: " + ", ".join(f"{n['tag']} {n['raw']:.0f}" for n in nations[:5]))


def cmd_show(args) -> None:
    db = load()
    runs = db["runs"]
    if not runs:
        sys.exit("no runs recorded yet - run:  python scripts/leaderboard.py record")

    agg: dict[str, dict] = {}
    for r in runs:
        # Credit COLONIAL nations' development to their master. A colonial nation
        # holding half a continent is its master's achievement and has no independent
        # existence, so the board ranks the colonial empire as one thing. Other
        # subjects - vassals, marches, personal unions - are real nations with their
        # own history and keep their own entry.
        by_tag = {n["tag"]: n for n in r["nations"]}

        def sovereign(n: dict) -> dict:
            seen, cur = set(), n
            while True:
                # COLONIAL subjects only. Two conditions, and both matter:
                #   colonial_parent  -> it is a colonial nation, not a vassal, march or
                #                       personal union. Those stay their own entry.
                #   overlord         -> it is STILL a subject. A colonial nation that won
                #                       its independence keeps colonial_parent forever
                #                       (that field outlives the relationship - it is the
                #                       same stale pointer that crashed the 1879 game), so
                #                       without this check a free nation would still be
                #                       credited to a master it broke away from.
                if not (cur.get("parent") and cur.get("overlord")):
                    return cur
                up = cur["overlord"]
                # Stop also at a master that did not survive, and at a cycle - overlord
                # graphs in these churned saves really do form both.
                if up not in by_tag or up in seen:
                    return cur
                seen.add(cur["tag"])
                cur = by_tag[up]

        for n in r["nations"]:
            owner = sovereign(n)
            is_subject = owner is not n
            k = key_of(owner)
            a = agg.setdefault(k, dict(key=k, tag=owner["tag"], name=owner["name"],
                                       total=0.0, best=0.0, runs=0, provinces=0,
                                       subject_dev=0.0, per_run={}))
            a["total"] += n["raw"]
            a["provinces"] += n["provinces"]
            if is_subject:
                a["subject_dev"] += n["raw"]
            if owner["name"]:
                a["name"] = owner["name"]
            # "best" must be the EMPIRE's total for that run, not one member of it
            a["per_run"][r["run_id"]] = a["per_run"].get(r["run_id"], 0.0) + n["raw"]

    for a in agg.values():
        a["runs"] = len(a["per_run"])
        a["best"] = max(a["per_run"].values())
        del a["per_run"]

    rows = sorted(agg.values(), key=lambda a: -a["total"])[:args.n]
    print(f"\nALL-TIME LEADERBOARD   ({len(runs)} run{'s' if len(runs) != 1 else ''} recorded, "
          f"{len(agg)} nations seen)")
    print("score = total development summed across every run the nation survived\n")
    print("COLONIAL nations are credited to their overlord; vassals and unions stand alone\n")
    print(f"  {'#':>3}  {'nation':<24} {'score':>10} {'runs':>5} {'best':>8} {'avg':>8} {'subj':>6}")
    print("  " + "-" * 73)
    for i, a in enumerate(rows, 1):
        label = f"{a['tag']}" + (f" {a['name'][:18]}" if a["name"] and a["name"] != a["tag"] else "")
        share = f"{100*a['subject_dev']/a['total']:.0f}%" if a["total"] else "-"
        print(f"  {i:>3}  {label:<24} {a['total']:>10,.0f} {a['runs']:>5} "
              f"{a['best']:>8,.0f} {a['total']/a['runs']:>8,.0f} {share:>6}")
    if len(runs) == 1:
        print("\n  (one run recorded - score and best are the same until you add more)")


def cmd_runs(args) -> None:
    db = load()
    if not db["runs"]:
        sys.exit("no runs recorded yet")
    print(f"\n{len(db['runs'])} recorded run(s):\n")
    for i, r in enumerate(db["runs"], 1):
        top = max(r["nations"], key=lambda n: n["raw"])
        print(f"  {i:>3}. {r['date']:<12} {len(r['nations']):>3} nations  "
              f"winner {top['tag']} ({top['raw']:,.0f})  "
              f"{r['source']}" + (f"  [{r['label']}]" if r.get("label") else ""))


def cmd_ignore(args) -> None:
    """Keep a campaign off the board permanently.

    Needed because the watcher records any campaign it finds past the end date, and a
    game that is ALREADY past it when the watcher first starts would be swept up -
    recorded at whatever date it had drifted to, which is not a snapshot of the end
    date at all. Ignoring it means only genuinely future runs count."""
    path = args.save or newest_save()
    date, campaign = header(path)
    if not campaign:
        sys.exit(f"{os.path.basename(path)} has no campaign_id - nothing to ignore")
    db = load()
    before = len(db["runs"])
    db["runs"] = [r for r in db["runs"] if r.get("campaign") != campaign]
    if campaign not in db["ignored"]:
        db["ignored"].append(campaign)
    save(db)
    print(f"ignoring campaign {campaign} (from {os.path.basename(path)} at {date})")
    if before != len(db["runs"]):
        print(f"  also removed {before - len(db['runs'])} already-recorded run(s) for it")


def cmd_rearm(args) -> None:
    """Allow the next finished run to be recorded again.

    Called by the watcher when it sees a save from an era far earlier than the last
    recorded run - i.e. a genuinely new game rather than another rotated autosave of
    the one just recorded. Safe to run by hand if a record was undone."""
    db = load()
    if db.get("armed", True):
        print("already armed - the next finished run will be recorded")
        return
    db["armed"] = True
    save(db)
    print("re-armed - the next run to reach the end date will be recorded")


def cmd_undo(args) -> None:
    db = load()
    if not db["runs"]:
        sys.exit("nothing to undo")
    r = db["runs"].pop()
    db["armed"] = True          # undoing a record must make it recordable again
    save(db)
    print(f"removed run {r['run_id']}  ({len(db['runs'])} remaining)")


def main() -> None:
    ap = argparse.ArgumentParser(description="All-time EU4 nation leaderboard.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("record", help="snapshot a finished run into the leaderboard")
    p.add_argument("save", nargs="?", help="save file (default: newest in the EU4 save folder)")
    p.add_argument("--label", help="optional note for this run")
    p.add_argument("--min-year", type=int, default=1821,
                   help="refuse saves earlier than this (default 1821)")
    p.add_argument("--force", action="store_true", help="record anyway (early date, or duplicate)")
    p.set_defaults(func=cmd_record)

    p = sub.add_parser("show", help="print the all-time table")
    p.add_argument("-n", type=int, default=25, help="how many rows (default 25)")
    p.set_defaults(func=cmd_show)

    sub.add_parser("runs", help="list recorded runs").set_defaults(func=cmd_runs)
    sub.add_parser("rearm", help="allow the next finished run to be recorded").set_defaults(func=cmd_rearm)

    p = sub.add_parser("ignore", help="keep a campaign off the board for good")
    p.add_argument("save", nargs="?", help="save identifying the campaign (default: newest)")
    p.set_defaults(func=cmd_ignore)
    sub.add_parser("undo", help="drop the most recently recorded run").set_defaults(func=cmd_undo)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
