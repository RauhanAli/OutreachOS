"""Sending-domain identities at the email provider (Resend Domains API, Amazon SES v2 email identities).

Each adapter creates an identity for a domain, reports its verification state and the DNS records the customer must
publish, and deletes it. Adapters never decide who may use a domain: ownership is enforced in
`services.sending_identity`, and verification is whatever the provider reports, never what a client claims.

API references (checked 2026-12):
- Resend: POST /domains, GET /domains/{id}, POST /domains/{id}/verify, DELETE /domains/{id}
- SES v2: CreateEmailIdentity, GetEmailIdentity, PutEmailIdentityMailFromAttributes, DeleteEmailIdentity
"""

from dataclasses import dataclass, field

import httpx

from app.core.config import settings


class DomainProviderError(Exception):
    """`transient` errors (timeouts, 429, 5xx) leave the stored verification status untouched; others are reported.
    `kind` classifies the failure for callers and monitoring: auth | duplicate | not_found | transient | rejected."""

    def __init__(self, message: str, *, transient: bool = False, not_found: bool = False, kind: str | None = None):
        super().__init__(message)
        self.message, self.transient, self.not_found = message, transient, not_found
        self.kind = kind or ("transient" if transient else "not_found" if not_found else "rejected")


@dataclass
class DomainState:
    identity_id: str
    provider_status: str
    verified: bool
    failed: bool = False
    records: list[dict] = field(default_factory=list)  # {purpose, type, name, value, priority, status, required}


class DomainProvider:
    name = "base"
    simulated = False

    def create(self, domain: str) -> DomainState:  # pragma: no cover - interface
        raise NotImplementedError

    def get(self, identity_id: str, domain: str) -> DomainState:  # pragma: no cover
        raise NotImplementedError

    def verify(self, identity_id: str, domain: str) -> DomainState:
        """Ask the provider to re-check DNS (where supported) and return the current state."""
        return self.get(identity_id, domain)

    def delete(self, identity_id: str, domain: str) -> None:  # pragma: no cover
        raise NotImplementedError


class DevSinkDomains(DomainProvider):
    """Development only: nothing is sent, so verification is simulated (stored with simulated=True, and a simulated
    identity is refused by every real transport)."""

    name = "dev_sink"
    simulated = True

    def create(self, domain: str) -> DomainState:
        return DomainState(identity_id=f"devsink:{domain}", provider_status="simulated", verified=True)

    def get(self, identity_id: str, domain: str) -> DomainState:
        return self.create(domain)

    def delete(self, identity_id: str, domain: str) -> None:
        return None


class ResendDomains(DomainProvider):
    """Needs a Resend API key with *full access*: sending-only keys cannot manage domains."""

    name = "resend"
    BASE = "https://api.resend.com"

    def __init__(self, api_key: str, client: httpx.Client | None = None):
        self.api_key = api_key
        self.client = client or httpx.Client(timeout=20)

    # Error `name`s that mean the key itself is the problem (https://resend.com/docs/api-reference/errors).
    AUTH_ERRORS = {"missing_api_key", "restricted_api_key", "suspended_api_key", "invalid_permission", "invalid_api_key"}

    def _call(self, method: str, path: str, json: dict | None = None) -> dict:
        try:
            r = self.client.request(method, f"{self.BASE}{path}", json=json,
                                    headers={"Authorization": f"Bearer {self.api_key}"})
        except httpx.HTTPError as exc:
            raise DomainProviderError(f"Resend unreachable: {type(exc).__name__}", transient=True) from exc
        if r.status_code < 400:
            return r.json() if r.content else {}
        raise self.classify(r.status_code, r)

    @classmethod
    def classify(cls, status: int, r: httpx.Response) -> DomainProviderError:
        """Map a Resend error to a DomainProviderError by its `name`, not only its HTTP status: Resend returns 403
        both for a bad key and for "domain already registered to another account" (validation_error)."""
        try:
            body = r.json() or {}
        except ValueError:
            body = {}
        name = str(body.get("name") or "").lower()
        msg = str(body.get("message") or r.text or "")[:200]
        if status == 429 or status >= 500:
            return DomainProviderError(f"Resend temporarily unavailable ({status} {name})".strip(), transient=True)
        if name == "restricted_api_key" and status == 401:
            return DomainProviderError("This Resend API key can only send email. Managing domains needs a "
                                       "full-access key.", kind="auth")
        if status == 401 or name in cls.AUTH_ERRORS or (name == "validation_error" and "api key" in msg.lower()):
            return DomainProviderError("Resend rejected the API key. Managing domains needs an active full-access key.",
                                       kind="auth")
        if status == 404:
            return DomainProviderError("The domain no longer exists at Resend.", not_found=True)
        if name == "validation_error" and "already" in msg.lower():
            # Registered in another Resend account, or already in ours outside OutreachOS. Never adopt it.
            return DomainProviderError("This domain is already registered with the email provider. If you own it, "
                                       "contact support.", kind="duplicate")
        return DomainProviderError(f"Resend refused the request: {msg}")

    @staticmethod
    def _state(data: dict) -> DomainState:
        status = str(data.get("status") or "unknown").lower()
        records = [{"purpose": rec.get("record"), "type": rec.get("type"), "name": rec.get("name"),
                    "value": rec.get("value"), "priority": rec.get("priority"), "status": rec.get("status"),
                    # Open/click tracking CNAME: not needed to send (and we don't track opens or clicks).
                    "required": str(rec.get("record") or "").lower() != "tracking"}
                   for rec in data.get("records") or []]
        # Only an explicit "verified" counts. Any other or unknown status (pending, not_started, temporary_failure,
        # partially verified...) is treated as not sendable.
        return DomainState(identity_id=data["id"], provider_status=status, verified=status == "verified",
                           failed=status == "failed", records=records)

    def create(self, domain: str) -> DomainState:
        body: dict = {"name": domain}
        if settings.resend_domain_region:
            body["region"] = settings.resend_domain_region
        return self._state(self._call("POST", "/domains", body))

    def get(self, identity_id: str, domain: str) -> DomainState:
        return self._state(self._call("GET", f"/domains/{identity_id}"))

    def verify(self, identity_id: str, domain: str) -> DomainState:
        self._call("POST", f"/domains/{identity_id}/verify")  # asynchronous: returns before DNS is re-checked
        return self.get(identity_id, domain)

    def delete(self, identity_id: str, domain: str) -> None:
        try:
            self._call("DELETE", f"/domains/{identity_id}")
        except DomainProviderError as exc:
            if not exc.not_found:  # already gone is fine
                raise


class SESDomains(DomainProvider):
    """Easy DKIM domain identities plus a custom MAIL FROM subdomain (for SPF alignment). SES re-checks DNS on its
    own schedule (up to 72 hours); there is no "verify now" call."""

    name = "ses"
    MAIL_FROM_LABEL = "bounce"
    TRANSIENT = {"TooManyRequestsException", "ConcurrentModificationException", "ThrottlingException",
                 "InternalFailure", "ServiceUnavailable"}
    AUTH = {"AccessDenied", "AccessDeniedException", "UnrecognizedClientException", "InvalidClientTokenId",
            "SignatureDoesNotMatch", "ExpiredToken", "ExpiredTokenException"}

    def __init__(self, region: str, client=None):
        if client is None:
            import boto3

            client = boto3.client("sesv2", region_name=region)
        self.client, self.region = client, region

    def _call(self, fn: str, **kwargs) -> dict:
        from botocore.exceptions import BotoCoreError, ClientError

        try:
            return getattr(self.client, fn)(**kwargs)
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            if code == "NotFoundException":
                raise DomainProviderError("The identity no longer exists in SES.", not_found=True) from exc
            if code == "AlreadyExistsException":
                # Never adopt an identity we didn't create in this request: it may be verified already, which would
                # hand this workspace a domain whose DNS it never proved it controls.
                raise DomainProviderError("This domain already exists in the SES account. Contact support.",
                                          kind="duplicate") from exc
            transient = code in self.TRANSIENT or exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 0) >= 500
            if code in self.AUTH:
                raise DomainProviderError(f"AWS rejected the credentials or IAM policy ({code}).", kind="auth") from exc
            raise DomainProviderError(f"SES error {code}", transient=transient) from exc
        except BotoCoreError as exc:
            raise DomainProviderError(f"SES unreachable: {type(exc).__name__}", transient=True) from exc

    def _records(self, domain: str, dkim: dict, mail_from: dict | None) -> list[dict]:
        zone = dkim.get("SigningHostedZone") or "dkim.amazonses.com"
        dkim_status = (dkim.get("Status") or "").lower() or None
        records = [{"purpose": "DKIM", "type": "CNAME", "name": f"{t}._domainkey.{domain}", "value": f"{t}.{zone}",
                    "priority": None, "status": dkim_status, "required": True} for t in dkim.get("Tokens") or []]
        mf_domain = (mail_from or {}).get("MailFromDomain") or f"{self.MAIL_FROM_LABEL}.{domain}"
        mf_status = ((mail_from or {}).get("MailFromDomainStatus") or "").lower() or None
        records += [
            {"purpose": "SPF (MAIL FROM)", "type": "MX", "name": mf_domain,
             "value": f"feedback-smtp.{self.region}.amazonses.com", "priority": 10, "status": mf_status, "required": False},
            {"purpose": "SPF (MAIL FROM)", "type": "TXT", "name": mf_domain, "value": "v=spf1 include:amazonses.com ~all",
             "priority": None, "status": mf_status, "required": False},
        ]
        return records

    def _state(self, domain: str, resp: dict) -> DomainState:
        dkim = resp.get("DkimAttributes") or {}
        status = (resp.get("VerificationStatus") or dkim.get("Status") or "NOT_STARTED").upper()
        # Also require this identity's OWN DKIM to pass. A subdomain of a domain verified elsewhere in the shared
        # account can report VerifiedForSendingStatus=true by inheritance, without its own DNS ever being checked.
        verified = (bool(resp.get("VerifiedForSendingStatus")) and status == "SUCCESS"
                    and (dkim.get("Status") or "").upper() == "SUCCESS")
        return DomainState(identity_id=domain, provider_status=status.lower(), verified=verified,
                           failed=status == "FAILED", records=self._records(domain, dkim, resp.get("MailFromAttributes")))

    def create(self, domain: str) -> DomainState:
        kwargs: dict = {"EmailIdentity": domain}
        if settings.ses_configuration_set:
            kwargs["ConfigurationSetName"] = settings.ses_configuration_set
        resp = self._call("create_email_identity", **kwargs)
        try:  # optional: custom MAIL FROM for SPF alignment; DKIM alone is enough to verify and pass DMARC
            self._call("put_email_identity_mail_from_attributes", EmailIdentity=domain,
                       MailFromDomain=f"{self.MAIL_FROM_LABEL}.{domain}", BehaviorOnMxFailure="USE_DEFAULT_VALUE")
        except DomainProviderError:
            pass
        return self._state(domain, resp)

    def get(self, identity_id: str, domain: str) -> DomainState:
        return self._state(domain, self._call("get_email_identity", EmailIdentity=identity_id))

    def delete(self, identity_id: str, domain: str) -> None:
        try:
            self._call("delete_email_identity", EmailIdentity=identity_id)
        except DomainProviderError as exc:
            if not exc.not_found:
                raise


def get_domain_provider(transport: str | None = None) -> DomainProvider:
    """The identity provider always matches the email transport that will send the mail."""
    transport = transport or settings.email_transport
    if transport == "resend":
        if not settings.resend_api_key:
            raise DomainProviderError("RESEND_API_KEY is not configured.")
        return ResendDomains(settings.resend_api_key)
    if transport == "ses":
        return SESDomains(settings.aws_region)
    return DevSinkDomains()
