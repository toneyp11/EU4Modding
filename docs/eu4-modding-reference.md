# EU4 modding reference (v1.37.5, no-DLC)

Lessons learned building this workspace. Everything here is **verified against the
1.37.5 game files or observed in-game** unless marked otherwise. Add to it as we learn.

---

## Crash: an UNTERMINATED localisation string (`wcsrchr`)

`EXCEPTION_ACCESS_VIOLATION` with **`ucrtbase.dll wcsrchr`** on the stack. `wcsrchr`
finds the LAST occurrence of a character in a wide string - exactly what the engine
uses to locate a closing `]` in a localisation string. If the brackets do not balance
it runs past the end of the buffer.

**The tell is in error.log, and it is explicit:**

```
[textbase.cpp:112]: Malformatted string '<the string>', missmatch of [].
```

Grep `error.log` for `textbase.cpp` FIRST whenever a crash shows `wcsrchr`. It names
the offending string outright, which beats inferring anything from the save.

**Measured case.** Voltaire's Nightmare ships 58 malformed strings; three have
genuinely unbalanced brackets, and `estate_holy_orders_fire_advisor_desc` is missing
its opening `[`. It fires whenever a Holy Orders estate wants an advisor dismissed,
which is why the crash looked random and only showed up in long, churning games.

**This is not the same as `.GetValue` in a `log`.** That is runaway recursion and
gives `STACK_OVERFLOW`. This is a buffer overrun and gives `ACCESS_VIOLATION`.

**Fix.** Override the key in a mod loaded after the offender, in
`localisation/replace/`. Change ONLY the bracket balance - VN's odd
`[Root.GetHoly OrdersName]` spacing appears in 57 other strings and is balanced, so
"correcting" it would alter displayed text for no safety gain.

`check-mod.sh` now fails on any unbalanced loc string or space inside brackets in our
own localisation.

## Crash: `decolonize` leaves buildings standing on an ownerless province

`EXCEPTION_ACCESS_VIOLATION`, all frames inside `eu4.exe`. Distinct from the
dangling-`colonial_parent` crash below, which shows `wcsrchr` near the top.

**Cause.** `decolonize` clears a province's OWNER but does **not** remove its
BUILDINGS. An ownerless fort is a state the engine is not written for: forts project
zone of control, are drawn on the map, and are walked by siege and military code that
assumes an owner exists. The garrison survives too.

**Measured case (1682).** After a few hundred land releases: 453 unowned land
provinces, 65 still holding buildings, 5 holding a FORT. Province 639 sat ownerless
with `fort_15th`, a shipyard, a courthouse and `garrison=2000`. Roughly 86% of releases
were clean purely because those provinces had nothing built on them — which is why the
crash looked intermittent and unrelated to the tool.

This is the hazard of an effect with **zero vanilla usage**: `decolonize` is evidently
written for colonies, which have no buildings, and is out of spec on a developed city.

**Detection in a save.** Any province with no `owner=` but with a `buildings={...}` or
`garrison=` field. A garrison on an unowned province is always wrong.

**Fix.** Strip every building immediately before `decolonize`. `remove_building` on a
slot that is empty is a no-op, so the whole list can be fired blind. The list must be
GENERATED from `common/buildings/*.txt` and regenerated for any mod that changes the
building set — `check-mod.sh` compares the two and fails if they drift.

## Crash: dangling `colonial_parent` after a colonial overlord is destroyed

`EXCEPTION_ACCESS_VIOLATION`, with `wcsrchr` (a wide-string search) near the top of the
stack — i.e. a string/name lookup on freed memory. Distinct from the `STACK_OVERFLOW`
class, which is runaway recursion in name building.

**Cause.** When a country that owns colonial nations ceases to exist, EU4 releases those
colonial nations — it clears their `overlord` — but **leaves `colonial_parent` pointing
at the destroyed tag**. Nothing in vanilla normally destroys a colonial overlord outright
(annexation goes through a peace deal, which cleans up), so the stale field is never
exercised. A mod that can empty a nation of provinces hits it immediately.

**Measured case (1879).** Portugal was reduced to nothing by the unify tool. Cuba — 646
provinces, the second-largest nation on the map — was left with `colonial_parent=POR` and
`overlord` cleared. Because Cuba is huge, the engine resolves its data constantly, so the
dangling reference is dereferenced often. Spain was two provinces away from recreating the
same state via C19 and C07.

**Detection in a save.** For every country that owns provinces, check whether its
`colonial_parent` (or `overlord`) names a tag that owns none. Any hit is a live crash
risk. `scripts/check-save.py` does this.

**Fix.** Never take the LAST province from a nation that still has colonial nations. Grind
it to one province and stop; drain its colonial nations first, and once they are gone the
guard lifts and the parent can be finished normally. Note that freeing the colonial nations
first does NOT help — `colonial_parent` survives `grant_independence` too, which is exactly
why Cuba still carried it after Portugal's death released it.

## 1. Custom GUI (scripted UI)

EU4's scripted-UI system is **custom GUI**, defined in `common/custom_gui/*.txt`.
Authoritative reference: vanilla `common/custom_gui/example.txt` and `mission_previews.txt`.

- Object types: `custom_button`, `custom_text_box`, `custom_icon`, `custom_shield`,
  `custom_window`. Each references a GUI element in an `interface/*.gui` file **by
  `name`**, and that element **must have `scripted = yes`** or it is ignored.
- Fields: `potential = {}` (visibility trigger), `trigger = {}` (clickable),
  `effect = {}` (on click), `tooltip = <loc key>`, `frame = { number trigger }`
  (icon frame; first matching clause wins; or `frame_variable`).
- `custom_window`'s `potential` gates the whole window and skips children when hidden
  — toggle a global flag in it to show/hide a panel.

**Whitelist constraint (critical):** custom GUI objects only work when nested (any
depth) inside one of a fixed set of game windows. Observer-mode-friendly anchors:
`province_window` (ROOT = clicked province) and `buildings_window` (also province).
Others: `countrygovernmentview`, `countryeconomyview`, etc. (ROOT = FROM / selected
country). The global topbar is **not** on the whitelist. `FROM` = the country that
clicks (undefined in observer mode with no player).

`.gui` files do **not** merge — a modded `interface/provinceview.gui` fully replaces
vanilla, so we copied vanilla verbatim and injected our elements inside
`province_window` / `buildings_window`.

## 2. File loading rules

- `common/**` and `common/on_actions/*` **merge** additively across vanilla + mods.
  Our `on_actions` and `custom_gui` files just add entries.
- `interface/*.gui` **replace** wholesale (last loaded wins). Copy vanilla + edit.
- Localisation `*_l_english.yml` **must be UTF-8 with BOM** (`EF BB BF`) or it silently
  won't load. Verify: `head -c3 file | xxd` → `efbb bf`.
- `.mod` descriptor `path=` may point anywhere (absolute); the launcher rewrites the
  descriptor on import (reordering fields) — that's how you know it was detected.

## 3. Verified script idioms

### Guarding on saved event targets — use FLAGS, not `exists`
`exists = event_target:X` is **unreliable in this mod** — it returned `false` even when
the target was correctly saved (proven: `event_target:X = { ... }` scope-in worked, but
`exists` said no). Guard on a global flag instead:
```
random_country = { limit = { ... } save_event_target_as = my_target set_global_flag = have_target }
if = { limit = { has_global_flag = have_target } event_target:my_target = { ... } }
```
Also: `save_event_target_as`/`save_global_event_target_as` and effect iterators
(`random_country`/`every_country`) DO work from a province-event scope — the saves
succeed; it was only the `exists` check that lied.

### Find the EXACT largest / smallest country — running max/min (NO `PREV`)
The clean, reliable way (the vanilla `flavorBYZ.txt` idiom: `every_ally = { limit = {
total_development = event_target:X } save_event_target_as = X }`). Iterate, and each
candidate that beats the running best overwrites the saved target — **mutating and
comparing the same target mid-iteration works fine**. Seed on the first candidate with a
flag guard (because `exists` on an event target lies here). Maximum:
```
every_country = {                     # every_neighbor_country for "weakest neighbour"
    if = {
        limit = {
            OR = {
                NOT = { has_global_flag = atools_have_top }        # first candidate seeds
                total_development = event_target:atools_top_nation # candidate.dev >= best.dev
            }
        }
        save_event_target_as = atools_top_nation
        set_global_flag = atools_have_top
    }
}
```
For the **minimum**, flip the compare to `NOT = { total_development =
event_target:atools_receiver }` (candidate strictly below the best replaces it). Ties:
max keeps the last iterated, min keeps the first — good enough (exact dev ties are rare).

Numeric triggers **do** accept a scope on the right: `total_development =
ROOT/FROM/event_target:X` (all `>=` comparisons). Only **`PREV` is broken**
(`total_development = PREV` does not resolve — vanilla never uses it). This replaced an
earlier threshold-ladder workaround (`total_development = 1000 → 800 → …`), which was a
detour around the `exists` bug, not a real limitation of scope-compares.

### Exclaves / "connected to the capital"
There is **no** connectivity trigger, but you don't need a flood-fill: **`is_overseas =
yes`** (province scope) is true exactly when the province has **no land route to its
owner's capital through the owner's own provinces** — i.e. it's an exclave (cut off by
water OR surrounded by foreign land). It is **never** true for contiguous land, even land
spanning several `region`s. So for "is this a detached block", use `is_overseas = yes`,
NOT `NOT = { region = event_target:<capital province> }` — the region test wrongly treats
a contiguous multi-region empire as detached. (Verified: `region = event_target:<province>`
and `area = <name>` ARE valid triggers; the flaw was the region *criterion*, not syntax.)
Not yet re-confirmed in-game whether same-continent land exclaves count as overseas — TBD.

### Development: raw vs autonomy-adjusted
A province's development is simply `base_tax + base_production + base_manpower`; there is
**no `add_development` effect**, so add 1 to one of the three (`add_base_tax = 1` etc,
536/514/421 vanilla uses). Verified against a save: a country's stored `raw_development`
equals the sum of its provinces' three base values **exactly**, while `development` is the
autonomy-adjusted figure and sits slightly lower (Sweden: raw 124.000 vs 123.802; a
zero-autonomy nation shows both identical). So `add_base_tax = 1` is a clean +1 to raw
development, and a hair under +1 to the effective number.

### Borders / neighbours
- Country-level: `is_neighbor_of = event_target:X` (true across land **or straits**).
  Accepts scopes/event targets. **Use this** — the manual
  `any_owned_province = { any_neighbor_province = { owner = { tag = … } } }` nesting
  silently evaluated false for us.
- Province owner test: `owned_by = event_target:X`.
- Neighbour iterators: `any_neighbor_country`, `random_neighbor_country`,
  `any_neighbor_province`. Adjacency = the pixel graph from `map/provinces.bmp` **plus**
  strait/canal links from `map/adjacencies.csv` (`From;To;Type;Through;…`, Type `sea`
  = strait). Sea provinces have no owner → filtered out by `owned_by`/`is_city = yes`.

### Cede a province
`cede_province = event_target:X` (province scope) transfers ownership+control. We also
`add_core = receiver` then `remove_core = giver` so it sticks:
```
event_target:atools_top_nation = {
    random_owned_province = {
        limit = { is_city = yes any_neighbor_province = { owned_by = event_target:atools_receiver } }
        add_core = event_target:atools_receiver
        cede_province = event_target:atools_receiver
        remove_core = event_target:atools_top_nation
    }
}
```

### Release nations (fragment a country) — vassals vs independent
`release_all_possible_countries = yes` (country scope) releases every nation releasable
from the country's **owned** provinces — but **as vassals**, not free nations (vanilla
`FlavorGBR.txt` pairs it with `release_all_subjects = yes` right after). To fragment a
giant into **independent** states, call both:
```
event_target:X = { release_all_possible_countries = yes  release_all_subjects = yes }
```
Note `release_all_subjects` frees ALL of X's subjects (including pre-existing ones), not
just the newly-released ones.

**Detecting whether a release actually happened** (no trigger for "has releasables"):
snapshot development around it and compare — released land leaves the country, so dev falls.
```
event_target:X = {
    export_to_variable = { which = td_before value = total_development }
    release_all_possible_countries = yes  release_all_subjects = yes
    export_to_variable = { which = td_after value = total_development }
    if = { limit = { NOT = { check_variable = { which = td_after which = td_before } } } # td_after < td_before
        ... something was released ... }
    else = { ... nothing releasable → fallback ... }
}
```
`export_to_variable = { which = <var> value = <token> }` writes a numeric game value into
a scope variable. Verified value tokens include `total_development` (11 vanilla uses);
`num_of_cities` is a valid *trigger* but was **not** seen as an export `value` — prefer
`total_development`. Exact equality holds when nothing changed, so the `>=` compare is a
reliable "did nothing happen" test even though dev can be fractional.

### Global once-per-period timer — NEVER self-refire an event
**This caused the worst bug in this project.** Do not build a timer from an event that
re-schedules itself:
```
# BROKEN - do not do this:
province_event = {
    id = atools.1
    hidden = yes  is_triggered_only = yes
    immediate = { province_event = { id = atools.1 days = 30 } ... }   # re-arms ITSELF
}
```
An event fired from **inside another event** stores its firing context, so each tick
**nests inside the previous one** and the chain never unwinds. It is serialised into the
save on whatever scope it runs on, growing one level per firing.

Measured in a real 1444 game at 1590: the hub province had reached **5,007,426 bytes**
(median province: **4,042**) holding **1,840 nested scope blocks, 511 tabs deep**. At
roughly 2 stack frames per level that is ~3,680 frames — and the game died with
`EXCEPTION_STACK_OVERFLOW` at a measured **3,701-3,703 frames**, reproducibly, about
every **146 game years**, no matter what the mod's own logic was doing at the time.
Diagnostic tells: the frame count is *constant* across crashes (stack exhaustion, not
data), and **vanilla loads the same save fine** — only because vanilla has no such event
defined and discards the pending chain.

**Correct pattern** — use the engine's periodic hook, which starts a FRESH scope each
time. `on_monthly_pulse` fires once *per country*, so gate it to a single country to get
exactly one global run per month:
```
on_monthly_pulse = {
    if = {
        limit = { owns = 1 }          # only the country owning the hub province
        1 = {
            change_variable = { which = atools_months value = 1 }
            ...
        }
    }
}
```
Other hooks: `on_yearly_pulse`, `on_bi_yearly_pulse`, `on_thri_yearly_pulse`,
`on_four_year_pulse`, `on_five_year_pulse`. `check-mod.sh` now fails the build if any
event schedules its own id.

### Variables & the hub
Variables attach to a scope. We keep global counters on **province 1** as the "hub":
- Write from anywhere: `1 = { set_variable = { which = X value = N } }`.
- Compare two variables: `check_variable = { which = A which = B }` (A >= B).
- **Display in UI/loc**: `[1.X.GetValue]` (this is how vanilla shows province-1 vars).
  Whole numbers render clean; may show decimals otherwise.

### Logging / debugging
- `log = "text [This.GetName] [Root.GetName] [GetYear]"` writes to `game.log`. Scope
  **name** commands work in logs.
- **`.GetValue` (variable display) does NOT work in `log`** and causes
  `EXCEPTION_STACK_OVERFLOW`. Only use `.GetValue` in loc/UI.
- "Did this search find anything" probe: `clear_global_event_target = T` before a
  `save_global_event_target_as = T`; `Trying to remove undefined event target: T` in
  `error.log` means the search found nobody that pass. Counts per name localize the bug.

## 4. Crash cases & gotchas (symptom → cause → fix)

| Symptom | Cause | Fix |
|---|---|---|
| `ACCESS_VIOLATION` at load/render, no parse error | `corneredTileSpriteType` (e.g. `gfx_message_bg`) used as a windowType `backGround` | `backGround=""`; draw bg as a **child** `guiButtonType`/`iconType` `quadTextureSprite` with explicit `size` |
| `STACK_OVERFLOW` in `RtlCreateUnicodeString` | a variable `.GetValue` inside a `log` string | remove it; log names only, or show the value in UI |
| Search silently finds nobody | `total_development = PREV` (doesn't resolve) | save candidate as event target, compare to `event_target:X` |
| Neighbour search always false | hand-rolled `any_owned_province/any_neighbor_province/owner` border test | use `is_neighbor_of = event_target:X` |
| Panel button barely visible | animated button sprites render translucent at rest (`GFX_button_150_24`, `GFX_button_60_29`, `button_*_animated.dds`) | use a solid `textSpriteType`, e.g. `button_type_8` (189x31, the province view's own button) |
| Panel centres on the province UI, not screen | `Orientation="CENTER"` is parent-relative; province view is docked lower-left | keep `CENTER` + `position = (-halfSize) + (screenCentre − provinceWindowCentre)`; calibrated `{886,-461}`-ish at 2560×1440; resolution-specific |
| Loc string renders blank; `error.log` full of `Unknown text property 'GetValue]'` | **two or more `[x.y.GetValue]` in ONE loc string.** The parser mis-terminates the first bracket when another follows. Measured: 9,261 errors from three status lines in one run; vanilla uses this form exactly **once** in the entire game | **one scope command per loc string** - split each value into its own `custom_text_box`. `check-mod.sh` now fails on 2+ per string |
| `.yml` changes don't show | missing BOM | write UTF-8 with BOM |
| GUI changes don't apply without restart | modded-GUI hot-reload is unreliable | restart; there is no good workaround |
| Two nations trade the same province back and forth every run | a transfer that flips which of the pair is the extreme target. Taking from a neighbour only slightly bigger makes the DONOR the new weakest, so the next run reverses it | give the beneficiary a time-limited cooldown flag (`set_country_flag` + `had_country_flag = { flag = X days = 3650 }`) and exclude recently-boosted nations from being donors. Breaks the cycle without skipping either nation |
| Tool never targets / never gives to a vassal | `is_subject = no` on the candidate/recipient finder silently excludes ALL subjects — a huge vassal can't be picked as #1, and no one can cede to any vassal | drop `is_subject = no` if subjects should be eligible; empty `{}` limit → use `always = yes` |
| Loop body never runs (a log ABOVE the loop fires, nothing inside does) | a trigger in the `limit` is invalid **for that scope** and silently returns false, so the limit is false for everything. Seen: `capital_scope = { exists = yes }` — `exists` is a COUNTRY trigger, meaningless in a province scope | use a scope-appropriate trigger (`num_of_cities = 1`). Put traces INSIDE the loop, not just above it |
| Effect picks a target then does nothing, every run forever ("stuck") | **eligibility test and action filter disagree.** We picked the weakest neighbour bordering *any* of the giver's cities, but only ceded *non-capital* provinces — so a small nation whose only bordering province was its capital chose a receiver it could never hand anything to. This bit us twice (first with no border test at all, then with the capital mismatch) | keep the "can I actually do this?" trigger **in exact sync** with the action's own `limit`; add a last-resort relaxation so the effect can never wedge on one target |

**Known VANILLA crash (not ours):** `EXCEPTION_STACK_OVERFLOW` during observer play with
error.log spam of `Undefined event target: claims_province` and the loc `Too long has
[claims_province.Owner.GetUsableName] threatened our borders! … claim on
[claims_province.GetName]!`. Cause: vanilla's "historical claim" random event
(`events/RandomEvents.txt` + `generic_events_l_english.yml`) renders with
`claims_province` unset, and vanilla's `[…GetUsableName]` recurses on the undefined
scope. We don't touch claims/that event/loc — confirmed not our code. Do NOT patch it
(would require overriding a vanilla loc key / event file → breaks mod compatibility).
Intermittent; reload and continue. Our heavy map mutation may raise its frequency.

**Vanilla log noise to ignore** (not mod bugs): `Synthetics has no primary culture/
religion` (hidden Synthetic Dawn tag), `AST … no default sub-unit` (Astrakhan),
`economic_ideas … wrong scope`, `Undefined event target: EmperorOfChina` (no MoH DLC).

## 5. Useful sprites (no custom art needed)
- Solid text button: `button_type_8` (189×31), `button_type_4`.
- Checkbox (on/off frames): `GFX_checkbox` (4 frames; frame 2 = ticked).
- Close button: `GFX_button_close`.
- Translucent panel bg: `gfx_transp_black_50` (resizable corneredTile, ~50% black) as a
  child `quadTextureSprite` with `size`.
- Province-view tab: `GFX_province_tab_button` (198×46, 2 frames).
