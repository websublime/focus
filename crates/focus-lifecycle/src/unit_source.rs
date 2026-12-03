//! A unit's own source, read for the piece of work in hand.
//!
//! [`read_manifest`] is `readUnitSourceManifest` with what it resolves
//! itself: the record of the piece of work, and the repositories it
//! records. The reading is [`focus_evidence::source::manifest`]'s.

use focus_evidence::source::manifest::{self, Manifest, Unread};

use crate::registry;
use crate::workflow::Workflow;

/// The source manifest of `unit` at `stage`, in the piece of work `wf`
/// selects.
///
/// # Errors
///
/// As [`manifest::read`].
pub fn read_manifest(wf: &Workflow, stage: &str, unit: &str) -> Result<Manifest, Unread> {
    manifest::read(
        &wf.layout.project,
        wf.record_dir().as_deref(),
        || {
            registry::intent_repos(
                &wf.layout,
                &wf.selection.space,
                wf.selection.intent.as_deref(),
            )
        },
        stage,
        unit,
    )
}
