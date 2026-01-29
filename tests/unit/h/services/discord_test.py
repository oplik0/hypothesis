from unittest.mock import sentinel

import pytest
from sqlalchemy import select

from h.models import Group, UserIdentity
from h.models.user_identity import IdentityProvider
from h.services.discord import (
    DiscordService,
    DiscordServiceSettings,
    factory,
)


class TestDiscordService:
    def test_exchange_code_for_token(self, client, http_service):
        http_service.post.return_value.json.return_value = {
            "access_token": sentinel.access_token,
            "token_type": "Bearer",
        }

        result = client.exchange_code_for_token(sentinel.code)

        http_service.post.assert_called_once_with(
            sentinel.token_url,
            data={
                "client_id": sentinel.client_id,
                "client_secret": sentinel.client_secret,
                "grant_type": "authorization_code",
                "code": sentinel.code,
                "redirect_uri": sentinel.redirect_uri,
            },
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        assert result == http_service.post.return_value.json.return_value

    def test_get_user_info(self, client, http_service):
        http_service.get.return_value.json.return_value = {
            "id": "123456789",
            "username": "testuser",
            "email": "test@example.com",
        }

        result = client.get_user_info(sentinel.access_token)

        http_service.get.assert_called_once_with(
            "https://discord.com/api/users/@me",
            headers={"Authorization": "Bearer sentinel.access_token"},
        )
        assert result == http_service.get.return_value.json.return_value

    def test_get_user_guilds(self, client, http_service):
        http_service.get.return_value.json.return_value = [
            {"id": "guild1", "name": "Guild 1"},
            {"id": "guild3", "name": "Guild 3"},
        ]

        result = client.get_user_guilds(sentinel.access_token)

        http_service.get.assert_called_once_with(
            "https://discord.com/api/users/@me/guilds",
            headers={"Authorization": "Bearer sentinel.access_token"},
        )
        # Should only return guilds in allowed_guilds
        assert result == [{"id": "guild1", "name": "Guild 1"}]

    def test_sync_guild_memberships(self, client, db_session, user, factories):
        # Create a group with matching pubid
        group = factories.Group(pubid="group1")
        db_session.add(group)
        db_session.flush()

        # Mock get_user_guilds to return guilds the user is in
        client.get_user_guilds = lambda access_token: [
            {"id": "guild1", "name": "Guild 1"}
        ]

        result = client.sync_guild_memberships(user, sentinel.access_token)

        assert result == ["group1"]
        # Verify user was added to group
        membership = client._group_members.get_membership(group, user)
        assert membership is not None

    def test_sync_guild_memberships_already_member(self, client, db_session, user, factories):
        # Create a group and add user as member
        group = factories.Group(pubid="group1")
        db_session.add(group)
        db_session.flush()
        client._group_members.member_join(group, user.userid)

        # Mock get_user_guilds
        client.get_user_guilds = lambda access_token: [
            {"id": "guild1", "name": "Guild 1"}
        ]

        result = client.sync_guild_memberships(user, sentinel.access_token)

        # Should not add again
        assert result == []

    def test_sync_guild_memberships_not_in_guild(self, client, db_session, user, factories):
        # Create a group
        group = factories.Group(pubid="group1")
        db_session.add(group)
        db_session.flush()

        # Mock get_user_guilds to return empty (user not in any guilds)
        client.get_user_guilds = lambda access_token: []

        result = client.sync_guild_memberships(user, sentinel.access_token)

        # Should not add to group
        assert result == []
        membership = client._group_members.get_membership(group, user)
        assert membership is None

    def test_add_identity(self, client, db_session, user, matchers):
        client.add_identity(
            user,
            provider_unique_id="test_discord_id",
            email="test@example.com",
            name="Test User",
        )

        assert list(db_session.execute(select(UserIdentity)).scalars()) == [
            matchers.InstanceOf(
                UserIdentity,
                provider=IdentityProvider.DISCORD,
                provider_unique_id="test_discord_id",
                email="test@example.com",
                name="Test User",
                user_id=user.id,
            )
        ]

    def test_get_identity(self, db_session, client, user):
        identity = UserIdentity(
            user=user,
            provider=IdentityProvider.DISCORD,
            provider_unique_id="test_discord_id",
        )
        db_session.add(identity)
        db_session.flush()

        result = client.get_identity(user)

        assert result == identity

    def test_get_identity_when_no_matching_identity(self, client, user):
        result = client.get_identity(user)

        assert result is None

    @pytest.fixture
    def client(
        self,
        db_session,
        http_service,
        user_service,
        group_members_service,
    ):
        return DiscordService(
            db_session,
            settings=DiscordServiceSettings(
                client_id=sentinel.client_id,
                client_secret=sentinel.client_secret,
                redirect_uri=sentinel.redirect_uri,
                authorization_url=sentinel.authorization_url,
                token_url=sentinel.token_url,
                guild_mappings={"guild1": "group1", "guild2": "group2"},
                allowed_guilds=["guild1", "guild2"],
            ),
            http_service=http_service,
            user_service=user_service,
            group_members_service=group_members_service,
        )

    @pytest.fixture
    def user(self, factories):
        return factories.User()


class TestFactory:
    def test_it(
        self,
        db_session,
        pyramid_request,
        DiscordService,
        http_service,
        user_service,
        group_members_service,
    ):
        settings = pyramid_request.registry.settings
        settings["discord_clientid"] = sentinel.client_id
        settings["discord_clientsecret"] = sentinel.client_secret
        settings["discord_authorizationurl"] = sentinel.authorization_url
        settings["discord_tokenurl"] = sentinel.token_url
        settings["discord_guild_mappings"] = "guild1:group1,guild2:group2"
        settings["discord_allowed_guilds"] = ["guild1", "guild2"]

        result = factory(sentinel.context, pyramid_request)

        DiscordService.assert_called_once_with(
            db=db_session,
            settings=DiscordServiceSettings(
                client_id=sentinel.client_id,
                client_secret=sentinel.client_secret,
                redirect_uri=pyramid_request.route_url("discord.redirect"),
                authorization_url=sentinel.authorization_url,
                token_url=sentinel.token_url,
                guild_mappings={"guild1": "group1", "guild2": "group2"},
                allowed_guilds=["guild1", "guild2"],
            ),
            http_service=http_service,
            user_service=user_service,
            group_members_service=group_members_service,
        )
        assert result == DiscordService.return_value

    @pytest.fixture(autouse=True)
    def DiscordService(self, patch):
        return patch("h.services.discord.DiscordService")

    @pytest.fixture(autouse=True)
    def routes(self, pyramid_config):
        pyramid_config.add_route("discord.redirect", "/discord/redirect")


@pytest.fixture
def group_members_service(mock_service):
    return mock_service(name="group_members")
