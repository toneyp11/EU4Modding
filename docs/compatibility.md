# AutomationTools — mod compatibility

Compatibility with other mods is a **hard design constraint** (the user runs this
alongside others, map mods especially). This documents how compatible the mod is, the
two unavoidable touchpoints, and how it's enforced.

## TL;DR
- **Backend logic is map-agnostic.** Shrink + auto-convert use only engine primitives
  (`every_country`, `is_overseas`, `total_development`, `release`, `change_religion =
  owner`, …). No province IDs, area, or region names are baked in.
- **Two touchpoints** (below): the province-1 "hub", and the `provinceview.gui` override.
- **`scripts/check-mod.sh` enforces it** — see the "Compatibility" section it prints.

## What works out of the box
- **Map-expansion mods** (add/tweak provinces, keep vanilla areas + province 1, don't
  edit the province view) → fully compatible.
- Rule/gameplay mods that only touch `common/**`, `events/**`, `on_actions/**` → these
  MERGE with ours; no conflict as long as names differ (ours are all `atools_`-prefixed).

## Touchpoint 1 — `interface/provinceview.gui` REPLACES (not merges)
EU4 `.gui` files don't merge: if two mods ship `provinceview.gui`, only the **last one
loaded** is used. Our copy is **vanilla 1.37.5 verbatim + purely additive injections**
(a launcher button and the tools panel — verified append-only by `check-mod.sh` and
`gui-diff.sh`). Consequences:
- **vs a map mod** (doesn't touch province view) → no conflict.
- **vs a UI / overhaul mod that edits the province view** → conflict, one wins:
  - Load **AutomationTools LAST** → our panel works; you keep full **vanilla** province
    view but lose the *other mod's* province-view changes.
  - Load **AutomationTools FIRST** → the other mod's province view wins; our panel button
    disappears (the backend tools still run, just no UI to toggle them).
- This is inherent to EU4 and cannot be fully avoided while anchoring the panel in the
  province view (the only observer-mode-friendly custom-GUI window).

## Touchpoint 2 — province 1 as the state "hub"
All global variables live on **province 1**, and the monthly tick is normally driven by
whichever country **owns** it. Province ID 1 exists in every EU4 map (maps number from 1),
so map-expansion mods are fine.

**Total conversions**: if province 1 is uncolonised, wasteland or sea, nobody owns it and
the tick gate would never pass - the whole mod would silently do nothing. Guarded: at
startup, if `NOT = { any_country = { owns = 1 } }`, a random landed country is flagged
`atools_ticker` and drives the tick instead. The expensive `any_country` scan sits behind
a cheap flag check, so it costs at most one scan per month.

Residual limit: if that ticker country is later annexed while the hub is still unowned,
the tick stops until the next save load (on_startup re-nominates). Only reachable on a
map where province 1 is permanently unowned.

## (old) Touchpoint 2 notes
All global variables and the `atools.1` timer live on **province 1**. Province ID 1
exists in every EU4 map (maps are numbered from 1), so this is robust for map-expansion
mods. It would only break under a **total-conversion** that removes/repurposes province 1.
Hardening (dynamic hub) is on the backlog; not needed for typical map mods.

## Needs adaptation
- **Total-conversion mods** (new map, renumbered provinces): province-1 hub may need the
  dynamic-hub change; otherwise fine.
- The shelved **exclave breakaway** feature (branch `wip-exclave-breakaway`) hard-codes
  ~889 vanilla area names for naming — regenerate `scripts/gen_pool.sh` against the other
  mod's `area.txt` before reviving it there.

## Enforcement (don't let it regress)
`bash scripts/check-mod.sh` fails/warns on:
- a hard-coded province scope other than the hub (map-mod risk),
- any loc key not prefixed `atools_/ATOOLS_/AUTOMATION_` (would clobber vanilla/other mods),
- `provinceview.gui` changing/removing vanilla lines (must stay purely additive).

## `replace_path` - a mod can DELETE a whole vanilla folder

A mod descriptor may carry `replace_path="<folder>"`. That folder is then dropped from
the game's virtual file system entirely: not overridden file-by-file, *removed*.
Voltaire's Nightmare declares eleven of them, `decisions` among them, because its map
has none of vanilla's regions or provinces - vanilla's 196 decision files are simply
not loaded under VN, which ships its own 114 instead.

The asymmetry is what bites. `replace_path` removes the folder from **the game and
every earlier mod, never from a later one**. A mod loading after VN that drops a file
into its own `decisions/` folder brings that file BACK.

That is exactly what `gen-vnfix-formation-guard.py` did on its first version. It read
vanilla and VN, patched both, and shipped 120 files - **73 of them vanilla decisions
resurrected into a total conversion**, referencing `japan_region`, province 1020 and
other content VN's map does not have. The cost was 218 decision parse errors on every
load (measured: 218 with VNLocFix in the 29 Oct crash log, 0 without it on 27 Oct),
and very likely the reason Swabia stopped forming the Süddeutscher Bund - vanilla's
German formables were back and competing with VN's.

**So: before generating copies of another mod's or the game's files, read the
descriptors in the playset and honour every `replace_path` that covers the folder.**
A source that declares it wipes everything read so far. VN's full list:

    common/bookmarks  common/units  common/countries  common/estates
    common/province_names  events  decisions  missions
    history/provinces  history/countries  history/diplomacy
    history/advisors  history/wars  gfx/loadingscreens
    dlc_metadata/dlc_recommendations

`common/**` merging (the rule everywhere else in this document) still holds for the
folders NOT on that list - which is why the mod's own `common/scripted_effects` and
`common/on_actions` are unaffected, and why `gen-building-strip.py` reading
`common/buildings` as a union is still correct.
