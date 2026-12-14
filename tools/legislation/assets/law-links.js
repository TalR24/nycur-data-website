/* Law Reader links for code citations on the NYC Council trackers.
 * "NYC Admin. Code § 21-955(j)" links to https://law.beta.nyc/admin-code/sections/21-955,
 * BetaNYC's free reader of the Charter and Administrative Code, but only when
 * data/law_links.json (built by pipeline/build_law_links.py) lists that section.
 * Anything else, including "Section 2 of the local law", stays plain text.
 *
 *   LawLinks.load('../data/law_links.json')   -> Promise, never rejects
 *   LawLinks.cite(citation, esc)              -> escaped HTML, linked when known
 */
(function () {
  var CITE = /^NYC (Admin\. Code|Charter) §\s*([0-9][0-9A-Za-z.\-]*?)(?=\(|\s|$|,|;)/;
  var BOOK = { 'Admin. Code': 'admin-code', 'Charter': 'charter' };
  var known = null, base = 'https://law.beta.nyc';

  function load(url) {
    return fetch(url)
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) {
        if (!d || !d.sections) return;
        base = d.base_url || base;
        known = {};
        Object.keys(d.sections).forEach(function (b) {
          (d.sections[b] || []).forEach(function (n) { known[b + '/' + n] = true; });
        });
      })
      .catch(function () { known = null; });
  }

  function href(citation) {
    if (!known || !citation) return null;
    var m = CITE.exec(String(citation).trim());
    if (!m) return null;
    var num = m[2].replace(/[.\-]+$/, '').toLowerCase();
    var key = BOOK[m[1]] + '/' + num;
    return known[key] ? base + '/' + BOOK[m[1]] + '/sections/' + num : null;
  }

  function cite(citation, esc) {
    var text = esc(citation || '');
    var url = href(citation);
    return url
      ? '<a class="law-link" href="' + url + '" target="_blank" rel="noopener" title="Read this section on BetaNYC’s Law Reader">' + text + '</a>'
      : text;
  }

  // one rule, kept here so every tracker page styles the link the same way:
  // the citation keeps its muted colour, gains an underline, and takes the page link colour on hover
  var st = document.createElement('style');
  st.textContent = '.law-link{color:inherit;text-decoration:underline;text-decoration-color:var(--border);text-underline-offset:2px}'
    + '.law-link:hover,.law-link:focus-visible{color:var(--blue);text-decoration-color:currentColor}';
  document.head.appendChild(st);

  window.LawLinks = { load: load, href: href, cite: cite };
})();
