# Audit criteria and rules (verbatim)

Copied verbatim from the 20261019 audit brief and the nys-legislation-trackers skill. The nightly audit brief must reference this file by path and never paraphrase it; update it here, only when a decision changes.

## Method (blind, in this order, per law)
1. Read the marked text FIRST. List every duty and power the law gives a New York State or local government actor in NEW matter (inside {{ }} for amended sections; a wholly new section is all new matter). Record for each: actor, duty or power, quote (10-60 words), deadline if any, extends_existing if it widens an existing authority (new sunset date, amount, place, class, or a deletion that widens). Save this blind list before step 2.
2. Only then open the stored records for the law and compare.
3. Verdict per stored record: "correct", "wrong" (a real record with one or more wrong fields; list the fields and the correct values), or "not_real" (should not exist). Every "wrong" or "not_real" verdict cites one or more criteria numbers from section 4 and a one-line note that quotes the law.
4. Missed: every item on your blind list with no stored record (check dropped records too; if it was dropped, say which rule dropped it).
5. Effective date: compute from the act clause and the signing date and compare with the stored effective date.

## Criteria (number them exactly like this in the output)
1. Real record: a concrete duty or power on a State or local government actor, in new matter, not a goal, finding, appropriation amount, exemption, cap, residency rule, Local Finance Law useful-life entry, early-rulemaking boilerplate, a condition of another record, reprinted unchanged text [X-07], or a private party's obligation.
2. Quote: verbatim from the law as it reads after amendment (deleted text left out), 10-60 words, in new matter.
3. Actor and agency: the government body that holds the duty or power (never a passive sentence's subject such as "the application"); local governments resolve to the group (Counties, Cities, Towns, Villages, School districts, Fire districts, Special districts...) with the named locality in agency_unit; a locality's assessor, tax office or governing body is the locality, never DTF; NYC actors resolve through the Council crosswalk first; named public authorities and boards keep their own name.
4. Kind: duty (shall, must, is directed) vs power (may, is authorized, is empowered); "authorized and directed" is a duty.
5. Deadline: a one-time setup duty with no stated deadline keeps on_effective_date; a duty triggered by a request, event, precondition or "promptly" has none; a stated date is fixed_date; a period after the effective date is an offset; a cutoff or sunset date is not a deadline.
6. Recurrence and deliverable_type sensible for the text.
7. extends_existing: true when the record widens an existing authority (sunset, amount, place, class, deletion that widens), false when the provision is wholly new.
8. Effective date: act clause applied to the signing date; "same as chapter N of YYYY" resolves to that chapter's date; when the same act (or a later one) amends chapter N's own effective-date clause, the date follows the amended clause (Tal, Dec 6 2026: 2025-S8824 becomes 2026-06-17; 2025-S741's amended chapter date 2025-01-25 precedes its signing, so under the Dec 7 ruling below it takes 2025-02-14 with retroactive_to 2025-01-25). When the referenced chapter was already in force at signing, the law takes the signing date and the chapter's earlier date is recorded as retroactive_to (Tal, Dec 7 2026, replacing the rule that the earlier date stands). "Immediately; provided that section X shall take effect on the same date as chapter N" gives the act the signing date and section X the chapter's date.
9. Duplicate: two stored records for the same provision.

## Kind rulings (Tal, Nov 12 2026; apply under criterion 4)
- A law that raises a cap on what an official or body may do (nominations "[two] {{ten}} per elected official", a cost-recovery
  cap) widens a power: a power with extends_existing true. An issuance cutoff stated as a duty on the issuer stays a duty.
  A cap on bonds or notes ("shall not issue bonds in an aggregate principal amount exceeding ...") is the issuer's duty, raised or not.
- In a list whose lead mixes powers and duties, each item takes its own modal; an item with no modal of its own takes the modal
  of the clause that ends at the colon.


## Rulings (Tal, Nov 24 2026; apply under criteria 1 and 4)
- Appointment clauses are duties. A clause in new matter in which a government actor appoints, designates or names members,
  officers or representatives ("the governor shall appoint", "three members appointed by the temporary president of the
  senate", "one member upon the recommendation of the speaker") is a duty of each appointing actor, one record per appointing
  actor. A membership sentence that names who appoints counts; the qualifications of appointees do not [X-05].

## Rulings (Tal, Dec 1 2026; apply under criteria 1, 4 and 7)
1. Ex officio members: "the commissioner of health, or a designee, shall serve as a member" is a duty of that official [X-01].
2. A duty moved to another body in amended text ("[the council] {{the commissioner}} shall issue ...") is a record for the new holder.
3. A fund created "in the joint custody of" officials is not a record by itself; its payout rules ("paid on the audit and warrant
   of the comptroller") stay records.
4. extends_existing: a new action added to an existing list of duties is a new duty (false); a new class, place or amount added to
   an existing action is true, as with sunset extensions.
5. Study and report contents ("the study shall examine: (a) ... (b) ...") are one record for the study, not one per topic [X-02].
   Widened by Tal, Dec 14 2026: the contents of a program, regulation, rule, notice, plan, standard or form ("such regulations
   shall include: ...") are likewise one record for that program, regulation or notice, not one per item.
6. "Shall receive" / "shall be entitled to" pay sentences whose subject is the person paid are entitlements, not records, even
   when the quote starts at the modal [X-03].
7. Ethics rules on individual employees ("no authority employee shall have any interest ...") are not records of the body [X-04].
8. "May appoint" is a power; only "shall appoint", "appointed by" and "shall have appointments" clauses are appointment duties.

## Ruling (Tal, Dec 12 2026; apply under criterion 1)
- Savings clauses that protect existing employees, such as "the use of an artificial intelligence system shall not alter the rights or
  benefits ... of existing employees", "shall not affect the existing rights of employees pursuant to an existing collective bargaining
  agreement" or "shall be preserved and protected", are not records: they keep rights in place and direct no government body to act.

## Ruling (Tal, Dec 13 2026; apply under criterion 1) [X-10]
- Board procedure is not a record: vacancy clauses ("filled in the same manner as the original appointment"), tenure clauses ("no
  member shall be removed..."), members electing or selecting their own chair, members' pay, and how often a board chooses to meet. A
  vacancy that must be filled by a stated deadline ("within thirty days") stays a duty. A board's substantive duties (reports, hearings,
  advice) and an official the law names as chair stay records.

## Ruling (Tal, Dec 14 2026; apply under criterion 1) [X-12]
- A reprinted duty whose only new matter is a renamed term, gender-neutral wording ("his" to "his or her"), a conforming term
  ("handicapped" to "persons with disabilities") or a renumbered citation is not a record. A change of holder ("[the council]
  {{the commissioner}}") stays a record for the new holder (Dec 1 ruling 2).

## Pilot rules (orchestrator decisions, Oct 7 2026; reversible, each a field or filter)
- Local governments: `agency` = the group (Counties, Cities, Towns, Villages, School districts, Fire districts, Special
  districts...), `agency_unit` = the named locality, normalised. A locality's assessor, tax office or governing body is the
  locality, never DTF. NYC actors resolve through the Council crosswalk (jurisdiction nyc) BEFORE the State crosswalk.
- Deadlines: Tal's Council rule (option a): a setup duty with no stated deadline keeps on_effective_date; a duty triggered by
  a request, event, precondition or "promptly" gets none [X-06].
- Extensions of an existing authority (new sunset date, amount, place, class) ARE records, flagged extends_existing.
- No records: early-rulemaking boilerplate in act clauses, cap/residency exemptions that bind no government actor, Local
  Finance Law useful-life entries, goals/findings, appropriation amounts.
- Text: 2017+ new matter from HTML <b><u>, deletions [<b><s>]; 2009-2015 plain text new matter is UPPERCASE (digits after a
  deletion and single tokens between braced runs braced by rule; status words and citations not); line-break hyphens rejoined.
- Effective dates: act-clause parser plus "same as chapter N of YYYY" resolved through the API (data/chapter_index.json).
- Decided Oct 16 2026 (quality/open_items_decisions_20261016.json): "shall be reviewed as if it had been received on or before the taxable
  status date" is a consequence of the accept-late-application power, not a record (rule reviewed_as_if_condition); legislative bill
  drafting commission notices and the act's own effective/sunset clause are boilerplate (rules act_clause_boilerplate, act_clause),
  while an EARLIER chapter's sunset sentence quoted inside an amendment IS an extension record; omnibus Parts take their own
  "This act shall take effect" clause (Part-scoped section_dates); "... and shall be deemed repealed therewith" is expires_rule
  with_referenced_section; "the state" resolves to the State agencies group with unit State of New York [X-09]; code ABC displays as
  State Liquor Authority (Division of Alcoholic Beverage Control); relocated quotes are trimmed to 60 words around the new matter;
  every model record the ingest excludes is logged in data/dropped (rules excluded_*), so no id is ever silent.
- Decided Oct 19 2026: a sunset extension of an earlier chapter whose amended sentence names no holder IS a record; the holder
  comes from the act's title or act clause ("relating to authorizing the town of Islip to impose a hotel tax" -> the town of
  Islip), kind power, extends_existing true, record_source sunset_extension_from_title; when the title names no government
  body the law goes to re-ask (check sunset_extension_unnamed_holder). 734 packet laws carry such sentences.
- Decided Nov 5 2026 (Tal): a multi-state compact body in which New York participates (Interstate Commission for Juveniles, river basin commissions, the Waterfront Commission) counts as a government actor; its records carry agency_org_type 'multi-state compact body' and multi_state true.

## Rulings (Tal, Dec 17 2026; recommendations approved; apply under criteria 1, 3, 4, 5 and 9)
- Is a designation or approval with no modal ("X is hereby designated the agency to administer", "is approved") a record?: No unless the sentence also gives the body an action to take; criterion 1 needs a concrete duty or power, and Dec 1 ruling 1 keeps only ex officio "shall serve" clauses
- Is a composition sentence ("The members appointed shall include") a record?: Keep per named appointer, drop when no appointer is named; the Nov 24 ruling says a membership sentence that names who appoints counts, so a blanket drop contradicts it
- Is a moratorium extension on issuing a duty or a power?: Duty: a moratorium is a duty not to issue; consistent with the Nov 12 note that an issuance cutoff stated on the issuer stays a duty
- Is an "An employer may not:" list a government record when the employer may be private?: Record only when the employer is a named government body (duty of that body); private employer prohibitions are not records (criterion 1)
- Is a public-group self-insurer a government actor or a private actor?: Government actor when the group is made of public entities (compare Nov 5 compact-body ruling); drop only private pools (B171)
- Is a program run by Cornell CALS a State agency record for DAM?: Actor is the body the quote names; a statutory college of Cornell is not DAM, so resolve to the named body and keep DAM only where DAM is the actor (criterion 3)
- Is the unchanged prior holder kept when new text only adds a co-holder?: No: record only the new co-holder (extends_existing true); the unchanged old holder with no new matter is reprinted text under Dec 14 X-12; designation_no_actor must not drop items whose lead-in is reprinted
- Is a fixed_date that already passed before signing, a start date or a yearless date a deadline?: No: a date before signing or a start date is not a deadline (criterion 5: cutoff or start is not a deadline) so set none and keep the text; fill a yearless date only when the year follows from the signing date
- When windows and the whole-law answer disagree, which wins?: Merge: keep the whole answer and add only window records whose located span the whole answer lacks and that pass every gate; this matches the Nov 12 span-merge decision (add only truly new spans)
- Is "shall be assigned to the appropriate bargaining unit" a record?: Record only when a named body does the assigning; a passive clause with no actor is not (criterion 3)
- Is a "shall provide and maintain" setup duty one-time or ongoing?: Ongoing with deadline none, matching APPLY_ONGOING_LEAD (line 2546): a continuing function is never on_effective_date

## Rulings (Tal, Dec 19 2026; apply under criteria 1 and 4) [X-13]
- "The office of general services shall not transfer or convey the land unless an application is made within one year" is a duty of the
  conveying agency: a prohibition on a government actor. What the recipient may or must submit to complete the sale ("the county may
  submit a survey") stays a condition of the sale, not a record.
- "All new officers shall receive such training ... at the state police academy or at municipal police academies" is a duty of the academy
  that delivers the training.
- "An authorized entity may but shall not be required to use the following types of contracts" is a power: the entity chooses.
- A time limit set inside a new local tax power ("for a period to expire on December 31, 2012") is a condition of that power, not a
  record. Moving the expiry date of an existing tax stays a record, as an extension (criterion 7).

## Rulings (Tal, Dec 20 2026; apply under criteria 1 and 5) [X-14]
- "No assessment of additional tax shall be made after the expiration of more than three years from the date of the filing of a return",
  inside a section that grants a local tax power, is a condition of that power, not a record and not a miss.
- "The commissioner of transportation shall provide for the installation and maintenance of adequate signing" is a continuing duty:
  recurrence ongoing, deadline none, never on_effective_date (follows the Dec 17 "provide and maintain" ruling).

## Rulings (Tal, Dec 21 2026; apply under criteria 1 and 6) [X-15]
- A meeting minimum the law sets ("shall meet not less than three times per year", "at least one meeting annually shall be held jointly
  with ...") is a duty with that recurrence; X-10 covers only how often a board chooses to meet.
- Officials named in a composition list ("the council shall include the commissioner; ...", "the board shall be composed of ten members as
  follows: a. the commissioner ...") are not separate ex officio duties; X-01 covers "shall serve as a member" clauses only. Appointers named
  in the list stay records (Dec 17).
- "Such local laws may provide for the filing of returns ..." and "may provide that any tax imposed shall be paid by the person liable" are
  separate powers of the locality, not contents of the local tax law.

## Rulings (Tal, Dec 22 2026; apply under criteria 1, 4 and 7) [X-16]
- An approval clause ("shall be approved by", "subject to the approval of") is the approver's duty when approving is that body's only
  action on the item; when it only gates another stored record, it is a condition of that record and not its own record.
- X-12 scope: a reprinted duty whose only new matter is a clarifying word ("one {{additional}}") or a successor-office rename is not a
  record; a swap that changes the object or the trigger of the duty is a record.
- "Such regulations may establish ..." is a separate power only when the clause lets the agency go beyond what the statute itself sets;
  otherwise it is content of the regulation the law directs (X-02).
- Content added to an existing report or study is extends_existing true.
- A private party's own determination (an insurer determining its costs) is not a record, even inside a government program.

## Rulings (Tal, Dec 23 2026; apply under criteria 1 and 4) [X-17]
- A required term of a contract, lease or agreement ("such lease shall include an indemnity provision", "the contract shall provide for
  completion within two years") is a condition of the contract and not a record when the contract is the subject and no government party is named.
- It stays a record when the clause names the government party that must write the term in ("each contract made by any public authority shall
  contain ...", "every contract entered into by the board shall contain ...", "the commissioner shall include in each contract ...").

## Rulings (transferred from the Council tracker, Dec 24 2026; apply under criteria 1, 3 and 5)
- A clause that names a road, bridge or place ("shall be designated and known as the ... Memorial Highway") carries no record; the duty to
  put up the signs is its own record [X-08].
- A date before the signing date is never a deadline, a retroactive effective date included: keep the kind and leave the date blank.
- "A police officer" or "a peace officer" with no locality in the text covers State officers as well: the holder is Unspecified.

## Rulings (Tal, Dec 24 2026; X-18 and X-19)
- What a court order, judgment or decision must contain is part of the duty to make the order: one record for the court, never one per listed content. When
  the duty to make the order is not in the law's new text, the contents clause is one record of its own [X-18].
- A sentence that only sets how an amount of State aid, tax or credit is figured is not a record. It is a duty of the body the sentence itself names as
  computing, certifying or paying it [X-19].

## Rulings (Tal, Dec 25 2026; X-20 and X-21)
- An application, claim, request or petition that must be made on a form a body prescribes or furnishes is the applicant's act: no record for the body
  ("such exemption shall be granted only upon application by the owner on a form prescribed by the commissioner"). It stays a record when the applicant
  is itself a public body, or when the sentence orders the body to prescribe the form ("application forms shall be in a form prescribed by the board") [X-20].
- A law that only adds an exception to an existing duty or ban gets a record when the exception frees a public body to act where it could not before: a power
  of that body, extends_existing true, quoting the exception ("no such location change may occur ... unless there is any ... {{disruption}}"). An exception for private
  parties, one that only excuses a duty, and a cross-reference ("except as provided in subdivision three") carry no record [X-21].

## Rulings (Tal, Dec 26 2026)
- An ongoing duty with no stated date has deadline none ("shall establish and maintain a registry", "shall provide information"), never the law's effective
  date. The effective date stays when the sentence itself names it ("commencing on the effective date of this section") and for a one-time setup duty [X-14].
- "Shall be granted leave from work with pay" for State employees is a duty of the State as the employer that must grant the leave, not an entitlement
  that carries no record (2025-A10351, 2021-A1414).

## Rulings (Tal, Dec 27 2026)
- "The authorization shall be effective only upon the condition that the town dedicate" land or money is a duty of the town, the same as "the town shall
  dedicate". When a later section orders the same lands dedicated, that section's duty is the record and the condition adds none.
- A death benefit or pension that "shall be escalated by adding an additional percentage", with no payer named, carries no record [X-19]. A sentence that
  names the body that pays it ("shall be paid by the county, city, town or village") is that body's duty.

## Ruling (Tal, Dec 29 2026; X-22)
- A limit on what a body may reveal when it reports, posts, releases or furnishes something ("such report shall not include personal identifying
  information of any borrower", "shall ensure that any release to the public ... does not include personally identifying information", "prior to
  furnishing any return, the commissioner shall redact") is never a record of its own. It is part of the duty to
  report, so it counts only inside a sentence that also orders something. An order to keep something confidential that limits no report (contact tracing
  data, a complainant's identity) stays a duty, and so does an order to use cameras or systems that hide identities [X-22].
  Tal confirmed on Dec 29 2026 that these orders stay duties of their own in both trackers.

## Rulings (Tal, Dec 31 2026; X-23, X-24 and X-25)
- X-20 covers every paper a private party files, gives or keeps, not applications alone: a registration, report, notice, return, statement or certificate
  "in such form as the superintendent prescribes" is that party's act and no record for the superintendent. It stays a record when the filer is a public body
  or official, when the sentence orders the body to do more (prescribe, make available, review, consult), when its subject is the form itself, and when the
  body issues the paper [X-20] (the code and fix files call this widening X-23).
- "Jane Doe shall not be granted a refund of any employee contribution", in a law for one member, orders nothing of the retirement system: no record.
  "Shall be granted a refund" stays a duty of the system that pays it (X-24 in the code; State only, so no ledger row).
- A law that only widens which members may buy pension service credit gives them a right, not a body a power: no record. What it orders of the comptroller
  or a retirement system stays one (X-25 in the fix files; State only, so no ledger row).
- A law that only adds a service to what Medicaid covers (Social Services Law 365-a, "medical assistance shall include", or a bare line of the coverage list)
  gives the patient a right and orders no body to act: no record (B322; X-26 in the fix files; State only, so no ledger row). A process, a grant program, a
  notice, a prior approval rule or a contract in the same section stays a record. A limit on coverage ("limited to twenty visits per year") waits for Tal and stays.
- The New York Business Development Corporation is a private corporation and holds no record. Banking Law 210 to 218: banks and insurers are its members, members
  and stockholders elect the directors, and the business corporation law governs it. State officials name 7 of its up to 30 directors. A sentence it shares with the
  Department of Financial Services or Empire State Development stays a record for them.
