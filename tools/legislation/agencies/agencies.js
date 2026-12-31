/* Agencies directory and profile. Runs on agencies/index.html (the directory;
 * its old ?agency= links are sent to the profile's own URL) and on the
 * pre-rendered pages agencies/<id>/, built by
 * pipeline/build_static_agency_pages.py, which run this same code.
 */
(function () {
  var DATA = null, STATE = null, membersPromise = null;
  // set on the pre-rendered pages (<html data-profile-id="dcwp">, built by
  // pipeline/build_static_agency_pages.py); the template page has none
  var profileId = document.documentElement.dataset.profileId;
  var AGENCIES_URL = '/tools/legislation/agencies/';
  function profileUrl(id) { return AGENCIES_URL + encodeURIComponent(id) + '/'; }

  // ── Sector palette (carried over from the retired gov bodies explorer) ──
  var SECTOR_COLORS = {
    "Public Safety": "#8A360B", "Education": "#226287", "Health & Human Services": "#226287",
    "Housing & Development": "#A44D00", "Transportation & Infrastructure": "#E84C8A",
    "Finance & Administration": "#6B5B4A", "Parks & Culture": "#226287",
    "Economic Development": "#A44D00", "Elected & Legal": "#A44D00",
    "Other offices and boards": "#6B5B4A"
  };
  var SECTOR_LIGHT = {
    "Public Safety": "#F2D7C4", "Education": "#EFF7FA", "Health & Human Services": "#DCEDF4",
    "Housing & Development": "#FDF3D8", "Transportation & Infrastructure": "#FCF1EB",
    "Finance & Administration": "#F6F5F4", "Parks & Culture": "#DCEDF4",
    "Economic Development": "#F9EEC8", "Elected & Legal": "#F6E7DA",
    "Other offices and boards": "#F6F5F4"
  };
  var SECTOR_TEXT = {
    "Public Safety": "#692807", "Education": "#1B5670", "Health & Human Services": "#133F53",
    "Housing & Development": "#773903", "Transportation & Infrastructure": "#8A360B",
    "Finance & Administration": "#4A3B2C", "Parks & Culture": "#133F53",
    "Economic Development": "#78320F", "Elected & Legal": "#7F3E1D",
    "Other offices and boards": "#4A3B2C"
  };
  var OTHER_SECTOR = "Other offices and boards";
  var hiddenSectors = {};  // treemap legend filter (Tal, Sep 24 2026)

  // Treemap: one distinct brand hue per sector (Tal, Sep 24 2026: the card
  // palette above repeats blue and brown across sectors). Tokens resolve at
  // runtime because SVG fill attributes cannot read CSS variables; light hues
  // take dark labels.
  var TREEMAP_TOKENS = {
    "Public Safety": "--b-tangerine-deep", "Education": "--b-topic-transit-ink",
    "Health & Human Services": "--b-topic-cb-ink", "Housing & Development": "--b-brown",
    "Transportation & Infrastructure": "--b-lightblue", "Finance & Administration": "--b-ink-2",
    "Parks & Culture": "--b-topic-govtech-ink", "Economic Development": "--b-marigold",
    "Elected & Legal": "--b-fuchsia", "Other offices and boards": "--b-ink-4"
  };
  var LIGHT_TOKENS = { "--b-lightblue": 1, "--b-marigold": 1 };
  function tokenValue(name) {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  }
  function tmColor(sector) { return tokenValue(TREEMAP_TOKENS[sector] || "--b-ink-3") || tokenValue("--b-ink-3"); }
  function tmLabel(sector) { return LIGHT_TOKENS[TREEMAP_TOKENS[sector]] ? tokenValue("--b-ink") : tokenValue("--b-surface"); }

  var viewMode = 'cards';
  var currentMetric = 'budget';

  function getJson(url) {
    return fetch(url).then(function (r) {
      if (!r.ok) throw new Error('HTTP ' + r.status);
      return r.json();
    });
  }
  // only a profile shows the State law section, and a profile still renders without it
  var stateLaw = profileId || new URLSearchParams(location.search).get('agency')
    ? getJson('/tools/nys-legislation/data/site/city_agencies.json').catch(function () { return null; }) : null;

  Promise.all([getJson('/tools/legislation/data/agencies.json'), stateLaw]).then(function (res) {
    var d = res[0];
    DATA = d;
    STATE = res[1];
    if (DATA.generated_at) {
      var gen = new Date(DATA.generated_at);
      var months = ['January','February','March','April','May','June','July','August','September','October','November','December'];
      document.getElementById('heroUpdated').textContent = 'Updated ' + months[gen.getMonth()] + ' ' + gen.getFullYear();
    }
    var params = new URLSearchParams(location.search);
    var agencyId = profileId || params.get('agency');
    if (!agencyId) { renderDirectory(); return; }
    // old ?agency= links go to the agency's own page, keeping params and hash
    var a = profileId ? null : findAgency(agencyId);
    if (a) {
      params.delete('agency');
      var rest = params.toString();
      location.replace(profileUrl(a.id) + (rest ? '?' + rest : '') + location.hash);
      return;
    }
    renderProfile(agencyId);
  }).catch(function () {
    if (profileId) return;  // keep the pre-rendered content
    document.getElementById('mainContent').innerHTML = '<p class="loading-note">Data failed to load.</p>';
  });

  function fetchMembers() {
    if (!membersPromise) {
      membersPromise = fetch('/tools/legislation/data/members.json').then(function (r) {
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json();
      });
    }
    return membersPromise;
  }

  /* ── Shared helpers ─────────────────────────────────── */

  function esc(s) {
    return String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;')
      .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }
  function fmtMoney(n) {
    if (n == null) return '—';
    var sign = n < 0 ? '\u2212' : '';
    var a = Math.abs(n);
    if (a >= 1e9) return sign + '$' + (a / 1e9).toFixed(1).replace(/\.0$/, '') + 'B';
    if (a >= 1e6) return sign + '$' + (a / 1e6).toFixed(1).replace(/\.0$/, '') + 'M';
    if (a >= 1e3) return sign + '$' + Math.round(a / 1e3) + 'K';
    return sign + '$' + Math.round(a).toLocaleString();
  }
  function fmtNum(n) {
    if (n == null) return '—';
    return Math.round(n).toLocaleString();
  }
  function sectorOf(a) { return a.sector || OTHER_SECTOR; }
  function latestBudget(a) { return (a.budget && a.budget.length) ? a.budget[0] : null; }
  function latestHeadcount(a) { return (a.headcount && a.headcount.length) ? a.headcount[0] : null; }
  function latestAdopted(a) { var b = latestBudget(a); return b ? b.adopted : 0; }
  function dutiesOf(a) { return (a.trackers && a.trackers.duties) || 0; }
  function powersOf(a) { return (a.trackers && a.trackers.powers) || 0; }
  /* Open vs passed deadlines are counted here, at view time, from the
     deadline dates in the data, so they never freeze at the build date. */
  function deadlineCounts(t) {
    var today = new Date().toISOString().slice(0, 10), open = 0, passed = 0;
    (t.deadline_dates || []).forEach(function (d) { if (d >= today) open++; else passed++; });
    return { open: open, passed: passed };
  }
  var MONTH_NAMES = ['January','February','March','April','May','June','July','August','September','October','November','December'];
  function fmtPub(p) { p = String(p || ''); return p.length === 8 ? MONTH_NAMES[parseInt(p.slice(4, 6), 10) - 1] + ' ' + p.slice(0, 4) : ''; }
  function yearOf(iso) { return iso ? String(iso).slice(0, 4) : '?'; }

  /* ── Directory view ──────────────────────────────────── */

  function renderDirectory() {
    document.title = 'List of NYC Agencies: Budgets, Staff, and Legal Duties — NYCuriosity';
    var agencies = DATA.agencies;
    var totalDuties = 0, totalPowers = 0, totalBudget = 0;
    agencies.forEach(function (a) {
      totalDuties += dutiesOf(a);
      totalPowers += powersOf(a);
      totalBudget += latestAdopted(a);
    });

    var sectors = {};
    agencies.forEach(function (a) { sectors[sectorOf(a)] = 1; });
    var sectorList = Object.keys(sectors).sort();

    var el = document.getElementById('mainContent');
    var html = '<div class="stat-pills">'
      + '<div class="stat-pill"><span class="sp-num">' + agencies.length + '</span><span class="sp-label">Agencies and public bodies</span></div>'
      + '<div class="stat-pill"><span class="sp-num">' + totalDuties.toLocaleString() + '</span><span class="sp-label">Duties across them</span></div>'
      + '<div class="stat-pill"><span class="sp-num">' + totalPowers.toLocaleString() + '</span><span class="sp-label">Powers</span></div>'
      + '<div class="stat-pill"><span class="sp-num">' + fmtMoney(totalBudget) + '</span><span class="sp-label">Combined adopted budget of these agencies, latest fiscal year</span></div>'
      + '</div>'
      + '<p class="section-note">' + (DATA.coverage && DATA.coverage.obligations_no_agency != null
          ? DATA.coverage.obligations_no_agency + ' of ' + (DATA.coverage.obligation_total || 0).toLocaleString() + ' duties and '
            + DATA.coverage.powers_no_agency + ' of ' + (DATA.coverage.power_total || 0).toLocaleString() + ' powers in the trackers name no identifiable agency and are not counted here.'
          : '') + '</p>'
      + '<div class="controls">'
      + '<input type="search" id="fSearch" placeholder="Search agencies by name…" aria-label="Search agencies">'
      + '<select id="fSector" aria-label="Filter by sector"><option value="">All sectors</option>'
      + sectorList.map(function (s) { return '<option value="' + esc(s) + '">' + esc(s) + '</option>'; }).join('')
      + '</select>'
      + '<select id="fSort" aria-label="Sort agencies">'
      + '<option value="duties">Most duties</option>'
      + '<option value="budget">Largest budget</option>'
      + '<option value="name">Name</option>'
      + '</select>'
      + '<div class="view-toggle"><button id="btnCards" class="active">Card grid</button><button id="btnTreemap">Treemap</button></div>'
      + '</div>'
      + '<p class="result-count" id="resultCount"></p>'
      + '<div class="agency-grid" id="agencyGrid"></div>'
      + '<div id="treemapWrap" style="display:none">'
      + '<div class="treemap-controls">'
      + '<div class="treemap-metric-toggle">'
      + '<button class="metric-btn active" id="btnMetricBudget">Adopted budget</button>'
      + '<button class="metric-btn" id="btnMetricDuties">Council duties</button>'
      + '</div>'
      + '<span class="treemap-hint">Hover a block for details and click to open its profile</span>'
      + '</div>'
      + '<figure class="chart-card" id="chart-box" data-slug="nyc-agencies-treemap">'
      + '<div class="c-head"><div class="treemap-legend" id="treemapLegend"></div></div>'
      + '<div class="c-plot"><div id="treemap-container"></div></div>'
      + '<figcaption class="c-foot"><div class="c-foot-text"><span>Source: NYC OMB Adopted Budget and the trackers\' own data.</span></div></figcaption>'
      + '</figure>'
      + '</div>'
      + footnotesHtml();
    el.innerHTML = html;

    ['fSearch', 'fSector', 'fSort'].forEach(function (id) {
      document.getElementById(id).addEventListener('input', drawCards);
    });
    document.getElementById('btnCards').addEventListener('click', function () { setView('cards'); });
    document.getElementById('btnTreemap').addEventListener('click', function () { setView('treemap'); });
    document.getElementById('btnMetricBudget').addEventListener('click', function () { setMetric('budget'); });
    document.getElementById('btnMetricDuties').addEventListener('click', function () { setMetric('duties'); });

    drawCards();
    if (window.NYCChart) window.NYCChart.injectMarks(el);
    // shareable link straight to the treemap: ?view=treemap
    if (new URLSearchParams(location.search).get('view') === 'treemap') setView('treemap');
  }

  function setView(mode) {
    viewMode = mode;
    document.getElementById('btnCards').classList.toggle('active', mode === 'cards');
    document.getElementById('btnTreemap').classList.toggle('active', mode === 'treemap');
    document.getElementById('agencyGrid').style.display = mode === 'cards' ? 'grid' : 'none';
    document.getElementById('resultCount').style.display = mode === 'cards' ? 'block' : 'none';
    // the treemap ignores search/sector/sort, so hide those, but keep the
    // bar itself: it holds the Card grid / Treemap toggle
    ['fSearch', 'fSector', 'fSort'].forEach(function (id) {
      document.getElementById(id).style.display = mode === 'cards' ? '' : 'none';
    });
    var controls = document.querySelector('.controls');
    if (controls) controls.classList.toggle('controls--bare', mode === 'treemap');
    document.getElementById('treemapWrap').style.display = mode === 'treemap' ? 'block' : 'none';
    if (mode === 'treemap') renderTreemap();
    // keep the view in the URL so Back returns to it (Tal, Sep 24 2026)
    var url = new URL(location.href);
    if (mode === 'treemap') url.searchParams.set('view', 'treemap');
    else url.searchParams.delete('view');
    history.replaceState(null, '', url.pathname + (url.search ? url.search : '') + url.hash);
  }

  function setMetric(metric) {
    currentMetric = metric;
    document.getElementById('btnMetricBudget').classList.toggle('active', metric === 'budget');
    document.getElementById('btnMetricDuties').classList.toggle('active', metric === 'duties');
    renderTreemap();
  }

  function filteredAgencies() {
    var q = document.getElementById('fSearch').value.toLowerCase().trim();
    var sector = document.getElementById('fSector').value;
    return DATA.agencies.filter(function (a) {
      if (sector && sectorOf(a) !== sector) return false;
      if (q && a.name.toLowerCase().indexOf(q) === -1 && a.id.toLowerCase().indexOf(q) === -1) return false;
      return true;
    });
  }

  function drawCards() {
    var rows = filteredAgencies();
    var sort = document.getElementById('fSort').value;
    rows.sort(function (a, b) {
      switch (sort) {
        case 'name': return a.name.localeCompare(b.name);
        case 'budget': return latestAdopted(b) - latestAdopted(a);
        default: return dutiesOf(b) - dutiesOf(a);
      }
    });
    document.getElementById('resultCount').innerHTML =
      'Showing <strong>' + rows.length + '</strong> of ' + DATA.agencies.length + ' agencies';
    var html = '';
    rows.forEach(function (a) { html += cardHtml(a); });
    document.getElementById('agencyGrid').innerHTML =
      html || '<div class="no-results"><strong>No agencies found</strong>Try a different search or filter.</div>';
  }

  var PUBLIC_BODY_DESC = {
    'Citywide (all agencies)': 'Duties and powers a law gives every city agency, or every agency of a kind.',
    'Borough Presidents': 'Duties and powers laws give the five borough presidents.',
    'NYCC': 'Duties and powers laws give the City Council and its Speaker.'
  };
  function cardHtml(a) {
    var sector = sectorOf(a);
    var bg = SECTOR_LIGHT[sector] || '#F2EBE1';
    var txt = SECTOR_TEXT[sector] || '#1A1208';
    var b = latestAdopted(a);
    var desc = PUBLIC_BODY_DESC[a.id === 'nycc' ? 'NYCC' : a.name];
    return '<a class="agency-card' + (a.public_body ? ' public-body' : '') + '" href="' + profileUrl(a.id) + '">'
      + '<div class="ac-top"><span class="ac-name">' + esc(a.name) + '</span></div>'
      + (a.public_body ? '<span class="public-body-pill">Public body, not a city agency</span>' : '')
      + (desc ? '<span class="public-body-desc">' + esc(desc) + '</span>' : '')
      + (a.head ? '<span class="ac-head">Led by ' + esc(a.head.title) + ' ' + esc(a.head.name) + '</span>' : '')
      + (a.public_body ? '' : '<span class="sector-badge" style="background:' + bg + ';color:' + txt + '">' + esc(sector) + '</span>')
      + '<div class="ac-nums">'
      + '<div class="ac-num"><span class="ac-num-val">' + dutiesOf(a).toLocaleString() + '</span><span class="ac-num-label">' + (dutiesOf(a) === 1 ? 'duty' : 'duties') + '</span></div>'
      + '<div class="ac-num"><span class="ac-num-val">' + powersOf(a).toLocaleString() + '</span><span class="ac-num-label">' + (powersOf(a) === 1 ? 'power' : 'powers') + '</span></div>'
      + '<div class="ac-num"><span class="ac-num-val">' + (latestBudget(a) ? fmtMoney(b) : '—') + '</span><span class="ac-num-label">budget</span></div>'
      + '</div>'
      + '</a>';
  }

  /* ── Treemap ─────────────────────────────────────────── */

  function renderTreemap() {
    var container = document.getElementById('treemap-container');
    container.innerHTML = '';
    var agencies = DATA.agencies.filter(function (a) {
      return currentMetric === 'budget' ? latestAdopted(a) > 0 : dutiesOf(a) > 0;
    });

    var W = container.clientWidth, H = container.clientHeight;
    var sectors = [];
    var seen = {};
    agencies.forEach(function (a) { var s = sectorOf(a); if (!seen[s]) { seen[s] = 1; sectors.push(s); } });
    // legend buttons filter the treemap: hidden sectors drop out and the rest re-lay
    var allSectors = sectors.slice();
    sectors = sectors.filter(function (s) { return !hiddenSectors[s]; });
    if (!sectors.length) {
      container.innerHTML = '<p class="loading-note" style="padding:40px 0;text-align:center">Pick at least one group above to draw the treemap.</p>';
      renderLegend(allSectors);
      return;
    }

    var data = {
      name: 'Agencies',
      children: sectors.map(function (sector) {
        return {
          name: sector,
          children: agencies.filter(function (a) { return sectorOf(a) === sector; }).map(function (a) {
            return { id: a.id, name: a.name, sector: sector,
              budget: latestAdopted(a), duties: dutiesOf(a),
              value: currentMetric === 'budget' ? latestAdopted(a) : dutiesOf(a) };
          })
        };
      }).filter(function (s) { return s.children.length > 0; })
    };

    var root = d3.hierarchy(data).sum(function (d) { return d.value || 0; })
      .sort(function (a, b) { return b.value - a.value; });
    d3.treemap().size([W, H]).padding(3).paddingTop(20).round(true)(root);

    var svg = d3.select('#treemap-container').append('svg').attr('width', W).attr('height', H);
    var tooltip = document.getElementById('tooltip');

    root.children.forEach(function (sNode) {
      var color = tmColor(sNode.data.name);
      svg.append('rect').attr('x', sNode.x0).attr('y', sNode.y0)
        .attr('width', sNode.x1 - sNode.x0).attr('height', 18)
        .attr('fill', color).attr('rx', 3);
      var labelW = sNode.x1 - sNode.x0;
      if (labelW > 60) {
        svg.append('text').attr('x', sNode.x0 + 5).attr('y', sNode.y0 + 13)
          .attr('fill', tmLabel(sNode.data.name)).attr('font-family', "'JetBrains Mono', ui-monospace, monospace")
          .attr('font-size', '9px').attr('font-weight', '700').attr('letter-spacing', '0.04em')
          .text(sNode.data.name.length > labelW / 7
            ? sNode.data.name.substring(0, Math.floor(labelW / 7) - 1) + '…'
            : sNode.data.name);
      }
    });

    var cell = svg.selectAll('g.cell').data(root.leaves()).enter().append('g')
      .attr('class', 'cell').attr('transform', function (d) { return 'translate(' + d.x0 + ',' + d.y0 + ')'; });

    cell.append('rect')
      .attr('width', function (d) { return Math.max(0, d.x1 - d.x0); })
      .attr('height', function (d) { return Math.max(0, d.y1 - d.y0); })
      .attr('fill', function (d) { return tmColor(d.data.sector) + 'cc'; })
      .attr('stroke', '#fff').attr('stroke-width', 1).attr('rx', 2)
      .style('cursor', 'pointer')
      .on('mousemove', function (event, d) {
        document.getElementById('tt-name').textContent = d.data.name;
        document.getElementById('tt-sector').textContent = d.data.sector;
        document.getElementById('tt-budget').textContent = d.data.budget ? fmtMoney(d.data.budget) : '—';
        document.getElementById('tt-duties').textContent = d.data.duties.toLocaleString();
        tooltip.classList.add('visible');
        tooltip.style.left = (event.clientX + 14) + 'px';
        tooltip.style.top = (event.clientY - 10) + 'px';
      })
      .on('mouseleave', function () { tooltip.classList.remove('visible'); })
      .on('click', function (event, d) { location.href = profileUrl(d.data.id); });

    cell.append('text').attr('x', 5).attr('y', 13)
      .attr('fill', function (d) { return tmLabel(d.data.sector); }).attr('font-family', "'JetBrains Mono', ui-monospace, monospace")
      .attr('font-size', '9px').attr('font-weight', '700').attr('pointer-events', 'none')
      .text(function (d) { return (d.x1 - d.x0 < 46 || d.y1 - d.y0 < 20) ? '' : d.data.id.toUpperCase(); });

    renderLegend(allSectors);
  }

  function renderLegend(sectors) {
    var legend = document.getElementById('treemapLegend');
    legend.innerHTML = sectors.map(function (s) {
      var on = !hiddenSectors[s];
      var style = on ? 'background:' + tmColor(s) + ';border-color:' + tmColor(s) + ';color:' + tmLabel(s)
                     : '--dot:' + tmColor(s);
      return '<button type="button" class="legend-btn' + (on ? ' on' : '') + '" aria-pressed="' + on + '" data-sector="' + esc(s) + '" style="' + style + '">'
        + '<span class="legend-dot" style="background:' + tmColor(s) + '"></span>' + esc(s) + '</button>';
    }).join('')
      + '<span class="legend-all"><button type="button" class="legend-link" data-all="1">Select all</button>'
      + '<button type="button" class="legend-link" data-all="0">Select none</button></span>';
    legend.querySelectorAll('.legend-btn').forEach(function (b) {
      b.addEventListener('click', function () {
        var sct = b.getAttribute('data-sector');
        if (hiddenSectors[sct]) delete hiddenSectors[sct]; else hiddenSectors[sct] = 1;
        renderTreemap();
      });
    });
    legend.querySelectorAll('.legend-link').forEach(function (b) {
      b.addEventListener('click', function () {
        hiddenSectors = {};
        if (b.getAttribute('data-all') === '0') sectors.forEach(function (x) { hiddenSectors[x] = 1; });
        renderTreemap();
      });
    });
  }

  /* ── Profile view ────────────────────────────────────── */

  function findAgency(id) {
    var found = null;
    DATA.agencies.forEach(function (x) { if (x.id === id) found = x; });
    // a body folded into a parent (HRA into DSS, Youth Board into DYCD) keeps working links
    var to = DATA.redirects && DATA.redirects[id];
    if (!found && to) {
      DATA.agencies.forEach(function (x) { if (x.id === to) found = x; });
    }
    return found;
  }

  function renderProfile(id) {
    var a = findAgency(id);
    var el = document.getElementById('mainContent');
    if (!a) {
      if (profileId) return;  // keep the pre-rendered content
      renderDirectory();
      el.insertAdjacentHTML('afterbegin', '<p class="loading-note" role="status">No agency matches that link. <a href="' + AGENCIES_URL + '">Back to all agencies</a></p>');
      return;
    }
    document.getElementById('crumbLast').textContent = a.name;
    document.getElementById('heroTitle').innerHTML = esc(a.name);
    var sector = sectorOf(a);
    document.getElementById('heroDesc').textContent = a.description || (a.public_body ? (PUBLIC_BODY_DESC[a.id === 'nycc' ? 'NYCC' : a.name] || '') : '');

    var chips = [];
    var pbDesc = PUBLIC_BODY_DESC[a.id === 'nycc' ? 'NYCC' : a.name];
    if (a.public_body) {
      chips.push('<span class="public-body-pill">Public body, not a city agency</span>');
    } else {
      chips.push('<span class="law-meta-chip"><strong>Sector:</strong> ' + esc(sector) + '</span>');
    }
    if (a.head) chips.push('<span class="law-meta-chip"><strong>Led by:</strong> ' + esc(a.head.title) + ' ' + esc(a.head.name) + (a.head.term ? ' (' + esc(a.head.term) + ')' : '') + '</span>');
    var actions = ['<a class="btn btn-outline" href="' + AGENCIES_URL + '">← All agencies</a>'];
    if (a.url) actions.push('<a class="btn btn-outline" href="' + esc(a.url) + '" target="_blank" rel="noopener">Official website ↗</a>');
    document.getElementById('profileMeta').innerHTML =
      (chips.length ? '<div class="law-meta-row">' + chips.join('') + '</div>' : '')
      + '<div class="hero-actions">' + actions.join('')
      + '<a class="tracker-alerts" href="/tools/legislation/implementation/alerts/"><svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.73 21a2 2 0 0 1-3.46 0"/></svg> Member tools: Ask the Trackers, alerts, briefs, watchlist →</a>'
      + '</div>';

    var t = a.trackers || {};
    var b = latestBudget(a), hc = latestHeadcount(a);

    var html = '<div class="profile-stats">'
      + '<div class="stat-pill"><span class="sp-num">' + (t.duties || 0) + '</span><span class="sp-label">Duties</span></div>'
      + '<div class="stat-pill"><span class="sp-num">' + deadlineCounts(t).open + '</span><span class="sp-label">Open deadlines</span></div>'
      + '<div class="stat-pill"><span class="sp-num">' + (t.powers || 0) + '</span><span class="sp-label">Powers</span></div>'
      + '<div class="stat-pill"><span class="sp-num">' + (t.fiscal_bills || 0) + '</span><span class="sp-label">Bills with fiscal estimates</span></div>'
      + '<div class="stat-pill"><span class="sp-num">' + (b ? fmtMoney(b.adopted) : '—') + '</span><span class="sp-label">' + (b ? 'Adopted operating budget, FY' + b.fy + ' (all funds, adopted ' + fmtPub(b.pub) + ')' : 'Adopted operating budget') + '</span></div>'
      + '<div class="stat-pill"><span class="sp-num">' + (hc ? fmtNum(hc.total) : '—') + '</span><span class="sp-label">' + (hc ? 'Budgeted positions, FY' + hc.fy + ' (full-time and FTE, OMB ' + (hc.release ? hc.release.toLowerCase() + ' plan, ' + fmtPub(hc.pub) : 'plan') + ')' : 'Budgeted positions') + '</span></div>'
      + '</div>';

    html += section1Duties(t);
    html += section2Powers(t);
    html += '<div id="stateSection">' + sectionState(a.id) + '</div>';
    html += sectionUnits(a.units || []);
    html += section3Fiscal(t);
    html += section4Budget(a);
    html += section5Capital(a.capital);
    html += section6Mmr(a.mmr);
    html += section7Laws(t.laws || []);
    html += '<div id="sponsorSection">' + section8Sponsors(t.top_sponsors || []) + '</div>';
    html += footnotesHtml();

    // the pre-rendered sponsor links, kept if members.json fails to load
    var keptSponsors = profileId && el.querySelector('#sponsorSection');
    keptSponsors = keptSponsors ? keptSponsors.innerHTML : null;
    // the same for the State law section, whose file belongs to the State tracker
    var keptState = profileId && !STATE && el.querySelector('#stateSection');
    keptState = keptState ? keptState.innerHTML : null;
    el.innerHTML = html;
    if (keptState) document.getElementById('stateSection').innerHTML = keptState;
    initPager(t.laws || []);
    var linked = resolveSponsorLinks(t.top_sponsors || [], keptSponsors);
    if (window.NYCChart) window.NYCChart.injectMarks(el);
    // the generator (build_static_agency_pages.py) waits for this
    linked.then(function () { document.documentElement.dataset.rendered = '1'; });
  }

  function renderDirectoryInline() { return ''; }

  function sectionUnits(units) {
    if (!units.length) return '';
    var html = '<div class="section-head" data-accent="obligations">Offices and bodies counted here</div>';
    html += '<ul class="section-note-list">' + units.map(function (u) {
      var parts = [];
      if (u.duties) parts.push(u.duties + ' dut' + (u.duties === 1 ? 'y' : 'ies'));
      if (u.powers) parts.push(u.powers + ' power' + (u.powers === 1 ? '' : 's'));
      return '<li>' + esc(u.name) + ': ' + parts.join(', ') + '</li>';
    }).join('') + '</ul>';
    return html;
  }

  function section1Duties(t) {
    var html = '<div class="section-head" data-accent="obligations">Duties Council laws place on it</div>';
    if (!t.duties) {
      html += '<p class="section-note">No duties recorded for this agency.</p>';
      return html;
    }
    var dc = deadlineCounts(t);
    var rf = t.report_filing || {};
    var statuses = Object.keys(rf);
    var max = Math.max.apply(null, statuses.map(function (k) { return rf[k]; }).concat([1]));
    var bars = statuses.map(function (k) {
      var label = /^not tracked by doris$/i.test(k) ? 'Not tracked by DORIS' : (k.charAt(0).toUpperCase() + k.slice(1));
      var pct = Math.round((rf[k] / max) * 100);
      return '<div class="c-bar-row"><span class="c-bar-label">' + esc(label) + '</span>'
        + '<div class="c-bar-track"><div class="c-bar-fill" style="width:' + pct + '%;background:var(--b-topic-transit-ink)"></div></div>'
        + '<span class="c-bar-value">' + rf[k] + '</span></div>';
    }).join('');
    html += '<p class="section-sub">' + t.duties + ' dut' + (t.duties === 1 ? 'y' : 'ies') + ' from ' + (t.laws_with_duties || 0)
      + ' law' + (t.laws_with_duties === 1 ? '' : 's') + ', with '
      + dc.open + ' open deadline' + (dc.open === 1 ? '' : 's') + ' and '
      + dc.passed + ' passed.</p>';
    if (statuses.length) {
      html += '<div class="c-bars">' + bars + '</div>';
    }
    html += '<a class="section-link" href="/tools/legislation/implementation/obligations-table/">See these duties in the duties table →</a>';
    html += '<p class="section-sub credit">Report filing status from the city\'s DORIS required-reports list, using Josh Greenman\'s rules.</p>';
    return html;
  }

  function section2Powers(t) {
    var html = '<div class="section-head" data-accent="powers">Powers it holds</div>';
    if (!t.powers) {
      html += '<p class="section-note">No powers recorded for this agency.</p>';
      return html;
    }
    html += '<p class="section-sub">' + t.powers + ' power' + (t.powers === 1 ? '' : 's') + ' from ' + (t.laws_with_powers || 0)
      + ' law' + (t.laws_with_powers === 1 ? '' : 's') + '.</p>';
    html += '<a class="section-link" href="/tools/legislation/implementation/powers-table/">See these powers in the powers table →</a>';
    return html;
  }

  // Duties and powers that New York State laws give this City agency (tools/nys-legislation/pipeline/build_city_agencies.py)
  function sectionState(id) {
    var s = STATE && STATE.agencies[id];
    if (!s) return '';
    var n = function (c, one, many) { return c.toLocaleString() + ' ' + (c === 1 ? one : many); };
    var has = [s.duties ? n(s.duties, 'duty', 'duties') : '', s.powers ? n(s.powers, 'power', 'powers') : ''].filter(Boolean).join(' and ');
    var link = function (k, table, label) {
      var names = Object.keys(s.names).filter(function (x) { return s.names[x][k]; });
      return names.length ? '<a class="section-link" href="/tools/nys-legislation/' + table + '/?a=' + encodeURIComponent(names.join('~')) + '">' + label + ' →</a>' : '';
    };
    var html = '<div class="section-head">Duties and powers from State law</div>'
      + '<p class="section-sub">State laws signed since 2009 give it ' + has + ', from ' + n(s.laws, 'law', 'laws') + '. These are separate from the Council counts above.'
      + (s.recent.length < s.laws ? ' The newest ' + s.recent.length + ' laws are listed.' : '') + '</p>'
      + '<div class="c-plot--scroll"><table class="data-table"><thead><tr><th>What State law says</th><th>Type</th><th>State law</th><th>Signed</th></tr></thead><tbody>'
      + s.recent.map(function (r) {
        var t = r.k === 'd' ? 'duties' : 'powers';
        return '<tr><td><a href="/tools/nys-legislation/' + t + '/?id=' + encodeURIComponent(r.i) + '">' + esc(r.s) + '</a>' + (r.more ? ' <span class="row-more">and ' + r.more.toLocaleString() + ' more</span>' : '') + '</td><td>' + (r.k === 'd' ? 'Duty' : 'Power') + '</td>'
          + '<td><a href="/tools/nys-legislation/law/?key=' + encodeURIComponent(r.l) + '">' + esc(r.ln) + '</a></td><td class="nowrap">' + esc(r.sg) + '</td></tr>';
      }).join('') + '</tbody></table></div>'
      + '<div class="section-links">' + link('d', 'duties', 'See its State duties') + link('p', 'powers', 'See its State powers')
      + (s.dated.length ? '<a class="section-link" href="/tools/nys-legislation/deadlines/?a=' + encodeURIComponent(s.dated.join('~')) + (s.repeats ? '&amp;show=repeats' : '') + '">See its State deadlines →</a>' : '') + '</div>';
    if (STATE.whole_city) html += '<p class="section-sub credit">State law also gives New York City as a whole ' + n(STATE.whole_city.d, 'duty', 'duties') + ' and ' + n(STATE.whole_city.p, 'power', 'powers') + ', which are not counted here.</p>';
    return html;
  }

  var STATUS_TAG = {awaiting_mayor: 'Passed, awaiting mayor', in_progress: 'In progress', lapsed: 'Lapsed', unknown: 'Status unknown'};
  function statusTag(b) {
    return b && STATUS_TAG[b] ? '<span class="status-pill status-' + b + '">' + STATUS_TAG[b] + '</span>' : '';
  }
  function section3Fiscal(t) {
    var fiscal = t.fiscal || [];
    var unknown = fiscal.filter(function (f) { return !f.status_bucket || f.status_bucket === 'unknown'; }).length;
    var pending = fiscal.filter(function (f) { return f.status_bucket && f.status_bucket !== 'enacted' && f.status_bucket !== 'unknown'; }).length;
    var parts = [(fiscal.length - pending - unknown) + ' enacted'];
    if (pending) parts.push(pending + ' pending or lapsed');
    if (unknown) parts.push(unknown + ' with no Legistar status');
    var head = (pending || unknown)
      ? 'Bills with fiscal estimates (' + parts.join(', ') + ')'
      : 'Bills with fiscal estimates';
    var html = '<div class="section-head" data-accent="fiscal">' + head + '</div>';
    if (!fiscal.length) {
      html += '<p class="section-note">No bills with a fiscal estimate recorded for this agency.</p>';
      return html;
    }
    var rows = fiscal.map(function (f) {
      var d = /\d+/.exec(f.bill || '');
      var href = '/tools/legislation/fiscal/' + (f.matter_id ? '?bill=' + encodeURIComponent(f.matter_id) : (d ? '?intro=' + d[0] : ''));
      return '<tr><td><a href="' + href + '" title="Open this bill in the Fiscal Impacts bill table">' + esc(f.bill) + '</a>' + statusTag(f.status_bucket) + '</td>'
        + '<td>' + esc(f.title) + '</td>'
        + '<td class="num' + (f.net < 0 ? ' neg' : '') + '">' + (f.package && f.net == null ? 'see package' : fmtMoney(f.net)) + '</td></tr>';
    }).join('');
    html += '<div class="c-plot--scroll"><table class="data-table"><thead><tr><th>Bill</th><th>Title</th><th>Net (full impact)</th></tr></thead><tbody>' + rows + '</tbody></table></div>';
    return html;
  }

  function fyBarsHtml(rows, fyKey, valKey, valFmt, accent) {
    var vals = rows.map(function (r) { return r[valKey] || 0; });
    var max = Math.max.apply(null, vals.concat([1]));
    return '<div class="c-bars">' + rows.map(function (r) {
      var pct = Math.round(((r[valKey] || 0) / max) * 100);
      return '<div class="c-bar-row"><span class="c-bar-label">FY' + r[fyKey] + '</span>'
        + '<div class="c-bar-track"><div class="c-bar-fill" style="width:' + pct + '%;background:' + accent + '"></div></div>'
        + '<span class="c-bar-value">' + valFmt(r[valKey]) + '</span></div>';
    }).join('') + '</div>';
  }

  function section4Budget(a) {
    var html = '<div class="section-head">Budget, staff, and payroll</div>';
    var budget = a.budget || [], headcount = a.headcount || [], payroll = a.payroll || [];
    if (!budget.length && !headcount.length && !payroll.length) {
      html += '<p class="section-note">No budget, staff, or payroll data recorded for this agency.</p>';
      return html;
    }
    html += '<div class="fy-charts">';
    if (budget.length) {
      html += '<figure class="chart-card c-lg" data-slug="' + esc(a.id) + '-budget-by-fy">'
        + '<div class="c-head"><h2 class="c-title">Adopted operating budget by fiscal year (all funds)</h2></div>'
        + '<div class="c-plot">' + fyBarsHtml(budget, 'fy', 'adopted', fmtMoney, 'var(--b-topic-budget-ink)') + '</div>'
        + '<figcaption class="c-foot"><div class="c-foot-text"><span>Source: NYC OMB Adopted Budget.</span></div></figcaption>'
        + '</figure>';
    }
    if (headcount.length) {
      html += '<figure class="chart-card c-lg" data-slug="' + esc(a.id) + '-headcount-by-fy">'
        + '<div class="c-head"><h2 class="c-title">Budgeted positions by fiscal year</h2>'
        + '<p class="c-deck">Full-time and FTE, an OMB plan rather than a count of staff.</p></div>'
        + '<div class="c-plot">' + fyBarsHtml(headcount, 'fy', 'total', fmtNum, 'var(--b-topic-transit-ink)') + '</div>'
        + '<figcaption class="c-foot"><div class="c-foot-text"><span>Source: NYC OMB.</span></div></figcaption>'
        + '</figure>';
    }
    if (payroll.length) {
      html += '<figure class="chart-card c-lg" data-slug="' + esc(a.id) + '-payroll-by-fy">'
        + '<div class="c-head"><h2 class="c-title">People paid by fiscal year</h2>'
        + '<p class="c-deck">Payroll records during the fiscal year, including part-time, seasonal, and people who left. Regular pay and overtime totals below.</p></div>'
        + '<div class="c-plot">'
        + '<p class="section-note" style="margin-bottom:4px">People paid</p>' + fyBarsHtml(payroll, 'fy', 'employees', fmtNum, 'var(--b-topic-cb-ink)')
        + '<p class="section-note" style="margin:10px 0 4px">Regular pay total</p>' + fyBarsHtml(payroll, 'fy', 'regular_gross_paid_sum', fmtMoney, 'var(--b-brown)')
        + '<p class="section-note" style="margin:10px 0 4px">Overtime paid total</p>' + fyBarsHtml(payroll, 'fy', 'ot_paid_sum', fmtMoney, 'var(--b-topic-budget-ink)') + '</div>'
        + '<figcaption class="c-foot"><div class="c-foot-text"><span>Source: NYC OPA Payroll.</span></div></figcaption>'
        + '</figure>';
    }
    html += '</div>';
    return html;
  }

  function section5Capital(cap) {
    var html = '<div class="section-head">Capital projects</div>';
    if (!cap || !cap.projects) {
      html += '<p class="section-note">No capital projects recorded for this agency.</p>';
      return html;
    }
    html += '<p class="section-sub">Planned capital commitments for projects this agency manages: ' + cap.projects.toLocaleString() + ' projects, ' + fmtMoney(cap.total_planned_commit) + ' total planned commitment.</p>';
    var rows = (cap.top || []).map(function (p) {
      return '<tr><td>' + esc(p.description) + '</td><td class="num">' + fmtMoney(p.totalplannedcommit) + '</td>'
        + '<td>' + esc(yearOf(p.mindate)) + '–' + esc(yearOf(p.maxdate)) + '</td></tr>';
    }).join('');
    html += '<div class="c-plot--scroll"><table class="data-table"><thead><tr><th>Description</th><th>Planned commitment</th><th>Start–end</th></tr></thead><tbody>' + rows + '</tbody></table></div>';
    html += '<p class="section-sub credit">Capital Projects Database, ' + esc(cap.version) + '.</p>';
    return html;
  }

  function section6Mmr(mmr) {
    var html = '<div class="section-head">Mayor\'s Management Report resources</div>';
    if (!mmr || !mmr.length) {
      html += '<p class="section-note">No Mayor\'s Management Report indicators recorded for this agency.</p>';
      return html;
    }
    var rows = mmr.map(function (m) {
      return '<tr><td>' + esc(m.indicator) + '</td><td class="num">' + esc(m.current_fy_projected_actual) + '</td>'
        + '<td class="num">' + esc(m.current_fy_authorized_budget) + '</td>'
        + '<td class="num">' + esc(m.next_fy_authorized_budget) + '</td><td>' + esc(m.trend) + '</td></tr>';
    }).join('');
    html += '<div class="c-plot--scroll"><table class="data-table"><thead><tr><th>Indicator</th><th>Current FY projected/actual</th><th>Current FY authorized</th><th>Next FY authorized</th><th>Trend</th></tr></thead><tbody>' + rows + '</tbody></table></div>';
    return html;
  }

  var PAGE_SIZE = 25;
  var lawsPage = 1;

  function section7Laws(laws) {
    var html = '<div class="section-head">Laws that name it</div>';
    if (!laws.length) {
      html += '<p class="section-note">No laws in the trackers name this agency.</p>';
      return html;
    }
    html += '<div class="c-plot--scroll"><table class="data-table" id="lawsTable"><thead><tr><th>Law</th><th>Title</th><th>Enacted</th><th>Duties</th><th>Powers</th></tr></thead><tbody id="lawsBody"></tbody></table></div>';
    html += '<nav class="pager" id="lawsPager"></nav>';
    return html;
  }

  function initPager(laws) {
    var body = document.getElementById('lawsBody');
    if (!body) return;
    lawsPage = 1;
    drawLawsPage(laws);
  }

  function drawLawsPage(laws) {
    var body = document.getElementById('lawsBody');
    var pages = Math.max(1, Math.ceil(laws.length / PAGE_SIZE));
    if (lawsPage > pages) lawsPage = pages;
    var start = (lawsPage - 1) * PAGE_SIZE;
    var slice = laws.slice(start, start + PAGE_SIZE);
    body.innerHTML = slice.map(function (l) {
      return '<tr><td><a href="/tools/legislation/implementation/law/?law=' + encodeURIComponent(l.matter_id) + '">' + esc(l.law) + '</a></td>'
        + '<td>' + esc(l.title) + '</td><td>' + esc(l.enacted) + '</td>'
        + '<td class="num">' + (l.duties || 0) + '</td><td class="num">' + (l.powers || 0) + '</td></tr>';
    }).join('');
    renderLawsPager(pages, laws.length, laws);
  }

  function renderLawsPager(pages, total, laws) {
    var el = document.getElementById('lawsPager');
    if (!el) return;
    if (pages < 2) { el.innerHTML = ''; return; }
    var want = {}; want[1] = 1; want[pages] = 1;
    for (var i = lawsPage - 2; i <= lawsPage + 2; i++) if (i >= 1 && i <= pages) want[i] = 1;
    var html = '<button class="pg-btn" data-page="' + (lawsPage - 1) + '"' + (lawsPage === 1 ? ' disabled' : '') + '>← Prev</button>';
    var last = 0;
    Object.keys(want).map(Number).sort(function (a, b) { return a - b; }).forEach(function (n) {
      if (last && n - last > 1) html += '<span class="pg-count">…</span>';
      html += '<button class="pg-btn pg-num' + (n === lawsPage ? ' is-current' : '') + '" data-page="' + n + '">' + n + '</button>';
      last = n;
    });
    html += '<button class="pg-btn" data-page="' + (lawsPage + 1) + '"' + (lawsPage === pages ? ' disabled' : '') + '>Next →</button>';
    html += '<span class="pg-count meta-parts"><span>' + total.toLocaleString() + ' laws</span><span>25 per page</span></span>';
    el.innerHTML = html;
    el.querySelectorAll('.pg-btn[data-page]').forEach(function (b) {
      b.addEventListener('click', function () {
        lawsPage = parseInt(b.getAttribute('data-page'), 10);
        drawLawsPage(laws);
        el.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
      });
    });
  }

  function section8Sponsors(sponsors) {
    var html = '<div class="section-head">Council members who legislate on it most</div>';
    if (!sponsors.length) {
      html += '<p class="section-note">No sponsor data recorded for this agency.</p>';
      return html;
    }
    var chips = sponsors.map(function (s, i) {
      return '<span class="sponsor-chip" data-sponsor-idx="' + i + '">' + esc(s.sponsor) + '<span class="n">' + s.laws + ' law' + (s.laws === 1 ? '' : 's') + '</span></span>';
    }).join('');
    html += '<div class="sponsor-list" id="sponsorList">' + chips + '</div>';
    return html;
  }

  function resolveSponsorLinks(sponsors, kept) {
    var list = document.getElementById('sponsorList');
    if (!list || !sponsors.length) return Promise.resolve();
    var direct = sponsors.map(function (s) { return s.member_id || null; });
    if (direct.every(function (id) { return id; })) {
      sponsors.forEach(function (s, i) {
        var chip = list.querySelector('[data-sponsor-idx="' + i + '"]');
        if (chip) {
          chip.innerHTML = '<a href="/tools/legislation/council-members/?member=' + encodeURIComponent(s.member_id) + '">' + esc(s.sponsor) + '</a><span class="n">' + s.laws + ' law' + (s.laws === 1 ? '' : 's') + '</span>';
        }
      });
      return Promise.resolve();
    }
    return fetchMembers().then(function (md) {
      sponsors.forEach(function (s, i) {
        var chip = list.querySelector('[data-sponsor-idx="' + i + '"]');
        if (!chip) return;
        if (s.member_id) {
          chip.innerHTML = '<a href="/tools/legislation/council-members/?member=' + encodeURIComponent(s.member_id) + '">' + esc(s.sponsor) + '</a><span class="n">' + s.laws + ' law' + (s.laws === 1 ? '' : 's') + '</span>';
          return;
        }
        var last = String(s.sponsor).trim().split(/\s+/).pop().replace(/[.,]/g, '').toLowerCase();
        var matches = (md.members || []).filter(function (m) { return (m.last_name || '').toLowerCase() === last; });
        if (matches.length === 1) {
          chip.innerHTML = '<a href="/tools/legislation/council-members/?member=' + encodeURIComponent(matches[0].id) + '">' + esc(s.sponsor) + '</a><span class="n">' + s.laws + ' law' + (s.laws === 1 ? '' : 's') + '</span>';
        }
      });
    }).catch(function () {
      if (kept) document.getElementById('sponsorSection').innerHTML = kept;
    });
  }

  function footnotesHtml() {
    var sources = (DATA && DATA.sources) || {};
    var lines = [];
    Object.keys(sources).forEach(function (key) {
      var s = sources[key];
      var bits = [key === 'obligations' ? 'duties' : key.replace(/_/g, ' ')];
      if (s.publisher) bits.push(s.publisher);
      if (s.id) bits.push('dataset ' + s.id);
      if (s.latest_fiscal_year) bits.push('latest FY ' + s.latest_fiscal_year);
      lines.push(bits.join(', '));
    });
    return '<div class="footnotes">'
      + '<p><strong>What this page joins:</strong> every agency, office, and board named in the Fiscal Impacts, Duties, or Powers trackers, plus every agency with an adopted City budget, joined by agency name to the city\'s own budget, headcount, payroll, capital, and Mayor\'s Management Report data. Agency descriptions and leaders come from the NYC Government Bodies Explorer data.</p>'
      + '<p class="meta-parts"><strong>Datasets:</strong>' + lines.map(function (l) { return '<span>' + esc(l) + '</span>'; }).join('') + '</p>'
      + '<p><strong>Sponsor matching:</strong> every sponsor is matched to <a href="/tools/legislation/council-members/">council members</a> by full name, then by last name when the full name does not match, and linked only when exactly one member matches.</p>'
      + '</div>';
  }
})();
