// Ubuntu HUD — GNOME Shell extension (GNOME 46+, ESM). Thin view layer: all data and
// logic live in the separate hudd daemon, reached over the session bus.
import GLib from 'gi://GLib';
import Meta from 'gi://Meta';
import Shell from 'gi://Shell';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';

import {DaemonClient} from './client.js';
import {HudIndicator} from './indicator.js';
import {HudOverlay} from './overlay.js';
import {QuickAdd} from './quickadd.js';
import {HudWidget} from './widget.js';

const REFRESH_DEBOUNCE_MS = 60;

export default class UbuntuHudExtension extends Extension {
    enable() {
        this.state = null;      // last hud_state from the daemon
        this.meta = null;       // category labels etc. (fetched once per daemon start)
        this.online = false;
        this._seq = 0;
        this._timers = new Set();

        this._gsettings = this.getSettings();
        this.client = new DaemonClient(() => this.refresh(), up => this._onAvailability(up));
        this._indicator = new HudIndicator(this);
        Main.panel.addToStatusArea(this.uuid, this._indicator);
        // Order matters: chrome added later is drawn on top, so the widget stays above the overlay.
        this._overlay = new HudOverlay(this);
        this._widget = new HudWidget(this);
        this._quick = new QuickAdd(this);

        this._bindKeys();
        this._monitorsId = Main.layoutManager.connect('monitors-changed', () => {
            this._widget?.reposition();
            this._overlay?.reposition();
        });
        // Tick clock every 30 s and detect 12:00 AM midnight date rollover.
        this._clockId = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 30, () => {
            this._widget?.tickClock();
            const localToday = GLib.DateTime.new_now_local().format('%Y-%m-%d');
            if (this.online && this.state?.today && this.state.today !== localToday)
                this.act('rollover', {});
            return GLib.SOURCE_CONTINUE;
        });
        this.client.start();
    }

    disable() {
        for (const id of this._timers)
            GLib.source_remove(id);
        this._timers.clear();
        if (this._clockId) {
            GLib.source_remove(this._clockId);
            this._clockId = 0;
        }
        for (const name of ['toggle-widget', 'quick-add', 'toggle-overlay'])
            Main.wm.removeKeybinding(name);
        if (this._monitorsId) {
            Main.layoutManager.disconnect(this._monitorsId);
            this._monitorsId = 0;
        }
        this.client?.stop();
        this._quick?.destroy();
        this._overlay?.destroy();
        this._widget?.destroy();
        this._indicator?.destroy();
        this.client = this._quick = this._overlay = this._widget = this._indicator = null;
        this._gsettings = null;
        this.state = this.meta = null;
    }

    // ---- state ---------------------------------------------------------
    _onAvailability(up) {
        this.online = up;
        if (up)
            this.refresh();
        else
            this._render();
    }

    refresh() {
        if (this._refreshQueued || !this.client)
            return;
        this._refreshQueued = true;
        const id = GLib.timeout_add(GLib.PRIORITY_DEFAULT, REFRESH_DEBOUNCE_MS, () => {
            this._timers.delete(id);
            this._refreshQueued = false;
            this._fetch();
            return GLib.SOURCE_REMOVE;
        });
        this._timers.add(id);
    }

    async _fetch() {
        const seq = ++this._seq;
        try {
            if (!this.meta)
                this.meta = await this.client.call('meta');
            const state = await this.client.call('hud_state');
            if (seq !== this._seq || !this.client)
                return;                       // a newer refresh superseded this one
            this.state = state;
            this.online = true;
        } catch (e) {
            if (!this.client)
                return;
            console.error(`[ubuntu-hud] refresh failed: ${e.message}`);
            this.online = false;
        }
        this._render();
    }

    _render() {
        if (!this._indicator)
            return;
        this._indicator.update(this.state, this.online);
        this._widget.update(this.state, this.online);
        this._overlay.update(this.state, this.online);
    }

    // ---- actions used by the UI components --------------------------------
    async act(method, args) {
        if (!this.client)
            return;                           // extension was disabled meanwhile
        try {
            await this.client.call(method, args);
        } catch (e) {
            this.notify('Ubuntu HUD', `${method} failed: ${e.message}`);
        }
        this.refresh();
    }

    toggleTask(task) {
        return this.act(task.status === 'done' ? 'reopen_task' : 'complete_task', {id: task.id});
    }

    deleteTask(task) {
        return this.act('delete_task', {id: task.id});
    }

    async setSetting(key, value) {
        if (!this.state)
            return;
        const cur = this.state.settings[key];
        this.state.settings[key] = (cur && typeof cur === 'object' && !Array.isArray(cur) && value && typeof value === 'object')
            ? {...cur, ...value} : value;
        this._render();
        await this.act('set_setting', {key, value});
    }

    openQuickAdd() {
        this._quick?.open(null);
    }

    openEditTask(task) {
        this._quick?.open(task);
    }

    notify(title, body) {
        Main.notify(title, body);
    }

    // ---- shortcuts -----------------------------------------------------
    _bindKeys() {
        const mode = Shell.ActionMode.NORMAL | Shell.ActionMode.OVERVIEW;
        const add = (name, fn) =>
            Main.wm.addKeybinding(name, this._gsettings, Meta.KeyBindingFlags.NONE, mode, fn);
        add('quick-add', () => this.openQuickAdd());
        add('toggle-widget', () => {
            if (this.state)
                this.setSetting('widget_visible', this.state.settings.widget_visible === false);
        });
        add('toggle-overlay', () => {
            if (this.state)
                this.setSetting('overlay', {enabled: !this.state.settings.overlay.enabled});
        });
    }
}
