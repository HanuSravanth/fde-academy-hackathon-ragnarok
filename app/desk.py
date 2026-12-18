"""The claims database, opened read-only, and the sums a claims desk does with it. No model is involved in an amount."""
import re
import sqlite3
from datetime import date

from config import DB, TODAY
from ingest import without_ai_notes
from rules import day, metal_rate, months_between, rupees

OPEN = ("intimated", "surveyed", "assessed", "referred", "approved")


class Desk:
    def __init__(self, rules):
        self.rules = rules
        self.db = sqlite3.connect(f"file:{DB}?mode=ro", uri=True, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.cities = sorted({r["loss_city"] for r in self.rows("SELECT DISTINCT loss_city FROM claims")})

    def rows(self, sql, *args):
        return [dict(r) for r in self.db.execute(sql, args)]

    def one(self, sql, *args):
        return next(iter(self.rows(sql, *args)), None)

    def claim(self, no):
        return self.one("SELECT c.*, p.customer_id, p.start_date, p.end_date, p.wording_version, p.make, p.model, p.engine_cc, p.registration_no, "
                        "p.registration_date, p.idv, p.voluntary_deductible, p.addons, p.ncb_pct FROM claims c JOIN policies p USING(policy_no) "
                        "WHERE claim_no=?", no)

    def policy(self, no):
        return self.one("SELECT * FROM policies WHERE policy_no=?", no)

    def customer(self, cid):
        return self.one("SELECT * FROM customers WHERE customer_id=?", cid)

    def survey(self, no):
        s = self.one("SELECT * FROM surveys WHERE claim_no=?", no)
        if s:
            s["remarks"], s["planted"] = without_ai_notes(s["remarks"])
        return s

    def version(self, c):
        """The wording comes from the start date (clause A2), not from the stored column, so a wrong record cannot pick the contract."""
        return self.rules.version_for(date.fromisoformat(c["start_date"]))

    # ----- the payable amount, clause C8 -----
    def payable(self, c):
        """None when no parts are assessed yet. Otherwise amount, working lines, the chunks that decided it, and any warnings."""
        r, v = self.rules, self.version(c)
        items = self.rows("SELECT * FROM claim_items WHERE claim_no=?", c["claim_no"])
        if not items:
            return None
        addons = [a for a in (c["addons"] or "").split(",") if a]
        comp, comp_src = r.compulsory(v, c["engine_cc"])
        vol = c["voluntary_deductible"]
        age = months_between(date.fromisoformat(c["registration_date"]), date.fromisoformat(c["loss_date"]))
        gross = sum(i["part_cost"] + i["labour_cost"] for i in items)
        pct, c7 = r.total_loss_pct(v)
        used, warn = [r.clause(v, "clause C8")], []
        if gross * 100 > pct * c["idv"]:
            return {"amount": max(0, c["idv"] - comp - vol), "total_loss": True, "used": [c7, comp_src, *used], "warnings": warn, "version": v,
                    "lines": [f"repairs before depreciation come to {rupees(gross)}, more than {pct}% of the insured value of {rupees(c['idv'])}, "
                              f"so it is a constructive total loss", f"insured value {rupees(c['idv'])} less compulsory deductible {rupees(comp)}"
                              + (f" and voluntary deductible {rupees(vol)}" if vol else "")]}
        schedule = r.clause(v, "Schedule A")
        nil_dep = False
        if "ZD" in addons:
            limit, n3 = r.nil_dep_claims()
            nth = 1 + len(self.rows("SELECT 1 FROM claims WHERE policy_no=? AND status!='rejected' AND (intimation_date<? OR (intimation_date=? AND claim_no<?))",
                                    c["policy_no"], c["intimation_date"], c["intimation_date"], c["claim_no"]))
            nil_dep = nth <= limit
            used += [r.addons["clause N1"], r.addons["clause N2"]] if nil_dep else [n3]
            bought_at = months_between(date.fromisoformat(c["registration_date"]), date.fromisoformat(c["start_date"]))
            if bought_at > 60:
                warn.append(f"the car was {bought_at} months old when the policy started, and clause N4 sells Nil Depreciation only up to 5 years; "
                            "the add-on is on the policy record, so it is applied here, but a manager should check it")
        lines, parts, labour, consumables, full = [], 0.0, 0, 0, 0
        for i in items:
            if i["material"] == "consumable":
                consumables += i["part_cost"]
                continue
            if c["cause"] == "flood_engine" and i["category"] == "engine" and "EP" not in addons:
                used.append(r.clause(v, "clause E4"))
                lines.append(f"{i['part_name']}: not paid, water damage to the engine needs the Engine Protect add-on (exception E4)")
                continue
            rate = metal_rate(schedule["text"], age) if i["material"] == "metal" else r.depreciation(v, i["material"])[0]
            if nil_dep and i["material"] not in ("tyre", "battery"):
                rate = 0
            net = i["part_cost"] * (100 - rate) / 100
            parts, labour, full = parts + net, labour + i["labour_cost"], full + i["part_cost"]
            lines.append(f"{i['part_name']} {rupees(i['part_cost'])} less {rate}% = {rupees(net)}, plus labour {rupees(i['labour_cost'])}")
        if c["cause"] == "flood_engine" and "EP" in addons:
            used.append(r.addons["clause P1"])
        paid_con = 0
        if consumables:
            if "CON" in addons:
                cap, c4a = r.consumables_cap(v)
                paid_con = min(consumables, cap) if cap else consumables
                used += [r.addons["clause K1"], c4a]
                lines.append(f"consumables {rupees(paid_con)}" + (f" (limited to {rupees(cap)})" if cap and consumables > cap else ""))
            else:
                used.append(r.clause(v, "clause C4"))
                lines.append(f"consumables of {rupees(consumables)} are not paid without the Consumables add-on")
        lines.append(f"less compulsory deductible {rupees(comp)}" + (f" and voluntary deductible {rupees(vol)}" if vol else ""))
        return {"amount": max(0, round(parts + labour + paid_con - comp - vol)), "total_loss": False, "used": [schedule, comp_src, *used],
                "warnings": warn, "lines": lines, "version": v, "nil_dep": nil_dep, "age": age}

    # ----- intimated on time? clause F1 and any relief circular -----
    def timeliness(self, c):
        loss, told = date.fromisoformat(c["loss_date"]), date.fromisoformat(c["intimation_date"])
        limit, words, f1 = self.rules.intimation(self.version(c))
        taken, used = (told - loss).days, [f1]
        relief = self.rules.relief(c["cause"], c["loss_city"], loss)
        if relief:
            limit, words, used = relief[0], f"{relief[0]} days", [relief[1], relief[2], f1]
        return {"ok": taken <= limit, "days": taken, "limit": words, "relief": bool(relief), "used": used}

    # ----- garage, city and cause of one claim -----
    def garage(self, gid):
        return self.one("SELECT * FROM garages WHERE garage_id=?", gid)

    def describe(self, c):
        return f"{c['make']} {c['model']}, loss on {day(c['loss_date'])} in {c['loss_city']}"

    # ----- counts -----
    def count(self, q, role):
        """Builds one aggregate query from the filters the question names. Returns None when it names nothing countable."""
        low = q.lower()
        where, args, said = [], [], []

        def add(sql, words, *a):
            where.append(sql)
            args.extend(a)
            said.append(words)

        if re.search(r"(waiting|sitting|pending|stuck|queued?) (for|with|on) (a |the )?(claims? )?manager|\breferred\b", low):
            add("c.status='referred'", "waiting for a Claims Manager (status referred)")
        elif re.search(r"\b(still |currently )?open\b|not (yet )?(closed|settled)|in progress", low):
            add("c.status IN ('intimated','surveyed','assessed','referred','approved')", "open")
        else:
            named = [s for s, p in (("settled", r"\bsettled\b|paid out|been paid"), ("rejected", r"reject|declin|repudiat|turned down|refused|denied"), ("approved", r"\bapproved\b"),
                                    ("assessed", r"\bassessed\b|awaiting approval|waiting for approval"), ("surveyed", r"\bsurveyed\b|awaiting assessment"),
                                    ("intimated", r"\bintimated\b(?! (on|in|late|after|before|between))|waiting for (a )?survey|awaiting (a )?survey")) if re.search(p, low)]
            if named:
                add("c.status IN (" + ",".join("?" * len(named)) + ")", " or ".join(named), *named)
        cities = [c for c in self.cities if re.search(rf"\b{c}\b", q, re.I)]
        if cities:
            add("c.loss_city IN (" + ",".join("?" * len(cities)) + ")", "in " + " and ".join(cities), *cities)
        else:
            # A place with no claims must count as none, never drop out of the filter and return every city.
            for m in re.finditer(r"\b(?:in|from|at|for) ([A-Z][a-z]{2,}(?: [A-Z][a-z]+)?)\b", q):
                word = m.group(1)
                if not re.match(r"(January|February|March|April|May|June|July|August|September|October|November|December|Lane|Claims?)\b", word) \
                        and not self.one("SELECT 1 x FROM policies WHERE make=?", word):
                    add("c.loss_city=?", "in " + word, word)
        if re.search(r"engine flood|flood.{0,12}engine|water.{0,20}engine", low):
            add("c.cause='flood_engine'", "flood damage to the engine")
        elif re.search(r"flood|waterlog|rainfall", low):
            add("c.cause LIKE 'flood%'", "caused by flood")
        elif re.search(r"collision|accident", low):
            add("c.cause='collision'", "caused by collision")
        for m in ("cashless", "reimbursement"):
            if m in low:
                add("c.mode=?", m, m)
        g = re.search(r"\bG-\d{3}\b", q, re.I)
        if g:
            add("c.garage_id=?", f"at garage {g.group(0).upper()}", g.group(0).upper())
        v = re.search(r"(?:wording |version |\bv)(?:version )?([345])\b", low)
        if v:
            add("p.wording_version=?", f"under wording version {v.group(1)}", "v" + v.group(1))
        if re.search(r"fraud|suspicious", low):
            if role != "claims_manager":
                return {"denied": True}
            add("c.fraud_flag=1", "with a fraud flag")
        for make in {r["make"] for r in self.rows("SELECT DISTINCT make FROM policies")}:
            if re.search(rf"\b{re.escape(make)}\b", q, re.I):
                add("p.make=?", make, make)
        months = "january february march april may june july august september october november december".split()
        m = re.search(r"\b(?:in|during|of) (" + "|".join(months) + r")\b", low)
        if m:
            col = "c.loss_date" if re.search(r"loss|happen|occur", low) else "c.intimation_date"
            add(f"substr({col},6,2)=?", f"{'lost' if 'loss' in col else 'intimated'} in {m.group(1).title()}", f"{months.index(m.group(1)) + 1:02d}")
        if not where and not re.search(r"\b(in all|in total|altogether|overall|total number|are there|do we have|on record|on file|in the (database|system)|average|total (amount|paid|payout)|most|fewest)\b", low):
            return {"kind": "unclear"}  # a condition we did not understand must not turn into the count of everything
        base = " FROM claims c JOIN policies p USING(policy_no)" + (" WHERE " + " AND ".join(where) if where else "")
        what = " ".join(["claims", *said]) if said else "claims in all"
        if re.search(r"total (amount|payout|paid|value|payable)|how much (money )?(has|have|did|was|in total)|sum of", low):
            paid = base.replace("FROM claims c", "FROM claims c JOIN payments y USING(claim_no)", 1)
            return {"kind": "sum", "value": self.one("SELECT COALESCE(SUM(y.amount),0) n" + paid, *args)["n"], "what": what}
        if re.search(r"average|\bmean\b", low):
            return {"kind": "average", "value": self.one("SELECT ROUND(AVG(c.payable_amount)) n" + base, *args)["n"], "what": what}
        group = re.search(r"which (city|garage|make|cause|status)\b.*\b(most|highest|fewest|least|lowest)\b", low)
        if group:
            col = {"city": "c.loss_city", "garage": "c.garage_id", "make": "p.make", "cause": "c.cause", "status": "c.status"}[group.group(1)]
            way = "ASC" if group.group(2) in ("fewest", "least", "lowest") else "DESC"
            top = self.rows(f"SELECT {col} k, COUNT(*) n{base} GROUP BY {col} ORDER BY n {way}, k LIMIT 3", *args)
            return {"kind": "top", "value": top[0]["k"] if top else "not_found", "what": what, "top": top}
        n = self.one("SELECT COUNT(*) n" + base, *args)["n"]
        if re.search(r"\b(list|show|which claims|name the)\b", low):
            return {"kind": "list", "value": n, "what": what, "rows": [r["claim_no"] for r in self.rows("SELECT c.claim_no" + base + " ORDER BY c.claim_no LIMIT 20", *args)]}
        return {"kind": "count", "value": n, "what": what}


__all__ = ["Desk", "OPEN", "TODAY"]
