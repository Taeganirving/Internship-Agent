# Internship Agent

This is my personal job-search tool. I graduate in December 2027 and want a Seattle software job by January 2028, ideally in aviation. It helps me find roles, decide which ones are worth my time, keep track of applications, and fill out forms faster.

It is built for one person: me. It is not a public website.

![Mock dashboard with two invented listings](docs/images/dashboard-demo.svg)

*Static illustration with fictional companies, scores and stages. No live screenshot was used.*

## Status and limitations

I built this for my own use only. It isn't hosted or built for other users. I handle LinkedIn and Indeed myself, and the app doesn't support bulk applications.

I'm still testing Apply on real employer forms. I may need to answer some questions or finish a form by hand. The app doesn't encrypt my saved answers or resume.

## What it does

- Checks public Greenhouse, Lever, and Ashby job boards for Seattle-area internships and entry-level software roles.
- Scores each job against my skills, target roles, location, and graduation date, and shows why.
- Hides jobs that require a PhD or master's degree from the main list. If I already tracked one, its history is still kept and marked as not eligible.
- Lets me add a job by hand or paste a public job link.
- Tracks saved, applied, interviewing, offer, and rejected jobs.
- Reminds me when an application has sat for a week with no update.
- Shows my January 2028 goal, application counts, and progress toward a $10,000 move fund.
- Can write a cover letter or resume bullets for a job. I still read and edit them before using them.

LinkedIn, Indeed, and IndeedJobs are links only. The app does not log in, scrape, or apply there. I open those myself.

## Run it on my computer

Use Python 3.12 from the project folder.

```sh
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install -r requirements.txt
APP_ENV=development python3 -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000 --no-proxy-headers
```

Then open `http://127.0.0.1:8000/`.

On Windows PowerShell, activate the environment with `.\.venv\Scripts\Activate.ps1`, set `$env:APP_ENV = "development"`, and run the same Uvicorn command with `python` instead of `python3`.

Development mode is only for my own computer. Never expose it through a tunnel, proxy, or public address.

## Daily use

1. Click **Discover jobs**. The background search shows boards completed, the current board, elapsed time, and errors. Reloading shows the same search. Clicking again does not start a second one.
2. Read the best matches. The score is a sorting tool, not proof that I qualify.
3. Click **Analyze** for a second opinion on fit. Use **Re-analyze** when I want a fresh answer instead of the saved one.
4. Save the jobs worth pursuing, then update their stage as things change.
5. Check reminders and follow up myself. The app does not send messages for me.

If a job is missing from two complete checks of its board, the app hides it as possibly closed and keeps its history. Failed or incomplete checks don’t count.

I can also run discovery from the command line.

```sh
python -m backend.app.discover
```

## Apply help

Apply opens a visible Chromium window on the computer running the app. I check the HTTPS address first. Outside the approved job boards, I have to trust that exact domain for this session.

Apply fills nothing by default. Each time, I choose which answers to fill and whether to attach my resume. Saving demographic answers and sharing them are separate choices. The dashboard masks saved and filled answers until I reveal them for 30 seconds. Deleting the vault also discards the open review.

Apply skips the cover letter unless I review and select the latest version. Outdated letters and unsupported claims are blocked.

**I review everything and press Submit myself.** The app never submits.

Sites may save answers or files before I submit. The dashboard explains blocked pages, site errors, untrusted redirects, missing forms, and timeouts. A CAPTCHA stops filling. If a screenshot fails, the form stays open for review.

To use Apply, install Chromium once after installing the Python packages:

```sh
playwright install chromium
```

Then add my answers and resume PDF in Settings. Those answers and the resume are private and are not encrypted by the app, so the computer and backups need protection.

## AI options

The app uses built-in rules by default, even if a Gemini key is present.

- **Gemini:** optional. Set `LLM_PROVIDER=gemini` and put `GEMINI_API_KEY` in the environment where the app runs. The daily limit is 50 attempts, including up to 10 uses of Re-analyze. It resets at midnight UTC.
- **Ollama:** optional and local. Set `LLM_PROVIDER=ollama`. The dashboard says whether Ollama is not set up, not reachable, missing the model, or ready.

If either service fails, the app uses rules and says so. Analyze retries after a failure. Re-analyze skips the saved answer but still respects the limits.

Gemini gets the job title, company, location, and description, plus a short summary of my skills, experience titles, degree, graduation date, and Seattle goal. It does not get my name, email, phone, address, full resume, saved Apply answers, or the job link. Google may review or reuse free-tier inputs, so I should keep private notes out of job descriptions.

## Keeping it private

For phone access, run it on my PC and share it only through Tailscale Serve. Never use Tailscale Funnel or make it public.

A login lasts up to seven days and expires after 24 hours without activity. Follow the [private setup guide](docs/deployment.md) and set these on the PC.

- `APP_ENV=production`
- `APP_COOKIE_SECURE=true`
- `APP_TRUSTED_HOSTS` set to the exact Serve hostname
- `APP_PASSWORD_HASH` generated with `python -m backend.app.auth hash-password`
- `APP_SESSION_SECRET` generated separately with `python -c "import secrets; print(secrets.token_urlsafe(48))"`
- `DATABASE_PATH` pointing to a database file in a private folder outside the project

Keep one app process running so the database and Apply browser stay in one place. Back up the SQLite database and resume PDF together. Anyone who gets those files may be able to read my saved answers, so backups belong in private, protected storage.

See [SECURITY.md](SECURITY.md) for how to report a vulnerability privately.

## Tests

```sh
python3 -m unittest discover -s tests -v
```

## If something looks wrong

- **Page will not load:** check that the Uvicorn window is still open and running on port 8000. Minimize it if needed; do not close it.
- **Health check fails:** `/health` now checks the database too. An unhealthy result means the app cannot use its database.
- **Discover seems slow:** watch the board count and current board. One bad board should show an error while the rest continue.
- **Analyze says rules or fallback:** check the provider name, Gemini key, or Ollama status, then use Re-analyze.
- **Apply fails:** read the reason shown. A CAPTCHA, custom form, or untrusted redirect means I should finish that application by hand.

## More detail

- [API details](docs/api.md)
- [Backup and restore](docs/runbooks/restore.md)

[Configuration reference](docs/configuration.md) · [Docker](docs/deployment.md#docker) supports dashboard/discovery only, requires production secrets and loopback-only publishing, and lacks Chromium for Apply.
