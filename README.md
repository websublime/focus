# Focus

A Rust engine for AI-DLC (AI-Driven Development Life Cycle), targeting Claude
Code, Cursor and GitHub Copilot.

AI-DLC turns a coding assistant into a structured delivery workflow: stages
grouped into phases, selected by scopes, with human approval gates and an audit
trail. Focus started as a port of
[awslabs/aidlc-workflows](https://github.com/awslabs/aidlc-workflows) (TypeScript
on Bun) and is now a fork of it, frozen at the commit named in
`fixtures/upstream/PIN`: that commit is the reference every behaviour here is
checked against, and upstream's later changes are not followed. Everything in
a Focus project carries Focus's name: the command, the `FOCUS_*` variables, the
`focus/` workspace directory, the `focus-<name>.md` files. Upstream says `aidlc`
in each of those places, so a project set up for upstream is not a Focus
project.

**Status: the stage graph, the audit ledger, the state of a workflow, the
guards and the harness hooks are ported (milestones M0 to M4); the
orchestrator is not.** Compiling the graph, including plugin selection and
composed scopes, and every `graph` verb are held to parity with the reference.
So are the ledger (the format, the shards, the `audit` command: append, notes,
history), the settings files, the Markdown reader, the runtime graph a
workflow's ledger compiles to, the state file and its transitions, gates and
jumps, the creation of a piece of work, and the hooks a host runs at each
event of a conversation: the observers, the session start, the person's turn
and the four checks before a tool call. What those checks read off the
engine's last step (its directive, an approval and its receipts) belongs to
the orchestrator, and is refused by name until it is written. Of the
orchestrator's milestone (M5) the first slices are in: the identity of a
project's source, the baseline a row that opens work on it carries, and the
questions the agent asks and the person's replies, recorded and read back
(`log decision`, `log answer`, `log answers`). The plan for
the rest, module by module, is in
[`docs/plano-de-migracao.md`](docs/plano-de-migracao.md) (Portuguese).

## What works

```sh
cargo build --release
cd some/project/with/a/harness/installed

focus engine graph compile            # recompile in place, under the workspace lock
focus engine graph compile --check    # fail when the compiled files are out of date
focus engine graph scope bugfix       # the stages a scope executes
focus engine graph validate-scope feature
focus engine graph validate-grid --proposal plan.json --custom
focus engine graph ars --iae 0.3 --csu 0.75 --ve 0.2 --r 0.55 --ua 0.4
focus engine graph export             # graph, scopes, artifacts and agents as JSON

focus engine audit append ERROR_LOGGED --field Stage=code-generation --field "Note=what happened"
focus engine audit append-raw "A decision" "why we chose it"
focus engine audit history --stage code-generation --limit 20

focus engine runtime compile          # write the active record's runtime-graph.json
focus engine runtime read code-generation
focus engine runtime summary          # stages, diaries, sensors, learnings, duration

focus engine state get "Current Stage" # one field of the active record's state file
focus engine state count completed
FOCUS_ALLOW_DIRECT_STATE_TRANSITIONS=1 focus engine state set Scope=bugfix Completed=+1
focus engine state resume              # where the work stands, as JSON
focus engine state lookup next-stage intent-capture feature   # ask the stage graph and the scopes
focus engine state reuse-artifact intent-capture --decision keep --artifacts intent-statement.md   # what becomes of what a stage already has
focus engine state set-construction-checkpoints disabled   # how Construction runs: the person's to set once it has begun
focus engine state unit complete --stage functional-design --unit auth   # a unit's work for a stage is done: a receipt with evidence
focus engine state skip nfr-design --unit auth --reason "a library has none"   # a stage's step that does not apply to one unit
focus engine state advance intent-capture       # close a stage, open the next in-scope one
focus engine state skip market-research --route --reason "no market to research"
focus engine state complete-workflow feedback-optimization --reason "done"
focus engine state gate-start intent-capture    # put a stage to the person for approval
focus engine state approve intent-capture --user-input "Approve"
focus engine state reject intent-capture --feedback "the title is wrong"
focus engine state park                       # stop the work where it is; unpark takes it up
focus engine jump resolve --stage feasibility # where a jump would land
focus engine jump execute --target intent-capture --direction backward
focus engine jump reopen --target functional-design --units auth   # start a per-unit stage again for one unit alone
focus engine jump execute --target code-generation --direction forward --units auth --stages functional-design   # move one unit on
focus engine log decision --stage intent-capture --decision "Which database?" --options "Postgres,SQLite"
focus engine log answer --stage intent-capture --details "Postgres"   # the person's reply, as the agent read it
focus engine log answer --stage intent-capture --details-file .focus-engine/answer-text/answer.txt   # the same, from a file read once and removed
focus engine log answers --stage intent-capture   # the stage's questions, with the answers they have
focus engine log decision --stage intent-capture --decision "Does this all look correct?" --options "Looks correct,Request changes" \
  --checkpoint summary-confirmation --questions-file <the stage's questions file>   # the stage's summary, bound to what the person reads
focus engine log answer --stage intent-capture --details "Looks correct" \
  --checkpoint summary-confirmation --questions-file <the stage's questions file>   # their choice: it authorizes the stage's outputs
focus engine log link --stage reverse-engineering --link focus-developer-agent \
  --artifact <record>/inception/reverse-engineering/developer-scan.md   # a link of a pipeline stage returned, with the file it hands on

focus engine review-brief context --stage intent-capture   # the findings the stage's reviews stand at, for the next reviewer
focus engine review-brief review --stage intent-capture --why first   # what the person reads at the gate, kept as printed
focus engine review-brief summary --stage intent-capture --questions-file <record>/ideation/intent-capture/intent-capture-questions.md

focus engine utility detect --json     # project type, languages, frameworks, build system
focus engine utility intent-create --scope feature --arguments "Add login" --label "add login"
focus engine utility now
focus engine utility status            # the workflow as a person reads it

echo '{"session_id":"s1","reason":"exit"}' | focus engine hook session-end   # a harness hook, on the host's payload
```

`focus engine graph --help`, `focus engine audit --help`,
`focus engine runtime --help`, `focus engine state --help`, `focus engine jump
--help`, `focus engine log --help`, `focus engine review-brief --help`,
`focus engine utility --help` and `focus engine hook --help` list every
verb and flag. The `audit` command is
the diagnostic way into the ledger: events that carry authority (a gate
approval, a person's turn, a unit's completion) are written only by the
engine's own tools and hooks, and are refused there. The `runtime` command
reads the ledger back as a graph of what the workflow has done; the
`rebuild-stage-graph` hook compiles it after every event that moves a
workflow, and it can be run by hand. The `state` command reads and writes the state file as data, and moves
a workflow through its stages (`advance`, `finalize`, `complete-workflow`,
`skip`; `resume` reads where it stands) and through its approval gates
(`gate-start` puts a stage to the person, `approve` and `reject` record their
decision, `revise` puts it to them again): each transition passes the
admission chain first (the workflow is not archived, the stage's declared
artifacts exist, a code-producing stage left source work, the evidence the
stage owes is there) and writes its ledger rows before the state file. A gate
decision is the person's: it needs their turn on the ledger since the gate was
shown, and an input that names the agent as its author is refused for the
agent, with the guidance upstream prints beside the sentence. `park` stops the
work where it is and records whose stop it was; the `jump` command moves it to
another stage, skipping or resetting what lies between, or moves only the
units it names through the stages that run for each unit. A write that is not
the orchestrator's passes the state-transition fence first. The
`utility` command is the workflow from outside: `intent-create` starts a piece
of work (its record, its ledger's first rows, its state file built from the
scope's plan, its registry row), `detect` is the scan that classifies the
project for it, and `status` reads the workflow as a person does: where it
stands, who is on it, its settings, its progress, and a finished stage whose
inputs moved since (the validity receipts against the tree).

The project is, in
order: `--project-dir`; `FOCUS_PROJECT_DIR`; the directory the host names
(`CLAUDE_PROJECT_DIR`, which Claude Code sets for hooks); the nearest directory
at or above the current one with a harness installed. The harness is
`--harness`, or `FOCUS_HARNESS`, or the only one installed there.

To compile outside an installed project, from the authored Markdown:

```sh
focus engine graph compile --harness claude --core fixtures/upstream/core --out /tmp/compiled
```

## Layout

| Crate | Owns |
| --- | --- |
| `focus-js` | JavaScript semantics the on-disk formats depend on: whitespace, sort order and collation, `Object.keys` order, `JSON.parse`/`stringify`, number printing and rounding, ECMAScript regex, `Date.parse` for the timestamps the engine writes, and Node's `path` in both flavours for the paths a command names |
| `focus-frontmatter` | The YAML-subset frontmatter readers, ported pattern for pattern |
| `focus-harness` | What differs between Claude Code, Cursor and GitHub Copilot, as data |
| `focus-workspace` | Which project, harness, space and intent record a command acts on (and which conversation, by the process tree), every path in them, the settings of the machine, the project and one clone, atomic writes, the workspace lock, opening a file whose path is not trusted, writing a file of a record through no link, and the scan that tells a new project from existing code |
| `focus-markdown` | The block structure of a Markdown document, line by line, and the lines of it a reader of the engine's files may act on: not what sits in a comment, a code block or an HTML block. And a document as a reader of its rendering takes it for authority: the lines of its own paragraphs with what is bold marked, its headings and its blocks of HTML. And a section of a document taken by its heading, as upstream takes it |
| `focus-graph` | Stage, scope, agent, sensor and rule schemas; the compile; composed scopes; graph queries; plan validation; ARS |
| `focus-audit` | The audit ledger: the event vocabulary, how an entry is validated and written, how entries are read back, the shard each clone writes, appending to it under the lock, and a record's history from all its shards. And what a ledger reads as: the runtime graph of a workflow, its summary, the counts of a stage's diary, and the order units can be built in |
| `focus-state` | The state file of a workflow: its bulleted fields and checkbox lines, read and written as text, and the file on disk |
| `focus-evidence` | What a decision is weighed against. So far the identity of a project's source: the walk that reads a tree into a listing (every path with what it held) and a fingerprint, deciding by name what is not source and reading the commit an embedded git repository is on without running git, the text a snapshot keeps a listing as, and the baseline a row that opens work on the source carries (`Source Baseline`), with its listing kept beside the record. Whether a recorded fingerprint describes the source as it is now, the walks it may have been taken by included. The snapshots read back: the baseline only when its bytes are the ones the row's hash names, the listing kept behind a workspace fingerprint, and the paths that changed since then, as a person is told them. And the summary a person confirms in a stage's questions file: their choice on it, the hash of what they confirmed, and the file's hash as a review's input, which leaves that choice out; and the authorization a confirmation gives the stage's outputs: its id, the attempt of the stage it binds to, and the file a record keeps it in. And the receipts of a pipeline stage's links: the attempt they belong to, the chain they make in order for each repository, and whether the file the first link handed on is still the one its receipt recorded. And what a review request's row binds its review to: the artifacts' fingerprint, the request's id, the source's fingerprints; whether a completion's row answers a request, and the review record it names: the document's form, whether it is the review the row says, and whether a completion carries the verified review its request needs; the record read from the record's folder; and where a review's files go: the attempt's name, the record of a pass, and the slot the reviewer writes into. And what a reviewer wrote, checked before it is recorded: one verdict, its reviewer and its pass in lines a reader of the rendered review sees as such, one section, and no heading of the document's own rank after it; and a review file's `#` and `##` headings made `###`. And the findings a review states: the engine's report of two tables or the six-column table before it, read into rows or into the reason they cannot be read, and the bytes a review record is written as. And the list of findings the engine keeps for a review's scope: a review applied to the list it was shown, a person's decision applied, an id that is never reused. And what that list reads: the decisions a gate row holds, whether a row speaks for a stage and a Unit, and the findings a record lists. And the list as it is shown and kept: to the person at a gate, in the readable copy beside a review's record, to the next reviewer, and as a record stores a finding. And a unit's own source: the path of a claim as its manifest keeps it, the part of a listing its claims cover, and the fingerprint that binds that part to the manifest's bytes; and the manifest itself, read strictly and each claim weighed against its repository as git sees it now (what it ignores, what `HEAD` tracks, what a folder holds) and against where a link leads; and the unit's snapshot, written beside its manifest in the record and in the engine's folder, and read back only when its bytes are the ones the row's hash names. |
| `focus-guards` | Guard Policy, the five fences and the authority behind an action: what the guards decide before anything moves. And what the hooks read before any fence: the shell reader (what a `Bash` command may write, in POSIX shell or PowerShell, and where the shell may be when it writes), runtime integrity (whether a tool call touches a runtime record, the audit trail, an installed enforcement file or a hook, directly or through a script), the engine's own invocations as a hook reads them off a command (the transition tools that recompile the runtime graph, one literal call of the orchestrator), the dispatched reviewer's read scope, the state transitions a command calls directly or through a wrapper, a nested shell or the dispatcher (what a conductor may not call and what a delegated agent may not run), and what a tool call would change while a plan waits for its approval (the files it names as written to, whether a command could change something the reader cannot see, what the wait admits, and where a write target lies) |
| `focus-intent` | Creating a piece of work: the record's name and id, the plan it runs, the state file built from it, the registry row and the cursors |
| `focus-hooks` | The bodies of the harness hooks (`focus engine hook <name>`): which workflow a hook fires in and whether this conversation has joined it, the heartbeat and the drops each hook leaves, and the observers: the compaction breadcrumb, a session's end, a subagent's completion, the task list and the IDE mirror moving the stage, a write into the record as its artifact, the runtime graph recompiled after a transition and a creation binding the session that made it; the session start: the conversation bound to its record and stamped, the process map, the active-memory copy kept for the harness's includes and handed to the chat, the rules the chat holds, the rebind offer, the switched-off checks said once, and the context the model is handed; the person's turn (the `HUMAN_TURN` row, what a gate later reads of it, and their reply kept for the protected question the chat asked); and the guards: the review freeze (a document a terminal review covers is held, unit by unit at a stage that runs for each unit, with the way on in the refusal and its recovery question left for the next step), the reviewer's read scope, the state-transition fence and the Plan Approval guard, each refusing with the host's own deny decision or standing aside with one line and one ledger row, and the one registration (`guard-tool-call`) that runs the four in one process, each for the tools its own row matched |
| `focus-lifecycle` | Moving a piece of work through its stages: the transitions, the gate verbs and the parking of the state command, the jumps, the admission chain each one passes (with the summary confirmation, a pipeline's handoffs and the reviewer's receipt weighed in it, a change the Guard Policy keeps recorded and said once, and the person's own approval going over a review that did not finish), where a stage's artifacts are, the validity receipt a completion leaves, whether the person has acted since a gate opened, and what a gate asks with And the attempt of a stage a review belongs to, read off the ledger: its boundary, for a stage that runs for each unit the units whose bolt is open or merged, and the reviews of the attempt counted: the requests, the passes that wait for a verdict, the recovery spent. And what a review is of: the stage's declared artifacts read as one set, each through one file identity, and fingerprinted; whether a request's fingerprint still describes them; and the view without a review appended to the reviewed file, for requests from when reviews were kept there. And what can still be done with a request that waits for its verdict: dispatched again, completed, or replaced because what it was asked of changed. And whether a stage's outputs descend from a summary confirmation a person gave and that is still the current one. And the review receipts that still stand: the verdict for the stage and for each unit, the ones a later write made stale, the requests that wait and what can be done with each, whether the source is still the one the newest review saw, the baseline the stage started from, and the changes the Guard Policy let through; a unit's verdict bound to the unit's own source weighed against its manifest and the listing its reviewer saw, and a unit's pending request against the source its manifest claims now. And what a guard that refuses offers as the way on: the remedies in the order they are offered (what the workflow can do by itself, the reset of the stage's lifecycle, the fence's own switch), each with what the conductor does, whether it can be done now and whether it needs the person; and the sentence a refusal in prose ends with. And the attempt of a stage as such a guard sees it: the passes used, the one recovery, the review in flight with its exact commands, and whether the summary, the review and the source still cover what is on disk, read once from the readers above. And the series of such a guard's refusals: each one counted in a record of its stage and unit, the boundary that starts the count again, and the question the refusal ends with: the conductor's own work the first time, the person asked after, and where the work stopped when nothing can be done. A guard of `state` or of `log review` that refuses prints that question on the line after its sentence. And what a review request says back: the two commands of a review, the note for the conductor, and the sentences more than one tool ends a refusal with. And the rows that record what the Guard Policy did: a change after an approval that it let through, said once, and a move of the policy itself. And the list of findings a review's scope stands at, replayed from the ledger: each paired review, each decision a gate recorded, a Redo, and a review about to be recorded; and the lists of a whole stage, one for each of its units, which `focus engine review-brief context` prints for the next reviewer and a backward jump names among what it invalidates. And what a gate records of them: an approval accepts the risk of each finding still open, a request for changes says of one it names that it is none or that it is not fixed, and an approval that went over a review that did not finish says so on its row. And what the person reads before deciding: the brief of a review at its gate (what it came to, why it is shown now, what changed since, a unit's recovery naming the files of its source that moved, the findings, what each answer does; a unit's own, while its Construction checkpoint waits for the person, shows only that unit's review and changes), kept as printed beside the review's record so the gate's row names what was shown, and the brief of a summary confirmation. And how Construction runs (the skeleton's stance, the iteration, the checkpoints, the execution, the command that verifies a unit): preferences anyone records before Construction, and the person's to change once it has begun, by asking or by a recorded choice. And the floor of a stage's attempt as the token a unit's receipt carries, which a new boundary of the stage retires, and what the receipts of a stage's units come to: the units done, skipped and open. `state unit complete` records a unit's completion over them: for the unit that is open, once its review is not left waiting and every artifact it owes is on disk. A stage's step that does not apply to one unit is skipped for that unit alone, and the stage itself once no unit owes it; a jump moves named units on by those skips, or starts a per-unit stage again for them alone. A Construction stage is admitted at its gate and when it completes only over its units' approved checkpoints (every unit's, one by one; the skeleton's, with the walking skeleton), and approved by the conductor alone where the checkpoints or the person's grant stand for the person; with Construction autonomous and its checkpoints off the conductor rejects such a gate alone too, unless the stage's review has spent its recovery, which only a person's new choice starts again (a swarm's stage is refused by name). A stage that runs for each unit opens its gate and completes only once each unit of the plan that owes it outputs has a review that stands, unless the stage was skipped for that unit or the person approved over its unfinished review; with no plan, the units whose Bolts merged owe one. A stage that writes source code is admitted only while the source is the one the newest review saw (or what moved since is covered by the units' own reviews), and completes only when every path that changed since it started is one a reviewed unit claims or the engine's own; under a Guard Policy that accepts changes, what changed outside the units is kept and said once. A unit's Construction checkpoint as `focus engine bolt checkpoint` reads it: the evidence of each per-unit stage the walk runs (its outputs, its completion, its review bound to the unit's source), the fingerprint over that evidence, whether a verification proves it and whether the person approved it, and the review it waits for. `focus engine bolt checkpoint --action verify` runs the command the person authorized against the unit's work, keeps its proof beside the record, runs a check that changed the unit's files once more, and records the verification and the changes the Guard Policy accepted. `--action ask` puts the verified checkpoint to the person as a protected question, one per chat, whose reply the human-turn hook keeps verbatim (in another chat too, while nothing has answered it), with the words they typed while the unit's review ran; `--action approve` and `--action reject` record their decision only against their reply to that question, with their words beside it, and spend it. |
| `focus-log` | The interactions of a piece of work written to its ledger (`focus engine log`). So far the questions the agent asks: what is refused before a question is recorded (a value that reached the engine in pieces, the person's confirmation claimed by the question itself), the row, the proof of the message that already answered it; the person's reply to a question, which needs a message of theirs that has answered nothing yet, with its text in a file the engine reads once and removes when a shell would mangle it; a choice the person left to the agent, recorded with the words that left it; a question and an answer about one unit of work, which carry the unit and answer that unit's question; the questions of a stage read back with the answers they have; and the question of a stage's summary, recorded with its checkpoint and bound to the stage's questions file, with a question or an answer that is plainly the summary and does not say so refused with the commands that count; and the person's choice at the summary, which needs the question recorded and a new reply of theirs, and writes the stage's authorization before its receipt; and a link of a pipeline stage that returned, recorded in the chain's order and once an attempt, the developer's scan bound to the file it hands on; and the request of a review of a stage's output: the next pass of the attempt, within the passes the stage's review class allows, bound to the artifacts and the source it is asked of, dispatched again once, replaced when it can never finish, and with one recovery pass when a later write made a review stale; the same request for one unit of a stage that runs for each unit, admitted for a live unit of the plan that owes outputs of its kind and was not skipped, and bound to the source the unit's manifest claims as well; and its verdict, a unit's too (read from the unit's slot, joined to the unit's findings, and bound to the unit's source as its request was): the review read out of the file the request opened (which the command may name, and never replace), or out of the section an older release's reviewer appended to the artifact, or none at all for a request already retried that closes as not ready; checked against what the command says, its findings joined to the stage's list, and written as the review's record, the row that names it and a copy a person can read. |
| `focus-cli` | The `focus` binary (the package is named `focus`) |

`fixtures/upstream/` holds the reference's Markdown, its compiled output and an
installed project tree, all at the pinned commit and all under Focus's names.
`fixtures/oracle/` and `fixtures/recorded/` hold inputs with what the reference
did for each.

## How parity is checked

Nothing here is ported by reading alone. The reference engine runs locally, so
the same inputs go through both engines and the results are compared as text.

The two engines differ in one word. `tools/oracle/names.py` is the map between
them (`aidlc` to `focus`, a plain substitution): the reference is always asked
in its own vocabulary, and its trees, questions and answers are translated
before they reach Focus or `fixtures/`. Focus's own output is never translated,
so a name left unchanged shows up as a difference.

- **Oracle corpus** (`fixtures/oracle/`): generated inputs for individual
  functions, with the reference's answers. One file of cases and one of
  answers for each kind of case (`cases/<kind>.ndjson`,
  `expected/<kind>.ndjson`); a crate replays the kinds it answers.
- **Recorded differential** (`fixtures/recorded/`): whole commands run against
  edited project trees, with the reference's exit code, output and written
  files.
- **Goldens** (`fixtures/upstream/golden/`): the compiled files the reference's
  packager produced.

One kind of answer is judged instead of compared. The reference has no
Markdown parser that reports source positions, so it works a document's
structure out by rendering it with probe words in it; Focus reads the
structure from a parser. On documents people write the two agree line for
line, and the corpus holds Focus to that. Where they differ, two other parsers
(`tools/oracle/referee/`: micromark, and commonmark.js as a second opinion)
are the judge: a line Focus reads otherwise than the reference, or that the
reference did not place at all, must be one the referee reads as Focus does. `tools/oracle/markdown_rule.py` is the rule, and
`differential.py --markdown N` applies it live to documents written with no
care for the syntax.

The reference's regular expressions are ported as written and run on an
ECMAScript engine (`regress`). That engine ignores case otherwise than
JavaScript for a few characters (it takes long `ſ` for `s`); `focus-js`
corrects it, and refuses a pattern the correction would not cover. The corpus
holds it to that with every character that has a case as a pattern, and with
the reference's own case-insensitive patterns (`tools/oracle/patterns.ts`).

`cargo test` replays all three. It needs neither Bun nor a checkout of the
reference. To regenerate them, and to run both engines live side by side:

```sh
git clone https://github.com/awslabs/aidlc-workflows ../aidlc-workflows
git -C ../aidlc-workflows checkout "$(sed -n 's/^commit: //p' fixtures/upstream/PIN)"
tools/oracle/refresh.sh ../aidlc-workflows                                  # needs bun
python3 tools/oracle/differential.py ../aidlc-workflows --fuzz 600          # live, with random cases
python3 tools/oracle/differential.py ../aidlc-workflows --markdown 2500     # live, hostile Markdown
```

Where Focus differs from the reference on purpose, the migration plan lists it
(sections 10 and 13). A difference in what a command does to the same project has a
test marked "Deliberate deviation" that says why, and the differential lists it
by name with its reason. Differences of surface (Focus's own lock, its
environment variables, refusing unknown flags) are covered by the CLI tests
without that mark.

## Platforms and releases

Focus builds for Linux, macOS and Windows. CI (`.github/workflows/ci.yml`) runs
the lints and the tests on all three; the recorded differential replays on
Linux and macOS only.

Releases are packaged by [cargo-dist](https://opensource.axo.dev/cargo-dist/)
(`dist-workspace.toml`): archives for five targets plus shell and PowerShell
installers, built by `.github/workflows/release.yml` when a version tag is
pushed to [websublime/focus](https://github.com/websublime/focus). On a pull
request the same workflow only checks that a release could be planned.

## Contributing

The repository follows GitHub Flow: `main` is always green, every change is a
short-lived branch and a pull request, and a pull request merges only with CI
passing on Linux, macOS and Windows. `CLAUDE.md` lists the rules a change has
to keep.

## License

MIT, copyright Websublime; see `LICENSE`. The reference is MIT-0, which places
no conditions on derived work. `fixtures/upstream/` is derived from it under
that license (`fixtures/upstream/LICENSE`).
