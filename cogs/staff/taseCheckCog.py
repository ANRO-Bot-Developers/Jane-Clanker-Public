from __future__ import annotations

import logging
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

import config
from features.staff.bgIntelligence import quickCheck
from runtime import interaction as interactionRuntime

log = logging.getLogger(__name__)


def _allowedRoleIds() -> set[int]:
    roleIds: set[int] = set()
    for rawRoleId in list(getattr(config, "taseCheckRoleIds", []) or []):
        try:
            parsedRoleId = int(rawRoleId)
        except (TypeError, ValueError):
            continue
        if parsedRoleId > 0:
            roleIds.add(parsedRoleId)
    return roleIds


def _canUse(member: object) -> bool:
    # Role-only on purpose: no administrator bypass.
    roleIds = _allowedRoleIds()
    if not roleIds:
        return False
    return any(int(role.id) in roleIds for role in list(getattr(member, "roles", None) or []))


def _parseDiscordId(rawValue: str | None) -> Optional[int]:
    clean = str(rawValue or "").strip()
    if clean.startswith("<@") and clean.endswith(">"):
        clean = clean[2:-1].lstrip("!")
    if not clean.isdigit():
        return None
    parsed = int(clean)
    return parsed if parsed > 0 else None


class TaseCheckCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def _fetchUser(self, discordUserId: int) -> discord.User | None:
        user = self.bot.get_user(int(discordUserId))
        if user is not None:
            return user
        try:
            return await self.bot.fetch_user(int(discordUserId))
        except (discord.NotFound, discord.HTTPException):
            return None

    @app_commands.command(
        name="tase-check",
        description="Check a Discord user against TASE and Rotector safety records.",
    )
    @app_commands.guild_only()
    @app_commands.describe(user="Discord user mention or user ID.")
    async def taseCheck(self, interaction: discord.Interaction, user: str) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return await self._safeEphemeral(interaction, "This command can only be used inside a server.")
        if not _canUse(interaction.user):
            return await self._safeEphemeral(interaction, "You do not have permission to run TASE checks.")
        discordUserId = _parseDiscordId(user)
        if discordUserId is None:
            return await self._safeEphemeral(interaction, "Please provide a valid Discord user mention or user ID.")

        await interactionRuntime.safeInteractionDefer(interaction, ephemeral=False, thinking=True)
        try:
            taseResult, rotectorResult = await quickCheck.runQuickCheck(discordUserId)
        except Exception:
            log.exception("TASE check failed for %s", discordUserId)
            await interactionRuntime.safeInteractionReply(
                interaction,
                content="The TASE check failed before any source answered. Try again shortly.",
                ephemeral=False,
            )
            return

        target = await self._fetchUser(discordUserId)
        embeds = quickCheck.buildEmbeds(
            displayName=str(target.name) if target is not None else str(discordUserId),
            userId=discordUserId,
            avatarUrl=str(target.display_avatar.url) if target is not None else None,
            taseResult=taseResult,
            rotectorResult=rotectorResult,
        )
        await interactionRuntime.safeInteractionReply(
            interaction,
            embeds=embeds,
            ephemeral=False,
            allowedMentions=discord.AllowedMentions.none(),
        )

    async def _safeEphemeral(self, interaction: discord.Interaction, message: str) -> None:
        await interactionRuntime.safeInteractionReply(
            interaction,
            content=message,
            ephemeral=True,
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(TaseCheckCog(bot))
