// D-Bus client for org.ubuntuhud.Daemon. Event-driven: no polling.
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';

const BUS_NAME = 'org.ubuntuhud.Daemon';
const OBJECT_PATH = '/org/ubuntuhud/Daemon';
const IFACE = 'org.ubuntuhud.Daemon';

export class DaemonClient {
    constructor(onChanged, onAvailability) {
        this._onChanged = onChanged;
        this._onAvailability = onAvailability;
        this._cancellable = null;
        this._watchId = 0;
        this._sigId = 0;
    }

    start() {
        this._cancellable = new Gio.Cancellable();
        this._sigId = Gio.DBus.session.signal_subscribe(
            BUS_NAME, IFACE, 'TasksChanged', OBJECT_PATH, null,
            Gio.DBusSignalFlags.NONE, () => this._onChanged());
        this._watchId = Gio.bus_watch_name(
            Gio.BusType.SESSION, BUS_NAME, Gio.BusNameWatcherFlags.NONE,
            () => this._onAvailability(true),
            () => this._onAvailability(false));
    }

    stop() {
        this._cancellable?.cancel();
        this._cancellable = null;
        if (this._sigId) {
            Gio.DBus.session.signal_unsubscribe(this._sigId);
            this._sigId = 0;
        }
        if (this._watchId) {
            Gio.bus_unwatch_name(this._watchId);
            this._watchId = 0;
        }
    }

    /** Resolves with the daemon's `result`, rejects with Error(message). */
    call(method, args = {}) {
        return new Promise((resolve, reject) => {
            if (!this._cancellable) {
                reject(new Error('client stopped'));
                return;
            }
            Gio.DBus.session.call(
                BUS_NAME, OBJECT_PATH, IFACE, 'Call',
                new GLib.Variant('(ss)', [method, JSON.stringify(args)]),
                new GLib.VariantType('(s)'),
                Gio.DBusCallFlags.NO_AUTO_START, 5000, this._cancellable,
                (conn, res) => {
                    try {
                        const [json] = conn.call_finish(res).deepUnpack();
                        const out = JSON.parse(json);
                        if (out.ok)
                            resolve(out.result);
                        else
                            reject(new Error(out.error));
                    } catch (e) {
                        reject(e);
                    }
                });
        });
    }
}
