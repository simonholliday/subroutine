"""Tests for the quick-capture grammar, and above all for what it must *not* do.

No database fixture anywhere in this file, deliberately: :func:`parse` is a pure function
of text, a clock and a timezone, and that is what makes the preview path honest. A test
that needed a session would mean the preview could not be trusted to match the create.

The losslessness tests are the point. A grammar that occasionally invents a due date and
deletes the evidence from the title is worse than no grammar at all, so the cases that
would do that are enumerated here — each one measured, and each one having actually failed
before the sigil rules were tightened.
"""

import dataclasses
import datetime
import itertools

import hypothesis
import hypothesis.strategies
import pytest

import subroutine.domain.capture
import subroutine.domain.dates
import subroutine.domain.projects
import subroutine.domain.recurrence

#: Thursday 30 July 2026. Sunday is the 2nd of August; next Friday is the 7th.
NOW = datetime.datetime(2026, 7, 30, 14, 0, tzinfo=datetime.UTC)

LONDON = "Europe/London"


def _parse (text: str) -> subroutine.domain.capture.Capture:
	"""Parse against this file's fixed clock."""

	return subroutine.domain.capture.parse(text, now=NOW, timezone=LONDON)


def test_an_appointment_with_one_time_twice_is_explained_as_such () -> None:
	"""`SR#3149`, L-10 of the cold review of 2026-09-21: this explanation had never run.

	`SR#675` reads *from monday 9am to 5pm* as an appointment, so a phrase of that shape is
	left as written only when its pair of times cannot be used - the same time twice - and it
	has its own sentence rather than the one about a span over two timed days.
	"""

	captured = _parse("Workshop from Monday 9am to 9am")

	assert captured.unparsed == ("from Monday 9am to 9am",), captured.unparsed

	explained = subroutine.domain.capture.explain(captured.unparsed)

	assert explained is not None
	assert "an appointment on one day needs a day this understands and two different times" in (
		explained
	), explained
	assert "two days" not in explained, explained


def test_the_specifications_own_example_yields_its_five_fields () -> None:
	"""docs/design.md §6.13's worked example, and half of S2-03's done-criterion."""

	captured = _parse("Call the dentist before Sunday !3 ~15m #health")

	assert captured.title == "Call the dentist"
	assert captured.due == datetime.date(2026, 8, 2)
	assert captured.due_is_all_day
	assert captured.importance == 3
	assert captured.estimate_minutes == 15
	assert captured.tags == ("health",)


def test_a_sentence_with_no_grammar_in_it_is_left_entirely_alone () -> None:
	"""The other half: ``Email Bob re: 3pm`` must not become a due date.

	It survives because the grammar requires a keyword — there is no rule that looks at a
	bare time of day and hopes. Punctuation and capitalisation come through untouched.
	"""

	assert _parse("Email Bob re: 3pm").title == "Email Bob re: 3pm"


@pytest.mark.parametrize(
	("text", "title", "expected"),
	[
		("Ship it by friday", "Ship it", {"due": datetime.date(2026, 7, 31)}),
		("Ship it due sat", "Ship it", {"due": datetime.date(2026, 8, 1)}),
		("Ship it before next friday", "Ship it", {"due": datetime.date(2026, 8, 7)}),
		("Ship it by 2026-12-25", "Ship it", {"due": "2026-12-25"}),
		("Ship it by end_of_week", "Ship it", {"due": "end_of_week"}),
		("Ship it by now+3d", "Ship it", {"due": "now+3d"}),
		("Look at it on monday", "Look at it", {"starts_at": datetime.date(2026, 8, 3)}),
		("Look at it today", "Look at it", {"starts_at": datetime.date(2026, 7, 30)}),
		("Look at it tomorrow", "Look at it", {"starts_at": datetime.date(2026, 7, 31)}),
		("Renew it from monday", "Renew it", {"snooze": datetime.date(2026, 8, 3)}),
		("Renew it defer 2026-09-01", "Renew it", {"snooze": "2026-09-01"}),
		("Tidy up #home #admin", "Tidy up", {"tags": ("home", "admin")}),
		("Review the PR @si", "Review the PR", {"assignee": "si"}),
		("Fix the build +web", "Fix the build", {"project_key": "web"}),
		# **Read as written since `#508`.** The grammar reports what somebody typed and
		# `projects.normalize_key` decides the stored form — one copy of that rule, in
		# the service. It used to be here as well, and the two disagreed the moment the
		# rule changed.
		("Fix the build +web", "Fix the build", {"project_key": "web"}),
		("Write it up ~2h", "Write it up", {"estimate_minutes": 120}),
		("Write it up ~1h30m", "Write it up", {"estimate_minutes": 90}),
		("Deal with it !5", "Deal with it", {"importance": 5}),
	],
)
def test_every_token_in_the_published_grammar (
	text: str, title: str, expected: dict[str, object]
) -> None:
	"""docs/design.md §6.13's table, one row at a time."""

	captured = _parse(text)

	assert captured.title == title

	for field, value in expected.items():
		assert getattr(captured, field) == value, field


@pytest.mark.parametrize(
	"text",
	[
		# Each of these lost data before the sigil rules required a word boundary, a
		# leading letter on a tag, or a unit on an estimate.
		"Email bob@example.com about it",
		"Fix issue #12",
		"Invite ~5 people to the review",
		"C++ refactor",
		"Costs 1+1 pounds",
		"Read chapter 3.1",
		"Buy milk ~soon",
		"Ask about the C# port",
		"Reply to it!",
		"Rate it 4/5",
		# A keyword with nothing the vocabulary recognises after it stays whole.
		"Finish before the meeting",
		"Call them on the phone",
		"Take it from the top",
		"Due diligence on the contract",
	],
)
def test_text_that_does_not_parse_is_returned_verbatim (text: str) -> None:
	"""Rule 1, on every input that has ever broken it.

	The failure mode this forbids is not "the grammar missed something" — it is a task
	created with a wrong date *and* a title with the evidence deleted, which nobody can
	diagnose after the fact.
	"""

	assert _parse(text).title == text


def test_a_repeat_is_read_off_the_line_and_leaves_the_title (  ) -> None:
	"""``every …`` is parsed since `#94`, and the words go because a field was set.

	**This test used to assert the opposite** — that the phrase was reserved and left in the
	title — and the reservation was never about the words: it stopped ``every monday`` being
	read as a planned day while the rule could not be stored. Now that it can, §6.13's rule
	applies the other way round: a word may vanish exactly when a field was set, and one was.

	The span is still claimed *first*, and that is unchanged and still load-bearing: ``on`` and
	``monday`` both belong to the date grammar, so anything reading the line before this would
	take half a repeat and set a date from it.
	"""

	captured = _parse("Water the plants every monday")

	assert captured.title == "Water the plants"
	assert captured.recurrence == "FREQ=WEEKLY;BYDAY=MO"
	assert captured.recurrence_text == "every monday"
	assert captured.starts_at is None
	assert captured.unparsed == ()


def test_the_preview_quotes_the_recurrence_a_person_actually_wrote () -> None:
	"""`#206`. It quoted a fragment, on the one surface whose job is confirming their words.

	``every\\s+\\S+`` stopped at the first token, so "Water plants every 2 days" reported
	*"Left as written: every 2"* — a sentence about what somebody typed that misquotes them.
	The title was always right; the report of it was not, which is the half §6.13 rule 1
	cannot check for itself because the words are all still there.

	A count and ``other`` are the two things that come between ``every`` and its unit, so they
	are what the pattern has to reach past before it can quote anything.

	**Every line here is one the grammar still cannot read** — `#94` made the readable ones a
	rule, so quoting them back is no longer the question asked of them. What survives is the
	obligation for the rest: the words stay, and they are quoted whole.
	"""

	for line, phrase in (
		("Review the budget every fortnight", "every fortnight"),
		("Water plants every sausages", "every sausages"),
		("Bins out every 0 days", "every 0 days"),
	):
		captured = _parse(line)

		assert captured.title == line, "rule 1: the words are untouched either way"
		assert captured.unparsed == (phrase,), f"{line!r} was quoted back as {captured.unparsed}"

		explained = subroutine.domain.capture.explain(captured.unparsed)

		assert explained is not None
		assert phrase in explained

	# And a word that merely starts with "every" is not a recurrence at all.
	assert _parse("Ask everyone about it").unparsed == ()


def test_a_date_word_inside_another_word_is_not_a_date_word () -> None:
	"""`#929`. ``\\b`` is not "a word starts here", and ``_DATED`` was the one pattern using it.

	**Both edges were wrong and each loses a word**, which is §6.13 rule 1's forbidden outcome:

	- at the front it matched *inside* a hyphenated word, so ``add-on`` gave up its ``on`` and
	  the task was filed as ``Ship the add-``;
	- at the back it matched before an apostrophe, so ``by tomorrow's deadline`` filed
	  ``Ship it 's deadline``.

	The second is the defect this module already records as the reason ``_BARE_DAY`` is
	anchored — written down, and fixed in one pattern of the two it was true of.
	"""

	for line in (
		"Ship the add-on tomorrow",
		"Fix the stand-by wednesday",
		"Review the sign-on flow on monday",
		"Ship it by tomorrow's deadline",
	):
		captured = _parse(line)

		# Rule 1 is about *words*, so the assertion is about words rather than about the
		# whole title: `on monday` above is a real date and correctly leaves the title.
		for word in ("add-on", "stand-by", "sign-on", "tomorrow's"):
			if word in line:
				assert word in captured.title, f"{line!r} lost {word!r}, filing {captured.title!r}"

	# Falsifying the fix must not cost the dates that made it worth having, so the ordinary
	# forms are asserted here rather than trusted to another test. `on` plans a day and `by`
	# sets a deadline, which is why the two are read off different fields.
	assert _parse("Call the dentist on monday").starts_at is not None
	assert _parse("Pay the rent by 2026-08-19.").due is not None


def test_a_time_given_back_is_not_reported_as_a_failed_repeat () -> None:
	"""`#929`. Three things reach ``unparsed`` and ``explain`` sorted them into two.

	A ``+`` nobody could parse, a repeat phrased in a way the grammar does not know, **and a
	time this module read and deliberately gave back** — the third being reported as the
	second. So ``Email Carrie-Anne re: 3pm``, which is ``explain capture``'s own worked example
	and whose documented point is that none of it is grammar, answered *"not a repeat this
	understands"*.
	"""

	timed = _parse("Email Carrie-Anne re: 3pm")

	assert timed.title == "Email Carrie-Anne re: 3pm", "rule 1: the words are untouched"
	assert timed.unparsed == ("3pm",)

	about_a_time = subroutine.domain.capture.explain(timed.unparsed)

	assert about_a_time is not None
	assert "repeat" not in about_a_time, about_a_time
	assert "at" in about_a_time

	# The other half: a real repeat attempt must still be told it is one, or this is simply a
	# check that the sentence stopped being said.
	about_a_repeat = subroutine.domain.capture.explain(
		_parse("Water plants every fortnight").unparsed
	)

	assert about_a_repeat is not None
	assert "not a repeat this understands" in about_a_repeat


def test_a_repeat_that_cannot_be_read_does_not_swallow_the_field_after_it () -> None:
	"""`#2490`, from a real refusal an agent met filing work on another machine.

	An unread repeat reserves its whole phrase, and the phrase's optional tail took any next
	word — so ``every grid on the page +superconductor`` held the project inside a span no rule
	could read. The task was filed into no project, and only a parent in that project made it
	a refusal at all, which then blamed the parent. Every sigil, because the tail's ``\\S+`` took
	any of them.
	"""

	for field, expected in (
		("+superconductor", ("project_key", "superconductor")),
		("#stage", ("tags", ("stage",))),
		("@oli", ("assignee", "oli")),
		("~2h", ("estimate_minutes", 120)),
		("!3", ("importance", 3)),
	):
		captured = _parse(f"Cue a variant on every grid on the page {field}")
		name, value = expected

		assert getattr(captured, name) == value, f"{field} was swallowed: {captured}"
		assert captured.unparsed == ("every grid on the page",), captured.unparsed
		assert field not in captured.title, captured.title

	# The reporter's own line, whole, with the priority after the project.
	line = _parse(
		"Scenes: a row in the bar that cues the same variant on every grid on the page "
		"+superconductor !3/3"
	)

	assert line.project_key == "superconductor"
	assert (line.importance, line.urgency) == (3, 3)


def test_a_repeat_that_can_be_read_still_takes_its_qualifier_and_leaves_the_project () -> None:
	"""`#2490`'s other half: stopping at a sigil must not cost a qualifier the grammar reads."""

	captured = _parse("Pay the rent every month on the last friday +home")

	assert captured.recurrence is not None
	assert captured.recurrence_text == "every month on the last friday"
	assert captured.project_key == "home"


def test_every_sigil_a_line_can_carry_is_one_a_phrase_stops_at () -> None:
	"""`#2490`. ``SIGILS`` is named once and each field's pattern spells its own character.

	So a sixth field added with a new sigil and not added to the set would be swallowed by a
	repeat again, silently. Read off the compiled patterns rather than listed here, which would
	be a third copy.
	"""

	started = [
		pattern.pattern[len(subroutine.domain.capture._STARTS_A_WORD):]
		for pattern in (
			subroutine.domain.capture._TAG,
			subroutine.domain.capture._ASSIGNEE,
			subroutine.domain.capture._IMPORTANCE,
			subroutine.domain.capture._ESTIMATE,
			subroutine.domain.capture._PROJECT,
		)
	]

	assert "".join(sorted(one.lstrip("\\")[0] for one in started)) == "".join(
		sorted(subroutine.domain.capture.SIGILS)
	)


def test_a_project_name_the_grammar_cannot_read_is_reported (  ) -> None:
	"""`SR#778`, Simon 2026-08-10, reading a title in the browser.

	The same mistake had three different answers, and the best and worst were next to each
	other. Measured on a disposable instance before this was written:

	| typed | what happened |
	| --- | --- |
	| `+inbox` — exists | consumed and filed there |
	| `+nosuchproject` — a key shape, no such project | **refused by name**, listing the real ones |
	| `+subroutine/UI` — not a key shape at all | **silently left in the title**, filed at the default |

	`_PROJECT` could not read past the slash, so the token was ordinary prose and nothing
	noticed that a `+` went unclaimed. **Eight items were filed into the wrong project
	believing otherwise**, and the titles carried the junk until somebody read a list.

	§6.13 rule 1 is *the words stay and the caller is told*; this was the half without the
	telling.

	**The original example is now read in full** (decision `#957` made a slash an address), so
	the shape here is an underscore, which is in no key and will not become one — the point
	being the rule rather than the character. That the worked example moved is what this test
	is *for*: the next widening leaves a different unreadable name behind, and the report has
	to keep finding it.
	"""

	captured = _parse("Fix the header +web_sales")

	assert captured.title == "Fix the header +web_sales", "rule 1: the words are untouched"
	assert captured.project_key is None, "an unreadable name must not be guessed at"
	assert captured.unparsed == ("+web_sales",)

	explained = subroutine.domain.capture.explain(captured.unparsed)

	assert explained is not None and "+web_sales" in explained
	assert "project" in explained, "the sentence does not say what kind of thing was not read"

	# **An address is read now, and reported by nothing.** The row above this one in the table
	# is what changed; falsifying `_PROJECT` back to a single key fails here.
	address = _parse("Fix the header +subroutine/ui")

	assert address.project_key == "subroutine/ui"
	assert address.unparsed == ()
	assert address.title == "Fix the header"

	# **A name the rules did read is not reported**, or every capture would carry a complaint.
	assert _parse("Fix the header +web").unparsed == ()

	# **Both kinds at once get both reasons**, which is why the sentence is built per kind
	# rather than being one string with one ending.
	#
	# **The repeat is last on the line and that is required since `#1408`**: an unreadable
	# repeat is reported only where nothing unclaimed follows it, and an unreadable `+name`
	# is itself unclaimed. Written the other way round — `every fortnight +a_b` — this line
	# now says only the project half, correctly.
	both = subroutine.domain.capture.explain(_parse("Bins out +a_b every fortnight").unparsed)

	assert both is not None
	assert "repeat" in both and "project" in both


def test_a_plus_inside_a_word_is_not_a_project_name () -> None:
	r"""The bound on `SR#778`, without which the fix is *complain about every plus sign*.

	**Safe by construction rather than by an exclusion list**: `_STARTS_A_WORD` is
	`(?<![^\s])`, so a `+` has to begin a word, and a bare one between spaces has no `\S`
	after it to match. That is the whole guard, and these are the cases it has to survive.
	"""

	for line in ("C++ is fine", "maths a+b holds", "one plus one is 1 + 1", "a trailing plus +"):
		captured = _parse(line)

		assert captured.unparsed == (), f"{line!r} was reported as a project name"
		assert captured.title == line, f"{line!r} lost a word"


@pytest.mark.parametrize(
	"line",
	[
		"Call +44 7911 123456",
		"Buy a +1 adapter",
		"Order +2 more chairs",
		"Ring mum +447911123456 tomorrow",
	],
)
def test_a_number_after_a_plus_is_not_a_project_name (line: str) -> None:
	"""`SR#790`, found reviewing `SR#778` — the fix for silence over-fired into noise.

	The pattern was `\\+\\S+`, so every `+` beginning a word was reported *with a sentence about
	project names*: **"Call +44 7911 123456"** was answered with *a project is named like
	'+web'*. The item is filed correctly and the words stay in the title either way, so nothing
	was lost but the sentence — and a sentence that misdescribes what happened is the failure
	§6.13 rule 1 exists to prevent, arriving from the side meant to fix it.

	A phone number in a to-do list is not an exotic input, and this was silent before `SR#778`.
	"""

	captured = _parse(line)
	number = next(word for word in line.split() if word.startswith("+"))

	assert captured.unparsed == (), f"{line!r} was explained as a broken project name"

	# **The number, not the whole line.** *"Ring mum … tomorrow"* legitimately loses its date to
	# the grammar, and asserting on the whole string made this test about date parsing — which
	# it is not, and which is already covered.
	assert number in captured.title, f"{line!r} lost the number itself"
	assert captured.project_key is None, "a number was read as a project"


def test_what_can_be_reported_is_what_could_have_been_a_key () -> None:
	"""`SR#790`. The bound is derived from the key rule rather than from the noise it removes.

	**A project key begins with a letter** — `projects.KEY_PATTERN` is `[a-z][a-z0-9]*…` and
	input is case-folded by `normalize_key` before it is checked — so a `+` carrying anything
	else was never an attempt at one, and reporting it explains a mistake nobody made.

	Written as an agreement between the two rules rather than as a list of characters, so a
	`KEY_PATTERN` that one day admitted something else fails here rather than making the report
	quietly narrower than the thing it describes.

	The broken tail is an underscore rather than the slash it was until `#957`, which made a
	slash the separator between keys and so made `+ax/y` a perfectly good address.
	"""

	shape = subroutine.domain.projects.KEY_PATTERN
	folded = subroutine.domain.projects.normalize_key

	for first in ("a", "z", "A", "Z"):
		assert shape.match(folded(first)), f"{first!r} no longer begins a key"
		assert _parse(f"Fix it +{first}x_y").unparsed == (f"+{first}x_y",), (
			f"a key could begin with {first!r} and a broken one starting with it is not reported"
		)

	for first in ("0", "9"):
		assert not shape.match(folded(first)), f"{first!r} now begins a key"
		assert _parse(f"Fix it +{first}x_y").unparsed == (), (
			f"no key can begin with {first!r}, so a +{first}… is not a project somebody mistyped"
		)


def test_a_recurring_phrase_does_not_swallow_a_real_date () -> None:
	"""Claiming the recurrence span must not cost the deadline beside it.

	**Sharper since `#94` widened the pattern**, because it is now greedy on purpose: it has
	to reach past ``on the 30th`` so the date grammar cannot take half a repeat, and a pattern
	that reaches too far takes a deadline that was never part of one.
	"""

	captured = _parse("Water the plants every monday by friday")

	assert captured.due == datetime.date(2026, 7, 31)
	assert captured.recurrence == "FREQ=WEEKLY;BYDAY=MO"
	assert captured.title == "Water the plants"


def test_a_weekday_today_means_today () -> None:
	""""By Thursday" said on a Thursday is today — the other reading makes it unsayable."""

	assert _parse("Ship it by thursday").due == datetime.date(2026, 7, 30)


def test_the_first_value_for_a_field_wins () -> None:
	"""Two deadlines in one line is a typo, and the later one does not silently replace."""

	captured = _parse("Ship it by friday by monday")

	assert captured.due == datetime.date(2026, 7, 31)


def test_everything_at_once () -> None:
	"""The whole grammar in one line, which is how it will actually be used."""

	captured = _parse("Ship the release by next friday +web @si ~2h #release #urgent !4")

	assert captured.title == "Ship the release"
	assert captured.due == datetime.date(2026, 8, 7)
	assert captured.project_key == "web"
	assert captured.assignee == "si"
	assert captured.estimate_minutes == 120
	assert captured.tags == ("release", "urgent")
	assert captured.importance == 4


def test_a_deadline_and_a_defer_can_both_be_given () -> None:
	"""Different keywords, different fields, no interference."""

	captured = _parse("Renew the passport from 2026-09-01 due 2026-10-01")

	assert captured.title == "Renew the passport"
	assert captured.snooze == "2026-09-01"
	assert captured.due == "2026-10-01"


def test_whitespace_left_by_a_removal_is_closed_up () -> None:
	"""Removing a token from the middle must not leave a double space behind."""

	assert _parse("Call   the  dentist #health today").title == "Call the dentist"


def test_a_line_that_is_only_grammar_leaves_an_empty_title () -> None:
	"""Refusing it is the service layer's job — `text.require` already says so.

	Parsing returns what it found, including nothing. Deciding that a task needs a title
	belongs where every other title is checked, not in two places that could disagree.
	"""

	assert _parse("#health !3").title == ""


@hypothesis.given(
	hypothesis.strategies.lists(
		hypothesis.strategies.text(
			alphabet=hypothesis.strategies.characters(
				min_codepoint=97, max_codepoint=122
			),
			min_size=1,
			max_size=8,
		),
		min_size=1,
		max_size=12,
	)
)
def test_ordinary_words_always_survive_intact (words: list[str]) -> None:
	"""Text built only of lower-case words comes back unchanged, unless it *is* grammar.

	The generated alphabet cannot produce a sigil, so the only way a word disappears is by
	being a date keyword — which is a real behaviour, not a bug, so those runs are skipped
	rather than asserted against.
	"""

	vocabulary = (
		set(subroutine.domain.dates.WEEKDAYS)
		| set(subroutine.domain.dates.KEYWORDS)
		| set(subroutine.domain.capture.BARE_PLANNED_WORDS)
		| set(subroutine.domain.capture.DEADLINE_WORDS)
		| set(subroutine.domain.capture.PLANNED_WORDS)
		| set(subroutine.domain.capture.DEFER_WORDS)
		| {"next", "every"}
	)

	hypothesis.assume(not vocabulary & set(words))

	text = " ".join(words)

	assert _parse(text).title == text


#: Realistic task lines, and the fragments that have broken this grammar before. The
#: cartesian product of these is what the invariants below run against.
_VERBS = ("Call", "Email", "Review", "Fix", "Buy", "Read", "Ask", "Book", "Renew", "Pay")
_NOUNS = (
	"the dentist", "Bob", "the report", "issue 12", "the C# port", "milk",
	"chapter 3.1", "the C++ build", "the invoice", "4/5 stars", "1+1 pounds",
)
_TAILS = (
	"", "!", "?", " re: 3pm", " -- urgent", " (again)", ", then relax",
	" before the meeting", " on the phone", " from the top", " every day",
	" at ~5 people", " for @home use", " #1 priority", " due diligence",
	" tomorrow's party", " today's news", " tomorrow-ish", " by hand", " on time",
	" #tag, and more", " @bob, and Sue", " !3, not !4", " ~2h, then rest",
	" every monday and thursday", " on the 1st and 15th of every month",
)


#: Punctuation that closes a clause, which a cut may leave against the word before it. Not the
#: apostrophe, deliberately — a possessive torn in half is what the invariant below is for.
_CLAUSE_PUNCTUATION = ",.;:!?"


def _mangled (text: str, title: str) -> list[str]:
	"""Return the words of `title` that no word of `text` could have become.

	**A function rather than a loop inside the invariant, so the check can be handed a defect
	through its own entry point** — the parse it guards no longer produces one, and a guard
	whose only exercise is the code being green says nothing about whether it can fire.
	"""

	original = {word.strip(_CLAUSE_PUNCTUATION) for word in _words(text)}

	return [word for word in _words(title) if word.strip(_CLAUSE_PUNCTUATION) not in original]


def _words (text: str) -> list[str]:
	"""Split on whitespace the way the title is normalised."""

	import re

	return re.sub(r"\s+", " ", text).strip().split()


def _generated () -> list[str]:
	"""Return every combination of the fragments above."""

	import itertools

	return [f"{verb} {noun}{tail}" for verb, noun, tail in itertools.product(_VERBS, _NOUNS, _TAILS)]


def test_a_weekday_confirming_a_date_reads_the_date_and_every_weekday_is_checked () -> None:
	"""`SR#2116`. The weekday won, the date was never consumed, and the row was dated a week early.

	`add "Ewa music testing on Friday 18th September, 18:00 til 22:00"` stored **11 September**
	— also a Friday — and left `18th September` sitting in the title. So the row named one day,
	the title named another, and the echo confirmed a successful parse. `SR#379`'s shape:
	plausible, complete, wrong. It needed *both* a weekday and a date in one phrase, which is
	why it survived — every example anybody had written down used one or the other.

	**The date decides and the weekday confirms it**, which is what the two words mean together
	in English. Driven over all seven weekday names against a known date rather than the one
	that was reported, because the defect was invisible precisely where the two agreed.
	"""

	# 2026-09-18 is a Friday, and NOW is well before it.
	target = datetime.date(2026, 9, 18)

	assert target.weekday() == 4, "the fixture no longer names the day this test is about"

	names = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
	offenders = []

	for at, name in enumerate(names):
		captured = _parse(f"Ewa music testing on {name} 18th September")

		if at == target.weekday():
			# **Agreeing: the date is used and the whole phrase leaves the title.** §6.13
			# rule 1's corollary is the half this defect broke — a field may only be set from
			# a word that vanished — so the month name surviving is the tell, not the date.
			if captured.starts_at != target or "September" in captured.title:
				offenders.append((name, captured.starts_at, captured.title))

		# **Disagreeing: nothing is used and every word stays.** Choosing a half would be the
		# confident wrong answer this replaced, and the grammar cannot know which was meant.
		elif captured.starts_at is not None or "September" not in captured.title:
			offenders.append((name, captured.starts_at, captured.title))

	assert offenders == [], f"a weekday and a date disagreed about the day: {offenders}"


def test_a_day_the_grammar_read_two_ways_is_reported_rather_than_guessed () -> None:
	"""`SR#2116` and `SR#778`: read and not used means said out loud.

	The original complaint was not only the wrong date — it was that **nothing anywhere said
	`18th September` had been read and discarded**. The times in the same line *were* reported,
	so the one thing that went wrong was the one thing that stayed quiet.

	**And the sentence has to name the right cause.** Everything that was neither a project nor
	a repeat used to be described as a time and told how to write one, which is a refusal
	explaining something the reader did not do — the same mistake this module already records
	having made about repeats, one token along.
	"""

	captured = _parse("Meet on Monday 18th September")

	assert captured.starts_at is None, "a contradiction was resolved into a date after all"
	assert "Monday 18th September" in captured.unparsed, (
		f"the phrase was dropped in silence, which is the half of `SR#2116` that made the "
		f"wrong date impossible to notice: {captured.unparsed}"
	)

	said = subroutine.domain.capture.explain(captured.unparsed)

	assert said is not None
	assert "name different days" in said, f"the reason is not stated: {said}"

	# **Not the advice for a time**, which is what it used to get. `at 2pm` answers a question
	# nobody asked here, and a refusal asserting a cause it has not established is the defect
	# this file names twice already.
	assert "at 2pm" not in said, f"a contradicted date was explained as a mistyped time: {said}"

	# **The three older buckets keep their own sentences**, which is what says the new one
	# narrowed rather than swallowed them.
	assert "at 2pm" in (subroutine.domain.capture.explain(("3pm",)) or "")
	assert "not a repeat" in (subroutine.domain.capture.explain(("every fortnight",)) or "")
	assert "named like" in (subroutine.domain.capture.explain(("+web_sales",)) or "")


def test_a_weekday_and_a_date_do_not_break_either_written_on_its_own () -> None:
	"""`SR#2116`'s neighbours, because the fix moves a regex alternation.

	Both compound forms had to go **above** the bare weekday to be reachable at all — Python
	takes the first alternative that matches and every one of these begins the same way — so
	the risk is that the longer reading now swallows something it should not.
	"""

	# The forms the item recorded as already correct, which must stay correct. `NOW` is
	# Thursday 2026-07-30, so the soonest Friday is the 31st and *next* Friday is a week past
	# it — the pair `day_named` exists to keep apart.
	assert _parse("Call the dentist on Friday").starts_at == datetime.date(2026, 7, 31)
	assert _parse("Ship it by 18 September").due == datetime.date(2026, 9, 18)
	assert _parse("Party on September 18th").starts_at == datetime.date(2026, 9, 18)
	assert _parse("Ship it by next friday").due == datetime.date(2026, 8, 7)

	# Both orders of the compound, and a comma after the day name.
	assert _parse("Party on Friday September 18th").starts_at == datetime.date(2026, 9, 18)
	assert _parse("Party on Friday, 18th September").starts_at == datetime.date(2026, 9, 18)

	# A time still attaches to the day the compound resolved.
	timed = _parse("Ewa music testing on Friday 18th September at 18:00")

	assert timed.starts_at == datetime.datetime(2026, 9, 18, 18, 0), timed.starts_at
	assert timed.unparsed == (), timed.unparsed


def test_a_title_never_contains_a_word_the_input_did_not () -> None:
	"""The invariant that would have caught the possessive bug, on 2,530 generated lines.

	``tomorrow's party`` used to yield a title of ``'s party``: ``\\b`` sits between ``w``
	and ``'``, so the match tore the word in half. The losslessness table did not catch it
	because none of its fourteen strings had a possessive, and the earlier property test did
	not either, because its invariant was "a word may only vanish if a field was set" — and
	here one was.

	This states the other half: **a word may not appear in the title unless the input had
	it**. Any parse that cuts a word produces a fragment the input never contained.

	**Clause punctuation is stripped from both edges before comparing, and that is a widening
	made deliberately** (`SR#2245`, `SR#2261`, `SR#2262`). Closing up a cut may now leave the
	sentence's own comma against the word before it — `Call the dentist #tag, and more` has a
	title of `Call the dentist, and more`, where the input's whitespace-delimited words were
	`dentist` and `#tag,`. Nothing was cut and no character was invented; a word simply
	acquired a neighbour it was already next to.

	**It keeps its teeth, and that is measured rather than argued** — by
	``test_the_word_check_still_catches_the_possessive_it_was_written_for`` below, which hands
	``_mangled`` the historical pair directly. It has to be done that way: no one-line
	mutation of ``capture.py`` reproduces the old output any more, because the anchors now
	overlap with ``_nothing_follows``, so the corpus cannot reach that defect *through the
	code*. Driving the check itself is what is left, and it is the half that could rot.
	"""

	offenders: list[tuple[str, str, str]] = []

	for text in _generated():
		captured = _parse(text)

		offenders.extend((text, captured.title, word) for word in _mangled(text, captured.title))

	assert offenders == [], f"{len(offenders)} mangled titles, first: {offenders[:3]}"


def test_the_word_check_still_catches_the_possessive_it_was_written_for () -> None:
	"""The widening above has to keep the teeth it was widened from.

	``\\b`` sits between ``w`` and ``'``, so ``tomorrow's party`` was torn in half and the
	title kept the ``'s``. Stripping clause punctuation before comparing (`SR#2245`,
	`SR#2261`, `SR#2262`) must not make that fragment acceptable — and it does not, because
	the apostrophe is deliberately not in ``_CLAUSE_PUNCTUATION``.
	"""

	assert _mangled("Buy milk tomorrow's party", "Buy milk 's party") == ["'s"]

	# The three shapes the widening was *for*, each of which the check must now accept: a cut
	# in the middle, a sigil's sentence punctuation, and a cut that reached an end.
	assert _mangled("Ship it by friday, then rest", "Ship it, then rest") == []
	assert _mangled("Note the #hashtag. Then move on", "Note the. Then move on") == []
	assert _mangled("Buy milk, tomorrow", "Buy milk") == []

	# And it is not vacuous in the other direction: an invented word is still reported.
	assert _mangled("Buy milk", "Buy bread") == ["bread"]


def test_a_word_vanishes_only_when_something_was_parsed () -> None:
	"""The complementary invariant: nothing is dropped silently.

	If no field was set, the title must be the input with only its whitespace normalised.
	"""

	offenders = []

	for text in _generated():
		captured = _parse(text)

		parsed_anything = any(
			(
				captured.due,
				captured.starts_at,
				captured.snooze,
				captured.importance,
				captured.urgency,
				captured.estimate_minutes,
				captured.tags,
				captured.assignee,
				captured.project_key,
				captured.recurrence,
				captured.ends_at,
			)
		)

		if not parsed_anything and _words(captured.title) != _words(text):
			offenders.append((text, captured.title))

	assert offenders == [], f"{len(offenders)} silent losses, first: {offenders[:3]}"


@pytest.mark.parametrize(
	("text", "title", "expected"),
	[
		# Trailing punctuation belongs to the sentence, not to the value beside it — so it is
		# absent from the value **and present in the title**. The second half is `SR#2261`:
		# these five read `Note the then move on` until 2026-09-08, which kept the comma out
		# of the tag by deleting it from the sentence as well.
		("Note the #hashtag, then move on", "Note the, then move on", {"tags": ("hashtag",)}),
		("Ping @bob, then talk", "Ping, then talk", {"assignee": "bob"}),
		("Write it up ~2h, then rest", "Write it up, then rest", {"estimate_minutes": 120}),
		("Fix the build +web, please", "Fix the build, please", {"project_key": "web"}),
		# …which also restores first-wins for importance: `!3,` used to fail to match at
		# all, letting the later `!4` win.
		("Set it to !3, not !4", "Set it to, not !4", {"importance": 3}),
		# A full stop, because losing one is worse than losing a comma: it takes a sentence
		# boundary with it and strands the capital that followed.
		("Note the #hashtag. Then move on", "Note the. Then move on", {"tags": ("hashtag",)}),
		# `#a #b #a` is one person typing quickly, not three tags.
		("Tag it #a #b #a", "Tag it", {"tags": ("a", "b")}),
	],
)
def test_punctuation_beside_a_sigil_is_not_part_of_its_value (
	text: str, title: str, expected: dict[str, object]
) -> None:
	"""``#hashtag,`` created a tag named "hashtag," — permanent litter, since tags auto-create.

	**Both halves of "not part of its value", because the first shipped without the second.**
	The trailing class was written *inside* the match, so every call site claimed it along
	with the token — correct about the tag and wrong about the sentence. It is a lookahead
	now (``_FOLLOWED``), which is why no call site had to be told.
	"""

	captured = _parse(text)

	assert captured.title == title

	for field, value in expected.items():
		assert getattr(captured, field) == value, field


@pytest.mark.parametrize(
	("text", "title"),
	[
		# `SR#2245` — a cut in the middle of a sentence. The space that separated what is
		# left from the phrase now has nothing on its far side, so it goes with the phrase.
		("Ship it by 18 September, then rest", "Ship it, then rest"),
		("Ship it by friday, then rest", "Ship it, then rest"),
		("Ship it by friday. Then rest", "Ship it. Then rest"),
		("Ship it by friday; then rest", "Ship it; then rest"),
		("Note the #hashtag: then move on", "Note the: then move on"),

		# `SR#2262` — a cut that reached an end of the line. The comma that joined the two
		# halves is the one holding nothing now, so it goes instead.
		("Buy milk, tomorrow", "Buy milk"),
		("Call the dentist, by friday", "Call the dentist"),
		("Ring mum, #home", "Ring mum"),
		("Draft the memo, ~2h", "Draft the memo"),
		("Water the plants, every tuesday", "Water the plants"),
		("by friday, ship it", "ship it"),
		("Ship it, then rest, by friday", "Ship it, then rest"),

		# A full stop the sentence still needs survives the comma being taken. Asked at the
		# seam rather than of the finished title, which is the whole reason this is not
		# `Buy milk,.`
		("Buy milk, tomorrow.", "Buy milk"),

		# **Nothing was read at that end, so nothing is tidied** — §6.13's rule that the
		# grammar does not touch what it did not read. Each of these would come out
		# differently under a blanket `\\s+([,.;:!?])` substitution on the title, which is the
		# one-line fix `SR#2245` recorded and declined.
		("Buy milk,", "Buy milk,"),
		("Ship it by friday , then rest", "Ship it , then rest"),
		("Fix issue #12, then rest", "Fix issue #12, then rest"),
		("Ship it (by friday), then rest", "Ship it (by friday), then rest"),
	],
)
def test_closing_a_cut_leaves_the_sentence_punctuated_as_it_was_written (
	text: str, title: str
) -> None:
	"""Three defects with one rule between them: a separator with nothing on one side is not one.

	Quick capture's whole promise is that what you typed comes back recognisable, so these are
	small and they are on the signature feature. **Neither generated-input invariant could see
	any of them**: one asks whether a word vanished without a field being set, the other
	whether a word appeared that the input did not have, and ``_words`` splits on whitespace —
	so a comma is attached to its neighbour either way and both invariants held throughout.
	"""

	assert _parse(text).title == title


@pytest.mark.parametrize(
	("text", "title", "tags"),
	[
		# All digits: a reference, so it stays in the title for the mention index (§6.15).
		("Fix issue #12", "Fix issue #12", ()),
		("Fix #12 and #13", "Fix #12 and #13", ()),
		# The cost of the rule, stated rather than hidden: somebody wanting a tag for IEEE
		# 802.11 cannot have `#80211`, because that is how item 80211 is written. `#wifi`,
		# or `#ieee-80211`. There is no way to have both and keep them apart.
		("Read the #80211 spec", "Read the #80211 spec", ()),
		# Not all digits: an ordinary tag, even when it starts with one. These were refused
		# outright while the rule was "a tag begins with a letter", and refused *silently* —
		# the text stayed in the title and no tag was made.
		("Print the bracket #3d-printing", "Print the bracket", ("3d-printing",)),
		("Turn on #2fa", "Turn on", ("2fa",)),
		# Both in one line, each read as what it is.
		("Fix #12 for #2fa", "Fix #12 for", ("2fa",)),
	],
)
def test_a_hash_is_a_tag_unless_it_is_entirely_digits (
	text: str, title: str, tags: tuple[str, ...]
) -> None:
	"""``#`` means two things, and this is the whole of what separates them.

	A tag and a reference share the sigil (§6.13, §6.15). The rule is that a reference is
	*all* digits and a tag is anything else — not "a tag starts with a letter", which is
	stronger than it needs to be and loses ``#3d-printing`` to no purpose.
	"""

	captured = _parse(text)

	assert captured.title == title
	assert captured.tags == tags


@pytest.mark.parametrize(
	("text", "left", "said"),
	[
		("Ship it #ops,web", "#ops,web", "Use a hyphen - 'ops-web' rather than 'ops,web'"),
		(f"Tidy the shed #{'a' * 129}", f"#{'a' * 129}", "a tag is limited to 128 characters"),
	],
	ids=["a-comma", "too-long"],
)
def test_a_tag_that_cannot_be_made_stays_in_the_title_and_says_why (
	text: str, left: str, said: str
) -> None:
	"""`SR#3933`: ``Ship it #ops,web`` was refused whole when it was filed, where this grammar's
	rule is that a token it cannot use stays in the title and is reported. The note gives the
	tag rule's own reason.
	"""

	captured = _parse(text)

	assert captured.title == text
	assert captured.tags == ()
	assert captured.unparsed == (left,)
	assert said in (subroutine.domain.capture.explain(captured.unparsed) or "")


@pytest.mark.parametrize(
	("text", "planned"),
	[
		# Last token: a plan.
		("Buy milk tomorrow", datetime.date(2026, 7, 31)),
		("Buy milk today", datetime.date(2026, 7, 30)),
		("Buy milk tomorrow.", datetime.date(2026, 7, 31)),
		# Last *once the sigils are gone*: still a plan. Refined 2026-07-29 after the API
		# work found `Renew the domain tomorrow !4` keeping the word and setting no date.
		("Buy milk tomorrow !3", datetime.date(2026, 7, 31)),
		("Buy milk tomorrow #shopping", datetime.date(2026, 7, 31)),
		("Buy milk tomorrow ~20m @alice !2", datetime.date(2026, 7, 31)),
		("Buy milk !3 tomorrow", datetime.date(2026, 7, 31)),
		# Anywhere else: prose.
		("Remember what happened today, then write it up", None),
		("Ask about tomorrow-ish plans", None),
		("Buy a present for tomorrow's party", None),
		("Today I will rest", None),
		("Buy milk tomorrow and bread", None),
	],
)
def test_a_bare_day_plans_only_at_the_end_of_the_line (
	text: str, planned: datetime.date | None
) -> None:
	"""Settled 2026-07-29: bare ``today``/``tomorrow`` plan only as the final token.

	Mid-sentence they are almost always prose, and reading one as a field both sets a date
	nobody asked for and takes a word out of the title. At the end of the line —
	"buy milk tomorrow" — the reading is unambiguous and it is how people write.

	**Refined the same day: last means last once the sigils are removed.** Read against the
	raw line, the rule also caught ``Buy milk tomorrow !3``, where the only thing following
	the word is a token being taken out of the title anyway. The protection is unchanged —
	what it exists to stop is a bare day inside *prose*, and a trailing ``!3`` is not prose.
	"""

	assert _parse(text).starts_at == planned


@pytest.mark.parametrize(
	("text", "repeat"),
	[
		# **The line that produced the defect**, filed on 2026-08-27 while building the
		# roadmap. It became a daily repeating task due today, in two rows, with the words
		# gone from the title.
		("A view somebody uses every day can be saved and shared", None),
		("Ask whether every month is too often", None),
		("Water the plants every 14 days on friday, then rest", None),
		# **And everything that must go on working.** Nothing unclaimed follows any of these:
		# a sigil, a deadline phrase and a time are all on their way out of the title, which
		# is `_BARE_DAY`'s own argument about a trailing `!3`.
		("Buy milk every day", "every day"),
		("Pay the rent every month !3 #home", "every month"),
		("Water the plants every 14 days by friday", "every 14 days"),
		("Water the plants every 14 days on friday", "every 14 days"),
		("Review every month on the 30th", "every month on the 30th"),
		# **A sentence that ends**, which is the reason the allowance is punctuation and not
		# only whitespace. `every 14 days.` was not read as a repeat at all until `SR#4319`, so
		# this one was measured through a phrase whose mark falls on the words after it.
		("Water the plants every 14 days on friday.", "every 14 days"),
		("Water the plants every 14 days.", "every 14 days"),
	],
)
def test_a_repeat_is_read_only_where_nothing_unclaimed_follows_it (
	text: str, repeat: str | None
) -> None:
	"""`SR#1401`: §6.13's rule for a bare day, applied to the grammar that shipped after it.

	That rule is settled and written down — *a bare ``today``/``tomorrow`` plans only as the
	last token of the line, measured after the sigils are removed* — and its reason is this
	one exactly: *mid-sentence these words are almost always prose, and reading one as a field
	both sets a date nobody asked for and takes a word out of the title*. ``every …`` was M7
	and never inherited it.

	**Worse than a mangled title, because a repeat is two rows** (`SR#1247`). One careless
	line made two items, the one shown was not the one that governs, and undoing it took two
	deletes in an order `SR#1294` decides.

	**The claimed/unclaimed distinction is the whole of it**, which is why the check runs
	after every other rule rather than beside the repeat pass: a deadline, a time and a sigil
	all follow a repeat legitimately, and a rule written earlier would have refused all three.
	"""

	assert _parse(text).recurrence_text == repeat


@pytest.mark.parametrize(
	("ending", "rule"),
	[
		("every day.", "FREQ=DAILY"),
		("every 14 days.", "FREQ=DAILY;INTERVAL=14"),
		("every 14 days!", "FREQ=DAILY;INTERVAL=14"),
		("every sunday?", "FREQ=WEEKLY;BYDAY=SU"),
	],
)
def test_a_repeat_that_ends_a_sentence_is_read (ending: str, rule: str) -> None:
	"""`SR#4319`, NEW-D-1 of the verification of the cold review of 2026-10-03.

	*Water the plants every day.* set no repeat, kept the title whole, and noted that ``every
	day.`` was not a repeat this understands - suggesting ``every day``. Most people end a sentence
	with a full stop, and an agent's capture text often does. **The mark is left to the title**, as
	it is after a deadline.
	"""

	mark = ending[-1]
	captured = _parse(f"Water the plants {ending}")

	assert captured.recurrence == rule, captured
	assert captured.recurrence_text == ending[:-1], captured
	assert captured.unparsed == (), captured.unparsed
	assert captured.title == _parse(f"Water the plants by friday{mark}").title, captured.title


def test_a_repeat_left_mid_sentence_is_not_reported_as_unreadable () -> None:
	"""And the reason is told apart from the other one — `SR#1401`.

	A phrase this grammar cannot read and one it read out of the middle of a sentence are
	**textually identical**, so nothing about the token separates them. Offering *try 'every
	day', 'every 14 days'…* to somebody who never wanted a repeat is a refusal asserting a
	cause it has not established — and that hint is the whole content of the other message.

	:func:`subroutine.domain.capture.explain` asks :func:`_repeat_in`, which is the function
	:func:`parse` used to decide, so this is one description of what a repeat looks like
	rather than two.
	"""

	mid = _parse("A view somebody uses every day can be saved and shared")
	unreadable = _parse("Review the logs every fortnight")

	assert mid.unparsed == ("every day",)
	assert unreadable.unparsed == ("every fortnight",)

	said = subroutine.domain.capture.explain(mid.unparsed) or ""
	other = subroutine.domain.capture.explain(unreadable.unparsed) or ""

	assert "words follow it" in said, said
	assert subroutine.domain.recurrence.PHRASE_HINT not in said, (
		f"a writer who never wanted a repeat is told how to phrase one:\n{said}"
	)
	assert subroutine.domain.recurrence.PHRASE_HINT in other, other


def test_a_sentence_containing_the_word_every_is_not_told_how_to_phrase_a_repeat () -> None:
	"""`SR#1408`, Simon's decision of 2026-08-28: silent where both signals are absent.

	``_EVERY`` matches ``every\\s+\\S+`` anywhere in the line, so any sentence holding the word
	had its next word swallowed into a candidate phrase and quoted back when it did not parse.
	Filing *"Every piece of the browser's state lives in one function"* answered *"Left as
	written: Every piece — not a repeat this understands. Try 'every day'…"*, and it fired
	again on the very next line, on a title beginning *"A title beginning with the word
	Every"*, reporting ``Every is``.

	**Two signals say somebody meant a rule: the phrase's shape and its position.** `SR#1401`
	settled position for the phrases that *do* parse. Where both are absent there is nothing to
	report — the grammar took nothing, changed nothing, and every word is still in the title.

	**The advice is why this could not simply be extended.** For a readable phrase *"put it at
	the end to make it one"* is true and actionable; for an unreadable one it is false, because
	putting ``every fortnight`` at the end will not make a repeat either.

	Three cases, and the last two are what stop this passing by measuring nothing.
	"""

	for line in (
		"Every piece of the browser's state lives in one function",
		"A title beginning with the word Every is told how to phrase a repeat",
		"Every fortnight the bins go out and I always forget",
	):
		quiet = _parse(line)

		assert quiet.title == line, "rule 1: the words are untouched"
		assert quiet.recurrence is None, "nothing was read, so nothing may be set"
		assert quiet.unparsed == (), f"{line!r} was quoted back as {quiet.unparsed}"
		assert subroutine.domain.capture.explain(quiet.unparsed) is None

	# **An unreadable phrase with nothing after it is still reported**, which is the half
	# §6.13 rule 1 requires and the half a blanket silencing would take with it.
	at_the_end = _parse("Review the budget every fortnight")

	assert at_the_end.unparsed == ("every fortnight",)

	told = subroutine.domain.capture.explain(at_the_end.unparsed) or ""

	assert subroutine.domain.recurrence.PHRASE_HINT in told, told

	# **And a *readable* phrase mid-sentence keeps its own message**, which is `SR#1401` and is
	# the other thing over-silencing would destroy. Both directions of the split, in one test,
	# because a check that only proves the sentence stopped being said cannot tell this fix
	# from deleting the feature.
	readable = _parse("A view somebody uses every day can be saved and shared")

	assert readable.unparsed == ("every day",)
	assert "words follow it" in (subroutine.domain.capture.explain(readable.unparsed) or "")

	# **The boundary, met while writing this.** *"Every year the accounts have to be filed"*
	# looks like the cases above and is not one of them: ``every year`` **parses**, so it is
	# `SR#1401`'s row rather than this one and keeps its own message. What separates the two is
	# the phrase, never the position of the word in the sentence.
	parses = _parse("Every year the accounts have to be filed")

	assert parses.unparsed == ("Every year",)
	assert "words follow it" in (subroutine.domain.capture.explain(parses.unparsed) or "")


def test_an_unparsed_recurrence_still_counts_as_words_after_a_bare_day () -> None:
	"""A phrase this cannot read stays in the title, so a ``tomorrow`` before it is prose.

	**The distinction the sigil refinement had to not break, and it survived `#94`**: a claimed
	span *leaves* the title and a reserved one does not, and a bare day is only read at the end
	of what is left. ``every fortnight`` is still reserved rather than claimed, so the words
	after ``tomorrow`` are still words.
	"""

	captured = _parse("Do it tomorrow every fortnight")

	assert captured.starts_at is None
	assert captured.title == "Do it tomorrow every fortnight"

	# **And the readable one is the mirror**, which is what says the rule is about claiming
	# rather than about the word `every`: the phrase goes, so `tomorrow` is now at the end.
	read = _parse("Do it tomorrow every monday")

	assert read.title == "Do it"
	assert read.recurrence == "FREQ=WEEKLY;BYDAY=MO"

	# **`tomorrow` becomes readable because the repeat left**, which is the whole point: a bare
	# day is only read at the end of what remains, so claiming the phrase in front of it moves
	# the end. Starts tomorrow, comes back every Monday — both, and both wanted.
	assert read.starts_at == datetime.date(2026, 7, 31)


def test_a_captured_line_can_set_both_priority_axes () -> None:
	"""docs/design.md §6.3 has two axes and this grammar reached one until 2026-07-30.

	``!4`` alone is not a smaller version of ``!4/2`` — it is a *worse* one. ``priority_score``
	is null unless both axes are set and every ordering is NULLS LAST, so a task captured
	``!4`` scored null and sank below everything ranked, looking exactly like something judged
	unimportant. Anybody typing ``!4`` reached that; it was not a corner case.

	Spelled the way a listing renders it back, so what you read is what you can type.
	"""

	captured = _parse("Fix the boiler !4/2")

	assert captured.title == "Fix the boiler"
	assert (captured.importance, captured.urgency) == (4, 2)


def test_an_importance_on_its_own_still_works_and_leaves_urgency_unset () -> None:
	"""The older spelling is unchanged, and does not invent the axis it was not given.

	Defaulting the missing axis here would be a guess wearing a convenience's clothes — and
	it would put a number nobody chose into the ordering everything is ranked by.
	"""

	captured = _parse("Fix the boiler !4")

	assert (captured.importance, captured.urgency) == (4, None)


@pytest.mark.parametrize(
	"text",
	[
		"Reduce it by !4/9 percent",
		"Ratio is !0/2 here",
		"Scale !6/2 up",
	],
)
def test_a_pair_outside_the_range_is_left_in_the_title (text: str) -> None:
	"""Out of range is not grammar, so §6.13 rule 1 applies: it stays in the title verbatim.

	The failure this guards is the one the date tokens already caused once — a pattern that
	half-matches, claims part of the span, and leaves a mangled title behind.
	"""

	captured = _parse(text)

	assert captured.urgency is None
	assert _words(captured.title) == _words(text), "part of the text was eaten"


#: How each field of :class:`~subroutine.domain.capture.Capture` reaches the user, and why
#: (`#135`). ``summarise`` is responsible for the sigils; the dates are rendered in human form
#: beside the title instead, because "(due Sun 2 Aug)" says more than echoing "by friday" back.
#: **A new field fails the classification test until it appears here**, which is the point:
#: the defect this fixes was a field that was read, stored and never mentioned, and one more
#: of those is added by writing a parser and forgetting there is an answer owed.
REPORTED_AS = {
	"project_key": "sigil",
	"importance": "sigil",
	"urgency": "sigil",
	"estimate_minutes": "sigil",
	"estimate_text": "the token as typed, which is what that sigil echoes",
	"assignee": "sigil",
	"tags": "sigil",
	"due": "date, rendered beside the title",
	"due_is_all_day": "date, rendered beside the title",
	"starts_at": "date, rendered beside the title",
	"starts_is_all_day": "date, rendered beside the title",
	#: **A span's end is drawn with its start**, as one fact (`SR#2687`, `SR#576`).
	"ends_at": "date, rendered beside the title with its start",
	"snooze": "date, rendered beside the title",
	#: **Rendered rather than echoed**, exactly as a date is, and for the same reason: the
	#: useful confirmation is *what it turned out to mean*. `recurrence.describe` reads the
	#: stored rule back — "every month, on the 30th" — so the words come back changed, which
	#: is what lets somebody see whether the thing understood is the thing they meant.
	"recurrence": "rendered beside the title, from the rule",
	"recurrence_text": "the words as typed; the rendering above is what is shown",
	"snoozed_is_all_day": "date, rendered beside the title",
	"title": "is the title",
	"unparsed": "reported by explain(), which is this function's mirror",
}


def test_every_field_the_grammar_can_set_is_accounted_for () -> None:
	"""The guard, rather than the summary being right today.

	``+web`` was parsed, filed and never mentioned for as long as the sigil existed, and
	nothing failed — because no test asked whether a parsed field was *reported*. This is that
	question, asked of the dataclass rather than of a list somebody maintains.
	"""

	declared = {field.name for field in dataclasses.fields(subroutine.domain.capture.Capture)}
	missing = declared - set(REPORTED_AS)

	assert not missing, (
		f"{sorted(missing)} can be set by the grammar and nothing says how it is reported. "
		f"Add it to summarise(), or record in REPORTED_AS why it reaches the user elsewhere."
	)
	assert not set(REPORTED_AS) - declared, "REPORTED_AS names a field that no longer exists"


def test_a_line_with_no_sigils_summarises_to_nothing () -> None:
	"""So an ordinary "Buy milk" is answered exactly as it always was (§1.4)."""

	read = subroutine.domain.capture.parse("Buy milk", now=NOW)

	assert subroutine.domain.capture.summarise(read) is None


@pytest.mark.parametrize(
	("text", "expected"),
	[
		("Fix it +web", "+web"),
		("Think about it !3", "!3"),
		("Do it !4/2", "!4/2"),
		("Write it ~2h", "~2h"),
		("Write it ~90m", "~90m"),
		("Write it ~40h", "~40h"),
		("Write it ~1h30m", "~1h30m"),
		("Ask her @alice", "@alice"),
		("Tidy up #home #admin", "#home #admin"),
		("Fix the header !4/2 ~2h #ops +web", "+web !4/2 ~2h #ops"),
	],
)
def test_each_sigil_is_written_back_as_it_was_typed (text: str, expected: str) -> None:
	"""Which is what makes the line need no vocabulary — it is the user's own words.

	**The estimate used to be the exception and is not any more** (`#1614`). This test recorded
	that ``~90m`` came back as ``~1h 30m`` and argued it was right — *"the confirmation somebody
	wants from a duration is what it came to"* — which weighed one of ``summarise``'s three
	stated reasons and never checked the third, that the line **is what they would type again**.

	Measured, and the recorded example is its own refutation:

	    add "Write it ~1h 30m"       ->  title "Write it 30m", estimate 1h
	    add "M1 milestone ~1d 16h"   ->  title "M1 milestone 16h", estimate 1d

	``humanize`` joins with a space and ``_ESTIMATE`` accepts none, so **every compound it emits
	is unreadable by the grammar that produced it** — retyping the echo silently sets a smaller
	estimate and leaves the remainder in the title, which is §6.13 rule 1's forbidden outcome
	arriving through the line that exists to prevent it.

	It stayed hidden because the case people met first was a milestone, where ``~40h`` came back
	as ``~1d 16h`` and the *unit* is what everybody complained about. ``estimate_human`` is
	unchanged and still says what an estimate came to, on every surface that shows a duration
	rather than confirming a sentence.
	"""

	read = subroutine.domain.capture.parse(text, now=NOW)

	assert subroutine.domain.capture.summarise(read) == expected


@pytest.mark.parametrize(
	"text",
	[
		"M1 milestone ~40h",
		"Write it ~90m",
		"Write it ~1h30m",
		"Ship the thing ~2d",
		"Fix the header !4/2 ~2h #ops +web @alice",
	],
)
def test_the_line_read_back_can_be_typed_again (text: str) -> None:
	"""`#1614`. ``summarise`` promises this in words and nothing was asking for it.

	Its third stated reason for echoing tokens rather than prose is that the line **is what
	they would type again** — so the guard is to type it again. The title and the echo are
	what a reader sees, so joining them is the sentence they would reconstruct.

	**Stronger than comparing against an expected string**, which is what the test above does
	and which can only say the answer has not moved. This says the answer is *usable*, and it
	fails for any rendering the grammar cannot read back — including one nobody has written
	yet. Falsified by putting ``humanize`` back: three of these five then set a smaller estimate
	and leave the remainder in the title, and the two that survive are the ones whose written
	unit happens to be the one it would have chosen.

	Dates are deliberately absent from every case, because they are rendered beside the title
	rather than echoed (``REPORTED_AS`` above) and so are not part of the line being retyped.
	"""

	once = subroutine.domain.capture.parse(text, now=NOW)
	summary = subroutine.domain.capture.summarise(once)

	assert summary is not None, "every case here is written with sigils"

	twice = subroutine.domain.capture.parse(f"{once.title} {summary}", now=NOW)

	assert (twice.title, twice.estimate_minutes) == (once.title, once.estimate_minutes)
	assert (twice.importance, twice.urgency) == (once.importance, once.urgency)
	assert (twice.tags, twice.assignee, twice.project_key) == (
		once.tags,
		once.assignee,
		once.project_key,
	)


def test_the_read_back_line_cannot_be_mistaken_for_the_title () -> None:
	"""Item ``#426``. The tokens alone had a double space for a separator and nothing else.

	``Added: Stop the stamp brokering an introduction  +terence !4/3 #prompt`` gives a reader
	no way to tell where the title stops — which defeats the confirmation `#135` exists for,
	since the question being answered is exactly *"was `+terence` understood, or left in the
	title?"* and both readings rendered identically.

	Reported by an agent that liked the echo and could not parse it.
	"""

	read = subroutine.domain.capture.parse("Fix the header !4/2 +web", now=NOW)
	echoed = subroutine.domain.capture.read_back(subroutine.domain.capture.summarise(read))

	assert echoed == "(read +web !4/2)"

	# The tokens themselves are untouched — this wraps `summarise`, it does not re-spell it,
	# so `--json`'s `read` field and every test above still describe the same thing.
	tokens = subroutine.domain.capture.summarise(read)

	assert tokens is not None
	assert tokens in echoed


def test_nothing_read_says_nothing_at_all () -> None:
	"""``None`` in, ``None`` out, so §1.4's "Buy milk" gains no machinery it did not ask for.

	The mirror of ``explain``'s contract, and the reason both are functions rather than
	f-strings at three call sites: an empty confirmation is a line, and a line about nothing
	is what `#135` was careful not to add.
	"""

	assert subroutine.domain.capture.read_back(None) is None


def test_the_summary_never_claims_a_field_the_grammar_did_not_set () -> None:
	"""The direction that would be worse: telling somebody it filed work somewhere it did not.

	Every sigil in the summary has to correspond to a value on the parse it came from, so a
	summary built from the wrong object — or one that guessed a default — fails here.
	"""

	read = subroutine.domain.capture.parse("Fix it +web ~2h", now=NOW)
	summary = subroutine.domain.capture.summarise(read) or ""

	assert ("!" in summary) is (read.importance is not None)
	assert ("@" in summary) is (read.assignee is not None)
	assert ("#" in summary) is bool(read.tags)
	assert ("+" in summary) is (read.project_key is not None)


#: Times this grammar reads, and where each one lands. The clock is Thursday 30 July 2026, so
#: `today` is the 30th, `tomorrow` the 31st, and `monday` the 3rd of August.
#:
#: **Parametrised over the signal rather than over the format**, because the signal is what was
#: decided: a time is read when introduced by `at`, or when it follows a date already read.
READS_A_TIME = (
	("Solar eclipse today at 18:30", "Solar eclipse", "starts_at", datetime.datetime(2026, 7, 30, 18, 30)),
	("Ship it tomorrow at 9am", "Ship it", "starts_at", datetime.datetime(2026, 7, 31, 9, 0)),
	("Call Bob at 3pm", "Call Bob", "starts_at", datetime.datetime(2026, 7, 30, 15, 0)),
	("Book table at 7:45pm today", "Book table", "starts_at", datetime.datetime(2026, 7, 30, 19, 45)),
	("Report due today at 17:00", "Report", "due", datetime.datetime(2026, 7, 30, 17, 0)),
	("Standup from monday 09:00", "Standup", "snooze", datetime.datetime(2026, 8, 3, 9, 0)),
	("Backup at 12am", "Backup", "starts_at", datetime.datetime(2026, 7, 30, 0, 0)),
	("Lunch at 12pm", "Lunch", "starts_at", datetime.datetime(2026, 7, 30, 12, 0)),
)


#: Which all-day flag belongs to which date field, since the two are not spelled alike.
ALL_DAY_FLAGS = {
	"due": "due_is_all_day",
	"starts_at": "starts_is_all_day",
	"snooze": "snoozed_is_all_day",
}


@pytest.mark.parametrize(
	("text", "title", "field", "expected"), READS_A_TIME, ids=[one[0] for one in READS_A_TIME]
)
def test_a_time_of_day_is_read_into_the_field_the_line_named (
	text: str, title: str, field: str, expected: datetime.datetime
) -> None:
	"""`#797`. A captured line could carry a day and never a time.

	**Simon met this twice** — `Dentist appointment Monday 14:00` while driving `#755`, and
	`Solar eclipse today at 18:30` in his own workspace three days later, where the whole line
	stayed in the title and nothing was set.

	**A preposition wins where there is one**, so `due … at 17:00` is a deadline and `from
	monday 09:00` is a defer; otherwise a time lands on `starts_at`. Until `#854` it landed on
	the *defer* instead, because that was the only column able to hold a clock — so every one
	of these lines filed an appointment that hid itself until it began.

	`12am` and `12pm` are here because they are the one pair a naive `hour + 12` gets wrong.
	"""

	captured = _parse(text)

	assert captured.title == title
	assert getattr(captured, field) == expected

	# **Named rather than derived from the field.** `starts_at` pairs with `starts_is_all_day`
	# and `snooze` with `snoozed_is_all_day`, so a suffix rule would have read an attribute
	# that does not exist and `getattr` would have raised where it should assert.
	assert getattr(captured, ALL_DAY_FLAGS[field]) is False
	assert captured.unparsed == ()


def test_a_time_and_a_bare_day_make_one_start_rather_than_moving_it () -> None:
	"""The decision that is easiest to get backwards, so it is asserted rather than implied.

	`Solar eclipse today` starts today, all day; `Solar eclipse today at 18:30` starts at half
	past six that evening. **One field, two precisions** — where before `#854` the day was
	popped off `planned_for` and rewritten into the defer, so adding a time to a line moved the
	fact into the column that *hides* the row.

	The guard that matters is the last one: whatever a clock does here, it must not defer.
	"""

	planned = _parse("Solar eclipse today")

	assert planned.starts_at == datetime.date(2026, 7, 30)
	assert planned.snooze is None

	timed = _parse("Solar eclipse today at 18:30")

	assert timed.starts_at == datetime.datetime(2026, 7, 30, 18, 30)
	assert timed.starts_is_all_day is False

	# **The whole point of the split.** A clock on a captured line must never hide the item.
	assert timed.snooze is None


#: Lines carrying something time-shaped that is deliberately not read, and what survives.
#:
#: **Every one keeps its title whole**, which is §6.13 rule 1 and the reason this grammar
#: refuses rather than guesses.
LEAVES_A_TIME = (
	# Prose. Guarded since the grammar existed: "there is no rule that looks at a bare time of
	# day and hopes" — `at` and adjacency are what separate a signal from a number.
	("Email Bob re: 3pm", "3pm"),
	# A bare weekday is not read, so there is no day to attach a time to. Inventing *today*
	# here set a start that contradicted the word `Monday` printed beside it.
	# **Reported with its day since `SR#3896`**, so the note can say the day is why.
	("Dentist appointment Monday 14:00", "Monday 14:00"),
	# **The one that reaches the give-back**, and the reason this list is not just the four
	# obvious shapes. `at` signals a time, so the span is claimed before anybody knows whether
	# it can be placed — and `Monday` is unread, so it cannot. Without giving the claim back
	# the title loses `at 14:00` and nothing reports it. Every other row here is refused
	# earlier, so none of them exercises that path at all.
	("Dentist appointment Monday at 14:00", "Monday at 14:00"),
	# A range names an end, and an end has nowhere to go (`#798`).
	("Meeting 14:00-15:00", "14:00"),
	# Not a time at all.
	("Broken at 25:00", "at 25:00"),
)


@pytest.mark.parametrize(("text", "reported"), LEAVES_A_TIME, ids=[one[0] for one in LEAVES_A_TIME])
def test_a_time_that_cannot_be_placed_stays_in_the_title_and_is_reported (
	text: str, reported: str
) -> None:
	"""Rule 1, on the field that was added last — and it failed here first.

	**`Dentist appointment Monday 14:00` lost `14:00` from its title and set nothing**, because
	claiming the span is what lets a bare day be seen as last, and that claim has to happen
	before anybody knows whether the time can be used. The claim is provisional now and is
	given back.

	**And the reporting is `#797`'s own recommendation** — *the cheapest honest half is the
	telling*. Silence is what cost two sightings before this was filed.
	"""

	captured = _parse(text)

	assert captured.title == text, "a time this grammar will not use must stay where it was"
	assert captured.snooze is None
	assert captured.due is None
	assert captured.starts_at is None
	assert reported in captured.unparsed


def test_a_written_date_takes_a_written_time_however_the_date_was_spelled () -> None:
	"""`SR#1239`. The same sentence written two ways gave two different answers.

	A weekday, ``today`` and ``tomorrow`` are resolved to a day before the clock is placed, so
	the time landed on them. **An ISO date stays a string**, so it was skipped — and the clock
	then fell all the way through to the fallback and invented a ``starts_at`` of *today*, on a
	line whose only date was a deadline.

	    by 2026-09-02 17:00      due 2 Sep at 17:00                    <- right
	    by 2026-09-02 at 17:00   due 2 Sep, and a start today at 17:00  <- the word *at*

	**Every preposition, because the fall-through was not particular about which field it
	robbed** — a deferred line lost its clock the same way.
	"""

	for line, field in (
		("Pay it by 2026-09-02 at 17:00", "due"),
		("Start it on 2026-09-02 at 17:00", "starts_at"),
		("Hide it from 2026-09-02 at 17:00", "snooze"),
	):
		captured = _parse(line)
		wanted = datetime.datetime(2026, 9, 2, 17, 0)

		assert getattr(captured, field) == wanted, (
			f"{line!r}: {field} is {getattr(captured, field)!r}"
		)

		invented = [
			name
			for name in ("due", "starts_at", "snooze")
			if name != field and getattr(captured, name) is not None
		]

		assert not invented, f"{line!r} also set {invented}, which nobody asked for"


def test_a_time_beside_a_date_that_already_has_one_is_reported_not_used () -> None:
	"""The half of `SR#1239` that keeps the old rule, and without it the fix over-reaches.

	``2026-09-02T17:00`` has said its own time. A second clock beside it is not a correction
	and not a range this grammar can hold, so it goes back into the title and is reported —
	rule 1 — rather than overwriting what the writer already wrote.
	"""

	captured = _parse("Pay it by 2026-09-02T17:00 at 18:00")

	assert captured.due == "2026-09-02T17:00", "the written instant was not left alone"
	assert captured.starts_at is None, "a second clock invented a start"
	assert "at 18:00" in captured.title, "a time this grammar will not use must stay where it was"


def test_a_time_with_no_day_at_all_still_means_today () -> None:
	"""`SR#797`'s behaviour, asserted because `SR#1239`'s fix runs directly past it.

	*Dentist at 3pm* names no day, so today is the only thing the clock can mean and inventing
	a start is right. What changed is that a line which **did** name a day never gets an
	invented one — so this is the case that says the narrowing stopped where it should.
	"""

	captured = _parse("Dentist at 3pm")

	assert captured.starts_at == datetime.datetime(2026, 7, 30, 15, 0)
	assert captured.due is None
	assert captured.title == "Dentist"


#: `SR#2855`: a time goes on the date it was written beside. Said on Thursday 30 July, so
#: `monday` is the 3rd of August, `friday` the 31st of July and `tomorrow` the 31st, and a
#: deadline beside a start counts from it (`SR#1239`): `by friday` beside Monday is the 7th.
#:
#: Each row is the line, the field the time is on and its value, and the other field, which
#: keeps its whole day.
BESIDE_A_TIME = (
	# The report's own lines. Where the deadline is written makes no difference.
	(
		"Dentist on monday at 2pm by friday",
		"starts_at", datetime.datetime(2026, 8, 3, 14, 0), "due", datetime.date(2026, 8, 7),
	),
	(
		"Dentist by friday on monday at 2pm",
		"starts_at", datetime.datetime(2026, 8, 3, 14, 0), "due", datetime.date(2026, 8, 7),
	),
	# **The deadline here moved with `SR#2854`** and the time did not, which is what this row
	# is about: Friday the 31st fell before the Monday the line is hidden until, so it is now
	# counted from that Monday. The 9am is still the defer's.
	(
		"Call them from monday at 9am by friday",
		"snooze", datetime.datetime(2026, 8, 3, 9, 0), "due", datetime.date(2026, 8, 7),
	),
	# Before its day rather than after it, which is the same fact.
	(
		"Dentist at 2pm on monday by friday",
		"starts_at", datetime.datetime(2026, 8, 3, 14, 0), "due", datetime.date(2026, 8, 7),
	),
	# A bare day is read after the time is, and the time is still its.
	(
		"Dentist tomorrow at 2pm by friday",
		"starts_at", datetime.datetime(2026, 7, 31, 14, 0), "due", datetime.date(2026, 7, 31),
	),
	# A tag between a day and its time does not part them.
	(
		"Dentist on monday +health at 2pm by friday",
		"starts_at", datetime.datetime(2026, 8, 3, 14, 0), "due", datetime.date(2026, 8, 7),
	),
	# And a deadline keeps the time written beside it, as it always did.
	(
		"Dentist on monday by friday at 2pm",
		"due", datetime.datetime(2026, 8, 7, 14, 0), "starts_at", datetime.date(2026, 8, 3),
	),
)


@pytest.mark.parametrize(
	("text", "timed", "at", "other", "day"), BESIDE_A_TIME, ids=[one[0] for one in BESIDE_A_TIME]
)
def test_a_time_goes_on_the_date_it_was_written_beside (
	text: str, timed: str, at: datetime.datetime, other: str, day: datetime.date
) -> None:
	"""`SR#2855`. A time went on the deadline, whichever date it was written beside.

	*Dentist on monday at 2pm by friday* made an all-day start on Monday and a deadline at 2pm,
	and the echo printed both dates, so it read as a successful parse. `_apply_time` tried the
	deadline, then the defer, then the start; nothing recorded which date the time sat by.
	"""

	captured = _parse(text)

	assert getattr(captured, timed) == at, f"{text!r}: {timed} is {getattr(captured, timed)!r}"
	assert getattr(captured, ALL_DAY_FLAGS[timed]) is False
	assert getattr(captured, other) == day, f"{text!r}: {other} is {getattr(captured, other)!r}"
	assert getattr(captured, ALL_DAY_FLAGS[other]) is True, f"{text!r}: {other} took the clock"
	assert captured.title in ("Dentist", "Call them"), captured.title
	assert captured.unparsed == ()


#: Lines naming two times, and the appointment each of them files - `SR#675`. Every one was
#: measured against the grammar before it read any: each set the start, left the end in the
#: title and said so, which is the honest half-reading this finishes.
A_RANGE = (
	# The line this item was filed from, on 2026-08-08.
	(
		"Dentist appointment at 2pm til 3pm on monday",
		"Dentist appointment",
		datetime.datetime(2026, 8, 3, 14, 0),
		datetime.datetime(2026, 8, 3, 15, 0),
	),
	# Straight after the day rather than after `at`, which is how a single time is signalled too.
	(
		"Standup on monday 2pm-3pm",
		"Standup",
		datetime.datetime(2026, 8, 3, 14, 0),
		datetime.datetime(2026, 8, 3, 15, 0),
	),
	(
		"Standup on monday at 9am - 10am",
		"Standup",
		datetime.datetime(2026, 8, 3, 9, 0),
		datetime.datetime(2026, 8, 3, 10, 0),
	),
	# An ISO day, and the 24-hour clock at both ends.
	(
		"Meeting on 2026-10-02 at 14:00-15:00",
		"Meeting",
		datetime.datetime(2026, 10, 2, 14, 0),
		datetime.datetime(2026, 10, 2, 15, 0),
	),
	# Opened with `from`, which is a defer everywhere else in this grammar.
	(
		"Workshop from monday 9am to 5pm",
		"Workshop",
		datetime.datetime(2026, 8, 3, 9, 0),
		datetime.datetime(2026, 8, 3, 17, 0),
	),
	# Past midnight: an end earlier than its start is the next morning (Simon, 2026-09-20).
	(
		"Party on friday at 9pm til 1am",
		"Party",
		datetime.datetime(2026, 7, 31, 21, 0),
		datetime.datetime(2026, 8, 1, 1, 0),
	),
	# No day at all is today's, exactly as one time with no day is.
	(
		"Dentist at 2pm to 3pm",
		"Dentist",
		datetime.datetime(2026, 7, 30, 14, 0),
		datetime.datetime(2026, 7, 30, 15, 0),
	),
	# **The line `SR#2894` held back and this reads**, kept where it can be seen to have
	# moved: one written day, two times, and the year counted forward as any date is.
	(
		"Workshop from 2 October 09:00 to 17:00",
		"Workshop",
		datetime.datetime(2026, 10, 2, 9, 0),
		datetime.datetime(2026, 10, 2, 17, 0),
	),
	# **The same appointment with its day written in ISO** (`SR#3157`), which fell to the date
	# rules as a hidden defer with *to 17:00* in its title.
	(
		"Workshop from 2026-10-02T09:00 to 17:00",
		"Workshop",
		datetime.datetime(2026, 10, 2, 9, 0),
		datetime.datetime(2026, 10, 2, 17, 0),
	),
	# **A meridiem written once is read at both ends where it fits** (`SR#3138`). The first
	# was stored as 07:30 to 21:30, and it is how an evening is ordinarily written.
	(
		"Dinner on friday at 7:30-9:30pm",
		"Dinner",
		datetime.datetime(2026, 7, 31, 19, 30),
		datetime.datetime(2026, 7, 31, 21, 30),
	),
	(
		"Workshop from monday 7:30-9:30pm",
		"Workshop",
		datetime.datetime(2026, 8, 3, 19, 30),
		datetime.datetime(2026, 8, 3, 21, 30),
	),
	(
		"Lunch on friday at 12:30-1:30pm",
		"Lunch",
		datetime.datetime(2026, 7, 31, 12, 30),
		datetime.datetime(2026, 7, 31, 13, 30),
	),
	# **And only where it fits**: 11pm would come after 1pm, so 11 is kept as written.
	(
		"Talk on friday at 11:00-1:00pm",
		"Talk",
		datetime.datetime(2026, 7, 31, 11, 0),
		datetime.datetime(2026, 7, 31, 13, 0),
	),
	# **A start past twelve says the clock is twenty-four-hour**, so the small hours are read.
	(
		"Late shift on friday at 22:00-1:30",
		"Late shift",
		datetime.datetime(2026, 7, 31, 22, 0),
		datetime.datetime(2026, 8, 1, 1, 30),
	),
	# **An end with no meridiem, after a start with one, is the next time a twelve-hour clock
	# shows it** (Simon, 2026-09-25, `SR#3578`). The start's own half of the day, where the end
	# is still to come in it.
	(
		"Standup on friday at 9am-9:15",
		"Standup",
		datetime.datetime(2026, 7, 31, 9, 0),
		datetime.datetime(2026, 7, 31, 9, 15),
	),
	(
		"Meet on monday at 2pm-3:30",
		"Meet",
		datetime.datetime(2026, 8, 3, 14, 0),
		datetime.datetime(2026, 8, 3, 15, 30),
	),
	# **`from` beside a day** (`SR#3642`): the day first and the range after it, which is how the
	# report behind that item was worded - each was refused, or its day read as a whole one.
	(
		"Meeting tomorrow from 11:00 to 13:00",
		"Meeting",
		datetime.datetime(2026, 7, 31, 11, 0),
		datetime.datetime(2026, 7, 31, 13, 0),
	),
	(
		"Dentist tomorrow from 11am to 1pm",
		"Dentist",
		datetime.datetime(2026, 7, 31, 11, 0),
		datetime.datetime(2026, 7, 31, 13, 0),
	),
	(
		"Standup on monday from 9am to 5pm",
		"Standup",
		datetime.datetime(2026, 8, 3, 9, 0),
		datetime.datetime(2026, 8, 3, 17, 0),
	),
	(
		"Meeting from 11:00 to 13:00 tomorrow",
		"Meeting",
		datetime.datetime(2026, 7, 31, 11, 0),
		datetime.datetime(2026, 7, 31, 13, 0),
	),
	(
		"Review from 2pm to 3pm on monday",
		"Review",
		datetime.datetime(2026, 8, 3, 14, 0),
		datetime.datetime(2026, 8, 3, 15, 0),
	),
	# The afternoon after a morning start: the first five ended the next morning until then, and
	# the last was right already.
	(
		"Meet on friday at 9am-5:30",
		"Meet",
		datetime.datetime(2026, 7, 31, 9, 0),
		datetime.datetime(2026, 7, 31, 17, 30),
	),
	(
		"Class on monday at 10am-1:00",
		"Class",
		datetime.datetime(2026, 8, 3, 10, 0),
		datetime.datetime(2026, 8, 3, 13, 0),
	),
	(
		"Meet on friday 9am to 5:00",
		"Meet",
		datetime.datetime(2026, 7, 31, 9, 0),
		datetime.datetime(2026, 7, 31, 17, 0),
	),
	(
		"Workshop from monday 9am to 5:30",
		"Workshop",
		datetime.datetime(2026, 8, 3, 9, 0),
		datetime.datetime(2026, 8, 3, 17, 30),
	),
	(
		"Meet on friday at 10am-9:30",
		"Meet",
		datetime.datetime(2026, 7, 31, 10, 0),
		datetime.datetime(2026, 7, 31, 21, 30),
	),
	(
		"Lunch on friday at 11am-12:30",
		"Lunch",
		datetime.datetime(2026, 7, 31, 11, 0),
		datetime.datetime(2026, 7, 31, 12, 30),
	),
	# The small hours after an evening start, where half past twelve is past midnight: the
	# first four ended at noon the next day, and the last two were right already.
	(
		"Party on friday at 11pm until 12:30",
		"Party",
		datetime.datetime(2026, 7, 31, 23, 0),
		datetime.datetime(2026, 8, 1, 0, 30),
	),
	(
		"Gig on friday at 9pm-12:15",
		"Gig",
		datetime.datetime(2026, 7, 31, 21, 0),
		datetime.datetime(2026, 8, 1, 0, 15),
	),
	(
		"Shift on friday at 1pm-12:30",
		"Shift",
		datetime.datetime(2026, 7, 31, 13, 0),
		datetime.datetime(2026, 8, 1, 0, 30),
	),
	(
		"Late on friday at 11:30pm-12:00",
		"Late",
		datetime.datetime(2026, 7, 31, 23, 30),
		datetime.datetime(2026, 8, 1, 0, 0),
	),
	(
		"Late on friday at 11pm-1:30",
		"Late",
		datetime.datetime(2026, 7, 31, 23, 0),
		datetime.datetime(2026, 8, 1, 1, 30),
	),
	(
		"Shift on friday at 9pm-8:00",
		"Shift",
		datetime.datetime(2026, 7, 31, 21, 0),
		datetime.datetime(2026, 8, 1, 8, 0),
	),
	# An end the start's own clock would make equal to it is twelve hours on, either way round:
	# the first was not read as a range at all.
	(
		"Open on friday at 9am-9:00",
		"Open",
		datetime.datetime(2026, 7, 31, 9, 0),
		datetime.datetime(2026, 7, 31, 21, 0),
	),
	(
		"Night shift on friday at 9pm-9:00",
		"Night shift",
		datetime.datetime(2026, 7, 31, 21, 0),
		datetime.datetime(2026, 8, 1, 9, 0),
	),
	# Both ends written, and an end on the twenty-four-hour clock, are read as written.
	(
		"Late on friday at 11pm-12:30am",
		"Late",
		datetime.datetime(2026, 7, 31, 23, 0),
		datetime.datetime(2026, 8, 1, 0, 30),
	),
	(
		"Day on friday at 9am-05:30",
		"Day",
		datetime.datetime(2026, 7, 31, 9, 0),
		datetime.datetime(2026, 8, 1, 5, 30),
	),
)


@pytest.mark.parametrize(
	("text", "title", "starts", "ends"), A_RANGE, ids=[one[0] for one in A_RANGE]
)
def test_a_range_of_times_is_read_as_an_appointment (
	text: str, title: str, starts: datetime.datetime, ends: datetime.datetime
) -> None:
	"""`SR#675`: an appointment has two ends, and a line that writes both now says both.

	What decides whether a range is read is what decides whether one time is - `at`, or a date
	this grammar has already read - so nothing here is a new way of signalling a time. The one
	shape read somewhere else is `from monday 9am to 5pm`, because `from` is a defer and the
	words have to be claimed before the date rules see them.
	"""

	captured = _parse(text)

	assert captured.title == title
	assert captured.starts_at == starts
	assert captured.ends_at == ends
	assert captured.starts_is_all_day is False
	assert captured.unparsed == ()


def test_a_range_in_prose_is_left_alone_as_one_time_is () -> None:
	"""The rule keeping `Email Bob re: 3pm` a title keeps `Dentist 2pm-3pm` one - `SR#675`."""

	captured = _parse("Dentist 2pm-3pm")

	assert captured.title == "Dentist 2pm-3pm"
	assert captured.starts_at is None
	assert captured.ends_at is None


def test_from_between_two_times_with_no_day_beside_it_stays_prose () -> None:
	"""`SR#3642`: *from* signals a range only beside a day.

	*Move the meeting from 2pm to 3pm* describes a change, and read as an appointment it would
	lose its words to a start today. So nothing is set and the words stay, as they did before
	*from* was a signal at all; beside a day, the table above reads them.
	"""

	captured = _parse("Move the meeting from 2pm to 3pm")

	assert captured.title == "Move the meeting from 2pm to 3pm"
	assert captured.starts_at is None
	assert captured.ends_at is None


def test_a_range_beside_a_deadline_is_reported_rather_than_read () -> None:
	"""A deadline is one moment, so a range written beside one has nothing to go on - `SR#675`.

	Read halfway it would make a deadline at two out of a line that also said three; read onto
	a start it would invent a field the writer did not name. Nothing is set, the words stay in
	the title, and the reply says what two times are for.
	"""

	captured = _parse("Call the dentist by monday 2pm-3pm")

	assert captured.title == "Call the dentist 2pm-3pm"
	assert captured.due == datetime.date(2026, 8, 3)
	assert captured.due_is_all_day
	assert captured.starts_at is None
	assert captured.ends_at is None

	told = subroutine.domain.capture.explain(captured.unparsed) or ""

	assert "2pm-3pm" in told, told
	assert "two ends" in told, told


def test_an_end_the_same_as_its_start_is_not_a_range () -> None:
	"""`SR#675`: so the line falls back to the one time this grammar always read.

	Counted the other way it would be a whole day, and read as written a zero-length
	appointment - neither of which is what somebody who wrote it twice meant.
	"""

	captured = _parse("Dentist at 2pm to 2pm")

	assert captured.starts_at == datetime.datetime(2026, 7, 30, 14, 0)
	assert captured.ends_at is None
	assert captured.unparsed == ("2pm",)


def test_a_one_day_span_it_cannot_read_keeps_from_out_of_the_defer () -> None:
	"""`SR#675`: why a one-day span is read in the span rules rather than the time rules.

	`from` is a defer, so a phrase of this shape that cannot be read has to be held back whole.
	Left to the date rules it hides the item until Monday with the rest of the line in its
	title, which is exactly `SR#2894`.
	"""

	captured = _parse("Workshop from monday 2pm to 2pm")

	assert captured.title == "Workshop from monday 2pm to 2pm"
	assert captured.snooze is None
	assert captured.starts_at is None
	assert captured.ends_at is None


#: Three of the four lines the cold review of 2026-09-21 found stored wrongly (`SR#3138`) - the
#: fourth, *Dinner on friday at 7:30-9:30pm*, is read now and is in `A_RANGE` - and one more of
#: the first mechanism's shape. Each was left in its title and reported before `SR#675` read
#: ranges, and each must be again: which field is set, what the title keeps, and the words
#: said back. At this file's clock, Friday is 31 July.
NOT_A_RANGE_TO_READ = (
	# No meridiem anywhere, and the end reads earlier: thirteen hours of lunch, or one.
	("Lunch on friday at 12:30-1:30", "Lunch at 12:30-1:30", "starts_at", "at 12:30"),
	# A meridiem on the end alone that would put the start after it.
	("Show on friday at 11:30-1am", "Show at 11:30-1am", "starts_at", "at 11:30"),
	# A range beside a defer, which invented a start today.
	(
		"Call Bob at 2pm-3pm about it from friday",
		"Call Bob at 2pm-3pm about it",
		"snooze",
		"at 2pm-3pm",
	),
	# A range in prose, signalled by a deadline four words later.
	("Summarise the 2pm-3pm call by friday", "Summarise the 2pm-3pm call", "due", "2pm"),
)


@pytest.mark.parametrize(
	("text", "title", "field", "said"),
	NOT_A_RANGE_TO_READ,
	ids=[one[0] for one in NOT_A_RANGE_TO_READ],
)
def test_a_range_nothing_on_the_line_can_settle_is_reported_rather_than_guessed (
	text: str, title: str, field: str, said: str
) -> None:
	"""`SR#3138`, the cold review of 2026-09-21's H-3: four readings stored wrong times silently.

	**The date the line did name is still read, as a whole day**, and nothing else is set. A
	start at a time, an end, or a start on today would each be a field no word vanished for,
	which is §6.13 rule 1's forbidden outcome, and the confirmation printing both ends is no
	defence when the ends are wrong.
	"""

	captured = _parse(text)

	assert captured.title == title, captured
	assert captured.ends_at is None, f"{text!r} invented an end: {captured.ends_at!r}"
	assert getattr(captured, field) == datetime.date(2026, 7, 31), captured
	assert said in captured.unparsed, f"{text!r} did not say what it left: {captured.unparsed}"

	# **The start is either the day that was named, whole, or nothing** - never a clock.
	assert not isinstance(captured.starts_at, datetime.datetime), captured.starts_at


@pytest.mark.parametrize(
	("deadline", "due"),
	(
		# Searched for from the start, since from today it would come first.
		("by friday", datetime.date(2026, 8, 7)),
		# The same, for a written date - `SR#1239`'s rule, which reads it a year on.
		("by 2 August", datetime.date(2027, 8, 2)),
		# Already after the start, so left where it fell.
		("by 7 August", datetime.date(2026, 8, 7)),
		# Not a search, so left as written, before the start or not.
		("by today", datetime.date(2026, 7, 30)),
	),
)
def test_an_appointment_beside_a_deadline_counts_the_deadline_from_its_day (
	deadline: str, due: datetime.date
) -> None:
	"""`SR#3136`, the cold review of 2026-09-21's H-1: this raised, and filing it was a 500.

	*Workshop from Monday 9am to 5pm by friday* begins at an instant, and the rule reading a
	deadline from the day the line begins on compared that instant with a date - which Python
	refuses, and no ``isinstance`` guard could see, because a ``datetime`` is a ``date``.
	Nothing combined the two before this.
	"""

	captured = _parse(f"Workshop from Monday 9am to 5pm {deadline}")

	assert captured.starts_at == datetime.datetime(2026, 8, 3, 9, 0)
	assert captured.ends_at == datetime.datetime(2026, 8, 3, 17, 0)
	assert captured.due == due
	assert captured.title == "Workshop"


@pytest.mark.parametrize(
	"text", ("Chase it from 2026-08-05 by friday", "Chase it from 2026-08-05T09:00 by friday")
)
def test_a_defer_written_in_iso_counts_a_deadline_from_its_day (text: str) -> None:
	"""`SR#3157`: `SR#2854`'s rule reached a defer only when it was already a date.

	An ISO defer is still the string it was written as when the deadline is compared with it,
	so *from 2026-10-01 by friday* was due on a Friday before anybody could see it - exactly the
	line `SR#2854` was written to stop, one spelling along.
	"""

	captured = _parse(text)

	# Wednesday 5 August, so the Friday it means is the 7th rather than tomorrow.
	assert captured.due == datetime.date(2026, 8, 7), captured


def test_a_span_at_either_end_of_the_calendar_is_read_rather_than_raised () -> None:
	"""`SR#3157`: counting nine years back from year 5 overflowed, and capture answered 500.

	Absurd dates, and typeable ones. A written year answers the same from anywhere, so the
	count is clamped at the earliest day there is rather than refused.
	"""

	early = _parse("Holiday from 0005-01-02 to 0005-01-05")
	late = _parse("Holiday from 9999-12-30 to 9999-12-31")

	assert (early.starts_at, early.ends_at) == (datetime.date(5, 1, 2), datetime.date(5, 1, 5))
	assert (late.starts_at, late.ends_at) == (
		datetime.date(9999, 12, 30),
		datetime.date(9999, 12, 31),
	)


#: Every shape of date and time the grammar reads, and the edges each has broken on, to be
#: combined by :func:`test_no_line_of_dates_and_times_raises`.
_WHEN = (
	"",
	" from Monday 9am to 5pm",
	" from monday 7:30-9:30pm",
	" from 2026-10-02T09:00 to 17:00",
	" on friday at 7:30-9:30pm",
	" on friday at 12:30-1:30",
	" on friday at 9am-5:30",
	" on friday at 11pm until 12:30",
	" at 2pm-3pm",
	" on 2026-10-02 at 14:00-15:00",
	" from 2 October to 12 October",
	" from 12 October to 2 October",
	" from 29 February to 2 March",
	" from 0005-01-02 to 0005-01-05",
	" from 9999-12-30 to 9999-12-31",
	" tomorrow at 2pm",
	# The cold review of 2026-09-24's lines (`SR#3580`-`SR#3582`, `SR#3629`): offsets, a start
	# with its own time, days no calendar has, a start counted back, an em dash, and the three
	# ways a line asked for a day after the calendar's last.
	" from 2026-10-02T09:00-05:00",
	" from 2026-10-02 09:00-05:00",
	" on 2026-10-02T09:00-05:00",
	" on 2026-10-02 09:00-10:00",
	" on 29 February 2027 at 9am",
	" on 31 April",
	" on 2026-02-30 at 9am",
	" from 3 November to 2026-10-30",
	" from Friday 2 October to Tuesday 12 October 2027",
	" on monday 12:30\u20141:30",
	" on 9999-12-31 at 11pm til 1am",
	" from 9999-12-31 9pm to 1am",
	" from 9999-12-31 to 31 December",
)
_DUE = (
	"", " by friday", " by 2 October", " by today", " by 2026-10-01", " by friday 17:00", " by 31 April",
	" by 29 February 2027", " by tuesday", " by next tuesday",
)
_DEFER = ("", " from friday", " from 2026-10-01", " from 2026-10-01T09:00", " from 9999-12-31")
_ZONES = (LONDON, "America/Los_Angeles", "Pacific/Auckland")


def test_no_line_of_dates_and_times_raises () -> None:
	"""`SR#3136`: a line this cannot read is reported, never raised - capture is the first way in.

	**The cold review of 2026-09-21 generated 180,000 lines and 2,985 of them raised**, every one
	H-1's comparison, and nothing here asked the question: the two invariants above are about
	words. This asks it of every combination of the shapes that have broken, in three zones
	either side of the clock.
	"""

	offenders: list[tuple[str, str, str]] = []
	asked = 0

	for when, due, defer, zone in itertools.product(_WHEN, _DUE, _DEFER, _ZONES):
		text = f"Workshop{when}{due}{defer}"
		asked += 1

		try:
			subroutine.domain.capture.parse(text, now=NOW, timezone=zone)

		except Exception as raised:
			offenders.append((text, zone, repr(raised)))

	assert asked > 1_000, f"only {asked} lines were generated, so this proves little"
	assert offenders == [], f"{len(offenders)} of {asked} lines raised, first: {offenders[:3]}"


def test_til_joins_two_days_as_it_joins_two_times () -> None:
	"""One list of joining words, so the word that writes an appointment writes a span."""

	captured = _parse("Holiday from 2 October til 12 October")

	assert captured.starts_at == datetime.date(2026, 10, 2)
	assert captured.ends_at == datetime.date(2026, 10, 12)
	assert captured.title == "Holiday"


def test_a_time_beside_no_date_is_read_as_it_was () -> None:
	"""The other half of `SR#2855`: words either side of a time leave it beside nothing.

	Then the old order decides, deadline first, so the rule narrows where a time goes and
	moves nothing that was not written beside a date.
	"""

	captured = _parse("Call Bob at 3pm about the invoice by friday")

	assert captured.due == datetime.datetime(2026, 7, 31, 15, 0)
	assert captured.starts_at is None
	assert captured.title == "Call Bob about the invoice"


def test_a_time_beside_a_date_that_cannot_take_one_does_not_move_to_another () -> None:
	"""`SR#2855`'s shape through a second door: the time jumped to whichever date could take it.

	The deadline already names its own clock, so the time written beside it has nowhere to go
	- and the old order carried it past to the start on Monday. It goes back into the title and
	is said, which is what happens to the same line without a start (`SR#1239`).
	"""

	captured = _parse("Pay it by 2026-09-02T17:00 at 18:00 on monday")

	assert captured.due == "2026-09-02T17:00"
	assert captured.starts_at == datetime.date(2026, 8, 3), "the start took a clock"
	assert captured.starts_is_all_day is True
	assert "at 18:00" in captured.title
	assert "at 18:00" in captured.unparsed


def test_a_one_to_one_is_not_one_minute_past_one () -> None:
	"""The case a looser pattern gets wrong, and it is how people write a recurring meeting.

	Two digits after the colon is what refuses it, so this is asserting the reason rather than
	the symptom — `1:1` and `3:5` are not times and never reach the hour check.
	"""

	for text in ("Weekly 1:1 with Bob", "Ratio is 3:5"):
		captured = _parse(text)

		assert captured.title == text
		assert captured.snooze is None
		assert captured.unparsed == ()


@pytest.mark.parametrize(
	("line", "title", "field", "expected"),
	[
		("Pay the rent by 1 september", "Pay the rent", "due", datetime.date(2026, 9, 1)),
		("Renew the domain due Sept 1", "Renew the domain", "due", datetime.date(2026, 9, 1)),
		# **`on` sets a start, exactly as `on friday` does.** A birthday is a thing that
		# happens rather than a deadline, and the calendar prefixes differ — the wrong one
		# writes "Due: Anna's birthday" into somebody's calendar.
		("Anna's birthday on 14 March", "Anna's birthday", "starts_at",
			datetime.date(2027, 3, 14)),
	],
)
def test_a_written_calendar_date_is_read_from_a_captured_line (
	line: str, title: str, field: str, expected: datetime.date
) -> None:
	"""`SR#1210`. Neither natural spelling for a date months away was read at all.

	`subroutine add "Pay the rent by 1 september"` left the whole phrase in the title and set
	nothing — with or without a repeat beside it, so this was the date grammar rather than an
	interaction with `SR#1208`.
	"""

	read = _parse(line)

	assert read.title == title, f"the phrase was left in the title: {read.title!r}"
	assert getattr(read, field) == expected, (
		f"{line!r} set {field}={getattr(read, field)!r}"
	)


def test_now_on_its_own_is_words_and_with_an_offset_is_a_date () -> None:
	"""`#2827`: *from now on* deferred a line to the moment it was filed, and lost those words.

	A bare *now* names a moment that has passed by the time anybody reads the item, so no
	deadline, start or defer a person writes means it, and English says it constantly. **With an
	offset it is a date**, which is why ``by now+3d`` above goes on working.
	"""

	for line in (
		"Changing how an item repeats from now on leaves no entry in its journal",
		"Should have heard back by now",
		"Call the bank from now",
		"Book it on now",
		"Holiday from now to friday",
	):
		read = _parse(line)

		assert read.title == line, f"prose lost a word: {line!r} became {read.title!r}"
		assert (read.due, read.starts_at, read.snooze, read.ends_at) == (None, None, None, None), (
			f"{line!r} set a date nobody asked for: {read}"
		)

	later = _parse("Check the logs from now+2h")

	assert (later.title, later.snooze) == ("Check the logs", "now+2h"), later


def test_a_month_name_in_ordinary_prose_is_left_alone () -> None:
	"""The pattern most likely to eat something it should not — `SR#1210`.

	A month name is a word that appears in ordinary writing, unlike a sigil and unlike an ISO
	date. What keeps it out is that the date phrase is only ever reached through a preposition,
	and that a day number is required beside the month — so *"the September release"* is prose
	and *"by 1 September"* is a date.

	**§6.13 rule 1 is the standard being met**: a word may only vanish if a field was set, and
	the title may not contain a word the input did not. The generated-input invariants above
	enforce both across the whole grammar; this is the case they were least likely to reach,
	because their alphabet cannot produce a digit.
	"""

	for line in (
		"Ship the September release",
		"Ask about the March numbers",
		"Read the May report",
		"Book a table for August",
	):
		read = _parse(line)

		assert read.title == line, f"prose lost a word: {line!r} became {read.title!r}"
		assert read.due is None and read.starts_at is None, (
			f"{line!r} set a date nobody asked for"
		)


@pytest.mark.parametrize(
	("text", "start", "end"),
	[
		# **The line as it was typed, which is where this began** (`SR#2687`).
		("Holiday in Dawlish from 2nd October to 12th October", (2026, 10, 2), (2026, 10, 12)),
		("Holiday in Dawlish from 2 October until 12 October", (2026, 10, 2), (2026, 10, 12)),
		("Holiday in Dawlish on 2 October until 12 October", (2026, 10, 2), (2026, 10, 12)),
		("Holiday in Dawlish from 2 to 12 October", (2026, 10, 2), (2026, 10, 12)),
		("Holiday in Dawlish 2\u201312 October", (2026, 10, 2), (2026, 10, 12)),
		("Holiday in Dawlish 2-12 October", (2026, 10, 2), (2026, 10, 12)),
		("Holiday in Dawlish October 2\u201312", (2026, 10, 2), (2026, 10, 12)),
		("Holiday in Dawlish 2 October \u2013 12 October", (2026, 10, 2), (2026, 10, 12)),
		("Holiday in Dawlish from 30 September to 2 October", (2026, 9, 30), (2026, 10, 2)),
		("Holiday in Dawlish from 2026-10-02 to 2026-10-12", (2026, 10, 2), (2026, 10, 12)),
		# A weekday needs its opening word, and has it. Thursday 30 July: Monday is the 3rd.
		("Holiday in Dawlish from Monday to Wednesday", (2026, 8, 3), (2026, 8, 5)),
		# **Spans that cross a year are meant, and `SR#2884`'s refusal must leave them alone**:
		# one over the new year, a long one, and a year the writer chose.
		("Holiday in Dawlish from 28 December to 3 January", (2026, 12, 28), (2027, 1, 3)),
		("Holiday in Dawlish from 1 September to 30 June", (2026, 9, 1), (2027, 6, 30)),
		("Holiday in Dawlish from 2026-10-12 to 2027-10-02", (2026, 10, 12), (2027, 10, 2)),
	],
)
def test_a_span_of_whole_days_is_a_start_and_an_end (
	text: str, start: tuple[int, int, int], end: tuple[int, int, int]
) -> None:
	"""`SR#2687`: *from 2nd October to 12th October* filed a task hidden until the 2nd.

	``from`` was a defer, and ``to 12th October`` was left in the title. **A span is told from a
	defer by what follows the first date**, Simon's rule of 2026-09-15, so each of these is a
	start and an end of whole days, and none of them is a defer.
	"""

	captured = _parse(text)

	assert captured.title == "Holiday in Dawlish", captured
	assert (captured.starts_at, captured.ends_at) == (
		datetime.date(*start), datetime.date(*end)
	), captured
	assert captured.starts_is_all_day is True, captured
	assert captured.snooze is None, "a span was read as the defer its first word also is"
	assert captured.unparsed == (), captured.unparsed


def test_the_end_of_a_span_is_resolved_from_its_start () -> None:
	"""`SR#2687`'s second rule, and `SR#1239`'s defect if it were broken.

	Said on Thursday 30 July, *20 July* has gone, so the span starts next year - and its end
	has to follow it there, where *5 August* read on its own is this year's, ending the span
	eleven months before it begins.
	"""

	captured = _parse("Conference from 20 July to 5 August")

	assert (captured.starts_at, captured.ends_at) == (
		datetime.date(2027, 7, 20), datetime.date(2027, 8, 5)
	), captured


@pytest.mark.parametrize(
	("line", "title", "field", "expected"),
	[
		("Ship the beta by 31 March 2028", "Ship the beta", "due", datetime.date(2028, 3, 31)),
		("Ship the beta by March 31, 2028", "Ship the beta", "due", datetime.date(2028, 3, 31)),
		("Ship the beta by 31st March 2028", "Ship the beta", "due", datetime.date(2028, 3, 31)),
		# **The year counting would have found anyway** still leaves the title with its date.
		("Ship the beta by 15 January 2027", "Ship the beta", "due", datetime.date(2027, 1, 15)),
		("Anna's birthday on 14 March 2028", "Anna's birthday", "starts_at",
			datetime.date(2028, 3, 14)),
		# **The weekday agrees with the year written**, where the next 31 March is a Wednesday.
		("Ship the beta on Friday 31 March 2028", "Ship the beta", "starts_at",
			datetime.date(2028, 3, 31)),
		("Wait for the audit from 1 June 2027", "Wait for the audit", "snooze",
			datetime.date(2027, 6, 1)),
		# **A time goes with the date it follows**, year and all.
		("Standup on 14 March 2028 at 9am", "Standup", "starts_at",
			datetime.datetime(2028, 3, 14, 9, 0)),
		# **A year already gone is taken as written**, as an ISO date is.
		("File the return by 31 January 2026", "File the return", "due",
			datetime.date(2026, 1, 31)),
		# **The edges of the window** (`SR#3579`): last year, and fifty years ahead.
		("File the return by 31 January 2025", "File the return", "due",
			datetime.date(2025, 1, 31)),
		("Renew the lease by 1 June 2076", "Renew the lease", "due", datetime.date(2076, 6, 1)),
	],
)
def test_a_written_year_is_read_with_the_date_it_follows (
	line: str, title: str, field: str, expected: object
) -> None:
	"""`SR#3316`: *by 31 March 2028* was due on 31 March 2027, with ``2028`` left in the title.

	§6.13 rule 1's forbidden outcome: a word stayed behind and a field was set from the wreckage.
	It was right only when the year written was the one counting found, and a year early,
	silently, whenever it was not - which is the range a milestone is dated in.
	"""

	read = _parse(line)

	assert read.title == title, f"the year was left in the title: {read.title!r}"
	assert getattr(read, field) == expected, f"{line!r} set {field}={getattr(read, field)!r}"
	assert read.unparsed == (), read.unparsed


@pytest.mark.parametrize(
	("line", "left"),
	[
		# **A time written as four digits**, which is the case the window was drawn for.
		("Standup on 5 March 0930", "5 March 0930"),
		("Call on March 5 1230 about it", "March 5 1230"),
		("Workshop from 2 October 0900 to 1700", "2 October 0900"),
		# **A quantity**, after a comma or not.
		("Deliver by 1 March 1500 chairs", "1 March 1500"),
		("Pay by 1 March, 2500 GBP", "1 March, 2500"),
		# **Just outside the window**, at either end.
		("File the return by 31 January 2024", "31 January 2024"),
		("Renew the lease by 1 June 2077", "1 June 2077"),
		# **And the two that were no answer at all**: a 500 after a span, and a parse that raised.
		("Holiday 2-12 October 9999", "2-12 October 9999"),
		("Standup on 5 March 0000", "5 March 0000"),
	],
)
def test_a_date_whose_year_is_not_one_read_is_left_whole (line: str, left: str) -> None:
	"""`SR#3809`, decision `SR#3799`: four digits after a written date are always its year.

	One outside the years read - last year to fifty ahead (`SR#3579`) - leaves the whole date
	in the title with nothing set. It was read as the date's next occurrence with the digits
	called a time, so *File the return by 31 January 2024* was due on 31 January 2027. **The
	times and the quantities lose their dates too**, the cost Simon accepted for one rule with no
	boundary to learn.
	"""

	read = _parse(line)

	assert read.title == line, f"{line!r} left {read.title!r}"
	assert (read.starts_at, read.ends_at, read.due, read.snooze) == (None, None, None, None), read
	assert read.unparsed == (left,), read.unparsed

	said = subroutine.domain.capture.explain(read.unparsed) or ""

	assert "so nothing was set" in said or "so neither was set" in said, said
	assert "a time is read" not in said, f"the year was called a time again: {said}"


def test_the_note_on_a_date_left_whole_for_its_year_names_the_years_read () -> None:
	"""`SR#3809`: *the answer says which years are read*, where the old note called it a time."""

	said = subroutine.domain.capture.explain(_parse("File the return by 31 January 2024").unparsed)

	assert said == (
		"Left as written: 31 January 2024 - four digits after a date are its year, and a year is "
		"read from last year to 50 years ahead, so nothing was set."
	), said


@pytest.mark.parametrize(
	"line", ["Trip from 5 March 2024 to 10 March 2024", "Trip from 5 March to 10 March 2024"]
)
def test_a_span_with_a_year_that_is_not_read_is_left_whole (line: str) -> None:
	"""`SR#3809`: a span with such a year in it is left whole, both dates in the title.

	`SR#3762` kept it a span by blanking only the digits, so it read as 5 to 10 March 2027 with
	*2024 2024* left in the title. **Whole, and never half**: a span with one of its days taken
	made the other a deferral, hiding the trip until 2027 - the outcome a span is read to prevent.
	"""

	read = _parse(line)

	assert read.snooze is None, f"the span became a deferral until {read.snooze}"
	assert (read.starts_at, read.ends_at) == (None, None), read
	assert read.title == line, read.title
	assert read.unparsed == (line.removeprefix("Trip "),), read.unparsed

	said = subroutine.domain.capture.explain(read.unparsed) or ""

	assert "any year written after a date to be one from last year to 50 years ahead" in said, said


@pytest.mark.parametrize(
	("line", "left"),
	[
		# **Each with the day it was written for, since `SR#3896`**, so the note can say it.
		("Dentist 2 October at 3pm", "2 October at 3pm"),
		("Dentist October 2 at 3pm", "October 2 at 3pm"),
		("Dentist 2nd October at 3pm", "2nd October at 3pm"),
		("Dentist 2 October 2027 at 3pm", "2 October 2027 at 3pm"),
		("Dentist at 3pm 2 October", "at 3pm 2 October"),
		("Dentist 2026-10-02 at 3pm", "2026-10-02 at 3pm"),
		("Dentist 2 October at 3pm-4pm", "2 October at 3pm-4pm"),
		# **A date left whole for its year is a day the writer named too** (`SR#3809`), and its own
		# note says why, so the time goes alone.
		("Dentist 5 March 2024 at 3pm", "at 3pm"),
		# **And prose**: a date used in a sentence stops the time as well, the weekday rule's trade.
		("Review the 2 October release notes at 3pm", "2 October release notes at 3pm"),
	],
)
def test_a_time_beside_a_date_with_no_preposition_sets_nothing (line: str, left: str) -> None:
	"""`SR#3763`, decision `SR#3836`: *Dentist 2 October at 3pm* started today at 15:00.

	The word before a date says what it is, so a bare date is not read - but it is a day the
	writer named, as a bare weekday is, and the time beside it went on today with *2 October*
	left in the title and nothing said. Now nothing is set, the time stays in the title, and the
	note shows the form that is read.
	"""

	read = _parse(line)

	assert (read.starts_at, read.ends_at, read.due, read.snooze) == (None, None, None, None), read
	assert read.title == line, read.title
	assert left in read.unparsed, read.unparsed


@pytest.mark.parametrize(
	("line", "left"),
	[
		("Dentist 2 October at 3pm", "2 October at 3pm"),
		("Dentist 2nd October at 15:00", "2nd October at 15:00"),
		("Dentist October 2 at 3pm", "October 2 at 3pm"),
		("Review the 2 October release notes at 3pm", "2 October release notes at 3pm"),
		("Dentist Monday at 2pm", "Monday at 2pm"),
		("Dentist 2 Oct 3pm", "2 Oct 3pm"),
	],
)
def test_the_note_on_a_time_beside_an_unread_day_names_the_day (line: str, left: str) -> None:
	"""`SR#3896`, M-12 of the cold review of 2026-09-28: the note contradicted the line.

	For *Dentist 2 October at 3pm* it said *a time is read after 'at'*, about a time written after
	'at'; beside a weekday and beside a time with no 'at' it said the same. The time was left
	because the day beside it was not read, so **it is reported with its day, and the note says
	that the day is why**.
	"""

	read = _parse(line)
	said = subroutine.domain.capture.explain(read.unparsed) or ""

	assert left in read.unparsed, read.unparsed
	assert "that day was not read" in said, said
	assert "a time is read after 'at'" not in said, said


@pytest.mark.parametrize(
	"line",
	[
		"Dentist on 31 April at 3pm",
		"Dentist 5 March 2024 at 3pm",
		"Call Bob at 3pm and at 4pm",
		"Dentist by 2026-10-02T17:00 at 3pm",
		"Holiday from 1 October to 3 October, call at 3pm",
		"Dentist at 25:00",
	],
)
def test_a_time_written_after_at_is_never_told_to_be (line: str) -> None:
	"""`SR#3896`: the same sentence, wherever else a time after 'at' was left as written.

	A day the calendar has not, a date left whole for its year, a second time, a deadline with a
	time of its own, a span of whole days and a time no clock shows each left the time as written,
	and the note told it to be written after 'at'. **It says what a time after 'at' needs instead**,
	as conditions, since which of them failed is the reader's to know.
	"""

	read = _parse(line)
	said = subroutine.domain.capture.explain(read.unparsed) or ""

	assert any(one.lower().startswith("at ") for one in read.unparsed), read.unparsed
	assert "a time is read after 'at'" not in said, said
	assert "a time after 'at' needs to be one a clock shows" in said, said


@pytest.mark.parametrize(
	("line", "left"),
	[
		("Dentist 2 October at 3pm 5 October", "2 October at 3pm"),
		("Dentist Monday at 3pm Friday", "Monday at 3pm"),
	],
)
def test_a_time_between_two_unread_days_is_quoted_with_the_one_before (line: str, left: str) -> None:
	"""`SR#4030`, gap 8 of L-10 of the cold review of 2026-09-30: the preference was never asked.

	The nearest day before a time is the one it was written for, and one after it only where none
	comes before - *at 3pm 2 October*. **With a day on each side, the one before is quoted.**
	"""

	read = _parse(line)

	assert read.unparsed == (left,), read.unparsed


@pytest.mark.parametrize(
	"line", ["Call Bob 3pm tomorrow", "Pay rent 3pm today", "Call Bob 15:00 tomorrow"]
)
def test_a_time_beside_a_day_that_was_read_is_quoted_alone_and_told_the_rule (line: str) -> None:
	"""`SR#3998`, M-1 of the cold review of 2026-09-30: the note said a read day was not read.

	*Call Bob 3pm tomorrow* starts tomorrow - the day was read - and the note said *3pm tomorrow*
	was left because *that day was not read*. The day is read after the time is collected, so the
	token was cut before it was. **The time is quoted alone, and told the rule it missed.**
	"""

	read = _parse(line)
	said = subroutine.domain.capture.explain(read.unparsed) or ""

	assert read.starts_at is not None, read
	assert read.unparsed == (line.split()[2],), read.unparsed
	assert "that day was not read" not in said, said
	assert "a time is read after 'at', or straight after a day" in said, said


@pytest.mark.parametrize(
	("line", "left"),
	[
		("Meet Friday @bob ~1h at 10am", "Friday at 10am"),
		("Meet Friday +web at 10am", "Friday at 10am"),
		("Meet Friday #planning at 10am", "Friday at 10am"),
		("Meet Friday !2 at 10am", "Friday at 10am"),
	],
)
def test_a_note_quotes_only_words_the_title_keeps (line: str, left: str) -> None:
	"""`SR#3998`, M-1 of the cold review of 2026-09-30: the quoted token ran through read words.

	*Meet Friday @bob ~1h at 10am* is assigned and estimated, and the note said *Left as written:
	Friday @bob ~1h at 10am*. `SR#3896` promised the token is what the title holds. **It is**:
	every token a note quotes is in the title.
	"""

	read = _parse(line)

	assert left in read.unparsed, read.unparsed
	assert all(token in read.title for token in read.unparsed), (read.title, read.unparsed)


@pytest.mark.parametrize(
	"line",
	[
		"Gym every monday every friday",
		"Gym every monday and every friday",
		"Water plants every monday and feed cat every friday",
	],
)
def test_a_second_repeat_is_kept_in_the_title_and_said (line: str) -> None:
	"""`SR#4016`, M-17 of the cold review of 2026-09-30: a second repeat was dropped without a word.

	*Gym every monday every friday* repeated on Mondays with *every friday* gone from the title and
	no note, and *Gym every monday and every friday* was filed as *Gym every monday and*, with no
	repeat. **A line takes one repeat**: the second stays in the title, neither day is lost, and
	the note says why nothing was set.
	"""

	read = _parse(line)
	said = subroutine.domain.capture.explain(read.unparsed) or ""

	assert read.title == line, read
	assert read.recurrence is None, read
	assert "every friday" in read.unparsed, read.unparsed
	assert "a line takes one repeat" in said, said
	# `SR#4318` (3): and not told to put one at the end, which each of these lines already does.
	assert "at the end" not in said, said


@pytest.mark.parametrize(
	("line", "phrase", "how_many"),
	[
		("Gym every monday and thursday", "every monday and thursday", "neither"),
		("Gym every monday, wednesday and friday", "every monday, wednesday and friday", "none"),
		("Gym every monday, wednesday, and friday", "every monday, wednesday, and friday", "none"),
		("Gym every monday, thursday", "every monday, thursday", "neither"),
		("Pay rent every month on the 1st and 15th", "every month on the 1st and 15th", "neither"),
		(
			"Pay rent on the 1st and 15th of every month",
			"on the 1st and 15th of every month",
			"neither",
		),
		("Pay rent every month on the 1st and the 15th +home", "every month on the 1st and the 15th", "neither"),
	],
)
def test_a_repeat_on_several_days_is_left_as_written_and_said (
	line: str, phrase: str, how_many: str
) -> None:
	"""`SR#4147` and `SR#4145`, decided on `#3947`: a captured line's repeat is on one day.

	Each form was misread or passed in silence: *every monday and thursday* was told only that a
	line takes one repeat, the comma forms said nothing at all, and *on the 1st and 15th of every
	month* became *every month* with *of* ending the title, which the create then refused. **Held
	whole, nothing set, and said in the words the decision was taken on.**
	"""

	read = _parse(line)
	said = subroutine.domain.capture.explain(read.unparsed) or ""

	assert phrase in read.title, read
	assert (read.recurrence, read.due, read.starts_at) == (None, None, None), read
	assert f"Left as written: {phrase} - a repeat is read on one day, so {how_many} was set." in (
		said
	), said


def test_a_repeat_on_several_days_followed_by_words_sets_nothing () -> None:
	"""`SR#4147`: held whole wherever it is, and said only at the end, as an unread repeat is."""

	read = _parse("Pay rent on the 1st and 15th of every month, says Bob")

	assert read.title == "Pay rent on the 1st and 15th of every month, says Bob", read
	assert (read.recurrence, read.due, read.starts_at) == (None, None, None), read


@pytest.mark.parametrize(
	("line", "phrase", "rule"),
	[
		(
			"Gym every monday and thursday and friday",
			"every monday and thursday and friday",
			"FREQ=WEEKLY;BYDAY=MO,TH,FR",
		),
		(
			"Gym every other monday and thursday",
			"every other monday and thursday",
			"FREQ=WEEKLY;INTERVAL=2;BYDAY=MO,TH",
		),
		(
			"Gym every 2 weeks on monday and thursday",
			"every 2 weeks on monday and thursday",
			"FREQ=WEEKLY;INTERVAL=2;BYDAY=MO,TH",
		),
		(
			"Gym every week on monday and thursday",
			"every week on monday and thursday",
			"FREQ=WEEKLY;BYDAY=MO,TH",
		),
		(
			"Pay rent on the 1st and 3rd monday of every month",
			"on the 1st and 3rd monday of every month",
			"FREQ=MONTHLY;BYDAY=1MO,3MO",
		),
		(
			"Pay rent every month on the first and last friday",
			"every month on the first and last friday",
			"FREQ=MONTHLY;BYDAY=1FR,-1FR",
		),
		(
			"Gym every first and third monday",
			"every first and third monday",
			"FREQ=MONTHLY;BYDAY=1MO,3MO",
		),
		(
			"Pay rent every 2 months on the 1st and 15th",
			"every 2 months on the 1st and 15th",
			"FREQ=MONTHLY;INTERVAL=2;BYMONTHDAY=1,15",
		),
	],
)
def test_more_ways_of_writing_a_repeat_on_several_days_are_named (
	line: str, phrase: str, rule: str
) -> None:
	"""`SR#4318` (4), of the capture-note Lows of the cold review of 2026-10-03.

	Each was refused for a reason that was not the one - a time handed to a repeat, a qualifier
	only a month takes, a day of the month not said - and some were worse in a line: *Pay rent on the
	1st and 3rd monday of every month* repeated monthly as *Pay rent on the 1st and 3rd monday of*,
	*Gym every 2 weeks on monday and thursday* was filed as *Gym every 2 weeks and thursday* starting
	on the Monday, and *Gym every monday and thursday and friday* said nothing at all. **Held whole,
	said, and refused naming a rule a repeat can be given as.**
	"""

	read = _parse(line)
	said = subroutine.domain.capture.explain(read.unparsed) or ""

	assert read.title == line, read
	assert (read.recurrence, read.due, read.starts_at) == (None, None, None), read
	assert f"Left as written: {phrase} - a repeat is read on one day" in said, said

	with pytest.raises(subroutine.errors.ValidationError) as refused:
		subroutine.domain.recurrence.phrase(phrase)

	assert refused.value.hint == f"Give it as a rule instead: {rule}.", refused.value.hint
	assert subroutine.domain.recurrence.rule(rule).text is None, "the rule named is refused"


def test_a_repeat_on_several_days_names_only_a_rule_it_could_store () -> None:
	"""`SR#4318`: an interval no repeat may have is refused as one, not named as a rule to send."""

	with pytest.raises(subroutine.errors.ValidationError) as refused:
		subroutine.domain.recurrence.phrase("every 0 weeks on monday and thursday")

	assert "at least one unit apart" in str(refused.value.errors[0].message), refused.value


@pytest.mark.parametrize(
	"line",
	[
		"Standup every monday and thursday at 9am",
		"Standup at 9am every monday and thursday",
		"Standup every monday and thursday 9am",
		"Standup every monday and thursday at 9am +web #team",
	],
)
def test_a_time_with_a_repeat_on_several_days_does_not_take_its_note (line: str) -> None:
	"""`SR#4318` (1): *Standup every monday and thursday at 9am* said nothing about its days.

	Its one note was on the time - *a time after 'at' needs to be one a clock shows* - blaming a
	time a clock does show, where what stopped it was the days it was for. **The repeat's note is
	given**, since a time written with it is no words following it, any more than a tag is, **and the
	time is not quoted as though it were the fault.**
	"""

	read = _parse(line)
	said = subroutine.domain.capture.explain(read.unparsed) or ""

	assert "every monday and thursday" in read.title and "9am" in read.title, read
	assert (read.recurrence, read.due, read.starts_at) == (None, None, None), read
	assert read.unparsed == ("every monday and thursday",), read.unparsed
	assert "a repeat is read on one day, so neither was set." in said, said


@pytest.mark.parametrize(
	("line", "quoted"),
	[
		("Standup every monday and thursday at 9am in room 4", ("every monday and thursday",)),
		("Standup every monday and thursday in room 4", ("every monday and thursday",)),
		("Gym every monday and thursday morning at 7am", ("every monday and thursday", "at 7am")),
	],
	ids=["a time, then words", "words", "a word, then a time"],
)
def test_a_repeat_on_several_days_is_said_with_words_after_it (
	line: str, quoted: tuple[str, ...]
) -> None:
	"""`SR#4423`, R2-L22 (1) and (2) of the cold review of 2026-10-04: words after it, nothing said.

	A repeat on several days was reported only where nothing followed it, so *Standup every monday
	and thursday in room 4* kept its days in the title without a word, and *morning* took the note
	from *Gym every monday and thursday morning at 7am*. What the note says, that a repeat is read
	on one day, is as true with words after it.
	"""

	read = _parse(line)
	said = subroutine.domain.capture.explain(read.unparsed) or ""

	assert read.title == line and read.recurrence is None, read
	assert read.unparsed == quoted, read.unparsed
	assert "a repeat is read on one day, so neither was set." in said, said


@pytest.mark.parametrize(
	("line", "title"),
	[
		("every day.", ""),
		("every day!", ""),
		("Water the plants every day.)", "Water the plants.)"),
		("Water the plants (every day)", "Water the plants"),
		("Water the plants (every day).", "Water the plants."),
	],
)
def test_a_repeat_at_the_end_is_read_whatever_closes_it (line: str, title: str) -> None:
	"""`SR#4423`, R2-L22 (3): a title of a lone mark, and a repeat in brackets left unseen.

	*every day.* was filed as *.*; *every day.)* was refused as a phrase this does not know; and
	*Water the plants (every day)* kept its repeat in the title with no note at all, since a repeat
	begins a word. **Read, with the brackets around it taken too, and a title of only marks empty.**
	"""

	read = _parse(line)

	assert read.recurrence == "FREQ=DAILY", read
	assert read.title == title, read.title
	assert read.unparsed == (), read.unparsed


def test_a_repeat_in_brackets_mid_sentence_is_said_as_one () -> None:
	"""`SR#4423`: in the middle of a line it is given back, and its note names the repeat alone."""

	read = _parse("Plants (every day) and more")
	said = subroutine.domain.capture.explain(read.unparsed) or ""

	assert read.recurrence is None and read.title == "Plants (every day) and more", read
	assert read.unparsed == ("every day",), read.unparsed
	assert "because words follow it" in said, said


def test_a_time_after_a_second_repeat_is_not_quoted_from_inside_the_first () -> None:
	"""`SR#4318` (2): *Gym every monday and every friday at 7am* quoted *monday* twice.

	The notes were *every monday - read as part of the sentence...* and *monday and every friday at
	7am - a time is set on the day written with it, and that day was not read*: the second began
	inside the first and gave the second repeat as the day not read. **Both repeats are quoted, once
	each, and said to be two**, and the time goes with the repeat it was written with.
	"""

	read = _parse("Gym every monday and every friday at 7am")
	said = subroutine.domain.capture.explain(read.unparsed) or ""

	assert read.title == "Gym every monday and every friday at 7am", read
	assert read.unparsed == ("every monday", "every friday"), read.unparsed
	assert "a line takes one repeat." in said and "at the end" not in said, said

	# **Further from it, the time is quoted alone**, and not from inside a repeat given back.
	further = _parse("Gym every monday and every friday morning at 7am")

	assert "at 7am" in further.unparsed, further.unparsed
	assert not any(token.startswith("monday") for token in further.unparsed), further.unparsed


@pytest.mark.parametrize(
	"line",
	[
		"Gym every monday and thursday every friday",
		"Gym every monday and thursday, yoga every friday",
		"Yoga every friday and gym every monday and thursday",
		"Gym every monday and thursday, sparring every friday with Laurence",
	],
)
def test_a_repeat_beside_a_repeat_on_several_days_is_not_read (line: str) -> None:
	"""`SR#4340`: *Gym every monday and thursday every friday* repeated on Fridays.

	The several-day phrase was held aside before the repeat pass, so the phrase after it was read as
	the line's only repeat, its words gone from the title. **A line takes one repeat** (`SR#4016`),
	and one on several days is one: neither is read, both are said wherever they are, and the second
	is told a line takes one rather than to go at the end.
	"""

	read = _parse(line)
	said = subroutine.domain.capture.explain(read.unparsed) or ""

	assert read.title == line, read
	assert read.recurrence is None, read
	assert set(read.unparsed) == {"every monday and thursday", "every friday"}, read.unparsed
	assert "a repeat is read on one day" in said, said
	assert "a line takes one repeat." in said and "at the end" not in said, said


def test_a_note_on_a_repeat_left_in_the_sentence_says_only_what_failed () -> None:
	"""`SR#4318` (3): a line ending in a repeat was told to put one at the end.

	*Every day the pump should be checked every monday* was told *a line takes one repeat, and only
	where no words follow it. Put one at the end to make it a repeat*, about a line that ends in one.
	**Two repeats are told a line takes one, and one with words after it to go at the end.**
	"""

	two = _parse("Every day the pump should be checked every monday")
	one = _parse("Standup every monday at 9am, says Bob")
	said_two = subroutine.domain.capture.explain(two.unparsed) or ""
	said_one = subroutine.domain.capture.explain(one.unparsed) or ""

	assert two.unparsed == ("Every day", "every monday"), two.unparsed
	assert "a line takes one repeat." in said_two and "at the end" not in said_two, said_two
	assert "because words follow it. Put it at the end" in said_one, said_one
	assert "one repeat" not in said_one, said_one


@pytest.mark.parametrize(
	("written", "rule"),
	[
		("every monday and thursday", "FREQ=WEEKLY;BYDAY=MO,TH"),
		("every friday, monday and wednesday", "FREQ=WEEKLY;BYDAY=MO,WE,FR"),
		("every month on the 1st and 15th", "FREQ=MONTHLY;BYMONTHDAY=1,15"),
		("on the 15th and 1st of every month", "FREQ=MONTHLY;BYMONTHDAY=1,15"),
	],
)
def test_a_repeat_on_several_days_is_refused_naming_the_rule (written: str, rule: str) -> None:
	"""`SR#4147`: behind ``--repeat`` and the API, refused for being on several days.

	It was refused as a time of day handed to a repeat, and as not saying which day of the month.
	**Named for what it is, with the rule that does repeat on those days**, which those surfaces
	accept and describe in words capture will not read back.
	"""

	with pytest.raises(subroutine.errors.ValidationError) as refused:
		subroutine.domain.recurrence.phrase(written)

	assert "several days" in str(refused.value), refused.value
	assert refused.value.hint == f"Give it as a rule instead: {rule}.", refused.value.hint


def test_one_repeat_with_other_fields_after_it_is_still_read () -> None:
	"""`SR#4016`'s other side: a single repeat, and a deadline after it, are read as before."""

	read = _parse("Water plants every monday by friday")

	assert read.recurrence is not None and read.title == "Water plants", read
	assert read.due is not None, read


def test_a_bare_time_is_still_told_how_a_time_is_read () -> None:
	"""`SR#3896`: *Email Bob re: 3pm* is told the rule, and rightly, since it has no 'at'."""

	said = subroutine.domain.capture.explain(_parse("Email Bob re: 3pm").unparsed) or ""

	assert "a time is read after 'at', or straight after a day" in said, said


def test_a_time_beside_a_span_that_was_not_read_sets_nothing () -> None:
	"""`SR#3942`, L-10 of the cold review of 2026-09-28: a span refused whole left its time to today.

	*Conference October 2-12, 2024 at 9am* started today at 09:00, titled with the span, and its
	note spoke of the span alone. A span that is refused is a day the writer named, as a date left
	whole for its year is (`SR#3809`), so **the time beside it sets nothing**, and both are said.
	"""

	read = _parse("Conference October 2-12, 2024 at 9am")

	assert (read.starts_at, read.ends_at, read.due, read.snooze) == (None, None, None, None), read
	assert read.title == "Conference October 2-12, 2024 at 9am", read.title
	assert any("October 2-12, 2024" in one for one in read.unparsed), read.unparsed
	assert any(one.endswith("at 9am") for one in read.unparsed), read.unparsed


@pytest.mark.parametrize(
	("line", "rule", "title"),
	[
		("Water the plants every  monday", "FREQ=WEEKLY;BYDAY=MO", "Water the plants"),
		("Water the plants every  monday for the ferns", None, None),
	],
	ids=["at the end", "mid-sentence"],
)
def test_a_repeat_typed_with_two_spaces_is_read_or_given_back_whole (
	line: str, rule: str | None, title: str | None
) -> None:
	"""`SR#3942`: *every  monday* was stored while its note said it had not been read.

	The words a repeat used were measured on the line as they read with one space between them, so
	two spaces stopped the claim a character short, *every  monda*, and the repeat was given back as
	mid-sentence - with its rule kept, since that was matched by its text. **Claimed as far as the
	words reach, and given back by where they were**, so the line at the end is a repeat and the
	one in a sentence is not, whole.
	"""

	read = _parse(line)

	assert read.recurrence == rule, read
	# A title keeps one space where the line had two, as every one-line field does.
	assert read.title == (title or " ".join(line.split())), read.title

	if rule is None:
		assert "every  monday" in read.unparsed, read.unparsed


def test_a_time_beside_a_date_with_its_preposition_is_still_read () -> None:
	"""`SR#3763`'s control: *on 2 October at 3pm* is an appointment on 2 October, as it was."""

	read = _parse("Dentist on 2 October at 3pm")

	assert read.starts_at == datetime.datetime(2026, 10, 2, 15, 0), read
	assert read.title == "Dentist", read.title
	assert read.unparsed == (), read.unparsed


def test_a_span_refused_with_a_weekday_in_it_names_the_weekday_among_its_conditions () -> None:
	"""`SR#3766`, part 1: *from Friday 2 October to 12 October 2027* reads its first day in 2027.

	That is a Saturday, so the span is refused - rightly, since neither day is guessed - and the
	sentence listed everything a span needs except the weekday. It lists that too now.
	"""

	read = _parse("Trip from Friday 2 October to 12 October 2027")

	assert (read.starts_at, read.ends_at) == (None, None), read

	said = subroutine.domain.capture.explain(read.unparsed) or ""

	assert "any weekday written beside a date to fall on it" in said, said


def test_an_end_year_the_window_reads_only_from_today_is_still_the_one_written () -> None:
	"""`SR#3766`, part 2: an end year from 2068 to 2076 was read as counted, not as written.

	The end was read from today and from nine years back, where the window of years read ends at
	2067, so it answered only once and was taken for a counted year: capture refused the span
	while ``plan --until`` stored the same words as 2 October 2026 to 12 October 2070.
	"""

	read = _parse("Trip from 2 October to 12 October 2070")

	assert (read.starts_at, read.ends_at) == (
		datetime.date(2070, 10, 2), datetime.date(2070, 10, 12)
	), read
	assert read.unparsed == (), read.unparsed


def test_a_private_use_character_typed_in_a_line_comes_back_as_itself () -> None:
	"""`SR#3766`, part 3: U+E000 to U+E009 came back as digits, in the title and the tags.

	Capture hid the digits it set aside in those characters and turned every one back into a digit
	afterwards, so a pasted Nerd Fonts icon became a *1*. `55a23d8` blanks with spaces and hides
	nothing, which ended it; this holds it.
	"""

	icons = "".join(chr(0xE000 + offset) for offset in (1, 2, 3))
	read = _parse(f"Note {icons} here #x{chr(0xE005)}")

	assert read.title == f"Note {icons} here", read.title
	assert read.tags == (f"x{chr(0xE005)}",), read.tags


@pytest.mark.parametrize(
	("line", "left", "reason"),
	[
		("Party on 9999-12-31T23:00-05:00", "9999-12-31T23:00-05:00", "first or last day"),
		("Party by 9999-12-31T23:00-05:00", "9999-12-31T23:00-05:00", "first or last day"),
		("Party from 9999-12-31T23:00-05:00", "9999-12-31T23:00-05:00", "first or last day"),
		("Party on 0001-01-01T01:00+05:00", "0001-01-01T01:00+05:00", "first or last day"),
		("Party by 0001-01-01T01:00+05:00", "0001-01-01T01:00+05:00", "first or last day"),
		("Call on 2026-10-02T09:00+23:00", "2026-10-02T09:00+23:00", "from -12:00 to +14:00"),
		("Call by 2026-10-02T09:00+15:00", "2026-10-02T09:00+15:00", "from -12:00 to +14:00"),
	],
)
def test_a_moment_no_clock_could_have_written_is_left_as_written (
	line: str, left: str, reason: str
) -> None:
	"""`SR#3766`, parts 4 and 5, and decision `SR#3837`.

	An offset carrying a moment off the calendar raised from inside the parse, or answered 500 at
	the create; an offset no clock uses was taken at its word and moved the moment to another
	day. Both stay in the title now, and the note says which.
	"""

	read = _parse(line)

	assert read.title == line, read.title
	assert (read.starts_at, read.due, read.snooze) == (None, None, None), read
	assert read.unparsed == (left,), read.unparsed
	assert reason in (subroutine.domain.capture.explain(read.unparsed) or ""), read.unparsed


@pytest.mark.parametrize(
	("text", "start", "end"),
	[
		("Holiday in Dawlish 2-12 October 2027", (2027, 10, 2), (2027, 10, 12)),
		("Holiday in Dawlish October 2-12, 2027", (2027, 10, 2), (2027, 10, 12)),
		("Holiday in Dawlish from 2 to 12 October 2027", (2027, 10, 2), (2027, 10, 12)),
		("Holiday in Dawlish from 2 October 2027 to 12 October 2027", (2027, 10, 2), (2027, 10, 12)),
		("Holiday in Dawlish 30 September 2027 - 2 October 2027", (2027, 9, 30), (2027, 10, 2)),
		# **Written once, at the end, for both days**, as the month is in *2-12 October*.
		("Holiday in Dawlish from 2 October to 12 October 2027", (2027, 10, 2), (2027, 10, 12)),
		("Holiday in Dawlish 30 September-2 October 2027", (2027, 9, 30), (2027, 10, 2)),
		("Holiday in Dawlish from 28 December to 3 January 2028", (2027, 12, 28), (2028, 1, 3)),
		# **Written at the start**, and the end counted from it as it always was.
		("Holiday in Dawlish from 28 December 2027 to 3 January", (2027, 12, 28), (2028, 1, 3)),
		# **Counted back no further than eleven months** (`SR#3580`, Simon's rule of 2026-09-25):
		# one under way on the day it is said, one over the new year, and the last day the limit
		# allows.
		("Holiday in Dawlish from 1 July to 2026-07-31", (2026, 7, 1), (2026, 7, 31)),
		("Holiday in Dawlish from 28 December to 3 January 2027", (2026, 12, 28), (2027, 1, 3)),
		("Holiday in Dawlish from 30 November to 2026-10-30", (2025, 11, 30), (2026, 10, 30)),
		# **And a weekday in front that falls in the end's year** (`SR#3580`), which was refused
		# because the start was read from today first, where 2 October is a Friday.
		(
			"Holiday in Dawlish from Saturday 2 October to Tuesday 12 October 2027",
			(2027, 10, 2),
			(2027, 10, 12),
		),
	],
)
def test_a_year_written_in_a_span_dates_both_days (
	text: str, start: tuple[int, int, int], end: tuple[int, int, int]
) -> None:
	"""`SR#3316`, for spans: the year written after a span's dates was left in the title.

	*2-12 October 2027* read as this October with ``2027`` behind in the title, and *from 2
	October 2027 to 12 October 2027* fell apart altogether - into a defer to this October, with
	*2027 to 12 October 2027* left as words. A year written once, at the end, belongs to both
	days, as the month does.
	"""

	captured = _parse(text)

	assert captured.title == "Holiday in Dawlish", captured
	assert (captured.starts_at, captured.ends_at) == (
		datetime.date(*start), datetime.date(*end)
	), captured
	assert captured.snooze is None, "a span was read as the defer its first word also is"
	assert captured.unparsed == (), captured.unparsed


@pytest.mark.parametrize(
	("text", "start", "due"),
	[
		# **The case this was filed on** (`SR#1239`): said on 30 July, *20 July* has gone, so the
		# start is next year's and the deadline has to follow it there.
		("Prepare the slides on 20 July by 5 August", (2027, 7, 20), (2027, 8, 5)),
		("Prepare the slides by 5 August on 20 July", (2027, 7, 20), (2027, 8, 5)),
		# Thursday 30 July: Sunday is the 2nd, and the Friday after it the 7th.
		("Fix the boiler on sunday by friday", (2026, 8, 2), (2026, 8, 7)),
		("Fix the boiler by friday on sunday", (2026, 8, 2), (2026, 8, 7)),
		# A start from a bare day, and one from a span.
		("Pack the car tomorrow by thursday", (2026, 7, 31), (2026, 8, 6)),
		("Conference from 20 July to 5 August by 1 August", (2027, 7, 20), (2027, 8, 1)),
		# Counting the start, as a weekday counts today.
		("Fix the boiler on friday by friday", (2026, 7, 31), (2026, 7, 31)),
	],
)
def test_a_deadline_beside_a_start_is_counted_from_the_start (
	text: str, start: tuple[int, int, int], due: tuple[int, int, int]
) -> None:
	"""`SR#1239`: *on 15 September by 30 September* was due a year before its own start.

	Each date was the soonest counting today, apart, so a start that had to go to next year left
	its deadline behind - and a line said on a Thursday started on Sunday and was due the Friday
	before. **Counted from the start, as a span's end already is**, Simon's rule of 2026-09-17,
	and whichever way round the words are written.
	"""

	captured = _parse(text)

	assert (captured.starts_at, captured.due) == (datetime.date(*start), datetime.date(*due)), captured
	assert captured.due_is_all_day is True, captured


@pytest.mark.parametrize(
	("text", "due"),
	[
		# A deadline that names one day whatever sits beside it: before its start is what was said.
		("Fix the boiler on monday by tomorrow", datetime.date(2026, 7, 31)),
		("Fix the boiler on 2026-09-01 by 2026-08-30", "2026-08-30"),
		# A start already past does not pull the deadline back with it.
		("Fix the boiler on 2026-07-01 by friday", datetime.date(2026, 7, 31)),
		# 31 July next year is a Saturday, so the weekday pins this year's.
		("Fix the boiler on 1 october by friday 31 july", datetime.date(2026, 7, 31)),
		# Already after the start, so nothing is counted again - and *next friday* from Monday
		# would be a week later than the one said from today.
		("Fix the boiler on monday by next friday", datetime.date(2026, 8, 7)),
		("Fix the boiler on 3 august by 20 august", datetime.date(2026, 8, 20)),
	],
)
def test_a_deadline_that_is_not_a_search_is_left_as_written (text: str, due: object) -> None:
	"""The other half of `SR#1239`'s rule, and without it the fix over-reaches.

	Only a deadline that would come before its start is counted again, and only a weekday or a
	written date reads differently from there - so overdue work planned for next week, written
	with a day that is not a search, keeps the day it was given.
	"""

	captured = _parse(text)

	assert captured.title == "Fix the boiler", captured
	assert captured.due == due, captured


#: A deadline counted from the **defer** beside it (`SR#2854`), where read from today it
#: would fall before the item could be seen at all. This file's clock is Thursday 30 July 2026.
A_DEADLINE_AFTER_A_DEFER = (
	# The item's own shape: *15 july* has gone, so the defer is next year's - and the deadline
	# went with the year it was read in, a fortnight away, on an item hidden for twelve months.
	(
		"Chase the invoice from 15 july by 30 july",
		datetime.date(2027, 7, 15),
		datetime.date(2027, 7, 30),
	),
	# Weekdays, which is the commoner way to meet it: due the Friday after it appears rather
	# than the Friday before, which is a deadline that passes before anybody can see the item.
	(
		"Chase the invoice from sunday by friday",
		datetime.date(2026, 8, 2),
		datetime.date(2026, 8, 7),
	),
	# Whichever way round the words are written, as `SR#1239` has it for a start.
	(
		"Chase the invoice by friday from sunday",
		datetime.date(2026, 8, 2),
		datetime.date(2026, 8, 7),
	),
)


@pytest.mark.parametrize(
	("text", "snooze", "due"),
	A_DEADLINE_AFTER_A_DEFER,
	ids=[one[0] for one in A_DEADLINE_AFTER_A_DEFER],
)
def test_a_deadline_beside_a_defer_is_counted_from_the_defer (
	text: str, snooze: datetime.date, due: datetime.date
) -> None:
	"""`SR#2854`, Simon 2026-09-20: `SR#1239`'s rule reaches the other word that says when.

	`from` says an item begins to be *visible* then, and the two dates were read apart exactly
	as a start and a deadline were: *from 15 September by 30 September*, said on the 17th, filed
	something hidden for a year that went overdue in a fortnight, with nothing said.

	**A deadline that passes while an item is deferred is still ordinary** - that is why this
	was not folded into `SR#1239` - so only one that would fall *before* the defer is read
	again, which is the same condition a start carries.
	"""

	captured = _parse(text)

	assert captured.title == "Chase the invoice", captured
	assert (captured.snooze, captured.due) == (snooze, due), captured
	assert captured.due_is_all_day is True, captured


def test_a_deadline_beside_a_defer_that_is_not_a_search_is_left_as_written () -> None:
	"""The half that keeps `SR#2854` from over-reaching, as `SR#1239` has its own.

	*Tomorrow* names one day whatever sits beside it, so a deadline before the day an item
	appears is what the writer said - work you have put off looking at, and already late.
	"""

	captured = _parse("Chase the invoice from monday by tomorrow")

	assert captured.snooze == datetime.date(2026, 8, 3), captured
	assert captured.due == datetime.date(2026, 7, 31), captured


def test_a_start_decides_it_where_a_line_names_a_defer_too () -> None:
	"""`SR#2854`: a deadline belongs to the work rather than to the hiding.

	Both words are in the line, so which one the deadline is counted from has to be decided
	rather than left to whichever the parser happens to read first.
	"""

	captured = _parse("Chase the invoice on monday from friday by sunday")

	assert captured.starts_at == datetime.date(2026, 8, 3), captured
	assert captured.snooze == datetime.date(2026, 7, 31), captured
	# Counted from Monday the 3rd, so the Sunday after it rather than the 2nd.
	assert captured.due == datetime.date(2026, 8, 9), captured


def test_a_bare_from_is_still_a_defer () -> None:
	"""The other half of the rule: with nothing after its date, ``from`` hides the item as before."""

	captured = _parse("Chase the invoice from 2 October")

	assert captured.snooze == datetime.date(2026, 10, 2), captured
	assert (captured.starts_at, captured.ends_at) == (None, None), captured


@pytest.mark.parametrize(
	"text",
	[
		"Holiday in Dawlish 12\u20132 October",
		"Holiday in Dawlish from 2026-10-12 to 2026-10-02",
		"Holiday in Dawlish from 30 to 31 September",
		# **The month on both sides** (`SR#2883`), which is the only way to reach the reader
		# that refused rather than reporting - so every case above avoided it.
		"Holiday in Dawlish from 1 April to 31 April",
		# **A backwards span of two written dates** (`SR#2884`): counted from the start, the end
		# was found eleven months on and stored without a word.
		"Holiday in Dawlish from 12 October to 2 October",
		# **A day that does not come round within a year**: a 29 February, found in the next
		# leap year, from a start in its own month and from one before it.
		"Holiday in Dawlish from 20 February to 29 February",
		"Holiday in Dawlish from 15 January to 29 February",
		"Holiday in Dawlish 20\u201329 February",
		# **The first day not real, in each form** (`SR#2897`): every case above refused on its
		# order or its end, so neither refusal of a start nothing can read was reached.
		"Holiday in Dawlish from 31 to 31 November",
		"Holiday in Dawlish from 31 November to 2 December",
		# **A year written once, at the end** (`SR#3316`): counted back from it, a start later in
		# the end's own month lands a year early, which is a span running backwards.
		"Holiday in Dawlish from 13 October to 12 October 2027",
		"Holiday in Dawlish 12-2 October 2027",
		# **A start counted back further than eleven months** (`SR#3580`, Simon's rule of
		# 2026-09-25): the item's own line, a trip written backwards that was stored as one begun
		# eleven months before; two of nearly a year; and the first day past the limit.
		"Holiday in Dawlish from 3 November to 2026-10-30",
		"Holiday in Dawlish from 1 March to 2027-02-28",
		"Holiday in Dawlish from 1 September to 31 August 2027",
		"Holiday in Dawlish from 29 November to 2026-10-30",
		# **And a weekday that does not fall in the end's year** (`SR#3580`): 2 October 2027 is a
		# Saturday, so this named 2026 by its weekday and 2027 by its year, and took 2026 silently.
		"Holiday in Dawlish from Friday 2 October to Tuesday 12 October 2027",
	],
)
def test_a_span_that_cannot_be_read_is_said_and_sets_nothing (text: str) -> None:
	"""A span running backwards, or naming a day its month has not got, is reported.

	**And nothing else may take it**, which is the half that matters: left to the date rules,
	``from 2026-10-12`` would become exactly the defer this reading exists to stop.

	**And it is told what is wrong with it** (`SR#2886`). Every case here was being explained as
	a time - *"a time is read after 'at'"* - about a line with no clock in it.
	"""

	captured = _parse(text)

	assert captured.title == text, captured
	assert (captured.starts_at, captured.ends_at, captured.snooze) == (None, None, None), captured
	assert captured.unparsed, f"an unreadable span was not reported: {captured}"

	said = subroutine.domain.capture.explain(captured.unparsed) or ""

	assert "a span needs its first day before its last" in said, said
	assert "a time is read" not in said, f"a span was explained as a time: {said}"


def test_a_span_inside_a_repeat_this_cannot_read_leaves_the_repeat_whole () -> None:
	"""`SR#2897`: the span grammar steps round a repeat's words, and no line had asked it to.

	*every June 1-5* is a repeat this grammar cannot read, so its words are reserved, and a span
	matches *June 1-5* inside them. **Without the check the span took them**: *every* was left as
	the title, a start and an end were set for next June, and *every June* was reported - a
	yearly thing stored as one holiday. With it, the line is kept whole and sets nothing.
	"""

	captured = _parse("every June 1-5")

	assert captured.title == "every June 1-5", captured
	assert (captured.starts_at, captured.ends_at) == (None, None), captured


@pytest.mark.parametrize(
	("text", "span"),
	[
		# The item's own line: a defer to the 2nd, half the line in the title, nothing said.
		(
			"Workshop from 2026-10-02T09:00 to 2026-10-12T17:00",
			"from 2026-10-02T09:00 to 2026-10-12T17:00",
		),
		# And the forms that never reached the span grammar at all, each a defer the same way.
		(
			"Workshop from 2026-10-02 09:00 to 2026-10-12 17:00",
			"from 2026-10-02 09:00 to 2026-10-12 17:00",
		),
		(
			"Workshop from 2 October 09:00 to 12 October 17:00",
			"from 2 October 09:00 to 12 October 17:00",
		),
		(
			"Workshop from 2 October at 9am to 12 October at 5pm",
			"from 2 October at 9am to 12 October at 5pm",
		),
		("Offsite from Monday 9am until Friday 5pm", "from Monday 9am until Friday 5pm"),
		# **`SR#675` took one line out of this table**: *from 2 October 09:00 to 17:00* names
		# one day and two times, which is an appointment and is read. `A_RANGE` pins it.
	],
)
def test_a_span_with_times_of_day_is_kept_whole_and_said (text: str, span: str) -> None:
	"""`SR#2894`, Simon 2026-09-19: a span of two timed days is not read yet, and it is said.

	Left to the date rules it became a defer - ``from`` is one - which hid the item until the
	start, with the rest of the line in its title and nothing reported. **Kept whole and
	reported instead**, as a span this cannot read already is, and explained as what it is:
	neither a problem with a time nor days out of order.

	**`SR#675` narrowed what is held back and the sentence with it.** One day carrying two
	times is an appointment now, so *a span with times of day is not read yet* had become
	false of half of what it was said about. Two timed days is what is left, and saying so is
	what keeps a reader from concluding that no time is ever read.
	"""

	captured = _parse(text)

	assert captured.title == text, captured
	assert (captured.starts_at, captured.ends_at, captured.snooze) == (None, None, None), captured
	assert captured.unparsed == (span,), captured

	said = subroutine.domain.capture.explain(captured.unparsed) or ""

	assert "a time on each of two days is not read yet" in said, said
	assert "a time is read" not in said and "first day before its last" not in said, said


def test_a_line_that_is_not_a_span_with_times_of_day_reads_as_it_did () -> None:
	"""`SR#2894`'s edges: what the held-back reading must not take.

	A day and a range of times after ``on`` plans the day; a ``from`` with one time and no end is
	a defer at that time; a span of whole days is a span; and a day with a time is a start. Each
	is how the line read before, and holding any of them back would lose a field it reads.
	"""

	standup = _parse("Standup on Monday at 9am - 10am")
	call = _parse("Call from 2 October at 3pm")
	holiday = _parse("Holiday from 2 to 12 October")
	meeting = _parse("Meeting on 2 October at 3pm")

	assert standup.starts_at is not None and standup.snooze is None, standup
	assert call.snooze is not None and call.title == "Call", call
	assert (holiday.starts_at, holiday.ends_at) == (
		datetime.date(2026, 10, 2), datetime.date(2026, 10, 12)
	), holiday
	assert meeting.starts_at is not None and meeting.title == "Meeting", meeting


def test_days_joined_by_a_word_are_prose_without_an_opening_word () -> None:
	"""Only a dash joins two days on its own, and a weekday needs ``from`` or ``on`` in front.

	*Read pages 2 to 12 October* is not somebody's holiday, and neither is *Standup
	Monday\u2013Friday*, so both keep every word.
	"""

	for text in ("Read pages 2 to 12 October", "Standup Monday\u2013Friday"):
		captured = _parse(text)

		assert captured.title == text, captured
		assert (captured.starts_at, captured.ends_at) == (None, None), captured


def test_a_time_on_a_span_of_days_goes_back_into_the_title () -> None:
	"""One flag describes both ends of a span (decision `SR#1235` §2), so a clock is not put on one.

	An appointment's end time is `SR#675`'s. Here the time is given back and said, which is
	§6.13 rule 1's answer to a word that was read and not used.
	"""

	captured = _parse("Holiday in Dawlish from 2 to 12 October at 9am")

	assert (captured.starts_at, captured.ends_at) == (
		datetime.date(2026, 10, 2), datetime.date(2026, 10, 12)
	), captured
	assert captured.starts_is_all_day is True, captured
	assert "9am" in captured.title, captured
	assert captured.unparsed, captured


@pytest.mark.parametrize(
	("text", "snooze"),
	[
		# **The item's own line** (`SR#3581`): nine o'clock five hours west was read as an
		# appointment running to five the next morning, with the defer and the offset both lost.
		("Workshop from 2026-10-02T09:00-05:00", "2026-10-02T09:00-05:00"),
		# And every other offset, each read all along - one rule for all of them now.
		("Workshop from 2026-10-02T09:00+05:00", "2026-10-02T09:00+05:00"),
		("Workshop from 2026-10-02T09:00-0500", "2026-10-02T09:00-0500"),
		("Workshop from 2026-10-02T09:00Z", "2026-10-02T09:00Z"),
		("Workshop from 2026-10-02T09:00:00-05:00", "2026-10-02T09:00:00-05:00"),
		# **A space makes one moment only where nothing else could be meant**: with its seconds,
		# or with an offset no range could be.
		("Workshop from 2026-10-02 09:00:00-05:00", "2026-10-02 09:00:00-05:00"),
		("Workshop from 2026-10-02 09:00+05:00", "2026-10-02 09:00+05:00"),
	],
)
def test_an_iso_time_keeps_its_utc_offset (text: str, snooze: str) -> None:
	"""`SR#3581`: a negative offset with a colon was read as the end of an appointment.

	`SR#3157` let an ISO day carry its first time after a ``T``, and the appointment pattern then
	took the offset's hyphen for its joint - the one spelling of an offset that looks like a range.
	It is a line an agent writes.
	"""

	captured = _parse(text)

	assert (captured.title, captured.snooze) == ("Workshop", snooze), captured
	assert (captured.starts_at, captured.ends_at) == (None, None), captured
	assert captured.unparsed == (), captured.unparsed


@pytest.mark.parametrize(
	("text", "written"),
	[
		# **With a space, the day is a day like any other** (`SR#3581`), so a time and a dash after
		# it read as they do after *2 October*. The review read this line as an offset; the reading
		# it has now is the one every spelling of that day shares, overnight shift included.
		("Workshop from 2026-10-02 09:00-05:00", "Workshop from 2 October 09:00-05:00"),
		("Night shift from 2026-10-02 22:00-02:00", "Night shift from 2 October 22:00-02:00"),
		# **And beside ``on``** (`SR#3629`), where the whole of it was taken for a time and an
		# offset and then cut to its day.
		("Standup on 2026-10-02 09:00-10:00", "Standup on 2 October 09:00-10:00"),
		("Standup on 2026-10-02 09:00", "Standup on 2 October 09:00"),
	],
)
def test_an_iso_day_written_with_a_space_takes_a_time_as_any_day_does (
	text: str, written: str
) -> None:
	"""`SR#3581` and `SR#3629`: one day written two ways is one reading."""

	iso, spelled = _parse(text), _parse(written)

	assert iso.starts_at is not None, iso
	assert (iso.title, iso.starts_at, iso.ends_at, iso.starts_is_all_day) == (
		spelled.title, spelled.starts_at, spelled.ends_at, spelled.starts_is_all_day
	), (iso, spelled)
	assert iso.unparsed == spelled.unparsed == (), (iso.unparsed, spelled.unparsed)


@pytest.mark.parametrize(
	("text", "starts_at"),
	[
		# **The item's own lines** (`SR#3629`): each was cut to its day and stored all-day, with the
		# time and the offset gone from the title and nothing said.
		("Workshop on 2026-10-02T09:00", "2026-10-02T09:00"),
		("Workshop on 2026-10-02T09:00-05:00", "2026-10-02T09:00-05:00"),
		("Workshop on 2026-10-02T09:00Z", "2026-10-02T09:00Z"),
		("Workshop on 2026-10-02 09:00:00-05:00", "2026-10-02 09:00:00-05:00"),
	],
)
def test_a_start_written_with_its_time_keeps_it (text: str, starts_at: str) -> None:
	"""`SR#3629`: a deadline and a defer kept a time written in ISO, and a start threw it away.

	Kept as written, as theirs are, for the create to read where the writer is - which
	``tests/test_api_tasks.py`` drives through to the instant stored.
	"""

	captured = _parse(text)

	assert (captured.title, captured.starts_at) == ("Workshop", starts_at), captured
	assert captured.starts_is_all_day is not True, "a start with a time was marked all-day"
	assert captured.unparsed == (), captured.unparsed


def test_a_clock_beside_a_start_that_has_one_is_said () -> None:
	"""`SR#3629`: the start already names nine o'clock, so ten is put nowhere, and said."""

	captured = _parse("Workshop on 2026-10-02T09:00 at 10am")

	assert captured.starts_at == "2026-10-02T09:00", captured
	assert captured.unparsed == ("at 10am",), captured.unparsed
	assert "at 10am" in captured.title, captured


@pytest.mark.parametrize(
	("text", "left"),
	[
		# **A day that year has not got** (`SR#3582`), handed on whole for the create to refuse -
		# so a typo refused the whole line, the product's first way in, as `SR#2883` found of a
		# span - and raised from inside the capture where it set a start.
		("Ship the beta by 29 February 2027", "29 February 2027"),
		("Ship the beta on 29 February 2027", "29 February 2027"),
		("Ship the beta from 29 February 2027", "29 February 2027"),
		# **And a day no year has**, handed on the same way for longer.
		("Ship the beta by 31 April", "31 April"),
		("Ship the beta on 31 April", "31 April"),
	],
)
def test_a_written_date_no_calendar_has_is_reported_and_sets_nothing (
	text: str, left: str
) -> None:
	"""`SR#3582`: a date written out is this grammar's own, and one naming no day is said.

	A weekday contradicting its date (`SR#2116`) and a span with a day its month has not got
	(`SR#2883`) were read this way already; a single date was the one still handed on.
	"""

	captured = _parse(text)

	assert captured.title == text, captured
	assert (captured.due, captured.starts_at, captured.snooze) == (None, None, None), captured
	assert captured.unparsed == (left,), captured.unparsed

	said = subroutine.domain.capture.explain(captured.unparsed) or ""

	assert "the calendar has no such day" in said, said
	assert "a time is read" not in said, f"a date was explained as a time: {said}"


def test_a_time_beside_a_date_that_names_no_day_is_not_put_on_today () -> None:
	"""`SR#3582`: reporting the date alone would have filed a start of today at nine.

	A time beside no date is today's, and this one was written beside a date - one the grammar
	could not read, which is a day named all the same, as a bare weekday is.
	"""

	captured = _parse("Standup on 31 April at 9am")

	assert (captured.starts_at, captured.due, captured.snooze) == (None, None, None), captured
	assert captured.title == "Standup on 31 April at 9am", captured
	assert captured.unparsed == ("31 April", "at 9am"), captured.unparsed


def test_an_em_dash_between_two_times_is_read_as_a_hyphen_is () -> None:
	"""`SR#3582`: *on monday 12:30\u20141:30* set a start at 12:30 and left the rest in the title.

	A single time declines to take half of a range, so a range the grammar cannot read is said
	whole - and the class naming the dashes a range is joined by had the hyphen and the en dash.
	"""

	hyphen = _parse("Lunch on monday 12:30-1:30")

	for dash in ("\u2013", "\u2014"):
		read = _parse(f"Lunch on monday 12:30{dash}1:30")

		assert (read.starts_at, read.ends_at, read.starts_is_all_day) == (
			hyphen.starts_at, hyphen.ends_at, hyphen.starts_is_all_day
		), (dash, read)
		assert read.title == hyphen.title.replace("-", dash), (dash, read)
		assert read.unparsed == hyphen.unparsed, (dash, read)


def test_a_date_set_aside_for_its_year_is_not_read_across () -> None:
	"""`SR#3901`: a date left whole for its year was blanked to spaces, and rules read across them.

	*Tax return due by 31 January 2024 tomorrow* was due tomorrow, with *due* gone from its title;
	*Call Bob tomorrow 5 March 2024* planned tomorrow, which was not the last word; and a note
	built across the gap showed it. **Reserved from the start, so no rule reads across it.**
	"""

	due = _parse("Tax return due by 31 January 2024 tomorrow")

	assert due.title == "Tax return due by 31 January 2024", due
	assert due.due is None, due
	assert due.starts_at == NOW.date() + datetime.timedelta(days=1), due

	called = _parse("Call Bob tomorrow 5 March 2024")

	assert called.title == "Call Bob tomorrow 5 March 2024", called
	assert called.starts_at is None, called

	workshop = _parse("Workshop from 5 March 2024 at 9am until 6 March 2024 at 5pm")
	said = subroutine.domain.capture.explain(workshop.unparsed) or ""

	assert not any("  " in token for token in workshop.unparsed), workshop.unparsed
	assert "  " not in said, said
	assert workshop.title == "Workshop from 5 March 2024 at 9am until 6 March 2024 at 5pm", workshop


def test_a_captured_deadline_off_the_calendar_is_left_where_a_start_is_read () -> None:
	"""`SR#3900`: a deadline is a day's last moment, and a start or a deferral its first.

	*by 9999-12-31* ends where a reader fourteen hours east of London cannot show it, and was handed
	on to be refused whole at the create; the same day to start or defer from stands.
	"""

	due = _parse("Deliver by 9999-12-31")
	said = subroutine.domain.capture.explain(due.unparsed) or ""

	assert due.due is None and due.title == "Deliver by 9999-12-31", due
	assert "first or last day" in said, said

	assert _parse("Workshop from 9999-12-31").snooze == "9999-12-31"


@pytest.mark.parametrize(
	("text", "read"),
	[
		# **A weekday counted from the calendar's last day** (`SR#3582`): no Tuesday follows it, so
		# the deadline keeps the reading it had from today, as a written date's always did.
		(
			"Workshop from 9999-12-31 by tuesday",
			{"snooze": "9999-12-31", "due": datetime.date(2026, 8, 4)},
		),
		(
			"Workshop on 9999-12-31 by next tuesday",
			{"starts_at": datetime.date(9999, 12, 31), "due": datetime.date(2026, 8, 4)},
		),
		# **A range to the next morning, which the calendar has not got**: the day stands, and the
		# times are given back and said.
		(
			"Workshop on 9999-12-31 at 11pm til 1am",
			{"starts_at": datetime.date(9999, 12, 31), "unparsed": ("at 11pm til 1am",)},
		),
		# And the forms that cannot stand at all, kept whole and said.
		("Workshop from 9999-12-31 9pm to 1am", {"unparsed": ("from 9999-12-31 9pm to 1am",)}),
		("Workshop from 9999-12-31 to saturday", {"unparsed": ("from 9999-12-31 to saturday",)}),
		# **A span on the last day there is**, whose anniversary is past the calendar too.
		(
			"Holiday from 9999-12-31 to 31 December",
			{"starts_at": datetime.date(9999, 12, 31), "ends_at": datetime.date(9999, 12, 31)},
		),
	],
)
def test_a_line_at_the_end_of_the_calendar_is_read_rather_than_raised (
	text: str, read: dict[str, object]
) -> None:
	"""`SR#3582`: each of these raised from inside the capture, and filing one was a 500.

	Absurd and typeable, as `SR#3157`'s first year was: a weekday, an anniversary and a next
	morning each asked for a day after 31 December 9999.
	"""

	captured = _parse(text)

	for field, expected in read.items():
		assert getattr(captured, field) == expected, (field, captured)

