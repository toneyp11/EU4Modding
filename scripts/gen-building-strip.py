#!/usr/bin/env python3
"""Regenerate atools_strip_buildings_effect from the game plus installed map mods.

    python scripts/gen-building-strip.py            # vanilla + every installed mod
    python scripts/gen-building-strip.py --list     # show what would be produced
    python scripts/gen-building-strip.py --only "Voltaire's Nightmare"

WHY A UNION AND NOT JUST VANILLA
--------------------------------
`decolonize` clears a province's owner but leaves its BUILDINGS standing. An ownerless
fort is a state the engine is not written for - forts project zone of control, are
drawn, and are walked by siege code that assumes an owner - and it crashed a real game
with EXCEPTION_ACCESS_VIOLATION. So every building must come down before the owner does.

The list is therefore a SUPERSET on purpose. A building the current playset does not
define costs at most a line in error.log; a building we FAIL to list survives
decolonisation and is a hard crash. Voltaire's Nightmare alone adds 11 including
fort_14th, which the vanilla-only list missed entirely.
"""
from __future__ import annotations
import argparse, glob, io, os, re, sys, zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GAME = r"C:/Program Files (x86)/Steam/steamapps/common/Europa Universalis IV"
MODS = (r"C:/Users/isaac/OneDrive/Documents/Paradox Interactive"
        r"/Europa Universalis IV/mod")
EFFECTS = os.path.join(ROOT, "AutomationTools", "common", "scripted_effects",
                       "atools_scripted_effects.txt")
# `manufactory` is a group alias in the building files, not a slot that can be removed.
SKIP = {"manufactory"}
KEY = re.compile(r"^([a-z_0-9]+) = \{", re.M)


def from_dir(root: str) -> set[str]:
    out: set[str] = set()
    for f in glob.glob(os.path.join(root, "common", "buildings", "*.txt")):
        out |= set(KEY.findall(io.open(f, encoding="latin-1", errors="ignore").read()))
    return out - SKIP


def from_archive(path: str) -> set[str]:
    out: set[str] = set()
    if not (os.path.exists(path) and zipfile.is_zipfile(path)):
        return out
    with zipfile.ZipFile(path) as z:
        for n in z.namelist():
            if re.search(r"common/buildings/.*\.txt$", n.replace("\\", "/"), re.I):
                out |= set(KEY.findall(z.read(n).decode("latin-1", "ignore")))
    return out - SKIP


def collect(only: str | None) -> dict[str, set[str]]:
    src = {"(base game)": from_dir(GAME)}
    for desc in sorted(glob.glob(os.path.join(MODS, "*.mod"))):
        t = io.open(desc, encoding="latin-1", errors="ignore").read()
        g = lambda k: (re.search(rf'^{k}\s*=\s*"([^"]*)"', t, re.M) or [None, None])[1]
        name, path, arch = g("name"), g("path"), g("archive")
        if only and (not name or only.lower() not in name.lower()):
            continue
        found = from_dir(path) if (path and os.path.isdir(path)) else \
                (from_archive(arch) if arch else set())
        if found:
            src[name or os.path.basename(desc)] = found
    return src


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--list", action="store_true", help="print, do not write")
    ap.add_argument("--only", help="limit mods to those whose name contains this")
    args = ap.parse_args()

    src = collect(args.only)
    base = src["(base game)"]
    allb = sorted(set().union(*src.values()))
    print(f"{len(allb)} buildings from {len(src)} source(s):")
    for name, s in src.items():
        extra = sorted(s - base) if name != "(base game)" else []
        print(f"  {name[:46]:<48} {len(s):>3}" + (f"   adds: {', '.join(extra)}" if extra else ""))
    if args.list:
        return

    s = io.open(EFFECTS, encoding="utf-8-sig").read()
    start = s.index("atools_strip_buildings_effect = {")
    end = s.index("\n}\n", start) + 3
    body = "".join(f"\tremove_building = {b}\n" for b in allb)
    s = s[:start] + "atools_strip_buildings_effect = {\n" + body + "}\n" + s[end:]
    with open(EFFECTS, "wb") as f:
        f.write(b"\xef\xbb\xbf" + s.encode("utf-8")) if False else f.write(s.encode("utf-8"))
    print(f"\nwrote {len(allb)} remove_building lines into {os.path.relpath(EFFECTS, ROOT)}")


if __name__ == "__main__":
    main()
