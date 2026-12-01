"""Signing in and out over HTTP — item `#248`, decision `#364`.

Driven end to end rather than asserted about, because most of what makes browser sign-in
safe is *where* things happen rather than what they compute: which resolver wins when two
credentials arrive, whether a route with no principal is rate-limited, and whether a cookie
carries the attributes that make it a CSRF defence rather than a liability.
"""

import datetime
import email.utils
import typing
import urllib.parse
import uuid

import fastapi
import httpx
import pytest
import sqlalchemy
import sqlalchemy.orm

import api_support
import subroutine.api.limits
import subroutine.api.security
import subroutine.api.sessions
import subroutine.api.web
import subroutine.config
import subroutine.db.models.identity
import subroutine.db.types
import subroutine.domain.authentication
import subroutine.domain.sessions
import subroutine.domain.users
import subroutine.domain.workspaces
import subroutine.permissions


class Setup(typing.NamedTuple):
	"""Somebody who could sign in, and an application to do it through."""

	application: fastapi.FastAPI
	user: subroutine.db.models.identity.User


@pytest.fixture
def setup (session: sqlalchemy.orm.Session) -> Setup:
	"""Create a person with a workspace, and an app bound to the test's transaction."""

	user = subroutine.domain.users.create(
		session, username=f"caller-{uuid.uuid4().hex[:8]}", display_name="The Caller"
	)
	subroutine.domain.workspaces.create(
		session, slug=f"ws-{uuid.uuid4().hex[:8]}", title="Work", owner=user
	)

	return Setup(
		application=api_support.build_app(api_support.factory_for(session)), user=user
	)


def _link (
	session: sqlalchemy.orm.Session, user: subroutine.db.models.identity.User
) -> str:
	"""Mint a sign-in link's secret directly, as `subroutine login link` would."""

	_row, secret = subroutine.domain.sessions.mint_link(session, user=user)

	return secret


def _confirmed (
	application: fastapi.FastAPI,
	secret: str,
	*,
	sent: dict[str, str] | None = None,
	cookies: dict[str, str] | None = None,
	follow_redirects: bool = False,
) -> httpx.Response:
	"""Post a link back as the page it opened does, from this instance's own origin unless told."""

	return api_support.call(
		application,
		"POST",
		subroutine.api.sessions.SIGN_IN,
		content=urllib.parse.urlencode({subroutine.api.sessions.LINK_PARAMETER: secret}),
		headers={
			"content-type": subroutine.api.sessions.FORM_ENCODING,
			**({"origin": api_support.BASE_URL} if sent is None else sent),
		},
		cookies=cookies,
		follow_redirects=follow_redirects,
	)


def _spend (
	application: fastapi.FastAPI, secret: str, *, follow_redirects: bool = False
) -> httpx.Response:
	"""Open a link as a browser signed in as nobody, press its page's button, and return that.

	**Two requests since `SR#4393`**: opening a link asks first, and the page's form posts it
	back to be spent, from this instance's own origin as a browser sends it under
	``strict-origin``.
	"""

	asked = api_support.call(
		application, "GET", f"/signin?link={secret}", follow_redirects=False
	)

	assert asked.status_code == 200, asked.text

	return _confirmed(application, secret, follow_redirects=follow_redirects)


def _cookie (application: fastapi.FastAPI, secret: str) -> str:
	"""Sign in and return the session cookie the browser was handed."""

	answer = _spend(application, secret)

	assert answer.status_code == 303, answer.text

	return answer.cookies[subroutine.api.security.SESSION_COOKIE]


def test_a_link_is_exchanged_for_a_cookie_and_a_redirect (
	session: sqlalchemy.orm.Session, setup: Setup
) -> None:
	"""303 rather than 200, so the credential leaves the address bar.

	A URL holding a secret that stays on screen is one somebody bookmarks or screenshots, and
	a person cannot tell a spent secret from a live one by looking at it.
	"""

	answer = _spend(setup.application, _link(session, setup.user))

	assert answer.status_code == 303
	assert answer.headers["location"] == subroutine.api.sessions.LANDING
	assert subroutine.api.security.SESSION_COOKIE in answer.cookies


def test_the_cookie_authenticates_the_next_request (
	session: sqlalchemy.orm.Session, setup: Setup
) -> None:
	"""§7.5's claim that a new kind of credential is "a new resolver rather than a change to
	every endpoint" was checked rather than believed. This is the check."""

	held = _cookie(setup.application, _link(session, setup.user))

	answer = api_support.call(
		setup.application,
		"GET",
		"/v1/me",
		cookies={subroutine.api.security.SESSION_COOKIE: held},
	)

	assert answer.status_code == 200
	assert answer.json()["user"]["username"] == setup.user.username
	assert answer.json()["credential"]["kind"] == "web_session"


def test_the_browser_is_handed_the_expiry_the_row_now_carries (
	session: sqlalchemy.orm.Session, setup: Setup
) -> None:
	"""**`SR#1671`, and this is the half a domain test structurally cannot see.**

	The cookie is *persistent* — ``set_session_cookie`` writes ``expires=`` — so it carries the
	same absolute moment the row does. Sliding the row alone is worse than sliding neither: the
	browser deletes a cookie for a session this instance still considers good, and the reader is
	signed out at a moment nothing on either side explains.

	So the assertion is that the two **agree**, rather than that either of them moved. Driven
	over HTTP because the header is the whole of what the API layer adds.
	"""

	held = _cookie(setup.application, _link(session, setup.user))

	model = subroutine.db.models.identity.WebSession
	opened = session.scalars(sqlalchemy.select(model)).one()

	# A week of the tab sitting there: last used long ago, and counting down towards a date a
	# week nearer than a fresh sign-in would buy.
	week = datetime.timedelta(days=7)
	opened.last_used_at = subroutine.db.types.utcnow() - week
	opened.expires_at = opened.expires_at - week
	session.flush()

	stale = opened.expires_at

	answer = api_support.call(
		setup.application,
		"GET",
		"/v1/me",
		cookies={subroutine.api.security.SESSION_COOKIE: held},
	)

	assert answer.status_code == 200

	session.expire(opened)

	assert opened.expires_at > stale, "the row did not slide, so this is not testing the cookie"

	sent = answer.headers.get("set-cookie")

	assert sent is not None, (
		"the response carried no cookie, so the browser is still holding one that expires "
		"before the session this instance thinks is alive"
	)

	renewed = email.utils.parsedate_to_datetime(
		sent.split("expires=")[1].split(";")[0]
	)

	# **To the second**, because a cookie's expiry has no finer resolution than that — the
	# comparison is that they are the same moment, not that they are the same value.
	assert abs((renewed - opened.expires_at).total_seconds()) < 1, (
		f"the browser was told {renewed} and the row says {opened.expires_at}, so one of them "
		f"will end the session while the other still considers it good"
	)


def test_a_bearer_token_is_never_handed_back_as_a_cookie (
	session: sqlalchemy.orm.Session, setup: Setup
) -> None:
	"""**`SR#1671` reaches browser sessions and nothing else.**

	A token was put in the request deliberately by whoever sent it; answering with it as a
	``Set-Cookie`` would move an agent's credential into a browser's cookie jar, where
	``SameSite`` and the CSRF rule above are the only things standing between it and any page
	that can reach this instance.

	**Two guards stand between here and that, and only one of them is this test's.** Deleting
	the *session* check alone does not reach this case — a request with no cookie returns at
	the check below it — so what this catches is the widening rather than the omission: somebody
	deciding that every authenticated response should carry the cookie back, which is a
	simplification that looks tidier and is the whole defect. Falsified that way rather than by
	removing a null check that turns out to be carried by its neighbour.
	"""

	_row, issued = subroutine.domain.authentication.issue_token(
		session, user=setup.user, title="An agent"
	)

	answer = api_support.call(
		setup.application,
		"GET",
		"/v1/me",
		headers={"authorization": f"Bearer {issued.value.get_secret_value()}"},
	)

	assert answer.status_code == 200
	assert "set-cookie" not in answer.headers, (
		"a bearer token came back as a cookie, so an API credential is now something a "
		"browser will attach to requests nobody asked it to make"
	)


def test_the_cookie_is_httponly_and_samesite_lax (
	session: sqlalchemy.orm.Session, setup: Setup
) -> None:
	"""``SameSite`` is the actual CSRF defence here, and this is what asserts it exists.

	Decision `#364` measured why it is needed now and was not before: 14 mutating routes take
	no request body and **six of them are POSTs**, which a cross-site form can send with no
	preflight — so CORS never sees them and the cookie's own attribute is the whole defence.

	``Secure`` is absent because this instance has no ``public_url``; marking it on a loopback
	development instance would make signing in impossible with nothing to say why.
	"""

	answer = _spend(setup.application, _link(session, setup.user))

	written = answer.headers["set-cookie"].lower()

	assert "httponly" in written
	assert "samesite=lax" in written
	assert "secure" not in written


def test_the_cookie_is_marked_secure_where_the_instance_is_served_over_https (
	session: sqlalchemy.orm.Session,
) -> None:
	"""Followed from ``public_url``, not from the request.

	TLS is terminated at a proxy, so the application sees plain HTTP on a connection that
	reached it over HTTPS — deriving this from the socket would leave the cookie unmarked on
	every proxied instance, which is every real deployment.
	"""

	user = subroutine.domain.users.create(
		session, username=f"caller-{uuid.uuid4().hex[:8]}", display_name="The Caller"
	)
	subroutine.domain.workspaces.create(
		session, slug=f"ws-{uuid.uuid4().hex[:8]}", title="Work", owner=user
	)
	application = api_support.build_app(
		api_support.factory_for(session), public_url="https://work.example.com"
	)

	answer = _spend(application, _link(session, user))

	assert "secure" in answer.headers["set-cookie"].lower()


#: What a browser is handed in each state `public_url` can be in: the name the cookie is
#: written under, and whether it is marked `Secure`. **The two answer one condition**
#: (`SR#1700`), which is why they are asserted as a pair - a `__Host-` cookie that is not
#: `Secure` is one the browser throws away, and that reads exactly like sign-in not working.
COOKIE_NAMES = (
	(None, subroutine.api.security.SESSION_COOKIE, False),
	("http://work.example.test", subroutine.api.security.SESSION_COOKIE, False),
	("https://work.example.com", subroutine.api.security.HOST_SESSION_COOKIE, True),
)


@pytest.mark.parametrize(("public_url", "name", "secure"), COOKIE_NAMES)
def test_the_cookies_name_follows_the_same_condition_as_its_secure_flag (
	session: sqlalchemy.orm.Session, public_url: str | None, name: str, secure: bool
) -> None:
	"""`SR#1700`: driven from `public_url` in each state, rather than asserted of a constant.

	The prefix is worth having because the **browser** enforces it: it stores no cookie of
	that name carrying a `Domain`, so a page on a sibling subdomain of a shared registrable
	domain cannot write a session that arrives here. Its other two conditions are checked in
	the same place - `Path=/` and no `Domain` - because a cookie failing any of them is
	discarded in silence, on an instance where signing in worked the day before.
	"""

	user = subroutine.domain.users.create(
		session, username=f"caller-{uuid.uuid4().hex[:8]}", display_name="The Caller"
	)
	subroutine.domain.workspaces.create(
		session, slug=f"ws-{uuid.uuid4().hex[:8]}", title="Work", owner=user
	)
	application = api_support.build_app(
		api_support.factory_for(session), public_url=public_url
	)

	answer = _spend(application, _link(session, user))
	written = answer.headers["set-cookie"]

	assert written.startswith(f"{name}="), written
	assert ("secure" in written.lower()) is secure, written
	assert ("secure" in written.lower()) is written.startswith("__Host-"), (
		"the name and the flag disagree, and a __Host- cookie without Secure is discarded"
	)
	assert "path=/" in written.lower(), written
	assert "domain=" not in written.lower(), written


def test_an_instance_served_over_https_reads_only_the_name_it_writes (
	session: sqlalchemy.orm.Session, setup: Setup
) -> None:
	"""`SR#3140`, the cold review of 2026-09-21's M-2, and Simon's decision of 2026-09-22.

	`SR#1700` read the plain name beside the prefixed one, so a browser signed in before the
	change stayed signed in. **So did a cookie a neighbouring subdomain planted** under the plain
	name, which reached a browser that had never signed in here or had just signed out - and was
	handed back under the protected name. Nothing tells a pre-upgrade cookie from a planted one,
	so the plain name is not read at all on an instance served over HTTPS.
	"""

	application = api_support.build_app(
		api_support.factory_for(session), public_url="https://work.example.com"
	)
	_opened, held = subroutine.domain.sessions.redeem(session, _link(session, setup.user))

	planted = api_support.call(
		application, "GET", "/v1/me", cookies={subroutine.api.security.SESSION_COOKIE: held}
	)

	assert planted.status_code == 401, planted.text
	assert subroutine.api.security.HOST_SESSION_COOKIE not in planted.headers.get(
		"set-cookie", ""
	), "a session presented under the plain name was handed back under the protected one"

	answered = api_support.call(
		application, "GET", "/v1/me", cookies={subroutine.api.security.HOST_SESSION_COOKIE: held}
	)

	assert answered.status_code == 200, answered.text
	assert answered.json()["credential"]["kind"] == "web_session"


def test_a_cookie_planted_beside_the_readers_own_is_not_the_one_read (
	session: sqlalchemy.orm.Session, setup: Setup
) -> None:
	"""`SR#3140`, and M-11 of the same review: which of two names wins had no test at all.

	The attack is two cookies arriving together - the reader's own under the prefixed name, and
	somebody else's planted under the plain one. Reversing the order the two were read in left
	the suite green. **The reader is who answers**, and the planted session is nowhere in it.
	"""

	application = api_support.build_app(
		api_support.factory_for(session), public_url="https://work.example.com"
	)
	_mine, held = subroutine.domain.sessions.redeem(session, _link(session, setup.user))

	neighbour = subroutine.domain.users.create(session, username=f"trinity-{uuid.uuid4().hex[:6]}")
	session.flush()
	_theirs, planted = subroutine.domain.sessions.redeem(session, _link(session, neighbour))

	answer = api_support.call(
		application,
		"GET",
		"/v1/me",
		cookies={
			subroutine.api.security.SESSION_COOKIE: planted,
			subroutine.api.security.HOST_SESSION_COOKIE: held,
		},
	)

	assert answer.status_code == 200, answer.text
	assert answer.json()["user"]["username"] == setup.user.username, answer.json()["user"]


def test_signing_out_clears_the_cookie_under_both_names (
	session: sqlalchemy.orm.Session, setup: Setup
) -> None:
	"""`SR#1700`: a browser that signed in before the prefix holds both names.

	The plain one is no longer read on an instance served over HTTPS (`SR#3140`), and signing
	out clears it all the same, so nothing is left behind that a later reader could mistake for
	a session.
	"""

	application = api_support.build_app(
		api_support.factory_for(session), public_url="https://work.example.com"
	)
	_opened, held = subroutine.domain.sessions.redeem(session, _link(session, setup.user))

	answer = api_support.call(
		application,
		"DELETE",
		"/v1/session",
		headers={"sec-fetch-site": "same-origin"},
		cookies={subroutine.api.security.HOST_SESSION_COOKIE: held},
	)

	assert answer.status_code == 204, answer.text

	written = answer.headers.get_list("set-cookie")
	cleared = sorted(one.split("=", 1)[0] for one in written)

	assert cleared == sorted([
		subroutine.api.security.HOST_SESSION_COOKIE,
		subroutine.api.security.SESSION_COOKIE,
	]), written
	assert all("max-age=0" in one.lower() for one in written), written


def test_a_bearer_token_beats_a_cookie_in_the_same_browser (
	session: sqlalchemy.orm.Session, setup: Setup
) -> None:
	"""Resolver order is a decision, not an accident of the tuple's literal order (`#364`).

	Somebody testing an agent's narrow credential from a signed-in browser gets the narrow
	credential, which is what they asked for. The alternative silently answers as them, and
	every refusal they were checking for stops happening.
	"""

	held = _cookie(setup.application, _link(session, setup.user))

	other = subroutine.domain.users.create(
		session, username=f"agent-{uuid.uuid4().hex[:8]}", display_name="An Agent"
	)
	_row, secret = subroutine.domain.authentication.issue_token(
		session, user=other, title="A token"
	)

	answer = api_support.call(
		setup.application,
		"GET",
		"/v1/me",
		headers={"Authorization": f"Bearer {secret.value.get_secret_value()}"},
		cookies={subroutine.api.security.SESSION_COOKIE: held},
	)

	assert answer.status_code == 200
	assert answer.json()["user"]["username"] == other.username


def test_a_session_sent_as_a_bearer_token_is_refused_by_name (
	session: sqlalchemy.orm.Session, setup: Setup
) -> None:
	"""It fails the token grammar anyway, and would be reported as mistyped.

	That sends somebody looking for a typo in a string they pasted correctly. Naming what
	they are holding is the difference between a minute and an afternoon — the same treatment
	§7.4 already gives a calendar feed's credential.
	"""

	held = _cookie(setup.application, _link(session, setup.user))

	answer = api_support.call(
		setup.application,
		"GET",
		"/v1/me",
		headers={"Authorization": f"Bearer {held}"},
	)

	assert answer.status_code == 401
	assert "browser session" in answer.json()["detail"]


def test_a_sign_in_link_sent_as_a_bearer_token_is_refused_by_name (
	session: sqlalchemy.orm.Session, setup: Setup
) -> None:
	"""The other half of the same rule, on the credential somebody is likelier to paste."""

	answer = api_support.call(
		setup.application,
		"GET",
		"/v1/me",
		headers={"Authorization": f"Bearer {_link(session, setup.user)}"},
	)

	assert answer.status_code == 401
	assert "sign-in link" in answer.json()["detail"]


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_signing_in_is_rate_limited_although_it_has_no_principal (
	session: sqlalchemy.orm.Session, method: str
) -> None:
	"""**The gap `#364` predicted a login endpoint would inherit, closed and proved.**

	**Both ways in are counted** since `SR#4393`: opening a link, and confirming one from the page
	it opened, which is just as public and just as open to guessing.

	§7.7's limiter lives inside the principal dependency, which is what lets it need no
	exempt-path list — and means a route with no principal has no limiter at all unless it
	asks. This is the one route a stranger can reach, so it asks.

	Driven rather than asserted about: the claim is that the counting *happens* on this route,
	which is exactly the shape of failure that reading the code cannot see.
	"""

	user = subroutine.domain.users.create(
		session, username=f"caller-{uuid.uuid4().hex[:8]}", display_name="The Caller"
	)
	subroutine.domain.workspaces.create(
		session, slug=f"ws-{uuid.uuid4().hex[:8]}", title="Work", owner=user
	)

	application = api_support.build_app(api_support.factory_for(session))

	# Turned on as an operator's configuration would, the same way `test_api_limits` does it:
	# the default follows the bind, and a test application binds nowhere.
	#
	# **The *failures* allowance, which is a separate setting from the requests one.** A bad
	# link is a failed authentication, so `rate_limit_per_minute` is not what bounds it — a
	# version of this test that set the other one passed six bad links in a row and reported
	# that nothing was counting.
	application.state.limits = subroutine.api.limits.Limits(
		subroutine.config.Settings(
			dev_mode=True, rate_limit=True, rate_limit_failures_per_minute=3
		),
		host="0.0.0.0",
	)

	seen = [
		(
			api_support.call(
				application, "GET", "/signin?link=sr_lnk_abcdef01_nope", follow_redirects=False
			)
			if method == "GET"
			else _confirmed(application, "sr_lnk_abcdef01_nope")
		).status_code
		for _ in range(6)
	]

	assert 401 in seen, seen
	assert 429 in seen, f"nothing counted the failures on a route with no principal: {seen}"


def test_a_good_link_still_works_beside_a_limiter (
	session: sqlalchemy.orm.Session, setup: Setup
) -> None:
	"""The floor under the test above: it must fail because of *failures*, not because
	the route refuses everything."""

	answer = _spend(setup.application, _link(session, setup.user))

	assert answer.status_code == 303


def test_signing_out_revokes_the_session_and_clears_the_cookie (
	session: sqlalchemy.orm.Session, setup: Setup
) -> None:
	"""Revocation is immediate, and the cookie is deleted with the attributes it was set
	with — otherwise the browser keeps sending one the instance has already refused."""

	held = _cookie(setup.application, _link(session, setup.user))
	sent = {subroutine.api.security.SESSION_COOKIE: held}

	answer = api_support.call(
		setup.application,
		"DELETE",
		"/v1/session",
		headers={"sec-fetch-site": "same-origin"},
		cookies=sent,
	)

	assert answer.status_code == 204
	assert subroutine.api.security.SESSION_COOKIE in answer.headers["set-cookie"]

	after = api_support.call(setup.application, "GET", "/v1/me", cookies=sent)

	assert after.status_code == 401


def test_signing_out_with_an_api_token_is_refused_rather_than_pretended (
	session: sqlalchemy.orm.Session, setup: Setup
) -> None:
	"""Answering "signed out" to somebody whose credential still works would be a false
	statement about the thing they most need to be true."""

	_row, secret = subroutine.domain.authentication.issue_token(
		session, user=setup.user, title="A token"
	)

	answer = api_support.call(
		setup.application,
		"DELETE",
		"/v1/session",
		headers={"Authorization": f"Bearer {secret.value.get_secret_value()}"},
	)

	assert answer.status_code == 404
	assert "token revoke" in answer.json()["hint"]


def test_a_link_names_the_public_address_rather_than_the_internal_one (
	session: sqlalchemy.orm.Session,
) -> None:
	"""Behind a proxy the request's own URL is the internal one.

	A link built from it would name a host that only works from inside the machine, and would
	look entirely correct in the response — which is the failure somebody debugs for an hour.
	"""

	user = subroutine.domain.users.create(
		session, username=f"caller-{uuid.uuid4().hex[:8]}", display_name="The Caller"
	)
	subroutine.domain.workspaces.create(
		session, slug=f"ws-{uuid.uuid4().hex[:8]}", title="Work", owner=user
	)
	application = api_support.build_app(
		api_support.factory_for(session), public_url="https://work.example.com/"
	)
	_row, secret = subroutine.domain.authentication.issue_token(
		session, user=user, title="A token"
	)

	answer = api_support.call(
		application,
		"POST",
		"/v1/login-links",
		json={},
		headers={"Authorization": f"Bearer {secret.value.get_secret_value()}"},
	)

	assert answer.status_code == 201
	assert answer.json()["url"].startswith("https://work.example.com/signin?link=sr_lnk_")
	assert answer.json()["username"] == user.username


def test_issuing_a_link_for_somebody_else_needs_permission_to_administer_accounts (
	session: sqlalchemy.orm.Session, setup: Setup
) -> None:
	"""A link signs in *as* whoever it names, so handing one out is handing out their access.

	Gated exactly as issuing them a token is — the same authority, so refusing here and
	allowing there would be a boundary that exists on one surface only, which is `#487`.
	"""

	somebody = subroutine.domain.users.create(
		session, username=f"other-{uuid.uuid4().hex[:8]}", display_name="Somebody"
	)
	_row, secret = subroutine.domain.authentication.issue_token(
		session, user=setup.user, title="A token"
	)

	answer = api_support.call(
		setup.application,
		"POST",
		"/v1/login-links",
		json={"username": somebody.username},
		headers={"Authorization": f"Bearer {secret.value.get_secret_value()}"},
	)

	assert answer.status_code == 403

	setup.user.is_superuser = True
	session.flush()

	allowed = api_support.call(
		setup.application,
		"POST",
		"/v1/login-links",
		json={"username": somebody.username},
		headers={"Authorization": f"Bearer {secret.value.get_secret_value()}"},
	)

	assert allowed.status_code == 201
	assert allowed.json()["username"] == somebody.username


def test_signing_in_lands_somewhere_that_answers (
	session: sqlalchemy.orm.Session, setup: Setup
) -> None:
	"""**Following the redirect, not merely checking that one was sent.**

	Every step of signing in can report success while the reader's actual question — *am I
	in* — is answered by an error page. That is the shape this project keeps meeting: an
	install reports on itself rather than on the outcome, so the ordinary failure is a
	confident sequence ending in a 404.

	This follows the whole flow, which is also what will notice when `#597` moves `LANDING`
	to a page it serves: the assertion is about the destination working, not about its path.
	"""

	answer = _spend(setup.application, _link(session, setup.user), follow_redirects=True)

	assert answer.status_code == 200, f"{subroutine.api.sessions.LANDING}: {answer.text}"


@pytest.mark.parametrize(
	("what", "presented"),
	[
		("never existed", "sr_lnk_abcdef01_nope"),
		("is not a link at all", "not-a-credential"),
	],
)
def test_a_link_that_does_not_work_says_so_in_the_reader_s_terms (
	session: sqlalchemy.orm.Session, setup: Setup, what: str, presented: str
) -> None:
	"""A person who clicked a link has no token and did not type anything.

	The refusal underneath is correct, uniform and addressed to somebody holding an API
	token — *"the token may be mistyped, revoked, or expired"*. Handing that to a browser
	tells the reader nothing they can act on, and names two things they are not holding.

	**Found by clicking a link twice against a real server**, not by reading the code, which
	is where every message defect in this project has come from.
	"""

	answer = api_support.call(
		setup.application, "GET", f"/signin?link={presented}", follow_redirects=False
	)

	assert answer.status_code == 401, what
	assert answer.json()["detail"] == "This sign-in link does not work."
	assert "used once" in answer.json()["hint"]
	assert "token" not in answer.json()["detail"].lower()


def test_a_spent_link_is_not_distinguishable_from_one_that_never_existed (
	session: sqlalchemy.orm.Session, setup: Setup
) -> None:
	"""The property the original refusal had, and the one worth keeping through a rewording.

	Distinguishing them would confirm a guessed prefix for whoever guessed it. One sentence
	for every reason is what makes that impossible, and rewording for a friendlier audience
	is exactly the change that quietly loses it.
	"""

	secret = _link(session, setup.user)

	_spend(setup.application, secret)

	spent = api_support.call(
		setup.application, "GET", f"/signin?link={secret}", follow_redirects=False
	)
	unknown = api_support.call(
		setup.application,
		"GET",
		"/signin?link=sr_lnk_abcdef01_nope",
		follow_redirects=False,
	)

	assert spent.status_code == unknown.status_code
	assert spent.json()["detail"] == unknown.json()["detail"]
	assert spent.json()["hint"] == unknown.json()["hint"]


# ---- a write is refused unless the page making it is ours (`SR#639`) -----------------------


#: Where this instance is served.
INSTANCE = "https://subroutine.example.test"

#: A different host on the same registrable domain. **`SameSite` compares sites, not origins**,
#: so a page here is same-site and the browser attaches the session cookie to a form it posts.
#: That is the whole of `SR#639`, and it is not hypothetical: the real instance's domain runs
#: other services on a box that also runs the proxy.
SIBLING = "https://photos.example.test"


def _served (session: sqlalchemy.orm.Session, user: subroutine.db.models.identity.User) -> tuple[
	fastapi.FastAPI, str
]:
	"""An instance that knows where it is served, and a live session cookie for it.

	The session is minted directly rather than through ``/signin``, because ``public_url`` being
	an ``https://`` address is what makes the cookie ``Secure`` — and a client talking to
	``http://testserver`` would then be right to refuse to store it. What is under test is the
	write, not the handout.
	"""

	_row, secret = subroutine.domain.sessions.redeem(session, _link(session, user))

	return (
		api_support.build_app(api_support.factory_for(session), public_url=INSTANCE),
		secret,
	)


def test_a_sibling_subdomain_cannot_act_as_a_signed_in_browser (
	session: sqlalchemy.orm.Session, setup: Setup
) -> None:
	"""**`SR#639`: the case `SameSite=lax` does not cover, because a sibling is same-site.**

	``POST /v1/users/{username}/signout`` is the sharpest of the seven routes that take no
	request body — a plain HTML form reaches it with no scripting and no preflight, it needs no
	knowledge of any ref, and its effect is to lock somebody out of the browser they are sitting
	in front of.
	"""

	application, held = _served(session, setup.user)

	answer = api_support.call(
		application,
		"POST",
		f"/v1/users/{setup.user.username}/signout",
		cookies={subroutine.api.security.HOST_SESSION_COOKIE: held},
		headers={"origin": SIBLING},
	)

	assert answer.status_code == 403, answer.text
	assert SIBLING in answer.json()["detail"], "the refusal did not say what it refused"

	# **And the session is untouched**, which is the half worth checking: a refusal that signed
	# the reader out anyway would be the attack succeeding through the defence.
	after = api_support.call(
		application, "GET", "/v1/me", cookies={subroutine.api.security.HOST_SESSION_COOKIE: held}
	)

	assert after.status_code == 200, "the refused write ended the session it was refusing"


def test_a_page_this_instance_serves_may_write (
	session: sqlalchemy.orm.Session, setup: Setup
) -> None:
	"""The boundary has to be a boundary rather than a wall — this is the app's own page."""

	application, held = _served(session, setup.user)

	answer = api_support.call(
		application,
		"POST",
		f"/v1/users/{setup.user.username}/signout",
		cookies={subroutine.api.security.HOST_SESSION_COOKIE: held},
		headers={"origin": INSTANCE},
	)

	assert answer.status_code == 200, answer.text


def test_a_write_that_states_no_origin_but_its_own_site_may_write (
	session: sqlalchemy.orm.Session, setup: Setup
) -> None:
	"""A browser that leaves ``Origin`` off still says ``Sec-Fetch-Site``, and ``same-origin`` passes.

	**Absent used to mean allow** on its own, on the reasoning that only a browser attaches the
	header - which is true of a bearer token's callers and not of a cookie (`#3016`).
	"""

	application, held = _served(session, setup.user)

	answer = api_support.call(
		application,
		"POST",
		f"/v1/users/{setup.user.username}/signout",
		headers={"sec-fetch-site": "same-origin"},
		cookies={subroutine.api.security.HOST_SESSION_COOKIE: held},
	)

	assert answer.status_code == 200, answer.text


@pytest.mark.parametrize(
	("headers", "said"),
	[
		({}, "has to say which page sent it"),
		({"sec-fetch-site": "same-site"}, "(same-site)"),
		({"sec-fetch-site": "cross-site"}, "(cross-site)"),
	],
	ids=["neither header", "another tenant", "another site"],
)
def test_a_cookie_write_that_does_not_come_from_this_instance_s_own_page_is_refused (
	session: sqlalchemy.orm.Session, setup: Setup, headers: dict[str, str], said: str
) -> None:
	"""`#3016`: where tenants share a registrable domain, ``SameSite`` cannot tell them apart.

	A neighbouring tenant's page is ``same-site`` to the browser, so the cookie goes with it; and a
	write naming no page at all is the one request the check cannot vouch for, so it is refused
	rather than trusted. Each says to use a token instead.
	"""

	application, held = _served(session, setup.user)

	answer = api_support.call(
		application,
		"POST",
		f"/v1/users/{setup.user.username}/signout",
		headers=headers,
		cookies={subroutine.api.security.HOST_SESSION_COOKIE: held},
	)

	assert answer.status_code == 403, answer.text
	assert said in answer.text, answer.text
	assert "API token" in answer.text, answer.text


def test_reading_is_not_restricted_by_where_the_page_was (
	session: sqlalchemy.orm.Session, setup: Setup
) -> None:
	"""No state change is reachable by GET — measured for decision `#364`, all 38 mutating
	routes are POST, PATCH or DELETE — so a read from anywhere changes nothing.

	Refusing them as well would break an ordinary embed for no gain, and a browser cannot read
	the answer cross-origin anyway without CORS permitting it.
	"""

	application, held = _served(session, setup.user)

	answer = api_support.call(
		application,
		"GET",
		"/v1/me",
		cookies={subroutine.api.security.HOST_SESSION_COOKIE: held},
		headers={"origin": SIBLING},
	)

	assert answer.status_code == 200, answer.text


def test_a_token_is_not_restricted_by_where_the_page_was (
	session: sqlalchemy.orm.Session, setup: Setup
) -> None:
	"""**The one that breaks every agent if the scoping is got wrong.**

	A bearer token is not attached by a browser without being asked, so it cannot be ridden —
	whoever sent it meant to. The check therefore lives inside the *cookie* resolver rather than
	on the routes, which is §7.5's shape: a credential type brings its own handling.
	"""

	_row, issued = subroutine.domain.authentication.issue_token(
		session, user=setup.user, title="An agent"
	)
	session.flush()

	application, _held = _served(session, setup.user)

	answer = api_support.call(
		application,
		"POST",
		f"/v1/users/{setup.user.username}/signout",
		headers={
			"authorization": f"Bearer {issued.value.get_secret_value()}",
			"origin": SIBLING,
		},
	)

	assert answer.status_code == 200, answer.text


@pytest.mark.parametrize(
	("written", "expected"),
	[
		("https://subroutine.example.test", "https://subroutine.example.test"),
		# A trailing slash, which `public_url` is ordinarily written with.
		("https://subroutine.example.test/", "https://subroutine.example.test"),
		# Capitals, which a browser never sends and an operator may well type.
		("HTTPS://Subroutine.Example.Test", "https://subroutine.example.test"),
		# The default port, which a browser leaves out.
		("https://subroutine.example.test:443", "https://subroutine.example.test"),
		("http://localhost:8151", "http://localhost:8151"),
		# A path, because `public_url` is a URL rather than an origin.
		("https://subroutine.example.test/app/", "https://subroutine.example.test"),
		("", None),
		(None, None),
		("not a url", None),
		("https://subroutine.example.test:notaport", None),
	],
)
def test_an_origin_is_compared_as_an_origin (written: str | None, expected: str | None) -> None:
	"""**An origin is not a prefix of a URL**, and comparing the configured text would fail
	closed — a capital letter or a `:443` somebody typed would stop the browser app working on
	the instance whose operator was most careful about writing their address out."""

	assert subroutine.api.security.origin_of(written) == expected


def test_reaching_the_instance_directly_still_writes (
	session: sqlalchemy.orm.Session, setup: Setup
) -> None:
	"""**An instance is reachable at more than one address, and both are its own.**

	`public_url` names where a proxy serves it; opening it on a LAN address or on loopback,
	past the proxy, is an ordinary thing to do and works today. Comparing against `public_url`
	alone would have refused every write from such a browser — a change that fails *closed*, so
	the symptom is buttons that stop working with a message about origins, on the deployment
	whose operator did configure their address correctly.

	This is the address the request arrived at, which for a cookie is a fact rather than a
	claim: the cookie is host-only, so a browser only sends it to this instance's own name.
	"""

	application, held = _served(session, setup.user)

	answer = api_support.call(
		application,
		"POST",
		f"/v1/users/{setup.user.username}/signout",
		cookies={subroutine.api.security.HOST_SESSION_COOKIE: held},
		headers={"origin": api_support.BASE_URL},
	)

	assert answer.status_code == 200, answer.text


# ---- a browser is never silently made somebody else (`SR#803`) --------------


def _second_person (
	session: sqlalchemy.orm.Session,
) -> subroutine.db.models.identity.User:
	"""Somebody else with an account, which is all this attack needs the attacker to have."""

	return subroutine.domain.users.create(
		session, username=f"other-{uuid.uuid4().hex[:8]}", display_name="Somebody Else"
	)


def _unspent (session: sqlalchemy.orm.Session) -> int:
	"""How many sign-in links are still usable, which is what *asking* must not change."""

	model = subroutine.db.models.identity.LoginLink

	return len(
		session.scalars(
			sqlalchemy.select(model).where(model.redeemed_at.is_(None))
		).all()
	)


def test_a_link_for_somebody_else_asks_instead_of_switching (
	session: sqlalchemy.orm.Session, setup: Setup
) -> None:
	"""**`SR#803`, and it was measured in a real browser before it was written here.**

	`GET /signin` is public, so it resolves no principal, so `SR#639`'s origin check — which
	lives inside the cookie resolver — never sees it. That makes the one state-changing `GET` in
	this application the one write no guard covers, and Chromium confirmed the consequence: a
	*click* on a cross-site link replaced the session, and the reader carried on typing into
	somebody else's account.
	"""

	held = _cookie(setup.application, _link(session, setup.user))
	other = _second_person(session)
	theirs = _link(session, other)

	before = _unspent(session)

	answer = api_support.call(
		setup.application,
		"GET",
		f"/signin?link={theirs}",
		cookies={subroutine.api.security.SESSION_COOKIE: held},
		follow_redirects=False,
	)

	assert answer.status_code == 200, "it switched instead of asking"
	assert "text/html" in answer.headers["content-type"]
	assert setup.user.username in answer.text, "the page did not say who is signed in"
	assert other.username in answer.text, "the page did not say who the link is for"

	# **Nothing happened**, which is the whole property. A reader who says no must not be left
	# holding a link that was spent by being asked about — and must still be themselves.
	assert _unspent(session) == before, "asking spent the link"

	still = api_support.call(
		setup.application,
		"GET",
		"/v1/me",
		cookies={subroutine.api.security.SESSION_COOKIE: held},
	)

	assert still.json()["user"]["username"] == setup.user.username

	# **And nothing this page loads carries the link away with it** (`#927`'s M-27). The
	# instance sends `same-origin`, which is right everywhere else and means the stylesheet
	# request would arrive with a live credential in its `Referer`. That goes to this instance
	# rather than to a stranger, and `api/logs` redacts it — a header that need not carry a
	# secret should still not.
	#
	# **The origin and nothing more** (`SR#3908`): `no-referrer` made the browser send the page's
	# own form with `Origin: null`, which the cookie path refuses, so *Continue as …* ended in raw
	# JSON. `strict-origin` sends the origin, which the check accepts, and never the path.
	assert answer.headers["Referrer-Policy"] == "strict-origin", (
		"the page whose own URL is a credential must send its origin and never its path"
	)


def test_signing_in_again_as_yourself_does_not_ask (
	session: sqlalchemy.orm.Session, setup: Setup
) -> None:
	"""The ordinary path is untouched, and *this* is the test that says so.

	A confirmation shown to somebody opening their own second link would be a question with one
	answer, on the screen a person meets when their session has lapsed.
	"""

	held = _cookie(setup.application, _link(session, setup.user))

	answer = api_support.call(
		setup.application,
		"GET",
		f"/signin?link={_link(session, setup.user)}",
		cookies={subroutine.api.security.SESSION_COOKIE: held},
		follow_redirects=False,
	)

	assert answer.status_code == 303, answer.text


def test_a_dead_cookie_is_the_same_as_no_cookie (
	session: sqlalchemy.orm.Session, setup: Setup
) -> None:
	"""Somebody whose session lapsed overnight is signing in, not switching.

	Asking them to confirm a move away from an account they are no longer in would be a question
	about nothing — so every refusal the standing cookie can raise is swallowed.
	"""

	held = _cookie(setup.application, _link(session, setup.user))
	principal = subroutine.domain.sessions.authenticate(session, held)

	assert principal.session is not None
	subroutine.domain.sessions.sign_out(principal.session)

	other = _second_person(session)

	answer = api_support.call(
		setup.application,
		"GET",
		f"/signin?link={_link(session, other)}",
		cookies={subroutine.api.security.SESSION_COOKIE: held},
		follow_redirects=False,
	)

	# **Asked as a browser signed in as nobody is** (`SR#4393`): the page names the account the
	# link is for, and nothing about the one whose session lapsed.
	assert answer.status_code == 200, answer.text
	assert other.username in answer.text
	assert setup.user.username not in answer.text, "it asked about a session that had ended"


def test_a_link_that_does_not_work_is_refused_rather_than_offered (
	session: sqlalchemy.orm.Session, setup: Setup
) -> None:
	"""**The reading half can never be the reason a message differs.**

	`would_sign_in` answers `None` for every link that would not work — unknown, expired, spent,
	suspended — and the caller falls through to `redeem`, which raises the one refusal all of
	those share. A confirmation page rendered for a bad link would say *this link signs you in
	as somebody* about a link that does not.
	"""

	held = _cookie(setup.application, _link(session, setup.user))
	other = _second_person(session)
	theirs = _link(session, other)

	subroutine.domain.sessions.redeem(session, theirs)

	answer = api_support.call(
		setup.application,
		"GET",
		f"/signin?link={theirs}",
		cookies={subroutine.api.security.SESSION_COOKIE: held},
		follow_redirects=False,
	)

	assert answer.status_code == 401, answer.text
	assert "does not work" in answer.json()["detail"]


def test_confirming_switches_and_ends_the_session_it_replaced (
	session: sqlalchemy.orm.Session, setup: Setup
) -> None:
	"""Saying yes does what the page said it would, and tidies up after itself.

	Replacing the cookie alone would leave a live session belonging to somebody who is no longer
	at this browser — a credential nobody is holding, and not what *sign out, then sign in* would
	have left behind.
	"""

	held = _cookie(setup.application, _link(session, setup.user))
	other = _second_person(session)

	answer = api_support.call(
		setup.application,
		"POST",
		subroutine.api.sessions.SWITCH,
		content=f"link={_link(session, other)}",
		headers={
			"content-type": subroutine.api.sessions.FORM_ENCODING,
			"sec-fetch-site": "same-origin",
		},
		cookies={subroutine.api.security.SESSION_COOKIE: held},
		follow_redirects=False,
	)

	assert answer.status_code == 303, answer.text
	assert answer.headers["location"] == subroutine.api.sessions.LANDING

	became = answer.cookies[subroutine.api.security.SESSION_COOKIE]

	who = api_support.call(
		setup.application,
		"GET",
		"/v1/me",
		cookies={subroutine.api.security.SESSION_COOKIE: became},
	)

	assert who.json()["user"]["username"] == other.username

	gone = api_support.call(
		setup.application,
		"GET",
		"/v1/me",
		cookies={subroutine.api.security.SESSION_COOKIE: held},
	)

	assert gone.status_code == 401, "the session it replaced is still working"


def test_confirming_needs_the_session_it_is_replacing (
	session: sqlalchemy.orm.Session, setup: Setup
) -> None:
	"""**This is the control, and the page is only its wrapper.**

	A page that merely warned would stop nobody: whoever can make a browser follow one link can
	make it follow two. What stops the attack is that answering requires the *standing* cookie —
	and `SameSite=lax` withholds a cookie from a cross-site `POST`, so a hostile page cannot
	supply one.
	"""

	other = _second_person(session)

	answer = api_support.call(
		setup.application,
		"POST",
		subroutine.api.sessions.SWITCH,
		content=f"link={_link(session, other)}",
		headers={"content-type": subroutine.api.sessions.FORM_ENCODING},
		follow_redirects=False,
	)

	assert answer.status_code == 401, answer.text


def test_confirming_from_a_sibling_subdomain_is_refused (
	session: sqlalchemy.orm.Session, setup: Setup
) -> None:
	"""**The origin check the public `GET` could never have, inherited rather than invented.**

	`SameSite` compares sites, so a sibling subdomain's page is same-site and its `POST` would
	carry the cookie. Requiring the standing session is what puts this route behind
	`PrincipalDep`, and `SR#639`'s check lives inside the resolver that dependency runs.
	"""

	application, held = _served(session, setup.user)
	other = _second_person(session)

	answer = api_support.call(
		application,
		"POST",
		subroutine.api.sessions.SWITCH,
		content=f"link={_link(session, other)}",
		headers={
			"content-type": subroutine.api.sessions.FORM_ENCODING,
			"origin": SIBLING,
		},
		cookies={subroutine.api.security.HOST_SESSION_COOKIE: held},
		follow_redirects=False,
	)

	assert answer.status_code == 403, answer.text
	assert SIBLING in answer.json()["detail"]


def test_confirming_with_an_api_token_is_refused_rather_than_pretended (
	session: sqlalchemy.orm.Session, setup: Setup
) -> None:
	"""A token is not a browser, and there is nothing for this endpoint to replace.

	The same refusal as signing out with one, in the same words, because it is the same fact.
	"""

	other = _second_person(session)
	_row, token = subroutine.domain.authentication.issue_token(
		session, user=setup.user, title="An agent"
	)

	answer = api_support.call(
		setup.application,
		"POST",
		subroutine.api.sessions.SWITCH,
		content=f"link={_link(session, other)}",
		headers={
			"content-type": subroutine.api.sessions.FORM_ENCODING,
			"authorization": f"Bearer {token.value.get_secret_value()}",
		},
		follow_redirects=False,
	)

	assert answer.status_code == 404, answer.text
	assert "browser session" in answer.json()["detail"]


def test_reading_a_link_does_not_spend_it (
	session: sqlalchemy.orm.Session, setup: Setup
) -> None:
	"""The reading half, on its own, because the page depends on it entirely.

	Falsified by making `would_sign_in` call `redeem`: this fails, and so does the page test
	above — which is the point of asking it twice, once at each level.
	"""

	secret = _link(session, setup.user)

	assert subroutine.domain.sessions.would_sign_in(session, secret) is setup.user
	assert subroutine.domain.sessions.would_sign_in(session, secret) is setup.user

	opened, _held = subroutine.domain.sessions.redeem(session, secret)

	assert opened.user_id == setup.user.id
	assert subroutine.domain.sessions.would_sign_in(session, secret) is None


# ---- nor signed in by opening a link at all (`SR#4393`) --------------------


def test_a_link_asks_a_browser_signed_in_as_nobody_before_signing_it_in (
	session: sqlalchemy.orm.Session, setup: Setup
) -> None:
	"""R2-L34 of the cold review of 2026-10-04: opening a link alone signed a browser in.

	So a person handed somebody else's link worked in that account, and a chat app's preview -
	which makes the same ``GET`` - spent a link before the person it was meant for opened it.
	"""

	secret = _link(session, setup.user)
	before = _unspent(session)

	asked = api_support.call(
		setup.application, "GET", f"/signin?link={secret}", follow_redirects=False
	)

	assert asked.status_code == 200, "it signed the browser in without asking"
	assert subroutine.api.security.SESSION_COOKIE not in asked.cookies
	assert f"Continue as {setup.user.username}" in asked.text, "the page named nobody"
	assert f'action="{subroutine.api.sessions.SIGN_IN}"' in asked.text
	assert asked.headers["Referrer-Policy"] == "strict-origin"
	assert '<html lang="en" data-theme="dark">' in asked.text, "`SR#5450`: the page is dark"
	assert (
		f'<meta name="theme-color" content="{subroutine.api.web.DARK_GROUND}">' in asked.text
	), "`SR#5543`: a phone paints its own status bar over the dark page"
	assert _unspent(session) == before, "asking spent the link"

	answer = _confirmed(setup.application, secret)

	assert answer.status_code == 303, answer.text
	assert answer.headers["location"] == subroutine.api.sessions.LANDING

	who = api_support.call(
		setup.application,
		"GET",
		"/v1/me",
		cookies={
			subroutine.api.security.SESSION_COOKIE: answer.cookies[
				subroutine.api.security.SESSION_COOKIE
			]
		},
	)

	assert who.json()["user"]["username"] == setup.user.username


@pytest.mark.parametrize(
	("sent", "said"),
	[
		({}, "has to say which page sent it"),
		({"origin": "null"}, "'null'"),
		({"origin": SIBLING}, SIBLING),
		({"sec-fetch-site": "cross-site"}, "(cross-site)"),
	],
	ids=["neither header", "a page hiding itself", "another site", "named by the browser"],
)
def test_confirming_a_sign_in_from_a_page_elsewhere_is_refused (
	session: sqlalchemy.orm.Session, setup: Setup, sent: dict[str, str], said: str
) -> None:
	"""**The control, since no session stands behind this confirmation.**

	A browser signed in as nobody holds no cookie for ``SameSite`` to withhold, so a page anywhere
	could post a link of its own here and sign a visitor into its account - the attack the page
	exists to stop, moved one request along. A refused confirmation leaves the link usable.
	"""

	secret = _link(session, setup.user)
	before = _unspent(session)

	answer = _confirmed(setup.application, secret, sent=sent)

	assert answer.status_code == 403, answer.text
	assert said in answer.json()["detail"], answer.text
	assert "the page the link opens" in answer.json()["hint"], answer.text
	assert subroutine.api.security.SESSION_COOKIE not in answer.cookies
	assert _unspent(session) == before, "a refused confirmation spent the link"


def test_confirming_after_signing_in_as_somebody_else_asks_again (
	session: sqlalchemy.orm.Session, setup: Setup
) -> None:
	"""A browser signed in elsewhere since its page was shown is asked by the page naming both.

	The button it pressed named one account, and pressing it must not leave the other's session
	running in a browser that has moved on, which is what confirming a switch exists to prevent.
	"""

	held = _cookie(setup.application, _link(session, setup.user))
	other = _second_person(session)
	theirs = _link(session, other)
	before = _unspent(session)

	answer = _confirmed(
		setup.application, theirs, cookies={subroutine.api.security.SESSION_COOKIE: held}
	)

	assert answer.status_code == 200, answer.text
	assert setup.user.username in answer.text, "the page did not say who is signed in"
	assert f"Continue as {other.username}" in answer.text
	assert f'action="{subroutine.api.sessions.SWITCH}"' in answer.text
	assert _unspent(session) == before, "it switched on a button that named one account"


# ---- what naming an origin now also permits (`SR#804`) ---------------------


#: An origin an operator has deliberately named, as somebody running a second front end would.
NAMED = "https://ui.example.test"


def _served_allowing (
	session: sqlalchemy.orm.Session,
	user: subroutine.db.models.identity.User,
	*allowed: str,
) -> tuple[fastapi.FastAPI, str]:
	"""An instance that names some origins in `cors_origins`, and a live session for it."""

	_row, secret = subroutine.domain.sessions.redeem(session, _link(session, user))

	return (
		api_support.build_app(
			api_support.factory_for(session),
			public_url=INSTANCE,
			cors_origins=list(allowed),
		),
		secret,
	)


def test_an_origin_the_operator_named_may_write_with_a_session (
	session: sqlalchemy.orm.Session, setup: Setup
) -> None:
	"""**`cors_origins` stopped being only about reads when `SR#639` shipped, and nothing said so.**

	The check inside the cookie resolver honours it deliberately: somebody who named an origin
	has already said a browser there may make credentialed requests, so refusing its writes would
	break a configuration they made on purpose.

	That is a reasonable decision and it was **enforced by code and checked by nobody** until
	this — which is why `docs/hosting.md` could go on describing the setting as *browser origins
	allowed to call the API* long after it also decided who may act as a signed-in reader.
	"""

	application, held = _served_allowing(session, setup.user, NAMED)

	answer = api_support.call(
		application,
		"POST",
		f"/v1/users/{setup.user.username}/signout",
		cookies={subroutine.api.security.HOST_SESSION_COOKIE: held},
		headers={"origin": NAMED},
	)

	assert answer.status_code == 200, answer.text


def test_an_origin_the_operator_did_not_name_still_cannot (
	session: sqlalchemy.orm.Session, setup: Setup
) -> None:
	"""The other half, without which the one above passes on an instance that refuses nothing."""

	application, held = _served_allowing(session, setup.user, NAMED)

	answer = api_support.call(
		application,
		"POST",
		f"/v1/users/{setup.user.username}/signout",
		cookies={subroutine.api.security.HOST_SESSION_COOKIE: held},
		headers={"origin": SIBLING},
	)

	assert answer.status_code == 403, answer.text


def test_a_wildcard_admits_a_token_and_no_signed_in_browser (
	session: sqlalchemy.orm.Session, setup: Setup
) -> None:
	"""`SR#5129`, decision `#5097`: ``*`` admits any page that calls with a bearer token, and never
	a signed-in browser's cookie.

	**It gave the defence up entirely**, measured on a running instance during review `SR#807`:
	Starlette echoed the requesting origin with ``allow-credentials: true``, and the cookie's origin
	check admitted any page that named itself, so a page anywhere could read and write as any
	signed-in reader who visited it. **Pinned so that changing it has to be a decision.**

	A cookie-authenticated write is refused whether the page names itself or not; a call with a
	token from any page is answered, as ``*`` and without credentials; a named origin keeps them.
	"""

	application, held = _served_allowing(session, setup.user, "*")

	for page in ({"origin": SIBLING}, {"sec-fetch-site": "cross-site"}):
		refused = api_support.call(
			application,
			"POST",
			f"/v1/users/{setup.user.username}/signout",
			cookies={subroutine.api.security.HOST_SESSION_COOKIE: held},
			headers=page,
		)

		assert refused.status_code == 403, refused.text

	_row, issued = subroutine.domain.authentication.issue_token(
		session, user=setup.user, title="A page's"
	)
	session.flush()

	called = api_support.call(
		application,
		"GET",
		"/v1/me",
		headers={
			"origin": SIBLING,
			"authorization": f"Bearer {issued.value.get_secret_value()}",
		},
	)

	assert called.status_code == 200, called.text
	assert called.headers["access-control-allow-origin"] == "*"
	assert "access-control-allow-credentials" not in called.headers

	named, _held = _served_allowing(session, setup.user, NAMED)
	answered = api_support.call(named, "GET", "/v1/meta", headers={"origin": NAMED})

	assert answered.headers["access-control-allow-origin"] == NAMED
	assert answered.headers["access-control-allow-credentials"] == "true"


def test_an_origin_named_beside_a_wildcard_has_no_credentials_and_no_cookie_writes (
	session: sqlalchemy.orm.Session, setup: Setup
) -> None:
	"""`SR#5342`, the review's Open Question 6 of the cold review of 2026-11-11, decided in `#5285`.

	With ``["*", <origin>]`` the middleware answers the named origin as ``*`` and without
	credentials, and the cookie-write check still admitted it, so the two disagreed. **Neither
	admits it**: its page reads no reply as anybody signed in, and its cookie write is refused.
	Named alone, it keeps both, which the tests above hold.
	"""

	application, held = _served_allowing(session, setup.user, "*", NAMED)

	answered = api_support.call(application, "GET", "/v1/meta", headers={"origin": NAMED})

	assert answered.headers["access-control-allow-origin"] == "*", answered.headers
	assert "access-control-allow-credentials" not in answered.headers, answered.headers

	refused = api_support.call(
		application,
		"POST",
		f"/v1/users/{setup.user.username}/signout",
		cookies={subroutine.api.security.HOST_SESSION_COOKIE: held},
		headers={"origin": NAMED},
	)

	assert refused.status_code == 403, refused.text


#: One case per axis a token can be narrowed on, because a session expresses none of them and
#: the escalation `#829` records loses all four at once. Parametrised over the *axes* rather
#: than over a list of examples, so a fifth axis added to `authentication.narrowing` and not to
#: this table shows up as a case nobody wrote.
NARROWINGS: tuple[tuple[str, dict[str, typing.Any]], ...] = (
	("scopes", {"scopes": [subroutine.permissions.TASK_READ]}),
	("project_scope", {"project_scope": [str(uuid.uuid4())]}),
	("project_write_scope", {"project_write_scope": [str(uuid.uuid4())]}),
)


@pytest.mark.parametrize(("axis", "narrowing"), NARROWINGS, ids=[one[0] for one in NARROWINGS])
def test_a_narrowed_credential_cannot_mint_a_sign_in_link (
	session: sqlalchemy.orm.Session,
	setup: Setup,
	axis: str,
	narrowing: dict[str, typing.Any],
) -> None:
	"""A session carries no narrowing, so minting one from a bounded credential widens it.

	**This is `#829`, found by the cold review of 2026-08-12 and driven end to end before it
	was filed**: a ``task:read`` token was refused ``POST /v1/tasks`` and then minted a link,
	redeemed it without presenting anything, and wrote. Every axis is lost at once, which is
	why this is parametrised over them rather than over the one that was reported.

	The refusal has to happen here because there is nowhere else it could: a
	:class:`~subroutine.db.models.identity.WebSession` has no columns to carry a scope into,
	so ``_refuse_amplification``'s compare-the-request approach has nothing to compare.
	"""

	_row, secret = subroutine.domain.authentication.issue_token(
		session, user=setup.user, title="A bounded token", **narrowing
	)

	answer = api_support.call(
		setup.application,
		"POST",
		"/v1/login-links",
		json={},
		headers={"Authorization": f"Bearer {secret.value.get_secret_value()}"},
	)

	assert answer.status_code == 403, f"{axis} did not stop a link being minted"
	assert "holds less than it would take" in answer.json()["detail"], answer.text


def test_a_credential_the_session_would_outlive_cannot_mint_a_link (
	session: sqlalchemy.orm.Session, setup: Setup
) -> None:
	"""`#356`'s rule, on the credential a link is really issuing.

	A token bounded to a month may not buy a fortnight's session *after* it expires, which is
	the same amplification `#356` closed for token issuing — an agent undoing its own bound on
	the first day.
	"""

	soon = subroutine.db.types.utcnow() + datetime.timedelta(days=1)

	_row, secret = subroutine.domain.authentication.issue_token(
		session, user=setup.user, title="Expiring tomorrow", expires_at=soon
	)

	answer = api_support.call(
		setup.application,
		"POST",
		"/v1/login-links",
		json={},
		headers={"Authorization": f"Bearer {secret.value.get_secret_value()}"},
	)

	assert answer.status_code == 403
	assert answer.json()["errors"][0]["field"] == "expires", answer.text
	assert "only a credential that never expires" in answer.json()["hint"], answer.text


def test_a_credential_that_outlasts_a_fortnight_still_cannot_mint_a_link (
	session: sqlalchemy.orm.Session, setup: Setup
) -> None:
	"""`SR#5117`, H-6 of the cold review of 2026-10-17: any expiry at all refuses the link.

	The check compared the presenter with a session ending a fortnight from now, so a token
	expiring on day twenty passed - and the session it bought slides its end forward on every use
	(`#1671`), so it was still signed in on day ninety, minting tokens of its own, long after the
	token itself was refused. Decision `#4527`: only a presenter with no bounds mints a session with
	none. A credential with no expiry still mints one.
	"""

	later = subroutine.db.types.utcnow() + datetime.timedelta(days=20)
	_row, expiring = subroutine.domain.authentication.issue_token(
		session, user=setup.user, title="Expiring in twenty days", expires_at=later
	)
	_row, lasting = subroutine.domain.authentication.issue_token(
		session, user=setup.user, title="Never expiring"
	)

	def minted (secret: typing.Any) -> typing.Any:
		"""Ask for a sign-in link with one credential."""

		return api_support.call(
			setup.application,
			"POST",
			"/v1/login-links",
			json={},
			headers={"Authorization": f"Bearer {secret.value.get_secret_value()}"},
		)

	refused = minted(expiring)

	assert refused.status_code == 403, refused.text
	assert refused.json()["errors"][0]["field"] == "expires", refused.text
	assert "only a credential that never expires" in refused.json()["hint"], refused.text

	allowed = minted(lasting)

	assert allowed.status_code == 201, allowed.text


@pytest.mark.parametrize(("axis", "narrowing"), NARROWINGS, ids=[one[0] for one in NARROWINGS])
def test_a_narrowed_credential_cannot_sign_its_owner_out_everywhere (
	session: sqlalchemy.orm.Session,
	setup: Setup,
	axis: str,
	narrowing: dict[str, typing.Any],
) -> None:
	"""`SR#3891`, M-4 (e) of the cold review of 2026-09-28, decided by `#3914`.

	A token given only the read scopes signed its owner out of every browser, since signing out
	names no permission a scope could leave out. **Refused on every axis, and the browser stays
	signed in**; an unrestricted credential still signs its owner out.
	"""

	_link, spent = subroutine.domain.sessions.mint_link(session, user=setup.user)
	_opened, cookie = subroutine.domain.sessions.redeem(session, spent)
	_row, secret = subroutine.domain.authentication.issue_token(
		session, user=setup.user, title="A bounded token", **narrowing
	)

	answer = api_support.call(
		setup.application,
		"POST",
		f"/v1/users/{setup.user.username}/signout",
		headers={"Authorization": f"Bearer {secret.value.get_secret_value()}"},
	)

	assert answer.status_code == 403, f"{axis} did not stop its owner being signed out"
	assert "holds less than it would take" in answer.json()["detail"], answer.text
	assert subroutine.domain.sessions.authenticate(session, cookie).user.id == setup.user.id

	_row, wide = subroutine.domain.authentication.issue_token(
		session, user=setup.user, title="An ordinary token"
	)

	ended = api_support.call(
		setup.application,
		"POST",
		f"/v1/users/{setup.user.username}/signout",
		headers={"Authorization": f"Bearer {wide.value.get_secret_value()}"},
	)

	assert ended.status_code == 200, ended.text
	assert ended.json()["sessions_ended"] == 1


def test_an_unrestricted_credential_still_mints_a_link (
	session: sqlalchemy.orm.Session, setup: Setup
) -> None:
	"""The control, and the half that matters more than the refusal.

	`#248` names this route as what makes browser sign-in safe to ship — a self-hoster whose
	mail relay is broken has to have a way back in. A guard that closed `#829` by refusing
	everybody would take that with it and no test above would notice.
	"""

	_row, secret = subroutine.domain.authentication.issue_token(
		session, user=setup.user, title="An ordinary token"
	)

	answer = api_support.call(
		setup.application,
		"POST",
		"/v1/login-links",
		json={},
		headers={"Authorization": f"Bearer {secret.value.get_secret_value()}"},
	)

	assert answer.status_code == 201


def test_the_axes_a_link_is_refused_for_are_the_ones_narrowing_knows_about () -> None:
	"""Derive the case list from the rule, so a fifth axis cannot be added in silence.

	``NARROWINGS`` above is a hand-written table, and a hand-written table falls behind — the
	shape this repository keeps finding. This asserts the two agree by *driving*
	``narrowing`` with each axis set alone, which is what makes adding an axis to the rule
	fail here rather than pass quietly.
	"""

	empty: dict[str, typing.Any] = {
		"scopes": [],
		"project_scope": None,
		"project_write_scope": None,
		"workspace_id": None,
	}

	assert not subroutine.domain.authentication.narrowing(**empty)

	covered = {axis for axis, _ in NARROWINGS} | {"workspace_id"}

	for axis in empty:
		assert axis in covered, f"{axis} narrows and no case above sets it"

		alone = {**empty, axis: [subroutine.permissions.TASK_READ] if axis == "scopes" else (
			[str(uuid.uuid4())] if axis.endswith("scope") else uuid.uuid4()
		)}

		assert subroutine.domain.authentication.narrowing(**alone), (
			f"{axis} set alone is not reported as a narrowing"
		)
