from __future__ import annotations

import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from cogs.staff import badgeTrackerCog
from features.staff.badgeTracker import rendering, service
from features.staff.badgeTracker.service import BadgeAward, BadgeHistory
from features.staff.sessions.Roblox.robloxModels import RobloxBadgeAwardsResult, RobloxUserBadgesResult


def _award(badgeId: int, isoDate: str, name: str | None = None) -> BadgeAward:
    return BadgeAward(badgeId, service.parseAwardDate(isoDate), name)


def _history(awards: list[BadgeAward], **kwargs) -> BadgeHistory:
    return BadgeHistory(1, "Tester", totalBadges=len(awards), awards=awards, **kwargs)


class BuildAwardsTests(unittest.TestCase):
    def test_sorts_oldest_first_and_counts_undated(self) -> None:
        awards, undated = service.buildAwards(
            [
                {"id": 3, "awardedDate": "2024-05-01T00:00:00Z", "name": "Late"},
                {"id": 1, "awardedDate": "2020-01-01T00:00:00Z"},
                {"id": 2},
                {"id": 1, "awardedDate": "2020-01-01T00:00:00Z"},
            ]
        )
        self.assertEqual([award.badgeId for award in awards], [1, 3])
        self.assertEqual(awards[1].name, "Late")
        self.assertEqual(undated, 1)

    def test_fills_missing_dates_from_award_rows(self) -> None:
        awards, undated = service.buildAwards(
            [{"id": 2}, {"id": 5}],
            [{"badgeId": 2, "awardedDate": "2022-02-02T00:00:00Z"}],
        )
        self.assertEqual([award.badgeId for award in awards], [2])
        self.assertEqual(undated, 1)


class FetchBadgeHistoryTests(unittest.IsolatedAsyncioTestCase):
    async def test_backfills_undated_badges_and_flags_truncation(self) -> None:
        badges = [
            {"id": 10, "awardedDate": "2021-01-01T00:00:00Z"},
            {"id": 11},
        ]
        awardsMock = AsyncMock(
            return_value=RobloxBadgeAwardsResult([{"badgeId": 11, "awardedDate": "2023-03-03T00:00:00Z"}], 200)
        )
        with (
            patch.object(
                service.robloxBadges,
                "fetchRobloxUserBadges",
                AsyncMock(return_value=RobloxUserBadgesResult(badges, 200, nextCursor="more")),
            ),
            patch.object(service.robloxBadges, "fetchRobloxBadgeAwards", awardsMock),
        ):
            history = await service.fetchBadgeHistory(42, "Someone")

        self.assertEqual(awardsMock.await_args.args[1], {11})
        self.assertEqual([award.badgeId for award in history.awards], [10, 11])
        self.assertEqual(history.totalBadges, 2)
        self.assertEqual(history.undatedCount, 0)
        self.assertTrue(history.truncated)


class StatsEmbedTests(unittest.TestCase):
    def test_yearly_rows_peaks_and_year_to_date_marker(self) -> None:
        history = _history(
            [
                _award(1, "2023-04-01T00:00:00Z"),
                _award(2, "2025-06-10T00:00:00Z"),
                _award(3, "2025-06-10T05:00:00Z"),
                _award(4, "2026-01-02T00:00:00Z"),
            ]
        )
        embed = rendering.buildStatsEmbed(history, now=datetime(2026, 10, 14, tzinfo=timezone.utc))
        description = embed.description or ""
        self.assertIn("2024", description)
        self.assertIn("2026*", description)
        self.assertIn("* year to date", description)
        self.assertIn("-100%", description)
        self.assertIn("new", description)
        fields = {field.name: field.value for field in embed.fields}
        self.assertEqual(fields["Total"], "`4`")
        self.assertEqual(fields["Active Years"], "`3`")
        self.assertEqual(fields["Avg / Year"], "`1.0` over 4y")
        self.assertEqual(fields["Peak Year"], "`2025` (2)")
        self.assertEqual(fields["Busiest Day"], "`2025-06-10` (2)")
        self.assertEqual(fields["First Badge"], "`2023-04-01`")


class ListEmbedTests(unittest.TestCase):
    def test_pages_and_flip_order(self) -> None:
        awards = [_award(index, f"2020-01-{index:02d}T00:00:00Z") for index in range(1, 26)]
        history = _history(awards)
        self.assertEqual(rendering.listPageCount(history), 3)

        oldest = rendering.buildListEmbed(history, page=0, newestFirst=False)
        self.assertIn("Oldest → Newest", oldest.title)
        self.assertTrue((oldest.description or "").startswith("`#1` `2020-01-01`"))
        self.assertIn("badges/1)", oldest.description or "")
        self.assertIn("Page 1/3", oldest.footer.text)

        newest = rendering.buildListEmbed(history, page=99, newestFirst=True)
        self.assertIn("Page 3/3", newest.footer.text)
        self.assertIn("#1 is the newest", newest.footer.text)
        self.assertIn("`2020-01-01`", newest.description or "")


class GraphTests(unittest.TestCase):
    def test_graph_renders_png(self) -> None:
        history = _history(
            [_award(index, f"20{17 + index % 9}-0{1 + index % 9}-15T00:00:00Z") for index in range(200)]
        )
        graph = rendering.buildGraphFile(history)
        self.assertIsNotNone(graph)
        self.assertTrue(graph.fp.read(8).startswith(b"\x89PNG"))

    def test_no_graph_without_dated_badges(self) -> None:
        self.assertIsNone(rendering.buildGraphFile(_history([])))


class PermissionTests(unittest.TestCase):
    def _member(self, *roleIds: int) -> SimpleNamespace:
        return SimpleNamespace(roles=[SimpleNamespace(id=roleId) for roleId in roleIds])

    def test_bg_certified_or_minor_reviewer_allowed(self) -> None:
        with (
            patch.object(badgeTrackerCog.runtimePermissions, "hasBgCheckCertifiedRole", return_value=False),
            patch.object(badgeTrackerCog.runtimePermissions, "hasAdminOrManageGuild", return_value=False),
            patch.object(badgeTrackerCog.config, "bgCheckMinorReviewRoleIds", [77], create=True),
        ):
            self.assertTrue(badgeTrackerCog._canUse(self._member(77)))
            self.assertFalse(badgeTrackerCog._canUse(self._member(5)))
        with patch.object(badgeTrackerCog.runtimePermissions, "hasBgCheckCertifiedRole", return_value=True):
            self.assertTrue(badgeTrackerCog._canUse(self._member()))

    def test_parse_discord_id(self) -> None:
        self.assertEqual(badgeTrackerCog._parseDiscordId("<@!123>"), 123)
        self.assertIsNone(badgeTrackerCog._parseDiscordId("not-an-id"))


if __name__ == "__main__":
    unittest.main()
