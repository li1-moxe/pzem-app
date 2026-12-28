import asyncio
import unittest
from unittest.mock import AsyncMock, Mock

from monitor import Relay, STATUS_FRAME


def packet(prefix=b"R4", *, blocked=0, trip=0, closed=0):
    return STATUS_FRAME.pack(prefix, closed, blocked, trip, 100, 24500)


class ResetTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = Mock(is_connected=True)
        self.client.write_gatt_char = AsyncMock()
        self.update = Mock()
        self.relay = Relay(self.client, "rx", self.update)
        self.relay.report(packet(trip=1))

    async def test_real_request_needs_own_reply_and_stays_open(self):
        self.relay.request(True)
        self.assertIsNone(self.relay.task)
        self.relay.request(reset=True)
        self.relay.request(reset=True)
        while not self.client.write_gatt_char.await_count:
            await asyncio.sleep(0)
        self.relay.report(packet())
        self.relay.report(b"A6")
        self.relay.report(packet(b"A6", blocked=9))
        self.assertFalse(self.relay.reset_answer.is_set())
        self.relay.report(bytes.fromhex("41 36 00 00 00 64 00 00 00 b4 5f 00 00"))
        await self.relay.task
        self.client.write_gatt_char.assert_awaited_once_with("rx", b"RESET_TRIP", response=True)
        self.assertIs(self.relay.state, False)
        self.assertEqual(self.relay.trip, 0)
        self.assertEqual(self.relay.limits, {"current": 100, "voltage": 24500})
        self.assertIn("сброшена", self.update.call_args.args[1])
        self.assertFalse(self.relay.busy)

    async def test_trip_remains_and_close_is_blocked(self):
        for reason in (1, 2, 3, 4):
            self.client.write_gatt_char.side_effect = lambda *a, **k: self.relay.report(
                packet(b"A6", trip=1, blocked=reason))
            self.relay.request(reset=True)
            await self.relay.task
            self.assertIn("отклонён", self.update.call_args.args[1])
            self.assertEqual(self.relay.blocked, reason)
            self.assertEqual(self.relay.trip, 1)
            self.relay.request(True)
            self.assertFalse(self.relay.busy)
        self.assertEqual(self.client.write_gatt_char.await_count, 4)

    async def test_no_reset_while_closed_disconnected_or_mixed(self):
        self.relay.request(True, reset=True)
        self.relay.request(limit=("voltage", 20000), reset=True)
        self.relay.report(packet(closed=1))
        self.relay.request(reset=True)
        self.relay.report(packet(blocked=3))
        self.relay.close()
        self.relay.request(reset=True)
        self.assertIsNone(self.relay.task)
        self.client.write_gatt_char.assert_not_called()

    async def test_timeout_and_late_reply(self):
        self.client.write_gatt_char.side_effect = asyncio.TimeoutError
        self.relay.request(reset=True)
        await self.relay.task
        self.relay.report(packet(b"A6"))
        self.assertFalse(self.relay.supported)
        self.assertIsNone(self.relay.state)
        self.assertFalse(self.relay.reset_pending)
        self.assertNotIn("сброшена", self.update.call_args.args[1])
