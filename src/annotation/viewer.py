"""Page navigation for docling-eval's gold visualizations, which show a document's pages as one long scroll.

Each ``<hash>_layout.html`` gets a bar to show one page at a time: type the page, or step with the buttons or the
left and right arrow keys; the page is kept in the URL (``#3``). The bar also shows the ``annotation where`` command
that links the page in CVAT, to copy.
"""

from __future__ import annotations

from pathlib import Path

MARK = '<!-- annotation: page navigation -->'

NAVIGATION = (
    MARK
    + """
<style>
#nav { position: sticky; top: 0; z-index: 1; display: flex; gap: 8px; align-items: center;
       padding: 8px; background: White; border-bottom: 1px solid Gray; }
#nav input { width: 4em; }
#nav code { margin-left: auto; user-select: all; }
</style>
<div id="nav">
  <button id="nav-prev" title="previous page (left arrow)">&larr;</button>
  Page <input id="nav-page" type="number" min="1"> of <span id="nav-count"></span>
  <button id="nav-next" title="next page (right arrow)">&rarr;</button>
  <code id="nav-where" title="the CVAT link of this page"></code>
</div>
<script>
document.addEventListener('DOMContentLoaded', () => {
  const rows = [...document.querySelectorAll('body > table > tbody > tr')];  // a row per page, in page order
  const input = document.getElementById('nav-page');
  const show = (page) => {
    page = Math.min(Math.max(page || 1, 1), rows.length);
    rows.forEach((row, index) => { row.style.display = index === page - 1 ? '' : 'none'; });
    input.value = page;
    document.getElementById('nav-where').textContent = `annotation where DOCUMENT --page ${page}`;
    history.replaceState(null, '', `#${page}`);
    window.scrollTo(0, 0);
  };
  document.getElementById('nav-count').textContent = rows.length;
  document.getElementById('nav-prev').onclick = () => show(+input.value - 1);
  document.getElementById('nav-next').onclick = () => show(+input.value + 1);
  input.onchange = () => show(+input.value);
  document.addEventListener('keydown', (event) => {
    if (event.target === input) return;
    if (event.key === 'ArrowLeft') show(+input.value - 1);
    if (event.key === 'ArrowRight') show(+input.value + 1);
  });
  show(+location.hash.slice(1));
});
</script>
"""
)


def paginate(directory: Path) -> int:
    """Add the page navigation to each visualization in ``directory`` that lacks it; returns how many it changed."""
    changed = 0
    for path in sorted(directory.glob('*_layout.html')):
        html = path.read_text(encoding='utf-8')
        if MARK in html or '<body>' not in html:
            continue
        document = path.name.removesuffix('_layout.html')[:12]  # a prefix is enough for `annotation where`
        path.write_text(html.replace('<body>', '<body>\n' + NAVIGATION.replace('DOCUMENT', document), 1), 'utf-8')
        changed += 1
    return changed
