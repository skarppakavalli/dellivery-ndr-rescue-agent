import asyncio
import json
import logging
import re
import time
from collections.abc import AsyncIterator
from email.utils import parsedate_to_datetime

import httpx
from pydantic import SecretStr
from tenacity import AsyncRetrying, retry_if_exception_type, stop_after_attempt, wait_random_exponential

from backend.config import Settings
from . import models as m
from .exceptions import Permanent, Transient, UncertainWrite
from .rate_limiter import Limiter, fingerprint

# HTTPX logs full URLs (including pincodes) at INFO.
for name in ("httpx", "httpcore"):
    logging.getLogger(name).setLevel(logging.WARNING)


def retry_after(value: str) -> float:
    try:
        if re.fullmatch("[0-9]+", value):
            return float(int(value)) if len(value) < 12 else 60
        return max(0, parsedate_to_datetime(value).timestamp() - time.time())
    except (ValueError, TypeError, OverflowError, OSError):
        return 60


def shipment_path(awb: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", awb):
        raise Permanent()
    return f"shipments/{awb}"


class TMS:
    """One context per application lifespan, with request-local credentials."""

    def __init__(self, settings: Settings, limiter: Limiter | None = None):
        self.limiter = limiter or Limiter(settings.tms_rate_limit_per_minute)
        self.attempts = settings.tms_attempts
        self.http = httpx.AsyncClient(
            base_url=str(settings.tms_base_url).rstrip("/") + "/v1/",
            timeout=httpx.Timeout(settings.tms_timeout_seconds, connect=settings.tms_connect_seconds),
            trust_env=False,
        )

    async def __aenter__(self):
        await self.http.__aenter__()
        return self

    async def __aexit__(self, *args):
        await self.http.aclose()

    async def _request[T: m.Model](self, key: SecretStr, path: str, model: type[T],
                                   *, params=None, payload=None, idem=None) -> T:
        secret = key.get_secret_value()
        if not re.fullmatch("[!-~]+", secret):
            raise Permanent()
        token = fingerprint(secret)
        headers = {"Authorization": "Bearer " + secret}
        write = payload is not None
        body = None
        if write:
            if not idem or not re.fullmatch("[!-~]+", idem):
                raise Permanent()
            headers.update({"Idempotency-Key": idem, "Content-Type": "application/json"})
            body = json.dumps(payload, sort_keys=True).encode()

        uncertain = False
        retries = AsyncRetrying(
            retry=retry_if_exception_type(Transient),
            wait=wait_random_exponential(multiplier=0.5, max=5),
            stop=stop_after_attempt(self.attempts),
            sleep=self.limiter.sleep,
            reraise=True,
        )
        try:
            async for attempt in retries:
                with attempt:
                    await self.limiter.acquire(token)
                    request = self.http.build_request(
                        "POST" if write else "GET", path, params=params, headers=headers, content=body
                    )
                    request.headers.pop("cookie", None)
                    try:
                        response = await self.http.send(request)
                    except httpx.TransportError:
                        uncertain |= write
                        raise Transient() from None
                    status = response.status_code
                    if status == 429:
                        self.limiter.cooldown(token, retry_after(response.headers.get("Retry-After", "")))
                        raise Transient(status)
                    if status in (408, 500, 502, 503, 504):
                        uncertain |= write
                        if "Retry-After" in response.headers:
                            self.limiter.cooldown(token, retry_after(response.headers["Retry-After"]))
                        raise Transient(status)
                    if not response.is_success:
                        raise Permanent(status)
                    try:
                        result = model.model_validate_json(response.content)
                    except ValueError:
                        uncertain |= write
                        raise Permanent(status) from None
                    if isinstance(result, m.State) and result.awb != path.split("/")[1]:
                        uncertain |= write
                        raise Permanent(status)
                    return result
        except (Permanent, Transient) as error:
            if uncertain:
                raise UncertainWrite(error.status) from None
            raise

    async def page(self, key: SecretStr, *, status: m.Status | None = None,
                   page: int = 1, per_page: int = 50, awb: str | None = None) -> m.Page:
        if page < 1 or per_page < 1 or status not in (None, "open", "closed"):
            raise Permanent()
        params = {"page": page, "per_page": per_page}
        if status:
            params["status"] = status
        if awb is not None:
            shipment_path(awb)
            params["awb"] = awb
        result = await self._request(key, "ndr", m.Page, params=params)
        if result.page != page or (result.next_page is not None and result.next_page != page + 1):
            raise Permanent()
        if awb and any(event.awb != awb for event in result.data):
            raise Permanent()
        return result

    async def events(self, key: SecretStr, *, status: m.Status | None = "open",
                     per_page: int = 50, awb: str | None = None,
                     page_delay: float = 0) -> AsyncIterator[m.NDR]:
        page = 1
        while True:
            result = await self.page(key, status=status, page=page, per_page=per_page, awb=awb)
            for event in result.data:
                yield event
            if result.next_page is None:
                return
            if not result.data or page >= result.total:
                raise Permanent()
            page = result.next_page
            if page_delay:
                await asyncio.sleep(page_delay)

    async def shipment(self, key: SecretStr, awb: str) -> m.Shipment:
        return await self._request(key, shipment_path(awb), m.Shipment)

    async def pincode(self, key: SecretStr, pin: str) -> m.Serviceability:
        if not re.fullmatch("[0-9]{6}", pin):
            raise Permanent()
        result = await self._request(key, f"pincodes/{pin}", m.Serviceability)
        if result.pincode != pin:
            raise Permanent()
        return result

    async def reattempt(self, key: SecretStr, awb: str, booking: m.Booking, *, idem: str) -> m.WriteResult:
        return await self._request(key, shipment_path(awb) + "/reattempt", m.WriteResult,
                                   payload=booking.model_dump(mode="json"), idem=idem)

    async def address(self, key: SecretStr, awb: str, correction: m.Correction, *, idem: str) -> m.WriteResult:
        pin = await self.pincode(key, correction.pincode)
        if not (pin.valid and pin.serviceable):
            raise Permanent()
        return await self._request(key, shipment_path(awb) + "/address", m.WriteResult,
                                   payload=correction.model_dump(), idem=idem)

    async def prepaid(self, key: SecretStr, awb: str, *, idem: str) -> m.WriteResult:
        return await self._request(key, shipment_path(awb) + "/payment-mode", m.WriteResult,
                                   payload={"mode": "prepaid"}, idem=idem)

    async def rto(self, key: SecretStr, awb: str, decision: m.Return, *, idem: str) -> m.WriteResult:
        return await self._request(key, shipment_path(awb) + "/rto", m.WriteResult,
                                   payload=decision.model_dump(), idem=idem)

    async def opt_out(self, key: SecretStr, awb: str, *, idem: str) -> m.WriteResult:
        return await self._request(key, shipment_path(awb) + "/opt-out", m.WriteResult,
                                   payload={}, idem=idem)
