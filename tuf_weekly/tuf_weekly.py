r"""TUF weekly digest: one dealflow email per LAUNCHub market, every Friday.

Rebuilt in Dec 2026 from the emails the original (deleted) Windows task sent. Python 3 stdlib only.
The scheduled task (PROMPT.md) does the judgment and the writing; this script does everything that must
not be improvised: the run window, selection and caps, the HTML, the checks, the draft comparison and
the send log.

Commands (RUNS defaults to ~/TUF/runs, RUN is RUNS/<YYYY-MM-DD>):
  selftest                                   unit tests on built-in samples
  plan [--runs DIR] [--today D] [--force]    run or skip, and the window (SINCE = last live send)
  lock / unlock [--runs DIR]                 one run at a time (a stale lock is taken over after 3 hours)
  prev --run RUN [--email FILE ...]          people already sent (last live run + optional old emails) -> RUN/prev.json
  select --run RUN --market M                RUN/M/clay.json + scout.json -> RUN/M/candidates.json + content.json draft
  render --run RUN --market M                RUN/M/content.json -> RUN/M/email.html + email.body.html (+ subject.txt)
  check --run RUN --market M                 gate 1: facts against candidates, caps, voice, word limits
  preflight --run RUN --market M             gate 3: check + review.json clean + recipients -> RUN/M/preflight.json
  verify-draft --run RUN --market M --draft FILE   saved get_draft result vs the render: MATCH or MISMATCH
  record-sent --run RUN --market M --draft-id ID   add the send to RUN/sent.json (only after MATCH)
  report --run RUN                           per-market lines for the summary email
  hash --run RUN --market M                  content hash to put in review.json once the review is clean
  fidelity SAMPLE.html                       test: rebuild a past email from its own content and compare

Input files the task writes for each market (keep the raw tool outputs next to them in RUN/M/raw/):
  clay.json  [{"name", "linkedin", "company", "website", "location", "archetype", "overall", "founder",
               "product", "call_priority", "is_founder": true|false|null, "added": "YYYY-MM-DD", "table"}]
  scout.json [{"name", "linkedin", "person_id", "company", "company_url", "company_id", "location",
               "archetype", "composite", "status": "Active Founder"|"Future Founder"|"Not Qualified",
               "added": "YYYY-MM-DD"}]
"""
import datetime as dt
import html
import json
import os
import re
import sys
from html.parser import HTMLParser

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_RUNS = os.path.expanduser("~/TUF/runs")
RECIPIENTS = os.path.expanduser("~/TUF/config/recipients.json")
CLAY_WS = "https://app.clay.com/workspaces/864752/tables/"
HARMONIC = "https://console.harmonic.ai/dashboard/"
LOGO = "https://tuf-launchub-assets.netlify.app/tuf-avatar-128.jpg"
TODOR = "todorv@launchub.com"
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
WORDS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"]


# ---------------------------------------------------------------- config and small helpers
def load_cfg():
    cfg = json.load(open(os.path.join(HERE, "markets.json"), encoding="utf-8"))
    ingest = json.load(open(os.path.join(HERE, "..", "harmonic_clay_ingest", "markets.json"), encoding="utf-8"))["markets"]
    for code, m in cfg["markets"].items():
        tables = []
        for c in m["clay_codes"]:
            for k in ("table_id", "diaspora_table_id"):
                t = ingest.get(c, {}).get(k)
                if t and t not in tables:
                    tables.append(t)
        m["clay_tables"] = tables
        m["home_table"] = ingest[m["clay_codes"][0]]["table_id"]
    return cfg


def jload(path, default=None):
    if not os.path.exists(path):
        if default is not None:
            return default
        sys.exit("missing file: %s" % path)
    return json.load(open(path, encoding="utf-8"))


def jdump(obj, path):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    json.dump(obj, open(path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


def norm_li(u):
    u = (u or "").strip().lower().split("?")[0].rstrip("/")
    u = re.sub(r"^https?://", "", u)
    return re.sub(r"^([a-z]{2,3}\.)?linkedin\.com", "linkedin.com", u)


def key_of(p):
    li = norm_li(p.get("linkedin"))
    return li if li else "name:" + re.sub(r"\s+", " ", (p.get("name") or "").strip().lower())


def num(x):
    try:
        return None if x in (None, "") else round(float(x), 2)
    except (TypeError, ValueError):
        return None


def fmt(x):
    return "%.1f" % x


def oxford(items):
    items = list(items)
    if len(items) <= 1:
        return "".join(items)
    if len(items) == 2:
        return "%s and %s" % tuple(items)
    return "%s, and %s" % (", ".join(items[:-1]), items[-1])


def day(s):
    return dt.date.fromisoformat(s[:10])


def window_label(since, until):
    a, b = day(since), day(until)
    if a.year != b.year:
        return "%d %s %d to %d %s %d" % (a.day, MONTHS[a.month - 1], a.year, b.day, MONTHS[b.month - 1], b.year)
    if a.month != b.month:
        return "%d %s to %d %s %d" % (a.day, MONTHS[a.month - 1], b.day, MONTHS[b.month - 1], b.year)
    return "%d to %d %s %d" % (a.day, b.day, MONTHS[b.month - 1], b.year)


def e(s):
    return html.escape(str(s if s is not None else ""), quote=True)


# ---------------------------------------------------------------- plan, lock, prev
def live_sends(runs):
    """[(date, run_dir)] of runs where at least one market went out in live mode."""
    out = []
    for d in sorted(os.listdir(runs)) if os.path.isdir(runs) else []:
        s = os.path.join(runs, d, "sent.json")
        if re.match(r"\d{4}-\d{2}-\d{2}$", d) and os.path.exists(s):
            sent = jload(s)
            if sent.get("mode") == "live" and sent.get("markets"):
                out.append((d, os.path.join(runs, d)))
    return out


def plan(runs, today=None, force=False, cfg=None):
    cfg = cfg or load_cfg()
    today = day(today) if today else dt.date.today()
    friday = today - dt.timedelta(days=(today.weekday() - 4) % 7)
    sends = live_sends(runs)
    last = sends[-1][0] if sends else cfg.get("bootstrap_last_send")
    since = last or (today - dt.timedelta(days=7)).isoformat()
    res = {"today": today.isoformat(), "weekday": today.strftime("%A"), "this_weeks_friday": friday.isoformat(),
           "last_live_send": last, "since": since, "until": today.isoformat(),
           "label": window_label(since, today.isoformat()), "mode": cfg["mode"]}
    if last and day(last) >= friday and not force:
        res.update(action="skip", reason="This week's emails already went out on %s (on or after Friday %s)." % (last, friday))
    elif last and day(last) >= today and not force:
        res.update(action="skip", reason="Already sent today.")
    else:
        res.update(action="run", reason="scheduled run" if today == friday else
                   "catch-up: no live send since Friday %s" % friday if not last or day(last) < friday else "forced")
    return res


def lock(runs, take=True):
    os.makedirs(runs, exist_ok=True)
    p = os.path.join(runs, ".lock")
    if take:
        if os.path.exists(p):
            age = (dt.datetime.now().timestamp() - os.path.getmtime(p)) / 3600
            if age < 3:
                return "LOCKED: another run started %.1f hours ago (%s)" % (age, open(p).read().strip())
        open(p, "w").write(dt.datetime.now().isoformat(timespec="seconds"))
        return "LOCK OK"
    if os.path.exists(p):
        os.remove(p)
    return "UNLOCKED"


class _Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            h = dict(attrs).get("href") or ""
            if "linkedin.com/in/" in h:
                self.links.append(h)


def prev(run, emails=()):
    runs = os.path.dirname(os.path.abspath(run))
    keys, names, source = set(), {}, []
    sends = [s for s in live_sends(runs) if os.path.abspath(s[1]) != os.path.abspath(run)]
    if sends:
        d, rd = sends[-1]
        source.append("run " + d)
        for code in os.listdir(rd):
            c = os.path.join(rd, code, "content.json")
            if os.path.exists(c):
                cont = jload(c)
                for sec in ("hot", "future", "also"):
                    for p in cont.get(sec, []):
                        keys.add(p["key"])
                        names[p["key"]] = p["name"]
    for f in emails:
        parser = _Links()
        parser.feed(open(f, encoding="utf-8", errors="replace").read())
        for h in parser.links:
            keys.add(norm_li(html.unescape(h)))
        source.append(os.path.basename(f))
    out = {"sources": source, "keys": sorted(keys), "names": names}
    jdump(out, os.path.join(run, "prev.json"))
    return out


# ---------------------------------------------------------------- selection
def merge(clay, scout, since, until):
    people, stats = {}, {"new_in_clay": 0, "founders": 0, "scored6": 0, "scout_read": 0, "scout_picks": 0}
    flags = []

    def inwin(p):
        a = p.get("added")
        return bool(a) and since <= a[:10] <= until

    for r in clay:
        if not inwin(r):
            if not r.get("added"):
                flags.append("clay row without added date skipped: %s" % r.get("name"))
            continue
        stats["new_in_clay"] += 1
        stats["founders"] += 1 if r.get("is_founder") is True else 0
        stats["scored6"] += 1 if (num(r.get("overall")) or 0) >= 6 else 0
        k = key_of(r)
        p = people.setdefault(k, {"key": k})
        if "clay" in p and (num(p["clay"].get("overall")) or 0) >= (num(r.get("overall")) or 0):
            continue
        p["clay"] = r
    for r in scout:
        if not inwin(r):
            if not r.get("added"):
                flags.append("scout entry without added date skipped: %s" % r.get("name"))
            continue
        stats["scout_read"] += 1
        stats["scout_picks"] += 1 if r.get("status") in ("Active Founder", "Future Founder") else 0
        k = key_of(r)
        p = people.setdefault(k, {"key": k})
        p["scout"] = r
    for k, p in people.items():
        c, s = p.get("clay") or {}, p.get("scout") or {}
        p["name"] = c.get("name") or s.get("name")
        p["linkedin"] = c.get("linkedin") or s.get("linkedin") or ""
        p["overall"], p["composite"] = num(c.get("overall")), num(s.get("composite"))
        p["score"] = max(x for x in (p["overall"], p["composite"], 0) if x is not None)
        p["sources"] = [x for x in ("clay", "scout") if x in p]
        p["status"] = s.get("status")
        p["is_founder"] = c.get("is_founder") if c else None
    # name-only scout entries that look like a Clay row (no LinkedIn to match on)
    by_name = {}
    for k, p in people.items():
        by_name.setdefault((p["name"] or "").strip().lower(), []).append(k)
    for n, ks in by_name.items():
        if len(ks) > 1:
            flags.append("possible duplicate by name, check by hand: %s (%s)" % (n, ", ".join(ks)))
    return people, stats, flags


def card_fields(p, mkt):
    c, s = p.get("clay") or {}, p.get("scout") or {}
    company = c.get("company") or s.get("company") or ""
    company_url = c.get("website") or s.get("company_url") or (
        HARMONIC + "company/%s" % s["company_id"] if s.get("company_id") else "")
    pills = []
    if c:
        pills += [[p["overall"], "Overall"], [num(c.get("founder")), "Founder"], [num(c.get("product")), "Product"]]
        if s and p["composite"] is not None:
            pills.append([p["composite"], "Scout"])
        if num(c.get("call_priority")) is not None:
            pills.append([num(c.get("call_priority")), "Call priority"])
    else:
        pills.append([p["composite"], "Scout"])
    pills = [x for x in pills if x[0] is not None]
    loc = c.get("location") or s.get("location") or ""
    arch = c.get("archetype") or s.get("archetype") or ""
    both = bool(c) and bool(s)
    return {"key": p["key"], "name": p["name"], "linkedin": p["linkedin"], "company": company,
            "company_url": company_url, "label": "Clay + Scout" if both else ("Clay" if c else "Scout"),
            "subtitle": " · ".join(x for x in (loc, arch) if x), "pills": pills,
            "scout_passed": bool(c) and s.get("status") == "Not Qualified",
            "website": c.get("website") or (s.get("company_url") if s.get("company_url") and "harmonic.ai" not in s.get("company_url") else ""),
            "harmonic_url": HARMONIC + "person/%s" % s["person_id"] if s.get("person_id") else "",
            "score": p["score"], "why": ""}


def row_fields(p, mkt):
    f = card_fields(p, mkt)
    return {"key": f["key"], "name": f["name"], "linkedin": f["linkedin"], "company": f["company"],
            "company_url": f["company_url"], "score": p["score"],
            "label": {"Clay + Scout": "Both"}.get(f["label"], f["label"]), "line": ""}


def select(run, code, cfg=None):
    cfg = cfg or load_cfg()
    m, md = cfg["markets"][code], os.path.join(run, code)
    pl = jload(os.path.join(run, "plan.json"))
    prev_keys = set(jload(os.path.join(run, "prev.json"), {"keys": []})["keys"])
    clay, scout = jload(os.path.join(md, "clay.json")), jload(os.path.join(md, "scout.json"))
    people, stats, flags = merge(clay, scout, pl["since"], pl["until"])
    excluded, pool_founder, pool_future = [], [], []
    for p in sorted(people.values(), key=lambda x: (-x["score"], x["name"] or "")):
        p["guaranteed"] = (p["sources"] == ["scout"] and p["status"] == "Active Founder"
                           and (p["composite"] or 0) >= cfg["guaranteed_scout_composite"])
        if p["key"] in prev_keys:
            excluded.append({"key": p["key"], "name": p["name"], "reason": "already_sent"})
        elif p["sources"] == ["scout"] and p["status"] == "Not Qualified":
            excluded.append({"key": p["key"], "name": p["name"], "reason": "scout_not_qualified"})
        elif p["status"] == "Future Founder" and "clay" not in p or p.get("is_founder") is False:
            pool_future.append(p)
        else:
            pool_founder.append(p)
    hot = [p for p in pool_founder if p["score"] >= cfg["hot_bar"]][:cfg["hot_cap"]]
    if len(hot) < cfg["hot_min_cards"]:
        extra = [p for p in pool_founder if p not in hot and p["score"] >= cfg["hot_promote_floor"]]
        hot += extra[:cfg["hot_min_cards"] - len(hot)]
    future = [p for p in pool_future if p["score"] >= cfg["also_floor"]][:cfg["future_cap"]]
    for p in pool_future:
        if p not in future:
            excluded.append({"key": p["key"], "name": p["name"],
                             "reason": "future_cap" if p["score"] >= cfg["also_floor"] else "below_floor"})
    cap = m.get("also_cap", cfg["also_cap_default"])
    rest = [p for p in pool_founder if p not in hot]
    also = []
    for p in rest:
        if p["score"] < cfg["also_floor"]:
            excluded.append({"key": p["key"], "name": p["name"], "reason": "below_floor"})
        elif len(also) < cap or p["guaranteed"]:
            also.append(p)
        else:
            excluded.append({"key": p["key"], "name": p["name"], "reason": "also_cap"})
    cand = {"market": code, "plan": {k: pl[k] for k in ("since", "until", "label", "mode")}, "stats": stats,
            "flags": flags, "people": {k: {x: p.get(x) for x in ("key", "name", "linkedin", "score", "overall",
                                                                 "composite", "sources", "status", "is_founder", "guaranteed")}
                                       | {"card": card_fields(p, m)} for k, p in people.items()},
            "auto": {"hot": [p["key"] for p in hot], "future": [p["key"] for p in future],
                     "also": [p["key"] for p in also], "excluded": excluded}}
    jdump(cand, os.path.join(md, "candidates.json"))
    content = {"market": code, "heads_up": "", "hot": [card_fields(p, m) for p in hot],
               "future": [card_fields(p, m) for p in future], "also": [row_fields(p, m) for p in also],
               "excluded": excluded}
    if not os.path.exists(os.path.join(md, "content.json")):
        jdump(content, os.path.join(md, "content.json"))
    return cand


# ---------------------------------------------------------------- render
PILL_DARK = ("display:inline-block;margin:0 6px 6px 0;padding:4px 10px;border-radius:999px;background:#42165C;"
             "color:#FFFFFF;font-size:12px;line-height:16px;")
PILL = ("display:inline-block;margin:0 6px 6px 0;padding:4px 10px;border-radius:999px;background:#F8F3FB;"
        "color:#42165C;font-size:12px;line-height:16px;")
A = "color:#42165C;text-decoration:none;"


def a(url, text, extra=""):
    return '<a href="%s" style="%s%s">%s</a>' % (e(url), A, extra, e(text)) if url else e(text)


def button(url, text, solid, big=False):
    pad = "padding:12px 20px;font-size:14px;" if big else "padding:9px 16px;font-size:13px;"
    col = "background:#42165C;color:#FFFFFF;" if solid else "background:#FFFFFF;color:#42165C;"
    return ('<a href="%s" style="display:inline-block;margin:6px 8px 6px 0;%sborder-radius:8px;font-weight:bold;'
            'text-decoration:none;%sborder:2px solid #42165C;">%s</a>' % (e(url), pad, col, e(text)))


def section(kicker, title, sub):
    return ('<tr><td style="padding:34px 32px 6px 32px;"><div style="color:#9C27B0;font-size:12px;letter-spacing:0.3px;'
            'font-weight:bold;">%s</div><div style="color:#1F1A24;font-size:22px;line-height:28px;font-weight:bold;'
            'margin-top:4px;">%s</div><div style="color:#6B6670;font-size:14px;line-height:21px;margin-top:6px;">%s</div>'
            '</td></tr>' % (e(kicker), e(title), e(sub)))


def card(c, future=False):
    pills = "".join('<span style="%s"><b>%s</b>&nbsp;%s</span>' % (PILL_DARK if i == 0 else PILL, fmt(v), e(lbl))
                    for i, (v, lbl) in enumerate(c["pills"]))
    if c.get("scout_passed"):
        pills += '<span style="%s">Scout passed</span>' % PILL
    links = [a(c["linkedin"], "LinkedIn")] + ([a(c["website"], "Website")] if c.get("website") else []) + (
        [a(c["harmonic_url"], "Harmonic")] if c.get("harmonic_url") else [])
    company = ('<span style="font-size:15px;color:#6B6670;">&nbsp;&nbsp;/&nbsp;&nbsp;%s</span>' % a(c["company_url"], c["company"])
               if c.get("company") else "")
    return ('<tr><td style="padding:12px 32px 0 32px;"><table width="100%" cellpadding="0" cellspacing="0" '
            'style="border:1px solid #E7E1EC;border-radius:10px;border-left:4px solid #9C27B0;"><tr><td style="padding:18px 20px;">'
            '<table width="100%" cellpadding="0" cellspacing="0"><tr><td style="">'
            '<span style="font-size:18px;line-height:24px;font-weight:bold;">' + a(c["linkedin"], c["name"], "color:#1F1A24;") +
            '</span>' + company + '</td><td align="right" valign="top" style="white-space:nowrap;"><span style="display:inline-block;'
            'padding:2px 8px;border:1px solid #9C27B0;border-radius:4px;color:#9C27B0;font-size:11px;letter-spacing:0.2px;">'
            + e(c["label"]) + '</span></td></tr></table>'
            + ('<div style="color:#6B6670;font-size:13px;line-height:19px;margin:4px 0 10px 0;">%s</div>' % e(c["subtitle"])
               if c.get("subtitle") else "")
            + '<div>' + pills + '</div><div style="color:#1F1A24;font-size:14px;line-height:22px;margin-top:6px;">'
            '<b style="color:#42165C;">%s</b> %s</div>' % ("Why reach out now:" if future else "Why it's exciting:", e(c["why"]))
            + '<div style="font-size:13px;margin-top:10px;">' + " &nbsp;·&nbsp; ".join(links) + '</div></td></tr></table></td></tr>')


def also_row(r):
    company = (' <span style="color:#6B6670;">/ %s</span>' % a(r["company_url"], r["company"])) if r.get("company") else ""
    return ('<tr><td style="padding:10px 0;border-bottom:1px solid #E7E1EC;" valign="top"><div style="font-size:14px;'
            'line-height:20px;"><b>' + a(r["linkedin"], r["name"], "color:#1F1A24;") + '</b>' + company + '</div>'
            '<div style="font-size:13px;line-height:19px;color:#6B6670;margin-top:2px;">' + e(r["line"]) + '</div></td>'
            '<td style="padding:10px 0 10px 12px;border-bottom:1px solid #E7E1EC;white-space:nowrap;" valign="top" align="right">'
            '<span style="font-size:15px;font-weight:bold;color:#42165C;">' + fmt(r["score"]) + '</span>'
            '<div style="font-size:11px;color:#6B6670;">' + e(r["label"]) + '</div></td></tr>')


def derived(content, cand, cfg, recips):
    """Everything in the email that is computed, not written: subject, preheader, greeting, stats, links."""
    code = content["market"]
    m = cfg["markets"][code]
    pl = cand["plan"]
    hot, fut, also = content["hot"], content["future"], content["also"]
    n, k = len(hot) + len(also), len(fut)
    subj = "TUF Weekly · %s · %d founder%s worth a look" % (m["name"], n, "" if n == 1 else "s")
    if k:
        subj += " + %d future founder%s" % (k, "" if k == 1 else "s")
    subj += " (%s)" % pl["label"]
    test = pl.get("mode") != "live"
    if test:
        subj = "[TEST] " + subj
    top = sorted(hot, key=lambda c: -c["score"])[:3]
    tops = ["%s (%s)" % (c["name"], fmt(c["score"])) for c in top]
    if len(tops) == 1:
        pre = "%s leads a quiet %s delta this week." % (tops[0], m["name"])
    elif tops:
        pre = "%s lead this week's %s delta." % (oxford(tops), m["name"])
    else:
        pre = "This week's %s delta from TUF." % m["name"]
    r = recips.get(code, {})
    return {"subject": subj, "preheader": pre, "greeting": "Hi %s," % oxford(r.get("greet", [])),
            "to": [TODOR] if test else r.get("to", []), "bcc": [] if test else r.get("bcc", []),
            "live_to": r.get("to", []), "live_bcc": r.get("bcc", []), "test": test,
            "clay_url": CLAY_WS + m["home_table"],
            "scout_url": HARMONIC + "list/" + m["scout_list_urn"] if m.get("scout_list_urn") else "",
            "stats": cand["stats"], "label": pl["label"], "name": m["name"], "list_name": m["scout_list_name"],
            "recipient_names": r.get("names", [])}


def render(content, cand, cfg, recips):
    d = derived(content, cand, cfg, recips)
    st = d["stats"]
    people = "%d %s" % (st["scout_read"], "person" if st["scout_read"] == 1 else "people")
    rows = []
    if d["test"]:
        rows.append('<tr><td style="padding:10px 32px;background:#FFF4D6;color:#6B4E00;font-size:13px;line-height:19px;">'
                    'Test send. %s only, to you only. Once you approve it, the weekly version goes to %s.</td></tr>'
                    % (e(d["name"]), e(oxford(d["recipient_names"]) or "the market team")))
    rows.append('<tr><td style="background:#140D0A;padding:22px 28px;"><table width="100%" cellpadding="0" cellspacing="0"><tr>'
                '<td width="70" valign="middle"><img src="' + LOGO + '" width="64" height="64" alt="TUF" style="display:block;'
                'width:64px;height:64px;border-radius:14px;border:2px solid #E2452A;"/></td><td valign="middle" style="padding-left:14px;">'
                '<div style="color:#FFFFFF;font-size:40px;line-height:40px;font-weight:900;letter-spacing:5px;">TUF</div>'
                '<div style="color:#F4B8A8;font-size:13px;margin-top:6px;">Todor Ultra Fast · your venture scout</div></td>'
                '<td valign="middle" align="right" style="color:#D9CFCB;font-size:12px;line-height:18px;"><div style="color:#FFFFFF;'
                'font-weight:bold;font-size:14px;">%s</div>%s<br/>Weekly dealflow · LAUNCHub</td></tr></table></td></tr>'
                % (e(d["name"]), e(d["label"])))
    rows.append('<tr><td style="height:3px;background:#E2452A;background-image:linear-gradient(90deg,#E2452A,#9C27B0);'
                'font-size:0;line-height:0;">&nbsp;</td></tr>')
    intro = ("%s<br/><br/>Here's your %s delta for the week. TUF went through <b>%d new row%s</b> in the Clay table and "
             "<b>%s</b> the Harmonic Scout added, and kept the ones worth your time." %
             (e(d["greeting"]), e(d["name"]), st["new_in_clay"], "" if st["new_in_clay"] == 1 else "s", people))
    if content.get("heads_up"):
        intro += '<br/><br/><span style="color:#6B6670;">%s</span>' % e(content["heads_up"])
    rows.append('<tr><td style="padding:28px 32px 4px 32px;color:#1F1A24;font-size:15px;line-height:24px;">%s</td></tr>' % intro)
    btns = lambda big: button(d["clay_url"], "Open the %s table in Clay" % d["name"], True, big) + (
        button(d["scout_url"], "Open the Scout list in Harmonic", False, big) if d["scout_url"] else "")
    rows.append('<tr><td style="padding:8px 32px 0 32px;">%s</td></tr>' % btns(False))
    tiles = [(st["new_in_clay"], "New in Clay"), (st["founders"], "Founders"), (st["scored6"], "Scored 6+"),
             (st["scout_picks"], "Scout picks")]
    rows.append('<tr><td style="padding:14px 32px 0 32px;"><table width="100%" cellpadding="0" cellspacing="0" '
                'style="background:#F8F3FB;border-radius:10px;"><tr>' + "".join(
                    '<td width="25%%" align="center" style="padding:14px 4px;"><div style="font-size:26px;line-height:30px;'
                    'font-weight:bold;color:#42165C;">%d</div><div style="font-size:12px;line-height:16px;color:#6B6670;'
                    'margin-top:4px;">%s</div></td>' % (v, lbl) for v, lbl in tiles) + '</tr></table></td></tr>')
    rows.append(section("01 / Founders", "Hot founders this week",
                        "Clay's best-scored founders (Overall = 0.7 × Founder + 0.3 × Product, out of 10) and the "
                        "Scout's top-rated founders, highest first."))
    rows += [card(c) for c in content["hot"]]
    fut = content["future"]
    nscout = sum(1 for c in fut if "Scout" in c["label"])
    intro_f = ("People who haven't started a company yet but look like they will: senior operators and researchers at strong "
               "tech companies. Knowing them before they incorporate is the earliest edge we can get.")
    if not fut:
        rows.append(section("02 / Future founders", "Future founders to watch",
                            "The %s Scout found no future founders this week." % d["name"]))
    else:
        if nscout == len(fut):
            src = {1: "This one comes", 2: "Both come"}.get(nscout, "All %s come" % WORDS[nscout]) + " from the Harmonic Scout."
        elif nscout == 0:
            src = {1: "This one comes", 2: "Both come"}.get(len(fut), "All %s come" % WORDS[len(fut)]) + " from Clay."
        else:
            src = "%s come%s from the Harmonic Scout and %s from Clay." % (
                WORDS[nscout].capitalize(), "s" if nscout == 1 else "", WORDS[len(fut) - nscout])
        rows.append(section("02 / Future founders", "Future founders to watch", intro_f + " " + src))
        rows += [card(c, future=True) for c in fut]
    also = content["also"]
    if also:
        lo, hi = min(r["score"] for r in also), max(r["score"] for r in also)
        sub = ("Scored %s to %s." % (fmt(lo), fmt(hi)) if fmt(lo) != fmt(hi) else "Scored %s." % fmt(lo)) + \
            " Skim and flag anyone who stands out."
    else:
        sub = "Nothing else new to skim this week."
    rows.append(section("03 / Also new", "Also new, worth a skim", sub))
    if also:
        rows.append('<tr><td style="padding:4px 32px 0 32px;"><table width="100%" cellpadding="0" cellspacing="0">'
                    + "".join(also_row(r) for r in also) + '</table></td></tr>')
    rows.append('<tr><td style="padding:30px 32px 6px 32px;"><div style="color:#1F1A24;font-size:18px;font-weight:bold;'
                'margin-bottom:6px;">Go deeper</div><div style="color:#6B6670;font-size:14px;line-height:21px;margin-bottom:10px;">'
                "First time here? Open the table once, sort by Overall Weighted Score and work through the backlog. After that, "
                "this email is your weekly delta: only what's new.</div>%s</td></tr>" % btns(True))
    rows.append('<tr><td style="padding:24px 32px 18px 32px;"><table cellpadding="0" cellspacing="0"><tr><td width="44" '
                'valign="middle"><img src="' + LOGO + '" width="40" height="40" alt="TUF" style="display:block;width:40px;'
                'height:40px;border-radius:10px;border:1px solid #E2452A;"/></td><td valign="middle" style="padding-left:12px;'
                'font-size:13px;line-height:19px;color:#1F1A24;"><b>TUF</b> · Todor Ultra Fast<br/><span style="color:#6B6670;">'
                'Your venture scout at LAUNCHub. Back next Friday.</span></td></tr></table></td></tr>')
    rows.append('<tr><td style="padding:26px 32px 30px 32px;border-top:1px solid #E7E1EC;color:#6B6670;font-size:12px;'
                'line-height:18px;"><b style="color:#42165C;">TUF · Todor Ultra Fast</b> is LAUNCHub\'s always-on venture scout.'
                '<br/>Sources this week: Harmonic saved searches scored in Clay (%s table) and the Harmonic Scout list &#34;%s&#34;. '
                "Clay's Overall score = 0.7 × Founder + 0.3 × Product, out of 10. The Scout's score is its own composite, out of 10."
                "<br/><br/>Hit reply with feedback. It shapes next week's picks.</td></tr>" % (e(d["name"]), e(d["list_name"])))
    body = ('<div style="display:none;max-height:0;overflow:hidden;">%s</div><table width="100%%" cellpadding="0" '
            'cellspacing="0" style="background:#F4F1F7;"><tr><td align="center" style="padding:24px 12px;font-family:'
            'Helvetica,Arial,sans-serif;"><table width="640" cellpadding="0" cellspacing="0" style="width:100%%;max-width:640px;'
            'background:#FFFFFF;border-radius:14px;overflow:hidden;">%s</table></td></tr></table>'
            % (e(d["preheader"]), "\n".join(rows)))
    page = ('<!doctype html><html><head><meta charset="utf-8"><title>%s</title></head><body style="margin:0;padding:0;">%s'
            '</body></html>' % (e(d["subject"]), body))
    return page, body, d


# ---------------------------------------------------------------- gate 1: check
KILL = ["most ambitious", "game-changing", "disruptive", "revolutionary", "world-class", "thrilled", "excited to",
        "amazing", "incredible", "cutting-edge", "groundbreaking", "rockstar", "unicorn-in-the-making"]
SYSTEM_TALK = re.compile(r"\b(clay|scout|harmonic)('s)?\s+(score|scores|scored|rating|rationale|data|flags?)\b|"
                         r"\b(data gap|no data|missing (score|data)|our (model|system|pipeline))\b", re.I)
SENT_SPLIT = re.compile(r"(?<=[.?])\s+(?=[A-Z\"'(])")


def voice(text, where):
    probs = []
    if "—" in text or "–" in text or re.search(r"\S - \S", text):
        probs.append("%s: long dash" % where)
    if "!" in text:
        probs.append("%s: exclamation mark" % where)
    for w in KILL:
        if w in text.lower():
            probs.append("%s: kill-list word %r" % (where, w))
    if SYSTEM_TALK.search(text):
        probs.append("%s: explains the system (%r); describe the founder, not the data" % (where, SYSTEM_TALK.search(text).group(0)))
    if re.search("[\U0001F300-\U0001FAFF☀-➿]", text):
        probs.append("%s: emoji" % where)
    if re.search(r"\b[a-z]+,? [a-z]+ and [a-z]+\b", text) and False:  # Oxford comma is left to review (too many false hits)
        pass
    return probs


def check(content, cand, cfg, recips, strict_caveat=True):
    """Gate 1. Returns (errors, warnings)."""
    errs, warns = [], []
    people = cand["people"]
    code = content["market"]
    m = cfg["markets"][code]
    shown = {}
    for sec in ("hot", "future", "also"):
        for i, c in enumerate(content[sec]):
            where = "%s[%d] %s" % (sec, i, c.get("name"))
            if c["key"] in shown:
                errs.append("%s: shown twice (also in %s)" % (where, shown[c["key"]]))
            shown[c["key"]] = sec
            p = people.get(c["key"])
            if not p:
                errs.append("%s: not in candidates (facts only from the source files)" % where)
                continue
            ref = p["card"]
            for f in ("name", "linkedin", "company_url"):
                if (c.get(f) or "") != (ref.get(f) or ""):
                    errs.append("%s: %s changed from the source (%r -> %r)" % (where, f, ref.get(f), c.get(f)))
            if abs(c["score"] - p["score"]) > 0.001:
                errs.append("%s: score %s does not match the source %s" % (where, c["score"], p["score"]))
            if sec == "also":
                want = {"Clay + Scout": "Both"}.get(ref["label"], ref["label"])
                if c["label"] != want:
                    errs.append("%s: label %r, sources say %r" % (where, c["label"], want))
                words = len(c["line"].split())
                if not c["line"].strip():
                    errs.append("%s: empty line" % where)
                if words > cfg["also_max_words"]:
                    errs.append("%s: %d words (limit %d)" % (where, words, cfg["also_max_words"]))
                ns = len(SENT_SPLIT.split(c["line"].strip()))
                if ns > 2:
                    errs.append("%s: %d sentences (one, at most two short ones)" % (where, ns))
                elif ns == 2:
                    warns.append("%s: two sentences; one is preferred" % where)
                errs += voice(c["line"], where)
            else:
                if c["label"] != ref["label"]:
                    errs.append("%s: label %r, sources say %r" % (where, c["label"], ref["label"]))
                if [list(x) for x in c["pills"]] != [list(x) for x in ref["pills"]]:
                    errs.append("%s: score pills changed from the source" % where)
                if c.get("harmonic_url", "") != ref.get("harmonic_url", ""):
                    errs.append("%s: Harmonic link changed from the source" % where)
                why = c.get("why", "").strip()
                n = len(SENT_SPLIT.split(why)) if why else 0
                if not why:
                    errs.append("%s: empty why" % where)
                elif n < 2 or n > 6:
                    errs.append("%s: why has %d sentences (2 to 6)" % (where, n))
                if len(why.split()) > 110:
                    errs.append("%s: why has %d words (max 110)" % (where, len(why.split())))
                if sec == "hot" and why and "caveat" not in why.lower():
                    warns.append("%s: no 'caveat' in the why; the review must confirm the card is balanced" % where)
                errs += voice(why, where)
    for sec in ("hot", "also"):
        sc = [c["score"] for c in content[sec]]
        if sc != sorted(sc, reverse=True):
            errs.append("%s: not ordered highest first" % sec)
    if len(content["hot"]) > cfg["hot_cap"]:
        errs.append("hot: %d cards (cap %d)" % (len(content["hot"]), cfg["hot_cap"]))
    if len(content["future"]) > cfg["future_cap"]:
        errs.append("future: %d cards (cap %d)" % (len(content["future"]), cfg["future_cap"]))
    for c in content["also"]:
        if c["score"] < cfg["also_floor"] - 0.001:
            errs.append("also %s: %s is below the floor %s" % (c["name"], c["score"], cfg["also_floor"]))
    cap = m.get("also_cap", cfg["also_cap_default"])
    nonguar = [c for c in content["also"] if not people.get(c["key"], {}).get("guaranteed")]
    if len(nonguar) > cap:
        errs.append("also: %d rows besides guaranteed Scout founders (cap %d)" % (len(nonguar), cap))
    excl = {x["key"]: x for x in content.get("excluded", [])}
    for k, p in people.items():
        if k not in shown and k not in excl:
            errs.append("%s: neither shown nor excluded with a reason" % p["name"])
        if k in excl and not excl[k].get("reason"):
            errs.append("%s: excluded without a reason" % p["name"])
        if p.get("guaranteed") and k not in shown:
            r = excl.get(k, {}).get("reason")
            if r not in ("already_sent", "not_founder", "no_market_roots", "wrong_company"):
                errs.append("%s: Scout founder Clay missed (Composite %s) must be shown (reason %r is not allowed)"
                            % (p["name"], p["composite"], r))
    if content.get("heads_up"):
        errs += voice(content["heads_up"], "heads_up")
    r = recips.get(code)
    if not r or not r.get("to") or not r.get("greet"):
        errs.append("recipients for %s missing in %s" % (code, RECIPIENTS))
    else:
        for x in r.get("to", []) + r.get("bcc", []):
            if not x.endswith("@launchub.com"):
                errs.append("recipient outside launchub.com: %s" % x)
    if not m.get("scout_list_urn"):
        warns.append("no Scout list URN for %s in markets.json: the Harmonic button is left out" % code)
    for f in cand.get("flags", []):
        warns.append(f)
    return errs, warns


# ---------------------------------------------------------------- draft comparison
class _Norm(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.text, self.urls, self.skip = [], [], 0

    def handle_starttag(self, tag, attrs):
        at = dict(attrs)
        if self.skip or (tag == "div" and "gmail_signature" in (at.get("class") or "")):
            self.skip += 1 if tag == "div" else 0
            return
        if tag == "a" and at.get("href"):
            self.urls.append(at["href"].strip())
        if tag == "img" and at.get("src"):
            self.urls.append(at["src"].strip())

    def handle_endtag(self, tag):
        if self.skip and tag == "div":
            self.skip -= 1

    def handle_data(self, data):
        if not self.skip:
            self.text.append(data)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)


def normalize(h):
    h = re.sub(r"<title>.*?</title>", "", h, flags=re.S | re.I)
    h = h.split('<div class="gmail_signature"')[0].split("<div class=\"gmail_signature\"")[0]
    p = _Norm()
    p.feed(h)
    parts = [re.sub(r"\s+", " ", x.replace("\xa0", " ")).strip() for x in p.text]
    text = " ".join(x for x in parts if x)
    return text, p.urls


def find_draft_fields(obj):
    out = {}

    def walk(o):
        if isinstance(o, dict):
            for k, v in o.items():
                kl = k.lower()
                if kl in ("body", "html", "body_html", "htmlbody") and isinstance(v, str) and "<" in v and "body" not in out:
                    out["body"] = v
                elif kl == "subject" and isinstance(v, str) and "subject" not in out:
                    out["subject"] = v
                elif kl in ("to", "bcc", "cc") and isinstance(v, list) and kl not in out:
                    out[kl] = [x if isinstance(x, str) else x.get("email") or x.get("address") or "" for x in v]
                else:
                    walk(v)
        elif isinstance(o, list):
            for x in o:
                walk(x)
    walk(obj)
    return out


def verify_draft(draft_text, body, d):
    try:
        fields = find_draft_fields(json.loads(draft_text))
    except ValueError:
        fields = {"body": draft_text}
    probs = []
    if "body" not in fields:
        return ["no HTML body found in the draft file"]
    t1, u1 = normalize(fields["body"])
    t2, u2 = normalize(body)
    if t1 != t2:
        i = next((i for i in range(min(len(t1), len(t2))) if t1[i] != t2[i]), min(len(t1), len(t2)))
        probs.append("text differs at char %d: draft %r vs render %r" % (i, t1[max(0, i - 40):i + 60], t2[max(0, i - 40):i + 60]))
    if u1 != u2:
        diff = [x for x in u1 if x not in u2][:3] + [x for x in u2 if x not in u1][:3]
        probs.append("links differ (%d vs %d): %s" % (len(u1), len(u2), diff))
    if "subject" in fields and fields["subject"] != d["subject"]:
        probs.append("subject differs: %r vs %r" % (fields["subject"], d["subject"]))
    for k in ("to", "bcc"):
        if k in fields and sorted(x.lower() for x in fields[k]) != sorted(x.lower() for x in d[k]):
            probs.append("%s differs: %s vs %s" % (k, fields[k], d[k]))
    if "to" not in fields:
        probs.append("draft file has no recipients: save the full get_draft result")
    if fields.get("cc"):
        probs.append("draft has cc recipients: %s" % fields["cc"])
    return probs


# ---------------------------------------------------------------- per-market file plumbing
def load_market(run, code, cfg):
    md = os.path.join(run, code)
    return (jload(os.path.join(md, "content.json")), jload(os.path.join(md, "candidates.json")),
            jload(RECIPIENTS, {}))


def cmd_render(run, code, cfg):
    content, cand, recips = load_market(run, code, cfg)
    page, body, d = render(content, cand, cfg, recips)
    md = os.path.join(run, code)
    open(os.path.join(md, "email.html"), "w", encoding="utf-8").write(page)
    open(os.path.join(md, "email.body.html"), "w", encoding="utf-8").write(body)
    jdump({k: d[k] for k in ("subject", "preheader", "to", "bcc", "test")}, os.path.join(md, "envelope.json"))
    print(json.dumps({k: d[k] for k in ("subject", "to", "bcc")}, ensure_ascii=False))


def cmd_check(run, code, cfg):
    content, cand, recips = load_market(run, code, cfg)
    errs, warns = check(content, cand, cfg, recips)
    for w in warns:
        print("WARN  " + w)
    for x in errs:
        print("ERROR " + x)
    print("CHECK %s %s (%d errors, %d warnings)" % (code, "PASS" if not errs else "FAIL", len(errs), len(warns)))
    return 0 if not errs else 1


def content_hash(run, code):
    import hashlib
    return hashlib.sha256(open(os.path.join(run, code, "content.json"), "rb").read()).hexdigest()[:16]


def cmd_preflight(run, code, cfg):
    content, cand, recips = load_market(run, code, cfg)
    errs, _ = check(content, cand, cfg, recips)
    rv = jload(os.path.join(run, code, "review.json"), {})
    if not rv.get("rounds"):
        errs.append("no review.json with at least one review round")
    elif rv.get("status") != "clean":
        errs.append("review status is %r, not 'clean'" % rv.get("status"))
    elif rv.get("content_hash") and rv["content_hash"] != content_hash(run, code):
        errs.append("content.json changed after the last review (hash %s, reviewed %s)" % (content_hash(run, code), rv["content_hash"]))
    res = {"market": code, "status": "PASS" if not errs else "FAIL", "errors": errs, "content_hash": content_hash(run, code),
           "at": dt.datetime.now().isoformat(timespec="seconds")}
    jdump(res, os.path.join(run, code, "preflight.json"))
    print("PREFLIGHT %s %s" % (code, res["status"]) + "".join("\n  " + x for x in errs))
    return 0 if not errs else 1


def cmd_verify(run, code, draft_file, cfg):
    content, cand, recips = load_market(run, code, cfg)
    _, body, d = render(content, cand, cfg, recips)
    pf = jload(os.path.join(run, code, "preflight.json"), {})
    probs = verify_draft(open(draft_file, encoding="utf-8").read(), body, d)
    if pf.get("status") != "PASS" or pf.get("content_hash") != content_hash(run, code):
        probs.append("preflight is missing, failed, or older than content.json")
    jdump({"market": code, "result": "MATCH" if not probs else "MISMATCH", "problems": probs},
          os.path.join(run, code, "verify.json"))
    print(("MATCH %s" % code) if not probs else "MISMATCH %s\n  %s" % (code, "\n  ".join(probs)))
    return 0 if not probs else 1


def cmd_record(run, code, draft_id, cfg):
    v = jload(os.path.join(run, code, "verify.json"), {})
    if v.get("result") != "MATCH":
        sys.exit("refused: %s has no MATCH in verify.json" % code)
    env = jload(os.path.join(run, code, "envelope.json"))
    s = jload(os.path.join(run, "sent.json"), {"mode": cfg["mode"], "markets": {}})
    s["mode"] = "test" if env["test"] else "live"
    s["markets"][code] = {"draft_id": draft_id, "subject": env["subject"], "to": env["to"], "bcc": env["bcc"],
                          "sent_at": dt.datetime.now().isoformat(timespec="seconds")}
    jdump(s, os.path.join(run, "sent.json"))
    print("RECORDED %s (%s)" % (code, s["mode"]))


def cmd_report(run, cfg):
    sent = jload(os.path.join(run, "sent.json"), {"markets": {}})
    recips = jload(RECIPIENTS, {})
    for code in cfg["send_order"]:
        md = os.path.join(run, code)
        if not os.path.exists(os.path.join(md, "candidates.json")):
            print("%s: no data" % code)
            continue
        cand, cont = jload(os.path.join(md, "candidates.json")), jload(os.path.join(md, "content.json"), {})
        st = cand["stats"]
        print("%s: %s. %d / %d / %d-%d-%d / %s" % (code, ", ".join(recips.get(code, {}).get("names", [])) or "?",
                                                st["new_in_clay"], st["scout_read"], len(cont.get("hot", [])),
                                                len(cont.get("future", [])), len(cont.get("also", [])),
                                                "yes" if code in sent["markets"] else "no"))
        guar = [p["name"] for p in cand["people"].values() if p.get("guaranteed")]
        if guar:
            print("   Scout founders Clay missed (Composite 4.5+): %d" % len(guar))


# ---------------------------------------------------------------- fidelity test against a past email
def extract_sample(raw):
    """Rebuild content + candidates + recipients from a sent TUF weekly email (test helper)."""
    s = raw.replace("\r", "").replace("\xa0", " ").replace("&nbsp;", " ")
    un = html.unescape
    m = re.search(r'font-weight:bold;font-size:14px;">([^<]+)</div>([^<]+)<br/>Weekly dealflow', s)
    name, label = un(m.group(1)), un(m.group(2))
    greet = un(re.search(r'line-height:24px;">Hi ([^,<]+(?:, [^,<]+)*),<br/>', s).group(1))
    greet_names = [x.strip() for x in re.split(r", and |, | and ", greet)]
    nums = [int(x) for x in re.findall(r'font-weight:bold;color:#42165C;">(\d+)</div>', s)[:4]]
    rows_n = int(re.search(r"<b>(\d+) new rows?</b>", s).group(1))
    ppl = re.search(r"<b>(\d+) (?:people|person)</b>", s)
    clay_tab = re.search(r"tables/(t_[A-Za-z0-9]+)", s).group(1)
    scout = re.search(r"dashboard/list/(urn:harmonic:list:[0-9a-f-]+)", s)
    list_name = un(re.search(r"Harmonic Scout list &#34;(.+?)&#34;", s).group(1))
    heads = re.search(r'<br/><br/><span style="color:#6B6670;">(.+?)</span></td>', s)

    def sec_slice(k1, k2):
        i = s.index(k1)
        j = s.index(k2, i) if k2 in s[i:] else len(s)
        return s[i:j]

    card_re = re.compile(
        r'font-size:18px;line-height:24px;font-weight:bold;"><a href="([^"]*)"[^>]*>([^<]*)</a></span>'
        r'(?:<span style="font-size:15px;color:#6B6670;">\s*/\s*(?:<a href="([^"]*)"[^>]*>([^<]*)</a>|([^<]*))</span>)?'
        r'</td><td[^>]*><span[^>]*>([^<]*)</span></td></tr></tbody></table>'
        r'(?:<div style="color:#6B6670;font-size:13px;line-height:19px;margin:4px 0 10px 0;">([^<]*)</div>)?'
        r'<div>(.*?)</div><div style="color:#1F1A24;font-size:14px;line-height:22px;margin-top:6px;"><b[^>]*>[^<]*</b> (.*?)</div>'
        r'<div style="font-size:13px;margin-top:10px;">(.*?)</div>', re.S)

    def cards(chunk):
        out = []
        for g in card_re.findall(chunk):
            pills = [[float(v), un(lbl)] for v, lbl in re.findall(r"<b>([\d.]+)</b> ([^<]+)</span>", g[7])]
            links = dict((un(t), un(h)) for h, t in re.findall(r'<a href="([^"]*)"[^>]*>([^<]*)</a>', g[9]))
            out.append({"key": norm_li(un(g[0])) or "name:" + un(g[1]).lower(), "name": un(g[1]), "linkedin": un(g[0]),
                        "company": un(g[3] or g[4] or "").strip(), "company_url": un(g[2] or ""), "label": un(g[5]),
                        "subtitle": un(g[6] or ""), "pills": pills, "scout_passed": "Scout passed" in g[7],
                        "website": links.get("Website", ""), "harmonic_url": links.get("Harmonic", ""),
                        "score": max(p[0] for p in pills if p[1] in ("Overall", "Scout")), "why": un(g[8]).strip()})
        return out

    row_re = re.compile(r'<b><a href="([^"]*)"[^>]*>([^<]*)</a></b>(?: <span style="color:#6B6670;">/ (?:<a href="([^"]*)"[^>]*>'
                        r'([^<]*)</a>|([^<]*))</span>)?</div><div style="font-size:13px;line-height:19px;color:#6B6670;'
                        r'margin-top:2px;">(.*?)</div></td>.*?font-weight:bold;color:#42165C;">([\d.]+)</span><div[^>]*>([^<]*)</div>', re.S)
    hot = cards(sec_slice("01 / Founders", "02 / Future"))
    fut = cards(sec_slice("02 / Future", "03 / Also"))
    also = [{"key": norm_li(un(g[0])) or "name:" + un(g[1]).lower(), "name": un(g[1]), "linkedin": un(g[0]),
             "company": un(g[3] or g[4] or "").strip(), "company_url": un(g[2] or ""), "line": un(g[5]).strip(),
             "score": float(g[6]), "label": un(g[7])} for g in row_re.findall(sec_slice("03 / Also", "Go deeper"))]
    people = {}
    for c in hot + fut:
        people[c["key"]] = {"key": c["key"], "name": c["name"], "score": c["score"], "guaranteed": False,
                            "card": {k: c[k] for k in ("name", "linkedin", "company_url", "label", "pills", "harmonic_url")}}
    for r in also:
        people[r["key"]] = {"key": r["key"], "name": r["name"], "score": r["score"], "guaranteed": False,
                            "card": {"name": r["name"], "linkedin": r["linkedin"], "company_url": r["company_url"],
                                     "label": {"Both": "Clay + Scout"}.get(r["label"], r["label"]), "pills": [], "harmonic_url": ""}}
    code = "XX"
    cfg = load_cfg()
    for k, v in cfg["markets"].items():
        if v["name"] == name:
            code = k
    cfg["markets"][code] = dict(cfg["markets"].get(code, {}), name=name, home_table=clay_tab, scout_list_name=list_name,
                                scout_list_urn=scout.group(1) if scout else None)
    mode = "test" if s.find("Test send.") >= 0 else "live"
    cand = {"market": code, "plan": {"label": un(label).strip(), "mode": mode}, "people": people, "flags": [],
            "stats": {"new_in_clay": rows_n, "founders": nums[1], "scored6": nums[2], "scout_picks": nums[3],
                      "scout_read": int(ppl.group(1)) if ppl else 0}}
    content = {"market": code, "heads_up": un(heads.group(1)) if heads else "", "hot": hot, "future": fut, "also": also,
               "excluded": []}
    recips = {code: {"greet": greet_names, "to": ["x@launchub.com"], "bcc": [], "names": greet_names}}
    return content, cand, cfg, recips


def fidelity(path):
    raw = open(path, encoding="utf-8").read()
    content, cand, cfg, recips = extract_sample(raw)
    _, body, d = render(content, cand, cfg, recips)
    t1, u1 = normalize(raw)
    t2, u2 = normalize(body)
    print("market %s: hot %d, future %d, also %d" % (content["market"], len(content["hot"]), len(content["future"]), len(content["also"])))
    same = t1 == t2 and u1 == u2
    if t1 != t2:
        i = next((i for i in range(min(len(t1), len(t2))) if t1[i] != t2[i]), min(len(t1), len(t2)))
        print("TEXT DIFF at %d:\n  sent:  %r\n  ours:  %r" % (i, t1[max(0, i - 60):i + 80], t2[max(0, i - 60):i + 80]))
    if u1 != u2:
        print("LINK DIFF: sent %d, ours %d; only in sent %s; only in ours %s" % (
            len(u1), len(u2), [x for x in u1 if x not in u2][:4], [x for x in u2 if x not in u1][:4]))
    sub = re.search(r"<title>(.*?)</title>", raw)
    print("rendered subject: %s" % d["subject"])
    print("FIDELITY %s" % ("MATCH" if same else "DIFF"))
    errs, warns = check(content, cand, cfg, recips, strict_caveat=False)
    for w in warns:
        print("  warn: " + w)
    for x in errs:
        print("  gate-1 finding: " + x)
    return 0 if same else 1


# ---------------------------------------------------------------- selftest
def selftest():
    import tempfile
    assert window_label("2026-11-23", "2026-11-30") == "23 to 30 Nov 2026"
    assert window_label("2026-10-30", "2026-11-08") == "30 Oct to 8 Nov 2026"
    assert window_label("2026-12-25", "2027-01-01") == "25 Dec 2026 to 1 Jan 2027"
    assert oxford(["Alex", "Stan", "Todor"]) == "Alex, Stan, and Todor"
    cfg = load_cfg()
    assert cfg["markets"]["HR"]["clay_tables"][:2] == ["t_0thuq8ibXD2AwJ4otfn", "t_0tkfg4lJ9mqFBsedVBr"], cfg["markets"]["HR"]
    with tempfile.TemporaryDirectory() as runs:
        def sent(d, mode="live"):
            jdump({"mode": mode, "markets": {"RS": {}}}, os.path.join(runs, d, "sent.json"))
        sent("2026-10-16")
        assert plan(runs, "2026-10-21", cfg=cfg)["action"] == "skip"        # Wed after a Friday send
        p = plan(runs, "2026-10-26", cfg=cfg)                                # Mon after a missed Friday
        assert p["action"] == "run" and p["since"] == "2026-10-16" and p["label"] == "16 to 26 Oct 2026", p
        sent("2026-10-30")
        assert plan(runs, "2026-11-03", cfg=cfg)["action"] == "skip"
        assert plan(runs, "2026-11-08", cfg=cfg)["label"] == "30 Oct to 8 Nov 2026"
        sent("2026-11-13", mode="test")                                     # test sends don't count
        assert plan(runs, "2026-11-13", cfg=cfg)["since"] == "2026-10-30"
        assert plan(runs, "2026-11-03", force=True, cfg=cfg)["action"] == "run"
        assert lock(runs) == "LOCK OK" and lock(runs).startswith("LOCKED") and lock(runs, False) == "UNLOCKED"
        run = os.path.join(runs, "2026-11-27")
        jdump(plan(runs, "2026-11-27", cfg=cfg), os.path.join(run, "plan.json"))
        jdump({"keys": ["linkedin.com/in/old"]}, os.path.join(run, "prev.json"))
        d = "2026-11-25"
        clay = [{"name": "Ana A", "linkedin": "https://www.linkedin.com/in/ana/", "company": "Acme", "website": "https://acme.test",
                 "location": "Serbia", "archetype": "Technical founder", "overall": 6.3, "founder": 6, "product": 7,
                 "call_priority": 6, "is_founder": True, "added": d},
                {"name": "Old O", "linkedin": "linkedin.com/in/old", "overall": 7, "is_founder": True, "added": d},
                {"name": "Eng E", "linkedin": "linkedin.com/in/eng", "overall": 6.6, "founder": 6, "product": 7.5,
                 "is_founder": False, "added": d},
                {"name": "Low L", "linkedin": "linkedin.com/in/low", "overall": 3.1, "is_founder": True, "added": d},
                {"name": "Before B", "linkedin": "linkedin.com/in/before", "overall": 8, "is_founder": True, "added": "2026-10-01"}]
        scout = [{"name": "Ana A", "linkedin": "linkedin.com/in/ana", "person_id": 11, "composite": 5.3, "status": "Active Founder", "added": d},
                 {"name": "Sam S", "linkedin": "linkedin.com/in/sam", "person_id": 12, "company": "Beta", "company_id": 99,
                  "composite": 4.6, "status": "Active Founder", "added": d},
                 {"name": "Fay F", "linkedin": "linkedin.com/in/fay", "person_id": 13, "composite": 5.5, "status": "Future Founder", "added": d},
                 {"name": "Nq N", "linkedin": "linkedin.com/in/nq", "composite": 6.1, "status": "Not Qualified", "added": d}]
        jdump(clay, os.path.join(run, "RS", "clay.json"))
        jdump(scout, os.path.join(run, "RS", "scout.json"))
        cand = select(run, "RS", cfg)
        assert cand["stats"] == {"new_in_clay": 4, "founders": 3, "scored6": 3, "scout_read": 4, "scout_picks": 3}, cand["stats"]
        auto = cand["auto"]
        assert auto["hot"] == ["linkedin.com/in/ana"], auto              # Sam (4.6) is under the 5.0 promotion floor
        assert auto["also"] == ["linkedin.com/in/sam"], auto
        assert auto["future"] == ["linkedin.com/in/eng", "linkedin.com/in/fay"], auto
        reasons = {x["key"]: x["reason"] for x in auto["excluded"]}
        assert reasons == {"linkedin.com/in/old": "already_sent", "linkedin.com/in/nq": "scout_not_qualified",
                           "linkedin.com/in/low": "below_floor"}, reasons
        assert cand["people"]["linkedin.com/in/sam"]["guaranteed"]
        ana = cand["people"]["linkedin.com/in/ana"]["card"]
        assert ana["label"] == "Clay + Scout" and ana["pills"][0] == [6.3, "Overall"] and [5.3, "Scout"] in ana["pills"], ana
        jdump({"RS": {"greet": ["Alex", "Todor"], "to": ["colleague@launchub.com", TODOR], "bcc": [], "names": ["Alex"]}},
              os.path.join(runs, "recips.json"))
        recips = jload(os.path.join(runs, "recips.json"))
        content = jload(os.path.join(run, "RS", "content.json"))
        errs, _ = check(content, cand, cfg, recips)
        assert any("empty why" in x for x in errs), errs
        for c in content["hot"] + content["future"]:
            c["why"] = "Builds things in Belgrade. Caveat: early, with no revenue yet."
        for r in content["also"]:
            r["line"] = "Solo founder of Beta, a seed-stage tool for Belgrade retailers."
        content["hot"][0]["why"] += " Her Clay score is high."
        errs, _ = check(content, cand, cfg, recips)
        assert any("explains the system" in x for x in errs), errs
        content["hot"][0]["why"] = "Builds things in Belgrade. Caveat: early, with no revenue yet."
        errs, _ = check(content, cand, cfg, recips)
        assert errs == [], errs
        content["also"].pop(0)                                                 # dropping a guaranteed Scout founder
        errs, _ = check(content, cand, cfg, recips)
        assert any("must be shown" in x for x in errs), errs
        content = jload(os.path.join(run, "RS", "content.json"))
        for c in content["hot"] + content["future"]:
            c["why"] = "Builds things in Belgrade. Caveat: early, with no revenue yet."
        for r in content["also"]:
            r["line"] = "Solo founder of Beta, a seed-stage tool for Belgrade retailers."
        page, body, d = render(content, cand, cfg, recips)
        assert d["subject"] == "[TEST] TUF Weekly · Serbia · 2 founders worth a look + 2 future founders (30 Oct to 27 Nov 2026)", d["subject"]
        assert d["to"] == [TODOR] and d["bcc"] == [] and "Test send." in body
        assert d["preheader"] == "Ana A (6.3) leads a quiet Serbia delta this week.", d["preheader"]
        assert "<b>4 people</b>" in body and "One comes from the Harmonic Scout and one from Clay." in body, body
        draft = json.dumps({"draft": {"subject": d["subject"], "to": [{"email": TODOR}], "bcc": [],
                                      "body": body.replace("<tr>", "<tbody><tr>") + '<div class="gmail_signature">Best</div>'}})
        assert verify_draft(draft, body, d) == [], verify_draft(draft, body, d)
        bad = json.loads(draft)
        bad["draft"]["to"] = [{"email": "colleague@launchub.com"}]
        assert any("to differs" in x for x in verify_draft(json.dumps(bad), body, d))
        assert any("text differs" in x for x in verify_draft(draft.replace("Belgrade", "Novi Sad"), body, d))
    print("SELF-TEST OK tuf_weekly")


# ---------------------------------------------------------------- CLI
def main(argv):
    import argparse
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd")
    ap.add_argument("args", nargs="*")
    ap.add_argument("--runs", default=DEFAULT_RUNS)
    ap.add_argument("--run")
    ap.add_argument("--market")
    ap.add_argument("--today")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--email", action="append", default=[])
    ap.add_argument("--draft")
    ap.add_argument("--draft-id")
    o = ap.parse_args(argv)
    if o.cmd == "selftest":
        return selftest()
    if o.cmd == "fidelity":
        return max(fidelity(p) for p in o.args)
    cfg = load_cfg()
    if o.cmd == "plan":
        p = plan(o.runs, o.today, o.force, cfg)
        if p["action"] == "run":
            jdump(p, os.path.join(o.runs, p["today"], "plan.json"))
        print(json.dumps(p, indent=1))
        return 0
    if o.cmd in ("lock", "unlock"):
        r = lock(o.runs, o.cmd == "lock")
        print(r)
        return 0 if not r.startswith("LOCKED") else 3
    if o.cmd == "prev":
        r = prev(o.run, o.email)
        print("PREV %d people from %s" % (len(r["keys"]), ", ".join(r["sources"]) or "nothing (first live run)"))
        return 0
    if o.cmd == "select":
        c = select(o.run, o.market, cfg)
        a_ = c["auto"]
        print(json.dumps({"market": o.market, "stats": c["stats"], "hot": len(a_["hot"]), "future": len(a_["future"]),
                          "also": len(a_["also"]), "excluded": len(a_["excluded"]),
                          "guaranteed": [p["name"] for p in c["people"].values() if p.get("guaranteed")],
                          "flags": c["flags"]}, ensure_ascii=False))
        return 0
    if o.cmd == "render":
        return cmd_render(o.run, o.market, cfg)
    if o.cmd == "check":
        return cmd_check(o.run, o.market, cfg)
    if o.cmd == "preflight":
        return cmd_preflight(o.run, o.market, cfg)
    if o.cmd == "verify-draft":
        return cmd_verify(o.run, o.market, o.draft, cfg)
    if o.cmd == "record-sent":
        return cmd_record(o.run, o.market, o.draft_id, cfg)
    if o.cmd == "report":
        return cmd_report(o.run, cfg)
    if o.cmd == "hash":
        print(content_hash(o.run, o.market))
        return 0
    sys.exit(__doc__)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]) or 0)
