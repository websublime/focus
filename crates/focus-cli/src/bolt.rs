//! `focus engine bolt <verb>`: `checkpoint --action status` reads a unit's
//! Construction checkpoint, `--action verify` runs the command that
//! verifies it, and `--action ask`, `approve` and `reject` put it to the
//! person and record their decision. Every other verb is refused by name
//! until it is ported.
//!
//! Mirrors `main`, `parseFlags`, `handleCheckpoint` and `error` in
//! `aidlc-bolt.ts`.

use focus_js::text::trim;
use focus_lifecycle::checkpoint::{self, Kind};
use focus_lifecycle::checkpoint_approval;
use focus_lifecycle::workflow::Workflow;
use focus_workspace::records::{self, Invoker, Selector};

use crate::Failure;
use crate::args::Args;
use crate::report::{Context, Refusal};

const HELP: &str = "\
Usage: focus engine bolt <verb> [--project-dir <dir>]

A unit's bolt and its Construction checkpoint.

  checkpoint --unit <name> [--kind unit|skeleton] [--action status]
                           What the unit's checkpoint stands at: the evidence of each
                           per-unit Construction stage, its fingerprint, whether it was
                           verified and approved
  checkpoint --unit <name> [--kind unit|skeleton] --action verify [--over-unfinished-review]
                           Run the verification command the person authorized against the
                           unit's work, and record its proof; exits 1 when it did not pass
  checkpoint --unit <name> [--kind unit|skeleton] --action ask [--session <id>]
                           Ask the person to approve the verified checkpoint
  checkpoint --unit <name> [--kind unit|skeleton] --action approve [--user-input <reply>] [--session <id>]
                           Record the person's approval of the checkpoint they were asked about
  checkpoint --unit <name> [--kind unit|skeleton] --action reject [--reason <text>] [--session <id>]
                           Record the person's change request; the reason is their words when none is given
";

/// The verbs upstream knows that Focus does not run yet.
const NOT_PORTED: [&str; 9] = [
    "start",
    "complete",
    "fail",
    "abort",
    "set-autonomy",
    "swarm-checkpoint",
    "dispatch-event",
    "hold-merge",
    "release-merge",
];

pub fn run(args: &mut Args) -> Result<(), Failure> {
    if matches!(args.peek(), Some("--help" | "-h")) {
        println!("{HELP}");
        return Ok(());
    }
    let command = trim(&format!("focus-bolt {}", args.remaining().join(" "))).to_owned();
    let project_dir = match args.value("--project-dir") {
        Ok(project_dir) => project_dir,
        Err(message) => return Err(Failure::Message(message)),
    };
    let harness = match args.value("--harness") {
        Ok(harness) => harness,
        Err(message) => return Err(Failure::Message(message)),
    };
    let context = Context {
        project_dir,
        harness,
        tool: "focus-bolt",
        command,
        selector: Selector::default(),
    };
    match answer(args, &context) {
        Ok((text, true)) => {
            println!("{text}");
            Ok(())
        }
        // A verification that did not pass prints the checkpoint and fails.
        Ok((text, false)) => {
            println!("{text}");
            Err(Failure::Code(1))
        }
        Err(refusal) => Err(context.refuse(&refusal)),
    }
}

/// `parseFlags`: each `--name` takes the argument after it.
fn parse_flags(args: &[String]) -> Result<Vec<(String, String)>, Refusal> {
    let mut flags: Vec<(String, String)> = Vec::new();
    let mut index = 0;
    while index < args.len() {
        let arg = &args[index];
        if !arg.starts_with("--") {
            index += 1;
            continue;
        }
        let Some(value) = args.get(index + 1) else {
            return Err(Refusal::of(format!(
                "{arg} expects a value, got end of arguments."
            )));
        };
        if value.starts_with("--") {
            return Err(Refusal::of(format!(
                "{arg} expects a value, got another flag: \"{value}\". Did you forget the value?"
            )));
        }
        let name = arg[2..].to_owned();
        flags.retain(|(known, _)| *known != name);
        flags.push((name, value.clone()));
        index += 2;
    }
    Ok(flags)
}

fn answer(args: &mut Args, context: &Context) -> Result<(String, bool), Refusal> {
    let rest = args.take_rest();
    let verb = rest.first().map(String::as_str);
    match verb {
        Some("checkpoint") => checkpoint(&rest[1..], context),
        Some(verb) if NOT_PORTED.contains(&verb) => Err(Refusal::of(format!(
            "bolt {verb} is not ported to Focus yet: only `bolt checkpoint` runs."
        ))),
        other => Err(Refusal::of(format!(
            "Unknown subcommand: {}. Valid: start, complete, fail, abort, set-autonomy, checkpoint, swarm-checkpoint, dispatch-event, hold-merge, release-merge",
            other.unwrap_or("undefined")
        ))),
    }
}

/// `handleCheckpoint`, for `--action status`.
fn checkpoint(args: &[String], context: &Context) -> Result<(String, bool), Refusal> {
    let over_unfinished = args.iter().any(|arg| arg == "--over-unfinished-review");
    let kept: Vec<String> = args
        .iter()
        .filter(|arg| *arg != "--over-unfinished-review")
        .cloned()
        .collect();
    let flags = parse_flags(&kept)?;
    let flag = |name: &str| {
        flags
            .iter()
            .find(|(known, _)| known == name)
            .map(|(_, value)| value.as_str())
    };
    if over_unfinished && flag("action") != Some("verify") {
        return Err(Refusal::of(
            "checkpoint --over-unfinished-review goes with --action verify.",
        ));
    }
    if flag("check-cmd").is_some() {
        return Err(Refusal::of(format!(
            "checkpoint no longer accepts --check-cmd. {} Run checkpoint --action verify without --check-cmd.",
            focus_lifecycle::construction_policy::VERIFICATION_RECOVERY
        )));
    }
    let Some(unit) = flag("unit").filter(|unit| !unit.is_empty()) else {
        return Err(Refusal::of("checkpoint requires --unit <name>"));
    };
    let Some(kind) = Kind::of(flag("kind").unwrap_or("unit")) else {
        return Err(Refusal::of("checkpoint --kind must be unit or skeleton"));
    };
    match flag("action").unwrap_or("status") {
        "status" => {
            let layout = context.workspace()?;
            let invoker = Invoker::from_env();
            let selection = records::resolve_selection(&layout, &Selector::default(), &invoker)?;
            let wf = Workflow::open(layout, selection, invoker)?;
            Ok((
                focus_js::json::stringify(&checkpoint::status(&wf, unit, kind)?),
                true,
            ))
        }
        "verify" => {
            let layout = context.workspace()?;
            let invoker = Invoker::from_env();
            let selection = records::resolve_selection(&layout, &Selector::default(), &invoker)?;
            let wf = Workflow::open(layout, selection, invoker)?;
            let result =
                focus_lifecycle::checkpoint_verify::verify(&wf, unit, kind, over_unfinished)?;
            let verified = result.get("verified") == Some(&serde_json::Value::Bool(true));
            Ok((focus_js::json::stringify(&result), verified))
        }
        action @ ("ask" | "approve" | "reject") => {
            let layout = context.workspace()?;
            let invoker = Invoker::from_env();
            // `checkpointSession`: `--session`, or the session this command
            // runs in; the ask and a rejection need one, and so does an
            // approval that reports the person's reply.
            let required = action != "approve" || flag("user-input").is_some();
            let flagged = flag("session")
                .map(trim)
                .filter(|session| !session.is_empty());
            let session = match flagged {
                Some(session) => session.to_owned(),
                None => records::invoking_session_id(&layout, &invoker)?.unwrap_or_default(),
            };
            if required && session.is_empty() {
                return Err(Refusal::of(
                    "Could not tell which session this is. Run the command again with --session set to the Runtime Session shown in this session's AI-DLC context.",
                ));
            }
            let selection = records::resolve_selection(&layout, &Selector::default(), &invoker)?;
            let wf = Workflow::open(layout, selection, invoker)?;
            let result = match action {
                "ask" => checkpoint_approval::ask(&wf, unit, kind, &session)?,
                "approve" => {
                    checkpoint_approval::approve(&wf, unit, kind, flag("user-input"), &session)?
                }
                _ => checkpoint_approval::reject(
                    &wf,
                    unit,
                    kind,
                    flag("reason").unwrap_or(""),
                    &session,
                )?,
            };
            Ok((focus_js::json::stringify(&result), true))
        }
        _ => Err(Refusal::of(
            "checkpoint --action must be status, ask, verify, approve or reject",
        )),
    }
}
