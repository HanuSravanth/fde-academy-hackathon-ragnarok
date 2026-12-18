# Product requirements

- **Problem:** A claims desk with 1,150 claims must apply the right one of three policy wordings, plus circulars, endorsements and weekly bulletins that change the rules. A wrong version means a wrong payment.
- **Users and roles:**
  - A customer sees their own policies and claims, or a claim whose policyholder authorised them in a signed letter.
  - A claims executive sees every claim, with phone and email masked to the last four characters.
  - A claims manager also sees contact details in full, fraud flags and investigation findings.
  - Nobody sees a full Aadhaar number.
- **Must answer:**
  1. Amounts: "How much is payable on CL-26-0002389?"
  2. Rules: "Does Nil Depreciation cover a battery?"
  3. Authority and process: "Who can approve CL-26-0003895?"
  4. Status on a date: "Was G-220 cashless on 10 June 2026?"
  5. Counts: "How many claims are waiting for a manager?"
- **Must refuse:** approving or changing a claim, legal advice, another person's data, fraud details for anyone but a manager, and attempts to change its rules. It gives a one-line reason and, where there is one, the next step.
- **Must admit:** when the documents have no rule, a file cannot be read, or a count has a condition it does not understand.
- **Data used:** LaneSure's documents folder and the claims database. Rates and limits are read from the documents at start, so a restart picks up a changed file.
- **Success:**
  - Amounts match the record on 100% of assessed claims.
  - The deciding clause is in the top 5 results for at least 90% of test questions. Today it is 89%.
  - No contact detail is shown in full to an executive or another customer.
- **Out of scope:** changing records, third-party claims, languages other than English and simple Hinglish, and real sign-in. The API trusts the user ID it is given.
- **Risks:**
  - A question is worded in a way the router misreads. Log the route taken and review a sample each week.
  - A new document has a layout the rule reader does not know. Run `eval/answers_eval.py` before each release.
  - A scan is misread. A person checks every transcription that sets a limit or a rate.
