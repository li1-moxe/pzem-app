import asyncio
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from monitor import (History, NOTIFY_UUIDS, notify_characteristic, parse_readings,
                     permissions_for, receive)


class ProtocolTests(unittest.TestCase):
    def test_android_permissions(self):
        for sdk in (24, 30):
            self.assertEqual(permissions_for(sdk), ["android.permission.ACCESS_FINE_LOCATION"])
        for sdk in (31, 33, 36):
            self.assertEqual(permissions_for(sdk), [
                "android.permission.BLUETOOTH_SCAN", "android.permission.BLUETOOTH_CONNECT",
            ])

    def test_csv(self):
        packet = b" 220.1,0.015,3.3,1.02,50,0.99\r\n221,0,0,1.02"
        self.assertEqual(list(parse_readings(packet)),
                         [(220.1, 0.015, 3.3, 1.02), (221, 0, 0, 1.02)])

    def test_bad_packets(self):
        for packet in (b"", b"220,1,2", b"nan,0,0,0", b"1,inf,1,1", b"1,2,3,\xff"):
            self.assertEqual(list(parse_readings(packet)), [])

    def test_notify_uuid(self):
        tx = SimpleNamespace(properties=["notify"])
        rx = SimpleNamespace(properties=["write"])
        services = Mock()
        services.get_characteristic.side_effect = {NOTIFY_UUIDS[0]: rx, NOTIFY_UUIDS[1]: tx}.get
        self.assertIs(notify_characteristic(services), tx)
        services.get_characteristic.side_effect = lambda _: rx
        with self.assertRaises(RuntimeError):
            notify_characteristic(services)

    def test_history(self):
        with tempfile.TemporaryDirectory() as folder:
            db = History(Path(folder) / "pzem.db")
            self.assertEqual(db.load(), [])
            for voltage in range(63):
                db.save((voltage, 0.123, 1.5, 2.5))
            self.assertEqual(db.load(), list(range(3, 63)))
            with sqlite3.connect(db.path) as conn:
                self.assertEqual(conn.execute(
                    "SELECT voltage,current,power,energy FROM readings ORDER BY id DESC"
                ).fetchone(), (62.0, 0.123, 1.5, 2.5))
            conn.close()


class ConnectionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = Mock(is_connected=True, connect=AsyncMock(), disconnect=AsyncMock())
        self.tx = SimpleNamespace(properties=["notify"])
        self.client.services.get_characteristic.return_value = self.tx

    async def test_notices_delivered_in_order_after_bad_packet(self):
        rows = []

        async def notify(char, callback):
            self.assertIs(char, self.tx)
            for packet in (b"bad", b"220,1,220,1", b"231,2,462,2"):
                asyncio.get_running_loop().call_soon(callback, char, bytearray(packet))

        async def display(row):
            rows.append(row)
            if len(rows) == 2:
                self.client.is_connected = False

        self.client.start_notify = notify
        await asyncio.wait_for(receive(self.client, display, Mock()), timeout=1)
        self.assertEqual(rows, [(220, 1, 220, 1), (231, 2, 462, 2)])
        self.client.disconnect.assert_awaited_once()

    async def test_restart_disconnects_even_without_data(self):
        started = asyncio.Event()

        async def notify(char, callback):
            started.set()

        self.client.start_notify = notify
        task = asyncio.create_task(receive(self.client, Mock(), Mock()))
        await asyncio.wait_for(started.wait(), timeout=1)
        await asyncio.sleep(0.01)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=1)
        self.client.disconnect.assert_awaited_once()
