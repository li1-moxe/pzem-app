"""Foreground BLE scan using the permissions already granted by the activity."""
import asyncio

from bleak.backends.p4android import defs
from jnius import PythonJavaClass, java_method


class ScanCallback(PythonJavaClass):
    __javacontext__ = "app"
    __javainterfaces__ = ["com.github.hbldh.bleak.PythonScanCallback$Interface"]

    def __init__(self, name):
        self.name = name
        self.loop = asyncio.get_running_loop()
        self.result = self.loop.create_future()

    def finish(self, address=None, error=None):
        if self.result.done():
            return
        if error is not None:
            self.result.set_exception(RuntimeError(f"Ошибка сканирования ({error})"))
        else:
            self.result.set_result(address)

    @java_method("(I)V")
    def onScanFailed(self, code):
        self.loop.call_soon_threadsafe(self.finish, None, code)

    @java_method("(Landroid/bluetooth/le/ScanResult;)V")
    def onScanResult(self, result):
        record = result.getScanRecord()
        device = result.getDevice()
        if self.name in ((record and record.getDeviceName()) or device.getName() or ""):
            self.loop.call_soon_threadsafe(self.finish, device.getAddress())


async def find_device(name):
    # Bleak 3.1's Android scanner requests background location and uses setPhy
    # (API 26). Android's single-callback overload works from API 21.
    adapter = defs.BluetoothAdapter.getDefaultAdapter()
    if not adapter or not adapter.isEnabled():
        raise RuntimeError("Включите Bluetooth")
    scanner = adapter.getBluetoothLeScanner()
    callback = ScanCallback(name)
    bridge = defs.PythonScanCallback(callback)
    scanner.startScan(bridge)
    try:
        return await asyncio.wait_for(callback.result, timeout=5)
    except asyncio.TimeoutError:
        return None
    finally:
        scanner.stopScan(bridge)
