"""Run only with the dedicated development tenant, outside pytest."""
import asyncio
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from dotenv import dotenv_values
from pydantic import SecretStr

from backend.config import Settings
from backend.tms.client import TMS
from backend.tms.models import NDR, Booking, Correction
from backend.tms.rate_limiter import fingerprint


async def main():
    secret = dotenv_values(".env").get("TMS_API_KEY")
    if not secret or fingerprint(secret).hex() != Path(".env.dev-fingerprint").read_text().strip():
        raise RuntimeError("Development key mismatch")
    key = SecretStr(secret)
    settings = Settings(tms_base_url="https://d2fx6o52qv8n2b.cloudfront.net")
    async with TMS(settings) as tms:
        page = await tms.page(key, status="open", per_page=1)
        assert page.next_page == 2
        print("page OK")
        for reason in ("ADDRESS_ISSUE", "CUSTOMER_NOT_REACHABLE"):
            await tms.limiter.acquire(fingerprint(secret))
            response = await tms.http.post(
                "sandbox/ndr", headers={"Authorization": "Bearer " + secret},
                json={"reason_code": reason, "language": "en", "customer_name": "M1 Synthetic"},
            )
            if response.status_code != 201:
                raise RuntimeError(f"fixture HTTP {response.status_code}")
            event = NDR.model_validate_json(response.content)
            awb = event.awb
            assert (await tms.page(key, awb=awb)).data[0].awb == awb
            assert (await tms.shipment(key, awb)).status == "NDR"
            print("fresh fixture and reads OK")
            idem = uuid4().hex
            if reason == "ADDRESS_ISSUE":
                change = Correction(line1="1 Test Building", landmark="Mock Park",
                                    city=event.address.city, pincode=event.address.pincode)
                result = await tms.address(key, awb, change, idem=idem)
                state = await tms.shipment(key, awb)
                print("address", result.status, bool(result.next_attempt), bool(state.next_attempt))
                assert state.address.line1 == change.line1
            else:
                day = datetime.now(timezone(timedelta(hours=5.5))).date() + timedelta(days=1)
                if day.weekday() == 6:
                    day += timedelta(days=1)
                booking = Booking(date=day, slot="evening", note="M1")
                first = await tms.reattempt(key, awb, booking, idem=idem)
                assert first == await tms.reattempt(key, awb, booking, idem=idem)
                state = await tms.shipment(key, awb)
                assert sum(e.event == "REATTEMPT_SCHEDULED" for e in state.timeline) == 1
                print("replay and timeline OK")


if __name__ == "__main__":
    if sys.argv[1:] != ["--development-writes"]:
        sys.exit("Explicit development opt-in required")
    asyncio.run(main())
