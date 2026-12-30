from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from cogs.staff import recruitmentViews


def _interaction() -> MagicMock:
    interaction = MagicMock()
    interaction.user = MagicMock(spec=discord.Member)
    interaction.user.id = 9
    interaction.message = SimpleNamespace(jump_url="https://discord.com/channels/1/2/3")
    return interaction


class RecruitmentReviewAuditTests(unittest.IsolatedAsyncioTestCase):
    async def _approve(self, view, *, queueApprovalPoints):
        submission = {"status": "PENDING", "submitterId": 1, "points": 3}
        with (
            patch.object(view, "_canReview", return_value=True),
            patch.object(view, "_getSubmission", AsyncMock(return_value=submission)),
            patch.object(view, "_updateSubmissionStatus", AsyncMock()),
            patch.object(view, "_queueApprovalPoints", queueApprovalPoints),
            patch.object(view, "_buildSubmissionEmbed", AsyncMock(return_value=None)),
            patch.object(recruitmentViews, "_safeInteractionReply", AsyncMock()),
            patch.object(recruitmentViews, "_safeInteractionDefer", AsyncMock()),
            patch.object(
                recruitmentViews.recruitmentOutputs,
                "sendRecruitmentSheetChangeLog",
                AsyncMock(),
            ) as changeLog,
            patch.object(
                recruitmentViews.recruitmentOutputs,
                "sendRecruitmentAuditOutcome",
                AsyncMock(),
            ) as auditOutcome,
        ):
            await view._finishDecision(_interaction(), status="APPROVED", note=None)
        return changeLog, auditOutcome

    async def test_approval_posts_the_sheet_outcome_to_the_recruitment_audit_channel(self) -> None:
        view = recruitmentViews.RecruitmentReviewView(SimpleNamespace(bot=object()), "recruitment", 42)
        sheetResults = [{"error": "sheet-sync-failed", "errorDetail": "boom", "members": []}]

        changeLog, auditOutcome = await self._approve(
            view,
            queueApprovalPoints=AsyncMock(return_value=sheetResults),
        )

        changeLog.assert_awaited_once()
        auditOutcome.assert_awaited_once()
        kwargs = auditOutcome.await_args.kwargs
        self.assertEqual(kwargs["sheetResults"], sheetResults)
        self.assertEqual(kwargs["authorizedBy"], "<@9>")
        self.assertEqual(kwargs["requestedBy"], "<@1>")
        self.assertEqual(kwargs["requestMessageUrl"], "https://discord.com/channels/1/2/3")
        self.assertIn("#42", kwargs["action"])

    async def test_approval_that_raises_is_posted_as_an_error(self) -> None:
        view = recruitmentViews.RecruitmentReviewView(SimpleNamespace(bot=object()), "recruitment", 42)

        _, auditOutcome = await self._approve(
            view,
            queueApprovalPoints=AsyncMock(side_effect=RuntimeError("db locked")),
        )

        auditOutcome.assert_awaited_once()
        self.assertIn("RuntimeError: db locked", auditOutcome.await_args.kwargs["error"])


if __name__ == "__main__":
    unittest.main()
