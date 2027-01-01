Subject: Tracker refresh, January 2027: stopped at step 2 (duties validator 3 hard failures)
needs_tal: 1

Report date: 2027-01-01

Fiscal: documents done 0, left for the Actions fallback 0 (no new packets). Fiscal validator hard failures: 0. test_fiscal_rules: 130 passed, 0 failed.
Duties and powers: 11 of 14 new laws answered on Max, 3 left (matters 8281463, 8281464, 8281465: Local Laws 186, 184, 185 of 2026, skipped as too long or no clear actor). Validator: HARD FAILURES: 3 (law_without_records_or_reason for those 3 laws), so no obligations files or pages were committed. max_refresh.json lists all 14 laws as left for the fallback. Site freshness test: 18062 passed, 2 failed (profiles not rebuilt, the Actions run does that).
Gold regressions: 0.
Commit SHA (step 4): 1cf2253 (fiscal files and max_refresh.json only).
Not done: law_subjects.json not committed (13 answered, 1 unanswered).
