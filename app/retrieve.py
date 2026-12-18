"""Hybrid retrieval: metadata filter, BM25 and embeddings fused by reciprocal rank, authority boost, then links followed.

search() never returns a draft, proposed, withdrawn, lapsed, superseded or foreign chunk as the rule in force.
Each stage can be switched off, which is how eval/retrieval_eval.py measures what each one is worth.
"""
import hashlib
import os
import re

import numpy as np
from rank_bm25 import BM25Okapi

from config import CACHE, EMBED_MODEL, TODAY

LIVE = {"in_force"}
STOP = set("a an the of to in on for is are was were be been do does did i my me we our you your it its this that there what which who whom how "
           "when where why can could should would will shall may must if or and any at by from with as under after before per have has had not no "
           "so get gets give take tell please many much long soon kind lanesure lanesure's customer customers".split())
# The words people use against the words the documents use. Expansion only adds terms; it never removes the question's own.
SYNONYMS = {
    r"\brc\b( book)?|registration (paper|book|card)": "registration certificate digilocker original lost",
    r"tow(ed|ing)?\b|flatbed|haul(ed|ing)?|breakdown truck|recovery (van|truck)": "towing reimburses metro city per claim",
    r"zero dep\w*|nil dep\w*|zero depreciation|bumper to bumper": "nil depreciation add-on",
    r"\bncb\b|no.claim bonus": "no claim bonus ncb renewal",
    r"photos?\b|photographs?|pictures?": "photographs photo assessment estimate survey",
    r"written off|write.off|totall?ed|total loss|beyond repair": "constructive total loss idv salvage",
    r"report\w*|inform|notify|intimat\w*|tell lanesure": "intimate intimation hours days loss",
    r"complain\w*|grievance": "grievance resolves acknowledges days",
    r"drunk|alcohol|drink": "influence alcohol drugs driver",
    r"licen[cs]e": "driving licence valid",
    r"\b(taxi|uber|ola|cab|commercial)\b": "hire or reward",
    r"engine oil|coolant|nuts|bolts|clips": "consumables",
    r"waterlog\w*|flood\w*|rain\w*|hydrostatic": "flood water engine",
    r"excess\b": "deductible",
    r"paint\w*|dent\w*": "labour rate painting denting per panel",
    r"update[sd]?\b|keep .{0,20}informed": "update customer hours claim open",
    r"authoris\w*|authoriz\w*|on behalf|my (father|mother|wife|husband|son|daughter|brother|sister)": "written authorisation policyholder signed",
    r"sign\w*.*voucher|discharge": "discharge voucher electronically",
    r"stolen|theft|stole": "theft stolen fir police",
    r"\brac(e|es|ing)\b|track day|\brally\b": "hire or reward racing pace-making speed testing",
    r"sue|court|lawyer": "legal action grievance",
}


def tokens(s):
    out = []
    for t in re.findall(r"[a-z0-9]+(?:[-/][a-z0-9]+)*", s.lower().replace("₹", " ")):
        if t in STOP:
            continue
        for suffix in ("ations", "ation", "ing", "ies", "ed", "es", "s"):
            if t.endswith(suffix) and len(t) - len(suffix) >= 4:
                t = t[:-len(suffix)]
                break
        out.append(t[:-1] if t.endswith("e") and len(t) > 4 else t)  # resolve, resolves and resolved meet at "resolv"
    return out


def expand(q):
    return q + " " + " ".join(v for k, v in SYNONYMS.items() if re.search(k, q, re.I))


class Retriever:
    def __init__(self, chunks, rules=None):
        self.chunks, self.rules = chunks, rules
        self.text = [f"{c['title']}. {c['locator']}. {c['text']}" for c in chunks]
        self.bm25 = BM25Okapi([tokens(t) for t in self.text])
        self.vocabulary = set(t for c, x in zip(chunks, self.text) if c["status"] == "in_force" and c["doc_type"] not in ("email", "notice", "it_export")
                              for t in tokens(x))
        self.model, self.vectors = None, None
        self._embed()

    def _embed(self):
        """Vectors are cached on disk by the hash of the text, so a restart embeds only what changed."""
        if os.environ.get("NO_EMBEDDINGS"):
            return
        try:
            from fastembed import TextEmbedding
            self.model = TextEmbedding(EMBED_MODEL, cache_dir=os.environ.get("FASTEMBED_CACHE"))
            path = os.path.join(CACHE, "vectors.npz")
            known = dict(np.load(path)) if os.path.exists(path) else {}
            keys = [hashlib.sha1((EMBED_MODEL + t[:2000]).encode()).hexdigest() for t in self.text]
            todo = [i for i, k in enumerate(keys) if k not in known]
            if todo:
                for i, v in zip(todo, self.model.embed([self.text[i][:2000] for i in todo])):
                    known[keys[i]] = v.astype("float16")
                try:
                    np.savez_compressed(path, **{k: known[k] for k in set(keys)})
                except OSError:
                    pass  # a read-only container still works, it only embeds again next time
            v = np.stack([known[k] for k in keys]).astype("float32")
            self.vectors = v / np.linalg.norm(v, axis=1, keepdims=True)
        except Exception as e:
            print(f"embeddings off, keyword search only: {type(e).__name__}: {e}")
            self.model = None

    def allowed(self, c, role, version, on):
        if role not in c["roles"] or c["status"] not in LIVE or c["doc_type"] in ("it_export",):
            return False
        if c["version"] and version and c["version"] != version:
            return False
        return not (c["effective_from"] and c["effective_from"] > on and c["doc_type"] != "wording")

    def search(self, q, role="claims_manager", version=None, k=5, on=TODAY, filters=True, dense=True, synonyms=True, authority=True, links=True, weight=0.02):
        """Top k chunks, best first. A linked clause (a cross-reference or an amendment) goes right after the clause that leads to it."""
        keep = np.array([self.allowed(c, role, version, on) if filters else role in c["roles"] for c in self.chunks])
        if not keep.any():
            return []
        kw = self.bm25.get_scores(tokens(expand(q) if synonyms else q))
        runs = [np.where(keep, kw, -1)]
        if dense and self.model is not None:
            v = next(iter(self.model.query_embed(q)))
            runs.append(np.where(keep, self.vectors @ (v / np.linalg.norm(v)), -1))
        score = np.zeros(len(self.chunks))
        for r in runs:
            for rank, i in enumerate(np.argsort(-r)[:60]):
                if r[i] > 0:
                    score[i] += 1 / (30 + rank)
        if authority:
            score *= np.array([1 + weight * (c["authority"] - 5) for c in self.chunks])
        best = [self.chunks[i] for i in np.argsort(-score) if score[i] > 0]
        if not links:
            return best[:k]
        out = []
        for c in best:
            for x in [c] + (self.linked(c, role, version, on) if len(out) < 2 else []):
                if x["id"] not in {o["id"] for o in out}:
                    out.append(x)
            if len(out) >= k:
                break
        return out[:k]

    def linked(self, c, role, version, on, most=2):
        """Amendments to this clause first, then the clauses its text points to."""
        found = []
        if c["doc_type"] == "manual" and c["locator"].startswith("section "):
            found += [x for x in self.chunks if x["doc_type"] == "manual" and f"(amends {c['locator']})" in x["locator"]]
            found += [x for x in self.chunks if c["locator"].endswith("7.3") and "footnote to 7.3" in x["locator"]]
        if c["doc_type"] == "circular":
            found += [x for x in self.chunks if x["doc_type"] == "circular" and x["title"] != c["title"] and c["title"] in x["text"]]
        want = [("circular", m, None) for m in re.findall(r"LS/CL/\d{4}/\d+", c["text"]) if m != c["title"]]
        want += [("sop", None, f"section {m}") for m in re.findall(r"SOP section (\d+)", c["text"])]
        want += [("wording", None, f"clause {m}") for m in re.findall(r"clause ([A-G]\d+A?)\b", c["text"])]
        want += [("wording", None, m) for m in re.findall(r"Schedule [A-C]", c["text"]) if c["doc_type"] in ("wording", "addon_wording")]
        if c["doc_type"] == "manual":
            want += [("manual", None, f"section {m}") for m in re.findall(r"(?<!SOP )(?:section |under |in |\()(\d{1,2}\.\d{1,2})\b", c["text"])]
        for kind, title, loc in want:
            found += [x for x in self.chunks if x["doc_type"] == kind and (title is None or x["title"] == title) and (loc is None or x["locator"] == loc)]
        ok = [x for x in found if self.allowed(x, role, version, on) and x["id"] != c["id"]]
        return list({x["id"]: x for x in ok}.values())[:most]

    def unknown_terms(self, q):
        """Content words of the question that LaneSure's documents in force never use: the sign of a question they cannot answer."""
        common = set("car cars vehicle policy policies insurer insurance company happen happens allow allowed apply applies want need know say says "
                     "told mean means exactly currently today now amount number rate rule private kitna hai kya mere mera claim".split())
        for pat in SYNONYMS:  # a word we can translate is not unknown
            q = re.sub(pat, " ", q, flags=re.I)
        return [t for t in dict.fromkeys(tokens(q)) if t not in self.vocabulary and t not in common and not re.search(r"\d", t) and len(t) > 3]
