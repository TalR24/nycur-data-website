// Run: node pipeline/duty_calls/test_game_logic.js (after build_game.py)
// This file is an ES module, so game_logic.js is loaded through its module.exports by hand.
import assert from 'assert';
import crypto from 'crypto';
import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const shim = { exports: {} };
new Function('module', fs.readFileSync(path.join(__dirname, 'game_logic.js'), 'utf8'))(shim);
const G = shim.exports;

const html = fs.readFileSync(path.join(__dirname, '../../games/duty-calls/index.html'), 'utf8');
const DATA = JSON.parse(html.split('<script type="application/json" id="data">')[1].split('</script>')[0]);
assert.strictEqual(DATA.length, 6);

// Per-agency totals against a direct count from the source file
const SOURCE = process.env.DUTY_CALLS_DATA || path.join(__dirname, '../../tools/legislation/implementation/data/obligations.json');
const rows = JSON.parse(fs.readFileSync(SOURCE, 'utf8')).obligations;
for (const agency of DATA) {
  const mine = rows.filter(r => r.kind === 'duty' && r.agency === agency.code &&
    +r.enactment_date.slice(0, 4) >= 2014 && +r.enactment_date.slice(0, 4) <= 2026);
  const standing = mine.filter(r => r.recurrence !== 'one-time').length;
  const ends = new Set(mine.filter(r => {
    const e = +String(r.law_sunset_date || '').slice(0, 4);
    return e >= +r.enactment_date.slice(0, 4) && e <= 2026;
  }).map(r => r.matter_id));
  const sum = f => agency.cards.reduce((t, c) => t + f(c), 0);
  assert.strictEqual(agency.duties, mine.length);
  assert.strictEqual(sum(c => c.s), standing);
  assert.strictEqual(sum(c => c.o), mine.length - standing);
  assert.strictEqual(agency.laws, new Set(mine.map(r => r.matter_id)).size);
  assert.strictEqual(agency.cards.length, agency.laws);
  assert.strictEqual(sum(c => (c.sunset_year ? 1 : 0)), ends.size);
  console.log(`ok totals ${agency.code.padEnd(5)} laws=${agency.laws} duties=${mine.length} standing=${standing} one-time=${mine.length - standing} sunsetLaws=${ends.size}`);
}

const strategies = {
  'staff all that fits': (a, s) => G.staffEverythingThatFits(a, s),
  'defer everything': (a, s) => a.cards.filter(c => c.year === s.year).reduce((n, c) => G.defer(a, n, c.id), s),
  // Stop every carried card in even years, then staff whatever fits (re-staffs stopped ones)
  'staff then stop': (a, s, see) => {
    let n = see(G.staffEverythingThatFits(a, s));
    if (s.year % 2 === 0) {
      a.cards.forEach(c => { n = G.stop(a, n, c.id); });
      n = see(G.staffEverythingThatFits(a, n));
      a.cards.filter(c => c.year < s.year).slice(0, 2).forEach(c => { n = G.stop(a, n, c.id); });
    }
    return n;
  },
  'sunset laws first': (a, s) => G.staffEverythingThatFits(a, a.cards
    .filter(c => c.sunset_year && c.year <= s.year).reduce((n, c) => G.staff(a, n, c.id), s)),
};

function freeze(o) { if (o && typeof o === 'object' && !Object.isFrozen(o)) { Object.values(o).forEach(freeze); Object.freeze(o); } return o; }
const sum = (list, f) => list.reduce((t, c) => t + f(c), 0);

let sunsetReturns = 0;
for (const base of DATA) {
  for (const level of ['easy', 'normal', 'hard']) {
    const agency = freeze({ ...base, capacity: base.capacities[level] });
    for (const [label, play] of Object.entries(strategies)) {
      let state = freeze(G.newGame());
      // Independent record of the game, built only from statuses and the card data
      const ever = new Set(), done = new Set(), bonused = new Set(), history = [];
      let held = new Set(), ranOut = null, peak = 0, years = 0, score = 0, pileNow = [];
      while (!state.over) {
        const year = state.year;
        // Sunsets: held laws return at the start of their sunset year
        for (const c of agency.cards) {
          if (held.has(c.id) && c.sunset_year && c.sunset_year <= year) {
            held.delete(c.id);
            done.add(c.id);
            sunsetReturns++;
            assert.strictEqual(G.statusOf(state, c.id), 'done', `${agency.code} ${c.num} should be done in ${year}`);
            assert.strictEqual(G.fits(agency, state, c.id), false);
          }
        }
        const before = new Set(held);
        if (year > 2014) {
          const carried = sum(agency.cards.filter(c => before.has(c.id)), c => c.s);
          assert.strictEqual(G.carriedStanding(agency, state), carried);
          assert.strictEqual(G.load(agency, state), carried, 'sunset staff must be returned');
        }
        const see = s => { if (ranOut === null && G.load(agency, s) === agency.capacity) ranOut = year; return s; };
        state = freeze(see(play(agency, state, see)));
        const used = G.load(agency, state);
        assert.ok(used <= agency.capacity, `${agency.code} ${level} ${label} ${year}: ${used} > ${agency.capacity}`);
        peak = Math.max(peak, used);
        held = new Set(agency.cards.filter(c => G.statusOf(state, c.id) === 'staffed').map(c => c.id));
        const own = sum(agency.cards.filter(c => held.has(c.id)), c => c.s + (before.has(c.id) ? 0 : c.o));
        assert.strictEqual(used, own);
        agency.cards.forEach(c => assert.ok(c.year <= year || G.statusOf(state, c.id) === 'new', 'future card touched'));
        held.forEach(id => ever.add(id));
        const reports = agency.cards.filter(c => held.has(c.id) && c.reportLaws && !bonused.has(c.id));
        reports.forEach(c => bonused.add(c.id));
        const over = c => !!c.sunset_year && year > c.year && year >= c.sunset_year;
        agency.cards.filter(c => over(c) && !held.has(c.id)).forEach(c =>
          assert.ok(!['deferred', 'stopped'].includes(G.statusOf(state, c.id)), `${c.num} still on the pile in ${year}`));
        pileNow = agency.cards.filter(c => c.year <= year && !held.has(c.id) && !done.has(c.id) && !over(c));
        const unmet = sum(pileNow, c => c.s + (ever.has(c.id) ? 0 : c.o));
        score += 10 * own + 5 * reports.length - 2 * unmet;
        history.push(pileNow.length);
        state = freeze(G.nextYear(agency, state));
        years++;
      }
      assert.strictEqual(years, 13);
      const kept = agency.cards.filter(c => held.has(c.id));
      const expected = {
        carriedOut: sum(kept, c => c.s) + sum(agency.cards.filter(c => done.has(c.id)), c => c.s) + sum(agency.cards.filter(c => ever.has(c.id)), c => c.o),
        duties: agency.duties,
        standingStaffed: sum(kept, c => c.s),
        standing: sum(agency.cards, c => c.s),
        reportLawsUnstaffed: sum(agency.cards.filter(c => !held.has(c.id) && !done.has(c.id)), c => c.reportLaws),
        ranOutYear: ranOut === null ? 'Never' : ranOut,
        pileLaws: pileNow.length,
        pileByYear: history,
        peakPile: Math.max(...history),
        score,
      };
      const got = G.results(agency, state);
      assert.deepStrictEqual(got, expected, `${agency.code} ${level} ${label}`);
      console.log(`ok ${agency.code.padEnd(5)} ${level.padEnd(6)} ${label.padEnd(19)} C=${String(agency.capacity).padEnd(3)} peak=${peak} done=${got.carriedOut}/${got.duties} (${Math.round(100 * got.carriedOut / got.duties)}%) pile=${got.pileLaws} ranOut=${got.ranOutYear} score=${got.score}`);
    }
  }
}
assert.ok(sunsetReturns > 0);
console.log(`ok sunset returns checked: ${sunsetReturns}`);

// Sunset rules
const t = { capacity: 6, cards: [{ id: 'z', year: 2014, s: 2, o: 1, reportLaws: 1, sunset_year: 2016 }] };
let z = G.staff(t, G.newGame(), 'z');
z = G.nextYear(t, z);
assert.strictEqual(G.load(t, z), 2);
z = G.nextYear(t, z);
assert.deepStrictEqual([G.statusOf(z, 'z'), G.load(t, z), z.released], ['done', 0, ['z']]);
assert.strictEqual(G.results(t, z).carriedOut, 3);
assert.strictEqual(G.results(t, z).reportLawsUnstaffed, 0);
let missed = G.nextYear(t, G.nextYear(t, G.newGame()));
assert.strictEqual(G.fits(t, missed, 'z'), false, 'an ended law cannot be staffed from the pile');
assert.deepStrictEqual([G.pile(t, missed).length, G.statusOf(missed, 'z')], [0, 'expired']);
// On the pile in 2014 and 2015 only: 3 duties at -2 each, twice
assert.strictEqual(missed.score, -12);
assert.strictEqual(G.nextYear(t, missed).score, -12);
assert.strictEqual(G.results(t, missed).carriedOut, 0);
console.log('ok sunset rules');

// Undo and restore rules
const a = { capacity: 5, cards: [{ id: 'x', year: 2014, s: 2, o: 3, reportLaws: 1 }, { id: 'y', year: 2014, s: 1, o: 0, reportLaws: 0 }] };
let s = G.staff(a, G.newGame(), 'x');
assert.strictEqual(G.load(a, s), 5);
assert.strictEqual(G.pendingScore(a, s), 55);
assert.strictEqual(G.fits(a, s, 'y'), false);
assert.strictEqual(G.staff(a, s, 'y'), s);
assert.strictEqual(G.load(a, G.defer(a, s, 'x')), 0);
assert.strictEqual(G.results(a, G.stop(a, s, 'x')).carriedOut, 0);
s = G.nextYear(a, s);
assert.strictEqual(s.score, 53);
assert.strictEqual(G.load(a, s), 2);
const stopped = G.stop(a, s, 'x');
assert.strictEqual(G.load(a, stopped), 0);
assert.strictEqual(G.pileDuties(a, stopped), 3);
assert.strictEqual(G.results(a, stopped).carriedOut, 3);
assert.strictEqual(G.load(a, G.staff(a, stopped, 'x')), 2);
assert.strictEqual(G.cost(a.cards[0], G.nextYear(a, stopped)), 5);
console.log('ok undo, stop and restore rules');

// Year the staff ran out: the first moment free staff reached 0
const r = { capacity: 4, cards: [{ id: 'p', year: 2014, s: 2, o: 0, reportLaws: 0 }, { id: 'q', year: 2017, s: 1, o: 1, reportLaws: 0 }] };
let k = G.staff(r, G.newGame(), 'p');
while (k.year < 2017) k = G.nextYear(r, k);
k = G.staff(r, k, 'q');
assert.strictEqual(G.results(r, G.stop(r, k, 'q')).ranOutYear, 2017, 'taking the staffing back keeps the year');
while (!k.over) k = G.nextYear(r, k);
assert.strictEqual(G.results(r, k).ranOutYear, 2017);
let n = G.staff(r, G.newGame(), 'p');
while (!n.over) n = G.nextYear(r, n);
assert.strictEqual(G.results(r, n).ranOutYear, 'Never');
console.log('ok ran out year: 2017, and Never');

// Chart bars: duties in force each year
for (const agency of DATA) {
  agency.in_force.forEach((v, i) => assert.strictEqual(v,
    sum(agency.cards.filter(c => c.year <= 2014 + i && !(c.sunset_year && c.sunset_year <= 2014 + i && 2014 + i > c.year)), c => c.s)));
}
console.log('ok in-force chart values');

// All of this year's laws are staffed (the clock fast-forwards), or none of the rest fits
const y = { capacity: 3, cards: [{ id: 'm', year: 2014, s: 1, o: 1, reportLaws: 0 }, { id: 'n', year: 2014, s: 0, o: 1, reportLaws: 0 }, { id: 'o', year: 2015, s: 3, o: 0, reportLaws: 0 }] };
let w = G.newGame();
assert.deepStrictEqual([G.yearStaffed(y, w), G.yearStuck(y, w)], [false, false]);
w = G.staff(y, w, 'm');
assert.deepStrictEqual([G.yearStaffed(y, w), G.yearStuck(y, w)], [false, false], 'n still fits');
w = G.staff(y, w, 'n');
assert.deepStrictEqual([G.yearStaffed(y, w), G.yearStuck(y, w)], [true, false]);
assert.strictEqual(G.yearStaffed(y, G.stop(y, w, 'n')), false, 'stopping one of this year\'s laws ends it');
w = G.nextYear(y, w);
assert.deepStrictEqual([G.yearStaffed(y, w), G.yearStuck(y, w)], [false, true], 'o needs 3 and 2 are free');
assert.strictEqual(G.yearStaffed(y, G.staff(y, G.stop(y, w, 'm'), 'o')), true);
assert.strictEqual(G.yearStaffed(y, G.nextYear(y, G.nextYear(y, w))), false, 'a year with no laws is not fast-forwarded');
assert.strictEqual(G.yearStaffed(y, { ...w, over: true }), false);
console.log('ok all of this year staffed, and nothing fits');

// Short folder titles: 30 characters at most, never cut with an ellipsis, never empty
const badShort = map => Object.keys(map).filter(k => {
  const v = map[k];
  return typeof v !== 'string' || !v.trim() || [...v].length > 30 || /(\u2026|\.\.\.)$/.test(v.trim());
});
assert.deepStrictEqual(badShort({ a: 'Fine title', b: 'x'.repeat(30) }), []);
assert.deepStrictEqual(badShort({ c: 'x'.repeat(31), d: 'Cut\u2026', e: 'Cut...', f: '', g: '  ' }), ['c', 'd', 'e', 'f', 'g']);
const SHORTS = process.env.DUTY_CALLS_SHORT_TITLES || path.join(__dirname, 'short_titles.json');
const shorts = fs.existsSync(SHORTS) ? JSON.parse(fs.readFileSync(SHORTS, 'utf8')) : {};
assert.deepStrictEqual(badShort(shorts), [], 'bad short titles for these matter_ids');
const cards = DATA.flatMap(x => x.cards);
assert.strictEqual(cards.filter(c => 'short' in c).length, cards.filter(c => String(c.id) in shorts).length, 'rebuild the page after changing short titles');
console.log(`ok short titles: ${Object.keys(shorts).length} entries, ${cards.filter(c => !('short' in c)).length} laws without one`);
// data.json and the versions the page embeds, computed the way the leaderboard server's build does
const sha = bytes => crypto.createHash('sha256').update(bytes).digest('hex').slice(0, 12);
const sent = JSON.parse(fs.readFileSync(path.join(__dirname, '../../games/duty-calls/data.json'), 'utf8'));
const embedded = JSON.parse(html.split('<script type="application/json" id="versions">')[1].split('</script>')[0]);
assert.deepStrictEqual(sent.agencies, DATA);
assert.deepStrictEqual([sent.data_version, sent.logic_version], [embedded.data_version, embedded.logic_version]);
assert.strictEqual(sent.logic_version, sha(fs.readFileSync(path.join(__dirname, 'game_logic.js'))));
assert.match(sent.data_version, /^[0-9a-f]{12}$/);
console.log(`ok data.json: data_version ${sent.data_version}, logic_version ${sent.logic_version}`);

// Move log: the page's own recording function, then a replay of the log as the server does it
const source = html.split('// move-log-start')[1].split('// move-log-end')[0];
const applyMove = new Function('G', source + 'return applyMove;')(G);
for (const code of ['DOT', 'HPD']) {
  const base = DATA.find(a => a.code === code);
  const agency = freeze({ ...base, capacity: base.capacities.hard });
  const log = [], used = { belt: 0, pile: 0, undo: 0, stop: 0, restore: 0, refused: 0, close: 0 };
  let state = G.newGame();
  const act = (kind, move) => {
    const next = applyMove(agency, state, log, move);
    if (next === state) used.refused++; else used[kind]++;
    state = next;
  };
  while (!state.over) {
    const year = state.year;
    agency.cards.filter(c => c.year === year).forEach(c => act('belt', ['s', c.id]));
    const fresh = agency.cards.find(c => c.year === year && G.statusOf(state, c.id) === 'staffed');
    if (fresh) { act('undo', ['x', fresh.id]); act('belt', ['s', fresh.id]); }
    const old = agency.cards.find(c => c.year < year && c.s && G.statusOf(state, c.id) === 'staffed');
    if (old) {
      act('stop', ['x', old.id]);
      if (year % 2) act('restore', ['s', old.id]);
    }
    G.pile(agency, state).forEach(c => act('pile', ['s', c.id]));
    act('close', ['n']);
  }
  const length = log.length;
  act('close', ['n']);
  assert.strictEqual(log.length, length, 'a refused move is not recorded');
  Object.entries(used).forEach(([kind, n]) => assert.ok(n > 0, `${code} never used: ${kind}`));
  assert.strictEqual(used.close, 13);
  let again = G.newGame();
  for (const [kind, id] of JSON.parse(JSON.stringify(log))) {
    const next = kind === 'n' ? G.nextYear(agency, again) : (kind === 's' ? G.staff : G.stop)(agency, again, id);
    assert.notStrictEqual(next, again, `replay refused ${kind} ${id}`);
    again = next;
  }
  assert.strictEqual(again.over, true);
  assert.deepStrictEqual(G.results(agency, again), G.results(agency, state));
  console.log(`ok move log ${code}: ${log.length} moves replay to score ${G.results(agency, again).score} ${JSON.stringify(used)}`);
}
console.log('ALL TESTS PASSED');
