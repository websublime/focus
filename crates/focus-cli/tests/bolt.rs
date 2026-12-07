//! `focus engine bolt`: what the differential cannot say for Focus, because
//! upstream does something else there on purpose. Everything the two agree
//! on is the differential's (`log/checkpoint/*`) and the recording's.

use std::fs;
use std::path::{Path, PathBuf};
use std::process::{Command, Output};

const RECORD: &str = "focus/spaces/default/intents/add-login-1a2b3c4d";
const STATE: &str = "# Focus State\n\n## Workflow\n- **Scope**: feature\n- **Status**: In Progress\n\n## Runtime State\n- **Construction Checkpoints**: enabled\n\n## Stage Progress\n- [x] intent-capture \u{2014} EXECUTE\n- [-] code-generation \u{2014} EXECUTE\n\n## Current Status\n- **Lifecycle Phase**: CONSTRUCTION\n- **Current Stage**: code-generation\n";
const UNITS: &str = "# Dependencies\n\n```yaml\nunits:\n  - name: api\n    depends_on: [auth]\n  - name: auth\n    kind: service\n    depends_on: []\n```\n";
const SHARD: &str = "# Focus Audit Log\n";

fn copy_dir(from: &Path, to: &Path) {
    fs::create_dir_all(to).unwrap();
    for entry in fs::read_dir(from).unwrap() {
        let entry = entry.unwrap();
        let target = to.join(entry.file_name());
        if entry.file_type().unwrap().is_dir() {
            copy_dir(&entry.path(), &target);
        } else {
            fs::copy(entry.path(), target).unwrap();
        }
    }
}

fn write(root: &Path, rel: &str, content: &str) {
    let path = root.join(rel);
    fs::create_dir_all(path.parent().unwrap()).unwrap();
    fs::write(path, content).unwrap();
}

/// An installed project at Code Generation, with a plan of two units.
fn project(name: &str, state: &str) -> PathBuf {
    let root = std::env::temp_dir().join(format!("focus-bolt-{}-{name}", std::process::id()));
    let _ = fs::remove_dir_all(&root);
    let fixtures = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../fixtures/upstream");
    copy_dir(&fixtures.join("installed/claude"), &root);
    write(&root, &format!("{RECORD}/focus-state.md"), state);
    write(
        &root,
        &format!("{RECORD}/inception/units-generation/unit-of-work-dependency.md"),
        UNITS,
    );
    write(
        &root,
        "focus/spaces/default/intents/active-intent",
        "add-login-1a2b3c4d\n",
    );
    write(
        &root,
        "focus/spaces/default/intents/intents.json",
        "[\n  {\n    \"uuid\": \"01a138fa-d37d-787d-af4a-966efbb0b6fd\",\n    \"slug\": \"add-login\",\n    \"dirName\": \"add-login-1a2b3c4d\",\n    \"scope\": \"feature\",\n    \"status\": \"in-flight\"\n  }\n]\n",
    );
    write(&root, "focus/.focus-clone-id", "abc123\nlaptop\n");
    write(&root, &format!("{RECORD}/audit/laptop-abc123.md"), SHARD);
    root
}

fn bolt(root: &Path, args: &[&str]) -> Output {
    let mut command = Command::new(env!("CARGO_BIN_EXE_focus"));
    for (name, _) in std::env::vars() {
        if name.starts_with("FOCUS_") || name.starts_with("CLAUDE") {
            command.env_remove(name);
        }
    }
    command
        .args(["engine", "bolt"])
        .args(args)
        .arg("--project-dir")
        .arg(root)
        .output()
        .unwrap()
}

/// The sentence a refusal prints. Nothing but the error row is written.
fn refusal(root: &Path, args: &[&str]) -> String {
    let shard = root.join(RECORD).join("audit/laptop-abc123.md");
    let before = fs::read_to_string(&shard).unwrap();
    let output = bolt(root, args);
    assert_eq!(output.status.code(), Some(1), "{args:?}");
    assert!(output.stdout.is_empty(), "{args:?}");
    let err = String::from_utf8_lossy(&output.stderr).into_owned();
    let parsed: serde_json::Value =
        serde_json::from_str(err.trim_end()).unwrap_or_else(|_| panic!("{err}"));
    let after = fs::read_to_string(&shard).unwrap();
    let row = after.strip_prefix(&before).unwrap();
    assert!(!row.contains("CHECKPOINT_"), "{row}");
    assert!(!row.contains("GATE_"), "{row}");
    assert!(!row.contains("DECISION_RECORDED"), "{row}");
    assert!(
        !root
            .join(RECORD)
            .join(".focus-construction-checkpoints")
            .exists(),
        "{args:?}"
    );
    parsed["error"].as_str().unwrap().to_owned()
}

/// The checkpoint's question is asked only of a verified checkpoint, and
/// the person's answer is recorded only against the question they were
/// asked: before either, each action refuses with the step that comes first.
#[test]
fn the_checkpoints_decision_waits_for_its_question() {
    let root = project("actions", STATE);
    let ask = refusal(
        &root,
        &[
            "checkpoint",
            "--unit",
            "auth",
            "--action",
            "ask",
            "--session",
            "s1",
        ],
    );
    assert!(
        ask.starts_with("Verify the current Construction checkpoint first")
            || ask.starts_with("Construction checkpoints are not enabled"),
        "{ask}"
    );
    for action in ["approve", "reject"] {
        let said = refusal(
            &root,
            &[
                "checkpoint",
                "--unit",
                "auth",
                "--action",
                action,
                "--user-input",
                "x",
                "--session",
                "s1",
            ],
        );
        assert!(!said.contains("not ported"), "{said}");
    }
    let _ = fs::remove_dir_all(root);
}

/// Deliberate deviation. The bolt's other verbs, which upstream runs.
/// Focus runs `bolt checkpoint` alone and refuses each other verb by name.
#[test]
fn the_bolts_other_verbs_are_refused_by_name() {
    let root = project("verbs", STATE);
    for verb in [
        "start",
        "complete",
        "fail",
        "abort",
        "set-autonomy",
        "swarm-checkpoint",
        "dispatch-event",
        "hold-merge",
        "release-merge",
    ] {
        assert_eq!(
            refusal(&root, &[verb, "--unit", "auth"]),
            format!("bolt {verb} is not ported to Focus yet: only `bolt checkpoint` runs.")
        );
    }
    let _ = fs::remove_dir_all(root);
}

/// Deliberate deviation. A unit's checkpoint in a project whose units a
/// team owns: upstream reads the rows of the unit's current claim. Focus
/// reads no team claims, and refuses the unit by name.
#[test]
fn a_teams_unit_checkpoint_is_refused_by_name() {
    let state = STATE.replace(
        "- **Construction Checkpoints**: enabled\n",
        "- **Construction Checkpoints**: enabled\n- **Unit Ownership**: team\n",
    );
    let root = project("team", &state);
    assert_eq!(
        refusal(&root, &["checkpoint", "--unit", "auth"]),
        "Units are owned by a team here, and Focus does not read team claims yet: which rows belong to unit \"auth\"'s current claim cannot be told, so its Construction checkpoint is not read."
    );
    let _ = fs::remove_dir_all(root);
}
