from __future__ import annotations

import math
from collections import Counter
from datetime import datetime, timezone
from io import BytesIO
from typing import Optional

import discord
from PIL import Image, ImageDraw, ImageFont

from features.staff.badgeTracker.service import BadgeAward, BadgeHistory


GRAPH_FILENAME = "bc-badges.png"
LIST_PAGE_SIZE = 12
EMBED_COLOR = 0xF1C40F

_DOT_COLOR = (241, 196, 15, 110)
_BACKGROUND = (0, 0, 0)
_GRID_COLOR = (34, 34, 34)
_TEXT_COLOR = (238, 238, 238)
_BAR_BLOCKS = " ▏▎▍▌▋▊▉█"
_BAR_WIDTH = 10


def _font(size: int) -> ImageFont.ImageFont:
    for fontName in ("arial.ttf", "segoeui.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(fontName, int(size))
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=int(size))
    except TypeError:
        return ImageFont.load_default()


def _niceStep(maxValue: int, targetTicks: int = 8) -> int:
    rough = max(1.0, maxValue / max(1, targetTicks))
    magnitude = 10 ** math.floor(math.log10(rough))
    for multiplier in (1, 2, 5, 10):
        step = multiplier * magnitude
        if step >= rough:
            return int(step)
    return int(10 * magnitude)


def _timeTicks(start: datetime, end: datetime) -> list[tuple[datetime, str]]:
    spanDays = (end - start).days
    if spanDays >= 540:
        return [
            (datetime(year, 1, 1, tzinfo=timezone.utc), str(year))
            for year in range(start.year + 1, end.year + 1)
        ]
    months: list[datetime] = []
    year, month = start.year, start.month
    while True:
        month += 1
        if month > 12:
            year, month = year + 1, 1
        tick = datetime(year, month, 1, tzinfo=timezone.utc)
        if tick > end:
            break
        months.append(tick)
    stride = max(1, math.ceil(len(months) / 10))
    return [(tick, tick.strftime("%b %Y")) for tick in months[::stride]]


def buildGraphFile(history: BadgeHistory, *, filename: str = GRAPH_FILENAME) -> Optional[discord.File]:
    awards = history.awards
    if not awards:
        return None

    width, height = 960, 720
    plotLeft, plotTop, plotRight, plotBottom = 96, 58, 930, 612
    image = Image.new("RGB", (width, height), _BACKGROUND)
    draw = ImageDraw.Draw(image, "RGBA")
    titleFont = _font(24)
    labelFont = _font(18)

    start = awards[0].awardedAt
    end = awards[-1].awardedAt
    spanSeconds = max((end - start).total_seconds(), 86400.0)
    padSeconds = spanSeconds * 0.04
    xMin = start.timestamp() - padSeconds
    xMax = end.timestamp() + padSeconds
    total = len(awards)
    yStep = _niceStep(total)
    yMax = max(yStep, math.ceil(total / yStep) * yStep)
    yPad = yMax * 0.05

    def _x(moment: datetime) -> float:
        return plotLeft + (moment.timestamp() - xMin) / (xMax - xMin) * (plotRight - plotLeft)

    def _y(count: float) -> float:
        return plotBottom - (count + yPad) / (yMax + 2 * yPad) * (plotBottom - plotTop)

    for tick in range(0, yMax + 1, yStep):
        y = _y(tick)
        draw.line((plotLeft, y, plotRight, y), fill=_GRID_COLOR, width=1)
        label = f"{tick:,}"
        draw.text((plotLeft - 12 - draw.textlength(label, font=labelFont), y - 10), label, fill=_TEXT_COLOR, font=labelFont)

    for moment, label in _timeTicks(start, end):
        x = _x(moment)
        if x < plotLeft or x > plotRight:
            continue
        draw.line((x, plotTop, x, plotBottom), fill=_GRID_COLOR, width=1)
        textWidth = int(draw.textlength(label, font=labelFont)) + 4
        labelImage = Image.new("RGBA", (textWidth, 24), (0, 0, 0, 0))
        ImageDraw.Draw(labelImage).text((0, 0), label, fill=_TEXT_COLOR, font=labelFont)
        rotated = labelImage.rotate(45, expand=True, resample=Image.BICUBIC)
        image.paste(rotated, (int(x - rotated.width + 6), plotBottom + 8), rotated)

    radius = 7
    for index, award in enumerate(awards, start=1):
        x, y = _x(award.awardedAt), _y(index)
        draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=_DOT_COLOR)

    title = f"Badge Tracking | {history.robloxUsername}"
    draw.text(((width - draw.textlength(title, font=titleFont)) / 2, 14), title, fill=_TEXT_COLOR, font=titleFont)
    draw.text((14, 10), f"Badges: {total}", fill=_TEXT_COLOR, font=labelFont)
    watermark = "Jane"
    draw.text(
        (plotRight - draw.textlength(watermark, font=titleFont) - 10, plotBottom - 42),
        watermark,
        fill=(238, 238, 238, 140),
        font=titleFont,
    )

    buffer = BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    buffer.seek(0)
    return discord.File(buffer, filename=filename)


def profileUrl(robloxUserId: int) -> str:
    return f"https://www.roblox.com/users/{int(robloxUserId)}/profile"


def badgeUrl(badgeId: int) -> str:
    return f"https://www.roblox.com/badges/{int(badgeId)}"


def buildTrackingEmbed(history: BadgeHistory, *, elapsedSec: float, requestedBy: str) -> discord.Embed:
    embed = discord.Embed(
        description=f"**Badge Tracking for [{history.robloxUsername}]({profileUrl(history.robloxUserId)})**",
        color=EMBED_COLOR,
        timestamp=datetime.now(timezone.utc),
    )
    embed.add_field(name="User ID", value=str(history.robloxUserId), inline=True)
    embed.add_field(name="Total Badges", value=f"`{history.totalBadges:,}`", inline=True)
    embed.add_field(name="Generated in", value=f"`{elapsedSec:.2f}s`", inline=True)
    notes: list[str] = []
    if history.undatedCount:
        notes.append(f"{history.undatedCount:,} badge(s) had no award date and are left off the graph.")
    if history.truncated:
        notes.append("Roblox had more pages than Jane's page cap; older badges may be missing.")
    if history.error:
        notes.append(f"Partial data: {history.error}")
    if not history.awards:
        notes.append("No dated badges to graph.")
    if notes:
        embed.add_field(name="Notes", value="\n".join(notes)[:1024], inline=False)
    embed.set_footer(text=f"Jane | Requested by {requestedBy}")
    return embed


def _bar(count: int, maxCount: int) -> str:
    if maxCount <= 0 or count <= 0:
        return " " * _BAR_WIDTH
    eighths = max(1, round(count / maxCount * _BAR_WIDTH * 8))
    full, remainder = divmod(eighths, 8)
    bar = "█" * full + (_BAR_BLOCKS[remainder] if remainder else "")
    return bar.ljust(_BAR_WIDTH)


def _yoyText(current: int, previous: Optional[int]) -> str:
    if previous is None:
        return "-"
    if previous <= 0:
        return "new" if current > 0 else "-"
    change = round((current - previous) / previous * 100)
    return f"{change:+d}%"


def buildStatsEmbed(history: BadgeHistory, *, now: Optional[datetime] = None) -> discord.Embed:
    embed = discord.Embed(
        title=f"Yearly Badge Statistics | {history.robloxUsername}",
        color=EMBED_COLOR,
    )
    awards = history.awards
    if not awards:
        embed.description = "No dated badges to summarize."
        return embed

    currentYear = (now or datetime.now(timezone.utc)).year
    yearCounts = Counter(award.awardedAt.year for award in awards)
    firstYear, lastYear = awards[0].awardedAt.year, awards[-1].awardedAt.year
    years = list(range(firstYear, lastYear + 1))
    maxCount = max(yearCounts.values())

    rows = [f"{'Year':<6}{'Badges':>6}  {'':<{_BAR_WIDTH}}  {'YoY':>6}"]
    previous: Optional[int] = None
    for year in years:
        count = int(yearCounts.get(year, 0))
        yearLabel = f"{year}*" if year == currentYear else str(year)
        rows.append(f"{yearLabel:<6}{count:>6}  {_bar(count, maxCount)}  {_yoyText(count, previous):>6}")
        previous = count
    if lastYear == currentYear:
        rows.append("* year to date")
    embed.description = "```\n" + "\n".join(rows) + "\n```"

    total = len(awards)
    spanYears = len(years)
    activeYears = sum(1 for year in years if yearCounts.get(year, 0) > 0)
    peakYear, peakYearCount = max(yearCounts.items(), key=lambda item: (item[1], -item[0]))
    monthCounts = Counter(award.awardedAt.strftime("%Y-%m") for award in awards)
    peakMonth, peakMonthCount = max(monthCounts.items(), key=lambda item: (item[1], item[0]))
    dayCounts = Counter(award.awardedAt.strftime("%Y-%m-%d") for award in awards)
    busiestDay, busiestDayCount = max(dayCounts.items(), key=lambda item: (item[1], item[0]))

    embed.add_field(name="Total", value=f"`{total:,}`", inline=True)
    embed.add_field(name="Avg / Year", value=f"`{total / spanYears:.1f}` over {spanYears}y", inline=True)
    embed.add_field(name="Active Years", value=f"`{activeYears}`", inline=True)
    embed.add_field(name="Peak Year", value=f"`{peakYear}` ({peakYearCount:,})", inline=True)
    embed.add_field(name="Peak Month", value=f"`{peakMonth}` ({peakMonthCount:,})", inline=True)
    embed.add_field(name="Busiest Day", value=f"`{busiestDay}` ({busiestDayCount:,})", inline=True)
    embed.add_field(name="First Badge", value=f"`{awards[0].awardedAt:%Y-%m-%d}`", inline=True)
    embed.add_field(name="Latest Badge", value=f"`{awards[-1].awardedAt:%Y-%m-%d}`", inline=True)
    embed.set_footer(text="Jane | Times are UTC")
    return embed


def listPageCount(history: BadgeHistory) -> int:
    return max(1, math.ceil(len(history.awards) / LIST_PAGE_SIZE))


def _badgeLabel(award: BadgeAward) -> str:
    label = (award.name or f"Badge {award.badgeId}").replace("[", "(").replace("]", ")")
    return label[:60]


def buildListEmbed(history: BadgeHistory, *, page: int, newestFirst: bool) -> discord.Embed:
    direction = "Newest → Oldest" if newestFirst else "Oldest → Newest"
    embed = discord.Embed(
        title=f"Badges | {history.robloxUsername} | {direction}",
        color=EMBED_COLOR,
    )
    ordered: list[BadgeAward] = list(reversed(history.awards)) if newestFirst else list(history.awards)
    pageCount = listPageCount(history)
    page = max(0, min(int(page), pageCount - 1))
    start = page * LIST_PAGE_SIZE
    lines = [
        f"`#{start + offset + 1}` `{award.awardedAt:%Y-%m-%d}` · [{_badgeLabel(award)}]({badgeUrl(award.badgeId)})"
        for offset, award in enumerate(ordered[start : start + LIST_PAGE_SIZE])
    ]
    embed.description = "\n".join(lines) if lines else "No dated badges."
    edge = "newest" if newestFirst else "oldest"
    embed.set_footer(text=f"Page {page + 1}/{pageCount} · {len(ordered):,} badges · #1 is the {edge}")
    return embed

