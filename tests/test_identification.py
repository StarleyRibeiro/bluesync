import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

import gi

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, Gio, GLib, Gtk

from app.models.device import Device
from app.services.bluez_dbus import (
    ADAPTER_IFACE, BATTERY_IFACE, DEVICE_IFACE, BlueZService,
)
from app.window import BluetoothSyncWindow

PATH = '/org/bluez/hci0/dev_AA_BB_CC_DD_EE_FF'


class BlueZServiceTests(unittest.TestCase):
    def setUp(self):
        with patch.object(BlueZService, '_connect_manager', return_value=None):
            self.service = BlueZService()
        self.manager = Mock()
        self.service._manager = self.manager
        self.proxy = Mock()
        self.proxy.get_cached_property.return_value = GLib.Variant('b', False)
        self.manager.get_interface.return_value = self.proxy
        self.callback = Mock()

    def finish(self, error=None):
        self.proxy.call_finish.side_effect = error
        self.proxy.call.call_args.args[5](self.proxy, object(), None)

    def test_connect_reports_success_only_after_reply(self):
        self.service.connect_device(PATH, self.callback)
        self.callback.assert_not_called()
        args = self.proxy.call.call_args.args
        self.assertEqual(args[:5], ('Connect', None, Gio.DBusCallFlags.NONE, 20000, None))
        self.finish()
        self.callback.assert_called_once_with(None)
        self.assertFalse(self.service._pending_operations)

    def test_connect_reports_bluez_error_and_allows_retry(self):
        self.service.connect_device(PATH, self.callback)
        self.finish(GLib.Error('org.bluez.Error.Failed: unavailable'))
        self.assertIn('unavailable', self.callback.call_args.args[0])
        self.assertFalse(self.service._pending_operations)
        self.service.connect_device(PATH, self.callback)
        self.assertEqual(self.proxy.call.call_count, 2)

    def test_duplicate_requests_are_rejected(self):
        self.service.connect_device(PATH, self.callback)
        second = Mock()
        self.service.connect_device(PATH, second)
        self.assertIn('andamento', second.call_args.args[0])
        self.assertEqual(self.proxy.call.call_count, 1)
        self.finish()

    def test_already_connected_is_not_disconnected(self):
        self.proxy.get_cached_property.return_value = GLib.Variant('b', True)
        self.service.connect_device(PATH, self.callback)
        self.proxy.call.assert_not_called()
        self.assertIn('já está conectado', self.callback.call_args.args[0])

    def test_missing_service_or_device(self):
        for manager in (None, self.manager):
            with self.subTest(manager=manager):
                self.service._manager = manager
                self.manager.get_interface.return_value = None
                self.service.connect_device(PATH, self.callback)
                self.assertIsInstance(self.callback.call_args.args[0], str)
                self.proxy.call.assert_not_called()

    def test_no_bluez_owner(self):
        self.manager.get_name_owner.return_value = None
        self.service.connect_device(PATH, self.callback)
        self.assertIn('não está disponível', self.callback.call_args.args[0])
        self.proxy.call.assert_not_called()

    def test_synchronous_dbus_error_clears_pending(self):
        self.proxy.call.side_effect = GLib.Error('Disconnected')
        self.service.connect_device(PATH, self.callback)
        self.callback.assert_called_once_with('Disconnected')
        self.assertFalse(self.service._pending_operations)

    def test_remove_uses_correct_adapter_and_object_path(self):
        adapter = Mock()
        self.proxy.get_cached_property.return_value = GLib.Variant('o', '/org/bluez/hci1')
        self.manager.get_interface.side_effect = [self.proxy, adapter]
        self.service.remove_device(PATH, self.callback)
        self.assertEqual(self.manager.get_interface.call_args.args,
                         ('/org/bluez/hci1', ADAPTER_IFACE))
        args = adapter.call.call_args.args
        self.assertEqual(args[0], 'RemoveDevice')
        self.assertEqual(args[1].unpack(), (PATH,))
        self.callback.assert_not_called()
        args[5](adapter, object(), None)
        self.callback.assert_called_once_with(None)

    def test_battery_is_on_device_object(self):
        device = Mock()
        battery = Mock()
        battery.get_cached_property_names.return_value = ['Percentage']
        battery.get_cached_property.return_value = GLib.Variant('y', 0)
        device.get_interface.side_effect = lambda name: battery if name == BATTERY_IFACE else None
        device.get_object_path.return_value = PATH
        self.manager.get_objects.return_value = [device]
        self.assertEqual(self.service._collect_batteries(), {PATH: 0})

    def test_object_changes_notify_subscribers(self):
        self.service.connect_changed(self.callback)
        self.service._on_objects_changed(self.manager)
        self.callback.assert_called_once_with()
        self.service.disconnect_changed(self.callback)
        self.service._on_objects_changed(self.manager)
        self.callback.assert_called_once()


class IdentificationWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Adw.init()

    def setUp(self):
        self.bluez = Mock()
        self.records = [
            dict(path=PATH, name='<Mouse & Teste>', address='AA:BB:CC:DD:EE:FF',
                 connected=False, paired=True, battery=0),
            dict(path=PATH + '01', name='Teclado', address='11:22:33:44:55:66',
                 connected=True, paired=True, battery=None),
        ]
        self.bluez.get_devices.side_effect = lambda: self.records
        with patch('app.window.BlueZService', return_value=self.bluez):
            self.window = BluetoothSyncWindow()
        self.window.present()
        self.pump()

    def tearDown(self):
        for window in list(Gtk.Window.get_toplevels()):
            if window != self.window:
                window.destroy()
        self.window.close()
        self.pump()

    def pump(self):
        context = GLib.MainContext.default()
        while context.pending():
            context.iteration(False)

    def dialog(self):
        return next(w for w in Gtk.Window.get_toplevels()
                    if isinstance(w, Adw.MessageDialog))

    def test_model_is_gobject_and_zero_battery_is_visible(self):
        device = self.window.store.get_item(0)
        self.assertIsInstance(device, Device)
        self.assertEqual(device.battery_text, '0%')
        self.window._identify_device_info(device)
        self.assertIn('Bateria: 0%', self.dialog().get_body())

    def test_first_row_can_be_selected_and_details_open(self):
        self.assertFalse(self.window.identify_button.get_sensitive())
        self.window.selection.set_selected(0)
        self.assertTrue(self.window.identify_button.get_sensitive())
        self.window.identify_button.emit('clicked')
        self.assertIn(self.records[0]['address'], self.dialog().get_body())
        self.assertFalse(self.dialog().get_body_use_markup())
        self.dialog().response('info')
        self.pump()
        self.assertEqual(self.dialog().get_heading(), 'Informações do dispositivo')
        self.bluez.connect_device.assert_not_called()

    def test_no_selection_and_cancel_make_no_connection(self):
        self.window.on_identify_clicked(None)
        self.window.selection.set_selected(0)
        self.window.on_identify_clicked(None)
        self.dialog().response('cancel')
        self.pump()
        self.bluez.connect_device.assert_not_called()

    def test_connected_device_cannot_be_reconnected(self):
        self.window.selection.set_selected(1)
        self.window.on_identify_clicked(None)
        self.assertFalse(self.dialog().get_response_enabled('connect'))
        self.bluez.connect_device.assert_not_called()

    def test_connection_pending_success_and_refresh_selection(self):
        self.window.selection.set_selected(0)
        self.window.on_identify_clicked(None)
        self.dialog().response('connect')
        self.pump()
        self.bluez.connect_device.assert_called_once()
        self.assertFalse(self.window.identify_button.get_sensitive())
        self.window._identify_device_reconnect(self.window.store.get_item(0))
        self.assertEqual(self.bluez.connect_device.call_count, 1)
        self.bluez.connect_device.call_args.args[1](None)
        self.assertTrue(self.window.identify_button.get_sensitive())
        self.assertEqual(self.window.selection.get_selected_item().path, PATH)

    def test_connection_failure_is_visible(self):
        self.window._identify_device_reconnect(self.window.store.get_item(0))
        self.bluez.connect_device.call_args.args[1]('org.bluez.Error.NotReady')
        self.assertIn('NotReady', self.dialog().get_body())
        self.assertFalse(self.window._identifying)

    def test_search_and_selection_survive_updates(self):
        self.window.selection.set_selected(0)
        self.window.refresh_devices()
        self.assertEqual(self.window.selection.get_selected_item().path, PATH)
        self.window.search_entry.set_text('11:22')
        self.window.on_search_changed(None)
        self.assertEqual(self.window.store.get_n_items(), 1)
        self.assertIsNone(self.window.selection.get_selected_item())
        self.window.search_entry.set_text('absent')
        self.window.on_search_changed(None)
        self.assertEqual(self.window.device_stack.get_visible_child_name(), 'empty')

    def test_remove_requires_confirmation_and_uses_device_path(self):
        self.window._on_context_remove(self.window.store.get_item(0))
        self.bluez.remove_device.assert_not_called()
        self.assertEqual(self.dialog().get_default_response(), 'cancel')
        self.dialog().response('remove')
        self.pump()
        self.assertEqual(self.bluez.remove_device.call_args.args[0], PATH)

    def test_menu_uses_current_item_after_refresh(self):
        def walk(widget):
            yield widget
            child = widget.get_first_child()
            while child is not None:
                yield from walk(child)
                child = child.get_next_sibling()

        self.records.reverse()
        self.window.refresh_devices()
        self.pump()
        menu = next(w for w in walk(self.window.list_view)
                    if isinstance(w, Gtk.MenuButton))
        info = next(w for w in walk(menu.get_popover())
                    if isinstance(w, Gtk.Button) and w.get_label() == 'Informações')
        info.emit('clicked')
        self.assertIn('Teclado', self.dialog().get_body())
        self.bluez.connect_device.assert_not_called()

    def test_close_while_connecting_detaches_listener(self):
        self.window._identify_device_reconnect(self.window.store.get_item(0))
        callback = self.bluez.connect_device.call_args.args[1]
        self.window.close()
        callback('unavailable')
        self.bluez.disconnect_changed.assert_called_once()
        self.assertFalse(self.window._identifying)


if __name__ == '__main__':
    unittest.main()
