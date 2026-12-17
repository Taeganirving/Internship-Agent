"""Pure scoring interface. No listing text leaves the process."""
import re
from dataclasses import dataclass
from typing import Protocol

from .profile import PROFILE, Profile

OTHER_SKILLS = ("Java", "Go", "Rust", "TypeScript", "React", "AWS", "Docker",
                "Kubernetes", "Linux", "Swift", "Kotlin", "Azure", "PostgreSQL",
                "Node.js", "Angular", "Ruby", "Scala", "Terraform", "R", "C")


@dataclass(frozen=True)
class Match:
    match_score: int
    explanation: str
    missing_skills: list[str]


class Scorer(Protocol):
    def score(self, title: str, company: str, location: str, description: str) -> Match: ...


def mentions(text, terms):
    return [term for term in terms if re.search(
        rf"(?<!\w){re.escape(term)}(?![\w+#])", text, re.I)]


GRADUATE = re.compile(
    r"\b(?:phd|doctoral|doctorate|master['’]?s|master of science|graduate[ -](?:students?|degree|program)|"
    r"(?<!\d )ms(?=\s+(?:degree|required|students?|program|in\b|or phd)|\s*[/,]|$))\b", re.I)
UNDERGRAD = re.compile(r"\b(?:bachelor(?:['’]?s)?|bs|ba|bsc|undergrad(?:uate)?s?)\b", re.I)


def graduate_only(title, description):
    # Board adapters may flatten HTML lists. Keep titles and sentences independent.
    for is_title, text in ((True, title), (False, description)):
        text = re.sub(r"\b(ph|[bm])\.([dsa])\b\.?", r"\1\2", text, flags=re.I)
        for part in re.split(r"[.!?;\n]", text):
            degree = GRADUATE.search(part)
            if not degree or UNDERGRAD.search(part):
                continue
            before, after = part[:degree.start()], part[degree.end():]
            if (re.search(r"\b(?:preferred(?: qualifications)?|optional|nice to have)[: -]*$", before, re.I)
                    or re.match(r"[ ,:-]*(?:degree\s+)?(?:(?:is|strongly)\s+)?"
                                r"(?:preferred|optional|a plus|nice to have|not required)\b", after, re.I)):
                continue
            if (is_title or re.search(r"\b(?:requires?|required|must|minimum|education|qualifications?|"
                                      r"pursuing|enrolled|seeking|working toward[s]?|only)\b", part, re.I)
                    or not before.strip(" -•:*")
                    or re.match(r"[ -]+(?:students?|candidates?|interns?|program|degree)\b", after, re.I)
                    or re.match(r"graduate[ -]student", degree.group(), re.I)):
                return True
    return False


class RuleScorer:
    def __init__(self, profile: Profile = PROFILE):
        self.profile = profile

    def score(self, title: str, company: str, location: str, description: str) -> Match:
        p = self.profile
        text = f"{title} {description}"
        local = mentions(location, p.locations)
        target = mentions(f"{company} {title} {description}", p.targets)
        junior = re.search(r"\b(intern(ship)?|junior|jr|entry[ -]level|new[ -]grad(uate)?)\b", text, re.I)
        senior = re.search(r"\b(senior|sr|principal|staff|lead)\b", title, re.I) or re.search(
            r"\b([5-9]|\d{2,})\+?\s*(years?|yrs?)\b", text, re.I)
        years = re.findall(r"\b20\d\d\b", " ".join(
            s for s in re.split(r"[.!?\n]", text) if re.search(r"grad|class of", s, re.I)))
        year = str(p.graduation.year)
        overlap = mentions(text, p.skills)
        missing = [s for s in mentions(text, OTHER_SKILLS) if s not in p.skills]
        components = [
            (25 if local else 0, "Seattle area" if local else "Seattle area unconfirmed"),
            (20 if target else 0, "Target role" if target else "Target role unclear"),
            (20 if junior else 0, "Early career" if junior else "No early-career signal"),
            (-40 if senior else 0, "Senior signal" if senior else "No senior signal"),
            (10 if year in years else -10 if years else 0,
             f"Graduation ({year}), listing mentions " + (", ".join(years) or "no cohort")),
            (min(25, 5 * len(overlap)), "Matching skills: " + (", ".join(overlap) or "none found")),
        ]
        if graduate_only(title, description):
            components.append((-10, "Graduate degree required or targeted"))
        raw = sum(points for points, _ in components)
        score = max(0, min(100, raw))
        explanation = ". ".join(f"{reason} ({points:+d})" for points, reason in components)
        gaps = ", ".join(missing) or "none detected"
        return Match(score, f"{explanation}. Potential gaps: {gaps}. Total {raw}, bounded to {score}/100.", missing)
