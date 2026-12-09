//! A unit's Construction checkpoint, as `bolt checkpoint --action status`
//! reads it (`resolveConstructionCheckpoint` and the `snapshot` behind it,
//! `aidlc-construction-checkpoints.ts`): what the unit's work comes to at
//! each per-unit Construction stage, the fingerprint the person approves,
//! whether the verification command ran over that fingerprint, and whether
//! the person approved it.
//!
//! The evidence of each stage is its run floor, the fingerprint of the
//! unit's outputs and of the source its manifest claims, the review class
//! and the verdict of the unit's own review. What keeps the person's answer
//! standing is read as upstream reads it: a change the Guard Policy accepts
//! keeps the reviewed (or the approved) values, a scope change leaves an
//! approval or a question asked about the same work in place, and on a
//! checkout with no proof file the committed verification row stands in
//! for it.
//!
//! # What is not read here
//!
//! The changes an approval let through are counted for the line a gate
//! says (`approvedUnitChanges`), never for the status: they are left out.
//! Units owned by a team are refused by name: which rows belong to the
//! unit's current claim is not read yet.

use std::path::Path;

use focus_audit::read::{block_field, has_unsafe_single_line_character};
use focus_audit::shards::ShardEvent;
use focus_audit::units::validate_unit_name;
use focus_evidence::authorization::jump_reaches;
use focus_evidence::review::{self as review_rows, RequestBinding};
use focus_evidence::review_record;
use focus_evidence::source::listing::Listing;
use focus_evidence::source::manifest::{Unread, committed_text_sha256};
use focus_evidence::source::raw::{current_form, raw_form};
use focus_evidence::source::unit as unit_source_listing;
use focus_evidence::source::walk::WorkspaceSource;
use focus_js::text::trim;
use focus_js::{EngineError, Result, bail, json, num, re};
use focus_state::fields::{get_field, set_field};
use focus_workspace::records::active_intent_uuid;
use focus_workspace::{files, links};
use serde_json::{Map, Value};
use sha2::{Digest, Sha256};

use crate::admission::{
    is_autonomous_mode, person_may_approve_over_unfinished_review, resolve_review_class,
};
use crate::artifacts::{self, Dag, effective_plan_action, filter_produces_by_kind};
use crate::construction_policy::authorized_command;
use crate::gate::sort_attempt_events;
use crate::gates::guard_policy_accepts_changes;
use crate::guard_refusal::{construction_checkpoints_apply, unit_major_stage_slugs};
use crate::review_artifacts;
use crate::review_attempt::{self, Reviewed, definitely_before, is_team_unit_ownership, maximal};
use crate::review_receipts::{self, PendingState, review_completion_did_not_finish};
use crate::review_request::{ReviewCommand, request_command};
use crate::stage;
use crate::unit_lifecycle;
use crate::unit_source;
use crate::workflow::Workflow;

/// The folder of the record that keeps each verification's proof.
pub(crate) const PROOF_DIR: &str = ".focus-construction-checkpoints";
/// `CHECK_OUTPUT_TAIL_BYTES`.
const OUTPUT_TAIL: usize = 2048;
/// `APPROVED_FILES_CAP`.
const APPROVED_FILES_CAP: usize = 50;

/// `ConstructionCheckpointKind`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    Unit,
    Skeleton,
}

impl Kind {
    /// `--kind`.
    #[must_use]
    pub fn of(word: &str) -> Option<Self> {
        match word {
            "unit" => Some(Self::Unit),
            "skeleton" => Some(Self::Skeleton),
            _ => None,
        }
    }

    pub(crate) const fn word(self) -> &'static str {
        match self {
            Self::Unit => "unit",
            Self::Skeleton => "skeleton",
        }
    }

    /// `checkpointName`.
    const fn checkpoint(self) -> &'static str {
        match self {
            Self::Unit => "construction-unit",
            Self::Skeleton => "walking-skeleton",
        }
    }
}

/// `digest`: the hash of a value's JSON text.
fn digest(value: &Value) -> String {
    let hash = Sha256::digest(json::stringify(value).as_bytes());
    format!("sha256:{}", hex(&hash))
}

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|byte| format!("{byte:02x}")).collect()
}

fn field<'a>(row: &'a ShardEvent, name: &str) -> Option<&'a str> {
    block_field(&row.block, name)
}

/// `onlyLatest`: the one row nothing is after, when there is one.
fn only_latest<'a>(rows: impl Iterator<Item = &'a ShardEvent>) -> Option<&'a ShardEvent> {
    let rows: Vec<&ShardEvent> = rows.collect();
    match maximal(&rows)[..] {
        [row] => Some(row),
        _ => None,
    }
}

/// `stagesInRow`.
fn stages_in_row(row: &ShardEvent) -> Vec<&str> {
    field(row, "Gate Stages")
        .or_else(|| field(row, "Stages"))
        .or_else(|| field(row, "Stage"))
        .unwrap_or("")
        .split(',')
        .map(trim)
        .collect()
}

/// `reuseIsForUnit`: a Redo answer names its unit, or lists only that
/// unit's own documents.
fn reuse_is_for_unit(row: &ShardEvent, unit: &str) -> bool {
    if let Some(named) = field(row, "Unit") {
        return named == unit;
    }
    let artifacts: Vec<String> = field(row, "Artifacts")
        .unwrap_or("")
        .split(',')
        .map(|path| trim(path).replace('\\', "/"))
        .filter(|path| !path.is_empty())
        .collect();
    !artifacts.is_empty()
        && artifacts.iter().all(|path| {
            re::find(r"(?:^|\/)construction\/([^/]+)\/", "", path)
                .and_then(|found| re::group(path, &found, 1))
                == Some(unit)
        })
}

/// One stage's evidence as an approval of the unit saw it
/// (`ApprovedStageEvidence`).
#[derive(Debug, Clone)]
struct Approved {
    artifact: String,
    source: Option<String>,
    files: Option<Listing>,
    floor: Option<String>,
}

/// `inCurrentForm`.
fn in_current_form(evidence: Option<&Approved>) -> Option<Approved> {
    evidence.map(|evidence| Approved {
        artifact: current_form(&evidence.artifact),
        source: evidence.source.as_deref().map(current_form),
        ..evidence.clone()
    })
}

/// `readApprovedEvidence`: the stages of an approval (or a question), with
/// the run floor each was approved at. `None` when the row has none or it
/// is unreadable.
fn read_approved(block: &str, name: &str) -> Option<Vec<(String, Approved)>> {
    let value = block_field(block, name)?;
    let parsed = json::parse(value).ok()?;
    let floors = json::parse(block_field(block, "Run floors").unwrap_or("{}")).ok()?;
    let Value::Object(parsed) = parsed else {
        return None;
    };
    let floor_of = |slug: &str| floors.get(slug).and_then(Value::as_str).map(str::to_owned);
    let mut recorded: Vec<(String, Approved)> = Vec::new();
    for (slug, entry) in parsed {
        let Value::Array(entry) = entry else {
            return None;
        };
        if entry.len() != 2 && entry.len() != 3 {
            return None;
        }
        let artifact = entry[0].as_str()?.to_owned();
        let source = match &entry[1] {
            Value::Null => None,
            Value::String(source) => Some(source.clone()),
            _ => return None,
        };
        let files = match entry.get(2) {
            None => None,
            Some(Value::Object(listed)) => {
                let mut files = Listing::new();
                for (key, oid) in listed {
                    files.set(key.clone(), oid.as_str()?.to_owned());
                }
                Some(files)
            }
            Some(_) => return None,
        };
        let floor = floor_of(&slug);
        recorded.retain(|(known, _)| *known != slug);
        recorded.push((
            slug,
            Approved {
                artifact,
                source,
                files,
                floor,
            },
        ));
    }
    Some(recorded)
}

fn approved_of<'a>(recorded: &'a [(String, Approved)], slug: &str) -> Option<&'a Approved> {
    recorded
        .iter()
        .find(|(known, _)| known == slug)
        .map(|(_, evidence)| evidence)
}

/// `approvedWorkChange`: a change to the work the person approved (or was
/// asked about) that the Guard Policy accepts.
#[allow(clippy::too_many_arguments)]
fn approved_work_change(
    slug: &str,
    unit: &str,
    recorded: &Approved,
    artifact: &str,
    source: Option<&str>,
    claimed: Option<(&focus_evidence::source::unit::ClaimModel, &str)>,
    listing: Option<&Listing>,
    asked: bool,
) -> review_receipts::AcceptedChange {
    let artifact_moved = recorded.artifact != artifact;
    let source_moved = recorded.source.as_deref() != source;
    let paths = match (&recorded.files, claimed, listing) {
        (Some(files), Some((model, sha)), Some(listing))
            if !artifact_moved
                && source_moved
                && unit_source_listing::fingerprint(files, model, sha)
                    .ok()
                    .as_deref()
                    == recorded.source.as_deref() =>
        {
            focus_evidence::source::listing::changed_paths(
                files,
                &unit_source_listing::restrict(listing, model),
            )
        }
        _ => Vec::new(),
    };
    let pair = |artifact_value: &str, source_value: Option<&str>| {
        let mut parts: Vec<&str> = Vec::new();
        if artifact_moved {
            parts.push(artifact_value);
        }
        if source_moved && let Some(value) = source_value {
            parts.push(value);
        }
        parts.join(",")
    };
    let rendered = focus_evidence::source::listing::render_changed_paths(&paths);
    let notice = match (asked, paths.is_empty()) {
        (true, false) => {
            format!("{rendered} changed after you were asked about Unit {unit}; carrying on.")
        }
        (true, true) => {
            format!("Unit {unit}'s files changed after you were asked about it; carrying on.")
        }
        (false, false) => {
            format!("{rendered} changed after you approved Unit {unit}; carrying on.")
        }
        (false, true) => format!("Unit {unit}'s files changed after you approved it; carrying on."),
    };
    review_receipts::AcceptedChange {
        stage: slug.to_owned(),
        unit: Some(unit.to_owned()),
        changed: (!paths.is_empty()).then_some(paths),
        recorded: pair(&recorded.artifact, recorded.source.as_deref()),
        current: pair(artifact, source),
        notice,
    }
}

/// What a stage's evidence holds now, as an approval would record it.
#[derive(Debug, Clone)]
struct Current {
    artifact: Option<String>,
    source: Option<String>,
}

/// `workKeptOverScopeChange`: what the person was asked about or approved
/// stays theirs over a scope change, while nothing has reopened the unit
/// since and each step it still owes holds the work recorded on that row.
#[allow(clippy::too_many_arguments)]
fn work_kept_over_scope_change(
    rows: &[ShardEvent],
    since: &ShardEvent,
    recorded_row: &ShardEvent,
    unit: &str,
    stages: &[String],
    current: &[(String, Current)],
    floors: &[(String, String)],
) -> bool {
    let after: Vec<&ShardEvent> = rows
        .iter()
        .filter(|row| definitely_before(since, row))
        .collect();
    if !after.iter().any(|row| row.event == "SCOPE_CHANGED") {
        return false;
    }
    if after.iter().any(|row| {
        row.event == "STAGE_JUMPED"
            || (matches!(
                row.event.as_str(),
                "UNIT_STARTED" | "UNIT_RESUMED" | "UNIT_PAUSED" | "UNIT_SKIPPED" | "GATE_REJECTED"
            ) && field(row, "Unit") == Some(unit))
    }) {
        return false;
    }
    let name = if recorded_row.event == "DECISION_RECORDED" {
        "Asked Evidence"
    } else {
        "Approved Evidence"
    };
    let Some(recorded) = read_approved(&recorded_row.block, name) else {
        return false;
    };
    let current_of = |slug: &str| {
        current
            .iter()
            .find(|(known, _)| known == slug)
            .map(|(_, c)| c)
    };
    let owed: Vec<&String> = stages
        .iter()
        .filter(|slug| current_of(slug).is_some())
        .collect();
    !owed.is_empty()
        && owed.iter().all(|slug| {
            let Some(then) = in_current_form(approved_of(&recorded, slug)) else {
                return false;
            };
            let now = current_of(slug).expect("owed");
            let floor = floors
                .iter()
                .find(|(known, _)| known == *slug)
                .map(|(_, f)| f);
            then.floor.as_ref() == floor
                && now.artifact.as_deref() == Some(then.artifact.as_str())
                && now.source == then.source
        })
}

/// A gate of the unit's checkpoint (`isCheckpointGate`).
fn is_checkpoint_gate(row: &ShardEvent, unit: &str) -> bool {
    (row.event == "GATE_APPROVED" || row.event == "GATE_REJECTED")
        && field(row, "Unit") == Some(unit)
        && field(row, "Gate Scope") == Some("unit-end")
        && matches!(
            field(row, "Checkpoint"),
            Some("construction-unit" | "walking-skeleton")
        )
}

/// The question of the unit's checkpoint (`isCheckpointAsk`).
fn is_checkpoint_ask(row: &ShardEvent, unit: &str) -> bool {
    row.event == "DECISION_RECORDED"
        && field(row, "Checkpoint") == Some("Construction Unit Approval")
        && field(row, "Unit") == Some(unit)
}

/// `approvalKeptOverScopeChange`.
fn approval_kept_over_scope_change(
    rows: &[ShardEvent],
    workflow: Option<&ShardEvent>,
    unit: &str,
    stages: &[String],
    current: &[(String, Current)],
    floors: &[(String, String)],
) -> bool {
    let Some(last) = only_latest(rows.iter().filter(|row| is_checkpoint_gate(row, unit))) else {
        return false;
    };
    if last.event != "GATE_APPROVED"
        || workflow.is_some_and(|start| !definitely_before(start, last))
    {
        return false;
    }
    if field(last, "User Input") != Some("Approve") && field(last, "Autonomous") != Some("true") {
        return false;
    }
    work_kept_over_scope_change(rows, last, last, unit, stages, current, floors)
}

/// `fingerprintKeptOverScopeChange`: the fingerprint the person was asked
/// about (or approved) before a scope change, kept for the same kind of
/// checkpoint while the work is the same.
#[allow(clippy::too_many_arguments)]
fn fingerprint_kept_over_scope_change(
    rows: &[ShardEvent],
    workflow: Option<&ShardEvent>,
    unit: &str,
    kind: Kind,
    fresh: &str,
    stages: &[String],
    current: &[(String, Current)],
    floors: &[(String, String)],
) -> Option<String> {
    let last = only_latest(
        rows.iter()
            .filter(|row| is_checkpoint_ask(row, unit) || is_checkpoint_gate(row, unit)),
    )?;
    if last.event == "GATE_REJECTED"
        || workflow.is_some_and(|start| !definitely_before(start, last))
    {
        return None;
    }
    let last_kind = if last.event == "DECISION_RECORDED" {
        field(last, "Kind")
    } else if field(last, "Checkpoint") == Some("walking-skeleton") {
        Some("skeleton")
    } else {
        Some("unit")
    };
    if last_kind != Some(kind.word()) {
        return None;
    }
    let kept = field(last, "Fingerprint")?;
    if kept == fresh {
        return None;
    }
    let first = rows.iter().find(|row| {
        (is_checkpoint_ask(row, unit) || is_checkpoint_gate(row, unit))
            && field(row, "Fingerprint") == Some(kept)
            && workflow.is_none_or(|start| definitely_before(start, row))
    })?;
    work_kept_over_scope_change(rows, first, last, unit, stages, current, floors)
        .then(|| kept.to_owned())
}

/// `notFinishedReviews`: the stages whose unfinished review the person let
/// the unit go on without, each with its run floor then.
fn not_finished_reviews(row: Option<&ShardEvent>) -> Vec<(String, String)> {
    let Some(value) = row.and_then(|row| field(row, "Review Not Finished")) else {
        return Vec::new();
    };
    let Ok(Value::Object(parsed)) = json::parse(value) else {
        return Vec::new();
    };
    parsed
        .into_iter()
        .filter_map(|(slug, floor)| floor.as_str().map(|floor| (slug, floor.to_owned())))
        .collect()
}

/// `reviewsNamed`: "Code Generation review", or "Functional Design and
/// Code Generation reviews".
pub(crate) fn reviews_named(wf: &Workflow, slugs: &[String]) -> String {
    let names: Vec<String> = slugs
        .iter()
        .map(|slug| {
            wf.install
                .stage(slug)
                .map_or_else(|| slug.clone(), |s| stage::name(s).to_owned())
        })
        .collect();
    let named = match names.as_slice() {
        [] => String::new(),
        [one] => one.clone(),
        [rest @ .., last] => format!("{} and {last}", rest.join(", ")),
    };
    format!("{named} review{}", if names.len() > 1 { "s" } else { "" })
}

/// `readProof`: the proof of the unit's latest verification, when it reads
/// as one. A link or a file that is not plain is refused, as upstream
/// throws.
pub(crate) fn read_proof(root: &Path, rel: &str) -> Result<Option<Value>> {
    let anchor = std::fs::canonicalize(root)
        .map_err(|err| EngineError::new(format!("{}: {err}", root.display())))?;
    let target = links::target_in_chain(&anchor, rel)?;
    if target
        .symlink_metadata()
        .is_err_and(|err| err.kind() == std::io::ErrorKind::NotFound)
    {
        return Ok(None);
    }
    let bytes = files::read_regular(&target, "Construction checkpoint proof")?;
    let Ok(proof) = json::parse(&String::from_utf8_lossy(&bytes)) else {
        return Ok(None);
    };
    Ok(valid_proof(&proof).then_some(proof))
}

fn hex64(value: Option<&Value>) -> bool {
    value
        .and_then(Value::as_str)
        .is_some_and(|text| re::test("^[a-f0-9]{64}$", "", text))
}

fn safe_count(value: Option<&Value>) -> bool {
    value.and_then(Value::as_f64).is_some_and(|count| {
        num::is_integer(count) && count.abs() <= 9_007_199_254_740_991.0 && count >= 0.0
    })
}

fn utf16_len(text: &str) -> usize {
    text.encode_utf16().count()
}

/// The shape `readProof` holds a proof to.
fn valid_proof(proof: &Value) -> bool {
    let Value::Object(map) = proof else {
        return false;
    };
    let text = |name: &str| map.get(name).and_then(Value::as_str);
    let label_ok = text("command_label").is_some_and(|label| {
        !trim(label).is_empty()
            && utf16_len(label) <= 1024
            && !has_unsafe_single_line_character(label)
            && !re::test(r"[\x80-\x9f\p{Cf}\p{Zl}\p{Zp} ]", "u", label)
    });
    let tail_ok = |name: &str| text(name).is_some_and(|tail| utf16_len(tail) <= OUTPUT_TAIL);
    map.get("version").and_then(Value::as_f64) == Some(4.0)
        && text("id").is_some()
        && text("fingerprint").is_some()
        && hex64(map.get("command_sha256"))
        && label_ok
        && text("started_at").is_some()
        && safe_count(map.get("stdout_bytes"))
        && safe_count(map.get("stderr_bytes"))
        && tail_ok("stdout_tail")
        && tail_ok("stderr_tail")
        && hex64(map.get("stdout_sha256"))
        && hex64(map.get("stderr_sha256"))
}

/// `proofFileAbsent`: nothing at all at the proof's path.
fn proof_file_absent(root: &Path, rel: &str) -> Result<bool> {
    let anchor = std::fs::canonicalize(root)
        .map_err(|err| EngineError::new(format!("{}: {err}", root.display())))?;
    Ok(match links::target_in_chain(&anchor, rel) {
        Ok(target) => target
            .symlink_metadata()
            .is_err_and(|err| err.kind() == std::io::ErrorKind::NotFound),
        Err(_) => false,
    })
}

/// What a committed verification row records of its proof
/// (`proofFromVerificationRow`), in the proof's own shape.
fn proof_from_verification_row(block: &str, kind: Kind, unit: &str) -> Option<Map<String, Value>> {
    let id = block_field(block, "Verification Id").filter(|id| !id.is_empty())?;
    let fingerprint = block_field(block, "Fingerprint").filter(|f| !f.is_empty())?;
    let sha =
        block_field(block, "Command SHA-256").filter(|sha| re::test("^[a-f0-9]{64}$", "", sha))?;
    let verified = block_field(block, "Verified") == Some("true");
    let mut proof = Map::new();
    proof.insert("id".into(), id.into());
    proof.insert("kind".into(), kind.word().into());
    proof.insert("unit".into(), unit.into());
    proof.insert("fingerprint".into(), fingerprint.into());
    proof.insert("command_sha256".into(), sha.into());
    proof.insert("verified".into(), verified.into());
    proof.insert("evidence_unchanged".into(), verified.into());
    proof.insert(
        "exit_code".into(),
        if block_field(block, "Exit Code") == Some("0") {
            0.into()
        } else {
            Value::Null
        },
    );
    proof.insert("signal".into(), Value::Null);
    proof.insert("error".into(), Value::Null);
    proof.insert(
        "finished_at".into(),
        if verified {
            "recorded".into()
        } else {
            Value::Null
        },
    );
    Some(proof)
}

/// The rows of the piece of work: a stage run by itself keeps its own.
fn read_rows(wf: &Workflow) -> Result<Vec<ShardEvent>> {
    let mut unreadable = Vec::new();
    let rows = wf
        .ledger()
        .read_events(&wf.selector(), &wf.invoker, Some(&mut unreadable))?;
    if !unreadable.is_empty() {
        return Err(thrown(
            "Construction checkpoint audit evidence is unreadable.",
        ));
    }
    Ok(rows)
}

/// `checkpointStageSlugs`: the per-unit Construction stages the walk runs,
/// and a stage it skipped because its last owing unit skipped it.
fn checkpoint_stage_slugs(
    wf: &Workflow,
    scope: &str,
    state: &str,
    evidence_state: &str,
    rows: &[ShardEvent],
) -> Vec<String> {
    let active = unit_major_stage_slugs(wf, scope, state, true);
    let boxes = focus_state::progress::parse_checkboxes(state);
    wf.install
        .graph
        .iter()
        .filter(|node| {
            if active.contains(&node.slug.as_str()) {
                return true;
            }
            let checkbox = boxes
                .iter()
                .rfind(|entry| entry.slug == node.slug)
                .map(|entry| entry.state);
            node.phase == "construction"
                && node.for_each.as_deref() == Some("unit-of-work")
                && checkbox == Some(focus_state::progress::CheckboxState::Skipped)
                && effective_plan_action(wf, &node.slug, scope, state) == Some("EXECUTE")
                && !unit_lifecycle::snapshot(
                    rows,
                    &node.slug,
                    evidence_state,
                    &|_| None,
                    false,
                    &wf.install.graph,
                )
                .skipped
                .is_empty()
        })
        .map(|node| node.slug.clone())
        .collect()
}

/// The source of the piece of work now; `None` when it cannot be read.
fn current_source(wf: &Workflow) -> Result<Option<WorkspaceSource>> {
    crate::review_pending::current_source(wf)
}

/// What upstream's checkpoint reader throws itself (`loadConstructionEvidence`
/// and `snapshot`): a reader that catches it takes it as no checkpoint. A
/// refusal of what Focus does not read carries no such detail, and is never
/// taken so.
#[derive(Debug)]
pub(crate) struct Thrown;

fn thrown(message: impl Into<String>) -> EngineError {
    EngineError::with_detail(message, Thrown)
}

/// `constructionCheckpointKind`: the walking skeleton's first unit stops at
/// the skeleton checkpoint; every other unit at its own.
///
/// # Errors
///
/// The scopes or the harness manifest cannot be read, for a stance that
/// depends on the scope.
pub(crate) fn kind_of(wf: &Workflow, state: &str, unit: &str, units: &[String]) -> Result<Kind> {
    Ok(
        if crate::checkpoint_verify::skeleton_on(wf, state)?
            && units.first().map(String::as_str) == Some(unit)
        {
            Kind::Skeleton
        } else {
            Kind::Unit
        },
    )
}

/// `unitOwnApproval`: whether the approval a stage that runs for each unit
/// comes before is the unit's own: its team's gate, or its Construction
/// checkpoint before the person approves it. The stage's final gate covers
/// every unit, so a unit named there is only where the run is. A state that
/// cannot be read, a unit outside the DAG and a checkpoint that cannot be
/// read are that final gate, as upstream catches them.
///
/// # Errors
///
/// What the checkpoint's readers do not read yet, each by name.
pub fn approval_is_units_own(wf: &Workflow, unit: &str) -> Result<bool> {
    let Ok(state) = wf.read_state() else {
        return Ok(false);
    };
    if is_team_unit_ownership(&state) {
        return Ok(true);
    }
    if !construction_checkpoints_apply(wf, &state) {
        return Ok(false);
    }
    let Dag::Ok { units, .. } = artifacts::resolve_bolt_dag(wf) else {
        return Ok(false);
    };
    if !units.iter().any(|known| known == unit) {
        return Ok(false);
    }
    let Ok(kind) = kind_of(wf, &state, unit, &units) else {
        return Ok(false);
    };
    match snapshot(wf, unit, kind, false) {
        Ok(current) => Ok(current.result.get("approved") != Some(&Value::Bool(true))),
        Err(error) if error.detail::<Thrown>().is_some() => Ok(false),
        Err(error) => Err(error),
    }
}

/// `resolveConstructionCheckpoint`: the unit's checkpoint of `kind`, as
/// `bolt checkpoint --action status` prints it.
///
/// # Errors
///
/// No active piece of work; the ledger cannot be read whole; `unit` is no
/// unit name or not one of the DAG's; units are owned by a team; and what
/// the readers this one calls do not read yet, each by name.
pub fn status(wf: &Workflow, unit: &str, kind: Kind) -> Result<Value> {
    Ok(snapshot(wf, unit, kind, false)?.result)
}

/// `Snapshot`: the checkpoint as `status` prints it, and what the actions
/// that change it read beside it.
pub(crate) struct Snapshot {
    pub result: Value,
    /// The piece of work's record, where the proof is kept.
    pub root: std::path::PathBuf,
    pub state: String,
    /// The command the person authorized, and its digest.
    pub verification_command: Option<(String, String)>,
    /// The changes the Guard Policy let through in this unit's work: each
    /// with the checkpoint it is recorded under.
    pub accepted: Vec<(&'static str, review_receipts::AcceptedChange)>,
    /// The person may approve the unit over the unfinished review its
    /// `rereview` names.
    pub over_allowed: bool,
    /// The stages whose unfinished review the person let the unit go on
    /// without.
    pub waived_stages: Vec<String>,
    /// `approvedEvidence`: each stage's artifact and source digests (and its
    /// files, when few enough), as JSON: what the person is shown when asked,
    /// and what an approval keeps.
    pub approved_evidence: String,
}

/// `snapshot`: `loadConstructionEvidence` and the checkpoint read over it.
/// `person_allows` is the person's word, now, to approve the unit as it is
/// over a review that did not finish.
#[allow(clippy::too_many_lines)]
pub(crate) fn snapshot(
    wf: &Workflow,
    unit: &str,
    kind: Kind,
    person_allows: bool,
) -> Result<Snapshot> {
    if let Some(error) = validate_unit_name(unit) {
        return Err(thrown(error));
    }
    // `loadConstructionEvidence`.
    let (Some(root), Some(intent)) = (wf.record_dir(), active_intent_uuid(&wf.layout, None)) else {
        return Err(thrown(
            "Construction checkpoint requires an active intent record.",
        ));
    };
    let state = wf.read_state()?;
    if is_team_unit_ownership(&state) {
        bail!(
            "Units are owned by a team here, and Focus does not read team claims yet: which rows belong to unit \"{unit}\"'s current claim cannot be told, so its Construction checkpoint is not read."
        );
    }
    let all_rows = read_rows(wf)?;
    let rows = sort_attempt_events(
        &all_rows
            .iter()
            .filter(|row| !field(row, "Workflow").is_some_and(|w| w.starts_with("single-stage:")))
            .cloned()
            .collect::<Vec<_>>(),
    );
    let scope = get_field(&state, "Scope").unwrap_or_default().to_owned();
    let workspace = current_source(wf)?;
    let listing: Option<&Listing> = workspace.as_ref().map(|workspace| &workspace.listing);
    let evidence_state = set_field(&state, "Construction Iteration", "unit-major");
    let dag = artifacts::resolve_bolt_dag(wf);
    let verification_command = authorized_command(wf, &state, &rows);
    let stages = checkpoint_stage_slugs(wf, &scope, &state, &evidence_state, &rows);
    let workflow = only_latest(rows.iter().filter(|row| row.event == "WORKFLOW_STARTED"));
    let grant = only_latest(
        rows.iter()
            .filter(|row| row.event == "AUTONOMY_MODE_SET" || row.event == "WORKFLOW_STARTED"),
    );
    let graph = &wf.install.graph;

    let (units, unit_kind) = match &dag {
        Dag::Ok { units, .. } => (units, dag_kind(&dag, unit)),
        _ => {
            return Err(thrown(format!(
                "Unit \"{unit}\" is not in the authoritative unit DAG."
            )));
        }
    };
    if !units.iter().any(|known| known == unit) {
        return Err(thrown(format!(
            "Unit \"{unit}\" is not in the authoritative unit DAG."
        )));
    }
    let mut errors: Vec<String> = Vec::new();
    let enabled = construction_checkpoints_apply(wf, &state);
    if !enabled {
        errors.push(
            "Construction Checkpoints: enabled requires solo Units with an in-scope source-producing stage."
                .to_owned(),
        );
    }
    if stages.is_empty() {
        errors.push("No applicable per-unit Construction stages.".to_owned());
    }
    if workflow.is_none() {
        errors.push("A current, unambiguous WORKFLOW_STARTED record is required.".to_owned());
    }
    let autonomous = is_autonomous_mode(&state)
        && grant.is_some_and(|grant| {
            grant.event == "AUTONOMY_MODE_SET" && field(grant, "Mode") == Some("autonomous")
        });
    let human_required = kind == Kind::Skeleton || !autonomous;
    let mut floors: Vec<(String, String)> = Vec::new();
    let mut evidence: Vec<Value> = Vec::new();
    let unreadable_at = errors.len();
    let mut source_stages = 0usize;
    let mut source_kept_unread = 0usize;
    let mut rereview: Option<Map<String, Value>> = None;
    let mut recheckable = 0usize;
    let mut recheck_verdict: Option<String> = None;
    let mut recheck_changed = "code";
    let accepts = std::cell::OnceCell::new();
    let accepts_changes = || *accepts.get_or_init(|| guard_policy_accepts_changes(wf, &state));
    let reaches = |row: &ShardEvent| {
        stages
            .iter()
            .any(|slug| jump_reaches(&row.block, slug, graph))
    };
    let gate = only_latest(rows.iter().filter(|row| match row.event.as_str() {
        "WORKFLOW_STARTED" => true,
        "STAGE_JUMPED" => reaches(row),
        "GATE_APPROVED" | "GATE_REJECTED" => {
            if field(row, "Unit").is_some_and(|named| named != unit) {
                return false;
            }
            let listed = stages_in_row(row);
            if !stages.iter().any(|slug| listed.contains(&slug.as_str())) {
                return false;
            }
            row.event == "GATE_REJECTED" || field(row, "Checkpoint") == Some(kind.checkpoint())
        }
        _ => false,
    }));
    let asked = only_latest(rows.iter().filter(|row| {
        row.event == "DECISION_RECORDED"
            && field(row, "Checkpoint") == Some("Construction Unit Approval")
            && field(row, "Unit") == Some(unit)
            && field(row, "Kind") == Some(kind.word())
            && gate.is_none_or(|gate| definitely_before(gate, row))
    }));
    let asked_evidence = asked.and_then(|asked| read_approved(&asked.block, "Asked Evidence"));
    let gate_is_units_approval = |gate: Option<&ShardEvent>| {
        gate.is_some_and(|gate| gate.event == "GATE_APPROVED" && field(gate, "Unit") == Some(unit))
    };
    let recorded_evidence = asked_evidence.clone().or_else(|| {
        gate_is_units_approval(gate)
            .then(|| read_approved(&gate.expect("approved").block, "Approved Evidence"))
            .flatten()
    });
    let mut approved_evidence: Vec<(String, Value)> = Vec::new();
    let mut current: Vec<(String, Current)> = Vec::new();
    let verification = only_latest(rows.iter().filter(|row| {
        row.event == "CHECKPOINT_VERIFICATION_RECORDED"
            && field(row, "Unit") == Some(unit)
            && field(row, "Kind") == Some(kind.word())
    }));
    let not_finished_before = not_finished_reviews(verification);
    let not_finished_at = |slug: &str| {
        not_finished_before
            .iter()
            .find(|(known, _)| known == slug)
            .map(|(_, floor)| floor.as_str())
    };
    let mut not_finished: Vec<String> = Vec::new();
    let mut accepted: Vec<(&'static str, review_receipts::AcceptedChange)> = Vec::new();
    let mut unfinished_may_go_on = false;
    let mut ended_unfinished: Vec<String> = Vec::new();
    let may = std::cell::OnceCell::new();
    let over_allowed =
        || *may.get_or_init(|| person_may_approve_over_unfinished_review(wf, &state));
    let record = wf.record_dir();
    let read_record =
        |named: &review_rows::RecordRef| review_record::read(record.as_deref(), named);
    let project = wf.layout.project.to_string_lossy().into_owned();

    for slug in &stages {
        let Some(node) = wf.install.stage(slug) else {
            return Err(thrown(format!(
                "Unknown per-unit Construction stage \"{slug}\"."
            )));
        };
        let floor = crate::run_floor::latest(&rows, slug, true, Some(unit), false, graph);
        floors.push((slug.clone(), floor.clone()));
        let required =
            filter_produces_by_kind(stage::produces_kinds(node), &node.produces, unit_kind);
        if required.is_empty() {
            let mut entry = Map::new();
            entry.insert("slug".into(), slug.as_str().into());
            entry.insert("floor".into(), floor.as_str().into());
            entry.insert("applicable".into(), false.into());
            evidence.push(Value::Object(entry));
            continue;
        }
        let fingerprint_of = |unit: &str| {
            review_artifacts::fingerprint(
                wf,
                node,
                Some(unit),
                Some(Some(&state)),
                review_artifacts::Options {
                    require_required_artifacts: true,
                    merged_bolt_units: None,
                },
            )
        };
        let lifecycle =
            unit_lifecycle::snapshot(&rows, slug, &evidence_state, &fingerprint_of, true, graph);
        if lifecycle.skipped.iter().any(|(known, _)| known == unit) {
            continue;
        }
        let mut artifact = fingerprint_of(unit);
        if artifact.is_none() {
            errors.push(format!(
                "{slug}: required outputs are missing or unbindable."
            ));
        }
        let completion = only_latest(rows.iter().filter(|row| {
            matches!(
                row.event.as_str(),
                "UNIT_STARTED" | "UNIT_RESUMED" | "UNIT_PAUSED" | "UNIT_COMPLETED"
            ) && field(row, "Stage") == Some(slug.as_str())
                && field(row, "Unit") == Some(unit)
        }));
        if !lifecycle.receipts.iter().any(|known| known == unit)
            || completion.is_none_or(|row| row.event != "UNIT_COMPLETED")
            || completion.and_then(|row| field(row, "Run floor")) != Some(floor.as_str())
        {
            errors.push(format!(
                "{slug}: current Unit completion evidence is missing or stale."
            ));
        }

        let mut source_now: Option<String> = None;
        let mut claimed: Option<focus_evidence::source::unit::ClaimModel> = None;
        let mut claimed_sha = String::new();
        if stage::workspace_requires(node) {
            source_stages += 1;
            let rel = format!("construction/{unit}/{slug}/source-manifest.json");
            let bytes = std::fs::canonicalize(&root)
                .map_err(|err| EngineError::new(err.to_string()))
                .and_then(|anchor| links::target_in_chain(&anchor, &rel))
                .and_then(|path| files::read_regular(&path, "Unit source manifest"));
            match bytes {
                Err(_) => errors.push(format!("{slug}: source manifest is missing or unbindable.")),
                Ok(bytes) => match unit_source::read_manifest(wf, slug, unit) {
                    Err(Unread::NotPorted(what)) => bail!(
                        "The source manifest of unit \"{unit}\" in \"{slug}\" is behind {what}, and Focus does not read that yet: the unit's Construction checkpoint cannot be read."
                    ),
                    Err(Unread::Failed(_)) => {
                        errors.push(format!("{slug}: source manifest is missing or unbindable."));
                    }
                    Err(Unread::Refused(refusal)) => {
                        errors.push(format!("{slug}: {}", refusal.reason));
                    }
                    Ok(manifest) if manifest.raw_bytes_sha256 != committed_text_sha256(&bytes) => {
                        errors.push(format!("{slug}: source manifest changed while reading"));
                    }
                    Ok(manifest) => {
                        if let Some(listing) = listing {
                            source_now = Some(
                                unit_source_listing::fingerprint(
                                    listing,
                                    &manifest.model,
                                    &manifest.raw_bytes_sha256,
                                )
                                .map_err(EngineError::new)?,
                            );
                            claimed_sha = manifest.raw_bytes_sha256.clone();
                            claimed = Some(manifest.model);
                        }
                    }
                },
            }
        }
        let own_source = source_now.clone();
        let mut source = source_now;
        let mut kept_files: Option<Listing> = None;
        let review_class = if stage::reviewer(node).is_some() {
            resolve_review_class(wf, node, &state)
        } else {
            "none"
        };
        let mut review: Option<&ShardEvent> = None;
        let mut waived = false;
        let mut late_verdict = false;
        if review_class != "none" {
            let reviewer = stage::reviewer(node).unwrap_or_default();
            let window = review_attempt::window(wf, &evidence_state, node, all_rows.clone());
            let receipts = review_receipts::fresh(
                wf,
                &evidence_state,
                node,
                review_receipts::Options {
                    review_class: Some(review_class),
                    window: Some(&window),
                    source_state: Some(workspace.as_ref()),
                    ..review_receipts::Options::default()
                },
            )?;
            accepted.extend(
                receipts
                    .accepted_changes
                    .iter()
                    .filter(|change| change.unit.as_deref() == Some(unit))
                    .map(|change| ("review-receipt", change.clone())),
            );
            review = only_latest(rows.iter().filter(|row| {
                row.event == "REVIEW_COMPLETED"
                    && field(row, "Stage") == Some(slug.as_str())
                    && field(row, "Unit") == Some(unit)
                    && field(row, "Reviewer") == Some(reviewer)
            }));
            let preceding: Vec<ShardEvent> = review.map_or_else(Vec::new, |review| {
                rows.iter()
                    .filter(|row| definitely_before(row, review))
                    .cloned()
                    .collect()
            });
            let review_floor =
                crate::run_floor::latest(&preceding, slug, true, Some(unit), false, graph);
            let request = review.and_then(|review| {
                only_latest(preceding.iter().filter(|row| {
                    row.event == "REVIEW_REQUESTED"
                        && field(row, "Stage") == Some(slug.as_str())
                        && field(row, "Unit") == Some(unit)
                        && field(row, "Reviewer") == Some(reviewer)
                        && field(row, "Iteration") == field(review, "Iteration")
                }))
            });
            let binding: Option<RequestBinding> =
                request.and_then(|request| review_rows::request_binding(&request.block));
            late_verdict = match (review, request, gate) {
                (Some(review), Some(request), Some(gate)) => {
                    gate.event == "GATE_APPROVED"
                        && field(gate, "Unit") == Some(unit)
                        && field(gate, "Review") == Some("not finished")
                        && not_finished_at(slug) == Some(floor.as_str())
                        && definitely_before(request, gate)
                        && definitely_before(gate, review)
                }
                _ => false,
            };
            let reviewed_source = review
                .and_then(|review| field(review, "Unit Source Fingerprint"))
                .map(current_form);
            let source_kept = receipts.unit_source_kept.has(unit) && accepts_changes();
            if stage::workspace_requires(node)
                && reviewed_source.is_some()
                && reviewed_source != source
                && (source_kept
                    || (source.is_some()
                        && (receipts.unit_source_attributed.has(unit)
                            || (receipts.unit_source_moved.has(unit) && accepts_changes()))))
            {
                if source.is_none() && listing.is_none() {
                    source_kept_unread += 1;
                }
                source.clone_from(&reviewed_source);
            }
            let reviewed_artifact = review
                .and_then(|review| field(review, "Artifact Fingerprint"))
                .map(current_form);
            if artifact.is_some()
                && reviewed_artifact.is_some()
                && reviewed_artifact != artifact
                && receipts.unit_verdicts.has(unit)
                && accepts_changes()
            {
                artifact.clone_from(&reviewed_artifact);
            }
            let carries = |binding: &RequestBinding, review: &ShardEvent| {
                review_record::completion_carries_verified_review(
                    binding,
                    &review.block,
                    &read_record,
                )
            };
            let not_here = |binding: &RequestBinding, review: &ShardEvent| {
                review_rows::completion_matches_request(binding, &review.block)
                    && review_rows::record_ref(&review.block).is_some_and(|named| {
                        review_receipts::review_record_absent(record.as_deref(), &named.path)
                    })
            };
            let iteration_now = receipts
                .unit_iterations
                .get(unit)
                .map_or_else(|| "undefined".to_owned(), |n| num::to_string(*n));
            let review_missing = match (review, &binding) {
                (Some(review), Some(binding)) => {
                    !receipts.unit_verdicts.has(unit)
                        || (!carries(binding, review)
                            && !(accepts_changes() && not_here(binding, review)))
                        || receipts.unit_pending.has(unit)
                        || receipts.open_bolt_units.iter().any(|known| known == unit)
                        || review_floor != floor
                        || reviewed_artifact != artifact
                        || field(review, "Iteration") != Some(iteration_now.as_str())
                        || (stage::workspace_requires(node)
                            && (source.is_none()
                                || reviewed_source != source
                                || field(review, "Source Freshness Bypass").is_some()
                                || field(review, "Unit Source Binding Bypass").is_some()))
                }
                _ => true,
            };
            let pending = receipts.unit_pending.get(unit);
            if review_missing
                && pending.is_some_and(|pending| !pending.verification_failed)
                && (person_allows || not_finished_at(slug) == Some(floor.as_str()))
                && over_allowed()
            {
                not_finished.push(slug.clone());
                waived = true;
            } else if review_missing {
                errors.push(format!(
                    "{slug}: current artifact/source-bound terminal review evidence is required."
                ));
                let record_not_here = match (review, &binding) {
                    (Some(review), Some(binding)) => {
                        !accepts_changes() && !carries(binding, review) && not_here(binding, review)
                    }
                    _ => false,
                };
                let changed = receipts.unit_source_moved.get(unit).copied().or_else(|| {
                    review
                        .filter(|review| {
                            field(review, "Artifact Fingerprint").map(current_form) != artifact
                                || (receipts.unit_stale.has(unit) && listing.is_some())
                        })
                        .and_then(|_| receipts.unit_stale_progress.get(unit).copied())
                });
                let retry_pending = changed.is_none() && record_not_here;
                let moved = changed.or_else(|| {
                    retry_pending.then(|| review_receipts::StaleProgress {
                        next_iteration: receipts
                            .unit_pending
                            .get(unit)
                            .map(|pending| pending.iteration)
                            .or_else(|| receipts.unit_iterations.get(unit).copied())
                            .unwrap_or(1.0),
                        recovery_spent: false,
                    })
                });
                let latest_request = only_latest(rows.iter().filter(|row| {
                    row.event == "REVIEW_REQUESTED"
                        && field(row, "Stage") == Some(slug.as_str())
                        && field(row, "Unit") == Some(unit)
                        && field(row, "Reviewer") == Some(reviewer)
                        && !field(row, "Workflow").is_some_and(|w| w.starts_with("single-stage:"))
                }));
                let requested_this_run = latest_request.is_some_and(|latest| {
                    let before: Vec<ShardEvent> = rows
                        .iter()
                        .filter(|row| definitely_before(row, latest))
                        .cloned()
                        .collect();
                    crate::run_floor::latest(&before, slug, true, Some(unit), false, graph) == floor
                });
                let command = |iteration: f64, retry: bool| {
                    request_command(
                        wf,
                        &ReviewCommand {
                            project_dir: &project,
                            stage: slug,
                            reviewer,
                            unit: Some(unit),
                            single: false,
                            iteration,
                            retry_pending: retry,
                        },
                        crate::guard_refusal::platform_shell(),
                    )
                };
                let ask = |iteration: f64, retry: bool| {
                    let mut asked = Map::new();
                    asked.insert("stage".into(), slug.as_str().into());
                    asked.insert("reviewer".into(), reviewer.into());
                    asked.insert("iteration".into(), number(iteration));
                    asked.insert("command".into(), command(iteration, retry).into());
                    asked
                };
                if requested_this_run
                    && review.is_some()
                    && moved.is_some_and(|moved| !moved.recovery_spent)
                    && (!receipts.unit_pending.has(unit) || retry_pending)
                {
                    recheckable += 1;
                    if rereview.is_none() {
                        rereview = Some(ask(moved.expect("moved").next_iteration, retry_pending));
                    }
                } else if let Some(pending) = pending {
                    let iteration = if pending.state == PendingState::RepairRequired {
                        pending.iteration + 1.0
                    } else {
                        pending.iteration
                    };
                    recheckable += 1;
                    if rereview.is_none() {
                        let mut asked =
                            ask(iteration, pending.state == PendingState::RetryRequired);
                        let no_verdict =
                            receipts.awaiting_verdict.has(unit) || pending.did_not_finish;
                        asked.insert(
                            "unfinished".into(),
                            if no_verdict {
                                "no-verdict"
                            } else {
                                "not-ready"
                            }
                            .into(),
                        );
                        rereview = Some(asked);
                        unfinished_may_go_on = !pending.verification_failed;
                    }
                } else if !requested_this_run
                    && !receipts.open_bolt_units.iter().any(|known| known == unit)
                {
                    let window = review_attempt::window(wf, &state, node, all_rows.clone());
                    let counted = review_attempt::accounting(
                        &window,
                        &state,
                        &Reviewed {
                            slug,
                            per_unit: stage::has_unit_marker(node),
                            workspace_requires: stage::workspace_requires(node),
                            reviewer,
                            unit: Some(unit),
                            workflow: None,
                        },
                        graph,
                        &|named| review_record::read(record.as_deref(), named),
                    )
                    .map_err(EngineError::new)?;
                    #[allow(clippy::cast_precision_loss)]
                    let iteration = counted.request_count as f64 + 1.0;
                    recheckable += 1;
                    if rereview.is_none() {
                        let mut asked = ask(iteration, false);
                        asked.insert("first".into(), true.into());
                        rereview = Some(asked);
                    }
                }
            } else if review.is_some_and(|review| {
                review_completion_did_not_finish(record.as_deref(), &review.block)
            }) {
                ended_unfinished.push(slug.clone());
            } else if let Some(request) =
                request.filter(|request| field(request, "Recovery") == Some("stale-receipt"))
            {
                let prior = only_latest(preceding.iter().filter(|row| {
                    row.event == "REVIEW_COMPLETED"
                        && definitely_before(row, request)
                        && field(row, "Stage") == Some(slug.as_str())
                        && field(row, "Unit") == Some(unit)
                        && field(row, "Reviewer") == Some(reviewer)
                }));
                if let Some(prior) = prior {
                    recheck_verdict = review
                        .and_then(|review| field(review, "Verdict"))
                        .map(str::to_owned);
                    if field(prior, "Artifact Fingerprint")
                        != field(request, "Artifact Fingerprint")
                    {
                        recheck_changed = "documents";
                    }
                }
            }
        }
        if review_class == "none" || waived {
            let recorded = in_current_form(
                recorded_evidence
                    .as_deref()
                    .and_then(|recorded| approved_of(recorded, slug)),
            );
            if let (Some(recorded), Some(now)) = (recorded, artifact.as_deref())
                && recorded.floor.as_deref() == Some(floor.as_str())
                && source.is_some() == stage::workspace_requires(node)
                && recorded.source.is_some() == source.is_some()
                && (recorded.artifact != now || recorded.source != source)
                && accepts_changes()
            {
                accepted.push((
                    "construction-unit",
                    approved_work_change(
                        slug,
                        unit,
                        &recorded,
                        now,
                        source.as_deref(),
                        claimed.as_ref().map(|model| (model, claimed_sha.as_str())),
                        listing,
                        asked_evidence.is_some(),
                    ),
                ));
                artifact = Some(recorded.artifact);
                source = recorded.source;
                kept_files = recorded.files;
            }
        }
        let files_now: Option<Listing> = match &source {
            None => None,
            Some(_) if source == own_source => match (&claimed, listing) {
                (Some(model), Some(listing)) => Some(unit_source_listing::restrict(listing, model)),
                _ => kept_files.clone(),
            },
            Some(_) => kept_files.clone(),
        };
        let mut pair = vec![
            artifact.clone().map_or(Value::Null, Value::String),
            source.clone().map_or(Value::Null, Value::String),
        ];
        if let (Some(files), Some(_)) = (&files_now, &source)
            && files.len() <= APPROVED_FILES_CAP
        {
            let mut listed = Map::new();
            for (key, entry) in files.iter() {
                listed.insert(key.to_owned(), entry.into());
            }
            pair.push(Value::Object(listed));
        }
        approved_evidence.push((slug.clone(), Value::Array(pair)));
        current.push((
            slug.clone(),
            Current {
                artifact: artifact.clone(),
                source: source.clone(),
            },
        ));
        let mut entry = Map::new();
        entry.insert("slug".into(), slug.as_str().into());
        entry.insert("floor".into(), floor.as_str().into());
        entry.insert(
            "artifact".into(),
            artifact.clone().map_or(Value::Null, Value::String),
        );
        entry.insert(
            "source".into(),
            source.clone().map_or(Value::Null, Value::String),
        );
        entry.insert("review_class".into(), review_class.into());
        entry.insert(
            "reviewer".into(),
            if review_class == "none" {
                Value::Null
            } else {
                stage::reviewer(node).map_or(Value::Null, Value::from)
            },
        );
        entry.insert(
            "review_verdict".into(),
            match review {
                Some(review) if !late_verdict => {
                    field(review, "Verdict").map_or(Value::Null, Value::from)
                }
                _ => Value::Null,
            },
        );
        evidence.push(Value::Object(entry));
    }
    if listing.is_none() && (source_stages == 0 || source_kept_unread < source_stages) {
        errors.insert(
            unreadable_at,
            "The Unit's source boundary cannot be fingerprinted.".to_owned(),
        );
    }
    if source_stages == 0 {
        errors.push("No applicable stage supplies the Unit's source manifest.".to_owned());
    }
    if errors.len() != recheckable {
        rereview = None;
    }
    let record_rel = {
        let host = focus_js::path::Flavour::host();
        let relative = focus_js::path::relative(host, &project, &project, &root.to_string_lossy());
        relative.replace('\\', "/")
    };
    let older_record = record_rel.replace('/', "\\");
    let workflow_digest = workflow.map_or(Value::Null, |start| {
        digest(&Value::String(start.block.clone())).into()
    });
    let fingerprint_for = |record: &str, stages_evidence: &[Value]| {
        let mut value = Map::new();
        value.insert("version".into(), 1.into());
        value.insert("intent".into(), intent.as_str().into());
        value.insert("record".into(), record.into());
        value.insert("kind".into(), kind.word().into());
        value.insert("unit".into(), unit.into());
        value.insert(
            "unit_kind".into(),
            unit_kind.map_or(Value::Null, Value::from),
        );
        value.insert("workflow".into(), workflow_digest.clone());
        value.insert("claim".into(), Value::Object(Map::new()));
        value.insert("stages".into(), Value::Array(stages_evidence.to_vec()));
        digest(&Value::Object(value))
    };
    let fresh = fingerprint_for(&record_rel, &evidence);
    let raw_value = |value: &Value| match value {
        Value::String(text) => Value::String(raw_form(text).unwrap_or_else(|| text.clone())),
        other => other.clone(),
    };
    let raw_evidence: Vec<Value> = evidence
        .iter()
        .map(|entry| match entry {
            Value::Object(map) if map.contains_key("artifact") => {
                let mut map = map.clone();
                let artifact = raw_value(&map["artifact"]);
                let source = raw_value(&map["source"]);
                map.insert("artifact".into(), artifact);
                map.insert("source".into(), source);
                Value::Object(map)
            }
            other => other.clone(),
        })
        .collect();
    let mut older_forms: Vec<String> = vec![
        fingerprint_for(&older_record, &evidence),
        fingerprint_for(&record_rel, &raw_evidence),
        fingerprint_for(&older_record, &raw_evidence),
    ];
    older_forms.retain(|form| *form != fresh);
    let kept = fingerprint_kept_over_scope_change(
        &rows, workflow, unit, kind, &fresh, &stages, &current, &floors,
    );
    let fingerprint = match kept {
        Some(kept) if !older_forms.contains(&kept) => kept,
        _ => fresh,
    };
    let is_fingerprint = |value: Option<&str>| {
        value.is_some_and(|value| {
            value == fingerprint || older_forms.iter().any(|form| form == value)
        })
    };
    let proof_rel = format!("{PROOF_DIR}/{unit}/{}.json", kind.word());
    let proof = read_proof(&root, &proof_rel)?;
    let ready = errors.is_empty();
    let last_floor = stages
        .last()
        .and_then(|last| floors.iter().find(|(slug, _)| slug == last))
        .map(|(_, floor)| floor.clone());
    let command_sha = verification_command.as_ref().map(|(_, sha)| sha.as_str());
    let verified_with = |sha: Option<&str>, proof: Option<&Map<String, Value>>| -> bool {
        let (Some(sha), Some(proof), Some(row)) = (sha, proof, verification) else {
            return false;
        };
        let text = |name: &str| proof.get(name).and_then(Value::as_str);
        ready
            && text("kind") == Some(kind.word())
            && text("unit") == Some(unit)
            && text("command_sha256") == Some(sha)
            && is_fingerprint(text("fingerprint"))
            && proof.get("verified") == Some(&Value::Bool(true))
            && proof.get("evidence_unchanged") == Some(&Value::Bool(true))
            && proof.get("exit_code").and_then(Value::as_f64) == Some(0.0)
            && proof.get("signal") == Some(&Value::Null)
            && proof.get("error") == Some(&Value::Null)
            && text("finished_at").is_some()
            && field(row, "Run floor") == last_floor.as_deref()
            && field(row, "Verification Id") == text("id")
            && is_fingerprint(field(row, "Fingerprint"))
            && field(row, "Command SHA-256") == Some(sha)
            && field(row, "Verified") == Some("true")
    };
    let proof_map = proof.as_ref().and_then(Value::as_object);
    let verified_now = verified_with(command_sha, proof_map);
    let joined = stages.join(", ");
    let gate_approved_with = |sha: Option<&str>| -> bool {
        let (Some(gate), Some(sha)) = (gate, sha) else {
            return false;
        };
        gate.event == "GATE_APPROVED"
            && field(gate, "Unit") == Some(unit)
            && field(gate, "Stage") == stages.last().map(String::as_str)
            && field(gate, "Stages") == Some(joined.as_str())
            && field(gate, "Gate Scope") == Some("unit-end")
            && is_fingerprint(field(gate, "Fingerprint"))
            && field(gate, "Verification Command SHA-256") == Some(sha)
            && field(gate, "Run floor") == last_floor.as_deref()
            && (field(gate, "User Input") == Some("Approve")
                || (kind != Kind::Skeleton && field(gate, "Autonomous") == Some("true")))
    };
    let proof_sha = proof_map
        .and_then(|proof| proof.get("command_sha256"))
        .and_then(Value::as_str);
    let gate_approved = gate_approved_with(proof_sha);
    let mut verified = verified_now || (gate_approved && verified_with(proof_sha, proof_map));
    let mut approved = verified && gate_approved;
    let mut restored: Option<Value> = None;
    if !approved
        && proof.is_none()
        && let Some(row) = verification
        && proof_file_absent(&root, &proof_rel)?
        && let Some(committed) = proof_from_verification_row(&row.block, kind, unit)
    {
        let sha = committed.get("command_sha256").and_then(Value::as_str);
        if gate_approved_with(sha) && verified_with(sha, Some(&committed)) {
            verified = true;
            approved = true;
            let mut proof = Map::new();
            proof.insert("version".into(), 4.into());
            for (key, value) in &committed {
                proof.insert(key.clone(), value.clone());
            }
            proof.insert(
                "command_label".into(),
                match &verification_command {
                    Some((label, now)) if Some(now.as_str()) == sha => label.as_str().into(),
                    _ => "".into(),
                },
            );
            proof.insert(
                "started_at".into(),
                committed
                    .get("finished_at")
                    .filter(|v| !v.is_null())
                    .cloned()
                    .unwrap_or_else(|| "recorded".into()),
            );
            proof.insert("stdout_bytes".into(), 0.into());
            proof.insert("stderr_bytes".into(), 0.into());
            for key in [
                "stdout_sha256",
                "stderr_sha256",
                "stdout_tail",
                "stderr_tail",
            ] {
                proof.insert(key.into(), "".into());
            }
            restored = Some(Value::Object(proof));
        }
    }
    if !approved
        && approval_kept_over_scope_change(&rows, workflow, unit, &stages, &current, &floors)
    {
        approved = true;
    }
    let approved_before = gate.is_some_and(|gate| {
        gate.event == "GATE_APPROVED"
            && field(gate, "Unit") == Some(unit)
            && field(gate, "Run floor") == last_floor.as_deref()
    });
    let redone = approved_before
        && gate.is_some_and(|gate| {
            rows.iter().any(|row| {
                row.event == "ARTIFACT_REUSED"
                    && field(row, "Decision") == Some("redo")
                    && stages
                        .iter()
                        .any(|slug| slug == field(row, "Stage").unwrap_or(""))
                    && reuse_is_for_unit(row, unit)
                    && definitely_before(gate, row)
            })
        })
        && accepts_changes();
    let rechecked = match &recheck_verdict {
        Some(verdict) if !approved && !(recheck_changed == "documents" && !approved_before) => {
            let mut rechecked = Map::new();
            rechecked.insert("verdict".into(), verdict.as_str().into());
            rechecked.insert("approved_before".into(), approved_before.into());
            rechecked.insert("changed".into(), recheck_changed.into());
            if redone {
                rechecked.insert("redone".into(), true.into());
            }
            Value::Object(rechecked)
        }
        _ => Value::Null,
    };
    let unfinished_stages: Vec<String> = stages
        .iter()
        .filter(|slug| not_finished.contains(slug) || ended_unfinished.contains(slug))
        .cloned()
        .collect();

    let mut out = Map::new();
    out.insert("kind".into(), kind.word().into());
    out.insert("unit".into(), unit.into());
    out.insert("stages".into(), stages.clone().into());
    out.insert("fingerprint".into(), fingerprint.as_str().into());
    out.insert("verified".into(), verified.into());
    out.insert("approved".into(), approved.into());
    out.insert("human_required".into(), human_required.into());
    out.insert("enabled".into(), enabled.into());
    out.insert("ready".into(), ready.into());
    out.insert("errors".into(), errors.clone().into());
    out.insert(
        "verification_command".into(),
        verification_command
            .as_ref()
            .map_or(Value::Null, |(label, _)| label.as_str().into()),
    );
    out.insert(
        "command_authorized".into(),
        verification_command.is_some().into(),
    );
    if !unfinished_stages.is_empty() {
        let mut said = Map::new();
        said.insert("stages".into(), unfinished_stages.clone().into());
        if not_finished.is_empty() {
            said.insert(
                "question".into(),
                format!(
                    "Approve {unit}? Its {} did not finish.",
                    reviews_named(wf, &unfinished_stages)
                )
                .into(),
            );
        } else {
            said.insert("approved_in_words".into(), true.into());
        }
        out.insert("review_not_finished".into(), Value::Object(said));
    }
    out.insert(
        "run_floor".into(),
        last_floor
            .unwrap_or_else(|| "unstarted#0".to_owned())
            .into(),
    );
    out.insert(
        "run_floors".into(),
        Value::Object(
            floors
                .iter()
                .map(|(slug, floor)| (slug.clone(), floor.as_str().into()))
                .collect(),
        ),
    );
    out.insert(
        "proof_path".into(),
        format!("{}/{proof_rel}", root.to_string_lossy()).into(),
    );
    out.insert(
        "verification".into(),
        proof.or(restored).unwrap_or(Value::Null),
    );
    let rereview_unfinished = rereview
        .as_ref()
        .is_some_and(|step| step.contains_key("unfinished"));
    out.insert(
        "rereview".into(),
        rereview.map_or(Value::Null, Value::Object),
    );
    out.insert("rechecked".into(), rechecked);
    if asked.is_some() && !approved {
        out.insert("asked".into(), true.into());
    }
    let approved_evidence =
        json::stringify(&Value::Object(approved_evidence.into_iter().collect()));
    let over_allowed = rereview_unfinished && unfinished_may_go_on && over_allowed();
    Ok(Snapshot {
        result: Value::Object(out),
        root,
        state,
        verification_command,
        accepted,
        over_allowed,
        waived_stages: not_finished,
        approved_evidence,
    })
}

fn number(value: f64) -> Value {
    json::parse(&num::to_string(value)).unwrap_or(Value::Null)
}

fn dag_kind<'a>(dag: &'a Dag, unit: &str) -> Option<&'a str> {
    match dag {
        Dag::Ok {
            unit_kinds: Some(kinds),
            ..
        } => kinds
            .iter()
            .find(|(name, _)| name == unit)
            .map(|(_, kind)| kind.as_str()),
        _ => None,
    }
}
