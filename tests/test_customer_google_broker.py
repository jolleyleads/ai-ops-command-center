import pytest
from urllib.parse import urlsplit, parse_qs
from src.customer_google_broker import (
    callback_redirect, create_state, customer_origin, tenant_key, validate_state,
)

T1 = "a" * 20
T2 = "b" * 20
MASTER = "broker-local-test-master-key-with-enough-entropy"
NOW = 1775000040


def make_state(tenant=T1):
    return create_state(tenant, tenant_key(MASTER, tenant), now=NOW)


def lookup(tenant):
    return customer_origin(tenant)


def test_two_tenants_cannot_sign_for_each_other():
    forged = create_state(T2, tenant_key(MASTER, T1), now=NOW)
    assert validate_state(forged, lambda name: tenant_key(MASTER, name), NOW) is None
    assert validate_state(make_state(), lambda name: tenant_key(MASTER, name), NOW) == T1


@pytest.mark.parametrize("age", [-1, 601])
def test_stale_or_future_state_does_not_route(age):
    assert callback_redirect(MASTER, make_state(), {"code": "example"}, lookup, NOW+age) is None


def test_redirect_is_derived_and_requires_verified_url():
    state = make_state()
    assert callback_redirect(MASTER, state, {"code": "abc"}, lambda _: None, NOW) is None
    assert callback_redirect(MASTER, state, {"code": "abc"}, lambda _: customer_origin(T2), NOW) is None
    link = callback_redirect(MASTER, state, {"code": "a/b+c", "next": "https://other.invalid"}, lookup, NOW)
    assert link.startswith(customer_origin(T1) + "/oauth/google/customer-return?")
    assert parse_qs(urlsplit(link).query) == {"code": ["a/b+c"], "state": [state]}


def test_wrong_master_or_customer_mutation_does_not_route():
    old = make_state()
    assert callback_redirect(MASTER+"x", old, {"code": "abc"}, lookup, NOW) is None
    assert callback_redirect(MASTER, old.replace(T1, T2), {"code": "abc"}, lookup, NOW) is None


def test_denial_is_sanitized():
    state = make_state()
    link = callback_redirect(MASTER, state, {"error":"https://untrusted.test","error_description":"ignore"}, lookup, NOW)
    assert parse_qs(urlsplit(link).query) == {"error":["google_denied"],"state":[state]}


def test_tenant_sign_in_rejects_other_google_account_and_requires_browser(monkeypatch):
    from unittest.mock import Mock
    from commercial_app import app
    from src import customer_google_flow as flow

    var = {"AUTOMAKE_CUSTOMER_INSTANCE": "true", "AUTOMAKE_CUSTOMER_ID": T1,
           "AUTOMAKE_CUSTOMER_EMAIL": "customer@example.com",
           "AUTOMAKE_GOOGLE_TENANT_KEY": tenant_key(MASTER, T1),
           "AUTOMAKE_GOOGLE_BROKER_CALLBACK": "https://automakeai.live/oauth/google/callback",
           "OPERATOR_CONTROL_TOKEN": "fixture-only-proof-key", "GOOGLE_CLIENT_ID": "fake-client",
           "GOOGLE_CLIENT_SECRET": "fake-google-secret"}
    for key, val in var.items():
        monkeypatch.setenv(key, val)
    monkeypatch.setattr(app, "secret_key", "fixture-only-session-key")
    base = customer_origin(T1)
    c = app.test_client()
    assert c.get("/connect/gmail", base_url=base).status_code == 401
    response = c.get("/auth/google", base_url=base)
    assert response.status_code == 303
    query = parse_qs(urlsplit(response.location).query)
    assert query["scope"] == ["openid email"]
    assert query["code_challenge_method"] == ["S256"]
    params = {"code": "synthetic", "state":query["state"][0]}
    post = Mock()
    post.return_value.json.return_value = {"id_token":"mock-id-token"}
    monkeypatch.setattr(flow.requests, "post", post)
    assert app.test_client().get("/oauth/google/customer-return", base_url=base, query_string=params).status_code == 400
    post.assert_not_called()
    with c.session_transaction(base_url=base) as owner_session:
        nonce = owner_session["tenant_google_pending"]["nonce"]
    verify = Mock(return_value={"nonce":nonce,"email_verified":True,"sub":"test-sub","email":"someone@example.com"})
    monkeypatch.setattr(flow, "verify_oauth2_token", verify)
    assert c.get("/oauth/google/customer-return", base_url=base, query_string=params).status_code == 403
    assert c.get("/auth/session", base_url=base).json["signed_in"] is False
    assert c.get("/oauth/google/customer-return", base_url=base, query_string=params).status_code == 400


def test_controller_routes_only_verified_tenant_and_never_exchanges_code(monkeypatch):
    from unittest.mock import Mock
    from commercial_app import app
    from src import customer_google_flow as flow
    monkeypatch.delenv("AUTOMAKE_CUSTOMER_INSTANCE", raising=False)
    monkeypatch.setenv("AUTOMAKE_GOOGLE_BROKER_KEY", MASTER)
    post = Mock(side_effect=AssertionError("customer code cannot be exchanged by controller"))
    monkeypatch.setattr(flow.requests, "post", post)
    monkeypatch.setitem(app.extensions, "automake_customer_google_route", lambda t: customer_origin(t) if t == T1 else None)
    c = app.test_client()
    path = "/oauth/google/callback"
    assert c.get(path, query_string={"state":create_state(T2, tenant_key(MASTER, T2)), "code":"fake"}).status_code == 400
    response = c.get(path, query_string={"state":create_state(T1, tenant_key(MASTER, T1)), "code":"fake"})
    assert response.status_code == 303 and response.location.startswith(customer_origin(T1))
    assert response.headers["Cache-Control"] == "no-store"
    post.assert_not_called()


def test_pilot_uses_exact_render_host_and_does_not_route_to_live_broker(monkeypatch):
    from commercial_app import app
    origin = "https://automake-isolation-pilot-123a.onrender.com"
    for key, value in {
        "AUTOMAKE_CUSTOMER_INSTANCE":"true", "AUTOMAKE_CUSTOMER_ID":T1,
        "AUTOMAKE_CUSTOMER_EMAIL":"pilot@example.com", "AUTOMAKE_PILOT_LOCAL_CALLBACK":"true",
        "RENDER_EXTERNAL_URL":origin, "AUTOMAKE_GOOGLE_TENANT_KEY":tenant_key(MASTER,T1),
        "GOOGLE_CLIENT_ID":"pilot-client", "GOOGLE_CLIENT_SECRET":"pilot-only-secret",
        "AUTOMAKE_GOOGLE_BROKER_CALLBACK":"https://automakeai.live/oauth/google/callback",
    }.items():
        monkeypatch.setenv(key,value)
    monkeypatch.setattr(app,"secret_key","fixture-pilot-key")
    c=app.test_client()
    result=c.get("/auth/google",base_url=origin)
    assert result.status_code==303
    params=parse_qs(urlsplit(result.location).query)
    assert params["redirect_uri"]==[origin+"/oauth/google/callback"]
    assert c.get("/auth/google",base_url="https://automakeai.live").status_code==400
    bad = c.get("/oauth/google/callback", base_url=origin, query_string={"state":params["state"][0],"error":"access_denied"})
    assert bad.status_code==400 and b"cancelled" in bad.data
