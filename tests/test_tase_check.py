from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import discord

from cogs.staff import taseCheckCog
from features.staff.bgIntelligence import externalSources, quickCheck
from features.staff.bgIntelligence.externalSources import ExternalSourceResult

_userId = 545689839350185984

_tasePayload = {
    "userId": str(_userId),
    "detail": {"scoreSum": 0, "lastSeen": "2026-03-01T00:00:00Z"},
    "guilds": [
        {
            "id": 1,
            "name": "(v3) Condo Game",
            "score": 0,
            "firstSeen": "2026-03-01T00:00:00Z",
            "lastSeen": 1772323200,
            "types": [{"name": "Condo Server", "summary": "Condo"}],
            "detail": {"messages": 3, "typing": 0, "interaction": 0, "indirect": 0},
        },
        {"id": 2, "name": "(v3) trlx", "score": 0, "types": [{"name": "Condo Server"}]},
    ],
}

_rotectorPayload = {
    "flagType": 1,
    "statusLabel": "Unsafe",
    "reasons": [
        {
            "type": "discord",
            "title": "Discord Servers",
            "sources": [{"id": "discord", "label": "Discord", "summary": "Member of inappropriate Discord servers."}],
            "evidence": [
                {
                    "kind": "discordGuild",
                    "safeName": "yanko",
                    "name": "UNSAFE LIVE NAME discord.gg/bad",
                    "types": ["CONDO"],
                    "joinedAt": 1700000000,
                    "lastSeen": 1702000000,
                },
            ],
        }
    ],
}


def _member(*roleIds: int) -> SimpleNamespace:
    return SimpleNamespace(roles=[SimpleNamespace(id=int(roleId)) for roleId in roleIds])


def _taseResult(payload=_tasePayload) -> ExternalSourceResult:
    matches, summary = externalSources._normalizeTasePayload(payload, _userId)
    return ExternalSourceResult("TASE", "OK", "discord", _userId, matches, summary)


def _rotectorResult(payload=_rotectorPayload) -> ExternalSourceResult:
    matches, summary = externalSources._normalizeRotectorPayload(payload, subjectType="discord", subjectId=_userId)
    return ExternalSourceResult("Rotector", "OK", "discord", _userId, matches, summary)


def _embeds(taseResult: ExternalSourceResult, rotectorResult: ExternalSourceResult) -> list[discord.Embed]:
    return quickCheck.buildEmbeds(
        displayName="zerverr",
        userId=_userId,
        avatarUrl="https://cdn.example/avatar.png",
        taseResult=taseResult,
        rotectorResult=rotectorResult,
    )


class TaseCheckPermissionTests(unittest.TestCase):
    def test_both_configured_roles_are_allowed(self) -> None:
        self.assertTrue(taseCheckCog._canUse(_member(1498081722686767156)))
        self.assertTrue(taseCheckCog._canUse(_member(5, 1488611338359013656)))

    def test_other_roles_are_denied(self) -> None:
        self.assertFalse(taseCheckCog._canUse(_member(123)))
        self.assertFalse(taseCheckCog._canUse(_member()))

    def test_empty_role_list_denies_everyone(self) -> None:
        with patch.object(taseCheckCog.config, "taseCheckRoleIds", [], create=True):
            self.assertFalse(taseCheckCog._canUse(_member(1498081722686767156)))

    def test_parse_discord_id(self) -> None:
        self.assertEqual(taseCheckCog._parseDiscordId(f"<@!{_userId}>"), _userId)
        self.assertEqual(taseCheckCog._parseDiscordId(f" {_userId} "), _userId)
        self.assertIsNone(taseCheckCog._parseDiscordId("zerverr"))


class TaseCheckCommandTests(unittest.IsolatedAsyncioTestCase):
    async def test_denied_member_gets_ephemeral_refusal_and_no_lookup(self) -> None:
        class _FakeMember:
            roles = [SimpleNamespace(id=123)]

        interaction = SimpleNamespace(user=_FakeMember(), guild=SimpleNamespace(id=1))
        cog = taseCheckCog.TaseCheckCog(SimpleNamespace())
        with (
            patch.object(taseCheckCog.discord, "Member", _FakeMember),
            patch.object(taseCheckCog.interactionRuntime, "safeInteractionReply", AsyncMock()) as replyMock,
            patch.object(taseCheckCog.quickCheck, "runQuickCheck", AsyncMock()) as scanMock,
        ):
            await cog.taseCheck.callback(cog, interaction, str(_userId))

        scanMock.assert_not_awaited()
        self.assertTrue(replyMock.await_args.kwargs["ephemeral"])
        self.assertIn("permission", replyMock.await_args.kwargs["content"])

    async def test_allowed_member_posts_two_public_embeds(self) -> None:
        class _FakeMember:
            roles = [SimpleNamespace(id=1488611338359013656)]

        interaction = SimpleNamespace(user=_FakeMember(), guild=SimpleNamespace(id=1))
        target = SimpleNamespace(name="zerverr", display_avatar=SimpleNamespace(url="https://cdn.example/a.png"))
        cog = taseCheckCog.TaseCheckCog(SimpleNamespace(get_user=lambda userId: target))
        with (
            patch.object(taseCheckCog.discord, "Member", _FakeMember),
            patch.object(taseCheckCog.interactionRuntime, "safeInteractionDefer", AsyncMock()) as deferMock,
            patch.object(taseCheckCog.interactionRuntime, "safeInteractionReply", AsyncMock()) as replyMock,
            patch.object(
                taseCheckCog.quickCheck,
                "runQuickCheck",
                AsyncMock(return_value=(_taseResult(), _rotectorResult())),
            ) as scanMock,
        ):
            await cog.taseCheck.callback(cog, interaction, f"<@{_userId}>")

        scanMock.assert_awaited_once_with(_userId)
        self.assertFalse(deferMock.await_args.kwargs["ephemeral"])
        self.assertFalse(replyMock.await_args.kwargs["ephemeral"])
        self.assertEqual(len(replyMock.await_args.kwargs["embeds"]), 2)


class TaseCheckRenderingTests(unittest.TestCase):
    def test_guilds_found(self) -> None:
        taseEmbed, rotectorEmbed = _embeds(_taseResult(), _rotectorResult())

        self.assertEqual(taseEmbed.title, "◆ zerverr")
        self.assertIn(f"User ID: `{_userId}`", taseEmbed.description)
        self.assertIn("**(v3) Condo Game**", taseEmbed.description)
        self.assertIn("**(v3) trlx**", taseEmbed.description)
        self.assertIn("Type: `Condo Server`", taseEmbed.description)
        self.assertIn("Last Seen: <t:1772323200:R>", taseEmbed.description)
        self.assertIn("Messages: `3`", taseEmbed.description)
        self.assertEqual(taseEmbed.thumbnail.url, "https://cdn.example/avatar.png")

        self.assertEqual(rotectorEmbed.title, "◆ zerverr — Rotector")
        self.assertIn("◆ Flagged — Unsafe", rotectorEmbed.description)
        self.assertIn("Member of inappropriate Discord servers.", rotectorEmbed.description)
        self.assertIn("**yanko**", rotectorEmbed.description)
        self.assertIn("Reason: `Discord Servers` | Joined: <t:1700000000:R> | Last Seen: <t:1702000000:R>", rotectorEmbed.description)
        self.assertIn("rotector.com", rotectorEmbed.description)

    def test_rotector_never_shows_live_server_name(self) -> None:
        _, rotectorEmbed = _embeds(_taseResult(), _rotectorResult())
        self.assertNotIn("UNSAFE LIVE NAME", rotectorEmbed.description)

    def test_nothing_found_is_not_called_safe(self) -> None:
        taseEmbed, rotectorEmbed = _embeds(_taseResult({}), _rotectorResult({"flagType": 0}))

        self.assertIn("No TASE guilds found for this user.", taseEmbed.description)
        self.assertIn("No Rotector flag on record yet", rotectorEmbed.description)
        self.assertIn("does not mean the user is clean", rotectorEmbed.description)
        self.assertNotIn("safe", rotectorEmbed.description.lower().replace("unsafe", ""))

    def test_errors_and_skips_do_not_read_as_clean(self) -> None:
        taseEmbed, rotectorEmbed = _embeds(
            ExternalSourceResult("TASE", "SKIPPED", "discord", _userId, [], {"reason": "missing_token"}),
            ExternalSourceResult("Rotector", "ERROR", "discord", _userId, [], {}, "Rotector did not answer."),
        )

        self.assertIn("no API token is configured", taseEmbed.description)
        self.assertNotIn("No TASE guilds found", taseEmbed.description)
        self.assertIn("status is unknown", rotectorEmbed.description)
        self.assertNotIn("No Rotector flag", rotectorEmbed.description)

    def test_many_guilds_stay_inside_embed_limit(self) -> None:
        payload = dict(_tasePayload)
        payload["guilds"] = [
            {"id": index, "name": f"Server {index} " + "x" * 100, "score": index, "types": [{"name": "Condo Server"}]}
            for index in range(60)
        ]
        taseEmbed, _ = _embeds(_taseResult(payload), _rotectorResult())

        self.assertLessEqual(len(taseEmbed.description), 4096)
        shown = taseEmbed.description.count("**Server ")
        self.assertIn(f"+{60 - shown} more not shown", taseEmbed.description)


class _HtmlResponse:
    def __init__(self, status: int, text: str, headers=None):
        self.status = status
        self._text = text
        self.headers = headers or {}

    async def text(self):
        return self._text

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _Session:
    def __init__(self, response):
        self.response = response
        self.headers: list[dict] = []

    def get(self, url, headers=None, timeout=None):
        self.headers.append(headers or {})
        return self.response


class CloudflareChallengeTests(unittest.IsolatedAsyncioTestCase):
    _challenge = '<!DOCTYPE html><html lang="en-US"><head><title>Just a moment...</title><meta name="robots">'

    async def test_challenge_page_is_reported_without_html(self) -> None:
        session = _Session(_HtmlResponse(403, self._challenge))
        config = SimpleNamespace(bgIntelligenceMocoEnabled=True, bgIntelligenceMocoApiKey="key")

        result = await externalSources.scanMoco(robloxUserId=5, session=session, configModule=config)

        self.assertEqual(result.status, "ERROR")
        self.assertIn("HTTP 403", result.error)
        self.assertIn("Cloudflare", result.error)
        self.assertNotIn("<", result.error)
        self.assertIn("Jane-Clanker", session.headers[0]["User-Agent"])
        self.assertEqual(session.headers[0]["x-api-key"], "key")

    async def test_json_api_errors_keep_their_message(self) -> None:
        session = _Session(_HtmlResponse(401, '{"success":false,"message":"API key required"}'))
        config = SimpleNamespace(bgIntelligenceMocoEnabled=True, bgIntelligenceMocoApiKey="key")

        result = await externalSources.scanMoco(robloxUserId=5, session=session, configModule=config)

        self.assertIn("API key required", result.error)


if __name__ == "__main__":
    unittest.main()
