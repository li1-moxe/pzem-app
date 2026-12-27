import asyncio
import sqlite3
import struct
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from monitor import (History, Reading, Relay, SERVICE_UUID, TX_UUID, RX_UUID,
                     parse_readings, permissions_for, receive, graph_window, parse_limit)

# Same vector as esp32-pzem-monitor/checks/telemetry.cpp. Includes embedded LF.
FRAME = bytes.fromhex("5033 70170000 0a5a d20400 c20a00 ccff 40e20100")


def status(closed, ma=0, cv=0, blocked=0, trip=0):
    return struct.pack("<2sBBBII", b"R4", closed, blocked, trip, ma, cv)


class ProtocolTests(unittest.TestCase):
    def test_limits(self):
        self.assertEqual(parse_limit("current", "1,234"), 1234)
        self.assertEqual(parse_limit("voltage", " 250.0 "), 25000)
        for value in ("1e3", "nan", "-1", "0", "999", "1.2345", "1,2.3", ""):
            with self.assertRaises(ValueError):
                parse_limit("current", value)
        with self.assertRaises(ValueError):
            parse_limit("voltage", "225.999")

    def test_visible_statistics(self):
        rows = [Reading(t, v, i, None, temp, None) for t, v, i, temp in
                [(0, 900, 999, 123), (1, 200, 1, -6), (50, 220, 0, None),
                 (361, 240, 2, -2)]]
        self.assertEqual(graph_window(rows, "current")[2], (2, 1, 0))
        self.assertEqual(graph_window(rows, "voltage")[2], (240, 220, 200))
        self.assertEqual(graph_window(rows, "temperature")[2], (-2, -4, -6))
        self.assertIsNone(graph_window(rows[2:3], "temperature")[2])
        self.assertIsNone(graph_window([], "current")[2])

    def test_android_permissions(self):
        for sdk in (24, 30):
            self.assertEqual(permissions_for(sdk), ["android.permission.ACCESS_FINE_LOCATION"])
        for sdk in (31, 33, 36):
            self.assertEqual(permissions_for(sdk), [
                "android.permission.BLUETOOTH_SCAN", "android.permission.BLUETOOTH_CONNECT",
            ])

    def test_p3(self):
        self.assertEqual(list(parse_readings(FRAME, 1000)),
                         [Reading(994, 230.5, 1.234, 275.4, -5.2, 123.456)])

    def test_missing_sensor_is_not_zero(self):
        frame = FRAME[:14] + b"\x00\x80" + b"\x00"*4
        row, = parse_readings(frame)
        self.assertIsNone(row.temperature)
        self.assertEqual(row.energy, 0)
        row, = parse_readings(FRAME[:6] + b"\xff"*8 + FRAME[14:])
        self.assertIsNone(row.voltage)
        self.assertIsNone(row.current)
        self.assertIsNone(row.power)
        self.assertEqual(row.temperature, -5.2)

    def test_legacy_csv_has_no_power_or_energy(self):
        row, = parse_readings(b"220.1,0.015,23.3,1240\r\n", 50)
        self.assertEqual(row, Reading(50, 220.1, 0.015, None, 23.3, None, True))

    def test_bad_packets(self):
        for packet in (b"", b"RELAY:ON", b"220,1,2", b"nan,0,0,0", b"1,inf,1,1",
                       b"1,2,3,\xff", FRAME[:-1], FRAME+b"x"):
            self.assertEqual(list(parse_readings(packet)), [])

    def test_history(self):
        with tempfile.TemporaryDirectory() as folder:
            history = History(Path(folder) / "pzem.db")
            self.assertEqual(history.load(), [])
            for k in range(63):
                row, = parse_readings(FRAME, 1000 + k*6)
                history.save(row)
            rows = history.load()
            self.assertEqual(len(rows), 60)
            self.assertEqual(rows[0].timestamp, 1012)
            self.assertEqual(rows[-1], row)

    def test_update_preserves_v02_data_without_displaying_invalid_columns(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"pzem.db"
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("CREATE TABLE readings(id INTEGER PRIMARY KEY, timestamp TEXT, "
                           "voltage REAL,current REAL,power REAL,energy REAL)")
                db.execute("INSERT INTO readings VALUES(1,'2026-01-02T03:04:05',220,1,22,3600)")
            history = History(path)
            old, = history.load()
            self.assertEqual((old.current, old.voltage, old.power, old.energy), (1,220,None,None))
            history.save(next(parse_readings(FRAME)))
            self.assertEqual(len(history.load()), 2)


class ConnectionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = Mock(is_connected=True, connect=AsyncMock(), disconnect=AsyncMock())
        self.tx = SimpleNamespace(properties=["notify"])
        self.rx = SimpleNamespace(properties=["write"])
        self.service = self.client.services.get_service.return_value
        self.service.get_characteristic.side_effect = {TX_UUID:self.tx, RX_UUID:self.rx}.get
        self.events = []
        self.relay = Relay(self.client, self.rx, lambda r, message: self.events.append(message))
        self.writes = []
        self.state = True
        self.ma = self.cv = 0
        self.client.write_gatt_char = self.write

    async def write(self, char, data, response):
        self.assertTrue(response)
        self.assertIs(char, self.rx)
        self.writes.append(data)
        if data == b"STATUS":
            self.relay.report(status(self.state, self.ma, self.cv))
        elif data.startswith(b"I:"):
            self.ma = int(data[2:])
        elif data.startswith(b"V:"):
            self.cv = int(data[2:])
        else:
            self.state = data == b"RELAY_ON"

    async def test_open_close_and_query(self):
        self.relay.request(True)
        self.assertFalse(self.writes)  # Unknown state cannot energize the relay.
        self.relay.request()
        await self.relay.task
        self.assertEqual(self.writes, [b"STATUS"])
        self.relay.request(False)
        self.relay.request(True)  # Another command is pending.
        await self.relay.task
        self.assertFalse(self.relay.state)
        self.relay.request(True)
        await self.relay.task
        self.assertTrue(self.relay.state)
        self.assertEqual(self.writes, [b"STATUS", b"RELAY_OFF", b"STATUS", b"RELAY_ON", b"STATUS"])

    async def test_limits_read_back_both(self):
        self.relay.request()
        await self.relay.task
        for field, value in (("current", 1234), ("voltage", 25000)):
            self.relay.request(limit=(field, value))
            await self.relay.task
        self.assertEqual(self.writes, [b"STATUS", b"I:1234", b"STATUS", b"V:25000", b"STATUS"])
        self.assertEqual(self.relay.limits, {"current": 1234, "voltage": 25000})
        self.assertTrue(self.relay.state)
        self.relay.report(bytes.fromhex("5234 00 00 01 d2040000 a8610000"))
        self.assertFalse(self.relay.state)
        self.assertIn("превышен ток", self.events[-1])

    async def test_reject_unconfirmed_setting(self):
        self.relay.report(status(False))
        self.client.write_gatt_char = AsyncMock(side_effect=lambda *a, **k: self.relay.report(status(False)))
        self.relay.request(limit=("voltage", 23000))
        await self.relay.task
        self.assertIn("не подтверждён", self.events[-1])
        self.assertEqual(self.relay.limits["voltage"], 0)

    async def test_old_firmware_read_only_and_blocked_close(self):
        self.relay.report(b"RELAY:OFF")
        self.relay.request(True)
        self.relay.request(False)
        self.relay.request(limit=("current", 1))
        self.assertIsNone(self.relay.task)
        self.relay.report(status(False, blocked=2))
        self.relay.report(b"R4")
        self.relay.report(status(1, blocked=2))
        self.relay.request(True)
        self.assertIsNone(self.relay.task)
        self.assertIn("напряжение", self.events[-1])

    async def test_no_replay_after_disconnect(self):
        self.relay.report(status(False))
        self.relay.close()
        self.relay.request(True)
        self.assertIsNone(self.relay.task)

    async def test_missing_ack_does_not_report_success(self):
        self.relay.report(status(True))
        self.client.write_gatt_char = AsyncMock(side_effect=asyncio.TimeoutError)
        self.relay.request(False)
        await self.relay.task
        self.assertIsNone(self.relay.state)
        self.assertIn("Нет подтверждения", self.events[-1])

    async def test_unexpected_state(self):
        self.relay.report(status(True))
        self.client.write_gatt_char = AsyncMock(side_effect=lambda *a, **k: self.relay.report(status(True)))
        self.relay.request(False)
        await self.relay.task
        self.assertIn("Не выполнено", self.events[-1])

    async def test_measurements_and_relay_are_separate(self):
        rows = []
        updates = []
        async def notify(char, callback):
            self.assertIs(char, self.tx)
            self.callback = callback
            for packet in (b"bad", FRAME, FRAME):
                callback(char, bytearray(packet))
        async def write(char, data, response):
            self.assertEqual(data, b"STATUS")
            self.callback(self.tx, status(False))
        async def display(row):
            rows.append(row)
            await asyncio.sleep(0.01)
            if len(rows) == 2:
                self.client.is_connected = False
        self.client.write_gatt_char = write
        self.client.start_notify = notify
        await asyncio.wait_for(receive(self.client, display, Mock(),
                                       lambda _, msg: updates.append(msg)), 1)
        self.client.services.get_service.assert_called_once_with(SERVICE_UUID)
        self.assertEqual([r.power for r in rows], [275.4,275.4])
        self.assertIn("Реле разомкнуто", updates)
        self.client.disconnect.assert_awaited_once()

    async def test_restart_disconnects_even_without_data(self):
        started = asyncio.Event()
        async def notify(char, callback):
            started.set()
        self.client.start_notify = notify
        self.client.write_gatt_char = AsyncMock()
        task = asyncio.create_task(receive(self.client, AsyncMock(), Mock(), Mock()))
        await asyncio.wait_for(started.wait(), timeout=1)
        await asyncio.sleep(0.01)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=1)
        self.client.disconnect.assert_awaited_once()
