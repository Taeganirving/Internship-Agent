# Security

I built Internship Agent for my own use. It's a single-user tool, not a hosted or multi-user service. I don't offer hosted support.

## Keeping it private

Never deploy the app publicly. Development mode is only for my own computer. Never expose it through a tunnel, proxy, or public address.

For phone access, I run it on my PC and share it only through Tailscale Serve. Never use Tailscale Funnel or make it public.

## Applying for jobs

Apply only fills forms. It never submits an application. I review everything and press Submit myself.

LinkedIn, Indeed, and IndeedJobs are links only. The app does not log in, scrape, or apply there.

## Saved data and Gemini

My vault answers and resume PDF stay in local storage. The app doesn't encrypt them, so I protect my computer and backups.

The app uses built-in rules by default. Gemini is opt-in. The app doesn't send Gemini my name, email, phone number, address, full resume, vault answers, or the job link.

## Reporting a vulnerability

I support only the current version on the `main` branch. Older commits are unsupported.

Use GitHub's private vulnerability reporting for this repository if available. Otherwise, contact me through my GitHub profile.

Never post secrets, saved answers, resume contents, or personal data in a public issue.
