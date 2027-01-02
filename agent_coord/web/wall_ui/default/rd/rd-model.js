/* WALL_UI_DEFAULT_RD_MODEL - the Wall redesign: one scope, six roster-wide tabs.
 * Marker: WALL_UI_DEFAULT_RD_MODEL
 * Pure: WallRd.base(data, scope, now) folds the reads into desks; each tab has a model
 * (desks, todo, mail, priorities, score, collab) and rd-view.js turns a model into HTML.
 * rd-app.js gathers `data` from the read routes; tests/wall/test_wall_rd_*.py run this in Node.
 *
 * data {
 *   agents:  { roster: [seat rows] }            GET /api/v1/agents?project=R
 *   doing:   { owner: view } | null             GET /api/v1/doing?all=1
 *   stations:[pov desks rows] | null            GET /api/pov?part=desks (card 1191)
 *   names:   { roster: [catalog rows] }         GET /api/v1/names?project=R (deleted desks)
 *   todos:   { roster: { needs, issues } }      GET /api/v1/todos?project=R
 *   mail:    { roster: [letters] }              GET /api/v1/mailbox?project=R
 *   labels:  { roster: { rows, checks } }       GET /api/v1/labels?project=R
 *   scores:  { roster: [kpis] }                 GET /api/v1/scores?project=R
 *   holds:   { roster: [locks] }                GET /api/v1/holds?project=R
 *   rooms:   { roster: [trees] }                GET /api/v1/rooms?project=R
 *   events:  { roster: [events] }               GET /api/v1/events?project=R
 *   history: { desk: [doing history rows] }     GET /api/v1/doing/history?desk=D
 *   runs:    { roster: [score-runs rows] }      GET /api/v1/score-runs?project=R
 * }
 * A key that is missing (or null) has not been read: the spot it feeds is left out, never
 * filled in. Every number shown is one the server sent, or a count of rows it sent. */
(function (global) {
  "use strict";
  var MIN = 60000, HOUR = 3600000, DAY = 86400000;
  var RANGE_MS = { "7d": 7 * DAY, "30d": 30 * DAY };
  var RANGES = ["today", "7d", "30d"];
  var SCORE_WINDOWS = ["24h", "7d", "30d"];
  var STATE_RANK = { working: 0, waiting: 1, idle: 2 };
  var STUCK_MS = 2 * DAY;

  function has(o, k) { return !!o && Object.prototype.hasOwnProperty.call(o, k); }
  function str(v) { return String(v == null ? "" : v).trim(); }
  /* Card 1255: carry the feed rows' deleted_names (names they spell that are retired or
   * trashed) onto a record, one sorted list; no key when none, so the record is as before. */
  function marked(rec, rows) {
    var out = [];
    rows.forEach(function (r) { ((r && r.deleted_names) || []).forEach(function (n) { if (out.indexOf(n) < 0) out.push(n); }); });
    if (out.length) rec.deleted_names = out.sort();
    return rec;
  }
  function num(v) {
    if (v == null || v === "") return null;
    var n = Number(v);
    return Number.isFinite(n) ? n : null;
  }
  /* Office clock: naive "YYYY-MM-DD HH:MM:SS" is UTC; ISO strings keep their zone. */
  function utc(raw) {
    var s = str(raw);
    if (!s) return null;
    if (/^\d{4}-\d\d-\d\d[ T]\d\d:\d\d(:\d\d(\.\d+)?)?$/.test(s)) s = s.replace(" ", "T") + "Z";
    var t = Date.parse(s);
    return Number.isFinite(t) ? t : null;
  }
  function dur(ms) {
    if (ms == null || !Number.isFinite(ms)) return "";
    var m = Math.max(0, Math.floor(ms / MIN));
    if (m < 1) return "<1m";
    if (m < 60) return m + "m";
    var hr = Math.floor(m / 60);
    if (hr < 24) { var mm = m % 60; return hr + "h" + (mm ? " " + (mm < 10 ? "0" : "") + mm + "m" : ""); }
    var d = Math.floor(hr / 24), hh = hr % 24;
    return d + "d" + (hh ? " " + hh + "h" : "");
  }
  function ago(ms) {
    if (ms == null || !Number.isFinite(ms)) return "";
    return ms < MIN ? "now" : dur(ms) + " ago";
  }
  /* A server dwell in milliseconds, as a person reads it. */
  function msText(v) {
    var n = num(v);
    if (n == null) return "";
    if (n < 1000) return "<1s";
    if (n < MIN) return Math.round(n / 1000) + "s";
    var s = Math.round(n / 1000), m = Math.floor(s / 60);
    if (m < 60) return m + "m " + (s % 60 < 10 ? "0" : "") + (s % 60) + "s";
    return dur(n);
  }
  function firstLine(text, n) {
    var lines = String(text == null ? "" : text).split(/\r?\n/);
    var line = "";
    for (var i = 0; i < lines.length; i++) { line = lines[i].trim(); if (line) break; }
    n = n || 120;
    return line.length > n ? line.slice(0, n - 1).trimEnd() + "\u2026" : line;
  }
  function itemOf(on) {
    var m = /^(mail|todo|hold|score)-(\d+)$/.exec(str(on));
    return m ? { kind: m[1], id: Number(m[2]), key: m[0] } : null;
  }
  function rangeStart(range, now) {
    if (range === "today") { var d = new Date(now); d.setHours(0, 0, 0, 0); return d.getTime(); }
    return now - (RANGE_MS[range] || RANGE_MS["7d"]);
  }
  function eachRoster(map, rosters, fn) {
    if (!map) return false;
    var any = false;
    rosters.forEach(function (r) {
      if (map[r] == null) return;
      any = true;
      fn(map[r], r);
    });
    return any;
  }
  function endWord(v) { return str(v).replace(/^tw_/, "").replace(/_/g, " "); }

  /* The platform's off-target rule (score.js kpiMiss), plus a failed run. */
  function numish(s) {
    var t = String(s || "").replace(/\*/g, "").trim();
    if (/^(not run|leftover|pass|stay|shipped|none|-)$/i.test(t)) return null;
    var m = t.match(/-?\d+(?:\.\d+)?/);
    return m ? Number(m[0]) : null;
  }
  function kpiMiss(last, target) {
    var L = String(last || "").toLowerCase();
    if (!L || /not run|leftover|shipped|stay|none/.test(L)) return false;
    if (/\bfail(ed)?\b|\bstarve\b|\bmiss\b|_failed$/.test(L)) return true;
    var T = String(target == null ? "" : target).trim();
    if (!T) return false;
    var ln = numish(last), tn = numish(target);
    if (ln == null || tn == null) return false;
    if (tn === 0) return ln !== 0;
    return ln < tn;
  }

  var KPI_LABELS = {
    "doing.task.dwell_active_ms": "Active time",
    "doing.task.dwell_idle_ms": "Idle time",
    "doing.task.dwell_waiting_ms": "Waiting time",
    "doing.task.last_run": "Last run",
    "doing.task.end_reason": "Last run ended",
    "doing.task.retry_give_up_n": "Give-ups",
    "doing.task.buffer_overflow_n": "Buffer overflows",
    "doing.task.wait_by_cause": "Wait by cause",
    "mill-office.wasted_wake_share": "Wasted wakes",
    "mill-office.wasted_wake_n": "Wasted wake count",
    "mill-office.activities": "Activities",
    "mill-desk.hint_drop": "Dropped hints",
    "mill-desk.idle_verbs": "Idle commands",
    "mill-wall.ticks": "Extra heartbeats",
    "mill-wall.api_ms": "Mill command time (p95, ms)",
    "system": "Commands",
    "wall": "Wall routes"
  };
  function kpiLabel(k) {
    k = str(k);
    if (KPI_LABELS[k]) return KPI_LABELS[k];
    var leaf = k.replace(/^[a-z-]+\./, "").replace(/^task\./, "");
    leaf = leaf.replace(/_/g, " ");
    return leaf.charAt(0).toUpperCase() + leaf.slice(1);
  }

  /* ---- scope + desks ---- */
  function normScope(scope, rosterNames) {
    scope = scope || {};
    var rosters = Array.isArray(scope.rosters) ? scope.rosters.filter(Boolean) : [];
    if (!rosters.length) rosters = ["Office"];
    if (Array.isArray(rosterNames) && rosterNames.length) {
      var ok = rosters.filter(function (r) { return rosterNames.indexOf(r) >= 0; });
      if (ok.length) rosters = ok;
    }
    /* only: the desks of the station picked on the Wall rail (null = every desk on the roster). */
    var only = null;
    if (Array.isArray(scope.only)) {
      only = {};
      scope.only.forEach(function (n) { if (str(n)) only[str(n)] = 1; });
    }
    return {
      rosters: rosters,
      only: only,
      label: str(scope.label) || rosters.join(" + "),
      range: (RANGES.indexOf(scope.range) >= 0 || SCORE_WINDOWS.indexOf(scope.range) >= 0) ? scope.range : "7d"
    };
  }

  /* Card 1207: the doing view is the desk's live tw runs (n, doings[] newest first, each
   * {id, created, text, state, state_at, card}). A desk's own words are never a doing. */
  function deskRecord(owner, seats, view, st, ctx) {
    var seatLive = seats.some(function (a) { return a.alive !== false && a.stale !== true; });
    /* A stale desk (its seat stopped beating) keeps no live doing: its runs are leftovers. */
    var vStale = (!!view && (view.alive === false || view.stale === true)) ||
      (!!seats.length && !seatLive && seats.some(function (a) { return a.stale === true; }));
    var connected = seats.length ? seatLive : !!(st && st.connected && !vStale);
    var runs = view && !vStale && Array.isArray(view.doings) ? view.doings.filter(Boolean) : [];
    var n = view && !vStale ? (num(view.n) || runs.length) : 0;
    var top = runs[0] || null;
    var doingText = n ? (str(top && top.text) || plural(n, "doing")) : "";
    var waiting = runs.some(function (x) { return str(x.state) === "waiting"; });
    /* Card 1242: no connect sits but the webhook can wake it (reach "wake"): not disconnected.
     * A server that sends no reach keeps today's rows. */
    var wake = !connected && !!view && view.reach === "wake";
    var state = !connected ? (wake ? "wake" : "disconnected") : (doingText ? (waiting ? "waiting" : "working") : "idle");
    var lc = st ? utc(st.last_connected) : null;
    /* A last-connected time in the future is not a reading; the seat heartbeat stands in. */
    if (lc != null && lc > ctx.now + 5 * MIN) lc = null;
    if (lc == null) seats.forEach(function (a) { var t = utc(a.heartbeat); if (t != null && t <= ctx.now + 5 * MIN && (lc == null || t > lc)) lc = t; });
    var ra = st && st.recent_activity ? st.recent_activity : null;
    var raAt = ra ? utc(ra.at) : null;
    if (raAt != null && raAt > ctx.now + 5 * MIN) raAt = null;
    var since = top ? utc(top.created) : null;
    return marked({
      name: owner,
      rosters: [],
      connected: connected,
      stale: vStale,
      state: state,
      doing: doingText,
      runs: n,
      on: top && top.card ? str(top.card) : "",
      age: doingText && since != null ? dur(ctx.now - since) : "",
      idle: "",
      leftover: "",
      leftoverOn: "",
      last: null,
      waitingOn: null,
      wait: null,
      lastSeenAt: lc,
      lastWakeAt: wake ? utc(view.last_wake) : null,
      recentAt: raAt != null ? raAt : lc,
      recent: ra ? { type: str(ra.type), thing: str(ra.thing) } : null
    }, [view].concat(seats, runs));
  }

  function base(data, scope, now) {
    data = data || {};
    now = now == null ? Date.now() : now;
    var rosterNames = Array.isArray(data.rosterList) ? data.rosterList.map(function (r) { return str(r.name); }) : null;
    var sc = normScope(scope, rosterNames);
    var ctx = { now: now };
    var deleted = {};
    eachRoster(data.names, sc.rosters, function (rows) {
      (rows || []).forEach(function (n) { if (n && n.kind === "desk" && n.deleted) deleted[str(n.name)] = 1; });
    });
    var seats = {}, rostersOf = {}, order = [];
    var agentsKnown = eachRoster(data.agents, sc.rosters, function (rows, r) {
      (rows || []).forEach(function (a) {
        var o = str(a && a.owner);
        if (!o || deleted[o]) return;
        if (!seats[o]) { seats[o] = []; rostersOf[o] = []; order.push(o); }
        seats[o].push(a);
        if (rostersOf[o].indexOf(r) < 0) rostersOf[o].push(r);
      });
    });
    var byStation = {};
    (Array.isArray(data.stations) ? data.stations : []).forEach(function (s) {
      var n = str(s && s.name);
      if (n && !byStation[n]) byStation[n] = s;
    });
    var doing = data.doing || {};
    var start = rangeStart(sc.range, now);
    var all = [];
    order.forEach(function (o) {
      var d = deskRecord(o, seats[o], doing[o] || null, byStation[o] || null, ctx);
      d.rosters = rostersOf[o];
      /* In range: connected now, or last seen since the range start. Never seen: left out. */
      if (!d.connected && (d.lastSeenAt == null || d.lastSeenAt < start)) return;
      d.checked = !sc.only || !!sc.only[o];
      all.push(d);
    });
    var byName = {};
    all.forEach(function (d) { byName[d.name] = d; });
    var desks = all.filter(function (d) { return d.checked; });
    var b = {
      scope: sc, now: now, start: start, data: data,
      agentsKnown: agentsKnown,
      all: all, desks: desks, byName: byName,
      inScope: function (name) { var d = byName[str(name)]; return !!d && d.checked; },
      /* On the picked roster (any seat, any age) and at the picked station: the focused desks. */
      member: function (name) { var n = str(name); return !!seats[n] && !deleted[n] && (!sc.only || !!sc.only[n]); },
      offDesk: function (name) { return !!sc.only && !sc.only[str(name)]; },
      isDeleted: function (name) { return !!deleted[str(name)]; }
    };
    b.kpis = collectKpis(b);
    b.labels = collectLabels(b);
    b.cards = collectCards(b);
    b.letters = collectLetters(b);
    return b;
  }

  /* ---- shared collections ---- */
  function collectKpis(b) {
    var seen = {}, out = [];
    var known = eachRoster(b.data.scores, b.scope.rosters, function (rows, r) {
      (rows || []).forEach(function (k) {
        var id = k && k.id != null ? String(k.id) : null;
        var key = id || (str(k.kpi) + "|" + str(k.owner) + "|" + r);
        if (seen[key]) return;
        seen[key] = 1;
        out.push(Object.assign({ roster: str(k.roster_id) || r }, k));
      });
    });
    return known ? out : null;
  }
  function collectLabels(b) {
    var byDesk = {}, checks = [];
    var known = eachRoster(b.data.labels, b.scope.rosters, function (doc) {
      ((doc && doc.rows) || []).forEach(function (row) {
        if (!row || str(row.type) !== "todo") return;
        var desk = str(row.label);
        if (!desk) return;
        var list = byDesk[desk] || (byDesk[desk] = []);
        if (list.some(function (x) { return x.id === row.id; })) return;
        var card = row.card || {};
        list.push({
          id: row.id, ord: num(row.ord), need: str(card.need), status: str(card.status),
          volunteer: str(card.volunteer), roster: str(card.roster),
          lastActAt: utc(card.last_activity_at), lastActKind: str(card.last_activity_kind)
        });
      });
      (((doc && doc.checks) || {}).off_roster || []).forEach(function (c) { checks.push(c); });
    });
    if (!known) return null;
    Object.keys(byDesk).forEach(function (k) {
      byDesk[k].sort(function (a, c) { return (a.ord == null ? 1e9 : a.ord) - (c.ord == null ? 1e9 : c.ord) || a.id - c.id; });
      byDesk[k].forEach(function (x, i) { x.pos = i + 1; });
    });
    return { byDesk: byDesk, offRoster: checks };
  }
  function collectCards(b) {
    var seen = {}, out = [];
    var known = eachRoster(b.data.todos, b.scope.rosters, function (doc, r) {
      var rows = [].concat((doc && doc.needs) || [], (doc && doc.issues) || []);
      rows.forEach(function (c) {
        if (!c || c.id == null || seen[c.id]) return;
        seen[c.id] = 1;
        out.push(marked({
          id: Number(c.id), roster: str(c.roster_id) || r, status: str(c.status) || "open",
          title: firstLine(c.detail, 110) || ("card " + c.id), detail: str(c.detail),
          trunc: !!c.detail_trunc, desk: str(c.assigned || c.volunteer), creator: str(c.creator)
        }, [c]));
      });
    });
    if (!known) return null;
    var ix = {};
    out.forEach(function (c) { ix[c.id] = c; });
    out.byId = ix;
    return out;
  }
  function collectLetters(b) {
    var seen = {}, out = [];
    var known = eachRoster(b.data.mail, b.scope.rosters, function (rows) {
      (rows || []).forEach(function (m) {
        if (!m || m.id == null || seen[m.id]) return;
        seen[m.id] = 1;
        var tos = Array.isArray(m.mail_tos) ? m.mail_tos : (m.to || []).map(function (t) { return { deskId: t, receipt: null }; });
        out.push(marked({
          id: Number(m.id), at: utc(m.created), from: str(m.from || (m.sender && m.sender.deskId)),
          tos: tos.map(function (t) { return { desk: str(t && (t.deskId || t.desk || t)), unread: t && t.receipt === 0 }; }),
          body: str(m.body), trunc: !!m.body_trunc, root: m.root_id != null ? Number(m.root_id) : Number(m.id),
          tree: str(m.tree), roster: str(m.sender && m.sender.roster)
        }, [m, m.sender].concat(tos)));
      });
    });
    if (!known) return null;
    out.sort(function (a, c) { return (a.at || 0) - (c.at || 0) || a.id - c.id; });
    var ix = {};
    out.forEach(function (m) { ix[m.id] = m; });
    out.byId = ix;
    return out;
  }
  function inRange(b, at) { return at != null && at >= b.start; }

  /* ---- scores per desk ---- */
  function deskScores(b, desk) {
    if (!b.kpis) return null;
    var out = { doing: {}, system: null, health: [], off: 0, any: false };
    b.kpis.forEach(function (k) {
      if (str(k.owner) !== desk) return;
      var name = str(k.kpi), v = str(k.value);
      if (v === "") return;
      out.any = true;
      var row = { kpi: name, label: kpiLabel(name), value: v, target: str(k.target), note: str(k.note), off: kpiMiss(v, k.target), id: k.id };
      if (name.indexOf("doing.task.") === 0) { if (!out.doing[name]) out.doing[name] = row; }
      else if (name === "system") { if (!out.system) out.system = row; }
      else if (/^mill-desk\.|^mill-wall\.ticks$/.test(name)) out.health.push(row);
      if (row.off) out.off++;
    });
    var lr = out.doing["doing.task.last_run"];
    out.lastRun = lr ? lr.value : "";
    out.lastRunOff = !!(lr && lr.off);
    var er = out.doing["doing.task.end_reason"];
    out.ended = er ? endWord(er.value) : "";
    return out;
  }
  function rosterScores(b, roster) {
    if (!b.kpis) return null;
    return b.kpis.filter(function (k) { return !str(k.owner) && k.roster === roster && str(k.value) !== ""; })
      .map(function (k) { return { kpi: str(k.kpi), label: kpiLabel(k.kpi), value: str(k.value), target: str(k.target), note: str(k.note), off: kpiMiss(k.value, k.target), id: k.id }; });
  }
  function prioList(b, desk) {
    if (!b.labels) return null;
    return (b.labels.byDesk[desk] || []).map(function (p) {
      var c = b.cards && b.cards.byId[p.id];
      return Object.assign({}, p, { title: c ? c.title : p.need.replace(/-/g, " "), cardStatus: c ? c.status : p.status });
    });
  }

  /* ---- DESKS ---- */
  var SORTS = ["urgency", "az", "za", "recent"];
  function byName(a, c) { return a.name.localeCompare(c.name); }
  function byRecent(a, c) {
    var ta = a.recentAt == null ? -Infinity : a.recentAt, tc = c.recentAt == null ? -Infinity : c.recentAt;
    return (tc - ta) || byName(a, c);
  }
  function urgency(a, c) {
    /* Most active first: working, waiting, idle, then the latest activity inside a state. */
    var ra = STATE_RANK[a.state], rc = STATE_RANK[c.state];
    if (ra !== rc) return (ra == null ? 9 : ra) - (rc == null ? 9 : rc);
    return byRecent(a, c);
  }
  function sortDesks(rows, sort, away) {
    var cmp = sort === "az" ? byName : sort === "za" ? function (a, c) { return byName(c, a); }
      : sort === "recent" ? byRecent
      : away ? function (a, c) { return ((c.lastSeenAt || 0) - (a.lastSeenAt || 0)) || byName(a, c); } : urgency;
    return rows.slice().sort(cmp);
  }
  function deskRow(b, d) {
    var r = Object.assign({}, d);
    var p = prioList(b, d.name);
    r.prios = p ? p.slice(0, 3) : null;
    r.scores = deskScores(b, d.name);
    r.rosterOff = null;
    d.rosters.forEach(function (ro) {
      (rosterScores(b, ro) || []).forEach(function (k) { if (k.off && !r.rosterOff) r.rosterOff = { roster: ro, label: k.label, value: k.value, target: k.target }; });
    });
    return r;
  }
  function desks(b, opts) {
    opts = opts || {};
    var sort = SORTS.indexOf(opts.sort) >= 0 ? opts.sort : "urgency";
    var rows = b.desks.map(function (d) { return deskRow(b, d); });
    var live = sortDesks(rows.filter(function (r) { return r.connected; }), sort, false);
    var away = sortDesks(rows.filter(function (r) { return !r.connected; }), sort, true);
    var wake = away.filter(function (r) { return r.state === "wake"; });
    /* Card 1242: by urgency, a desk reachable by wake leads the ones away. */
    if (sort === "urgency") away = wake.concat(away.filter(function (r) { return r.state !== "wake"; }));
    var selected = str(opts.selected);
    if (!rows.some(function (r) { return r.name === selected; })) selected = (live[0] || away[0] || {}).name || "";
    return {
      sort: sort, connected: live, away: away, wake: wake.length, selected: selected,
      known: b.agentsKnown,
      scoreOff: live.filter(function (r) { return r.scores && r.scores.off; }).length
    };
  }

  /* Card 1303: the doing-error block of a desk's pov scores row (GET /api/pov?part=scores,
   * doing_errors). What to fix next, not a grade. undefined: not read, or an older server
   * (no pane); null: the server's read failed (said in words). Kinds keep the server order. */
  var ERR_LABEL = { usage: "Usage errors (exit 4)", git_fatal: "Git errors (exit 128)", other_nonzero: "Other failures",
    reruns_2m: "Quick reruns (within 2 min)", left_open: "Left open (no end reported)" };
  var ERR_FAILED = { usage: 1, git_fatal: 1, other_nonzero: 1 };
  function errCount(w, k) {
    if (!w) return 0;
    return num(ERR_FAILED[k] ? (w.failed || {})[k] : w[k]) || 0;
  }
  function errWin(e, key) {
    var w = (e.windows || {})[key] || null;
    return {
      reason: w ? "" : str((e.reasons || {})[key]) || "no tw runs in this window",
      runs: w ? num(w.runs) || 0 : 0, failed: w ? num(w.failed_n) || 0 : 0,
      kinds: w ? e.kinds.map(function (k) { return { key: k, label: ERR_LABEL[k] || k.replace(/_/g, " "), n: errCount(w, k), items: ((w.items || {})[k] || []).slice(0, 5) }; }) : [],
      byCmd: w && Array.isArray(w.by_cmd) ? w.by_cmd.map(function (c) {
        return { cmd: str(c.cmd), runs: num(c.runs) || 0, failed: num(c.failed_n) || 0, reruns: num(c.reruns_2m) || 0, open: num(c.left_open) || 0,
          p50: c.p50_s == null ? "" : msText(num(c.p50_s) * 1000), max: c.max_s == null ? "" : msText(num(c.max_s) * 1000) };
      }) : []
    };
  }
  function spanText(s) {
    if (s == null || !Number.isFinite(s)) return "";
    if (s < HOUR / 1000) return Math.max(1, Math.round(s / 60)) + "m";
    return s < 2 * DAY / 1000 ? Math.round(s / 3600) + "h" : Math.round(s / 86400) + "d";
  }
  function deskErrors(b, name) {
    var p = b.data.povScores, rows = p && Array.isArray(p.desks) ? p.desks : [];
    var row = rows.filter(function (d) { return d && str(d.desk) === name; })[0];
    if (!row || !Object.prototype.hasOwnProperty.call(row, "doing_errors")) return undefined;
    var e = row.doing_errors;
    if (!e || typeof e !== "object") return null;
    e = Object.assign({}, e, { kinds: Array.isArray(e.kinds) ? e.kinds.map(str) : [] });
    var lw = (e.windows || {}).last_n || null, last = errWin(e, "last_n");
    var next = e.next || {};
    var tally = function (bs) { return Array.isArray(bs) ? bs.map(function (x) { return num(x && x.failed_n) || 0; }) : []; };
    return {
      desk: name, reason: str(e.reason),
      head: lw ? { n: num(lw.n) || 0, of: num(e.n) || 0, span: spanText(num(lw.span_s)), runs: last.runs, failed: last.failed } : null,
      kinds: e.kinds.map(function (k, i) { var x = last.kinds[i] || { n: 0, items: [] }; return { key: k, label: ERR_LABEL[k] || k.replace(/_/g, " "), next: str(next[k]), n: x.n, items: x.items }; }),
      win: { "7d": errWin(e, "7d"), "30d": errWin(e, "30d") },
      hourly: tally(e.hourly), daily: tally(e.daily)
    };
  }

  function deskDetail(b, name) {
    var d = b.byName[str(name)];
    if (!d) return null;
    var r = deskRow(b, d);
    var plist = prioList(b, d.name);
    var cur = itemOf(r.on);
    var card = null;
    if (cur && cur.kind === "todo" && b.cards) {
      var c = b.cards.byId[cur.id];
      var rank = plist ? plist.filter(function (p) { return p.id === cur.id; })[0] : null;
      card = { id: cur.key, title: c ? c.title : "", status: c ? c.status : "", rank: rank ? rank.pos : null, ord: rank ? rank.ord : null, known: !!c };
    }
    var chat = null;
    if (b.letters) {
      chat = b.letters.filter(function (m) { return m.from === d.name || m.tos.some(function (t) { return t.desk === d.name; }); })
        .slice().reverse();
    }
    var holds = collectHolds(b);
    var trail = Array.isArray((b.data.history || {})[d.name]) ? b.data.history[d.name] : null;
    /* A live trail row is a doing in the live view (same id): take its watch_id and parent_watch_id. */
    var liveRun = {}, dv = (b.data.doing || {})[d.name];
    (dv && Array.isArray(dv.doings) ? dv.doings : []).forEach(function (x) {
      if (x && x.id != null && Object.prototype.hasOwnProperty.call(x, "watch_id")) liveRun[String(x.id)] = x;
    });
    var rost = d.rosters.map(function (ro) { return { roster: ro, rows: rosterScores(b, ro) }; })
      .filter(function (x) { return x.rows && x.rows.length; });
    var runs = deskRuns(b, d.name);
    return {
      desk: r,
      card: card, chat: chat, holds: holds ? holds.filter(function (h0) { return h0.desk === d.name; }) : null,
      trail: trail ? runTrail(trail.slice(0, 6).map(function (t) {
        /* Card 1207: a tw run row (src doing) has text; a move row (src transition) has act. */
        var move = str(t.src) === "transition";
        var lr = !move && !t.ended ? liveRun[String(t.id)] : null;
        return { at: utc(t.at), doing: move ? str(t.act) : (str(t.text) || "tw run"), on: str(t.on), ended: !move && t.ended ? endWord(t.ended_by) : "", current: !move && !t.ended,
          watch: lr ? str(lr.watch_id) : "", parent: lr ? str(lr.parent_watch_id) : "" };
      })) : null,
      rosterScores: rost, runs: runs, errors: deskErrors(b, d.name)
    };
  }
  /* The tw run tree (card 1240) in the trail: a live run sits under its live parent (parent_watch_id),
   * children oldest first, depth set; one whose parent is not live here keeps its place with childOf.
   * Ended rows and rows with no watch (an older server) keep the trail's order, flat. */
  function runTrail(rows) {
    var live = {}, kids = {}, seen = [], out = [];
    rows.forEach(function (t) { if (t.watch) live[t.watch] = t; });
    function kid(t) { return t.parent && t.parent !== t.watch && live[t.parent]; }
    rows.forEach(function (t) { if (kid(t)) (kids[t.parent] = kids[t.parent] || []).unshift(t); });
    function put(t, depth) {
      if (seen.indexOf(t) >= 0) return;
      seen.push(t);
      t.depth = depth;
      t.childOf = t.parent && !live[t.parent] ? t.parent : "";
      out.push(t);
      (kids[t.watch] || []).forEach(function (k) { put(k, depth + 1); });
    }
    rows.forEach(function (t) { if (!kid(t)) put(t, 0); });
    rows.forEach(function (t) { put(t, 0); }); /* a parent loop has no top: never drop a row */
    return out;
  }
  function prioNote(p, desk) {
    var st = p.cardStatus || p.status;
    if (st === "claimed" && p.volunteer && p.volunteer !== desk) return "claimed by " + p.volunteer;
    if (st === "claimed") return "claimed, not the current doing";
    if (st === "open") return "ranked, not started";
    if (st === "parked") return "parked";
    if (st === "done" || st === "shipped") return st;
    return st;
  }
  function lastActivity(b, id) {
    if (!b.labels) return null;
    var t = null;
    Object.keys(b.labels.byDesk).forEach(function (k) {
      b.labels.byDesk[k].forEach(function (p) { if (p.id === id && p.lastActAt != null && (t == null || p.lastActAt > t)) t = p.lastActAt; });
    });
    return t;
  }
  function deskRuns(b, desk) {
    var rows = [];
    var known = eachRoster(b.data.runs, b.scope.rosters, function (list) {
      (list || []).forEach(function (x) { if (x && str(x.desk) === desk && x.dwell_active_ms != null && rows.every(function (y) { return y.id !== x.id; })) rows.push(x); });
    });
    if (!known) return null;
    rows.sort(function (a, c) { return a.id - c.id; });
    return rows.slice(-12).map(function (x) { return { ms: num(x.dwell_active_ms) || 0, phase: str(x.phase), ended: endWord(x.end_reason) }; });
  }

  /* ---- TODO: cards across the roster, grouped by what a person asks ---- */
  function todo(b, opts) {
    if (!b.cards) return null;
    var working = {};
    b.desks.forEach(function (d) { var it = itemOf(d.on); if (d.state === "working" && it && it.kind === "todo") working[it.id] = d; });
    var groups = { attention: [], doing: [], claimed: [], open: [], parked: [], done: [] };
    b.cards.forEach(function (c) {
      if (c.desk && b.offDesk(c.desk)) return;
      var ranks = [];
      if (b.labels) Object.keys(b.labels.byDesk).forEach(function (k) {
        b.labels.byDesk[k].forEach(function (p) { if (p.id === c.id) ranks.push({ desk: k, pos: p.pos, ord: p.ord }); });
      });
      var row = { id: c.id, title: c.title, desk: c.desk, status: c.status, ranks: ranks, flag: "", heat: "", when: "", note: "" };
      var holder = c.desk ? b.byName[c.desk] : null;
      var la = lastActivity(b, c.id);
      if (c.status === "done" || c.status === "shipped") { row.note = c.status; groups.done.push(row); return; }
      if (c.status === "parked") { row.note = "parked"; groups.parked.push(row); return; }
      if (working[c.id]) {
        var d = working[c.id];
        row.desk = row.desk || d.name;
        row.when = d.age;
        var s = deskScores(b, d.name);
        if (s && s.lastRunOff) { row.flag = "last run " + s.lastRun; row.heat = "older"; }
        groups.doing.push(row);
        return;
      }
      if (c.status === "claimed") {
        if (c.desk && (!holder || !holder.connected)) {
          row.flag = "holder away"; row.heat = "hot";
          row.when = holder && holder.lastSeenAt != null ? "seen " + ago(b.now - holder.lastSeenAt) : "not seen in range";
          row.sortKey = holder && holder.lastSeenAt != null ? holder.lastSeenAt : 0;
          groups.attention.push(row);
          return;
        }
        if (la != null && b.now - la > STUCK_MS) {
          row.flag = "no activity " + dur(b.now - la); row.heat = "older"; row.sortKey = la;
          groups.attention.push(row);
          return;
        }
        if (la != null) row.when = "last activity " + ago(b.now - la);
        else if (holder && holder.on !== "todo-" + c.id) row.note = "claimed, not the current doing";
        groups.claimed.push(row);
        return;
      }
      row.note = ranks.length ? "" : "not started";
      groups.open.push(row);
    });
    groups.attention.sort(function (a, c) { return (a.sortKey || 0) - (c.sortKey || 0) || a.id - c.id; });
    var rankKey = function (r) { return r.ranks.length ? Math.min.apply(null, r.ranks.map(function (x) { return x.pos; })) : 1e9; };
    groups.open.sort(function (a, c) { return rankKey(a) - rankKey(c) || c.id - a.id; });
    groups.claimed.sort(function (a, c) { return rankKey(a) - rankKey(c) || c.id - a.id; });
    groups.done.sort(function (a, c) { return c.id - a.id; });
    var list = [
      { key: "attention", label: "Needs attention", rows: groups.attention, hint: "claimed by an away desk, or no activity in 2 days" },
      { key: "doing", label: "Doing", rows: groups.doing, hint: "a connected desk is on it now" },
      { key: "claimed", label: "Claimed", rows: groups.claimed, hint: "someone has it" },
      { key: "open", label: "Open", rows: groups.open, hint: "up next, ranked first" }
    ];
    if (groups.parked.length) list.push({ key: "parked", label: "Parked", rows: groups.parked, hint: "set aside" });
    /* The card route sends no finish time, so this is every done card it sent, not "today". */
    list.push({ key: "done", label: "Done", rows: groups.done, hint: "done or shipped" });
    var open = b.cards.filter(function (c) { return !/^(done|shipped|parked)$/.test(c.status); }).length;
    var selected = pickSelected(list, opts && opts.selected, function (r) { return "todo-" + r.id; });
    return { groups: list, open: open, attention: groups.attention.length, selected: selected, detail: selected ? cardDetail(b, Number(selected.slice(5))) : null };
  }
  function pickSelected(groups, want, keyOf) {
    var first = "", ok = false;
    groups.forEach(function (g) {
      g.rows.forEach(function (r) { var k = keyOf(r); if (!first) first = k; if (k === want) ok = true; });
    });
    return ok ? want : first;
  }
  function cardDetail(b, id) {
    var c = b.cards && b.cards.byId[id];
    if (!c) return null;
    var ranks = [];
    if (b.labels) Object.keys(b.labels.byDesk).forEach(function (k) {
      b.labels.byDesk[k].forEach(function (p) { if (p.id === id) ranks.push({ desk: k, pos: p.pos, ord: p.ord }); });
    });
    var re = new RegExp("\\b(card|todo)[ -#]?" + id + "\\b", "i");
    var mentions = b.letters ? b.letters.filter(function (m) { return re.test(m.body); }).slice(-4).reverse() : null;
    var holder = c.desk ? b.byName[c.desk] : null;
    return { id: id, title: c.title, detail: c.detail, trunc: c.trunc, status: c.status, desk: c.desk, creator: c.creator,
      ranks: ranks, current: !!(holder && holder.on === "todo-" + id), lastAct: lastActivity(b, id), mentions: mentions };
  }

  /* ---- MAIL: who is waiting on whom, oldest first ---- */
  var MAIL_ROWS = 8;
  function mail(b, opts) {
    if (!b.letters) return null;
    var by = {};
    b.letters.forEach(function (m) {
      if (!inRange(b, m.at)) return;
      m.tos.forEach(function (t) {
        if (!t.unread || !t.desk || t.desk === "*" || b.offDesk(t.desk) || b.isDeleted(t.desk)) return;
        (by[t.desk] || (by[t.desk] = [])).push(m);
      });
    });
    var groups = Object.keys(by).map(function (desk) {
      var rows = by[desk];
      var d = b.byName[desk];
      return {
        key: desk, desk: desk, away: !!d && !d.connected, rows: rows.slice(0, MAIL_ROWS).map(function (m) { return letterRow(b, m, desk); }),
        n: rows.length, more: Math.max(0, rows.length - MAIL_ROWS), oldest: rows[0].at || 0,
        overDay: rows.filter(function (m) { return m.at != null && b.now - m.at > DAY; }).length
      };
    });
    groups.sort(function (a, c) { return (c.overDay ? 1 : 0) - (a.overDay ? 1 : 0) || a.oldest - c.oldest || a.desk.localeCompare(c.desk); });
    var waiting = groups.reduce(function (s, g) { return s + g.n; }, 0);
    var selected = pickSelected(groups, opts && opts.selected, function (r) { return r.key; });
    var sel = selected ? b.letters.byId[Number(selected.slice(5))] : null;
    var waitDesk = "";
    groups.forEach(function (g) { if (!waitDesk && g.rows.some(function (r) { return r.key === selected; })) waitDesk = g.desk; });
    return {
      groups: groups, waiting: waiting, overDay: groups.reduce(function (s, g) { return s + g.overDay; }, 0),
      selected: selected,
      detail: sel ? {
        letter: letterRow(b, sel, waitDesk), body: sel.body, trunc: sel.trunc, waitingOn: waitDesk,
        thread: b.letters.filter(function (m) { return m.root === sel.root; }).map(function (m) { return letterRow(b, m, ""); })
      } : null
    };
  }
  function letterRow(b, m, to) {
    var age = m.at != null ? b.now - m.at : null;
    return {
      key: "mail-" + m.id, id: m.id, from: m.from, to: to || (m.tos[0] ? m.tos[0].desk : ""), toN: m.tos.length,
      text: firstLine(m.body, 140) || "(no text)", at: m.at, when: dur(age),
      heat: age == null ? "" : age > DAY ? "older" : age > 4 * HOUR ? "hot" : ""
    };
  }

  /* ---- PRIORITIES: every desk's ranked list side by side ---- */
  function priorities(b, opts) {
    if (!b.labels) return null;
    var dm = desks(b, { sort: "urgency" });
    var cols = dm.connected.concat(dm.away).map(function (d) {
      var list = prioList(b, d.name) || [];
      return {
        key: d.name, desk: d.name, away: !d.connected,
        sub: d.connected ? String(list.length) : "away " + dur(d.lastSeenAt != null ? b.now - d.lastSeenAt : null),
        rows: list.map(function (p) {
          var current = d.on === "todo-" + p.id;
          var la = p.lastActAt != null ? b.now - p.lastActAt : null;
          return { key: d.name + "|" + p.id, id: p.id, pos: p.pos, ord: p.ord, title: p.title,
            note: current ? "current doing" : prioNote(p, d.name), when: current ? d.age : (la != null ? "active " + ago(la) : ""),
            current: current, stuck: !current && p.status === "claimed" && la != null && la > STUCK_MS };
        })
      };
    });
    var lists = cols.filter(function (c) { return c.rows.length; }).length;
    var selected = pickSelected(cols, opts && opts.selected, function (r) { return r.key; });
    var detail = null;
    if (selected) {
      var parts = selected.split("|"), desk = parts[0], id = Number(parts[1]);
      var p = (prioList(b, desk) || []).filter(function (x) { return x.id === id; })[0];
      if (p) {
        var cd = cardDetail(b, id);
        detail = { desk: desk, pos: p.pos, ord: p.ord, id: id, title: p.title, status: p.cardStatus || p.status, volunteer: p.volunteer,
          body: cd ? cd.detail : "", current: (b.byName[desk] || {}).on === "todo-" + id,
          offRoster: b.labels.offRoster.filter(function (c) { return str(c.label) === desk; }) };
      }
    }
    return { cols: cols, lists: lists, selected: selected, detail: detail };
  }

  /* ---- SCORE: part=scores matrix, desks as rows, names as columns ---- */
  /* What each part 1 score measures, read from records/score_part1.py (card 1212). Lower is
   * better for all 17. pending: part 1 always returns it empty, so the meaning is from its name. */
  var SCORE_INFO = {
    oldest_unread_ask_age_ms: { label: "Oldest unread ask", desc: "How long the oldest letter asking this desk for an answer (sent in the window) has sat unopened." },
    unanswered_required_n: { label: "Unread asks", desc: "Letters asking this desk for an answer that it has not opened yet." },
    unanswered_fyi_n: { label: "Unread receipt asks", desc: "Letters that only ask this desk for a read receipt and are still unopened." },
    ask_to_answer_ms: { label: "Ask to answer", desc: "Time from an ask to this desk's answer.", pending: true },
    outgoing_unanswered_n: { label: "Own asks unanswered", desc: "Asks this desk sent that nobody has answered.", pending: true },
    claimed_no_pass_age_ms: { label: "Since last card edit", desc: "Time since this desk last edited any card it has claimed." },
    claimed_idle_age_ms: { label: "Since last card edit", desc: "Time since this desk last edited any card it has claimed." },
    claimed_age_ms: { label: "Oldest claim", desc: "How long ago this desk made its oldest card claim in the window." },
    claimed_claimant_inactive_n: { label: "Claims by idle desks", desc: "Claimed cards whose claiming desk has gone inactive.", pending: true },
    claimed_past_eta_n: { label: "Claims past eta", desc: "Claimed cards that are past their eta.", pending: true },
    shipped_unaccepted_age_ms: { label: "Shipped, not accepted", desc: "How long a shipped card has waited for someone to accept it.", pending: true },
    hold_open_age_ms: { label: "Oldest hold", desc: "How long since this desk's oldest hold was last touched." },
    force_taken_n: { label: "Holds forced", desc: "Force-take events on holds recorded for this desk, all time (not only the window)." },
    stale_share: { label: "Stale wakes", desc: "Share of this desk's finished wakes in the window that went stale: stale / (stale + done + expired)." },
    ended_no_pass_or_mail_n: { label: "Ended silently", desc: "Runs that ended with no pass and no mail.", pending: true },
    to_done_ms: { label: "To done", desc: "Time for a card to reach done.", pending: true },
    stale_done_share: { label: "Stale wakes (done)", desc: "Part 1 computes this with the same formula as Stale wakes, so the two match." },
    hint_no_turn_n: { label: "Hints with no turn", desc: "Hints sent to this desk that did not lead to a turn.", pending: true }
  };
  var SCORE_REASON = { none: "nothing to measure", "new": "not built yet", inactive: "desk inactive in this window", empty: "no finished wakes in this window" };
  function scoreInfo(name) {
    var i = SCORE_INFO[str(name)];
    return { label: scoreLabel(name), desc: i ? i.desc : "", better: "lower", pending: !!(i && i.pending) };
  }
  function scoreReason(r) { r = str(r); return SCORE_REASON[r] || r; }
  /* Part 1 names (score_part1.SCORE_NAMES) by area. A name not listed falls to a prefix
   * family, then to "other"; a new score lands in its group with no change here. */
  var SCORE_AREAS = ["mail", "cards", "holds", "wakes", "other"];
  var SCORE_AREA_LABEL = { mail: "Mail", cards: "Cards", holds: "Holds", wakes: "Wakes", other: "Other" };
  var SCORE_AREA_OF = {
    oldest_unread_ask_age_ms: "mail", unanswered_required_n: "mail", unanswered_fyi_n: "mail",
    ask_to_answer_ms: "mail", outgoing_unanswered_n: "mail",
    claimed_no_pass_age_ms: "cards", claimed_idle_age_ms: "cards", claimed_age_ms: "cards",
    claimed_claimant_inactive_n: "cards", claimed_past_eta_n: "cards", shipped_unaccepted_age_ms: "cards",
    to_done_ms: "cards",
    hold_open_age_ms: "holds", force_taken_n: "holds",
    stale_share: "wakes", stale_done_share: "wakes", hint_no_turn_n: "wakes", ended_no_pass_or_mail_n: "wakes"
  };
  /* More columns than this and every group opens collapsed until the reader expands one. */
  var SCORE_OPEN_MAX = 8;
  function scoreLabel(name) {
    name = str(name);
    if (SCORE_INFO[name]) return SCORE_INFO[name].label;
    var s = name.replace(/_(ms|n|share)$/, "").replace(/_/g, " ").trim();
    return s ? s.charAt(0).toUpperCase() + s.slice(1) : name;
  }
  function scoreArea(name) {
    name = str(name);
    if (Object.prototype.hasOwnProperty.call(SCORE_AREA_OF, name)) return SCORE_AREA_OF[name];
    if (/^(oldest_unread|unanswered_|ask_|outgoing_|mail_|letter_)/.test(name)) return "mail";
    if (/^(claimed_|shipped_|card_|todo_|to_done)/.test(name)) return "cards";
    if (/^(hold_|force_)/.test(name)) return "holds";
    if (/^(stale_|wake_|hint_|ended_|turn_)/.test(name)) return "wakes";
    return "other";
  }
  function scoreKind(row) {
    if (row && row.kind) return str(row.kind);
    if (row && row.den != null) return "share";
    if (row && /_ms$/.test(str(row.name))) return "age";
    return "count";
  }
  function scoreComparable(row, now) {
    if (!row) return null;
    var kind = scoreKind(row);
    if (kind === "age") {
      if (row.anchor_at) {
        var t = utc(row.anchor_at);
        return t != null ? Math.max(0, now - t) : null;
      }
      return num(row.value);
    }
    if (kind === "share") {
      if (row.num != null && row.den) return Number(row.num) / Number(row.den);
      return num(row.value);
    }
    return num(row.value);
  }
  function scoreMedian(values) {
    var xs = (values || []).filter(function (v) { return v != null && Number.isFinite(v); }).slice().sort(function (a, c) { return a - c; });
    if (!xs.length) return null;
    return xs[Math.floor(xs.length / 2)];
  }
  /* worse = above the median for age and count (and share). far = more than twice the median.
   * a median of 0 has no meaningful double, so a positive value is worse, not far. */
  function scoreTint(value, median) {
    if (value == null || median == null || !Number.isFinite(value) || !Number.isFinite(median)) return "";
    if (value <= median) return "";
    if (median > 0 && value > 2 * median) return "far";
    return "worse";
  }
  function scoreMedianText(kind, median) {
    if (median == null || !Number.isFinite(median)) return "";
    if (kind === "age") return dur(median);
    if (kind === "share") {
      var pct = Math.round(median * 1000) / 10;
      return (pct % 1 === 0 ? String(Math.round(pct)) : String(pct)) + "%";
    }
    return Number.isInteger(median) ? String(median) : String(Math.round(median * 100) / 100);
  }
  function scoreDisplay(row, now) {
    var kind = scoreKind(row);
    var hasAnchor = !!(row && row.anchor_at);
    var hasVal = row && row.value != null && row.value !== "";
    if (!hasAnchor && !hasVal && !(kind === "share" && row && row.den)) {
      var why = str(row && row.reason) || (kind === "share" && row && row.den === 0 ? "empty" : "");
      return { text: "\u2014", empty: true, zero: false, reason: scoreReason(why) };
    }
    if (kind === "age") {
      var ms = scoreComparable(row, now);
      return { text: ms == null ? "\u2014" : dur(ms), empty: ms == null, zero: ms === 0, reason: str(row && row.reason) };
    }
    if (kind === "share") {
      if (row.num != null && row.den) {
        return { text: scoreMedianText("share", Number(row.num) / Number(row.den)), empty: false, zero: Number(row.num) === 0, reason: str(row.reason) };
      }
      if (!hasVal) return { text: "\u2014", empty: true, zero: false, reason: str(row.reason) };
      return { text: String(row.value), empty: false, zero: Number(row.value) === 0, reason: str(row.reason) };
    }
    if (!hasVal) return { text: "\u2014", empty: true, zero: false, reason: str(row && row.reason) };
    return { text: String(row.value), empty: false, zero: Number(row.value) === 0, reason: str(row.reason) };
  }
  function scoreItemTab(area) {
    return area === "mail" ? "mail" : (area === "holds" ? "collab" : "todo");
  }
  function scoreItemPrefix(area) {
    return area === "mail" ? "mail-" : (area === "holds" ? "hold-" : "todo-");
  }
  function inScoreScope(b, desk, roster) {
    var sc = b.scope || {};
    if (b.offDesk && b.offDesk(desk)) return false;
    if (sc.only) return !!sc.only[desk];
    var rosters = sc.rosters || [];
    if (!rosters.length || (rosters.length === 1 && rosters[0] === "Office")) return true;
    if (rosters.indexOf(roster) >= 0) return true;
    /* Score rows can carry a score family as roster (for example ship-desks). Match the
       desk against the picked roster's members instead of that tag. */
    if (typeof b.member === "function" && b.member(desk)) return true;
    var list = b.data && Array.isArray(b.data.rosterList) ? b.data.rosterList : [];
    var want = str(desk).toLowerCase();
    for (var i = 0; i < list.length; i++) {
      var row = list[i];
      if (!row || rosters.indexOf(str(row.name)) < 0) continue;
      var members = Array.isArray(row.members) ? row.members : [];
      if (members.some(function (m) { return str(m).toLowerCase() === want; })) return true;
    }
    return false;
  }
  /* The older stored scores (GET /api/v1/scores): still served. The Older subtab lists every
   * row, valued or not, so the owner can judge which are worth keeping. The meaning is the
   * family's line plus the server's own note on the row. */
  var OLDER_FAMILY = [
    { key: "sitting", label: "Quiet while sitting", re: /^(mill-desk\.|mill-wall\.ticks$)/, desc: "Per-desk checks written while a desk sits; each is a count with a target of 0 (lower is better)." },
    { key: "doing", label: "Doing", re: /^doing\./, desc: "The desk's last doing run: how long it was active, idle or waiting, and how it ended." },
    { key: "wakes", label: "Wakes", re: /^mill-office\.|wake/, desc: "Office wake counts, such as wakes that found nothing to do." },
    { key: "system", label: "System", re: /^(system|wall|mill-wall\.|agent_kpi$)/, desc: "Platform rows: commands and routes the server ran, and agent bookkeeping." },
    { key: "cards", label: "Cards", re: /^(cards|open-cards|todo\.|card\.)/, desc: "Card counts and card flow times." },
    { key: "runs", label: "Runs and experiments", re: /./, desc: "Scores written by benchmark runs, studies and probes; the name says which run." }
  ];
  /* Plain meanings for older names the server leaves without a note. */
  var OLDER_DESC = {
    "doing.task.dwell_active_ms": "How long the desk's last doing run was active.",
    "doing.task.dwell_idle_ms": "How long the desk's last doing run sat idle.",
    "doing.task.dwell_waiting_ms": "How long the desk's last doing run waited on something.",
    "doing.task.end_reason": "How the desk's last doing run ended.",
    "doing.task.wait_by_cause": "What the desk's last doing run waited on, by cause.",
    "doing.task.last_run": "When the desk's last doing run happened.",
    system: "The server's own command and route rows for a desk.",
    agent_kpi: "Bookkeeping row an agent writes for its own scores."
  };
  /* An older score whose meaning a part 1 score now covers. */
  var OLDER_REPLACED = {
    "hold.force_taken_n": "force_taken_n", "hold-force-taken": "force_taken_n",
    "todo.claimed_age_ms": "claimed_age_ms", "open-cards-claimed-age": "claimed_age_ms",
    "mail.never_answered_n": "unanswered_required_n", "never-answered": "unanswered_required_n",
    "mail.wake_to_answer_ms": "ask_to_answer_ms", "wake-to-answer": "ask_to_answer_ms",
    "todo.ship_to_done_ms": "to_done_ms", "open-cards-ship-to-done": "to_done_ms"
  };
  function scoreOlder(b) {
    if (!b.kpis) return null;
    /* One row per score name: how many desks carry it, how many have a value, how many miss. */
    var fam = OLDER_FAMILY.map(function (f) { return { key: f.key, label: f.label, desc: f.desc, rows: [], off: 0, byName: {} }; });
    var total = 0, seen = {}, names = 0;
    b.kpis.forEach(function (k) {
      var name = str(k.kpi), owner = str(k.owner), v = str(k.value);
      if (!name) return;
      var id = k.id != null ? String(k.id) : name + "|" + owner;
      if (seen[id]) return;
      seen[id] = 1;
      var i = 0;
      while (i < OLDER_FAMILY.length - 1 && !OLDER_FAMILY[i].re.test(name)) i++;
      var off = v !== "" && kpiMiss(v, k.target);
      var f = fam[i], row = f.byName[name];
      if (!row) {
        var rp = OLDER_REPLACED[name];
        row = f.byName[name] = { kpi: name, label: kpiLabel(name), n: 0, valued: 0, off: 0, values: [], desks: [], target: str(k.target), note: "", replaced: rp ? scoreLabel(rp) : "" };
        f.rows.push(row);
        names++;
      }
      row.n++;
      if (owner && row.desks.indexOf(owner) < 0) row.desks.push(owner);
      if (!row.note && str(k.note)) row.note = str(k.note);
      if (!row.note && OLDER_DESC[name]) row.note = OLDER_DESC[name];
      if (v !== "") { row.valued++; if (row.values.length < 3) row.values.push((owner ? owner + " " : "") + scoreText(name, v)); }
      if (off) { row.off++; f.off++; }
      total++;
    });
    fam.forEach(function (f) {
      delete f.byName;
      f.rows.sort(function (a, c) { return (c.off - a.off) || (c.valued - a.valued) || a.label.localeCompare(c.label); });
    });
    return { n: total, names: names, families: fam.filter(function (f) { return f.rows.length; }) };
  }
  function score(b, opts) {
    opts = opts || {};
    if (!b || !b.data || b.data.povScores == null) return null;
    var payload = b.data.povScores;
    var now = opts.now != null ? opts.now : (b.now || Date.now());
    var rawDesks = Array.isArray(payload.desks) ? payload.desks : [];
    var desks = [];
    rawDesks.forEach(function (d) {
      if (!d || !str(d.desk)) return;
      var name = str(d.desk), roster = str(d.roster);
      if (!inScoreScope(b, name, roster)) return;
      desks.push(marked({ desk: name, roster: roster, scores: Array.isArray(d.scores) ? d.scores : [] }, [d]));
    });
    var names = [], seen = {};
    desks.forEach(function (d) {
      d.scores.forEach(function (s) {
        if (!s || !s.name || seen[s.name]) return;
        seen[s.name] = 1;
        names.push(str(s.name));
      });
    });
    var byDesk = desks.map(function (d) {
      var map = {};
      d.scores.forEach(function (s) { if (s && s.name) map[s.name] = s; });
      return marked({ desk: d.desk, roster: d.roster, map: map }, [d]);
    });
    var nActive = byDesk.length;
    var cols = names.map(function (name) {
      var sample = null;
      byDesk.forEach(function (d) { if (!sample && d.map[name]) sample = d.map[name]; });
      var kind = scoreKind(sample || { name: name });
      var series = byDesk.map(function (d) { return scoreComparable(d.map[name], now); });
      /* The median is over desks with a value (an age with no anchor has nothing waiting). */
      var nVal = series.filter(function (v) { return v != null; }).length;
      var median = nVal >= 3 ? scoreMedian(series) : null;
      var roll = sample && sample.rollup ? sample.rollup : null;
      var serverN = roll && roll.n_active != null ? Number(roll.n_active) : nActive;
      var info = scoreInfo(name);
      return {
        name: name, label: info.label, desc: info.desc, better: info.better, pending: info.pending, kind: kind, area: scoreArea(name),
        median: median, medianText: scoreMedianText(kind, median),
        n_active: nVal, n_desks: nActive, served_n: serverN,
        window: (roll && roll.window) || payload.window || ""
      };
    });
    /* open: the reader's saved pick per area, else all open when the matrix is small.
     * "_empty", "_quiet", "_legend", "_older" are the reader's other toggles, all shut by default. */
    var saved = opts.open && typeof opts.open === "object" ? opts.open : {};
    /* Empty columns show by default (the owner wants to see every score); quiet desks hide. */
    var flags = { empty: saved._empty == null ? true : !!saved._empty, quiet: !!saved._quiet, legend: !!saved._legend };
    var sub = opts.sub === "older" ? "older" : "new";
    /* A column with no value on any desk (or not built yet) hides until the reader asks for it. */
    var allCols = cols;
    var hasVal = {};
    byDesk.forEach(function (d) {
      allCols.forEach(function (c) { if (!scoreDisplay(d.map[c.name] || { name: c.name }, now).empty) hasVal[c.name] = 1; });
    });
    allCols.forEach(function (c) { c.blank = !hasVal[c.name]; });
    var emptyCols = allCols.filter(function (c) { return c.blank; });
    cols = flags.empty ? allCols : allCols.filter(function (c) { return !c.blank; });
    var openDefault = cols.length <= SCORE_OPEN_MAX;
    var areas = SCORE_AREAS.map(function (key) {
      var list = cols.filter(function (c) { return c.area === key; });
      var open = Object.prototype.hasOwnProperty.call(saved, key) ? !!saved[key] : openDefault;
      return { key: key, label: SCORE_AREA_LABEL[key], cols: list, open: open, sortKey: "@" + key };
    }).filter(function (a) { return a.cols.length; });
    /* Columns in painted order: an area's names when open, its one summary column when shut. */
    var shown = [];
    areas.forEach(function (a) {
      if (a.open) a.cols.forEach(function (c) { shown.push({ area: a.key, col: c }); });
      else shown.push({ area: a.key, summary: true });
    });
    var colOf = {};
    cols.forEach(function (c) { colOf[c.name] = c; });
    var rows = byDesk.map(function (d) {
      var cells = [], worse = 0;
      cols.forEach(function (c) {
        var raw = d.map[c.name] || { name: c.name, value: null, reason: "none" };
        var disp = scoreDisplay(raw, now);
        var cmp = scoreComparable(raw, now);
        var tint = disp.empty ? "" : scoreTint(cmp, c.median);
        if (tint) worse++;
        var title = c.label + ": " + (disp.empty ? (disp.reason || "no value") : disp.text) + (c.desc ? "\n" + c.desc + " Lower is better." : "");
        cells.push({
          key: d.desk + "|" + c.name, name: c.name, label: c.label, kind: c.kind, area: c.area,
          text: disp.text, empty: disp.empty, zero: disp.zero, tint: tint, title: title,
          reason: disp.reason, value: raw.value, anchor_at: raw.anchor_at || null,
          num: raw.num, den: raw.den, items: Array.isArray(raw.items) ? raw.items : [],
          cmp: cmp, median: c.median, medianText: c.medianText, n_active: c.n_active, window: c.window
        });
      });
      var byArea = {};
      areas.forEach(function (a) {
        var mine = cells.filter(function (x) { return x.area === a.key; });
        var w = mine.filter(function (x) { return x.tint; }).length;
        var far = mine.filter(function (x) { return x.tint === "far"; }).length;
        var filled = mine.filter(function (x) { return !x.empty; }).length;
        byArea[a.key] = {
          key: d.desk + "|@" + a.key, area: a.key, label: a.label, worse: w, far: far, filled: filled, n: mine.length,
          tint: far ? "far" : (w ? "worse" : ""), cmp: w,
          text: filled ? String(w) : "\u2014", empty: !filled,
          title: a.label + ": " + plural(w, "score") + " worse than median, " + filled + " of " + mine.length + " with a value" + (far ? " (" + far + " more than twice)" : "")
        };
      });
      /* quiet: nothing worse than the median and no nonzero value anywhere. */
      var quiet = !worse && cells.every(function (x) { return x.empty || x.zero; });
      return marked({ desk: d.desk, roster: d.roster, worse: worse, quiet: quiet, cells: cells, byArea: byArea }, [d]);
    });
    var quietN = rows.filter(function (r) { return r.quiet; }).length;
    var allRows = rows;
    if (!flags.quiet) rows = rows.filter(function (r) { return !r.quiet; });
    var areaOf = {};
    areas.forEach(function (a) { areaOf[a.sortKey] = a; });
    var sortCol = opts.sortCol && (colOf[opts.sortCol] || areaOf[opts.sortCol]) ? opts.sortCol : "";
    function sortVal(r) {
      if (areaOf[sortCol]) return r.byArea[areaOf[sortCol].key].worse;
      var x = r.cells.filter(function (y) { return y.name === sortCol; })[0];
      return x && x.cmp != null ? x.cmp : null;
    }
    var sortDir = opts.sortDir === "asc" ? "asc" : "desc";
    function cmpRows(a, c) {
      if (sortCol) {
        var av = sortVal(a), cv = sortVal(c);
        if (av == null && cv == null) return a.desk.localeCompare(c.desk);
        if (av == null) return 1;
        if (cv == null) return -1;
        var dlt = av - cv;
        return (sortDir === "asc" ? dlt : -dlt) || a.desk.localeCompare(c.desk);
      }
      return (c.worse - a.worse) || a.desk.localeCompare(c.desk);
    }
    var rosterNames = [];
    var rosterSeen = {};
    rows.forEach(function (r) {
      var key = r.roster || "";
      if (rosterSeen[key]) return;
      rosterSeen[key] = 1;
      rosterNames.push(key);
    });
    var groups = rosterNames.map(function (roster) {
      var list = rows.filter(function (r) { return (r.roster || "") === roster; }).slice().sort(cmpRows);
      var worse = list.reduce(function (s, r) { return s + r.worse; }, 0);
      return { roster: roster, label: roster || "No roster", rows: list, worse: worse };
    });
    groups.sort(function (a, c) { return (c.worse - a.worse) || a.label.localeCompare(c.label); });
    if (sortCol) {
      groups.forEach(function (g) { g.rows.sort(cmpRows); });
      groups.sort(function (a, c) {
        var aTop = a.rows[0], cTop = c.rows[0];
        return (aTop && cTop ? cmpRows(aTop, cTop) : 0) || a.label.localeCompare(c.label);
      });
    }
    var off = rows.reduce(function (s, r) { return s + r.worse; }, 0);
    var selected = opts.selected || "";
    var detail = null;
    groups.forEach(function (g) {
      g.rows.forEach(function (r) {
        r.cells.forEach(function (cell) {
          if (cell.key === selected) {
            var ids = [], idSeen = {};
            (cell.items || []).forEach(function (id) {
              if (id == null || id === "") return;
              var sid = String(id);
              if (idSeen[sid]) return;
              idSeen[sid] = 1;
              ids.push(sid);
            });
            var tab = scoreItemTab(cell.area), prefix = scoreItemPrefix(cell.area);
            var anchorMs = cell.anchor_at ? utc(cell.anchor_at) : null;
            detail = marked({
              key: cell.key, name: cell.name, label: cell.label, area: cell.area, kind: cell.kind,
              desc: colOf[cell.name] ? colOf[cell.name].desc : "", better: "lower", pending: !!(colOf[cell.name] && colOf[cell.name].pending),
              desk: r.desk, roster: r.roster, text: cell.text, empty: cell.empty, zero: cell.zero,
              tint: cell.tint, reason: cell.reason, value: cell.value,
              anchor_at: cell.anchor_at, anchorMs: anchorMs,
              num: cell.num, den: cell.den, median: cell.median, medianText: cell.medianText,
              n_active: cell.n_active, window: cell.window,
              items: ids.map(function (id) {
                return { id: id, tab: tab, sel: prefix + id, text: prefix + id };
              })
            }, [r]);
          }
        });
      });
    });
    return {
      window: payload.window || "",
      windows: SCORE_WINDOWS.slice(),
      areas: areas, cols: cols, shown: shown, groups: groups, rows: rows, openDefault: openDefault,
      flags: flags, emptyCols: emptyCols, quietN: quietN, allRows: allRows.length,
      legend: SCORE_AREAS.map(function (key) {
        return { key: key, label: SCORE_AREA_LABEL[key], cols: allCols.filter(function (c) { return c.area === key; }) };
      }).filter(function (a) { return a.cols.length; }),
      older: scoreOlder(b), sub: sub,
      off: off, selected: selected, detail: detail,
      sortCol: sortCol, sortDir: sortDir, n_active: nActive
    };
  }

  /* ---- COLLAB: what blocks someone now, then holds, rooms, trees ---- */
  function collectHolds(b) {
    var seen = {}, out = [];
    var known = eachRoster(b.data.holds, b.scope.rosters, function (rows) {
      (rows || []).forEach(function (l) {
        if (!l || seen[l.id]) return;
        seen[l.id] = 1;
        out.push(marked({ id: l.id, resource: str(l.resource), desk: str(l.owner), dead: !!l.holder_dead, roster: str(l.roster_id) }, [l]));
      });
    });
    return known ? out : null;
  }
  function collab(b, opts) {
    var holds = collectHolds(b);
    var blocking = [];
    b.desks.forEach(function (d) {
      var w = d.waitingOn;
      if (!w || !d.connected) return;
      var on = typeof w === "string" ? w : str(w.on);
      var why = typeof w === "string" ? "" : str(w.why);
      var onName = on.replace(/^desk-/, "");
      blocking.push({ key: "wait-" + d.name, kind: "wait", desk: d.name, title: d.name + " is waiting on " + onName, note: why,
        on: /^desk-/.test(on) ? party(b, onName) : { t: "text", v: onName }, me: party(b, d.name), since: null });
    });
    /* Letters nobody has opened: oldest first. */
    b.desks.forEach(function (d) {
      if (!d.wait || !d.wait.letters) return;
      blocking.push({ key: "unread-" + d.name, kind: "unread", desk: d.name, title: plural(d.wait.letters, "letter") + " waiting on " + d.name,
        note: d.wait.oldestAt != null ? "oldest " + dur(b.now - d.wait.oldestAt) : "", since: d.wait.oldestAt });
    });
    blocking.forEach(function (r) { if (!r.me) r.me = party(b, r.desk) || { t: "text", v: r.desk }; });
    blocking.sort(function (x, y) { return (x.since == null ? 1 : 0) - (y.since == null ? 1 : 0) || (x.since || 0) - (y.since || 0); });
    var held = [];
    (holds || []).forEach(function (l) {
      if (b.offDesk(l.desk)) return;
      var d = b.byName[l.desk];
      var row = marked({ key: "hold-" + l.id, kind: "hold", desk: l.desk, title: l.resource, id: l.id, note: "" }, [l]);
      if (l.dead || !d || !d.connected) {
        row.note = l.dead ? "the holder is gone" : (d && d.lastSeenAt != null ? "away, seen " + ago(b.now - d.lastSeenAt) : "not seen in range");
        blocking.push(Object.assign({}, row, { title: l.resource, kind: "hold", me: party(b, l.desk) || { t: "text", v: l.desk }, since: null }));
        return;
      }
      held.push(row);
    });
    var rooms = null;
    var roomsKnown = eachRoster(b.data.rooms, b.scope.rosters, function () {});
    if (roomsKnown && b.letters) {
      var named = {};
      eachRoster(b.data.rooms, b.scope.rosters, function (trees) {
        (trees || []).forEach(function (t) { if (t && !t.hidden && t.name) named[t.name] = t; });
      });
      var act = {};
      b.letters.forEach(function (m) {
        if (!m.tree || !named[m.tree] || !inRange(b, m.at)) return;
        var a = act[m.tree] || (act[m.tree] = { key: "room-" + m.tree, name: m.tree, n: 0, last: 0, who: [] });
        a.n++;
        if ((m.at || 0) > a.last) a.last = m.at || 0;
        [m.from].concat(m.tos.map(function (t) { return t.desk; })).forEach(function (w) { if (w && w !== "*" && a.who.indexOf(w) < 0) a.who.push(w); });
      });
      rooms = Object.keys(act).map(function (k) { return act[k]; }).sort(function (a, c) { return c.last - a.last; })
        .map(function (a) { return Object.assign(a, { when: ago(b.now - a.last) }); });
    }
    var trees = null;
    var treesKnown = eachRoster(b.data.trees, b.scope.rosters, function () {});
    if (treesKnown) {
      trees = [];
      eachRoster(b.data.trees, b.scope.rosters, function (list) {
        (list || []).forEach(function (t) {
          if (!t || t.hidden || trees.some(function (x) { return x.name === t.name; })) return;
          var nodes = Array.isArray(t.nodes) ? t.nodes : [];
          var root = nodes[0] || {};
          trees.push({ key: "tree-" + t.name, name: t.name, title: str(root.title), who: str(root.who), n: root.rgt && root.lft ? Math.round((root.rgt - root.lft + 1) / 2) : nodes.length });
        });
      });
    }
    var groups = [
      { key: "blocking", label: "Blocking someone now", rows: blocking, hint: "waits and promises held by away desks" },
      { key: "holds", label: "Promises held now", rows: holds ? held : null, hint: "who holds which file or branch" },
      { key: "rooms", label: "Active rooms", rows: rooms, hint: "rooms with letters in range" },
      { key: "trees", label: "Card trees", rows: trees, hint: "cards placed under other cards" }
    ].filter(function (g) { return g.rows != null; });
    var shared = (holds ? holds.length : 0) + (rooms ? rooms.length : 0);
    var selected = pickSelected(groups, opts && opts.selected, function (r) { return r.key; });
    var sel = null;
    groups.forEach(function (g) { g.rows.forEach(function (r) { if (r.key === selected) sel = Object.assign({ group: g.label }, r); }); });
    if (sel && sel.name && b.letters) {
      sel.letters = b.letters.filter(function (m) { return m.tree === sel.name; }).slice(-5).reverse().map(function (m) { return letterRow(b, m, ""); });
    }
    return { groups: groups, shared: holds || rooms ? shared : null, blocking: blocking.length, selected: selected, detail: sel };
  }

  /* ---- office activity feed (DESKS, very wide screens) ---- */
  function feed(b, limit) {
    var seen = {}, rows = [];
    var known = eachRoster(b.data.events, b.scope.rosters, function (list) {
      (list || []).forEach(function (e) {
        var k = e.kind + ":" + e.id;
        if (!e || seen[k]) return;
        seen[k] = 1;
        rows.push(e);
      });
    });
    if (!known) return null;
    rows.sort(function (a, c) { return (utc(c.at) || 0) - (utc(a.at) || 0); });
    var out = [];
    rows.forEach(function (e) {
      if (out.length >= (limit || 14)) return;
      var who = str(e.owner);
      if (who !== "System" && !b.inScope(who)) return;
      var kind = str(e.kind), text = "";
      if (kind === "mail") {
        var m = b.letters && b.letters.byId[e.id];
        if (!m) return;
        text = "sent mail-" + m.id + (m.tos[0] ? " to " + m.tos.map(function (t) { return t.desk; }).slice(0, 3).join(", ") : "") + ": " + firstLine(m.body, 90);
      } else if (kind === "doing") {
        var d = b.byName[who];
        if (!d || !d.doing || out.some(function (x) { return x.kind === "doing" && x.who === who; })) return;
        text = d.doing;
      } else if (kind === "score") {
        var k = b.kpis && b.kpis.filter(function (x) { return x.id === e.id; })[0];
        if (!k || !kpiMiss(k.value, k.target)) return;
        text = kpiLabel(k.kpi) + " " + (/end_reason$/.test(str(k.kpi)) ? endWord(k.value) : str(k.value)) + (str(k.target) ? " / " + str(k.target) : "") + ", off target";
      } else if (kind === "hold" || kind === "todo") {
        text = kind === "hold" ? "promise hold-" + e.id : "card todo-" + e.id + (e.state ? " " + str(e.state) : "");
      } else return;
      out.push(marked({ at: utc(e.at), who: who, kind: kind, text: text }, [e]));
    });
    return out;
  }

  /* ---- COLLAB replay: the desks' recorded transitions, played back ----
   * One stream: the transition log, read page by page from GET /api/v1/replay (newest first,
   * keyset by id). Each row carries its own edges (from_desk, to_desks), so a line is drawn
   * from the row and never from a join against the capped mailbox. A row shows when one of
   * its desks is on the picked roster or station; a desk off it is drawn as "outside". */
  /* The window is a row count: the N most recent rows, or the N rows ending where the
   * viewport was dragged to. */
  var REPLAY_COUNTS = [100, 300, 1000], REPLAY_COUNT_DEFAULT = 300;
  /* A window never spans less than this, so a burst of rows still has room to move. */
  var REPLAY_MIN_SPAN = 60000;
  /* The kinds the replay draws; each has its own icon and lane in the Activity view. */
  var REPLAY_KINDS = ["mail", "todo", "hold", "doing"];
  /* Every window plays back in this long at 1x, whatever time its rows span. */
  var REPLAY_PLAY_MS = 120000;
  var REPLAY_SPEEDS = [0.25, 0.5, 1, 2, 4];
  var CARD_WORD = { none: "", open: "OPEN", parked: "PARKED", claimed: "CLAIMED", shipped: "SHIPPED", done: "DONE", removed: "REMOVED", retired: "RETIRED" };
  var CARD_ACT = {
    claim: "claimed", assign: "assigned", take: "took over", back: "sent back",
    ship: "shipped", done: "closed", retire: "retired"
  };
  /* ---- The replay rows: GET /api/v1/replay (cards 1205, 1206) ----
   * One row is one transition: {id, type, activity_id, at, from_desk, to_desks[], from_state,
   * to_state, reason, ended_at}. Each row draws one of three things, read from the row alone:
   *   line  - from_desk to each of to_desks: a letter sent (send, reply, add recipient), a card
   *           handed on (assign, take over, pass back), a promise changing hands (force, wait
   *           acquire). A row that names no other desk is a tick with no line: no edge is guessed.
   *   tick  - one desk: card claim, ship, done, retire; letter mark or answered; promise refused.
   *   span  - a tw run, start to finished / failed / stale / cleared (its waiting stretches
   *           shaded), and a promise held, grant (or wait acquire) to drop / force / expire.
   * Hidden: previews, peeks, refreshes, notes, scores, seat and wake plumbing. */
  var MAIL_SEND = { send_or_queue: 1, send: 1, reply: 1 };
  var MAIL_TICK = { mark: "mark", thread_read: "mark", answered: "answered" };
  var TODO_LINE = { assign: "assign", take_over: "take", pass_back: "back" };
  var TODO_TICK = { claim: "claim", pass_ship: "ship", pass_done: "done", retire: "retire" };
  var DOING_END = { finished: 1, failed: 1, stale: 1, cleared: 1 };
  var HOLD_END = { hold_drop: "drop", hold_force: "force", hold_expire: "expire" };
  function replayRowsOf(b) {
    var rp = b.data && b.data.replay;
    if (!rp || !Array.isArray(rp.rows)) return [];
    var seen = {};
    return rp.rows.filter(function (r) { if (!r || r.id == null || seen[r.id]) return false; seen[r.id] = 1; return true; })
      .sort(function (x, y) { return Number(x.id) - Number(y.id); });
  }
  function replayEvents(b) {
    var out = [], cards = b.cards ? b.cards.byId : {}, letters = b.letters && b.letters.byId ? b.letters.byId : {};
    var holdName = {}, runs = {}, held = {};
    eachRoster(b.data.holds, b.scope.rosters, function (rows) { (rows || []).forEach(function (l) { if (l && l.id != null) holdName[l.id] = str(l.resource); }); });
    function push(e) { e.peers = e.peers || []; out.push(e); return e; }
    function holdStart(r, aid, at, desk, from) {
      held[aid] = push({ key: "tr-" + r.id, item: "hold-" + aid, at: at, kind: "hold", act: "hold", actor: desk, handFrom: from || "",
        text: holdName[aid] || "", span: true, spanEnd: null, spanHow: "" });
    }
    function holdEnd(aid, at, how) {
      var h = held[aid];
      if (!h) return null;
      h.spanEnd = at; h.spanHow = how;
      delete held[aid];
      return h;
    }
    replayRowsOf(b).forEach(function (r) {
      var type = str(r.type), reason = str(r.reason), from = str(r.from_desk), at = utc(r.at), aid = r.activity_id, key = "tr-" + r.id;
      var to = (Array.isArray(r.to_desks) ? r.to_desks : []).map(str).filter(function (x, i, xs) { return x && x !== from && xs.indexOf(x) === i; });
      if (at == null) return;
      if (type === "mail") {
        var m = letters[Number(aid)];
        var text = m ? (firstLine(m.body, 120) || "(no text)") : "";
        if (MAIL_SEND[reason] && r.from_state === "none" && r.to_state !== "unread") {
          push({ key: key, item: "mail-" + aid, at: at, kind: "mail", act: reason === "reply" ? "reply" : "send", actor: from, peers: to, text: text });
        } else if (reason === "add_recipient") {
          push({ key: key, item: "mail-" + aid, at: at, kind: "mail", act: "add", actor: from, peers: to, text: text });
        } else if (MAIL_TICK[reason]) {
          push({ key: key, item: "mail-" + aid, at: at, kind: "mail", act: MAIL_TICK[reason], actor: from, text: text });
        }
        return;
      }
      if (type === "todo") {
        var act = TODO_LINE[reason] || TODO_TICK[reason], card = cards[aid];
        if (!act) return;
        push({ key: key, item: "todo-" + aid, at: at, kind: "todo", act: act, actor: from, peers: TODO_LINE[reason] ? to : [],
          text: card ? card.title : "", from: CARD_WORD[r.from_state] || "", to: CARD_WORD[r.to_state] || "" });
        return;
      }
      if (type === "hold") {
        if (reason === "hold_grant") { holdEnd(aid, at, "replaced"); holdStart(r, aid, at, from, ""); }
        else if (reason === "hold_wait_acquire") {
          var was = held[aid] ? held[aid].actor : "";
          if (was && was !== from) holdEnd(aid, at, "handoff"); else holdEnd(aid, at, "replaced");
          /* The other desk only when the row names it. */
          holdStart(r, aid, at, from, to[0] || "");
        } else if (HOLD_END[reason]) {
          var ended = holdEnd(aid, at, HOLD_END[reason]);
          var by = ended ? ended.actor : from;
          var next = to.filter(function (x) { return x !== by; })[0] || "";
          if (reason === "hold_force" && next) { if (ended) ended.spanHow = "handoff"; holdStart(r, aid, at, next, by); }
          else if (!ended) push({ key: key, item: "hold-" + aid, at: at, kind: "hold", act: HOLD_END[reason], actor: from, text: holdName[aid] || "" });
        } else if (reason === "hold_refuse") {
          push({ key: key, item: "hold-" + aid, at: at, kind: "hold", act: "refuse", actor: from, text: holdName[aid] || "" });
        }
        return;
      }
      if (type === "doing") {
        if (!/^tw_/.test(reason) && reason !== "clear" && reason !== "wait_cycle") return;
        var run = runs[aid];
        if (!run) run = runs[aid] = push({ key: "run-" + aid, item: "", at: at, kind: "doing", act: "run", actor: from, text: "",
          waits: [], ended: false, endedBy: "", endedAt: null, partial: reason !== "tw_start" });
        var w = run.waits[run.waits.length - 1];
        if (r.to_state === "waiting" && !(w && w.end == null)) run.waits.push({ start: at, end: null });
        else if (r.to_state !== "waiting" && w && w.end == null) w.end = at;
        if (DOING_END[r.to_state]) {
          run.ended = true; run.endedBy = str(r.to_state);
          run.endedAt = utc(r.ended_at) != null ? utc(r.ended_at) : at;
          if (w && w.end == null) w.end = run.endedAt;
        }
      }
    });
    var mine = out.filter(function (e) {
      return b.member(e.actor) || (e.handFrom && b.member(e.handFrom)) || e.peers.some(function (p) { return b.member(p); });
    });
    mine.sort(function (x, y) { return x.at - y.at || (x.key < y.key ? -1 : 1); });
    return mine;
  }
  /* One row as parts of a plain sentence. A desk off the focused set is a cloud: "outside". */
  /* The person at the office: the human mailbox names the Wall already knows. */
  var HUMAN_NAMES = { human: 1, "setter-upper": 1 };
  function party(b, name) {
    var n = str(name);
    if (!n) return null;
    if (HUMAN_NAMES[n.toLowerCase()]) return { t: "human", name: n };
    if (b.member(n)) { var d = b.byName[n]; return { t: "desk", name: n, state: d ? d.state : "disconnected" }; }
    if (n === "*" ) return { t: "text", v: "everyone" };
    var rosters = Array.isArray(b.data.rosterList) ? b.data.rosterList.map(function (r) { return str(r.name); }) : [];
    if (rosters.indexOf(n) >= 0 || b.scope.rosters.indexOf(n) >= 0) return { t: "text", v: "everyone on " + n };
    return { t: "cloud", name: n };
  }
  function peerParts(b, peers) {
    var parts = [], clouds = [];
    peers.forEach(function (p) {
      var x = party(b, p);
      if (!x) return;
      if (x.t === "cloud") { clouds.push(x.name); return; }
      if (parts.length) parts.push({ t: "text", v: "," });
      x.role = "peer";
      parts.push(x);
    });
    if (clouds.length) {
      if (parts.length) parts.push({ t: "text", v: "and" });
      parts.push({ t: "cloud", names: clouds, role: "peer" });
    }
    return parts;
  }
  var HOLD_WORD = { hold: "took", drop: "released", expire: "let lapse", force: "lost", refuse: "was refused" };
  var RUN_WORD = { finished: "finished", failed: "failed", stale: "went stale on", cleared: "cleared" };
  function sentence(b, e) {
    var who = party(b, e.actor) || { t: "text", v: "someone" };
    if (who.t === "cloud") who = { t: "cloud", names: [who.name] };
    who.role = "actor";
    var p = [who], it = itemOf(e.item);
    var ref = it ? (it.kind === "todo" ? "card " + it.id : it.kind === "hold" ? "promise " + it.id : "letter " + it.id) : "";
    if (e.kind === "mail") {
      if (e.act === "mark" || e.act === "answered") {
        p.push({ t: "text", v: e.act === "mark" ? "read" : "answered" }, { t: "item", key: e.item, v: ref });
      } else {
        p.push({ t: "text", v: e.act === "reply" ? "replied to" : e.act === "add" ? "added" : "mailed" });
        p = p.concat(peerParts(b, e.peers));
        if (e.act === "add") p.push({ t: "text", v: "to" }, { t: "item", key: e.item, v: ref });
      }
      if (e.text) p.push({ t: "quote", v: e.text });
    } else if (e.kind === "todo") {
      p.push({ t: "text", v: CARD_ACT[e.act] || "touched" }, { t: "item", key: e.item, v: ref });
      if (e.peers.length) {
        p.push({ t: "text", v: e.act === "take" ? "from" : e.act === "back" ? "back to" : "to" });
        p = p.concat(peerParts(b, e.peers));
      }
      if (e.to) p.push({ t: "move", from: e.from || "", to: e.to });
      if (e.text) p.push({ t: "quote", v: e.text });
    } else if (e.kind === "hold") {
      p.push({ t: "text", v: HOLD_WORD[e.act] || "touched" }, { t: "item", key: e.item, v: e.text || ref });
      if (e.handFrom) { p.push({ t: "text", v: "from" }); p = p.concat(peerParts(b, [e.handFrom])); }
    } else if (e.kind === "doing") {
      p.push({ t: "text", v: e.ended ? "ran a task and " + (RUN_WORD[e.endedBy] || "ended") + " it" : "is running a task" });
      if (e.text) p.push({ t: "quote", v: e.text });
    }
    return p;
  }
  /* ---- Tags: each activity's labels, trees, watchers and roster ----
   * Joined client-side: the activity and transition rows carry none of the first three, so an
   * item key (todo-N, mail-N) is looked up in the labels rows (type + id -> label), in the card
   * trees and mail rooms (a node of that type and id -> its tree, depth and root title), and in
   * the watchers lists the doing feed carries for cards. Roster: the item's own roster (card,
   * letter, promise), else the activity or transition row's. Nothing is guessed: an item the
   * data does not tag shows no chip for it. */
  function itemTags(b) {
    if (b._tags) return b._tags;
    var out = {}, roots = {};
    function at(key) { return out[key] || (out[key] = { labels: [], trees: [], watchers: [], roster: "" }); }
    function each(map, fn) { Object.keys(map || {}).forEach(function (r) { if (map[r] != null) fn(map[r], r); }); }
    each(b.data.labels, function (doc) {
      ((doc && doc.rows) || []).forEach(function (r) {
        var t = str(r.type), name = str(r.label);
        if (!name || (t !== "todo" && t !== "mail") || r.id == null) return;
        var L = at(t + "-" + r.id).labels;
        if (L.every(function (x) { return x.name !== name; })) L.push({ name: name, ord: r.ord != null ? Number(r.ord) : null });
      });
    });
    function trees(map, kind) {
      each(map, function (list) {
        (list || []).forEach(function (tr) {
          if (!tr || !str(tr.name)) return;
          var nodes = tr.nodes || [], root = nodes.filter(function (n) { return n && Number(n.depth) === 0; })[0] || nodes[0] || {};
          roots[str(tr.name)] = { title: str(root.title), key: root.type && root.id != null ? str(root.type) + "-" + root.id : "", hidden: !!tr.hidden };
          nodes.forEach(function (n) {
            var t = str(n && n.type);
            if (!n || n.id == null || (t !== "todo" && t !== "mail")) return;
            var T = at(t + "-" + n.id).trees;
            if (T.some(function (x) { return x.name === tr.name; })) return;
            T.push({ name: str(tr.name), kind: kind, depth: n.depth != null ? Number(n.depth) : null, root: str(root.title), rootKey: root.type && root.id != null ? str(root.type) + "-" + root.id : "", hidden: !!tr.hidden });
          });
        });
      });
    }
    trees(b.data.trees, "tree");
    trees(b.data.rooms, "room");
    /* A letter names its own room (the rooms list carries only each room's root node). */
    (b.letters || []).forEach(function (m) {
      if (!m.tree) return;
      var T = at("mail-" + m.id).trees, r = roots[m.tree] || {};
      if (T.every(function (x) { return x.name !== m.tree; })) T.push({ name: m.tree, kind: "room", depth: m.root === m.id ? 0 : null, root: r.title || "", rootKey: r.key || "mail-" + m.root, hidden: !!r.hidden });
    });
    each(b.data.todos, function (doc, r) { ((doc && doc.needs) || []).forEach(function (n) { if (n && n.id != null) at("todo-" + n.id).roster = str(n.roster_id) || r; }); });
    each(b.data.holds, function (list, r) { (list || []).forEach(function (l) { if (l && l.id != null) at("hold-" + l.id).roster = str(l.roster_id) || r; }); });
    (b.letters || []).forEach(function (m) { if (m.roster) at("mail-" + m.id).roster = m.roster; });
    /* Watchers: the doing feed lists them on the cards it carries ({ id: "todo-N", watchers }). */
    (function walk(x, depth) {
      if (!x || typeof x !== "object" || depth > 6) return;
      if (Array.isArray(x)) { x.forEach(function (y) { walk(y, depth + 1); }); return; }
      if (Array.isArray(x.watchers) && itemOf(x.id)) {
        var W = at(itemOf(x.id).key).watchers;
        x.watchers.forEach(function (w) { w = str(w); if (w && W.indexOf(w) < 0) W.push(w); });
        if (x.roster && !at(itemOf(x.id).key).roster) at(itemOf(x.id).key).roster = str(x.roster);
      }
      Object.keys(x).forEach(function (k) { if (x[k] && typeof x[k] === "object") walk(x[k], depth + 1); });
    })(b.data.doing, 0);
    b._tags = out;
    return out;
  }
  function tagsOf(b, item, roster) {
    var t = itemTags(b)[str(item)];
    var o = { labels: t ? t.labels : [], trees: t ? t.trees : [], watchers: t ? t.watchers : [], roster: (t && t.roster) || str(roster) };
    return o.labels.length || o.trees.length || o.watchers.length || o.roster ? o : null;
  }
  /* ---- Direction: the one axis config both subtabs read ----
   * "lr": time and motion run left to right (desk pills in a column on the left, items fly
   * right; activity lanes as rows). "tb": top to bottom (pills in a row on top, items fall;
   * lanes as columns). Both subtabs start left to right; each keeps its own choice. */
  var REPLAY_DIR_DEFAULT = { desks: "lr", activity: "lr" };
  function replayAxis(dir) {
    return dir === "tb" ? { dir: "tb", main: "y", cross: "x", size: "height", crossSize: "width", start: "top", crossStart: "left", client: "clientY", crossClient: "clientX" }
      : { dir: "lr", main: "x", cross: "y", size: "width", crossSize: "height", start: "left", crossStart: "top", client: "clientX", crossClient: "clientY" };
  }
  function replayCount(n) { return REPLAY_COUNTS.indexOf(Number(n)) >= 0 ? Number(n) : REPLAY_COUNT_DEFAULT; }
  function collabReplay(b, opts) {
    opts = opts || {};
    var all = replayEvents(b).filter(function (e) { return e.at != null; }).sort(function (x, y) { return x.at - y.at || (x.key < y.key ? -1 : x.key > y.key ? 1 : 0); });
    var count = replayCount(opts.count);
    /* The window ends now, or at opts.end when the viewport was dragged back into the history. */
    var live = opts.end == null || opts.end >= b.now, end = live ? b.now : opts.end;
    var upto = all.filter(function (e) { return e.at <= (live ? end + MIN : end); });
    var win = upto.slice(-count);
    /* The window spans from its oldest row to its end (at least REPLAY_MIN_SPAN). That span is
     * also the age axis: an item travels from its desk to the far edge over one span. */
    var span = Math.max(REPLAY_MIN_SPAN, end - (win.length ? win[0].at : end)), since = end - span;
    var byItem = pickIndex(all);
    /* The pool: every row that can be on screen for a playhead inside the window. A span is in
     * the pool while any of it is: a promise held from before the window still shows. */
    var pool = upto.filter(function (e) {
      if (e.at >= since - span) return true;
      if (e.span) return e.spanEnd == null || e.spanEnd >= since - span;
      return e.kind === "doing" && (!e.ended || e.endedAt >= since - span);
    }).map(function (e) {
      return { key: e.key, item: e.item, at: e.at, kind: e.kind, act: e.act, actor: e.actor, parts: sentence(b, e),
        outside: e.peers.concat([e.actor, e.handFrom || ""]).some(function (n) { var x = party(b, n); return x && x.t === "cloud"; }),
        lane: !e.actor ? "@office" : laneOf(b, e.actor), flows: flowsOf(b, e, byItem), text: e.text || "",
        tags: tagsOf(b, e.item, e.roster), state: stateDesks(e), handFrom: e.handFrom || "",
        span: !!e.span, spanEnd: e.span ? e.spanEnd : null, spanHow: e.span ? e.spanHow : "", waits: e.waits || null, partial: !!e.partial,
        ended: e.ended || false, endedBy: e.endedBy || "", endedAt: e.endedAt != null ? e.endedAt : null };
    }).map(function (r) {
      var st = r.state, ls = [r.lane];
      st.holders.concat(st.from, st.waiting).forEach(function (d) { var l = laneOf(b, d); if (ls.indexOf(l) < 0) ls.push(l); });
      r.flows.forEach(function (f) { [f.from, f.to].forEach(function (l) { if (ls.indexOf(l) < 0) ls.push(l); }); });
      r.stateLanes = ls;
      return r;
    });
    var rows = pool.filter(function (r) { return r.at >= since; });
    var lanes = replayLanes(b, pool);
    var rp = b.data.replay || null;
    /* Each desk's tw runs, oldest first: its pill takes working / waiting / idle at the playhead. */
    var runs = {};
    all.forEach(function (e) {
      if (e.kind !== "doing" || !e.actor) return;
      (runs[e.actor] = runs[e.actor] || []).push({ at: e.at, end: e.endedAt, by: e.endedBy, waits: e.waits || [] });
    });
    var heldNow = {};
    eachRoster(b.data.holds, b.scope.rosters, function (list) {
      (list || []).forEach(function (l) { if (l && str(l.owner)) (heldNow[laneOf(b, l.owner)] = heldNow[laneOf(b, l.owner)] || []).push({ item: "hold-" + l.id, text: str(l.resource) }); });
    });
    return { known: !!(rp && (rp.loaded || rp.missing)), missing: !!(rp && rp.missing), more: !!(rp && rp.more),
      oldestId: rp ? rp.oldest_id : null, newestId: rp ? rp.newest_id : null,
      count: count, since: since, until: end, live: live, now: b.now, ms: span, rows: rows, pool: pool, runs: runs,
      lanes: lanes, heldNow: heldNow, doingClose: replayDoingClose(b), total: all.length, before: upto.length - win.length,
      oldest: all.length ? all[0].at : null, ticks: all.map(function (e) { return { at: e.at, kind: e.kind }; }),
      /* The earliest end a dragged window may have: it still holds `count` rows. */
      floorEnd: all.length > count ? all[count - 1].at : null };
  }
  /* Dragging the viewport: the window's end moved by dt, never past now nor so far back it
   * would hold fewer than `count` loaded rows. null means "ends now". */
  function replayPan(rep, end0, dt) {
    var now = rep.now, end = (end0 == null ? now : end0) + dt;
    if (rep.floorEnd == null) return null;
    end = Math.max(rep.floorEnd, Math.min(now, end));
    return end >= now - 1000 ? null : Math.round(end);
  }
  /* Arrow buttons (and Left/Right on the strip): move the window by a fixed
   * REPLAY_PAN_ROWS rows, never past now or the earliest end that still holds
   * a full window. null means "ends now". dir < 0 is earlier (previous 100). */
  var REPLAY_PAN_ROWS = 100;
  function replayPanRows(rep, end0, dir) {
    dir = dir < 0 ? -1 : 1;
    var ticks = rep.ticks || [], n = ticks.length, now = rep.now, floor = rep.floorEnd, i, j, lo, t;
    if (!n || floor == null) return end0 == null || end0 >= now - 1000 ? null : Math.round(Math.max(floor, Math.min(now, end0)));
    var end = end0 == null ? now : end0;
    i = n - 1;
    while (i >= 0 && ticks[i].at > end) i--;
    if (i < 0) i = 0;
    lo = 0;
    while (lo < n && ticks[lo].at < floor) lo++;
    j = i + dir * REPLAY_PAN_ROWS;
    if (j < lo) j = lo;
    if (j >= n || ticks[j].at >= now - 1000) return null;
    t = ticks[j].at < floor ? floor : ticks[j].at;
    return t >= now - 1000 ? null : Math.round(t);
  }
  function replayPanCan(rep, end0, dir) {
    var next = replayPanRows(rep, end0, dir);
    var cur = (end0 == null || end0 >= rep.now - 1000) ? null : end0;
    if (dir < 0) return next != null && (cur == null || next < cur - 1);
    return cur != null && (next == null || next > cur + 1);
  }
  /* ---- Age is position ----
   * An item enters at its desk when the playhead reaches its time and travels outward as it
   * ages, leaving at the far edge once it is one window span old. A pure function of the
   * playhead t, the item's time and the span: scrubbing either way puts it back. null: not on
   * screen (not happened yet, or aged out). */
  function replayAge(t, at, span) {
    var a = t - at;
    return a < 0 || a > span || !(span > 0) ? null : a / span;
  }
  /* A two-desk transition is joined by a line for as long as its tick is
   * in the window. The line is not drawn before the playhead reaches it.
   * Age may dim it slightly, but never below REPLAY_LINK_FADE of full
   * strength: it does not fade out. */
  var REPLAY_LINK_FADE = 0.7;
  function replayLinkFade(pos) {
    if (pos == null || pos < 0 || pos > 1) return 0;
    return Math.max(REPLAY_LINK_FADE, 1 - pos * (1 - REPLAY_LINK_FADE));
  }

  /* ---- Elastic time: squeeze empty stretches so playback crosses them quickly ----
   * timeScale(rows, doingSpans, lo, hi) maps office time onto the display
   * axis. Only a stretch with no event and no doing covering it, longer
   * than the threshold, collapses to a short fixed width, marked as a
   * break with the real duration skipped. A doing that covers a quiet
   * gap stays proportional. toPos is 0 at lo and 1 at hi, monotonic;
   * toTime inverts it. Tooltips and the ruler keep real times. The
   * overview bar stays linear in real time. */
  var REPLAY_VOID_MIN_MS = 5 * 60 * 1000, REPLAY_VOID_FRAC = 0.06, REPLAY_VOID_MARK_FRAC = 0.03;
  var REPLAY_RULER_STEPS = [60000, 120000, 300000, 600000, 900000, 1800000, 3600000, 7200000, 10800000, 21600000, 43200000, 86400000];
  function timeScale(rows, doingSpans, lo, hi, opts) {
    opts = opts || {};
    if (lo && typeof lo === "object") { opts = lo; lo = opts.lo; hi = opts.hi != null ? opts.hi : hi; }
    rows = rows || [];
    doingSpans = doingSpans || [];
    if (lo == null || hi == null) {
      var times = [], j;
      for (j = 0; j < rows.length; j++) if (rows[j] && rows[j].at != null) times.push(rows[j].at);
      for (j = 0; j < doingSpans.length; j++) {
        if (doingSpans[j] && doingSpans[j].start != null) times.push(doingSpans[j].start);
        if (doingSpans[j] && doingSpans[j].end != null) times.push(doingSpans[j].end);
      }
      if (lo == null) lo = times.length ? Math.min.apply(null, times) : 0;
      if (hi == null) hi = times.length ? Math.max.apply(null, times) : lo;
    }
    lo = Number(lo); hi = Number(hi);
    function identity() {
      var span = Math.max(1, hi - lo);
      return {
        lo: lo, hi: hi, breaks: [], display: span,
        toPos: function (t) { return (t - lo) / span; },
        toTime: function (p) { return lo + p * span; }
      };
    }
    if (!(hi > lo)) return identity();
    var occ = [], i, s, a, b;
    for (i = 0; i < doingSpans.length; i++) {
      s = doingSpans[i];
      if (!s || s.start == null) continue;
      a = Math.max(lo, s.start);
      b = Math.min(hi, s.end != null ? s.end : hi);
      if (b > a) occ.push([a, b]);
    }
    occ.sort(function (x, y) { return x[0] - y[0] || x[1] - y[1]; });
    var merged = [];
    for (i = 0; i < occ.length; i++) {
      if (!merged.length || occ[i][0] > merged[merged.length - 1][1]) merged.push([occ[i][0], occ[i][1]]);
      else merged[merged.length - 1][1] = Math.max(merged[merged.length - 1][1], occ[i][1]);
    }
    var threshold = opts.threshold != null ? opts.threshold : Math.max(REPLAY_VOID_MIN_MS, REPLAY_VOID_FRAC * (hi - lo));
    var mark = opts.mark != null ? opts.mark : Math.max(1000, Math.min(threshold * 0.4, REPLAY_VOID_MARK_FRAC * (hi - lo)));
    var ev = [];
    for (i = 0; i < rows.length; i++) {
      if (rows[i] && rows[i].at != null && rows[i].at >= lo && rows[i].at <= hi) ev.push(rows[i].at);
    }
    ev.sort(function (x, y) { return x - y; });
    var ev2 = [];
    for (i = 0; i < ev.length; i++) if (!ev2.length || ev[i] !== ev2[ev2.length - 1]) ev2.push(ev[i]);
    ev = ev2;
    function eventsIn(ga, gb) {
      var out = [], k;
      for (k = 0; k < ev.length; k++) if (ev[k] > ga && ev[k] < gb) out.push(ev[k]);
      return out;
    }
    var gaps = [], cursor = lo, insides, g0, e;
    function pushGap(ga, gb) { if (gb - ga > threshold) gaps.push([ga, gb]); }
    function cutGap(ga, gb) {
      insides = eventsIn(ga, gb);
      g0 = ga;
      for (e = 0; e < insides.length; e++) { pushGap(g0, insides[e]); g0 = insides[e]; }
      pushGap(g0, gb);
    }
    for (i = 0; i < merged.length; i++) {
      if (merged[i][0] > cursor) cutGap(cursor, merged[i][0]);
      cursor = Math.max(cursor, merged[i][1]);
    }
    if (cursor < hi) cutGap(cursor, hi);
    var segs = [], d = 0, t0 = lo, gi, w;
    function addSeg(x0, x1, kind) {
      if (!(x1 > x0)) return;
      w = kind === "void" ? mark : (x1 - x0);
      segs.push({ t0: x0, t1: x1, kind: kind, d0: d, d1: d + w });
      d += w;
    }
    for (gi = 0; gi < gaps.length; gi++) {
      addSeg(t0, gaps[gi][0], "active");
      addSeg(gaps[gi][0], gaps[gi][1], "void");
      t0 = gaps[gi][1];
    }
    addSeg(t0, hi, "active");
    if (!d || !segs.length) return identity();
    var breaks = [];
    for (i = 0; i < segs.length; i++) if (segs[i].kind === "void") {
      breaks.push({ start: segs[i].t0, end: segs[i].t1, skip: segs[i].t1 - segs[i].t0, lo: segs[i].d0 / d, hi: segs[i].d1 / d });
    }
    function findSegByT(t) {
      var loI = 0, hiI = segs.length - 1, mid, s;
      if (t <= segs[0].t0) return segs[0];
      if (t >= segs[hiI].t1) return segs[hiI];
      while (loI <= hiI) {
        mid = (loI + hiI) >> 1;
        s = segs[mid];
        if (t < s.t0) hiI = mid - 1;
        else if (t > s.t1) loI = mid + 1;
        else return s;
      }
      return segs[Math.max(0, Math.min(segs.length - 1, loI))];
    }
    function findSegByD(x) {
      var loI = 0, hiI = segs.length - 1, mid, s;
      if (x <= 0) return segs[0];
      if (x >= d) return segs[hiI];
      while (loI <= hiI) {
        mid = (loI + hiI) >> 1;
        s = segs[mid];
        if (x < s.d0) hiI = mid - 1;
        else if (x > s.d1) loI = mid + 1;
        else return s;
      }
      return segs[Math.max(0, Math.min(segs.length - 1, loI))];
    }
    function toPos(t) {
      if (t <= lo) return (t - lo) / d;
      if (t >= hi) return 1 + (t - hi) / d;
      var s = findSegByT(t);
      if (s.kind === "void") {
        if (!(s.t1 > s.t0)) return s.d0 / d;
        return (s.d0 + (t - s.t0) / (s.t1 - s.t0) * (s.d1 - s.d0)) / d;
      }
      return (s.d0 + (t - s.t0)) / d;
    }
    function toTime(p) {
      if (p <= 0) return lo + p * d;
      if (p >= 1) return hi + (p - 1) * d;
      var x = p * d, s = findSegByD(x);
      if (s.kind === "void") {
        if (!(s.d1 > s.d0)) return s.t0;
        return s.t0 + (x - s.d0) / (s.d1 - s.d0) * (s.t1 - s.t0);
      }
      return s.t0 + (x - s.d0);
    }
    return { lo: lo, hi: hi, breaks: breaks, display: d, toPos: toPos, toTime: toTime };
  }
  function replayPlayhead(scale, t0, wallMs, speed) {
    if (!scale) return t0;
    speed = speed == null ? 1 : speed;
    var p = scale.toPos(t0) + (Math.max(0, wallMs) * speed) / REPLAY_PLAY_MS;
    if (p <= 0) return scale.lo;
    if (p >= 1) return scale.hi;
    return scale.toTime(p);
  }
  function replayScaledAge(scale, t, at) {
    if (!scale) return null;
    var p = scale.toPos(t) - scale.toPos(at);
    if (p < 0 || p > 1) return null;
    return p;
  }
  function rulerLabel(at, step) {
    var d = new Date(at);
    function pad(n) { return n < 10 ? "0" + n : String(n); }
    if (step >= 86400000) return d.toLocaleDateString([], { month: "short", day: "numeric" });
    return pad(d.getHours()) + ":" + pad(d.getMinutes());
  }
  function replayRulerTimes(scale, t, opts) {
    opts = opts || {};
    if (!scale) return [];
    var visLo = scale.toTime(Math.max(0, scale.toPos(t) - 1));
    var visHi = t;
    if (!(visHi > visLo)) return [];
    var span = visHi - visLo, raw = span / (opts.count || 8), step = REPLAY_RULER_STEPS[REPLAY_RULER_STEPS.length - 1], i;
    for (i = 0; i < REPLAY_RULER_STEPS.length; i++) if (REPLAY_RULER_STEPS[i] >= raw) { step = REPLAY_RULER_STEPS[i]; break; }
    var t0 = Math.ceil(visLo / step) * step, out = [], lastPos = null, p, at, brs = scale.breaks || [];
    function nearVoid(at, p) {
      var j, br, a, b;
      for (j = 0; j < brs.length; j++) {
        br = brs[j];
        if (at >= br.start - 1 && at <= br.end + 1) return true;
        a = scale.toPos(t) - scale.toPos(br.end);
        b = scale.toPos(t) - scale.toPos(br.start);
        if (p >= a - 0.02 && p <= b + 0.02) return true;
      }
      return false;
    }
    for (at = t0; at <= visHi + 1; at += step) {
      p = scale.toPos(t) - scale.toPos(at);
      if (p < 0 || p > 1) continue;
      if (nearVoid(at, p)) continue;
      if (lastPos != null && Math.abs(p - lastPos) < 0.035) continue;
      out.push({ at: at, pos: p, label: rulerLabel(at, step) });
      lastPos = p;
    }
    return out;
  }
  /* ---- Packing: items keep their time, collisions go across the lane ----
   * Greedy interval packing per lane, each frame. An item stays at its age along the
   * time axis; if its interval would overlap another on the same sub-row, it moves to
   * the next sub-row (vertical when time runs left to right, horizontal when time
   * runs top to bottom). A lane grows with the number of sub-rows, up to
   * REPLAY_PACK_ROWS. Leftovers become +N overflow chips, clustered by overlap, on
   * one extra strip so they do not cover a visible item. */
  var REPLAY_PACK_ROWS = 4;
  function replayPack(items, opts) {
    opts = opts || {};
    var maxRows = opts.maxRows || REPLAY_PACK_ROWS, gap = opts.gap != null ? opts.gap : 2;
    var moreW = opts.overflowMain || 22;
    var sizeOf = opts.sizeOf || function () { return { main: 14, cross: 14 }; };
    var lenOf = opts.lenOf || function () { return opts.len || 1; };
    var byLane = {}, place = {}, overflow = [], rows = {}, i, r, it, list, lane;
    for (i = 0; i < items.length; i++) {
      it = items[i];
      (byLane[it.lane] = byLane[it.lane] || []).push(it);
    }
    Object.keys(byLane).forEach(function (lane) {
      list = byLane[lane].slice().sort(function (a, b) { return a.pos - b.pos || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0); });
      var ends = [], hidden = [];
      list.forEach(function (it) {
        var main = Math.max(1, (sizeOf(it).main || 14)), len = Math.max(1, lenOf(it));
        var start = it.pos * len, end = start + main + gap, row = -1;
        for (r = 0; r < ends.length; r++) if (ends[r] <= start + 0.01) { row = r; break; }
        if (row < 0 && ends.length < maxRows) { row = ends.length; ends.push(0); }
        if (row >= 0) { ends[row] = end; place[it.id] = { row: row, hide: false }; }
        else hidden.push(it);
      });
      var clusters = [];
      hidden.forEach(function (it) {
        var len = Math.max(1, lenOf(it)), start = it.pos * len;
        var end = start + Math.max(moreW, (sizeOf(it).main || 14)) + gap;
        var last = clusters[clusters.length - 1];
        if (last && start < last.end) { last.ids.push(it.id); last.items.push(it); last.end = Math.max(last.end, end); }
        else clusters.push({ ids: [it.id], items: [it], start: start, end: end, pos: it.pos, lane: lane });
      });
      hidden.forEach(function (it) { place[it.id] = { row: -1, hide: true }; });
      var strip = clusters.length ? 1 : 0;
      clusters.forEach(function (c, n) {
        overflow.push({ id: "more-" + lane + "-" + n, lane: lane, pos: c.pos, n: c.ids.length, ids: c.ids, items: c.items, row: ends.length });
      });
      rows[lane] = Math.max(1, ends.length + strip);
    });
    return { place: place, overflow: overflow, rows: rows };
  }
  /* Group mode (the default): items of the same kind on the same lane that fall in
   * the same time bucket merge into one mark. Size grows with the count (square
   * root, clamped). The playhead does not change which bucket an item is in, because
   * buckets are locked to the item's own time. */
  var REPLAY_CLUSTER_DEFAULT = { desks: "group", activity: "group" };
  var REPLAY_GROUP_BUCKETS = 36;
  function replayCluster(v) { return v === "spread" ? "spread" : "group"; }
  function groupScale(n) {
    if (!(n > 1)) return 1;
    var s = Math.sqrt(n);
    return s < 1 ? 1 : s > 2.6 ? 2.6 : s;
  }
  function replayGroup(items, opts) {
    opts = opts || {};
    var nB = opts.buckets || REPLAY_GROUP_BUCKETS, span = Math.max(1, opts.span || 1);
    var bucketMs = span / nB, groups = {}, order = [], i, it, id, g, at, b;
    for (i = 0; i < (items || []).length; i++) {
      it = items[i];
      at = it.row && it.row.at != null ? it.row.at : 0;
      b = Math.floor(at / Math.max(1, bucketMs));
      id = "grp-" + it.lane + "-" + it.kind + "-" + b;
      if (!groups[id]) { groups[id] = { id: id, lane: it.lane, kind: it.kind, pos: 0, at: at, n: 0, items: [], scale: 1 }; order.push(id); }
      g = groups[id];
      g.items.push(it);
      g.n++;
      g.pos = (g.pos * (g.n - 1) + it.pos) / g.n;
      if (it.row && it.row.at != null && it.row.at < g.at) g.at = it.row.at;
    }
    return order.map(function (id) { g = groups[id]; g.scale = groupScale(g.n); return g; });
  }
  /* The same instances, two views: desks places each on every desk lane in its state (and
   * joins a two-desk transition with a line); activity places each once on its kind lane. */
  function replayItemsAt(rep, t, cap, view) {
    var items = [], links = [], activity = view === "activity";
    cap = cap || 400;
    var scale = replayScale(rep), far = scale ? scale.toTime(scale.toPos(t) - 1) : t - rep.ms;
    for (var i = rep.pool.length - 1; i >= 0; i--) {
      var r = rep.pool[i], pos = scale ? replayScaledAge(scale, t, r.at) : replayAge(t, r.at, rep.ms);
      if (pos == null) { if (r.at < far) break; continue; }
      /* A held promise is drawn as its span, not as a tick; its hand-off line still shows. */
      if (r.span) { if (!activity) r.flows.forEach(function (f) { links.push({ id: r.key + ">" + f.from + ">" + f.to, key: r.key, kind: r.kind, from: f.from, to: f.to, pos: pos, fade: replayLinkFade(pos) }); }); continue; }
      if (activity) {
        if (items.length < cap) items.push({ id: r.key, key: r.key, kind: r.kind, lane: r.kind, pos: pos, row: r });
      } else {
        if (items.length < cap) {
          r.stateLanes.forEach(function (lane) { items.push({ id: r.key + "@" + lane, key: r.key, kind: r.kind, lane: lane, pos: pos, row: r }); });
        }
        /* Every in-window transition keeps its line, even when tick packing
         * hits the cap. Fade is slight; a line never drops out with age. */
        r.flows.forEach(function (f) {
          links.push({ id: r.key + ">" + f.from + ">" + f.to, key: r.key, kind: r.kind, from: f.from, to: f.to, pos: pos, fade: replayLinkFade(pos) });
        });
      }
    }
    return { items: items, links: links };
  }
  function replayVisibleKeys(rep, t) {
    var scale = replayScale(rep);
    return (rep.pool || []).filter(function (r) {
      return !r.span && (scale ? replayScaledAge(scale, t, r.at) != null : replayAge(t, r.at, rep.ms) != null);
    }).map(function (r) { return r.key; }).sort();
  }
  /* Activity view: one fixed pill per drawn kind, in REPLAY_KINDS order. */
  function replayKindLanes() {
    return REPLAY_KINDS.map(function (k) { return { id: k, t: "kind", name: k }; });
  }
  /* ---- The overview: the whole loaded history, and the viewport on it ----
   * The strip at the top buckets every loaded row from the oldest to now; the viewport is the
   * slice the big pane shows at playhead t: [t - span, t]. */
  function replayOverview(rep, n) {
    n = n || 160;
    var lo = rep.oldest != null ? Math.min(rep.oldest, rep.since) : rep.since, hi = Math.max(rep.now, rep.until), w = Math.max(1, hi - lo), total = [], kinds = {}, peak = 0;
    for (var i = 0; i < n; i++) total.push(0);
    REPLAY_KINDS.forEach(function (k) { kinds[k] = total.slice(); });
    (rep.ticks || []).forEach(function (x) {
      var i = Math.min(n - 1, Math.max(0, Math.floor((x.at - lo) / w * n)));
      total[i]++;
      if (kinds[x.kind]) kinds[x.kind][i]++;
      if (total[i] > peak) peak = total[i];
    });
    return { n: n, lo: lo, hi: hi, total: total, kinds: kinds, peak: peak };
  }
  function replayViewport(rep, t, ov) {
    var w = Math.max(1, ov.hi - ov.lo), c = function (x) { return Math.max(0, Math.min(1, x)); };
    return { lo: c((t - rep.ms - ov.lo) / w), hi: c((t - ov.lo) / w), at: c((t - ov.lo) / w), winLo: c((rep.since - ov.lo) / w), winHi: c((rep.until - ov.lo) / w) };
  }
  /* ---- The stage: one column per desk, the activity drops from its desk ----
   * A lane is a focused desk (its name), the person, the office (rows no desk sent, like a wake),
   * or "outside" (every desk off the pick, one cloud). */
  function laneOf(b, name) {
    var x = party(b, name);
    if (!x) return "@office";
    return x.t === "desk" ? x.name : x.t === "human" ? "@human" : x.t === "cloud" ? "@out" : "@office";
  }
  function replayLanes(b, rows) {
    var used = {}, outside = {};
    rows.forEach(function (r) {
      used[r.lane] = 1;
      r.flows.forEach(function (f) { used[f.to] = 1; used[f.from] = 1; });
    });
    b.desks.forEach(function (d) { if (b.member(d.name)) used[d.name] = 1; });
    rows.forEach(function (r) { (r.parts || []).forEach(function (p) { if (p.t === "cloud") (p.names || [p.name]).forEach(function (n) { if (n) outside[n] = 1; }); }); });
    /* Fixed order: the desks as the DESKS list sorts them, then any others a-z. */
    var order = {};
    b.desks.forEach(function (d, i) { order[d.name] = i; });
    var desks = Object.keys(used).filter(function (k) { return k.charAt(0) !== "@"; }).sort(function (x, y) {
      var ox = order[x] != null ? order[x] : 1e6, oy = order[y] != null ? order[y] : 1e6;
      return ox - oy || (x.toLowerCase() < y.toLowerCase() ? -1 : 1);
    });
    var out = [];
    if (used["@office"]) out.push({ id: "@office", t: "office", name: "office" });
    if (used["@human"]) out.push({ id: "@human", t: "human", name: "you" });
    desks.forEach(function (n) { var d = b.byName[n]; out.push({ id: n, t: "desk", name: n, state: d ? d.state : "disconnected" }); });
    if (used["@out"]) out.push({ id: "@out", t: "cloud", name: "outside", names: Object.keys(outside).sort() });
    return out;
  }
  /* Each item's rows in time order: who touched it next is when a handed-on item was picked up. */
  function pickIndex(events) {
    var by = {};
    events.forEach(function (e) { if (e.item) (by[e.item] = by[e.item] || []).push({ at: e.at, desk: str(e.actor) }); });
    return by;
  }
  function firstAfter(list, at, ok) {
    var hit = null;
    (list || []).forEach(function (x) { var t = x && x.at != null ? x.at : x; if (t != null && t >= at && (!ok || ok(x)) && (hit == null || t < hit)) hit = t; });
    return hit;
  }
  /* ---- State: the desk(s) a row is attached to ----
   * Read from the row alone: a row that names other desks (to_desks) moves the state from its
   * desk to them (a letter's recipients, a card's new holder); a promise handed on moves from
   * the desk that had it to the one that has it now; any other row sits on its own desk.
   * A link is drawn only from -> holders, so a row with no named second desk draws none. */
  function stateDesks(e) {
    var a = str(e.actor), none = { holders: [], from: [], waiting: [] };
    function uniq(xs) { return xs.filter(function (x, i) { return x && xs.indexOf(x) === i; }); }
    if (e.kind === "wake") return e.woken ? { holders: [e.woken], from: e.waker ? [e.waker] : [], waiting: [] } : none;
    if (e.handFrom && e.handFrom !== a) return { holders: a ? [a] : [], from: [e.handFrom], waiting: [] };
    var peers = uniq((e.peers || []).filter(function (p) { return p !== a; }));
    if (peers.length) return { holders: peers, from: a ? [a] : [], waiting: [] };
    return { holders: a ? [a] : [], from: [], waiting: [] };
  }
  /* The flows of one row, and when the receiver picked it up: its own next row on the same
   * item (a read, a reply, a claim, a grant). null: not yet, so it waits on the receiver. */
  function flowsOf(b, e, byItem) {
    var st = stateDesks(e), out = [];
    function link(f, t, pickAt) {
      var lf = laneOf(b, f), lt = laneOf(b, t);
      if (lf !== lt && out.every(function (x) { return x.from !== lf || x.to !== lt; })) out.push({ from: lf, to: lt, desk: t, pickAt: pickAt });
    }
    st.from.forEach(function (f) {
      st.holders.forEach(function (t) {
        link(f, t, t === e.actor ? e.at : firstAfter(byItem[e.item], e.at + 1, function (x) { return x.desk === t; }));
      });
    });
    return out;
  }
  /* The promises on each lane at t: at now the holds table; in the past, the held spans. */
  function replayLocksAt(rep, t) {
    var out = {};
    if (rep.live !== false && t >= rep.until) {
      Object.keys(rep.heldNow || {}).forEach(function (l) { out[l] = rep.heldNow[l].map(function (x) { return { item: x.item, text: x.text, wait: false }; }); });
      return out;
    }
    (rep.pool || rep.rows).forEach(function (r) {
      if (!r.span || r.at > t || (r.spanEnd != null && r.spanEnd <= t)) return;
      var l = out[r.lane] = out[r.lane] || [];
      if (!l.some(function (x) { return x.item === r.item; })) l.push({ item: r.item, text: r.text, wait: false });
    });
    return out;
  }
  /* How many two-desk transitions reached each lane by t and are not picked up yet: one small
   * count on the pill, not a queue of icons. */
  function replayWaitingAt(rep, t) {
    var out = {};
    rep.pool.forEach(function (r) {
      if (r.at > t || t - r.at > rep.ms) return;
      r.flows.forEach(function (f) { if (f.pickAt == null || f.pickAt > t) out[f.to] = (out[f.to] || 0) + 1; });
    });
    return out;
  }
  function runsAt(rep, desk, t) {
    return ((rep && rep.runs && rep.runs[desk]) || []).filter(function (x) { return x.at <= t && (x.end == null || x.end > t); });
  }
  /* The earliest start among the desk's runs live at t. */
  function replaySince(rep, desk, t) {
    var live = runsAt(rep, desk, t);
    return live.length ? Math.min.apply(null, live.map(function (x) { return x.at; })) : null;
  }
  /* A desk at the playhead: working while a run is live (waiting if every live run waits),
   * idle once its runs ended, "" before its first run. */
  function replayStateAt(rep, desk, t) {
    var list = (rep && rep.runs && rep.runs[desk]) || [];
    if (!list.some(function (x) { return x.at <= t; })) return "";
    var live = runsAt(rep, desk, t);
    if (!live.length) return "idle";
    var waiting = live.every(function (x) { return x.waits.some(function (w) { return w.start <= t && (w.end == null || w.end > t); }); });
    return waiting ? "waiting" : "working";
  }
  function replayAt(rep, t, cap) {
    var out = [];
    for (var i = rep.rows.length - 1; i >= 0 && out.length < (cap || 60); i--) if (rep.rows[i].at <= t) out.push(rep.rows[i]);
    return out;
  }

  /* ---- which platform scores each tab shows (SCORE shows every one) ----
   * One table, first match wins. A tab with no match gets no score strip: nothing is made up. */
  var SCORE_TABS = [
    { re: /^doing\./, tabs: ["desks"] },
    { re: /^mill-desk\./, tabs: ["desks"] },
    { re: /^mill-wall\.ticks$/, tabs: ["desks"] },
    { re: /^system$/, tabs: ["desks"] },
    { re: /^cards$/, tabs: ["todo"] },
    { re: /^(todo|card)\./, tabs: ["todo"] },
    { re: /wake/, tabs: ["mail"] },
    { re: /^(mail|letter)\./, tabs: ["mail"] },
    { re: /^(hold|room|tree)\./, tabs: ["collab"] },
    { re: /^(label|prio)\./, tabs: ["priorities"] }
  ];
  function scoreTabs(kpi) {
    var k = str(kpi);
    for (var i = 0; i < SCORE_TABS.length; i++) if (SCORE_TABS[i].re.test(k)) return SCORE_TABS[i].tabs.concat(["score"]);
    return ["score"];
  }
  function scoreText(kpi, v) {
    if (/_ms$/.test(kpi)) return msText(v);
    if (/(end_reason|last_run)$/.test(kpi)) return endWord(v);
    return str(v);
  }
  /* The tab's score strip: roster scores, and desk scores that are off target (the on-target
   * desk scores are counted, not listed). Off target first. */
  function tabScores(b, tab) {
    if (!b.kpis) return null;
    var rows = [], onDesk = 0;
    b.kpis.forEach(function (k) {
      var name = str(k.kpi), owner = str(k.owner), v = str(k.value);
      if (v === "" || scoreTabs(name).indexOf(tab) < 0) return;
      if (owner && !b.inScope(owner)) return;
      var off = kpiMiss(v, k.target);
      if (owner && !off) { onDesk++; return; }
      rows.push({ kpi: name, label: kpiLabel(name), desk: owner, value: scoreText(name, v), target: str(k.target), note: str(k.note), off: off });
    });
    rows.sort(function (a, c) { return (c.off ? 1 : 0) - (a.off ? 1 : 0) || (a.desk || "").localeCompare(c.desk || "") || a.label.localeCompare(c.label); });
    return { rows: rows, off: rows.filter(function (r) { return r.off; }).length, onDesk: onDesk };
  }

  /* ---- strip cards + summary line ---- */
  function strip(b, m) {
    var dk = m.desks, td = m.todo, ml = m.mail, pr = m.priorities, sc = m.score, cb = m.collab;
    var waiting = 0, waitKnown = false, overDay = 0;
    b.desks.forEach(function (d) { if (d.wait) { waitKnown = true; waiting += d.wait.letters; overDay += d.wait.overDay || 0; } });
    return [
      { tab: "desks", label: "DESKS", n: dk ? dk.connected.length : null, cue: dk ? dk.away.length + " away" : "", warn: false },
      { tab: "todo", label: "TODO", n: td ? td.open : null, cue: "open cards", warn: !!(td && td.attention) },
      { tab: "mail", label: "MAIL", n: ml ? ml.waiting : (waitKnown ? waiting : null), cue: "waiting", warn: ml ? !!ml.overDay : overDay > 0 },
      { tab: "priorities", label: "PRIORITIES", n: pr ? pr.lists : null, cue: "lists", warn: false },
      { tab: "score", label: "SCORE", n: sc ? sc.off : null, cue: "worse", warn: !!(sc && sc.off) },
      { tab: "collab", label: "COLLAB", n: cb ? cb.shared : null, cue: "shared", warn: !!(cb && cb.blocking) }
    ];
  }
  function plural(n, one, many) { return n + " " + (n === 1 ? one : (many || one + "s")); }
  function rosterText(sc) { return sc.label || sc.rosters.join(" + "); }
  function rangeText(r) { return r === "today" ? "today" : (r === "24h" || r === "1d") ? "last 24 hours" : r === "30d" ? "last 30 days" : "last 7 days"; }
  function hero(b, tab, m) {
    var R = rosterText(b.scope);
    if (tab === "todo" && m) return { lead: plural(m.open, "open card") + " on " + R + ".", rest: "Kanban and List show the same cards: parked, open, claimed, shipped, done. Tree shows how they nest." };
    if (tab === "mail" && m) return { lead: plural(m.waiting, "letter") + " waiting on " + R + ".", rest: "Rooms is each conversation with its thread and party; Letters is every letter, newest first." };
    if (tab === "priorities" && m) return { lead: plural(m.lists, "ranked list") + " on this scope.", rest: "Each desk\u2019s ranked list." };
    if (tab === "score" && m) return { lead: plural(m.off, "score") + " worse than the median on " + R + ".", rest: "Desks are rows, grouped by roster. Columns are scores grouped by area. A cell tints when it is worse than the cross-desk median." };
    if (tab === "collab" && m) return { lead: m.blocking ? plural(m.blocking, "thing") + " blocking someone now." : "Nothing is blocking anyone now.", rest: "Replay plays the focused desks\u2019 letters, card moves and promises back in order; a desk off this scope shows as outside." };
    if (tab === "desks" && m) {
      return { lead: plural(m.connected.length, "desk") + " connected, " + (m.wake ? m.wake + " reachable by wake, " : "") + (m.away.length - (m.wake || 0)) + " disconnected on " + R + ".",
        rest: "Most active first." };
    }
    return { lead: "Loading " + R + "\u2026", rest: "" };
  }

  /* ---- Anticipation: a desk pill swells before it emits ----
   * A pure function of the playhead. Lead time is a fixed slice of the window
   * (REPLAY_LEAD_PLAY_MS of the 2 min playback). Scale grows with the number of
   * upcoming emits on that lane: 1 + k*sqrt(n), capped at 1.25, ramped up to the
   * soonest emit, then eased back over a short settle. Tint follows the same
   * ramp toward the dominant upcoming kind. */
  var REPLAY_LEAD_PLAY_MS = 1250, REPLAY_SETTLE_PLAY_MS = 500, REPLAY_LEAD_K = 0.1, REPLAY_LEAD_MAX = 1.25;
  function replayLeadMs(rep, play) {
    return ((play || REPLAY_LEAD_PLAY_MS) / REPLAY_PLAY_MS) * Math.max(1, rep.ms || 1);
  }
  function replayAnticipateScale(n) {
    if (!(n > 0)) return 1;
    var s = 1 + REPLAY_LEAD_K * Math.sqrt(n);
    return s > REPLAY_LEAD_MAX ? REPLAY_LEAD_MAX : s;
  }
  function replayAnticipate(rep, t, view) {
    var scale = replayScale(rep);
    var leadPos = REPLAY_LEAD_PLAY_MS / REPLAY_PLAY_MS, settlePos = REPLAY_SETTLE_PLAY_MS / REPLAY_PLAY_MS;
    var tPos = scale ? scale.toPos(t) : null;
    var lead = replayLeadMs(rep, REPLAY_LEAD_PLAY_MS), settle = replayLeadMs(rep, REPLAY_SETTLE_PLAY_MS);
    var activity = view === "activity", by = {}, out = {}, a, key;
    function slot(id) {
      return by[id] || (by[id] = { up: [], upKinds: {}, next: null, down: [], downKinds: {}, last: null });
    }
    function add(map, kind) { map[kind] = (map[kind] || 0) + 1; }
    function dominant(kinds, fallback) {
      var best = "", n = 0, k;
      for (k in kinds) if (kinds[k] > n || (kinds[k] === n && k === fallback)) { n = kinds[k]; best = k; }
      return best || fallback || "";
    }
    (rep.pool || []).forEach(function (r) {
      if (r.at == null) return;
      key = activity ? r.kind : r.lane;
      if (!key) return;
      a = slot(key);
      if (scale) {
        var p = scale.toPos(r.at);
        if (p > tPos && p <= tPos + leadPos) {
          a.up.push(r);
          add(a.upKinds, r.kind);
          if (a.next == null || r.at < a.next) a.next = r.at;
        } else if (p <= tPos && tPos - p <= settlePos) {
          a.down.push(r);
          add(a.downKinds, r.kind);
          if (a.last == null || r.at > a.last) a.last = r.at;
        }
      } else if (r.at > t && r.at <= t + lead) {
        a.up.push(r);
        add(a.upKinds, r.kind);
        if (a.next == null || r.at < a.next) a.next = r.at;
      } else if (r.at <= t && t - r.at <= settle) {
        a.down.push(r);
        add(a.downKinds, r.kind);
        if (a.last == null || r.at > a.last) a.last = r.at;
      }
    });
    Object.keys(by).forEach(function (id) {
      a = by[id];
      var n, kind, ramp, target;
      if (a.up.length) {
        n = a.up.length;
        kind = dominant(a.upKinds, a.up[0] && a.up[0].kind);
        ramp = scale
          ? Math.max(0, Math.min(1, (leadPos - (scale.toPos(a.next) - tPos)) / leadPos))
          : Math.max(0, Math.min(1, (lead - (a.next - t)) / lead));
      } else if (a.down.length) {
        n = a.down.length;
        kind = dominant(a.downKinds, a.down[0] && a.down[0].kind);
        ramp = scale
          ? Math.max(0, Math.min(1, 1 - (tPos - scale.toPos(a.last)) / settlePos))
          : Math.max(0, Math.min(1, 1 - (t - a.last) / settle));
      } else return;
      target = replayAnticipateScale(n);
      out[id] = { n: n, scale: 1 + (target - 1) * ramp, tint: ramp, kind: kind, next: a.next, last: a.last };
    });
    return out;
  }

  /* ---- Spans: tw runs and held promises, measured from transition rows ----
   * A tw run starts at its first row (tw_start) and ends at its finished / failed / stale /
   * cleared row (ended_at, else that row's own time). Runs on one desk overlap freely: a desk
   * may run several at once, so a later run never ends an earlier one. A run with no end row
   * is open and runs to the playhead, unless its desk is no longer working (stale,
   * disconnected, idle): then it follows the last run of activity on that desk plus a grace,
   * and never jumps across a quiet gap to last-seen. A held promise runs grant (or wait
   * acquire) to drop / force / expire; one still held runs to the playhead. */
  function replayDoingClose(b) {
    var close = {};
    (b && b.all ? b.all : []).forEach(function (d) {
      if (!d || (d.connected && d.doing)) return;
      close[d.name] = d.lastSeenAt != null ? d.lastSeenAt : null;
    });
    return close;
  }
  var REPLAY_DOING_GRACE_MS = 2 * 60 * 60 * 1000;
  function replayDoingEnd(row, nextAt, closeAt) {
    if (row.endedAt != null) return { end: row.endedAt, open: false, how: row.endedBy || "" };
    if (nextAt != null) return { end: nextAt, open: false, how: row.endedBy || "newer" };
    if (!row.ended && !row.endedBy) {
      if (closeAt !== undefined) {
        if (closeAt != null && closeAt > row.at) return { end: closeAt, open: false, how: "stale" };
        return { end: null, open: false, how: "stale" };
      }
      return { end: null, open: true, how: "" };
    }
    return { end: null, open: false, how: row.endedBy || "ended" };
  }
  /* Walk activity on one desk from the run's start, in time order, and stop at the first gap
   * longer than the grace. last-seen is kept only when it still sits in that run. */
  function replayDoingLastRun(rep, desk, start, nextAt, closeAt) {
    var times = [], cap = nextAt, i, last;
    (rep && rep.pool || []).forEach(function (r) {
      if (!r || r.at == null || r.at < start) return;
      if (cap != null && !(r.at < cap)) return;
      if ((r.actor || r.lane || "") !== desk) return;
      times.push(r.at);
    });
    if (closeAt != null && closeAt >= start && (cap == null || closeAt < cap)) times.push(closeAt);
    times.sort(function (a, b) { return a - b; });
    last = start;
    for (i = 0; i < times.length; i++) {
      if (times[i] - last <= REPLAY_DOING_GRACE_MS) last = times[i];
      else break;
    }
    return last;
  }
  function replaySpanEnd(rep, r) {
    if (r.kind === "hold") return r.spanEnd != null ? { end: r.spanEnd, open: false, how: r.spanHow || "drop" } : { end: null, open: true, how: "" };
    var desk = r.actor || r.lane || "", close = rep.doingClose || {};
    var ev = replayDoingEnd(r, null, close[desk]);
    if (ev.end != null && ev.how === "stale" && Object.prototype.hasOwnProperty.call(close, desk)) {
      ev = { end: replayDoingLastRun(rep, desk, r.at, null, ev.end), open: false, how: ev.how };
    }
    return ev;
  }
  function spanRows(rep) {
    return (rep.pool || []).filter(function (r) { return r.at != null && (r.kind === "doing" || (r.kind === "hold" && r.span)); });
  }
  /* Span intervals for the window scale: open spans run to hi, so the map stays fixed for a
   * given window. A covering doing or hold span is activity: its stretch is not squeezed. */
  function replayDoingIntervals(rep, hi) {
    hi = hi != null ? hi : (rep && rep.until);
    var spans = [];
    spanRows(rep).forEach(function (r) {
      var ev = replaySpanEnd(rep, r);
      if (!ev.open && ev.end == null) return;
      var end = ev.open || ev.end == null ? hi : ev.end;
      if (!(end > r.at)) return;
      spans.push({ start: r.at, end: end, open: !!ev.open, desk: r.actor || r.lane || "", key: r.key, kind: r.kind, how: ev.how });
    });
    return spans;
  }
  function replayScale(rep) {
    if (!rep || rep.since == null || rep.until == null || !(rep.until > rep.since)) return null;
    if (rep.scale && rep.scale.lo === rep.since && rep.scale.hi === rep.until) return rep.scale;
    rep.scale = timeScale(rep.pool, replayDoingIntervals(rep, rep.until), rep.since, rep.until);
    return rep.scale;
  }
  /* The spans on screen at playhead t, as [pos0, pos1] along the age axis (0 at t). A span
   * whose end the playhead has passed is "ended" and takes its outcome (how) colour; before
   * that it is live and keeps its kind colour. shade: the run's waiting stretches, as
   * fractions of the bar from its newer end. */
  function replayDoingSpans(rep, t, view) {
    var activity = view === "activity", ms = Math.max(1, rep.ms || 1), spans = [];
    var scale = replayScale(rep), far = scale ? scale.toTime(scale.toPos(t) - 1) : t - ms;
    function age(x) { return scale ? scale.toPos(t) - scale.toPos(x) : (t - x) / ms; }
    spanRows(rep).forEach(function (r) {
      var ev = replaySpanEnd(rep, r);
      if (!ev.open && ev.end == null) return;
      if (t < r.at) return;
      var done = !ev.open && ev.end != null && ev.end <= t;
      var endDraw = done ? ev.end : t;
      if (endDraw <= r.at || endDraw <= far) return;
      var lo = Math.max(0, age(endDraw)), hi = Math.min(1, age(r.at));
      if (!(hi > lo)) return;
      var shade = [];
      (r.waits || []).forEach(function (w) {
        var a = Math.max(w.start, r.at), z = Math.min(w.end == null ? endDraw : w.end, endDraw);
        if (!(z > a)) return;
        var f0 = (age(z) - lo) / (hi - lo), f1 = (age(a) - lo) / (hi - lo);
        f0 = Math.max(0, Math.min(1, f0)); f1 = Math.max(0, Math.min(1, f1));
        if (f1 > f0) shade.push([f0, f1]);
      });
      spans.push({
        id: (r.kind === "hold" ? "hold-span-" : "doing-span-") + r.key, key: r.key, kind: r.kind,
        lane: activity ? r.kind : r.lane, desk: r.actor || r.lane || "", row: r, start: r.at, end: ev.open ? null : ev.end,
        open: !done, ended: done, how: done ? (ev.how || "ended") : "", shade: shade,
        text: r.text || "", item: r.item || "", pos0: lo, pos1: hi
      });
    });
    /* Stack overlapping spans on a lane: a desk may run several at once. */
    var byLane = {};
    spans.forEach(function (s) { (byLane[s.lane] = byLane[s.lane] || []).push(s); });
    Object.keys(byLane).forEach(function (lane) {
      var ends = [];
      byLane[lane].sort(function (a, b) { return a.pos0 - b.pos0 || a.pos1 - b.pos1 || (a.key < b.key ? -1 : 1); }).forEach(function (s) {
        var row = 0;
        for (; row < ends.length; row++) if (s.pos0 >= ends[row] - 1e-6) break;
        ends[row] = s.pos1;
        s.rowIndex = row;
      });
    });
    return spans;
  }
  /* TODO's view: the reader's own pick (Kanban, List or Tree) when there is one; else Kanban
   * on a wide screen and List on a narrow one. */
  /* Card 1450: the desk report (GET /api/v1/desk-report, docs/protocol/desk-report.md). How each
   * desk worked its cards in a window; not a grade. rep and each cards[desk] are what rd-app read:
   * {state: "loading"|"ok"|"old"|"error", body, error}. A field the server did not send stays
   * null and is said as not sent, never 0. Rows keep the server order (most passes first). */
  var DR_WINDOWS = ["1d", "7d", "30d"];
  var DR_KIND = { usage: "usage (exit 4)", git_fatal: "git (exit 128)", other_nonzero: "other exit", left_open: "left open" };
  var DR_REACH = { connect: "connected", wake: "reachable by wake", offline: "offline" };
  function drMin(v) { var n = num(v); return n == null ? "" : n < 1 ? "<1m" : dur(n * MIN); }
  function drBytes(v) {
    var n = num(v);
    if (n == null) return "";
    return n < 1024 ? n + " B" : n < 1048576 ? (n / 1024).toFixed(1) + " KB" : (n / 1048576).toFixed(1) + " MB";
  }
  function drTw(t) {
    t = t && typeof t === "object" ? t : {};
    return { started: num(t.started), finished: num(t.finished), failed: num(t.failed), stale: num(t.stale), cleared: num(t.cleared), running: num(t.still_running),
      runTime: has(t, "run_minutes") ? drMin(t.run_minutes) : "", bytesIn: drBytes(t.bytes_in), bytesOut: drBytes(t.bytes_out) };
  }
  function drCard(c) {
    return { card: num(c.card), roster: str(c.roster), need: str(c.need), status: str(c.status), claimedAt: utc(c.claimed_at), passedAt: utc(c.passed_at),
      ctp: drMin(c.claim_to_pass_minutes), etaAt: utc(c.eta_at), eta: str(c.eta_result), back: num(c.passed_back), tw: drTw(c.tw_runs) };
  }
  function drCards(got, desk) {
    if (!got) return null;
    if (got.state !== "ok") return { state: got.state, error: str(got.error), rows: [], total: null };
    var row = ((got.body || {}).desks || []).filter(function (d) { return d && str(d.desk) === desk; })[0] || {};
    var list = Array.isArray(row.card_rows) ? row.card_rows.map(drCard) : null;
    return { state: list ? "ok" : "error", error: list ? "" : "The office sent no card rows for this desk.", rows: list || [], total: num(row.cards_total) };
  }
  function drRow(d, cards, open) {
    var c = d.cards && typeof d.cards === "object" ? d.cards : {}, t = c.claim_to_pass_minutes || {}, e = c.eta || {}, lv = d.live || {}, desk = str(d.desk);
    var rate = num(e.hit_rate);
    return {
      desk: desk, reach: str(lv.reach), reachText: DR_REACH[str(lv.reach)] || str(lv.reach), alive: lv.alive === true,
      running: num(lv.running_runs), sessions: num(lv.sessions),
      claimed: num(c.claimed), passed: num(c.passed), still: num(c.still_claimed), back: num(c.passed_back),
      ctp: { n: num(t.n), median: drMin(t.median), p90: drMin(t.p90) },
      eta: { hit: num(e.hit), missed: num(e.missed), unset: num(e.unset), rate: rate == null ? null : Math.round(rate * 100) },
      tw: drTw(d.tw_runs),
      kinds: (Array.isArray((d.tw_runs || {}).failed_kinds) ? d.tw_runs.failed_kinds : []).map(function (k) {
        return { key: str(k && k.kind), label: DR_KIND[str(k && k.kind)] || str(k && k.kind).replace(/_/g, " "), runs: num(k && k.runs) };
      }),
      holds: num(d.holds_now), letters: num(d.letters_sent),
      open: !!open[desk], cards: open[desk] ? drCards(cards[desk], desk) || { state: "loading", rows: [], total: null } : null
    };
  }
  function deskReport(rep, cards, opts) {
    opts = opts || {};
    var win = DR_WINDOWS.indexOf(opts.win) >= 0 ? opts.win : "7d", open = opts.open || {}, only = opts.only || null;
    var out = { win: win, winText: rangeText(win), state: rep ? rep.state : "loading", error: rep ? str(rep.error) : "", rows: [], hidden: 0 };
    if (!rep || rep.state !== "ok") return out;
    var j = rep.body || {};
    out.since = utc(j.since); out.until = utc(j.until); out.n = num(j.n); out.truncated = j.truncated === true;
    (Array.isArray(j.desks) ? j.desks : []).forEach(function (d) {
      if (!d || typeof d !== "object") return;
      if (only && !only[str(d.desk)]) { out.hidden += 1; return; }
      out.rows.push(drRow(d, cards || {}, open));
    });
    if (!out.rows.length) out.state = "empty";
    return out;
  }

  var TODO_VIEWS = ["board", "list", "nest"];
  function todoView(saved, wide) {
    return TODO_VIEWS.indexOf(saved) >= 0 ? saved : (wide ? "board" : "list");
  }

  global.WallRd = {
    base: base, desks: desks, deskDetail: deskDetail, todo: todo, mail: mail, priorities: priorities,
    score: score, collab: collab, collabReplay: collabReplay, replayAt: replayAt, replayWaitingAt: replayWaitingAt, replayLocksAt: replayLocksAt, replayPan: replayPan, replayPanRows: replayPanRows, replayPanCan: replayPanCan, REPLAY_PAN_ROWS: REPLAY_PAN_ROWS, stateDesks: stateDesks, itemTags: itemTags, tagsOf: tagsOf, replayStateAt: replayStateAt,
    REPLAY_DIR_DEFAULT: REPLAY_DIR_DEFAULT, replayAxis: replayAxis, REPLAY_COUNTS: REPLAY_COUNTS, REPLAY_COUNT_DEFAULT: REPLAY_COUNT_DEFAULT, replayCount: replayCount, replayAge: replayAge, timeScale: timeScale, replayScale: replayScale, replayPlayhead: replayPlayhead, replayScaledAge: replayScaledAge, replayRulerTimes: replayRulerTimes, replayDoingIntervals: replayDoingIntervals, REPLAY_VOID_MIN_MS: REPLAY_VOID_MIN_MS, REPLAY_VOID_FRAC: REPLAY_VOID_FRAC, REPLAY_VOID_MARK_FRAC: REPLAY_VOID_MARK_FRAC, replayItemsAt: replayItemsAt, replayPack: replayPack, REPLAY_PACK_ROWS: REPLAY_PACK_ROWS, replayGroup: replayGroup, groupScale: groupScale, replayCluster: replayCluster, REPLAY_CLUSTER_DEFAULT: REPLAY_CLUSTER_DEFAULT, REPLAY_GROUP_BUCKETS: REPLAY_GROUP_BUCKETS, replayVisibleKeys: replayVisibleKeys, replayKindLanes: replayKindLanes, replayOverview: replayOverview, replayViewport: replayViewport, REPLAY_LINK_FADE: REPLAY_LINK_FADE, replayLinkFade: replayLinkFade, REPLAY_PLAY_MS: REPLAY_PLAY_MS, REPLAY_LEAD_PLAY_MS: REPLAY_LEAD_PLAY_MS, REPLAY_SETTLE_PLAY_MS: REPLAY_SETTLE_PLAY_MS, replayDoingEnd: replayDoingEnd, replayDoingLastRun: replayDoingLastRun, REPLAY_DOING_GRACE_MS: REPLAY_DOING_GRACE_MS, replayDoingSpans: replayDoingSpans, replayAnticipate: replayAnticipate, replayAnticipateScale: replayAnticipateScale, replayLeadMs: replayLeadMs, REPLAY_SPEEDS: REPLAY_SPEEDS, replaySince: replaySince, REPLAY_KINDS: REPLAY_KINDS, feed: feed, strip: strip, hero: hero, tabScores: tabScores, scoreTabs: scoreTabs,
    deskErrors: deskErrors, spanText: spanText, deskReport: deskReport, DR_WINDOWS: DR_WINDOWS.slice(),
    normScope: normScope, kpiMiss: kpiMiss, kpiLabel: kpiLabel, todoView: todoView,
    scoreLabel: scoreLabel, scoreInfo: scoreInfo, scoreReason: scoreReason, scoreOlder: scoreOlder, scoreArea: scoreArea, SCORE_AREAS: SCORE_AREAS.slice(), SCORE_OPEN_MAX: SCORE_OPEN_MAX, scoreKind: scoreKind, scoreComparable: scoreComparable, scoreTint: scoreTint, scoreMedian: scoreMedian,
    dur: dur, ago: ago, msText: msText, utc: utc, firstLine: firstLine, itemOf: itemOf, rangeText: rangeText,
    SORTS: SORTS.slice(), RANGES: RANGES.slice(), SCORE_WINDOWS: SCORE_WINDOWS.slice()
  };
  global.WALL_UI_DEFAULT_RD_MODEL = "WALL_UI_DEFAULT_RD_MODEL";
})(typeof window !== "undefined" ? window : globalThis);
