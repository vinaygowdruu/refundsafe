"""M6: each person sees and does only what the design allows."""

import re

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from conftest import ist
from refundsafe.api.app import create_web
from refundsafe.money.bank_client import BankClient
from test_people import add_user, customer_of

JSON = {"Accept": "application/json"}
ROLES = ["CUSTOMER", "OPERATIONS", "APPROVER", "AUDITOR"]


class Browser:
    """One person's browser. Reads the form token from the page, like a real one."""

    def __init__(self, app):
        self.http = TestClient(app, follow_redirects=False, base_url="http://127.0.0.1:8160")

    def login(self, user_id):
        reply = self.http.post("/login", data={"user_id": user_id, "token": self.token("/login")})
        assert reply.status_code == 303, reply.text
        return self

    def token(self, page):
        found = re.search(
            r'name="token" value="([^"]+)"', self.http.get(page, follow_redirects=True).text
        )
        return found[1] if found else ""

    def get(self, path, **headers):
        return self.http.get(path, headers=headers)

    def data(self, path):
        reply = self.http.get(path, headers=JSON)
        assert reply.status_code == 200, reply.text
        return reply.json()

    def post(self, path, page=None, **form):
        return self.http.post(path, data={"token": self.token(page or "/"), **form})


@pytest.fixture
def web(world):
    return create_web(world.app, BankClient(world.http), clock=lambda: world.now)


@pytest.fixture
def people(world, web):
    """One logged-in browser for each role."""
    world.failed_payment("UPI1", amount=1_500_000)  # waits for approval
    ids = {
        "CUSTOMER": add_user(world, "asha", "CUSTOMER", customer_of(world)),
        "OPERATIONS": add_user(world, "mina", "OPERATIONS"),
        "APPROVER": add_user(world, "ravi", "APPROVER"),
        "AUDITOR": add_user(world, "kiran", "AUDITOR"),
    }
    return {role: Browser(web).login(user_id) for role, user_id in ids.items()}


def case_id(world, ref="UPI1"):
    sql = "SELECT c.id FROM cases c JOIN payments p ON p.id = c.payment_id"
    return world.row(sql + " WHERE p.transaction_id = :r", r=ref).id


def reference(world, ref="UPI1"):
    return world.row("SELECT reference FROM cases WHERE id = :i", i=case_id(world, ref)).reference


# 6.1 Login and roles


def test_health_needs_no_login(web):
    assert Browser(web).get("/health").json() == {"ok": True}


@pytest.mark.parametrize("path", ["/", "/cases", "/cases/1", "/my", "/my/cases/RS-1"])
def test_everything_else_needs_a_login(web, path):
    reply = Browser(web).get(path)
    assert (reply.status_code, reply.headers["location"]) == (303, "/login")


@pytest.mark.parametrize(
    ("path", "allowed"),
    [
        ("/cases", {"OPERATIONS", "APPROVER", "AUDITOR"}),
        ("/cases/{id}", {"OPERATIONS", "APPROVER", "AUDITOR"}),
        ("/my", {"CUSTOMER"}),
        ("/my/cases/{ref}", {"CUSTOMER"}),
        ("/messages", {"OPERATIONS"}),
    ],
)
def test_who_may_open_each_page(world, people, path, allowed):
    path = path.format(id=case_id(world), ref=reference(world))
    for role, browser in people.items():
        assert browser.get(path).status_code == (200 if role in allowed else 403), role


ACTIONS = {
    "approval": ("APPROVER", {"decision": "approve", "reason": "x"}),
    "review": ("OPERATIONS", {"reason": "x"}),
    "other-payment": (
        "OPERATIONS",
        {"rupees": "1", "reference": "R", "paid_at": "2027-01-02T12:00", "reason": "x"},
    ),
    "other-payment/decision": ("APPROVER", {"decision": "approve", "reason": "x"}),
}


@pytest.mark.parametrize("action", ACTIONS)
def test_who_may_do_each_action(world, people, action):
    allowed, form = ACTIONS[action]
    before = world.state(case_id(world))
    for role, browser in people.items():
        if role != allowed:
            reply = browser.post(f"/cases/{case_id(world)}/{action}", **form)
            assert reply.status_code == 403, role
    assert world.state(case_id(world)) == before


def test_every_page_and_action_is_covered_above(web):
    """A new route must be added to these tests, or this one fails."""
    found = {
        (method, route.path)
        for route in web.routes
        for method in getattr(route, "methods", None) or []
        if method != "HEAD"
    }
    assert found == {
        ("GET", "/health"),
        ("GET", "/login"),
        ("POST", "/login"),
        ("POST", "/logout"),
        ("GET", "/"),
        ("GET", "/cases"),
        ("GET", "/cases/{case_id}"),
        ("GET", "/my"),
        ("GET", "/my/cases/{reference}"),
        ("POST", "/complaints"),
        ("POST", "/my/payments/{payment_id}/report"),
        ("GET", "/my/messages/{complaint_id}"),
        ("GET", "/messages"),
        ("POST", "/messages/{complaint_id}/answer"),
        *(("POST", "/cases/{case_id}/" + action) for action in ACTIONS),
    }


def test_customer_sees_only_their_own_case(world, people):
    world.failed_payment("UPI2")
    customer = people["CUSTOMER"]
    assert [c["transaction_id"] for c in customer.data("/my")["cases"]] == ["UPI1"]
    other = customer.get(f"/my/cases/{reference(world, 'UPI2')}")
    missing = customer.get("/my/cases/RS-NOTHING")
    assert other.status_code == missing.status_code == 404
    assert other.text == missing.text  # nothing shows that the other case exists


@pytest.mark.parametrize("change", ["cut", "other user", "no signature"])
def test_forged_login_cookie_is_refused(world, people, web, change):
    browser = people["CUSTOMER"]
    cookie = browser.http.cookies["session"]
    user, signature = cookie.rsplit(".", 1)
    forged = {
        "cut": cookie[:-1],
        "other user": f"{int(user) + 1}.{signature}",
        "no signature": user,
    }[change]
    other = Browser(web)
    other.http.cookies.set("session", forged)
    assert other.get("/cases").headers["location"] == "/login"


def test_login_cookie_settings(world, web):
    user = add_user(world, "mina", "OPERATIONS")
    browser = Browser(web)
    form = {"user_id": user, "token": browser.token("/login")}
    cookie = browser.http.post("/login", data=form).headers["set-cookie"].lower()
    assert "httponly" in cookie
    assert "samesite=strict" in cookie


def test_logout(people):
    browser = people["AUDITOR"]
    assert browser.post("/logout").status_code == 303
    assert browser.get("/cases").headers["location"] == "/login"


def test_changed_role_works_at_once(world, people):
    with world.owner.begin() as conn:
        conn.execute(text("UPDATE users SET role = 'AUDITOR' WHERE username = 'ravi'"))
    form = {"decision": "approve", "reason": "x"}
    reply = people["APPROVER"].post(f"/cases/{case_id(world)}/approval", **form)
    assert reply.status_code == 403


def test_changed_role_closes_pages_at_once(world, people):
    assert people["AUDITOR"].get("/cases").status_code == 200
    with world.owner.begin() as conn:
        sql = "UPDATE users SET role = 'CUSTOMER', customer_id = :c WHERE username = 'kiran'"
        conn.execute(text(sql), {"c": customer_of(world)})
    assert people["AUDITOR"].get("/cases").status_code == 403


@pytest.mark.parametrize("token", ["", "wrong", None])
def test_form_sent_from_another_website_is_refused(world, people, token):
    form = {"decision": "approve", "reason": "x"} | ({} if token is None else {"token": token})
    reply = people["APPROVER"].http.post(f"/cases/{case_id(world)}/approval", data=form)
    assert reply.status_code == 403
    assert world.state(case_id(world)) == "AWAITING_APPROVAL"


def test_one_persons_token_does_not_work_for_another(world, people):
    form = {"decision": "approve", "reason": "x", "token": people["AUDITOR"].token("/")}
    path = f"/cases/{case_id(world)}/approval"
    assert people["APPROVER"].http.post(path, data=form).status_code == 403


def test_safety_headers(people):
    headers = people["AUDITOR"].get("/cases").headers
    assert "default-src 'none'" in headers["content-security-policy"]
    assert "unsafe-inline" not in headers["content-security-policy"]
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["cache-control"] == "no-store"


# 6.2 Case list and case page


def test_list_shows_the_nearest_deadline_first(world, people):
    world.failed_payment("LATER", paid_at=ist(2027, 1, 2))
    world.failed_payment("SOONER", paid_at=ist(2026, 12, 30))
    found = [c["transaction_id"] for c in people["OPERATIONS"].data("/cases?show=all")["cases"]]
    assert found == ["SOONER", "UPI1", "LATER"]


def test_list_filters(world, people):
    world.failed_payment("UPI2")
    world.run()
    mina = people["OPERATIONS"]
    page = mina.data("/cases?show=approval")
    assert [c["transaction_id"] for c in page["cases"]] == ["UPI1"]
    assert page["counts"] == {"person": 0, "approval": 1, "working": 0, "finished": 1, "all": 2}
    assert mina.get("/cases?show=nonsense").status_code == 422


def test_list_has_pages(world, people):
    for n in range(55):
        world.failed_payment(f"P{n}")
    mina = people["OPERATIONS"]
    first, second = mina.data("/cases?show=all"), mina.data("/cases?show=all&page=2")
    assert (len(first["cases"]), len(second["cases"])) == (50, 6)
    assert not {c["id"] for c in first["cases"]} & {c["id"] for c in second["cases"]}
    assert mina.get("/cases?page=0").status_code == 422


def test_case_page_shows_the_whole_story(world, people):
    late = world.failed_payment("UPI2")
    world.set_time(ist(2027, 1, 4))
    world.run()
    case = people["AUDITOR"].data(f"/cases/{late}")
    assert case["state"] == "CLOSED"
    assert [s["to_state"] for s in case["steps"]] == [
        "OPEN",
        "READY",
        "REVERSING",
        "REVERSED",
        "COMPENSATING",
        "CLOSED",
    ]
    assert [(m["kind"], m["amount_paise"], m["status"]) for m in case["movements"]] == [
        ("REVERSAL", 200_000, "CONFIRMED"),
        ("COMPENSATION", 20_000, "CONFIRMED"),
    ]
    assert sum(e["debit_paise"] - e["credit_paise"] for e in case["ledger"]) == 0
    page = people["AUDITOR"].get(f"/cases/{late}").text
    for expected in ("₹2,000.00", "₹200.00", "2 January 2027", "BANK-", "Finished"):
        assert expected in page


def test_unknown_case(people):
    assert people["AUDITOR"].get("/cases/999999").status_code == 404


def test_customer_page_uses_plain_words(world, people):
    page = people["CUSTOMER"].get(f"/my/cases/{reference(world)}").text
    assert "checking" in page.lower()
    for hidden in ("AWAITING_APPROVAL", "worker", "user:", "Debit"):
        assert hidden not in page


# 6.3 Approval and manual review


def test_approve_from_the_browser(world, people):
    path = f"/cases/{case_id(world)}"
    reply = people["APPROVER"].post(f"{path}/approval", path, decision="approve", reason="Checked")
    assert (reply.status_code, reply.headers["location"]) == (303, path)
    world.run()
    assert world.state(case_id(world)) == "CLOSED"


def test_t8_own_refund_from_the_browser(world, people, web):
    me = Browser(web).login(add_user(world, "chitra", "APPROVER", customer_of(world)))
    path = f"/cases/{case_id(world)}"
    reply = me.post(f"{path}/approval", path, decision="approve", reason="Mine")
    assert reply.status_code == 403
    assert "own refund" in reply.text
    assert world.state(case_id(world)) == "AWAITING_APPROVAL"


@pytest.mark.parametrize("form", [{"decision": "maybe", "reason": "x"}, {"reason": "x"}])
def test_unclear_decision_is_refused(world, people, form):
    reply = people["APPROVER"].post(f"/cases/{case_id(world)}/approval", **form)
    assert reply.status_code == 422
    assert world.state(case_id(world)) == "AWAITING_APPROVAL"


def test_decline_and_review_from_the_browser(world, people):
    path = f"/cases/{case_id(world)}"
    people["APPROVER"].post(f"{path}/approval", path, decision="decline", reason="Odd")
    assert world.state(case_id(world)) == "MANUAL_REVIEW"
    assert people["OPERATIONS"].post(f"{path}/review", path, reason="Fine").status_code == 303
    assert world.state(case_id(world)) == "AWAITING_APPROVAL"


def test_refused_review_explains_why(world, people):
    path = f"/cases/{case_id(world)}"
    reply = people["OPERATIONS"].post(f"{path}/review", path, reason="x")
    assert reply.status_code == 409
    assert "not waiting for a person" in reply.text


def test_paid_another_way_from_the_browser(world, people):
    refused = world.failed_payment("UPI2")
    world.fault("REFUSE")
    world.run()
    path = f"/cases/{refused}"
    form = {"reference": "NEFT-1", "paid_at": "2027-01-02T12:00", "reason": "Closed account"}
    mina, ravi = people["OPERATIONS"], people["APPROVER"]
    wrong = mina.post(f"{path}/other-payment", path, rupees="1999.99", **form)
    assert wrong.status_code == 409
    assert "2,000.00" in wrong.text
    assert mina.post(f"{path}/other-payment", path, rupees="2,000", **form).status_code == 303
    assert "NEFT-1" in ravi.get(path).text
    form = {"decision": "approve", "reason": "Seen"}
    assert ravi.post(f"{path}/other-payment/decision", path, **form).status_code == 303
    assert world.state(refused) == "PAID_ANOTHER_WAY"


@pytest.mark.parametrize("rupees", ["", "abc", "-5", "0", "1.005", "NaN", "1e5", "Infinity"])
def test_strange_amounts_are_refused(world, people, rupees):
    form = {"reference": "R", "paid_at": "2027-01-02T12:00", "reason": "x", "rupees": rupees}
    reply = people["OPERATIONS"].post(f"/cases/{case_id(world)}/other-payment", **form)
    assert reply.status_code == 422


def test_strange_date_is_refused(world, people):
    form = {"reference": "R", "paid_at": "yesterday", "reason": "x", "rupees": "1"}
    reply = people["OPERATIONS"].post(f"/cases/{case_id(world)}/other-payment", **form)
    assert reply.status_code == 422


def test_buttons_appear_only_for_those_who_can_use_them(world, people, web):
    path = f"/cases/{case_id(world)}"
    form = 'action="/cases/{}/{}"'
    approval = form.format(case_id(world), "approval")
    assert approval in people["APPROVER"].get(path).text
    for role in ("OPERATIONS", "AUDITOR"):
        assert "<form" not in people[role].get(path).text.split("<main")[1]
    me = Browser(web).login(add_user(world, "chitra", "APPROVER", customer_of(world)))
    page = me.get(path).text
    assert approval not in page
    assert "your own refund" in page


# 6.4 Masking


def test_no_customer_details_on_staff_screens(world, people):
    path = f"/cases/{case_id(world)}"
    people["APPROVER"].post(
        f"{path}/approval", path, decision="decline", reason="Called 98765 43210, no answer"
    )
    for role in ("OPERATIONS", "APPROVER", "AUDITOR"):
        for page in (path, "/cases?show=all"):
            for reply in (people[role].get(page), people[role].get(page, **JSON)):
                assert "43210" not in reply.text
                assert "Asha" not in reply.text
    assert "XXXXXX3210" in people["AUDITOR"].get(path).text
    stored = world.row("SELECT string_agg(reason, ' ') AS r FROM audit_events").r
    assert "43210" not in stored  # it is not even saved


def test_text_from_people_cannot_run_as_code(world, people):
    path = f"/cases/{case_id(world)}"
    attack = "<script>alert(1)</script>"
    people["APPROVER"].post(f"{path}/approval", path, decision="decline", reason=attack)
    page = people["AUDITOR"].get(path).text
    assert attack not in page
    assert "&lt;script&gt;" in page


def test_errors_do_not_show_inside_details(world, people, web, monkeypatch):
    from refundsafe.api import pages

    def broken(*args, **kwargs):
        raise RuntimeError("password=secret 9876543210")

    monkeypatch.setattr(pages, "read_case", broken)
    client = TestClient(web, raise_server_exceptions=False, base_url="http://127.0.0.1:8160")
    client.cookies = people["AUDITOR"].http.cookies
    reply = client.get(f"/cases/{case_id(world)}")
    assert reply.status_code == 500
    assert "secret" not in reply.text
