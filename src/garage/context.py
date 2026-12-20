SECTIONS = {
    "home": "home",
    "stats": "stats",
    "service": "services",
    "services": "services",
    "reminders": "reminders",
    "rule": "reminders",
    "climate": "climate",
}


def nav(request):
    """The sidebar section of the current page, from its URL name."""
    match = getattr(request, "resolver_match", None)
    name = (match.url_name or "") if match else ""
    return {"nav": SECTIONS.get(name.split("-")[0], "")}
