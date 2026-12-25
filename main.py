import asyncio
import logging
import os
import sqlite3
from collections import deque
from datetime import datetime

from kivy.app import App
from kivy.clock import Clock
from kivy.core.text import Label as Text
from kivy.core.window import Window
from kivy.graphics import Color, Ellipse, Line, Rectangle, RoundedRectangle
from kivy.metrics import dp, sp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.label import Label
from kivy.uix.popup import Popup
from kivy.uix.scrollview import ScrollView
from kivy.uix.widget import Widget
from kivy.utils import get_color_from_hex as rgb, platform

from monitor import History, monitor, permissions_for

BG = rgb("#0c131e")
PANEL = rgb("#152131")
MUTED = rgb("#acbdd2")
WHITE = rgb("#edf4ff")
TEAL = rgb("#45dcc5")
BLUE = rgb("#78b5ff")
ORANGE = rgb("#ffab78")


def label(text="", size=15, color=WHITE, align="left", **kwargs):
    widget = Label(text=text, font_size=sp(size), color=color,
                   halign=align, valign="middle", **kwargs)
    widget.bind(size=widget.setter("text_size"))
    return widget


def button(text, background, **kwargs):
    return Button(text=text, font_size=sp(14), bold=True, background_normal="",
                  background_disabled_normal="", background_color=background,
                  disabled_color=MUTED, **kwargs)


class TimeGraph(Widget):
    def __init__(self, field, title, tint, **kwargs):
        super().__init__(**kwargs)
        self.field, self.title, self.tint = field, title, tint
        self.rows = []
        self.bind(pos=self.redraw, size=self.redraw)

    def set_rows(self, rows):
        self.rows = rows
        self.redraw()

    def text(self, value, x, y, size=11, color=MUTED, anchor=0.5, bold=False):
        text = Text(text=value, font_size=sp(size), bold=bold)
        text.refresh()
        tex = text.texture
        Color(*color)
        Rectangle(texture=tex, pos=(round(x - anchor * tex.width), round(y - tex.height/2)),
                  size=tex.size)

    def redraw(self, *_):
        self.canvas.clear()
        if self.width < dp(180) or self.height < dp(90):
            return
        left, right = self.x + dp(52), self.right - dp(28)
        bottom, top = self.y + dp(28), self.top - dp(39)
        end = self.rows[-1].timestamp if self.rows else datetime.now().timestamp()
        start = end - 360
        points = [(row.timestamp, getattr(row, self.field)) for row in self.rows
                  if start <= row.timestamp <= end]
        values = [v for _, v in points if v is not None]
        minimum_span = 0.02 if self.field == "current" else 1.0
        if values:
            low, high = min(values), max(values)
            span = max(high - low, minimum_span) * 1.25
            low = max(0, (high + low - span) / 2)
        else:
            low, span = (0, 1) if self.field == "current" else (0, 250)
        height, width = top - bottom, right - left
        digits = 3 if span < 0.2 else 2 if span < 2 else 1
        with self.canvas:
            Color(*PANEL)
            RoundedRectangle(pos=self.pos, size=self.size, radius=[dp(14)])
            self.text(self.title, self.x + dp(14), self.top - dp(17),
                      15, self.tint, anchor=0, bold=True)
            self.text("Время · 6 мин", self.right - dp(14), self.top - dp(17), anchor=1)
            for k in range(3):
                y = bottom + height * k / 2
                Color(*rgb("#34465c"))
                Line(points=[left, y, right, y], width=dp(0.55))
                self.text(f"{low + span*k/2:.{digits}f}", left - dp(7), y, anchor=1)
            for k in range(4):
                x = left + width * k / 3
                Color(*rgb("#34465c"))
                Line(points=[x, bottom, x, top], width=dp(0.55))
                tick = datetime.fromtimestamp(start + 120*k).strftime("%H:%M:%S")
                self.text(tick, x, self.y + dp(14), anchor=0.5)
            if not values:
                self.text("Нет измерений", (left+right)/2, (top+bottom)/2, 13, WHITE)
                return
            previous = None
            Color(*self.tint)
            for stamp, value in points:
                if value is None:
                    previous = None
                    continue
                x = left + width * (stamp - start) / 360
                y = bottom + height * (value - low) / span
                if previous and 0 <= stamp - previous[0] <= 15:
                    Line(points=[previous[1], previous[2], x, y], width=dp(1.2))
                Ellipse(pos=(x-dp(1.7), y-dp(1.7)), size=(dp(3.4), dp(3.4)))
                previous = stamp, x, y
            if previous:
                Ellipse(pos=(previous[1]-dp(3), previous[2]-dp(3)), size=(dp(6), dp(6)))


class MainLayout(BoxLayout):
    fields = (("Ток", "current", 3, "А"), ("Напряжение", "voltage", 2, "В"),
              ("Мощность", "power", 1, "Вт"), ("Температура", "temperature", 1, "°C"),
              ("Энергопотребление", "energy", 3, "кВт·ч"))

    def __init__(self, app):
        super().__init__(orientation="vertical", padding=dp(14), spacing=dp(7),
                         size_hint_y=None)
        self.rows = deque(maxlen=60)
        self.relay = None
        self.dialog = None
        top = BoxLayout(size_hint_y=None, height=dp(40))
        top.add_widget(label("PZEM Monitor", 21, bold=True))
        self.button = button("Рестарт BLE", rgb("#24364c"), size_hint_x=None, width=dp(110))
        self.button.bind(on_release=app.restart)
        top.add_widget(self.button)
        self.add_widget(top)
        self.status = label("Инициализация…", 13, TEAL, size_hint_y=None, height=dp(34))
        self.add_widget(self.status)
        self.caption = label("Последние данные", 13, MUTED, size_hint_y=None, height=dp(20))
        self.add_widget(self.caption)
        self.labels = {}
        for name, field, _, _ in self.fields:
            row = BoxLayout(size_hint_y=None, height=dp(23))
            row.add_widget(label(name, 15, MUTED, size_hint_x=0.56))
            self.labels[field] = label("—", 16, align="right", size_hint_x=0.44, bold=True)
            row.add_widget(self.labels[field])
            self.add_widget(row)
        self.charts = [TimeGraph("current", "Ток, А", TEAL),
                       TimeGraph("voltage", "Напряжение, В", BLUE)]
        for chart in self.charts:
            self.add_widget(chart)
        self.relay_status = label("Нет связи с реле", 13, MUTED, "center",
                                  size_hint_y=None, height=dp(22))
        self.add_widget(self.relay_status)
        controls = BoxLayout(size_hint_y=None, height=dp(50), spacing=dp(10))
        self.open_button = button("Разомкнуть", ORANGE, color=BG)
        self.close_button = button("Замкнуть", TEAL, color=BG)
        self.open_button.bind(on_release=lambda *_: self.confirm(False))
        self.close_button.bind(on_release=lambda *_: self.confirm(True))
        controls.add_widget(self.open_button)
        controls.add_widget(self.close_button)
        self.add_widget(controls)
        self.relay_update(None, "Нет связи с реле")

    def relay_update(self, relay, message):
        self.relay = relay
        self.relay_status.text = message
        disabled = relay is None or relay.busy
        self.open_button.disabled = disabled or relay.state is False
        self.close_button.disabled = disabled or relay.state is not False
        self.open_button.background_color = PANEL if self.open_button.disabled else ORANGE
        self.close_button.background_color = PANEL if self.close_button.disabled else TEAL
        if self.dialog and (not relay or relay.state != self.dialog_state):
            self.dialog.dismiss()

    def confirm(self, energized):
        relay = self.relay
        if not relay or not relay.active or relay.busy or self.dialog:
            return
        self.dialog_state = relay.state
        action = "Замкнуть" if energized else "Разомкнуть"
        prompt = ("На нагрузку может поступить питание. Убедитесь, что включение безопасно."
                  if energized else "ESP32 выключит реле. Нагрузка на контактах COM–NO отключится.")
        body = BoxLayout(orientation="vertical", spacing=dp(12))
        body.add_widget(label(prompt, 15, WHITE, "center"))
        actions = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(10))
        cancel = button("Отмена", rgb("#31445c"))
        confirm = button(action, ORANGE, color=BG)
        actions.add_widget(cancel)
        actions.add_widget(confirm)
        body.add_widget(actions)
        popup = Popup(title=action + " цепь?", content=body, size_hint=(0.94, None),
                      height=dp(260), separator_color=ORANGE, background_color=PANEL)
        self.dialog = popup

        def send(*_):
            popup.dismiss()
            if self.relay is relay and relay.state == self.dialog_state:
                relay.request(energized)

        popup.bind(on_dismiss=lambda *_: setattr(self, "dialog", None))
        cancel.bind(on_release=popup.dismiss)
        confirm.bind(on_release=send)
        popup.open()

    def restore(self, rows):
        self.rows.extend(rows)
        if self.rows:
            self.refresh()

    def display(self, row):
        self.rows.append(row)
        self.refresh()

    def refresh(self):
        row = self.rows[-1]
        for _, field, digits, unit in self.fields:
            value = getattr(row, field)
            self.labels[field].text = "—" if value is None else f"{value:.{digits}f} {unit}"
        stamp = datetime.fromtimestamp(row.timestamp)
        self.caption.text = f"Последний замер   {stamp:%d.%m  %H:%M:%S}"
        for chart in self.charts:
            chart.set_rows(self.rows)


async def find_desktop_device(name):
    from bleak import BleakScanner
    return await BleakScanner.find_device_by_filter(
        lambda device, advert: name == (advert.local_name or device.name or ""),
        timeout=5,
    )


class PZEMApp(App):
    ble_task = None
    closing = False

    def build(self):
        Window.clearcolor = BG
        self.layout = MainLayout(self)
        folder = os.environ.get("ANDROID_PRIVATE") or os.getcwd()
        self.history = History(os.path.join(folder, "pzem.db"))
        try:
            self.layout.restore(self.history.load())
        except sqlite3.Error:
            logging.exception("Cannot load history")
            self.set_status("Ошибка открытия базы данных")
        scroll = ScrollView(do_scroll_x=False)
        scroll.add_widget(self.layout)
        scroll.bind(height=lambda _, h: setattr(self.layout, "height", max(h, dp(650))))
        self.layout.height = max(Window.height, dp(650))
        return scroll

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
                          self.layout.display, self.set_status, self.layout.relay_update)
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
