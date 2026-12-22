"""Fill controls conservatively. Only exact listbox options may be clicked."""
import asyncio
import re
from datetime import date

ALIASES = {
    "first_name": "first name|given name|firstname",
    "last_name": "last name|family name|surname|lastname",
    "full_name": "name|full name|your name|legal name",
    "email": "email|email address|e mail",
    "phone": "phone|phone number|mobile|mobile phone|telephone",
    "city": "city|current city|location city|"
        "what city do you currently live in|what is your current city",
    "state": "state|state province|"
        "current state|what state do you currently live in",
    "location": "location|current location|city state|city and state|"
        "where are you currently located|what is your current location",
    "linkedin_url": "linkedin|linked in|linkedin url|linkedin profile|linkedin profile url|linked in url|"
        "link to your linkedin profile",
    "github_url": "github|git hub|github url|git hub url|github profile|"
        "github profile url|link to your github profile",
    "portfolio_url": "portfolio|portfolio url|personal website|website|website url|"
        "link to your portfolio",
    "school": "school|university|school name|school university|college or university|"
        "school or university|university name|what school do you attend|what university do you attend|what college or university do you attend",
    "degree": "degree|degree type|"
        "what degree are you pursuing|what degree are you currently pursuing",
    "graduation_date": "graduation date|expected graduation date|date of graduation|"
        "anticipated graduation date|what is your expected graduation date|when do you expect to graduate",
    "graduation_month": "graduation month|expected graduation month|what month do you expect to graduate",
    "graduation_year": "graduation year|expected graduation year|"
        "anticipated graduation year|what year do you expect to graduate|what is your expected graduation year",
    "work_authorization": "work authorization|work authorization status|authorized to work|legally authorized to work|"
        "are you legally authorized to work in the united states of america",
    "sponsorship_needed": "sponsorship needed|sponsorship required|require sponsorship|visa sponsorship required|sponsorship|"
        "will you now or in the future require sponsorship for employment visa status e g h 1b visa status",
    "willing_to_relocate": "willing to relocate|are you willing to relocate|open to relocation|"
        "are you open to relocation|are you willing to relocate for this position",
    "earliest_start_date": "start date|earliest start date|available start date|when can you start|"
        "what is your earliest start date|when are you available to start",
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
 const combo = el.matches('[role="combobox" i],input[aria-autocomplete],input[aria-controls]');

 const labels = node => [...(node.labels || [])].map(l => {
   const copy = l.cloneNode(true);
   copy.querySelectorAll('input,select,textarea,button').forEach(c => c.remove());
   return copy.textContent;
 }).join(' ').trim();
 const text = el.getAttribute('aria-label') || (el.getAttribute('aria-labelledby') || '')
   .split(/\s+/).map(id => document.getElementById(id)?.innerText).join(' ').trim();
 const group = el.closest('fieldset,[role=radiogroup],.application-question,.field');
 const nearby = group?.querySelector('label,.application-label')?.innerText;
 const question = group?.querySelector('legend,.application-label')?.innerText || group?.getAttribute('aria-label');
 const choice = type === 'radio' || type === 'checkbox';
 const rect = el.getBoundingClientRect();
 let concealed = !!el.closest('[hidden],[inert],[aria-hidden="true" i]') ||
   rect.width < 3 || rect.height < 3 || rect.right <= 0 || rect.left >= innerWidth ||
   rect.bottom + scrollY <= 0;
 for (let n = el; n; n = n.parentElement) {
   const style = getComputedStyle(n);
   if (Number(style.opacity) < 0.1 || style.clipPath !== 'none' || style.clip !== 'auto' ||
       style.visibility !== 'visible' || style.pointerEvents === 'none') concealed = true;
 }
 return {type, question, aria:text, nearby, rawValue:el.getAttribute('value'),
   multiple: type === 'checkbox' && !!group && group.querySelectorAll('input[type=checkbox]').length > 1,
   concealed, id:el.id, nativeLabel:labels(el), placeholder:el.placeholder, name:el.name || el.id, label:choice ? question || text || labels(el) || nearby || '' :
   text || labels(el) || nearby || '', option:labels(el) || el.getAttribute("aria-label") || el.value,
   options:[...(el.options || [])].map(o => o.matches(':disabled,[hidden],optgroup[hidden] option') ? '' : o.label),
   combo, disabled:el.matches(':disabled') || !!el.closest('[aria-disabled=true i]') || el.indeterminate || el.readOnly || (combo && (
     !el.matches('input') || !['text','search','email','tel','url'].includes(type) ||
     !!el.value || !!el.closest('[aria-disabled="true" i]')))};
}"""
CAPTCHA = 'iframe[src*="captcha" i],iframe[title*="captcha" i],.g-recaptcha,.h-captcha,.cf-turnstile,[data-sitekey],input[name*="captcha" i]'
SAFE = {"text", "email", "url", "tel", "date", "month", "number", "textarea",
        "select-one", "radio", "checkbox", "file"}


# Resolve the relationship after typing. React Select can mount a portal and
# add aria-controls only while open. Never search unrelated lists.
EXACT_OPTION = r"""(el, value) => {
 const norm = text => text.trim().replace(/\s+/g, ' ').toLowerCase();
 if (!el.isConnected || el.value !== value || !norm(value) ||
     el.getAttribute('aria-expanded') === 'false') return null;
 const id = el.getAttribute('aria-controls') || el.getAttribute('aria-owns');
 const list = id && document.getElementById(id);
 if (!list || !list.matches('[role=listbox]')) return null;
 const visible = node => node.checkVisibility({opacityProperty:true, visibilityProperty:true}) &&
   node.getClientRects().length && !node.closest('[hidden],[inert],[aria-hidden=true]');
 const matches = [...list.querySelectorAll('[role=option]')].filter(node =>
   node.closest('[role=listbox]') === list && visible(node) && norm(node.innerText) === norm(value));
 if (matches.length !== 1) return null;
 const option = matches[0];
 const unsafe = 'button,a,label,input,textarea,select,summary,[role=button],[role=link],[disabled],[aria-disabled=true i]';
 if (!option.matches('div,li,span') || option.closest(unsafe) || option.querySelector(unsafe))
   return null;
 return option;
}"""


async def choose_option(page, el, value, origin, blocked):
    async def safe():
        captcha = await page.query_selector(CAPTCHA)
        return not captcha and not blocked() and page.url == origin

    if not await safe():
        return None
    selected = False
    try:
        await el.fill(value)
        for _ in range(12):
            await asyncio.sleep(0.05)
            if not await safe():
                break
            handle = await el.evaluate_handle(EXACT_OPTION, value)
            try:
                option = handle.as_element()
                if option and await safe():
                    await option.click(timeout=500)
                    selected = True
                    return value
            finally:
                await handle.dispose()
    finally:
        # Never erase a replacement value or interact after a guard trips.
        if not selected and await safe():
            # Playwright fill("") can send Delete. Use the native setter so
            # React also observes the change through the bubbling input event.
            await el.evaluate("""(el, value) => {
              if (!el.isConnected || el.value !== value || el.disabled || el.readOnly) return;
              Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(el, '');
              el.dispatchEvent(new Event('input', {bubbles:true}));
            }""", value)
    return None


def exact(text):
    return " ".join(text.split()).casefold()


BOOLEAN = {"work_authorization", "sponsorship_needed", "willing_to_relocate"}
CHECK_OPTIONS = BOOLEAN | {"gender", "race_ethnicity", "veteran_status", "disability_status", "degree"}


def checkbox_state(field, key, value):
    if key not in CHECK_OPTIONS or not exact(value):
        return None
    label = field.get("nativeLabel") or field.get("aria") or field["label"]
    if not label or (field.get("aria") and match(field["aria"]) != key
                     and exact(field["aria"]) != exact(label)):
        return None
    if match(label) == key:
        if field.get("nearby") and match(field["nearby"]) != key:
            return None
        if (key in BOOLEAN and value in ("Yes", "No") and not field.get("multiple")
                and exact(field.get("rawValue") or "on") in {"on", "yes", "true", "1"}):
            return value == "Yes"
    elif exact(label) == exact(value) and match(field.get("question") or field["name"]) == key:
        return True
    return None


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
                   if option and exact(option) == exact(value)]
        if len(indices) != 1:
            return None
        await el.select_option(index=indices[0])
        return field["options"][indices[0]]
    if kind == "checkbox":
        state = checkbox_state(field, key, value)
        if state is None:
            return None
        changed = await el.evaluate("""(el, state) => {
          if (!el.isConnected || el.type !== 'checkbox' || el.matches(':disabled') ||
              el.indeterminate) return false;
          if (el.checked !== state) {
            el.checked = state;
            for (const event of ['input','change']) el.dispatchEvent(new Event(event,{bubbles:true}));
          }
          return el.isConnected && el.checked === state;
        }""", state)
        return value if changed else None
    if kind == "radio":
        if not exact(value) or exact(field["option"]) != exact(value):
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


REVIEW_PROMPTS = {normalize(prompt): prompt for prompt in (
    "Why our company?", "Why do you want to work here?", "Why are you interested in this role?",
    "How did you hear about us?", "How did you hear about this job?",
    "How did you hear about this position?", "How did you hear about this opportunity?",
    "What is your major?", "Major", "Field of study", "Why relocate?",
    "What is your preferred location?", "Additional information", "Referral source",
    "Tell us about yourself", "What is your favorite programming language?",
)}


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
    # Emit only fixed copy, never arbitrary page text (including reflected answers).
    prompt = REVIEW_PROMPTS.get(normalize(label))
    if prompt:
        return f"Other question {index} - {prompt}"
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
    if answers.get("graduation_date"):
        values["graduation_month"] = date.fromisoformat(answers["graduation_date"]).strftime("%B")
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
        if (kind in SAFE or f.get("combo")) and not f["disabled"]:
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
        choice = kind in ("radio", "checkbox")
        if choice:
            identifiers.extend(f.get(k) or "" for k in ("question", "aria", "rawValue", "nearby"))
            if f.get("question") and match(f["question"]) != key:
                key = None
            if re.search(r"agree|consent|certif|attest|signature|terms|privacy|salary|compensation|acknowledge|"
                         r"accept|waiver|declar|opt.?in|subscribe|permission|confirm|legal(?!ly)",
                         " ".join(identifiers + [label]), re.I):
                key = None
        names = [match(re.sub(r"^_systemfield_", "", name)) for name in identifiers]
        if (any(name and name != key for name in names)
                or (not choice and f.get("nativeLabel") and match(f["nativeLabel"]) != key
                    and normalize(f["nativeLabel"]) not in ("attach", "upload"))
                or re.search(r"honeypot|honey.?pot|trap|leave.?blank|do.?not.?fill|fax|password|credit.?card|ssn|captcha",
                             " ".join(identifiers), re.I)
                or (kind == "file" and "resume" not in names)
                or (not choice and f.get("name") and key not in names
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
            answer = values.get(key)
            if key == "graduation_month" and answer and kind in ("number", "month"):
                answer = answers["graduation_date"][5:7] if kind == "number" else answers["graduation_date"]
            if f.get("combo"):
                value = None
                if not f["disabled"] and answer and key not in ("resume", "cover_letter"):
                    value = await choose_option(page, el, answer, origin, blocked)
            else:
                value = await enter(el, f, key, answer)
        except Exception:
            # Detached, invalid or unsupported controls need manual review.
            value = None
        if blocked() or page.url != origin:
            raise ValueError("Page changed during filling")
        if value:
            entered.append(dict(label=key.replace("_", " "), value=value))
            missing.pop(group, None)
            if kind == "radio":
                radios.add(group)
        else:
            nearby = f.get("nearby") or ""
            if not f["label"] and normalize(nearby) in REVIEW_PROMPTS:
                label = nearby
            missing[group] = label
    return dict(usable=usable, entered=entered, unanswered=list(missing.values()),
                captcha=captcha or bool(await page.query_selector(CAPTCHA)))
