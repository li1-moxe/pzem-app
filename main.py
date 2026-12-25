import sys
import os
import traceback
import threading
import queue
import sqlite3
import asyncio
from datetime import datetime

# --- Глобальный перехват крашей: показываем на экране ---
_crash = []

def _hook(exc_type, exc_value, exc_tb):
    _crash.append(''.join(traceback.format_exception(exc_type, exc_value, exc_tb)))
sys.excepthook = _hook

from kivy.app import App
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.label import Label
from kivy.uix.button import Button
from kivy.clock import Clock
from kivy.core.window import Window
from kivy.uix.widget import Widget
from kivy.graphics import Line, Color, Rectangle

# --- Проверяем bleak на уровне импорта ---
BLEAK_OK = False
BLEAK_ERR = ""
try:
    from bleak import BleakScanner, BleakClient
    BLEAK_OK = True
except Exception as e:
    BLEAK_ERR = str(e)

ANDROID = False
try:
    from android.permissions import request_permissions, Permission
    ANDROID = True
except Exception:
    pass

DEVICE_NAME = "ESP32-PZEM"
CHAR_TX_UUID = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"

def _get_db_path():
    p = os.environ.get('ANDROID_PRIVATE')
    if p and os.path.isdir(p):
        return os.path.join(p, 'pzem.db')
    return os.path.join(os.getcwd(), 'pzem.db')

DB_FILE = _get_db_path()

def db_init():
    try:
        c = sqlite3.connect(DB_FILE)
        c.execute('''CREATE TABLE IF NOT EXISTS readings
                     (id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp TEXT,
                      voltage REAL, current REAL, power REAL, energy REAL)''')
        c.commit(); c.close()
        return "OK"
    except Exception as e:
        return str(e)

def db_save(v, i, p, e):
    try:
        c = sqlite3.connect(DB_FILE)
        c.execute('INSERT INTO readings (timestamp,voltage,current,power,energy) VALUES (?,?,?,?,?)',
                  (datetime.now().isoformat(), v, i, p, e))
        c.commit(); c.close()
    except Exception:
        pass

def db_last_60():
    try:
        c = sqlite3.connect(DB_FILE)
        rows = c.execute('SELECT voltage FROM readings ORDER BY id DESC LIMIT 60').fetchall()
        c.close()
        return [r[0] for r in reversed(rows)]
    except Exception:
        return []

class SimpleGraph(Widget):
    def __init__(self, **kw):
        super().__init__(**kw)
        self.data = []
        self.bind(pos=self._redraw, size=self._redraw)
    def set_data(self, vals):
        self.data = list(vals); self._redraw()
    def _redraw(self, *a):
        self.canvas.clear()
        with self.canvas:
            Color(0.1, 0.1, 0.2); Rectangle(pos=self.pos, size=self.size)
            if len(self.data) < 2: return
            Color(0, 1, 0.3)
            mx = max(self.data) or 1; mn = min(self.data) if min(self.data) >= 0 else 0
            ry = (mx - mn) or 1
            sx = self.width / (len(self.data) - 1)
            pts = []
            for i, y in enumerate(self.data):
                pts.extend([self.x + i*sx, self.y + (y-mn)/ry*(self.height-10)+5])
            Line(points=pts, width=2)

class BLEWorker:
    def __init__(self, app):
        self.app = app; self.running = False; self.q = queue.Queue()
    async def scan(self):
        self.running = True
        while self.running:
            try:
                Clock.schedule_once(lambda dt: self.app.set_status("Сканирование BLE..."))
                devs = await BleakScanner.discover(timeout=5.0)
                tgt = None
                for d in devs:
                    if d.name and DEVICE_NAME in d.name: tgt = d; break
                if not tgt:
                    Clock.schedule_once(lambda dt: self.app.set_status("ESP32 не найден, повтор 5с..."))
                    await asyncio.sleep(5); continue
                Clock.schedule_once(lambda dt: self.app.set_status(f"Подключение к {tgt.name}..."))
                async with BleakClient(tgt.address) as cl:
                    Clock.schedule_once(lambda dt: self.app.set_status("Подключено!"))
                    def h(s, d):
                        try: self.q.put(d.decode('utf-8').strip())
                        except: pass
                    await cl.start_notify(CHAR_TX_UUID, h)
                    while self.running and cl.is_connected:
                        try:
                            m = self.q.get(timeout=2)
                            p = m.split(',')
                            if len(p) >= 4:
                                v,i,pw,e = float(p[0]),float(p[1]),float(p[2]),float(p[3])
                                Clock.schedule_once(lambda dt: self.app.update_display(v,i,pw,e))
                                Clock.schedule_once(lambda dt: db_save(v,i,pw,e))
                                Clock.schedule_once(lambda dt: self.app.update_graph())
                        except queue.Empty: pass
                        await asyncio.sleep(0.1)
            except Exception as e:
                Clock.schedule_once(lambda dt, err=str(e): self.app.set_status(f"Ошибка: {err[:60]}"))
                await asyncio.sleep(5)
    def stop(self): self.running = False

class MainLayout(BoxLayout):
    def __init__(self, app, **kw):
        super().__init__(orientation='vertical', padding=10, spacing=8, **kw)
        self.app = app
        self.status = Label(text="Инициализация...", size_hint_y=0.1, font_size='16sp')
        self.add_widget(self.status)
        self.v = Label(text="Напряжение: -- В", size_hint_y=0.1, font_size='18sp'); self.add_widget(self.v)
        self.i = Label(text="Ток: -- А", size_hint_y=0.1, font_size='18sp'); self.add_widget(self.i)
        self.p = Label(text="Мощность: -- Вт", size_hint_y=0.1, font_size='18sp'); self.add_widget(self.p)
        self.e = Label(text="Энергия: -- кВт·ч", size_hint_y=0.1, font_size='18sp'); self.add_widget(self.e)
        self.g = SimpleGraph(size_hint_y=0.4); self.add_widget(self.g)
        self.btn = Button(text="Перезапустить BLE", size_hint_y=0.1)
        self.btn.bind(on_press=lambda x: app.restart()); self.add_widget(self.btn)

class PZEMApp(App):
    def build(self):
        Window.clearcolor = (0.05, 0.05, 0.1, 1)
        # Если bleak не импортировался — показываем ошибку НА ЭКРАНЕ
        if not BLEAK_OK:
            lay = BoxLayout(orientation='vertical', padding=20)
            lay.add_widget(Label(text="BLE НЕДОСТУПЕН", font_size='24sp', color=(1,0,0,1)))
            lay.add_widget(Label(text=f"Ошибка: {BLEAK_ERR}", font_size='14sp', halign='left'))
            lay.add_widget(Label(text=f"DB: {DB_FILE}", font_size='12sp'))
            return lay
        db_init()
        self.layout = MainLayout(self)
        self.start()
        return self.layout
    def start(self):
        if ANDROID:
            try:
                request_permissions([Permission.BLUETOOTH, Permission.BLUETOOTH_ADMIN,
                    Permission.BLUETOOTH_SCAN, Permission.BLUETOOTH_CONNECT,
                    Permission.ACCESS_FINE_LOCATION])
            except Exception: pass
        self.ble = BLEWorker(self)
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self._run, daemon=True).start()
    def _run(self):
        asyncio.set_event_loop(self.loop)
        self.loop.run_until_complete(self.ble.scan())
    def restart(self):
        if hasattr(self, 'ble'): self.ble.stop()
        self.start()
    def set_status(self, t): self.layout.status.text = t
    def update_display(self, v,i,p,e):
        self.layout.v.text = f"Напряжение: {v:.2f} В"
        self.layout.i.text = f"Ток: {i:.3f} А"
        self.layout.p.text = f"Мощность: {p:.2f} Вт"
        self.layout.e.text = f"Энергия: {e:.3f} кВт·ч"
    def update_graph(self):
        self.layout.g.set_data(db_last_60())

if __name__ == '__main__':
    try:
        PZEMApp().run()
    except Exception:
        # Если краш до UI — пишем в файл, который Android точно разрешает
        try:
            p = os.environ.get('ANDROID_PRIVATE', '/data/local/tmp')
            with open(os.path.join(p, 'crash.txt'), 'w') as f:
                f.write(traceback.format_exc())
        except Exception:
            pass
        raise
        raise
