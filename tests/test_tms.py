import asyncio
import json
import logging

import httpx
import pytest
import respx
from pydantic import SecretStr, ValidationError

from backend.config import Settings
from backend.tms import models as m
from backend.tms.client import TMS, retry_after
from backend.tms.exceptions import Permanent, Transient, UncertainWrite
from backend.tms.rate_limiter import Limiter

pytestmark = pytest.mark.anyio
URL = "https://fixture.invalid/v1/"
KEY = SecretStr("synthetic-secret")
PIN = {"pincode": "123456", "valid": True, "serviceable": True}
ADDR = dict(line1="Synthetic", landmark="Test", city="Fixture", pincode="123456")
WRITE = dict(awb="A", address=ADDR, next_attempt=None, opted_out=False,
             status="NDR", payment_mode="COD", payment_link=None)
EVENT = dict(awb="A", address=ADDR, ndr_id="N", brand="Test", reason_code="ADDRESS_ISSUE",
             courier_remark="", attempt_no=1, attempted_at="2026-12-01T00:00:00Z",
             payment_mode="COD", cod_amount=1, items=[],
             customer=dict(name="Test", phone="fake", preferred_language=None))


@pytest.fixture
def anyio_backend():
    return "asyncio"


class Clock:
    now = 0

    async def sleep(self, delay):
        self.now += delay
        await asyncio.sleep(0)


@pytest.fixture
async def setup():
    clock = Clock()
    settings = Settings(_env_file=None, tms_base_url="https://fixture.invalid", tms_attempts=3)
    with respx.mock(base_url=URL, assert_all_called=False) as router:
        async with TMS(settings, Limiter(30, lambda: clock.now, clock.sleep)) as client:
            yield client, router, clock
        assert client.http.is_closed


async def test_pages(setup):
    client, router, _ = setup
    route = router.get("ndr")
    route.side_effect = [
        httpx.Response(200, json=dict(data=[dict(EVENT, ndr_id=str(i))], page=i,
                                     total=2, per_page=1, next_page=2 if i == 1 else None))
        for i in (1, 2)
    ]
    assert [e.ndr_id async for e in client.events(KEY, status="closed", per_page=1)] == ["1", "2"]
    assert route.call_count == 2
    assert route.calls.last.request.url.params["status"] == "closed"


@pytest.mark.parametrize("next_page", [0, 1, 3, -1])
async def test_bad_page(setup, next_page):
    client, router, _ = setup
    router.get("ndr").respond(200, json=dict(data=[], page=1, total=2, per_page=1, next_page=next_page))
    with pytest.raises(Permanent):
        await client.page(KEY, awb="A")
    assert router.calls.last.request.url.params["awb"] == "A"


async def test_payloads(setup):
    client, router, _ = setup
    router.get("pincodes/123456").respond(200, json=PIN)
    booking = dict(date="2026-12-21", slot="morning", note="Test")
    for path, method, args, expected in [
        ("address", client.address, [m.Correction(**ADDR)], ADDR),
        ("reattempt", client.reattempt, [m.Booking(**booking)], booking),
        ("payment-mode", client.prepaid, [], {"mode": "prepaid"}),
        ("opt-out", client.opt_out, [], {}),
        ("rto", client.rto, [m.Return(reason="test")], {"reason": "test"}),
    ]:
        route = router.post("shipments/A/" + path).respond(200, json=WRITE)
        with pytest.raises(TypeError):
            await method(KEY, "A", *args)
        await method(KEY, "A", *args, idem=path)
        req = route.calls.last.request
        assert json.loads(req.content) == expected
        assert req.headers["Idempotency-Key"] == path
        assert req.headers["Authorization"] == "Bearer synthetic-secret"
    with pytest.raises(Permanent):
        await client.prepaid(KEY, "A", idem=" ")


async def test_validation(setup):
    client, router, _ = setup
    with pytest.raises(ValidationError):
        m.Booking(date="2026-12-23", slot="night", note="")
    router.get("pincodes/123456").respond(200, json=dict(PIN, serviceable=False))
    with pytest.raises(Permanent):
        await client.address(KEY, "A", m.Correction(**ADDR), idem="addr")
    assert len(router.calls) == 1
    router.get("shipments/A").respond(200, json={"awb": "A"})
    with pytest.raises(Permanent):
        await client.shipment(KEY, "A")


async def test_response_loss(setup):
    client, router, _ = setup
    committed = {}

    def server(req):
        key = req.headers["Idempotency-Key"]
        if key not in committed:
            committed[key] = req.content
            raise httpx.ReadTimeout("lost response")
        assert committed[key] == req.content
        return httpx.Response(200, json=WRITE)

    route = router.post("shipments/A/rto").mock(side_effect=server)
    await client.rto(KEY, "A", m.Return(reason="test"), idem="logical")
    assert route.call_count == 2 and list(committed) == ["logical"]


@pytest.mark.parametrize("status", [500, 429])
async def test_retries(setup, status):
    client, router, clock = setup
    route = router.get("pincodes/123456")
    route.side_effect = [httpx.Response(status, headers={"Retry-After": "12"}),
                         httpx.Response(200, json=PIN)]
    assert (await client.pincode(KEY, "123456")).serviceable
    assert clock.now >= 12 and route.call_count == 2
    assert len(next(iter(client.limiter.windows.values()))) == 2
    assert retry_after("invalid") == 60
    assert retry_after("Wed, 21 Oct 2015 07:28:00 GMT") == 0


async def test_exhaustion(setup):
    client, router, _ = setup
    read = router.get("shipments/A").respond(500)
    write = router.post("shipments/A/opt-out").respond(503)
    with pytest.raises(Transient):
        await client.shipment(KEY, "A")
    with pytest.raises(UncertainWrite):
        await client.opt_out(KEY, "A", idem="test")
    assert read.call_count == write.call_count == 3


@pytest.mark.parametrize("status", [401, 403, 422])
async def test_safe_errors(setup, status, caplog):
    client, router, _ = setup
    caplog.set_level(logging.DEBUG)
    route = router.get("pincodes/123456").respond(status, json={"error": "private-body"})
    with pytest.raises(Permanent) as caught:
        await client.pincode(KEY, "123456")
    assert route.call_count == 1
    for secret in ("123456", "synthetic-secret", "private-body"):
        assert secret not in str(caught.value) + caplog.text


async def test_concurrent_tenants(setup):
    client, router, clock = setup
    client.limiter.limit = 2
    router.get("pincodes/123456").respond(200, json=PIN)
    other = SecretStr("second")
    await asyncio.gather(*(client.pincode(k, "123456") for k in [KEY, other, KEY, other, KEY]))
    assert clock.now == 60
    assert [c.request.headers["Authorization"] for c in router.calls] == [
        "Bearer " + k.get_secret_value() for k in [KEY, other, KEY, other, KEY]
    ]


async def test_shared_cooldown(setup):
    client, router, clock = setup
    client.attempts = 1
    route = router.get("pincodes/123456").respond(429, headers={"Retry-After": "17"})
    with pytest.raises(Transient):
        await client.pincode(KEY, "123456")
    route.respond(200, json=PIN)
    await client.pincode(SecretStr("other"), "123456")
    assert clock.now == 0
    await client.pincode(KEY, "123456")
    assert clock.now == 17
