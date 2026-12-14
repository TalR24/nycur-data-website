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
  // same two patterns as pipeline/build_law_links.py (CITE, CITE_AFTER); a test keeps them identical
  var CITE = /(?:NYC|N\.Y\.C\.|New York City) (Admin\. Code|Administrative Code|Charter) §\s*([0-9][0-9A-Za-z.\-]*?)(?=\(|\s|$|,|;)/;
  var CITE_AFTER = /§\s*([0-9][0-9A-Za-z.\-]*?)(?=\(|\s|$|,|;)[^§]*? of the (?:New York City|NYC|N\.Y\.C\.) (Charter|Administrative Code)/;
  var BOOK = { 'Admin. Code': 'admin-code', 'Administrative Code': 'admin-code', 'Charter': 'charter' };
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
    var s = String(citation).trim(), book, num;
    var m = CITE.exec(s);
    if (m) { book = m[1]; num = m[2]; }
    else {
      m = CITE_AFTER.exec(s);
      if (!m) return null;
      num = m[1]; book = m[2];
    }
    num = num.replace(/[.\-]+$/, '').toLowerCase();
    if (!/^[0-9a-z][0-9a-z.\-]*$/.test(num)) return null;
    var key = BOOK[book] + '/' + num;
    return known[key] ? base + '/' + BOOK[book] + '/sections/' + num : null;
  }

  function cite(citation, esc) {
    var text = esc(citation || '');
    var url = href(citation);
    return url
      ? '<a class="law-link" href="' + url + '" target="_blank" rel="noopener" title="Read this section on BetaNYC’s Law Reader">' + text + '</a>'
      : text;
  }

  // one rule, kept here so every tracker page styles the link the same way: the citation keeps
  // the colour of the text around it with an underline in that same colour (an underline in
  // --border was 1.25:1 on cream and read as plain text, audit Dec 14 2026), and takes the page
  // link colour on hover and focus. "html a.law-link.law-link" outranks page rules such as
  // agency-workload's ".obl-item .o-law a", which had turned it into a second law-title link.
  var st = document.createElement('style');
  st.textContent = 'html a.law-link.law-link{color:inherit;text-decoration:underline;text-decoration-color:currentColor;'
    + 'text-decoration-thickness:1px;text-underline-offset:2px}'
    + 'html a.law-link.law-link:hover,html a.law-link.law-link:focus-visible{color:var(--blue)}'
    + 'html a.law-link.law-link:focus-visible{outline:2px solid var(--blue);outline-offset:2px;border-radius:2px}';
  document.head.appendChild(st);

  window.LawLinks = { load: load, href: href, cite: cite };
})();
