# Audit trend

Comparable, cumulative scoring of every audit round. Columns: date, round, tracker, stratum, n,
precision [95% CI], recall [95% CI], note. "n" is records checked (obligations/powers) or bills
checked (fiscal). Precision/recall use the Wilson interval (score.py). Seed rows below predate the
structured-results harness and are not re-scored; everything after is produced by
`score.py --append-trend`.

| date | round | tracker | stratum | n | precision [CI] | recall [CI] | note |
|---|---|---|---|---|---|---|---|
| 2026-09-23 | haiku data (round 1) | obligations | sonnet+protected | 52 | 28/52 = 0.538 | - | prose results, not re-scored |
| 2026-09-26 | pilot-2 blind A/B, Sonnet side | obligations | pilot | 262 | 224/242 = 0.926 | 224/244 = 0.918 | prose results, not re-scored; correct+wrong=242, correct+missed=244 |
| 2026-09-26 | pilot-2 blind A/B, committed (Haiku) side | obligations | committed | 249 | 146/183 = 0.798 | 146/212 = 0.689 | prose results, not re-scored; Haiku records replaced Sep 26, skip for gold |
| 2026-09-27 | spot audit (15 laws) | obligations | sonnet | 75 | 67/73 = 0.918 | 67/69 = 0.971 | prose results, not re-scored; raw sums from spot_audit_results.json (67 correct, 6 wrong, 2 missed) |
| 2026-09-27 | audit4 Sonnet sample | obligations | sonnet | 72 | 50/67 = 0.746 | 50/55 = 0.909 | prose results, not re-scored; raw sums from audit4/results_sonnet.json (50 correct, 17 wrong, 5 missed) |
| 2026-09-27 | audit4 protected sample | obligations | protected | 104 | 52/72 = 0.722 | 52/84 = 0.619 | prose results, not re-scored; raw sums from audit4/results_protected.json (52 correct, 20 wrong, 32 missed) |
| 2026-09-23 | round 1 | fiscal | - | 16 | 3/16 = 0.188 | - | prose results, not re-scored |
| 2026-09-24 | round 4 | fiscal | - | 20 | 12/20 = 0.600 | - | prose results, not re-scored |
| 2026-09-24 | round 5 | fiscal | - | 20 | 16/20 = 0.800 | - | prose results, not re-scored |
| 2026-09-24 | round 6 | fiscal | - | 24 | 18/24 = 0.750 | - | prose results, not re-scored |
| 2026-09-27 | audit4 fiscal | fiscal | - | 14 | 8/14 = 0.571 | - | prose results, not re-scored |
| 2026-09-23/26/27 | duty/power label agreement rounds 1-4 | obligations | kind label | 80-90 | 67/80, 76/90, 78/90, 78/90 | - | prose results, not re-scored; model label 86/90 |

Note: `seed_gold_from_past.py`'s re-score of the audit4 Sonnet sample (`_seeded/audit4_sonnet/`,
run through `score.py`) counts 30 correct, not 50. Its per-matter "correct" count in
results_sonnet.json has no R-labels, so the script infers the correct set as "every record minus
the ones named in wrong_detail"; for 20 of the 50 stated-correct records that inference could not
be made to match the stated count (7 of the round's ~54 matters), and those records were written
to gold_unparsed.json instead of the gold set. wrong (17) and missed (5) matched exactly. The row
above is the raw, unscored total from the source file, per this rework's instruction.
| 2026-09-27 | audit 5 Sonnet laws (Sep 28) | obligations | recent+sonnet | 118 | 86/111 = 0.775 [0.689, 0.843] | 86/93 = 0.925 [0.853, 0.963] | scored by score.py |
| 2026-09-27 | audit 5 fiscal, verifier-passed bills (Sep 28) | fiscal | plain+tricky | 20 | 16/20 = 0.800 [0.584, 0.919] | - | scored by score.py |
| 2026-09-27 | audit 6 Sonnet laws (Sep 28, after audit-5 rules) | obligations | recent+sonnet | 198 | 176/192 = 0.917 [0.869, 0.948] | 176/182 = 0.967 [0.930, 0.985] | scored by score.py |
| 2026-09-27 | audit 6 protected laws (20 reconciled + 16 hand-fixed) | obligations | protected+recent | 219 | 145/191 = 0.759 [0.694, 0.814] | 145/173 = 0.838 [0.776, 0.886] | scored by score.py |
| 2026-09-27 | audit 6 fiscal (Sep 28) | fiscal | plain+tricky | 18 | 15/18 = 0.833 [0.608, 0.942] | - | scored by score.py |
| 2026-09-28 | audit 7 Sonnet laws (Sep 28) | obligations | recent+sonnet | 137 | 111/132 = 0.841 [0.769, 0.894] | 111/116 = 0.957 [0.903, 0.981] | scored by score.py |
| 2026-09-28 | audit 7 fiscal (Sep 28) | fiscal | plain+tricky | 19 | 17/19 = 0.895 [0.686, 0.971] | - | scored by score.py |
| 2026-09-28 | audit 7 protected laws, all reconciled (Sep 28) | obligations | protected | 286 | 222/264 = 0.841 [0.792, 0.880] | 222/244 = 0.910 [0.867, 0.940] | scored by score.py |
| 2026-09-28 | audit 8 Sonnet laws (Sep 28) | obligations | recent+sonnet | 133 | 97/122 = 0.795 [0.715, 0.857] | 97/108 = 0.898 [0.827, 0.942] | scored by score.py |
| 2026-09-28 | audit 8 fiscal (Sep 28) | fiscal | plain+tricky | 18 | 15/18 = 0.833 [0.608, 0.942] | - | scored by score.py |
| 2026-09-28 | audit 8 protected (reprint flag shown from quotes_restated_text: 60 criterion-6-only errors not comparable; 75.2% excluding them) | obligations | definitions+protected | 329 | 194/318 = 0.610 [0.555, 0.662] | 194/205 = 0.946 [0.906, 0.970] | scored by score.py |
| 2026-09-28 | audit 9 Sonnet laws, after the class sweep (calibration: 43/45 = 95.6% agreement with audit 6) | obligations | recent+sonnet | 181 | 155/170 = 0.912 [0.860, 0.946] | 155/166 = 0.934 [0.885, 0.963] | scored by score.py |
| 2026-09-28 | audit 9 fiscal | fiscal | plain+tricky | 18 | 18/18 = 1.000 [0.824, 1.000] | - | scored by score.py |
| 2026-09-28 | audit 9 protected laws, after the class sweep and reprint fix | obligations | definitions+protected+recent | 314 | 280/300 = 0.933 [0.899, 0.956] | 280/294 = 0.952 [0.922, 0.971] | scored by score.py |
| 2026-09-28 | audit 10 Sonnet laws (after sweep 2) | obligations | sonnet | 140 | 124/134 = 0.925 [0.868, 0.959] | 124/130 = 0.954 [0.903, 0.979] | scored by score.py |
| 2026-09-28 | audit 10 protected laws (4 unverifiable records skipped) | obligations | definitions+protected+recent | 311 | 272/294 = 0.925 [0.889, 0.950] | 272/289 = 0.941 [0.908, 0.963] | scored by score.py |
| 2026-09-28 | audit 10 fiscal | fiscal | plain | 16 | 14/16 = 0.875 [0.640, 0.965] | - | scored by score.py |
| 2026-12-03 | full-site audit, blind spot check (seed 20261203; 8 of the 15 newest laws + 12 from 2017-2026; before fixes) | obligations | recent+sonnet | 95 | 83/95 = 0.874 [0.792, 0.926] | 83/94 = 0.883 [0.802, 0.933] | one Opus auditor, full law text, orchestrator adjudicated the classes; not run through score.py; newest 8 laws alone 52/59 |
| 2026-12-03 | full-site audit, fiscal spot check (seed 20261203; 8 of the newest 40 + 12 older; before fixes) | fiscal | plain+tricky | 20 | 16/20 = 0.800 [0.584, 0.919] | - | 2 of the 4 differences are deliberate audited overrides now written into criteria.md; Int 0846 corrected; Int 1447-2017 left for a ruling |
| 2026-12-03 | corpus sweep of the audit's classes (135 packets, two blind Opus judges; unresolved actors, reprint flags, contract clauses, under-extracted laws, civil justice coordinator) | obligations | sweep | 135 packets | - | - | judges agreed on 100/100 answers in 11 shared packets and matched 9/10 hidden gold items on the verdict; 40 records added (24 duties, 16 powers), 3 actors resolved, 2 reprint flags cleared; 2 judge changes dropped because they contradicted gold; Int 1447-2017 kept (Tal) |
| 2026-12-03 | Tal's rulings on the sweep's open classes | obligations + fiscal | rulings | - | - | - | 24 street naming records removed (validator HARD street_naming_designation_record), 21 civil justice records moved to Mayor's Office, 2 LL 54 of 2024 contract duties added as Citywide, board procedure clauses not recorded, draft bill T2026-2605 out of the fiscal table (is_proposed_bill reads Legistar's file number) |
| 2026-12-22 | gold tiebreak 5 (34 override conflicts, 2 blind Opus judges each) + term-swap sweep X-12 (186 records, 1 judge each, adjudicated) + DORIS match sample (seed 20261222; 30 matches under 0.6 confidence + 10 at 1.0, 2 judges) | obligations + fiscal | tiebreak+sweep | 34 + 186 + 40 | - | - | judges agreed on 34/34; 29 conflicts were entries a later tiebreak had replaced (detector fixed, now 0), 1 record removed, 3 dates and 1 agency changed, 3 standing regressions closed, gold 0 conflicts / 0 regressions; term swap 6 flagged of 186; matches 6/40 wrong on both judges = 0.15 [0.07, 0.29], matcher now prefers a cadence fit and best match first, 9 pairs pinned as rejected; fiscal 47 no-agency bills read twice (47/47 agree), 4 assigned |
| 2026-12-22 | merged twin adds (7 groups, 16 sentences, 2 blind Opus judges) + report matcher second pass | obligations | sweep | 16 | - | - | judges agreed 7/7 that every sentence is its own duty; extractor keeps twin adds apart, 9 duties restored (8,503), 1 deadline corrected; exact-cadence tiebreak, pinned matches and the CURE alias, matched duties 582 to 586; gold 0 conflicts, 0 regressions |
| 2026-12-22 | class sweep (570 records in the standing sweep classes that no gold entry or override had judged; 12 blind Opus readers, then 3 more on all 96 proposed changes) + second DORIS match sample (seed 20261223; 30 under 0.6 + 10 at 1.0, 2 readers) + 7 uncertain term swaps (2 more readers) | obligations | sweep | 570 + 40 + 7 | - | - | sweep: 426 right, 144 flagged; of 96 sent to a second reader 83 agreed, 10 were right as stored, 3 split; 73 applied (53 dates, 24 reprint flags, 3 removed, 1 to power), 9 held (date before enactment), 48 held on two conventions; match sample 6 of 40 wrong again (5/30 low, 1/10 high), a once-versus-recurring mismatch now needs a 0.8 name match, matched 586 to 567; term swaps 3 flagged existing code, 4 new matter; gold 0 conflicts, 0 regressions |
| 2026-12-25 | eight leads from the topic page recount: four record classes screened over all 8,477 duties (273 flagged, one blind Opus judge each), then every proposed change plus 22 unmarked controls read blind a second time (187 items, 4 Opus readers) | obligations | sweep | 273 + 187 | - | - | second readers agreed on 17/17 duplicates, 15/16 retypes, 2/2 presentations, 74/76 additions to an existing report, 11/13 contents of a new report and 0/9 fragments (7 read as additions to an existing report, left as stored); applied by override: 26 records removed, 18 retyped, 74 flagged amends_existing_report, 1 date; 1 removal dropped because gold holds the record, 2 held for a check, 1 recurrence fix an override cannot pick; duties 8,477 to 8,451; removes made exact and keep-one made safe to rerun after a second rebuild deleted 3 survivors; 5 SOFT checks added; gold 0 conflicts, 0 regressions |
| 2026-12-25 | third blind read of the 24 items the first two readers split on or cautioned (2 Opus readers), two-of-three majority applied | obligations | tiebreak | 24 | - | - | 3 more duplicates removed, 9 more records flagged amends_existing_report, 1 retyped, 2 dates and 1 recurrence corrected (a `where` set picks one of two records cut from one sentence); 6 left as stored (gold holds one, extra duties in two, a recurring section, a three-way split, two real duties); duties 8,451 to 8,448; report counts leave out the 83 flagged records (1,415); the six duties of Int 0908-2024 marked contingent on voter approval; gold 0 conflicts, 0 regressions |
