from django import template

register = template.Library()


@register.filter
def absolute(value):
    try:
        return abs(value)
    except TypeError:
        return value


COMMAND_ICONS = {
    "lock": "lock",
    "unlock": "unlock",
    "trunk-lock": "trunk",
    "trunk-unlock": "trunk",
    "hazard-on": "hazard",
    "hazard-off": "hazard",
    "buzzer": "volume",
    "find": "pin",
    "climate-start": "fan",
    "climate-stop": "stop",
}
SERVICE_ICONS = {
    "service": "wrench",
    "oil_change": "drop",
    "check": "list",
    "kteo": "shield",
    "repair": "wrench",
    "tires": "tyre",
    "parts": "box",
    "care": "sparkles",
    "purchase": "car",
    "delivery": "car",
}


@register.filter
def command_icon(kind):
    """The icon of a remote command (RemoteCommand.Kind)."""
    return COMMAND_ICONS.get(kind, "car")


@register.filter
def service_icon(kind):
    """The icon of a service record's kind, or of what a rule counts from."""
    return SERVICE_ICONS.get(kind, "file")


@register.filter
def duration(seconds):
    """1 ώ 05′ or 23′."""
    if seconds is None:
        return "—"
    minutes = round(seconds / 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours} ώ {minutes:02d}′" if hours else f"{minutes}′"


@register.simple_tag(takes_context=True)
def query(context, **changes):
    """The current query string with some parameters changed (None removes)."""
    params = context["request"].GET.copy()
    for key, value in changes.items():
        if value is None or value == "":
            params.pop(key, None)
        else:
            params[key] = value
    return params.urlencode()


@register.simple_tag
def hybrid_split(ev, km):
    """Electric and engine shares of a distance, in percent and km."""
    km = km or 0
    ev = min(ev or 0, km)
    if not km:
        return {"km": 0, "ev": 0, "engine": 0, "ev_pct": 0, "engine_pct": 0}
    ev_pct = ev / km * 100
    return {"km": km, "ev": ev, "engine": km - ev, "ev_pct": ev_pct, "engine_pct": 100 - ev_pct}
