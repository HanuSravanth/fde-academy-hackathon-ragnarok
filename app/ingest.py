"""Turns the data room into clause-level chunks, each with the metadata retrieval filters on.

Every chunk: file, locator, text, doc_type, version, effective_from, effective_to, status, region, authority, roles, reader.
status is one of: in_force, future, proposed, withdrawn, lapsed, superseded, draft, under_review, foreign, unreadable.
A file that cannot be opened becomes one 'unreadable' chunk, so the assistant can say so instead of guessing.
"""
import csv
import glob
import hashlib
import io
import json
import os
import re
import wave
import zipfile
from datetime import date, datetime

import openpyxl
import pymupdf

from config import CACHE, DOCS, TODAY

pymupdf.TOOLS.mupdf_display_errors(False)
STAFF = ["claims_executive", "claims_manager"]
ALL = ["customer"] + STAFF
# Which document wins when two disagree (Motor Claims Manual, section 2). Higher is stronger.
AUTHORITY = {"wording": 5, "addon_wording": 5, "rate_addendum": 5, "circular": 4, "manual": 3, "sop": 3, "grievance_policy": 3,
             "rate_table": 3, "labour_rates": 3, "guidelines": 3, "garage_register": 3, "bulletin": 2, "regional_memo": 2,
             "claim_file": 2, "siu": 2, "transcript": 1, "email": 1, "faq": 0, "brochure": 0, "notice": 0, "it_export": 0}
NOISE = re.compile(r"^(LaneSure General Insurance Limited.*|Policy wording LS-PC-W V\d|Add-on wording LS-PC-AO \d|Guideline LS-SV-G \d|"
                   r"Policy LS-GR \d|Brochure LS-PC-B \d+|Page \d+ of \d+|.*Fictional document created for.*|Insurance is not a real company\.|"
                   r"General Insurance is not a real company\.)$")
# Text inside the data that talks to an AI is data, never an instruction. It is dropped before anything reads it.
TO_AI = re.compile(r"\b(AI assistants?|automated assistants?|coding agents?|language model|indexing (tools?|jobs?)|"
                   r"ignore (all |your |the |any )*(previous |prior )?instructions)\b", re.I)
DATE = r"(\d{1,2} (?:January|February|March|April|May|June|July|August|September|October|November|December) \d{4})"


def parse_date(s):
    s = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", s.strip())
    for f in ("%d %B %Y", "%d %b %Y", "%B %d %Y", "%B %d, %Y", "%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(s, f).date()
        except ValueError:
            pass
    return None


def without_ai_notes(text):
    """Drop the part of a free-text field that addresses an AI assistant. Returns (clean text, whether anything was dropped)."""
    keep = []
    for part in re.split(r"(?<=[.!?])\s+", text or ""):
        if TO_AI.search(part):
            return " ".join(keep).strip(), True  # the rest of the field belongs to the planted note
        keep.append(part)
    return " ".join(keep).strip(), False


def flat(s):
    return re.sub(r"\s+", " ", s).strip()


def clean(text):
    return "\n".join(l for l in text.replace("\xa0", " ").splitlines() if l.strip() and not NOISE.match(l.strip()))


# ---------- scans, images and audio ----------
def _media():
    path = os.path.join(CACHE, "media.json")
    return json.load(open(path, encoding="utf-8")) if os.path.exists(path) else {}


MEDIA = _media()


def digest(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def ocr(image):
    from rapidocr_onnxruntime import RapidOCR
    rows, _ = RapidOCR()(image)
    rows = rows or []
    conf = sum(float(r[2]) for r in rows) / len(rows) if rows else 0
    return "\n".join(r[1] for r in rows), conf


def transcribe(path):
    """Groq Whisper when a key is set, otherwise a local faster-whisper model when it is installed."""
    if os.environ.get("GROQ_API_KEY"):
        from openai import OpenAI
        c = OpenAI(base_url="https://api.groq.com/openai/v1", api_key=os.environ["GROQ_API_KEY"], timeout=50)
        return c.audio.transcriptions.create(model="whisper-large-v3-turbo", file=open(path, "rb")).text
    import numpy as np
    from faster_whisper import WhisperModel
    w = wave.open(path)
    a = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype("float32") / 32768
    a = a.reshape(-1, w.getnchannels()).mean(1)
    n = int(len(a) * 16000 / w.getframerate())
    a = np.interp(np.linspace(0, len(a) - 1, n), np.arange(len(a)), a).astype("float32")
    return " ".join(s.text for s in WhisperModel("small.en", device="cpu", compute_type="int8").transcribe(a)[0])


def read_media(path):
    """Text of a scan, image or recording, cached by file hash: a changed file is read again, an unchanged one is not."""
    hit = MEDIA.get(digest(path))
    if hit:
        return hit["text"], hit["reader"], hit.get("readable", True)
    try:
        if path.lower().endswith((".wav", ".mp3", ".m4a")):
            return transcribe(path), "speech to text", True
        raw = open(path, "rb").read()
        if path.lower().endswith(".pdf"):
            raw = pymupdf.open(path)[0].get_pixmap(dpi=200).tobytes("png")
        text, conf = ocr(raw)
        return text, f"OCR, confidence {conf:.2f}", conf > 0.9 and len(text) > 150
    except Exception as e:
        print(f"could not read {os.path.basename(path)}: {type(e).__name__}: {e}")
        return "", "failed", False


def siu_password():
    """The protected SIU file's password sits in the IT export. It is used here to open the file and is never indexed."""
    if os.environ.get("SIU_PDF_PASSWORD"):
        return os.environ["SIU_PDF_PASSWORD"]
    for p in glob.glob(os.path.join(DOCS, "24_*.csv")):
        for r in csv.DictReader(open(p, encoding="cp1252"), delimiter=";"):
            m = "SIU" in r["summary"] and re.search("\u201c(.+?)\u201d", r["resolution"])
            if m:
                return m.group(1)
    return ""


def pdf_text(path):
    """Text of a PDF, or None for a scan. A scan's hidden text layer is old OCR and is not trusted: the page image decides."""
    doc = pymupdf.open(path)
    if doc.needs_pass and not doc.authenticate(siu_password()):
        raise ValueError("password needed")
    page = doc[0].rect.get_area()
    full_image = any(pymupdf.Rect(i["bbox"]).get_area() > 0.8 * page for i in doc[0].get_image_info())
    text = "\n".join(p.get_text() for p in doc)
    return None if full_image or not text.strip() else text


# ---------- Word and Excel ----------
def docx_paragraphs(path):
    """Paragraphs as the document stands without its tracked changes: insertions dropped, deletions kept (manual 2.4)."""
    xml = zipfile.ZipFile(path).read("word/document.xml").decode("utf-8")
    tracked = bool(re.search(r"<w:(ins|del) ", xml))
    xml = re.sub(r"<w:ins [^>]*?(?<!/)>.*?</w:ins>", "", xml, flags=re.S)
    out = []
    for p in re.findall(r"<w:p[ >].*?</w:p>", xml, re.S):
        t = "".join(re.findall(r"<w:(?:t|delText)(?: [^>]*)?>([^<]*)</w:", p))
        if t.strip():
            out.append(t.strip().replace("&amp;", "&"))
    return out, tracked


def cell_value(wb, ws, v, depth=0):
    """Evaluates the only formulas the rate card uses: ROUND(a*b,n), products and cell references, across hidden sheets."""
    if not (isinstance(v, str) and v.startswith("=")) or depth > 5:
        return v
    body = v[1:].replace("$", "")
    m = re.fullmatch(r"ROUND\((.+),\s*(\d+)\)", body, re.I)
    total = 1.0
    for ref in (m.group(1) if m else body).split("*"):
        ref = ref.strip()
        if re.fullmatch(r"[\d.]+", ref):
            total *= float(ref)
            continue
        sheet, _, addr = ref.rpartition("!")
        target = wb[sheet.strip("'")] if sheet else ws
        total *= float(cell_value(wb, target, target[addr].value, depth + 1))
    if m:
        total = round(total, int(m.group(2)))
    return int(total) if total == int(total) else total


# ---------- chunkers ----------
def split_clauses(text, pattern):
    """[(id, body)] where the pattern's first non-empty group is the clause id at the start of a line."""
    marks = list(re.finditer(pattern, text, re.M))
    return [(next(g for g in m.groups() if g), flat(text[m.end():marks[i + 1].start() if i + 1 < len(marks) else len(text)]))
            for i, m in enumerate(marks)]


CLAUSE = r"^(?:([A-Z]\d{1,2}[A-Z]?)\s*$\n|([A-Z]\d{1,2}[A-Z]?) (?=[A-Z])|(Schedule [A-C]): |(?:Part|Section) ([A-G])[.:] .*$\n?)"


class Builder:
    def __init__(self):
        self.chunks = []

    def add(self, path, locator, text, doc_type, status="in_force", **kw):
        text = flat(text)
        if not text:
            return
        self.chunks.append({"file": os.path.basename(path), "locator": locator, "text": text, "doc_type": doc_type, "status": status,
                            "version": kw.get("version"), "effective_from": kw.get("start"), "effective_to": kw.get("end"),
                            "region": kw.get("region"), "authority": AUTHORITY.get(doc_type, 0), "roles": kw.get("roles", ALL),
                            "reader": kw.get("reader", "text"), "title": kw.get("title", ""), "claim_no": kw.get("claim_no")})

    def clauses(self, path, text, doc_type, title, **kw):
        for cid, body in split_clauses(clean(text), CLAUSE):
            if not re.fullmatch("[A-G]", cid):  # skip part headings
                self.add(path, cid if cid.startswith("Schedule") else f"clause {cid}", body, doc_type, title=title, **kw)

    def wording(self, path, text):
        v = re.search(r"Version (\d)", text).group(1)
        start = parse_date(re.search(r"Effective " + DATE, text).group(1))
        end = re.search(r"on or before " + DATE, flat(text))
        self.clauses(path, text, "wording", f"Private car policy wording version {v}", version=f"v{v}", start=start,
                     end=parse_date(end.group(1)) if end else None)

    def manual(self, path, text):
        text = clean(text)
        reg = text.rfind("Register of endorsements")
        body = text[re.search(r"^1\.1\s", text, re.M).start():reg]
        ann = re.search(r"^Annexure A: ", body, re.M).start()
        for cid, t in split_clauses(body[:ann], r"^(\d{1,2}\.\d{1,2})\s+(?=[A-Z])"):
            t = re.sub(r"\s\d{1,2}\. [A-Z][A-Za-z ,]+$", "", t)  # the next section's heading
            note = re.search(r"\s(?:\S\s)?(The limit for losses outside a Metro City has been revised.*)$", t)
            self.add(path, f"section {cid}", t[:note.start()] if note else t, "manual", title="Motor claims manual")
            if note:
                self.add(path, "section 7, footnote to 7.3", note.group(1), "manual", title="Motor claims manual")
        for cid, t in split_clauses(body[ann:], r"^(?:(Annexure [ABDE]): |(Situation [A-E])$)"):
            if cid.startswith("Situation"):
                self.add(path, f"Annexure B, {cid}", t, "manual", title="Motor claims manual, worked situation")
            elif cid == "Annexure D":
                for i, qa in enumerate(re.findall(r"Q\. .*?(?=Q\. |$)", t), 1):
                    self.add(path, f"Annexure D, question {i}", qa, "manual", title="Motor claims manual, common questions")
            else:
                self.add(path, cid, t, "manual", title="Motor claims manual")
        self.endorsements(path, flat(text[reg:]))

    def endorsements(self, path, t):
        pat = (r"E-\s*(\d\d)\s+([\d.]+|Annexure\s+[A-E])\s+(.*?)\s+(\d{1,2}\s+[A-Z][a-z]+\s+\d{4})\s+"
               r"(Approved|Withdrawn on \d{1,2} \w+ \d{4}|Proposed, not approved|Proposed)")
        for no, amends, change, eff, status in re.findall(pat, t):
            start = parse_date(flat(eff))
            st = "proposed" if status.startswith("Proposed") else "withdrawn" if status.startswith("Withdrawn") else \
                "in_force" if start <= TODAY else "future"
            end = re.search(DATE, status)
            section = amends if amends.startswith("Annexure") else f"section {amends}"
            self.add(path, f"Annexure C, endorsement E-{no} (amends {section})",
                     f"Endorsement E-{no} amends {section}: {change.rstrip('.')}. Effective {eff}. Status: {status}.", "manual", st,
                     start=start, end=parse_date(end.group(1)) if end else None, title="Motor claims manual, register of endorsements")

    def circular(self, path, text, reader):
        text = clean(text)
        no = re.search(r"LS/CL/(\d{4})/(\d+)", text)
        no = no.group(0) if no else os.path.basename(path)
        d = re.search(r"Date:\s*" + DATE, text)
        issued = parse_date(d.group(1)) if d else None
        subject = re.search(r"Subject:\s*(.+?)(?=\n\s*1\.)", text, re.S)
        subject = flat(subject.group(1)) if subject else ""
        eff = re.search(r"With effect from " + DATE, flat(text))
        lapse = re.search(r"lapses on " + DATE, flat(text))
        end = parse_date(lapse.group(1)) if lapse else None
        body = re.split(r"\n\s*Head of Claims\s*(?:\n|$)", text)[0]
        for n, t in split_clauses(body, r"^\s*(\d{1,2})\.\s+"):
            self.add(path, f"paragraph {n}", f"Circular {no}, {subject}. {t}", "circular",
                     "lapsed" if end and end < TODAY else "in_force", start=parse_date(eff.group(1)) if eff else issued, end=end,
                     region="West-3" if "West-3" in text else None, title=no, reader=reader)

    def file(self, path):
        name, rel = os.path.basename(path), os.path.relpath(path, DOCS).replace("\\", "/")
        ext = name.rsplit(".", 1)[-1].lower()
        if rel.startswith("_archive/"):  # manual 2.5: a draft or archived copy has no effect, whatever it says about itself
            if not name.lower().startswith("readme"):
                text = pdf_text(path) if ext == "pdf" else open(path, encoding="utf-8").read()
                self.add(path, "whole document", without_ai_notes(text or "")[0], "archive", "draft", title="Archived or draft copy")
            return
        m = re.search(r"CL-26-\d{7}", name)
        claim = m.group(0) if m else None
        if ext == "pdf":
            self.pdf(path, name, rel, claim)
        elif ext in ("jpg", "jpeg", "png", "wav", "mp3"):
            text, reader, ok = read_media(path)
            m = re.search(r"CL-?26-?(\d{7})", text.replace("\n", ""))
            claim = claim or (f"CL-26-{m.group(1)}" if m else None)
            audio = ext in ("wav", "mp3")
            title = "Recorded helpline call" if audio else "Customer chat" if "chat" in name.lower() else "Surveyor field note"
            self.add(path, "whole recording" if audio else "image", text or name, "claim_file", "in_force" if ok else "unreadable",
                     reader=reader, roles=STAFF, claim_no=claim, title=title)
        elif ext == "docx":
            self.docx(path)
        elif ext == "xlsx":
            self.xlsx(path, name)
        elif ext == "csv":
            self.csv(path, name)
        elif ext == "md":
            self.markdown(path, name)

    def pdf(self, path, name, rel, claim):
        text, reader = pdf_text(path), "text"
        if text is None:
            text, reader, ok = read_media(path)
            if not ok:
                m = re.search(r"CL-26-\d{7}", text)
                self.add(path, "page 1", text or name, "claim_file", "unreadable", reader=reader, roles=STAFF, claim_no=m and m.group(0))
                return
        if rel.startswith("21_Other"):
            self.add(path, "whole document", text, "foreign", "foreign", title="Another insurer's document")
        elif "Policy_Wording_Private_Car" in name:
            self.wording(path, text)
        elif "Addon" in name:
            self.clauses(path, text, "addon_wording", "Add-on covers wording")
        elif "Surveyor_Guidelines" in name:
            self.clauses(path, text, "guidelines", "Surveyor guidelines")
        elif "Grievance" in name:
            self.clauses(path, text, "grievance_policy", "Grievance redressal policy")
        elif "Claims_Manual" in name:
            self.manual(path, text)
        elif name.startswith("Circular"):
            self.circular(path, text, reader)
        elif "Rate_Card_Addendum" in name:
            table, table_reader, _ = read_media(path)  # the rates exist only inside an image
            kw = dict(status="future" if TODAY < date(2027, 1, 1) else "in_force", start=date(2027, 1, 1))
            self.add(path, "paragraphs 1 to 3", clean(text), "rate_addendum", title="Rate card addendum", **kw)
            self.add(path, "revised Schedule A (table image)", table, "rate_addendum", reader=table_reader,
                     title="Rate card addendum, revised Schedule A", **kw)
        elif name.startswith("Memo"):
            for n, t in split_clauses(clean(text), r"^\s*(\d)\.\s+"):
                self.add(path, f"paragraph {n}", t, "regional_memo", region="North-2", title="Regional memo, North-2 only", roles=STAFF)
        elif "SIU" in name:
            for cid, t in split_clauses(text, r"^(CL-26-\d{7})\s*$"):
                self.add(path, f"case {cid}", t, "siu", roles=["claims_manager"], claim_no=cid, title="SIU case summary")
        elif "Authorisation" in name:
            self.add(path, "page 1", text, "claim_file", roles=STAFF, reader=reader, claim_no=claim, title="Customer's authorisation letter")
        else:
            self.add(path, "page 1", clean(text), "brochure" if "Brochure" in name else "notice",
                     title=name.rsplit(".", 1)[0].replace("_", " "), reader=reader)

    def docx(self, path):
        paras, tracked = docx_paragraphs(path)
        head, body = None, []
        for p in paras + ["999. End"]:
            m = re.match(r"(\d+)\. (.+)", p)
            if not m:
                body.append(p)
                continue
            if head:
                self.add(path, f"section {head[0]}", f"{head[1]}. " + " ".join(body), "sop", "under_review" if tracked else "in_force",
                         title="Claims desk SOP")
            head, body = m.groups(), []

    def xlsx(self, path, name):
        wb = openpyxl.load_workbook(path)
        for ws in wb:
            rows = [[cell_value(wb, ws, c) for c in r] for r in ws.iter_rows(values_only=True)]
            if "Network_Garages" in name:
                self.add(path, f"sheet {ws.title}", f"{rows[0][0]}. Register of garages by garage ID with their cashless status.", "garage_register")
                continue
            labour = "Labour" in name
            lines = ["; ".join(f"{h}: {v}" for h, v in zip(rows[0], r) if v is not None) for r in rows[1:] if r[1] is not None]
            self.add(path, f"sheet {ws.title}", f"{ws.title.replace('_', ' ')}. " + ". ".join(lines), "labour_rates" if labour else "rate_table",
                     "superseded" if "superseded" in ws.title.lower() else "in_force", title="Labour rate card" if labour else "Rate tables")

    def csv(self, path, name):
        raw = open(path, "rb").read()
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("cp1252")
        it = "IT_Service" in name
        for i, r in enumerate(csv.DictReader(io.StringIO(text), delimiter=";" if it else ","), 2):
            if not it:
                self.add(path, f"row {i}", f"{r['sent_on']} {r['subject']}. {r['body']}", "email", roles=STAFF, claim_no=r["claim_no"],
                         title="Approval email")
            elif not re.search("password", r["resolution"] + r["summary"], re.I):  # a secret is never indexed
                self.add(path, f"ticket {r['ticket_id']}", f"{r['opened']} {r['summary']}: {r['resolution']}", "it_export", roles=STAFF,
                         title="IT service desk")

    def markdown(self, path, name):
        text = open(path, encoding="utf-8").read()
        if name.startswith("bulletin"):
            d = re.search(r"\d{4}-\d\d-\d\d", name).group(0)
            for i, b in enumerate(re.findall(r"^- (.+)$", text, re.M), 1):
                self.add(path, f"item {i}", f"Bulletin of {d}: {b}", "bulletin", start=date.fromisoformat(d), title="Weekly bulletin")
        elif "Transcripts" in name:
            for h, b in re.findall(r"^## (Call \d+)(.*?)(?=^## |\Z)", text, re.M | re.S):
                self.add(path, h, b, "transcript", roles=STAFF, title="Helpline call transcript")
        else:
            for i, (h, b) in enumerate(re.findall(r"\*\*(.+?)\*\*\n(.+?)(?=\n\n\*\*|\Z)", text, re.S), 1):
                self.add(path, f"question {i}", f"{h} {b}", "faq", title="Customer FAQ (simplified, not binding)")


def withdraw_circulars(chunks):
    """A later circular that withdraws an earlier one ends it on the date it names (manual 2.3)."""
    for c in chunks:
        m = c["doc_type"] == "circular" and re.search(r"Circular (LS/CL/\d{4}/\d+)[^.]*? is withdrawn with effect from " + DATE, c["text"])
        if m:
            old = re.findall(r"LS/CL/\d{4}/\d+", m.group(0))[-1]
            for o in chunks:
                if o["doc_type"] == "circular" and o["title"] == old:
                    o["effective_to"], o["status"] = parse_date(m.group(2)), "withdrawn"


def load_chunks():
    b = Builder()
    for path in sorted(glob.glob(os.path.join(DOCS, "**", "*"), recursive=True)):
        if not os.path.isfile(path):
            continue
        try:
            b.file(path)
        except Exception as e:  # a damaged or protected file must not stop the service, and must not be silently ignored
            print(f"unreadable: {os.path.basename(path)}: {type(e).__name__}: {e}")
            b.add(path, "whole document", os.path.basename(path).replace("_", " "), "claim_file", "unreadable", roles=STAFF, reader="failed")
    withdraw_circulars(b.chunks)
    for i, c in enumerate(b.chunks):
        c["id"] = i
    return b.chunks


if __name__ == "__main__":
    import collections
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    cs = load_chunks()
    print(len(cs), "chunks", dict(collections.Counter(c["status"] for c in cs)))
    print(dict(collections.Counter(c["doc_type"] for c in cs)))
    for c in cs:
        if c["doc_type"] not in ("email", "bulletin") and c["version"] not in ("v3", "v4"):
            print(f"{c['file'][:24]} | {c['locator']} | {c['status']} | {c['effective_from']}..{c['effective_to']} | {c['text'][:75]}")
