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

## Kill switch: disable the land-release route

```
set_flag atools_no_decolonize     # never decolonise; neighbourless nations are skipped
clr_flag atools_no_decolonize     # allow it again
```

`decolonize` appears in **no vanilla script file** — the token was found in the engine
binary — and it is the one thing common to every crash so far. Two crashes had causes
that were identified and fixed (a dangling `colonial_parent`, and ownerless forts); two
did not, and those two share a fault address, so they are the same code site.

Unlike `atools_decolonize_unsupported` (which the engine-support probe sets and
`on_startup` clears on every load), this flag is **not** cleared on load, so an
experiment survives a restart. Set it, play a long run, and if the crashes stop then
`decolonize` is confirmed.

Cost of leaving it on: a nation that borders nobody can no longer be shrunk at all, so
islands and wilderness-ringed minors become immortal and the map will not converge to a
single survivor.

## Kill switch: never destroy a nation

```
set_flag atools_no_delete     # grind nations down to one province, never past it
clr_flag atools_no_delete     # allow deletion again
```

Destroying a country is where the crashes cluster, and a country that has **changed
tag** looks worst: Sardinia, formerly CGL and with CGL still present as a 0-province
shell pointing back at it, crashed the game twice while being wound down. Every crash
in this project has been `wcsrchr` - a string lookup - which is consistent with name
resolution walking a tag chain.

This cannot be aimed at those nations specifically. `was_tag` needs a named tag and
there is no "was any tag" trigger, so the only generic guard is to stop taking the last
province from anyone.

**Cost:** nothing ever dies, so the map cannot converge on a single survivor. Use it to
get through a run, then clear it for the endgame.

Check it is in effect with `ATOOLS unify P` in the log - that trace now covers both a
held colonial parent and a held last province.

## Choosing which nation a tag loop settles on (VNLocFix)

VNLocFix stops formation loops by adding `NOT = { was_tag = <target> }` to every
formation decision, so a nation cannot re-form a tag it has previously held. Loops
stop; legitimate progression (Swabia then Germany later) still works, because the
guard only names the tag that decision forms.

A nation ALREADY caught in a loop has both tags in its history, so the guard freezes
it on whichever side it was on when the fix landed. Observed: Swabia had swapped 128
times and settled as SWA, with the Süddeutscher Bund then permanently blocked.

To move it to the other tag once:

```
set_flag vnfix_allow_reform     # formations may re-form a previously held tag
                                # ... wait for the decision to fire (AI checks yearly)
clr_flag vnfix_allow_reform     # locks it on the tag it is now on
```

Loops can resume while the flag is set, so clear it as soon as the formation happens.
Watch for the country changing name on the map, or check the save: the tag with
provinces is the live one.
