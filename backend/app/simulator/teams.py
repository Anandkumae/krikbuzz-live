from dataclasses import dataclass


@dataclass(frozen=True)
class TeamRoster:
    name: str
    batters: tuple[str, ...]
    bowlers: tuple[str, ...]


TEAM_A = TeamRoster(
    name="Harbor City Falcons",
    batters=(
        "Aarav Mehta",
        "Kabir Shah",
        "Ishan Rao",
        "Dev Malhotra",
        "Rohan Iyer",
        "Nikhil Sen",
        "Arjun Bose",
        "Vikram Das",
        "Samar Gill",
        "Neel Khanna",
        "Kunal Roy",
    ),
    bowlers=("Yash Verma", "Manav Joshi", "Rehan Ali", "Om Kapoor", "Ritvik Nair"),
)
TEAM_B = TeamRoster(
    name="Highland Vale Strikers",
    batters=(
        "Mira Patel",
        "Tara Menon",
        "Anaya Kulkarni",
        "Leela Nambiar",
        "Zoya Fernandes",
        "Ira Choudhary",
        "Diya Bhat",
        "Naina Dutta",
        "Rhea Sethi",
        "Pia Thomas",
        "Sana Qureshi",
    ),
    bowlers=("Aditi Rao", "Kavya Pillai", "Myra Singh", "Avni Desai", "Esha Reddy"),
)
TEAMS = {TEAM_A.name: TEAM_A, TEAM_B.name: TEAM_B}
