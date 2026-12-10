//! The guard chain a lifecycle action passes before it changes anything.
//!
//! Listed once, so the enforcing transition and the router that previews
//! it (M5) see the same refusal: the workflow is not archived; the stage's
//! declared artifacts exist, and a code-producing stage left source work;
//! the stage's summary confirmation, its reviewer's receipt and its
//! pipeline's handoffs are recorded when owed; and its Construction
//! checkpoints are approved.
//!
//! The evidence checks read `aidlc-log` records. The summary confirmation
//! is weighed ([`crate::summary_evidence`]): one that is not there, or no
//! longer the current one, is a guard's refusal, and a change the Guard
//! Policy keeps is recorded and said once, on a line of its own before the
//! command's answer ([`Workflow::say_change_notices`]). A pipeline's
//! handoffs are weighed ([`crate::pipeline_evidence`]): each link of the
//! chain with no receipt of this attempt that counts is owed, and the
//! refusal is a guard's. And the reviewer's receipt is weighed for a stage
//! reviewed as one ([`crate::review_receipts`]): a terminal verdict of the
//! current attempt over the outputs as they are lets the stage through; a
//! request with no verdict, a verdict over other bytes, a recovery pending
//! or spent and a record that cannot be verified are each a guard's
//! refusal; and the person's own approval goes over a review that did not
//! finish, unless their team keeps the policy strict ([`PersonApproval`]).
//! A stage that runs for each unit, or that writes source code, owes a
//! review weighed against the units' rows and claims: both are refused by
//! name until units arrive, as a Construction stage is one step earlier
//! (its checkpoints, units and swarms are M4). What an approval records
//! of a review it went over comes with the findings a gate records
//! (slice 3e-v).
//!
//! # What no check tells apart
//!
//! In the reviewer's precondition: two readings it hands over, which the reader
//! would take the same: the review class given to the receipts (they
//! resolve it as the precondition does), and the receipts given to the
//! guard's attempt (it reads them with the same class). The paths of a
//! change after a review: the receipts name them only where the source
//! changed, which a stage that writes source code owes and is refused by
//! name; for an output they are never known. And the person's
//! approval carried by `approve`: with it the approval ends in the
//! findings' refusal by name, without it in the reviewer's, where upstream
//! approves; which of the two Focus says is a test of the command, since
//! no comparison holds either (`what_a_gate_cannot_weigh_yet_is_refused_by_name`).
//!
//! Three things in the summary's admission, each said here because a
//! mutant of it survives the differential:
//!
//! - **The state handed to the evidence.** Every caller hands over the
//!   state it has just read or just written, so an evidence that read the
//!   file again would read the same text.
//! - **The unit of a change the policy kept.** A transition asks for the
//!   stage's evidence, and a stage that runs for each unit and owes a
//!   confirmation is refused by name one reader earlier
//!   ([`crate::summary_evidence`]): the unit is always none until units
//!   arrive.
//! - **The check repeated under the lock at an approval.** Upstream
//!   weighs the summary before the lock, again under it, and a third time
//!   in the chain every completion passes; when the revision backstop
//!   fires, once more after its rows. Within one process the first
//!   answer is every later one: the repeats are for a second process
//!   that changes the record between the check and the lock. What the
//!   first one decides alone is the order of the refusals before the
//!   lock, which is compared (`gates/summary_unconfirmed_ahead_of_*`).
//!
//! The rows of a change the policy keeps are written under the workspace
//! lock. A check that runs before its transition takes the lock (upstream
//! checks a gate's opening and its approval once outside the lock and once
//! under it) takes the lock for those rows and lets go of it; under the
//! lock the transition hands its own over, because the lock is not taken
//! twice by one process.
//!
//! A guard that refuses carries its code and the invariant it holds. The
//! error's message is the sentence; the refusal, evaluated on the attempt
//! as the guard sees it, rides on the error for the tool's entry point to
//! print with its recovery question and to count in the series of the
//! stage ([`crate::guard_series`]).
//!
//! Mirrors `admitStageAction`, `verifyGateOpeningGuards`,
//! `verifyStageArtifacts`, `verifySummaryConfirmationPrecondition`,
//! `verifyReviewerPrecondition`, `verifyPipelineLinkPrecondition`,
//! `verifyConstructionCheckpointPrecondition`, `artifactGuardDisabled`
//! and `refuseStateGuard` in `aidlc-state.ts`, and `summaryConfirmationOwed`,
//! `resolveReviewClass`, `resolveCeremony` and `reviewerGateGuardDisabled`
//! in `aidlc-lib.ts`.

use focus_graph::runtime::Stage;
use focus_guards::workflow::Guards;
use focus_js::re;
use focus_js::text::trim;
use focus_js::{EngineError, Result, bail};
use focus_state::fields::get_field;
use focus_state::progress::{CheckboxState, parse_checkboxes};
use focus_workspace::lock::WorkspaceLock;
use focus_workspace::settings::Places;
use focus_workspace::{Layout, env};

use crate::artifacts::{self, produces_artifacts_exist, workspace_has_work};
use crate::change_control::{self, Accepted};
use crate::review_receipts::{self, Baseline, PendingState, Receipts};
use crate::stage;
use crate::summary_evidence::{self, Evidence};
use crate::workflow::Workflow;
use focus_evidence::source::listing;
use focus_evidence::source::unit;

/// What the action is: closing the stage, or opening its approval gate.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Action {
    Complete,
    PresentApprovalGate,
}

impl Action {
    /// `reviewerPreconditionPrefix`.
    fn prefix(self, slug: &str) -> String {
        match self {
            Self::Complete => format!("Cannot complete \"{slug}\""),
            Self::PresentApprovalGate => format!("Cannot present \"{slug}\" for approval"),
        }
    }
}

/// `resolveProjectFlag`: the environment, else the settings files.
fn project_flag(layout: &Layout, name: &str) -> Option<String> {
    Places::of(&layout.project)
        .flag(&env::full_name(name), &|variable| {
            std::env::var(variable).ok()
        })
        .ok()
        .flatten()
}

/// `artifactGuardDisabled`.
#[must_use]
pub fn artifact_guard_disabled(layout: &Layout) -> bool {
    project_flag(layout, "SKIP_ARTIFACT_GUARD").as_deref() == Some("1")
}

/// `reviewerGateGuardDisabled`: the environment alone.
#[must_use]
pub fn reviewer_gate_guard_disabled() -> bool {
    env::var("SKIP_REVIEWER_GATE_GUARD").as_deref() == Some("1")
}

/// `assertWorkflowNotArchived`.
///
/// # Errors
///
/// The state's `Status` is `Archived`.
pub fn assert_not_archived(state: &str, operation: &str) -> Result<()> {
    if get_field(state, "Status") == Some("Archived") {
        bail!(
            "Workflow is Archived, so {operation} is refused. Bring it back first with `/focus intent unarchive <name>`."
        );
    }
    Ok(())
}

impl Action {
    /// The action as a refusal names it (`ReviewerPreconditionAction`).
    pub(crate) fn word(self) -> &'static str {
        match self {
            Self::Complete => "complete",
            Self::PresentApprovalGate => "present-approval-gate",
        }
    }
}

/// `refuseStateGuard`: a guard's refusal, with its reason code and the
/// invariant it holds: the sentence is the error's message, and the
/// refusal rides on it for the tool's entry point to print with its
/// recovery question ([`crate::guard_series::printed`]).
fn guard_refusal(
    wf: &Workflow,
    stage: &Stage,
    action: Action,
    code: &str,
    invariant: &str,
    message: &str,
) -> EngineError {
    let state = match wf.read_state() {
        Ok(state) => state,
        Err(error) => return error,
    };
    crate::guard_series::guard_refused(
        wf,
        &state,
        stage,
        crate::guard_series::Refused {
            code,
            blocked_action: action.word(),
            invariant,
            user_message: message,
            unit: None,
        },
        crate::guard_attempt::Options::default(),
    )
}

/// `verifyStageArtifacts`: the declared artifacts exist, and a
/// code-producing stage has source work.
///
/// # Errors
///
/// `REQUIRED_ARTIFACTS_MISSING` or `REQUIRED_SOURCE_WORK_MISSING`.
pub fn verify_stage_artifacts(wf: &Workflow, stage: &Stage, action: Action) -> Result<()> {
    if artifact_guard_disabled(&wf.layout) {
        return Ok(());
    }
    if !produces_artifacts_exist(wf, stage)? {
        return Err(guard_refusal(
            wf,
            stage,
            action,
            "REQUIRED_ARTIFACTS_MISSING",
            "Every applicable required output exists before certification.",
            &format!(
                "{}: none of its declared artifacts exist under the intent's record directory. The stage protocol requires {} to produce output before the gate. Produce the artifacts before completing. (declared: {})",
                action.prefix(&stage.slug),
                stage::name(stage),
                if stage.produces.is_empty() {
                    "none".to_owned()
                } else {
                    stage.produces.join(", ")
                }
            ),
        ));
    }
    if stage::workspace_requires(stage) && !workspace_has_work(wf)? {
        return Err(guard_refusal(
            wf,
            stage,
            action,
            "REQUIRED_SOURCE_WORK_MISSING",
            "A workspace-producing stage contains application source work.",
            &format!(
                "{}: it is a code-producing stage (workspace_requires) but no source work is evident outside the focus/ workspace tree. In a git workspace this means no uncommitted change and no code in the last commit; otherwise no source file exists. Planning docs alone do not satisfy {} - write the code to the workspace (a source change not committed yet counts, as does code in the last commit), or the person can choose Request Changes and say what is missing.",
                action.prefix(&stage.slug),
                stage::name(stage)
            ),
        ));
    }
    Ok(())
}

/// `parseCeremonyStateLine`: `on` or `off`, read off a state line.
fn ceremony_state_value(raw: Option<&str>) -> Option<&'static str> {
    let raw = trim(raw?);
    let found = re::find(r"^(on|off)\b(?:\s*\((.*)\))?\s*$", "i", raw)?;
    match re::group(raw, &found, 1)?.to_lowercase().as_str() {
        "on" => Some("on"),
        _ => Some("off"),
    }
}

/// `resolveCeremony(...).value`: the kill switch `switch`, else the
/// state's line `field`, else the scope's setting for `key`, else on.
#[must_use]
pub fn ceremony_setting(
    wf: &Workflow,
    state: &str,
    key: &str,
    field: &str,
    switch: &str,
) -> &'static str {
    ceremony_setting_of(
        wf,
        get_field(state, "Scope"),
        Some(state),
        key,
        field,
        switch,
    )
}

/// [`ceremony_setting`] for a caller that names the scope itself and may
/// have no state: a stage run by itself reads the scope its own attempt
/// recorded and never the main workflow's settings.
#[must_use]
pub fn ceremony_setting_of(
    wf: &Workflow,
    scope: Option<&str>,
    state: Option<&str>,
    key: &str,
    field: &str,
    switch: &str,
) -> &'static str {
    if project_flag(&wf.layout, switch).as_deref() == Some("1") {
        return "off";
    }
    if let Some(value) = state.and_then(|state| ceremony_state_value(get_field(state, field))) {
        return value;
    }
    let scope = scope
        .map(|scope| trim(scope).to_lowercase())
        .unwrap_or_default();
    match wf.install.definition(&scope) {
        Some(definition) if definition.meta.ceremony_setting(key) == "off" => "off",
        _ => "on",
    }
}

/// The `summary_confirmation` ceremony's setting.
#[must_use]
pub fn summary_confirmation_setting(wf: &Workflow, state: &str) -> &'static str {
    ceremony_setting(
        wf,
        state,
        "summary_confirmation",
        "Summary Confirmation",
        "DISABLE_SUMMARY_CONFIRMATION",
    )
}

/// `summaryConfirmationOwed`: whether the stage owes a summary confirmation.
#[must_use]
pub fn summary_confirmation_owed(wf: &Workflow, stage: &Stage, state: &str) -> bool {
    summary_confirmation_owed_of(wf, stage, Some(state), None)
}

/// [`summary_confirmation_owed`] for a caller that may have no state and
/// may name the scope itself, as a stage run by itself does.
#[must_use]
pub fn summary_confirmation_owed_of(
    wf: &Workflow,
    stage: &Stage,
    state: Option<&str>,
    scope: Option<&str>,
) -> bool {
    if project_flag(&wf.layout, "SKIP_SUMMARY_CONFIRMATION_GUARD").as_deref() == Some("1") {
        return false;
    }
    let scope = scope.or_else(|| get_field(state.unwrap_or_default(), "Scope"));
    if ceremony_setting_of(
        wf,
        scope,
        state,
        "summary_confirmation",
        "Summary Confirmation",
        "DISABLE_SUMMARY_CONFIRMATION",
    ) == "off"
    {
        return false;
    }
    if stage.phase == "initialization" {
        return false;
    }
    if stage.phase == "construction" && state.is_some_and(is_autonomous_mode) {
        return false;
    }
    stage::summary_confirmation(stage).is_some()
}

/// `isAutonomousMode`.
pub fn is_autonomous_mode(state: &str) -> bool {
    get_field(state, "Construction Autonomy Mode").map(trim) == Some("autonomous")
}

/// `observeChangeControl`: a check of the admission read the Guard Policy,
/// because something had changed after an approval. The transition reads
/// it again as the one that changes things (a move of the policy is
/// recorded), records the changes the check let through, and says them
/// once, on a line of their own.
///
/// `held` is the workspace lock when the caller holds it; a check that
/// runs before the transition takes the lock takes it for these rows.
///
/// # Errors
///
/// The policy cannot be read, or a row cannot be written.
fn observe_change_control(
    wf: &Workflow,
    held: Option<&WorkspaceLock>,
    state: &str,
    accepted: &[Accepted<'_>],
) -> Result<()> {
    let taken;
    let held = match held {
        Some(held) => held,
        None => {
            taken = wf.lock("recording what the Guard Policy let through")?;
            &taken
        }
    };
    change_control::governed_guard_policy(wf, held, state)?;
    let notices = change_control::record_accepted_changes(wf, held, accepted)?;
    wf.say_change_notices(&notices);
    Ok(())
}

/// `verifySummaryConfirmationPrecondition`: the stage's outputs descend
/// from a summary confirmation a person gave and that is still the current
/// one, when the stage owes one.
///
/// # Errors
///
/// The confirmation is not there or no longer current: a guard's refusal,
/// with the summary's coverage. Or the evidence cannot be read.
pub fn verify_summary_confirmation(
    wf: &Workflow,
    held: Option<&WorkspaceLock>,
    stage: &Stage,
    state: &str,
) -> Result<()> {
    let evidence = summary_evidence::check(
        wf,
        stage,
        summary_evidence::Asked {
            workflow: None,
            state: Some(state),
            scope: None,
            unit: None,
        },
    )?;
    let (Evidence::Ok {
        change_control_read,
        ..
    }
    | Evidence::Refused {
        change_control_read,
        ..
    }) = &evidence;
    if *change_control_read {
        let accepted: Vec<Accepted<'_>> = match &evidence {
            Evidence::Ok {
                accepted_changes, ..
            } => accepted_changes
                .iter()
                .map(|change| Accepted {
                    checkpoint: "summary-confirmation",
                    stage: &change.stage,
                    unit: change.unit.as_deref(),
                    changed: Some(&change.changed),
                    recorded: &change.recorded,
                    current: &change.current,
                    notice: &change.notice,
                })
                .collect(),
            Evidence::Refused { .. } => Vec::new(),
        };
        observe_change_control(wf, held, state, &accepted)?;
    }
    let Evidence::Refused {
        code,
        message,
        coverage,
        ..
    } = &evidence
    else {
        return Ok(());
    };
    Err(crate::guard_series::guard_refused(
        wf,
        state,
        stage,
        crate::guard_series::Refused {
            code,
            blocked_action: "summary-confirmation",
            invariant: SUMMARY_INVARIANT,
            user_message: message,
            unit: None,
        },
        crate::guard_attempt::Options {
            summary_coverage: Some((*coverage).into()),
            ..Default::default()
        },
    ))
}

/// The invariant the summary's admission holds.
pub const SUMMARY_INVARIANT: &str =
    "Generated outputs descend from a current human-backed summary confirmation.";

/// `resolveReviewClass`: the stage's class, capped by the state's
/// `Review Override` or the scope's `review_cap`.
#[must_use]
pub fn resolve_review_class(wf: &Workflow, stage: &Stage, state: &str) -> &'static str {
    let as_class = |value: Option<&str>| -> Option<&'static str> {
        match value? {
            "none" => Some("none"),
            "advisory" => Some("advisory"),
            "adversarial" => Some("adversarial"),
            _ => None,
        }
    };
    let rank = |class: &str| match class {
        "none" => 0,
        "advisory" => 1,
        _ => 2,
    };
    let Some(declared) = as_class(Some(stage::review_class(stage).unwrap_or("adversarial"))) else {
        return "none";
    };
    let scope = get_field(state, "Scope").unwrap_or("");
    let cap = as_class(get_field(state, "Review Override")).or_else(|| {
        as_class(
            wf.install
                .definition(scope)
                .and_then(|definition| definition.meta.review_cap.as_deref()),
        )
    });
    match cap {
        Some(cap) if rank(cap) < rank(declared) => cap,
        _ => declared,
    }
}

/// The person's own approval, carried through the admission chain
/// (`PersonApproval`). It goes over a review the agent asked for that has
/// no verdict yet, and over a verdict that is the `NOT-READY` no reviewer
/// gave; the chain notes here when it did, so the approval is recorded and
/// said that way.
#[derive(Debug, Default)]
pub struct PersonApproval {
    over_unfinished_review: std::cell::Cell<bool>,
}

impl PersonApproval {
    /// Whether the approval went over a review that did not finish: the
    /// gate's row says so, and the person hears it once.
    #[must_use]
    pub fn over_unfinished_review(&self) -> bool {
        self.over_unfinished_review.get()
    }
}

/// What a transition carries through the chain: its hold on the workspace
/// (a check that runs before the transition takes the lock has none), and
/// the person's own approval when the call is one.
#[derive(Clone, Copy, Default)]
pub struct Carried<'a> {
    pub held: Option<&'a WorkspaceLock>,
    pub person: Option<&'a PersonApproval>,
}

impl<'a> Carried<'a> {
    /// Under the caller's lock, with nobody's approval.
    #[must_use]
    pub fn under(held: &'a WorkspaceLock) -> Self {
        Self {
            held: Some(held),
            person: None,
        }
    }
}

/// `memoryStrictHoldsGuardPolicy`: the team keeps the Guard Policy strict
/// in memory, so nobody lowers it for one piece of work. A policy that
/// cannot be read holds too.
#[must_use]
pub fn memory_strict_holds_guard_policy(wf: &Workflow, state: &str) -> bool {
    !Guards::read(&wf.layout, &wf.selector(), &wf.invoker)
        .and_then(|guards| guards.with_state(state).policy(false))
        .is_ok_and(|policy| policy.memory_strict.is_none())
}

/// `personMayApproveOverUnfinishedReview`: off, relaxed and a strict set
/// for this piece of work let the person approve over a review that did not
/// finish; a strict the team keeps in memory does not.
pub(crate) fn person_may_approve_over_unfinished_review(wf: &Workflow, state: &str) -> bool {
    !memory_strict_holds_guard_policy(wf, state)
}

/// `approvableUnfinishedReview`: a request of the stage's review, or of
/// `unit`'s, with no verdict yet that the person may approve over, the
/// recovery review they asked for again included. (Upstream asks here too
/// whether the result could not be verified, which still finishes first.
/// The one caller has refused that, for the stage and for every unit,
/// before it asks this, so the test is not repeated.)
fn approvable_unfinished_review(
    wf: &Workflow,
    state: &str,
    receipts: &Receipts,
    person: Option<&PersonApproval>,
    unit: Option<&str>,
) -> bool {
    let Some(person) = person else {
        return false;
    };
    let pending = match unit {
        None => receipts.stage_pending.as_ref(),
        Some(unit) => receipts.unit_pending.get(unit),
    };
    if pending.is_none() {
        return false;
    }
    if !receipts.awaiting_verdict.has(unit.unwrap_or(""))
        || !person_may_approve_over_unfinished_review(wf, state)
    {
        return false;
    }
    person.over_unfinished_review.set(true);
    true
}

/// `noteVerdictNotFinished`, for the stage and its units: a verdict that
/// is the NOT-READY no reviewer gave stands as before, and the person's
/// approval over it is recorded and said as over a review that did not
/// finish.
fn note_verdict_not_finished(receipts: &Receipts, person: Option<&PersonApproval>) {
    let Some(person) = person else {
        return;
    };
    if receipts.unfinished_verdicts.keys().any(|scope| {
        if scope.is_empty() {
            receipts.stage_verdict.is_some()
        } else {
            receipts.unit_verdicts.has(scope)
        }
    }) {
        person.over_unfinished_review.set(true);
    }
}

/// `approvedOverUnfinishedReview`: the person approved `unit` at its
/// Construction checkpoint as it was, over `slug`'s review that did not
/// finish. Evidence upstream cannot read is no approval.
///
/// # Errors
///
/// What the checkpoint's readers do not read yet, each by name.
fn approved_over_unfinished_review(
    wf: &Workflow,
    state: &str,
    slug: &str,
    unit: &str,
) -> Result<bool> {
    use crate::checkpoint;
    if !crate::guard_refusal::construction_checkpoints_apply(wf, state) {
        return Ok(false);
    }
    let artifacts::Dag::Ok { batches, units, .. } = artifacts::resolve_bolt_dag(wf) else {
        return Ok(false);
    };
    if !units.iter().any(|known| known == unit) {
        return Ok(false);
    }
    let ordered: Vec<String> = batches.into_iter().flatten().collect();
    let kind = match checkpoint::kind_of(wf, state, unit, &ordered) {
        Ok(kind) => kind,
        Err(error) if error.detail::<checkpoint::Thrown>().is_some() => return Ok(false),
        Err(error) => return Err(error),
    };
    match checkpoint::snapshot(wf, unit, kind, false) {
        Ok(current) => Ok(
            current.result.get("approved") == Some(&serde_json::Value::Bool(true))
                && current
                    .result
                    .get("review_not_finished")
                    .and_then(|said| said.get("stages"))
                    .and_then(serde_json::Value::as_array)
                    .is_some_and(|stages| stages.iter().any(|known| known.as_str() == Some(slug))),
        ),
        Err(error) if error.detail::<checkpoint::Thrown>().is_some() => Ok(false),
        Err(error) => Err(error),
    }
}

/// `Unit x` or `Units x, y` after a review's name, or nothing.
fn units_scope(units: &[&str]) -> String {
    match units {
        [] => String::new(),
        [unit] => format!(" for Unit {unit}"),
        _ => format!(" for Units {}", units.join(", ")),
    }
}

/// `reviewerPreconditionPrefix`.
fn reviewer_prefix(slug: &str, action: Action) -> String {
    match action {
        Action::PresentApprovalGate => format!("Cannot present \"{slug}\" for approval"),
        Action::Complete => format!("Cannot complete \"{slug}\""),
    }
}

/// `reviewRecoverySpentInCurrentAttempt`: the stage's review, or one of its
/// units', has used its recovery in this attempt, so only a person's new
/// choice starts another.
///
/// # Errors
///
/// The stage is a swarm's (refused by name, as [`verify_reviewer`] does:
/// upstream weighs it under its declared class); or what reading the
/// receipts refuses.
pub fn review_recovery_spent_in_current_attempt(
    wf: &Workflow,
    state: &str,
    stage: &Stage,
) -> Result<bool> {
    if stage::reviewer(stage).is_none() {
        return Ok(false);
    }
    crate::construction_gate::refuse_swarm(wf, state, stage)?;
    let class = resolve_review_class(wf, stage, state);
    if class == "none" {
        return Ok(false);
    }
    let receipts = review_receipts::fresh(
        wf,
        state,
        stage,
        review_receipts::Options {
            review_class: Some(class),
            ..Default::default()
        },
    )?;
    let spent = |progress: &Option<review_receipts::StaleProgress>| {
        progress
            .as_ref()
            .is_some_and(|progress| progress.recovery_spent)
    };
    Ok(receipts.source_recovery_spent
        || spent(&receipts.source_stale_progress)
        || spent(&receipts.stage_stale_progress)
        || receipts
            .unit_stale_progress
            .iter()
            .any(|(_, progress)| progress.recovery_spent))
}

/// `verifyReviewerPrecondition`: a stage with a reviewer cannot open its
/// gate or complete until the review ran, which a terminal verdict of the
/// current attempt over the current outputs proves: the stage's own, or,
/// for a stage that runs for each unit, each owing unit's. Hard on the
/// review having happened, soft on what it said.
///
/// A recovery of a stage already closed (`require_receipt` off) weighs what
/// is pending and not whether a receipt exists. `action` is how the refusal
/// names what it blocks. The person's own approval goes over a review that
/// did not finish, unless their team keeps the policy strict.
///
/// # Errors
///
/// The review is owed, pending, unverifiable or stale: a guard's refusal,
/// or a unit's review is owed. Or the stage is a swarm's, or writes source
/// code: neither is weighed yet, and both are refused by name.
pub fn verify_reviewer(
    wf: &Workflow,
    carried: Carried<'_>,
    stage: &Stage,
    state: &str,
    action: Action,
    require_receipt: bool,
) -> Result<()> {
    let Some(reviewer) = stage::reviewer(stage) else {
        return Ok(());
    };
    // A swarm's stage weighs its reviews under its declared class, and its
    // settled units' merges stand for their source: neither is read yet,
    // and the swarm is refused by name before the class is resolved.
    crate::construction_gate::refuse_swarm(wf, state, stage)?;
    let class = resolve_review_class(wf, stage, state);
    if class == "none" {
        return Ok(());
    }
    let slug = stage.slug.as_str();
    let receipts = review_receipts::fresh(
        wf,
        state,
        stage,
        review_receipts::Options {
            review_class: Some(class),
            ..Default::default()
        },
    )?;
    if receipts.change_control_read {
        let accepted: Vec<Accepted<'_>> = receipts
            .accepted_changes
            .iter()
            .map(|change| Accepted {
                checkpoint: "review-receipt",
                stage: &change.stage,
                unit: change.unit.as_deref(),
                changed: change.changed.as_deref(),
                recorded: &change.recorded,
                current: &change.current,
                notice: &change.notice,
            })
            .collect();
        observe_change_control(wf, carried.held, state, &accepted)?;
    }
    let prefix = reviewer_prefix(slug, action);
    let pending = receipts.stage_pending;
    let per_unit = stage::has_unit_marker(stage)
        && !artifacts::uses_stage_level_per_unit_artifacts(
            wf,
            get_field(state, "Scope").unwrap_or_default(),
            state,
        );
    // A refusal here is a guard's, evaluated on the attempt with the
    // receipts just read.
    let refuse = |code: &str, invariant: &str, message: &str, unit: Option<&str>| {
        refused(
            wf, state, stage, action, &receipts, code, invariant, message, unit,
        )
    };
    // A unit the person approved at its checkpoint as it was owes this
    // stage no recovery review either.
    let mut pending_recovery_units = Vec::new();
    for (unit, unit_pending) in receipts.unit_pending.iter() {
        if unit_pending.recovery && !approved_over_unfinished_review(wf, state, slug, unit)? {
            pending_recovery_units.push(unit);
        }
    }
    let verification_failed_units: Vec<&str> = receipts
        .unit_pending
        .iter()
        .filter(|(_, unit_pending)| unit_pending.verification_failed)
        .map(|(unit, _)| unit)
        .collect();
    if pending.is_some_and(|pending| pending.verification_failed)
        || !verification_failed_units.is_empty()
    {
        let unit = match verification_failed_units.as_slice() {
            [unit] => Some(*unit),
            _ => None,
        };
        let scope = units_scope(&verification_failed_units);
        let iteration = match unit {
            None => pending.map_or(1.0, |pending| pending.iteration),
            Some(unit) => receipts
                .unit_pending
                .get(unit)
                .map_or(1.0, |pending| pending.iteration),
        };
        let unit_flag = unit.map_or_else(String::new, |unit| format!(" --unit {unit}"));
        let message = format!(
            "{prefix} because the recorded review{scope} could not be verified and the review must be run again. Retry the pending request with `focus engine log review --stage {slug}{unit_flag} --reviewer {reviewer} --iteration {} --retry-pending`, then record the verdict with the same command plus `--verdict <READY|NOT-READY>`.",
            focus_js::num::to_string(iteration)
        );
        return Err(refuse(
            "REVIEW_EVIDENCE_MISSING",
            "A recorded review remains available and matches its completion.",
            &message,
            unit,
        ));
    }
    // The person's own approval goes over a recovery review that never
    // finished, as over any other unfinished review, unless their team
    // locks it.
    let held_recovery_units: Vec<&str> = pending_recovery_units
        .into_iter()
        .filter(|unit| {
            !approvable_unfinished_review(wf, state, &receipts, carried.person, Some(unit))
        })
        .collect();
    let stage_recovery_held = pending.is_some_and(|pending| pending.recovery)
        && !approvable_unfinished_review(wf, state, &receipts, carried.person, None);
    if stage_recovery_held || !held_recovery_units.is_empty() {
        let scope = units_scope(&held_recovery_units);
        let message = format!(
            "{prefix}: the recovery review{scope} is still in progress. Finish that review and record its result before presenting the gate or completing the stage."
        );
        let unit = match held_recovery_units.as_slice() {
            [unit] => Some(*unit),
            _ => None,
        };
        return Err(refuse(
            "REVIEW_RECOVERY_PENDING",
            "A pending recovery request receives its matching verdict.",
            &message,
            unit,
        ));
    }
    // The source the newest review saw against the source now. (A settled
    // swarm's merges stand for its source upstream: the swarm is refused
    // above.) One exception to the workspace-wide comparison: after a
    // change no unit claimed is taken back, what still differs from the
    // stage's start may be covered whole by units' fresh claims.
    let source_freshness_off = env::var("SKIP_SOURCE_FRESHNESS").as_deref() == Some("1");
    let weighs_source = stage::workspace_requires(stage);
    let baseline_unclaimed = if weighs_source {
        unclaimed_since_baseline(wf, &receipts)
    } else {
        None
    };
    let reconciled = receipts.source_stale
        && per_unit
        && baseline_unclaimed.as_ref().is_some_and(Vec::is_empty)
        && {
            let dag = artifacts::resolve_bolt_dag(wf);
            let applicable: Vec<&String> = match &dag {
                artifacts::Dag::Ok { units, .. } => units
                    .iter()
                    .filter(|unit| {
                        !artifacts::filter_produces_by_kind(
                            stage::produces_kinds(stage),
                            &stage.produces,
                            dag.kind_of(unit),
                        )
                        .is_empty()
                    })
                    .collect(),
                _ => Vec::new(),
            };
            !applicable.is_empty()
                && applicable.iter().all(|unit| {
                    receipts.unit_verdicts.has(unit)
                        && receipts.fresh_unit_claims.has(unit)
                        && !receipts.unit_stale.has(unit)
                })
        };
    if weighs_source && !source_freshness_off && receipts.source_stale && !reconciled {
        // The person's own approval goes over the recovery review of that
        // changed source when it never finished.
        let stale_unit = receipts.newest_source_unit.as_deref();
        let stale_recovery = match stale_unit {
            None => pending.is_some_and(|pending| pending.recovery),
            Some(unit) => receipts
                .unit_pending
                .get(unit)
                .is_some_and(|pending| pending.recovery),
        };
        if !(stale_recovery
            && approvable_unfinished_review(wf, state, &receipts, carried.person, stale_unit))
        {
            return Err(stale_source_error(
                wf, state, stage, reviewer, &receipts, action,
            )?);
        }
    }
    // A recovery of a stage already closed asks no more: whether a receipt
    // exists is what closing it asked.
    if !require_receipt {
        return Ok(());
    }
    note_verdict_not_finished(&receipts, carried.person);
    if per_unit {
        let every_unit_reviewed =
            verify_unit_reviews(wf, carried, stage, state, action, reviewer, &receipts)?;
        if every_unit_reviewed && weighs_source && !source_freshness_off {
            return verify_source_attribution(
                wf,
                carried,
                stage,
                state,
                reviewer,
                &receipts,
                baseline_unclaimed.as_deref(),
            );
        }
        return Ok(());
    }
    if receipts.stage_verdict.is_some()
        || approvable_unfinished_review(wf, state, &receipts, carried.person, None)
    {
        return Ok(());
    }
    if receipts.stage_stale {
        // `staleReviewPreconditionError`.
        if receipts
            .stage_stale_progress
            .is_some_and(|progress| progress.recovery_spent)
        {
            let unattended =
                crate::guard_refusal::unattended_says(env::var("UNATTENDED").as_deref());
            let guidance =
                crate::guard_refusal::recovery_guidance(wf, state, slug, None, unattended, None)
                    .map_err(EngineError::new)?;
            let message = format!(
                "{prefix}: this stage's output document changed again after the one recovery review by {reviewer}. {guidance}{}",
                if crate::guard_refusal::request_changes_reset_is_executable(state, slug) {
                    " Only a human Request Changes decision resets the review attempt; do not record that rejection on the human's behalf."
                } else {
                    ""
                }
            );
            return Err(refuse(
                "ARTIFACT_RECOVERY_SPENT",
                "The current output remains covered by the bounded review attempt.",
                &message,
                None,
            ));
        }
        let message = format!(
            "{prefix} because an output document changed after {reviewer} reviewed it. Run one recovery review pass with `focus engine log review --stage {slug} --reviewer {reviewer} --iteration <next ordinal>`, then record the verdict with the same command plus `--verdict <READY|NOT-READY>`. After that review, stop editing this stage's output documents. If the recovery pass was already spent, present the situation to the human at the approval gate; a human Request Changes decision resets the review attempt. Do not record a rejection on the human's behalf."
        );
        return Err(refuse(
            "ARTIFACT_REVIEW_STALE",
            "The current output remains covered by reviewer evidence.",
            &message,
            None,
        ));
    }
    Err(reviewer_precondition_error(
        wf, state, stage, reviewer, &receipts, action,
    ))
}

/// A refusal of the reviewer's guard, evaluated on the attempt with the
/// receipts just read.
#[allow(clippy::too_many_arguments)]
fn refused(
    wf: &Workflow,
    state: &str,
    stage: &Stage,
    action: Action,
    receipts: &Receipts,
    code: &str,
    invariant: &str,
    message: &str,
    unit: Option<&str>,
) -> EngineError {
    crate::guard_series::guard_refused(
        wf,
        state,
        stage,
        crate::guard_series::Refused {
            code,
            blocked_action: action.word(),
            invariant,
            user_message: message,
            unit,
        },
        crate::guard_attempt::Options {
            receipts: Some(receipts.clone()),
            unit,
            ..Default::default()
        },
    )
}

/// `reviewerPreconditionError`: the stage's review is owed.
fn reviewer_precondition_error(
    wf: &Workflow,
    state: &str,
    stage: &Stage,
    reviewer: &str,
    receipts: &Receipts,
    action: Action,
) -> EngineError {
    let slug = stage.slug.as_str();
    let prefix = reviewer_prefix(slug, action);
    let pending = receipts.stage_pending;
    if let Some(pending) = pending.filter(|pending| pending.state == PendingState::RetryRequired) {
        let message = format!(
            "{prefix} because the review request is still waiting for a verifiable recorded result. Run `focus engine log review --stage {slug} --reviewer {reviewer} --iteration {} --retry-pending`, then record the verdict with the same command plus `--verdict <READY|NOT-READY>`.",
            focus_js::num::to_string(pending.iteration)
        );
        return refused(
            wf,
            state,
            stage,
            action,
            receipts,
            "REVIEW_EVIDENCE_MISSING",
            "A pending review request receives a verifiable recorded result.",
            &message,
            None,
        );
    }
    // A request that can never finish is requested again at its own pass.
    let ordinal = pending
        .filter(|pending| pending.state == PendingState::Outstanding)
        .map_or_else(
            || "<next ordinal>".to_owned(),
            |pending| focus_js::num::to_string(pending.iteration),
        );
    let message = match action {
        Action::PresentApprovalGate => format!(
            "Cannot present \"{slug}\" for approval because {reviewer} has not reviewed the current output. Apply any fixes first, then request the review with `focus engine log review --stage {slug} --reviewer {reviewer} --iteration {ordinal}` and record its verdict with the same command plus `--verdict <READY|NOT-READY>`. After recording the verdict, do not edit this stage's output documents; include suggestions from a READY review in the approval summary instead."
        ),
        Action::Complete => format!(
            "Cannot complete \"{slug}\" because {reviewer} has not reviewed the current output. Apply any fixes first, then request the review with `focus engine log review --stage {slug} --reviewer {reviewer} --iteration {ordinal}` and record its verdict with the same command plus `--verdict <READY|NOT-READY>`. After recording the verdict, do not edit this stage's output documents; include suggestions from a READY review in the approval summary instead."
        ),
    };
    refused(
        wf,
        state,
        stage,
        action,
        receipts,
        "REVIEW_EVIDENCE_MISSING",
        "Reviewer-bearing stages have current terminal review evidence.",
        &message,
        None,
    )
}

/// The paths that differ from the listing the stage started from, or are
/// new since, that are not the engine's own and that no unit's fresh claim
/// covers, sorted; `None` when there is no baseline to compare, or no
/// listing of the source now.
fn unclaimed_since_baseline(wf: &Workflow, receipts: &Receipts) -> Option<Vec<String>> {
    let (Baseline::Ready(recorded), Some(current)) =
        (&receipts.source_baseline, &receipts.current_source_listing)
    else {
        return None;
    };
    let baseline = listing::recorded_under_current_boundary(recorded, current);
    let mut changed: Vec<&str> = Vec::new();
    for (key, entry) in baseline.iter() {
        if !listing::entries_equal(current.get(key), Some(entry)) {
            changed.push(key);
        }
    }
    for (key, _) in current.iter() {
        if !baseline.has(key) {
            changed.push(key);
        }
    }
    // `aidlcOwnedSourceKey`: the engine's own files at the project's root
    // (its ignore block, its instructions file, a second tool's install)
    // are no unit's to claim.
    let owned = focus_workspace::scan::engine_owned_paths(&wf.layout.project);
    let engine_owns = |key: &str| {
        listing::split_path_key(key).is_some_and(|(repo, path)| {
            repo.is_empty()
                && owned.iter().any(|entry| {
                    path == entry
                        || path
                            .strip_prefix(entry.as_str())
                            .is_some_and(|rest| rest.starts_with('/'))
                })
        })
    };
    let mut unclaimed: Vec<String> = changed
        .into_iter()
        .filter(|key| {
            !engine_owns(key)
                && !receipts
                    .fresh_unit_claims
                    .iter()
                    .any(|(_, claims)| unit::claim_covers(key, claims))
        })
        .map(str::to_owned)
        .collect();
    unclaimed.sort_by(|a, b| focus_js::order::cmp_utf16(a, b));
    Some(unclaimed)
}

/// `staleSourcePreconditionError`: the source is not the one the newest
/// review saw.
///
/// # Errors
///
/// The way on for a spent recovery cannot be evaluated.
fn stale_source_error(
    wf: &Workflow,
    state: &str,
    stage: &Stage,
    reviewer: &str,
    receipts: &Receipts,
    action: Action,
) -> Result<EngineError> {
    let slug = stage.slug.as_str();
    let recovery_spent = receipts
        .source_stale_progress
        .is_some_and(|progress| progress.recovery_spent);
    let resets = crate::guard_refusal::request_changes_reset_is_executable(state, slug);
    let guidance = || {
        let unattended = crate::guard_refusal::unattended_says(env::var("UNATTENDED").as_deref());
        crate::guard_refusal::recovery_guidance(wf, state, slug, None, unattended, None)
            .map_err(EngineError::new)
    };
    let refuse = |code: &str, invariant: &str, message: &str| {
        refused(
            wf, state, stage, action, receipts, code, invariant, message, None,
        )
    };
    Ok(match receipts.source_stale_reason {
        Some("boundary-unbindable") => refuse(
            "SOURCE_BOUNDARY_UNBINDABLE",
            "Reviewed source is bound to a reproducible workspace boundary.",
            &format!(
                "Refusing to complete \"{slug}\": the reviewed source boundary could not be fingerprinted, so this is not evidence that application source changed. Repair .focus-source-paths.json or the workspace source boundary, then record a fresh review by {reviewer}. {}{}",
                guidance()?,
                if recovery_spent && resets {
                    " Only a human Request Changes decision resets the review attempt; do not record that rejection on the human's behalf."
                } else {
                    ""
                }
            ),
        ),
        Some("source-unreadable") => refuse(
            "SOURCE_REVIEW_STALE",
            "The current source remains covered by reviewer evidence.",
            &format!(
                "Refusing to complete \"{slug}\": the project source could not be read on this machine to check it against the review by {reviewer}; nothing is known to have changed. Run `/focus --doctor`, which names the path that could not be read, fix that path, then try again."
            ),
        ),
        _ if recovery_spent => refuse(
            "SOURCE_RECOVERY_SPENT",
            "The current source remains covered by the bounded review attempt.",
            &format!(
                "Refusing to complete \"{slug}\": the workspace source changed again after the one recovery review by {reviewer} (source-fingerprint mismatch). {} {}",
                guidance()?,
                if resets {
                    "Only a human Request Changes decision resets the review attempt; do not record that rejection on the human's behalf."
                } else {
                    ""
                }
            ),
        ),
        _ => refuse(
            "SOURCE_REVIEW_STALE",
            "The current source remains covered by reviewer evidence.",
            &format!(
                "Cannot complete \"{slug}\" because the project source changed after {reviewer} reviewed it. Ask {reviewer} to review the current source once more and record the verdict, or revert the source change, then try again."
            ),
        ),
    })
}

/// The attribution a per-unit stage that writes source owes once every
/// unit's review stands: each path that changed since the stage started is
/// one a reviewed unit claims. Under a Guard Policy that accepts changes,
/// what changed outside the units is kept and said once.
///
/// # Errors
///
/// The stage's start cannot be compared, or a path no unit claims changed,
/// under a strict policy.
fn verify_source_attribution(
    wf: &Workflow,
    carried: Carried<'_>,
    stage: &Stage,
    state: &str,
    reviewer: &str,
    receipts: &Receipts,
    baseline_unclaimed: Option<&[String]>,
) -> Result<()> {
    let slug = stage.slug.as_str();
    let name = stage::name(stage);
    let accepts = crate::gates::guard_policy_accepts_changes(wf, state);
    if matches!(
        receipts.source_baseline,
        Baseline::Unbindable | Baseline::Invalid
    ) {
        if accepts {
            return observe_change_control(
                wf,
                carried.held,
                state,
                &[Accepted {
                    checkpoint: "review-receipt",
                    stage: slug,
                    unit: None,
                    changed: None,
                    recorded: "(stage start unavailable)",
                    current: "(not checked)",
                    notice: &format!(
                        "I could not check {name} for files changed outside the units on this machine; carrying on."
                    ),
                }],
            );
        }
        bail!(
            "Refusing to complete \"{slug}\": the record of what this stage started from is missing or does not match on this machine, so changes outside the units cannot be checked. Restart the stage with `/focus --stage {slug}` to check again from here."
        );
    }
    let (Some(unclaimed), Some(current)) = (baseline_unclaimed, &receipts.current_source_listing)
    else {
        return Ok(());
    };
    if unclaimed.is_empty() {
        return Ok(());
    }
    let rendered: Vec<String> = unclaimed
        .iter()
        .take(10)
        .map(|key| {
            let (repo, path) = key.split_once('\0').unwrap_or(("", key));
            listing::inert_path(&if repo.is_empty() {
                path.to_owned()
            } else {
                format!("{repo}/{path}")
            })
        })
        .collect();
    let more = if unclaimed.len() > 10 {
        format!(" and {} more", unclaimed.len() - 10)
    } else {
        String::new()
    };
    if accepts {
        let entries: Vec<String> = unclaimed
            .iter()
            .map(|key| format!("{key}\t{}", current.get(key).unwrap_or("-")))
            .collect();
        return observe_change_control(
            wf,
            carried.held,
            state,
            &[Accepted {
                checkpoint: "review-receipt",
                stage: slug,
                unit: None,
                changed: Some(&rendered),
                recorded: "(outside the units)",
                current: &format!("sha256:{}", listing::sha256(&entries.join("\n"))),
                notice: &format!(
                    "These files changed outside any unit's work in {name}: {}{more}. Kept them.",
                    rendered.join(", ")
                ),
            }],
        );
    }
    bail!(
        "Refusing to complete \"{slug}\": {} application-source path(s) changed during this stage run that no reviewed unit's source manifest claims ({}{more}). Add each path to the owning unit's source-manifest.json and record that unit's one bounded stale-receipt recovery review (focus engine log review --stage {slug} --unit <unit> --reviewer {reviewer} --iteration <next ordinal>, then --verdict <READY|NOT-READY>), or revert the change. Unclaimed source changes fail closed (RFC #662).",
        unclaimed.len(),
        rendered.join(", ")
    )
}

/// The per-unit half of `verifyReviewerPrecondition`: each unit of the
/// plan that owes the stage something owes it a review that stands, unless
/// the stage was skipped for it, the person's approval goes over its
/// unfinished request, or the person approved the unit at its checkpoint
/// over that review. With no plan of units, the units whose Bolts merged
/// owe one, or else the stage itself.
///
/// Answers whether every unit that owes a review has one: only then is the
/// source's attribution weighed.
///
/// # Errors
///
/// The plan of units cannot be read, or a review is owed.
#[allow(clippy::too_many_lines)]
fn verify_unit_reviews(
    wf: &Workflow,
    carried: Carried<'_>,
    stage: &Stage,
    state: &str,
    action: Action,
    reviewer: &str,
    receipts: &Receipts,
) -> Result<bool> {
    let slug = stage.slug.as_str();
    let prefix = reviewer_prefix(slug, action);
    let saw_stage_review = receipts.stage_verdict.is_some();
    let stage_owed = |receipts: &Receipts| -> Result<()> {
        if !saw_stage_review
            && !approvable_unfinished_review(wf, state, receipts, carried.person, None)
        {
            return Err(reviewer_precondition_error(
                wf, state, stage, reviewer, receipts, action,
            ));
        }
        Ok(())
    };
    let dag = artifacts::resolve_bolt_dag(wf);
    let no_dag = matches!(dag, artifacts::Dag::None);
    let review_units: Vec<String> = match &dag {
        artifacts::Dag::Malformed { reason, detail } => bail!(
            "{prefix}: its per-unit review set cannot be resolved because unit-of-work-dependency.md is {reason} ({detail}). Fix the fenced units block before {}.",
            match action {
                Action::Complete => "completing",
                Action::PresentApprovalGate => "presenting the approval gate",
            }
        ),
        artifacts::Dag::None => {
            if receipts.merged_bolt_units.is_empty() {
                stage_owed(receipts)?;
                return Ok(false);
            }
            if saw_stage_review {
                return Ok(false);
            }
            let mut merged = receipts.merged_bolt_units.clone();
            merged.sort_by(|a, b| focus_js::order::cmp_utf16(a, b));
            merged
        }
        artifacts::Dag::Ok { units, .. } if units.is_empty() => {
            stage_owed(receipts)?;
            return Ok(false);
        }
        artifacts::Dag::Ok { units, .. } => {
            // A unit pruned by its kind owes no output here, and one
            // skipped for this stage wrote none: neither owes a review.
            let rows = wf.events();
            let skipped = crate::unit_lifecycle::snapshot(
                &rows,
                slug,
                state,
                &|_| None,
                false,
                &wf.install.graph,
            )
            .skipped;
            units
                .iter()
                .filter(|unit| {
                    !skipped.iter().any(|(known, _)| known == *unit)
                        && !artifacts::filter_produces_by_kind(
                            stage::produces_kinds(stage),
                            &stage.produces,
                            dag.kind_of(unit),
                        )
                        .is_empty()
                })
                .cloned()
                .collect()
        }
    };
    if review_units.is_empty() {
        return Ok(false);
    }
    // A unit the person approved at its checkpoint as it was, over this
    // stage's review that did not finish, owes no verdict here either.
    let mut missing: Vec<&str> = Vec::new();
    for unit in &review_units {
        if !receipts.unit_verdicts.has(unit)
            && !approvable_unfinished_review(wf, state, receipts, carried.person, Some(unit))
            && !approved_over_unfinished_review(wf, state, slug, unit)?
        {
            missing.push(unit);
        }
    }
    if missing.is_empty() {
        return Ok(true);
    }
    let spent = |unit: &str| {
        receipts
            .unit_stale_progress
            .get(unit)
            .is_some_and(|progress| progress.recovery_spent)
    };
    let guidance_for = |units: &[&str]| -> Result<String> {
        let unattended = crate::guard_refusal::unattended_says(env::var("UNATTENDED").as_deref());
        let unit = match units {
            [unit] => Some(*unit),
            _ => None,
        };
        crate::guard_refusal::recovery_guidance(wf, state, slug, unit, unattended, None)
            .map_err(EngineError::new)
    };
    let resets = crate::guard_refusal::request_changes_reset_is_executable(state, slug);
    if no_dag {
        let requests: Vec<String> = missing
            .iter()
            .filter(|unit| !spent(unit))
            .map(|unit| {
                let pending = receipts.unit_pending.get(unit);
                let iteration = pending.map_or_else(
                    || {
                        receipts.unit_stale_progress.get(unit).map_or_else(
                            || receipts.unit_iterations.get(unit).copied().unwrap_or(0.0) + 1.0,
                            |progress| progress.next_iteration,
                        )
                    },
                    |pending| pending.iteration,
                );
                let retry = if pending.is_some_and(|pending| pending.state == PendingState::RetryRequired) {
                    " --retry-pending"
                } else {
                    ""
                };
                format!(
                    "`focus engine log review --stage {slug} --unit {unit} --reviewer {reviewer} --iteration {}{retry}`",
                    focus_js::num::to_string(iteration)
                )
            })
            .collect();
        let recovery_spent: Vec<&str> =
            missing.iter().copied().filter(|unit| spent(unit)).collect();
        let guidance = if requests.is_empty() {
            String::new()
        } else {
            format!(
                "Run {} to request the missing per-unit review, then record each verdict with the same command plus `--verdict <READY|NOT-READY>`.",
                requests.join(", then ")
            )
        };
        let exhausted = if recovery_spent.is_empty() {
            String::new()
        } else {
            format!(
                " Recovery was already spent for {}. {}{}",
                recovery_spent.join(", "),
                guidance_for(&recovery_spent)?,
                if resets {
                    " Only a human Request Changes decision resets that review attempt."
                } else {
                    ""
                }
            )
        };
        let one = missing.len() == 1;
        bail!(
            "{prefix}: merged Bolt unit{} {} {} no fresh recorded review. {guidance}{exhausted}",
            if one { "" } else { "s" },
            missing.join(", "),
            if one { "has" } else { "have" },
        );
    }
    let stale: Vec<&str> = missing
        .iter()
        .copied()
        .filter(|unit| receipts.unit_stale.has(unit))
        .collect();
    let never_reviewed: Vec<&str> = missing
        .iter()
        .copied()
        .filter(|unit| !receipts.unit_stale.has(unit))
        .collect();
    let recovery_available: Vec<&str> = stale.iter().copied().filter(|unit| !spent(unit)).collect();
    let recovery_spent: Vec<&str> = stale.iter().copied().filter(|unit| spent(unit)).collect();
    let mut guidance: Vec<String> = Vec::new();
    if !recovery_available.is_empty() {
        guidance.push(format!(
            "For invalidated units with recovery available ({}), run `focus engine log review --stage {slug} --unit <unit> --reviewer {reviewer} --iteration <next ordinal>`, then record the verdict with the same command plus `--verdict <READY|NOT-READY>` and stop editing this stage's output documents, that unit's source-manifest.json, and that unit's claimed source paths.",
            recovery_available.join(", ")
        ));
    }
    if !recovery_spent.is_empty() {
        guidance.push(format!(
            "For units whose recovery was already spent ({}), the one recovery review was already used and their output changed again. {}{}",
            recovery_spent.join(", "),
            guidance_for(&recovery_spent)?,
            if resets {
                " Only a human Request Changes decision resets the review attempt; do not record that rejection on the human's behalf."
            } else {
                ""
            }
        ));
    }
    if !never_reviewed.is_empty() {
        guidance.push(format!(
            "For never-reviewed units ({}), run the normal `focus engine log review --stage {slug} --unit <unit> --reviewer {reviewer} --iteration <next ordinal>` request and record its verdict.",
            never_reviewed.join(", ")
        ));
    }
    let listed = |units: &[&str]| {
        if units.is_empty() {
            "none".to_owned()
        } else {
            units.join(", ")
        }
    };
    bail!(
        "{prefix} because {} of {} applicable units do not have a current review from {reviewer} ({}). Changed after review: {}. Not yet reviewed: {}. {}",
        missing.len(),
        review_units.len(),
        missing.join(", "),
        listed(&stale),
        listed(&never_reviewed),
        guidance.join(" ")
    )
}

/// `verifyPipelineLinkPrecondition`: a pipeline stage owes its handoffs,
/// each link of its chain recorded in the current attempt, unless the
/// evidence is switched off.
///
/// # Errors
///
/// A handoff is owed: a guard's refusal that names each one, by
/// repository. Or the registry names the repositories with something that
/// is not a list of names, or the state cannot be read.
pub fn verify_pipeline_link(wf: &Workflow, stage: &Stage) -> Result<()> {
    if stage::mode(stage) != Some("pipeline")
        || project_flag(&wf.layout, "DISABLE_ENSEMBLE_EVIDENCE").as_deref() == Some("1")
    {
        return Ok(());
    }
    let owing = crate::pipeline_evidence::owed(wf, stage)?;
    if owing.missing.is_empty() {
        return Ok(());
    }
    let missing: Vec<String> = owing
        .missing
        .iter()
        .map(|owed| match owed.repo.as_deref() {
            Some(repo) if !repo.is_empty() => format!("{repo}:{}", owed.link),
            _ => owed.link.clone(),
        })
        .collect();
    let message = format!(
        "Cannot complete \"{}\" because these pipeline handoffs have not been recorded for the current run: {}. Run `focus engine log` link after each agent returns{}, or set {}=1 only to recover a legitimately-run in-flight pipeline.",
        stage.slug,
        missing.join(", "),
        if owing.repos.is_empty() {
            ""
        } else {
            " with --repo <repo>"
        },
        env::full_name("DISABLE_ENSEMBLE_EVIDENCE")
    );
    // The state as the record holds it now: the guard reads it again.
    let state = wf.read_state()?;
    Err(crate::guard_series::guard_refused(
        wf,
        &state,
        stage,
        crate::guard_series::Refused {
            code: "PIPELINE_EVIDENCE_MISSING",
            blocked_action: "complete",
            invariant: "Every required pipeline handoff is recorded in the current attempt.",
            user_message: &message,
            unit: None,
        },
        crate::guard_attempt::Options::default(),
    ))
}

/// `verifyGateOpeningGuards`: what opening a gate checks.
///
/// # Errors
///
/// Any guard above refuses.
pub fn verify_gate_opening_guards(
    wf: &Workflow,
    carried: Carried<'_>,
    stage: &Stage,
    state: &str,
) -> Result<()> {
    verify_stage_artifacts(wf, stage, Action::PresentApprovalGate)?;
    verify_summary_confirmation(wf, carried.held, stage, state)?;
    verify_pipeline_link(wf, stage)?;
    if !reviewer_gate_guard_disabled() {
        verify_reviewer(wf, carried, stage, state, Action::PresentApprovalGate, true)?;
    }
    Ok(())
}

/// `admitStageAction`: the chain, for a serial stage. `operation` is how
/// the archived refusal names the command; `approving` is the `approve`
/// entry point, which checks the artifacts, the summary and the pipeline
/// before the reviewer, where a recovery checks the reviewer first.
///
/// # Errors
///
/// Any guard refuses; the stage is a Construction stage.
pub fn admit(
    wf: &Workflow,
    carried: Carried<'_>,
    state: &str,
    stage: &Stage,
    action: Action,
    operation: &str,
    approving: bool,
) -> Result<()> {
    assert_not_archived(state, operation)?;
    crate::construction_gate::refuse_swarm(wf, state, stage)?;
    if action != Action::Complete {
        verify_gate_opening_guards(wf, carried, stage, state)?;
        crate::construction_gate::verify_checkpoints(wf, carried, state, stage, action)?;
        return Ok(());
    }
    let already_completed = parse_checkboxes(state)
        .iter()
        .any(|line| line.slug == stage.slug && line.state == CheckboxState::Completed);
    if approving {
        verify_stage_artifacts(wf, stage, Action::Complete)?;
        verify_summary_confirmation(wf, carried.held, stage, state)?;
        verify_pipeline_link(wf, stage)?;
        verify_reviewer(wf, carried, stage, state, Action::Complete, true)?;
        if !already_completed {
            crate::construction_gate::verify_checkpoints(wf, carried, state, stage, action)?;
        }
        return Ok(());
    }
    verify_reviewer(
        wf,
        carried,
        stage,
        state,
        Action::Complete,
        !already_completed,
    )?;
    if !already_completed {
        verify_stage_artifacts(wf, stage, Action::Complete)?;
        verify_summary_confirmation(wf, carried.held, stage, state)?;
        verify_pipeline_link(wf, stage)?;
        crate::construction_gate::verify_checkpoints(wf, carried, state, stage, action)?;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use std::path::{Path, PathBuf};

    use focus_harness::Harness;
    use focus_workspace::records::{Invoker, Selection};
    use serde_json::json;

    use super::*;

    fn copy_dir(from: &Path, to: &Path) {
        std::fs::create_dir_all(to).unwrap();
        for entry in std::fs::read_dir(from).unwrap() {
            let entry = entry.unwrap();
            let target = to.join(entry.file_name());
            if entry.file_type().unwrap().is_dir() {
                copy_dir(&entry.path(), &target);
            } else {
                std::fs::copy(entry.path(), target).unwrap();
            }
        }
    }

    /// An installed project with one record, opened as a workflow.
    fn workflow(name: &str, state: &str) -> (Workflow, PathBuf) {
        let root =
            std::env::temp_dir().join(format!("focus-admission-{}-{name}", std::process::id()));
        let _ = std::fs::remove_dir_all(&root);
        let fixtures =
            Path::new(env!("CARGO_MANIFEST_DIR")).join("../../fixtures/upstream/installed/claude");
        copy_dir(&fixtures, &root);
        let record = root.join("focus/spaces/default/intents/260105-add-login");
        std::fs::create_dir_all(&record).unwrap();
        std::fs::write(record.join("focus-state.md"), state).unwrap();
        let layout = Layout::new(root.clone(), Harness::Claude);
        let selection = Selection {
            space: "default".to_owned(),
            intent: Some("260105-add-login".to_owned()),
            session_id: None,
            binding: None,
        };
        (
            Workflow::open(layout, selection, Invoker::default()).unwrap(),
            root,
        )
    }

    fn stage_of(node: serde_json::Value) -> Stage {
        focus_graph::runtime::load_from_value(&json!([node])).remove(0)
    }

    const STATE: &str = "- **Scope**: feature\n- **Project Type**: Greenfield\n- **Review Override**: \n- **Summary Confirmation**: on (from scope feature)\n";

    #[test]
    fn a_code_producing_stage_needs_source_work() {
        let (wf, root) = workflow("source", STATE);
        // What the distribution lays at the project's root is a file like any other, and counts.
        assert!(workspace_has_work(&wf).unwrap());
        std::fs::remove_file(root.join(".mcp.json")).unwrap();
        assert!(workspace_has_work(&wf).unwrap());
        std::fs::remove_file(root.join(".gitignore")).unwrap();
        assert!(!workspace_has_work(&wf).unwrap());
        // No artifacts declared: the stage passes on them; the source work is what is missing.
        let stage = stage_of(
            json!({"slug": "builder", "phase": "ideation", "name": "Builder", "workspace_requires": true, "produces": []}),
        );
        let refused = verify_stage_artifacts(&wf, &stage, Action::Complete).unwrap_err();
        assert!(refused.message().starts_with("Cannot complete \"builder\": it is a code-producing stage (workspace_requires) but no source work is evident outside the focus/ workspace tree."), "{refused}");
        let gate = verify_stage_artifacts(&wf, &stage, Action::PresentApprovalGate).unwrap_err();
        assert!(
            gate.message().starts_with(
                "Cannot present \"builder\" for approval: it is a code-producing stage"
            ),
            "{gate}"
        );
        // The refusal rides on the error with its code and its invariant,
        // as the tool's entry point prints them. (No command reaches this
        // guard yet: the stages that write code are Construction's, which
        // are refused by name one step earlier, so these two are not yet
        // compared with upstream's.)
        let carried = |error: &EngineError| {
            let guard = error
                .detail::<crate::guard_series::GuardRefused>()
                .expect("a guard's refusal");
            (
                guard.refusal.code.clone(),
                guard.refusal.blocked_action.clone(),
                guard.refusal.invariant.clone(),
            )
        };
        assert_eq!(
            carried(&refused),
            (
                "REQUIRED_SOURCE_WORK_MISSING".to_owned(),
                "complete".to_owned(),
                "A workspace-producing stage contains application source work.".to_owned()
            )
        );
        assert_eq!(carried(&gate).1, "present-approval-gate");
        // A planning doc under the workspace is not source work; a file under src/ is.
        std::fs::write(root.join("focus/notes.md"), "x").unwrap();
        assert!(verify_stage_artifacts(&wf, &stage, Action::Complete).is_err());
        std::fs::create_dir_all(root.join("src")).unwrap();
        std::fs::write(root.join("src/main.rs"), "fn main() {}").unwrap();
        assert!(verify_stage_artifacts(&wf, &stage, Action::Complete).is_ok());
        // A stage that does not produce code is not asked.
        let plain = stage_of(
            json!({"slug": "writer", "phase": "ideation", "name": "Writer", "produces": []}),
        );
        std::fs::remove_dir_all(root.join("src")).unwrap();
        assert!(verify_stage_artifacts(&wf, &plain, Action::Complete).is_ok());
        let _ = std::fs::remove_dir_all(root);
    }

    #[test]
    fn a_summary_is_owed_by_the_phases_that_ask_one() {
        let (wf, root) = workflow("summary", STATE);
        let at = |phase: &str, declared: bool| {
            let mut node = json!({"slug": "s", "phase": phase, "name": "S"});
            if declared {
                node["summary_confirmation"] = json!("required");
            }
            stage_of(node)
        };
        assert!(!summary_confirmation_owed(
            &wf,
            &at("initialization", true),
            STATE
        ));
        assert!(summary_confirmation_owed(&wf, &at("ideation", true), STATE));
        assert!(summary_confirmation_owed(
            &wf,
            &at("operation", true),
            STATE
        ));
        assert!(!summary_confirmation_owed(
            &wf,
            &at("operation", false),
            STATE
        ));
        assert!(summary_confirmation_owed(
            &wf,
            &at("construction", true),
            STATE
        ));
        let autonomous = format!("{STATE}- **Construction Autonomy Mode**: autonomous\n");
        assert!(!summary_confirmation_owed(
            &wf,
            &at("construction", true),
            &autonomous
        ));
        assert!(summary_confirmation_owed(
            &wf,
            &at("operation", true),
            &autonomous
        ));
        let off = STATE.replace("on (from scope feature)", "off (set by you)");
        assert!(!summary_confirmation_owed(&wf, &at("ideation", true), &off));
        // With no line, the scope decides; an unknown scope reads as on.
        let no_line = STATE.replace("- **Summary Confirmation**: on (from scope feature)\n", "");
        assert_eq!(summary_confirmation_setting(&wf, &no_line), "on");
        assert_eq!(
            summary_confirmation_setting(&wf, &no_line.replace("feature", "nope")),
            "on"
        );
        // Owed and not there: a guard's refusal, with what the guard holds
        // (the whole refusal is compared with upstream in the differential).
        let refused =
            verify_summary_confirmation(&wf, None, &at("ideation", true), STATE).unwrap_err();
        let guard = refused
            .detail::<crate::guard_series::GuardRefused>()
            .expect("a guard's refusal");
        assert_eq!(
            guard.refusal.code, "SUMMARY_QUESTIONS_MISSING",
            "{refused:?}"
        );
        assert_eq!(guard.refusal.blocked_action, "summary-confirmation");
        assert_eq!(guard.refusal.invariant, SUMMARY_INVARIANT);
        assert!(verify_summary_confirmation(&wf, None, &at("ideation", true), &off).is_ok());
        let _ = std::fs::remove_dir_all(root);
    }

    #[test]
    fn a_pipeline_owes_its_handoffs_and_a_reviewed_stage_its_receipt() {
        let (wf, root) = workflow("pipeline", STATE);
        let pipeline =
            stage_of(json!({"slug": "p", "phase": "inception", "name": "P", "mode": "pipeline"}));
        // Owed and not recorded: a guard's refusal, with what the guard
        // holds (the whole refusal is compared in the differential).
        let refused = verify_pipeline_link(&wf, &pipeline).unwrap_err();
        let guard = refused
            .detail::<crate::guard_series::GuardRefused>()
            .expect("a guard's refusal");
        assert_eq!(
            guard.refusal.code, "PIPELINE_EVIDENCE_MISSING",
            "{refused:?}"
        );
        assert_eq!(guard.refusal.blocked_action, "complete");
        assert_eq!(
            guard.refusal.invariant,
            "Every required pipeline handoff is recorded in the current attempt."
        );
        for mode in ["inline", "subagent", "mob"] {
            let other =
                stage_of(json!({"slug": "o", "phase": "inception", "name": "O", "mode": mode}));
            assert!(verify_pipeline_link(&wf, &other).is_ok(), "{mode}");
        }
        let reviewed = stage_of(
            json!({"slug": "r", "phase": "inception", "name": "R", "reviewer": "focus-product-lead-agent", "review_class": "advisory"}),
        );
        assert_eq!(resolve_review_class(&wf, &reviewed, STATE), "advisory");
        assert_eq!(
            resolve_review_class(
                &wf,
                &reviewed,
                &STATE.replace("- **Review Override**: \n", "- **Review Override**: none\n")
            ),
            "none"
        );
        assert_eq!(
            resolve_review_class(
                &wf,
                &reviewed,
                &STATE.replace(
                    "- **Review Override**: \n",
                    "- **Review Override**: adversarial\n"
                )
            ),
            "advisory"
        );
        // Owed and not there: a guard's refusal, said for the action it
        // blocks (the whole refusal is compared in the differential). A
        // recovery of a stage already closed does not ask for the receipt.
        let weigh = |stage: &Stage, action: Action, require: bool| {
            verify_reviewer(&wf, Carried::default(), stage, STATE, action, require)
        };
        let refused = weigh(&reviewed, Action::Complete, true).unwrap_err();
        let guard = refused
            .detail::<crate::guard_series::GuardRefused>()
            .expect("a guard's refusal");
        assert_eq!(guard.refusal.code, "REVIEW_EVIDENCE_MISSING", "{refused:?}");
        assert_eq!(guard.refusal.blocked_action, "complete");
        assert!(refused.message().starts_with("Cannot complete \"r\" because focus-product-lead-agent has not reviewed the current output."));
        let refused = weigh(&reviewed, Action::PresentApprovalGate, true).unwrap_err();
        assert!(
            refused
                .message()
                .starts_with("Cannot present \"r\" for approval because")
        );
        assert!(weigh(&reviewed, Action::Complete, false).is_ok());
        let unreviewed = stage_of(json!({"slug": "u", "phase": "inception", "name": "U"}));
        assert!(weigh(&unreviewed, Action::Complete, true).is_ok());
        let _ = std::fs::remove_dir_all(root);
    }

    #[test]
    fn a_ceremony_line_reads_on_or_off() {
        assert_eq!(ceremony_state_value(Some("off (set by you)")), Some("off"));
        assert_eq!(ceremony_state_value(Some("ON")), Some("on"));
        assert_eq!(
            ceremony_state_value(Some("  on (from scope feature)  ")),
            Some("on")
        );
        assert_eq!(ceremony_state_value(Some("offline")), None);
        assert_eq!(ceremony_state_value(Some("")), None);
        assert_eq!(ceremony_state_value(None), None);
    }

    #[test]
    fn an_archived_workflow_is_refused_by_the_operation() {
        assert!(assert_not_archived("- **Status**: Running\n", "advance").is_ok());
        assert_eq!(
            assert_not_archived("- **Status**: Archived\n", "focus engine state advance")
                .unwrap_err()
                .message(),
            "Workflow is Archived, so focus engine state advance is refused. Bring it back first with `/focus intent unarchive <name>`."
        );
    }
}
