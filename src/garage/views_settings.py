from django.contrib import messages
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render

from .forms import AccountForm, PasswordChangeForm
from .models import SyncRun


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
        },
    )
