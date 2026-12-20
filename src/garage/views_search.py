"""The search pop-up's results (garage.search)."""

from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.utils.html import escape
from django.utils.http import urlencode

from . import search as finder
from . import semantic


@login_required
def search(request):
    query = request.GET.get("q", "").strip()
    groups = finder.run(query)
    count = 0
    for group in groups:
        for item in group["items"]:
            item.index = count
            count += 1
    return render(request, "garage/_search_results.html", {
        "query": query,
        "groups": groups,
        "count": count,
        "typed": len(finder.fold(query).strip()) >= finder.MIN_LENGTH,
        # «Σχετικά» comes in a second request, so the keyword results show at once.
        "related": (
            urlencode({"q": query, "start": count})
            if semantic.enabled() and len(query) >= semantic.MIN_LENGTH else ""
        ),
    })


@login_required
def related(request):
    """The search pop-up's «Σχετικά»: what the query means (garage.semantic)."""
    query = request.GET.get("q", "").strip()[:200]
    try:
        start = max(0, int(request.GET.get("start", 0)))
    except ValueError:
        start = 0
    shown = {item.url for group in finder.run(query) for item in group["items"]}
    items = semantic.related(query, shown)
    for i, item in enumerate(items):
        item.index = start + i
        item.title_html = escape(item.title)
    return render(request, "garage/_search_related.html", {"items": items})
