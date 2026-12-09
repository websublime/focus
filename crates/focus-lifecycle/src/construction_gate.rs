//! What a Construction stage's admission weighs of its units' checkpoints:
//! `approvedConstructionUnits`, `constructionCheckpointGaps`,
//! `isAutonomousConstructionGate` and `verifyConstructionCheckpointPrecondition`
//! (`aidlc-lib.ts`, `aidlc-state.ts`).
//!
//! A stage of Construction is certified, at its gate and when it completes,
//! only over the approved checkpoints of the units it covers. Which those
//! are depends on how the units are walked: one by one (unit-major), every
//! unit owes its own; stage by stage with the walking skeleton on, the
//! skeleton's first unit does; built by a swarm, each batch does (not read
//! here yet, and refused by name).

use focus_graph::runtime::Stage;
use focus_guards::guard_operation::NATIVE_INVOCATION;
use focus_js::text::trim;
use focus_js::{Result, bail};
use focus_state::fields::get_field;
use focus_state::progress::{CheckboxState, parse_checkboxes, parse_stage_suffixes};
use focus_workspace::lock::WorkspaceLock;
use serde_json::Value;

use crate::admission::{Action, Carried, artifact_guard_disabled, is_autonomous_mode};
use crate::artifacts::{self, Dag, uses_stage_level_per_unit_artifacts};
use crate::change_control::{self, Accepted};
use crate::checkpoint::{Kind, Thrown, snapshot};
use crate::checkpoint_verify::{approved_unit_changes, skeleton_on};
use crate::guard_refusal::{construction_checkpoints_apply, unit_major_stage_slugs};
use crate::stage;
use crate::workflow::Workflow;

/// `isConstructionSwarmEnabled`: with checkpoints, the policy's execution;
/// without, the autonomy.
fn swarm_enabled(wf: &Workflow, state: &str) -> bool {
    if construction_checkpoints_apply(wf, state) {
        return get_field(state, "Construction Execution") == Some("swarm");
    }
    is_autonomous_mode(state)
}

/// What stands in for a stage a swarm builds (`isAutonomousSwarmStage`):
/// its units' reviews are owed whatever the review class says, and its
/// work is settled by the swarm's merges. Refused by name, before anything
/// is weighed. (Upstream also lets a skeleton not yet approved keep the
/// stage the conductor's; Focus refuses that too.)
///
/// # Errors
///
/// The stage is one a swarm builds.
pub fn refuse_swarm(wf: &Workflow, state: &str, stage: &Stage) -> Result<()> {
    if stage.phase == "construction"
        && stage::is_per_unit(stage)
        && stage::mode(stage) == Some("subagent")
        && swarm_enabled(wf, state)
        && get_field(state, "Scope").is_some_and(|scope| !scope.is_empty())
        && matches!(artifacts::resolve_bolt_dag(wf), Dag::Ok { ref units, .. } if !units.is_empty())
    {
        bail!(
            "\"{}\" is built by a swarm here (Construction Execution: swarm, or an autonomous run), whose units' reviews and merges settle the stage: Focus does not run swarms yet.",
            stage.slug
        );
    }
    Ok(())
}

/// `approvedConstructionUnits`: the units of the DAG whose checkpoint is
/// approved. A unit whose checkpoint upstream cannot read is unfinished
/// work.
///
/// # Errors
///
/// What the checkpoint's readers do not read yet, each by name.
pub fn approved_units(wf: &Workflow, state: &str) -> Result<Vec<String>> {
    if !construction_checkpoints_apply(wf, state) {
        return Ok(Vec::new());
    }
    let Dag::Ok { batches, units, .. } = artifacts::resolve_bolt_dag(wf) else {
        return Ok(Vec::new());
    };
    let Ok(skeleton) = skeleton_on(wf, state) else {
        return Ok(Vec::new());
    };
    let first = batches.iter().flatten().next().cloned();
    let mut approved = Vec::new();
    for unit in &units {
        let kind = if skeleton && first.as_deref() == Some(unit.as_str()) {
            Kind::Skeleton
        } else {
            Kind::Unit
        };
        match snapshot(wf, unit, kind, false) {
            Ok(current) if current.result.get("approved") == Some(&Value::Bool(true)) => {
                approved.push(unit.clone());
            }
            Ok(_) => {}
            Err(error) if error.detail::<Thrown>().is_some() => {}
            Err(error) => return Err(error),
        }
    }
    Ok(approved)
}

/// `constructionCheckpointGaps`: the checkpoints a Construction stage
/// waits on that are not approved; `None` when it waits on none (no
/// checkpoints, a stage outside Construction, no units).
///
/// # Errors
///
/// A swarm's batches, by name; what the checkpoint's readers do not read
/// yet.
pub fn checkpoint_gaps(wf: &Workflow, state: &str, stage: &Stage) -> Result<Option<Vec<String>>> {
    let scope = get_field(state, "Scope").unwrap_or_default();
    if stage.phase != "construction"
        || !construction_checkpoints_apply(wf, state)
        || uses_stage_level_per_unit_artifacts(wf, scope, state)
    {
        return Ok(None);
    }
    let Dag::Ok { batches, units, .. } = artifacts::resolve_bolt_dag(wf) else {
        return Ok(None);
    };
    if units.is_empty() {
        return Ok(None);
    }
    let iteration = get_field(state, "Construction Iteration");
    if stage.slug == "code-generation"
        && swarm_enabled(wf, state)
        && iteration != Some("unit-major")
    {
        bail!(
            "\"code-generation\" is built by a swarm here, and its checkpoints are one for each batch of units: Focus does not read a swarm's checkpoints yet."
        );
    }
    let approved = approved_units(wf, state)?;
    if stage::is_per_unit(stage) && iteration == Some("unit-major") {
        return Ok(Some(
            units
                .iter()
                .filter(|unit| !approved.contains(unit))
                .map(|unit| format!("Unit \"{unit}\""))
                .collect(),
        ));
    }
    // (A stance that depends on the scope and cannot be read is no
    // skeleton: upstream's metadata reader gives none.)
    if skeleton_on(wf, state).unwrap_or(false) {
        // Once every per-unit stage is done or skipped the skeleton has
        // done its job: a later stage does not wait on an approval a jump
        // or a later fix retired, which nothing routes back to.
        if !stage::is_per_unit(stage) && unit_major_stage_slugs(wf, scope, state, false).is_empty()
        {
            return Ok(Some(Vec::new()));
        }
        let first = batches.iter().flatten().next().cloned().unwrap_or_default();
        return Ok(Some(if approved.contains(&first) {
            Vec::new()
        } else {
            vec![format!("skeleton Unit \"{first}\"")]
        }));
    }
    Ok(Some(Vec::new()))
}

/// `firstConstructionApprovalStage`: the first Construction stage the plan
/// runs, skipped ones left out and completed ones kept.
fn first_approval_stage<'a>(wf: &'a Workflow, scope: &str, state: &str) -> Option<&'a Stage> {
    let mapping = wf.install.definition(scope)?;
    let overrides = parse_stage_suffixes(state);
    let boxes = parse_checkboxes(state);
    wf.install.graph.iter().find(|node| {
        node.phase == "construction"
            && !boxes
                .iter()
                .any(|entry| entry.slug == node.slug && entry.state == CheckboxState::Skipped)
            && overrides
                .iter()
                .find(|(slug, _)| *slug == node.slug)
                .map(|(_, action)| *action)
                .or_else(|| mapping.stages.get(&node.slug).and_then(Value::as_str))
                == Some("EXECUTE")
    })
}

/// `isAutonomousConstructionGate`: the gate of a Construction stage that
/// the conductor decides, with no person at it: the units' checkpoints, or
/// the autonomy the person granted, stand for the person.
///
/// # Errors
///
/// What [`checkpoint_gaps`] refuses.
pub fn is_autonomous_gate(wf: &Workflow, state: &str, stage: &Stage) -> Result<bool> {
    let autonomous = stage.phase == "construction" && is_autonomous_mode(state);
    if construction_checkpoints_apply(wf, state) && stage.phase == "construction" {
        let iteration = get_field(state, "Construction Iteration");
        if (stage.slug == "code-generation"
            && swarm_enabled(wf, state)
            && iteration != Some("unit-major"))
            || (stage::is_per_unit(stage) && iteration == Some("unit-major"))
        {
            return Ok(checkpoint_gaps(wf, state, stage)?.is_some_and(|gaps| gaps.is_empty()));
        }
        if !autonomous {
            return Ok(false);
        }
        if skeleton_on(wf, state).unwrap_or(false) {
            return Ok(checkpoint_gaps(wf, state, stage)?.is_some_and(|gaps| gaps.is_empty()));
        }
        // The grant governs ordinary completion gates.
        return Ok(get_field(state, "Skeleton Stance").is_some());
    }
    if !autonomous {
        return Ok(false);
    }
    let scope = get_field(state, "Scope").map(trim).unwrap_or_default();
    if scope.is_empty() {
        return Ok(false);
    }
    let Some(first) = first_approval_stage(wf, scope, state) else {
        return Ok(false);
    };
    if first.slug == stage.slug {
        return Ok(false);
    }
    Ok(
        !(get_field(state, "Construction Iteration").map(trim) == Some("unit-major")
            && stage::is_per_unit(stage)),
    )
}

/// What stands in for the gate the conductor decides alone (autonomous
/// Construction): refused by name, before anything is weighed.
///
/// # Errors
///
/// The gate is one the conductor decides alone; or what
/// [`is_autonomous_gate`] refuses.
pub fn refuse_autonomous_gate(wf: &Workflow, state: &str, stage: &Stage, verb: &str) -> Result<()> {
    if is_autonomous_gate(wf, state, stage)? {
        bail!(
            "\"{}\" is a Construction gate the conductor decides with no person at it (its units' checkpoints, or the autonomy the person granted, stand for them): Focus does not {verb} an autonomous Construction gate yet.",
            stage.slug
        );
    }
    Ok(())
}

/// `verifyConstructionCheckpointPrecondition`: a Construction stage is
/// certified only over its units' approved checkpoints. A change to an
/// approved unit's work its Guard Policy accepted is recorded and said once
/// here.
///
/// # Errors
///
/// A checkpoint is not approved: a guard's refusal that names each. Or
/// what [`checkpoint_gaps`] refuses.
pub fn verify_checkpoints(
    wf: &Workflow,
    carried: Carried<'_>,
    state: &str,
    stage: &Stage,
    action: Action,
) -> Result<()> {
    if artifact_guard_disabled(&wf.layout) {
        return Ok(());
    }
    let gaps = checkpoint_gaps(wf, state, stage)?;
    let Some(gaps) = gaps else {
        return Ok(());
    };
    let changes = approved_unit_changes(wf, state, None);
    if !changes.is_empty() {
        let taken: WorkspaceLock;
        let held = match carried.held {
            Some(held) => held,
            None => {
                taken = wf.lock("recording what the Guard Policy let through")?;
                &taken
            }
        };
        change_control::governed_guard_policy(wf, held, state)?;
        let accepted: Vec<Accepted<'_>> = changes
            .iter()
            .map(|(checkpoint, change)| Accepted {
                checkpoint,
                stage: &change.stage,
                unit: change.unit.as_deref(),
                changed: change.changed.as_deref(),
                recorded: &change.recorded,
                current: &change.current,
                notice: &change.notice,
            })
            .collect();
        let notices = change_control::record_accepted_changes(wf, held, &accepted)?;
        wf.say_change_notices(&notices);
    }
    if gaps.is_empty() {
        return Ok(());
    }
    let prefix = match action {
        Action::PresentApprovalGate => format!("Cannot present \"{}\" for approval", stage.slug),
        Action::Complete => format!("Cannot complete \"{}\"", stage.slug),
    };
    let message = format!(
        "{prefix} because these Construction checkpoints are not approved: {}. Run `{NATIVE_INVOCATION} engine orchestrate next` and complete each Unit/batch checkpoint through its directive (`{NATIVE_INVOCATION} engine bolt checkpoint --action verify` then `checkpoint --action approve`, or `{NATIVE_INVOCATION} engine bolt swarm-checkpoint`); do not report or approve the stage directly.",
        gaps.join(", ")
    );
    Err(crate::guard_series::guard_refused(
        wf,
        state,
        stage,
        crate::guard_series::Refused {
            code: "CONSTRUCTION_CHECKPOINTS_MISSING",
            blocked_action: action.word(),
            invariant: "Every applicable Construction checkpoint is approved before stage certification.",
            user_message: &message,
            unit: None,
        },
        crate::guard_attempt::Options::default(),
    ))
}
