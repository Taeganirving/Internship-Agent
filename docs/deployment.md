# Private PC runbook

Personal use on Taegan's devices only. Sharing with anyone else requires a separate security and privacy review and approval. Keep the service offline until these checks pass. Use [local startup](onboarding.md) for isolated development. Never proxy development mode.

## Prepare the PC

1. Use one signed-in desktop process with a persistent local DATABASE_PATH. Protect the database, resume, audit output and backups with private permissions and disk encryption. Stop both scheduled and web writers for [backup and recovery](runbooks/restore.md).
2. Follow the [credential setup](../README.md#keeping-it-private). Use a unique password manager password of at least 20 random characters. Set APP_ENV=production, APP_COOKIE_SECURE=true and APP_TRUSTED_HOSTS to the exact Serve DNS name, for example `desktop.example.ts.net`. Omit scheme, port and path. Leave forwarded trust environment overrides unset.
3. Start from the project root on the PC.

   ```sh
   python -m uvicorn backend.app.main:app --workers 1 --host 127.0.0.1 --port 8000 --proxy-headers --forwarded-allow-ips 127.0.0.1 --no-access-log
   ```

4. Verify the listening address with `Get-NetTCPConnection -State Listen -LocalPort 8000` on Windows. Only 127.0.0.1 should appear. Never bind to LAN, public or tailnet interfaces. Do not publish the Dockerfile's all-interface listener. No router port-forward, firewall ingress exception or public tunnel.
5. Restrict tailnet ACLs or grants to Taegan's approved devices reaching just the dashboard PC on TCP 443. Remove broader matching grants. Configure **Tailscale Serve only** for HTTPS to `http://127.0.0.1:8000`. Never enable Funnel. Verify Serve preserves Host and supplies the HTTPS scheme. Uvicorn accepts proxy headers only from loopback. Keep the PC free of untrusted local users and proxies.

## Verify before use and after changes

- Inspect `tailscale serve status` and `tailscale funnel status`. Confirm the intended tailnet-only mapping and no public exposure. From an approved device check the certificate and HTTPS origin, HSTS, anonymous 401 on /objective, login, protected writes and sign-out everywhere across two sessions.
- With Tailscale disconnected on a second device, try the Serve URL over cellular and the PC LAN IP on ports 8000 and 443 over Wi-Fi. Repeat from a tailnet device outside the ACL. Even /health must be unreachable. A login page or 401 indicates exposure. Stop Serve and the app and correct the network policy before continuing.
- The app rejects detectable non-loopback production sockets, unsafe UVICORN_HOST, FORWARDED_ALLOW_IPS or UVICORN_FORWARDED_ALLOW_IPS, insecure production cookies and invalid host lists with 503. It cannot attest CLI flags, firewall rules, Funnel state, forwarding or ACLs. Verify those separately.
- Keep access, request-body, cookie and debug logging disabled. Restrict and rotate local stderr capture. Audit lines include UTC time, fixed event names, status, known provider names and Apply hostname and selected category names. Keep them private.
- To rotate, stop the service, regenerate APP_SESSION_SECRET independently, replace its protected runtime value and restart. After suspected exposure also replace APP_PASSWORD_HASH and any exposed provider keys. Rotate after restoring a backup. Verify an old cookie fails and a fresh login works. Sign out everywhere clears sessions immediately without changing credentials.
- Optional scheduled discovery uses the same environment, local disk and database. Leave the adjacent .discovery.lock file in place. The OS releases the lock when its owner closes or exits.

## Docker

The image is limited to dashboard and discovery. It installs the Playwright package without Chromium or browser dependencies, so Apply is unsupported. Supply production [settings and secrets](configuration.md) at runtime and protect persistent storage under `/data`.

The container listens on all interfaces internally. Never expose it publicly or use host networking. If publishing at all, use only `-p 127.0.0.1:8000:8000` and isolate the container network. Production checks in security.py can reject a non-loopback server address even through a loopback mapping. Verify access privately and keep the checks enabled. Container health alone cannot confirm dashboard access.
