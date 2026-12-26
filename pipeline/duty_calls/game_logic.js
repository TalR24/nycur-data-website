/* Pure game rules. No DOM, no randomness. Inlined into the page and used by the Node test. */
var CivicGame = (function () {
  'use strict';
  var FIRST_YEAR = 2014;
  var LAST_YEAR = 2026;

  // agency = {capacity, cards: [{id, year, s, o, reportLaws, sunset_year?, ...}]}, one card per law.
  // Statuses: new, staffed, deferred (missed, on the pile), stopped (on the pile), done (sunset reached
  // while staffed), expired (sunset reached while on the pile).
  function newGame() {
    return { year: FIRST_YEAR, over: false, cards: {}, ranOutYear: null, score: 0, bonused: {}, pileHistory: [], released: [] };
  }

  // A law past its sunset can no longer be staffed (a law that ends the year it passed stays open that year).
  function ended(card, year) {
    return !!card.sunset_year && year > card.year && year >= card.sunset_year;
  }

  function entry(state, id) {
    return state.cards[id] || { status: 'new', staffedYear: null, everStaffed: false };
  }

  function statusOf(state, id) { return entry(state, id).status; }

  function findCard(agency, id) {
    for (var i = 0; i < agency.cards.length; i++) {
      if (agency.cards[i].id === id) return agency.cards[i];
    }
    return null;
  }

  // Standing duties taken on in earlier years and still staffed.
  function carriedStanding(agency, state) {
    return agency.cards.reduce(function (sum, c) {
      var e = entry(state, c.id);
      return sum + (e.status === 'staffed' && e.staffedYear < state.year ? c.s : 0);
    }, 0);
  }

  function load(agency, state) {
    return agency.cards.reduce(function (sum, c) {
      var e = entry(state, c.id);
      if (e.status !== 'staffed') return sum;
      return sum + c.s + (e.staffedYear === state.year ? c.o : 0);
    }, 0);
  }

  // What staffing this card would add to this year's load.
  function cost(card, state) {
    var e = entry(state, card.id);
    // Stopped this year and taken back this year: its one-time duties were already counted.
    if (e.status === 'stopped' && e.stoppedYear === state.year && e.priorStaffedYear < state.year) return card.s;
    return card.s + card.o;
  }

  function fits(agency, state, id) {
    var card = findCard(agency, id);
    return !!card && !state.over && card.year <= state.year && !ended(card, state.year) &&
      statusOf(state, id) !== 'staffed' && statusOf(state, id) !== 'done' &&
      load(agency, state) + cost(card, state) <= agency.capacity;
  }

  function withEntry(state, id, value) {
    var cards = {};
    Object.keys(state.cards).forEach(function (k) { cards[k] = state.cards[k]; });
    cards[id] = value;
    return Object.assign({}, state, { cards: cards });
  }

  function staff(agency, state, id) {
    if (!fits(agency, state, id)) return state;
    var e = entry(state, id);
    var restore = e.status === 'stopped' && e.stoppedYear === state.year && e.priorStaffedYear < state.year;
    var next = withEntry(state, id, {
      status: 'staffed',
      staffedYear: restore ? e.priorStaffedYear : state.year,
      everStaffed: true,
      before: restore ? null : { status: e.status, everStaffed: e.everStaffed }
    });
    // Staffing is the only move that uses up free staff, so this catches the first moment none are left.
    if (next.ranOutYear === null && load(agency, next) >= agency.capacity) next.ranOutYear = next.year;
    return next;
  }

  // Defer a new card, or take back a staffing made this year.
  function defer(agency, state, id) {
    var e = entry(state, id);
    if (state.over) return state;
    if (e.status === 'new') return withEntry(state, id, { status: 'deferred', staffedYear: null, everStaffed: false });
    if (e.status === 'staffed' && e.staffedYear === state.year) return stop(agency, state, id);
    return state;
  }

  // Stopping a card staffed this year undoes the staffing. Otherwise its standing duties go unmet.
  function stop(agency, state, id) {
    var e = entry(state, id);
    if (state.over || e.status !== 'staffed') return state;
    if (e.staffedYear === state.year) {
      var prev = e.before.status === 'new' ? 'deferred' : e.before.status;
      return withEntry(state, id, { status: prev, staffedYear: null, everStaffed: e.before.everStaffed });
    }
    return withEntry(state, id, {
      status: 'stopped', staffedYear: null, everStaffed: true,
      stoppedYear: state.year, priorStaffedYear: e.staffedYear
    });
  }

  // Laws on the pile: missed or stopped.
  function pile(agency, state) {
    return agency.cards.filter(function (c) {
      var st = statusOf(state, c.id);
      return st === 'deferred' || st === 'stopped';
    });
  }

  // Unmet duties on the pile. A stopped law's one-time duties were already carried out.
  function pileDuties(agency, state) {
    return pile(agency, state).reduce(function (sum, c) {
      return sum + c.s + (statusOf(state, c.id) === 'stopped' ? 0 : c.o);
    }, 0);
  }

  function newReports(agency, state) {
    return agency.cards.filter(function (c) {
      return c.reportLaws && statusOf(state, c.id) === 'staffed' && !state.bonused[c.id];
    });
  }

  // Points this year will bank before the pile penalty: 10 per duty carried, 5 per report law first staffed.
  function pendingScore(agency, state) {
    return state.over ? 0 : 10 * load(agency, state) + 5 * newReports(agency, state).length;
  }

  function nextYear(agency, state) {
    if (state.over) return state;
    var next = state;
    agency.cards.forEach(function (c) {
      if (c.year === state.year && statusOf(next, c.id) === 'new') next = defer(agency, next, c.id);
    });
    var bonused = Object.assign({}, next.bonused);
    newReports(agency, next).forEach(function (c) { bonused[c.id] = true; });
    var closed = Object.assign({}, next, {
      score: next.score + pendingScore(agency, next) - 2 * pileDuties(agency, next),
      bonused: bonused,
      pileHistory: next.pileHistory.concat([{ year: state.year, laws: pile(agency, next).length }]),
      released: []
    });
    if (state.year >= LAST_YEAR) return Object.assign(closed, { over: true });
    var moved = Object.assign(closed, { year: state.year + 1 });
    var released = [];
    agency.cards.forEach(function (c) {
      if (c.sunset_year && c.sunset_year <= moved.year && statusOf(moved, c.id) === 'staffed') {
        moved = withEntry(moved, c.id, { status: 'done', staffedYear: null, everStaffed: true });
        released.push(c.id);
      } else if (ended(c, moved.year) && (statusOf(moved, c.id) === 'deferred' || statusOf(moved, c.id) === 'stopped')) {
        moved = withEntry(moved, c.id, { status: 'expired', staffedYear: null, everStaffed: entry(moved, c.id).everStaffed });
      }
    });
    moved.released = released;
    return moved;
  }

  function staffEverythingThatFits(agency, state) {
    var next = state;
    // This year's cards first, then the backlog oldest first.
    var order = agency.cards.filter(function (c) { return c.year === state.year; })
      .concat(agency.cards.filter(function (c) { return c.year < state.year; }));
    order.forEach(function (c) { next = staff(agency, next, c.id); });
    return next;
  }

  // This year's laws that have no staff on them.
  function openThisYear(agency, state) {
    return agency.cards.filter(function (c) {
      var st = statusOf(state, c.id);
      return c.year === state.year && st !== 'staffed' && st !== 'done';
    });
  }

  // Every law that arrived this year has staff, so nothing is left to decide before the year closes.
  function yearStaffed(agency, state) {
    return !state.over && agency.cards.some(function (c) { return c.year === state.year; }) && !openThisYear(agency, state).length;
  }

  // Laws from this year are waiting and none of them fits the free staff.
  function yearStuck(agency, state) {
    var open = openThisYear(agency, state);
    return !state.over && open.length > 0 && !open.some(function (c) { return fits(agency, state, c.id); });
  }

  function results(agency, state) {
    var r = {
      carriedOut: 0, duties: 0, standingStaffed: 0, standing: 0, reportLawsUnstaffed: 0, ranOutYear: state.ranOutYear === null ? 'Never' : state.ranOutYear,
      pileLaws: pile(agency, state).length, pileByYear: state.pileHistory.map(function (p) { return p.laws; }),
      peakPile: state.pileHistory.reduce(function (m, p) { return Math.max(m, p.laws); }, 0), score: state.score
    };
    agency.cards.forEach(function (c) {
      var e = entry(state, c.id);
      r.duties += c.s + c.o;
      r.standing += c.s;
      if (e.everStaffed) r.carriedOut += c.o;
      if (e.status === 'staffed') {
        r.carriedOut += c.s;
        r.standingStaffed += c.s;
      } else if (e.status === 'done') {
        r.carriedOut += c.s;
      } else {
        r.reportLawsUnstaffed += c.reportLaws;
      }
    });
    return r;
  }

  return {
    FIRST_YEAR: FIRST_YEAR, LAST_YEAR: LAST_YEAR, newGame: newGame, statusOf: statusOf,
    carriedStanding: carriedStanding, load: load, cost: cost, fits: fits, staff: staff, defer: defer, stop: stop,
    nextYear: nextYear, ended: ended, pile: pile, pileDuties: pileDuties, pendingScore: pendingScore,
    staffEverythingThatFits: staffEverythingThatFits, yearStaffed: yearStaffed, yearStuck: yearStuck, results: results
  };
})();
if (typeof module !== 'undefined' && module.exports) module.exports = CivicGame;
