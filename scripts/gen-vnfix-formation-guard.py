#!/usr/bin/env python3
"""Generate VNLocFix's formation-loop guard: one `was_tag` check per formation.

    python scripts/gen-vnfix-formation-guard.py            # build
    python scripts/gen-vnfix-formation-guard.py --check    # verify it is current

THE LOOP
--------
Every nation-formation decision gates on `NOT = { exists = X }`. Forming X makes the
old tag stop existing, which re-enables the decision that forms the OLD nation, which
makes X stop existing... Croatia and Yugoslavia swapped 779 times in one save; Swabia
and the South German Confederation were 8 swaps in. No decision carries an "already
formed" lock, so this happens to ANY overlapping pair once one nation owns both
province sets - exactly what the automation tools produce.

THE GUARD
---------
Each formation decision gets ONE line added to its `potential`:

    NOT = { was_tag = <the tag this decision forms> }

So a country cannot re-form a tag it has previously held, and nothing else changes.
Swabia still forms Germany later - it was never GER. Only the loop back is refused.

WHY PER-DECISION AND NOT ONE SHARED TRIGGER
-------------------------------------------
The obvious shortcut - extending the shared `was_never_end_game_tag_trigger` with "has
already formed something" - blocks the SECOND formation of any kind, which kills
legitimate chains like Swabia -> Germany. The engine cannot express "would this
formation return me to a tag I previously held" in a shared trigger, because `was_tag`
needs a NAMED tag and a shared trigger cannot know which decision called it. Writing
the tag into each decision is the only precise way, and it is mechanical enough to
generate.

Files are copied verbatim apart from the inserted line, and the source set matches
what the game actually loads - including `replace_path`, which lets a mod DELETE a
vanilla folder outright. Voltaire's Nightmare replaces `decisions` wholesale, so
vanilla's 196 decision files are not loaded at all under it. Copying one into our
own decisions folder brings it BACK, because replace_path removes the game's folder
and earlier mods', never a later mod's. Rerun after a VN or game update; --check
reports drift.
"""
from __future__ import annotations
import argparse, io, os, re, shutil, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "VNLocFix", "decisions")
# Later entries win, matching load order: VN replaces vanilla where names collide.
SOURCES = [
    (r"C:/Program Files (x86)/Steam/steamapps/common/Europa Universalis IV", "vanilla"),
    (r"C:/Program Files (x86)/Steam/steamapps/workshop/content/236850/684459310", "VN"),
]
# The guard is overridable from the console with `set_flag vnfix_allow_reform`.
# A nation already caught in a loop has BOTH tags in its history, so the guard freezes
# it on whichever side it happened to be on when the fix landed - which may not be the
# one you want. Set the flag, let the formation fire, clear it again, and it locks on
# the tag you chose. Loops can resume while it is set, so clear it promptly.
GUARD = ("\t\t\tOR = {{\t# VNLocFix: no re-forming a tag we once held\n"
         "\t\t\t\thas_global_flag = vnfix_allow_reform\n"
         "\t\t\t\tNOT = {{ was_tag = {tag} }}\n"
         "\t\t\t}}\n")


def replaces_decisions(root: str) -> bool:
    """Does this source DELETE the decisions folder of everything before it?

    A mod can remove a whole vanilla folder with `replace_path`, and Voltaire's
    Nightmare removes `decisions` outright - its map has none of vanilla's regions or
    provinces, so vanilla's formables are meaningless on it and VN ships its own 114.

    This matters here because copying a file into OUR decisions folder RESURRECTS it:
    replace_path deletes the game's folder and earlier mods', not a later mod's. The
    first version of this script read vanilla AND VN, so 73 vanilla decision files
    came back into a map with no japan_region and no province 1020 - 218 parse errors
    on every load, found in the crash log of 29 Oct.
    """
    d = os.path.join(root, "descriptor.mod")
    if not os.path.exists(d):
        return False
    t = io.open(d, encoding="latin-1", errors="ignore").read()
    return bool(re.search(r'^replace_path\s*=\s*"decisions"', t, re.M))


def block_end(text: str, start: int) -> int:
    """Index just past the `}` closing the block whose `{` is at start-1."""
    depth, i = 1, start
    while depth and i < len(text):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
        i += 1
    return i


def patch(text: str) -> tuple[str, int]:
    """Insert the guard into every decision that changes tag. Returns (text, count)."""
    edits = []
    for m in re.finditer(r"^\t([a-z_0-9]+) = \{", text, re.M):
        end = block_end(text, m.end())
        blk = text[m.end():end - 1]
        ct = re.search(r"change_tag = ([A-Z0-9-]{3})", blk)
        if not ct:
            continue
        tag = ct.group(1)
        pot = re.search(r"^\t\tpotential = \{[^\n]*\n", blk, re.M)
        if not pot:
            continue
        # already guarded for this tag? (idempotent)
        if re.search(rf"VNLocFix[\s\S]{{0,140}}?was_tag = {tag}\b", blk):
            continue
        edits.append((m.end() + pot.end(), GUARD.format(tag=tag)))
    for pos, ins in sorted(edits, reverse=True):
        text = text[:pos] + ins + text[pos:]
    return text, len(edits)


def build(check: bool) -> int:
    effective: dict[str, str] = {}
    for root, _label in SOURCES:
        # A source that replaces the folder wipes everything read so far, exactly as
        # the game's virtual file system does.
        if replaces_decisions(root):
            effective.clear()
        d = os.path.join(root, "decisions")
        if not os.path.isdir(d):
            continue
        for f in sorted(os.listdir(d)):
            if f.endswith(".txt"):
                effective[f] = os.path.join(d, f)

    wanted: dict[str, str] = {}
    total = 0
    for name, src in sorted(effective.items()):
        raw = io.open(src, encoding="latin-1", errors="ignore").read()
        if "change_tag" not in raw:
            continue
        out, n = patch(raw)
        if n:
            wanted[name] = out
            total += n

    stale = []
    if os.path.isdir(OUT):
        for f in os.listdir(OUT):
            if f not in wanted:
                stale.append(f)
                if not check:
                    os.remove(os.path.join(OUT, f))
    for name, text in wanted.items():
        p = os.path.join(OUT, name)
        cur = io.open(p, encoding="latin-1").read() if os.path.exists(p) else None
        if cur != text:
            stale.append(name)
        if not check:
            os.makedirs(OUT, exist_ok=True)
            with open(p, "w", encoding="latin-1", errors="ignore", newline="") as fh:
                fh.write(text)
        ob, cb = text.count("{"), text.count("}")
        if ob != cb:
            sys.exit(f"{name}: brace mismatch after patching ({ob} vs {cb})")

    if check:
        if stale:
            print(f"STALE ({len(stale)} file(s)) - rerun scripts/gen-vnfix-formation-guard.py")
            for s in sorted(stale)[:8]:
                print("   " + s)
            sys.exit(1)
        print(f"formation guard current: {len(wanted)} files, {total} decisions guarded")
    else:
        print(f"wrote {len(wanted)} decision file(s) into VNLocFix/decisions/")
        print(f"guarded {total} formation decisions with NOT = {{ was_tag = <target> }}")
    return total


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="verify, do not write")
    args = ap.parse_args()
    build(args.check)


if __name__ == "__main__":
    main()
