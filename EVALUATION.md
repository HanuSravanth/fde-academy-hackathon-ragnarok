# Evaluation

Every result here was measured on a laptop with no language model connected.

## Scorecard

110 of 110 checked points: Level 1, 7 of 7; Level 2, 28 of 28; Level 3, 51 of 51; Level 4, 24 of 24. Voice (D9) is judged from the video.

We could read these scenarios while we built, so this score says little about new questions. The blind sets below are the better guide.

## Retrieval

`eval/retrieval_set.py` has 44 questions, each tied to the file and clause that decide it. Many avoid the documents' own words. Some rules appear in two places, and either one counts. Each row adds one stage to the row above.

| Retrieval | Recall at 1 | Recall at 5 |
|---|---|---|
| BM25 only (the starter's method, on our chunks) | 16 (36%) | 28 (64%) |
| + metadata filters (role, status, version, date) | 17 (39%) | 29 (66%) |
| + embeddings, merged by rank | 25 (57%) | 34 (77%) |
| + everyday words mapped to document words | 27 (61%) | 36 (82%) |
| + authority boost | 25 (57%) | 39 (89%) |
| + cross-references and amendments (full system) | 25 (57%) | 39 (89%) |

- **Embeddings** helped most.
- **The authority boost** is a trade: three more questions in the top 5, two fewer at the top. We first used a weight of 0.06, which gave 21 at 1 and 39 at 5. A weight of 0.02 gave 25 and 39, so we kept 0.02. We chose it on this same set, so the gain may be smaller on new questions.
- **Following cross-references** did not change these numbers. We kept it because it places an amendment next to the section it changes.

| Kind of source (full system) | Questions | Recall at 1 | Recall at 5 |
|---|---|---|---|
| Text PDF | 27 | 16 | 23 |
| Word | 6 | 1 | 5 |
| Spreadsheet | 4 | 3 | 4 |
| Scan | 4 | 3 | 4 |
| Image | 2 | 2 | 2 |
| Audio | 1 | 0 | 1 |

The groups other than text PDF are small, so read them as checks and not as rates.

**Still missed at 5:** a worn-out gearbox (clause E5), whether the bonus stays with a sold car (G3), a 2 AM accident (manual 4.7), Nil Depreciation on a battery (N2) and how much an executive can approve (SOP section 5).

## Our own tests

```bash
python eval/answers_eval.py
```

| Test | First run | Now |
|---|---|---|
| Reworded questions, used while fixing | not recorded | 23 of 23 |
| First blind set | 19 of 25 | 25 of 25 |
| Second blind set, written after seeing the first result | 17 of 20 | 20 of 20 |
| Payable amount against the database | 815 of 815 | 815 of 815 |
| Contact details shown in full to an executive, 300 claims | 0 | 0 |

The first-run figures are the fair estimate for new wordings: 36 of 45, or 80%. One of the three misses in the second set was our own wrong expected answer, which we corrected.

## One improvement we measured

| What we changed | Points before | Points after | Kept? |
|---|---|---|---|
| Words we can map to document words no longer count as unknown, so "I have lost my RC book" finds the DigiLocker rule (F5) | 108 | 110 | Yes |

Other fixes went in with the same batch. F5 was the only scenario that was failing.

## What we have not measured

- Answers written by a hosted free model.
- Answer time on the deployed service.
- OCR accuracy on new scans. The scans in the kit were transcribed once and checked against the page images.
