import sqlite3
import struct
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from monitor import History, Replay, graph_window, merge_readings


def header(uptime, count, boot=42):
    return struct.pack("<2sQQH", b"H5", boot, uptime, count)


def point(tick):
    return b"P5" + struct.pack("<I", tick & 0xffffffff) + bytes.fromhex(
        "0a5a d20400 c20a00 ccff 40e20100")


def snapshot(start, count, clock=1000, boot=42):
    replay = Replay()
    end = start + (count - 1) * 6000
    replay.feed(header(end, count, boot), clock)
    for k in range(count):
        assert replay.feed(point(start + k * 6000), clock + k * .05) is None
    return replay.feed(b"E5", clock + 4)


class ReplayTests(unittest.TestCase):
    def test_entire_window_after_five_minutes_away(self):
        old = snapshot(6000, 20, 700)
        new = snapshot(42000, 64)
        rows = merge_readings(old, new)
        self.assertEqual(len(rows), 61)
        self.assertEqual([r.timestamp for r in rows], list(range(640, 1001, 6)))
        for field in ("current", "voltage", "temperature"):
            self.assertEqual(len(graph_window(rows, field)[1]), 61)
        self.assertEqual((rows[0].current, rows[0].voltage, rows[0].temperature), (1.234,230.5,-5.2))

    def test_reopening_with_jitter_and_a_missing_middle_point(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "pzem.db"
            db = History(path)
            db.load()
            rows = snapshot(6000, 64)
            db.save_batch(rows[:40] + rows[41:])
            db.save_batch(snapshot(6000, 64, 1000.27))
            db.save_batch(snapshot(6000, 64, 1000.05))
            db = History(path)
            restored = db.load()
            self.assertEqual([r.sample_key for r in restored], [r.sample_key for r in rows[-61:]])
            with closing(sqlite3.connect(path)) as sql:
                self.assertEqual(sql.execute("SELECT COUNT(*) FROM readings").fetchone()[0], 64)

    def test_do_not_commit_partial_replay(self):
        replay = Replay()
        replay.feed(header(18000, 3), 1000)
        self.assertIsNone(replay.feed(point(6000), 1000))
        self.assertIsNone(replay.feed(point(18000), 1000))
        with self.assertRaises(ValueError):
            replay.feed(b"E5", 1001)
        self.assertEqual(len(snapshot(6000, 3)), 3)

    def test_rollover_and_restart(self):
        start = 2**32 - 7000
        rows = snapshot(start, 3)
        self.assertEqual([r.timestamp for r in rows], [988, 994, 1000])
        self.assertNotEqual(snapshot(6000, 1, boot=1), snapshot(6000, 1, boot=2))
        replay = Replay()
        replay.feed(header(start, 0), 1000)
        self.assertEqual(replay.feed(b"E5", 1000), [])
        self.assertAlmostEqual(replay.feed(point(start + 9000), 1009.4)[0].timestamp, 1009)

    def test_malformed_packets(self):
        for packet in (point(6000), b"H5", header(6000, 65), b"E5"):
            with self.assertRaises(ValueError):
                Replay().feed(packet, 1)
