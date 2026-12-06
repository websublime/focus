//! The `focus` command.
//!
//! The command tree follows upstream's `aidlc` so that a hook registration or
//! a skill written for one reads the same for the other: engine internals live
//! under `engine`: `engine graph <verb>` is upstream's `aidlc-graph.ts`,
//! `engine audit <verb>` its `aidlc-audit.ts`, `engine runtime <verb>` its
//! `aidlc-runtime.ts`, `engine state <verb>` its `aidlc-state.ts` and
//! `engine utility <verb>` its `aidlc-utility.ts`.
//! Arguments are parsed by hand, as upstream does: the engine's usage and
//! error text is part of what agents read, so it is written, not generated.

mod args;
mod audit;
mod bolt;
mod graph;
mod hook;
mod jump;
mod log;
mod report;
mod review_brief;
mod runtime;
mod state;
mod utility;

use std::process::ExitCode;

use args::Args;

const USAGE: &str = "\
Usage: focus <command>

Commands:
  engine graph compile         Compile stage-graph.json and scope-grid.json
  engine graph topo            Print the stages in dependency order
  engine graph cycles          Report dependency cycles
  engine graph scope           Print the stages a scope executes
  engine graph artifacts       List every artifact any stage produces
  engine graph producers       List the stages that produce an artifact
  engine graph consumers       List the stages that consume an artifact
  engine graph validate-scope  Check a scope's stages have their inputs
  engine graph validate-grid   Check a proposed plan
  engine graph ars             Compute the arithmetic behind a tailored plan
  engine graph resolve         Write or print a scope's plan
  engine graph export          Print the graph, scopes and agents as one document
  engine audit append          Append a diagnostic event to the audit ledger
  engine audit append-batch    Append several events as one write
  engine audit append-raw      Append a free-form note
  engine audit history         Print the active record's events and notes
  engine runtime compile       Write the active record's runtime graph
  engine runtime read          Print one stage's row of the runtime graph
  engine runtime summary       Print the runtime graph's numbers
  engine state get             Print one field of the active record's state file
  engine state set             Set fields of the state file
  engine state checkbox        Set the state of stages in Stage Progress
  engine state count           Count the stages in one state
  engine state advance ...     Move the work through its stages (see --help)
  engine state gate-start ...  Open a stage's approval gate; approve, reject, revise it
  engine state park            Stop the work where it is; unpark takes it up again
  engine jump resolve          Where a jump would land
  engine jump execute          Move the work to another stage
  engine bolt checkpoint       What a unit's Construction checkpoint stands at
  engine review-brief context  Print the findings a stage's reviews stand at
  engine review-brief review   Print what the person reads at a stage's gate, and keep it
  engine utility detect        Scan the workspace: project type, languages, build system
  engine utility intent-create Create a piece of work
  engine utility now           Print the engine's time
  engine hook <name>           Run a harness hook on the payload on stdin

Run `focus engine graph --help`, `focus engine audit --help`,
`focus engine runtime --help`, `focus engine state --help`,
`focus engine jump --help` or `focus engine utility --help` for the options
of each.";

/// How a command failed.
pub enum Failure {
    /// A message to print as it is.
    Message(String),
    /// The command already printed everything it had to say.
    Reported,
    /// The command already printed everything, and exits with this code (a
    /// hook's own code).
    Code(i32),
}

impl From<String> for Failure {
    fn from(message: String) -> Self {
        Self::Message(message)
    }
}

impl From<&str> for Failure {
    fn from(message: &str) -> Self {
        Self::Message(message.to_owned())
    }
}

fn main() -> ExitCode {
    let mut args = match Args::from_env() {
        Ok(args) => args,
        Err(message) => {
            eprintln!("{message}");
            return ExitCode::FAILURE;
        }
    };
    let outcome: Result<(), Failure> = match args.next_positional().as_deref() {
        None | Some("--help" | "-h") => {
            println!("{USAGE}");
            Ok(())
        }
        Some("--version" | "-V") => {
            println!("focus {}", env!("CARGO_PKG_VERSION"));
            Ok(())
        }
        Some("engine") => match args.next_positional().as_deref() {
            Some("graph") => graph::run(&mut args),
            Some("audit") => audit::run(&mut args),
            Some("hook") => hook::run(&mut args),
            Some("bolt") => bolt::run(&mut args),
            Some("jump") => jump::run(&mut args),
            Some("log") => log::run(&mut args),
            Some("review-brief") => review_brief::run(&mut args),
            Some("runtime") => runtime::run(&mut args),
            Some("state") => state::run(&mut args),
            Some("utility") => utility::run(&mut args),
            Some(other) => Err(format!(
                "Unknown engine command: {other}. Valid: audit, bolt, graph, hook, jump, log, review-brief, runtime, state, utility"
            )
            .into()),
            None => Err(
                "Usage: focus engine <command>. Valid: audit, bolt, graph, hook, jump, log, review-brief, runtime, state, utility"
                    .into(),
            ),
        },
        // Development aid: answers oracle cases for the parity corpus.
        Some("dev") => match args.next_positional().as_deref() {
            Some("oracle") => graph::oracle(&mut args).map_err(Failure::from),
            _ => Err("Usage: focus dev oracle <cases.ndjson> [--installed <project>]".into()),
        },
        Some(other) => Err(format!("Unknown command: {other}. Run `focus --help`.").into()),
    };
    match outcome {
        Ok(()) => ExitCode::SUCCESS,
        Err(Failure::Message(message)) => {
            eprintln!("{message}");
            ExitCode::FAILURE
        }
        Err(Failure::Reported) => ExitCode::FAILURE,
        Err(Failure::Code(code)) => ExitCode::from(u8::try_from(code).unwrap_or(1)),
    }
}
