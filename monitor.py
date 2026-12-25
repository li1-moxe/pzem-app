"""BLE protocol and local history. This module is independent of Kivy."""
import asyncio
import logging
import math
import sqlite3
from contextlib import closing
from datetime import datetime

DEVICE_NAME = "ESP32-PZEM"
# The original firmware uses 0002. Standard Nordic UART TX is 0003.
NOTIFY_UUIDS = (
    "6e400002-b5a3-f393-e0a9-e50e24dcca9e",
    "6e400003-b5a3-f393-e0a9-e50e24dcca9e",
)


def permissions_for(sdk):
    if sdk >= 31:
        return ["android.permission.BLUETOOTH_SCAN", "android.permission.BLUETOOTH_CONNECT"]
    return ["android.permission.ACCESS_FINE_LOCATION"]


def parse_readings(data):
    """The ESP sends one CSV row per notification, optionally newline-separated."""
    for line in data.splitlines():
        fields = line.strip().split(b",")
        if len(fields) < 4:
            continue
        try:
            values = tuple(float(part) for part in fields[:4])
        except ValueError:
            continue
        if all(map(math.isfinite, values)):
            yield values


def notify_characteristic(services):
    for uuid in NOTIFY_UUIDS:
        characteristic = services.get_characteristic(uuid)
        if characteristic and "notify" in characteristic.properties:
            return characteristic
    raise RuntimeError("У ESP32 нет характеристики UART с уведомлениями")


class History:
    def __init__(self, path):
        self.path = path

    def load(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS readings
                          (id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp TEXT,
                           voltage REAL, current REAL, power REAL, energy REAL)""")
            rows = db.execute(
                "SELECT voltage FROM readings ORDER BY id DESC LIMIT 60"
            ).fetchall()
        return [row[0] for row in reversed(rows)]

    def save(self, values):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "INSERT INTO readings (timestamp,voltage,current,power,energy) VALUES (?,?,?,?,?)",
                (datetime.now().isoformat(), *values),
            )


async def receive(client, on_reading, status):
    # Bleak dispatches notifications on the asyncio loop. Never block that loop
    # waiting for a notification, and discard this queue on reconnect.
    packets = asyncio.Queue()
    try:
        await asyncio.wait_for(client.connect(), timeout=25)
        characteristic = notify_characteristic(client.services)
        await asyncio.wait_for(
            client.start_notify(characteristic, lambda _, data: packets.put_nowait(bytes(data))),
            timeout=10,
        )
        status("Подключено • ожидание данных")
        while client.is_connected:
            try:
                packet = await asyncio.wait_for(packets.get(), timeout=1)
            except asyncio.TimeoutError:
                continue
            rows = list(parse_readings(packet))
            if not rows:
                status("Неверный формат данных ESP32")
            for row in rows:
                await on_reading(row)
    finally:
        try:
            await asyncio.wait_for(client.disconnect(), timeout=5)
        except Exception:
            logging.exception("BLE disconnect failed")


async def monitor(find_device, client_factory, history, display, status):
    async def on_reading(values):
        try:
            await asyncio.to_thread(history.save, values)
        except sqlite3.Error:
            logging.exception("Cannot save reading")
            status("Подключено • ошибка записи в БД")
        else:
            status("Подключено")
        display(values)

    while True:
        try:
            status("Поиск ESP32-PZEM…")
            device = await find_device(DEVICE_NAME)
            if device is None:
                status("ESP32 не найден • повтор через 5 с")
            else:
                status("Подключение к ESP32-PZEM…")
                await receive(client_factory(device), on_reading, status)
                status("Связь потеряна • повтор через 5 с")
        except asyncio.TimeoutError:
            status("ESP32 не отвечает • повтор через 5 с")
        except Exception as exc:
            logging.exception("BLE connection failed")
            status(f"Ошибка BLE: {str(exc)[:100]}")
        await asyncio.sleep(5)
