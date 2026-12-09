//! `bolt checkpoint --action verify`: the command the person authorized,
//! run against the unit's work as it is, and its proof.
//!
//! The proof is written before the command runs (a new check revokes an
//! earlier pass, a crash included), the command runs with no lock held, and
//! the checkpoint is read again after it: the proof says the check passed
//! only when the unit's evidence is the one it started from. A check that
//! changed the unit's files (a formatter, a generator) runs once more,
//! against the files as they are then, and that run decides.
//!
//! Mirrors `verifyConstructionCheckpoint`, `verifyOnce`, `requireReady`,
//! `approvedUnitChanges`, `capturedOutput` and `outputTail` in
//! `aidlc-construction-checkpoints.ts`.

use std::io::Read;
use std::path::Path;
use std::process::{Command, Stdio};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use focus_js::{EngineError, Result, bail, json};
use focus_state::fields::get_field;
use focus_workspace::files;
use focus_workspace::lock::WorkspaceLock;
use focus_workspace::records::{self, Selector};
use serde_json::{Map, Value};
use sha2::{Digest, Sha256};

use crate::artifacts::{self, Dag};
use crate::change_control::{self, Accepted};
use crate::checkpoint::{Kind, PROOF_DIR, Snapshot, read_proof, reviews_named, snapshot};
use crate::construction_policy::VERIFICATION_RECOVERY;
use crate::gate::withdraw_protected_questions;
use crate::guard_refusal::construction_checkpoints_apply;
use crate::presence;
use crate::review_receipts::AcceptedChange;
use crate::workflow::Workflow;

/// The longest a check runs (`EXTENDED_SUBPROCESS_TIMEOUT_MS`).
const CHECK_TIMEOUT: Duration = Duration::from_millis(1_800_000);
/// The bytes of each stream's end the proof keeps.
const CHECK_OUTPUT_TAIL_BYTES: usize = 2048;

const CHECK_KEPT_CHANGING: &str = "The check changed this Unit's files each time it ran, so no one version of them passed. Use a check that leaves the files as they are, then verify again.";

/// `verifyConstructionCheckpoint`.
///
/// # Errors
///
/// The checkpoint is not ready, no command is authorized, the record
/// changed under the check, or a write fails.
pub fn verify(
    wf: &Workflow,
    unit: &str,
    kind: Kind,
    over_unfinished_review: bool,
) -> Result<Value> {
    let first = verify_once(wf, unit, kind, false, over_unfinished_review)?;
    if !first.1 {
        return Ok(first.0);
    }
    let second = verify_once(wf, unit, kind, true, over_unfinished_review)?.0;
    let notices: Vec<Value> = [&first.0, &second]
        .iter()
        .flat_map(|result| {
            result
                .get("change_notices")
                .and_then(Value::as_array)
                .cloned()
                .unwrap_or_default()
        })
        .collect();
    Ok(if notices.is_empty() {
        second
    } else {
        with_notices(second, notices)
    })
}

fn with_notices(result: Value, notices: Vec<Value>) -> Value {
    let Value::Object(mut map) = result else {
        return result;
    };
    map.insert("change_notices".into(), Value::Array(notices));
    Value::Object(map)
}

/// `locked`: the workspace's lock, over the piece of work selected when the
/// command began.
pub(crate) fn locked<T>(
    wf: &Workflow,
    purpose: &str,
    body: impl FnOnce(&WorkspaceLock) -> Result<T>,
) -> Result<T> {
    let Some(root) = wf.record_dir() else {
        bail!("Construction checkpoint requires an active intent.");
    };
    let held = wf.lock(purpose)?;
    if active_record(wf).as_deref() != Some(root.as_path()) {
        bail!("Active intent changed before Construction checkpoint.");
    }
    body(&held)
}

/// The record the workspace's cursor names now.
fn active_record(wf: &Workflow) -> Option<std::path::PathBuf> {
    records::resolve_selection(&wf.layout, &Selector::default(), &wf.invoker)
        .ok()?
        .record_dir(&wf.layout)
}

/// `requireReady`: a checkpoint that is not ready refuses, with the step
/// that finishes it.
pub(crate) fn require_ready(wf: &Workflow, current: &Snapshot) -> Result<()> {
    let result = &current.result;
    if result.get("ready") == Some(&Value::Bool(true)) {
        return Ok(());
    }
    let unit = result
        .get("unit")
        .and_then(Value::as_str)
        .unwrap_or_default();
    let errors: Vec<&str> = result
        .get("errors")
        .and_then(Value::as_array)
        .map(|errors| errors.iter().filter_map(Value::as_str).collect())
        .unwrap_or_default();
    let step = result.get("rereview").and_then(Value::as_object);
    let text = |name: &str| step.and_then(|step| step.get(name)).and_then(Value::as_str);
    let command = text("command").unwrap_or("undefined");
    let unfinished = text("unfinished");
    let finish = if unfinished == Some("not-ready") {
        format!(
            "repair what it found, request the next pass with `{command}`, record the verdict, then verify"
        )
    } else {
        format!("request it again with `{command}`, record the verdict, then verify")
    };
    let rereview = match step {
        None => String::new(),
        Some(step) => {
            let stage = text("stage").unwrap_or_default();
            if step
                .get("first")
                .is_some_and(|first| first != &Value::Bool(false) && !first.is_null())
            {
                format!(
                    " The {} for {unit} was never asked for in this run of its work: request it with `{command}`, record the verdict, then verify.",
                    reviews_named(wf, &[stage.to_owned()])
                )
            } else if let Some(unfinished) = unfinished {
                let state = if unfinished == "no-verdict" {
                    "did not finish"
                } else {
                    "is NOT-READY with a pass left"
                };
                let then = if current.over_allowed {
                    format!(
                        "If the person said to approve {unit} as it is (their words since the last question), verify with --over-unfinished-review; otherwise finish the review: {finish}."
                    )
                } else {
                    format!("Finish it first, without asking the person: {finish}.")
                };
                format!(
                    " The {} for {unit} {state}. {then}",
                    reviews_named(wf, &[stage.to_owned()])
                )
            } else {
                format!(
                    " What {stage} reviewed changed since its review: request the re-check with `{command}`, record the verdict, then verify."
                )
            }
        }
    };
    bail!(
        "Construction checkpoint is not ready: {}{rereview}",
        errors.join(" ")
    )
}

/// `approvedUnitChanges`: the changes to approved units' work that their
/// Guard Policy accepted, for every approved unit but `except`. Evidence
/// that cannot be read is unfinished work, and gives none.
pub(crate) fn approved_unit_changes(
    wf: &Workflow,
    state: &str,
    except: Option<&str>,
) -> Vec<(&'static str, AcceptedChange)> {
    if !construction_checkpoints_apply(wf, state) {
        return Vec::new();
    }
    let Dag::Ok { batches, units, .. } = artifacts::resolve_bolt_dag(wf) else {
        return Vec::new();
    };
    let first = batches.iter().flatten().next().cloned();
    let mut accepted = Vec::new();
    for unit in &units {
        if Some(unit.as_str()) == except {
            continue;
        }
        let Ok(skeleton_on) = skeleton_on(wf, state) else {
            continue;
        };
        let kind = if skeleton_on && first.as_deref() == Some(unit.as_str()) {
            Kind::Skeleton
        } else {
            Kind::Unit
        };
        if let Ok(current) = snapshot(wf, unit, kind, false)
            && current.result.get("approved") == Some(&Value::Bool(true))
        {
            accepted.extend(current.accepted);
        }
    }
    accepted
}

/// `constructionSkeletonOn`: the work begins with a walking skeleton, by its
/// own stance or its scope's.
pub(crate) fn skeleton_on(wf: &Workflow, state: &str) -> Result<bool> {
    match get_field(state, "Skeleton Stance") {
        Some("on") => Ok(true),
        Some("scope-dependent") => {
            let all = focus_graph::scopes::load_all(&wf.layout.scopes_dir())?;
            let manifest = focus_workspace::manifest::HarnessManifest::read(&wf.layout.manifest())?;
            let scope = get_field(state, "Scope").unwrap_or_default();
            Ok(focus_graph::scopes::enabled(&all, &manifest)
                .iter()
                .any(|meta| meta.name == scope && meta.skeleton))
        }
        _ => Ok(false),
    }
}

/// What the check left in one stream: its size, its digest, and its end.
struct Captured {
    bytes: u64,
    sha256: String,
    tail: Vec<u8>,
}

/// `capturedOutput`: the stream read back from its file in chunks, so a
/// verbose suite is never cut short by a memory cap.
fn captured(path: &Path) -> Result<Captured> {
    let keep = CHECK_OUTPUT_TAIL_BYTES + 4;
    let mut file = std::fs::File::open(path).map_err(|err| EngineError::new(err.to_string()))?;
    let mut hash = Sha256::new();
    let mut tail: Vec<u8> = Vec::new();
    let mut bytes = 0u64;
    let mut chunk = vec![0u8; 64 * 1024];
    loop {
        let read = file
            .read(&mut chunk)
            .map_err(|err| EngineError::new(err.to_string()))?;
        if read == 0 {
            break;
        }
        hash.update(&chunk[..read]);
        bytes += read as u64;
        tail.extend_from_slice(&chunk[..read]);
        if tail.len() > keep {
            tail.drain(..tail.len() - keep);
        }
    }
    Ok(Captured {
        bytes,
        sha256: hex(&hash.finalize()),
        tail,
    })
}

/// `outputTail`: the last bytes of a stream as text, starting on a whole
/// code point, every control character but a newline and a tab replaced.
fn output_tail(output: &[u8]) -> String {
    let mut start = output.len().saturating_sub(CHECK_OUTPUT_TAIL_BYTES);
    if start > 0 {
        while start < output.len() && output[start] & 0xc0 == 0x80 {
            start += 1;
        }
    }
    String::from_utf8_lossy(&output[start..])
        .chars()
        .map(|c| {
            if c.is_control() && c != '\n' && c != '\t' {
                '\u{fffd}'
            } else {
                c
            }
        })
        .collect()
}

fn hex(bytes: &[u8]) -> String {
    use std::fmt::Write;
    bytes.iter().fold(String::new(), |mut out, byte| {
        let _ = write!(out, "{byte:02x}");
        out
    })
}

fn empty_sha256() -> String {
    hex(&Sha256::digest(b""))
}

/// `new Date().toISOString()`: UTC, to the millisecond.
fn iso_now() -> String {
    let now = SystemTime::now();
    let millis = now
        .duration_since(UNIX_EPOCH)
        .map_or(0, |since| since.subsec_millis());
    let seconds = focus_audit::time::iso_timestamp(now);
    format!("{}.{millis:03}Z", seconds.trim_end_matches('Z'))
}

/// `randomUUID`: a random version 4 id.
fn random_uuid() -> Result<String> {
    let mut bytes = [0u8; 16];
    getrandom::fill(&mut bytes).map_err(|err| EngineError::new(err.to_string()))?;
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    let hexed = hex(&bytes);
    Ok(format!(
        "{}-{}-{}-{}-{}",
        &hexed[..8],
        &hexed[8..12],
        &hexed[12..16],
        &hexed[16..20],
        &hexed[20..]
    ))
}

fn proof_text(proof: &Map<String, Value>) -> String {
    format!(
        "{}\n",
        json::stringify_pretty(&Value::Object(proof.clone()))
    )
}

/// How the check ended.
struct Ended {
    status: Option<i32>,
    signal: Option<String>,
    error: Option<String>,
}

/// The check, run by the platform's shell from the project, its streams
/// written to files.
fn run_check(project: &Path, command: &str, out: &Path, err: &Path) -> Result<Ended> {
    let open =
        |path: &Path| std::fs::File::create(path).map_err(|err| EngineError::new(err.to_string()));
    let (shell, mut child) = if cfg!(windows) {
        let shell = std::env::var("ComSpec").unwrap_or_else(|_| "cmd.exe".to_owned());
        let mut cmd = Command::new(&shell);
        cmd.args(["/d", "/s", "/c"]);
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            cmd.raw_arg(format!("\"{command}\""));
            cmd.creation_flags(0x0800_0000);
        }
        (shell, cmd)
    } else {
        let shell = if Path::new("/bin/bash").exists() {
            "/bin/bash"
        } else {
            "/bin/sh"
        };
        let mut cmd = Command::new(shell);
        cmd.args(["-c", command]);
        (shell.to_owned(), cmd)
    };
    child
        .current_dir(project)
        .stdin(Stdio::null())
        .stdout(open(out)?)
        .stderr(open(err)?);
    let mut running = match child.spawn() {
        Ok(running) => running,
        Err(error) => {
            let code = match error.kind() {
                std::io::ErrorKind::NotFound => "ENOENT".to_owned(),
                std::io::ErrorKind::PermissionDenied => "EACCES".to_owned(),
                _ => error.to_string(),
            };
            return Ok(Ended {
                status: None,
                signal: None,
                error: Some(format!("spawnSync {shell} {code}")),
            });
        }
    };
    let started = Instant::now();
    loop {
        if let Some(status) = running
            .try_wait()
            .map_err(|err| EngineError::new(err.to_string()))?
        {
            return Ok(Ended {
                status: status.code(),
                signal: signal_name(&status),
                error: None,
            });
        }
        if started.elapsed() >= CHECK_TIMEOUT {
            let _ = running.kill();
            let _ = running.wait();
            return Ok(Ended {
                status: None,
                signal: Some("SIGKILL".to_owned()),
                error: Some(format!("spawnSync {shell} ETIMEDOUT")),
            });
        }
        std::thread::sleep(Duration::from_millis(20));
    }
}

#[cfg(unix)]
fn signal_name(status: &std::process::ExitStatus) -> Option<String> {
    use std::os::unix::process::ExitStatusExt;
    let number = status.signal()?;
    let name = match number {
        1 => "SIGHUP",
        2 => "SIGINT",
        3 => "SIGQUIT",
        4 => "SIGILL",
        5 => "SIGTRAP",
        6 => "SIGABRT",
        7 if cfg!(target_os = "linux") => "SIGBUS",
        8 => "SIGFPE",
        9 => "SIGKILL",
        10 if cfg!(target_os = "linux") => "SIGUSR1",
        11 => "SIGSEGV",
        12 if cfg!(target_os = "linux") => "SIGUSR2",
        13 => "SIGPIPE",
        14 => "SIGALRM",
        15 => "SIGTERM",
        _ => return Some(format!("SIG{number}")),
    };
    Some(name.to_owned())
}

#[cfg(not(unix))]
fn signal_name(_status: &std::process::ExitStatus) -> Option<String> {
    None
}

/// What verification read under the lock before the check.
struct Before {
    current: Snapshot,
    proof: Map<String, Value>,
    notices: Vec<String>,
    command: String,
}

/// `verifyOnce`: one run of the check. The second value says the check
/// changed the unit's files and runs once more.
fn verify_once(
    wf: &Workflow,
    unit: &str,
    kind: Kind,
    second_run: bool,
    over_unfinished_review: bool,
) -> Result<(Value, bool)> {
    let person_allows =
        over_unfinished_review && presence::person_spoke_since_gate(wf, false, true, false);
    let proof_rel = format!("{PROOF_DIR}/{unit}/{}.json", kind.word());
    let before = locked(wf, "verifying a Construction checkpoint", |held| {
        withdraw_protected_questions(wf, held)?;
        let current = snapshot(wf, unit, kind, person_allows)?;
        require_ready(wf, &current)?;
        let mut changes = approved_unit_changes(wf, &current.state, Some(unit));
        changes.extend(current.accepted.iter().cloned());
        if !changes.is_empty() {
            change_control::governed_guard_policy(wf, held, &current.state)?;
        }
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
        let Some((command, sha)) = current.verification_command.clone() else {
            bail!(
                "Construction verification requires the state's command and a matching current VERIFICATION_COMMAND_RECORDED receipt. {VERIFICATION_RECOVERY}"
            );
        };
        let mut proof = Map::new();
        proof.insert("version".into(), 4.into());
        proof.insert("id".into(), random_uuid()?.into());
        proof.insert("kind".into(), kind.word().into());
        proof.insert("unit".into(), unit.into());
        proof.insert("fingerprint".into(), current.result["fingerprint"].clone());
        proof.insert("command_sha256".into(), sha.into());
        proof.insert("command_label".into(), command.as_str().into());
        proof.insert("started_at".into(), iso_now().into());
        proof.insert("finished_at".into(), Value::Null);
        proof.insert("exit_code".into(), Value::Null);
        proof.insert("signal".into(), Value::Null);
        proof.insert("error".into(), Value::Null);
        proof.insert("stdout_bytes".into(), 0.into());
        proof.insert("stderr_bytes".into(), 0.into());
        proof.insert("stdout_sha256".into(), empty_sha256().into());
        proof.insert("stderr_sha256".into(), empty_sha256().into());
        proof.insert("stdout_tail".into(), "".into());
        proof.insert("stderr_tail".into(), "".into());
        proof.insert("evidence_unchanged".into(), false.into());
        proof.insert("verified".into(), false.into());
        // Starting a new check revokes an earlier pass, a crash included.
        files::write_record_file_no_follow(
            &current.root,
            &proof_rel,
            proof_text(&proof).as_bytes(),
        )?;
        Ok(Before {
            current,
            proof,
            notices,
            command,
        })
    })?;

    let output_dir = tempfile_dir()?;
    let (out_path, err_path) = (output_dir.join("stdout"), output_dir.join("stderr"));
    let ran = run_check(&wf.layout.project, &before.command, &out_path, &err_path)
        .and_then(|ended| Ok((ended, captured(&out_path)?, captured(&err_path)?)));
    let _ = std::fs::remove_dir_all(&output_dir);
    let (ended, stdout, stderr) = ran?;

    let mut proof = before.proof.clone();
    proof.insert("finished_at".into(), iso_now().into());
    proof.insert(
        "exit_code".into(),
        ended.status.map_or(Value::Null, Value::from),
    );
    proof.insert(
        "signal".into(),
        ended.signal.clone().map_or(Value::Null, Value::from),
    );
    proof.insert("stdout_bytes".into(), stdout.bytes.into());
    proof.insert("stderr_bytes".into(), stderr.bytes.into());
    proof.insert("stdout_sha256".into(), stdout.sha256.into());
    proof.insert("stderr_sha256".into(), stderr.sha256.into());
    proof.insert("stdout_tail".into(), output_tail(&stdout.tail).into());
    proof.insert("stderr_tail".into(), output_tail(&stderr.tail).into());
    proof.insert(
        "error".into(),
        ended.error.clone().map_or(Value::Null, Value::from),
    );

    let held = wf.lock("recording a Construction checkpoint's verification")?;
    let root = &before.current.root;
    let id = proof.get("id").cloned();
    let still_ours = read_proof(root, &proof_rel)?.and_then(|now| now.get("id").cloned()) == id;
    if !still_ours {
        bail!("Construction checkpoint verification was superseded by another check.");
    }
    let after = match snapshot(wf, unit, kind, person_allows) {
        Ok(after) => after,
        Err(error) => {
            proof.insert(
                "error".into(),
                format!(
                    "Evidence became unavailable after check: Error: {}",
                    error.message()
                )
                .into(),
            );
            files::write_record_file_no_follow(root, &proof_rel, proof_text(&proof).as_bytes())?;
            return Err(error);
        }
    };
    let same_root = &after.root == root;
    let after_ready = after.result.get("ready") == Some(&Value::Bool(true));
    let same_command = after
        .verification_command
        .as_ref()
        .map(|(_, sha)| sha.as_str())
        == proof.get("command_sha256").and_then(Value::as_str);
    let evidence_unchanged = same_root
        && after_ready
        && after.result.get("fingerprint") == before.current.result.get("fingerprint")
        && same_command;
    proof.insert("evidence_unchanged".into(), evidence_unchanged.into());
    let passed = ended.status == Some(0) && ended.signal.is_none() && ended.error.is_none();
    let changed_by_check = ended.signal.is_none()
        && ended.error.is_none()
        && !evidence_unchanged
        && same_root
        && after_ready
        && same_command;
    if changed_by_check && second_run {
        proof.insert("error".into(), CHECK_KEPT_CHANGING.into());
    }
    let verified = passed && proof.get("error") == Some(&Value::Null) && evidence_unchanged;
    proof.insert("verified".into(), verified.into());
    files::write_record_file_no_follow(root, &proof_rel, proof_text(&proof).as_bytes())?;
    if !same_root {
        bail!("Active intent changed during Construction verification.");
    }
    let result = &before.current.result;
    let stages: Vec<String> = result
        .get("stages")
        .and_then(Value::as_array)
        .map(|stages| {
            stages
                .iter()
                .filter_map(Value::as_str)
                .map(str::to_owned)
                .collect()
        })
        .unwrap_or_default();
    let floors = result.get("run_floors").and_then(Value::as_object);
    let text = |value: Option<&Value>| value.and_then(Value::as_str).unwrap_or_default().to_owned();
    let mut fields: Vec<(&str, String)> = vec![
        ("Unit", unit.to_owned()),
        ("Kind", kind.word().to_owned()),
        ("Stage", stages.last().cloned().unwrap_or_default()),
        ("Stages", stages.join(", ")),
        ("Verification Id", text(proof.get("id"))),
        ("Fingerprint", text(proof.get("fingerprint"))),
        ("Command SHA-256", text(proof.get("command_sha256"))),
        (
            "Exit Code",
            ended
                .status
                .map_or_else(|| "null".to_owned(), |code| code.to_string()),
        ),
        ("Verified", verified.to_string()),
        ("Run floor", text(result.get("run_floor"))),
    ];
    if !before.current.waived_stages.is_empty() {
        let waived: Map<String, Value> = before
            .current
            .waived_stages
            .iter()
            .map(|stage| {
                (
                    stage.clone(),
                    floors
                        .and_then(|floors| floors.get(stage))
                        .cloned()
                        .unwrap_or(Value::Null),
                )
            })
            .collect();
        fields.push((
            "Review Not Finished",
            json::stringify(&Value::Object(waived)),
        ));
    }
    wf.emit_plain(&held, "CHECKPOINT_VERIFICATION_RECORDED", &fields)?;
    let result = snapshot(wf, unit, kind, false)?.result;
    drop(held);
    let result = if before.notices.is_empty() {
        result
    } else {
        with_notices(
            result,
            before
                .notices
                .iter()
                .map(|notice| notice.as_str().into())
                .collect(),
        )
    };
    Ok((result, changed_by_check && !second_run))
}

/// `mkdtempSync(join(tmpdir(), "focus-check-"))`.
fn tempfile_dir() -> Result<std::path::PathBuf> {
    let mut bytes = [0u8; 6];
    getrandom::fill(&mut bytes).map_err(|err| EngineError::new(err.to_string()))?;
    let dir = std::env::temp_dir().join(format!("focus-check-{}", hex(&bytes)));
    std::fs::create_dir(&dir)
        .map_err(|err| EngineError::new(format!("{}: {err}", dir.display())))?;
    Ok(dir)
}
