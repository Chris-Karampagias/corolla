"""Notices on every page, like the phone notifications of Toyota's app: the
Βοηθός is writing an answer or has written it, a command waits for the car
or the car answered. They come from the database, so leaving a page loses
nothing; while something is still on its way they ask again every few
seconds. An answer stays until you close it or open the page that shows it.
"""

from dataclasses import dataclass, field
from datetime import timedelta

from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from .models import AssistantTurn, RemoteCommand

POLL_S = 4
RECENT = timedelta(minutes=30)  # older commands are left to the history on Έλεγχος
# Pages that show these themselves.
ASSISTANT_PAGES = {"assistant"}
COMMAND_PAGES = {"home", "control"}


@dataclass
class Notice:
    text: str
    url: str
    tone: str  # "busy", "good" or "bad"
    dismiss: str = ""  # "assistant:12", "command:7"


@dataclass
class Board:
    page: str = ""
    items: list = field(default_factory=list)

    @property
    def busy(self) -> bool:
        return any(n.tone == "busy" for n in self.items)


def board(request, page: str | None = None) -> Board:
    if page is None:
        match = getattr(request, "resolver_match", None)
        page = (match.url_name or "") if match else ""
    out = Board(page)
    if not request.user.is_authenticated:
        return out
    if page not in ASSISTANT_PAGES:
        out.items += _assistant(request)
    if page not in COMMAND_PAGES:
        out.items += _commands()
    return out


def _assistant(request) -> list[Notice]:
    from .views_assistant import conversation_key, expire

    key = conversation_key(request, create=False)
    if not key:
        return []
    turns = list(AssistantTurn.objects.filter(conversation=key).filter(
        Q(state=AssistantTurn.State.PENDING) | Q(seen=False)))
    expire(turns)
    url = reverse("assistant")
    items = []
    for turn in turns:
        if turn.state == AssistantTurn.State.PENDING:
            items.append(Notice("Ο Βοηθός γράφει την απάντηση…", url, "busy"))
        elif turn.state == AssistantTurn.State.DONE:
            items.append(Notice("Η απάντηση του Βοηθού είναι έτοιμη.", url, "good", f"assistant:{turn.pk}"))
        else:
            items.append(Notice("Ο Βοηθός δεν μπόρεσε να απαντήσει.", url, "bad", f"assistant:{turn.pk}"))
    return items


def _commands() -> list[Notice]:
    from . import command_answers as answers

    records = RemoteCommand.objects.filter(
        accepted=True, sent_at__gte=timezone.now() - RECENT,
    ).filter(Q(following=True) | Q(answer__isnull=False, answer_seen=False)).select_related("answer")
    url = reverse("control")
    items = []
    for record in records.order_by("sent_at"):
        label = record.get_kind_display()
        if record.answer_id and not record.answer_seen:
            tone = "bad" if record.answer_ok is False else "good"
            items.append(Notice(f"{label}: {record.answer_text}", url, tone, f"command:{record.pk}"))
        elif answers.following(record):
            items.append(Notice(f"{label}: περιμένω την απάντηση του αυτοκινήτου…", url, "busy"))
    return items


@login_required
def notices(request):
    """The notices again, while something is on its way."""
    return render(request, "garage/_notices.html", {"app_notices": board(request, request.GET.get("page", ""))})


@login_required
@require_POST
def dismiss(request):
    kind, _, pk = request.POST.get("what", "").partition(":")
    if pk.isdigit():
        if kind == "assistant":
            from .views_assistant import conversation_key

            AssistantTurn.objects.filter(
                pk=pk, conversation=conversation_key(request, create=False) or "-").update(seen=True)
        elif kind == "command":
            RemoteCommand.objects.filter(pk=pk).update(answer_seen=True)
    return HttpResponse("")
