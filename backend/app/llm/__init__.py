import json
import os
import re
from typing import Literal, Protocol

import httpx
from pydantic import BaseModel, ConfigDict, Field

from ..security import audit
from ..scoring import OTHER_SKILLS, RuleScorer, mentions
from .prompts import draft_label, facts, listing_context, profile_summary, prompt, suspicious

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
        return grounded_draft(listing, profile_summary, kind)


def grounded_draft(listing, profile_summary, kind):
    p = profile_summary
    skills = mentions(f"{listing['title']} {listing['description']}", p["skills"])
    skills = skills or p["skills"][:3]
    role = p["experience_titles"][0]
    if kind == "resume_bullets":
        return Draft(text=f"- Experience as {role}\n- Skills include {', '.join(skills)}",
                     source_facts=[role, *skills])
    context = listing_context(listing)
    title = draft_label(context["title"]) or "role"
    company = draft_label(context["company"]) or "your team"
    return Draft(
        text=f"Dear hiring team,\n\nI am interested in the {title} position at {company}. "
             f"I am pursuing a {p['degree']} and expect to graduate in {p['graduation']}. "
             f"I would bring experience as a {role} and skills "
             f"including {', '.join(skills)} to your team. Thank you for considering me.",
        source_facts=[p["degree"], p["graduation"], role, *skills])


RESPONSE_LIMIT = 256 * 1024


async def bounded_json(response):
    response.raise_for_status()
    if response.headers.get("content-encoding", "identity").lower() != "identity":
        raise ValueError("Unexpected encoding")
    body = bytearray()
    async for chunk in response.aiter_bytes():
        if len(body) + len(chunk) > RESPONSE_LIMIT:
            raise ValueError("Response too large")
        body.extend(chunk)
    return json.loads(body)


class JsonProvider:
    def __init__(self, model, transport):
        self.model = model
        self.transport = transport

    async def generate(self, body, headers=None):
        async with httpx.AsyncClient(transport=self.transport, timeout=30, trust_env=False) as client:
            async with client.stream("POST", self.url, json=body,
                                     headers={"Accept-Encoding": "identity", **(headers or {})}) as response:
                return await bounded_json(response)

    async def analyze(self, listing, profile_summary):
        baseline = await RulesProvider().analyze(listing, profile_summary)
        choices = baseline.model_dump(exclude={"fit_score", "verdict"})
        choices["why_it_fits"] += facts(profile_summary)
        raw = await self.request(prompt(listing, profile_summary, Analysis, choices=choices))
        if not isinstance(raw, str):
            raise ValueError("Expected JSON text")
        analysis = Analysis.model_validate_json(raw)
        for key, allowed in choices.items():
            values = getattr(analysis, key)
            if len(values) > 32 or set(values).difference(allowed):
                raise ValueError("Unsupported analysis")
        return analysis

    async def draft(self, listing, profile_summary, kind: Kind):
        template = grounded_draft(listing, profile_summary, kind)
        raw = await self.request(prompt(listing, profile_summary, Draft, kind, template.model_dump()))
        if not isinstance(raw, str):
            raise ValueError("Expected JSON text")
        draft = Draft.model_validate_json(raw)
        if len(draft.text) > 4000 or len(draft.source_facts) > 32 or warnings_for(draft, kind, listing)["blocked"]:
            raise ValueError("Unsupported draft")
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
        self.tags_url = base + "/api/tags"

    async def request(self, message):
        data = await self.generate({
            "model": self.model, "format": "json", "stream": False,
            "messages": [{"role": "user", "content": message}],
        })
        return data["message"]["content"]


def get_provider(transport=None) -> tuple[Provider, str | None]:
    name = os.getenv("LLM_PROVIDER", "rules").strip().lower()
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


async def status(provider, reason):
    if reason is not None:
        return dict(configured=False, state="not_configured", reachable=None,
                    model_available=None, ready=False)
    if provider.name != "ollama":
        return dict(configured=True, state="ready", reachable=None,
                    model_available=None, ready=True)
    try:
        async with httpx.AsyncClient(transport=provider.transport, timeout=1, trust_env=False) as client:
            async with client.stream("GET", provider.tags_url, headers={"Accept-Encoding": "identity"}) as response:
                models = (await bounded_json(response))["models"]
            if not isinstance(models, list) or any(
                    not isinstance(item, dict) or not isinstance(item.get("name"), str)
                    for item in models):
                raise ValueError
        def canonical(name):
            return name if ":" in name else name + ":latest"
        available = any(canonical(item["name"]) == canonical(provider.model) for item in models)
        if available:
            return dict(configured=True, state="ready", reachable=True,
                        model_available=True, ready=True, fallback=False, reason=None)
        return dict(configured=True, state="model_missing", reachable=True,
                    model_available=False, ready=False, fallback=True, reason="model_missing")
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return dict(configured=True, state="unreachable", reachable=False,
                    model_available=None, ready=False, fallback=True, reason="unreachable")


def threshold():
    try:
        value = int(os.getenv("LLM_ANALYZE_THRESHOLD", "50"))
        return value if 0 <= value <= 100 else 50
    except ValueError:
        return 50


async def run(selection, listing, kind=None, *, reserve):
    provider, reason = selection
    summary = profile_summary()
    rules = RulesProvider()

    if reason in ("invalid_config", "invalid_provider"):
        audit("configuration_error")

    async def invoke(active):
        audit("ai_use", provider=active.name, model=active.model, status="draft" if kind else "analyze")
        if kind:
            return await active.draft(listing, summary, kind)
        return await active.analyze(listing, summary)

    if not kind:
        baseline = await invoke(rules)
        if baseline.fit_score < threshold():
            return baseline, rules, "below_threshold"
        if provider.name == "rules":
            return baseline, rules, reason
    if provider.name != "rules":
        if any(suspicious(value) for value in listing_context(listing).values()):
            return (await invoke(rules) if kind else baseline), rules, "suspicious_listing"
        if provider.name == "gemini":
            reserve()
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


def warnings_for(draft, kind, listing):
    summary = profile_summary()
    skills = summary["skills"]
    flagged = [s for s in mentions(draft.text, (*OTHER_SKILLS, *skills)) if s not in skills]
    warnings = ["Unverified skills"] if flagged else []
    if kind == "cover_letter":
        for mark, label in [("—", "em dash"), (":", "colon")]:
            if mark in draft.text:
                warnings.append(f"Remove {label}")
    # Free prose cannot be verified just because it cites a real skill.
    template = grounded_draft(listing, summary, kind)
    known = set(facts(summary))
    plain = re.split(r"(?:, | and |\n- )", draft.text.removeprefix("- "))
    cited = set(draft.source_facts)
    supported = draft == template or (cited <= known and
                                      (cited == set(plain) or cited == {draft.text}))
    if not supported and not flagged:
        warnings.append("Unsupported claims. Use verified profile facts only.")
    return {"flagged_skills": flagged, "warnings": warnings, "blocked": bool(flagged or not supported)}
