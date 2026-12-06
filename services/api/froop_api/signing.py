"""WEB-T08 criteria 6 and 7: CloudFront signed links to a student's own resumes (WEB-007, OPS-014).

The private key is read from Secrets Manager the first time a link is signed and kept for
the life of the Lambda instance. A missing key is never cached, so the next request reads
it again (OPS-014). The key itself never reaches a log or a response.
"""
from datetime import datetime, timedelta, timezone

from botocore.signers import CloudFrontSigner
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding


class SigningUnavailable(Exception):
    """The signing key couldn't be read, so no link can be signed. Answered as a 500."""


class ResumeLinkSigner:
    def __init__(self, secrets, secret_arn, key_pair_id, base_url, ttl_seconds, clock=None):
        self._secrets, self._secret_arn = secrets, secret_arn
        self._key_pair_id, self._base_url, self._ttl = key_pair_id, base_url.rstrip("/"), int(ttl_seconds)
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._key = None

    def _private_key(self):
        if self._key is None:
            try:
                pem = self._secrets.get_secret_value(SecretId=self._secret_arn)["SecretString"]
                self._key = serialization.load_pem_private_key(pem.encode(), password=None)
            except Exception as error:  # noqa: BLE001 - never cached: the next request reads it again
                raise SigningUnavailable(type(error).__name__) from None
        return self._key

    def sign(self, sub: str, pdf_key: str) -> tuple[str, str]:
        """`(url, expiresAt)` for one of the caller's own resumes, valid for the link lifetime.

        The path is refused unless it is under `resume/{sub}/`, whatever the caller built it from."""
        if not pdf_key.startswith(f"resume/{sub}/") or ".." in pdf_key:
            raise ValueError("Only the caller's own resume/ objects are signed")
        key = self._private_key()
        signer = CloudFrontSigner(self._key_pair_id, lambda message: key.sign(message, padding.PKCS1v15(), hashes.SHA1()))
        expires = (self._clock() + timedelta(seconds=self._ttl)).astimezone(timezone.utc)
        url = signer.generate_presigned_url(f"{self._base_url}/{pdf_key}", date_less_than=expires)
        return url, expires.strftime("%Y-%m-%dT%H:%M:%SZ")
