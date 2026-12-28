"""PZEM BLE protocol, measurement history and connection lifecycle."""
import asyncio
import logging
import math
import re
import sqlite3
import struct
import time
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Optional

GRAPH_POINTS = 61  # Both ends of a six-minute interval at 6 s per sample.
DEVICE_NAME = "ESP32-PZEM"
SERVICE_UUID = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
TX_UUID = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
RX_UUID = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"


def permissions_for(sdk):
    if sdk >= 31:
        return ["android.permission.BLUETOOTH_SCAN", "android.permission.BLUETOOTH_CONNECT"]
    return ["android.permission.ACCESS_FINE_LOCATION"]


@dataclass(frozen=True)
class Reading:
    timestamp: float
    voltage: Optional[float]
    current: Optional[float]
    power: Optional[float]
    temperature: Optional[float]
    energy: Optional[float]
    legacy: bool = False
    sample_key: Optional[str] = None


def parse_readings(data, received=None):
    """Match include/telemetry.h. Never strip binary whitespace or split binary bytes."""
    received = time.time() if received is None else received
    if data.startswith(b"P3"):
        if len(data) != 20:
            return

        def field(start, size, scale):
            raw = int.from_bytes(data[start:start + size], "little")
            return None if raw == (1 << (8 * size)) - 1 else raw / scale

        age = int.from_bytes(data[2:6], "little") / 1000
        temp = int.from_bytes(data[14:16], "little", signed=True)
        yield Reading(received - age, field(6, 2, 100), field(8, 3, 1000),
                      field(11, 3, 10), None if temp == -32768 else temp / 10,
                      field(16, 4, 1000))
        return

    # Original ESP32 sketch: V, A, °C, uptime (seconds). No W or kWh.
    for line in data.splitlines():
        try:
            v, i, t, uptime = map(float, line.strip().split(b","))
        except ValueError:
            continue
        if all(map(math.isfinite, (v, i, t, uptime))) and uptime >= 0 and uptime.is_integer():
            yield Reading(received, v, i, None, t if t != -127 else None, None, True)


class Replay:
    """H5 anchors device uptime to the phone clock. P5 keeps P3 measurement fields."""
    HEADER = struct.Struct("<2sQQH")

    def __init__(self):
        self.boot = None
        self.pending = None
        self.last_tick = None

    def feed(self, packet, received):
        if packet.startswith(b"H5"):
            if len(packet) != self.HEADER.size:
                raise ValueError("Повреждён заголовок истории")
            _, self.boot, self.anchor, self.count = self.HEADER.unpack(packet)
            if self.count > 64:
                raise ValueError("Неверный размер истории")
            self.offset = received - self.anchor / 1000
            self.last_tick = None
            self.pending = []
            return None
        if packet == b"E5":
            if self.pending is None or len(self.pending) != self.count:
                raise ValueError("История получена не полностью")
            batch, self.pending = self.pending, None
            return batch
        if not packet.startswith(b"P5") or len(packet) != 20 or self.boot is None:
            raise ValueError("Нет синхронизации с ESP32")

        low = int.from_bytes(packet[2:6], "little")
        if self.pending is not None:
            # Recover full uptime even if the buffer crosses a millis() rollover.
            tick = self.anchor - ((self.anchor - low) & 0xffffffff)
            if tick < 0 or len(self.pending) >= self.count:
                raise ValueError("Неверная точка истории")
        else:
            previous = self.last_tick if self.last_tick is not None else self.anchor
            tick = previous + ((low - previous) & 0xffffffff)
            if tick - previous > 11000:
                raise ValueError("Нарушена последовательность данных")
        if self.last_tick is not None and tick <= self.last_tick:
            raise ValueError("Нарушен порядок измерений")
        self.last_tick = tick
        row, = parse_readings(b"P3" + bytes(4) + packet[6:], self.offset + tick / 1000)
        row = replace(row, sample_key=f"{self.boot:016x}-{tick}")
        if self.pending is None:
            return [row]
        self.pending.append(row)
        return None


class History:
    def __init__(self, path):
        self.path = path

    def load(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS readings
                          (id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp TEXT,
                           voltage REAL, current REAL, power REAL, energy REAL,
                           temperature REAL, protocol INTEGER, sample_key TEXT)""")
            columns = {r[1] for r in db.execute("PRAGMA table_info(readings)")}
            for name, kind in (("temperature", "REAL"), ("protocol", "INTEGER"), ("sample_key", "TEXT")):
                if name not in columns:
                    db.execute(f"ALTER TABLE readings ADD COLUMN {name} {kind}")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS sample_ids ON readings(sample_key)")
            db.execute("CREATE INDEX IF NOT EXISTS sample_time ON readings(timestamp, id)")
            rows = db.execute("""SELECT timestamp,voltage,current,power,temperature,energy,protocol,sample_key
                                 FROM readings ORDER BY timestamp DESC,id DESC LIMIT ?""",
                              (GRAPH_POINTS,)).fetchall()
        history = []
        for stamp, v, i, p, t, e, protocol, key in reversed(rows):
            try:
                at = datetime.fromisoformat(stamp).timestamp()
            except (TypeError, ValueError, OverflowError, OSError):
                continue
            # 0.2 incorrectly stored temperature and uptime as power and energy.
            history.append(Reading(at, v, i, p if protocol == 3 else None, t,
                                   e if protocol == 3 else None, protocol != 3, key))
        return history

    def save(self, row):
        self.save_batch([row])

    def save_batch(self, rows):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executemany(
                """INSERT OR IGNORE INTO readings
                   (timestamp,voltage,current,power,temperature,energy,protocol,sample_key)
                   VALUES (?,?,?,?,?,?,?,?)""",
                [(datetime.fromtimestamp(row.timestamp).isoformat(), row.voltage,
                  row.current, row.power, row.temperature, row.energy, 1 if row.legacy else 3,
                  row.sample_key) for row in rows],
            )


def merge_readings(previous, incoming):
    # A replay can overlap the local DB and can also fill an older hole.
    rows = []
    seen = set()
    for group in (previous, incoming):
        for row in group:
            if row.sample_key is not None:
                if row.sample_key in seen:
                    continue
                seen.add(row.sample_key)
            rows.append(row)
    return sorted(rows, key=lambda row: row.timestamp)[-GRAPH_POINTS:]


# Title, readout precision, unit. Limits use the same fixed point as P3.
METRICS = {
    "current": ("Ток", 3, "А"),
    "voltage": ("Напряжение", 2, "В"),
    "temperature": ("Температура", 1, "°C"),
}
LIMITS = {"current": ("I", 100000), "voltage": ("V", 26000)}
REASONS = ("", "превышен ток", "превышено напряжение", "нет данных PZEM", "ошибка памяти ESP")
STATUS_FRAME = struct.Struct("<2sBBBII")


def parse_limit(field, text):
    _, digits, unit = METRICS[field]
    _, maximum = LIMITS[field]
    match = re.fullmatch(r"([0-9]{1,3})(?:[.,]([0-9]{1,%d}))?" % digits, text.strip())
    if match:
        value = int(match[1] + (match[2] or "").ljust(digits, "0"))
        if 0 < value <= maximum:
            return value
    raise ValueError(f"От {1 / 10**digits:g} до {maximum / 10**digits:g} {unit}, до {digits} знаков после запятой")


def graph_window(rows, field):
    end = rows[-1].timestamp if rows else time.time()
    points = []
    values = []
    for row in rows:
        if end - 360 <= row.timestamp <= end:
            value = getattr(row, field)
            if value is None or not math.isfinite(value):
                value = None
            else:
                values.append(value)
            points.append((row.timestamp, value))
    stats = (max(values), math.fsum(values) / len(values), min(values)) if values else None
    return end, points, stats


class Relay:
    """One instance per connection. Never replay a command after reconnect."""
    def __init__(self, client, rx, update):
        self.client = client
        self.rx = rx
        self.update = update
        self.active = True
        self.busy = False
        self.answer = asyncio.Event()
        self.reset_answer = asyncio.Event()
        self.reset_pending = False
        self.state = None
        self.task = None
        self.supported = False
        self.limits = {"current": 0, "voltage": 0}
        self.blocked = self.trip = 0

    def close(self):
        self.active = False
        if self.task and not self.task.done():
            self.task.cancel()

    def report(self, packet):
        if not self.active:
            return
        is_reset = packet.startswith(b"A6")
        if is_reset and not self.reset_pending:
            return
        if packet in (b"RELAY:ON", b"RELAY:OFF"):
            # Older firmware has opposite polarity and no autonomous cutoff.
            self.supported = False
            self.state = None
        elif len(packet) == STATUS_FRAME.size and packet.startswith((b"R4", b"A6")):
            _, closed, blocked, trip, ma, cv = STATUS_FRAME.unpack(packet)
            if (closed > 1 or blocked >= len(REASONS) or trip >= len(REASONS)
                    or ma > LIMITS["current"][1] or cv > LIMITS["voltage"][1]
                    or (closed and (blocked or trip))):
                return
            self.state = bool(closed)
            self.supported = True
            self.blocked, self.trip = blocked, trip
            self.limits = {"current": ma, "voltage": cv}
        else:
            return
        if is_reset:
            self.reset_answer.set()
        else:
            self.answer.set()
        if not self.busy:
            self.update(self, self.description())

    def description(self):
        if not self.supported:
            return "Для управления обновите ESP32 до 0.4"
        if self.state:
            return "Реле замкнуто"
        if self.blocked:
            return "Разомкнуто · " + REASONS[self.blocked]
        if self.trip:
            return "Причина отключения · " + REASONS[self.trip]
        return "Реле разомкнуто"

    async def write(self, data):
        timeout = 35 if data == b"STATUS" and self.state is None else 4
        await asyncio.wait_for(self.client.write_gatt_char(self.rx, data, response=True), timeout)

    def request(self, energized=None, *, limit=None, reset=False):
        """None reads state. Only a confirmed user action passes a boolean."""
        if not self.active or self.busy or not self.client.is_connected:
            return
        if reset and (energized is not None or limit is not None or not self.supported
                      or self.state is not False or not (self.trip or self.blocked)):
            return
        if limit is not None:
            field, value = limit
            if (not self.supported or energized is not None or field not in LIMITS
                    or type(value) is not int or not 0 < value <= LIMITS[field][1]):
                return
        if energized is not None and not self.supported:
            return
        if energized is True and (self.state is not False or self.blocked or self.trip):
            return
        self.busy = True
        self.update(self, "Проверка аварии…" if reset else "Сохранение порога…" if limit else
                    "Запрос состояния…" if energized is None else "Отправка команды…")
        self.task = asyncio.create_task(self._request(energized, limit, reset))

    async def _reset_trip(self):
        # R4 may arrive spontaneously. Only the dedicated A6 reply confirms a reset.
        self.reset_answer.clear()
        self.reset_pending = True
        try:
            await self.write(b"RESET_TRIP")
            await asyncio.wait_for(self.reset_answer.wait(), 4)
        finally:
            self.reset_pending = False
        if self.state is not False or not self.supported:
            return self.description()
        if self.blocked:
            return "Сброс отклонён · " + REASONS[self.blocked]
        if self.trip:
            return "Авария сохраняется · " + REASONS[self.trip]
        return "Авария сброшена · реле разомкнуто"

    async def _request(self, energized, limit, reset=False):
        try:
            message = await self._reset_trip() if reset else await self._send_command(energized, limit)
        except asyncio.TimeoutError:
            self.state = None
            self.supported = False
            message = "Нет ответа на сброс · нужна ESP32 0.6" if reset else "Нет подтверждения от ESP"
        except Exception:
            self.state = None
            self.supported = False
            logging.exception("Relay request failed")
            message = "Ошибка связи с реле"
        finally:
            self.busy = False
        if self.active:
            self.update(self, message)

    async def _send_command(self, energized, limit):
        if limit:
            field, value = limit
            await self.write(f"{LIMITS[field][0]}:{value}".encode("ascii"))
        elif energized is not None:
            await self.write(b"RELAY_ON" if energized else b"RELAY_OFF")
        self.answer.clear()
        await self.write(b"STATUS")
        await asyncio.wait_for(self.answer.wait(), 4)
        message = self.description()
        if limit and (not self.supported or self.limits[field] != value):
            message = "Порог не подтверждён · " + message.lower()
        elif energized is not None and self.state != energized:
            message = "Не выполнено • " + message.lower()
        return message


async def receive(client, on_reading, status, relay_update, on_batch=None):
    replay = Replay()
    packets = asyncio.Queue()
    relay = None

    def notification(_, data):
        packet = bytes(data)
        if packet.startswith((b"R4", b"A6")) or packet in (b"RELAY:ON", b"RELAY:OFF"):
            if relay:
                relay.report(packet)
        else:
            packets.put_nowait((packet, time.time()))

    try:
        await asyncio.wait_for(client.connect(), timeout=25)
        service = client.services.get_service(SERVICE_UUID)
        tx = service.get_characteristic(TX_UUID) if service else None
        rx = service.get_characteristic(RX_UUID) if service else None
        if not tx or "notify" not in tx.properties:
            if not rx or "notify" not in rx.properties:
                raise RuntimeError("У ESP32 нет уведомлений PZEM")
            tx, rx = rx, None  # Standard UART devices are read-only here.
        await asyncio.wait_for(client.start_notify(tx, notification), timeout=40)
        status("Подключено • ожидание данных")
        if rx and "write" in rx.properties:
            relay = Relay(client, rx, relay_update)
            relay.request()
        else:
            relay_update(None, "Реле недоступно")
        last_packet = last_check = time.monotonic()
        while client.is_connected:
            # Original firmware only reports changes of the physical button on STATUS.
            if relay and not relay.busy and time.monotonic() - last_check >= 12:
                last_check = time.monotonic()
                relay.request()
            try:
                packet, received = await asyncio.wait_for(packets.get(), timeout=1)
            except asyncio.TimeoutError:
                if time.monotonic() - last_packet > (5 if replay.pending is not None else 20):
                    raise RuntimeError("Прервалась передача замеров")
                continue
            last_packet = time.monotonic()
            if packet.startswith((b"H5", b"P5", b"E5")):
                rows = replay.feed(packet, received)
                if rows is None:
                    if packet.startswith(b"H5"):
                        status("Восстановление истории…")
                    continue
                if packet == b"E5":
                    if rows and on_batch:
                        await on_batch(rows)
                        continue
                    status("Подключено")
                for row in rows:
                    await on_reading(row)
                continue
            rows = list(parse_readings(packet, received))
            if not rows:
                status("Неверный формат данных ESP32")
            for row in rows:
                await on_reading(row)
    finally:
        if relay:
            relay.close()
        relay_update(None, "Нет связи с реле")
        if relay and relay.task:
            await asyncio.gather(relay.task, return_exceptions=True)
        try:
            await asyncio.wait_for(client.disconnect(), timeout=5)
        except Exception:
            logging.exception("BLE disconnect failed")


async def monitor(find_device, client_factory, history, display, status, relay_update, display_batch):
    async def on_batch(rows):
        try:
            await asyncio.to_thread(history.save_batch, rows)
        except sqlite3.Error:
            logging.exception("Cannot save replay")
            status("Подключено • ошибка записи в БД")
        else:
            status("Подключено")
        display_batch(rows)

    async def on_reading(row):
        try:
            await asyncio.to_thread(history.save, row)
        except sqlite3.Error:
            logging.exception("Cannot save reading")
            status("Подключено • ошибка записи в БД")
        else:
            status("Прошивка 0.3 нужна для Вт и кВт·ч" if row.legacy else "Подключено")
        display(row)

    while True:
        try:
            status("Поиск ESP32-PZEM…")
            device = await find_device(DEVICE_NAME)
            if device is None:
                status("ESP32 не найден • повтор через 5 с")
            else:
                status("Подключение к ESP32-PZEM…")
                await receive(client_factory(device), on_reading, status, relay_update, on_batch)
                status("Связь потеряна • повтор через 5 с")
        except asyncio.TimeoutError:
            status("ESP32 не отвечает • повтор через 5 с")
        except Exception as exc:
            logging.exception("BLE connection failed")
            status(f"Ошибка BLE: {str(exc)[:100]}")
        await asyncio.sleep(5)
