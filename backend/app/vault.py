"""Private, single-user answers. No model or logging dependencies."""
import os
from datetime import date
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator

LIMIT = 5 * 1024 * 1024
PRIVATE = "Prefer not to say"
Choice = Literal["", "Yes", "No"]


class Answers(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, str_max_length=500)
    first_name: str = ""
    last_name: str = ""
    email: str = ""
    phone: str = ""
    city: str = ""
    state: str = ""
    linkedin_url: str = ""
    github_url: str = ""
    portfolio_url: str = ""
    school: str = ""
    degree: str = ""
    graduation_date: str = ""
    work_authorization: Choice = ""
    sponsorship_needed: Choice = ""
    willing_to_relocate: Choice = ""
    earliest_start_date: str = ""
    gender: str = PRIVATE
    race_ethnicity: str = PRIVATE
    veteran_status: str = PRIVATE
    disability_status: str = PRIVATE

    @field_validator("graduation_date", "earliest_start_date")
    @classmethod
    def calendar(cls, value):
        return date.fromisoformat(value).isoformat() if value else ""


def resume_path(db):
    path = Path(db.execute("PRAGMA database_list").fetchone()["file"])
    return path.with_name(path.name + ".resume.pdf")


def read(db):
    row = db.execute("SELECT answers FROM answer_vault WHERE id=1").fetchone()
    try:
        answers = Answers.model_validate_json(row[0]) if row else Answers()
    except (TypeError, ValueError):
        raise HTTPException(503, "Saved answers unreadable. Restore a backup or clear the vault.") from None
    return answers.model_dump()


def summary(db):
    answers = read(db)
    path = resume_path(db)
    return dict(answers={k: bool(v) for k, v in answers.items()}, completed=sum(map(bool, answers.values())),
                total=len(answers), resume=path.is_file() and not path.is_symlink())


async def upload(request, db):
    if request.headers.get("content-type", "").lower() != "application/pdf":
        raise HTTPException(415, "Choose a PDF resume")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > LIMIT:
            raise HTTPException(413, "Maximum resume size is 5 MiB")
        data.extend(chunk)
    if not data.startswith(b"%PDF-") or not data.rstrip().endswith(b"%%EOF"):
        raise HTTPException(422, "Invalid PDF")
    path = resume_path(db)
    with NamedTemporaryFile(dir=path.parent, prefix=path.name, delete=False) as tmp:
        try:
            tmp.write(data)
            tmp.close()
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


GROUPS = {
    "contact": ("first_name", "last_name", "email", "phone", "city", "state"),
    "links": ("linkedin_url", "github_url", "portfolio_url"),
    "education": ("school", "degree", "graduation_date"),
    "work_authorization": ("work_authorization", "sponsorship_needed", "willing_to_relocate", "earliest_start_date"),
    "demographics": ("gender", "race_ethnicity", "veteran_status", "disability_status"),
}


class SaveAnswers(Answers):
    save_demographics: bool = Field(False, strict=True)


def save(db, item):
    changes = item.model_dump(exclude_unset=True, exclude={"save_demographics"})
    if not item.save_demographics and any(changes.get(k) not in (None, "", PRIVATE)
                                         for k in GROUPS["demographics"]):
        raise HTTPException(422, "Confirm saving demographic answers")
    merged = Answers(**(read(db) | changes))
    db.execute("INSERT OR REPLACE INTO answer_vault VALUES(1, ?)", (merged.model_dump_json(),))


def selected(db, categories):
    answers = read(db)
    return {key: answers[key] for group in categories for key in GROUPS.get(group, ())}
