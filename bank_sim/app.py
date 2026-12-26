"""The bank's web API. Paths under /sim control the simulation and are not part of the bank."""

import json
import time
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import FastAPI, HTTPException, Response
from pydantic import AwareDatetime, BaseModel, Field, StrictInt, model_validator
from sqlalchemy import Engine, text

from bank_sim.database import create_tables
from bank_sim.faults import FAULTS, Fault, Op, pick_fault
from bank_sim.payments import Conflict, UnknownPayment, find, move

Paise = Annotated[StrictInt, Field(gt=0)]
Name = Annotated[str, Field(min_length=1, max_length=100)]
Status = Literal["FAILED", "PENDING", "SUCCEEDED"]


class MoveRequest(BaseModel):
    key: Name
    transaction_id: Name
    amount_paise: Paise


class PaymentIn(BaseModel):
    transaction_id: Name
    kind: Literal["TRANSFER", "MERCHANT"]
    amount_paise: Paise
    status: Status
    paid_at: AwareDatetime


class PaymentStatus(BaseModel):
    status: Status


class FaultIn(BaseModel):
    fault: Fault
    op: Op = Op.PAY
    key: Name | None = None

    @model_validator(mode="after")
    def fault_fits_the_request(self):
        if self.fault not in FAULTS[self.op]:
            raise ValueError(f"{self.fault} cannot happen to a {self.op} request")
        return self


class SettingsIn(BaseModel):
    clock: AwareDatetime | None = None
    clock_speed: float = Field(0, ge=0)  # 0: the clock stands still
    hang_seconds: float = Field(5, ge=0)
    slow_seconds: float = Field(3, ge=0)
    seed: int | None = None
    rates: dict[Fault, Annotated[float, Field(ge=0, le=1)]] = {}
    forget_after_hours: float | None = Field(None, gt=0)

    @model_validator(mode="after")
    def rates_fit_in_one(self):
        for faults in FAULTS.values():
            if sum(self.rates.get(f, 0) for f in faults) > 1:
                raise ValueError("The rates for one kind of request add up to more than 1")
        return self


def create_app(engine: Engine) -> FastAPI:
    create_tables(engine)
    app = FastAPI(title="Simulated bank")

    def start(op: Op, key: str):
        """Save the request before anything else, so a lost reply still leaves a trace."""
        with engine.begin() as conn:
            settings = conn.execute(text("SELECT * FROM sim_settings")).one()
            return settings, pick_fault(conn, op, key, settings.seed, settings.rates)

    def no_reply(settings) -> HTTPException:
        time.sleep(settings.hang_seconds)
        return HTTPException(504, "No reply")

    def pay(kind: str, request: MoveRequest, response: Response) -> dict:
        settings, fault = start(Op.PAY, request.key)
        if fault is Fault.TIMEOUT_BEFORE:
            raise no_reply(settings)
        if fault is Fault.TRAVELLING:
            time.sleep(settings.hang_seconds)
        try:
            with engine.begin() as conn:
                result = move(
                    conn,
                    kind=kind,
                    key=request.key,
                    transaction_id=request.transaction_id,
                    amount=request.amount_paise,
                    settings=settings,
                    refuse=fault is Fault.REFUSE,
                    slow=fault is Fault.SLOW,
                )
        except UnknownPayment as error:
            raise HTTPException(404, "Unknown payment") from error
        except Conflict as error:
            raise HTTPException(409, {"code": error.code, "existing": error.existing}) from error
        if fault is Fault.TIMEOUT_AFTER:
            raise no_reply(settings)
        if fault is Fault.TRAVELLING:
            raise HTTPException(504, "No reply")
        if result["status"] == "IN_PROGRESS":
            response.status_code = 202
        return result

    @app.post("/reversals")
    def reversals(request: MoveRequest, response: Response) -> dict:
        return pay("REVERSAL", request, response)

    @app.post("/credits")
    def credits(request: MoveRequest, response: Response) -> dict:
        return pay("CREDIT", request, response)

    @app.get("/movements/{key}")
    def movement(key: str) -> dict:
        settings, fault = start(Op.STATUS, key)
        if fault is Fault.NO_REPLY:
            raise no_reply(settings)
        with engine.begin() as conn:
            result = find(conn, key, settings)
        if result is None:
            raise HTTPException(404, "Unknown key")
        return result

    @app.get("/payments/{transaction_id}")
    def payment(transaction_id: str) -> dict:
        with engine.connect() as conn:
            row = conn.execute(
                text("SELECT * FROM bank_payments WHERE transaction_id = :id"),
                {"id": transaction_id},
            ).one_or_none()
        if row is None:
            raise HTTPException(404, "Unknown payment")
        return dict(row._mapping)

    @app.get("/health")
    def health() -> dict:
        return {"ok": True}

    @app.post("/sim/payments", status_code=201)
    def add_payment(payment: PaymentIn) -> None:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO bank_payments"
                    " (transaction_id, kind, amount_paise, status, paid_at)"
                    " VALUES (:transaction_id, :kind, :amount_paise, :status, :paid_at)"
                ),
                payment.model_dump(),
            )

    @app.patch("/sim/payments/{transaction_id}")
    def change_payment(transaction_id: str, change: PaymentStatus) -> None:
        with engine.begin() as conn:
            changed = conn.execute(
                text("UPDATE bank_payments SET status = :s WHERE transaction_id = :id"),
                {"s": change.status, "id": transaction_id},
            )
            if changed.rowcount == 0:
                raise HTTPException(404, "Unknown payment")

    @app.post("/sim/faults", status_code=201)
    def add_fault(fault: FaultIn) -> None:
        with engine.begin() as conn:
            conn.execute(
                text("INSERT INTO sim_faults (op, fault, key) VALUES (:op, :fault, :key)"),
                fault.model_dump(),
            )

    @app.put("/sim/settings")
    def change_settings(settings: SettingsIn) -> None:
        """Change only the settings that were sent."""
        values = settings.model_dump(exclude_unset=True)
        if "rates" in values:
            values["rates"] = json.dumps(values["rates"])
        if not values:
            return
        if "clock" in values:
            values["clock_set_at"] = datetime.now(UTC)
        # The names come from SettingsIn, never from the request.
        columns = ", ".join(f"{name} = :{name}" for name in values)
        with engine.begin() as conn:
            conn.execute(text(f"UPDATE sim_settings SET {columns}"), values)  # noqa: S608

    return app
