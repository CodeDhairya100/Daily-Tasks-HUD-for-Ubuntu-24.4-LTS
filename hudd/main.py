"""Daemon entry point: python3 -m hudd.main"""
import argparse
import logging
import logging.handlers
import os
import signal
import sys
from datetime import datetime, timedelta

import gi
gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib  # noqa: E402

from . import __version__
from .app import HudApp
from .dbus_api import DBusServer

log = logging.getLogger("hud")


def setup_logging(verbose):
    state = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    logdir = os.path.join(state, "ubuntu-hud")
    os.makedirs(logdir, exist_ok=True)
    handlers = [logging.handlers.RotatingFileHandler(
        os.path.join(logdir, "hud.log"), maxBytes=512_000, backupCount=3),
        logging.StreamHandler(sys.stderr)]
    logging.basicConfig(level=logging.DEBUG if verbose else logging.INFO, handlers=handlers,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")


class Daemon:
    def __init__(self, db_path):
        self.loop = GLib.MainLoop()
        self.app = HudApp(db_path)
        self.server = DBusServer(self.app, on_name_lost=self.loop.quit)
        self._timer = None

    def seconds_until_reset(self):
        h, m = map(int, self.app.settings.get("daily_reset_time").split(":"))
        now = self.app.now()
        nxt = now.replace(hour=h, minute=m, second=0, microsecond=0)
        if nxt <= now:
            nxt += timedelta(days=1)
        return max(1, int((nxt - now).total_seconds()) + 1)

    def do_rollover(self, *_):
        info = self.app.rollover.run()
        log.info("rollover check: %s", info)
        self.server.emit_changed()
        self.schedule_rollover()
        return False  # one-shot GLib source; rescheduled above

    def schedule_rollover(self):
        """Event-driven: sleep until the next reset time instead of polling."""
        if self._timer:
            GLib.source_remove(self._timer)
        self._timer = GLib.timeout_add_seconds(self.seconds_until_reset(), self.do_rollover)

    def watch_resume(self):
        """After suspend a laptop may have slept through the reset time."""
        try:
            bus = Gio.bus_get_sync(Gio.BusType.SYSTEM)
            bus.signal_subscribe("org.freedesktop.login1", "org.freedesktop.login1.Manager",
                                 "PrepareForSleep", "/org/freedesktop/login1", None,
                                 Gio.DBusSignalFlags.NONE, self._on_sleep)
        except GLib.Error:
            log.warning("logind not reachable; resume detection disabled")

    def _on_sleep(self, _c, _s, _p, _i, _sig, params):
        if not params.unpack()[0]:  # PrepareForSleep(false) == resumed
            log.info("resumed from suspend")
            self.do_rollover()

    def run(self):
        info = self.app.startup()
        log.info("startup: %s", info)
        self.server.start()
        self.schedule_rollover()
        self.watch_resume()
        for sig in (signal.SIGINT, signal.SIGTERM):
            GLib.unix_signal_add(GLib.PRIORITY_HIGH, sig, self.loop.quit)
        self.loop.run()
        self.server.stop()
        self.app.close()
        log.info("shut down cleanly")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="hudd", description="Ubuntu HUD daemon")
    ap.add_argument("--db", help="database path (default ~/.local/share/ubuntu-hud/hud.db)")
    ap.add_argument("-v", "--verbose", action="store_true")
    ap.add_argument("--version", action="version", version=__version__)
    args = ap.parse_args(argv)
    setup_logging(args.verbose)
    Daemon(args.db).run()


if __name__ == "__main__":
    main()
