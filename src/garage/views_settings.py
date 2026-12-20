from django.contrib import messages
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from .forms import AccountForm, PasswordChangeForm, RecipientForm
from .models import NotificationRecipient, SyncRun


def _recipients_context(form=None, message=None):
    return {
        "recipients": NotificationRecipient.objects.all(),
        "recipient_form": form or RecipientForm(),
        "message": message,
    }


@login_required
def settings_page(request):
    account_form = AccountForm(instance=request.user)
    password_form = PasswordChangeForm(request.user)
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "email":
            account_form = AccountForm(request.POST, instance=request.user)
            if account_form.is_valid():
                account_form.save()
                messages.success(request, "Το email αποθηκεύτηκε.")
                return redirect("settings")
        elif action == "password":
            password_form = PasswordChangeForm(request.user, request.POST)
            if password_form.is_valid():
                update_session_auth_hash(request, password_form.save())
                messages.success(request, "Ο κωδικός άλλαξε.")
                return redirect("settings")
    return render(
        request,
        "garage/settings.html",
        {
            "account_form": account_form,
            "password_form": password_form,
            "last_run": SyncRun.objects.first(),
            "themes": [("auto", "Αυτόματο"), ("light", "Φωτεινό"), ("dark", "Σκοτεινό")],
            **_recipients_context(),
        },
    )


# Who gets the reminder emails.


@login_required
@require_POST
def recipient_add(request):
    form = RecipientForm(request.POST)
    if form.is_valid():
        form.save()
        form = None
    return render(request, "garage/_recipients.html", _recipients_context(form))


@login_required
@require_POST
def recipient_toggle(request, pk):
    recipient = get_object_or_404(NotificationRecipient, pk=pk)
    recipient.active = not recipient.active
    recipient.save(update_fields=["active"])
    return render(request, "garage/_recipients.html", _recipients_context())


@login_required
@require_POST
def recipient_delete(request, pk):
    get_object_or_404(NotificationRecipient, pk=pk).delete()
    return render(request, "garage/_recipients.html", _recipients_context())


@login_required
@require_POST
def test_email(request):
    from .mail import MailError, send

    addresses = list(
        NotificationRecipient.objects.filter(active=True).values_list("email", flat=True)
    )
    if not addresses:
        message = "Δεν υπάρχει ενεργός παραλήπτης."
    else:
        failed = []
        for address in addresses:
            try:
                send(
                    address,
                    "Δοκιμή ειδοποιήσεων · My Corolla",
                    "Αν το διαβάζεις, οι ειδοποιήσεις για service και λάδια φτάνουν σε αυτό το email.",
                )
            except MailError as error:
                failed.append(f"{address}: {error}")
        message = (
            "Απέτυχε: " + "; ".join(failed)
            if failed
            else f"Στάλθηκε δοκιμαστικό σε {len(addresses)} παραλήπτες."
        )
    return render(request, "garage/_recipients.html", _recipients_context(message=message))
