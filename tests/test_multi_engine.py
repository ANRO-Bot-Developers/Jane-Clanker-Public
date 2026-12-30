from __future__ import annotations

import http.client
import threading
import unittest
from unittest.mock import patch

from features.staff.orbat.multiEngine import MultiOrbatEngine
from features.staff.orbat.multiRegistry import MultiOrbatSheetConfig


class _FakeExecute:
    def __init__(self, result=None, exc: Exception | None = None) -> None:
        self._result = result
        self._exc = exc

    def execute(self):
        if self._exc is not None:
            raise self._exc
        return self._result


class _FakeValues:
    def __init__(self, result=None, exc: Exception | None = None) -> None:
        self._result = result
        self._exc = exc

    def get(self, **_kwargs):
        return _FakeExecute(result=self._result, exc=self._exc)


class _FakeSpreadsheets:
    def __init__(self, result=None, exc: Exception | None = None) -> None:
        self._values = _FakeValues(result=result, exc=exc)

    def values(self):
        return self._values


class _FakeService:
    def __init__(self, result=None, exc: Exception | None = None) -> None:
        self._spreadsheets = _FakeSpreadsheets(result=result, exc=exc)

    def spreadsheets(self):
        return self._spreadsheets


class MultiOrbatEngineRetryTests(unittest.TestCase):
    def test_get_values_rebuilds_service_after_transient_transport_error(self) -> None:
        sheet = MultiOrbatSheetConfig(
            key="test",
            displayName="Test",
            spreadsheetId="sheet-123",
            sheetName="Sheet1",
        )
        engine = MultiOrbatEngine(registry={"test": sheet})
        failingService = _FakeService(
            exc=ConnectionAbortedError(
                10053,
                "An established connection was aborted by the software in your host machine",
            )
        )
        healthyService = _FakeService(result={"values": [["ok"]]})
        services = [failingService, healthyService]

        with (
            patch.object(engine, "_throttle", return_value=None),
            patch("features.staff.orbat.multiEngine.time.sleep", return_value=None),
            patch.object(engine, "_getService", side_effect=lambda _sheet: services.pop(0)),
        ):
            values = engine.getValues("test", "Sheet1!A:A")

        self.assertEqual(values, [["ok"]])

    def test_get_values_retries_incomplete_read(self) -> None:
        sheet = MultiOrbatSheetConfig(
            key="test",
            displayName="Test",
            spreadsheetId="sheet-123",
            sheetName="Sheet1",
        )
        engine = MultiOrbatEngine(registry={"test": sheet})
        failingService = _FakeService(
            exc=http.client.IncompleteRead(b"partial", 10)
        )
        healthyService = _FakeService(result={"values": [["ok"]]})
        services = [failingService, healthyService]

        with (
            patch.object(engine, "_throttle", return_value=None),
            patch("features.staff.orbat.multiEngine.time.sleep", return_value=None),
            patch.object(engine, "_getService", side_effect=lambda _sheet: services.pop(0)),
        ):
            values = engine.getValues("test", "Sheet1!A:A")

        self.assertEqual(values, [["ok"]])

    def test_each_thread_gets_its_own_service_client(self) -> None:
        # httplib2 connections are not thread-safe, so a service client must
        # never be shared between the interactive and background sheet threads.
        sheet = MultiOrbatSheetConfig(
            key="test",
            displayName="Test",
            spreadsheetId="sheet-123",
            sheetName="Sheet1",
        )
        engine = MultiOrbatEngine(registry={"test": sheet})
        seen: dict[str, list[object]] = {}

        def _collect(name: str) -> None:
            seen[name] = [engine._getService(sheet), engine._getService(sheet)]

        with (
            patch.object(engine, "_loadCredentials", return_value=object()),
            patch("features.staff.orbat.multiEngine.installGoogleSheetsRuntime"),
            patch("googleapiclient.discovery.build", side_effect=lambda *a, **k: object()),
        ):
            threads = [threading.Thread(target=_collect, args=(name,)) for name in ("a", "b")]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()

        self.assertIs(seen["a"][0], seen["a"][1])
        self.assertIs(seen["b"][0], seen["b"][1])
        self.assertIsNot(seen["a"][0], seen["b"][0])


if __name__ == "__main__":
    unittest.main()
