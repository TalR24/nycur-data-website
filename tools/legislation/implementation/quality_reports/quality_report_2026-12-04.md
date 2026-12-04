# Legislation trackers quality report, quality_report_2026-12-04

Hard failures: **0** (clean in the checks that ran; NYS validator skipped)

## Change vs quality_report_2026-11-03

New regressions since quality_report_2026-11-03: 4. Carried-over known counts (checks the earlier report did not have, so they are not new failures): 3.

- **fiscal_soft:narrative_multi_year_total**: 1 → 0 (improved -1)
- **fiscal_soft:status_in_progress**: 35 → 40 (REGRESSION +5)
- **soft:discretion_typed_as_duty**: 37 → 36 (improved -1)
- **soft:duplicate_within_law**: 154 → 152 (improved -2)
- **soft:kind_not_rederived_no_text**: 9425 → 9449 (REGRESSION +24)
- **soft:legistar_says_sunset_but_none_parsed**: 24 → 29 (REGRESSION +5)
- **soft:model_label_differs_from_rule**: 513 → 512 (improved -1)
- **soft:override_already_absent**: 485 → 510 (REGRESSION +25)
- **soft:override_ambiguous**: 28 → 1 (improved -27)
- **soft:stale_override**: 16 → 5 (improved -11)

Carried over, first measured now:
- fiscal_soft:narrative_says_capital_but_capital_null: 0 → 2 (carried over, first measured now, +2)
- gold:regressions_obligations: 0 → 3 (carried over, first measured now, +3)
- soft:override_cache_absent: 0 → 1 (carried over, first measured now, +1)

**NYS validator skipped: text cache not present in this checkout (it runs nightly on the Mac)**

## Input freshness (limit 35 days)

- report_filings.json generated 2026-12-02, 2 days old
- NYS signed index vs its bill index: signed index fresh
- NYS signed index (session 2025) last refreshed 2026-11-30, 4 days ago
- NYS bill index (session 2025) generated 2026-12-03, 1 days ago
- All inputs fresh.

## validate_obligations.py
```
validating 8,341 obligations across 2,183 laws

HARD FAILURES: 0
      0  power_with_deadline

SOFT COUNTS (tracked, not failures):
      3  code_title_agency_mismatch
     36  discretion_typed_as_duty
    152  duplicate_within_law
     28  fewer_reports_than_doris_lists
     56  fixed_date_without_date
   9449  kind_not_rederived_no_text
      1  law_text_cache_absent
     29  legistar_says_sunset_but_none_parsed
    512  model_label_differs_from_rule
    510  override_already_absent
      1  override_ambiguous
      1  override_cache_absent
    342  quotes_reprinted_text
     54  same_generic_actor_multiple_agencies
      5  stale_override

wrote /home/runner/work/nycur-data-website/nycur-data-website/tools/legislation/implementation/quality_reports/quality_report_2026-12-04.validator.json
```

## validate_against_doris.py
```
DORIS required reports: 2309
traced to a 2014-2026 local law: 1565
laws present in both corpora: 670

COVERAGE GAPS (DORIS names a reporting law, we extracted nothing): 1
  Local Law 152 of 2023: Annual Report of the Office of Nightlife

CLASSIFICATION DIFFERENCES (we extracted, but not as a report): 69
  our types on those laws: {'database or data publication': 68, 'notice or posting': 38, 'other': 35, 'outreach or education': 27, 'plan or strategy': 21, 'rulemaking': 19}

COMPLIANCE, per DORIS, for reports created by in-scope laws:
  DORIS records no filing      570
  current                      391
  overdue                      352
  no schedule in DORIS         246
```

## validate_fiscal_impacts.py (fiscal tracker)
```
validating 491 fiscal records (3,651 matters on the skip list)

HARD FAILURES: 0

SOFT COUNTS (tracked, not failures):
     17  agency_not_canonical
     14  breakdown_line_without_amount
     20  date_prepared_missing
     10  file_number_missing
      0  full_impact_column_earlier_than_succeeding
      0  later_column_dwarfs_total
     17  legistar_file_missing
     17  legistar_url_missing
     17  missing_status
      0  narrative_multi_year_total
      2  narrative_says_capital_but_capital_null
     47  no_agency_attributed
     47  nonzero_totals_no_agencies
     40  status_in_progress
      2  time_limited_without_program_end_fy

COVERAGE vs enacted local laws (laws.json), by enactment year:
  year   laws  in_table  skipped  unchecked | records dated
  2014     68        15       53          0 |      35
  2015    113        26       87          0 |      36
  2016    194        35      159          0 |      38
  2017    282        44      238          0 |      25
  2018    206        33      173          0 |      63
  2019    227        39      188          0 |      34
  2020    115        13      102          0 |      12
  2021    172        36      136          0 |      15
  2022    125        17      108          0 |      33
  2023    174        26      148          0 |      18
  2024    136        26      110          0 |      62
  2025    199        50      149          0 |      22
  2026    171        52      119          0 |      97

wrote /home/runner/work/nycur-data-website/nycur-data-website/tools/legislation/implementation/quality_reports/quality_report_2026-12-04.fiscal.json
```

## score_gold.py --strict-new (Council gold set)
```
OBLIGATIONS/POWERS gold: 2566 entries, 36 unmatched
field agreement:
  agency               2087/2124 = 0.983
  agency_unit          12/13 = 0.923
  deadline             1/3 = 0.333
  deadline_date        2018/2051 = 0.984
  deadline_kind        1998/2011 = 0.994
  deadline_text        3/9 = 0.333
  deadline_type        14/55 = 0.255
  due_date             2/12 = 0.167
  existing_code        2090/2111 = 0.99
  kind                 1785/1800 = 0.992
  recurrence           2000/2001 = 1.0
  unit                 29/58 = 0.5
regressions: 3
  {'type': 'gold_correct_record_missing', 'matter_id': '6860235', 'quote': 'If the responsible agency identifies, based on a review of available data, that a program rent benefit may be transferred pursuant to subdivision 4-a of section 467-b of the real property tax law, the', 'override': 'add: reconcile 2026-09-27'}
  {'type': 'known_wrong_value_still_present', 'matter_id': '5400747', 'field': 'deadline_date', 'value': None, 'obligation_id': '5400747-09'}
  {'type': 'known_wrong_value_still_present', 'matter_id': '3995448', 'field': 'agency', 'value': 'DEP', 'obligation_id': '3995448-21'}

FISCAL gold: 180 entries, 1 unmatched
field agreement:
  agencies_abbrev      22/22 = 1.0
  costs_already_in_financial_plan 2/2 = 1.0
  fiscal_table_columns 3/3 = 1.0
  fiscal_table_columns[0].expenditure / net 1/1 = 1.0
  fy_first_effective   2/2 = 1.0
  net_fiscal_impact    12/12 = 1.0
  outlasts_statement   5/5 = 1.0
  program_end_fy       13/13 = 1.0
  sunset_quote         3/3 = 1.0
  time_limited_program 8/8 = 1.0
  total_capital        2/2 = 1.0
  total_expenditure    30/30 = 1.0
  total_revenue        23/23 = 1.0
  totals_basis         11/11 = 1.0
regressions: 0

obligation disagreements by cause: {'later judge override': 1, 'pipeline/rule value': 2}
record_overrides entries contradicting a gold-correct entry: 34 (judge each blind, then keep one side: override or gold)
vs previous gold_score.json: 0 new, 0 resolved
```

## validate_duties.py --per-session (NYS)
```
NYS validator skipped: text cache not present in this checkout (it runs nightly on the Mac)
```
