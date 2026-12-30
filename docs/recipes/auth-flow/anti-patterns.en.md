---
description: "Use before writing or reviewing login, password reset, SMTP, OAuth or legacy user table migrations; lists anti-patterns, built-in SDK tools and a PR checklist."
---

# Authentication anti-patterns and migration checklist

Use this guide when implementing, reviewing or migrating login, password
reset, transactional email or OAuth flows — for both human reviewers and AI
agents. **Back to the [auth flow index](../auth-flow.md).**

## Common mistakes and the ready-made SDK tool

| Common mistake (human / AI) | Real production symptom | Ready-made SDK tool |
| --- | --- | --- |
| Calling `commit()` on a new password or token **before** sending the email | When SMTP fails, the user is locked out and the previous link is already dead | `UserAuthService` with `_issue_token_after_mail` (`auth/_service_mail.py` + `auth/_service_recovery.py`): mails first and persists the token only after delivery succeeds |
| Using synchronous `smtplib` inside `async def` routes | Blocks the entire event loop while the SMTP server responds | `EmailUtils` (`[email]`): async delivery backed by `aiosmtplib` |
| Assuming `EmailStr` lowercases the whole email | `EmailStr` lowercases **only the domain**; `"Joao@Gmail.COM"` becomes `"Joao@gmail.com"` and breaks case-sensitive login/reset | `NormalizedEmail` (`tempest_fastapi_sdk.schemas`): runs `.strip().lower()` before `EmailStr` validation |
| Letting `BaseSchema(str_strip_whitespace=True)` strip passwords | JSON strips silently while path/query/form inputs keep spaces, causing intermittent login failures | `PasswordStr` (`tempest_fastapi_sdk.schemas`): `Annotated[str, StringConstraints(strip_whitespace=False)]` |
| Putting passwords, tokens or emails in path parameters (`/recover-password/{email}`, `/user/{password}`) | Leaks into Nginx/proxy access logs and browser history; breaks on `/`, `%`, `?` or `#` | `check_sensitive_path_params(app.routes)` (`tempest_fastapi_sdk.checks`): flags sensitive parameters and `email` on mutating routes |
| Hand-rolling OAuth / Google Sign-In and returning `{"error": ...}` with HTTP `200` | Clients treat failures as success and unverified-email matching allows account takeover | `login_with_oauth` / `authenticate_oauth` (`auth/_service_oauth.py`): keys on `(provider, subject)` and requires `email_verified is True` |
| Comparing naive `datetime.now()` against UTC `exp` or using `passlib`/`crypt` | Tokens expire hours off (`UTC-3` vs `UTC`) and `passlib` breaks on modern Python/bcrypt | `JWTUtils`, `PasswordUtils` and `utcnow()` (`tempest_fastapi_sdk.utils`) |
| Using a personal `SMTP_HOST=smtp.gmail.com` in production | Daily quotas, sudden lockouts and spam-folder delivery with no deploy warning | `check_email_provider` (`tempest_fastapi_sdk.checks`, ID `email.W001`): warns outside debug mode |
| Migrating a legacy service without checking `.env.example` or renamed env vars | `extra="ignore"` swallows typos silently and deploys fall back to defaults | `check_env_example(path, Settings)` (`tempest_fastapi_sdk.checks`) and `REMOVED_ENV_VARS` (`core/deprecation.py`) |

!!! warning "Never reimplement password reset, SMTP or OAuth from scratch"
    When the service enables `[auth]` / `[email]`, compose
    `UserAuthService` and `make_auth_router` instead of hand-writing
    `/recover-password`, `/google-auth` or synchronous `smtplib` calls.

## Passwords and temporary codes

1. **Never silently `.strip()` passwords** — use `PasswordStr` on input
   schemas and keep bcrypt's **72 UTF-8 byte** limit in mind (accented
   characters take 2 bytes; emojis take 4).
2. **Prefer single-use links** (as `UserAuthService` already does) over
   emailing temporary passwords or codes. If a legacy flow must display a
   typed code, use `generate_password(..., exclude_ambiguous=True)`
   (`tempest_fastapi_sdk.utils`) to omit `I`, `l`, `1`, `O`, `0` and
   render it in a monospace font with `letter-spacing`.

## Migrating legacy databases with mixed-case emails

The SDK normalizes emails on write (`email.strip().lower()`). When adopting
the SDK over a legacy `users` table containing uppercase local parts
(`Joao@gmail.com`), an exact `UserModel.email == normalized` comparison will
miss those legacy rows.

1. **Check for case-insensitive duplicates before migrating:**

```sql
SELECT lower(trim(email)) AS normalized_email, count(*)
FROM users
GROUP BY lower(trim(email))
HAVING count(*) > 1;
```

2. **Normalize existing rows** once duplicates are resolved:

```sql
UPDATE users SET email = lower(trim(email))
WHERE email <> lower(trim(email));
```

3. **Add a functional unique index** (PostgreSQL) or query with
   `func.lower(UserModel.email) == normalized` during transition:

```python
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession


async def find_user_by_email(
    session: AsyncSession,
    user_model: type[object],
    email: str,
) -> object | None:
    """Example case-insensitive lookup during legacy migration."""
    normalized = email.strip().lower()
    email_col = getattr(user_model, "email")
    stmt = select(user_model).where(func.lower(email_col) == normalized)
    result = await session.execute(stmt)
    return result.scalar_one_or_none()
```

## PR review checklist for authentication endpoints

- [ ] Uses `UserAuthService` / `make_auth_router` (or explains why not)?
- [ ] No secret, password, token or email (on mutating routes) travels in a path parameter?
- [ ] Request schemas use `NormalizedEmail` for emails and `PasswordStr` for passwords?
- [ ] Recovery mails the link **before** storing/superseding the token (`_issue_token_after_mail`)?
- [ ] Mail delivery uses async `EmailUtils` (no blocking `smtplib`)?
- [ ] Expiry checks use timezone-aware `utcnow()` (never naive `datetime.now()`)?
- [ ] Errors raise `AppException` subclasses with proper HTTP status codes (never `{"error": ...}` with `200`)?
- [ ] For legacy migrations, verified renamed env vars and case-insensitive email duplicates?

## Recap

- `EmailStr` alone preserves uppercase letters in the local part — use `NormalizedEmail`.
- `BaseSchema` strips `str` values — protect passwords with `PasswordStr`.
- `_issue_token_after_mail` avoids locking users out when SMTP fails.
- Run `check_sensitive_path_params`, `check_email_provider` and `check_env_example`
  to catch path leaks, personal Gmail in production and `.env.example` drift.
