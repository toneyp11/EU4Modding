# AutomationTools mod — architecture & state

A toggleable **automation tools** panel for EU4, usable in **observer mode**. The
province view is just a launch point; the panel is conceptually a standalone global UI.

## How to use in-game
Enable the mod (dev playset) → start a game → observer mode → click any land province →
click **"Automation"** (above the Buildings panel) → the centered tools panel opens.

## Layered design (UI vs backend)

The mod is split into two layers that talk ONLY through a small contract, so either
side can be rewritten without breaking the other.

```
UI LAYER (presentation + input)                 BACKEND LAYER (logic)
  interface/provinceview.gui   ── layout          common/on_actions/*  ── startup + state init
  common/custom_gui/*          ── bindings         events/*             ── timer / dispatcher
  localisation/*               ── text             common/scripted_effects/* ── tool logic
        │                                                   ▲
        └───────────── UI <-> BACKEND CONTRACT ─────────────┘
                 (global flags + province-1 hub variables)
```

- **UI layer** only reads/writes contract flags & hub vars. It contains no game
  logic and never calls backend effects. Redesign the panel = touch only the `.gui`,
  `custom_gui`, and `localisation` — the backend is untouched.
- **Backend layer** only reads/writes contract flags & hub vars. It never references
  GUI element names. Change the logic = touch only `scripted_effects`/`events`/`on_actions`.

## The contract (the ONLY coupling between layers)
Defined and documented in `common/on_actions/atools_on_actions.txt`:

| Name | Kind | Direction |
|---|---|---|
| `atools_panel_open` | global flag | UI-only (panel visibility) |
| `atools_cede_enabled` | global flag | UI writes → backend reads |
| `atools_cede_interval` | hub var (prov 1) | UI writes → backend reads (months, ≥1) |
| `atools_cede_count` | hub var (prov 1) | backend writes → UI reads (display) |

Backend-internal (NOT part of the contract; UI must not touch): `atools_months`,
`atools_timer_started`, `atools_have_top`, `atools_have_receiver`, and the event
targets `atools_top_nation` / `atools_receiver`.

## File map
```
AutomationTools/
  descriptor.mod
  interface/provinceview.gui              UI: vanilla copy + injected panel & launcher button
  common/custom_gui/automation_tools.txt  UI: element bindings (flags/vars only)
  localisation/atools_l_english.yml       UI: text (UTF-8 + BOM!)
  common/on_actions/atools_on_actions.txt BACKEND: startup + THE CONTRACT header
  events/atools_events.txt                BACKEND: atools.1 monthly timer / dispatcher
  common/scripted_effects/atools_scripted_effects.txt  BACKEND: tool logic (the cede effect)
```
`interface/provinceview.gui` is a verbatim 1.37.5 vanilla copy with our elements
injected (`.gui` don't merge). See only our edits: `bash scripts/gui-diff.sh provinceview.gui`.

## Runtime flow
`on_startup` (once, flag-guarded) inits hub vars + fires `atools.1` on province 1.
`atools.1` re-fires every ~30 days; each tick it increments `atools_months`, and if
`atools_cede_enabled` and `atools_months >= atools_cede_interval`, it resets and calls
`atools_cede_effect`.

## Tool: Auto-cede from #1 nation (anti-snowball) — WORKING
Every `atools_cede_interval` months the largest-development nation cedes one border
province to a weak neighbour. Selection is by development **bracket** (threshold ladder),
not exact rank — if several nations share the top/bottom bracket, one is chosen at random.
Thresholds are tunable at the top of `atools_scripted_effects.txt`.

Reliability lessons baked in (do not "simplify" away):
- Guarded with **global flags**, not `exists = event_target:X` (which returns false
  even when the target is saved).
- Biggest/weakest found via **numeric threshold ladders** + `any_country`/
  `random_country`, not mid-iteration `event_target`/`PREV` comparisons (don't resolve).
- **No `log` with scope commands** (`.GetName`/`.GetValue` in a log crashes).

## Tool: Unify the world — WORKING

Drives the map towards a single surviving nation. Each interval the world's exact
least-developed country loses ONE province to a **random** adjacent nation.

Three deliberate departures from every other tool here — do not "fix" them:

- **No `is_capital` guard.** The capital is a legal target, so a nation can be taken
  to zero provinces and cease to exist. That is the point: with capitals protected the
  map floors out at a few hundred one-province minors and never converges.
- **Receiver is RANDOM, not weakest.** The shrink and absorb both pick the weakest
  recipient, which makes their outcome deterministic. Here `random_neighbor_province`
  picks among the adjacent foreign owners so no two runs play out the same way.
- **No anti-oscillation cooldown.** Unnecessary — this tool only ever moves land *away*
  from the weakest nation, never toward it, so it cannot trade a province with itself.

**It fights the grow tool head-on.** Grow feeds the weakest nation; unify dismantles
the same nation. Running both produces churn, not convergence — turn grow (and normally
the shrink) off when driving the map to one survivor. The tools are independent
toggles precisely so this is the operator's choice.

**A nation that borders nobody has its land released instead.** An island, or a minor
ringed by uncolonised wilderness, has no neighbour to hand a province to. Rather than
skip it (which made islands immune and stalled the map short of a single survivor) the
province is given to *nobody* — it goes back to being unowned, which in EU4 is the same
state as uncolonised. The nation shrinks and, on its last province, ceases to exist.

There is consequently **no pre-filter** on the target search any more: every nation is
actionable, so the running minimum never has to pass over anyone, and no interval is
burned on a nation that cannot be acted on.

**Ranking is on EFFECTIVE development: a nation's own plus every subject's.** Unions,
vassals, marches, tributaries and colonial nations all count toward their master. A
master's own development figure excludes its subjects entirely, so ranking on it alone
produces absurd targets — Great Britain measured as the weakest nation in the world at
1695 on 15 development while controlling 1,286 of colonies, and a senior partner with a
large personal union is the same bug in a different shape.

**Ranking and eligibility are separate questions**, and only colonial nations answer
both the same way:

| subject type | counts toward master | targetable itself | reachable via route 3 |
|---|---|---|---|
| colonial nation | yes | **no** | yes |
| union / vassal / march / tributary | yes | **yes** | no |

A junior partner is a real nation holding real land: it shields its senior from being
picked, but nothing shields it. Route 3 is deliberately *not* extended to it — draining
a union partner on its senior's behalf would be double jeopardy when that partner is
already ranked and shrunk on its own account. So a master can hide behind a big subject
indefinitely, and that is not a stall: the subject is ground down every interval, and
once it is gone the master's effective development falls to its own and it becomes
targetable. Convergence simply routes through the subject first.

The comparison has to happen inside one scope — `check_variable` has no `who` form
anywhere in vanilla, so a variable cannot be read across scopes. `export_to_variable =
{ … who = X }` reads a game *value* from another scope, and `change_variable = { which =
A which = B }` adds one local variable to another, so each candidate computes both its
own effective development and the incumbent's in its own scope and compares them there.

**None of this touches the leaderboard**, which still credits colonial nations only. A
union partner is a subject here and a nation in its own right when scores are totted up.

**Colonial nations are not independent nations.** They are skipped by the target
search (`is_colonial_nation = no`) and lose land only when their *overlord* is the
weakest nation in the world — route 3 then re-points the target at one of the master's
colonial nations. Targeting them directly is unwinnable: a colonial nation is
continuously refilled by its parent, because vanilla EU4 hands the parent's every new
colony in that region straight to it. Measured on the Thirteen Colonies, weakest in the
world for a decade: 1675–80 it lost provinces 926 and 2539 to the land-release route,
then 1680–85 it gained 928 and 2533 fresh from GBR *and 2539 back again* after GBR
recolonised the tile we had just cleared — 9 → 8 → 11 provinces while being targeted
every interval. The structural cases only get worse (a colonial nation holding all of
Australia sits at the bottom of the ranking forever).

Routes 1 and 2 live in `atools_unify_take_effect` precisely so route 3 can re-run them
against a colonial nation without a second copy. `atools_unify_weakest` holds whoever
the running minimum chose, so the skip flag still lands on that nation and not on a
colonial nation route 3 re-pointed at.

**Colonies count as provinces here.** Both routes deliberately omit an `is_city`
guard. A nation is not finished until its *last* province is gone, and an unsettled
colony is still a province. Portugal proved the point: reduced to one city plus three
Caribbean colonies, it was acted on once, lost the city, then was skipped every
interval with three provinces still in hand. This is the one place the mod does not
protect colonial growth — the absorb tool still does, via `is_colony = no`.

> **Mechanism: `decolonize`, released in TWO PHASES.** `add_colonysize = -1000` was the
> first attempt and is proven not to work on a settled city (192 attempts, 0 successes);
> `decolonize` was found in the engine's script-token table and does work. But releasing
> in the same tick as the building strip crashed the game: the engine recomputes a
> province's garrison only when it next ticks, so the land came off the map still carrying
> its garrison, and the engine kept ticking garrison decay on a province with no owner
> (crash save, 4 Dec: five ownerless garrisons, Sassari and Orosei at non-round values —
> still decaying). Testing the garrison in that same tick is useless for the same reason:
> the reading is stale, and that guard once blocked every release (2,473 skips, zero
> releases).
>
> So route 2 **arms** a province — strips it, flags it `atools_pending_release`, leaves it
> owned — and `atools_unify_release_pending_effect`, which runs at the top of every unify
> interval, **releases** it later once `garrison = 1` on the still-owned province reads
> false. It re-strips every sweep (the owner may rebuild) and gives up after 12 sweeps,
> leaving the tile owned, which is safe. Log markers: `unify D` armed, `unify R` released,
> `unify X` abandoned, `unify Y: DECOLONISE-UNSUPPORTED` the engine refused (latches and
> disables the route until the next load).
>
> **Capitals need one more step.** Vanilla's `capital_city` static modifier gives every
> capital `fort_level = 1` — a fort that is not a building, so the strip cannot remove it
> and a capital's garrison never drains. Castile, an island nation, lost five provinces
> in five intervals and then sat on its capital Bastia forever, skipped every interval
> with `unify S`. An armed capital therefore gets `atools_dismantled_capital_fort`
> (`fort_level = -1`, in `common/event_modifiers/`), which lands it on fort level 0 like
> any fortless province. It is applied only to capitals so no fort level can go below
> zero, and removed before the province is released or abandoned. Unproven — vanilla
> never lowers `fort_level` — but the drain guard still holds if it fails: the capital is
> abandoned and stays owned, which is today's behaviour.

An earlier version crossed open water instead, walking land → sea → land up to six
tiles. It was removed: it never fired once in a full test game (0 sea-hop traces across
64 cedes), and handing an island province to a nation an ocean away was the wrong
outcome anyway.

Structure mirrors the grow tool: `atools_unify_attempt_effect` (running minimum,
skip-flag on failure) wrapped by `atools_unify_effect`, which retries up to three
candidates before bumping `atools_unify_fail_count`. The inner
`random_neighbor_province` limit is kept **character-identical** to the outer
`any_neighbor_province` test, so a province that qualified can never fail to produce
a receiver — the mismatch that wedged the shrink three times.

## Tool: Split unstable #1 — WORKING

Each interval, find the world's most-developed nation and check its **stability**:

| Stability | Outcome |
|---|---|
| 0 or below | always shatters |
| 1 | 1% chance per interval |
| 2 | 0.1% chance per interval |
| 3 or above | never |

Shattering is `release_all_possible_countries` followed by `grant_independence` on the
newly created subjects only — the same mechanism the shrink tool uses as its primary
route, shared via `atools_stab_break_effect` so all three bands run identical code.

`stability = N` reads as ">= N", so each band's `NOT { stability = N }`, reached only
after the earlier bands failed, isolates exactly one value.

> **The 0.1% band is two nested integer rolls (1% of 10%), not `chance = 0.1`.** Vanilla
> never uses a fractional `random = { chance = }` anywhere — every decimal that greps as
> "chance" is a modifier name like `colonist_placement_chance` — and the smallest roll it
> does use is `1`. A fractional chance would most likely truncate to zero and silently
> disable the band.

**Order matters and is the literal rule:** find the #1 *first*, then test its stability.
This is NOT "the largest unstable nation" — filtering candidates by stability during the
search picks a different and far more frequently firing target.

Reuses the shrink's `atools_td_before` / `atools_td_after` snapshot variables
deliberately: EU4 has no `clear_variable`, so every distinct name persists in the save
forever, and this tool targets the same nation. Dispatched AFTER the shrink, so if the
shrink already released from this nation this month there is nothing left to free and
this records a no-op rather than double-dipping.

## Read-outs (uniform across all six tools)

Every tool reports the same trio in the panel: **interval / done / fail**, backed by
`atools_<tool>_interval`, `atools_<tool>_count` and `atools_<tool>_fail_count` on the hub.
`done` counts successful actions, `fail` counts runs that fired but achieved nothing.

Read `fail` per tool — it does not mean the same thing everywhere:

- **shrink / grow / unify** — a climbing fail count is a real signal worth investigating
  (no eligible target could be found for several attempts).
- **convert / absorb** — a climbing fail count is the EXPECTED steady state. It means
  the map has homogenised, or there are no cut-off provinces left. Nothing is wrong.

**Adding a counter later needs a migration block** in `on_startup`. The one-time init
is guarded by `atools_timer_started` and runs once per game, so a variable added in a
later version would never exist in a save started before it. Each batch of new
variables gets its own guard flag (`atools_counters_v2`, …).

## Interval units

**All tool intervals are in MONTHS.** Shrink, grow, absorb and unify all cycle
1 → 6 → 12 → 24; convert cycles 12 → 24 → 60 → 120 because it was deliberately
specified as the slow, long-drift tool. Each tool has its own elapsed-month counter
(`atools_*_months`) so the cadences stay independent.

## Adding a new tool (pattern that preserves the split)
1. **Contract**: pick a new flag `atools_<tool>_enabled` (and any vars); add them to the
   contract header in `on_actions` and init defaults there.
2. **UI**: add a `scripted = yes` element in `provinceview.gui`, a `custom_button` in
   `custom_gui` that only toggles the flag, and loc keys. No logic.
3. **Backend**: write `atools_<tool>_effect` in `scripted_effects`, and add an
   `if enabled … call it` block to the `atools.1` timer.
4. `bash scripts/check-mod.sh` → restart to test.
