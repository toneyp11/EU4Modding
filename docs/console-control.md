# Driving the tools from the console (no panel)

`interface/*.gui` files **replace wholesale** in EU4, so a map mod that ships its own
`provinceview.gui` collides with ours and load order decides the winner. Voltaire's
Nightmare ships one differing from vanilla by ~1,300 lines, so:

- **AutomationTools last** — our panel works, but that mod's province view reverts to
  vanilla plus our injection, losing its UI changes.
- **The map mod last** — its UI is intact and **our panel does not exist**.

The second is usually the better trade, and the tools are fully usable without the panel.

## Turning tools on and off

These are plain global flags, so the console reaches them with no code on our side:

```
set_flag atools_cede_enabled       clr_flag atools_cede_enabled      # shrink largest
set_flag atools_grow_enabled       clr_flag atools_grow_enabled      # grow weakest
set_flag atools_unify_enabled      clr_flag atools_unify_enabled     # unify world
set_flag atools_absorb_enabled     clr_flag atools_absorb_enabled    # absorb exclaves
set_flag atools_convert_enabled    clr_flag atools_convert_enabled   # religion/culture
set_flag atools_stab_enabled       clr_flag atools_stab_enabled      # split unstable #1
```

Nothing is on by default, so a fresh game does nothing until you set a flag.

## Cadence

Intervals are hub **variables**, and the console cannot set a variable — so without the
panel they would sit at the `on_startup` defaults (12 months; convert 60) forever.

```
set_flag atools_fast     # everything monthly, convert every 12 months
clr_flag atools_fast     # release it; the panel takes over again where one exists
```

While the flag is set the tick rewrites the intervals every month, so it also overrides
the panel. Clear it to hand control back.

## Checking it is working

There is no UI to read, so use the log (`scripts/read-logs.sh`, or grep `game.log`):

| Trace | Meaning |
|---|---|
| `ATOOLS unify: start` … `done` | the tool ran this interval |
| `unify A` → `B`/`C` | weakest found, province ceded to a neighbour |
| `unify A` → `D`/`E` | no neighbour, land released to nobody |
| `unify P` → `F` | a colonial parent was held at its last province; its colony was drained instead |
| `unify Y` | **`decolonize` refused** — the land-release route is disabled for this session |
| `unify Z` | the interval achieved nothing |
| `ATOOLS stab A1`/`A2` | a stability-1 or stability-2 roll actually hit |

Counters still accumulate on province 1 and are readable in a save
(`atools_unify_count`, `atools_cede_fail_count`, …) even with no panel to show them.
