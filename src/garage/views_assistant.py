"""The Βοηθός page (garage.assistant).

Each question is an AssistantTurn. A thread writes its answer, so leaving the
page does not cut it: the pending answer asks for itself every 2 seconds, the
page shows it when you come back, and other pages say when it is ready
(garage.notices). A conversation is one browser session's; its key is kept
in the session.
"""

import logging
import threading
import uuid
from datetime import timedelta

from django.contrib.auth.decorators import login_required
from django.db import connection, transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import assistant, semantic
from .models import AssistantTurn

log = logging.getLogger(__name__)
SESSION_KEY = "assistant_conversation"
OLD_SESSION_KEY = "assistant"  # the conversation as it was kept before, in the session
KEEP_TURNS = 12  # earlier questions and answers given to the model
POLL_S = 2
# A pending answer older than this was cut (the server restarted).
STALE = timedelta(minutes=5)
FAILED = "Δεν μπόρεσα να απαντήσω αυτή τη φορά: το Workers AI δεν απάντησε σωστά. Δοκίμασε ξανά σε λίγο."
CUT = "Η απάντηση διακόπηκε (ο server ξεκίνησε ξανά). Ρώτα ξανά."


def conversation_key(request, create=True) -> str | None:
    key = request.session.get(SESSION_KEY)
    if not key and create:
        key = request.session[SESSION_KEY] = uuid.uuid4().hex
        _import_old(request, key)
    return key


def _import_old(request, key):
    """The conversation the session held before answers were kept in the database."""
    old = request.session.pop(OLD_SESSION_KEY, None) or []
    for question, answer in zip(old[::2], old[1::2]):
        if question.get("role") == "user" and answer.get("role") == "assistant":
            AssistantTurn.objects.create(
                conversation=key, user=request.user, question=question["content"], answer=answer["content"],
                state=AssistantTurn.State.DONE, seen=True, answered_at=timezone.now(),
            )


def expire(turns):
    """Marks answers that were cut by a restart as failed."""
    now = timezone.now()
    for turn in turns:
        if turn.state == AssistantTurn.State.PENDING and turn.asked_at < now - STALE:
            turn.state, turn.answer, turn.answered_at = AssistantTurn.State.FAILED, CUT, now
            AssistantTurn.objects.filter(pk=turn.pk, state=AssistantTurn.State.PENDING).update(
                state=turn.state, answer=turn.answer, answered_at=now,
            )


def _history(turn) -> list[dict]:
    earlier = AssistantTurn.objects.filter(
        conversation=turn.conversation, state=AssistantTurn.State.DONE, pk__lt=turn.pk,
    ).order_by("-pk")[:KEEP_TURNS]
    messages = []
    for item in reversed(earlier):
        messages += [{"role": "user", "content": item.question}, {"role": "assistant", "content": item.answer}]
    return messages


def _answer(pk: int):
    """The thread: asks the model and stores its answer."""
    try:
        turn = AssistantTurn.objects.get(pk=pk)
        try:
            text, _ = assistant.answer(_history(turn), turn.question)
            state = AssistantTurn.State.DONE
        except Exception:  # noqa: BLE001 - shown as a failed answer
            log.warning("assistant failed", exc_info=True)
            text, state = FAILED, AssistantTurn.State.FAILED
        AssistantTurn.objects.filter(pk=pk, state=AssistantTurn.State.PENDING).update(
            answer=text, state=state, answered_at=timezone.now(),
        )
    except Exception:  # noqa: BLE001 - a thread has nobody to tell
        log.warning("assistant thread failed", exc_info=True)
    finally:
        connection.close()


def _bubble(request, turn):
    if turn.state != AssistantTurn.State.PENDING and not turn.seen:
        AssistantTurn.objects.filter(pk=turn.pk).update(seen=True)
    return render(request, "garage/_assistant_turn.html", {"turn": turn, "answer_only": True, "poll_s": POLL_S})


@login_required
def page(request):
    key = conversation_key(request)
    turns = list(AssistantTurn.objects.filter(conversation=key))
    expire(turns)
    AssistantTurn.objects.filter(conversation=key, seen=False).exclude(
        state=AssistantTurn.State.PENDING).update(seen=True)
    return render(request, "garage/assistant.html", {
        "turns": turns,
        "busy": any(t.state == AssistantTurn.State.PENDING for t in turns),
        "suggestions": assistant.SUGGESTIONS,
        "enabled": semantic.enabled(),
        "poll_s": POLL_S,
    })


@login_required
@require_POST
def ask(request):
    question = request.POST.get("message", "").strip()[:1000]
    if not question:
        return redirect("assistant")
    key = conversation_key(request)
    pending = list(AssistantTurn.objects.filter(conversation=key, state=AssistantTurn.State.PENDING))
    expire(pending)
    if any(t.state == AssistantTurn.State.PENDING for t in pending):
        if request.headers.get("HX-Request"):
            return HttpResponse(status=409)  # one question at a time; the page also prevents it
        return redirect("assistant")
    turn = AssistantTurn.objects.create(conversation=key, user=request.user, question=question)
    transaction.on_commit(lambda: threading.Thread(
        target=_answer, args=(turn.pk,), daemon=True, name=f"assistant-{turn.pk}").start())
    if not request.headers.get("HX-Request"):
        return redirect("assistant")
    return _bubble(request, turn)


@login_required
def turn(request, pk):
    """The answer to one question: still pending (and asking again), or written."""
    item = get_object_or_404(AssistantTurn, pk=pk, conversation=conversation_key(request, create=False) or "-")
    expire([item])
    return _bubble(request, item)


@login_required
@require_POST
def clear(request):
    key = conversation_key(request, create=False)
    if key:
        AssistantTurn.objects.filter(conversation=key).delete()
    request.session.pop(SESSION_KEY, None)
    request.session.pop(OLD_SESSION_KEY, None)
    return redirect("assistant")
