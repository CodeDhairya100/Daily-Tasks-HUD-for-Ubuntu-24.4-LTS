"""Session D-Bus service: org.ubuntuhud.Daemon.

One generic method keeps the interface stable while features grow:
    Call(method: s, args_json: s) -> result_json: s
and one signal, TasksChanged(), emitted after every mutating call so UIs and the
GNOME Shell extension can refresh without polling.
"""
import logging

import gi
gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib  # noqa: E402

log = logging.getLogger("hud.dbus")
BUS_NAME = "org.ubuntuhud.Daemon"
OBJECT_PATH = "/org/ubuntuhud/Daemon"
IFACE = "org.ubuntuhud.Daemon"
XML = f"""<node><interface name="{IFACE}">
  <method name="Call">
    <arg type="s" name="method" direction="in"/>
    <arg type="s" name="args_json" direction="in"/>
    <arg type="s" name="result_json" direction="out"/>
  </method>
  <signal name="TasksChanged"/>
</interface></node>"""


class DBusServer:
    def __init__(self, app, on_name_lost=None):
        self.app, self.on_name_lost = app, on_name_lost
        self.connection = None
        self._owner_id = None

    def start(self):
        self._owner_id = Gio.bus_own_name(
            Gio.BusType.SESSION, BUS_NAME, Gio.BusNameOwnerFlags.DO_NOT_QUEUE,
            self._bus_acquired, None, self._name_lost)

    def stop(self):
        if self._owner_id:
            Gio.bus_unown_name(self._owner_id)

    def _bus_acquired(self, conn, _name):
        self.connection = conn
        node = Gio.DBusNodeInfo.new_for_xml(XML)
        conn.register_object(OBJECT_PATH, node.interfaces[0], self._on_call, None, None)

    def _name_lost(self, _conn, _name):
        log.error("could not own %s (another instance running?)", BUS_NAME)
        if self.on_name_lost:
            self.on_name_lost()

    def emit_changed(self):
        if self.connection:
            self.connection.emit_signal(None, OBJECT_PATH, IFACE, "TasksChanged", None)

    def _on_call(self, _conn, _sender, _path, _iface, method, params, invocation):
        if method != "Call":
            invocation.return_dbus_error("org.freedesktop.DBus.Error.UnknownMethod", method)
            return
        name, args_json = params.unpack()
        reply, mutated = self.app.dispatch(name, args_json)
        invocation.return_value(GLib.Variant("(s)", (reply,)))
        if mutated:
            self.emit_changed()
