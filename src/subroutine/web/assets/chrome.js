/*
	The frame around a page rather than the page: the theme, the wordmark, the reader's menu, a
	place's heading, the footer, an item's fact sheet, and prose rendered from Markdown.

	**Split out of `app.js` by `#1849`**, which moved 10,286 lines into thirteen modules and
	changed nothing about what any of them do. Read `app.js` for what the whole app is; this
	file is one layer of it.
*/

import * as markdown from "./markdown.js";
import { html } from "./html.js";
import {
	AGENDA_VIEW, PRODUCT, addressOf, asShowing, destination, encodedPath, parseAddress,
	placeAlone, shortVersion, unviewed, viewed, withShowing,
} from "./address.js";
import { unrenderable } from "./answers.js";
import { day, here, rankOf, span } from "./dates.js";
import { followed } from "./grouping.js";
import { Icon } from "./marks.js";
import { written } from "./requests.js";

export function Note ({ note, onUndo, onDismiss }) {
	/*
		What just happened, and what to do if it was not wanted.

		**It says the outcome in words** (`#102`): the tone is a colour and carries nothing by
		itself, so a reader who cannot separate the hues loses none of it. `alert` for a
		failure and `status` for a success, because a screen reader should interrupt for one
		and not the other.

		**`act` is a second button and not a second component** (`#785`). News with something
		to do about it is what this already is — `undo` is exactly that shape — so a release
		notice is one more label rather than a modal, which is the house rule for news and the
		one thing this item asked not to build.

		**`link` makes the words that name an item a way to it** (`#3566`, Simon: *"#27 Test
		item." should be a link so I can go straight to my new item*). The sentence stays whole in
		`text` and the link is laid over the part of it `link.label` names, so the note says the
		same words with or without one. Pressed, it goes through `followed`, as a row's own link
		does, so a middle click still opens a tab.
	*/
	if (!note) return null;

	return html`
		<div class=${`note ${note.tone}`} role=${note.tone === "bad" ? "alert" : "status"}>
			<span class="said">${said(note)}</span>
			${note.undo && html`<button class="undo action" onClick=${onUndo}>Undo</button>`}
			${note.act && html`
				<button class="undo action" onClick=${note.act.go}>${note.act.label}</button>
			`}
			<button class="dismiss quiet" onClick=${onDismiss}
				aria-label="Dismiss this message">×</button>
		</div>
	`;
}

function said ({ text, link }) {
	/* A note's words, with the part that names something drawn as a link to it (`#3566`). */
	const at = link ? text.indexOf(link.label) : -1;

	if (at < 0) return text;

	return html`${text.slice(0, at)}<a href=${link.href}
		onClick=${(event) => followed(event, link.go)}
		>${link.label}</a>${text.slice(at + link.label.length)}`;
}

/* The three states a reader can be in. `system` is the absence of an attribute -
   `index.html` writes none for it, so `prefers-color-scheme` decides. */
export const THEMES = [
	["system", "Match system"],
	["light", "Light"],
	["dark", "Dark"],
];

/* **What a reader who has chosen nothing gets** (`SR#5450`, Simon 2026-11-17, amending decision
   `#906`, which defaulted to `system`): dark. `index.html`'s first-paint script says the same. */
export const DEFAULT_THEME = "dark";

export function themeChoice (storage) {
	/*
		Which theme this browser has been told to use — one of `THEMES`, never anything else.

		**Anything unrecognised reads as the default**, which is the same answer as nothing stored.
		A value written by an older version, by a person poking at storage, or by another app on
		this origin must not put the page into a state no control can get it out of.

		Takes the storage rather than reaching for `localStorage`, because storage throws in some
		privacy modes and because the render harness runs in Node, where it may not exist at all.
	*/
	try {
		const chosen = storage && storage.getItem("theme");

		return THEMES.some(([key]) => key === chosen) ? chosen : DEFAULT_THEME;
	} catch (unavailable) {
		return DEFAULT_THEME;
	}
}

export function applyTheme (chosen, storage, root) {
	/*
		Record the reader's choice and put it into force, returning what was actually applied.

		**`system` removes the attribute rather than setting one**, because the stylesheet's
		three states are two selectors and their absence — so writing `data-theme="system"` would
		be a fourth state matching neither, and the page would be stuck on light.

		Storage is written first and the attribute second, and a storage failure still applies
		the theme: not remembering it is worse than not honouring it, but only for the next load.
	*/
	const wanted = THEMES.some(([key]) => key === chosen) ? chosen : DEFAULT_THEME;

	try {
		if (storage) {
			storage.setItem("theme", wanted);
		}
	} catch (unavailable) {
		/* A private window can refuse to remember. The choice still applies to this page. */
	}

	if (root) {
		if (wanted === "system") {
			delete root.dataset.theme;
		} else {
			root.dataset.theme = wanted;
		}

		/* **And the status bar with it** (`SR#5543`, decided in `#5515`), as `index.html`'s
		   first-paint script sets it: the pinned theme's `theme-color` tag for every scheme and the
		   other for none, or the two queries back for *Match system*. */
		const bars = root.querySelectorAll
			? root.querySelectorAll('meta[name="theme-color"][data-scheme]')
			: [];

		for (const bar of bars) {
			const scheme = bar.dataset.scheme;

			bar.setAttribute(
				"media",
				wanted === "system"
					? `(prefers-color-scheme: ${scheme})`
					: scheme === wanted ? "all" : "not all",
			);
		}
	}

	return wanted;
}

export function Theme ({ chosen, onChoose }) {
	/*
		The reader's light-or-dark control — `#908`, requirement 8 of `#441`.

		**In the menu under the reader's name** (`#2599`, Simon's, reversing `#906` §4's footer).
		The reason it was in the footer still holds and the menu keeps it: §1.4 says a control
		nobody needs is not shown, and a theme is wanted by roughly everybody once and almost never
		again. What the footer could not do was be found, since on a board it sits below every
		column (`#847`); a menu under your own name is where people look for exactly this.

		Hook-free like everything else here, so the render harness can call it (`#640`). What it
		is given is the current choice; what it does is hand back a new one.
	*/
	return html`
		<label class="theme">
			<span>Theme</span>
			<select value=${chosen} onChange=${(event) => onChoose(event.currentTarget.value)}>
				${THEMES.map(([key, offer]) => html`
					<option value=${key} selected=${key === chosen}>${offer}</option>
				`)}
			</select>
		</label>
	`;
}

export function Wordmark ({ version, onHome }) {
	/*
		The masthead: what this is, which build it is, and the way home.

		**A component for the reason `Foot` is one** (`#640`). `App` uses hooks, so the render
		harness cannot call it and nothing checks anything written inside it — which is why the
		version had to leave `App`'s markup to be guarded at all rather than merely to be tidy.

		**The masthead goes home** (`#868`), and `/` is the right destination by decision `#649`
		rather than by convention alone: it is the agenda across every workspace, because a bare
		`subroutine` prints the agenda and one product answers one question the same way on both
		surfaces. **A real anchor**, never a click handler, which is what makes *open in a new
		tab*, *copy link address* and middle-click work and what makes a screen reader announce
		a link at all.

		**The build is inside the heading and outside the link** (`#1536`). The anchor means *go
		to the agenda*, and a build number read out as part of that names a worse destination
		than the one it goes to. As a sibling it is still inside the heading.

		**Which build served this page is what a trial user cannot otherwise answer**, and until
		now answering it meant scrolling to the footer. `#784` put it there for exactly this
		reason — its reader is on another machine and every defect arrives as prose — and this
		supersedes that placement rather than joining it, so the fact stays in one place.

		**Absent is *not answered yet*, never *no version*.** `/v1/me` is the first request this
		app makes and this renders before it lands, so an empty element here would report the
		absence of a fact as though it were one.

		The mark is drawn by the stylesheet rather than by markup, so there is nothing here to
		give a text alternative to: `#102` forbids saying anything in a shape alone, the word
		beside it carries the whole meaning, and a decorative `::before` is what says so.
	*/
	return html`
		<h1>
			<a href="/" onClick=${onHome}>${PRODUCT}</a>
			${version ? html`
				<span class="build" title=${version}>${shortVersion(version)}</span>
			` : null}
		</h1>
	`;
}

export function You ({
	username = null, theme = DEFAULT_THEME, onTheme, onSignOut, expanded = false, onToggle = null,
}) {
	/*
		The reader's own controls, in a menu under their name at the right-hand end of the
		masthead - `#2599`, Simon's.

		**Everything about the reader and nothing about the place**: their settings, the people on
		this instance, how the page looks on this device, and signing out. The place is the
		dropdown at the other end of the masthead, and keeping the two apart is what lets this
		stay put. They were one group with the dropdown in the middle, laid out by whatever else
		the header held, so at 1440px it sat at the right-hand edge on `/` and 706px further left
		on every workspace.

		**People, Settings and the theme came here from the footer**, which is where `#1397`,
		`#1446` and `#906` §4 had put them for one good reason that still holds: each is opened
		deliberately and rarely, so none belongs where a reader looks while working. A menu keeps
		that and adds the half the footer could not give, which is being found. On a board the
		footer is below every column (`#847`).

		**The browser's own popover**, which is behaviour bought rather than built (`#1848`): it
		closes on Escape or a click anywhere else, returns focus, and sits above everything with
		no stacking order of ours. **`expanded` mirrors it and does not decide it**, which is why
		it arrives through `onToggle`: the browser opens and closes the menu, and the caret and
		`aria-expanded` follow.

		**Plain anchors**, the settings area's own rule: a page opened deliberately and rarely costs
		nothing as a full load, and a real anchor opens in a tab.

		Hook-free, so the render harness can call it (`#640`). Nothing until `/v1/me` has said who
		the reader is, because a menu under nobody's name is a claim about nobody.
	*/
	if (!username) return null;

	return html`
		<div class="you">
			<button type="button" class="reveal" popovertarget="you-menu"
				aria-expanded=${expanded ? "true" : "false"}>
				<strong>${username}</strong>
				<${Icon} name="caret-down" />
			</button>
			<div id="you-menu" class="you-menu" popover="auto"
				onToggle=${onToggle ? (event) => onToggle(event.newState === "open") : undefined}>
				<a href="/settings">Settings</a>
				<a href="/people">People</a>
				<${Theme} chosen=${theme} onChoose=${onTheme} />
				${/* **A button because it does something** (`#927`'s M-26), and `inline` because it
				     stands in a list of links and must read as one of them. */ null}
				<button type="button" class="inline" onClick=${onSignOut}>Sign out</button>
			</div>
		</div>
	`;
}

export function Place ({
	trail = [], settings = null, atSettings = false, showing = null, onGo = null,
	/* **The project this place is**, or null on a workspace (`#3734`, `#3708`): it names the
	   settings button's scope, and it is what *Prioritise* raises. */
	project = null,
	/* Which projects are prioritised here, and how to change it - `#986`, in the heading since
	   `#3708`. */
	prioritised = [], onPrioritise = null, busy = false,
	/* **The saved views, drawn by `App`** - `#3734`: built where their state lives and placed
	   here, beside the settings. */
	saved = null,
}) {
	/*
		Where a page is, named above its content, and the way to that place's settings - `#2599`.

		**A place never named itself on the page it opens to.** On a project's agenda the only
		thing saying *Websites* was the chosen option of the dropdown, so a settings link had
		nowhere in context to go. This names the workspace and every project down to this one,
		`placeTrail`'s words, and each step above this one is a link to it.

		**The settings link is drawn only where there is one to follow**: `settings` is
		`settingsHere`'s answer, null for a reader who may change nothing here. **A word beside the
		gear**, never the gear alone (`#102`, `#906` §5).

		**And the word says whose settings they are** (`#3734`, Simon's): *Workspace settings* on a
		workspace and *Project settings* on a project, in sentence case like every other label here
		and in the command line's words. A bare *Settings* beside a workspace called *Projects* read
		as settings for projects. The menu under the reader's name keeps *Settings*, because where it
		sits already says whose they are.

		**A place's own controls sit with its name** (`#3708`, Simon's answer on `#2604`).
		*Prioritise* is here because `#982` put it where the page is about the project, and since
		`#2599` that is the heading. It was in the narrowed bar a few lines lower, which named the
		project a second time and mixed a control about the place with filters on its rows; that
		bar now says only what narrows the rows, which is `#649`'s line between the path and the
		query. **The saved views sit here too, as a drop-down beside the settings** (`#3734`), and
		nothing says the page includes what is filed under the project: a note did, on every
		project page, and the trail already names the place (Simon, 2026-09-27).

		**The controls sit beside the trail when they fit, and below it as one group when not**
		(`#3734`): a short path is one line, and a long one is two with the controls at the right,
		rather than squeezed into whatever width the trail leaves.

		**It says what it will displace before it does it**, which is `#986`'s anti-spiral argument
		made visible: choosing this project is also the other one stopping, and a reader who is not
		shown the trade is the reader who sets a fifth one.

		**A workspace's journal is not a button here any more** (`#3573`). It is a tab beside
		*agenda*, *list* and *board*, where it reads as one more way of looking at the workspace,
		and a copy beside the settings would be two ways in to one page.

		**On the settings page itself the trail ends in *Settings*** and every step is a link, the
		place's own included, because that is the way back to the work from there.

		**`showing` rides on each address** where the page has one, so a middle-click opens the
		place arranged as the reader has it, and `onGo` moves this tab without a load. That is the
		dropdown's route exactly, since a trail is the same places read upwards; the settings page
		passes neither and its steps are plain anchors, like everything else in that area.
	*/
	if (!trail || trail.length === 0) return null;

	const last = trail.length - 1;

	/* **Whether this project is the one raised**, and which one choosing it would displace. */
	const raised = Boolean(project) && prioritised.includes(project);
	const displaces = prioritised.find((one) => one !== project) || null;

	/* **The place's own controls**, drawn only where there is one: the settings page has none. */
	const here = !atSettings && (saved || (project && onPrioritise) || settings);

	return html`
		<div class="place">
			<h2 class="trail">
				${trail.map((step, at) => html`
					${at > 0 ? html`<span class="step" aria-hidden="true">›</span>` : null}
					${at === last && !atSettings
						? html`<span aria-current="page">${step.label}</span>`
						: html`<a href=${showing ? withShowing(step.address, showing) : step.address}
								onClick=${onGo
									? (event) => followed(event, () => onGo(step.address))
									: undefined}>${step.label}</a>`}
				`)}
				${atSettings ? html`
					<span class="step" aria-hidden="true">›</span>
					<span aria-current="page">Settings</span>
				` : null}
			</h2>
			${here ? html`
				<div class="here">
					${saved}
					${project && onPrioritise ? html`
						<button type="button" class="prioritise action" disabled=${busy}
							onClick=${() => onPrioritise(raised ? null : project)}
							title=${raised
								? "Stop raising this project's work"
								: displaces
									? `Raise this project's work - ${displaces} stops being the priority`
									: "Raise this project's work above the rest"}
							>${raised ? "Stop prioritising" : "Prioritise"}</button>
					` : null}
					${settings ? html`
						<a class="place-settings" href=${settings}><${Icon} name="gear" />${
							project ? "Project settings" : "Workspace settings"
						}</a>
					` : null}
				</div>
			` : null}
		</div>
	`;
}

/*
	The id of the panel *Save this view* opens - `#3734`. Named once, because `App` closes the panel
	after a save and the button opens it, and two spellings of one id is a panel nothing can close.
*/
export const SAVING_VIEW = "save-view";

/*
	The id of the menu of saved views - `#3751`. Named once for `SAVING_VIEW`'s reason: the button
	opens the menu by this id, and two spellings of one id is a menu no button opens.
*/
export const PICKING_VIEW = "pick-view";

function fitBelow (menu) {
	/*
		**As tall as the space under its button, and no taller** (`#3942`), measured as it opens.
		Taller than that space, the menu overflowed in both places it may open, under the button and
		inside the screen's left edge, and the browser kept the first: on a narrow, short screen it
		sat 15 px off the left and ran past the bottom, so the views below the fold could not be
		reached. No rule in the stylesheet can know the space below a button, so it is measured here,
		and the menu scrolls within it.
	*/
	const button = globalThis.document?.querySelector(`[popovertarget="${menu.id}"]`);

	if (!button) return;

	const below = globalThis.innerHeight - button.getBoundingClientRect().bottom;

	menu.style.maxHeight = `${Math.max(below - 16, 64)}px`;
}

export function SavedViews ({
	views = [], showing = null, unkept = [], saving = false, forgetting = null, busy = false,
	onApply = null, onSave = null, onStartSaving = null, onStopSaving = null,
	onStartForgetting = null, onForget = null, mayShare = false,
	/* **The page's project, and the way back to no view** - `#3739` and `#3738`. Which view is
	   showing depends on the place as well as the search line, and *None* leaves the one that
	   is. */
	project = null, onClear = null,
	/* **The workspace the views belong to, and the menu's own state** - `#3751`. Each view is a
	   link, and its address is the workspace's; `picking` mirrors the menu and does not decide it,
	   as `saving` does the panel. */
	workspace = null, picking = false, onPicking = null,
}) {
	/*
		The views somebody saved, as a menu in the place's heading beside its settings - `#3096`,
		`#3734` for where and in what shape (Simon, 2026-09-27), and `#3751` for the menu (Simon,
		2026-09-28).

		**A menu of links rather than a row of buttons or a select.** A row grew with every view
		saved: twelve took three lines wherever they were put. A select held any number in the width
		of its longest name, and applied a view on `change`, which Chromium fires for each arrow key
		in a closed select - so a keyboard reader applied every view they passed (WCAG 3.2.2). A
		button names the view the page is on, or *Choose* when the page is not a saved view - Simon's
		word, since the label already says *Views* - and opens the views as links, which apply
		nothing until one is followed.

		**Away from the arrangement chips**, which is not only a taste: `VIEWS` is three
		arrangements of *work* and `viewOf` refuses a word that is not one of them, so a saved view
		drawn as a fourth chip would be a page the address grammar cannot express. A view *selects*;
		an arrangement *draws*. They sit apart because they are not the same kind of thing.

		**Drawn even when there is nothing saved**, which is Simon's other answer and against
		this app's usual instinct: `use` and `connections` are hidden until there is something to
		choose between. The difference is that those two have a second way in and this has none -
		a reader who has never seen the control cannot ask for the feature, so the empty state
		names the one action and nothing else.

		**Each view is a link to its own address**: what the view shows, and never its name
		(`#649`), so what the reader sends a colleague stays the thing they are looking at, and it
		opens in a new tab as any other link does. A plain click stays in the app and goes through
		`onApply`, and `viewed` answers both the link's address and where the click goes.

		**A view that is showing is left from the same menu** (`#3738`, found by Simon): its first
		entry is then *None*, which returns to the workspace's own page in the same arrangement with
		nothing narrowed - `unviewed`'s answer, for the link and the click alike. That is the level a
		view is applied at (`#3144`), so it is the page as it would be with no view. While no view is
		showing there is nothing to leave, and no *None*.

		**Which view is showing is a question about the place as well as the search** (`#3739`). A
		view is applied at its workspace's own level, so it is showing only there; an agenda saved on
		a project is applied on that project with no search line (`#3588`), so it is showing on that
		project's agenda. Asked of the search line alone, the second was never showing, and the
		first was showing on every project whose page happened to carry the same search.

		**Each view the reader may forget carries its own *Forget*** (`#3751`), as each button in
		the row did. A select could carry no control on an option, so *Forget* acted on the view that
		was showing; beside each entry, the view forgotten is always the one named.

		**Saving opens a panel under its button**, the browser's own popover as the menu under the
		reader's name uses (`#1848`), so opening the form moves nothing on the page. **`saving`
		mirrors it and does not decide it**: the browser opens and closes the panel, and the form
		inside is drawn only while it is open, so each opening starts empty.
	*/
	if (!views.length && !onStartSaving) return null;

	const chosen = (view) => {
		if (!showing || !showing.selection || showing.view !== view.arrangement) return false;

		const place = view.arrangement === AGENDA_VIEW ? placeAlone(view.q) : null;

		if (place) return !showing.selection.q && project === place;

		/* **Everything a view sets, not only its search** (`#3751`). Two views apart only in their
		   order or grouping were both showing, so the select named the first of them and *Forget*
		   deleted it: the view nobody chose, and a view has no trash. Compared with what `asShowing`
		   makes of the view, so the question is the one applying it answers. */
		const applied = asShowing(view).selection;

		return !project && ["q", "order", "group_by"].every(
			(key) => (showing.selection[key] || null) === (applied[key] || null),
		);
	};

	/* **The view this page is showing, if it is one**, and whether this reader may forget it. */
	const current = views.find(chosen) || null;
	/* **What the instance says this reader may do** (`SR#4577`, decision `#4532`): `may` on each
	   view, asked of the check forgetting makes. This re-derived *the owner, or an administrator
	   for a shared one*, and missed `task:write`, so a viewer demoted after saving a view was
	   offered a *Forget* the instance refused. */
	const mayForget = (view) => Boolean(onForget && (view.may || []).includes("forget"));

	/* **The menu closes with the choice** (`#3751`), as the save panel closes with a save: a plain
	   click stays in the app rather than loading a page, so nothing else would close it. Any other
	   click - into a new tab, say - leaves the menu open and the app out of it, which `followed`
	   decides. */
	const choosing = (act) => (event) => followed(event, () => {
		const menu = event.currentTarget.closest("[popover]");

		if (menu && menu.hidePopover) menu.hidePopover();

		act();
	});

	return html`
		<div class="saved-views">
			${/* **Nothing is said about there being nothing** - Simon, 2026-09-21: an empty control
			     names the one action and nothing else, so with nothing saved it is this label and the
			     button beside it. */ null}
			<span class="saved-views-label">Views</span>

			${views.length ? html`
				${/* **Named by the view that is showing, or *Choose*** (`#3734`, Simon's word), and said
				     whole to a reader who hears it, since the label beside it is not part of its name. */ null}
				<button type="button" class="reveal saved-views-pick" disabled=${busy}
					popovertarget=${PICKING_VIEW} aria-expanded=${picking ? "true" : "false"}
					aria-label=${`Views: ${current ? current.title : "choose one"}`}>
					<span class="saved-views-current">${current ? current.title : "Choose"}</span>
					<${Icon} name="caret-down" />
				</button>
				<div id=${PICKING_VIEW} class="saved-views-menu" popover="auto"
					onBeforeToggle=${(event) => event.newState === "open" && fitBelow(event.currentTarget)}
					onToggle=${(event) => onPicking && onPicking(event.newState === "open")}>
					${/* ***None* while a view is showing** (`#3738`): the way back to the page with no
					     view, and there is nothing to leave otherwise. */ null}
					${current ? html`
						<a class="saved-views-none" href=${destination(unviewed(showing, workspace))}
							onClick=${choosing(() => onClear && onClear())}>None</a>
					` : null}
					${views.map((view) => html`
						<span key=${view.key} class="saved-view">
							${/* **The word, never a colour alone** - decision `#102`. A shared view is
							     somebody's statement about how the team's queue is read, and which ones those are
							     is information a reader acts on. */ null}
							<a href=${destination(viewed(view, workspace))}
								aria-current=${current && current.key === view.key ? "true" : undefined}
								onClick=${choosing(() => onApply && onApply(view))}
								>${view.title}${view.shared
									? (view.about_the_reader ? " (shared, each reader's own)" : " (shared)")
									: ""}</a>
							${/* **A workspace's administrator may forget a shared view** (`#3142`), as they
							     may take a comment out, and may not change one. **Asks first, because there is
							     no trash for a view**: a task deleted by mistake comes back, and a view does
							     not, and the name goes back to the workspace with it. Two clicks rather than a
							     modal, which is this app's idiom (`#785`). */ null}
							${mayForget(view) ? (
								forgetting === view.key
									? html`
										<span class="saved-view-asking">
											Forget ${view.title}?
											<button type="button" class="action" disabled=${busy}
												onClick=${() => onForget(view)}>Yes</button>
											<button type="button" class="quiet"
												onClick=${() => onStartForgetting(null)}>No</button>
										</span>
									`
									: html`
										<button type="button" class="quiet saved-view-forget" disabled=${busy}
											aria-label=${`Forget ${view.title}`}
											onClick=${() => onStartForgetting(view.key)}>×</button>
									`
							) : null}
						</span>
					`)}
				</div>
			` : null}

			${/* **A reveal stays where it is and turns its caret** (`#1046` rule 4, Simon's *"a
			     button which reveals more content should indicate that"*). The first version of this
			     hid itself while the form was open, which is not a reveal at all: `aria-expanded`
			     could only ever say false, and the guard said so. */ null}
			${onStartSaving ? html`
				<button type="button" class="reveal saved-views-save" disabled=${busy}
					popovertarget=${SAVING_VIEW} aria-expanded=${saving ? "true" : "false"}>
					Save this view
					<${Icon} name="caret-down" />
				</button>
				<div id=${SAVING_VIEW} class="saved-views-panel" popover="auto"
					onToggle=${(event) => (event.newState === "open"
						? onStartSaving()
						: onStopSaving && onStopSaving())}>
					${saving ? html`
						<form class="saved-views-form" onSubmit=${(event) => {
							event.preventDefault();

							const named = new FormData(event.target).get("title");

							if (String(named || "").trim()) onSave(String(named).trim(),
								Boolean(event.target.elements.shared && event.target.elements.shared.checked));
						}}>
							<label>
								<span>Call it</span>
								<input name="title" maxlength="128" required
									placeholder="My bugs" aria-label="What to call this view" />
							</label>
							${/* **Offered to a reader who may share** (`#3158`): sharing needs
							     `project:write`, and a box that could only be refused drew an empty
							     banner. */ null}
							${mayShare ? html`
								<label class="saved-views-shared">
									<input type="checkbox" name="shared" />
									<span>Let the workspace see it</span>
								</label>
							` : null}
							<button type="submit" class="primary" disabled=${busy}>Save</button>

							${/* **What it cannot keep, said before it is saved rather than after.** A
							     control that saved a page whose narrowing it cannot hold would give back
							     something other than what was showing, under the name the reader chose
							     for what *was* showing. */ null}
							${unkept.length ? html`
								<p class="saved-views-unkept">
									A saved view cannot keep ${unkept.join(", and ")}.
								</p>
							` : null}
						</form>
					` : null}
				</div>
			` : null}
		</div>
	`;
}


export function Foot ({ count }) {
	/*
		What is on screen, and where this instance's own reference is.

		**Nothing here is a way into anything a reader works with** (`#2599`). People, Settings
		and the theme moved to the menu under the reader's name: on a board this footer sits below
		every column (`#847`), and a way in that nobody finds is a way in that does not exist. What
		stays is looked up rather than used.

		**Which instance served the page moved to the masthead** (`#1536`), and this no longer
		reports it. `#784` put it here because Simon reads this browser from another machine
		and every defect he finds arrives as prose, so *which build* had to be answerable —
		that reason is unchanged and is better served above the fold, by a reader who should
		not have to scroll to answer it. One fact, in one place; the version is still the
		instance's rather than the page's, because §22.3 forbids the build step that would
		give a page one.

		A component rather than markup inside `App` for the reason every component here is one:
		`App` uses hooks, so the render harness cannot call it and nothing checks what it says
		(`#640`). Written without hooks, this can be checked.
	*/
	return html`
		<footer class="foot">
			${/* **Counts what is on screen, not what was last fetched** (`#652`). */ null}
			<span>${count} ${count === 1 ? "item" : "items"}</span>
			<a href="/v1/docs/agent">API</a>
			<a href="https://github.com/simonholliday/subroutine">Source</a>
		</footer>
	`;
}

function revisedInWords (revisions) {
	/* The value half of the *Revised* row: how many times, by whom, and when.

	   `once` rather than `1 time`, matching `views.revised_in_words` — and the name is left
	   out where the event recorded no actor rather than replaced by a placeholder, because
	   *somebody revised this* is the whole of what is known. More than once, the name and
	   the day are the last revision's and the words say so (`#2709`), as that function's do;
	   `tests/test_revisions.py` holds the two to one sentence. */
	const times = revisions.count === 1 ? "once" : `${revisions.count} times, last`;
	const who = revisions.last_by ? ` by @${revisions.last_by}` : "";

	return `${times}${who} on ${day(revisions.last_at, here())}`;
}


export function Facts ({
	item, prioritised = [],
	/* **What turns the two addresses in here into links** — `#2205`, Simon: *"Projects should
	   be linked. Parent items should be linked (tasks or documents)."* Both are optional and
	   both are checked, which is `#251`'s rule: a surface that cannot navigate renders the
	   words and no anchor, rather than an anchor whose only outcome is a page that has not
	   moved. The render harness supplies every handler, so the unlinked case needs a caller
	   that genuinely has neither — which is what `workspace` being absent means. */
	workspace = null, onGo = null, onOpen = null,
}) {
	/*
		**A field nobody set is not printed** (§12.2c). That rule is what lets `subroutine show`
		answer "buy milk" with a number, a title and nothing else, and it is the same rule here:
		a screen of empty labels tells a reader this system wants things from them.
	*/
	const rows = [];
	const add = (label, value) => value && rows.push([label, value]);

	/*
		**Compared on the path, never on the key.** A key is unique only among its siblings since
		`#958`, so two projects may be keyed `dist` and comparing keys would mark the wrong one.
	*/
	const raised = prioritised.includes(item.project_path || item.project_key);

	/*
		**Status, type, assignee and tags are marks now** (`#1019`) and are not repeated here —
		a fact sheet three lines below a chip saying the same word is the duplication this
		change was about, one surface along.

		**The project stays and is not one of those**, because only this row can say
		*(prioritised)*. `#982` §4 refuses that as a *mark* — it would appear on 84% of rows
		here, and a visible magnitude invites *"can I set it to 2?"*, which is the dial that
		design declines. `#986` put it here for the opposite reason: a fact sheet is about one
		item, so the rule that drops a repeated mark does not reach it, and it answers *why is
		this ranked where it is* exactly once, beside the project it is about.
	*/
	/*
		**A link to the project, exactly where a row's chip goes** — `#2205`. `marks` builds
		the same path for the chip above this sheet, and both are the place `#649` puts on the
		path rather than a narrowing: clicking either goes there.

		**The whole path, not the key.** A key is unique only among its siblings (`#958`), so
		`/{workspace}/{key}` is not an address of anything for a nested project — where the
		label stays the key, because that is what somebody types and what every row shows.

		**`(prioritised)` sits outside the anchor.** It is a fact about the project and not
		part of its address, and a link whose text is `web (prioritised)` invites the reading
		that the parenthesis is part of the name.
	*/
	const inside = workspace && item.project_key
		? `/${encodeURIComponent(workspace)}`
			+ `/${encodedPath(item.project_path || item.project_key)}`
		: null;

	add("Project", item.project_key && html`
		${inside && onGo
			? html`<a href=${inside}
				onClick=${(event) => followed(event, () => onGo(inside))}
				>${item.project_key}</a>`
			: item.project_key}${raised ? " (prioritised)" : ""}
	`);
	/* **Whom a document is in force for, said only when it is everybody** (`#4133`): every document
	   binds its own project until somebody marks it, and a default nobody chose is not printed.
	   **Marked is not binding** (`#4853`): a draft, a note, a rule in the trash and one inside a
	   private project are marked for the whole workspace and bind nobody outside. **Whether one does
	   is the instance's to say** (`#5182`), as the row's `binds_everyone` (`#5120`): *Binds* where it
	   does, and the mark alone where it does not or an older instance does not say, as `show` does. */
	add(
		item.binds_everyone ? "Binds" : "Marked to bind",
		item.binds === "workspace" && "the whole workspace",
	);
	add(
		"Priority",
		rankOf(item),
	);
	/* **`snoozed_until` was settable before it was showable**, which `#756` made worse rather than
	   introduced: the form can set it, and a field a reader can write and never read back is
	   `#515`'s shape — every step reports success and they are left confirming the wrong
	   conclusion. The CLI has printed it as *from <date>* since M1. */
	/* **A span is one fact, not two rows** (`#1238`): *14 to 28 August* is what somebody
	   wrote, and what they should read back. A start alone keeps its own word. */
	if (item.starts_at && item.ends_at) {
		add("When", span(item.starts_at, item.ends_at, item.timezone, item.starts_is_all_day));
	} else {
		add("Starts", day(item.starts_at, item.timezone, item.starts_is_all_day));
	}
	add("Due", day(item.due_at, item.timezone, item.due_is_all_day));
	/* **Named for what it does rather than for the column it used to share** (`#854`). This
	   line and the one above both read `snoozed_until` and `start_at` before the rename, so
	   the item page said *Starts* about a defer while the form beneath it said *Hidden until*
	   about the same value — one column under two opposite names, three clicks apart. */
	add("Deferred until", day(item.snoozed_until, item.timezone, item.snoozed_is_all_day));
	/*
		**How it repeats, in the words the *rule* produces** — `#925`, and §6.7's whole argument.
		Simon: *"an indicator of how the task repeats, based on its parsed and translated status
		in the database, **not** the original string that I typed in (which could have been
		misinterpreted)"*.

		`recurrence_description` is generated on the server by `recurrence.describe`, so this is
		the one sentence every surface shows and no client holds a copy of the grammar. The
		phrase somebody typed is deliberately not here: reading your own input back confirms
		nothing, which is the difference between a check and a mirror.
	*/
	add("Repeats", item.recurrence_description);
	add("Estimate", item.estimate_human);
	/*
		**The item this is filed under, as a link** — `#2205`. It has been a fact and never an
		address since nesting shipped, on the one page where a reader most wants to go up.

		**The parent is the same kind as the child**, which is `#2173`'s two-trees design
		rather than a guess: a task lives under a task and a document under a document, in two
		columns, and cross-kind cannot be expressed. So the kind is this item's own.

		**And the same project, which is why no second fetch is needed.** `tasks.move` and
		`documents.move` both refuse a parent in another project by name, so the readable form
		of the parent's address is built from the child's own path. Without that the durable
		`/{workspace}/{ref}` would be the only honest answer — correct, and one segment poorer
		than every other link on the page.

		**Followed in this tab through `onOpen`**, as the parts and links lists are: the app
		already knows how to show an item, and a real anchor is what makes it copyable and
		openable in a new one.
	*/
	const above = item.parent_ref
		? { ref: item.parent_ref, kind: item.kind === "document" ? "document" : "task" }
		: null;
	const upwards = above && workspace
		? addressOf(
			{ ...above, project_key: item.project_key, project_path: item.project_path },
			workspace,
		)
		: null;

	add("Parent", above && html`
		${upwards && onOpen
			? html`<a href=${upwards}
				onClick=${(event) => followed(event, () => onOpen(above))}
				>#${above.ref} ${item.parent_title || ""}</a>`
			: `#${above.ref} ${item.parent_title || ""}`}
	`);
	/* **An instant, so it carries its time** — `#1934`. `day`'s third argument defaults to
	   `true`, which drops the clock, so a value recorded to the microsecond was rendered as a
	   bare day: `Updated` moves for any change at all — a status, a rank, an assignee — and on
	   an item touched three times in an afternoon it said the same thing before and after.

	   **No zone, which is the same call `day`'s own docstring describes.** For a genuine
	   instant the question is *when was this, where I am*, so the reader's own offset is the
	   right one; `Starts` and `Due` pass `item.timezone` because a day-scale fact belongs to
	   the zone that stored it.

	   **The three day-scale rows above are deliberately untouched.** `Starts: 1 Sept 2026`
	   means the writer said a day, and printing `00:00` there would invent precision nobody
	   supplied — `#746` refuses that in as many words. They already show a time when there is
	   one, which `#864` built. */
	add("Updated", day(item.updated_at, here(), false));

	/* **That the body has been replaced, which nothing said until `#1768`.** `Updated` above
	   moves for any change at all — a status, an assignee, a rank — so it could never answer
	   *is what I am reading a later draft than the comment beneath it*. This counts only
	   replacements of the body, which is what decision `#1766` asks people to make instead of
	   correcting underneath.

	   **The words are `views.revised_in_words`' and the arrangement is not**, deliberately.
	   Every other row here is a label and a value in a definition list, and a sentence
	   repeating its own label would read wrongly in that column — so the count, the name and
	   the day are the same and the leading word is the `<dt>`. `views.principal_named` has
	   the same shape for the same reason: this is the one renderer that is not Python. */
	add("Revised", item.revisions ? revisedInWords(item.revisions) : null);

	if (rows.length === 0) return null;

	return html`
		<dl class="facts">
			${rows.map(([label, value]) => html`
				<dt>${label}</dt><dd>${value}</dd>
			`)}
		</dl>
	`;
}

export function Prose ({ text, className, where, onOpen }) {
	/*
		**The whole of this app's trust boundary, and the only `dangerouslySetInnerHTML` in
		it.** Everything a reader sees as formatted text arrives here, and the safety of that
		is entirely `markdown.render`'s: it escapes every run of text it emits and constructs
		every tag itself, so nothing written into a description can become markup.

		A second call site would be a second thing to be sure about. If formatted text is
		needed somewhere else, use this component rather than the property it wraps.

		`where` turns a `#42` in the prose into a link to that item, and its absence leaves one
		as text — which is what it was before `#638` and what it stays wherever the workspace is
		not known.
	*/

	/*
		Mentions are caught here rather than followed.

		The anchor is a real one, so it copies, opens in a new tab and works with JavaScript
		off — the whole reason `#638` puts an address on every item. Following it in *this* tab
		would reload the page for a link to something the app already knows how to show, which
		on a description with forty mentions in it is forty page loads. One listener on the
		container rather than one per link, because the HTML is set as a string and there is
		nothing to attach a handler to.
	*/
	const caught = (event) => {
		if (!onOpen) return;

		const anchor = event.target.closest && event.target.closest("a.mention");

		if (!anchor) return;

		const asked = parseAddress(new URL(anchor.href, window.location.origin).pathname);

		if (asked === null) return;

		/* **`opens` was written from the copy that used to be here** (`#722`), which was the only
		   place in the app that had the rule. It is shared now, so a row and a mention behave the
		   same way — which is what a reader expects and what they did not get. */
		followed(event, () => onOpen({ ref: asked.ref }));
	};

	/*
		**Rendering stored text cannot take the page with it** (`#680`).

		This is the only place arbitrary input becomes output, and the input is written by
		anybody with a credential — including on *somebody else's* item, since a comment renders
		through here too. `#679` closed the one way it was known to fail; this closes the ones
		nobody has found, and unlike the boundary above it depends on no framework behaviour, so
		the harness can prove it.

		The text is shown escaped rather than dropped, because a description a reader cannot see
		at all is worse than one that lost its formatting.
	*/
	let rendered;

	try {
		rendered = markdown.render(text, where);
	} catch (failure) {
		const note = unrenderable(failure, "This text");

		/*
			**The fallback may not repeat the step that failed, and the first version did.**
			It showed the text by way of `String(text)` — which is the first thing `render`
			does, so a value that threw *there* threw again here and the catch achieved
			nothing. Caught by the test, which is the whole reason the payload is a value that
			fails on being stringified rather than one that nests too deeply.
		*/
		let written = "";

		try {
			written = String(text);
		} catch (_) {
			written = "";
		}

		rendered = `<p class="broke"><strong>${markdown.escaped(note.said)}</strong> `
			+ `${markdown.escaped(note.detail)}</p>`
			+ (written === "" ? "" : `<pre><code>${markdown.escaped(written)}</code></pre>`);
	}

	return html`<div class=${className} onClick=${caught}
		dangerouslySetInnerHTML=${{ __html: rendered }}></div>`;
}
