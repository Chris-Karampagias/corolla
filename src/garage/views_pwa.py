"""Installable app: the manifest, the service worker and the offline page."""

import hashlib
import json

from django.http import HttpResponse
from django.shortcuts import render
from django.templatetags.static import static
from django.views.decorators.cache import cache_control

THEME_LIGHT = "#f2f4f7"
THEME_DARK = "#12171d"


@cache_control(max_age=3600)
def manifest(request):
    data = {
        "name": "Corolla Hybrid",
        "short_name": "Corolla",
        "description": "Το αυτοκίνητο: θέση, διαδρομές, service και κλιματισμός.",
        "lang": "el",
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "background_color": THEME_LIGHT,
        "theme_color": THEME_LIGHT,
        "icons": [
            {"src": static("pwa/icon-192.png"), "sizes": "192x192", "type": "image/png"},
            {"src": static("pwa/icon-512.png"), "sizes": "512x512", "type": "image/png"},
            {"src": static("pwa/icon-maskable-512.png"), "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        ],
        "shortcuts": [
            {"name": "Διαδρομές", "url": "/trips/"},
            {"name": "Κλιματισμός", "url": "/climate/"},
        ],
    }
    return HttpResponse(json.dumps(data, ensure_ascii=False), content_type="application/manifest+json")


@cache_control(no_cache=True)
def service_worker(request):
    shell = [static("css/app.css"), static("js/app.js"), static("vendor/htmx.min.js"),
             static("vendor/alpine.min.js"), static("vendor/basecoat.min.js"),
             static("fonts/commissioner-greek.woff2"), static("fonts/commissioner-latin.woff2"),
             static("pwa/icon-192.png")]
    # In production the static names carry a hash: a new build is a new cache.
    version = hashlib.sha1("".join(shell).encode()).hexdigest()[:10]
    response = render(
        request, "pwa/sw.js", {"shell": shell, "version": version},
        content_type="application/javascript",
    )
    response["Service-Worker-Allowed"] = "/"
    return response


def offline(request):
    return render(request, "pwa/offline.html")
