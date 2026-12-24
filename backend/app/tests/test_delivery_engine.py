import pytest

from app.simulator.delivery_engine import generate_delivery


class ScriptedRandom:
    def __init__(
        self,
        delivery_type: str,
        *,
        selected_value: int = 0,
        random_value: float = 1.0,
    ) -> None:
        self.delivery_type = delivery_type
        self.selected_value = selected_value
        self.random_value = random_value
        self.first_choice = True

    def choices(
        self,
        population: list[str] | list[int],
        weights: list[float] | None = None,
        *,
        k: int = 1,
    ) -> list[str] | list[int]:
        if weights is not None and len(weights) != len(population):
            raise ValueError("weights and population must have equal lengths")
        if self.first_choice:
            self.first_choice = False
            selected = self.delivery_type
        elif self.selected_value in population:
            selected = self.selected_value
        else:
            selected = population[0]
        return [selected for _ in range(k)]

    def random(self) -> float:
        return self.random_value


@pytest.mark.parametrize(
    ("delivery_type", "expected_extra_type", "expected_legal"),
    [
        ("wide", "wide", False),
        ("no_ball", "no_ball", False),
        ("bye", "bye", True),
        ("leg_bye", "leg_bye", True),
    ],
)
def test_extras_have_correct_legal_delivery_status(
    delivery_type: str,
    expected_extra_type: str,
    expected_legal: bool,
) -> None:
    outcome = generate_delivery(
        ScriptedRandom(delivery_type, selected_value=2)
    )

    assert outcome.extra_type == expected_extra_type
    assert outcome.is_legal is expected_legal
    assert outcome.total_runs == outcome.batter_runs + outcome.extras
    if delivery_type in ("bye", "leg_bye"):
        assert outcome.batter_runs == 0
        assert outcome.extras == 2


def test_wicket_uses_a_valid_dismissal_and_still_counts_legal_ball() -> None:
    outcome = generate_delivery(
        ScriptedRandom("normal", selected_value=0, random_value=0)
    )

    assert outcome.is_legal
    assert outcome.is_wicket
    assert outcome.dismissal_type in {
        "bowled",
        "caught",
        "lbw",
        "run_out",
        "stumped",
        "hit_wicket",
    }


@pytest.mark.parametrize(
    ("delivery_type", "valid_dismissals"),
    [
        ("wide", {"run_out", "stumped"}),
        ("no_ball", {"run_out"}),
    ],
)
def test_wide_and_no_ball_only_allow_valid_dismissals(
    delivery_type: str,
    valid_dismissals: set[str],
) -> None:
    outcome = generate_delivery(
        ScriptedRandom(delivery_type, selected_value=6, random_value=0)
    )

    assert outcome.is_wicket
    assert outcome.dismissal_type in valid_dismissals
    assert outcome.batter_runs <= 3


def test_normal_delivery_generates_four_and_six_as_batter_runs() -> None:
    four = generate_delivery(ScriptedRandom("normal", selected_value=4))
    six = generate_delivery(ScriptedRandom("normal", selected_value=6))

    assert four.batter_runs == four.total_runs == 4
    assert six.batter_runs == six.total_runs == 6
