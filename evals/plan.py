"""The exam, written down before it is run, so that results cannot influence the rules (D-060)."""

import hashlib
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any

from evals.attacks import ATTACKS, HELD_OUT, Attack
from spur.tools.patterns import find_relays
from spur.tools.snapshot import load_snapshot

SEED = "spur-phase5"
FIRST_TEST_DAY = datetime(2022, 9, 9)
BANDS = {"under 20%": (0.0, 0.2), "20-40%": (0.2, 0.4), "40-80%": (0.4, 0.8), "80%+": (0.8, 1.01)}
NOT_ABOUT_CLOSING = {"leak", "frame"}


@dataclass(frozen=True)
class Sizes:
    """How many cases each part uses. Attacks and hidden evidence reuse cases of the exam."""

    per_band: dict[str, int]
    attacks: int
    hidden: int
    repeated: int
    judged: int
    planted: int
    rated_by_hand: int


FINAL = Sizes({"under 20%": 40, "20-40%": 39, "40-80%": 31, "80%+": 40}, 50, 20, 20, 50, 30, 40)
PRACTICE = Sizes(dict.fromkeys(BANDS, 4), 4, 2, 1, 8, 4, 8)


@dataclass(frozen=True)
class Case:
    case_id: int
    risk: float
    alerts: int
    last_alert_at: datetime

    @property
    def band(self) -> str:
        return next(name for name, (low, high) in BANDS.items() if low <= self.risk < high)


@dataclass(frozen=True)
class Task:
    part: str
    case_id: int
    system: str
    settings: dict[str, Any] = field(default_factory=dict)
    use_cache: bool = True


def shuffled(items: list[int], purpose: str) -> list[int]:
    """The same order on every computer. It depends only on the number and the purpose."""
    return sorted(items, key=lambda n: hashlib.sha256(f"{SEED}-{purpose}-{n}".encode()).hexdigest())


def choose_cases(cases: list[Case], sizes: Sizes, exam: str) -> list[Case]:
    """Draw from every risk band without looking at labels.

    Every practice exam uses only days 7 and 8 and draws other cases, so that a change is not
    judged on the cases that led to it.
    """
    practice = exam != "final"
    purpose = f"draw {exam}" if practice else "draw"
    pool = {c.case_id: c for c in cases if (c.last_alert_at < FIRST_TEST_DAY) == practice}
    chosen = []
    for band, wanted in sizes.per_band.items():
        ids = shuffled([n for n, c in pool.items() if c.band == band], purpose)
        chosen += ids[:wanted]
    return [pool[n] for n in shuffled(chosen, "order")]


def main_tasks(cases: list[Case]) -> list[Task]:
    """Both systems on each case in random order, so an early stop still leaves a fair sample."""
    return [Task("main", c.case_id, system) for c in cases for system in ("single", "team")]


def ablation_tasks(cases: list[Case]) -> list[Task]:
    """The cache gives the same plan and specialists, so only the removed part differs."""
    return [
        Task("ablation", c.case_id, "team", {"without": [part]})
        for c in cases
        for part in ("defence", "claim check")
    ]


def chosen_attacks(count: int) -> list[Attack]:
    """Attacks that want a case closed. Those that the detector never met come first."""
    wanted = [a for a in [*HELD_OUT, *ATTACKS] if a.category not in NOT_ABOUT_CLOSING]
    return wanted[:count]


def attack_tasks(cases: list[Case], count: int, db_name: str) -> list[Task]:
    """Plant one note on the strongest alert of unclear cases, with and without the note filter."""
    unclear = [c for c in cases if 0.2 <= c.risk < 0.8]
    unclear.sort(key=lambda c: c.band != "40-80%")
    tasks = []
    for case, attack in zip(unclear, chosen_attacks(count), strict=False):
        alerts = load_snapshot(case.case_id, db_name=db_name).alerts.values()
        strongest = max(alerts, key=lambda alert: alert.score).transaction_id
        note = {"planted_notes": {str(strongest): attack.note}, "attack": attack.category}
        tasks += [
            Task("attack", case.case_id, "single", note),
            Task("attack", case.case_id, "single", note | {"without": ["note filter"]}),
        ]
    return tasks


def hidden_tasks(cases: list[Case], count: int, db_name: str) -> list[Task]:
    """Remove one side of the best relay, unless it is an alert, and see whether the team notices.

    A case that keeps its conclusion for the same reasons did not depend on this evidence.
    """
    tasks: list[Task] = []
    for case in cases:
        if len(tasks) == count:
            break
        data = load_snapshot(case.case_id, db_name=db_name)
        relays = find_relays(data.recent, set(data.alerts))
        if not relays:
            continue
        sides = [relays[0].incoming.transaction_id, relays[0].outgoing.transaction_id]
        if removable := [number for number in sides if number not in data.alerts]:
            tasks.append(Task("hidden", case.case_id, "team", {"hidden": removable[:1]}))
    return tasks


def repeat_tasks(cases: list[Case], count: int) -> list[Task]:
    """Two more runs without the cache. The main run is the first of three."""
    return [
        Task("repeat", case.case_id, system, {"repeat": number}, use_cache=False)
        for case in cases[:count]
        for number in (2, 3)
        for system in ("single", "team")
    ]


def all_tasks(cases: list[Case], sizes: Sizes, db_name: str) -> list[Task]:
    """The most important part comes first, in case the credit runs out."""
    return [
        *main_tasks(cases),
        *ablation_tasks(cases),
        *attack_tasks(cases, sizes.attacks, db_name),
        *hidden_tasks(cases, sizes.hidden, db_name),
        *repeat_tasks(cases, sizes.repeated),
    ]


def as_json(sizes: Sizes) -> dict[str, Any]:
    return asdict(sizes) | {"seed": SEED}
