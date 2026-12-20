"""Django email backend for Brevo's HTTP API (port 443).

DigitalOcean blocks outgoing SMTP on the droplet, so the server sends
through https://api.brevo.com instead. Set BREVO_API_KEY to use it.
"""

import json
import urllib.error
import urllib.request
from email.utils import getaddresses, parseaddr

from django.conf import settings
from django.core.mail.backends.base import BaseEmailBackend

API_URL = "https://api.brevo.com/v3/smtp/email"


class BrevoError(Exception):
    pass


def _contacts(addresses):
    return [
        {"email": email, **({"name": name} if name else {})}
        for name, email in getaddresses(addresses)
        if email
    ]


class EmailBackend(BaseEmailBackend):
    def send_messages(self, email_messages):
        sent = 0
        for message in email_messages:
            try:
                self._send(message)
                sent += 1
            except Exception:
                if not self.fail_silently:
                    raise
        return sent

    def _send(self, message):
        name, email = parseaddr(message.from_email or settings.DEFAULT_FROM_EMAIL)
        payload = {
            "sender": {"email": email, **({"name": name} if name else {})},
            "to": _contacts(message.to),
            "subject": message.subject,
            "textContent": message.body,
        }
        for key, addresses in (("cc", message.cc), ("bcc", message.bcc), ("replyTo", message.reply_to)):
            contacts = _contacts(addresses)
            if contacts:
                payload[key] = contacts[0] if key == "replyTo" else contacts
        for content, mimetype in getattr(message, "alternatives", []):
            if mimetype == "text/html":
                payload["htmlContent"] = content

        request = urllib.request.Request(
            API_URL,
            data=json.dumps(payload).encode(),
            headers={
                "api-key": settings.BREVO_API_KEY,
                "accept": "application/json",
                "content-type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                return json.load(response).get("messageId")
        except urllib.error.HTTPError as error:
            detail = error.read().decode(errors="replace")[:300]
            raise BrevoError(f"Brevo {error.code}: {detail}") from None
