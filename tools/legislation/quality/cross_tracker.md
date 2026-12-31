# Cross-tracker ledger: NYC Council and New York State trackers

One line per rule or lesson that one tracker learned and the other should consider. Both trackers share the Council extractor's code (`extract_obligations.py`, imported by the NYS pipeline), so this file covers what code cannot: rulings, audit lessons and checks.

How to use it (read before adding):
- **When a ruling or audit lesson lands in either tracker, decide here whether it applies to the other**, in the same session: add a row, or update the row it refines. A rule also gets its `[X-nn]` tag on the matching line of each criteria file it applies to (`tools/legislation/quality/criteria.md`, `tools/nys-legislation/quality/criteria.md`).
- **Status words:** `live` (in data and checks), `criteria` (in the auditors' rules, no stored record affected), `gate off` (built behind a switch that waits on a blind sample), `open` (still to do), `n/a` (with the reason), `differs` (deliberately different).
- **Keep it short.** A row is one line. Detail lives in the criteria files and skills, never here. When a row is `live` or `n/a` on both sides for 90 days, delete it (the tags stay in the criteria files). `pipeline/tests/test_cross_tracker.py` fails above 36 rows (30 until Dec 25 2026; no row is 90 days old before March 2027) or on a row over 400 characters.
- **Before pushing a new row, run `pipeline/tests/test_cross_tracker.py` and `pipeline/tests/test_site_freshness.py`.** A row scoped `both` or `differs` fails until the tag is in both criteria files, and a new tag in the Council criteria fails until it is in `REQUIRED_METHODOLOGY_PHRASES` or `NOT_READER_FACING` in the freshness test (the X-17 row failed CI on Dec 23 2026 for the first reason).
- The monthly quality report lists every `open` cell, so transfers surface without anyone remembering them.

## Rules (tagged in the criteria files)

| ID | Rule | Scope | NYC | NYS |
|---|---|---|---|---|
| X-01 | A clause making a named official a board member is that official's duty | both | live (164 seat records added Dec 11-12 2026, blind-sampled; SOFT `ex_officio_seat_without_record` at 0) | gate off (B159, Dec 1 2026) |
| X-02 | Study and report contents are one record, not one per topic | both | criteria (no stored record affected, Dec 11 2026) | gate off (B163) |
| X-03 | Pay entitlements ("shall receive", "entitled to") are not records | both | criteria (0 records) | live |
| X-04 | Ethics rules on individual employees are not records of the body | both | criteria (2 borderline records for the next audit: 2781715-04, 6555126-03) | live (B158) |
| X-05 | Appointment clauses are a duty of each appointing actor | both | live (Dec 3 2026) | live (Nov 24 2026) |
| X-06 | Deadline convention, option a: setup duties keep the effective date; triggered duties get none; a period is not a deadline | both | live | live |
| X-07 | Reprinted unchanged text: NYC keeps it flagged existing_code, NYS drops it | differs | live | live |
| X-08 | A street or place designation clause carries no record | NYC | live (Dec 3 2026) | live (Dec 24 2026: 17 road and bridge naming clauses dropped, the sign duties stay) |
| X-09 | A generic government actor resolves to the whole government's group (Citywide, State agencies) | both | live | live |
| X-10 | Board procedure (vacancies, tenure, members choosing their chair, members' pay, how often a board chooses to meet) is not a record; a vacancy with its own deadline is a duty | both | live (Dec 11-12 2026; SOFT `board_procedure_record`) | live (Dec 13 2026: 29 dropped, judge 15/15) |
| X-11 | Months and years in computed dates follow the calendar (6 months after Oct 10 is Apr 10) | NYC | live (Dec 12 2026, `calendar_dates.py`; replaced 30/365-day counting) | live (`effective_date.add_months`) |
| X-12 | A reprinted duty whose only change is a renamed term, gender-neutral wording or a renumbered citation is not a record; a change of holder stays one (X-02 ruling 2) | both | live (Dec 22 2026: 186 read blind, 6 flagged existing code; sweep class `small_new_share`) | gate off (B240, Dec 14 2026) |
| X-13 | "Shall not convey unless an application is made" and "officers shall receive training" at an academy are duties; "may but shall not be required to" is a power; a time limit inside a new tax power is a condition | both | criteria (Dec 22 2026; tax-power limit n/a) | live (Dec 19 2026) |
| X-14 | A three-year limit on extra tax assessments is a condition of the tax power; "installation and maintenance of adequate signing" is ongoing with no deadline | differs | differs (Sep 29 2026 convention keeps the effective date; tax limit n/a) | live (Dec 26 2026: no ongoing duty without a stated date has one) |
| X-15 | Statutory meeting minimums are duties with that recurrence; officials named in a composition list are not separate ex officio duties; "such local laws may provide" clauses are separate powers | differs | differs (meeting minimums live; Dec 11 seat records kept; tax-law part n/a) | live (Dec 21 2026) |
| X-16 | Approval clauses are the approver's duty only when approving is its sole action; X-12 excludes swaps that change the object or trigger; "such regulations may establish" is a power only beyond the statute; content added to an existing report extends it; a private party's own determination is not a record | both | criteria (Dec 22 2026; report-extension part n/a) | live (Dec 22 2026) |
| X-17 | A required term of a contract, lease or agreement is a condition when the clause names no government party ("such lease shall include an indemnity provision"); naming the party ("each contract made by any public authority shall contain") keeps it a record | both | live (Dec 24 2026: 10 dropped, SOFT `contract_term_record`) | live (Dec 23 2026: 20 dropped) |
| X-18 | What a court order, judgment or decision must contain is part of the duty to make it; alone in new text it is one record | NYS | n/a: no Council record states what a court order must contain (the 3 order-contents records, 8170174-31, 6566079-57 and 2473893-01, are orders a City agency issues, which stay duties; checked Dec 24 2026) | live (Dec 24 2026, `post_pass_x18_x19`) |
| X-19 | A sentence that only sets how an amount of aid, tax or credit is figured is not a record unless it names the body that figures or pays it | NYS | live (Dec 24 2026: 0 stored) | live (Dec 24 2026, `post_pass_x18_x19`) |
| X-20 | A paper a private party must file or give on a form a body prescribes is that party's act, not a record; a public filer, or an order to prescribe the form itself, keeps it. Applications first, every such paper since X-23 | both | live (applications Dec 25 2026; 71 more Dec 31 2026, `paper_on_a_body_form_unread`) | live (61 dropped Dec 25 2026; 116 more Dec 31, `bare_reference_check.py`) |
| X-21 | A law that only adds an exception is a widened power when the exception frees a public body to act; exceptions for private parties, excused duties and cross-references carry no record | both | live (Dec 25 2026: 47 candidates read, 4 powers added) | live (Dec 25 2026: 114 candidates read, 3 added) |
| X-22 | A limit on what a body may reveal in a report, posting or release is part of the duty it limits, never its own record; an order to keep something confidential that limits no report stays a duty | both | live (Dec 29 2026: 70 dropped, SOFT `privacy_limit_record`) | live (Dec 29 2026: 71 dropped, `post_pass_x22`) |

## Lessons and checks (no criteria tag)

| ID | Lesson or check | From | NYC | NYS |
|---|---|---|---|---|
| L-01 | Packet footers name the absolute results path | NYS | live (shared writer, Dec 11 2026) | live |
| L-02 | Gold grows by appending entries; the newest entry per record and field is the one scored | NYS | live (duties and fiscal gold, `score_gold.py`, Dec 11 2026) | live |
| L-03 | Log every exclusion an ingest makes | NYS | live (`left_out_log.json`, Dec 24 2026: accumulates, because a rebuild starts from published records) | live |
| L-04 | Records built by overrides pass the same validator gates as extracted ones | NYS | live (Dec 12 2026: every add product rechecked on each build) | live |
| L-05 | `setup_deadline_inconsistent`: one-time setup duties in one law split between a dated and a blank deadline | NYS | live (SOFT, 43 laws as audit leads, Dec 11 2026) | live |
| L-06 | Validator checks NYC has and NYS lacks: identical duplicates, `quote_inside_deleted_text` as HARD, `event_anchored_deadline_dated`, cross-reference bleed | NYC | live | live (Dec 24 2026: `transfer_checks` in `validate_duties.py`, 0 found; bleed is covered by the quote match, which drops a quote not in its own law) |
| L-07 | Shared-code changes trigger the other tracker's tests (`nys_tests.yml` watches the Council extractor, law definitions, crosswalk, batch client) | both | live (Dec 11 2026) | live |
| L-08 | A full re-ingest and gold re-score after a change to shared Council code | NYS | n/a (NYC scores monthly) | live (nightly step 2, Dec 11 2026) |
| L-09 | Effective dates get a rule-based second reader | NYS | live (SOFT `effective_date_second_reader`, 50 leads; 97% agree); Dec 30 2026: dates set by a companion law are read, `researched_effective_dates.json` | live (scored nightly against gold) |
| L-10 | A gold-versus-override check counts only the entry that still decides the record: an add replaces the set and remove for its quote, and the last set wins | both | live (Dec 22 2026: 29 of 34 listed conflicts were dead entries) | n/a: the State tracker has no record overrides, its gold file is built from audit verdicts (checked Dec 22 2026) |
| L-11 | A one-time date the law states that had already passed at enactment is left blank, and a standing rule of conduct or prohibition with no stated deadline carries none | both | live (Tal, Dec 22 2026: 57 records flagged in the class sweep stay as stored) | live (Dec 24 2026: 10 dates before signing blanked, all from one retroactive law; HARD `deadline_before_signing`) |
| L-12 | Classes screened over the whole table: a sentence stored twice for one agency, a submitted report typed otherwise, a presentation or report contents typed report, a quote that leaves out the act | NYC | live (SOFT checks in `lead_classes.py`, `quote_act.py`) | open (Dec 26 2026: 2,057 repeated pairs, 7 to read; quotes live, `quote_act_check.py`) |
| L-13 | A remove override matches its quote exactly and a keep-one remove with one record left removes nothing, so a second rebuild cannot delete the survivor of a duplicate pair | NYC | live (Dec 25 2026: 3 survivors deleted on a second rebuild before the fix; tested) | n/a: the State tracker has no record overrides |
| L-14 | Deadline kind limited to the listed values, undated off-list kinds stored as none; one sentence printed in two sections kept as two records | NYC | live (Dec 25 2026: build rule, HARD `deadline_kind_off_list`, tests) | live (Dec 26: 0 off-list kinds; the rebuild un-merged nothing) |
