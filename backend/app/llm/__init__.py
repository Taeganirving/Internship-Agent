import os
import re
from typing import Literal, Protocol

import httpx
from pydantic import BaseModel, ConfigDict, Field

from ..scoring import OTHER_SKILLS, RuleScorer, mentions
from .prompts import facts, profile_summary, prompt

Kind = Literal["resume_bullets", "cover_letter"]


class Structured(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", str_strip_whitespace=True,
                              str_min_length=1)


class Analysis(Structured):
    fit_score: int = Field(ge=0, le=100)
    verdict: Literal["strong", "plausible", "stretch", "skip"]
    why_it_fits: list[str]
    why_it_might_not: list[str]
    missing_skills: list[str]
    eligibility_flags: list[str]


class Draft(Structured):
    text: str
    source_facts: list[str] = Field(min_length=1)


class Provider(Protocol):
    name: str
    model: str

    async def analyze(self, listing, profile_summary) -> Analysis: ...
    async def draft(self, listing, profile_summary, kind: Kind) -> Draft: ...


class RulesProvider:
    name = "rules"
    model = "RuleScorer"

    async def analyze(self, listing, profile_summary):
        match = RuleScorer().score(*(listing[k] or "" for k in
                                     ("title", "company", "location", "description")))
        score = listing["match_score"]
        if score is None or not 0 <= score <= 100:
            score = match.match_score
        verdict = ("strong" if score >= 80 else "plausible" if score >= 60
                   else "stretch" if score >= 40 else "skip")
        gaps = listing["missing_skills"] if listing["explanation"] else match.missing_skills
        return Analysis(fit_score=score, verdict=verdict,
                        why_it_fits=[listing["explanation"] or match.explanation],
                        why_it_might_not=[f"Check requirement for {s}" for s in gaps],
                        missing_skills=gaps, eligibility_flags=["Verify eligibility manually."])

    async def draft(self, listing, profile_summary, kind: Kind):
        p = profile_summary
        skills = mentions(f"{listing['title']} {listing['description']}", p["skills"])
        skills = skills or p["skills"][:3]
        role = p["experience_titles"][0]
        if kind == "resume_bullets":
            return Draft(text=f"- Experience as {role}\n- Skills include {', '.join(skills)}",
                         source_facts=[role, *skills])
        return Draft(
            text=f"Dear hiring team,\n\nI am pursuing a {p['degree']} and expect to graduate "
                 f"in {p['graduation']}. I would bring experience as a {role} and skills "
                 f"including {', '.join(skills)} to your team. Thank you for considering me.",
            source_facts=[p["degree"], p["graduation"], role, *skills])


class JsonProvider:
    def __init__(self, model, transport):
        self.model = model
        self.transport = transport

    async def generate(self, body, headers=None):
        async with httpx.AsyncClient(transport=self.transport, timeout=30, trust_env=False) as client:
            response = await client.post(self.url, json=body, headers=headers)
            response.raise_for_status()
            return response.json()

    async def analyze(self, listing, profile_summary):
        raw = await self.request(prompt(listing, profile_summary, Analysis))
        return Analysis.model_validate_json(raw)

    async def draft(self, listing, profile_summary, kind: Kind):
        raw = await self.request(prompt(listing, profile_summary, Draft, kind))
        draft = Draft.model_validate_json(raw)
        if set(draft.source_facts).difference(facts(profile_summary)):
            raise ValueError("Unknown source fact")
        return draft


class GeminiProvider(JsonProvider):
    name = "gemini"

    def __init__(self, model, key, transport):
        super().__init__(model, transport)
        self._key = key
        self.url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

    async def request(self, message):
        data = await self.generate({
            "contents": [{"parts": [{"text": message}]}],
            "generationConfig": {"responseMimeType": "application/json"},
        }, {"x-goog-api-key": self._key})
        parts = data["candidates"][0]["content"]["parts"]
        return "".join(part["text"] for part in parts)


class OllamaProvider(JsonProvider):
    name = "ollama"

    def __init__(self, model, base, transport):
        super().__init__(model, transport)
        self.url = base + "/api/chat"

    async def request(self, message):
        data = await self.generate({
            "model": self.model, "format": "json", "stream": False,
            "messages": [{"role": "user", "content": message}],
        })
        return data["message"]["content"]


def get_provider(transport=None) -> tuple[Provider, str | None]:
    name = os.getenv("LLM_PROVIDER", "gemini").strip().lower()
    if name == "rules":
        return RulesProvider(), None
    if name == "gemini":
        key = os.getenv("GEMINI_API_KEY", "").strip()
        model = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip()
        if not key:
            return RulesProvider(), "missing_key"
        if re.fullmatch(r"[\w.-]+", model):
            return GeminiProvider(model, key, transport), None
    elif name == "ollama":
        base = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")
        model = os.getenv("OLLAMA_MODEL", "llama3.1").strip()
        if model.lower().endswith(("-cloud", ":cloud", ":cloud-latest")):
            return RulesProvider(), "invalid_config"
        if model and re.fullmatch(r"https?://(localhost|127\.0\.0\.1|\[::1\])(:\d{1,5})?", base):
            return OllamaProvider(model, base, transport), None
    else:
        return RulesProvider(), "invalid_provider"
    return RulesProvider(), "invalid_config"


def threshold():
    try:
        value = int(os.getenv("LLM_ANALYZE_THRESHOLD", "50"))
        return value if 0 <= value <= 100 else 50
    except ValueError:
        return 50


async def run(selection, listing, kind=None):
    provider, reason = selection
    summary = profile_summary()
    rules = RulesProvider()

    async def invoke(active):
        if kind:
            return await active.draft(listing, summary, kind)
        return await active.analyze(listing, summary)

    if not kind:
        baseline = await invoke(rules)
        if baseline.fit_score < threshold():
            return baseline, rules, "below_threshold"
        if provider.name == "rules":
            return baseline, rules, reason
    try:
        return await invoke(provider), provider, reason
    except httpx.TimeoutException:
        reason = "timeout"
    except (ValueError, KeyError, IndexError, TypeError):
        reason = "invalid_output"
    except Exception:
        # Provider exceptions may carry credentials. Expose only a fixed category.
        reason = "provider_error"
    return (await invoke(rules) if kind else baseline), rules, reason


def warnings_for(draft, kind):
    skills = profile_summary()["skills"]
    flagged = [s for s in mentions(draft.text, (*OTHER_SKILLS, *skills)) if s not in skills]
    warnings = ["Unverified skills"] if flagged else []
    if kind == "cover_letter":
        for mark, label in [("—", "em dash"), (":", "colon")]:
            if mark in draft.text:
                warnings.append(f"Remove {label}")
    return {"flagged_skills": flagged, "warnings": warnings}
