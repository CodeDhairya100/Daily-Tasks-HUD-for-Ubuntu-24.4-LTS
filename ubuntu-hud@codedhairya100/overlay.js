// Translucent "watermark" task strip. Lives in the shell's chrome layer, so it is
// drawn above every application and on every workspace.
import Clutter from 'gi://Clutter';
import Pango from 'gi://Pango';
import St from 'gi://St';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';

import {clamp, overlayRows, pad2, positionForAnchor} from './lib.js';

export class HudOverlay {
    constructor(ext) {
        this._ext = ext;
        this._interactive = null;
        this._hovering = false;
        this._baseOpacity = 140;
        this.actor = new St.BoxLayout({style_class: 'hud-overlay', vertical: true, reactive: true, track_hover: true});
        this.actor.connect('notify::hover', () => {
            if (!this._interactive || !this.actor.visible)
                return;
            this.actor.ease({
                opacity: this.actor.hover ? 255 : this._baseOpacity,
                duration: 150, mode: Clutter.AnimationMode.EASE_OUT_QUAD,
            });
        });
        this._register(true);
        this.actor.hide();
    }

    _register(interactive) {
        if (this._interactive === interactive)
            return;
        if (this._interactive !== null)
            Main.layoutManager.removeChrome(this.actor);
        Main.layoutManager.addChrome(this.actor, {affectsInputRegion: interactive, trackFullscreen: true});
        this._interactive = interactive;
        this.actor.reactive = interactive;
    }

    update(state, online) {
        const s = state?.settings;
        const ov = s?.overlay;
        const sum = state?.summary;
        const collapsed = sum?.all_done && ov?.auto_collapse;
        const show = online && !!state && ov.enabled && sum.total > 0 && !collapsed;
        if (!show) {
            this._hide();
            return;
        }
        this._register(!s.click_through);

        const light = s.theme === 'light';
        const horizontal = ov.orientation === 'horizontal';
        this._baseOpacity = Math.round(255 * clamp(ov.opacity, 0.1, 1));
        this.actor.style_class = 'hud-overlay' + (light ? ' hud-light' : '');
        this.actor.set_style(`font-size: ${ov.font_size}px;`);
        this.actor.vertical = true;
        this.actor.destroy_all_children();

        const header = new St.Label({
            style_class: 'hud-ov-head',
            text: `TODAY’S OBJECTIVES  |  ${pad2(sum.done)}/${pad2(sum.total)} COMPLETED`,
            x_align: Clutter.ActorAlign.START,
        });
        header.clutter_text.set_ellipsize(Pango.EllipsizeMode.NONE);
        this.actor.add_child(header);

        const {rows, hiddenPending} = overlayRows(state.tasks, {
            max: ov.max_tasks,
            completed: ov.completed_style === 'hide' ? 'hide' : 'fade',
        });
        const gap = Math.max(4, ov.spacing ?? 6);
        const list = new St.BoxLayout({
            vertical: !horizontal,
            x_align: Clutter.ActorAlign.START,
            style: `spacing: ${gap}px; margin-top: 8px;`,
        });
        for (const t of rows)
            list.add_child(this._row(t, horizontal));
        if (hiddenPending > 0) {
            list.add_child(new St.Label({
                style_class: 'hud-ov-more',
                text: `+${hiddenPending} more`,
                x_align: Clutter.ActorAlign.START,
                y_align: Clutter.ActorAlign.CENTER,
            }));
        }
        this.actor.add_child(list);

        const wasVisible = this.actor.visible;
        this.actor.remove_all_transitions();
        this.actor.show();
        if (!wasVisible || this.actor.opacity === 0) {
            this.actor.opacity = 0;
            this.actor.ease({opacity: this._baseOpacity, duration: 250, mode: Clutter.AnimationMode.EASE_OUT_QUAD});
        } else if (!this.actor.hover || !this._interactive) {
            this.actor.opacity = this._baseOpacity;
        }
        this.reposition();
    }

    _row(task, horizontal) {
        const done = task.status === 'done';
        const row = new St.Button({
            style_class: 'hud-ov-row',
            reactive: this._interactive,
            can_focus: false,
            track_hover: this._interactive,
            x_expand: !horizontal,
            x_align: Clutter.ActorAlign.START,
        });
        const box = new St.BoxLayout({style: 'spacing: 8px;', x_align: Clutter.ActorAlign.START});
        box.add_child(new St.Label({
            style_class: 'prio-' + task.priority,
            text: done ? '☑' : '☐',
            y_align: Clutter.ActorAlign.CENTER,
        }));
        const title = new St.Label({
            style_class: done ? 'hud-done' : '',
            text: task.title,
            y_align: Clutter.ActorAlign.CENTER,
            style: horizontal ? 'max-width: 240px;' : 'max-width: 380px;',
        });
        title.clutter_text.set_ellipsize(Pango.EllipsizeMode.END);
        box.add_child(title);
        row.set_child(box);
        if (this._interactive)
            row.connect('clicked', () => this._ext.toggleTask(task));
        return row;
    }

    reposition() {
        if (!this.actor.visible)
            return;
        const ov = this._ext.state?.settings?.overlay ?? {};
        const lm = Main.layoutManager;
        let idx = lm.primaryIndex;
        if (Number.isInteger(ov.monitor) && ov.monitor >= 0 && ov.monitor < lm.monitors.length)
            idx = ov.monitor;
        const wa = lm.getWorkAreaForMonitor(idx);
        const [, natW] = this.actor.get_preferred_width(-1);
        const w = Math.min(natW, Math.round(wa.width * 0.9));
        const [, natH] = this.actor.get_preferred_height(w);
        const p = positionForAnchor(ov.position ?? 'bottom-right', wa, {w, h: natH}, 18);
        this.actor.set_position(p.x, p.y);
    }

    _hide() {
        if (!this.actor.visible)
            return;
        this.actor.ease({
            opacity: 0, duration: 200, mode: Clutter.AnimationMode.EASE_OUT_QUAD,
            onComplete: () => {
                if (this.actor)
                    this.actor.hide();
            },
        });
    }

    destroy() {
        this.actor.remove_all_transitions();
        Main.layoutManager.removeChrome(this.actor);
        this.actor.destroy();
        this.actor = null;
    }
}
