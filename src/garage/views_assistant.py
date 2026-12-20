"""The Βοηθός page (garage.assistant): a conversation kept in the session."""

import logging

from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from . import assistant, semantic

log = logging.getLogger(__name__)
SESSION_KEY = "assistant"
KEEP = 24  # messages kept in the session


def _message(role: str, content: str) -> dict:
    return {"role": role, "content": content, "html": assistant.render(content) if role == "assistant" else ""}


@login_required
def page(request):
    history = request.session.get(SESSION_KEY, [])
    return render(request, "garage/assistant.html", {
        "messages_": [_message(m["role"], m["content"]) for m in history],
        "suggestions": assistant.SUGGESTIONS,
        "enabled": semantic.enabled(),
    })


@login_required
@require_POST
def ask(request):
    question = request.POST.get("message", "").strip()[:1000]
    if not question:
        return redirect("assistant")
    history = request.session.get(SESSION_KEY, [])
    try:
        text, _ = assistant.answer(history, question)
        failed = False
    except Exception:
        log.warning("assistant failed", exc_info=True)
        text, failed = "Δεν μπόρεσα να απαντήσω αυτή τη φορά: το Workers AI δεν απάντησε σωστά. Δοκίμασε ξανά σε λίγο.", True
    if not failed:
        request.session[SESSION_KEY] = (history + [
            {"role": "user", "content": question}, {"role": "assistant", "content": text},
        ])[-KEEP:]
    if not request.headers.get("HX-Request"):
        return redirect("assistant")
    return render(request, "garage/_assistant_message.html", {"message": _message("assistant", text), "failed": failed})


@login_required
@require_POST
def clear(request):
    request.session.pop(SESSION_KEY, None)
    return redirect("assistant")
