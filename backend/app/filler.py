"""Conservative native form filling. No buttons, key presses or pointer actions."""
import re
from datetime import date

ALIASES = {
    "first_name": "first name|given name|firstname",
    "last_name": "last name|family name|surname|lastname",
    "full_name": "name|full name|your name|legal name",
    "email": "email|email address|e mail",
    "phone": "phone|phone number|mobile|mobile phone|telephone",
    "city": "city|current city|location city",
    "state": "state|state province",
    "location": "location|current location|city state|city and state",
    "linkedin_url": "linkedin|linked in|linkedin url|linkedin profile|linkedin profile url|linked in url",
    "github_url": "github|git hub|github url|git hub url|github profile",
    "portfolio_url": "portfolio|portfolio url|personal website|website|website url",
    "school": "school|university|school name|school university|college or university",
    "degree": "degree|degree type",
    "graduation_date": "graduation date|expected graduation date|date of graduation",
    "graduation_year": "graduation year|expected graduation year",
    "work_authorization": "work authorization|work authorization status|authorized to work|legally authorized to work",
    "sponsorship_needed": "sponsorship needed|sponsorship required|require sponsorship|visa sponsorship required|sponsorship",
    "willing_to_relocate": "willing to relocate|are you willing to relocate|open to relocation",
    "earliest_start_date": "start date|earliest start date|available start date|when can you start",
    "gender": "gender|gender identity",
    "race_ethnicity": "race ethnicity|race|ethnicity|race and ethnicity",
    "veteran_status": "veteran status|protected veteran status",
    "disability_status": "disability status|disability",
    "resume": "resume|attach resume|upload resume|resume cv|cv|resume file|upload your resume",
    "cover_letter": "cover letter|coverletter|paste your cover letter",
}
KEYS = {phrase: key for key, phrases in ALIASES.items() for phrase in phrases.split("|")}


def normalize(text):
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text.replace("LinkedIn", "Linkedin").replace("GitHub", "Github"))
    return " ".join(re.findall(r"\w+", text.lower().replace("_", " ").replace("é", "e")))


def match(text):
    name = re.sub(r" (required|optional)$", "", normalize(text))
    name = re.sub(r"^(job application|application|candidate|applicant|urls) ", "", name)
    if re.fullmatch(r"are you (legally )?authorized to work( in (the )?(us|usa|u s|united states))?", name):
        return "work_authorization"
    if re.fullmatch(r"(do|will) you (now or in the future )?(need|require) (visa |employment )?sponsorship( now or in the future| for employment visa status)?", name):
        return "sponsorship_needed"
    return KEYS.get(name)


# Inspect only metadata. Never pass the entire vault into the page.
META = r"""el => {
 const type = el.type;
 const labels = node => [...(node.labels || [])].map(l => {
   const copy = l.cloneNode(true);
   copy.querySelectorAll('input,select,textarea,button').forEach(c => c.remove());
   return copy.textContent;
 }).join(' ').trim();
 const text = el.getAttribute('aria-label') || (el.getAttribute('aria-labelledby') || '')
   .split(/\s+/).map(id => document.getElementById(id)?.innerText).join(' ').trim();
 const group = el.closest('fieldset,[role=radiogroup],.application-question,.field');
 const nearby = group?.querySelector('label,.application-label')?.innerText;
 const question = group?.querySelector('legend')?.innerText || group?.getAttribute('aria-label');
 const rect = el.getBoundingClientRect();
 let concealed = !!el.closest('[hidden],[inert],[aria-hidden="true" i]') ||
   rect.width < 3 || rect.height < 3 || rect.right <= 0 || rect.left >= innerWidth ||
   rect.bottom + scrollY <= 0;
 for (let n = el; n; n = n.parentElement) {
   const style = getComputedStyle(n);
   if (Number(style.opacity) < 0.1 || style.clipPath !== 'none' || style.clip !== 'auto' ||
       style.visibility !== 'visible' || style.pointerEvents === 'none') concealed = true;
 }
 return {type, concealed, id:el.id, nativeLabel:labels(el), placeholder:el.placeholder, name:el.name || el.id, label:type === 'radio' ? question || text || nearby || '' :
   text || labels(el) || nearby || '', option:labels(el) || el.getAttribute("aria-label") || el.value,
   options:[...(el.options || [])].map(o => o.disabled ? '' : o.label),
   disabled:el.disabled || el.readOnly || el.getAttribute("role") === "combobox"};
}"""
CAPTCHA = 'iframe[src*="captcha" i],iframe[title*="captcha" i],.g-recaptcha,.h-captcha,.cf-turnstile,[data-sitekey],input[name*="captcha" i]'
SAFE = {"text", "email", "url", "tel", "date", "month", "number", "textarea",
        "select-one", "radio", "file"}


async def enter(el, field, key, value):
    kind = field["type"]
    if kind not in SAFE or field["disabled"] or not value:
        return None
    if kind == "file":
        if key != "resume":
            return None
        await el.set_input_files({"name": "resume.pdf", "mimeType": "application/pdf", "buffer": value})
        return "resume.pdf"
    if key == "resume" or (key == "cover_letter" and kind != "textarea"):
        return None
    if kind == "select-one":
        indices = [i for i, option in enumerate(field["options"])
                   if option and option.strip().casefold() == value.strip().casefold()]
        if len(indices) != 1:
            return None
        await el.select_option(index=indices[0])
        return field["options"][indices[0]]
    if kind == "radio":
        if not normalize(value) or normalize(field["option"]) != normalize(value):
            return None
        await el.evaluate("""el => {
          if (el.type !== 'radio') throw Error();
          el.checked = true;
          for (const event of ['input','change']) el.dispatchEvent(new Event(event,{bubbles:true}));
        }""")
        return field["option"]
    if kind == "month":
        value = date.fromisoformat(value).strftime("%Y-%m")
    if kind == "textarea" and key != "cover_letter":
        return None
    await el.fill(value)
    return value


# Block native submission (including implicit Enter) while the filler owns the form.
# The listener is removed only when control passes back to the human.
GUARD = """() => {
 const stop = e => { e.preventDefault(); e.stopImmediatePropagation(); };
 window.addEventListener('submit', stop, {capture:true});
 return () => window.removeEventListener('submit', stop, {capture:true});
}"""


def review_label(label, index):
    key = match(label)
    if key:
        return key.replace("_", " ")
    for pattern, name in [(r"salary|pay|compensation", "Salary"),
                          (r"attest|certify|consent|agree|signature", "Legal attestation"),
                          (r"sponsor|visa", "Sponsorship"), (r"authoriz", "Work authorization"),
                          (r"gender|race|ethnic|veteran|disabilit", "Demographics")]:
        if re.search(pattern, label, re.I):
            return name
    return f"Other question {index} - check in browser"


async def fill(page, answers, resume=None, letter="", *, blocked=lambda: False):
    origin = page.url
    release = await page.evaluate_handle(GUARD)
    try:
        return await fill_controls(page, answers, resume, letter, origin, blocked)
    finally:
        await release.evaluate("release => release()")
        await release.dispose()


async def fill_controls(page, answers, resume, letter, origin, blocked):
    values = dict(answers, resume=resume, cover_letter=letter)
    for key, left, right, sep in (("full_name", "first_name", "last_name", " "),
                                  ("location", "city", "state", ", ")):
        if answers.get(left) and answers.get(right):
            values[key] = answers[left] + sep + answers[right]
    values["graduation_year"] = answers.get("graduation_date", "")[:4]
    entered, missing, radios = [], {}, set()
    controls = await page.query_selector_all("input:not([type=hidden]),textarea,select")
    if blocked() or page.url != origin:
        raise ValueError("Page changed before filling")
    usable = False
    captcha = False
    for i, el in enumerate(controls):
        if blocked() or page.url != origin:
            raise ValueError("Page changed during filling")
        if await page.query_selector(CAPTCHA):
            captcha = True
            break
        f = await el.evaluate(META)
        kind = f["type"]
        if kind in {"submit", "button", "reset", "image", "hidden"}:
            continue
        if kind != "file" and (f.get("concealed") or f.get("hidden") or not await el.is_visible()):
            continue
        if kind in SAFE and not f["disabled"]:
            usable = True
        label = f["label"] or f["name"] or f"Field {i+1}"
        group = (f["name"] or label) if kind == "radio" else i
        if group in radios:
            continue
        key = match(label)
        if not key and not f["label"]:
            key = match(re.sub(r"^_systemfield_", "", f["name"]))
        if not key and (not f["label"] or f["label"] in ("Yes", "No", "Attach", "Upload")):
            key = match(f["name"])
        # Reject conflicting identifiers and trap names even with a plausible aria label.
        identifiers = [f.get(k) or "" for k in ("name", "id", "placeholder", "nativeLabel")]
        if kind == "radio":
            identifiers.pop()
        names = [match(re.sub(r"^_systemfield_", "", name)) for name in identifiers]
        if (any(name and name != key for name in names)
                or (kind != "radio" and f.get("nativeLabel") and match(f["nativeLabel"]) != key
                    and normalize(f["nativeLabel"]) not in ("attach", "upload"))
                or re.search(r"honeypot|honey.?pot|trap|leave.?blank|do.?not.?fill|fax|password|credit.?card|ssn|captcha",
                             " ".join(identifiers), re.I)
                or (kind == "file" and "resume" not in names)
                or (kind != "radio" and f.get("name") and key not in names
                    and f.get("nativeLabel") == "")
                or (kind == "email" and key != "email")
                or (kind == "tel" and key != "phone")
                or (kind == "url" and key not in ("linkedin_url", "portfolio_url", "github_url"))):
            key = None
        if blocked() or page.url != origin:
            raise ValueError("Page changed during filling")
        if await page.query_selector(CAPTCHA):
            captcha = True
            break
        try:
            value = await enter(el, f, key, values.get(key))
        except Exception:
            # Detached, invalid or unsupported controls need manual review.
            value = None
        if value:
            entered.append(dict(label=key.replace("_", " "), value=value))
            missing.pop(group, None)
            if kind == "radio":
                radios.add(group)
        else:
            missing[group] = label
    return dict(usable=usable, entered=entered, unanswered=list(missing.values()),
                captcha=captcha or bool(await page.query_selector(CAPTCHA)))
