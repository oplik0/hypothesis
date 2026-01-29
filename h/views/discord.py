"""Views for Discord OAuth2 authentication."""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING, Literal
from urllib.parse import urlencode, urlparse, urlunparse

import sentry_sdk
from h_pyramid_sentry import report_exception
from pyramid.httpexceptions import HTTPForbidden, HTTPFound
from pyramid.view import (
    exception_view_config,
    notfound_view_config,
    view_config,
    view_defaults,
)

from h.models.user_identity import IdentityProvider
from h.schemas import ValidationError
from h.schemas.oauth import InvalidOAuth2StateParamError, OAuth2RedirectSchema
from h.services import DiscordService
from h.services.exceptions import ExternalRequestError
from h.services.jwt import JWTAudience, JWTDecodeError, JWTIssuer
from h.views.account_signup import encode_idinfo_token, redirect_url
from h.views.exceptions import UnexpectedRouteError
from h.views.helpers import login

if TYPE_CHECKING:
    from pyramid.request import Request

    from h.models import User


STATE_SESSIONKEY = "discord.state"


class AccessDeniedError(Exception):
    """The user denied us access to their identity."""


class UserConflictError(Exception):
    """A different Hypothesis user is already connected to this identity."""


ActionType = Literal["connect", "login"]


@dataclass
class DiscordState:
    """The JWT payload of a Discord OAuth2 `state` param."""

    action: ActionType
    """The action that triggered the Discord OAuth2 flow.

    For example "connect" when connecting a Discord ID to an existing
    Hypothesis account, or "login" when using Discord to log in to
    Hypothesis.
    """

    rfp: str
    """A Request Forgery Protection (RFP) token to protect against CSRF attacks."""

    next_url: str | None
    """The URL to redirect the browser to after successfully logging in."""

    @classmethod
    def make(cls, action: ActionType, next_url: str | None = None):
        """Return a new DiscordState with the given `action` and a random `rfp`."""
        return cls(action, secrets.token_hex(), next_url)


@dataclass
class DiscordConnectAndLoginViewsSettings:
    """Settings for DiscordConnectAndLoginViews."""

    issuer: JWTIssuer
    audience: JWTAudience
    action: ActionType


@view_defaults(request_method="GET")
class DiscordConnectAndLoginViews:
    """Handle Discord OAuth2 connect/login initiation."""

    def __init__(self, request: Request) -> None:
        self._request = request
        self._jwt_service = request.find_service(name="jwt")
        self._discord_service = request.find_service(DiscordService)

    @property
    def settings(self) -> DiscordConnectAndLoginViewsSettings:
        """Return the settings for the current request."""
        route_name = self._request.matched_route.name

        match route_name:
            case "discord.connect":
                action = "connect"
            case "discord.login":
                action = "login"
            case _:
                raise UnexpectedRouteError(route_name)

        return DiscordConnectAndLoginViewsSettings(
            issuer=JWTIssuer.OIDC_CONNECT_OR_LOGIN_DISCORD,
            audience=JWTAudience.OIDC_REDIRECT_DISCORD,
            action=action,
        )

    @view_config(is_authenticated=True, route_name="discord.connect")
    @view_config(is_authenticated=False, route_name="discord.login")
    def connect_or_login(self):
        """Redirect to Discord OAuth2 authorization endpoint."""
        state = self._jwt_service.encode_symmetric(
            DiscordState.make(self.settings.action, self._request.params.get("next")),
            expires_in=timedelta(hours=1),
            issuer=self.settings.issuer,
            audience=self.settings.audience,
        )
        self._request.session[STATE_SESSIONKEY] = state

        # Discord OAuth2 scopes: identify (username), email, guilds.members.read
        scope = "identify email guilds.members.read"

        discord_service = self._discord_service
        auth_url = discord_service._settings.authorization_url

        return HTTPFound(
            location=urlunparse(
                urlparse(auth_url)._replace(
                    query=urlencode(
                        {
                            "client_id": discord_service._settings.client_id,
                            "response_type": "code",
                            "redirect_uri": discord_service._settings.redirect_uri,
                            "state": state,
                            "scope": scope,
                        }
                    )
                )
            )
        )

    @notfound_view_config(
        renderer="h:templates/notfound.html.jinja2",
        append_slash=True,
        route_name="discord.connect",
    )
    def notfound(self):
        self._request.response.status_int = 401
        return {}

    @view_config(route_name="discord.login", is_authenticated=True)
    def login_already_authenticated(self):
        """Redirect to user profile if already logged in."""
        return HTTPFound(
            self._request.route_url(
                "activity.user_search", username=self._request.user.username
            )
        )


@dataclass
class DiscordRedirectViewsSettings:
    """Settings for DiscordRedirectViews."""

    provider_name: str
    jwt_issuer: JWTIssuer
    state_jwtaudience: JWTAudience
    idinfo_jwtaudience: JWTAudience
    success_message: str


@view_defaults(request_method="GET")
class DiscordRedirectViews:
    """Handle Discord OAuth2 callback."""

    def __init__(self, context, request: Request) -> None:
        self._context = context
        self._request = request
        self._discord_service = request.find_service(DiscordService)
        self._user_service = request.find_service(name="user")
        self._jwt_service = request.find_service(name="jwt")

    @property
    def settings(self) -> DiscordRedirectViewsSettings:
        """Return the settings for the current request."""
        return DiscordRedirectViewsSettings(
            provider_name="Discord",
            jwt_issuer=JWTIssuer.OIDC_REDIRECT_DISCORD,
            state_jwtaudience=JWTAudience.OIDC_REDIRECT_DISCORD,
            idinfo_jwtaudience=JWTAudience.SIGNUP_DISCORD,
            success_message="Discord account connected",
        )

    @view_config(route_name="discord.redirect")
    def redirect(self):
        """Handle the OAuth2 redirect from Discord."""
        try:
            expected_state = self._request.session.pop(STATE_SESSIONKEY)
        except KeyError as err:
            raise InvalidOAuth2StateParamError from err

        try:
            validated_params = OAuth2RedirectSchema.validate(
                dict(self._request.params), expected_state
            )
        except ValidationError as err:
            if self._request.params.get("error") == "access_denied":
                # The user clicked the deny button on Discord's page.
                raise AccessDeniedError from err

            # We received an invalid or unexpected redirect from Discord.
            raise

        decoded_state = self._jwt_service.decode_symmetric(
            validated_params["state"],
            audience=self.settings.state_jwtaudience,
            payload_class=DiscordState,
        )

        if decoded_state.action == "connect" and not self._request.is_authenticated:
            # You must be logged in to connect an identity to your existing
            # Hypothesis account.
            raise HTTPForbidden

        if decoded_state.action == "login" and self._request.is_authenticated:
            # You must be logged out in order to log in.
            raise HTTPForbidden

        # Exchange the code for an access token.
        token_response = self._discord_service.exchange_code_for_token(
            validated_params["code"]
        )
        access_token = token_response.get("access_token")

        if not access_token:
            raise ValidationError("No access token received from Discord")

        # Get user info from Discord.
        discord_user_info = self._discord_service.get_user_info(access_token)

        # Get the existing Hypothesis account that's already connected to this
        # Discord identity, if any.
        user = self._user_service.fetch_by_identity(
            IdentityProvider.DISCORD, provider_unique_id=discord_user_info["id"]
        )

        action = decoded_state.action

        match action:
            case "connect":
                return self.connect_identity(discord_user_info, user)
            case "login":
                return self.log_in_with_identity(
                    discord_user_info, user, access_token, decoded_state.next_url
                )
            case _:  # pragma: no cover
                raise UnexpectedRouteError(f"Unexpected action: {action}")

    def connect_identity(self, discord_user_info: dict, user: User | None):
        """Connect the user's Discord identity to their Hypothesis account."""
        if user and user != self._request.user:
            # Oops, this identity is already connected to a different
            # Hypothesis account.
            raise UserConflictError

        if not user:
            # This identity isn't connected to a Hypothesis account yet.
            # Connect it to the user's account.
            self._discord_service.add_identity(
                self._request.user,
                provider_unique_id=discord_user_info["id"],
                email=discord_user_info.get("email"),
                name=discord_user_info.get("username"),
            )

        self._request.session.flash(self.settings.success_message, "success")
        return HTTPFound(self._request.route_url("account"))

    def log_in_with_identity(
        self, discord_user_info: dict, user, access_token: str, next_url: str
    ):
        """Log in with Discord identity."""
        if not user:
            # There's no Hypothesis account for this Discord user yet.
            # Redirect to the "Sign up to Hypothesis with Discord" page.
            return HTTPFound(
                self._request.route_url(
                    "signup.discord",
                    _query=encode_idinfo_token(
                        self._jwt_service,
                        discord_user_info["id"],
                        discord_user_info.get("email"),
                        discord_user_info.get("username"),
                        None,  # given_name
                        None,  # family_name
                        self.settings.jwt_issuer,
                        self.settings.idinfo_jwtaudience,
                        next_url,
                        self._request.session,
                    ),
                )
            )

        # Sync guild memberships before logging in.
        self._discord_service.sync_guild_memberships(user, access_token)

        headers = login(user, self._request)

        return HTTPFound(redirect_url(self._request, user, next_url), headers=headers)

    @notfound_view_config(
        renderer="h:templates/notfound.html.jinja2",
        append_slash=True,
        route_name="discord.redirect",
    )
    def notfound(self):
        self._request.response.status_int = 401
        return {}

    @exception_view_config(context=ValidationError, route_name="discord.redirect")
    def invalid(self):
        report_exception(self._context)
        self._request.session.flash(
            f"Received an invalid redirect from {self.settings.provider_name}!",
            "error",
        )
        return HTTPFound(location=self._request.route_url("account"))

    @exception_view_config(context=JWTDecodeError, route_name="discord.redirect")
    def invalid_token(self):
        report_exception(self._context)
        self._request.session.flash(
            f"Received an invalid token from {self.settings.provider_name}!",
            "error",
        )
        return HTTPFound(location=self._request.route_url("account"))

    @exception_view_config(context=AccessDeniedError, route_name="discord.redirect")
    def denied(self):
        self._request.session.flash("The user clicked the deny button!", "error")
        return HTTPFound(location=self._request.route_url("account"))

    @exception_view_config(context=ExternalRequestError, route_name="discord.redirect")
    def external_request(self):
        handle_external_request_error(self._context)
        self._request.session.flash(
            f"Request to {self.settings.provider_name} failed!",
            "error",
        )
        return HTTPFound(location=self._request.route_url("account"))

    @exception_view_config(context=UserConflictError, route_name="discord.redirect")
    def user_conflict_error(self):
        self._request.session.flash(
            f"A different Hypothesis user is already connected to this {self.settings.provider_name} account!",
            "error",
        )
        return HTTPFound(location=self._request.route_url("account"))


def handle_external_request_error(exception: ExternalRequestError) -> None:
    """Report external request error to Sentry."""
    sentry_sdk.set_context(
        "request",
        {
            "method": exception.method,
            "url": exception.url,
            "body": exception.request_body,
        },
    )
    sentry_sdk.set_context(
        "response",
        {
            "status_code": exception.status_code,
            "reason": exception.reason,
            "body": exception.response_body,
        },
    )
    if exception.validation_errors:
        sentry_sdk.set_context("validation_errors", exception.validation_errors)

    report_exception(exception)
