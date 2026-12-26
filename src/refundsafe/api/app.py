"""The web app. It can record decisions, but it can never move money."""

import hashlib
import hmac
import logging
import re
import secrets
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path as FilePath
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Form, HTTPException, Path, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import Engine, Row, text
from starlette.exceptions import HTTPException as WebError
from starlette.middleware.trustedhost import TrustedHostMiddleware

from refundsafe.api import pages, words
from refundsafe.cases.approvals import decide_approval
from refundsafe.cases.other_payment import (
    PaymentRefused,
    decide_other_payment,
    propose_other_payment,
)
from refundsafe.cases.people import NotAllowed
from refundsafe.cases.review import ReviewRefused, review_case
from refundsafe.complaints.handle import AlreadyAnswered, Desk, NotTheirs, TooMany
from refundsafe.money.amount import rupees_to_paise
from refundsafe.money.bank_client import BankClient
from refundsafe.reader.client import NoReader, Reader
from refundsafe.rules.engine import INDIA

HERE = FilePath(__file__).parent
STAFF = ("OPERATIONS", "APPROVER", "AUDITOR")
FIRST_LIST = {"OPERATIONS": "person", "APPROVER": "approval", "AUDITOR": "all"}
HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'self'; script-src 'self'; form-action 'self';"
        " frame-ancestors 'none'; base-uri 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
    "Cache-Control": "no-store",
}
log = logging.getLogger("refundsafe.web")

CaseId = Annotated[int, Path(ge=1, lt=2**62)]
Reason = Annotated[str, Form(max_length=500)]
Decision = Annotated[Literal["approve", "decline"], Form()]


class LoginNeeded(Exception):
    pass


def to_paise(rupees: str) -> int:
    try:
        return rupees_to_paise(rupees)
    except ValueError as error:
        raise HTTPException(422, "The amount must look like 1,400 or 1400.50") from error


def to_time(value: str) -> datetime:
    try:
        moment = datetime.fromisoformat(value)
    except ValueError as error:
        raise HTTPException(422, "The date and time could not be read") from error
    return moment if moment.tzinfo else moment.replace(tzinfo=INDIA)


def create_web(
    engine: Engine,
    bank: BankClient,
    *,
    clock: Callable[[], datetime],
    reader: Reader | None = None,
    stopwatch: Callable[[], float] = time.monotonic,
) -> FastAPI:
    desk = Desk(engine, bank, reader or NoReader(), clock=clock, stopwatch=stopwatch)
    app = FastAPI(title="RefundSafe", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    templates = Jinja2Templates(directory=HERE / "templates")
    templates.env.globals["words"] = words
    secret = secrets.token_bytes(32)  # new at each start, so a restart logs everyone out

    def sign(purpose: str) -> str:
        return hmac.new(secret, purpose.encode(), hashlib.sha256).hexdigest()

    def same(given: str, expected: str) -> bool:
        return hmac.compare_digest(given.encode(), expected.encode())

    def show(request: Request, page: str, data: dict, user: Row | None = None, status: int = 200):
        accepts = request.headers.get("accept", "")
        if "application/json" in accepts and "text/html" not in accepts:
            return JSONResponse(jsonable_encoder(data), status)
        token = sign(f"form:{user.id}") if user else sign("form:login")
        return templates.TemplateResponse(
            request, page, {**data, "user": user, "token": token, "now": clock()}, status
        )

    # Who is asking?

    def logged_in(request: Request) -> Row:
        user_id, _, signature = request.cookies.get("session", "").partition(".")
        if not user_id.isdecimal() or not same(signature, sign(f"session:{user_id}")):
            raise LoginNeeded
        with engine.connect() as conn:  # read each time, so a changed role works at once
            user = conn.execute(
                text("SELECT * FROM users WHERE id = :id"), {"id": int(user_id)}
            ).one_or_none()
        if user is None:
            raise LoginNeeded
        request.state.user = user
        return user

    User = Annotated[Row, Depends(logged_in)]

    def allow(*roles: str, form: bool = False):
        def check(user: User) -> Row:
            if user.role not in roles:
                raise HTTPException(403, "Your role does not allow this")
            return user

        def check_form(user: User, token: Annotated[str, Form()] = "") -> Row:
            if not same(token, sign(f"form:{user.id}")):
                raise HTTPException(403, "This form is out of date. Go back and try again")
            return check(user)

        return Depends(check_form if form else check)

    # Pages

    @app.get("/health")
    def health() -> dict:
        return {"ok": True}

    @app.get("/login")
    def login_page(request: Request) -> Response:
        with engine.connect() as conn:
            users = conn.execute(text("SELECT id, username, role FROM users ORDER BY id")).all()
        return show(request, "login.html", {"users": [dict(u._mapping) for u in users]})

    @app.post("/login")
    def login(user_id: Annotated[int, Form()], token: Annotated[str, Form()] = "") -> Response:
        if not same(token, sign("form:login")):
            raise HTTPException(403, "This form is out of date. Go back and try again")
        reply = RedirectResponse("/", 303)
        value = f"{user_id}.{sign(f'session:{user_id}')}"
        reply.set_cookie("session", value, httponly=True, samesite="strict")
        return reply

    @app.post("/logout")
    def logout(user: Annotated[Row, allow("CUSTOMER", *STAFF, form=True)]) -> Response:
        reply = RedirectResponse("/login", 303)
        reply.delete_cookie("session")
        return reply

    @app.get("/")
    def home(user: User) -> Response:
        return RedirectResponse("/my" if user.role == "CUSTOMER" else "/cases", 303)

    @app.get("/cases")
    def case_list(
        request: Request,
        user: Annotated[Row, allow(*STAFF)],
        show_: Annotated[
            Literal["person", "approval", "working", "finished", "all"] | None,
            Query(alias="show"),
        ] = None,
        page: Annotated[int, Query(ge=1, le=1_000_000)] = 1,
    ) -> Response:
        with engine.connect() as conn:
            data = pages.read_list(conn, show_ or FIRST_LIST[user.role], page)
        return show(request, "cases.html", data, user)

    @app.get("/cases/{case_id}")
    def case_page(
        request: Request, case_id: CaseId, user: Annotated[Row, allow(*STAFF)]
    ) -> Response:
        with engine.connect() as conn:
            data = pages.read_case(conn, case_id, user)
        if data is None:
            raise HTTPException(404, "There is no such case")
        return show(request, "case.html", data, user)

    @app.get("/my")
    def my_list(request: Request, user: Annotated[Row, allow("CUSTOMER")]) -> Response:
        with engine.connect() as conn:
            data = {
                "cases": pages.read_my_list(conn, user.customer_id),
                "payments": pages.read_my_payments(conn, user.customer_id, with_cases=False),
            }
        return show(request, "my_list.html", data, user)

    @app.get("/my/cases/{reference}")
    def my_case(
        request: Request, reference: str, user: Annotated[Row, allow("CUSTOMER")]
    ) -> Response:
        with engine.connect() as conn:
            data = pages.read_my_case(conn, user.customer_id, reference)
        if data is None:
            raise HTTPException(404, "We couldn't find this case in your account")
        return show(request, "my_case.html", data, user)

    # Messages from customers

    def answered(complaint_id: int) -> Response:
        return RedirectResponse(f"/my/messages/{complaint_id}", 303)

    @app.post("/complaints")
    def send_message(
        user: Annotated[Row, allow("CUSTOMER", form=True)],
        message: Annotated[str, Form(max_length=1000)],
    ) -> Response:
        message = message.replace("\x00", "").strip()
        if not message:
            raise HTTPException(422, "Please write a message, or choose a payment from the list")
        return answered(desk.receive(user.customer_id, message))

    @app.post("/my/payments/{payment_id}/report")
    def report_payment(
        payment_id: CaseId, user: Annotated[Row, allow("CUSTOMER", form=True)]
    ) -> Response:
        return answered(desk.choose(user.customer_id, payment_id))

    @app.get("/my/messages/{complaint_id}")
    def my_message(
        request: Request, complaint_id: CaseId, user: Annotated[Row, allow("CUSTOMER")]
    ) -> Response:
        with engine.connect() as conn:
            data = pages.read_my_message(conn, user.customer_id, complaint_id)
        if data is None:
            raise NotTheirs
        return show(request, "my_message.html", data, user)

    @app.get("/messages")
    def message_list(request: Request, user: Annotated[Row, allow("OPERATIONS")]) -> Response:
        with engine.connect() as conn:
            data = {"messages": pages.read_messages(conn)}
        return show(request, "messages.html", data, user)

    @app.post("/messages/{complaint_id}/answer")
    def answer_message(
        complaint_id: CaseId,
        user: Annotated[Row, allow("OPERATIONS", form=True)],
        reason: Reason,
        payment_id: Annotated[str, Form(pattern=r"^[0-9]{0,18}$")] = "",
    ) -> Response:
        desk.answer(complaint_id, user, int(payment_id) if payment_id else None, reason)
        return RedirectResponse("/messages", 303)

    # Decisions

    def back(case_id: int) -> Response:
        return RedirectResponse(f"/cases/{case_id}", 303)

    @app.post("/cases/{case_id}/approval")
    def approval(
        case_id: CaseId,
        user: Annotated[Row, allow("APPROVER", form=True)],
        decision: Decision,
        reason: Reason,
    ) -> Response:
        with engine.begin() as conn:
            decide_approval(
                conn, case_id, user.id, approved=decision == "approve", reason=reason, now=clock()
            )
        return back(case_id)

    @app.post("/cases/{case_id}/review")
    def review(
        case_id: CaseId, user: Annotated[Row, allow("OPERATIONS", form=True)], reason: Reason
    ) -> Response:
        review_case(engine, bank, case_id, user.id, reason=reason, now=clock())
        return back(case_id)

    @app.post("/cases/{case_id}/other-payment")
    def other_payment(
        case_id: CaseId,
        user: Annotated[Row, allow("OPERATIONS", form=True)],
        rupees: Annotated[str, Form(max_length=30)],
        reference: Annotated[str, Form(max_length=60)],
        paid_at: Annotated[str, Form(max_length=40)],
        reason: Reason,
    ) -> Response:
        amount, moment = to_paise(rupees), to_time(paid_at)
        with engine.begin() as conn:
            propose_other_payment(
                conn,
                case_id,
                user.id,
                amount=amount,
                reference=reference,
                paid_at=moment,
                reason=reason,
                now=clock(),
            )
        return back(case_id)

    @app.post("/cases/{case_id}/other-payment/decision")
    def other_payment_decision(
        case_id: CaseId,
        user: Annotated[Row, allow("APPROVER", form=True)],
        decision: Decision,
        reason: Reason,
    ) -> Response:
        decide_other_payment(
            engine,
            bank,
            case_id,
            user.id,
            approved=decision == "approve",
            reason=reason,
            now=clock(),
        )
        return back(case_id)

    # When something is refused or goes wrong

    def problem(request: Request, status: int, message: str) -> Response:
        user = getattr(request.state, "user", None)
        found = re.fullmatch(r"/cases/(\d+)/.+", request.url.path)
        data = {"message": message, "back": f"/cases/{found[1]}" if found else "/"}
        return show(request, "problem.html", data, user, status)

    @app.exception_handler(LoginNeeded)
    def login_needed(request: Request, error: LoginNeeded) -> Response:
        return RedirectResponse("/login", 303)

    @app.exception_handler(WebError)
    def web_error(request: Request, error: WebError) -> Response:
        return problem(request, error.status_code, str(error.detail))

    @app.exception_handler(RequestValidationError)
    def wrong_input(request: Request, error: RequestValidationError) -> Response:
        return problem(request, 422, "Something in the form or address is missing or wrong")

    @app.exception_handler(NotAllowed)
    def not_allowed(request: Request, error: NotAllowed) -> Response:
        return problem(request, 403, str(error))

    @app.exception_handler(NotTheirs)
    def not_theirs(request: Request, error: NotTheirs) -> Response:
        return problem(request, 404, "We couldn't find this in your account")

    @app.exception_handler(TooMany)
    def too_many(request: Request, error: TooMany) -> Response:
        return problem(request, 429, str(error))

    @app.exception_handler(AlreadyAnswered)
    @app.exception_handler(ReviewRefused)
    @app.exception_handler(PaymentRefused)
    def refused(request: Request, error: Exception) -> Response:
        return problem(request, 409, str(error))

    @app.exception_handler(Exception)
    def unexpected(request: Request, error: Exception) -> Response:
        log.error("Unexpected problem on %s", request.url.path, exc_info=error)
        return problem(request, 500, "Something went wrong here. Nothing was changed")

    @app.middleware("http")
    async def add_headers(request: Request, call_next) -> Response:
        response = await call_next(request)
        response.headers.update(HEADERS)
        return response

    return app
