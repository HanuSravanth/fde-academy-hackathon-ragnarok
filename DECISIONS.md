# Decision log

## Decision 1: Code works out amounts; a model never does
- **Context:** A payable amount depends on the wording version, car age, add-ons, earlier claims, caps and deductibles.
- **Options:** Let the model calculate from retrieved clauses; let the model write code or SQL; write the steps of clause C8 in Python and read the rates from the documents.
- **Chosen because:** The result can be checked. It matches all 815 amounts recorded in the database.
- **Trade-off:** If LaneSure changes the order of the calculation, and not only a rate, someone has to change the code.
- **Revisit when:** A new wording changes clause C8, or a second product line is added.

## Decision 2: One chunk per clause, with metadata, and filter before ranking
- **Context:** Three wordings use nearly the same sentences with different numbers. Withdrawn, proposed and draft rules sit beside the ones in force.
- **Options:** Fixed-size chunks; one chunk per page; one chunk per clause, with version, dates, status and roles.
- **Chosen because:** A citation can name the clause, and a withdrawn rule cannot be returned as the rule in force. The filters raised recall at 5 by only one question (28 to 29 of 44). Their main value is keeping out wrong versions, which recall does not show.
- **Trade-off:** Each document layout needs its own splitting rule.
- **Revisit when:** Documents arrive in layouts we have not seen.

## Decision 3: Merge keyword and embedding search
- **Context:** People say "flatbed" and the manual says "towing". Claim numbers and clause numbers need exact matches.
- **Options:** BM25 only; embeddings only; both, merged by rank.
- **Chosen because:** Adding embeddings raised recall at 5 from 29 to 34 of 44, and recall at 1 from 17 to 25.
- **Trade-off:** A larger image and a slower first start. The vectors are cached in the repository to reduce this.
- **Revisit when:** The index grows past what a laptop holds in memory. A reranker is the next thing to try, because recall at 1 is only 25 of 44.

## Decision 4: Patterns choose the tool; a model is optional
- **Context:** Free models allow few requests a day, and the assistant must still answer in the morning.
- **Options:** A model plans every question; patterns only; patterns first, and a model for the rest.
- **Chosen because:** The assistant scores 110 of 110 with no model, and common questions use no quota.
- **Trade-off:** Wordings we did not expect are the weak point. Our first blind set scored 19 of 25.
- **Revisit when:** A paid model is available. Letting it choose among the same tools would cover more wordings.

## Decision 5: Say "I can't tell" instead of dropping a condition
- **Context:** In our blind test, "How many claims have been turned down?" returned 1,150, the count of every claim, because the phrase was not recognised.
- **Options:** Add the phrase; refuse any count that has no recognised condition; both.
- **Chosen because:** A missing answer is safer than a confident wrong one. We did both.
- **Trade-off:** Some valid questions now get a request to rephrase. A condition that is only partly understood can still slip through.
- **Revisit when:** A model writes the filters and a parser checks them.
