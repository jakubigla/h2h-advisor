# Reading a dated plan (`plan_adds`)

The search is the tool's job; yours is to read it with the user's eyes and say what it means.
Adds are use-it-or-lose-it each week, so a throwaway drop (a bench player who would not have
started, below replacement level) is free: moves that use several adds are normal, and
streaming means the day's best player, then a swap for whoever fits the next days. Check
the plan against the lineup before presenting it:
- Open starting slots on a day with games (`starters per day` below the active slots) mean a
  player who plays that day should be coming in; if the plan leaves one open, say so and ask
  `plan_adds` again rather than accepting it.
- A player added for a single day should be dropped after that day, not carried; a plan that
  holds one add all week while a better Fri/Sun fit exists is a worse plan.
- A streamer may also be swapped on a day he still plays, when the newcomer fits the chase
  categories better (a C's REB and BLK over a SF's PTS and TPM). The planner takes such a swap
  on any clear gain, since the add would otherwise be lost: `drop_days_given_up` on a streamer
  is the price, already counted in `gain`.
- A player who just returned from injury (`Off Inj`, `Q`) may not play: name that risk.
- Say why each move is dated when it is: the drop plays until then, or the add's first game.

Chain the adds across the days left. The planner already chains (it can drop an earlier
planned add once his games are played), and in a categories league it maximises expected
categories, so a matchup that is already won still gets moves for the categories in play.
Present the chain day by day: Fri's add, then Sat's or Sun's swap, each add dropped once his
games are played and replaced by whoever fits the next days. Name how many adds the chain uses
and how many stay unused, and say why when a day has no worthwhile swap. A chain that leaves
adds unused with open slots on days with games is the same fault as an open slot.
Drops in a chain are throwaways or players the user noted `drop_first`; a player the user said
to keep is never one once noted. If the user names a keep or a drop in conversation, `add_note`
first, then call `plan_adds` so the plan follows it.

Each move has `on` (the first day it counts), `make_on` (the day to make it: `on`, or the day
before where lineup changes count from tomorrow), `usable_days` (games the add gives you from `on`),
`drop_days_given_up` (what you lose by dropping him that day) and `gain` (what it added when
picked, in the plan's `objective` units: expected categories in this week's chase categories in a
`categories` plan, so the gains can add up to more than `expected_cats_won` rises, though a plan
never lowers it (`expected_cats_won` is never below `base_expected_cats`); win-probability points
in a `one_win` plan, with a conceded punt held at its current chance, so the gains can add up to
more than `matchup_win_prob` rises; a plan never lowers the real chance). Present them in `make_on` order: "Today: ...", "Sat: ...". Say what
today's moves are first; later ones are to prepare and may change as injuries and rest days
move. `claim: true` means the add is on waivers now: bid (FAB) or claim now, since it must be in
before `waiver_clear` whatever `make_on` says. The claim releases the drop when it processes, which
is why it is dated `waiver_clear`. `if_free: true` means he is on waivers until `waiver_clear` and the
plan adds him later, as a free agent, if no team claims him: a claim now would release the drop on
`waiver_clear` and lose his games before `on`. Write it "<make_on>: add X if he is still free (on
waivers, clears <waiver_clear>)" and say another team may claim him first. The plan picks one only
when it beats the sure claim by the minimum gain, but its totals and later moves count him as added:
if he is claimed, call `plan_adds` again for the days left.
Past Sunday nothing is reliable (next week's schedule may not be set).
