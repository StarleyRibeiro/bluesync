#!/usr/bin/env python3
"""BlueZ DBus integration using Gio (GTK4 / GLib main loop)."""
from typing import Callable, Dict, List, Optional
import gi
gi.require_version('Gio', '2.0')
from gi.repository import Gio, GLib

BLUEZ_NAME = 'org.bluez'
BLUEZ_PATH = '/'
ADAPTER_IFACE = 'org.bluez.Adapter1'
DEVICE_IFACE = 'org.bluez.Device1'
BATTERY_IFACE = 'org.bluez.Battery1'


class BlueZService:
    """BlueZ DBus service for device enumeration and property monitoring."""

    def __init__(self):
        self._manager: Optional[Gio.DBusObjectManagerClient] = None
        self._change_callbacks: List[Callable[[], None]] = []
        self._pending_operations = set()
        self._manager = self._connect_manager()

    def _connect_manager(self) -> Optional[Gio.DBusObjectManagerClient]:
        """Connect to BlueZ ObjectManager."""
        try:
            manager = Gio.DBusObjectManagerClient.new_for_bus_sync(
                Gio.BusType.SYSTEM,
                Gio.DBusObjectManagerClientFlags.NONE,
                BLUEZ_NAME,
                BLUEZ_PATH,
                None,
                None,
                None,
            )
            manager.connect('interface-proxy-properties-changed',
                            self._on_properties_changed)
            for signal in ('object-added', 'object-removed',
                           'interface-added', 'interface-removed',
                           'notify::name-owner'):
                manager.connect(signal, self._on_objects_changed)
            return manager
        except GLib.Error:
            # BlueZ not available; app still runs with empty device list.
            return None

    def _on_properties_changed(self, manager, object_proxy, interface_proxy,
                               changed_properties, invalidated_properties):
        iface_name = interface_proxy.get_interface_name()
        if iface_name in (DEVICE_IFACE, BATTERY_IFACE):
            for callback in list(self._change_callbacks):
                callback()

    def _on_objects_changed(self, manager, *args):
        for callback in list(self._change_callbacks):
            callback()

    def connect_changed(self, callback: Callable[[], None]) -> None:
        """Register a callback invoked when a device/battery property changes."""
        if callback not in self._change_callbacks:
            self._change_callbacks.append(callback)

    def disconnect_changed(self, callback: Callable[[], None]) -> None:
        """Remove a previously registered callback."""
        if callback in self._change_callbacks:
            self._change_callbacks.remove(callback)

    def get_adapters(self) -> List[str]:
        """Return object paths of available adapters."""
        if self._manager is None:
            return []
        paths = []
        for obj in self._manager.get_objects():
            if obj.get_interface(ADAPTER_IFACE) is not None:
                paths.append(obj.get_object_path())
        return paths

    def get_devices(self, adapter_path: Optional[str] = None) -> List[Dict]:
        """Return a list of device dicts from BlueZ."""
        if self._manager is None:
            return []

        adapters = self.get_adapters()
        if not adapters:
            return []

        if adapter_path is None:
            adapter_path = adapters[0]

        devices = []
        batteries = self._collect_batteries()

        for obj in self._manager.get_objects():
            device = obj.get_interface(DEVICE_IFACE)
            if device is None:
                continue
            props = self._interface_props(device)
            if props.get('Adapter') not in (adapter_path, None):
                continue

            obj_path = obj.get_object_path()
            address = props.get('Address', '')
            devices.append({
                'path': obj_path,
                'name': props.get('Alias') or props.get('Name') or 'Unknown',
                'address': address,
                'connected': bool(props.get('Connected', False)),
                'paired': bool(props.get('Paired', False)),
                'trusted': bool(props.get('Trusted', False)),
                'rssi': props.get('RSSI'),
                'battery': batteries.get(obj_path),
            })
        return devices

    def _interface_props(self, interface) -> Dict:
        """Read cached properties from a DBus interface proxy."""
        props = {}
        try:
            for name in interface.get_cached_property_names():
                value = interface.get_cached_property(name)
                if value is not None:
                    props[name] = value.unpack()
        except Exception:
            pass
        return props

    def _collect_batteries(self) -> Dict[str, Optional[int]]:
        if self._manager is None:
            return {}

        result: Dict[str, Optional[int]] = {}
        for obj in self._manager.get_objects():
            battery = obj.get_interface(BATTERY_IFACE)
            if battery is None:
                continue
            props = self._interface_props(battery)
            if 'Percentage' not in props:
                continue
            result[obj.get_object_path()] = int(props['Percentage'])
        return result

    def device_exists(self, adapter_mac: str, device_mac: str) -> bool:
        """Check if a device folder exists under /var/lib/bluetooth."""
        import os
        device_path = f"/var/lib/bluetooth/{adapter_mac}/{device_mac}"
        return os.path.exists(device_path)

    def connect_device(self, device_path: str,
                       callback: Callable[[Optional[str]], None],
                       _retries: int = 2) -> None:
        if self._manager is None or not self._manager.get_name_owner():
            callback('O serviço Bluetooth não está disponível.')
            return
        device = self._manager.get_interface(device_path, DEVICE_IFACE)
        if device is None:
            callback('O dispositivo não está mais disponível. Atualize a lista.')
            return
        connected = device.get_cached_property('Connected')
        if connected is not None and connected.unpack():
            callback('O dispositivo já está conectado; nenhuma reconexão foi feita.')
            return

        def done(error: Optional[str]) -> None:
            # BlueZ recusa um Connect enquanto outro esta em andamento
            # (org.bluez.Error.InProgress). Aguarda e tenta de novo.
            if error and 'InProgress' in error and _retries > 0:
                def retry():
                    self.connect_device(device_path, callback, _retries - 1)
                    return False
                GLib.timeout_add(2500, retry)
                return
            callback(error)

        self._call_device(device_path, device, 'Connect', None, done)

    def remove_device(self, device_path: str,
                      callback: Callable[[Optional[str]], None]) -> None:
        if self._manager is None or not self._manager.get_name_owner():
            callback('O serviço Bluetooth não está disponível.')
            return
        device = self._manager.get_interface(device_path, DEVICE_IFACE)
        adapter_path = device.get_cached_property('Adapter') if device else None
        adapter = self._manager.get_interface(
            adapter_path.unpack(), ADAPTER_IFACE) if adapter_path else None
        if adapter is None:
            callback('O dispositivo ou adaptador não está mais disponível.')
            return
        self._call_device(device_path, adapter, 'RemoveDevice',
                          GLib.Variant('(o)', (device_path,)), callback)

    def _call_device(self, device_path, proxy, method, parameters, callback):
        if device_path in self._pending_operations:
            callback('Já existe uma operação em andamento para este dispositivo.')
            return
        self._pending_operations.add(device_path)

        def finished(source, result, user_data=None):
            error = None
            try:
                source.call_finish(result)
            except GLib.Error as exc:
                error = exc.message
            self._pending_operations.discard(device_path)
            callback(error)

        try:
            proxy.call(method, parameters, Gio.DBusCallFlags.NONE,
                       20000, None, finished, None)
        except GLib.Error as exc:
            self._pending_operations.discard(device_path)
            callback(exc.message)
