from __future__ import annotations

import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from features.staff.recruitment import outputs


async def _runInline(fn, *args, **kwargs):
    return fn(*args, **kwargs)


class RecruitmentSheetSyncOutcomeTests(unittest.IsolatedAsyncioTestCase):
    async def _sync(self, entries, *, usernames, sheetWriter):
        with (
            patch.object(
                outputs,
                "resolveRobloxUsernamesForDiscordIds",
                AsyncMock(return_value=usernames),
            ),
            patch.object(outputs.taskBudgeter, "runSheetsThread", _runInline),
        ):
            return await outputs.syncApprovedLogEntriesToSheet(
                entries,
                sheetWriter=sheetWriter,
                sheetConfigured=True,
            )

    async def test_sync_reports_an_outcome_for_every_requested_member(self) -> None:
        def sheetWriter(updates, organizeAfter):
            return {
                "updatedUsers": 1,
                "updatedRows": 1,
                "organized": 0,
                "members": [
                    {
                        "robloxUsername": "Alpha",
                        "status": "updated",
                        "row": 10,
                        "monthlyBefore": 12,
                        "monthlyAfter": 15,
                        "patrolsBefore": 3,
                        "patrolsAfter": 3,
                    }
                ],
            }

        result = await self._sync(
            [
                outputs.SheetLogEntry(discordUserId=1, pointsDelta=3),
                outputs.SheetLogEntry(discordUserId=2, pointsDelta=3),
            ],
            usernames={1: "alpha"},
            sheetWriter=sheetWriter,
        )

        byUser = {item["discordUserId"]: item for item in result["members"]}
        self.assertEqual(byUser[1]["status"], "updated")
        self.assertEqual(byUser[1]["row"], 10)
        self.assertEqual(byUser[1]["monthlyAfter"], 15)
        self.assertEqual(byUser[2]["status"], "no-roblox-username")

    async def test_sync_reports_the_exception_when_the_sheet_write_fails(self) -> None:
        def sheetWriter(updates, organizeAfter):
            raise RuntimeError("quota exceeded")

        result = await self._sync(
            [outputs.SheetLogEntry(discordUserId=1, pointsDelta=3)],
            usernames={1: "Alpha"},
            sheetWriter=sheetWriter,
        )

        self.assertEqual(result["error"], "sheet-sync-failed")
        self.assertIn("RuntimeError: quota exceeded", result["errorDetail"])
        self.assertEqual(result["members"][0]["discordUserId"], 1)
        self.assertEqual(result["members"][0]["robloxUsername"], "Alpha")
        self.assertEqual(result["members"][0]["status"], "error")

    async def test_sync_reports_members_when_spreadsheet_is_not_configured(self) -> None:
        with patch.object(outputs, "resolveRobloxUsernamesForDiscordIds", AsyncMock()):
            result = await outputs.syncApprovedLogEntriesToSheet(
                [outputs.SheetLogEntry(discordUserId=1, pointsDelta=3)],
                sheetConfigured=False,
            )

        self.assertEqual(result["skipped"], "missing-spreadsheet")
        self.assertEqual(
            result["members"],
            [{"discordUserId": 1, "status": "skipped", "reason": "missing-spreadsheet"}],
        )


def _outcomeText(embed: discord.Embed) -> str:
    return "\n".join(field.value for field in embed.fields if field.name.startswith("Outcome"))


class RecruitmentAuditEmbedTests(unittest.TestCase):
    def _build(self, sheetResults, **kwargs) -> discord.Embed:
        return outputs.buildRecruitmentAuditEmbed(
            action="Recruitment log approved",
            authorizedBy="<@9>",
            requestedBy="<@1>",
            requestMessageUrl="https://discord.com/channels/1/2/3",
            sheetResults=sheetResults,
            **kwargs,
        )

    def test_updated_member_is_green_and_shows_row_and_before_after(self) -> None:
        embed = self._build(
            [
                {
                    "members": [
                        {
                            "discordUserId": 1,
                            "robloxUsername": "Alpha",
                            "status": "updated",
                            "row": 10,
                            "monthlyBefore": 12,
                            "monthlyAfter": 15,
                            "patrolsBefore": 3,
                            "patrolsAfter": 4,
                        }
                    ]
                }
            ]
        )

        self.assertEqual(embed.color, discord.Color.green())
        text = _outcomeText(embed)
        self.assertIn("<@1> (Alpha) row 10: monthly 12 → 15, patrols 3 → 4", text)

    def test_failed_write_is_red_and_names_the_error(self) -> None:
        embed = self._build(
            [
                {
                    "error": "sheet-sync-failed",
                    "errorDetail": "RuntimeError: quota exceeded",
                    "members": [
                        {"discordUserId": 1, "robloxUsername": "Alpha", "status": "error"}
                    ],
                }
            ]
        )

        self.assertEqual(embed.color, discord.Color.red())
        self.assertIn("<@1> (Alpha): NOT UPDATED", _outcomeText(embed))
        errorField = next(field for field in embed.fields if field.name == "Error")
        self.assertIn("quota exceeded", errorField.value)

    def test_mixed_outcome_is_orange_and_lists_who_was_missed(self) -> None:
        embed = self._build(
            [
                {
                    "members": [
                        {
                            "discordUserId": 1,
                            "robloxUsername": "Alpha",
                            "status": "updated",
                            "row": 10,
                            "monthlyBefore": 0,
                            "monthlyAfter": 5,
                            "patrolsBefore": 0,
                            "patrolsAfter": 1,
                        },
                        {"discordUserId": 2, "status": "no-roblox-username"},
                    ]
                }
            ]
        )

        self.assertEqual(embed.color, discord.Color.orange())
        self.assertIn("<@2>: NOT UPDATED, no Roblox username could be resolved", _outcomeText(embed))

    def test_newly_inserted_row_is_flagged_as_a_warning(self) -> None:
        embed = self._build(
            [
                {
                    "members": [
                        {
                            "discordUserId": 1,
                            "robloxUsername": "Alpha",
                            "status": "inserted",
                            "row": 57,
                            "monthlyBefore": 0,
                            "monthlyAfter": 2,
                            "patrolsBefore": 0,
                            "patrolsAfter": 0,
                        }
                    ]
                }
            ]
        )

        self.assertEqual(embed.color, discord.Color.orange())
        self.assertIn("NEW ROW 57", _outcomeText(embed))

    def test_exception_outside_the_sheet_sync_is_red(self) -> None:
        embed = self._build([], error="ValueError: bad submission")

        self.assertEqual(embed.color, discord.Color.red())
        errorField = next(field for field in embed.fields if field.name == "Error")
        self.assertIn("bad submission", errorField.value)

    def test_long_outcome_is_split_across_fields_within_discord_limits(self) -> None:
        members = [
            {
                "discordUserId": 100000000000000000 + index,
                "robloxUsername": f"Member_{index:02d}_LongName",
                "status": "updated",
                "row": 10 + index,
                "monthlyBefore": 0,
                "monthlyAfter": 5,
                "patrolsBefore": 0,
                "patrolsAfter": 1,
            }
            for index in range(40)
        ]

        embed = self._build([{"members": members}])

        outcomeFields = [field for field in embed.fields if field.name.startswith("Outcome")]
        self.assertGreater(len(outcomeFields), 1)
        self.assertTrue(all(len(field.value) <= 1024 for field in embed.fields))
        self.assertIn("Member_39_LongName", _outcomeText(embed))


class RecruitmentAuditPostTests(unittest.IsolatedAsyncioTestCase):
    async def test_outcome_is_posted_to_the_recruitment_audit_channel(self) -> None:
        channel = MagicMock(spec=discord.TextChannel)
        channel.send = AsyncMock()
        bot = MagicMock()
        bot.get_channel.return_value = channel

        with patch.object(outputs.config, "recruitmentAuditChannelId", 555, create=True):
            await outputs.sendRecruitmentAuditOutcome(
                bot,
                action="Recruitment log approved",
                authorizedBy="<@9>",
                requestedBy="<@1>",
                sheetResults=[{"error": "sheet-sync-failed", "errorDetail": "boom", "members": []}],
            )

        bot.get_channel.assert_called_once_with(555)
        channel.send.assert_awaited_once()
        self.assertEqual(channel.send.await_args.kwargs["embed"].color, discord.Color.red())

    async def test_post_failure_never_propagates(self) -> None:
        channel = MagicMock(spec=discord.TextChannel)
        channel.send = AsyncMock(side_effect=RuntimeError("discord down"))
        bot = MagicMock()
        bot.get_channel.return_value = channel

        with patch.object(outputs.config, "recruitmentAuditChannelId", 555, create=True):
            await outputs.sendRecruitmentAuditOutcome(
                bot,
                action="Recruitment log approved",
                authorizedBy="<@9>",
                sheetResults=[],
            )


if __name__ == "__main__":
    unittest.main()
