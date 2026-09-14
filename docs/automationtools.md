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

**Islands reach the world by a sea hop.** EU4 counts strait crossings as neighbours,
so Britain/Japan/Ireland/Sicily were always ordinary targets — but a nation with no
land *or strait* border (Iceland, the Azores, remote ocean minors) failed
`any_neighbor_country` and was invisible to the tool. That made islands immune and
*asymmetric*: they could still receive across a strait, so they only ever grew. Worse,
once the map reduced to one contiguous nation plus islands, nobody passed the filter
and the tool stalled short of the single-survivor goal.

Route 2 fixes it: a coastal province's `any_neighbor_province` includes the adjacent
SEA tiles (vanilla explicitly writes `is_sea = no` to exclude them, which proves they
are returned), and those sea tiles have their own coastal neighbours. Walking
**land → sea → land** is a real across-the-water adjacency built purely from engine
primitives, so it holds on any map — no province ids, areas or regions.

The search **widens one sea tile at a time** — hop 1, then 2, up to 6 — and stops the
moment a nation is found. Route 1 (direct land border) is tried first, so the normal
path costs nothing extra.

**Why 6 and not unlimited:** EU4 script has no loops, and a scripted effect cannot call
itself (effects are inlined at parse time, so self-reference expands forever). The
levels are therefore unrolled by a generator and 6 is a hard ceiling, not a preference.
It is a very long crossing — Iceland reaches Scotland or Norway in one hop.

**It is a GUIDED walk, not a random one.** At each step the limit asserts the remaining
path still exists (*"this sea tile has a sea neighbour that has a sea neighbour that
touches foreign land"*), so it can never wander into open ocean and dead-end while a
real route was available. A plain random walk would fail intermittently for no visible
reason. Each limit is character-identical to the matching clause of the test that
selected the previous step.

**Cost:** an unmatched test at depth N explores the sea graph to depth N, which is
exponential in N. The deep levels are only affordable *because* they are gated behind
the shallow ones failing — do not hoist them out of their guards. Traces are
`unify B2`…`unify B7`, one per hop level.

The country-scope pre-filter for route 2 cannot exclude the island's own far coast —
a country-scope limit has no way to refer to itself — so an island whose sea tiles only
lead home still qualifies and fails below. The skip flag and three-attempt retry absorb
that.

Structure mirrors the grow tool: `atools_unify_attempt_effect` (running minimum,
skip-flag on failure) wrapped by `atools_unify_effect`, which retries up to three
candidates before bumping `atools_unify_fail_count`. The inner
`random_neighbor_province` limit is kept **character-identical** to the outer
`any_neighbor_province` test, so a province that qualified can never fail to produce
a receiver — the mismatch that wedged the shrink three times.

## Tool: Split unstable #1 — WORKING

Each interval, find the world's most-developed nation and test it for NEGATIVE
stability (`NOT = { stability = 0 }` — `stability = N` reads as ">= N", so this is
strictly below zero; 76 vanilla uses of the idiom). If it is unstable it shatters:
`release_all_possible_countries` followed by `grant_independence` on the newly
created subjects only — the same mechanism the shrink tool uses as its primary route.

**Order matters and is the literal rule:** find the #1 *first*, then test stability.
This is NOT "the largest unstable nation" — filtering candidates by stability during
the search picks a different and far more frequently firing target. As written the
tool is dormant whenever the leader is stable, so its fail counter climbing is the
normal state, not a fault.

Reuses the shrink's `atools_td_before` / `atools_td_after` snapshot variables
deliberately: EU4 has no `clear_variable`, so every distinct name persists in the save
forever, and this tool targets the same nation. The two run sequentially inside one
monthly tick, so the values cannot interleave. It is dispatched AFTER the shrink, so
if the shrink already released from this nation this month there is simply nothing
left to free and this records a no-op rather than double-dipping.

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
