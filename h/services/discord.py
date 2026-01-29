"""Service for Discord OAuth2 authentication and guild membership syncing."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from h.models import User, UserIdentity
from h.models.user_identity import IdentityProvider
from h.services.exceptions import ExternalRequestError
from h.services.http import HTTPService

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from h.services import GroupMembersService, JWTService, UserService


@dataclass
class DiscordServiceSettings:
    """Settings for DiscordService."""

    client_id: str
    """Our Discord OAuth2 client ID."""

    client_secret: str
    """Our Discord OAuth2 client secret."""

    redirect_uri: str
    """Our Discord OAuth2 redirect URI."""

    authorization_url: str
    """Discord's OAuth2 authorization endpoint URL."""

    token_url: str
    """Discord's OAuth2 token endpoint URL."""

    guild_mappings: dict[str, str]
    """Mapping of Discord guild IDs to Hypothesis group pubids.

    Dict keys are Discord guild IDs (as strings), values are Hypothesis group pubids.
    """

    allowed_guilds: list[str]
    """List of Discord guild IDs to check membership for.

    Only guilds in this list will be checked for user membership.
    """


class DiscordService:
    """Service for Discord OAuth2 authentication and guild membership syncing."""

    DISCORD_API_BASE = "https://discord.com/api"

    def __init__(
        self,
        db: Session,
        settings: DiscordServiceSettings,
        http_service: HTTPService,
        user_service: UserService,
        group_members_service: GroupMembersService,
    ) -> None:
        self._db = db
        self._settings = settings
        self._http = http_service
        self._user_service = user_service
        self._group_members = group_members_service

    def exchange_code_for_token(self, code: str) -> dict:
        """Exchange OAuth2 authorization code for access token.

        :param code: The authorization code from Discord's OAuth2 callback.
        :return: Dict containing the token response with 'access_token' key.
        :raises ExternalRequestError: If the token exchange fails.
        """
        response = self._http.post(
            self._settings.token_url,
            data={
                "client_id": self._settings.client_id,
                "client_secret": self._settings.client_secret,
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": self._settings.redirect_uri,
            },
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        return response.json()

    def get_user_info(self, access_token: str) -> dict:
        """Get user info from Discord API.

        :param access_token: The OAuth2 access token.
        :return: Dict containing user info with keys: id, username, email, etc.
        :raises ExternalRequestError: If the API request fails.
        """
        response = self._http.get(
            f"{self.DISCORD_API_BASE}/users/@me",
            headers={
                "Authorization": f"Bearer {access_token}",
            },
        )
        return response.json()

    def get_user_guilds(self, access_token: str) -> list[dict]:
        """Get list of guilds the user is a member of.

        Only returns guilds that are in the allowed_guilds list.

        :param access_token: The OAuth2 access token.
        :return: List of guild dicts the user belongs to from allowed_guilds.
        :raises ExternalRequestError: If the API request fails.
        """
        response = self._http.get(
            f"{self.DISCORD_API_BASE}/users/@me/guilds",
            headers={
                "Authorization": f"Bearer {access_token}",
            },
        )
        all_guilds = response.json()

        # Filter to only include guilds in allowed_guilds
        allowed_guild_ids = set(self._settings.allowed_guilds)
        return [g for g in all_guilds if g.get("id") in allowed_guild_ids]

    def sync_guild_memberships(self, user: User, access_token: str) -> list[str]:
        """Sync user's Hypothesis group membership based on Discord guilds.

        For each Discord guild the user is a member of that has a mapped
        Hypothesis group, add the user to that group.

        :param user: The Hypothesis user to sync memberships for.
        :param access_token: The Discord OAuth2 access token.
        :return: List of group pubids the user was added to.
        """
        from h.models import Group

        user_guilds = self.get_user_guilds(access_token)
        user_guild_ids = {g.get("id") for g in user_guilds}

        joined_groups = []

        for guild_id, group_pubid in self._settings.guild_mappings.items():
            if guild_id not in user_guild_ids:
                continue

            # Look up the Hypothesis group
            group = self._db.query(Group).filter_by(pubid=group_pubid).one_or_none()
            if not group:
                continue

            # Check if user is already a member
            existing = self._group_members.get_membership(group, user)
            if existing:
                continue

            # Add user to group
            self._group_members.member_join(group, user.userid)
            joined_groups.append(group_pubid)

        return joined_groups

    def add_identity(
        self,
        user: User,
        provider_unique_id: str,
        email: str | None = None,
        name: str | None = None,
    ) -> None:
        """Add a Discord identity to a user.

        :param user: The Hypothesis user to add the identity to.
        :param provider_unique_id: The Discord user ID.
        :param email: The user's Discord email (if available).
        :param name: The user's Discord username.
        """
        self._db.add(
            UserIdentity(
                user=user,
                provider=IdentityProvider.DISCORD,
                provider_unique_id=provider_unique_id,
                email=email,
                name=name,
            )
        )

    def get_identity(self, user: User) -> UserIdentity | None:
        """Get the Discord identity for a user.

        :param user: The Hypothesis user to look up.
        :return: The UserIdentity if found, None otherwise.
        """
        from sqlalchemy import select

        return self._db.execute(
            select(UserIdentity).where(
                UserIdentity.user_id == user.id,
                UserIdentity.provider == IdentityProvider.DISCORD,
            )
        ).scalar()


def factory(_context, request) -> DiscordService:
    """Create a DiscordService instance."""
    settings = request.registry.settings

    # Parse guild mappings from settings
    # Format: "guild_id1:group_pubid1,guild_id2:group_pubid2"
    guild_mappings_raw = settings.get("discord_guild_mappings", "")
    guild_mappings = {}
    if guild_mappings_raw:
        for mapping in guild_mappings_raw.split(","):
            if ":" in mapping:
                guild_id, group_pubid = mapping.strip().split(":", 1)
                guild_mappings[guild_id.strip()] = group_pubid.strip()

    # Parse allowed guilds from settings
    # Format: "guild_id1,guild_id2"
    allowed_guilds_raw = settings.get("discord_allowed_guilds", "")
    allowed_guilds = [
        g.strip() for g in allowed_guilds_raw.split(",") if g.strip()
    ]

    return DiscordService(
        db=request.db,
        settings=DiscordServiceSettings(
            client_id=settings.get("discord_clientid", ""),
            client_secret=settings.get("discord_clientsecret", ""),
            redirect_uri=request.route_url("discord.redirect"),
            authorization_url=settings.get(
                "discord_authorizationurl", "https://discord.com/api/oauth2/authorize"
            ),
            token_url=settings.get(
                "discord_tokenurl", "https://discord.com/api/oauth2/token"
            ),
            guild_mappings=guild_mappings,
            allowed_guilds=allowed_guilds,
        ),
        http_service=request.find_service(HTTPService),
        user_service=request.find_service(name="user"),
        group_members_service=request.find_service(name="group_members"),
    )
