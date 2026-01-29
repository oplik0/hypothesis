from datetime import timedelta
from unittest.mock import MagicMock, sentinel
from urllib.parse import urlencode, urlunparse

import pytest
from pyramid.httpexceptions import HTTPForbidden, HTTPFound

from h.models.user_identity import IdentityProvider
from h.schemas import ValidationError
from h.schemas.oauth import InvalidOAuth2StateParamError
from h.services.exceptions import ExternalRequestError
from h.services.jwt import JWTAudience, JWTDecodeError, JWTIssuer
from h.views.discord import (
    STATE_SESSIONKEY,
    AccessDeniedError,
    DiscordConnectAndLoginViews,
    DiscordRedirectViews,
    DiscordState,
    UserConflictError,
)


@pytest.mark.usefixtures("jwt_service")
class TestDiscordConnectAndLoginViews:
    @pytest.mark.parametrize(
        "route_name,expected_action",
        [
            ("discord.connect", "connect"),
            ("discord.login", "login"),
        ],
    )
    @pytest.mark.parametrize("next_url", [None, sentinel.next_url])
    def test_connect_or_login(
        self,
        pyramid_request,
        route_name,
        expected_action,
        jwt_service,
        secrets,
        discord_service,
        next_url,
    ):
        pyramid_request.matched_route.name = route_name
        if next_url:
            pyramid_request.params["next"] = next_url

        result = DiscordConnectAndLoginViews(pyramid_request).connect_or_login()

        secrets.token_hex.assert_called_once_with()
        jwt_service.encode_symmetric.assert_called_once_with(
            DiscordState(
                action=expected_action,
                rfp=secrets.token_hex.return_value,
                next_url=next_url,
            ),
            expires_in=timedelta(hours=1),
            issuer=JWTIssuer.OIDC_CONNECT_OR_LOGIN_DISCORD,
            audience=JWTAudience.OIDC_REDIRECT_DISCORD,
        )
        assert (
            pyramid_request.session[STATE_SESSIONKEY]
            == jwt_service.encode_symmetric.return_value
        )
        assert result.location == urlunparse(
            (
                "https",
                "discord.com",
                "/api/oauth2/authorize",
                "",
                urlencode(
                    {
                        "client_id": discord_service._settings.client_id,
                        "response_type": "code",
                        "redirect_uri": pyramid_request.route_url("discord.redirect"),
                        "state": jwt_service.encode_symmetric.return_value,
                        "scope": "identify email guilds.members.read",
                    }
                ),
                "",
            )
        )

    def test_notfound(self, pyramid_request):
        pyramid_request.user = None

        result = DiscordConnectAndLoginViews(pyramid_request).notfound()

        assert result == {}

    def test_login_already_authenticated(self, pyramid_request, user):
        pyramid_request.user = user

        result = DiscordConnectAndLoginViews(pyramid_request).login_already_authenticated()

        assert result.location == pyramid_request.route_url(
            "activity.user_search", username=user.username
        )


@pytest.mark.usefixtures("jwt_service", "discord_service")
class TestDiscordRedirectViews:
    def test_redirect_login(
        self,
        pyramid_request,
        jwt_service,
        discord_service,
        user_service,
        user,
    ):
        pyramid_request.session[STATE_SESSIONKEY] = sentinel.expected_state
        jwt_service.decode_symmetric.return_value = DiscordState(
            action="login",
            rfp=sentinel.rfp,
            next_url=None,
        )
        discord_service.exchange_code_for_token.return_value = {
            "access_token": sentinel.access_token
        }
        discord_service.get_user_info.return_value = {
            "id": "discord_user_id",
            "username": "testuser",
            "email": "test@example.com",
        }
        user_service.fetch_by_identity.return_value = user

        result = DiscordRedirectViews(sentinel.context, pyramid_request).redirect()

        discord_service.sync_guild_memberships.assert_called_once_with(
            user, sentinel.access_token
        )
        assert isinstance(result, HTTPFound)

    def test_redirect_login_new_user(
        self,
        pyramid_request,
        jwt_service,
        discord_service,
        user_service,
    ):
        pyramid_request.session[STATE_SESSIONKEY] = sentinel.expected_state
        jwt_service.decode_symmetric.return_value = DiscordState(
            action="login",
            rfp=sentinel.rfp,
            next_url=None,
        )
        discord_service.exchange_code_for_token.return_value = {
            "access_token": sentinel.access_token
        }
        discord_service.get_user_info.return_value = {
            "id": "discord_user_id",
            "username": "testuser",
            "email": "test@example.com",
        }
        user_service.fetch_by_identity.return_value = None

        result = DiscordRedirectViews(sentinel.context, pyramid_request).redirect()

        assert isinstance(result, HTTPFound)
        assert "signup.discord" in result.location

    def test_redirect_connect(
        self,
        pyramid_request,
        jwt_service,
        discord_service,
        user_service,
        user,
    ):
        pyramid_request.user = user
        pyramid_request.session[STATE_SESSIONKEY] = sentinel.expected_state
        jwt_service.decode_symmetric.return_value = DiscordState(
            action="connect",
            rfp=sentinel.rfp,
            next_url=None,
        )
        discord_service.exchange_code_for_token.return_value = {
            "access_token": sentinel.access_token
        }
        discord_service.get_user_info.return_value = {
            "id": "discord_user_id",
            "username": "testuser",
            "email": "test@example.com",
        }
        user_service.fetch_by_identity.return_value = None

        result = DiscordRedirectViews(sentinel.context, pyramid_request).redirect()

        discord_service.add_identity.assert_called_once_with(
            user,
            provider_unique_id="discord_user_id",
            email="test@example.com",
            name="testuser",
        )
        assert isinstance(result, HTTPFound)

    def test_redirect_missing_state(self, pyramid_request):
        # No state in session
        with pytest.raises(InvalidOAuth2StateParamError):
            DiscordRedirectViews(sentinel.context, pyramid_request).redirect()

    def test_redirect_access_denied(
        self,
        pyramid_request,
        jwt_service,
    ):
        pyramid_request.session[STATE_SESSIONKEY] = sentinel.expected_state
        pyramid_request.params["error"] = "access_denied"

        with pytest.raises(AccessDeniedError):
            DiscordRedirectViews(sentinel.context, pyramid_request).redirect()

    def test_redirect_connect_not_authenticated(
        self,
        pyramid_request,
        jwt_service,
    ):
        pyramid_request.user = None
        pyramid_request.session[STATE_SESSIONKEY] = sentinel.expected_state
        jwt_service.decode_symmetric.return_value = DiscordState(
            action="connect",
            rfp=sentinel.rfp,
            next_url=None,
        )

        with pytest.raises(HTTPForbidden):
            DiscordRedirectViews(sentinel.context, pyramid_request).redirect()

    def test_redirect_login_already_authenticated(
        self,
        pyramid_request,
        jwt_service,
        user,
    ):
        pyramid_request.user = user
        pyramid_request.session[STATE_SESSIONKEY] = sentinel.expected_state
        jwt_service.decode_symmetric.return_value = DiscordState(
            action="login",
            rfp=sentinel.rfp,
            next_url=None,
        )

        with pytest.raises(HTTPForbidden):
            DiscordRedirectViews(sentinel.context, pyramid_request).redirect()

    def test_connect_identity_user_conflict(
        self,
        pyramid_request,
        user,
        factories,
    ):
        other_user = factories.User()
        views = DiscordRedirectViews(sentinel.context, pyramid_request)

        discord_user_info = {"id": "discord_user_id", "username": "testuser"}

        with pytest.raises(UserConflictError):
            views.connect_identity(discord_user_info, other_user)

    def test_notfound(self, pyramid_request):
        pyramid_request.user = None

        result = DiscordRedirectViews(sentinel.context, pyramid_request).notfound()

        assert result == {}

    def test_invalid(self, pyramid_request):
        views = DiscordRedirectViews(sentinel.context, pyramid_request)
        views._context = ValidationError("test error")

        result = views.invalid()

        assert isinstance(result, HTTPFound)

    def test_invalid_token(self, pyramid_request):
        views = DiscordRedirectViews(sentinel.context, pyramid_request)
        views._context = JWTDecodeError("test error")

        result = views.invalid_token()

        assert isinstance(result, HTTPFound)

    def test_denied(self, pyramid_request):
        views = DiscordRedirectViews(sentinel.context, pyramid_request)

        result = views.denied()

        assert isinstance(result, HTTPFound)

    def test_external_request(self, pyramid_request):
        views = DiscordRedirectViews(sentinel.context, pyramid_request)
        views._context = ExternalRequestError(
            request=MagicMock(),
            response=MagicMock(),
        )

        result = views.external_request()

        assert isinstance(result, HTTPFound)

    def test_user_conflict_error(self, pyramid_request):
        views = DiscordRedirectViews(sentinel.context, pyramid_request)

        result = views.user_conflict_error()

        assert isinstance(result, HTTPFound)


@pytest.fixture
def discord_service(mock_service):
    service = mock_service(iface="h.services.DiscordService")
    service._settings = MagicMock(
        client_id=sentinel.client_id,
        client_secret=sentinel.client_secret,
        redirect_uri=sentinel.redirect_uri,
        authorization_url="https://discord.com/api/oauth2/authorize",
        token_url=sentinel.token_url,
        guild_mappings={},
        allowed_guilds=[],
    )
    return service


@pytest.fixture
def user(factories):
    return factories.User()
