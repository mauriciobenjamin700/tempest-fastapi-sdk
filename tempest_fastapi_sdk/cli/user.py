"""``tempest user`` — seed and inspect users from the command line.

Imports the project's concrete ``UserModel`` (defaults to
``src.db.models:UserModel``) and writes through SQLAlchemy. Useful
for bootstrapping the first admin so the ``/admin`` login works
out of the box without manual SQL.

A concrete ``UserModel`` is expected to add columns of its own, so
``create`` does not assume the four columns the SDK knows about are the
whole row: ``--set name=value`` fills any other mapped column, and a
column the database requires and nothing defaults is prompted for on a
terminal (or reported as a hard error without one).
"""

from __future__ import annotations

import typer

from tempest_fastapi_sdk.cli._user_commands import user_create as user_create
from tempest_fastapi_sdk.cli._user_commands import user_list as user_list
from tempest_fastapi_sdk.cli._user_commands import (
    user_set_password as user_set_password,
)
from tempest_fastapi_sdk.cli._user_commands_admin import user_activate as user_activate
from tempest_fastapi_sdk.cli._user_commands_admin import (
    user_deactivate as user_deactivate,
)
from tempest_fastapi_sdk.cli._user_commands_admin import user_delete as user_delete
from tempest_fastapi_sdk.cli._user_commands_admin import (
    user_mfa_reset as user_mfa_reset,
)
from tempest_fastapi_sdk.cli._user_commands_admin import user_promote as user_promote
from tempest_fastapi_sdk.cli._user_commands_admin import user_revoke as user_revoke
from tempest_fastapi_sdk.cli._user_commands_admin import user_sessions as user_sessions
from tempest_fastapi_sdk.cli._user_commands_admin import user_show as user_show
from tempest_fastapi_sdk.cli._user_commands_verification import (
    user_send_verification as user_send_verification,
)
from tempest_fastapi_sdk.cli._user_commands_verification import (
    user_trust_emails as user_trust_emails,
)
from tempest_fastapi_sdk.cli._user_loaders import (
    DEFAULT_USER_CREATED_EVENT as DEFAULT_USER_CREATED_EVENT,
)
from tempest_fastapi_sdk.cli._user_loaders import (
    DEFAULT_USER_MFA_RESET_EVENT as DEFAULT_USER_MFA_RESET_EVENT,
)
from tempest_fastapi_sdk.cli._user_loaders import (
    DEFAULT_USER_PASSWORD_SET_EVENT as DEFAULT_USER_PASSWORD_SET_EVENT,
)
from tempest_fastapi_sdk.cli._user_loaders import MFA_CODE_ATTEMPTS as MFA_CODE_ATTEMPTS
from tempest_fastapi_sdk.cli._user_loaders import (
    _load_project_settings as _load_project_settings,
)
from tempest_fastapi_sdk.cli._user_loaders import (
    _resolve_database_url as _resolve_database_url,
)
from tempest_fastapi_sdk.cli._user_reads import (
    _coerce_column_value as _coerce_column_value,
)

user_app: typer.Typer = typer.Typer(
    name="user",
    help="Seed and inspect users (writes through the project's UserModel).",
    no_args_is_help=True,
)


user_app.command("create")(user_create)
user_app.command("list")(user_list)
user_app.command("set-password")(user_set_password)
user_app.command("mfa-reset")(user_mfa_reset)
user_app.command("show")(user_show)
user_app.command("activate")(user_activate)
user_app.command("deactivate")(user_deactivate)
user_app.command("delete")(user_delete)
user_app.command("sessions")(user_sessions)
user_app.command("promote")(user_promote)
user_app.command("revoke")(user_revoke)
user_app.command("send-verification")(user_send_verification)
user_app.command("trust-emails")(user_trust_emails)


__all__: list[str] = [
    "user_app",
]
