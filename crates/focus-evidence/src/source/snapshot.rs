//! The listing a stage starts from, kept beside the record.
//!
//! A row that opens work on the source (the creation of a piece of work, a
//! jump, the start of a stage that produces code) carries a `Source
//! Baseline`: the hash of the project's source listing at that moment. The
//! listing itself is written once, under the hash it has, in the engine's
//! directory of the record
//! (`.focus-engine/source-review/<stage>/baseline-<hash>.tsv`), so that a
//! later reading can say which paths moved, and not only that something
//! did (`sourceBaselineAuditFields`, `writeBaselineSourceSnapshot`,
//! `aidlc-lib.ts` L25 555).
//!
//! A second snapshot is kept under a workspace fingerprint: the listing
//! behind the fingerprint a plan approval or a receipt binds to
//! (`workspace-<hash>.tsv`, with a first row that names the whole
//! fingerprint), so that a later drift is told to a person as paths
//! (`writeWorkspaceSourceSnapshot`, `workspaceSourceChangedPaths`, L25 733).
//!
//! A unit's snapshot is the listing its manifest's claims cover, under a
//! first row that binds the manifest's bytes (`unit-<unit>-<hash>.tsv`).
//! It is written twice: in the engine's directory, and in the record
//! itself, beside the unit's manifest
//! (`construction/<unit>/<stage>/reviewed-source-<hash>.tsv`), the copy a
//! clone of the project holds (`writeUnitSourceSnapshot`,
//! `readUnitSourceSnapshot`, L25 645).
//!
//! # Reading a snapshot back
//!
//! A snapshot is opened by its name and read, links followed, as upstream
//! reads it, and nothing is decided by the name. A baseline is the bytes
//! whose hash a row of the ledger carries, or it is not read: whatever the
//! name leads to is checked against that hash, whole. A workspace snapshot
//! is only ever told to a person as the paths that changed; the decision
//! compares the two fingerprints and never reads these bytes.
//!
//! # Tests that change no answer
//!
//! Kept where upstream has them, and no case can tell them apart from
//! their absence:
//!
//! - The record's directory is made before anything else: no row reaches
//!   the writer without a record there already.
//! - The snapshot's place is checked for a link a second time, after its
//!   directory is made: nothing but another process can put a link there
//!   in between. (The first check is the one that keeps a directory from
//!   being made through a link, and the corpus holds that case.)
//! - A file already at the snapshot's place is asked for by `exists`: a
//!   directory there fails either way, in the host's words.
//! - A row's fingerprint must be 64 lowercase hex digits before a file is
//!   looked for. Any other text of twelve characters or more names a file
//!   whose bytes cannot hash to it: the comparison with the whole hash
//!   decides the same.
//! - Where neither the engine's directory nor the earlier one holds the
//!   file, the path answered is the engine's: nothing is read from either.

use std::path::{Path, PathBuf};

use focus_js::{EngineError, Result, bail, re};
use focus_workspace::records::Selection;
use focus_workspace::{Layout, atomic, links, observer};
use sha2::{Digest, Sha256};

use focus_audit::units::validate_unit_name;

use super::listing::{self, Listing};
use super::raw;
use super::unit::{self, ClaimModel};
use super::walk::{Options, Stop, WorkspaceSource};

/// The field's name on a row.
pub const BASELINE_FIELD: &str = "Source Baseline";
/// `UNBINDABLE_FINGERPRINT`: the source could not be read into a listing,
/// in a project that is a git checkout.
pub const UNBINDABLE: &str = "unbindable";
/// The directory of the snapshots, under the engine's directory of a record.
const SNAPSHOT_DIR: &str = "source-review";

/// `writeSourceSnapshot`: `serialized` at `path`, which lies under
/// `record_root` and is never written through a link. A file already there
/// with the same bytes is the snapshot; with other bytes it is evidence a
/// row already names, and is not replaced.
fn write_snapshot(record_root: &Path, path: &Path, serialized: &str) -> Result<String> {
    let hash = listing::sha256(serialized);
    let made = |dir: &Path| {
        std::fs::create_dir_all(dir)
            .map_err(|err| EngineError::new(format!("{}: {err}", dir.display())))
    };
    let no_link = || -> Result<()> {
        let anchor = std::fs::canonicalize(record_root)
            .map_err(|err| EngineError::new(format!("{}: {err}", record_root.display())))?;
        let rel = path.strip_prefix(record_root).unwrap_or(path);
        links::refuse_link_in_chain(&anchor, rel)
    };
    made(record_root)?;
    no_link()?;
    if let Some(parent) = path.parent() {
        made(parent)?;
    }
    no_link()?;
    if path.exists() {
        let existing = std::fs::read(path)
            .map_err(|err| EngineError::new(format!("{}: {err}", path.display())))?;
        if existing == serialized.as_bytes() {
            return Ok(format!("sha256:{hash}"));
        }
        // A different payload at the same address is corruption or a
        // collision of the prefix: evidence already named is never destroyed.
        bail!(
            "Source snapshot address collision or corruption at {}",
            path.display()
        );
    }
    observer::refuse_write(observer::WRITE_FILE_ATOMIC)?;
    atomic::write_atomic(path, serialized.as_bytes())
        .map_err(|err| EngineError::new(format!("{}: {err}", path.display())))?;
    Ok(format!("sha256:{hash}"))
}

/// `writeBaselineSourceSnapshot`: the listing a stage starts from, written
/// under its own hash; the answer is the value of the row's field.
///
/// # Errors
///
/// No piece of work is selected, or the stage's name is not one; the
/// snapshot's place is behind a link; a different snapshot is already
/// there; the process is an observer.
pub fn write_baseline(
    layout: &Layout,
    selection: &Selection,
    stage_slug: &str,
    listing: &Listing,
) -> Result<String> {
    let record = selection
        .record_dir(layout)
        .filter(|_| re::test("^[a-z][a-z0-9-]*$", "", stage_slug));
    let Some(record) = record else {
        bail!("Cannot write source baseline without a valid active record and stage slug");
    };
    let serialized = listing::serialize(listing).map_err(EngineError::new)?;
    let hash = listing::sha256(&serialized);
    let path = selection
        .engine_dir(layout)
        .join(SNAPSHOT_DIR)
        .join(stage_slug)
        .join(format!("baseline-{}.tsv", &hash[..12]));
    write_snapshot(&record, &path, &serialized)
}

/// The directory a record's snapshots were kept in before the engine's
/// directory held them (`LEGACY_SOURCE_REVIEW_DIR`).
const LEGACY_SNAPSHOT_DIR: &str = ".focus-source-review";
/// `WORKSPACE_SNAPSHOT_HEADER`: the first word of a workspace snapshot.
const WORKSPACE_HEADER: &str = "workspace";

/// `validSourceSnapshotFingerprint`: the hash of a `sha256:` fingerprint.
fn fingerprint_hash(fingerprint: &str) -> Option<&str> {
    fingerprint
        .strip_prefix("sha256:")
        .filter(|hash| re::test("^[0-9a-f]{64}$", "", hash))
}

/// `sourceSnapshotReadPath`: where a snapshot of a stage is read from. A
/// snapshot a row names from before the engine's directory held them is
/// still found: the new place when the file is there, else the earlier
/// one. Nothing is written by this.
fn read_path(
    layout: &Layout,
    selection: &Selection,
    stage_slug: &str,
    file_name: &str,
) -> Option<PathBuf> {
    if !re::test("^[a-z][a-z0-9-]*$", "", stage_slug) {
        return None;
    }
    let record = selection.record_dir(layout)?;
    let path = selection
        .engine_dir(layout)
        .join(SNAPSHOT_DIR)
        .join(stage_slug)
        .join(file_name);
    if path.exists() {
        return Some(path);
    }
    let legacy = record
        .join(LEGACY_SNAPSHOT_DIR)
        .join(stage_slug)
        .join(file_name);
    Some(if legacy.exists() { legacy } else { path })
}

/// `readBaselineSourceSnapshot`: the listing a stage started from, read
/// back only when its bytes are the ones the row's fingerprint names. A
/// checkout with CRLF line ends holds the same listing.
///
/// # Errors
///
/// The verified bytes list a path no key can be made of, in upstream's
/// words (as [`listing::parse`]).
pub fn read_baseline(
    layout: &Layout,
    selection: &Selection,
    stage_slug: &str,
    fingerprint: &str,
) -> Result<Option<Listing>> {
    let Some(hash) = fingerprint_hash(fingerprint) else {
        return Ok(None);
    };
    let Some(path) = read_path(
        layout,
        selection,
        stage_slug,
        &format!("baseline-{}.tsv", &hash[..12]),
    ) else {
        return Ok(None);
    };
    let Some(text) = read_verified(&path, hash) else {
        return Ok(None);
    };
    listing::parse(&text).map_err(EngineError::new)
}

/// `readSourceSnapshot`: the text at `path` when its bytes are the ones
/// `hash` names, whole; a checkout with CRLF line ends holds the same
/// text.
fn read_verified(path: &Path, hash: &str) -> Option<String> {
    let bytes = std::fs::read(path).ok()?;
    let text = raw::committed_text_bytes(&bytes);
    let digest = |bytes: &[u8]| -> String {
        Sha256::digest(bytes)
            .iter()
            .map(|byte| format!("{byte:02x}"))
            .collect()
    };
    (digest(&text) == hash || digest(&bytes) == hash)
        .then(|| String::from_utf8_lossy(&text).into_owned())
}

/// `reviewedSourceEvidenceRelPath`: where, below a record, the committed
/// copy of a unit's snapshot lies, beside the unit's `source-manifest.json`
/// (`unitStageRecordRelPath`).
#[must_use]
pub fn reviewed_evidence_rel_path(unit: &str, stage_slug: &str, hash12: &str) -> String {
    format!("construction/{unit}/{stage_slug}/reviewed-source-{hash12}.tsv")
}

/// `writeUnitSourceSnapshot`: the listing a unit's claims cover, under a
/// first row that binds the manifest's bytes, written under its own hash
/// twice: in the record, beside the unit's manifest (the copy a clone of
/// the project holds, which the audit's rows already bind by this hash),
/// and in the engine's directory. The answer is the value of the row's
/// `Unit Source Fingerprint`.
///
/// Upstream resolves the record here with no piece of work named, whatever
/// record its caller acts on; the caller hands the selection that does.
///
/// # Errors
///
/// No piece of work is selected, or the stage's or the unit's name is not
/// one; the manifest's hash is not one; a copy's place is behind a link; a
/// different snapshot is already there; the process is an observer.
pub fn write_unit_snapshot(
    layout: &Layout,
    selection: &Selection,
    stage_slug: &str,
    unit_name: &str,
    listing: &Listing,
    model: &ClaimModel,
    manifest_sha256: &str,
) -> Result<String> {
    let record = selection.record_dir(layout).filter(|_| {
        re::test("^[a-z][a-z0-9-]*$", "", stage_slug) && validate_unit_name(unit_name).is_none()
    });
    let Some(record) = record else {
        bail!(
            "Cannot write unit source snapshot without a valid active record, stage slug, and unit"
        );
    };
    let serialized = unit::serialize(listing, model, manifest_sha256).map_err(EngineError::new)?;
    let hash = listing::sha256(&serialized);
    let evidence = reviewed_evidence_rel_path(unit_name, stage_slug, &hash[..12]);
    write_snapshot(&record, &record.join(evidence), &serialized)?;
    let path = selection
        .engine_dir(layout)
        .join(SNAPSHOT_DIR)
        .join(stage_slug)
        .join(format!("unit-{unit_name}-{}.tsv", &hash[..12]));
    write_snapshot(&record, &path, &serialized)
}

/// `UnitSourceSnapshot`: a unit's snapshot read back.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct UnitSnapshot {
    pub listing: Listing,
    pub manifest_sha256: String,
    /// The text read, line ends as a checkout with LF ones holds them.
    pub serialized: String,
}

/// `readUnitSourceSnapshot`: a unit's snapshot from the engine's directory
/// (or the earlier one), read only when its bytes are the ones the row's
/// fingerprint names, and only when every row of it is well formed.
///
/// # Errors
///
/// The verified bytes list a path no key can be made of, in upstream's
/// words (as [`listing::parse`]).
pub fn read_unit_snapshot(
    layout: &Layout,
    selection: &Selection,
    stage_slug: &str,
    unit_name: &str,
    fingerprint: &str,
) -> Result<Option<UnitSnapshot>> {
    let Some(hash) = fingerprint_hash(fingerprint) else {
        return Ok(None);
    };
    if validate_unit_name(unit_name).is_some() {
        return Ok(None);
    }
    let name = format!("unit-{unit_name}-{}.tsv", &hash[..12]);
    let Some(path) = read_path(layout, selection, stage_slug, &name) else {
        return Ok(None);
    };
    let Some(serialized) = read_verified(&path, hash) else {
        return Ok(None);
    };
    Ok(unit::parse(&serialized)
        .map_err(EngineError::new)?
        .map(|parsed| UnitSnapshot {
            listing: parsed.listing,
            manifest_sha256: parsed.manifest_sha256,
            serialized,
        }))
}

/// The name of the snapshot kept for a workspace fingerprint
/// (`workspaceSourceSnapshotName`).
fn workspace_snapshot_name(fingerprint: &str) -> Option<String> {
    re::test("^[0-9a-f]{64}$", "", fingerprint)
        .then(|| format!("{WORKSPACE_HEADER}-{}.tsv", &fingerprint[..12]))
}

/// `writeWorkspaceSourceSnapshot`: the listing behind a workspace
/// fingerprint, kept so that a later change can be told as paths. Nothing
/// when it is already there. `false` when it could not be kept: the
/// listing is for what a person is told, and no decision reads it.
///
/// Upstream resolves the record here with no piece of work named, whatever
/// record its caller acts on; the caller hands the selection that does.
///
/// # Errors
///
/// The listing holds a key or an entry that cannot be written, in
/// upstream's words (as [`listing::serialize`]): no walk gives one.
pub fn write_workspace_snapshot(
    layout: &Layout,
    selection: &Selection,
    stage_slug: &str,
    state: &WorkspaceSource,
) -> Result<bool> {
    let (Some(record), Some(name)) = (
        selection
            .record_dir(layout)
            .filter(|_| re::test("^[a-z][a-z0-9-]*$", "", stage_slug)),
        workspace_snapshot_name(&state.fingerprint),
    ) else {
        return Ok(false);
    };
    let listed = listing::serialize(&state.listing).map_err(EngineError::new)?;
    let serialized = format!("{WORKSPACE_HEADER}\t{}\t-\n{listed}", state.fingerprint);
    let path = selection
        .engine_dir(layout)
        .join(SNAPSHOT_DIR)
        .join(stage_slug)
        .join(name);
    Ok(write_snapshot(&record, &path, &serialized).is_ok())
}

/// `readWorkspaceSourceSnapshot`: the listing kept for a workspace
/// fingerprint; `None` when none was, or the file is not that snapshot.
///
/// # Errors
///
/// The file lists a path no key can be made of, in upstream's words (as
/// [`listing::parse`]).
pub fn read_workspace_snapshot(
    layout: &Layout,
    selection: &Selection,
    stage_slug: &str,
    fingerprint: &str,
) -> Result<Option<Listing>> {
    let path = workspace_snapshot_name(fingerprint)
        .and_then(|name| read_path(layout, selection, stage_slug, &name));
    let Some(bytes) = path.and_then(|path| std::fs::read(path).ok()) else {
        return Ok(None);
    };
    let serialized = String::from_utf8_lossy(&bytes);
    let Some((header, listed)) = serialized.split_once('\n') else {
        return Ok(None);
    };
    if header != format!("{WORKSPACE_HEADER}\t{fingerprint}\t-") {
        return Ok(None);
    }
    listing::parse(listed).map_err(EngineError::new)
}

/// `workspaceSourceChangedPaths`: the paths that changed between a
/// recorded workspace fingerprint and the source as it is, when the
/// recorded listing was kept; `None` when only the two fingerprints can be
/// compared.
///
/// # Errors
///
/// As [`read_workspace_snapshot`].
pub fn workspace_changed_paths(
    layout: &Layout,
    selection: &Selection,
    stage_slug: &str,
    recorded_fingerprint: &str,
    current: Option<&WorkspaceSource>,
) -> Result<Option<Vec<String>>> {
    let Some(current) = current else {
        return Ok(None);
    };
    let Some(recorded) =
        read_workspace_snapshot(layout, selection, stage_slug, recorded_fingerprint)?
    else {
        return Ok(None);
    };
    Ok(Some(listing::changed_paths(
        &listing::recorded_under_current_boundary(&recorded, &current.listing),
        &current.listing,
    )))
}

/// `sourceBaselineAuditFields`: the value of `Source Baseline` for a row
/// that opens work on the source, with the listing kept beside the record.
///
/// A project whose source cannot be read into a listing is `unbindable`
/// when it is a git checkout, and starts from an empty listing when it is
/// not. `repos` are the member repositories of the piece of work, as its
/// row of the registry lists them (a creation gives its own, since its row
/// is listed last).
///
/// # Errors
///
/// As [`write_baseline`]; and the tree holds something this port does not
/// read, which is refused by name instead of being answered for.
pub fn baseline_field(
    layout: &Layout,
    selection: &Selection,
    stage_slug: &str,
    repos: &[String],
    options: &Options,
) -> Result<String> {
    let is_git = |dir: &Path| dir.join(".git").exists();
    let has_git_checkout = if repos.is_empty() {
        is_git(&layout.project)
    } else {
        repos.iter().any(|name| is_git(&layout.project.join(name)))
    };
    match super::state::workspace_source_state(&layout.project, repos, options) {
        Ok(source) => write_baseline(layout, selection, stage_slug, &source.listing),
        Err(Stop::Failed(_)) if has_git_checkout => Ok(UNBINDABLE.to_owned()),
        Err(Stop::Failed(_)) => write_baseline(layout, selection, stage_slug, &Listing::new()),
        Err(Stop::NotPorted(what)) => bail!(
            "The source of this piece of work is behind {what}, and Focus does not read that yet: the {BASELINE_FIELD} of this row cannot be taken."
        ),
    }
}

#[cfg(test)]
mod tests {
    use std::fs;

    use focus_harness::Harness;

    use super::*;
    use crate::source::walk::{Budgets, Names};

    fn layout(name: &str) -> Layout {
        let dir =
            std::env::temp_dir().join(format!("source-snapshot-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        Layout::new(fs::canonicalize(&dir).unwrap(), Harness::Claude)
    }

    fn selection(intent: Option<&str>) -> Selection {
        Selection {
            space: "default".to_owned(),
            intent: intent.map(str::to_owned),
            session_id: None,
            binding: None,
        }
    }

    fn options() -> Options {
        Options {
            budgets: Budgets::from(|_| None),
            raw_line_endings: false,
            names: Names::default(),
        }
    }

    /// No command reaches these: a row that carries a baseline belongs to a
    /// piece of work, and its stage is one of the graph's.
    #[test]
    fn a_baseline_needs_a_record_and_a_stage_name() {
        let layout = layout("needs");
        let refusal = "Cannot write source baseline without a valid active record and stage slug";
        for (intent, stage) in [
            (None, "code-generation"),
            (Some("260105-add-login"), "Code"),
            (Some("260105-add-login"), ""),
            (Some("260105-add-login"), "code/generation"),
            (Some("260105-add-login"), "1-code"),
        ] {
            let answer = write_baseline(&layout, &selection(intent), stage, &Listing::new());
            assert_eq!(
                answer.unwrap_err().to_string(),
                refusal,
                "{intent:?} {stage}"
            );
        }
        assert!(!layout.project.join("focus").exists());
        let _ = fs::remove_dir_all(&layout.project);
    }

    /// A unit's snapshot lands in the record beside the manifest and in
    /// the engine's directory, with the same bytes, and reads back from
    /// the engine's copy.
    #[test]
    fn a_unit_snapshot_is_written_twice_and_read_back() {
        let layout = layout("unit");
        let selection = selection(Some("rec-1a2b3c4d"));
        let mut listing = Listing::new();
        listing.set("\0src/a.ts", format!("100644 {}", "a".repeat(40)));
        listing.set("\0docs/b.md", format!("100644 {}", "b".repeat(40)));
        let model = ClaimModel {
            claims: ["\0src/a.ts".to_owned()].into_iter().collect(),
            prefixes: Vec::new(),
        };
        let manifest = "1".repeat(64);
        let refused = write_unit_snapshot(
            &layout,
            &selection,
            "code-generation",
            "a/b",
            &listing,
            &model,
            &manifest,
        );
        assert_eq!(
            refused.unwrap_err().to_string(),
            "Cannot write unit source snapshot without a valid active record, stage slug, and unit"
        );
        let fingerprint = write_unit_snapshot(
            &layout,
            &selection,
            "code-generation",
            "unit-a",
            &listing,
            &model,
            &manifest,
        )
        .unwrap();
        let hash = &fingerprint["sha256:".len()..];
        let record = selection.record_dir(&layout).unwrap();
        let evidence = record.join(reviewed_evidence_rel_path(
            "unit-a",
            "code-generation",
            &hash[..12],
        ));
        let engine = selection
            .engine_dir(&layout)
            .join(SNAPSHOT_DIR)
            .join("code-generation")
            .join(format!("unit-unit-a-{}.tsv", &hash[..12]));
        let text = format!(
            "manifest\t{manifest}\t-\n\tsrc/a.ts\t100644\t{}\n",
            "a".repeat(40)
        );
        assert_eq!(fs::read_to_string(&evidence).unwrap(), text);
        assert_eq!(fs::read_to_string(&engine).unwrap(), text);
        let read = read_unit_snapshot(
            &layout,
            &selection,
            "code-generation",
            "unit-a",
            &fingerprint,
        )
        .unwrap()
        .unwrap();
        assert_eq!(read.manifest_sha256, manifest);
        assert_eq!(read.serialized, text);
        assert_eq!(read.listing.len(), 1);
        let _ = fs::remove_dir_all(&layout.project);
    }

    /// Deliberate deviation: a member repository that is a delegated
    /// worktree is read by upstream through the worktree's own boundary.
    /// Focus does not read that boundary yet, and refuses the row whose
    /// baseline it would be instead of answering with another listing.
    #[test]
    fn a_delegated_worktree_among_the_repositories_is_refused_by_name() {
        let layout = layout("worktree");
        fs::create_dir_all(layout.project.join("app/.focus")).unwrap();
        fs::write(layout.project.join("app/a.ts"), "a\n").unwrap();
        fs::write(layout.project.join("app/.focus/worktree-meta.json"), "{}\n").unwrap();
        let answer = baseline_field(
            &layout,
            &selection(Some("260105-add-login")),
            "code-generation",
            &["app".to_owned()],
            &options(),
        );
        assert_eq!(
            answer.unwrap_err().to_string(),
            "The source of this piece of work is behind a delegated worktree's source boundary, and Focus does not read that yet: the Source Baseline of this row cannot be taken."
        );
        assert!(!layout.project.join("focus").exists());
        let _ = fs::remove_dir_all(&layout.project);
    }
}
