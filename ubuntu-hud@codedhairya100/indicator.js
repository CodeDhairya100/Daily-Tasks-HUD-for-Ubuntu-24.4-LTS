// Top-bar indicator: progress at a glance + menu for quick actions and carry-forward review.
import Clutter from 'gi://Clutter';
import GObject from 'gi://GObject';
import St from 'gi://St';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';

import {progressText} from './lib.js';

const MAX_MENU_TASKS = 12;

export const HudIndicator = GObject.registerClass(
class HudIndicator extends PanelMenu.Button {
    _init(ext) {
        super._init(0.0, 'Ubuntu HUD');
        this._ext = ext;
        const box = new St.BoxLayout({style_class: 'panel-status-menu-box'});
        box.add_child(new St.Icon({icon_name: 'emblem-ok-symbolic', style_class: 'system-status-icon'}));
        this._label = new St.Label({text: '–', y_align: Clutter.ActorAlign.CENTER});
        box.add_child(this._label);
        this.add_child(box);
        this.update(null, false);
    }

    // Menu rows that toggle something should not close the menu (rapid ticking).
    _stayOpen(item) {
        item.activate = event => item.emit('activate', event);
        return item;
    }

    update(state, online) {
        this.menu.removeAll();
        if (!online || !state) {
            this._label.text = '–';
            const off = new PopupMenu.PopupMenuItem('HUD daemon is not running', {reactive: false});
            this.menu.addMenuItem(off);
            const hint = new PopupMenu.PopupMenuItem('systemctl --user start ubuntu-hud', {reactive: false});
            hint.label.add_style_class_name('hud-meta');
            this.menu.addMenuItem(hint);
            return;
        }
        const sum = state.summary;
        const s = state.settings;
        this._label.text = sum.total ? progressText(sum.done, sum.total) : '0';

        const head = new PopupMenu.PopupMenuItem(
            sum.all_done ? '✓  ALL OBJECTIVES COMPLETED'
                : `Today · ${progressText(sum.done, sum.total)} · ${Math.round(sum.percent)}%`, {reactive: false});
        head.label.add_style_class_name('hud-title');
        this.menu.addMenuItem(head);

        const pending = state.tasks.filter(t => t.status === 'pending');
        for (const t of pending.slice(0, MAX_MENU_TASKS)) {
            const item = this._stayOpen(new PopupMenu.PopupMenuItem(`☐  ${t.title}`));
            item.label.add_style_class_name('prio-' + t.priority);
            item.connect('activate', () => this._ext.toggleTask(t));
            this.menu.addMenuItem(item);
        }
        if (pending.length > MAX_MENU_TASKS)
            this.menu.addMenuItem(new PopupMenu.PopupMenuItem(`+${pending.length - MAX_MENU_TASKS} more…`, {reactive: false}));

        this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        const add = new PopupMenu.PopupMenuItem('＋  Add task…');
        add.connect('activate', () => this._ext.openQuickAdd());
        this.menu.addMenuItem(add);

        if (state.stale.length) {
            const sub = new PopupMenu.PopupSubMenuMenuItem(`Unfinished from earlier days (${state.stale.length})`);
            const all = new PopupMenu.PopupMenuItem('Carry all to today');
            all.connect('activate', () => this._ext.act('carry_forward', {ids: state.stale.map(t => t.id)}));
            const none = new PopupMenu.PopupMenuItem('Move all to backlog');
            none.connect('activate', () => this._ext.act('defer_tasks', {ids: state.stale.map(t => t.id)}));
            sub.menu.addMenuItem(all);
            sub.menu.addMenuItem(none);
            sub.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
            for (const t of state.stale) {
                const item = this._stayOpen(new PopupMenu.PopupMenuItem(`${t.planned_date.slice(5)}  ·  ${t.title}  →  today`));
                item.connect('activate', () => this._ext.act('carry_forward', {ids: [t.id]}));
                sub.menu.addMenuItem(item);
            }
            this.menu.addMenuItem(sub);
        }

        this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        this.menu.addMenuItem(this._toggle('Floating widget', s.widget_visible !== false,
            v => this._ext.setSetting('widget_visible', v)));
        this.menu.addMenuItem(this._toggle('Expanded widget', s.widget_mode === 'expanded',
            v => this._ext.setSetting('widget_mode', v ? 'expanded' : 'compact')));
        this.menu.addMenuItem(this._toggle('Desktop overlay', s.overlay.enabled,
            v => this._ext.setSetting('overlay', {enabled: v})));
        this.menu.addMenuItem(this._toggle('Overlay click-through', !!s.click_through,
            v => this._ext.setSetting('click_through', v)));
    }

    _toggle(label, state, cb) {
        const item = new PopupMenu.PopupSwitchMenuItem(label, state);
        item.connect('toggled', (_i, v) => cb(v));
        return item;
    }
});
