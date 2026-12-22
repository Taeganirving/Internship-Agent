from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class Profile:
    name: str = "Taegan"
    degree: str = "BS Computer Science, BYU-Idaho"
    graduation: date = date(2027, 12, 1)
    experience: tuple = ("SQL Teaching Assistant", "AI Knowledge Systems Lead",
                         "Financial Assistant")
    skills: tuple = ("Python", "JavaScript", "SQL", "C#", "C++", "HTML", "CSS",
                     "Git", "GitHub", "MySQL", "Pandas", "NumPy", "Polars")
    locations: tuple = ("Seattle", "Bellevue", "Redmond", "Kirkland", "Renton",
                        "Bothell", "Everett", "Tacoma", "Issaquah", "Sammamish")
    targets: tuple = ("software", "aviation software", "Amazon software",
                      "computer science", "CS", "developer", "programmer",
                      "backend", "frontend", "SDE", "SWE", "full stack")
    target_date: date = date(2028, 1, 1)
    move_fund_target_usd: int = 10000


PROFILE = Profile()
