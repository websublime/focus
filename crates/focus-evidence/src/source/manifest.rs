//! The reader of a unit's source manifest.
//!
//! A unit of work says what it writes in
//! `construction/<unit>/<stage>/source-manifest.json`, under the record of
//! the piece of work: one claim per write, a file by its path or a folder by
//! a path that ends in `/`, and in a project of several repositories the
//! repository each one is in. [`read`] reads that file strictly and says
//! what it claims, or why it cannot be read as a claim at all
//! (`readUnitSourceManifest`, `aidlc-lib.ts` L25 169).
//!
//! A claim is weighed against the repository it is in, as git sees it now:
//!
//! - what git ignores cannot be a unit's source, unless the project's
//!   registry says it is source or `HEAD` already tracks the file;
//! - a folder must be claimed as a folder (with its `/`), and a claimed
//!   folder may not hold ignored source;
//! - a claim may not pass through a linked folder, and a link it holds must
//!   lead, inside the repository, to something the claim could have named;
//! - nothing of the engine's own (its workspace, the harness, its settings
//!   files) is anyone's source.
//!
//! Git is asked by running it, as upstream does: `rev-parse` and `ls-tree`
//! for what `HEAD` tracks, `check-ignore` for the rules, and, in an index
//! of this read's own (never the repository's), `add` and `ls-files` for
//! what a path is now and which ignored files a folder holds. What git
//! answers is cached for this read only: a later read sees `HEAD` and the
//! rules as they are then.
//!
//! # What this port does otherwise
//!
//! - The manifest is read as a file whose path comes from the workspace
//!   ([`focus_workspace::files::read_regular`]), with no link on the way to
//!   it: upstream follows a link to it, and reads one with a second name.
//!   Focus says it cannot read it, with why.
//! - A delegated worktree (`.focus/worktree-meta.json`, in the project or in
//!   a member repository a link leads into) is refused by name, as the walk
//!   refuses it.
//! - Three texts `JSON.parse` reads are not JSON here (a number no double
//!   holds, an escaped half of a surrogate pair, nesting past 127 levels;
//!   see [`focus_js::json::parse`]).
//!
//! # What changes no answer
//!
//! The port keeps each of these where upstream has it; taking one out
//! changes nothing a reader sees, because something else answers for it:
//!
//! - The first pass over the writes, and asking git about a repository's
//!   paths together, only change how many times git runs: a path the batch
//!   did not answer is asked about alone, under the same rules.
//! - The engine's directory of a record is looked for after `intents`, and
//!   the part at `intents` is never that directory; a claim's path has no
//!   empty part, so the space's name is never empty.
//! - A path that goes through a file stops at the next part, which cannot
//!   be read.
//! - A claim of a file that is not ignored holds no ignored file; `ls-files
//!   -z` names no empty path first; `HEAD` names a commit whenever it names
//!   anything; every mode git prints is six digits; and git matches a
//!   pathspec to the path it spells before reading it as a pattern, so the
//!   literal pathspecs only say what git would do anyway.
//! - A registered path that leaves the repository is relative with `..`,
//!   and no claim is.
//! - A link that leads to the repository's root leads to something that
//!   exists, so its target is never shown as `.`.
//! - A claim of a file has one link at most, the claim itself; a link to a
//!   folder claimed as a file is admitted before its target is weighed.
//! - `relative` gives an absolute path only between two drives of Windows,
//!   and a link's absolute target resolves to itself from any folder.

use std::collections::{HashMap, HashSet};
use std::fs;
use std::io::Write as _;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

use focus_js::EngineError;
use focus_js::order::cmp_utf16;
use focus_js::path::{self as jspath, Flavour};
use focus_js::text::trim;
use focus_js::{json, re};
use focus_workspace::names::{ENGINE_DIR, LOCAL_SETTINGS_FILE, SETTINGS_FILE, WORKSPACE_DIR};
use serde_json::Value;
use sha2::{Digest, Sha256};

use super::listing;
use super::raw;
use super::unit::{self, ClaimModel};
use super::walk::{self, Budgets, HIDDEN_WORKSPACE_DIR, SENSORS_DIR};

/// The worktree's own metadata, relative to a checkout.
const WORKTREE_META: &str = ".focus/worktree-meta.json";

/// One write of a manifest, as the manifest names it: the repository only
/// when the write names one.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Write {
    pub repo: Option<String>,
    pub path: String,
}

/// A manifest read and weighed (`ReadUnitSourceManifestResult`, `ok`).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Manifest {
    pub stage: String,
    pub unit: String,
    pub writes: Vec<Write>,
    /// The keys claimed, exactly and as folders (sorted).
    pub model: ClaimModel,
    /// The hash of the manifest's bytes, CRLFs read as LF.
    pub raw_bytes_sha256: String,
}

/// Why a manifest is not one (`ok: false`).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Refusal {
    pub reason: String,
    /// The one repository a write claimed that the piece of work does not
    /// record: the way on is to record it.
    pub unrecorded_repo: Option<String>,
}

/// Why [`read`] gives no answer of its own.
#[derive(Debug)]
pub enum Unread {
    /// What upstream would answer: the manifest is not one.
    Refused(Refusal),
    /// The project holds something this port does not read yet.
    NotPorted(&'static str),
    /// The repositories of the piece of work could not be read.
    Failed(EngineError),
}

fn refused(reason: impl Into<String>) -> Unread {
    Unread::Refused(Refusal {
        reason: reason.into(),
        unrecorded_repo: None,
    })
}

fn quoted(text: &str) -> String {
    json::stringify(&Value::String(text.to_owned()))
}

fn said(path: &Path) -> String {
    path.to_string_lossy().into_owned()
}

/// `realpathSync`, or the path resolved when it has none.
fn repo_key(dir: &str) -> String {
    walk::real_path(Path::new(dir))
        .unwrap_or_else(|_| jspath::resolve(Flavour::host(), dir, &[dir]))
}

/// What git said of one repository, for this read only
/// (`GitSourceClaimValidationRepoCache`).
#[derive(Default)]
struct RepoCache {
    head: Option<String>,
    head_and_tree_loaded: bool,
    ignored: HashMap<String, bool>,
    ignored_batch_attempted: bool,
    ignored_pathspecs: Vec<String>,
    tree_modes: Option<HashMap<String, String>>,
}

/// A private index of one repository, where a path can be staged without
/// touching the repository's own (`GitPathModeIndex`).
struct Index {
    file: PathBuf,
}

/// What a read keeps between claims: git's answers, and the private
/// indexes it made (removed when the read ends).
#[derive(Default)]
struct Git {
    repos: HashMap<String, RepoCache>,
    indexes: HashMap<String, Option<Index>>,
}

impl Drop for Git {
    fn drop(&mut self) {
        for index in self.indexes.values().flatten() {
            let _ = fs::remove_file(&index.file);
        }
    }
}

/// A file name under the system's scratch folder no other read takes.
fn scratch_file(stem: &str) -> PathBuf {
    use std::sync::atomic::{AtomicU64, Ordering};
    static NEXT: AtomicU64 = AtomicU64::new(0);
    let nanos = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0, |since| since.subsec_nanos());
    std::env::temp_dir().join(format!(
        "focus-{stem}-{}-{:08x}",
        std::process::id(),
        u64::from(nanos) ^ (NEXT.fetch_add(1, Ordering::Relaxed) << 32)
    ))
}

/// What `git` answered: its exit status (none when it could not be run or
/// was ended by a signal) and its output as text.
struct Ran {
    status: Option<i32>,
    stdout: String,
}

fn git(dir: &str, args: &[&str], index: Option<&Path>, input: Option<&str>) -> Ran {
    let mut command = Command::new("git");
    command
        .arg("-C")
        .arg(dir)
        .args(args)
        .stdin(if input.is_some() {
            Stdio::piped()
        } else {
            Stdio::null()
        })
        .stdout(Stdio::piped())
        .stderr(Stdio::null());
    if let Some(index) = index {
        command.env("GIT_INDEX_FILE", index);
    }
    let Ok(mut child) = command.spawn() else {
        return Ran {
            status: None,
            stdout: String::new(),
        };
    };
    if let (Some(input), Some(mut stdin)) = (input, child.stdin.take()) {
        let _ = stdin.write_all(input.as_bytes());
    }
    match child.wait_with_output() {
        Ok(output) => Ran {
            status: output.status.code(),
            stdout: String::from_utf8_lossy(&output.stdout).into_owned(),
        },
        Err(_) => Ran {
            status: None,
            stdout: String::new(),
        },
    }
}

/// The six digits a record of `ls-tree` or `ls-files -s` starts with.
fn record_mode(head: &str) -> Option<String> {
    let found = re::find(r"^(\d{6}) ", "", head)?;
    re::group(head, &found, 1).map(str::to_owned)
}

impl Git {
    fn repo(&mut self, dir: &str) -> &mut RepoCache {
        self.repos.entry(repo_key(dir)).or_default()
    }

    /// `seedGitSourceClaimIgnorePath`: a path to ask about with the others.
    fn seed_ignore_path(&mut self, dir: &str, literal: &str) {
        let pathspec = format!("./{}", literal.trim_end_matches('/'));
        let repo = self.repo(dir);
        if !repo.ignored_pathspecs.contains(&pathspec) {
            repo.ignored_pathspecs.push(pathspec);
        }
    }

    /// `gitSourceClaimHeadAndTree`: the commit `HEAD` names, and the mode
    /// of every path its tree holds (`None` when git could not list it).
    fn head_and_tree(&mut self, dir: &str) -> (Option<String>, Option<HashMap<String, String>>) {
        let repo = self.repo(dir);
        if !repo.head_and_tree_loaded {
            let head = git(dir, &["rev-parse", "--verify", "HEAD^{commit}"], None, None);
            let oid = trim(&head.stdout);
            repo.head = (head.status == Some(0) && !oid.is_empty()).then(|| oid.to_owned());
            repo.tree_modes = match &repo.head {
                None => Some(HashMap::new()),
                Some(head) => {
                    let listed = git(
                        dir,
                        &["ls-tree", "-r", "-t", "-z", "--full-tree", head],
                        None,
                        None,
                    );
                    (listed.status == Some(0)).then(|| {
                        let mut modes = HashMap::new();
                        for record in listed.stdout.split('\0') {
                            let Some(tab) = record.find('\t') else {
                                continue;
                            };
                            if let Some(mode) = record_mode(&record[..tab]) {
                                modes.insert(record[tab + 1..].to_owned(), mode);
                            }
                        }
                        modes
                    })
                }
            };
            repo.head_and_tree_loaded = true;
        }
        (repo.head.clone(), repo.tree_modes.clone())
    }

    /// `seedGitSourceClaimIgnoredPaths`: every path gathered for the
    /// repository asked about at once, the first time one is.
    fn seed_ignored(&mut self, dir: &str) {
        let repo = self.repo(dir);
        if repo.ignored_batch_attempted {
            return;
        }
        repo.ignored_batch_attempted = true;
        if repo.ignored_pathspecs.is_empty() {
            return;
        }
        let input = format!("{}\0", repo.ignored_pathspecs.join("\0"));
        let checked = git(
            dir,
            &[
                "check-ignore",
                "-z",
                "--stdin",
                "-n",
                "-v",
                "--no-index",
                "--",
            ],
            None,
            Some(&input),
        );
        if !matches!(checked.status, Some(0 | 1)) {
            return;
        }
        let mut fields: Vec<&str> = checked.stdout.split('\0').collect();
        if fields.last() == Some(&"") {
            fields.pop();
        }
        if !fields.len().is_multiple_of(4) {
            return;
        }
        for record in fields.chunks(4) {
            let (pattern, pathname) = (record[2], record[3]);
            let value = !pattern.is_empty() && !pattern.starts_with('!');
            repo.ignored.insert(pathname.to_owned(), value);
            if !pathname.starts_with("./") {
                repo.ignored.insert(format!("./{pathname}"), value);
            }
        }
    }

    /// `gitSourceClaimIgnored`: whether git ignores the path; `None` when
    /// git could not say.
    fn ignored(&mut self, dir: &str, pathspec: &str) -> Option<bool> {
        self.seed_ignored(dir);
        if let Some(cached) = self.repo(dir).ignored.get(pathspec) {
            return Some(*cached);
        }
        let checked = git(
            dir,
            &["check-ignore", "-q", "--no-index", "--", pathspec],
            None,
            None,
        );
        let ignored = match checked.status {
            Some(0) => true,
            Some(1) => false,
            _ => return None,
        };
        self.repo(dir).ignored.insert(pathspec.to_owned(), ignored);
        Some(ignored)
    }

    /// `currentGitPathMode`: the mode git would give the path now, staged
    /// in a private index; `Err` when git could not say, `None` for no
    /// entry of its own (a folder).
    fn current_mode(&mut self, dir: &str, literal: &str) -> Result<Option<String>, ()> {
        let key = repo_key(dir);
        if !self.indexes.contains_key(&key) {
            let file = scratch_file("claim-mode");
            let index = if git(dir, &["read-tree", "HEAD"], Some(&file), None).status == Some(0)
                || git(dir, &["read-tree", "--empty"], Some(&file), None).status == Some(0)
            {
                Some(Index { file })
            } else {
                let _ = fs::remove_file(&file);
                None
            };
            self.indexes.insert(key.clone(), index);
        }
        let Some(Some(index)) = self.indexes.get(&key) else {
            return Err(());
        };
        let pathspec = format!("./{literal}");
        let staged = |args: &[&str]| git(dir, args, Some(&index.file), None);
        if staged(&["--literal-pathspecs", "add", "--", &pathspec]).status != Some(0) {
            return Err(());
        }
        let listed = staged(&[
            "--literal-pathspecs",
            "ls-files",
            "-s",
            "-z",
            "--",
            &pathspec,
        ]);
        if listed.status != Some(0) {
            return Err(());
        }
        for record in listed.stdout.split('\0') {
            let Some(tab) = record.find('\t') else {
                continue;
            };
            if &record[tab + 1..] != literal {
                continue;
            }
            return record_mode(&record[..tab]).map(Some).ok_or(());
        }
        Ok(None)
    }
}

/// `worktreeSourceExclusionContext` where it can only find one thing: no
/// worktree. A checkout with the metadata is refused by name.
fn not_a_worktree(dir: &str) -> Result<(), Unread> {
    if Path::new(dir).join(WORKTREE_META).exists() {
        return Err(Unread::NotPorted("a delegated worktree's source boundary"));
    }
    Ok(())
}

/// `sourcePathIsExcluded`: a path the engine keeps for itself, never
/// anyone's source. With `repo_dir`, the harness trees at its root are
/// the engine's too.
fn source_path_is_excluded(
    path: &str,
    carries_shell: bool,
    repo_dir: Option<&str>,
) -> Result<bool, Unread> {
    let without_slash = path.trim_end_matches('/');
    let segments: Vec<&str> = without_slash.split('/').collect();
    let workspace = format!("{WORKSPACE_DIR}/");
    let hidden = format!("{HIDDEN_WORKSPACE_DIR}/");
    if carries_shell
        && (path.starts_with(&workspace)
            || path.starts_with(&hidden)
            || repo_dir.is_some_and(|dir| walk::is_harness_shell_dir(dir, segments[0]))
            || without_slash == SETTINGS_FILE
            || without_slash == LOCAL_SETTINGS_FILE)
    {
        return Ok(true);
    }
    if !carries_shell && let Some(dir) = repo_dir {
        not_a_worktree(dir)?;
    }
    for i in 0..segments.len() {
        if i + 4 >= segments.len() {
            break;
        }
        if segments[i] != WORKSPACE_DIR
            || segments[i + 1] != "spaces"
            || segments[i + 3] != "intents"
        {
            continue;
        }
        if segments[i + 4..]
            .iter()
            .any(|part| *part == ENGINE_DIR || *part == SENSORS_DIR)
        {
            return Ok(true);
        }
    }
    Ok(false)
}

/// `symlinkedParentComponent`: the first folder on the way to the path
/// that is a link.
fn symlinked_parent(dir: &str, literal: &str) -> Option<String> {
    let segments: Vec<&str> = literal.split('/').collect();
    let mut current = dir.to_owned();
    for index in 0..segments.len().saturating_sub(1) {
        current = jspath::join(Flavour::host(), &[&current, segments[index]]);
        let stat = fs::symlink_metadata(&current).ok()?;
        if stat.file_type().is_symlink() {
            return Some(segments[..=index].join("/"));
        }
        if !stat.is_dir() {
            return None;
        }
    }
    None
}

/// `sourcePathIsRegistered`: the project's registry names the path, or a
/// folder above it, as source (as it is written, or where a link on it
/// physically leads).
fn source_path_is_registered(dir: &str, carries_shell: bool, path: &str) -> bool {
    let shell_dirs = if carries_shell {
        match walk::harness_shell_dirs(dir, &Budgets::from_env()) {
            Ok(dirs) => dirs,
            Err(_) => return false,
        }
    } else {
        HashSet::new()
    };
    let Ok(registry) = walk::read_registry(dir, walk::REGISTRY, carries_shell, &shell_dirs) else {
        return false;
    };
    let mut effective: HashSet<String> = registry.paths.iter().cloned().collect();
    let Ok(root_real) = walk::real_path(Path::new(dir)) else {
        return false;
    };
    for logical in &registry.paths {
        let Some((external_hop, Some(physical))) =
            walk::registered_physical_path(&root_real, logical)
        else {
            return false;
        };
        let inside = walk::within_root(&root_real, &physical);
        if external_hop && inside {
            return false;
        }
        if !inside {
            continue;
        }
        let rel = jspath::relative(Flavour::host(), &root_real, &root_real, &physical)
            .split(Flavour::host().separator())
            .collect::<Vec<_>>()
            .join("/");
        if !rel.is_empty() && !walk::physically_excluded(&rel, carries_shell, &shell_dirs) {
            effective.insert(rel);
        }
    }
    let normalized = path.trim_end_matches('/');
    if effective.contains(normalized) {
        return true;
    }
    let mut slash = normalized.rfind('/');
    while let Some(at) = slash {
        if effective.contains(&normalized[..at]) {
            return true;
        }
        slash = normalized[..at].rfind('/');
    }
    false
}

/// `ignoredSourceClaimReason`: why git's view of the repository keeps the
/// path from being claimed; `None` when it does not.
fn ignored_claim_reason(
    git_cache: &mut Git,
    dir: &str,
    path: &str,
    prefix: bool,
    carries_shell: bool,
) -> Option<String> {
    if !Path::new(dir).join(".git").exists() {
        return None;
    }
    let literal = path.trim_end_matches('/');
    let pathspec = format!("./{literal}");
    if let Some(parent) = symlinked_parent(dir, literal) {
        return Some(format!(
            "{} traverses symlinked directory {}. Source claims bind link text, not target bytes; claim the real target path instead, or restructure the link.",
            quoted(path),
            quoted(&parent)
        ));
    }
    let (current_exists, current_is_dir) =
        match fs::symlink_metadata(jspath::join(Flavour::host(), &[dir, literal])) {
            Ok(stat) => (true, stat.is_dir()),
            // An absent path is valid and becomes stale if it appears.
            Err(_) => (false, false),
        };
    let mut head_tracked = false;
    let (head, tree_modes) = git_cache.head_and_tree(dir);
    if head.is_some() {
        let Some(modes) = tree_modes else {
            return Some(format!(
                "Git could not verify HEAD membership for {}",
                quoted(path)
            ));
        };
        if let Some(mode) = modes.get(literal) {
            let head_is_dir = mode == "040000";
            if !prefix && !current_exists && head_is_dir {
                return Some(format!(
                    "{} is a directory; directory claims must end with \"/\"",
                    quoted(path)
                ));
            }
            head_tracked = !head_is_dir;
        }
    }
    let Some(ignored) = git_cache.ignored(dir, &pathspec) else {
        return Some(format!(
            "Git could not verify ignore rules for {}",
            quoted(path)
        ));
    };
    if ignored {
        if source_path_is_registered(dir, carries_shell, literal) {
            return None;
        }
        if !prefix && head_tracked && !current_is_dir {
            return None;
        }
        return Some(format!(
            "{} is ignored by Git and cannot be source-review evidence",
            quoted(path)
        ));
    }
    if !prefix && current_is_dir {
        let Ok(mode) = git_cache.current_mode(dir, literal) else {
            return Some(format!(
                "Git could not verify the current path type for {}",
                quoted(path)
            ));
        };
        if mode.as_deref() != Some("160000") {
            return Some(format!(
                "{} is a directory; directory claims must end with \"/\"",
                quoted(path)
            ));
        }
    }
    if !prefix {
        return None;
    }
    let index = scratch_file("ignored-claims");
    let answer = (|| {
        let seeded = match &head {
            Some(head) => git(dir, &["read-tree", head], Some(&index), None),
            None => git(dir, &["read-tree", "--empty"], Some(&index), None),
        };
        if seeded.status != Some(0) {
            return Some(format!(
                "Git could not seed ignore verification for {}",
                quoted(path)
            ));
        }
        let descendants = git(
            dir,
            &[
                "ls-files",
                "-z",
                "--others",
                "--ignored",
                "--exclude-standard",
                "--",
                &pathspec,
            ],
            Some(&index),
            None,
        );
        if descendants.status != Some(0) {
            return Some(format!(
                "Git could not enumerate ignored source below {}",
                quoted(path)
            ));
        }
        descendants
            .stdout
            .split('\0')
            .find(|name| !name.is_empty())
            .map(|first| {
                format!(
                    "{} contains ignored application source {}",
                    quoted(path),
                    quoted(first)
                )
            })
    })();
    let _ = fs::remove_file(&index);
    answer
}

/// `manifestClaimSymlinkPaths`: the links a claim is or holds, relative
/// to the repository and sorted; `None` when a folder could not be read.
fn claim_symlink_paths(dir: &str, literal: &str, prefix: bool) -> Option<Vec<String>> {
    let host = Flavour::host();
    let root = jspath::join(host, &[dir, literal]);
    match fs::symlink_metadata(&root) {
        Ok(stat) if stat.file_type().is_symlink() => return Some(vec![literal.to_owned()]),
        Ok(stat) if prefix && stat.is_dir() => {}
        _ => return Some(Vec::new()),
    }
    fn walk_dir(base: &str, at: &str, links: &mut Vec<String>) -> bool {
        let host = Flavour::host();
        let Ok(entries) = fs::read_dir(at) else {
            return false;
        };
        for entry in entries {
            let Ok(entry) = entry else {
                return false;
            };
            let path = jspath::join(host, &[at, &said(Path::new(&entry.file_name()))]);
            let Ok(stat) = fs::symlink_metadata(&path) else {
                return false;
            };
            if stat.file_type().is_symlink() {
                links.push(jspath::relative(host, base, base, &path).replace('\\', "/"));
            } else if stat.is_dir() && !walk_dir(base, &path, links) {
                return false;
            }
        }
        true
    }
    let mut links = Vec::new();
    if !walk_dir(dir, &root, &mut links) {
        return None;
    }
    links.sort_by(|a, b| cmp_utf16(a, b));
    Some(links)
}

/// Whether `relative` (from `relative()`) leaves the root it was taken
/// from.
fn leaves(relative: &str) -> bool {
    let host = Flavour::host();
    relative == ".."
        || relative.starts_with(&format!("..{}", host.separator()))
        || jspath::is_absolute(host, relative)
}

/// `symlinkClaimTargetReason`: why a link the claim is or holds cannot be
/// bound; `None` when each leads, inside the repository, to what the claim
/// could have named.
fn symlink_claim_target_reason(
    git_cache: &mut Git,
    dir: &str,
    claim_path: &str,
    prefix: bool,
    carries_shell: bool,
) -> Result<Option<String>, Unread> {
    let host = Flavour::host();
    let claim_literal = claim_path.trim_end_matches('/');
    let Some(links) = claim_symlink_paths(dir, claim_literal, prefix) else {
        return Ok(Some(format!(
            "could not enumerate symlinks below {}",
            quoted(claim_path)
        )));
    };
    let repo_root = match walk::real_path(Path::new(dir)) {
        Ok(root) => root,
        Err(error) => return Ok(Some(format!("cannot resolve repository root ({error})"))),
    };
    let remedy = "Source claims bind link text, not target bytes; claim the target path instead, or restructure the link.";
    let claim = quoted(claim_path);
    for link in &links {
        let named = format!("{claim} contains symlink {}", quoted(link));
        let mut current = jspath::join(host, &[dir, link]);
        let mut visited: HashSet<String> = HashSet::new();
        let mut target_display = String::new();
        for _ in 0..40 {
            let key = jspath::resolve(host, &current, &[&current]);
            if !visited.insert(key) {
                return Ok(Some(format!(
                    "{named} whose target contains a cycle. {remedy}"
                )));
            }
            let target = match fs::read_link(&current) {
                Ok(target) => said(&target),
                Err(error) => {
                    return Ok(Some(format!(
                        "{named} whose target cannot be read ({error}). {remedy}"
                    )));
                }
            };
            let current_dir = match walk::real_path(Path::new(&jspath::dirname(host, &current))) {
                Ok(real) => real,
                Err(error) => {
                    return Ok(Some(format!(
                        "{named} whose containing directory cannot be resolved ({error}). {remedy}"
                    )));
                }
            };
            if leaves(&jspath::relative(
                host,
                &repo_root,
                &repo_root,
                &current_dir,
            )) {
                let hop = jspath::join(host, &[&current_dir, &jspath::basename(host, &current)]);
                return Ok(Some(format!(
                    "{named} whose fully resolved hop {} is outside the repository. {remedy}",
                    quoted(&hop)
                )));
            }
            let next = if jspath::is_absolute(host, &target) {
                jspath::resolve(host, &current_dir, &[&target])
            } else {
                jspath::resolve(host, &current_dir, &[&current_dir, &target])
            };
            let hop_relative = jspath::relative(host, &repo_root, &repo_root, &next);
            target_display = hop_relative.replace('\\', "/");
            if target_display.is_empty() {
                ".".clone_into(&mut target_display);
            }
            if leaves(&hop_relative) {
                return Ok(Some(format!(
                    "{named} whose fully resolved target {} is outside the repository. {remedy}",
                    quoted(&next)
                )));
            }
            let missing = format!(
                "{named} whose fully resolved target {} does not exist. {remedy}",
                quoted(&target_display)
            );
            let Ok(stat) = fs::symlink_metadata(&next) else {
                return Ok(Some(missing));
            };
            if stat.file_type().is_symlink() {
                current = next;
                continue;
            }
            let Ok(resolved) = walk::real_path(Path::new(&next)) else {
                return Ok(Some(missing));
            };
            let resolved_relative = jspath::relative(host, &repo_root, &repo_root, &resolved);
            if leaves(&resolved_relative) {
                return Ok(Some(format!(
                    "{named} whose fully resolved target {} is outside the repository. {remedy}",
                    quoted(&resolved)
                )));
            }
            let repo_relative = resolved_relative.replace('\\', "/");
            if !prefix && link == claim_literal && stat.is_dir() {
                target_display.clear();
                break;
            }
            if source_path_is_excluded(&repo_relative, carries_shell, Some(dir))? {
                return Ok(Some(format!(
                    "{named} whose fully resolved target {} is excluded from source evidence. {remedy}",
                    quoted(&repo_relative)
                )));
            }
            if let Some(ignored) =
                ignored_claim_reason(git_cache, dir, &repo_relative, false, carries_shell)
            {
                let reason = if prefix && stat.is_dir() {
                    format!(
                        "{} is a directory and cannot be bound through a symlinked directory claim",
                        quoted(&repo_relative)
                    )
                } else {
                    ignored
                };
                return Ok(Some(format!(
                    "{named} whose fully resolved target is not bindable: {reason}. {remedy}"
                )));
            }
            target_display.clear();
            break;
        }
        if !target_display.is_empty() {
            return Ok(Some(format!(
                "{named} whose target exceeds 40 symlink hops. {remedy}"
            )));
        }
    }
    Ok(None)
}

/// The text of the manifest's path below the record.
fn manifest_path(record: &Path, stage: &str, unit: &str) -> PathBuf {
    record
        .join("construction")
        .join(unit)
        .join(stage)
        .join("source-manifest.json")
}

/// `readUnitSourceManifest`: the manifest of `unit` at `stage`, read from
/// `record` and weighed against the repositories of `project` the piece
/// of work records (`repos`, asked only when the manifest gets that far).
///
/// # Errors
///
/// The manifest is not one ([`Unread::Refused`], upstream's answer), the
/// project is something this port does not read yet, or the repositories
/// could not be read.
pub fn read(
    project: &Path,
    record: Option<&Path>,
    repos: impl FnOnce() -> Result<Vec<String>, EngineError>,
    stage: &str,
    unit: &str,
) -> Result<Manifest, Unread> {
    if !re::test("^[a-z][a-z0-9-]*$", "", stage) {
        return Err(refused(format!("invalid stage slug {}", quoted(stage))));
    }
    if let Some(error) = focus_audit::units::validate_unit_name(unit) {
        return Err(refused(error));
    }
    let Some(record) = record else {
        return Err(refused("no active intent record resolves"));
    };
    let path = manifest_path(record, stage, unit);
    let bytes = focus_workspace::links::refuse_link_on_the_way(project, &path)
        .and_then(|()| focus_workspace::files::read_regular(&path, "source-manifest.json"))
        .map_err(|error| refused(format!("cannot read source-manifest.json ({error})")))?;
    validate(project, repos, stage, unit, &bytes)
}

/// `validateUnitSourceManifestBytes`.
fn validate(
    project: &Path,
    repos: impl FnOnce() -> Result<Vec<String>, EngineError>,
    stage: &str,
    unit: &str,
    bytes: &[u8],
) -> Result<Manifest, Unread> {
    let value = json::parse(&String::from_utf8_lossy(bytes))
        .map_err(|error| refused(format!("source-manifest.json is not valid JSON ({error})")))?;
    let Value::Object(top) = &value else {
        return Err(refused("source-manifest.json must contain a JSON object"));
    };
    let unknown = |object: &serde_json::Map<String, Value>, allowed: &[&str]| -> Vec<String> {
        let mut keys: Vec<String> = object
            .keys()
            .filter(|key| !allowed.contains(&key.as_str()))
            .cloned()
            .collect();
        keys.sort_by(|a, b| cmp_utf16(a, b));
        keys
    };
    let stray = unknown(top, &["stage", "unit", "version", "writes"]);
    if !stray.is_empty() {
        return Err(refused(format!(
            "source-manifest.json has unknown field(s): {}",
            stray.join(", ")
        )));
    }
    if top.get("stage").and_then(Value::as_str) != Some(stage) {
        return Err(refused(format!("stage must equal {}", quoted(stage))));
    }
    if top.get("unit").and_then(Value::as_str) != Some(unit) {
        return Err(refused(format!("unit must equal {}", quoted(unit))));
    }
    if top.get("version").and_then(Value::as_f64) != Some(1.0) {
        return Err(refused("version must equal 1"));
    }
    let Some(Value::Array(writes)) = top.get("writes") else {
        return Err(refused("writes must be an array"));
    };
    let project_text = said(project);
    let project_dir = project_text.as_str();
    not_a_worktree(project_dir)?;
    let recorded = repos().map_err(Unread::Failed)?;
    let carries_shell = recorded.is_empty();
    let repo_dir = |repo: Option<&str>| match repo {
        None => project_text.clone(),
        Some(repo) => jspath::join(Flavour::host(), &[project_dir, repo]),
    };
    // The repository a write is in: the one it names, which must be
    // recorded; the only one; or none, in a project of one.
    let canonical = |declared: Option<&str>| -> Result<Option<String>, ()> {
        match declared {
            Some(repo) => {
                if focus_workspace::project::is_valid_repo_name(repo)
                    && recorded.iter().any(|name| name == repo)
                {
                    Ok(Some(repo.to_owned()))
                } else {
                    Err(())
                }
            }
            None if recorded.len() > 1 => Err(()),
            None => Ok(recorded.first().cloned()),
        }
    };
    let mut git_cache = Git::default();

    // First, every path git will be asked about, so each repository is
    // asked about them together.
    for candidate in writes {
        let Value::Object(candidate) = candidate else {
            continue;
        };
        let Some(path) = candidate.get("path").and_then(Value::as_str) else {
            continue;
        };
        let declared = match candidate.get("repo") {
            None => None,
            Some(Value::String(repo)) => Some(repo.as_str()),
            Some(_) => continue,
        };
        let Ok(repo) = canonical(declared) else {
            continue;
        };
        let Ok(normalized) = unit::normalize_manifest_path(path) else {
            continue;
        };
        git_cache.seed_ignore_path(&repo_dir(repo.as_deref()), &normalized.path);
    }

    let mut claims = HashSet::new();
    let mut prefixes = Vec::new();
    let mut seen = HashSet::new();
    let mut kept = Vec::new();
    for (index, write) in writes.iter().enumerate() {
        let Value::Object(write) = write else {
            return Err(refused(format!("writes[{index}] must be an object")));
        };
        let stray = unknown(write, &["repo", "path"]);
        if !stray.is_empty() {
            return Err(refused(format!(
                "writes[{index}] has unknown field(s): {}",
                stray.join(", ")
            )));
        }
        let Some(path) = write.get("path").and_then(Value::as_str) else {
            return Err(refused(format!("writes[{index}].path must be a string")));
        };
        let declared = match write.get("repo") {
            None => None,
            Some(Value::String(repo)) => Some(repo.as_str()),
            Some(_) => {
                return Err(refused(format!(
                    "writes[{index}].repo must be a string when present"
                )));
            }
        };
        let repo = match declared {
            Some(repo) => {
                if !focus_workspace::project::is_valid_repo_name(repo) {
                    return Err(refused(format!(
                        "writes[{index}].repo is not a valid recorded-repo name"
                    )));
                }
                if !recorded.iter().any(|name| name == repo) {
                    return Err(Unread::Refused(Refusal {
                        reason: format!(
                            "writes[{index}].repo {} is not recorded for this intent",
                            quoted(repo)
                        ),
                        unrecorded_repo: Some(repo.to_owned()),
                    }));
                }
                Some(repo.to_owned())
            }
            None if recorded.len() > 1 => {
                return Err(refused(format!(
                    "writes[{index}].repo is required for a multi-repo intent"
                )));
            }
            None => recorded.first().cloned(),
        };
        let normalized = unit::normalize_manifest_path(path)
            .map_err(|reason| refused(format!("writes[{index}].path: {reason}")))?;
        if source_path_is_excluded(&normalized.path, carries_shell, None)? {
            return Err(refused(format!(
                "writes[{index}].path is inside the framework record/shell exclusions"
            )));
        }
        let dir = repo_dir(repo.as_deref());
        if let Some(reason) = ignored_claim_reason(
            &mut git_cache,
            &dir,
            &normalized.path,
            normalized.prefix,
            carries_shell,
        ) {
            return Err(refused(format!("writes[{index}].path: {reason}")));
        }
        if let Some(reason) = symlink_claim_target_reason(
            &mut git_cache,
            &dir,
            &normalized.path,
            normalized.prefix,
            carries_shell,
        )? {
            return Err(refused(format!("writes[{index}].path: {reason}")));
        }
        let key = listing::path_key(repo.as_deref().unwrap_or_default(), &normalized.path)
            .map_err(|reason| refused(format!("writes[{index}].path: {reason}")))?;
        if !seen.insert(key.clone()) {
            return Err(refused(format!(
                "writes[{index}] duplicates a normalized source claim"
            )));
        }
        if normalized.prefix {
            prefixes.push(key);
        } else {
            claims.insert(key);
        }
        kept.push(Write {
            repo: declared.map(str::to_owned),
            path: normalized.path,
        });
    }
    prefixes.sort_by(|a, b| cmp_utf16(a, b));
    Ok(Manifest {
        stage: stage.to_owned(),
        unit: unit.to_owned(),
        writes: kept,
        model: ClaimModel { claims, prefixes },
        raw_bytes_sha256: committed_text_sha256(bytes),
    })
}

/// `committedTextSha256`: the hash of the bytes with CRLFs read as LF;
/// the hash over the raw bytes is remembered as the same value.
#[must_use]
pub fn committed_text_sha256(bytes: &[u8]) -> String {
    let hex = |bytes: &[u8]| -> String {
        Sha256::digest(bytes)
            .iter()
            .map(|byte| format!("{byte:02x}"))
            .collect()
    };
    let text = raw::committed_text_bytes(bytes);
    let current = hex(&text);
    if text != bytes {
        raw::remember(&hex(bytes), &current);
    }
    current
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A project with a record and the manifest of `unit-a` at
    /// `code-generation`; no repository around it.
    fn project(name: &str, manifest: &str) -> (PathBuf, PathBuf) {
        let root =
            std::env::temp_dir().join(format!("focus-manifest-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        let record = root.join("focus/spaces/default/intents/rec-1a2b3c4d");
        let at = manifest_path(&record, "code-generation", "unit-a");
        fs::create_dir_all(at.parent().unwrap()).unwrap();
        fs::write(&at, manifest).unwrap();
        fs::create_dir_all(root.join("src")).unwrap();
        fs::write(root.join("src/a.ts"), "a\n").unwrap();
        (root, record)
    }

    const MANIFEST: &str = r#"{"stage":"code-generation","unit":"unit-a","version":1,"writes":[{"path":"src/a.ts"},{"path":"./src/"}]}"#;

    fn read_in(root: &Path, record: &Path) -> Result<Manifest, Unread> {
        read(
            root,
            Some(record),
            || Ok(Vec::new()),
            "code-generation",
            "unit-a",
        )
    }

    #[cfg(unix)]
    fn reason(read: Result<Manifest, Unread>) -> String {
        match read {
            Err(Unread::Refused(refusal)) => refusal.reason,
            other => panic!("not a refusal: {other:?}"),
        }
    }

    #[test]
    fn a_manifest_says_what_the_unit_claims() {
        let (root, record) = project("claims", MANIFEST);
        let read = read_in(&root, &record).unwrap();
        assert_eq!(
            read.writes,
            vec![
                Write {
                    repo: None,
                    path: "src/a.ts".to_owned()
                },
                Write {
                    repo: None,
                    path: "src/".to_owned()
                },
            ]
        );
        assert_eq!(read.model.claims, HashSet::from(["\0src/a.ts".to_owned()]));
        assert_eq!(read.model.prefixes, vec!["\0src/".to_owned()]);
        assert_eq!(
            read.raw_bytes_sha256,
            committed_text_sha256(MANIFEST.as_bytes())
        );
        // The repositories are asked only once the manifest's shape holds.
        let asked = std::cell::Cell::new(false);
        let early = read_in_with(&root, &record, "functional-design", &asked);
        assert!(early.is_err() && !asked.get());
        let _ = fs::remove_dir_all(&root);
    }

    fn read_in_with(
        root: &Path,
        record: &Path,
        stage: &str,
        asked: &std::cell::Cell<bool>,
    ) -> Result<Manifest, Unread> {
        read(
            root,
            Some(record),
            || {
                asked.set(true);
                Ok(Vec::new())
            },
            stage,
            "unit-a",
        )
    }

    /// Deliberate deviation: a delegated worktree is refused by name.
    /// Upstream reads its metadata and judges the paths it excludes.
    #[test]
    fn a_delegated_worktree_is_refused_by_name() {
        let (root, record) = project("worktree", MANIFEST);
        fs::create_dir_all(root.join(".focus")).unwrap();
        fs::write(root.join(WORKTREE_META), "{\"repoSelector\":null}\n").unwrap();
        assert!(matches!(
            read_in(&root, &record),
            Err(Unread::NotPorted("a delegated worktree's source boundary"))
        ));
        let _ = fs::remove_dir_all(&root);
    }

    /// Deliberate deviation: a manifest that is a link, or that has a
    /// second name, is not read. Upstream follows the link and reads the
    /// file whatever names it has.
    #[cfg(unix)]
    #[test]
    fn a_manifest_reached_through_a_link_or_with_two_names_is_not_read() {
        let (root, record) = project("linked", MANIFEST);
        let at = manifest_path(&record, "code-generation", "unit-a");
        fs::write(root.join("elsewhere.json"), MANIFEST).unwrap();
        fs::remove_file(&at).unwrap();
        std::os::unix::fs::symlink(root.join("elsewhere.json"), &at).unwrap();
        assert!(reason(read_in(&root, &record)).starts_with("cannot read source-manifest.json ("));
        fs::remove_file(&at).unwrap();
        fs::hard_link(root.join("elsewhere.json"), &at).unwrap();
        assert!(reason(read_in(&root, &record)).starts_with("cannot read source-manifest.json ("));
        fs::remove_file(&at).unwrap();
        fs::copy(root.join("elsewhere.json"), &at).unwrap();
        assert!(read_in(&root, &record).is_ok());
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn what_the_engine_keeps_is_nobodys_source() {
        let excluded =
            |path: &str, carries: bool| source_path_is_excluded(path, carries, None).unwrap();
        assert!(
            excluded("focus/x", true)
                && excluded(".focus/", true)
                && excluded("focus.settings.json", true)
        );
        assert!(
            !excluded("focus/x", false)
                && !excluded("focus", true)
                && !excluded("src/focus/x", true)
        );
        assert!(excluded(
            "pkg/focus/spaces/s/intents/r/.focus-engine/x",
            false
        ));
        assert!(excluded("focus/spaces/s/intents/r/x/.focus-sensors", false));
        assert!(excluded("pkg/focus/spaces/s/intents/.focus-engine", false));
        assert!(
            !excluded("pkg/focus/spaces/s/intents/r", false)
                && !excluded("focus/spaces/s/x/r/.focus-engine", false)
        );
    }
}
