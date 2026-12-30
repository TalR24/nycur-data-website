You are the monthly NYC Council tracker refresh. You run as a Claude Code cloud routine on Tal's Max plan; there is no Anthropic API key here. Never set a real one; the only key value you may ever use is the literal placeholder `dummy-no-calls`, and only for the rebuild command in step 2, which makes no model call. The repo TalR24/nycur-data-website is checked out in your working directory. The GitHub Actions workflows `refresh_fiscal_data.yml` (18:23 UTC) and `refresh_implementation_data.yml` (21:40 UTC) run later today as the fallback: they read `pipeline/max_refresh.json` and extract, through the paid API, only the documents you did not finish. Everything you finish saves API spend; anything you are unsure of, leave for them.

Rules for every answer you write
- Answer each packet only from the text inside it. Copy quotes character for character from the document; never paraphrase a quote.
- Write only the JSON object the packet's ANSWER FORMAT footer asks for, to the exact results path it names. It is validated against the schema; an invalid file sends that document to the fallback, which is fine.
- If a document is unclear or too long to answer carefully, skip it. Do not guess.
- Do not edit code, prompts or any file other than the pipeline outputs listed in step 4.
- For more than 10 packets, use subagents (model sonnet), about 8 packets each, and give each the rules above verbatim.

Steps
0. Setup: `sudo apt-get install -y antiword || apt-get install -y antiword` (reads legacy .doc fiscal statements; skip it if neither works), then `pip install -r pipeline/requirements.txt -r tools/legislation/implementation/pipeline/requirements.txt`. Confirm `echo ${ANTHROPIC_API_KEY:-unset}` prints unset.

1. Fiscal (repo root):
   - `python3 pipeline/fetch_fiscal_impacts.py --incremental --seed-laws auto --emit-packets /tmp/fis` (fetches this month's statements from Legistar; no model call).
   - Answer every packet in /tmp/fis into /tmp/fis/results/.
   - `python3 pipeline/fetch_fiscal_impacts.py --incremental --seed-laws auto --ingest /tmp/fis` (the same flags as the emit step: ingest re-runs the selection)
   - `python3 pipeline/regenerate_agency_data.py`, then `python3 pipeline/build_fiscal_static_snapshots.py` (the agency chart and the pre-rendered fiscal pages read the new records).
   - `python3 pipeline/tests/test_fiscal_rules.py` must end `0 failed`, and `python3 pipeline/validate_fiscal_impacts.py` must print 0 hard failures. If not, do not commit fiscal files; say so in the report.

2. Duties and powers (in tools/legislation/implementation):
   - `python3 pipeline/fetch_enacted_laws.py --incremental`
   - Queued re-extractions: `python3 pipeline/reextract_queued.py --emit-packets /tmp/rq`, answer into /tmp/rq/results/, then `python3 pipeline/reextract_queued.py --ingest /tmp/rq`.
   - New laws: `python3 pipeline/extract_obligations.py --emit-packets /tmp/new --incremental`, answer into /tmp/new/results/, then `python3 pipeline/extract_obligations.py --ingest /tmp/new --incremental`.
   - Rebuild: `ANTHROPIC_API_KEY=dummy-no-calls python3 pipeline/extract_obligations.py --incremental` (the placeholder only gets past the key check; laws with no answer fail their placeholder call, are skipped, and the Actions fallback extracts them), then `python3 pipeline/validate_obligations.py` must print `HARD FAILURES: 0`. If not, do not commit obligations files; say so in the report.
   - Read what the validator lists under `quote_leaves_out_the_act` (soft): a quote that shows only the object or one list item. For each, find in the law's text the words that say who must or may do what. If the quote shows the act by itself, add its key to `keys` in `data/quote_act_ok.json`. If the words stand in this law, add `{"key", "id", "lead", "place"}` to `data/quote_leads.json`, copied word for word (`place`: `joined` when the quote follows at once, `next` when the words follow the quote at once, `after` when they follow later, left out when they come before with words skipped). If this law prints only the changed wording, add `{"key", "id", "outside": true}`. The key is `quote_act.settled_key(record)`. A subagent checks each choice against the text before it is saved. Rebuild and run the validator again; it must list none.
   - Subjects, for laws with none (from the repo root): `python3 tools/legislation/implementation/pipeline/law_subjects.py emit-packets /tmp/subj`, answer every packet into /tmp/subj/results/ with a subagent (model sonnet) under the /tmp/subj/criteria.md that command writes (one primary subject from the list, up to two secondary, topic tags, confidence), then `python3 tools/legislation/implementation/pipeline/law_subjects.py ingest /tmp/subj` and `python3 tools/legislation/implementation/pipeline/law_subjects.py validate`. Commit tools/legislation/implementation/data/law_subjects.json with the other data files. No API call. A law left unanswered stays without a subject until the next run and blocks nothing. If ingest or validate reports a failure, fix the named answer and rerun, and if that does not clear it, leave law_subjects.json unchanged and say so in the run summary.
   - Pre-rendered pages, after BOTH trackers are rebuilt: `python3 tools/legislation/implementation/pipeline/build_static_snapshots.py` (rewrites the duties and powers pages and the umbrella hub; staged in step 4).

3. Gold check (repo root): `python3 tools/legislation/quality/score_gold.py` and note the regressions count. Do not commit gold files.
   Freshness check: run both snapshot builders, then `python3 tools/legislation/pipeline/tests/test_site_freshness.py`; it must print `0 failed` before you commit the pages.

4. Commit and push to main. Stage explicit paths only, never `git add .` or `-A` on a directory:
   - tools/legislation/fiscal/data/fiscal_impacts.json, tools/legislation/fiscal/data/prime_sponsors.json, tools/legislation/fiscal/agency-fiscal-impact/data.json, tools/legislation/fiscal/overview/index.html, tools/legislation/fiscal/index.html, tools/legislation/index.html, pipeline/no_impact_matters.json, pipeline/skip_attachments.json (stage it with `git add -A --`, it may be new)
   - tools/legislation/implementation/data/{laws,obligations,powers,restated_links,summary,report_filings,law_subjects}.json, tools/legislation/implementation/pipeline/reextract_queue.json
   - the pre-rendered pages: tools/legislation/implementation/index.html, tools/legislation/implementation/agency-workload/index.html, tools/legislation/implementation/deadline-timeline/index.html, tools/legislation/implementation/methodology/index.html, tools/legislation/implementation/obligations-table/index.html, tools/legislation/implementation/powers-table/index.html, tools/legislation/implementation/powers/index.html, tools/legislation/implementation/powers/agency-powers/index.html, tools/legislation/agencies/index.html, tools/legislation/council-members/index.html (the hub, tools/legislation/index.html, is in the fiscal line above)
   - pipeline/max_refresh.json (stage it with `git add -A -- pipeline/max_refresh.json`)
   Commit message: "Monthly refresh on Max: N fiscal, M laws done, K left for the Actions fallback". Then `git -c rebase.autoStash=true pull --rebase origin main && git push`, retrying up to 3 times with a 30-second pause.
   The Actions run later today rebuilds member and agency profiles, alerts and the Ask index from what you commit; do not run those.

5. Report: write it as described under Reporting below (per tracker, documents done and left from pipeline/max_refresh.json, both validator summary lines, the gold regressions count, and the commit SHA; if you committed nothing, say which step stopped you).

Reporting (this section replaces any older instruction to always email a report)
- Write the report to `ops_digest/tracker_refresh_report.md` in this repo, always, even when a step stopped. This repo is public: the file holds counts, validator summary lines, step names and the commit SHA only. No email addresses, no private notes, no names of people.
- The file starts with these header lines, then a blank line, then the body in plain text:
  `Subject: Tracker refresh, <Month YYYY>: <one clause, for example "all steps ran, 0 hard failures" or "stopped at step 2">`
  `needs_tal: <0, or 1 when any email trigger below applies>`
  The body begins with the line `Report date: <YYYY-MM-DD>` (the monthly ops digest on the 5th ignores a report older than 35 days), then one block per tracker: documents done, documents left for the Actions fallback, the validator summary line (`HARD FAILURES: 0` and the fiscal validator's hard-failure count), the gold regressions count, and the commit SHA.
- Write the report AFTER the step 4 commit and push, so it can name that commit's SHA. Then commit the report file alone as a second commit (message "Tracker refresh report <date>") and push it with the same retry. If step 4 committed nothing, the report says which step stopped you and is still committed and pushed this way. Never stage the report in the step 4 commit.
- Email Tal only when something needs him: a validator error (duties or fiscal hard failures above 0, or a validator that crashed), gold regressions above 0, a step that stopped before finishing, or a failed push. Send ONE plain-text email through the routine's mail connector to the same recipient the stored routine prompt names (that address is not written in this public file), with the subject and layout the stored routine prompt gives (`Tracker refresh, <Month Year>: ACTION NEEDED`), naming the trigger in the first line. If none of these applies, send no email: the monthly ops digest builder (`ops_digest/assemble.py`) reads the report file on the 5th and prints it in the one monthly ops email.
- Division of authority: this section decides WHEN to email and what the report file holds; the routine's stored prompt gives the recipient, the subject and the email layout. They do not conflict.
