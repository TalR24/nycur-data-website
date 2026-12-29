/* Board profile. Runs on the pre-rendered pages (<html data-profile-id="106">,
 * built by pipeline/build_static_board_pages.py) and on the template page
 * board/index.html, which only redirects old ?cd= links to them. */
(function () {
  var ROOT = '/tools/community-boards/member-tracker/';
  var profileId = document.documentElement.dataset.profileId;

  function goHome() { location.replace(ROOT + location.search + location.hash); }

  if (!profileId && !new URLSearchParams(location.search).has('cd')) {
    goHome();
    return;
  }

  function esc(s) {
    return String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;')
      .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  function load(name) {
    return fetch(ROOT + 'data/' + name).then(function (r) {
      if (!r.ok) throw new Error(name + ' ' + r.status);
      return r.json();
    });
  }

  Promise.all([load('boards.json'), load('members.json')]).then(function (res) {
    var params = new URLSearchParams(location.search);
    var cd = parseInt(profileId || params.get('cd') || '', 10);
    var board = null;
    res[0].boards.forEach(function (b) { if (b.cd === cd) board = b; });
    if (!board) {
      if (profileId) return;  // keep the pre-rendered content
      document.getElementById('mainContent').innerHTML =
        '<p class="loading-note">Unknown board. <a href="' + ROOT + '">Back to the map</a>.</p>';
      document.getElementById('heroTitle').textContent = 'Board not found';
      return;
    }
    if (!profileId) {
      params.delete('cd');
      var rest = params.toString();
      location.replace(ROOT + 'board/' + board.slug + '/' + (rest ? '?' + rest : '') + location.hash);
      return;
    }
    var members = res[1].members.filter(function (m) { return m.cd === cd; });
    render(board, members, res[0].term_rules);
  }).catch(function () {
    if (profileId) return;  // keep the pre-rendered content
    document.getElementById('mainContent').innerHTML = '<p class="loading-note">Data failed to load.</p>';
  });

  function render(b, members, rules) {
    document.getElementById('headerTitle').textContent = b.name;
    document.getElementById('crumbBoard').textContent = b.name;
    document.getElementById('heroTitle').innerHTML =
      esc(b.name) + ' <span>' + esc((b.chair && b.chair.name) ? 'is chaired by ' + b.chair.name : '') + '</span>';
    document.getElementById('heroDesc').textContent = b.neighborhoods || '';

    var realMembers = members.filter(function (m) { return m.source !== 'cau'; });
    var pills = '<div class="stat-pill"><span class="sp-num">'
      + (realMembers.length || '—') + '</span><span class="sp-label">people on the published roster</span></div>'
      + '<div class="stat-pill"><span class="sp-num">' + (b.committees || []).length + '</span><span class="sp-label">committees</span></div>';
    if (b.board_meeting) {
      pills += '<div class="stat-pill"><span class="sp-num" style="font-size:0.82rem;line-height:1.3">' + esc(b.board_meeting) + '</span><span class="sp-label">full board meets</span></div>';
    }
    document.getElementById('heroPills').innerHTML = pills;

    var html = '';

    /* Leadership */
    html += '<div class="section-head">Leadership</div>';
    html += '<div class="panel chair-card">';
    if (b.chair && b.chair.name) {
      html += '<div class="cc-top"><span class="cc-name">' + esc(b.chair.name) + '</span><span class="cc-role">CHAIR</span></div>';
      if (b.chair.status_note) {
        html += '<p class="cc-note">' + esc(b.chair.status_note) + '</p>';
      }
      var links = '';
      if (b.chair.linkedin) {
        links += '<a class="link-chip" href="' + esc(b.chair.linkedin) + '" target="_blank" rel="noopener">LinkedIn ↗</a>';
      }
      if (b.website) {
        links += '<a class="link-chip" href="' + esc(b.website) + '" target="_blank" rel="noopener">Board website ↗</a>';
      }
      if (links) html += '<div class="cc-links">' + links + '</div>';
      (b.chair.news || []).forEach(function (n) {
        html += '<div class="news-item"><a href="' + esc(n.url) + '" target="_blank" rel="noopener">' + esc(n.title) + '</a> <span class="meta">' + esc([n.outlet, n.year].filter(Boolean).join(', ')) + '</span></div>';
      });
    } else {
      html += '<p class="loading-note">Chair not published in the CAU dataset.</p>';
    }
    html += '</div>';

    var others = [];
    if (b.district_manager) others.push({ name: b.district_manager, role: 'District Manager (staff)' });
    var chairNameLc = ((b.chair && b.chair.name) || '').toLowerCase();
    (b.officers || []).forEach(function (o) {
      if (/^(board\s+)?chair(person|man|woman)?$/i.test((o.role || '').trim())) return;
      if ((o.name || '').toLowerCase() === chairNameLc) return;
      others.push(o);
    });
    if (others.length) {
      html += '<div class="officer-grid">' + others.map(function (o) {
        return '<div class="officer-row"><span class="nm">' + esc(o.name) + '</span><span class="rl">' + esc(o.role) + '</span></div>';
      }).join('') + '</div>';
    }

    /* Term clock */
    html += '<div class="section-head">Term clock</div>';
    var projected = b.term_clock && b.term_clock.projected_expirations;
    if (projected) {
      var dates = Object.keys(projected).sort();
      html += '<div class="context-box"><b>This board’s seats split into reappointment classes:</b> '
        + dates.map(function (d) { return '<b>' + projected[d] + '</b> seats next expire ' + d; }).join('; ')
        + ', projected from the per-member term dates the Bronx BP publishes (roster year '
        + b.term_clock.bronx_roster_year + '), assuming reappointment. Terms run ' + esc(rules.term_runs) + '. '
        + '<a href="' + ROOT + 'openings/">See the openings outlook →</a></div>';
    } else {
      html += '<div class="context-box">No per-member term dates are published for this board. '
        + 'Structurally: half the board comes up for reappointment every April, and members serving '
        + 'continuously since April 2019 hit the four-term limit on <b>March 31, 2027</b> (the April 2020 '
        + 'class gets five terms, pushing its wave to 2030). '
        + '<a href="' + ROOT + 'openings/">See the openings outlook →</a></div>';
    }

    /* Committees */
    html += '<div class="section-head">Committees</div>';
    if ((b.committees || []).length) {
      b.committees.forEach(function (c) {
        html += '<div class="committee-row"><span class="cn">' + esc(c.name) + '</span>'
          + '<span class="ch">' + (c.chair ? 'Chair: <b>' + esc(c.chair) + '</b>' : 'chair not published') + '</span></div>';
      });
    } else {
      html += '<p class="loading-note">This board does not publish its committee list on the pages the tracker reads; check the <a href="' + esc(b.website || '#') + '">board website</a>.</p>';
    }

    /* Roster */
    if (realMembers.length) {
      var showTerms = realMembers.some(function (m) { return m.term_expires; });
      html += '<input type="search" class="roster-filter" id="rosterFilter" placeholder="Filter roster…">';
      html += '<figure class="chart-card c-lg" id="chart-box" data-slug="cb-published-roster">'
        + '<div class="c-head"><h2 class="c-title">Published roster</h2></div>'
        + '<div class="c-plot">';
      html += '<div class="table-scroll"><table id="rosterTable"><thead><tr><th>Name</th><th>Roles</th>'
        + (showTerms ? '<th>Term expires</th><th>Recommended by</th>' : '')
        + '</tr></thead><tbody>';
      realMembers.forEach(function (m) {
        html += '<tr data-name="' + esc((m.name + ' ' + (m.roles || []).join(' ')).toLowerCase()) + '">'
          + '<td class="nm">' + esc(m.name) + '</td>'
          + '<td>' + esc((m.roles || []).join(', ') || '—') + '</td>'
          + (showTerms
            ? '<td class="num">' + esc(m.term_expires || '—') + '</td><td>' + esc((m.recommending_official || '—').replace('Bronx Borough President ', 'BP ').replace('Council Member', 'CM')) + '</td>'
            : '')
          + '</tr>';
      });
      html += '</tbody></table></div>'
        + '</div>'
        + '<figcaption class="c-foot"><div class="c-foot-text"></div></figcaption>'
        + '</figure>';
    } else {
      html += '<div class="section-head">Published roster</div>';
      html += '<p class="loading-note">No machine-readable roster on this board’s website. The chair above comes from the citywide CAU dataset; coverage details are on the <a href="' + ROOT + 'methodology/">methodology page</a>.</p>';
    }

    /* Block Party activity */
    if (b.block_party) {
      html += '<div class="section-head">What this board has been deciding</div>';
      var bp = b.block_party;
      html += '<div class="panel">';
      var years = Object.keys(bp.by_year || {}).sort();
      if (years.length) {
        var mx = 0;
        years.forEach(function (y) { if (bp.by_year[y] > mx) mx = bp.by_year[y]; });
        html += '<div class="yr-bars">' + years.map(function (y) {
          var h = Math.max(3, Math.round(52 * bp.by_year[y] / mx));
          return '<div class="yr-col"><div class="yr-bar" style="height:' + h + 'px" title="' + y + ': ' + bp.by_year[y] + ' resolutions"></div><span class="yr-lab">' + y.slice(2) + '</span></div>';
        }).join('') + '</div>';
        html += '<p class="loading-note meta-parts"><span>Resolutions per year since 2015</span> <span>' + bp.total_resolutions.toLocaleString() + ' total in the archive (' + bp.first_year + '–' + bp.last_year + ')</span></p>';
      }
      (bp.recent || []).slice(0, 6).forEach(function (r) {
        html += '<div class="news-item">' + (r.url ? '<a href="' + esc(r.url) + '" target="_blank" rel="noopener">' + esc(r.title) + '</a>' : esc(r.title))
          + ' <span class="meta">' + esc(r.date) + '</span></div>';
      });
      html += '</div>';
      html += '<div class="context-box">Resolution archive from <a href="https://blockparty.studio" target="_blank" rel="noopener">Block Party</a>, which extracts every published resolution from Manhattan board minutes back to the 2000s. Vote tallies in the archive are board-level counts; boards do not publish how individual members voted.</div>';
    }

    /* District data from BetaNYC (Dec 14 2026). BoardStat and Boundaries Map cover every
       district; SLAM, a prototype, covers six, listed here until it grows. */
    var SLAM = { 101: 'mn-cd1', 106: 'mn-cd6', 202: 'bx-cd2', 301: 'bk-cd1', 304: 'bk-cd4', 309: 'bk-cd9' };
    var cdNum = parseInt(b.cd, 10);
    if (cdNum) {
      html += '<div class="section-head">More about this district</div>';
      var covers = ['the 311 requests its residents file'];
      if (SLAM[cdNum]) covers.push('the liquor, cannabis, outdoor dining, and street event permits on its blocks');
      covers.push('every other district boundary that overlaps it');
      var last = covers.pop();
      html += '<div class="panel"><p class="district-note">BetaNYC&rsquo;s free civic tools cover the same district: '
        + covers.join(', ') + (covers.length > 1 ? ',' : '') + ' and ' + last + '.</p>'
        + '<div class="cc-links">'
        + '<a class="link-chip" href="https://www.beta.nyc/boardstat/district.html?geo=cd&amp;id=' + cdNum + '" target="_blank" rel="noopener">311 requests on BoardStat ↗</a>'
        + (SLAM[cdNum] ? '<a class="link-chip" href="https://slam.beta.nyc/' + SLAM[cdNum] + '" target="_blank" rel="noopener">Licenses and permits on SLAM ↗</a>' : '')
        + '<a class="link-chip" href="https://boundaries.beta.nyc/" target="_blank" rel="noopener">Overlapping districts on Boundaries Map ↗</a>'
        + '</div></div>';
    }

    /* Sources */
    html += '<div class="footnotes"><p><strong>Sources:</strong> board chair and district manager from the '
      + '<a href="https://data.cityofnewyork.us/City-Government/NYC-Community-Boards/ruf7-3wgc" target="_blank" rel="noopener">NYC Community Boards dataset</a> (Community Affairs Unit); '
      + 'roster, officers, and committees read from the board’s own website'
      + (b.roster_sources && b.roster_sources.length ? ' (' + b.roster_sources.map(function (u, i) { return '<a href="' + esc(u) + '" target="_blank" rel="noopener">page ' + (i + 1) + '</a>'; }).join(', ') + ')' : '')
      + (b.cd >= 201 && b.cd <= 212 ? '; member names and term dates from the <a href="https://data.cityofnewyork.us/City-Government/Bronx-Community-Boards/wbau-xy7g" target="_blank" rel="noopener">Bronx BP roster dataset</a>' : '')
      + '.</p>'
      + (b.roster_as_of ? '<p><strong>Roster freshness:</strong> the board’s site stamps this roster ' + esc(b.roster_as_of) + '.</p>' : '')
      + '<p><strong>Coverage:</strong> boards publish different amounts of information; what’s missing here is missing at the source. The <a href="' + ROOT + 'methodology/">methodology page</a> maps coverage for all 59 boards.</p>'
      + '</div>';

    document.getElementById('mainContent').innerHTML = html;
    if (window.NYCChart) window.NYCChart.injectMarks(document);

    var rf = document.getElementById('rosterFilter');
    if (rf) {
      rf.addEventListener('input', function () {
        var q = rf.value.trim().toLowerCase();
        document.querySelectorAll('#rosterTable tbody tr').forEach(function (tr) {
          tr.style.display = !q || tr.getAttribute('data-name').indexOf(q) !== -1 ? '' : 'none';
        });
        var params = new URLSearchParams(location.search);
        if (q) params.set('q', rf.value.trim()); else params.delete('q');
        var qs = params.toString();
        history.replaceState(null, '', location.pathname + (qs ? '?' + qs : '') + location.hash);
      });
      var initQ = new URLSearchParams(location.search).get('q');
      if (initQ) { rf.value = initQ; rf.dispatchEvent(new Event('input')); }
    }
    // the generator (build_static_board_pages.py) waits for this
    document.documentElement.dataset.rendered = '1';
  }
})();
