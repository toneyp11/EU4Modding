#!/usr/bin/env python3
"""All-time nation leaderboards, one per mod setup.

WHY THIS IS A SCRIPT AND NOT PART OF THE MOD
--------------------------------------------
EU4 mods cannot write files - there is no file I/O in the scripting language - and
`log` must never contain a scope command (`.GetName` / `.GetValue`), which is a
stack-overflow crash in this engine. So the mod can neither emit the data nor store
it. Reading the save from outside is the only mechanism that persists across runs.

PROFILES
    A run is filed under the set of mods that produced it, read from the save itself.
    Vanilla, AutomationTools and a total conversion are different games with different
    maps and nations, so their results are not comparable and never share a board.
    Each profile is its own file under leaderboards/ and carries its own END DATE - a
    conversion that runs to 2000 is recorded at 2000, not at EU4's 1821.

USAGE
    python scripts/leaderboard.py record [SAVE]      # snapshot a finished run
    python scripts/leaderboard.py show [-n 25]       # table for the current profile
    python scripts/leaderboard.py show --all         # every profile
    python scripts/leaderboard.py profiles           # what boards exist
    python scripts/leaderboard.py setend 2000.1.1    # this profile's end date
    python scripts/leaderboard.py runs | undo | rearm | ignore

Profile defaults to the one matching the newest save, so commands usually need no
--profile. SAVE defaults to the newest .eu4 in the EU4 save folder.

SCORING
    A nation's score is the SUM of its development over every recorded run: surviving
    often with a large realm beats one lucky game. `raw_development` is the metric -
    the plain sum of base tax/production/manpower, the same number the mod's own tools
    rank on. Autonomy-adjusted `development` is recorded but not scored, because a
    large colonial realm reads as much smaller under it.

    COLONIAL nations are folded into their master's score - they are an extension of
    it, not nations in their own right. Vassals, marches and personal unions are NOT:
    those are real nations and keep their own entry. A colonial nation that won its
    independence also keeps its own entry, even though it still carries a
    colonial_parent field pointing at the master it broke away from.
"""
from __future__ import annotations
import io, json, os, re, sys, glob, argparse, codecs, datetime, hashlib, zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LB_DIR = os.path.join(ROOT, "leaderboards")
LEGACY_STORE = os.path.join(ROOT, "leaderboard.json")
SAVE_DIR = (r"C:/Users/isaac/OneDrive/Documents/Paradox Interactive"
            r"/Europa Universalis IV/save games")
DEFAULT_END = "1821.1.3"                  # only a fallback; see detect_end_date
GAME_DIR = r"C:/Program Files (x86)/Steam/steamapps/common/Europa Universalis IV"
MOD_DIR = (r"C:/Users/isaac/OneDrive/Documents/Paradox Interactive"
           r"/Europa Universalis IV/mod")
# Colonial nations get an arbitrary tag from a recycled pool (C01, C02, ...), so the
# same tag is a different nation in a different run. Key those by NAME instead.
DYNAMIC_TAG = re.compile(r"^[CDKE]\d{2}$")


def as_tuple(d: str) -> tuple[int, int, int]:
    parts = (d.split(".") + ["1", "1"])[:3]
    try:
        return tuple(int(p) for p in parts)            # type: ignore[return-value]
    except ValueError:
        return (0, 0, 0)


# --------------------------------------------------------------------- save reading
def newest_save() -> str:
    files = glob.glob(os.path.join(SAVE_DIR, "*.eu4"))
    if not files:
        sys.exit(f"no .eu4 saves found in {SAVE_DIR}")
    return max(files, key=os.path.getmtime)


def read_meta(path: str) -> str:
    """Just the header: date, campaign_id, mods_enabled_names.

    A COMPRESSED save (manual saves and ironman) is a zip of `meta`, `gamestate` and
    `ai`, and the header fields live only in `meta` - `gamestate` opens with
    `gameplaysettings=` and has no date at all. Reading gamestate for the header
    silently produced a blank date and an empty mod list, so every manual save looked
    unparseable and was skipped. It is also 44 MB against meta's 1.4 KB, so reading the
    right member is thousands of times cheaper on every poll."""
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            if "meta" in names:
                return z.read("meta").decode("latin-1", "ignore")
            gs = next((n for n in names if n.endswith("gamestate")), None)
            return z.read(gs)[:8000].decode("latin-1", "ignore") if gs else ""
    return io.open(path, encoding="latin-1", errors="ignore").read(8000)


def read_save(path: str) -> str:
    """The full game state, for the country data."""
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            name = next((n for n in z.namelist() if n.endswith("gamestate")), None)
            if not name:
                sys.exit(f"{os.path.basename(path)} is compressed and has no gamestate member")
            return z.read(name).decode("latin-1", "ignore")
    return io.open(path, encoding="latin-1", errors="ignore").read()


# Mods that do not change the GAME, only fix or re-skin it: bug fixes, localisation
# corrections, UI tweaks. They must not change a profile's identity, or enabling a
# one-line loc fix mid-campaign would silently split the board and the run would stop
# counting towards the series it belongs to.
COSMETIC_DEFAULT = {
    "VN Loc Fix (unterminated strings)",
}
COSMETIC_FILE = os.path.join(LB_DIR, "_cosmetic_mods.json")


def cosmetic_mods() -> set[str]:
    """Mod names excluded from profile identity (defaults plus any added locally)."""
    out = set(COSMETIC_DEFAULT)
    if os.path.exists(COSMETIC_FILE):
        try:
            with open(COSMETIC_FILE, encoding="utf-8") as f:
                out |= set(json.load(f))
        except (json.JSONDecodeError, OSError, TypeError):
            pass
    return out


def mods_of(text: str) -> list[str]:
    """Mod display names from a save header, sorted, COSMETIC ONES REMOVED.

    Empty list means vanilla. Anchored to the start of a line on purpose: an unanchored
    name=" also matches the fileNAME= line just above it, which would put the .mod path
    into the profile."""
    m = re.search(r"mods_enabled_names=\{(.*?)\n\}", text, re.S)
    if not m:
        return []
    names = set(re.findall(r'^\s*name="([^"]*)"', m.group(1), re.M))
    return sorted(names - cosmetic_mods())


def mod_entries_of(text: str) -> list[tuple[str, str]]:
    """[(descriptor filename, display name), ...] from a save header, IN LOAD ORDER.

    Order matters here and must not be sorted: when two mods both set END_DATE the
    later one wins, exactly as the game resolves it."""
    m = re.search(r"mods_enabled_names=\{(.*?)\n\}", text, re.S)
    if not m:
        return []
    out = []
    for blk in re.finditer(r"\{(.*?)\}", m.group(1), re.S):
        fn = re.search(r'^\s*filename="([^"]*)"', blk.group(1), re.M)
        nm = re.search(r'^\s*name="([^"]*)"', blk.group(1), re.M)
        if nm:
            out.append((fn.group(1) if fn else "", nm.group(1)))
    return out


def _lua_end_date(texts) -> str | None:
    """Last END_DATE found in a mod's defines files."""
    best = None
    for rel, get in texts:
        r = rel.replace("\\", "/").lower()
        if not r.endswith(".lua"):
            continue
        if "common/defines" not in r:
            continue
        mm = re.search(r'END_DATE\s*=\s*"([0-9.]+)"', get())
        if mm:
            best = mm.group(1)
    return best


_END_CACHE: dict[tuple, tuple[str, str]] = {}


def detect_end_date(entries: list[tuple[str, str]]) -> tuple[str, str]:
    """(end date, where it came from) for a mod set, read from the mods themselves.

    EU4 keeps the end date in defines - vanilla in common/defines.lua, and a mod
    overrides it by dropping a .lua into common/defines/. So the right end date for a
    playset can simply be READ rather than configured by hand, which is what makes a
    board for a timeline mod correct by default. Voltaire's Nightmare declares
    1871.5.11 in common/defines/Staufens_defines.lua; Extended Timeline 9999.12.31.

    Later mods in the save's load order win, matching how the game resolves defines."""
    key = tuple(f for f, _ in entries)
    if key in _END_CACHE:
        return _END_CACHE[key]
    result = (DEFAULT_END, "fallback")
    # vanilla first, so any mod overrides it
    van = os.path.join(GAME_DIR, "common", "defines.lua")
    if os.path.exists(van):
        mm = re.search(r'END_DATE\s*=\s*"([0-9.]+)"',
                       io.open(van, encoding="latin-1", errors="ignore").read())
        if mm:
            result = (mm.group(1), "vanilla defines")
    for fn, name in entries:
        desc = os.path.join(MOD_DIR, os.path.basename(fn)) if fn else ""
        if not fn or not os.path.exists(desc):
            continue
        try:
            t = io.open(desc, encoding="latin-1", errors="ignore").read()
            path = (re.search(r'^path\s*=\s*"([^"]*)"', t, re.M) or [None, None])[1]
            arch = (re.search(r'^archive\s*=\s*"([^"]*)"', t, re.M) or [None, None])[1]
            found = None
            if path and os.path.isdir(path):
                files = glob.glob(os.path.join(path, "common", "defines.lua")) +                         glob.glob(os.path.join(path, "common", "defines", "**", "*.lua"), recursive=True)
                found = _lua_end_date([(f, (lambda f=f: io.open(f, encoding="latin-1", errors="ignore").read()))
                                       for f in files])
            elif arch and os.path.exists(arch) and zipfile.is_zipfile(arch):
                z = zipfile.ZipFile(arch)
                found = _lua_end_date([(n, (lambda n=n: z.read(n).decode("latin-1", "ignore")))
                                       for n in z.namelist()])
            if found:
                result = (found, name)
        except (OSError, zipfile.BadZipFile):
            continue
    _END_CACHE[key] = result
    return result


def profile_for(path: str) -> tuple[str, list[str], str, str]:
    """(slug, mods, end date, end-date source) for a save."""
    s = read_meta(path)
    entries = mod_entries_of(s)
    # mods_of, NOT the names out of `entries`: the profile's identity must have the
    # cosmetic mods stripped, or enabling a loc fix mid-series forks the board. The
    # end date still reads the FULL load order, because a fix mod could legitimately
    # carry a defines override and the game would honour it.
    mods = mods_of(s)
    end, src = detect_end_date(entries)
    return slug_of(mods), mods, end, src


def slug_of(mods: list[str]) -> str:
    if not mods:
        return "vanilla"
    parts = [re.sub(r"[^a-z0-9]+", "-", m.lower()).strip("-") or "mod" for m in mods]
    s = "+".join(parts)
    if len(s) > 60:                                   # keep filenames sane
        s = s[:52].rstrip("-+") + "-" + hashlib.sha1("|".join(mods).encode()).hexdigest()[:6]
    return s


def header(path: str) -> tuple[str, str, list[str]]:
    """(date, campaign_id, mods) from the save header.

    campaign_id groups the rotated autosaves of one sitting. It does NOT survive a
    reload - EU4 issues a fresh one, observed when a crash-and-reload turned campaign
    31af1474 into b7c5c58f mid-run - so it cannot be the only guard against recording a
    run twice. The armed latch below is what actually enforces one record per run."""
    s = read_meta(path)
    d = re.search(r"^date=([0-9.]+)", s, re.M)
    c = re.search(r'^campaign_id="([^"]*)"', s, re.M)
    return (d.group(1) if d else ""), (c.group(1) if c else ""), mods_of(s)


def parse(path: str) -> tuple[str, str, list[str], list[dict]]:
    """(date, campaign, mods, [nation, ...]) for every nation that still owns land."""
    # Header from meta, country data from gamestate. In a compressed save these are
    # different zip members and the header simply is not present in gamestate.
    date, campaign, mods = header(path)
    if not date:
        sys.exit(f"{os.path.basename(path)} does not look like an EU4 save (no date=)")
    s = read_save(path)

    cs = s.find("\ncountries={")
    # active_advisors also holds TAG={ blocks at the same depth; stopping here keeps
    # them out (they otherwise appear as phantom duplicate countries).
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
        def tagfield(field):
            mm = re.search(rf'^\t\t{field}="?([A-Z0-9-]{{3}})"?', g, re.M)
            return mm.group(1) if mm else ""
        nm = re.search(r'^\t\tname="([^"]*)"', g, re.M)
        out.append(dict(tag=tag, name=nm.group(1) if nm else "",
                        raw=num("raw_development"), dev=num("development"),
                        provinces=len(ids),
                        overlord=tagfield("overlord"),
                        parent=tagfield("colonial_parent")))
    return date, campaign, mods, out


# -------------------------------------------------------------------- country names
# A save stores `name=` only for DYNAMIC countries - colonial nations and custom
# nations, whose names are generated at runtime (C03 came out "Marruecos"). An
# ordinary tag has no name in the save at all: it lives in localisation. That is why
# every static tag was recorded blank and the board was a wall of three-letter codes.
#
# Resolving means reading the PLAYSET's localisation, vanilla first and each mod
# after it, because a mod renames vanilla tags freely - Voltaire's Nightmare keeps
# its country names in localisation/replace/VN_countries_l_english.yml, and its FTM,
# VHN and SGC do not exist in the base game at all.
LOC_KEY = re.compile(r'^\s*([A-Z0-9]{3}):\d*\s+"(.*)"', re.M)
_LOC_CACHE: dict[tuple, dict[str, str]] = {}


def _decode(raw: bytes) -> str:
    """Decode a localisation file without mangling accented country names.

    EU4 moved localisation to UTF-8-with-BOM, but older mods still ship Windows-1252
    and both are loaded by the same game. Decoding everything as UTF-8 with
    errors="ignore" turned Voltaire's Nightmare into "S<?>ddeutscher Bund" and
    "Franche-Comt<?>" - silently wrong rather than obviously broken. Strict UTF-8
    first, cp1252 only when that fails, so a correct file is never second-guessed."""
    if raw[:3] == codecs.BOM_UTF8:
        raw = raw[3:]
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1252", "replace")


def _loc_roots(mods: list[str]) -> list[str]:
    """Localisation sources for a playset: the game, then every named mod.

    Matching on DISPLAY NAME because that is all a profile stores. A mod that is no
    longer installed simply contributes nothing, which degrades to bare tags rather
    than to an error."""
    roots = [GAME_DIR]
    want = {m.lower() for m in mods}
    for desc in sorted(glob.glob(os.path.join(MOD_DIR, "*.mod"))):
        try:
            t = io.open(desc, encoding="latin-1", errors="ignore").read()
        except OSError:
            continue
        g = lambda k: (re.search(rf'^{k}\s*=\s*"([^"]*)"', t, re.M) or [None, None])[1]
        nm, path, arch = g("name"), g("path"), g("archive")
        if not nm or nm.lower() not in want:
            continue
        if path and os.path.isdir(path):
            roots.append(path)
        elif arch and os.path.exists(arch):
            roots.append(arch)
    return roots


def _loc_pairs(root: str) -> list[tuple[str, object]]:
    """[(relative path, text getter)] for the english .yml files under a root.

    `replace/` is sorted last: that folder exists specifically to override, and glob
    order is not otherwise guaranteed to put it after the files it replaces."""
    out: list[tuple[str, object]] = []
    if os.path.isdir(root):
        for f in glob.glob(os.path.join(root, "localisation", "**", "*_l_english.yml"),
                           recursive=True):
            out.append((f, (lambda f=f: _decode(open(f, "rb").read()))))
    elif os.path.exists(root) and zipfile.is_zipfile(root):
        try:
            z = zipfile.ZipFile(root)
        except zipfile.BadZipFile:
            return out
        for n in z.namelist():
            if re.search(r"localisation/.*_l_english\.yml$", n.replace("\\", "/"), re.I):
                out.append((n, (lambda n=n: _decode(z.read(n)))))
    return sorted(out, key=lambda x: ("replace" in x[0].replace("\\", "/").lower(), x[0]))


def tag_names(mods: list[str]) -> dict[str, str]:
    """tag -> country name for a playset.

    Files whose name contains "countries" WIN over every other file. Three uppercase
    characters is also the shape of plenty of ordinary loc keys, and some of them
    collide with real tags, so a generic file must never be able to shadow the
    countries file - `AND` is Andorra, not a conjunction."""
    key = tuple(sorted(mods))
    if key in _LOC_CACHE:
        return _LOC_CACHE[key]
    primary: dict[str, str] = {}
    fallback: dict[str, str] = {}
    for root in _loc_roots(mods):
        for rel, get in _loc_pairs(root):
            try:
                text = get()
            except (OSError, KeyError, zipfile.BadZipFile):
                continue
            target = primary if "countries" in os.path.basename(rel).lower() else fallback
            target.update(dict(LOC_KEY.findall(text)))
    out = dict(fallback)
    out.update(primary)
    _LOC_CACHE[key] = out
    return out


def name_nations(nations: list[dict], names: dict[str, str]) -> int:
    """Fill blank names from localisation. Returns how many were filled.

    A name already present came from the SAVE and describes a dynamic nation that
    localisation cannot know about, so it is never overwritten."""
    filled = 0
    for n in nations:
        if not n.get("name"):
            nm = names.get(n["tag"])
            if nm:
                n["name"] = nm
                filled += 1
    return filled


# ------------------------------------------------------------------------ profiles
def profile_path(slug: str) -> str:
    return os.path.join(LB_DIR, f"{slug}.json")


def load_profile(slug: str, mods: list[str] | None = None,
                 end: str | None = None, end_src: str = "") -> dict:
    p = profile_path(slug)
    db = {}
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            db = json.load(f)
    db.setdefault("slug", slug)
    db.setdefault("mods", mods if mods is not None else [])
    # A NEW profile takes the end date read from its own mods. An EXISTING one keeps
    # whatever it has, so a deliberate `setend` is never silently overwritten.
    db.setdefault("end_date", end or DEFAULT_END)
    db.setdefault("end_source", end_src or "fallback")
    db.setdefault("runs", [])
    db.setdefault("ignored", [])
    db.setdefault("armed", True)
    return db


def save_profile(db: dict) -> None:
    os.makedirs(LB_DIR, exist_ok=True)
    with open(profile_path(db["slug"]), "w", encoding="utf-8") as f:
        json.dump(db, f, indent=1, ensure_ascii=False)


def all_profiles() -> list[dict]:
    if not os.path.isdir(LB_DIR):
        return []
    out = []
    for p in sorted(glob.glob(os.path.join(LB_DIR, "*.json"))):
        try:
            out.append(load_profile(os.path.splitext(os.path.basename(p))[0]))
        except (json.JSONDecodeError, OSError):
            pass
    return out


def migrate_legacy() -> None:
    """Fold the old single leaderboard.json into a profile, once."""
    if not os.path.exists(LEGACY_STORE):
        return
    try:
        with open(LEGACY_STORE, encoding="utf-8") as f:
            old = json.load(f)
    except (json.JSONDecodeError, OSError):
        return
    mods = ["Automation Tools"]            # the only setup that file was ever used for
    db = load_profile(slug_of(mods), mods)
    db["runs"] = old.get("runs", []) + db["runs"]
    db["ignored"] = sorted(set(old.get("ignored", [])) | set(db["ignored"]))
    db["armed"] = old.get("armed", True) and db["armed"]
    save_profile(db)
    os.rename(LEGACY_STORE, LEGACY_STORE + ".migrated")
    print(f"migrated leaderboard.json -> leaderboards/{db['slug']}.json")


def resolve(args) -> dict:
    """The profile to act on: --profile if given, else the newest save's mod set."""
    if getattr(args, "profile", None):
        return load_profile(args.profile)
    p = getattr(args, "save", None) or newest_save()
    slug, mods, end, src = profile_for(p)
    return load_profile(slug, mods, end, src)


def key_of(n: dict) -> str:
    if DYNAMIC_TAG.match(n["tag"]) and n["name"]:
        return n["name"]
    return n["tag"]


def aggregate(runs: list[dict]) -> list[dict]:
    agg: dict[str, dict] = {}
    # Keyed by POSITION, not run_id. run_id is "<date>#<filename>", and two runs that
    # both end on 1821.1.3 and are both saved under EU4's default name collide - which
    # really happens, because the default name is derived from the date. The two runs
    # then merged into one bucket: `runs` undercounted and `best` became their SUM
    # rather than the better of the two. Position is unique by construction.
    for idx, r in enumerate(runs):
        # Credit COLONIAL nations' development to their master: a colonial nation
        # holding half a continent is its master's achievement and has no independent
        # existence. Other subjects - vassals, marches, unions - are real nations and
        # keep their own entry.
        by_tag = {n["tag"]: n for n in r["nations"]}

        def sovereign(n: dict) -> dict:
            seen, cur = set(), n
            while True:
                # Both conditions matter. colonial_parent: it is a colonial nation and
                # not some other subject. overlord: it is STILL a subject - that field
                # outlives the relationship, so a colonial nation that won independence
                # would otherwise still be credited to the master it broke away from.
                if not (cur.get("parent") and cur.get("overlord")):
                    return cur
                up = cur["overlord"]
                if up not in by_tag or up in seen:     # dead master, or a cycle
                    return cur
                seen.add(cur["tag"])
                cur = by_tag[up]

        for n in r["nations"]:
            owner = sovereign(n)
            k = key_of(owner)
            a = agg.setdefault(k, dict(key=k, tag=owner["tag"], name=owner["name"],
                                       total=0.0, best=0.0, runs=0, provinces=0,
                                       subject_dev=0.0, per_run={}))
            a["total"] += n["raw"]
            a["provinces"] += n["provinces"]
            if owner is not n:
                a["subject_dev"] += n["raw"]
            if owner["name"]:
                a["name"] = owner["name"]
            # "best" is the EMPIRE's total for that run, not its best single member
            a["per_run"][idx] = a["per_run"].get(idx, 0.0) + n["raw"]
    for a in agg.values():
        a["runs"] = len(a["per_run"])
        a["best"] = max(a["per_run"].values())
        del a["per_run"]
    return sorted(agg.values(), key=lambda a: -a["total"])


# ------------------------------------------------------------------------ commands
def cmd_record(args) -> None:
    path = args.save or newest_save()
    date, campaign, mods, nations = parse(path)
    if not nations:
        sys.exit("no surviving nations found - is this a valid save?")
    slug, _m, end, src = profile_for(path)
    db = load_profile(args.profile or slug, mods, end, src)
    # The save names only dynamic countries; everything else is looked up in the
    # playset's localisation so the board reads as nations, not three-letter codes.
    name_nations(nations, tag_names(db["mods"] or mods))

    if as_tuple(date) < as_tuple(db["end_date"]) and not args.force:
        sys.exit(f"save is {date}, before {db['slug']}'s end date {db['end_date']}. "
                 f"Use --force, or change it with:  setend <date>")
    if campaign and campaign in db["ignored"] and not args.force:
        sys.exit(f"campaign {campaign[:8]} is on {db['slug']}'s ignore list - not recording.")
    # THE ARMED LATCH. campaign_id does not survive a reload, so a crash-and-reload past
    # the end date would otherwise look like a second finished game and record the same
    # run twice. Recording disarms; only a genuinely new game re-arms.
    if not db["armed"] and not args.force:
        last = db["runs"][-1]["date"] if db["runs"] else "?"
        sys.exit(f"{db['slug']}: already recorded a run ending {last}, and no new game "
                 f"has started since. Use --force to record anyway.")
    # Include the campaign: date+filename alone collide, because EU4's default save
    # name is derived from the date, so two runs ending on 1821.1.3 produce the same id.
    run_id = f"{date}#{campaign[:8] or os.path.basename(path)}"
    if campaign and any(r.get("campaign") == campaign for r in db["runs"]) and not args.force:
        sys.exit(f"this campaign is already on {db['slug']} - not recording again.")

    db["runs"].append(dict(run_id=run_id, campaign=campaign, date=date,
                           source=os.path.basename(path),
                           recorded=datetime.datetime.now().isoformat(timespec="seconds"),
                           label=args.label or "", nations=nations))
    db["armed"] = False
    save_profile(db)
    nations.sort(key=lambda n: -n["raw"])
    print(f"[{db['slug']}] recorded run {len(db['runs'])}: {date} from {os.path.basename(path)}"
          + (f"  [{args.label}]" if args.label else ""))
    print(f"  {len(nations)} surviving nations, total development "
          f"{sum(n['raw'] for n in nations):,.0f}")
    print("  top 5: " + ", ".join(f"{n['tag']} {n['raw']:.0f}" for n in nations[:5]))


def cmd_names(args) -> None:
    """Backfill country names on runs recorded before names were resolved."""
    targets = all_profiles() if args.all else [resolve(args)]
    for db in targets:
        names = tag_names(db["mods"])
        if not names:
            print(f"[{db['slug']}] no localisation found for: "
                  f"{', '.join(db['mods']) or 'vanilla'} - leaving tags as they are")
            continue
        filled = sum(name_nations(r["nations"], names) for r in db["runs"])
        missing = sorted({n["tag"] for r in db["runs"] for n in r["nations"]
                          if not n.get("name")})
        if filled:
            save_profile(db)
        print(f"[{db['slug']}] named {filled} entry/entries across "
              f"{len(db['runs'])} run(s) from {len(names):,} localisation keys")
        if missing:
            # Dynamic tags whose save is gone: that name was generated at runtime and
            # localisation never held it, so there is nothing left to look it up in.
            print(f"   still unnamed: {', '.join(missing)}")


def print_board(db: dict, n: int) -> None:
    runs = db["runs"]
    print(f"\n=== {db['slug']} ===")
    print(f"  mods: {', '.join(db['mods']) or 'none (vanilla)'}")
    print(f"  end date {db['end_date']} ({db.get('end_source','?')})   "
          f"{len(runs)} run(s) recorded")
    if not runs:
        print("  (nothing recorded yet)")
        return
    rows = aggregate(runs)[:n]
    print("  COLONIAL nations are credited to their overlord; vassals and unions stand alone\n")
    print(f"  {'#':>3}  {'nation':<24} {'score':>10} {'runs':>5} {'best':>8} {'avg':>8} {'subj':>6}")
    print("  " + "-" * 73)
    for i, a in enumerate(rows, 1):
        label = f"{a['tag']}" + (f" {a['name'][:18]}" if a["name"] and a["name"] != a["tag"] else "")
        share = f"{100*a['subject_dev']/a['total']:.0f}%" if a["total"] else "-"
        print(f"  {i:>3}  {label:<24} {a['total']:>10,.0f} {a['runs']:>5} "
              f"{a['best']:>8,.0f} {a['total']/a['runs']:>8,.0f} {share:>6}")


def cmd_show(args) -> None:
    if args.all:
        profs = all_profiles()
        if not profs:
            sys.exit("no leaderboards yet")
        for db in profs:
            print_board(db, args.n)
        return
    print_board(resolve(args), args.n)


def cmd_profiles(args) -> None:
    profs = all_profiles()
    if not profs:
        sys.exit("no leaderboards yet - one is created the first time a run is recorded")
    print(f"\n{len(profs)} leaderboard(s):\n")
    for db in profs:
        print(f"  {db['slug']:<34} end {db['end_date']:<11} {len(db['runs']):>3} run(s)   "
              f"armed={str(db['armed']).lower()}   [{db.get('end_source','?')}]")
        print(f"      mods: {', '.join(db['mods']) or 'none (vanilla)'}")


def cmd_html(args) -> None:
    """Write a standalone page with the data baked in.

    Baked in rather than fetched: a file:// page cannot read a sibling .json (the
    browser blocks it as a cross-origin request), so a page that loaded the store at
    runtime would silently show nothing. Regenerating is cheap and the watcher does it
    automatically after every recorded run, so the page is current whenever it opens."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from _html_tmpl import PAGE

    profs = all_profiles()
    if not profs:
        sys.exit("no leaderboards yet - nothing to render")
    payload = {"profiles": []}
    for db in profs:
        rows = aggregate(db["runs"])
        runs = []
        for i, r in enumerate(db["runs"], 1):
            top = max(r["nations"], key=lambda n: n["raw"])
            runs.append(dict(n=i, date=r["date"], winner=top["tag"],
                             winner_dev=top["raw"], nations=len(r["nations"]),
                             total=sum(x["raw"] for x in r["nations"])))
        payload["profiles"].append(dict(slug=db["slug"], mods=db["mods"],
                                        end_date=db["end_date"], rows=rows, runs=runs))
    out = args.out or os.path.join(ROOT, "leaderboard.html")
    html = (PAGE.replace("__DATA__", json.dumps(payload))
                .replace("__STAMP__", datetime.datetime.now().strftime("%Y-%m-%d %H:%M")))
    with open(out, "w", encoding="utf-8") as f:
        f.write(html)
    if not args.quiet:
        print(f"wrote {out}  ({len(profs)} profile(s), "
              f"{sum(len(p['runs']) for p in payload['profiles'])} run(s))")


def cmd_setend(args) -> None:
    db = resolve(args)
    old = db["end_date"]
    if args.detect:
        p = args.save or newest_save()
        _slug, _mods, end, src = profile_for(p)
        db["end_date"], db["end_source"] = end, src
    else:
        db["end_date"], db["end_source"] = args.date, "set by hand"
    save_profile(db)
    print(f"[{db['slug']}] end date {old} -> {db['end_date']}  ({db['end_source']})")


def cmd_runs(args) -> None:
    db = resolve(args)
    if not db["runs"]:
        sys.exit(f"{db['slug']}: no runs recorded yet")
    print(f"\n[{db['slug']}] {len(db['runs'])} run(s):\n")
    for i, r in enumerate(db["runs"], 1):
        top = max(r["nations"], key=lambda n: n["raw"])
        print(f"  {i:>3}. {r['date']:<12} {len(r['nations']):>3} nations  "
              f"winner {top['tag']} ({top['raw']:,.0f})  {r['source']}"
              + (f"  [{r['label']}]" if r.get("label") else ""))


def cmd_ignore(args) -> None:
    path = args.save or newest_save()
    date, campaign, mods = header(path)
    if not campaign:
        sys.exit(f"{os.path.basename(path)} has no campaign_id - nothing to ignore")
    slug, _m, end, src = profile_for(path)
    db = load_profile(args.profile or slug, mods, end, src)
    before = len(db["runs"])
    db["runs"] = [r for r in db["runs"] if r.get("campaign") != campaign]
    if campaign not in db["ignored"]:
        db["ignored"].append(campaign)
    save_profile(db)
    print(f"[{db['slug']}] ignoring campaign {campaign} (from {os.path.basename(path)} at {date})")
    if before != len(db["runs"]):
        print(f"  also removed {before - len(db['runs'])} recorded run(s) for it")


def cmd_cosmetic(args) -> None:
    """Manage which mods are ignored when deciding a run's profile.

    A bug-fix or localisation mod does not make a run a different KIND of run, so it
    must not change the board it lands on - otherwise enabling one mid-campaign splits
    the series in two and the games stop being comparable."""
    extra = []
    if os.path.exists(COSMETIC_FILE):
        try:
            with open(COSMETIC_FILE, encoding="utf-8") as f:
                extra = json.load(f)
        except (json.JSONDecodeError, OSError):
            extra = []
    if args.remove:
        if args.name in extra:
            extra.remove(args.name)
            os.makedirs(LB_DIR, exist_ok=True)
            with open(COSMETIC_FILE, "w", encoding="utf-8") as f:
                json.dump(sorted(extra), f, indent=1)
            print(f"no longer ignored: {args.name}")
        else:
            print(f"not in the local list (built-in defaults cannot be removed): {args.name}")
    elif args.name:
        if args.name not in extra:
            extra.append(args.name)
            os.makedirs(LB_DIR, exist_ok=True)
            with open(COSMETIC_FILE, "w", encoding="utf-8") as f:
                json.dump(sorted(extra), f, indent=1)
        print(f"ignored for profile identity: {args.name}")
    cm = cosmetic_mods()
    print(f"\n{len(cm)} mod(s) ignored when choosing a profile:")
    for m in sorted(cm):
        print(f"   {m}" + ("   (built-in)" if m in COSMETIC_DEFAULT else ""))


def cmd_rearm(args) -> None:
    db = resolve(args)
    if db["armed"]:
        print(f"[{db['slug']}] already armed")
        return
    db["armed"] = True
    save_profile(db)
    print(f"[{db['slug']}] re-armed - the next run to reach {db['end_date']} will be recorded")


def cmd_undo(args) -> None:
    db = resolve(args)
    if not db["runs"]:
        sys.exit(f"{db['slug']}: nothing to undo")
    r = db["runs"].pop()
    db["armed"] = True
    save_profile(db)
    print(f"[{db['slug']}] removed run {r['run_id']}  ({len(db['runs'])} remaining)")


def main() -> None:
    migrate_legacy()
    ap = argparse.ArgumentParser(description="All-time EU4 leaderboards, one per mod setup.")
    ap.add_argument("--profile", help="act on this profile instead of the newest save's")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("record", help="snapshot a finished run")
    p.add_argument("save", nargs="?")
    p.add_argument("--label")
    p.add_argument("--force", action="store_true", help="ignore end date, latch and dedupe")
    p.set_defaults(func=cmd_record)

    p = sub.add_parser("show", help="print a board")
    p.add_argument("-n", type=int, default=25)
    p.add_argument("--all", action="store_true", help="every profile")
    p.set_defaults(func=cmd_show)

    sub.add_parser("profiles", help="list every board").set_defaults(func=cmd_profiles)

    p = sub.add_parser("html", help="write leaderboard.html")
    p.add_argument("--out", help="output path (default: leaderboard.html in the repo)")
    p.add_argument("--quiet", action="store_true")
    p.set_defaults(func=cmd_html)

    p = sub.add_parser("setend", help="set this profile's end date")
    p.add_argument("date", nargs="?", help="e.g. 2000.1.1")
    p.add_argument("--detect", action="store_true",
                   help="re-read it from the mods instead of giving a date")
    p.add_argument("save", nargs="?", help=argparse.SUPPRESS)
    p.set_defaults(func=cmd_setend)

    p = sub.add_parser("ignore", help="keep a campaign off the board")
    p.add_argument("save", nargs="?")
    p.set_defaults(func=cmd_ignore)

    sub.add_parser("runs", help="list recorded runs").set_defaults(func=cmd_runs)
    sub.add_parser("rearm", help="allow the next finished run to be recorded").set_defaults(func=cmd_rearm)

    p = sub.add_parser("names", help="backfill country names from the playset's localisation")
    p.add_argument("--all", action="store_true", help="every profile, not just this one")
    p.set_defaults(func=cmd_names)

    p = sub.add_parser("cosmetic", help="mods ignored when choosing a profile (fix/loc mods)")
    p.add_argument("name", nargs="?", help="mod display name to ignore")
    p.add_argument("--remove", action="store_true", help="stop ignoring it")
    p.set_defaults(func=cmd_cosmetic)
    sub.add_parser("undo", help="drop the most recent run").set_defaults(func=cmd_undo)

    args = ap.parse_args()
    if not hasattr(args, "save"):
        args.save = None
    args.func(args)


if __name__ == "__main__":
    main()
