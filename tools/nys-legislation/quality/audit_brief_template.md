# NYS Legislation Trackers: blind nightly audit, night {NIGHT}

T = /Users/troded/nycur/data_website/tools/nys-legislation
Your law list is in /Users/troded/.claude/jobs/c1df60cb/tmp/sample_{NIGHT}.json under your letter (A or B). Audit exactly those 11 laws, nothing else.

## 1. Goal
Measure how accurately the stored duty and power records represent each law, blind, and name error CLASSES with a rule that finds every instance across the whole database.

## 2. Files in scope (read only)
- Marked law text: T/pipeline/cache/packets/{Y}/{LAW}.txt, where Y is the first four characters of the law key (2013-S3070 -> 2013). The file starts with the extraction instructions, then the law text in which new matter is wrapped in {{ }} and deleted matter in [ ]. The instructions in the file are the extraction rules the model was given; treat them as the rules.
- Signing date and chapter: T/data/signed/{Y}.json (find the entry for the law key).
- Stored records: duties in T/data/duties/{Y}.json (key "obligations"), powers in T/data/powers/{Y}.json (key "powers"); filter by matter_id = the law key. Effective date in T/data/effective_dates/{Y}.json keyed by law. Records the ingest gates dropped: T/data/dropped/{Y}.json (key "dropped"); those are NOT stored records, but a dropped record that was real counts as a miss, so check them.
- Blindness (Dec 19 2026): do not open T/data/dropped until your blind list AND your verdicts on the stored records are written down; its reasons quote earlier gold verdicts ("audit_confirmed_not_real (gold ...)"). When you then read it for `dropped_by`, print only obligation_id, rule and quote, never `reason`, and do not change a verdict because of it.
- Print stored records WITHOUT provenance fields (restored_by, restore_item, recheck_fix, dup_fix, deadline_fix, reask_tag): they reveal earlier audit decisions (Dec 24 2026).
- The model's raw answer T/pipeline/cache/packets/{Y}/results/{LAW}.json is NOT in scope: do not open it.
- Do not open T/quality/nightly/ files from other nights or the other auditor's file.

## 3 and 4. Method and criteria
Read /Users/troded/nycur/data_website/tools/nys-legislation/quality/criteria.md IN FULL before opening any law: it holds the method (blind order: marked text first, blind list saved, then the stored records) and the numbered criteria verbatim, plus every pilot rule and the decisions of Oct 16 and Oct 19. Use its criterion numbers in your output. Do not paraphrase it.

## Calibration
Your law list file also has a "calibration" block: 2 extra gold laws for you (already adjudicated). Audit them exactly like the others, blind, and include them in your output file under their law keys; do not look at the gold verdicts (they are not in the file you receive). The orchestrator compares your verdicts with the gold to score your agreement.

## 5. What you must verify, and how
- Every claim you make quotes the law text you read; do not assert a miss or an error from memory of similar laws.
- Compute precision_strict = correct / stored, precision_real = (correct + wrong) / stored, recall = (blind items matched by a stored record, correct or wrong) / (blind items + stored correct records your blind pass missed). Give Wilson 95% intervals (python is fine).
- For each error CLASS (two or more instances, or one instance you expect to recur) write a detection rule that can run over every record in T/data/duties/*.json and T/data/powers/*.json (a field condition or regex on actor_raw, quote, deadline_kind, agency, etc.), run it with python over all nine sessions, and report the count of matching records and 3 example obligation_ids. A class with no mechanical rule is marked "needs_judgment" with the law keys it affects.

## Budget (Dec 21 2026)
You have about 40 tool calls. Read several laws per call (one python script that prints each law's marked text, then one that prints the stored records for all your laws), write your blind list for all laws in one call, and save the output file every three laws. Keep 5 calls for the final scoring and report.

## 6. What not to do
- Do not edit any file under T except your own output file. Do not run the pipeline scripts. Do not open the model's raw results or other audit files. Do not re-derive the rules from the Council trackers; the rules are sections 3 and 4 here plus the instructions in the packet file.

## 7. Output
Write JSON to T/quality/nightly/{NIGHT}_{LETTER}.json with exactly this shape:
{
 "_scoring": {"auditor": "A"|"B", "night": "{NIGHT}", "laws": 11, "stored_records": n, "correct": n, "wrong_fields": n, "not_real": n, "missed": n,
   "precision_strict": "x/n = p% (Wilson 95% lo-hi)", "precision_real": "...", "recall": "...", "effective_dates": "k/11 correct"},
 "_classes": [{"name": "...", "criteria": ["3"], "instances": ["2013-S3070-02", ...], "rule": "python/regex description", "db_matches": n, "db_examples": ["..."], "needs_judgment": false}],
 "<LAW KEY>": {"records": {"<obligation_id>": {"verdict": "correct"|"wrong"|"not_real", "criteria": ["3"], "fields": {"field": "correct value"}, "quote": "the stored record's quote, copied verbatim (required: records are renumbered by later re-asks, and the gold set keeps your verdict only through this quote)", "note": "..."}},
               "missed": [{"blind": "b1", "quote": "...", "kind": "duty"|"power", "agency": "...", "dropped_by": null|"rule", "note": "..."}],
               "effective_date": {"stored": "...", "computed": "...", "verdict": "correct"|"wrong", "note": "..."}}
}
Then reply with at most 12 lines: the scoring line, each class in one line (name, count in sample, db_matches), and anything you could not verify.

## 8. Already known (do not rediscover)
- Tonight is an EXTRACTION night under prompt version 2 (eighth night with it; the whole re-ask queue was answered Oct 27-28, so most stored records in 2009-2015 laws are now re-ask answers). Your laws were answered TONIGHT (first answers or re-asks) and ingested with every gate so far: some are first answers, some are re-ask answers (a complete fresh answer for a law answered before; records carry "reasked": true). The version-2 prompt asks the model for a coverage step and an "excluded_sentences" list; ingest ignores that list. Score the stored records as usual.
- Pre-2017 texts mark new matter from UPPERCASE plain text; braces placed by rule, so an occasional status word or citation may be braced wrongly. Note it only if it caused a record error.
- Classes already handled by gates or prompt rules (count recurrences, do not re-derive): passive-subject actors; approvers as actors; aid recipients as actors; entitlements (abatements, stipends, salary increases, interest allowed, credited with) stored as duties; conditions precedent ("shall not be implemented until a certificate"); "authorized and directed" stored as a power; joint actors stored for one body; parallel per-person or per-amount provisions collapsed; local boards of elections, BOCES, borough presidents, NYC school actors, "a public body", assessing units, "the authority" under the ABC Law, NYC "acting by and through" resolutions; provisos and 200-foot licence exceptions not flagged extends_existing; relocated quotes landing on exemptions or amendment instructions; act-clause sentences quoted as records (now dropped by rule act_clause); effective-date parser gaps (provisos, "N years after it shall have become a law", "after the date on which", same-as-chapter with bill numbers or section references under rule D1, act-level and section-scoped sunsets, numbered-proviso section dates); dated recurring deadlines; cost-bearing and per-election duties; legislative bill drafting commission notices (dropped by policy, not a finding).
- Decided Oct 16 (not findings): "shall be reviewed as if it had been received" clauses are a condition of the accept power and are dropped (rule reviewed_as_if_condition); omnibus Parts now take their own effective clause (effective_rule section_part); "deemed repealed therewith" is an expiry tied to the referenced section (expires_rule with_referenced_section, date only when the chapter resolves); code ABC displays as State Liquor Authority (Division of Alcoholic Beverage Control); "the state" resolves to State agencies with unit State of New York; relocated quotes are trimmed to 60 words; an earlier chapter's sunset sentence quoted inside an amendment IS an extension record, only the law's own act clause is boilerplate; every excluded model record appears in dropped with an excluded_* rule. Fixed Oct 17 (count recurrences only): junk county units ("Entity County"); infinitive list items under a granting lead-in dropped as designations; model-named actor left Unspecified when actor_raw is passive; gender-word-only reprints; list items held as powers against a mandatory lead-in. Fixed Oct 18: Industrial development agencies group; chancellor wording to NYCPS; State employer in contract laws; "first day of the month next succeeding the Nth day" dates; dated recurring starts; kind_rule now equals the final kind.
