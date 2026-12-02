// Floating, draggable, resizable widget: compact <-> expanded.
import Clutter from 'gi://Clutter';
import GLib from 'gi://GLib';
import Pango from 'gi://Pango';
import St from 'gi://St';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';

import {COMPLETION_MESSAGE, clamp, fitToMonitors, positionForAnchor, progressText, shortDue} from './lib.js';

const DEFAULT_W = 310;
const DEFAULT_H = 480;
const PADDING_X = 18;

export class HudWidget {
    constructor(ext) {
        this._ext = ext;
        this._expanded = false;
        this._wasAllDone = false;
        this._dragging = false;
        this._capId = 0;
        this._staleDismissedDate = null;
        this._build();
        Main.layoutManager.addChrome(this.actor, {affectsInputRegion: true, trackFullscreen: true});
        this.actor.hide();
    }

    // ---- construction ---------------------------------------------------
    _build() {
        this.actor = new St.BoxLayout({style_class: 'hud-widget', vertical: true, reactive: true});

        // header: clock + date (drag handle) and the expand/collapse button
        this._header = new St.BoxLayout({reactive: true, style: 'spacing: 8px;'});
        const left = new St.BoxLayout({vertical: true, x_expand: true, style: 'spacing: 2px;'});
        this._time = new St.Label({style_class: 'hud-time'});
        this._date = new St.Label({style_class: 'hud-date'});
        left.add_child(this._time);
        left.add_child(this._date);
        this._modeBtn = new St.Button({
            style_class: 'hud-icon-btn', y_align: Clutter.ActorAlign.START, can_focus: true,
            child: new St.Icon({icon_name: 'view-fullscreen-symbolic', icon_size: 14}),
        });
        this._modeBtn.connect('clicked', () => this.toggleExpanded());
        this._header.add_child(left);
        this._header.add_child(new St.Label({style_class: 'hud-grip', text: '⠿', y_align: Clutter.ActorAlign.START}));
        this._header.add_child(this._modeBtn);
        this.actor.add_child(this._header);
        // Whole widget is a drag handle; St.Buttons consume their own presses first.
        this.actor.connect('button-press-event', (_a, ev) => this._beginDrag(ev, 'move'));

        // progress bar
        this._track = new St.BoxLayout({style_class: 'hud-progress-track', x_expand: true});
        this._fill = new St.Widget({style_class: 'hud-progress-fill'});
        this._track.add_child(this._fill);
        this.actor.add_child(this._track);

        this._stats = new St.Label({style_class: 'hud-stats'});
        this._stats.clutter_text.set_ellipsize(Pango.EllipsizeMode.NONE);
        this.actor.add_child(this._stats);

        // dismissible leftover tasks banner (shown when previous day had unfinished tasks)
        this._staleBox = new St.BoxLayout({style_class: 'hud-stale-box', vertical: true, visible: false});
        this.actor.add_child(this._staleBox);

        // compact: next task
        this._nextBox = new St.BoxLayout({style_class: 'hud-next', vertical: true, style: 'spacing: 3px;'});
        this._nextTag = new St.Label({style_class: 'hud-next-label', text: 'NEXT'});
        this._nextTitle = new St.Label({style_class: 'hud-title'});
        this._nextTitle.clutter_text.set_ellipsize(Pango.EllipsizeMode.END);
        this._nextBox.add_child(this._nextTag);
        this._nextBox.add_child(this._nextTitle);
        this.actor.add_child(this._nextBox);

        // completion banner
        this._doneBox = new St.BoxLayout({style_class: 'hud-done-box', vertical: true, style: 'spacing: 3px;'});
        this._doneBox.add_child(new St.Label({style_class: 'hud-done-title', text: 'ALL OBJECTIVES COMPLETED'}));
        this._doneBox.add_child(new St.Label({style_class: 'hud-done-sub', text: '100% DAILY PROGRESS'}));
        const msg = new St.Label({style_class: 'hud-done-msg', text: `“${COMPLETION_MESSAGE}”`});
        msg.clutter_text.set_line_wrap(true);
        this._doneBox.add_child(msg);
        this._doneAt = new St.Label({style_class: 'hud-meta'});
        this._doneBox.add_child(this._doneAt);
        this.actor.add_child(this._doneBox);

        // offline note
        this._offline = new St.Label({style_class: 'hud-offline', text: 'Daemon not running'});
        this.actor.add_child(this._offline);

        // expanded: scrolling task list + footer
        this._scroll = new St.ScrollView({
            style_class: 'hud-scroll', overlay_scrollbars: true,
            hscrollbar_policy: St.PolicyType.NEVER, vscrollbar_policy: St.PolicyType.AUTOMATIC,
        });
        this._list = new St.BoxLayout({style_class: 'hud-list', vertical: true});
        this._scroll.add_child(this._list);
        this.actor.add_child(this._scroll);

        this._footer = new St.BoxLayout({style_class: 'hud-footer'});
        this._addBtn = new St.Button({style_class: 'hud-add-btn', label: '＋  Add task', can_focus: true, x_expand: true,
            x_align: Clutter.ActorAlign.START});
        this._addBtn.connect('clicked', () => this._ext.openQuickAdd());
        this._footStats = new St.Label({style_class: 'hud-meta', y_align: Clutter.ActorAlign.CENTER});
        this._resize = new St.Widget({style_class: 'hud-resize', reactive: true, y_align: Clutter.ActorAlign.END});
        this._resize.connect('button-press-event', (_a, ev) => this._beginDrag(ev, 'resize'));
        this._footer.add_child(this._addBtn);
        this._footer.add_child(this._footStats);
        this._footer.add_child(this._resize);
        this.actor.add_child(this._footer);

        // signature line, bottom of the HUD
        this._credit = new St.Label({style_class: 'hud-credit', text: 'Made by CodeDhairya100',
            x_align: Clutter.ActorAlign.CENTER});
        this._credit.clutter_text.set_ellipsize(Pango.EllipsizeMode.NONE);
        this.actor.add_child(this._credit);
    }

    // ---- public API -----------------------------------------------------
    get expanded() {
        return this._expanded;
    }

    toggleExpanded() {
        this._ext.setSetting('widget_mode', this._expanded ? 'compact' : 'expanded');
    }

    tickClock() {
        if (!this.actor.visible)
            return;
        const now = GLib.DateTime.new_now_local();
        this._time.text = now.format('%H:%M');
        this._date.text = now.format('%A, %d %B');
    }

    update(state, online) {
        const s = state?.settings;
        const show = online && !!state && s.widget_visible !== false;
        if (!show) {
            if (this.actor.visible)
                this.actor.hide();
            return;
        }
        this._expanded = s.widget_mode === 'expanded';
        const sum = state.summary;
        const light = s.theme === 'light';
        const size = this._size(s);

        // look & feel
        const bg = light ? '246, 246, 249' : '22, 22, 26';
        this.actor.set_style(`font-size: ${s.font_size}px; width: ${size.w}px; ` +
            `background-color: rgba(${bg}, ${clamp(s.opacity, 0.1, 1)});`);
        this.actor.style_class = 'hud-widget' + (light ? ' hud-light' : '') + (sum.all_done ? ' hud-complete' : '');
        this._modeBtn.child.icon_name = this._expanded ? 'view-restore-symbolic' : 'view-fullscreen-symbolic';

        // headline numbers
        this._stats.text = `${progressText(sum.done, sum.total)} completed · ${Math.round(sum.percent)}%`;
        const fillW = Math.round((size.w - 2 * PADDING_X) * sum.percent / 100);
        this._fill.ease({width: fillW, duration: this._fillInit ? 300 : 0, mode: Clutter.AnimationMode.EASE_OUT_QUAD});
        this._fillInit = true;

        // previous-day leftover tasks banner
        this._renderStale(state);

        // compact area: either the next task, the completion banner, or an empty-day hint
        this._doneBox.visible = sum.all_done;
        this._nextBox.visible = !sum.all_done && !this._expanded;
        if (sum.all_done) {
            this._doneAt.text = sum.all_done_at ? `Completed at ${sum.all_done_at.split('T')[1].slice(0, 5)}` : '';
            if (!this._wasAllDone) {      // celebrate once, on the transition
                this._doneBox.opacity = 0;
                this._doneBox.ease({opacity: 255, duration: 700, mode: Clutter.AnimationMode.EASE_OUT_QUAD});
            }
        } else if (sum.total === 0) {
            this._nextTag.text = 'TODAY';
            this._nextTitle.text = 'No objectives yet — add one';
        } else {
            this._nextTag.text = sum.next_task?.scheduled_time ? `NEXT · ${sum.next_task.scheduled_time}` : 'NEXT';
            this._nextTitle.text = sum.next_task ? sum.next_task.title : '';
        }
        this._wasAllDone = sum.all_done;
        this._offline.visible = false;
        this._credit.visible = s.show_credit !== false;

        // expanded area
        this._scroll.visible = this._footer.visible = this._expanded;
        this._resize.visible = this._expanded;
        if (this._expanded) {
            const extraOffset = this._staleBox.visible ? 265 : 205;
            this._scroll.set_height(Math.max(120, size.h - extraOffset));
            this._renderList(state);
            const bits = [];
            if (sum.overdue) bits.push(`${sum.overdue} overdue`);
            if (sum.carried) bits.push(`${sum.carried} carried`);
            this._footStats.text = bits.join(' · ');
        }

        if (!this.actor.visible)
            this.actor.show();
        this.tickClock();
        this.reposition();
    }

    reposition() {
        if (!this.actor.visible || this._dragging)
            return;
        const s = this._ext.state?.settings;
        const size = this._size(s ?? {});
        const [, natH] = this.actor.get_preferred_height(size.w);
        const box = {w: size.w, h: natH};
        const monitors = Main.layoutManager.monitors.map((m, i) => {
            const wa = Main.layoutManager.getWorkAreaForMonitor(i);
            return {x: wa.x, y: wa.y, width: wa.width, height: wa.height};
        });
        const primary = monitors[Main.layoutManager.primaryIndex] ?? monitors[0];
        const saved = s?.widget_position;
        const pos = saved
            ? fitToMonitors({x: saved.x, y: saved.y}, box, monitors, Main.layoutManager.primaryIndex)
            : positionForAnchor('top-right', primary, box, 24);
        this.actor.set_position(pos.x, pos.y);
    }

    destroy() {
        this._endDrag(false);
        Main.layoutManager.removeChrome(this.actor);
        this.actor.destroy();
        this.actor = null;
    }

    // ---- rendering helpers ---------------------------------------------
    _size(s) {
        const sz = s?.widget_size;
        return {w: clamp(sz?.w ?? DEFAULT_W, 260, 640), h: clamp(sz?.h ?? DEFAULT_H, 280, 900)};
    }

    _renderStale(state) {
        const stale = state.stale ?? [];
        const show = stale.length > 0 && this._staleDismissedDate !== state.today;
        this._staleBox.visible = show;
        this._staleBox.destroy_all_children();
        if (!show)
            return;

        const top = new St.BoxLayout({style: 'spacing: 8px;'});
        const title = new St.Label({
            style_class: 'hud-stale-title',
            text: `LEFTOVER FROM PREVIOUS DAY · ${stale.length}`,
            x_expand: true,
            y_align: Clutter.ActorAlign.CENTER,
        });
        title.clutter_text.set_ellipsize(Pango.EllipsizeMode.END);
        const closeBtn = new St.Button({
            style_class: 'hud-stale-close',
            can_focus: true,
            y_align: Clutter.ActorAlign.CENTER,
            child: new St.Icon({icon_name: 'window-close-symbolic', icon_size: 12}),
        });
        closeBtn.connect('clicked', () => {
            this._staleDismissedDate = state.today;
            this._staleBox.hide();
            this.reposition();
        });
        top.add_child(title);
        top.add_child(closeBtn);
        this._staleBox.add_child(top);

        const listBox = new St.BoxLayout({vertical: true, style: 'spacing: 3px; margin-top: 6px;'});
        const maxShown = 4;
        for (const t of stale.slice(0, maxShown)) {
            const lbl = new St.Label({style_class: 'hud-stale-item', text: `•  ${t.title}`});
            lbl.clutter_text.set_ellipsize(Pango.EllipsizeMode.END);
            listBox.add_child(lbl);
        }
        if (stale.length > maxShown) {
            listBox.add_child(new St.Label({
                style_class: 'hud-meta',
                text: `+${stale.length - maxShown} more unfinished`,
            }));
        }
        this._staleBox.add_child(listBox);

        const actions = new St.BoxLayout({style: 'spacing: 8px; margin-top: 8px;'});
        const carryBtn = new St.Button({
            style_class: 'hud-stale-btn',
            label: 'Carry to today',
            can_focus: true,
        });
        carryBtn.connect('clicked', () =>
            this._ext.act('carry_forward', {ids: stale.map(t => t.id)}));
        const deferBtn = new St.Button({
            style_class: 'hud-stale-btn-muted',
            label: 'Move to backlog',
            can_focus: true,
        });
        deferBtn.connect('clicked', () =>
            this._ext.act('defer_tasks', {ids: stale.map(t => t.id)}));
        actions.add_child(carryBtn);
        actions.add_child(deferBtn);
        this._staleBox.add_child(actions);
    }

    _renderList(state) {
        this._list.destroy_all_children();
        const today = state.today;
        const pending = state.tasks.filter(t => t.status === 'pending');
        const done = state.tasks.filter(t => t.status === 'done');
        for (const t of pending)
            this._addTaskRows(t, today);
        if (done.length) {
            this._list.add_child(new St.Label({style_class: 'hud-group', text: `COMPLETED · ${done.length}`}));
            for (const t of done)
                this._addTaskRows(t, today);
        }
        if (!state.tasks.length)
            this._list.add_child(new St.Label({style_class: 'hud-meta', text: 'Nothing planned for today.', style: 'padding: 6px 4px;'}));
    }

    _addTaskRows(task, today) {
        this._list.add_child(this._row(task, today, false));
        for (const sub of task.subtasks ?? [])
            this._list.add_child(this._row(sub, today, true));
    }

    _row(task, today, isSub) {
        const done = task.status === 'done';
        const row = new St.BoxLayout({
            style_class: 'hud-row' + (isSub ? ' hud-row-sub' : ''),
            x_expand: true,
            reactive: true,
        });

        const mainBtn = new St.Button({
            style_class: 'hud-row-main',
            reactive: true,
            can_focus: true,
            x_expand: true,
            x_align: Clutter.ActorAlign.FILL,
        });
        const box = new St.BoxLayout({x_expand: true, style: 'spacing: 10px;'});
        box.add_child(new St.Label({
            style_class: 'hud-check prio-' + task.priority,
            text: done ? '☑' : '☐',
            y_align: Clutter.ActorAlign.CENTER,
        }));
        const col = new St.BoxLayout({vertical: true, x_expand: true, style: 'spacing: 2px;'});
        const title = new St.Label({style_class: 'hud-title' + (done ? ' hud-done' : ''), text: task.title});
        title.clutter_text.set_ellipsize(Pango.EllipsizeMode.END);
        col.add_child(title);
        if (!isSub) {
            const meta = [];
            const cat = this._ext.meta?.categories?.[task.category] ?? task.category;
            if (task.category !== 'misc') meta.push(cat);
            if (task.scheduled_time) meta.push(task.scheduled_time);
            const due = shortDue(task.due_date, today);
            if (due) meta.push(due);
            if (task.subtasks?.length)
                meta.push(`${task.subtasks.filter(x => x.status === 'done').length}/${task.subtasks.length} subtasks`);
            if (task.carry_count) meta.push('carried');
            if (meta.length) {
                const overdue = !done && task.due_date && task.due_date < GLib.DateTime.new_now_local().format('%FT%T');
                col.add_child(new St.Label({style_class: 'hud-meta' + (overdue ? ' hud-overdue' : ''), text: meta.join(' · ')}));
            }
        }
        box.add_child(col);
        mainBtn.set_child(box);
        mainBtn.connect('clicked', () => this._ext.toggleTask(task));
        row.add_child(mainBtn);

        const actions = new St.BoxLayout({style_class: 'hud-row-actions', y_align: Clutter.ActorAlign.CENTER});
        const editBtn = new St.Button({
            style_class: 'hud-row-btn',
            can_focus: true,
            child: new St.Icon({icon_name: 'document-edit-symbolic', icon_size: 13}),
        });
        editBtn.connect('clicked', () => this._ext.openEditTask(task));

        const delBtn = new St.Button({
            style_class: 'hud-row-btn hud-row-del',
            can_focus: true,
            child: new St.Icon({icon_name: 'user-trash-symbolic', icon_size: 13}),
        });
        delBtn.connect('clicked', () => this._ext.deleteTask(task));

        actions.add_child(editBtn);
        actions.add_child(delBtn);
        actions.add_child(new St.Widget({
            style_class: 'hud-dot prio-' + task.priority,
            y_align: Clutter.ActorAlign.CENTER,
        }));
        row.add_child(actions);

        return row;
    }

    // ---- drag (move) and resize ----------------------------------------
    _beginDrag(event, mode) {
        if (event.get_button() !== 1 || this._capId)
            return Clutter.EVENT_PROPAGATE;
        const [sx, sy] = event.get_coords();
        const [ax, ay] = this.actor.get_position();
        const [aw, ah] = this.actor.get_size();
        this._dragging = true;
        this._drag = {mode, sx, sy, ax, ay, aw, ah};
        this._capId = global.stage.connect('captured-event', (_s, ev) => this._onDragEvent(ev));
        return Clutter.EVENT_STOP;
    }

    _onDragEvent(ev) {
        const type = ev.type();
        if (type === Clutter.EventType.MOTION) {
            if (!(ev.get_state() & Clutter.ModifierType.BUTTON1_MASK)) {
                this._endDrag(true);
                return Clutter.EVENT_STOP;
            }
            const [x, y] = ev.get_coords();
            const d = this._drag;
            if (d.mode === 'move') {
                this.actor.set_position(Math.round(d.ax + x - d.sx), Math.round(d.ay + y - d.sy));
            } else {
                const w = clamp(Math.round(d.aw + x - d.sx), 260, 640);
                const h = clamp(Math.round(d.ah + y - d.sy), 280, 900);
                this.actor.set_style(`${this.actor.get_style() ?? ''} width: ${w}px;`);
                const extraOffset = this._staleBox.visible ? 265 : 205;
                this._scroll.set_height(Math.max(120, h - extraOffset));
                this._pendingSize = {w, h};
            }
            return Clutter.EVENT_STOP;
        }
        if (type === Clutter.EventType.BUTTON_RELEASE) {
            this._endDrag(true);
            return Clutter.EVENT_STOP;
        }
        return Clutter.EVENT_PROPAGATE;
    }

    _endDrag(save) {
        if (this._capId) {
            global.stage.disconnect(this._capId);
            this._capId = 0;
        }
        const wasDragging = this._dragging;
        this._dragging = false;
        if (!wasDragging || !save || !this.actor)
            return;
        if (this._drag.mode === 'move') {
            const [x, y] = this.actor.get_position();
            this._ext.setSetting('widget_position', {x, y});
        } else if (this._pendingSize) {
            this._ext.setSetting('widget_size', this._pendingSize);
            this._pendingSize = null;
        }
    }
}
