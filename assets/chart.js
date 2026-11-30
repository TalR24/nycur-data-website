/* ==========================================================================
   NYCuriosity chart system — shared behaviour
   --------------------------------------------------------------------------
   Pairs with /assets/chart.css. Load with:
     <script defer src="/assets/chart.js"></script>

   Provides:
     - the NYCuriosity sub-logo, injected into every .c-foot
     - PNG capture of a .chart-card (canvas-safe)
     - the embed modal
     - the canonical number formatters
     - the sequential and diverging palettes as arrays

   Everything lives inside an IIFE. Only the handlers that inline onclick
   attributes need are attached to window, and none of them shadow a
   restricted window global (top, name, length, origin, status, parent...),
   which silently kills an entire script when it happens at top level.
   ========================================================================== */

(function () {
  'use strict';

  /* ---- palettes -------------------------------------------------------- */

  /* Must stay identical to the --c-seq-* / --c-div-* / --c-cat-* tokens in
     chart.css. These are the same scales, in the one place JS needs them. */
  var SEQ = ['#652606', '#7A3009', '#953C0D', '#B24B12', '#D05B18', '#E3702A',
             '#E58950', '#E7A275', '#ECBB9A', '#F1D4BE', '#F8ECE2'];
  var DIVERGING = ['#773903', '#A54D12', '#E48B58', '#FAF6F1', '#90BFD5', '#459CC4', '#226287'];
  var CATEGORICAL = ['#F26522', '#89C4E1', '#A44D00', '#E84C8A'];
  var RESIDUAL = '#9A8B7A';
  var SEQ_INK_DARK = '#1A1208';

  /* Sample n evenly spaced colours from the sequential ramp, darkest first. */
  function seqRamp(n) {
    if (n <= 1) return [SEQ[3]];
    var out = [];
    for (var i = 0; i < n; i++) {
      out.push(SEQ[Math.round(i * (SEQ.length - 1) / (n - 1))]);
    }
    return out;
  }

  /* White reads on the dark half of the ramp only. Past the midpoint the
     contrast drops below 3:1, so the label flips to navy. */
  function seqLabelInk(index, n) {
    var pos = n <= 1 ? 0 : index / (n - 1);
    /* White holds 4.5:1 through step 4 of the tangerine ramp; ink takes over
       at step 5. The old 0.42 cutoff let white run one step too far. */
    return pos <= 0.32 ? '#ffffff' : SEQ_INK_DARK;
  }

  /* ---- number formatting ----------------------------------------------- */

  function fmtCompactUSD(v) {
    if (v >= 1e9) return '$' + (v / 1e9).toFixed(1).replace(/\.0$/, '') + 'B';
    if (v >= 1e6) return '$' + (v / 1e6).toFixed(1).replace(/\.0$/, '') + 'M';
    if (v >= 1e3) return '$' + Math.round(v / 1e3) + 'K';
    return '$' + v.toLocaleString('en-US');
  }
  function fmtUSD(v) { return '$' + Math.round(v).toLocaleString('en-US'); }
  function fmtNum(v) { return v.toLocaleString('en-US'); }
  function fmtPct(v, dp) { return v.toFixed(dp === undefined ? 1 : dp) + '%'; }

  /* ---- wordmark -------------------------------------------------------- */

  /* The delivered NYCURIOSITY{}DATA sub-logo (black, for a light ground). Same-origin
     <img>, so the PNG export inlines it as a data URL. Height 14px, clear space
     comes from the footer padding. */
  function markup() {
    return '<img class="c-mark-img" src="/assets/brand/SubLogo_B.svg" alt="" width="160" height="14" decoding="async">';
  }

  /* Every chart footer carries the wordmark, so an exported PNG stays
     identifiable once it is off the site. */
  function injectMarks(root) {
    var feet = (root || document).querySelectorAll('.c-foot');
    for (var i = 0; i < feet.length; i++) {
      if (feet[i].querySelector('.c-mark')) continue;
      var mark = document.createElement('div');
      mark.className = 'c-mark';
      mark.setAttribute('aria-label', 'NYCuriosity');
      mark.innerHTML = markup();
      feet[i].appendChild(mark);
    }
  }

  /* ---- bar rows -------------------------------------------------------- */

  /* A value label sits inside its bar unless the bar is too short to hold it,
     in which case it moves outside and switches to dark ink. */
  function placeBarValues(root) {
    var rows = (root || document).querySelectorAll('.c-bar-row');
    for (var i = 0; i < rows.length; i++) {
      var fill = rows[i].querySelector('.c-bar-fill');
      var inval = rows[i].querySelector('.c-bar-inval');
      if (!fill || !inval) continue;
      if (fill.getBoundingClientRect().width < inval.scrollWidth + 22) {
        // Sit the label past the end of the bar, on the track, so dark text
        // never lands on the fill colour.
        inval.style.color = SEQ_INK_DARK;
        inval.style.paddingRight = '0';
        inval.style.paddingLeft = '8px';
        inval.style.position = 'absolute';
        inval.style.left = '100%';
        fill.style.position = 'relative';
        fill.style.overflow = 'visible';
      }
    }
  }

  /* ---- PNG capture ----------------------------------------------------- */

  /* A cloned <canvas> exports blank, so each one is swapped for a static
     snapshot for the duration of the capture and restored afterwards. */
  function captureNode(node, background) {
    var canvases = node.querySelectorAll('canvas');
    var swapped = [];
    for (var i = 0; i < canvases.length; i++) {
      var c = canvases[i];
      try {
        var img = new Image();
        img.src = c.toDataURL('image/png');
        img.width = c.clientWidth;
        img.height = c.clientHeight;
        img.style.width = c.clientWidth + 'px';
        img.style.height = c.clientHeight + 'px';
        c.parentNode.insertBefore(img, c);
        c.style.display = 'none';
        swapped.push({ canvas: c, img: img });
      } catch (e) { /* tainted canvas: fall through and capture as-is */ }
    }
    return window.htmlToImage
      .toPng(node, { backgroundColor: background || '#ffffff', pixelRatio: 2 })
      .then(function (url) { restore(swapped); return url; })
      .catch(function (err) { restore(swapped); throw err; });
  }

  function restore(swapped) {
    for (var i = 0; i < swapped.length; i++) {
      swapped[i].canvas.style.display = '';
      if (swapped[i].img.parentNode) swapped[i].img.parentNode.removeChild(swapped[i].img);
    }
  }

  /* Captures the .chart-card the button belongs to. Falls back to the first
     card on the page, then to the legacy #chart-box, so a half-migrated page
     keeps working. */
  function resolveCard(btn) {
    if (btn) {
      var scope = btn.closest ? btn.closest('.c-actions') : null;
      if (scope && scope.dataset && scope.dataset.target) {
        var byId = document.getElementById(scope.dataset.target);
        if (byId) return byId;
      }
      if (scope && scope.nextElementSibling &&
          scope.nextElementSibling.classList.contains('chart-card')) {
        return scope.nextElementSibling;
      }
    }
    return document.querySelector('.chart-card') || document.getElementById('chart-box');
  }

  function downloadChart(btn, filename) {
    var card = resolveCard(btn);
    if (!card) return;
    var slug = filename || card.getAttribute('data-slug') || 'nycuriosity-chart';
    if (slug.slice(-4) !== '.png') slug += '.png';
    var orig = btn ? btn.innerHTML : '';
    if (btn) { btn.innerHTML = '⏳ Capturing…'; btn.disabled = true; }
    captureNode(card, '#ffffff')
      .then(function (url) {
        var a = document.createElement('a');
        a.download = slug;
        a.href = url;
        a.click();
      })
      .catch(function (err) { console.error('Chart capture failed:', err); })
      .then(function () { if (btn) { btn.innerHTML = orig; btn.disabled = false; } });
  }

  /* ---- embed modal ----------------------------------------------------- */

  function embedHeight() {
    var card = document.querySelector('.chart-card') || document.getElementById('chart-box');
    if (!card) return 720;
    /* Card height plus the hero and footnotes the iframe also shows, rounded
       up so the embed never needs an inner scrollbar. */
    return Math.ceil((card.getBoundingClientRect().height + 420) / 20) * 20;
  }

  function showEmbed() {
    var box = document.getElementById('embedModal');
    var field = document.getElementById('embedCode');
    if (!box || !field) return;
    var url = window.location.origin + window.location.pathname;
    field.value = '<iframe src="' + url + '" width="900" height="' + embedHeight() +
      '" frameborder="0" style="border:1px solid #E7DDCE; border-radius:var(--b-radius-sm);" loading="lazy"></iframe>';
    box.style.display = 'flex';
  }
  function closeEmbed() {
    var box = document.getElementById('embedModal');
    if (box) box.style.display = 'none';
  }
  /* Pages label this button differently ("Copy code", "Copy"), so restore
     whatever the button actually said rather than assuming. Accepts the
     clicked element so a page with its own button class still gets the
     confirmation state. */
  function copyEmbed(btn) {
    var field = document.getElementById('embedCode');
    if (!field) return;
    field.select();
    var target = (btn && btn.tagName === 'BUTTON') ? btn
      : document.querySelector('.embed-copy-btn') || document.getElementById('copyBtn');
    var label = target ? target.textContent : null;
    navigator.clipboard.writeText(field.value).then(function () {
      if (!target) return;
      target.textContent = '✓ Copied!';
      setTimeout(function () { target.textContent = label; }, 2000);
    });
  }

  /* ---- Chart.js defaults ----------------------------------------------- */

  function applyChartDefaults() {
    if (!window.Chart) return;
    var d = window.Chart.defaults;
    d.font.family = "'Inter', system-ui, sans-serif";
    d.font.size = 12;
    d.color = '#4A3B2C';
    d.borderColor = '#E7DDCE';
    d.plugins.legend.position = 'bottom';
    d.plugins.legend.labels.boxWidth = 12;
    d.plugins.legend.labels.font = { family: "'Inter', system-ui, sans-serif", size: 12 };
    d.plugins.tooltip.backgroundColor = '#1A1208';
    d.plugins.tooltip.titleFont = { family: "'JetBrains Mono', ui-monospace, monospace", size: 12, weight: '700' };
    d.plugins.tooltip.bodyFont = { family: "'JetBrains Mono', ui-monospace, monospace", size: 11 };
    d.plugins.tooltip.padding = 12;
    d.plugins.tooltip.cornerRadius = 8;
    d.datasets.bar.borderRadius = 2;
    d.datasets.bar.borderSkipped = false;
    d.elements.line.tension = 0;
    d.elements.line.borderWidth = 2.5;
    d.elements.point.radius = 3.5;
    d.scale.grid.color = '#E7DDCE';
    d.scale.ticks.font = { family: "'JetBrains Mono', ui-monospace, monospace", size: 11 };
    d.scale.ticks.color = '#6B5B4A';
  }

  /* ---- boot ------------------------------------------------------------ */

  /* Scroll cue for .c-plot--scroll. When a plot is wider than its box, add a
     one-word utility hint above it and an edge fade (classes c-fade-l /
     c-fade-r, styled in chart.css) that tracks the scroll position. */
  function updateScrollCue(el) {
    var over = el.scrollWidth > el.clientWidth + 2;
    var hint = el.previousElementSibling;
    var hasHint = hint && hint.classList && hint.classList.contains('c-scroll-hint');
    if (over && !hasHint) {
      hint = document.createElement('div');
      hint.className = 'c-scroll-hint';
      hint.setAttribute('aria-hidden', 'true');
      hint.textContent = 'Scroll →';
      el.parentNode.insertBefore(hint, el);
      hasHint = true;
    }
    if (hasHint) hint.hidden = !over;
    var max = el.scrollWidth - el.clientWidth;
    el.classList.toggle('c-fade-r', over && el.scrollLeft < max - 2);
    el.classList.toggle('c-fade-l', over && el.scrollLeft > 2);
  }
  function initScrollCues() {
    var els = document.querySelectorAll('.c-plot--scroll');
    for (var i = 0; i < els.length; i++) {
      var el = els[i];
      if (!el.__cue) {
        el.__cue = true;
        el.addEventListener('scroll', (function (n) {
          return function () { updateScrollCue(n); };
        })(el), { passive: true });
      }
      updateScrollCue(el);
    }
  }
  var cueTimer = null;
  function queueScrollCues() {
    clearTimeout(cueTimer);
    cueTimer = setTimeout(initScrollCues, 120);
  }

  function boot() {
    injectMarks(document);
    applyChartDefaults();
    var emb = document.getElementById('embedCode');
    if (emb && !emb.getAttribute('aria-label')) emb.setAttribute('aria-label', 'Embed code');
    initScrollCues();
    window.addEventListener('resize', queueScrollCues);
    window.addEventListener('load', queueScrollCues);
    if (window.MutationObserver) {
      new MutationObserver(queueScrollCues).observe(document.body, { childList: true, subtree: true });
    }
    /* Bars animate in, so measure after the transition has settled. */
    setTimeout(function () { placeBarValues(document); }, 1100);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }

  /* ---- public surface -------------------------------------------------- */

  window.NYCChart = {
    SEQ: SEQ,
    DIVERGING: DIVERGING,
    CATEGORICAL: CATEGORICAL,
    RESIDUAL: RESIDUAL,
    seqRamp: seqRamp,
    seqLabelInk: seqLabelInk,
    fmtUSD: fmtUSD,
    fmtCompactUSD: fmtCompactUSD,
    fmtNum: fmtNum,
    fmtPct: fmtPct,
    captureNode: captureNode,
    injectMarks: injectMarks,
    placeBarValues: placeBarValues
  };

  /* Inline onclick handlers on existing pages call these by bare name. */
  window.downloadChart = downloadChart;
  window.showEmbed = showEmbed;
  window.closeEmbed = closeEmbed;
  window.copyEmbed = copyEmbed;
})();
