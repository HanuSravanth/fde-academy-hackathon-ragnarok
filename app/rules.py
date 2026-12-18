"""Rules read out of the documents, not typed in: rates, limits, circulars, endorsements and garage changes.

Each lookup returns the figure together with the clause it came from, so every answer can cite what decided it.
If LaneSure changes a figure in a document, the assistant's arithmetic changes with it.
"""
import os
import re
from datetime import date, timedelta

import openpyxl

from config import DOCS, TODAY
from ingest import DATE, parse_date

MONEY = r"₹\s*([\d,]+)"
MATERIAL_WORDS = {
    "plastic": r"plastic|nylon|bumper|grille|head ?lamp|head ?light|tail ?lamp|tail ?light|fog ?lamp|mirror",
    "rubber": r"rubber|wiring harness|floor carpet",
    "tyre": r"tyres?|tires?|tubes?",
    "battery": r"batter(?:y|ies)",
    "fibreglass": r"fib(?:re|er) ?glass|spoiler|body ?kit",
    "glass": r"glass|windshield|windscreen",
    "metal": r"metal|steel|bonnet|hood|doors?|fenders?|radiator|body ?shell|engine (?:long )?block|engine control unit|ecu",
}


def num(s):
    return int(s.replace(",", ""))


def material_in(q):
    for m, pat in MATERIAL_WORDS.items():  # fibreglass is listed before glass on purpose
        if re.search(rf"\b(?:{pat})\b", q, re.I):
            return m
    return None


def src(c):
    return f"{c['file']}, {c['locator']}"


class Rules:
    def __init__(self, chunks):
        self.chunks = chunks
        self.wordings = {}
        for c in chunks:
            if c["doc_type"] == "wording":
                self.wordings.setdefault(c["version"], {})[c["locator"]] = c
        self.starts = sorted((next(iter(w.values()))["effective_from"], v) for v, w in self.wordings.items())
        self.addons = {c["locator"]: c for c in chunks if c["doc_type"] == "addon_wording"}
        self.manual = {c["locator"]: c for c in chunks if c["doc_type"] == "manual"}
        self.sop = {c["locator"]: c for c in chunks if c["doc_type"] == "sop" and c["status"] == "in_force"}
        self.circulars = {}
        for c in chunks:
            if c["doc_type"] == "circular":
                self.circulars.setdefault(c["title"], []).append(c)
        self.region = {}
        for c in self.manual.values():
            m = re.search(r"Region ([A-Z]\w+-\d): The claims region made up of (.+?)\.", c["text"])
            if m:
                self.region[m.group(1)] = re.split(r", | and ", m.group(2))
        self._garages()

    # ----- wording -----
    def version_for(self, start):
        """Clause A2: the policy start date decides the wording, never the date of loss."""
        v = None
        for d, name in self.starts:
            if start >= d:
                v = name
        return v

    def clause(self, version, locator):
        return self.wordings[version][locator]

    def depreciation(self, version, material, age_months=None):
        """(rate in percent or None when the age is needed, deciding clause)."""
        c = self.clause(version, "Schedule A")
        if material == "metal":
            return (None if age_months is None else metal_rate(c["text"], age_months)), c
        return group_rate(c["text"], material), c

    def future_schedule(self):
        return next((c for c in self.chunks if c["doc_type"] == "rate_addendum" and "Schedule A" in c["locator"]), None)

    def compulsory(self, version, cc):
        c = self.clause(version, "Schedule B")
        m = re.search(r"Up to and including ([\d,]+) cc " + MONEY + r" Above [\d,]+ cc " + MONEY, c["text"])
        return num(m.group(2)) if cc <= num(m.group(1)) else num(m.group(3)), c

    def consumables_cap(self, version):
        c = self.clause(version, "clause C4A")
        m = re.search(r"up to " + MONEY, c["text"])
        return (num(m.group(1)) if m else None), c

    def total_loss_pct(self, version):
        c = self.clause(version, "clause C7")
        return int(re.search(r"exceeds (\d+)% of the IDV", c["text"]).group(1)), c

    def intimation(self, version):
        """(days, how the clause says it, clause)."""
        c = self.clause(version, "clause F1")
        n, unit = re.search(r"within (\d+) (hours|days) of the loss", c["text"]).groups()
        return (int(n) / 24 if unit == "hours" else int(n)), f"{n} {unit}", c

    def nil_dep_claims(self):
        c = self.addons["clause N3"]
        return {"one": 1, "two": 2, "three": 3, "four": 4}[re.search(r"first (\w+) own-damage claims", c["text"]).group(1)], c

    def ncb(self, version, years):
        c = self.clause(version, "Schedule C")
        table = {int(a): int(b) for a, b in re.findall(r"\b(\d)(?: or more)? (\d+)%", c["text"])}
        return table.get(min(years, max(table))), c

    # ----- circulars -----
    def in_force(self, chunks, on):
        c = chunks[0]
        return c["effective_from"] <= on and not (c["effective_to"] and on >= c["effective_to"])

    def relief(self, cause, city, loss):
        """The relief circular that covers this loss: cause, city and dates must all match."""
        if not cause.startswith("flood"):
            return None
        for cs in self.circulars.values():
            text = " ".join(c["text"] for c in cs)
            scope = re.search(r"between " + DATE + " and " + DATE + r" in ([A-Z][\w, ]+?)\.", text)
            days = re.search(r"intimated within (\d+) days of the loss is treated as intimated on time", text)
            if scope and days and city in re.split(r", | and ", scope.group(3)) \
                    and parse_date(scope.group(1)) <= loss <= parse_date(scope.group(2)):
                return int(days.group(1)), next(c for c in cs if "treated as intimated on time" in c["text"]), cs[0]
        return None

    def photo_limit(self, cause, on, city=None):
        """(limit, deciding chunk, the chain read). The latest circular in force on the date wins; otherwise SOP section 4."""
        chain = [cs for cs in self.circulars.values() if re.search("photo assessment", cs[0]["text"], re.I)]
        if not cause.startswith("flood"):
            live = [(cs[0]["effective_from"], c) for cs in chain for c in cs
                    if self.in_force(cs, on) and re.search(r"collision claim may be assessed on photographs when the garage estimate is up to ₹", c["text"])]
            if live:
                c = max(live, key=lambda x: x[0])[1]
                return num(re.search(r"up to " + MONEY, c["text"]).group(1)), c, chain
        c = self.sop["section 4"]
        return num(re.search(r"estimate exceeds " + MONEY, c["text"]).group(1)), c, chain

    def approver(self, payable, total_loss, cause, city, intimated, on):
        """(role, deciding chunks). SOP section 5 unless a circular for the region, or the region's own memo, varies it."""
        sop = self.sop["section 5"]
        ex = num(re.search(r"Claims Executive approves a payable amount up to " + MONEY, sop["text"]).group(1))
        mg = num(re.search(r"Claims Manager approves up to " + MONEY, sop["text"]).group(1))
        why = [sop]
        if total_loss:
            return "Head of Claims", why, None
        if cause.startswith("flood"):
            for cs in self.circulars.values():
                text = " ".join(c["text"] for c in cs)
                win = re.search(r"intimated on or after " + DATE + " and before " + DATE, text)
                lim = re.search(r"Claims Executive approves a payable amount up to " + MONEY, text)
                if win and lim and city in text and cs[0]["effective_from"] <= on \
                        and parse_date(win.group(1)) <= intimated < parse_date(win.group(2)):
                    ex, why = num(lim.group(1)), [next(c for c in cs if lim.group(0) in c["text"]), sop]
            for c in self.chunks:  # manual 2.6: a regional memo counts only in the region that issued it
                if c["doc_type"] == "regional_memo" and city in self.region.get(c["region"], []):
                    m = re.search(r"intimated on or after " + DATE + r".*?Claims Executive may approve a payable amount up to " + MONEY, c["text"])
                    if m and intimated >= parse_date(m.group(1)):
                        ex, why = num(m.group(2)), [c, sop]
        role = "Claims Executive" if payable <= ex else "Claims Manager" if payable <= mg else "Head of Claims"
        return role, why, ex

    # ----- towing -----
    def metro_cities(self):
        c = self.manual["section 1.14"]
        return re.split(r", | and ", re.search(r"no wider area: (.+?)\.", c["text"]).group(1)), c

    def towing(self, metro, on):
        """Section 7.3, then every approved endorsement to it in force on the date. Proposed and withdrawn ones are skipped."""
        base = self.manual["section 7.3"]
        a, b = re.search(r"up to " + MONEY + r" per claim when .*?Metro City, and up to " + MONEY, base["text"]).groups()
        limit, deciding = num(a) if metro else num(b), base
        for c in sorted((c for c in self.manual.values() if "amends section 7.3" in c["locator"]), key=lambda c: c["effective_from"]):
            ended = c["effective_to"] and on >= c["effective_to"]
            same = ("outside a Metro City" in c["text"]) != metro
            if c["status"] in ("in_force", "future", "withdrawn") and c["effective_from"] <= on and not ended and same:
                limit, deciding = num(re.search(MONEY, c["text"]).group(1)), c
        return limit, deciding, base

    # ----- garages -----
    def _garages(self):
        path = next(os.path.join(DOCS, f) for f in os.listdir(DOCS) if "Network_Garages" in f)
        ws = openpyxl.load_workbook(path, data_only=True).worksheets[0]
        self.register_file = os.path.basename(path)
        self.register_date = parse_date(re.search(r"as of " + DATE, str(ws["A1"].value)).group(1))
        self.register = {r[0]: {"name": r[1], "city": r[2], "cashless": r[3] == "Yes", "since": str(r[4])}
                         for r in ws.iter_rows(min_row=3, values_only=True) if r[0]}
        self.events = {}  # garage -> [(date, cashless from then, bulletin chunk)]
        for c in (c for c in self.chunks if c["doc_type"] == "bulletin"):
            g = re.search(r"garage (G-\d+)", c["text"], re.I)
            if not g:
                continue
            fix = re.search(r"Correction.*?(returned to|suspended|joined).*?from " + DATE + ", not " + DATE, c["text"])
            if fix:  # a correction moves the date of the event it corrects
                new, old = parse_date(fix.group(2)), parse_date(fix.group(3))
                ev = self.events.get(g.group(1), [])
                self.events[g.group(1)] = [e for e in ev if e[0] != old] + [(new, fix.group(1) != "suspended", c)]
                continue
            m = re.search(r"From " + DATE + r", garage G-\d+ .*?(is suspended from|is back in|has joined) the cashless network", c["text"])
            if m:
                self.events.setdefault(g.group(1), []).append((parse_date(m.group(1)), "suspended" not in m.group(2), c))

    def cashless(self, gid, on):
        """(yes or no, the register row or bulletin that decides it). Register on its date, changed by bulletins up to the day asked."""
        g = self.register.get(gid)
        if not g:
            return None, None
        ev = sorted(self.events.get(gid, []), key=lambda e: e[0])
        before = [e for e in ev if e[0] <= on]
        if before and not (on >= self.register_date > before[-1][0] and g["cashless"] != before[-1][1]):
            return before[-1][1], before[-1][2]
        if on < self.register_date and ev and ev[0][0] <= self.register_date:
            return not ev[0][1], ev[0][2]  # the first change tells us what held before it
        return g["cashless"], None

    def changes_after(self, gid, on):
        return [e for e in sorted(self.events.get(gid, []), key=lambda e: e[0]) if e[0] > on]


def group_rate(text, material):
    label = {"plastic": "Rubber, nylon and plastic parts", "rubber": "Rubber, nylon and plastic parts", "tyre": "Tyres, tubes and batteries",
             "battery": "Tyres, tubes and batteries", "fibreglass": "Fibreglass components", "glass": "Parts made of glass"}[material]
    r = re.search(re.escape(label) + r":? (\d+%|Nil)", text).group(1)
    return 0 if r == "Nil" else int(r[:-1])


def metal_rate(text, months):
    for hi, unit, rate in re.findall(r"not exceeding (\d+) (months?|years?) (\d+)%", text, re.I):
        if months <= int(hi) * (12 if unit.startswith("year") else 1):
            return int(rate)
    return int(re.search(r"Exceeding 10 years (\d+)%", text).group(1))


def months_between(a, b):
    """Completed months, clause B5."""
    return (b.year - a.year) * 12 + b.month - a.month - (b.day < a.day)


def week_before(d):
    return d - timedelta(days=7)


def day(d):
    d = date.fromisoformat(d) if isinstance(d, str) else d
    return f"{d.day} {d:%B %Y}"


def rupees(n):
    s, n = ("-" if n < 0 else ""), str(abs(int(round(n))))
    head, tail = n[:-3], n[-3:]
    while len(head) > 2:
        tail, head = head[-2:] + "," + tail, head[:-2]
    return f"{s}₹{head + ',' if head else ''}{tail}"


__all__ = ["Rules", "TODAY", "day", "rupees", "src", "num", "material_in", "months_between", "group_rate", "metal_rate"]
