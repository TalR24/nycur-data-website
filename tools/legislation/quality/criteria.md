# Extraction audit criteria (Sep 27 2026)

Read-only. Judge each record against the source document in its packet only. Write your results file with a python heredoc via Bash (you have no Write tool); touch nothing else.

## Duties and powers (Duties / Powers trackers)
A record is CORRECT if all hold:
(1) the quote appears in the law text (ignore {{ }} markers and whitespace);
(2) it is a real duty (the law requires a city agency or official to do something) or power (the law authorises one to act), not a private party's obligation or a construction clause;
(3) the agency is right, or honestly unresolved when the law names none; when a `unit` is shown, the unit is the office/body the law names and the agency is its parent or convening agency (offices inside a department count under the department; task forces/boards under the agency that convenes them; Mayor's Office only when the law has the mayor create or designate it; "Citywide (all agencies)" only for duties on every/each/all/any agency);
(4) kind duty/power is right;
(5) deadline and recurrence are right (months and years count on the calendar [X-11]), or blank when the law states none (powers carry no deadline by design); a duty that begins when the law takes effect keeps the effective date as its deadline, a duty triggered by a request, event or precondition gets none, a stated recurring date is its first occurrence on or after the effective date, and a period ("for 60 months after") is not a deadline [X-06];
(6) it is new matter this law creates, or is flagged existing_code=True when the law only reprints it.
Otherwise WRONG: name the failed criterion. A duplicate of another record in the same law is WRONG. MISSED = a duty or power the law creates in new matter with no record.

## Fiscal estimates (Fiscal Impacts tracker)
The tracker keeps ONE figure per category per bill. Rules it applies (check the record against them, not against your own preference):
- total_expenditure/total_revenue/total_capital come from the statement's table: the "Full Fiscal Impact" column (an ANNUAL amount at full implementation); when there is no Full column, the last fiscal-year column; the sum of columns when the full column is zero (a one-time cost); the narrative's stated figure only when the table is empty. Costs are positive; a revenue loss is a cost.
- Costs the statement says are already in the city's Financial Plan/budget are left out (costs_already_in_financial_plan).
- A time-limited program (pilot) whose end the statement states: if the statement's columns cover the whole program, the figure is the sum of its years (totals_basis program_life_sum); if the program outlasts the columns, the figure is the annual full-impact amount with outlasts_statement=true and program_end_fy set.
- A statement that prices a multi-year plan as one total (a ten-year plan of two five-year phases, for example) is stored at that plan total under totals_basis program_life_sum even though time_limited_program is false, when the Full Fiscal Impact column is only the first ramp-up year; the override's figure_note names the years covered and which figures were used where the narrative and the table disagree (Int 1557-2019).
- When the statement's own printed total differs from the Full Fiscal Impact column, the stored figure is the one an audited override pins with totals_basis document_stated, and the record is correct when it matches that override (Int 1285-2025 stores 340,945 where the Full column reads 370,748).
- A cost priced on the capital budget is stored under total_capital, never under expenditure, and the columns carry it under capital; a total the statement gives over several fiscal years is the sum of the years it prices.
- net_fiscal_impact = revenue - expenditure - capital (negative = cost to the city).
- totals_basis names which rule produced the figure.
A record is CORRECT if its figures, basis, flags and agencies follow those rules from the statement; else WRONG with the exact field and the right value.

## Results format

Auditors write results as structured JSON, not prose, so every round can be scored and merged
into the gold set by machine.

### Obligations / Powers (per law, keyed by matter_id)

```json
{
  "<matter_id>": {
    "records": {
      "R1": {
        "verdict": "correct" | "wrong",
        "criteria": ["3"],
        "fields": {"agency": "<the right value, when verdict is wrong>"},
        "note": "one line, cite the section"
      }
    },
    "missed": [
      {"quote": "...", "kind": "duty" | "power", "agency": "...", "note": "..."}
    ]
  }
}
```

`criteria` names every criterion number (1-6, see above) the record fails; leave it out or empty
when `verdict` is `"correct"`. `fields` carries the right value only for fields the record actually
got wrong (an auditor who does not state a right value leaves the field out; `score_gold.py` then
stores `{"not": "<the wrong value>"}` instead of a positive claim). `missed` lists a duty or power
the law creates that has no record at all.

### Fiscal (per bill, keyed by matter_id)

```json
{
  "<matter_id>": {
    "verdict": "correct" | "wrong",
    "errors": [
      {"field": "total_capital", "tracker_value": null, "right_value": 1800000,
       "evidence": "quote or citation from the statement"}
    ]
  }
}
```

One verdict per bill (the tracker keeps one figure per category), with one `errors` entry per
wrong field. `right_value` is required whenever it is knowable from the statement.

## Rulings of Dec 3 2026 (Tal)
- **Street naming laws carry no record [X-08].** A designation clause ("the following street name is hereby designated") requires nothing of an agency, so no implied DOT signage record and no record on the official-map clause. The 24 records on the 33 street naming laws were removed; the gold entries marking them wrong stand.
- **Board procedure and membership clauses are not recorded.** "Vacancies shall be filled in the same manner", "shall serve without compensation", members electing or selecting their own chair, the appointed seats on a board's membership list, and how often a board decides to meet are not duties or powers for the trackers [X-10]. Tenure clauses (who may or may not be removed) are procedure too, while a vacancy that must be filled by a stated deadline ("within 30 days") is a duty (Tal, Dec 12 2026). A board's substantive duties (report, hold a public meeting, advise, invite testimony) and the appointing duty of the mayor or speaker are recorded [X-05]. Exception since Dec 11 2026: a clause that makes a named official a member is that official's duty [X-01].
- **Office of Civil Justice and its coordinator are filed under the Mayor's Office**, unit "Office of Civil Justice": the law has the mayor establish the office.
- **A contract-clause duty whose actor is only "the city contracting agency" is recorded as Citywide (all agencies)** (Local Law 54 of 2024). [X-09]
- **Fiscal: a pre-introduction draft (a bill with only a T-number) is left out** until it is introduced.

## Rulings of Dec 11 2026 (Tal)
- **Ex officio members are recorded [X-01].** "The commissioner of parks and recreation ... shall be members of the advisory board" or "the chair of the commission on human rights, who shall serve as an ex officio member" is a duty of each named official, one record per official, including an official the law names as chair ("the commissioner, or the commissioner's designee, shall serve as chair"). Members choosing their own chair stays a procedure clause with no record.
- **Study and report contents are one record [X-02].** "The study shall examine: (a) ... (b) ..." is the study's record, not one per topic; a listed item with its own modal and its own action stays a record.
- **Pay entitlements are not records [X-03].** "Shall receive" or "shall be entitled to" compensation, where the subject is the person paid, records nothing.
- **Ethics rules on individual employees are not records of the body [X-04].** "No employee shall have any interest in ..." restricts a person, not an agency.
- **Reprinted text is kept and flagged existing_code [X-07]**, which the State tracker deliberately does not do: score the two trackers separately on this point.
- **Revenue or cost partly in the Financial Plan counts only the remainder.** When a statement says part of a figure was already in the Preliminary, Executive or Adopted Plan, the record stores the rest (Int 1002-2026: $45 million expected, $25 million already in the Fiscal 2026 Preliminary Plan, stored $20 million). Same rule as costs_already_in_financial_plan, applied to the part.
- **A cost the City would incur only if it chooses to is not the bill's cost.** Wording such as "in the event that the City elects to provide funding" or "subject to appropriation" marks a discretionary cost: leave it out, and keep only what the bill requires (Int 1447-2017 removed; Int 0553-2026 and Int 0673-2022 already kept only their required staff and portal costs).
- **A dollar range in the statement is stored at its midpoint** (Int 0847-2015: $1 million to $3 million stored as $2 million), wherever the range appears.

## Rulings of Dec 22 2026 (Tal): State tracker rulings decided for the Council
- **A reprint whose only new matter is a renamed term, gender-neutral or conforming wording, a clarifying word, a successor-office rename or a renumbered citation is flagged existing_code [X-12]** and is not counted for the amending law. The Council tracker keeps the record [X-07], where the State tracker drops it. A change of holder, or a swap that changes the duty's object or trigger, is new matter.
- **"May but shall not be required to" is a power, a prohibition on an agency is a duty, and training a law has an academy deliver is the academy's duty [X-13].** The State rulings on time limits inside a new tax power do not apply: Council local laws grant no such power.
- **An ongoing "provide and maintain" duty that starts when the law takes effect keeps the effective date as its deadline [X-14]**, under the Sep 29 2026 convention in criterion 5. The State tracker gives these no deadline: score the two trackers separately on this point.
- **A meeting minimum the law sets ("shall meet at least quarterly") is a duty with that recurrence [X-15]**, and X-10 covers only how often a board chooses to meet. Officials named in a board's composition list stay seat records under X-01 (the Dec 11 2026 ruling), which the State tracker does not record: score the two trackers separately on this point.
- **An approval clause ("shall be approved by", "subject to the approval of") is the approver's duty only when approving is that body's sole action on the item [X-16]**. When it gates another stored record it is a condition of that record. "Such rules may establish ..." is a separate power only when the clause lets the agency go beyond what the law itself sets, and is otherwise content of the rule (X-02). A private party's own determination is not a record (criterion 2). Nine stored duties quote an approval clause: check them at the next audit round.
- **A limit on how a power may be used is a condition of that power, not its own duty** (a size, time or amount cap inside a "may" clause: "the dimension of any such sticker shall not exceed ...", Local Law 119 of 2026). This follows the X-13, X-14 and X-16 rulings on limits and approvals that gate another record. A free-standing prohibition on an agency ("no agency may purchase ...") stays a duty. Applied Dec 22 2026 on Tal's "resolve as recommended"; a blind second reader agreed and flagged it as a judgment call, so Tal can reverse it here.

## State tracker ruling of Dec 23 2026 (Tal), carried over by the cross-tracker ledger
- **A required term of a contract, lease or agreement is a condition of that contract, not a record, when the clause names no government party [X-17]** ("such lease shall include an indemnity provision"). It stays a record when the clause names the government party that must write the term in ("the commissioner shall include in each contract ..."). Stored Council records that quote a contract term have not been checked against this ruling: check them at the next audit round.

## Tiebreak and sweep of Dec 22 2026 (two blind readers; Tal: "approved to proceed on all your recommendations")

- **[X-12] What counts as a swapped term.** A reprinted sentence is existing code when the law changes only its styling: punctuation, capitalization, a date or number respelled with the same value ("July first, two thousand fifteen" to "July 1, 2015"), a renamed office, or gender-neutral wording. A new number, amount, date, frequency, actor, scope word or condition is new matter, however few words it takes. All 186 unflagged records at 30% new matter or less were read blind: 173 were new matter, 6 were flagged existing code, and 7 uncertain ones were left as they were (`term_swap_judged.json`; sweep class `small_new_share`).
- **A stated recurring date before the law takes effect is skipped.** The deadline is the first stated date on or after the effective date (Local Law 12 of 2021: "January 1, 2021, and again on April 1, 2021", effective January 17, is dated April 1).
- **A proviso that limits a penalty or power is a condition, not a duty,** even when it says "as specified by rule" and the rulemaking duty is already its own record (Local Law 30 of 2014, the taxi points proviso). This applies the Dec 22 limit ruling above and reverses the Sep 28 tiebreak on that record.
- **[X-12] A swap that changes what the agency must do is new matter (Tal, Dec 22 2026).** Local Law 29 of 2026 changes "provide opioid antagonists" to "provide access to opioid antagonists": the record stays a new duty dated to the effective date, as the Nov 2 tiebreak read it.
- **Two override adds of one law and agency that open with the same words are separate records when the rest of the sentence differs** (Dec 22 2026, two blind readers on seven groups, 16 sentences, all separate: each sat in its own section or subdivision with its own deliverable). [X-02] still merges topics listed inside one report.
- **Fiscal agency with no breakdown table (Tal, Dec 22 2026):** the agency that grants a tax break or waives a fee the statement prices is assigned; an agency that only carries out the bill with existing resources is not.

## Class sweep of Dec 22 2026 (570 never-judged records, one blind reader each, every proposed change read blind a second time)

- **A standing duty or prohibition with no stated deadline carries no deadline (Tal, Dec 22 2026).** "The department shall maintain", "no agency shall": deadline_kind none. The effective date is used only when the sentence makes the agency do a specific thing on or by the date the law takes effect. [X-14] still gives the effective date to a duty to start providing or maintaining something when the law takes effect. The line between the two is a judgment call and the stored data is mixed (352 ongoing duties carry the effective date, 2,139 carry none), so a reader flags only a clear case.
- **A reprinted record (existing_code true) carries no deadline_date, even when the reprinted sentence states one (Tal, Dec 22 2026).**
- **A one-time date that had already passed when the law was enacted is left blank (Tal, Dec 22 2026):** budget and extender laws state dates a few days before enactment, and a date before enactment would show as past due from the first day.
- **[X-12] "extension" changed to "amendment" in a trigger is new matter** (two readers, Local Law 85 of 2024), and a changed report date makes the sentence new matter.


## Rulings of Dec 25 2026 (Tal), applied to both trackers
- **An application, claim, request or petition that must be made on a form the body prescribes or furnishes is the applicant's act, not a record [X-20]** ("an application for a license shall be made in such form as the commissioner shall prescribe"). It stays a record when the applicant is a public body, or when the sentence also puts an act on the body (prescribe the form by rule, post it, review and approve the filing). Since Dec 31 2026 (Tal) this covers every paper a private party files, gives, posts or keeps: a report, registration, notice, log, statement or certificate. "In a form the department may specify by rule" and "containing such information as the agency shall prescribe" are still the filer's act. A sentence about the form itself, a paper the body issues, and a paper a City agency or official files stay records.
- **A law that only adds an exception to an existing duty or ban gets a power record when the exception frees a public body to act where it could not before [X-21]** ("except when authorized by the department by issuance of a special effects permit"). An exception for private parties, one that only excuses a duty, and a cross-reference carry no record. A proviso that says a body shall or shall not act is a duty.

## Ruling of Dec 29 2026 (Tal), applied to both trackers
- **A limit on what a body may reveal when it reports, posts, releases or furnishes something is never a record of its own [X-22]** ("No report required by this section shall contain personally identifiable information", "the number shall be replaced with a symbol", "shall redact all personally identifying information prior to posting such reports", "shall not post the names of donors"). It is part of the duty it limits, so it counts only inside a quote that also orders something ("shall publish the data ... only in a manner that does not reveal"). An order to keep something confidential that limits no report (a complainant's identity, a confidentiality protocol) stays a duty.


## Rulings of Dec 25 2026 (Tal) on the eight duty leads, Council tracker
- **One sentence stored twice for one agency from one place in the law is one record.** The copy whose fields are right stays. The same duty stated in two sections, or once for each of two programs, is two records.
- **A document the law orders submitted as a report is typed report,** including a plan the law itself calls a report or orders reported.
- **A presentation or testimony with no written report ordered is typed other,** and carries no DORIS match.
- **A sentence that adds contents to a report that existed before the law stays typed report and carries `amends_existing_report: true`,** so report counts can leave it out.
- **The contents list of a report the same law creates belongs to that report's record** and is not a record of its own.
- **A provision that names several agencies keeps one record per agency.** The validator prints the count of distinct sentences next to the record count.
- **A recurring duty's date is its first due date.** It is never shown as passed or overdue unless DORIS says so.
- **A law that takes effect only if voters approve it stays in the tracker, labelled as such,** and its duties are left out of standing counts (Int 0908-2024).
- **A sentence the law prints in two sections is two duties,** one per section, and the build does not merge records whose citations name different sections (Local Law 5 of 2017: the CPR report in § 14-165(c) and the AED report in (d) share a lead-in).
- **A deadline kind is one of six:** none, fixed_date, on_effective_date, days_after_effective, days_after_enactment, days_after_other. A cycle ("on an annual basis") belongs in recurrence, and an undated record with any other kind is stored as none.
- **A record a blind reader left as stored leaves the lead screens** (`quality/leads_judged.json`), keyed by its sentence and stored type, so each screen counts unread records only and a changed record is screened again.
- **Charter amendments adopted by voters are out of scope** (Tal, Dec 26 2026). The yearly filing that gives them a local law number (211 of 2018, 215 of 2019, 121 of 2022, 117 of 2024, 177 of 2025) is not a Council bill and carries no record.
- **Where a whole-sentence record and split records hold the same duties, the split records stay** and take the whole-sentence record's deadline (Tal, Dec 26 2026: the ballot design law, matter 5812787).

