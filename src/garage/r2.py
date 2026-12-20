"""Files in a private Cloudflare R2 bucket, through R2's S3 API.

Every request is a presigned URL (AWS Signature V4 in the query string), so
there is no SDK: boto3 alone would take more memory than the droplet spares.
The bucket has no public access; the app sends a logged-in user to a URL
that expires after a few minutes.
"""

import hashlib
import hmac
import mimetypes
from datetime import datetime, timezone
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import Storage
from django.utils.deconstruct import deconstructible

TIMEOUT_S = 60
BYTES_PER_S = 500_000  # the slowest upload we wait for: a 140 MB manual gets about 5 minutes


def _quote(value: str, safe: str = "-_.~") -> str:
    return quote(value, safe=safe)


def presign(method, host, path, access_key, secret_key, region, expires, when, params=None):
    """The query string of a presigned request (with its signature).

    `path` is already URL-encoded; only the host header is signed, and the
    body is UNSIGNED-PAYLOAD, as S3 and R2 accept for presigned URLs."""
    amz_date = when.strftime("%Y%m%dT%H%M%SZ")
    day = when.strftime("%Y%m%d")
    scope = f"{day}/{region}/s3/aws4_request"
    query = {
        "X-Amz-Algorithm": "AWS4-HMAC-SHA256",
        "X-Amz-Credential": f"{access_key}/{scope}",
        "X-Amz-Date": amz_date,
        "X-Amz-Expires": str(expires),
        "X-Amz-SignedHeaders": "host",
        **(params or {}),
    }
    canonical_query = "&".join(f"{_quote(k)}={_quote(v)}" for k, v in sorted(query.items()))
    canonical_request = "\n".join(
        [method, path, canonical_query, f"host:{host}\n", "host", "UNSIGNED-PAYLOAD"]
    )
    string_to_sign = "\n".join(
        ["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canonical_request.encode()).hexdigest()]
    )
    key = f"AWS4{secret_key}".encode()
    for part in (day, region, "s3", "aws4_request"):
        key = hmac.new(key, part.encode(), hashlib.sha256).digest()
    signature = hmac.new(key, string_to_sign.encode(), hashlib.sha256).hexdigest()
    return f"{canonical_query}&X-Amz-Signature={signature}"


@deconstructible
class R2Storage(Storage):
    def __init__(self):
        self.endpoint = settings.R2_ENDPOINT.rstrip("/")
        self.bucket = settings.R2_BUCKET
        self.access_key = settings.R2_ACCESS_KEY_ID
        self.secret_key = settings.R2_SECRET_ACCESS_KEY
        self.host = urlsplit(self.endpoint).netloc

    def _url(self, method, name, expires=300, params=None):
        path = "/" + _quote(self.bucket) + "/" + _quote(name, safe="/-_.~")
        query = presign(
            method, self.host, path, self.access_key, self.secret_key,
            "auto", expires, datetime.now(timezone.utc), params,
        )
        return f"{self.endpoint}{path}?{query}"

    def _request(self, method, name, data=None, headers=None):
        request = Request(self._url(method, name), data=data, method=method, headers=headers or {})
        return urlopen(request, timeout=TIMEOUT_S + len(data or b"") // BYTES_PER_S)

    def _save(self, name, content):
        content.seek(0)
        data = content.read()
        content_type = getattr(content, "content_type", None) or mimetypes.guess_type(name)[0]
        headers = {"Content-Type": content_type or "application/octet-stream"}
        with self._request("PUT", name, data=data, headers=headers):
            pass
        return name

    def _open(self, name, mode="rb"):
        with self._request("GET", name) as response:
            return ContentFile(response.read(), name=name)

    def delete(self, name):
        try:
            with self._request("DELETE", name):
                pass
        except HTTPError as error:
            if error.code != 404:
                raise

    def _head(self, name):
        try:
            with self._request("HEAD", name) as response:
                return response.headers
        except HTTPError as error:
            if error.code == 404:
                return None
            raise

    def exists(self, name):
        return self._head(name) is not None

    def size(self, name):
        headers = self._head(name)
        return int(headers["Content-Length"]) if headers else 0

    def url(self, name):
        return self._url("GET", name, expires=300)
