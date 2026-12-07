//! The protected question: one question per chat (a Construction checkpoint,
//! a verification command, a construction policy) whose answer only the
//! person gives. The engine mints it when it asks; the human-turn hook keeps
//! that the person replied to it, and their exact words; the command that
//! records the decision requires that reply, then spends the question.
//!
//! Nothing here reads meaning into the words. A reply that is exactly one of
//! the two offered choices is kept as the person's pick, so a record of the
//! other choice is refused; any other reply is the conductor's to read.
//!
//! Mirrors `protectedTargetDigest`, `mintProtectedQuestion`,
//! `readProtectedQuestion`, `markProtectedQuestionReplied`,
//! `writeProtectedResponse`, `readProtectedResponse`,
//! `requireProtectedResponse`, `protectedQuestionsElsewhere`,
//! `moveProtectedQuestion` and `consumeProtectedQuestion` in `aidlc-lib.ts`;
//! `recordProtectedHumanResponse`, `pickerAsksProtectedQuestion` and
//! `checkpointQuestionFromAnotherChat` in `aidlc-testing-posture.ts`; and
//! `pickerOffersChoices` and `isOneOfChoices` in `aidlc-reply-reader.ts`.
//!
//! The files live beside the plan approval challenge
//! (`focus/.focus-sessions/plan-approval/`), named by the chat's session
//! segment: `protected-question-<segment>.json` and
//! `protected-question-response-<segment>.json`.

use std::path::{Path, PathBuf};

use focus_audit::read::block_field;
use focus_intent::create::runtime_session_segment;
use focus_js::order::cmp_utf16;
use focus_js::text::{len_utf16, to_lower_case, trim};
use focus_js::{EngineError, Result, bail, json, re};
use focus_workspace::{WorkspaceLock, atomic, files, observer};
use serde_json::{Map, Value};
use sha2::{Digest, Sha256};

use crate::events::{decision_answered_by, is_pairing_event};
use crate::gate::{protected_questions_dir, sort_attempt_events};
use crate::reply::{
    APPROVAL_GATE_LABELS, exact_option_pick, is_non_answer, strip_recommended_decorator,
};
use crate::workflow::Workflow;

/// `PROTECTED_RESPONSE_WORDS_MAX_CHARS`: the words kept for one question,
/// counted in UTF-16 units from the end.
pub const PROTECTED_RESPONSE_WORDS_MAX_CHARS: usize = 8000;

/// The three kinds of protected question.
pub const KINDS: [&str; 3] = [
    "verification-command",
    "construction-policy",
    "checkpoint-approval",
];

/// The checkpoint's recovery.
const CHECKPOINT_RECOVERY: &str = "Re-ask with focus bolt checkpoint --action ask --unit \"<unit>\" --kind <unit|skeleton> or focus bolt swarm-checkpoint --action ask --batch <number> --units \"<units>\", then wait for Approve or Request Changes.";

fn sha256_hex(text: &str) -> String {
    Sha256::digest(text.as_bytes())
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect()
}

fn hex_of(text: &str, len: usize) -> bool {
    text.len() == len && text.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
}

/// The digests every protected question offers: `approve`, `request changes`.
fn option_digests() -> [String; 2] {
    [sha256_hex("approve"), sha256_hex("request changes")]
}

/// `protectedTargetDigest`: the sha256 of the target as JSON, with object
/// keys sorted at every level; array order stays part of the identity.
#[must_use]
pub fn target_digest(target: &Value) -> String {
    fn canonical(value: &Value) -> Value {
        match value {
            Value::Array(items) => Value::Array(items.iter().map(canonical).collect()),
            Value::Object(map) => {
                let mut keys: Vec<&String> = map.keys().collect();
                keys.sort_by(|a, b| cmp_utf16(a, b));
                let sorted: Map<String, Value> = keys
                    .into_iter()
                    .map(|key| (key.clone(), canonical(&map[key])))
                    .collect();
                Value::Object(focus_js::order::js_key_order(sorted))
            }
            other => other.clone(),
        }
    }
    sha256_hex(&json::stringify(&canonical(target)))
}

fn question_name(segment: &str) -> String {
    format!("protected-question-{segment}.json")
}

fn response_name(segment: &str) -> String {
    format!("protected-question-response-{segment}.json")
}

/// The question's file for `session`; `None` when the session leaves
/// nothing to name a file by.
fn question_path(dir: &Path, session: &str) -> Option<PathBuf> {
    let segment = runtime_session_segment(session);
    (!segment.is_empty()).then(|| dir.join(question_name(&segment)))
}

fn response_path(dir: &Path, session: &str) -> Option<PathBuf> {
    let segment = runtime_session_segment(session);
    (!segment.is_empty()).then(|| dir.join(response_name(&segment)))
}

fn challenge_path(dir: &Path, session: &str) -> Option<PathBuf> {
    let segment = runtime_session_segment(session);
    (!segment.is_empty()).then(|| dir.join(format!("challenge-{segment}.json")))
}

/// The plan approval challenge of `session`'s chat is on disk.
fn plan_challenge_open(dir: &Path, session: &str) -> bool {
    challenge_path(dir, session).is_some_and(|path| path.exists())
}

/// `readPlanApprovalRuntimeJson`: anything that does not read as JSON is
/// nothing.
fn read_json(path: Option<&Path>, what: &str) -> Option<Value> {
    let bytes = files::read_regular(path?, what).ok()?;
    json::parse(std::str::from_utf8(&bytes).ok()?).ok()
}

fn is_version_one(value: &Map<String, Value>) -> bool {
    value.get("version").and_then(Value::as_f64) == Some(1.0)
}

fn removed(path: Option<&Path>) -> Result<()> {
    let Some(path) = path else {
        return Ok(());
    };
    match std::fs::remove_file(path) {
        Ok(()) => Ok(()),
        Err(err) if err.kind() == std::io::ErrorKind::NotFound => Ok(()),
        Err(err) => bail!("{}: {err}", path.display()),
    }
}

/// `ensurePlanApprovalRuntimeDir`.
fn ensure_dir(wf: &Workflow) -> Result<PathBuf> {
    let dir = protected_questions_dir(wf)?;
    std::fs::create_dir_all(&dir)
        .map_err(|err| EngineError::new(format!("{}: {err}", dir.display())))?;
    Ok(dir)
}

/// `writeFileAtomic(path, JSON.stringify(value, null, 2) + "\n")`.
fn write_json(path: &Path, value: &Map<String, Value>) -> Result<()> {
    observer::refuse_write(observer::WRITE_FILE_ATOMIC)?;
    let text = format!(
        "{}\n",
        json::stringify_pretty(&Value::Object(value.clone()))
    );
    atomic::write_atomic(path, text.as_bytes())
        .map_err(|err| EngineError::new(format!("{}: {err}", path.display())))
}

/// A protected question, as it was read or minted.
#[derive(Clone, Debug, PartialEq)]
pub struct Question(pub Map<String, Value>);

impl Question {
    fn str(&self, key: &str) -> &str {
        self.0.get(key).and_then(Value::as_str).unwrap_or("")
    }

    #[must_use]
    pub fn kind(&self) -> &str {
        self.str("kind")
    }

    #[must_use]
    pub fn session(&self) -> &str {
        self.str("session")
    }

    #[must_use]
    pub fn challenge_id(&self) -> &str {
        self.str("challengeId")
    }

    #[must_use]
    pub fn target_digest(&self) -> &str {
        self.str("targetDigest")
    }

    #[must_use]
    pub fn target(&self) -> &Map<String, Value> {
        static EMPTY: std::sync::OnceLock<Map<String, Value>> = std::sync::OnceLock::new();
        self.0
            .get("target")
            .and_then(Value::as_object)
            .unwrap_or_else(|| EMPTY.get_or_init(Map::new))
    }

    fn prompt_digest(&self) -> Option<&str> {
        self.0.get("promptDigest").and_then(Value::as_str)
    }
}

/// A person's reply to a protected question.
#[derive(Clone, Debug, PartialEq)]
pub struct Response(pub Map<String, Value>);

impl Response {
    fn str(&self, key: &str) -> Option<&str> {
        self.0.get(key).and_then(Value::as_str)
    }

    #[must_use]
    pub fn challenge_id(&self) -> &str {
        self.str("challengeId").unwrap_or("")
    }

    /// The choice the reply was exactly, when it was one.
    #[must_use]
    pub fn choice(&self) -> Option<&str> {
        self.str("choice")
    }

    /// The person's words, every reply to the question, one per line.
    #[must_use]
    pub fn words(&self) -> Option<&str> {
        self.str("words")
    }
}

/// `mintProtectedQuestion`: the question this chat asks now, which replaces
/// its plan approval challenge and any question it asked before.
///
/// # Errors
///
/// The session is blank or names no file; the directory sits behind a link;
/// a file cannot be removed or written.
pub fn mint(
    wf: &Workflow,
    held: &WorkspaceLock,
    kind: &str,
    session: &str,
    target: Map<String, Value>,
    prompt_digest: Option<&str>,
) -> Result<Question> {
    if trim(session).is_empty()
        || session != trim(session)
        || runtime_session_segment(session).is_empty()
    {
        bail!("Protected question requires a nonblank session ID.");
    }
    let dir = ensure_dir(wf)?;
    removed(challenge_path(&dir, session).as_deref())?;
    let segment = runtime_session_segment(session);
    removed(Some(&dir.join(format!("response-{segment}.json"))))?;
    consume(wf, held, session)?;
    let mut bytes = [0u8; 16];
    getrandom::fill(&mut bytes).map_err(|err| EngineError::new(err.to_string()))?;
    let challenge_id: String = bytes.iter().map(|byte| format!("{byte:02x}")).collect();
    let digest = target_digest(&Value::Object(target.clone()));
    let mut question = Map::new();
    question.insert("kind".into(), Value::String(kind.to_owned()));
    question.insert("session".into(), Value::String(session.to_owned()));
    question.insert("target".into(), Value::Object(target));
    if let Some(prompt) = prompt_digest {
        question.insert("promptDigest".into(), Value::String(prompt.to_owned()));
    }
    question.insert("version".into(), Value::from(1));
    question.insert("challengeId".into(), Value::String(challenge_id));
    question.insert("targetDigest".into(), Value::String(digest));
    question.insert(
        "options".into(),
        Value::Array(option_digests().into_iter().map(Value::String).collect()),
    );
    let path = question_path(&dir, session)
        .ok_or_else(|| EngineError::new("Protected question requires a nonblank session ID."))?;
    write_json(&path, &question)?;
    Ok(Question(question))
}

/// `readProtectedQuestion`: the question `session`'s chat asked, when it is
/// well formed and no plan approval challenge stands over it.
///
/// # Errors
///
/// The directory sits behind a link.
pub fn read_question(wf: &Workflow, session: &str) -> Result<Option<Question>> {
    let dir = protected_questions_dir(wf)?;
    Ok(question_in(&dir, session))
}

fn question_in(dir: &Path, session: &str) -> Option<Question> {
    if plan_challenge_open(dir, session) {
        return None;
    }
    let Value::Object(value) =
        read_json(question_path(dir, session).as_deref(), "Protected question")?
    else {
        return None;
    };
    let str_of = |key: &str| value.get(key).and_then(Value::as_str);
    let [approve, change] = option_digests();
    let well_formed = is_version_one(&value)
        && str_of("session") == Some(session)
        && str_of("kind").is_some_and(|kind| KINDS.contains(&kind))
        && str_of("challengeId").is_some_and(|id| hex_of(id, 32))
        && value.get("target").is_some_and(Value::is_object)
        && str_of("targetDigest") == Some(target_digest(&value["target"]).as_str())
        && value
            .get("promptDigest")
            .is_none_or(|digest| digest.as_str().is_some_and(|digest| hex_of(digest, 64)))
        && value
            .get("options")
            .and_then(Value::as_array)
            .is_some_and(|options| {
                options.len() == 2
                    && options[0].as_str() == Some(approve.as_str())
                    && options[1].as_str() == Some(change.as_str())
            });
    well_formed.then_some(Question(value))
}

/// `readProtectedResponse`: the reply kept for `session`'s chat, when it is
/// well formed.
///
/// # Errors
///
/// The directory sits behind a link.
pub fn read_response(wf: &Workflow, session: &str) -> Result<Option<Response>> {
    let dir = protected_questions_dir(wf)?;
    Ok(response_in(&dir, session))
}

fn response_in(dir: &Path, session: &str) -> Option<Response> {
    let Value::Object(value) =
        read_json(response_path(dir, session).as_deref(), "Protected response")?
    else {
        return None;
    };
    let str_of = |key: &str| value.get(key).and_then(Value::as_str);
    let well_formed = is_version_one(&value)
        && str_of("session") == Some(session)
        && str_of("challengeId").is_some_and(|id| hex_of(id, 32))
        && value
            .get("choice")
            .is_none_or(|choice| matches!(choice.as_str(), Some("Approve" | "Request Changes")))
        && value.get("words").is_none_or(Value::is_string)
        && str_of("responseSha256").is_some_and(|digest| hex_of(digest, 64));
    well_formed.then_some(Response(value))
}

/// `markProtectedQuestionReplied`.
fn mark_replied(dir: &Path, question: &Question) -> Result<()> {
    let Some(path) = question_path(dir, question.session()) else {
        bail!("Protected question requires a nonblank session ID.");
    };
    let mut marked = question.0.clone();
    marked.insert("replied".into(), Value::Bool(true));
    write_json(&path, &marked)
}

/// `writeProtectedResponse`.
fn write_response(wf: &Workflow, response: &Map<String, Value>) -> Result<()> {
    let dir = ensure_dir(wf)?;
    let session = response
        .get("session")
        .and_then(Value::as_str)
        .unwrap_or("");
    let Some(path) = response_path(&dir, session) else {
        bail!("Protected response requires a nonblank session");
    };
    write_json(&path, response)
}

/// A reply as the response file keeps it.
fn response_record(
    session: &str,
    challenge_id: &str,
    choice: Option<&str>,
    words: &str,
) -> Map<String, Value> {
    let mut response = Map::new();
    response.insert("version".into(), Value::from(1));
    response.insert("session".into(), Value::String(session.to_owned()));
    response.insert("challengeId".into(), Value::String(challenge_id.to_owned()));
    if let Some(choice) = choice {
        response.insert("choice".into(), Value::String(choice.to_owned()));
    }
    response.insert("responseSha256".into(), Value::String(sha256_hex(words)));
    response.insert("words".into(), Value::String(words.to_owned()));
    response
}

/// `requireProtectedResponse`: the person replied to this exact question
/// in this chat, and, when their reply was one of the two choices, it was
/// `choice`.
///
/// # Errors
///
/// No such question is open, or it is of another kind or about other
/// content; the person has not replied; they picked the other choice. Each
/// in the words that name the way on.
pub fn require_response(
    wf: &Workflow,
    session: &str,
    kind: &str,
    target_digest: &str,
    choice: &str,
) -> Result<()> {
    let dir = protected_questions_dir(wf)?;
    let question = question_in(&dir, session);
    let response = response_in(&dir, session);
    let recovery = match kind {
        "verification-command" => crate::construction_policy::VERIFICATION_RECOVERY,
        "construction-policy" => crate::construction_policy::POLICY_RECOVERY,
        _ => CHECKPOINT_RECOVERY,
    };
    let replied = matches!((&question, &response), (Some(q), Some(r)) if r.challenge_id() == q.challenge_id());
    let question = match question {
        Some(question) if !plan_challenge_open(&dir, session) => question,
        _ => bail!(
            "{kind} requires the person's reply to this question, and no such question is open for this session. {recovery}"
        ),
    };
    if question.kind() != kind {
        let answered = if replied {
            " the person has answered"
        } else {
            ""
        };
        let next = if replied {
            "Record the choice they made for that question, as it was asked."
        } else {
            "Show that question if you have not, end the turn, and record the choice they make for it."
        };
        bail!(
            "{kind} requires the person's reply to this question, and the open question is a {} question{answered}. {next}",
            question.kind()
        );
    }
    if question.target_digest() != target_digest {
        bail!(
            "{kind} requires the person's reply to this question, and the question on record was asked about other content (it changed since, or this record names another target). If this record's target is right, ask about it as it is now. {recovery}"
        );
    }
    let Some(response) = response.filter(|_| replied) else {
        bail!(
            "{kind} requires the person's reply to this question, and none is on record yet. Show it if you have not, end the turn, and record the choice they make."
        );
    };
    if let Some(picked) = response.choice()
        && picked != choice
    {
        bail!(
            "The person picked \"{picked}\" for this question. Record that choice, or ask them if you read their words differently."
        );
    }
    Ok(())
}

/// `protectedQuestionsElsewhere`: the questions open in chats other than
/// `session`'s, in file-name order.
fn elsewhere(dir: &Path, session: &str) -> Vec<Question> {
    let own = runtime_session_segment(session);
    let own = if own.is_empty() {
        String::new()
    } else {
        question_name(&own)
    };
    let Ok(entries) = std::fs::read_dir(dir) else {
        return Vec::new();
    };
    let mut names: Vec<String> = entries
        .filter_map(std::result::Result::ok)
        .map(|entry| entry.file_name().to_string_lossy().into_owned())
        .collect();
    names.sort_by(|a, b| cmp_utf16(a, b));
    names
        .into_iter()
        .filter(|name| {
            re::test(r"^protected-question-(?!response-).+\.json$", "", name) && *name != own
        })
        .filter_map(|name| {
            let Value::Object(value) = read_json(Some(&dir.join(&name)), "Protected question")?
            else {
                return None;
            };
            let other = value.get("session")?.as_str()?.to_owned();
            question_in(dir, &other)
        })
        .filter(|question| question.session() != session)
        .collect()
}

/// `moveProtectedQuestion`: a question another chat asked, and any reply
/// kept for it, now belong to `session`'s chat.
fn move_question(
    wf: &Workflow,
    dir: &Path,
    question: &Question,
    session: &str,
) -> Result<Question> {
    let response = response_in(dir, question.session());
    let mut moved = question.0.clone();
    moved.insert("session".into(), Value::String(session.to_owned()));
    let dir = ensure_dir(wf)?;
    let Some(path) = question_path(&dir, session) else {
        bail!("Protected question requires a nonblank session ID.");
    };
    write_json(&path, &moved)?;
    if let Some(response) =
        response.filter(|response| response.challenge_id() == question.challenge_id())
    {
        let mut kept = response.0;
        kept.insert("session".into(), Value::String(session.to_owned()));
        write_response(wf, &kept)?;
    }
    removed(question_path(&dir, question.session()).as_deref())?;
    removed(response_path(&dir, question.session()).as_deref())?;
    Ok(Question(moved))
}

/// `consumeProtectedQuestion`: the decision is recorded, and the question
/// and its reply go.
///
/// # Errors
///
/// As [`crate::gate::withdraw_protected_questions_of`].
pub fn consume(wf: &Workflow, held: &WorkspaceLock, session: &str) -> Result<()> {
    crate::gate::withdraw_protected_questions_of(wf, held, session)
}

/// `pickerOffersChoices`: the picker offers only these choices, each once,
/// and both the first two.
#[must_use]
pub fn picker_offers_choices(options: &[String], choices: &[&str]) -> bool {
    let offered: Vec<String> = options
        .iter()
        .map(|option| to_lower_case(trim(&strip_recommended_decorator(option))))
        .collect();
    let own: Vec<String> = choices.iter().map(|choice| to_lower_case(choice)).collect();
    let distinct = offered
        .iter()
        .enumerate()
        .all(|(i, label)| !offered[..i].contains(label));
    distinct
        && offered.iter().all(|label| own.contains(label))
        && own.iter().take(2).all(|label| offered.contains(label))
}

/// `isOneOfChoices`.
#[must_use]
pub fn is_one_of_choices(label: &str, choices: &[&str]) -> bool {
    let picked = to_lower_case(trim(&strip_recommended_decorator(label)));
    choices.iter().any(|choice| to_lower_case(choice) == picked)
}

/// The picker a reply came through.
pub struct Picker<'a> {
    pub options: Option<&'a [String]>,
    pub several_picks: bool,
}

/// `pickerAsksProtectedQuestion`.
fn picker_asks(
    question: &Question,
    question_text: &str,
    picker: Option<&Picker<'_>>,
    picked: &str,
) -> bool {
    let options = picker
        .and_then(|picker| picker.options)
        .filter(|options| !options.is_empty());
    if picker.is_some_and(|picker| picker.several_picks) {
        return false;
    }
    if let Some(options) = options
        && !picker_offers_choices(options, &APPROVAL_GATE_LABELS)
    {
        return false;
    }
    if question.prompt_digest() == Some(sha256_hex(question_text).as_str()) {
        return true;
    }
    options.is_some() && is_one_of_choices(picked, &APPROVAL_GATE_LABELS)
}

/// `checkpointQuestionFromAnotherChat`: with no question of its own, this
/// chat takes the newest checkpoint question another chat asked, while
/// nothing has answered it, with any reply kept for it.
fn checkpoint_question_from_another_chat(
    wf: &Workflow,
    dir: &Path,
    session: &str,
) -> Result<Option<Question>> {
    if plan_challenge_open(dir, session) {
        return Ok(None);
    }
    let others: Vec<Question> = elsewhere(dir, session)
        .into_iter()
        .filter(|question| question.kind() == "checkpoint-approval")
        .collect();
    if others.is_empty() {
        return Ok(None);
    }
    let rows: Vec<_> = sort_attempt_events(&wf.events())
        .into_iter()
        .filter(|row| is_pairing_event(&row.event))
        .collect();
    let Some(at) = rows
        .iter()
        .rposition(|row| row.event == "DECISION_RECORDED")
    else {
        return Ok(None);
    };
    let asked = rows[at].block.as_str();
    let field = |name: &str| block_field(asked, name);
    if rows[at + 1..].iter().any(|row| {
        block_field(&row.block, "Stage") == field("Stage")
            && decision_answered_by(Some(asked), &row.event, &row.block)
    }) {
        return Ok(None);
    }
    // `target.x === field("X")`: a field the row lacks is null, which only a
    // null in the target equals.
    let same =
        |target: &Map<String, Value>, key: &str, name: &str| match (target.get(key), field(name)) {
            (Some(Value::String(text)), Some(want)) => text == want,
            (Some(Value::Null), None) => true,
            _ => false,
        };
    let asked_about = |target: &Map<String, Value>| {
        let text = |key: &str| target.get(key).and_then(Value::as_str);
        if !same(target, "fingerprint", "Fingerprint") {
            return false;
        }
        match field("Checkpoint") {
            Some("Construction Unit Approval") => {
                text("kind") == Some("unit")
                    && same(target, "unit", "Unit")
                    && same(target, "checkpointKind", "Kind")
            }
            Some("Swarm Batch Approval") => {
                text("kind") == Some("batch")
                    && field("Batch number")
                        .is_some_and(|batch| js_string(target.get("batch")) == batch)
            }
            _ => false,
        }
    };
    let matching: Vec<&Question> = others
        .iter()
        .filter(|question| asked_about(question.target()))
        .collect();
    let chosen = matching
        .iter()
        .find(|candidate| {
            response_in(dir, candidate.session())
                .is_some_and(|response| response.challenge_id() == candidate.challenge_id())
        })
        .or_else(|| matching.first());
    match chosen {
        Some(question) => move_question(wf, dir, question, session).map(Some),
        None => Ok(None),
    }
}

/// `String(value)` for a JSON value, `undefined` when there is none.
fn js_string(value: Option<&Value>) -> String {
    match value {
        None => "undefined".to_owned(),
        Some(Value::String(text)) => text.clone(),
        Some(Value::Number(number)) => {
            focus_js::num::to_string(number.as_f64().unwrap_or(f64::NAN))
        }
        Some(Value::Bool(flag)) => flag.to_string(),
        Some(Value::Null) => "null".to_owned(),
        Some(Value::Array(items)) => items
            .iter()
            .map(|item| {
                if item.is_null() {
                    String::new()
                } else {
                    js_string(Some(item))
                }
            })
            .collect::<Vec<_>>()
            .join(","),
        Some(Value::Object(_)) => "[object Object]".to_owned(),
    }
}

/// `recordProtectedHumanResponse`: the person's reply to the question this
/// chat asked (or to the checkpoint question another chat asked), kept
/// verbatim with the replies before it. A picker reply counts only when the
/// picker asked this question. Answers whether anything was kept.
///
/// # Errors
///
/// The directory sits behind a link, or a file cannot be written.
pub fn record_human_response(
    wf: &Workflow,
    _held: &WorkspaceLock,
    session: &str,
    response_text: &str,
    question_text: Option<&str>,
    picker: Option<&Picker<'_>>,
) -> Result<bool> {
    let dir = protected_questions_dir(wf)?;
    let text = trim(response_text);
    let question = match question_in(&dir, session) {
        Some(question) => Some(question),
        None if !text.is_empty() && !is_non_answer(Some(text)) => {
            checkpoint_question_from_another_chat(wf, &dir, session)?
        }
        None => None,
    };
    let Some(question) = question else {
        return Ok(false);
    };
    if question.prompt_digest().is_some()
        && let Some(question_text) = question_text
        && !picker_asks(&question, question_text, picker, response_text)
    {
        return Ok(false);
    }
    if text.is_empty() || is_non_answer(Some(text)) {
        return Ok(false);
    }
    let earlier = response_in(&dir, session)
        .filter(|previous| previous.challenge_id() == question.challenge_id())
        .and_then(|previous| previous.words().map(str::to_owned))
        .filter(|words| !words.is_empty());
    let joined = match earlier {
        Some(earlier) => format!("{earlier}\n{text}"),
        None => text.to_owned(),
    };
    let words = last_words(&joined);
    let choice = pick_of(Some(text));
    mark_replied(&dir, &question)?;
    write_response(
        wf,
        &response_record(session, question.challenge_id(), choice, &words),
    )?;
    Ok(true)
}

/// The person's words typed before `question` was asked, which are its
/// reply (`askConstructionCheckpoint`): kept as a reply typed after it is,
/// the last one read for a pick. Answers the words kept.
///
/// # Errors
///
/// The directory sits behind a link, or a file cannot be written.
pub fn keep_earlier_reply(
    wf: &Workflow,
    question: &Question,
    earlier: &[String],
) -> Result<String> {
    let dir = protected_questions_dir(wf)?;
    let words = last_words(&earlier.join("\n"));
    let choice = pick_of(earlier.last().map(String::as_str));
    mark_replied(&dir, question)?;
    write_response(
        wf,
        &response_record(question.session(), question.challenge_id(), choice, &words),
    )?;
    Ok(words)
}

/// `.slice(-PROTECTED_RESPONSE_WORDS_MAX_CHARS)`.
fn last_words(joined: &str) -> String {
    let units = len_utf16(joined);
    if units > PROTECTED_RESPONSE_WORDS_MAX_CHARS {
        focus_js::text::slice_utf16_written(
            joined,
            units - PROTECTED_RESPONSE_WORDS_MAX_CHARS,
            units,
        )
    } else {
        joined.to_owned()
    }
}

/// The choice a reply is exactly, when it is one.
fn pick_of(text: Option<&str>) -> Option<&'static str> {
    match exact_option_pick(text, &APPROVAL_GATE_LABELS) {
        Some(0) => Some("Approve"),
        Some(1) => Some("Request Changes"),
        _ => None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn the_target_digest_sorts_keys_at_every_level() {
        let one = json!({"b": 1, "a": {"d": [2, {"z": 1, "y": 2}], "c": "x"}});
        let other = json!({"a": {"c": "x", "d": [2, {"y": 2, "z": 1}]}, "b": 1});
        assert_eq!(target_digest(&one), target_digest(&other));
        assert_eq!(
            target_digest(&json!({"b": 1, "a": 2})),
            sha256_hex(r#"{"a":2,"b":1}"#)
        );
        assert_ne!(
            target_digest(&json!({"a": [1, 2]})),
            target_digest(&json!({"a": [2, 1]}))
        );
    }

    #[test]
    fn a_picker_offers_the_two_choices_each_once() {
        let labels = |items: &[&str]| {
            items
                .iter()
                .map(|item| (*item).to_owned())
                .collect::<Vec<_>>()
        };
        assert!(picker_offers_choices(
            &labels(&["Approve", "Request Changes (Recommended)"]),
            &APPROVAL_GATE_LABELS
        ));
        assert!(picker_offers_choices(
            &labels(&["request changes", "APPROVE"]),
            &APPROVAL_GATE_LABELS
        ));
        assert!(!picker_offers_choices(
            &labels(&["Approve"]),
            &APPROVAL_GATE_LABELS
        ));
        assert!(!picker_offers_choices(
            &labels(&["Approve", "Approve", "Request Changes"]),
            &APPROVAL_GATE_LABELS
        ));
        assert!(!picker_offers_choices(
            &labels(&["Approve", "Request Changes", "Later"]),
            &APPROVAL_GATE_LABELS
        ));
        assert!(is_one_of_choices(
            " approve (recommended) ",
            &APPROVAL_GATE_LABELS
        ));
        assert!(!is_one_of_choices("approve it", &APPROVAL_GATE_LABELS));
    }
}
