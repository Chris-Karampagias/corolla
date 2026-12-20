"""The search pop-up's results (garage.search)."""

from django.contrib.auth.decorators import login_required
from django.shortcuts import render

from . import search as finder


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
    })
