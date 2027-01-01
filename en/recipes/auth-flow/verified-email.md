# Mail only confirmed addresses

Use to mail only users who confirmed their address, require the confirmation at login and confirm old or admin-created accounts.

Part of the [Bundled auth flow (signup / activate / login / reset)](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/auth-flow.md) recipe.

`BaseUserModel` records in `email_verified_at` when the account holder proved they
read that address ([what counts as proof](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/auth-flow/email-change.md#what-counts-as-a-verified-email)).
This page shows how to use that column. Everything here is **off** by default:

| Env var | Default | When on |
| --- | --- | --- |
| `AUTH_EMAIL_VERIFIED_ONLY` | `false` | `UserMailer` and `UserEmailNotificationChannel` skip an unconfirmed account |
| `AUTH_LOGIN_REQUIRES_VERIFIED_EMAIL` | `false` | an unconfirmed account cannot sign in or refresh its session |
| `AUTH_ALLOW_UNPROVEN_EMAIL_VERIFICATION` | `false` | allows marking old accounts as confirmed without proof |

## Mail only who confirmed

`EmailUtils` takes an address and does not know whose it is. `UserMailer` takes the
**user** and applies the rule:

```python
from uuid import UUID

from tempest_fastapi_sdk.auth import UserMailer, UserMailOutcomeEnum
from tempest_fastapi_sdk.notifications import UserEmailNotificationChannel
from tempest_fastapi_sdk.utils import EmailUtils

from src.api.dependencies.resources import db
from src.core.settings import settings
from src.db.models import UserModel

mailer: UserMailer = UserMailer.from_settings(
    EmailUtils(**settings.email_kwargs()), settings
)


async def send_receipt(user: UserModel, total: str) -> bool:
    """Mail the receipt; return False when the address is unconfirmed."""
    outcome = await mailer.send_to_user(
        user, subject="Receipt", body=f"Total: {total}"
    )
    return outcome is UserMailOutcomeEnum.SENT


async def user_of(user_id: UUID | int) -> UserModel | None:
    """Load the recipient of the notification."""
    async with db.get_session_context() as session:
        return await session.get(UserModel, user_id)


email_channel: UserEmailNotificationChannel = UserEmailNotificationChannel(
    mailer, user_of, base_url="https://app.example.com"
)
```

With `AUTH_EMAIL_VERIFIED_ONLY=true` and an unconfirmed account, `send_to_user`
sends nothing, raises nothing and returns `EMAIL_UNVERIFIED`. The log carries the
user's id, never the address. On the notification channel the delivery is
`skipped` with `error_code` `EMAIL_UNVERIFIED`.

!!! warning "Calling `EmailUtils` directly does not apply the rule"
    Replace the `EmailUtils.send` calls that write to **users** with `UserMailer`,
    and `EmailNotificationChannel` with `UserEmailNotificationChannel`. Keep
    `EmailUtils` for people without an account, such as an invitee or the list of
    administrators.

These account-flow emails **always** go out, because they are what confirms or
recovers the account: activation, verification, password reset, email change and
the notice to the old address.

## Require the confirmation to sign in

With `AUTH_LOGIN_REQUIRES_VERIFIED_EMAIL=true`, an unconfirmed account gets `403`
`EMAIL_NOT_VERIFIED` on password, passkey and social login, and when refreshing
the session. A wrong password is still `401`: only whoever proved the credential
learns the reason.

The way out needs no login. `POST /auth/activation/request` mails the verification
link to that account and answers the same `202` as an unknown address:

```bash
curl -X POST localhost:8000/auth/activation/request \
  -H "Content-Type: application/json" \
  -d '{"email": "ana@example.com"}'
# then: POST /auth/email-verify/confirm  {"token": "…"}
```

- **It does not combine with `AUTH_AUTO_ACTIVATE` or `AUTH_RETURN_TOKEN_IN_RESPONSE`.**
  With either one on, no link proves the address and nobody could sign in, so the
  settings refuse to build.
- **It needs `EmailUtils`.** Without one in `UserAuthService` the routers refuse to
  mount: no link would ever go out.
- **An access token already issued works until it expires.** The rule acts when a
  new pair would be issued: login, refresh, password change and MFA completion.
- **A link that does not prove the current address opens no session.** That is a
  link mailed before this version, or before the account's email changed. The
  password is changed, or the account activated, and the answer is `403`
  `EMAIL_NOT_VERIFIED`.
- **The session login has its own parameter.** `SessionAuth` does not read
  `AuthSettings`; pass
  `SessionAuth(..., require_verified_email=settings.AUTH_LOGIN_REQUIRES_VERIFIED_EMAIL)`.
- **On the [HTML pages](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/auth-pages.md)**, the rule mounts
  `GET /email-verify/{token}`. Point `AUTH_EMAIL_VERIFICATION_URL_TEMPLATE` at it,
  for example `https://app.example.com/email-verify/{token}`.
- **Do not drop `ACTIVATION` or `EMAIL_VERIFY`** with `exclude=` in
  `make_auth_router`: they are the routes of the way out above. The router warns in
  the log.
- **The `/admin` login does not change.** It uses its own authentication backend.
- **A login you wrote** calls `service.require_verified_login(user)` after checking
  the credential.

!!! tip "Confirm the accounts before turning it on"
    Every account with an empty `email_verified_at` is locked out in that same
    deploy. Do the step below first.

## Confirm who was left behind

An account created or activated by the admin, and one older than the column, is
unconfirmed. Mail the link from the terminal, without the user being signed in:

```bash
# One account
tempest user send-verification --email ana@example.com

# Up to 100 active unconfirmed accounts, one message per second
tempest user send-verification --all --limit 100 --delay 1
```

Run `--all` again for the next ones: whoever already holds a valid link does not
get another. An address the server refuses is passed over, and the batch stops
after 100 failures (`--max-failures`).

The command builds a service of its own, with the SDK's templates and **without**
your `refuses_email_link`. To use the application's, pass
`--service src.services.auth:auth_service` (an instance, or a function that builds
one).

Completing a password reset also confirms the email, when the link only travelled
by mail, to the account's current address, and was mailed from this version on.

In the panel, a lens shows who is missing and an action mails the link:

```python
from tempest_fastapi_sdk.admin import (
    AdminModel,
    Lens,
    make_send_email_verification_action,
)
from tempest_fastapi_sdk.auth import UserAuthService

from src.db.models import UserModel


def user_admin(service: UserAuthService) -> AdminModel[UserModel]:
    """The users panel with the confirmation lens and action."""
    return AdminModel(
        model=UserModel,
        list_display=[UserModel.email, UserModel.email_verified_at],
        lenses=[Lens("Unconfirmed email", filters={"email_verified_at": None})],
        actions=[make_send_email_verification_action(service)],
    )
```

## Trust an old base, without proof

If you already trust the accounts created before a date, mark the active,
unconfirmed ones at once:

```bash
tempest user trust-emails --created-before 2026-01-01 --without-proof
```

Without `--without-proof` the command refuses, unless
`AUTH_ALLOW_UNPROVEN_EMAIL_VERIFICATION=true`.

!!! danger "This writes the same column a proof writes"
    Afterwards nothing tells a marked account from a confirmed one. Whoever
    registered somebody else's email now has it confirmed and, with
    `AUTH_OAUTH_LINK_BY_VERIFIED_EMAIL=true`, the real owner's first social login
    lands in that person's account. Prefer the link.

## Recap

- `UserMailer` and `UserEmailNotificationChannel` apply the rule; `EmailUtils` does not.
- The emails that confirm or recover the account always go out.
- Confirm the old accounts **before** requiring the confirmation at login.
