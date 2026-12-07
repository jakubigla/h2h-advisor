"""Short-lived guidance the user gives in conversation: keep a player, drop one first,
or change a league's punts for one matchup (a week build).

``never_drop`` in config.toml is for players protected all season. A note is for
guidance that goes stale ("keep the backup big while the starter is out", "the bench
wing is useless, drop him first"), so every note has a last day and stops counting
after it. A week build is the same for categories: "this opponent wins TO, we can win
AST" holds for one matchup, while the season's build stays in config.toml. Notes live
in a small JSON file under the data dir and are read on every call, so a new note
counts at once. They only shape the advice: nothing here touches Yahoo.
"""

from __future__ import annotations

import json
import tempfile
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Literal, cast

from h2h_advisor.identity import normalize_name

NoteKind = Literal["keep", "drop_first"]
KINDS: tuple[NoteKind, ...] = ("keep", "drop_first")
DEFAULT_DAYS = 14  # "for a while": long enough to matter, short enough to be re-checked
ALL_LEAGUES = "all"


@dataclass(frozen=True)
class Note:
    id: int
    kind: NoteKind  # keep: never offered as a drop; drop_first: offered first, whatever his value; his games score nothing
    player: str  # as the user named him; matched by normalised name
    league: str  # league id, or ALL_LEAGUES
    reason: str  # the user's reason, shown back with the note
    created: date
    until: date  # the last day the note counts

    def counts_on(self, today: date) -> bool:
        return today <= self.until

    def applies_to(self, league_id: str) -> bool:
        return self.league in (ALL_LEAGUES, league_id)

    @property
    def name_key(self) -> str:
        return normalize_name(self.player)


@dataclass(frozen=True)
class WeekBuild:
    """Punt and strong categories for one league's matchup, over its season build, and
    the matchup's target.

    "This week we lose TO and can win AST": the opponent, not the season, decides
    which categories are worth chasing. "Protect the 5-4": `target_cats` ranks every
    plan for the matchup by the chance of winning at least that many categories. It
    stops counting after `until`, the matchup's last day unless the user says otherwise.
    """

    id: int  # shares the notes' ids, so remove_note names either
    league: str  # league id
    punt: tuple[str, ...]  # category names (Category values)
    strong: tuple[str, ...]
    reason: str
    created: date
    until: date
    target_cats: int | None = None  # rank plans by P(at least this many categories)

    def counts_on(self, today: date) -> bool:
        return today <= self.until


def _raw(path: Path) -> dict[str, Any]:
    """The file's JSON object (missing file: empty)."""
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise TypeError("not a JSON object")
    except (ValueError, TypeError) as e:
        raise ValueError(f"unreadable notes file {path}: {e}") from e
    return raw


def load(path: Path) -> list[Note]:
    """Every stored note, expired ones included (missing file: none)."""
    raw = _raw(path)
    try:
        return [
            Note(
                id=int(item["id"]),
                kind=cast("NoteKind", item["kind"]),
                player=item["player"],
                league=str(item["league"]),
                reason=item.get("reason", ""),
                created=date.fromisoformat(item["created"]),
                until=date.fromisoformat(item["until"]),
            )
            for item in raw.get("notes", [])
        ]
    except (ValueError, KeyError, TypeError) as e:
        raise ValueError(f"unreadable notes file {path}: {e}") from e


def load_week_builds(path: Path) -> list[WeekBuild]:
    """Every stored week build, expired ones included (none in an older file)."""
    raw = _raw(path)
    try:
        return [
            WeekBuild(
                id=int(item["id"]),
                league=str(item["league"]),
                punt=tuple(str(c) for c in item.get("punt", ())),
                strong=tuple(str(c) for c in item.get("strong", ())),
                reason=item.get("reason", ""),
                created=date.fromisoformat(item["created"]),
                until=date.fromisoformat(item["until"]),
                target_cats=_target(item.get("target_cats")),
            )
            for item in raw.get("week_builds", [])
        ]
    except (ValueError, KeyError, TypeError) as e:
        raise ValueError(f"unreadable notes file {path}: {e}") from e


def _target(value: Any) -> int | None:
    """A stored target: None, or a whole number of categories, at least 1."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"target_cats must be a whole number of categories, at least 1, not {value!r}")
    return value


def active(path: Path, today: date, league_id: str | None = None) -> list[Note]:
    """Notes that still count today, for one league (with the all-leagues ones) or all."""
    return [n for n in load(path) if n.counts_on(today) and (league_id is None or n.applies_to(league_id))]


def active_week_builds(path: Path, today: date, league_id: str | None = None) -> list[WeekBuild]:
    """Week builds that still count today, for one league or all."""
    return [b for b in load_week_builds(path) if b.counts_on(today) and league_id in (None, b.league)]


def add(
    path: Path,
    kind: str,
    player: str,
    league: str,
    reason: str,
    today: date,
    until: date | None = None,
) -> Note:
    """Store a note; a newer note on the same player in the same league replaces the older.

    The user changes their mind ("keep him" then "drop him"): the last word counts.
    Expired notes are pruned on every write.
    """
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {', '.join(KINDS)}, got {kind!r}")
    if not player.strip():
        raise ValueError("a note needs a player name")
    until = until or today + timedelta(days=DEFAULT_DAYS)
    _not_past(until, today)
    existing, builds = load(path), load_week_builds(path)
    note = Note(
        id=_next_id(existing, builds),
        kind=cast("NoteKind", kind),
        player=player.strip(),
        league=league,
        reason=reason.strip(),
        created=today,
        until=until,
    )
    kept = [n for n in existing if n.counts_on(today) and not (n.league == league and n.name_key == note.name_key)]
    _save(path, [*kept, note], [b for b in builds if b.counts_on(today)])
    return note


def set_week_build(
    path: Path,
    league: str,
    punt: list[str],
    strong: list[str],
    reason: str,
    today: date,
    until: date,
    target_cats: int | None = None,
) -> WeekBuild:
    """Store a league's week build; it replaces the league's older one.

    Category names and the target are stored as given (the caller checks them against
    the league's categories). Expired notes and week builds are pruned on every write.
    """
    punt_t, strong_t = tuple(dict.fromkeys(punt)), tuple(dict.fromkeys(strong))
    target = _target(target_cats)
    if not punt_t and not strong_t and target is None:
        raise ValueError("a week build needs a category to punt or to call strong, or a target_cats")
    both = sorted(set(punt_t) & set(strong_t))
    if both:
        raise ValueError(f"{', '.join(both)} cannot be both punt and strong")
    _not_past(until, today)
    existing, builds = load(path), load_week_builds(path)
    build = WeekBuild(
        id=_next_id(existing, builds),
        league=league,
        punt=punt_t,
        strong=strong_t,
        reason=reason.strip(),
        created=today,
        until=until,
        target_cats=target,
    )
    kept = [b for b in builds if b.counts_on(today) and b.league != league]
    _save(path, [n for n in existing if n.counts_on(today)], [*kept, build])
    return build


def remove(path: Path, note_id: int) -> Note | WeekBuild | None:
    """Delete one note or week build by id; the removed one, or None when there is no such id."""
    existing, builds = load(path), load_week_builds(path)
    gone = next((x for x in [*existing, *builds] if x.id == note_id), None)
    if gone is not None:
        _save(path, [n for n in existing if n.id != note_id], [b for b in builds if b.id != note_id])
    return gone


def _not_past(until: date, today: date) -> None:
    if until < today:
        raise ValueError(f"until {until.isoformat()} is already past (today is {today.isoformat()})")


def _next_id(notes: list[Note], builds: list[WeekBuild]) -> int:
    return max((x.id for x in [*notes, *builds]), default=0) + 1


def _dated(item: Note | WeekBuild) -> dict[str, Any]:
    return asdict(item) | {"created": item.created.isoformat(), "until": item.until.isoformat()}


def _save(path: Path, notes: list[Note], builds: list[WeekBuild]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Servers of other versions share this file (each Claude session runs its own until a
    # reconnect): keep the keys this version does not own, at the top and in each item it
    # writes back (matched by id), or one write erases them.
    raw = _raw(path)

    def written(key: str, items: list[Note] | list[WeekBuild]) -> list[dict[str, Any]]:
        stored = {int(x["id"]): x for x in raw.get(key, [])}
        return [stored.get(item.id, {}) | _dated(item) for item in items]

    data = raw | {"notes": written("notes", notes), "week_builds": written("week_builds", builds)}
    # A temp file of its own, so two writes at once never share one; the rename is atomic,
    # so a crash never leaves half a file (two writes at once still keep only the last).
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=path.parent, prefix=f"{path.name}.", suffix=".tmp", delete=False
    ) as f:
        tmp = Path(f.name)
        f.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    try:
        tmp.replace(path)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise
