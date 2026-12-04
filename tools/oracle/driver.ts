// Oracle driver: answer cases with upstream's own code.
//
//   bun tools/oracle/driver.ts <upstream checkout> <cases.ndjson>  > expected.ndjson
//
// Each input line is one case; each output line is {"id", "out"} in the shape
// `focus dev oracle` prints for the same case (the `oracle` module of the crate
// that owns the kind). The two outputs are compared as text, so key order is
// part of the answer.
import {
  appendFileSync, chmodSync, existsSync, linkSync, lstatSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, realpathSync, renameSync, rmSync, statSync, symlinkSync,
  utimesSync, writeFileSync,
} from "node:fs";
import { createHash } from "node:crypto";
import { tmpdir } from "node:os";
import { dirname, join, relative, resolve, sep } from "node:path";
import { referee, second } from "./referee/referee.ts";

const [upstream, casesPath] = process.argv.slice(2);
if (!upstream || !casesPath) {
  console.error("usage: bun driver.ts <upstream checkout> <cases.ndjson>");
  process.exit(2);
}
const tool = (name: string) => resolve(upstream, "core", "tools", name);
const lib = await import(tool("aidlc-lib.ts"));
const stageSchema = await import(tool("aidlc-stage-schema.ts"));
const sensorSchema = await import(tool("aidlc-sensor-schema.ts"));
const ruleSchema = await import(tool("aidlc-rule-schema.ts"));
const graph = await import(tool("aidlc-graph.ts"));
const audit = await import(tool("aidlc-audit.ts"));
const settings = await import(tool("aidlc-settings.ts"));
const freeze = await import(resolve(upstream, "core", "hooks", "review-freeze-command.ts"));
const integrity = await import(resolve(upstream, "core", "hooks", "runtime-integrity.ts"));
const reviewerScope = await import(resolve(upstream, "core", "hooks", "aidlc-reviewer-scope.ts"));
const stateGuard = await import(resolve(upstream, "core", "hooks", "aidlc-state-transition-guard.ts"));
const planGuard = await import(resolve(upstream, "core", "hooks", "aidlc-plan-approval-guard.ts"));
// The Plan Approval guard's readers of a command are private to the hook.
// They are asked through a copy of the hook's own source with an export list
// appended: the functions are upstream's, unmodified. The copy sits beside
// the original, where its relative imports resolve, for as long as this
// process runs.
const PLAN_GUARD_PRIVATE = [
  "everyHelperMayRun", "isPlanApprovalPrerequisite", "engineDirectedWhilePlanWaits", "intentRepoChangeAdmitted",
  "isReadOnlyDiagnostic", "isReadOnlyToolDiagnostic", "plainPowerShell", "powerShellReading", "shellUsesDynamicEvaluation",
  "mutationIntent", "codeGenerationGateHeld", "lastStepAdmitsPersonsMoves", "isOutsideProject", "isStageRecordOutput",
  "isAnswerTextTarget", "isStageDiaryTarget", "isComposerProposalTarget",
];
const planGuardShim = resolve(upstream, "core", "hooks", "aidlc-plan-approval-guard.focus-oracle.ts");
writeFileSync(
  planGuardShim,
  `${readFileSync(resolve(upstream, "core", "hooks", "aidlc-plan-approval-guard.ts"), "utf-8")}\nexport { ${PLAN_GUARD_PRIVATE.join(", ")} };\n`,
);
process.on("exit", () => rmSync(planGuardShim, { force: true }));
const planGuardPrivate = await import(planGuardShim);
// The source walk is private to the library. It is asked the same way: a
// copy of the library's own source with an export list appended.
const libShim = tool("aidlc-lib.focus-oracle.ts");
// (`rawFingerprintForm` and `lastWorkspaceSourceFailure` are asked of the copy too: what a walk remembers is the
// module's own.)
writeFileSync(libShim, `${readFileSync(tool("aidlc-lib.ts"), "utf-8")}\nexport { serializeUnitSourceListing, walkWorkspaceSource, gateStagesFromBlock, splitMarkdownRow, auditBlockFieldNamesOnce, latestMainWorkflowStageRunFloorFromRows, stageStartsUnderStageFlooring, stageStartsUnderUnitFlooring };\n`);
process.on("exit", () => rmSync(libShim, { force: true }));
const libPrivate = await import(libShim);
// The log tool's own reader of a review file's headings is asked the same way.
const logShim = tool("aidlc-log.focus-oracle.ts");
writeFileSync(logShim, `${readFileSync(tool("aidlc-log.ts"), "utf-8")}\nexport { demoteReviewHeadings, derivedRecordFinding };\n`);
process.on("exit", () => rmSync(logShim, { force: true }));
const logPrivate = await import(logShim);
// The functions over the list of findings the engine keeps are private to the review brief, and asked of its copy.
const BRIEF_PRIVATE = [
  "nextFindingId", "canonicalSeverity", "findingSeverityRank", "reviewerNote", "applyPriorReport", "applyReviewBody", "legacyRecordList",
  "applyDisposition", "withoutRoundMarks", "parseDispositionField", "gateAppliesToScope", "redoAppliesToScope", "pathUnit", "reviewFindingsText",
  "markdownCell", "shortCell", "whereText",
];
const briefShim = tool("aidlc-review-brief.focus-oracle.ts");
writeFileSync(briefShim, `${readFileSync(tool("aidlc-review-brief.ts"), "utf-8")}\nexport { ${BRIEF_PRIVATE.join(", ")} };\n`);
process.on("exit", () => rmSync(briefShim, { force: true }));
const briefPrivate = await import(briefShim);
// A finding of the list with its keys in one order: the order upstream's object has them in is the history of what
// was done to it, and no reader of the list goes by it.
const FINDING_KEYS = [
  "artifact", "unit", "id", "severity", "location", "finding", "requiredAction", "status", "fingerprint", "decidedAtSeverity", "reviewerNote",
  "notRechecked", "resolvedByReviewer", "resolvedInReview", "earlierDecision", "reopenedReason", "relatedFindingId", "introducedInReview",
  "reviewRecord",
];
function listedFinding(finding: any): Record<string, unknown> {
  const stray = Object.keys(finding).filter((key) => !FINDING_KEYS.includes(key));
  if (stray.length > 0) throw new Error(`a finding holds ${stray.join(", ")}`);
  return Object.fromEntries(FINDING_KEYS.filter((key) => finding[key] !== undefined).map((key) => [key, finding[key]]));
}
// A project of a case's own, under a scratch root: `files`, `hex` (bytes), `dirs`, `links` and `hard` under the
// space's folder, `source` beside the engine's folder, and `state` as the record's state file.
function layProject(c: any): string {
  const root = mkdtempSync(join(tmpdir(), "focus-oracle-snapshot-"));
  const space = join(root, "aidlc", "spaces", "default");
  mkdirSync(space, { recursive: true });
  for (const rel of (c.dirs ?? []) as string[]) mkdirSync(join(space, rel), { recursive: true });
  for (const [rel, text] of Object.entries(c.files as Record<string, string>)) {
    mkdirSync(dirname(join(space, rel)), { recursive: true });
    writeFileSync(join(space, rel), text);
  }
  for (const [rel, bytes] of Object.entries((c.hex ?? {}) as Record<string, string>)) {
    mkdirSync(dirname(join(space, rel)), { recursive: true });
    writeFileSync(join(space, rel), Buffer.from(bytes, "hex"));
  }
  // The project's own source, beside the engine's folder.
  for (const [rel, text] of Object.entries((c.source ?? {}) as Record<string, string>)) {
    mkdirSync(dirname(join(root, rel)), { recursive: true });
    writeFileSync(join(root, rel), text);
  }
  if (c.state !== null) {
    mkdirSync(join(space, "intents", "rec-1a2b3c4d"), { recursive: true });
    writeFileSync(join(space, "intents", "rec-1a2b3c4d", "aidlc-state.md"), c.state);
  }
  for (const [rel, target] of Object.entries((c.links ?? {}) as Record<string, string>)) {
    mkdirSync(dirname(join(space, rel)), { recursive: true });
    symlinkSync(join(space, target), join(space, rel));
  }
  for (const [rel, target] of Object.entries((c.hard ?? {}) as Record<string, string>)) {
    mkdirSync(dirname(join(space, rel)), { recursive: true });
    linkSync(join(space, target), join(space, rel));
  }
  return root;
}

// The project of a `unit_manifest` case, laid out the same way by `focus-lifecycle`'s oracle.
function layManifestProject(root: string, c: any): void {
  const write = (rel: string, text: string | null) => {
    const path = join(root, rel);
    if (text === null) mkdirSync(path, { recursive: true });
    else {
      mkdirSync(dirname(path), { recursive: true });
      writeFileSync(path, text);
    }
  };
  for (const [rel, text] of Object.entries(c.files as Record<string, string | null>)) write(rel, text);
  for (const [rel, target] of (c.links ?? []) as [string, string][]) {
    mkdirSync(dirname(join(root, rel)), { recursive: true });
    symlinkSync(target.split("{P}").join(root), join(root, rel));
  }
  for (const step of (c.git ?? []) as { dir: string; add?: string[]; drop_tree?: boolean }[]) {
    const dir = join(root, step.dir);
    const run = (...args: string[]) => {
      const ran = Bun.spawnSync(["git", "-C", dir, ...args], { stdout: "ignore", stderr: "ignore" });
      if (ran.exitCode !== 0) throw new Error(`git ${args.join(" ")} failed in ${step.dir || "."}`);
    };
    run("init", "-q");
    run("config", "user.email", "oracle@example.invalid");
    run("config", "user.name", "oracle");
    run("config", "commit.gpgsign", "false");
    run("config", "core.excludesFile", join(root, ".no-global-excludes"));
    if (step.add === undefined) run("add", "-A");
    else if (step.add.length > 0) run("add", "-f", "--", ...step.add);
    run("commit", "-q", "--allow-empty", "-m", "oracle");
    // A repository whose HEAD names a commit git can no longer list: its root tree's object removed.
    if (step.drop_tree) {
      const tree = Bun.spawnSync(["git", "-C", dir, "rev-parse", "HEAD^{tree}"]).stdout.toString().trim();
      rmSync(join(dir, ".git", "objects", tree.slice(0, 2), tree.slice(2)), { force: true });
    }
  }
  for (const rel of (c.remove ?? []) as string[]) rmSync(join(root, rel), { recursive: true, force: true });
  for (const [rel, text] of Object.entries((c.later ?? {}) as Record<string, string | null>)) write(rel, text);
}

// What the host says of a failure is its own: both sides cut it out of the reason.
const MANIFEST_HOST_MARKERS = ["source-manifest.json (", "is not valid JSON (", "cannot be read (", "cannot be resolved (", "repository root ("];
function manifestReason(root: string, reason: string): string {
  let said = reason.split(root).join("{P}");
  // A link that leaves the project resolves into the scratch folder that holds
  // it, which differs between hosts: it is named {T}, as the root is {P}.
  const parent = dirname(root);
  if (parent.length > 1) said = said.split(parent).join("{T}");
  for (const marker of MANIFEST_HOST_MARKERS) {
    const at = said.indexOf(marker);
    if (at === -1) continue;
    const start = at + marker.length;
    let end = said.indexOf("). Source claims", start);
    if (end === -1) end = said.lastIndexOf(")");
    said = `${said.slice(0, start)}<host>${said.slice(end)}`;
    break;
  }
  return said;
}

function manifestAnswer(root: string, read: any, raw: string | undefined, named: boolean): unknown {
  const said = (value: string | null) => (named && value !== null ? "<named>" : value);
  if (!read.ok) return { ok: false, reason: manifestReason(root, read.reason), unrecorded: read.unrecordedRepo ?? null };
  return {
    ok: true,
    writes: read.manifest.writes,
    claims: [...read.claims].sort(),
    prefixes: read.prefixes,
    sha: said(read.rawBytesSha256),
    raw: said(raw ?? null),
  };
}

// What the walk that took the .NET output directories gave for the last source_walk case that was asked.
let earlierOfTheCaseBefore: string | null = null;
const dispatcher = await import(tool("aidlc.ts"));
const guardOperation = await import(tool("aidlc-guard-operation.ts"));
const logTool = await import(tool("aidlc-log.ts"));
const directive = await import(tool("aidlc-directive.ts"));
const posture = await import(tool("aidlc-testing-posture.ts"));
const vocabulary = await import(tool("aidlc-artifact-vocabulary.ts"));
const nodePath = await import("node:path");

// A scratch project for the cases that can only be asked by writing a file.
// A case names it `{P}`; answers name it the same way, so they do not depend
// on where it was.
const scratch = mkdtempSync(join(tmpdir(), "focus-oracle-"));
process.on("exit", () => rmSync(scratch, { recursive: true, force: true }));
let shards = 0;
let trees = 0;

// Text the JSON parser wrote is the runtime's, not the engine's: both sides
// keep the engine's sentence and replace what follows it.
const message = (err: unknown) =>
  (err instanceof Error ? err.message : String(err)).replace(
    /(has an unparseable grid fence: ).*/s,
    "$1<runtime>",
  );

function writtenListing(listing: Map<string, string>): unknown {
  try {
    return { text: lib.serializeSourceListing(listing) };
  } catch (err) {
    return { error: (err as Error).message };
  }
}

// The refusal the evaluator gives for a case, with each command in its native form (see `guard_refusal`). The
// environment the evaluator reads is the caller's to set.
function guardRefusalNative(c: any, code: string, attempt: unknown): any {
  const got = lib.evaluateGuardRefusal({
    code,
    blockedAction: c.blocked,
    stage: c.stage,
    ...(c.unit === null ? {} : { unit: c.unit }),
    ...(c.project === null ? {} : { projectDir: c.project }),
    stateContent: c.state,
    invariant: c.invariant,
    userMessage: c.message,
    attempt,
    humanAuthority: { freshTurn: false, unattended: c.unattended },
    ...(c.fence === null ? {} : { fence: c.fence }),
    ...(c.fence_switch === null ? {} : { fenceSwitch: c.fence_switch }),
    ...(c.isolated === null ? {} : { summary: { stage: { slug: c.stage }, isolated: c.isolated } }),
  });
  const routed = (text: string) => text.replace(/bun \.[A-Za-z0-9_.-]+\/tools\/aidlc-([a-z-]+)\.ts/g, "aidlc engine $1");
  return {
    ...got,
    remedies: got.remedies.map((remedy: any) => {
      if (remedy.operation === undefined) return { ...remedy, action: routed(remedy.action) };
      const native = guardOperation.renderGuardOperation(remedy.operation, { mode: "native", harnessDir: ".claude", shell: "posix" });
      return { ...remedy, action: routed(remedy.action.split(remedy.command).join(native)), command: native };
    }),
  };
}

async function answer(c: Record<string, any>): Promise<unknown> {
  switch (c.kind) {
    case "stage": {
      let parsed: Record<string, unknown>;
      try {
        parsed = lib.parseStageFrontmatter(c.raw);
      } catch (err) {
        return { error: message(err) };
      }
      const result = stageSchema.validateStageFrontmatter(parsed, c.agents ? { agents: c.agents } : undefined);
      return { parsed, valid: result.valid, errors: result.valid ? [] : result.errors };
    }
    case "sensor": {
      let manifest: Record<string, unknown>;
      try {
        manifest = sensorSchema.parseSensorManifest(c.raw);
      } catch (err) {
        return { error: message(err) };
      }
      // The invocation contract's key set is read by the sensor dispatcher,
      // which focus has not ported; it takes no part in the compile.
      delete manifest.input_schema;
      let invalid: string | null = null;
      try {
        sensorSchema.validateSensorManifest(manifest, "FILE", c.filename_id);
      } catch (err) {
        invalid = message(err);
      }
      return { manifest, invalid };
    }
    case "rule": {
      const frontmatter = ruleSchema.parseRuleFrontmatter(c.raw);
      let invalid: string | null = null;
      try {
        ruleSchema.validateRuleFrontmatter(frontmatter, "FILE");
      } catch (err) {
        invalid = message(err);
      }
      return { frontmatter, invalid };
    }
    case "scalar":
      return { value: lib.scalarField(c.fm, c.key) };
    case "list":
      return { value: lib.listField(c.fm, c.key) };
    case "collate":
      return { sign: Math.sign(c.a.localeCompare(c.b)) };
    case "instant":
      // NaN is `null` in JSON, which is also what focus answers for a text it
      // does not read: the cases hold no text the two would read differently.
      return { ms: (c.texts as string[]).map((text) => Date.parse(text)) };
    case "memory_counts": {
      const counted = lib.parseMemoryHeadings(c.raw);
      return {
        interpretations: counted.interpretations,
        deviations: counted.deviations,
        tradeoffs: counted.tradeoffs,
        open_questions: counted.open_questions,
        total: counted.total,
      };
    }
    case "bolt_dag":
      return lib.parseBoltDag(c.body);
    case "source_listing_parse": {
      const sha = lib.sourceListingSha256(c.text);
      let parsed;
      try {
        parsed = lib.parseSourceListing(c.text);
      } catch (err) {
        return { error: (err as Error).message, sha };
      }
      if (parsed === null) return { listing: null, sha };
      return { listing: writtenListing(parsed), size: parsed.size, sha };
    }
    case "source_listing": {
      const before = new Map<string, string>(c.before);
      const after = new Map<string, string>(c.after);
      return {
        before: writtenListing(before),
        after: writtenListing(after),
        changed: lib.sourceListingChangedPaths(before, after),
        keys: lib.renderSourcePathKeys([...before.keys(), ...after.keys()]),
      };
    }
    case "source_walk": {
      // A project under a scratch root: files (null a directory), files
      // given as hex, executables, links and named pipes. The walk is asked
      // for the project as one repository or as a roof over the named ones.
      const root = `/tmp/oracle-${c.id}`;
      rmSync(root, { recursive: true, force: true });
      mkdirSync(root, { recursive: true });
      // A path of the case names the registry file as `{R}`, and so do the
      // answers: the file's own row is then the same row under either name.
      const registry = ".aidlc-source-paths.json";
      const written = (rel: string) => rel.split("{R}").join(registry);
      const shown = (text: string) => text.split(registry).join("{R}");
      const place = (rel: string) => {
        const path = join(root, written(rel));
        mkdirSync(dirname(path), { recursive: true });
        return path;
      };
      for (const [rel, text] of Object.entries(c.files as Record<string, string | null>)) {
        if (text === null) mkdirSync(join(root, written(rel)), { recursive: true });
        else {
          writeFileSync(place(rel), text);
          chmodSync(join(root, written(rel)), 0o644);
        }
      }
      for (const [rel, hex] of Object.entries(c.hex as Record<string, string>)) {
        writeFileSync(place(rel), Buffer.from(hex, "hex"));
        chmodSync(join(root, written(rel)), 0o644);
      }
      for (const rel of c.exec as string[]) chmodSync(join(root, written(rel)), 0o755);
      for (const [rel, target] of c.links as Array<[string, string]>) symlinkSync(target, place(rel));
      for (const rel of c.fifos as string[]) Bun.spawnSync(["mkfifo", "-m", "644", place(rel)]);
      const set = Object.entries(c.env as Record<string, string>);
      for (const [name, value] of set) process.env[name] = value;
      try {
        const walked = libPrivate.walkWorkspaceSource(join(root, c.project), c.repos, c.dotnet);
        if (walked === null) {
          const failure = libPrivate.lastWorkspaceSourceFailure();
          return {
            failure: failure === null ? null : {
              code: failure.code,
              // What the system said is the host's, not the walk's.
              detail: shown(failure.detail.split(": ")[0]),
              path: failure.path === undefined ? null : shown(failure.path),
              repo: failure.repo ?? null,
            },
          };
        }
        // What a recorded value is told of this source, as a decision reads
        // it now: the value itself, what each earlier walk gives for the same
        // files, another value, and none.
        const current = libPrivate.workspaceSourceState(join(root, c.project), undefined, undefined, c.repos);
        let same: boolean[] | null = null;
        if (current !== null) {
          const earlier = libPrivate.walkWorkspaceSource(join(root, c.project), c.repos, false);
          const now = current.fingerprint as string;
          // (The first is this case's own walk, which is the current source's only when it took the same boundary.)
          const recorded = [walked.state.fingerprint, now, libPrivate._legacyWorkspaceSourceFingerprintForTests(now), libPrivate.rawFingerprintForm(now),
            earlier === null ? null : earlier.state.fingerprint, earlier === null ? null : earlier.legacy, "0".repeat(64), null];
          // (And the last is what the walk that took the .NET output directories gave for the case before this
          // one: what a walk leaves for a comparison is kept by the fingerprint, and is this source's or nobody's.)
          same = [...recorded.map((value) => libPrivate.sameWorkspaceSource(value, now)), libPrivate.sameWorkspaceSource(null, null),
            libPrivate.sameWorkspaceSource(now, null), libPrivate.sameWorkspaceSource(earlierOfTheCaseBefore, now)];
          earlierOfTheCaseBefore = earlier === null ? null : earlier.state.fingerprint;
        }
        // A fingerprint is taken over the paths: one that holds the engine's
        // name differs between the engines by construction. The earlier
        // walk's also takes in the files left out by name since, and the
        // engine's settings files are among them.
        const named = [...walked.state.listing.keys()].some((key: string) => /aidlc/i.test(shown(key)));
        const legacyNamed = named ||
          [...Object.keys(c.files), ...Object.keys(c.hex)].some((rel) => /aidlc/i.test(rel.slice(rel.lastIndexOf("/") + 1)));
        // The rows in an order that does not depend on the engine's name
        // (the order a snapshot is written in is the listing cases').
        const neutral = (row: string) => row.replace(/aidlc/gi, "\u0001");
        const rows = shown(libPrivate.serializeSourceListing(walked.state.listing) as string).split("\n").filter((row) => row !== "")
          .sort((a, b) => (neutral(a) < neutral(b) ? -1 : neutral(a) > neutral(b) ? 1 : 0));
        return {
          fingerprint: named ? "<named>" : walked.state.fingerprint,
          legacy: walked.legacy === null ? null : legacyNamed ? "<named>" : walked.legacy,
          // The fingerprint as it was before line endings were read as LF,
          // when this walk read a file whose raw bytes differ from its text.
          raw: ((raw: string | null) => (raw === null ? null : named ? "<named>" : raw))(
            libPrivate.rawFingerprintForm(walked.state.fingerprint),
          ),
          dotnet: walked.dotnetOutputSeen,
          rows,
          same,
        };
      } finally {
        for (const [name] of set) delete process.env[name];
        rmSync(root, { recursive: true, force: true });
      }
    }
    case "progress":
      return {
        checkboxes: lib.parseCheckboxes(c.content),
        suffixes: [...lib.parseStateStageSuffixes(c.content)],
      };
    case "guard_policy": {
      // A project with the case's memory files and scope defaults; the state
      // text is handed in. Every fence is resolved and decided, with the
      // environment the case sets and no markers in the record.
      const root = join(scratch, `tree-${trees++}`);
      const memoryDir = join(root, "aidlc", "spaces", "default", "memory");
      mkdirSync(memoryDir, { recursive: true });
      for (const declared of c.memory as { layer: string; heading: string; value: string }[]) {
        writeFileSync(join(memoryDir, `${declared.layer}.md`), `# ${declared.layer}\n\n${declared.heading}\n\nMode: ${declared.value}\n`);
      }
      const mappingPath = join(root, "scope-mapping.json");
      const mapping: Record<string, { guardPolicy?: string }> = {};
      for (const [name, policy] of Object.entries(c.scopes as Record<string, string | null>)) {
        mapping[name] = policy === null ? {} : { guardPolicy: policy };
      }
      writeFileSync(mappingPath, JSON.stringify(mapping));
      const before: Record<string, string | undefined> = {};
      const names = ["AIDLC_SCOPE_MAPPING", "AIDLC_DISABLE_PLAN_APPROVAL_GUARD", "AIDLC_DISABLE_REVIEW_FREEZE_HOOK",
        "AIDLC_DISABLE_REVIEWER_SCOPE_HOOK", "AIDLC_SKIP_HUMAN_PRESENCE_GUARD", "AIDLC_UNATTENDED"];
      for (const name of names) {
        before[name] = process.env[name];
        delete process.env[name];
      }
      process.env.AIDLC_SCOPE_MAPPING = mappingPath;
      for (const name of c.env as string[]) process.env[name] = "1";
      lib._resetScopeMappingForTests();
      const named = (text: string) => text.replaceAll(root, "{P}");
      try {
        let policy: any;
        try {
          policy = lib.resolveGuardPolicy(root, c.state, { tolerateInvalidState: c.tolerate });
        } catch (err) {
          return { error: named(message(err)) };
        }
        if (policy.memoryStrict) policy.memoryStrict = { ...policy.memoryStrict, path: named(policy.memoryStrict.path) };
        const fences = lib.resolveFences(policy, c.state);
        const decisions = [];
        for (const fence of lib.GUARD_FENCES) {
          const decided = lib.decideFence(root, fence, { stateContent: c.state });
          decisions.push({
            decision: decided.decision,
            authority: { covered: decided.authority.covered, actor: decided.authority.actor, unattended: decided.authority.unattended },
            policy: decided.policy,
            fenceSetting: decided.fenceSetting,
            source: decided.source,
            speaks: lib.guardStandAsideSpeaks(decided),
            line: lib.guardStoodAsideLine(fence, decided.source, "aidlc-state set", true),
          });
        }
        return {
          policy,
          accepts: lib.guardPolicyAcceptsChanges(root, c.state),
          fences: lib.GUARD_FENCES.map((fence: string) => ({
            fence, value: fences[fence].value, source: fences[fence].source,
            label: lib.fenceSourceLabel(fences[fence]), formatted: lib.formatFence(fences[fence]),
          })),
          decisions,
        };
      } finally {
        for (const name of names) {
          if (before[name] === undefined) delete process.env[name];
          else process.env[name] = before[name];
        }
        lib._resetScopeMappingForTests();
        rmSync(root, { recursive: true, force: true });
      }
    }
    case "guards_line": {
      const fences = (c.fences as string[]).map((raw) => lib.parseGuardFence(raw)).filter((fence: string | null) => fence !== null);
      const parsed = lib.parseGuardPolicyStateLine(c.line);
      return {
        parsedGuards: lib.parseGuardsOffLine(c.line),
        parsedPolicy: parsed,
        formattedGuards: lib.formatGuardsOffLine(fences),
        formattedPolicy: parsed ? lib.formatGuardPolicy(parsed.value, parsed.source) : null,
        label: lib.changeControlSourceLabel(c.line),
        guardsOff: lib.setGuardsOffLine(c.content, fences),
        guardsOn: lib.setGuardsOnLine(c.content, fences),
        policyLine: lib.setGuardPolicyLine(c.content, c.line),
      };
    }
    case "heading_key": {
      // A heading given whole answers with its key. One given as the code
      // points of what stands before `after` answers 1 when all of that was
      // taken for decoration, 0 when none was, and with the key otherwise.
      if (c.headings) return { keys: c.headings.map((heading: string) => vocabulary.headingKey(heading)) };
      return {
        stripped: c.emoji.map((points: string) => {
          const whole = String.fromCodePoint(...points.split(" ").map((point) => parseInt(point, 16))) + c.after;
          const key = vocabulary.headingKey(whole);
          return key === c.after.trim() ? 1 : key === whole.trim() ? 0 : key;
        }),
      };
    }
    case "summary": {
      const out: Record<string, unknown> = { answer: lib.summaryConfirmationAnswer(c.content) };
      try {
        out.hash = lib.summaryConfirmationContentHash(c.content);
      } catch (err) {
        out.error = (err as Error).message;
      }
      return out;
    }
    case "icase":
      // What each pattern matches in the text, case ignored, outside the
      // Unicode modes: the mode nearly all of upstream's patterns are in.
      return {
        found: (c.patterns as string[]).map((pattern) =>
          [...(c.hay as string).matchAll(new RegExp(pattern, "gi"))].map((match) => match[0]),
        ),
      };
    case "num": {
      const x = Number(c.text);
      return {
        string: String(x),
        fixed: Number.isFinite(x) ? x.toFixed(c.digits) : null,
        round: String(Math.round(x)),
        json: JSON.stringify({ x }),
      };
    }
    case "cycles": {
      let topo: unknown;
      try {
        topo = graph.topoSort(c.stages);
      } catch (err) {
        topo = { error: message(err) };
      }
      return { cycles: graph.findCycles(c.stages), topo };
    }
    case "record": {
      let parsed: { name: string; identity: string; stages: Record<string, string> };
      try {
        parsed = graph.parseComposedScopeRecord(c.body, "FILE");
      } catch (err) {
        return { error: message(err) };
      }
      let rendered: unknown;
      try {
        rendered = graph.renderComposedScopeRecord(parsed.identity, parsed.stages);
      } catch (err) {
        rendered = { error: message(err) };
      }
      return { name: parsed.name, identity: parsed.identity, stages: parsed.stages, rendered };
    }
    case "foldback": {
      const records: Record<string, unknown> = {};
      for (const [name, stages] of Object.entries(c.records)) records[name] = { name, identity: "", stages };
      const fold = graph.composedFoldBack(records, c.on_disk, new Set(c.stock), new Set(c.installed));
      return {
        json: fold.json,
        names: [...fold.names],
        recordNames: [...fold.recordNames],
        gridOnlyNames: [...fold.gridOnlyNames],
        merged: JSON.stringify(graph.mergeComposedScopes(c.fresh, fold.json, fold.names)),
      };
    }
    case "settings":
      return graph.validateScopeSettings(c.raw);
    case "guard":
    case "guardwild": {
      // The loop of memoryGuardPolicyDeclarations, on one file's text: the
      // current heading first, then the retired one.
      for (const heading of ["## Guard Policy", "## Change Control"]) {
        const body = lib.memorySectionBody(c.content, heading);
        if (!body.trim()) continue;
        const mode = lib.structuredField(body, "Mode");
        if (mode === null) continue;
        return { heading, mode };
      }
      return { heading: null, mode: null };
    }
    case "audit_entry": {
      // Rendering is not exported; appending to a shard of our own is the way
      // in. The first block's timestamp is the only thing that varies.
      const fields: Record<string, string> = {};
      for (const [key, value] of c.fields) fields[key] = value.replaceAll("{P}", scratch);
      const shard = join(scratch, `shard-${shards++}.md`);
      try {
        audit.appendAuditEntryAtPathUnlocked(c.eventType, fields, scratch, shard);
      } catch (err) {
        return { error: message(err).replaceAll(scratch, "{P}") };
      }
      const written = readFileSync(shard, "utf-8").replace(/^\*\*Timestamp\*\*: \S+$/m, "**Timestamp**: <ts>");
      return { shard: written.replaceAll(scratch, "{P}") };
    }
    case "selection": {
      // A project built from the case's files; answers name paths relative to it.
      const root = join(scratch, `tree-${trees++}`);
      mkdirSync(root, { recursive: true });
      for (const [rel, text] of Object.entries(c.files as Record<string, string>)) {
        mkdirSync(dirname(join(root, rel)), { recursive: true });
        writeFileSync(join(root, rel), text);
      }
      const selector = c.selector ?? {};
      const before = [process.env.AIDLC_SESSION_OVERRIDE, process.env.AIDLC_SESSION_OVERRIDE_SOURCE];
      if (c.override) {
        process.env.AIDLC_SESSION_OVERRIDE = c.override.id;
        if (c.override.payload) process.env.AIDLC_SESSION_OVERRIDE_SOURCE = "payload";
      }
      const inTree = (path: string | null) => (path === null ? null : relative(root, path).split(sep).join("/"));
      try {
        const chosen = lib.resolveWorkflowSelection(root, selector);
        const out: Record<string, unknown> = {
          space: chosen.space,
          intent: chosen.intent,
          sessionId: chosen.sessionId,
          binding: chosen.binding,
        };
        // The path helpers take no session, so they are asked only when the case names none.
        if (selector.sessionId === undefined) {
          out.recordDir = inTree(lib.recordDir(root, selector.intent, selector.space));
          out.relativeRecordDir = lib.relativeRecordDir(root, selector.intent, selector.space);
        }
        out.intents = lib.listIntentDirs(root, chosen.space);
        return out;
      } catch (err) {
        // A registry row the untyped read trips over fails with the runtime's words.
        return { error: err instanceof TypeError ? "<runtime>" : message(err).replaceAll(root, "{P}") };
      } finally {
        for (const [index, name] of ["AIDLC_SESSION_OVERRIDE", "AIDLC_SESSION_OVERRIDE_SOURCE"].entries()) {
          if (before[index] === undefined) delete process.env[name];
          else process.env[name] = before[index];
        }
        rmSync(root, { recursive: true, force: true });
      }
    }
    case "shard_read": {
      const skip = lib.copiedAuditBlocks(c.shards, () => c.own);
      const events: unknown[] = [];
      const notes: unknown[] = [];
      c.shards.forEach((shard: { shard: string; content: string }, index: number) => {
        for (const row of lib.parseAuditShardEvents(shard.content, shard.shard, index, skip[index])) {
          events.push({ event: row.event, timestamp: row.timestamp, pos: row.pos, shardIndex: row.shardIndex, block: row.block });
        }
        for (const note of lib.parseAuditShardNotes(shard.content, shard.shard, index, skip[index])) {
          notes.push({ heading: note.heading, text: note.text, timestamp: note.timestamp, pos: note.pos, shardIndex: note.shardIndex });
        }
      });
      return { skip: skip.map((set: Set<number>) => [...set].sort((a, b) => a - b)), events, notes };
    }
    case "ledger": {
      // A project read as a clone reads it. The machine's name and a minted
      // token are not the engine's to decide: `{H}` and `{T}` in the answer,
      // and `{H}` in a case's path or clone file is this machine's name.
      const machine: string = lib.auditShardHostSegment();
      const here = (text: string) => text.replaceAll("{H}", machine);
      for (const rel of Object.keys(c.files)) {
        if (rel.split("/").pop()!.startsWith(`${machine}-`)) {
          throw new Error(`${c.id}: a file is named after this machine (${machine}); the answer could not tell the two apart`);
        }
      }
      const root = join(scratch, `tree-${trees++}`);
      mkdirSync(root, { recursive: true });
      for (const [rel, text] of Object.entries(c.files as Record<string, string>)) {
        mkdirSync(dirname(join(root, here(rel))), { recursive: true });
        writeFileSync(join(root, here(rel)), here(text));
      }
      for (const [rel, seconds] of Object.entries((c.mtimes ?? {}) as Record<string, number>)) {
        utimesSync(join(root, here(rel)), seconds, seconds);
      }
      const selector = c.selector ?? {};
      const asked = JSON.stringify(c.files);
      const cloneId = () => {
        try {
          return readFileSync(join(root, "aidlc", ".aidlc-clone-id"), "utf-8");
        } catch {
          return null;
        }
      };
      try {
        let auditFile: string | undefined;
        if (c.mintFirst) auditFile = lib.auditFilePath(root, selector.intent, selector.space);
        const shards: string[] = lib.auditShards(root, selector.intent, selector.space);
        const unreadable: string[] = [];
        const events = lib.readAuditShardEvents(root, selector.intent, selector.space, unreadable);
        const all: string = lib.readAllAuditShards(root, selector.intent, selector.space);
        const readerLeft = cloneId();
        auditFile ??= lib.auditFilePath(root, selector.intent, selector.space) as string;
        // The shard this clone writes is `<host>-<token>.md`: a token no file
        // of the case holds was minted here.
        const own = auditFile.split(sep).pop()!;
        const token = own.slice(own.lastIndexOf("-") + 1, -".md".length);
        const minted = !asked.includes(token);
        const fileName = (name: string) => {
          let shown = name;
          if (minted && shown.endsWith(`-${token}.md`)) shown = `${shown.slice(0, -`${token}.md`.length)}{T}.md`;
          if (shown.startsWith(`${machine}-`)) shown = `{H}${shown.slice(machine.length)}`;
          return shown;
        };
        const inTree = (path: string) => {
          const parts = relative(root, path).split(sep);
          parts.push(fileName(parts.pop()!));
          return parts.join("/");
        };
        const idFile = (text: string | null) => {
          if (text === null) return null;
          const lines = text.split("\n");
          if (minted && lines[0] === token) lines[0] = "{T}";
          if (lines[1] === machine) lines[1] = "{H}";
          return lines.join("\n");
        };
        return {
          auditFile: inTree(auditFile),
          cloneId: idFile(cloneId()),
          readerLeft: idFile(readerLeft),
          shards: shards.map(inTree),
          unreadable: unreadable.map(inTree),
          events: events.map((row: any) => [inTree(row.shard), row.shardIndex, row.pos, row.event, row.timestamp]),
          all,
        };
      } catch (err) {
        return { error: message(err).replaceAll(root, "{P}") };
      } finally {
        rmSync(root, { recursive: true, force: true });
      }
    }
    case "settings_file":
    case "settings_layers": {
      // The machine's file lives in the install root, which each case gets
      // for itself. `{M}` and `{P}` in an answer are that root and the project.
      const root = join(scratch, `tree-${trees++}`);
      const project = join(root, "project");
      const machine = join(root, "machine");
      mkdirSync(project, { recursive: true });
      mkdirSync(machine, { recursive: true });
      const before = process.env.AIDLC_INSTALL_ROOT;
      process.env.AIDLC_INSTALL_ROOT = machine;
      settings._resetSettingsCacheForTests();
      const named = (text: string) =>
        text
          .replace(/(: invalid JSON: ).*/s, "$1<runtime>")
          .replaceAll(machine, "{M}")
          .replaceAll(project, "{P}");
      try {
        if (c.kind === "settings_file") {
          let parsed: unknown;
          try {
            parsed = JSON.parse(c.raw);
          } catch {
            return { error: "<json>" };
          }
          try {
            return { value: settings.normalizeAidlcSettings(parsed, c.layer, "{F}") };
          } catch (err) {
            return { error: named(message(err)) };
          }
        }
        for (const [rel, text] of Object.entries(c.files as Record<string, string>)) {
          mkdirSync(dirname(join(root, rel)), { recursive: true });
          writeFileSync(join(root, rel), text);
        }
        const out: Record<string, unknown> = {};
        try {
          const resolved = settings.resolveAidlcSettings(project);
          out.value = resolved.value;
          out.sources = resolved.sources;
          out.present = [resolved.files.machine.present, resolved.files.project.present, resolved.files.local.present];
        } catch (err) {
          out.error = named(message(err));
        }
        const flags: Record<string, unknown> = {};
        const switches: Record<string, string> = {};
        const recorded: Record<string, string | null> = {};
        for (const name of c.ask as string[]) {
          try {
            flags[name] = lib.resolveProjectFlag(name, c.env, project) ?? null;
          } catch {
            flags[name] = { error: true };
          }
          switches[name] = named(lib.killSwitchSource(name, c.env, project));
          recorded[name] = settings.bypassRecordedIn(project, name)?.target ?? null;
        }
        return { ...out, flags, switches, recorded, isSwitch: (c.probe as string[]).map((s) => lib.isKillSwitchSource(s)) };
      } finally {
        if (before === undefined) delete process.env.AIDLC_INSTALL_ROOT;
        else process.env.AIDLC_INSTALL_ROOT = before;
        rmSync(root, { recursive: true, force: true });
      }
    }
    case "markdown": {
      // One record for each line: what a consumer reads off the analysis and
      // off the three projections. A line the analysis did not place answers
      // null and is not compared (see below). Columns are UTF-16 code
      // units. An HTML block is known by the line it starts on, and a
      // container by its shape: `>`, `u` or `o`. The number an ordered list
      // starts at is left out: nothing upstream reads it, and its analysis
      // takes it from a render with probes in it, where a list may have
      // split and start elsewhere .
      const blocks = lib.markdownBlocks(c.content);
      const visible = lib.visibleMarkdownLines(c.content);
      const boundaries = lib.visibleMarkdownLines(c.content, { preserveCommentBoundaries: true });
      const indented = lib.visibleMarkdownLines(c.content, { preserveIndentedCode: true });
      const fenceLine = (text: string) =>
        /^(`{3,}|~{3,})/.test(text.replace(/^(?:[ \t]{0,3}(?:>[ \t]?|(?:[-*+]|\d{1,9}[.)])(?:[ \t]+|$)))*[ \t]*/, ""));
      const source = c.content.replace(/^\uFEFF/, "").replace(/\r\n?/g, "\n").split("\n");
      const lines = blocks.lines.map((line: any, index: number) => {
        // Not placed by the analysis: left `unknown`; called a fence only
        // because the line reads like one (no block behind it); or a fence
        // line whose probe rendered nowhere, which the analysis takes for a
        // link reference definition.
        if (line.kind === "unknown") return null;
        if (line.kind === "codeFenced" && line.block === -1) return null;
        if (line.kind === "definition" && fenceLine(source[index])) return null;
        const code = line.kind === "codeFenced" || line.kind === "codeIndented";
        const structured = ["heading", "paragraph", "table", "htmlFlow"].includes(line.kind);
        return [
          line.kind,
          line.htmlKind,
          code ? null : line.contentStart,
          structured
            ? line.containers
                .map((held: any) => (held.kind === "blockQuote" ? ">" : held.ordered ? "o" : "u"))
                .join(" ")
            : null,
          line.kind === "htmlFlow"
            ? blocks.lines.findIndex((other: any) => other.kind === "htmlFlow" && other.block === line.block)
            : null,
          line.invisible.map((span: any) => [span.start, span.end, span.kind, span.tokenStartLine, span.tokenEndLine]),
          // A projection that leaves the line as it is answers `true`, and
          // so does one that answers what the plain projection does.
          visible[index] === source[index] ? true : visible[index],
          boundaries[index] === visible[index] ? true : boundaries[index],
          indented[index] === visible[index] ? true : indented[index],
        ];
      });
      const third = referee(c.content);
      return {
        lines,
        definitions: blocks.definitions.map((d: any) => [d.label, d.startLine, d.endLine]),
        labels: blocks.labels,
        // A third reading, by a parser that reports source positions. It
        // is what a line is held to where upstream's analysis and Focus's
        // differ (see `markdown_rule.py`). Only the lines it reads otherwise
        // than upstream are listed, by index. `second` is the reference
        // implementation's reading, listed where it is not the referee's.
        referee: {
          lines: Object.fromEntries(
            third.lines.flatMap((said, index) => {
              const line = lines[index];
              const agreed = line !== null && JSON.stringify([line[0], line[3], line[2], line[4]]) === JSON.stringify(said);
              return agreed ? [] : [[String(index), said]];
            }),
          ),
          tokens: third.tokens,
          second: Object.fromEntries(
            second(c.content).flatMap((said, index) =>
              JSON.stringify(said) === JSON.stringify(third.lines[index]) ? [] : [[String(index), said]],
            ),
          ),
        },
      };
    }
    case "audit_find":
      return { found: lib.findAllEvents(c.audit, c.event, c.slug ?? undefined) };
    case "bolt_slug":
      try {
        return { slug: lib.boltSlugForUnit(c.name) };
      } catch (err) {
        return { error: (err as Error).message };
      }
    case "summary_input":
      // A stage's questions as a review's input: text, or bytes that are none.
      return lib.summaryInputReviewFingerprint(c.hex !== undefined ? Buffer.from(c.hex, "hex") : Buffer.from(c.text, "utf-8"));
    case "unit_source_path":
      // A claim's path as a unit's source manifest keeps it, or what is wrong with it.
      return lib.normalizeManifestSourcePath(c.path);
    case "unit_source": {
      // A unit's claims over a listing: what they cover, the text and the fingerprint of the unit's part, and that
      // text (or the case's own) read back. The process first remembers the raw forms the case names. (All of it is
      // asked of one copy of the library: what is remembered is that copy's.)
      for (const [raw, current] of (c.remember ?? []) as [string, string][]) libPrivate.rememberRawFingerprint(raw, current);
      const listing = new Map<string, string>(c.listing);
      const model = { claims: new Set<string>(c.claims), prefixes: c.prefixes as string[] };
      const out: Record<string, unknown> = {
        covers: [...listing.keys()].map((key) => libPrivate.sourceClaimCovers(key, model)),
        restricted: writtenListing(libPrivate.restrictSourceListing(listing, model)),
      };
      try {
        out.text = libPrivate.serializeUnitSourceListing(listing, model, c.sha);
      } catch (err) {
        out.text_error = (err as Error).message;
      }
      try {
        const fingerprint = libPrivate.unitSourceFingerprint(listing, model, c.sha);
        out.raw = libPrivate.rawFingerprintForm(fingerprint);
        out.fingerprint = fingerprint;
      } catch (err) {
        out.fingerprint_error = (err as Error).message;
      }
      const asked = c.text ?? out.text;
      if (asked !== undefined) {
        try {
          const parsed = libPrivate.parseUnitSourceListing(asked);
          out.parsed = parsed === null ? null : { sha: parsed.manifestSha256, listing: writtenListing(parsed.listing), size: parsed.listing.size };
        } catch (err) {
          out.parsed_error = (err as Error).message;
        }
      }
      return out;
    }
    case "unit_manifest": {
      // A unit's source manifest read in a project of the case's own: `files` (null a folder) and `links` from the
      // project's root, `git` repositories made and committed in order, then `remove` and `later` for what changed
      // after the commits. The answer names the project `{P}`, and what the host said of a failure `<host>`.
      const root = realpathSync(mkdtempSync(join(tmpdir(), "focus-oracle-manifest-")));
      try {
        layManifestProject(root, c);
        const read = libPrivate.readUnitSourceManifest(root, c.stage, c.unit);
        // The hash is over the manifest's bytes: one that holds the engine's name differs between the engines by
        // construction.
        const named = Object.entries(c.files as Record<string, string | null>)
          .some(([rel, text]) => rel.endsWith("source-manifest.json") && text !== null && /aidlc/i.test(text));
        return manifestAnswer(root, read, read.ok ? libPrivate.rawFingerprintForm(read.rawBytesSha256) : undefined, named);
      } finally {
        rmSync(root, { recursive: true, force: true });
      }
    }
    case "source_changed": {
      // A recorded listing as today's walk would take it, what changed between it and the current one, and paths
      // as a person is told them.
      const recorded = new Map<string, string>(c.recorded);
      const current = new Map<string, string>(c.current);
      const kept = lib.recordedSourceListingUnderCurrentBoundary(recorded, current);
      const changed = lib.sourceListingChangedPaths(kept, current);
      return {
        kept: [...kept],
        changed,
        told: lib.renderChangedPaths(changed),
        paths: lib.renderChangedPaths(c.paths),
        inert: (c.paths as string[]).map((path) => lib.inertPath(path)),
      };
    }
    case "source_snapshot": {
      // The two snapshots of a stage in a project of the case's own: written, altered as the case says, written
      // again, and read back under the fingerprints a row could name.
      const root = layProject(c);
      const record = join(root, "aidlc", "spaces", "default", "intents", "rec-1a2b3c4d");
      const dirs = [join(record, ".aidlc-engine", "source-review"), join(record, ".aidlc-source-review")];
      // What a runtime says of a file is the host's; the engine's own sentences are kept.
      const said = (err: unknown) => {
        const text = (err as Error).message.split(root).join("{P}");
        return { error: /^(?:Source snapshot|Source path keys|Cannot write|Invalid canonical|Invalid source-listing|\{P\}.* is a symlink)/.test(text) ? text : "<host>" };
      };
      const tried = (ask: () => unknown) => {
        try {
          return ask();
        } catch (err) {
          return said(err);
        }
      };
      const kept = (): Record<string, string> => {
        const found: Record<string, string> = {};
        const walk = (dir: string) => {
          let names: string[];
          try {
            names = readdirSync(dir).sort();
          } catch {
            return;
          }
          // (A folder with nothing in it is said: one made and left is something a write did.)
          if (names.length === 0) found[relative(record, dir)] = "empty";
          for (const name of names) {
            const path = join(dir, name);
            const stat = lstatSync(path);
            if (stat.isSymbolicLink()) found[relative(record, path)] = "link";
            else if (stat.isDirectory()) walk(path);
            else found[relative(record, path)] = createHash("sha256").update(readFileSync(path)).digest("hex");
          }
        };
        for (const dir of dirs) walk(dir);
        return found;
      };
      try {
        const state = { fingerprint: c.recorded.fingerprint as string, listing: new Map<string, string>(c.recorded.listing) };
        const baseline = new Map<string, string>(c.baseline ?? c.recorded.listing);
        const write = () => [
          tried(() => lib.writeBaselineSourceSnapshot(root, c.slug, baseline)),
          tried(() => lib.writeWorkspaceSourceSnapshot(root, c.slug, state)),
        ];
        const first = write();
        const files = kept();
        const hash = typeof first[0] === "string" ? (first[0] as string).slice("sha256:".length) : "0".repeat(64);
        const place = (which: string, legacy = false) =>
          join(legacy ? dirs[1] : dirs[0], c.slug, which === "baseline" ? `baseline-${hash.slice(0, 12)}.tsv` : `workspace-${state.fingerprint.slice(0, 12)}.tsv`);
        for (const [which, op, arg] of c.tamper as Array<[string, string, string | null]>) {
          const path = place(which);
          const text = (arg ?? "").split("{FP}").join(state.fingerprint);
          if (op === "legacy-write") {
            mkdirSync(dirname(place(which, true)), { recursive: true });
            writeFileSync(place(which, true), text);
            continue;
          }
          if (op === "rootlink") {
            // The folder of every stage's snapshots behind a link, with this stage's folder not there.
            if (!existsSync(dirs[0]) || lstatSync(dirs[0]).isSymbolicLink()) continue;
            renameSync(dirs[0], join(record, "moved-root"));
            rmSync(join(record, "moved-root", c.slug), { recursive: true, force: true });
            symlinkSync(join(record, "moved-root"), dirs[0]);
            continue;
          }
          // (A name made a folder is left one.)
          if (!existsSync(path) || statSync(path).isDirectory()) continue;
          // (A name that was already made a link, or put behind one, is left as it is.)
          if ((op === "link" || op === "dirlink") && (lstatSync(path).isSymbolicLink() || lstatSync(dirname(path)).isSymbolicLink())) continue;
          if (op === "crlf") writeFileSync(path, readFileSync(path, "utf-8").split("\n").join("\r\n"));
          else if (op === "append") writeFileSync(path, readFileSync(path, "utf-8") + text);
          else if (op === "write") writeFileSync(path, text);
          else if (op === "hex") writeFileSync(path, Buffer.from(text, "hex"));
          else if (op === "bom") writeFileSync(path, Buffer.concat([Buffer.from("efbbbf", "hex"), readFileSync(path)]));
          else if (op === "remove") rmSync(path);
          else if (op === "legacy") {
            mkdirSync(dirname(place(which, true)), { recursive: true });
            renameSync(path, place(which, true));
          } else if (op === "dir") {
            rmSync(path);
            mkdirSync(path);
          } else if (op === "link") {
            renameSync(path, join(record, `moved-${which}.tsv`));
            symlinkSync(join(record, `moved-${which}.tsv`), path);
          } else if (op === "dirlink") {
            renameSync(dirname(path), join(record, "moved"));
            symlinkSync(join(record, "moved"), dirname(path));
          } else throw new Error(`${c.id}: no such alteration ${op}`);
        }
        const again = write();
        const pairs = (listing: Map<string, string> | null) => (listing === null ? null : [...listing]);
        const asked = [`sha256:${hash}`, hash, `sha256:${hash.toUpperCase()}`, `sha256:${hash.slice(0, 12)}${"0".repeat(52)}`, ...(c.asks as string[])];
        const fingerprints = [state.fingerprint, `${state.fingerprint.slice(0, 12)}${"0".repeat(52)}`, `sha256:${state.fingerprint}`, ...(c.asks as string[])];
        const current = c.current === null ? null : { fingerprint: "f".repeat(64), listing: new Map<string, string>(c.current) };
        const changed = tried(() => lib.workspaceSourceChangedPaths(root, c.slug, state.fingerprint, current));
        return {
          first,
          files,
          second: again,
          after: kept(),
          baseline: asked.map((fingerprint) => tried(() => pairs(lib.readBaselineSourceSnapshot(root, c.slug, fingerprint)))),
          workspace: fingerprints.map((fingerprint) => tried(() => pairs(lib.readWorkspaceSourceSnapshot(root, c.slug, fingerprint)))),
          changed,
          told: Array.isArray(changed) ? lib.renderChangedPaths(changed) : null,
          unasked: tried(() => lib.workspaceSourceChangedPaths(root, c.slug, state.fingerprint, null)),
        };
      } finally {
        rmSync(root, { recursive: true, force: true });
      }
    }
    case "unit_snapshot": {
      // A unit's snapshot in a project of the case's own: written (into the record beside the unit's manifest and
      // into the engine's folder), altered as the case says, written again, and read back under the fingerprints and
      // the unit names a row could carry.
      const root = layProject(c);
      const record = join(root, "aidlc", "spaces", "default", "intents", "rec-1a2b3c4d");
      const dirs = [join(record, ".aidlc-engine", "source-review"), join(record, ".aidlc-source-review"), join(record, "construction")];
      const said = (err: unknown) => {
        const text = (err as Error).message.split(root).join("{P}");
        return { error: /^(?:Source snapshot|Source path keys|Cannot write|Invalid canonical|Invalid source-listing|Invalid source-manifest|\{P\}.* is a symlink)/.test(text) ? text : "<host>" };
      };
      const tried = (ask: () => unknown) => {
        try {
          return ask();
        } catch (err) {
          return said(err);
        }
      };
      const kept = (): Record<string, string> => {
        const found: Record<string, string> = {};
        const walk = (dir: string) => {
          let names: string[];
          try {
            names = readdirSync(dir).sort();
          } catch {
            return;
          }
          if (names.length === 0) found[relative(record, dir)] = "empty";
          for (const name of names) {
            const path = join(dir, name);
            const stat = lstatSync(path);
            if (stat.isSymbolicLink()) found[relative(record, path)] = "link";
            else if (stat.isDirectory()) walk(path);
            else found[relative(record, path)] = createHash("sha256").update(readFileSync(path)).digest("hex");
          }
        };
        for (const dir of dirs) walk(dir);
        return found;
      };
      try {
        const listing = new Map<string, string>(c.listing);
        const model = { claims: new Set<string>(c.claims), prefixes: c.prefixes as string[] };
        const write = () => tried(() => lib.writeUnitSourceSnapshot(root, c.slug, c.unit, listing, model, c.manifest));
        const first = write();
        const files = kept();
        const hash = typeof first === "string" ? first.slice("sha256:".length) : "0".repeat(64);
        const place = (which: string) =>
          which === "unit" ? join(dirs[0], c.slug, `unit-${c.unit}-${hash.slice(0, 12)}.tsv`)
          : which === "legacy" ? join(dirs[1], c.slug, `unit-${c.unit}-${hash.slice(0, 12)}.tsv`)
          : join(dirs[2], c.unit, c.slug, `reviewed-source-${hash.slice(0, 12)}.tsv`);
        for (const [which, op, arg] of c.tamper as Array<[string, string, string | null]>) {
          const path = place(which);
          const text = (arg ?? "").split("{MS}").join(c.manifest);
          if (op === "legacy-write") {
            mkdirSync(dirname(place("legacy")), { recursive: true });
            writeFileSync(place("legacy"), text);
            continue;
          }
          if (!existsSync(path) || statSync(path).isDirectory()) continue;
          if ((op === "link" || op === "dirlink") && (lstatSync(path).isSymbolicLink() || lstatSync(dirname(path)).isSymbolicLink())) continue;
          if (op === "crlf") writeFileSync(path, readFileSync(path, "utf-8").split("\n").join("\r\n"));
          else if (op === "append") writeFileSync(path, readFileSync(path, "utf-8") + text);
          else if (op === "write") writeFileSync(path, text);
          else if (op === "hex") writeFileSync(path, Buffer.from(text, "hex"));
          else if (op === "bom") writeFileSync(path, Buffer.concat([Buffer.from("efbbbf", "hex"), readFileSync(path)]));
          else if (op === "remove") rmSync(path);
          else if (op === "legacy") {
            mkdirSync(dirname(place("legacy")), { recursive: true });
            renameSync(path, place("legacy"));
          } else if (op === "dir") {
            rmSync(path);
            mkdirSync(path);
          } else if (op === "link") {
            renameSync(path, join(record, `moved-${which}.tsv`));
            symlinkSync(join(record, `moved-${which}.tsv`), path);
          } else if (op === "dirlink") {
            renameSync(dirname(path), join(record, `moved-${which}`));
            symlinkSync(join(record, `moved-${which}`), dirname(path));
          } else throw new Error(`${c.id}: no such alteration ${op}`);
        }
        const again = write();
        const asked = [`sha256:${hash}`, hash, `sha256:${hash.toUpperCase()}`, `sha256:${hash.slice(0, 12)}${"0".repeat(52)}`, ...(c.asks as string[])];
        const units = [c.unit, ...(c.units as string[])];
        const read = (unit: string, fingerprint: string) => tried(() => {
          const got = lib.readUnitSourceSnapshot(root, c.slug, unit, fingerprint);
          return got === null ? null : { listing: [...got.listing], manifest: got.manifestSha256, serialized: got.serialized };
        });
        return {
          first,
          files,
          second: again,
          after: kept(),
          read: units.map((unit) => asked.map((fingerprint) => read(unit, fingerprint))),
          slugs: (c.slugs as string[]).map((slug) => asked.map((fingerprint) => tried(() => lib.readUnitSourceSnapshot(root, slug, c.unit, fingerprint) !== null))),
        };
      } finally {
        rmSync(root, { recursive: true, force: true });
      }
    }
    case "guard_refusal": {
      // The ways on a refusing guard offers. Upstream spells a command as the install runs it (from the source
      // tree, `bun <harness>/tools/aidlc-<tool>.ts`, with a tool's own spelling of an operation); Focus has one
      // spelling. Each command is put in its native form here, as names.py translates the name: an operation's
      // by its own renderer, any other by its route.
      const data = resolve(upstream, "dist", "claude", ".claude", "tools", "data");
      const names = ["AIDLC_STAGE_GRAPH", "AIDLC_SCOPE_GRID", "AIDLC_HARNESS_DIR"];
      const before = names.map((name) => process.env[name]);
      process.env.AIDLC_STAGE_GRAPH = join(data, "stage-graph.json");
      process.env.AIDLC_SCOPE_GRID = join(data, "scope-grid.json");
      process.env.AIDLC_HARNESS_DIR = ".claude";
      try {
        // An operation that names what none may (a stage or a unit that is no identifier, a fence no person
        // switches) is thrown, and the throw is the answer.
        try {
          return guardRefusalNative(c, c.code, c.attempt);
        } catch (error) {
          return { error: (error as Error).message };
        }
      } finally {
        for (const [index, name] of names.entries()) {
          if (before[index] === undefined) delete process.env[name];
          else process.env[name] = before[index];
        }
      }
    }
    case "guard_series": {
      // The series of a guard's refusals in a project of the case's own: its ledger (the boundaries after which a
      // repeat is a new situation) and, when the case gives one, a record already there. Each step evaluates the
      // refusal the case describes (commands in their native form), then views the series, records the refusal,
      // or prints it; rows may be appended to the ledger first, and the record that is there changed by hand.
      //
      // A boundary's token names its shard by the path it was read from, and the signatures hash the token: with
      // a boundary in play they are the project's own, and are said by the order in which the case first meets
      // them (`<state-1>`, `<series-1>`). So are the signatures over an attempt that carries a command, which
      // names the engine. Otherwise the signatures are compared as they are. The shard is said
      // by its file's name, and the moment of a record is left out.
      const root = layProject(c);
      const record = join(root, "aidlc", "spaces", "default", "intents", "rec-1a2b3c4d");
      const audit = join(record, "audit");
      const data = resolve(upstream, "dist", "claude", ".claude", "tools", "data");
      const names = ["AIDLC_STAGE_GRAPH", "AIDLC_SCOPE_GRID", "AIDLC_HARNESS_DIR"];
      const before = names.map((name) => process.env[name]);
      process.env.AIDLC_STAGE_GRAPH = join(data, "stage-graph.json");
      process.env.AIDLC_SCOPE_GRID = join(data, "scope-grid.json");
      process.env.AIDLC_HARNESS_DIR = ".claude";
      try {
        mkdirSync(audit, { recursive: true });
        for (const [name, text] of Object.entries(c.shards as Record<string, string>)) writeFileSync(join(audit, name), text);
        const key = createHash("sha256").update(`${c.stage}\0${c.unit ?? ""}`, "utf-8").digest("hex");
        const file = join(record, ".aidlc-engine", "guard-refusals", `${key}.json`);
        if (c.prior !== null) {
          mkdirSync(dirname(file), { recursive: true });
          writeFileSync(file, c.prior);
        }
        const met: string[][] = [[], []];
        const out: unknown[] = [];
        for (const step of c.steps as any[]) {
          for (const [name, text] of Object.entries((step.rows ?? {}) as Record<string, string>)) appendFileSync(join(audit, name), text);
          // (The record as someone else left it: fields of the one that is there set or taken away.)
          if (step.edit !== undefined || step.drop !== undefined) {
            const kept = JSON.parse(readFileSync(file, "utf-8"));
            for (const name of (step.drop ?? []) as string[]) delete kept[name];
            Object.assign(kept, step.edit ?? {});
            writeFileSync(file, `${JSON.stringify(kept, null, 2)}\n`);
          }
          let refusal: any;
          try {
            refusal = guardRefusalNative(c, step.code ?? c.code, step.attempt ?? c.attempt);
          } catch (error) {
            out.push({ error: (error as Error).message });
            continue;
          }
          const attempt = step.attempt ?? c.attempt;
          const resources = (step.resources ?? c.resources) as string[];
          const view = lib.guardRefusalStreakView(root, refusal, attempt, resources);
          // (And a command the attempt carries names the engine, which each engine calls by its own name: a
          // signature over one is the engine's own as well.)
          const own = view.record.resetToken !== "" || JSON.stringify([attempt.pendingReview ?? null, attempt.nextReview ?? null]).includes("aidlc");
          if (own) {
            for (const [kind, value] of [[0, view.record.stateSignature], [1, view.signature]] as Array<[number, string]>) {
              if (!met[kind].includes(value)) met[kind].push(value);
            }
          }
          // (A signature met at an earlier step stays in the record until a step writes over it.)
          const settled = (text: string) => {
            let said = text.split(`${audit}/`).join("");
            met.forEach((values, kind) => values.forEach((value, index) => {
              said = said.split(value).join(`<${kind === 0 ? "state" : "series"}-${index + 1}>`);
            }));
            return said;
          };
          const said = (value: unknown) => JSON.parse(settled(JSON.stringify(value)));
          let streak: any = null;
          let text: string | null = null;
          if (step.op === "view") streak = view;
          else if (step.op === "viewed") streak = lib.guardRefusalStreakView(root, refusal, attempt, resources, true);
          else if (step.op === "record") streak = lib.recordGuardRefusal(root, refusal, attempt, resources);
          else if (step.op === "leave") streak = lib.recordGuardRefusal(root, refusal, attempt, resources, true);
          else if (step.op === "output") text = lib.guardRefusalOutput(root, refusal, attempt, resources);
          else throw new Error(`guard_series: unknown op ${step.op}`);
          const kept = existsSync(file) ? readFileSync(file, "utf-8").replace(/"updatedAt": "[^"]*"/, '"updatedAt": "<at>"') : null;
          out.push({
            ...(streak === null ? {} : { count: streak.count, signature: settled(streak.signature), ask: said(streak.ask) }),
            ...(text === null ? {} : { text: settled(text) }),
            token: said(view.record.resetToken),
            file: kept === null ? null : settled(kept),
          });
        }
        return out;
      } finally {
        for (const [index, name] of names.entries()) {
          if (before[index] === undefined) delete process.env[name];
          else process.env[name] = before[index];
        }
        rmSync(root, { recursive: true, force: true });
      }
    }
    case "review_text": {
      // What a reviewer wrote: whether it can be recorded, and a review file with its own `#` and `##` headings
      // made `###`. The bytes are the case's.
      const bytes = c.hex === undefined ? Buffer.from(c.text, "utf-8") : Buffer.from(c.hex, "hex");
      if (c.op === "demote") {
        const demoted = logPrivate.demoteReviewHeadings(bytes);
        // A changed line is quoted cut to 120 units, and is given as the ledger's row holds it: half a surrogate pair is U+FFFD there.
        return demoted === null ? null : { text: Buffer.from(demoted.bytes).toString("utf-8"), changed: demoted.changed.map((line: string) => line.toWellFormed()) };
      }
      return lib.validateReviewAppendix(bytes, c.expected);
    }
    case "review_reads": {
      // What the derived list reads before it applies anything. A decision is shown as the field holds it; a throw
      // is only that it threw (the sentence is the runtime's).
      const unit = c.unit === null ? undefined : c.unit;
      switch (c.op) {
        case "field":
          try {
            return briefPrivate.parseDispositionField(c.value);
          } catch {
            return { thrown: true };
          }
        case "gate":
          return briefPrivate.gateAppliesToScope({ event: c.event, block: c.block }, c.stage, unit);
        case "redo":
          return briefPrivate.redoAppliesToScope({ event: c.event, block: c.block }, c.stage, unit);
        case "path_unit":
          return briefPrivate.pathUnit(c.path, c.stage) ?? null;
        case "text":
          return briefPrivate.reviewFindingsText(c.text);
        case "section":
          return lib.extractMarkdownSection(c.text, c.heading);
        case "record": {
          const record = lib.parseReviewRecordBytes(c.text);
          if (record === null) return null;
          return {
            findings: lib.reviewRecordFindings(record, c.artifact).map(listedFinding),
            derived: lib.reviewRecordDerivedFindings(record, c.artifact)?.map(listedFinding) ?? null,
          };
        }
        default:
          throw new Error(`unknown review_reads op ${c.op}`);
      }
    }
    case "review_shown": {
      // The list as it is shown. A text is given as it reaches a file or a pipe: a cut that leaves half of a
      // surrogate pair alone is written as U+FFFD, which is what `toWellFormed` gives.
      const context = (given: any) => ({ ...given, verdict: given.verdict ?? null, findings: given.findings.map((finding: any) => ({ ...finding })) });
      switch (c.op) {
        case "cell":
          return briefPrivate.markdownCell(c.value).toWellFormed();
        case "short":
          return { cell: briefPrivate.shortCell(c.value).toWellFormed(), where: briefPrivate.whereText(c.value).toWellFormed() };
        case "context":
          return briefPrivate.renderFindingsContext(c.contexts.map(context), c.audience).toWellFormed();
        case "copy":
          return briefPrivate.renderReadableReviewCopy({ body: c.body } as any, context(c.context)).toWellFormed();
        case "record":
          return logPrivate.derivedRecordFinding({ ...c.finding });
        default:
          throw new Error(`unknown review_shown op ${c.op}`);
      }
    }
    case "review_list": {
      // The list of findings the engine keeps, one review after another. A throw is the answer.
      const unit = c.unit === null ? undefined : c.unit;
      const copies = (findings: any[]) => findings.map((finding) => ({ ...finding }));
      switch (c.op) {
        case "next_id":
          return briefPrivate.nextFindingId(c.findings);
        case "severity":
          return { canonical: briefPrivate.canonicalSeverity(c.value), rank: briefPrivate.findingSeverityRank(c.value) };
        case "note":
          return briefPrivate.reviewerNote(...(c.parts as Array<string | null>).map((part) => part ?? undefined)) ?? null;
        case "prior": {
          const applied = briefPrivate.applyPriorReport(copies(c.findings), c.artifact, unit, c.rows, c.malformedUnknownIds);
          return { findings: applied.findings.map(listedFinding), malformed: applied.malformed };
        }
        case "body":
          try {
            const applied = briefPrivate.applyReviewBody(copies(c.findings), c.artifact, unit, c.text);
            return { findings: applied.findings.map(listedFinding), malformed: applied.malformed, priorMissing: applied.priorMissing };
          } catch (error) {
            return { error: (error as Error).message };
          }
        case "legacy":
          return briefPrivate.legacyRecordList(copies(c.current), copies(c.recorded)).map(listedFinding);
        case "disposition": {
          const findings = copies(c.findings);
          briefPrivate.applyDisposition(findings, c.disposition, c.legacySeverity ?? undefined);
          return findings.map(listedFinding);
        }
        case "unmark":
          return listedFinding(briefPrivate.withoutRoundMarks({ ...c.finding }));
        default:
          throw new Error(`unknown review_list op ${c.op}`);
      }
    }
    case "review_findings": {
      // The findings a review states: a row's cells (the splitter is private to the library, and asked of its
      // copy), a status, the section, the report, the six-column table, either as a record admits it, the finding
      // that stands in for a table that cannot be read, a fingerprint, and the record's bytes. A throw is the
      // answer.
      const thrown = (make: () => unknown) => {
        try {
          return make();
        } catch (error) {
          return { error: (error as Error).message };
        }
      };
      const unit = c.unit === null ? undefined : c.unit;
      switch (c.op) {
        case "row":
          return libPrivate.splitMarkdownRow(c.line);
        case "status":
          return lib.validReviewFindingStatus(c.value);
        case "fingerprint":
          return lib.reviewFindingFingerprint({ id: c.id, location: c.location, finding: c.finding, requiredAction: c.requiredAction });
        case "section":
          return { verdict: lib.reviewSectionVerdict(c.text), lines: lib.reviewFindingsSectionLines(c.text) };
        case "report":
          return thrown(() => lib.parseReviewerFindingsReport(c.text));
        case "parse":
          return thrown(() => lib.parseReviewSection(c.text, c.artifact, unit));
        case "read":
          return lib.readFindingsTable(c.text, c.artifact, c.verdict, unit);
        case "unreadable":
          return {
            finding: lib.unreadableFindingsTableFinding(c.artifact, c.reason, unit),
            is: lib.isUnreadableFindingsTableFinding({ id: c.id, location: c.location }),
          };
        case "serialize":
          return lib.serializeReviewRecord(c.record);
        default:
          throw new Error(`unknown review_findings op ${c.op}`);
      }
    }
    case "review_request": {
      // What a review request says back and where a review's files go: the attempt's name, the record and the
      // reviewer's slot (a name no path may carry is thrown, and the throw is the answer), the two commands in
      // their native form, the note, and the sentences.
      const thrown = (make: () => unknown) => {
        try {
          return make();
        } catch (error) {
          return { error: (error as Error).message };
        }
      };
      const unit = c.unit === null ? undefined : c.unit;
      switch (c.op) {
        case "attempt":
          return lib.reviewAttemptId(c.floor);
        case "record":
          return thrown(() => lib.reviewRecordRelativePath(c.stage, unit, c.attempt, c.iteration));
        case "draft":
          return thrown(() => lib.reviewDraftRelativePath(c.stage, unit, c.attempt, c.iteration, c.request));
        case "command": {
          const before = process.env.AIDLC_HARNESS_DIR;
          process.env.AIDLC_HARNESS_DIR = ".claude";
          try {
            const input = {
              projectDir: c.project,
              stage: c.stage,
              reviewer: c.reviewer,
              ...(unit === undefined ? {} : { unit }),
              ...(c.single === null ? {} : { single: c.single }),
              iteration: c.iteration,
              ...(c.retry === null ? {} : { retryPending: c.retry }),
            };
            const said = c.verdict ? lib.renderReviewVerdictCommand(input) : lib.renderReviewRequestCommand(input);
            return said.replace(/bun \.[A-Za-z0-9_.-]+\/tools\/aidlc-([a-z-]+)\.ts/g, "aidlc engine $1");
          } finally {
            if (before === undefined) delete process.env.AIDLC_HARNESS_DIR;
            else process.env.AIDLC_HARNESS_DIR = before;
          }
        }
        case "note":
          return directive.reviewRequestNote(c.reviewer, c.file, c.verdict);
        case "spent":
          return c.valid === null
            ? logTool.reviewRecoverySpentMessage(c.stage, c.guidance)
            : logTool.reviewRecoverySpentMessage(c.stage, c.guidance, undefined, c.valid);
        case "units_block":
          return lib.unitsBlockRepair(c.reason, c.detail);
        case "echo":
          return Object.entries(lib.legacyReviewAppendixEchoFields(c.legacy));
        default:
          throw new Error(`review_request: unknown op ${c.op}`);
      }
    }
    case "recovery_guidance": {
      // The sentence a prose refusal ends with (the first way on the evaluator would offer for a spent recovery),
      // and whether a Request Changes can reset the attempt now. The commands are put in their native form, as
      // in `guard_refusal`; whether a person is watching is the operator's variable, set for the case.
      const data = resolve(upstream, "dist", "claude", ".claude", "tools", "data");
      const names = ["AIDLC_STAGE_GRAPH", "AIDLC_SCOPE_GRID", "AIDLC_HARNESS_DIR", "AIDLC_UNATTENDED"];
      const before = names.map((name) => process.env[name]);
      process.env.AIDLC_STAGE_GRAPH = join(data, "stage-graph.json");
      process.env.AIDLC_SCOPE_GRID = join(data, "scope-grid.json");
      process.env.AIDLC_HARNESS_DIR = ".claude";
      if (c.unattended === null) delete process.env.AIDLC_UNATTENDED;
      else process.env.AIDLC_UNATTENDED = c.unattended;
      try {
        let guidance: unknown;
        try {
          guidance = lib.recoveryGuidance(c.project, c.state, c.stage, c.unit === null ? {} : { unit: c.unit })
            .replace(/bun \.[A-Za-z0-9_.-]+\/tools\/aidlc-([a-z-]+)\.ts/g, "aidlc engine $1");
        } catch (error) {
          guidance = { error: (error as Error).message };
        }
        return { guidance, reset: lib.requestChangesResetIsExecutable(c.state, c.stage) };
      } finally {
        for (const [index, name] of names.entries()) {
          if (before[index] === undefined) delete process.env[name];
          else process.env[name] = before[index];
        }
      }
    }
    case "review_rows":
      // What a review's row and a gate's say, read alone: the verdict that ends a review, the stages a gate is
      // about, and a unit's name as a person says it.
      return {
        terminal: (c.verdicts as Array<[string | null, string | null, string, number | null]>).map(([verdict, iteration, reviewClass, most]) =>
          most === null ? lib.terminalReviewVerdict(verdict, iteration, reviewClass) : lib.terminalReviewVerdict(verdict, iteration, reviewClass, most)),
        gates: (c.blocks as string[]).map((block) => libPrivate.gateStagesFromBlock(block)),
        names: (c.units as string[]).map((unit) => lib.unitPlainName(unit)),
      };
    case "review_derived": {
      // The list of findings a review's scope stands at, replayed from a project of the case's own: its ledger, its
      // review records (each named by the digest of its bytes, `{DIGEST:<record>}`) and its artifacts. And, alone,
      // whether a row names each of its fields once (the pairing asks it of every row).
      if (c.blocks !== undefined) return (c.blocks as string[]).map((block) => libPrivate.auditBlockFieldNamesOnce(block));
      const root = layProject(c);
      const record = join(root, "aidlc", "spaces", "default", "intents", "rec-1a2b3c4d");
      const data = resolve(upstream, "dist", "claude", ".claude", "tools", "data");
      const compiled = JSON.parse(readFileSync(join(data, "stage-graph.json"), "utf-8"));
      const compiledStage = (Array.isArray(compiled) ? compiled : compiled.stages).find((node: { slug: string }) => node.slug === c.slug);
      if (compiledStage === undefined) throw new Error(`${c.id}: no stage ${c.slug}`);
      const stage = Object.fromEntries(Object.entries({ ...compiledStage, ...(c.patch ?? {}) }).filter(([, value]) => value !== null));
      const before = [process.env.AIDLC_STAGE_GRAPH, process.env.AIDLC_SCOPE_GRID];
      process.env.AIDLC_STAGE_GRAPH = join(data, "stage-graph.json");
      process.env.AIDLC_SCOPE_GRID = join(data, "scope-grid.json");
      try {
        const filled: Array<[string, string]> = [];
        const fill = (text: string) => filled.reduce((out, [name, value]) => out.split(name).join(value), text);
        const named = (text: string) => filled.reduce((out, [name, value]) => out.split(value).join(name), text);
        for (const [rel, text] of Object.entries(c.records as Record<string, string>)) {
          mkdirSync(dirname(join(record, rel)), { recursive: true });
          writeFileSync(join(record, rel), fill(text));
          filled.push([`{DIGEST:${rel}}`, `sha256:${createHash("sha256").update(fill(text)).digest("hex")}`]);
        }
        mkdirSync(join(record, "audit"), { recursive: true });
        for (const [name, text] of Object.entries(c.shards as Record<string, string>)) writeFileSync(join(record, "audit", name), fill(text));
        const pending = c.pending === null ? undefined : Object.fromEntries(Object.entries(c.pending).filter(([, value]) => value !== null));
        const derived = briefPrivate.deriveReviewFindingsList(root, stage, fill(c.artifact), c.unit ?? undefined, pending);
        return {
          // The pairing behind it, a row by where it stands.
          paired: lib.pairedReviewCompletions(root, stage).map((paired: any) => [paired.unit, `${paired.event.shardIndex}:${paired.event.pos}`, paired.ref?.path ?? null]),
          artifact: derived.artifact,
          unit: derived.unit ?? null,
          verdict: derived.verdict,
          // (A fingerprint is of what the finding says, and a finding the engine words itself says the engine's
          // folder: it is shown as `{SAID}` when it is the fingerprint of what the finding now says.)
          findings: derived.findings.map((finding: any) => {
            const shown = listedFinding(finding) as any;
            if (shown.fingerprint === lib.reviewFindingFingerprint(finding)) shown.fingerprint = "{SAID}";
            return shown.reviewRecord === undefined ? shown : { ...shown, reviewRecord: { path: shown.reviewRecord.path, digest: named(shown.reviewRecord.digest) } };
          }),
          findingsText: derived.findingsText ?? null,
          reviewRecord: derived.reviewRecord === undefined ? null : [derived.reviewRecord.path, named(derived.reviewRecord.digest)],
          resolved: derived.reviewerResolvedCount ?? 0,
          malformedReport: derived.malformedReport ?? null,
          incomplete: derived.incompleteReview === true,
        };
      } catch (err) {
        return { error: (err as Error).message };
      } finally {
        for (const [index, name] of ["AIDLC_STAGE_GRAPH", "AIDLC_SCOPE_GRID"].entries()) {
          if (before[index] === undefined) delete process.env[name];
          else process.env[name] = before[index];
        }
        rmSync(root, { recursive: true, force: true });
      }
    }
    case "review_receipts":
    case "guard_attempt": {
      // The reviews of a stage that still stand, in a project of the case's own; and, in the same project, the
      // attempt as a guard sees it (`guard_attempt`). The ledger and the review records
      // name what each engine computes for itself: `{ART}` and `{ART:<unit>}` (the artifacts' fingerprint as laid
      // out), `{SRC}` (the source's) and `{DIGEST:<record>}` (a review record's, once written). What the case
      // changes `after` is done once those are taken.
      const root = layProject(c);
      const space = join(root, "aidlc", "spaces", "default");
      const record = join(space, "intents", "rec-1a2b3c4d");
      const data = resolve(upstream, "dist", "claude", ".claude", "tools", "data");
      const compiled = JSON.parse(readFileSync(join(data, "stage-graph.json"), "utf-8"));
      const compiledStage = (Array.isArray(compiled) ? compiled : compiled.stages).find((node: { slug: string }) => node.slug === c.slug);
      if (compiledStage === undefined) throw new Error(`${c.id}: no stage ${c.slug}`);
      const stage = Object.fromEntries(Object.entries({ ...compiledStage, ...(c.patch ?? {}) }).filter(([, value]) => value !== null));
      const names = ["AIDLC_STAGE_GRAPH", "AIDLC_SCOPE_GRID", ...(c.kind === "guard_attempt" ? ["AIDLC_HARNESS_DIR"] : []), ...Object.keys(c.env ?? {})];
      const before = names.map((name) => process.env[name]);
      process.env.AIDLC_STAGE_GRAPH = join(data, "stage-graph.json");
      process.env.AIDLC_SCOPE_GRID = join(data, "scope-grid.json");
      if (c.kind === "guard_attempt") process.env.AIDLC_HARNESS_DIR = ".claude";
      for (const [name, value] of Object.entries((c.env ?? {}) as Record<string, string>)) process.env[name] = value;
      try {
        const none = `sha256:${"0".repeat(64)}`;
        const filled: Array<[string, string]> = [];
        for (const unit of c.units as string[]) {
          filled.push([`{ART:${unit}}`, lib.reviewArtifactFingerprint(root, stage, unit, { stateContent: c.state }) ?? none]);
        }
        const whole = lib.reviewArtifactFingerprint(root, stage, undefined, { stateContent: c.state }) ?? none;
        // (The same fingerprint as it was taken over the raw line ends, when the two differ; and the source's as the
        // earlier walk gave it, when that walk can be told. Both are asked of the module that took them: what a
        // reading remembers is the module's own.)
        filled.push(["{ARTRAW}", lib.rawFingerprintForm(whole) ?? none]);
        filled.push(["{ART}", whole]);
        const source = lib.workspaceSourceState(root)?.fingerprint ?? "unbindable";
        filled.push(["{SRCOLD}", (source === "unbindable" ? null : lib._legacyWorkspaceSourceFingerprintForTests(source)) ?? "unbindable"]);
        filled.push(["{SRC}", source]);
        // The listing behind the source's fingerprint, kept as a review request keeps it.
        const taken = lib.workspaceSourceState(root);
        if (c.keep === true && taken !== null) lib.writeWorkspaceSourceSnapshot(root, c.slug, taken);
        // A unit's own source as its review binds it, `{USRC:<unit>}`: the listing its manifest claims, kept as a
        // request keeps it (or `unbindable`, or no fingerprint when the manifest is not one).
        for (const unit of c.units as string[]) {
          if (!(c.unit_source ?? []).includes(unit)) continue;
          const manifest = libPrivate.readUnitSourceManifest(root, c.slug, unit);
          filled.push([`{USRC:${unit}}`, !manifest.ok ? none : taken === null ? "unbindable"
            : lib.writeUnitSourceSnapshot(root, c.slug, unit, taken.listing, manifest, manifest.rawBytesSha256)]);
        }
        const fill = (text: string) => filled.reduce((out, [name, value]) => out.split(name).join(value), text);
        for (const [rel, text] of Object.entries(c.records as Record<string, string>)) {
          mkdirSync(dirname(join(record, rel)), { recursive: true });
          writeFileSync(join(record, rel), fill(text));
          filled.push([`{DIGEST:${rel}}`, `sha256:${createHash("sha256").update(fill(text)).digest("hex")}`]);
        }
        mkdirSync(join(record, "audit"), { recursive: true });
        for (const [name, text] of Object.entries(c.shards as Record<string, string>)) writeFileSync(join(record, "audit", name), fill(text));
        for (const [rel, text] of Object.entries((c.after?.files ?? {}) as Record<string, string | null>)) {
          // (Whatever was at the name goes first: a file can take a folder's place.)
          rmSync(join(space, rel), { recursive: true, force: true });
          if (text !== null) {
            mkdirSync(dirname(join(space, rel)), { recursive: true });
            writeFileSync(join(space, rel), text);
          }
        }
        for (const [rel, text] of Object.entries((c.after?.source ?? {}) as Record<string, string | null>)) {
          if (text === null) rmSync(join(root, rel), { recursive: true, force: true });
          else {
            mkdirSync(dirname(join(root, rel)), { recursive: true });
            writeFileSync(join(root, rel), text);
          }
        }
        // (A name of the space made a link to another, once everything is written.)
        for (const [rel, target] of Object.entries((c.after?.links ?? {}) as Record<string, string>)) {
          rmSync(join(space, rel), { recursive: true, force: true });
          symlinkSync(join(space, target), join(space, rel));
        }
        // (And the source as it is once the case changed it: `{NOW}`.)
        const now = lib.workspaceSourceState(root);
        filled.push(["{NOW}", now?.fingerprint ?? "unbindable"]);
        // (A snapshot kept under the earlier fingerprint that lists what is there now: a moved fingerprint with no
        // path to name.)
        if (c.keep === "now" && taken !== null && now !== null) lib.writeWorkspaceSourceSnapshot(root, c.slug, { fingerprint: taken.fingerprint, listing: now.listing });
        // An answer names what each engine computed as the case does.
        const named = (value: string | null) =>
          value === null ? null : filled.reduce((out, [name, computed]) => (computed === none || computed === "unbindable" ? out : out.split(computed).join(name)), value);
        if (c.kind === "guard_attempt") {
          // The attempt, with what the case says the caller already had in hand: the window (taken under a state
          // of the case's), the receipts (weighed under a class of the case's), the count (of a unit or a workflow
          // of the case's), what can be done with the request that waits, and whether owed outputs are checked.
          // The project is said `/P` in a command, and a command is put in its native form as in `review_request`.
          const view = c.window === null ? undefined : lib.reviewAttemptWindow(root, c.window, stage);
          const counted = c.counted === null
            ? undefined
            : lib.reviewAttemptAccounting(root, view ?? lib.reviewAttemptWindow(root, c.state, stage), c.state, stage, c.counted.reviewer,
                c.counted.unit ?? undefined, c.counted.workflow ?? undefined);
          const snapshot = lib.guardAttemptState(root, c.state, stage, {
            ...(c.unit === null ? {} : { unit: c.unit }),
            ...(c.weighed === null ? {} : { receipts: lib.freshReviewReceipts(root, c.state, stage, { reviewClass: c.weighed }) }),
            ...(view === undefined ? {} : { attemptView: view }),
            ...(c.summary === null ? {} : { summaryCoverage: c.summary }),
            ...(c.budget === null ? {} : { reviewBudget: c.budget }),
            ...(c.status === "ask" ? {} : { pendingStatus: c.status }),
            ...(counted === undefined ? {} : { accounting: counted }),
            ...(c.require === null ? {} : { requireRequiredArtifacts: c.require }),
            ...(c.single ? { single: true } : {}),
          });
          const said = (text: string) =>
            (named(text.split(root).join("/P")) as string).replace(/bun \.[A-Za-z0-9_.-]+\/tools\/aidlc-([a-z-]+)\.ts/g, "aidlc engine $1");
          // (The floor names its shard by the path it was read from: the file's name is the part both engines can say.)
          const floor = snapshot.attempt.floor as string;
          const at = floor.indexOf(root);
          if (at >= 0) snapshot.attempt.floor = floor.slice(0, at) + floor.slice(at).slice(floor.slice(at).lastIndexOf("/") + 1);
          return {
            attempt: JSON.parse(said(JSON.stringify(snapshot.attempt))),
            receipts: snapshot.receipts !== null,
            resources: snapshot.resources.map((line: string) => named(line)),
          };
        }
        const got = lib.freshReviewReceipts(root, c.state, stage, c.class === null ? {} : { reviewClass: c.class });
        const progress = (at: { nextIteration: number; recoverySpent: boolean } | null) => (at === null ? null : [at.nextIteration, at.recoverySpent]);
        const pending = (at: any) => (at === null ? null : [at.state, at.iteration, at.recovery, at.didNotFinish === true, at.verificationFailed === true]);
        return {
          stage: [got.stageVerdict, got.stageStale, got.stageIteration, progress(got.stageStaleProgress), pending(got.stagePending)],
          units: {
            verdicts: [...got.unitVerdicts],
            stale: [...got.unitStale],
            progress: [...got.unitStaleProgress].map(([unit, at]) => [unit, progress(at)]),
            iterations: [...got.unitIterations],
            pending: [...got.unitPending].map(([unit, at]) => [unit, pending(at)]),
            kept: [...got.unitSourceKept],
            reopened: [...got.unitRecheckReopened],
          },
          source: [named(got.newestSourceFingerprint), got.newestSourceUnit, got.sourceStale, got.sourceStaleReason, progress(got.sourceStaleProgress), got.sourceRecoverySpent],
          baseline: got.sourceBaseline.state === "ready" ? ["ready", [...got.sourceBaseline.listing]] : got.sourceBaseline.state,
          listing: got.currentSourceListing === null ? null : got.currentSourceListing.size,
          awaiting: [...got.awaitingVerdict],
          unfinished: [...got.unfinishedVerdicts],
          bolts: [[...got.mergedBoltUnits], [...got.openBoltUnits]],
          accepted: got.acceptedChanges.map((change: any) =>
            [change.checkpoint, change.stage, change.unit, change.changed, named(change.recorded), named(change.current), change.notice]),
          read: got.changeControlRead,
          // What only the reading of a unit's own source fills.
          unit_source: {
            claims: [...got.freshUnitClaims].map(([unit, model]: [string, any]) => [unit, [...model.claims].sort(), model.prefixes]),
            attributed: [...got.unitSourceAttributed],
            moved: [...got.unitSourceMoved].map(([unit, at]: [string, any]) => [unit, progress(at)]),
          },
        };
      } catch (err) {
        return { error: (err as Error).message.split(root).join("{P}") };
      } finally {
        for (const [index, name] of names.entries()) {
          if (before[index] === undefined) delete process.env[name];
          else process.env[name] = before[index];
        }
        rmSync(root, { recursive: true, force: true });
      }
    }
    case "review_snapshot": {
      // What a review is of, in a project of the case's own: the fingerprint
      // of the stage's declared artifacts, the snapshot with its appendix
      // view, and what each kind of request would be told of that snapshot.
      const root = layProject(c);
      const data = resolve(upstream, "dist", "claude", ".claude", "tools", "data");
      const compiled = JSON.parse(readFileSync(join(data, "stage-graph.json"), "utf-8"));
      const compiledStage = (Array.isArray(compiled) ? compiled : compiled.stages).find((node: { slug: string }) => node.slug === c.slug);
      if (compiledStage === undefined) throw new Error(`${c.id}: no stage ${c.slug}`);
      // A stage no install has: the compiled one with what the case says of it (`null` takes a field away).
      const stage = Object.fromEntries(Object.entries({ ...compiledStage, ...(c.patch ?? {}) }).filter(([, value]) => value !== null));
      const before = [process.env.AIDLC_STAGE_GRAPH, process.env.AIDLC_SCOPE_GRID];
      process.env.AIDLC_STAGE_GRAPH = join(data, "stage-graph.json");
      process.env.AIDLC_SCOPE_GRID = join(data, "scope-grid.json");
      try {
        const asked = { requireRequiredArtifacts: c.require, ...(c.merged === null ? {} : { mergedBoltUnits: new Set<string>(c.merged) }) };
        const snapshot = lib.reviewArtifactSnapshot(root, stage, c.unit ?? undefined, asked);
        const fingerprint = lib.reviewArtifactFingerprint(root, stage, c.unit ?? undefined, {
          ...asked,
          ...(c.given_state === undefined ? {} : { stateContent: c.given_state }),
        });
        // What can be done with a request that waits for its verdict, for each kind of request: of these artifacts or
        // of others, of this source, of what an earlier walk gave for it, of another or of none, and of each era.
        const pending = (() => {
          const writes = stage.workspace_requires === true;
          const binds = writes && (c.unit ?? null) !== null && stage.for_each === "unit-of-work";
          const source = writes ? lib.workspaceSourceState(root) : null;
          const now = source?.fingerprint ?? "unbindable";
          const elsewhere = `sha256:${"0".repeat(64)}`;
          const bits = (...flags: boolean[]) => flags.map((flag) => (flag ? "1" : "0")).join("");
          // (The last artifacts are the set without a review appended to the reviewed file, asked with no source.)
          const bindings = [snapshot?.fingerprint ?? elsewhere, elsewhere, null].flatMap((whole) =>
            [whole ?? snapshot?.bodyFingerprints[0] ?? elsewhere].flatMap((artifactFingerprint) =>
            // (A stage that does not write the workspace reads no source: one request stands for the four. And a
            // project the case gives no source to is asked of its source and of none.)
            (!writes || whole === null ? [null] : c.source === undefined ? [null, now, "unbindable"]
              : [null, now, lib._legacyWorkspaceSourceFingerprintForTests(now) ?? "1".repeat(40), "2".repeat(40), "unbindable"]).flatMap((sourceFingerprint) =>
              ([[`review:${"a".repeat(32)}`, null], [null, null], [null, [false, null]], [null, [true, 5]]] as const).map(([requestId, legacy]) => ({
                artifactFingerprint,
                requestId,
                legacyAppendix: legacy === null ? null : {
                  artifact: snapshot?.reviewArtifact ?? "", offset: 0, priorDigest: null, priorLength: legacy[1], challenge: null, priorAppendix: legacy[0],
                },
                sourceFingerprint,
                unitSourceFingerprint: null,
                recoveryCause: null,
              })))));
          // (A unit of a per-unit stage that writes the workspace also binds the unit's source: these are asked of a
          // stage run by itself, and the unit's own binding below.)
          const options = { ...asked, single: binds };
          const unit = c.unit ?? undefined;
          let currency = "";
          let status = "";
          // The source as the caller has already taken it, said to be unreadable, and (for the first requests) left
          // for the currency to take.
          const taken = writes ? { ...options, sourceState: source } : options;
          bindings.forEach((binding, index) => {
            for (const given of [taken, { ...options, sourceState: null }, ...(index < 8 ? [options] : [])]) {
              const got = lib.pendingRequestCurrency(root, stage, unit, binding, given);
              currency += bits(got.requestCurrent, got.readable, got.modernVerdictBinding);
            }
            const attempt = {
              pendingIterations: new Set([10, 9]),
              pendingRequests: new Map([
                [10, { binding: { ...binding, artifactFingerprint: elsewhere }, retried: false, ownReviewFile: false }],
                [9, { binding, retried: Math.floor(index / 4) % 2 === 1, ownReviewFile: false }],
              ]),
            };
            const got = lib.pendingReviewRequestStatus(root, stage, unit, attempt, taken);
            status += (got.iteration === 9 ? "" : "?") + bits(got.requestCurrent, got.retryable, got.verdictRecordable, got.replaceable);
          });
          const none = lib.pendingReviewRequestStatus(root, stage, unit, { pendingIterations: new Set(), pendingRequests: new Map() }, options);
          const unbound = lib.pendingReviewRequestStatus(root, stage, unit, {
            pendingIterations: new Set([2, 1]),
            pendingRequests: new Map([[2, { binding: bindings[0], retried: false, ownReviewFile: false }], [1, { binding: null, retried: false, ownReviewFile: false }]]),
          }, options);
          // A unit's request of a per-unit stage that writes the workspace binds the unit's own source too: asked of
          // none, of the source its manifest claims now, of one that could not be bound and of another; and once
          // more of another as a stage run by itself, which binds none.
          let unitBound: string | undefined;
          if (binds) {
            const manifest = libPrivate.readUnitSourceManifest(root, c.slug, unit);
            const nowUnit = manifest.ok !== true ? null : source === null ? "unbindable"
              : lib.unitSourceFingerprint(source.listing, manifest, manifest.rawBytesSha256);
            const alone = { ...asked, single: false };
            unitBound = nowUnit === null ? "-" : nowUnit === now ? "=" : "";
            for (const unitSourceFingerprint of [null, nowUnit ?? elsewhere, "unbindable", elsewhere]) {
              const binding = { ...bindings[0], sourceFingerprint: writes ? now : null, unitSourceFingerprint };
              for (const given of [{ ...alone, sourceState: source }, { ...alone, sourceState: null }, alone, ...(unitSourceFingerprint === elsewhere ? [{ ...alone, sourceState: source, single: true }] : [])]) {
                try {
                  const got = lib.pendingRequestCurrency(root, stage, unit, binding, given);
                  unitBound += bits(got.requestCurrent, got.readable, got.modernVerdictBinding);
                } catch {
                  unitBound += "!";
                }
              }
              try {
                const got = lib.pendingReviewRequestStatus(root, stage, unit, {
                  pendingIterations: new Set([1]),
                  pendingRequests: new Map([[1, { binding, retried: false, ownReviewFile: false }]]),
                }, { ...alone, sourceState: source });
                unitBound += "/" + bits(got.requestCurrent, got.retryable, got.verdictRecordable, got.replaceable) + ";";
              } catch {
                unitBound += "/!;";
              }
            }
          }
          return { currency, status, none, unbound: `${unbound.iteration}:${bits(unbound.requestCurrent, unbound.retryable, unbound.verdictRecordable, unbound.replaceable)}`,
            ...(unitBound === undefined ? {} : { unit: unitBound }) };
        })();
        if (snapshot === null) return { fingerprint, snapshot: null, pending };
        const other = `sha256:${"0".repeat(64)}`;
        const bodies = snapshot.bodyFingerprints as string[];
        // The requests a snapshot is weighed against: of the whole set, of each body view, of something else, and
        // of the set and the body as they were fingerprinted before line ends were read as LF.
        const requested = [snapshot.fingerprint, bodies[0], bodies[bodies.length - 1], other, lib.rawFingerprintForm(snapshot.fingerprint) ?? other,
          lib.rawFingerprintForm(bodies[0]) ?? other];
        const told = requested.map((artifactFingerprint) =>
          [null, false, true].map((prior) => {
            const binding = {
              artifactFingerprint,
              requestId: null,
              legacyAppendix: prior === null ? null : { artifact: snapshot.reviewArtifact, offset: 0, priorDigest: null, priorLength: null, challenge: null, priorAppendix: prior },
              sourceFingerprint: null,
              unitSourceFingerprint: null,
              recoveryCause: null,
            };
            return [lib.reviewRequestArtifactsCurrent(binding, snapshot), lib.reviewAppendedAfterRequest(binding, snapshot)];
          }));
        return {
          fingerprint,
          snapshot: {
            fingerprint: snapshot.fingerprint,
            artifact: snapshot.reviewArtifact,
            bodies,
            appendix: [snapshot.appendix.length, createHash("sha256").update(snapshot.appendix).digest("hex")],
            raw: [snapshot.fingerprint, ...bodies].map((value) => lib.rawFingerprintForm(value)),
          },
          told,
          pending,
        };
      } finally {
        for (const [index, name] of ["AIDLC_STAGE_GRAPH", "AIDLC_SCOPE_GRID"].entries()) {
          if (before[index] === undefined) delete process.env[name];
          else process.env[name] = before[index];
        }
        rmSync(root, { recursive: true, force: true });
      }
    }
    case "summary_evidence": {
      // Whether a stage's outputs descend from a current summary confirmation, in a project of the case's own. The
      // ledger's rows name the root as `{P}` and what was confirmed by its hash: of the questions file as it is
      // (`{NOW}`, `{NOWRAW}` over its bytes) and of the text the case says was confirmed (`{THEN}`, `{THENRAW}`).
      const hashes = (text: string) => {
        let scoped = "0".repeat(64);
        try {
          scoped = lib.summaryConfirmationContentHash(text);
        } catch {
          // A file that cannot be hashed was never confirmed under a scope.
        }
        return [scoped, createHash("sha256").update(text).digest("hex")];
      };
      const [now, nowRaw] = hashes(c.questions ?? "");
      const [then, thenRaw] = hashes(c.then ?? "");
      const root = layProject({ ...c, files: {} });
      const space = join(root, "aidlc", "spaces", "default");
      for (const [rel, text] of Object.entries(c.files as Record<string, string>)) {
        mkdirSync(dirname(join(space, rel)), { recursive: true });
        writeFileSync(join(space, rel), text.split("{P}").join(root).split("{NOWRAW}").join(nowRaw).split("{NOW}").join(now)
          .split("{THENRAW}").join(thenRaw).split("{THEN}").join(then));
      }
      const data = resolve(upstream, "dist", "claude", ".claude", "tools", "data");
      const compiled = JSON.parse(readFileSync(join(data, "stage-graph.json"), "utf-8"));
      const compiledStage = (Array.isArray(compiled) ? compiled : compiled.stages).find((node: { slug: string }) => node.slug === c.slug);
      if (compiledStage === undefined) throw new Error(`${c.id}: no stage ${c.slug}`);
      const stage = Object.fromEntries(Object.entries({ ...compiledStage, ...(c.patch ?? {}) }).filter(([, value]) => value !== null));
      const before = [process.env.AIDLC_STAGE_GRAPH, process.env.AIDLC_SCOPE_GRID];
      process.env.AIDLC_STAGE_GRAPH = join(data, "stage-graph.json");
      process.env.AIDLC_SCOPE_GRID = join(data, "scope-grid.json");
      // Upstream names its log and orchestrator tools by their script; Focus says the command a person runs. The
      // answer is put in that spelling before the names are mapped.
      const spelled = (text: string) => text.split(root).join("{P}").split("bun .claude/tools/aidlc-log.ts ").join("aidlc engine log ")
        .split("aidlc-log.ts ").join("aidlc engine log ").split("aidlc-orchestrate.ts ").join("aidlc engine orchestrate ");
      try {
        const got = lib.checkSummaryConfirmationEvidence(root, stage, {
          ...(c.workflow === null ? {} : { workflow: c.workflow }),
          ...(c.given ? { stateContent: c.state } : {}),
          ...(c.scope === null ? {} : { scope: c.scope }),
          ...(c.unit === null ? {} : { unit: c.unit }),
        });
        if (got.ok) {
          return {
            ok: true,
            required: got.required,
            accepted: (got.acceptedChanges ?? []).map((change: any) =>
              [change.stage, change.unit, change.changed, change.recorded, change.current, change.notice]),
            read: got.changeControlRead === true,
          };
        }
        // (The refusal's code is on its recovery question, which upstream asks only with a state in hand.)
        return { ok: false, code: got.refusal?.code ?? null, message: spelled(got.message), coverage: got.summaryCoverage, read: got.changeControlRead === true };
      } finally {
        for (const [index, name] of ["AIDLC_STAGE_GRAPH", "AIDLC_SCOPE_GRID"].entries()) {
          if (before[index] === undefined) delete process.env[name];
          else process.env[name] = before[index];
        }
        rmSync(root, { recursive: true, force: true });
      }
    }
    case "review_accounting": {
      // The reviews of one attempt, counted, in a project of its own: the
      // record's folder holds the review records the verdicts name.
      const root = mkdtempSync(join(tmpdir(), "focus-oracle-reviews-"));
      const record = join(root, "aidlc", "spaces", "default", "intents", "rec-1a2b3c4d");
      mkdirSync(record, { recursive: true });
      writeFileSync(join(root, "aidlc", "spaces", "default", "intents", "active-intent"), "rec-1a2b3c4d\n");
      // A record is one the engine finds only with its state file in it.
      writeFileSync(join(record, "aidlc-state.md"), c.state);
      if (lib.recordDir(root) !== record) throw new Error(`${c.id}: the scratch record was not found`);
      for (const [rel, text] of Object.entries(c.files as Record<string, string>)) {
        mkdirSync(dirname(join(record, rel)), { recursive: true });
        // A file may be longer than the case holds: its text, then spaces.
        writeFileSync(join(record, rel), text + " ".repeat((c.pad ?? {})[rel] ?? 0));
      }
      // A name that is a link to another place of the record, and a second
      // name of a file of it.
      for (const [rel, target] of Object.entries((c.links ?? {}) as Record<string, string>)) {
        mkdirSync(dirname(join(record, rel)), { recursive: true });
        symlinkSync(join(record, target), join(record, rel));
      }
      for (const [rel, target] of Object.entries((c.hard ?? {}) as Record<string, string>)) {
        linkSync(join(record, target), join(record, rel));
      }
      const rows = (c.shards as { shard: string; content: string }[]).flatMap((shard, index) =>
        lib.parseAuditShardEvents(shard.content, shard.shard, index, new Set<number>()));
      const stage = { slug: c.slug, ...(c.per_unit ? { for_each: "unit-of-work" } : {}), workspace_requires: c.workspace_requires };
      const data = resolve(upstream, "dist", "claude", ".claude", "tools", "data");
      const before = [process.env.AIDLC_STAGE_GRAPH, process.env.AIDLC_SCOPE_GRID];
      process.env.AIDLC_STAGE_GRAPH = join(data, "stage-graph.json");
      process.env.AIDLC_SCOPE_GRID = join(data, "scope-grid.json");
      try {
        const view = lib.reviewAttemptWindow(root, c.state, stage, rows);
        const count = lib.reviewAttemptAccounting(root, view, c.state, stage, c.reviewer, c.unit ?? undefined, c.workflow ?? undefined);
        return {
          floor: count.floor,
          requests: count.requestCount,
          budgeted: count.budgetCount,
          bolt: [count.boltStarted, count.boltBatch, count.boltSlug],
          pending: [...count.pendingIterations],
          waiting: [...count.pendingRequests].map(([pass, request]) =>
            [pass, request.binding?.requestId ?? null, request.binding?.artifactFingerprint ?? null, request.retried, request.ownReviewFile]),
          recovery: [count.recoveryIteration, count.recoverySpent],
          ambiguity: count.ambiguity,
        };
      } catch (err) {
        return { error: (err as Error).message };
      } finally {
        for (const [index, name] of ["AIDLC_STAGE_GRAPH", "AIDLC_SCOPE_GRID"].entries()) {
          if (before[index] === undefined) delete process.env[name];
          else process.env[name] = before[index];
        }
        rmSync(root, { recursive: true, force: true });
      }
    }
    case "review_record": {
      // A document read as a review record, whether it is the review its
      // completion says, and whether the completion carries the verified
      // review its request needs. The record is handed over as the reader of
      // the record's folder would: only under the digest of its own bytes.
      const record = lib.parseReviewRecordBytes(c.text);
      const digest = lib.reviewRecordDigest(c.text);
      const request = lib.reviewRequestBindingFromBlock(c.request);
      const reader = (_project: string, ref: { path: string; digest: string }) => (ref.digest === digest ? record : null);
      return {
        valid: record !== null,
        digest,
        matches: record === null ? null : lib.reviewRecordMatchesCompletion(record, c.completion),
        carries: request === null ? null : lib.completionCarriesVerifiedReview(scratch, request, c.completion, reader),
      };
    }
    case "review_completion": {
      // The record a completion names, and whether the completion answers
      // the request (`null` when the request's row bound nothing).
      const request = lib.reviewRequestBindingFromBlock(c.request);
      return {
        ref: lib.reviewRecordRefFromBlock(c.completion),
        matches: request === null ? null : lib.reviewCompletionMatchesRequest(request, c.completion),
      };
    }
    case "run_floor": {
      // The floor of a stage's attempt as the token a receipt carries, read off a ledger given as its shards: the
      // stage's, a unit's lifecycle receipts', and the stage starts each flooring counts or leaves out.
      const rows = (c.shards as { shard: string; content: string }[]).flatMap((shard, index) =>
        lib.parseAuditShardEvents(shard.content, shard.shard, index, new Set<number>()));
      const data = resolve(upstream, "dist", "claude", ".claude", "tools", "data");
      const before = [process.env.AIDLC_STAGE_GRAPH, process.env.AIDLC_SCOPE_GRID];
      process.env.AIDLC_STAGE_GRAPH = join(data, "stage-graph.json");
      process.env.AIDLC_SCOPE_GRID = join(data, "scope-grid.json");
      try {
        const unit = (c.unit as string | null) ?? undefined;
        const ids = (set: Set<{ shardIndex: number; pos: number }>) => [...set].map((row) => `${row.shardIndex}:${row.pos}`).sort();
        return {
          floor: libPrivate.latestMainWorkflowStageRunFloorFromRows(rows, c.slug, c.unit_major, unit, c.unit_receipts),
          unit_floor: c.unit_scoped === null
            ? lib.unitLifecycleRunFloorForProject(scratch, c.slug, c.unit_major, unit, rows)
            : lib.unitLifecycleRunFloorForProject(scratch, c.slug, c.unit_major, unit, rows, c.unit_scoped),
          stage_flooring: ids(libPrivate.stageStartsUnderStageFlooring(rows)),
          unit_flooring: ids(libPrivate.stageStartsUnderUnitFlooring(rows)),
        };
      } finally {
        for (const [index, name] of ["AIDLC_STAGE_GRAPH", "AIDLC_SCOPE_GRID"].entries()) {
          if (before[index] === undefined) delete process.env[name];
          else process.env[name] = before[index];
        }
      }
    }
    case "unit_lifecycle": {
      // What the receipts of a stage's units come to, read off a ledger given as its shards and the state: the units
      // done, the ones skipped, the ones open. The fingerprint of a unit's outputs now is the case's own.
      const rows = (c.shards as { shard: string; content: string }[]).flatMap((shard, index) =>
        lib.parseAuditShardEvents(shard.content, shard.shard, index, new Set<number>()));
      const data = resolve(upstream, "dist", "claude", ".claude", "tools", "data");
      const before = [process.env.AIDLC_STAGE_GRAPH, process.env.AIDLC_SCOPE_GRID];
      process.env.AIDLC_STAGE_GRAPH = join(data, "stage-graph.json");
      process.env.AIDLC_SCOPE_GRID = join(data, "scope-grid.json");
      try {
        const prints = c.fingerprints as Record<string, string | null>;
        const snap = lib.unitLifecycleSnapshot(scratch, c.slug, rows, c.state, {
          artifactFingerprint: (_stage: unknown, unit: string) => prints[unit] ?? null,
          keepChangedWaveCompletions: c.keep_changed,
        });
        return { receipts: [...snap.receipts], skipped: [...snap.skipped], checkpoint: snap.checkpoint, open: snap.open, inUse: snap.inUse, mode: snap.mode };
      } finally {
        for (const [index, name] of ["AIDLC_STAGE_GRAPH", "AIDLC_SCOPE_GRID"].entries()) {
          if (before[index] === undefined) delete process.env[name];
          else process.env[name] = before[index];
        }
      }
    }
    case "review_window": {
      // The review attempt of a stage, read off a ledger given as its shards:
      // the receipt rows in order, the attempt's boundary among them, and the
      // units whose bolt is merged or still open.
      const rows = (c.shards as { shard: string; content: string }[]).flatMap((shard, index) =>
        lib.parseAuditShardEvents(shard.content, shard.shard, index, new Set<number>()));
      const stage = c.per_unit ? { slug: c.slug, for_each: "unit-of-work" } : { slug: c.slug };
      // The plan and the order of the stages are read from the compiled data
      // of the distribution, which the library's own folder does not have.
      const data = resolve(upstream, "dist", "claude", ".claude", "tools", "data");
      const before = [process.env.AIDLC_STAGE_GRAPH, process.env.AIDLC_SCOPE_GRID];
      process.env.AIDLC_STAGE_GRAPH = join(data, "stage-graph.json");
      process.env.AIDLC_SCOPE_GRID = join(data, "scope-grid.json");
      let view;
      try {
        view = lib.reviewAttemptWindow(scratch, c.state, stage, rows);
      } finally {
        for (const [index, name] of ["AIDLC_STAGE_GRAPH", "AIDLC_SCOPE_GRID"].entries()) {
          if (before[index] === undefined) delete process.env[name];
          else process.env[name] = before[index];
        }
      }
      return {
        events: view.events.map((row: { shardIndex: number; pos: number }) => `${row.shardIndex}:${row.pos}`),
        floor: view.floorIdx,
        merged: [...view.mergedBoltUnits],
        open: [...view.openBoltUnits],
      };
    }
    case "review_binding": {
      // What a review request's row binds, whether a completion can be held
      // to it, and whether the row replaces the request pending at its pass.
      const binding = lib.reviewRequestBindingFromBlock(c.block);
      const pending = c.pending === null
        ? undefined
        : { binding: c.pending.block === null ? null : lib.reviewRequestBindingFromBlock(c.pending.block) };
      return {
        binding,
        modern: binding === null ? null : lib.reviewRequestBindingIsModern(binding, { workspace_requires: c.workspace_requires }),
        replaces: lib.reviewRequestReplaces(c.block, pending),
      };
    }
    case "audit_field":
      return { value: lib.auditBlockField(c.block, c.name) };
    case "bullet_field":
      return { value: lib.getField(c.content, c.field) };
    case "unsafe_line":
      return { unsafe: lib.hasUnsafeSingleLineCharacter(c.value) };
    case "field_args":
      return { fields: lib.parseFieldArgs(c.args) };
    case "engine_command":
      return {
        classify: lib.classifyRuntimeCompileCommand(c.command),
        literal: lib.parseLiteralShellInvocation(c.command),
        verb: lib.literalOrchestrateVerb(c.command),
      };
    case "shell_invocations":
      return {
        details: freeze.shellCommandInvocationDetails(c.command),
        invocations: freeze.shellCommandInvocations(c.command),
        altersResolution: freeze.shellCommandAltersExecutableResolution(c.command),
      };
    case "shell_targets":
    case "write_targets": {
      // `{P}` is a scratch root spelled the same on both sides: two levels
      // under `/`, so a `..` that climbs out of it lands in the same place,
      // and named after the case, so a `cp` into its parent names the same
      // child.
      const root = `/tmp/focus-oracle-shell-${c.id}`;
      rmSync(root, { recursive: true, force: true });
      const cwd = c.cwd.replace("{P}", root);
      mkdirSync(cwd, { recursive: true });
      for (const dir of c.dirs ?? []) mkdirSync(join(cwd, dir), { recursive: true });
      process.env.HOME = c.home;
      const say = (path: string) => path.split(root).join("{P}");
      try {
        if (c.kind === "write_targets") {
          return { targets: freeze.writeTargets(c.tool, c.input ?? undefined, cwd, c.shell).map(say) };
        }
        const raw: string[] = [];
        const targets = freeze.shellWriteTargets(c.command, cwd, raw, c.shell).map(say);
        return {
          targets,
          raw: raw.map(say),
          roots: freeze.shellDirectoryRoots(c.command, cwd, c.shell).map(say),
          changes: freeze.shellDirectoryChanges(c.command),
        };
      } finally {
        rmSync(root, { recursive: true, force: true });
      }
    }
    case "reviewer_scope": {
      // The matcher is pure over its arguments; the record root and the cwd
      // are absolute, so `path.resolve` never reads this process's cwd.
      const verdict = reviewerScope.evaluateReviewerScope(
        c.tool,
        c.input ?? undefined,
        { unit: c.unit, exempt: c.exempt },
        { recordRoot: c.context.record_root, cwd: c.context.cwd },
      );
      return {
        verdict,
        reason: verdict.block
          ? reviewerScope.blockReason(verdict.target ?? "", { reviewer: "r", stage: "s", unit: c.unit, exempt: c.exempt }, verdict.defaulted)
          : null,
      };
    }
    case "reviewer_dispatch":
      return { record: reviewerScope.parseDispatchRecord(c.raw) };
    case "host_envelope":
      return lib.hostEnvelopeTurnText(c.prompt);
    case "host_template":
      return lib.hostTemplateOrigin(c.prompt, lib.CLAUDE_HOST_TEMPLATES);
    case "supplied_origin": {
      // A host's reason is cut to 200 units, and is given as the ledger's row holds it: half a surrogate pair is U+FFFD there.
      const origin = lib.suppliedTurnOrigin(c.origin);
      return origin !== null && typeof (origin as any).reason === "string" ? { ...origin, reason: (origin as any).reason.toWellFormed() } : origin;
    }
    case "picker_empty":
      return lib.emptyPickerResult(c.response);
    case "transcript_origin": {
      // The transcript the case describes, under this process's scratch root; `{P}` names it.
      const root = mkdtempSync(join(scratch, "transcript-"));
      try {
        const path = join(root, c.file);
        mkdirSync(dirname(path), { recursive: true });
        if (typeof c.rows === "string") writeFileSync(path, c.rows);
        const transcript = typeof c.transcript_path === "string" ? c.transcript_path.replace("{P}", root) : c.transcript_path;
        return lib.claudeTranscriptOrigin(transcript, c.prompt_id, c.prompt);
      } finally {
        rmSync(root, { recursive: true, force: true });
      }
    }
    case "typed_switch":
      return lib.parseTypedGuardSwitchRequest(c.prompt, c.words_answer ? { wordsAnswer: true } : {});
    case "kiro_args":
      return lib.splitKiroCommandArgs(c.raw);
    case "state_transition":
      // The three readers of a shell command the state-transition guard
      // decides from; all pure.
      return {
        direct: stateGuard.directStateTransition(c.command),
        boundary: stateGuard.isLifecycleBoundaryCommand(c.command),
        delegated: stateGuard.delegatedLifecycleCommand(c.command),
      };
    case "runtime_integrity": {
      // A project tree under a scratch root spelled as focus's replay spells
      // its own, laid out from the case: files (`@bytes:N` is a refusable
      // script of N bytes, null a directory), links and executable bits.
      const root = `/tmp/focus-oracle-integrity-${c.id}`;
      rmSync(root, { recursive: true, force: true });
      mkdirSync(root, { recursive: true });
      for (const [rel, text] of Object.entries(c.files as Record<string, string | null>)) {
        const path = join(root, rel);
        if (text === null || rel.endsWith("/")) {
          mkdirSync(path, { recursive: true });
          continue;
        }
        mkdirSync(dirname(path), { recursive: true });
        // A file too large to read: a hook require, then a comment padded
        // to the size, so that reading it would refuse.
        const sized = /^@bytes:(\d+)$/.exec(text);
        const head = 'require("hooks/aidlc-x")\n//';
        writeFileSync(path, sized ? head + "x".repeat(Number(sized[1]) - head.length) : text);
      }
      for (const [rel, target] of c.links as Array<[string, string]>) {
        mkdirSync(dirname(join(root, rel)), { recursive: true });
        symlinkSync(target, join(root, rel));
      }
      for (const rel of c.exec as string[]) {
        try { chmodSync(join(root, rel), 0o755); } catch { /* absent */ }
      }
      const saved = { ...process.env };
      delete process.env.AIDLC_HARNESS_DIR;
      delete process.env.AIDLC_RUNTIME_PROJECT_DIR;
      process.env.AIDLC_PROJECT_DIR = join(root, c.project);
      for (const [name, value] of Object.entries(c.env as Record<string, string>)) process.env[name] = value;
      const input = { ...c.input, cwd: String(c.input.cwd).replace("{P}", root) };
      const say = (text: string) => text.split(root).join("{P}");
      let stderr = "";
      const write = process.stderr.write;
      process.stderr.write = ((chunk: string | Uint8Array) => { stderr += String(chunk); return true; }) as typeof process.stderr.write;
      try {
        const kind = integrity.runtimeIntegrityViolationKind(input);
        const refused = integrity.refuseRuntimeIntegrityViolation(input);
        return { kind, refused, stderr: say(stderr) };
      } finally {
        process.stderr.write = write;
        for (const name of Object.keys(process.env)) if (!(name in saved)) delete process.env[name];
        Object.assign(process.env, saved);
        rmSync(root, { recursive: true, force: true });
      }
    }
    case "node_path": {
      const flavour = c.flavour === "win32" ? nodePath.win32 : nodePath.posix;
      const args: string[] = c.args;
      switch (c.op) {
        case "resolve":
          // The working directory as the first part stands for process.cwd().
          return { value: flavour.resolve(c.cwd, ...args) };
        case "join":
          return { value: flavour.join(...args) };
        case "relative":
          // Both sides resolve against process.cwd(): the case's cwd is
          // prefixed to a relative part so the answer does not depend on it.
          return { value: flavour.relative(...(args.slice(0, 2).map((arg) => flavour.resolve(c.cwd, arg)) as [string, string])) };
        default:
          return { value: flavour[c.op](args[0] ?? "") };
      }
    }
    case "guard_operation": {
      // The recovery operations: each reader by name. Rendering is asked
      // with its mode, harness directory and shell explicit, so the answer
      // does not depend on where upstream runs from.
      const operation = c.operation;
      switch (c.op) {
        case "parse":
          return guardOperation.isGuardRecoveryOperation(operation);
        case "invocation":
          return guardOperation.isGuardRecoveryOperation(operation) ? guardOperation.guardOperationInvocation(operation) : null;
        case "render":
          if (!guardOperation.isGuardRecoveryOperation(operation)) return null;
          try {
            return guardOperation.renderGuardOperation(operation, { mode: c.mode, harnessDir: c.harness, shell: c.shell });
          } catch (err) {
            return { error: message(err) };
          }
        case "matches_command":
          return guardOperation.guardOperationMatchesCommand(operation, c.command);
        case "matches_remedy":
          return guardOperation.guardOperationMatchesRemedy(operation, c.remedy, c.stage, c.unit ?? undefined);
        case "same":
          return guardOperation.sameGuardOperation(c.left, c.right);
        case "continuation":
          return guardOperation.parseGuardRestartContinuationCommand(c.command, c.harness == null ? {} : { harnessDir: c.harness });
        case "engine_invocation":
          return guardOperation.isGuardRecoveryEngineInvocation(c.args);
        case "matches_engine_args":
          return guardOperation.guardOperationMatchesEngineArgs(operation, c.args);
        case "wording": {
          const wording = guardOperation.GUARD_REMEDY_WORDING[c.remedy];
          if (!wording) return null;
          return wording({
            code: c.code, stage: c.stage, target: c.target, unit: c.unit ?? undefined, fence: c.fence ?? undefined,
            sourceUnbindable: c.source_unbindable ?? false, everyUnit: c.every_unit ?? false,
          });
        }
        default:
          return { unsupported: c.op };
      }
    }
    case "plan_dispatch":
      return planGuard.evaluatePlanApprovalDispatch(c.tool, c.subagent, c.prompt, { currentStage: c.current_stage, units: c.units });
    case "plan_reason": {
      // A refusal names the engine's commands in the install's spelling:
      // from the source tree, `bun <harness>/tools/aidlc-<tool>.ts`. Focus
      // has one spelling, `focus engine <tool>`; upstream's is translated to
      // its native form here, as names.py translates its name, so the
      // sentences compare.
      const native = (text: string) => text.replace(/bun \.[A-Za-z0-9_.-]+\/tools\/aidlc-([a-z-]+)\.ts/g, "aidlc engine $1");
      switch (c.op) {
        case "appendix":
          return native(planGuard.appendixBlockReason(c.mentioned));
        case "block":
          return native(planGuard.blockReason(c.mentioned, c.detail ?? null, c.targets ?? null));
        case "handoff":
          return native(planGuard.handoffBlockReason(c.mentioned, c.cause, c.targets ?? null));
        case "mutation":
          return native(planGuard.mutationBlockReason(c.unit ?? null, c.opaque ?? false, c.detail ?? null));
        case "receipt":
          return planGuard.receiptDetail(c.evidence, c.mentioned);
        default:
          return { unsupported: c.op };
      }
    }
    case "contract_markers":
      return posture.promptTestingContractMarkers(c.text);
    case "questions_file":
      return {
        approved: posture.questionsFileApproved(c.body),
        pending: posture.questionsFileHasPendingPlanApproval(c.body),
        fingerprint: posture.questionsFileApprovalFingerprint(c.body),
        planned_source: posture.questionsFilePlannedSource(c.body),
      };
    case "review_appendix":
      return posture.planReviewAppendix(c.plan);
    case "engine_route": {
      // The dispatcher pins its own project ahead of a literal tail; it reads
      // that project from its environment, set here so the answer does not
      // depend on where this runs.
      const before = process.env.AIDLC_PROJECT_DIR;
      process.env.AIDLC_PROJECT_DIR = "/oracle/project";
      try {
        const action = dispatcher.resolveAction([...c.args], false);
        return action.type === "delegate" ? { tool: action.tool, args: action.args } : null;
      } finally {
        if (before === undefined) delete process.env.AIDLC_PROJECT_DIR;
        else process.env.AIDLC_PROJECT_DIR = before;
      }
    }
    case "every_helper": {
      const before = process.env.AIDLC_PROJECT_DIR;
      process.env.AIDLC_PROJECT_DIR = "/oracle/project";
      try {
        return planGuardPrivate.everyHelperMayRun(c.args);
      } finally {
        if (before === undefined) delete process.env.AIDLC_PROJECT_DIR;
        else process.env.AIDLC_PROJECT_DIR = before;
      }
    }
    case "plan_prerequisite":
      return planGuardPrivate.isPlanApprovalPrerequisite(c.args, c.gate_held ?? false, () => c.spoke ?? false);
    case "engine_directed":
      return {
        directed: planGuardPrivate.engineDirectedWhilePlanWaits(c.args, () => c.asked ?? false),
        repo: planGuardPrivate.intentRepoChangeAdmitted(c.args, () => c.asked ?? false),
      };
    case "read_only_diagnostic":
      return {
        diagnostic: planGuardPrivate.isReadOnlyDiagnostic(c.args),
        tool: planGuardPrivate.isReadOnlyToolDiagnostic(c.stem, c.args),
      };
    case "plain_powershell":
      return {
        plain: planGuardPrivate.plainPowerShell(c.command),
        reading: planGuardPrivate.powerShellReading(c.command, freeze.shellCommandInvocationDetails),
      };
    case "dynamic_evaluation":
      return planGuardPrivate.shellUsesDynamicEvaluation(c.command);
    case "mutation_intent":
    case "mutation_target": {
      // A project under a scratch root spelled as focus's replay spells its
      // own: files (null a directory), links, and second names for a file.
      // The hook's process is in the root, its project and harness are the
      // case's, and nothing else of this process's environment reaches it.
      // Neither engine's name is in the root: a command that may run the
      // engine is told by that name anywhere on its line.
      const root = `/tmp/oracle-${c.id}`;
      rmSync(root, { recursive: true, force: true });
      mkdirSync(root, { recursive: true });
      for (const [rel, text] of Object.entries(c.files as Record<string, string | null>)) {
        const path = join(root, rel);
        if (text === null) {
          mkdirSync(path, { recursive: true });
          continue;
        }
        mkdirSync(dirname(path), { recursive: true });
        writeFileSync(path, text);
      }
      for (const [rel, target] of c.links as Array<[string, string]>) {
        mkdirSync(dirname(join(root, rel)), { recursive: true });
        symlinkSync(target, join(root, rel));
      }
      for (const [rel, existing] of c.names as Array<[string, string]>) {
        mkdirSync(dirname(join(root, rel)), { recursive: true });
        linkSync(join(root, existing), join(root, rel));
      }
      const project = join(root, c.project);
      const saved = { ...process.env };
      for (const name of Object.keys(process.env)) {
        if (name.startsWith("AIDLC_") || name === "CLAUDE_PROJECT_DIR") delete process.env[name];
      }
      process.env.AIDLC_PROJECT_DIR = project;
      process.env.AIDLC_HARNESS_DIR = c.harness;
      if (c.unattended) process.env.AIDLC_UNATTENDED = "1";
      process.env.HOME = "/home/me";
      const here = process.cwd();
      process.chdir(root);
      const at = (text: string) => text.split("{P}").join(root);
      const say = (value: unknown) => JSON.parse(JSON.stringify(value).split(root).join("{P}"));
      try {
        if (c.kind === "mutation_target") {
          return (c.targets as string[]).map((written) => {
            const target = at(written);
            return {
              outside: planGuardPrivate.isOutsideProject(project, target),
              output: planGuardPrivate.isStageRecordOutput(project, target),
              answer: planGuardPrivate.isAnswerTextTarget(project, target),
              diary: planGuardPrivate.isStageDiaryTarget(project, target),
              composer: planGuardPrivate.isComposerProposalTarget(project, target),
            };
          });
        }
        const input = c.input === null ? undefined : JSON.parse(at(JSON.stringify(c.input)));
        const intent = await planGuardPrivate.mutationIntent(project, c.tool, input, at(c.cwd), c.state, null, c.hint);
        // A swarm's units are read against the active directive (M5).
        delete intent.swarmUnits;
        return say({
          intent,
          gateHeld: planGuardPrivate.codeGenerationGateHeld(c.state),
          // What upstream reads of the person in this tree: the case says
          // the same, and focus's replay is handed what the case says.
          person: {
            spoke: lib.personSpokeSinceGate(project, { requests: true }),
            asked: lib.personAskedSinceGate(project),
            lastStep: planGuardPrivate.lastStepAdmitsPersonsMoves(project),
          },
        });
      } finally {
        process.chdir(here);
        for (const name of Object.keys(process.env)) if (!(name in saved)) delete process.env[name];
        Object.assign(process.env, saved);
        rmSync(root, { recursive: true, force: true });
      }
    }
    default:
      return { unsupported: c.kind };
  }
}

const out: string[] = [];
for (const line of readFileSync(casesPath, "utf-8").split("\n")) {
  if (line === "") continue;
  const c = JSON.parse(line);
  out.push(JSON.stringify({ id: c.id, out: await answer(c) }));
}
process.stdout.write(out.join("\n") + "\n");
