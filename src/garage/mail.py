"""Email through Brevo's SMTP relay (settings.EMAIL_*), from DEFAULT_FROM_EMAIL.

Locally, without EMAIL_HOST_PASSWORD, Django's console backend prints the
email instead of sending it.
"""

from django.core.mail import send_mail


class MailError(Exception):
    pass


def send(to: str, subject: str, text: str) -> None:
    try:
        send_mail(subject, text, None, [to])
    except Exception as error:  # noqa: BLE001 - SMTP and network errors alike
        raise MailError(f"{type(error).__name__}: {error}") from error
