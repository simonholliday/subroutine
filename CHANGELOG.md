# Changelog

Notable changes, newest first. Dates are the date of the release.

**A release that changes the database schema says so at the top of its own section**, and CI
fails if it does not. `scripts/check_release_notes.py` compares the migration head against the
most recent tag rather than trusting anybody to remember, so the notice appears in the
unreleased section on the day the migration lands — written by whoever wrote the migration, not
by whoever cuts the release in a hurry three weeks later. `--emit` prints the wording.

The point of it is that you can *plan* a database upgrade instead of meeting one halfway
through installing something. See [docs/hosting.md](docs/hosting.md#upgrading) for what the
upgrade involves.

## 1.0.0 — 2026-12-24

> **If you use the `subroutine` plugin in Claude Code, it stays on 0.10.x until you refresh
> it.** It runs the version its manifest names and never moves to a new minor on its own. Run
> `claude plugin marketplace update subroutine`, then `claude plugin update
> subroutine@subroutine`, and start a new session. **Where your work is in a database on this
> machine, upgrade the program in your terminal and run `subroutine db upgrade` at the same
> time**: the refreshed plugin refuses a database that has not been upgraded, and the older
> program refuses one that has. `subroutine-remote` takes its tools from your server, so it
> follows whatever version the server runs.

> **This release changes the database schema**, to `32df552a240f`. Its last step changes no table:
> it finds the mentions again in every description, document and comment holding `/#`, so a
> backlink another workspace's address made is gone after it.
>
> Install it, then run `subroutine db upgrade`. That reports both versions, takes a
> verified backup, migrates and checks the result - in that order. Stop the service
> first if you are running one; expect it to be down for the length of the migration.

- **A setting of the instance written anywhere under `connections` stops every command but `serve`
  and `mcp` until it is moved - check `config.toml` before upgrading.** TOML files every key after
  a table's header into that table, so `protected = true` written below one protected nothing, and
  nor did `connections.protected = true`, `[[connections]]` or `[connections.work.more]`: commands
  said it had no effect, or nothing at all, those that read a connection then refused the file
  anyway, and `db restore` replaced the database without asking. Each command now refuses the file
  in one sentence saying where to write it instead; `serve` and `mcp` say the same and go on, and
  `doctor` names it.

- **A PostgreSQL restore says when its tools are newer than the server.** `pg_restore` from
  version 17 cannot restore into a version 16 server, so on a machine whose client tools are newer
  than its server - Ubuntu 26.04's beside a `postgres:16` container, say - every restore failed in
  PostgreSQL's words, naming neither version. `db restore` now refuses before anything is touched,
  naming both versions and the tools to use instead. **And from version 17 `pg_dump` writes
  archives version 16's tools cannot read**, so on such a machine every backup could be restored
  only into a newer server, and nothing said so until a restore: `db backup` and `doctor` now warn
  of a `pg_dump` newer than the server, and a restore of a backup this `pg_restore` cannot read says
  so in PostgreSQL's words before anything is touched. Where newer tools wrote it, it names the
  server's own tools, and a newer server only where those cannot read it.
- **`db restore --recover` refuses a backup taken from another instance.** Recovering one instance's
  backup into another restored it without a word and gave the second the first's identity, so two
  instances claimed one and an agent's cache keyed on it pointed at the wrong data. It now refuses
  before anything is replaced, naming both, and says how to set this database aside to recover
  into it, or to pass `--as-clone`. A database that holds no instance yet still takes it, and so
  does one `init` has just made and nothing has used since, as on a fresh machine; the stored
  context is then cleared, since it named what `init` made. An empty PostgreSQL database takes a
  restore without a safety copy, as an empty SQLite file does, where it was called damaged.
- **What 1.0 promises is written down.** The README says which surfaces follow semantic versioning
  from 1.0 and what a newer program owes an older instance; `SECURITY.md` and the package's classifier
  stop calling Subroutine early.

- **`--hide-nothing` refuses an empty `--hide-status` or `--hide-document-status` beside it.** The
  empty one asks for the list to go back to inheriting, the opposite of offering every status, and
  it was dropped without a word.

- **A project or workspace hides task statuses and document statuses separately.** Tasks and
  documents share some status keys - both have `superseded` - so hiding one kind's status hid the
  other's, and renaming or deleting one kind's status silently changed what the other kind hid.
  `statuses.hidden` now takes task statuses alone and the new `document_statuses.hidden` document
  statuses, each refusing a key of another kind; a project publishes each in force, as
  `hidden_statuses` and `hidden_document_statuses`; the terminal sets them with `--hide-status` and
  `--hide-document-status`, and `--hide-nothing` offers both in full; the settings page draws a row
  for each. The upgrade splits every stored list by the kinds that hold each key, so what was hidden
  stays hidden, and drops a project status's key, which no picker read.

- **The terminal's list orders titles nearer the way the browser does.** It merged a page per
  workspace and per kind by code point, so every capital came before every lower-case letter; it
  compares titles case-folded now. Accents and punctuation can still order differently from the
  PostgreSQL collation the browser shows.

- **A project moved out from under a private parent no longer names it in its history or the change
  feed.** Its `parent_id` and `path` gave the parent's id to everybody who could see the moved
  project, and the journal printed the path whole; each side through the parent is said as unseen,
  as a task's project now is.

- **An item's history and the change feed no longer name a project, parent or series their reader
  cannot see.** A task moved out of a private project gave that project's id to everybody who could
  see the task; that side is now said as unseen, as a link's hidden end already was, and the journal
  says *something you cannot see* where it said *nothing*. A task or document taken out from under a
  parent its reader cannot see, and then moved, no longer gives that parent's id or number. An
  occurrence filed apart from a series its reader cannot see no longer gives the series' number, and
  the terminal and the browser read its rule to know that it repeats. Prioritising a private project
  gave its id, in the change feed, to every member of the workspace; that side is said as unseen
  too, and the journal says *something you cannot see*.

- **The hosting guide's backup transcripts are real runs again.** Its three `db backup` and
  `db backups` blocks left out the line saying what each copy holds, and the listing left out why
  each copy was taken, so none was output the program could print. All three are pasted from
  real runs, and a test now fails the build when a quoted backup stops saying what it holds.

- **A search says how many finished things and retired documents it also matched, and takes its
  words unquoted.** It leaves both out, as a list does, and said nothing of them; it now gives the
  count and the search that finds them, in the terminal and the agent tools, without counting
  anything it listed. `subroutine search water plants` searches for both words where it was
  refused. And `list --to-act-on` counts only the deferred work `--deferred` would add, and its
  hint names the command as you typed it.

- **Restoring a project by its address restores the one in the trash.** Where a live project had
  since taken that address, a restore could answer with the live one and restore nothing,
  depending on which of the two the database found first. It now says the address is another
  project's key, and two in the trash at one address are refused, naming each by its id. So is a
  bare name that a live project and one in the trash at the same address both answer to.

- **A credential that may only read tasks cannot tell a workspace's members by naming them.**
  Naming a member as a task's assignee, by its field, in a captured line or in a change, was
  refused for want of `task:write`, and naming anybody else said there was nobody called that
  here, because the name was looked up first. Whether the credential may write is asked first
  now, so every name gets the same refusal - and so does every id named as a new document's
  maintainer.

- **The browser shows an assignee it cannot offer, wherever it asks who.** The detail pane's
  quick *Assigned to* select, and the listing's *Whose work* filter opened on an address naming
  them, showed an empty box for somebody who has left, somebody you cannot list, or a name typed
  into the address, so neither said who the work was given to or why the list was short. Each
  shows the name now, as the edit form already did.

- **Each unexpected failure is logged once.** Every one was logged with its whole traceback twice -
  the program's record, then the server's *Exception in ASGI application* - so the log never ended
  on the warning that the database is behind its schema. `subroutine serve` drops the server's
  copy. An app run under your own uvicorn or gunicorn needs
  `subroutine.api.logs.report_each_error_once()` called beside `redact_access_logs()`; without it
  each failure is still logged twice. And a database that refuses a connection is no longer asked
  its schema a second time after each failure.

- **The connecting guide's first command for an agent asks for the plugin's own series.**
  `uvx subroutine init` fetched the newest release, so once a newer minor was out it made an
  instance the plugin's program may not read, and every tool call was refused. It names the
  plugin's series now, quoted because zsh reads `~` and `=` itself, and each release moves it with
  the plugin; the agent tools quote the command they print the same way.

- **A search says where it matched each row when its line also names a field.** The search a count
  line tells you to run, `subroutine search water status_category:done,cancelled`, said each
  finished row matched `elsewhere` - somewhere you could not see - when its title held the word, in
  the terminal and in `--json`. It says `title` now, and marks each word of a search in the title,
  where a search of two words marked neither; and `search 42 type:task` says #42 matched by its
  `number`.

- **A count of what a list left out says *at least* when there may be more.** With more deferred
  work or events than its limit, `list` counted only as many as the limit and said that number as
  though it were all of them, and so did the agent tools' count of events.

- **`me` assigns work to whoever is asking, as it already lists it.** `@me` in a captured line
  and an assignee of `me` were refused as nobody called 'me'; for an agent, `me` is the agent
  itself. An account whose username is 32 hex characters can now be named by it, and no new
  account may take such a name. And a name captured in the text no longer refuses a request that
  names its own assignee.

- **The browser no longer marks cancelled work Overdue, and offers Prioritise only to whoever may
  use it.** A cancelled task with a passed deadline read *Overdue* beside *cancelled*, and members
  and contributors were shown Prioritise, and on the agenda *Stop prioritising*, which then refused
  them.

- **The browser starts dark.** A reader who has not chosen a theme now gets the dark one, whatever
  their device prefers, and so does the page a sign-in link opens. *Match system* and *Light* are
  still in the menu under your name, and a choice made there is kept as before. A phone's status
  bar takes the colour of the theme on screen, and an installed app starts on a dark screen
  rather than a light one.

- **Twelve more collections that limited nothing say so, a link's far end names its workspace, and
  the app's manifest and service worker take a query.** An item's links, tree, backlinks, governing
  documents and proposed links, a task's verifications, a project's and a workspace's members and
  the four instance listings reported `page.limit` as the rows they returned; it is `null` there
  now, as for the six before. A link's `other.workspace` was always `null`. And `/app/sw.js` and
  `/app/manifest.webmanifest` refused a query such as `?v=2`, which the app's other files take.

- **Every collection returned whole says how many rows it holds, in `page.total`.** A workspace's
  and a project's members and the four instance listings said `null`, where every other
  collection returned whole gave its count; each gives it now.

- **An item's address in another workspace is no longer read as a mention of this workspace's
  item.** `metacortex/#42`, pasted from the terminal into a description or a comment, made a
  backlink on this workspace's `#42`, and the browser linked it there. An item here is mentioned
  as `#42`: its own long form is not read as a mention either. A backlink one made before goes
  when the database is upgraded.
- **The browser no longer links a `#42` written against a letter outside ASCII**, as in `#42é`
  or `café#42`. The index has never read either as a mention, so the link led to an item that
  listed no backlink from the text it came from.

- **A sign-in no longer fails now and then because its link or session was given an identifier
  another already holds.** API tokens and calendar feeds already tried another; sign-in links and
  browser sessions now do too.

- **`cors_origins = ["*"]` no longer lets a page anywhere act as somebody signed in - a page that
  relied on that stops.** A list holding `*` was answered with credentials allowed, and a session
  cookie's write was accepted from any page that named itself, so a page on any site could read and
  change things as anybody signed in who visited it. With `*`, a page may still call this instance
  with an API token; name an origin to let a page there use your people's sessions. `doctor`
  reports `*` as what it admits rather than as needing attention. An origin named beside `*` is
  answered without credentials too, so list it without `*` if a signed-in page there must read
  replies: a session cookie's write from it is refused, and `serve` and `doctor` name it.

- **Two connections whose names differ only by `-` and `_` are refused - check `config.toml`
  before upgrading.** `my-work` and `my_work` both read their token from
  `SUBROUTINE_TOKEN_MY_WORK`, so a token exported for one was sent to the other's instance too.
  `connections add` refuses the second, and a `config.toml` already holding both stops every
  command, naming both, until one is renamed.

- **When an account last signed in is its own and its administrators'.** *This is a breaking
  change*: `last_login_at` is no longer on an account read by anybody else - in `GET /v1/users`,
  `GET /v1/users/{username}`, a workspace's or a project's members, `subroutine user list --json`
  and an export's `users.jsonl` - since it told a colleague how often somebody uses the browser.
  Your own is on `GET /v1/me`, and somebody who administers accounts reads every account's on
  `GET /v1/admin/sign-ins`.

- **Two unshares made at once can no longer leave a private project with nobody who can see it.**
  Each counted the other's person as staying, so both went through. The second waits for the
  first now and is refused, as it would have been a moment later - and so is an unshare made while
  somebody is taken out of the workspace.

- **A private project in the trash is counted, named and rescued like a live one.** Making its
  parent private, taking the only person who can see it out of the workspace, or unsharing them,
  left it with nobody who could see, restore or find it. Each is refused now, saying how it comes
  out of the trash first. `subroutine instance projects`, `GET /v1/instance/unreachable-projects`
  (with its `deleted_at`) and what `user deactivate` and `user transfer` name include it, marked
  as in the trash, and letting somebody back in restores it. Where it shares its address with a
  live project, or with another in the trash, letting somebody in is refused, naming each by its
  id, which reaches it.

- **An account or a project that cannot be found is said to be out of reach, not missing.** A
  refusal said "There is no project 'web' here." of a private project the reader is not a member
  of, and "There is no account called 'keanu' here." of an account outside their workspaces - a
  cause it had not established. It says "There is no project 'web' that you can reach." now,
  naming where it looked when that was more than one workspace, and the same of an account.

- **`init` says so when it names the first account after a service.** Run without `--username` by
  an account nobody signs in as - one with no login shell, `root`, or one numbered below the
  system's people - it named the instance's administrator after that account and said nothing. It
  now says so after *Ready.*, with the two commands that let you administer it as yourself:
  `subroutine user create <you> --superuser`, then `subroutine user add <you> --role admin`. **If
  you set up a served instance by following the hosting guide, its administrator is named
  `subroutine`, after the service**, since the guide ran `init` as the service without
  `--username`; the same two commands let you administer it as yourself.

- **`plan` with no day asks which day.** It refused, quoting a day nobody had given as *not
  given* after a control character, and asked nothing.

- **`update` with nothing to change names every field it takes.** It named eight of fifteen,
  leaving out `--remind`, `--project`, `--assignee`, `--tags`, `--due`, `--timezone` and
  `--repeat-from`.

- **`workspace rename` asks about the short name it will store.** It quoted the new name in lower
  case as typed, so `" Matrix "` was asked about with its spaces, though `matrix` is what is
  stored.

- **A calendar feed's secret stays out of the logs however its address is written.** Only the
  feed's own address had its secret redacted, so one asked for without `.ics`, with a slash after
  it, in capitals or with more after it was written to the access log whole, and so was one whose
  `/v1/calendars/` was written in capitals, with a doubled slash, with a `./` or a `..` in it, or
  in full with its scheme and host, and so was one with any of it percent-encoded, which the
  instance served all the same. Everything after `/v1/calendars/<prefix>/` is redacted now, unless
  it is another address this instance answers, as `reset` is. And when serving a feed failed
  unexpectedly, the application log recorded its whole address on every poll for as long as the
  failure lasted; it is redacted there too.

- **OSC is not sent to the IPv6 addresses where a cloud server answers questions about itself.**
  Only `169.254.0.0/16` was refused, so OpenStack's `fe80::a9fe:a9fe`, AWS's `fd00:ec2::254` and
  Google's `fd20:ce::254` were accepted as destinations. Each is refused now, as `169.254.0.0/16`
  is: a destination there is refused, saying which, and one already set sends nothing.

- **The agent tools' claim and release replies name your workspace's own statuses.** Claiming
  unstarted work, or giving back work in progress, ended with the call to make next, naming the
  seeded `in_progress` or `open`; in a workspace that had renamed them, an agent that made the
  call was refused. Each names the workspace's own status of that kind now, and no call where it
  has none.

- **Two requests making one new tag at once both get it.** The second had read that the tag
  was not there and failed on the database's own check - a 500, or at the terminal *could not be
  read*; it takes the tag the first made now.

- **A name two requests take at once is refused to the second as `duplicate_key`.** Two projects
  made with one key, two accounts with one username and the like left the second a 500 over
  HTTP, *could not be read* at the terminal, and the database's own error, with what was sent, in
  an agent's tool. It is answered 409 now, as it would have been a moment later.

- **`serve` refuses a log level it cannot use before saying it is serving.**
  `--log-level verbose`, or a `log_level` setting of the same, printed where it was serving and
  then the crash report; it is refused first now, naming the levels, and the setting where that
  is where the level came from.

- **`setup claude` refuses a settings file it cannot add its hook to, and writes it whole.** A
  `.claude/settings.json` holding a list, written in Latin-1, or with `hooks` in another shape
  than Claude Code reads ended in the crash report; each is refused by name and the file is left
  as it was. It wrote the file in place, so an interrupted write could leave your settings half
  there; it writes a new file and renames it over the old one now, keeping its permissions, its
  group and on Linux its access lists, and a `.claude` folder it cannot write in is refused in a
  sentence.

- **A request body sent in pieces past `max_body_bytes` is refused as too large.** With no
  `Content-Length` it was answered 400 `malformed_request`, which said nothing about why; it is
  413 `payload_too_large` now, as a body that declared its length already was.

- **An empty `SUBROUTINE_DEFAULT_CONNECTION` is read as unset.** Set and empty, it overrode
  `default_connection` in `config.toml`, so `add` wrote to the local connection - another
  instance than the one the file names - and `connections` and `doctor` put it first.

- **An upgrade a migration refuses is said, not reported as a crash.** `db upgrade`,
  `db migrate`, `init` and the upgrade `db restore` offers print why, what settles it and the
  revision the database stopped at, where they ended in the crash report - for an Inbox, below,
  and on 0.10.0 already for documents whose `supersedes` chain had no link type to move into.

- **A `credentials.toml` that is not UTF-8 is refused in a sentence.** One byte in another
  encoding - a Latin-1 `# café` - crashed every command that read it, and `subroutine mcp`
  exited before it answered, so a client saw a dead server. It now says which byte, as
  `config.toml` already did.

- **A `context.toml` or an agent file that is not UTF-8 no longer crashes a command.** One
  Latin-1 byte in the stored context ended every personal command in the crash report; it is read
  as absent, as a context file that cannot be read always was. And `setup claude` ended there on
  a project's agent file written in Latin-1, after writing its hook; it finishes.

- **A command no longer waits for ever where nothing can answer it.** Run without what it needs -
  `done` with no number, `add` with no text, a rename without `--yes` - where its input is not a
  terminal and holds no answer yet, it stops at once with its usage and says to give it on the
  command line, or to pass `--yes`; and so it does where its input ends, or stops arriving for a few
  seconds without ending, before an answer comes, where it ended in a bare *Aborted.* An agent's
  shell hands a command a socket, and a harness a pipe it holds open, and there `done`, `add`,
  `comment` and `defer` waited for ever, as did a `-` for piped text such as `--body -`, which reads
  a pipe or a file to its end and a socket only when something is already in it. `echo 42 |
  subroutine done` still answers, and a question reads one line and no more: in a script fed to a
  shell it takes the script's next line, refuses it where it is no answer, and the script goes on
  after it. `connections add` reads a token from a pipe or a file however slow its writer, as `-`
  reads text, so `pass show` may ask for its passphrase first, and from a socket only where one is
  already waiting, and refuses what is not shaped as a token before sending it anywhere; `db
  restore` of a backup on an older schema refuses before it starts where it could not ask about
  upgrading it; and `doc edit` with nothing named, and a protected instance's restore or removal,
  refuse rather than crash when standard input is closed.

- **An export taken by anybody but an administrator of accounts can be rebuilt.** Its
  `users.jsonl` holds the accounts within your reach, while its tasks, comments and events still
  named others, so once somebody it named had left there was nothing to point at. Each of those is
  now in `users_beyond_reach.jsonl`, by id and username and, for an agent, whom it answers to. An
  export also holds the links to a task beneath a project in the trash, which it left out while
  holding the task.

- **A number thousands of digits long is answered as any number too large already was.** Written
  after `#` in a description, a comment or a document, looked up or filtered on as an item, or
  counted in a date such as `today+<digits>d`, more than 4,300 digits answered 500 on a dozen
  routes, and ended `show` and `comment` in the terminal's crash report. A mention of one is kept
  as prose, no item answers to one, and a date counting one is refused as landing off the
  calendar. A repeat ending at an `UNTIL` of ten digits or more, which answered 500 wherever a
  rule is taken, is refused as a time no clock reads.

- **A cursor continues in the order it was made with.** A grouped listing's next cursor for done or
  cancelled work, followed with the group's key as the answer says, was refused, and a cursor
  followed in the reverse order answered rows already seen and said there were no more. A cursor
  followed without an order now continues in its own, and one followed with a different order is
  refused, naming the order it was made for.

- **A grouped documents listing says which groups the open listing left out.** Asked for with
  `open=true`, it answered its superseded and archived groups as reached and empty, which reads as
  there being none. They are marked `reached: false`, as a task listing marks the finished groups it
  did not ask for.
- **The journal reads each date in the zone it was written in.** One changed in the same edit as the
  item's zone, or before the zone moved again, was read in the zone the item has now, so a whole day
  could show as another day and a time as another hour.
- **`/v1/me` says when a session is read-only.** A read-only superuser could list every workspace,
  credential and backup while `/v1/me` said it held no permission over the installation, and nothing
  said the session only read, so an agent learned it from its refusals. The credential in `/v1/me`
  now carries `read_only`, the installation's permissions are listed as what the session reads with,
  and `whoami` and the agent tools say the session only reads. A credential that writes only in some
  projects is offered its write permissions only in the workspaces those projects are in.
- **`instance workspaces` says what you may do in a workspace you are not in**: list its members,
  join it or delete it, which the installation lets whoever administers it do there and nothing said
  until one was tried. On a read-only connection it says you may list its members.
- **Whether a rule binds the whole workspace is the instance's to say.** A credential narrowed
  to a project inside a private one was told a rule filed there bound the whole workspace, and the
  agent tools listed it among the conventions wherever the agent stood, because that was worked
  out from the reader's own list of projects, which leaves the private one above out. A document
  now carries `binds_everyone`, worked out by the instance from the whole tree, and `show` and
  the agent tools read it.
- **A credential that may not read comments learns nothing from them.** It was refused a
  task's comments, and still found the task through a document's backlinks, its proposed links
  and `touched_by`, each of which read a comment. They leave comments out for it now.
- **`agent create` refuses the `colleague` profile.** It means a second person in one
  workspace, and `token create` pins it there; `agent create` did not, so the agent it made could
  reach everything its owner could. For an agent, `worker`, `collaborator` or `observer` says what
  it is for, and `--pin` keeps it to one workspace. `token create --profile colleague` is
  unchanged.
- **A credential that may file tasks and not read them can file one from the terminal over
  HTTP.** Every command there opens by reading the instance's vocabulary, which counted each tag's
  uses over the tasks the credential could read, and refused one that could read none - so the
  write-only credential meant for capture could file nothing. It reads no counts now, as it sees
  no tag in use.
- **An agent stopped in a workspace is told so, and why.** An agent whose person had been taken
  out of a workspace was told it was a member of no workspace, or could not reach one, and so told
  its person the wrong thing to fix. It is told which workspace it is stopped in and whose absence
  stops it, in the terminal too, and `/v1/me` lists them in a new `stopped_in`. `whoami`,
  `workspace list` and the agent tools' `subroutine_whoami` say so too, below any workspace it
  still reaches. Handing an agent to somebody else also names the agents answering to it that
  stop with it.
- **The plugins' skill teaches what a stopped agent is told**: to pass the hint on to the
  person it answers to, rather than ask for another token. It also says that only somebody who
  may make accounts can hand an agent over, where it said any person could.
- **A refusal's hint offers only what you may do.** Handing work to somebody who could not see
  it offered the command to share the project with them, and removing a project's last viewer
  offered to make it public, to a credential that would then be refused either; a ring of links
  that ran through something you cannot see, or may only read, offered to withdraw a link, which is
  not yours to withdraw. Each now offers what you may do, or says who may.
- **An administrator of the installation can restore a workspace they are not in.** They could
  delete any workspace, member or not, and only its owners could bring it back, so one whose
  owners had left stayed in the trash. Whoever may delete a workspace may now restore it, by its
  short name or its id.
- **An owner refused a change to another owner is told why.** Through the agent tools, such a
  change was refused as though only an owner could make it - said to an owner, who was sent to
  ask one. It is refused now with the agent tools' own reason, as on a read-only connection or
  with a credential that does not reach that far.
- **A project's members listing names somebody you cannot read, and says nothing more.** It
  gave every holder's whole account - whether they administer the installation, whether they are
  active, when they last signed in - for somebody who had left every workspace you share too.
  Such a holder is listed by id and username now, and an agent with who it answers to, so an
  account's `is_service_account`, `is_superuser`, `is_active` and `created_at` may be null. A
  client from an earlier release cannot read such a row.
- **A sign-in link for an account you cannot read says nothing about it.** Asked for an agent
  outside your reach, the refusal said it was an agent. Whether you may act on other accounts is
  asked first there now; an administrator of accounts, who reads every account, still hears that
  an agent cannot sign in.
- **Issuing a credential for somebody else asks whether you may before it says anything about
  them.** Refused, it could say whether their account was deactivated, whether it was a person's
  or an agent's, and whether anybody still answered for it, to somebody who could not read the
  account. Without the permission to issue for other accounts you are now refused as you would be
  for anybody. A name nobody has is still answered as one.
- **Completing a repeating task in the browser offers no Undo.** Undoing it reopened the finished
  occurrence beside the next one completing it had made, leaving two open occurrences of one
  series. A one-off task still offers Undo, and a mis-click on a repeat is put right by hand.
- **The agent tools read a day in the account's zone whichever way a call names its workspace.**
  Named by its id, as every tool's schema offers, a workspace matched nothing, and a day given to
  `plan`, `defer` or `until` was read in the server's zone, so *today* could be stored as
  yesterday. One named that matches no workspace now reads in the account's own zone too.
- **A backup goes into a folder whatever its name.** One whose name held a `#`, a `?` or a `%`
  followed by two characters was reported unreadable, the copy just written was deleted, and an
  empty file was left beside the folder; restoring from such a folder was refused, and an
  installation backing up there could not upgrade. `db restore` also no longer crashes where the
  database is named by a relative SQLite path.
- **Work goes only to somebody who can act on it.** A task could be assigned, a document given a
  maintainer and a project handed to a member who had left, or to an agent that had stopped
  working there, and nobody could then act on it. Each is refused now, saying why. Work already
  theirs stays theirs, and an edit that sends them back unchanged, as the browser does, still
  saves, whether they were deactivated or taken out of the workspace; the browser's form keeps
  an assignee it cannot offer, where saving it for anything else unassigned them.
- **The last occurrence of a repeat filed where you cannot see it can be finished.** An assignee
  who could not see the project a repeat was filed in was told there was no such project when they
  finished or skipped its last occurrence, or stopped it. Finishing it now ends the repeat; stopping
  it, or changing how it repeats, is refused in words that name nothing you cannot see, and
  somebody who can see where it is set changes it.
- **Only a credential that never expires mints a sign-in link.** A browser session stays signed
  in for as long as it keeps being used, so a link minted with a credential that expires bought a
  session that outlived it: still signed in, and able to mint credentials of its own, after the
  credential had stopped working. One with any expiry is now refused, and told to use one that
  does not expire, ask an administrator for a link, or run `subroutine login link` at the
  instance itself.
- **A workspace's member listing says which agents are stopped there, and why.** An agent stops
  working in a workspace once the person it answers to is not a member there, and the listing
  showed it as any other member, so one whose person was taken out before this release stopped
  with nothing saying so. `user list --workspace` and the People page now say *stopped: hugo is
  not a member here*, and each member the API lists carries `stopped`.
- **Acting on a connection that refused says why, with its remedy.** On a machine with a
  second connection, changing something in a list that needed `subroutine db upgrade` said it
  could not be reached and to try again when it was back, or that there was no connection of
  that name. `add`, `done`, `show`, `use` and `doc edit` now say what that connection refused
  with, as a read across connections does, followed by its remedy; a read across connections
  gives the remedy too where the refusal is about the schema.
- **A database that needs upgrading is told the command that upgrades it, from the plugin and
  under a profile.** The plugin's tools said to run `subroutine db upgrade`, which on a machine
  whose terminal still had the older program found nothing to do. They now say which version
  they are, ask the terminal's program for its own, and say which to upgrade first - or, with
  only `uv` installed, the `uvx` command. Under `--profile`, the remedy names the profile, where
  it upgraded the default instance or found nothing to do.
- **On a machine with only `uv` installed, the plugin's tools say a command that creates an
  instance.** They looked for a `subroutine` command and found their own copy, which `uvx` puts
  first on the path, so they said to run `subroutine init`, which a terminal there does not have.
  They now leave their own copy out and give the `uvx` command, pinned to this release series -
  its pin admitted the next one, which could create an instance newer than the plugin reads.
- **Under `--profile`, every command a message tells you to run to back up, restore, upgrade or
  archive the database, to run `init` or to read `config show` names that profile.** A refused
  upgrade said to run `subroutine db restore <backup> --recover`, which, typed as it was written,
  put that profile's backup over the default instance; and about twenty-five more messages sent
  the reader to the default instance the same way. Each now names the profile in force, and the
  restore command quotes its path. So do `db backup`'s pointer to `doctor`, the note after `init`
  on administering the instance as yourself, and `agent create`'s line on revoking the credential
  it made.
- **On a machine with more than one connection, the commands `agent create` and `calendar` tell you
  to run name the one they are for.** After `subroutine -c work agent create`, the command said to
  stop the new credential asked this machine's own list, found nothing by that prefix, and left the
  credential working; so did the one that hands the agent to you. The command that resets a
  calendar feed names its connection as before, and the profile as well.
- **A refused `agent create --here` leaves `.gitignore` as it found it.** The line that keeps the
  credential out of the repository goes in before the credential is made, so an agent refused for a
  workspace mistyped, say, left it there and told you to commit it. It is taken out again, and is
  said once the agent is made.
- **A change to a repeat from now on is checked against every occurrence it reaches.** An edit
  to one occurrence, filed apart from its series, could rewrite the series with a credential that
  could only read where the series is. And a repeating sub-task's occurrence, taken out from under
  its parent and moved from now on, moved the series into a different project from that parent,
  after which the series could not be moved back on its own. Both are refused now.
- **`init` and the `db` commands with no driver for their PostgreSQL database say which to
  install**, as every other command does. `init` answered with a crash report, and `db
  upgrade`, `db current`, `db backup`, `db archive` and `db restore` said to check a database
  URL that was right.
- **`subroutine serve` says when its database is behind.** Started over a database that had
  not been upgraded, it printed what a working service prints, and only `/readyz` said
  otherwise. It now names both revisions and the remedy as it starts, and the log names them
  again after any request that fails, so the last lines of a service's journal say why.
- **A read that fails while the database is behind says so.** An instance whose database has not
  been upgraded serves reads and refuses writes, and a read that needed something a migration had
  yet to add answered a bare internal error. Over a database from before 0.10.0 that was most of
  them, `/v1/me` and every calendar feed included. Each now answers 409 `schema_mismatch`, naming
  both revisions and `subroutine db upgrade`, as a refused write does.
- **The account listing answers the accounts within reach.** `subroutine user list`,
  `GET /v1/users` and the People page answered every account on the installation to anybody
  signed in, with who administers it, who is active and who answers to whom. They now answer
  whoever shares a workspace with the asker and the asker's own chain - itself, whoever it
  answers to and whatever answers to it - and every account only to somebody who administers
  accounts. A credential pinned to a workspace or narrowed to some projects reads the accounts of
  the workspaces it reaches, and one that may not read a workspace - narrowed to tasks alone, say -
  reads only its own chain. *Reading one account outside that now answers as a name nobody has.*
  Naming somebody to act still works for any account - adding them to a workspace, sharing a
  project with them - and where everybody shares a workspace nothing changes. A refusal naming
  somebody who is not a member lists the workspace's members by the same rule: only to a credential
  that may read them all, and otherwise not at all.
- **Whoever an agent answers to sees the private projects shared with it.** Somebody whose agent
  made a private project could not see it or share themselves into it, though they stand in as
  its owner. Sight now follows the chain of accountability upward, through other agents too, so
  sharing a private project with somebody's agent shares it with them, and their listings and
  agenda hold the work in it. It never runs the other way: an agent sees nothing through the
  account it answers to.
- **Putting a task in the trash gives its claim back**, as finishing it does, so a task in the
  trash is held by nobody and one restored comes back unclaimed. *Releasing a task that is in the
  trash is now refused, naming the trash*: there is no claim there to release. Editing or deleting
  a comment on something in the trash, and removing a link from it, work as before.
- **`project_member.role_id` is dropped.** It was kept for a role in one project that would
  replace a member's role in the workspace, which is not built: nothing ever wrote it, and nothing
  read it. This release's migration removes it, and who a private project is shared with is
  unchanged.
- **`subroutine doctor` says what a retention floor has left in the change feed.** Where
  `events_retention_days` is set, a `retention` line states the floor and how many events past
  it are still there, with the day of the oldest, and names `subroutine db archive`, which
  moves them. It is stated and never counted as a fault: a served instance moves them once a
  day while it is in use, so some are there between runs. An instance nobody serves, with no
  timer, kept every one and nothing said so.
- **A document marked for the whole workspace is said to bind it only where it does.** `show`,
  the agent tools and the browser said *binds the whole workspace* of any marked document - a
  draft, a note, a rule in the trash, one inside a private project - which bind nobody outside.
  `show`, the agent tools and the browser now say that only of a rule that does, and *marked to
  bind the whole workspace* of the rest. `subroutine://conventions` no longer lists a rule marked
  inside a private project as one for the whole workspace.
- **`subroutine init --password-stdin` is gone, and no account has a password.** *This is a
  breaking change for a script that passes the flag*: it is refused before anything is set up.
  The flag stored a hash that nothing ever checked - a browser signs in with a sign-in link, and
  everything else presents a token - so the hashes go too, dropped by this release's migration,
  and `argon2-cffi` is no longer installed with Subroutine.
- **A repeat is created in the default status, and one given any other is refused naming
  `status`.** `POST /v1/tasks` with a repeat and a status such as `in_progress` kept the status
  where nothing shows it and handed back an occurrence that was open. Create it without one,
  then set the status of the occurrence you are handed back. A finished status was already
  refused.
- **`subroutine explain handing-back` names `subroutine verify`**, where it says how to finish.
  It is hidden from `--help` until a second connection is configured, as `claim` and `release`
  are, and it was the last such command no topic mentioned.
- **Section 7 of `docs/design.md` describes the permission model as built.** The published design
  is frozen, and its section on permissions, roles, credentials and sessions described the model
  this release replaces. That one section is rewritten, once, and frozen again; every other section
  stays as it was. It says who may act and why, where `docs/permissions.md` lists what each act
  asks.
- **`docs/permissions.md` says what each act asks, and who holds it.** Every act an instance can
  be asked - through the terminal, the HTTP API or the agent tools - with the permission it asks
  and where, any rule of its own and whether the agent tools can take it, then the permissions each
  role a workspace is given carries. It is generated from the acts the permission tests drive, so
  it cannot drift from what the instance does.
- **A saved view says what you may do with it.** Each one carries `may` - `change`, `share`,
  `unshare` or `forget`, those its reader may - asked of the check each act makes, and the browser
  offers exactly those. It worked them out for itself, so a viewer demoted after saving a view was
  offered a *Forget* the instance refused.
- **A link to something you cannot see is shown, as unseen.** An item's links, `show`, the agent
  tools, the browser and the feed list a link whose other end is out of your sight with
  `{"visible": false}` in its place, so an item said to be blocked shows what blocks it, and say
  nothing of what is at that end. Counts of blockers and of what a milestone includes are of what
  you can see. Withdrawing such a link is refused, saying its other end is out of your sight, where
  it answered that there was no such link. A client older than this release cannot read an item
  holding one until it is upgraded.
- **A refusal no longer names a document or a task you cannot see.** Superseding a decision that
  a private document already supersedes, restoring a document whose place a private one took, and
  closing a ring of links through private work each named the hidden item's number, and sometimes
  its title, to somebody who could not see it. It is *something you cannot see* now, a ring keeps
  its length, and the hint offers only what you can do.
- **One rule decides whether a document binds the whole workspace, and every credential reads one
  that does.** A rule binds everybody while it is marked `workspace`, of a governing type, in
  force, out of the trash and not beneath a private project, and any change to whether it does, or
  to the title or body of one that does, takes what marking takes. A marked draft, a superseded
  rule, one in the trash or one in a private project no longer stops anybody moving, hiding or
  deleting the project that holds it, and the refusal no longer names a rule the reader could not
  see. Marking a draft asks nothing and putting it in force does, and a rule moves freely between
  two public projects. A credential narrowed to some projects now reads every rule that binds the
  whole workspace, wherever it is filed, and `subroutine://conventions` lists it; a write to one is
  refused as beyond the credential's projects.
- **Making a private project for somebody else keeps you in it.** You make it, then hand it over,
  so both of you can see it and its history says so; it shared the new owner in and not its maker,
  who could no longer see what they had just made. Whoever makes a project or writes a document
  owns it unless they name somebody, decided in one place rather than by each way in. A
  document's owner is called its maintainer in its history, and the field is still `owner_id`.
- **Work is handed only to somebody who can see it.** A task is assigned, a document given a
  maintainer and a project handed over only to a member of the workspace who can see where it is,
  however they are named - the terminal, the agent tools or a direct call - and the refusal says
  who to ask to share it. A task in a private project could be assigned to a member it hid from,
  and a direct call could assign one to somebody outside the workspace.
- **Who can see a project is its steward's to change, in both directions.** Making a private
  project public, sharing it, removing somebody else from it and moving it out from under a
  private project now take its owner, whoever its owner answers to, or somebody who administers
  the workspace and can see it - as making it private and handing it over already did. A member
  shared into somebody else's private project could publish it, share it onward and remove
  anybody but its owner, an administrator included. Removing yourself is still yours. When the
  owner can no longer act - marked as having left, removed from the workspace, or an agent whose
  person has left - or cannot see the project, because a private project above it hides it from
  them, anybody who can see the project stands in where it, or a project above it, is private, so
  it is never stranded, and the departed owner's own share can be removed. A public project whose
  owner can no longer act is its administrators' to hide or hand over.
- **A workspace's owner and administrator roles are refused to an account that cannot act.**
  Somebody who had left, or an agent that had stopped, could be given either role, and the
  workspace gained an administrator who could do nothing. Reactivate them first. Only what a
  change adds is refused, so an owner who has left can still be moved down to administrator. An
  active agent can still be added before the person it answers to, and is listed as stopped until
  they join.
- **Moving a task or a document into a private project, out of one or between two is for the
  steward of the project it leaves.** A contributor shared into a private project moved a task
  assigned to somebody else into it, and the person it was assigned to, the project's owner and
  the workspace's administrators lost sight of it. A move within one private project's tree,
  which changes nobody's sight, is no longer refused. Moving your own capture from the Inbox into
  your own private project now asks whoever stewards the Inbox; file it there with `+key`.
- **What is owned is managed by its owner, whoever its owner answers to, or an administrator, and
  a refusal names who may.** A workspace's administrator may stop sharing a view as well as forget
  it, a view's owner moved down to contributor may stop sharing it, and whoever an agent answers to
  sees its private views, forgets them and deletes its comments. Only whoever saved a view or
  wrote a comment changes what it says. Giving a calendar feed a new address is its owner's alone.
- **A credential narrowed to some projects no longer renames a shared view through the terminal**,
  as it was already refused over HTTP.
- **Every "last one" is counted the same way: people who can act, never agents.** The last
  person who administers a workspace, its last owner who can act, and the last person who can
  see a private project are refused leaving, stepping down or being unshared, each saying what
  to do first - including the last person who can see a project inside a private one. Making a
  project private, or moving one under a private project, is refused the same way where it would
  leave that project, or a private one inside it, with nobody able to see it, and says whom to
  make its owner, or whom to share in, first. A workspace's founding owner could be removed while
  only an agent administered it, the only
  owner could step down, and `unshare` counted the rows of people who had left. Deactivating
  somebody stays allowed, and `user deactivate` and `instance workspaces` now name a workspace
  left with no owner who can act, as well as one left with nobody to administer it.
  `instance projects` lists a private project only an agent can see. `user transfer` names,
  before and after, a private project somebody could see only through the agent and that nobody
  could see once it moves, as `user deactivate` does, and `GET /v1/instance/unreachable-projects`
  asks it with `transferring` and `to`.
- **Removing somebody from a workspace keeps their private views**, as deactivating them does:
  out of reach while they are not a member, and theirs again if they are added back.
- **`token:admin` is deleted, and the two permissions over the installation say what they
  cover.** It was seeded into the owner and administrator roles and checked nowhere: the upgrade
  takes it out of every role, and naming it in a scope or a role is refused. `whoami` and a
  refusal naming either now say that `instance:user_create` covers accounts - making them,
  marking them as having left, and issuing and revoking their credentials - and `instance:admin`
  this installation - its settings, its backups and every workspace on it.
- **An agent acts on accounts only within its own agents, and a person's acts are refused to it
  in one sentence.** Whatever it holds - administering the installation included - an agent no
  longer creates a person, makes a superuser, hands an agent over, chooses who answers for one,
  makes an owner where no owner can act, names a person as a document's maintainer, or issues
  for, revokes the credentials of, signs out or marks as having left any account but itself and
  the agents that answer to it. An administering agent could issue a working credential for
  another person's agent, sign a person out everywhere, and make itself owner of a workspace
  whose owners had left. Choosing who answers for a new agent is refused with 403, where it was
  422.
- **Whoever an agent answers to may stop it.** A person lists their agents' credentials and
  calendar feeds and revokes them, signs the agent out, and marks it as having left with
  `user deactivate`, where only an administrator of the installation could act on an agent at
  all. Starting one stays with an administrator - issuing it a credential, or bringing it back -
  so a person who stops their own agent asks one to start it again.
- **Calendar feeds follow credentials.** `calendar list` and `GET /v1/calendars` list the feeds
  of the agents that answer to you, and an administrator of the installation sees everybody's,
  each with whose it is. Any of them can be revoked, and only your own given a new address.
  Nobody could list or stop another account's feed before.
- **Somebody at the terminal is held to their own account, as over HTTP.** Where `local_user`
  names somebody who does not administer the installation, the terminal no longer issues a
  credential or a sign-in link for another account, or signs one out: a viewer there could mint
  a superuser's credential and act as them. An agent behind `subroutine mcp` on a local
  connection is held the same way. Every recovery step in docs/hosting.md works as before, run
  as a superuser.
- **`whoami` and `doctor` say when a project's Claude Code settings give a credential its
  tools do not use**: one named after a connection that is no longer configured - as every
  project given an agent with `agent create --here` meets after promoting your own database
  to a service - or one for a connection other than the one the `subroutine` plugin's tools
  there reach. That project's shell and tools acted as you, with nothing saying so.
- **`agent create --here` gives a project's tools the instance its credential is for.** Where
  that connection is not this machine's default, it also writes `SUBROUTINE_DEFAULT_CONNECTION`
  into the project's `.claude/settings.local.json`, so the `subroutine` plugin's tools act as
  the agent on that instance, where until now they reached this machine's default, as you. On
  the default it writes the credential alone, as before, and takes out a name an earlier run
  left. A `SUBROUTINE_DEFAULT_CONNECTION` naming no connection is refused by that name, rather
  than as a fault in `config.toml`.
- **A credential is described in one set of words everywhere**: what it may do, then where,
  then until when - *task:read, task:write; in metacortex only; projects web; writing only in
  web; until 2026-10-14*, or *everything its owner can do* where nothing narrows it - in
  `whoami`, `token list`, `token create`, `agent create`, the agent tools and the browser's
  settings page. `token create` named only the projects, `whoami` never said when a credential
  stops, `token list` left out a pin to a workspace it could not name, and the settings page
  left out every pin.
- **The agent tools are never handed a secret, and never administer a workspace or the
  installation, whatever the credential allows.** Through `/mcp` or `subroutine mcp`, the instance
  refuses minting a credential, a sign-in link or a calendar feed, giving a feed a new address,
  every permission over the installation, and `workspace:admin` and `workspace:delete`: a
  workspace's settings, deleting somebody else's comment or shared view, who owns a project that
  is not yours and whether it is private, and deleting the workspace. It refuses them through
  `subroutine_call_api` as through every other tool. A list of seven routes held this before: it
  let deleting a workspace through, and an agent on its person's own credential could make a
  superuser or deactivate a person. Moving a project and renaming a workspace, which the list
  refused, are allowed. Do the rest from a terminal or the browser.
- **`agent create --workspace` names where the agent joins, and no longer pins its credential
  there.** `--pin` pins it. On an instance with several workspaces every new agent was pinned,
  though nothing else pins a credential unasked; and without `--workspace` an agent joins the
  workspace its projects are in. Over the API, `POST /v1/tokens` takes `home` for where a new
  agent joins, and `workspace` is only ever the pin.
- **A credential acts on another only where it holds at least as much.** One pinned to a
  workspace, or narrowed to some projects or permissions, now mints, lists and revokes the
  calendar feeds and credentials that reach no further than it does, where it was refused all
  of them. And one that expires can no longer give a permanent calendar feed a new address:
  that handed it a permanent address, which went on working after the credential had stopped.
- **A credential that could never be used is refused when it is issued, with the reason.**
  A write set on one that only reads, one narrowed to some projects whose every permission
  acts on the whole workspace or the installation, and one pinned to a workspace whose every
  permission acts on the installation were each issued, listed as able to do what they could
  not, and refused at every use. A write without its read is still issued, for capturing.
- **A credential narrowed to some projects acts on nothing beyond them, whatever the act.** It
  could move a project its scope named out to the top level, make the project it was narrowed
  to public or private, move a project, a task or a document into a private project or out of
  one, and unshare, rename or delete a view somebody had shared with the whole workspace. Each is
  refused now, as making a top-level project, sharing a view and marking a rule for the whole
  workspace already were, and all of them in one sentence. Its own views, and its work inside
  its projects, are unchanged.
- **Each read permission covers its own kind of thing wherever it appears.** A credential
  without `comment:read` read what comments said in the change feed, an item's history, both
  journals and the event export, and search matched on it; one without `workspace:read` read
  the workspace's record, listing and export and its role changes and settings edits in the feed,
  while its members and settings were refused. Each is left out of an answer that carries other
  things, and refused where it is the whole answer.
- **A superuser acts by their role inside a workspace, like everybody else.** Roles were
  bypassed for them, so one who was a viewer somewhere could write there, and one taken out of
  a workspace passed every check in it. An instance administrator still sees who is in any live
  workspace, administers its membership - themselves included - and deletes it, member or not.
- **`show` prints an item without the comments its credential may not read, and says so**, in
  the terminal and the agent tools. A credential without `comment:read` - the hosting guide's
  own agent recipe among them - was refused the whole item. The recipe now carries
  `comment:read` and `comment:write`, so an agent can say what it did.
- **A credential narrowed to some projects reaches only the workspaces that hold them.** One
  narrowed to a project in one workspace read another workspace's record, members, settings and
  vocabulary, `/v1/me` offered it that workspace's verbs, and a capture with no workspace named
  was refused as ambiguous though it could write in one place only. It now files where it can.
- **A token listing no longer names a project, by its new key, in a workspace you have left.**
  Renamed there after you left, it showed under its new address in your own `token list` and
  `/v1/me`; it is shown as the id the token stored, as a project you cannot see is.
- **Changing or deleting a comment on work beneath something in the trash says where the work
  is**, and what to restore, as every other command does. It said there was no such task.
- **The database holds every Inbox public, at the top level and out of the trash**, as the
  program already did. Before 0.10.0 an Inbox could be made private or moved under another
  project; if one of yours was, `db upgrade` stops at that step, names the workspace and the
  revision the database is at, and prints the statements that settle it, since making it
  public shows its work to everybody in the workspace and that is yours to choose.
- **`/v1/me` no longer lists, under each workspace, the projects where you hold a role of the
  project's own.** Nothing in the program could give anybody such a role, and permission checks
  no longer read one, so a workspace's permissions in that answer are yours in each of its
  projects. A client from an earlier release reads the missing list as empty, as it always was.
- **An agent works in a workspace only while the person it answers to is a member there too.**
  Once that person was taken out of a workspace, their agents went on writing there, listing it,
  reading its work and serving its calendar feeds. They stop there now, and work again when the
  person is added back, with nothing re-issued. `user remove` names the agents it stops, and
  `user transfer` says where an agent stops when it goes to somebody outside one of its workspaces.
- **No credential is issued for an agent that nobody able to act answers for, and no agent is
  handed to, or made to answer to, an account that cannot act.** Each was accepted and then
  refused on every request: a token for an agent whose person had left failed the first time it
  was used, and an agent handed to a deactivated person stopped the moment it moved. Each is
  refused as it is asked, saying why.
- **A local connection finds an item, a comment, a link or a tag the way a served instance
  does.** Completing or changing a task beneath something in the trash said there was no such
  task, rather than where it is. Deleting a comment did not ask to read comments first, so a
  credential that may write them and not read them could delete one, and listing who can see a
  project did not ask to read projects. An id that is not one - of a status, a link type, a tag,
  a comment or a link - is refused naming the field, where it was reported as a fault.
- **A connection configured `read_only = true` is read-only to an agent's tools too.** On every
  release from 0.5.0 the terminal was refused writes on such a connection, while `subroutine mcp`
  wrote through every tool and `subroutine_call_api`, on this machine and to a served instance. The
  instance enforces it now: the program says so with every request, and the instance refuses that
  session anything but a read, whichever command or tool asked. An instance from 0.7.5 up to
  this release does not know the setting and refuses every request from such a connection, reads
  included, rather than risk a write; one older than 0.7.5 would take the write, so this program
  sends it none - upgrade it, or remove the setting.

## 0.10.0 — 2026-10-05

> **This release changes the database schema**, to `6c708db1582c`.
>
> Install it, then run `subroutine db upgrade`. That reports both versions, takes a
> verified backup, migrates and checks the result - in that order. Stop the service
> first if you are running one; expect it to be down for the length of the migration.

- **The `subroutine` plugin passes its token field as `SUBROUTINE_PLUGIN_TOKEN` alone.** It
  passed it as `SUBROUTINE_TOKEN` too, for programs older than 0.9.9, and its pin admits none of
  them from this release.
- **An agent's API tool cannot make a calendar feed or give one a new URL**, either of which
  answered with a feed's address - a bearer URL with its owner's whole sight - into the agent's
  context. And a route refused because it answers with a credential says so, where every refusal
  said the act could not be undone and the command line would ask first.
- **Half a character in a link type, a tag name, a role, an account name, a scope or a search is
  refused, naming the field**, where it was a 500 over HTTP, a codec error to an agent and a crash
  report in the terminal. Wherever else one reaches the database it is refused rather than
  reported as a fault.
- **A link whose other end you cannot see is not yours to remove.** A member could remove a
  link to an item moved into a private project they were not in, and its owner's item lost
  what blocked it. It is refused as a link that is not there, as their list of links already
  leaves it out.
- **An agent acting as the terminal's account cannot sign anybody else out everywhere.** Named
  in `local_user`, it could sign a superuser out, which the same agent presenting a credential
  is refused. A person at the terminal still can.
- **The conventions an agent reads give a filter that does list every document of a kind,**
  whatever its status: the one they gave listed open documents only, so a superseded design was
  left out. And the agents' project list says its summaries were left out, rather than cut,
  when none of them would fit.
- **Leaving an item while a change to it is on its way stays left.** Completing or saving an
  item and going elsewhere before it answered brought the item back. Back, Forward or a reload
  onto an item keeps the arrangement it was opened from, so *All items* returns to the board or
  the list rather than the agenda, and the list behind an item shows a save made on its page
  straight away rather than at the next check for changes.
- **Two backups taken in the same second both succeed, under names a second apart.** One of
  the pair failed.
- **A PostgreSQL address setting a server option backs up and restores.** One carrying a
  space in its query - `options=-c%20jit%3Doff`, how libpq sets a setting per connection - served
  every ordinary command, and every backup, upgrade and restore failed on it.
- **Crash reports are owner-only and carry no value a database statement was given**, which
  could include the hash a credential is looked up by. And a configuration file being rewritten
  is made owner-only before the new text goes in, not after.
- **`db copy` into SQLite no longer writes through files others can read.** The new database
  was owner-only, but its write-ahead log and shared memory were made before it was, at the
  default mode, and every copied row went through them.
- **Leaving an item while it loads leaves it behind.** Going home, to another workspace or
  project, or Back while an item was still loading drew it over the page you went to, and Back
  then wrote its address over the one you had stepped to. And choosing a project from an open
  item closes the item, where it stayed drawn with no list behind it.
- **The browser no longer draws the project you just left.** A list or an agenda refreshed by
  something that started before you moved - the background check for changes, or adding an item
  - could draw the old project's rows or agenda under the new one's address, and on a quiet
  workspace they stayed until the next change.
- **A workspace given to `-w` by its id takes the checkout's file naming it by name.** The two
  were compared as written, so the file was ignored and the work went to the Inbox.
- **The agent tools name a project by its key, not its id.** With a credential that may not list
  projects, the conventions said what they were narrowed to by the project's id, and a checkout
  whose file carries only ids said a write had gone *in* that id; both name the project now.
- **A repeat counted from when it is done keeps its start's time beside a whole-day
  deadline.** A weekly one starting Monday at 09:00 and due Friday, finished at 11:17, started
  next on Sunday at 20:17; it starts on Monday at 09:00 again.
- **Capture reads a repeat in brackets, and says when it leaves one on several days.** *Water
  the plants (every day)* kept the repeat in its title with nothing said, and *every day.)* was
  refused as a phrase it did not know; both repeat daily now. A repeat on several days is said
  to be left as written wherever it is in the line, where words after it kept it quiet.
- **A repeat is refused in words that fit what is wrong.** A phrase naming the 32nd of the month
  was told to send a rule that is refused for the 32nd; a repeat holding a C1 control character
  or a line separator was read as though it held a space and stored as sent; a frequency or a
  weekday written in other letters was told how a number is written; and a rule with a space
  after a `;` was answered in the words of the library that reads it - it is read now. Refusals
  also put *an* before a word that needs one, and no longer write *A A view's name*.
- **A repeat's new rule is asked about the occurrence already made.** A rule ending before that
  occurrence was accepted when any date between came after now, and the series ended there
  without a word; a series counted from when it is done was checked along a grid it does not
  follow; and a date sent with a new rule was checked on the date it replaced. Each is refused
  now, and a rule naming no date at all says so rather than that its dates have passed.
- **Clearing a repeat's deadline from now on asks whether the series is left a date.** An
  occurrence given a start of its own, then cleared of its deadline for every one from now on,
  left the series with neither, and every completion after it was refused. It is refused instead.
- **A repeat started again is given its next occurrence when it has none open.** One stopped
  after its last occurrence was finished, then given a new rule, said it repeated and nothing ever
  came round. A rule with no date left to give is refused instead.
- **Changing how often something repeats keeps what it is counted from.** A new rule sent
  without saying whether the series counts from its schedule or from when the last one was done
  - by the agent tools, which have no way to say it, or by `update --repeat` without
  `--repeat-from` - turned a series counted from completion into one counted from the schedule.
  Leaving it out now leaves it as it was.
- **What privacy cannot hide about a name is written down.** A project's key is one among the
  projects beside it and a saved view's name one per workspace, so making either with a name
  already taken is refused, naming it, even when what holds it is private and out of sight.
  Privacy keeps such a name off every list but cannot make it a secret, and the API's own
  descriptions, `subroutine explain views`, `explain connecting` and the connecting guide now
  say so.
- **Opening a sign-in link asks before it signs a browser in.** A browser signed in as nobody
  now gets the page a browser signed in as somebody else already got: it names the account the
  link is for, and only its button spends the link. So a link handed to somebody no longer puts
  them in that account unseen, and a chat app's preview or a mail scanner that fetches the
  address leaves it usable. A browser already signed in as that account is signed in again at
  once.
- **A lost database is not made again, empty, by the next command.** With the database file
  gone and its folder still there, every command made an empty, world-readable file and said to
  run `subroutine init`; it now says no instance has been set up here. A restore over a lost
  database restores without asking, where it made the file itself, refused to back it up and
  asked whether to go on.
- **The change feed refuses a period only for events you could have seen.** A reader who
  cannot see a private project was refused for a period in which only that project's events had
  moved to the archive, a refusal they could never satisfy, telling them something hidden had
  happened then.
- **Walking the change feed back reads every event it still holds, and then ends.** Once
  anything had been archived, every page after the first was refused, though what it would
  answer was all still there, and a client fetching several pages was refused where one reading
  the database directly was answered. Asking past the end is refused, naming the journal, newest
  first or not; an oldest-first walk past it answered nothing, as though nothing had happened.
- **Bringing a rule that binds the whole workspace into force takes what marking it takes**, as
  taking one out of force already did: setting it back to a status in force, making it a type
  that binds, restoring it from the trash, and restoring, making public or moving out from under
  a private project the project that holds it. Any contributor could put a retired rule back,
  rewritten, into every agent's conventions.
- **On the night the clocks go forward, a repeating item's dates stay in order.** Where the
  date it repeats on fell in the skipped hour, the hour was carried into every other date, so a
  start could land after its deadline and an event end before it started. A date whose time does
  not exist that night now keeps its distance from the date the item repeats on.
- **Only a project's owner, or a workspace administrator, decides who owns it and who can see
  it**: changing its owner, making it private, and moving it under a private project. A member
  shared into a private project could make themselves its owner and then remove the owner, and
  any member could move somebody else's project under a private one of their own, where its
  owner could no longer see it and no administrator's listing showed it.
- **A calendar feed stops answering when its owner leaves the workspace**, and when the person
  an agent answers to is deactivated. A feed's address went on serving everything its owner
  could see, private projects included, after they were taken out. Added back, they find it
  answering again, with what they can see then.
- **A `.subroutine` file is read only when it belongs to you or to root**, much as git refuses
  a repository another account owns, and through a link only when the link is yours or root's
  too. One anywhere above the working directory was read, so a `/tmp/.subroutine` chose the
  project for anything run under `/tmp`, among the projects its reader could see. One belonging
  to another account is passed over, and the terminal and the agent's tools say so, naming it;
  `subroutine use --here` will not write over one.
- **The plugins' skill names the seven routes `subroutine_call_api` will not reach**, where it
  said three, and why the four that answer with a credential are among them, and says what an
  instance that archives old events answers a `since` from before them. It says the
  `.subroutine` file is read only where the `subroutine` plugin or `subroutine mcp` runs, and not
  through `subroutine-remote`.
- **The conventions an agent reads no longer advise an argument the listing refuses.** They told
  it to call `subroutine_list` with a `type`, and now name `filter={"type.eq": "decision"}`,
  which finds drafts too.
- **In the browser, an item that is slow to open no longer replaces one opened after it**, and
  closing an item reached by its address goes back to its project's list rather than to the
  agenda.
- **Creating something too deep is told to file it somewhere shallower**, rather than to move
  what was never moved.
- **Saving a repeating item in the browser no longer fails over its repeat.** The repeat is
  sent with every save, so one stored before the stricter checks of 0.9.13 refused the whole save,
  title and all; and every save moved the series' version, so a client holding it was told
  somebody else had changed it. A repeat sent back unchanged is now no change.
- **A repeat that can never come round is refused at once, saying so.** *The 1st of every
  month, when it is the second Monday*, and *every seventh day on a Monday* from a Tuesday, were
  walked to the year 9999 before anything said they had no dates, and then refused for dates
  that had passed. A repeat written with a number too long to read is refused rather than
  answered with an error. A repeat holding a control character, or
  a number written in digits other than 0 to 9, is refused as other text is; and *the 5th
  Monday* no longer reads back as *the 5 Monday*.
- **A repeat at the end of a sentence is read.** *Water the plants every day.* set no repeat
  and said *every day.* was not a repeat it understood, suggesting *every day*; so did *every 14
  days!* and *every sunday?*. The mark that ends the sentence stays in the title.
- **`subroutine mcp` given two different workspaces, or two different connections, tells the
  agent's client why**, rather than stopping before it could answer, with the reason on standard
  error where a client does not show it.
- **An email address too long once lowercased is refused by name.** Some capital letters become
  two when lowered, so an address that fitted was stored over-long, or answered with a server
  error on PostgreSQL.
- **An agent named as the local user is refused what it is refused over the network.** The
  terminal's exemption is for a person holding the database; an agent named there issued a
  credential for a person, which an agent may not.
- **Only a person makes an owner of a workspace whose owners can no longer act.** An agent that
  administers the workspace could make itself its owner with nobody else involved.
- **Moving a repeating item's day from now on keeps its time, whoever moves it.** An all-day
  occurrence of a timed series, moved a day by somebody in another time zone, moved the whole
  series by their offset - a London 10:00 became 2am from Tokyo - and gave it their zone. The
  series now moves by the day and keeps its own time and zone.
- **A repeat cannot be added to finished work.** It made a series that never came round while
  the task still said it repeated. It is refused, naming the status: reopen the task first, or
  file the next one with the repeat.
- **A repeating item keeps its times across a change of the clocks.** Where its start and its
  deadline fell either side of one, every later start was an hour out for good, and an all-day
  start landed at 11pm the day before. And a series repeating from when it was done no longer
  gives an all-day deadline the time it was finished, which made it overdue that afternoon.
- **Clearing a repeating series' own date is refused, whichever occurrence the edit is for.**
  Cleared for that one occurrence it was accepted, and finishing the occurrence was then refused
  for want of a date it already had.
- **A repeat whose dates have all passed is refused when it is made or changed.** One running
  since January took an end date last week, or a count long since reached, and the next time it
  was finished the series simply ended; one made with every date behind it handed back an
  overdue item and nothing after. A repeat now has to name a date still to come.
- **Half a character in a status, a type, an assignee, a project or an `@name` is refused by
  name.** Text was refused that way already; a name that is looked up reached the database as it
  was, and the answer was a server error, or a crash at the command line when an argument held a
  byte that is not text.
- **A listing's cursor works only in the workspace it came from.** Passed to the same listing
  in another workspace, it carried on there from where it had stopped: a task listing answered
  with no rows and said there were no more, and nothing said anything was wrong. It is now
  refused, as a cursor from a different listing already was; ask for the first page again
  without it. A cursor issued before this upgrade is refused once in the same way.
- **Listing tasks on PostgreSQL no longer spends seconds preparing a query that takes
  milliseconds.** PostgreSQL compiled the checks every task listing makes for what is ready
  before running them, having misjudged how much work they were: a page of eight took about
  two seconds on a workspace of a few thousand tasks, and a page of ready work about eight -
  past the command line's five-second wait, so `subroutine list --ready` failed every time.
  Subroutine now turns that compiling off on its own connections, and the same pages take a
  tenth and a quarter of a second.
- **The agent's project listing answers in a workspace where no project is described.** Past the
  length one answer is kept to, it answered with an error, *max() iterable argument is empty*;
  and where even the tree without its summaries was too long, it said the summaries had been cut
  so the list fits. It now lists every project and says the list is longer than one answer is
  kept to.
- **An agent's credential that may not list projects writes from a checkout marked for somewhere
  else.** In a checkout whose `.subroutine` names another workspace or instance, every write such
  a credential made - `add` and `document create`, and `subroutine_add` and `subroutine_document`
  - was refused *there is no project here*, with advice to make one it could not make, and
  `subroutine://conventions` answered an error. The marker is now ignored, and said to be, as it
  always was for a credential that can list projects. A project an old marker or the agent's
  address names, which the credential cannot find, is also ignored with a note rather than
  refused.
- **A PostgreSQL restore that is stopped part way leaves nothing hidden.** Stopped before its
  backup loaded, it left the database empty and its data in a schema nothing named, and every
  command then advised `subroutine init`, which made an empty-looking instance beside it; later
  backups carried that schema, and restoring one failed. Now every command that reports on the
  database names the schema and says how to put it back or drop it, `init` and `db migrate`
  refuse to build beside it, `doctor` reports one wherever it is, backups leave it out and say
  so, and `db restore` refuses to start until it is dealt with, with an error code of its own,
  `restore_unfinished`. A restore that cannot put the old schema back says where the data is,
  and one that loaded and could not drop what it set aside says it finished, naming the schema.
- **A backup stopped on its way to the backup folder is never taken for a real one.** A copy
  interrupted part way - Ctrl-C, `systemctl stop`, the out-of-memory killer - left a short file
  under a backup's name: listed as a routine backup, counted by `--keep`, which could delete a
  good backup to keep it, and named by `doctor` as the newest. A copy is now marked unfinished
  beside it until it has been proved, a marked copy is never listed, pruned or restored, and
  `doctor`, `db backups` and the listing over HTTP name it, with the command that removes it.
- **Taking a backup into a folder the server may not search is refused by name**, as listing that
  folder already was, rather than failing as an unexpected error - a 500 over HTTP and a crash
  report in the terminal.
- **A backup is readable by its owner alone from its first byte.** The copy staged in the data
  directory, the backup itself and the note beside it were each made readable by every account
  on the machine and tightened only afterwards, so the whole database - password and token
  hashes included - could be read while a backup was taken, and for good if it was stopped part
  way. A restore's copy lay beside the database the same way. The staging folder is now its
  owner's alone, and a take clears away what a stopped one left there after a day.
- **The plugins' skill corrects what it said about missing tools and the desktop apps, and teaches
  two things it left out.** When the `subroutine` plugin's tools are missing, uv is the only thing
  to install and `claude mcp get plugin:subroutine:tools` says why the server did not start; it
  no longer asks for `uv tool install` or a configured path, neither of which helps. Neither
  plugin claims a desktop app works, since none has been tried. A session reached by address can
  name its project on the address, beside the workspace, and the skill gives the order a write's
  project is found in. A decision is a document in the project it governs, even one taken in
  passing. Refresh the plugin to read it: `claude plugin marketplace update subroutine`, then
  `claude plugin update subroutine@subroutine`.
- **Each version of a long description or body is kept once.** Every edit recorded the whole
  text before and after it, so a document revised twenty times held forty copies of itself in
  the history, where it now holds each of its twenty-one versions once. What the change feed,
  an item's history and an export report is unchanged: the whole text, every time.
- **Events can be kept in the change feed for a set number of days, and nothing is deleted.**
  Set `events_retention_days` and older events move to an archive, which the journal, each item's
  history, *revised N times*, the `touched_at` and `touched_by` filters and an export all still
  read. A served instance moves them once a day while it is in use, and `subroutine db archive`
  does it on demand. A client resuming the change feed from before them is answered
  `410 cursor_expired`, which names where to carry on, and the browser starts again from the
  newest by itself. A read of the feed for a period reaching back past them, or a walk back
  with `before` that has read every event the feed still holds, is answered with the new error
  code `410 period_archived`, which names the journal.
  Unset, which is the default, every event stays in the feed as before.
- **`user create` and `user add` say that what is filed in the workspace without naming a
  project goes to its Inbox, which everybody in it can see**, and the README and the hosting
  guide name the two ways to a list of one's own: a private project, or a workspace of one's own.
- **`subroutine explain handing-back` names `subroutine claim`**, beside the `release` it
  already named. Both are hidden from `--help` until a second connection is configured, and no
  topic mentioned claiming, so an agent with a shell had nothing in the program that did.
- **An agent issues credentials and sign-in links only for itself or for another agent.** One
  holding `instance:user_create` could issue a person a credential and then act as them, so
  every rule that keeps an act to a person was two calls away from it. Issuing either for a
  person is now refused to an agent by name, saying who may do it instead; a person issues
  for anybody their permissions allow, as before.
- **Listing the backups answers `backup_failed` when their folder cannot be made or read**, as
  taking one does. `GET /v1/admin/backups` answered `service_unavailable`, which says the
  instance cannot serve anything yet, for a folder it could not make, and an unexpected error
  for one it could not read, which `subroutine db backups` met too.
- **A task created already finished says when**: one created with a done or cancelled
  status, through `status` on `POST /v1/tasks`, was stored with no `completed_at`, so it
  stayed on the list of open work and went on blocking whatever it blocked. A repeat cannot be
  created finished, and is refused naming `status`: it was created open, and the status given
  was lost.
- **`subroutine://conventions` reaches the projects above yours and every rule that binds the
  whole workspace**: an agent in a project inside another is shown the rules filed above it as
  well as its own, and a document marked to bind the whole workspace is listed wherever the
  reader stands, saying so beside its project. The list closes with how many in force elsewhere
  were left out, including when nothing is listed for the reader, where it used to say nothing
  was in force at all.
- **A document can bind the whole workspace**: `--binds workspace` on `document create` and
  `document edit`, `binds` on `subroutine_document` and on `POST` and `PATCH /v1/documents`, and
  `binds.eq=workspace` on the listing. Every document binds its own project until it is marked.
  Marking one, setting it back, writing one marked and superseding a marked one each take
  `project:write`, from a credential that reaches every project, and a document superseding a
  marked one is marked too. So does taking a marked one out of force by another door - a status
  out of force, a type that binds nobody, moving or deleting it or a document holding it, and
  making private, moving under a private project or deleting the project it is in.
  `subroutine show` and the document's page say when one binds the whole workspace.
- **A repeat on several days is left as written, and said so**: *Gym every monday and
  thursday*, *every monday, wednesday and friday*, *every other monday and thursday*, *every 2
  weeks on monday and thursday*, *every month on the 1st and 15th*, *on the 1st and 15th of every
  month* and *on the 1st and 3rd monday of every month* keep their words in the title, set
  nothing, and the note says a repeat is read on one day. The last two were read as every month,
  with *of* ending the title, and the item was then refused, and *every 2 weeks on monday and
  thursday* was filed as *every 2 weeks and thursday*, starting on the Monday. Given to `--repeat`
  or the API, such a phrase is refused naming the rule that does repeat on those days, such as
  `FREQ=WEEKLY;BYDAY=MO,TH`.
- **`document create` and `document edit` read the text from standard input only for
  `--body -`**: `subroutine document create "Review findings" --body - < notes.md`. On `document
  create`, text piped in without it is ignored, with a warning, only beside `--body "..."`, and
  refused otherwise before anything is written; on `document edit` it is ignored, with a
  warning, when a field is named, and refused when nothing else is asked. It was read whenever a
  pipe was attached: a loop over lines,
  or a hook reading its own input, gave the first document every line after it, and an edit
  replaced a document's text. `--body ''` now means no text.
- **`user deactivate` names every workspace it would leave with nobody who can administer
  it**, before you agree and again afterwards, each with the command that makes somebody its
  administrator: `subroutine user add <you> --role admin -w <workspace>`. Deactivating such a
  person is still allowed, as it is for a private project's last member. `instance workspaces`
  marks such a workspace, and `GET /v1/instance/unadministered-workspaces` answers which they
  are, or with `leaving`, which a departure would leave so.
- **An administrator of the installation can make themselves a workspace's administrator from a
  terminal on this machine's own database**, as they could over a connection. Adding, regrading
  and removing members, listing them and deleting the workspace were refused there with a hint
  to join it first, using the command that had just been refused.
- **The Inbox cannot be made private, or moved under another project**, as it cannot be
  deleted. Everything filed in a workspace without a project goes there, so a private Inbox
  refused every other member's capture, saying they had named a project they could not see.
- **A credential narrowed to `instance:workspace_create` founds a workspace**, as the
  permission's description has always said it may. It was refused, first for adding its own
  account as the owner and then for making the Inbox, which are part of founding and now ask
  nothing more. Nothing else widens: it may not add a member or file a task in what it founded
  unless it also carries the permission for that.
- **A backup the server could not take or write says `backup_failed`, at 503**, a new error
  code. Most such failures said `malformed_request`, at 400, which tells a caller to fix a request
  that was read perfectly well, and the rest `service_unavailable`, which says the instance
  cannot serve anything yet. It reaches an agent taking a backup over the API before something
  bulk; the terminal's `db backup` says the same sentences as before.
- **A claim refused because somebody else holds the task, or because it is finished, says
  `not_claimable`**, a new error code. It said `duplicate_key`, which is published as *Already
  exists*, so an agent branching on the code read the task as a name already taken.
- **Nesting something past the depth limit is refused as `too_deep`**, a new error code, where it
  was `cycle_detected`, which says the change would make something its own ancestor. It covers
  making a project, a task or a document deeper than `max_hierarchy_depth` allows, and moving
  one there. A client matching `cycle_detected` for depth should match `too_deep`; a real cycle
  is still `cycle_detected`.
- **An agent tool call whose `arguments` is not an object is refused as invalid params**, as a
  request whose `params` is not one already was. An empty list, an empty string, `0` and `false`
  ran the tool as though no arguments had been sent. Leaving `arguments` out, or sending `null`,
  still means none.
- **`serve` says when it and the rest of its machine would decide OSC differently.** Started with
  `--host`, or with its address only in the service's environment, a server could send nothing
  while a terminal on the same machine, reading `config.toml`, went on sending. It now says so as
  it starts, and the workspace settings page says *this server* sends nothing rather than *this
  installation*.
- **A credential narrowed to some projects cannot make a project at the top level**, nor move one
  there unless it names that project. It could make one it then could not read, change or
  delete, while everybody in the workspace saw it. Inside a project it may change, it makes and
  moves projects as before, and the refusal says so.
- **A tag only private work uses is out of sight to anybody outside it.** It was listed to
  everybody in the workspace - in the tag list, `/v1/meta` and an export - and somebody outside
  the project could delete it, or rename it without first using its name on their own work. A
  tag you can see is still the workspace's: renaming it reaches every item that carries it, and
  deleting it takes it off everything you can read and leaves it on work you cannot. Using a
  hidden tag's name on your own work brings it, and what it says it means, into sight. Hiding
  hands out no names, but cannot make one secret: creating a tag with a name already taken still
  says so.
- **What is yours to act on is tasks only**: `list --to-act-on` and `to_act_on=true` in the agent
  tools no longer answer with every open document in the workspace, and neither does the agent
  tools' `assignee`, as the terminal's `--assignee` already did not. A document has no assignee
  and nobody claims one; a sign-off is a task linked to it.
- **Nothing reaches an item in the trash but its restore.** Filing something under it, moving
  something under it, recording a check on it and linking to it or from it are refused, saying
  it is in the trash, as editing, finishing, claiming and commenting on it already were. A link
  made before it was deleted stays, and is still answered when it is sent again.
- **Deleting a project, a task or a document takes everything beneath it out of sight with it**,
  and restoring it brings everything back as it was. A sub-project's work, and a task's or a
  document's own sub-items, were still listed, offered as ready and holding up other work while
  what they sat under was in the trash. Only what you deleted is in the trash. Asked for by
  number, something out of sight says what it is beneath, where it used to say there was no
  such item, and it cannot be restored on its own until that comes back.
- **Who is shared into a project says which project by its id**, beside its key, since a key is
  unique only among one parent project's children.
- **`api_version` says what it promises**: it names the contract the API's base path names, so it
  reads `1.0` for as long as that path is `/v1` and becomes `2.0` only with a `/v2`. Which
  additions an instance has is `instance_version`, beside it in `/v1/meta` and `/v1/me`.
- **A status and an item type say what kind of item they are for**, `task`, `project` or
  `document`, and an item type says where it stands in its list, as a status already does.
- **`subroutine export <folder>` takes away your work on one connection, as files to keep.** Each
  workspace becomes a folder with one file of JSON lines per kind of thing - items, documents,
  comments, links, changes, tags, statuses, saved views, accounts, the workspace's own settings,
  who belongs to it and to each project, and the rest - and a `manifest.json` saying what is in
  it, what an export never holds, and which version wrote it.
  Done, archived and deleted items are included, and so is the history of changes; nothing you
  could not already read is, and no password, token or sign-in link ever is. It reads one
  connection - the one a write would go to, or the one `-c` names - so you can leave somebody
  else's instance with your work too, where it runs this release or later. Beside the files is a
  `markdown/` folder you can read: a page for each item and document, foldered by project, with
  its comments under it. A workspace or project name no instance would send stops the export,
  rather than writing where it points.
- **`GET /v1/export/<kind>` answers everything of one kind your credential can read**, a page at
  a time: the workspace, projects, tasks, documents, comments, links, verifications, events,
  tags, statuses, item types, link types, saved views, users, members and project members.
  Done, archived and deleted items are included,
  and each is the object the API returns for it everywhere else. A link is given with both its
  ends, and now also says what its type is, when it was made and who made it, wherever a listing
  includes links.
- **A link says when it was made and who made it, a project says who made it and who last
  changed it, and a status says its position.** All three were stored and reported by nothing, so
  a status's position could be set and never read back. Each is a new field in the API's
  answers, beside the ones a task already has.
- **`subroutine -c work mcp` serves the connection it names**, as `mcp --connection work` does. It
  served the default connection, so an agent's work went to another instance without a word. Two
  different names, one before `mcp` and one after it, are refused.
- **`document edit` with nothing named no longer waits for ever under an agent's shell.** With
  nothing piped in either, it says there is nothing to change.
- **`db copy` carries a workspace where two projects share a key**, such as a root `web` beside
  `shop/web`, or `clienta/web` beside `clientb/web`. It failed on the second and left the target
  with no projects.
- **A line with two repeats keeps both in its title, and says a line takes one.** *Gym every monday
  every friday* repeated on Mondays with *every friday* gone and nothing said, and *every monday
  and every friday* lost the repeat and its second day together.
- **The browser no longer draws one project's list on another's page.** A list still loading when
  the reader moved on replaced the rows of the page they had moved to, and a refusal arriving late
  said the first project had gone and showed the whole workspace there.
- **A credential that may write only in some projects makes and moves projects only into them.**
  One writing only in `web` could make `ops/sub` and move `web` under `ops`, while it was refused
  a task in `ops`.
- **A name or a filter holding a character no text can hold is refused in one sentence on this
  machine's own database**, as it is over a connection. It was a missing account on SQLite, and the
  database driver's own error on PostgreSQL.
- **Three values that answered 500 are refused by name**: half of a character in any text, a tag or
  a username that outgrows its limit once written in lower case, as `İ` does, and an estimate with
  more digits than a number can be read with.
- **Configuration and checkout markers that are slightly off are said rather than crashed on.** An
  address with an unclosed `[` is refused by name, a `config.toml` that is not UTF-8 says where
  its first stray byte is, `subroutine connections` leaves an address's password out, a marker's
  workspace is matched as workspace names are stored, a marker written before workspace ids files
  by its project again, and a bare `use` names the marker when nothing is chosen.
- **Repeats**: the last occurrence of a series an older build put in the trash can be finished;
  deleting a stopped series says it is kept as the record of what it ran; clearing the only date of
  a repeat that needs one is refused, as making one is; a whole-day deadline series ends in a
  calendar feed on the last day it falls on; and a repeat's description names every month in
  full, says *once* and *twice*, and names the month wherever the rule does.
- **Smaller permission faults**: a credential that may change projects names one over a
  connection without being allowed to list them, as it could locally; an owner refused by their
  own token is told it is the token; a name two projects share is not listed to a credential that
  may not list projects; the compact token row says where a credential is pinned and what it
  reaches; and an agent whose person has left no longer counts as the administrator left behind.
- **The agent's tools**: the project list counts its titles against its bound, a marked write
  asks who the caller is once rather than twice, a checkout marked for another instance is said as
  that without quoting an id, a workspace put in the trash by its name in capitals is restored by
  it, and an administrator names a workspace by its id however it is written. Locally, a
  document's project given as nothing is left alone, as it is over a connection.
- **In the browser, a sub-task added from a form whose projects arrived late keeps its parent's
  project**, as one added from any other form does. The form sent the project it showed once the
  projects arrived, and was refused.
- **Smaller wording faults**: a calendar made or reset over a connection names the connection in
  the command it gives, `token create` gives the whole rule for the variable a client reads,
  `setup claude` no longer says a session gives back what it holds where the hook cannot run, the
  agent's project tool says a key can be renamed, and the guides no longer promise a calendar is
  read every fifteen minutes or that `subroutine connections` names workspaces.
- **Events are left out of the list, the board and the agents' listing, and counted.** A birthday
  or a payday happens to you rather than being done, so `subroutine list`, `subroutine_list` and
  the browser's list and board leave them out and say how many: *1 event not listed.
  'subroutine list --events' to include it.* `--events`, naming an event type or
  `type_category:occasion`,
  a search, and the trash bring them back. `GET /v1/tasks` takes `events=include`, `exclude` or
  `only`, still `include` unless asked, and filters by `type_category`.

## 0.9.13 — 2026-09-30

- **An instance other people can reach stops sending OSC at this upgrade, until whoever runs it
  turns it on.** A workspace's administrator could have the server send a message to any machine
  and port on every event, and nothing let the operator refuse. `osc_enabled` in the
  configuration decides now: unset, an instance sends where only its own machine can reach it, and
  sends nothing where it has a `public_url` or listens beyond loopback. Set `osc_enabled = true`
  and restart to go on sending. Each workspace keeps where it sends, and its settings page says so
  while nothing is sent. Whatever the setting says, nothing goes to an address in
  `169.254.0.0/16`, where a cloud server answers questions about itself: a destination there is
  refused, and one already set sends nothing.
- **OSC is sent once a change is saved, and never for one that was not.** Each workspace's
  messages went out while the change was still being saved, so one whose saving then failed was
  heard all the same. And a music computer that could not be found held up every other
  workspace's messages while it was looked for again, once a message; it is looked for once a
  minute now.
- **`db copy` moves an instance where a project has been prioritised.** It failed in both
  directions with a raw foreign key error, since a workspace's prioritised project names a table
  copied after it; the reference is now filled in once everything it can name is there.
- **A credential that may not comment cannot edit or delete its owner's comments either.** Adding
  a comment asked for `comment:write` in the item's project, and editing and deleting asked only
  who wrote it, so a token scoped to reading, or one that may write only in another project,
  rewrote and deleted its owner's comments.
- **A repeat naming two days, such as the 1st and 15th of the month, works.** Every write of
  such a rule answered 500, since reading it back as a sentence took the list for one number. It
  reads *every month, on the 1st and 15th* now.
- **Giving an existing task a repeat keeps its end time, reminder and assigner.** Each later
  occurrence of a meeting made to repeat afterwards lost all three, where the same series filed in
  one go kept them. A repeating sub-task's series is filed under the same parent as the task, too.
- **The repeat preview answers somebody who can reach two workspaces.** It asked which workspace,
  which nothing could say, so the browser showed that refusal under the Repeats box. It takes
  `?workspace_id=` now, like every other request that can name one, and with several and none
  named it reads days in the instance's zone. The browser names the workspace, and on an open
  item it sends that item's own workspace and zone.
- **A repeat's coming dates fall where the series does, whoever reads them.** They were worked
  out in the reader's time zone, so a London series on Mondays at 00:30, read from New York,
  listed Tuesdays and lost its first Monday. The reader's zone still decides what *until
  August* means to them.
- **Over a remote connection, `show` and `uncomment` see all of an item's comments.** They read
  the first fifty, so an item commented on all day showed an old comment as its latest, and one
  past the fiftieth could not be withdrawn.
- **The change feed no longer says events were pruned on an instance that has pruned nothing.**
  `since=1` answered 410 once a second workspace existed, and on PostgreSQL whenever the
  sequence had a gap, which one rolled-back write leaves. Nothing prunes yet, so nothing is
  refused as expired; the refusal returns with the pruning, measured against what it pruned.
- **An all-day repeat moved from now on across a clock change stays on its day.** It was moved by
  the hours in the move rather than the days, so a London series on Mondays moved from October
  into November landed on the Sunday, and the occurrence after the moved one came round on that
  same Monday again.
- **The terminal's first-run messages say what happened, and three crash reports and a hang are
  gone.** `init --workspace <name>` on an instance that already has its first workspace says the
  name was not used and how to make another workspace, where it said nothing. Failing to open
  anything says *Nothing could be opened.*, since a write meets it as well as a read. The
  missing-driver hint names `uv tool install 'subroutine[postgres]'` as well as pip, and
  `user create` says *is now a member of*. `init` where the system cannot say who is running it
  asks for `--username`; `doc edit` says so when the editor quits without saving, is not
  installed or has an unbalanced quote; and a `token_command` with an unbalanced quote is refused
  naming the setting. Each of those ended in a crash report. `document create` without `--body`
  reads standard input only when something is piped, so it no longer waits for ever under an
  agent's shell.
- **Odd values are refused by name, where each answered 500 or was stored on SQLite only.** An
  agenda looking millions of days ahead, or reaching 31 December 9999 west of UTC; a rank filter
  past what a rank can hold, such as `importance.gt=40000`; a change-feed `since` or `before`
  past the largest sequence number; a zone name longer than a filename; an estimate of `²`; a
  status position past two billion; and a cursor holding a character that is not ASCII each
  answered 500 on one backend or both. A NUL in a listing's filter or in an address, or in a
  task's assignee, project, type or status, was a 500 on PostgreSQL, and an agent's tools
  reported it as the database failing, with advice to check that it could be reached. A NUL in a
  tag's description or in a verification's summary or excerpt, and an instance name longer than
  255 characters, were stored on SQLite and a 500 on PostgreSQL. Each is refused now, saying
  what was wrong. An agenda can no longer be built for the calendar's last day, which no clock
  east of UTC can show.
- **Quick capture leaves a tag it cannot make in the title, and says why.** `Ship it #ops,web`
  was refused whole, because a tag cannot hold a comma; it is filed as written now, with a
  note carrying the tag rule's own advice. A tag longer than 128 characters is left the same
  way.
- **Seven smaller gaps in who may do what are closed.** A token sent without `Bearer` in front
  is no longer quoted back whole in the refusal, which put a live secret into a body an agent
  keeps. `/v1/me` calls a credential narrowed only in the projects it may write narrowed in
  every workspace, as the rest of its answer and `/v1/tokens` already did. A milestone refused
  a new type no longer says how many items it includes, a count of work the reader may not see
  and of work in the trash. `local_user` naming an agent whose person has left is refused, as
  the agent's own token is. A workspace's short name written in capitals reaches its members
  and its deletion, as it already reached its record. An account cannot be made with a time
  zone nothing knows. And a project's owner must be a member of its workspace, when the project
  is made and when it is handed over: an id naming nobody was a 500, and an account outside the
  workspace was taken, so a private project made that way was hidden from whoever made it.
- **A credential narrowed to some projects administers nothing beyond them.** An owner's or
  administrator's token narrowed to one project could change the whole workspace: rename it,
  change its settings - pointing its OSC anywhere included - add and remove its members and
  administrators, curate its statuses, tags and link types, moderate other people's comments and
  shared views, and move it to the trash. A superuser's could make accounts, list and revoke
  other people's credentials, sign them out, and list every workspace on the instance. All of it
  is refused now, saying why, and `/v1/me` no longer offers it to such a credential. Work in its
  projects is unchanged, and so is each project's own administration. **An agent that curates
  the vocabulary or moderates** needs a credential that is not narrowed to projects.
- **Only an owner makes, demotes or removes an owner.** An administrator could make anybody
  owner, themselves included, and then delete the workspace, or remove the owner who founded it,
  though deleting the workspace is the one thing an owner may do and an administrator may not.
  An administrator still grants roles up to administrator and removes anyone but an owner, and
  whoever runs the instance is not bound by roles.
- **A backup whose counts could not be taken no longer reads as empty.** Counting what a backup
  holds stopped at the first table it could not read, and the listing then described the copy
  as *an empty instance, not your work*. Each kind is counted on its own now, and `db backup`
  and `db backups` name what could not be counted. A `pg_dump`, `pg_restore` or `psql` still
  running after ten minutes is stopped and reported in words, where it went on behind a crash
  report. `POST /v1/admin/backups` refuses a `keep` below 1 before taking the backup rather than
  after, and restoring a backup from the other engine says a PostgreSQL backup ends in `.dump`.
- **Three smaller faults in the browser are put right.** A list whose project went away between
  a page and its *Show more* fell back to the whole workspace part way down, skipping its first
  rows until a reload; it starts from the top now. The note saying a project has gone stayed up
  after moving to a live project or another page, and goes now. And an *Until* time earlier than
  the start's, given no day of its own, ends the next day - *21:00 until 01:00* - where it took
  the start's day and was refused as finishing before it starts.
- **A series moved from now on across a clock change keeps its waiting occurrence on its
  grid.** A weekly 09:00 series moved from October into November, past the clocks going back,
  left the occurrence it had already made standing for 10:00 that week, where the series is at
  09:00. A subscribed calendar then showed a 09:00 that week which nothing would ever offer as
  work.
- **One item's cursor is refused on another's.** A cursor from one item's history, journal or
  comments was accepted on a different item's and carried on from where the first had stopped,
  leaving rows out. It is refused now, as a cursor from another listing is.
- **An agent is not made, or handed on, where it could never act.** A chain of sixteen agents
  nested one below another was refused as *runs in a circle*, though it reached a person; it is
  called too long now. Making an agent at that depth, or handing one over where an agent below
  it would end up there, is refused before it happens, where each went ahead and every request
  the agent made was then refused. The API's description of adding a member names the
  permission it checks, and a worked example that promised one project now sends one.
- **A section goes where its document is**, when nothing names a project, as a sub-task goes
  where its parent is. It was refused on every surface as belonging somewhere else.
- **Claiming a repeat by its own number is refused, naming the occurrence to claim**, as a
  deferral or a skip is. It held the series, and the occurrence stayed ready for anybody else.
- **A pair joined both ways by one kind can be unlinked.** *A duplicates B* and *B duplicates
  A* are two links, and withdrawing one from `unlink` or `subroutine_link` was refused, asking
  for the kind it had been given. The one withdrawn is the one that runs from the item named.
- **`subroutine mcp` takes `-w`, before or after it.** One before it was dropped without a word,
  and one after it was not an option.
- **A workspace's last active administrator cannot be removed**: an administrator who has been
  deactivated no longer counts as one staying.
- **A `.subroutine` file that is not UTF-8, or a working directory that has been deleted,** is
  read as no marker, where the terminal and `subroutine mcp` stopped at it.
- **Quick capture sets nothing from a time beside a span it could not read**, as beside a date it
  left whole. *Conference October 2-12, 2024 at 9am* started today at 09:00. **And a repeat
  typed with two spaces is read**: *every  monday* was stored while its note said it had not
  been.
- **A calendar feed answers "not modified" again for an old repeat in a zone without summer
  time**, where the feed changed at every poll.
- **A date within a day of the calendar's first or last is refused where some clock could not
  show it.** For an account in Guam a deadline in the first hours of year 1 was stored, and then
  every answer about the item failed.
- **In the browser, the menu of saved views fits a short screen**, where it opened partly off the
  left edge and ran past the bottom, and it no longer comes back marked as open after the last
  view was forgotten from inside it. **And every project is offered**: the project picker and
  the settings pages read the first two hundred and stopped.
- **A mistake in the configuration is said once, and the warning about a setting nothing reads
  names the right profile's file.** One bad value was printed five times above the help, and
  with `--profile` the warning named the default instance's file. `default_connection` is read
  whatever its case, as every other connection name is, and its refusal is said once.
- **`subroutine doctor` changes nothing**: it made the data and backup directories it was
  asked about. **`db copy` prints the address to paste without its password**, and
  **`user create` with a role the workspace has not got says the account was made** and how to
  finish, where a retry answered that the name was taken.
- **`subroutine_call_api` refuses a path that steps out of the API with `..`**, where
  `/v1/../mcp` reached the transport that hosts it. The MCP server answers `params` that are
  not an object as invalid params rather than as an internal error. A connection's address is
  quoted in refusals without its user and password, and a response of the wrong shape from a
  remote instance is a refusal naming the connection wherever it is read, not a traceback.
- **A repeat's series is turned down by name wherever one occurrence is meant, on every
  surface.** Moving it, putting work under it and linking it name the occurrence to act on
  instead, and deleting it says that a repeat is stopped by marking it done. The terminal turned
  all of these down on its own database, while the API, the browser and a remote connection
  moved, deleted and linked the series.
- **A repeating task deeper than ten levels gets its next occurrence** on an instance that allows
  more: finishing one was refused, naming the setting already raised. **A rule that repeats no
  times, `COUNT=0`, is refused** rather than stored, and **one on the last day of the month reads
  back as *on the last day***, not *on the -1th*.
- **A repeat can end on a date, written as calendars write one**: `UNTIL=20261210` was refused
  with a sentence about time zones, and is the whole of that day now. **The calendar feed writes
  an all-day series' end as a date**, as the standard requires beside a start that is one; it
  wrote a time there, which a strict calendar refuses.
- **An item in the trash is refused every change but restoring it**, naming the trash: it could
  be edited, finished, skipped, claimed and moved as though it were live, and finishing a
  trashed occurrence of a repeat brought the next one. **Moving a task or a document to another
  project takes what is in the trash beneath it too**, so restoring a sub-task or a section no
  longer files it apart from what it is part of.
- **Help that described a program other than this one says what it does.** `subroutine_project`
  told an agent nothing could share a private project, where its own description names the
  route that does; `init --password-stdin` stores a password nothing reads yet; `login link`
  spoke of signing in by email, which nothing sends; and `user transfer` said only a person
  could take an agent on, where an agent whose chain ends at a person may. `explain dates`,
  `explain estimates` and `explain scripting` printed Markdown's asterisks.
- **`protected = true` written below a `[connections.…]` table is named on every command**, with
  the setting it would have been. TOML files it inside the table, where it protected nothing:
  `db restore` replaced a database without asking and `config show` said *protected False*.
- **`setup claude` says when its hook would find nothing to run**: it runs `subroutine` by name,
  and gives nothing back where that is not on the `PATH`.
- The hosting and connecting guides and the README no longer name `upgrade` alone, promise a
  calendar refresh every quarter of an hour, say the remote plugin asks for its address and
  token, or say `help` lists every command.
- **A credential narrowed to writing in some projects says so** in `token list`, the API's
  compact rows and the browser's settings page, where each called it *everything its owner can
  do*. **The roster of one workspace marks somebody who has left**, as the instance's does.
- **`calendar create` and `calendar reset` say whose `public_url` is missing**, the server's
  over a connection, and a reset prints the reference it leaves, which the next one needs.
- **A sign-in link for an account that has left is refused naming it**, where the refusal read
  as the caller's own credential being wrong. `use` with nothing chosen says so, `project rename`
  and `workspace rename` no longer say a `.subroutine` file breaks, and the API's refusal of an
  unknown parameter speaks of `fields` only where that is what was meant.
- **A repeat whose parts no calendar reaches is refused by name.** `INTERVAL=0` was stored, and
  completing its occurrence never returned, holding the server; `BYMONTHDAY=0` came round every
  day. An interval below one or past about a hundred years, a day of the month beyond 31, a month
  beyond 12, a part named twice, `COUNT` beside `UNTIL` and a weekday counted where a repeat
  cannot count one are refused as they are written, and a changed rule is asked whether it ever
  comes round, as a new one is.
- **`serve` refuses a port it may not use, or an address this machine does not have, in a
  sentence**, where each ended in a crash report.
- **`document edit` on a document in the trash is refused before the editor opens**, where the
  text typed there was thrown away.
- **The agent's tools name a new private project by its whole address** when they say how to
  share it or open it, so the advice for `alpha/web` no longer reaches a project called `web`.
- **A timed series moved *from now on* keeps its time of day** when the occurrence moved had been
  made all-day for itself alone, where it was put at midnight.
- **A whole-day series moved into a zone more than twelve hours away lands on the day given**,
  where it landed a day early and could make its next occurrence on the same day.
- **A credential pinned to one workspace administers nothing on the installation**, a
  superuser's included: it listed and revoked colleagues' credentials, made accounts, and could
  make a credential in a colleague's name.
- **An administrator may make an owner where no owner can still act**, so a workspace whose only
  owner stepped down, left or was deactivated can be put right from inside it. While an owner can
  act, only an owner makes one.
- **A connection whose address nothing can use fails alone**, and a configuration that cannot be
  read is said to the agent's tools when they start: either stopped every command, or left the
  agent with no tools and nothing said.
- `explain connecting` names a `use` that works, and the hosting guide names the token variable
  of one connection rather than the default's.
- **The browser's add form keeps what was chosen after an item is added**: the second item went
  to the Inbox with the first status, and a sub-task after it was refused.
- **The browser shows every comment on an item**, where it showed the oldest hundred, so on a
  busy item a new comment never appeared.
- **A PostgreSQL restore that fails, or is stopped at its time limit, leaves the database as it
  was**, and says so, where it left an empty database.
- **Capture's note on a time left in the title no longer contradicts the line**: it said a day had
  not been read when it had, and quoted words that had been read.
- **A checkout's `.subroutine` file reaches the terminal and the agent's tools alike.** An agent
  narrowed to one project files by it without being asked for `project:read`; a checkout marked
  for a nested project files there, not into a top-level project of the same key; `document
  create` files where the file says; and a file naming only a workspace reaches the agent's tools.

## 0.9.12 — 2026-09-29

- **A deferral given with a new repeat defers its first occurrence.** An item made with a repeat
  and a deferral in one request showed at once, since the deferral went on the repeat itself,
  where nothing reads it. It goes on the first occurrence now, the one the request answers with.
- **A narrowed credential cannot act on its owner's account.** A token given only the read
  scopes, or narrowed to some projects or pinned to one workspace, could revoke its owner's
  calendar feed, sign its owner out of every browser, and revoke its owner's other tokens,
  including the unrestricted one. All three are refused now, as resetting and listing feeds
  already were, and a narrowed token may still revoke itself.
- **A checkout's `.subroutine` file is read one way by the terminal and by the agent's tools.**
  A file naming its workspace as it is shown, *Projects*, or with an id gone stale beside a name
  that matches, or naming the connection by a teammate's name for it, filed the agent's work in
  the Inbox while the terminal filed it in the project; and an agent whose session named no
  workspace was refused its first capture there. `use --here` now writes the workspace as it is
  stored, with the id of the connection it names.
- **A project named by its bare key goes to that project or nowhere.** A checkout, or an
  address's `?project=`, naming `web` beside `alpha/web` filed into whichever was made first,
  and a key two projects share filed into one of them in silence. The whole address is matched
  first, a bare key only where one project has it, and a key several share is ignored, naming
  them. And the terminal takes a checkout's project only in the workspace the checkout names.
- **`delete`, `restore`, `link`, `unlink` and `move` act on the item the address names.** Given
  an address on another connection, `delete` and `restore` acted on this machine's item with
  the same number, and said they had acted on the one named; and an item named in another
  workspace or connection was read, as the second end of a link or the parent of a move, as
  whatever wore its number beside the first. `delete` and `restore` go where the address points
  now, and a link or a move across two workspaces is refused by name, since each joins two
  items in one.
- **Continuing as another account from a sign-in link works in the browser.** The confirmation
  page told the browser to send its form with no origin, which the instance refuses, so
  *Continue as …* ended in raw JSON. It sends the origin now, and still never the link.
- **An agent given `task:read` and `task:write` can file in a project.** Naming the project it
  files in, moves to or narrows a listing by needed `project:read` too, so an agent made as the
  hosting guide recommends could file nothing in one. Asking for the list of projects still
  needs `project:read`, and a project named wrongly is refused without listing the others.
- **The guides no longer send a reader the wrong way**: `subroutine use work/<workspace>`
  where they said `subroutine use work`, which is refused; the connection's own
  `SUBROUTINE_TOKEN_WORK` where they offered a bare `SUBROUTINE_TOKEN`; the desktop and web
  apps named as needing a sign-in flow that is not built yet; and pipx named as serving the
  terminal, since the plugin needs uv either way.
- **An agent's tools say why their connection cannot be reached.** `subroutine mcp` naming a
  connection that does not exist, or one with no token, exited before the handshake with its
  reason where no client shows it, so the tools were simply missing. It now answers every
  message, the first included, with that reason.
- **`token create --store` and `connections add --url` check what they write.** A name no
  connection could have, such as *My Laptop*, and an address whose port is not a number up to
  65535, each broke every command after them. Both are refused now, before anything is minted
  or stored, and a capital in a name is lower-cased as it is everywhere else.
- **`serve` on a port already in use says so and starts nothing**, where it announced its
  address and then printed uvicorn's own error.
- **A credential narrowed to some projects, or pinned to one workspace, can no longer reset its
  owner's calendar feeds or list them.** A reset hands back a working address that reads with
  the owner's own sight, so such a credential could read everything its owner can see through
  it. Minting one was refused already, and resetting and listing now are too.
- **A command with a `--workspace` of its own takes `-w` as well, before the command or after
  it.** `token create`, `agent create`, `calendar create`, `user create` and `user list` ignored
  a `-w` given before them, and the refusal for a missing workspace advised exactly that `-w`,
  so following its advice was refused again. They take it now - and still never from
  `subroutine use` or a checkout's marker, because each binds what it makes or shows to the
  workspace - and the refusal quotes the command back with `-w` in place. So
  `subroutine -w projects token create` pins the token to `projects`, where it used to make one
  for every workspace. `user add`, `user role` and `user remove` take `-w` after the command
  too, and a `-w` and a `--workspace` naming two different workspaces are refused.
- **Each entry of `subroutine://conventions` names the project it belongs to**, so an agent
  reading what binds it can tell a rule for its own project from one for another.
- **A write made with a browser's session cookie has to say which page sent it.** A browser
  sends `Origin` or `Sec-Fetch-Site` with every write, so the browser pages are unaffected; a
  write from a neighbouring site, or one carrying neither header, is refused and told to use an
  API token, as agents and the terminal already do. It matters where several instances share
  one domain, whose pages a browser treats as one site.
- **Two people acting at once can no longer remove the last of something between them.**
  Deleting the last two workspaces, removing or demoting a workspace's last two administrators,
  or deactivating the instance's last two superusers could each succeed when done at the same
  moment, because each counted the other as staying. The second now waits for the first and is
  refused, as it would be one after the other.
- **On a local instance, the agent tools file into the project a checkout is marked for.** In
  a checkout marked with `subroutine use --here --project web`, `subroutine add` filed into
  `web` while the agent's `subroutine_add` filed into the Inbox, because the tools compared the
  marker with the instance's own name rather than the connection's. The plugin now says where
  it is standing on a local instance, as it already did on a served one.
- **A served instance no longer reads a `.subroutine` file in its own directory.** Started
  inside a marked checkout, it filed writes from everybody else's sessions by its own marker,
  ahead of the `?project=` in their address.
- **A token holding a character no header can carry is refused rather than crashing.** A token
  pasted with a no-break space, or another character outside ASCII, crashed the plugin and the
  terminal at start-up. Both now say that nothing was sent and ask for the token again, copied
  whole, without quoting it.
- **`subroutine_show` says the status an item starts in** - *open*, or *draft* - where it said
  nothing, so the full record of an open item never said it was open.
- **`subroutine_update` says what it saved when its dates are refused.** It saves the other
  fields first, so a title sent with an end before the start was saved while the answer read
  as though nothing had been. Only a busy database said so before.
- **A time beside a date written without *on* sets nothing, and says so.** *Dentist 2 October
  at 3pm* was an appointment today at 15:00, with *2 October* left in the title and nothing
  said. The time now stays in the title, and the note names the day with it and says that
  day was not read, since a date or a weekday is read after *on*, *by* or *from*; beside a
  bare weekday the note says the same. *Dentist on 2 October at 3pm* is read as before. And a
  time after *at* left as written for any other reason, such as a day the calendar has not or
  a second time on the line, is no longer told that a time is read after *at*.
- **Four digits after a written date are always its year, and one outside the years read
  leaves the date unread.** *File the return by 31 January 2024* was due on 31 January 2027,
  with *2024* left in the title and called a time. A year from last year to fifty years ahead
  is read; any other leaves the whole date, and any span it is part of, in the title with
  nothing set, and the note says which years are read. A time or a quantity written as four
  digits after a date loses the date too: *Standup on 5 March 0930* sets nothing.
- **A timestamp no clock could have written is refused by name.** One too near the calendar's
  first or last day answered with a server error, and one with an offset outside -12:00 to
  +14:00 was taken at its word, moving the moment to another day. A date field now refuses
  both, naming the field, and a captured line leaves them in its title with a note - a date
  written without a time included, so *Deliver by 9999-12-31* is filed with the date in its
  title. An offset is asked of only where it was written, so a date before a zone kept standard
  time, such as *1800-06-01T12:00* in Anchorage, is not refused for its local mean time.
- **An end year from 2068 to 2076 is read as written**, so *from 2 October to 12 October 2070*
  is a span in 2070 in a captured line and in `plan --until` alike, where one refused it and
  the other stored 2026 to 2070. And a span refused with a weekday in it names the weekday
  among what a span needs.
- **Projects after the fiftieth can be found.** A lookup read one page of projects, so a
  checkout marked for a later one filed into the Inbox, `?project=` in an address could not
  name it, and `use --here --project` answered that it did not exist. `project list` and
  `subroutine_project` stopped at fifty too, without saying so. They read every project now,
  and the agents' listing cuts its summaries, saying so, rather than grow past a few pages.
- **A sub-task goes where its parent is.** Added without a project, it was refused on every
  surface, because it was filed where an item with no parent would go and a sub-task has to
  share its parent's project. It takes its parent's project now, ahead of a checkout's; a
  project named in the line still decides, and is refused if it is not the parent's. The
  browser's add form sends its Project control beside a parent only where the reader changed
  it, so the project a page offers no longer turns a sub-task away.
- **Deferring a repeating item works against a 0.9.10 instance**, which refused a deferral of
  an occurrence that did not say it was for that one.
- **A ring of links stored before rings were refused is harmless.** An item's tree drew the
  item again below itself and counted it, and sending one of the ring's links again was
  refused as a cycle; the tree marks the item as drawn above, and the link is answered.
- **A page left on a second screen keeps up with an agent's work.** The browser checked for
  changes every five seconds only while somebody used the page, and every thirty once it had
  gone two minutes untouched - which is how a page on a second screen is left. A change
  arriving counts as activity now on a page that shows it - the list, the board, the agenda
  and the journal - so the faster pace holds while work is landing, and the page still slows
  down after two quiet minutes. The People and Settings pages keep the slower pace.
- **A search naming a project that does not exist leaves the page's own project in place.**
  Typed on a project's page, `project:` and a name no project has said the page's own project
  was gone and showed the whole workspace. It says the search was refused now, and the page
  stays where it was.
- **Emptying an item's Until day clears its end.** The edit form lent the end the start's day,
  as the add form does for an end given only a time, so the end moved to the day the item
  starts - and one ending after midnight was refused as ending before it starts. The start's
  day is lent only where the form opened with no end.
- **An address naming a project that has since been renamed opens its item on the agenda
  too.** A project's page opens on its agenda, and there such an address showed the failure
  page, where the list said the project was gone, showed the whole workspace and opened the
  item. The agenda does the same now, and both leave the old name out of the address, so a
  reload goes straight to the workspace rather than asking for the project again.
- **A line to capture is limited to 1,000 characters**, five times a title's limit, and a
  longer one is refused before it is read. Reading one took seconds to minutes, holding a worker
  and a database connection all the while, before its title was refused anyway.
- **A repeat's end written in any spelling works.** A rule ending *UNTIL=20261210T0000Z*, or
  with an offset, was saved and then answered with a server error when an occurrence was
  completed, where only *UNTIL=20261210T000000Z* worked. Every spelling is stored that way now
  and read as before, and an end in a year no clock reaches is refused when it is written.
- **A deferral given to a new repeat can be cleared.** It was stored on the repeat itself,
  where nothing reads it, and could then be neither cleared nor saved from the edit form. A
  deferral set on the repeat itself is still refused, naming the occurrence to defer instead.
- **An agenda that answers after the reader has moved on stays off the page they moved to.**
  Choosing another view or page while an agenda was still loading could put *That could not be
  shown* over the new one when that agenda was refused.
- **An agenda view saved with its project in quotes is drawn on that project in the browser.**
  The server reads `project:"web"` as `web` and saved such a view, while the browser took the
  quotes as part of the name and found no project.

## 0.9.11 — 2026-09-28

- **Subroutine now needs SQLAlchemy 2.1.1 or later**, and upgrading brings it. Two things read
  differently under it. A `database_url` of plain `postgresql://…`, which names no driver, now
  uses psycopg 3 - the driver `subroutine[postgres]` installs - where it used to look for
  psycopg2. And in a `database_url`, `%` followed by two hex digits is read as an escape, as in
  any URL, so a `%` meant as itself is written `%25`; the default database's URL escapes its
  path already.
- **A retired document leaves the open list, as finished work does.** `subroutine list`,
  `subroutine search`, the agent tools' `subroutine_list` and `subroutine_search`, and the
  browser's list now leave superseded and archived documents out, so retiring a document
  shortens the list. Naming the category or a status in one, as a filter or in the search line,
  asking about the trash, or naming one by its number still finds them - `subroutine list
  --filter status_category.in=superseded,archived` lists every one - and the browser's
  *everything* shows them. `GET /v1/documents` still lists every document unless it is asked
  for `open=true`. Reading an instance on an older release, the terminal lists every document
  from it, as that release does, and says so under a list showing a retired one.
- **A read the instance refuses ends as a failure.** `subroutine list`, `search`, `view`,
  `agenda`, `journal`, `changes` and `whoami` exited 0 when the instance refused what they asked,
  such as a mistyped status, a project that is not there or a parameter an older instance does
  not know, and `list --json` printed `[]`, which is what an empty list prints, so a script took
  the refusal for nothing to do. They now exit 1, with the refusal on standard error and nothing
  on standard output, as a failed `update` does, and `journal`, `changes` and `whoami` under
  `--json` report the refusal where they said nothing. Where one connection refuses and another
  answers, what answered is still printed, the one that refused is named, and the command exits
  0; `--strict` stops instead.
- **The browser says what to do when an event is refused a deadline.** Adding an event with a
  deadline, or saving a task that has one as an event, said only that an event cannot have a
  deadline; the note now adds the remedy - clear the deadline, and set *Until* to when it is
  over. Other refusals on those forms still show only their own sentence, since many of their
  hints name a terminal command.
- **A repeating event at a time of day keeps its hour when the clocks change.** A calendar
  subscribed to a feed showed a weekly 09:00 meeting at 08:00 once the clocks went back, because
  each repeat was written at a fixed UTC time. A repeat at a time of day is now written on the
  clock of the zone it was set in, with that zone's clock changes described beside it, so it
  stays at 09:00 all year. Events that happen once, all-day ones, and repeats in a zone without
  summer time were already right and read as before.
- **An account that belongs to no workspace is told so.** `subroutine add`, `user role` and
  `user remove` crashed, asking for the report to be sent in, when the account they ran as was
  a member of no workspace - a server's own account taken out of the team's workspace, or
  somebody who had removed themselves. They now say *You are not a member of any workspace.*
  and how to be added to one.
- **`agent create --here` says what to do when a token cannot be kept private.** On a drive
  that does not keep file permissions, such as a network share mounted with fixed modes, it
  said that anybody who could read the directory could read the token; it now names the
  directory and the two ways out - a checkout on a local disk, or `--store` where one agent is
  enough for the machine. Where the permissions hold, it says the file is readable only by
  your account on this machine, since a folder that syncs elsewhere copies it regardless.
- **A deferral on a repeating item is never asked which occurrences it is for.** It was, and
  answering *every one from now on* wrote the date to the series, which clears it on each new
  occurrence - so the answer meant *just this one* while saying otherwise. `subroutine defer`,
  the agents' `subroutine_update` and the browser's edit form now defer the one in front of
  you without asking. `defer --from-now-on` and `--just-this-one` are still accepted, and say
  they made no difference; `applies_to` sent with a deferral alone is reported the same way
  rather than refused. Given the repeat itself, whose number `show` prints after *from
  repeat*, a deferral is refused by name, and the answer names the occurrence to defer instead,
  where it said *Deferred* and changed nothing; `skip` names the occurrence the same way.
- **An agent's write to a served instance is filed where its checkout says.** The agents'
  tools run on the instance, so they read the server's own directory for a `.subroutine` file
  and never found the caller's: a task or document written without naming a project landed in
  the workspace's Inbox. The `subroutine` plugin now sends its checkout's project with every
  request, and the instance files by it. `subroutine-remote` and any other client can name a
  default project in the address, as `?project=`, beside `?workspace=`. A project named in the
  write still wins, the Inbox is still the answer when nothing says, and the write is checked
  against what the credential may do wherever it lands.
- **The agenda's footer reads as a sentence.** It ran its first count into a colon, as in
  *11 not shown here:4 dated further out*, and a page holding one item said *1 items*.
- **The browser uses a spaced hyphen where it used an em dash**, as everything the program
  prints already did: in the priority labels, the add box's example and the settings pages'
  notes. An empty cell is a bare hyphen.
- **Agents are told that a decision is always a document.** The instructions an instance gives
  every connected agent now end: *a decision is always a document, in the project it governs,
  however it came up*. A decision written only as a comment on the task at hand never reaches
  the list of what is in force, which is what the next session reads.
- **A place's heading holds its own controls, and the saved views are a menu beside its
  settings.** A project's heading now carries *Prioritise*, and its settings button says
  *Project settings* - *Workspace settings* on a workspace - while the menu under your name
  keeps *Settings*. The saved views are a menu under a button naming the view you are on, or
  *Choose*: each view in it is a link, so it opens in a new tab like any other, and *None*
  leaves the one you are on. Each view you may forget has a *Forget* of its own, and *Save this
  view* opens its form in a panel under its button. The heading's controls sit beside the
  place's name when they fit and below it when the name is long. The bar above the rows appears only when a
  tag, a person, a priority or the top-level collapse narrows them, and its *Show everything*
  keeps you in the place. The *Whose work* selector and the masthead's place selector are
  capped, so a long name no longer pushes the filters or the tabs onto another line.
- **Show everything drops a priority filter too.** The bar named it as a narrowing and the link
  kept it, so opening *Show everything* in a new tab still showed only the work it had ranked.
- **Choosing the board while the agenda is loading shows the board.** When the agenda's answer
  arrived after you had chosen *board* or *list* - as it can when the page refreshes the agenda
  on its own, or when a server that has just restarted answers slowly - the agenda was drawn
  under the other view's tab, one column wide, until you reloaded the page. A late answer is now
  set aside, and the board or list you chose shows its own rows.
- **Claiming an item no longer changes its version.** Taking a claim, renewing it or giving it
  back moved the version, so an agent that read an item, claimed it and then saved with the
  version it had read was refused every time, and a form open in the browser was refused
  whenever somebody claimed the item under it. The version now moves only when what the item
  says changes. The agent tools' replies to a claim and to an update also say the version they
  leave the item at, so the next save needs no read first.
- **A `%` in the database's address no longer stops setup or an upgrade.** A `database_url`
  can hold one, such as a PostgreSQL password with an `@` in it, which a URL writes as `%40`,
  and `init`, `db migrate` and `db upgrade` crashed on it, as did `db restore` bringing an older
  backup up to date. Under SQLAlchemy 2.1 the default database's address holds one too,
  wherever its path has a letter outside ASCII or a character such as `'` or `@`, as in the home
  of an account named `josé`, so this is also what lets `init` set up there.
- **Saving an item in the browser no longer moves its dates when you are in another time
  zone.** The edit form shows an item's dates on the item's own clock and sends every one back
  with each save, and the instance read them on the clock of whoever saved - so a colleague in
  New York who fixed a typo in a London appointment moved it five hours, and every one after it
  when the item repeated, while the page went on showing the same time. The form now says which
  clock its dates are on, so they stay where they were, and a time you change lands where the
  form showed it.
- **A repeat in a zone without summer time is on the right day in a subscribed calendar.** A
  timed repeat in such a zone - Tokyo, India, Arizona - was written in UTC, so one whose time
  falls on another day in UTC landed a day out: every Monday at 08:00 in Tokyo arrived as every
  Tuesday, and a month's 1st as its 2nd. It is written on its own zone's clock now, as a repeat
  in a zone with summer time already was. A repeat dated near year 1 or year 9999 no longer makes
  the whole feed fail, nor one dated long ago make it slow, and a date before the year 1000 is
  written with its year in full, where no calendar could read it.
- **Choosing a tab or a saved view says so when the page cannot be read.** A tab, a saved view,
  *Show everything* and *None* said nothing when the instance refused the read behind them: the
  address changed and the page did not. Each now says the page could not be shown, and why.
- **An agent refused part-way through a change is told what stood and why the rest was
  refused.** Where one request of several was refused for a permission - the usual refusal of
  an agent's narrowed credential - the answer was a Python error naming neither, while the
  first part stood; and `done --because` refused the comment the same way and ended in a crash
  report. The answer now says what was saved and gives the refusal with its own advice.
- **A write on PostgreSQL is kept whatever happens while its OSC messages are prepared.** Every
  write looks up whether its workspace sends any, and a lookup that failed there - a table
  locked past the statement timeout, say - silently undid the write it came with, while the
  request still answered that it had saved. Such a failure now costs the messages alone.
- **A repeat set to end on a date can be completed.** A rule with an end date - an `UNTIL`,
  which the API and `--repeat` accept - was stored, and completing or skipping one of its
  occurrences then failed with a server error. It now ends where it says.
- **An agent withdrawing a link withdraws that link alone.** `subroutine_link` with `remove`
  withdrew every link between the two items, whatever kind it named, so taking away a
  *relates to* also took away a *blocks*, and the blocked item looked ready. It withdraws the
  kind it is given now, and where two items are joined more than one way and no kind is named,
  it says which ways rather than guessing - as the terminal's `unlink` does.
- **The browser can search by a word only tasks or only documents have.** A search or saved
  view naming a task type, a document type, or a status only one kind of item has - `type:bug`,
  `status:done`, `status:draft` - failed in the browser, because the kind that has no such word
  refused it and took the whole listing with it; a saved view on one failed with nothing on the
  page at all. It now lists the kind that has the word, as the terminal and the agent tools do.
- **A span with a year outside the ones capture reads is still a span.** A year before last
  year or more than fifty ahead is left as written, and in a span it cut the span in two, so
  *Trip from 5 March 2024 to 10 March 2024* hid the trip until the next 5 March instead of
  planning it. The span is read now, and the year stays in the title and is reported, as it is
  after a single date.
- **Moving a repeat from now on across a change of the clocks keeps its time.** Moving a London
  09:00 weekly from before the clocks go back to after, from now on, put every later occurrence
  an hour out - at 10:00 - and added a second one at that hour on the day it was moved to. The
  move carries the time on the clock now.

## 0.9.10 — 2026-09-26

- **`subroutine_whoami` says beforehand when a sign-out would change who the tools are.** Where
  the `subroutine` plugin's tools act with the token in its *Agent token* field, it adds a line
  saying so: Claude Code deletes that field when you sign out of Claude Code, uninstall the
  plugin or remove its marketplace, and the tools then act as whoever this machine's own
  credentials name. An agent of the project's own, from `agent create --here`, is out of reach of
  all three. It takes a plugin that passes its field under a name of its own, as current ones
  do; an older one cannot tell the field from a token set any other way, and says nothing.
- **What to check before signing out on purpose** is in
  [docs/connecting.md](docs/connecting.md#where-your-token-is-kept-and-what-removes-it), and
  the skill tells an agent what the new line means and what to offer.

## 0.9.9 — 2026-09-26

### Fixed

- **A span with a year only on its end starts no more than eleven months before it.** A start
  with no year is counted back from an end that has one, so *Trip from 3 November to 2026-10-30*
  was stored as a trip that began on 3 November 2025. Counted back further than eleven months,
  a span is now left in the title and reported, and giving the start its own year stores it. A
  weekday in front has to fall in that year too: *from Friday 2 October to Tuesday 12 October
  2027* is reported, since 2 October 2027 is a Saturday. `subroutine plan` and the agent tools
  read a start and an end the same way, so `plan 1 "2 October" --until "12 October 2027"` is ten
  days in 2027 rather than a year and ten days.

- **The agent tools read a start and an end given together as one span**, as `subroutine plan
  --until` does. Each was read on its own, counting from today, so *friday* until *monday* said
  on a Saturday was refused as finishing before it started.

- **An ISO time keeps its UTC offset.** *Workshop from 2026-10-02T09:00-05:00* was read as an
  appointment from nine until five the next morning, and the deferral and the offset were both
  lost. A time after a `T` is read with its offset. With a space in place of the `T`, the date
  is read as any other date is, so *on 2026-10-02 09:00-10:00* is an hour from nine; write the
  `T` to give an offset.

- **A start written as an ISO time keeps its time.** *Workshop on 2026-10-02T09:00* was stored
  as starting on 2 October with no time, and the time and any offset were dropped without a
  word. A deadline and a deferral always kept theirs.

- **A date that does not exist is reported rather than refusing the whole line.** *by 29
  February 2027* and *on 31 April* stopped anything being added. They now stay in the title and
  are reported, and the rest of the line is used. An ISO date that does not exist, such as
  `2026-02-30`, is still refused by name, as it is when sent on its own.

- **A line dated at the very end of the calendar is added rather than failing.** *from
  9999-12-31 by tuesday* and a few lines like it were an error from the server.

- **Two times joined by an em dash are treated as two joined by a hyphen.** Where the pair could
  not be read as a range, the em dash form set a start at the first time and left the second in
  the title without a word. It is now left whole and reported, as the hyphen's always was.

- **An item's history and the change feed say what an unlink removed.** Both said *unlinked it
  from something*, in the terminal and in the agent tools, while the journal beside them named
  the other item.

- **A loop through two relations is refused, as a loop through one always was.** *X blocks Y*
  followed by *Y precedes X* was accepted, and so were two milestones that each counted the other,
  through `includes` and a relation of a workspace's own in the same category. A loop that holds
  no work up is now called a sequence that cannot come back to where it started, not work that
  can never begin.

- **A link type cannot move into or out of the gating or counting category under its links.**
  Moving `blocks` to counting made every task that blocked something read as including work, and
  moving `includes` to gating held every milestone's work off `--ready`. While links use a relation
  such a move is now refused, saying how many; any other move still goes through.

- **Downgrading the database below 0.9.7 finds the milestone type and `includes` under any name.**
  A workspace that had renamed either made the downgrade fail on a database constraint, rather than
  complete or refuse in its own words.

- **A milestone counts only the work you can see, and says when it includes more.** Its row
  counted work in projects you cannot see - how many pieces, and how many were done - while its
  own page counted only what you could. Both now count what you can see, and add *and more you
  cannot see* where there is more, never how much. *Included done* still means all of it, seen or
  not, so finishing what you can see does not tell you the milestone is finished.

- **A project's agenda can be saved as a view.** On a project, whose page opens on its agenda,
  **Save** was refused for narrowing an agenda by a search line you never typed. The view keeps
  the project, and opening it draws that project's agenda.

- **Renaming a project no longer stops on a saved view it cannot read.** One shared view with a
  malformed search line refused every rename in its workspace without naming the view. The rename
  now names it in its question, and counts a view that names the project inside a path, such as
  `project:acme/blog` when `acme` is renamed.

- **`subroutine view run` with `--connection` reads the view on that connection.** It asked the
  connection a write goes to, and said that one could not be reached.

- **A view's name with no letter or digit in it is refused as you typed it.** Over HTTP it was a
  redirect the program could not read.

- **A shared view saying `touched_by:me` or `answers_to:me` is marked as drawing each reader their
  own work**, as one saying `assignee:me` always was.

- **A credential narrowed to some projects cannot change what a shared view says**, as it could
  already not share one.

- **A filter refused for its operator says what that field takes.** The advice written for a
  timestamp was given to every field: `ref.gte` was told to use `ref.gte`, `ref.ne` that a ref is
  stored to the microsecond, and `created_at.is` that `created_at` takes `is`. A range is now
  suggested only for a field that takes one, and `is` on a field that always has a value says so.

- **`agent create --here` works in a directory whose name a `.gitignore` line would read as a
  pattern**, such as `#notes`, `[draft]` or `!x`. The line it adds is escaped: it was a comment, a
  class or a negation, and the command refused, leaving the line behind. The command a refusal
  suggests now names the file from where you are, in a form a shell runs as printed.

- **`agent create --here` says when the plugin's tools will not follow.** It names the variable
  after the connection a write goes to, and the `subroutine` plugin reaches this machine's default
  unless its settings name another, so where the two differ the tools go on as before. It said
  they would name the agent.

- **`agent create --here` no longer leaves a new credential where git would take it, or where
  nobody has it.** The file is staged in a directory git ignores and is on the disk before it is
  renamed into place. A settings file that is not UTF-8, or holds text UTF-8 cannot, is refused
  before anything is minted, and any failure after minting shows the credential, where only a
  failure of the disk did. A settings file that is a link out of the repository is refused by
  saying where it leads.

- **A search for an item's parent answers in the agent's tools and the browser.** `parent:12`
  is asked of tasks and documents both, and each refused the other kind's number, so the search
  failed whichever kind the number named - and on a project's page read as the project having
  gone. The terminal already answered it. A number that names nothing is still refused.

- **Moving a document and revising it in one call does both.** The move put the document's
  version up, and the revision was then refused as somebody else's change - the call's own - and
  answered that nothing had changed. The browser's edit form did the same when its Parent box
  changed. A version given with such a call is now checked on the move, before anything is
  written.

- **A refusal after part of an act says what had already been done.** Several links made in one
  call, a reason given to `done`, `skip`, `plan`, `defer` or `update`, and `user create` with
  `--browser` or `--terminal` are each more than one request, and a busy database on a later one
  said *this request changed nothing* while the earlier ones stood - so a reason was lost, or a
  sign-in link made and never shown. The refusal now names what stands, and the command that
  finishes the rest.

- **`user create --json` with `--browser` or `--terminal` is refused before anything is made.**
  It printed the account alone, so the sign-in link or credential it had just made was live and
  had been shown to nobody. `--json` goes with neither now: a secret is shown once, to a person,
  and not to a script.

- **The `subroutine` plugin passes its token field under a name of its own,
  `SUBROUTINE_PLUGIN_TOKEN`.** The field travelled as `SUBROUTINE_TOKEN`, which is also the
  variable you may export in a shell for your default connection. An editor that left an empty
  field's variable unset, rather than set and empty, would have let a token you exported be
  taken for the field and sent to whichever instance the plugin names, and the tools could not
  have said that the field had emptied. With this release and a refreshed plugin, neither can
  happen. The plugin passes the field as `SUBROUTINE_TOKEN` as well, so an older program goes on
  reading it.

- **An appointment inside one day names that day once**: *Mon 4 Oct, 14:00 to 15:00*, where the
  terminal and the browser said *Mon 4 Oct at 14:00 to Mon 4 Oct at 15:00*. A span across
  midnight still names both days, because there the second day is the news.

- **An event can be given an end in the browser.** The form has *Until* beside *Starts*, so an
  appointment from 11:00 to 13:00 is written there as it is at the terminal, and an end given a
  time and no day ends on the day it starts. The item page shows a span as one fact. *Due* was
  the only other date on the form, and an event refuses a deadline - which now says to set
  *until* to when it is over, where it said only to give it a start.

- **A time range written after its day is read.** *Meeting tomorrow from 11:00 to 13:00* and
  *Standup on monday from 9am to 5pm* file appointments, where the first stayed in the title
  and the second was planned for the whole of Monday with *from 9am to 5pm* left in it. *from*
  reads two times only beside a day, so *Move the meeting from 2pm to 3pm* stays as written.

- **`subroutine_whoami` offers `agent create --here` only where it can work**: in Claude Code,
  through the `subroutine` plugin. `--here` writes Claude Code's own settings, so an agent in
  any other MCP client, configured with an address and a token, was sent to a command that could
  not reach it. It is told instead to have a credential made with `agent create` and handed
  over, which works for any client.

## 0.9.8 — 2026-09-25

### Added

- **A workspace can send what happens in it to music software, over OSC** - a short message each
  time an item is filed, finished or commented on, or a milestone closed, which software such as
  Subsequence can answer with a sound. Most people will never need it: nothing is sent until a
  workspace's administrator says where to send, in the last section of the workspace's settings
  page. Every event goes as it happens and nothing waits for it, titles go only if you turn them
  on, and nothing goes from a private project. [docs/osc.md](docs/osc.md) has the addresses and
  what each message carries.

## 0.9.7 — 2026-09-25

> **This release changes the database schema**, to `58c81c09d101`.
>
> Install it, then run `subroutine db upgrade`. That reports both versions, takes a
> verified backup, migrates and checks the result - in that order. Stop the service
> first if you are running one; expect it to be down for the length of the migration.

### Added

- **Every workspace is given a milestone type and two new links**: `includes`, for what counts
  toward a milestone, and `precedes`, for an order that holds nothing up - *Precedes* at one
  end, *Follows* at the other. A workspace that already has a type or a link under one of
  those names keeps its own.

- **A milestone is never offered as work**, whether or not anything is in it yet: `--ready`
  and an agent's next work leave it out. The agenda shows one by its date - under *Today*,
  *Overdue* or the look-ahead, where a missed one is late - and never under *Next*, nor as work
  somebody else is holding up, and the terminal's closing tip never suggests ticking one off.
  One with no date is counted on the line that says what the day is not showing.
  `undated_milestones_total` is new on the agenda response and is optional, so an older client
  is unaffected.

- **A milestone counts what it includes**: an `includes` link from the milestone to its work,
  as in `subroutine link 12 includes 43`. Its `show` reads *Links (3 of 5 included done)* on
  the terminal, in the browser and to an agent, and `show --tree` walks what it includes and
  what that waits for. Its row on every listing says *3 of 5 included done* too, and
  *included done* once all of it is, so a roadmap reads down a list; completing it stays
  yours. Only a milestone includes, and it includes only tasks - another milestone among
  them, so a phase can sit inside a roadmap. A loop of them is refused, and so is retyping a
  milestone that includes work. `included_done`, `included_count` and `included_done_count`
  are new on a task and are optional, so an older client is unaffected.

- **`subroutine explain milestones` says how milestones work**: features, milestones, and the
  difference between `includes`, `blocks` and `precedes`. The `link` help's example is
  `includes` now, where it used to teach a roadmap as things blocking one item. The plugin's
  skill teaches the same, from this plugin update on.

- **`subroutine agent create <name> --here` gives one project's Claude Code sessions an agent of
  their own, in one command.** Run in the project's directory, it writes the credential into
  `.claude/settings.local.json` under the variable for your connection, makes the repository
  ignore that file - adding the line to `.gitignore` if it needs one - and prints nothing
  secret, so your agent can run it for you without ever seeing the credential. If it could not
  finish, it refuses before a credential is made, leaving at most the line it added to
  `.gitignore`, and if the settings file cannot be written afterwards it shows you the credential
  rather than lose it. Reload the window straight afterwards: a session
  already open may act as the new agent in its shell before its tools catch up. **With
  `subroutine-remote` it names the shell only**: that plugin's tools present the one token it
  was given, in every project. `agent create` and `subroutine_whoami` both say so, and name the
  two `claude plugin ... --scope local` commands that switch one project to the `subroutine`
  plugin, whose tools take the agent too. [A different agent in each
  project](docs/connecting.md#a-different-agent-in-each-project) is built around it now.

- **Your agent offers it.** An agent that finds itself working as you in a project offers to
  give the project an agent of its own, and `subroutine_whoami` names the command. The offer is
  in the plugin's skill, so refresh the plugin to get it: `claude plugin marketplace update
  subroutine`, then `claude plugin update subroutine@subroutine`.

- **The `subroutine` plugin's tools say so when its token field has been emptied**, rather than
  going on as somebody else without a word. Claude Code empties that field when you sign out of
  Claude Code, uninstall the plugin or remove its marketplace. The next time the tools start,
  `subroutine_whoami` and the answer to their first write say who they act as now, and how to
  put the token back. A field that was always empty is never mentioned.

### Changed

- **SQLAlchemy stays on 2.0 for now.** Version 2.1 came out on 24 September and Subroutine is not
  yet tested against it, so this release asks for a version below 2.1. An installation made since
  then, which will have 2.1, is moved back to 2.0 when you upgrade.

- **`agent create` says whom the new agent answers to**, which is whoever ran it. When that is
  another agent - your own, giving a project its agent - it also prints the one command that
  makes you the parent instead, `subroutine user transfer <name> --to <you>`, which only a
  person can run. The plugin's skill says the same, and that mentioning the feature to your
  agent is not a yes.

- **`agent create` without a hand-over names the variable to put its credential under**, for a
  project on the machine it ran on, rather than leaving you to work it out. A name that is not
  your connection's is ignored without a word.

- **Every page that takes a token says where it is kept and what removes it.** A token typed
  into a Claude Code plugin's field is kept by Claude Code, which deletes it when you sign out of
  Claude Code, uninstall the plugin or remove its marketplace; updating the plugin keeps it.
  [Where your token is kept](docs/connecting.md#where-your-token-is-kept-and-what-removes-it)
  compares the seven places a token can live, and the plugins' own fields and
  `subroutine explain connecting` say the same. `subroutine-remote`'s field no longer tells you
  to ask for a new token when one is refused: enter it again first.

- **Nothing the program prints carries an em dash.** Command output, help, refusals, the API's
  route and schema descriptions and the agent tools' descriptions use a spaced hyphen, and an
  empty cell in a compact listing - no due date, no priority, a workspace with no timezone - is
  a hyphen.

- **Subroutine's mark is Lucide's *waypoints***, in the browser's tab, on a home screen and
  beside the name at the top of every page, where it was *kanban*: points joined up, rather
  than a board.

- **`view run` no longer offers `--merged` and `--strict`**, which did nothing for a view: it runs
  on the one connection it was saved on. Both are still accepted, so a script that passes either
  goes on working.

- **The journal is a tab beside Agenda, List and Board** in the browser, on a workspace's pages
  and on the journal itself, which now draws those tabs and the search too, so you can go from
  a workspace's journal straight to its list or board. Choosing another workspace there opens
  that workspace's journal rather than its agenda. An item's button reads *Item journal*.

### Fixed

- **An instance says so when a request carries no token**, rather than telling you your token may
  be mistyped, revoked or expired. `subroutine-remote` sends an empty one once Claude Code has
  emptied its token field - which signing out of Claude Code, uninstalling the plugin and
  removing its marketplace all do - and the refusal now names that field and says to enter the
  token again with `/plugin`.

- **A refusal says what to do straight after what went wrong.** Claude Code shows the first 500
  characters of a refusal from an HTTP plugin, and the hint came last, so it was cut off. It now
  follows the detail.

- **Saving a token or a setting can no longer leave `credentials.toml` or `config.toml` empty.**
  Both were cut to nothing and then written, so a full disk or a killed process part way
  through lost what they held. Each is now written beside the old file and renamed over it, so
  you find the old file or the new one, whole. One you keep elsewhere and link into place stays
  linked.

- **The `subroutine` plugin's token field is used whichever instance the plugin names.** Pointed
  at a connection other than this machine's default, the plugin's token was skipped, and its
  tools acted as whoever `credentials.toml` held for that connection - usually you. A token you
  export in a shell still goes only to your default connection. **If you pointed the plugin at
  another instance and left a token for your default one in its field**, that token is now sent
  to the instance the plugin names, which refuses it: put that instance's token in the field, or
  empty it.

- **A date written with its year is read in that year.** *by 31 March 2028* was due on 31 March
  2027, the next one, with `2028` left in the title, and a start, a span and a date typed at the
  command line did the same. The year is now read with the date it follows - `14 March 2028` or
  `March 14, 2028` - and a year written once at the end of a span is both days', so *from 2
  October to 12 October 2027* is in 2027. A written date with no year is still the next one.
  Four digits after a date count as its year from last year to fifty years ahead; anything else,
  such as a time written `0930` or *1500 chairs*, stays in the title and is reported.

- **A range with am or pm on its start alone ends when you meant.** *Meet on friday at 9am-5:30*
  was stored as ending at 5:30 the next morning, and *Party on friday at 11pm until 12:30* at noon
  the next day. An end written without am or pm is now the first time after the start that a
  clock shows it - half past five in the afternoon, and half past midnight - so *9am-9:00* runs
  from nine to nine, and no range read this way is longer than twelve hours. An end on the 24-hour
  clock, such as `05:30`, is read as written.

- **After you add something in the browser, the note saying so links to it.** It named the
  new item's number and title in plain text, so going to it meant finding it in the list. The
  number and title now open it.

- **Moving to another page in the browser closes the add form's *More*.** Opened once, its
  extra fields stayed open on every page after, still writing a document if you had chosen one.
  A new page now starts with the box alone. Switching the view or narrowing the list where you
  are keeps it as you left it.

- **Moving to another item in the browser closes an edit form left open.** It used to follow
  you to the next item with what you had typed still in it, and **Save** then wrote that onto
  the item now showing. A new page draws the form closed, and what was typed and not saved is
  dropped, as a reload drops it.

- **Moving to another item in the browser can no longer bring back the one you left.** A
  background read of it still under way when you moved could land after the new item had been
  drawn, and put the old one back on screen under the new item's address, where **Save** and
  every other control acted on it.

- **When a list stops at its limit, the command it suggests keeps everything you narrowed it
  by.** It repeated only `--order`, `--project` and `--deferred`, so following it after
  `--type`, `--status`, `--filter` or any other narrowing listed open work of every kind, and a
  saved view's suggestion ran `list` rather than the view. It now repeats the command as you
  typed it, with a larger limit, and last on its line without quotes around it, so it can be
  pasted as it stands.

- **A token set with a space or a line break at either end is read without it, and a token that
  cannot be sent is never quoted back.** It was sent as it was set, refused, and quoted whole into
  an error that blamed the network - the secret, in the text an agent reads. A connection's own
  token variable holding only spaces is now refused by name, rather than skipped for whatever
  else this machine holds.

- **A hyphen with nothing piped in is refused, rather than read as nothing.** `--description -`
  and `--because -` read an empty pipe as empty text, so in a shell with no terminal - which is
  where an agent works - a project's or a workspace's description was cleared, a reason was
  dropped, and `skip` let the occurrence go before refusing. Each is refused now, before
  anything is written.

## 0.9.0 — 2026-09-22

**0.9.0 is the release candidate for the first ready version of Subroutine.** Everything
planned for it is in.

> **If you use the `subroutine` plugin in Claude Code, it stays on 0.8.x until you refresh
> it.** It runs the version its manifest names and never moves to a new minor on its own. Run
> `claude plugin marketplace update subroutine`, then `claude plugin update
> subroutine@subroutine`, and start a new session. `subroutine-remote` takes its tools from
> your server, so it follows whatever version the server runs.

> **This release changes the database schema**, to `cfeea5d4dd35`.
>
> Install it, then run `subroutine db upgrade`. That reports both versions, takes a
> verified backup, migrates and checks the result — in that order. Stop the service
> first if you are running one; expect it to be down for the length of the migration.

### Fixed

- **An appointment with a deadline beside it is filed rather than refused.** *Workshop from
  Monday 9am to 5pm by friday* stopped the whole capture - `subroutine add` failed, and the
  API, the agent tools and the browser's capture box answered with an internal error - from
  the release that learned to read an appointment's two ends. The deadline is counted from
  the appointment's day now, as it is from any other start.

- **A range of times is read the way it is written, or not at all.** 0.8.29 began reading two
  times as an appointment and read three kinds of line wrongly without saying so. *Dinner on
  friday at 7:30-9:30pm* was stored as 07:30 to 21:30; a range beside a defer made an
  appointment today; and a range in the middle of a sentence was read as one because a date
  came later in the line. A meridiem written once now counts at both ends where it fits. A
  range whose end reads earlier than its start, with nothing on the line to say which clock
  it is - *12:30-1:30* - stays in the title and is reported, as every range was before. And a
  time counts as written beside a date only when nothing stands between them.

- **Two ISO spellings are read as the words are, and the calendar's edges no longer break
  capture.** *from 2026-10-01 by friday* is due on the Friday after the first rather than the
  one before it. *from 2026-10-02T09:00 to 17:00* is an appointment, where it was a hidden
  defer with *to 17:00* left in its title. A span in the first or last years the calendar
  holds is read, where it was an internal error.

- **A search narrowed to a project finds it in whichever workspace holds it.** On an
  instance with two workspaces, `subroutine search "project:web"` put the question to both,
  the one without `web` refused, and its refusal threw away the rows the other returned -
  so the search said nothing matched. `subroutine list --project web` had worked for a long
  time; the tolerance was keyed on the flag rather than on the project. The same was true of
  `parent:12` when item 12 is a task and the documents were asked too. A project that is in
  no workspace at all is still refused by name.

- **A name of `.` or `..` is refused rather than sent over HTTP.** From a terminal on a
  served instance, `subroutine user remove ..` removed the **whole workspace** and said a
  member had left, because an address reads `..` as the level above; `project unshare web ..`
  reached the project the same way. Both are refused before anything is sent now, and a
  username or a tag cannot be `.` or `..`, so nothing is ever called one. The workspace went
  to the trash, not away, so anything removed this way can be restored.

- **Whose timezone an agent's days follow is named correctly.** `whoami`, the agent tools and
  `subroutine user timezone` named an agent's account parent whenever it had one, whether or
  not that account had set a zone - so an agent whose days came from further up, or from the
  workspace or the instance, was told the wrong account. They name the account that set it
  now, or say that nobody has. `/v1/me` publishes it as `reader_timezone_set_by`.

- **A refused credential in the browser says why.** Issuing or revoking one on the People page
  and being refused drew an empty banner, because the notice was handed the error rather than
  its words.

- **A username cannot be `set`, `unset` or `me`.** A search reads each of them as something
  other than a person - *assigned to anybody*, *to nobody*, and *to whoever is asking* - so an
  account called one could not be found by it, and a board drew a person called *unset* under
  **Nobody**.

- **`-` reads what is piped everywhere a command takes words.** `subroutine comment 42 -`
  stored a single hyphen and reported the comment as noted, where `doc create`, `doc edit`,
  `add` and `update` read the pipe. `--description` on `project create`, `project update`,
  `workspace create` and `workspace update` did the same, and so did `--because` on `done`,
  `skip`, `plan`, `defer` and `update`. All of them read the pipe now, and a `-` with nothing
  piped is refused rather than stored.

- **A link no longer reads as the item being created.** A link is a row of its own, so the
  event's action is `created` - and the journal, the change feed at a terminal and the journal
  in the agent tools each printed that bare action. A linked item appeared **twice, at the same
  second, by the same person**, with nothing saying which line was the link, and the obvious
  inference is that something was filed twice. All three now say a link was made and name the
  item at the far end and the kind of link, which is what the browser has said since it was
  built. **Undoing a link says so as well**, where it used to say `deleted` beside an item that
  still exists.

- **The capture shorthand's `!3` can be typed the way the help shows it.** In an interactive
  bash or zsh a `!` starts a reference to an earlier command, and double quotes do not stop it
  - so `subroutine add "Call the dentist before Sunday !3 ~15m #health"`, which is what
  `subroutine explain capture` offered as its one worked example, was either refused as
  `event not found` or had an earlier command's text pasted into the title with nothing said.
  The task was created either way, so nothing looked wrong. Every example this program prints
  is single-quoted where it carries a `!`, and `explain capture` says why.

- **An agent's tool call no longer waits five seconds on itself.** Reaching an instance over
  the stdio MCP server runs the instance *in process*, and each tool call opened a second
  database session while the request still held its own - two connections, and on SQLite one
  waits the other out. It surfaced as `database is locked` after exactly five seconds, from a
  single process with nothing else running, and it needed only one call to one server. The
  request now holds nothing while the tool works.

- **A credential used only for reading is recorded as used.** Resolving a credential writes
  when it was last used, and the command line and the stdio MCP server wrote that into the
  transaction doing the work and then threw it away - so a token in daily read-only use read
  as *never used*, which is exactly the evidence somebody acts on when deciding whether to
  revoke one. The served API has committed it separately since 0.6; now both do. **It also
  held a write lock for the whole of every read** in order to record a timestamp, which on
  SQLite makes every command a writer whatever it is called.

### Removed

- **`/v1/meta` no longer publishes `sortable` and `selectable`.** They were renamed `order`
  and `fields` in 0.8.1, both spellings were published since, and 0.8.1's notes said the old
  pair would go in 0.9.0. A client from 0.8.1 on reads the new names already. A client from
  this release reads only the new names, so it reads a 0.8.0 instance as offering nothing to
  order or select by: upgrade that instance first.

### Added

- **A search line can narrow by status category, so the board a team asks for first can be
  saved.** `status_category:in_progress` - and `done`, `todo` or `cancelled`, or a document's
  `draft`, `current`, `superseded` and `archived` - compiles like any other term now: in the
  search box, on the command line, and inside a saved view. A saved view's narrowing **is** a
  search line, so until now *what the team has in progress* was the one view that could not be
  kept. The words are the product's rather than your workspace's, so a status you renamed still
  answers to the category it belongs to; a word that is no category at all is refused by
  listing the four that are; and asking for a finished category reaches finished work without
  also saying `include_completed`, exactly as the older spellings do.

- **A view can be saved under a name, and shared with the people you work with.** A saved
  view is a *query* and an *arrangement*: one search line for what is narrowed, written the
  way you would type it into a search box, and a few named fields for how it is drawn - as an
  agenda, a list or a board, in this order, grouped on this axis. `GET`, `POST`, `PATCH` and
  `DELETE` on `/v1/views`, addressed by the name you gave it rather than by a number, because
  a view exists to be typed, sent and clicked. **A view is yours by default and shared on
  purpose**, so nobody's half-finished experiment appears in everybody's list; only the person
  who saved one can change it, and sharing publishes a view rather than handing it over. Names
  are one per workspace so that a link you send somebody draws what you were looking at.
- **A view can be saved and reapplied from the browser**, under the place it belongs to. What
  is showing becomes a search line and an arrangement: the chips you set - a tag, a person,
  an importance, who somebody answers to - are written as terms, and the two a search line
  cannot carry are **named before you save rather than dropped quietly**. Coming back to one
  **expands it into the address** rather than replacing it with a name, so what you send a
  colleague is still the thing you were looking at, you can see what you are looking at, and
  you can take one part away.
- **A saved view can be run and managed from a terminal.** `subroutine view` lists what you
  saved and what the workspace shared with you; `subroutine view run <name>` draws the work
  it selects; `save`, `edit` and `forget` are the rest of it. **A terminal honours what a view
  narrows to and draws a list**, so a view saved as a board, or grouped by a field, says which
  part it is not drawing on the line above the results rather than quietly coming back as
  something else - and that line goes to standard error, so `--json` and a pipe are unchanged.
  An `--order` you ask for now beats the one the view saved. Writing nothing after `--q`,
  `--order` or `--group-by` clears that part, which is a different instruction from leaving
  the flag off. `subroutine explain views` is the page.
- **A busy database says so, and says to try again.** New error code `database_busy`. SQLite
  allows one writer at a time, so a second connection writing at that moment is ordinary and
  clears by itself - but it arrived as `service_unavailable`, reading *"<connection> could not
  be read: database is locked"* under advice to check `database_url`. That named a cause
  nobody had established, about what was usually a *write*, and gave an agent nothing it could
  act on. It now reads *"The database was busy: another connection was writing to it"*, with the
  remedy, and **on both transports**: a served instance reported the same condition as an
  internal error blaming itself. **It claims no configured bound** - SQLite does not always
  consult its busy timeout before reporting this - and the command line says how long its
  attempt actually took, because whether a refusal came back at once or after a full timeout
  is the difference between two unrelated causes. Where one command makes two changes and the
  second meets a busy database, it says which went through.

### Security

- **An instance served over HTTPS reads only `__Host-subroutine_session`.** 0.8.29 read the old
  name beside it so that a browser signed in before the change stayed signed in - and so did a
  cookie a page on a neighbouring subdomain had written under the old name, which then reached
  a browser that had never signed in there, or had just signed out, and was handed back under
  the protected name. Nothing can tell the two apart, so the old name is not read. **A browser
  that signed in before 0.8.29 and has not opened the instance since will be asked to sign in
  once.** An instance on loopback or plain HTTP is unchanged.

## 0.8.29 — 2026-09-21

### Added

- **A board can be arranged by who the work is assigned to.** `?view=board&group_by=assignee`
  in the browser, `group_by=assignee` on `GET /v1/tasks`. There is a column for each person
  holding work in what you are looking at, and one headed *Nobody* for what nobody has been
  given - which is drawn even when it is empty, because *nothing here is unassigned* is worth
  being able to see. Columns follow the work rather than the roster, so a large team does not
  produce a board of forty columns, and a person holding nothing here has no column. Dragging
  is offered only on the status board, where a drop means something.
- **A parent says what the work beneath it adds up to.** `subroutine show` on a milestone,
  and its page in the browser, now carry a line like `12h beneath this, over 9 of 14` under
  the sub-task list - the whole subtree rather than just the children, so a middle layer's
  own estimate is not lost. **It says what it could add up**: most backlogs have rows with no
  estimate, and a bare total over those would report part of the work as if it were all of
  it, so the coverage travels with the number. A parent whose work is entirely unsized says
  so rather than reporting nothing. `GET /v1/tasks/{ref}` gains `beneath`; a listing does
  not carry it.
- **Whoever picks up a leaf task is shown what governs the milestone above it.** *Read
  first* used to name a decision or a specification only on the item somebody had linked it
  to, which is usually the parent - so the person reading the milestone, who often wrote it,
  got the reading list, and the person actually doing the work got nothing and had to notice
  `part of #7` and take another hop. A task or a document now inherits what binds anything it
  is filed under, nearest first, each rule said once and labelled with the item it came from
  so you can go and read the reasoning. Nothing changes on an item whose rules are its own.
  In the terminal, in the browser, on the agent tools and at
  `GET /v1/tasks/{ref}/governing`, which gains an `inherited_from`.
- **An agent can set a deadline.** `subroutine_update` takes `due` - a date, a date and
  time, or `''` to clear it - so an agent correcting one stays in its own name. Before this
  there was no argument for a deadline on the curated tools, and an agent that met a wrong one
  reached for a terminal instead, where the correction was recorded as whoever's credential
  that terminal holds.
- **A captured line reads an appointment's two ends.** *Dentist on Monday at 2pm til 3pm*
  files a start at two and an end at three, where the end used to stay in the title. Write
  them as `at 2pm-3pm`, `at 9am to 5pm`, `from Monday 9am til 5pm` or on the 24-hour clock,
  after a day the line names or after `at` for today, and an end earlier than its start is the
  next morning -
  so *Party on Friday at 9pm til 1am* ends on Saturday. Two times in prose are still left
  alone, so *Email Bob re: 3pm* is untouched; a span whose two days each carry a time is
  still held back and says so.

### Changed

- **The README is rewritten around what Subroutine makes possible, and is half its former
  length.** It opens with the thing that was hardest to find before: install it, tell your
  coding agent *"we use Subroutine now"*, and that sentence is the setup - the skill configures
  the project, marks the checkout and writes a pointer into whichever file your agent reads at
  startup, without interviewing you. Then what that makes possible, a standing instruction an
  agent can work from unattended, and why an agent picks the API up unaided. What was reference
  is still here, below a divider, and the guide at `https://subsystem.co/subroutine/` carries
  the walk-throughs.
- **The one-line description is now *"A self-hosted, agent-native task and decision tracker for
  people and coding agents working on complex projects"***, on every surface that carries one.
  The old line said *task management*, which promised a to-do list - where a decision and a
  task are the same kind of item here, sharing one numbering. Nothing about the software
  changes; a search result and a plugin listing now describe it correctly.
- **An agent that has not said which timezone it is in reads days in its account
  parent's**, rather than in the workspace's. Nobody could set a zone for an agent they
  made, since an account's zone is its own to say, so a time an agent wrote for somebody -
  *by Friday 16:30* - could be stored an hour or more from the one they both meant. An agent
  that works somewhere else can still say so with `subroutine user timezone`.
- **A time the agent tools print says which timezone it is in**, as
  `2026-12-01T11:00 Europe/London`. The value was always right and never said what it was
  right in, so an agent in another zone read it as its own and corrected a deadline that was
  not wrong. A whole day is unchanged: there is no o'clock to be wrong about.
- **`subroutine_whoami` says how an agent gets a name of its own**, where the agent tools
  are working on a person's credential: what they write is recorded as that person's, and
  `subroutine agent create` makes the account.

### Fixed

- **Claiming a finished item is refused.** It took a lease that finishing had just given
  back, so the item said somebody was holding work nobody could start. `subroutine claim`
  now answers *Already done*, as `subroutine start` does, and the agent tools and the API
  say it is finished and how to open it again.
- **The journal no longer shows a repeat's hidden twin.** Giving an item a repeat makes a
  second row to hold the rule, which no list shows - and the journal printed *created #2 Water
  the plants* directly above the change that made it, so one act read as two and the second
  named an item you could not find. The change itself is still there, against the item you can
  see; the series' own history is still on its own page; and `/v1/changes`, the feed a client
  polls, is untouched.
- **A deadline written beside a defer is counted from it.** *Chase the invoice from 15
  September by 30 September*, written on the 17th, filed something hidden until next
  September that went overdue a fortnight later, and said nothing; *from sunday by friday*
  was due before it could be seen at all. Each date was read from today on its own. A
  deadline that would fall before the day an item appears is now read again from that day, as
  one beside a start already was - and a deadline you wrote as a fixed date is left exactly
  where you put it, because overdue work you have deferred is ordinary.
- **A time written beside a date stays on that date.** In a captured line with a start and a
  deadline, a time always went onto the deadline, whichever date it was written beside:
  *Dentist on monday at 2pm by friday* made an all-day start on Monday and a deadline at
  2pm, and the confirmation printed both, so it read as right. A time now goes on the date
  it follows, or the one it comes before, and one beside no date is read as it was.
- **`subroutine_whoami` says which timezone an agent's days are read in**, and names its
  account parent when that is where the zone comes from. It named one only when it
  differed from the machine's, and the agent tools see no machine wherever they run on the
  server, so an agent was never told.
- **A new workspace follows the instance's timezone** unless you give it one. Every way of
  making a workspace stored UTC instead - `init` stored the machine's - so changing the
  instance's zone never reached one, although `subroutine workspace create --help` said it
  would. Workspaces you already have keep the zone they hold: `subroutine workspace update
  <name> --timezone ''` makes one follow the instance.
- **`subroutine mcp --help` says which connection it uses.** `--connection` defaults to the
  one `subroutine connections` marks default, not the one in use, and the help said the
  opposite - so somebody who ran `subroutine use work` expecting their agent to follow got
  their own database.
- **The local plugin's Agent token setting recommends `subroutine agent create <name>
  --store`**, as its skill and `agent create --help` do. It still said to set
  `SUBROUTINE_TOKEN_<CONNECTION>` where your editor starts, which the skill tells an agent
  never to offer. Its Workspace setting now asks what your credential reaches, rather than
  how many workspaces the instance holds.
- **A listing that refuses a status or a type names the ones there are**, as `subroutine
  update` does. A read that spans your connections printed a refusal's first line alone, so
  `subroutine list --status waiting` said there was no such status and never which there are.

### Security

- **An instance served over HTTPS calls its session cookie `__Host-subroutine_session`**, and
  a browser refuses to store a cookie of that name from anywhere that sets a `Domain`. Where
  instances share a domain - `acme.example.com` and `beta.example.com` - a page on one could
  otherwise write a session cookie for `example.com`, which the browser then sent to every
  other instance, under the same name and impossible to tell from the reader's own. It takes
  a script running on one of those pages first, so this narrows what such a script could
  reach rather than closing a hole. **You stay signed in**: both names are read, and the
  next request your browser makes hands your session back under the new one. An instance on
  loopback or plain HTTP keeps the old name, because the prefix only works with `Secure`.

## 0.8.27 — 2026-09-19

### Changed

- **Subroutine wears its own mark.** The browser's tab, the icon beside the name at the top
  left, and an installed app all draw the icon chosen for Subroutine in the branding set the
  other products take theirs from. The mark it replaces was temporary.

- **Headings and the product's name are set in Lexend**, the font the branding names.

- **An item's title is set in Lexend wherever you see it** - in a list, an agenda, a board
  and the journal, not only on the item's own page. It was the heading font in one place
  and the reading font in the others, so the same words changed shape when you clicked
  them. In a list it is set a step lighter than on the item's own page, so a column of
  titles reads as a list rather than as a stack of headings.

- **Reading text is set in Inter and code in JetBrains Mono**, beside Lexend for headings.
  The text is set a little lighter than a sans usually is, and bold with it, so a paragraph
  reads evenly and a heading above it stands clear rather than competing with it. Code, the
  item number on every row and a token's prefix share the one monospaced face, where `l`,
  `I` and `1` are drawn distinctly.

  All nine faces are served by the instance itself - about 180 KB, fetched once and then
  cached - so a browser still asks for nothing from anywhere else, which is what makes the app
  work behind a VPN.

- **A journal says what has happened**, where it used to say what was *done* - a word this
  product spends on finished work, so the line read as a list of completed tasks rather
  than of everything that went on. It no longer explains that you are seeing what your
  account may see either; where that genuinely matters, which is a workspace you cannot
  read and a journal with nothing in it, it is still said.

- **Giving up a claim reads as *released the claim*** - in the journal, an item's history and
  the change feed, at a terminal, in the browser and in the agent tools - rather than
  *released it*, which reads as a release of code to anybody who writes any. Taking one still
  reads as *claimed it*, and the two commands are still `claim` and `release`.

- **The line between rows in the browser is a little clearer**, in both themes and most
  visibly in dark: the divider in a list, an agenda and the journal went from 1.25:1 to
  1.38:1 against the row behind it in light, and from 1.23:1 to 1.40:1 in dark. Every other
  hairline - a card's edge, the rules between an item's sections - moves with it, since they
  are one colour. Asking your system for more contrast still gets much more.

- **`show` on a well-connected item prints the latest 20 things that refer to it**, at the
  command line and in the agent tools, with the heading counting every one - *Referred to by
  (91, showing the latest 20)* - and a way to read the rest: `subroutine show 42 --json`, or
  the route to call from the agent tools. The links its writing suggests are offered only
  when there are 10 or fewer; above that the heading counts them and says where they are.
  Most items are unaffected: half have 5 references or fewer and 1 suggestion or none.

- **A change reads in plain words on every surface.** `subroutine journal`, `show --history`,
  `subroutine changes`, the agent tools and the browser's journal name what changed as status,
  project, workspace, assignee, deadline, starts, deferred until, repeats, time estimate and
  so on, rather than phrases like *how it is going*. A line reads *deadline: never to Fri 18
  Sep*: a date as a date in the item's own timezone, with its time only when one is set, a
  duration with its unit, *never* or *nobody* for an empty side, a status or a type by the
  label its row shows, and a status, type or project in quotes. Marking something done
  is one line, and a repeat names its rule rather
  than a number. In `/v1/journal` each change gains `empty`, `quoted` and `dated`, and a date
  is sent as `2026-09-18` or `2026-09-18T17:00`.

- **Text in the browser is two pixels larger at every size.** Titles and written text are
  17px, and what sits beside them - dates, numbers, filters and buttons - is 15px, so a page
  reads at the size of the sites around it without zooming. Headings moved with it and keep
  their order.

- **`/v1/journal` answers its latest entries newest first**, as its description always said. It
  answered them in the order they happened, so a caller reading the first entry as the latest
  got the oldest of the page. `oldest=true` still reads a period's first entries forwards.
  `subroutine journal` and the agent tools still print a period in the order it happened;
  `subroutine journal --json` follows the answer.

- **The journal no longer carries whole texts.** A comment is its opening, on one line - at
  most 140 characters, ending at a word unless that would keep fewer than a third of them -
  and `said_truncated` says whether there is more, which the item's comments still have. A
  change to a title, a description or a document's body says that it changed, with nothing
  before or after - the item's row shows its title now. `/v1/journal`, `subroutine journal`
  and the agent tools all read this way, and `/v1/changes` and an item's history still carry
  every text whole. Most of what the journal sent was documents rewritten, so a page of it is
  a small fraction of the size.

- **An agenda's *Waiting on somebody else* treats your own agents as yours, and holds the
  questions you are waiting on.** Work held up only by something your own agent has was
  listed as waiting on somebody else, though moving it along is yours to do; it now sits
  wherever its dates put it. And a task you set to *needs input* and assigned to somebody
  else appeared on no agenda of yours at all; it now waits under that heading until they
  answer.

- **A task waiting on an answer is no longer offered as ready to anybody but the person it is
  waiting on.** Setting *needs input* parks a question for somebody; `--ready`, `?ready=true` and
  the agent tools' `ready` went on offering the task to everybody the moment nothing blocked it,
  so the next agent to ask for work picked it up and asked the question again. It is now left out
  for everybody except whoever it is assigned to or whoever holds it, for whom answering it is
  the work.

- **What an instance publishes, and the pages it ships with, no longer send a reader to the
  design document.** The route and schema descriptions in the OpenAPI document, five error
  descriptions, `docs/hosting.md` and the README cited sections of a document their reader is
  never shown, most of them by section number alone. Each explanation now stands on its own,
  and a test over what an instance serves - the OpenAPI document, the error registry, the agent
  guide, the help topics and the MCP tools - keeps citations from coming back. The design
  document is still in the repository for anybody who goes looking.

- **`subroutine workspace` on its own lists your workspaces**, as `subroutine project` lists
  projects, rather than printing help.

- **`subroutine unlink 1 blocks 2` says what it takes.** Written the way `link` is, it answered
  with a message about how many words it was given; it now names the command that works,
  `subroutine unlink 1 2 --type blocks`. `link` and `unlink --type` also say that a relation
  written with a hyphen here is the one the API and the agent tools spell with an underscore.

- **`subroutine show` says whether a recorded check ran on the tree you are standing on**:
  *the tree here* or *not the tree here* beside each one, and nothing more outside a checkout.

- **The agent skill says four things it did not**: that a project cannot be linked, so a plan's
  order lives in items; not to write a checkout marker in a directory that is not the project's
  own; to name a workspace from the first call when a credential reaches several; and to say
  where it put anything a person has to look at.

- **Something deferred says *deferred until* wherever its date is shown.** The browser said
  *Hidden until*, `subroutine show` and a listing's rows said *from*, the agenda counted what was
  *put off until later*, and an agent's rows said nothing. Every surface now uses the word the
  `defer` command, the agent tools' `defer` and `--deferred` already use. A start is described as
  *when it starts* rather than as the day you will do it, which read oddly for an event.

- **A public instance no longer starts in development mode without a secret key.** `dev_mode`
  makes a signing key up each time the instance starts, so on one with a `public_url` anybody
  paging through a listing was refused after every restart. `serve` now refuses that
  combination and says to set `secret_key`; with a key set, `dev_mode` changes nothing. **If an
  instance of yours runs this way, give it a key before upgrading**, or it will not start.

### Added

- **Subroutine can tell you when something is out of date.** With `check = true` under
  `[releases]`, an instance asks which versions have been released, at most once a day and only
  while somebody signed in is using it, and `/v1/me` publishes what it found as `releases`.
  `subroutine whoami` and the agent tools then say which of the program, the plugin and the
  instance is behind and what to type - the instance only to somebody who may administer it -
  or name the newest release. A check that fails says so without forgetting what an earlier
  one found, and nobody who cannot see the instance's notice is told instead that everything is
  current. The bare `subroutine` adds one line under the agenda while the program is behind.
  The browser shows an administrator a warning while the instance is behind, and the instance's log gets a warning naming how many releases
  behind it is and whether upgrading changes the database, and a note when a check fails. A
  development build says nothing, because it cannot tell whether it contains a release. Nothing
  asks unless you turn it on.

- **A listing can be asked for items by number.** `ref.in=42,43` on `/v1/tasks` and
  `/v1/documents` answers those items, and `ref.eq` one of them.

- **A task names who assigned it, and an agent can ask whom it answers to.** A task reports
  `assigned_by` beside `assigned_by_id`, and `subroutine show` and the agent tools say *assigned
  by @jo* wherever somebody other than the assignee made the assignment. `/v1/me` and every
  account in `/v1/users` and a workspace's members report `account_parent` - the account an
  agent was created by - and `/v1/me` reports `answers_to` as the directory does. `subroutine
  whoami` and the agent tools print *Account parent* for an agent.

- **Handing work back is taught wherever an agent reads.** When something cannot go on without
  an answer, it goes back to whoever assigned it, otherwise to the agent's account parent, and
  whoever answers gives it back to whoever asked. A question handed to you is never sent back
  unanswered, and finishing does not reassign. `subroutine explain handing-back` is new, and
  the agent guide and the plugins' skill say the same.

- **The journal in the browser.** A workspace's journal is at `/<workspace>/-/journal`, linked
  from the workspace's heading, and one item's at `/<workspace>/<number>/-/journal`, linked
  from the item. Each shows the latest hundred entries a day at a time, drawn as the list
  draws its rows - the project's colour, the status and the marks - with a line under each
  item for every thing that happened to it: when, who, what, how a comment opens, and the way
  it came in. Lines that say the same thing are said once with how many times, and links made
  together are one line naming every item. *Older* reaches further back. It
  picks up new entries as they happen, at the pace the rest of the page does. Everybody in a
  workspace can open its journal and sees only what they could see anyway. The `-` keeps a
  page's address apart from any project's.

- **One item's journal.** `GET /v1/tasks/{ref}/journal` and `GET /v1/documents/{ref}/journal`
  read what happened to that item the way `/v1/journal` reads a period - who did each thing,
  what a change moved between, and how a comment opens - newest first, a page at a time.
  `/events` beside them still has every change whole.

- **A journal entry says what kind of item it is about, where that item is filed, and which
  way the change came in.** `/v1/journal` and `subroutine journal --json` carry `item_type`
  (`bug`, `decision`), `item_project_path` (`web/ui`) and `actor_interface` - `browser`,
  `api`, `mcp`, `feed` or `local` - beside the item's number and title. The way in is named
  and the credential used never is, since a credential's name is whatever its owner chose to
  call it.

- **A listing can be narrowed to work you handed over.** `assigned_by` names whoever
  assigned a task, and takes a name or `me` as `assignee` does: `?assigned_by.eq=me`,
  `--filter assigned_by.eq=me` at a terminal, `assigned_by:me` in a search, or the agent
  tools' `filter`. Beside `completed_at.gte` it answers what you handed over that has been
  finished since a given day - `?assigned_by.eq=me&completed_at.gte=yesterday`.

- **Each project's agent can be somebody of its own.**
  [docs/connecting.md](docs/connecting.md#a-different-agent-in-each-project) shows how: an agent
  made for the project, and its credential in that project's `.claude/settings.local.json`,
  where Claude Code gives it to the agent's shell and its tools alike. Every other project on
  the machine keeps the agent it already had. `docs/hosting.md` and `agent create --help` said
  `--store` was the only way to reach both halves; both now name this as the other.

- **An agenda row says who is waiting on it.** A task that somebody else's unfinished work
  is waiting on carries a line naming that work and whoever has it - *blocks #42 @jo* -
  wherever it sits on your agenda, in the terminal, the browser and the agent tools. It
  never appears for work only you or your own agents are waiting on.

- **A captured line reads a span of whole days.** *Holiday in Dawlish from 2nd October to 12th
  October* files a start on the 2nd and an end on the 12th in one call, where it used to file a
  task hidden until the 2nd with *to 12th October* left in its title. `from 2 to 12 October`,
  `from 2 October until 12 October`, `on Monday until Wednesday`, `2-12 October` and
  `2 October - 12 October` all read the same way, and the end is worked out from the start, so
  a span never finishes before it begins. The line that confirms it names both days, and so
  does the row it lands on. A span that runs backwards, or names a day that does not exist,
  is left in the title and says which, rather than being stored or refusing the whole line.
  So is a span with times of day - *from 2 October 09:00 to 12 October 17:00* - which used to
  become a defer that hid the item until its start: only whole days are read. A bare `from`
  with nothing after its date is still a defer, and a span does not decide an item's type.

### Fixed

- **An event can no longer be given a deadline.** An event happens on its day and is never due
  or overdue, and nothing stopped one having a deadline - *Anna's birthday by 14 March* filed
  as an event, a deadline added to an event, or a task with a deadline made into one - so it
  could appear under *Overdue* and in a calendar as *Due: Anna's birthday*. Each is refused,
  saying to give it a start instead, or to clear the deadline in the same change. An event
  that already has one can still be edited, and its deadline cleared.

- **A captured line's deadline no longer comes before the start written beside it.** Each
  date was the soonest counting today, apart, so *Prepare the slides on 15 September by 30
  September* said on 17 September started in 2027 and was due in 2026, and *on sunday by
  friday* said on a Thursday was due two days before it started. A weekday or a written date
  as a deadline now counts from the start, as the end of *from ... to ...* already did. A
  deadline that names its own day - *tomorrow*, `2026-09-30` - is kept as written.

- **An item that several people revised no longer credits every revision to the last.** Its
  header read *revised 6 times by @laurence* when five of the six were somebody else's.
  It reads *revised 6 times, last by @laurence on 17 Sep* at the command line, in the
  agent tools and on the item page, and *revised once by @si* where there was one.

- **A captured line that says *now* keeps it.** *from now on* in a line was read as a defer to
  the moment it was filed, and *by now* as a deadline already past, and both lost those words
  from the title without saying so. On its own *now* is words; *from now+2h* is still a date.

- **Changing how something repeats is in its journal.** Changing the rule of something that
  already repeated, changing what it is measured from, and stopping it each recorded nothing,
  and the entry that started the repeat went on reading whatever the rule was now. Each is its
  own entry - *repeats: every Monday to every Tuesday* - written as it was at the time, and
  each moves the item's version.

- **Pressing a tag or a person on a row narrows the page.** A plain click wrote an address with
  two question marks and asked for a workspace named after the whole of it, so every tag and
  person on a list, a board, an agenda or a journal led to *There is no workspace*. Opening one
  in a new tab always worked. The page now keeps its arrangement and adds the narrowing, and
  an agenda or a journal gives way to the list.

- **A served instance writes its own log lines, at the level `--log-level` names.** Its
  warnings were written with nothing to say they were warnings, and its info lines not at
  all, because only uvicorn's own lines were configured. They now read like uvicorn's -
  `WARNING:  ...` - and follow the same setting.

- **A row's title no longer wraps a word to a line on a phone.** Below 620px wide, every
  title in the list fell into a column about 56px wide.

- **An item's history no longer names an item its reader may not see.** A link from something
  you can see to something in a private project you are not in was left out of the change feed
  and the journal, and was still in the item's own history - `/v1/tasks/{ref}/events`,
  `subroutine show --history` and the agent tools' `history` - with the private item's number
  in it. A history now leaves out exactly what the feed does.

- **The journal no longer names a private project to somebody outside it.** A task moved out
  of a private project into an open one is rightly in everybody's journal, and its entry said
  which project it came from - to members who cannot see that project, and to credentials
  narrowed away from it. What a change moved between is now named only where the reader may
  see it, and says nothing otherwise, in `subroutine journal`, `/v1/journal` and the agent
  tools alike.

- **A credential narrowed to a project below one it cannot read reaches that project by the
  address it is listed under.** `GET /v1/projects` gave such a credential `parent/child`, and
  `parent/child` answered that there was no such project, while the key alone and the id both
  worked. Nothing it could not already see becomes reachable: the parent, and anything under it
  outside the credential's scope, still answer not found.

- **Re-dating a repeating item in another zone keeps the other half of the series on its day.**
  A deadline changed *from now on* in a zone other than the one it was written in carried the
  new zone to the series' other row without moving its stored date to match, so that row
  showed a day late and a calendar feed drew the occurrence twice. Both now keep their day, and
  an occurrence re-dated on its own in a new zone stays on its slot.

- **A workspace's or a project's settings page names that place in the dropdown beside the
  wordmark**, where it said *All workspaces*, and lists that workspace's projects under it.

- **A heading written in a description, a document or a comment is larger than the text under
  it.** A `##` was drawn at the same size as its text and a `###` smaller, and in a comment
  smaller still. Headings now run from the page title's size down, each above the text, so
  section headings across the browser and an item's title are a little larger than they were.

- **`subroutine doc edit` says when text piped to it was not read.** Given `--title`, another
  field or `--body` as well as a pipe, it changes what was named, as it always has, and now says
  the piped text went unused and that `--body -` reads it. It used to answer *Revised* and drop
  the text without a word.

- **Previewing a description or a comment shows it as it will be read.** The preview drew
  headings, lists, quotations, code and tables with the browser's own defaults, so a heading
  could preview smaller than the text under it.

- **The controls above a list and a board share one row.** *Order*, *Whose work*, *Priority* and
  *Top level only* took a row each, pushing the work down the page, and the order control
  repeated the order it was on beside itself. Beside it now is only what the control cannot
  show: that ordering by importance leaves documents off the page.

- **Searching from the agent tools with a type in the line works.** `subroutine_search` and
  `subroutine_list` refused every `type:` term, including the `type:bug deploy` example the
  search tool's own description gives, because tasks and documents keep different types and the
  refusal of whichever did not have it was returned. A type, status or tag one kind keeps now
  narrows the answer to that kind, as it already did at the command line, and a word neither
  keeps is still refused by name.

- **Changing a description from the agent tools no longer repeats it back.** `subroutine_update`
  answered with the whole new description inside its confirmation, so a long edit cost its
  length twice. It now says how many characters the description holds, and names a changed title
  rather than printing it a second time.

- **Adding something from the agent tools says when it is deferred.** `subroutine_add` answered a
  line it had deferred to 2 October as an ordinary task, and the item was then hidden from every
  list for a fortnight with nothing on screen having said so. A row now says *deferred until*
  while the defer still hides the item, as the terminal's rows do.

- **A repeat's preview names the days it will fall on, wherever you are.** The *Next:* line
  under a repeat being typed read each coming date in UTC, so *every monday* typed in Los
  Angeles in the evening previewed three Tuesdays, and just after midnight in Sydney three
  Sundays. The rule stored was right; only the preview was wrong. `POST /v1/recurrence/parse`
  now says which timezone its dates were computed in, as `timezone`, and the browser reads
  each day there.

- **A `#` in the name of a workspace or project no longer acts on the part before it.** Through
  a served instance the name went out as it was typed, and a `#` cut it short, so deleting
  *spare#anything* deleted *spare*. Every name a command sends is now sent whole, and the
  instance says there is no such workspace, as one on your own machine always did.

- **`subroutine update --due friday` works, as its own help says.** A weekday or a written date
  given to `--due` was refused - *'friday' is not a date this understands* - although `update
  --help` gives `--due friday` as its example. It is read as `plan` and `defer` read one.

- **The agent skill and the agent tools give the agenda's order as it is drawn.** The skill told
  an agent that *Waiting on you* is the top of a person's agenda, and the list tool described the
  agenda as overdue first. Today leads, then Overdue, In progress and Waiting on you.

## 0.8.18 — 2026-09-14

> **This release changes the database schema**, to `c3a7f21b9d40`.
>
> Install it, then run `subroutine db upgrade`. That reports both versions, takes a
> verified backup, migrates and checks the result — in that order. Stop the service
> first if you are running one; expect it to be down for the length of the migration.

### Added

- **Find a private project nobody can see any more, and let somebody back in.** A private project
  is visible only to its members, so when the last of them left - or its only member was an
  agent whose person left - nobody could see it, and nothing could make it public or share it
  again. `subroutine instance projects` and `GET /v1/instance/unreachable-projects` list those
  projects by address, title and membership count, and nothing inside them, for an instance
  administrator, and say which of their workspaces you do not belong to; `subroutine project
  share` then lets somebody back in, recorded like any other share, once you have joined its
  workspace. A member taken out of a workspace, or hidden by a private project above, counts as
  nobody who can see it. `subroutine user deactivate` names the private projects nobody would be
  able to see before it asks, beside the agents it stops.

- **Move a task you filed in the wrong project, from an agent's tools.** `subroutine_update`
  takes `project`, as `subroutine update --project` already did. A line captured with no
  `+project` over a served instance lands in the Inbox, and until now an agent holding only the
  tools had no way to move it out again short of composing a raw API call.

- **See what else is stored for a connection, without opening the credentials file.**
  `subroutine connections` names the token each connection uses and where it came from, and now
  adds any other token stored beside it: *also stored: a person's token*. It says whether one is
  there and never what it is, and when the credentials file cannot be read it says so beside the
  token that answered, rather than calling a connection whose token comes from elsewhere
  unusable. The skill tells agents to ask this and `subroutine whoami`, and never to read a
  credential to find out what is stored.

- **See at a terminal what a project or a workspace is configured with.**

  `subroutine project settings <key>` and `subroutine workspace settings <slug>` list each
  setting with the value in force and where it came from — set there, inherited from a project
  above or from the workspace, or not set anywhere — and `--json` prints the same for a script.
  They sit beside the `update` commands that change those settings.

- **Ask what you may do in a project where your role there is not the workspace's.**

  Each workspace in `GET /v1/me` now carries `projects`: every project in it where you hold a
  role of that project's own, with the role and what it lets you do there. Everywhere else in
  the workspace, the workspace's `permissions` still apply. Nothing gives anybody a project
  role yet, so the list is empty for now — and the browser already reads it, so it will not
  offer a control you may not use in such a project.

- **This installation's name and timezone, in the browser.**

  Settings now has a page for the installation itself. Anybody signed in can see what it is
  called and which timezone it uses for people who have not set their own, and somebody who
  administers the whole installation can change either there. Everything else about the
  installation stays in its configuration file on the server, and the page says so.

- **A project's settings, in the browser.**

  A workspace's settings page now lists its projects, and each has a page of its own. It shows
  what the project is marked with and which statuses it does not offer, and says for each
  whether the project set it itself or inherits it — from a project above it or from the
  workspace, with a link to wherever it was set. Anybody who can change the project can change
  these: a value that comes from above can be overridden here, and one set here can be taken
  back, so that whatever is set above shows through again. A project can also offer every
  status even where its workspace hides some.

- **A workspace's settings, in the browser.**

  The settings page now lists every workspace you can reach beside your own account.
  A workspace's page shows each thing it can be configured with — the colour its projects are
  marked with, and the statuses it does not offer — with where the value came from and, if you
  administer the workspace, the control to change it. Colours are drawn as the swatches a row's
  edge uses. Somebody who cannot change a setting still sees what it is and why.

- **Ask what a workspace or a project is configured with, and where each value came from.**

  `GET /v1/workspaces/{slug}/settings` and `GET /v1/projects/{key}/settings` answer, for every
  setting that can be made there, what is in force, what the default is, and whether it was set
  on that workspace or project itself — or inherited, naming the project or workspace it came
  from. A colour set on a parent project reads as the parent's on each project beneath it, which
  is what a settings page needs to offer the right control: a value set here can be cleared,
  and one that comes from further up can only be overridden. Both clients read it too.

  > **`settings` is now a reserved project key.** `parent/settings` would read equally as a
  > project keyed `settings` inside `parent` and as what is in force in `parent`, and the route
  > wins. New projects cannot be keyed that way. One that already is stays listed, and can still
  > be changed at its address and read by its id, but reading it at its address answers what is
  > in force in `parent` instead - rename it. Nothing on any instance we know of uses it.

- **`/v1/meta` says what this installation can be configured with.**

  A new `settings` list names every setting, where it may be set, the kind of value it takes —
  with the choices where the set is closed, like the palette a colour is picked from — its
  default, and the permission a caller needs to change it at each level. A client can build a
  settings form from it, and decide which controls to offer, without holding its own copy of
  any of that. Today's two settings are a project's colour and the statuses it does not offer.

- **Say where you are, from the browser.**

  **Settings**, in the menu under your name, opens your own settings, and the first thing there is
  your timezone — where *today*, *tomorrow* and every date you read are worked out. Until now
  the only way to set it was `subroutine user timezone`, so somebody who never opens a
  terminal had no way to say where they were, and nobody else could say it for them.

  The page says where the zone in force comes from: one you chose holds in every workspace,
  and with none chosen each workspace's own is used inside it and the installation's
  everywhere else. **This device's zone is one press away** when it differs, and choosing
  *Not set* clears yours. Nothing new on the server — it is the same field
  `PATCH /v1/users/{username}` has always accepted.

- **An item's type is shown in your workspace's own words.**

  A listing drew the raw key — `spec` where the word is *Specification*, `dead_end` where it is
  *Dead end*. Every surface shows the label now and falls back to the key when there is not one,
  which is the same thing statuses have done since `status_label` shipped.

  The API carries it as `type_label` on tasks and documents, beside `type`. **`type` is still
  the key** — it is what a filter takes and what an agent sends back — so nothing you have
  written against the API changes.

- **Read one account, and ask who answers to somebody.**

  Two questions that previously meant fetching the whole directory and picking through it
  yourself.

  `GET /v1/users/{username}` reads a single account by name, case-insensitively. It is what a
  caller holding a username and wanting a field actually wants.

  `GET /v1/users?answers_to=<username>` lists the agents answerable to that person — directly
  or through another agent, following the chain. This is what `subroutine user deactivate` asks
  before it tells you what is about to stop, so that warning stays right however large the
  instance gets.

- **The item page says what refers to it.**

  Every title, description, body and comment you write has been indexed since the first
  release, and the terminal and the agent tools have both been able to answer *what refers to
  this* for months. The browser could not — the one surface you are most likely to be looking
  at, blind to every citation in the workspace.

  It is its own section rather than part of *Links*, because they are different claims: a link
  is something somebody asserted about two items, where a mention only records that one piece
  of writing talks about another. A mention through a comment says so, since the sentence is
  not in that item's own prose. A long list is held back behind the same *Show all* control the
  links use, and an item nothing refers to grows no heading.

- **A project listing says what each project is for.**

  `project list`, `workspace list` and the agent's `subroutine_project` all render the
  description now. It was a real field, settable, published on the view and rendered by no
  surface at all — so five of sixteen projects on one instance carried one, written in exactly
  the register somebody wants in a listing, and nothing showed it to anybody.

  The terminal cuts a summary to the line, because a tree is read at a glance and a row that
  wraps six times destroys what it is for. An agent is given it whole: a project carries no
  reference number, so nothing can read one on its own, and the listing is the only channel
  there is. A column nobody has filled in does not appear.

  `subroutine workspace create` takes `--description` too. It never did, so every workspace
  began without one and nothing asked.

### Fixed

- **A credential limited to part of a project tree was told the name of a project above it.** On
  the settings of a project it could read, a value inherited from a parent it could not read named
  that parent's title. The parent is now named by its address alone, which the credential already
  holds as the start of its own project's address.

- **An administrator outside a workspace could read and change it over a connection.** A
  superuser who was not a member could read a workspace's record and its settings, and change its
  title, description, timezone, prioritised project, settings or short name, through a served
  instance - where the same commands against the database directly refused. Each now needs
  membership, as reading anything a workspace holds already did, and an administrator outside is
  told they are not a member and how to join. Finding out which workspaces exist, listing a
  workspace's members, joining it and deleting it still need no membership.

- **A command an older instance could not answer named a parameter you never typed.** Against an
  instance one release behind, `subroutine user list` failed with *This endpoint does not accept
  'limit'*, and `user deactivate` and `user timezone` failed the same way about `answers_to` and
  about a path. A refusal like that now says first which release each side is running, keeps the
  instance's own words after that, and says to update whichever is older. Before 1.0, a newer
  program reads what an older instance answers, and is not promised that the older one accepts
  everything it sends.

- **An account whose username holds `#`, `?` or `%` was mistaken for another over a
  connection.** The username went into the address as it was typed, so `ops#1` was read as
  `ops`: `subroutine user deactivate 'ops#1'` against a served instance warned about the right
  account and then stopped `ops`, with every agent answering to them. Reading, removing and
  handing over an account had the same fault, and so did renaming or deleting a tag whose
  name holds one. Each is now sent as one part of the address.

- **A `HEAD` request was answered with the body a `GET` would send.** Every route answers
  `HEAD` as the `GET` at the same path, and that rewrite reached the server itself, so it wrote
  the whole body onto the connection - for a load balancer's `HEAD /healthz` probe too. A client
  or proxy that rightly expects no body reads those bytes as the start of the next response. A
  `HEAD` now carries the headers and length of the `GET`, and none of its bytes.

- **Leaving a settings or People page for your work showed that page again.** Pressing the
  Subroutine name, or choosing a place in the dropdown, changed the address and left the page
  on screen - a settings page then said there was no settings page at this address, until you
  reloaded. Both now take you where they say, with the form for adding something ready to use.
  And stepping back into one from your work drew that work's search and views above it, where
  choosing one moved the address and left the page on screen; it is drawn as loading its
  address draws it.

- **Following a link on an item from another workspace opened the wrong item.** On an item
  opened from the agenda that lives in another of your workspaces, a plain click on something
  it links to, one of its parts, what it says to read first or what refers to it opened the item
  with that number in the workspace you were in, or said there was none - while opening the
  same link in a new tab was right. A click now opens the item the link names.

- **An item opened from the agenda had no search, no views and no place in the dropdown until
  you reloaded.** The top of the page described the agenda behind the item rather than the
  item, so it offered nothing to search or arrange and said *All workspaces*. It now describes
  the item's own project, as reloading the same address always did, and its search and views
  act on that project. *All items* still takes you back to the list you opened it from.

- **A `+project` after a repeat the grammar could not read was lost.** In *"cue a variant on
  every grid on the page +superconductor"*, the unread phrase took the project with it, so the
  task was filed in no project with `+superconductor` left in its title. A repeat phrase now
  stops short of any field - a project, a tag, an assignee, a priority or an estimate.

- **`subroutine journal` said nothing when it stopped early.** A fortnight came back as its
  first day. It now ends an answer that stopped before the period did with *…and more*, and
  says whether a larger `--limit` or a narrower period reaches the rest; with `--json` the same
  sentence goes to standard error, so the list a script reads is unchanged.

- **Releasing a claim whose lease had already run out said *Released*.** Nothing had changed,
  because nobody holds an expired lease. `subroutine release` and an agent's claim tool now say
  there was nothing to give back, and whose lease ran out when.

- **Every answer is compressed now, not only the app's files.** `GET /v1/agenda` was 156 KB on
  the wire and is 42, and the published API schema was 284 KB and is 47. It applies to anything
  above a kilobyte whose caller says it will take gzip - `gzip;q=0` says it will not, with `*`
  beside it or without - at a level chosen for work done on every request. The app's own files
  are left to the copies made at startup, and an event stream is never touched. `Vary` names the
  encoding, so a shared cache cannot hand a compressed answer to a caller that cannot read it, and
  the calendar feed's tag is a weak one, since the same calendar now goes out in two encodings.

- **An administrative page no longer loads the work behind it.** Opening Settings or People
  fetched the agenda, a workspace roster and that workspace's vocabulary — four requests,
  the largest of them 167 KB of rows — and drew none of them, then asked for the agenda again
  on every poll for as long as the page was open. A settings page makes five requests now
  rather than nine, and what it asks for is what it shows.

- **The browser app is sent compressed.** Its modules and stylesheet went out raw — 940 KB of
  files where 380 KB will do — because neither the app nor anything in front of it compressed
  a thing. Every text file it serves now has a gzipped copy, made once at startup and chosen
  when the browser says it takes one, with `Vary: Accept-Encoding` and a tag of its own so a
  shared cache cannot hand that copy to a caller who cannot read it. Pictures are left alone:
  they are already compressed, so a second copy would save a few percent and double what is
  held in memory.

- **A parked question said whose it was to nobody.** *Waiting on you* holds what is assigned to
  you or what you are holding, so setting a task to `needs_input` and naming nobody put the
  question on no agenda at all — while the skill, the agent guide and the README each promised
  it arrived at the top of that person's page. All three now say to assign it to whoever owes
  the answer, and the skill's example does it.

- **The People page's tab said *Agenda*.** With the agenda open beside it, two tabs read the
  same word. Every page in the administrative area now names itself in the tab.

- **The account directory no longer drops people and says there were no more.**

  `GET /v1/users` returned at most 200 accounts and reported `has_more: false` whatever it had
  actually done — so past two hundred it truncated silently, with a `total` of `null` that could
  not contradict it. The `subroutine` CLI read it the same way, returning a plain list with no
  way to tell a complete directory from a short one.

  It pages like every other listing now: `limit`, `cursor`, `has_more`, and `include_total` when
  you want the count. `subroutine user list` takes `--limit` and says *…and more* when it
  stopped, on standard error with `--json` so what a script parses is still a list. The
  browser's People page reads every page, so an account past the first can still be found.

  Nobody is likely to have hit this — it needed 201 accounts — but a listing that claims to be
  complete and is not is the kind of wrong that is invisible from the outside.

- **The add box on the agenda no longer names the only workspace you have.**

  The line under it says where what you type will land — *"Adds to projects."* — because the
  agenda spans workspaces and the one it writes to is chosen for you when the address names
  none. On an installation with a single workspace there is nothing to choose between, so the
  line named the only answer there was, on the first screen of every fresh install.

  It is drawn now when there is more than one workspace to land in, and not otherwise. Nothing
  moved: the box is still there, and where several workspaces are in play it still says which
  one it writes to.

- **A workspace description set while creating the workspace was never checked.**

  `POST /v1/workspaces` accepted one, then wrote it to the row after the fact — so a
  description holding a control character or an escape sequence was refused when you changed
  it and stored when you created it. Both ends run the same check now.

- **A description has a length.** Projects and workspaces both cap it at 1024 characters and
  say so by name. Neither had any limit at all, so a listing rendering one had no worst case.

- **A test run that does not finish no longer leaves a PostgreSQL database behind for ever.**

  Only contributors see this. Every run makes throwaway databases and drops them at teardown —
  and teardown does not happen when the process is killed, so a Ctrl-C, a timeout or an OOM kill
  left one per worker with a name nothing would ever generate again. Eighty-seven of them
  reached 981 MB on one machine before anybody counted.

  A name now carries the moment it was made, so a later run can tell an abandoned database from
  a live one and drops anything both older than twelve hours and unconnected. It says what it
  found, and says nothing when there was nothing to find. Nothing sweeps in CI, where the runner
  is thrown away regardless.

### Changed

- **Your own controls are in a menu under your name, and a workspace or a project leads to its own settings.**

  The top of every page is laid out the same way now, and nothing in it moves from one page to
  the next. On the left is where you are: the Subroutine name, which takes you home, and the
  dropdown of places. Beside it, on a workspace or a project, are its search and its views. At
  the right-hand end is your name, which opens a menu holding **Settings**, **People**, the
  theme and **Sign out**. Until now Settings, People and the theme were in the footer, which on
  a board is below every column, and your name and Sign out moved across the page depending on
  what else was showing. The top of the page spans the screen on every page, so switching to
  the board no longer shifts it; lists keep their reading width underneath.

  A workspace or a project now names itself above its content, with each project above it as a
  link back up, and ends in **Settings** when you are allowed to change something there. On
  that settings page the same line ends in *Settings*, and each name in it leads back to the
  work.

- **A comment too long says what to write instead.** The limit stays at 10,000 characters, and
  the refusal now says that evidence this long - a log, a table of results - belongs in a
  document of type finding, linked from the item, with a comment saying what it shows. It reads
  *that comment is* rather than *that body is*, and the browser shows the advice beside the
  text you typed, which it keeps.

- **Claiming something now says how to show you have started it.** A claim holds an item so
  nobody else takes it, and it does not say work has begun — so the board went on showing
  claimed work as not started until somebody said otherwise, and often nobody did.
  `subroutine claim` now suggests `subroutine start` when the item has not been started, and
  `subroutine done` when it has, and the agent tool's reply names the same step. Giving back
  something still marked as started — one item, or everything with `release --all` — says
  that it still shows as started with nobody holding it, and how to stop that.

- **The item type `spike` is now called `question`, and a title says what kind of thing it is by its grammar.**

  `spike` is agile jargon. If you have not worked on a team that used the word, it tells you
  nothing — and the category it belongs to was already called `question`, so the plainer word
  was sitting there unused. Your existing items move across when you upgrade; nothing you filed
  changes except the word.

  The bigger half is the writing convention. A title now says what kind of item it is by its
  **mood**, so you can read a list without knowing the subject and without the type column —
  which a list already filtered by type has dropped anyway:

  - work — `task`, `feature`, `chore` — is an **instruction**: *"Cache the roster"*
  - a `bug` is a **symptom**, in the present tense: *"Dates render as if this year"*
  - a `question` **ends in a question mark**: *"Should search read comments?"*

  This is closer to what most people were already writing. The program's own examples have
  always been instructions, and so has every commit message in this repository; only the
  written rule said otherwise. It also suits a to-do list better — nobody writes *"A dentist
  appointment is booked"* on a list — and an instruction cannot go stale, where a sentence
  describing a finished state quietly becomes a description of the world.

  Nothing enforces it and nothing rejects a title you write another way.

- **The tag listing is paged, like every other listing.**

  `GET /v1/tags` returned every tag in the workspace and accepted no `limit`. It was honest
  about it — `has_more` was `false` because there genuinely was no more — but the response grew
  without bound on a route an agent may poll, and unlike the other vocabularies beside it
  nobody chooses how large it gets: a tag is minted as a side effect of writing an item, from
  any `#word`, on every surface.

  It now takes `limit` and `cursor` and answers `has_more` like the rest of the API, so a
  caller reads it a page at a time and can tell a complete answer from a short one.

  **`total` is opt-in now, and it used to be free.** The old route counted the rows because it
  had fetched all of them anyway; ask for it with `include_total=true`. If you read
  `page.total` on this route without asking, you will now read `null` rather than a number —
  which is the one thing this change costs a caller.

- **Changing a workspace's colour or its hidden statuses now needs `workspace:admin`.**

  A workspace's settings are what everything under it inherits unless a project says otherwise,
  so choosing one is administering the workspace rather than working in it. Renaming a
  workspace, or changing its description, timezone or prioritised project, still needs only
  `workspace:write` — and a *project's* own colour and hidden statuses are still the project's,
  under `project:write`.

  On a stock instance this refuses nobody: every seeded role that carries `workspace:write`
  carries `workspace:admin` beside it. It binds where the two can differ, which is a custom role
  and a narrowed credential — `token create --scope workspace:write` now issues something that
  can rename a workspace and cannot decide what everything in it inherits.

  Each setting names the permission it needs, rather than the rule sitting on the endpoint. That
  is what lets the same setting cost more on a workspace than on a project, and what stops the
  next one being bound to whichever answer was right for the first two.

## 0.8.15 — 2026-09-08

> **This release changes the database schema**, to `1f61c97bf2ca`.
>
> Install it, then run `subroutine db upgrade`. That reports both versions, takes a
> verified backup, migrates and checks the result — in that order. Stop the service
> first if you are running one; expect it to be down for the length of the migration.

### Added

- **Every surface that prints a version says how to find out whether it is old.**

  `subroutine --version`, `subroutine whoami` and `subroutine doctor` now name
  `subroutine db upgrade --check`, which reports whether a newer release exists and whether
  it changes the database schema. The agent tools say it too, because the version line is one
  rendering shared by both.

  The check itself has worked since 0.3.0 and was a flag on a *database* command, which is the
  last place anybody looks for *am I out of date*. Naming it is not asking: nothing here
  reaches the network, and nothing ever will without you typing the command.

- **An item's page says what it is filed under and what is filed under it, on every surface.**

  The browser's item page, `subroutine show` and `subroutine_show` each name the parent and
  list the children. A listing marks a filed item `^57` whether it is a task or a document,
  and a document's row says `13 sub-documents` when it holds others.

  Until now a parent's contents were visible only by opening every row in turn, and filing
  work under something made it look like the work had gone.

- **The browser can file an item under another, and take it out again.**

  Adding or editing an item offers a *Parent* box that takes an item's number; emptying it
  makes the item top-level. It refuses a parent of the wrong kind, one in another project, one
  too deep, and one that would make a loop — each by name, so the answer says what to do next.

- **A list can be collapsed to its top level.**

  *Top level only* on a listing hides everything filed under something else, which is how a
  project reads once its work is grouped. The page says it is narrowed and offers the way back.

- **A document can be filed under another document.**

  Documents nest the way tasks always have: `subroutine move 42 --under 7` takes either kind,
  the browser's *Parent* box takes either kind, and `POST /v1/documents/{ref}/move` is the
  endpoint. A parent's own page lists what is under it.

  A task lives under a task and a document under a document — two trees, and one cannot hold
  the other. Driven on real work the day it shipped: thirteen instrument specifications filed
  under one parent took that project's top level from twenty-one documents to nine.

- **A search line can narrow as well as search.**

  `subroutine search "type:bug urgency>3 deploy"` finds the word *deploy* among open bugs above
  urgency three. A term is a field, a symbol and a value: `:` means equals, `>` `<` `>=` `<=`
  and `!=` compare, a comma means any of them, and `set` and `unset` ask whether a field has a
  value at all. It works wherever a search does — the terminal, the browser's box, the agent
  tools and `?q=` over HTTP.

  **Anything that is not a term is looked for as written**, so `15:30` is a time rather than a
  field called 15 and an ordinary search needs no escaping. A term naming a field that cannot
  be compared that way is looked for as text *and* reported, rather than quietly dropped.

  `subroutine explain searching` lists the fields, derived from what the endpoint accepts.

- **A listing can be narrowed to what is yours to act on.**

  `subroutine list --to-act-on` answers with what is assigned to you, what is assigned to
  nobody, and what you are holding — which is the question *what could I pick up* rather than
  *what has my name on it*. Over HTTP it is `?to_act_on=true`.

  Deliberately not called `--mine`: `assignee=me` already means strictly assigned, which is a
  much narrower question than it sounds. On the workspace this was measured against, 195 of
  the 219 items that could be started were assigned to nobody at all — so a familiar word
  reading narrowly fails silently, and by almost the whole list.

- **A listing can be narrowed to what nobody has picked up.**

  *Nobody* in the browser's *Whose work* control, and `assignee:unset` in a written line. This
  is the triage question — what has been filed and never assigned — and it had no answer on any
  surface.

- **A listing can be narrowed by who created something, and a feed by who acted.**

  `created_by` on tasks and documents, and `actor` on the change feed. Who filed something and
  who is doing it are different questions, and only the second could be asked.

- **A listing can be narrowed to somebody's work *and* their agents'.**

  `answers_to` takes a username and answers with everything assigned to that person plus
  everything held by any agent answerable to them, however many steps down the chain. In the
  browser it is the second half of the *Whose work* control; at a terminal it is
  `subroutine list --filter answers_to.eq=si`, and over HTTP `?answers_to.eq=si`.

  Handing work to an agent has always been possible and asking what came of it was not: an
  assignment names one account, so somebody running a fleet could look at each agent in turn
  and never at the whole of what they were responsible for.

- **Credentials can be issued, seen and revoked from the browser, and an agent can be added
  there.**

  On the *People* page, each account says how many credentials it holds. Opening one lists them
  — what each is for, what it may do and where, and whether it still works — with *Revoke* on
  the ones that do. *Issue a credential* mints one; *Add an agent* creates a machine identity
  and its first credential in a single act, which is what `subroutine agent create` has always
  been.

  This is the gap that was largest and oldest: `agent create` and `token create` were
  command-line only, so the accountable person — the one the permission model is built for —
  could not grant, narrow or revoke authority at all without a terminal.

  **The permissions offered are your own, and that is not a convenience.** A credential may
  never be wider than the one issuing it, so the set a form can honestly show is exactly what
  you hold — which the instance already tells the page. Ticking nothing means *not narrowed*
  rather than *nothing permitted*, and the form says so, because an empty set of tick boxes
  reads as the opposite of what it means.

  **Revoking asks first and says what it stops**, including when the credential was last used —
  which is the fact that decides it, and which nothing has ever shown before. There is no undo,
  and the page says that before you press rather than afterwards. A credential that has been
  revoked or has expired stays in the list: what an agent *lost* access to is what an audit is
  looking for.

  **The credential is shown once**, and the form says so before minting rather than after.
  Nothing stores it, nothing offers to copy it for you, and nothing recovers it.


- **The browser can show who is on this instance, what they may do, and which agents answer to
  whom.**

  There is a *People* link in the footer, and a page behind it at `/people`. Every account,
  oldest first: whether it is a person or an agent, the person an agent answers for, the role
  it holds in each of your workspaces, and whether it has left.

  None of this is new machinery. Permissions have been enforced on every request since the
  first release and the accountability chain has been walked on every authenticated one; there
  was simply no surface anywhere that showed a principal or who answers for whom, so the answer
  to *who can do what here* was a database query. It is a rendering of two calls that already
  existed — `GET /v1/users` and `GET /v1/workspaces/{slug}/members`.

  **Anybody signed in can read it**, which is a decision rather than an oversight: identifiers
  are unique and public, and this page carries no email address and no content. Roles are shown
  for the workspaces *you* can see, and the page says so when it could not read one of them —
  *holds no role* and *we could not look* are opposite conclusions about somebody's authority,
  and a column assembled from several answers has to be able to tell you which it is.

  **Two words are now refused as workspace short names**, `people` and `settings`, because the
  browser answers those addresses. A workspace named after one would be listed and unreachable.
  Existing workspaces are unaffected; this applies when one is created.

- **A wall display or kiosk is a documented thing you can set up.**

  It always worked and nothing said so. An account with the `viewer` role gets a browser that
  genuinely *hides* the writing controls rather than refusing them when pressed — no capture
  box, no *Complete*, no *Edit*, no comment box — while controls that change how the page is
  read stay, because those are about the reader rather than the item. A screen that is polled
  all day never lapses, since the session's fortnight measures neglect and not age.

  `docs/hosting.md` now has *A screen that only reads*, with the two costs stated: getting it
  signed in is a person's job at the machine, and it is an account, so it is a row in
  `user list`. `docs/connecting.md` says what a viewer sees, so somebody handed a read-only
  link knows it is a role rather than a fault.

- **The browser can show one person's work.**

  `GET /v1/tasks` has taken `?assignee=` since the first release and the terminal has had
  `--assignee`; the browser was the only surface without it, so the only way to see one
  person's work was to find a row of theirs and click the chip beside it. Both the list and
  the board now carry an **Assigned to** control, built from the same roster that assigns
  work — so an agent is marked as one here too, rather than looking like a colleague.

  **The address carries a username, never `me`.** `?assignee=me` works and resolves to
  whoever asks, which is why the control does not write it: a link you send somebody has to
  show them what you were looking at, not their own work. Pick your own name like any other.

  It stays on an empty page, unlike the order — a page narrowed to somebody with nothing to
  do is exactly where you need the way back.

- **What binds you says how many documents nearly do.**

  `subroutine://conventions` lists what is in force here and said nothing about what is not, so
  a design whose questions had been answered and whose status was never moved stayed invisible
  to the one channel built to deliver it. It now closes with a count and a way to look:

  > **20 more are still drafts and are not listed above.**
  >
  > A design whose questions are still open is correctly one and belongs there. A design whose
  > questions were answered and whose status was never moved is not, and is indistinguishable
  > from it here. `subroutine_list` with a `type` shows every one, whatever its status.

  Deliberately a number rather than a judgement: which of the two a draft is depends on reading
  its prose, and a resource that guessed would either promote research nobody agreed to or hide
  a settled design with more confidence than before. Silent where there are none.

- **A title longer than 200 characters is refused, with the remedy in the message.**

  It was 512, which is long enough to fill a whole card on a board and push everything else off
  the screen. Measured across 200 items before choosing: the median title is 96 characters and
  nothing in five of six projects exceeded 140, so this refuses what nobody was writing.

  > That title is 412 characters, and the limit is 200.
  > A title is one line — put the detail in the description.

  **An item you already have is not affected unless you change its title.** A title resent
  unchanged — which is what the browser's edit form does on every save — is accepted as it
  stands, so an item written before this can still have its status or project changed.

  The skill now aims lower than the cap, at about a hundred characters, framed as *a card is
  about three lines wide* rather than as a number to count to.

- **A tab you are not looking at stops asking the instance for changes.**

  The browser polled every ten seconds for as long as a page was open, whether or not anybody
  was there. It now asks every five seconds while you are working, drops to every thirty once
  the page has been visible and untouched for two minutes, and **stops entirely when the tab is
  hidden** — the timer is removed rather than left to fire.

  Coming back to the tab asks once, immediately, so what you see is current. That costs a
  single request however long you were away, because the feed is read from where you left off
  rather than re-fetched.

  It matters most on a phone, where the app can be installed and left running.

- **A board says how it is ordered, and lets you change it.**

  The list has had an Order control and a sentence saying what it is showing since `0.8.0`; a
  board had neither. It matters more there, not less: a board fetches one page and splits it
  into columns, so the order decides what is *in* every column rather than only what comes
  first. `?order=-priority_score` was already a legal address that nothing could produce.

  The default is unchanged — newest first. Choosing *Most important first* says, beside the
  control, that documents have no importance and so are not on the page; that has always been
  true of a ranked list and on a board it is a whole column.

- **A tag or a person on a row is a link, and clicking one narrows the list to it.**

  Tags have been shown on every row since they reached one, and there was no way to act on
  them: the filter existed on the API and nothing in the browser could produce it. The same
  went for who a row is assigned to.

  Clicking `#ops` shows everything tagged `ops` in that workspace; clicking a name shows that
  person's work. The page then says which — *"Showing anything tagged #ops"* — with **Show
  everything** beside it, the same way it already reports being narrowed to a project.

  A page narrowed to a person holds tasks only, and that is not a choice: a document has no
  assignee. Narrowing by a tag keeps both, because a document can carry one.

- **An agent and the person whose machine it runs on stop signing each other's work.**

  A machine holds one credential per instance, and two of you type at it: you, and the agent in
  your editor. Whichever token was stored, the other one was recorded as it — so on our own
  instance seven commits of an agent's work, and fifty-three of the backlinks it wrote, are
  attributed to a person.

  A connection can hold two tokens now, and `--store` writes the agent's beside yours rather
  than in place of it:

  ```
  subroutine agent create claude --project web --store
  ```

  `subroutine` then acts as the agent in a process the agent started, and as you everywhere
  else — including in `git` hooks, which are the highest-volume writer there is and the one no
  editor setting reaches. Check it the only way worth checking: run `subroutine whoami` in the
  agent's shell and in your own terminal, and read both answers.

  **How it tells you apart.** An editor sets a variable on every process it starts and on
  nothing above itself; `CLAUDECODE` is the shipped default, and a connection can name a
  different one with `agent_when` in `config.toml`. Only its presence is read, never its value.
  It decides attribution and not authority: claiming to be the agent selects the *narrower*
  credential.

  **Nothing changes until you store a second token**, and removing it undoes this completely. A
  variable you set by hand still wins, as it always did.

  > The advice this replaces was to set `SUBROUTINE_TOKEN_<CONNECTION>` where the agent's
  > session starts. That still works and, on the commonest setup, names a place that does not
  > exist: in an editor extension nobody launches the agent, so there is no command to prefix —
  > and a shell profile reaches your own terminal rather than the agent's, which is backwards.
  > `subroutine agent create` no longer prints an instruction that cannot be followed.

- **An instance administrator can find out what workspaces exist here.**

  Anybody who can create a workspace can create one the instance owner is not a member of —
  and until now the owner's answer to *what is here* silently left it out. The failure was an
  empty list, which reads as there being nothing there rather than as something unseen. One
  workspace sat on our own instance for eighteen days that way.

  ```
  subroutine instance workspaces
  ```

  Over HTTP that is `GET /v1/instance/workspaces`. Both need `instance:admin`, which no role
  carries and only a superuser holds. It reports each workspace's short name, title, how many
  people can reach it, and whether you are one of them — and nothing from inside it.

  **Seeing a workspace does not let you read what is in it.** Membership is still what grants
  reach, and that has not changed: joining is what opens a workspace, and joining is recorded
  with a date and an actor. An administrator can now *name* a workspace they are not in, so
  that listing its members, joining it or deleting it works instead of reporting that it does
  not exist.

- **This installation can be renamed, and told where it is.**

  Both were declared editable and neither could be changed by anything — no route, no command,
  no tool, and not by running `init` again, which leaves an existing installation untouched by
  design. So a self-hosted instance took its name from the machine's hostname and kept it.

  ```
  subroutine instance update --name "Hyperfence"
  subroutine instance update --timezone Europe/London
  ```

  Over HTTP that is `PATCH /v1/instance`, and `/v1/meta` reports the result. Both need
  `instance:admin`, which no role carries and only a superuser holds.

  The name is a label rather than an identity: it is what tells one installation from another
  wherever somebody can reach two, and changing it breaks nothing. The **id** is the identity
  and still cannot move. The timezone is the last word on what a day means here — read by
  anybody who has not set their own and whose workspace has not set one, which on a fresh
  installation is everybody.

- **A private project can be shared. Until now it could not, by anybody, on any surface.**

  `--private` has been offered since the first release and grants sight to holders of a project
  membership row — of which exactly one was ever written, for the owner. So a private project
  was a project of one, permanently, and nothing said so at the moment somebody chose it.

  ```
  subroutine project share secret jo
  subroutine project sharing secret
  subroutine project unshare secret jo
  ```

  Over HTTP that is `POST`, `GET` and `DELETE` on `/v1/projects/{key}/members`, gated by
  `project:write` — anybody holding it can already publish the whole project by changing its
  visibility, so naming one person is less disclosure than a flag they have anyway.

  **It grants sight and nothing else.** What somebody may do in a project is still their role
  in the workspace, so they have to be in it already; sharing with somebody who is not is
  refused by name rather than writing a row that changes nothing.

  Four things are refused because permitting them would look like working and do nothing: a
  project everybody can already see, a project hidden by a private parent (the refusal names
  the parent, which is the one to share), somebody outside the workspace, and removing either
  the owner or the last person left — a private project nobody holds is one nobody can see or
  make public again.

  `subroutine project sharing` answers *who can see this*, which nothing anywhere answered
  before. On a public project it reports the owner, which is who would still see it if you
  made it private.

  > **`members` is now a reserved project key.** A project's address spans path segments, so
  > `secret/members` would read equally as a project keyed `members` inside `secret` and as
  > who can see `secret` — and the route wins, leaving the project listed and reachable by
  > nothing. New projects cannot be keyed that way; an existing one is unaffected until it is
  > renamed. Nothing on any instance we know of uses it.

- **`subroutine_whoami` reports the versions on your own machine, when your plugin says what
  they are.**

  These tools run on the instance, so what is installed where you are was never visible to
  them — the answer said so, honestly, and left you to check by hand. Both plugins have been
  sending `Subroutine-Program` and `Subroutine-Plugin` on every request since 0.8.2, and the
  instance now reads them: a plugin older than the program, or older than the instance where
  you reached it by address and have no program of your own, is named as behind.

  A caller that sends nothing is told exactly what it was told before. A version that cannot be
  put in order still says so rather than staying silent.

- **Every event records which door the request came in through.**

  An item's history now says whether each change arrived over MCP, over the HTTP API, from
  the browser, from a calendar feed, or from somebody at the machine with the database file.
  `GET /v1/tasks/{ref}/events` and `GET /v1/changes` report it as `actor_interface`, beside
  the account and the credential they already carried.

  It is the one thing on that row nobody asserts. A credential's name is typed once by a
  person and never changes, and a client announces whatever name it likes; this is what the
  instance observed. **It is an audit trail and never an authorisation input** — nothing about
  a door decides what anybody may do.

  Null means nobody said, which is what a system write records — seeding, a migration's data
  fix, `subroutine init` — and what every event written before this upgrade says. That is not
  the same as `local`, which is a positive claim that there was no request at all.

- **A listing can be narrowed by rank, and by whether a field is set at all.**

  `?urgency.gte=3` and `?importance.eq=5` work — both were sortable and unaskable, so you
  could sort the whole backlog by urgency and not ask for the urgent ones.

  `?assignee.is=unset` finds work nobody has been given, and `?parent.is=unset` finds items
  that are not sub-tasks. Both used to be spelled `assignee=none` and `parent=none`, which
  looked up an account and a task actually called *none* and answered **404**.

  `.is` takes `set` or `unset` and works on any field that can be empty — a deadline, a
  planned day, an estimate, a claim. It is offered only where a field really can be empty, so
  `created_at.is` is not published: it would answer *all* or *none* and nothing else.

  `?tag.in=ops,web` finds items carrying either tag — `tag` took one value and refused two by
  name. `?assignee.eq=si` and `?claimed_by.in=si,jo` take the same usernames the flat
  spellings take. Two entries about one field are combined, so `?tag.eq=ops&tag.eq=web` asks
  for both.

  **A tag's name may no longer contain a comma.** One called `ops,web` could not be told from
  two tags in a filter that names either. Measured before the rule: no tag on this project
  contains one. Existing tags are unaffected; a new name with a comma in it is refused and
  says why.

  `GET /v1/meta` publishes every combination, as before.

- **A listing can be ordered by two more of its own dates.** `?order=snoozed_until` is *coming
  back soonest first*, which the deferral sort could not answer — that one puts deferred work
  at the end rather than saying when it returns. `?order=content_updated_at` is *what has been
  rewritten recently*, where `updated_at` moves whenever anything about an item does.

  Both were already filterable. They were in one list and not the other, and nothing held the
  two together until now.


- **A board you had bookmarked gets the new behaviour too.** The grouping lives in the
  address, so an address written before it — a bookmark, a link somebody sent you, the one in
  your own history — named a board and said nothing about grouping, and went on fetching one
  page shared across every column. Opening such an address now groups it, exactly as pressing
  *Board* does.

- **The board gives every column its own allowance, and a short column says so.** Each column
  now asks its own question and draws up to 25 rows of its own, instead of every column
  sharing one page spent newest-first.

  This was visible and wrong. On this project's own board, *In progress* showed **one** item
  against three that existed, and *Open* showed 27 against 275 — because the newest hundred
  rows happened to be mostly finished work, and the older open items never arrived. Nothing on
  the page said so. A column that came up empty simply read **Nothing**.

  *Nothing* is now only printed where the column was actually asked and the answer really was
  none. Where a column was cut, it says so underneath itself rather than in a single line at
  the foot of the board — which is where the notice used to be, four columns away from the
  heading somebody was reading.

  **Show more** widens every column — 25, then 50, then 100 — rather than fetching another
  page of the board. A board's columns do not share a sequence, so *the next page* was never
  a thing it could have; more of what you are looking at is.

- **A listing can be asked for by group, so no column is starved by its neighbours.** Send
  `group_by=status_category` to `GET /v1/tasks` or `GET /v1/documents` and the answer arrives
  split, each group with an allowance of its own and its own account of what it held back.

  ```
  GET /v1/tasks?group_by=status_category&group_limit=25

  {"group_by": "status_category",
   "groups": [{"key": "todo",        "items": [...], "page": {"has_more": true,  ...}},
              {"key": "in_progress", "items": [...], "page": {"has_more": false, ...}}]}
  ```

  This exists because an ordinary page spends one allowance across the whole answer in one
  order. Ask for a hundred tasks newest-first on a busy workspace and you may get a hundred
  rows of recent work and **none at all** from a category whose items are older — with nothing
  in the response saying so, because the page is perfectly honest about itself. Measured on
  this project's own instance: a board drew one row under *In progress* where three existed,
  and 27 under *Open* where there were 275.

  Every group the axis has comes back, **including the empty ones**. That is the part that
  makes it worth having: an answer assembled from whatever rows arrived cannot tell *this
  group holds nothing* from *this group was never asked about*, and somebody looking at a
  column to decide whether anything is left needs those told apart.

  `has_more` is per group and costs nothing, which is what a heading needs — *20, and more
  hidden*. `include_total` still buys the count, at a scan per group. Each group's
  `next_cursor` works on an ordinary listing narrowed to that group, so drawing one group
  further needs no new call shape: send `status_category=<key>` and the cursor together.

  Every filter, search and readiness rule the listing takes applies to all of the groups
  unchanged — grouping is a parameter on the listing rather than a route of its own. A
  `cursor` alongside `group_by` is refused rather than guessed at, and so is an axis the
  listing does not have.

- **An item says when its body has been rewritten, and by whom.** Nothing did. The previous
  text was kept, and `subroutine changes` would tell you *that* something changed — but the
  item itself said nothing, so a fifth draft read exactly like a first.

  ```
    #42  active · revised 2 times by @laurence on Tue 1 Sep
  ```

  That mattered more than it sounds, because it decided which way people wrote. Correcting a
  document by editing it made your work invisible; adding a comment saying *ignore the above*
  did not. So the advice everybody gives — keep the body true — cost you the credit for
  keeping it true, and the comment won. This is what makes the better habit the visible one.

  A count and a name, never a diff: it answers *has what I am reading been replaced*, and the
  superseded text is still where it was. Rewriting the body is what moves it — a rename or a
  status change is something you can already see. Writing a description onto a task that never
  had one is a first draft rather than a revision of nothing.

  It appears on a single item, at the terminal, in the browser and through an agent. A listing
  leaves it out, which is why a row says nothing about it rather than saying *never*.

- **A parent whose sub-tasks are all finished says so, on every surface.** Nothing completes a
  parent for you — that would credit whoever closed the last sub-task with a decision they did
  not take, and it could not reverse when a sub-task is added later. So the question is yours,
  and until now nothing was putting it:

  ```
    #42  blocked                  The next milestone
     #7  blocker  sub-tasks done  Ship the connector
  ```

  The failure this catches is quiet and slow. You finish a milestone, move on, and the next one
  never becomes available — with nothing anywhere saying why, long after the person best placed
  to notice has stopped looking.

  It sits beside *blocked* rather than replacing it, because a parent in this state is usually
  the very thing holding the next piece of work up, and you need both halves to know that
  a decision is all that is left.

- **Work that needs an answer from you is marked wherever it appears.** A task set to
  `needs_input` had its own section at the top of the agenda and said nothing anywhere else,
  so in a list or on a board it looked like ordinary work with a name against it.

  ```
     #3               Ship the connector
     #2  needs input  Needs a decision from you
  ```

  The browser draws it beside *Blocked*, in the same colour a passed deadline uses, rather than
  as a plain status chip — because owing somebody an answer is a commitment unkept in the same
  way a deadline is. An agent's row already said it and is unchanged.

  **The mark follows the seeded `needs_input` status.** A workspace that renames that status
  loses the mark and the agenda's section together, which is the one cost of there being no
  status *category* for this.

- **Your agenda names who is holding your work up.** *Waiting on somebody else* said that
  somebody was; it did not say who, so the one thing it existed to prompt — chasing them —
  needed a second command to find out.

  ```
  Waiting on somebody else
    2  My bit
          waiting on #1  @jo
  ```

  Each row now names every unfinished item holding it up, with whoever it is assigned to. The
  assignee and never the person who claimed it: a claim may be held by an agent, possibly
  somebody else's, and the assignee is the one you can actually ask.

  It appears on the terminal, in the browser and through the agent tools. **Only in that
  section**: an ordinary listing still marks a row as blocked without naming what blocks it,
  because that would report an item the reader may not be allowed to see. For the same reason
  a blocker in a project you cannot read is left out — the row stays where it is, with nothing
  named beside it.

- **An item can say what superseded it, and what it replaced.** Two ways to record that work
  moved rather than stopped: a `supersedes` relation, and a `superseded` status for a task.

  ```
  subroutine link 42 supersedes 17
  subroutine update 17 --status superseded
  ```

  The superseded item then reads *Superseded by*, naming the one that replaced it, and the
  replacement reads *Supersedes* — on the terminal, in the browser and through the agent tools.
  Before this the honest options were *cancelled*, which says the work was abandoned, and a
  comment, which nothing can follow.

  **A superseded task stops holding up whatever it was blocking**, which is usually the item
  that superseded it — so recording where work went does not strand the work it went to.

  **The two are separate acts and neither does the other.** Linking does not change a status
  and a status says nothing about where to go; a status changed by drawing a line on a graph
  is a decision nobody took.

  Both reach existing workspaces through the migration above.


- **The browser interface installs as an app on a phone or tablet.** Open an instance in Chrome
  on Android and it offers *Install app* rather than only *Add to Home screen*: the icon opens
  in its own window with no address bar and no tab, and it appears in the app switcher like
  anything else. Safari on iOS has offered *Add to Home Screen* all along and now gets the same
  name and icon.

  **An instance that says where it is reachable puts that address on the icon.** With
  `public_url` set the launcher label is the host — `work.example.com` — and the install prompt
  reads `Subroutine (work.example.com)`; with no `public_url` it is simply *Subroutine*. That is
  the difference between a machine somebody else can reach, which may sit beside another one on
  the same phone, and a laptop that is by definition the only one. A standalone window has no
  address bar, so the label is the only thing left saying which instance an icon opens.

  **It works offline no better than before, deliberately.** The service worker this needs passes
  every request straight to the network and stores nothing. Everything the page shows comes from
  the instance, so a cached shell would render an empty page and a row of failed requests — and
  a cache in a service worker is one no reader can clear, which is the trap the app's `no-cache`
  policy was adopted to avoid.

  The status bar follows the system's light or dark setting. A theme pinned in the app's own
  footer is not followed there; that is a limit of what a page can declare.

  [docs/connecting.md](docs/connecting.md#on-a-phone-or-tablet) is the page to hand somebody:
  the five steps, why signing in before installing is the easier order, and what to do if a
  browser's menu offers nothing.

  > **The manifest declares a 192px icon as well as a 512px one**, which is what Android
  > browsers require before they will offer to install anything. An instance serving an earlier
  > build of this offers no install on most devices, and nothing anywhere says why — the
  > manifest parses, no request fails, and the menu item is simply absent.

- **A change can refuse to overwrite what somebody else saved.** `subroutine update` takes
  `--expected-version`, and the `subroutine_update` tool takes `expected_version`. If the task
  has moved on since the version you quote, the change is turned down and nothing is written:

  ```
  subroutine update 42 --description "..." --expected-version 7
  ```

  The browser has worked this way since it could edit an item and needs nothing from you: the
  form carries the version it was opened with, and a save that lost the race says *Somebody
  else saved this while you were editing* rather than quietly winning.

  **It is offered, not imposed.** Leave it out and the change behaves exactly as before, so
  nothing that already calls either surface starts failing. What decides whether it is worth
  sending is whether you have been reading or thinking since: an agent that read a task, spent
  two minutes on it and is now writing is the case this exists for.

  The number comes from `subroutine show <ref> --json` at the terminal, and from
  `subroutine_show` through the tools — which reports it now, where before it reported none.
  That was worth fixing on its own: `subroutine_document` has asked callers to send *the
  version subroutine_show gave you* since 0.8.6, and no tool gave them one.

- **A row says how a task is ranked, wherever it is drawn.**

  `!4/3` — importance, then urgency — now sits in the strip beside an item's number and its
  type, on a list, a board and the agenda. It used to be drawn only when the page happened to
  be sorted by priority, which a board and an agenda never are, so how a task was ranked was
  invisible until you opened it. The terminal has printed a column since it had rows.

  A page whose rows all carry the same rank, or none at all, draws nothing — the rule its
  columns already follow, so a to-do list of unranked tasks looks exactly as it did before.
  A page of one row keeps whatever was filled in, because one row has no contrast to lose and
  the single-result page is the one you are most likely to act on.

- **A list and a board can be narrowed by priority.**

  A *Priority* control offers *Important*, *Urgent* and *Not yet judged* — the last being the
  pile nobody has assessed, which no comparison can ask for. It writes `importance.gte=4`,
  `urgency.gte=4` or `importance.is=unset` into the address, so the page you are looking at is
  the page you can send somebody.

  The server has answered those filters since ranks became filterable, and nothing in the
  browser offered them. The search box has taken them all along, too, and still does:
  `type:bug urgency>3 deploy` narrows and searches at once, and composes with the control.

  A document has neither axis, so a page narrowed this way holds tasks only — and says so,
  rather than leaving you to notice your specifications have gone.

### Removed
- **A document's `supersedes` field is withdrawn — say it with a link instead.** *This is a
  breaking change.*

  > `POST` and `PATCH /v1/documents` no longer accept `supersedes`; a document no longer
  > reports `supersedes_id`; and `subroutine doc edit --supersedes` is gone. Draw a
  > `supersedes` link instead — `POST /v1/documents/{ref}/links` with
  > `{"link_type": "supersedes", "target": …, "target_type": "document"}`, or
  > `subroutine link <new> supersedes <old>`.

  A document had two ways to say it had been replaced and a task had one, and **nothing
  rendered the column on any surface** — not the terminal, not the browser, not the agent
  tools. So it was settable everywhere and visible nowhere: anybody who used it correctly saw
  no result. Zero of 226 documents on the instance this was found on had ever used it.

  **Any chain that does exist is carried into a link by the upgrade**, so nothing is lost on an
  installation that used it.

  **One behaviour goes with it**: setting `supersedes` used to move the replaced document to a
  superseded status as a side effect. A link never rewrites another row, so the status is now
  something you set — one more call, and it no longer happens when you did not ask.

  **And one guarantee goes with it**: a unique index meant a document could be superseded only
  once, so a chain could not fork. Links carry no such rule. Nobody had asked for the
  restriction and nothing was relying on it, but it is a real thing to have given up.

### Fixed

- **A board's finished columns said *Nothing* about work it had never asked for.**

  A listing reaches finished work only when something in the request asks for it, and grouping
  asks for an *axis* rather than a value — so a board that did not ask for finished work drew a
  *Done* column the query had never looked at, and an empty column reads as *there is nothing
  left*. Each group now says whether the request reached it, and the browser reads that instead
  of working it out for itself, which it could only do for the spellings it happened to know.

- **`--filter` written twice kept only the last one, silently.**

  `subroutine list --filter tag.eq=ops --filter tag.eq=web` asked about `web` alone. A repeated
  name is an intersection — a written search line has always ANDed one, and so has the HTTP API
  — and it was the clients that could not express it. The wrong answer was a *superset*, which
  is the kind nobody notices: a listing narrowed by half the question still looks like a
  listing.

- **A filter on who is holding an item answered with claims that had run out.**

  A claim is a lease: it expires, an expired one is ignored, and `--ready` has always offered
  the work again. `--claimed-by` agreed; `--filter claimed_by.eq=…` matched the column without
  looking at the clock, so one name meant two things. Asking *what am I holding* handed back
  work last touched weeks earlier. `claimed_by.is=unset` now reaches those rows, which is what
  *nobody is holding this* means, and the row still records who held it last.

- **An item's page drew its project, its tags and its assignee as plain text.**

  Those chips are links on every row, board card and agenda line, and were dead on the page you
  reach by clicking one — so following a project from a list worked everywhere except where you
  had just arrived. The fact sheet's *Project* and *Parent* are links now too.

- **The *Parent* box appeared to say every item was filed under #7.**

  It offered `7` as a placeholder, and the field takes an item's number — so on everything with
  no parent a reader saw *Parent* followed by a grey `7`. The hint is under the box now, where
  it also has room to say that emptying it removes the parent.

- **A list narrowed to *Nobody*, or to somebody's agents, said it was showing anyone's work.**

  The control drew *Anyone* while the page was narrowed, on the list and the board but not the
  agenda — so the state was right, the rows were right, and the one thing telling you which
  question had been asked was wrong.

- **`subroutine upgrade --check` refused to parse instead of saying where the command went.**

  `subroutine upgrade` moved under `db` and left a signpost behind. The signpost took no
  options, so the spelling in every note written before the move — the one with `--check` on it
  — answered *No such option* and never reached the redirect. It still upgrades nothing.

- **`subroutine://conventions` answered with other projects' rules.**

  The index of what is in force was per workspace, and a workspace holds many projects. Measured
  on a real installation before the change: 138 documents in force, of which roughly 53
  belonged to five other projects — under a heading reading *everything below is in force
  here*. It answers for the project you are in now, and says what it left out.

- **A blocked task that is also late still says who is holding it up.**

  The agenda names the far end of a blocker — `waiting on #42 @jo` — and that was resolved for
  the *Waiting on somebody else* section alone. Putting *Overdue* above it meant a task that
  was both landed there instead, keeping its **Blocked** mark and losing the line: the half you
  cannot act on, without the half you can.

  It is now resolved for any blocked row on the agenda, wherever it lands. Nothing else
  changes — every other listing still marks a row blocked and says only *that*, and a row whose
  blockers you are not allowed to see is still reported as blocked with nobody named.

- **The hosting guide's `doctor` transcript is what a published instance actually prints.**

  It showed six lines; a published instance prints nine. The three it was missing include
  `signing key`, which says *needs attention* when it is absent — so an operator comparing
  their screen against the page mid-upgrade saw two lines they had not been told about, one of
  them a warning, and read a healthy machine as damaged. That page's whole purpose there is
  before-and-after comparison.

  The block is now a real run, pasted whole, with the one redacted token declared beside it,
  and the page says what an *unpublished* machine prints instead. A guard fails the build the
  next time `doctor` grows a check the transcript does not carry.

- **A board narrowed by a tag says so, and offers the way back.**

  Clicking a tag on a board narrowed it and then said nothing about it — and with no project
  in the address there was no *Show everything* either, so the only way out was the browser's
  back button. The list has said this since the chips shipped; the board was passing the same
  component less than it had.

- **An item shows the word your workspace uses for its state, not the key underneath it.**

  A status carries both — `needs_input` and *Needs input* — and everything that showed one on a
  row showed the key. In the browser you could see both at once: the chip on a card said
  `needs_input` while the Status control beside it said *Needs input*.

  It matters most for a status you named yourself. Rename one and every item in that state says
  the new word; before, they went on showing the name it was created with. An agent still reads
  and sends the key, which is what it is for.

- **A board no longer offers to drag cards to somebody who may not move them.**

  A reader with a read-only role — or anybody using a credential narrowed to reads, which is
  most agents — was shown cards that lift and columns that accept them, and the drop was
  refused. The gesture is withheld now, both halves of it: the card does not lift and the
  columns are not targets.

- **A tampered backup can no longer run commands when it is restored.** A PostgreSQL backup was
  a plain script, and restoring one ran it through `psql`, which executes backslash
  meta-commands written into it — so a backup file placed where the operator would restore it
  was code, running as them. The scan meant to catch that read the file differently from `psql`
  and could be evaded.

  **Backups are now `pg_dump` archives, restored with `pg_restore`, which has no
  meta-command notion at all** — the instruction has nowhere to go rather than having to be
  found. New PostgreSQL backups end in `.dump` instead of `.sql`, and the archive is checked
  when it is written by reading it back.

  > **If you match backup files by name**, match `subroutine-*` rather than `*.sql`. A glob
  > written against `*.sql` now selects only backups taken by an earlier version.

  `.sql` backups you already have are still restored, and still scanned. Nothing writes one any
  more.

- **A board column says it is holding more than it shows, whether it is open or shut.** The
  `+` beside a column's count appeared only when the column was collapsed, so an expanded
  *Drafts* column read `25` while the same column folded read `25+`. The sentence saying so is
  under the column, which is exactly where somebody scanning four headings to see what is left
  does not look.

  The count and the mark are one answer now, read by both headings. A column nothing was held
  back from still shows the number alone.

- **The agent tools stop offering the change feed filters it refuses.** `subroutine_changes`
  and `subroutine_journal` shared their filter description with `subroutine_list`, so both
  told an agent it could narrow a feed by a deadline, an estimate or a rank — and every one of
  those was refused by name. A feed filters events, which have one date.

- **`GET /v1/meta` no longer calls four things filters that are not.** `group_by`,
  `group_limit`, `include` and `workspace_id` were all published under a listing's `filters`,
  so an agent building a request from that list was told they narrow a result set. Two of them
  had been there since grouping shipped.

  What each listing really filters on is unchanged.

- **Asking for startable work is several times faster, and much faster on SQLite.** Readiness
  asks whether a task sits under something that cannot start yet, and it was asking that of
  every task — including the four in five that are not filed under anything at all, where the
  answer can only ever be no.

  Measured at 2,000 tasks: `--ready` goes from 116 ms to 16 ms on SQLite and from 23 ms to
  7.5 ms on PostgreSQL, returning exactly the same rows. Marking a page of items *Blocked*
  reads the same rule, so a board and a listing get it too.

- **The agenda's *Waiting on you* heading no longer sits further right than the others.** It
  carried an indent and a wider gap beneath it that nothing had asked for, so one section of
  the page looked subtly out of line with the rest.

  A styling rule written for the line inside a row that says who is holding work up shared its
  name with that section, and quietly reached the heading as well. Both now say what they are.

- **Every task listing got about twenty-five times faster on PostgreSQL.** A page of tasks,
  the board, the agenda and `--ready` all spent most of their time on a single question — the
  one that works out which rows something unfinished is holding up.

  Measured on a served instance: a page of 100 tasks took **863 ms**, the agenda 880 ms, and
  the same page asking only for startable work 1,117 ms. A page of documents, which asks no
  such question, took 39 ms.

  The work itself was never the problem. The question was phrased as a negation — *which of
  these is **not** startable* — and PostgreSQL cannot estimate the cost of that shape, so it
  guessed 1.5 million where the real answer is about twenty milliseconds. It then acted on its
  own guess and spent **780 ms compiling the query** before running it. Asked the other way
  round — which of these *is* startable, and take the rest of the page — the estimate is
  honest, nothing is compiled, and the answer is identical. Same rule, same result, asked in
  the direction a database can cost.

  Nothing about how work is marked has changed, and no setting needs touching.

- **A grouped listing is no longer slower than the one it replaced.** Splitting an answer into
  columns rendered each column separately, and rendering is where a page loads the batch of
  work-readiness lookups every row needs — so a four-column board ran that batch four times.

  Measured at the size of a real instance (1,497 tasks): 63 database questions and 144 ms,
  against 79 ms for the same listing unsplit. It now asks 27 and takes 69 ms — **faster than
  before splitting existed**, because four narrow queries beat one scan of everything.

  No index was involved and none would have helped; both plausible ones were built and
  measured and neither moved the figure.

- **A parked question is on the agenda of whoever owes the answer, and nobody else's.**
  *Waiting on you* held every question that had been assigned to nobody, so on an instance with
  more than one person it showed everybody the same list — including questions meant for a
  colleague, under a heading addressed to the reader.

  It now means what it says: a question assigned to you, or one you are holding. A question
  nobody has been given appears among the work nobody has taken, still marked as needing an
  answer, rather than at the top of the page addressed to somebody who never agreed to it.

  Assigning a question to yourself, or claiming it, puts it back at the top exactly as before —
  on an instance of one person or of ten. Every other section is unchanged: an agenda still
  offers work nobody has taken, because that is what it is for.

- **The plugin's skill tells an agent to revise a body rather than correct it underneath.** An
  agent whose plan turned out to be wrong would leave the plan where it was and append a comment
  saying so — sometimes several, ending in one that told you to disregard everything above it.
  You only find that out after reading the thing you were about to be told to ignore.

  A body now says what is true, and a comment says what happened. When a conclusion changes, the
  body is edited and the change is described afterwards. The previous text is recorded either
  way, so nothing is lost by replacing it.

- **A listing of one row says what is true of it.** Every column vanished when a search or a
  listing came back with a single row, so the page you are most likely to act on was the one
  that told you least:

  ```
  before:  #42  Cache the roster
  after:   #42  !4/2  2h  Cache the roster
  ```

  The same item and the same command. The rank, the estimate and whether anything was blocking
  it were dropped as soon as the search matched only one thing, and nothing said so.

  A column is hidden when it says the same thing on every row, which is a statement about the
  contrast *between* rows — and one row has no contrast to lose. What a single row still hides
  is anything nobody chose: the default type and the Inbox are not facts about an item, so a
  first task on a new installation looks exactly as it did.

- **Going back below the release that introduced events refuses while anything still is one**,
  instead of quietly leaving those items pointing at a type that no longer exists.

  The migration said it would refuse, on the grounds that the database would stop it. That is
  true on PostgreSQL and was not on SQLite, which is the default and what `subroutine init`
  gives you: foreign-key enforcement has to be switched off while a migration runs, because
  that is the only way SQLite can rebuild a table. So the two backends did opposite things and
  only one of them said so. The migration counts the rows itself now, before it deletes
  anything, and names how many items are in the way.

  You are only affected if you downgrade, which nothing does for you.

- **A migration that leaves any row pointing at a row that is not there now says so**, naming
  the two tables, rather than finishing quietly and letting you find out later.

- **The Complete button sits at the right edge of a row again**, so the actions line up in a
  column instead of starting wherever the last chip left off. Lost by the same edit as the row
  separator below.

- **Rows in the browser have a line between them again.** A stylesheet comment sat between a
  selector and the rule it belonged to, so the rule that draws the separator matched nothing at
  all — on every list, board and agenda since 0.7.6. Nothing failed, because a stylesheet
  cannot report a rule that fits no element. Rows ran together, which was hardest to read where
  one item takes several lines.

- **A version conflict no longer tells a terminal to look in a response it does not have.**
  Losing a race said *"Re-read the item — the current one is in this response — merge your
  change into it, and send it again."* That is true over HTTP, where the 409 really does carry
  the current item; at a terminal, and for an agent on a local connection, there is no response
  to look in and nothing above the message shows the item.

  The promise moved to the layer that keeps it rather than being dropped, so an HTTP caller
  still gets the sentence and still gets the entity to merge against.

- **`db upgrade` says that the backup it takes is never removed.** It takes one before every
  upgrade and prunes nothing, so on a machine that upgrades often the copies accumulate with
  nothing to notice — until the disk fills, and the symptom is the database refusing writes
  rather than anything pointing at backups.

  It now says so, and says the other half nobody would guess: `subroutine db backup --keep N`
  prunes the whole backup directory by age, so it counts these alongside your routine copies —
  which means an hourly timer can delete the rollback point for the upgrade you did yesterday.
  Both facts are worth a sentence at the moment the copy is made.

  Bounding the growth properly is a retention rule rather than a flag, and it is not this
  change: passing a `--keep` to the upgrade would delete your *routine* backups as a side
  effect of upgrading, which an upgrade may not do.

- **Nine refusals named a database column instead of the field you can send.** Giving a
  document a parent in another project was refused with `"field": "parent_id"`; the endpoint
  accepts `parent`. So did superseding across workspaces (`supersedes_id`), a token expiry
  (`expires_at`), an unreadable estimate (`estimate_minutes`) and a reminder
  (`reminder_minutes`) — each naming something that earns a second 422 from `unknown_field`,
  about the very field the first refusal told you to use.

  All nine now name what the endpoint accepts. A new check reads every field name written
  anywhere in the domain and compares it against every name any endpoint takes — in a body, in
  the query or in the path — so a refusal nobody has ever triggered is covered as well as one
  that has a test. Dates were already right, since 0.8.5.

- **An estimate is confirmed back in the unit you wrote it in.** `subroutine add "M1 milestone
  ~40h"` answered `(read ~1d 16h)` — the same length of time, said in a unit nobody plans a
  milestone in, where a day means twenty-four hours rather than a working one.

  Worse, that line could not be typed again. The estimate shorthand takes no space, so
  retyping `~1d 16h` set a **one-day** estimate and left `16h` in the title — and `~90m`, which
  came back as `~1h 30m`, did the same thing. The line that exists to show you what was
  understood was the one line you could not act on.

  Now `~40h` reads back `~40h`, and `~1h30m` reads back `~1h30m`. Everywhere a duration is
  *displayed* rather than confirmed — a listing, `show`, `estimate_human` in the API — is
  unchanged and still says what it came to.

- **Two refusals told you to run a command that does not exist.** Putting a document under a
  parent in another project said to move it with `subroutine doc move`, and taking somebody out
  of a workspace said to see who is in it with `subroutine workspace members`. Neither has ever
  been a command, so anybody who followed one was refused a second time — about an unknown
  command rather than about the thing they were doing, with no reason to think the first answer
  had been wrong.

  Both now name something real: `subroutine document edit <ref> --project <key>` moves the
  document, and the membership one says what to check instead of promising a listing the
  terminal does not have. A new check reads every command named in a message and asks the
  program whether it answers to that name, so this particular kind of dead end cannot be
  written again.

- **`whoami` says when it could not compare two versions, instead of saying nothing.** A
  version it cannot put in order — anything built from source, `0.8.3.dev60+gb22d6a98a` — was
  not compared at all and printed nothing, which is exactly what agreement printed. So a
  program five minor versions behind the instance it was driving read as a clean bill of
  health:

  ```
  Program 0.8.3.dev60+gb22d6a98a, instance 0.8.8.dev6+g65d708f66, schema a986838fadc4.
  A development build's version is fixed at install time rather than describing the code
  it runs, so it cannot be ranked — the program has not been compared with the instance.
  ```

  It still claims nothing about which is newer, because the string genuinely is not evidence
  about the code an editable install runs. What changed is that a comparison nobody made is
  no longer reported the same way as one that was made and passed. Released installs are
  unaffected: plain version numbers are ranked as before.

- **`db restore` says what it cannot read instead of crashing.** Pointed at a backup file the
  process has no permission to read, it raised an unhandled error and wrote a crash report
  asking you to open an issue. It now refuses by name:

  ```
  'subroutine-default-20260830T214923Z.sql' could not be read: Permission denied.
  Check the file is readable by the account running this. A backup copied from another
  machine, or written by a different service, often is not.
  ```

  This is the moment it matters most — a restore is what you run when something has already
  gone wrong, and a dump copied between machines or pulled from storage as another user is
  exactly when permissions are wrong. All three of the readers that open a dump are covered,
  not only the one that was reported.

- **A repeating item no longer moves its whole series when a save changes no day.** Re-dating
  one occurrence in a different timezone shifted the series onto that occurrence's date — a
  week, in the case this was found on — because a move of less than a day rounds to nothing
  on a whole-day date, and "moved by nothing" was being read as "was set from nothing".

- **A captured line came back with its punctuation moved, or missing.**

  Three faults in one grammar, and the worst of them deleted something you had typed:
  `Ship it #ops. Then rest` was captured as `Ship it Then rest`, a sentence boundary gone and
  a capital stranded in the middle. `Ship it by friday, then rest` gained a space in front of
  the comma. `Buy milk, tomorrow` kept a comma with nothing left after it.

  One rule covers all three: a separator with nothing on one side of it is not a separator.
  Nothing is tidied where nothing was read — `Buy milk,` typed with no date in it keeps its
  comma, and a space you put before your own comma stays where you put it.

- **A date written with its weekday could be stored a week early.**

  `Ewa music testing on Friday 18th September` stored **11 September** — also a Friday — and
  left `18th September` sitting in the title. The weekday won, the date was never read, and
  the echo confirmed a successful parse: the row named one day, the title named another.

  The date decides and the weekday confirms it, which is what the two words mean together in
  English. A weekday that contradicts its date is refused by name, and both are left in the
  title rather than one of them quietly winning.

- **A search term that could not be read as a filter was answered with no explanation.**

  A search line can carry terms — `type:bug urgency>3 deploy` — and a term naming a field that
  cannot compare that way is searched for as **text** instead. Which term that was has always
  been on the response, and no surface showed it. So `created_at:today` came back as rows
  matching those literal words, and when nothing matched you were told only that nothing
  matched.

  The terminal, the agent tools and the browser all say it now, in one wording rather than
  three: *'created_at:today' was searched for as text: 'created_at' does not compare that way.
  It takes gt, gte, lt, lte.*

  An ordinary search is still told nothing — `15:30` is a time, not a field called `15`.

- **The page that said a project was prioritised offered no way to stop.**

  The agenda at `/` and a project's own agenda both said *…is prioritised, so its work rises
  here* and gave you nothing to do about it; the only control was on the list view, under a
  different sentence. Both carry *Stop prioritising* beside that sentence now.

  A list narrowed to one project while a different one is raised offers both acts, which are
  not the same: stop the raised one, or move the priority here.

- **`Updated` on an item's page said the same thing all afternoon.**

  It rendered an instant as a bare day, and `Updated` moves for a status, a rank or an
  assignee — so an item touched three times in one afternoon reported the same value each
  time. It carries its clock now.

  Rows that name a *day* are deliberately unchanged: `Starts: 1 Sept 2026` means somebody said
  a day, and printing `00:00` beside it would invent a precision nobody chose.

- **A search result at `/` did not say which workspace it came from.**

  A page scoped to a workspace or a project labels a hit `projects/superintendent`; the same
  search across everything labelled it bare `superintendent`, so two of the three ways to run
  one search disagreed about where the answer lived. The browser had implemented the
  convention and had nothing to read — every row published a workspace id and never its name.

- **Two help texts described something other than what the command takes.**

  `--filter` said *Narrow by date* long after it grew ranks, durations, references and
  is/unset conditions — so the one surface a person reads before typing named about a quarter
  of what it accepts. `project create --help` taught a key rule that had been replaced,
  refusing hyphens and sixteen characters where the rule now allows interior hyphens and
  thirty-two.

- **`--body -` set a document's body to a hyphen.**

  `cat notes.md | subroutine doc edit 1024 --body -` stored the literal character. A lone `-`
  means standard input, which is what it means everywhere else on the machine.

### Changed
- **`is not` on a rank now includes the work nobody has ranked.**

  `urgency.ne=3` compared the column and skipped every task with no urgency set, because a
  comparison against a column that holds nothing is neither true nor false. An unranked task is
  certainly not one of the ones you said were 3. Both readings are available: `urgency.ne=3`
  is *everything that is not 3*, and `urgency.ne=3 urgency.is=set` is *the ranked ones that are
  not 3*, because two comparisons about one field are asked together. Applies to `importance`,
  `urgency` and `estimate_minutes`.

- **A document is superseded once, and a supersession cannot come back round to where it
  started.**

  Both were guarantees the old `supersedes` column carried and neither survived its becoming a
  link. Two documents could claim to replace one, and every surface draws supersession from
  both ends — so *which one is current* had two answers. A ring was accepted too, which leaves
  nothing in the chain current at all. Both are refused by name, and the refusal says what
  already took the place. Deleting a replacement still frees it, so changing your mind works as
  it did.

- **A backup directory holds three kinds of copy, and each now has its own lifetime.**

  > **`db backup --keep N` counts routine backups only.** It counted every copy in the
  > directory, so the number named the whole directory; it now names your routine backups and
  > the directory can hold more files than it says. A crontab keeps working unchanged.

  Three things write backups and only one of them is something you asked for. `db backup` takes
  a routine copy; `db upgrade` takes a rollback point for the upgrade it is about to attempt;
  `db restore` takes a safety copy of what it is about to replace. They shared one counter, and
  that was wrong in both directions at once. An hourly `--keep 24` reached back a day and
  deleted the rollback point for the upgrade that had gone wrong the day before — the copy you
  want precisely then — while nothing ever removed a rollback point at all, so one accumulated
  per upgrade for ever until the volume filled.

  Each kind is now counted separately. **Your routine backups are still removed only when you
  ask**, which is unchanged and is the point: what the program bounds automatically is what the
  program took on its own initiative, never what you did. An upgrade keeps the newest
  `backup_keep_upgrades` rollback points, three unless you say otherwise, and can no longer
  reach a routine backup — the obvious fix of passing a `keep` to the upgrade would have
  deleted twenty-seven of your thirty nightly copies as a side effect of upgrading. A restore's
  safety copy lives a week, measured by age rather than count, because what it protects against
  is a restore that turns out to have been the wrong one, and you find that out on a human
  timescale.

  What a copy is for is recorded in the small `.counts.json` written beside it, so **no
  filename changes** and every existing backup still restores. A copy taken before this says
  *purpose not recorded* and counts as routine, which is the reading that keeps more than it
  deletes — so a pile left over from past upgrades stays until you clear it with a deliberate
  `db backup --keep N`. `db backups` says what each copy was taken for whenever they are not
  all routine, which is where you will see that pile for the first time.

  This governs the copies on the machine. Anything shipping backups off the node keeps its own
  retention, and the two are separate mechanisms.

- **Every card says what it is in a fixed place — its number, whether it is work or a
  document, and what sort of thing it is.**

  A board or a list mixes tasks and documents, and nothing on a card said which. The type was
  there — `bug`, `decision`, `finding` — but knowing that `spike` is work and `finding` is not
  is a convention with no instructions: twelve types, six a side, and you had to have learnt
  them. What type it was sat in a chip below the title, among the project, the tags and the
  priority, so the two halves of *what is this* were in two places and neither was aligned.

  Each card now opens with one strip:

  ```
  ☑ #42  TASK  🐞 BUG
  A board offers dragging only to a reader who may write it
  ```

  A document reads the same way, with its own glyph and the word `DOCUMENT` in place of
  `TASK` — so the two are told apart by two differences rather than by one absence.

  Each half opens with its own picture, and the type's is what separates the two words — so
  nothing on the strip is there only to be punctuation. The leading glyph is a fixed width, so
  the number starts in the same place on every card
  whatever it is, and the title has the line to itself. On a board that is the larger half of
  the change: the number used to flow inline ahead of the title, so a title began at a
  different place depending on whether it wrapped.

  **The type is shown only when somebody chose it.** A card whose type is its kind's default —
  `task`, or `note` for a document — ends at the kind, because the strip has just said it. A
  `bug`, a `decision` or a `spike` still says so.

  **An item's own page opens with the same strip**, so what you read on a card is what you
  read on the page you reach from it. It replaces a heading that ran the number and the title
  together.

  It costs about a fifth of a column's height on a board, measured at 25 cards a column, and
  buys a card that answers *what is this* without being read.

- **The agenda shows what is overdue second, under what is happening today.** It was fifth,
  below *In progress*, *Waiting on you* and *Waiting on somebody else* — which on a busy day
  put the late work off the first screen entirely, and on a phone about two screens down.

  **The sections are disjoint in the order they are listed, so this moves rows as well as
  headings.** A task whose deadline has passed is now reported as overdue even when it is
  started, parked on an answer, or held up by somebody else's item; before, whichever of those
  sections came first claimed it. Each row still carries its own marks wherever it lands.

  One exception is unchanged: something planned for today is still shown under *Today* unless
  its deadline has also passed, in which case it is late.

- **A milestone's links no longer push its description off the screen.** An item's links sit
  above its body, which is right — they say what binds the work. But a milestone with eighteen
  of them put the description a screen and a half down, so the page opened on a wall of
  references and nothing else.

  The first five are drawn now, with a line beneath them saying *Showing 5 of 18 links* and a
  control that shows the rest. Which five is not arbitrary: links are already ordered
  outstanding first, so what you see is the work that is left. The heading still counts every
  link, so *(4 of 18 blockers done)* is unchanged.

  Your choice is remembered by the browser, so revealing them, following one and coming back
  leaves them revealed. Items with five links or fewer — most of them — are untouched.

- **Headings in the browser are the size a heading should be.** Every section heading — the
  board's columns, the agenda's buckets, and *Links*, *Comments* and the rest on an item — was
  set smaller than the text underneath it, in grey capitals. On an item page that meant a
  heading you had typed in a description outranked the page's own structure.

  They are now a step above what they head, in ordinary sentence case, with a line marking
  where each section begins. A comment says who wrote it at the size of the comment rather than
  in the smallest type on the page, and two comments have room between them instead of the
  hairline a one-line reference gets.

- **Work happening today is the first thing on the agenda.** The day's own work sat below
  *In progress*, *Waiting on you* and *Waiting on somebody else*, so a handful of parked
  questions pushed what is actually happening today down the page.

  Two sections deliberately keep their rows rather than losing them to it: something that is
  late still reads as late rather than as ordinary work for today, and an occasion still
  appears under its own heading.

  One consequence worth knowing before you look: a started task with a planned day now appears
  under *Today* rather than under *In progress*, so *In progress* no longer lists everything
  that is in progress. Nothing is hidden by that — the row moves up the page, not off it.

- **Work filed under something that cannot start is no longer offered as ready.** Readiness
  read `blocks` links and never looked at the parent axis at all, so a sub-task of a blocked
  milestone came back from `--ready` while the milestone itself was correctly missing from the
  same listing — and the offered row printed `^6`, naming the very parent whose state it was
  ignoring.

  Two rules, decided together:

  - a task filed anywhere beneath a blocked task is not ready, at any depth;
  - a task with unfinished sub-tasks is not ready either — it is a container, and the work is
    the sub-tasks. Finish them all and it comes back, which is the question being put to you
    rather than something the product decides. Nothing marks a parent done for you.

  **Nothing is deleted or hidden anywhere else.** Held-back work stays in `list`, on the board
  and in `show`, and a listing marks it `blocked` for the same reason `--ready` hides it — so
  what is filtered and what is labelled cannot disagree.

  **And a readiness listing says how much it held back**, because *there is nothing to do* and
  *all of it is waiting on something above it* are otherwise the same empty page:

  ```
  $ subroutine list --ready
     #2  Loose leaf
     #1  Groundwork
        2 more things waiting on something they are filed under.
  ```

  The agent tools say the same thing in their own words, and `page.held_back` on
  `GET /v1/tasks?ready=true` carries the number — null, not zero, on any listing that did not
  ask, because *held nothing back* and *was never asked* are two different answers. Only the
  inherited half is counted: a parent with unfinished sub-tasks was never work, so its absence
  needs no explaining.

  This matters most to the caller who cannot check: `ready=true` is what an agent asks when it
  has no other context, and it could previously hand back work from a milestone whose
  foundations did not exist.

- **The document commands are called `document`, which is the word every other surface uses.**
  The agent tools call it `subroutine_document`, the API calls the collection `/v1/documents`,
  and the terminal called it `doc` — so `subroutine document --help` answered *"Did you mean
  'comment'?"*, which writes a different kind of record entirely.

  ```
  subroutine document create "Why we dropped the queue" --type decision
  subroutine document edit 42 --title "What we settled, and why"
  ```

  **`doc` still works and always will.** It is a hidden synonym now, exactly as `ls` is for
  `list` — the real word in the help, the abbreviation out of the way and still typed by
  everything and everyone that already types it. Nothing you have written down stops working.

- **`unlink` no longer removes every link between two items.** Two items can be joined more
  than one way — one relation gating work, another a note about neighbours — and undoing
  "the link" between them removed both, reporting a single line that named the item rather
  than what went:

  ```
  $ subroutine unlink 42 7
  #42 has more than one link to #7, so this would remove more than one thing.
  Say which with --type: blocks, relates-to.

  $ subroutine unlink 42 7 --type blocks
  Unlinked: Blocks Changelog
  ```

  > **This refuses where it used to act**, so a script undoing links between a pair joined
  > more than one way will now stop. Nothing is removed when it refuses. Pairs joined a
  > single way — nearly all of them — are unaffected and still need no `--type`.

  You still do not have to say which kind in the ordinary case, and that is deliberate:
  having to remember the relation is what leaves a wrong link in place. The report now names
  the relation as well as the item, so a removal says what it withdrew.

- **A filter that names no operator is refused instead of ignored.** `--filter status=open`
  and `filter={"status": "open"}` were accepted and dropped, so the listing came back
  unnarrowed and nothing said the question had not been asked:

  ```
  $ subroutine list --filter status=open
  'status' is not a filter.
    filter: A filter is written field.operator, and 'status' has no operator.
      Write it as field.operator=value, like created_at.gte=yesterday.
  ```

  > **This turns a silent no-op into a refusal**, so a script that has been passing a filter
  > with no operator will now stop rather than quietly return more rows than it asked for.
  > The rows it was getting were never narrowed, so nothing that relied on the old behaviour
  > was getting the answer it looked like it was getting.

  A filter that names a field the listing does not have is unchanged — still refused by name,
  with the fields it does have. Query parameters over HTTP are unchanged too: `status` there is
  a real parameter of the endpoint, and undeclared ones have been refused by name since 0.8.4.


- **A browser you are using stays signed in.** The fortnight is now counted from the last time
  you used it rather than from the moment you signed in, so a browser or an installed app in
  regular use does not sign you out on a schedule. Nothing to configure, and existing sessions
  get it on their next request.

  **What it was built for is unchanged**: a device somebody else has stops working a fortnight
  after they took it, because the person it was taken from is no longer the one using it. What
  has gone is the fortnightly sign-in it was charging everybody who *was* using it.

  There is deliberately no maximum age on top of this, so a session in daily use lasts
  indefinitely. `subroutine login revoke <name>` still ends every browser and installed app
  somebody holds, at once, which is what a lost device needs.

## 0.8.7 — 2026-08-30

### Fixed

- **`doctor` now says a signing key is missing where other people reach the instance, instead
  of calling it fine.** With `dev_mode = true` and no `secret_key`, a cursor is signed with a
  value made up per process, so every listing in flight fails when the process restarts. On a
  laptop that is the smaller price and is still reported as an ordinary fact. With `public_url`
  set — this instance telling the world where to find it — the cost lands on readers who cannot
  see the cause and did not choose the setting, and it is reported as needing attention.

  Nothing is refused and nothing stops starting. Since the development key became unguessable
  there is no security fault here to turn down; what is left is a reliability cost, and stating
  a cost is what this command is for. Setting `secret_key` clears it.

  > **`doctor` may exit non-zero where it did not**, on an instance with `public_url` set,
  > `dev_mode` on and no `secret_key`. It is documented as the last line of an update script,
  > so such a script will report a failure it did not before. The remedy is one setting, and
  > `subroutine init` writes it.

- **The link a citation suggests is no longer proposed backwards when you read it from the
  document.** `show` on an item whose prose cites a decision offers a command that confirms the
  link; the command was built with a fixed argument order, which is right from the work and
  reversed from the decision. Confirming it wrote a real edge saying the task documented the
  specification.

  It was invisible where it mattered: *Read first* renders a governing link the same way
  whichever direction it runs, so the work item looked correct and only the decision's own page
  disagreed. On the agent surface the label and the call it sat above contradicted each other in
  one answer — `Documents  #2` over a call making `#2` the document.

  Links already made are untouched. An edge confirmed from the wrong end before this can be
  removed with `subroutine unlink` and made again.

- **A workspace nobody has written in is no longer told about drafts it does not have.**
  `subroutine://conventions` explains an empty index, and the explanation was written for a
  workspace holding documents none of which is in force — so on a new installation it named a
  draft, and a convention that predates the reader, about documents that do not exist. The two
  kinds of empty now get their own answer.

- **A description or a document's body is now held to the same rule as a title.** The entry
  below said control characters were refused everywhere; they were refused in every field with
  a declared width, which is every title, name, key and label — and not in free prose, which
  has no width and so was never measured. So a NUL in a task's description was `500` on
  PostgreSQL, stored on SQLite, and enough on its own to strand `db copy` between them. The
  same divergence, one column type along.

  Prose is checked for characters and not for length: there is no cap on a description or a
  body, and adding one to reach the character rule would be a second change nobody asked for.

  > **A value that used to be accepted is now refused.** A description, a document's body or a
  > project's or workspace's description carrying a control character answers `422` where it
  > answered `500` or succeeded. A tab and a newline are unaffected; so is length. Rows already
  > stored are untouched.

- **Six control characters are refused in a title, where they were quietly turned into a
  space.** A one-line field has its whitespace collapsed, and Python counts VT, FF and
  FS/GS/RS/US as whitespace — so those six were gone before the check that would have refused
  them, while the same six were refused in a comment, which does not collapse. One rule, two
  answers, decided by which field it was asked about.

- **`doctor` no longer says a machine's listings will fail when nothing on it serves one.** A
  page cursor is signed by whatever holds the database, so on a machine whose only connection
  is a server elsewhere there is nothing here to sign with and nothing here that signs — but
  a missing `secret_key` was reported as needing attention anyway. That is the ordinary state
  for anybody handed a token who never runs `init`, which is also the person most likely to run
  `doctor` and least able to judge the answer. The absence is still reported, as a fact. An
  instance that holds its own database and has no key is unchanged: it still needs one, and
  still says so.

- **Searching for `#tag` finds the work carrying it.** A tag is a join row and search reads
  columns, so the sigil was whatever the backend made of it and never a tag — on PostgreSQL's
  indexed backend `#research` was lexed down to the bare word `research` and silently answered
  a different question; on the `like` backend it was a literal substring that capture had
  already taken out of the title, so it answered nothing. A search made entirely of tags now
  finds what carries them **and** anything whose text mentions them, on every surface that
  takes a search: the terminal, the API, the agent tools and the browser's search box. A bare
  word still does not match a tag, and `#42` is still a reference. `explain capture` says how
  to get a tag back out.

- **`--tag` works on an instance with more than one workspace.** A listing reads across every
  workspace you can reach, and a tag belongs to one — so a workspace that had not got the tag
  refused, and the refusal took the whole listing with it, including the rows from the
  workspace that did. What it printed, `No tag called 'ui' is used here`, was false twice over.
  A tag that exists nowhere is still turned down by name, which is what that message is for.

- **A status or a link type refuses a name that will not fit the column, or carries a control
  character.** These were the one family of vocabulary writers with their own length check
  instead of the shared one, so they never inherited the character rule added in the previous
  release — a label containing a NUL was stored on SQLite and refused by PostgreSQL, which is
  what strands a `db copy`. An over-long key or label now answers `413 payload_too_large`
  rather than `422 invalid_field_value`, which is what every other over-long field in this API
  has always answered.

  > This is a behaviour change on `POST`/`PATCH` of `/v1/statuses` and `/v1/link-types`. A
  > client branching on the status code for an over-long value sees 413 where it saw 422.

- **A credential's title is measured where it is stored.** The check was applied by the
  function that issues a token rather than by the one that writes the row, so it depended on
  every future caller remembering.

- **A development instance signs with a key nobody else has.** With no `secret_key` and
  `dev_mode = true`, the signing key was a constant published in this repository — and nothing
  refused that combination on an instance reachable from outside. It is now made once per
  process and cannot be guessed. The cost is that pagination cursors do not survive a restart
  on such an instance, which is a reason to set `secret_key` on anything serving real readers.

- **A collection that limited nothing says so.** Six listings that are returned whole and
  refuse `?limit=` reported `page.limit` as the number of rows they happened to return, under
  a name that means something else. It is `null` there now. `has_more` and `next_cursor` were
  always correct and are unchanged.

- **Every listing says what `limit` does.** Four of the seven documented that a value above
  `max_page_size` is served rather than refused, and three said only *"How many to return."*
  The sentence is declared once and used by all of them.

- **`doctor` says something when a setting is dangerous rather than merely reporting it.** Its
  job is to say whether an installation is coherent, and it validated nothing — so an instance
  handing any page on any site a signed-in session closed with *"Nothing here needs attention"*,
  word for word with a healthy one. It now reports what is in force about exposure, and calls
  an open `cors_origins` and rate limiting switched off on a published instance faults. `serve`
  prints a line about the first of those at startup.

- **A query parameter that will not convert refuses in the same voice as everything else.**
  `?ready=maybe` answered *"Input should be a valid boolean, unable to interpret input"* and
  named no spelling that would work. The twelve `bool` and `int` query parameters now say what
  was wrong and what to send, with the field and the code unchanged.

- **A pagination cursor is bound to the listing that issued it.** `/v1/tasks` and
  `/v1/documents` share a default ordering, and a cursor carried the ordering's shape but not
  which collection it came from — so one was accepted by the other and answered `200` with rows
  silently missing. An agent paging several listings in one loop could read a short collection
  as a complete one. A cursor from elsewhere is now refused exactly as a tampered one is.

  > **Cursors issued before this upgrade will be refused.** The remedy is the one every bad
  > cursor already has: start the listing again.

- **An agent's tool results carry no terminal instructions.** A title containing an ANSI escape
  reached `content[].text` intact, where a client renders it into a terminal — while the same
  title printed by `subroutine list` had them removed. Both surfaces now use one rule.

- **`max_hierarchy_depth` does something.** It was published by `config show` and by
  `/v1/meta`, and named in the refusal you get when a tree is too deep — *"Move it somewhere
  shallower, or raise max_hierarchy_depth"* — while every enforcement site used a hardcoded ten
  and nothing read the setting at all. Raising it now raises the limit. It is bounded at 26,
  which is where a materialised path stops fitting its column.

- **Nine numeric settings refuse a value that would break the instance.** `default_page_size`,
  `max_page_size`, `max_body_bytes`, `max_hierarchy_depth`, `port`, the three `rate_limit_*` and
  `request_timeout_seconds` all took any integer. Zero was the bad one in each case that
  mattered: both page sizes at zero answered every listing with an empty list and reported
  nothing wrong, so the instance read as empty rather than as misconfigured, and a negative
  timeout started the server, passed `/healthz` and failed every read.

  > **An instance whose configuration holds one of those values will now refuse to start,
  > naming the setting.** That is the intended behaviour — every such value was already
  > producing a broken instance — but if you have set one deliberately, change it before
  > upgrading. Lower bounds only: a large value you chose on purpose is unaffected.

- **A title that will not fit its column is refused on both backends, and control characters
  are refused in every text field a caller can write.** Two credential paths — `POST /v1/tokens` and `POST /v1/calendars` —
  skipped the check the six other title-bearing endpoints use, so an over-long title was
  `201 Created` on SQLite and `500` on PostgreSQL. Worse than either: the row SQLite accepted
  could not be copied to PostgreSQL afterwards, so one long title stranded `db copy` with a
  message naming no table, column or row.

  A control character now behaves the same way, for the same reason and one more. PostgreSQL
  refuses a NUL in a text field and SQLite stores it, so the same migration was poisonable by a
  single stray byte; and a real `ESC[31m` survived storage and reached an agent through MCP,
  whose output a client renders into a terminal. Tabs and newlines are unaffected.

  > **A value that used to be accepted is now refused.** If you have been sending titles longer
  > than 128 characters to `/v1/tokens` or `/v1/calendars`, or text carrying control characters
  > in any field a caller can write, those requests answer `413` or `422` instead of
  > succeeding. Rows already stored are untouched.

- **A refusal about a document no longer sends you after a task permission.** There is
  deliberately no `document:write` — a document is written with `task:write` — so a caller who
  asked to create one was told to obtain a permission named after something else. Refusals now
  say `'task:write' (tasks and documents)`, using the description `whoami` already prints.

- **Restoring a backup no longer widens the database's permissions.** The staged copy carried
  the backup file's mode onto the live database, so restoring one that arrived group-readable
  from a shared volume left every task, comment and token hash readable by every account on the
  machine. The database is made owner-only after a restore, as it already was after `init`,
  `db upgrade` and `db copy`.

- **A date offset past the end of the calendar is refused by name instead of failing.**
  `due: "today+99999y"` returned a 500 — there are only years 1 to 9999 — and so did the same
  expression written into a captured line, which is the path agents use most. It is now the
  same 422 that `today+1x` and `now++1d` have always produced. Elapsed units overflow the same
  way and are covered too.

- **A timezone sent with a task is checked when it arrives.** An unknown identifier was stored
  unvalidated, and the row could then never be given a date: every attempt was refused for the
  *stored* zone, naming a value the caller had not sent, and correcting the zone on its own
  does nothing. Only deleting the task cleared it. The workspace, the user and the instance
  were already checked this way.

- **A span written as two bare days is read as one pair, so a long weekend no longer finishes
  before it begins.** `subroutine plan 42 friday --until monday`, written on a Saturday, was
  refused with *"It cannot finish before it starts"* — because a bare day means the soonest
  such day counting today, and read separately the Friday was six days off while the Monday was
  two. The same happened to written dates: on 29 August, `28 august` means next year's and
  `30 august` means tomorrow.

  The end is now counted from the start whenever both were written that way. Only that case
  changes: a mixed pair, an ISO date, an offset, or an end given on its own all read exactly as
  they did, because there the two ends were never one phrase.

- **Two of the examples on `subroutine add --help` can be run.** One passed `--due`, which
  `add` has never had — a date goes in the captured line — and the other set a repeat with no
  day to repeat from. They were the two the paragraph beneath them exists to explain.

- **A feed read from its newest end goes as deep as it was asked to, over HTTP as well as
  locally.** `subroutine changes --limit 500` returned 200 rows on a connection made by
  address and 500 on a local one, from the same command against the same instance. The CLI
  sets *start at the newest* whenever no `--since` was given, so this was the first-look
  call rather than an exotic one.

  It was short for a real reason: reading from the newest end, `has_more` means there are
  *earlier* events, and `since` is a floor — so there was no way to ask for them, and
  following forwards anyway would have found nothing and turned a correct `has_more: true`
  into `false`. `GET /v1/changes` takes `?before=<seq>` now, an exclusive upper bound that
  composes with `since`; together they are a range.

- **An empty vocabulary says why it is empty.** `GET /v1/meta` with no workspace named
  answers `200` with a populated `workspaces` list and four empty maps — `statuses`,
  `item_types`, `link_types` and `tags`. That is deliberate and unchanged: a client's first
  call is often this one, before it knows what workspaces exist, so refusing it is a loop.

  What was missing is that nothing related the two facts. `statuses: {}` is exactly what a
  fresh single-workspace installation says, so a reader took it to mean this instance has no
  custom vocabulary and acted on it — from the one endpoint whose purpose is preventing that
  guess. The response now carries `vocabulary_not_shown`: null when nothing was withheld, and
  otherwise a sentence saying why and how to ask again. A client can branch on it without
  parsing prose, and it is absent on any installation with one workspace.

  The name is the one the MCP resource has used for this since 0.6.x, so the two channels
  answer one question with one word.

- **Adopting a checkout works out the workspace from the project it was given.**
  `subroutine use --here --project web` refused for want of a workspace on any connection
  reaching more than one, with no stored context and no marker — on an instance where the
  named project was in exactly one of them. That is the command the plugin skills prescribe
  for adopting a repository, so the first thing an agent was told to run was the thing that
  did not work.

  It resolves silently where one workspace holds the key, and where more than one does it
  now names *those* rather than every workspace there is. A key nothing holds says where it
  looked, which *"there is no project 'web' here"* could not.

- **Deleting one turn of a repeat says the repeat is still there.** Deleting the row you can
  see is what somebody reaches for when they mean *stop this repeating*, and it went through
  in silence — leaving the repeat itself present, drawn by no listing and no agenda, and
  unable to produce another, because the next occurrence is minted when the last one is
  *finished* and the only finishable row had just gone to the trash.

  The confirmation now names the repeat and the command that ends it. It deliberately does
  not say the item will come back, because it will not. `delete` on the repeat itself was
  already turned down by name; this is the same fact told from the other end.

- **A sentence containing the word "every" is no longer told how to phrase a repeat.**
  Filing *"Every piece of the browser's state lives in one function"* left the title alone,
  correctly, and then offered *"not a repeat this understands — try 'every day', 'every 14
  days'…"* about a repeat nobody had written. The recurrence pattern matches the word
  anywhere in a line, so any sentence holding it had its next word swallowed into a candidate
  phrase and quoted back.

  A phrase that cannot be read **and** has words after it is now left in silence: nothing was
  taken, nothing was changed, and every word is still in the title. One at the end of a line
  is still reported, and a phrase that *does* read — *"A view somebody uses every day can be
  saved and shared"* — still says why it was treated as prose, because for that one the
  advice to move it to the end is true.

- **A calendar feed no longer grows without limit for a series somebody skips by
  deleting.** Every occurrence a repeating item ever had deleted was named as an `EXDATE`,
  including slots years outside the window the feed is otherwise bounded by. The output was
  never wrong — a client ignores an exclusion for a slot it is not expanding — so what this
  fixes is the size of a body that a calendar client polls. Both halves of the exclusion,
  moved and deleted, are bounded by the feed's own window now.

- **A planned day can be taken off again from the terminal.** `subroutine plan 42 ''` now
  clears the start, the way `--until ''` has always cleared the end on the same command.
  Before this the only route was `PATCH {"starts": null}` over HTTP: the day argument
  defaulted to empty, so *left out* and *cleared* were one value and the empty one prompted
  for a day and then aborted. Omitting it still asks, exactly as it did.

- **`--type` and the agent's type field list the types this installation actually has.**
  The vocabulary was written out by hand in six places — twice in `--help`, twice in a tool
  schema and twice in a model docstring — so every one of them had to be found and edited
  the day `event` was seeded. They are built from the seeds now. A stale list here is worse
  than untidy: it is the only place a person or an agent learns what may be sent, so it
  withholds a capability and offers ones that may not exist.

  **This does not yet reach a type a workspace added or renamed itself** — a derived list
  still names only what the seeds contain. What it removes is the copies.

- **`/v1/openapi.json` no longer hands a stranger pointers into a private tracker.** That
  document answers with no credential, and a rule has forbidden item citations in it since
  0.7.x — but the check walked the source for `@router.<method>` decorators, so it matched
  the literal text `router.` (missing four routes registered on a differently-named router)
  and read function definitions only (missing **every response model**, whose class
  docstring FastAPI publishes as the schema's `description`). Measured against the built
  document, a guard reporting zero was standing over **35 citing lines**, including several
  paragraphs of internal design argument attached to 24 schemas.

  The descriptions are rewritten to state the reasoning without the citation, and the check
  now reads the document the application actually serves — so routes, models and anything
  else it publishes are in scope, and a decorator's name cannot defeat it. A parameter
  description may still show `#42`, because `id_or_ref`'s own text is about how a ref is
  written.

- **An agent asking what projects exist is told where each one sits.** `subroutine_project`
  answered with a flat `key  title` list, so a workspace whose projects are a tree looked
  like fifteen peers and there was no way to tell a sub-project from a top-level one. The
  question it is usually asked for is *what should this new project's parent be*, which that
  answer cannot support. It is indented by depth now, with the key column padded so the
  titles line up — the same shape `subroutine project list` has always printed, from the
  same walk.

- **A listing with a real project and a bad status no longer says the project does not exist.**
  `subroutine list --project web --status nonsense` reported *"There is no project 'web' here"*
  about a project the caller had just listed. A project belongs to one workspace, so the task
  half of the listing has tolerated an absent project per workspace since a second workspace
  existed — and the document half never had that handler. It is reachable because a task listing
  resolves the status first and a document listing resolves the project first, so a bad status
  makes the task call fall through instead of skipping the workspace, and the document call then
  runs where the project does not exist. Both halves tolerate it now, and where both a bad
  vocabulary key and an absent project are seen, the vocabulary one is reported — it is true
  wherever it was raised, while the project one is false as soon as the key resolved anywhere.

- **A machine that only reaches a server stops being told to create a list it does not want.**
  `local` is in the roster whether it is declared or not, so on a machine that has never run
  `init`, every command answered *"no Subroutine instance has been set up here yet — run
  'subroutine init'"* above the real result. That is the wrong advice for exactly the person
  reading it: following it gives them a second, empty instance beside the one they were just
  onboarded to. `connections add` now turns `local` off when this machine has never had a list
  of its own — the same fact it already uses to decide where writes go — and says so in the
  sentence it already prints. Never when there is a local database, and never when `local` has
  been declared by hand.

- **`subroutine init` no longer builds a database nothing on the machine can reach.** On an
  installation whose `config.toml` turns the `local` connection off, `init` created the
  database, seeded it, reported *"Ready"*, and then the very command it suggested wrote to a
  remote instead — because a turned-off connection is dropped from the roster, so nothing could
  address what had just been made. It refuses now, before anything is created, naming the file
  and the line to change. Leaving `local` off is a perfectly good arrangement for a machine that
  reaches a server and keeps no list of its own; what was wrong was building a list for it
  anyway.

- **The skill no longer tells an agent to reconcile two identities with an environment
  variable.** Where the tools and the shell resolve different accounts, it offered
  `SUBROUTINE_TOKEN_<CONNECTION>` as the fix. That variable is read *before* a plugin's own
  token and an MCP server inherits its editor's environment, so on a machine whose shell holds
  a person's credential the advice replaced the agent's identity with theirs — and both
  `whoami` calls then agreed, which reads exactly like it having worked. It now reports the two
  accounts and leaves the judgement, saying that a split is sometimes the arrangement somebody
  chose.

- **A timezone mismatch no longer offers the wrong zone as the remedy.** `whoami` says when your
  account's zone and the machine's differ; the command it printed had *the machine's* filled in,
  so the only action it named was the one that is wrong for a person working away from their
  server. It names no zone now.

- **An agent is told what `private` means at the moment it makes a private project.**
  `subroutine_project` said *"Only members can see it"* — the same wording corrected on the
  command line — and its reply said nothing at all. It is the surface most likely to create one.

- **An agent can say a document is still a draft, and change its mind.** `subroutine_document`
  takes a `status` now, on writing one and on revising it — the underlying calls have accepted
  it for months and this tool offered it on neither, so an agent that wanted to hold something
  back had to fall through to a raw API call. What you write is in force at once, which is what
  `subroutine://conventions` delivers; a status held back is not. The answer says which state
  you got, when you asked for one.

- **Making a project private says what that means.** A private project is visible to whoever
  made it and to nobody else, permanently — nothing in the product adds a second person to one.
  `--private` said *"Only its members can see it"*, which is true and reads as an invitation to
  add somebody to a set that cannot grow. It now says so plainly at the moment you choose it,
  with the command that puts it back.

- **Onboarding somebody with both a link and a credential says which is which.** The sign-in
  link has always announced itself; the credential arrived as a bare string, so a reader handing
  both over had to tell them apart from context — and both are shown once, so there is no
  reading back to check. The two notes about `public_url` no longer read as contradicting each
  other either.

- **The connecting guide says which of its claims we have actually driven.** It said the
  no-install plugin *"reaches exactly the same instance from Claude Code and the desktop apps,
  with the same token"* — the sentence somebody choosing the easiest path acts on, and a
  desktop app wants an authorisation flow rather than a pasted token. The two plugins are two
  mechanisms and the page now separates them, marks the desktop combination as untested, and
  says plainly that somebody who will not use a terminal has one route and it involves
  installing `uv`.

- **An agent is told where its work was filed when nothing chose.** `subroutine_add` and
  `subroutine_document` say `filed in <project>` when the caller named no project and no
  `.subroutine` marker was read — the one case where the answer named the ref and nothing
  else. It stays silent when you did name one, because the echo already says so.

  **This is half of the defect it came from.** Over a connection made by address, these run on
  the server, so the marker they look for is the server's and not yours. Name the project until
  that is fixed.

- **The echo of what a capture line read stays beside the title.** It attached to whatever line
  came last, so a capture with a parent answered `part of #7  (read !4/2 ~2h)` — the
  parenthesis two lines away from the words it describes, on the line the agent guide names as
  the one to check.

### Changed

- **The browser's masthead names the version, and wears the mark.** Which build served a page
  was answerable only by scrolling to the footer, which is a poor arrangement for the moment it
  matters — somebody describing a problem in a message, to a person who cannot see their
  screen. It sits beside the product name now and the footer no longer repeats it, so there is
  one place to read it rather than two that could disagree.

  The commit is dropped from what is drawn: `0.8.3.dev36+g7fad4af9d` reads as `0.8.3.dev36`,
  and a tagged release is unchanged because a tag has no such suffix. The whole string,
  commit included, is on the element's `title`.

  `instance_version` in `GET /v1/me` is untouched — this is what the page draws, not what the
  instance reports.

- **An item's links are read in an order the rows themselves explain.** They came out in the
  order the links were *made*, and no surface renders a link's creation time — so the sequence
  could not be checked against anything on the page, and on a well-connected item it read as
  ascending by number just often enough to look deliberate and then stop being it. The one
  outgoing link on a milestone with thirty-three blockers sat sixth, identical to all of them.

  Links now sort by whether they are still outstanding, then by what the relation binds, then
  prerequisites before dependents, then like with like, then by number — the same order in
  `show`, in the agent tools, in the browser and in `show --tree`, which all four already took
  from one place. So a page reads as live work grouped by relation, then finished work grouped
  the same way, and one relation may appear in two runs. Nothing about which links exist has
  changed, only the order they arrive in, so a client that sorts them itself is unaffected.

- **A refusal about a date names the field you can send, not the column it is stored in.**
  `PATCH /v1/tasks/1` with an unreadable `due` answered `{"field": "due_at"}` — a column, and
  not one that endpoint accepts, so a caller who did what the refusal said was refused a
  second time by `unknown_field`. The same held for `starts`, `ends` and `snooze`, and for
  the sentence saying one date must not be later than another, which named two columns.

  The mapping already existed and was read in one place; every date refusal reads it now. A
  column with no caller-facing name is still reported as it is, deliberately — a name that is
  merely internal is better than one invented by pattern, which would send somebody looking
  for a parameter that does not exist.

- **A filter given twice is refused rather than silently halved.** `subroutine list --type
  finding --type note` kept only the last and answered about notes alone — and on a project
  holding none it printed *"Nothing on your list"*, which reads as *nothing has ever been
  filed here*. `?type=bug&type=spike` did the same over HTTP. Both now say the flag takes one
  value and quote what was given.

  > **If you repeat a query parameter, this changes.** `GET /v1/tasks?type=a&type=b` answered
  > `200` about `b`; it is a `422` naming the parameter now. The same applies to every
  > single-valued parameter on every endpoint — it is refused at the door rather than listed
  > per route. A parameter declared as a list is unaffected, and none is today.

  Refused rather than unioned, deliberately: refusing now does not stop us accepting both
  values later, where accepting them now and refusing later would be a break.

- **A refusal about a query parameter names it the same way whoever raised it.** Until now,
  the same parameter on the same endpoint came back as `query.limit` when the request
  validator refused it and as `limit` when the refusal was raised deeper down — and in this
  API a bare name is the spelling for a field of the *body*. It was qualified only on
  endpoints that also take a body, on the reasoning that a bare name is ambiguous only where
  there is somewhere else to put it. That left one wire contract saying two things about one
  parameter.

  > **If you read the `field` member of a problem document, this changes.** Roughly fifteen
  > refusals across the API now say `query.<name>` where they said `<name>`, on listings and
  > other endpoints that take no body. A path parameter is named `path.<name>` for the same
  > reason. Body fields are unchanged, and so is every error `code`.

  **This project's own clients are unaffected**, and deliberately: the location comes off
  where a problem document becomes an exception, so a command fanning out across a local
  connection and a remote one cannot report one mistake two ways. What a person sees at a
  terminal and what an agent is told by a tool are unchanged.

- **A new instance's first workspace is called `Projects`.** It was `Personal`. `subroutine
  init --workspace "<anything>"` is unchanged and still names it whatever you like; this is
  only what you get when you say nothing. An instance that already exists is untouched, and
  `subroutine workspace rename` moves a short name if you want the old one.

- **An address that begins with a workspace says so.** `+projects/ui` used to answer *there is
  no project 'projects/ui' here* and list the projects there are — every word of it true, and
  the reader had to spot that their first segment was the workspace they were already in. It
  now names the mistake, and where the rest of the address resolves it names what to write
  instead. Another workspace's name gets a different sentence, because that is a different
  mistake: an address is absolute within one workspace, so the remedy is going there rather
  than editing the address.

- **Adding a person is one command.** `subroutine user create keanu` now makes the account,
  puts him in a workspace and gives him a role, where before it made an account that could
  see nothing until a second command was remembered. The role is `member` unless you say
  otherwise; the workspace can be left out while there is only one and is asked for once there
  are several.

  It can hand them the way in too. `--browser` prints a sign-in link for the web interface and
  `--terminal` prints a credential together with the line that connects to this instance — and
  they are **not** alternatives, because somebody who uses the browser and has a colleague
  setting their machine up needs both. Naming neither still works: the account is real, and the
  two commands that hand it over are printed.

  `subroutine user add` is unchanged and is how somebody already here joins a *second*
  workspace. **Running it straight after `user create` is now a duplicate** and says so by
  name — it used to answer with a database constraint and advise checking `database_url`.

  `--superuser` joins no workspace, as it always has, and now refuses a `--role` or a
  `--workspace` beside it rather than quietly ignoring one.

- **Your agenda holds your work.** It now shows what is assigned to you, what is assigned to
  nobody, and what you are holding — where before every reader of an instance saw the same
  page. **This is the only view that narrows this way**: a list, a search and the board answer
  everybody the same, and `--assignee` is still how you ask for one person's work anywhere
  else. A calendar feed's `assigned_to_me` is unchanged and still means strictly assigned.

  Work that leaves the page is counted rather than dropped: the terminal says *and 3 assigned
  to somebody else*, and so do the browser and an agent. Nothing is hidden without a number
  beside it.

- **A repeat is read only where nothing else follows it.** *Buy milk every day* still repeats;
  *A view somebody uses every day can be saved and shared* no longer becomes a daily task due
  today with the words taken out of its title. A deadline, a time and a `+project` still follow
  a repeat perfectly well — what stops one being read is ordinary prose after it. When that
  happens the words stay in the title and you are told why.

  This is the rule `today` and `tomorrow` have always followed, which repeats never inherited.

- **Revising a document can refuse to overwrite somebody else's paragraphs.** `subroutine doc
  edit 42` with no arguments opens your editor and now writes back only if nobody saved in the
  meantime; if somebody did, it stops and says so rather than replacing their text. Changing
  only a title, a type or a tag is not affected. An agent can ask for the same guard by sending
  `expected_version` to `subroutine_document`.

- **A credential can delegate inside its own project subtree.** A token restricted to a project
  could always *read* the projects under it and could not issue a narrower token for one. It
  can now, in both the reach and the write set — and the refusal, when it does refuse, names
  projects by their keys instead of by their ids.

- **`subroutine whoami` says whose timezone it is reporting.** It said *"Your days are read
  in …"*, which is about whichever account the credential belongs to — not necessarily the
  person reading it. It names the account now, and so does the line offering the remedy.

- **One call can join an item to several others.** `subroutine link 8 blocks 9,11,12` makes
  three links, and an agent can send `other` a list. Laying out one modest project was measured
  at 23 items and 37 links — sixty round trips through the agent tools, where there is no shell
  to loop in. Every number is checked before any link is written, so a typo in the middle leaves
  nothing half-done, and the refusal names the entry that was wrong.

  **Both sides take several.** `subroutine link 43,44,45 blocks 42` is how a milestone gets its
  contents in one command — there is no inverse verb, so before this a six-part milestone cost
  six. Both sides at once joins each of the first to each of the second.

  **`subroutine unlink 8 9,11,12` undoes several the same way**, which is what a plan laid out
  the wrong way round needs. If any of them is not joined, none is withdrawn and all of the
  missing ones are named at once.

- **`subroutine show 42 --tree` reads a whole plan in one call.** It walks what has to happen
  before an item can, indented by how deep it sits — so a milestone shows its contents, and
  theirs, all the way down. `show` answered one level, which meant reconstructing a
  twenty-eight-item plan from twenty-eight calls. An agent asks for the same thing with
  `tree: true` on `subroutine_show`.

  Finished parts stay on the page and are counted in the heading rather than hidden. An item
  that several things wait on is drawn under each of them, and every drawing after the first
  says **shown above** and is left out of the count — because one item finished once is
  finished, and counting it twice would overstate what is left.

- **A deleted item no longer holds a milestone open.** A blocker in the trash was still counted,
  so a milestone with one among its parts read `0 of 6` and could never reach `6 of 6` — with
  nothing on the page saying why. It leaves the count now, on the terminal, in the browser and
  through an agent, and the row stays with a **deleted** mark beside it so restoring it is still
  obvious. What was startable never changed; only the count was wrong.

- **A refusal that names `workspace_id` says where to put it.** On an endpoint that takes it in
  the query, the field is reported as `query.workspace_id`, which is how this API already
  reports a query parameter. Following the old message put it in the body and got you refused a
  second time.

- **A document's status can be changed from the browser.** The Status control on a document
  offered *Draft*, *Active*, *Superseded* and *Archived* correctly, and every one of them was
  refused — the control wrote to the endpoint for tasks whatever it was looking at. Choosing one
  now does what it says.

- **A control no longer shows a value the instance turned down.** When a status change or a
  hand-over is refused, the dropdown goes back to what the item really says instead of keeping
  the choice on screen beside a message reporting that nothing changed.

- **An agent is named as one, with the person who answers for it.** Where a surface used to
  show `@claude-super` it now shows `@claude-super (agent, @si)` — on a listing, on an item, in
  an agent's own reading of a row, in the browser and on a link line. A person is unchanged.

  The name on a credential is chosen by whoever made it, so it says what an account was called
  and never what it is: the same token can be handed to a different program without anything
  being renamed. These two facts are not the account holder's to assert — the accountable
  person is walked from the chain the instance already enforces on every request.

  `subroutine list --json` carries `assignee_is_agent` and `assignee_answers_to` beside
  `assignee`, so a script can route on them rather than parse a phrase.

- **A row shows at a glance whether the name on it is a person or an agent.** A small figure
  beside the name in the browser — a person, or a robot for an agent. The words are unchanged
  and still carry it: with images off, in a screen reader, or in the terminal, nothing is lost.

- **The assignee control says who an agent answers to.** Picking somebody to hand work to now
  shows `gizmo (agent, @morgan)` where it showed `gizmo (agent)`, so the control tells a reader
  what the row they came from already told them. `GET /v1/users` and a workspace's members both
  carry `answers_to` beside `responsible_user_id` — a name rather than an id, resolved through
  the whole chain, so an agent answerable to an agent still reports the person.

- **A list in the browser lines up who has each piece of work.** Who a row is assigned to
  used to sit among the small labels beneath the title, so it started in a different place on
  every row and a page of fifty could not be read down. It is a column now, at the same point
  on every row, with the person-or-agent figure beside the name. The terminal has always done
  this and is unchanged.

  **The column appears when somebody has been given something and not before**, so a list
  nobody has handed anything out on looks exactly as it did. It stays even when one person
  has all of it — *everything is assigned to Jo* and *nothing is assigned to anybody* are
  opposite facts and must not render the same way.

  A board card is unchanged: a card has no column to line up against, and arranging a board
  by who is doing the work is still to come.

### Added

- **A listing can be narrowed to one tag.** `subroutine list --tag home`, `subroutine search
  <words> --tag home`, and `?tag=` on `GET /v1/tasks` and `GET /v1/documents`. A tag was
  write-only until now: it is captured from a `#word`, stored, shown on a row and on `show`,
  and published in the API's view, and no surface could find work by one — so somebody
  following the README wrote tags for months and could not get them back out.

  Asked for **without the `#`**, because a shell eats one as a comment. Matched however it
  was capitalised. A tag nobody uses is refused by name rather than answered with an empty
  list, the way an unknown status key already is.

  The browser is not covered yet.

- **`GET /v1/changes` accepts `?before=<seq>`**, an exclusive upper bound that makes the
  change feed walkable backwards. Until now the feed was defined forwards in every sense,
  including which way it could be *asked* — so a caller holding its newest page had
  `has_more: true` and no way to act on it. Every answer still reads oldest first; what is
  new is the direction you may ask in. `since` and `before` compose, and together they are
  a range.

- **`subroutine user role <username> <role>` moves somebody already in a workspace to
  another role**, with `PATCH /v1/workspaces/{id_or_slug}/members/{username}` behind it.
  Nothing did this before: `user add --role` looked as though it would and refused, so the
  only route was to remove somebody and add them back — two events for one act, a gap in
  between during which they could see nothing, and nothing left in the record saying a role
  had moved. It needs `user:admin`, the same permission that gates adding and removing,
  whose own description has always read *inviting, removing, changing a member's role*.

  A third verb rather than a flag on `user add`, because adding somebody and re-grading
  them are two decisions. Each command turns down the other's case by name, so whichever
  you reach for first tells you the other exists. Asking for the role somebody already
  holds succeeds and records nothing.

  **The last account able to administer a workspace can no longer be moved out of an
  administering role**, as it already could not be removed. The existing rule was written
  for removals and a demotion reached the same state by a different verb.

- **The change feed can be asked about a period.** `subroutine changes --filter
  created_at.gte=yesterday`, `GET /v1/changes?created_at.gte=yesterday`, and `filter` on
  `subroutine_changes` for an agent. Two entries make a range, and the words `/v1/meta` publishes
  under `relative_dates` all work — so *what happened on Friday* is a question you can ask.

  **This is not another way of writing `--since`.** A cursor resumes where you left off and is
  the right thing for a client that polls; a period is a statement about a stretch of time, and
  somebody asking what happened yesterday has no number to offer. Both work, and they combine.

  Dates are read in your own timezone, then the instance's. A feed spans every workspace you can
  read, so unlike a listing there is no single workspace whose zone could be used.

- **A journal, for when you need to say what a period contained.** `subroutine journal
  --filter created_at.gte=yesterday`, `GET /v1/journal`, and `subroutine_journal` for an agent.

  **It is the change feed with three things joined on**, and those three are the difference
  between a record and a report: what each comment actually said, the name of whoever did each
  thing, and what a change moved *between* rather than which rows it touched. A status change
  reads `how it is going: open to done` where the feed says two identifiers, and an agent is
  named as one with the person accountable for it, exactly as it is on a row.

  `subroutine changes` is unchanged and is still the right thing to poll: it resumes from a
  number and stays cheap. The journal is what you ask when somebody wants writing up — it takes
  a period rather than a cursor, and reads newest first because it is a report about a stretch
  of time rather than a queue.

  Nothing is stored differently. A deleted comment's text is not quoted, though the fact that
  it was written and withdrawn still appears.

## 0.8.2 — 2026-08-26

> **This release changes the database schema**, to `9c41d0b7ae52`.
>
> Install it, then run `subroutine db upgrade`. That reports both versions, takes a
> verified backup, migrates and checks the result — in that order. Stop the service
> first if you are running one; expect it to be down for the length of the migration.

### Changed

- **A bare `subroutine project` lists your projects** instead of printing help, which is what
  the agent tool of the same name has always done. Help is still `subroutine project --help`,
  and an unrecognised subcommand still gets it.

- **`subroutine explain capture` says how to write a title that starts with two hyphens.** Put
  `--` in front of it. That always worked and nothing said so, so the one report of it came
  from somebody who rewrote their title to get past the parser.

- **The plugin's skill no longer implies a missing command means a stale page.** `use`, `claim`,
  `release` and `connections` are deliberately absent from `subroutine --help` and are named by
  `subroutine explain connecting`; the skill now says which, and says that silence about the
  version numbers can mean *not comparable* rather than *in agreement*.

- **The browser wears the real Subroutine mark.** A designed icon — four points and three
  edges forming a jagged S, the top-right point as the AI sparkle — in place of the blue
  placeholder square. It is on the app and on the sign-in page, and it is a proper set rather
  than one file: a vector, and 16/32/48/64 bitmaps so it is *correct* at tab size rather than
  merely legible. The placeholder is gone.

- **An item's contents are called its sub-tasks.** The heading over them read *Parts* at the
  terminal, in the browser and through an agent's `show`; it reads **Sub-tasks** on all three
  now, which is the word the rest of the product already uses for them. Nothing about how they
  work has changed, and an item still says it is `part of #42` above.

- **A repeating event is one event, and every edit says which occurrences it is for.** Until
  now a change to something that repeats landed on the copy in front of you and never reached
  the rule behind it — so a title you corrected came back wrong the next time it came round,
  and a reminder you set reached no calendar at all. That is fixed, and the fix is a question:

  ```
  subroutine update 42 --title "Morning stand-up" --from-now-on
  subroutine plan 42 friday --just-this-one
  ```

  At a terminal you are simply asked, once per save, and you answer `j` or `e`. There is no
  third answer on purpose: nothing here re-derives an occurrence you have already finished, so
  *every one from now on* cannot rewrite last March and never claims to.

  An occurrence you moved by hand keeps what you gave it. Change the series later and the
  fields you did not override follow; the ones you did are left alone.

  > **This is a breaking change for anything that edits a repeating task over the API.**
  > `PATCH /v1/tasks/42 {"starts": "3pm"}` on a repeating item answered `200` and now answers
  > `422` naming `applies_to`, whose two values are `this_one` and `from_now_on`. Agents get
  > the same argument on `subroutine_update`, and `/v1/meta` publishes both words under
  > `grammars.repeat_edits`.
  >
  > The old behaviour is not available as a default, deliberately: it is the one where a
  > correction quietly expires, and nothing said so. A change that only sets a status, or only
  > changes how something repeats, is unaffected — there is no second answer to either.

- **The agenda leads with what you have already started.** *In progress* was in the middle,
  between the day's work and everything else; it is now the first section you see, on the
  terminal, in the browser and through the API. Everything below it is something you could
  *begin* — this is the only section that is already in hand, and finishing something beats
  starting something else.

  A started task that is also late now appears there rather than under *Overdue*, and is still
  marked late: the marking follows the row instead of the section it happens to be in.

### Added

- **`subroutine workspace list`.** You could create a workspace, rename one and delete one, and
  never see one — while every other verb here takes the short name a listing would have told
  you. It prints the workspaces this account can reach, with `--json`.

- **`--no-body` on `doc create` and `doc edit`.** Setting a 9 KB specification's status printed
  the whole specification back. The flag leaves the text out of the result and keeps
  `size_bytes`, so an omission cannot be mistaken for an empty document. The default is
  unchanged.

- **Your agenda says what you are waiting on somebody else for.** A new section, *Waiting on
  somebody else*, directly under *Waiting on you*: work of yours that is held up by an item
  somebody else is assigned to. It is on the terminal, in the browser and through the API and
  an agent's tools.

  It sits **above** *Overdue* deliberately, so a blocked deadline is reported as blocked rather
  than as late — *you are late* is not the useful sentence about work nobody has let you start,
  and chasing the other person is the only move available.

  Narrow on purpose. A blocker of your own does not put anything here, and neither does one
  nobody is assigned to: if you are working alone, this section never appears. The section is
  ranked and shows the top few, with a count of how many more there are — and the agenda no
  longer offers `subroutine done` on a row it has just said nobody can start.

  Two new fields on `GET /v1/agenda`: `blocked_by_others` and `blocked_by_others_total`. Both
  are optional, so a client reading an older instance is unaffected.

- **An event is something that happens to you, and it is never late.** A birthday, a booked
  fortnight, a street closed by the council, a code freeze: add one with `--type event`, give it
  a start and an end, and it behaves like the thing it is. It is never offered as work to start,
  it gets its own *Happening* section on the agenda rather than being mixed in with the day's
  jobs, and it leaves that section by itself the morning after — nobody has to tick off somebody
  else's birthday.

  Anything blocked on one is released when the event is over, so a deploy waiting on a code
  freeze becomes startable the moment the freeze lifts, with nothing to remember.

  A repeating event is a day it happens on rather than a deadline, so `Anna's birthday every
  year on 14 March --type event` reaches a subscribed calendar as *Anna's birthday* instead of
  *Due: Anna's birthday*. A repeating bill is unchanged and still says *Due:*, which is the
  point — what decides it is what the item is, not how its rule was phrased.

  Existing workspaces get the new type when they upgrade. Quick capture is unchanged: a line
  like `Anna's birthday on 14 March every year` still files an ordinary task, because guessing
  between *a birthday* and *call mum on Sunday* from the words alone is exactly the kind of
  mistake this product does not make quietly.

- **Something that lasts can say how long, so a holiday is not a single day.** A task takes an
  end beside its start — `subroutine plan 7 "14 august" --until "28 august"`, or `ends` over the
  API. A subscribed calendar draws it across those days as a banner rather than as one day, and
  a code freeze that runs from Friday evening to Monday morning is one entry spanning the
  weekend instead of a mark with no length.

  Until now the only thing a calendar could read a span from was the estimate — how long the
  *work* takes — which is a different claim: a two-hour meeting costs two hours whether or not
  you work during it, and a fortnight off is not a fortnight of effort. The estimate is still
  read when there is no end, so nothing captured as `Dentist at 2pm ~1h` changes.

- **A reminder rides on the calendar feed, so it repeats with the event.** Set one with
  `subroutine update 42 --remind 2w`, or `reminder` over the API, and the feed carries a
  `VALARM` on that event — so a subscribed calendar reminds you two weeks before *every*
  occurrence of a yearly birthday. It is relative rather than a fixed date, which is what lets
  it follow a repeat, and it needs nothing running on a clock at this end: the reminding
  happens in your own calendar application, which already knows how you want to be told.

- **Every place in the browser opens on its agenda, and `?view=list` works everywhere.**
  `/projects` and `/projects/subroutine` showed a list; the agenda existed only at `/`. It is a
  third arrangement now, chosen with `?view=agenda` and shown by default, so the buckets you
  already had — waiting, today, in progress, the week ahead — are available wherever you are.
  `?view=list` and `?view=board` are unchanged, the switcher offers all three, and an address
  carrying a filter still gets a list, since an agenda cannot honour one.

- **A date can be written the way people write one.** `by 1 September`, `due Sept 1`,
  `on 14 March` — either way round, with or without the `st`. A weekday covers this week and a
  keyword covers this month; a bill due in September or a birthday in March is exactly where
  the grammar stopped and where an ISO date is least natural to type. It means the soonest such
  date counting today, so one written in October means next year's. Prose is left alone: a day
  number is required beside the month, so "the September release" is still a title.

- **A repeat that names its own day reaches the calendar.** `subroutine add "Pay the council
  tax every month on the 1st"` built the right rule and then left the task with no date at all,
  so it was invisible to every calendar feed — which is most of the point of a repeating bill.
  Such a series is now given the first day its own rule falls on, as a whole day rather than
  the minute it happened to be typed. Repeats filed before this keep working: the occurrences
  they mint get the same treatment.

- **Every page in the browser says which item or place it is showing.** Tabs all read
  `Subroutine`, whatever was open — nothing had ever written a title. An item's tab now leads
  with its number, so two tabs are told apart at the width a real tab gives them, and a place
  reads as `Projects / Subroutine: Board`: the scope with `/`, the view with `:`, and the
  product name at the end so a bookmark says where it came from.

- **The agenda says what it is not showing.** It holds back four things a list at the same
  address shows: work past the unscheduled cap, work dated beyond the look-ahead, work you
  deferred, and undated work in a project nobody is running. The first two have always reported
  a count; the other two were silent, which mattered little while the agenda lived at one
  address and matters now that it sits beside `?view=list` at every one. All four are accounted
  for on one line, with any cause that hides nothing left out rather than printed as zero.
  `deferred_total` and `paused_total` are new on the agenda response and are optional, so an
  older client is unaffected.

- **The agenda can be asked about one project.** `GET /v1/agenda` took a workspace and nothing
  narrower, so there was no way to ask *what is on for this project today* — the question a
  person actually works in. `?project=` narrows to a project and everything under it, and
  `subroutine agenda --project` asks the same thing at a terminal. It needs a workspace beside
  it and says so if it does not have one, because a project key belongs to one workspace and
  the same key can name two projects on one instance.

- **An item's page in the browser lists what it is made of.** It could say *this is part of
  `#7`* and could not say *these four are part of this*, so a milestone's contents were
  whatever prose somebody had typed into its description — a capability the terminal, MCP and
  the HTTP API have all had. Parts are listed above *Links*, in the same format, each with its
  status, finished ones struck through, and a count of how many are done. Finished parts are
  included deliberately: a parent showing two of its four because the other two are closed
  would misreport the thing you opened it to see.

### Fixed

- **Clearing a date on a repeating item no longer fails.** `subroutine plan 1 ""`, an agent's
  `plan=""` and `PATCH /v1/tasks/{ref} {"due": null}` all answered with an internal error when
  the change applied to every occurrence from now on. Clearing a date also clears its
  whole-day flag, which the code that carries a *shape change* across a series read as a shape
  to carry — onto a date that was no longer there.

- **An edit made to a repeat changes both rows or neither, never half of each.** Past the
  first occurrence, an edit that made a deadline a whole day was applied to the row you were
  holding and its flag alone was copied to the other — leaving a row that called itself
  all-day while storing a time, so it was marked late in the middle of its own day. This was
  visible only after one occurrence had been completed.

- **Adding or removing a deadline on a repeating item no longer draws it twice in a
  calendar.** A repeat's slot follows its deadline if it has one and its start otherwise, so
  adding a deadline moves the slot from one to the other. It was left behind, and the feed
  then read an item nobody had touched as one rescheduled by hand: it emitted an exclusion for
  a time the rule never produces *and* drew the occurrence a second time.

- **A repeat added to a task that already has tags keeps them.** `subroutine add "Water the
  plants #home"` followed by `subroutine update 1 --repeat "every monday"` lost the tag from
  the second week onwards. The other way round — capturing the tag and the rule in one line —
  was fixed in this release already; this is the same defect on the other path to a repeat.

- **A whole-day item re-dated by somebody in another timezone stays on your agenda.** Editing
  any date on an item relabels it with the zone that edit was made in, and the item's other
  dates were left where the old zone put them. A birthday or a deadline could then match no
  day at all and vanish from every section of the agenda — for everybody, not only for the
  person who made the edit — while being counted under *dated further out*. Its untouched
  whole-day dates now move to the same day in the new zone; a date with a time on it keeps its
  moment, as before.

- **Work deferred to a day is counted in the agenda's footer wherever you read it from.** A
  whole-day defer written in one timezone and read from another could be hidden from every
  section by one boundary and counted by another, so the row was in no section, in no total,
  and only visible by switching to the plain listing.

- **`plan --until` says what is actually in the way.** On an item whose start carries a time it
  refused by asking for a shape the command line cannot produce — *"Give both ends a time, or
  give both a date with no time"* — and neither is possible here. It now names the start's
  time as the reason, and `explain dates` marks the one form `plan` does not take.

- **`plan` confirms the time it kept.** It answered *"Starts Wed 2 Dec"* on a timed
  appointment — word for word what it printed in the release where it was destroying that
  time — and recorded that sentence against the item when given `--because`.

- **The refusal for a repeat's underlying rule suits the command you ran.** Linking, moving or
  discarding one advised you to complete the series, which was `delete`'s advice given to
  every caller. It now points at the occurrence you can act on.

- **The next seven days are listed in date order.** Everything with a deadline was listed first
  and everything with only a start after it, so the section read *28 Aug, 31 Aug, 1 Sep, 27 Aug,
  29 Aug, 2 Sep* — two runs of dates under a heading that is a stretch of time. It is one run
  now, ordered by whichever date the item is actually scheduled on.

- **Writing a time after a date like `2026-09-02` no longer invents a second date.** `add "Pay
  it by 2026-09-02 at 17:00"` set the deadline to the 2nd and then quietly added a *start* of
  today at 17:00, which nobody asked for and which put the item on today's agenda. The time now
  lands on the date beside it, as it always did when the date was written `2 September` or
  `friday`. A line that names a day never gets an invented one; a line with no day at all — 
  `Dentist at 3pm` — still means today.

- **Deleting a repeat says what it is instead of saying it does not exist.** `subroutine delete`
  on the row a repeat is defined by answered *"there is no task #1"* — about a number the
  product itself prints, that `show` reads and that `done` acts on — and then pointed at a
  listing that never shows it. It now names the row and points at `subroutine done`, which is
  how a repeat is stopped.

- **An all-day event is in the same part of your agenda whoever is reading it.** A whole day is
  a label, so *Get paid on 27 August* belongs to the 27th on every clock — and it was being
  compared as a moment, so the same event sat under *Next 7 days* for one person and *Happening*
  for another an hour away. Further out it was worse: an event on today disappeared from the
  agenda entirely for a reader west of the place it was written. Deadlines had the same fault,
  so one a day past could read as due today; and something you had put off until tomorrow could
  come back early. A date is now compared as a date, in the zone it was written in, and a
  genuine time of day still belongs to your own clock.

- **An appointment now says what time it is at.** `subroutine add "Doctor's appointment tomorrow
  at 11:00"` read the time and stored it, and then every surface but the calendar drew it as
  *starts Thu 27 Aug* — so an appointment and a birthday were the same line at the terminal, in
  `show`, on the agenda and to an agent. All of them now say the o'clock when the item has one
  and stay silent when it does not. A deadline with a time behaves the same way, including on a
  row in the browser, whose item page had been showing it all along. `list --json` reports
  whether a start or a defer names a whole day, which only the deadline did before.

- **Planning something no longer destroys the time it was created with.** `subroutine add
  "Doctor's appointment tomorrow at 11:00"` read the time and stored it; `subroutine plan 1
  tomorrow` then re-snapped the whole thing to a whole day and threw the 11:00 away, reporting
  success in words identical to the working case. `plan` and its `--until` name days and now
  keep whatever time of day the item already carries. The same was true of an agent's `plan`
  and `until`.

  A day-only argument handed a *time* is now refused rather than quietly truncated — `--until
  "2026-08-27T11:30:00"` used to keep the date, drop the 11:30 and say nothing. Setting a time
  on a start or an end still needs `PATCH /v1/tasks`, so `plan --until` on **anything whose
  start carries a time** is refused rather than flattened — an ordinary task captured as `"Fix
  the parser tomorrow at 11:00"` as much as a repeat. The refusal now says that is what is in
  the way, instead of asking for a shape this surface cannot produce.

- **A repeating task now carries the tags you gave it.** `subroutine add "Water the plants #home
  every monday"` answered *(read #home)* and then handed back a row without the tag: a repeat is
  two rows, and the tag was applied to the one that carries the rule, which is deliberately
  excluded from every listing. Each occurrence now carries the tags the repeat carries, on the
  first and on every one after it — and a tag taken off the repeat comes off the occurrences it
  goes on to mint.

- **A repeating event edited for every occurrence from now on no longer appears twice in your
  calendar.** Each occurrence records the slot the repeat minted it for, and that slot follows
  one date — the deadline where there is one, otherwise the start. It was being moved by
  whichever date changed first, so lengthening a repeating meeting moved the slot by the *end*
  and the row fell off its own grid: subscribed clients drew the meeting twice, once from the
  rule and once beside it, with an exclusion pointing at a time the rule never produces. Moving
  only the start of a repeat that also has a deadline had the same effect.

- **Changing a repeating date from a time to a whole day, or back, no longer corrupts the
  repeat.** The change was carried to the other row as a *distance* while its all-day flag was
  copied across, so *due 2 September, all day* was stored on the repeat itself as `14:00` while
  claiming to be a whole day. The repeat is the row nothing re-derives, so every future
  occurrence inherited it — and a task due all day on Wednesday was then reported late from the
  middle of Wednesday afternoon. A change of shape now carries as a number of days and the
  correct edge of the day.

- **An agent's agenda now says how many events have already gone by, and says when a day is
  clear.** Two gaps on the one surface. A day leaves out five kinds of thing, and an agent was
  told about three of them — so an event that had already happened simply vanished, with no sign
  it existed, on the surface that is meant to hide nothing a person can see. And an agenda with
  nothing in any bucket printed only its footnotes, so *"1 put off until later."* arrived with
  no statement that there was nothing on. Both the terminal and the browser were already right.

- **A refusal about a start and an end now names a field you can actually send.** Writing a span
  with a date at one end and a time at the other was refused by `ends_is_all_day`, which no
  surface accepts — an end has no flag of its own, because one flag covers both ends. All three
  of these refusals named database columns rather than request fields, so doing what the error
  said produced a second error.

- **Finishing a birthday no longer records it as *Done*.** The screen said *Marked as past* and
  the note left on the item said *Done*, which is the copy that lasts. The product avoids
  congratulating you on a day going by, and it was avoiding it only in the place nobody re-reads.

- **Two kinds of change in the change feed read as English rather than as schema.** Setting a
  reminder reported `reminder minutes`, and attaching something to a repeat reported `recurrence
  template` — a word this product otherwise never says to you. They read *when it reminds you*
  and *how it repeats* now, alongside every other repeat change.

- **A repeating deadline no longer moves a day forward every time you save it.** A bill due on
  the 1st of the month became due on the 2nd, then the 3rd, then the 4th — once per save,
  whatever you were actually editing, because the browser's edit form sends every field it
  shows. The occurrence in your list stayed right and the *series* drifted, and the series is
  what your calendar draws, so the two disagreed and only the calendar was wrong.

  In a real client the effect was worse than a wrong date: a feed whose start date no longer
  matches its own repeat rule can drop the item from the current month entirely.

  Repeating **events** — a birthday, a booked fortnight — were never affected. Anything already
  in your instance corrects itself on its next save. A series that has already drifted onto the
  wrong day needs putting back by hand, since only you know which day it was meant to be.


- **A parent in the browser said none of its sub-tasks were finished.** An item made of other
  items showed `0 of 13 done` with all thirteen closed, and drew none of them struck through —
  while the same item at the terminal said `13 of 13`. Both counts are right now, and a
  finished sub-task is struck through on the page as a finished blocker already was.

  A task also reports `is_complete` over the API, beside the `completed_at` it has always
  carried. That is a new field rather than a changed one, so nothing that reads a task today
  needs to do anything.

- **An edit to a repeating item can reach every occurrence from now on, not just this one.**
  Renaming next Tuesday's meeting used to correct it for exactly one week: the title went back
  when the following one came round, and nothing said so. A reminder had the same shape — set on
  the occurrence it reached no calendar at all, because a subscribed calendar draws the repeat
  rather than the copy in your list.

  The choice belongs to you and nothing guesses it, so this release adds it to the parts of the
  product that can ask: the terminal, the API and the browser come next. A change made to one
  occurrence alone is not undone by a later change to the series, and moving the time of a
  repeat moves the whole series by the same amount rather than dragging it back to the day you
  happened to be looking at.

- **An item that repeats says which repeat it came from.** `subroutine show` on next week's
  occurrence now names the number of the repeat behind it. That number worked and appeared in no
  output anywhere, so reaching the row that persists meant guessing an integer.

- **`subroutine db current` says which database it looked at when that database is empty.** It
  said only *"This database has no schema yet. Run `subroutine init`."* — true about whatever
  database it found, and silent about which one that was. Run from your own shell rather than a
  service's, it answered about your own file and offered to set up a second instance. The
  neighbouring case, where there is no file at all, has always named it.

- **Setting a reminder, or turning a one-off into a repeat, is recorded.** Neither appeared in
  the change feed and neither moved the item's version — so an editor holding a stale copy could
  overwrite either without being told, which is the thing that version is for. Both now record
  what changed, like every other field.

- **A repeating event no longer leaves a ghost on the day it was moved from.** Move one
  occurrence of a weekly meeting and a subscribed calendar drew it on both days — the new one
  and the old — and the ghost was the one that looked normal. Deleting a single occurrence did
  the same, leaving the day marked with nothing on it. The feed now says which slots of a
  repeat are empty, so a client draws what is actually happening.

- **A service built from a database you already had no longer starts without a signing key.**
  `subroutine init` is the only thing that writes one, so an instance whose database arrived by
  `db copy`, by a restore, or by promoting a personal install had none — and started, served
  health checks, satisfied `subroutine doctor`, and then failed on the first listing longer than
  a page. `serve` now declines to start and says what to do, and `doctor` reports it as
  something needing attention.

- **`serve` refuses a `public_url` that is not an address.** A placeholder pasted from a
  template — `https://host.<your-tailnet>.ts.net` — was accepted, announced as the address to
  reach the instance on, and then silently produced calendar subscriptions that could never
  work and sign-in links nobody could follow. Whether it is *reachable* is still not checked
  and never will be: it is routinely an address only a proxy knows about.

- **Looking for a `.subroutine` marker no longer crashes in a directory it cannot read.** Any
  command run under `sudo -u` from a home directory the service account cannot look inside gave
  a crash report instead of an answer — which is the documented way to issue a token on a
  server. A directory that cannot be read now holds no marker, as far as the search is
  concerned, which is the rule the parser beside it already followed.

- **Adding a connection notices a duplicate instance even when the local database is out of
  date**, and says which connections it could not ask. A database one migration behind failed
  like one that was switched off, so it was passed over — and the command then said positively
  that this machine does not already reach that instance. The migration in `docs/hosting.md`
  guarantees exactly that state, because you upgrade the program to match the server and keep
  the old database as the rollback.

- **A refusal at a terminal offers something you can type.** Asking for a credential on an
  instance with several workspaces answered with the API's own wording — a `workspace_id` field
  and advice to use a token pinned to one, neither of which is available to the person issuing
  the credential. It now gives the two spellings a command line has, which is what the same
  refusal has always said on the personal path.

- **`subroutine restore`'s help no longer names a flag that does not exist.** It suggested
  `subroutine list --deleted`; the flag is `--trash`. A test now checks every `--flag` this
  program prints against the ones its commands actually accept.

- **A document written by an agent is filed where the checkout says**, the way a captured task
  already was. `subroutine_document` never read the `.subroutine` marker, so a conclusion
  written from a marked repository went to the workspace Inbox — and its answer named the
  number without naming the project, so nothing on that surface said it had happened. Both
  halves are fixed: the marker decides, and the answer says which project it chose and where
  that came from. A `project` argument still wins, and revising a document never moves it.

## 0.8.1 — 2026-08-24

> **This release changes the database schema**, to `4240ca248de1`.
>
> Install it, then run `subroutine db upgrade`. That reports both versions, takes a
> verified backup, migrates and checks the result — in that order. Stop the service
> first if you are running one; expect it to be down for the length of the migration.

### Added

- **A document can say which one it replaces, from a terminal or a client.**
  `subroutine doc edit 42 --supersedes 7`, and `supersedes` on `update_document` in both clients.
  The endpoint has accepted it since the first release and nothing could send it, so the only way
  to chain a decision to the one it retires was raw HTTP.

  It does two things and only one could be had by hand: it records which document replaced which,
  *and* it moves the predecessor to a superseded status. Setting that status yourself left the
  chain empty — so *what replaced this* had no answer, on exactly the documents where somebody
  needs one.

### Changed

- **A plugin tells the instance which copy of itself is talking.** A plugin is a cache key, so
  the copy on your machine can fall behind the instance it connects to — and nothing reached the
  server that could say so, while the guidance told an agent that silence meant all was well. A
  session has run a skill four versions old and had no way to find out.

  Requests now carry `Subroutine-Program` and, where a plugin started them, `Subroutine-Plugin`.
  Nothing reports on them yet; this is the half that has to be in the version you install,
  because a copy that is behind is running the old client by definition.

- **A specification, a design or a note is in force the moment you write it.** Only a decision,
  a finding and a dead end were before; the other three started as drafts and stayed there,
  because nothing ever revisits that field. A draft does not govern — so a specification linked
  to the work it describes sat plainly in that item's links and was **missing from the section
  telling the next reader to read it first**.

  If you are still drafting, say so: `subroutine doc create --status draft`. A type you added
  yourself is unaffected and still starts at your workspace's own default.

- **`/v1/meta` names each listing's lists after the parameter that takes them.** `sortable` is
  now `order` and `selectable` is now `fields`, matching `?order=` and `?fields=`. The old names
  were what the lists *contain*, so reading one and reaching for `?select=` earned a refusal —
  one wasted round trip on the endpoint that exists to prevent them.

  **Both spellings are published in this release and the old pair goes in 0.9.0.** Nothing
  breaks now, in either direction: a client from this release reads an older instance by falling
  back to the old names, and an older client reads this one because the old names are still
  there. Move to `order` and `fields` before 0.9.0.

### Fixed

- **Unlinking from a terminal no longer credits the item you were not looking at.** A link is
  withdrawn from either end, and withdrawing one from the far end recorded the work against the
  other — so *what did I work on today* listed something nobody had opened. The API had this
  right already; only the command line was wrong.

- **A link between a visible item and one you cannot see no longer reaches you.** The change
  feed scoped a link event by *one* of its two ends, so somebody entitled to see one end was
  told that a particular item they are not entitled to see exists and is joined to it. What
  escaped was a number rather than a title — but the relationship is the new part, and refs are
  close to guessable already.

  An event can now say it happened on two things, and one that does is visible only to somebody
  who may see both. The rule is stated that generally on purpose: nothing in the feed's scoping
  knows what a link is, so anything that later touches two items inherits it.

- **Deleting a user or a token no longer erases what they did.** Both actor columns on the event
  log were foreign keys with `ON DELETE SET NULL`, so removing either silently rewrote every
  event that actor had ever written — retroactively, across the whole history, and with nothing
  recording that it used to say more.

  A GDPR erasure request *is* a hard user delete, and clearing out credentials nobody uses is
  exactly the kind of tidying nobody thinks of as destructive. Neither would have warned you, and
  both would have been discovered much later by somebody reading a history that no longer
  answered its own question.

  The columns and their values are unchanged; only the constraints are gone. **It also fixes what
  an empty actor means**: it stood for *either* a system action *or* somebody acted and the
  database forgot who, and nothing could tell the two apart. Nothing clears them now.

  A hard-deleted user's own name is still gone with their record — the trail keeps the shape of
  what they did without keeping who they were, which is what an erasure should leave.

- **Revising a document accepts any of its flags on its own.** `subroutine doc edit 42 --tag ops`
  was refused with *"Nothing was piped in"*, because the check for whether you had said anything
  knew about four flags and two had been added since. The refusal's own advice had the same gap,
  and omitted the flag you were most likely to have just used.

- **Creating a workspace checks its settings, the way changing one always has.**
  `POST /v1/workspaces` stored whatever settings map it was handed, so a key that
  `PATCH /v1/workspaces/{slug}` refuses by name was accepted silently by the call that makes the
  workspace — and that is the end a caller reaches first.

  It also skipped the checks that need the workspace itself, so one could be born hiding a status
  it has never had. Both ends now run the same two calls, in the order the fix requires: the
  shape before the row is stored, the references once the vocabulary exists to refer to.

- **A change an agent reads is named in your words, not the database's.** The change feed and an
  item's history said `changed status_id` and `changed assignee_id` — column names that appear
  nowhere else on that surface. They now read `changed how it is going` and `changed who has it`.

  The terminal's own changes feed has said it that way since it was written. It was the only
  surface that did, because it built the mapping to satisfy a rule about which words a personal
  list may use — so the readable column names were a side effect, and nothing suggested the other
  three renderings wanted the same thing. There is one mapping now.

  A date and its all-day flag also collapse to one phrase, so a defer no longer reports two
  fields for one fact.

- **A link in the change feed says what it joined.** Every one of them read `linked it to
  something`, losing both ends and the relation — on the one kind of entry that can change what
  another worker is allowed to start. It now reads `linked #42 documents #7`.

- **Making a link says which item gates which.** It answered `Blocks #7`, naming only the far
  end, so getting the two arguments the wrong way round produced an equally plausible answer
  about the item you did not mean to gate. It now answers `#3 Blocks #7`. Withdrawing one has
  always named both.

- **Filing a subtask says what it was filed under.** `subroutine_add` accepted a parent and never
  mentioned it, on the one surface whose capture echo otherwise states exactly what it understood.

- **Changing a task says what changed, not only what the item now is.** The answer was the whole
  row minus the field just written, so setting a deferral to `now+3M` looked unchanged and cost a
  second call to find out it had landed in November. It now ends with `(set defer 2026-11-24)` —
  the resolved day, which is the only confirmation a relative date can have.

## 0.8.0 — 2026-08-24

> **This release changes the database schema**, to `da7628199bff`.
>
> Install it, then run `subroutine db upgrade`. That reports both versions, takes a
> verified backup, migrates and checks the result — in that order. Stop the service
> first if you are running one; expect it to be down for the length of the migration.

### Added

- **An item says whether its type is the one everything starts as**, as `type_is_default` on
  every item — the counterpart of `status_is_default`, one vocabulary along.

  It is what lets a surface stay quiet about a type nobody chose. The terminal was deciding that
  by hardcoding the two keys this project's own seeder uses, which is right until a workspace
  renames one.

- **A link type says what it does**, as a fixed `category` beside its renameable key —
  `gating` holds work up, `ordering` says which comes first without holding anything up,
  `governing` says one item binds the other, `describing` says only that they are connected.
  Published on the type in `/v1/meta` and as `link_category` on every link.

  **This fixes a defect worth knowing about if you have renamed a link type.** Renaming `blocks`
  used to keep every label and lose every behaviour: the item page went on saying *Blocked by*
  while the blocked task reappeared as startable, and the blocker counts stopped counting.
  Nothing errored. Rules read the category now, so renaming a relation changes only its wording.

  Your existing types are mapped by the migration. **A relation you added yourself becomes
  `describing`** — the claim that asserts least — because nothing can know what it meant. Set it
  with `PATCH /v1/link-types/{id}`; `POST` requires it.

  A ring is also refused for `ordering` now, not just `blocks`: *A before B before A* holds
  nothing up and is still a statement that cannot be true.

  That refusal describes the relation you actually used. It used to say *cannot block* and
  *neither could ever be started* whatever the relation was, and offer `relates_to` by name —
  all three wrong for anything but `blocks`, and the last one wrong for a workspace that had
  renamed it.

- **An item type says what kind of thing it is.** Every type now carries a fixed `category` —
  `work`, `defect` or `question` for a task; `decision`, `reference` or `record` for a document —
  published on the type in `/v1/meta` and as `type_category` on every item.

  A key is renameable and a category is not, which is what makes this worth having: it is the
  same promise `status_category` already makes one vocabulary along. The browser draws by key
  when it knows the key and by category when it does not, so a workspace that invents a type
  gets a mark that means something instead of the one for *unknown*. Every existing glyph is
  unchanged.

- **A record of what was checked, against the tree it was checked on.**
  `subroutine verify 42 --summary "5,610 passed, 41 skipped"` keeps what a check found, who
  recorded it, and the state of the code it ran against — shown on the item at a terminal, in
  the browser and to an agent reading it. `GET` and `POST /v1/tasks/{ref}/verifications`.

  **It is a record, not a proof**, and nothing in the product says otherwise: anybody can say a
  check passed without having run one. What it is worth is being kept, attributed, and able to
  go out of date.

  **The tree, not the clock.** A check is about code, and a timestamp on the ticket does not
  move when the code does — run the suite at two, edit five files at five past, and a
  time-based record is fresh and wrong. The tree it ran against is read from git where there is
  one, so a record expires exactly when the thing it was about changes.

  Outside a git checkout the record is kept without a tree and says so: it cannot go out of
  date, which is a different thing from being current. And the post-commit hook records one
  automatically when a commit message carries a `Gate:` line, so nothing has to be remembered.

- **An agent can read the rest of a long item.** `subroutine_show` trims a body that will not
  fit and now says which character it stopped at; passing that number back as `from` returns the
  next part, joined exactly where the last one ended. Before this the cut note offered the whole
  item at a terminal or over HTTP and never the *next part of it*, so for a 129 KB document the
  two available answers were 64 KB and 129 KB — and the remedy an agent was handed was the
  request that was already too big.

  A continuation carries the body alone. The links, the record and the tags came with the first
  page, and sending them again would spend the budget on what the caller already has.

- **An agent reading an item sees its parts.** `subroutine_show` rendered an item's links, its
  backlinks, its comments and its history and not its children — so a parent whose own
  description said *four sub-items below* showed none of them, which reads as though they had
  been deleted. Finished ones are listed and marked, with the same *N of M* count the terminal
  gives.

- **An agent can file a task under another one, and ask what has been handed to it.**
  `subroutine_add` takes a `parent`, and `subroutine_list` takes an `assignee`. The write half
  of delegating work was on the agent surface and the read half was not: an agent could assign
  something to somebody and could not ask what had been assigned to it.

  A parent is the one thing a captured line cannot say — `+web` files something, and nothing
  says what it is *part of*.

- **`subroutine setup claude` wires this checkout into Claude Code**, so a session that ends
  gives back anything it is still holding. It writes one hook into `.claude/settings.json`
  here, leaves everything already in that file alone, and stores no credential — so the file
  is safe to commit. Running it twice changes nothing.

  It says what it cannot check: whether the harness reads the file and runs the hook is
  provable by ending a session and by nothing else, so the command does not imply it has.

  One harness, and it says so. What the others need is a separate piece of work.

- **`subroutine release --all` gives back everything you are holding**, wherever it is —
  every workspace on every connection you can reach. It is what the hook above runs, and it
  says nothing when there is nothing to give back, which is the ordinary case now that
  finishing hands a claim back by itself.

- **An agent can park a question for a person, and find the answer next session.** Setting a
  task's status to `needs_input` and writing the question as a comment puts it at the top of
  that person's agenda under *Waiting on you* — on the terminal, in the browser and in an
  agent's own agenda — and the answer is on the item when whoever picks it up next comes back.

  The status has been there since the first release and nothing had ever set it, because
  nothing put it in front of the person who could answer. What is new is the bucket, and both
  agent-facing guides now say how to use it.

  *Waiting on you* sits above *Overdue*: it is the only section that is not work you could pick
  up, it is work somebody else cannot do until you act, and the lateness of a task waiting on an
  answer is a consequence of the question rather than a separate fact.

- **A lease renews itself while you are working, and finishing gives it back.** Two halves of
  one thing: a claim lasted thirty minutes by default against work measured in hours, and
  completing a task left the claim behind.

  - **Writing to something you are holding pushes the lease out** — an edit, a status change, a
    comment. The default is unchanged, deliberately: a longer one is still a guess about how
    long work takes, and it strands a dead worker's claim for longer, which is what a lease
    exists to prevent. Only the holder's own lease moves, writing to something nobody holds
    takes no claim, and an expired one is not brought back.
  - **Finishing releases it.** Once a task is done or cancelled the lease protects nothing —
    nobody can start it, so there is nothing left to collide over, and a name on the row saying
    somebody is holding it is simply false. Releasing still does not touch the status; the
    asymmetry is deliberate.

  On this instance about thirty tasks were carrying a claim, nearly all of them on work that
  was finished and shipped. **The agent guides no longer ask for a release at the end** — an
  obligation that falls at the end of a session is one nobody attends, which is what the
  measurement says. `release` is still there for work you are putting down unfinished.

- **A listing narrows by who is holding an item, and the change feed by who acted.** Three
  things that were stored, reported on every row and reachable by no question:

  - `subroutine list --claimed-by me` — what you are holding right now, which is what the
    claim discipline asks you to keep track of and nothing could answer. `?claimed_by=` over
    HTTP, taking a username or `me`. An expired claim is not being held, so it is left out.
  - `--order claimed_at` and `--filter claimed_at.gte=…` — *what has been held longest*, which
    is the question you ask when an agent has gone quiet.
  - `subroutine changes --by <username>` — what one account has been doing, through whatever
    credential. `--mine` has always answered about this machine's own credential, which is the
    acts you already know about; this is the other direction.

- **An item says what to read before starting it.** `subroutine show` opens with a *Read first*
  section naming the decisions, specifications, designs and dead ends that govern this
  particular piece of work; so does the item page in the browser, and so does an agent reading
  it over MCP. `GET /v1/tasks/{ref}/governing` answers it directly.

  It is the workspace-wide *what is in force here* narrowed to one item — the question *which
  part of everything written down do I need for this task* — and it answers from **typed links
  only**. A `documents` or `derives_from` link is somebody saying that a decision settles this
  work; being filed nearby or mentioned in passing is a different claim, and answering the
  second under the first's name is how a reader learns not to trust the answer.

  **In force, not merely of the right type.** A superseded decision is not a rule and a draft
  one is not yet, so neither is listed. Titles and refs, never bodies: a document's title states
  its conclusion, so the list is readable on its own and only the one that matters has to be
  opened.

  It is empty until somebody says a document governs something. What an item's own writing
  suggests — usually more — is the proposed links below.

- **An item offers the links its own writing suggests.** If a task's description or a comment on
  it cites a decision, a specification, a design or a dead end, `subroutine show` now says so
  under *Not linked, but its writing suggests* and gives the one command that confirms it. An
  agent reading the item over MCP is told the same thing, and `GET /v1/tasks/{ref}/proposed-links`
  answers it directly.

  **A proposal is never counted as a link.** A sentence citing a decision can as easily mean
  *this contradicts it* as *this follows it*, so nothing is created until somebody says so, and a
  confirmed proposal is an ordinary link indistinguishable from one made by hand. Only a document
  that governs is offered — a finding states what was learnt and does not bind anything — and only
  where no link of any kind already joins the pair, because a pair somebody has already related is
  a pair somebody has already thought about.

- **A workspace can change the words it uses.** Statuses, link types and tags can be added,
  renamed and removed over the API and from either client — `GET/POST /v1/statuses`,
  `/v1/link-types` and `/v1/tags`, with `PATCH` and `DELETE` on each. Until now every one of
  those rows was written when the workspace was created and could never be touched again, which
  is why `status:write`, `tag:write` and `link_type:write` existed and gated nothing.

  Four rules are worth knowing before you use it:

  - **A key can be renamed; a category cannot be changed.** The category is the fixed meaning
    every client branches on, so moving a status between categories would change what every item
    already in it means rather than what it is called.
  - **Exactly one status is the default**, and setting a new one clears the old. Two would have
    made a new task land in whichever the database returned first.
  - **A status something is in cannot be removed**, and the refusal says how many are in the
    way. A **tag** can be, and that removes the label from everything it was on — which is what
    deleting a label means.
  - **Renaming a status moves it in the settings that name it**, so a workspace's hidden-status
    list does not quietly stop matching.

  Item types are deliberately not included yet: they need a fixed classifier of their own
  first, and until there is one an added type would be something no client can branch on.

  There is no terminal command for this yet — it is the API and the clients.

- **An account says when it last signed in.** `last_login_at` is reported on a user and is
  written when a sign-in link becomes a browser session — which is the only moment anybody
  signs in. It is null on a service account and always will be: an agent presents a token and
  never signs in, and *when was this credential last used* is a different question that a
  token already answers. The column has existed since the first release and nothing wrote it,
  so it read *never* for everybody.

- **A workspace can be deleted, and brought back.** `DELETE /v1/workspaces/{slug}` and
  `POST /v1/workspaces/{slug}/restore`, with `subroutine workspace delete` and
  `subroutine workspace restore` at the terminal. Until now a workspace could only ever be
  created — so a name typed wrongly, or one made to try something out, was there permanently.

  Nothing is destroyed. Everything filed in it — projects, tasks, documents, comments, its
  vocabulary and its history — goes out of sight together and comes back exactly as it was,
  with every item keeping its number.

  Three things worth knowing:

  - **The short name is freed**, so something else can use it. If it has been taken by the
    time you restore, you are told which one holds it and asked to rename that one first.
  - **The last workspace cannot be deleted.** An installation with none cannot file a task,
    and would report itself as interrupted part-way through setup.
  - **It needs `workspace:delete`**, which is the one permission the `owner` and `admin` roles
    differ by. Until now nothing checked it, so the two roles published a difference they did
    not have. An `admin` cannot delete a workspace; an `owner` can.

  A calendar feed for a deleted workspace stops answering, the same way one stops when its
  owner leaves.

### Changed

- **Subroutine describes itself differently.** The one sentence every surface carries — the PyPI
  summary, `subroutine --help`, the API's own description, both plugin manifests and the README
  — is now *"Agent-native task management for complex projects, where the decisions live beside
  the work."*

  It replaces *"…for your life, your projects and your team."* Nothing about the product
  narrowed: a workspace still holds a shopping list beside a migration, and the personal half is
  described a paragraph further down. What changed is which half the first sentence spends
  itself on, now that an item can say which decisions govern it and what was checked against it.

- **A connection you marked read-only now refuses every write, including eleven it used to
  allow.** `read_only = true` is a posture — pointing an agent at a colleague's or an employer's
  instance for context while forbidding it to write there — and it was enforced by a check
  written on each write method by hand, so the methods added since simply did not have one.

  **What was getting through**, on one transport or both: recording a verification, claiming and
  releasing a task, setting an account's timezone, issuing and revoking a credential, minting a
  sign-in link, signing an account out everywhere, and creating, resetting or revoking a calendar
  feed. Signing somebody out of every browser session they hold is the one that decided this: a
  destructive write is a strange thing for a connection that permits none to allow.

  **If a script of yours relies on any of those against a read-only connection it will now be
  refused**, which is the point, but it is a change you can meet without having done anything.
  Take `read_only` off that connection, or issue a credential scoped the way you want instead —
  a token can be narrower than you are, and a server enforces that where this setting cannot.

- **`POST /v1/tags` on a tag that already exists is refused rather than silently overwriting it.**
  It used to answer `201 Created` for something it had not created, echo back a name you had not
  sent — `OPS` came back as `ops` — and replace whatever description somebody else had written.
  It is now `409` naming the tag it found and pointing at `PATCH`, which is what `POST /v1/statuses`
  and `POST /v1/link-types` have always done.


- **A listing of finished work is ordered by when it finished.** `?status_category=done` and
  `?status=done` now come back most-recently-finished first, where they used to be newest-*filed*
  first — so `subroutine list --status done` was answering in the order the items were written.

  Importance and urgency stop deciding anything once work is done, and a completion date is what
  somebody scanning finished work is actually reading. An explicit `?order=` still wins, and a
  listing that holds unfinished work as well is unchanged.

- **An item page puts what it is joined to above its description.** *Read first* and *Links* now
  sit between the facts and the prose; *Recorded checks* and *Comments* stay below it.

  The rule is that what you need before reading an item goes above it, and what accumulated
  about it stays below. On a long description the links were off the bottom of the screen — which
  is worst on exactly the items that have the most of them.

- **`GET /v1/changes?actor=` takes a username as well as `me`.** `me` still means *this
  credential*; a username means *that account*, through any of its credentials. An account that
  does not exist is now answered `404 not_found` naming the account, where it used to be
  `422` saying the parameter took `me` or nothing — which has stopped being true. It is the same
  refusal `?assignee=` has always given.

- **`content_updated_at` now answers one question, and the fields that move it have changed.**
  It says whether the *substance* of an item changed — what it is and what it asks of you — as
  opposed to where it sits, when it is planned, who is holding it and how it is ranked. It was
  being asked two different questions and the answers disagreed, and the code implemented a
  third list that matched neither.

  What moves for you:

  - **A deadline now counts.** Setting or changing `due` — or its all-day flag — moves the
    stamp. It did not, on any release so far, although it has been documented as doing so since
    the first one. A planned day and a snooze still do not: a deadline is a commitment to
    somebody else, a plan is your own intention and yours to change freely.
  - **Tags no longer count.** Re-tagging a task used to record a change of meaning. Filing it
    under a different project never did, and a project is the stronger classification of the
    two, so counting only the weaker one was incoherent.
  - **A document's status and type now count**, as they already did on a task. A decision moving
    to `superseded` stops being in force, which is a larger change to what it means than most
    edits to its words.

  If you filter on `content_updated_at`, expect deadline changes to appear and tag changes to
  stop appearing. `updated_at` is unchanged and still moves on every write.

### Fixed

- **A claim's expiry is shown on the same clock as everything else an agent reads.** It was
  printed in UTC while the change feed, an item's comments and its history all render in the
  account's timezone — so on an instance an hour off, a lease taken at 12:11 read as having
  expired *before* the events that had just renewed it.

  A claim is the one moment on that surface an agent is asked to reason about, because it has to
  decide whether to say the claim again while it is still working.

- **A reference written in a body is described as what it is.** Both agent tools, the
  `subroutine explain refs` topic and the skill all said that a `#42` in a body *becomes a link*
  on item 42. It does not, and never did: it becomes an indexed reference, which shows on item 42
  under *Referred to by*.

  The real behaviour is better than the promise was, which is what made this worth fixing rather
  than quietly correcting. Where the item cited is one that governs — a decision, a specification,
  a design, a dead end — `subroutine show` goes further and offers the typed link for you to
  confirm, with the call that makes it. An agent reading the old description believed the link
  already existed, so it never confirmed one.

- **Nothing an instance serves cites a specification section any more.** `/v1/meta` published the
  capture grammar as *"!importance/urgency for both of §6.3's axes"*, and the worked examples
  pointed at `§8.3`. A caller of those has a base URL and a token, and no copy of the
  specification to resolve a section number in.

- **A blocker count is right against an instance one release behind.** 0.7.6 sends a link without
  the `link_category` this release added, and the three surfaces that count blockers compare that
  field to `gating` — so every link read as *not holding anything up*. The *N of M blockers done*
  rollup vanished from `subroutine show`, from an agent's `subroutine_show` and from the browser,
  on exactly the item a milestone is read off, and nothing said why.

  It affected the command line and the stdio agent surface against any remote connection. A
  client now fills the category from the relation's key when the server did not state one, which
  is the same answer that older instance computes for itself.

- **A relation you have re-categorised is no longer proposed as one that governs.** Saying a link
  type no longer binds is a supported change, and *Not linked, but its writing suggests* went on
  offering it — so confirming a proposal the product had made produced a link that *Read first*
  then ignored. Two surfaces disagreeing about one row, which is the defect the category work was
  for.

- **Renaming a tag cannot turn it into a number.** `POST /v1/tags {"name": "123"}` was refused
  and `PATCH` of the same name was accepted — so a tag could be given a name made only of digits,
  which is how this product spells a reference to an item. Every task carrying that tag would
  then print it behind a hash, reading as a pointer to something else entirely.

- **`subroutine whoami` names every workspace whose clock differs from this machine's.** One
  workspace agreeing silenced the line about all the others, so somebody in London with a London
  workspace and a New York one was told nothing about New York. A zone that agrees is left out of
  the answer rather than listed.

- **Asking an agent to continue reading past the end of an item says so.** `subroutine_show(ref,
  from=N)` past the end of a body answered with a header claiming to resume and nothing under it,
  which reads exactly like *the rest was empty*; `from=` on an item with no description at all was
  ignored in silence. Both now say where the body ends and what to ask for instead.


- **An item left open in the browser notices its blockers being finished.** The page polls, but
  it re-read only when something changed *that item* — so completing a blocker updated the
  blocker's page and left the parent's saying whatever it said when you loaded it, counts and
  strikethroughs included.

  It is worst exactly where the page is most useful: a milestone's contents are other items, so
  everything on it is derived from rows whose changes name somebody else. The page now watches
  the far end of every link it is showing, which costs no extra request — it already has them.

- **`subroutine link` offers all five relations.** Its help listed `blocks`, `relates-to`,
  `duplicates` and `derives-from` and left out `documents` — the one that says a decision or a
  specification governs a piece of work. It has always been accepted; nothing offered it, so
  almost nobody used it. On this instance it was 34 links of 1,181 while 277 links joining work
  to a written conclusion were typed `relates-to` instead.

  If you name a relation your workspace does not have, the refusal lists the ones it does — so
  a renamed or added link type is still discoverable, which the help alone cannot be.

- **A link in an item's history reads as a link.** Every one of them said *commented*, on the
  terminal and in an agent's history alike — so an item joined to thirteen documents reported
  thirteen conversations that never happened. A history is where somebody goes to find out what
  happened, which is the worst place for it.

- **Re-sending a field you did not change no longer records a change of meaning.** A client that
  reads a task, edits one field and sends the whole object back names its title in every
  request — and that moved `content_updated_at` even though the title was identical, as long as
  something else in the same request did change. It now reads what actually changed. Documents
  were never affected.

### Removed
- **A status, an item type and a tag no longer store a colour.** Three columns that the
  seeder wrote and nothing anywhere read, dropped in one migration. Colour on an item comes
  from its **project**, from a named palette, and is configured as a project setting — so a
  per-status hex was both unread and the wrong shape. Nothing you can see changes; if you had
  edited one by hand in the database, that edit is gone.

- **A project no longer stores a start date, a deadline or a timezone.** Three columns that
  have been in the schema since the first release, that no request could set, that no response
  reported and that nothing in the program ever wrote. Nothing you can see changes and no data
  is lost — there was never a way to put a value in one.

  If you want a body of work with a start and a deadline, that is a **milestone**: an item
  whose blockers are its contents, so it is a task and carries a task's dates. A project stays
  a place to file things.

## 0.7.6 — 2026-08-22

> **This release changes the database schema**, to `c9e4a1b73f52`.
>
> Install it, then run `subroutine db upgrade`. That reports both versions, takes a
> verified backup, migrates and checks the result — in that order. Stop the service
> first if you are running one; expect it to be down for the length of the migration.

### Security

- **A calendar feed's address no longer reaches this instance's access log.** The credential in
  a feed URL is a path segment rather than a query parameter, and the redaction that keeps
  sign-in links and misplaced API tokens out of the log rebuilt the query — so a path with no
  `?` in it went through untouched. Every poll wrote the whole address down, roughly every
  fifteen minutes, for as long as the subscription lasted.

  That is the worst credential to log: unlike a sign-in link it does not expire and is not spent
  by being used, so an old log file is a working feed.

  The short prefix is kept, so you can still tell which subscription is polling. `docs/hosting.md`
  now covers the half we cannot reach — a proxy in front of this logs the same line, and the
  usual advice there (log `$uri` rather than `$request`) does not help, because `$uri` is exactly
  where a feed's secret sits.

  If you have served calendar feeds and keep access logs, treat the feeds in them as disclosed:
  `subroutine calendar reset <ref>` gives one a new address without disturbing the subscription's
  settings, and `revoke` ends it.

### Added

- **`subroutine whoami` says when this machine's timezone is not the one your account uses.**
  Your account's zone decides which day a written date means and how your agenda is counted;
  this machine's is used only to seed the first account. Somebody who moves country, or whose
  account was made by `subroutine user create`, would otherwise meet that as *the dates are
  slightly wrong* with nothing to point at.

  A plain line rather than a warning — working from a laptop in another country is not a
  mistake — and silent when the two keep the same clock, which includes two spellings of one
  zone such as `UTC` and `Etc/UTC`.


- **A client can say which version it expects to be changing.** `expected_version` — §8.9's
  optimistic concurrency check — was accepted by five update routes and passed by no client
  method, so the whole of it was reachable over raw HTTP and from nothing anybody would write.
  `update`, `update_document`, `update_project` and `update_workspace` all take it now, on both
  transports.

  It stays opt-in: omitting it means *did not ask*, never *asked and passed*. Deliberately not
  offered at the command line or to an agent — a person's version is stale by however long they
  spent thinking, and for an agent a claim says *somebody has this* before the work rather than
  *you lost* after it.

- **`subroutine project update <key> --hide-nothing`** — offer every status in this project,
  whatever the workspace hides. The stored value has always had three meanings — inherit what is
  above, hide these, or override with nothing hidden — and the command line could spell two of
  them. The third was reachable over HTTP and from nowhere a person types.

  Saying `--hide-nothing` and `--hide-status` together is refused rather than resolved. Not
  offered on a workspace, deliberately: a workspace is the top of the chain, so unset and empty
  already mean the same thing there and the flag would change nothing.

- **`subroutine explain estimates`** — what a unit of estimate means, because the program and
  the person typing one did not agree. A day is twenty-four hours and a week is a hundred and
  sixty-eight, which is deliberate and documented in the code and was written down nowhere a
  reader would meet it: `explain` had no estimates topic, the capture examples all use hours,
  and the units are published only in `/v1/meta`.

  Nothing has changed about what an estimate *is*. The page says what `1d` costs, says that if
  you meant a working day you want `~8h`, and derives its table from the vocabulary itself so it
  cannot come to describe the units of a previous release.

- **Every button in the browser says what pressing it does.** Nine visual treatments had grown,
  each chosen where it was written, and no two agreed: *More*, *Cancel* and *Search* were one
  look doing three unrelated things, while *Save*, *Complete* and *Remove* were three looks all
  committing a change. *Complete* and *Show more* were indistinguishable — one changes an item,
  the other loads rows.

  There are six roles now. **Primary** commits what a form exists to make and is the only thing
  wearing the accent fill, one per form. **Action** changes an item and draws itself a box —
  *Complete* is one, with a tick. **Quiet** changes nothing and has no box, so *Cancel* stops
  looking like *More*. **Reveal** shows more and says so with a caret that turns. **Segment** is
  one control of a toggle. **Inline** reads as the link it stands in for.

  **Write | Preview is a segmented control**, both words always visible with the current one
  marked, rather than a button whose label was the other state — and it no longer wears the fill
  of a control that writes.

- **A request that can never finish is stopped and says so, rather than hanging.** Nothing
  bounded how long one statement could run, so a row lock, a query that would never finish or a
  database that had stopped answering all reached the caller as *silence* — which from outside
  is indistinguishable from a deploy, a network fault or your proxy, and has been read as
  exactly that. The new `request_timeout_seconds` setting is a bound, defaulting to **30
  seconds**; reaching it is `503 request_timed_out`, which says the request was given up on,
  that nothing it was doing was written, and that retrying may work.

  **PostgreSQL only**, because SQLite has no statement timeout of any kind. What SQLite has is a
  five-second wait for a contended lock, which is the case that actually hangs there, and it is
  unchanged. **It does not reach a backup**: `POST /v1/admin/backups` legitimately takes minutes
  and does not run on the request's own session, so no exception had to be written for it, and
  the same is true of a restore and of `subroutine db upgrade`. Set it to `0` to wait for ever
  as before.

  `request_timed_out` is a new error code, so a client matching on codes gains one it has not
  seen. It is deliberately not `service_unavailable`, which says the instance cannot serve
  anything: this instance is serving, and it was this request that did not finish.

- **Prose being written can be seen as it will read.** A task's description, a document's
  body and a comment box each carry a **Preview** button now, which renders what you have typed
  with the same Markdown renderer the item page uses. Press it again to go back; what you were
  writing is still there.

- **An item shows what refers to it.** Every `#42` written in a title, a description, a
  document body or a comment has been indexed since the first release and read by nothing, so
  *what refers to this?* was answerable on no surface. `subroutine show` now ends with a
  **Referred to by** section, `subroutine_show` carries the same, and
  `GET /v1/tasks/{ref}/backlinks` and `/v1/documents/{ref}/backlinks` answer it directly.

  A mention from a comment names the item the comment is on and says so, because a comment has
  no number of its own. A mention from a project you cannot see is not listed at all.

- **The browser notices when the instance is redeployed under it and offers to reload.** It
  compares the version that served the page against the one answering an hour later, and shows
  a line beside the work with a *Reload* button on it. It never reloads by itself — you may be
  halfway through writing something — and it is not a dialogue that has to be dismissed before
  you can carry on.

- **A project can say which statuses it does not offer, and everything under it inherits that.**
  `statuses.hidden` on `PATCH /v1/projects` and `PATCH /v1/workspaces`, and
  `subroutine project update <key> --hide-status blocked` — repeatable, and `--hide-status ''`
  offers them all again. A workspace that shrinks its vocabulary once shrinks it for every
  project below, unless one says otherwise. `GET /v1/projects` reports `hidden_statuses`
  beside `settings`: the raw map is what that project was *told*, and the new field is what is
  **in force**, resolved up the tree so a client need not walk it.

  **It narrows what is offered and refuses nothing.** Any surface may still set any status the
  workspace has — this is a preference rather than a permission, so it cannot break a script,
  an import, or anything that read the vocabulary before you changed your mind. The browser's
  status pickers are what read it today.

  **Two things are always offered whatever you hide**: the status an item is already in, so a
  control can never claim a state the item is not in; and the status new work is created in, so
  a project cannot make an ordinary task unfileable. A status key the workspace does not have is
  refused by name, with the ones it does have listed.

- **A workspace and a project can be given a colour, and everything under it inherits one.**
  `PATCH /v1/workspaces` and `PATCH /v1/projects` accept a `settings` map, and every task and
  document now reports `project_colour` — the colour in force for it, which is its project's
  own, or the nearest ancestor's, or its workspace's, or none. Colours are chosen from a
  **named palette** rather than given as hex, so the same choice can be rendered by any surface
  and is guaranteed to be legible in both light and dark themes; a value that is not one of the
  names is refused with the whole list.
  **Every row, board card, agenda line and item page carries a bar in that colour** — so on a
  page holding work from several projects you can see at a glance which is which, without
  reading a word. A project that has not been given one inherits from whatever is above it, so
  setting a colour on a workspace marks everything in it at once.
  Set one with `subroutine workspace update projects --colour indigo` or
  `subroutine project update web --colour teal`; `--colour ''` clears it. There is no control
  for it in the browser yet.

- **A project template no longer writes a setting nothing reads.** `visible_status_keys` was
  seeded into every project's `settings` by its template and consulted by no part of the
  program. It is gone; `template` itself is unchanged and still accepted.

- **Settings are validated against a declared registry.** A key nothing declares is refused by
  name rather than stored, and a map is merged **per key** — so setting one thing leaves
  everything else alone, and sending a key as `null` clears just that one.

- **The small labels on a row now say which *kind* of fact they are.** Every one used to be the
  same rounded lozenge, so a project, a tag, a status and *Blocked* looked alike and only the
  words told them apart. There are three shapes now: what an item **is** (its type, then its
  status) is filled; what is **true of it now** (blocked, blocker, overdue, deferred, claimed,
  repeats) is outlined; and **where it lives and whose it is** carries no box at all.
  **Addresses use the sigils you already type**: `#ops` for a tag and `@si` for a person, so a
  sub-project and a tag of the same name can no longer be confused. A project keeps the bare
  word. Every label still says its word, so nothing here is carried by shape or colour alone.

- **Tags appear on a row for the first time.** They reached the item page and no listing, board
  or agenda — so a label you had applied was invisible everywhere you would have looked for it.

- **An item's page opens with the same labels its row carries**, directly under the title. It
  was the one screen with no summary at a glance, and it is the one you land on from a card. The
  four fact-sheet lines that now repeat a label — status, type, assignee and tags — have gone;
  the project line stays, because only it can say a project is prioritised.

- **A board column stops repeating its own name on every card.** *Done*, *Cancelled* and
  *Superseded* say it once, at the top. **To do does not**, deliberately: `open`, `blocked` and
  `needs_input` all live in that column, so the label there is the only thing separating them.

- **A board column can be folded away, and the ones holding work that is over start folded.**
  *Cancelled*, *Superseded* and *Archived* now begin as a narrow strip with their name turned on
  its side and a count beside it, so a board full of abandoned and replaced work gives its width
  back to the work you are doing. Click the strip to open it again, or the small control at the
  top right of any open column to fold that one — the browser remembers, per column, until you
  say otherwise.
  **Nothing is hidden that you cannot see is there**: a folded column keeps its place in the
  order, says how many items it is holding, and stays a drop target, so you can still drag a
  card onto it. *Done* is deliberately not folded, because finished work is something you have
  to ask for and it is where *Show finished work* lives. An empty column stays open too — a
  board with nothing in progress is telling you something, and it is where you drag the next
  thing.

- **One project in a workspace can be prioritised, and its work rises.** `subroutine project
  prioritise web`, and `--none` to stop. Its tasks — and everything filed underneath it — sort
  higher in ranked listings and on your agenda under *Next*, while anything genuinely urgent or
  important in another project still comes first. That is the difference between this and
  putting a project on hold: nothing is hidden, and nothing else has to be.
  **One project per workspace, and choosing another moves it**, which is the whole design rather
  than a limit: a dial per project would let four quiet boosts accumulate until the order means
  nothing again, and nobody would remember setting them. Choosing web says so and says what
  stopped being the priority, in the same line. It is worth about half a step of one priority
  axis, deliberately not a number you can set. Work with no importance or urgency on it is
  unaffected, since there is nothing to raise.
  **In the browser** it is a button on any page narrowed to a project, and the project is marked
  wherever one is named — the masthead, the add and edit form, and the item's own details. A
  ranked list and the agenda say once, above the rows, which project is raising them.
- **You can say which timezone you are in.** `subroutine user timezone Europe/London`, and
  `subroutine user timezone` on its own reports what your account holds. It was settable when
  an account was made and by nothing afterwards, so somebody added by a colleague, or anybody
  who has moved since, was stuck with whatever the server was set to. Your own account and
  nobody else's — you know where you are better than anybody else does, so there is no
  permission that lets somebody set it for you. It decides which day a deadline counts as; it
  does not change how a date is written, since a day belongs to the item that has it.
- **A task can be filed underneath another one.** `subroutine add "Write the changelog"
  --under 12` puts it under item 12, which is the first step of breaking a piece of work
  into parts and handing any of them over. The API has accepted a parent since the
  beginning and no client could pass one, so until now it took a hand-written HTTP
  request. A parent you cannot see is reported as no such item rather than quietly
  ignored.
- **The masthead takes you to any project, not just any workspace.** It lists every workspace
  with the projects of the one you are in nested underneath and indented by name, so a
  sub-project is one choice rather than an address to type. **And it is there when there is
  only one workspace**, where it used to render the name as plain text: the only thing saying
  where you were could not be used to go there, which on the agenda left `/` as the only
  address you had.
- **Both project dropdowns are in alphabetical order within each parent.** They arrived in the
  order somebody created them, because a project's stored path is built from ids rather than
  names. The add and edit form keeps the Inbox at the top whatever it is called, since that is
  where an item goes if you say nothing.
- **Searching for `#42` opens that item instead of listing it.** Any query that is nothing but
  a ref goes straight there; if no such item exists it is an ordinary search, as is a bare
  `42` — a number on its own is something you might genuinely be looking for.

- **Your work can appear in the calendar application you already use.**
  `subroutine calendar create "My work"` prints one address; paste it into Google Calendar,
  Apple Calendar, Outlook or Thunderbird and anything with a date shows up there and keeps
  itself up to date. `--project`, `--mine`, `--type` and `--expires` narrow it; `calendar
  list` says when each subscription was last fetched, `calendar reset` replaces the address
  of one that has leaked without losing the subscription, and `calendar revoke` stops it.
  An item's start and its deadline are separate events, so neither hides the other, and an
  item that repeats on a fixed schedule arrives as a repeating event rather than as several
  hundred copies. The feed keeps a week of the recent past — most calendar applications
  delete an event the moment a feed stops sending it, so dropping finished work would erase
  a meeting from your calendar's history the moment you ticked it off.

  **The address is a credential**, and unlike every other one here it travels in a URL,
  because no calendar application will send anything else. It is shown once, it shows only
  what its owner may see at the moment somebody fetches it, and it stops working when that
  person's account does. An operator who would rather not have that at all can set
  `calendars_enabled = false`, and every feed address then answers 404 exactly as an address
  naming nothing does. Over HTTP it is `POST /v1/calendars`, `GET /v1/calendars`,
  `POST /v1/calendars/{id}/reset` and `DELETE /v1/calendars/{id}`, with the feed itself at
  `GET /v1/calendars/{prefix}/{secret}.ics` — the one public route that reads work.
- **An item's links say enough about each end to judge it without opening it.** In the
  browser they now carry the same marks a row on a list or a board does — the type, the
  status, the project, whether that end is blocked or blocking, who has it, and whether it
  repeats — so a reader can tell a bug from a decision, and a finished blocker from an
  outstanding one, at a glance. A closed item is struck through, and the heading says
  **N of M blockers done**, which the terminal has printed for a while and no other surface
  did. An agent reading an item gets the same count and an `(over)` on each finished end.
  The endpoints that report a link now carry those fields on `other`.
- **A listing says where each item lives, by its whole address.** `substation/dist` rather
  than `dist`, which no longer names one project. The label leaves out whatever the request
  already said — `subroutine list --project substation` shows `dist` and `tools`, not
  `substation/dist` and `substation/tools` — and disappears entirely when what is left is the
  same on every row, so an ordinary to-do list is unchanged. `subroutine show` and the agent's
  reading of an item both say the whole address too.
- **`project_path` on a task and on a document, and `path` on a project**, in every response
  and in `subroutine list --json`. It is what goes back into `--project`, `?project=` and
  `+key`. Composed once for a whole page rather than per row.
- **In the browser, that label is a link**, and clicking it narrows the page to that project.
  It leaves out whatever the address already said — from `/projects/subroutine` a row shows
  `ui`, from `/projects` it shows `subroutine/ui`, and from the agenda at `/` it leads with
  the workspace. Unlike the terminal it is never dropped when every row agrees: a page polls,
  so a label that vanished because somebody else filed something would be a control moving
  under the cursor.


- **A project can be put on hold, finished or archived** — `subroutine project update web
  --status on_hold`, and `status` on `PATCH /v1/projects`. Work in a project that is not
  running stops being offered as something to start: it leaves `list --ready` and the
  agenda's *Next*. It stays everywhere else — an ordinary listing still holds it, asking for
  the project itself still shows it, and a search still finds it — so putting a project down
  is a pause rather than a disappearance, and bringing it back is one command.

  Dated work is deliberately **not** hidden. Something overdue or due today stays on the
  agenda even while its project is on hold, because a deadline is usually a commitment to
  somebody else and pausing your own work does not cancel it.

  Three of the four statuses every workspace is seeded with had never been reachable: a
  project was given the default when it was created and no command, client or endpoint could
  ever change it.
- **A project's title, description and visibility, and a workspace's title, description and
  timezone, can be changed after they are created** — `subroutine project update` and
  `subroutine workspace update`. All six were accepted by the API and reachable from no
  client, because the only methods that existed were named for renaming and took nothing but
  the short name. The timezone is the one that mattered: every date in a workspace is read in
  it, so one set up in the wrong zone showed every deadline at the wrong time with no way to
  correct it.

  Short names are still changed by `project rename` and `workspace rename`, which say what
  stops working before they do it.

### Changed

- **A moment shown as a day is now dated where *your account* is, not where the server is.**
  A comment written at half past nine in the evening in Auckland was reported as having
  happened the next day; one written before eight in the morning in Los Angeles as having
  happened the day before. Thirteen places did this — a credential's last use and expiry, a
  calendar feed's last poll, and every comment and history line at the terminal and for an
  agent.

  This is the other half of the day rule below, and they are opposite fixes. A **day** is a
  label: it is shown in the zone that set it and never converted, because converting it moves
  somebody's deadline. A **moment** is a point in time and has no day at all until somebody
  names a zone, so it is always converted, into the zone of whoever is reading.

  **Two of the thirteen used the machine's timezone rather than the server's**, including the
  date heading `subroutine changes` groups work under — so either side of midnight it put two
  days' work under one heading and called it by the earlier name.

  `GET /v1/me` now reports `reader_timezone` beside the per-workspace one it already carried:
  the zone your account reads days in for a question that is not about a workspace. Where an
  instance is too old to say, the terminal uses this machine's zone **and names it** rather
  than guessing silently.

- **A day you write now means the day it is where your *account* is, not where your keyboard
  is.** `subroutine add "… by friday"`, `plan`, `defer`, `agenda <day>` and an agent's `plan`
  and `defer` all used to resolve the word against the machine they were typed on. Your agenda
  is counted in your account's timezone, so near midnight with the two differing, `subroutine
  agenda today` and a bare `subroutine agenda` could be about different days, and nothing said
  which.

  **For an agent it was worse than a mismatch.** Since 0.5.0 a relayed tool call runs *inside*
  the instance, so the "machine" whose timezone decided the day was the **server**. That is
  nobody's zone and not one anybody chose.

  Set yours with `subroutine user timezone <zone>`, and `subroutine whoami` reports it. If you
  have never set one, nothing changes: your account took this machine's zone when it was
  created.

  Two consequences worth knowing. Two accounts in different zones now genuinely file different
  Fridays — which is the truth of the arrangement rather than the third answer, matching
  neither, that was being sent before. And an older instance that does not publish the new
  field is unchanged: this machine's zone is still the fallback.

- **`GET /v1/meta` and `GET /v1/me` report `reader_timezone` on each workspace.** The timezone
  chain — explicit, then your account, then the workspace, then the instance — resolved for
  *you*, in *that* workspace. It is what the change above reads, and it is published so that a
  client never has to hold a copy of the rule to know what `friday` means.

  The raw `timezone` beside it on `/v1/me` is unchanged and still means what the workspace
  itself says, which is null where it says nothing.

- **The agent skill says that a report is not an assignment.** It described filing as something
  you do on the way to working — *"file the work before you start it"* — and had no sentence
  for the commoner case, where somebody has told you about a problem and what they want is for
  it to be written down. An agent read a reported defect as a job and started fixing it.

  Filing now stands as a complete act, the words that get misread are named — *urgent*, *this
  is a blocker*, *we shouldn't ship with this* are all facts about the tracker rather than
  instructions to act — and the skill's own description fires on somebody reporting a problem,
  which is what decides whether any of the rest is read.

- **`POST /v1/admin/backups` and `GET /v1/admin/backups` no longer report the backup's absolute
  path on the server.** A caller over HTTP is somewhere else by construction: they cannot open
  the file, and no endpoint takes a path — restore deliberately has none — so the one thing a
  reader might do with it is the one thing they cannot. What it did say is where the instance
  keeps its data. Each backup is still identified by `name`.

  `subroutine db backup` still prints the path, and should: it runs beside the file.

- **`subroutine show --json` answers `"history": null` when the record was not asked for**,
  where it used to answer `[]`. The key is still always present — one that appears only with a
  flag makes a script test for the key rather than read it — but `[]` was the answer to two
  different questions: *you did not ask* and *you asked, and nothing has happened*. A script
  knows which flags it passed; a reader assembling one answer out of several invocations does
  not, and one read the empty list as an empty history.

  **Anything matching on `[]` to mean "no history" should match on `null` instead**, or pass
  `--history` and read what comes back.

- **An agent asking what is on today gets the same agenda everybody else does.** It used to
  be given three of the five sections — overdue, due today and the week ahead — and the two
  it was not given are the ones most days actually have anything in. On this project's own
  instance 11 of 170 open tasks carry a date, so an agent was told *nothing on today* while
  the same instance showed a person twenty ranked items. It now gets work in progress and
  the ranked backlog as well, **and each row says which section of the day it belongs to**,
  so a suggestion is not mistaken for a commitment. `limit` narrows it, which it silently
  did not before.
- **A project key is now unique among its siblings rather than across its workspace, and a
  project is addressed by its whole path.** `substation/dist` rather than
  `substation-substation-dist`: `web-ui` and `marketing` can exist under any number of
  parents. A bare name still works wherever it names one project, and is refused with the
  candidates listed when it names several — so nothing already written stops working, and
  the refusal is what teaches the longer form. The path is accepted by `--project`,
  `?project=`, `+key` in a captured line, `use --project`, `token create --project`, and as
  the address in `/v1/projects/…`.
- **`POST /v1/tasks` answers 404 rather than 422 when a captured line names a project that
  is not there.** The two ways of naming a project on that request — `+key` inside `text`,
  and the `project` field — were refused with different statuses for the same mistake. Both
  are 404 now, which is what the field error has always said.
- **A `.subroutine` marker records a project's whole address**, and one written before this
  goes on resolving. Existing markers are rewritten by `subroutine use --here --project …`,
  which the program suggests when it notices.

### Fixed

- **A served instance no longer accepts writes against a database it has not been migrated
  onto.** Between new code being deployed and `subroutine db upgrade` being run, one instance
  gave three different answers to the same condition: `/readyz` said 503 and named both
  revisions, an agent's tools refused with the same sentence, and an ordinary `POST` over HTTP
  succeeded. Writes are now refused with `409 schema_mismatch`, naming both revisions and the
  remedy.

  **Reads are still served**, deliberately. Refusing to start would take away the `/readyz`
  sentence — you would get a connection refused and have to read the journal — and would stop
  somebody looking something up over an upgrade they are not part of.

  The limit is worth knowing rather than discovering: a migration that *backfills* an existing
  column leaves it present and empty until it runs, so a read can be complete, plausible and
  wrong. This stops you writing on top of that; it cannot stop you being shown it.
  [docs/hosting.md](docs/hosting.md#upgrading) says so.

- **A credential narrowed to some kinds of read can ask what has changed.** `GET /v1/changes`
  and `subroutine_changes` narrow by tasks, projects and documents at once, and each enforced
  its own read scope — so a token scoped `task:read` was refused the whole feed because of a
  kind it had never asked about. The agent skill names this as the first call of a session, so
  such a credential failed before doing anything.

  It now covers whatever the credential may read, and **says which**: the response carries
  `covers`, and an agent is told *this feed covers tasks and documents*. Stated on every
  answer, narrowed or not, because otherwise an empty feed means either *nothing happened* or
  *I am not shown that* and there is no way to tell them apart.

  A credential that may read none of them is still refused rather than handed an empty page.

- **Turning calendar feeds off now stops new ones being made.** `calendars_enabled` was read
  only where a feed is served, so on an instance with it off `subroutine calendar create` and
  `POST /v1/calendars` still handed you a URL — one that answered `404` for ever.
  `docs/connecting.md` told you that a refusal there meant feeds were turned off, and the
  command was never refused.

  **Listing and revoking keep working with the feature off**, deliberately: turning something
  off must not be a way to trap a credential that is already in the world, and an operator who
  disables feeds *because* one leaked needs to be able to end it. Resetting counts as making,
  because it hands back a new working URL.

- **`GET /v1/tasks?format=compact` shows a day-scale date on the day it was meant.** The cheap
  listing format truncated the stored instant with no timezone, so a plan read a day early for
  anybody east of UTC and a deadline a day late for anybody west of it. Every other surface —
  the terminal, the browser, an agent's row and the calendar feed — already converted; this
  column was the last one that did not.

  Nothing has been stored wrongly; only this rendering was affected.


- **`subroutine calendar create --type ''` is refused rather than read as every type.** An
  empty type filter has always been turned down — a calendar showing no item types shows
  nothing, and reading that as *no filter* answers it with *everything*. The command dropped
  blank values and then treated an empty list as *nothing was asked*, which is exactly the
  answer the refusal exists to prevent.

- **An agent is told when its listing was cut.** `subroutine_list` and `subroutine_search`
  returned exactly the number asked for and nothing else, so twenty results and *the first
  twenty of many* read identically — while the agenda, in the same tool, has always said "N more
  not shown". It says so now, and stays silent when the list really is everything.

- **The conventions an agent is told to read no longer guess at their own completeness.** That
  index worked out whether it might be short by counting rows against the page size, because at
  the time no client could see the server's own answer. It can since the last change to paging,
  and the count was wrong in both directions: two statuses of half a page each added up to a
  claim of truncation, and one page that was exactly full and complete made the same claim.

- **An agent asking too much of the database is told so, not shown the query.** A statement
  this instance stopped waiting for — a timeout, a lock, a deadlock — reached an HTTP caller as
  `request_timed_out` with a remedy, and reached an agent as SQLAlchemy's raw text: the
  statement, the values bound into it, and a link to somebody else's website. The MCP tools run
  inside the instance on the same bounded session, so both surfaces meet this and only one of
  them handled it. Both now say the same sentence.

- **A refusal names the bound that actually applied.** The same message said "after N seconds"
  for a deadlock and for a lock wait, neither of which `request_timeout_seconds` bounds — a
  deadlock is broken by PostgreSQL's own detector, and this instance deliberately sets no lock
  timeout. On an instance with the bound turned off it read "after 0 seconds". The number is
  named only where it is the number that fired.

- **A repeating item is one event on a calendar, not two.** A repeating series is stored as a
  rule plus one live occurrence, and the feed sent both — the rule as a recurring event covering
  every date, and the live occurrence again as a separate event sitting on top of one of them.
  Every finished occurrence still inside the seven-day past window doubled up the same way.

  An occurrence you have **moved** is still sent on its own, because the rule no longer
  describes where it is. Dropping those would have shown you the time a meeting was going to be
  at rather than the time you moved it to, which is worse than the duplicate.

- **Prioritising a project no longer takes narrowed credentials offline.** A workspace with a
  prioritised project resolved that project through the check that refuses a caller whose token
  does not carry `project:read` — and that resolution happens on every ranked listing and on
  `GET /v1/me`. So one `subroutine project prioritise` turned three of those into a 403 for
  every token in the workspace scoped to reading tasks alone, naming a permission the caller
  had never used.

  Nothing was disclosed by the fix: a project the caller cannot see is still absent, and still
  contributes no ranking.

  Upgrading matters only if you have prioritised a project **and** issued a narrowed
  credential. If you did and things stopped working, this is why, and nothing needs undoing.

- **A day in a calendar feed and on an agent's row is the day it was written for.** Both took
  the calendar date of the stored UTC instant. An all-day deadline is stored as the last
  microsecond of its day and an all-day plan as the first, both in the writer's own timezone —
  so outside UTC one of the two always fell on the wrong date: a Los Angeles deadline arrived a
  day late, a London plan a day early, and in a calendar a reader sees a date and never a
  conversion.

  The terminal and the web page have converted since the rule was written; these were the two
  surfaces that did not. All three now go through one function, so there is one place to be
  right.

  A knock-on the fix uncovered: an all-day event's end is a calendar day after its start, and
  that is not twenty-four hours after it. On the night the clocks go back, midnight plus a day
  is 23:00 the same evening — which would have published a zero-length event, and some
  calendars hide those entirely.

- **A document listing can be asked which documents are *in force*, by a name a workspace
  cannot rename.** `GET /v1/documents?status_category=current` — draft, current, superseded or
  archived — beside the status key it already took. `GET /v1/tasks` has taken a category since
  0.4.0; this one had only the key, and a key belongs to the workspace and may be changed.

  That was not a degradation but a failure: an installation that renamed `active` was answered
  *there is no document status called 'active' here*, because both transports refuse an unknown
  key by name. So a client asking the question with a literal — which is what the agent-facing
  index of what binds you had to do — stopped working entirely rather than answering emptily.

  The index now asks in one request per kind instead of one per status, and the signpost for a
  client without resources points at the same narrowed question rather than at every document
  there is.

- **`subroutine changes --limit N` reads N changes over a network connection, not one page of
  them.** Every other listing learned to follow a page boundary last week; the change feed did
  not, because its cursor is not the opaque one the others hand back — it is the `seq` on the
  last row you were given, which §5.11 publishes precisely so a client can store it between
  polls. So a caller asking for 500 changes was handed `max_page_size` of them, honestly
  labelled and short.

  Asking for the newest changes — which is what you get with no `--since` — still returns one
  page over a network connection, and says so. The feed runs forwards, so there is no way to
  ask it for the events *before* a page; resuming from a `--since` you name reads as far as you
  like.

- **A listing with no limit is one page on both transports.** Last week's paging fix taught the
  HTTP client to follow the cursor until it held what the caller asked for — and a caller that
  named no number gave it nothing to stop at, so it read to the end of the table while the same
  call through the local client returned one page. `has_more` was correct on both; the row
  counts were not.

  A limit-less listing now leaves the instance to apply its own `default_page_size`, which is
  the number the local client already used. Ask for a number to read past it.

- **A client reads past the first page, and says when it has not.** Every listing method — on
  both transports — read a response's `items` and threw the rest of the envelope away, so
  `limit=500` returned `max_page_size` rows and nothing said so. The API was correct throughout:
  it caps one response, answers `has_more: true` and hands back a keyset cursor.

  **Worse than a plain truncation**, because the way a caller detects a short answer is to ask
  for one more than it wants — ask for 501, receive 200, conclude that is all there is. The
  CLI's *…and more* was exactly that trick, so the flag whose job is to say *this list is not
  everything* was the least able to.

  `limit` is now what the caller asked for and `max_page_size` still bounds one response, which
  is what the setting has always meant. A listing is still a list, so nothing that reads one has
  to change; what it gains is `has_more`.

- **A link made from the far end records the item the reader was actually on.** *"The action
  occurs on the item which is edited to add the link"* held everywhere except one control: the
  browser implemented *blocked by* by swapping the ends and posting to the other item, so the
  event named an item nobody had opened and `touched_at` listed it as worked on.

  `POST /…/links` takes a `direction` now — `outgoing` by default, which is what every caller
  already sent. The stored row is unchanged: a row records a direction and there is only one of
  it, so the row and its event deliberately name different items on this one path. The row says
  what is true; the event says what somebody did. Withdrawing an incoming link is the same fix.

- **A row with nothing to compare sorts last in the browser, whichever way the list was
  asked for**, matching the `NULLS LAST` the server applies in both directions. It used to
  reach a comparison that contradicted itself — `NaN !== NaN` is true and neither `NaN < x`
  nor `x < NaN` is — so a page containing one could come out in no order at all rather than
  in the wrong one. Latent: every request asks for the fields an ordering can use.

- **A captured line that names a project which does not exist says how to make one.** Its two
  structural tokens behave oppositely on first use — `#errand` creates a tag silently and
  `+music` is refused — which is deliberate, since a tag is a label and a project is structure,
  and was written down nowhere. `explain capture` said `+KEY` *"puts it in a particular list"*
  without saying the list has to be there first, so the rule was reachable only by getting it
  wrong. The refusal listed every project that does exist, which answers *which did you mean*
  and not *and if I meant a new one*.

  Both now say it. Nothing about what is accepted has changed.

- **The add form and the edit form put a field in the same place.** They are the same component
  in the same order, but the number of columns was derived from the width available — and the
  edit form sits inside a card, 50px narrower, which at a 190px minimum is a whole column. So
  the add form wrapped after five fields and the edit form after four, and importance and
  urgency, the one pair that has to be read together, fell on different rows in one of them.

  The count is declared now rather than derived, so it depends on the window and not on which
  form you opened. **Four at a full-width window**, which is the most the narrower of the two
  can hold at the same field width.

- **Editing a document in the browser offers a document's fields, and saving keeps its body.**
  Pressing **Edit** on a document showed a task's form: an empty *Description* where its body
  should be, a task's dates, importance and assignee — and no way to reach the body at all.

  **And pressing Save from that form emptied the document.** A body left blank on a revision is
  taken as *cleared*, which is right and is the only way to empty one; a form with no body
  control looks identical from there, and until now nothing could produce one. Both halves are
  fixed: the form follows the item's kind, and a revision clears the body only where the form
  actually had one to empty.

  If this caught you, `GET /v1/documents/{ref}/events` says what changed and when.

- **The rows a page shows come from the workspace its address names.** Going into a project
  from an item opened elsewhere, or stepping forward onto such an item, left one workspace's
  backlog under an address naming another — and the switcher, the capture box and the search
  went on naming the workspace you had left. A linked item on such a page was addressed into
  the wrong workspace too, so following a blocker opened whatever wore that number there.

- **An item opened from the agenda is furnished from its own workspace.** Its status picker,
  the projects its edit form offers, who it can be handed to, and which controls are drawn at
  all were all fetched for the workspace the switcher held — so an item in another workspace
  offered statuses it cannot be moved to and omitted the ones it can, offered projects it
  cannot be filed in, offered people who are not in it, and drew Edit, Complete and the comment
  box for a reader who may only read there. Every one of those would have been refused when
  pressed.

  Nothing is offered while the item's own workspace has not answered, and nothing is offered at
  all if that reader cannot see it — an empty control rather than a confidently wrong one.

- **A change made from an open item goes to that item, not to whichever item wears the same
  number in the workspace the browser's switcher happens to hold.** Opening an item from the
  agenda at `/` — which spans workspaces — left the page correctly showing that item while
  every write it offered named the *other* workspace. Changing an item's status cancelled the
  item wearing the same number somewhere else, and the re-read afterwards followed it — so the
  reader was left in front of a different item, in a different workspace, which they had just
  altered.

  It reached seven controls: the status picker, **Complete**, the assignee, the comment box,
  linking, unlinking and **Save** — the last of which carries the title, the description, both
  dates and the status, so against the wrong item it overwrote all of them in one request. Only
  the status one had been noticed. Nothing is unrecoverable: `GET /v1/tasks/{ref}/events` says
  what changed on an item and who changed it.

  Two reads had the same fault and are fixed with it: stepping **Forward** onto an item outside
  the switcher's workspace opened the wrong one, and a `#42` written in such an item's prose
  linked to whichever item wore that number somewhere else.

  **The instance was doing as it was told throughout** — `?workspace_id=` was resolved
  correctly, and a ref being unique per workspace is the design. Nothing on any other surface
  was affected: the terminal, the API and an agent each name a workspace explicitly.

- **A search ranks a title match above a body match.** Ranking was term frequency and density
  alone, so a long description mentioning a word repeatedly outranked the item whose *title*
  was about it — searching this project for `seeded` put the item called *A search for 'seeded'
  finds 'seed'* fifth, below three body matches and a 97 KB specification. A title now counts
  for two and a half times the prose beneath it.

  **Which rows a search finds is unchanged**; only their order moves. PostgreSQL only, like the
  index itself — a SQLite instance answers `q` the way it always has, unranked.

- **The agenda says when something was dated in a different timezone from your own.** A
  deadline set for the end of somebody's UTC day falls just past the end of a London reader's,
  so the row said *due Thu 20 Aug* under a heading meaning *not today* — two correct rules
  meeting on one line with nothing to explain them. A date is still shown for the day it was
  set and still bucketed against your day; what is new is a line saying so, and only when the
  zones actually differ.

- **A comment says who wrote it.** `GET /v1/tasks/{ref}/comments` returned `author_id` and no
  name, so the one view whose whole purpose is reading what people recorded could not say who
  recorded it without a lookup per line. There is an `author` field beside the id now, resolved
  for a whole page in one query, and `subroutine show` prints it beside each date — five of
  eight accounts on a typical instance are agents, so *who wrote this* is the difference
  between a colleague's note and a machine's.

- **A scripted search says why each row matched.** `subroutine search <term> --json` now
  carries `matched` — `title`, `description`, `body`, `number` or `elsewhere` — the same cell
  the terminal has shown beside each hit since 0.7.0. Without it a script got the row and not
  the reason, and a hit whose title does not contain the term reads as a broken search. It is
  the computed cell rather than the fields it was computed from, so a listing does not grow
  every hit's whole description; `null` on any listing that was not a search.

- **Asking for finished work by its status *key* finds it.** `?status=done`,
  `subroutine list --status done` and an agent's `status="done"` all answered nothing on an
  instance full of completed work, while asking the same question by category or by
  `completed_at` answered correctly. A listing hides finished work unless asked, and naming
  the finished status was not recognised as asking — so the rows were found and then filtered
  away.

  It is decided by the status's **category**, not by the word, so an installation that has
  renamed `done` still gets the right answer. `status=done&include_completed=false` is now
  refused as the contradiction it is, naming `status` — the parameter you actually sent —
  rather than one you did not.

- **An agent is told everything that binds it here, not only the decisions.**
  `subroutine://conventions` — the one channel a connecting agent is instructed to read before
  its first write — asked for documents of type `decision`, so a specification, a design or a
  dead end that was *in force and governing* reached nobody. Measured on this project's own
  instance: six such documents, the release procedure and the accountability model among them,
  with nothing wrong with how any of them was written.

  It now asks whether a document **is in force**, and lists every kind that binds a reader —
  decisions, specifications, designs and dead ends — **grouped under headings that say what
  each obliges you to**, because *we decided this*, *the specification says this* and *this
  route is closed* are different obligations. Findings and notes stay out: they describe
  rather than bind, and the index says so and points at them.

  **Two smaller faults went with it.** It relied on the default page size, so an instance with
  more than fifty of anything would have listed a page and implied it was the whole set; each
  kind is now fetched with an explicit bound and says plainly when it comes back full. And it
  sent the status key `active` as a literal — a key an installation may rename — which did not
  merely empty the index but failed the whole resource with *there is no document status called
  'active' here*. It reads the category instead, which cannot be renamed.

- **A plain date given to `due_before` or `due_after` is answered instead of failing.**
  `?due_after=2026-08-18` returned a 500 and told the caller nothing about the parameter they
  had sent; only a full timestamp worked. The two are now read exactly as `due_at.lt` and
  `due_at.gt` are, so they take a date, a timestamp *or* the relative words `/v1/meta` publishes
  — `yesterday`, `start_of_week+3d`, `now-1y` — and a date takes in the whole day it names, in
  your own timezone. A value that cannot be read is now a 422 naming the parameter.

- **`/readyz` notices when the database underneath a running instance has been replaced.** It
  reported *ready* on a process whose database file had been swapped out from under it — the
  process keeps its handles on the old file, so its reads succeed against data nobody else can
  see and every probe answers 200. Somebody confirming a restore had worked was told it had. It
  now compares the instance identity it started on against what the database says and answers
  503 when they differ, naming both.
  **A `db restore --as-clone` will make a running service report not-ready, and that is
  correct** — a clone is deliberately a new instance, so the process is serving something that
  is no longer what your agents and configuration refer to. Restart it. A `--recover` restore
  keeps the identity and changes nothing. This is not a substitute for stopping the service
  before restoring: it can only see a replacement that changed the identity.

- **The trash now holds work you had finished before you deleted it.** `subroutine list
  --trash` and `GET /v1/tasks?deleted=true` left out anything already marked done or cancelled,
  because a listing hides finished work unless you ask — so an item you completed and then
  deleted was readable by its number and appeared in no listing at all. Measured on a real
  instance: three of twenty-six. Asking what you deleted is a question about deletion, and what
  the item's status happened to be is no part of it. `include_completed=false` still narrows the
  trash if that is what you want.

- **A filled label shows its word.** The type and status labels added above rendered as blank
  grey lozenges in both themes — the rule named a colour that does not exist, so the browser
  dropped it and the text took the colour of its own background. Fixed before anybody upgrading
  would have met it.

- **A claim now reads as the state it is.** A row said `si is on it`, and an expired claim said
  `si left it` — a past event drawn as though it were a property of the item. It says
  `claimed by @si` while somebody holds it and nothing once the lease has run out, which is what
  the terminal and the agent have always done. The agent's own wording moves from `held by` to
  `claimed by` to match, so all three surfaces use the word the `claim` command uses.

- **An item that is blocked no longer says so twice.** `blocked` is both a status somebody sets
  and a state worked out from what an item is waiting on, so a card could carry two identical
  labels meaning two different things.

- **Setting a deadline to *today* now puts it on today.** A task whose deadline you changed had
  its dates read in the timezone it was *created* in, whoever changed them and wherever they
  were — so somebody in London setting *due today* on a task filed in UTC stored the end of a
  day that had already finished where they were standing. The item then sat under *Next 7 days*
  while its own row said *due today*: one screen, two answers, and nothing to say which was
  right. Deadlines, starts and defers are now read in your own timezone, per the documented
  order — an explicit one, then yours, then the workspace's, then the instance's — and the task
  records the zone the date was actually written in, so what you are shown and where it is filed
  can no longer disagree.
  **Nothing is rewritten behind you**: a task keeps its zone until somebody changes one of its
  dates, so editing a title from another country leaves every date on it reading exactly as it
  did. Existing deadlines are untouched and will read as they always have until they are next
  changed.

- **Making a start date a whole day is now in the item's history.** Switching a start from a
  time to a whole day, where the two happen to be the same moment, changed the item and left no
  record of it — so a change feed said nothing had happened while anybody holding the older
  version was quietly refused.

- **A search at the terminal no longer drops its best matches.** `subroutine search` fetched
  more rows than it was going to show, then cut them down using the *wrong* order — by date
  rather than by how well each one answered — before ranking whatever survived. So the best
  match could be missing from a short page entirely, and only appeared once the page was big
  enough to hold every result. Measured on a real backlog: a search for *timezone* showing four
  results left out the single best one at every size below fourteen. Searches that show
  everything they found were always right, which is why this went unnoticed.

- **An agent searching now gets the same answer as the terminal and the browser.** Asking an
  agent for a page of results returned tasks first and then documents, each ranked within its own
  half — so on a short page a document that answered the question better than anything else was
  not merely listed late, it was missing. Measured on one instance at one moment: a page of four
  shared **one row** with the page a person got for the same words. Both kinds are now asked for
  in full and the merged answer is cut to the page, which is what the terminal has always done
  and what the browser does — so the best answers come first whichever kind they are.
  Ordinary listings for an agent are merged the same way, for the same reason.

- **Search says what it does rather than listing where it looks.** The browser's search box said
  *"Search titles and descriptions"* and now says *"Search anything"*; an agent was told search
  covered *"titles and bodies"*, and the terminal's help named the title and what you had written
  about an item. All three had been out of date since search started reading comments, and none
  of them mentioned that typing a number finds that item. Nothing about searching has changed —
  what changed is three sentences that had quietly stopped being true, and they are worded now so
  that reading somewhere new does not make them false again.

- **`subroutine login link` works on a fresh install, instead of asking you to configure
  something first.** The README gives new self-hosters `subroutine serve` and then
  `subroutine login link`, and the second command refused unless `public_url` was set — so the
  quick start told you to do something that did not work, and the way out was a setting nobody
  had been asked to think about yet. Where the instance listens only to this machine, the link
  now uses the address `serve` prints, and says so: it works in a browser here, and if you
  reach this instance some other way — through a proxy, or from another machine — set
  `public_url` and make a fresh link. An instance listening beyond this machine with no
  `public_url` still refuses, because `0.0.0.0` is not an address anybody opens and only you
  can say which one they should. The same link over the API is unchanged.

- **`subroutine today` is now `subroutine agenda`, and the old name is gone.** **This is a
  breaking change**: `subroutine today` no longer prints anything, it says where the command
  went and stops. Scripts and aliases naming it need one word changed. It is the one thing in
  the product that was not already called an agenda — the endpoint, the client method and the
  browser's own page all were — and one name across every surface is what makes *they should
  all say the same thing* something you can rely on rather than something you have to check.
  A bare `subroutine` still prints it, as it always has.
- **Your agenda is counted in your own timezone on every surface, not in the timezone of
  whichever machine you typed on.** `subroutine agenda` used to send its own machine's zone to
  every instance it asked, so the terminal could be about a different day from the page and
  from what an agent was told — and on two connections in different zones the value sent
  matched neither of them. Every surface now lets the instance resolve your zone the same way:
  your account first, then the workspace, then the instance.

  **If your machine's zone differs from your account's, say which one you are in** —
  `subroutine user timezone Europe/London` — or your days will be counted where the server is.
  Two connections whose accounts disagree are now told about rather than quietly resolved to a
  third answer, and `--json` says which zone each one counted in.

  This does not change how a date is *written*: a day-scale deadline still reads as the day it
  was set for, because re-rendering a day through another zone would make it a different day.
- **`subroutine agenda` can be asked about another day, and how far ahead to look.**
  `subroutine agenda tomorrow`, `agenda friday`, `agenda next tuesday`, `agenda 2026-09-01`,
  `agenda +2w` — the same words `subroutine plan` and `subroutine defer` already take, so
  there is nothing new to learn. `--days 2` moves the look-ahead, so `agenda saturday --days 2`
  is the weekend and `agenda next monday --days 5` is next week without either needing a word
  of its own. A day other than today is named at the top, because anything already late shows
  under Overdue whether or not it was late on the day you asked about.
- **An offset can be written on its own** — `+2w` means `today+2w` — wherever a day is typed
  at the command line. `+` opens a project in a captured line, so it is the command line's
  alone and `subroutine explain dates` says so.
- **The agenda says how much dated work it is not showing.** A deadline further out than the
  next seven days was in no section at all — the undated pile takes only work with no dates,
  so anything dated left the view entirely and came back a week before it was due. The agenda
  is still a day view and still ends at that edge; what is new is that it tells you how much
  is past it, and names the listing that shows you. It says nothing when there is nothing.
- **The agenda is in the same order wherever you read it.** The terminal re-sorted every
  section after merging your connections, and it re-sorted on different keys from the ones
  the instance had used: by item number where the instance separates ties by age, and not at
  all where an appointment's start date is what orders it. So work with no deadline appeared
  in what looked like an arbitrary order, and the page and `--json` could disagree. The
  ordering is declared once now and both read it.
- **Relating two items from both ends no longer records it twice.** `Relates to` means the
  same thing whichever item you start from, so linking back from the other one stored a
  second identical row — and the item then showed the same line twice, with no way to tell
  them apart. Links that already exist are left as they are.
- **A machine where nobody has run `subroutine init` is told so, instead of filling the
  log with a stack trace.** Asking an agent a question before setting anything up wrote
  around 200 lines of traceback per message, ending in a database error — so the first
  thing a new user saw suggested something was broken, when the answer is one command.
  The API now answers the same sentence the terminal has always given.
- **The add and edit form can tell two projects with the same key apart.** A key only has
  to be unique among its siblings, so a workspace holding `substation/dist` and
  `websites/dist` offered two identical choices and filing into either was refused. The
  form sends the whole address now, and an item you are editing shows the project it is
  actually in.
- **`today`, `tomorrow` and `yesterday` mean the whole day, wherever you write them.** A
  deadline of `--due today` was stored as the very first moment of today, so it was
  already overdue by the time you read it back — while the same word typed into quick
  capture was read correctly. Every surface agrees now, and a deferral of `today` still
  means the start of it, because that is what the word means there.
- **A filter bound naming a day takes in the whole of it, as `subroutine explain dates`
  has always said.** `--filter created_at.lte=yesterday` stopped at the first moment of
  yesterday and so included almost none of it; a literal date in the same place already
  behaved correctly. The two spellings now agree.
- **Giving a task a deadline no longer takes it off the agenda.** On the web, dating
  something removed it from the page until the day it fell due — so the one edit you make
  to be sure of a piece of work was the edit that hid it. The agenda now shows the same
  seven-day look-ahead the terminal does. A deadline further out than that is still only
  visible in a listing, on every surface.
- **A very large number written after a `#` no longer refuses what you wrote.** A comment
  or a description that mentioned one — an order number, an identifier from another
  system — was rejected in full, and the message sent you off to check that the database
  was reachable. A number too big to be an item's own number is left as ordinary prose,
  which is what it is.
- **The masthead's home link takes the page home, not only the address.** Clicking
  **Subroutine** from a board narrowed to a project put `/` in the address bar and left the
  page exactly as it was — and the agenda then arrived at the board's full width. It also
  carried the board and the completed filter to an agenda that has neither; `/` is now `/`.
- **The workspace control says what is showing, and goes both ways.** On the agenda it marked
  a workspace selected while the page held every workspace — and a `select` fires no change for
  the option already chosen, so the one it named was the one it could not reach. It reads
  **All workspaces** there now, which is a real choice rather than a hint: picking it from a
  workspace goes back to the agenda.
- **The agenda at `/` says which workspace every row is in**, whether or not they all happen
  to agree — in the item's number as well as in the project label beside it. It named none
  when they did, which is the one page whose address names no workspace.
- **A row's address no longer runs into the title beside it.** On the agenda at `/`, where a
  row says which workspace it is from as well as the number, the address overflowed the fixed
  column it sits in and overlapped the title by ten pixels. That column is a floor now rather
  than a width, so an address of any length has room for itself.
- **An item opened from a board is read at the reading measure.** It inherited the board's
  uncapped width, because the frame asked which view was selected rather than whether a board
  was on screen — so the same item was full-width when opened from a board and correct when
  the address was refreshed.
- **A cancelled item at the end of a link no longer reads as done.** The browser marked any
  end with a completion date as `done`, and an item is given one when it is cancelled as well
  as when it is finished — so work somebody abandoned looked like work somebody had finished.
  Each end now shows its own status.

## 0.7.5 — 2026-08-17

> **This release changes the database schema**, to `c7d419e6a2b8`.
>
> Install it, then run `subroutine db upgrade`. That reports both versions, takes a
> verified backup, migrates and checks the result — in that order. Stop the service
> first if you are running one; expect it to be down for the length of the migration.
>
> It renames two columns, moves one field into another and adds one. **Nothing is
> reclassified**: anything that was deferred stays deferred and goes on behaving exactly
> as it did.

### Security

- **Everything a backup writes is owner-only, not just the backup.** The note recording how many
  rows were copied was written at whatever umask was in force, so a directory of `-rw-------`
  copies carried a world-readable file beside each one. It is row counts rather than rows, which
  is why this is small — but a backup directory where one file in two is readable by every
  account on the machine is not what the other half of it promises.

- **A credential sent in a URL is caught however it was capitalised.** `?token=` was refused by
  name, kept out of the access log, and answered with *treat that token as compromised*.
  `?TOKEN=` was none of those: the value was written to the log verbatim and the caller was told
  they had misspelled a parameter, which reads as a typo to correct rather than a secret to
  revoke. Query parameter names are case-sensitive in HTTP, and whether the server would honour
  one is a different question from whether a credential reached a log.

- **A credential that may write in one project can now only comment there.** `comment:write` has
  always been one of the five verbs a credential's write set narrows, and it was the one the
  check never reached — so a token issued `--write acme` could add to the record of every project
  it could *read*. Adding to somebody's record is changing it. This affects only credentials
  issued with `--write`; one issued without a write set reaches wherever it can read, exactly as
  before.

- **A database password is no longer written onto a command line.** `pg_dump` and `psql` were
  handed the whole URL, so for the length of a backup every process on the machine could read
  the password out of `/proc`. It travels in the child's environment now. Nothing changes where
  PostgreSQL authenticates over a Unix socket, which is the ordinary setup.

- **`subroutine db copy` survives a sub-task, a section or a sub-project.** Rows were inserted
  in whatever order the source returned them, and five tables here point at themselves — so a
  child arriving before its parent was refused by the database, and `add`, `add`, `move --under`
  was enough to make the SQLite-to-PostgreSQL migration permanently impossible. It also refuses
  a target holding tables it does not recognise, rather than reading somebody else's database as
  empty.

- **There is a limit on how large a request body this reads**, `max_body_bytes`, ten megabytes
  by default. `docs/errors.md` has described one since the first release and there was neither a
  setting nor a check, so a caller could stream as much as it liked at a route that would then
  try to parse it. Nothing anybody sends comes near it.

- **Nothing this API answers is cached by a proxy in front of it.** Responses carried no
  `Cache-Control` at all, and the one protection HTTP gives by default is for requests carrying
  `Authorization` — which the web UI's do not, because it signs in with a cookie. The app's own
  files are still cached, as they were.

- **A repeat that names a date which does not exist is refused.** "The 31st of February" was
  accepted, stored, and described back to you as `every day, on 31 February` — and asking when
  it next came round spent nearly three seconds of the server working out that it never does.
  A rare date is not an impossible one: 29 February, and the 31st of whichever months have one,
  are unaffected.

- **A page left open stops saying an item is deferred once it is not.** *Overdue* and *deferred*
  are worked out from the clock as the page draws, which is what keeps them right as time
  passes — but nothing redrew the page unless something on the instance changed, so on a quiet
  afternoon they were as stale as if they had been fixed when the page loaded. The poll redraws
  now. It asks for nothing extra to do it.

- **The workspace switcher tells a screen reader what it is.** It was the one control in the app
  with no accessible name — announced as a combo box and nothing else, while being the thing that
  decides which backlog you are looking at.

- **The web UI stops offering controls you are not allowed to use.** A read-only member — and
  every agent holding a narrowed credential — was shown Edit, Complete, the status and assignee
  controls, the comment box, the link box and Remove, and every one of them was refused when
  pressed. `/v1/me` has always said what you may do; nothing read it.

- **You can sign out of the browser**, and a session that lapses while you are reading now says
  so. The endpoint has existed since sessions did and the page offered no way to reach it; and
  the ten-second poll swallowed the refusal, so the page went on re-rendering the same rows for
  ever while every control on it quietly failed.

- **A refused write no longer takes what you typed with it.** The capture box, the link box and
  the comment box all cleared themselves the moment you pressed enter, while the request was
  still in flight — so a permission refusal, a conflict or a dropped connection reported the
  failure over a box that was already empty. They clear when the write has landed and not
  before.

- **A Markdown table's column alignment works.** It was written as an inline style, which this
  app's own security policy blocks, so an aligned column arrived left-aligned with a complaint
  in the browser console.

- **`subroutine changes` no longer prints the database at you.** A deferred task read
  `(snoozed_is_all_day, snoozed_until)` and the rows `init` writes read `created
  workspace_member`. It says what changed in the words you would use — "when it comes back",
  "your account" — and every column an event can name is now held to that by a test.

- **`subroutine explain scripting` no longer promises a boundary it cannot hold.** It said a
  token set locally applied "the same limits as would apply over the network". Your work
  commands do obey it; the `db` commands open the database directly so they still work when the
  service will not, and nothing on this side of the file could change that. The page says so,
  and names what does hold the boundary.

- **A task's title cannot repaint your terminal.** Rich's markup was already neutralised in
  titles; ANSI escapes were not, so a title carrying `ESC[2K` cleared the line above it when
  anything printed it. Titles arrive from other people, from agents, and from instances merged
  across connections. They are printed as text now, everywhere the command line prints.

- **A connection reached over plain `http` says so** — when you add it, in `subroutine
  connections`, and in `subroutine doctor`. `serve` refuses to *be* the other end of that, in
  as many words; the client stored the token and sent it on every request without a murmur.
  Loopback is unaffected, because nothing leaves the machine.

- **The sign-in confirmation page sends no referrer.** It is the one page whose own address
  carries a live sign-in link, and the instance's ordinary `same-origin` policy meant the
  stylesheet it loads arrived carrying it. That request goes to the instance itself and the
  value is redacted from its log, so nothing leaked to a stranger — but a header that need not
  carry a secret should not.

- **A mistyped project key no longer lists projects you cannot see.** Filing with `+nosuchkey`
  answered "Projects here: …" with every project in the workspace, private ones included — so
  an ordinary member could learn the name and the existence of a project they are not in, by
  making a typo. Filing *into* one was already refused, so nothing could be written where it
  should not be; what leaked was the list.

- **The token you give the local plugin now decides what that session may do.** It was read by
  nothing. `SUBROUTINE_TOKEN`, `SUBROUTINE_TOKEN_<NAME>` and `credentials.toml` were all
  ignored on a local connection, so the same `--scope task:read` service account was
  `claudebot (agent) … Narrowed to scopes task:read` at the terminal and `si (person) …
  instance:admin` over `subroutine mcp` — where a write the command line refuses succeeded.
  The plugin advertises the field as *"if you want it to have less access than you do"*.

  **If you set no token, nothing changes**: reaching the database is still the authentication
  on your own machine, which is what a standalone install relies on.

  **If you set one, it is now in force.** A stale, revoked or mistyped credential that was
  previously ignored — leaving the session with your own authority — will be refused by name.
  That is the point of it, and it is the one thing worth checking before you upgrade an
  installation whose plugin has that field filled in.

- **An agent can no longer be handed a credential in a tool result.** `subroutine_call_api`
  would reach `POST /v1/tokens`, which answers with a secret that exists nowhere else ever,
  and `POST /v1/login-links`, which answers with a working sign-in URL and accepts a username
  so it can be minted for somebody else. A tool result is text in a model's context. Both are
  refused now, naming `subroutine token create` and `subroutine login link` instead.

- **A title cannot carry a heading into the document an agent is told binds it.** Titles held
  interior newlines, and `subroutine://conventions` renders each decision as a list item — so
  anybody able to write a document could plant prose that read as the resource's own. A title
  is stored on one line now, as it has always been described. Comments are unaffected: their
  paragraphs are prose somebody wrote deliberately.

- **A link in stored prose can no longer name another host by writing it with backslashes.**
  The browser refused `//evil.example/x`, which reads like a path and is not one — but a
  backslash is not a slash to that check and is one to a browser. `/\evil.example/x`,
  `\\evil.example/x` and `\/evil.example/x` were all rendered as ordinary links to this
  instance, and all three resolve to `https://evil.example/x` when clicked.

  Anyone who can write a description or a comment could plant one, on somebody else's item,
  and it reads to the eye as an internal path. A destination is now normalised before it is
  judged, so the two spellings cannot disagree. A single leading backslash is still a link:
  it resolves to a path on this instance and nobody else's.

- **`serve --host` now configures the instance as well as the socket.** The flag reached
  uvicorn and stopped there, so an instance bound to `0.0.0.0` was still *built* as though it
  were on loopback. Two things read that and both fail open: the limiter that bounds credential
  guessing was switched off, and `/readyz` was willing to hand an unauthenticated caller the
  raw database error — an internal hostname, a database name, a filesystem path.

  Measured: 40 wrong tokens against a wide bind produced 40 refusals and no rate limiting.
  They now produce 30 refusals and then `429`. Setting `SUBROUTINE_HOST=0.0.0.0` was always
  safe; it was the flag — the form the command's own help suggests — that was not.

  If you bind beyond loopback and have not set `rate_limit`, limiting is now on where it
  previously was not. `rate_limit = false` turns it off deliberately.

- **`X-Forwarded-For` is no longer believed from any process on the same machine.** The
  documented rule is that an empty `trusted_proxies` ignores the header entirely, and this
  application implements it correctly — but uvicorn was rewriting the client address from that
  header before the application ever saw the request. So a caller could put any address in it
  and be counted against a bucket of their own choosing.

  Measured: 40 failed authentications from one machine, each with a different forged header,
  were refused **none** of the time before and are refused as one caller now.

- **A token scoped to particular permissions is now narrowed when it reads, not only when it
  writes.** `task:read`, `project:read` and `workspace:read` were checked nowhere at all, so a
  credential issued `--scope task:delete` could read every task, document, agenda and change
  feed it could reach — while `GET /v1/me` truthfully reported the single permission it held.
  Every read-narrowed credential was wider than it was issued.

  **This can refuse a credential that worked yesterday**, which is the point of it: if you
  issued a token with `--scope` and left a read verb out, it will now be told so by name, with
  the verb it needs. Reissue it with the verb, or with no `--scope` at all, which has always
  meant *as wide as its owner*. A token issued without scopes is unaffected.

  Two verbs that could never have been enforced are recorded as such rather than left looking
  like controls: `tag:write`, `status:write` and `link_type:write` gate nothing because no
  surface can add a tag, status or link type; `workspace:delete` gates nothing because nothing
  deletes a workspace. Each entry says what would remove it, and a test fails the build if a
  permission is added and checked by nothing — or if one of those gaps is closed and the note
  is left behind.

- **Managing who belongs to a workspace needs the permission named for it.** Adding and
  removing members checked `workspace:admin` where both published descriptions of `user:admin`
  say that is its job. No role changes hands — every role that holds one holds the other — but
  a token scoped to `user:admin` could not administer membership and one scoped to
  `workspace:admin` could, which is the wrong way round.

- **Restoring a backup can no longer run commands, and a file has to prove it is a backup.**
  `subroutine db restore` handed a PostgreSQL dump straight to `psql`, which executes backslash
  commands written inside a script — so a file that reached your backup directory could run
  anything as the account doing the restore. `docs/hosting.md` recommends putting backups on a
  shared network volume, which is exactly where somebody else can write one.

  A dump is now read before it is used, and a command `pg_dump` does not write is refused by
  name and line number. The scan follows the file the way `psql` does: inside a `COPY` block a
  leading backslash is ordinary data, so real dumps — which contain hundreds of those — are
  unaffected. `psql` is also run with `--no-psqlrc`, so your own start-up file is not executed
  as a side effect of restoring somebody else's copy, and with `--single-transaction`, so a
  dump that fails part-way leaves nothing behind rather than half a schema and no data.

  Separately, **a restore checked one string**: whether `alembic_version` held a schema this
  version could read. A 12 KB file holding that one table and nothing else was accepted,
  written over the live database, and reported as a success — after which the instance could
  not be read and the error blamed your `database_url`. A backup must now contain the tables
  every Subroutine database has.

- **A backup that is the right size and unreadable is no longer reported as good.** Verification
  compared the length and re-read the schema version, and both of those survive a copy that lost
  pages in the middle. The pages are now checked too, and a copy that fails is deleted rather
  than left looking usable.

### Changed

- **`POST /mcp` refuses a protocol revision it cannot speak**, with `400` and a new error code,
  `unsupported_protocol_version`. The Streamable HTTP transport requires it and the header was
  read by nothing, so any value at all was answered as though it were understood. A missing
  header still means `2025-03-26`, as the transport says. Measured against Claude Code before
  building it: everything it sends after the handshake is the revision it agreed with us, and
  the one request this refuses — its new-era discovery probe — it already knows how to fall
  back from.

- **An appointment and a deferred task are different things, and are named differently.**
  `start_at` meant two opposite things — *this begins at* and *do not show me this until* —
  and everything that read it took the second. So `Dentist on Monday at 2pm` was filed as a
  defer: hidden from your list, hidden from `--ready`, and reported as *"1 thing put off until
  later"*, right up until two o'clock on Monday — which is the moment it stopped being useful.

  There are two fields now. **`starts_at` says when work begins** and hides nothing; it carries
  a time, so an appointment can say two o'clock. **`snoozed_until` hides the row** until it
  passes, which is what `subroutine defer` has always meant. **`planned_for` is gone, absorbed
  into `starts_at`** — *planned for Tuesday* is *starts Tuesday, all day*, the same fact with
  one less field to choose between.

  **This is a breaking change and there are no aliases.** Over HTTP you send `starts` and
  `snooze` where you sent `planned_for` and `start`, and you read back `starts_at` and
  `snoozed_until`. The old names are refused rather than quietly accepted: a caller that meant
  *hide this* and silently got *show this* would not find out until something they were relying
  on being hidden turned up on their list.

  Two smaller consequences worth knowing. A date filter no longer takes `eq` — `starts_at` is
  an instant, so *what starts today* is `starts_at.gte=today` with `starts_at.lt=tomorrow`.
  And the browser's date pickers are three of a kind now: the one that used to offer no time
  was the field that could not hold one.

  `subroutine plan`, `subroutine defer` and the capture line are unchanged.

- **A row says what kind of thing an item is, with an icon.** It used to say `Task` or
  `Document`, which is its shape rather than its subject — so a bug, a chore and a decision all
  looked alike until you opened one. Each now carries its own name and glyph.

  A type this instance's copy of the app does not recognise still gets a chip, with its name and
  a neutral glyph — item types belong to a workspace, so the pictures are this app's opinion and
  the words are yours. Blocked work and the item blocking it carry a glyph too.

- **The web UI's controls are one of three sizes, and focus the same way wherever they are.**
  Buttons, inputs and dropdowns had accumulated thirteen different paddings between them, so two
  controls side by side were rarely the same height — and the *Add* button drew a different focus
  outline from every other control on the page, which is the one piece of styling a keyboard user
  depends on.

  Controls also respond to hover and focus with a short transition now, and **the page honours a
  system request for reduced motion**, which had nothing to switch off until there was motion.

- **A row gives its whole width to the title, and puts its properties and actions in the same
  place every time.** *Complete* used to sit beside the row and take width from it down the
  card's whole height, so titles wrapped to three lines while the space next to the button stood
  empty — on a board card, over a third of the width. The title now spans the card, with every
  property and then every action on the line beneath it, the same way on the list, the board and
  the agenda.

  **One thing behaves differently**: a row's chips and its date are no longer part of the link,
  so clicking one does not open the item. The title spans the card and wraps to as many lines as
  it needs, so the area that does open it is larger than it was.

- **A listing shows a project's name rather than its key.** A row's chips read
  `Subroutine` and `Web UI` where they used to read `subroutine` and `ui` — every other chip on
  a row is something written for a person, and the project was the one address among them. The
  command line still shows the key, deliberately: there it doubles as what you would type next.

- **An item holding up other work is now marked `blocker` everywhere**, where the listings said
  *holds up* and the item you opened said *Blocks* — one relationship with two names, met within
  a click. The mark an item carries and the link between two items are still worded differently,
  and deliberately: a mark says what an item *is*, a link says what it does to which other item.

- **The web UI's text sizes and spacing come from a fixed scale**, where before they had
  accumulated: eight text sizes and nineteen spacing values, none of them named. There are five
  text steps and nine spacing steps now, and nothing outside them.

  **A few things shift slightly.** Notices and messages are a little larger — they were smaller
  than the text around them, which is the wrong way round for a sentence telling you something
  went wrong; a few controls and the item metadata are a little smaller; and some padding moves
  by a pixel or two. Row height and the space between blocks are unchanged, deliberately, since
  those decide how much of a list fits on screen.

- **Every endpoint now refuses a query parameter it does not recognise**, instead of ignoring
  it and answering as though nothing were wrong. Listings have behaved this way since 0.3.0
  and the rest were added one at a time by hand — which meant single reads, both link
  listings and the backup listing had been left out.

  The refusal names the parameter and lists what the endpoint does accept, so it costs one
  call to fix:

  ```
  422  This endpoint does not accept 'workspace'.
       workspace: 'workspace' is not a parameter of this endpoint.
                  It accepts: fields, format, workspace_id.
  ```

  **This turns some requests that used to succeed into a `422`.** If you are sending a
  parameter an endpoint does not declare, it was being discarded before and you will now be
  told which one. Health checks, the sign-in page and the browser's own pages are exempt, so
  a monitor's cache-buster or a link carrying campaign parameters still works.

- **Reading one task, document, project or workspace refuses one too**, which is the case
  worth calling out separately: single reads were left out on the reasoning that ignoring a
  parameter there costs nothing.

  It costs the same as it does anywhere else, because a single read takes `fields` and
  `format` too. Measured against a real instance: `GET /v1/documents/4?fieldz=ref,title`
  returned **99,746 bytes** where the correct spelling returns 59 — the whole document,
  answered `200`, for one wrong letter.

  `GET /v1/me` takes no query parameters at all and now says so, rather than ignoring
  whatever it was given.

### Added

- **Nothing this API publishes points at anything you cannot look up.** Route descriptions in
  `/v1/openapi.json` — which answers without a credential — cited this project's own private
  tracker 51 times, so `PATCH /v1/tasks/{id_or_ref}` told you to consult a file nobody outside
  had and `POST /v1/login-links` cited an issue number. The reasoning those pointed at is now in
  the sentence beside them. A test holds every published surface to it.

- **The specification is published, at `docs/design.md`.** It is the design this was built from
  — data model, API, permissions, agent design — and the code cites it about two thousand times
  as `§7.3a` and the like. Until now those citations named a file nobody outside the project
  had, which is a poor showing for source you are meant to be able to read. It is frozen and
  wrong in places; the code is the truth, and design taken since is recorded as decisions rather
  than as edits to it.

- **A task can repeat, and finishing one occurrence brings the next.** Send a repeat when you
  file it — `every 14 days`, `every month on the 30th`, `every month on the last thursday`,
  `every year on 19 august`, or an RFC 5545 `RRULE` directly — and the rule is kept on a
  template while exactly one occurrence at a time sits in your list.

  **Two things qualify it.** *What the next date is measured from*: the rule's own grid, so the
  30th is the 30th however late you were, or the moment you finished, so "every 14 days" means
  a fortnight after you actually watered the plants. And *what brings the next one into being*
  — for now that is finishing this one; the half that happens whether or not you act, which is
  what birthdays and standing meetings need, is refused by name and lands with the calendar.

  `POST /v1/tasks/{ref}/skip` and `subroutine skip 42` let one go by. **Cancelled rather than
  done, deliberately**: both end the occurrence and both bring the next, but a series recorded
  entirely as done cannot tell you how often you actually skip it.

  A phrase this cannot read is refused and says which part was unreadable, rather than being
  stored as a rule nobody re-reads — a misread deadline is one wrong day, a misread repeat is
  a wrong day for ever.

  **You can write it in the line or set it precisely.** `subroutine add "Pay the rent on the
  30th of every month"` reads it out of the sentence; `--repeat "every month on the 30th"`
  says it exactly. The second is what a captured line can never do, because a line is typed
  once: `subroutine update 42 --repeat "every other tuesday"` changes how something comes
  round, `--repeat ""` stops it, and `--repeat-from completion` measures the next one from
  when you finished rather than from the grid.

  **A repeat belongs to the series, so changing it changes every occurrence after this one.**
  Stopping keeps the work in hand — it holds its number and its history, and nothing follows
  it.

  Agents get the same two halves: a repeat written into `subroutine_add`'s line, and `repeat`
  on `subroutine_update` to change it or stop it. Every listing row now says how often
  something comes round, on both surfaces — *due Thursday* on something fortnightly is a
  different statement from *due Thursday* on a one-off.

  **In the browser it is a *Repeats* section on the form**, closed by default and open on an
  item that already repeats. Type how often, and the page shows you what it understood along
  with the next few dates — *every other tuesday* comes back as *every other week, on Tuesday*,
  in different words on purpose, because that is what tells you it read the phrase the way you
  meant it. *Every month on the 30th* and *every 30 days* look alike and are not, and the
  difference does not show up until February.

  Emptying the box stops the repeat, the same way emptying any other box on that form clears
  what it holds.

  **A repeating item says so wherever you meet it.** A list and a board mark it *Repeats*; the
  item itself spells out how — *every 3 days, from when it is done* — and so does the form when
  you open it, before you have typed anything. That sentence is always generated from the rule
  that was stored, never from the words you wrote, so it is a check on what will actually happen
  rather than an echo of what you asked for.

  `GET /v1/tasks/{ref}/occurrences` answers *when does this come round*, over a stretch you
  name — `?until=2026-12-31`, or `?until=%2B3+months`. It computes rather than stores, so a
  birthday stays one item for ever instead of becoming one per year, and asking costs nothing
  and changes nothing. It is what a calendar view will draw from.

- **The web UI has a light and dark theme you can choose**, in the footer. Three settings —
  *Match system*, *Light*, *Dark* — and it starts on *Match system*, which is what the page did
  before. The point of the other two is the case the system setting cannot cover: a machine set
  to dark, and a person who wants this page light anyway.

  **The choice is remembered in your browser, not on your account**, so it does not follow you
  to another machine — deliberately, because a laptop in a dark room and a desktop by a window
  can reasonably want different answers, and *Match system* already gets that right per device.
  It needs no server setting and no upgrade to anything.

  **The page also honours a system request for more contrast**, raising the text and border
  colours to the stricter of the two accessibility levels. Nothing moves and nothing appears;
  it is a stronger version of the same design.

- **The backlog can be asked what is short.** An estimate is now something you can sort by
  and filter on, so *"what is small and not blocked"* is one question:

  ```console
  $ subroutine list --ready --order estimate_minutes --filter estimate_minutes.lte=2h
  ```

  The filter takes the same grammar as `~2h` in a captured line, so `30m`, `1h30m` and a bare
  number of minutes all work, and every comparison is available — `lte`, `gte`, `eq` and the
  rest. `GET /v1/tasks?estimate_minutes.lte=2h&order=estimate_minutes` over HTTP.

  **A task nobody has estimated sorts last in both directions.** Ascending means shortest
  first and an unestimated task is not known to be short; descending means longest first and
  it is not known to be long.

  An estimate has been read off a captured line, rendered by three surfaces and published in
  `/v1/meta` since the beginning, and answered no question until now.

- **An item can be moved under another one, or back to the top level.** `subroutine move 42
  --under 7` makes #42 part of #7; `subroutine move 42 --top` takes it back out. Its own
  parts travel with it.

  ```
  POST /v1/tasks/{ref}/move       {"parent": 7}     or  {"parent": null}
  POST /v1/documents/{ref}/move   {"parent": 7}     or  {"parent": null}
  ```

  A task could be given a parent when it was created and never afterwards, so a subtask
  could not be promoted or moved. **A document was worse**: its parent was reported by every
  response and accepted by no endpoint at all, so nesting existed in the schema and could
  not be reached from outside.

  Moving something under itself, or under one of its own parts, is refused. So is a move
  that would push any part of what travels with it past the nesting limit — checked against
  the deepest thing carried, not against the item named.

  **A parent in another project is refused**, because a subtask belongs to its parent's
  project. The refusal names both projects and the command that moves it there first.

### Fixed

- **Deferring something until six in the morning now means six in the morning.** `subroutine
  defer 42 "2026-08-18 06:00"` accepted the time, said *"Hidden until Tue 18 Aug"*, and stored
  midnight — so the six hours were read, discarded, and not mentioned, and the confirmation was
  the same sentence a working command would have printed. The field carries a clock everywhere
  else: a captured line writes one, the API accepts one, and your list reads it to the minute.

  It is honoured **when you write one**, and not otherwise. `friday`, `2026-08-18` and
  `today+2w` all still mean the whole day — an expression is measured from now, so keeping its
  clock would hide something until whatever time you happened to be typing.

  `subroutine today` still shows a deferred item from the start of the day it comes back on,
  where your list waits for the hour. That is deliberate: an agenda answers what today is about,
  and something arriving at six is part of today from the moment it begins.

- **The number a repeating task gives you for its series now opens the series.** Every occurrence
  of a repeat reports `recurrence_template_ref`, and asking for that number answered *"There is
  no #1"* — while the same request over HTTP returned it perfectly well. So an address this
  program handed out was denied by the program that handed it out, and the advice attached sent
  you looking in the trash for something nobody had deleted.

  The series is where a repeat's history lives: when it was set up, and every time somebody
  changed the rule. `subroutine show`, its links, its comments and its sub-tasks all reach it
  now, on every surface. **A listing still leaves it out**, which is deliberate — a rule is not a
  piece of work, and putting it in your list would show you the same title twice.

  A series and one of its occurrences share a title, so both now say **the repeat itself** on the
  one that is the rule.

- **A failure read back over HTTP is the one a local call would have raised.** The exception was
  rebuilt from the status code, and four of ours share `409` and four share `422` — so a client
  catching `SchemaMismatch` caught it against its own database and missed the identical failure
  from a server. The `code` was right throughout, which is why every message read correctly.
  Nothing you send or receive changes; what changes is which exception this project's own client
  raises.

- **A field-level error carries only codes this API publishes.** One route sent `required`, which
  is in no registry — so it appeared on the wire under a contract that does not define it, and
  this project's client dropped it on the way back in. It is `missing_field`, which is the
  registered code that means that.

- **Two connections that turn out to be one instance no longer stop the commands that cannot
  double-count.** `add`, `done`, `update`, `claim`, `comment`, `plan`, `defer`, `use` and every
  `project`, `user` and `workspace` command refused outright — including on a machine whose own
  local list was working perfectly well. Only a read that *combines* connections can count one
  instance twice, so only those refuse now: `today`, and any listing or feed asked for as one
  merged sequence, including every `--json` one. `list` and `changes` go on showing a heading
  per connection, which is what makes the duplicate visible rather than hidden.

  It matters most exactly where it used to bite hardest: copying an instance and verifying the
  copy before cutting over, and running two identities against one server from one machine.

- **A credentials file anyone can read is now mentioned by commands you actually run.** The
  warning existed, promised "any command that reads a token from the file", and was produced by
  exactly one — which is hidden from `--help` until you have a second connection.

- **`subroutine add` resolves dates in your timezone rather than each instance's.** `subroutine
  today` has always done so, and says why: two instances configured for different zones would
  otherwise file two different Fridays into one merged list. A `default_timezone` that is not a
  real zone is now refused by both, where `add` used to ignore it.

- **`starlette` is a declared dependency now.** Nineteen modules here import it directly and
  nothing named it, so the version you got was whatever FastAPI last chose. Nothing changes for
  an existing install; it means a resolver can no longer hand you one these imports do not
  exist in.

- **`SECURITY.md` no longer tells you to run a command that was renamed**, and four pages that
  counted the ways to reach an instance no longer say five when there are six.

- **A document's owner must be somebody who is in the workspace.** Writing one with an
  `owner_id` naming an account that does not exist answered a bare 500; naming a real account
  outside the workspace answered 201 and left the document owned by somebody who cannot see it.
  Changing the owner later checked that the account existed and not that they were a member.
  All three now answer the same way, naming the field — which is what assigning a task has
  always done.

- **Restoring something whose place was taken says so instead of failing.** A project's key can
  be reused once the project is in the trash, and a document can be superseded by something
  else while it is in there — so restoring the original hit a constraint and produced a 500
  over HTTP and a traceback at the terminal, from three ordinary commands. Both now refuse with
  what took the place and what to do about it.

- **An agent can name the other end of a link the way this program prints it.** `subroutine_link`
  published that its `other` argument took `#42` as well as `42`, and then refused the first —
  with a message telling the caller to "pass the number in the listing", which is the value that
  had just failed. Every other ref on that surface had always taken both.

- **Reading one very large item no longer spends a whole context window.** `subroutine_show` had
  no ceiling, so a 200 KB document came back in full — around fifty thousand tokens from a tool
  an agent uses to *check* something. The body is trimmed now, and says where it was cut and
  where to read the rest.

- **A search containing a backslash no longer fails.** On an instance using the indexed
  search backend, `C:\Users` or `re:\d+` — a Windows path, a regular expression — came back as
  a 500. Where the text happened to survive, the search was quietly wrong: a stray `E` arrived
  as one of the words being searched for. A search carrying a NUL byte failed the same way on
  both backends and now simply finds nothing.

- **A blocker in a project you have thrown away no longer holds work up.** Deleting a project
  leaves its tasks where they are — every listing hides them by joining the project — so one of
  them could go on blocking live work from outside every listing there is. The item was marked
  blocked, `--ready` skipped it, and opening it showed **no links at all**, because a link with
  an end you cannot see is not shown. Restoring the project was the only cure, and nothing said
  so. If the project comes back, so does the block.

- **A ring of blocking links is refused, and the refusal names the ring.** Nothing stopped you
  recording that A blocks B, B blocks C and C blocks A — after which none of the three could
  ever be started, every item was correctly reported as blocked, and no surface said why.
  `docs/errors.md` has listed `cycle_detected` as covering "a chain of blocking links" since
  the first release; now something raises it. `relates_to` is unaffected: it says two items are
  connected, not which comes first.

- **"Next Friday" said at a weekend is no longer a week late.** `next <weekday>` took the
  soonest such day and added a week, so once that day had passed it skipped a week entirely —
  "next Monday" said on a Tuesday was a fortnight away. It is now the named day of the week
  after this one, which is the same answer as before wherever the old one was right.

- **Five endpoints ignored the version you asked them to check.** `If-Match` and
  `expected_version` were read by `PATCH`, `DELETE`, `complete`, `skip` and `restore`, and
  silently dropped by `claim`, `release` and all three `move` endpoints — so a caller doing
  read-modify-write properly was answered `200` for a change it had asked to have refused.
  They honour it now, and answer the same `409` and `version_conflict` as everything else.
  Sending no version is unchanged, and is still the default.

- **`Retry-After` no longer sends you back too early.** A caller refused with a `429` was told
  how long to wait, rounded *down* — so waiting the 8 seconds it asked for when it needed 8.6
  earned a second refusal. It is rounded up now, and still never less than a second.

- **A `405` names every method the path takes.** `PUT /v1/tasks` answered `Allow: POST` and
  "This path accepts POST", with no mention of the `GET` beside it — twenty paths here accept
  more than one method, and each of them named one. If you are mapping this API from its own
  refusals, they are worth re-reading.

- **`HEAD` works wherever `GET` does**, which for most people means `HEAD /healthz`: a load
  balancer using the commonest default check there is was told `405 Method Not Allowed` and
  reported a perfectly healthy instance as down. A path that accepts no `GET` still refuses,
  and says what it does accept.
  refused one that was already stale, which is the common case and still works — but it
  compared the number against the row as read *in that request*, and nothing stopped two
  requests reading the same number. Both passed the check, both wrote, and one person's edit
  was gone with nothing reported anywhere.

  **The count made it invisible.** Two writes left the row at version 2 rather than 3, so a
  caller who read version 1 and now saw 2 concluded that exactly one change had happened. The
  mechanism built to report a lost update was concealing it.

  Every change to a task, project or document is now written under the version it was read
  at, so the database itself refuses the second one. It arrives as the same `409` and the same
  `version_conflict` a stale version has always earned — read it again, apply your change to
  the current version, and send it again. Nothing else changes: a change sent without a
  version is accepted exactly as before.

- **An agent's first write after a pause no longer fails with "database is locked".** Every
  write through `POST /mcp` failed if the credential had not been used for a minute — which is
  to say, whenever an agent stopped to think. The request recorded that the credential had been
  used, held that write open for the length of the call, and then blocked against itself when
  the tool went to do the work. After five seconds it gave up and blamed the operator's
  `database_url`.

  Measured on a served SQLite instance: a write took 0.04s on a credential used seconds
  earlier, and 5.04s and failed on one idle two minutes. It now takes 0.03s after ninety
  minutes idle. SQLite only — PostgreSQL locks the row rather than the file — but SQLite is
  the default.

- **A hyphenated word no longer loses its second half to the date grammar.**
  `subroutine add "Ship the add-on tomorrow"` filed a task called `Ship the add-`: the `on`
  inside `add-on` was read as the word that introduces a date. `stand-by`, `sign-on`,
  `hands-on` and anything else ending in `on`, `by`, `due`, `from` or `before` did the same.
  The date still reads — only the word stays whole.

  The same rule was wrong at the other end, so `Ship it by tomorrow's deadline` filed
  `Ship it 's deadline`. Both are fixed, and an ordinary `due friday,` or `by 2026-08-19.`
  reads exactly as it did.

- **A time you typed is no longer reported as a repeat you got wrong.** `Email Bob re: 3pm`
  answered *"not a repeat this understands"* and listed the recurrence forms — about a string
  nobody offered as a repeat. It now says what would have made it a time, and a phrase that
  genuinely was an attempt at a repeat is still told so.

- **A repeat written in lower case reads back properly.** `freq=weekly;byday=mo` was accepted
  and stored as typed, then described back as `every ` — nothing after the word. Rules are
  stored in one form now, so the sentence you are shown to check against what you meant says
  `every Monday`.

- **`subroutine explain capture` said repeats were not read yet.** They have been since the
  previous release. The page now lists `every <phrase>` with the rest of the grammar and says
  what happens to a phrase it cannot read.

- **A change to the web UI reaches your browser on the next load.** Its files were served with
  a five-minute cache and nothing to check them against, so after updating an instance you could
  be looking at the previous version's styling with no way to tell — and once the five minutes
  were up, the browser re-downloaded every file in full rather than asking whether it needed to.

  Each file now carries a tag derived from its own contents. A browser asks once per load and is
  told *unchanged* in a couple of hundred bytes, or handed the new file. No hard refresh, and
  nothing to clear.

- **The faintest text in the web UI is now readable.** The item number on every row, the
  timestamps beside a comment, the placeholder in every box and a dozen other things were drawn
  in a grey that measured **3.31:1** against the page in the light theme, where the accepted
  minimum for text that size is 4.5:1. It is darker now, and the dark theme's equivalent — which
  missed the same line by 0.02 on one of its three backgrounds — has moved with it.

  Nothing else in either palette changes, and both themes are checked by arithmetic rather than
  by eye from now on, so a future colour cannot quietly drop below the line.

- **Naming a workspace with the wrong key no longer produces an error about something else.**
  `GET /v1/tasks/1?workspace=personal` discarded `workspace` unheard, and the request was
  then refused for naming no workspace — describing a request nobody had sent, and listing
  the workspaces by name and id, which reads as a menu of values rather than as a missing
  key. It now names the parameter: `workspace_id`, and what the endpoint accepts.

- **A refusal listing the workspaces you can reach now says that either the name or the id
  will do.** It printed `projects (019fad98-…)` and left the reader to guess what the bracket
  was for.

- **An API token sent in the URL is now always refused with the warning that it is
  compromised.** Tokens have never been *accepted* from a query string, and the refusal has
  always been meant to say so — but it only ever reached one caller in four.

  A request that also carried a valid `Authorization` header was answered `200`, with the
  secret sitting in the URL and nothing said about it. A request to any endpoint that
  refuses unknown query parameters — every listing — was told `'token' is not a parameter of
  this endpoint`, which reads as a typo, so the sensible next move is to fix the spelling
  rather than to revoke anything.

  **If you have ever sent a token as `?token=`, `?api_key=`, `?apikey=`, `?access_token=` or
  `?auth=` against an instance, treat that token as compromised and revoke it** — it will be
  in the access log of that instance and of any proxy in front of it, whatever it was
  answered at the time. `subroutine token revoke` and issue a new one.

## 0.7.1 — 2026-08-14

**0.7.0 was tagged and never published.** Its release commit renamed the `Unreleased` heading, as
every release commit does — and the guard added a day earlier read that as *nothing was written
down* and failed, on all four Python versions and in the release workflow, so nothing was built
and nothing reached PyPI. Everything 0.7.0 was going to contain is below and ships as 0.7.1.
`v0.7.0` remains a tag with a red build because that is what happened; there is no 0.7.0 to
install and no release page for one, and the same is true of `v0.6.2` further down.


> **This release changes the database schema**, to `a3f9c21d7e40`.
>
> Install it, then run `subroutine db upgrade`. That reports both versions, takes a
> verified backup, migrates and checks the result — in that order. Stop the service
> first if you are running one; expect it to be down for the length of the migration.
>
> It adds indexes and changes no data, so on any instance short of a very large one it
> is a matter of seconds. On SQLite the second of the two migrations does nothing at
> all: the indexes it creates exist on PostgreSQL only.

### Added

- **Search can be served by an index, on PostgreSQL.** Set `search_backend = "native"` in
  `config.toml`. Measured at 20,000 tasks, a search that matches nothing — which is the
  slowest kind, and the one you run to check whether something already exists — goes from
  **119 ms to 1 ms**.

  **It is off by default and nothing changes until you turn it on.** On SQLite it is not
  available at all: asking for it there is not an error, you simply get the existing
  implementation. `GET /v1/meta` reports which one is answering, as `search_backend`.

  **The two find different things, which is why this is a setting and not a quiet
  improvement.** With the index on:

  - Searching `seed` finds *seeded* and *seeding*, and `paginate` finds *pagination*. Words
    are matched by their root rather than letter for letter.
  - A partial word still works from the start: `curs` finds *cursor*.
  - **A partial word no longer works from the middle**: `ursor` will not find *cursor*. This
    is the one thing the index cannot do, and it is inherent rather than an omission.

  **A very common word may stop narrowing a search** under the index — `the`, `of`, `and` and
  the rest are dropped rather than required, so `cursor the` finds what `cursor` finds. The
  default backend requires every word you type.

  If you rely on matching the middle of a word, or on every word narrowing, keep the default.

- **Search reads comments.** A search now finds an item when the words are in a comment on it,
  as well as in its title, description or body. This changes what a search *finds*, not how
  fast it finds it, so it is worth knowing about rather than being a quiet improvement: a query
  that returned nothing yesterday may return something today.

  **This one is not opt-in and does not need PostgreSQL** — it works on both backends and on
  every installation.

  Comments are where the running record of a piece of work lives, and on a working instance
  there are usually more of them than there are items — so the previous behaviour was
  answering "nothing matches" about the largest body of prose it could have looked in. That
  landed hardest on the one question search exists to answer, *does this already exist*.

  A deleted comment does not surface its item, and a comment is readable exactly when the item
  it hangs off is, so this reaches nothing a caller could not already read.

- **A row says why it matched.** The `matched` column beside a search hit now says `comment`
  where the words were in a comment, and `number` where the row is the item whose ref you
  typed. Previously both produced a row with an empty reason, which reads as a broken search
  rather than an answer.

- **A number typed into search finds the item with that number.** Searching `862` now returns
  `#862` itself, as well as everything whose title or description mentions those digits.
  `#862` works too, and so does either form over the API, in `subroutine search` and from an
  agent's `subroutine_search`.

  A ref is what everything here is addressed by — it is in every commit message, every comment
  and every sentence anybody writes about an item — and search was the one place it did not
  resolve. Measured across ten refs beforehand, the item itself came back in none of them.

  Both readings are kept rather than one replacing the other, because `862` may be the item and
  may equally be a number somebody wrote in a description. Which of them comes *first* is not
  settled yet; it arrives with search ranking.

- **`subroutine today` has an *In progress* section.** Work you have already started is
  neither scheduled nor a candidate to pick up, and it used to be filed among everything you
  had ever captured. It sits between *Today* and the rest, and the heading is dropped when
  nothing is started, like every other section. `GET /v1/agenda` carries it as `in_progress`.

- **An agent's listing says what is already started and who is holding it.** A row from
  `subroutine_list` or `subroutine_search` now carries the status where somebody has changed
  it, and `held by @somebody` where a claim is live.

  This is the half that was missing from claiming. An agent is asked to take an item and mark
  it in progress so that nobody else picks it up — and until now no other agent could see
  either fact, so the announcement had no audience and two of them could take the same work.

  A row that has nothing to say still says nothing: an ordinary open task is unchanged, and a
  lease that has run out is not reported as held, because an expired claim does not count.

- **A listing says which work is holding something else up.** A task that blocks an unfinished
  one is marked `holds up` — the mirror of the `blocked` marker, which has been there since
  0.6.0 and only ever showed the other end.

  The case it is for: the urgent thing on your list is marked `blocked`, and the five-minute
  errand actually holding it up sits further down looking like the least important row on the
  page. Both ends of the relationship now say so.

  At the command line a row that is *both* — the middle of a chain — shows `blocked`, because
  that is the fact deciding whether you can start it and there is one cell to say it in. A card
  in the browser has room and shows both. `subroutine list --json`, the API and the agent's
  listing carry the two as separate fields, so nothing is lost to that precedence, and
  `subroutine show` names what is at the far end.

- **A task carries `rank` when you ask for it in a particular order.** `GET /v1/tasks` now
  reports where each row sat in the ordering the request asked for, so a client merging pages
  from several places can reproduce that order rather than guessing at it.

  **Compare it; do not read meaning into the number.** It is not a priority somebody assessed —
  `priority_score` is that, and is unchanged — and what goes into it may change without either
  of the two axes changing. It is null unless the listing was sorted by it, because computing it
  for callers who did not ask would spend a query per row on a number nobody reads.

- **A listing answers what was *worked on*, not only what changed.**
  `?touched_at.gte=yesterday` — and `subroutine list --filter touched_at.gte=yesterday` — finds
  what was created, edited, completed, commented on or moved through a status. Add
  `touched_by.eq=<username>` for one person's.

  **This is a different question from `updated_at` and the difference is the point.** Writing a
  comment does not touch the commented-on item at all, so an item somebody spent an afternoon
  discussing looks untouched by its own timestamps. `touched_at` reads the record of what
  happened instead.

  Claiming and releasing do not count — taking a lease on something to read it is not working
  on it. Everything else does, including deletions, which show up when you ask to see the trash.

  Work you *finished* in the period is included, since finishing something is the clearest case
  of having worked on it. Ask for `include_completed=false` beside it if what you want is what
  is still in flight.

- **A document can be tagged.** `#design`, `#security`, `#adr` — the same words and the same
  tags a task uses, because a tag belongs to a workspace rather than to a kind. Set them when
  you write one and change them afterwards:

  ```
  subroutine doc create "Why we chose Preact" --tag design --tag web
  subroutine doc edit 42 --tag settled
  ```

  Also on `POST` and `PATCH /v1/documents`, and reported by `subroutine show`, the JSON
  listing and every document the API returns. Tags **replace** rather than merge, as every
  other field on a `PATCH` does, so `--tag` with nothing after it clears them.

  The table for this has been in the database since the first release and nothing could write
  to it, so no upgrade is needed — only a version that reaches it.

  An agent can tag one too — `subroutine_document(title=…, tags=["design"])` — and
  `subroutine_show` now lists an item's tags.

- **A listing can be asked about a date.** `GET /v1/tasks?created_at.gte=yesterday` — a field,
  one of `gt`, `gte`, `lt` or `lte`, and a day, an instant or any expression the rest of the
  program already takes: `today`, `now-7d`, `start_of_week`, `start_of_month+1M`. Two of them
  make a window. It works on tasks, documents and projects, and on `created_at`, `updated_at`,
  `completed_at`, `due_at`, `start_at`, `content_updated_at` and `planned_for` as each of them
  applies.

  **It narrows alongside every other filter rather than replacing them**, so *what did I finish
  in this project last week* is one request: `?completed_at.gte=start_of_week&project=web`.

  Days are read in your timezone — yours, then the workspace's, then the instance's — and a
  bound takes in the whole day it names, so `created_at.lte=yesterday` includes all of
  yesterday rather than its first moment.

  `GET /v1/meta` lists which fields each listing accepts, so this can be discovered rather than
  remembered, and `GET /v1/docs/agent` describes it for an agent. `due_before` and `due_after`
  keep working and are unchanged.

  Equality on a timestamp is refused by name, with the range to write instead: a stored instant
  is precise to the microsecond, so `created_at.eq=yesterday` would match nothing and read as an
  empty backlog rather than as a question that was not understood.

- **`subroutine list --filter` and `subroutine search --filter` ask the same question from a
  terminal.** Repeat it for a range:

  ```
  subroutine list --filter created_at.gte=yesterday
  subroutine list --filter completed_at.gte=2026-08-02 --filter completed_at.lt=today
  subroutine search "boiler" --filter created_at.gte=start_of_week
  ```

  `subroutine explain dates` covers it beside the rest of the date vocabulary. A field a
  document has not got — a deadline, a planned day, a completion — asks about tasks, so
  documents drop out of the answer rather than arriving unfiltered.

- **An agent can ask the same question**, without dropping to a raw API call:

  ```
  subroutine_list(filter={"created_at.gte": "yesterday"})
  subroutine_list(filter={"completed_at.gte": "start_of_week"})
  ```

  The MCP tool surface grew by 401 bytes to carry it — roughly 100 tokens of every session —
  which is a deliberate act rather than a rounding error. The capability was already reachable
  through `subroutine_call_api`; what the bytes buy is that a model can *find* it, since a
  model deciding what it can do reads tool names rather than every schema in full.

- **A scripted listing reports who has the work, and whether it can be started.**
  `subroutine list --json` carries `assignee`, `blocked`, `parent_ref` and `status_category`
  beside the fields it already had. The terminal has shown all four for some time; the
  scripted path had none of them, so a script or an agent reading the same listing could not
  see that anything had been handed over, and would recommend starting an item that was
  blocked.

  `status_category` is there beside `status` because a status key is a workspace's own word
  and can be renamed; the category is the axis that cannot move.

- **An agent can revise a document it has written.** `subroutine_document` takes a `ref` and
  changes that document instead of writing a new one; fields you leave out are unchanged. It
  could only ever *add* before, so an agent that re-read its own conclusion and wanted to
  correct it wrote a second document saying something different — which is the duplication a
  single record exists to prevent.

  The tool surface grew by 53 bytes, taken from the headroom already there rather than by
  raising the cap.

- **`subroutine_show` reports the status, the deferral and the project.** An agent could set
  a status through these tools, be told *Changed*, and then find no tool in the catalogue that
  would ever mention it again — so it could not tell its own write from one it only thought it
  had made. The same reading now also shows a `from` date somebody deferred to, when the work
  was completed, and the project it was filed in.

- **The web page says which version of Subroutine served it**, in the footer beside the item
  count. If you are describing what you see on a page to somebody else — or wondering whether
  the fix you just deployed is the one you are looking at — that is the number that answers it.

- **An agent is told what a workspace has abandoned, not only what it decided.**
  `subroutine://conventions` — the document an agent is pointed at before its first write —
  listed the decisions in force and nothing else, so a route that had been tried and closed
  reached nobody. It carries both now, and a client that does not read resources is told both
  addresses.

  That half is the one a newcomer cannot work out for themselves: a decision leaves a rule
  behind, and a path not taken leaves nothing at all.

- **Finishing a task through the agent tools says what the claim on it is still doing.**
  Completing something does not release it, so an agent that claims work and finishes it left
  the claim behind with nothing to say so; and one that never claimed it at all was told
  nothing either. The reply now names whichever of those happened.

  The command line is deliberately unchanged: somebody finishing *buy milk* has not asked
  about claims.

- **A listing says which items are expensive to open.** Anything carrying more than about ten
  thousand bytes of prose is marked with its size — `12k` beside the row — at the command line
  and in the agent tools alike, and every listing reports `size_bytes` for a script that wants
  to decide for itself.

  One document on this project's own instance is 128 KB, which is roughly 32,000 tokens read
  into an agent's context, and its row looked exactly like a row for a three-word note. The
  mark appears only where it applies: a column that says the same thing on every row says
  nothing, so an ordinary list is unchanged.

- **You can ask for your own work without typing your own name.** `subroutine list --assignee
  me`, `?assignee=me` over HTTP, and `--filter touched_by.eq=me` for what you have worked on
  rather than what is yours. Useful the moment somebody else starts handing you things.

  `me` here is the account you are signed in as. It is deliberately *not* the same as
  `?actor=me` on the change feed, which means the credential you are holding — an agent with a
  shell has both, and they are genuinely different.

- **A captured line can carry a time of day.** `Solar eclipse today at 18:30` sets the day and
  the time; so do `Call the dentist tomorrow at 9am`, `Report due today at 17:00` and
  `Standup from monday 09:00`. A time behind `due`, `before` or `by` sets the deadline;
  otherwise it sets when the thing starts.

  **A time has to be signalled** — written after `at`, or straight after a date already
  recognised. That is what keeps `Email Bob re: 3pm` as a title rather than an appointment,
  and it is the same reason the date words are a closed list.

  **Anything it will not read stays in the title and is reported back**, which is new for times
  and is the more useful half: a range like `14:00-15:00` names an end, and there is nowhere
  to put an end yet, so it says so rather than quietly keeping the start.

- **Python 3.14 is tested and claimed.** It was already permitted by `requires-python`, tested
  by no job and claimed by no classifier — so an install on it worked and the package said
  nothing about whether that was meant to.

### Changed

- **Work you have put off until later now sits at the bottom of the lists that show it**,
  rather than mixed in among the work you can actually start. `subroutine list --deferred`
  and every list and board in the browser arrange it that way; the mark saying *from Fri 15
  Aug* is unchanged, so a deferred item is still visible, still readable and no longer
  mistakable for something nobody has parked.

  It is a *leading* sort key, so it holds whatever else you sort by: **Most important first**
  now means that among the work you can start, and then again among the work you have put
  off. Two things are deliberately left alone — a **search** stays in the order it was
  ranked, because an item you have deferred is still the best answer to what you typed, and
  the **finished** list ignores deferral entirely, since work that is done is not waiting for
  anything.

- **`GET /v1/tasks` and `GET /v1/documents` accept `?order=deferred`**, and no listing is
  re-ordered unless it asks for it. `/v1/meta` publishes the name for both. A document is
  never deferred, so it answers with the first band and stays in a merged list rather than
  being dropped from one.

- **`subroutine today` offers you the best work to start next, not the oldest.** The section
  of undated tasks — which on most backlogs is the bulk of the agenda — was ordered by capture
  order, so `!1/1 tidy the desk` sat above `!5/5 renew the passport`, and the twenty it showed
  you were the twenty you had written down first.

  It ranks now, by the same rule `--order -priority_score` uses, and it picks the twenty
  *before* it stops at twenty — so the most important thing on a two-hundred-item backlog is
  in the answer rather than off the end of it. The heading is **Next** rather than
  *Unscheduled*, because it now names what the section is for instead of what its rows lack.

- **Items that tie in a ranked listing now come out oldest first.** Ranked lists are
  tie-heavy — on our own backlog 52 of 172 open tasks share one score — so for about a third
  of a list the tiebreak is the only thing deciding the order. It used to follow whichever
  key came before it, which under `--order -priority_score` meant *newest* first: the thing
  you wrote down most recently won, permanently.

  **Age is a separator here and not a signal.** How long something has sat in a backlog says
  nothing about whether it matters; what it can do is stop the same rows being buried for
  ever. Expect a long list to look different even where nothing about the items changed.

- **`subroutine-remote` says that setting it up needs a terminal, because it does.** Its
  description claimed the plugin "runs and is configured wherever Claude Code runs". The first
  half is true and the second is not: the two fields it needs are filled in with `/plugin`,
  which the VS Code extension does not offer, and `claude plugin` has no subcommand that sets
  one. So it could be installed from an editor and never made to work, with every step
  reporting success.

  `docs/connecting.md` now says the same thing, and gives the settings file and the exact shape
  to write into it for somebody who has no terminal at all — with the warning that a token
  written there sits in plain text.

- **The board uses the width of the window, and says when there are columns off the edge.**
  The page is capped at a comfortable reading width, which is right for a list and wrong for a
  board — on a wide display that was hiding three columns of seven, and the only sign they
  existed was a scrollbar at the bottom of a page thousands of pixels long.

  The board now takes the room it has, columns stop widening once they are comfortable rather
  than stretching to fill a large screen, and where columns still do not fit — a phone, a
  narrow window — the edge of the strip is shaded to show there is more beside it.

  A board of tasks *and* documents has seven columns rather than four, because the two keep
  their own vocabularies: a superseded specification is not "done".

### Fixed

- **A search puts the best match first — the same order everywhere.** Searching `862` returns
  `#862` itself at the top rather than somewhere among everything that mentions it, and the
  command line, the API, an agent and the browser all agree about the order. Sort by
  `-relevance` explicitly if you want it on a search that would otherwise be arranged some
  other way.

  This only exists where `search_backend = "native"` is in force, because nothing else can
  score a match. `GET /v1/meta` lists `relevance` among a listing's sort fields exactly when
  it is available, and a search result now carries a `relevance` field so a client can put
  several collections into one order.

- **The product name in the browser is a link home.** It goes to the agenda across every
  workspace, which is what typing `subroutine` with no arguments shows you.

- **Deferred work on the board says it has been deferred**, and when it comes back. It looked
  exactly like work nobody had put aside, while the command line hid it entirely — so the two
  disagreed about items you had deliberately parked.

- **The browser keeps the order you asked for.** A list holding both tasks and documents was
  re-sorted by date after it arrived, whatever you had chosen — so *A to Z* produced a page
  that was not alphabetical and the control looked broken.

- **A finished item in a listing says so** — both at the terminal, which marks it `done`, and
  on an agent's row, which names the status. It appeared looking exactly like an open one,
  which mattered little while such a row was hard to reach and matters a lot now that
  searching for a number finds finished work on purpose.

  At the terminal the column is dropped when nothing on the page is finished, like every other
  marker there, so an ordinary list is unchanged.

- **Searching for a number finds the item even when it is finished.** Typing `815` looked the
  item up correctly and then hid it, because a listing shows unfinished work unless you ask
  otherwise — and most of a backlog is finished, so this failed far more often than it worked.

  A number names one item rather than narrowing a list, so it now reaches finished work the
  way asking about a completion date already does. Searching for *words* is unchanged and
  still hides finished work; `include_completed=false` is still honoured if you ask for it.

- **Searching in the browser no longer returns every document.** A search filtered the tasks
  and left the documents alone, so looking for something that did not exist still filled the
  page — which reads as a broken search rather than as an answer.

  Both halves of the list are searched now. Nothing was wrong with the search itself: the
  browser was asking one collection the question and the other for everything it had.

- **The add and edit forms in the browser put their fields in the same place wherever you open
  them.** The board is allowed to use the whole screen, and the capture box standing above it
  was being widened along with it — so the same form was five columns across from a list and
  ten from a board on a wide display, and a date's time sat beside it in one and below it in
  the other.

  Every field therefore moved depending on which view you had opened the box from, which is
  what stops anyone filling a form in without looking at it. The form now keeps a reading
  measure of its own; the board still gets the screen.

- **The comment box asks instead of instructing.** It was labelled *What happened*, and so was
  the thread above it — which is the right way to describe the difference between a comment and
  a document, and the wrong thing to put on a box at the moment somebody is writing in it. A
  comment saying *"I have asked the supplier"* or *"do we still need this?"* is neither wrong
  nor what happened.

  The thread is headed **Comments** and the box asks for one. Nothing changed about what a
  comment is for: the distinction still reads exactly as it did in the guide, the skill and the
  agent tools, where somebody is choosing between the two rather than typing.

- **An item that starts at a particular time says so in the browser.** Capturing *Dentist on
  Monday at 14:00* has read the time since 0.6.5, and the page showed only *Starts 17 Aug
  2026* — so the one thing you had gone to the trouble of typing was the one thing you could
  not read back.

  A deadline with a time behaves the same way. An all-day date is unchanged and does not
  acquire a `00:00` it never had, because the item says which it is rather than the page
  guessing from the clock.

- **`subroutine show` said a deleted item did not exist, while `list --trash` listed it and
  `restore` put it back.** Three commands, one item, and one of them denying it was there.

  It reads it now, says `deleted <date>` on the line beneath the title, and offers
  `subroutine restore` rather than inviting a comment nobody will read. Being shown without
  that marker was the other half of the same problem: an item in the trash rendered exactly
  like a live one, so it could be read, acted on, and never known to have been deleted.

  This affected a Subroutine installed on your own machine. Reaching the same instance over
  HTTP always worked, which is why it went unnoticed.

- **`subroutine_whoami` reported the instance's version twice and called one of them yours.**
  Asked over a served instance, it answered `Program X, instance X` — the same number supplied
  twice, because these tools run on the instance and cannot see the machine that called them —
  and said nothing at all about the plugin. The intended three-way version check was inert in
  the direction that reassures: an agent read it as "no version problem".

  It now names the instance, and says plainly that what you are running is not visible from
  there. Where it *is* visible — a local connection, answered in the process your plugin
  started — all three are reported and compared as before.

- **An agent on a machine with no instance was told to run a command that machine does not
  have.** The plugin starts through `uvx`, which runs from a cache and installs nothing, so
  `Run 'subroutine init'` answered `command not found` for exactly the people who had followed
  the plugin's promise and installed only `uv`.

  It now checks whether the command exists and says whichever remedy works — and the `uvx` form
  it gives is pinned to the same release series as the program giving it, so following the
  advice cannot create an instance newer than the program that will read it.

- **The hosting guide handed a colleague the wrong credential for the browser.** Its *Adding
  the people* section offered only `subroutine token create`, so an operator following the
  detailed document gave somebody a bearer token when what they wanted was a web page. The
  README had both halves; the page it sends you to for more had less.

  Both are there now, chosen by what the person is going to use — a link for the browser, a
  token for a terminal or an agent — and `docs/connecting.md` has a section for somebody who
  wants only the browser, which it previously had no reader for at all. `subroutine explain
  connecting` says it too.

- **An image written in a description came out as a link.** Markdown's image syntax —
  `![alt](url)`, the usual link form with a `!` in front — rendered as a clickable anchor
  labelled with the alt text,
  so a reader saw a link where somebody had written a picture, and following it went wherever
  the image had been. If the destination was one the renderer refuses, the `!` was dropped from
  the text it fell back to as well. Images are still not rendered; they are now shown exactly
  as they were typed, which is what the browser already does with everything else it will not
  render.

- **An agent was shown three of this workspace's five link types**, and the two missing were
  `derives_from` and `documents` — the pair that join a piece of work to the document
  explaining it. The tool points at the workspace's own list now rather than carrying a copy,
  which is also what makes it survive somebody renaming one.

- **The tool that writes a document told an agent to revise it with a terminal command.**
  An agent reaching an instance over the network has no terminal. It names something it can
  actually call.

- **`init` refused to set up an instance when the machine's username was a reserved word.**
  A workspace's short name is derived from its title, and falls back to the username when the
  title cannot produce a legal one — but the fallback was not itself checked, so
  `subroutine init --username app --workspace MCP` created nothing and complained about a
  field nobody had typed. A container running as `app` met this on installation.

- **`subroutine list --trash` suggested a command that refused every row it had just printed.**
  It offered `subroutine show <ref>`, which does not find a deleted item; it offers
  `subroutine restore <ref>` now. And a missing ref names the trash as the other place to look,
  phrased as a condition — the program knows the item is not here, not that you deleted it.

- **`whoami` told you what your role may do only when your credential was restricted.** So an
  agent learned *more* about its own permissions by being narrowed: a plain member was handed
  the word *Member* and nothing else. The list now appears for any role short of holding
  everything, on the command line and through `subroutine_whoami`.

- **A link in stored text could reach another host behind a control character.** `//evil.example`
  was refused; one invisible character before it was not, because that check read the raw
  destination while the scheme check read the cleaned one. Both read the cleaned one now.
  Nothing that was already allowed has changed.

- **The API's own schema said a link event names nothing, and it names its source.** Published
  in `/v1/openapi.json`, so a client reading it concluded it had to resolve link events itself.
  It carries the item the link hangs off, exactly as a comment carries the item it was written
  on — which also means a client watching one item sees links made *from* it and not *to* it.

- **Asking when something was completed said that nothing was.** `completed_at` is only ever
  set on finished work and a listing hides finished work unless asked — so
  `subroutine list --filter completed_at.gte=today`, and the same request over HTTP, answered
  with an empty list the same minute a task was completed. Asking about completion now reaches
  completed work, exactly as naming a finished `status_category` already did, and asking for
  both `completed_at` and `include_completed=false` is refused rather than quietly resolved.

### Security

- **A restricted API token could sign in as its owner and come back unrestricted.** A sign-in
  link is redeemed for a browser session, and a session carries no scopes, no project scope and
  no workspace pin — so a token narrowed to, say, `task:read` could mint a link, redeem it, and
  write freely as the person it belongs to. Every bound was lost at once, including an expiry.

  **A bounded credential is refused now**, on all four axes and on expiry, and the refusal says
  which. Two things are deliberately unchanged: an unrestricted token mints links as before, and
  so does `subroutine login link` at the instance itself — which is the way back in for a
  self-hoster whose mail relay is broken, and it must not depend on anything.

  Service accounts were never affected: an agent's credential could not sign in to a browser
  already. **If you have issued somebody a narrowed token and expect them to use the web
  interface, they now need a sign-in link handed to them** rather than minting their own.

  Found by an outside review of the whole codebase.

- **Rate limiting stopped counting new callers on a busy instance.** A bucket was created and
  then immediately discarded by the housekeeping sweep that ran on the next line, because a
  fresh allowance looks exactly like one that has finished refilling. Below a few thousand
  tracked keys nothing swept and nothing was wrong; above it, every request from every new key
  went uncounted — measured at 200 allowed against a limit of 30.

  It matters most for the limiter that counts **failed** authentication, which is keyed on
  where a request came from so that guessing cannot buy a fresh allowance per guess. What it
  protects is a 256-bit random token, so this was a safeguard not working rather than a way in.

  Found by the same review.

- **Corrected: `config.toml` was described as holding no secrets and as world-readable.** It is
  neither. The file is written `0600`, and `subroutine init` puts `secret_key` in it.

  **If you took the old advice and committed or shared that file, it has your signing key in
  it.** What that key does is bounded — it signs pagination cursors and nothing else, so it is
  not a way in and rotating it locks nobody out — but it should not be somewhere public, and
  the documentation should not have said it could be.

  What remains true is the reason the split exists: **no API token is ever written to
  `config.toml`**, and `credentials.toml` is still the file that never leaves the machine.

  Found by the same review, which named three places saying it; there were five.

- **`/readyz` no longer tells the world why your database is unreachable.** The endpoint is
  public by design, and it was putting the driver's own error into the response — which is an
  internal hostname, a database name, or a filesystem path, depending on what went wrong.

  **Nothing changes on an instance only you can reach**, which is where the message earns its
  keep: setting one up, you still get the cause. Once `public_url` is set the caller is told
  the instance is not ready and the cause goes to the log instead. The remedy — check
  `database_url` — is still in both.

  Found by the same review.

## 0.6.4 — 2026-08-11

### Added

- **The browser can file an item with everything on it.** *More* beside the add box opens a
  form: description, project, type, status, assignee, importance, urgency, estimate, a start
  day, a planned day, a deadline and tags. If you are looking at a project, that is where it
  goes; the types and statuses are your workspace's own, so renaming one renames it here too.

  **The one-line box is unchanged and still first.** It is the same box — type `call the
  dentist friday !4/3` and press Add exactly as before, whether or not the form is open. When
  both are used the line still sets the title, and anything you picked in the form wins over
  what you typed.

  Every control says what it holds: projects are indented under their parents as
  `subroutine project list` shows them, the priority scale reads *1 — Very low* to *5 — Very
  high* so it cannot be filled in backwards, an agent is listed as `claude (agent)` rather
  than as a colleague, and each of the three dates carries the sentence `subroutine explain
  dates` uses for it.

  A start day now shows on an item too. It could be set from a terminal and read back nowhere.

- **An item can be edited in the browser.** *Edit* on an open item opens the same form the add
  box discloses, filled in with what the item already says, and every field can be changed or
  emptied. Blanking a deadline clears it, rather than quietly leaving it alone.

  **If somebody else saved while you were editing, nothing is overwritten.** The save is
  refused, your typing stays exactly where it is, and you are told what the item says now —
  so you can fold your change into theirs rather than losing one of them. That applies to an
  agent working on the same item as much as to another person.

- **The browser can search.** A box in the header narrows the list to what matches, the same
  way `subroutine list --q` and the agent tools do — every word has to appear, and each may
  appear in a title or a description. The search is part of the address, so you can send
  somebody what you were looking at, and clearing the box takes it off again.

- **Documents can be written and revised in the browser.** *More* beside the add box now asks
  whether you are writing a task or a document, and a document gets the fields a document has —
  prose, a type, a status and a project, and none of a task's priorities or dates. An open
  document can be revised the same way an item is edited, and the same protection applies: if
  somebody saved while you were writing, nothing is overwritten.

- **Links can be made and removed in the browser**, on an item or a document, in whichever
  ways your workspace names — *blocks*, *relates to*, and anything you have added. Type a ref
  and pick a relationship; you do not have to say whether `#42` is a task or a document,
  because it works that out.

  **A linked item now says whether it is finished**, so *Blocks #442* tells you whether you
  are still blocked without clicking through.

- **Notes can be written on an item in the browser.** *What happened* now has a box under it,
  and Markdown and `#42` links work in it exactly as they do everywhere else. Documents take
  them too.

  The thread also says **who** wrote each note, which it did not before — and an agent is
  marked as one, so a machine's note is not read as a colleague's.

- **An item's status can be changed from the open item**, without opening the edit form —
  *to do* to *in progress* to *done* is the commonest thing anybody records. The options are
  your workspace's own, so a status you renamed or added is offered here too. It is available
  on a cancelled item as well, which previously had no way back at all.

  Changing a status changes nothing else: it does not claim the item, and claiming an item
  does not move its status.

- **`subr` is the same program under a shorter name.** Ten characters against sixteen, on
  something you type dozens of times a day: `subr today`, `subr add "…"`, `subr done 42`.
  Every command answers to both, and `--help` says so.

### Changed

- **`POST /mcp` takes an API token and says so.** It used to accept a browser session cookie as
  well — not deliberately, and nothing documented it. MCP is how an agent reaches this instance
  with a URL and a token; a page in a browser should call `/v1`, which is what the web UI does.
  A request carrying only a session is now refused with a message saying what to send instead.

  Nothing that follows the documented way in is affected: an agent sends
  `Authorization: Bearer sr_…` exactly as before.

- **Subroutine describes itself differently.** It is *agent-native task management for your
  life, your projects and your team* — one line, on the PyPI summary, the README, the
  marketplace and both plugin manifests, where there used to be two variants of a different
  one. Nothing about the product changed; the description now says what it is for rather than
  which category it is in.

- **The command line and the API describe the product the same way everything else does.**
  `subroutine --help` and the API's own `/docs` page were still opening with the old
  description for an hour after everything else had changed.

- **The README tells you and your agent apart.** Installing it for yourself and wiring it into
  Claude Code are two different jobs with two different answers, and the page used to give the
  agent's answer to both — so a person was shown `uvx subroutine …`, which costs a quarter of a
  second and four characters on every command, for ever. Install it once and type `subr`. The
  plugin still needs nothing installed first; that is what `uvx` is for.

- **Starting a server says what it started.** `subroutine serve` used to print one line
  naming the agent guide. It now names each thing the instance answers:

      Serving on http://127.0.0.1:8471
        /v1   the HTTP API — the guide written for an agent is at /v1/docs/agent
        /mcp  MCP over HTTP — an agent needs this address and a token, and nothing installed

  **The second line is not new behaviour, only a new sentence.** Every served instance has
  spoken MCP since 0.5.0, and nothing said so — so the cheapest way to give an agent access,
  handing somebody an address and a token with nothing to install at their end, could be found
  only by reading the source. The guide an agent reads at `/v1/docs/agent` now says it too.

  What is listed is read from the routes the instance actually serves, so it cannot claim a
  way in that is not there, or stay quiet about one that is.

- **Cards are dragged between columns on the board.** Pick one up, drop it on another
  column, and its status moves — the same write the status control on an open item makes, so
  there is one answer to what moving something means. Dropping a card back where it started
  changes nothing, which is how most drags end.

  **Which status a column means comes from your workspace.** If your *to do* holds *Triage*
  and *Ready*, a card dropped there gets whichever one you marked as the ordinary one. A
  column with no status behind it declines the drop and says so, rather than failing.

  Reordering *within* a column is not this and is not built yet.

- **You choose how the list is ordered, and it says so.** *Order* above the rows: newest,
  oldest, A to Z, recently changed, or most important. Whichever you pick, each row shows the
  value it is sorted on — so the order is something you can check rather than take on trust.
  The choice is in the address, so the page you send somebody is the page you were looking at.

  **Ordering by importance shows tasks only, and the page says so.** A document has no
  importance or urgency, so there is no honest place to put one in a ranked list. Every other
  ordering holds across tasks and documents alike.

- **An item open in the browser keeps up with itself.** Leave `/projects/subroutine/42` open
  and a comment somebody writes on it, a status an agent sets, or a description that gets
  revised now appears there, without closing and reopening it. Your place on the page is kept:
  nothing scrolls and nothing jumps.

  If the item is deleted while you are reading it you are told, and what is on screen stays —
  it is the last version you were shown, and losing it would lose the news along with it.

  **While you are editing, nothing is replaced underneath you.** A save that clashes with
  somebody else's is still refused and still shows you what they wrote, which is the point of
  the check and is not something a background refresh should be able to slip past.

### Fixed

- **The top of the page stays put when you open an item.** Search and the view switcher used
  to disappear, and the header redistributed what was left — so the workspace dropdown moved
  to the far right and the page looked like a different page. Both are there now, and using
  either takes you back to the list. An item's address is a link somebody sends you, so it is
  as likely to be where you arrive as the list is.

- **Both ends of a link can be chosen.** *Blocked by* is in the list beside *Blocks*, and
  *Duplicated by* beside *Duplicates* — so you can say what an item is waiting on while you are
  looking at it, rather than having to open the other one. *Relates to* still appears once,
  because it means the same thing in both directions.

- **A deadline or a defer can carry a time of day.** *Hidden until* and *Due* have a time box
  beside the date. Leave it empty and the date means the whole day, exactly as before; fill it
  in and an appointment at 14:00 is an appointment at 14:00. *Planned for* stays a day, because
  that is what it is.

- **A card can be dropped anywhere in a column.** Columns were only as tall as what was in
  them, so dragging a card into an empty column worked in its top few centimetres and nowhere
  else — which is the commonest move there is. Every column is now the full height of the
  board, and a board with nothing on it yet still has somewhere to drop the first card.

- **A server behind a proxy says the address that reaches it.** `subroutine serve` tells an
  agent it needs *the address above* — and on an instance behind a reverse proxy that was the
  loopback socket, which reaches nobody. When `public_url` is set it now prints that too.

- **An item you edited and then abandoned is up to date again.** If somebody changed it while
  your edit form was open, closing the form without saving used to leave the old version on
  screen with nothing saying so. It re-reads now. Saving was always safe — a clash is still
  refused and still shows you what they wrote — and nothing is replaced while you are typing.

- **A card that cannot be moved says which thing it looked at.** Dragging one to a column
  when the page had not yet read your workspace's statuses reported *there is no status here
  that means in progress* — a claim about how your workspace is set up, when the real answer
  was that a request had not arrived. The two now say different things, and only the one you
  can do something about offers a remedy.

- **A phone number is no longer mistaken for a project name.** Typing `Call +44 7911 123456`
  said *left as written: +44 — a project is named like '+web'*. The task was always filed
  correctly and the number always stayed in the title; only the note was wrong, and it is gone.
  An unreadable project name is still reported.

- **The browser stops reloading itself every ten seconds.** It asked what had changed, was
  answered *the thing you already knew about*, and treated that as news — so it refetched the
  whole list on a timer whether or not anything had happened, on every page, all day. It now
  reloads when something has actually changed.

- **A project name it could not read is now said out loud.** Typing `+my/project` left the
  words in the title and filed the item wherever the default was, without saying so — while
  `+myproject` naming a project that does not exist has always been refused by name. The same
  mistake got the best answer one way and the worst the other. It now says what it could not
  read and what a project name looks like. `C++` and `a+b` are untouched.

- **The browser showed some dates a day out.** A deadline set for *all day Friday* is stored at
  the last instant of Friday, so reading it in a different timezone from the one that stored it
  moved it to Saturday — and a planned day, which has no time in it at all, moved the other way.
  The command line and the browser could disagree by a day about the same item. Days are now
  read in the timezone that stored them, so they agree.

  It was correct in winter and wrong in summer for anyone in the UK, which is why it lasted.

- **An appointment later today was missing from today's agenda.** A task that starts at 2pm
  did not appear until 2pm — so a dentist appointment was invisible all morning, on the
  command line and in the browser alike, and `subroutine today` said *Nothing due today* about
  a day that had something in it. Anything written with a time is affected, because
  `Dentist, 2pm–3pm` records a start as well as a deadline.

  A defer now hides something until a **day** rather than until an o'clock: the agenda is a
  view of one day, so a task starting later that day belongs to it and one starting tomorrow
  does not. `?ready=` is unchanged — *what can I start now* is a different question, and at
  9am the honest answer for a 2pm appointment is still "not yet".

- **The browser called a defer a start.** The date that hides a task until it is relevant was
  labelled *Starts*, which is the one thing it does not mean — nothing begins on that day, the
  task simply does not appear before it. It is *Hidden until* now, in the same words
  `subroutine explain dates` has always used, and *Planned for* and *Due* say what they are
  too.

- **Opening an item no longer flattens the project tree out of the address.** Viewing
  `/personal/websites/my-site` and opening something in it left `/personal/my-site/42` in the
  bar — still the right item, but the top-level project gone from where you were. It keeps
  the path you are on when that path names the item's own project, and uses the item's own
  address when it does not.

- **The address of one item is the address of one item.** Opening `/projects/ui/441` in the
  browser used to leave `/projects/ui/441?view=list` in the bar. *List* and *board* say how a
  set of rows is laid out, and a single item is not a set of rows — so the link you copied out
  of the page and the link you ended up with were two different strings for the same thing.
  Links written before this still work and tidy themselves up when you follow one; closing the
  item still takes you back to the list, board or filter you came from.

### Security

- **A sign-in link can no longer quietly make a signed-in browser somebody else.** Opening a
  link for a different account now stops and asks: the page names who you are signed in as and
  who the link is for, and nothing happens until you say yes. Saying no leaves the link unused,
  so you can still sign in with it later.

  It matters because a sign-in link works by being *opened*, so anybody who can get you to
  click one — in a message, on a page — could put your browser into their account without
  saying so, and everything you wrote next would be filed there. Confirming has to be a button
  press on this instance's own page, which is something only you can do.

  Signing in normally is unchanged, and so is opening a second link for the account you are
  already in.

- **Credentials no longer reach the server's own access log.** A sign-in link travels in a URL
  — it has to, because a link is opened by clicking it — so `GET /signin?link=…` used to be
  written into the log in full. It now reads `link=REDACTED`, and so does an API token that
  somebody has put in `?token=`, `?api_key=` or `?access_token=` by mistake: those are refused,
  and the refusal already says to treat that token as compromised, so writing it down
  afterwards helped nobody. Everything else in a request line is left alone.

  **Your reverse proxy keeps its own log and we cannot reach that**, so
  [docs/hosting.md](docs/hosting.md#keeping-credentials-out-of-your-logs) now says how to tell
  it the same thing. A link is good for half an hour and works once, which is why this is worth
  tidying rather than worrying about.

- **The web UI tells your browser what it is allowed to do.** Every response now carries a
  content security policy, and it is a strict one: nothing may be loaded from another host,
  nothing may be framed, and a form may only post back here. The app was already built that way
  — it loads no fonts, no scripts and no styles from anywhere else — so the policy costs it
  nothing and closes the gap if a defect ever appeared in the part that renders Markdown, which
  is where text other people wrote ends up on your screen.

  Responses also say `X-Content-Type-Options: nosniff` and `Referrer-Policy: same-origin`, so an
  item's address is not handed to another site when you follow a link off this one.

## 0.6.3 — 2026-08-10

**0.6.2 was tagged and never published.** Its release commit re-formatted both plugin manifests
without changing anything in them, which the guard against an undeliverable plugin correctly
refused — so the build went red on the tag and nothing reached PyPI. Everything 0.6.2 was going
to contain is below, unchanged, and ships as 0.6.3. `v0.6.2` remains as a tag with a red build
because that is what happened; there is no 0.6.2 to install and no release page for one.

### Added

- **Work can be seen as a board, in columns.** *List*, *board* and *done* sit at the top of the
  page, and what you are looking at is part of the address — `/projects?view=board&include_completed=true`
  is a link you can send somebody, and it survives opening an item and pressing back.

  The columns are **to do, in progress, done and cancelled**, which is what a status *means*
  rather than what you have named it. Rename `open` to `next up` and the board still works;
  three of the statuses you start with are all *to do*, and they share a column. An empty
  column is still shown, because the columns are the shape of the board rather than a summary
  of what happens to be in it.

  Documents get their own columns — a superseded specification is not *done* — and anything
  whose state this page does not recognise is shown under its own name rather than dropped.
  Nothing on the list is missing from the board.

  The board shows finished work — a list hides it, because a list answers *what do I have to
  do*, and a board answers *where is everything*. Like the list, it says when there is more
  than fits on a page rather than leaving a column looking complete.

  **A column says when it was not asked for**, rather than reporting that there is nothing in
  it. Ask for a board without finished work and *Done* and *Cancelled* say so and offer to show
  it; narrow one to a single category and the others say so too. An empty column and a column
  nobody asked about are different facts, and a board is exactly where somebody looks to
  conclude nothing is left.

  **Cards cannot be dragged yet.** Moving one has nowhere to be recorded, so a card would not
  stay where you put it; that is coming separately.

- **The browser opens on your day, not on a list.** `/` is now the agenda — what is overdue,
  what is due today, what is due in the next seven days, and what is waiting — across **every**
  workspace you can see, rather than the newest hundred things in whichever one came first.
  It is the same four buckets, in the same words, that bare `subroutine` prints at a terminal.

  A row from another workspace is addressed as `sandbox/#1`, exactly as `subroutine today`
  writes it, and only when the page actually spans more than one — on a single-workspace
  instance nothing is repeated on every line. Opening or completing one acts on the workspace
  it came from rather than on whichever is selected.

  It refreshes itself as work changes, and that refresh spans workspaces too. A workspace's own
  list is still one click away, and every other address is unchanged.

- **A listing can be asked for one kind of work rather than one named status.**
  `GET /v1/tasks?status_category=` takes `todo`, `in_progress`, `done` or `cancelled`, and both
  clients pass it. A status *key* is yours to rename, so anything built on `?status=done` breaks
  the day somebody renames it; the category is the fixed field published beside the key for
  exactly this. It also gathers a group — three of the seeded statuses are `todo`, and asking by
  key means knowing all three and re-learning them when you add a fourth.

  **Asking for finished work no longer needs a second parameter.** Naming a finished category
  reaches finished tasks on its own, rather than answering with an empty page because completed
  work is hidden by default. Asking for a finished category *and* excluding finished work is
  refused and says why, instead of quietly picking one of the two.

- **Tasks can be sorted by when they were finished** — `?order=-completed_at`, which is
  *most recently done first*. Unfinished work sorts last in both directions, so one query
  answers "what has been done lately" without a second filter.

- **A third control shows what has been finished, most recently first.** *Done* sits beside
  *list* and *board*, and what it writes into the address is the filter it applies —
  `/projects?status_category=done&order=-completed_at` is a link you can send somebody.

  It is what you look at to see progress rather than to plan: everything finished or cancelled,
  newest finish at the top, narrowed to a project if the address names one. Every row says
  **when** it finished rather than when it was due — a deadline on completed work is a date that
  stopped mattering. A cancelled row says *cancelled*.

  **With the time, and today and yesterday by name** — *done yesterday 21:56*. It is the field
  the page is sorted on, so a day alone left a screenful of rows all reading the same date and
  an order you had to take on trust. A deadline stays a day, because that is a date somebody
  chose rather than a moment anything recorded.

  **It holds tasks only**, because only a task can be finished: a document's states are draft,
  current, superseded and archived, and none of them means *done*.

  There is no capture box while it is on. Anything you added there would be open, and the page
  shows what is over — so it would report success over a list that could not change.

- **What is showing and how it is arranged are two separate parts of the address.** `?view=`
  says how rows are displayed — *list* or *board*. `?status_category=`, `?include_completed=`
  and `?order=` say which rows there are. A control at the top of the page may set several at
  once, and the address states each of them, so what you send somebody is what you were
  looking at.

  What this buys is combinations that had no name before: a **list including finished work**
  (`?include_completed=true`), a **board of only what is in progress**
  (`?view=board&status_category=in_progress`), a **board of finished work**. None of them was
  reachable while the arrangement carried the filter, and none of them is new machinery — they
  are what falls out of writing the two things down separately.

  A word this page does not know is ignored and named rather than replacing your page with a
  failure, which is what already happened for an arrangement it does not have.

  **Every control writes what it chose, including the default.** The address is what you send
  somebody, so it says which arrangement you were looking at rather than leaving them their own.
  A bare address still works: `/projects` typed by hand is the list.

- **Agents are now told to claim work, say when they start it, and give it back.** Three acts
  around the job: take the task before touching anything, move it to *in progress* when you
  actually begin, and release it at the end whether or not you finished.

  **The instruction to claim was already there and had never once been followed**, because it
  began *"if anybody else works from this list"* — which an agent alone on an instance reads as
  false, and which stops being false at exactly the moment the habit needed to have existed
  already. It is unconditional now.

  **Finishing does not release a claim**, so that is a separate act rather than something to
  assume, and the skill says so. A lease still expires on its own, so nothing is stranded when
  a session ends partway.

  Both plugins carry the change, and `GET /v1/docs/agent` says the same for an agent working
  from the API with no plugin at all.

- **A list says who is holding an item.** A row now carries *`agent` is on it* while somebody
  has claimed it, so you can see what is being worked on without opening anything.

  **A claim that ran out says *`agent` left it***, which is a state nothing showed before: work
  that was started and walked away from. A lease expires by itself so that a worker whose
  context ends does not strand the task, and until now the only sign of that was the item
  quietly becoming available again.

  **It does not change the item's status, deliberately.** A claim is taken *before* the work and
  may be given back without any being done — so *somebody is on this* and *this is in progress*
  are two different statements, and only the second is one anybody made.

  `GET /v1/tasks` reports `claimed_by` beside `claimed_by_id`, loaded in the same query as the
  assignee's name, so reading a page costs no extra request.

- **An instance can have more than one administrator.** `subroutine user create <name>
  --superuser` grants it, and `POST /v1/users` takes `is_superuser`. Until now there was
  exactly one — the account `init` made — and nothing could create a second: the field was
  reported everywhere, rendered by `user list` as *instance admin*, and settable by no command
  and no endpoint.

  It matters because administering is the only way to create accounts and workspaces, and no
  role can carry it. Without a second administrator you cannot delegate that, cannot keep a
  spare against losing the first, and cannot give an agent the rights to create the things you
  are asking it to create.

  **An agent cannot grant it.** Handing out administration is a person's act — the same rule
  that already stops an agent marking somebody as having left, and what stops an administering
  agent quietly making more of itself.

### Fixed

- **Anything you can navigate to in the browser can now be opened in a new tab.** Ctrl-click or
  cmd-click an item and it opens beside your list instead of replacing it; so does middle-click,
  and the right-click menu offers *Open link in new tab* and *Copy link address*. The same is
  true of the controls at the top of the page, of a linked item, of *All items*, and of *Show
  everything*.

  They were buttons, which have no address, so there was nothing for a modified click to act on
  — and no way to keep a list in one tab and work through items in others. A mention written
  inside a description was the only thing on the page that already behaved correctly.

  It also means a screen reader announces each of them as a link, so listing the links on a page
  now finds the items on it.

- **A restore now says *who* is using the database, and no longer refuses over a connection
  that has already gone.** `subroutine db restore` will not write over a database something
  else is connected to — that guard stays, because restoring underneath a running service
  destroys the instance and reports success.

  What it said was *"1 other connection to the database"*, which is the same sentence whether a
  colleague is connected, your own service is running, or something is on its way out. It now
  names each one — what kind of connection, what it is doing, and how long it has been there.

  And it looks twice. A service holds its connection for as long as it runs, so a second look a
  moment later cannot miss one; anything gone by then was not using the database. That costs a
  quarter of a second, and only when the first look found something.

- **Every link on the PyPI page now goes somewhere.** The project description is `README.md`,
  and it linked to `docs/hosting.md`, `docs/connecting.md`, the licence and how to report a
  vulnerability as paths relative to the repository. GitHub rewrites those; PyPI does not, so
  each one resolved against the project page's own address and led nowhere.

  Nine links, and four of them were what somebody needs to read *before* installing anything.
  They point at the repository directly now, which works on both.

- **Completing something that is already complete no longer changes when it was finished.**
  Every write of a finished status stamped the moment afresh, so a retried request, or a second
  press of a button, moved a record of something that had happened hours earlier. Reopening
  still clears it, and finishing it again after that is a new completion and is stamped anew.

  It matters more than it did last week, because a list can now be ordered by when work
  finished — so the old behaviour would have jumped a row to the top of that page for a reason
  nobody intended.

- **Finished work is no longer offered a *Complete* button.** Every card in the board's *Done*
  column carried one, and pressing it was not harmless: completing something that is already
  complete moves the record of when it finished. A cancelled item had the same button on its own
  page, because the check there knew about *done* and not about *cancelled*.

- **A permission list now says that `task:write` covers documents.** There is no
  `document:read` or `document:write` — a document is a work item under the same permissions as
  the task beside it — and nothing said so anywhere a person or an agent could read it. Both
  `subroutine whoami` and `subroutine_whoami` now render it as
  `task:write (tasks and documents)`.

  It is worth a line in a changelog because of what it cost: an agent read its own grants,
  found no document permission, wrote up a substantial piece of work as a comment rather than
  as the document it should have been, and asked for its credential to be widened. It had held
  the capability the whole time. A list that is true and reads as complete is worse than a
  refusal, because there is nothing to argue with.

- **An agent asking its first question before you have run `subroutine init` is now told so.**
  It used to receive a stream of objects that were not protocol messages at all — an internal
  error document with no envelope and nothing tying it to the question asked, for every message
  including the one that opens the session. Nothing could be matched to anything, so the session
  simply never started and the tools appeared broken.

  It now answers *"No Subroutine instance has been set up on this machine yet"* and names the
  one command that fixes it, which is the same sentence the command line has given for a year.

  **This matters more now that the plugin installs nothing** — arriving before `init` has been
  run is the ordinary first contact rather than an edge case.

- **A refusal from the instance reaches an agent as a refusal.** Anything the API declined —
  a permission, a bad argument, a workspace it could not resolve — was written onto the
  protocol channel as-is rather than as an error the client could read, so the agent saw
  nothing it could act on. The instance's own words are used now, including the hint.

### Changed

- **The Claude Code plugin no longer needs Subroutine installed first.** It starts the program
  through `uvx`, which fetches and caches it on first use — so installing the plugin is the
  whole of it, rather than the third step after installing Python and a package and fixing your
  `PATH`. What you need instead is [uv](https://docs.astral.sh/uv/getting-started/installation/),
  which is one line and no Python. Measured: about five seconds the first time, then a fraction
  of a second.

  **If you already ran `uv tool install subroutine`, that copy is used** rather than a
  download, so the two arrangements do not fight and nothing you have set up stops working.

  **The plugin's "subroutine command" setting is gone.** It cannot survive the change: `uvx`
  takes the package name as its first argument and there is no way to say "skip that". If you
  were pointing it at a virtualenv or a checkout, use
  `claude mcp add subroutine -- /path/to/subroutine mcp` instead — which is better for that
  purpose anyway, because the plugin's copy is cached and lags until you refresh it.

  **The version it fetches is pinned to a release series**, so you get fixes automatically and
  never a minor version that might carry a database migration on a day you did not choose one.

## 0.6.0 — 2026-08-09

> **This release changes the database schema**, to `ce11c7d2df2f`.
>
> Install it, then run `subroutine db upgrade`. That reports both versions, takes a
> verified backup, migrates and checks the result — in that order. Stop the service
> first if you are running one; expect it to be down for the length of the migration.

### Added

- **There is a web interface.** Open the instance's address in a browser and you get a list of
  everything in a workspace — tasks and documents together — and clicking one shows it in full:
  its description, what it is linked to, and everything anybody has recorded against it.

  **You can also work in it.** Complete something from the list or from the item itself; add
  something with one box, which takes the same shorthand the command line does — so
  `call the dentist tomorrow +work !4/3` files it in the right place, at the right priority,
  planned for the right day. Hand a task to somebody, or take it back, from a list of the
  people in that workspace.

  **Completing tells you what it did, and offers to undo it.** Nothing asks you to confirm
  first: a question before every action is a tax on being right, and putting it back is one
  press. A refusal — something somebody else changed, a permission you do not have — is
  reported beside the work rather than replacing the page you were reading.

  **Every item has an address you can send somebody.** Open one and the browser's address bar
  says which it is, so a link can be pasted into a message and it opens on the item — and the
  back button closes it again, rather than leaving the page.

  An address reads `/<workspace>/<project>/<number>`, and the project in the middle is there for
  the person reading it rather than for the machine. Rename a project and links written down
  beforehand go on working: the number is what resolves, and the address quietly corrects itself
  to the new name.

  **A `#42` written in a description is now a link to that item**, using the same rule the
  instance itself uses to decide what counts as a reference — so `#42FF00` and `issue#1` are
  still just text.

  **An address filters the list.** `/<workspace>` shows that workspace and
  `/<workspace>/<project>` shows that project and everything under it, saying so above the list
  with a way back to the whole of it. A project that has since been renamed does not break the
  link: the list widens and tells you why.

  **The list is the whole list.** It arrives in the same order the command line uses, so
  something you have just added is at the top rather than sorted below everything with a
  priority set — and when there is more than fits on a page it says so, and offers the rest.

  Revising a description, and everything else, is still the command line and the API.

  It is served by the instance itself, on the same address as the API, and signing in is the
  link above. Nothing to install, nothing to build, and no external service is contacted: the
  two libraries it uses are in the package. It talks to the same public API everything else
  does, so anything it can show you, a script can too.

  A workspace picker appears when you belong to more than one.

  **Descriptions and comments are shown as the Markdown they are written in** — headings,
  tables, lists, quotations, code and emphasis, rather than the punctuation somebody typed to
  get them. Tables matter more than they sound: a fifth of the prose in a working backlog turns
  out to be laid out in one, and read as raw text it is unusable.

  Anything that looks like HTML is shown as the text it is, not treated as markup. That is what
  keeps a description written by somebody else — or by an agent, repeating something it read —
  from becoming part of the page; and it is also what makes a `<placeholder>` written in prose
  visible instead of silently disappearing. A link is only made for an address the browser can
  safely open, and one that is not is left showing where it pointed rather than quietly losing
  it.

- **Somebody can sign in to a browser, with a link rather than a password.**
  `subroutine login link` prints a single-use address that works for half an hour and hands the
  browser a session lasting a fortnight. `subroutine login revoke <name>` ends every session
  that person holds, and any link they have not used yet — which is what a lost laptop needs.

  No password to store, no reset flow, and nothing worth stealing in a breach. The credential is
  an opaque value in a cookie backed by a row, so revoking it takes effect on the next request
  rather than whenever it would have expired.

  **The link is printed at a terminal rather than emailed, deliberately.** Sending it by email
  is still to come, and until it arrives an operator whose mail relay is misconfigured is not
  locked out of their own instance — the console has to be a way in when the ordinary path is
  broken. Nothing about this is required: an instance nobody signs in to is unchanged.

  A service account cannot be given one. An agent's authority is issued with a scope and a
  reach, and a browser session carries neither.

  **A session is accepted for a change only from a page this instance serves**, which means
  where it is served from and whatever `public_url` says — and any origin in `cors_origins`, if
  you have deliberately put a front end somewhere else. Reading is unaffected, and so is an API
  token: a script or an agent sends one deliberately, where a browser attaches a cookie without
  being asked.

### Changed

- **The licence has changed, to [FSL-1.1-ALv2](LICENSE) — the Functional Source License.**

  **Almost certainly nothing changes for you.** Run it, modify it, fork it, for any purpose
  except competing with it. A person, a team, a five-hundred-person company self-hosting it for
  its own work, a consultancy charging to set it up for a client: all free, for ever, with
  nothing to buy and nobody to ask. There is no obligation to publish anything, and nothing is
  triggered by having users — which is a *reduction* on the AGPL, whose network clause meant a
  modified instance owed its source to the people using it.

  **The one thing you may not do is compete with it**: make it, or anything built from it,
  available to others in a commercial product or service that substitutes for it or offers
  substantially similar functionality — which reaches well beyond selling access to it as a
  service. If that is what you have in mind, write to simon.holliday@protonmail.com — a
  commercial licence is available by agreement.

  **Every release becomes Apache-2.0 two years after it ships**, automatically. That is the
  promise underneath the restriction: if this project goes somewhere you would rather not
  follow, you can take it and go.

  This is source-available rather than OSI open source — the Open Source Definition does not
  permit a licence to rule out a field of use, even one. **Versions up to and including 0.5.0
  were published under AGPL-3.0-or-later and remain so**; nothing has been withdrawn.

- **A stopping server no longer waits indefinitely for requests already in flight.** It gives
  them 15 seconds and then exits. Uvicorn's default is to wait for ever, so one request blocked
  on a database lock meant the service could not be restarted at all — `systemctl restart` hung,
  `systemctl stop` hung, and it went away only when systemd's 90-second `TimeoutStopSec` killed
  it, which is the moment an operator is least able to wait.

  **If you run it under systemd, set `TimeoutStopSec` to something longer than 15 seconds** —
  the sample unit in [docs/hosting.md](docs/hosting.md) now uses `30s`. Shorter and systemd
  would kill a shutdown that was about to finish.

- **`subroutine db upgrade` names the version it is upgrading to.** The report opened with two
  schema revisions, which cannot tell "the new code carries no migration" from "the new code was
  never installed" — both print `Nothing to do.` It now begins `Subroutine 0.5.0 expects schema
  …`, and says so plainly when the installed copy is a development build, because that is the
  case where `pip install --upgrade` silently declines to replace it.

- **Six more short names are reserved for workspaces**: `app`, `healthz`, `mcp`, `readyz`,
  `signin` and `v1`. Now that a workspace's short name is the start of its web address, one
  named after an address the instance already answers could be created, listed, and never
  opened — `example.com/mcp` reaches the agent endpoint, not your workspace.

  **Existing workspaces are untouched**; the rule applies when one is created or renamed. If
  you have a workspace with one of these names, it goes on working and is still worth renaming.

### Fixed

- **`GET /v1/meta` refuses a query parameter it does not accept, instead of ignoring it.**
  `?workspace=projects` — the spelling every agent tool uses, where this endpoint takes
  `workspace_id` — was discarded in silence and answered with empty vocabulary maps, which is
  exactly what an instance with no custom vocabulary looks like. It now says which name it
  wants, as every listing already did.

  A caller believed the empty answer, concluded there was no way to close an item as a
  duplicate, and deleted a task rather than cancelling it.

  The bare call, with no workspace named, is unchanged: it still answers and lists the
  workspaces to choose from, because a client's first call is often that one.

- **A search for two words no longer finds nothing.** `q` matched the whole query as one
  contiguous, ordered piece of text, so `vocabulary entries` found an item and
  `vocabulary seeded` did not — although both words were in it, four words apart — and
  `entries vocabulary` did not either, because it was reversed. Every word is now looked for
  separately, in any order, and may appear in the title or the description.

  **It failed in the direction that costs you something.** An empty result reads as "this does
  not exist", so the natural next step is to file the thing you were looking for — on the one
  path that exists to stop duplicates being filed. It was found by an agent searching this
  project's own backlog before adding to it, which nearly filed two.

  A search of nothing but spaces now narrows nothing, instead of matching every item
  containing a space. A search asking for more than sixteen words is refused and says so.


- **A `.subroutine` marker written before project keys became lower case is now reported.** The
  check that tells you a marker has gone stale compared the two keys case-insensitively, which
  is how they *resolve* — so a file saying `WEB` against a project stored as `web` matched, said
  nothing, and went on stating a spelling this program no longer writes anywhere. You will see
  one line under the next capture in such a checkout, saying what the key is stored as and
  offering `subroutine use --here --project …`. Nothing is broken and the marker keeps working;
  markers this version wrote already agree and stay silent.

- **A raw `subroutine_call_api` whose answer is too long to report no longer reads as a failed
  call.** The size limit is applied after the request has been made, so on a write the change had
  already happened while the agent was told it had not — and the obvious next move is to send it
  again. The message now says the instance answered, with the status, and that repeating a write
  would change things twice rather than report them once.

- **The day you planned something for is confirmed when you add it.** `subroutine add "Fix the
  sink on monday by friday"` read Monday, filed it, and told you only about Friday — so the one
  line you read to check what was understood was silent about half of it. The two are now
  reported together, `(for Mon 10 Aug, due Fri 14 Aug)`, the same way a deferred task already
  showed both its dates.

  **An agent was told nothing at all**, because the line it gets never mentioned a planned day
  under any circumstances. That is the surface where it matters most: the guidance an agent
  follows names that line as the way to check, so one doing as it was told could not tell a day
  set correctly from a day set wrongly — and a wrong day is not discovered until it has passed.

## 0.5.0 — 2026-08-07

### Added

- **An instance serves MCP itself, at `POST /mcp`.** An agent can now reach it with a URL and a
  token and nothing installed — no Python, no package, no connection file. That is what a Claude
  Code plugin needs to point at a Subroutine instance somebody else runs, which is the case this
  was built for: you are told a URL and given a token, and you get to work.

  Authenticate with the token you already issue — `Authorization: Bearer sr_…`, the same
  credential the HTTP API takes, narrowed by the same scopes and the same workspace pin. Add
  `?workspace=` when the instance has more than one and you want a default.

  The tools, the resources and the refusals are the ones `subroutine mcp` has always served;
  what is new is that they no longer require the caller to be running the program. `GET` on the
  endpoint answers `405`: this server has nothing to push, so there is no event stream to open.

- **A second plugin, `subroutine-remote`, for when the work is on somebody else's server.** Two
  fields — the address and the token — and nothing to install:

  ```console
  $ claude plugin install subroutine-remote@subroutine
  ```

  Install `subroutine` if your work lives on this machine and `subroutine-remote` if it lives on
  a server; each listing says so and points at the other. Until an address is filled in the
  remote one sits idle rather than reporting a fault, so it can be installed before anybody has
  told you where to point it.

  They carry the same skill, and its guidance on missing tools now establishes *which* plugin is
  installed before offering a remedy — every remedy for one is wasted effort on the other.

- **Reaching a server from your own machine is a command now**, rather than two files somebody
  hand-edits:

  ```console
  $ subroutine connections add work --url https://tasks.example.com
  Token for work:
  Reached workshop as si, in acme.
  ```

  It asks for the token, reaches the instance with it, and writes nothing until that works — so
  a mistyped address, a revoked credential or a proxy answering instead of the server is refused
  where you can fix it, rather than becoming one line of failure among tomorrow's results. It
  tells you the name that instance knows you by, which is the only thing that confirms you
  pasted the token you meant to.

  On a machine with no list of its own — a second laptop, a workstation whose work is all on the
  server — it also makes that connection where new work goes, and says so. `--default` asks for
  that anywhere. `--read-only`, `--token-env` and `--token-command` are the rest; there is no
  `--token`, because a credential given as an argument lands in shell history and in the process
  list. Pipe it in instead.

  A second name for a server this machine already reaches is refused, by name. Two of them make
  every merged listing count that instance's work twice, and finding out at the listing means
  being told nothing at all until a file is edited.

- **[docs/connecting.md](docs/connecting.md), organised by which of five situations you are
  in** rather than by how the software is built. Your work is on this machine or on a server;
  you are at a terminal or you are an agent — those two questions decide everything, and the
  answers were spread across a hosting guide, a README and two plugins' settings fields.

  It opens with the three things to ask for if somebody else runs the instance: the address, a
  token, and — the one people forget — **which workspace, if the instance holds more than one**.
  Without that a session's first read is refused, and an agent has no way to guess.

  Claude on the web is in it too, saying plainly that it is not built and why. A page that
  covers four situations and goes quiet on the fifth reads as an oversight.

- **`subroutine explain connecting`**, so the same question has an answer without leaving the
  terminal.

- **`subroutine list --connection work`** shows only what is on that connection, and
  `subroutine search` and `subroutine ls` take it too. `-c` before the command moves where a
  *write* goes and deliberately does not narrow what you can see — forgetting which context you
  are in should never cost you a missed item — so asking for one instance on purpose had no
  spelling at all, and meant turning the others off in `config.toml` and putting them back.

  It is a filter rather than a context: nothing durable changes, and addresses still name their
  connection, so a row you copy out of a narrowed listing still reaches the right instance once
  the flag is gone.

- **`GET /v1/meta` reports `instance_version`** — the release the instance is running, the same
  value `/v1/me` has carried since 0.3.0. It is the first thing every client fetches, which is
  what makes it the right place to find out what you are talking to.

### Fixed

- **The MCP endpoint no longer deadlocks against itself.** A request to `POST /mcp`
  authenticates its caller twice — once for the request, once for the client that acts as
  them — and both wrote the same `last_used_at` timestamp on the same credential. The first
  write held a row lock until the request finished; the second waited for it; the request
  could not finish. One request was enough, with nothing else running.

  It looked intermittent because that timestamp is only written once a minute: inside that
  window neither write happens, so the endpoint worked, then stopped, then worked. Once it
  stopped, every later call queued behind it and the service could not even be shut down
  cleanly.

  A request now counts its credential's use once, which is what it should always have done.

- **A checkout still knows where it belongs when the connection is called something else on this
  machine.** A `.subroutine` file records a connection name, and that name is each machine's own
  nickname for a server — so two machines sharing a filesystem read one file and have to agree.
  When they did not, the whole marker was ignored, not just the connection:

  > .subroutine here names connection 'their-name-for-it', which is not configured. Using 'local' instead.
  > local has several workspaces, so there is no way to tell which one this is about.

  — asked which workspace, with the answer sitting in the file. The marker also records the
  workspace's permanent identifier, so it is now looked for on the connections this machine does
  have:

  > .subroutine here names connection 'their-name-for-it', which is not configured — its workspace
  > is on 'work', so that is where this goes.

  Matched by identifier only, never by name: a project called `sr` here is not the `sr` on
  somebody else's server, and that distinction is what keeps work from being filed in the wrong
  place. If two connections turn out to hold it, nothing is guessed and the old behaviour stands.
  This also covers renaming a connection in `config.toml`, which needs no shared filesystem at
  all.

- **An instance running a different release says so, instead of being reported as not being a
  Subroutine instance.** When a server was a release behind, the response it sent could be
  missing a field this program expects — and what you saw was:

  > work answered, but not as a Subroutine instance: Me could not be read from its response
  > (user.is_active: Field required).
  >
  > Check what is serving https://… — a proxy, a captive portal or an instance on a different
  > API version will answer like this.

  About an instance you had been talking to all week, sending you to look at proxies. Running
  different versions on different machines is the ordinary arrangement, not a fault. Now:

  > work is running 0.4.0 and this program is 0.5.0, so they disagree about what a response
  > contains: Me could not be read from its response (user.is_active: Field required).
  >
  > Update whichever is older. Until then this connection works for anything the two versions
  > still agree about.

  An instance too old to say which release it is still gets the original message, because then
  a proxy or a typo'd address really are the likelier explanations.

- **A raw call with a method the instance does not answer to is refused the same way over both
  transports.** `subroutine_call_api` passed the method straight through, and what came back
  depended on how you were connected. In process, anything unrecognised reached the router and
  got a `405`. Over a network, `BREW` was a `400` from the server, and a method containing a
  newline or a stray space failed inside the HTTP library and was reported as:

  > work could not be reached at https://…: Illegal method characters
  >
  > Check that the instance is running and that you are on a network that can reach it.

  Which blames the network for something the caller typed. The method is now checked where it is
  read, so both sides answer identically and name the argument:

  > `'BREW'` is not a method this instance answers to.
  >
  > Methods you can use: DELETE, GET, HEAD, OPTIONS, PATCH, POST, PUT.

  Nothing was ever smuggled onto the wire — the HTTP library refused those methods before
  sending. This is about two transports giving one input two answers, and about a refusal saying
  what is actually wrong.

- **Two connections to one instance no longer stop you reading anything at all.** When two
  connections turn out to be the same server, a *merged* read would count everything twice, so
  it is refused. That check ran on every command that opened a connection — including
  `subroutine whoami`, which prints a line per connection and combines nothing, and
  `subroutine list`, which groups by connection and would have shown the collision plainly.

  So the one situation where two names for one instance is deliberate — copying between them,
  and checking the copy while the original is still there — was also the situation where
  nothing worked. `list`, `show` and `whoami` now answer; `today` merges into one set of buckets
  by design and still refuses, which is the case the check was written for.

- **A machine whose work is on a server is no longer told to set up a second instance.** The
  `db` commands and `serve` act on a local database, and where there is none they said:

  > Nothing has configured `database_url`, so this is the default. Run `subroutine init` to set
  > an instance up here…

  On a machine that reaches your instance over a connection — a laptop, a second workstation,
  the arrangement [docs/connecting.md](docs/connecting.md) describes — following that advice
  builds an empty second instance beside a connection that already works, and nothing tells you
  there are now two. It now says which instance the machine does reach, that the command wants a
  local database, and that `init` would give you a second one:

  > This machine has no instance of its own; it reaches work. This command acts on a local
  > database, so run it where that instance lives — `subroutine init` would set up a second,
  > empty one here.

  `init` is still the advice when nothing is configured at all, which is the situation it is
  right for.

- **An MCP tool argument is checked against the type its schema declares.** The schemas were
  published and never used as schemas, and one half of that failed silently: a `true`/`false`
  argument given the *string* `"false"` is truthy in Python, so `subroutine_list` with
  `{"today": "false"}` turned the filter **on**. The agent asked for it off, got a plausible
  answer, and had nothing to notice.

  The other half was loud and useless — a whole-number argument given text reached a comparison
  and the Python message came back: `'<' not supported between instances of 'str' and 'int'`.
  `subroutine_changes` was the likeliest to hit it, because `since` takes a *seq* and a date is
  the obvious guess.

  Both are refused by name now, saying what the argument takes. Refused rather than coerced,
  both kinds: `"5"` for a number could be read, and accepting it would teach an agent that
  strings are sometimes fine — when the case where they are not is the case that fails quietly.

- **An item can be named the way this program prints it, and the schema now says so.** Seven
  arguments were declared as whole numbers and have always accepted `"#42"` too, since that is
  the form every listing returns. A client obeying the published contract could not send it.

- **A refusal an agent reads now names a tool rather than a shell command.** `subroutine_update`
  on a task that is not there said *"Run 'subroutine list' to see what there is"* — advice a
  remote agent cannot follow, since it has no terminal and no copy of the program. That is the
  whole premise of reaching an instance with a URL and a token.

  The commands the layers below name are translated to the tools that do the same thing. Two
  are deliberately left alone: an instance that has not been created and a database that cannot
  be opened are fixed by whoever runs the machine, and naming the command is what says so.

- **A refusal an agent reads now names a field that agent can actually pass.** On an instance
  holding more than one workspace, a session that had not been told which one had its first read
  refused with *"Pass `workspace_id`"* — which is right in a problem document and is not an
  argument any tool declares. Following it produced a second refusal.

  The tools' own vocabulary is used now. The refusal below the transport carries the field
  rather than spelling it in prose, so the HTTP API still says `workspace_id` and an agent is
  told `workspace`.

### Security

- **The plugin no longer tells you your token is in your system keychain.** Both plugins' token
  fields, the README and the connecting page all said *"Stored in your system keychain, never
  in a settings file"*. On Windows it is in a plaintext file under your home directory —
  measured, not inferred.

  The client decides where the credential goes, and we described that decision without
  checking it. It now says that your editor stores it rather than Subroutine, that on Windows
  that means a file, and that it should be treated like any password on that machine. macOS
  and Linux are not described, because they were not measured.

  If you read the old sentence and concluded the file needed no protecting, it does.

  Plugin manifests at 0.4.4 and 0.4.5.

- **A raw API call can only be pointed at the API.** `subroutine_call_api` accepted any path on
  the instance, including `POST /mcp` — the endpoint that hosts `subroutine_call_api`. One
  authenticated request could nest a call inside a call inside a call, and each level occupied a
  worker thread while it waited for the next.

  Measured on a served instance: five levels answered in five seconds, twenty did not answer in
  thirty, and while a thirty-level request was in flight `/readyz` — public, and touching nothing
  — timed out twice. **A read-only credential was enough**, because the nesting sits below every
  scope and permission check.

  Paths must now begin with `/v1/`. Nothing about what a credential may *do* has changed: this
  says where the escape hatch may be aimed, which nothing said before.

  The three routes this excludes are `/healthz`, `/readyz` and `/mcp`. The first two are public
  and tell a credentialed caller nothing it cannot already ask for; the third is a transport
  rather than a route.

### Changed

- **Setting the plugin up is now written down, including the step that looks like a broken
  install.** `docs/connecting.md` said to "open its settings" and never said where they are:
  in a terminal, `claude`, then `/plugin`. There is no `claude plugin configure` subcommand,
  and `/plugin` is not available in the VS Code extension, so a terminal is currently the only
  place the address and token can be entered — once, after which every session reads them.

  It also now says to reload the window afterwards, and how to check it worked. A session that
  was already open when you configured the plugin keeps the tool list it started with, so
  `claude mcp list` reports the server connected while the session has no tools at all.

  The skill's troubleshooting ladder gained the same rung, at the top: every rung it had
  tested the configuration, and this is the one case where the configuration is correct.

  Plugin manifests at 0.4.3 and 0.4.4.

- **The `subroutine-remote` listing no longer suggests adding the instance as a connector.**
  It said *"to reach an instance from claude.ai, add it there as a connector instead"* — and
  doing that reaches a dialog offering a URL and OAuth client credentials, with nowhere to put
  the token you were given. It now says why the connector route is not available yet, so
  nobody spends an afternoon finding out.

  Plugin manifest at 0.4.3.

- **`subroutine mcp` is a transport adapter now: the tools come from the instance.** It reads a
  message, has it answered by the instance the connection names, and writes the answer back. It
  builds no tools of its own.

  Before this, an agent's tools came from whichever version of the package happened to be
  installed on the *calling* machine, while the same instance served a different set over HTTP
  to anybody using the remote plugin. Two implementations of what a tool call does, and which
  one answered depended on something nobody was tracking.

  **Nothing about using it changes.** The same command, the same options, the same tools. What
  changes is where they come from: point it at a server and you get that server's, so upgrading
  the instance upgrades every agent reaching it.

  A connection with no server — a plain SQLite install — drives this application in process,
  so there is still nothing to run and nothing to configure. It costs about **0.3 seconds** at
  session start on this machine, once, for the web stack that path now loads.

  **An instance older than this program has no such endpoint**, and says so plainly rather than
  looking like MCP is broken: *"work does not serve MCP. That instance is older than this
  program."*

- **`subroutine` the plugin now says it is the one that runs a program on your machine**, in its
  own description and in the marketplace listing, because there is now a choice to get wrong.

## 0.4.0 — 2026-08-06

> **This release changes the database schema**, to `c858f2942244`.
>
> Install it, then run `subroutine db upgrade`. That reports both versions, takes a
> verified backup, migrates and checks the result — in that order. Stop the service
> first if you are running one; expect it to be down for the length of the migration.

### Added

- **An agent working over MCP can read the guide written for it.** The agent guide and its
  worked examples are offered as MCP *resources*, so a client with no shell and no HTTP of its
  own can open them.

  They were reachable only over HTTP, which an agent using the tools may have no way to call —
  so §13.3's guide, written specifically for a caller arriving with a base URL and a token, was
  the one thing that reader could not get. It says what a ref is, what to read first, and what
  is not built yet.

  **Resources rather than another tool**, because a tool's schema is context every session
  carries whether it is used or not, and the surface is already at its budget. A resource costs
  a line in a list and its content only when something asks for it — nothing is fetched until it
  is opened.

- **An agent can be handed to somebody else.** `subroutine user transfer deploy-bot --to jo`.

  Agents stop when the person answerable for them leaves, so this is how one is kept when
  somebody goes — which makes it part of the leaver story rather than a separate feature. Only a
  person can take an agent on: being accountable is something somebody agrees to, and an agent
  cannot agree on anybody's behalf.

  Handing an agent to something that already answers to it is refused, because that is a circle
  where every record resolves and nobody answers for anything.

- **Somebody can be marked as having left, and the agents answerable to them stop.**
  `subroutine user deactivate keanu`, and `reactivate` to bring him back.

  His account stays and so does everything he wrote, still attributed to him. What stops is
  his credentials and every agent that answers to him — because somebody gave those agents
  permission to work, and that permission was this person's to give.

  **It names what it will stop before doing it**, including agents created by other agents,
  because a deactivation that silently kills a shared worker is how people learn to stop
  deactivating leavers at all.

  The last person who can administer the instance is refused: one nobody can administer cannot
  be repaired from inside, and under the accountability model it would stop every agent at once.

  `is_active` had been enforced in four places and settable in none, so *this person has left*
  was a state the product could not reach while several code paths were written as though it
  could.

- **A task records who assigned it.** `assigned_by_id` answers the plain question a person asks
  of their own list — *who put this in my queue* — and it is what a hand-back reads when an agent
  cannot finish something and needs to send it to whoever asked for it.

  Taken from whoever made the change rather than accepted from the caller, because an assigner a
  client could set would be a claim about an act rather than a record of one. It moves only when
  the assignee actually changes, so a `PATCH` that happens to carry the same assignee alongside
  an unrelated edit cannot quietly replace somebody else's name; and it clears with the assignee,
  because an assigner with no assignee names nobody.

  **It is not a history.** The event log already carries every assignment change with its actor
  and its order, and that stays the record.

- **An agent records the person answerable for it.** Somebody gave an agent permission to work,
  and that somebody answers for the result — so a service account now names a responsible
  account, and following that chain from any agent reaches a person.

  Two rules make it worth having. The chain must **terminate at a person**, so one that loops or
  never reaches one is refused rather than stored. And it is **inherited, never chosen**: an
  agent that creates a sub-agent becomes the link that sub-agent answers to, and letting the
  creator name somebody else instead would let an agent make work traceable to a person who
  authorised none of it.

  The chain records the delegation *path* rather than collapsing it, so deactivating an agent
  partway along stops everything it created, and walking to the end still says who is
  ultimately accountable.

  Existing service accounts are adopted by the migration where the answer is unambiguous — the
  sole active superuser. Where an installation has several administrators there is no unambiguous
  answer, the migration says so by name rather than guessing, and those agents need one set
  before they next authenticate.

- **`subroutine add --description`, and `description` on the agent's `subroutine_add`.** A task
  filed with its reasoning, in one call, on the surface where you have the most context about it
  — the moment you decided it was worth filing.

  It had been reachable only afterwards, by updating an item that already existed, and only from
  an agent's tools at that. `POST /v1/tasks` has accepted a description beside a captured line
  since the first release; neither client passed one, so nothing that read a line could supply
  it and no test of the endpoint could have noticed.

  **This matters more than one missing flag, because the guidance depended on it.** The agent
  skill argues for titles that say what will be true when the work is done rather than what is
  wrong today — on the grounds that the reasoning is not lost, since it "belongs in the
  description, which is one field away". It was not one field away, so following that advice
  meant filing a title with the reasoning nowhere. Reported by a coding agent on a fresh install
  that had done exactly that, six times, and explained why its own titles had become unreadable.

- **A listing says which work is blocked.** `subroutine list` and the agent's
  `subroutine_list` now mark an item something unfinished is in the way of, and `blocked` is on
  the task in the API.

  `--ready` has filtered blocked work out since the first release, but the listing you get by
  typing nothing is the one you actually read — and it would show a blocked item above the very
  task blocking it, with no way to tell. Reported by an agent that read its own backlog as
  "start with #2".

  **The ordering is unchanged**, which is what was asked for and is also right: newest-first is
  what the default listing promises, and re-sorting it by readiness would answer a question
  nobody asked. A row that says why it is not the one to start stays true under every order.

  The column disappears entirely when nothing on the page is blocked, so a to-do list that has
  never linked two items looks exactly as it did.

- **A listing can be narrowed by the things it already accepted.** `GET /v1/tasks` has taken
  an assignee, a status, a type, a subtree and a deadline range since M1, and no client passed
  any of them — so from the CLI, from an agent's tools, or from a script, the only way to ask
  *"what is assigned to Simon"* was to fetch everything and sift it yourself.

  **The assignee filter takes a username**, not an id: `?assignee=simon`. It was `assignee_id`
  and took a UUID only, which made the question one you had to already know part of the answer
  to. Renamed rather than widened, because a parameter called `_id` that takes a name is a
  third thing to learn — and nothing could pass the old spelling anyway.

  Documents gained `status` and `type`, which is what makes §6.14's lifecycle usable: a
  document is *draft*, then *active*, then *superseded*, and asking a workspace for its active
  decisions is how you find the rules you are working under. Projects gained `parent`,
  `visibility` and `include_archived`.

- **A project key is lower case, and may contain hyphens.** `web-sales` rather than
  `WEBSALES`. The Inbox every installation starts with is now `inbox`.

  A workspace short name has always been lower case, so an address like `work/acme/#42`
  had its two halves shouted differently for no reason anybody could infer. Nothing depended
  on the case, and what you type is still case-insensitive — `+SR` and `--project SR` go on
  working, they are just stored and shown as `sr`.

  **Your existing keys are rewritten by the migration**, because every lookup compares what
  you typed against what is stored, and an instance left half-converted would report that
  none of your projects exist.

  A key may now be up to 32 characters, up from 16, which is what makes a hyphenated
  compound like `service-marketing` possible at all.

- **Work can be handed over after it is filed.** `subroutine update 42 --assignee jo`, and
  `assignee` on the agent's `subroutine_update`. A deadline, tags and a timezone can be
  changed too — all four were accepted by the API since the first release and passed by no
  client.

  A task could be assigned *when it was filed* — `@jo` in a captured line has always worked —
  and never afterwards, so work could not be passed between two people or two agents once it
  was under way.

  **By username, not by id**, on `POST` and `PATCH` alike: a caller holding a UUID for a
  person has already made a request they should not have had to. Somebody who is not a member
  of the workspace is refused by name, with the members listed, because they could not see the
  work you were handing them. `--assignee ''` hands it back to nobody.

- **An agent is told what this workspace has decided, before its first write.** A new
  `subroutine://conventions` resource lists the decisions in force here — how work is filed,
  what a title has to say, what needs an item first — and the server instructions every
  session receives now name it.

  The problem it closes, measured on this project's own instance: 57 governing documents open,
  and the one file a session is guaranteed to read named 24 of them. Ten decisions were
  reachable only by searching, and nothing prompted a search.

  **Titles and refs, never bodies**, so it costs about two kilobytes and only when something
  opens it.

- **A decision, a finding and a dead end are in force the moment you write them.** They now
  start as `active` rather than `draft`; a specification or a design still starts as `draft`,
  because that is a document's life and not a conclusion's.

  A decision that has been taken is in force, and calling it a draft is wrong the second the
  conversation ends. One lifecycle had been applied to all six document types, and the result
  was that nothing had ever been marked active — the status vocabulary was specified, seeded,
  published and used by nothing.

  `subroutine doc create --status draft` for a decision you are still thinking about, which
  is now reachable from a client for the first time.

  **`subroutine list --assignee`, `--status` and `--type`**, on `ls` as well. A status and a
  type belong to one kind of item and one workspace, so `--type bug` returns no documents
  rather than all of them, and `--status active` — which no task has — returns the documents
  in force rather than a refusal. A key *neither* kind has is still refused by name, because a
  typo that reads as an empty list is indistinguishable from having nothing to do.

### Fixed

- **Reading something you deleted no longer fails in the words of a command you did not run.**
  `subroutine show` on a deleted item answered *"There is no task here to comment on"* — the
  comment command's refusal, on a read, naming neither the item nor anything to do next.

  Underneath it, reading an item and reading its record disagreed about the trash: the item
  resolved and its comments did not. An item's record is still its record once the item is
  deleted, so it can be read; what is refused is *adding* to it, and that now says the item is
  in the trash and that restoring it is what you want.

- **An agent can plan or defer a task from a machine outside UTC.** `subroutine_update` with
  `plan` or `defer` failed on any machine whose timezone abbreviation is not also a zone name —
  `'BST' is not a timezone`, and the same for `PDT`, `CEST` and `AEST`. It read the machine's
  zone off a timestamp, which gives the abbreviation rather than the name; it now reads it the
  way `init` does.

  It worked in UTC, and in London in winter, which is why it survived: `UTC`, `GMT`, `EST` and
  `MST` happen to be valid zone names. Found on a fresh install on somebody else's laptop, in
  August.

- **The agent skill teaches the project key rule this version actually has.** It said keys were
  uppercase, letters and digits only, and at most sixteen characters — all three untrue since
  the previous release, and contradicted by the example printed directly beneath it. An agent
  asked for a project called "Claude Test" produced `claudetest`, which is what it had been
  told to do. Keys are lower case, take hyphens between words, and run to 32 characters.

### Security

- **The three routes an agent's raw API call cannot reach are now genuinely unreachable.**
  Creating a workspace, renaming one and moving a project are kept off `subroutine_call_api`
  because they are consequential, cannot be undone, and the command line asks first. The check
  matched the spelling of a path rather than the route it named, so `POST /v1/workspaces?x=1`,
  `/v1/../v1/workspaces` and `/v1/%77orkspaces` all went through and created a workspace.

  It now matches the same path templates the application registers, using the same matcher the
  router check uses, against every form the request could arrive in. A denied entry that names
  no real route fails the build, so renaming a route cannot quietly disarm it.

  **This was never a way to exceed a credential**: the permission was still required, and
  anybody who can run the CLI could always do all three. What was defeated is the promise that
  a person is asked first. Found by review, not reported in the wild.

- **A raw API call refuses anything that is not a path on the instance it is aimed at.** Given
  a whole URL, the underlying HTTP library treats it as a replacement rather than a path — and
  the connection's token travels with it. Nothing could reach that today, because the agent
  tools already required a leading `/`; the check now lives with the credential it protects
  rather than a layer above it.

### Changed

- **`subroutine upgrade` is now `subroutine db upgrade`, and the old spelling is gone.** If you
  have it in a script or a runbook, change it — there is no alias, deliberately.

  The reason there is no alias is that `db upgrade` used to mean something else: the raw
  migrator, with no backup, no confirmation and no version report. That is now
  `subroutine db migrate`. Keeping `subroutine upgrade` working would have left one spelling
  meaning two different things depending on when you learned it, and the two differ by whether
  your database is backed up first.

  Everything to do with the database is now under `db`, with no exception to explain — and a
  top-level `upgrade` stops reading as *upgrade the software*, which is the one thing it has
  never done.

  Typing the old spelling tells you where it went rather than running anything.

- **The package says it runs on Linux, where it used to say "OS Independent".** Nothing had
  ever been run anywhere else — every CI job on both workflows is Ubuntu — so the claim was a
  hint to an index rather than anything anybody had checked. It is not a statement that
  Subroutine fails elsewhere; it is a statement about what has been demonstrated. macOS and
  Windows are tracked separately and neither has been tried.

### Removed

- **Three settings that did nothing.** `trash_retention_days`, `events_retention_days` and
  `require_verification_to_complete` were declared, printed by `config show` and described in
  the specification — and read by nothing anywhere. Setting one produced no error, no
  behaviour and no way to find out.

  Nothing changes for you: they never did anything. An old `config.toml` that names one is
  still fine, since unknown keys are ignored. They come back with what enforces them —
  §6.9's purge, §5.11's retention floor, §6.12's evidence gate.

### Fixed

- **Every setting `config show` prints is now documented.** `docs/hosting.md` has a table of
  all of them and what each is for, which is what `config show` has always sent you looking
  for. Fourteen were described nowhere. A test compares the two, so a setting that exists and
  is not described cannot ship.

- **`subroutine db backups` says what each backup holds.** A backup of an empty instance has a
  correct size and a correct schema head, so a listing showing those gave you nothing to be
  suspicious of — and hollow copies sort to the top, because they are newest. Restoring "the
  latest backup" could get you an empty database.

  Each backup now records what the source held at the moment it was taken, beside the copy,
  and the listing reads it back. Backups taken before this say **holdings not recorded**
  rather than claiming to hold nothing — those are different facts and only one of them is
  known.

- **The MCP documentation resources say which workspace they are describing.** On an
  installation with more than one workspace and no workspace configured — the state an agent
  arrives in — `subroutine://meta` published `statuses: {}` and `item_types: {}`, from the one
  document whose job is publishing them, and `subroutine://conventions` refused with advice to
  pass `workspace_id`. A resource takes no arguments, so neither reader could act.

  The vocabulary sections are now left out rather than reported as empty, with a line naming
  the workspaces and how to ask for one; the rest of that document is the same in every
  workspace and is still there. The conventions index says the same thing in prose. Set the
  plugin's `workspace` and both answer in full as before.

- **A project listing can be sorted from a client, not only over raw HTTP.**
  `GET /v1/projects` had accepted `?order=` since it was written, and no client could pass it,
  because the sort vocabulary was declared inside the HTTP layer where one transport could see
  it. It now lives beside the task and document vocabularies, so `projects(order="-key")`
  works on both. Asking for nothing still gives you the tree, parents before children.

- **An item now says who it is with.** Work could be handed over on every surface and no
  surface reported the result: `subroutine update 1 --assignee jo` answered *"Changed"*, and
  `subroutine show 1` then printed the priority, the deadline and the tags and never mentioned
  jo. The view carried an `assignee_id`, which is a UUID — not what anybody types and not what
  a line has room for.

  A username is now loaded beside the statuses and the tags, in one query for the page rather
  than one per row, so `show`, the listing and `?format=compact`'s `@assignee` all follow. A
  list nobody delegates on is unchanged: the column is dropped when no item has one.

- **The plugin says which clients it can run in.** It starts Subroutine as a program on your
  own machine, so it works in Claude Code and the desktop apps and not on the web. That was
  always true and was written down nowhere.

  Installed in a browser it reported success, opened a settings page with all four fields
  present, and produced no tools — and an absence of tools is what a broken product looks
  like. Neither of the two things you would try next, checking your `PATH` and installing the
  program, could have made any difference. The limit is now in the marketplace listing, which
  you read before installing, and in the manifest, which you read after.

- **A backup written to a network volume is no longer reported as having failed.** If your
  `backup_directory` is on a mount whose files the Subroutine account cannot own — CIFS with
  `forceuid`, NFS with `root_squash`, and most other shares — every backup was written
  perfectly and then announced as an error: `Operation not permitted`, or a `503` from
  `POST /v1/admin/backups`. The file was there, complete and restorable, all along.

  It was the copy step, which used to bring the file's timestamps and permissions with it.
  Those are the parts a share like that refuses, and they are refused *after* the data has
  arrived. A backup's name already carries the moment it was taken and the schema it holds, so
  nothing was gained by copying them.

  **Worth checking your backup directory if you have seen this**, because the natural response
  was to run it again: each attempt left another complete copy.

- **A copy that fails part way no longer leaves a short file behind.** Verification already
  deleted a backup that arrived truncated, but a copy that raised on the way never reached it.

- **The line `add` echoes back cannot be mistaken for part of the title.** It confirms which
  parts of what you typed were understood as shorthand rather than left as words — the only way
  to tell that `+WEB` filed something rather than becoming part of its name — and a double space
  was all that separated the two. Worse for an agent, whose listing already shows the priority,
  so `!4/3` could appear twice on one line with two different meanings and nothing to tell them
  apart. It now reads `(read +WEB !4/3)`.

  Reported by the same agent, which called the echo genuinely useful and genuinely ambiguous.
  Both are fair.

## 0.3.0 — 2026-08-04

> **This release changes the database schema**, to `d5d0458f5ad5`.
>
> Install it, then run `subroutine upgrade`. That reports both versions, takes a
> verified backup, migrates and checks the result — in that order. Stop the service
> first if you are running one; expect it to be down for the length of the migration.

### Added

- **Claims — two workers cannot both take the same task.** `subroutine claim 42`, `release`,
  and `subroutine_claim` for an agent. Until now `--ready --order -priority_score` answered the
  same for everybody, so two workers asking the obvious question collided by construction — and
  the cost is not a merge conflict, which git handles, but both of them doing the same work and
  one finding out at the end.

  **A lease, not a lock.** It expires, and an expired one is ignored rather than needing anybody
  to clear it: workers die mid-task, and a claim that outlived its holder would strand the work
  permanently. Say it again while you are still going. Nothing has to run for a task to come
  back.

  Work somebody else holds disappears from a ready listing until their claim runs out, and your
  own never disappears from yours. Claiming something held is refused by name and by time —
  who, and until when — because those are the two facts that decide what you do next. Anybody
  who can change a task can release it, not only the holder, since the case it exists for is a
  worker that died holding one.

  `claim_lease_minutes` is read for the first time; it has been a documented setting that
  nothing consulted since the first release.

- **`subroutine agent create` — one command sets an AI agent up as a principal of its own.**
  The account, its membership and its credential in one act, because they are one decision: an
  account with no membership authenticates and can do nothing, which reads as a broken token
  rather than as a missing role.

  It then prints the environment line to set, and **that line is half the work rather than a
  convenience at the end**. An agent that can run shell commands reaches an instance two ways —
  through the tools its editor wired up, and by running `subroutine` itself — and those resolve
  credentials separately. Give the token only to the editor and the agent is itself over the
  tools and *you* in its shell, which is worse than plainly acting as you: half its work is
  correctly attributed, so a spot check finds its name and concludes the setup worked.

  The credential is checked by being presented rather than described, so a scope naming a
  permission the role does not carry shows up here instead of on the agent's first call. And
  the closing line says who the agent's shell still acts as until the variable is set, because
  a setup that looks finished and is not is this project's most expensive shape.

- **Credentials can be administered from a machine that holds no database.** `token create`,
  `token list` and `token revoke` opened a local database directly, because the commands that
  administer credentials have to work when the service will not start. Where the work lives on
  a served instance there is no local database to open, so the three commands you need in order
  to set an agent up were the three that refused — on the machine you were setting the agent up
  on.

  They now go through whichever connection your next write would go to, and open a database
  directly only when that connection is local. Both properties survive: administering a server
  from a laptop works, and so does administering a server whose service is down, because
  reaching a local database never involved the service.

  `token create` also gained the whole of setting an agent up in one call — the account, its
  membership and the credential, in one transaction rather than three requests with a
  half-finished agent if the second failed.

- **An agent session can be told which workspace it works in.** On an instance with more than
  one, every read from an agent was refused as ambiguous — correctly, and with both names in
  the message, but there was no way to answer it: the command line carries a workspace and a
  session did not. Latent for as long as every instance had one workspace, and immediate once
  any instance had two.

  A `workspace` setting in the plugin, beside the connection, and `subroutine mcp --workspace`
  underneath it. It is a default rather than a limit: a call that names a workspace still goes
  there, so an agent can read a decision filed next door, and a token pinned to a workspace is
  what narrows access for real. The session's instructions say where work will land.

  It is deliberately not read from the current context — that is working state somebody moves
  between tasks, and a session that bound to it would land wherever it happened to point when
  the process started.

- **`subroutine_whoami` — an agent can ask which principal it is.** An agent commonly reaches an
  instance two ways at once: through these tools, and by running `subroutine` in a shell. They
  resolve credentials separately, so they can be two different accounts — and until now the only
  way to find out which one the tools were using was to write to a real item and read the author
  back. An identity check whose method is a write to production is one nobody performs before
  their first write, which is when it is worth anything.

  It reports the account, the credential by its title, what that credential is limited to, and
  the workspaces it reaches. The twelfth tool, and the surface is a budget: the argument for it
  is written into the test that holds the ceiling.

- **`subroutine token create --project KEY` — a credential that reaches one project and
  nothing else.** `POST /v1/tokens` has taken a project restriction since the first release and
  the service has enforced it; the command line, which is where somebody actually sets an agent
  up, could only narrow to a whole workspace. So the narrowest credential the surface people
  use could issue was wider than the narrowest the product supports, at exactly the moment
  somebody is deciding how far to trust an agent.

  Name the project by its key; the restriction is stored as an id, so renaming the project does
  not quietly move the credential onto whatever takes the old name. It reaches everything filed
  underneath, which the command says out loud because it is not visible in what you typed.

  A key that names a project in two workspaces is refused rather than picked, and a key that
  names nothing is refused before anything is minted — a credential scoped to a project that
  does not exist is turned down everywhere it is presented, for a reason nobody can see.

- **`subroutine whoami` — which account this machine is acting as, and what it may do.** One
  machine can hold more than one credential: yours in `credentials.toml`, an agent's in the
  environment. Nothing could ask which of them a command was about to act under, so an agent
  set up carefully could be writing as its operator and neither of them would see it.

  Prints the account, the credential by its title, what the credential is narrowed to, and the
  workspaces it reaches with the role held in each. Where a credential narrows what can be done
  in a workspace, that row says exactly what is left. `--json` carries the whole answer,
  including the permission list an agent acts on.

  `GET /v1/me` has answered this since the first release and no client could reach it — the
  guard that measures which endpoints the clients can call had two entries transposed, so it
  reported the capability as present. Both halves are fixed.

- **`POST /v1/projects/{key}/restore` — take a project back out of the trash.** Deleting one has
  always said its tasks "come back with it", and nothing brought them back: the restore added
  for tasks and documents was never given to the container both of them hang off. So deleting a
  project removed everything filed in it, permanently, by a route that read as reversible.

  Nothing touches the contents in either direction — every listing joins the project, so
  undeleting the project is the whole of undeleting what is in it. Restoring a project whose
  parent is also in the trash is refused by name, because it would clear one flag and change
  nothing anybody could see.

- **`subroutine project move` — reparent a project and everything under it.** The endpoint has
  existed since the project tree did; nothing but HTTP could reach it, so reorganising meant
  leaving the command line on a tool whose main surface is one. It counts what will move —
  projects and the items travelling with them — and asks before doing it, because this is the
  one project operation with no undo.

  `--under KEY` or `--root`, and one of them has to be said: an omitted destination once meant
  "move to root", which flattened subtrees by accident.

  Deliberately not an agent tool. Rare, consequential and irreversible is the case where being
  harder to reach is the feature.

- **Rate limiting, which was specified and did nothing.** An instance reachable over a network
  now slows a credential making requests faster than it serves them, and — separately and much
  harder — slows repeated authentication failures from one place. Both return `429` with
  `Retry-After`.

  **On unless nothing outside this machine can reach the instance**, so a to-do list on your
  own laptop is unaffected and nothing about it changes. A loopback bind alone is not enough
  to be sure of that — see the security note below — so setting `public_url` turns it on
  whatever the bind. Set `rate_limit` to say otherwise either way; `rate_limit_per_minute` and
  `rate_limit_failures_per_minute` are the two allowances, and `trusted_proxies` decides
  whether a caller behind a proxy is counted or the proxy is.

  The counters live in the serving process's memory, so an instance run under something that
  forks workers would enforce a share of the limit per worker. `subroutine serve` runs one.

- **`subroutine workspace create` — make a second workspace.** `init` named the first one and
  nothing made another, so an instance could not grow past the shape it was installed with.
  `POST /v1/workspaces` had existed since the first release with no client able to reach it.

  Numbers start again at `#1` in a new workspace, so two do not share a sequence.

- **`subroutine workspace rename` — a workspace's short name can be changed.** It could not
  be, on the grounds that the name lives in other people's notes, in shell history and in
  `config.toml` on other machines. The last of those was never true: nothing in a
  configuration file names a workspace. What remains is the same exposure a project key has,
  which has been renameable since 0.1.

  Nothing inside moves — every item keeps its number, and everything stays joined to what it
  was joined to. What stops working is anything that wrote the old name down: an address like
  `acme/42`, your current context, a `.subroutine` file in a checkout. The command counts the
  items and the people affected and says all of that before asking.

  There is deliberately no alias for the old name. A name you retired should be retired.

- **The agent guide says how to resume.** `GET /v1/docs/agent` is what an agent is told to read
  first, and it did not mention the change feed at all — so the feature built for that reader
  was invisible to anybody arriving over HTTP rather than through the plugin. It now opens a
  session with `GET /v1/changes` and explains `?since=` and `?actor=me`.

- **The skill names every tool an agent has.** `subroutine_search` and `subroutine_show` were in
  the catalogue and in nothing an agent reads — and `q` had moved *off* `subroutine_list` in the
  same change that added `subroutine_search`, so the practice described a surface in which
  searching was impossible. Every tool costs context in every session whether it is called or
  not; one nobody has been told about is pure cost.

- **The agent skill says where a document belongs.** It taught agents to write documents and
  never which project to file one under, so conclusions accumulated in the Inbox — which is
  where things go when nobody decided. It now also draws the line between what belongs in an
  instance and what stays a file on disk, and says to ask rather than guess when a conclusion
  is sensitive, because a private project is what limits who can read it and publishing cannot
  be undone.

- **A document can be filed under a different project.** `project` was accepted when a
  document was created and by nothing afterwards, so a conclusion written before anybody had
  decided where it belonged stayed in the Inbox for good.

  That matters more than tidiness: a document's project is what decides who can read it, so
  "file this where the client cannot see it" was unachievable after the fact. `subroutine doc
  edit 42 --project WEB`, or `project` on `PATCH /v1/documents`.

  Sections travel with the document they are part of. Moving one to a project in another
  workspace is still refused, by name — that rewrites the ref's tenancy and would leave the
  document pointing at another workspace's statuses.

- **`subroutine doc edit` — revise a document you have already written.** `PATCH
  /v1/documents` had existed since the first release and nothing but HTTP could reach it, so
  a conclusion recorded in an instance could never be corrected there.

  Takes `--title`, `--body`, `--type`, `--status` and `--project`. Say nothing else and it
  reads the body from a pipe, or opens the document in `$VISUAL` or `$EDITOR` when there is a
  terminal — which is what makes it usable for a document of any length.

  Naming a field changes that field and leaves the text alone, so `doc edit 42 --title "…"`
  does what it looks like.

- **`subroutine show` says how many comments there are, and prints the most recent five.**
  Every comment in full is right for the three or four an item usually has and wrong for the
  hundred it might accumulate, where a reader asking "what is this" gets a transcript. The
  count is always shown — `What happened (8, showing 5)` — so a bounded section is never a
  silently truncated one. An item with five or fewer reads exactly as it did.

- **`subroutine search` marks the word it matched.** The `matched` column already said which
  field the hit was in; on a long title the reader still had to find the word. A highlight
  rather than an encoding, so a pipe or `NO_COLOR` loses the colour and keeps the answer, and
  every occurrence is marked rather than the first.

- **`subroutine_search` — an agent can search by name.** The capability existed as a `q`
  argument on `subroutine_list`, which meant a model reading tool *names* to decide what it
  could do had no reason to think searching was possible. `q` moves off `list` onto the new
  tool, so there is one name for one thing.

- **`whoami` says which versions you are actually talking to.** A session reaches Subroutine
  through as many as three installations that upgrade separately — the editor's cached copy of
  the plugin, the program on your machine, and the instance on the far end — and nothing
  reported any of them. `subroutine whoami` and `subroutine_whoami` now end with a line naming
  each, plus the migration the database is at, and a further line when one of them is a problem.

  **Three numbers that differ is not itself a problem, and nothing says it is.** The plugin's
  version moves whenever the plugin's own contents change, so it runs ahead of the package
  between releases by design. What gets a line is the program and the instance disagreeing —
  a field one of them does not have — or the plugin being *older* than the program, which
  means its skill and its settings describe an earlier version of the tools. Where the versions
  cannot be ordered, which includes every development build, it says nothing rather than
  guessing.

  **The cost of not having it is an hour, every time.** A tool that ignores an argument, a
  field that is missing, a capability you have read about that does not appear: from inside a
  session all three look identical to a feature that was never built, and the only way to tell
  them apart was to test every call by hand. `GET /v1/me` carries the same two facts as
  `instance_version` and `schema_revision` for anything talking to the API directly.

  Both fields are optional, so a client reading an instance that predates them keeps working —
  and that case is reported as *"instance too old to say"* rather than left blank, because it
  is usually the answer somebody has come looking for.

- **`--profile` says what a credential is for.** `worker` owns one project; `collaborator`
  reads a related tree and writes one part of it; `observer` reports and changes nothing;
  `colleague` is a second person in one workspace. On `subroutine token create` and
  `subroutine agent create` alike.

  **The refusals are the feature, not the shorthand.** `--profile observer --write WEB` is not
  a narrower observer, it is two intentions in one command — so it is turned down by name,
  pointing at the profile that does mean that, rather than resolved in favour of one of them.
  A credential that quietly does something other than what you just described is one nobody
  checks a second time.

  A profile expands into flags you could have typed yourself, and can express nothing they
  cannot. Leaving `--profile` off behaves exactly as before.

- **`subroutine doctor` says whether a machine's installation is coherent.** What is running
  and where it came from, which configuration it is reading, what each connection answers, and
  when a backup was last taken — in one command, exiting non-zero if anything needs attention
  so it can end an update script.

  **The configuration lines are the point.** Nearly every confusing failure in a self-hosted
  setup is the same one: a command run without the environment the service uses, acting on a
  different database and looking exactly like success. Printing which config, data and state
  directories are in force is what makes every other line mean something.

  It survives what it is examining — an unreachable instance, a credential that is refused, a
  configuration that will not parse all become lines, and the rest of the report still prints.
  It talks only to the instances you have configured.

- **`subroutine upgrade --check` says whether a newer release exists, and whether it changes
  the database schema.** The second half is the point: a version number is something `pip
  index` prints, and what you cannot get anywhere else is whether upgrading will ask you to
  stop the service.

  **Nothing checks on its own, and there is no setting that makes it.** Asking is a thing you
  do. An instance can run for years without an outbound request.

  It reports what is *running* rather than what was installed — an editable install carries
  the version it was made at — and it knows which way a schema difference points, so a build
  ahead of the newest release is told so rather than being sent to install something older.

- **A comment can be taken back out.** `subroutine uncomment 42 "some of its words"`, and
  `remove=true` on the agent's `subroutine_comment`. Named by what it says, because a comment
  has no number of its own and its id appears in nothing anybody reads — the same reason
  `unlink` names two items rather than a link.

  Matching more than one is refused rather than guessed at, and the several are deliberately
  not listed back: choosing from a printed list means choosing by position, which is the one
  way of naming things this program does not have.

  **Deleting rather than editing, and that is the decision.** A comment is attributed prose,
  so rewriting somebody's words under their name is not a permission anyone should hold.
  Withdrawal is soft, and the mentions in a withdrawn comment stop pointing at anything — a
  backlink to a sentence nobody can read is worse than none.

- **An agent can narrow a listing to one project.** `project` on `subroutine_list` and
  `subroutine_search`. `subroutine list --project` has existed since the project tree did and
  no tool could ask, so an agent that wanted to spend its context on one part of a backlog had
  no way to say so.

  It is an argument and deliberately not a default: a `.subroutine` marker decides where work
  is *filed* and never what a listing shows, because an agent silently blind to work filed next
  door finds out by not finding something.

- **An agent can write a description.** `description` on `subroutine_update`. The skill argues
  for titles that say the outcome rather than the problem, on the grounds that your reasoning
  is not lost because it belongs in the description — *"which is one field away"*. From the
  tools it was not one field away, it was unreachable, so the advice asked an agent to leave
  its reasoning out and pointed at a shelf it could not put anything on. Reported by an agent
  that met it and put the context in comments instead, which is the wrong shelf, and said so.

### Changed

- **The plugin's MCP server is called `tools`, not `subroutine`.** The plugin and the server
  shared a name, so a call rendered as *"Plugin Subroutine Subroutine"*.

  **This changes the fully-qualified tool identifiers**, from `mcp__plugin_subroutine_subroutine__*`
  to `mcp__plugin_subroutine_tools__*`. If you have written the old names down anywhere your
  editor reads them — a permission rule, a hook, an allowed-tools list — they will stop matching
  silently, and the fix is to update the name. Everything else is unaffected; the tools
  themselves are unchanged.

  Done now rather than later on the grounds that it only gets more expensive: every install
  between here and whenever it would otherwise happen is one more that has to be re-approved.

- **An agent tool refuses an argument it does not recognise, instead of ignoring it.** Passing
  a name a tool does not declare used to be silently dropped, so a call that narrowed nothing
  came back looking exactly like one that had — *"a plausible, complete, wrong answer"*, in the
  words of the agent that reported it.

  **You are most likely to meet this while upgrading**, because all it takes is a plugin newer
  than the program it launches: the tool offers an argument the program has never heard of. The
  refusal names what was passed and what the tool accepts, so the answer is in the message
  rather than in a version comparison. `subroutine whoami` ends with the versions of all three
  installations if you need to check which half is behind.

  Query parameters on the HTTP API have refused unknown names for some time; this surface was
  the odd one out.

- **The server's instructions point an agent at the skill.** They are in context every session
  and they *teach* — refs, and the comment-versus-document rule — and an agent's report was
  that "a paragraph of correct guidance in context makes the skill feel redundant". It then
  listed, searched and recommended what to file without ever opening the skill. The pointer is
  conditional, because `subroutine mcp` started by hand has no skill to read.

### Fixed

- **A `.subroutine` marker naming a connection that is gone no longer stops every command.**
  Rename a connection in `config.toml`, or switch one off with `enabled = false`, and any
  checkout marked for it refused outright — including `subroutine list`, which is meant to
  span everything you can reach whatever your context says.

  It now falls to the next thing that can answer and says so. A connection named with `-c`,
  or one you set with `subroutine use`, still refuses loudly: those are somebody speaking,
  and a marker is a file that arrived with a checkout.

  **What the marker names does not come along with it.** A marker describes one instance, so
  its workspace and its project are true only there — and its project is matched by key where
  the id does not resolve, which is what keeps markers written before project ids working. Put
  together, a checkout marked for one instance would have filed work into a *different*
  instance's project of the same name, which `SR`, `WEB`, `API` and `DOCS` are exactly the kind
  of key for. It says which of the two things it ignored, and why.

- **A `.subroutine` marker that has gone stale no longer breaks the command.** It named a
  workspace the connection had never heard of, and instead of being ignored it *erased* the
  context `subroutine use` had stored — so on an instance with more than one workspace, a
  command refused on the line after the one that set it up. The warning said "Ignoring it",
  which is the one thing it did not do.

  It now falls to the next thing that can answer, and says which: *"…which is not on local.
  Using 'projects' instead."* A stored workspace that is also gone is checked before it is
  offered, so the failure cannot simply move one step along.

- **A credential says where it may write, not only what it can see.** The reach was reported
  everywhere and the write set nowhere, so an agent bounded to read a tree and write one
  project read back exactly like one that could write all of it — the whole point of the
  credential, invisible on the three surfaces that describe it, including the line printed
  immediately after minting one.

  A credential narrowed *only* that way was worse: it printed `Narrowed to .` — a sentence
  asserting a boundary and naming none.

- **A client can read an instance that is a release behind it.** `GET /v1/me` grew two new
  fields in this cycle, and both went in as *required* — so a CLI updated before the server it
  talks to refused the server outright, reporting that it "answered, but not as a Subroutine
  instance". A machine on one release and a server on another is the ordinary state of anything
  with more than one machine in it, not an edge case.

  Fields added to a response are now defaulted, and there is a test holding the exact body an
  older instance sends, captured from one rather than written by hand. Nothing else in the
  suite could have caught it: every test builds both halves from the same source, which is
  precisely the arrangement that cannot produce a version mismatch.

- **`subroutine list --project` works on an instance with more than one workspace.** The
  listing asks every workspace and passed the project key to each; a project belongs to one, so
  the others refused, the fan-out read that as the *connection* failing, and the rows the right
  workspace had already returned were discarded with them. Every key failed except one that
  happened to exist in both.

  Latent since projects and workspaces both existed and invisible until an instance had two.
  A key that exists nowhere is still refused by name, so a typo does not quietly become an
  empty list.

- **A project listing includes the sub-projects underneath it.** `subroutine project list`
  drew a tree and `subroutine list --project PARENT` returned only what was filed directly in
  the parent, so a hierarchy answered for none of its own contents — which is most of what a
  hierarchy is for. `--project` and `?project=` now mean that project *and everything under
  it*, on tasks and on documents, over both transports.

  Naming a child still means the child alone. The same rule already governed a token's
  `project_scope`, one function away and in the opposite direction.

  `subroutine project move` counted its subtree by asking per project and adding up, which
  became a double count once a parent answered for its children; it now asks once, which also
  frees it from the page cap below.

- **`subroutine project rename` counts the whole project rather than one page.** It asked for
  a listing and reported its length, so `default_page_size` capped it: renaming a project of
  249 items promised that 50 would keep their numbers. Wrong in the direction that makes an
  irreversible operation look smaller, in the one sentence somebody reads while deciding to do
  it. It also said "1 item keep their numbers" — the noun pluralised and the verb left behind.
  Both rename commands now share one sentence, and `subroutine workspace rename` loses the
  "at least" hedge it was using to stay honest.

- **`subroutine token list` names the projects a credential is scoped to.** The line above
  resolved the workspace pin to its slug; the project scope on the next line printed raw
  UUIDs. Resolved through the same narrowing every other listing uses, so a key is never shown
  to somebody who cannot see that project — and an id that does not resolve is left as it was
  rather than dropped, because a listing of what a credential can reach must not report less
  than the truth.

- **`subroutine user list` says `instance admin`, not `admin`.** `admin` is also the key of a
  workspace role, and `user list --workspace acme` prints its answer in the same column
  position — so the same person read as `admin` in one command and `owner` in the other, where
  the first named a role she does not hold.

- **`subroutine db copy` no longer migrates a database it is about to refuse.** It brought the
  target up to schema *first* and checked whether it was empty second — so naming an existing
  instance with `--to` moved that database forward through every intervening revision and then
  reported that nothing had happened. There is no downgrade, so the build serving it would not
  start again.

  **If you have run `db copy` against a non-empty database, check its schema** with
  `subroutine db current` before starting the service that owns it. The order is now the other
  way round: an occupied target is refused before anything is written to it.

- **The change feed reports a project's deletion, and no longer erases what was inside it.**
  Two failures with one cause. A project's own deletion never appeared, so nothing polling the
  feed was told it had gone. Worse, because an item is reached through a join to its project,
  deleting one retroactively removed every event about every task and document filed in it — a
  client that polled afterwards was told those items had never existed. A feed that rewrites
  its own past cannot be resumed from, which is the one thing it is for.

- **`?since=0` is refused the same way over HTTP and locally.** `since` is a `seq` and the
  first one is 1, so zero names nothing — the endpoint said so and the local client did not,
  falling through to the "your cursor expired" refusal instead. That told a caller its events
  had been pruned on an instance that has never pruned anything. Both now answer `422`, from
  one place. A client whose cursor starts at zero should send no `since` at all.

- **A `.subroutine` marker survives a workspace rename.** It recorded the project's permanent
  id beside its key, so a project rename was already safe, and recorded the workspace by name
  alone — so renaming a workspace left every marked checkout printing `names workspace 'x',
  which is not on local` on every command, for ever. Work still went to the right project
  throughout; the warning was about nothing. New markers carry `workspace_id`; existing ones go
  on resolving by name.

- **The change feed reports links.** A link event carried no record of *what* it was a link
  on, so nothing could work out who was entitled to see it and the feed left them out
  entirely — an agent resuming from `?since=` never learned that anything had been joined to
  anything.

  They are scoped through the item the link hangs off, exactly as a comment is, so a link on
  a task in a private project stays invisible to anyone who cannot see that task.

  Links created before this release have no such record and remain absent from the feed.
  They are still on the items themselves.

- **A workspace created anywhere but `init` had no Inbox**, so filing a task in it without
  naming a project — the ordinary way to file one — failed with a `500`. That is every
  workspace ever made through `POST /v1/workspaces`, which has been able to create them since
  the first release.

  The error said setup had been "interrupted" and told you to run `init` again, which is
  wrong twice: nothing was interrupted, and re-running `init` on a live instance is its own
  hazard. An Inbox is now part of creating a workspace rather than a step each caller has to
  remember.

  **Existing workspaces are not repaired by upgrading.** If you made one over HTTP and it
  refuses tasks, create a project in it and file into that, or make the workspace again.

- **A crash is a sentence now, not forty lines of Python.** Anything the program did not
  anticipate printed a boxed traceback with a caret, which is a developer's view of a
  developer's problem. It now says that something went wrong, where the details were written,
  and where to report it.

  The stack is kept rather than thrown away — one file per crash under `crashes/` in the
  state directory, named by the instant — so the report is already on disk when somebody asks
  for it, instead of you having to reproduce the failure with a debug flag set.

  Passwords and tokens in the command line are masked in that file, because it is a file you
  are being asked to send. Failures the program *does* understand are unaffected and keep the
  specific message they already had.

- **`subroutine list` points at `subroutine search` instead of refusing.** `list -q words`,
  `list --search words` and a bare `list words` gave three different errors naming neither
  the search command nor each other — and the one that offered a suggestion offered
  `--strict`. All three now answer `Try: subroutine search "words"`.

- **`subroutine add` now says where the new item landed**, when there is more than one place
  it could have gone. Previously it confirmed with the title alone, so a capture routed to
  another instance — by a `use` context, by a `.subroutine` file, or by `-c` — looked exactly
  like one that went where you meant. `Added: work/acme/#42  Renew the certificate`.

  Nothing changes for a single instance with a single workspace: there is nowhere else for it
  to go, so there is nothing to disambiguate and the confirmation stays as it was.

  Reported by a Claude Code agent whose own bug report went to the wrong instance and who had
  to search both to find out where.

- **Advice printed under `-c` or `-w` now survives the flag.** A tip suggesting a command was
  addressed to the invocation that printed it rather than the one you type next, so
  `subroutine -c work list` could end `Tip: subroutine done 1` — and typing that, without the
  flag, completed a different item on a different instance.

  Suggested commands now carry a full address whenever the current context came from
  something that will not still be true next time. Nothing changes when it came from
  `subroutine use`, a `.subroutine` file or your only connection, which is the ordinary case.

- **A listing under `-c` or `-w` says so.** `A bare number means work/acme.` was true of the
  rows above it and false of the next command; it now reads `A bare number means work/acme
  (from the command line).` when the flags are what decided it.

- **`subroutine connections` marks the connection being written to**, not only the one that
  would be written to if nothing had chosen. Those are different questions — the second is
  the fallback, and `subroutine use`, a `.subroutine` file, `-c` or `SUBROUTINE_CONNECTION`
  all override it — and only the second was ever answered, under the word `default`.

  The row now reads `in use` where your next command goes, `default` for the fallback, and
  both together in the ordinary case where they agree. When they differ it also says why:
  `Writing to work/acme (from 'subroutine use').`

- **An agent session no longer binds to whichever instance `subroutine use` last pointed at.**
  The MCP server reads its connection once, at startup, and holds it for the whole session —
  so with no connection configured it inherited a setting people move between tasks, and two
  sessions started on one machine on one day could reach different instances with nothing to
  say so.

  It now falls back to your `default_connection`, which is set in `config.toml` and can be
  read back with `subroutine connections`. Name a connection in the plugin's settings to
  choose a different one.

- **An agent is told which instances it cannot reach.** The server's instructions named the
  connection it was bound to, which read as though that were the only one — so an agent had
  no reason to ask. Where more than one is configured they now say so; where only one is,
  they are unchanged.

### Security

- **A credential can no longer outlive the one that issued it.** A token may already not be
  given wider permissions, more projects, or a different workspace than the credential asking
  for it. Its *expiry* was not checked — so an agent holding a credential that stopped working
  tomorrow could issue itself one that never stops, with the same permissions and under the
  same account, and nothing refused it.

  That matters most where the expiry is the whole point. `--expires now+30d` is how a month's
  work on somebody else's instance is bounded, and the credential being bounded could undo it
  on the first day.

  **If you have issued a credential with an expiry, check what it has issued** —
  `subroutine token list` shows every one, when it stops working, and when it was last used.
  Anything you did not intend can be revoked by its prefix. Issuing a *shorter*-lived
  credential is unaffected, which is the ordinary case: the rule only refuses one that outlives
  its issuer or never expires at all.

- **An instance served through a reverse proxy is now rate limited by default.** The default
  was "on unless the bind is loopback", and the deployment these documents recommend is a
  TLS-terminating proxy in front of an application listening on `127.0.0.1` — so the socket
  was loopback, the service was on the public internet, and the limiter was off.

  Setting `public_url` now turns it on whatever the bind, because that setting is you saying
  a proxy serves this to other people. Nothing changes for a laptop with no `public_url`, and
  `rate_limit` still overrides both ways.

  **If you run an instance behind a proxy on a loopback bind, it has not been rate limiting.**
  Setting `public_url` — which `serve` already requires for a non-loopback bind without
  `--insecure` — is enough to fix it.

- **`trusted_proxies` — count the caller behind a reverse proxy, not the proxy.** Failed
  authentications are limited per address, and through a proxy every request arrives from the
  same one, so they shared a single allowance. Name the address your proxy connects from and
  the real caller is counted:

  ```toml
  trusted_proxies = ["127.0.0.1"]
  ```

  **Name only proxies you control.** `X-Forwarded-For` is written by whoever sends the
  request, so this is you vouching for a specific peer; pointed at anything else it would let
  a caller choose which bucket it lands in. Left empty the header is ignored entirely, which
  is the correct behaviour with nothing in front and remains the default.

## 0.2.0 — 2026-08-02

### Added

- **`GET /v1/changes` — what changed while you were away**, across everything you can see, in
  one call and without naming an item. This is the question an agent could not previously ask:
  it could write durably here and could not resume incrementally, so every session either
  re-read the backlog defensively or carried on believing something that had since moved.

  Resume with `?since=<seq>`, using the `seq` of the last event you dealt with. It is
  inclusive, so you will see that one again — send it back rather than the one after, and
  ignore what you already hold.

  `?actor=me` narrows it to what *this credential* did, which is not the same as what its
  owner did: an agent with its own service-account token gets its own work back, not yours.

  **Events under a second old are withheld deliberately.** A sequence number is allocated when
  a change is written and becomes visible when it commits, and those are not the same moment —
  without the delay a fast transaction can commit past a slower one and leave a change behind
  a cursor that has already moved on. Poll more often than that and you will simply see
  nothing new.

  `subroutine changes` reads it from the command line, and an agent has it as a tool. With no
  `--since` you get the most recent page rather than the instance's first afternoon; with one,
  you carry on from where you were. Each event names the item it is about, so a feed reads as
  `#42 Fix the parser` rather than as a list of identifiers.

- New error code `cursor_expired` (410), for a `?since=` older than the events an instance
  still holds — so a client resyncs rather than being handed a page that silently omits
  whatever fell off the end. It cannot occur yet: nothing prunes events, so nothing falls off.

### Fixed

- **`subroutine init` now says what to do when it cannot write where it was told to.** It
  checked the directory the database goes in and never the one the configuration goes in — so
  on PostgreSQL, where there is no database directory to check, nothing was checked at all, and
  a permission problem arrived as a Python traceback. It now names the outermost directory that
  is missing, which is the one you can actually create, rather than the innermost, which you
  cannot.

- **The hosting guide's first run works from a clean machine.** Setting up a service account
  meant creating `/var/lib/subroutine` by hand first, and the guide never said so — systemd
  makes that directory, but not until the service first starts, and the service cannot start
  until `subroutine init` has run. One command, now in the guide where it is needed.

- **A connection you add by hand is no longer reported as having no effect.** `config.toml`
  warns about keys it does not recognise, so that a misspelled setting cannot silently do
  nothing — and it did not know about `[connections.…]`, which is the one thing in that file
  people write by hand. It said the connection was being ignored, immediately before using it.

- **A checkout now records which instance it belongs to, always.** `subroutine use --here`
  wrote the connection into `.subroutine` only if a second one already existed — so every
  marker written before you added a second instance quietly stopped identifying anything, and
  work started in that directory went wherever the machine-wide context happened to point.
  That lands hardest on an agent, which is the one caller that cannot be asked. Existing
  markers are not repaired automatically; `subroutine use --here` rewrites one.

- **A listing across more than one instance says which one a bare number means.** It never
  did — the only clue was which rows printed without a prefix, which is the addressing rule
  read backwards. Nothing was ever ambiguous to the program, but somebody reading fifty rows
  and typing a number off them had no statement of where it would land. Silent when there is
  only one place to be in.

- **A connection with nothing in it keeps its heading in `subroutine list`.** An instance you
  had just set up and not yet used vanished from the listing entirely — no heading, no line,
  and no failure either, since a failure line only appears for a connection that errored. There
  was nothing anywhere in the output separating "reachable and empty" from "not working", and
  the natural reading of a missing group is a missing connection. A single connection still
  prints no heading at all.

- **`subroutine use <connection>` says so, instead of looking for a workspace of that name.**
  It takes `workspace` or `connection/workspace`, and given just the connection it searched the
  wrong instance and reported about the wrong thing — while the connection was sitting in the
  roster it had already loaded. It now names the completion, with the workspace filled in.

- **The connection section names `subroutine connections`**, which is how you check that a
  connection you added is being read — and which stays out of `--help` until a second
  connection exists, so it is invisible for exactly as long as the answer is "it did not work".

- **The hosting guide says how to reach a served instance from your own machine.** Adding a
  connection is two short files and the guide never showed them, while the README sells one
  list across every machine. There is a section for it now — including that the credential you
  need is a token you issue on the server rather than the `secret_key` sitting in your own
  configuration file, which is the only thing there that looks like one.

- **The hosting guide shows how to serve beyond loopback with a proxy on another machine** —
  a router, a NAS, Nginx Proxy Manager. It is two settings and no flag, and the guide had only
  ever demonstrated a public bind as a command-line option, on a page whose whole subject is a
  unit file. `--insecure` is now described as what it is: the case where there is no proxy at
  all.

- **A missing database now says which one it looked for, and why it looked there.** "There is
  no database here yet. Run 'subroutine init' first" was the answer given to a service whose
  PostgreSQL database was populated and running — because the configuration was pointing at a
  SQLite path nobody had chosen, and the message never said so. It names the database now, and
  distinguishes "nothing is set up" from "nothing configured `database_url`". The same
  refusal existed in eight places, six of them identical; there is one now.

- **`init` says when the database it just used is recorded nowhere.** Setting up on PostgreSQL
  means naming the database in the environment for that one run, because `config.toml` does not
  exist yet — and `init` writes only the signing key, so the value goes no further. It cannot
  write the URL for you: a PostgreSQL URL routinely carries a password and that file is the one
  that holds no secrets. It can tell you, and now does.

- **`init` warns before building a second instance when the first one is elsewhere.** Running
  it in a configuration directory that already holds a signing key, while the database it is
  configured for is absent, means the earlier instance is somewhere this configuration does not
  name. It used to carry on in silence — and then `db current` reported a healthy schema and
  the list came back empty, which to the person it happens to looks like their data has gone.

- **The hosting guide has a route for starting on PostgreSQL**, rather than only for switching
  to it later. Four steps, of which writing `database_url` into `config.toml` is the one whose
  absence leaves a service restarting every five seconds.

- **The hosting guide says how to get PostgreSQL**, rather than assuming you already have one.
  Installing the server, and creating the role and database with names and ownership that
  actually let the first migration run — `--owner` in particular, without which it fails on
  `permission denied for schema public` long after the step that caused it.

## 0.1.4 — 2026-08-02

### Fixed

- **If you have neither uv nor pipx, the install instructions now say how to get one.** 0.1.3
  replaced `pip install subroutine` with `uv tool install` and `pipx install`, which is right —
  and left nowhere to go for somebody who has neither, since no distribution ships either tool.
  On a fresh Ubuntu that was three failures in a row. The Install section now names
  `sudo apt install pipx`, `brew install pipx`, and uv's own installer.

### Changed

- A release now creates its GitHub release automatically, with the changelog section as its
  notes and the wheel and sdist attached — so what changed is on the Releases page rather than
  only in a file you have to open.

## 0.1.3 — 2026-08-02

### Fixed

- **The first install line no longer fails on the machine most people have.** `pip install
  subroutine` outside a virtualenv is refused by Debian, Ubuntu and Fedora — PEP 668's
  `externally-managed-environment` — and that was the first command in this README, the first
  on the PyPI page, and the first thing anybody read. It is now `uv tool install subroutine`
  or `pipx install subroutine`: they work on those systems, they put `subroutine` on your
  `PATH` where an editor or an agent can launch it, and pipx is what Debian's own error
  message tells you to use.

  **This corrects the note at the end of 0.1.2 below**, which said `pip install subroutine`
  remained right if you were only going to type commands yourself. That holds inside a
  virtualenv you have activated, and nowhere else — which is not what it implied.

## 0.1.2 — 2026-08-02

No migration notice: the schema head has not moved since 0.1.0. Nothing in the package itself
changed — this release is the plugin and the documentation around installing it.

### Fixed

- Installing the Claude Code plugin now gives you working tools without your having to supply
  a path. Your editor launches `subroutine` itself, so it has to be on your `PATH` — and
  `pip install` into a virtualenv satisfies "installed" while leaving every tool missing, with
  no error at the point of the mistake. The plugin route now tells you to install it as a
  tool, with `uv tool install subroutine` or `pipx install subroutine`, which is what puts the
  command where something other than your shell can find it.
- The plugin's skill sent that failure the wrong way. It could not tell "not installed" from
  "installed where the editor cannot see it" — both look the same from inside a session — so it
  told people who had already installed it to install it again. It now names `claude mcp list`,
  which is the one command that separates them.

`pip install subroutine` remains exactly right if you are only going to type commands
yourself.

## 0.1.1 — 2026-08-02

No migration notice: the schema head has not moved since 0.1.0.

### Fixed

- An agent working in a checkout marked for a different instance could not file anything.
  Committing a `.subroutine` file is how a team says which project a repository belongs to, so
  a colleague who cloned the repository and ran `subroutine init` had a marker naming a project
  that was not on their own instance — and `subroutine_add` refused every call rather than
  ignoring it, while the CLI beside it carried on. Reads were never affected. A renamed project
  is now also followed by its id over the Model Context Protocol, as it already was on the
  command line.

### Changed

- The version is derived from the git tag rather than written into `pyproject.toml`, so what
  the package reports and what was released cannot drift apart.

## 0.1.0 — 2026-08-01

The first public release. Everything here is new, so this section says what exists rather than
what changed.

No migration notice: there is no previous release to upgrade from, and a fresh install builds
its schema outright with `subroutine init`.

### A personal to-do list

- `subroutine init`, `add`, `today`, `done`, `plan`, `defer`, `list`, `search`, `show`,
  `comment`, `project create`, `project list` and `doc create`. Three commands from install to
  a working list, and a fourth to tick something off.
- Quick capture: `subroutine add "Fix the deploy script by friday !4/2 ~2h #ops"` sets the
  deadline, both priority axes, the estimate and a tag from the line you already type.
- Items are addressed by a number allocated once and never reused, so it goes on meaning that
  item after you have finished a dozen others.
- `subroutine start` and `subroutine stop`, so the list can say what you are in the middle of.
- `subroutine link 42 blocks 43` and `subroutine unlink`. `--ready` reads those links, so
  this is how that filter learns anything.
- `subroutine delete` and `subroutine restore`, with `list --trash` to see what is in there.
  Deleting is soft, so the wrong number costs nothing.
- `subroutine list --ready` shows only work that can actually be started — nothing unfinished
  blocks it and it is not deferred. It is the question a backlog cannot answer.
- `subroutine help` and `subroutine --help` do the same thing: they list the commands.
  `subroutine explain` covers the ideas behind them — dates, refs, the capture shorthand.

### An HTTP API, and agents as first-class users

- The HTTP API under `/v1`, with the same data model and the same permission checks the
  CLI uses. `GET /v1/docs/agent` is the guide an agent should read first.
- Scoped bearer tokens: an agent's credential can be narrower than the person who issued it,
  and may never be wider. Per-workspace pins and per-permission scopes.
- `subroutine token create --username ana` issues for a person, `--service-account claude` for
  a machine identity, creating it as it goes. Two flags because they are two decisions, and
  neither will issue a credential for an account that could not use it.
- `subroutine mcp` serves the same instance over the Model Context Protocol, in nine tools —
  including `link` and `project`, so an agent can say what blocks what and file its own work.
- **A Claude Code plugin**, which wires those tools up and carries a skill describing the
  practice — including how to adopt Subroutine in a project that does not use it yet.
- Attribution on everything, a comment thread per item, and a history of every change.

### Running it

- `subroutine serve` listens on loopback and refuses a wider bind without TLS in front of it.
- SQLite by default with no configuration; PostgreSQL with the `postgres` extra.
- `subroutine upgrade` — reports both schema versions, takes a verified backup, migrates, then
  reads the result back. It does not install software, deliberately.
- Backups to a directory of your choosing, verified where they land, and a restore that makes
  you say whether it is a recovery or a clone.
- Separate instances on one machine with `--profile`, isolated across all three XDG roots.

### Known limits

Session handoffs, verification evidence and claims are specified and not built — as are
attachments, calendar feeds, recurring tasks, a `GET /v1/changes` feed, and manual reordering.
There is no web UI.

Two of those are *refused out loud* rather than merely absent, which is worth telling apart:
the capture grammar recognises `every monday` well enough to leave it in your title and say it
did nothing with it, and a calendar credential presented to the API is turned down by name.
The rest are simply not there yet.
