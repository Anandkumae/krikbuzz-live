import random
from dataclasses import dataclass
from typing import Protocol


class RandomSource(Protocol):
    def choices(
        self,
        population: list[str] | list[int],
        weights: list[float] | None = None,
        *,
        k: int = 1,
    ) -> list[str] | list[int]: ...

    def random(self) -> float: ...


@dataclass(frozen=True)
class DeliveryOutcome:
    batter_runs: int
    extras: int
    extra_type: str | None
    is_legal: bool
    is_wicket: bool
    dismissal_type: str | None
    strike_changed: bool

    @property
    def total_runs(self) -> int:
        return self.batter_runs + self.extras


DELIVERY_TYPES = ["normal", "wide", "no_ball", "bye", "leg_bye"]
DELIVERY_WEIGHTS = [0.92, 0.035, 0.02, 0.015, 0.01]
BATTER_RUNS = [0, 1, 2, 3, 4, 6]
BATTER_RUN_WEIGHTS = [0.31, 0.34, 0.12, 0.015, 0.15, 0.065]
EXTRA_RUNS = [1, 2, 3, 4]
EXTRA_RUN_WEIGHTS = [0.62, 0.23, 0.10, 0.05]


def _pick(rng: RandomSource, population: list[str] | list[int], weights: list[float] | None = None):
    return rng.choices(population, weights=weights, k=1)[0]


def _wicket(
    rng: RandomSource,
    *,
    probability: float,
    dismissal_types: list[str],
    weights: list[float] | None = None,
) -> str | None:
    if rng.random() >= probability:
        return None
    return str(_pick(rng, dismissal_types, weights))


def generate_delivery(rng: RandomSource | None = None) -> DeliveryOutcome:
    source = rng or random.Random()
    delivery_type = str(_pick(source, DELIVERY_TYPES, DELIVERY_WEIGHTS))

    if delivery_type == "wide":
        extras = int(_pick(source, EXTRA_RUNS, [0.78, 0.17, 0.04, 0.01]))
        dismissal = _wicket(
            source,
            probability=0.004,
            dismissal_types=["run_out", "stumped"],
            weights=[0.7, 0.3],
        )
        return DeliveryOutcome(0, extras, "wide", False, dismissal is not None, dismissal, (extras - 1) % 2 == 1)

    if delivery_type == "no_ball":
        batter_runs = int(_pick(source, BATTER_RUNS, BATTER_RUN_WEIGHTS))
        dismissal = _wicket(
            source,
            probability=0.002,
            dismissal_types=["run_out"],
        )
        if dismissal is not None and batter_runs > 3:
            batter_runs = 1
        return DeliveryOutcome(
            batter_runs,
            1,
            "no_ball",
            False,
            dismissal is not None,
            dismissal,
            batter_runs % 2 == 1,
        )

    if delivery_type in ("bye", "leg_bye"):
        extras = int(_pick(source, EXTRA_RUNS, EXTRA_RUN_WEIGHTS))
        dismissal = _wicket(
            source,
            probability=0.003,
            dismissal_types=["run_out"],
        )
        return DeliveryOutcome(
            0,
            extras,
            delivery_type,
            True,
            dismissal is not None,
            dismissal,
            extras % 2 == 1,
        )

    batter_runs = int(_pick(source, BATTER_RUNS, BATTER_RUN_WEIGHTS))
    dismissal = _wicket(
        source,
        probability=0.025,
        dismissal_types=["bowled", "caught", "lbw", "run_out", "stumped", "hit_wicket"],
        weights=[0.18, 0.36, 0.18, 0.12, 0.10, 0.06],
    )
    if dismissal is not None:
        batter_runs = min(batter_runs, 3) if dismissal == "run_out" else 0
    return DeliveryOutcome(
        batter_runs,
        0,
        None,
        True,
        dismissal is not None,
        dismissal,
        batter_runs % 2 == 1,
    )


def format_commentary(batter: str, outcome: DeliveryOutcome) -> str:
    if outcome.is_wicket:
        dismissal = (outcome.dismissal_type or "dismissed").replace("_", " ")
        return f"{batter} is out, {dismissal}."
    if outcome.extra_type == "wide":
        return f"Wide down the leg side; {outcome.total_runs} extra run(s)."
    if outcome.extra_type == "no_ball":
        return f"No-ball; {outcome.total_runs} run(s) added."
    if outcome.extra_type in ("bye", "leg_bye"):
        return f"{outcome.extras} {outcome.extra_type.replace('_', '-')} run(s)."
    if outcome.batter_runs == 4:
        return f"{batter} drives it to the boundary for four."
    if outcome.batter_runs == 6:
        return f"{batter} clears the boundary for six."
    if outcome.batter_runs == 0:
        return f"Dot ball to {batter}."
    return f"{batter} takes {outcome.batter_runs} run(s)."
