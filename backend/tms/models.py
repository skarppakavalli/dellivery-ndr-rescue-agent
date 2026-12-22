from datetime import date as Date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, StringConstraints

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Pin = Annotated[str, Field(pattern=r"^[1-9][0-9]{5}$")]
Status = Literal["open", "closed"]


class Model(BaseModel):
    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)


class Customer(Model):
    name: str = Field(repr=False)
    phone: str = Field(repr=False)
    preferred_language: str | None


class Address(Model):
    line1: Text = Field(repr=False)
    city: Text = Field(repr=False)
    pincode: str = Field(repr=False)
    landmark: str | None = Field(default=None, repr=False)


class Correction(Address):
    landmark: Text = Field(repr=False)
    pincode: Pin = Field(repr=False)


class Item(Model):
    sku: str
    name: str
    qty: PositiveInt


class NDR(Model):
    ndr_id: Text
    awb: Text
    brand: str
    reason_code: str
    courier_remark: str = Field(repr=False)
    attempt_no: PositiveInt
    attempted_at: datetime
    payment_mode: str
    cod_amount: int
    customer: Customer
    address: Address
    items: list[Item]


class Page(Model):
    data: list[NDR]
    page: PositiveInt
    per_page: PositiveInt
    total: int = Field(ge=0)
    next_page: PositiveInt | None


class Attempt(Model):
    date: Date
    slot: Literal["morning", "afternoon", "evening"]


class Booking(Attempt):
    note: str = Field(repr=False)


class Return(Model):
    reason: Text = Field(repr=False)


class Event(Model):
    at: datetime
    event: str
    detail: str | None = Field(repr=False)


class State(Model):
    awb: Text
    status: Text
    payment_mode: Text
    opted_out: bool
    address: Address
    next_attempt: Attempt | None


class Shipment(State):
    brand: str
    cod_amount: int
    timeline: list[Event]


class WriteResult(State):
    payment_link: str | None = Field(repr=False)


class Serviceability(Model):
    pincode: str = Field(repr=False)
    valid: bool
    serviceable: bool
