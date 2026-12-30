from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import discord

from db import sqlite as sqliteDb
from features.staff.voiceChat import voiceChatManager


class _FakeVoiceChannel:
    def __init__(self, channel_id: int) -> None:
        self.id = int(channel_id)

    async def delete(self) -> None:
        response = SimpleNamespace(status=404, reason="Not Found")
        raise discord.NotFound(response, {"message": "Unknown Channel", "code": 10003})


class _FakeGuild:
    def __init__(self, channel: _FakeVoiceChannel) -> None:
        self._channel = channel

    def get_channel(self, channel_id: int):
        if int(channel_id) == int(self._channel.id):
            return self._channel
        return None


class _FakeBot:
    def __init__(self, guild: _FakeGuild) -> None:
        self._guild = guild

    def get_guild(self, _guild_id: int):
        return self._guild


class VoiceChatManagerTests(unittest.IsolatedAsyncioTestCase):
    async def test_tqual_static_channels_are_not_managed_for_auto_delete(self) -> None:
        for index, name in enumerate(("TQUAL Stage", "TQUAL Trainings VC"), start=1):
            channel = SimpleNamespace(
                id=10_000 + index,
                name=name,
                category_id=voiceChatManager.voiceChannelCreationCategory,
            )

            self.assertTrue(voiceChatManager.isPermanentChannel(channel))
            self.assertFalse(voiceChatManager.isManagedVoiceChannel(channel))

    async def test_delete_voice_channel_treats_unknown_channel_as_already_deleted(self) -> None:
        liveChannel = _FakeVoiceChannel(123)
        bot = _FakeBot(_FakeGuild(liveChannel))

        with (
            patch.object(voiceChatManager, "VoiceChannel", _FakeVoiceChannel),
            patch.object(voiceChatManager, "isManagedVoiceChannel", return_value=True),
            patch.object(voiceChatManager, "handleDeletedVoiceChannel", AsyncMock()) as deletedMock,
            patch.object(voiceChatManager, "_rebalanceVoiceChatCategory", AsyncMock()) as rebalanceMock,
            patch.object(voiceChatManager, "_safeEphemeral", AsyncMock()) as safeEphemeralMock,
        ):
            deleted = await voiceChatManager.deleteVoiceChannel(
                bot=bot,
                voiceChannel=liveChannel,
                interaction=None,
            )

        self.assertFalse(deleted)
        deletedMock.assert_awaited_once_with(bot, liveChannel)
        rebalanceMock.assert_awaited_once_with(bot)
        safeEphemeralMock.assert_awaited_once_with(None, "Voice chat was already deleted.")


class VoiceChatOwnershipTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tempDir = tempfile.TemporaryDirectory()
        self._originalDbPath = sqliteDb.dbPath
        await sqliteDb.closeDb()
        sqliteDb.dbPath = str(Path(self._tempDir.name) / "test.db")
        await sqliteDb.initDb()
        await voiceChatManager.loadCreatedVoiceChannelIds()

    async def asyncTearDown(self) -> None:
        await sqliteDb.closeDb()
        sqliteDb.dbPath = self._originalDbPath
        self._tempDir.cleanup()
        voiceChatManager._createdVoiceChannelIds.clear()

    def _channel(self, channelId: int, name: str = "Shift Comms 1") -> SimpleNamespace:
        return SimpleNamespace(
            id=channelId,
            name=name,
            category_id=voiceChatManager.voiceChannelCreationCategory,
        )

    async def test_channel_jane_did_not_create_is_not_managed(self) -> None:
        channel = self._channel(20_001)

        self.assertFalse(voiceChatManager.isManagedVoiceChannel(channel))
        self.assertIsNone(voiceChatManager.getManagedVoiceChatType(channel))

    async def test_channel_jane_created_is_managed(self) -> None:
        channel = self._channel(20_002)

        await voiceChatManager.recordCreatedVoiceChannel("Shift", channel)

        self.assertTrue(voiceChatManager.isManagedVoiceChannel(channel))
        self.assertEqual(voiceChatManager.getManagedVoiceChatType(channel), "Shift")

    async def test_created_channels_stay_managed_after_restart(self) -> None:
        channel = self._channel(20_003)
        await voiceChatManager.recordCreatedVoiceChannel("Shift", channel)

        voiceChatManager._createdVoiceChannelIds.clear()
        await voiceChatManager.loadCreatedVoiceChannelIds()

        self.assertTrue(voiceChatManager.isManagedVoiceChannel(channel))

    async def test_deleted_channel_is_forgotten(self) -> None:
        channel = self._channel(20_004)
        await voiceChatManager.recordCreatedVoiceChannel("Shift", channel)

        await voiceChatManager.handleDeletedVoiceChannel(SimpleNamespace(), channel)
        await voiceChatManager.loadCreatedVoiceChannelIds()

        self.assertFalse(voiceChatManager.isManagedVoiceChannel(channel))

    async def test_created_channel_with_permanent_name_is_not_managed(self) -> None:
        channel = self._channel(20_005, name="TQUAL Stage")
        await voiceChatManager.recordCreatedVoiceChannel("Shift", channel)

        self.assertFalse(voiceChatManager.isManagedVoiceChannel(channel))


class _FakeTarget:
    def __init__(self, id: int) -> None:
        self.id = int(id)


class _FakeCreatedChannel:
    def __init__(self, channel_id: int, overwrites: dict, *, editError: Exception | None = None) -> None:
        self.id = int(channel_id)
        self.name = "Shift Comms 1"
        self.overwrites = dict(overwrites)
        self.editedOverwrites: dict | None = None
        self.deleted = False
        self._editError = editError

    async def edit(self, *, overwrites: dict) -> None:
        if self._editError is not None:
            raise self._editError
        self.editedOverwrites = dict(overwrites)

    async def delete(self) -> None:
        self.deleted = True


class _FakeCategory:
    def __init__(self, createdChannel: _FakeCreatedChannel) -> None:
        self.voice_channels: list = []
        self.createCalls: list[tuple[str, dict]] = []
        self._createdChannel = createdChannel

    async def create_voice_channel(self, name: str, **kwargs):
        self.createCalls.append((name, kwargs))
        return self._createdChannel


class VoiceChatCreationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.janeMember = _FakeTarget(id=1)
        self.janeRole = _FakeTarget(id=2)
        self.staffRole = _FakeTarget(id=3)
        self.guild = SimpleNamespace(me=self.janeMember, self_role=self.janeRole)
        self.janeOverwrite = discord.PermissionOverwrite(manage_channels=True, manage_roles=True)
        self.staffOverwrite = discord.PermissionOverwrite(connect=True, mute_members=True)

    async def _create(self, createdChannel: _FakeCreatedChannel):
        category = _FakeCategory(createdChannel)
        with (
            patch.object(voiceChatManager, "VoiceChannel", _FakeCreatedChannel),
            patch.object(voiceChatManager, "_getVoiceChatGuild", return_value=self.guild),
            patch.object(voiceChatManager, "_getVoiceChatCategory", return_value=category),
            patch.object(voiceChatManager, "syncTrackedVoiceChats", AsyncMock()),
            patch.object(voiceChatManager, "_rebalanceVoiceChatCategory", AsyncMock()),
            patch.object(voiceChatManager, "recordCreatedVoiceChannel", AsyncMock()) as recordMock,
            patch.object(voiceChatManager, "handleDeletedVoiceChannel", AsyncMock()) as deletedMock,
        ):
            result = await voiceChatManager._createVoiceChannel(
                bot=SimpleNamespace(),
                channelType="Shift",
                overwrites={self.staffRole: self.staffOverwrite},
            )
        return result, category, recordMock, deletedMock

    async def test_channel_is_created_without_overwrites_then_permissions_applied(self) -> None:
        createdChannel = _FakeCreatedChannel(30_001, {self.janeMember: self.janeOverwrite})

        result, category, recordMock, _ = await self._create(createdChannel)

        self.assertIs(result, createdChannel)
        self.assertEqual(category.createCalls, [("Shift Comms 1 (Temp)", {})])
        self.assertEqual(
            createdChannel.editedOverwrites,
            {
                self.staffRole: discord.PermissionOverwrite(connect=True, mute_members=True, stream=True),
                self.janeMember: self.janeOverwrite,
            },
        )
        recordMock.assert_awaited_once_with("Shift", createdChannel)

    async def test_everyone_who_can_connect_may_share_their_screen(self) -> None:
        createdChannel = _FakeCreatedChannel(30_004, {})
        lockedRole = _FakeTarget(id=4)
        noStream = discord.PermissionOverwrite(connect=True, stream=False)
        locked = discord.PermissionOverwrite(view_channel=False, connect=False)
        category = _FakeCategory(createdChannel)
        with (
            patch.object(voiceChatManager, "VoiceChannel", _FakeCreatedChannel),
            patch.object(voiceChatManager, "_getVoiceChatGuild", return_value=self.guild),
            patch.object(voiceChatManager, "_getVoiceChatCategory", return_value=category),
            patch.object(voiceChatManager, "syncTrackedVoiceChats", AsyncMock()),
            patch.object(voiceChatManager, "_rebalanceVoiceChatCategory", AsyncMock()),
            patch.object(voiceChatManager, "recordCreatedVoiceChannel", AsyncMock()),
        ):
            await voiceChatManager._createVoiceChannel(
                bot=SimpleNamespace(),
                channelType="Shift",
                overwrites={self.staffRole: noStream, lockedRole: locked},
            )

        assert createdChannel.editedOverwrites is not None
        self.assertTrue(createdChannel.editedOverwrites[self.staffRole].stream)
        self.assertIs(createdChannel.editedOverwrites[lockedRole], locked)
        self.assertFalse(noStream.stream)

    async def test_jane_role_overwrite_inherited_from_category_is_kept(self) -> None:
        createdChannel = _FakeCreatedChannel(30_002, {self.janeRole: self.janeOverwrite})

        await self._create(createdChannel)

        assert createdChannel.editedOverwrites is not None
        self.assertEqual(createdChannel.editedOverwrites[self.janeRole], self.janeOverwrite)

    async def test_channel_is_removed_when_permissions_cannot_be_applied(self) -> None:
        response = SimpleNamespace(status=403, reason="Forbidden")
        forbidden = discord.Forbidden(response, {"message": "Missing Permissions", "code": 50013})
        createdChannel = _FakeCreatedChannel(30_003, {}, editError=forbidden)

        result, _, _, deletedMock = await self._create(createdChannel)

        self.assertIsNone(result)
        self.assertTrue(createdChannel.deleted)
        deletedMock.assert_awaited_once()


class _FakeLayoutChannel:
    def __init__(self, channel_id: int, name: str, position: int, *, manageable: bool = True) -> None:
        self.id = int(channel_id)
        self.name = name
        self.position = int(position)
        self.category_id = voiceChatManager.voiceChannelCreationCategory
        self._manageable = manageable

    def permissions_for(self, _member) -> SimpleNamespace:
        return SimpleNamespace(manage_channels=self._manageable)


class _FakeLayoutVoiceChannel(_FakeLayoutChannel):
    pass


class _FakeLayoutStageChannel(_FakeLayoutChannel):
    pass


class VoiceChatRebalanceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.bulkUpdate = AsyncMock()
        self.bot = SimpleNamespace(http=SimpleNamespace(bulk_channel_update=self.bulkUpdate))
        self.addCleanup(voiceChatManager._createdVoiceChannelIds.clear)

    async def _rebalance(self, channels: list[_FakeLayoutChannel], *, createdIds: set[int]) -> None:
        category = SimpleNamespace(channels=channels)
        guild = SimpleNamespace(id=555, me=SimpleNamespace(id=1))
        voiceChatManager._createdVoiceChannelIds.clear()
        voiceChatManager._createdVoiceChannelIds.update(createdIds)

        async def _runNow(opFactory):
            return await opFactory()

        with (
            patch.object(voiceChatManager, "VoiceChannel", _FakeLayoutVoiceChannel),
            patch.object(voiceChatManager, "StageChannel", _FakeLayoutStageChannel),
            patch.object(voiceChatManager, "_getVoiceChatGuild", return_value=guild),
            patch.object(voiceChatManager, "_getVoiceChatCategory", return_value=category),
            patch.object(voiceChatManager.taskBudgeter, "runLowPriorityDiscord", _runNow),
        ):
            await voiceChatManager._rebalanceVoiceChatCategory(self.bot)

    async def test_temp_channels_move_to_bottom_without_touching_other_channels(self) -> None:
        musicCommands = _FakeLayoutChannel(40_001, "music-commands", 0)
        gamenightTemp = _FakeLayoutVoiceChannel(40_002, "Gamenight 1 (Temp)", 0)
        shiftTemp = _FakeLayoutVoiceChannel(40_003, "Shift Comms 1 (Temp)", 1)
        anroStage = _FakeLayoutStageChannel(40_004, "ANRO Stage", 2, manageable=False)
        handMade = _FakeLayoutVoiceChannel(40_005, "Certification VC", 5, manageable=False)

        await self._rebalance(
            [musicCommands, gamenightTemp, shiftTemp, anroStage, handMade],
            createdIds={40_002, 40_003},
        )

        self.bulkUpdate.assert_awaited_once_with(
            555,
            [{"id": 40_003, "position": 6}, {"id": 40_002, "position": 7}],
        )

    async def test_created_channel_jane_cannot_manage_is_left_alone(self) -> None:
        lockedTemp = _FakeLayoutVoiceChannel(40_011, "Shift Comms 1 (Temp)", 0, manageable=False)
        shiftComms = _FakeLayoutVoiceChannel(40_012, "Shift Comms", 1, manageable=False)
        gamenightTemp = _FakeLayoutVoiceChannel(40_013, "Gamenight 1 (Temp)", 2)

        await self._rebalance([lockedTemp, shiftComms, gamenightTemp], createdIds={40_011, 40_013})

        self.bulkUpdate.assert_not_awaited()

    async def test_nothing_is_sent_when_temp_channels_are_already_at_the_bottom(self) -> None:
        shiftComms = _FakeLayoutVoiceChannel(40_021, "Shift Comms", 0, manageable=False)
        shiftTemp = _FakeLayoutVoiceChannel(40_022, "Shift Comms 1 (Temp)", 1)
        gamenightTemp = _FakeLayoutVoiceChannel(40_023, "Gamenight 1 (Temp)", 2)

        await self._rebalance([shiftComms, shiftTemp, gamenightTemp], createdIds={40_022, 40_023})

        self.bulkUpdate.assert_not_awaited()

    async def test_refused_move_does_not_raise(self) -> None:
        response = SimpleNamespace(status=403, reason="Forbidden")
        self.bulkUpdate.side_effect = discord.Forbidden(response, {"message": "Missing Permissions", "code": 50013})
        gamenightTemp = _FakeLayoutVoiceChannel(40_031, "Gamenight 1 (Temp)", 0)
        shiftTemp = _FakeLayoutVoiceChannel(40_032, "Shift Comms 1 (Temp)", 1)

        await self._rebalance([gamenightTemp, shiftTemp], createdIds={40_031, 40_032})

        self.bulkUpdate.assert_awaited_once()


class VoiceChatNamingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.addCleanup(voiceChatManager._createdVoiceChannelIds.clear)

    def _created(self, channelId: int, name: str) -> SimpleNamespace:
        voiceChatManager._createdVoiceChannelIds.add(channelId)
        return SimpleNamespace(
            id=channelId,
            name=name,
            category_id=voiceChatManager.voiceChannelCreationCategory,
        )

    async def test_new_channel_names_end_with_temp_suffix(self) -> None:
        self.assertEqual(voiceChatManager._nextVoiceChannelName("Shift", []), "Shift Comms 1 (Temp)")

    async def test_numbering_continues_past_suffixed_and_legacy_names(self) -> None:
        existing = [
            self._created(50_001, "Gamenight 1"),
            self._created(50_002, "Gamenight 2 (Temp)"),
        ]

        self.assertEqual(voiceChatManager._nextVoiceChannelName("Gamenight", existing), "Gamenight 3 (Temp)")

    async def test_every_generated_name_is_recognised_as_its_type(self) -> None:
        for index, channelType in enumerate(voiceChatManager._VOICE_CHAT_NAME_PREFIXES):
            name = voiceChatManager._nextVoiceChannelName(channelType, [])
            channel = self._created(50_100 + index, name)

            self.assertEqual(voiceChatManager.getManagedVoiceChatType(channel), channelType, name)


if __name__ == "__main__":
    unittest.main()
