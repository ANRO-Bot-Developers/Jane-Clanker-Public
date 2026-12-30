from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional

import config
from features.staff.sessions.Roblox import robloxBadges, robloxPayloads


@dataclass(frozen=True)
class BadgeAward:
    badgeId: int
    awardedAt: datetime
    name: Optional[str] = None


@dataclass
class BadgeHistory:
    robloxUserId: int
    robloxUsername: str
    totalBadges: int = 0
    awards: list[BadgeAward] = field(default_factory=list)
    undatedCount: int = 0
    truncated: bool = False
    error: Optional[str] = None


def parseAwardDate(value: Any) -> Optional[datetime]:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def buildAwards(badges: list[dict], awardRows: list[dict] | None = None) -> tuple[list[BadgeAward], int]:
    """Return chronological awards (oldest first) and the number of badges without a date."""
    extraDates: dict[int, str] = {}
    for row in list(awardRows or []):
        if not isinstance(row, dict):
            continue
        badgeId = robloxPayloads.extractBadgeId(row)
        awardedDate = row.get("awardedDate")
        if badgeId is not None and isinstance(awardedDate, str) and awardedDate.strip():
            extraDates[badgeId] = awardedDate

    awards: list[BadgeAward] = []
    undated = 0
    seenIds: set[int] = set()
    for badge in list(badges or []):
        if not isinstance(badge, dict):
            continue
        badgeId = robloxPayloads.extractBadgeId(badge)
        if badgeId is None or badgeId in seenIds:
            continue
        seenIds.add(badgeId)
        awardedAt = parseAwardDate(badge.get("awardedDate")) or parseAwardDate(extraDates.get(badgeId))
        if awardedAt is None:
            undated += 1
            continue
        name = badge.get("name")
        awards.append(BadgeAward(badgeId, awardedAt, name if isinstance(name, str) and name.strip() else None))
    awards.sort(key=lambda award: (award.awardedAt, award.badgeId))
    return awards, undated


async def fetchBadgeHistory(robloxUserId: int, robloxUsername: str) -> BadgeHistory:
    history = BadgeHistory(int(robloxUserId), str(robloxUsername or robloxUserId))
    try:
        maxPages = int(getattr(config, "bgIntelligenceBadgeHistoryMaxPages", 0))
    except (TypeError, ValueError):
        maxPages = 0
    result = await robloxBadges.fetchRobloxUserBadges(
        int(robloxUserId),
        limit=int(getattr(config, "bgIntelligenceBadgeHistoryPageSize", 100) or 100),
        maxPages=maxPages,
    )
    history.truncated = bool(result.nextCursor)
    history.error = result.error
    badges = list(result.badges or [])
    if not badges:
        return history

    awards, undated = buildAwards(badges)
    if undated:
        datedIds = {award.badgeId for award in awards}
        missingIds = {
            badgeId
            for badgeId in (robloxPayloads.extractBadgeId(badge) for badge in badges if isinstance(badge, dict))
            if badgeId is not None and badgeId not in datedIds
        }
        awardResult = await robloxBadges.fetchRobloxBadgeAwards(
            int(robloxUserId),
            missingIds,
            batchSize=int(getattr(config, "robloxBadgeScanBatchSize", 50) or 50),
        )
        if awardResult.error and not history.error:
            history.error = awardResult.error
        awards, undated = buildAwards(badges, awardResult.badges)

    history.awards = awards
    history.undatedCount = undated
    history.totalBadges = len(awards) + undated
    return history
