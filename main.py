import asyncio
import logging
import os
import sqlite3
from collections import deque
from datetime import datetime

from kivy.app import App
from kivy.clock import Clock
from kivy.core.window import Window
from kivy.graphics import Color, Line, Rectangle
from kivy.metrics import dp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.label import Label
from kivy.uix.widget import Widget
from kivy.utils import platform

from monitor import History, monitor, permissions_for


class SimpleGraph(Widget):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.data = deque(maxlen=60)
        self.bind(pos=self.redraw, size=self.redraw)

    def redraw(self, *_):
        self.canvas.clear()
        with self.canvas:
            Color(0.08, 0.13, 0.2)
            Rectangle(pos=self.pos, size=self.size)
            if len(self.data) < 2:
                return
            low, high = min(self.data), max(self.data)
            span = max(high - low, 0.1)
            mid = (high + low) / 2
            step = self.width / (len(self.data) - 1)
            points = []
            for index, value in enumerate(self.data):
                y = self.center_y + (value - mid) / span * self.height * 0.84
                points.extend([self.x + index * step, y])
            Color(0.25, 0.88, 0.75)
            Line(points=points, width=dp(1.3))


class MainLayout(BoxLayout):
    def __init__(self, app):
        super().__init__(orientation="vertical", padding=dp(16), spacing=dp(8))
        self.add_widget(Label(text="PZEM Monitor", bold=True, font_size="23sp"))
        self.status = Label(text="Инициализация…", halign="center", valign="middle",
                            size_hint_y=1.6, font_size="15sp", color=(0.5, 0.86, 1, 1))
        self.status.bind(size=self.status.setter("text_size"))
        self.add_widget(self.status)
        self.labels = []
        for name in ("Напряжение", "Ток", "Мощность", "Энергия"):
            row = BoxLayout()
            row.add_widget(Label(text=name, font_size="16sp", color=(0.75, 0.8, 0.9, 1)))
            value = Label(text="—", font_size="18sp", bold=True)
            row.add_widget(value)
            self.labels.append(value)
            self.add_widget(row)
        self.caption = Label(text="Напряжение, В • последние 60 замеров", font_size="14sp")
        self.add_widget(self.caption)
        self.graph = SimpleGraph(size_hint_y=4)
        self.add_widget(self.graph)
        self.button = Button(text="Перезапустить BLE", font_size="16sp",
                             background_normal="", background_color=(0.06, 0.4, 0.4, 1),
                             size_hint_y=None, height=dp(50))
        self.button.bind(on_release=app.restart)
        self.add_widget(self.button)

    def display(self, values):
        v, i, p, e = values
        for label, text in zip(self.labels, (f"{v:.2f} В", f"{i:.3f} А",
                                              f"{p:.2f} Вт", f"{e:.3f} кВт·ч")):
            label.text = text
        self.graph.data.append(v)
        self.graph.redraw()
        self.caption.text = f"Напряжение, В • обновлено {datetime.now():%H:%M:%S}"


async def find_desktop_device(name):
    from bleak import BleakScanner
    return await BleakScanner.find_device_by_filter(
        lambda device, advert: name in (advert.local_name or device.name or ""),
        timeout=5,
    )


class PZEMApp(App):
    ble_task = None
    closing = False

    def build(self):
        Window.clearcolor = (0.04, 0.075, 0.13, 1)
        self.layout = MainLayout(self)
        folder = os.environ.get("ANDROID_PRIVATE") or os.getcwd()
        self.history = History(os.path.join(folder, "pzem.db"))
        try:
            self.layout.graph.data.extend(self.history.load())
            self.layout.graph.redraw()
        except sqlite3.Error:
            logging.exception("Cannot load history")
            self.set_status("Ошибка открытия базы данных")
        return self.layout

    def on_start(self):
        self.restart()

    def set_status(self, text):
        self.layout.status.text = text

    def restart(self, *_):
        self.layout.button.disabled = True
        if self.ble_task and not self.ble_task.done():
            self.set_status("Отключение…")
            self.ble_task.cancel()
        self.wait_for_stop()

    def wait_for_stop(self, *_):
        if self.closing:
            return
        if self.ble_task and not self.ble_task.done():
            Clock.schedule_once(self.wait_for_stop, 0.1)
            return
        if platform == "android":
            try:
                from android.permissions import check_permission, request_permissions
                from jnius import autoclass
                sdk = autoclass("android.os.Build$VERSION").SDK_INT
                needed = permissions_for(sdk)
                if not all(map(check_permission, needed)):
                    self.set_status("Разрешите поиск устройств Bluetooth")
                    request_permissions(needed, self.permissions_result)
                    return
            except Exception as exc:
                self.set_status(f"Ошибка разрешений: {exc}")
                self.layout.button.disabled = False
                return
        self.start_ble()

    def permissions_result(self, permissions, grants):
        granted = bool(grants) and len(permissions) == len(grants) and all(grants)
        Clock.schedule_once(lambda _: self.start_ble(granted))

    def start_ble(self, granted=True):
        if self.closing:
            return
        self.layout.button.disabled = False
        if not granted:
            self.set_status("Нет разрешения на поиск. Дайте доступ в настройках и повторите.")
            return
        self.ble_task = asyncio.create_task(self.run_ble())

    async def run_ble(self):
        # Pyjnius must create its Java proxies on the Kivy application thread.
        try:
            from bleak import BleakClient
            if platform == "android":
                from android_scan import find_device
            else:
                find_device = find_desktop_device
            await monitor(find_device, BleakClient, self.history,
                          self.layout.display, self.set_status)
        except Exception as exc:
            logging.exception("Cannot initialize BLE")
            self.set_status(f"Ошибка запуска BLE: {str(exc)[:100]}")

    async def run_monitor(self):
        try:
            await self.async_run(async_lib="asyncio")
        finally:
            self.closing = True
            if self.ble_task and not self.ble_task.done():
                self.ble_task.cancel()
                await asyncio.gather(self.ble_task, return_exceptions=True)


if __name__ == "__main__":
    asyncio.run(PZEMApp().run_monitor())
