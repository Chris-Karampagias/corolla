from .fuel import area_label

SECTIONS = {
    "home": "home",
    "trips": "trips",
    "trip": "trips",
    "stats": "stats",
    "services": "care",
    "service": "care",
    "document": "papers",
    "documents": "papers",
    "reminders": "reminders",
    "rule": "reminders",
    "recipient": "settings",
    "test": "settings",
    "climate": "control",
    "control": "control",
    "command": "control",
    "panel": "control",
    "settings": "settings",
    "assistant": "assistant",
}


def nav(request):
    """The navigation section of the current page, from its URL name."""
    match = getattr(request, "resolver_match", None)
    name = (match.url_name or "") if match else ""
    return {"nav": SECTIONS.get(name, SECTIONS.get(name.split("-")[0], "")), "fuel_area": area_label()}


def notices(request):
    """The notices of every page (garage.views_notices), read only when a
    page shows them."""
    from django.utils.functional import SimpleLazyObject

    from .views_notices import board

    return {"app_notices": SimpleLazyObject(lambda: board(request))}
