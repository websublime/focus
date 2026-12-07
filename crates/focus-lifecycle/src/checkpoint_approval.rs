//! `bolt checkpoint --action ask|approve|reject`: the person's decision on
//! a unit's verified Construction checkpoint.
//!
//! `ask` records the question and mints the protected question the
//! human-turn hook keeps the person's reply to (words they typed while the
//! unit's review ran, before the question, are its reply already).
//! `approve` and `reject` record the conductor's reading of that reply:
//! each requires the reply to this exact question in this chat, refuses the
//! other choice when the reply was exactly one, checks the evidence did not
//! change, writes the gate row with the person's own words beside it, and
//! spends the question. Nothing here reads meaning into the words. The rows
//! are appended as upstream appends them (`appendAuditEntryUnlocked`): they
//! leave the gate words kept for the chat as they are.
//!
//! Mirrors `askConstructionCheckpoint`, `approveConstructionCheckpoint`,
//! `rejectConstructionCheckpoint`, `gateFields` and `approvalTarget` in
//! `aidlc-construction-checkpoints.ts`, and `changeRequestWords` in
//! `aidlc-lib.ts`.

use focus_audit::read::has_unsafe_single_line_character;
use focus_guards::guard_operation::NATIVE_INVOCATION;
use focus_js::text::{len_utf16, trim};
use focus_js::{Result, bail, json};
use focus_state::progress::{CheckboxState, parse_checkboxes};
use serde_json::{Map, Value};

use crate::change_control::{self, Accepted};
use crate::checkpoint::{Kind, Snapshot, reviews_named, snapshot};
use crate::checkpoint_verify::{locked, require_ready};
use crate::presence;
use crate::protected;
use crate::reply::{
    APPROVAL_GATE_LABELS, DecisionKind, exact_option_pick, is_non_answer,
    self_attributed_decision_marker,
};
use crate::workflow::Workflow;

const KIND: &str = "checkpoint-approval";

fn text<'a>(result: &'a Value, key: &str) -> &'a str {
    result.get(key).and_then(Value::as_str).unwrap_or_default()
}

fn flag(result: &Value, key: &str) -> bool {
    result.get(key) == Some(&Value::Bool(true))
}

fn stages_of(result: &Value) -> Vec<String> {
    result
        .get("stages")
        .and_then(Value::as_array)
        .map(|stages| {
            stages
                .iter()
                .filter_map(Value::as_str)
                .map(str::to_owned)
                .collect()
        })
        .unwrap_or_default()
}

fn verification_id(result: &Value) -> Option<&str> {
    result
        .get("verification")
        .and_then(|verification| verification.get("id"))
        .and_then(Value::as_str)
}

/// `approvalTarget`: what the person is asked about, which their reply
/// covers.
fn approval_target(current: &Snapshot) -> Map<String, Value> {
    let result = &current.result;
    let mut target = Map::new();
    target.insert("kind".into(), "unit".into());
    target.insert(
        "unit".into(),
        result.get("unit").cloned().unwrap_or(Value::Null),
    );
    target.insert(
        "checkpointKind".into(),
        result.get("kind").cloned().unwrap_or(Value::Null),
    );
    target.insert(
        "fingerprint".into(),
        result.get("fingerprint").cloned().unwrap_or(Value::Null),
    );
    target.insert(
        "verificationId".into(),
        verification_id(result).unwrap_or("").into(),
    );
    target.insert(
        "commandSha256".into(),
        current
            .verification_command
            .as_ref()
            .map_or("", |(_, sha)| sha.as_str())
            .into(),
    );
    target
}

fn enabled_with_stages(current: &Snapshot) -> Result<()> {
    if !flag(&current.result, "enabled") || stages_of(&current.result).is_empty() {
        bail!("Construction checkpoints are not enabled or have no applicable stages.");
    }
    Ok(())
}

/// `gateFields`: the checkpoint gate row. `Gate Stages` leaves out a stage
/// skipped for every unit, which Request Changes cannot reopen.
fn gate_fields(result: &Value, state: &str) -> Vec<(&'static str, String)> {
    let skipped: Vec<String> = parse_checkboxes(state)
        .into_iter()
        .filter(|entry| entry.state == CheckboxState::Skipped)
        .map(|entry| entry.slug)
        .collect();
    let stages = stages_of(result);
    let checkpoint = if text(result, "kind") == "skeleton" {
        "walking-skeleton"
    } else {
        "construction-unit"
    };
    let mut fields = vec![
        ("Unit", text(result, "unit").to_owned()),
        ("Stage", stages.last().cloned().unwrap_or_default()),
        ("Stages", stages.join(", ")),
        (
            "Gate Stages",
            stages
                .iter()
                .filter(|stage| !skipped.contains(stage))
                .cloned()
                .collect::<Vec<_>>()
                .join(", "),
        ),
        ("Gate Scope", "unit-end".to_owned()),
        ("Checkpoint", checkpoint.to_owned()),
        ("Fingerprint", text(result, "fingerprint").to_owned()),
        ("Run floor", text(result, "run_floor").to_owned()),
        (
            "Run floors",
            json::stringify(result.get("run_floors").unwrap_or(&Value::Null)),
        ),
    ];
    if let Some(sha) = result
        .get("verification")
        .and_then(|verification| verification.get("command_sha256"))
        .and_then(Value::as_str)
    {
        fields.push(("Verification Command SHA-256", sha.to_owned()));
    }
    fields
}

fn with(result: Value, key: &str, value: Value) -> Value {
    let Value::Object(mut map) = result else {
        return result;
    };
    map.insert(key.into(), value);
    Value::Object(map)
}

/// `askConstructionCheckpoint`.
///
/// # Errors
///
/// Checkpoints are off, the checkpoint is not verified, or a write fails.
pub fn ask(wf: &Workflow, unit: &str, kind: Kind, session: &str) -> Result<Value> {
    locked(
        wf,
        "asking for a Construction checkpoint's approval",
        |held| {
            let current = snapshot(wf, unit, kind, false)?;
            enabled_with_stages(&current)?;
            if !flag(&current.result, "ready") || !flag(&current.result, "verified") {
                bail!(
                    "Verify the current Construction checkpoint first, before asking for approval. Run {NATIVE_INVOCATION} engine bolt checkpoint --unit \"{unit}\" --kind {} --action verify and require verified: true.",
                    kind.word()
                );
            }
            let stages = stages_of(&current.result);
            // The person may have answered while the unit's review ran.
            let earlier = presence::gate_words_since_unit_review(wf, session, unit, &stages);
            crate::gate::withdraw_protected_questions_of(wf, held, session)?;
            let fields = vec![
                ("Checkpoint", "Construction Unit Approval".to_owned()),
                ("Unit", unit.to_owned()),
                ("Kind", kind.word().to_owned()),
                ("Stage", stages.last().cloned().unwrap_or_default()),
                (
                    "Fingerprint",
                    text(&current.result, "fingerprint").to_owned(),
                ),
                ("Session", session.to_owned()),
                ("Options", "Approve,Request Changes".to_owned()),
                ("Asked Evidence", current.approved_evidence.clone()),
                (
                    "Run floors",
                    json::stringify(current.result.get("run_floors").unwrap_or(&Value::Null)),
                ),
            ];
            wf.append_row(held, "DECISION_RECORDED", &fields)?;
            let question =
                protected::mint(wf, held, KIND, session, approval_target(&current), None)?;
            let Some(earlier) = earlier else {
                return Ok(current.result);
            };
            let words = protected::keep_earlier_reply(wf, &question, &earlier)?;
            Ok(with(current.result, "earlier_reply", words.into()))
        },
    )
}

/// `approveConstructionCheckpoint`: the conductor reports the person's
/// approval; `reply` is the `--user-input` it read.
///
/// # Errors
///
/// The checkpoint is not ready or not verified; the person's reply to this
/// question is not on record, or picked the other choice; the evidence
/// changed; or a write fails.
pub fn approve(
    wf: &Workflow,
    unit: &str,
    kind: Kind,
    reply: Option<&str>,
    session: &str,
) -> Result<Value> {
    locked(wf, "approving a Construction checkpoint", |held| {
        let current = snapshot(wf, unit, kind, false)?;
        require_ready(wf, &current)?;
        if !flag(&current.result, "verified") {
            bail!(
                "Verify the current Construction checkpoint before approval: a matching CHECKPOINT_VERIFICATION_RECORDED receipt and passing proof are required. Run {NATIVE_INVOCATION} engine bolt checkpoint --unit \"{unit}\" --kind {} --action verify.",
                kind.word()
            );
        }
        let human_required = flag(&current.result, "human_required") || reply.is_some();
        // The person's "approve it as it is", which the verification took,
        // is the approval; nothing more is asked of them.
        let in_words = current
            .result
            .get("review_not_finished")
            .and_then(|not_finished| not_finished.get("approved_in_words"))
            == Some(&Value::Bool(true));
        let words = if human_required && in_words {
            if flag(&current.result, "approved") {
                return Ok(current.result);
            }
            presence::latest_person_turn_words(wf)
        } else if human_required {
            let target = protected::target_digest(&Value::Object(approval_target(&current)));
            protected::require_response(wf, session, KIND, &target, "Approve")?;
            protected::read_response(wf, session)?
                .and_then(|response| response.words().map(str::to_owned))
        } else if flag(&current.result, "approved") {
            return Ok(current.result);
        } else {
            None
        };
        let rechecked = snapshot(wf, unit, kind, false)?;
        if !flag(&rechecked.result, "verified")
            || rechecked.root != current.root
            || rechecked.result.get("fingerprint") != current.result.get("fingerprint")
            || verification_id(&rechecked.result) != verification_id(&current.result)
            || rechecked.result.get("human_required") != current.result.get("human_required")
        {
            bail!("Construction checkpoint evidence changed before approval.");
        }
        if !rechecked.accepted.is_empty() {
            change_control::governed_guard_policy(wf, held, &rechecked.state)?;
        }
        let accepted: Vec<Accepted<'_>> = rechecked
            .accepted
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
        let mut notices = change_control::record_accepted_changes(wf, held, &accepted)?;
        let not_finished = rechecked
            .result
            .get("review_not_finished")
            .filter(|value| !value.is_null());
        if let Some(not_finished) = not_finished {
            let stages = stages_of(not_finished);
            notices.push(format!(
                "Approved. The {} for {unit} did not finish.",
                reviews_named(wf, &stages)
            ));
        }
        let mut fields = gate_fields(&rechecked.result, &rechecked.state);
        fields.push((
            "Verification Id",
            verification_id(&rechecked.result)
                .unwrap_or("undefined")
                .to_owned(),
        ));
        fields.push(("Approved Evidence", rechecked.approved_evidence.clone()));
        if human_required {
            fields.push(("Session", session.to_owned()));
            fields.push(("User Input", "Approve".to_owned()));
        } else {
            fields.push(("Autonomous", "true".to_owned()));
        }
        if let Some(words) = words.filter(|words| !words.is_empty()) {
            fields.push(("Person Reply", words));
        }
        if not_finished.is_some() {
            fields.push(("Review", "not finished".to_owned()));
        }
        wf.append_row(held, "GATE_APPROVED", &fields)?;
        if human_required {
            protected::consume(wf, held, session)?;
        }
        let result = snapshot(wf, unit, kind, false)?.result;
        Ok(if notices.is_empty() {
            result
        } else {
            with(
                result,
                "change_notices",
                notices.into_iter().map(Value::from).collect(),
            )
        })
    })
}

/// `changeRequestWords`: the person's lines as what to change, leaving out
/// a line that is only an option pick.
fn change_request_words(words: Option<&str>) -> String {
    // `split(/\r?\n/)` then `trim`: a `\r` left by splitting at `\n` is
    // trimmed off with the rest.
    words
        .unwrap_or("")
        .split('\n')
        .map(|line| trim(line).to_owned())
        .filter(|line| {
            !line.is_empty() && exact_option_pick(Some(line), &APPROVAL_GATE_LABELS).is_none()
        })
        .collect::<Vec<_>>()
        .join(" ")
}

/// `rejectConstructionCheckpoint`: the conductor reports the person's
/// change request. The reason is `--reason`, or else the person's words.
///
/// # Errors
///
/// Checkpoints are off; the person's reply to this question is not on
/// record, or picked the other choice; there is no reason fit for one line;
/// the evidence changed; or a write fails.
pub fn reject(
    wf: &Workflow,
    unit: &str,
    kind: Kind,
    given_reason: &str,
    session: &str,
) -> Result<Value> {
    locked(wf, "rejecting a Construction checkpoint", |held| {
        let current = snapshot(wf, unit, kind, false)?;
        enabled_with_stages(&current)?;
        let target = protected::target_digest(&Value::Object(approval_target(&current)));
        protected::require_response(wf, session, KIND, &target, "Request Changes")?;
        let words = protected::read_response(wf, session)?
            .and_then(|response| response.words().map(str::to_owned));
        let given = trim(given_reason);
        let reason = if given.is_empty() {
            change_request_words(words.as_deref())
        } else {
            given.to_owned()
        };
        if is_non_answer(Some(&reason))
            || len_utf16(&reason) > 8192
            || has_unsafe_single_line_character(&reason)
            || self_attributed_decision_marker(Some(&reason), DecisionKind::Rejection).is_some()
        {
            bail!(
                "Request Changes needs what the person asked to change, on one line, in --reason."
            );
        }
        let rechecked = snapshot(wf, unit, kind, false)?;
        if current.root != rechecked.root
            || current.result.get("fingerprint") != rechecked.result.get("fingerprint")
        {
            bail!("Construction checkpoint evidence changed before rejection.");
        }
        let mut fields = gate_fields(&rechecked.result, &rechecked.state);
        fields.push(("Session", session.to_owned()));
        fields.push(("User Input", "Request Changes".to_owned()));
        fields.push(("Feedback", reason.clone()));
        fields.push(("Reason", reason));
        if let Some(words) = words.filter(|words| !words.is_empty()) {
            fields.push(("Person Reply", words));
        }
        wf.append_row(held, "GATE_REJECTED", &fields)?;
        protected::consume(wf, held, session)?;
        Ok(snapshot(wf, unit, kind, false)?.result)
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::protected::PROTECTED_RESPONSE_WORDS_MAX_CHARS;

    #[test]
    fn a_change_request_leaves_out_the_picks() {
        assert_eq!(
            change_request_words(Some("Request Changes\r\n  rename it \n\n2\nand test it")),
            "rename it and test it"
        );
        assert_eq!(change_request_words(None), "");
        assert_eq!(PROTECTED_RESPONSE_WORDS_MAX_CHARS, 8000);
    }
}
