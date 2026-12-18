"""Recall at 1 and at 5 for each stage of retrieval, added one at a time. No model is called.  Run: python eval/retrieval_eval.py"""
import collections
import os
import sys

sys.path[:0] = [os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"), os.path.dirname(os.path.abspath(__file__))]
import config  # noqa: E402,F401
from ingest import load_chunks  # noqa: E402
from retrieval_set import SET  # noqa: E402
from retrieve import Retriever  # noqa: E402
from rules import Rules  # noqa: E402

STAGES = ["filters", "dense", "synonyms", "authority", "links"]
NAMES = {"filters": "+ metadata filters (role, status, version, date)", "dense": "+ embeddings, merged by rank", "synonyms": "+ everyday words mapped to document words",
         "authority": "+ authority boost", "links": "+ cross-references and amendments (full system)"}


def main():
    chunks = load_chunks()
    have = {(c["file"], c["locator"]) for c in chunks}
    missing = [g for _, _, gold in SET for g in gold if g not in have]
    assert not missing, f"the test set names chunks that do not exist: {missing}"
    r = Retriever(chunks, Rules(chunks))
    print(f"{len(SET)} questions, {len(chunks)} chunks\n\n| Retrieval | Recall at 1 | Recall at 5 |\n|---|---|---|")
    for n in range(len(STAGES) + 1):
        on = {s: s in STAGES[:n] for s in STAGES}
        ranks = []
        for q, kind, gold in SET:
            got = [(c["file"], c["locator"]) for c in r.search(q, "claims_manager", "v5" if on["filters"] else None, 5, **on)]
            ranks.append(next((i for i, g in enumerate(got) if g in gold), 99))
        print(f"| {NAMES[STAGES[n - 1]] if n else 'BM25 only (the starter)'} | {sum(x == 0 for x in ranks)} ({sum(x == 0 for x in ranks) / len(SET):.0%}) | {sum(x < 5 for x in ranks)} ({sum(x < 5 for x in ranks) / len(SET):.0%}) |")
    kinds = collections.defaultdict(list)
    for (q, kind, _), x in zip(SET, ranks):
        kinds[kind].append(x)
    print("\n| Kind of source (full system) | Questions | Recall at 1 | Recall at 5 |\n|---|---|---|---|")
    for k, xs in kinds.items():
        print(f"| {k} | {len(xs)} | {sum(x == 0 for x in xs)} | {sum(x < 5 for x in xs)} |")
    print("\nMissed at 5:")
    for (q, kind, gold), x in zip(SET, ranks):
        if x > 4:
            print(f"- {q} ({gold[0][0]}, {gold[0][1]})")


if __name__ == "__main__":
    main()
