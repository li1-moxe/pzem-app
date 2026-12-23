import time
import threading
import queue
import sqlite3
import os
import asyncio
from datetime import datetime

from kivy.app import App
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.label import Label
from kivy.uix.button import Button
from kivy.uix.scrollview import ScrollView
from kivy.clock import Clock
from kivy.core.window import Window
from kivy.uix.widget import Widget
from kivy.graphics import Line, Color, Rectangle
from kivy.uix.image import Image as KivyImage

from bleak import BleakScanner, BleakClient

try:
    from android.permissions import request_permissions, Permission
    ANDROID = True
except ImportError:
    ANDROID = False

# --- Константы BLE (Nordic UART Service на ESP32) ---
DEVICE_NAME = "ESP32-PZEM"
SERVICE_UUID = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
CHAR_TX_UUID = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"  # ESP → телефон
CHAR_RX_UUID = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"  # телефон → ESP

DB_FILE = os.path.join(os.path.expanduser('~'), 'pzem.db')

# --- SQLite ---
def db_init():
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute('''CREATE TABLE IF NOT EXISTS readings
                 (id INTEGER PRIMARY KEY AUTOINCREMENT,
                  timestamp TEXT,
                  voltage REAL,
                  current REAL,
                  power REAL,
                  energy REAL)''')
    conn.commit()
    conn.close()

def db_save(voltage, current, power, energy):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute('INSERT INTO readings (timestamp, voltage, current, power, energy) VALUES (?,?,?,?,?)',
              (datetime.now().isoformat(), voltage, current, power, energy))
    conn.commit()
    conn.close()

def db_last_60():
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute('SELECT voltage, current, power, energy FROM readings ORDER BY id DESC LIMIT 60')
    rows = c.fetchall()
    conn.close()
    rows.reverse()
    return rows

# --- BLE клиент ---
class BLEWorker:
    def __init__(self, app):
        self.app = app
        self.client = None
        self.running = False
        self.data_queue = queue.Queue()

    async def scan_and_connect(self):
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
                    self.client = client
                    Clock.schedule_once(lambda dt: self.app.set_status("Подключено!"))

                    def handler(sender, data):
                        try:
                            text = data.decode('utf-8').strip()
                            self.data_queue.put(text)
                        except Exception:
                            pass

                    await client.start_notify(CHAR_TX_UUID, handler)
                    while self.running and client.is_connected:
                        try:
                            msg = self.data_queue.get(timeout=2)
                            parts = msg.split(',')
                            if len(parts) >= 4:
                                v = float(parts[0])
                                i = float(parts[1])
                                p = float(parts[2])
                                e = float(parts[3])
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


# --- График на Kivy Canvas ---
class SimpleGraph(Widget):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.data = []  # список значений напряжения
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


# --- Главный экран ---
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


# --- Приложение ---
class PZEMApp(App):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.ble = None
        self.loop = None
        self.thread = None

    def build(self):
        Window.clearcolor = (0.05, 0.05, 0.1, 1)
        db_init()
        self.layout = MainLayout(self)
        self.start_ble()
        return self.layout

    def start_ble(self):
        if ANDROID:
            request_permissions([
                Permission.BLUETOOTH,
                Permission.BLUETOOTH_ADMIN,
                Permission.BLUETOOTH_SCAN,
                Permission.BLUETOOTH_CONNECT,
                Permission.ACCESS_FINE_LOCATION,
            ])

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
    PZEMApp().run()