#!/usr/bin/env python3
"""Main application window."""
import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Gtk, Adw, Gio, Gdk, Pango, GLib
from pathlib import Path
from typing import Dict, List
import threading
import json
import os

from .services.reg_parser import RegParser
from .services.bluez_dbus import BlueZService
from .services.validator import Validator
from .services.sync_engine import SyncEngine
from .models.device import Device
from .widgets.cleanup_dialog import CleanupDialog


class BluetoothSyncWindow(Adw.ApplicationWindow):
    """Main window for Bluetooth sync."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.set_title("BlueSync")
        self.set_default_size(628, 397)
        self.set_resizable(False)

        self.reg_parser = RegParser()
        self.bluez = BlueZService()
        self.validator = Validator()
        self.sync_engine = SyncEngine()

        self.all_devices: List[Device] = []
        self.reg_device_macs: set = set()
        self._identifying = set()
        self._closed = False

        self._state_path = Path.home() / '.config' / 'bluesync' / 'window_state.json'
        self._build_ui()
        self.bluez.connect_changed(self.on_bluez_changed)
        self.connect('close-request', self._on_close_request)
        self.connect('map', self._on_window_mapped)
        self.connect('unmap', self._on_window_unmapped)
        self.connect('notify::position', self._on_position_changed)
        self.refresh_devices()

    def _build_ui(self):
        """Build the main UI."""
        header = Adw.HeaderBar()

        import_button = Gtk.Button(label="Importar .reg")
        import_button.connect('clicked', self.on_import_clicked)
        header.pack_end(import_button)

        self.identify_button = Gtk.Button(label="Identificar")
        self.identify_button.connect('clicked', self.on_identify_clicked)
        header.pack_end(self.identify_button)

        cleanup_button = Gtk.Button(label="Limpeza")
        cleanup_button.connect('clicked', self.on_cleanup_clicked)
        header.pack_end(cleanup_button)

        main_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        main_box.append(header)

        self.toast_overlay = Adw.ToastOverlay()
        self.toast_overlay.set_child(main_box)
        self.set_content(self.toast_overlay)

        search_entry = Gtk.SearchEntry()
        search_entry.set_placeholder_text("Buscar por nome ou endereço...")
        search_entry.set_margin_start(12)
        search_entry.set_margin_end(12)
        search_entry.set_margin_top(6)
        search_entry.set_margin_bottom(6)
        search_entry.connect('search-changed', self.on_search_changed)
        self.search_entry = search_entry
        main_box.append(search_entry)

        self.store = Gio.ListStore(item_type=Device)
        self.selection = Gtk.SingleSelection(model=self.store)
        self.selection.set_autoselect(False)
        self.selection.set_can_unselect(True)
        self.selection.connect('notify::selected-item', self._update_identify_button)
        self._update_identify_button()

        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self.on_factory_setup)
        factory.connect("bind", self.on_factory_bind)
        factory.connect("unbind", self.on_factory_unbind)

        self.list_view = Gtk.ListView(model=self.selection, factory=factory)
        self.list_view.add_css_class("boxed-list")
        self.list_view.connect('activate', self._on_row_activate)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_child(self.list_view)
        scrolled.set_vexpand(True)
        self.device_stack = Gtk.Stack()
        self.device_stack.set_vexpand(True)
        self.device_stack.add_named(scrolled, 'devices')
        self.device_stack.add_named(Adw.StatusPage(
            title='Nenhum dispositivo encontrado',
            description='Confira o Bluetooth ou ajuste a busca.',
            icon_name='bluetooth-symbolic'), 'empty')
        main_box.append(self.device_stack)

    def _update_identify_button(self, *args):
        device = self.selection.get_selected_item()
        self.identify_button.set_sensitive(
            device is not None and device.path not in self._identifying)

    def _on_window_mapped(self, window):
        """Restaura a ultima posicao apos a janela ser mapeada pelo compositor."""
        def restore():
            try:
                if self._state_path.exists():
                    state = json.loads(self._state_path.read_text(encoding='utf-8'))
                    x = state.get('x')
                    y = state.get('y')
                    if x is not None and y is not None:
                        self.move(x, y)
            except Exception:
                pass
        # Aguarda o compositor se estabelecer antes de reposicionar.
        GLib.timeout_add(50, restore)

    def _on_position_changed(self, window, _pspec):
        """Salva a posicao em tempo real sempre que a janela se move."""
        self._save_window_state()

    def _on_window_unmapped(self, window):
        """Salva a posicao antes da janela ser removida da tela."""
        self._save_window_state()

    def _save_window_state(self):
        """Salva a posicao atual da janela."""
        try:
            self._state_path.parent.mkdir(parents=True, exist_ok=True)
            x, y = self.get_position()
            state = {'x': x, 'y': y}
            self._state_path.write_text(json.dumps(state), encoding='utf-8')
        except Exception:
            pass

    def _on_close_request(self, window):
        self._closed = True
        self._save_window_state()
        self.bluez.disconnect_changed(self.on_bluez_changed)
        return False

    def on_bluez_changed(self):
        """Callback from BlueZ property change (already on main thread)."""
        self.refresh_devices()

    def on_import_clicked(self, button):
        """Handle import button click."""
        dialog = Gtk.FileChooserDialog(
            title="Select .reg file",
            action=Gtk.FileChooserAction.OPEN,
        )
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dialog.add_button("Open", Gtk.ResponseType.ACCEPT)

        filter_reg = Gtk.FileFilter()
        filter_reg.add_pattern("*.reg")
        dialog.add_filter(filter_reg)

        dialog.set_default_size(628, 397)
        dialog.set_resizable(False)
        dialog.set_transient_for(self)

        self._import_dialog_state_path = Path.home() / '.config' / 'bluesync' / 'import_dialog_state.json'
        dialog.connect('map', lambda d: self._restore_dialog_state(dialog))
        dialog.connect('unmap', lambda d: self._save_dialog_state(dialog))
        dialog.connect('notify::position', lambda d, p: self._save_dialog_state(dialog))
        dialog.connect("response", self.on_import_response)
        dialog.present()

    def _restore_dialog_state(self, dialog):
        """Restaura a ultima posicao do dialog de importacao apos o mapeamento."""
        def restore():
            try:
                if self._import_dialog_state_path.exists():
                    state = json.loads(self._import_dialog_state_path.read_text(encoding='utf-8'))
                    x = state.get('x')
                    y = state.get('y')
                    if x is not None and y is not None:
                        dialog.move(x, y)
            except Exception:
                pass
        # Aguarda o compositor se estabelecer antes de reposicionar.
        GLib.timeout_add(50, restore)

    def _save_dialog_state(self, dialog):
        """Salva a posicao atual do dialog de importacao."""
        try:
            self._import_dialog_state_path.parent.mkdir(parents=True, exist_ok=True)
            x, y = dialog.get_position()
            state = {'x': x, 'y': y}
            self._import_dialog_state_path.write_text(json.dumps(state), encoding='utf-8')
        except Exception:
            pass

    def on_import_response(self, dialog, response):
        if response == Gtk.ResponseType.ACCEPT:
            file = dialog.get_file()
            if file:
                threading.Thread(
                    target=self.import_reg_file,
                    args=(file.get_path(),),
                    daemon=True,
                ).start()
        self._save_dialog_state(dialog)
        dialog.destroy()

    def import_reg_file(self, path):
        """Import, validate and sync devices from a .reg file."""
        try:
            devices = self.reg_parser.parse(Path(path))
            self.process_import(devices)
        except PermissionError as e:
            GLib.idle_add(self._show_permission_error, str(e))
        except Exception as e:
            self.show_notification("Import error", str(e))

    def process_import(self, devices: List[Dict]):
        """Validate and sync parsed devices, then report the result."""
        if not devices:
            self._show_import_summary({
                'total': 0, 'valid': 0, 'invalid': 0, 'errors': [],
            })
            return

        results = [self.validator.validate_device(d) for d in devices]

        # Remember registry device MACs for cleanup comparison.
        self.reg_device_macs = {d['device_mac'].upper() for d in devices}

        synced = 0
        for device in devices:
            if device.get('adapter_mac') and device.get('keys'):
                if self.sync_engine.sync_device(
                        device['adapter_mac'], device['device_mac'],
                        device['keys'], device.get('address_type')):
                    synced += 1

        if synced:
            self.sync_engine.cleanup_cache()
            self.sync_engine.restart_bluetooth()

        summary = self.validator.summarize(results)
        summary['synced'] = synced
        summary['devices'] = devices
        warnings = [w for r in results for w in r.warnings]
        if warnings:
            summary['warnings'] = warnings

        # Atualiza a UI na thread principal do GTK (process_import roda em
        # background para não travar a janela durante o connect bluetoothctl).
        GLib.idle_add(self._show_import_summary, summary)
        GLib.idle_add(self.refresh_devices)

    def _show_import_summary(self, summary: Dict):
        """Show a summary dialog of the import validation."""
        total = summary.get('total', 0)
        valid = summary.get('valid', 0)
        invalid = summary.get('invalid', 0)
        synced = summary.get('synced', 0)
        errors = summary.get('errors', [])
        devices = summary.get('devices', [])

        if total == 0:
            heading = "No Bluetooth devices found"
            body = (
                "The registry export contains no Bluetooth device entries.\n\n"
                "Make sure you exported the correct registry path."
            )
        else:
            heading = f"Imported {total} device(s)"
            lines = [f"Valid: {valid}   Invalid: {invalid}   Synced: {synced}"]

            if errors:
                lines.append("")
                lines.append("Issues:")
                lines.extend(f"• {e}" for e in errors)

            if devices:
                lines.append("")
                lines.append("Dispositivos:")
                for d in devices:
                    name = d.get('name') or d.get('device_mac', '')
                    mac = d.get('address') or d.get('device_mac', '')
                    atype = d.get('address_type')
                    tipo = ('aleatório/estático' if atype == 1
                            else 'público' if atype == 0
                            else 'desconhecido')
                    lines.append(f"• {name} ({mac}) — endereço {tipo}")

                has_random = any(d.get('address_type') == 1 for d in devices)
                if has_random:
                    lines.append("")
                    lines.append(
                        "Atenção: dispositivos com endereço aleatório (como o "
                        "AK820) podem rotacionar o MAC a cada pareamento. "
                        "Se a conexão falhar, confira no scan o endereço que o "
                        "dispositivo anuncia agora e use esse MAC, não o antigo."
                    )

            # Help text for missing keys
            has_key_errors = any("No security key" in e for e in errors)
            if has_key_errors:
                lines.append("")
                lines.append("Como exportar as chaves:")
                lines.append(
                    "• Abra o regedit no Windows"
                )
                lines.append(
                    "• Navegue até HKEY_LOCAL_MACHINE\\SYSTEM\\CurrentControlSet\\"
                    "Services\\BTHPORT\\Parameters"
                )
                lines.append(
                    "• Clique direito em Parameters → Exportar"
                )
                lines.append(
                    "• Esse arquivo contém LinkKey/LTK/EDIV/ERand/IRK e o "
                    "endereço (Address) necessários para o Linux"
                )

            if synced:
                lines.append("")
                lines.append("Próximo passo:")
                lines.append(
                    "• Coloque o dispositivo em modo de pareamento (piscando)"
                )
                lines.append(
                    "• Conecte pelo menu do dispositivo na lista"
                )

                lines.append("")
                lines.append("Último recurso (se a conexão falhar):")
                lines.append(
                    "1. No Linux: remova todos os dispositivos Bluetooth e reinicie"
                )
                lines.append(
                    "2. No Windows: remova os dispositivos Bluetooth e re-pareie do zero"
                )
                lines.append(
                    "3. Exporte as chaves (Parameters) do regedit"
                )
                lines.append(
                    "4. No Linux: importe o novo .reg no BlueSync e sincronize"
                )
                lines.append(
                    "5. Conecte no MAC que o scan mostrar agora, não no endereço antigo"
                )

            body = "\n".join(lines)

        dialog = Adw.MessageDialog.new(self, heading, body)
        dialog.add_response('ok', 'OK')
        dialog.set_default_response('ok')
        dialog.present()

    def on_search_changed(self, entry):
        """Handle search text change."""
        self.refresh_devices()

    def refresh_devices(self):
        """Refresh the device list from BlueZ, applying the search filter."""
        selected = self.selection.get_selected_item()
        selected_path = selected.path if selected else None
        self.all_devices = self._fetch_devices()
        query = self.search_entry.get_text().strip().casefold()
        visible = [device for device in self.all_devices
                   if not query or query in device.name.casefold()
                   or query in device.address.casefold()]
        self.store.splice(0, self.store.get_n_items(), visible)
        if selected_path:
            for position, device in enumerate(visible):
                if device.path == selected_path:
                    self.selection.set_selected(position)
                    break
            else:
                self.selection.set_selected(Gtk.INVALID_LIST_POSITION)
        self.device_stack.set_visible_child_name('devices' if visible else 'empty')
        self._update_identify_button()

    def _fetch_devices(self) -> List[Device]:
        """Fetch devices from BlueZ into Device models."""
        devices: List[Device] = []
        for info in self.bluez.get_devices():
            devices.append(Device(
                path=info.get('path', ''),
                name=info.get('name', 'Unknown'),
                address=info.get('address', ''),
                connected=info.get('connected', False),
                paired=info.get('paired', False),
                trusted=info.get('trusted', False),
                rssi=info.get('rssi'),
                battery=info.get('battery'),
            ))
        return devices

    def on_factory_setup(self, factory, list_item):
        """Create the row widget for a list item."""
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        row.set_margin_top(8)
        row.set_margin_bottom(8)
        row.set_margin_start(12)
        row.set_margin_end(12)

        icon = Gtk.Image()
        icon.set_pixel_size(32)
        icon.set_valign(Gtk.Align.CENTER)
        row.append(icon)

        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        vbox.set_hexpand(True)
        vbox.set_valign(Gtk.Align.CENTER)
        name_label = Gtk.Label()
        name_label.set_halign(Gtk.Align.START)
        name_label.set_xalign(0)
        name_label.set_ellipsize(Pango.EllipsizeMode.END)
        name_label.add_css_class("heading")
        mac_label = Gtk.Label()
        mac_label.set_halign(Gtk.Align.START)
        mac_label.set_xalign(0)
        mac_label.add_css_class("dim-label")
        vbox.append(name_label)
        vbox.append(mac_label)
        row.append(vbox)

        battery_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        battery_box.set_valign(Gtk.Align.CENTER)
        battery_level = Gtk.LevelBar()
        battery_level.set_size_request(64, -1)
        battery_level.set_tooltip_text('Bateria informada pelo dispositivo')
        battery_level.set_valign(Gtk.Align.CENTER)
        battery_label = Gtk.Label(label="—")
        battery_label.add_css_class("dim-label")
        battery_box.append(battery_level)
        battery_box.append(battery_label)
        row.append(battery_box)

        status_icon = Gtk.Image()
        status_icon.set_pixel_size(16)
        status_icon.set_valign(Gtk.Align.CENTER)
        row.append(status_icon)

        menu = Gtk.MenuButton(icon_name='view-more-symbolic')
        menu.set_tooltip_text('Ações do dispositivo')
        menu.set_valign(Gtk.Align.CENTER)
        menu.add_css_class('flat')
        popover = Gtk.Popover()
        actions = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        for label, callback in (('Identificar', self._prompt_identify),
                                ('Emparear no Linux', self._prompt_pair_linux),
                                ('Informações', self._identify_device_info),
                                ('Esquecer dispositivo', self._on_context_remove)):
            action = Gtk.Button(label=label)
            action.add_css_class('flat')
            action.connect('clicked', self._on_device_action,
                           list_item, callback, popover)
            actions.append(action)
        popover.set_child(actions)
        menu.set_popover(popover)
        row.append(menu)
        gesture = Gtk.GestureClick()
        gesture.set_button(Gdk.BUTTON_SECONDARY)
        gesture.connect('pressed', lambda *args: menu.popup())
        row.add_controller(gesture)

        list_item.set_child(row)
        list_item.widgets = (icon, name_label, mac_label,
                             battery_level, battery_label, status_icon, popover)

    def _on_device_action(self, button, list_item, callback, popover):
        popover.popdown()
        device = list_item.get_item()
        if device is not None:
            callback(device)

    def on_factory_unbind(self, factory, list_item):
        list_item.widgets[-1].popdown()

    def on_factory_bind(self, factory, list_item):
        """Bind a Device to its row widgets."""
        device = list_item.get_item()
        if not device:
            return

        (icon, name_label, mac_label, battery_level,
         battery_label, status_icon, _) = list_item.widgets

        icon.set_from_icon_name(device.status_icon)
        name_label.set_text(device.name)
        mac_label.set_text(device.address)
        battery_level.set_value(device.battery_value)
        battery_label.set_text(device.battery_text)
        battery_level.set_visible(device.battery is not None)
        battery_label.set_tooltip_text(
            'Bateria não informada' if device.battery is None else device.battery_text)
        status_icon.set_from_icon_name(
            'object-select-symbolic' if device.connected else 'network-offline-symbolic')
        status_icon.set_tooltip_text('Conectado' if device.connected else 'Desconectado')

    def on_cleanup_clicked(self, button):
        """Handle cleanup button click."""
        orphaned = self._gather_orphaned_devices()
        dialog = CleanupDialog(orphaned, self._on_orphaned_delete)
        dialog.set_transient_for(self)
        dialog.present()

    def _gather_orphaned_devices(self) -> List[Dict]:
        """Find device folders that are neither synced nor active."""
        active_macs = {d['address'].upper()
                       for d in self.bluez.get_devices()}
        return self.sync_engine.find_orphaned_devices(
            reg_device_macs=self.reg_device_macs,
            active_device_macs=active_macs,
        )

    def _on_orphaned_delete(self, selected: List[Dict]):
        """Delete selected orphaned device folders."""
        count = 0
        for info in selected:
            if self.sync_engine.delete_device_folder(
                    info['adapter_mac'], info['device_mac'], backup=True):
                count += 1

        if count:
            self.sync_engine.cleanup_cache()
            self.sync_engine.restart_bluetooth()
            self.refresh_devices()
            self.show_notification(
                "Cleanup", f"Removed {count} device folder(s)")
        else:
            self.show_notification("Cleanup", "Nothing was removed")

    def show_notification(self, title, message):
        toast = Adw.Toast(title=f'{title}: {message}', use_markup=False)
        toast.set_timeout(6)
        self.toast_overlay.add_toast(toast)
        return toast

    def _show_permission_error(self, error: str):
        """Exibe erro de permissao ao gravar em /var/lib/bluetooth/."""
        dialog = Adw.MessageDialog.new(
            self, 'Erro de permissao',
            'Nao foi possivel gravar as chaves no BlueZ.\n\n'
            'Execute o BlueSync como administrador (sudo):\n'
            '  sudo python3 src/main.py\n\n'
            f'Detalhe: {error}')
        dialog.add_response('ok', 'OK')
        dialog.set_default_response('ok')
        dialog.set_close_response('ok')
        dialog.present()

    def _prompt_pair_linux(self, device: Device):
        """Prompt to pair a device directly on Linux (create a fresh bond)."""
        dialog = Adw.MessageDialog.new(
            self, f'Emparear {device.name}',
            f'Endereço: {device.address}\n\n'
            'Isso cria um novo bond do lado do Linux. Coloque o dispositivo '
            'em modo de emparelhamento (piscando) antes de confirmar.')
        dialog.add_response('cancel', 'Cancelar')
        dialog.add_response('pair', 'Emparear')
        dialog.set_close_response('cancel')
        dialog.set_default_response('pair')

        def on_response(d, response):
            d.destroy()
            if response == 'pair':
                self._pair_device_linux(device)

        dialog.connect('response', on_response)
        dialog.present()

    def _pair_device_linux(self, device: Device):
        if device.path in self._identifying:
            self.show_notification('Emparear', 'Uma operação já está em andamento.')
            return
        self._identifying.add(device.path)
        self._update_identify_button()
        progress = self.show_notification('Emparelhando', device.name)
        progress.set_timeout(0)

        mac = device.address

        def run():
            ok, error = self.sync_engine.pair_device(mac, mac)
            GLib.idle_add(self._pair_finished, device, progress, ok, error)

        threading.Thread(target=run, daemon=True).start()

    def _pair_finished(self, device: Device, progress, ok: bool, error: str):
        self._identifying.discard(device.path)
        if self._closed:
            return
        progress.dismiss()
        self.refresh_devices()
        if error:
            self._show_operation_error('Não foi possível emparelhar', error)
        else:
            self.show_notification(
                'Emparelhado',
                f'{device.name}. Agora exporte as chaves do Windows e importe no BlueSync.')

    def on_identify_clicked(self, button):
        device = self.selection.get_selected_item()
        if device is None:
            self.show_notification('Identificar', 'Selecione um dispositivo primeiro.')
            return
        self._prompt_identify(device)

    def _prompt_identify(self, device: Device):
        dialog = Adw.MessageDialog.new(
            self, f'Identificar {device.name}',
            f'Endereço: {device.address}\n\n'
            'O Bluetooth não oferece um comando universal para piscar LED ou tocar som. '
            'Ao conectar, alguns dispositivos emitem seu próprio aviso. '
            'Isso não garante identificação física e não desconecta dispositivos ativos.')
        dialog.add_response('cancel', 'Cancelar')
        dialog.add_response('info', 'Informações')
        dialog.add_response('connect', 'Tentar conectar')
        dialog.set_response_enabled('connect',
                                    not device.connected and device.path not in self._identifying)
        dialog.set_close_response('cancel')
        dialog.set_default_response('info')

        def on_response(d, response):
            d.destroy()
            if response == 'connect':
                self._identify_device_reconnect(device)
            elif response == 'info':
                self._identify_device_info(device)

        dialog.connect('response', on_response)
        dialog.present()

    def _identify_device_reconnect(self, device: Device):
        if device.path in self._identifying:
            self.show_notification('Identificar', 'Uma tentativa já está em andamento.')
            return
        self._identifying.add(device.path)
        self._update_identify_button()
        progress = self.show_notification('Conectando', device.name)
        progress.set_timeout(0)

        def finished(error):
            self._identifying.discard(device.path)
            if self._closed:
                return
            progress.dismiss()
            self.refresh_devices()
            if error:
                self._show_operation_error('Não foi possível conectar', error)
            else:
                self.show_notification(
                    'Conectado', f'{device.name}. Confira o aviso no próprio dispositivo; '
                    'a conexão não confirma sua identificação física.')

        self.bluez.connect_device(device.path, finished)

    def _show_operation_error(self, heading, message):
        dialog = Adw.MessageDialog.new(self, heading, message)
        dialog.add_response('ok', 'OK')
        dialog.set_default_response('ok')
        dialog.set_close_response('ok')
        dialog.present()

    def _identify_device_info(self, device: Device):
        info_lines = [
            f'Nome: {device.name}',
            f'Endereço: {device.address}',
            f'Conectado: {"Sim" if device.connected else "Não"}',
            f'Pareado: {"Sim" if device.paired else "Não"}',
            f'Bateria: {device.battery_text if device.battery is not None else "Não informada"}',
        ]
        self._show_operation_error('Informações do dispositivo', '\n'.join(info_lines))

    def _on_row_activate(self, list_view, position):
        device = self.store.get_item(position)
        if device is not None:
            self._identify_device_info(device)

    def _on_context_remove(self, device: Device):
        dialog = Adw.MessageDialog.new(
            self, 'Esquecer dispositivo?',
            f'{device.name}\n{device.address}\n\n'
            'O pareamento e suas chaves serão removidos do Linux. '
            'Pode ser necessário parear novamente ou importar as chaves do Windows.')
        dialog.add_response('cancel', 'Cancelar')
        dialog.add_response('remove', 'Esquecer')
        dialog.set_response_appearance('remove', Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response('cancel')
        dialog.set_close_response('cancel')

        def on_response(d, response):
            d.destroy()
            if response == 'remove':
                self._remove_device(device)

        dialog.connect('response', on_response)
        dialog.present()

    def _remove_device(self, device: Device):
        def finished(error):
            if self._closed:
                return
            self.refresh_devices()
            if error:
                self._show_operation_error('Não foi possível remover', error)
            else:
                self.show_notification('Removido', device.name)

        self.bluez.remove_device(device.path, finished)
