#!/usr/bin/env python3
"""Cleanup dialog for orphaned device folders."""
import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Gtk, Adw
from typing import Callable, Dict, List


class CleanupDialog(Adw.Window):
    """Modal dialog listing orphaned device folders for deletion."""

    def __init__(
        self,
        orphaned: List[Dict],
        on_delete: Callable[[List[Dict]], None],
    ):
        super().__init__(modal=True, resizable=False, title="Cleanup devices")
        self.set_default_size(520, 440)
        self._on_delete = on_delete
        self._orphaned_list = orphaned
        self._checkboxes: Dict[str, Gtk.CheckButton] = {}

        toolbar = Adw.ToolbarView()
        self.set_content(toolbar)

        header = Adw.HeaderBar()
        toolbar.add_top_bar(header)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        content.set_margin_top(12)
        content.set_margin_bottom(12)
        content.set_margin_start(12)
        content.set_margin_end(12)
        toolbar.set_content(content)

        title = Gtk.Label(
            label="Select device folders to remove",
            halign=Gtk.Align.START,
        )
        title.add_css_class("heading")
        content.append(title)

        if not orphaned:
            empty = Gtk.Label(
                label="No orphaned devices found.",
                halign=Gtk.Align.START,
            )
            empty.add_css_class("dim-label")
            content.append(empty)
            close_btn = Gtk.Button(label="Close")
            close_btn.add_css_class("suggested-action")
            close_btn.connect("clicked", lambda b: self.close())
            content.append(close_btn)
            return

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_vexpand(True)
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

        list_box = Gtk.ListBox()
        list_box.set_selection_mode(Gtk.SelectionMode.NONE)
        list_box.add_css_class("boxed-list")

        for info in orphaned:
            row = Gtk.ListBoxRow()
            row.set_activatable(False)

            check = Gtk.CheckButton()
            display = info['name'] or 'Unknown'
            check.set_label(f"{display}\n{info['device_mac']}")
            check.set_margin_top(8)
            check.set_margin_bottom(8)
            check.set_margin_start(12)
            check.set_margin_end(12)
            row.set_child(check)

            list_box.append(row)
            self._checkboxes[info['device_mac']] = check

        scrolled.set_child(list_box)
        content.append(scrolled)

        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        actions.set_halign(Gtk.Align.END)

        cancel_btn = Gtk.Button(label="Cancel")
        cancel_btn.connect("clicked", lambda b: self.close())
        actions.append(cancel_btn)

        delete_btn = Gtk.Button(label="Delete selected")
        delete_btn.add_css_class("destructive-action")
        delete_btn.connect("clicked", self._on_delete_clicked)
        actions.append(delete_btn)

        content.append(actions)

    def _on_delete_clicked(self, button):
        selected = [
            info for info in self._orphaned_list
            if self._checkboxes.get(info['device_mac'])
            and self._checkboxes[info['device_mac']].get_active()
        ]
        self.close()
        if selected:
            self._on_delete(selected)
