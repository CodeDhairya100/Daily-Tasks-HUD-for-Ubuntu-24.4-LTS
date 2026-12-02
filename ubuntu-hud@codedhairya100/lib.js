// Pure helpers (no GNOME imports) so they can be unit-tested with Node.

export const PRIORITY_ALIASES = {
    c: 'critical', crit: 'critical', critical: 'critical',
    h: 'high', high: 'high',
    m: 'medium', med: 'medium', medium: 'medium',
    l: 'low', low: 'low',
};

export const CATEGORY_ALIASES = {
    coding: 'coding', code: 'coding', dsa: 'coding', leetcode: 'coding',
    projects: 'projects', project: 'projects', dev: 'projects',
    college: 'college', study: 'college', academics: 'college',
    personal: 'personal', fitness: 'fitness', gym: 'fitness',
    learning: 'learning', research: 'learning', misc: 'misc',
};

/**
 * Quick-add syntax:  "Solve 3 problems !high #dsa @14:00 ~45m"
 *   !priority   #category   @HH:MM (scheduled time)   ~30m / ~2h / ~90 (estimate)
 * Tokens that don't parse are kept as part of the title.
 */
export function parseQuickAdd(input) {
    const out = {title: ''};
    const words = [];
    for (const tok of String(input ?? '').trim().split(/\s+/).filter(Boolean)) {
        let m;
        if (tok[0] === '!' && PRIORITY_ALIASES[tok.slice(1).toLowerCase()]) {
            out.priority = PRIORITY_ALIASES[tok.slice(1).toLowerCase()];
        } else if (tok[0] === '#' && CATEGORY_ALIASES[tok.slice(1).toLowerCase()]) {
            out.category = CATEGORY_ALIASES[tok.slice(1).toLowerCase()];
        } else if ((m = /^@(\d{1,2})(?::(\d{2}))?$/.exec(tok)) && +m[1] < 24 && +(m[2] ?? 0) < 60) {
            out.scheduled_time = `${m[1].padStart(2, '0')}:${m[2] ?? '00'}`;
        } else if ((m = /^~(\d+)(m|min|h)?$/i.exec(tok)) && +m[1] > 0) {
            const mins = /^h$/i.test(m[2] ?? '') ? +m[1] * 60 : +m[1];
            if (mins <= 1440)
                out.est_minutes = mins;
            else
                words.push(tok);
        } else {
            words.push(tok);
        }
    }
    out.title = words.join(' ');
    return out;
}

export const ANCHORS = ['top-left', 'top-center', 'top-right', 'middle-left', 'middle-right',
    'bottom-left', 'bottom-center', 'bottom-right'];

export function clamp(v, lo, hi) {
    return Math.max(lo, Math.min(hi, v));
}

/** Top-left corner for a box of `size` anchored inside `area` (all logical px). */
export function positionForAnchor(anchor, area, size, margin = 16) {
    const [v, h] = String(anchor).split('-');
    const x = h === 'left' ? area.x + margin
        : h === 'center' ? area.x + Math.round((area.width - size.w) / 2)
            : area.x + area.width - size.w - margin;
    const y = v === 'top' ? area.y + margin
        : v === 'middle' ? area.y + Math.round((area.height - size.h) / 2)
            : area.y + area.height - size.h - margin;
    return {
        x: clamp(x, area.x, Math.max(area.x, area.x + area.width - size.w)),
        y: clamp(y, area.y, Math.max(area.y, area.y + area.height - size.h)),
    };
}

/** Keep a saved window position on a real monitor (monitors may have been unplugged). */
export function fitToMonitors(pos, size, monitors, fallbackIndex = 0) {
    const inside = m => pos.x + 24 >= m.x && pos.x + 24 < m.x + m.width &&
        pos.y + 24 >= m.y && pos.y + 24 < m.y + m.height;
    const mon = monitors.find(inside);
    if (!mon) {
        const f = monitors[fallbackIndex] ?? monitors[0];
        return positionForAnchor('top-right', f, size, 24);
    }
    return {
        x: clamp(pos.x, mon.x, Math.max(mon.x, mon.x + mon.width - size.w)),
        y: clamp(pos.y, mon.y, Math.max(mon.y, mon.y + mon.height - size.h)),
    };
}

export const pad2 = n => String(n).padStart(2, '0');

export function progressText(done, total) {
    return `${pad2(done)}/${pad2(total)}`;
}

/** "Due 18:00" for today, "Due 03 Dec" otherwise; '' when no deadline. */
export function shortDue(due, today) {
    if (!due)
        return '';
    const [d, t] = due.split('T');
    if (d === today)
        return t === '23:59:59' ? 'Due today' : `Due ${t.slice(0, 5)}`;
    const [, mm, dd] = d.split('-');
    const months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
    return `Due ${dd} ${months[+mm - 1]}`;
}

/** Pending first (original order), then done; optionally limited. */
export function overlayRows(tasks, {max = 5, completed = 'fade'} = {}) {
    const pending = tasks.filter(t => t.status === 'pending');
    const done = completed === 'hide' ? [] : tasks.filter(t => t.status === 'done');
    const all = [...pending, ...done];
    if (!max || all.length <= max)
        return {rows: all, hiddenPending: 0};
    const rows = all.slice(0, max);
    return {rows, hiddenPending: Math.max(0, pending.length - rows.filter(t => t.status === 'pending').length)};
}

export const COMPLETION_MESSAGE = 'Everything you planned for today is done. Excellent work!';
