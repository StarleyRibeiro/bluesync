#!/usr/bin/env python3
"""BlueSync - Bluetooth dual-boot sync application."""
import os
import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, Gio, Gtk
from app.window import BluetoothSyncWindow


class BlueSyncApp(Adw.Application):
    """Main application."""

    def __init__(self):
        super().__init__(
            application_id='com.starley.bluesync',
            flags=Gio.ApplicationFlags.DEFAULT_FLAGS
        )
        Gtk.Window.set_default_icon_name('bluesync')

    def do_activate(self):
        """Activate application."""
        win = self.props.active_window
        if not win:
            win = BluetoothSyncWindow(application=self)
        self._register_source_icons(win)
        win.present()

    def _register_source_icons(self, win):
        """Make bundled icons available when running from the source tree."""
        icons_dir = os.path.join(os.path.dirname(__file__), 'app', 'icons')
        if os.path.isdir(icons_dir):
            theme = Gtk.IconTheme.get_for_display(win.get_display())
            theme.add_search_path(icons_dir)


def main():
    """Main entry point."""
    app = BlueSyncApp()
    app.run(None)


if __name__ == '__main__':
    main()
