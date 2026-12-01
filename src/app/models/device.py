#!/usr/bin/env python3
"""Device data models."""
from typing import Optional, Dict, List
from gi.repository import GObject


class Device(GObject.Object):
    """Bluetooth device model."""

    path = GObject.property(type=str, default="")
    adapter_mac = GObject.property(type=str, default="")
    device_mac = GObject.property(type=str, default="")
    name = GObject.property(type=str, default="Unknown")
    address = GObject.property(type=str, default="")
    connected = GObject.property(type=bool, default=False)
    trusted = GObject.property(type=bool, default=False)
    paired = GObject.property(type=bool, default=False)
    rssi = GObject.property(type=int, default=0)
    battery = GObject.property(type=int, default=-1)

    def __init__(self, **kwargs):
        GObject.Object.__init__(self)
        for key, value in kwargs.items():
            if hasattr(self, key):
                if value is None:
                    if key in ('rssi', 'battery'):
                        value = 0
                    elif key in ('connected', 'trusted', 'paired'):
                        value = False
                    else:
                        value = ""
                setattr(self, key, value)

    @property
    def status_icon(self) -> str:
        """Return symbolic icon name for connection state."""
        if self.connected:
            return 'bluetooth-active-symbolic'
        if self.paired:
            return 'bluetooth-symbolic'
        return 'bluetooth-disabled-symbolic'

    @property
    def battery_text(self) -> str:
        """Return battery label text."""
        if self.battery is None or self.battery < 0:
            return '—'
        return f'{self.battery}%'

    @property
    def battery_value(self) -> float:
        """Return battery value normalized to 0.0..1.0 for Gtk.LevelBar."""
        if self.battery is None or self.battery < 0:
            return 0.0
        return max(0.0, min(1.0, self.battery / 100.0))

    @property
    def keys(self) -> Optional[Dict[str, str]]:
        return getattr(self, '_keys', None)

    @keys.setter
    def keys(self, value: Optional[Dict[str, str]]):
        self._keys = value

    @property
    def validation_errors(self) -> List[str]:
        return getattr(self, '_validation_errors', [])

    @validation_errors.setter
    def validation_errors(self, value: List[str]):
        self._validation_errors = value

    @property
    def validation_warnings(self) -> List[str]:
        return getattr(self, '_validation_warnings', [])

    @validation_warnings.setter
    def validation_warnings(self, value: List[str]):
        self._validation_warnings = value
