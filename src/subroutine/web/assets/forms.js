/*
	Everything a reader types into — the fields, the capture line, the editor — and the
	listing that carries the controls narrowing it.

	**Split out of `app.js` by `#1849`**, which moved 10,286 lines into thirteen modules and
	changed nothing about what any of them do. Read `app.js` for what the whole app is; this
	file is one layer of it.
*/

import { render } from "preact";
import { html } from "./html.js";
import { answers, frame } from "./address.js";
import {
	DEFAULT_ORDER, calendarDay, day, named, offeredOrders, ranksAreNews,
} from "./dates.js";
import { Written } from "./detail.js";
import { followed } from "./grouping.js";
import { Icon, when } from "./marks.js";
import {
	filableFor, notOffered, offered, prioritisedSentence, rankedByPriority,
} from "./places.js";
import { edited, fromItem, readForm, sent, written } from "./requests.js";
import { Row } from "./rows.js";

/*
	The two axes of §6.3, **with which way they run said out loud** (`#770`).

	*5 = most important/urgent. Higher is more* — Appendix A settled it as ambiguity A1, because
	every `gte` filter depends on the answer. A bare 1–5 says none of that, and a reader who
	guesses the other way files their whole backlog upside down and is never told.

	**Ascending, so the number stays the thing.** `!4/3` is how a priority is written at a
	terminal, in a captured line, in `Facts` and in every listing; a control that put 5 at the
	top would be the one place the scale reads backwards, and the words already fix the
	direction without moving anything.
*/
export const PRIORITIES = [
	{ value: 1, label: "1 - Very low" },
	{ value: 2, label: "2 - Low" },
	{ value: 3, label: "3 - Medium" },
	{ value: 4, label: "4 - High" },
	{ value: 5, label: "5 - Very high" },
];

/*
	**Four date fields, kept apart on purpose, in the words `subroutine explain dates` uses.**

	`#769`: this said *Starts*, which is the one reading `snoozed_until` explicitly is not. Appendix
	A's ambiguity A4 asked whether it means *work starts then*, *hide until then* or *earliest
	permitted start*, and settled it as a **defer** — the task is not actionable before it and
	views hide it by default (§6.5).

	So the browser was a second copy of a vocabulary that disagreed with the first, on the one
	surface with no `explain` to check against: a terminal reader can ask and a browser reader
	has only the label. `cli/topics.py` is the original and a test holds these against it.

	**Left to right is chronological** — starts and until, then deferred until, then due. The
	defer is the odd member and is meant to look it: three of these say when the work happens
	and one says when you want to be bothered about it.

	**Until sits beside Starts because the two are one span** (`#1238`). An end has no all-day
	flag of its own (decision `#1235` §2), so a start and its end are timed together or not at
	all, and the service refuses a pair that disagrees rather than this form offering a second
	switch that would make that state look available.
*/
/*
	The dates, and **which of them can carry a time** — `#798`.

	Simon, driving `#755`: *"My appointment starts at 14:00 and finishes at 15:00 but I cannot
	express that via the UI."* Every control was `<input type="date">`, which is a day and
	nothing else, on a product whose agenda has an appointment bucket.

	**The instance was never the limit.** `schedule.interpret` already reads both shapes and
	derives the flag from which it was given — measured: `2026-08-17` becomes the last instant
	of that day with `all_day` true, and `2026-08-17T14:00` becomes that minute with `all_day`
	false. So this is a control, and the `*_is_all_day` columns go on being written by the
	server from what it was sent.

	**Every one carries a time since `#854`**, and the end since `#1238`. `starts` used to be the exception, because the
	column behind it was a bare `DATE` — and Simon read the missing time picker as an
	inconsistency, which it was. The model was the limit rather than the form, and the note
	here said so; the column is an instant now, so the exception is gone and an appointment
	starting at 14:00 can say so.
*/
export const DATE_FIELDS = [
	["starts", "Starts", "When it begins. This is what 'agenda' shows.", true],
	["ends", "Until", "When it is over, for something that lasts a while.", true],
	["snooze", "Deferred until", "The task does not appear at all before this.", true],
	["due", "Due", "A deadline. The date something has to be finished by.", true],
];

/*
	The fields whose control is a day *and* a time — read off `DATE_FIELDS` so the form and the
	request body cannot disagree about which is which (`#798`).

	**Declared here rather than beside `SAID_AS_WRITTEN`**, because a `const` initialiser runs
	where it is written: above the table it reads, this is the temporal dead zone and the whole
	app throws on import. `filed` and `edited` read it inside a function body, so they are free
	to sit anywhere. That is `#643` — a blank page from a declaration order — one module later.
*/
export const TIMED = DATE_FIELDS.filter(([, , , time]) => time).map(([name]) => name);

export function Fields ({
	busy, vocabulary, projects, members, project, values, reading, onReading,
	/* The prioritised project's address, so the dropdown can mark it (`#986`). */
	prioritised = null,
	/* Which prose box is being previewed and what it held when the button was pressed — one
	   answer for the whole page, in `App`, like every other piece of state here (`#776`). */
	previewing = null, onPreviewing = null, where = null,
}) {
	/*
		Every field beyond the one that names the item — shared by adding and editing (`#757`).

		**One block, because they are one form.** The item Simon wrote asks for *the same form*,
		and the alternative was two copies of thirteen controls whose only difference is what
		they start out holding. Two copies of one rule is this codebase's signature defect, and
		a control present on one and missing from the other would be invisible from either side.

		**What differs between the two is not here**: the line above (a capture box against a
		title), and what an empty control *means* on the way out. Creating omits it, because the
		endpoint refuses an empty string by name; editing sends `null`, because §8.3 says a field
		left out is unchanged and only an explicit null clears it. `filed` and `edited` are those
		two rules, both pure, and neither belongs in markup.

		**`defaultValue` rather than `value`, measured.** It renders as the `value` *attribute*,
		which is what an uncontrolled input reads once and then leaves alone — so a re-render
		while somebody is typing cannot reach in and reset what they have written. `#657` will
		make that a real event rather than a theoretical one: the page polls, and an item open on
		screen is about to start updating itself underneath an open form.
	*/
	const held = values || {};

	const day = ([name, label, hint, timed]) => html`
		<label key=${name}><span>${label}</span>
			<span class="when">
				<input class="field" type="date" name=${name} disabled=${busy}
					defaultValue=${held[name] || ""} />
				${timed && html`
					<input class="field" type="time" name=${`${name}_time`} disabled=${busy}
						aria-label=${`${label}, time`} defaultValue=${held[`${name}_time`] || ""} />
				`}
			</span>
			<small>${hint}</small></label>
	`;

	const rank = (name, label) => html`
		<label><span>${label}</span>
			<select class="field" name=${name} disabled=${busy}>
				<option value="" selected=${!held[name]}>-</option>
				${PRIORITIES.map((one) => html`
					<option key=${one.value} value=${one.value}
						selected=${String(held[name]) === String(one.value)}>${one.label}</option>
				`)}
			</select></label>
	`;

	/*
		**Each option says whether it is the one the control shows unless somebody chooses** (`#4025`,
		L-6 (2) of the cold review of 2026-09-30), by the rule that selects it. A sub-task's project is
		its parent's, so the add form sends its Project control beside a parent only where the reader
		changed it from this (`#3769`). That was a snapshot of the value taken when the select was first
		attached - empty, where *More* opened before the projects arrived - so a sub-task sent the
		default it later showed, and was refused. Marked as drawn now, it cannot go stale.
	*/
	const vocabularySelect = (name, label, options) => html`
		<label><span>${label}</span>
			<select class="field" name=${name} disabled=${busy || options.length === 0}>
				${options.map((one) => {
					const chosen = held[name] ? held[name] === one.key : Boolean(one.chosen);

					return html`
						<option key=${one.key} value=${one.key} selected=${chosen}
							data-chosen=${String(chosen)}>
							${one.label}</option>
					`;
				})}
			</select></label>
	`;

	return html`
		<fieldset class="details">
			<legend>Everything else</legend>

			<${Written} name="description" label="Description" rows="3" busy=${busy}
				value=${held.description || ""} where=${where}
				previewing=${previewing} onPreviewing=${onPreviewing} />

			${/* **The Inbox is named rather than left blank**, because it is where an item with
			     no project goes — a blank option here would be a control whose effect the
			     reader has to already know. Which entry is chosen is `filableFor`, which is
			     pure: *the project defaults from the address* is a closing condition of `#756`,
			     and a claim nothing could check while it was an expression buried in markup. */ null}
			${vocabularySelect("project", "Project",
				filableFor(projects, held.project || project, prioritised))}

			${vocabularySelect("type", "Type", offered(vocabulary && vocabulary.item_types, "task"))}
			${/* **Narrowed to what this project offers** (`#1029`). The project the form is
			     filing into is what decides, which is why the whole address goes in — and it is
			     read live from `held`, so choosing a different project re-narrows the statuses
			     in the same render. `held.status` is what an item being edited is in now, and
			     is offered whatever the project says. */ null}
			${vocabularySelect("status", "Status", offered(
				vocabulary && vocabulary.statuses, "task",
				notOffered(projects, held.project || project, "task"), held.status
			))}

			<label><span>Assignee</span>
				<select class="field" name="assignee" disabled=${busy}>
					<option value="" selected=${!held.assignee}>Nobody</option>
					${(members || []).map((one) => html`
						<option key=${one.username} value=${one.username}
							selected=${held.assignee === one.username}>${one.label}</option>
					`)}
					${/* **The assignee it holds, where the roster cannot offer them**
					     (`SR#5302`, M-14 of the cold review of 2026-11-11). Without it the
					     select took *Nobody*, and a save for any other reason unassigned them,
					     saying nothing. */ null}
					${heldBeyond(held.assignee, members)}
				</select></label>

			${rank("importance", "Importance")}
			${rank("urgency", "Urgency")}

			<label><span>Estimate</span>
				<input class="field" name="estimate" disabled=${busy} placeholder="2h, 90m, 1w2d"
					defaultValue=${held.estimate || ""} /></label>

			${/*
				**Every date is a day, and a time beside it where one means something** (`#798`).

				The all-day flag follows rather than being a control of its own. Measured:
				`due: "2026-08-14"` is stored as the end of that day with `due_is_all_day: true`,
				and `due: "2026-08-14T15:00"` is stored at 15:00 and not all-day — one field,
				both meanings, decided by what arrives.

				**Two controls rather than `datetime-local`**, and the reason is the one this
				comment used to give for having no time at all: that control forces a time on
				every deadline, and a person writing *by Friday* would have to invent one. A
				time input left empty is a day, which is the ordinary case unharmed.

				**And the sentence this replaces was wrong.** It said *a time of day is what the
				capture line is for* — `#797` measured that the capture line cannot read a time
				either, so the argument rested on a channel that does not exist. Simon found the
				consequence by trying to write down a dentist appointment.
			*/ null}
			${DATE_FIELDS.map(day)}

			${/*
				**One box for the whole relation** — `#2201`, Simon 2026-09-07: *"if it has a
				parent, it should be displayed, with an option to remove it. Otherwise … I
				should be able to enter a ticket number."* Prefilled with what it is filed
				under, and **emptying it is the remove** — a separate button would be a second
				control for one field, and a reader who has just cleared a box and pressed Save
				has already said what they meant.

				**`#7` and `7` both**, because that is how the number is printed everywhere
				(§6.2) and a shell eats the sigil, so people have learned to type it bare.

				**The browser checks the shape and nothing else.** Whether it is the right kind
				and whether it would make a cycle are refused in the domain, with a sentence
				naming what is wrong — and a second implementation here is what `#925` and
				`#1420` refuse. It could not do the cycle check anyway without fetching the
				tree.
			*/ null}
			<label><span>Parent</span>
				<input class="field" name="parent" disabled=${busy}
					defaultValue=${held.parent || ""} />
				<small>The number of the item this is filed under. Empty for none.</small></label>

			<label class="wide"><span>Tags</span>
				<input class="field" name="tags" disabled=${busy} placeholder="health, admin"
					defaultValue=${held.tags || ""} /></label>

			<${Repeats} busy=${busy} held=${held} reading=${reading} onReading=${onReading} />
		</fieldset>
	`;
}

//: What the anchor offers, and the words for it. **Not read from `/v1/meta`**, unlike every
//: vocabulary control beside it — `schedule` and `completion` are this application's own
//: constants rather than a workspace's renameable keys (§5.5), so publishing them would be
//: inventing a vocabulary nobody can change. `#826` is the item if that ever stops being true.
export const ANCHORS = [
	["schedule", "The schedule"],
	["completion", "When it was last done"],
];

export function Repeats ({ busy, held, reading, onReading }) {
	/*
		How often something comes round — `#94`, and Simon's direction of 2026-08-16: *recurring
		events are not completed until a user can add and edit an item's recurrence via the Web
		UI*.

		**A disclosure inside a disclosure**, which is his suggested shape and is what §1.4 makes
		a form anyway. Most items do not repeat, so three more controls unfolded on every capture
		would be the page telling every reader about a feature almost none of them is using.

		**`<details>` rather than a checkbox and a rule about what it reveals.** It is a
		disclosure natively — keyboard-reachable, announced as one, and open or closed with no
		state anywhere. That matters more here than usual: a component calling a hook cannot be
		rendered by this project's harness (`#640`), and four faults have shipped out of
		decisions left inside `App` for want of that.

		**Open when the item already repeats.** A rule folded out of sight on the one item it
		applies to is the same failure as no control at all — somebody edits the deadline, saves,
		and cannot see that the thing they did not touch is still there.

		**The preview is the whole argument for the endpoint** (§6.7). *Every month on the 30th*
		and *every 30 days* are different schedules that read alike, and the difference does not
		show until February. Reading it back **in different words from the ones typed** is what
		turns an ambiguous natural-language feature into a checkable one; echoing the input would
		confirm nothing.
	*/
	const rule = (held || {}).recurrence || "";
	const anchor = (held || {}).recurrence_anchor || "";
	/*
		**What is in force, until somebody types** — `#925`. `reading` is the live answer and
		arrives only after a keystroke, so an item opened for editing showed its own phrase back
		and nothing else. Falling back to the stored sentence means the check is there the
		moment the disclosure opens, which is when a person is *reviewing* rather than writing —
		and reviewing is the case §6.7's read-back exists for.
	*/
	const said = reading || (rule && (held || {}).recurrence_description
		? { description: (held || {}).recurrence_description }
		: null);

	return html`
		<details class="repeats wide" open=${Boolean(rule)}>
			<summary>Repeats</summary>

			${/* **A wrapper, and it is not tidiness — measured** (`#94`). `display: grid` on a
			     `<details>` lays out the summary and then puts everything after it in one
			     anonymous slot box, so the fields are not grid items at all: every one of them
			     came out 219px wide inside a 938px row, stacked down the left, with the select
			     clipped and the preview wrapped. `::details-content` is the direct fix and is
			     too new to rely on. Nothing short of a browser could have found this — the
			     computed `grid-column` reads `1 / -1` on children that are not participating,
			     which is what makes the shim's answer look right. */ null}
			<div class="fields">
				<label class="wide"><span>How often</span>
					<input class="field" name="recurrence" disabled=${busy} defaultValue=${rule}
						placeholder="every other tuesday"
						onInput=${onReading && ((event) => onReading(event.target.value))} />
					<small>Leave it empty to stop repeating.</small></label>

				${/* **Measured from**, and the reason it is a control rather than a guess:
				     *every three days* means the third of every third day to somebody paying
				     rent and three days after you last did it to somebody watering plants,
				     and there is no way to tell those apart from the words. */ null}
				<label><span>Measured from</span>
					<select class="field" name="recurrence_anchor" disabled=${busy}>
						${ANCHORS.map(([value, label]) => html`
							<option key=${value} value=${value}
								selected=${anchor ? anchor === value : value === "schedule"}
								>${label}</option>
						`)}
					</select></label>

				<${Reading} reading=${said} />
			</div>
		</details>
	`;
}

export function Reading ({ reading }) {
	/*
		What the server made of the phrase — `#94`, §6.7.

		**Three states and they are not two.** Nothing typed yet says nothing at all; a phrase
		this cannot read says so and names the shapes that work, because a reader stuck on
		wording needs an example rather than a complaint; and a phrase it can read comes back as
		a sentence *and* the next few dates, which is the part that catches a rule that parses
		and means the wrong thing.

		**`role="status"` rather than `alert`.** This updates while somebody is typing, and an
		assertive live region would interrupt a screen reader on every keystroke — which is how
		a helpful thing becomes the reason somebody turns the page off.

		**Each day is read in the zone the answer was computed in** (`#2903`). An occurrence is
		an instant, and read in UTC *every monday* typed in Los Angeles in the evening previewed
		three Tuesdays. An instance older than that field sends none, and gets UTC as before.
	*/
	if (!reading) return null;

	if (reading.problem) {
		return html`
			<p class="reading bad" role="status">${reading.problem}</p>
		`;
	}

	return html`
		<p class="reading" role="status">
			<strong>${reading.description}</strong>
			${reading.occurrences && reading.occurrences.length > 0 && html`
				<span class="next">Next: ${reading.occurrences
					.slice(0, 3)
					.map((one) => calendarDay(one, reading.timezone))
					.join(", ")}</span>
			`}
		</p>
	`;
}

/*
	**The only place a browser-only reader learns §6.13 exists** — `#484` settled that the
	capture grammar has exactly one delivery channel per surface, and a surface without one
	silently stops using it. At a terminal that is `subroutine explain capture`; here there is
	no terminal, so it is this placeholder or nothing.

	Named rather than written into the markup because it now shares its attribute with a
	ternary (`#761`), and a guard reading the first `placeholder="` in a component would find
	whichever branch happened to be written first.
*/
//: What the capture box suggests, and it is a line a new installation can actually run.
//:
//: **`+work` named a project nothing ships** (`SR#1545`). A fresh `init` gives one workspace and
//: one project — the Inbox — so the product's own first example was refused by the product,
//: which is a poor first screen however good the refusal is. `+inbox` is the one project that
//: is always there, so this succeeds verbatim; `tests/test_personal_path.py` drives it against
//: a real fresh install so it cannot go stale the way `+work` did.
//:
//: **A single key rather than a path, deliberately.** `capture.py`'s own refusal teaches the
//: same shape — *"a project is named like `+web`"* — as do the agent tool, `/v1/meta`'s
//: examples and the README. And a `+a/b` here would teach addressing inside the one box whose
//: workspace is chosen silently, which is `SR#1544`.
export const CAPTURE_HINT = "Add something - try: Book the dojo tomorrow +inbox !4/3";

//: What the same box asks for when a document is being written. A title, not a captured line:
//: the grammar is deliberately not applied to it (`#761`).
export const DOCUMENT_HINT = "What did you conclude?";

export function DocumentFields ({
	busy, vocabulary, projects, project, values, prioritised = null,
	previewing = null, onPreviewing = null, where = null,
}) {
	/*
		A document's fields — `#761`. Deliberately not `Fields`.

		A document has a title, prose, a type and a status, and **none of a task's eight**. The
		body is the point of it, so the textarea is tall: a conclusion written into three rows
		is a conclusion nobody will write.

		**Type is not decoration here.** `#506` made `decision`, `finding` and `dead_end` start
		*in force* rather than at `draft`, because `subroutine://conventions` publishes what is
		in force — so a decision written at the wrong status is invisible to the one channel
		built to deliver it. Both controls read the workspace's own vocabulary and default to
		what it says, which is what keeps that right without teaching it here.

		The resource used to ask for `status=active` by name and does not since `#1036`: a
		status key is renameable where its category is not, so it derives the keys from this
		workspace's own vocabulary. Said here because this comment named the old spelling for
		three days after it stopped being true.
	*/
	const held = values || {};

	const pick = (name, label, options) => html`
		<label><span>${label}</span>
			<select class="field" name=${name} disabled=${busy || options.length === 0}>
				${options.map((one) => html`
					<option key=${one.key} value=${one.key}
						selected=${held[name] ? held[name] === one.key : one.chosen}>
						${one.label}</option>
				`)}
			</select></label>
	`;

	return html`
		<fieldset class="details">
			<legend>The document</legend>

			<${Written} name="body" label="What it says" rows="12" busy=${busy}
				value=${held.body || ""} placeholder="Markdown works, and #42 links."
				where=${where} previewing=${previewing} onPreviewing=${onPreviewing} />

			${pick("type", "Type", offered(vocabulary && vocabulary.item_types, "document"))}
			${/* Narrowed the same way a task's is (`#1029`) — a document's statuses are a
			     different vocabulary and the same project decides which of them are offered. */ null}
			${pick("status", "Status", offered(
				vocabulary && vocabulary.statuses, "document",
				notOffered(projects, held.project || project, "document"), held.status
			))}
			${pick("project", "Project",
				filableFor(projects, held.project || project, prioritised))}
			${/* **The same box a task has, and the same rule** — `#2201`. A document under a
			     document is `#2173`'s relation and it is called *parent* on both, which is
			     `#1547`: a second vocabulary for one relation is what that rule refuses, and
			     *Section of* was the tempting one here because this module's own prose uses
			     the word. Emptying it is the remove. */ null}
			<label><span>Parent</span>
				<input class="field" name="parent" disabled=${busy}
					defaultValue=${held.parent || ""} />
				<small>The number of the item this is filed under. Empty for none.</small></label>
		</fieldset>
	`;
}

export function Adding ({
	onAdd, busy, note, expanded, onExpand, vocabulary, projects, members, project,
	writing, onWriting, reading, onReading, prioritised = null,
	previewing = null, onPreviewing = null, where = null,
}) {
	/*
		**One box, and the capture grammar behind it** (§6.13). `+project`, `!4/3`, `#tag`,
		`~2h` and a date in words all work here exactly as they do at a terminal, which is why
		the placeholder shows one rather than describing the syntax: this is the only place a
		browser-only reader can learn that any of it exists.

		Plain prose is a complete answer, and that is the point — nothing here is required.

		**The form is a disclosure and the box is untouched** (`#756`, §1.4). *No entity from §14
		or §15 may ever be required to create, find or complete a task*, so the rest of the fields
		open **below** the same box rather than replacing it, and the box stays the only required
		control. One `<form>`, one submission: the line becomes `text` and the controls become
		explicit fields, which `POST /v1/tasks` takes together with explicit winning per field.

		**No state of its own, deliberately.** `expanded` is a prop rather than a `useState` here
		because a component that calls a hook cannot be rendered by this project's harness
		(`#640`) — four faults shipped out of decisions left inside `App`, every one found by
		Simon rather than by the build. The inputs are uncontrolled for the same reason and for
		the one the original box had: a form cleared on submit needs nothing remembered between
		keystrokes, and `required` hands the empty case to the browser, which says so in the
		reader's own language rather than in ours.
	*/
	const submit = (event) => {
		event.preventDefault();

		const form = event.currentTarget;

		if (form.elements.text.value.trim() === "" || busy) return;

		/* **What the Project control shows unless somebody chooses** (`#3769`), so that `filed` sends
		   a sub-task with its parent's project unless the reader chose another: the option marked as
		   drawn now (`#4025`), never a value kept from before the projects arrived. Nothing while the
		   details are closed, when there is no control to have chosen with. */
		const project = form.elements.project;
		const chosen = project && project.querySelector("option[data-chosen='true']");
		const drawn = chosen ? { project: chosen.value } : null;

		/* **Cleared once the write has landed, never before it** (`#927`'s M-24). This reset
		   ran synchronously while the request was still in flight, so a 403, a 409, a 429 or a
		   dropped connection answered *"That was not added"* over a box that had already been
		   emptied — everything typed, gone, with nothing to retry from. `Conflict`'s own
		   comment below calls exactly that the worst possible answer. */
		/* **And the choices are put back after the reset** (`#4008`, M-14 of the cold review of
		   2026-09-30). A reset returns every select to its first option, since the page sets which
		   one is chosen as a property and never as the default - so after a landed add the second
		   item went to the Inbox with the first status, a sub-task after it sent the Inbox beside its
		   parent and was refused, and a form writing documents read *A task*. What was typed clears;
		   what was chosen stays. */
		const kept = [...form.querySelectorAll("select")].map((one) => [one, one.value]);

		Promise.resolve(onAdd(readForm(form), Boolean(writing), drawn)).then((landed) => {
			if (!landed) return;

			form.reset();

			for (const [one, value] of kept) if (one.isConnected) one.value = value;
		});
	};

	return html`
		<form class="adding" onSubmit=${submit}>
			<div class="line">
				${/* **The same box whichever kind is being written** (§1.4). A document's title
				     is a line of prose exactly as a task's is, and the capture grammar is
				     simply not applied to it — so the control does not move, change size or
				     acquire a second spelling for what somebody types into it. */ null}
				<input class="field" name="text" required disabled=${busy}
					aria-label=${writing ? "The document's title" : "Add an item"}
					placeholder=${writing ? DOCUMENT_HINT : CAPTURE_HINT} />
				<button type="submit" class="primary" disabled=${busy}
					>${writing ? "Write" : "Add"}</button>
				${onExpand && html`
					${/* **A reveal, and it draws the state it already declared** — design `#1045`.
					     `aria-expanded` has been here since this was written and nothing showed it,
					     so *More* looked exactly like *Cancel* and *Search*. The caret turns. */ null}
					<button type="button" class="more reveal"
						aria-expanded=${expanded ? "true" : "false"}
						onClick=${() => onExpand(!expanded)}
						>${expanded ? "Less" : "More"}<${Icon} name="caret-down" /></button>
				`}
			</div>

			${/* **The kind is a control inside the disclosure, not a third button beside the
			     box** (`#761`). A document is not what a to-do list is for, so it stays behind
			     the same *More* a task's other fields are behind — and the collapsed state,
			     which is the one §1.4 protects, gains nothing at all. */ null}
			${expanded && onWriting && html`
				<div class="kind">
					<label><span>Writing</span>
						<select class="field" disabled=${busy}
							onChange=${(event) => onWriting(event.target.value === "document")}>
							<option value="task" selected=${!writing}>A task</option>
							<option value="document" selected=${Boolean(writing)}
								>A document</option>
						</select></label>
				</div>
			`}

			${expanded && (writing
				? html`<${DocumentFields} busy=${busy} vocabulary=${vocabulary}
					projects=${projects} project=${project} prioritised=${prioritised}
					where=${where} previewing=${previewing} onPreviewing=${onPreviewing} />`
				: html`<${Fields} busy=${busy} vocabulary=${vocabulary}
					projects=${projects} members=${members} project=${project}
					prioritised=${prioritised}
					where=${where} previewing=${previewing} onPreviewing=${onPreviewing}
					reading=${reading} onReading=${onReading} />`)}

			${/* **Only where it is not obvious.** A listing is one workspace and saying so on
			     every page would be the column that says the same thing on every row (§12.2a);
			     the agenda spans them, so there the answer is worth a line (`#652`). */ null}
			${note && html`<span class="lands">${note}</span>`}
		</form>
	`;
}

/*
	**What each edit form held when it opened** (`#3705`), keyed by the form element and read
	once, when it is attached. Read off the controls rather than off the item, because a select
	falls back to its first option where the item names nothing it offers - so the item is not
	what the form started from. A save changing only the deferral is told from any other by
	comparing the two, and a deferral is never asked which occurrences it is for.

	**A ref rather than a hook**, because the text harness renders a form by calling it as a
	function, where there is no component for a hook to belong to.
*/
const OPENED = new WeakMap();

const opening = (form) => {
	if (form && !OPENED.has(form)) OPENED.set(form, readForm(form));
};

export function Editing ({
	item, busy, onSave, onCancel, vocabulary, projects, members, conflict, reading, onReading,
	prioritised = null, previewing = null, onPreviewing = null, where = null,
}) {
	/*
		The same form, filled from an item — `#757`.

		**The title is an input here rather than a capture line.** Editing is not capturing:
		re-running §6.13's grammar over a title somebody is correcting would eat `!4/3` out of
		it and change two fields nobody touched. `Update` takes `title` and no `text`, which is
		the API saying the same thing.

		**`conflict` is the item as it now stands**, handed back by a 409 — see `Conflict` below.
		The form keeps everything typed into it, because discarding somebody's work to tell them
		their work could not be saved is the worst possible answer.
	*/
	const submit = (event) => {
		event.preventDefault();

		const form = event.currentTarget;

		if (form.elements.title.value.trim() === "" || busy) return;

		onSave(readForm(form), OPENED.get(form) || null);
	};

	return html`
		<form class="adding editing" ref=${opening} onSubmit=${submit}>
			<div class="line">
				<input class="field" name="title" required disabled=${busy} aria-label="Title"
					defaultValue=${item.title} />
				<button type="submit" class="primary" disabled=${busy}>Save</button>
				${/* **Quiet, because it changes nothing** — design `#1045`. It wore `More`'s
				     look, in `More`'s position, doing the opposite of revealing anything. */ null}
				<button type="button" class="quiet" onClick=${onCancel}>Cancel</button>
			</div>

			${conflict && html`<${Conflict} theirs=${conflict} />`}

			${/*
				**Whichever form the item's kind wants** — `#1044`, Simon 2026-08-20. This was
				always `Fields`, so opening **Edit** on a document offered a task's eight fields
				and none of its own: an empty Description where its Body should be, and no way
				to reach the body at all. `Adding` six lines up has made this choice since
				`#761`; only the editing half never did.

				**And the empty box was the smaller half.** `written` clears a document's body
				when the form gives it nothing — which is right for an emptied control and is
				what a form with *no such control* also looks like — so pressing Save here sent
				`body: null` and wiped the document. It is guarded on both sides now: `written`
				only clears what it was given a control for.
			*/ null}
			${item.kind === "document"
				? html`<${DocumentFields} busy=${busy} vocabulary=${vocabulary}
					projects=${projects} values=${fromItem(item)} prioritised=${prioritised}
					where=${where} previewing=${previewing} onPreviewing=${onPreviewing} />`
				: html`<${Fields} busy=${busy} vocabulary=${vocabulary} projects=${projects}
					members=${members} values=${fromItem(item)} prioritised=${prioritised}
					where=${where} previewing=${previewing} onPreviewing=${onPreviewing}
					reading=${reading} onReading=${onReading} />`}
		</form>
	`;
}

export function Asking ({ what, onAnswer, onCancel, busy = false }) {
	/*
		Decision `#1249` §6: which occurrences a change is for, asked on save.

		**Simon offered a second Save button and it was rejected on three counts.** It doubles
		the primary action on every save, so neither is primary and the reader has to read both
		even to fix a typo; a button label cannot say what you changed; and nobody else does it,
		so there is nothing already learned to lean on. A control beside each field was rejected
		too — it keeps the decision next to the thing it is about, and it is easy to miss, which
		for a change that feels irreversible is worse than being stopped.

		**Two answers, not the three every calendar offers.** Google, Apple and Outlook need
		*this and following* because they compute every occurrence from the rule, so *all* would
		rewrite last March. Nothing here re-derives an occurrence somebody has finished, so
		*every one from now on* already means this one and every one after — and the words say
		exactly that rather than *all*, which would promise something that does not happen.

		**It names the item and not the change.** Naming the change is what decision `#1249` §6
		asked for and it is not free: this form sends every control it shows on every save, and
		telling what moved would mean comparing `2026-09-01` against the instant the server
		stored — a second copy of the server's own normalisation, living here. `#1276` is that,
		with the measurement.

		Inline and not a modal, which is the house rule `Note` states: news with something to do
		about it is a panel with buttons in it.
	*/
	return html`
		<div class="conflict asking" role="alert">
			<strong>This repeats.</strong>${" "}
			Does ${what} apply to just this one, or to every one from now on?
			${/* **Both answers wear `action` and neither wears `primary`** (design `#1046`,
			     decision `#1249` §6). Neither is *the* action: the whole argument against a
			     second Save button was that two primary controls mean neither is primary, and
			     making one of these the accented one would say the same thing in a quieter
			     voice — that the other is the unusual answer, when it is simply the other
			     answer. `Cancel` is `quiet` because it changes nothing, which is what that
			     role means. */ null}
			<div class="line">
				<button type="button" class="action" disabled=${busy}
					onClick=${() => onAnswer("this_one")}>Just this one</button>
				<button type="button" class="action" disabled=${busy}
					onClick=${() => onAnswer("from_now_on")}>Every one from now on</button>
				<button type="button" class="quiet" disabled=${busy}
					onClick=${onCancel}>Cancel</button>
			</div>
		</div>
	`;
}

export function Conflict ({ theirs }) {
	/*
		What a 409 means, said to a person — `#757`, §8.9.

		**Nothing was written**, which is the first thing to say: the refusal is the whole
		write, so the item is exactly as it was and nothing has been half-applied. The problem
		document says so too and this is where a reader will look.

		**Their title, because it is the one field a reader can recognise the item by.** The
		alternative — diffing every field and reporting what moved — reads as precision and is
		mostly noise: what somebody needs is *this changed under you, look before you overwrite
		it*, and then the item itself, which is one click behind the form.
	*/
	return html`
		<div class="conflict" role="alert">
			<strong>Somebody else saved this while you were editing.</strong>${" "}
			Nothing you typed has been lost and nothing was written. It now reads
			“${theirs.title}”. Look at it, fold in your change, and save again.
		</div>
	`;
}

export function Unread ({ terms = [] }) {
	/*
		Which of the words typed could not be read as a filter — `SR#2268`, `#1806`.

		**The rule this restores is what makes the search line safe to put on `q`.** A term
		naming a field that cannot compare that way is searched for **as text**, and the reader
		is told; a term naming no field at all is words and is not reported, which is why an
		ordinary search containing a colon draws nothing here. `domain/grammar.py` has stated
		that in the present tense since it shipped and no client rendered it, so
		`created_at:today` came back as rows matching the literal words with nothing to say why.

		**The instance's own sentence, passed through.** It already names the field and the
		operators that field does take — *'created_at' does not compare that way. It takes gt,
		gte, lt, lte.* A wording of our own here would be a second copy of a rule the server
		owns, on the vocabulary that decides what a caller may ask.

		**Not a failure, so it is not drawn as one.** The search was answered; part of it was
		read as words rather than as a filter. So it takes `.narrowed`'s neutral bar rather than
		`.broke`'s warning border — it belongs to the family that says *why this page is what it
		is*, beside `Narrowed` and `Focus` below.

		**Nothing when there is nothing**, which is `#2266`'s rule: a notice that is always
		there is one nobody reads.
	*/
	if (!terms || terms.length === 0) return null;

	return html`
		<div class="unread">
			${terms.map((one) => html`<p key=${one}>${one}</p>`)}
		</div>
	`;
}


export function Focus ({ prioritised = [], onStop = null, busy = false }) {
	/*
		Why the ranking on this page is what it is — and, since `SR#2265`, how to stop it.

		**The sentence had no control on any surface that showed it**, so `/` and a project's
		agenda both announced a prioritised project and left the reader to find the one page that
		could change it: the list view, where a *different* sentence carries the button. Simon met
		it on a served instance and had to click through two pages to undo one setting.

		**Only ever *stop*, never *start*.** This line does not exist unless something is already
		prioritised, so there is no other act available here — which is what keeps it distinct
		from the heading's toggle (`Place`, since `#3708`), and why the two can sit on one page
		without arguing.

		**The control belongs with the sentence that names the project it acts on**, and that is
		the whole rule. The heading names *this page's* project and toggles that one; this names
		*the raised* project — which on a merged agenda may not be the page's, and on `/` there is
		no page project at all. Merging the two was considered and refused while the toggle was in
		the narrowed bar: one is about the ordering and one is about the place, and on `/` there is
		no place to name.

		**Whether stopping is unambiguous is not decided here** — `stoppableHere` in `places.js`
		decides it, because the write reaches one workspace while the sentence may name several.
		A null `onStop` is a page that may say this and not act on it, which is a real state
		rather than a missing argument.
	*/
	const said = prioritisedSentence(prioritised);

	if (!said) return null;

	return html`
		<div class="focus">
			<span>${said}</span>
			${onStop && html`
				<button type="button" class="prioritise action" disabled=${busy}
					onClick=${onStop}
					title="Stop raising this project's work"
					>Stop prioritising</button>
			`}
		</div>
	`;
}


export function EventsLeftOut ({ count = 0, more = false, showTo = null, onShow = null }) {
	/*
		How many events a list or a board left out, and the way to see them - `#3704`, decision `#3807`.

		**Never a silent drop** (§12.2a): a page that leaves out a birthday without saying so stops
		supporting the inference refs exist for, that *not on the page* means *not in the system*. In
		`.narrowed`'s family, which says why a page is what it is, and **nothing when nothing was left
		out**, which is `#2266`'s rule.
	*/
	if (!count) return null;

	/* **A page of them full is a floor, not a count** (`#4322`): read as exact, a hundred left out
	   said *100*, however many more there were. */
	const one = count === 1 && !more;
	const things = one ? "event" : "events";

	return html`
		<div class="narrowed">
			<span>${count}${more ? " or more" : ""} ${things} not listed.</span>
			${onShow && html`<a class="widen" href=${showTo}
				onClick=${(event) => followed(event, onShow)}>Show ${one ? "it" : "them"}</a>`}
		</div>
	`;
}

export function Narrowed ({
	onWiden, widenTo,
	/* What narrowed the rows — `#1020`. Defaulted, because a page nothing narrowed passes none,
	   and a missing selection means *nothing*. */
	selection = {},
}) {
	/*
		What narrowed this page's rows, and how to undo it — `#1020`.

		**Only what the query narrowed, since `#3708`** (Simon's answer on `#2604`). This bar opened
		with *Showing websites and anything under it* a few lines below a heading naming the same
		project, and held *Prioritise* beside the filters. The project is on the path and the
		heading owns it now, with *and anything under it* and the toggle (`Place`), which is
		`#649`'s line between the path and the query. **So *Show everything* keeps the place**: it
		drops what narrows the rows, and the heading's first step is the way back to the workspace.

		**One component because the list and the board had it twice, byte for byte.** Two copies
		of one rule is this codebase's signature defect, and it was harmless only for as long as
		the bar held one control; a second one would have been the moment they started to drift.
	*/
	/*
		**A tag and a person narrow it too, and until `#1020` neither said so.** A reader
		clicking a chip landed on a filtered page with nothing explaining why and no way back
		but the browser's own — which is worse than not offering the link at all, and is why
		this shipped with the chips rather than after them.
	*/
	const tag = selection.tag || null;
	const who = selection.assignee || null;
	/* **And whose *responsibility*, which is a wider set than whose name is on it** — `#848`. */
	const answerable = selection.answers_to || null;
	/* **And work nobody has been given at all** — `#2182`. It has to be said for the reason
	   `#1020` gives above: a reader who arrives on a narrowed page with nothing explaining why
	   has no way back but the browser's own, and this narrowing is the one most likely to be
	   arrived at from a control rather than typed. */
	const nobody = selection[NOT_GIVEN_OUT] === NOBODY;
	/* **And whether the children are folded away** — `#2173`. It has to be said for the same
	   reason: a reader arriving on a short list cannot otherwise tell a collapsed tree from an
	   empty one, and this narrowing hides rows that exist rather than narrowing to some. */
	const topOnly = selection[AT_THE_TOP] === UNSET_VALUE;
	/* **And how it is ranked** — `SR#2270`, for `#1020`'s reason: a reader who arrives on a
	   narrowed page with nothing explaining why has no way back but the browser's own. */
	const ranked = priorityValue(selection);

	if (!tag && !who && !answerable && !nobody && !topOnly && !ranked) return null;

	return html`
		<div class="narrowed">
			${tag && html`<span>Showing anything tagged <strong>#${tag}</strong>.</span>`}
			${who && html`<span>Showing <strong>@${who}</strong>'s work.</span>`}
			${answerable && html`<span>Showing <strong>@${answerable}</strong>'s work and
				anything their agents are holding.</span>`}
			${/* **"nobody has been given" rather than "unassigned"** — §13.5b's rule that a
			     surface says the outcome in the reader's terms. *Unassigned* names the field;
			     this names what the reader is looking at, which is the pile to hand out. */ null}
			${nobody && html`<span>Showing work <strong>nobody</strong> has been given.</span>`}
			${/* **"Hiding" rather than "showing", which is the honest verb here** — `#2173`.
			     Every other line above narrows *to* something; this one takes rows away, and a
			     reader looking for a sub-task they know exists needs the sentence to say that
			     is why it is not there. */ null}
			${topOnly && html`<span>Showing <strong>top-level</strong> items only -
				anything filed under another is hidden.</span>`}
			${/* **Named by what it selects, not by the key** — §13.5b's rule that a surface says
			     the outcome in the reader's terms. And it says the documents are gone, because
			     they are: neither axis exists on one, so `ANSWERED_BY` marks all three `cannot`
			     and `collectionsFor` drops them — the same place decision `#782` reached from
			     the ordering side. A reader looking for a specification needs the sentence to
			     say that is why it is not there. */ null}
			${ranked === `${NOT_JUDGED}:${UNSET_VALUE}` && html`<span>Showing work
				<strong>nobody has judged</strong>. Documents have no priority, so none are
				shown.</span>`}
			${ranked === `${IMPORTANT_AT_LEAST}:${HIGH}` && html`<span>Showing work rated
				<strong>${HIGH} or more for importance</strong>. Documents have no priority, so
				none are shown.</span>`}
			${ranked === `${URGENT_AT_LEAST}:${HIGH}` && html`<span>Showing work rated
				<strong>${HIGH} or more for urgency</strong>. Documents have no priority, so none
				are shown.</span>`}
			${onWiden && (widenTo
				? html`<a class="widen" href=${widenTo}
					onClick=${(event) => followed(event, onWiden)}>Show everything</a>`
				: html`<button class="action" onClick=${onWiden}>Show everything</button>`)}
		</div>
	`;
}

/*
	How a page is arranged, and the control that changes it — `#661`, and `#1783` is why it is
	a component rather than markup inside `Listing`.

	**A board wants exactly this and had none of it.** The argument that kept it out was that an
	order means nothing on a board, because a board groups rows into columns and discards the
	sequence they arrived in — true of the sequence *within* a column, and false of the page:
	the order decides which rows are fetched at all, and therefore what is in every column. On a
	200-item board it is doing more work than it does on a list, not less. A bad order costs a
	list some scrolling; it costs a board rows, silently.

	**Two copies of this markup was the alternative and is this codebase's signature defect** —
	`#970` records what it cost the last time twenty lines were copied rather than lifted.
*/
export function Ordered ({ ordering, order, onOrder, busy = false, empty = false }) {
	/*
		**Not on an empty page**, where there is no order to describe and the sentence would be
		a claim about nothing.
	*/
	if (!ordering || empty) return null;

	return html`
		<div class="ordered">
			${onOrder
				? html`
					<label>
						<span>Order</span>
						<select value=${order || DEFAULT_ORDER} disabled=${busy}
							onChange=${(event) => onOrder(event.currentTarget.value)}>
							${offeredOrders().map(([key, one]) => html`
								<option value=${key} selected=${key === (order || DEFAULT_ORDER)}
									>${one.offer}</option>
							`)}
						</select>
					</label>
				`
				: html`<span>${ordering.sentence}</span>`}
			${/* **Beside the control, only what the control cannot say** — `SR#2698`, Simon
			     2026-09-15: *"the Order dropdown has its value duplicated to the right of the
			     control"*. The whole sentence stood here on `#661`'s argument that a select says
			     what may be chosen and not what the page is doing, but a closed select shows the
			     choice, so for every order offered the sentence was that label again. **What a
			     control cannot carry is a consequence**: a ranked page holds no documents, which
			     on a board is a whole column gone. That half is kept, and said with a control or
			     without one. */ null}
			${ordering.consequence && html`<span class="says">${ordering.consequence}</span>`}
		</div>
	`;
}

/*
	Whose work a listing is showing, and the control that changes it — `#1284`.

	**Wiring an existing parameter to a control, not new capability.** `GET /v1/tasks` has taken
	`?assignee=` since M1 and the terminal has `--assignee`; the browser was the only surface
	without it, so the only way to see one person's work here was to find a row of theirs and
	click the chip `#1020` added.

	**The address carries a username and never `me`**, and that is the decision inside this.
	`me` is accepted by the endpoint and resolves to the calling account, so offering it would
	work — for the reader. It breaks the moment the address is shared, which is what an address
	is for: `#745`'s narrowing says what you send somebody has to be what you were looking at,
	and `?assignee=me` hands its recipient *their* work instead. That is the same failure the
	order writes itself out to avoid, one parameter along.

	**So there is no *Me* entry**, and a reader picks their own name like any other. One option
	per answer: an account that appeared both as *Me* and as itself would be two ways to ask one
	question, which is what this codebase keeps paying for.

	**Absent when there is nobody to choose from.** The roster is its own request and its failure
	is survivable by design — a picker that cannot be filled is worse than no picker, which is
	the argument `roster` already makes for the assignment control.

	**The labels are the roster's own**, from `places.people`, so this control and the one that
	*assigns* work say the same words about the same account — `#1420`'s finding, which is that
	two vocabularies for one roster is a defect even when both are correct.
*/
/*
	The two questions this one control answers, as the selection parameter each sets — `#848`.

	**Named rather than spelled inline**, because the value of an `<option>` is a string and the
	encoding below is the only place that string is built or read. Two copies of a scheme like
	this one is how a control comes to set a parameter nothing narrows on.
*/
export const ASSIGNED_TO = "assignee";
export const ANSWERABLE_TO = "answers_to";

/*
	**Work nobody has been given** — `#2182`. The field is the *wire* name and the value is the
	reserved word `is` takes, so this option encodes exactly the request it produces and the
	pair below needs no case of its own to read it back.
*/
export const NOT_GIVEN_OUT = "assignee.is";
export const NOBODY = "unset";

/* The reserved word `is` takes for *has no value at all*, named once — `#2173`. Spelled the
   same as `NOBODY` and meaning something else: that one is a value of `assignee`, this one is
   a value of `parent`, and a shared constant would tie two unrelated controls together. */
export const UNSET_VALUE = "unset";

export function whoseValue (whose, answerable, unassigned = false) {
	/*
		Which option is selected, given what the address carries — `#848`, `#2182`.

		**Responsibility wins where both are somehow set**, which the address should never
		produce and which a hand-typed one can. It is the wider of the two, so showing it is
		the answer that does not hide rows the reader asked for.

		**And *nobody* wins over both**, for the same reason read the other way: it is the
		narrowest of the three and it is the only one whose rows an assignee filter cannot also
		be describing, so a hand-typed address carrying two is showing the one that is certainly
		true of what came back.
	*/

	if (unassigned) return `${NOT_GIVEN_OUT}:${NOBODY}`;

	if (answerable) return `${ANSWERABLE_TO}:${answerable}`;

	return whose ? `${ASSIGNED_TO}:${whose}` : "";
}

export function whoseAsked (value) {
	/*
		What a chosen option means, or ``null`` for *Anyone* — `#848`.

		**A field this does not know is `null` rather than a guess**, so a value that reached
		here from anywhere but the options below clears the narrowing instead of writing a key
		`SELECTABLE` would refuse. A username cannot contain a colon — `users.username` is
		constrained — so splitting on the first one is unambiguous.
	*/

	const mark = String(value || "").indexOf(":");

	if (mark < 0) return null;

	const field = value.slice(0, mark);
	const username = value.slice(mark + 1);

	if (
		!username
		|| (field !== ASSIGNED_TO && field !== ANSWERABLE_TO && field !== NOT_GIVEN_OUT)
	) return null;

	return { field, username };
}

export function heldBeyond (
	username, members, { value = username, chosen = value, label = username } = {},
) {
	/*
		**The account a control holds, where its roster cannot offer them** - `SR#5302`,
		`SR#5540`. Somebody who has left the workspace, a roster this reader cannot list, or a
		name typed into an address: with no option of their own, a select took its first one,
		or none at all, and read as *Nobody* or as an empty box. By username alone, since the
		page cannot tell which of these it is.

		**One answer for the three controls drawn from one roster** - the edit form's assignee,
		the detail pane's quick select and the listing's *Whose work* - since fixing one and
		leaving its neighbours is how the other two were left. ``value`` is what the option
		writes, ``chosen`` what the control holds, so it is selected only where it is the answer.
	*/

	if (!username || (members || []).some((one) => one.username === username)) return null;

	return html`<option key=${value} value=${value} selected=${chosen === value}>${label}</option>`;
}

export function Whose ({
	members, whose, answerable = null, unassigned = false, onWhose, busy = false,
}) {
	/*
		**Two answers per account, and they are two questions rather than two spellings of one**
		— `#848`. *@si's work* and *@si's work and their agents'* are different sets, and the
		second had no surface at all: an assignment names **one** account, so a person with a
		fleet could see each agent's work one at a time and never the whole of what they were
		answerable for.

		**`#1284`'s rule is kept rather than broken.** It refuses *an account that appeared both
		as Me and as itself*, because those are two ways to ask one question. These are not: the
		sets differ for anybody who has an agent, and are identical for everybody who has none —
		which is the honest cost of offering the pair for every account rather than deriving who
		has a fleet. **Deriving it here is refused** (`#925`, `#1420`): a roster carries each
		account's *immediate* responsible, so reading it for *who has agents* would miss a
		sub-agent's person and would name agents as though they were people. The chain is the
		server's and this asks it.

		**The groups carry the distinction and the outer label carries the question.** `#1284`
		chose *Assigned to* against a real naming hazard — a calendar feed's `assigned_to_me` and
		the agenda's *assigned or unassigned or held by me* are two other things — so that word
		stays on the half it was chosen for, and the control above it asks whose work this is.
	*/

	if (!onWhose || !members || members.length === 0) return null;

	const chosen = whoseValue(whose, answerable, unassigned);

	return html`
		<div class="whose">
			<label>
				<span>Whose work</span>
				<select value=${chosen} disabled=${busy}
					onChange=${(event) => onWhose(whoseAsked(event.currentTarget.value))}>
					${/* **"Anyone" rather than "All" or an empty option.** The listing is not
					     showing everybody's work as a set; it is not narrowed at all, and a
					     blank option reads as a value nobody chose rather than as the absence
					     of one. */ null}
					<option value="" selected=${!chosen}>Anyone</option>
					<optgroup label="Assigned to">
						${members.map((one) => html`
							<option value=${`${ASSIGNED_TO}:${one.username}`}
								selected=${chosen === `${ASSIGNED_TO}:${one.username}`}
								>${one.label}</option>
						`)}
						${heldBeyond(whose, members, { value: `${ASSIGNED_TO}:${whose}`, chosen })}
						${/* **Under this heading and not the other, and the asymmetry is the
						     answer rather than an oversight** — `#2182`, Simon's question of
						     2026-09-07. *Nobody* is a value the assignee column really takes;
						     under *Answerable to* it is a value of nothing. `answers_to`'s own
						     declaration says why in one line (`#848`): `is` there "would have
						     to mean has an assignee at all, which is exactly
						     `assignee.is=unset` — one question with two spellings, and the
						     narrower one lying about its subject". The instance refuses it by
						     name, and `_answerable_to` puts a person in their own set, so
						     every assigned item is answerable to somebody and the two would
						     return identical rows from an identical clause on one column.

						     **Last in the group** because the people are the ordinary answers
						     and this is the leftovers; a reader scanning for a name should not
						     have to step over it. */ null}
						<option value=${`${NOT_GIVEN_OUT}:${NOBODY}`}
							selected=${chosen === `${NOT_GIVEN_OUT}:${NOBODY}`}
							>Nobody</option>
					</optgroup>
					<optgroup label="Answerable to">
						${members.map((one) => html`
							<option value=${`${ANSWERABLE_TO}:${one.username}`}
								selected=${chosen === `${ANSWERABLE_TO}:${one.username}`}
								>${one.label} and their agents</option>
						`)}
						${heldBeyond(answerable, members, {
							value: `${ANSWERABLE_TO}:${answerable}`, chosen,
							label: `${answerable} and their agents`,
						})}
					</optgroup>
				</select>
			</label>
		</div>
	`;
}

export const AT_THE_TOP = "parent.is";

//: The three keys the rank control writes, and the one threshold it writes them at.
//:
//: **Named here for `NOT_GIVEN_OUT`'s reason**: the address's spelling and the control's have to
//: be one string, and a second copy is what drifts.
export const IMPORTANT_AT_LEAST = "importance.gte";
export const URGENT_AT_LEAST = "urgency.gte";
export const NOT_JUDGED = "importance.is";

//: **Four, and it is a judgement rather than a derivation.** §6.3's axes run 1 to 5, so *4 or 5*
//: is the top two of five and is what somebody asking for the important work means. Written once
//: so the control, the address and the option's own words cannot disagree about it.
export const HIGH = "4";


export function priorityValue (selection) {
	/*
		Which option is selected, given what the address carries — `SR#2270`.

		**Narrowest first, for `whoseValue`'s reason.** The address should never carry two of
		these and a hand-typed one can; *not yet ranked* is the only one whose rows neither
		comparison can also be describing, so showing it is the answer certainly true of what
		came back.
	*/
	const chose = selection || {};

	if (chose[NOT_JUDGED] === UNSET_VALUE) return `${NOT_JUDGED}:${UNSET_VALUE}`;

	if (chose[IMPORTANT_AT_LEAST]) return `${IMPORTANT_AT_LEAST}:${chose[IMPORTANT_AT_LEAST]}`;

	return chose[URGENT_AT_LEAST] ? `${URGENT_AT_LEAST}:${chose[URGENT_AT_LEAST]}` : "";
}


export function priorityAsked (value) {
	/*
		What a chosen option means, or ``null`` for *any rank* — `SR#2270`.

		**A field this does not know is `null` rather than a guess**, exactly as in `whoseAsked`:
		a value arriving from anywhere but the options below clears the narrowing instead of
		writing a key `SELECTABLE` would refuse.
	*/
	const mark = String(value || "").indexOf(":");

	if (mark < 0) return null;

	const field = value.slice(0, mark);
	const carried = value.slice(mark + 1);

	if (
		!carried
		|| (field !== IMPORTANT_AT_LEAST && field !== URGENT_AT_LEAST && field !== NOT_JUDGED)
	) return null;

	return { field, value: carried };
}


export function Priority ({ selection = {}, onPriority = null, busy = false }) {
	/*
		How a task is ranked, as a control — `SR#2270`, Simon 2026-09-08.

		**The capability was never missing.** `GET /v1/tasks` has answered `importance` and
		`urgency` with the full comparison set since `#1801`, and the browser could already ask
		by typing `urgency>3` into the search box, because `#1806`'s grammar is parsed on the
		server and rides on `q`. Nobody would guess, which is `#1539`'s limit said exactly: a
		test can assert a way through is named; it cannot assert anybody finds it.

		**Three answers, not ten.** Five values on each of two axes would be a scale a reader has
		to read — `#102`'s line — and would turn `SELECTABLE` into a passthrough to
		`api/query.py`, which `#738` exists to prevent. These three are the questions somebody
		actually asks of a backlog.

		**Mutually exclusive, and that is a real cost stated rather than hidden.** The registry
		will happily take `importance.gte=4` and `urgency.gte=4` together; this control writes
		one at a time. A reader wanting both types `importance>3 urgency>3` in the search box,
		which composes with everything here because both compile to the same predicates.

		**Withheld the way `Whose` and `TopLevelOnly` are**: no handler means no control, rather
		than one that does nothing.
	*/
	if (!onPriority) return null;

	const chosen = priorityValue(selection);

	return html`
		<div class="judged">
			<label>
				<span>Priority</span>
				<select value=${chosen} disabled=${busy}
					onChange=${(event) => onPriority(priorityAsked(event.currentTarget.value))}>
					${/* **"Any priority" rather than "All" or a blank option**, on `Whose`'s
					     reasoning: the listing is not showing every priority as a set, it is not
					     narrowed at all, and a blank reads as a value nobody chose rather than
					     as the absence of one. */ null}
					<option value="" selected=${!chosen}>Any priority</option>
					<option value=${`${IMPORTANT_AT_LEAST}:${HIGH}`}
						selected=${chosen === `${IMPORTANT_AT_LEAST}:${HIGH}`}
						>Important (${HIGH} or 5)</option>
					<option value=${`${URGENT_AT_LEAST}:${HIGH}`}
						selected=${chosen === `${URGENT_AT_LEAST}:${HIGH}`}
						>Urgent (${HIGH} or 5)</option>
					${/* **§6.3a's third state, and the pile somebody triaging is looking for.**
					     Ranked, part-ranked and unranked are three answers; *nobody has judged
					     this* is the one no comparison can express. */ null}
					<option value=${`${NOT_JUDGED}:${UNSET_VALUE}`}
						selected=${chosen === `${NOT_JUDGED}:${UNSET_VALUE}`}
						>Not yet judged</option>
				</select>
			</label>
		</div>
	`;
}

export function TopLevelOnly ({ only, onTopLevel, busy = false }) {
	/*
		**Collapse a listing to what nothing is filed under** — `#2173`, Simon's decision of
		2026-09-07: one document per instrument, all on the board, and nothing to collapse them
		behind.

		**A control rather than a default**, which is the rendering decision `#2173` said this
		work had to take rather than inherit. A board draws every sub-task and always has, so
		hiding children of a document would be a second rule for one relation (`#1547`) — and
		it would change what an existing board shows without anybody asking. `#2174`'s rule
		decides the shape: a control emits a term, and this one emits `parent.is=unset`, which
		is a question the registry already answers on both kinds.

		**A checkbox, because it is one narrowing that is on or off.** `Whose` is a select
		because its answers are exclusive and there are many; this has two states and the
		second is the ordinary one, which is what a checkbox says and a two-option select does
		not.

		**Offered on an empty page**, for the reason `Whose` is: a listing narrowed to nothing
		is exactly where the control has to stay reachable.
	*/

	if (!onTopLevel) return null;

	return html`
		<div class="narrowing">
			<label>
				<input type="checkbox" checked=${only} disabled=${busy}
					onChange=${(event) => onTopLevel(event.currentTarget.checked)} />
				<span>Top level only</span>
			</label>
		</div>
	`;
}

export function Listing ({
	items, onOpen, onComplete, onAdd, onMore, onWiden, busy, more, project, workspace, widenTo,
	/* Passed through to `Narrowed`, which is the one thing here that reads it — `#1020`. */
	selection = {},
	/* Where to send a reader who clicks a project label — `#959`. */
	onGo = null,
	empty = "Nothing here yet.", adding, ordering = null, order = null, onOrder = null,
	/* Which projects are prioritised, and how to change it — `#986`. */
	prioritised = [], onPrioritise = null,
	/* **How a task is ranked, as a control** — `SR#2270`. Withheld the way `onWhose` below is:
	   no handler means no control, rather than one that does nothing. */
	onPriority = null,
	/* Whose work to show, and who there is to choose from — `#1284`. */
	/* **All three the control can be on** — `#2199`. It carried `whose` alone from when that
	   was the only answer; `answerable` and `unassigned` arrived in `App` and stopped here. */
	members = [], whose = null, answerable = null, unassigned = false, onWhose = null,
	/* **The collapse, beside the other narrowing controls** — `#2173`. Withheld the way
	   `onWhose` is: no handler means no control, rather than one that does nothing. */
	topLevelOnly = false, onTopLevel = null,
}) {
	/*
		**The kind used to be dropped when a page held one of them** (§12.2a), and it is in the
		card's strip now — always, on both kinds — because `#1148` needed it where a reader
		could find it rather than where it happened to be news. The rule survives one field
		along: the *type* chip is silent about the default, so a page of plain tasks says
		`Task` once in a fixed place instead of `task` in a chip on every row.

		**`showKind` computed this per page and is gone with the branch it fed.** That branch
		sat behind an `else` that could not run, because every item has a type — which is the
		defect `#1148` reported.
	*/

	/*
		**Who has the work gets a column of its own, and it is *not* dropped when uniform**
		(`#1424`, design `#1422`).

		**Any assignee at all, rather than more than one.** §12.2a's drop-if-uniform rule
		collapses two opposite facts here — *nobody has been assigned any of this* and *one
		person has been assigned all of it* are both a single distinct value, and the second
		reads as the first. `#511` exists because delegation was invisible, so a rule that
		hid it again exactly when everything is delegated would rebuild that defect at its
		worst moment. `cli/personal` says the same thing as `drop_if_uniform=False`, and
		decision `#957` §4 names this column as the precedent for it.

		**So the two surfaces agree, and this item's own description said they could not.**
		It read `#957` §4 as refusing drop-if-uniform in the browser outright. §4 refuses it
		for the *project label*, whose reason is that the label is **clickable** — a control
		moving under the cursor while the page polls. The *status* chip above is silent when a
		column holds one status and is not a control, which is why both have always been true.
		`showKind` was this paragraph's example until `#1148` retired it.

		**Empty everywhere still costs nothing**, because there is no column at all then —
		which is §1.4 falling out of a layout rule rather than being enforced by one, and is
		what keeps a shopping list looking exactly as it did before assignment existed.
	*/
	const showAssignee = items.some((item) => item.assignee);

	/* **Whether a rank earns its place here** — `SR#2269`, §12.2a. `ranksAreNews` is the
	   terminal's `_column` rule: fewer than two distinct values and it says nothing, which
	   collapses *unranked everywhere* and *identical everywhere* into one question. */
	const showRank = ranksAreNews(items);

	/*
		**A listing that had to stop says so.** It said nothing until `#646`, and a reader was
		shown 100 of 142 with no way to tell — which is how an item they had written minutes
		earlier became unfindable. The count is of what is *shown* rather than of what exists,
		because §8.4 declines to compute a total and a wrong number would be worse than none.
	*/
	const truncated = more !== null && more !== undefined
		&& (more.tasks !== null || more.documents !== null);

	return html`
		<div class="listing">
			${onAdd && html`<${Adding} onAdd=${onAdd} busy=${busy} ...${adding || {}} />`}

			${/*
				**How the list is ordered, said rather than left to be inferred** (`#661`).

				Simon: *"I'm sure the ordering is sensible, but if the view does not show me how
				it is ordered … it is unclear."* The order was never arbitrary — `#646` chose
				`-created_at` deliberately, over `-priority_score`, because a just-captured item
				has neither axis set and §6.3a therefore sorts it to the bottom of its own page.
				**A good default nobody is told about is indistinguishable from no order at all.**

				Above the rows rather than below them, because it is the frame a reader needs
				*before* reading the first one — and not on an empty page, where there is no
				order to describe and the sentence would be a claim about nothing.
			*/ null}
			${/* **The four controls share one row** — `SR#2698`, Simon 2026-09-15: *"a lot of
			     empty space wasted near the top of the view, because the filter form section gives
			     a full row to each item"*. One element holding all four, so the gap is between them
			     rather than a margin under each, and `Board` holds the same four the same way. */ null}
			<div class="controls">
				<${Ordered} ordering=${ordering} order=${order} onOrder=${onOrder}
					busy=${busy} empty=${items.length === 0} />

				${/*
					**Under the order and above what is showing**, which is the sequence a reader
					needs them in: how the page is arranged, then what it was narrowed to, then the
					sentence saying so and the way back out.

					**Offered on an empty page, unlike the order.** An order describes rows and has
					nothing to describe when there are none; this one is how a reader got here, and
					a page narrowed to somebody with no work is exactly where the control has to
					stay reachable.
				*/ null}
				${/* **All three answers, not the one that was here when the control had one**
				     (`#2199`). `answerable` and `unassigned` were added to `App` and not to the
				     two components between, so a page narrowed by either presented a control
				     saying it was not narrowed — and the obvious next act replaces a narrowing
				     the reader could not see they had. */ null}
				<${Whose} members=${members} whose=${whose} answerable=${answerable}
					unassigned=${unassigned} onWhose=${onWhose} busy=${busy} />

				<${Priority} selection=${selection} onPriority=${onPriority} busy=${busy} />

				<${TopLevelOnly} only=${topLevelOnly} onTopLevel=${onTopLevel} busy=${busy} />
			</div>

			${/*
				**Said only where it changes the answer** (`#986`). A prioritised project raises work
				inside a ranked order and does nothing to a page sorted newest-first, so a sentence
				over every listing would claim an effect the page is not showing — and a reader learns
				to ignore a line that is only sometimes true.
			*/ null}
			${/* **And it offers the way to stop, unless the heading already is** — `SR#2265`,
			     and the heading since `#3708`. Both name a project and both could carry the
			     control, so the rule is that the one naming *this page's* project wins: on the
			     raised project's own page the heading's toggle already says *Stop
			     prioritising*, and two identical buttons read as two different settings.
			     Everywhere else — a listing of the whole workspace, or of some other project —
			     this is the only one that can offer it.

			     A listing is narrowed to one workspace, so `prioritised` holds at most that
			     workspace's own entry and `stoppableHere`'s question is answered by
			     construction. The agenda spans them and has to ask. */ null}
			${rankedByPriority(order) && items.length > 0 && html`
				<${Focus} prioritised=${prioritised} busy=${busy}
					onStop=${onPrioritise && !(project && prioritised.includes(project))
						? () => onPrioritise(null)
						: null} />
			`}

			<${Narrowed} onWiden=${onWiden} widenTo=${widenTo} selection=${selection} />

			${/*
				**An empty page has to say which question it answered** (`#706`). *Nothing here
				yet* under the finished view reads as an empty workspace, when what it means is
				that nothing has been finished — the opposite conclusion for somebody checking
				whether an agent has been working. The caller knows which view it asked for and
				this does not, so the sentence comes from there.
			*/ null}
			${items.length === 0
				? html`<div class="empty">${empty}</div>`
				: html`
					<ul class="rows">
						${items.map((item) => html`
							<${Row} key=${item.kind + item.ref} item=${item}
								workspace=${workspace} onOpen=${onOpen} ordering=${ordering}
								place=${{ workspace, project }} onGo=${onGo}
								showAssignee=${showAssignee} showRank=${showRank}
								onComplete=${onComplete} />
						`)}
					</ul>
				`}

			${truncated && html`
				<div class="cut">
					<span>Showing ${items.length}. There are more.</span>
					${onMore && html`
						<button class="action" onClick=${onMore} disabled=${busy}>Show more</button>
					`}
				</div>
			`}
		</div>
	`;
}
