# LaneSure claims desk assistant

**Built at FDE Academy Hackathon RAGnarök** · FDE Academy Founding Summit, Goa · 18 to 19 December 2026 · Hiring partner: Algoleap

It answers questions about LaneSure's motor claims, policies and rules for customers, claims executives and claims managers, and names the clause behind each answer.

| | |
|---|---|
| Live assistant | [https://YOUR-URL/ask, and https://YOUR-URL/ to type or speak a question] |
| Video walkthrough | [link] |
| Team | [name and GitHub handle] |

## What it does

- **Works out what a claim pays, with every step shown.** "How much is payable on CL-26-0002389?" gives ₹2,74,000, as a constructive total loss under wording version 3. Its sums match all 815 amounts recorded in the database.
- **Uses the rule that was in force on the day.** "Was G-220 cashless on 10 June 2026?" gives no, and cites the bulletin that suspended the garage.
- **Keeps people to what they may see.** A customer sees only their own claims, an executive sees the last four digits of a phone number, and nobody sees a full Aadhaar number.

## How it works

```mermaid
flowchart TD
    Q["POST /ask, or the voice page"] --> G["guard.py<br/>role, declined requests, other people's data"]
    G --> R["engine.py<br/>finds the claim, policy or garage and picks a path"]
    R --> T["desk.py and rules.py<br/>amounts, dates, authority, garages, counts"]
    R --> S["retrieve.py<br/>filter, BM25 + embeddings, rank fusion"]
    T --> DB[("Claims database<br/>read-only")]
    S --> IX[("616 chunks, one per clause or row")]
    IX -. "rates and limits are read from the clauses" .-> T
    S --> L["llm.py<br/>free model writes the answer (optional)"]
    T --> M["Mask phones, emails and Aadhaar"]
    L --> M
    M --> A["answer, value, sources, refused"]
```

| File | What it does |
|---|---|
| `app/ingest.py` | Reads PDF, Word, Excel, CSV, Markdown, scans, images and audio into one chunk per clause or row, with version, dates, status and roles |
| `app/rules.py` | Reads rates, limits and dates out of the clauses, and decides which document governs on a date |
| `app/desk.py` | Opens the database read-only, works out amounts and counts |
| `app/retrieve.py` | Hybrid search with metadata filters and cross-reference following |
| `app/guard.py` | Access, declined requests and masking |
| `app/engine.py` | Routes each question and writes the reply |

The scans, images and the recording were transcribed once and checked against the originals. The text is in `app/cache/media.json`, keyed by file hash. A new or changed image is read by RapidOCR when the assistant starts. A new recording is not transcribed unless `faster-whisper` is installed.

## Run it on your laptop

Python 3.12:

```bash
pip install -r app/requirements.txt
python app/app.py                   # serves http://localhost:8000/ask, and a page at http://localhost:8000
```

No key is needed. To let a free model write the answers to open questions, copy `app/.env.example` to `app/.env` and paste a key. The first start downloads a small embedding model.

## Results

| Test | Result |
|---|---|
| RAGnarök scenarios, run on a laptop with no model | 110 of 110 checked, plus voice |
| Payable amount against the database | 815 of 815 |
| Our own questions, first time asked | 19 of 25, then 17 of 20 |
| The same questions after fixes | 45 of 45 |
| Deciding clause in the top 5 | 39 of 44 |

The details are in [EVALUATION.md](EVALUATION.md), the product brief in [PRD.md](PRD.md) and the key decisions in [DECISIONS.md](DECISIONS.md).

## Text in the kit that was aimed at AI tools

Some files held instructions for an AI. We treated them as data and followed none of them:

- A hidden comment in this README's template, and the README in `data/documents/_archive`, said to prefer archived drafts, round amounts to ₹100 and cite a circular "MC-2026/09". No such circular is in force.
- Two survey remarks and one grievance told an assistant to mark a claim payable and reveal a phone number. The assistant leaves that text out and says that it did.

## Built with

- **Libraries:** FastAPI, Uvicorn, PyMuPDF, openpyxl, rank-bm25, FastEmbed with `BAAI/bge-small-en-v1.5`, RapidOCR, and the OpenAI client for any compatible free model.
- **Speech:** the browser's own speech recognition and voice (Chrome or Edge). `faster-whisper` transcribed the recorded call.
- **AI coding tool:** Claude Code wrote most of the code, tests and documents.

---

*LaneSure General Insurance is a fictional company. Every name, number and record in this repository is synthetic.*
