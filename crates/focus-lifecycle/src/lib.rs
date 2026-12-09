//! Moving a piece of work through its stages.
//!
//! The state command's transitions are the orchestrator's bookkeeping once a
//! decision is made: `advance` closes a stage and opens the next in-scope
//! one, `finalize` closes one and moves the cursor without opening the next,
//! `complete-workflow` closes the last, `skip` passes a stage (and, with
//! `--route`, moves on from it), and `resume` reads where the work stands.
//! Each one runs whole under the workspace lock, the ledger rows first and
//! the state file after them, so the two never disagree.
//!
//! Before a transition changes anything it passes the admission chain
//! ([`admission`]): the workflow is not archived, the stage's declared
//! artifacts exist, a code-producing stage has source work, and the
//! evidence the stage owes is there. The evidence that is an `aidlc-log`
//! record (a summary confirmation, a reviewer's receipt, a pipeline's
//! handoffs) is the attestation's (M5), so a transition that owes it is
//! refused by name until then; with the ceremony off, the review class
//! `none`, or the kill switches set, upstream owes none and the transition
//! runs whole.
//!
//! The gate verbs (`gate-start`, `approve`, `reject`, `revise`, in
//! [`gates`]) record the person's decision at a stage's approval gate, once
//! their presence is on the ledger ([`presence`]) and their reply reads as
//! one ([`reply`]). `park` and `unpark` ([`park`]) stop the work and take it
//! up again; a jump ([`jump`]) moves it to another stage.
//!
//! Mirrors `handleAdvance`, `handleFinalize`, `handleCompleteWorkflow`,
//! `handleSkip`, `handleResume`, `handlePark`, `handleUnpark` and
//! `admitStageAction` in `aidlc-state.ts`, and `aidlc-jump.ts`.

pub mod admission;
pub mod artifacts;
pub mod ceremonies;
pub mod change_control;
pub mod checkpoint;
pub mod checkpoint_approval;
pub mod checkpoint_verify;
pub mod construction_gate;
pub mod construction_policy;
pub mod events;
pub mod gate;
pub mod gates;
pub mod guard_attempt;
pub mod guard_refusal;
pub mod guard_series;
pub mod jump;
pub mod lookup;
pub mod oracle;
pub mod park;
pub mod pipeline_evidence;
pub mod presence;
pub mod protected;
pub mod registry;
pub mod reply;
pub mod review_artifacts;
pub mod review_attempt;
pub mod review_brief;
pub mod review_decisions;
pub mod review_derived;
pub mod review_pending;
pub mod review_receipts;
pub mod review_request;
pub mod rows;
pub mod run_floor;
pub mod stage;
pub mod status;
pub mod summary_evidence;
pub mod transitions;
pub mod unit;
pub mod unit_lifecycle;
pub mod unit_source;
pub mod validity;
pub mod workflow;
