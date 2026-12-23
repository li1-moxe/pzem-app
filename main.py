import time
import threading
import queue
import sqlite3
import os
import asyncio
import sys
import traceback
from datetime import datetime

from kivy.app import App
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.label import Label
from kivy.uix.button import Button
from kivy.clock import Clock
from kivy.core.window import Window
from kivy.uix.widget import Widget
from kivy.graphics import Line, Color, Rectangle

# --- Логирование в файл для диагностики ---
LOG_FILE = '/storage/emulated/0/Download/pzem_log.txt'
try:
    _logf = open(LOG_FILE, 'w')
    def _log(msg):
        _logf.write(msg + '\n')
        _logf.flush()
    sys.stdout = type('Log', (), {'write': lambda s, m: _log(m), 'flush': lambda s: None})()
    sys.stderr = type('Log', (), {'write': lambda s, m: _log(m), 'flush': lambda s: None})()
except Exception as e:
    pass

_log = lambda m: None
try:
    _log = lambda m: open(LOG_FILE, 'a').write(m + '\n') or open(LOG_FILE, 'a').close()
except:
    pass

_log("=== PZEM App started ===")

try:
    from bleak import BleakScanner, BleakClient
    _log("bleak imported OK")
except Exception as e:
    _log(f"bleak import FAILED: {e}")
    BleakScanner = None
    BleakClient = None

try:
    from android.permissions import request_permissions, Permission
    ANDROID = True
    _log("android.permissions imported OK")
except ImportError:
    ANDROID = False
    _log("android.permissions not available (desktop?)")

DEVICE_NAME = "ESP32-PZEM"
SERVICE_UUID = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
CHAR_TX_UUID = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
CHAR_RX_UUID = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"

# Правильный путь к БД на Android
def _get_db_path():
    # На Android: используем приватную директорию приложения
    android_private = os.environ.get('ANDROID_PRIVATE')
    if android_private and os.path.isdir(android_private):
        return os.path.join(android_private, 'pzem.db')
    # Fallback: текущая директория
    return os.path.join(os.getcwd(), 'pzem.db')

DB_FILE = _get_db_path()
_log(f"DB path: {DB_FILE}")

def db_init():
    _log("db_init called")
    try:
        conn = sqlite3.connect(DB_FILE)
        c = conn.cursor()
        c.execute('''CREATE TABLE IF NOT EXISTS readings
                     (id INTEGER PRIMARY KEY AUTOINCREMENT,
                      timestamp TEXT, voltage REAL, current REAL,
                      power REAL, energy REAL)''')
        conn.commit()
        conn.close()
        _log("db_init OK")
    except Exception as e:
        _log(f"db_init FAILED: {e}")

def db_save(voltage, current, power, energy):
    try:
        conn = sqlite3.connect(DB_FILE)
        c = conn.cursor()
        c.execute('INSERT INTO readings (timestamp, voltage, current, power, energy) VALUES (?,?,?,?,?)',
                  (datetime.now().isoformat(), voltage, current, power, energy))
        conn.commit()
        conn.close()
    except Exception as e:
        _log(f"db_save error: {e}")

def db_last_60():
    try:
        conn = sqlite3.connect(DB_FILE)
        c = conn.cursor()
        c.execute('SELECT voltage, current, power, energy FROM readings ORDER BY id DESC LIMIT 60')
        rows = c.fetchall()
        conn.close()
        rows.reverse()
        return rows
    except:
        return []

class SimpleGraph(Widget):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.data = []
        self.bind(pos=self._redraw, size=self._redraw)

    def set_data(self, values):
        self.data = list(values)
        self._redraw()

    def _redraw(self, *args):
        self.canvas.clear()
        with self.canvas:
            Color(0.1, 0.1, 0.2)
            Rectangle(pos=self.pos, size=self.size)
            if len(self.data) < 2:
                return
            Color(0, 1, 0.3)
            max_y = max(self.data) if max(self.data) > 0 else 1
            min_y = min(self.data) if min(self.data) >= 0 else 0
            range_y = max_y - min_y if max_y != min_y else 1
            step_x = self.width / (len(self.data) - 1)
            pts = []
            for i, y in enumerate(self.data):
                x = self.x + i * step_x
                yy = self.y + (y - min_y) / range_y * (self.height - 10) + 5
                pts.extend([x, yy])
            Line(points=pts, width=2)

class MainLayout(BoxLayout):
    def __init__(self, app, **kwargs):
        super().__init__(orientation='vertical', padding=10, spacing=10, **kwargs)
        self.app = app
        self.status_label = Label(text="Инициализация...", size_hint_y=0.1, font_size='16sp')
        self.add_widget(self.status_label)
        self.voltage_label = Label(text="Напряжение: -- В", size_hint_y=0.1, font_size='18sp')
        self.add_widget(self.voltage_label)
        self.current_label = Label(text="Ток: -- А", size_hint_y=0.1, font_size='18sp')
        self.add_widget(self.current_label)
        self.power_label = Label(text="Мощность: -- Вт", size_hint_y=0.1, font_size='18sp')
        self.add_widget(self.power_label)
        self.energy_label = Label(text="Энергия: -- кВт·ч", size_hint_y=0.1, font_size='18sp')
        self.add_widget(self.energy_label)
        self.graph = SimpleGraph(size_hint_y=0.4)
        self.add_widget(self.graph)
        self.btn = Button(text="Перезапустить BLE", size_hint_y=0.1)
        self.btn.bind(on_press=lambda x: app.restart_ble())
        self.add_widget(self.btn)

class BLEWorker:
    def __init__(self, app):
        self.app = app
        self.running = False
        self.data_queue = queue.Queue()

    async def scan_and_connect(self):
        if BleakScanner is None:
            Clock.schedule_once(lambda dt: self.app.set_status("BLE недоступен"))
            return
        self.running = True
        while self.running:
            try:
                Clock.schedule_once(lambda dt: self.app.set_status("Сканирование BLE..."))
                devices = await BleakScanner.discover(timeout=5.0)
                target = None
                for d in devices:
                    if d.name and DEVICE_NAME in d.name:
                        target = d
                        break
                if not target:
                    Clock.schedule_once(lambda dt: self.app.set_status("ESP32 не найден, повтор через 5с..."))
                    await asyncio.sleep(5)
                    continue
                Clock.schedule_once(lambda dt: self.app.set_status(f"Подключение к {target.name}..."))
                async with BleakClient(target.address) as client:
                    Clock.schedule_once(lambda dt: self.app.set_status("Подключено!"))
                    def handler(sender, data):
                        try:
                            text = data.decode('utf-8').strip()
                            self.data_queue.put(text)
                        except:
                            pass
                    await client.start_notify(CHAR_TX_UUID, handler)
                    while self.running and client.is_connected:
                        try:
                            msg = self.data_queue.get(timeout=2)
                            parts = msg.split(',')
                            if len(parts) >= 4:
                                v, i, p, e = float(parts[0]), float(parts[1]), float(parts[2]), float(parts[3])
                                Clock.schedule_once(lambda dt, vv=v, ii=i, pp=p, ee=e: self.app.update_display(vv, ii, pp, ee))
                                Clock.schedule_once(lambda dt, vv=v, ii=i, pp=p, ee=e: db_save(vv, ii, pp, ee))
                                Clock.schedule_once(lambda dt: self.app.update_graph())
                        except queue.Empty:
                            pass
                        await asyncio.sleep(0.1)
            except Exception as e:
                Clock.schedule_once(lambda dt, err=str(e): self.app.set_status(f"Ошибка: {err[:50]}"))
                await asyncio.sleep(5)

    def stop(self):
        self.running = False

class PZEMApp(App):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.ble = None
        self.loop = None
        self.thread = None

    def build(self):
        _log("build() called")
        Window.clearcolor = (0.05, 0.05, 0.1, 1)
        try:
            db_init()
            _log("db_init done")
        except Exception as e:
            _log(f"db_init exception: {e}")
        self.layout = MainLayout(self)
        _log("MainLayout created")
        try:
            self.start_ble()
            _log("BLE started")
        except Exception as e:
            _log(f"start_ble exception: {e}")
            self.layout.status_label.text = f"Ошибка BLE: {str(e)[:40]}"
        return self.layout

    def start_ble(self):
        if ANDROID:
            try:
                request_permissions([
                    Permission.BLUETOOTH, Permission.BLUETOOTH_ADMIN,
                    Permission.BLUETOOTH_SCAN, Permission.BLUETOOTH_CONNECT,
                    Permission.ACCESS_FINE_LOCATION,
                ])
            except Exception as e:
                _log(f"permissions error: {e}")
        self.ble = BLEWorker(self)
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self._run_loop, daemon=True)
        self.thread.start()

    def _run_loop(self):
        asyncio.set_event_loop(self.loop)
        self.loop.run_until_complete(self.ble.scan_and_connect())

    def restart_ble(self):
        if self.ble:
            self.ble.stop()
        self.start_ble()

    def set_status(self, text):
        self.layout.status_label.text = text

    def update_display(self, v, i, p, e):
        self.layout.voltage_label.text = f"Напряжение: {v:.2f} В"
        self.layout.current_label.text = f"Ток: {i:.3f} А"
        self.layout.power_label.text = f"Мощность: {p:.2f} Вт"
        self.layout.energy_label.text = f"Энергия: {e:.3f} кВт·ч"

    def update_graph(self):
        rows = db_last_60()
        voltages = [r[0] for r in rows]
        self.layout.graph.set_data(voltages)

if __name__ == '__main__':
    _log("=== Starting PZEMApp ===")
    try:
        PZEMApp().run()
    except Exception as e:
        _log(f"FATAL: {e}\n{traceback.format_exc()}")
        raise