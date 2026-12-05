# Security policy

OpenAlbedo is used by city governments, researchers and households. We treat security
reports as our highest priority.

## Reporting a vulnerability

Please report privately through
[GitHub security advisories](https://github.com/jibitesh-auth/OpenAlbedo/security/advisories/new).
Do not open a public issue for a security problem.

We aim to acknowledge reports within 3 working days and to ship a fix for confirmed
high-severity issues within 30 days. We credit reporters who want to be named.

Please do not access data that is not yours, degrade the service, or run automated scans
against the public site beyond what is needed to show the issue.

## Supported versions

Only the latest release on `main` receives security fixes.

## How the service protects users

| Area | Control |
|---|---|
| Passwords | PBKDF2-HMAC-SHA256, 600,000 iterations, per-user salt. Older hashes are upgraded at the next sign-in. Common and repetitive passwords are refused. |
| Sign-in | Per-account lockout after 5 failed attempts in 15 minutes, applied to unknown emails too, so lockouts and timing never reveal which accounts exist. The same lockout covers password-reset phrases, reset tokens and the admin key. |
| Sessions | Random 256-bit tokens, stored only as SHA-256 hashes. HttpOnly, SameSite=Lax, Secure over HTTPS. 7 days for public accounts, 12 hours for municipal officers. All sessions end when a password is reset. |
| Cross-site requests | Cookie-authenticated writes must carry a same-origin `Origin` header. |
| Browser | Content-Security-Policy, `frame-ancestors 'none'`, X-Frame-Options DENY, nosniff, strict Referrer-Policy, Permissions-Policy, COOP, HSTS on HTTPS, and Subresource Integrity on every third-party script. |
| Abuse | Per-IP rate limits on every compute-heavy or upstream-calling endpoint; request bodies capped at 2 MB. |
| Access control | Role-based permissions and jurisdiction checks on every municipal route; public registration can only create public accounts. |
| Errors | Clients never see stack traces or upstream error text. Every response carries an `X-Request-ID` that support can trace in server logs. |
| Private data | Responses from account, workspace and municipal routes are sent with `Cache-Control: no-store`. |
| Audit | Sign-ins, failed sign-ins, password resets and municipal actions are written to an audit log. |

## Deployment checklist

- Serve only over HTTPS. Set `OPENALBEDO_TRUST_PROXY=1` only behind a proxy you control.
- Set `OPENALBEDO_ADMIN_KEY` to a long random value, or leave it unset to disable bootstrap and admin-key routes.
- Set `OPENALBEDO_CORS_ORIGINS` to your own front-end origins if browsers on other sites should not call the API with credentials.
- Keep `HF_TOKEN` and other secrets in the environment or a secret manager, never in the repository.
- Running several API workers? Put a shared rate limiter (for example at the gateway) in front, since the built-in limiter and lockout are per worker.
