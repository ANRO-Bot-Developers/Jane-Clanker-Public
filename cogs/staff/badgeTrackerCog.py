from __future__ import annotations

import logging
from time import perf_counter
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

import config
from features.staff.badgeTracker import rendering, service
from features.staff.badgeTracker.service import BadgeHistory
from features.staff.sessions.Roblox import robloxUsers
from runtime import interaction as interactionRuntime
from runtime import permissions as runtimePermissions

log = logging.getLogger(__name__)

_VIEW_TIMEOUT_SEC = 900


def _extraReviewerRoleIds() -> set[int]:
    roleIds: set[int] = set()
    rawRoleIds = list(getattr(config, "bgCheckMinorReviewRoleIds", []) or [])
    rawRoleIds.append(getattr(config, "bgCheckMinorReviewRoleId", 0))
    for rawRoleId in rawRoleIds:
        try:
            parsedRoleId = int(rawRoleId or 0)
        except (TypeError, ValueError):
            continue
        if parsedRoleId > 0:
            roleIds.add(parsedRoleId)
    return roleIds


def _canUse(member: discord.Member) -> bool:
    # Same audience as /bg-intel.
    extraRoleIds = _extraReviewerRoleIds()
    return (
        runtimePermissions.hasBgCheckCertifiedRole(member)
        or runtimePermissions.hasAdminOrManageGuild(member)
        or any(int(role.id) in extraRoleIds for role in list(member.roles or []))
    )


def _parseDiscordId(rawValue: str | None) -> Optional[int]:
    clean = str(rawValue or "").strip()
    if clean.startswith("<@") and clean.endswith(">"):
        clean = clean[2:-1].lstrip("!")
    if not clean.isdigit():
        return None
    parsed = int(clean)
    return parsed if parsed > 0 else None


async def _denyUnlessAllowed(interaction: discord.Interaction) -> bool:
    if isinstance(interaction.user, discord.Member) and _canUse(interaction.user):
        return True
    await interactionRuntime.safeInteractionReply(
        interaction,
        content="Only the background-check team can use these buttons.",
        ephemeral=True,
    )
    return False


class BadgeListView(discord.ui.View):
    def __init__(self, history: BadgeHistory, *, newestFirst: bool) -> None:
        super().__init__(timeout=_VIEW_TIMEOUT_SEC)
        self.history = history
        self.newestFirst = newestFirst
        self.page = 0
        self._syncButtons()

    def _syncButtons(self) -> None:
        lastPage = rendering.listPageCount(self.history) - 1
        self.firstButton.disabled = self.page <= 0
        self.previousButton.disabled = self.page <= 0
        self.nextButton.disabled = self.page >= lastPage
        self.lastButton.disabled = self.page >= lastPage

    def buildEmbed(self) -> discord.Embed:
        return rendering.buildListEmbed(self.history, page=self.page, newestFirst=self.newestFirst)

    async def _show(self, interaction: discord.Interaction, page: int) -> None:
        self.page = max(0, min(int(page), rendering.listPageCount(self.history) - 1))
        self._syncButtons()
        await interaction.response.edit_message(embed=self.buildEmbed(), view=self)

    @discord.ui.button(emoji="⏮️", style=discord.ButtonStyle.secondary)
    async def firstButton(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await self._show(interaction, 0)

    @discord.ui.button(emoji="◀️", style=discord.ButtonStyle.primary)
    async def previousButton(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await self._show(interaction, self.page - 1)

    @discord.ui.button(emoji="▶️", style=discord.ButtonStyle.primary)
    async def nextButton(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await self._show(interaction, self.page + 1)

    @discord.ui.button(emoji="⏭️", style=discord.ButtonStyle.secondary)
    async def lastButton(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await self._show(interaction, rendering.listPageCount(self.history) - 1)

    @discord.ui.button(label="Flip order", emoji="🔄", style=discord.ButtonStyle.secondary)
    async def flipButton(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        self.newestFirst = not self.newestFirst
        await self._show(interaction, 0)


class BadgeTrackerView(discord.ui.View):
    def __init__(self, history: BadgeHistory) -> None:
        super().__init__(timeout=_VIEW_TIMEOUT_SEC)
        self.history = history
        self.message: discord.Message | None = None
        if not history.awards:
            for item in self.children:
                if isinstance(item, discord.ui.Button):
                    item.disabled = True

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return await _denyUnlessAllowed(interaction)

    async def on_timeout(self) -> None:
        for item in self.children:
            if isinstance(item, discord.ui.Button):
                item.disabled = True
        if self.message is not None:
            await interactionRuntime.safeMessageEdit(self.message, view=self)

    async def _sendList(self, interaction: discord.Interaction, *, newestFirst: bool) -> None:
        listView = BadgeListView(self.history, newestFirst=newestFirst)
        await interactionRuntime.safeInteractionReply(
            interaction,
            embed=listView.buildEmbed(),
            view=listView,
            ephemeral=True,
        )

    @discord.ui.button(label="Stats", emoji="📊", style=discord.ButtonStyle.primary)
    async def statsButton(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await interactionRuntime.safeInteractionReply(
            interaction,
            embed=rendering.buildStatsEmbed(self.history),
            ephemeral=True,
        )

    @discord.ui.button(label="Oldest", emoji="📜", style=discord.ButtonStyle.secondary)
    async def oldestButton(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await self._sendList(interaction, newestFirst=False)

    @discord.ui.button(label="Newest", emoji="🆕", style=discord.ButtonStyle.secondary)
    async def newestButton(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await self._sendList(interaction, newestFirst=True)


class BadgeTrackerCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    def _roverGuildId(self, interaction: discord.Interaction) -> Optional[int]:
        try:
            mainGuildId = int(getattr(config, "serverId", 0) or 0)
        except (TypeError, ValueError):
            mainGuildId = 0
        if mainGuildId > 0:
            return mainGuildId
        return int(interaction.guild.id) if interaction.guild else None

    @app_commands.command(
        name="bc",
        description="Graph a Roblox user's badge history for background checks.",
    )
    @app_commands.guild_only()
    @app_commands.describe(
        member="Discord member mention or user ID. Optional if a Roblox username is supplied.",
        roblox_username="Roblox username. Takes priority over the member's linked account.",
    )
    @app_commands.rename(roblox_username="roblox-username")
    async def bc(
        self,
        interaction: discord.Interaction,
        member: str | None = None,
        roblox_username: str | None = None,
    ) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return await self._safeEphemeral(interaction, "This command can only be used inside a server.")
        if not _canUse(interaction.user):
            return await self._safeEphemeral(interaction, "You do not have permission to run badge checks.")
        cleanUsername = str(roblox_username or "").strip()
        cleanMember = str(member or "").strip()
        discordUserId = _parseDiscordId(cleanMember)
        if cleanMember and discordUserId is None:
            return await self._safeEphemeral(interaction, "Please provide a valid Discord member mention or user ID.")
        if discordUserId is None and not cleanUsername:
            return await self._safeEphemeral(
                interaction,
                "Please provide a Discord member mention, a Discord user ID, or a Roblox username.",
            )

        await interactionRuntime.safeInteractionDefer(interaction, ephemeral=False, thinking=True)
        startedAt = perf_counter()
        if cleanUsername:
            lookup = await robloxUsers.fetchRobloxUserByUsername(cleanUsername)
        else:
            lookup = await robloxUsers.fetchRobloxUser(int(discordUserId), guildId=self._roverGuildId(interaction))
        if not lookup.robloxId:
            return await self._followupError(
                interaction,
                lookup.error or "I couldn't find a Roblox account for that user.",
            )

        try:
            history = await service.fetchBadgeHistory(int(lookup.robloxId), str(lookup.robloxUsername or lookup.robloxId))
        except Exception:
            log.exception("Badge tracking failed for Roblox user %s.", lookup.robloxId)
            return await self._followupError(interaction, "Badge tracking failed internally. Check Jane's logs.")
        if history.totalBadges <= 0 and history.error:
            return await self._followupError(interaction, history.error)

        embed = rendering.buildTrackingEmbed(
            history,
            elapsedSec=perf_counter() - startedAt,
            requestedBy=str(interaction.user.display_name),
        )
        graphFile = rendering.buildGraphFile(history)
        if graphFile is not None:
            embed.set_image(url=f"attachment://{graphFile.filename}")
        view = BadgeTrackerView(history)
        sent = await interactionRuntime.safeInteractionReply(
            interaction,
            embed=embed,
            file=graphFile,
            view=view,
            ephemeral=False,
            allowedMentions=discord.AllowedMentions.none(),
        )
        if sent:
            try:
                view.message = await interaction.original_response()
            except (discord.NotFound, discord.HTTPException):
                view.message = None

    async def _followupError(self, interaction: discord.Interaction, message: str) -> None:
        await interactionRuntime.safeInteractionReply(interaction, content=message, ephemeral=False)

    async def _safeEphemeral(self, interaction: discord.Interaction, message: str) -> None:
        await interactionRuntime.safeInteractionReply(
            interaction,
            content=message,
            ephemeral=True,
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(BadgeTrackerCog(bot))
