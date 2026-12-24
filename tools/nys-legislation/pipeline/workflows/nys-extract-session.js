export const meta = {
  name: 'nys-extract-session',
  description: 'Answer one NYS session\'s signed-law packets on Max with Sonnet subagents (one per chunk)',
  phases: [{ title: 'Answer', detail: 'one Sonnet subagent per chunk of packets' }],
}
const RESULT = {
  type: 'object',
  properties: {
    answered: { type: 'integer' },
    skipped: { type: 'array', items: { type: 'object', properties: { name: { type: 'string' }, reason: { type: 'string' } }, required: ['name', 'reason'] } },
  },
  required: ['answered', 'skipped'],
}
const RULES = `You answer New York STATE law packets: extract the duties and powers each law gives State and local government.
For each packet path in the list file, read the packet fully and follow every RULE in it, especially:
- only State and local government duty-holders, never private parties; the actor is always the government body that holds the duty or power (never a passive sentence's subject); name a local government's specific locality when the law names one;
- in an amended section only NEW matter inside {{ }} creates a record; never extract from [bracketed] deleted text; text reprinted unchanged is never a record;
- extensions of an existing authority (new sunset date, amount, place, class, or a deletion that widens it) ARE records with extends_existing true;
- on_effective_date only for one-time setup duties with no stated deadline; triggered or precondition duties get none; a cutoff date is not a deadline;
- no records for early-rulemaking boilerplate, cap or residency exemptions, Local Finance Law useful-life entries, goals or findings, appropriation amounts, or conditions ("subject to", "unless") of another record;
- quotes copied character for character from the law as it reads after amendment (deleted text left out), 10-60 words; one record per distinct duty or power.
Write ONLY the JSON object the packet's ANSWER FORMAT footer asks for, to the EXACT path its ANSWER FORMAT footer names; when that path is relative (results/LAW.json) it means the results/ folder INSIDE THE SAME DIRECTORY AS THE PACKET FILE, never your working directory; a re-ask footer gives an absolute results_reask/ path. Check each file parses (python3 -m json.tool) and each quote appears in the packet text with [deleted] spans and {{ }} markers stripped. If a law is too long or unclear to do carefully, skip it. Do not edit any other file.
Return the count answered and each skipped packet with its reason.`
phase('Answer')
const ask = (chunk, i, again) => agent(`${RULES}${args.rules ? `\n\nThis run keeps the shared RULES and answer schema in one file. Read ${args.rules} fully FIRST; it applies to every packet in your list, and each packet then holds only its own law text and answer path.` : ''}\n\nYour list file: ${chunk}` + (again ? '\nAn earlier attempt at this list stopped partway. Skip every packet whose answer file already exists and parses, count it as answered, and answer the rest.' : ''),
  { label: `${args.session} chunk ${i}${again ? ' retry' : ''}`, phase: 'Answer', model: 'sonnet', schema: RESULT })
// a chunk that dies (the Mac slept, a dropped connection) gets one retry (Dec 24 2026: 6 of 22 chunks were lost and rerun by hand)
// args.dir + args.count name a wave's lists (000.lst, 001.lst ...) without spelling each path out
const chunks = args.chunks || Array.from({ length: args.count }, (_, i) => `${args.dir}/${String(i).padStart(3, '0')}.lst`)
const results = await pipeline(chunks, async (chunk, _o, i) => {
  const first = await ask(chunk, i, false).catch(() => null)
  return first || ask(chunk, i, true).catch(() => null)
})
const ok = results.filter(Boolean)
const answered = ok.reduce((s, r) => s + r.answered, 0)
const skipped = ok.flatMap(r => r.skipped)
log(`${args.session}: ${answered} answered, ${skipped.length} skipped, ${results.length - ok.length} chunks failed`)
return { session: args.session, answered, skipped, failed_chunks: results.map((r, i) => r ? null : chunks[i]).filter(Boolean) }