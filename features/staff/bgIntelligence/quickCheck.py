from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any, Optional

import aiohttp
import discord

import config
from features.staff.bgIntelligence import externalSources
from features.staff.bgIntelligence.externalSources import ExternalSourceResult

_embedDescriptionLimit = 4000
_taseGuildDisplayLimit = 15
_rotectorNotice = (
    "Rotector is not affiliated with TASEbot or Jane, and neither can control the data its API provides. "
    "Verify flags before acting. You can appeal at [rotector.com](https://rotector.com)."
)
_skipReasons = {
    "disabled": "is disabled",
    "missing_token": "was not checked because no API token is configured",
    "missing_api_key": "was not checked because no Rayward API key is configured",
    "no_discord_user": "was not checked because no Discord ID was provided",
}


async def runQuickCheck(
    discordUserId: int,
    *,
    configModule: Any = config,
) -> tuple[ExternalSourceResult, ExternalSourceResult]:
    async with aiohttp.ClientSession() as session:
        results = await asyncio.gather(
            externalSources.scanTase(discordUserId=int(discordUserId), session=session, configModule=configModule),
            externalSources.scanRotectorDiscord(
                discordUserId=int(discordUserId),
                robloxUserId=0,
                session=session,
                configModule=configModule,
            ),
            return_exceptions=True,
        )
    normalized: list[ExternalSourceResult] = []
    for source, result in zip(("TASE", "Rotector"), results):
        if isinstance(result, ExternalSourceResult):
            normalized.append(result)
        else:
            normalized.append(
                ExternalSourceResult(source, "ERROR", "discord", int(discordUserId), [], {}, str(result) or "Lookup failed.")
            )
    return normalized[0], normalized[1]


def _epochSeconds(value: Any) -> Optional[int]:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    else:
        text = str(value).strip()
        if not text:
            return None
        try:
            number = float(text)
        except ValueError:
            try:
                parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
            except ValueError:
                return None
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return int(parsed.timestamp())
    if number <= 0:
        return None
    # Millisecond timestamps
    if number > 100_000_000_000:
        number /= 1000
    return int(number)


def _relativeTime(value: Any) -> str:
    epoch = _epochSeconds(value)
    if epoch is None:
        return "`unknown`"
    return f"<t:{epoch}:R>"


def _cleanName(value: Any, fallback: str) -> str:
    text = discord.utils.escape_markdown(str(value or "").strip())
    return text[:120] or fallback


def _number(value: Any) -> str:
    try:
        number = float(value or 0)
    except (TypeError, ValueError):
        return "0"
    return f"{number:g}"


def _baseEmbed(*, title: str, userId: int, avatarUrl: str | None, color: discord.Color) -> tuple[discord.Embed, list[str]]:
    embed = discord.Embed(title=title[:256], color=color)
    if avatarUrl:
        embed.set_thumbnail(url=avatarUrl)
    return embed, [f"User ID: `{int(userId)}`"]


def _finish(
    embed: discord.Embed,
    header: list[str],
    blocks: list[str],
    *,
    footer: str = "",
    totalCount: int = 0,
) -> discord.Embed:
    description = "\n".join(header)
    shown = 0
    for block in blocks:
        candidate = f"{description}\n\n{block}"
        if len(candidate) + len(footer) + 60 > _embedDescriptionLimit:
            break
        description = candidate
        shown += 1
    hidden = max(int(totalCount or 0), len(blocks)) - shown
    if hidden > 0:
        description += f"\n\n*+{hidden} more not shown.*"
    if footer:
        description += f"\n\n{footer}"
    embed.description = description
    return embed


def _unavailableLine(source: str, result: ExternalSourceResult) -> str | None:
    status = str(result.status or "").upper()
    if status == "ERROR":
        detail = str(result.error or "").strip()[:300]
        suffix = f" {detail}" if detail else ""
        return f"**{source} lookup failed; this user's status is unknown.**{suffix}"
    if status == "SKIPPED":
        reason = _skipReasons.get(str((result.summary or {}).get("reason") or ""), "was not checked")
        return f"**{source} {reason}.**"
    return None


def _taseGuildBlock(guild: dict[str, Any]) -> str:
    detail = guild.get("detail") if isinstance(guild.get("detail"), dict) else {}
    typeNames = [str(value).split(":", 1)[0].strip() for value in list(guild.get("types") or [])]
    typeText = ", ".join(f"`{name}`" for name in typeNames if name) or "`Unknown`"
    return "\n".join(
        [
            f"**{_cleanName(guild.get('name'), 'Unnamed server')}**",
            f"Score: `{_number(guild.get('score'))}` | Type: {typeText} | "
            f"First Seen: {_relativeTime(guild.get('firstSeen'))} | Last Seen: {_relativeTime(guild.get('lastSeen'))}",
            f"Messages: `{_number(detail.get('messages'))}` | Typing: `{_number(detail.get('typing'))}` | "
            f"Interaction: `{_number(detail.get('interaction'))}` | Indirect: `{_number(detail.get('indirect'))}`",
        ]
    )


def buildTaseEmbed(
    *,
    displayName: str,
    userId: int,
    avatarUrl: str | None,
    result: ExternalSourceResult,
) -> discord.Embed:
    embed, header = _baseEmbed(
        title=f"◆ {displayName}",
        userId=userId,
        avatarUrl=avatarUrl,
        color=discord.Color.dark_grey(),
    )
    unavailable = _unavailableLine("TASE", result)
    if unavailable:
        embed.color = discord.Color.orange()
        return _finish(embed, header, [unavailable])

    match = next((row for row in result.matches if isinstance(row, dict)), None)
    if match is None:
        return _finish(embed, header, ["No TASE guilds found for this user."])

    embed.color = discord.Color.red()
    flags = [
        label
        for key, label in (("pastOffender", "Past offender"), ("appealing", "Appealing"))
        if match.get(key)
    ]
    summaryLine = f"Total score: `{_number(match.get('scoreSum'))}` | Guilds: `{int(match.get('guildCount') or 0)}`"
    if flags:
        summaryLine += f" | {', '.join(flags)}"
    header.append(summaryLine)

    guilds = [row for row in list(match.get("guilds") or match.get("topGuilds") or []) if isinstance(row, dict)]
    if not guilds:
        return _finish(embed, header, ["TASE has a record for this user but listed no guilds."])
    blocks = [_taseGuildBlock(guild) for guild in guilds[:_taseGuildDisplayLimit]]
    totalCount = max(int(match.get("guildCount") or 0), len(guilds))
    return _finish(embed, header, blocks, totalCount=totalCount)


def _rotectorGuildBlock(guild: dict[str, Any], reasonTitle: str) -> str:
    pieces = [f"Reason: `{reasonTitle}`"]
    if guild.get("joinedAt"):
        pieces.append(f"Joined: {_relativeTime(guild.get('joinedAt'))}")
    seen = guild.get("lastSeen") or guild.get("firstSeen")
    if seen:
        pieces.append(f"Last Seen: {_relativeTime(seen)}")
    return f"**{_cleanName(guild.get('safeName'), 'Tracked server')}**\n{' | '.join(pieces)}"


def buildRotectorEmbed(
    *,
    displayName: str,
    userId: int,
    avatarUrl: str | None,
    result: ExternalSourceResult,
) -> discord.Embed:
    embed, header = _baseEmbed(
        title=f"◆ {displayName} — Rotector",
        userId=userId,
        avatarUrl=avatarUrl,
        color=discord.Color.dark_grey(),
    )
    unavailable = _unavailableLine("Rotector", result)
    if unavailable:
        embed.color = discord.Color.orange()
        return _finish(embed, header, [unavailable], footer=_rotectorNotice)

    match = next((row for row in result.matches if isinstance(row, dict)), None)
    if match is None:
        flagName = str((result.summary or {}).get("flagName") or "Unflagged")
        line = "No Rotector flag on record yet. This does not mean the user is clean."
        if flagName != "Unflagged":
            line = f"Rotector status: **{flagName}**. No finding on record yet. This does not mean the user is clean."
        return _finish(embed, header, [line], footer=_rotectorNotice)

    embed.color = discord.Color.red() if match.get("actionable") else discord.Color.orange()
    flagName = str(match.get("flagName") or "Flagged")
    statusLabel = str(match.get("statusLabel") or "").strip()
    header.append(f"◆ {flagName} — {statusLabel}" if statusLabel else f"◆ {flagName}")
    reasons = [row for row in list(match.get("reasons") or []) if isinstance(row, dict)]
    for reason in reasons:
        for summary in list(reason.get("summaries") or [])[:1]:
            header.append(discord.utils.escape_markdown(str(summary)))

    blocks: list[str] = []
    for reason in reasons:
        title = str(reason.get("title") or "Reason").strip()
        guilds = [row for row in list(reason.get("guilds") or []) if isinstance(row, dict)]
        if guilds:
            blocks.extend(_rotectorGuildBlock(guild, title) for guild in guilds)
        else:
            detectors = ", ".join(str(value) for value in list(reason.get("detectors") or []))
            blocks.append(f"**{discord.utils.escape_markdown(title)}**" + (f"\nDetected by: {detectors}" if detectors else ""))
    provisional = [str(value) for value in list(match.get("provisionalReasons") or []) if str(value).strip()]
    if provisional:
        blocks.append(f"Provisional reasons: {', '.join(provisional)}")
    linked = [row for row in list(match.get("linkedRobloxAccounts") or []) if isinstance(row, dict)]
    if linked:
        linkedText = ", ".join(
            f"`{row.get('robloxUsername') or row.get('robloxUserId')}` ({row.get('flagName') or 'Flagged'})"
            for row in linked
        )
        blocks.append(f"Linked Roblox accounts: {linkedText}")
    return _finish(embed, header, blocks, footer=_rotectorNotice)


def buildEmbeds(
    *,
    displayName: str,
    userId: int,
    avatarUrl: str | None,
    taseResult: ExternalSourceResult,
    rotectorResult: ExternalSourceResult,
) -> list[discord.Embed]:
    cleanName = _cleanName(displayName, str(int(userId)))
    return [
        buildTaseEmbed(displayName=cleanName, userId=userId, avatarUrl=avatarUrl, result=taseResult),
        buildRotectorEmbed(displayName=cleanName, userId=userId, avatarUrl=avatarUrl, result=rotectorResult),
    ]
