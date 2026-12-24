"""What only a browser can answer — item `#748`.

The 173 tests in ``tests/test_web.py`` render the app in Node, drive every request it makes,
and mount it against ``tests/dom.js``. **None of them parses ``app.css`` at all**, and that
shim cannot dispatch an event by decision — so a computed colour, a layout and a modified
click were verified by nobody. `#740` is what that cost: a link landing on the user agent's
default, browser blue and blind to both themes, found by Simon opening a page.

**This is deliberately small and stays small.** It answers the questions a DOM without a
cascade cannot, and it does not re-ask the ones Node already answers faster and without a
400MB dependency. A test here that could have been written in ``test_web.py`` is in the wrong
file.

**It skips where there is no browser, and CI can refuse the skip.** Same arrangement as
PostgreSQL: a laptop without Chromium still runs the suite, and
``SUBROUTINE_TEST_REQUIRE_BROWSER=1`` turns the skip into a failure. **Never remove that
variable to make a red build green** — the skip exists so a machine without a browser can
still run everything else, and in CI it would mean reporting success on half a test run.
"""

import functools
import json
import math
import os
import pathlib
import re
import shutil
import time
import typing
import urllib.parse

import pytest

import conftest
import subroutine.api.policy
import subroutine.api.web
import subroutine.domain.comments
import subroutine.views
import test_web

#: Every rendering the app can produce, which is what `SAMPLES` already is. Reused rather than
#: rebuilt: a second set of fixtures would be a second answer to *what does this app render*,
#: and the guard below is only worth anything while it sees all of it.
SAMPLES = test_web.SAMPLES

#: Elements the browser gives a look of its own when nothing else does. **Measured from the
#: markup rather than listed from memory** — these are the tags `SAMPLES` actually renders that
#: carry a user-agent appearance, and `span`, `div` and the headings are absent because they do
#: not.
STYLED_BY_DEFAULT = ("a", "button", "input", "select", "textarea", "fieldset")

#: What a browser is asked about each one. **Several, because one is not enough**: a base rule
#: may legitimately agree with the user agent on any single property, and requiring agreement
#: on *all* of them is what says nothing was styled at all.
TELLS = ("color", "background-color", "font-family", "border-top-width")

#: The policy headers this instance really sends (`#805`). Taken from the module that builds
#: them rather than written out, because the value under test is the one an operator gets — and
#: the import map is allowed by a *hash* of the served bytes, so a copy here would be right only
#: until the map changed and the symptom would be a blank page.
POLICY = subroutine.api.policy.headers()

#: An element deliberately left looking like the browser's own, with the reason.
#:
#: **Empty, and that is the state to keep it in.** `#747`'s argument is that a design which
#: cannot produce the fault beats a check that catches it — so an entry here is a decision to
#: let one through, and it needs to read like one.
LOOKS_LIKE_THE_BROWSER: dict[str, str] = {}


#: The element the probe draws, filled once and left empty once.
#:
#: **It must be a box whose width a font decides, and that is `SR#1585`.** The first version
#: drew a ``<p>``, which is a block: its width is the *container's*, so it read 1264 on a
#: Chromium with no fonts at all — the same 1264 it reads on a machine with them, and the same
#: 1264 an **empty** ``<p>`` reads. A number that does not move when the text is taken away
#: cannot answer whether the text was drawn. An inline box that may not wrap is as wide as its
#: glyphs and no wider, so it measures zero when there are none.
PROBE = "<span id='probe' style='white-space:nowrap'>{text}</span>"


@functools.cache
def _cannot_lay_out_text (drawn: float | None, blank: float | None) -> str | None:
	"""Return why two measured widths mean no text can be drawn, or None if it can.

	**Separated from the probe because this machine cannot reach the state it is about**
	(`SR#1567`). Chromium here has fonts, and pointing it at an empty fontconfig did not take
	them away — so the first branch below is unreachable on the machine writing it, and a guard
	written where its own failure path cannot run is untested. This project's rule for that is
	to pull the decision into something that returns a value and assert on **that**, which
	`tests/test_fixtures.py` does.

	**Zero and ``None`` are the two shapes an unusable answer comes back as**: a page that laid
	out nothing measures zero, and one whose evaluation returned nothing at all gives ``None``.
	Neither is a browser this file can drive.

	**The second reading is the empty element, and it is here because the first fix was blind**
	(`SR#1585`). Pulling the decision out made it testable and left it fed a measurement that
	could not vary with the thing being decided, so every assertion about it was true and the
	probe still passed on a machine that could draw nothing. Measuring the same element with
	its text taken out is what says the *instrument* works: if the two agree, the width is
	being decided by something other than the glyphs and this function is guessing.

	That second answer is a fault in this file rather than in the machine, so it says so — the
	remedy is to fix the probe, and a reader who is told to install fonts will install them and
	be no better off.
	"""

	if drawn and drawn != blank:
		return None

	if drawn:
		return (
			f"the probe measures {drawn} whether it is given text or not, so it cannot tell "
			f"whether chromium drew anything — fix PROBE in tests/test_browser.py to use a "
			f"box a font decides the width of"
		)

	return (
		"chromium starts here and cannot lay out text, which usually means no fonts are "
		"installed, so install a font package such as fonts-dejavu-core"
	)


def _unavailable () -> str | None:
	"""Why this file cannot run here, and what to do about it — or None if it can.

	Cached because launching a browser to ask is not free, and every item in this file asks.

	**Each answer carries its own remedy**, because there are three causes now and one shared
	remedy is wrong for two of them. The first version of the refusal below said *install one
	with 'playwright install chromium'* whatever the reason, so the very first run of the new
	Node check advised a command that cannot supply Node — `#734`'s rule, met in the change
	that made it reachable.
	"""

	# **Node before the browser, and that omission was the whole of `#927`'s H-17.** Every
	# fixture here renders the app in Node before Chromium ever sees it, so a machine with a
	# browser and no runtime cannot run this file — but this function asked only about the
	# browser, so `SUBROUTINE_TEST_REQUIRE_BROWSER` was satisfied, nothing raised, and each
	# test then skipped *inside* the fixture. Measured on a Node-less PATH: 1 passed, 37
	# skipped, exit 0, from the variable whose entire purpose is refusing that skip. The
	# defect this file's guard exists to close, one level along and wearing its own clothes.
	#
	# Cheapest question first, too: this is a PATH lookup where the next one starts a browser.
	if shutil.which("node") is None:
		return (
			"there is no JavaScript runtime on PATH and every fixture here renders in one, "
			"so install Node"
		)

	try:
		import playwright.sync_api

	except ImportError:
		return "playwright is not installed, so install it with `pip install -e '.[dev]'`"

	# **Launched *and made to lay out text*, because launching is not the question** (`SR#1567`).
	# A machine with no fonts and no fontconfig starts Chromium perfectly well and dies at the
	# first `set_content` — so this probe passed, all 66 tests ran, and all 66 errored with a
	# Playwright stack trace instead of skipping with a remedy. Measured on exactly such a
	# machine during the cold review of 2026-08-28.
	#
	# **Third turn of the same wheel, and the two above are in this file.** `SR#927`'s H-17: the
	# probe asked about the browser and every fixture also needs Node, so a Node-less PATH gave
	# 1 passed, 37 skipped, exit 0 — from the variable whose entire purpose is refusing that
	# skip. `SR#795`: every test here errored in CI for want of a browser, on six commits, while
	# the local gate stayed green. Each fix closed the instance it met; this closes the class,
	# by asking the browser to do the cheapest thing every fixture here needs it to do.
	#
	# **A computed value read back, not just a page that did not throw.** Laying out text is
	# what needs a font, and reading a width is what makes the layout actually happen rather
	# than being deferred.
	#
	# **Twice, and the second reading is the control** (`SR#1585`). One measurement says a
	# number; two say whether the number is about the text. See `PROBE`, where the first
	# version's block box read the same width empty as filled.
	try:
		with playwright.sync_api.sync_playwright() as running:
			browser = running.chromium.launch()

			try:
				page = browser.new_page()
				widths = []

				for text in ("Subroutine", ""):
					page.set_content(PROBE.format(text=text))
					widths.append(
						page.evaluate(
							"document.getElementById('probe').getBoundingClientRect().width"
						)
					)

				refusal = _cannot_lay_out_text(*widths)

				if refusal is not None:
					return refusal

			finally:
				browser.close()

	# Every failure here means the same thing to a caller: there is no browser to drive.
	except Exception as why:
		return f"chromium could not be launched ({why}), so run `playwright install chromium`"

	return None


#: Why this file cannot run here, or None. Worked out at import because that is where
#: `pytestmark` needs it.
UNAVAILABLE = _unavailable()

#: **Refusing the skip is a collection error, not a mark** (`#795`). The first version of this
#: was a `pytest_collection_modifyitems` hook in this module — and **pytest registers hooks from
#: `conftest.py` and from plugins, never from a test module**, so it never ran. Every test here
#: *errored* in CI for want of a browser instead of skipping, on six commits, while the local
#: gate stayed green.
#:
#: It was undetectable from this machine by construction: Chromium launches here, so
#: `UNAVAILABLE` is None and the skip path was dead from the day it was written. *A test that
#: cannot fail reads exactly like the point of the test*, one layer out.
#: **Through `conftest.required`, which is the second half of H-17.** This read `== "1"` where
#: `SUBROUTINE_TEST_REQUIRE_POSTGRES` has always accepted `true`, `yes` and `on` — so spelling
#: the variable either of the other ways set the guard and did nothing at all.
if UNAVAILABLE is not None and conftest.required("SUBROUTINE_TEST_REQUIRE_BROWSER"):
	raise RuntimeError(
		f"SUBROUTINE_TEST_REQUIRE_BROWSER is set and {UNAVAILABLE}. Do that, or unset the "
		f"variable — but not to make a red build green: the skip exists so a machine without "
		f"a browser can run everything else, and here it would mean reporting success on a "
		f"suite that did not run."
	)

#: Skipped rather than failed where there is simply no browser, exactly as PostgreSQL is.
pytestmark = pytest.mark.skipif(
	UNAVAILABLE is not None, reason=UNAVAILABLE or "a browser is available"
)


@pytest.fixture(scope="module", autouse=True)
def _serially () -> None:
	"""Refuse to run this file across workers, rather than letting it flake — `SR#1823`.

	**The measurement is `SR#936`'s and is on
	``test_the_browser_command_is_not_spread_across_workers``**: 9.9s serially against 15.7s
	*and a red run* under ``-n auto``, because a worker apiece launches its own Chromium and
	the machine saturates. What breaks is the page event in
	:func:`test_a_modified_click_still_belongs_to_the_browser`, and `SR#1823` re-measured it
	with the budget at **120 seconds** — it timed out there twice, so it is not a budget
	anybody can widen.

	**That guard protects the project's own commands and could not protect a person.** It
	asserts no `CHECKS` entry and no workflow step carries ``-n`` beside this file, which is
	the right shape for a tidy-up somebody makes in `scripts/check.py`. It says nothing about
	``pytest tests/test_browser.py -n auto`` typed at a terminal — which is what `SR#1823` was
	filed about, because **narrowing to one file is what you do while working on the browser**
	and ``-n auto`` is in the muscle memory from the step next door.

	**A fixture rather than a module-level check**, and that is not a style choice:
	``tests/test_fixtures.py`` imports this module for :func:`_cannot_lay_out_text`, so a raise
	at import fires in the *parallel* step — which excludes this file by name. Found by the
	gate, which went red on a check written to keep it green.

	**Refused rather than skipped**, which is `SR#795`'s rule fifty lines up: a skip here would
	report success on a suite that did not run.
	"""

	workers = int(os.environ.get("PYTEST_XDIST_WORKER_COUNT", "1"))

	if workers > 1:
		raise RuntimeError(
			f"tests/test_browser.py is run serially and this run has {workers} workers. Drop "
			f"the '-n' — `scripts/check.py` and CI both run this file on its own, and the "
			f"parallel step ignores it. A worker apiece launches its own Chromium, the machine "
			f"saturates, and the tab a ctrl-click opens never arrives at any budget."
		)


@pytest.fixture(scope="module")
def looks (tmp_path_factory: pytest.TempPathFactory) -> typing.Iterator[typing.Any]:
	"""A browser, the stylesheet, and every component's markup — one component to a page.

	**One to a page rather than all of them in one, and this was measured rather than chosen.**
	Concatenating the eighteen renderings into a single div and asking the browser what was
	there found **one `<form>` of nine**, no `<select>` at all and no `<fieldset>` — HTML
	parsing does not allow a form inside a form, and a page assembled that way silently drops
	most of what it was assembled to show. Every check over it would have passed by looking at
	almost nothing, which is `#427`'s defect wearing a browser.

	It also makes a failure name the component it is in, which a merged page cannot.

	**The bare page is separate and has to be.** A base rule for an element applies to every one
	on its page, so a control element beside the app would be styled by the very rule this is
	checking for, and the comparison would collapse into always agreeing.
	"""

	import playwright.sync_api

	rendered = test_web._rendered(tmp_path_factory.mktemp("markup"), SAMPLES)
	stylesheet = (test_web.ASSETS / "app.css").read_text(encoding="utf-8")

	with playwright.sync_api.sync_playwright() as running:
		browser = running.chromium.launch()

		try:
			page = browser.new_page()
			bare = browser.new_page()

			# **The bare page inherits what ours inherits**, and without this the check was
			# weaker than it looked: `font-family` and `color` are inherited, `body` in
			# `app.css` sets both, and a bare page's body does not — so *every* element that
			# merely inherited them counted as styled. Falsifying the `fieldset` rule proved
			# it: the mutation passed, which is a finding about the test rather than about the
			# stylesheet. Copying the computed body across leaves only what an element rule
			# decided for itself.
			page.set_content(f"<style>{stylesheet}</style><div class=\"app\"></div>")
			inherited = page.eval_on_selector(
				"body",
				"""e => {
					const style = getComputedStyle(e);
					return `font: ${style.font}; color: ${style.color};`
						+ ` background-color: ${style.backgroundColor};`;
				}""",
			)

			bare.set_content(
				f"<style>body {{ {inherited} }}</style>"
				+ "".join(f"<{tag}></{tag}>" for tag in STYLED_BY_DEFAULT)
			)

			def showing (name: str) -> typing.Any:
				"""Put one component on the page, with the real stylesheet over it."""

				page.set_content(
					f'<style>{stylesheet}</style><div class="app">{rendered[name]}</div>'
				)

				return page

			yield showing, bare
		finally:
			browser.close()


def _computed (
	page: typing.Any, selector: str, at: int, tells: typing.Sequence[str] = TELLS
) -> dict[str, str]:
	"""What the browser decided this element looks like, for the properties that tell.

	**`tells` is an argument since `SR#2275`**, and the default is what every caller before it
	asked for. A control that shipped with no rule at all agreed with its neighbour on all four
	of :data:`TELLS` — because a base `select` rule covers colour, background and family, and
	the four say nothing about *space*. What was wrong was the gap and the margin, so the caller
	that asks about a row's arrangement has to be able to name those properties.
	"""

	return dict(page.eval_on_selector_all(
		selector,
		"""(found, asked) => {
			const one = found[asked.at];
			if (!one) return [];
			const style = getComputedStyle(one);
			return asked.tells.map((name) => [name, style.getPropertyValue(name)]);
		}""",
		{"at": at, "tells": list(tells)},
	))


#: What tells two controls in one row apart — `SR#2275`. Space rather than colour, because the
#: defect was a control with **no rule at all** sitting against the rows below it, and a base
#: element rule already gives an unstyled `select` the right colours.
ARRANGEMENT = ("display", "gap", "margin-bottom", "align-items")


def test_a_browser_can_be_driven_at_all (looks: typing.Any) -> None:
	"""The floor, and it exists because the first version of this file needed it.

	Everything below reads a computed style, and a page that failed to parse reports every
	element as absent — which reads exactly like every element passing. This asserts the pages
	hold what they are supposed to hold before anything asks them a question.
	"""

	showing, bare = looks

	for tag in STYLED_BY_DEFAULT:
		assert _computed(bare, tag, 0), f"the bare page has no <{tag}> to compare against"

	seen = {
		tag
		for name in SAMPLES
		for tag in STYLED_BY_DEFAULT
		if showing(name).eval_on_selector_all(tag, "found => found.length")
	}
	missing = set(STYLED_BY_DEFAULT) - seen

	assert not missing, (
		f"{sorted(missing)} is checked below and appears on no page, so those cases look at "
		f"nothing — either the app stopped rendering it or the page is not parsing"
	)


@pytest.mark.parametrize("component", sorted(SAMPLES))
def test_no_element_is_left_looking_like_the_browser (
	looks: typing.Any, component: str
) -> None:
	"""`#747`, and `#740` is what it cost the one time it happened.

	``app.css`` styles a link in five contexts and had no base rule for one, so an anchor added
	anywhere else fell through to the user agent: browser blue, underlined, the same in both
	themes. Not a mistake somebody makes once — it is what the stylesheet does to every link
	added without a context.

	**`#747` said a guard for this would have to be a regex over selectors**, which is guarding
	a spelling and is this repository's most-repeated defect. That was true while there was no
	CSS engine in the pipeline. There is one now, so this asks the browser the actual question:
	is what this element looks like something *we* decided?

	Compared against the same tag on a page with no stylesheet, because that is what *the
	browser's default* means and nothing else is.
	"""

	showing, bare = looks
	page = showing(component)

	for tag in STYLED_BY_DEFAULT:
		if tag in LOOKS_LIKE_THE_BROWSER:
			continue

		untouched = _computed(bare, tag, 0)

		for at in range(page.eval_on_selector_all(tag, "found => found.length")):
			styled = _computed(page, tag, at)

			if any(styled.get(name) != untouched.get(name) for name in TELLS):
				continue

			markup = page.eval_on_selector_all(
				tag, "(found, at) => found[at].outerHTML.slice(0, 120)", at
			)

			raise AssertionError(
				f"a <{tag}> in {component} looks exactly like the browser's own on every one "
				f"of {list(TELLS)}, so it is unstyled rather than styled to match: {markup!r}\n"
				f"Give it a base rule in app.css, or record it in LOOKS_LIKE_THE_BROWSER."
			)


def test_an_element_added_without_a_context_is_still_ours (looks: typing.Any) -> None:
	"""`#747`'s actual claim, which the check above cannot make.

	That one asks about elements the app renders *today*, and every anchor it renders has a
	context rule — so removing the base rule for `<a>` changes nothing it can see. **The claim
	is about the next one**: an element added anywhere, by anybody, without a rule of its own.

	So this puts a bare one of each inside `.app` and asks the same question. It is the
	difference between *what we have is styled* and *what this stylesheet does to what it has
	not met*, and only the second is preventive.
	"""

	showing, bare = looks
	page = showing(sorted(SAMPLES)[0])

	page.eval_on_selector(
		".app",
		"(root, tags) => { root.innerHTML = tags.map((t) => `<${t}></${t}>`).join(''); }",
		list(STYLED_BY_DEFAULT),
	)

	for tag in STYLED_BY_DEFAULT:
		if tag in LOOKS_LIKE_THE_BROWSER:
			continue

		styled = _computed(page, tag, 0)
		untouched = _computed(bare, tag, 0)

		assert any(styled.get(name) != untouched.get(name) for name in TELLS), (
			f"a <{tag}> added with no rule of its own is exactly the browser's own on "
			f"{list(TELLS)} — which is what happened to every link before `#747`"
		)


#: The smallest set of answers the app needs to paint a listing. Written here rather than
#: reused from `test_web` because these are *wire* bodies for a browser, and that module's are
#: arguments to a render — the same values, and conflating them would make one file's fixture
#: quietly decide the other's coverage.
IDENTITY = {
	"user": {"username": "si", "is_service_account": False},
	# **What an owner really has**, because the app reads this now (`#927`'s M-25): a control
	# the reader may not use is no longer drawn, so an empty list is a page with no capture box
	# and no Complete — a different page from the one these tests are about. It was empty for as
	# long as nothing read it.
	"workspaces": [
		{
			"slug": "projects",
			"id": "w1",
			# **A title, because the masthead reads it now** (`#975`). `views.WorkspaceRef` has
			# carried one since M1 and this fixture never sent it, so a control labelling
			# workspaces by name would have been drawn here from the slug — passing while every
			# real instance showed something else. The harness's own version of `#966`.
			"title": "Subroutine",
			"role": "owner",
			"permissions": ["task:write", "comment:write", "task:delete"],
		},
		# **A second one, because the agenda at `/` spans them and that is what makes a row say
		# which** (`#965`). With one workspace `spansWorkspaces` is false, every address is a
		# bare `#42`, and the page this file could build was the short case that always fitted.
		{
			"slug": "personal",
			"id": "w2",
			"title": "Personal",
			"role": "owner",
			"permissions": ["task:write", "comment:write", "task:delete"],
		}
	],
	"instance_permissions": [],
	"credential": None,
}

#: One workspace, which is a different page rather than a smaller one — `#975`. The control
#: naming it used to be inert text, so the only thing saying where the reader was could not be
#: used to go there. Nothing here could reach that state until this.
ALONE: dict[str, typing.Any] = {
	**IDENTITY,
	# Annotated where it is read, because `IDENTITY` is a literal and mypy infers a union of
	# every value shape in it — so indexing one key is an error about all of them.
	"workspaces": typing.cast(list[typing.Any], IDENTITY["workspaces"])[:1],
}

#: A workspace's projects as `projectsRequest` receives them: `order=path`, so a pre-order in
#: **creation** order. Deliberately not alphabetical at either level, because that is what the
#: server really sends (`#974`) and a fixture already in the right order proves nothing.
PROJECTS: dict[str, typing.Any] = {
	"items": [
		{"key": "inbox", "title": "Inbox", "is_inbox": True, "depth": 0},
		{"key": "websites", "title": "Websites", "depth": 0},
		{"key": "handouts", "title": "Handouts", "depth": 1},
		{"key": "acme", "title": "Acme", "depth": 0},
	],
	"page": {"has_more": False, "next_cursor": None, "total": None},
}

#: And where work can be filed *there* — `SR#1041`. One list served for every workspace made a
#: form offering the switcher's projects indistinguishable from one offering the item's, exactly
#: as one vocabulary did.
PROJECTS_ELSEWHERE: dict[str, typing.Any] = {
	"items": [
		{"key": "inbox", "title": "Inbox", "is_inbox": True, "depth": 0},
		{"key": "errands", "title": "Errands", "depth": 0},
	],
	"page": {"has_more": False, "next_cursor": None, "total": None},
}

#: Who is in the switcher's workspace, and **nobody is in the other one** — `SR#1041`. The
#: assignee control is drawn only where the roster answers with somebody, so two empty rosters
#: cannot tell an item furnished from the right workspace from one furnished from the wrong one.
#: **The membership shape, not the user's** — `views.WorkspaceMember` nests the account under
#: `user`, and a flat row makes `people()` throw into `roster`'s catch, which reports an empty
#: workspace. Written out here because a fixture that silently produces *nobody* is
#: indistinguishable from a workspace with nobody in it, which is the whole thing under test.
MEMBERS: dict[str, typing.Any] = {
	"items": [
		{"user": {"id": "u1", "username": "si", "is_service_account": False},
			"role": "owner"},
		{"user": {"id": "u2", "username": "claude", "is_service_account": True},
			"role": "member"},
	],
	"page": {"has_more": False, "next_cursor": None, "total": None},
}

#: What the instance answers for a ref nobody minted. Only the fields the app reads.
NOWHERE: dict[str, typing.Any] = {
	"type": "about:blank", "title": "Not found", "status": 404,
	"detail": "There is no task here.", "code": "not_found",
}


def _until (
	page: typing.Any, settled: typing.Callable[[], bool], seconds: float = 5.0
) -> None:
	"""Give the page a moment to make the request a gesture set off.

	A wait rather than a sleep, so a fast machine does not pay for a slow one — and bounded, so
	the assertion that follows reports the claim rather than this timing out with nothing to say.

	**The wait has to be a Playwright call, and a ``time.sleep`` is not one** (`SR#1341`).
	Playwright's synchronous API has no background dispatcher: messages from the browser are
	processed only while the main thread is *inside* one of its calls, switching to the
	dispatcher fiber. A ``page.route`` handler — which is what fills the list every caller here
	watches — therefore never runs during a plain sleep, however long it is.

	So this spent its whole budget unable to observe anything, and passed only when the request
	happened to be dispatched during the **preceding** Playwright call. Measured, on a page
	asked to fetch after 800ms: three seconds of ``time.sleep`` left the list empty, and one
	``wait_for_timeout(200)`` filled it immediately.

	**That is why raising the five seconds was never going to help**, and why the 35x margin
	`SR#1279` measured did not cover the failure: past the last Playwright call the budget is
	not slow, it is inert. `SR#1279`'s page leak was real and worth removing, and it was not
	this.
	"""

	deadline = time.monotonic() + seconds

	while not settled() and time.monotonic() < deadline:
		page.wait_for_timeout(50)


def _chosen_view (page: typing.Any, entry: str) -> str:
	"""Open the saved views' menu and follow the entry saying this, returning its address.

	**A plain click**, which the app takes over (`followed`), so where the page lands is the app's
	doing - and the entry's own address, returned, is what opening it in a new tab would load
	(`SR#3751`). The menu closes with the choice, which is what lets the next call open it again.
	"""

	page.click(".saved-views-pick")
	link = page.locator(".saved-views-menu a", has_text=entry).first
	link.wait_for(state="visible", timeout=10_000)
	href = link.get_attribute("href")
	link.click()

	assert href is not None, f"the entry {entry} has no address"

	return str(href)


def _lettered (page: typing.Any, family: str, weight: str, seconds: float = 10.0) -> None:
	"""Wait until the face a measurement depends on has actually arrived — `SR#3168`.

	**An unloaded face is drawn as a synthesised fallback, with no error anywhere** (`SR#2873`),
	and the substitution is a different width. So a test measuring a box around text drawn in a
	weight of its own measures the fallback until the file lands. It failed a release: the
	`Release` workflow's browser job on the `v0.9.0` tag read the masthead's menu at 1207 and then
	1209, and `Build`, `PyPI` and `GitHub release` are all gated on that job.

	**Named per face rather than waited for in ``opened``, and that was measured.** A blanket wait
	on ``document.fonts.status`` was written first and abandoned: on 19 of the 95 tests here the
	set still reported ``loading`` after five seconds of polling, and in one case reported
	``loading`` while no individual face was — so it is not a signal a general wait can rest on.
	A named family and weight is answerable, and it is what a measurement actually depends on.

	**Polled from Python, never the Playwright call that evaluates a string** (`SR#1000`). That
	call takes a string and the policy this application serves has no ``unsafe-eval``, so Chromium
	refuses the injected predicate — *intermittently*, which would have replaced this flake with
	another of exactly the same shape. Caught by that guard rather than by reading.

	**``status`` on the faces, never ``document.fonts.check``.** ``check`` resolves through font
	matching, so it answers true for 600 while only the 400 file exists (`SR#2871`); asking the
	faces themselves is the half that can tell a weight apart, which is why the branding test
	reads ``[...document.fonts]``.

	**Asserted after the wait, because ``_until`` does not raise.** A wait that gives up quietly is
	a wait that does nothing, and the failure names the face rather than leaving a later assertion
	to report two pixels.
	"""

	def arrived () -> bool:
		"""Has every face of this family and weight finished loading?"""

		return bool(page.evaluate(
			"""([family, weight]) => {
				const faces = [...document.fonts].filter(
					(face) => face.family === family && face.weight === weight,
				);

				return faces.length > 0 && faces.every((face) => face.status === "loaded");
			}""",
			[family, weight],
		))

	_until(page, arrived, seconds)

	assert arrived(), (
		f"{family} {weight} never finished loading, so measuring text drawn in it reads a "
		f"synthesised fallback and the real face lands later — SR#3168"
	)


def _prioritised (
	roster: list[typing.Any], slug: str, body: str | None
) -> None:
	"""Record on the fake identity which project a workspace has just prioritised — `SR#986`.

	The instance stores this on the workspace and every surface reads it back off ``/v1/me``, so
	a stand-in that took the write and went on answering the old value would make a correct page
	look wrong. Copied rather than mutated in place, because ``IDENTITY`` is a module constant
	shared by every test in this file.
	"""

	sent = json.loads(body or "{}")

	# **Only a write that names a project**, since a workspace write may be about its settings
	# instead (`SR#2621`), and reading every one as a choice of priority cleared it on the fake.
	if "prioritised_project" not in sent:
		return

	chosen = sent.get("prioritised_project")
	spaces = [
		{**space, "prioritised_project": chosen} if space["slug"] == slug else space
		for space in roster[0]["workspaces"]
	]

	roster[0] = {**roster[0], "workspaces": spaces}


def _administering (
	identity: dict[str, typing.Any], slug: str, permission: str = "workspace:admin"
) -> dict[str, typing.Any]:
	"""Return the fake identity with one workspace's settings the reader's to change - `SR#2621`.

	``permission`` is the verb a settings page asks for: ``workspace:admin`` for a workspace's own
	settings, ``project:write`` for its projects' (`SR#2636`). Copied rather than changed in place,
	for `_prioritised`'s reason, and `tidy` puts the holder back afterwards.
	"""

	spaces = [
		{**space, "permissions": [*space["permissions"], permission]}
		if space["slug"] == slug else space
		for space in identity["workspaces"]
	]

	return {**identity, "workspaces": spaces}


def _where_it_says (page: typing.Any) -> str:
	"""Return the option the masthead's place dropdown has chosen, as a reader sees it."""

	return str(page.eval_on_selector(
		"select[aria-label='Where to look']",
		"element => element.options[element.selectedIndex].textContent.trim()",
	))


def _offered_places (page: typing.Any) -> list[str]:
	"""Return every option the masthead's place dropdown offers, as a reader reads them."""

	return list(page.eval_on_selector_all(
		"select[aria-label='Where to look'] option",
		"options => options.map((option) => option.textContent.trim())",
	))


def _settings_sent (written: list[typing.Any]) -> dict[str, typing.Any]:
	"""Return every setting the page's workspace writes have sent so far, by key - `SR#2621`."""

	return {
		key: value
		for method, wanted, body, _address in written
		if method == "PATCH" and wanted.startswith("v1/workspaces/")
		for key, value in json.loads(body or "{}").get("settings", {}).items()
	}


def _in_force_after (
	base: dict[str, typing.Any], written: list[typing.Any], target: str
) -> dict[str, typing.Any]:
	"""Return a settings read with every write this test sent to ``target`` applied - `SR#2636`.

	**The page reads what is in force again after it writes**, and a stand-in that answered the
	same thing every time would draw each write undone. A value sent is set here; null takes it
	back and leaves the default in force, which is the one inheritance modelled - enough for a
	take-back to change what is drawn, and no more.
	"""

	rows = {row["key"]: dict(row) for row in base["settings"]}

	for method, wanted, body, _address in written:
		if method != "PATCH" or wanted != target:
			continue

		for key, value in json.loads(body or "{}").get("settings", {}).items():
			rows[key] = {
				**rows[key],
				"value": rows[key]["default"] if value is None else value,
				"set_here": value is not None,
				"inherited_from": None,
			}

	return {**base, "settings": list(rows.values())}


def _absent (wanted: str, refs: set[str]) -> bool:
	"""Whether this path asks for an item the instance does not have.

	Both kinds, because a ref names a task *or* a document and the app reads a 404 from the
	first as *then it is the other* — so refusing one and answering the other would be an
	instance where every missing ref is a document, which is not a state any instance has.
	"""

	found = re.fullmatch(r"v1/(?:tasks|documents)/(\d+)", wanted)

	return found is not None and found.group(1) in refs


EMPTY = {"items": [], "page": {"has_more": False, "next_cursor": None, "total": None}}

#: One saved view, so that coming back to one can be pressed rather than reasoned about -
#: `SR#3096`. Its `q` is what the address must end up carrying, and its arrangement is a
#: board so that applying it has to move two things rather than one.
SAVED_VIEWS: dict[str, typing.Any] = {
	"items": [{
		"key": "my-bugs", "title": "My bugs", "q": "type:bug", "arrangement": "board",
		"order": None, "group_by": "status_category", "owner": "si", "shared": False,
	}, {
		# **A project's agenda, saved on that project** (`SR#3588`): its line is the place.
		"key": "websites-day", "title": "Websites day", "q": "project:websites",
		"arrangement": "agenda", "order": None, "group_by": None, "owner": "si", "shared": False,
	}],
	"page": {"has_more": False, "next_cursor": None, "total": None},
}


#: A workspace's own vocabulary, which is what a column has to be resolved through. Renamed and
#: with the default second, because a board choosing by key would be right only here.
META = {
	"statuses": {"task": [
		{"key": "triage", "label": "Triage", "category": "todo", "is_default": False},
		{"key": "ready", "label": "Ready", "category": "todo", "is_default": True},
		{"key": "doing", "label": "Under way", "category": "in_progress", "is_default": True},
	]},
	"item_types": {}, "link_types": [], "linkable_types": [], "workspaces": [],
	# **The settings registry as `/v1/meta` publishes it** (`SR#2621`), read off the real one so
	# the page draws the controls an instance would. Absent, a settings page drew none, and no
	# test here could drive one.
	"settings": [one.model_dump(mode="json") for one in subroutine.views.published_settings()],
	# **And the sections they are drawn in** (`SR#2722`), which the instance publishes beside them;
	# absent, a setting meant for a section apart was drawn among the ordinary ones.
	"setting_sections": [
		one.model_dump(mode="json") for one in subroutine.views.published_sections(withheld=())
	],
}

#: What a workspace's settings page reads - `SR#2621`. A colour and three hidden statuses set
#: here, so the page has a stored value to put back: `ready` is in this vocabulary, `archived` is
#: a document's status and `on_hold` a project's, both hidden at a terminal and drawn by nothing
#: here (`SR#2627`).
SETTINGS_HERE: dict[str, typing.Any] = {
	"scope": "workspace",
	"settings": [
		{
			"key": "appearance.colour", "value": "teal", "default": None, "set_here": True,
			"inherited_from": None,
		},
		{
			"key": "statuses.hidden", "value": ["ready", "archived", "on_hold"], "default": [],
			"set_here": True, "inherited_from": None,
		},
	],
}

#: What a project's settings page reads - `SR#2636`. `ready` is hidden on the project itself and
#: the colour comes from its workspace, so the page offers to take the statuses back; what is in
#: force afterwards is :func:`_in_force_after`'s answer.
PROJECT_SETTINGS_HERE: dict[str, typing.Any] = {
	"scope": "project",
	"settings": [
		{
			"key": "appearance.colour", "value": "teal", "default": None, "set_here": False,
			"inherited_from": {"scope": "workspace", "address": "projects", "title": "Projects"},
		},
		{
			"key": "statuses.hidden", "value": ["ready"], "default": [], "set_here": True,
			"inherited_from": None,
		},
	],
}

#: What the **other** workspace calls things — `SR#1041`. Until this existed one vocabulary was
#: served for every workspace, so an open item furnished from the wrong one and an open item
#: furnished from the right one produced identical markup, and no test here could tell them
#: apart. The same blindness `SR#1040` had, one field along.
#:
#: **`ready` and `doing` are deliberately in both**, because the tests that drive writes on an
#: item in this workspace choose `doing` — a vocabulary with nothing in common would make those
#: fail for a reason that is not their subject. What separates the two is `parked` here and
#: `triage` there.
META_ELSEWHERE: dict[str, typing.Any] = {
	"statuses": {"task": [
		{"key": "parked", "label": "Parked", "category": "todo", "is_default": False},
		{"key": "ready", "label": "Ready", "category": "todo", "is_default": True},
		{"key": "doing", "label": "Under way", "category": "in_progress", "is_default": True},
	]},
	"item_types": {}, "link_types": [], "linkable_types": [], "workspaces": [],
}

#: The one row every page here is built from. Named separately from the envelope because a
#: write is answered with the *item* and a read with a collection, and inferring the pair from
#: one literal gave the row a type nothing could index.
CARD: dict[str, typing.Any] = {
	"ref": 42, "kind": "task", "title": "Fix the pagination cursor", "project_key": "ui",
	# **No workspace, and that is the fixture being honest** (`SR#1932`). This row is served for
	# whichever workspace a page names — the same object answers a listing in `projects` and one
	# in `personal` — so declaring one here would make it claim to be somewhere it is not, and
	# `marks` prefers a row's own workspace over the page's when deciding a project chip's
	# address. The agenda's rows below do name theirs, because that fixture spans two on purpose.
	# **Nested, since `SR#512` publishes an address and `SR#959` draws one.** A row filed at
	# the top level would render a one-segment label, which is what a bare key looked like —
	# so the whole point of the change would be invisible to every page built from this.
	"project_path": "subroutine/ui",
	# **The colour in force for its project** (`SR#1027`). Without one here the accent bar is
	# drawn by nothing and the wiring that puts it there is checked by nothing — a harness that
	# cannot reach a state looks exactly like one nobody needed it to, which is the fourth time
	# a gap here has been indistinguishable from a missing test.
	"project_colour": "teal",
	# **A body, because the complaint this page's order was changed for is about one** —
	# `SR#1149` put an item's links above its description, and `SR#1820` is the bill for that
	# on a milestone. Without a description here the links sit above nothing and the geometry
	# both items are about cannot be measured at all.
	"description": "The cursor compares a sort value for equality, so a page boundary that "
		"lands between two rows sharing one repeats or skips them.",
	"status_category": "todo", "created_at": "2026-08-10T14:22:00+00:00",
}

#: **An end for the repeating card** (`SR#3774`), because an Until day is only worth emptying on
#: an item that has one: a London item from 11:00 on 5 October to 13:00 on the 6th.
SPANNING: dict[str, typing.Any] = {
	"timezone": "Europe/London", "starts_is_all_day": False,
	"starts_at": "2026-10-05T10:00:00Z", "ends_at": "2026-10-06T12:00:00Z",
}

#: What an item's links answer — `#970`. Three ends, because the claim is that a reader can tell
#: them apart without opening any of them: an unfinished blocker, a finished one, and a link that
#: is not a blocker at all and so counts towards nothing.
#:
#: **A closed end and an open one of the same kind**, because the strikethrough is a rule about
#: one of them and a fixture where every end is closed cannot tell *this line is struck through*
#: from *this stylesheet strikes everything*.
#: What refers to the item a page opens — `SR#1143`. Nine, so the allowance holds five back and
#: the reveal control is drawn: the property under test is that the page now has *two* truncated
#: sections and tells them apart.
REFERRING: dict[str, typing.Any] = {
	"items": [
		{"kind": "task", "ref": 100 + index, "title": f"The one that cites it {index}",
			"via": "comment" if index == 0 else None,
			"created_at": "2026-09-01T10:00:00Z"}
		for index in range(9)
	],
	"page": {"has_more": False, "next_cursor": None, "total": None},
}

LINKED: dict[str, typing.Any] = {
	"items": [
		{"id": "l-1", "link_type": "blocks", "label": "Blocked by", "direction": "incoming",
			"other": {"entity_type": "task", "ref": 9, "title": "Still going",
				"type": "bug", "status": "doing", "status_is_default": False,
				"project_path": "subroutine/api", "blocked": True, "is_complete": False}},
		{"id": "l-2", "link_type": "blocks", "label": "Blocked by", "direction": "incoming",
			"other": {"entity_type": "task", "ref": 10, "title": "Already finished",
				"type": "chore", "status": "cancelled", "status_is_default": False,
				"project_path": "subroutine/ui", "is_complete": True}},
		{"id": "l-3", "link_type": "relates_to", "label": "Relates to", "direction": "outgoing",
			"other": {"entity_type": "document", "ref": 4, "title": "The decision",
				"type": "decision", "project_path": "subroutine/ui", "is_complete": False}},
	],
	"page": {"has_more": False, "next_cursor": None, "total": 3},
}

#: What an item's parts answer — `SR#1218`. Two, because the claim is that a reader can tell a
#: finished part from an unfinished one without opening either.
#:
#: **A closed one and an open one**, for `LINKED`'s reason exactly: a fixture where every part is
#: closed cannot tell *this line is struck through* from *this stylesheet strikes everything*.
PARTS: dict[str, typing.Any] = {
	"items": [
		{"id": "p-1", "ref": 7, "kind": "task", "title": "The first piece", "type": "bug",
			"status": "ready", "status_is_default": True, "project_path": "subroutine/ui",
			"is_complete": False},
		{"id": "p-2", "ref": 8, "kind": "task", "title": "The second piece", "type": "chore",
			"status": "done", "status_is_default": False, "project_path": "subroutine/ui",
			"is_complete": True},
	],
	"page": {"has_more": False, "next_cursor": None, "total": 2},
}


#: What the instance answers when it will not do something — a problem document, which is what
#: every refusal here really is. The detail is what the page shows beside the form.
REFUSED: dict[str, typing.Any] = {
	"type": "about:blank", "title": "Forbidden", "status": 403, "code": "forbidden",
	"detail": "This needs the 'task:write' permission.",
}

#: The instance asking which occurrences a write is for, as it refuses one that does not say
#: (`SR#5322`): `missing_field` on ``applies_to``, its own words.
WHICH_OCCURRENCES: dict[str, typing.Any] = {
	"type": "about:blank", "title": "Unprocessable Content", "status": 422, "code": "missing_field",
	"detail": "That repeats, so this change has to say which occurrences it is for.",
	"errors": [{
		"field": "applies_to", "code": "missing_field",
		"message": "An edit to a repeating item says whether it is for this one or every one "
		"from now on.",
	}],
}

#: An answer the instance turns down, in its own words - which the page says, and never asks
#: about again (`SR#5322`).
NOT_FROM_NOW_ON: dict[str, typing.Any] = {
	"type": "about:blank", "title": "Unprocessable Content", "status": 422,
	"code": "invalid_field_value",
	"detail": "Every one from now on includes one where you cannot see it, so this cannot change "
	"from here.",
	"errors": [{
		"field": "applies_to", "code": "invalid_field_value",
		"message": "One of them is where you cannot see it.",
	}],
}

#: The row for :data:`CARD` itself, by its own address rather than by position.
CARD_ROW = ".rows li:has(a[href$='/42'])"

#: Five more cards in the same column, so the board has a tall column and an empty one — the
#: shape `#796` failed on, and the one a person meets on their first board.
#: **One of them wears no colour**, which is what makes the accent bar falsifiable: a page where
#: every row is coloured can say the edge is drawn and never that an uncoloured row is left
#: alone. `no colour` is a real answer — nothing up that project's tree has chosen one — and it
#: has to look different from a colour nobody can see.
CROWD = [
	dict(CARD, ref=100 + n, title=f"Task number {n}", project_colour=None if n == 0 else "teal")
	for n in range(5)
]


def _row (workspace_id: str, **fields: typing.Any) -> dict[str, typing.Any]:
	"""One agenda row, with its workspace named both ways from one argument — `SR#1932`.

	**A row carries `workspace` beside `workspace_id` now**, resolved by the server rather than
	by the client, and six tests here failed at once when it started arriving: every page built
	from a row without it draws a bare project label and an address missing its workspace.

	**Derived rather than guarded, and the ceiling on this file is what decided that.** The
	first version was a test asserting no fixture names the id alone — which needs no browser,
	and `test_this_file_stays_the_size_of_its_argument` refused it as the forty-fourth. It was
	right to: a helper that takes one argument and fills both keys makes the mistake
	unwriteable, where a test only reports it.

	An id that is in no workspace raises here, which is the answer worth having: `IDENTITY` is
	where the two are declared and a row pointing outside it is a fixture about nothing.
	"""

	# **Cast, because `IDENTITY` is a `dict[str, typing.Any]` whose values mypy widens to a
	# union.** The narrowing is a statement about the fixture rather than about the wire, so it
	# sits here rather than becoming a type on the fixture that every other reader would then
	# have to satisfy.
	spaces = typing.cast(list[dict[str, str]], IDENTITY["workspaces"])
	named = {space["id"]: space["slug"] for space in spaces}

	return dict(CARD, workspace_id=workspace_id, workspace=named[workspace_id], **fields)


#: What `/v1/agenda` answers — one row in each of two workspaces, so the page spans them.
#:
#: **The refs are deliberately different lengths.** `#965` was an address overflowing the column
#: it sits in, and a fixture where every address is the same width can say the gap is there and
#: never that it survives the long one.
AGENDA: dict[str, typing.Any] = {
	"date": "2026-08-17",
	"timezone": "Europe/London",
	"overdue": [],
	"today": [_row("w2", ref=2, title="Dentist appointment")],
	"in_progress": [_row("w1", ref=94, title="Recurring tasks")],
	"upcoming": [],
	"unscheduled": [_row("w1", ref=95, title="Release 0.8.0")],
	"unscheduled_total": 1,
}

#: An agenda whose rows are all in one workspace — `#966`'s case, and the one :data:`AGENDA`
#: cannot make: it spans two on purpose, so `spansWorkspaces` is true and every row's address
#: carries a workspace whether the label does or not.
ONE_WORKSPACE: dict[str, typing.Any] = {
	"date": "2026-08-17",
	"timezone": "Europe/London",
	"overdue": [],
	"today": [],
	"in_progress": [_row("w1", ref=94, title="Recurring tasks")],
	"upcoming": [],
	"unscheduled": [_row("w1", ref=95, title="Release 0.8.0")],
	"unscheduled_total": 1,
}

#: One page of rows, in the envelope every listing here uses. Enough for a link to click.
ROWS = {
	"items": [CARD, *CROWD],
	"page": {"has_more": False, "next_cursor": None, "total": None},
}

#: What `POST /v1/recurrence/parse` answers here, keyed by the phrase (`SR#94`, §6.7).
#:
#: **Copied from the real endpoint rather than invented**, and the wording matters: the whole
#: property being drawn is that the sentence comes back in *different words from the ones
#: typed*, so a fixture echoing its own key would make the page's test vacuous by agreeing
#: with it. What the server makes of a phrase is `tests/test_api_recurrence.py`'s question.
READABLE_REPEATS = {
	"every other tuesday": {
		"rule": "FREQ=WEEKLY;INTERVAL=2;BYDAY=TU",
		"description": "every other week, on Tuesday",
		"text": "every other tuesday",
		"occurrences": ["2026-08-18T09:00:00Z", "2026-09-01T09:00:00Z"],
	},
}

#: And what it answers for one it cannot read — a problem document, which is what `api`'s
#: `refusal` parses and what the disclosure has to turn into a sentence beside the box.
UNREADABLE_REPEAT = {
	"type": "about:blank",
	"title": "Unprocessable Entity",
	"status": 422,
	"code": "invalid_field_value",
	"detail": (
		"'every fortnight' is not a repeat this understands. Try 'every day', "
		"'every 14 days', 'every other tuesday', 'every month on the 30th', "
		"'every month on the last thursday' or 'every year on 19 august'."
	),
}


@pytest.fixture(scope="module")
def running (looks: typing.Any) -> typing.Iterator[typing.Any]:
	"""The real app, in a real browser, with every request answered out of memory.

	**A served page without a server**, which is the whole point: `page.route` hands the
	browser `api.web.FILES` — the same bytes the instance serves, import map and all — and
	fixture JSON for `/v1`. No socket, no database, no process to leak, and §2.2's *served as
	written* promise is what makes the substitution honest.

	It is what `tests/dom.js` cannot be. That shim mounts the app and records what it asks for;
	this one has a cascade, a layout and real events, which is the half `#722` and `#711` need
	and nothing else here can reach.
	"""

	shell = subroutine.api.web.FILES[subroutine.api.web.SHELL][0]
	#: Every page here is served under the policy the instance really sends (`#805`), so all
	#: five tests below run against it rather than one test asserting a header string. A policy
	#: that blocked the import map would show up as the app never painting — which is what
	#: `opened` already waits for, so the failure lands on whichever test met it with the reason
	#: in `violations`.
	violations: list[str] = []
	#: Every write the page made, so a gesture can be checked by what it sent rather than by
	#: what the page then looks like — the request is the fact and the render is a consequence.
	#:
	#: **Four parts, and the fourth was added for `SR#1040`.** The second is the path with the
	#: query cut off, which is what every test here matches on — and it meant the whole of
	#: *which workspace* was invisible to this fixture, since a workspace only ever reaches a
	#: write as `?workspace_id=`. A write to the wrong workspace was byte-identical here to the
	#: right one, so no test could have caught the defect that shipped. The full URL is the
	#: fourth part rather than a replacement for the second, so the eighteen tests reading
	#: position 1 are untouched.
	written: list[tuple[str, str, str | None, str]] = []
	#: What `/v1/tasks` answers, so one test can ask about a board with rows and the same board
	#: without them. A holder rather than an argument to `answered`, because the route is
	#: registered on the context once and every page shares it.
	listing: list[typing.Any] = [ROWS]
	daily: list[typing.Any] = [AGENDA]
	#: What an item's parts answer — `SR#1218`. A holder for `listing`'s reason, and it must be
	#: its own branch rather than falling through to the collection: ``?parent=`` is still
	#: ``/v1/tasks``, so without this every open item would draw the whole listing as its own
	#: sub-tasks and the strikethrough test next door would be counting rows from a board.
	parts: list[typing.Any] = [EMPTY]
	#: What an item's links answer — `SR#1820`. A holder for `parts`' reason exactly: the route
	#: is registered on the context once, so a test wanting a milestone's worth of links cannot
	#: be given one as an argument to the route.
	linked: list[typing.Any] = [LINKED]
	#: What refers to the item this page opens — `SR#1143`. A holder for `linked`'s reason: the
	#: route is registered on the context once, so a test wanting a page with mentions on it
	#: cannot be given them as an argument to the route.
	#:
	#: **Empty by default**, so the tests that predate the question open an item nothing refers
	#: to and never grow a heading about one — which is the state 88% of items are in.
	referring: list[typing.Any] = [EMPTY]
	#: Whether the item this page opens repeats — `SR#1253`. A holder for `listing`'s reason:
	#: the route is registered on the context once and every page shares it.
	#:
	#: **Off by default**, so the thirty-five tests that predate the question open an item that
	#: does not repeat and are never asked one.
	repeating: list[bool] = [False]
	#: Every repeat preview the page asked for, as its whole address and its body (`SR#3925`).
	#: Its own holder rather than a write, since it stores nothing and the tests reading
	#: ``written`` count what was stored; the whole address, because which workspace it asked
	#: travels as ``?workspace_id=`` and the path alone cannot say.
	previewed: list[tuple[str, str | None]] = []
	#: Whether a write that does not say which occurrences is refused for it (`SR#5322`), as the
	#: instance refuses an occurrence of a stopped series filed where its reader cannot see, which
	#: reads as a one-off; and every one from now on is then refused in the instance's words.
	unasked: list[bool] = [False]
	#: The status every write is answered with, or ``None`` for the ordinary success.
	refusing: list[int | None] = [None]
	#: The problem document a refused write carries - `SR#2434`. A holder for `listing`'s reason,
	#: so one test can refuse a comment for its length, with the hint that refusal really sends.
	refused_with: list[dict[str, typing.Any]] = [REFUSED]
	#: Who the reader is, so one test can ask about an instance holding a single workspace —
	#: `#975`. A holder for `listing`'s reason: the route is registered on the context once.
	roster: list[typing.Any] = [IDENTITY]
	#: Refs this instance does not have, so a jump to one can be made to fall back — `#976`.
	#: Both kinds refuse, because a ref names a task *or* a document (§6.2) and the app reads a
	#: 404 from the first as *then it is the other*.
	missing: list[set[str]] = [set()]
	#: Every path the page asked for, reads included — `#975`. `written` holds the writes, and
	#: a *read* is the only evidence that a navigation moved the page rather than the address
	#: bar: `#962`'s defect leaves the URL right, the markup unchanged and no request made, so
	#: asserting on either of the first two passes against it. `tests/dom.js` reaches the same
	#: conclusion from the other end — *assert on the requests, not on the markup*.
	reads: list[str] = []
	#: Whether the *other* workspace's vocabulary can be read at all — `SR#1041`. A reader whose
	#: credential does not reach it is a real state, and it is the one that says what an open
	#: item offers when its own words cannot be had: nothing, rather than another workspace's.
	unreadable: list[bool] = [False]

	def answered (route: typing.Any) -> None:
		"""Serve one request the way the instance would.

		``fulfill`` is Playwright's spelling and not this project's; it is an API name rather
		than prose, so it stays as the library writes it.
		"""

		wanted = route.request.url.split("://", 1)[-1].split("/", 1)[-1].split("?")[0]

		if wanted.startswith("app/"):
			body, kind = subroutine.api.web.FILES[wanted.split("/", 1)[1]]
			route.fulfill(status=200, body=body, content_type=kind)

			return

		if wanted.startswith("v1/"):
			reads.append(route.request.url.split("://", 1)[-1].split("/", 1)[-1])

			# **Before the catch-all below, which answers every write with a task** (`SR#94`).
			# A repeat preview is a POST that stores nothing, so without this it was handed a
			# card and the page rendered an empty sentence — the narrower-path-first trap this
			# fixture already records twice, arriving by method rather than by prefix.
			#
			# **It decides yes or no from the phrase**, because both branches are the point:
			# what this stands in for is the server saying *I understood* or *I did not*, and a
			# route that always agreed would leave the refusal path drawn by nothing. What the
			# words actually mean is `tests/test_api_recurrence.py`'s question, not this one.
			if wanted == "v1/recurrence/parse":
				previewed.append((
					route.request.url.split("://", 1)[-1].split("/", 1)[-1],
					route.request.post_data,
				))
				asked = json.loads(route.request.post_data or "{}").get("text", "")
				known = asked in READABLE_REPEATS

				route.fulfill(
					status=200 if known else 422,
					body=json.dumps(
						READABLE_REPEATS[asked] if known else UNREADABLE_REPEAT
					),
					content_type="application/json",
				)

				return

			if route.request.method != "GET":
				written.append((
					route.request.method,
					wanted,
					route.request.post_data,
					route.request.url.split("://", 1)[-1].split("/", 1)[-1],
				))

				# **A write the identity has to reflect, because a reader reads it back**
				# (`SR#986`). This harness answers every write with a card and remembers nothing,
				# which was true enough while every write was about an item somebody then
				# reloaded. A prioritised project is a fact about the *workspace*, and the whole
				# claim being made is that the page refetches the identity and every label
				# changes — against a stand-in that answered the old value, the product would
				# have looked broken and the harness would have looked like it had no test.
				# Fourth time a harness gap here has been indistinguishable from a missing test.
				if wanted.startswith("v1/workspaces/") and route.request.method == "PATCH":
					_prioritised(roster, wanted.split("/")[2], route.request.post_data)

				# **Asked which occurrences, where the write does not say** (`SR#5322`).
				if unasked[0] and route.request.method == "PATCH":
					answer = json.loads(route.request.post_data or "{}").get("applies_to")
					refusal = {None: WHICH_OCCURRENCES, "from_now_on": NOT_FROM_NOW_ON}.get(answer)

					if refusal is not None:
						route.fulfill(
							status=422,
							body=json.dumps(refusal),
							content_type="application/problem+json",
						)

						return

				# **A write can be made to fail**, because half of what a form does is decided
				# by the refusal: a page that only ever succeeds cannot show whether typing
				# survives one. A holder rather than an argument, for `listing`'s reason — the
				# route is registered on the context once and every page shares it.
				if refusing[0] is not None:
					route.fulfill(
						status=refusing[0],
						body=json.dumps(refused_with[0]),
						content_type="application/problem+json",
					)

					return

				route.fulfill(
					status=200, body=json.dumps(CARD),
					content_type="application/json",
				)

				return

			# **The narrower path first**, and this one bit: `"v1/meta".startswith("v1/me")` is
			# true, so the vocabulary was served the identity body — and the only symptom was a
			# drop refusing itself with *there is no status here that means in progress*, which
			# reads exactly like a workspace configured that way. `#722`'s fixture carries the
			# same warning about `/v1/tasks/42` inside `/v1/tasks/42/links`; it is the same
			# defect and this is the third place it has appeared.
			answer = (
				# **Per workspace, which it was not until `SR#1041`.** One vocabulary served for
				# every workspace made a picker furnished from the wrong one indistinguishable
				# from one furnished from the right one — `SR#1040`'s blindness, one field along.
				(
					None if unreadable[0] else META_ELSEWHERE
				) if "workspace_id=personal" in route.request.url and wanted.startswith("v1/meta")
				else META if wanted.startswith("v1/meta")
				else roster[0] if wanted.startswith("v1/me")
				# **Before the two branches below it**, which answer any numbered path with a
				# card — narrower path first, the trap this block records three times over.
				else None if _absent(wanted, missing[0])
				else (
					PROJECTS_ELSEWHERE if "workspace_id=personal" in route.request.url
					else PROJECTS
				) if wanted.split("?")[0] == "v1/projects"
				# **One workspace has members and the other has none**, which is what makes an
				# assignee control drawn from the wrong roster visible at all.
				else MEMBERS if wanted == "v1/workspaces/projects/members"
				else SETTINGS_HERE if wanted == "v1/workspaces/projects/settings"
				else _in_force_after(PROJECT_SETTINGS_HERE, written, "v1/projects/acme")
				if wanted == "v1/projects/acme/settings"
				# **One task, by its ref, before the collection it lives in** — narrower path
				# first, which is the trap this block already warns about twice. `v1/tasks/42`
				# starts with `v1/tasks`, so it was served the *collection* envelope: the app
				# read an item where a page was, and every attempt to open one landed on the
				# failure page. Nothing was asserting on an open item, so it looked like a
				# harness that simply had no test for it.
				else daily[0] if wanted.split("?")[0] == "v1/agenda"
				# **An item's links, which fell through to `EMPTY` until `#970`** — so every
				# item this harness could open had none, and a links list that said nothing
				# was indistinguishable from one nobody had written a test for.
				#
				# **Order does not matter for this one, unlike every branch above it.**
				# `fullmatch` is why: `v1/tasks/42/links` is not a full match for
				# `v1/tasks/\d+`, where it *is* a `startswith` match — which is the whole
				# difference between the two traps this block records and this line.
				else linked[0] if re.fullmatch(r"v1/tasks/\d+/links", wanted)
				# **What refers to the item** — `SR#1143`. Beside the links branch and for the
				# same reason: `fullmatch` is what keeps `v1/tasks/42/backlinks` from being
				# answered by the collection below, which is the trap this block records three
				# times already.
				else referring[0] if re.fullmatch(r"v1/tasks/\d+/backlinks", wanted)
				else (
					# **A ref for the series it belongs to is the whole of *this repeats***,
					# which is what `app.repeats` reads and what `views.repeats` reads at the
					# other end. A rule or a description would not do: those are reported on
					# both rows, and only this one says *there is another row*.
					dict(CARD, recurrence_template_ref=7, **SPANNING) if repeating[0] else CARD
				) if re.fullmatch(r"v1/tasks/\d+", wanted)
				# **The collection, and only the collection.** `startswith` also matched every
				# sub-resource — `v1/tasks/42/links` was answered with a page of *tasks* — so
				# opening an item read links that were rows and fell to the failure page. An
				# empty collection is what the fall-through gives them, which is true.
				# **An item's parts, before the collection they are drawn from** — the
				# narrower request first, which is the trap this block already records three
				# times. `?parent=` is a query rather than a path, so `wanted` cannot see it and
				# the URL has to be read the way the workspace branches above read it.
				else parts[0] if (
					wanted.split("?")[0] == "v1/tasks" and "parent=" in route.request.url
				)
				else listing[0] if wanted.split("?")[0] == "v1/tasks"
				else SAVED_VIEWS if wanted.split("?")[0] == "v1/views"
				else EMPTY
			)

			if answer is None:
				route.fulfill(
					status=404, body=json.dumps(NOWHERE),
					content_type="application/problem+json",
				)

				return

			route.fulfill(
				status=200, body=json.dumps(answer), content_type="application/json"
			)

			return

		# Every other address is the app's own — `#638` gave an item one, and `#648` made
		# anything unclaimed a 404 keyed on `Accept`, which for a browser is this page.
		route.fulfill(
			status=200, body=shell, content_type="text/html; charset=utf-8", headers=POLICY
		)

	_, bare = looks
	# **Its own context, not the styling pages'.** A page made by `browser.new_page()` owns the
	# context it was given, so a second page cannot be opened from it — and a ctrl-click's whole
	# observable is a *second page appearing in the context*. Measured by the refusal.
	context = bare.context.browser.new_context()

	# **Routed on the context, not on the page**, and the difference is the whole of what this
	# fixture exists to observe: a page routes only itself, so a tab the *browser* opened had no
	# handler, could not resolve `app.test`, and sat at `about:blank`. The one test here about
	# a new tab would have been asserting on a tab that never loaded.
	context.route("**/*", answered)

	#: Every page :func:`opened` has made, so it can close them again — `SR#1279`.
	made: list[typing.Any] = []

	def opened (
		address: str = "/", rows: typing.Any = None, agenda: typing.Any = None,
		made_of: typing.Any = None, joined: typing.Any = None, cited_by: typing.Any = None,
	) -> typing.Any:
		"""Open one address and wait for the app to have painted."""

		listing[0] = ROWS if rows is None else rows
		#: **Three links unless a caller asks**, so every test that predates truncation opens an
		#: item well inside the allowance and none of their assertions moves.
		linked[0] = LINKED if joined is None else joined
		#: **Empty unless a caller asks**, so every test that predates parts opens an item with
		#: none — which is what keeps this addition from changing eighteen other assertions.
		parts[0] = EMPTY if made_of is None else made_of
		#: **Nothing refers to it unless a caller asks** — `SR#1143`, and the same reason as
		#: `parts`: 88% of items are in that state, so it is what keeps this addition from
		#: growing a heading on eighty-two pages that never asked for one.
		referring[0] = EMPTY if cited_by is None else cited_by
		# **A holder like `listing`, for the same reason**: the route is registered on the
		# context once and every page shares it, so a caller that wants a different agenda
		# cannot be given one as an argument to the route.
		daily[0] = AGENDA if agenda is None else agenda

		# **Everything this opened before is closed** (`SR#1279`). One module-scoped context and
		# thirty-eight calls to this function left about twenty-seven pages alive at the end of
		# a run, each with the app mounted and a ten-second poll going — a cost nobody chose,
		# on the two cores a CI runner has.
		#
		# **It cost a red Browser job**, the first in fifteen runs: a switcher test asked for a
		# project and its `reads` list was empty five seconds later, where the same test takes
		# 0.14s on this machine. Re-running the same commit was green on all nine jobs.
		#
		# **Here rather than in a teardown**, because this is the only thing that makes a page
		# and the ones it makes are the ones nobody remembers. A test that opens a second tab
		# gets it from the *browser* — a modified click — which this never sees.
		for stale in made:
			if not stale.is_closed():
				stale.close()

		made.clear()

		page = context.new_page()
		made.append(page)
		page.on(
			"console",
			lambda message: violations.append(message.text)
			if "Content Security Policy" in message.text
			else None,
		)
		page.goto(f"http://app.test{address}")

		# **The policy is checked on the way past rather than in a test of its own.** A directive
		# too narrow for what the app does has two symptoms and they need different handling: a
		# blocked *module* means nothing paints, so the wait below times out with nothing to say;
		# a blocked *feature* paints fine and fails silently. Reporting the violations covers
		# both, and turns a thirty-second timeout into a diagnosis.
		try:
			page.wait_for_selector(".app", timeout=10_000)

		except Exception:
			assert not violations, (
				f"the app never painted, and it broke its own Content-Security-Policy first: "
				f"{violations}. The policy is built from the served page, so this usually means "
				f"the import map changed and its hash did not follow."
			)

			raise

		assert not violations, (
			f"the app broke its own Content-Security-Policy: {violations}. It painted anyway, so "
			f"nothing else here would have failed — a directive too narrow for what the app does "
			f"shows up as a feature quietly not working."
		)

		return page

	# **Unpacked with `*_` at every call site**, so a fifth holder costs one line here rather
	# than eighteen edits to tests that do not care. What each one *is* is documented above;
	# a test names only the holders it uses.
	def restore () -> None:
		"""Put every holder back the way a test found it — `SR#1278`.

		**These are module-scoped, so a test that changes one changes it for the rest of the
		file.** Four tests already put theirs back by hand and one says in a comment why; the
		trouble is that a restore written as the last line of a test body only runs when the
		test **passes**, which is the case that did not need one.

		It cost a run: a switcher test failed mid-body leaving a one-workspace roster behind,
		and four later tests failed on it. **One defect reported as five**, with the four
		consequences printed after the cause — so the run reads as a collapse rather than as a
		flake, and has to be reasoned about backwards.

		Called from a teardown rather than added to each test, because the hazard belongs to
		the holders and not to whoever happens to touch one next.
		"""

		listing[0] = ROWS
		daily[0] = AGENDA
		parts[0] = EMPTY
		referring[0] = EMPTY
		refusing[0] = None
		refused_with[0] = REFUSED
		roster[0] = IDENTITY
		missing[0] = set()
		repeating[0] = False
		unasked[0] = False
		previewed.clear()
		written.clear()
		reads.clear()
		violations.clear()

	try:
		yield (
			# `refused_with` before `restore`, because `tidy` takes `restore` from the end.
			opened, written, refusing, roster, missing, reads, unreadable, repeating, previewed,
			unasked, refused_with, restore,
		)
	finally:
		context.close()


@pytest.fixture(autouse=True)
def tidy (request: pytest.FixtureRequest) -> typing.Iterator[None]:
	"""Put the shared holders back after every test that could have moved one — `SR#1278`.

	**Only for tests that asked for `running`**, which is what `fixturenames` answers. Two
	tests in this file read the source and take no fixture at all; making those depend on a
	browser context to be tidied would be paying for a page in order to close it.

	**After the test rather than before**, so a failure is what triggers it. A reset at the
	start would leave the *last* test's state in place for whatever ran outside this file,
	and — more to the point — would not stop the cascade, since by then the damage is done.
	"""

	yield

	if "running" not in request.fixturenames:
		return

	*_, restore = request.getfixturevalue("running")

	restore()


def test_a_modified_click_still_belongs_to_the_browser (running: typing.Any) -> None:
	"""`#722`'s entire value, verified by nobody until there was a browser here.

	Every navigation in this app is a real anchor so that *open in a new tab*, *copy link
	address*, middle-click and the context menu all work — and `opens` decides which clicks the
	app keeps. That function is pure and covered; **whether a real browser then does what it
	predicts was covered by nothing**, and it is the half that reaches a reader.
	"""

	opened, _written, _refusing, *_ = running
	page = opened("/projects?view=list")

	# **The anchor this test clicks, not any anchor** — `SR#1823`. `a[href]` is satisfied by the
	# masthead, which `SR#868` made a link and which paints before the rows do; the wait
	# returned and the click below then auto-waited on its own budget with nothing said about
	# what it was waiting for. Waiting for the element about to be clicked is what makes the
	# failure, when there is one, a statement about the click.
	page.wait_for_selector("a[href*='42']", timeout=10_000)

	# **The masthead is one of those anchors** (`#868`), and this is the only place that can
	# say so: it lives in `App`, which uses hooks, so the render harness cannot call it and
	# `#640` has shipped four faults from exactly that gap. The *rule* — `opens` and `followed`
	# — is pure, covered, and proven against a real browser by the assertions below; what
	# needed driving is that the masthead goes through it rather than being a click handler.
	home = page.query_selector("h1 a[href='/']")

	assert home is not None, (
		"the product name is not a link home, so a reader cannot middle-click it, copy its "
		"address, or hear a screen reader announce it as a link"
	)

	with page.context.expect_page(timeout=10_000) as opened:
		page.click("a[href*='42']", modifiers=["Control"])

	tab = opened.value

	assert tab is not page, "a ctrl-click was handled by the app instead of the browser"

	# **Waited on the address rather than on a load state** — `SR#1823`, and the difference is
	# the whole defect. A tab exists before it has been anywhere, and that state is
	# `about:blank`, which is **already** `domcontentloaded`: the wait returned at once and the
	# assertion below read the empty tab. It looked like a wait and was one only for as long as
	# the navigation happened to have started first.
	#
	# **Under eight workers it does not.** `pytest tests/test_browser.py -n auto` on its own
	# gives every worker a Chromium and, for this test, a real page context; the tab is opened
	# and read before Chromium has begun the navigation. Reproduced on an unmodified tree,
	# twice, which is why it was filed as nobody's change before it was fixed.
	#
	# `wait_for_url` is a glob rather than a predicate, so it is not the string evaluation the
	# served policy forbids (`SR#1000`).
	tab.wait_for_url("**/42", timeout=10_000)

	assert "42" in tab.url, f"the new tab opened somewhere else: {tab.url}"

	tab.close()


def test_whose_work_offers_both_questions_and_sets_one_of_them (running: typing.Any) -> None:
	"""`SR#848`, `SR#2182`, `SR#2173`. The narrowing controls: what they offer, what they write,
	and that each says which answer the address is already on.

	**One test because it is one control.** `SR#2182`'s *Nobody* arrived as a second case here
	and the file's own size ratchet refused it — rightly: what is being driven is that this
	control offers three answers, groups them so the two questions are told apart, and leaves
	exactly one narrowing in the address. Split across two tests that is one property asserted
	twice and a browser started twice, for a suite whose whole risk is being slow enough to stop
	being run.

	**Two things only a browser can say, and both were reached by nothing.** An `<optgroup>`'s
	label is an *attribute*, which `tests/test_web.py`'s harness drops by decision — so *Assigned
	to* and *Answerable to* are invisible there and the reader would be facing an ungrouped list
	of twice as many names with nothing verifying otherwise. And `chooseWhose` lives inside
	`App`, which uses hooks: the render harness cannot call it, which is `SR#640`'s gap and the
	source of four shipped faults.

	**The rule being driven is that exactly one key survives.** Both narrow the same listing, so
	switching from *assigned to* to *answerable to* while leaving the first in the address would
	AND them — on a fleet, an empty page rather than an error, and the address would go on saying
	something the reader never asked for.
	"""

	opened, _written, _refusing, *_ = running
	page = opened("/projects?view=list&assignee=si")

	page.wait_for_selector(".whose select", timeout=10_000)

	# **The group labels, which is the half the text harness cannot see at all.**
	groups = [
		one.get_attribute("label") for one in page.query_selector_all(".whose optgroup")
	]

	assert groups == ["Assigned to", "Answerable to"], (
		f"the control did not group its two questions, so a reader meets one list of names "
		f"twice over: {groups!r}"
	)

	assigned = [
		one.get_attribute("value")
		for one in page.query_selector_all(".whose optgroup:nth-of-type(1) option")
	]
	# **And the second question really is offered per account**, rather than the group being an
	# empty heading.
	answerable = [
		one.get_attribute("value")
		for one in page.query_selector_all(".whose optgroup:nth-of-type(2) option")
	]

	assert answerable, "the *Answerable to* group offered nobody"

	# **The third answer, and the asymmetry is the answer rather than an oversight** — `SR#2182`,
	# Simon's question of 2026-09-07: should the control accept *Assigned to: nobody* **and**
	# *Answerable to: nobody*? The second is impossible and the instance refuses it by name.
	# Three measurements say the same thing: `answers_to`'s declared column **is**
	# `Task.assignee_id`, so `answers_to.is=unset` would compile to the identical clause
	# `assignee.is=unset` already produces; `_answerable_to` puts a person in their own set, so
	# every assigned item is answerable to somebody — driven live, `answers_to=si` was 29 rows
	# against `assignee=si`'s 26; and `SR#848` wrote it down when the field was built, that `is`
	# there *"would have to mean has an assignee at all … one question with two spellings, and
	# the narrower one lying about its subject"*.
	#
	# **So this is here to stop a later reader adding it for symmetry**: a list of people with
	# one non-person entry looks unfinished beside a list of people with none, and the repair
	# that suggests itself is the wrong one.
	assert "assignee.is:unset" in assigned, (
		f"work nobody has been given cannot be asked for, which is the majority of the backlog "
		f"on this instance — 195 of 219 ready rows: {assigned!r}"
	)
	assert not [one for one in answerable if one.endswith(":unset")], (
		f"*Answerable to* offers a nobody, which is the same rows as *Assigned to: nobody* "
		f"under a second name: {answerable!r}"
	)
	# **Last in its group**, so a reader scanning for a name does not step over it.
	assert assigned[-1] == "assignee.is:unset", (
		f"the leftovers are offered before the people: {assigned!r}"
	)

	page.select_option(".whose select", "answers_to:si")
	page.wait_for_url("**answers_to=si**", timeout=10_000)

	# **Exactly one of the two keys**, which is the rule `App` carries and nothing else could
	# drive.
	assert "answers_to=si" in page.url, f"the address did not record the question: {page.url}"
	assert "assignee=" not in page.url, (
		f"both narrowings are in the address at once, so the listing is asking for work that is "
		f"assigned to somebody *and* answerable to them: {page.url}"
	)

	# **And the third writes the request the instance answers**, rather than a flat
	# `assignee=unset` that would be resolved as a username and refused by name — `SR#2182`.
	page.select_option(".whose select", "assignee.is:unset")
	page.wait_for_url("**assignee.is=unset**", timeout=10_000)

	assert "answers_to=" not in page.url, (
		f"a second narrowing survived beside it: {page.url}"
	)

	# **And the control shows the answer the address is already on** — `SR#2199`. What it
	# *offers* and what it *writes* are both driven above and neither needs the state to be
	# forwarded, which is how two of the three answers came to be dropped between `App` and
	# the components that render this: `assignee` was forwarded when the control had one
	# answer, and `answers_to` and `assignee.is` were added to `App` alone.
	#
	# **A control disagreeing with the sentence beside it is worse than an absent one**: the
	# obvious next act is to pick something, which replaces a narrowing the reader could not
	# see they had.
	for address, selector, reads, wanted in (
		("/projects?view=list&assignee=si", ".whose select", "one => one.value", "assignee:si"),
		(
			"/projects?view=list&answers_to=si",
			".whose select", "one => one.value", "answers_to:si",
		),
		(
			"/projects?view=list&assignee.is=unset",
			".whose select", "one => one.value", "assignee.is:unset",
		),
		# **And a name the roster cannot offer** (`SR#5540`): somebody who has left, or a name typed
		# into the address. The select read empty, so nothing said why the list was short.
		(
			"/projects?view=list&assignee=keanu",
			".whose select", "one => one.value", "assignee:keanu",
		),
		(
			"/projects?view=list&answers_to=keanu",
			".whose select", "one => one.value", "answers_to:keanu",
		),
		# **`SR#2173`'s collapse, here rather than in a test of its own.** The property being
		# driven is not *this control works*; it is that a **narrowing control reflects the
		# address it was opened on**, which `SR#2199` showed is one property two controls had
		# got wrong in the same way. A second test would assert the same sentence twice and
		# start a second browser to do it, which is what this file's size ratchet is about.
		(
			"/projects?view=list&parent.is=unset",
			".narrowing input", "one => one.checked", True,
		),
		# And off is off, rather than a checkbox that is checked whatever the address says.
		("/projects?view=list", ".narrowing input", "one => one.checked", False),
		# **And the order, because the select is now the only thing saying it** — `SR#2698`
		# took away the sentence that repeated the chosen order beside the control, so a select
		# that ignored the address would leave the page with no true statement of its order.
		("/projects?view=list&order=title", ".ordered select", "one => one.value", "title"),
	):
		page = opened(address)

		page.wait_for_selector(selector, timeout=10_000)

		assert page.eval_on_selector(selector, reads) == wanted, (
			f"opened on {address} and the control did not say so"
		)


def test_a_card_is_draggable_on_the_board_and_nowhere_else (running: typing.Any) -> None:
	"""`#711`. A card that lifts with nowhere to drop it puts itself back.

	That is this codebase's inert-control defect in the one place a reader *feels* rather than
	reads — so the gesture is offered where a column can receive it and withheld on a list.

	**Here rather than in ``tests/test_web.py``** because that harness carries `href` through
	and nothing else by decision: it is a text harness, and an attribute is not text.
	"""

	opened, _written, _refusing, *_ = running
	board = opened("/projects?view=board")

	board.wait_for_selector(".board .rows li", timeout=10_000)

	assert board.eval_on_selector_all(".rows li[draggable='true']", "found => found.length"), (
		"no card on the board can be lifted"
	)

	listed = opened("/projects?view=list")

	listed.wait_for_selector(".listing .rows li", timeout=10_000)

	assert not listed.eval_on_selector_all(
		".rows li[draggable='true']", "found => found.length"
	), "a row on a list claims to be draggable and has nowhere to be dropped"


def test_dragging_a_card_to_another_column_moves_it (running: typing.Any) -> None:
	"""`#711`, and the gesture is the whole of what could not be checked before.

	**Asserted on the request rather than on the page**: the write is the fact and the render is
	a consequence of it, and a board that looked right while sending the wrong status is exactly
	the shape this project keeps finding.

	`ready` rather than `triage`, and that is the point of the fixture — this workspace's `todo`
	holds two, and the one it calls ordinary is the second. A board choosing by key would pass
	against `seed.py` and fail on the first instance that renames anything.
	"""

	opened, written, _refusing, *_ = running
	page = opened("/projects?view=board")

	page.wait_for_selector(".board .rows li[draggable='true']", timeout=10_000)
	written.clear()

	# **Named rather than *the first one***, because the board holds a crowd since `#796` and
	# whichever card is first is an accident of ordering rather than the subject of this test.
	#
	# **Aimed near the column's top, and that is not cosmetic** (`#1148`). Without a position
	# Playwright hovers the target's *centre*, and a column is as tall as its cards — so it
	# scrolls the page to reach that centre while the button is down, and Chromium then fires
	# `dragstart` for whatever card has moved under the pointer. The card lifted was the one
	# *below* the one named, deterministically, and the failure read as the board writing to the
	# wrong item rather than as the harness dragging the wrong card.
	#
	# It surfaced when the kind strip made every card ~20px taller, which is the give-away: a
	# gesture test whose subject changes with the height of something it is not about was
	# always going to break on the first layout change. The product is unaffected — a reader's
	# page does not scroll out from under their own pointer.
	page.drag_and_drop(
		f"{CARD_ROW}", "section.column:nth-of-type(2)", target_position={"x": 60, "y": 40}
	)
	page.wait_for_timeout(300)

	moves = [one for one in written if one[0] == "PATCH"]

	assert moves, f"the drop wrote nothing: {written}"

	_method, where, body, _url = moves[0]

	assert "42" in where, f"the write went to the wrong item: {where}"
	assert body is not None and json.loads(body) == {"status": "doing"}, (
		f"a drop on In progress sent {body!r} — a column is a category and the status has to "
		f"come from the workspace's own vocabulary"
	)


def test_a_card_dropped_where_it_already_was_is_not_a_write (running: typing.Any) -> None:
	"""`#711`. The commonest way a drag ends is somebody thinking better of it.

	Reporting *#42 is in progress* about a card nobody moved is a true-sounding falsehood, which
	is the shape this project keeps finding — and a wasted `PATCH` on every abandoned gesture
	besides.

	**Found by falsifying**: removing the guard left every test green, because the only drag
	being driven went somewhere else. A mutation that survives is a finding about the tests.
	"""

	opened, written, _refusing, *_ = running
	page = opened("/projects?view=board")

	page.wait_for_selector(".board .rows li[draggable='true']", timeout=10_000)
	written.clear()

	page.drag_and_drop(f"{CARD_ROW}", "section.column:nth-of-type(1)")
	page.wait_for_timeout(300)

	assert not [one for one in written if one[0] != "GET"], (
		f"a card dropped back where it started was written anyway: {written}"
	)


def test_a_column_is_a_drop_target_for_its_whole_height (running: typing.Any) -> None:
	"""`#796`, and it is the finding Simon's first-contact run produced that no test could.

	Measured before the fix, six cards in *To do* and none in *In progress*: **307px against
	78px**. The drop handler is on the column, so dragging sideways from anywhere below those
	78 pixels put the pointer over nothing — and *a full column to an empty one* is the
	commonest drag there is. `#711` shipped a gesture that mostly did not connect.

	**No test could see it and the reason matters.** `page.drag_and_drop` moves to the computed
	*centre* of the target, so it hits however small the element is; a synthetic gesture that
	teleports cannot discover that a target is too small to reach. The mechanism was right, the
	wiring was right, and the geometry — which only a browser has — was what failed.

	So this asks about the geometry, and then drops at the **bottom** of the empty column
	rather than at its middle, which is the point the old layout had nothing under.
	"""

	opened, written, _refusing, *_ = running
	page = opened("/projects?view=board")

	page.wait_for_selector(".board .rows li[draggable='true']", timeout=10_000)

	heights = page.eval_on_selector_all(
		"section.column", "found => found.map((one) => one.getBoundingClientRect().height)"
	)

	assert len(heights) > 1, "a board with one column cannot show this"
	assert max(heights) - min(heights) < 2, (
		f"the columns are {heights} — a short one is a drop target only where it reaches, and "
		f"a card dragged from further down the tall one lands on nothing"
	)

	written.clear()
	page.drag_and_drop(
		".rows li[draggable='true']",
		"section.column:nth-of-type(2)",
		target_position={"x": 120, "y": max(heights) - 20},
	)
	page.wait_for_timeout(300)

	assert [one for one in written if one[0] == "PATCH"], (
		f"a card dropped at the foot of the next column wrote nothing: {written}"
	)

	# **And a board with nothing on it yet**, which stretching alone does not answer: four
	# columns of equal height are still four columns of almost no height, and the person moving
	# their first card is exactly the one who cannot afford that. Falsifying the `min-height`
	# left every check above green, because the tallest column had cards in it.
	bare = opened("/projects?view=board", rows=EMPTY)

	bare.wait_for_selector("section.column", timeout=10_000)
	empty = bare.eval_on_selector_all(
		"section.column", "found => found.map((one) => one.getBoundingClientRect().height)"
	)

	assert empty and min(empty) > 120, (
		f"an empty board's columns are {empty} — a person's first card has almost nowhere to "
		f"be dropped"
	)


#: Two *sites*, not merely two origins. `SameSite` compares registrable domains, so a second
#: port on one host would be same-site and the check below would pass by construction — which
#: is the shape of a test that cannot fail.
OURS = "http://app.test"
THEIRS = "http://elsewhere.test"

#: A form that submits itself, because what is under test is a page needing no cooperation
#: from the reader. `#803`'s attack is a click, and this is the version of it that asks for
#: nothing at all.
POSTING = (
	"<body onload='document.forms[0].submit()'>"
	"<form method='post' action='{where}/v1/session'>"
	"<input name='link' value='sr_lnk_whatever'></form></body>"
)


def test_a_lax_cookie_is_withheld_from_a_cross_site_post (looks: typing.Any) -> None:
	"""**The one thing `#803`'s defence rests on, and only a browser can say it.**

	The confirmation page stops nothing by itself: whoever can make a browser follow one link
	can make it follow two. What stops the attack is that answering requires the *standing*
	session cookie — so the whole control is the claim that a browser will not attach a
	`SameSite=lax` cookie to a `POST` from another site.

	`api_support` sends whatever cookies a test names, so the fast suite is structurally unable
	to check this: it would be asserting on its own fixture. This drives Chromium.

	**Both directions in one test**, because the withholding half alone would pass just as well
	if cookies never worked here at all — *one of a thing* applied to a fixture.
	"""

	_showing, bare = looks
	context = bare.context.browser.new_context()

	#: Whether each submission arrived with the cookie, in the order the pages were opened.
	#: **A list rather than a map keyed on the target**, which the first version was — the
	#: target is `app.test` both times, so the cross-site run overwrote the same-site one and
	#: the control half silently stopped being checked.
	carried: list[bool] = []

	def answered (route: typing.Any) -> None:
		"""Serve the two sites, and record whether the write arrived with the cookie."""

		if "/v1/session" in route.request.url:
			carried.append("subroutine_session" in route.request.headers.get("cookie", ""))
			route.fulfill(status=204, body="")

			return

		route.fulfill(status=200, content_type="text/html", body=POSTING.format(where=OURS))

	context.route("**/*", answered)
	context.add_cookies([{
		"name": "subroutine_session", "value": "sr_web_pretend", "domain": "app.test",
		"path": "/", "sameSite": "Lax",
	}])

	try:
		for site in (OURS, THEIRS):
			page = context.new_page()
			page.goto(f"{site}/")
			page.wait_for_timeout(500)
			page.close()
	finally:
		context.close()

	assert len(carried) == 2, (
		f"{len(carried)} of 2 forms reached the endpoint, so this is not comparing two cases"
	)

	assert carried[0] is True, (
		"the app's own page could not post its session cookie, so the case below proves "
		"nothing — a fixture where cookies never work would pass it either way"
	)

	assert carried[1] is False, (
		"a form on another site reached POST /v1/session carrying the session cookie. "
		"`#803`'s confirmation is then a page that warns and stops nobody, because the "
		"attacker can submit it as easily as they can send the link."
	)


def test_the_stale_half_of_the_excuse_list () -> None:
	"""What makes an entry go away. Every allow-list in this repository owes this.

	**It took the ``looks`` fixture and never used it** (`#947`, cold review `#927`'s L-3), so a
	comparison between two module-level constants was paying for a Chromium launch — in the one
	file whose own test bounds it at seventeen cases, because a browser is 400MB and a minute of
	CI. It reads no page, so it takes no browser.

	**The subset is vacuous while the register is empty, and that is correct rather than a
	second defect.** :data:`LOOKS_LIKE_THE_BROWSER` is meant to stay `{}` — `#747`'s argument is
	that a design which cannot produce the fault beats a check that catches it. A stale-entry
	test over an empty register has nothing to say, and is what says so on the day somebody adds
	the first entry.
	"""

	assert set(LOOKS_LIKE_THE_BROWSER) <= set(STYLED_BY_DEFAULT), (
		f"{sorted(set(LOOKS_LIKE_THE_BROWSER) - set(STYLED_BY_DEFAULT))} is excused from "
		f"having a look of its own and is not a tag this checks"
	)


#: Prose exercising every construct ``app.css`` writes a rule for, put through the app's *own*
#: markdown renderer rather than written out as markup here — `#1723`.
#:
#: **A fixture that hand-wrote the elements would be checking itself.** The question is whether
#: a rule reaches something the app can produce, so the elements have to come from the renderer
#: the app ships; markup invented here would answer *is this selector well-formed*, which
#: nobody asked. ``SAMPLES``' own ``Prose`` is one sentence with a bold word in it and exercises
#: none of this, which is why eighteen rules first read as dead.
#:
#: The table's alignment markers are the only obscure part, and they are deliberate: the
#: ``.align-left`` family exists for exactly them and is reachable no other way.
RICH: dict[str, str] = {
	"text": (
		"# One\n## Two\n### Three\n#### Four\n##### Five\n###### Six\n\n"
		"A description with a **word** in it, a mention of #42, `code`, **`bold code`**, "
		"~~struck~~ text and [a link](/projects/sr).\n\n"
		"> A quotation.\n\n"
		"- one\n- two\n\n"
		"1. first\n2. second\n\n"
		"```\na block\n```\n\n"
		"| left | middle | right |\n| :--- | :----: | ----: |\n| a | b | c |\n\n"
		"---\n"
	),
	# **The class the app passes**, and without it this renders a `<div>` with no class at all,
	# so every `.prose` rule reads as dead. `app.js` calls it three ways — `prose` for a
	# description, `body` for a comment, `rendered` for a preview — and the rules are keyed on
	# those, so the sample has to be one of them to reach any of them.
	"className": "prose",
}

#: Every selector in ``app.css`` that reaches nothing the app renders in a first paint —
#: `#1723`, measured rather than reasoned about, and frozen so that a *new* one is a decision.
#:
#: **This is the register `#1722` needed and nothing had.** A comment between a selector and its
#: body merged two rules into one, so ``.rows li``'s separator became ``.meta .rows li`` and
#: matched nothing on every list, board and agenda for eleven days. Each part of that selector
#: exists, so a scan for classes the app never writes could not have caught it; only asking the
#: cascade whether the whole selector reaches an element can. A rule that goes dead that way
#: joins this set, and the test below fails because it is not in it.
#:
#: **What the entries are, and what would close each group.** These are not excuses in the sense
#: the rest of this repository uses the word — none of them is argued individually, because
#: seventy-nine arguments nobody reads is worse than one honest sentence:
#:
#: * ``App``'s own chrome — the masthead, the view switcher, the ordering and priority controls.
#:   ``App`` renders its *pre-load* state here, so none of it is drawn. Closed by `#640`.
#: * States only an interaction reaches — a column being dragged over, a disclosure opened, a
#:   preview revealed. Closed by driving them, which is what the ``running`` fixture is for.
#: * Renderings ``SAMPLES`` does not contain — a row with an assignee, a project with a colour,
#:   markdown carrying an alignment or a mention. Closed by widening ``SAMPLES``, and each one
#:   found this way is a gap in what the fast suite covers as much as in this one.
#:
#: **The set shrinks and must never silently grow.** An entry that starts matching also fails,
#: so widening ``SAMPLES`` in a later item forces this list down rather than leaving a stale
#: excuse behind — which is the failure `#405` names and this file has met twice.
NOTHING_RENDERS: frozenset[str] = frozenset(
	{
		'.adding .details .reading',
		'.adding .details .reading .next',
		'.adding .details .reading.bad',
		'.adding .details .repeats[open] summary::after',
		'.adding .kind',
		'.adding .kind label',
		'.adding .kind span',
		'.app.wide',
		'.assignee',
		# **`SR#1356`, and it is the sample set that is missing rather than the rule.** The
		# line a parent draws under its sub-task list needs `parts` on the page and a
		# `beneath` on the item, and no sample draws a parent's sub-task list at all - so the
		# whole Parts section is outside this suite, not just this rule. `SR#3076` is that
		# gap. The entry expires the moment a sample grows one, because the check below fails
		# on a registered selector that reaches something.
		'.beneath',
		'.board .column .cut',
		'.board .column .empty a',
		'.board .column .empty a:focus-visible',
		'.board .column .empty a:hover',
		'.broke',
		'.broke .detail',
		'.card .action',
		'.card .quiet',
		'.column.over',
		'.comments .body .align-center',
		'.comments .body .align-left',
		'.comments .body .align-right',
		'.comments .body .mention',
		'.comments .body a',
		'.comments .body blockquote',
		'.comments .body code',
		'.comments .body del',
		'.comments .body li',
		'.comments .body li > p',
		'.comments .body ol',
		'.comments .body pre',
		'.comments .body pre code',
		'.comments .body table',
		'.comments .body td',
		'.comments .body th',
		'.comments .body ul',
		'.cut .action',
		'.holding',
		'.holding .held',
		'.linked .over',
		'.linked a.over:hover',
		'.linked button.over:hover',
		'.mark.claimed',
		'.mark.context',
		'.meta .quiet',
		'.meta .when',
		'.note.bad',
		'.ordered',
		'.ordered .says',
		'.ordered label',
		'.ordered select',
		'.ordered select:disabled',
		'.priority',
		'.prose .mention',
		'.prose li > p',
		'.row.with-assignee',
		'.row.with-assignee .assignee',
		'.rows .quiet',
		'.top',
		'.top h1',
		'.top h1 .build',
		'.top h1::before',
		'.views',
		'.views a',
		'.views a.chosen',
		'.views a:focus-visible',
		'.views a:hover',
		'.where',
		'.where select',
		'.within',
		'.written > .rendered .mention',
		'.written > .rendered li > p',
		':root[data-theme="dark"]',
		':root[data-theme="light"]',
		}
)


@pytest.fixture(scope="module")
def reaching (
	looks: typing.Any, tmp_path_factory: pytest.TempPathFactory
) -> typing.Iterator[typing.Any]:
	"""A page holding the stylesheet, and every component as the markup a reader gets.

	**Its own *markup* and ``looks``' *browser***, which are two separate decisions.

	The markup has to differ: ``looks`` uses the text harness deliberately, so that a base
	element rule is measured against a ``<button>`` carrying no class of ours. Feeding it real
	markup would quietly turn every one of its assertions into a question about ``.action``.

	**The browser must not.** A second ``sync_playwright()`` in this file raises *"you are using
	Playwright Sync API inside the asyncio loop"* — the first session leaves its loop running, so
	the next one refuses. It passes alone and errors in a full run, which is the worst shape a
	failure can have: the fixture that opened its own session was green on every targeted run and
	red only in the gate. ``bare.context.browser`` is how the two fixtures below already reach
	it, and this follows them.

	**One component to a page, for the reason ``looks`` records**: HTML parsing does not allow a
	form inside a form, so concatenating the renderings drops most of them and every check over
	the result passes by looking at almost nothing.
	"""

	_showing, bare = looks

	staged = tmp_path_factory.mktemp("markup")
	# **The item page with its comment box previewing `RICH`** (`SR#2680`), so the rules a
	# preview needs reach real markup and can be compared with the same text in `.prose`.
	# `SAMPLES` stays in the writing state, which is where a box is most of the time and what
	# the text harness reads; only this page is asked for the other.
	previewing = {**SAMPLES["Detail"], "previewing": {"name": "body", "text": RICH["text"]}}
	rendered = test_web._markup(
		staged, {**SAMPLES, "App": {}, "Prose": RICH, "Detail": previewing}
	)
	stylesheet = (test_web.ASSETS / "app.css").read_text(encoding="utf-8")

	context = bare.context.browser.new_context()

	try:
		page = context.new_page()

		def showing (name: str) -> typing.Any:
			"""Put one component's real markup on the page, under the real stylesheet."""

			page.set_content(
				f'<style>{stylesheet}</style><div class="app">{rendered[name]}</div>'
			)

			return page

		yield showing, sorted(rendered)
	finally:
		context.close()


#: Turn a selector into the structural question *is there an element like this at all*, by
#: dropping the parts that describe a moment rather than a shape. ``:hover`` never matches
#: without a pointer and ``::after`` matches nothing by construction, so leaving them in would
#: report every such rule as dead and drown the answer.
#:
#: **Order matters and getting it wrong is silent**: functional pseudo-classes go first, because
#: ``:not(:disabled)`` would otherwise leave a stray ``(...)`` behind, and a naive alternation
#: over names turned ``:focus-visible`` into ``-visible`` and cost a measurement.
_FUNCTIONAL = re.compile(r":[a-z-]+\([^()]*\)")
_PSEUDO = re.compile(r"::?[a-z-]+")


def _structural (selector: str) -> str | None:
	"""Return what an element would have to look like to match, or ``None`` if nothing would."""

	base = selector

	while True:
		shortened = _FUNCTIONAL.sub("", base)

		if shortened == base:
			break

		base = shortened

	base = re.sub(r"\s+", " ", _PSEUDO.sub("", base)).strip()
	base = re.sub(r"[>+~]\s*$", "", base).strip()

	# ``*``, ``:root`` and a bare ``::before`` say nothing about the app's own markup: the first
	# two match every document ever written and the third matches no element at all. Asking about
	# them would answer a question nobody has.
	return base if base and base != "*" else None


def test_every_control_a_reader_types_into_looks_the_same (reaching: typing.Any) -> None:
	"""One appearance, in one place — `#1855`, the first of `#1848`'s primitives.

	**Four screens each wrote it out**: `.adding`, `.seeking`, `.linking` and `.saying`, and the
	same declarations appeared in all four — the border and padding, the focus ring, the
	placeholder colour, the disabled treatment. Four idioms for four screens is one per screen,
	which is the definition of not scaling; `#1445`'s three settings scopes would have made it
	seven.

	**And they had already drifted, which is what makes it a defect rather than tidiness.**
	`.adding :disabled` said `opacity: 0.5` where two siblings said
	`opacity: 0.5; cursor: default`, so a disabled control in the capture box showed a text
	cursor and the identical control in the search box showed an arrow. Nobody chose that.

	**Computed rather than read out of the stylesheet**, which is the whole reason `#1723`
	exists: a scan can see that four copies became one and cannot see whether the survivor
	reaches every control. What a reader meets is a border, and this asks the browser for it.

	**Falsified** by putting one screen's copy back, which changes nothing a stylesheet scan
	would notice and moves nothing here either — because the copies were identical. What it
	catches is the *next* divergence, which is the one that matters: drop `class="field"` from
	any of the four and its controls fall back to the browser's own look.
	"""

	showing, _names = reaching
	looked = {}

	for component, selector in (
		("Adding", "input.field"),
		("Seeking", "input.field"),
		("Linking", "select.field"),
		("Written", "textarea.field"),
	):
		page = showing(component)
		looked[component] = _computed(page, selector, 0)

		assert looked[component], (
			f"{component} draws no control carrying `field`, so its appearance is whatever the "
			f"browser decided rather than what this app did"
		)

	first, *rest = looked.items()

	for component, style in rest:
		assert style == first[1], (
			f"a control in {component} does not look like the one in {first[0]}, which is the "
			f"four idioms drifting again:\n  {first[0]}: {first[1]}\n  {component}: {style}"
		)

	#: **`TELLS` is the register this file measures with**, and `border-top-width` in it is what
	#: makes the agreement above mean something: four controls agreeing on *no* border is also
	#: what an unstyled page looks like, and is the shape a check like this passes by accident.
	assert first[1]["border-top-width"] not in ("", "0px"), (
		f"every control agreed on having no border at all, which is what a page with no "
		f"stylesheet looks like: {first[1]}"
	)

	# **And the narrowing row, which is a second family and had to learn this the same way** —
	# `SR#2275`. These are not `.field` controls: they are one size smaller by decision, because
	# a choice made in place is not a form being filled in. So they are compared with each other
	# rather than with the four above.
	#
	# **`Priority` shipped with no rule at all** and landed on the user agent's default — the
	# label against the select, the row against the first result. A stylesheet scan cannot see
	# that: `test_every_selector_in_the_stylesheet_reaches_something` below asks whether every
	# *rule* reaches an element, and this is the other direction, whether every *element* was
	# reached by a rule. Nothing was asking it.
	# **Both read off one real listing**, rather than each component alone: `Whose` has no
	# sample of its own — it renders through `Listing`, as `Ordered` does — and the claim is
	# about two controls sitting in one row, which is a page and not a component.
	listing = showing("Listing")
	beside = {
		name: _computed(listing, name, 0, ARRANGEMENT) for name in (".whose", ".judged")
	}

	for name, style in beside.items():
		assert style, f"the listing draws no `{name}`, so this compares nothing"

	assert beside[".judged"] == beside[".whose"], (
		f"the priority control is not arranged like the one beside it in the same row, which "
		f"is what a control with no rule at all looks like:\n  .whose: {beside['.whose']}\n"
		f"  .judged: {beside['.judged']}"
	)


def test_every_selector_in_the_stylesheet_reaches_something (
	reaching: typing.Any,
) -> None:
	"""No rule in ``app.css`` is dead, and the ones that reach nothing are the ones we know of.

	**`#1722` is why this exists and it is the shape to hold in mind.** A CSS comment sitting
	between a selector and its body merged two rules, so the separator every listing draws became
	``.meta .rows li`` and matched nothing for eleven days. **CSS never errors**, so a selector
	that matches nothing is indistinguishable from a rule that changes nothing — and the
	neighbouring rules went on working, which is why rows ran together on every surface and
	nobody could see why.

	**Only a cascade can answer it.** Every part of ``.meta .rows li`` is a class the app really
	writes, so the text scan `#1826` settled for cannot see it; ``tests/dom.js`` has no CSS
	engine at all. This asks the browser the same question a reader's browser asks.

	**Both directions, and the second is what keeps the register honest.** A selector that
	reaches nothing and is not registered means a rule has just died. A registered one that now
	reaches something means the sample set grew and the entry is stale — `#405`'s rule, which
	this repository has twice had to learn by finding excuses that had outlived their reason.
	"""

	showing, names = reaching
	stylesheet = (test_web.ASSETS / "app.css").read_text(encoding="utf-8")

	page = showing(names[0])
	declared = page.evaluate(
		"""() => {
			const out = [];
			const walk = (rules) => {
				for (const rule of rules) {
					if (rule.selectorText) {
						out.push(...rule.selectorText.split(",").map((s) => s.trim()));
					} else if (rule.cssRules) {
						walk(rule.cssRules);
					}
				}
			};
			walk(document.styleSheets[0].cssRules);
			return [...new Set(out)];
		}""",
	)

	assert len(declared) > 100, (
		f"only {len(declared)} selectors were read out of {len(stylesheet)} bytes of CSS — "
		f"has this stopped reaching the stylesheet?"
	)

	asked = {
		selector: structural
		for selector in declared
		if (structural := _structural(selector)) is not None
	}
	reached: set[str] = set()

	for name in names:
		page = showing(name)
		reached |= set(page.evaluate(
			"""(pairs) => pairs
				.filter(([, structural]) => {
					try { return document.querySelector(structural) !== null; }
					catch (bad) { return false; }
				})
				.map(([selector]) => selector)""",
			[[selector, structural] for selector, structural in asked.items()],
		))

	assert reached, "no selector matched anything, so this is checking nothing"

	dead = sorted(set(asked) - reached - NOTHING_RENDERS)

	assert not dead, (
		f"{dead} reach nothing the app renders. A rule that matches nothing changes nothing "
		f"and never errors, which is how a row separator went missing for eleven days. Either "
		f"it has just died, or something it needs is newly absent from SAMPLES"
	)

	revived = sorted(NOTHING_RENDERS & reached)

	assert not revived, (
		f"{revived} are registered as reaching nothing and now reach something. Delete them: "
		f"an excuse outliving the thing it excused is how a register stops meaning anything"
	)

	# **And a heading rule has to make a heading of what it reaches** (`SR#2679`). Asked here
	# because this page is already drawn and the file is held to its count of tests, and because
	# it is the question the register above cannot ask: `.prose h5` reached its element and drew
	# it smaller than the text under it, and a comment's headings were reached by no heading rule
	# at all and took the browser's own 0.83em. `SR#1818`'s lesson again - a rule that conforms
	# to the scale is not thereby doing its job.
	detail = showing("Detail")
	containers = (".prose", ".comments .body", ".written > .rendered")
	levels = ("h3", "h4", "h5", "h6")
	measured = detail.evaluate(
		"""(selectors) => Object.fromEntries(selectors.map((selector) => {
			const found = document.querySelector(selector);
			return [selector, found ? parseFloat(getComputedStyle(found).fontSize) : null];
		}))""",
		["div.detail h2", "div.detail > h3"] + [
			f"{container} {tag}" for container in containers for tag in ("p", *levels)
		],
	)
	missing = sorted(selector for selector, size in measured.items() if size is None)

	assert not missing, f"the Detail sample draws no {missing}, so the sizes below compare nothing"

	title, section = measured["div.detail h2"], measured["div.detail > h3"]

	for container in containers:
		text = measured[f"{container} p"]
		ladder = [measured[f"{container} {tag}"] for tag in levels]

		assert all(size > text for size in ladder), (
			f"a heading in {container} is no larger than the {text}px text under it - #, ##, ### "
			f"and #### drew at {ladder}"
		)
		assert ladder == sorted(ladder, reverse=True), (
			f"a deeper heading in {container} outranks a shallower one: {ladder}"
		)
		assert ladder[1] > ladder[2], (
			f"## and ### in {container} both drew at {ladder[1]}px, and they are the two levels "
			f"people write"
		)
		assert ladder[0] <= title, (
			f"a # in {container} drew at {ladder[0]}px, above the page's {title}px title"
		)
		assert ladder[1] <= section, (
			f"a ## in {container} drew at {ladder[1]}px, outranking the page's own {section}px "
			f"section headings - `SR#1818`'s defect from the other side"
		)

	# **And a preview draws what it previews the way it will be read** (`SR#2680`). The same
	# Markdown is on both pages - `RICH` in a description's `.prose`, and in the comment box's
	# preview on the item page - so each construct is asked for what makes it look like itself.
	# The preview had none of the prose rules, so a `###` previewed at the browser's 0.83em, a
	# list at its 40px and a quotation with no rule beside it.
	constructs = (
		"p", *levels, "ul", "ol", "li", "blockquote", "code", "pre", "table", "th", "td", "hr",
		"del",
	)
	looks_like = (
		"font-size", "font-weight", "color", "background-color", "margin-top", "margin-bottom",
		"padding-left", "border-left-width", "border-top-width", "text-align",
	)
	saved = showing("Prose")
	as_saved = {tag: _computed(saved, f".prose {tag}", 0, looks_like) for tag in constructs}
	previewed = showing("Detail")
	as_previewed = {
		tag: _computed(previewed, f".written > .rendered {tag}", 0, looks_like)
		for tag in constructs
	}
	absent = sorted(
		tag for tag in constructs if not as_saved[tag] or not as_previewed[tag]
	)

	assert not absent, f"{absent} are not drawn on both pages, so they compare nothing"

	unlike = {
		tag: {
			name: (as_saved[tag][name], as_previewed[tag][name])
			for name in looks_like
			if as_saved[tag][name] != as_previewed[tag][name]
		}
		for tag in constructs
	}
	unlike = {tag: differences for tag, differences in unlike.items() if differences}

	assert not unlike, (
		f"the preview draws these unlike the text it previews, as (saved, previewed): {unlike}"
	)

	# **Bold code is drawn bold** (`SR#2878`). The mono declares no weight and inherits the
	# prose's: `SR#2873` set `strong` to 500, JetBrains Mono ships only 400 and 600, and so
	# `**`code`**` was drawn in the regular face - the same as plain code, with nothing to say
	# so. Asked on the prose page, which `RICH` gives a bold code span.
	#
	# **Against the faces the stylesheet declares, not the ones that loaded.** These sample
	# pages are served without the font files, so every face here reports `error`; whether the
	# files arrive is the served page's question, asked in the theme test above, and whether each
	# declared face is vendored is `test_web`'s. What only this page can ask is whether bold code
	# asks for a weight a face exists for - which 500 did not, and nothing said so.
	#
	# **Shown again rather than reusing `saved`**: `showing` drives one tab, so by here the
	# preview above has moved it to the item page and `saved` names what it used to show.
	bold = showing("Prose").evaluate(
		"""() => {
			const found = document.querySelector(".prose strong code");
			return {
				asks: found ? getComputedStyle(found).fontWeight : null,
				declared: [...document.fonts]
					.filter((face) => face.family.replace(/"/g, "") === "JetBrains Mono")
					.map((face) => face.weight),
			};
		}"""
	)

	assert bold["asks"], "the prose sample draws no bold code, so nothing below is asked"
	assert bold["asks"] in bold["declared"], (
		f"bold code asks for {bold['asks']} and JetBrains Mono declares only {bold['declared']}, "
		f"so a neighbouring face draws it"
	)

	# Plain code is drawn in the lightest mono face there is, so bold code has to ask for a face
	# that is not that one or the two cannot be told apart.
	assert bold["asks"] != min(bold["declared"], key=int), (
		f"bold code asks for the lightest mono face there is, which plain code is drawn in too: "
		f"{bold}"
	)

	# **A written heading asks for a weight its face has** (`SR#2874`). The prose headings
	# declared no weight and took the browser's bold, 700, which the vendored Lexend does not
	# ship, so font matching drew them in its 600: the right face, arrived at rather than chosen.
	# Vendoring a 700 for any other reason would have made every heading in every description
	# heavier, with nothing to say so.
	headings = showing("Prose").evaluate(
		"""(levels) => ({
			found: levels.map((level) => {
				const found = document.querySelector(`.prose ${level}`);
				const style = found && getComputedStyle(found);
				return found ? {
					weight: style.fontWeight,
					family: style.fontFamily.split(",")[0].replace(/"/g, "").trim(),
				} : null;
			}),
			declared: [...document.fonts]
				.filter((face) => face.family.replace(/"/g, "") === "Lexend")
				.map((face) => face.weight),
		})""",
		list(levels),
	)

	assert all(headings["found"]), f"the prose sample lacks a heading level: {headings}"
	assert {one["family"] for one in headings["found"]} == {"Lexend"}, headings
	asks = [one["weight"] for one in headings["found"]]
	assert set(asks) <= set(headings["declared"]), (
		f"a written heading asks for {asks} and Lexend declares only {headings['declared']}, "
		f"so a neighbouring face draws it"
	)


def test_this_file_stays_the_size_of_its_argument () -> None:
	"""`#748`'s scope, held by a bound rather than by an intention.

	**Raised to 44 on 2026-09-09 for `SR#1143`, and it earns the slot on three counts at
	once.** The addition draws *what refers to this* on the item page — the browser was the one
	surface that could not answer it — and what needs a browser is not the section but the fact
	that the page now has **two** truncated lists where it had one. Their ids, their classes and
	their ``aria-controls`` are the whole of how they are told apart, and ``test_web.py``'s
	harness drops every attribute but ``href`` by decision and cannot be made to see one. Two
	elements claiming one id is the defect ``Held``'s own comment names and had nothing to
	collide with until now. And ``query_selector_all`` finds hidden elements, so whether a
	reader can *see* a row is a `bounding_box` question that only a rendered page answers.
	**One test rather than two**: the first draft split the ids from the visibility and opened
	the same page twice with the same setup, which is the fat this bound exists to catch.

	**Raised to 43 on 2026-09-06 for `SR#848`, and it fails the *could a DOM do this* test twice
	over.** The addition drives the control that asks whose work a listing is showing, which grew
	a second question — *answerable to* beside *assigned to*. Both halves need a browser and for
	different reasons: the two groups are `<optgroup label>` **attributes**, which
	``test_web.py``'s harness drops by decision and cannot be made to see, and the rule that
	exactly one of the two keys survives a change lives in ``chooseWhose`` **inside `App`**,
	which uses hooks — the render harness cannot call it, which is `SR#640`'s recorded gap and
	the source of four shipped faults. Falsified by deleting one of the two `delete` lines: the
	address then carries both narrowings and the listing asks for work that is assigned to
	somebody *and* answerable to them, which on a fleet is an empty page rather than an error.

	A browser is 400MB, a minute of CI and a new class of flakiness. It earns that by answering
	what a DOM without a cascade cannot — computed styles, layout, real events. The moment it
	starts re-rendering components or asserting on markup it is a slower copy of
	``tests/test_web.py``, and the fast suite is the one that stops being trusted.

	**Counted in tests rather than in lines, which is a correction.** The first version bounded
	the file at 160 lines, fired on its author at 162, and was raised to 180 — then the fixture
	that serves the app took it to 235 with no test added. A line count measures the prose and
	the harness; `#748`'s scope is *ten tests answering what only a browser can*, so the bound
	is now the thing the argument is about. Infrastructure may grow; the surface may not.

	**Raised to eleven on 2026-08-11, and the case is the standard to hold a raise to**
	(`#803`). The addition measures whether a browser withholds a `SameSite=lax` cookie from a
	cross-site `POST` — which is not our code but is the entire defence behind the sign-in
	confirmation, and `api_support` sends whatever cookies a test names, so the fast suite could
	only ever assert on its own fixture. A security control resting on a browser behaviour is
	what this file is for; a raise for anything a DOM could answer is not.

	**And a list of forbidden words was the version before that**, which failed on its own
	list — `#546`'s shape for the third time here, and ``tests/dom.js`` records the same trap
	arriving through the word *click* inside the sentence forbidding it.

	**Raised again on 2026-09-04 for `#1855`, and the case is the one this file was written
	for.** The addition asks whether a control in each of four screens *looks the same* — a
	computed border, padding and font, taken from a real cascade. `#1855` folded four copies of
	that appearance into one class, and a stylesheet scan can see that four became one while
	being structurally unable to see whether the survivor reaches every control: `#1826` settled
	for exactly such a scan and recorded that it could not see a scoped rule reaching a heading,
	and ``tests/dom.js`` has no CSS engine at all. What a reader meets is a border, and only a
	browser knows what it is.

	**Raised to twelve on 2026-08-13 for `#846`, and it is the clearest raise so far.**
	``#748`` named three things this file exists for — a modified click, **layout**, and
	``axe-core`` — and until now it had measured none of the second. The addition asks whether
	a board's columns fit the window, which is a question about the cascade, the flex line and
	the viewport at once: there is no arrangement of ``tests/dom.js`` that can answer it, so it
	fails the "could a DOM do this" test in the direction that justifies the cost.

	**What earns it is the defect, not the category.** Three of seven columns were off-screen
	on a wide display, and the only thing announcing them sat at the bottom of a container as
	tall as its tallest column — several thousand pixels down. It was found by a person opening
	the page, which is where nine of this browser's defects have come from, and this file is
	the only thing that could have found it first.

	**Read for fat before raising**, as this docstring requires of itself: the addition sets
	two viewports and makes two assertions, and the second is what stops the first passing
	vacuously against a board that never overflowed. Neither is removable.

	**Raised to thirteen for `#863`, and the case is that it is `#846`'s own bill.** That fix
	uncapped the *frame* so a board could use the screen; the form standing above the board
	inherited it, and since the fields are laid out with ``auto-fit`` the column count — and
	whether a time sits beside its date or below it — followed whichever view you had opened
	the box from. Found by the same person on the same surface, which is where ten of this
	browser's defects have come from.

	It is squarely `#748`'s named third scope and there is no arrangement of ``tests/dom.js``
	that reaches it: the question is what ``repeat(auto-fit, minmax(190px, 1fr))`` *resolves
	to* against a computed container width, which needs a cascade and a layout.

	**Read for fat**: the addition opens the same form in two views at one viewport and
	compares one computed value. The viewport is set wide deliberately — at a narrow one both
	views collapse to a single column and agree for a reason that has nothing to do with the
	fix, which is the vacuous pass this docstring already warns about once.

	**Raised to fourteen for `#908`, and it is the plainest case yet.** The theme is built on
	``light-dark()``, which resolves against the *cascaded* ``color-scheme`` — so what colour
	the page actually paints is a question with no answer outside a CSS engine, and
	``tests/dom.js`` has none by decision. Every other test could pass with the whole feature
	inverted.

	The requirement is `#441`'s eighth and it names the case exactly: dark and light **with a
	user choice**. Its one interesting state is a reader whose system says dark and who wants
	this page light — which needs an emulated media preference and a stored value at once, and
	is reachable nowhere else in this repository.

	**Read for fat**: three measurements, not two. *The page changed* is not the claim — pinning
	light has to land on the colour a light system gets, or the page has merely become a third
	thing; and the first assertion is what stops the comparison passing against a stylesheet with
	no themes in it at all. The reload is the no-flash script's only witness, since ``app.js``
	writes the attribute only when the control is used.

	**Raised to fifteen for `#911`, and it is `#846`'s category with a sharper number.** `#748`
	names layout as one of the three things this file exists for, and the addition asks where two
	elements are *relative to each other* — beside, or below. There is no arrangement of
	``tests/dom.js`` that answers it: the shim has no cascade and no layout, so an element laid
	out alongside another is indistinguishable there from one stacked under it.

	**What earns it is the defect and its size.** Falsified by restoring the old flex row, the
	identity line measures **191px inside a 300px card** — over a third of every card's width
	going to a button while the title wrapped to three lines beside it. Found by Simon opening
	the board, which is where eleven of this browser's defects have come from.

	**Read for fat**: two assertions and one query. The first is the defect; the second says the
	properties and the action went *under* the title rather than being deleted, which is the
	other way a title could be given its width and is not this.

	**Raised to sixteen for `#94`, and it paid for itself before it was committed.** The repeat
	preview is `#640` in its purest form: every piece of it is pure and separately tested — the
	request builder, the component, the two rules that decide what goes on the wire — and the
	*wire* is a real `input` event, a fetch, and a `useState` that has to land in the render
	that reads it. That is the seam four faults have shipped through, each found by Simon
	rather than by the build, and `tests/dom.js` calls components as plain functions so it can
	render an answer handed to it and can never ask whether anything fetches one.

	**What it caught on its first run was mine, and it was live.** The guard dropping an answer
	overtaken in flight compared the new phrase against the one already *held* — true of every
	new phrase — so the first preview stuck and nothing typed after it was ever shown. Every
	other test passed. The fix is a ref written at ask-time, which is a question only something
	recorded when the request goes out can answer.

	**Read for fat**: two gestures and three assertions, and none is removable. The first pair
	is the readable branch and the property that makes it a check rather than a mirror — the
	sentence must not be the words that were typed. The third is the refusal, which is a
	different path through `App` and the one a reader stuck on wording actually meets; without
	it the `catch` is drawn by nothing. What the server makes of a phrase is deliberately not
	asked here — that is `tests/test_api_recurrence.py`, and this fixture stands in for the
	server saying yes or no rather than for its judgement.

	**Raised to seventeen for `#927`'s M-24, and the case is that this file could not see the
	*failing* half of anything.** Every harness here answers a write with a card, so the whole
	of what a form does when a write is refused — which is where its typing lives — was drawn
	by nothing. Three forms cleared themselves synchronously while the request was in flight, so
	a 403, a 409, a 429 or a dropped connection reported the failure over a box that had already
	been emptied.

	It is not a category this file has covered and it is exactly what it is for: a real
	``submit``, a promise that has not settled, and the value of a DOM node afterwards.
	``tests/dom.js`` calls components as plain functions, so there is no event to dispatch and
	no element to read back — the same argument as `#94`'s above, aimed at the branch nobody had
	built a fixture for.

	**Raised to eighteen for `#959`**, and the case is *pressing* a control. Decision `#957` §4
	makes a project label clickable and says it narrows the page to that path; `tests/dom.js`
	drops every attribute but ``href`` and has no navigation at all, so it can say a mark
	carries an address and never that following it arrives anywhere. A link nobody has clicked
	is the inert control this project keeps shipping.

	**Raised to nineteen for `#963`**, and the case is geometry a unit test cannot reach —
	`#911`'s argument, one page along. Whether an item opened from a board is narrower than the
	screen is a question about layout, and ``tests/dom.js`` has no cascade; the rule beside it
	in ``tests/test_web.py`` says the frame is given the right class and says nothing about how
	wide the page then is.

	**And it is the first test here that opens an item at all**, which is why it cost fixture
	work rather than a docstring: the route answered every path beginning ``v1/tasks`` with the
	*collection*, so a single item read as a page and every attempt landed on the failure page.
	Nothing had ever tried, so a harness that could not do it looked like one nobody needed.

	**Raised to twenty for `#962`**, and the case is that this is the *third* defect of one
	shape: `go` writes the address bar and nothing else, so a handler that stops there moves
	the address and leaves the page as it was. The other two were the project label and
	`widen`'s own missing half, and both were caught here — nothing in the fast suite can see
	it, because every one of these callbacks lives in `App`, which `tests/dom.js` cannot call
	(`#640`). A category with three instances and no cheaper reader is what this file is for.

	**Twenty-one for `#965`**, which is `#911`'s case with a different pair of boxes: whether an
	address touches the title beside it is whether two rectangles overlap. The rule that
	produces it is one CSS declaration with no JavaScript to unit-test, so unlike the others
	here there is no cheaper reader at all.

	**Twenty-two for `#966`**, and it is the only raise here that is not a new *category*: it is
	`#959`'s claim driven on the state that broke it, an agenda whose rows are all in one
	workspace. `AGENDA` spans two on purpose, so the case Simon met was the one nothing could
	build — the second harness gap of the day, and the same shape as the first.

	**Twenty-three for `#969`**, and the case is a control's *current value*: a `<select>` fires
	no `change` for the option already selected, so a page that names a workspace it is not
	narrowed to also cannot reach it. Neither half is markup — `tests/dom.js` drops every
	attribute but `href`, so it cannot read `selected`, and "choosing what is already chosen
	does nothing" is a fact about a real control.

	**Twenty-four for `#970`**, and the number has now moved 17 → 24 in two days. That is the
	first thing to say about this raise, because six of them in a row is the shape a cap stops
	meaning anything in — it is on `#970` for Simon, and the next person wanting one should read
	all seven of these paragraphs as a set rather than only the one above.

	The case: two claims about the *cascade*, which is what this file exists for and what
	`tests/dom.js` structurally cannot answer — it drops every attribute but ``href``, so it
	cannot see a class, let alone what the class resolves to.

	- **A closed item is struck through.** One CSS declaration with no JavaScript to unit-test,
	  which is `#965`'s argument: there is no cheaper reader at all.
	- **A mark in a link line is drawn like a mark on a row**, which is the whole of Simon's
	  request — *the same type of indicators should be present on all, so a user may familiarize
	  themselves*. A consistency claim about appearance is a cascade question by definition, and
	  it caught a real collision: ``.linked a`` is one class more specific than ``.mark``, so
	  every chip on the page took the link colour and lost its outline. A shared component makes
	  two surfaces *say* the same thing and does nothing about how they are drawn.

	**Read for fat**: one page for the reference and one for the subject, because a selector that
	could fall back to the link's own chip would compare the thing with itself. Three properties
	rather than one, because ``.linked a`` set colour, border and padding, and a mark that took
	only two of them would still read as styled. The strikethrough half asserts *exactly one* of
	three lines, which is what tells the rule from a stylesheet that strikes everything.

	**Read for fat**: two gestures and three assertions, and the fixture gains one holder. The
	success half is not padding — it is one line away from the refusal half in the code, and a
	form that never cleared would put the last capture into the next one, which is the failure
	this change could most easily have introduced.

	**24 to 26, for `SR#975` and `SR#976`, and the two share one argument.** Both are new
	instances of `SR#962` — `go` writes the address bar and nothing else, so a handler that stops
	there moves the address and leaves the page as it was. That has shipped **three** times, was
	found by a browser every time, and is invisible to everything cheaper: the callbacks live in
	`App`, which `tests/dom.js` cannot execute (`SR#640`), and that file will not dispatch an
	event on purpose — *a test that wants to click needs a real DOM, not a larger pretence*.

	**What was kept out is the argument for the two that went in.** Which entries the masthead
	offers, how a project tree orders, and whether a query is nothing but a ref are all pure
	functions, and all three are checked in `tests/test_web.py` at no cost here. What is left is
	the wiring, which is the only half that has ever actually broken.

	**The number is more interesting than any single raise**, which `SR#964` is the item for: 17
	to 26 in three days, and the shape most of them share is this one.

	**26 to 27, for `SR#986`, and it is that same shape a fifth time.** A prioritised project is
	set from a button in `App`'s own callback, which does three things — write, refetch the
	identity, reload the listing — and each one alone leaves a page that looks entirely correct
	and is wrong: writing without refetching moves the rows under labels still saying the old
	thing, and refetching without reloading does the reverse. `tests/dom.js` cannot execute
	`App` (`SR#640`) and will not dispatch an event by decision, so there is no cheaper reader.

	**27 to 28, for `SR#1008`, and this one is geometry rather than wiring.** A folded column
	claims to take about a character's width, and `writing-mode: vertical-rl` is what makes that
	true — one CSS declaration with no JavaScript, where a `transform` would look identical in a
	screenshot and occupy the width it had. `SR#965` is the same argument one property along and
	is the strongest kind this file takes: there is no cheaper reader, because there is nothing
	to unit-test. The wiring rode along rather than earning a slot of its own — the decision,
	the storage and the rendering are pure and checked in `tests/test_web.py`, three tests there
	against one gesture here.

	**28 to 29, for `SR#1019`, and it is `SR#965`'s kind again — there is nothing cheaper.** The
	claim is that three families of mark are *drawn* as three different things, and the whole of
	that lives in the cascade: `.mark.identity` fills, `.mark.state` outlines, `.mark.address`
	does neither. `tests/dom.js` drops every attribute (`SR#784`), so it can report that a class
	was written and nothing about whether anything looked different — which is precisely the
	defect being fixed, since eleven chips already differed by a class that drew them alike.

	**Read for fat, and the rest of a day's work stayed out.** The families, both suppression
	rules, the sigils, the claim wording and the tag marks are all decided in `marks`, which is
	pure — seven tests in `tests/test_web.py` against one here, and this one asserts three
	relationships rather than any literal, so it survives a theme change.

	**29 to 30, for `SR#1027`, and this is the strongest case this file takes.** The claim is
	that eight colours are each *legible* and each *distinguishable from the other seven*, in
	both themes. Every value is a `light-dark()` pair, so the number a reader actually meets is
	computed by the browser from `color-scheme` — `tests/dom.js` cannot compute one at all, and
	a literal written into a Python test would assert the value we typed rather than the value
	anybody sees. `SR#1021` is the recorded proof: a token that did not exist satisfied every
	comparison in this file while every filled mark on the served instance was blank.

	**And the second property has no other reader anywhere.** Contrast says a colour can be read
	against its background; nothing said two colours can be told apart from *each other*, which
	is the entire point of a categorical palette. A palette can pass every contrast assertion
	ever written and still put two projects in shades nobody separates.

	**Read for fat, and the rest stayed out.** The registry, the refusals, the inheritance walk
	and the merge rule are all pure and are checked in `tests/test_settings.py` and
	`tests/test_transport_equivalence.py` — thirteen tests there against one here, and this one
	asserts two arithmetic properties rather than any literal, so it survives every value being
	retuned.

	**Raised to thirty-two for `SR#1040`, and these two are the plainest raises this file has
	had.** A person changed the status of an item and it cancelled a *different* item, in a
	different workspace, wearing the same number — then the page followed it there, so they were
	left looking at somebody else's work which they had just altered. Six other controls had the
	same defect and nobody had met them; the widest overwrites a title, a description, both
	dates and a status in one request.

	**Nothing cheaper could have found it, in two separate ways.** The rule lives in `App`,
	which `tests/dom.js` cannot execute (`SR#640`) — that alone is the ordinary argument. The
	second is sharper: **every other test in this file opens an item in the workspace the
	switcher holds**, where the right answer and the wrong one are the same string. A fixture
	that cannot reach a state looks exactly like one nobody needed it to, for the fifth time
	here, and the state in question is *an item opened from the agenda*.

	**Two rather than one, because they are two mechanisms.** The first drives five controls on
	an open item and asserts each write names the item's own workspace; the second presses Back
	and Forward, which involves no write at all and which fixing every write leaves untouched.
	Folding them together would have hidden that.

	**Read for fat**: the first is a loop over a table of gestures rather than five tests, and
	the two it cannot reach are named in `NOT_DRIVEN_HERE` with the reason. Everything about
	*which* workspace an address means is `chosenWorkspace` and `parseAddress`, both pure and
	both already checked in `tests/test_web.py` — what is left here is the wiring, which is the
	only half that broke.

	**Raised to thirty-three for `SR#1041`, which is `SR#1040`'s other half and fails as a wrong
	*offer* rather than as a wrong write.** An item opened from the agenda was furnished from the
	workspace the switcher held: its status picker offered statuses that item cannot be moved to
	and omitted the ones it can, its project list named somewhere it cannot be filed, and its
	controls were drawn on permissions from the wrong workspace — so Edit, Complete and the
	comment box appeared for a reader who may only read there, and every one would have been
	refused when pressed. `allowedIn`'s own comment calls that worse than not drawing them.

	**Which options a control really holds, and whether a control exists at all, are facts about
	a rendered page.** `tests/dom.js` drops every attribute but `href` (`SR#784`) and calls
	components as plain functions, so it can neither read a `<select>`'s options nor run the
	binding, which lives in `App` (`SR#640`).

	**And the fixture could not have shown it until now**, which is the same finding as
	`SR#1040`'s: one vocabulary was served for every workspace and both workspaces carried
	identical permissions, so furnishing an item from the wrong one produced byte-identical
	markup. `META_ELSEWHERE` and the roster swap are what make the two tellable apart.

	**Read for fat**: three claims in one test — the vocabulary, the requests the other two
	answers were asked for, and the controls — because they are one rule and would otherwise be
	three pages of the same setup. `offered`, `notOffered` and `allowedIn` are pure and are all
	checked in `tests/test_web.py`; what is left here is the wiring.

	**Raised to thirty-four for `SR#1041`'s sibling `SR#1042`, and this is the last of that
	family.** The item was right and what furnished it was right; the **listing underneath**
	still came from the workspace the switcher held, so going into a project from an item opened
	elsewhere — or stepping forward onto one — left one workspace's backlog under an address
	naming another, and a linked item was addressed into the wrong workspace with it.

	**Four gestures in one test because they are one claim reached four ways**: a chip on an
	open item (which the masthead also reaches, through `narrow`), Back and Forward (the
	`popstate` handler), the masthead's own options, and a search. The first three fall to
	separate mutations; the fourth is the only thing that distinguishes *refetching* the new
	workspace's answers from *moving the state everything else reads*, which are two halves of
	one step and were separably wrong.

	**Nothing cheaper reaches any of it.** `popstate` is a real history event, a `<select>`'s
	options are a rendered fact, and every one of these bindings lives in `App` (`SR#640`).
	`parseAddress` and `chosenWorkspace` are pure and are both already checked in
	`tests/test_web.py`; what is left here is the wiring, which is the only half that broke.

	**Read for fat, and most of the feature was kept out.** `prioritisedHere`,
	`prioritisedSentence`, `rankedByPriority` and both dropdown marks are pure functions and are
	all checked in `tests/test_web.py` at no cost here — six tests there against one gesture and
	three assertions here. What is left is the wiring, which is the only half that has ever
	actually broken.

	**Raised to thirty-five for `SR#800`, and the case is that the raise beside it did not
	cover it.** `SR#863` measures the add form across two *views* and this measures the add form
	against the *edit* form — which sits inside `.detail` and is 50px narrower, one whole column
	at `minmax(190px, 1fr)`. A cap is a maximum, so `SR#863`'s fix could never bind there, and
	its test could never see it: both of its pages measure the same element in the same
	container. **Two tests of one shape, and neither is the other's duplicate.**

	**Nothing cheaper reaches it.** The claim is where a field lands, which is the cascade, a
	container's padding and a grid resolving against an available width — `tests/test_web.py`
	has no cascade and `SR#863`'s own comment records that asking for the specified
	`grid-template-columns` measures the stylesheet rather than the layout.

	**Read for fat**: one gesture per form and two assertions, and the second is what stops the
	first passing at a viewport where both collapse to one column.

	**Raised to thirty-six for `SR#1253`, and it is the clearest kind of raise there is**: the
	shim states in its own file that a test wanting to click needs a real DOM and that growing
	it is the wrong answer. The addition asks whether a gesture on a repeating item **holds its
	write back** until somebody has answered — a change event, a `useState` landing in the
	render that draws the panel, and a click on a button that does not exist until it has. Every
	other part of that feature is pure and is tested in ``tests/test_web.py``; the seam between
	them is reachable nowhere else, and it is the seam four faults have shipped through.

	**And what it is worth is a whole surface.** The edit form sends every control it shows on
	every save, so without the question a repeating item cannot be changed from the browser at
	all — and the page would look entirely well until somebody pressed Save on one.

	**Raised to thirty-seven for `SR#1341`, and this one is not about the product.** It is about
	:func:`_until`, which four tests in this file rely on and which could not observe anything:
	Playwright's synchronous API dispatches browser messages only inside its own calls, so the
	``time.sleep`` loop ran no ``page.route`` handler and the list every one of those four
	watches stayed empty. They passed only when the request happened to be dispatched during
	the preceding call, and failed in CI when it was not — twice, across two items, with the
	cause misattributed both times.

	**Nothing cheaper reaches it, and this is the strongest form of that claim in the file**:
	the subject *is* Playwright's dispatch, so it needs a real page, a real route handler and a
	real request arriving after the gesture. ``tests/dom.js`` records what the app asks for and
	has no dispatcher to be blind about.

	**Read for fat**: one ``evaluate``, one call to the helper, one assertion. There is no
	second gesture and no second shape, because one late request is the whole claim.

	**What it is worth is the other four.** Without it they degrade in silence to *passes when
	the request was early*, which is a guard that reports on the scheduler rather than on the
	page — and the failure it produces is unexplainable from the log, which is what cost two
	items and two wrong diagnoses.

	**Raised to thirty-nine for `SR#1424`, and four candidates became two.** Both are about the
	*existence and geometry of a grid track*, which is `SR#748`'s named second scope.

	**What earns the first is that the obvious test passes against the defect.** It asks whether
	who-has-a-row begins at the same x on every row, and it was falsified two ways: restoring
	the chip fails it, and — the one that matters — sizing the track `max-content` instead of
	fixing its width leaves the markup byte-identical, the cell present and `SR#1414`'s wording
	intact, and the edge ragged at 962px against 1120px. Every row is its own grid, so a
	content-sized track resolves per row and rebuilds the very defect this replaces, one layer
	down in CSS. Only the left edges can tell the two apart.

	**The second is §12.2a's drop rule against the one column excepted from it**, and it is here
	rather than in the fast suite for a mechanical reason: the claim is that a *class* is on an
	element, and `flatten` carries `href` and a textarea's value and drops every other
	attribute, so both of its pages read identically there.

	**Two candidates did not earn it and are not here.** *A column absent when nobody has
	anything* and *a column kept when one person has all of it* are two halves of one rule and
	are now one test, not two; and *the board keeps its chip* is a call to a pure function,
	which `_addressing` drives in `tests/test_web.py` in a millisecond.

	**Raised to forty for `SR#1820`, and what earns it is the item's own acceptance.** Every
	other half of that change is pure and is checked in ``tests/test_web.py`` — what is drawn,
	what is held back, the control's wording, the heading still counting every link, and the
	storage round-trip. What none of them can say is the thing the change is *for*: that a
	milestone's description comes above the fold. A markup test is byte-identical whether the
	body lands at 600 pixels or at 2,400, so the claim is a window height, a flex column and
	eighteen rows resolving against each other — and the second assertion, which reproduces the
	defect by revealing them, is what stops the first passing against a page that drew no links.

	**And it is `SR#1008`'s raise a second time, deliberately.** The state, the storage and the
	callback live in ``App``; ``tests/dom.js`` cannot execute it and will not dispatch an event.
	The reload is the half that has ever actually broken.

	**Raised to forty-one for `#1723`, and the case is that this file has been the only thing
	able to see a whole class of defect and has never been asked.** `#1722` was a CSS comment
	sitting between a selector and its body: the two rules merged, the separator every listing
	draws became ``.meta .rows li``, and **no listing, board or agenda drew a line between two
	rows for eleven days**. CSS never errors, so a selector matching nothing is indistinguishable
	from a rule that changes nothing — and the neighbouring rules went on working, which is why
	it was invisible.

	**No other instrument here can reach it.** Every part of that selector is a class the app
	really writes, so the text scan `#1826` settled for cannot see it; ``tests/dom.js`` has no
	cascade at all and ``test_web.py``'s harness dropped every class until this item. The
	question *does this selector reach an element* has an answer only inside a CSS engine, which
	is this file's own definition of what it is for.

	**Read for fat**: one test rather than one per rule, and both assertions are load-bearing —
	the first catches a rule that has just died, the second catches a register entry that has
	outlived its reason, which is the failure `#405` names and this file has already met twice.
	It is falsified both ways: reinstating `#1722`'s comment reports ``.meta .rows li`` by name,
	and registering a selector that does match fails the second.

	**44 to 45, for `SR#3096`, and it is the wiring shape this file already takes five times.**
	Coming back to a saved view runs in `App`'s own callback, which `tests/dom.js` cannot
	execute (`SR#640`) and will not dispatch an event for by decision. The claim is that the
	address ends up carrying the whole expansion - `SR#649`'s bound, that a view expands into
	the address rather than replacing it with a name - and `go` writing the address while the
	page stays as it was is the defect that has shipped **three** times here.

	**Read for fat**: one gesture, and four assertions that are one claim between them. Three
	say each saved part reached the address and the fourth says the view's *name* did not, which
	is the half that fails if somebody ever reaches for the shorter `?view=my-bugs`. The
	conversion either side of the click is pure and carries six tests in `tests/test_web.py`.

	**45 to 46, for `SR#3567`, and it is that wiring shape again, with the browser's own Back in
	it.** Whether the add form is open is `App`'s state, which `tests/dom.js` cannot execute
	(`SR#640`), and the claim is about moving between pages: a link the page draws, a view link
	and a `popstate` from Back, none of which the shim has. Against the old code it failed at
	the first move, and three near misses of the fix each failed at their own assertion.

	**Read for fat**: one page and every move the claim names. `SR#3566`, landed beside it, added
	no test: the note's link is asked of the write that
	`test_a_refused_write_leaves_what_was_typed_where_it_was` already lands.

	**46 to 47, for `SR#3568`, found while building the raise above.** The same `App` state, in
	the edit form: left open on one item it stayed open on the next, and **Save** wrote what was
	typed on the first onto the second. The move is the browser's own Back, a `popstate` that
	`tests/dom.js` does not have, between two items this harness can only tell apart through a
	route on the page. Against the code before it, the form was still open on the second item.

	**Read for fat**: one move and three assertions, each a way the typing could reach the wrong
	item: the form left open, the form reopened still holding it, and a write.

	**47 to 48, for `SR#3573`, and it is navigation this file already takes.** The journal page
	became one of the tabs, and whether the row is drawn, which tab is in force and where a tab
	or the dropdown lands are questions about a masthead drawn from `App`'s state and about real
	loads of addresses, neither of which `tests/dom.js` has.

	**Read for fat**: one page per claim - a workspace's row, a project's without the tab, the
	journal's own row - then its two ways out, and the item's button.

	**48 to 49, for `SR#5302`, and it is a form reading back a control it drew.** A task whose
	assignee has left the workspace was edited through a select whose roster offered nobody of that
	name, so it held *Nobody*, and every save sends what the form shows: saving for the title
	unassigned them, and the answer was 200. Which option a select holds is its ``selected``
	attribute, which ``tests/test_web.py``'s harness drops by decision, and what a save sends is
	``readForm`` reading the drawn form, which only a page has. Against the code before, the
	select held *Nobody*.

	**Read for fat**: one item, one save, and two assertions - the select holding the assignee and
	the save sending it back. The server's half, that an unchanged assignee is not asked about, is
	driven over the API and the terminal, where it belongs.
	"""

	source = pathlib.Path(__file__).read_text(encoding="utf-8")
	tests = re.findall(r"^def (test_\w+)", source, re.M)

	assert len(tests) > 1, "no tests were found, so this is checking nothing"

	assert len(tests) <= 49, (
		f"this file holds {len(tests)} tests: {tests}. Seventeen answering what only a browser "
		f"can is the agreed scope; past this it is a second suite, and the fast one is the one "
		f"that stops being run. Raising it is a decision — read the addition for fat first, and "
		f"read every raise in this docstring as a set: it has moved 17 to 49."
	)


def test_a_repeating_item_is_asked_about_before_anything_is_written (
	running: typing.Any,
) -> None:
	"""`SR#1253`, decision `SR#1249` §6 — and the wire is the whole of what is being checked.

	Every piece of this is pure and tested next door: `repeats` reads the item, `edited` and
	`assignRequest` put the answer on the wire, and both shapes are driven against a real
	instance in ``tests/test_web.py``. What none of that can reach is `App` deciding to **hold
	the write back** — a change event on a `<select>`, a `useState` that has to land in the
	render that draws the panel, and a click on a button that only exists after it.

	``tests/dom.js`` says in its own words that a test wanting to click needs a real DOM and
	that growing the shim is the wrong answer, so this is not a raise for something cheaper
	could answer.

	**What it is worth is the failure it prevents.** The browser's form sends every control it
	shows on every save, so with the question missing a repeating item cannot be changed from
	this page at all — every save and every hand-over answers 422. That is a whole surface
	going dark on a class of item, and it would look exactly like a working page until somebody
	pressed Save on one.

	**Read for fat**: one gesture, one click and three assertions. The first is that nothing was
	written — which is the half a page that asked *and wrote anyway* would pass without — the
	second that the answer reached the wire, and the third that the item is what the write is
	about.

	**And an emptied Until day clears the end** (`SR#3774`), folded in as `SR#3705`'s deferral was,
	because this already opens the form and saves from it. The card has an end, and emptying its
	day is a save `edited` reads against what the form opened with, which `save` handed on only to
	a deferral until M-21 of the cold review of 2026-09-28 found it.
	"""

	opened, written, _refusing, _roster, _missing, _reads, _unreadable, repeating, *rest = running
	unasked = rest[1]

	repeating[0] = True

	try:
		page = opened("/")
		page.wait_for_selector(".listing.agenda", timeout=10_000)
		page.click(".listing.agenda a.row[href='/projects/subroutine/ui/94']")
		page.wait_for_selector(".detail .doing label.assign", timeout=10_000)
		written.clear()

		page.select_option(".detail .doing label.assign:last-of-type select", "si")
		page.wait_for_selector(".asking", timeout=10_000)

		assert not [one for one in written if one[0] == "PATCH"], (
			f"handing over a repeating item wrote before anybody had answered: {written}"
		)

		page.click(".asking button:text('Every one from now on')")
		page.wait_for_timeout(300)

		writes = [one for one in written if one[0] == "PATCH"]

		assert writes, f"answering the question wrote nothing: {written}"

		_method, where, body, _url = writes[0]

		assert json.loads(body or "{}") == {"assignee": "si", "applies_to": "from_now_on"}, (
			f"the answer did not reach the wire: {body!r}"
		)
		# **The item this page is showing, which is `CARD` whatever the address said** — this
		# harness answers every numbered path with the one card, and that is `#1040`'s trap
		# rather than something to assert around: what matters here is that the answer travelled
		# with the write, and *which item* is asked properly two tests down.
		assert where == "v1/tasks/42", f"the write went somewhere unexpected: {where}"

		# **And the one save on a repeating item that is never asked about** (`SR#3705`): a
		# deferral alone, which is for the occurrence in front of you whatever the answer (Simon's
		# decision on `SR#1308`). So `App` skips the question and the deferral goes by itself.
		page.click(".detail button.edit")
		page.wait_for_selector(".detail form.editing input[name=snooze]", timeout=10_000)
		written.clear()

		page.fill(".detail form.editing input[name=snooze]", "2026-10-02")
		page.click(".detail form.editing button[type='submit']")
		page.wait_for_timeout(300)

		deferred = [json.loads(one[2] or "{}") for one in written if one[0] == "PATCH"]

		assert page.locator(".asking").count() == 0, "a deferral was asked which occurrences"
		assert deferred, f"the deferral was not saved: {written}"
		# **The version rides along where the item has one**, and this harness's card has none;
		# and the zone its day was read in, as every body carrying a date has (`SR#3755`).
		assert set(deferred[0]) - {"expected_version"} == {"snooze", "timezone"}, deferred

		# **And an emptied Until day clears the end** (`SR#3774`): unfixed, `edited` read this save
		# as one from a form that opened with no end, and lent the emptied day the start's.
		page.click(".detail button.edit")
		page.wait_for_selector(".detail form.editing input[name=ends]", timeout=10_000)

		assert page.input_value(".detail form.editing input[name=ends]") == "2026-10-06", (
			"the card's end never reached the form, so emptying it would prove nothing"
		)

		written.clear()
		page.fill(".detail form.editing input[name=ends]", "")
		page.click(".detail form.editing button[type='submit']")
		page.click(".asking button:text('Just this one')")
		_until(page, lambda: any(one[0] == "PATCH" for one in written))

		cleared = [json.loads(one[2] or "{}") for one in written if one[0] == "PATCH"]

		assert cleared and "ends" in cleared[0] and cleared[0]["ends"] is None, (
			f"emptying the Until day did not clear the end: {cleared}"
		)

		# **And asked after all, where only the instance knows it repeats** (`SR#5322`, decided
		# in `SR#5285`), folded in because this already saves and hands over: an occurrence of a
		# stopped series filed where its reader cannot see reads as a one-off, so the page asked
		# nothing and every save was refused. The refusal puts the question; *just this one* saves
		# it, and *every one from now on* is said in the instance's words and not asked again.
		repeating[0] = False
		unasked[0] = True
		page = opened("/")
		page.wait_for_selector(".listing.agenda", timeout=10_000)
		page.click(".listing.agenda a.row[href='/projects/subroutine/ui/94']")
		page.wait_for_selector(".detail button.edit", timeout=10_000)
		page.click(".detail button.edit")
		page.wait_for_selector(".detail form.editing input[name=title]", timeout=10_000)
		written.clear()

		page.fill(".detail form.editing input[name=title]", "Fix the deploy script today")
		page.click(".detail form.editing button[type='submit']")
		page.wait_for_selector(".asking", timeout=10_000)
		page.click(".asking button:text('Just this one')")
		_until(page, lambda: len([one for one in written if one[0] == "PATCH"]) == 2)

		saves = [json.loads(one[2] or "{}") for one in written if one[0] == "PATCH"]

		assert "applies_to" not in saves[0] and saves[1].get("applies_to") == "this_one", saves
		assert saves[1]["title"] == "Fix the deploy script today", saves

		page.wait_for_selector(".detail .doing label.assign", timeout=10_000)
		written.clear()
		page.select_option(".detail .doing label.assign:last-of-type select", "si")
		page.wait_for_selector(".asking", timeout=10_000)
		page.click(".asking button:text('Every one from now on')")
		page.wait_for_selector(".note.bad", timeout=10_000)

		handed = [json.loads(one[2] or "{}") for one in written if one[0] == "PATCH"]

		assert [one.get("applies_to") for one in handed] == [None, "from_now_on"], handed
		assert "where you cannot see it" in page.inner_text(".note.bad"), (
			"the instance's refusal of every one from now on was not said"
		)
		assert page.locator(".asking").count() == 0, "a refused answer was asked about again"

		# **And a refused save that moved the item is not asked about** (`SR#5545`, a survivor of
		# the cold review of 2026-11-30): the answer would send the save again, and with it the
		# move, from the item as it was opened. The move stands and the note says so.
		page = opened("/")
		page.wait_for_selector(".listing.agenda", timeout=10_000)
		page.click(".listing.agenda a.row[href='/projects/subroutine/ui/94']")
		page.wait_for_selector(".detail button.edit", timeout=10_000)
		page.click(".detail button.edit")
		page.wait_for_selector(".detail form.editing input[name=parent]", timeout=10_000)
		written.clear()

		page.fill(".detail form.editing input[name=parent]", "7")
		page.fill(".detail form.editing input[name=title]", "Fix the deploy script tonight")
		page.click(".detail form.editing button[type='submit']")
		page.wait_for_selector(".note.bad, .asking", timeout=10_000)

		moves = [one for one in written if one[0] == "POST" and one[1].endswith("/move")]

		assert page.locator(".asking").count() == 0, "a save that moved the item asked again"
		assert "was moved" in page.inner_text(".note.bad"), page.inner_text(".note.bad")
		assert len(moves) == 1, f"the item was moved {len(moves)} times: {written}"

	finally:
		repeating[0] = False
		unasked[0] = False


def test_a_wide_screen_shows_every_column_the_board_has (running: typing.Any) -> None:
	"""`#846`, and the first thing here that measures *layout* — `#748`'s named third scope.

	Found by the browser's only reader, on a display twice as wide as the page was using. A
	list wants a reading measure and the frame gave one to everything; a board wants columns,
	and a task's four categories plus a document's three are seven of them. Three sat off the
	right-hand edge, and the one thing announcing them — the scrollbar — is at the bottom of a
	container as tall as its tallest column, which on a real board is thousands of pixels down.

	**Both viewports, because one of them cannot fail.** Wide alone would pass against a board
	that had never overflowed; narrow alone says nothing about the fix. The pair says the
	columns fit when there is room and scroll when there is not, which is the whole claim.
	"""

	opened, _written, _refusing, *_ = running
	mixed = {
		"items": [
			dict(CARD, ref=n, kind=kind, status_category=category, title=f"{category} {n}")
			for n, (kind, category) in enumerate(
				[
					("task", "todo"), ("task", "in_progress"), ("task", "done"),
					("document", "draft"), ("document", "current"), ("document", "superseded"),
				],
				start=200,
			)
		],
		"page": {"has_more": False, "next_cursor": None, "total": None},
	}
	page = opened("/projects?view=board", rows=mixed)

	page.wait_for_selector(".board .column", timeout=10_000)
	page.set_viewport_size({"width": 2200, "height": 900})

	# **Asked of the element that scrolls**, not of the window: the page can be perfectly
	# scrollable while a strip inside it is clipping content, which is exactly what happened.
	clipped = ".board .columns"
	room = page.eval_on_selector(
		clipped, "node => node.scrollWidth - node.clientWidth"
	)

	assert room <= 1, f"{room}px of columns are off-screen on a display with room for them"

	page.set_viewport_size({"width": 700, "height": 900})

	assert page.eval_on_selector(clipped, "node => node.scrollWidth - node.clientWidth") > 1, (
		"nothing overflows even at 700px, so the check above passes whatever the frame does"
	)

	page.close()


def test_the_two_forms_put_a_field_in_the_same_place (running: typing.Any) -> None:
	"""`SR#800`, Simon driving `SR#755`: *"I instinctively look in the same place."*

	The add form and the edit form are the same component and the same field order — what
	differed was the **wrapping**, because ``auto-fit`` asks the container and the two forms have
	different containers. The edit form sits inside ``.detail``, which spends 24px of padding and
	a 1px border on each side. 50px, which at ``minmax(190px, 1fr)`` is a whole column.

	**`SR#863` fixed the neighbouring half and could not fix this one**, which is why this
	outlived it by ten days. That gave ``.adding`` its own ``max-width``, and a maximum binds
	only where there is room to spare — inside ``.detail`` the form was *already* narrower, so
	the cap was never reached and the comment claiming the count was "now stable" was true of one
	form and false of the other.

	**Wide on purpose.** Below 906px both forms collapse to the same smaller count and agree for
	a reason that has nothing to do with the fix — the same trap `SR#863`'s own test records one
	function down.

	**Read for fat**: one gesture per form and two assertions. The second is what stops the first
	passing against a viewport where both forms are one column, which is the state a broken fix
	most easily produces.
	"""

	opened, _written, _refusing, *_ = running

	# The same measurement `SR#863` uses, and for its reason: a `<fieldset>` lays its contents
	# out in an anonymous box, so the *specified* `grid-template-columns` measures the stylesheet
	# rather than the layout. Distinct left offsets are the column count a reader meets.
	lands = """node => new Set(
		[...node.children].map(kid => Math.round(kid.getBoundingClientRect().left))
	).size"""

	# **Two pages, because an open item carries no capture box** — `Adding` is rendered by the
	# list and the board and not by `Detail`. The viewport is set identically on both, which is
	# the whole of what has to be held equal for the comparison to mean anything.
	listing = opened("/projects/subroutine")
	listing.set_viewport_size({"width": 2200, "height": 900})
	listing.click(".adding .more")
	listing.wait_for_selector(".adding .details", timeout=10_000)
	adding = listing.eval_on_selector(".adding .details", lands)
	listing.close()

	item = opened("/projects/subroutine/ui/42")
	item.set_viewport_size({"width": 2200, "height": 900})
	item.click(".detail button.edit")
	item.wait_for_selector(".detail form.editing .details", timeout=10_000)
	editing = item.eval_on_selector(".detail form.editing .details", lands)
	item.close()

	assert adding == editing, (
		f"the add form lays its fields out in {adding} columns and the edit form in {editing}, "
		f"so the same field is in a different place depending on which one you opened. A form "
		f"whose fields move cannot be filled in without reading every label."
	)

	assert adding > 1, (
		f"both forms are {adding} column wide, so they agree for a reason that has nothing to "
		f"do with the fix and this would pass against any stylesheet at all."
	)


def test_a_form_keeps_its_measure_in_every_view (running: typing.Any) -> None:
	"""`#863`, found by Simon driving `#755`: the fields move when you open the box elsewhere.

	The frame is capped at a reading measure and ``.app.wide`` removes that cap so a board can
	use the screen (`#846`) — but the class is on the *frame*, so the capture form standing
	above the board was widened too. ``.adding .details`` is ``repeat(auto-fit, minmax(190px,
	1fr))``, so the number of columns is derived from that width, and a date and its time are
	siblings in one cell, so they wrapped differently as well. His objection is the right one:
	a form whose fields move cannot be filled in from memory.

	**The computed value rather than the rule**, because the rule was never the thing that was
	wrong — ``auto-fit`` did exactly what it says against two different widths. Asking the
	stylesheet whether ``.adding`` declares a cap would be guarding a spelling, which is a trap
	this repository has recorded three times.

	**And the controls above the list and the board share one row** — `SR#2698`. Order, whose
	work, priority and the top-level collapse took a row each, which Simon met as space wasted
	above the work. The cause was a margin under each control, which is correct CSS doing what it
	says, so it is measured here as the rows a reader sees, in the test that already opens each
	view wide.

	**And at 1280 pixels, with names as long as a real instance's, the masthead and the filters
	each keep one line** — `SR#3735`. A select is as wide as its longest option: an agent's name
	*and their agents* put *Top level only* on a line of its own on every list, since a list is a
	reading measure wide, and on a workspace's pages the masthead's tabs took a second row below
	1350 pixels. Both selects are capped now and the search box may come down to its own basis,
	which holds the masthead to one row down to about 1150. **And the heading holds one line with
	twelve saved views** (`SR#3737`): they are a drop-down beside the settings, where a row of
	them grew a line with every few views saved.
	"""

	opened, _written, _refusing, roster, *_ = running
	measured = {}
	rows = {}
	narrow = {}

	# **This instance's longest names, a development build in the wordmark** — `SR#3735` — **and
	# twelve saved views** (`SR#3737`).
	# Served to each page rather than written into the fixture, so the tests that read the
	# fixture's roster and projects are not moved by names chosen for their width.
	roster[0] = {**IDENTITY, "instance_version": "0.9.11.dev5+g5f5410bc8"}
	crowded = {
		"v1/workspaces/projects/members": {**MEMBERS, "items": [*MEMBERS["items"], {
			"user": {
				"id": "u9", "username": "subroutine-service", "is_service_account": True,
				"answers_to": "si",
			},
			"role": "contributor",
		}]},
		"v1/projects": {**PROJECTS, "items": [*PROJECTS["items"], {
			"key": "sampler-link", "title": "Sampler link — timing and resolution", "depth": 1,
		}]},
		"v1/views": {**SAVED_VIEWS, "items": [*SAVED_VIEWS["items"], *(
			{
				"key": title.lower().replace(" ", "-"), "title": title, "q": f"tag:{at}",
				"arrangement": "list", "order": None, "group_by": None, "owner": "si",
				"shared": False,
			}
			for at, title in enumerate((
				"Release blockers", "Waiting on me", "Team queue", "Not yet judged", "Due this week",
				"What the agents are holding", "Decisions in force", "Untouched for a month",
				"Handouts board", "Triage",
			))
		)]},
	}

	def crowd (page: typing.Any) -> None:
		"""Answer this page's roster and projects with the long names, and draw it again."""

		def answering (path: str, body: typing.Any) -> None:
			"""Serve ``body`` for this page's requests whose path ends in ``path``.

			**A handler of one argument**: Playwright hands a second one the request, so a default
			argument binding the body would be given the request instead.
			"""

			page.route(
				lambda url: url.split("?")[0].endswith(path) and "workspace_id=personal" not in url,
				lambda route: route.fulfill(
					status=200, body=json.dumps(body), content_type="application/json",
				),
			)

		for path, body in crowded.items():
			answering(path, body)

		page.reload()
		page.wait_for_selector(".app", timeout=10_000)

	# **`/projects` opens the agenda**, which this loop called the list until `SR#2698` needed
	# the list itself. All three share the form, so all three are compared now.
	for view, address in (
		("agenda", "/projects"), ("list", "/projects?view=list"), ("board", "/projects?view=board"),
	):
		page = opened(address)
		crowd(page)

		# Wide on purpose: at a narrow viewport both views collapse to one column and agree for
		# a reason that has nothing to do with the fix.
		page.set_viewport_size({"width": 2200, "height": 900})

		# **The controls above the work, where a view draws them**, which the agenda does not.
		# Waiting for the two drawn from answers: the order needs rows and whose work needs
		# members, and a count taken before either arrived would find two controls and call that
		# a row. Grouped by vertical overlap rather than by equal tops, because a checkbox and a
		# select centred on one line do not start at the same pixel.
		if view != "agenda":
			page.wait_for_selector(".ordered select", timeout=10_000)
			page.wait_for_selector(".whose select", timeout=10_000)
			rows[view] = page.eval_on_selector(
				".listing",
				"""node => {
					const boxes = [...node.querySelectorAll(".ordered, .whose, .judged, .narrowing")]
						.map(one => one.getBoundingClientRect())
						.filter(box => box.height > 0)
						.sort((one, other) => one.top - other.top);
					let lines = 0;
					let bottom = -Infinity;
					for (const box of boxes) {
						if (box.top >= bottom) {
							lines += 1;
							bottom = box.bottom;
						} else {
							bottom = Math.max(bottom, box.bottom);
						}
					}
					return { controls: boxes.length, lines };
				}""",
			)

		page.click(".adding .more")
		page.wait_for_selector(".adding .details", timeout=10_000)

		# **Where the fields land, not what the rule says.** `getComputedStyle` returns the
		# *specified* `grid-template-columns` here rather than resolved tracks, because a
		# `<fieldset>` lays its contents out in an anonymous box — so asking for the tracks
		# measures the stylesheet rather than the layout, which is the thing that was never in
		# doubt. The distinct left offsets of the children are the column count as a reader
		# meets it.
		measured[view] = page.eval_on_selector(
			".adding .details",
			"""node => {
				const lefts = [...node.children].map(
					kid => Math.round(kid.getBoundingClientRect().left)
				);
				return {
					width: Math.round(node.getBoundingClientRect().width),
					columns: new Set(lefts).size,
				};
			}""",
		)

		# **At 1280 pixels, with about 130 to spare as built**, so a machine's fonts do not decide
		# it — `SR#3735`. Lines are counted by vertical overlap, as above, over the masthead's pieces
		# and over the filters.
		page.set_viewport_size({"width": 1280, "height": 900})
		narrow[view] = page.evaluate(
			"""() => {
				const lines = (selector) => {
					const boxes = [...document.querySelectorAll(selector)]
						.map(one => one.getBoundingClientRect())
						.filter(box => box.height > 0)
						.sort((one, other) => one.top - other.top);
					let count = 0;
					let bottom = -Infinity;
					for (const box of boxes) {
						if (box.top >= bottom) {
							count += 1;
							bottom = box.bottom;
						} else {
							bottom = Math.max(bottom, box.bottom);
						}
					}
					return count;
				};
				const filters = [".ordered", ".whose", ".judged", ".narrowing"]
					.map(one => ".listing " + one).join(", ");
				return {
					masthead: lines(".where > *, .within > *, .you"),
					filters: lines(filters),
					views: document.querySelectorAll(".place .here .saved-views").length,
					heading: lines(
						".place .trail, .place .here > :not(.saved-views), .place .saved-views > *"
					),
				};
			}""",
		)

		page.close()

	assert measured["agenda"] == measured["list"] == measured["board"], (
		f"the same form is laid out differently depending on the view it was opened from: "
		f"{measured}. A field is then in a different place, which is what stops somebody "
		f"filling the form in without looking at it."
	)

	assert measured["list"]["columns"] > 1, (
		f"the form is one column wide at 2200px ({measured['list']}), so the comparison above "
		f"would agree whatever the frame did"
	)

	assert all(seen["controls"] == 4 for seen in rows.values()), (
		f"the four controls above the work were not all drawn, so counting the rows they take "
		f"says nothing: {rows}"
	)

	assert rows["board"]["lines"] == 1 and rows["list"]["lines"] < rows["list"]["controls"], (
		f"the controls above the work take a row each instead of sharing one: {rows}. A board "
		f"has room for all four on one line; the list's narrower frame may wrap them, but not "
		f"into a row apiece."
	)

	assert all(seen["masthead"] == 1 for seen in narrow.values()), (
		f"at 1280 pixels a long place name took the masthead's tabs onto a second row: {narrow}"
	)
	assert narrow["list"]["filters"] == 1 and narrow["board"]["filters"] == 1, (
		f"at 1280 pixels a long name put the filters on more than one line: {narrow}"
	)
	assert all(seen["views"] == 1 for seen in narrow.values()), (
		f"the saved views are not beside the place's settings on every arrangement: {narrow}"
	)
	assert all(seen["heading"] == 1 for seen in narrow.values()), (
		f"with twelve saved views the heading took more than one line: {narrow}"
	)


def test_a_pinned_theme_beats_the_machines (running: typing.Any) -> None:
	"""`#908`, requirement 8 of `#441`: dark and light **with a user choice**.

	`prefers-color-scheme` is the machine's answer, and it was the only answer — so somebody
	whose system is dark and who wants *this* page light could not say so. The case that proves
	it is exactly that one, and nothing short of a browser reaches it: `light-dark()` resolves
	against the cascaded `color-scheme`, which `tests/dom.js` has no engine to compute.

	**Three measurements rather than two**, because *the page changed* is not the claim. Pinning
	light against a dark system has to land on the same colour a light system gets, or the page
	has merely become a third thing.

	Also asserts the attribute is on `<html>` after a reload, which is the inline shell script
	having run: `app.js` writes it only when the control is used, so on a fresh load it is the
	only thing that could have.

	**The mark rides on this test rather than earning a new one** (`#1536`). It is painted by a
	`mask` filled with `currentColor`, so *what colour is the mark* is the same question this
	test already asks — `light-dark()` resolved against a cascaded `color-scheme` — and asking
	it twice would be two tests measuring one engine. This file's bound is counted in tests for
	exactly that reason.

	**And the font it is written in rides on it for the same reason** (`SR#2865`). The masthead
	is drawn here already, and a stylesheet naming a family proves nothing on its own: a `src`
	that reaches nothing falls back to the system sans in silence, which is what this page looked
	like before the branding. What is asked is whether the browser *has* the face it would draw
	the wordmark with, and whether the reading text stayed where it was.

	**And the status bar** (`SR#5543`), which follows the page's theme: the colour a phone would
	paint is the ``theme-color`` whose query matches, read at each state this test already loads.

	**Its two assertions are not removable.** The mark must equal the heading it sits beside,
	which is the whole of what `currentColor` buys and the thing a hardcoded fill would break in
	one theme while looking correct in the other. And the mask must resolve to something: a
	`::before` whose image 404s paints nothing, and an invisible element satisfies every colour
	comparison above it perfectly.
	"""

	opened, _written, _refusing, *_ = running

	def background (page: typing.Any) -> str:
		"""Return the colour the page has actually painted behind everything."""

		painted = page.eval_on_selector(
			"body", "node => getComputedStyle(node).backgroundColor"
		)
		return str(painted)

	def mark (page: typing.Any) -> tuple[str, str, str]:
		"""Return what the mark is painted in, what it is painted from, and the words beside it."""

		measured = page.eval_on_selector(
			".top h1",
			"""node => {
				const drawn = getComputedStyle(node, "::before");
				return [
					drawn.backgroundColor,
					drawn.maskImage || drawn.webkitMaskImage,
					getComputedStyle(node).color,
				];
			}""",
		)
		return (str(measured[0]), str(measured[1]), str(measured[2]))

	def status_bar (page: typing.Any) -> list[str]:
		"""Return what a phone paints its status bar: each ``theme-color`` whose query matches."""

		painted = page.evaluate(
			"""() => [...document.querySelectorAll('meta[name="theme-color"]')]
				.filter((one) => !one.media || matchMedia(one.media).matches)
				.map((one) => one.content)"""
		)
		return [str(one) for one in painted]

	page = opened("/projects")

	# **A reader who has chosen nothing gets dark whatever the machine says** (`SR#5450`, Simon
	# 2026-11-17), applied before the first paint by the shell. Then *Match system* is stored, so
	# the page follows the machine for the measurements below.
	page.evaluate("localStorage.removeItem('theme')")
	page.emulate_media(color_scheme="light")
	page.reload()
	page.wait_for_selector(".top h1", timeout=10_000)
	unchosen = background(page)
	unchosen_bar = status_bar(page)
	grounds = page.evaluate(
		"""() => Object.fromEntries([...document.querySelectorAll('meta[data-scheme]')]
			.map((one) => [one.dataset.scheme, one.content]))"""
	)

	assert page.evaluate("document.documentElement.dataset.theme") == "dark", (
		"a reader who chose nothing was not given the dark default before the first paint"
	)

	page.evaluate("localStorage.setItem('theme', 'system')")
	page.reload()

	# **Waited for, because the masthead is rendered and the body is not.** The colours below
	# read off `body`, which exists before `app.js` has drawn anything — so without this the
	# first read of the mark races the first paint rather than measuring it.
	page.wait_for_selector(".top h1", timeout=10_000)

	page.emulate_media(color_scheme="light")
	light = background(page)
	light_bar = status_bar(page)
	pale, drawn_from, heading = mark(page)

	page.emulate_media(color_scheme="dark")
	followed = background(page)
	dark_bar = status_bar(page)
	deep, _from, dark_heading = mark(page)

	assert drawn_from not in ("none", "None", ""), (
		f"the mark is painted from nothing, so its colour below means nothing: {drawn_from!r}"
	)

	assert (pale, deep) == (heading, dark_heading), (
		f"the mark does not take the heading's colour — it paints {pale} beside {heading} on a "
		f"light system and {deep} beside {dark_heading} on a dark one"
	)

	assert pale != deep, (
		f"the mark is the same colour in both themes ({pale}), so it cannot be following one"
	)

	page.evaluate("localStorage.setItem('theme', 'light')")
	page.reload()
	page.wait_for_selector(".foot", timeout=10_000)
	pinned = background(page)
	pinned_bar = status_bar(page)

	assert followed != light, (
		f"a dark system and a light one paint the same background ({light}), so this test "
		f"cannot see a theme at all"
	)

	assert pinned == light, (
		f"pinning light on a dark system paints {pinned}, where a light system paints {light}"
	)

	assert unchosen == followed, (
		f"a reader who chose nothing, on a light system, paints {unchosen} where dark paints "
		f"{followed}"
	)

	assert page.evaluate("document.documentElement.dataset.theme") == "light", (
		"the shell did not apply the stored theme, so a pinned choice flashes the wrong one "
		"on every load"
	)

	# **And the status bar follows the page's theme** (`SR#5543`, decided in `#5515`): the dark
	# default under a light device's bar was the defect, so the first load is the one that counts.
	assert grounds.keys() == {"light", "dark"} and grounds["light"] != grounds["dark"], grounds
	assert unchosen_bar == [grounds["dark"]], (
		f"a reader who chose nothing, on a light device, is shown {unchosen_bar} over a dark page"
	)
	assert (light_bar, dark_bar) == ([grounds["light"]], [grounds["dark"]]), (
		f"Match system painted {light_bar} on a light device and {dark_bar} on a dark one"
	)
	assert pinned_bar == [grounds["light"]], (
		f"pinning light on a dark device painted the status bar {pinned_bar}"
	)

	# **And the control that pins it is in the menu under the reader's name** - `SR#2599`,
	# which moved it there from the footer. Driven rather than read, because a popover is shown
	# by the browser: its markup holds the control whether or not a reader can reach it, so only
	# opening it says anything.
	opening = page.locator(".you .reveal")
	shown = "() => document.querySelector('.you-menu').matches(':popover-open')"

	assert not page.evaluate(shown), "the menu is open before anybody asked for it"

	opening.click()
	# **Waited for on the button, not only on the menu** - the browser opens a popover at once
	# and tells the page in a `toggle` event queued after it, so the menu is open a moment
	# before anything the page draws can say so. Reading `aria-expanded` straight after the
	# menu opened measured that moment, not the page.
	_until(page, lambda: opening.get_attribute("aria-expanded") == "true")

	assert page.evaluate(shown), "pressing the reader's name did not open the menu"
	assert opening.get_attribute("aria-expanded") == "true", (
		"the menu is open and its button says it is not, so its caret and a screen reader "
		"both report the wrong state"
	)

	for word in ("Settings", "People", "Sign out"):
		assert page.locator(".you-menu").get_by_text(word, exact=True).is_visible(), (
			f"{word!r} is not in the open menu"
		)

	page.select_option(".you-menu .theme select", "dark")

	assert page.evaluate("document.documentElement.dataset.theme") == "dark", (
		"choosing a theme in the menu did not apply it"
	)
	assert status_bar(page) == [grounds["dark"]], "choosing dark left the status bar behind"

	# Put back, because `running` is module-scoped and every later test reads this storage.
	page.select_option(".you-menu .theme select", "light")
	page.keyboard.press("Escape")
	_until(page, lambda: opening.get_attribute("aria-expanded") == "false")

	assert not page.evaluate(shown), "Escape did not close the menu"
	assert opening.get_attribute("aria-expanded") == "false", (
		"the menu closed and its button still says it is open"
	)

	# **The branding's faces, on the page that is already open** (`SR#2865`, `SR#2868`,
	# `SR#2871`).
	#
	# `document.fonts.check` is the half that matters for a family: one named in a stack is
	# reported by `getComputedStyle` whether or not the file behind it ever arrived, so the
	# computed value alone would pass against every face missing.
	#
	# **It is not the half that matters for a weight**, though, and `#2871` turns on one:
	# `check` resolves through font matching, so it answers true for 500 while only the 400
	# file exists. The weights actually loaded for the family are read off `document.fonts`.
	lettering = page.evaluate(
		"""() => ({
			wordmark: getComputedStyle(document.querySelector(".top h1")).fontFamily,
			heading: getComputedStyle(document.querySelector("h2")).fontFamily,
			body: getComputedStyle(document.body).fontFamily,
			bodyWeight: getComputedStyle(document.body).fontWeight,
			code: getComputedStyle(document.querySelector(".ref")).fontFamily,
			title: getComputedStyle(document.querySelector(".row .title")).fontFamily,
			titleWeight: getComputedStyle(document.querySelector(".row .title")).fontWeight,
			lexend: document.fonts.check("600 20px Lexend"),
			inter: document.fonts.check("500 15px Inter"),
			mono: document.fonts.check('400 14px "JetBrains Mono"'),
			weights: [...document.fonts].reduce((held, face) => {
				(held[face.family] = held[face.family] || []).push(face.weight);
				return held;
			}, {}),
		})"""
	)

	assert lettering["wordmark"].startswith("Lexend"), lettering
	assert lettering["heading"].startswith("Lexend"), lettering
	assert lettering["body"].startswith("Inter"), lettering
	assert lettering["code"].startswith('"JetBrains Mono"'), lettering

	# **A title is a heading wherever it is drawn** (`SR#2871`). This one is in a list row,
	# and the same span is what an agenda, a board and the journal draw.
	assert lettering["title"].startswith("Lexend"), lettering

	# Each face is asked for separately, because they are separate files and a stack hides
	# which one is missing.
	for face in ("lexend", "inter", "mono"):
		assert lettering[face], (
			f"{face} never arrived, so the page fell back to a system face: {lettering}"
		)

	# **Each weight, separately from its family, read off the element that asks for it**
	# (`SR#2871`, `SR#2873`, `SR#2879`). A row's title and the reading text each ask for a
	# weight, and either would be answered for in silence by a neighbouring file;
	# `document.fonts.check` resolves through font matching, so it cannot see that. Reading the
	# weight from the page rather than writing it here means a weight with no file behind it
	# fails whatever it is changed to - 450 without a variable face, say.
	asked = (("Lexend", lettering["titleWeight"]), ("Inter", lettering["bodyWeight"]))

	for family, weight in asked:
		assert weight in lettering["weights"].get(family, []), (
			f"{family} {weight} never arrived, so a neighbouring weight is drawn instead: "
			f"{lettering['weights']}"
		)

	# **And the weights they are actually set at** (`SR#2873`, `SR#2879`). The loop above says
	# a file arrived for what was asked; these say the page asked for what was decided. Either
	# alone passes while the other is wrong - a face nothing uses is never fetched, and a weight
	# nothing vendors is substituted without a word.
	assert lettering["bodyWeight"] == "300", (
		f"the reading text is set at {lettering['bodyWeight']} rather than 300: {lettering}"
	)
	assert lettering["titleWeight"] == "400", (
		f"a row's title is set at {lettering['titleWeight']} rather than 400: {lettering}"
	)

	assert "Lexend" not in lettering["body"], (
		f"the reading text is set in the headings' font too: {lettering}"
	)


def test_a_card_gives_its_whole_width_to_the_title (running: typing.Any) -> None:
	"""`#911`, reported by Simon from the board on a real screen.

	*Complete* cannot be nested in the row — a button inside a button is invalid — so it is a
	sibling, and a sibling laid out beside the row takes width down the card's entire height.
	Four titles of four wrapped to three lines each while the space alongside the button stood
	empty.

	**Two assertions, and the first is the defect.** The identity line must be as wide as the
	card: under the old layout it was narrower by the width of a button, which is what pushed
	the title into wrapping. The second says where the properties and the action went — under
	the title rather than beside it — because a title could also be given its width by deleting
	the control, and that is not this.

	Only a browser can answer either. `tests/dom.js` has no cascade and no layout, so it cannot
	tell an element laid out beside another from one laid out below it.
	"""

	opened, _written, _refusing, *_ = running
	page = opened("/projects?view=board")
	page.wait_for_selector(".board .rows li", timeout=10_000)

	measured = page.eval_on_selector(
		".board .rows li:has(.finish)",
		"""card => {
			const row = card.querySelector(".row");
			const meta = card.querySelector(".meta");
			return {
				card: Math.round(card.getBoundingClientRect().width),
				row: Math.round(row.getBoundingClientRect().width),
				rowBottom: Math.round(row.getBoundingClientRect().bottom),
				metaTop: meta ? Math.round(meta.getBoundingClientRect().top) : null,
			};
		}""",
	)

	assert measured["metaTop"] is not None, (
		"no card carries a Complete button, so this measured a card without the thing that "
		"used to take the width"
	)

	assert measured["row"] == measured["card"], (
		f"the identity line is {measured['row']}px inside a {measured['card']}px card, so "
		f"something beside it is taking width the title could have used: {measured}"
	)

	assert measured["metaTop"] >= measured["rowBottom"], (
		f"the properties and the action are level with the title rather than under it, so the "
		f"title's width is whatever they left: {measured}"
	)

	# **And on a phone** (`#2829`). Below 620px a row was a 3.5rem column and the rest, from
	# when a row's number sat in that column; once the stamp spanned the row, the title fell
	# into the 3.5rem track and wrapped a word to a line — met on the journal at 390px and
	# measured on the list. A grid item is as wide as its track, so the title's box is the
	# width it was given, whatever the words in it.
	narrow = opened("/projects?view=list")
	narrow.set_viewport_size({"width": 390, "height": 900})
	narrow.wait_for_selector("ul.rows li .row .title", timeout=10_000)

	widths = narrow.eval_on_selector(
		"ul.rows li .row",
		"""row => ({
			row: Math.round(row.getBoundingClientRect().width),
			title: Math.round(row.querySelector(".title").getBoundingClientRect().width),
		})""",
	)

	assert widths["title"] >= widths["row"] * 0.7, (
		f"a title is {widths['title']}px inside a {widths['row']}px row on a 390px screen, so it "
		f"wraps a word to a line: {widths}"
	)


def test_a_written_repeat_is_read_back_before_it_is_committed_to (running: typing.Any) -> None:
	"""`#94`, §6.7, and Simon's completion bar: *recurring events are not completed until a user
	can add and edit an item's recurrence via the Web UI*.

	**The preview is the only reason the endpoint exists**, and it is the one part of this
	feature that lives entirely in `App`'s wiring — a real `input` event, a fetch, and a
	`useState` that has to land in the render that reads it. `#640` is the item saying nothing
	covers that, and four faults have shipped from it, every one found by Simon rather than by
	the build. `tests/dom.js` calls components as plain functions, so it can render `Reading`
	with an answer handed to it and can never ask whether anything *fetches* one.

	**Both branches, because they fail differently and separately.** A phrase this can read has
	to come back **in different words from the ones typed** — that is what makes it a check
	rather than a mirror, and *every month on the 30th* against *every 30 days* is the pair
	whose difference does not show until February. A phrase it cannot read has to say so where
	somebody can still change it, which is the `catch` and a different path through `App`.

	**And a sub-task goes with its parent** (`SR#3769`), folded in because this opens the details.

	**And the preview is asked where the dates belong** (`SR#3925`), folded in because this opens
	the Repeats box: the page's workspace and no zone for a new item, and an open item's own
	workspace and zone for a repeat being changed on it. It read `workspace.timezone` off what is
	a short name, so no zone was ever sent, and the instance refused anybody who could reach two
	workspaces for not naming one. That lives in `App`'s wiring, which only a page reaches.
	What the Project control showed when it was drawn is recorded by the form, which only a
	browser draws, and a parent sent with the Inbox beside it is refused by the instance.
	"""

	opened, written, _refusing, _roster, _missing, _reads, _unreadable, repeating, previewed, *_ = (
		running
	)
	page = opened("/projects")

	page.click(".adding .more")
	page.wait_for_selector(".adding .details", timeout=10_000)
	page.click(".repeats summary")

	page.fill(".repeats input[name=recurrence]", "every other tuesday")
	page.wait_for_selector(".repeats .reading strong", timeout=10_000)

	read = page.inner_text(".repeats .reading")

	assert "Tuesday" in read, read
	assert "every other tuesday" not in read, (
		f"the preview echoed the phrase back rather than reading it: {read!r}. Echoing confirms "
		f"nothing — the words have to come from the stored rule."
	)
	assert (previewed[-1][0], json.loads(previewed[-1][1] or "{}")) == (
		"v1/recurrence/parse?workspace_id=projects", {"text": "every other tuesday"},
	), previewed

	page.fill(".repeats input[name=recurrence]", "every fortnight")
	page.wait_for_selector(".repeats .reading.bad", timeout=10_000)

	refused = page.inner_text(".repeats .reading.bad")

	assert "every day" in refused, (
		f"a phrase this cannot read must name the shapes that work: {refused!r}. A reader stuck "
		f"on wording needs an example rather than a complaint."
	)

	# **And a sub-task goes with its parent** (`SR#3769`): the Project control holds the Inbox here
	# whatever the reader meant, so beside a parent it goes only where they changed it.
	page.fill(".repeats input[name=recurrence]", "")
	page.fill(".adding input[name=parent]", "42")
	page.fill(".adding input[name=text]", "Write the release notes")
	written.clear()
	page.press(".adding input[name=text]", "Enter")
	_until(page, lambda: any(one[:2] == ("POST", "v1/tasks") for one in written))

	bodies = [json.loads(one[2] or "{}") for one in written if one[:2] == ("POST", "v1/tasks")]

	assert bodies and bodies[0].get("parent_task_id") == "42", f"no sub-task was sent: {written}"
	assert "project" not in bodies[0], (
		f"the project the form offered went beside the parent, where the instance refuses one that "
		f"is not the parent's: {bodies[0]}"
	)

	page.close()

	# **On an open item, its own workspace and zone**: the row from the other workspace, in
	# `personal` while the switcher holds `projects`, served as the repeating card, which carries
	# `SPANNING`'s London. `restore` puts `repeating` back.
	repeating[0] = True
	page = opened("/")
	page.wait_for_selector(".listing.agenda", timeout=10_000)
	page.click(".listing.agenda a.row[href='/personal/subroutine/ui/2']")
	page.wait_for_selector(".detail button.edit", timeout=10_000)

	assert "/personal/" in page.url, page.url

	page.click(".detail button.edit")
	page.wait_for_selector(".detail form.editing .repeats summary", timeout=10_000)
	page.click(".detail form.editing .repeats summary")
	previewed.clear()
	page.fill(".detail form.editing .repeats input[name=recurrence]", "every other tuesday")
	page.wait_for_selector(".detail form.editing .repeats .reading strong", timeout=10_000)

	assert [(where, json.loads(body or "{}")) for where, body in previewed] == [(
		"v1/recurrence/parse?workspace_id=personal",
		{"text": "every other tuesday", "timezone": SPANNING["timezone"]},
	)], previewed

	page.close()


def _a_thread_of_two_pages (route: typing.Any) -> None:
	"""Answer an item's comments as a hundred and then five, by the cursor - `SR#4009`."""

	later = "cursor" in urllib.parse.parse_qs(urllib.parse.urlsplit(route.request.url).query)
	numbers = range(100, 105) if later else range(100)
	body = {
		"items": [
			{
				"id": f"c{number:04d}", "author_id": "u1", "body": f"Comment number {number}",
				"created_at": f"2026-09-{1 + number // 60:02d}T{(number // 60) % 24:02d}:{number % 60:02d}:00Z",
				"updated_at": None, "entity_type": "task", "entity_ref": CARD["ref"],
			}
			for number in numbers
		],
		"page": {
			"has_more": not later, "next_cursor": None if later else "second", "total": None,
			"limit": 100,
		},
	}

	route.fulfill(status=200, body=json.dumps(body), content_type="application/json")


def test_a_refused_write_leaves_what_was_typed_where_it_was (running: typing.Any) -> None:
	"""The capture box emptied itself while the request was still in flight.

	`form.reset()` ran synchronously after handing the values over, so a 403, a 409, a 429 or a
	dropped connection answered *"That was not added"* over a box that had already been cleared
	— everything typed, gone, with nothing to retry from and no way to get it back.
	`Conflict`'s own comment in `app.js` calls exactly that the worst possible answer, about
	the neighbouring case.

	**Only a browser can ask this.** It is a real ``submit`` event, a promise that has not
	settled, and the value of a DOM node afterwards — three things `tests/dom.js` has none of:
	it calls components as plain functions, so there is no event to dispatch and no element to
	read back. The failing path is also the one nothing else covers, because every other
	harness here answers a write with a card.

	Both branches, because they are one line apart and fail in opposite directions: a refusal
	must keep the text, and success must still clear it — a form that never cleared would put
	the last capture into the next one.

	**And a refused comment is told what to write instead** (`SR#2434`), in the box where the
	typing costs most. The instance's real refusal, with the hint ``comments`` sends: a comment
	too long is evidence that belongs in a finding document, and the page drops every other hint
	because most of them name a terminal command.

	**And every comment on an item is read** (`SR#4009`, M-15 of the cold review of 2026-09-30),
	folded in beside the refused comment because both are what the item page does with a thread:
	the page asked for a hundred and drew them, and the newest were the ones missing.

	**And the note a landed write leaves is a way to what it made** (`SR#3566`, Simon: *"#27
	Test item." should be a link so I can go straight to my new item*). Asked of the write this
	test already lands rather than in a second test opening the same page: the words whole,
	because the link is laid over part of them, then its address, then a click that reads the
	item in place, which only a browser can make.
	"""

	opened, written, refusing, roster, *rest = running
	reads, refused_with = rest[1], rest[-2]
	page = opened("/projects")

	refusing[0] = 403
	page.fill(".adding input[name=text]", "Something worth not losing")
	page.press(".adding input[name=text]", "Enter")
	page.wait_for_selector(".note.bad", timeout=10_000)

	assert written, "the page did not even try to write"
	assert page.input_value(".adding input[name=text]") == "Something worth not losing", (
		"the box was emptied while the write was in flight, so a refusal took the typing with it"
	)

	refusing[0] = None
	page.press(".adding input[name=text]", "Enter")
	page.wait_for_selector(".note.good", timeout=10_000)
	# **The box clears after the note, not with it** (`SR#2909`). `add` says *Added* and then
	# reloads the listing before telling the form the write landed, so reading the box the
	# moment the note appeared raced the reload - and a CI runner lost, on `8020137`. Wait for
	# the thing asserted on, as this file's rule says, and then assert it.
	_until(page, lambda: page.input_value(".adding input[name=text]") == "")

	assert page.input_value(".adding input[name=text]") == "", (
		"a write that landed has to clear the box, or the next capture starts with this one"
	)

	# The harness answers every write with `CARD`, so that is what the page was told it made.
	made = f"#{CARD['ref']} {CARD['title']}"
	address = f"/projects/{CARD['project_path']}/{CARD['ref']}"
	link = page.locator(".note.good a")

	assert page.inner_text(".note.good .said") == f"Added {made}.", (
		"the link took words out of the note, or put some in"
	)
	assert link.count() == 1, "the note names what was made and is not a way to it"
	assert link.inner_text() == made, f"the link says {link.inner_text()!r}, not {made!r}"
	assert link.get_attribute("href") == address, (
		f"the link points at {link.get_attribute('href')!r} rather than {address}, so a middle "
		f"click or a copied link goes somewhere else"
	)

	reads.clear()
	link.click()
	page.wait_for_url(f"**{address}*", timeout=10_000)
	page.wait_for_selector(".detail", timeout=10_000)

	assert any(path.startswith(f"v1/tasks/{CARD['ref']}") for path in reads), (
		f"the address moved and the item was never read, so the page did not open it: {reads}"
	)

	page.close()

	item = opened("/projects/subroutine/ui/42")

	refusing[0] = 413
	refused_with[0] = {
		"type": "about:blank", "title": "Payload Too Large", "status": 413,
		"code": "payload_too_large",
		"detail": "That comment is 14000 characters, and the limit is 10000.",
		"hint": subroutine.domain.comments.TOO_LONG_HINT,
	}

	item.fill(".detail form.saying textarea", "Forty lines of a log.")
	item.click(".detail form.saying button[type='submit']")
	item.wait_for_selector(".note.bad", timeout=10_000)

	said = item.inner_text(".note.bad")

	assert "document of type finding" in said, f"the refusal did not say what to write: {said}"
	assert item.input_value(".detail form.saying textarea") == "Forty lines of a log."

	item.close()

	refusing[0] = None
	thread = opened("/projects")
	thread.route(f"**/v1/tasks/{CARD['ref']}/comments*", _a_thread_of_two_pages)
	thread.goto(f"{OURS}/projects/{CARD['project_path']}/{CARD['ref']}")
	thread.wait_for_selector(".detail", timeout=10_000)
	_until(
		thread,
		lambda: thread.eval_on_selector_all(".detail ul.comments li", "all => all.length") == 105,
	)

	assert thread.eval_on_selector_all(".detail ul.comments li", "all => all.length") == 105, (
		"the item page drew the first page of its comments and not the rest"
	)
	assert "Comment number 104" in thread.inner_text(".detail ul.comments")

	thread.close()

	# **And a choice on a settings page survives the page being drawn again** (`SR#2621`). Its two
	# controls passed `checked`, which Preact re-applies against the live element on every render,
	# and every poll renders the page - so a choice went back to the stored value and Save sent
	# that, under *Saved.* Opening the menu under the reader's name renders the page as a poll
	# does, without waiting one out. **And a save sends back what it did not draw** (`SR#2627`).
	refusing[0] = None
	roster[0] = _administering(IDENTITY, "projects")
	settings = opened("/settings/workspace/projects")
	settings.wait_for_selector(".setting-choice input[value='violet']", timeout=10_000)

	# **The masthead names the place the page configures** (`SR#2603`), where it said *All
	# workspaces* over a page about one workspace.
	assert _where_it_says(settings) == "Subroutine", _where_it_says(settings)
	settings.check(".setting-choice input[value='violet']")
	settings.check(".setting-choice input[value='triage']")

	opening = settings.locator(".you .reveal")
	opening.click()
	_until(settings, lambda: opening.get_attribute("aria-expanded") == "true")
	settings.keyboard.press("Escape")
	_until(settings, lambda: opening.get_attribute("aria-expanded") == "false")

	assert settings.is_checked(".setting-choice input[value='violet']"), (
		"drawing the page again put the colour back to the one stored, under the reader's hand"
	)
	assert settings.is_checked(".setting-choice input[value='triage']"), (
		"drawing the page again cleared a status the reader had just ticked"
	)

	written.clear()
	settings.click(".setting-row:has(input[value='violet']) button[type='submit']")
	_until(settings, lambda: "appearance.colour" in _settings_sent(written))
	settings.click(".setting-row:has(input[value='triage']) button[type='submit']")
	_until(settings, lambda: "statuses.hidden" in _settings_sent(written))

	sent = _settings_sent(written)

	assert sent["appearance.colour"] == "violet", f"Save sent another colour: {sent}"
	assert sorted(sent["statuses.hidden"]) == ["archived", "on_hold", "ready", "triage"], (
		f"the save was not what was stored plus what was ticked, so it changed what it never drew: "
		f"{sent}"
	)

	# **And what most people will never need comes last, behind a rule a reader can see**
	# (`SR#2722`, Simon: *perhaps even with a visual separator to distinguish*). Only a browser can
	# say the rule is drawn: the stylesheet decides that, and the text harness keeps no styles.
	rule = settings.locator("hr.setting-apart")
	drawn = rule.evaluate(
		"line => getComputedStyle(line).borderTopStyle + ' ' + getComputedStyle(line).borderTopWidth"
	)

	assert rule.count() == 1 and rule.is_visible(), "the section apart has no rule a reader can see"
	assert drawn.startswith("double"), f"the rule is drawn as {drawn}, not set apart from the rest"
	assert "Sending events to music software" in settings.locator(".setting-page > *").last.inner_text()

	settings.close()

	# **And the projects it offers are that workspace's own** (`SR#2603`). The dropdown's usual list
	# is filled for the first workspace, which on another workspace's page is the wrong one - so a
	# page for the second workspace is what tells the two lists apart.
	roster[0] = _administering(IDENTITY, "personal")
	elsewhere = opened("/settings/workspace/personal")
	_until(elsewhere, lambda: "Errands" in _offered_places(elsewhere))

	assert _where_it_says(elsewhere) == "Personal", _where_it_says(elsewhere)
	assert "Errands" in _offered_places(elsewhere), (
		f"the page's own workspace offered none of its projects: {_offered_places(elsewhere)}"
	)
	assert "Websites" not in _offered_places(elsewhere), _offered_places(elsewhere)

	elsewhere.close()

	# **And a value taken back is drawn as what is in force after it** (`SR#2636`). A box is ticked
	# by its default when first drawn, and one the reader has ticked keeps its tick through any
	# redraw after that - so each control is keyed on the value in force, and that key is what
	# draws it afresh when *Stop setting it here* changes the value. Without it, a status ticked
	# just before taking the value back stayed ticked over an answer holding nothing, and a later
	# Save would have hidden it here. **A box the reader has touched**, because an untouched one
	# follows its default on a redraw with or without the key, which is why the first version of
	# this passed with the key removed.
	written.clear()
	roster[0] = _administering(IDENTITY, "projects", "project:write")
	project = opened("/settings/project/projects/acme")
	ready = ".setting-choice input[value='ready']"
	triage = ".setting-choice input[value='triage']"
	project.wait_for_selector(ready, timeout=10_000)
	_until(project, lambda: _where_it_says(project) == "Acme")

	assert project.is_checked(ready), "the status hidden on the project was not drawn ticked"

	project.check(triage)
	project.click(".setting-row:has(input[value='ready']) button:has-text('Stop setting it here')")
	_until(project, lambda: not project.is_checked(ready) and not project.is_checked(triage))

	taken = [
		json.loads(body or "{}").get("settings", {})
		for method, wanted, body, _address in written
		if method == "PATCH" and wanted == "v1/projects/acme"
	]

	assert taken == [{"statuses.hidden": None}], f"the take-back sent {taken}"
	assert not project.is_checked(triage), (
		"a status ticked before the value was taken back is still drawn ticked over nothing in "
		"force, so a later Save would hide it on the project"
	)
	assert not project.is_checked(ready), "the status taken back is still drawn ticked"

	project.close()


def test_a_label_on_a_row_is_a_link_that_narrows_the_page (running: typing.Any) -> None:
	"""`#959`, decision `#957` §4, and the claim is about what is on screen.

	**Only a browser can answer it.** `tests/dom.js` drops every attribute but `href` and has
	no navigation, so it can say a mark carries an address and not that pressing it goes there
	— and *"clicking it filters the view to that project path"* is the whole requirement.

	Driven from a page that names a workspace and no project, which is where the label carries
	the most: the whole path, and clicking it leaves the page showing that project alone.

	**And a tag, pressed on a board** (`#2832`): its link names a narrowing beside its place, and
	a plain click read the whole link as a path, which only a click - never a loaded address -
	could show.
	"""

	opened, _written, _refusing, _roster, _missing, reads, *_ = running
	page = opened("/projects?view=list")
	page.wait_for_selector(".rows li .mark", timeout=10_000)

	label = page.locator(".rows li a.mark").first

	assert label.count() > 0, "no project label is a link, so there is nothing to press"

	address = label.get_attribute("href")
	said = (label.inner_text() or "").strip()

	assert address is not None and address.startswith("/projects/"), (
		f"a project label points at {address!r}, which is not a place in this workspace"
	)
	assert said and said.lower() == said, (
		f"the label is {said!r} — slug form, lower case, is what a reader can type back"
	)

	label.click()
	page.wait_for_url(f"**{address}*", timeout=10_000)
	page.wait_for_selector(".rows li", timeout=10_000)

	# **The page moved and stayed the app**, which is what separates a link that narrows from
	# one that reloads into a 404 — since `#648` an unclaimed address is served this page, so
	# an address that named nothing would still render something.
	# The path alone, because `go` carries the arrangement in the query — `?view=list` is the
	# view the reader was already on travelling with them, which is decision `#649`'s rule that
	# the path says which rows there are and the query says how they look.
	assert urllib.parse.urlparse(page.url).path == address, (
		f"pressing the label left the reader at {page.url}"
	)

	# **Waited for rather than read once.** The rows were already on the page before the click,
	# so a selector that was satisfied a moment ago is satisfied again immediately and the
	# assertion lands before the re-render — a test that passes for the wrong reason, and on a
	# page that polls, one that would sometimes pass for the right one.
	page.wait_for_selector(".rows li a.mark", state="detached", timeout=10_000)

	after = page.eval_on_selector_all(
		".rows li .mark", "marks => marks.map((mark) => mark.textContent.trim())"
	)

	assert address.removeprefix("/projects/") not in after, (
		f"the page is that project and its rows still name it: {after}"
	)

	# **A tag's link names a narrowing as well as a place** (`SR#2832`, found on a journal). It is
	# `/projects?tag=ops`, and a plain click read all of it as a path: the page asked for a
	# workspace called `projects?tag=ops`, under an address with a second `?` in it. Pressed on a
	# board, so the reader's arrangement is seen to follow them.
	tagged = {"items": [dict(row, tags=["ops"]) for row in (CARD, *CROWD)], "page": ROWS["page"]}
	page = opened("/projects?view=board", rows=tagged)
	page.wait_for_selector(".board .rows li a.mark", timeout=10_000)

	tag = page.locator(".board .rows li a.mark", has_text="#ops").first

	assert tag.get_attribute("href") == "/projects?tag=ops"

	before = len(reads)
	tag.click()
	page.wait_for_selector("text=Showing anything tagged", timeout=10_000)

	landed = urllib.parse.urlparse(page.url)
	asked = reads[before:]

	assert landed.path == "/projects", f"pressing a tag left the reader at {page.url}"
	assert urllib.parse.parse_qs(landed.query) == {
		"view": ["board"], "group_by": ["status_category"], "tag": ["ops"],
	}, f"pressing a tag on a board wrote {page.url}"
	assert any(
		read.startswith("v1/tasks?") and "tag=ops" in read and "workspace_id=projects&" in f"{read}&"
		for read in asked
	), f"pressing a tag did not ask for that tag's rows in this workspace: {asked}"
	assert not any("%3F" in read for read in asked), (
		f"pressing a tag asked about a place with a question mark in its name: {asked}"
	)


def test_an_item_opened_from_a_board_is_read_at_the_measure (running: typing.Any) -> None:
	"""`SR#963`, Simon 2026-08-17, from the served instance.

	**Only a browser can answer it**, for `SR#911`'s reason: the claim is geometry, and
	`tests/dom.js` has no cascade and no layout. The unit test beside this one says the frame
	is given the right class; this says the page is actually narrower than the screen, which is
	the thing that was wrong.

	**Driven by clicking through from a board**, not by opening the item's address. Refreshing
	that address is what *hid* the defect — it carries no `?view=`, so the view falls back to
	the list — so a test that navigated straight there would have passed against the fault.
	"""

	opened, _written, _refusing, *_ = running
	page = opened("/projects?view=board")
	page.wait_for_selector(".board .rows li", timeout=10_000)

	on_the_board = page.evaluate(
		"() => Math.round(document.querySelector('div.app').getBoundingClientRect().width)"
	)
	screen = page.evaluate("() => document.documentElement.clientWidth")

	assert on_the_board > screen * 0.9, (
		f"the board is {on_the_board}px of a {screen}px screen, so this is measuring a page "
		f"that never had the width — SR#846 is what the second assertion is against"
	)

	# **The row's own link, found by the address it carries.** `.first` of every anchor in a
	# card is not it: since `SR#959` the project label is an anchor too, and clicking that
	# narrows the page instead of opening anything — a test that pressed the wrong control
	# would measure a listing and call it an item.
	page.locator(f"{CARD_ROW} a[href$='/42']").first.click()
	# **`div.detail`, not `.detail`.** The failure page carries a `<span class="detail">` — the
	# problem document's own `detail` member — so a bare class selector was satisfied by the
	# page that says the item could not be read, which is the opposite of what is being waited
	# for. It matched, and the measurement after it then found no frame at all.
	page.wait_for_selector("div.detail", timeout=10_000)

	reading = page.evaluate(
		"() => Math.round(document.querySelector('div.app').getBoundingClientRect().width)"
	)

	assert reading < on_the_board, (
		f"the item is {reading}px, the same width the board had — it inherited the board's "
		f"frame because the view is still 'board' and opening an item does not clear it"
	)


def test_the_masthead_takes_the_page_home_and_not_only_the_address (
	running: typing.Any,
) -> None:
	"""`SR#962`, Simon 2026-08-17, from the served instance.

	He clicked **Subroutine** on a narrowed board and the address said `/` while the page went
	on showing the board, still narrowed. `go` writes the address bar and nothing else — no
	``popstate`` fires for a ``pushState`` we made ourselves — so a handler that stops there
	moves the address and leaves everything as it was.

	**Only a browser can see it.** ``tests/dom.js`` calls components as plain functions and
	cannot call ``App`` at all (`SR#640`), which is where every one of these callbacks lives;
	the fast suite can say the address is right and never that the page followed it.

	**It is the third of exactly this shape**, and the first two were caught here too: the
	project label in `SR#959`, and `widen`'s own missing half before it.
	"""

	opened, _written, _refusing, _roster, _missing, reads, *_ = running
	page = opened("/projects?view=board&include_completed=true")
	page.wait_for_selector(".board .rows li", timeout=10_000)

	# **The name under `.you` is drawn in a weight of its own and it arrives late** (`SR#3168`).
	# `chrome.js` renders nothing there until `/v1/me` has answered — *a menu under nobody's name
	# is a claim about nobody* — so Inter 600 is requested after the app has painted. Without this
	# the first measurement below reads a synthesised bold, the real face lands before the second,
	# and the test accuses the product of `#962` over two pixels of its own text.
	page.wait_for_selector(".you .reveal strong", timeout=10_000)
	_lettered(page, "Inter", "600")

	def masthead () -> dict[str, typing.Any]:
		"""Where the masthead and the menu under the reader's name are drawn."""

		return dict(page.evaluate(
			"""() => {
				const round = (box) => [box.left, box.top, box.right, box.bottom].map(Math.round);
				const [left, top, right] = round(
					document.querySelector('header.top').getBoundingClientRect(),
				);
				const menu = round(document.querySelector('.you .reveal').getBoundingClientRect());
				return { left, top, right, menu: menu.join(',') };
			}"""
		))

	on_board = masthead()

	page.locator("h1 a").click()

	# The agenda has neither, so both halves of the defect are one assertion.
	page.wait_for_url("http://app.test/", timeout=10_000)

	# **Waited for, not read once.** The board was on the page a moment ago, so a selector that
	# was satisfied then is satisfied again immediately and the assertion lands before the
	# re-render — which is how a test of this passes against the defect it was written for.
	page.wait_for_selector(".board", state="detached", timeout=10_000)

	# **And waited for the thing that replaces it** (`#998`). Waiting for the board to go
	# is right and is why the line above exists, but `count()` is a read rather than a
	# wait — so between the board detaching and the agenda's fetch resolving there is a
	# window, and under a loaded machine this landed inside it. It then failed saying the
	# page had not followed the address, which is `#962` exactly, about a page that was
	# one tick behind. A guard that accuses the product of the defect it was written for
	# is worse than one that is merely slow.
	page.wait_for_selector(".listing.agenda", timeout=10_000)

	# Kept, because a wait that times out and an assertion that fails say different
	# things and the second is the one that names what was wrong.
	assert page.locator(".listing.agenda").count() > 0, (
		"the address went home and the page did not follow it"
	)

	# **And the frame came with it** (`SR#967`). `SR#962` and `SR#963` shipped in one commit, each
	# with its own guard, and the case that failed was where they touch: `home` wrote an
	# address with no view and never told the state, so the agenda arrived at the board's
	# width. This test pressed the control and asserted the rows changed, which was true.
	#
	# **Two fixes landing together are a third thing to check**, and neither one's own test
	# can see it.
	frame = page.evaluate(
		"() => Math.round(document.querySelector('div.app').getBoundingClientRect().width)"
	)
	screen = page.evaluate("() => document.documentElement.clientWidth")

	assert frame < screen, (
		f"the agenda is {frame}px of a {screen}px screen — it kept the board's frame, because "
		f"going home wrote the address and left the view saying 'board'"
	)

	# **And the masthead did not come with it** - `SR#2599`, Simon's: the reader's own controls
	# are always in the same place, top right. A board and the agenda are the pair whose frames
	# differ most, and the masthead used to take whichever width its frame had, so the wordmark
	# moved 410px between them at 1920px wide and the menu's predecessor moved with it.
	on_agenda = masthead()

	assert on_agenda == on_board, (
		f"the masthead moved between the board and the agenda: {on_board} then {on_agenda}"
	)

	assert on_agenda["right"] - on_agenda["left"] > frame, (
		f"the masthead is {on_agenda['right'] - on_agenda['left']}px wide over a {frame}px "
		f"frame, so it is still inside the frame rather than spanning the screen"
	)

	assert int(on_agenda["menu"].split(",")[2]) == on_agenda["right"], (
		f"the menu under the reader's name is not at the right-hand end of the masthead: "
		f"{on_agenda}"
	)

	# **And home from an administrative area** - `SR#2606`, Simon's. `area` was read from the
	# address when the app started and when Back moved it, and nowhere else, so the wordmark on
	# a settings page wrote `/` and left the settings drawn under it, saying there was no settings
	# page at this address, until a reload. The area also read none of the work, so the page it
	# leaves for has to ask for the workspace the capture box files into.
	settings = opened("/settings/me")
	settings.wait_for_selector(".settings", timeout=10_000)
	reads.clear()
	settings.locator("h1 a").click()
	settings.wait_for_url("http://app.test/", timeout=10_000)
	settings.wait_for_selector(".listing.agenda", timeout=10_000)

	assert settings.locator(".settings").count() == 0, (
		"the wordmark went home and the settings area is still drawn under the agenda's address"
	)

	_until(settings, lambda: any(one.startswith("v1/meta") for one in reads))

	assert any(one.startswith("v1/meta") and "workspace_id=" in one for one in reads), (
		f"leaving a settings page read nothing the capture box files from: {reads}"
	)


def test_a_rows_address_does_not_touch_what_sits_beside_it (running: typing.Any) -> None:
	"""`SR#965`, Simon 2026-08-17, from the agenda at `/` — and the neighbour has changed.

	`projects/#94Recurring tasks` — the address ran into the title with nothing between them,
	because the column it sat in was a fixed 4.5rem and twelve monospace characters do not fit
	in nine. **A grid item does not wrap a track, it overflows it**, so there was no width at
	which this got better rather than worse.

	**The title is no longer that neighbour** (`#1148`). The ref moved into the card's strip and
	the title dropped to its own line, so the two cannot collide at any width — which is checked
	below rather than assumed, because *they are on different lines now* is the whole reason the
	original assertion stopped applying and is exactly the kind of claim that rots silently.

	**What inherited the hazard is the kind word**, which sits beside the ref in the strip and is
	the thing a long workspace prefix can now run into. Same defect, one element along, and this
	test follows it rather than being deleted with the geometry it was written for.

	**Measured rather than looked at**, which is `SR#911`'s rule: the claim is that two boxes do
	not touch, and `tests/dom.js` has no layout at all. Driven at `/`, because that is the one
	page whose rows carry a workspace — `spansWorkspaces` is what puts it there, and every
	listing inside a workspace has short refs that sit on the floor.
	"""

	opened, _written, _refusing, *_ = running
	page = opened("/")
	page.wait_for_selector(".listing.agenda .row", timeout=10_000)

	measured = page.eval_on_selector_all(
		".listing.agenda .row",
		"""rows => rows.map((row) => {
			const ref = row.querySelector(".ref");
			const title = row.querySelector(".title");
			if (!ref || !title) return null;

			/* **The text's own extent, not the element's box.** `.ref` is a grid item, so its
			   box is the track — 72px whatever it holds — and text that does not fit simply
			   overflows it. Measuring the boxes says the gap is 12px on exactly the row a
			   reader can see is broken, which is what the first version of this test did and
			   why it survived being falsified against the fixed track. A `Range` reports where
			   the glyphs actually end. */
			const extent = document.createRange();

			extent.selectNodeContents(ref);

			const kind = row.querySelector(".stamp-kind");
			const said = extent.getBoundingClientRect();

			return {
				said: ref.textContent.trim(),
				/* **The kind is what sits beside the address now**, so it is what the address
				   can run into. Null where a row draws none, which the assertion refuses. */
				beside: kind
					? Math.round(kind.getBoundingClientRect().left - said.right)
					: null,
				/* Below, not beside — the title has its own line, and a positive number here
				   is what makes the collision this test was written for impossible. */
				below: Math.round(title.getBoundingClientRect().top - said.bottom),
			};
		}).filter(Boolean)""",
	)

	assert measured, "no agenda row carries both an address and a title"
	assert any("/" in row["said"] for row in measured), (
		f"no row says which workspace it is from, so this is measuring the short case that "
		f"always fitted: {measured}"
	)

	for row in measured:
		assert row["below"] >= 0, (
			f"the title is back on the address's own line, where {row['said']!r} can overflow "
			f"into it — which is the defect this test was written for: {measured}"
		)

		assert row["beside"] is not None, (
			f"the row draws an address with no kind beside it, so this is measuring nothing "
			f"about the neighbour it is named for: {measured}"
		)

		assert row["beside"] > 0, (
			f"the address {row['said']!r} touches the kind beside it — the strip is a flex row "
			f"and a long workspace prefix is what closes the gap: {measured}"
		)


#: Three rows that would put a chip in three places — `SR#1424`.
#:
#: **The marks before it differ on purpose.** An assignee drawn as a chip sits in a flow after
#: however many marks precede it, so a fixture whose rows all carried the same marks would put
#: the chip at one x on every row — and the test below would pass against the very thing it was
#: written for. Two tags against three against none is the cheapest way to make the flow ragged.
#:
#: **One row with nobody on it**, because the track has to be there for the *titles* to line up
#: too: a row that dropped the column would put its title where the others put their title and
#: their holder.
HANDED_OUT: dict[str, typing.Any] = {
	"items": [
		dict(CARD, ref=200, title="Nobody has this one", tags=["ops", "urgent"]),
		dict(CARD, ref=201, title="A person has this one", assignee="si"),
		dict(
			CARD, ref=202, title="An agent has this one", tags=["ops", "urgent", "later"],
			assignee="claude-super", assignee_is_agent=True, assignee_answers_to="si",
		),
	],
	"page": {"has_more": False, "next_cursor": None, "total": None},
}


def test_who_has_the_work_starts_at_the_same_x_on_every_row (running: typing.Any) -> None:
	"""`SR#1424`, design `SR#1422`, and the claim is geometry rather than markup.

	**The browser held this fact and could not be scanned for it.** Simon, 2026-08-27: *"The
	information is already there perhaps, but in small text which cannot be scanned quickly."*
	A chip sits in a flow after however many marks precede it, so down fifty rows it begins at
	fifty different x-positions. `cli/personal._assignee_cell` is a column and never had the
	problem, which is why the terminal was not the surface that prompted this.

	**Measured, because *is it in a cell* is not the requirement.** A test asserting the markup
	passes on a cell each row sizes for itself: every `.row` is its own grid, so a `max-content`
	track resolves per row and would rebuild the ragged edge one layer down, in CSS, invisibly.
	Only the left edges answer the question that was asked.

	**And that it moved rather than being copied.** The same fact twice on one row is this
	codebase's signature defect, and the chip is still the right answer on the board and the
	agenda — so a change that added the column without taking the chip out would look correct
	on both surfaces and be wrong on one.
	"""

	opened, *_ = running
	page = opened("/projects?view=list", rows=HANDED_OUT)
	page.wait_for_selector(".listing .row .assignee", timeout=10_000)

	measured = page.eval_on_selector_all(
		".listing .rows li",
		"""rows => rows.map((row) => {
			const holder = row.querySelector(".assignee");
			const chips = [...row.querySelectorAll(".mark")];

			return {
				title: row.querySelector(".title").textContent.trim(),
				at: holder ? Math.round(holder.getBoundingClientRect().left) : null,
				said: holder ? holder.textContent.trim() : null,
				/* **Where a chip would have begun**, which is the far edge of the last mark
				   on the line — not `.meta`'s box, which is a flex container the width of the
				   whole row and is therefore identical on every one of them. Measuring that
				   made this check vacuous while every other assertion passed. */
				before: chips.length
					? Math.round(chips[chips.length - 1].getBoundingClientRect().right)
					: null,
				chips: chips.map((one) => one.textContent.trim()),
			};
		})""",
	)

	holding = [row for row in measured if row["at"] is not None]

	assert len(holding) == 2, f"the fixture did not draw two holders: {measured}"
	assert len({row["before"] for row in measured}) > 1, (
		f"every row would have put a chip at the same x, so this fixture cannot tell a column "
		f"from the flow it replaces: {measured}"
	)

	assert len({row["at"] for row in holding}) == 1, (
		f"who has the work begins at a different x on each row, which is the ragged edge this "
		f"replaces: {holding}"
	)

	agent = next(row for row in holding if "claude-super" in (row["said"] or ""))

	assert agent["said"] == "@claude-super (agent, @si)", (
		f"the column dropped what SR#1414 put in the name, so a reader is told an agent holds "
		f"this and not who answers for it: {agent}"
	)

	for row in measured:
		assert not any("claude-super" in chip for chip in row["chips"]), (
			f"who has this is drawn as a chip *and* as a column, which is the same fact twice "
			f"on one row: {row}"
		)


def test_the_column_for_who_has_it_follows_whether_anybody_has_anything (
	running: typing.Any,
) -> None:
	"""§12.2a's drop rule and the one column excepted from it — `SR#511`, `SR#957` §4, `SR#1424`.

	**Two opposite pages, because each alone passes against the other's mistake.**

	*Nobody has anything*: there must be no column. `SR#511` exists because delegation was
	invisible, and reserving width on every personal listing to report that nobody has been
	given anything is the opposite mistake — on the surface with the least width to spare, for
	a reader who has never handed anything to anybody. That is §1.4 falling out of a layout rule
	rather than being enforced by one.

	*One person has all of it*: the column must stay. §12.2a drops a column that says the same
	thing on every row, and here that collapses two **opposite** facts — *nobody has any of
	this* and *one person has all of it* are both a single distinct value, and the second reads
	as the first. `cli/personal._column` carries the argument as ``drop_if_uniform=False``, and
	decision `SR#957` §4 names this very column as the precedent for the browser half of it.

	**So this is the rule a later reader would "fix"**, by applying §12.2a to the one column the
	design excepts from it — and the failure is silent, because a page where everything has been
	handed over then looks exactly like a page where nothing has.

	**Only a browser can answer it.** The claim is that a *track exists*, which is a class and a
	resolved grid. `tests/test_web.py` is a text harness by decision — `flatten` carries `href`
	and a textarea's value and drops every other attribute — so a class is invisible there and
	both of these pages would read identically.
	"""

	opened, *_ = running
	envelope = {"has_more": False, "next_cursor": None, "total": None}

	plain = opened("/projects?view=list", rows={
		"items": [
			dict(CARD, ref=300, title="Buy milk"),
			dict(CARD, ref=301, title="Ring the dentist"),
		],
		"page": envelope,
	})
	plain.wait_for_selector(".listing .rows li", timeout=10_000)

	assert plain.eval_on_selector_all(".listing .rows li .title", "f => f.length") == 2, (
		"the plain page drew no rows, so an absent column would say nothing"
	)
	assert plain.eval_on_selector_all(".listing .row.with-assignee", "f => f.length") == 0, (
		"a listing where nobody has been given anything still reserves a column to say so"
	)

	everyones = opened("/projects?view=list", rows={
		"items": [
			dict(CARD, ref=300, title="Buy milk", assignee="si"),
			dict(CARD, ref=301, title="Ring the dentist", assignee="si"),
		],
		"page": envelope,
	})
	everyones.wait_for_selector(".listing .rows li", timeout=10_000)

	drawn = everyones.eval_on_selector_all(
		".listing .rows li .assignee", "found => found.map((one) => one.textContent.trim())"
	)

	assert drawn == ["@si", "@si"], (
		f"a page where one person has all of it dropped the column as though nobody had any of "
		f"it, which is the reading SR#511 was filed about: {drawn}"
	)


def test_the_agenda_names_a_workspace_even_where_they_all_agree (
	running: typing.Any,
) -> None:
	"""`SR#966`, Simon 2026-08-17. `/` names no workspace, so every row says which one it is in.

	**This asked `spansWorkspaces` and so dropped the label whenever the rows agreed** — the
	drop-if-uniform rule decision `SR#957` §4 rules out for this surface, and for the reason
	written into `projectLabel`: the page polls, so a label that shortens because a stranger
	filed something elsewhere is a clickable control changing under the cursor. It demonstrated
	itself within the hour, on rows that had not changed.

	**Driven on an agenda holding one workspace**, because the fixture spans two and the case
	that broke is the one nothing built. That is the same gap twice today: a harness that cannot
	reach a state looks exactly like one nobody needed it to.
	"""

	opened, _written, _refusing, *_ = running
	page = opened("/", agenda=ONE_WORKSPACE)
	page.wait_for_selector(".listing.agenda .mark", timeout=10_000)

	labels = page.eval_on_selector_all(
		".listing.agenda a.mark", "marks => marks.map((mark) => mark.textContent.trim())"
	)

	assert labels, "no row carries a project label at all"

	for said in labels:
		assert said.startswith("projects/"), (
			f"a row on the agenda says {said!r} and not which workspace it is in — every row "
			f"being in one is not the address having named it"
		)

	# **And the ref beside it** (`SR#968`). `SR#966` fixed the label and left this asking whether
	# the rows *happened* to span workspaces — the same drop-if-uniform rule, one column along,
	# raised as a neighbouring question on that item and not joined to it.
	refs = page.eval_on_selector_all(
		".listing.agenda .ref", "cells => cells.map((cell) => cell.textContent.trim())"
	)

	assert refs, "no row carries a ref"

	for said in refs:
		assert said.startswith("projects/"), (
			f"a row is addressed {said!r} — with no workspace in the URL a bare number does "
			f"not say which workspace the item is in"
		)


def test_the_workspace_control_says_what_is_showing_and_goes_both_ways (
	running: typing.Any,
) -> None:
	"""`SR#969`, Simon 2026-08-17, from the agenda at `/`.

	It marked a workspace selected while the page showed **every** workspace — untrue, and a
	dead end with it: a `<select>` fires no `change` for the option already selected, so the one
	workspace the control claimed was the one it could not reach.

	**Only a browser can answer either half.** `tests/dom.js` drops every attribute but `href`,
	so it cannot read `selected`; and *choosing the value that is already chosen does nothing*
	is a fact about a real control, not about markup.

	**Driven as a round trip**, because a hint that cannot be chosen again would pass the first
	half and leave the control one-way — which is the same inert shape one step along.

	**Its values became addresses in `SR#975`** and the intent is unchanged: the control now
	offers projects as well as workspaces, so an entry has to say which it is, and `placesToGo`
	answers that by emitting the address `goTo` reads back. What is asserted here is the same
	claim in the spelling the control now uses.
	"""

	opened, _written, _refusing, *_ = running
	page = opened("/")
	page.wait_for_selector(".listing.agenda", timeout=10_000)

	control = page.locator("header .where select")

	assert control.input_value() == "", (
		"the agenda shows every workspace and the control names one of them"
	)

	control.select_option("/projects")
	page.wait_for_url("http://app.test/projects*", timeout=10_000)
	# **Still an agenda, and that is `SR#1215` rather than a regression.** Choosing a workspace
	# used to leave the agenda because `/` was the only address one had; a place has its own now,
	# and the arrangement the reader is in follows them into it (`SR#745`). What this test is
	# about — that one workspace is still somewhere you can go — is unchanged.
	page.wait_for_selector(".listing.agenda", timeout=10_000)

	assert control.input_value() == "/projects", "narrowing left the control saying otherwise"

	control.select_option("")
	page.wait_for_url("http://app.test/", timeout=10_000)
	page.wait_for_selector(".listing.agenda", timeout=10_000)

	assert control.input_value() == "", "there is no way back to everything from the control"

	# **And out of an administrative area** - `SR#2606`. The control is on a settings page too,
	# and choosing a place there wrote its address and left the settings drawn beneath it.
	page = opened("/settings/me")
	page.wait_for_selector(".settings", timeout=10_000)
	page.locator("header .where select").select_option("/projects")
	page.wait_for_url("http://app.test/projects*", timeout=10_000)
	page.wait_for_selector(".listing.agenda", timeout=10_000)

	assert page.locator(".settings").count() == 0, (
		"choosing a workspace on a settings page moved the address and left the settings drawn"
	)

	# **And back into it, drawn as a load draws it** - `SR#2628`. Stepping back kept the place of
	# the listing it had left, so the settings page was drawn under that listing's search and
	# views, and using one wrote a listing's address with the settings still on screen.
	page.go_back()
	page.wait_for_url("http://app.test/settings/me", timeout=10_000)
	page.wait_for_selector(".settings", timeout=10_000)

	assert page.locator("header .within").count() == 0, (
		"back on a settings page, the search and views of the listing it left are drawn over it"
	)

	stepped = page.locator("header .where select").input_value()
	page.close()
	loaded = opened("/settings/me")
	loaded.wait_for_selector(".settings", timeout=10_000)

	assert stepped == loaded.locator("header .where select").input_value(), (
		f"back on a settings page the dropdown says {stepped!r}, and a load of the same address "
		f"says otherwise"
	)

	loaded.close()


def test_one_workspace_is_still_something_you_can_choose_and_go_into (
	running: typing.Any,
) -> None:
	"""`SR#975`, Simon's, and it is two claims that need the same page.

	**One workspace used to render the name as inert text**, so the only thing saying where the
	reader was could not be used to reach it — and on the agenda, `/` is the only address there
	is. **And the control now offers projects**, which is the half that has actually broken
	elsewhere: `go` writes the address bar and nothing else (`SR#962`), so a handler that stops
	there moves the address and leaves the page exactly as it was. That has shipped three times
	and every one was found by a browser, because the callback lives in `App` (`SR#640`).

	**So the address *and* the rows are both asserted.** Either alone passes against the defect:
	the address moves whether or not the page followed, and the rows would be right if the app
	had simply been opened there.

	**A project the fixture nests**, because the address for one is rebuilt from the tree —
	`key` is unique only among its siblings since `SR#958` — and a root project's address is its
	key either way, so a one-level case cannot tell a reassembled path from a bare key.
	"""

	opened, _written, _refusing, roster, _missing, reads, *_ = running
	roster[0] = ALONE
	page = opened("/")
	page.wait_for_selector(".listing.agenda", timeout=10_000)

	control = page.locator("header .where select")

	assert control.count() == 1, "one workspace still has no control to choose it with"

	# **By name, in one register with the projects underneath** — `SR#980`. The fixture's
	# workspace is slugged `projects` and is called `Subroutine`, so a version reading the slug
	# renders a different word here.
	assert [one.strip() for one in control.locator("option").all_inner_texts()] == [
		"All workspaces", "Subroutine",
	]

	control.select_option("/projects")
	page.wait_for_url("http://app.test/projects*", timeout=10_000)
	# **Still an agenda since `SR#1215`**, for the reason written out on the test above: a
	# place has an agenda of its own now, and the arrangement follows the reader into it.
	page.wait_for_selector(".listing.agenda", timeout=10_000)

	# The projects arrive with the workspace, so the tree is only offered once inside one.
	#
	# **And they arrive on their own request** (`#998`). Waiting for the listing says the
	# workspace landed, not that its projects did — so reading the options here caught a
	# control holding two of six and failed as though the tree had been flattened, which
	# is a claim about the code rather than about the clock. Second instance of the shape
	# in this file: wait for the thing being asserted on, not only for what preceded it.
	#
	# **Said in CSS rather than in JavaScript** (`#1000`). `wait_for_function` takes its
	# predicate as a *string*, which Playwright evaluates in the page — and `#805` serves a
	# policy with no `unsafe-eval`, so Chromium refuses it and the guard blames the product
	# for a policy the product is right to have. `attached` because an `<option>` is never
	# *visible* to Playwright, so the default state times out on a control already correct.
	page.wait_for_selector(
		"header .where select option:nth-child(3)", state="attached", timeout=10_000
	)

	assert [one.strip() for one in control.locator("option").all_inner_texts()] == [
		"All workspaces", "Subroutine", "Acme", "Inbox", "Websites", "Handouts",
	], "the tree is in creation order, or the nesting was flattened"

	reads.clear()
	control.select_option("/projects/websites/handouts")
	page.wait_for_url("http://app.test/projects/websites/**", timeout=10_000)

	# **The page followed, not only the bar** — the whole of `SR#962`, and the request is the
	# only thing that says so. **Not the control's own value**, which was this test's first
	# version and could not fail: `select_option` sets the DOM value itself, so it reads back
	# whatever was chosen whether or not anything re-rendered. **Not the markup either**, since
	# this fixture answers every listing with the same rows.
	_until(page, lambda: any("project=websites%2Fhandouts" in one for one in reads))

	assert any("project=websites%2Fhandouts" in one for one in reads), (
		f"nothing was asked for that project, so the address moved and the page did not: {reads}"
	)

	# **The path, because the arrangement rides along by `SR#745`**: a view is written out even
	# when it is the default, so what you send somebody is what you were looking at.
	assert page.url.split("?")[0] == "http://app.test/projects/websites/handouts", (
		"the page moved and the address did not"
	)

	# **And a place's heading goes up the way the dropdown goes across** - `SR#2599`. A step in
	# the trail is `goTo`'s address, so the three-step move above applies to it and so does the
	# defect it guards: an address that moves under a page that does not. Asserted on the read,
	# for `SR#962`'s reason already written out above.
	above = page.locator(".place .trail a", has_text="Websites")
	above.wait_for(timeout=10_000)
	reads.clear()
	above.click()
	page.wait_for_url(re.compile(r"http://app\.test/projects/websites(\?.*)?$"), timeout=10_000)

	def asked_for_the_parent () -> bool:
		"""Whether the page asked for the project above rather than the one it left."""

		return any("project=websites" in one and "websites%2F" not in one for one in reads)

	_until(page, asked_for_the_parent)

	assert asked_for_the_parent(), (
		f"the trail moved the address to the project above and the page did not follow: {reads}"
	)

	# **Put back, which this did not do until `SR#1040`.** `running` is module-scoped, so a
	# one-workspace roster left here is what every later test reads — and the two tests that
	# need an item in the *other* workspace failed on a thirty-second timeout for a row that
	# could not be built, which says nothing about the roster. `test_prioritising_a_project…`
	# already restores its own holder and says why; this one is the same rule, missed.
	roster[0] = IDENTITY


def test_searching_for_a_ref_opens_that_item_and_a_dead_one_still_searches (
	running: typing.Any,
) -> None:
	"""`SR#976`, Simon's. Both halves, because either alone passes against the wrong build.

	A version that always jumps passes the first; one that never jumps passes the second. What
	separates them is one instance answering for `SR#42` and refusing `SR#4242`.

	**In a browser because the wiring is the risk.** Whether `#4242` parses as a ref is a pure
	function and is checked in `tests/test_web.py`; whether choosing it *moves the page* is
	`SR#962`'s shape, which has shipped three times and has never once been caught by anything
	else. `tests/dom.js` cannot dispatch an event, and says so.
	"""

	opened, _written, _refusing, _roster, missing, *_ = running
	missing[0] = {"4242"}
	page = opened("/projects?view=list")
	page.wait_for_selector(".listing", timeout=10_000)

	search = page.locator("header form.seeking input[name='q']")

	search.fill("#42")
	page.locator("header form.seeking button[type='submit']").click()

	# **The item, not a results page.** `.detail` is the opened item; the address is asserted
	# beside it because moving one without the other is the whole failure being guarded against.
	page.wait_for_selector(".detail", timeout=10_000)
	page.wait_for_url("http://app.test/projects/**42", timeout=10_000)

	assert "q=" not in page.url, "a ref that resolved still wrote a search into the address"

	# **And one that resolves nowhere is an ordinary search**, which is what keeps this a
	# shortcut rather than a second grammar the reader has to know.
	search.fill("#4242")
	page.locator("header form.seeking button[type='submit']").click()
	page.wait_for_url("**q=%234242", timeout=10_000)

	assert page.locator(".detail").count() == 0, (
		"a ref nobody minted opened something anyway"
	)


def test_prioritising_a_project_writes_it_and_reads_back_what_it_changed (
	running: typing.Any,
) -> None:
	"""`SR#986`, decision `SR#982`, and the claim is that **three things happen, not one**.

	The callback writes to the workspace, refetches the identity, and reloads the listing.
	Writing alone reorders nothing a reader can see; reloading alone moves the rows under labels
	still saying the old thing — the masthead's mark, the form's dropdown and the header
	sentence all read `me.workspaces[].prioritised_project`, so a write that skipped the refetch
	would change the order and leave three places disagreeing with it.

	**Only a browser can answer it.** The callback lives in `App`, which `tests/dom.js` cannot
	execute (`SR#640`), and that file will not dispatch an event by decision — so the button and
	everything behind it are reachable from nowhere else. This is `SR#962`'s recorded shape a
	fifth time: the rule right, the display right, and the wire between them checked by nothing.

	**Asserted on the requests rather than on the markup**, which is this fixture's own rule and
	`SR#962`'s lesson: a handler that stops halfway leaves the page looking exactly as it should.
	"""

	opened, written, _refusing, roster, _missing, reads, *_ = running
	# **A reader who may prioritise** (`SR#5142`): the toggle asks ``workspace:write`` now, which
	# the fixture's owner does not list.
	roster[0] = _administering(IDENTITY, "projects", "workspace:write")
	before = roster[0]
	page = opened("/projects/subroutine?view=list")

	# **Found by its label and not by where it sits** (`SR#3708`): it moved from the narrowed bar
	# to the heading, and a reader finds it by what it says.
	control = page.get_by_role("button", name="Prioritise", exact=True)
	control.wait_for(timeout=10_000)

	assert control.inner_text().strip() == "Prioritise", (
		"the fixture's workspace has no focus, so the control offers to give it one"
	)

	reads.clear()
	control.click()

	# **Waited on the control's own label, which is the claim rather than a proxy for it.**
	# *Stop prioritising* can only be drawn after the identity came back and every label
	# recomputed from it, so this is the refetch observed rather than assumed.
	#
	# **Not the heading, which never left** — `SR#998`'s trap, where a wait already satisfied
	# lets the assertion run a tick early and blame the product. And **not `_until`**, which
	# cannot work here: Playwright's synchronous API dispatches route handlers only while the
	# caller is inside one of its own calls, so a Python spin-loop waiting on what a handler
	# records waits for something that cannot happen until it stops waiting. Measured — the
	# three requests below all arrive, and none of them had while this waited five seconds.
	page.get_by_role("button", name="Stop prioritising", exact=True).wait_for(timeout=10_000)

	# **Selected rather than taken as the first**, because `running` is module-scoped: `written`
	# holds every write this whole file has made, and reading position 0 is reading somebody
	# else's test. Passed alone and failed in a full run, which is the one direction that
	# ordering-dependent state fails in.
	sent = [one for one in written if one[0] == "PATCH" and "workspaces" in one[1]]

	assert sent, f"pressing Prioritise wrote no workspace change: {written}"
	assert sent[-1][1].endswith("/workspaces/projects"), (
		f"the write went to {sent[-1][1]}, and the state belongs to the workspace"
	)
	assert "subroutine" in (sent[-1][2] or ""), (
		f"the body named no project: {sent[-1][2]!r}"
	)

	# **The identity is proved by the label above; this is the third step.** Reloading is what
	# makes the reordering visible, and it is the half that fails silently — a page whose labels
	# all agree, over rows in the order they were in before.
	assert any("/tasks" in one for one in reads), (
		f"nothing reloaded the listing, so the rows the change is *for* have not moved: {reads}"
	)

	# **And the other end of the same round trip** — `SR#2265`, folded in here rather than added
	# beside it, because this file is at its size ceiling and the claim is this test's own: the
	# control writes, refetches and reloads. What is new is *which* control, and the agenda's
	# had no wire at all — `Agenda` was passed `prioritised` and never a handler, so `/` and a
	# project's own agenda announced a raised project and offered nothing to undo it.
	#
	# **Only a browser can say it.** `App` is where `stoppableHere` is asked and where the
	# handler is built, and `tests/dom.js` cannot execute `App` (`SR#640`) — so the component
	# half is driven in `tests/test_web.py` and this is the wire between them, which on this
	# project's record is the half that ships broken.
	reads.clear()
	agenda = opened("/")

	agenda.wait_for_selector(".focus button.prioritise:text('Stop prioritising')", timeout=10_000)

	agenda.click(".focus button.prioritise")

	# Waited on the sentence *going*, which is the identity having come back and every label
	# recomputed — the same claim as the label above, read the other way round.
	agenda.wait_for_selector(".focus", state="detached", timeout=10_000)

	stopped = [one for one in written if one[0] == "PATCH" and "workspaces" in one[1]]

	assert stopped[-1][1].endswith("/workspaces/projects"), (
		f"stopping wrote to {stopped[-1][1]}, and the state belongs to the workspace"
	)
	assert "subroutine" not in (stopped[-1][2] or ""), (
		f"stopping named a project to raise rather than clearing it: {stopped[-1][2]!r}"
	)
	assert any("/tasks" in one for one in reads), (
		f"stopping reordered nothing a reader can see: {reads}"
	)

	# **Put back, unlike the rest of this file.** The fixture is module-scoped, so a prioritised
	# project left on the roster would mark a project in every masthead drawn after this — a
	# state no other test asked for and none would explain.
	roster[0] = before


def _comments (page: typing.Any) -> None:
	"""Write a comment on the open item."""

	page.fill(".detail form.saying textarea", "Noted from the wrong workspace.")
	page.click(".detail form.saying button[type='submit']")


def _renames (page: typing.Any) -> None:
	"""Open the edit form and save a new title."""

	page.click(".detail button.edit")
	page.fill(".detail form.editing input[name=title]", "Renamed by accident")
	page.click(".detail form.editing button[type='submit']")


#: Every control on an open item that writes, and the gesture that works it. **The list is the
#: population**: a control added to `Detail` and not driven here is one nothing has asked this
#: question of, which is how the reported defect reached seven controls at once.
#:
#: **Two are missing and are named rather than left as an unexplained absence.** *Assign* is
#: drawn only where the roster answers with members, and this fixture answers every collection
#: it does not know with an empty one. *Link* needs a ref that resolves, and the form tries each
#: linkable kind in turn — so driving it here would assert on how this stand-in answers a search
#: rather than on which workspace it was asked about. Both go through the same one value as the
#: five below, and that value is what the falsification pass moved.
#:
#: **The widest is `save`**, which carries the title, the description, both dates and the status
#: in one request: against the wrong item it overwrites all of them at once.
ITEM_WRITES: tuple[tuple[str, str, typing.Callable[[typing.Any], None]], ...] = (
	(
		"status",
		"PATCH",
		lambda page: page.select_option(".detail .doing label.assign select", "doing"),
	),
	("complete", "POST", lambda page: page.click(".detail .doing button.finish")),
	("comment", "POST", _comments),
	("save", "PATCH", _renames),
	("unlink", "DELETE", lambda page: page.click(".detail button.unlink >> nth=0")),
)


def test_a_write_from_an_open_item_names_the_workspace_that_item_is_in (
	running: typing.Any,
) -> None:
	"""`SR#1040`, Simon 2026-08-20, on the served instance. It cancelled the wrong task.

	Two workspaces held an item numbered 20. Changing the status of the one in `sandbox` moved
	the one in `projects`, and the page then followed it there — so the reader was left looking
	at a different item, in a different workspace, which they had just changed by accident.

	**`App` holds two answers to *which workspace* and the writes read the wrong one.**
	`open.slug` is the workspace the item was actually read from — its own comment at `show`
	says it "is the only copy that is always right" — and `workspace` is the switcher's, set on
	mount and by the switcher alone. Opening a row from the agenda moves the first and leaves
	the second, and every write was built from the second.

	**Driven from the agenda, because that is the only place the two can disagree.** Every other
	test in this file opens an item in the workspace the switcher holds, where the right answer
	and the wrong one are the same string — so a test asserting that the write named *a*
	workspace passes whichever variable produced it. A harness that cannot reach a state looks
	exactly like one nobody needed it to, for the fifth time here.

	**Asserted on the requests**, which is this fixture's own rule: the wrong write succeeds,
	so the page looks entirely correct afterwards — it is simply describing somebody else's
	item.
	"""

	opened, written, _refusing, roster, _missing, reads, *_ = running

	# **Asserted rather than set**, because a one-workspace roster left behind by an earlier
	# test makes this fail on a thirty-second timeout for a row that cannot be built — which
	# reads as a broken selector rather than as the fixture it is. Setting it here would hide
	# the leak instead; `running` is module-scoped and a test that changes a holder puts it back.
	assert len(roster[0]["workspaces"]) > 1, (
		"the roster holds one workspace, so no row can be in another one and this test cannot "
		"tell the item's workspace from the switcher's. An earlier test left it behind."
	)

	for name, method, drive in ITEM_WRITES:
		page = opened("/")
		page.wait_for_selector(".listing.agenda", timeout=10_000)

		# The row from the *other* workspace — `AGENDA`'s `today` is the only one in `w2`.
		page.click(".listing.agenda a.row[href='/personal/subroutine/ui/2']")
		page.wait_for_selector(".detail .doing", timeout=10_000)

		assert "/personal/" in page.url, (
			f"opening the row left the address at {page.url!r}, so this test is not about an "
			f"item outside the switcher's workspace and can prove nothing"
		)

		written.clear()
		reads.clear()
		drive(page)

		page.wait_for_selector(".note", timeout=10_000)

		sent = [one for one in written if one[0] == method]

		assert sent, f"{name} wrote nothing at all: {written}"

		# **The write first, because it is the harm.** What follows it is a consequence — the
		# re-read below lands on whatever the write moved — and a failure reported there sends
		# the next reader after the wrong half.
		for one in sent:
			assert "workspace_id=personal" in one[3], (
				f"{name} sent {one[0]} {one[3]!r} about an item in 'personal'. A ref is unique "
				f"per workspace, so this changes whatever item wears that number in the "
				f"workspace the switcher happens to hold, and the instance does as it is told."
			)

		# **And the read afterwards**, which is what put the reader in front of the wrong item.
		# `wrote` re-reads through `show`, whose slug defaults to the switcher's too — so this
		# is the same defect a second time rather than a consequence of the first, and fixing
		# only the write would leave the page still walking away from the item on screen.
		asked = [one for one in reads if one.startswith("v1/tasks/")]

		assert asked, f"{name} named no task at all: {reads}"

		for one in asked:
			assert "workspace_id=personal" in one, (
				f"after {name} the page asked for {one!r}, so it read an item back out of the "
				f"wrong workspace and rewrote the address to match"
			)

		page.close()


def _statuses_offered (page: typing.Any) -> list[str]:
	"""What the open item's status control is willing to move it to."""

	return [
		one.strip()
		for one in page.locator(".detail .doing label.assign select option").all_inner_texts()
	]


def test_an_open_item_is_furnished_from_the_workspace_it_is_in (
	running: typing.Any,
) -> None:
	"""`SR#1041`, the read half of `SR#1040` and the half that fails as a wrong *offer*.

	Everything workspace-shaped — the statuses, the projects work can be filed in, who it can be
	handed to, and what the reader may do — was fetched for the workspace the switcher held and
	handed to an item that may be in another one. So a status picker offered statuses this item
	cannot be moved to and omitted the ones it can, and controls were drawn that the instance
	would have refused when pressed.

	**`words`'s own comment already states the rule and applies it to the wrong axis**: *"a type
	dropdown offering another workspace's types is worse than one offering none: the second is
	visibly unfinished and the first is confidently wrong."* That was written about switching
	workspaces and never carried to an item opened from elsewhere.

	**Both halves, because they fail in opposite directions.** A build that fetched the item's
	vocabulary and kept the switcher's permissions passes the first; one that did the reverse
	passes the second.

	**Only a browser can ask it**: which options a `<select>` really holds and whether a control
	exists at all are facts about a rendered page, and every binding here lives in `App`, which
	`tests/dom.js` cannot execute (`SR#640`).
	"""

	opened, _written, _refusing, roster, _missing, reads, unreadable, *_ = running
	before = roster[0]

	page = opened("/")
	page.wait_for_selector(".listing.agenda", timeout=10_000)

	# The switcher's own workspace first, so the two vocabularies are shown to differ before
	# anything is claimed about which one an item got. Without this the test passes against a
	# fixture serving one vocabulary everywhere, which is what it did until now.
	page.click(".listing.agenda a.row[href='/projects/subroutine/ui/94']")
	page.wait_for_selector(".detail .doing", timeout=10_000)
	mine = _statuses_offered(page)

	# **The switcher's workspace has people in it and the item's has none**, which is what makes
	# a control drawn from the wrong roster visible at all. Asserted here rather than assumed,
	# for the reason the vocabulary is: a fixture where both are empty proves nothing.
	assert page.locator(".detail .doing label.assign").count() == 2, (
		"the switcher's workspace has members and no assignee control was drawn, so the "
		"comparison below cannot tell a right roster from a wrong one"
	)
	assert "Triage" in mine, f"the switcher's workspace does not offer Triage: {mine}"
	assert "Parked" not in mine, f"the two workspaces do not differ, so this proves nothing: {mine}"

	page.go_back()
	page.wait_for_selector(".listing.agenda", timeout=10_000)

	reads.clear()
	page.click(".listing.agenda a.row[href='/personal/subroutine/ui/2']")
	page.wait_for_selector(".detail .doing", timeout=10_000)
	# **Waited on the option itself, not on `.detail`, which never left.** `SR#998`'s trap: a
	# wait already satisfied lets the assertion run a tick early and blame the product for being
	# one render behind. `attached` because an `<option>` is never *visible* to Playwright.
	page.wait_for_selector(
		".detail .doing label.assign option:text('Parked')", state="attached", timeout=10_000
	)

	theirs = _statuses_offered(page)

	assert "Parked" in theirs, (
		f"the item's own workspace offers Parked and the control does not: {theirs}"
	)
	assert "Triage" not in theirs, (
		f"the control offers {theirs}, which is the *switcher's* vocabulary — this item cannot "
		f"be moved to Triage, and the instance would refuse it by name"
	)

	# **And who it can be handed to**, asked before the edit form replaces this block. Nobody is
	# in this item's workspace, so the control is absent; drawn from the switcher's roster it
	# would offer two people who are not there. Both labels here are `label.assign` — one is the
	# status, and a second one is the assignee.
	assert page.locator(".detail .doing label.assign").count() == 1, (
		"an assignee control was drawn for an item whose workspace has nobody in it, so it came "
		"from the switcher's roster"
	)

	# **Where it can be filed.** Asserted on what the form offers rather than on the request
	# that fetched it: the request proves the fetch and says nothing about which answer the
	# control was handed, which is the half that was wrong.
	page.click(".detail button.edit")
	page.wait_for_selector(".detail form.editing", timeout=10_000)

	filable = [
		one.strip()
		for one in page.locator(
			".detail form.editing select[name=project] option"
		).all_inner_texts()
	]

	assert any("Errands" in one for one in filable), (
		f"the form offers {filable}, and this item's own workspace has Errands in it"
	)
	assert not any("Websites" in one for one in filable), (
		f"the form offers {filable} — those are the *switcher's* projects, and filing this "
		f"item into one of them is a refusal by name"
	)

	# **The second half: what the reader may do *there*.** The roster is swapped rather than the
	# fixture changed, because five other tests need to write on this very item.
	roster[0] = json.loads(json.dumps(before))
	elsewhere = next(one for one in roster[0]["workspaces"] if one["slug"] == "personal")
	elsewhere["permissions"] = ["task:read"]

	page.close()
	page = opened("/")
	page.wait_for_selector(".listing.agenda", timeout=10_000)
	page.click(".listing.agenda a.row[href='/personal/subroutine/ui/2']")
	page.wait_for_selector(".detail", timeout=10_000)

	assert page.locator(".detail form.saying").count() == 0, (
		"the reader may not comment in this item's workspace and was offered the box anyway — "
		"a control that refuses when pressed is worse than one that is not there"
	)
	assert page.locator(".detail button.edit").count() == 0, "Edit was offered and cannot work"
	assert page.locator(".detail .doing button.finish").count() == 0, (
		"Complete was offered and cannot work"
	)

	page.close()

	# **Put back**, because `running` is module-scoped and a read-only workspace left on the
	# roster would take the controls off every later test that needs them.
	roster[0] = before

	# **And what the item refers to opens in its workspace** (`SR#2629`). The page was handed
	# `show` without the item's workspace, so a left click on an entry read the switcher's item of
	# that number, while the link it was drawn as named this item's.
	page = opened("/", cited_by=REFERRING)
	page.wait_for_selector(".listing.agenda", timeout=10_000)
	page.click(".listing.agenda a.row[href='/personal/subroutine/ui/2']")
	page.wait_for_selector("#section-referring li a", timeout=10_000)

	entry = page.locator("#section-referring li a").first
	address = entry.get_attribute("href") or ""
	wanted = f"v1/tasks/{address.rsplit('/', 1)[-1]}"

	assert address.startswith("/personal/"), f"the entry's own link names {address}"

	reads.clear()
	entry.click()
	_until(page, lambda: any(read.split("?")[0] == wanted for read in reads))

	followed = [read for read in reads if read.split("?")[0] == wanted]

	assert followed and all("workspace_id=personal" in read for read in followed), (
		f"a left click on {address} read {followed}, which is another workspace's item"
	)

	page.close()

	# **Nothing rather than the wrong thing, which is the half a fallback would hide.** The two
	# mutations that matter here are opposite: furnishing from the switcher fails the assertions
	# above, and *falling back* to the switcher while the item's own words are unavailable
	# survives every one of them — because by then the right words have arrived. Refusing them
	# outright is the state that separates the two, and it is a real one: a reader whose
	# credential does not reach that workspace.
	unreadable[0] = True

	try:
		page = opened("/")
		page.wait_for_selector(".listing.agenda", timeout=10_000)
		page.click(".listing.agenda a.row[href='/personal/subroutine/ui/2']")
		page.wait_for_selector(".detail .doing", timeout=10_000)
		page.wait_for_timeout(500)

		nothing = _statuses_offered(page)

		assert nothing == [], (
			f"this item's own workspace could not be read and the control offered {nothing} — "
			f"which is the *switcher's* vocabulary, and the one thing worse than an empty "
			f"picker is a confidently wrong one"
		)

		# The rest of the page is unharmed, so this is an empty control rather than a failure.
		assert page.locator(".detail .doing button.finish").count() == 1, (
			"the item stopped being completable, so this is a broken page rather than a "
			"control with nothing to offer"
		)

		page.close()

	finally:
		unreadable[0] = False


def test_the_rows_a_page_shows_come_from_the_workspace_its_address_names (
	running: typing.Any,
) -> None:
	"""`SR#1042`, the last of `SR#1040`'s family and the one no write is involved in.

	`SR#1040` made the *item* read from the workspace its address names and `SR#1041` made what
	it is furnished with follow; the **listing underneath** still came from the switcher's. So
	going into a project from an item opened elsewhere, or stepping forward onto one, left one
	workspace's backlog under an address naming another — and closing the item showed it.

	**Two ways in, because they are two mechanisms and one is not enough.** A project chip goes
	through `narrow`, which the masthead also reaches; Back and Forward go through the
	`popstate` handler. Fixing either alone leaves the other, and both end at `load`.

	**Asserted on the request**, which is this fixture's own rule: it answers every listing with
	the same rows, so the page looks identical either way and only what it asked for says which
	workspace the rows are from.

	**And from the question the page is asking now, not one it asked before** - `SR#3740`,
	Simon's report: *board* sometimes drew one column at full width until a reload. It was the
	agenda, from an answer that arrived after the reader had moved on: the page draws the agenda
	whenever it holds one, and an answer was written whenever it came. Held here until the page
	has moved, which is the order a slow server gives. Four ways in: the board, which is the
	report; the list, which drew the board's rows, because leaving an agenda still loading was
	not counted as leaving; Back, which asked that the same way; and a newer read overtaken by an
	older one, which drew the workspace's agenda under a project's address.

	**And a refusal, on a page that reads no agenda** (`SR#3902`): the fallback for a project that
	has gone acted on a refusal that arrived after the reader had gone to the journal, which keeps
	the arrangement it was reached from, so neither the ticket nor the arrangement noticed.

	**And the listing, which had no ticket** (`SR#4018`, a4 NEW-1 and L-6 (1) of the cold review of
	2026-09-30): one project's list, still loading when the reader moved to another's, drew its
	rows there when they landed, and a refusal landing late said the first project had gone and
	read the whole workspace under the second's address.

	**And not the answer still wanted** (`SR#4288`, M6 of the cold review of 2026-10-03): the
	listing's answer was also dropped unless its project was the one in the address, and an open
	item's address is its own project. An item opened from the workspace's list and finished
	there was read for again behind it, the answer was thrown away, and Back showed it still
	listed. Here rather than as a test of its own, because it is the same ticket's question and
	this file is held to its count.

	**And an item, which had no ticket** (`SR#4322`, of the cold review of 2026-10-03): one opened and
	slow to answer, landing after the reader had opened another, drew itself under its own address.

	**And leaving an item while it loads** (`SR#4432`, R2-L36 of the cold review of 2026-10-04): by
	the wordmark, the workspace switcher, Back or the project switcher, the item answered late and
	was drawn over the page the reader went to. **And choosing a project from an item** closes it.

	**And a read asked after the reader moved** (`SR#4402`, R2-M2 of the cold review of 2026-10-04):
	a write answered once the reader had gone to another project refreshed the project it was written
	in, took the newest ticket and drew its rows - or its agenda - there. No such read is made now.
	**And closing an item arrived at directly** went to ``/?view=list`` rather than back to the
	project's list, since ``close`` read ``everywhere`` from the page's first render.

	**And a write answered after the reader left its item** (`SR#4434`, R2-L38 of the cold review of
	2026-10-04): Complete or a save, answered once the reader had gone, drew the item again under its
	address. **And Back, Forward or a reload onto an item** drew the listing beneath it in the
	default arrangement, so *All items* went to the agenda rather than the list; and a save on the
	item's page left the listing as it was until the poll, so Back showed the old title.
	"""

	opened, _written, _refusing, roster, _missing, reads, _unreadable, *_ = running

	assert len(roster[0]["workspaces"]) > 1, "there is no second workspace to be wrong about"

	page = opened("/")
	page.wait_for_selector(".listing.agenda", timeout=10_000)
	page.click(".listing.agenda a.row[href='/personal/subroutine/ui/2']")
	page.wait_for_selector(".detail", timeout=10_000)

	# Into that item's project, by the control on the item itself.
	reads.clear()
	# **A linked item's project chip**, which is the only address on this page that goes into a
	# project — and both ends of a link are in the item's workspace, never the switcher's.
	chip = page.locator(".detail a.mark.address").first
	into = chip.get_attribute("href")

	assert into is not None and into.startswith("/personal/"), (
		f"a link on an item in 'personal' is addressed {into!r} — following it opens whatever "
		f"wears that number in the workspace the switcher holds"
	)

	chip.click()
	page.wait_for_url(f"**{into}*", timeout=10_000)
	_until(page, lambda: page.locator(".detail").count() == 0)

	assert page.locator(".detail").count() == 0, (
		f"the item is still drawn at {page.url}, the listing of the project chosen from it"
	)

	# **Either endpoint, because the arrangement rides along now** (`SR#1215`). The reader was
	# on an agenda, so narrowing into a project keeps them on one — and the claim being made
	# here is about *which workspace was asked*, not about which of the two reads answered it.
	# Pinning the endpoint would make this test fail whenever the default arrangement changed,
	# which is a fact about the page rather than about the defect it guards.
	rows = ("v1/tasks", "v1/agenda")

	_until(page, lambda: any(one.split("?")[0] in rows for one in reads))
	listed = [one for one in reads if one.split("?")[0] in rows]

	assert listed, f"nothing loaded any rows, so the address moved and the page did not: {reads}"

	for one in listed:
		assert "workspace_id=personal" in one, (
			f"the address says personal and the rows were asked of {one!r} — a listing of one "
			f"workspace under an address naming another"
		)

	# And the same claim reached by stepping forward, which never touches `narrow`.
	page.goto("http://app.test/")
	page.wait_for_selector(".listing.agenda", timeout=10_000)
	page.click(".listing.agenda a.row[href='/personal/subroutine/ui/2']")
	page.wait_for_selector(".detail", timeout=10_000)
	page.go_back()
	page.wait_for_selector(".listing.agenda", timeout=10_000)

	reads.clear()
	page.go_forward()
	page.wait_for_selector(".detail", timeout=10_000)
	_until(page, lambda: any(one.split("?")[0] in rows for one in reads))

	stepped = [one for one in reads if one.split("?")[0] in rows]

	assert stepped, f"stepping forward loaded no listing behind the item: {reads}"

	for one in stepped:
		assert "workspace_id=personal" in one, (
			f"the listing behind the item was asked of {one!r}, so closing it shows another "
			f"workspace's backlog"
		)

	# **And the switcher followed, which loading the right rows does not by itself say.** The
	# state everything *else* is drawn from — the capture box, the masthead, the next narrowing
	# — is what diverged in the first place, and a page whose rows are right while that still
	# names another workspace is the same defect one action later. Falsified: leaving the load
	# correct and dropping `enter` passes every assertion above.
	page.click(".detail a.back")
	page.wait_for_selector(".listing .adding", timeout=10_000)

	page.wait_for_selector(
		"header .where select option:text('Errands')", state="attached", timeout=10_000
	)

	places = [
		one.strip() for one in page.locator("header .where select option").all_inner_texts()
	]

	assert "Errands" in places and "Websites" not in places, (
		f"the masthead offers {places} — the rows came from the right workspace and the state "
		f"everything else is drawn from still names the other one, so the capture box, the next "
		f"narrowing and this control all start from the wrong place"
	)

	# **And one more gesture, because the two halves of arriving are separable.** Refetching the
	# projects moves the masthead; moving `workspace` is what every *other* reader of it needs,
	# and `chooseSearch`'s own comment says it takes "this one" with nothing to decide. So a
	# search is the cheapest thing that asks the state directly — falsified by leaving the
	# refetch in and dropping the assignment, which passes everything above.
	reads.clear()
	page.fill("form.seeking input[name=q]", "cursor")
	page.press("form.seeking input[name=q]", "Enter")
	_until(page, lambda: any("q=cursor" in one for one in reads))

	searched = [one for one in reads if "q=cursor" in one]

	assert searched, f"the search asked for nothing: {reads}"

	for one in searched:
		assert "workspace_id=personal" in one, (
			f"the search went to {one!r} — refs are per workspace, so this reader is searching "
			f"somewhere other than the page they are looking at"
		)

	# **And a third way in, the masthead over the item** - `SR#2607`, Simon's. Opened from `/`,
	# the item had no search and no views and its dropdown said *All workspaces* until a reload,
	# because the masthead described the agenda behind the item. It describes the item's place
	# now, as a load of the address does, and its views go there; the listing behind the item is
	# still the one the reader came from, so *All items* still returns to `/`.
	page.goto("http://app.test/")
	page.wait_for_selector(".listing.agenda", timeout=10_000)
	page.click(".listing.agenda a.row[href='/personal/subroutine/ui/2']")
	page.wait_for_selector(".detail", timeout=10_000)
	page.wait_for_selector("header .views a", timeout=10_000)

	views = page.locator("header .views a").evaluate_all(
		"(links) => links.map((one) => one.getAttribute('href').split('?')[0])"
	)

	assert set(views) == {"/personal/subroutine/ui"}, (
		f"over an item in personal/subroutine/ui the views lead to {views}, so the masthead "
		f"still describes the agenda behind the item rather than the page it is on"
	)
	assert (page.locator(".detail a.back").get_attribute("href") or "").startswith("/?"), (
		"All items no longer returns to the agenda the item was opened from"
	)

	reads.clear()
	page.locator("header .views a", has_text="list").click()
	page.wait_for_url(re.compile(r".*/personal/subroutine/ui\?view=list.*"), timeout=10_000)
	_until(page, lambda: any(one.split("?")[0] == "v1/tasks" for one in reads))

	arranged = [one for one in reads if one.split("?")[0] == "v1/tasks"]

	assert arranged and all(
		"workspace_id=personal" in one and "project=subroutine%2Fui" in one for one in arranged
	), f"the item's list view asked for {arranged}, which is not the item's place: {reads}"

	# **And from the question the page is asking now** - `SR#3740`. Every agenda answer is held
	# until the test lets it through, so it lands after the page has moved on.
	held: list[typing.Any] = []

	def holding (route: typing.Any) -> None:
		"""Keep an agenda answer back until the test lets it through."""

		held.append(route)

	def asked (count: int) -> None:
		"""Wait until the page has asked for the agenda ``count`` times, each answer held."""

		_until(page, lambda: len(held) == count)

		assert len(held) == count, f"the agenda was asked for {len(held)} times, not {count}"

	def through (body: typing.Any = None) -> None:
		"""Let the last agenda read held through, with the instance's answer or with ``body``."""

		route = held.pop()

		if body is None:
			route.fallback()
		else:
			route.fulfill(status=200, body=json.dumps(body), content_type="application/json")

	def lands (drawn: typing.Callable[[], bool]) -> bool:
		"""Give a late answer a second to be drawn, and say whether ``drawn`` then holds.

		Short, because it waits for what must not happen: unfixed, the page draws the agenda
		within milliseconds of its answer.
		"""

		_until(page, drawn, 1.0)

		return drawn()

	def listings () -> list[str]:
		"""What the page has asked of the task listing since ``reads`` was last cleared."""

		return [one for one in reads if one.split("?")[0] == "v1/tasks"]

	def an_agenda () -> bool:
		"""Whether an agenda is drawn."""

		return bool(page.locator(".listing.agenda").count() > 0)

	page = opened("/projects?view=board")
	page.wait_for_selector(".listing.board", timeout=10_000)
	page.route(lambda url: url.split("?")[0].endswith("/v1/agenda"), holding)
	views = page.locator("header .views a")

	# The list, chosen while the agenda is loading, asks for its own rows: the rows in hand are
	# the board's, finished work included.
	views.filter(has_text="agenda").click()
	asked(1)
	reads.clear()
	views.filter(has_text="list").click()
	_until(page, lambda: bool(listings()))

	assert listings() and "include_completed" not in listings()[-1], (
		f"the list chosen while the agenda loaded drew the rows it held, the board's: {reads}"
	)

	through()

	assert not lands(an_agenda), f"the agenda answered late and was drawn at {page.url}"

	# The board, which is Simon's report.
	views.filter(has_text="agenda").click()
	asked(1)
	views.filter(has_text="board").click()
	page.wait_for_selector(".listing.board", timeout=10_000)
	through()

	assert not lands(an_agenda), f"the agenda answered late and replaced the board at {page.url}"

	# Back through an agenda still loading, onto the list: the rows in hand are the board's again.
	page.go_back()
	asked(1)
	reads.clear()
	page.go_back()
	page.wait_for_url(re.compile(r".*/projects\?view=list$"), timeout=10_000)
	_until(page, lambda: bool(listings()))

	assert listings() and "include_completed" not in listings()[-1], (
		f"Back onto the list past an agenda still loading drew the board's rows: {reads}"
	)

	through()

	assert not lands(an_agenda), f"the agenda answered late and was drawn at {page.url}"

	# And a newer read wins: the workspace's agenda, overtaken by a project's, is not drawn under
	# the project's address when it lands last.
	views.filter(has_text="agenda").click()
	asked(1)
	page.wait_for_selector(
		"header .where select option[value='/projects/websites']", state="attached", timeout=10_000
	)
	page.locator("header .where select").select_option("/projects/websites")
	asked(2)
	through()
	page.wait_for_selector(".listing.agenda", timeout=10_000)
	through(dict(AGENDA, today=[_row("w1", ref=96, title="Overtaken in flight")]))

	assert not lands(lambda: "Overtaken in flight" in page.inner_text(".listing.agenda")), (
		f"the workspace's agenda answered after the project's and was drawn at {page.url}"
	)

	# And a project's agenda refused once the reader has gone to the journal says nothing there
	# and reads nothing more. Unfixed, its note said the project had gone, on the journal, and the
	# workspace's agenda was read under it.
	page.evaluate(
		"() => { history.pushState({}, '', '/projects/subroutine/ui'); "
		"window.dispatchEvent(new PopStateEvent('popstate')); }"
	)
	asked(1)
	page.evaluate(
		"() => { history.pushState({}, '', '/projects/-/journal'); "
		"window.dispatchEvent(new PopStateEvent('popstate')); }"
	)
	page.wait_for_selector("select[aria-label='Where to look']", timeout=10_000)
	held.pop().fulfill(
		status=404,
		content_type="application/problem+json",
		body=json.dumps({
			"type": "about:blank", "title": "Not found", "status": 404, "code": "not_found",
			"detail": "There is no project 'subroutine/ui' that you can reach.",
			"errors": [{"field": "query.project", "code": "not_found",
				"message": "No project in projects answers to 'subroutine/ui'.", "hint": None}],
		}),
	)

	assert not lands(lambda: bool(held) or "any more" in page.inner_text("body")), (
		f"a project's agenda refused after the reader had left acted on {page.url}"
	)

	# **And the listing** (`SR#4018`): subroutine/ui's rows are held until the reader is on websites'
	# list, then let through - once with rows, once refused.
	kept: list[typing.Any] = []

	def keeping (route: typing.Any) -> None:
		"""Keep a listing of subroutine/ui back until the test lets it through."""

		kept.append(route)

	page.route(
		lambda url: url.split("?")[0].endswith("/v1/tasks") and "project=subroutine%2Fui" in url,
		keeping,
	)

	def moved (path: str) -> None:
		"""Go to ``path`` as Back and Forward do."""

		page.evaluate(
			"(path) => { history.pushState({}, '', path); "
			"window.dispatchEvent(new PopStateEvent('popstate')); }",
			path,
		)

	for answer in ("rows", "refused"):
		moved("/projects/subroutine/ui?view=list")
		_until(page, lambda: bool(kept))

		assert kept, "the list of subroutine/ui was never asked for, so this proves nothing"

		reads.clear()
		moved("/projects/websites?view=list")
		_until(page, lambda: any("project=websites" in one for one in listings()))
		page.wait_for_selector(".listing:not(.agenda)", timeout=10_000)

		if answer == "rows":
			kept.pop().fulfill(
				status=200,
				content_type="application/json",
				body=json.dumps({
					"items": [_row("w1", ref=97, title="Landed after the reader left")],
					"page": {"has_more": False, "next_cursor": None, "total": None, "limit": 100},
				}),
			)

			assert not lands(lambda: "Landed after the reader left" in page.inner_text("body")), (
				f"subroutine/ui's list answered late and was drawn at {page.url}"
			)
		else:
			reads.clear()
			kept.pop().fulfill(
				status=404,
				content_type="application/problem+json",
				body=json.dumps({
					"type": "about:blank", "title": "Not found", "status": 404, "code": "not_found",
					"detail": "There is no project 'subroutine/ui' that you can reach.",
					"errors": [{"field": "query.project", "code": "not_found",
						"message": "No project in projects answers to 'subroutine/ui'.", "hint": None}],
				}),
			)

			assert not lands(lambda: "any more" in page.inner_text("body") or bool(listings())), (
				f"subroutine/ui's list refused after the reader had left acted on {page.url}: {reads}"
			)

	page.close()

	served = {
		"items": [CARD, *CROWD],
		"page": {"has_more": False, "next_cursor": None, "total": None},
	}
	row = ".listing a.row[href='/projects/subroutine/ui/42']"
	page = opened("/projects?view=list", rows=served)
	page.wait_for_selector(row, timeout=10_000)
	page.click(row)
	page.wait_for_selector(".detail .doing button.finish", timeout=10_000)

	# **What the listing answers from here on**: the finished item gone, as the server would say.
	served["items"] = list(CROWD)
	page.click(".detail .doing button.finish")
	page.wait_for_timeout(500)
	page.go_back()
	page.wait_for_selector(".listing a.row", timeout=10_000)
	_until(page, lambda: page.locator(row).count() == 0)

	assert page.locator(row).count() == 0, (
		"the item finished from its page is still listed on the list it was opened from: the "
		"listing was read again and its answer dropped, because the address named the item's project"
	)

	page.close()

	# **An open overtaken by another** (`SR#4322`): #101 is held until #42 is open, then answers.
	slow: list[typing.Any] = []

	def slowing (route: typing.Any) -> None:
		"""Keep the read of #101 back until the test lets it through."""

		slow.append(route)

	page = opened("/projects?view=list", rows=served)
	page.wait_for_selector(".listing a.row", timeout=10_000)
	page.route(lambda url: url.split("?")[0].endswith("/v1/tasks/101"), slowing)
	moved("/projects/subroutine/ui/101")
	_until(page, lambda: bool(slow))

	assert slow, "#101 was never asked for, so this proves nothing"

	moved("/projects/subroutine/ui/42")
	page.wait_for_selector(".detail", timeout=10_000)
	slow.pop().fulfill(
		status=200,
		content_type="application/json",
		body=json.dumps(dict(CARD, ref=101, title="Opened first and answered last")),
	)

	assert not lands(
		lambda: "Opened first and answered last" in page.inner_text("body")
		or page.url.split("?")[0].endswith("/101")
	), f"an item answering after another was opened was drawn at {page.url}"

	page.close()

	# **And leaving while one loads** (`SR#4432`): #101 is held until the reader has gone, then answers.
	def drawn_late (where: typing.Any) -> bool:
		"""Whether #101, answered after the reader left it, was drawn or took the address."""

		return "Left while it loaded" in where.inner_text("body") or where.url.split("?")[0].endswith("/101")

	for leaving in ("the wordmark", "the workspace switcher", "Back", "the project switcher"):
		page = opened("/projects?view=list", rows=served)
		page.wait_for_selector(".listing a.row", timeout=10_000)
		page.route(lambda url: url.split("?")[0].endswith("/v1/tasks/101"), slowing)
		moved("/projects/subroutine/ui/101")
		_until(page, lambda: bool(slow))

		assert slow, f"#101 was never asked for before leaving by {leaving}, so this proves nothing"

		if leaving == "the wordmark":
			page.click(".top h1 a")
		elif leaving == "the workspace switcher":
			page.locator("header .where select").select_option("/personal")
		elif leaving == "Back":
			page.go_back()
		else:
			page.locator("header .where select").select_option("/projects/websites")

		page.wait_for_timeout(300)
		slow.pop().fulfill(
			status=200,
			content_type="application/json",
			body=json.dumps(dict(CARD, ref=101, title="Left while it loaded")),
		)

		assert not lands(functools.partial(drawn_late, page)), (
			f"#101, left by {leaving} while it loaded, was drawn at {page.url}"
		)

		page.close()

	# **And a write answered after the reader moved** (`SR#4402`): websites' refresh is not asked for
	# at acme's, on a list or on an agenda.
	writes: list[typing.Any] = []

	def held_back (route: typing.Any) -> None:
		"""Keep a write back until the test lets it through; let every read by."""

		if route.request.method == "GET":
			route.fallback()
		else:
			writes.append(route)

	def asked_of (where: str, endpoint: str) -> bool:
		"""Whether the page has read ``endpoint`` for ``where`` since ``reads`` was last cleared."""

		return any(where in one for one in reads if one.split("?")[0] == endpoint)

	for drawn_as, endpoint in (("list", "v1/tasks"), ("agenda", "v1/agenda")):
		writes.clear()
		page = opened(f"/projects/websites?view={drawn_as}")
		page.wait_for_selector(".adding input[name=text]", timeout=10_000)
		page.route(lambda url: url.split("?")[0].endswith("/v1/tasks"), held_back)
		page.fill(".adding input[name=text]", "Fix the gate")
		page.press(".adding input[name=text]", "Enter")
		_until(page, lambda: bool(writes))

		assert writes, f"the add was never sent on the {drawn_as}, so this proves nothing"

		page.wait_for_selector(
			"header .where select option[value='/projects/acme']", state="attached", timeout=10_000
		)
		page.locator("header .where select").select_option("/projects/acme")
		page.wait_for_url(re.compile(r".*/projects/acme.*"), timeout=10_000)
		_until(page, functools.partial(asked_of, "acme", endpoint))
		reads.clear()
		writes.pop().fallback()

		assert not lands(functools.partial(asked_of, "websites", endpoint)), (
			f"websites' {drawn_as} was asked for at {page.url} after the add answered: {reads}"
		)

		page.close()

	# **And All items from an item arrived at directly** (`SR#4322`) goes back to its project's list.
	page = opened("/projects/42?view=list")
	page.wait_for_selector(".detail a.back", timeout=10_000)
	page.click(".detail a.back")
	_until(page, lambda: "/projects?" in page.url)

	assert "/projects?" in page.url and "view=list" in page.url, (
		f"All items from an item arrived at directly went to {page.url}"
	)

	page.close()

	# **And a write answered after the reader left its item** (`SR#4434`) does not draw it again,
	# whether it was Complete or a save.
	def drawn_again (where: typing.Any) -> bool:
		"""Whether #42, left while a write to it was on its way, was drawn or took the address."""

		return bool(where.locator(".detail").count() > 0 or where.url.split("?")[0].endswith("/42"))

	for gesture in ("Complete", "Save"):
		served["items"] = [CARD, *CROWD]
		writes.clear()
		page = opened("/projects?view=list", rows=served)
		page.wait_for_selector(row, timeout=10_000)
		page.click(row)
		page.wait_for_selector(".detail .doing button.finish", timeout=10_000)
		page.route(
			lambda url: url.split("?")[0].endswith(("/v1/tasks/42", "/v1/tasks/42/complete")),
			held_back,
		)

		if gesture == "Complete":
			page.click(".detail .doing button.finish")
		else:
			_renames(page)

		_until(page, lambda: bool(writes))

		assert writes, f"{gesture} was never sent, so this proves nothing"

		page.click(".top h1 a")
		page.wait_for_timeout(300)
		writes.pop().fallback()

		assert not lands(functools.partial(drawn_again, page)), (
			f"#42, left while its {gesture} was on its way, was drawn again at {page.url}"
		)

		page.close()

	# **And Back, Forward or a reload onto an item keeps what it was opened over** (`SR#4434`), so
	# All items goes back to the list rather than to the default agenda.
	for returning in ("Back and Forward", "a reload"):
		served["items"] = [CARD, *CROWD]
		page = opened("/projects?view=list", rows=served)
		page.wait_for_selector(row, timeout=10_000)
		page.click(row)
		page.wait_for_selector(".detail a.back", timeout=10_000)

		if returning == "a reload":
			page.reload()
		else:
			page.go_back()
			page.wait_for_selector(row, timeout=10_000)
			page.go_forward()

		page.wait_for_selector(".detail a.back", timeout=10_000)
		page.click(".detail a.back")
		page.wait_for_url(re.compile(r".*\?view=.*"), timeout=10_000)

		assert "view=list" in page.url, (
			f"All items from an item reached by {returning} went to {page.url}"
		)

		page.close()

	# **And the listing read again after a save on the item's page** (`SR#4434`), so Back shows it.
	served["items"] = [CARD, *CROWD]
	page = opened("/projects?view=list", rows=served)
	page.wait_for_selector(row, timeout=10_000)
	page.click(row)
	page.wait_for_selector(".detail button.edit", timeout=10_000)
	served["items"] = [dict(CARD, title="Renamed by accident"), *CROWD]
	_renames(page)
	_until(page, lambda: "#42 saved." in page.inner_text("body"))
	page.go_back()
	page.wait_for_selector(row, timeout=10_000)
	_until(page, lambda: "Renamed by accident" in page.inner_text(row), 1.0)

	assert "Renamed by accident" in page.inner_text(row), (
		"Back showed the listing as it was before a save made on the item's page"
	)

	page.close()


def test_stepping_back_onto_an_item_reads_it_where_its_address_says (
	running: typing.Any,
) -> None:
	"""`SR#1040`'s second half, which no write is involved in and nobody has met.

	`arrive` — the `popstate` handler — has the address in hand and reads neither half of it: it
	asks `show` for the ref and lets the slug default to the switcher's workspace. So stepping
	*forward* onto an item outside it opens whatever wears that number inside it instead, under
	an address saying otherwise.

	**The same variable as the writes above and a different mechanism**, which is why it is its
	own test: fixing every write leaves this untouched, and a reader who steps back and forward
	is not doing anything unusual. It is a read, so nothing is damaged — what is wrong is that
	the page confidently shows the wrong item.

	**Only a browser can answer it.** `popstate` is a real history event; `tests/dom.js` cannot
	press Back and will not dispatch an event by decision (`SR#640`).
	"""

	opened, _written, _refusing, roster, _missing, reads, *_ = running

	assert len(roster[0]["workspaces"]) > 1, (
		"the roster holds one workspace, so there is no second one to step back into."
	)

	page = opened("/")
	page.wait_for_selector(".listing.agenda", timeout=10_000)
	page.click(".listing.agenda a.row[href='/personal/subroutine/ui/2']")
	page.wait_for_selector(".detail", timeout=10_000)

	there = page.url

	assert "/personal/" in there, f"the item did not open in its own workspace: {there!r}"

	page.go_back()
	page.wait_for_selector(".listing.agenda", timeout=10_000)

	reads.clear()
	page.go_forward()
	page.wait_for_selector(".detail", timeout=10_000)

	asked = [one for one in reads if one.startswith("v1/tasks/")]

	assert asked, f"stepping forward read no item at all: {reads}"

	for one in asked:
		assert "workspace_id=personal" in one, (
			f"the address says {there!r} and the page asked for {one!r} — so it is showing "
			f"whichever item wears that number in the workspace the switcher holds"
		)

	page.close()


def test_a_closed_item_is_struck_through_and_a_mark_is_drawn_as_a_row_does (
	running: typing.Any,
) -> None:
	"""`SR#970`, Simon 2026-08-17, reading `SR#94`'s own links.

	Two claims, and both are about the cascade rather than about markup — which is what makes
	them this file's rather than `tests/dom.js`'s. That harness drops every attribute (`SR#784`),
	so it can say the *words* are on the page and nothing at all about how they are drawn.

	**A closed item is struck through**, which he asked for and which no computed style would
	have had a reason to be checked without. Its own status chip is what keeps `SR#102`
	satisfied, and the words are asserted next door; this is the half that needs a cascade.

	**Both lists this page draws**, since `SR#1218` gave it a *Parts* list in the same format.
	One claim reached twice rather than two tests: the rule is about a closed item and not about
	which list it is on, and a stylesheet striking everything would satisfy either half alone.

	**And a mark looks the same here as on a row**, which is the whole request: *the same type
	of indicators should be present on all, so a user may familiarize themselves*. It is not
	free — `.linked li > a` is one class more specific than `.mark`, so before it was narrowed
	to direct children every chip on this page took the link colour and lost its border, and
	`.mark.late` and `.mark.blocked` stopped saying anything. That is a rule the shared
	component cannot enforce by itself, and the reason this test measures a *colour* rather
	than a class name.
	"""

	opened, _written, _refusing, *_ = running

	# **The row's own chip, read first and off a listing page.** It is the reference the claim
	# is about, so it has to come from the surface being matched — a literal colour written
	# down here would pass on a theme this app does not serve, and a selector that could fall
	# back to a link's own mark would compare the thing with itself and pass whatever happened.
	#
	# **`a.mark`, which is the project label and the only mark that is an anchor.** Measured
	# rather than assumed: the families are drawn differently on purpose since `SR#1019`, so
	# *any two marks* is not a comparison — it is two different kinds of chip and it fails
	# whatever the cascade does. The anchor is also the one the specificity actually reaches,
	# since `.linked li > a` can only ever have hit an `<a>`.
	listing = opened("/projects")
	listing.wait_for_selector(".rows a.mark", timeout=10_000)
	reference = listing.eval_on_selector(
		".rows a.mark",
		"""one => ({ tone: getComputedStyle(one).color,
			edge: getComputedStyle(one).borderTopStyle,
			pad: getComputedStyle(one).paddingLeft })""",
	)

	page = opened("/projects/subroutine/ui/42", made_of=PARTS)
	page.wait_for_selector(".links li", timeout=10_000)

	drawn = page.eval_on_selector_all(
		# **`.links`, not `.linked`.** Since `SR#1218` this page draws two lists in the same
		# format, so the shared class means *a row in either* — and this test's whole method is
		# counting how many lines are struck through.
		".links li",
		"""rows => rows.map((row) => {
			const anchor = row.querySelector(":scope > a, :scope > button");
			const chip = row.querySelector("a.mark");

			return {
				said: anchor ? anchor.textContent.trim() : "",
				struck: anchor
					? getComputedStyle(anchor).textDecorationLine.includes("line-through")
					: false,
				marks: [...row.querySelectorAll(".marks .mark")].map((one) =>
					one.textContent.trim()),
				/* **The chip's own colour, border and padding, read off the page.** All three,
				   because `.linked a` set every one of them — a mark that took those would be
				   accent-coloured, borderless and flush, and would still read as *styled* to
				   anything checking class names. */
				tone: chip ? getComputedStyle(chip).color : null,
				edge: chip ? getComputedStyle(chip).borderTopStyle : null,
				pad: chip ? getComputedStyle(chip).paddingLeft : null,
			};
		})""",
	)

	assert len(drawn) == 3, f"the links did not render: {drawn}"

	struck = [row["said"] for row in drawn if row["struck"]]

	assert len(struck) == 1, (
		f"exactly one end here is closed, so exactly one line may be struck through — a "
		f"stylesheet that strikes all of them or none says nothing: {drawn}"
	)
	assert "Already finished" in struck[0], f"the wrong line is struck through: {drawn}"

	assert all(row["marks"] for row in drawn), (
		f"a link line carries no marks, so a reader still has to open it to judge it: {drawn}"
	)

	chips = [row for row in drawn if row["tone"] is not None]

	assert chips, (
		f"no link line drew a project chip, so the comparison below has nothing to make — "
		f"the fixture needs an end whose project differs from the page's: {drawn}"
	)

	# **The same rule on the other list this page draws** (`SR#1218`). Folded in here rather
	# than given a test of its own, because it is one claim — *a closed item is struck through*
	# — reached on a second list, and everything else about parts is checked in
	# `tests/test_web.py` at no cost: the rollup, the ordering above `Links`, the cap line and
	# the words beside each row are all attribute-free and belong in the fast suite.
	#
	# **Two parts, one closed**, for the reason the links fixture carries: where every part is
	# finished, *this line is struck* and *this stylesheet strikes everything* are the same
	# observation.
	parts = page.eval_on_selector_all(
		".parts li",
		"""rows => rows.map((row) => {
			const anchor = row.querySelector(":scope > a, :scope > button");

			return {
				said: anchor ? anchor.textContent.trim() : "",
				struck: anchor
					? getComputedStyle(anchor).textDecorationLine.includes("line-through")
					: false,
			};
		})""",
	)

	assert len(parts) == 2, f"the parts did not render: {parts}"

	finished = [row["said"] for row in parts if row["struck"]]

	assert len(finished) == 1, (
		f"exactly one part here is finished, so exactly one may be struck through: {parts}"
	)
	assert "The second piece" in finished[0], f"the wrong part is struck through: {parts}"

	for row in chips:
		assert (row["tone"], row["edge"], row["pad"]) == (
			reference["tone"], reference["edge"], reference["pad"]
		), (
			f"a mark inside a link line is drawn differently from the same mark on a row — "
			f"`.linked li > a` is one class more specific than `.mark`, so without the `>` it "
			f"takes the link colour and loses its outline: {row} against {reference}"
		)


#: A milestone's worth of links — `SR#1820`, and eighteen is `SR#1387`'s own figure, which is the
#: page Simon was reading when he asked for this.
#:
#: **Every end unfinished**, because the claim being measured is geometric and a struck-through
#: row is the same height as a live one. What the truncation must *not* do to a mixed list is
#: `heldBack`'s own test in ``tests/test_web.py``, driven against the rule rather than the page.
A_MILESTONE: dict[str, typing.Any] = {
	"items": [
		{"id": f"m-{at}", "link_type": "blocks", "label": "Blocked by", "direction": "incoming",
			"other": {"entity_type": "task", "ref": 200 + at, "title": f"The {at}th part",
				"type": "task", "status": "open", "status_is_default": True,
				"project_path": "subroutine/ui", "is_complete": False}}
		for at in range(18)
	],
	"page": {"has_more": False, "next_cursor": None, "total": 18},
}


def test_a_milestones_links_stop_pushing_its_body_off_the_screen (running: typing.Any) -> None:
	"""`SR#1820`, Simon: *"When a page has a lot of related links, the body of the item is below
	the fold."* His example is `SR#1387` — 18 links above a 961-character description.

	**Geometry, and a browser is the only thing that has it.** Every other part of this is pure
	and is checked in ``tests/test_web.py`` at no cost here: what is drawn, what is held back,
	the wording of the control and the heading still counting every link. What none of them can
	say is the thing the item is *for* — that the body comes up. A markup test would be
	byte-identical whether the description landed at 600 pixels or at 2,400.

	**And the wiring, which is `SR#640` for the eighth time.** The state, the storage and the
	callback all live in ``App``, which ``tests/dom.js`` cannot execute and which will not
	dispatch an event by decision — so what is left here is the half that has ever actually
	broken: that pressing the control changes the page, and that the change survives a reload.

	**The reload is not a flourish.** Remembering is the whole reason this is ``localStorage``
	rather than component state, and `SR#1008` records the complaint it answers: a reader who
	reveals the links, follows one and comes back finds it shut again. A version that renders
	correctly and forgets on every navigation would pass every other check in this file.

	**Read for fat**: one page, one gesture, one reload. The first assertion is the defect, the
	second is what stops it passing against a page that simply drew no links at all, and the
	third and fourth are the two halves of the control that are reachable nowhere else.
	"""

	opened, *_ = running
	page = opened("/projects/subroutine/ui/42", joined=A_MILESTONE)
	page.wait_for_selector(".links li", timeout=10_000)
	page.set_viewport_size({"width": 1200, "height": 900})

	def measured (target: typing.Any) -> typing.Any:
		"""How many links are drawn, and where the description starts relative to the fold."""

		return target.evaluate("""() => {
			const prose = document.querySelector(".detail .prose");

			return {
				rows: document.querySelectorAll(".links li").length,
				body: prose ? prose.getBoundingClientRect().top : null,
				fold: window.innerHeight,
			};
		}""")

	cut = measured(page)

	assert cut["rows"] == 5, (
		f"the links section drew {cut['rows']} rows rather than the five it is allowed"
	)

	assert cut["body"] is not None and cut["body"] < cut["fold"], (
		f"the description starts {cut['body']}px down a {cut['fold']}px window, so it is still "
		f"below the fold and the truncation bought nothing"
	)

	# **What stops the assertion above passing vacuously**, and it is not a formality: a page
	# that rendered no links at all would put the body at the very top and satisfy it. This is
	# the same measurement with the allowance removed, and it is what the reader was looking at.
	page.click(".links + .cut button")
	# **Said in CSS rather than evaluated**, because the policy this app serves carries no
	# `unsafe-eval` and a string wait is refused rather than slow — `test_web.py` holds that
	# rule. `li:nth-child(18)` is *the eighteenth row exists*, which is the same claim.
	page.wait_for_selector(".links li:nth-child(18)", timeout=10_000)

	whole = measured(page)

	assert whole["body"] > whole["fold"], (
		f"eighteen links did not push the description below a {whole['fold']}px fold, so this "
		f"harness cannot reproduce the defect and the assertion above proves nothing: {whole}"
	)

	# **Read back after a reload rather than trusting the click.** `localStorage` is the whole
	# mechanism, and a version holding the choice in component state passes everything above.
	page.reload()
	# **Waited on broadly and asserted precisely**, so a forgotten choice fails with the
	# sentence below rather than with a selector timing out. Preact renders `Detail` in one
	# pass, so the first row appearing means all of them have.
	page.wait_for_selector(".links li", timeout=10_000)

	assert measured(page)["rows"] == 18, (
		"the reader's choice did not survive a reload, so following a link and coming back "
		"shuts the section again — which is the complaint `SR#1008` was built to answer"
	)


def _contrast (ink: str, behind: str) -> float:
	"""Return the WCAG contrast ratio between two computed CSS colours — `SR#1021`.

	`SR#902` measured this by hand once, found the item number on every row at 3.31:1 against a
	4.5 minimum, and left nothing that could ask again. This is that arithmetic, so a claim
	about legibility is a number rather than a comparison of two other numbers.

	**Takes what the browser computed**, which is always `rgb(...)` or `rgba(...)` — never a
	token, never a hex — so it needs no colour parsing beyond pulling the digits out.
	"""

	def channels (value: str) -> tuple[float, float, float]:
		"""Read a computed `rgb(...)` into its three numbers."""

		found = [float(part) for part in re.findall(r"[\d.]+", value)][:3]

		assert len(found) == 3, f"not a computed colour: {value!r}"

		return typing.cast(tuple[float, float, float], tuple(found))

	def luminance (value: str) -> float:
		"""Return one colour's relative luminance, the way WCAG defines it."""

		linear = []

		for part in channels(value):
			scaled = part / 255
			linear.append(
				scaled / 12.92 if scaled <= 0.04045 else ((scaled + 0.055) / 1.055) ** 2.4
			)

		return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

	lighter, darker = sorted((luminance(ink), luminance(behind)), reverse=True)

	return (lighter + 0.05) / (darker + 0.05)


def test_the_three_families_of_mark_are_drawn_as_three_different_things (
	running: typing.Any,
) -> None:
	"""`SR#1019`, Simon: *"it's hard to tell what kind of label each is."*

	**Eleven chips differed only by tone**, so a project address, a tag, a status and a state
	were one rounded lozenge and the *category* of a mark was carried by nothing at all. The
	families are the fix, and this is the only place that can say they arrived: `tests/dom.js`
	drops every attribute (`SR#784`), so it can report that a class was written and nothing
	whatever about whether the cascade drew anything differently.

	**Three properties rather than one**, because each family is defined by a different one and
	a check on any single property passes for the wrong reason: identity is a *fill*, state is
	an *outline*, and address is the absence of both. Reading only `borderTopStyle` would call
	identity and state the same thing.

	**Read off the page rather than compared against literals.** A colour written down here
	would pass on a theme this app does not serve — `SR#906` made both themes one declaration
	per colour, so the values are the browser's to compute and only their *relationships* are
	this project's to assert.

	**And the word has to be legible against the fill, which is `SR#1021`.** The first version
	of this test compared two backgrounds and two borders and never read the text colour — so
	`color: var(--page)`, naming a token that does not exist, satisfied every assertion here
	while every identity mark on the served instance was a blank lozenge. `SR#965`'s lesson one
	property along: **an element's box is not its content**, and a test that measures boxes is
	blind to the whole family of defects a reader can see.
	"""

	opened, *_ = running

	page = opened("/projects/subroutine/ui/42")
	page.wait_for_selector(".linked .mark", timeout=10_000)

	# What an unfilled mark is actually read against, so the contrast check below has a real
	# second colour rather than `rgba(0, 0, 0, 0)`.
	reference_page = page.eval_on_selector(
		"body", "one => getComputedStyle(one).backgroundColor"
	)

	drawn = page.eval_on_selector_all(
		".linked .mark",
		"""marks => marks.map((one) => {
			const style = getComputedStyle(one);

			return {
				said: one.textContent.trim(),
				family: one.classList.contains("identity") ? "identity"
					: one.classList.contains("state") ? "state"
					: one.classList.contains("address") ? "address"
					: one.classList.contains("context") ? "context"
					: "",
				fill: style.backgroundColor,
				edge: style.borderTopStyle,
				line: style.borderTopColor,
				ink: style.color,
			};
		})""",
	)

	found = {mark["family"] for mark in drawn}

	# **The fixture has to be able to show the difference before anything is compared**, which
	# is `SR#1010`'s lesson: three families and a page carrying one is a test that passes by
	# having nothing to disagree about. `LINKED` serves a type, a non-default status, a blocker
	# and a project, which is one of each.
	assert {"identity", "state", "address"} <= found, (
		f"the page does not carry all three families, so this compares nothing: {drawn}"
	)

	def pick (family: str) -> dict[str, typing.Any]:
		"""Return the first mark of one family, which the assertion above proved is there."""

		found: dict[str, typing.Any] = next(one for one in drawn if one["family"] == family)

		return found

	identity, state, address = pick("identity"), pick("state"), pick("address")

	assert identity["fill"] != state["fill"], (
		f"identity and state are filled the same, so the two are one shape: {drawn}"
	)
	assert state["edge"] == "solid" and "0)" not in state["line"], (
		f"a state has no visible outline, which is the only thing marking its family: {drawn}"
	)
	assert "0)" in address["line"] or address["edge"] == "none", (
		f"an address is boxed, which is the confusion this replaced — a boxed tag beside a "
		f"boxed status reads as the same kind of thing: {drawn}"
	)
	assert address["fill"] != identity["fill"], (
		f"an address is filled like an identity: {drawn}"
	)

	# **Every mark, not the three picked above.** A filled chip whose word is the colour of its
	# own fill is what shipped, and it is invisible to any comparison *between* marks — so this
	# asks each one whether it can be read, which is the claim a reader actually has.
	for mark in drawn:
		# **A transparent fill is not a colour to be read against**, and `rgba(0, 0, 0, 0)` is
		# a perfectly truthy string — so the page's own background is what an unfilled mark
		# actually sits on. Measured wrongly first, which reported every outlined mark as
		# failing against black.
		behind = reference_page if mark["fill"].endswith(", 0)") else mark["fill"]

		assert _contrast(mark["ink"], behind) >= 4.5, (
			f"a mark's word is not legible against what is behind it: {mark}. `SR#1021` was "
			f"`color: var(--page)` — a token that does not exist, so the declaration was "
			f"dropped and the text inherited the fill it was sitting on."
		)


def test_a_column_that_is_over_starts_folded_and_opens_when_asked (running: typing.Any) -> None:
	"""`#1008`. Simon: cancelled and superseded work need not take the width all day.

	**Geometry, and a browser is the only thing that has it.** The claim is that a shut column
	takes about a character's width where an open one takes 260 or more — `writing-mode:
	vertical-rl` is what makes that true, and it is one CSS declaration with no JavaScript to
	unit-test. A rotation applied with `transform` would look identical in a screenshot and
	occupy the old width, which is the defect this asserts the absence of.

	**And the wiring, which is `#640` for the sixth time.** The state, the storage and the
	callback all live in `App`, which `tests/dom.js` cannot execute and which will not dispatch
	an event by decision — so the decision (`collapsedColumns`), the storage (`choicesIn`,
	`rememberChoices`) and the rendering are all checked in `tests/test_web.py` at no cost
	here, and what is left is the half that has ever actually broken: that pressing the thing
	changes the page, and that the change survives a reload.

	**The reload is not a flourish.** Remembering is the whole reason this is `localStorage`
	rather than component state, and a version that renders correctly and forgets on every
	navigation would pass every other check in this file.
	"""

	opened, _written, *_ = running
	page = opened("/projects?view=board&include_completed=true")

	page.wait_for_selector("section.column.collapsed", timeout=10_000)

	def measured (target: typing.Any) -> typing.Any:
		"""Every column's label, width and whether it is folded."""

		return target.eval_on_selector_all("section.column", """found => found.map((one) => ({
			label: (one.querySelector("h2") || {}).textContent.trim(),
			width: one.getBoundingClientRect().width,
			height: one.getBoundingClientRect().height,
			shut: one.classList.contains("collapsed"),
		}))""")

	columns = measured(page)
	shut = [one for one in columns if one["shut"]]
	open_ones = [one for one in columns if not one["shut"]]

	assert shut and open_ones, f"nothing folded, or everything did: {columns}"

	assert all("Cancelled" in one["label"] for one in shut), (
		f"something other than work that is over started folded: {shut}"
	)

	# **The number is the claim.** A column merely styled narrower would still be 260px wide
	# and would pass a check that only asked whether the class was applied.
	assert max(one["width"] for one in shut) < 60, (
		f"a folded column is {shut} — that is not a character's width, so the heading did not "
		f"turn and the column gave nothing back"
	)
	assert min(one["width"] for one in open_ones) > 200, (
		f"folding one column shrank the others: {open_ones}"
	)

	assert not page.eval_on_selector_all("section.column.collapsed .rows li", "f => f.length"), (
		"a folded column rendered its rows, so it is hiding nothing and costing a click"
	)

	# **The name has to still be readable, and a box measurement cannot see that** — `#965`'s
	# lesson, met again. The width above is satisfied by `width: 38px` alone, so deleting
	# `writing-mode: vertical-rl` left every other assertion here green while the label spilled
	# out of a column that clips it: the reader would see `Can`. An element's box is not its
	# content, so the content is what this compares.
	spilling = page.eval_on_selector_all("section.column.collapsed h2 button", """f => f.map(
		(one) => ({ over: one.scrollWidth - one.clientWidth, text: one.textContent.trim() })
	)""")

	assert spilling, "nothing was folded, so this measured nothing"
	assert all(one["over"] <= 2 for one in spilling), (
		f"a folded column's name does not fit in it and is clipped: {spilling} — the heading "
		f"did not turn, so it is laid out along the axis the column has no room on"
	)

	# **A folded column must take height rather than demand it**, and the first version of this
	# demanded it. A turned heading is laid out along the vertical axis, so its intrinsic size
	# is the length of the words; with `height: 100%` inside an auto-height column the two
	# resolved against each other and *Cancelled* asked for 718px, making the board 209px
	# taller. Nothing here saw it — what failed was `test_dragging_a_card_to_another_column`,
	# because the drop target moved below the fold and Playwright scrolled mid-gesture and
	# lifted a different card. A guard on the width alone is blind to it, which is why this
	# asks about the other axis.
	assert max(one["width"] for one in shut) < min(one["height"] for one in shut) , (
		f"a folded column is not taller than it is wide: {shut}"
	)
	assert max(one["height"] for one in shut) <= max(one["height"] for one in open_ones), (
		f"a folded column is making the board taller than its contents need: {columns}"
	)

	page.click("section.column.collapsed h2 button")
	page.wait_for_selector("section.column:not(.collapsed) .rows li", timeout=10_000)

	# Read back rather than trusting the click, because the class is what was clicked on.
	assert not [one for one in measured(page) if one["shut"]], (
		"the column was pressed and stayed folded"
	)

	# **A second page in the same context**, which is a fresh render reading the same storage —
	# the one thing component state would pass every other assertion here without doing.
	again = opened("/projects?view=board&include_completed=true")

	again.wait_for_selector("section.column", timeout=10_000)

	assert not [one for one in measured(again) if one["shut"]], (
		"the reader opened a column and the next page folded it again, so nothing was remembered"
	)


#: How far apart two of the palette's colours must be, in OKLab, to count as distinguishable.
#:
#: **Measured rather than chosen.** The closest pair in the palette as it stands is 0.096 in
#: light and 0.116 in dark, so this refuses a *regression* — somebody adding a ninth hue into
#: the gap, or retuning one into its neighbour — rather than describing what is there. A
#: just-noticeable difference is around 0.02, so eight colours at 0.08 apart is comfortable and
#: is roughly where a categorical palette stops being able to grow.
FURTHEST_TWO_HUES_MAY_BE = 0.08


def _oklab (value: str) -> tuple[float, float, float]:
	"""Return a computed CSS colour in OKLab, where distance is roughly perceptual.

	**Not sRGB, where distance means nothing** — two colours the same Euclidean distance apart
	in sRGB can be obviously different or indistinguishable depending where they sit. OKLab is
	the cheapest space in which one number answers *can a reader tell these apart*.
	"""

	found = [float(part) for part in re.findall(r"[\d.]+", value)][:3]

	assert len(found) == 3, f"not a computed colour: {value!r}"

	def linear (part: float) -> float:
		"""Undo sRGB's transfer function for one channel."""

		scaled = part / 255

		return scaled / 12.92 if scaled <= 0.04045 else ((scaled + 0.055) / 1.055) ** 2.4

	red, green, blue = (linear(part) for part in found)

	long = (0.4122214708 * red + 0.5363325363 * green + 0.0514459929 * blue) ** (1 / 3)
	medium = (0.2119034982 * red + 0.6806995451 * green + 0.1073969566 * blue) ** (1 / 3)
	short = (0.0883024619 * red + 0.2817188376 * green + 0.6299787005 * blue) ** (1 / 3)

	return (
		0.2104542553 * long + 0.7936177850 * medium - 0.0040720468 * short,
		1.9779984951 * long - 2.4285922050 * medium + 0.4505937099 * short,
		0.0259040371 * long + 0.7827717662 * medium - 0.8086757660 * short,
	)


def test_every_colour_a_project_may_wear_is_legible_and_unlike_the_other_seven (
	running: typing.Any,
) -> None:
	"""`SR#1027`, design `SR#1023`. Two properties, eight colours, both themes.

	**Legible**, because the hue is the project's *label* as well as its bar — `SR#102` as
	amended requires the colour to be redundant with a word, and a word nobody can read is not
	redundant with anything. 4.5:1 is `SR#902`'s floor and the same one every mark is held to.

	**And unlike each other**, which nothing else in this repository asks of anything. A palette
	whose every member clears the contrast floor can still put two projects in shades a reader
	does not separate — and that failure looks like the feature working, which is the worst kind
	this project keeps finding. Contrast is about a colour and its background; this is about a
	colour and its neighbours, and the two are independent.

	**Both themes, because a `light-dark()` pair is two values and only one is ever on screen.**
	`SR#906` made every token one declaration precisely so a value cannot exist in one theme and
	not the other — but it does nothing to stop the *dark* half of two hues colliding while the
	light halves are fine. Measured by pinning `data-theme`, which is the reader's own override
	(`SR#908`) and therefore the mechanism a person would actually use.
	"""

	opened, *_ = running

	page = opened("/")
	page.wait_for_selector(".app", timeout=10_000)

	names = [
		"amber", "green", "teal", "cyan", "indigo", "violet", "magenta", "slate",
	]

	for theme in ("light", "dark"):
		# The reader's own override rather than an emulated system preference: `light-dark()`
		# reads `color-scheme`, and this attribute is what pins it (`SR#908`).
		page.evaluate("theme => { document.documentElement.dataset.theme = theme }", theme)

		measured = page.evaluate(
			"""names => {
				const root = document.documentElement;
				const probe = document.createElement("span");

				document.body.appendChild(probe);

				const read = {};

				for (const name of names) {
					probe.style.color = `var(--hue-${name})`;
					read[name] = getComputedStyle(probe).color;
				}

				probe.remove();

				return {
					hues: read,
					page: getComputedStyle(document.body).backgroundColor,
					sunken: getComputedStyle(root).getPropertyValue("--bg-sunken").trim(),
				};
			}""",
			names,
		)

		hues = measured["hues"]

		# **The probe has to have resolved something**, or every assertion below compares eight
		# copies of the same inherited colour and passes by having nothing to disagree about.
		# An undefined custom property is not an error — the declaration is simply dropped
		# (`SR#923`), which is exactly how `SR#1021` shipped.
		assert len(set(hues.values())) == len(names), (
			f"the palette does not resolve to {len(names)} distinct colours in {theme}, so a "
			f"token is missing and the declaration was dropped: {hues}"
		)

		for name, value in hues.items():
			assert _contrast(value, measured["page"]) >= 4.5, (
				f"--hue-{name} is not legible on the page in {theme}: "
				f"{_contrast(value, measured['page']):.2f}:1 against a floor of 4.5. It is a "
				f"project's label as well as its bar, and a word nobody can read is not the "
				f"redundancy `SR#102` requires."
			)

		for first in range(len(names)):
			for second in range(first + 1, len(names)):
				one, other = names[first], names[second]
				apart = math.dist(_oklab(hues[one]), _oklab(hues[other]))

				assert apart >= FURTHEST_TWO_HUES_MAY_BE, (
					f"--hue-{one} and --hue-{other} are {apart:.4f} apart in {theme}, under "
					f"{FURTHEST_TWO_HUES_MAY_BE}. Two projects would wear shades a reader does "
					f"not separate, which looks exactly like the feature working."
				)

	# **And the wiring, which is the half a pure function cannot reach.** The rule being right
	# and the value being legible say nothing about whether a row is given the attribute the
	# rule keys on — `SR#640`'s shape, six times in this repository, and `tests/dom.js` drops
	# every attribute (`SR#784`) so it cannot see this either.
	listed = opened("/projects?view=list")
	listed.wait_for_selector(".rows li", timeout=10_000)

	drawn = listed.eval_on_selector_all(
		".rows li",
		"""all => all.map(one => ({
			colour: one.dataset.colour || null,
			shadow: getComputedStyle(one).boxShadow,
		}))""",
	)

	coloured = [one for one in drawn if one["colour"]]
	plain = [one for one in drawn if not one["colour"]]

	# The fixture has to carry both, or one of the two assertions below is about nothing.
	assert coloured and plain, (
		f"the listing does not hold both a coloured row and an uncoloured one, so this "
		f"compares nothing: {drawn}"
	)

	for one in coloured:
		assert one["shadow"] != "none", (
			f"a row whose project has a colour draws no accent bar: {one}. The attribute is "
			f"written and the cascade is not reaching it."
		)

	for one in plain:
		assert one["shadow"] == "none", (
			f"a row whose project has no colour is still drawing a bar: {one}. `no colour` is "
			f"a real answer, and it has to look different from a colour nobody can see."
		)


def test_the_wait_helper_can_see_a_request_that_arrives_after_the_gesture (
	running: typing.Any,
) -> None:
	"""`SR#1341`. The helper four tests here rely on could not observe anything.

	Playwright's synchronous API dispatches browser messages only while the main thread is
	inside one of its calls. :func:`_until` looped on ``time.sleep``, so no ``page.route``
	handler ran while it waited — and the list it watches is filled by exactly such a handler.
	It could therefore only ever confirm a request that had already been dispatched during the
	*preceding* Playwright call, and nothing else, at any budget.

	That is a flake with no margin to widen: on a loaded runner the page issues its request a
	moment after ``wait_for_url`` returns, and from then on the wait is inert. It failed that
	way in CI on 2026-08-26 with an empty list against a five-second budget, having passed the
	thirty-five runs before it.

	**Driven through the helper itself** (`SR#405`), with a request timed to arrive after the
	gesture that set it off has finished — which is the shape the real failure has, and which a
	sleeping wait cannot see by construction. The falsification is the helper's old body: with
	``time.sleep`` here this fails with an empty list, exactly as CI did.
	"""

	opened, _written, _refusing, _roster, _missing, reads, *_ = running
	page = opened("/")
	page.wait_for_selector(".listing.agenda", timeout=10_000)

	reads.clear()

	# **After the gesture, deliberately.** A fetch issued synchronously would be dispatched
	# during `evaluate` itself and prove nothing about what happens afterwards.
	page.evaluate("setTimeout(() => { fetch('/v1/tasks?arrives=late'); }, 800)")

	_until(page, lambda: any("arrives=late" in one for one in reads))

	assert any("arrives=late" in one for one in reads), (
		f"a request made after the gesture was never seen, so every wait in this file is "
		f"blind to exactly the case it exists for: {reads}"
	)

	page.close()


def test_what_refers_to_an_item_is_a_second_list_a_reader_can_see_and_follow (
	running: typing.Any,
) -> None:
	"""`SR#1143`, and the three halves `tests/test_web.py` structurally cannot check.

	That harness's ``flatten`` carries ``href`` and a textarea's value and **drops every other
	attribute**, by decision — so a class, an id and an ``aria-controls`` are invisible to it,
	and they are the whole of how a reader who cannot see the rows appear is told what changed.
	And ``query_selector_all`` finds hidden elements, so *is there a row* and *can a reader see
	it* are different questions on a page with a truncated section.

	**Two elements claiming one id is the defect ``Held``'s own comment names** and had no
	second section to meet until this. Both sections are given more rows than the allowance
	here, because a version without a milestone would assert the collision cannot happen by
	never drawing the second control.
	"""

	opened, *_rest = running
	page = opened("/projects/subroutine/ui/42", joined=A_MILESTONE, cited_by=REFERRING)
	page.wait_for_selector(".referring li", timeout=10_000)

	links = page.query_selector("#section-link")
	referring = page.query_selector("#section-referring")

	assert links is not None, "the links section lost its id"
	assert referring is not None, page.content()

	# **Two lists, and `.linked li` alone cannot say which** — the trap the parts list already
	# left behind, where an assertion about one of them lands on the other.
	assert "links" in (links.get_attribute("class") or "")
	assert "referring" in (referring.get_attribute("class") or "")

	assert len(page.query_selector_all("#section-referring li")) == 5, page.content()

	# **Each control names its own section**, or one fold closes both.
	controls = [
		one.get_attribute("aria-controls")
		for one in page.query_selector_all("button[aria-controls]")
	]

	assert "section-link" in controls, controls
	assert "section-referring" in controls, controls

	# **On the screen rather than merely in the page**, and followable: a list of things a
	# reader cannot open is a label rather than an answer.
	first = page.query_selector("#section-referring li a")

	assert first is not None, page.content()
	assert first.bounding_box() is not None, "the row is in the page and not on the screen"
	assert first.get_attribute("href").endswith("/100"), first.get_attribute("href")

	# **`in a comment` where the sentence is not in that item's own prose**, which is the
	# terminal's wording and the reason it is said at all: a reader who opens #100 and cannot
	# find the number has been sent to the wrong half of it.
	assert "in a comment" in page.query_selector("#section-referring li").inner_text()


def test_coming_back_to_a_saved_view_expands_it_into_the_address (
	running: typing.Any,
) -> None:
	"""`SR#3096`, and `SR#649`'s bound is the whole of what this asserts.

	**Pressed rather than reasoned about.** The conversion either side of this is pure and has
	unit tests, and a pure function with tests is exactly what `SR#3038` got past: nothing had
	driven the consumer. This chooses from the control in a real browser and reads the address bar.

	**What the reader sends a colleague stays the thing they are looking at.** An opaque
	`?view=my-bugs` would be shorter and would fail `SR#649` three ways at once: they could not
	see what they were looking at, could not take one part away, and the link would mean
	something different the day the view changed.

	**And the one view not applied at its workspace** (`SR#3588`): an agenda saved on a project,
	pressed here rather than in a test of its own, since this file's size is an agreed bound - as
	are the panel on a phone's screen (`SR#3752`), a read refused under a view (`SR#3753`) and an
	arrow key that applies nothing (`SR#3751`).
	"""

	opened, *_ = running

	# **A workspace, not the root.** The merged agenda at `/` spans every workspace, so there
	# is no single one to save a view into and the control is deliberately not drawn there -
	# which is the same condition `Place` is drawn on.
	page = opened("/projects")
	page.wait_for_selector(".saved-views-pick", timeout=10_000)

	# **Saving opens a panel and moves nothing** (`SR#3737`): the form floats under its button,
	# where it used to open inside the row and push the work down. The add box is the first thing
	# under the heading, so where it starts is where the work starts.
	before = page.locator(".adding").first.bounding_box()
	page.click(".saved-views-save")
	page.wait_for_selector(".saved-views-panel .saved-views-form", timeout=10_000)
	after = page.locator(".adding").first.bounding_box()

	assert page.locator(".saved-views-panel input[name=title]").bounding_box() is not None, (
		"the panel opened with its form out of sight"
	)
	assert before is not None and after is not None and before["y"] == after["y"], (
		f"opening the form moved the work: {before} then {after}"
	)

	page.keyboard.press("Escape")
	page.wait_for_selector(".saved-views-form", state="detached", timeout=10_000)

	# **And inside the screen on a phone** (`SR#3752`): with its right edge under the button's, the
	# panel opened 110 px off the left of every screen narrower than 384 px.
	wide = page.viewport_size

	assert wide is not None

	page.set_viewport_size({"width": 320, "height": wide["height"]})
	page.click(".saved-views-save")
	page.wait_for_selector(".saved-views-panel .saved-views-form", timeout=10_000)
	panel = page.locator(".saved-views-panel").bounding_box()

	assert panel is not None and panel["x"] >= 0 and panel["x"] + panel["width"] <= 320, (
		f"the panel opened outside a 320 px screen: {panel}"
	)

	page.keyboard.press("Escape")
	page.wait_for_selector(".saved-views-form", state="detached", timeout=10_000)

	# **And the menu of views as well**, which opens under its button by the same rule.
	page.click(".saved-views-pick")
	page.wait_for_selector(".saved-views-menu a", timeout=10_000)
	menu = page.locator(".saved-views-menu").bounding_box()

	assert menu is not None and menu["x"] >= 0 and menu["x"] + menu["width"] <= 320, (
		f"the menu of views opened outside a 320 px screen: {menu}"
	)

	page.keyboard.press("Escape")

	# **And a short one** (`SR#3942`): taller than the space under its button, the menu overflowed
	# in both places it may open, so the browser kept the first, off the left edge, and the views
	# below the fold could not be reached. The screen is made just too short for it.
	button = page.locator(".saved-views-pick").bounding_box()

	assert button is not None

	short = int(button["y"] + button["height"] + 90)
	page.set_viewport_size({"width": 320, "height": short})
	page.click(".saved-views-pick")
	page.wait_for_selector(".saved-views-menu a", timeout=10_000)
	menu = page.locator(".saved-views-menu").bounding_box()

	assert menu is not None and menu["x"] >= 0 and menu["y"] + menu["height"] <= short, (
		f"the menu of views opened outside a short screen, {short} px high: {menu}"
	)

	page.keyboard.press("Escape")
	page.set_viewport_size(wide)

	# **An arrow key applies nothing** (`SR#3751`). The select this replaced applied a view on
	# `change`, which Chromium fires for each arrow key in a closed select, so a keyboard reader
	# applied every view they passed: three presses, three addresses.
	before = page.url
	page.focus(".saved-views-pick")

	for _ in range(3):
		page.keyboard.press("ArrowDown")

	assert page.url == before, f"an arrow key moved the page: {page.url}"

	href = _chosen_view(page, "My bugs")

	# **Waited on in CSS, never by evaluating a string** (`SR#1000`): the policy this app serves
	# has no `unsafe-eval`, so `wait_for_function` is refused *intermittently* - and this view
	# is saved as a board, so the arrangement arriving is a selector rather than a predicate.
	page.wait_for_selector(".board", timeout=10_000)

	where = page.url

	# **The link's address is where following it lands** - `viewed` answers both.
	assert where.endswith(href), f"the link and the click went to two places: {href}, {where}"
	assert "q=type%3Abug" in where, f"the saved narrowing did not reach the address: {where}"
	assert "view=board" in where, f"the saved arrangement did not reach the address: {where}"
	assert "group_by=status_category" in where, f"the grouping did not reach it: {where}"

	# **And the name of the view is nowhere in it**, which is the half `SR#649` is actually
	# about: the address says what is showing, not which saved thing it came from.
	assert "my-bugs" not in where, f"the address names the view rather than what it shows: {where}"

	# **And left from the same control** (`SR#3738`, Simon's report): *None* returns to the
	# workspace's own board with nothing narrowed, which is where the view had put the reader.
	_chosen_view(page, "None")
	_until(page, lambda: "q=" not in page.url)

	assert "view=board" in page.url and "q=" not in page.url, (
		f"None did not leave the view for the plain board: {page.url}"
	)

	_until(page, lambda: page.inner_text(".saved-views-current") == "Choose")

	assert page.inner_text(".saved-views-current") == "Choose", "the button still names a view"

	# **An agenda saved on a project opens that project's agenda.** Applied at the workspace's
	# own level, as every other view is (`SR#3144`), its line would narrow the workspace's agenda,
	# which an agenda cannot be - so the place it names is where it goes, with no search line.
	_chosen_view(page, "Websites day")
	page.wait_for_url("**/projects/websites*", timeout=10_000)

	assert "q=" not in page.url, f"the place went into the address as a search: {page.url}"

	# **And the button says so** (`SR#3739`): an agenda saved on a project is showing on that
	# project's agenda, which the page's search line cannot say.
	_until(page, lambda: page.inner_text(".saved-views-current") == "Websites day")

	assert page.inner_text(".saved-views-current") == "Websites day", (
		"the button went back to Choose on the view it had just applied"
	)

	# **Left, it goes back to the workspace's agenda**: the level a view is applied at, where the
	# page is as it would be with no view (`SR#3738`).
	_chosen_view(page, "None")
	_until(page, lambda: "/projects/websites" not in page.url)

	assert "/projects/websites" not in page.url, f"None stayed on the project: {page.url}"

	# **And a read refused under a view says so** (`SR#3753`). A tab, a view, *Show everything* and
	# *None* all go through `chooseView`, which caught nothing: the refusal was an error in the
	# console, and the page said nothing. Both of its reads: an agenda saved on a project that has
	# gone, and a list's rows.
	errors: list[str] = []
	page.on("pageerror", lambda error: errors.append(str(error)))
	page.route(
		"**/v1/agenda?**",
		lambda route: route.fulfill(
			status=404,
			body=json.dumps(
				{"status": 404, "detail": "There is no project 'websites' that you can reach."}
			),
			content_type="application/problem+json",
		),
	)
	_chosen_view(page, "Websites day")
	page.wait_for_selector(".note.bad:has-text('no project')", timeout=10_000)
	page.unroute("**/v1/agenda?**")
	page.route(
		"**/v1/tasks?**",
		lambda route: route.fulfill(
			status=503,
			body=json.dumps({"status": 503, "detail": "The database was busy."}),
			content_type="application/problem+json",
		),
	)
	_chosen_view(page, "My bugs")
	page.wait_for_selector(".note.bad:has-text('database was busy')", timeout=10_000)

	assert "could not be shown" in page.inner_text(".note.bad"), page.inner_text(".note.bad")
	assert errors == [], f"the refusal escaped to the console: {errors}"


def test_a_new_page_draws_the_add_form_closed (running: typing.Any) -> None:
	"""`SR#3567`, Simon: *A new page should always load without the "more" content visible.*

	The disclosure and the kind of thing it writes were `App`'s state, and the app never reloads
	between pages, so both followed the reader onto every page after. **A page is its path**,
	which is decision `#649`'s line, and each way the path moves is asked about: a link the page
	draws, and the browser's own Back. A change of view at the same place is the same page
	arranged, so it keeps what the reader opened.

	**Each check waits for the new page first.** Between two pages there is a moment with no
	form at all, and a form that is closed cannot be told from one that is not there yet.

	**And an add keeps what was chosen** (`SR#4008`, M-14 of the cold review of 2026-09-30),
	folded in because it is what the form holds from one write to the next, as the rest is what
	it holds from one page to the next. A landed add reset every select to its first option, so
	the second item went to the Inbox, and a sub-task after it sent the Inbox beside its parent.
	"""

	opened, written, *_ = running
	page = opened("/projects?view=list")
	page.wait_for_selector(".rows li a.mark", timeout=10_000)

	def disclosed () -> bool:
		"""Say whether the add form's own fields are open, once there is a form to ask."""

		page.wait_for_selector(".adding .more", timeout=10_000)

		return bool(page.get_attribute(".adding .more", "aria-expanded") == "true")

	def open_for_a_document () -> None:
		"""Open the form and set it to write a document: the state a reader leaves behind."""

		page.click(".adding .more")
		page.wait_for_selector(".adding .kind select", timeout=10_000)
		page.select_option(".adding .kind select", "document")
		_until(page, lambda: page.inner_text(".adding button[type=submit]") == "Write")

	open_for_a_document()

	elsewhere = page.get_attribute(".rows li a.mark", "href")
	page.click(".rows li a.mark")
	page.wait_for_url(f"**{elsewhere}*", timeout=10_000)
	page.wait_for_selector(".rows li", timeout=10_000)
	_until(page, lambda: not disclosed())

	assert not disclosed(), f"moving to {elsewhere} by a link left the add form open"
	assert page.inner_text(".adding button[type=submit]") == "Add", (
		"the form closed and still writes a document, with the control that says so hidden"
	)

	open_for_a_document()
	page.click(".views a[href*='view=board']")
	page.wait_for_selector(".board", timeout=10_000)

	assert disclosed(), (
		"a change of view closed the form, and a view is the same page arranged, not another one"
	)

	# Back to the list at the same place, which is the same page, and back again to the first.
	page.go_back()
	page.wait_for_url(f"**{elsewhere}?view=list*", timeout=10_000)
	page.wait_for_selector(".rows li", timeout=10_000)

	assert disclosed(), "stepping back to another view of the same place closed the form"

	page.go_back()
	page.wait_for_url("**/projects?view=list", timeout=10_000)
	page.wait_for_selector(".rows li", timeout=10_000)
	_until(page, lambda: not disclosed())

	assert not disclosed(), "the browser's Back left the add form open on the page before"

	page.close()

	page = opened("/projects/acme")
	page.click(".adding .more")
	page.wait_for_selector(".adding .details select[name=project]", timeout=10_000)
	_until(page, lambda: page.eval_on_selector(".adding select[name=project]", "e => e.value") == "acme")

	def added (title: str, *, parent: str = "") -> dict[str, typing.Any]:
		"""Add one item from the open form, and return the body the page sent."""

		written.clear()

		if parent:
			page.fill(".adding input[name=parent]", parent)

		page.fill(".adding input[name=text]", title)
		page.press(".adding input[name=text]", "Enter")
		_until(page, lambda: any(one[:2] == ("POST", "v1/tasks") for one in written))
		_until(page, lambda: page.input_value(".adding input[name=text]") == "")

		sent: dict[str, typing.Any] = next(
			json.loads(one[2] or "{}") for one in written if one[:2] == ("POST", "v1/tasks")
		)

		return sent

	first = added("Rotate the keys")
	second = added("Renew the certificate")
	sub = added("Check the renewal", parent="42")

	assert first.get("project") == "acme", first
	assert (second.get("project"), second.get("status")) == (first.get("project"), first.get("status")), (
		f"the second add went elsewhere than the first: {first} then {second}"
	)
	assert "project" not in sub, f"a sub-task after an add sent a project beside its parent: {sub}"

	page.close()

	# **And a select drawn before its projects arrived** (`SR#4025`, L-6 (2) of the cold review of
	# 2026-09-30): moving to personal with its words held, *More* opened in the gap drew the Project
	# select with nothing in it, and that empty value was kept as what it showed. Once the words
	# arrived it showed the Inbox, untouched, and a sub-task sent that beside its parent.
	page = opened("/projects")
	held: list[typing.Any] = []

	def holding (route: typing.Any) -> None:
		"""Keep personal's words back until the test lets them through."""

		held.append(route)

	page.route(
		lambda url: url.split("?")[0].endswith("/v1/meta") and "workspace_id=personal" in url,
		holding,
	)
	page.locator("header .where select").select_option("/personal")
	_until(page, lambda: bool(held))
	page.click(".adding .more")
	page.wait_for_selector(".adding .details select[name=project]", timeout=10_000)
	held.pop().fallback()
	_until(
		page,
		lambda: page.eval_on_selector(".adding select[name=project]", "e => e.options.length") > 0,
	)

	late = added("Water the plants", parent="42")

	assert "project" not in late, f"a sub-task sent the default drawn after More opened: {late}"

	page.close()


def test_saving_a_task_keeps_an_assignee_its_roster_cannot_offer (running: typing.Any) -> None:
	"""`SR#5302`, M-14 of the cold review of 2026-11-11: a save for its title unassigned them.

	keanu has left the workspace, so the roster offers no keanu, and the select took its first
	option, *Nobody*: every save sends the assignee it shows, so it sent ``null``, the answer was
	200 and nothing said so. The select keeps keanu, chosen, and the save sends keanu back.
	"""

	opened, written, *_ = running
	page = opened("/projects")

	def assigned (route: typing.Any) -> None:
		"""Answer #42 as assigned to keanu, whom the roster does not hold; leave writes alone."""

		if route.request.method != "GET":
			route.fallback()

			return

		route.fulfill(
			status=200,
			content_type="application/json",
			body=json.dumps({**CARD, "assignee": "keanu"}),
		)

	page.route(re.compile(rf".*/v1/tasks/{CARD['ref']}(\?.*)?$"), assigned)
	page.goto(f"{OURS}/projects/{CARD['project_path']}/{CARD['ref']}")
	page.wait_for_selector(".detail button.edit", timeout=10_000)

	# **And the quick select beside the status holds them too** (`SR#5540`): it held no option at
	# all, drawn as an empty box that read neither as keanu nor as *Nobody*.
	assert page.input_value(".detail .doing label.assign:last-of-type select") == "keanu", (
		"the quick select did not hold the assignee the roster cannot offer"
	)

	page.click(".detail button.edit")
	page.wait_for_selector(".detail form.editing select[name=assignee]", timeout=10_000)

	assert page.input_value(".detail form.editing select[name=assignee]") == "keanu", (
		"the select did not hold the assignee, so saving would clear it"
	)

	written.clear()
	page.fill(".detail form.editing input[name=title]", "Fix the pagination cursor today")
	page.click(".detail form.editing button[type='submit']")
	_until(page, lambda: any(one[0] == "PATCH" for one in written))

	saved = [json.loads(one[2] or "{}") for one in written if one[0] == "PATCH"]

	assert saved and saved[0]["title"] == "Fix the pagination cursor today", saved
	assert saved[0]["assignee"] == "keanu", f"the save unassigned keanu: {saved}"


def test_an_edit_form_does_not_follow_the_reader_to_another_item (running: typing.Any) -> None:
	"""`SR#3568`: an edit form left open on one item wrote what was typed there onto the next.

	Found while fixing `SR#3567`, and it is the same mechanism: whether the edit form is open was
	`App`'s state, so it stayed open when Back stepped to another item, still holding the title
	typed for the first, and **Save** sent it to the second with that item's own version. It
	closes on a new page now, as a reload would draw it (Simon, 2026-09-24).

	**And the item left behind stays behind** (`SR#3577`, the cold review's H-1). Closing the form
	let go of the news it had stood off from, so the item being left was read again while the next
	one was, and whichever answer landed second was drawn: the item left behind, under the new
	address, with **Save** writing to it. A background read still in flight when the reader moves
	raced the same way with no form open. Both are driven here - news while the form is open, and a
	read of #9 held back until #42 has been drawn - and **Save** is pressed at the end, because what
	it writes to is the whole of the harm.

	**The harness answers every item as `CARD`**, so the second item is served by a route on this
	page alone, and the two differ where the claim needs them to: their number and their title.
	**Its change feed answers nothing**, so the news is a route of this page's too, and a tab hidden
	and brought back is what makes the page ask for it at once rather than five seconds later.
	"""

	opened, written, _refusing, _roster, _missing, reads, *_ = running
	page = opened(f"/projects/{CARD['project_path']}/{CARD['ref']}")
	#: Every read of #9 itself, and the ones being held back rather than answered.
	nines: list[str] = []
	held: list[typing.Any] = []
	holding = [False]
	#: What the change feed answers, and every time the page asked it.
	news: list[typing.Any] = [EMPTY]
	polled: list[str] = []

	def answer (route: typing.Any) -> None:
		"""Answer one read of #9 as an item of its own."""

		route.fulfill(
			status=200, content_type="application/json",
			body=json.dumps({**CARD, "ref": 9, "title": "Still going"}),
		)

	def nine (route: typing.Any) -> None:
		"""Answer #9, or hold it back, and leave every other request to the fixture."""

		asked = route.request.url.split("://", 1)[-1].split("/", 1)[-1].split("?", 1)[0]

		if asked != "v1/tasks/9":
			route.fallback()

			return

		nines.append(route.request.url)

		if holding[0]:
			held.append(route)

			return

		answer(route)

	def changes (route: typing.Any) -> None:
		"""Answer the change feed with whatever news this test has given it."""

		polled.append(route.request.url)
		route.fulfill(status=200, content_type="application/json", body=json.dumps(news[0]))

	def settled () -> None:
		"""Let the page finish what it set off: two frames, so an effect run after a paint has run."""

		page.evaluate(
			"() => new Promise((done) => requestAnimationFrame(() => setTimeout(() => "
			"requestAnimationFrame(() => setTimeout(done)))))"
		)

	def told (seq: int) -> None:
		"""Give the page one new event, and wait until it has asked for it.

		**A link event, on an item this page does not show**, because that is all H-1 needed: the page
		re-reads the open item on any link event, not knowing which end of it the reader is on.
		"""

		news[0] = {
			"items": [{"seq": seq, "item_ref": 1, "workspace_id": None, "entity_type": "link"}],
			"page": EMPTY["page"],
		}
		asked = len(polled)

		for state in ("hidden", "visible"):
			page.evaluate(
				"(state) => { Object.defineProperty(document, 'visibilityState', "
				"{ value: state, configurable: true }); "
				"document.dispatchEvent(new Event('visibilitychange')); }",
				state,
			)
			settled()

		_until(page, lambda: len(polled) > asked)
		settled()

	def showing (title: str) -> None:
		"""Wait until the open item's heading is ``title``, so the next step acts on that item."""

		_until(page, lambda: page.inner_text(".detail h2") == title)

	page.route("**/v1/tasks/9*", nine)
	page.route("**/v1/changes*", changes)
	page.click(".detail a[href$='/9']")
	showing("Still going")
	page.click(".detail button.edit")
	page.fill(".detail form.editing input[name=title]", "Typed on nine")
	told(7)
	written.clear()
	before = len(nines)

	page.go_back()
	page.wait_for_url(f"**/{CARD['ref']}*", timeout=10_000)
	_until(page, lambda: page.locator(".detail form.editing").count() == 0)
	showing(CARD["title"])
	settled()

	assert page.locator(".detail form.editing").count() == 0, (
		"the edit form opened on #9 is still open on #42 holding what was typed there, so Save "
		"would write it onto #42"
	)
	assert len(nines) == before, (
		"#9 was read again after the reader had left it, for news that arrived while its form was "
		"open - racing #42's read, so whichever landed second was drawn under #42's address"
	)

	# **The second way in: a read already in flight when the reader moves.** No form is open, and
	# #9's answer is held until #42 has been drawn, which is the order that put #9 back on screen.
	page.click(".detail a[href$='/9']")
	showing("Still going")
	holding[0] = True
	told(8)
	_until(page, lambda: len(held) == 1)

	assert len(held) == 1, "news of a link did not make the page read the open item again"

	page.go_back()
	page.wait_for_url(f"**/{CARD['ref']}*", timeout=10_000)
	showing(CARD["title"])
	settled()
	holding[0] = False
	listed = len(reads)
	answer(held.pop())
	# **What the poll reads next is the sign that its read of #9 has been dealt with**: it awaits
	# that read, then reloads what is under the item.
	_until(
		page,
		lambda: any(one.split("?")[0] in ("v1/agenda", "v1/tasks") for one in reads[listed:]),
	)
	settled()

	assert page.inner_text(".detail h2") == CARD["title"], (
		"#9's read, landing after #42 had been drawn, put #9 back on screen under #42's address"
	)

	page.click(".detail button.edit")

	assert page.input_value(".detail form.editing input[name=title]") == CARD["title"], (
		"the edit form opened again on #42 holds what was typed on #9"
	)
	assert not written, f"moving between the two items wrote something: {written}"

	page.fill(".detail form.editing input[name=title]", "Typed on forty-two")
	page.click(".detail form.editing button[type='submit']")
	_until(page, lambda: bool(written))

	assert [(method, path) for method, path, *_ in written] == [("PATCH", f"v1/tasks/{CARD['ref']}")], (
		f"Save on #42's page wrote somewhere else: {written}"
	)

	page.close()


def test_the_journal_is_a_tab_and_keeps_its_workspace (running: typing.Any) -> None:
	"""`SR#3573`, Simon: from a workspace's journal there was no way to its agenda, list or board.

	The journal page drew none of those tabs, and choosing another workspace in its dropdown
	opened that workspace's agenda. **Journal is a tab beside them now**, on a workspace's pages
	and on the journal page, where it is the one in force, and the dropdown there keeps the
	reader on a journal. **Not on a project's page**, which has no journal.
	"""

	opened, *_ = running

	def tabs (page: typing.Any) -> dict[str, tuple[str | None, str | None]]:
		"""Return each tab's name, and where it goes and whether it is the one in force."""

		page.wait_for_selector(".views a", timeout=10_000)

		return {
			(one.text_content() or "").strip(): (one.get_attribute("href"), one.get_attribute("aria-current"))
			for one in page.query_selector_all(".views a")
		}

	listing = opened("/projects?view=list")
	drawn = tabs(listing)

	assert drawn.get("journal", (None,))[0] == "/projects/-/journal", f"a workspace's tabs: {drawn}"
	assert listing.locator(".place-journal").count() == 0, "the heading kept a second way in"

	listing.close()

	narrowed = opened("/projects/subroutine?view=list")

	assert "journal" not in tabs(narrowed), "a project's tabs offer a journal it does not have"

	narrowed.close()

	page = opened("/projects/-/journal")
	drawn = tabs(page)

	assert drawn.get("journal") == ("/projects/-/journal", "true"), f"the journal's tabs: {drawn}"
	assert drawn.get("list", (None,))[0] == "/projects?view=list", f"the journal's tabs: {drawn}"
	assert [name for name, (_, current) in drawn.items() if current == "true"] == ["journal"], (
		f"the journal's page marks another tab as in force: {drawn}"
	)

	page.click(".views a[href='/projects?view=list']")
	page.wait_for_url("**/projects?view=list", timeout=10_000)
	page.wait_for_selector(".rows li", timeout=10_000)

	page.go_back()
	page.wait_for_url("**/projects/-/journal", timeout=10_000)
	page.wait_for_selector("select[aria-label='Where to look']", timeout=10_000)
	page.select_option("select[aria-label='Where to look']", "/personal")
	page.wait_for_url("**/personal/-/journal", timeout=10_000)

	page.close()

	item = opened("/projects/subroutine/ui/42")
	item.wait_for_selector(".detail .item-journal", timeout=10_000)

	assert (item.text_content(".detail .item-journal") or "").strip() == "Item journal"

	item.close()
