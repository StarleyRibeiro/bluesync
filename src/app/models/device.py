#!/usr/bin/env python3
"""Device data models."""
from dataclasses import dataclass, field
from typing import Optional, Dict, List
from gi.repository import GObject


@dataclass(eq=False)
class Device(GObject.Object):
    """Bluetooth device model."""
    path: str = ""
    adapter_mac: str = ""
    device_mac: str = ""
    name: str = "Unknown"
    address: str = ""
    connected: bool = False
    trusted: bool = False
    paired: bool = False
    rssi: Optional[int] = None
    battery: Optional[int] = None
    keys: Optional[Dict[str, str]] = None
    validation_errors: List[str] = field(default_factory=list)
    validation_warnings: List[str] = field(default_factory=list)

    def __post_init__(self):
        GObject.Object.__init__(self)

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
        if self.battery is None:
            return '—'
        return f'{self.battery}%'

    @property
    def battery_value(self) -> float:
        """Return battery value normalized to 0.0..1.0 for Gtk.LevelBar."""
        if self.battery is None:
            return 0.0
        return max(0.0, min(1.0, self.battery / 100.0))
