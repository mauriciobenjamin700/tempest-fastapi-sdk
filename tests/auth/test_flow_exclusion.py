"""``make_auth_router(exclude=...)`` — a service leaves whole flows out (#1198).

Three services filtered ``router.routes`` by path string after the fact, so
a renamed route would have come back without a word. These tests pin what
the parameter promises instead: every route of a flow leaves together, both
from the router and from the OpenAPI schema; a name that is no flow fails at
construction; and nothing changes for a router built without it.
"""

from __future__ import annotations

import logging
from typing import cast

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient

from tempest_fastapi_sdk.auth import AuthFlowEnum, UserAuthService, make_auth_router
from tempest_fastapi_sdk.db import BaseUserModel, make_user_token_model
from tempest_fastapi_sdk.settings.mixins import AuthSettings, JWTSettings
from tests.api.route_docs_apps import ROUTER_BUILDERS


class _BareUser(BaseUserModel):
    """A user model without any of the optional mixins."""

    __tablename__ = "flow_exclusion_users"


_BareUserToken = make_user_token_model(
    user_table="flow_exclusion_users",
    tablename="flow_exclusion_user_tokens",
    class_name="_BareUserToken",
)

ROUTES: dict[AuthFlowEnum, set[tuple[str, str]]] = {
    AuthFlowEnum.ACTIVATION: {
        ("POST", "/auth/activate/{token}"),
        ("POST", "/auth/activation/request"),
        ("GET", "/auth/activate/{token}"),
    },
    AuthFlowEnum.PASSWORD_RESET: {
        ("POST", "/auth/password-reset/request"),
        ("POST", "/auth/password-reset/confirm"),
        ("GET", "/auth/password-reset/{token}"),
        ("POST", "/auth/password-reset/{token}"),
    },
    AuthFlowEnum.PASSWORD_CHANGE: {("POST", "/auth/password-change")},
    AuthFlowEnum.EMAIL_VERIFY: {
        ("POST", "/auth/email-verify/request"),
        ("POST", "/auth/email-verify/confirm"),
        ("GET", "/auth/email-verify/{token}"),
    },
    AuthFlowEnum.EMAIL_CHANGE: {
        ("POST", "/auth/email-change/request"),
        ("POST", "/auth/email-change/confirm"),
        ("GET", "/auth/email-change/{token}"),
    },
    AuthFlowEnum.EMAIL_RECOVERY: {("POST", "/auth/email-recovery/request")},
    AuthFlowEnum.MFA: {
        ("POST", "/auth/mfa/enroll"),
        ("POST", "/auth/mfa/confirm"),
        ("POST", "/auth/mfa/disable"),
        ("POST", "/auth/mfa/verify"),
    },
    AuthFlowEnum.WEBAUTHN: {
        ("POST", "/auth/webauthn/register/begin"),
        ("POST", "/auth/webauthn/register/complete"),
        ("POST", "/auth/webauthn/authenticate/begin"),
        ("POST", "/auth/webauthn/authenticate/complete"),
        ("GET", "/auth/webauthn/credentials"),
        ("POST", "/auth/webauthn/credentials/delete"),
    },
    AuthFlowEnum.OAUTH: {
        ("GET", "/auth/oauth/{provider}/login"),
        ("GET", "/auth/oauth/{provider}/callback"),
        ("POST", "/auth/oauth/{provider}/token"),
        ("GET", "/auth/oauth/accounts"),
        ("POST", "/auth/oauth/accounts/unlink"),
    },
}
"""Every route of each flow, with all the optional groups turned on."""

ALWAYS_MOUNTED: set[tuple[str, str]] = {
    ("POST", "/auth/signup"),
    ("POST", "/auth/login"),
    ("POST", "/auth/refresh"),
    ("POST", "/auth/logout"),
    ("POST", "/auth/cookie/login"),
    ("POST", "/auth/cookie/refresh"),
    ("POST", "/auth/cookie/logout"),
    ("GET", "/auth/me"),
}
"""What no exclusion removes: signup has ``allow_signup``, the rest is the core."""

ROUTER_LOGGER: str = "tempest_fastapi_sdk.auth.router"


def build(*flows: AuthFlowEnum) -> APIRouter:
    """Build the auth router with every optional group on, minus ``flows``.

    Args:
        *flows (AuthFlowEnum): What to exclude.

    Returns:
        APIRouter: The router.
    """
    return ROUTER_BUILDERS["auth"]({"exclude": set(flows)})


async def no_session() -> None:
    """Stand in for the session provider; these tests build and never call."""


def build_bare(*flows: AuthFlowEnum, **settings: object) -> APIRouter:
    """Build the router of a service that wired nothing optional.

    Args:
        *flows (AuthFlowEnum): What to exclude.
        **settings (object): ``AuthSettings`` fields.

    Returns:
        APIRouter: The router.
    """
    service = UserAuthService(
        user_model=_BareUser,
        token_model=_BareUserToken,
        auth_settings=AuthSettings.model_validate(settings),
        jwt_settings=JWTSettings.model_validate({"JWT_SECRET": "x" * 32}),
        email=None,
    )
    return make_auth_router(service, session_factory=no_session, exclude=flows)


def mounted(router: APIRouter) -> set[tuple[str, str]]:
    """List what ``router`` serves.

    Args:
        router (APIRouter): The router to inspect.

    Returns:
        set[tuple[str, str]]: ``(method, path)`` pairs.
    """
    return {
        (method, cast("str", vars(route)["path"]))
        for route in router.routes
        for method in vars(route)["methods"]
    }


def documented(router: APIRouter) -> set[tuple[str, str]]:
    """List what an app including ``router`` documents.

    Args:
        router (APIRouter): The router to include.

    Returns:
        set[tuple[str, str]]: ``(method, path)`` pairs of the schema.
    """
    app = FastAPI()
    app.include_router(router)
    return {
        (method.upper(), path)
        for path, operations in app.openapi()["paths"].items()
        for method in operations
    }


class TestWholeFlowLeaves:
    """The routes of a flow leave together, and only they do."""

    def test_the_table_covers_every_route_of_the_router(self) -> None:
        """A route added later has to be filed under a flow or the core."""
        everything = set().union(*ROUTES.values()) | ALWAYS_MOUNTED
        assert mounted(ROUTER_BUILDERS["auth"]({})) == everything
        assert set(ROUTES) == set(AuthFlowEnum)

    @pytest.mark.parametrize(
        "flow", [flow for flow in AuthFlowEnum if flow is not AuthFlowEnum.EMAIL_CHANGE]
    )
    def test_one_flow(self, flow: AuthFlowEnum) -> None:
        complete = ROUTER_BUILDERS["auth"]({})
        router = build(flow)
        assert mounted(complete) - mounted(router) == ROUTES[flow]
        assert mounted(router) < mounted(complete)
        assert not documented(router) & ROUTES[flow]
        assert documented(complete) - documented(router) == (
            ROUTES[flow] & documented(complete)
        )

    def test_email_change_leaves_with_the_recovery_it_confirms(self) -> None:
        flows = (AuthFlowEnum.EMAIL_CHANGE, AuthFlowEnum.EMAIL_RECOVERY)
        gone = mounted(ROUTER_BUILDERS["auth"]({})) - mounted(build(*flows))
        assert gone == ROUTES[flows[0]] | ROUTES[flows[1]]

    def test_every_flow_leaves_the_core(self) -> None:
        assert mounted(build(*AuthFlowEnum)) == ALWAYS_MOUNTED

    def test_the_excluded_route_answers_404(self) -> None:
        app = FastAPI()
        app.include_router(
            build(AuthFlowEnum.PASSWORD_RESET, AuthFlowEnum.ACTIVATION),
        )
        client = TestClient(app)
        for path in (
            "/auth/password-reset/request",
            "/auth/password-reset/confirm",
            "/auth/password-reset/some-token",
            "/auth/activation/request",
            "/auth/activate/some-token",
        ):
            assert client.post(path, json={}).status_code == 404, path


class TestRefusedAtConstruction:
    """A mistake in ``exclude`` never becomes a route that stays mounted."""

    def test_unknown_flow(self) -> None:
        with pytest.raises(ValueError, match="password-reset") as error:
            ROUTER_BUILDERS["auth"]({"exclude": {"password-reset"}})
        assert "password_reset" in str(error.value)

    def test_a_bare_string_is_not_a_collection_of_flows(self) -> None:
        with pytest.raises(ValueError, match="collection"):
            ROUTER_BUILDERS["auth"]({"exclude": AuthFlowEnum.MFA})

    def test_the_value_of_a_flow_is_accepted(self) -> None:
        router = ROUTER_BUILDERS["auth"]({"exclude": {"password_reset"}})
        assert not mounted(router) & ROUTES[AuthFlowEnum.PASSWORD_RESET]

    def test_recovery_without_the_route_that_confirms_it(self) -> None:
        """``/email-recovery/request`` mails a link ``/email-change/confirm`` opens."""
        with pytest.raises(RuntimeError, match="EMAIL_RECOVERY"):
            build(AuthFlowEnum.EMAIL_CHANGE)


class TestPrerequisitesOfAnExcludedFlow:
    """What only the excluded flow needs is not demanded any more."""

    @pytest.mark.parametrize(
        ("flow", "settings"),
        [
            (AuthFlowEnum.MFA, {"AUTH_MFA_ENABLED": True}),
            (
                AuthFlowEnum.WEBAUTHN,
                {
                    "AUTH_WEBAUTHN_ENABLED": True,
                    "AUTH_WEBAUTHN_RP_ID": "example.com",
                    "AUTH_WEBAUTHN_RP_NAME": "Docs",
                },
            ),
            (AuthFlowEnum.OAUTH, {"AUTH_OAUTH_ENABLED": True}),
        ],
    )
    def test_construction(
        self, flow: AuthFlowEnum, settings: dict[str, object]
    ) -> None:
        with pytest.raises(RuntimeError):
            build_bare(**settings)
        assert not mounted(build_bare(flow, **settings)) & ROUTES[flow]


class TestDeadEndIsLogged:
    """An exclusion that leaves an account stuck is said out loud."""

    @pytest.mark.parametrize("auto_activate", [False, True])
    def test_activation_excluded_with_signup_open(
        self, auto_activate: bool, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Only an account that waits for the link is stuck without it."""
        build_bare(AuthFlowEnum.ACTIVATION, AUTH_AUTO_ACTIVATE=auto_activate)
        warned = [r for r in caplog.records if r.name == ROUTER_LOGGER]
        assert ("AUTH_AUTO_ACTIVATE" in caplog.text) is not auto_activate
        assert bool(warned) is not auto_activate

    def test_mfa_excluded_while_enabled(self, caplog: pytest.LogCaptureFixture) -> None:
        build(AuthFlowEnum.MFA)
        assert [r.levelno for r in caplog.records if r.name == ROUTER_LOGGER] == [
            logging.WARNING
        ]
        assert "AUTH_MFA_ENABLED" in caplog.text

    def test_no_warning_without_a_dead_end(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Signup activates on its own here, so nothing waits for a link."""
        build(AuthFlowEnum.ACTIVATION, AuthFlowEnum.WEBAUTHN, AuthFlowEnum.OAUTH)
        assert [r for r in caplog.records if r.name == ROUTER_LOGGER] == []
