#!/usr/bin/env python3
"""Generate oracle cases.

    gen_cases.py <core dir> <seed> <scale> <patterns.json>  > cases.ndjson

`patterns.json` is what `patterns.ts` prints: upstream's case-insensitive
regular expressions. Cases are inputs only. The answers come from upstream (driver.ts) and from
focus (`focus dev oracle`), and are compared as text. Generation is seeded, so
a seed and a scale name one corpus exactly.

Two key names are never generated: `__proto__` and `constructor`. Upstream
handles both through JavaScript's prototype chain, by accident, and focus
deliberately does not reproduce that (see crates/focus-graph/src/stage_schema.rs).
"""
import glob
import hashlib
import json
import os
import random
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import markdown_docs  # noqa: E402
from names import PHRASES  # noqa: E402

core, seed, scale = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
with open(sys.argv[4], encoding="utf-8") as listed:
    UPSTREAM_ICASE = json.load(listed)
rng = random.Random(seed)
FENCE = re.compile(r"^---\r?\n([\s\S]*?)\r?\n---")

# Characters that exercise the places JS and Rust disagree by default:
# whitespace classes, line terminators, quotes, YAML punctuation, non-ASCII.
TRICKY = [" ", " ", "\t", "\n", "\n", "\r", "\r\n", ":", ":", "-", "-", '"', "'", "[", "]", ",", "#", ">", "|",
          "{", "}", "a", "b", "k", "0", "1", "~", "_", ".", "\\", " ", " ", " ", "﻿",
          "\u0085", "　", "é", "\U0001F600"]
SCALARS = ["", '""', "''", '"x"', "'x'", ">", "|", ">-", "|-", "true", "false", "2", "0", "-3", "2.5", "two",
           "[a, b]", "[]", "x # note", '"', "'", "null", "~", "a: b", "  spaced  ", "é", "x ", "{a: b}"]
KEYS = ["slug", "number", "name", "plugin", "phase", "execution", "condition", "lead_agent", "mode", "for_each",
        "workspace_requires", "reviewer", "review_artifact", "reviewer_max_iterations", "review_class",
        "summary_confirmation", "inputs", "outputs"]
LIST_KEYS = ["support_agents", "produces", "requires_stage", "sensors", "scopes", "optional_produces",
             "required_sections"]
EXTRA_KEYS = ["on_failure", "blocks_on", "timeout", "retry", "bundle", "unknown_key", "when", "ars",
              "produces_kinds", "consumes"]
BLOCKS = [
    "when:\n  producer-in-plan: requirements",
    "when: {producer-in-plan: requirements}",
    "when: nope",
    "when:\n  other-predicate: x",
    "when:\n  producer-in-plan:   ",
    "ars:\n  targets: [iae, ve]\n  cost: 3\n  role: core\n  project_types: [brownfield]",
    "ars:\n  cost: null\n  targets: []",
    "ars:\n  targets: [iae, iae, zz]\n  cost: 9\n  role: boss\n  project_types: []",
    "ars:\n  cost: 2.5\n  extra: 1\n  targets:\n    - iae",
    "ars: scalar",
    "ars:\n  # comment\n\n  cost: ~ # none\n  targets: [a,,b]",
    "ars:\n  role: \"core\"\n  cost: 3.0\n  targets: [ua] # t",
    "produces_kinds:\n  requirements: [service, ui]",
    "produces_kinds:\n  requirements: []\n  Bad_Key: [ui]\n  missing-artifact: [robot]",
    "produces_kinds:\n  requirements: ui",
    "produces_kinds: nope",
    "consumes:\n  - artifact: a\n    required: true\n\n  - artifact: b\n    required: false",
    "consumes:\n  - artifact: Bad_Name\n    required: yes\n    conditional_on: sometimes",
    "consumes:\n  - required: true\n  - artifact: \"quoted\"\n    required: \"true\"",
    "consumes:\n  - artifact: a\n      deeper: x\n    required: true",
    "consumes: []",
    "consumes:\n  - just a string",
    "optional_produces:\n  - Bad_Name\n  - ok-name",
    "required_sections:\n  - Summary\n  - \"  \"",
    "for_each: unit-of-work\nproduces_kinds:\n  requirements: [service]\n  requirements-analysis-questions: [ui]",
]

cases = []


# A case is named by its kind and its place among the cases of that kind, so a kind's cases keep their names when
# another kind gains or loses some.
counted = {}


def add(kind, **fields):
    counted[kind] = counted.get(kind, 0) + 1
    cases.append({"id": f"{kind}-{counted[kind] - 1:05d}", "kind": kind, **fields})


def read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def split(raw):
    m = FENCE.match(raw)
    return m.group(1) if m else None


def char_fuzz(text, edits):
    chars = list(text)
    for _ in range(edits):
        op = rng.choice("idr")
        pos = rng.randrange(len(chars) + 1) if chars else 0
        if op == "i" or not chars:
            chars.insert(pos, rng.choice(TRICKY))
        elif op == "d":
            chars.pop(min(pos, len(chars) - 1))
        else:
            chars[min(pos, len(chars) - 1)] = rng.choice(TRICKY)
    return "".join(chars)


def mutate_stage(block):
    lines = block.split("\n")
    choice = rng.randrange(16)
    if choice == 0:
        return "\r\n".join(lines)
    if choice == 1:
        return "\n".join(line.replace("  ", "\t", 1) for line in lines)
    if choice == 2:
        return "\n".join(line + rng.choice(["  ", "\t", "  ", ""]) for line in lines)
    if choice == 3 and len(lines) > 1:
        lines.pop(rng.randrange(len(lines)))
    elif choice == 4:
        idx = rng.randrange(len(lines))
        lines.insert(idx, lines[idx])
    elif choice == 5 and len(lines) > 1:
        a, b = rng.randrange(len(lines)), rng.randrange(len(lines))
        lines[a], lines[b] = lines[b], lines[a]
    elif choice == 6:
        lines.insert(rng.randrange(len(lines) + 1), rng.choice(["", "  ", "# comment", "\t"]))
    elif choice in (7, 8):
        key = rng.choice(KEYS)
        value = rng.choice(SCALARS)
        hit = [i for i, line in enumerate(lines) if line.startswith(key + ":")]
        if hit:
            lines[hit[0]] = f"{key}:{rng.choice([' ', '', '  ', chr(9)])}{value}"
        else:
            lines.insert(rng.randrange(len(lines) + 1), f"{key}: {value}")
    elif choice == 9:
        key = rng.choice(LIST_KEYS)
        form = rng.choice(["{k}: [a, b-c, \"d\"]", "{k}: []", "{k}: [a, b", "{k}:\n  - a\n  -b\n  - c", "{k}: scalar",
                           "{k}:\n  - \"q\"\n  - 'r'\n  - ", "{k}:\n- flush", "{k}: [a] # tail", "{k}: [a] tail",
                           "{k}:\n  - a\n\n  - b"])
        lines = [line for line in lines if not line.startswith(key + ":")]
        lines.insert(rng.randrange(len(lines) + 1), form.format(k=key))
    elif choice == 10:
        key = rng.choice(EXTRA_KEYS)
        lines.insert(rng.randrange(len(lines) + 1), f"{key}: {rng.choice(SCALARS)}")
    elif choice in (11, 12):
        block_text = rng.choice(BLOCKS)
        head = block_text.split(":", 1)[0].split("\n")[-1]
        lines = [line for line in lines if not line.startswith(head + ":")]
        lines.append(block_text)
    elif choice == 13:
        lines.insert(rng.randrange(len(lines) + 1),
                     rng.choice(["mode: pipeline", "mode: mob", "reviewer: aidlc-nobody-agent",
                                 "lead_agent: aidlc-ghost-agent", "support_agents: [aidlc-product-agent]",
                                 "mode: pipeline\nsupport_agents: [aidlc-product-agent, aidlc-product-agent]",
                                 "review_class: adversarial", "reviewer_max_iterations: 3",
                                 "review_artifact: traceability", "review_artifact: not-produced"]))
    else:
        return char_fuzz(block, rng.randrange(1, 6))
    return "\n".join(lines)


agents = sorted(os.path.basename(p)[:-3] for p in glob.glob(os.path.join(core, "agents", "*.md")))
stage_files = sorted(glob.glob(os.path.join(core, "aidlc-common", "stages", "*", "*.md")))
sensor_files = sorted(glob.glob(os.path.join(core, "sensors", "*.md")))
rule_files = sorted(glob.glob(os.path.join(core, "memory", "**", "*.md"), recursive=True))

# Every real stage file, whole, against the real agent roster.
for path in stage_files:
    add("stage", raw=read(path), agents=agents)

# Mutated stage frontmatter. Bodies are dropped: no reader looks past the fence.
for path in stage_files:
    block = split(read(path))
    for _ in range(scale):
        mutated = mutate_stage(block)
        for _ in range(rng.choice([0, 0, 1, 2])):
            mutated = mutate_stage(mutated)
        fields = {"raw": f"---\n{mutated}\n---\n"}
        if rng.random() < 0.8:
            fields["agents"] = agents
        add("stage", **fields)

# Documents that are barely stage files at all.
MINIMAL = ("slug: s\nphase: inception\nexecution: ALWAYS\ncondition: c\nlead_agent: orchestrator\n"
           "support_agents: []\nmode: inline\nproduces: []\nconsumes: []\nrequires_stage: []\ninputs: i\noutputs: o")
for raw in ["", "---", "---\n---\n", "---\n\n---\n", "no fence at all", "---\nslug: s\n", "﻿---\nslug: s\n---\n",
            "---\r\nslug: s\r\n---\r\n", f"---\n{MINIMAL}\n---\n", f"---\n{MINIMAL}\n---", f"\n---\n{MINIMAL}\n---\n",
            f"---\n{MINIMAL}\n--- trailing", f"---\n{MINIMAL}\n----\n"]:
    add("stage", raw=raw)
for _ in range(scale * 12):
    add("stage", raw=f"---\n{char_fuzz(MINIMAL, rng.randrange(1, 9))}\n---\n")
for block_text in BLOCKS:
    add("stage", raw=f"---\n{MINIMAL}\n{block_text}\n---\n")
    add("stage", raw=f"---\n{block_text}\n{MINIMAL}\n---\n")

# Sensor manifests: real, then mutated.
for path in sensor_files:
    stem = os.path.basename(path)[len("aidlc-"):-3]
    raw = read(path)
    add("sensor", raw=raw, filename_id=stem)
    add("sensor", raw=raw, filename_id=stem + "-other")
    block = split(raw)
    for _ in range(scale * 3):
        choice = rng.randrange(4)
        if choice == 0:
            mutated = char_fuzz(block, rng.randrange(1, 6))
        elif choice == 1:
            lines = block.split("\n")
            lines.pop(rng.randrange(len(lines)))
            mutated = "\n".join(lines)
        elif choice == 2:
            key = rng.choice(["id", "kind", "command", "default_severity", "description", "category", "fire_on",
                              "matches", "timeout_seconds"])
            lines = [line for line in block.split("\n") if not line.startswith(key + ":")]
            lines.insert(rng.randrange(len(lines) + 1), f"{key}: {rng.choice(SCALARS + ['12abc', 'gate', 'blocking'])}")
            mutated = "\n".join(lines)
        else:
            mutated = block.replace("\n", "\r\n")
        add("sensor", raw=rng.choice(["", "﻿"]) + f"---\n{mutated}\n---\n", filename_id=stem)

# Method files: the real ones carry no frontmatter; the rest is synthetic.
for path in rule_files:
    add("rule", raw=read(path))
RULE_VALUES = ["feedforward-only", "aidlc-linter", "linter", '"aidlc-x"', "", "active", "deprecated", "draft", "Active",
               "2026-02-28", "2024-02-29", "2026-02-29", "2026-13-01", "2026-00-10", "2026-04-31", "26-01-01",
               "2026-1-1", "0000-01-01", "9999-12-31", "2026-06-30 # note", ">"]
for _ in range(scale * 20):
    lines = [f"{key}:{rng.choice([' ', '', '  '])}{rng.choice(RULE_VALUES)}"
             for key in rng.sample(["pairing", "status", "stale_after", "other"], rng.randrange(0, 5))]
    raw = "---\n" + "\n".join(lines) + "\n---\nbody\n"
    if rng.random() < 0.3:
        raw = char_fuzz(raw, rng.randrange(1, 4))
    add("rule", raw=rng.choice(["", "", "﻿"]) + raw)

# The two primitive readers: on text built only from tricky characters, and on
# well-formed values with a few characters disturbed.
PRIMITIVE_SHAPES = ["{k}: value", "{k}: \"v w\"", "{k}: 'v'", "{k}:\nnext: 1", "{k}: >\n  folded", "{k}:   v   ",
                    "{k}:\n  - a\n  - b", "{k}:\n  - \"a\"\n  - 'b'\nnext: 1", "{k}: [a, b]", "{k}: [\"a,b\", c] # t",
                    "{k}:\n\t- a\n\t- b", "{k}:  \n  - a\n  -  b  ", "{k}:\r\n  - a\r\n  - b\r\n", "{k}: [a, 'b]",
                    "{k}:\n  - a\n\n  - b", "{k}: []", "{k}:\n  - - a\n  - b: c"]
for _ in range(scale * 120):
    key = rng.choice(["k", "key", "a"])
    lead = rng.choice(["", "", "x: 1\n", " ", "\n"])
    tail = rng.choice(["", "", "\nb: 2", "\n  - z", "\n"])
    if rng.random() < 0.5:
        text = f"{key}:" + "".join(rng.choice(TRICKY) for _ in range(rng.randrange(0, 14)))
    else:
        text = char_fuzz(rng.choice(PRIMITIVE_SHAPES).format(k=key), rng.randrange(0, 4))
    add(rng.choice(["scalar", "list"]), fm=f"{lead}{text}{tail}", key=key)

# Collation, over printable ASCII, where focus claims to reproduce
# localeCompare exactly. Half the pairs differ only by case or by one
# character, which is where the collation's levels matter.
PRINTABLE = "".join(chr(c) for c in range(0x20, 0x7F))
IDENT = "abcXYZ019-._+@/"
for _ in range(scale * 60):
    alphabet = rng.choice([PRINTABLE, IDENT, IDENT])
    a = "".join(rng.choice(alphabet) for _ in range(rng.randrange(0, 7)))
    roll = rng.random()
    if roll < 0.25:
        b = "".join(c.swapcase() if rng.random() < 0.4 else c for c in a)
    elif roll < 0.5 and a:
        at = rng.randrange(len(a))
        b = a[:at] + rng.choice(alphabet) + a[at + 1:]
    elif roll < 0.6:
        b = a + rng.choice(alphabet)
    else:
        b = "".join(rng.choice(alphabet) for _ in range(rng.randrange(0, 7)))
    add("collate", a=a, b=b)

# Numbers: parsing, printing, fixed-point rounding (ties included) and
# Math.round, on text a command line or a JSON file could carry.
NUMBER_TEXT = ["0", "-0", "1", "1.0", "0.30", "0.125", "0.375", "0.625", "0.875", "-0.125", "2.5", "-2.5", "0.5",
               "-0.5", "1.005", "0.995", "9.999", "20.499999999999996", "62.74999999999999", "0.49999999999999994",
               "1e21", "1e20", "1e-6", "1e-7", "1.5e22", "123456789012345680000", "5e-324", "1.7976931348623157e308",
               "", " ", " 12 ", "1.", ".5", "+.5e1", "-1e-2", "0x1f", "0b101", "0o17", "Infinity", "-Infinity", "abc",
               "1,5", "1e", ".", "+", "inf", "nan", "NaN", "1_000", "0x", "-0x1f", "1 2", "1e+", "--1", "0.1", "0.2",
               "0.7", "100", "1e3", "12345.6789", "0.000001234", "4.35", "4.345", "8.575", "1.45", "-1.45"]
for text in NUMBER_TEXT:
    for digits in (0, 2, 9):
        add("num", text=text, digits=digits)
for _ in range(scale * 40):
    roll = rng.random()
    if roll < 0.35:
        text = f"{rng.randrange(0, 101) / 100}"
    elif roll < 0.55:
        text = f"{rng.randrange(-4000, 4000) / rng.choice([8, 16, 32, 64, 1000])}"
    elif roll < 0.75:
        text = repr(rng.uniform(-1000, 1000))
    elif roll < 0.9:
        text = repr(rng.uniform(0, 1) * 10 ** rng.randrange(-12, 25))
    else:
        text = str(rng.randrange(-10**18, 10**18))
    add("num", text=text, digits=rng.choice([0, 1, 2, 2, 2, 3, 9]))

# Dependency cycles and topological order on small random graphs.
for _ in range(scale * 25):
    size = rng.randrange(1, 8)
    slugs = [f"s{i}" for i in range(size)]
    stages = []
    for index, slug in enumerate(slugs):
        deps = [rng.choice(slugs + ["outside"]) for _ in range(rng.choice([0, 0, 1, 1, 2, 3]))]
        stages.append({"slug": slug, "number": f"{rng.randrange(0, 3)}.{rng.randrange(1, 12)}",
                       "requires_stage": deps})
    rng.shuffle(stages)
    add("cycles", stages=stages)

# Composed-scope records: well-formed, then damaged one way at a time.
BEGIN = ("<!-- BEGIN aidlc composed-scope-grid: generated by `aidlc engine graph compile` \u2014 reshape the plan "
         "through /aidlc compose, not by editing here -->")
END = "<!-- END aidlc composed-scope-grid -->"
SCOPE_NAMES = ["spike", "Zeta+v2", "2024", "a.b_c@d", "x", "feature", "not a name", "-lead", "", "caf\u00e9"]
ACTIONS = ['"EXECUTE"', '"SKIP"', '"EXECUTE"', '"SKIP"', '"MAYBE"', "1", "null", "true", '["EXECUTE"]']


def make_record():
    name = rng.choice(SCOPE_NAMES[:5]) if rng.random() < 0.7 else rng.choice(SCOPE_NAMES)
    prose = rng.choice(["# Plan\n\nProse.\n", "# Plan\n", "", "Text\n\n\n\n", "No newline at end",
                        "```json\n{\"stages\": {\"x\": \"EXECUTE\"}}\n```\n", "## Stage Grid\n\n- a\n"])
    head = rng.choice(["---\nname: {n}\ndepth: Minimal\n---\n\n", "---\nname:   {n}  \n---\n", "---\ndepth: x\n---\n",
                       "---\nname: \"{n}\"\n---\n\n", "", "---\r\nname: {n}\r\n---\r\n"]).replace("{n}", name)
    keys = rng.sample(["code-generation", "build-and-test", "10", "2", "state-init", "a b", "A"], rng.randrange(0, 5))
    cells = ", ".join(f'"{k}": {rng.choice(ACTIONS[:4]) if rng.random() < 0.85 else rng.choice(ACTIONS)}' for k in keys)
    grid = rng.choice(['{{"stages": {{{c}}}}}', '{{\n  "stages": {{\n    {c}\n  }}\n}}', '{{"stages": {{{c}}}, "note": 1}}',
                       '{{"stages": [{c}]}}', '{{"cells": {{{c}}}}}', "{{ nope", "null", '"text"', "[]",
                       '{{"stages": null}}']
                      if rng.random() < 0.25 else ['{{"stages": {{{c}}}}}', '{{\n  "stages": {{\n    {c}\n  }}\n}}']
                      ).format(c=cells)
    fence = rng.choice(["```json\n{g}\n```", "```json\n{g}\n```", "```json  \n{g}\n```", "```\n{g}\n```",
                        "```json\n{g}```", "```JSON\n{g}\n```", "{g}", "```json\r\n{g}\r\n```"]).replace("{g}", grid)
    region = rng.choice(["{b}\n\n{f}\n\n{e}\n", "{b}\n\n{f}\n\n{e}\n", "{b}\n{f}\n{e}", "{b}{f}{e}",
                         "{e}\n{f}\n{b}\n", "{b}\n{f}\n", "{f}\n{e}\n", "{b}\n{f}\n{e}\n{b}\n{e}\n",
                         "{b}\n{f}\n{e}\n{e}\n", "{b}\n{b}\n{f}\n{e}\n", "{f}\n", "{b}\n\n{e}\n"]
                        if rng.random() < 0.3 else ["{b}\n\n{f}\n\n{e}\n"])
    region = region.replace("{b}", BEGIN).replace("{e}", END).replace("{f}", fence)
    return f"{head}{prose}{rng.choice(['', chr(10), chr(10) * 3])}{region}"


for _ in range(scale * 40):
    body = make_record()
    if rng.random() < 0.1:
        body = char_fuzz(body, rng.randrange(1, 3))
    add("record", body=body)

# Folding composed scopes back into a freshly transposed grid.
FOLD_NAMES = ["spike", "legacy", "Zeta+v2", "2024", "7", "feature", "bugfix", "not a name", "alpha", "a.b"]


def column():
    roll = rng.random()
    if roll < 0.75:
        return {"stages": {k: rng.choice(["EXECUTE", "SKIP"]) for k in rng.sample(["a", "b", "10", "2", "c"], 3)}}
    return rng.choice([{"stages": None}, {"stages": []}, {"cells": {}}, {"stages": {}, "note": 1}, "text", None, 3,
                       [], {"stages": "x"}])


for _ in range(scale * 40):
    records = {name: {k: rng.choice(["EXECUTE", "SKIP"]) for k in rng.sample(["a", "b", "10", "2", "c"], 3)}
               for name in rng.sample(FOLD_NAMES, rng.randrange(0, 4))}
    disk = {name: column() for name in rng.sample(FOLD_NAMES, rng.randrange(0, 5))}
    on_disk = rng.choice([json.dumps(disk)] * 6 + [None, "", "{ nope", "[]", "null", '"text"'])
    stock = rng.sample(["feature", "bugfix", "2024", "alpha"], rng.randrange(0, 4))
    installed = rng.sample(FOLD_NAMES, rng.randrange(0, len(FOLD_NAMES) + 1))
    fresh = {name: {"stages": {"a": "EXECUTE", "b": "SKIP"}} for name in sorted(stock)}
    add("foldback", records=records, on_disk=on_disk, stock=stock, installed=installed, fresh=fresh)

# A proposal's scopeSettings member.
SETTING_KEYS = ["sensors", "learnings", "summary_confirmation", "plan_approval", "collaborators", "review_cap"]
SETTING_VALUES = ["on", "off", "on", "off", "adversarial", "advisory", "none", "ON", "", 1, True, None, ["on"],
                  {"a": 1}, 0.5]
for raw in [None, [], "on", 3, {}, {key: "on" for key in SETTING_KEYS}]:
    add("settings", raw=raw)
for _ in range(scale * 30):
    raw = {}
    for key in rng.sample(SETTING_KEYS + ["extra", "Sensors", "10"], rng.randrange(0, 9)):
        if key == "review_cap" and rng.random() < 0.7:
            raw[key] = rng.choice(["adversarial", "advisory", "none"])
        elif rng.random() < 0.8:
            raw[key] = rng.choice(["on", "off"])
        else:
            raw[key] = rng.choice(SETTING_VALUES)
    add("settings", raw=raw)

# Guard Policy declarations in a memory file. "guard" cases are plain
# Markdown; "guardwild" cases add what hides text from a reader: fences, HTML
# blocks, comments and code spans that run over lines. One construct is left
# out, a code span opened after an escaped backtick (``a \` b ` ... ` c``):
# upstream's analysis does not see that span and focus does (it is a
# `markdown` deviation, declared in crates/focus-graph/src/guard_memory.rs).
MODES = ["Mode: strict", "- Mode: relaxed", "* **Mode**: off", "**Mode:** strict", "mode :   STRICT  ",
         "Mode: `off`", "- Mode: lenient", "Mode:", "Mode:\n  strict", "- Mode:\n  relaxed\n  wrapped",
         "Mode: strict\nMethodology: tdd", "  Mode: off", "Mode strict", "Modes: strict", "> Mode: strict",
         "1. Mode: strict", "+ Mode: strict", "- [ ] Mode: strict",
         "Mode: strict # really", "Ordering: x\nMode: off", "Mode:\n\n  strict", "- Mode: strict\n- Other: x",
         "Mode:\n   relaxed\n   - item", "MODE: Off", "Mode: *strict*", "Mode: _relaxed_", "Mode: off.",
         "Mode:   \n  \n", "Mode: strict\n  and more", " Mode: strict", "   - Mode: strict"]
PLAIN_BLOCKS = ["Some prose here.", "Two lines\nof prose.", "- a list item\n- another", "> a quote",
                "A `code span` and `another <tag>` here.", "| a | b |\n|---|---|\n| 1 | 2 |", "1. first\n2. second",
                "Text with *emphasis* and **strong**.", "A line with a trailing colon:", "key: value",
                "<!-- a comment -->", "<!-- Mode: strict, relaxed, or off. -->", "<!-- multi\nline\ncomment -->",
                "<!-- hides\n## Guard Policy\nMode: strict\n-->", "<!-- hides\nMode: strict\n--> after it",
                "<!-- c --> Mode: strict", "<!----> empty", "  indented two", "   indented three", "---",
                "Setext heading\n===", "### Deeper heading", "# Top heading", "\\* not a list"]
WILD_BLOCKS = ["```\ncode\nMode: strict\n```", "```md\n## Guard Policy\nMode: strict\n```", "~~~\nMode: off\n~~~",
               "    indented code\n    Mode: strict", "\tMode: strict", "<div>\nMode: strict\n</div>",
               "text <!-- inline\nMode: strict\n--> more", "a `span that\nMode: strict\nends` here",
               "<!-->\nMode: strict", "<details>\n\nMode: relaxed\n\n</details>", "``Mode: strict``",
               "text <b>bold</b>", "<!-- c --> <!-- d --> Mode: off", "-  list\n\n       Mode: strict",
               "<?php\nMode: strict\n?>", "a \\` b\nMode: strict\n\\` c", "  <!-- indented comment\nMode: off\n-->",
               "> quote\n> ```\n> Mode: strict\n> ```", "<![CDATA[\nMode: strict\n]]>", "``` unclosed fence", "Mode: strict <-- an arrow"]
HEADINGS = ["## Guard Policy", "## Guard Policy", "## Guard Policy", "## Change Control", "## Guard Policy  ",
            "##  Guard Policy", "## Guard policy", "### Guard Policy", " ## Guard Policy", "## Guard Policy:",
            "## Deployment", "## Other"]


def memory_file(wild):
    parts = []
    for _ in range(rng.randrange(1, 7)):
        roll = rng.random()
        if roll < 0.3:
            section = [rng.choice(HEADINGS)]
            for _ in range(rng.randrange(0, 4)):
                pool = rng.random()
                if pool < 0.45:
                    section.append(rng.choice(MODES))
                elif wild and pool < 0.65:
                    section.append(rng.choice(WILD_BLOCKS))
                else:
                    section.append(rng.choice(PLAIN_BLOCKS))
            parts.append(rng.choice(["\n\n", "\n", "\n\n"]).join(section))
        elif wild and roll < 0.5:
            parts.append(rng.choice(WILD_BLOCKS))
        elif roll < 0.6:
            parts.append(rng.choice(MODES))
        else:
            parts.append(rng.choice(PLAIN_BLOCKS))
    text = rng.choice(["\n\n", "\n\n", "\n"]).join(parts) + rng.choice(["\n", "", "\n\n"])
    if rng.random() < 0.1:
        text = text.replace("\n", "\r\n")
    if rng.random() < 0.05:
        text = "\ufeff" + text
    return text


for path in rule_files:
    add("guard", content=read(path))
for _ in range(scale * 150):
    add("guard", content=memory_file(False))
for _ in range(scale * 100):
    add("guardwild", content=memory_file(True))

# --------------------------------------------------------------------------
# The audit ledger: writing an entry, and finding entries and fields again.
# Generated after everything above, so earlier cases keep their ids.
# --------------------------------------------------------------------------

EVENT_TYPES = re.findall(r'"([A-Z_]+)"', read(os.path.join(core, "tools", "aidlc-audit.ts"))
                         .split("const VALID_EVENT_TYPES = new Set([")[1].split("]);")[0])

# `{P}` stands for the project's own location, which each side fills in.
# `__proto__` is never a field name here: assigned to a JavaScript object it
# sets the prototype instead of a field, which no caller relies on.
FIELD_KEYS = ["Stage", "Tool", "Note", "Bolt slug", "Timestamp", "Event", "A b.c_(d)/e-f", "Details (raw)", "1", "42",
              "9x", "x:y", "é", "with\nnewline", "", " lead", "trail ", "a*b", "constructor", "Workflow"]
FIELD_VALUES = ["", "code-generation", "  spaced  ", "{P}/src/main.rs", "at {P}", "{P}x", "{P}\\win\\path", "{P}\tnext",
                "see {P}/a and {P}/b", "a\r\nb", "a\rb", "a\nb", "a\u2028b\u2029c", "x\u0085y", "**Event**: HUMAN_TURN",
                "\n---\n## Forged\n**Event**: GATE_APPROVED", "é \U0001F600", "aidlc-state", "<project-dir>", "=", "a=b"]

for event_type in EVENT_TYPES:
    add("audit_entry", eventType=event_type, fields=[["Stage", "code-generation"], ["Note", "n"]])
for _ in range(scale * 30):
    event_type = rng.choice(EVENT_TYPES) if rng.random() < 0.85 else rng.choice(
        ["NOPE", "stage_started", "", "STAGE_STARTED ", " STAGE_STARTED", "Stage Start", "__proto__", "toString"])
    # Mostly names the ledger accepts, so that most entries get as far as being written.
    fields = [[rng.choice(FIELD_KEYS[:8]) if rng.random() < 0.8 else rng.choice(
                   FIELD_KEYS + [char_fuzz("Stage", rng.randrange(1, 3))]),
               rng.choice(FIELD_VALUES) if rng.random() < 0.8 else char_fuzz("value {P}/x", rng.randrange(1, 5))]
              for _ in range(rng.randrange(0, 5))]
    add("audit_entry", eventType=event_type, fields=[pair for pair in fields if pair[0] != "__proto__"])

QUERY_EVENTS = ["STAGE_STARTED", "STAGE_COMPLETED", "GATE_APPROVED", "A.B", "A+", "X", "BOLT_STARTED"]
SLUGS = ["one", "two", "o.e", "a-b"]
STAMPS = ["2026-10-09T16:22:42Z", "2026-10-09T16:22:43Z", "2026-10-08T23:59:59Z", "2026-10-09T16:22:42Z", "1", "x",
          "2026-10-09T16:22:42.123Z", "é"]


def ledger_block(asked=None, asked_slug=None):
    """One block, mostly as the engine writes it and sometimes not; mostly about the event being asked for."""
    event = asked if asked and rng.random() < 0.65 else rng.choice(QUERY_EVENTS)
    slug = asked_slug if asked_slug and rng.random() < 0.7 else rng.choice(SLUGS)
    lines = ["", f"## {event.title()}"]
    if rng.random() < 0.9:
        lines.append(f"**Timestamp**:{rng.choice([' ', ' ', '', chr(9), '  '])}{rng.choice(STAMPS)}{rng.choice(['', '', ' tail'])}")
    lines.append(rng.choice([f"**Event**: {event}", f"**Event**: {event}", f"**Event**:{event}", f"**Event**: {event}  ",
                             f"**Event**: {event}\t", f"**Event**:\n{event}", f"**Event**: {event}x", f"- **Event**: {event}",
                             f"**event**: {event}", f"**Event**: {event}\n**Event**: X"]))
    if rng.random() < 0.6:
        lines.append(rng.choice([f"**Bolt slug**: {slug}", f"**Bolt slug**: {slug}", f"**Bolt slug**:{slug} ",
                                 f"- **Bolt slug**: {slug}", f"**Bolt slug**: {slug}x"]))
    if rng.random() < 0.5:
        lines.append(rng.choice(["**Stage**: code-generation", "- **Stage**:  spaced  ", "**Stage**:", "**Note**: a\\nb",
                                 "**Stage**: first\n**Stage**: second", "**Details (raw)**: x", "plain line"]))
    lines.append("")
    return "\n".join(lines)


def ledger(asked, asked_slug):
    blocks = [ledger_block(asked, asked_slug) for _ in range(rng.randrange(0, 7))]
    text = "# AI-DLC Audit Log\n" + rng.choice(["\n---\n", "\n---\n", "\n---\n", "\n--- \n", "\n----\n", "---\n"]).join(blocks)
    roll = rng.random()
    if roll < 0.15:
        text = text.replace("\n", "\r\n")
    elif roll < 0.3:
        text = char_fuzz(text, rng.randrange(1, 6))
    return text


for _ in range(scale * 40):
    asked = rng.choice(QUERY_EVENTS)
    asked_slug = rng.choice(SLUGS) if rng.random() < 0.4 else None
    fields = {"audit": ledger(asked, asked_slug), "event": asked}
    if asked_slug:
        fields["slug"] = asked_slug
    add("audit_find", **fields)
for _ in range(scale * 30):
    block = ledger_block() if rng.random() < 0.8 else char_fuzz(ledger_block(), rng.randrange(1, 5))
    add("audit_field", block=block,
        name=rng.choice(["Event", "Event", "Timestamp", "Timestamp", "Bolt slug", "Stage", "Note", "Details (raw)",
                         "event", "", "Sta"]))

STATE_LINES = ["- **Scope**: bugfix", "- **Scope**:", "- **Scope**:   ", "- **Scope**:\tfeature\t", "**Scope**: bare",
               "  - **Scope**: indented", "- **Depth (x)**: standard", "- **Depth**: standard # note", "- **Scope**: second",
               "- **scope**: lower", "-  **Scope**: two spaces", "- **Scope** : spaced colon", "# heading", ""]
for _ in range(scale * 30):
    lines = [rng.choice(STATE_LINES) for _ in range(rng.randrange(0, 7))]
    content = rng.choice(["\n", "\n", "\r\n", "\r", "\u2028"]).join(lines)
    if rng.random() < 0.25:
        content = char_fuzz(content, rng.randrange(1, 5))
    add("bullet_field", content=content,
        field=rng.choice(["Scope", "Scope", "Scope", "Depth", "Depth (x)", "scope", "", "Sc.pe", "Scope**"]))

for _ in range(scale * 20):
    add("unsafe_line", value="".join(rng.choice(TRICKY + ["\x00", "\x1f", "\x7f", "\x20", "\x80", "word"])
                                     for _ in range(rng.randrange(0, 8))))

FIELD_ARGS = ["--field", "--field", "--field", "Stage=code-generation", "Note=a=b", "=empty-key", "novalue", "1=one",
              "42=answer", "Stage=again", "b=", "--field=inline", "--other", "x", "é=é", "constructor=c"]
for _ in range(scale * 20):
    args = []
    for _ in range(rng.randrange(0, 6)):
        if rng.random() < 0.75:
            args.append("--field")
        args.append(rng.choice(FIELD_ARGS))
    add("field_args", args=args)

# --------------------------------------------------------------------------
# Which record a command acts on: a project as a set of files, a selector, and
# what the environment says about the caller.
#
# Left out on purpose: backslashes in names (a separator on Windows only, so
# the answer depends on the platform replaying the corpus), a delegated
# worktree's marker and a process-to-session map (focus refuses both).
# --------------------------------------------------------------------------

RECORDS = ["add-login-1a2b3c4d", "fix-logout-9f8e7d6c", "260101-tidy", "undefined-abc", "x", "5-ab"]
STATUSES = ["in-flight", "complete", "archived", "archived", " Archived ", "ARCHIVED\n", "archive", ""]


def registry_row(record):
    slug, _, tail = record.rpartition("-")
    uuid = "00000000-0000-0000-0000-0000" + tail.rjust(8, "0")
    status = rng.choice(STATUSES)
    return rng.choice([
        {"uuid": uuid, "slug": slug, "status": status},
        {"uuid": uuid, "slug": slug, "status": status},
        {"uuid": uuid, "slug": slug, "dirName": record, "status": status},
        {"uuid": "unrelated", "slug": "renamed", "dirName": record, "status": status},
        {"uuid": uuid.upper(), "slug": slug, "status": status},
        {"uuid": "ffffffff-0000-0000-0000-00000000" + tail[-4:].rjust(4, "0"), "slug": slug, "status": status},
        {"uuid": uuid, "slug": slug},
        {"uuid": uuid, "slug": slug, "status": 1},
        {"uuid": 5, "slug": slug, "status": status},
        {"slug": slug, "status": status},
        {"uuid": uuid, "slug": 5, "status": status},
        {"uuid": uuid, "slug": [slug], "status": status},
        {"uuid": uuid, "slug": slug, "dirName": 0, "status": status},
        {"uuid": uuid, "slug": slug, "dirName": 7, "status": status},
        {"uuid": uuid, "status": status},
        None, 7, "text", [], True,
    ])


def selection_case():
    files = {}
    spaces = ["default"] + (["payments"] if rng.random() < 0.5 else [])
    held = {}
    for space in spaces:
        base = f"aidlc/spaces/{space}/intents"
        records = rng.sample(RECORDS, rng.choice([0, 1, 1, 1, 1, 2, 2, 3]))
        held[space] = records
        for record in records:
            name = "aidlc-state.md" if rng.random() < 0.9 else "notes.md"
            files[f"{base}/{record}/{name}"] = "state\n"
        roll = rng.random()
        if roll < 0.55:
            rows = [registry_row(record) for record in records if rng.random() < 0.85]
            if rng.random() < 0.2:
                rows.insert(rng.randrange(len(rows) + 1), registry_row(rng.choice(RECORDS)))
            files[f"{base}/intents.json"] = json.dumps(rows)
        elif roll < 0.65:
            files[f"{base}/intents.json"] = rng.choice(["not json", '{"uuid": "x"}', "[]", "null", "\ufeff[]"])
        roll = rng.random()
        if roll < 0.3 and records:
            files[f"{base}/active-intent"] = rng.choice(["{}", "{}\n", "  {}  \n"]).format(rng.choice(records))
        elif roll < 0.4:
            files[f"{base}/active-intent"] = rng.choice(["gone-00000000", "", "  \n", "two words", "."])
        elif roll < 0.47:
            files[f"{base}/active-intent"] = "../other"
            if rng.random() < 0.7:
                files[f"aidlc/spaces/{space}/other/aidlc-state.md"] = "state\n"
    if rng.random() < 0.45:
        files["aidlc/active-space"] = rng.choice(["payments", "payments\n", " payments ", "nope", "Bad Name", "default", ""])

    # Mostly a space that has a record, so that most bindings name a real one.
    space = rng.choice([name for name in spaces if held[name]] or spaces)
    record = rng.choice(held[space]) if held[space] else "nothing-00000000"
    if rng.random() < 0.45:
        binding = rng.choice([
            {"space": space, "intent": record, "boundAt": "2026-10-09T16:22:42Z", "source": "create"},
            {"space": space, "intent": record, "boundAt": "2026-10-09T16:22:42Z", "source": "switch"},
            {"space": space, "intent": record, "boundAt": "2026-10-09T16:22:42Z", "source": "cursor"},
            {"space": space, "intent": record, "boundAt": "2026-10-09T16:22:42Z"},
            {"space": space, "intent": record, "boundAt": "2026-10-09T16:22:42Z"},
            {"space": space, "intent": record, "boundAt": "2026-10-09T16:22:42Z", "source": "made-up"},
            {"space": space, "intent": None, "boundAt": "t", "source": "archive"},
            {"space": space, "intent": "gone-00000000", "boundAt": "t"},
            {"space": "Bad Name", "intent": record, "boundAt": "t"},
            {"space": space, "intent": record, "boundAt": ""},
            {"space": space, "intent": record},
            {"space": space, "boundAt": "t"},
            {"space": space, "intent": " " + record, "boundAt": "t"},
            {"space": space, "intent": 5, "boundAt": "t"},
            [space, record], "text", None,
        ])
        files["aidlc/.aidlc-sessions/s1.binding.json"] = rng.choice([json.dumps(binding)] * 9 + ["{ nope"])

    selector = {}
    if rng.random() < 0.35:
        selector["space"] = rng.choice(spaces + spaces + ["zz", "../x", ".", "a/b", ""])
    if rng.random() < 0.3:
        selector["intent"] = rng.choice(RECORDS[:3] + [record, "nope", "", "a/b", ".."])
    if rng.random() < (0.7 if "aidlc/.aidlc-sessions/s1.binding.json" in files else 0.2):
        selector["sessionId"] = rng.choice(["s1", "s1", "s1", "s1", "s2", "-bad", "has space", ""])
    fields = {"files": files, "selector": selector}
    if rng.random() < 0.25:
        fields["override"] = {"id": rng.choice(["s1", "s1", "s2", "bad id"]), "payload": rng.random() < 0.5}
    return fields


for _ in range(scale * 80):
    add("selection", **selection_case())

# --------------------------------------------------------------------------
# Several shards read as one ledger, and a record's ledger on disk.
#
# A shard is written here as the engine writes one (a title, then blocks that
# each end in a rule), with the departures a reader has to survive: notes,
# rows without a timestamp or an event, a row repeated in its own file, and
# files that are copies of one another, whole, cut short, grown or diverged.
#
# `{H}` in a path or in the clone file is the name of the machine answering.
# Left out on purpose: links (a platform's to make), a unit claim (focus
# refuses it), and backslashes in names.
# --------------------------------------------------------------------------

ROW_STAMPS = ["2026-10-09T16:22:42Z", "2026-10-09T16:22:42Z", "2026-10-09T16:22:43Z", "2026-10-09T16:23:00Z",
              "2026-10-08T23:59:59Z"]
NOTE_HEADINGS = ["## A note", "##  Spaced heading ", "## Decision", "##", "### Deeper", "##Tight", "## é"]
SHARD_NAMES = ["laptop-0123456789ab.md", "laptop-0123456789ab 2.md", "desktop-ffffffffffff.md", "old-name-abc123.md",
               "build-01-abc123.md", "copy of laptop.md", "Laptop-ABC.md", "notes.md", "a-b.md", "-x-1.md"]


def shard_row():
    """One block of a shard, without the rule that ends it."""
    stamp = rng.choice(ROW_STAMPS)
    event = rng.choice(QUERY_EVENTS)
    roll = rng.random()
    if roll < 0.6:
        lines = ["", f"## {event.title()}", f"**Timestamp**: {stamp}", f"**Event**: {event}"]
        if rng.random() < 0.5:
            lines.append(rng.choice(["**Stage**: code-generation", "**Bolt slug**: one", "**Note**: a\\nb"]))
    elif roll < 0.82:
        at = rng.choice([f"**Timestamp**: {stamp}", f"**Timestamp**: {stamp}", f"- **Timestamp**: {stamp}"])
        lines = rng.choice([
            ["", rng.choice(NOTE_HEADINGS), at, "first line", "", "second line  "],
            ["", rng.choice(NOTE_HEADINGS), at],
            ["", rng.choice(NOTE_HEADINGS), "before the stamp", at, "after it"],
            ["", at, rng.choice(NOTE_HEADINGS), "stamp above the heading"],
            ["", "no heading", at],
            ["", "## One", "## Two", at, "text"],
            ["", "## One", at, f"**Timestamp**: {stamp}", "a second stamp"],
        ])
    else:
        lines = rng.choice([
            ["", f"## {event.title()}", f"**Event**: {event}"],
            ["", f"## {event.title()}", "**Timestamp**:", f"**Event**: {event}"],
            ["", f"## {event.title()}", f"**Timestamp**: {stamp}", "**Event**:"],
            ["", f"## {event.title()}", f"**Timestamp**: {stamp}", "**Event**:   "],
            ["", "just prose"],
            [""],
        ])
    lines.append("")
    return "\n".join(lines)


def shard_text():
    rows = [shard_row() for _ in range(rng.randrange(0, 5))]
    if rows and rng.random() < 0.15:
        rows.append(rng.choice(rows))
    return "# AI-DLC Audit Log\n" + "".join(row + "\n---\n" for row in rows)


def shard_set(count):
    """`count` shards for one directory, as [name, content]: some independent, some copies of an earlier one."""
    shards = []
    for name in rng.sample(SHARD_NAMES, count):
        if shards and rng.random() < 0.6:
            source = rng.choice(shards)[1]
            rows = source.split("\n---\n")
            roll = rng.random()
            if roll < 0.3:
                content = source
            elif roll < 0.5:
                content = "\n---\n".join(rows[:rng.randrange(1, len(rows) + 1)]) + rng.choice(["\n---\n", ""])
            elif roll < 0.75:
                content = source + "".join(shard_row() + "\n---\n" for _ in range(rng.randrange(1, 3)))
            elif roll < 0.85:
                content = source.replace("\n", "\r\n")
            elif roll < 0.93:
                content = source.replace("**Timestamp**: 2", "**Timestamp**: 1", 1)
            else:
                content = "\n---\n".join(rows[:1] + rows[2:])
        else:
            content = shard_text()
        shards.append([name, content])
    return shards


for _ in range(scale * 60):
    shards = shard_set(rng.choice([1, 2, 2, 2, 3, 3, 4]))
    names = [name for name, _ in shards]
    prefix = rng.choice(["", "audit/", "/project/aidlc/spaces/default/intents/x/audit/"])
    add("shard_read",
        shards=[{"shard": prefix + name, "content": content} for name, content in shards],
        own=rng.choice([None, None, names[0], rng.choice(names), rng.choice(names), "elsewhere-000000000000.md"]))

LEDGER_HOSTS = ["laptop", "desktop", "old-name", "build-01"]
CLONE_ID = "aidlc/.aidlc-clone-id"


def ledger_case():
    files, mtimes = {}, {}
    token = rng.choice(["abc123", "0123456789ab"])
    roll = rng.random()
    if roll < 0.3:
        pass
    elif roll < 0.55:
        files[CLONE_ID] = f"{token}\n{rng.choice(LEDGER_HOSTS + ['{H}'])}\n"
    elif roll < 0.85:
        files[CLONE_ID] = rng.choice([f"{token}\n", f"{token}\n", token, f"{token}\r\n", f" {token} \n\n",
                                      f"{token}\nBad Host\n", f"{token}\n-bad\n", f"\ufeff{token}\n",
                                      f"{token}\n" + "h" * 49 + "\n"])
    else:
        files[CLONE_ID] = rng.choice(["", "\n", "ABC123\nlaptop\n", "a" * 33 + "\nlaptop\n", "two words\nlaptop\n",
                                      f"{token}\r\nlaptop\r\n", f" {token} \n laptop \nthird\n", "\nlaptop\n"])
    spaces = ["default"] + (["payments"] if rng.random() < 0.35 else [])
    held = {}
    for space in spaces:
        base = f"aidlc/spaces/{space}/intents"
        records = rng.sample(RECORDS[:3], rng.choice([0, 1, 1, 1, 2]))
        held[space] = records
        for record in records:
            files[f"{base}/{record}/aidlc-state.md"] = "state\n"
        if records and rng.random() < 0.8:
            files[f"{base}/active-intent"] = rng.choice(records)
        for audit in [f"{base}/audit"] + [f"{base}/{record}/audit" for record in records]:
            roll = rng.random()
            if roll < 0.2:
                continue
            if roll < 0.25:
                files[audit] = "a file where a directory goes\n"
                continue
            shards = shard_set(rng.choice([1, 1, 2, 2, 3]))
            if rng.random() < 0.55:
                # A shard this clone's token names, under some host.
                host = rng.choice(LEDGER_HOSTS + ["{H}", "{H}", "Bad_Host"])
                # Often a copy of a neighbour, and often the shorter of the two: being this clone's own
                # is then the only thing that makes it the one to read.
                content = shard_text()
                if rng.random() < 0.6:
                    content = rng.choice(shards)[1]
                    rows = content.split("\n---\n")
                    if len(rows) > 2 and rng.random() < 0.6:
                        content = "\n---\n".join(rows[:rng.randrange(1, len(rows) - 1)]) + "\n---\n"
                shards.append([f"{host}-{token}.md", content])
            for name, content in shards:
                files[f"{audit}/{name}"] = content
            if rng.random() < 0.12:
                files[f"{audit}/folder.md/inner.txt"] = "a directory named like a shard\n"
            if rng.random() < 0.2:
                files[f"{audit}/README.txt"] = "not a shard\n"
    if rng.random() < 0.3:
        files["aidlc/active-space"] = rng.choice(spaces)
    for rel in files:
        if rel.endswith(f"-{token}.md"):
            mtimes[rel] = 1760000000 + rng.choice([0, 0, 60, 120])
    selector = {}
    space = rng.choice(spaces)
    roll = rng.random()
    if roll < 0.2:
        selector["space"] = space
    elif roll < 0.35 and held[space]:
        selector["intent"] = rng.choice(held[space])
    elif roll < 0.45 and held[space]:
        selector = {"space": space, "intent": rng.choice(held[space])}
    elif roll < 0.5:
        selector["space"] = rng.choice(["zz", "payments"])
    fields = {"files": files, "selector": selector, "mintFirst": rng.random() < 0.5}
    if mtimes:
        fields["mtimes"] = mtimes
    return fields


for _ in range(scale * 50):
    add("ledger", **ledger_case())

# --------------------------------------------------------------------------
# Settings files: one file checked, and the machine's, the project's and one
# person's merged.
#
# Left out on purpose, because the two JSON parsers do not agree on them and
# no settings file needs them: numbers too large for a double, and strings
# with half of a surrogate pair. A `release-base-url` is only ever one the two
# engines read alike (focus reads one spelling of a location; see its test).
# `ca-bundle` is only ever `/...` or relative: what else is absolute depends on
# the platform replaying the corpus.
# --------------------------------------------------------------------------

BYPASSES = ["AIDLC_SKIP_ARTIFACT_GUARD", "AIDLC_SKIP_REVISION_BACKSTOP", "AIDLC_SKIP_SUMMARY_CONFIRMATION_GUARD",
            "AIDLC_SKIP_HUMAN_PRESENCE_GUARD", "AIDLC_DISABLE_ENSEMBLE_EVIDENCE", "AIDLC_DISABLE_PLAN_APPROVAL_GUARD",
            "AIDLC_DISABLE_REVIEWER_SCOPE_HOOK", "AIDLC_DISABLE_REVIEW_FREEZE_HOOK", "AIDLC_DISABLE_USAGE_TRACKING",
            "AIDLC_DISABLE_SENSORS", "AIDLC_DISABLE_LEARNINGS", "AIDLC_DISABLE_SUMMARY_CONFIRMATION"]
FLAG_VARIABLES = ["AWS_AIDLC_DEFAULT_SCOPE", "AIDLC_USE_SWARM", "AIDLC_HOOK_DEBUG", "AIDLC_SENSOR_TIMEOUT_MS",
                  "AIDLC_QUESTION_RETENTION_DAYS"]
RELEASE_URLS = ["https://example.com", "https://releases.example.com:8443/aidlc/", "https://example.com/a///",
                "https://example.com/a/b%20c", "http://localhost:8080", "http://127.0.0.1/x", "https://10.0.0.1",
                "http://example.com", "https://user@example.com", "https://user:secret@example.com",
                "https://example.com/?q=1", "https://example.com/#top", "ftp://example.com", "example.com", "https://",
                "https://example.com:99999", "https://1.2.3.4.5", "https://256.1.1.1", "", 5, None, True]
EFFORTS = ["low", "medium", "high", "xhigh", "max"]


# How likely each value of the file being generated is to be an invalid one. Zero for about half of the files,
# so that half get past every check and the rest mostly fail at one.
ODDS = [0.0]


def odd(valid, *invalid):
    """Mostly a valid value, sometimes one of the invalid ones."""
    return rng.choice(invalid) if invalid and rng.random() < ODDS[0] else valid


def flags_section():
    flags = {"schemaVersion": odd(1, 2, "1", None, 1.5)}
    if rng.random() < ODDS[0]:
        del flags["schemaVersion"]
    if rng.random() < 0.4:
        flags["defaultScope"] = odd(rng.choice(["feature", "bugfix", "x-1", "a"]), "Feature", "", "1st", 5, None,
                                    "has space")
    if rng.random() < 0.4:
        flags["swarm"] = odd(rng.choice([True, False]), "true", 1, None)
    if rng.random() < 0.3:
        flags["hookDebug"] = odd(rng.choice([True, False]), 0, "no")
    if rng.random() < 0.4:
        flags["sensorTimeoutMs"] = odd(rng.choice([1, 900, 60000, 5.0, 1e3]), 0, -5, 1.5, "900", None, True)
    if rng.random() < 0.3:
        flags["questionRetentionDays"] = odd(rng.choice([1, 30, 365]), 0, 2.5, "30")
    if rng.random() < 0.55:
        names = rng.sample(BYPASSES, rng.randrange(0, 5))
        if names and rng.random() < 0.3:
            names.append(names[0])
        flags["bypasses"] = odd(names, names + ["AIDLC_DISABLE_COLLABORATORS"], names + [5], "AIDLC_DISABLE_SENSORS",
                                None, {"AIDLC_DISABLE_SENSORS": True}, names + ["aidlc_disable_sensors"])
    if rng.random() < ODDS[0]:
        flags[rng.choice(["unknown", "Swarm", "1", "bypass"])] = True
    return flags


def groups_section():
    groups = {}
    for name in rng.sample(["deciding", "reviewing", "writing-up"], rng.randrange(0, 4)):
        groups[name] = odd({"effort": rng.choice(EFFORTS)}, {"effort": "extreme"}, {}, {"effort": "low", "more": 1},
                           "low", None, {"effort": 5})
    if rng.random() < ODDS[0]:
        groups[rng.choice(["thinking", "Deciding", "2"])] = {"effort": "low"}
    return groups


def models_section():
    models = {"schemaVersion": odd(1, 2, "1")}
    if rng.random() < 0.4:
        models["preset"] = odd(rng.choice(["thorough", "balanced", "minimal"]), "fast", 5, None)
    if rng.random() < 0.5:
        models["groups"] = odd(groups_section(), [], None, "x")
    if rng.random() < 0.6:
        agents = {}
        for name in rng.sample(["architect", "reviewer", "qa-lead", "2", "10", "constructor", "x1"], rng.randrange(0, 4)):
            agent = {}
            if rng.random() < 0.6:
                agent["effort"] = odd(rng.choice(EFFORTS), "extreme", 5, None)
            if rng.random() < 0.6:
                agent["model"] = odd(
                    {harness: odd(rng.choice(["model-a", " model-b ", "m"]), "", "  ", 5, None)
                     for harness in rng.sample(["claude", "codex", "copilot", "cursor", "kiro", "kiro-ide", "opencode"],
                                               rng.randrange(0, 3))},
                    {"vscode": "m"}, [], "m", None)
            if rng.random() < ODDS[0]:
                agent["temperature"] = 1
            agents[name] = odd(agent, None, "x", [])
        if rng.random() < ODDS[0]:
            agents[rng.choice(["Architect", "-lead", "a_b", ""])] = {"effort": "low"}
        models["agents"] = odd(agents, [], None)
    if rng.random() < 0.35:
        profiles = {}
        for name in rng.sample(["fast", "careful", "3", "night-shift"], rng.randrange(0, 3)):
            profiles[name] = odd({"groups": groups_section()}, {}, {"groups": groups_section(), "more": 1},
                                 {"groups": None}, None, "x")
        if rng.random() < ODDS[0]:
            profiles["Bad Name"] = {"groups": {}}
        models["profiles"] = odd(profiles, [], None)
    if rng.random() < ODDS[0]:
        models[rng.choice(["default", "model"])] = "x"
    return models


def settings_object(layer):
    ODDS[0] = rng.choice([0.0, 0.0, 0.0, 0.04, 0.04, 0.1])
    settings = {"schemaVersion": odd(1, 2, "1", None, 0)}
    if rng.random() < ODDS[0] / 2:
        del settings["schemaVersion"]
    if rng.random() < 0.2:
        settings["$schema"] = odd("./aidlc-settings.schema.json", "", "   ", 5, None)
    if rng.random() < 0.6:
        settings["flags"] = odd(flags_section(), None, [], "x", 5)
    if rng.random() < 0.4:
        settings["models"] = odd(models_section(), None, [], "x")
    if rng.random() < (0.6 if layer == "machine" else 0.05):
        if rng.random() < 0.5:
            settings["update-check"] = odd(rng.choice([True, False]), "false", 0, None)
        if rng.random() < 0.5:
            settings["offline"] = odd(rng.choice([True, False]), "yes")
        if rng.random() < 0.6:
            settings["release-base-url"] = rng.choice(RELEASE_URLS[:7] if rng.random() < 0.6 else RELEASE_URLS)
        if rng.random() < 0.4:
            settings["ca-bundle"] = rng.choice(["/etc/ssl/ca.pem", "/etc/ssl/ca.pem", "/", "relative/ca.pem", "", 5,
                                                None])
    if rng.random() < ODDS[0]:
        settings[rng.choice(["flag", "Models", "plugins", "7"])] = {}
    return settings


def settings_raw(layer):
    roll = rng.random()
    if roll < 0.04:
        return rng.choice(["", "{", "nope", "[]", "null", "5", '"x"', "﻿{\"schemaVersion\":1}", "{} extra",
                           '{"schemaVersion":1,}'])
    if roll < 0.16:
        return rng.choice(['{"schemaVersion":1.0}', '{"schemaVersion":1e0}', '{"schemaVersion":1,"schemaVersion":2}',
                           '{"schemaVersion":2,"schemaVersion":1}',
                           '{"schemaVersion":1,"flags":{"schemaVersion":1.0,"sensorTimeoutMs":5.0}}',
                           '{"schemaVersion":1,"flags":{"schemaVersion":1,"sensorTimeoutMs":1e3,"questionRetentionDays":2e1}}',
                           '{"schemaVersion":1,"flags":{"schemaVersion":1,"sensorTimeoutMs":1.5e0}}',
                           '{"schemaVersion":1,"flags":{"schemaVersion":1,"sensorTimeoutMs":9007199254740993}}',
                           '{\n  "schemaVersion": 1,\n  "flags": { "schemaVersion": 1, "swarm": true }\n}\n',
                           # One of each refusal a generated file rarely reaches.
                           '{"schemaVersion":1,"models":{"schemaVersion":1,"groups":{"deciding":{"effort":"low","more":1}}}}',
                           '{"schemaVersion":1,"models":{"schemaVersion":1,"groups":{"deciding":{"effort":"low"},"thinking":{"effort":"low"}}}}',
                           '{"schemaVersion":1,"models":{"schemaVersion":1,"profiles":{"fast":{"groups":{},"more":1}}}}',
                           '{"schemaVersion":1,"models":{"schemaVersion":1,"profiles":{"Fast":{"groups":{}}}}}',
                           '{"schemaVersion":1,"models":{"schemaVersion":1,"profiles":{"fast":{}}}}',
                           '{"schemaVersion":1,"models":{"schemaVersion":1,"agents":{"architect":{"effort":"low","temperature":1}}}}',
                           '{"schemaVersion":1,"models":{"schemaVersion":1,"agents":{"architect":{"model":{"vscode":"m"}}}}}',
                           '{"schemaVersion":1,"models":{"schemaVersion":1,"agents":{"architect":{"model":{"claude":"  "}}}}}',
                           '{"schemaVersion":1,"models":{"schemaVersion":1,"agents":{"architect":{},"reviewer":{"model":{}}}}}',
                           '{"schemaVersion":1,"models":{"schemaVersion":1,"agents":{"10":{"effort":"low"},"b":{"effort":"max"},"2":{"effort":"high"}},"profiles":{"z":{"groups":{}},"1":{"groups":{}}}}}',
                           '{"schemaVersion":1,"flags":{"schemaVersion":1,"defaultScope":"1st"}}',
                           '{"schemaVersion":1,"flags":{"schemaVersion":1,"sensorTimeoutMs":0}}',
                           '{"schemaVersion":1,"flags":{"schemaVersion":1,"questionRetentionDays":-1}}',
                           '{"schemaVersion":1,"flags":{"schemaVersion":1,"zeta":1,"alpha":2,"3":true}}',
                           '{"schemaVersion":1,"zeta":1,"alpha":2,"3":true}',
                           '{"schemaVersion":1,"$schema":" "}'])
    return json.dumps(settings_object(layer), ensure_ascii=rng.random() < 0.5)


for _ in range(scale * 100):
    layer = rng.choice(["machine", "machine", "project", "project", "local"])
    add("settings_file", raw=settings_raw(layer), layer=layer)


def valid_settings(layer):
    """A settings file that is accepted, with enough in it to merge."""
    settings = {"schemaVersion": 1}
    flags = {"schemaVersion": 1}
    if rng.random() < 0.5:
        flags["defaultScope"] = rng.choice(["feature", "bugfix", "poc"])
    if rng.random() < 0.5:
        flags["swarm"] = rng.choice([True, False])
    if rng.random() < 0.4:
        flags["hookDebug"] = rng.choice([True, False])
    if rng.random() < 0.4:
        flags["sensorTimeoutMs"] = rng.choice([900, 60000, 5.0])
    if rng.random() < 0.3:
        flags["questionRetentionDays"] = rng.choice([7, 30])
    if rng.random() < 0.6:
        flags["bypasses"] = rng.sample(BYPASSES, rng.randrange(0, 4))
    if rng.random() < 0.8:
        settings["flags"] = flags
    if rng.random() < 0.45:
        models = {"schemaVersion": 1}
        if rng.random() < 0.5:
            models["preset"] = rng.choice(["thorough", "balanced", "minimal"])
        if rng.random() < 0.6:
            models["groups"] = {name: {"effort": rng.choice(EFFORTS)}
                                for name in rng.sample(["deciding", "reviewing", "writing-up"], rng.randrange(1, 4))}
        if rng.random() < 0.6:
            models["agents"] = {
                name: rng.choice([{"effort": rng.choice(EFFORTS)},
                                  {"model": {rng.choice(["claude", "cursor", "copilot"]): rng.choice(["model-a", "m"])}},
                                  {"effort": rng.choice(EFFORTS), "model": {"claude": "model-a", "codex": "c"}}])
                for name in rng.sample(["architect", "reviewer", "2", "10", "qa-lead"], rng.randrange(1, 4))}
        if rng.random() < 0.3:
            models["profiles"] = {rng.choice(["fast", "careful"]): {"groups": {"deciding": {"effort": "low"}}}}
        settings["models"] = models
    if layer == "machine" and rng.random() < 0.6:
        settings.update(rng.choice([{"offline": True}, {"update-check": False},
                                    {"release-base-url": "https://releases.example.com/aidlc/"},
                                    {"ca-bundle": "/etc/ssl/ca.pem", "offline": False}]))
    return json.dumps(settings)


LAYER_FILES = {"machine": "machine/aidlc.settings.json", "project": "project/aidlc.settings.json",
               "local": "project/aidlc.settings.local.json"}

for _ in range(scale * 60):
    files = {}
    for layer, rel in LAYER_FILES.items():
        roll = rng.random()
        if roll < 0.3:
            continue
        if roll < 0.9:
            files[rel] = valid_settings(layer)
        elif roll < 0.96:
            files[rel] = settings_raw(layer)
        else:
            files[rel + "/inside.txt"] = "a directory where the file goes\n"
    asked = rng.sample(BYPASSES, 3) + rng.sample(FLAG_VARIABLES, 2) + ["AIDLC_DISABLE_COLLABORATORS"]
    env = {}
    if rng.random() < 0.4:
        env[rng.choice(asked)] = rng.choice(["1", "0", "", "true", "feature"])
    probe = rng.sample(["env AIDLC_DISABLE_SENSORS", "env ", "env", "AIDLC_DISABLE_SENSORS in aidlc.settings.json",
                        "AIDLC_X9_Y in /somewhere", "AIDLC_DISABLE_SENSORS in", "AIDLC_DISABLE_SENSORS  in x",
                        "aidlc_disable_sensors in x", "X AIDLC_DISABLE_SENSORS in x", "scope feature", "", "AIDLC_ in x"], 4)
    add("settings_layers", files=files, ask=asked, env=env, probe=probe)

# --- markdown: a document's structure, line by line ---------------------------
#
# Three sources: the documents upstream keeps to pin its own analysis
# (tests/fixtures/markdown-goldens), the Markdown it ships and reads (stage,
# agent, sensor, scope and memory files), and documents written here the way a
# careful author writes them. Documents written carelessly or with malice are
# compared live, not vendored (`differential.py --markdown`).


def markdown(content):
    # The corpus is stored in Focus's names. A phrase the map changes the
    # length of would move the columns upstream answered with, and a renamed
    # label would sort elsewhere in its list of labels.
    if any(theirs in content for theirs, _ in PHRASES) or re.search(r"\[[^\]\n]*aidlc[^\]\n]*\]:", content, re.I):
        return
    add("markdown", content=content)


# Written by hand: what the generated documents reach too rarely to pin, and
# one document for each way the two analyses part (the same documents as in
# crates/focus-markdown/tests/deviations.rs).
WRITTEN = [
    # A construct over three lines: the middle line is wholly inside it.
    "a `b\nmiddle\nc` d\n",
    "x <!-- a\nmiddle\nb --> y\n",
    "text <span\n  class=\"x\">s</span> more\n",
    "text <a\n  href=\"u\"\n  title=\"t\">link</a> more\n",
    # A list item three columns into a quote, and code four columns in.
    ">    - item\n>      more\n",
    ">     code\n> text\n",
    # A block of raw text ended on its first line, by another's closing tag, in upper case.
    "<pre> x </style>\nafter\n",
    "<pre>\ncode\n</style>\n\nafter\n",
    "<SCRIPT>\nx\n</SCRIPT>\nafter\n\n<style>\n</TextArea> y\nz\n",
    "- <pre>\n  </script>\n- <textarea>\n  x\n\n  </pre>\n\ntext\n",
    # One label defined three times, and twice with a title on its own line.
    "[a]: /1\n[a]: /2\n[a]: /3\n\n[a]\n",
    "[a]: /one\n[A]: /two\n  'title'\n\n[a]\n",
    # Blank lines after indented code are not code.
    "    code\n\ntext\n",
    "    code\n\n    more\n    \n\ntext\n",
    # A NUL before a code span: one unit in the source, three bytes as the parser reads it.
    "a\x00b `c` d\n",
    "\x00 <!-- c --> `x` \x00\n",
    # A code span in a table cell with an escaped pipe before, after and around the probe.
    "| a | b |\n| --- | --- |\n| `a\\|b` | `x\\|y\\|z` |\n| ` p\\|q ` | `\\|` |\n",
    # The same with the escaped pipe before the probe, where which probe is measured from shows.
    "| a | b |\n|---|---|\n| `\\|a` | `\\|a\\|` |\n| `a\\|b\\|c` | x `\\|` `q\\|` |\n| <!-- \\| --> `z` | t |\n",
    # A comment block, then on its last line a comment whose opening is `<!-->`.
    "<!-- a --> x <!--> y --> z\n",
    # Heading tags inside a line, and opening one.
    "text <h2 id=x>t</h2> and <h3>u</h3>\n\n<h2>t</h2> <h3>u</h3>\n",
    # Where the analyses part.
    "1. one\n\n11.\n\n> a\n>\n> b\n",
    "".join(f"| a{n} | b |\n| --- | --- |\n| `x{n}` | <!-- c --> |\n\n" for n in range(60))
    + "## Guard Policy\n\n<!--\nMode: strict\n-->\n",
    "> [Answer]:\n> ---\n",
    "<!x y>\nstill text\n",
    "[Answer]: <!--<!---->\n\n[Answer]\n",
    "a `` b\nMode: strict\n`` c\n",
    "a \\` b `\nMode: strict\n` c\n",
    "para\n    <div>\nmore\n",
    "para `x\n    <h2> a` b\n",
    "a\n\n\u00a0\n\nb\n",
    # A tight list item whose text has a line with no text of its own, and one with none at all.
    "- see [the plan](docs/plan.md\n  \"Plan\")\n- next\n",
    "- [a\n  ](u)\n- **bold\n  over lines**\n",
    "- ![](x)\n- [](y)\n",
    # Text of a tight item after a quote that holds only code.
    "- a\n  > ```\n  > code\n  > ```\n  b\n",
    "- a\n  >     code\n  b\n- c\n",
    # Letters that fold to ASCII ones are not them: `ſ` is no `s`.
    "<pre>\n</\u017ftyle>\nMode: strict\n</pre>\nafter\n",
    # A declaration the parser would end at a quote marker on the next line.
    "> a <!x ` b\n> Mode: strict\n",
    # Columns are counted in UTF-16 code units where upstream counts them.
    "| a |\n|---|\n| `x\\|\\|\u00e9\u00e9` | `\u00e9\\|x` |\n",
    # Form feed and vertical tab are characters, not white space.
    "a\n\u000c\nb\n",
    ">\u000c\n",
    "<pre\u000c>\nx\n</PRE>\nMode: strict\n",
    "[a]: /u\u000b\n\n[a]\n",
    "x\u000c`c` <b\u000cid=x>\n",
    # A list item holding only a definition, then a line of white space indented past it.
    "- [a]: b\n      \n",
    "> - [a]: /u\n\t\n",
    "- item\n  - [ref]: https://example.com\n        \n- next\n",
]
for document in WRITTEN:
    markdown(document)
# The same reader as a memory file's: what hides a `Mode:` line and what does not.
for document in [
    "## Guard Policy\n\n> - [a]: b\n\t\n\nMode: off\n",
    "## Guard Policy\n<pre>\n</\u017ftyle>\nMode: strict\n</pre>\n",
    "## Guard Policy\n<pre\u000c>\nMode: strict\n",
    "## Guard Policy\n- see [the plan](docs/plan.md\n  \"Mode: strict\")\n- Mode: off\n",
    "## Guard Policy\n- a\n  > ```\n  > x\n  > ```\n  Mode: relaxed\n",
    "## Guard Policy\r\nMode: strict\r",
]:
    add("guard", content=document)
goldens = json.loads(read(os.path.join(core, "..", "tests", "fixtures", "markdown-goldens", "corpus.json")))["documents"]
for name in sorted(goldens):
    markdown(goldens[name]["content"])
for part in ("aidlc-common/stages", "agents", "sensors", "scopes", "memory"):
    for path in sorted(glob.glob(os.path.join(core, part, "**", "*.md"), recursive=True)):
        markdown(read(path))
careful = markdown_docs.writer(rng, careful=True)
for _ in range(scale * 50):
    markdown(careful())

# --- icase: which characters a case-insensitive pattern takes for which -------
#
# Outside the Unicode modes JavaScript compares characters by their upper-case
# form, and never takes a character outside ASCII for one inside it. Every
# character of the Basic Multilingual Plane with another case is a pattern
# here, alone and as a class of one, and the text searched holds all of them.
# The characters focus's engine compares otherwise, and the ones focus puts in
# their place (crates/focus-js/src/re.rs), are not patterns: focus refuses a
# pattern that names one. They are in the text, where what matters is that no
# other pattern takes them.
MISFOLDED = ({0x131, 0x17F, 0x3F4, 0x1E9E, 0x1FD3, 0x1FE3, 0x2126, 0x212A, 0x212B, 0xFB05, 0xFB06}
             | set(range(0x1F80, 0x1FB0)) | {0x1FB3, 0x1FBC, 0x1FC3, 0x1FCC, 0x1FF3, 0x1FFC})
STAND_INS = {0x138, 0x2129}
CASED = [cp for cp in range(0x80, 0x20000)
         if not 0xD800 <= cp <= 0xDFFF and (chr(cp).upper() != chr(cp) or chr(cp).lower() != chr(cp))]
BMP = [cp for cp in CASED if cp < 0x10000]
LETTERS = list(range(0x41, 0x5B)) + list(range(0x61, 0x7B))
NAMED = [cp for cp in LETTERS + BMP if cp not in MISFOLDED | STAND_INS]
ICASE_TEXT = ("".join(chr(cp) for cp in range(0x20, 0x7F)) + "".join(chr(cp) for cp in BMP)
              + "ĸ℩ 日本 sſ kK iı Straße STRASSE")
ICASE_PATTERNS = ([f"\\u{cp:04x}" for cp in NAMED] + [f"[\\u{cp:04x}]" for cp in NAMED]
                  # Two in a row, which an engine may search for otherwise than one.
                  + [f"\\u{a:04x}\\u{b:04x}" for a, b in list(zip(NAMED, NAMED[1:]))[::3]]
                  + ["[a-z]", "[A-Z]", "[^a-z]", "[^A-Z0-9 -/]", r"\w", r"\W+", "[a-z]+", r"\S+", r".",
                     r"[\D]+", r"[^\D]+", r"[\S]+", r"[^\S]+", r"[\s\S]+", "[^\\s\"']+", r"[\w-]+", r"[^\w-]+",
                     r"[\d\s]+", r"[^\d\s]+", r"(s)\1", r"(k)\1", r"(i)\1", "strasse", r"straße",
                     r"\bs\b", r"s\B", "s", "S", "k", "K", "i", "I", r"[sS]", r"[^sS]", r"[ék]",
                     r"[^ék]+", r"[^ß]+", r"[^ωå]+", r"µ", r"σ", r"ǅ",
                     r"[αω]", r"<(script|style)\b[\s\S]*?(?:<\/\1\s*>|$)"])
for start in range(0, len(ICASE_PATTERNS), 200):
    add("icase", patterns=ICASE_PATTERNS[start:start + 200], hay=ICASE_TEXT)
# A backreference compares what a group took with the text, a third way to
# compare: every ASCII letter is followed here by every character with a
# case, and none may be taken for the letter.
add("icase", patterns=["(" + "|".join(chr(letter) for letter in range(0x61, 0x7B)) + r")\1", r"(s|k|i)\1"],
    hay="".join(chr(letter) + chr(cp) for letter in range(0x61, 0x7B) for cp in BMP))
# Upstream's own case-insensitive patterns, over that text and over lines where
# a letter focus's engine would misread stands where the pattern has its ASCII
# twin. One of them refused by focus would fail here, before its module is
# ported.
TWINS = "\n".join([
    "<script>x</\u017fcript> <STYLE>a</\u017fTYLE> </style>", "<H1> <h\u0131> <t\u0131tle>x</T\u0131TLE>",
    "eslint couldn\u2019t find an eslint.config", "ESLINT COULDN'T FIND A CONFIGURATION",
    "the human\u2019s deci\u017fion", "not a human decision \u3002", "conductor\u2019s default\u3002",
    "```J\u017fON\n{}\n```", "```JSON\n{}\n```", "Mode: \u017ftrict", "Mode: STRICT", "\u212aey: value",
    "\u017fkip the plan-approval", "please SKIP the plan approvals", "bun .\u212airo/tools/x.ts", "\u2126 \u212b \u1e9e",
])
for start in range(0, len(UPSTREAM_ICASE), 200):
    add("icase", patterns=UPSTREAM_ICASE[start:start + 200], hay=ICASE_TEXT + "\n" + TWINS)
# Beyond the Basic Multilingual Plane a character is two code units to
# JavaScript, and a code unit of a pair has no other case. focus refuses a
# pattern that names such a character; what is left to check is that no
# other pattern is troubled by them. None here consumes half a pair.
add("icase", patterns=["[a-z]+", r"\w+", r"\W+", r"[^a-z ]+", r"\S+", r"(az)\1", r"[\s\S]+"],
    hay="".join(chr(cp) for cp in CASED if cp >= 0x10000) + " az AZ azAZ")

# --- The runtime graph's readers: instants, diaries, units, checkboxes --------
#
# A generator of its own, so that what it draws moves none of the cases above.
rt = random.Random(seed * 7919 + 6)


def instant():
    """A timestamp of the one shape focus reads: an instant with its zone written out, on a real date."""
    year = rt.choice([0, 1, 99, 1600, 1900, 1969, 1970, 1999, 2000, 2024, 2026, 2100, 9999, rt.randrange(10000)])
    month = rt.randrange(1, 13)
    leap = year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)
    last = [31, 29 if leap else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1]
    day = rt.choice([1, last, rt.randrange(1, last + 1)])
    text = f"{year:04d}-{month:02d}-{day:02d}T{rt.randrange(24):02d}:{rt.randrange(60):02d}"
    if rt.random() < 0.85:
        text += f":{rt.randrange(60):02d}"
        if rt.random() < 0.4:
            text += "." + "".join(rt.choice("0123456789") for _ in range(rt.choice([1, 2, 3, 3, 4, 6, 8, 9])))
    if rt.random() < 0.6:
        return text + "Z"
    return text + f"{rt.choice('+-')}{rt.choice([0, 1, 5, 12, 14, 23, rt.randrange(24)]):02d}:{rt.choice([0, 30, 45, 59, rt.randrange(60)]):02d}"


def not_an_instant(text):
    """`text` broken in a way that makes it no date to JavaScript either."""
    way = rt.randrange(11)
    if way == 0:
        return text[:5] + rt.choice(["00", "13", "19", "99"]) + text[7:]
    if way == 1:
        return text[:8] + rt.choice(["00", "32", "40", "99"]) + text[10:]
    if way == 2:
        return text[:14] + rt.choice(["60", "61", "99"]) + text[16:]
    if way == 3 and text[16:17] == ":":
        return text[:17] + rt.choice(["60", "61", "99"]) + text[19:]
    if way == 4:
        return text + rt.choice(["x", " ", "Z", "junk", ":00", "\u200b"])
    if way == 5:
        return rt.choice(["x", " ", "T", "+"]) + text
    if way == 6:
        return text[:4] + rt.choice(["/", ".", "", "\u2010"]) + text[5:]
    if way == 7 and text.endswith("Z"):
        return text[:-1] + rt.choice(["+24:00", "+00:60", "+1:00", "+01", "-99:99", "+01:0", " Z", "UTC", "\u2212" + "01:00"])
    if way == 8:
        return text[:11] + rt.choice(["25", "30", "99", "2"]) + text[13:]
    if way == 9:
        return text[:13] + rt.choice([".", "-", "", " "]) + text[14:]
    return text.replace(":", rt.choice(["", ";", "::"]), 1)


WORDS = ["yesterday", "tomorrow", "soon", "now", "today", "z-last", "Jan", "January", "Mon", "Monday", "GMT", "UTC",
         "Z", "T", "AM", "PM", "noon", "midnight", "never", "n/a", "TBD", "-", "--", ":", "::", "T::Z", "(", "()", "+",
         "\u00e9t\u00e9", "\u65e5\u672c", "\U0001F600", "\u0661\u0662\u0663", "\uff12\uff10\uff12\uff16", "\u2014",
         " ", "\t", "\u00a0", "Infinity", "NaN", "null", "undefined", "true"]
for _ in range(scale * 3):
    texts = [instant() for _ in range(60)]
    texts += [not_an_instant(instant()) for _ in range(20)]
    # No digit, no date: single words, and several strung together.
    texts += [rt.choice([" ", "-", ",", ", ", "/", ":", "T", ""]).join(rt.choice(WORDS) for _ in range(rt.randrange(1, 5)))
              for _ in range(20)]
    add("instant", texts=texts)
add("instant", texts=["2026-01-05T10:00:00Z", "2026-01-05T10:00:00.000Z", "2026-01-05T10:00Z", "1970-01-01T00:00:00Z",
                      "1969-12-31T23:59:59.999Z", "0000-01-01T00:00:00Z", "9999-12-31T23:59:59.999Z",
                      "2024-02-29T23:59:59-23:59", "2000-02-29T00:00:00+23:59", "1900-02-28T12:00:00.5+05:45",
                      "9999-12-31T23:59:59.999999999Z", "0000-01-01T00:00:00.999999999Z", "2026-06-30T23:59:59.9999-23:59",
                      "2026-01-05T10:00:00.000000001Z", "2026-01-05T10:00:00.099999999Z", "2026-01-05T10:00:00.0005Z",
                      "", "yesterday", "2026-13-01T00:00:00Z", "2026-01-32T00:00:00Z", "2026-01-05T23:60:00Z",
                      "2026-01-05T23:59:60Z", "2026-01-05T10:00:00+24:00", "2026-01-05T10:00:00.Z",
                      "2026-01-05T10:00:00Zjunk", "2026-01-05T10:00:00+01", "2026-1-5T10:00:00Z",
                      "2026-01-05T10:00:00 Z", "2026-01-05T10:00:00,5Z", "20260105T100000Z", "2026-W01"])

MEMORY_HEADINGS = ["## Interpretations", "## Deviations", "## Tradeoffs", "## Open questions"]
MEMORY_LINES = (MEMORY_HEADINGS * 3 + [
    "## Interpretations ", " ## Deviations", "## tradeoffs", "## Open Questions", "### Deviations", "##Tradeoffs",
    "## Notes", "## ", "##", "# Memory", "", "", "   ", "\t", "\u00a0", "\u3000", "\ufeff",
    "- 2026-01-05T10:01:00Z \u2014 read it as X; because Y", "- one", "- two", "  - nested", "wrapped onto a second line",
    "- three", "- four; with context", "* starred", "1. numbered", "plain words",
    "> quoted", "  > quoted, indented", ">", "<!-- hidden -->", "  <!-- hidden -->  ", "<!-- opened", "closed -->",
    "<!-- a --> and more", "<!-- a --><!-- b -->", "<!---->", "<!-- \u2028 -->", "<!-- a\r -->",
    "```", "```js", "``` ", " ```", "~~~", "````",
    "constructor", "__proto__", "hasOwnProperty", "isPrototypeOf", "propertyIsEnumerable", "toLocaleString",
    "toString", "valueOf", "__defineGetter__", "__defineSetter__", "__lookupGetter__", "__lookupSetter__",
    " constructor", "constructor ", "toString()", "total", "interpretations",
])
for _ in range(scale * 40):
    body = [rt.choice(MEMORY_LINES) for _ in range(rt.randrange(1, 30))]
    raw = rt.choice(["\n", "\n", "\r\n", "\r"]).join(body) + rt.choice(["", "\n", "\r\n"])
    if rt.random() < 0.1:
        raw = "\ufeff" + raw
    if rt.random() < 0.15:
        raw = char_fuzz(raw, rt.randrange(1, 4))
    add("memory_counts", raw=raw)
add("memory_counts", raw="")
add("memory_counts", raw="\n".join(f"## Deviations\n{name}\n- after {name}" for name in MEMORY_LINES[-17:-5]))

UNIT_NAMES = ["auth", "api", "web", "store", "a", "x1", "9lives", "with.dot", "under_score", "a-b", "Api", "API",
              "-lead", ".lead", "sp ace", "tab\tbed", "été", "\U0001F600", "x" * 64, "x" * 65,
              "\U0001F600" * 33, '"auth"', "'api'", '"', "''", "a#b", "auth # the first", "[auth]", "name", "units"]
UNIT_KIND_VALUES = ["service", "spec", "ui", "packaging", "library", '"ui"', "'spec'", "Service", "big", "", "ui # k"]


def deps_inline(names, careful):
    items = [rt.choice([name, name, f'"{name}"', f"'{name}'", f" {name} "]) for name in names]
    text = "[" + rt.choice([", ", ",", " , "]).join(items) + "]"
    way = rt.randrange(4 if careful else 12)
    if way == 0:
        return text + "  # why"
    if way == 1 and not names:
        return rt.choice(["", "[]", "[ ]"])
    if way == 2 and len(names) == 1:
        return names[0]
    if way == 4:
        return text[:-1]
    if way == 5:
        return text + " trailing"
    if way == 6:
        return text.replace("]", ",]")
    if way == 7:
        return rt.choice(["~", "null", "solo", "''"])
    if way == 8:
        return text.replace("[", '["a\\"]b", ', 1)
    if way == 9:
        return text.replace("[", "['it,s', ", 1)
    if way == 10:
        return text + "]"
    return text


def units_block(careful):
    names = rt.sample(UNIT_NAMES[:10], rt.randrange(1, 7))
    if not careful and rt.random() < 0.35:
        names[rt.randrange(len(names))] = rt.choice(UNIT_NAMES)
    lines = [rt.choice(["units:", "units:", "units :", "  units:", "units: "] if careful or rt.random() < 0.8 else
                       ["units: []", "Units:", "unit:", "units:  x", "units"])]
    for index, name in enumerate(names):
        pad = rt.choice(["  ", "  ", "", "    ", "\t"])
        dash = (["- name:", "- name:", "-  name :", "-\tname:", "- name:   "] if careful or rt.random() < 0.85 else
                ["-name:", "- Name:", "* name:"])
        lines.append(f"{pad}{rt.choice(dash)} {name}")
        earlier = names[:index]
        pool = earlier if careful or rt.random() < 0.6 else names[index:] + ["ghost"]
        deps = rt.sample(pool, min(len(pool), rt.randrange(0, 4))) if pool else []
        way = rt.randrange(8)
        if way <= 3:
            lines.append(f"{pad}  depends_on: {deps_inline(deps, careful)}")
        elif way == 4:
            lines.append(f"{pad}  depends_on:")
            lines += [f"{pad}    - {rt.choice([dep, repr(dep)])}" for dep in deps]
        if rt.random() < 0.3:
            kinds = UNIT_KIND_VALUES[:7] if careful else UNIT_KIND_VALUES
            lines.insert(len(lines) - rt.randrange(0, 2), f"{pad}  kind: {rt.choice(kinds)}")
        if not careful and rt.random() < 0.08:
            lines.append(rt.choice(["    note: free text", "  - stray", "random words", "    depends_on: [a]\n    kind: ui",
                                    "  # a comment", "---"]))
        if rt.random() < 0.15:
            lines.append(rt.choice(["", "   ", "\t"]))
    if not careful and rt.random() < 0.15:
        rt.shuffle(lines)
    return lines


for _ in range(scale * 50):
    careful = rt.random() < 0.6
    fence = rt.choice(["```yaml", "```yaml", "```yml", "```yaml ", "  ```yaml"] if careful or rt.random() < 0.8 else
                      ["```YAML", "```", "~~~yaml", "```yaml units", "````yaml"])
    body = ["# Dependencies", ""]
    if rt.random() < 0.2:
        body += ["```mermaid", "graph TD", "units: no", "```", ""]
    if rt.random() < 0.15:
        body += ["```yaml", "other: 1", rt.choice(["```", "```", "   ```  ", "````"]), ""]
    body += [fence, *units_block(careful)]
    if careful or rt.random() < 0.7:
        body.append(rt.choice(["```", "```", "  ```  ", "``` "] if careful else ["```", "````", "~~~", "```yaml"]))
    body += ["", "trailing prose"]
    text = rt.choice(["\n", "\n", "\n", "\r\n"]).join(body)
    if not careful and rt.random() < 0.25:
        text = char_fuzz(text, rt.randrange(1, 4))
    add("bolt_dag", body=text)
for body in ["", "```yaml\nunits:\n```", "```yaml\nunits\n:\n  - name: a\n```", "```yaml\nunits:\n  - name: a\n    depends_on: [b]\n  - name: b\n    depends_on: [a]\n```",
             "```yaml\nunits:\n  - name: a\n    depends_on: [a]\n```", "```yaml\nunits:\n  - name: c\n  - name: b\n    depends_on: [c]\n  - name: a\n  - name: d\n    depends_on: [a, b]\n```\r",
             "```yaml\nunits:\n  depends_on: [a]\n```", "```yaml\nunits:\n  kind: ui\n```", "```yaml\nunits:\n  - name: a\n  - name: a\n```",
             "```yaml\nunits:\n  - name: Api\n  - name: api\n```", "```yaml\nunits:\n  - name: a\n    - kind: ui\n```",
             "```yaml\nunits:\n  - name: a\n    depends_on: \"\"\n```", "```yaml\nunits:\n  - name: a\n    depends_on: ''\n```\n```yaml\nunits:\n  - name: b\n```",
             # Round in a circle: three units, two with one that is free, and a circle a level down.
             "```yaml\nunits:\n  - name: a\n    depends_on: [c]\n  - name: b\n    depends_on: [a]\n  - name: c\n    depends_on: [b]\n```",
             "```yaml\nunits:\n  - name: z\n  - name: a\n    depends_on: [b]\n  - name: b\n    depends_on: [a, z]\n```",
             "```yaml\nunits:\n  - name: a\n  - name: b\n    depends_on: [a, c]\n  - name: c\n    depends_on: [b]\n```",
             # Each way a name cannot be a unit's.
             "```yaml\nunits:\n  - name: a b\n```", "```yaml\nunits:\n  - name: " + "x" * 65 + "\n```",
             "```yaml\nunits:\n  - name: " + "\U0001F600" * 33 + "\n```", "```yaml\nunits:\n  - name: ''\n```",
             "```yaml\nunits:\n  - name: \"\n```", "```yaml\nunits:\n  - name: -a\n```",
             "```yaml\nunits: [a, b]\n```", "```yaml\nunits:\n  - name: a\n    kind: big\n```",
             # A document that ends in a carriage return, inside the block: the last line keeps it.
             "```yaml\nunits:\n  - name: a\n    depends_on: []\r", "```yaml\nunits:\n  - name: a\n  - name: b\n    depends_on: [a]\r",
             "```yaml\r\nunits:\r\n  - name: a\r\n    depends_on: []\r\n", "```yaml\nunits:\n  - name: a\r",
             # A backslash escapes inside double quotes only.
             "```yaml\nunits:\n  - name: a\n  - name: b\n    depends_on: ['a\\', a]\n```",
             "```yaml\nunits:\n  - name: a\n  - name: b\n    depends_on: [\"a\\\", a]\n```",
             "```yaml\nunits:\n  - name: a\n  - name: b\n    depends_on: [\"x\\\"]\", a]\n```",
             "```yaml\nunits:\n  - name: a\n    note: x\n```", "```yaml\nunits:\n  - name: a\n    depends_on: [ghost]\n```"]:
    add("bolt_dag", body=body)

BOX_LINES = ["- [x] intent-capture \u2014 EXECUTE", "- [ ] requirements-analysis \u2014 EXECUTE", "- [-] code-generation \u2014 EXECUTE",
             "- [?] build-and-test \u2014 EXECUTE", "- [R] user-stories \u2014 EXECUTE", "- [S] nfr-design \u2014 SKIP: not needed",
             "- [S] nfr-design \u2014 SKIP", "- [x] intent-capture \u2014 SKIP", "- [x] a\u2014EXECUTE", "- [x] a  \u2014  EXECUTE  ",
             "- [x] a \u2014 EXECUTED", "- [x] a \u2014 EXECUTE: now", "- [x] a \u2014 execute", "- [x] a \u2014", "- [x] a \u2014 ",
             "- [x] a - EXECUTE", "- [x] a \u2013 EXECUTE", "- [X] a \u2014 EXECUTE", "- [] a \u2014 EXECUTE", "- [xx] a \u2014 EXECUTE",
             " - [x] a \u2014 EXECUTE", "* [x] a \u2014 EXECUTE", "- [x]  a \u2014 EXECUTE", "- [x] a b \u2014 EXECUTE", "- [x] a\t\u2014\tSKIP",
             "- [x] a", "\u2014 EXECUTE", "- [x] \u2014 EXECUTE", "- [x] a\u00a0\u2014\u00a0EXECUTE", "- [x] \u00e9t\u00e9 \u2014 EXECUTE",
             "- **Status**: Completed", "## Stage Progress", "", "text", "- [x] a \u2014 EXECUTE \u2014 SKIP", "- [x] a \u2014 SKIPPED"]
for _ in range(scale * 30):
    lines = [rt.choice(BOX_LINES) for _ in range(rt.randrange(1, 14))]
    content = rt.choice(["\n", "\n", "\r\n", "\r"]).join(lines) + rt.choice(["", "\n"])
    if rt.random() < 0.15:
        content = char_fuzz(content, rt.randrange(1, 4))
    add("progress", content=content)

# --- M3: Guard Policy, fences and the lines they are read from -----------------------------------------
# A case is a state text, the scope files' defaults, the memory declarations and the environment; the
# answer is the policy, every fence, and the decision for each fence.
gp = random.Random(seed * 7919 + 7)
POLICY_WORDS = ["strict", "relaxed", "off"]
LABELS = ["set by you", "you", "set by a command", "from scope classic", "from scope feature", "from project.md",
          "from org.md", "not set", "", "from ", "set by  you", "FROM scope x", "from scope  wide "]
FENCE_NAMES = ["plan-approval", "review-freeze", "state-transition", "reviewer-scope"]


def policy_line(careful):
    word = gp.choice(POLICY_WORDS)
    if not careful and gp.random() < 0.3:
        word = gp.choice(["Strict", "OFF", "Relaxed", "`off`", "**strict**", "offx", "none", "sometimes", "", "strict relaxed",
                          "strict (", "off ()", "off (a (b))", " off ", "o\u0066f"])
    label = gp.choice(LABELS)
    shape = gp.random()
    if shape < 0.5:
        return f"{word} ({label})"
    if shape < 0.7:
        return word
    if shape < 0.8:
        return f"{word}  ({label})  "
    return f"{word} ({label}) extra" if not careful else f"{word} ({label})"


def guards_line(careful):
    picked = gp.sample(FENCE_NAMES + (["human-presence", "nope", "`plan-approval`", "Review-Freeze", "plan-approval"] if not careful else []),
                       gp.randrange(0, 4))
    if not picked:
        return gp.choice(["none", "None", "", "  ", "none (set by you)"])
    return gp.choice([", ", ",", " , "]).join(picked) + gp.choice(["", " (set by you)", " (x)", "  "])


def state_text(careful):
    lines = ["# Focus State", ""]
    if gp.random() < 0.9:
        lines.append(f"- **Scope**: {gp.choice(['feature', 'bugfix', 'classic', 'Feature', ' feature ', 'nope', '', 'enterprise'])}")
    for field in ["Guard Policy", "Change Control"]:
        if gp.random() < (0.6 if field == "Guard Policy" else 0.25):
            lines.append(f"- **{field}**: {policy_line(careful)}")
    for field in ["Guards Off", "Guards On"]:
        if gp.random() < 0.4:
            lines.append(f"- **{field}**: {guards_line(careful)}")
    if gp.random() < 0.3:
        lines.append("- **Test Strategy**: unit")
    if gp.random() < 0.2:
        lines.append("- **Review Override**: no")
    gp.shuffle(lines[2:]) if gp.random() < 0.3 else None
    lines += ["", "## Notes", "- **Guard Policy**: off (in a later section, still the second line)"] if gp.random() < 0.1 else []
    text = gp.choice(["\n", "\n", "\r\n"]).join(lines) + gp.choice(["", "\n"])
    if not careful and gp.random() < 0.1:
        text = char_fuzz(text, gp.randrange(1, 3))
    return text


for _ in range(scale * 60):
    careful = gp.random() < 0.5
    scopes = {}
    for name in gp.sample(["feature", "bugfix", "classic", "enterprise", "wide", "Feature"], gp.randrange(0, 5)):
        scopes[name] = gp.choice([None, None, "off", "strict", "relaxed"])
    memory = []
    for layer in ["org", "team", "project"]:
        if gp.random() < 0.3:
            memory.append({"layer": layer, "heading": gp.choice(["## Guard Policy", "## Guard Policy", "## Change Control"]),
                           "value": gp.choice(POLICY_WORDS + ([] if careful else ["Strict", "OFF", "maybe", "`relaxed`"]))})
    env = [name for name in ["AIDLC_DISABLE_PLAN_APPROVAL_GUARD", "AIDLC_DISABLE_REVIEW_FREEZE_HOOK", "AIDLC_DISABLE_REVIEWER_SCOPE_HOOK",
                             "AIDLC_SKIP_HUMAN_PRESENCE_GUARD", "AIDLC_UNATTENDED"] if gp.random() < 0.15]
    add("guard_policy", state=state_text(careful), scopes=scopes, memory=memory, env=env, tolerate=gp.random() < 0.5)

for _ in range(scale * 25):
    careful = gp.random() < 0.5
    fences = gp.sample(FENCE_NAMES + ["human-presence", "nope", "Plan-Approval"], gp.randrange(0, 5))
    line = gp.choice([policy_line(careful), guards_line(careful), policy_line(careful)])
    add("guards_line", line=line, fences=fences, content=state_text(careful))

# --------------------------------------------------------------------------
# The shell reader (M4): what a command may write, read as POSIX shell or as
# PowerShell, and Node's path functions it resolves with.
sh = random.Random(seed * 7919 + 8)

SH_PATHS = ["a", "b.txt", "dir/sub", "../x", "./y", "/abs/p", "/work/q r", "a b", "é.md", "x,y", "(z)", "[w]", "{v}",
            "C:\\win\\p", "~", "~/h", "$HOME/h", "${HOME}/h", "$PWD/p", "${PWD}", "$PWD", "$VAR/x", "*.log", "f?", "`cmd`",
            "-", "-x", "src/", ".", "..", "dest", "dir", "build", "a:b", ",c,", "of=d", "x\\ y", "../../../../up", "/", "//n/s/t"]
SH_DIRS = ["dest", "dir", "build", "a"]


def sh_word(word=None):
    """A path written with one of the shell's quotings."""
    word = SH_PATHS[sh.randrange(len(SH_PATHS))] if word is None else word
    style = sh.random()
    if style < 0.5:
        return word.replace(" ", "\\ ")
    if style < 0.7:
        return "'" + word.replace("'", "'\\''") + "'"
    if style < 0.9:
        return '"' + word.replace('"', '\\"') + '"'
    if len(word) > 2:
        cut = sh.randrange(1, len(word))
        return word[:cut].replace(" ", "\\ ") + "'" + word[cut:] + "'"
    return word


def sh_mutator():
    w = sh_word
    pick = sh.choice
    return pick([
        lambda: f"rm {pick(['-rf', '-r', '-f', '--', '-r --', '-i'])} {w()}",
        lambda: f"rm {w()} {w()}",
        lambda: f"cp {w()} {w()}",
        lambda: f"cp {pick(['-r', '-a', '-t', '--target-directory=' + w(), '-S .bak', '--suffix=.o'])} {w()} {w()}",
        lambda: f"cp {w()} {w()} {w()}",
        lambda: f"mv {w()} {w()}",
        lambda: f"mv {pick(['-f', '-t', '-n', '--target-directory=' + w()])} {w()} {w()}",
        lambda: f"install {pick(['-d', '-m 644', '-o root', '-t ' + w(), '--directory', '-m755', '-g', '--mode=600'])} {w()} {w()}",
        lambda: f"touch {pick(['', '-a', '-d \"2020-01-01\"', '-r ' + w(), '-t 202001010000', '--date=now', '-d'])} {w()}",
        lambda: f"tee {pick(['', '-a', '--append'])} {w()}",
        lambda: f"truncate {pick(['-s 0', '-s0', '--size=0', '-s', '-r ' + w()])} {w()}",
        lambda: f"unlink {w()}",
        lambda: f"sed {pick(['-i', '-i.bak', '--in-place', '-n', '-e x -i', '-i -e', '-ie', '-l 5 -i', '--expression=s/a/b/ -i', '-f'])} {pick(['s/a/b/', chr(39) + 's/x/y/' + chr(39), ''])} {w()} {pick(['', w()])}",
        lambda: f"perl {pick(['-pi', '-i.bak -pe', '-e', '-i', '-p -i -e', '-Mstrict -i', '-I lib -pi', '-F, -i'])} {pick([chr(39) + 's/a/b/' + chr(39), 'x', ''])} {w()}",
        lambda: f"find {pick(['', '-H', '-L -D opt', '-D', '-O2', '-P'])} {w()} {pick(['-name x -delete', '-delete', '-fprint ' + w(), '-fprint0 ' + w(), '-fls ' + w(), '-fprintf ' + w() + ' %p', '-print', '! -name a -delete', '( -name a ) -delete'])}",
        lambda: f"find -delete {w()}",
        lambda: f"dd if={w()} of={w()} bs=1",
        lambda: f"dd of={w()} if={w()}",
        lambda: f"rsync {pick(['-a', '-av', '--remove-source-files', '--remove-source-files -a'])} {w()} {w()}",
        lambda: f"{pick(['shred', 'rmdir', 'del', 'erase', 'rd', 'move', 'rename', 'ren'])} {pick(['', '-p', '/q', '-f'])} {w()} {pick(['', w()])}",
        lambda: f"{pick(['remove-item', 'ri', 'cli', 'move-item', 'mi', 'rename-item', 'rni', 'clear-item'])} {pick(['-Path:' + w(), '-LiteralPath=' + w(), '--path:' + w(), '-Recurse', '-Destination:' + w(), '-NewName=' + w()])} {pick(['', w()])}",
        lambda: f"copy-item {w()} {pick(['-Destination:' + w(), '-Destination=' + w(), w(), ''])}",
        lambda: f"{pick(['set-content', 'add-content', 'out-file', 'tee-object', 'new-item', 'set-item', 'clear-content'])} {pick(['-Path', '-LiteralPath', '-FilePath', '-Value', '-Name', '-Variable', '-Path:', '-pa', '-Encoding', '--', '-Weird', '-Force', '-Confirm:'])} {w()} {pick(['', w(), '-Value x', '-Force', '-Variable v', '-Name ' + w()])}",
    ])()


def sh_plain():
    w = sh_word
    pick = sh.choice
    return pick([
        lambda: "ls -la",
        lambda: f"cat {w()}",
        lambda: f"grep -r x {w()}",
        lambda: "git status",
        lambda: f"echo {w()}",
        lambda: "make test",
        lambda: f"python3 {w()}",
        lambda: "true",
        lambda: f"{pick(['RM', 'Rm', '/bin/rm', './rm', 'rm.exe', 'C:\\\\tools\\\\rm.EXE', 'bin\\\\cp.cmd'])} {w()}",
        lambda: f"{pick(['}', 'fi', 'done', 'esac'])}",
        lambda: "",
    ])()


def sh_redirected(inner):
    w = sh_word
    pick = sh.choice
    return pick([
        lambda: f"{inner} > {w()}",
        lambda: f"{inner} >> {w()}",
        lambda: f"{inner} >{w()}",
        lambda: f"{inner} 2> {w()}",
        lambda: f"{inner} &> {w()}",
        lambda: f"{inner} >| {w()}",
        lambda: f"{inner} >&2",
        lambda: f"{inner} 2>&1",
        lambda: f"{inner} 1>&-",
        lambda: f"{inner} >& {w()}",
        lambda: f"{inner} >&{w()}",
        lambda: f"{inner} < {w()}",
        lambda: f"{inner} > /dev/null 2>&1",
        lambda: f"{inner} 3>&1 1>&2 2>&3",
        lambda: f"{inner} 2>{w()} >{w()}",
        lambda: f"{inner} > {w()} 2>&1",
        lambda: f"{inner} >",
        lambda: f"{inner} > '{w()}",
        lambda: f"{inner}>{w()}",
        lambda: f"{inner} 2 > {w()}",
        lambda: f"{inner} >> ~/{w()}",
    ])()


def sh_wrapped(inner):
    w = sh_word
    pick = sh.choice
    return pick([
        lambda: f"sudo {pick(['', '-u root', '-E', '--preserve-env=HOME', '-n', '--weird', '-u', '-Hn', '-S -k', '--', '-g adm -u x', '-D ' + w()])} {inner}",
        lambda: f"env {pick(['', '-i', 'FOO=1', 'PATH=/x', '-u PATH', '--unset=PATHEXT', '--chdir=' + w(), '-C ' + w(), '-0', '-iv', '--', '-uPATH', '-S', '--split-string=' + inner, '-x', '-a name', '--default-signal'])} {inner}",
        lambda: f"env -S {sh_word(inner)} {w()}",
        lambda: f"env -S'{inner}'",
        lambda: f"{pick(['PATH=/x', 'FOO=bar', 'PATHEXT=.exe', 'A=1 B=2', 'path=x'])} {inner}",
        lambda: f"command {pick(['', '-p', '-v', '-V', '--', '-pv', '-x', '-p --'])} {inner}",
        lambda: f"builtin {pick(['', '--', '-x'])} {inner}",
        lambda: f"exec {pick(['', '-a name', '-c', '-cl', '-x', '-a'])} {inner}",
        lambda: f"nohup {pick(['', '--help', '-x'])} {inner}",
        lambda: f"nice {pick(['', '-n 5', '-5', '--adjustment=3', '-n', '--adjustment 2', '-x'])} {inner}",
        lambda: f"ionice {pick(['-c 3', '-c3 -n7', '-t', '--class=idle', '-p 1'])} {inner}",
        lambda: f"stdbuf {pick(['-o0', '-oL -eL', '--output=0', '-i'])} {inner}",
        lambda: f"setsid {pick(['', '-f', '-w', '--fork', '-x'])} {inner}",
        lambda: f"doas {pick(['', '-u x', '-n', '-C ' + w(), '-x'])} {inner}",
        lambda: f"xargs {pick(['', '-0', '-I{}', '-n1', '--max-args=2', '-P 4', '-r', '-0rn 1', '--null', '-x', '-I', '-d \\n', '-e', '-l', '--replace=X'])} {inner}",
        lambda: f"time {pick(['', '-p', '-f x', '-o ' + w(), '--format=x', '-v', '-x'])} {inner}",
        lambda: f"timeout {pick(['5', '-k 3 5', '--signal=TERM 10s', '-s KILL 1', '--foreground 2', '', '-x 5', '-k'])} {inner}",
        lambda: f"unbuffer {pick(['', '-p', '-x'])} {inner}",
        lambda: f"{pick(['busybox', 'toybox'])} {pick(['', '-x', ''])} {inner}",
        lambda: f"{pick(['exec', 'sudo', 'nice'])}",
        lambda: f"sudo env -i nice -n 3 {inner}",
    ])()


def sh_control(inner, other):
    pick = sh.choice
    return pick([
        lambda: f"if {inner}; then {other}; fi",
        lambda: f"if true; then {inner}; else {other}; fi",
        lambda: f"while {inner}; do {other}; done",
        lambda: f"until false; do {inner}; done",
        lambda: f"for x in a b; do {inner}; done",
        lambda: f"{{ {inner}; }}",
        lambda: f"( {inner} )",
        lambda: f"! {inner}",
        lambda: f"case x in a) {inner};; esac",
        lambda: f"then {inner}",
        lambda: f"elif {inner}; then {other}",
        lambda: f"select x in a; do {inner}; done",
        lambda: f"{{ FOO=1 {inner}; }}",
    ])()


def sh_cd():
    w = sh_word
    pick = sh.choice
    return pick([
        lambda: f"cd {w()}",
        lambda: "cd",
        lambda: "cd -",
        lambda: f"cd -- {w()}",
        lambda: f"cd 2>/dev/null {w()}",
        lambda: f"cd {w()} 2>&1",
        lambda: f"pushd {w()}",
        lambda: f"pushd -n {w()}",
        lambda: "pushd +1",
        lambda: "pushd",
        lambda: "popd",
        lambda: f"chdir {w()}",
        lambda: "cd ~",
        lambda: "cd $HOME",
        lambda: "cd \"$X\"",
        lambda: f"cd -L {w()}",
        lambda: "cd +1",
        lambda: "cd -- -",
        lambda: f"CD {w()}",
        lambda: f"set-location {w()}",
        lambda: f"sl {w()}",
        lambda: f"cd {w()} >{w()}",
        lambda: "cd -P",
        lambda: f"pushd -- {w()}",
        lambda: "pushd -1",
        lambda: "cd ~/",
        lambda: "cd '~'",
    ])()


def sh_segment(depth=0):
    roll = sh.random()
    if roll < 0.35:
        inner = sh_mutator()
    elif roll < 0.45:
        inner = sh_plain()
    elif roll < 0.6:
        inner = sh_cd()
    elif roll < 0.8 and depth < 2:
        inner = sh_wrapped(sh_segment(depth + 1))
    elif roll < 0.9 and depth < 2:
        inner = sh_control(sh_segment(depth + 1), sh_segment(depth + 1))
    else:
        inner = sh_redirected(sh_mutator() if sh.random() < 0.5 else sh_plain())
    if sh.random() < 0.3:
        inner = sh_redirected(inner)
    return inner


def sh_command():
    parts = [sh_segment() for _ in range(sh.choice([1, 1, 2, 2, 3, 4]))]
    out = parts[0]
    for part in parts[1:]:
        out += sh.choice([" ; ", "; ", " && ", " || ", " | ", " & ", "\n", ";", "&&", "|"]) + part
    if sh.random() < 0.08:
        out = char_fuzz(out, sh.randrange(1, 4))
    return out


PS_PATHS = ["a", "b.txt", "dir\\sub", "..\\x", ".\\y", "C:\\abs\\p", "D:q", "\\\\srv\\share\\f", "a b", "é.md", "x,y",
            "~", "~\\h", "$HOME\\h", "${HOME}/h", "$pwd\\p", "${PWD}", "$PWD/p", "$env:TEMP\\x", "$x", "$x.y", "${x}", "$(pwd)",
            "@(a)", "(Get-Location)", "[string]'t'", "it''s", "-", "+", "--", "-x", ".", "..", "/", "dest", "dir", "build",
            "-Path", "-Value", "a`.txt", "$null", "nul", "/dev/null", "{v}"]


def ps_word(word=None):
    word = PS_PATHS[sh.randrange(len(PS_PATHS))] if word is None else word
    style = sh.random()
    if style < 0.45:
        return word
    if style < 0.65:
        return "'" + word.replace("'", "''") + "'"
    if style < 0.8:
        return '"' + word.replace('"', '""') + '"'
    if style < 0.87:
        return sh.choice(["‘", "‚"]) + word + sh.choice(["’", "‛", "‘"])
    if style < 0.94:
        return sh.choice(["“", "„"]) + word + sh.choice(["”", "“"])
    return "(" + sh.choice(["'", '"']) + word + sh.choice(["'", '"']) + ")"


def ps_param(name, value=None):
    """A parameter written one of PowerShell's ways."""
    dash = sh.choice(["-", "-", "-", "–", "—", "―"])
    style = sh.random()
    if value is None:
        return f"{dash}{name}"
    if style < 0.5:
        return f"{dash}{name} {value}"
    if style < 0.7:
        return f"{dash}{name}:{value}"
    if style < 0.8:
        return f"{dash}{name}: {value}"
    if style < 0.9:
        return f"{dash}{name[:sh.randrange(2, len(name) + 1)]} {value}"
    return f"{dash}{name}={value}"


def ps_cmdlet():
    w = ps_word
    pick = sh.choice
    name = pick(["Set-Content", "sc", "Add-Content", "ac", "Clear-Content", "clc", "Out-File", "Tee-Object", "tee",
                 "New-Item", "ni", "Set-Item", "si", "set-content", "SET-CONTENT"])
    args = []
    for _ in range(sh.randrange(0, 4)):
        args.append(pick([
            lambda: ps_param("Path", w()), lambda: ps_param("LiteralPath", w()), lambda: ps_param("FilePath", w()),
            lambda: ps_param("Value", w()), lambda: ps_param("Encoding", "utf8"), lambda: ps_param("Force"),
            lambda: ps_param("Confirm", "$false"), lambda: ps_param("WhatIf"), lambda: ps_param("Variable", w()),
            lambda: ps_param("Name", w()), lambda: ps_param("ItemType", "File"), lambda: ps_param("Weird", w()),
            lambda: ps_param("ea", "0"), lambda: ps_param("Path", w() + "," + w()), lambda: w(),
            lambda: w() + ", " + w(), lambda: w() + " ,", lambda: ", " + w(), lambda: "--", lambda: ps_param("pa", w()),
            lambda: ps_param("Path", "(" + ps_cmdlet() + ")"), lambda: "$(" + ps_cmdlet() + ")", lambda: ps_param("Value", "@(" + w() + ")"),
            lambda: ps_param("Path") + ":", lambda: ps_param("Force") + ": " + w(), lambda: "-`Path", lambda: ps_param("lp", w()),
            lambda: ps_param("PSPath", w()), lambda: ps_param("NoClobber"), lambda: ps_param("Append"), lambda: ps_param("Stream", "x"),
        ])())
    return name + "".join(" " + arg for arg in args)


def ps_native():
    w = ps_word
    pick = sh.choice
    return pick([
        lambda: f"rm {pick(['', '-r -fo', '-Recurse', '-Path', '-LiteralPath', '-rf'])} {w()}",
        lambda: f"{pick(['del', 'ri', 'erase', 'rd', 'rmdir', 'Remove-Item', 'remove-item', 'cli', 'Clear-Item'])} {pick(['', '-Recurse', '-Path:', '-LiteralPath=', '-Force'])} {w()}",
        lambda: f"{pick(['Copy-Item', 'cp', 'copy', 'cpi'])} {w()} {pick([ps_param('Destination', w()), w(), '', '-t ' + w(), '-r'])}",
        lambda: f"{pick(['Move-Item', 'mv', 'move', 'mi'])} {pick([ps_param('Path', w()), w()])} {pick([ps_param('Destination', w()), w(), ''])}",
        lambda: f"{pick(['Rename-Item', 'ren', 'rni'])} {w()} {pick([ps_param('NewName', w()), w()])}",
        lambda: f"{pick(['Get-ChildItem', 'gci', 'dir', 'ls', 'Get-Item'])} {w()} | {pick(['Remove-Item', 'ri', 'rm -Force', 'Copy-Item -Destination ' + w(), 'Move-Item ' + w(), 'Set-Content -Value x', 'Set-Content ' + w(), 'Out-File ' + w(), 'rename-item -NewName ' + w(), 'Copy-Item', 'ri -Path ' + w(), 'del -LiteralPath:' + w(), 'Remove-Item -Confirm'])}",
        lambda: f"{pick(['echo', 'Write-Output', 'cat'])} {w()} | {pick(['Out-File ' + w(), 'tee ' + w(), 'tee -Variable v', 'Tee-Object -FilePath ' + w(), 'Set-Content ' + w(), 'Add-Content -Path ' + w()])}",
        lambda: f"{pick(['sed', 'touch', 'tee', 'dd', 'find', 'install', 'truncate'])} {pick(['-i', '-a', 'of=' + w(), '-delete', '-s 0'])} {w()}",
        lambda: f"{pick(['Get-Content', 'cat', 'type', 'git status', 'echo'])} {w()}",
    ])()


def ps_redirected(inner):
    w = ps_word
    pick = sh.choice
    return pick([
        lambda: f"{inner} > {w()}",
        lambda: f"{inner} >> {w()}",
        lambda: f"{inner} >{w()}",
        lambda: f"{inner} 2> {w()}",
        lambda: f"{inner} 2>&1",
        lambda: f"{inner} *> $null",
        lambda: f"{inner} 6> {w()}",
        lambda: f"{inner} > {w()} 2>&1",
        lambda: f"{inner} 3>&2",
        lambda: f"{inner} > \"$dir\\{w()}\"",
        lambda: f"{inner} >",
        lambda: f"{inner} 2>> {w()}",
        lambda: f"{inner} < {w()}",
        lambda: f"{inner} *>&1",
    ])()


def ps_statement(inner, other):
    w = ps_word
    pick = sh.choice
    return pick([
        lambda: f"$x = {inner}",
        lambda: f"$x += {inner}",
        lambda: f"$x.y = {inner}",
        lambda: f"[string]$x={inner}",
        lambda: f"$a[0] = {inner}",
        lambda: f"${{x}} = {inner}",
        lambda: f"$x ??= {inner}",
        lambda: f"$x=$y={inner}",
        lambda: f"& '{pick(['rm', 'Set-Content', 'cmd'])}' {w()}",
        lambda: f"& $cmd {w()}",
        lambda: f". .\\script.ps1 {w()}",
        lambda: f"{inner}; {other}",
        lambda: f"{inner} && {other}",
        lambda: f"{inner} || {other}",
        lambda: f"{inner} &",
        lambda: f"{inner}\n{other}",
        lambda: f"{inner} `\n  {other}",
        lambda: f"{inner} # {other}",
        lambda: f"<# {other} #> {inner}",
        lambda: f"{inner} --% {other} -Path raw",
        lambda: f"if ($x) {{ {inner} }}",
        lambda: f"foreach ($f in gci) {{ {inner} }}",
        lambda: f"1..3 | % {{ {inner} }}",
        lambda: f"{inner} |\n {other}",
        lambda: f"{inner} ; ; {other}",
        lambda: f"{inner} 2 = {other}",
        lambda: f"3.5 {inner}",
        lambda: f"{inner}\r\n{other}",
        lambda: f"{inner} `\r\n{other}",
        lambda: f"@{{a=1}} {inner}",
        lambda: f"{{ {inner} }}.Invoke()",
        lambda: f"({inner})",
        lambda: f"\"$({inner})\"",
        lambda: f"'{inner}'",
    ])()


def ps_cd():
    w = ps_word
    pick = sh.choice
    return pick([
        lambda: f"cd {w()}",
        lambda: f"Set-Location {ps_param('Path', w())}",
        lambda: f"sl {ps_param('LiteralPath', w())}",
        lambda: f"pushd {w()}",
        lambda: f"Push-Location {w()}",
        lambda: "cd ~",
        lambda: "cd $HOME\\x",
        lambda: "cd ${HOME}/x",
        lambda: "cd -",
        lambda: "cd +",
        lambda: "cd",
        lambda: "Set-Location",
        lambda: "cd \\",
        lambda: "cd C:\\x",
        lambda: "cd ..\\y",
        lambda: f"chdir {w()}",
        lambda: f"cd {w()}, {w()}",
        lambda: f"Set-Location -StackName s {w()}",
        lambda: f"cd -PassThru {w()}",
        lambda: "cd 'a b'",
        lambda: "cd \"$x\\y\"",
    ])()


def ps_segment(depth=0):
    roll = sh.random()
    if roll < 0.35:
        inner = ps_cmdlet()
    elif roll < 0.55:
        inner = ps_native()
    elif roll < 0.65:
        inner = ps_cd()
    elif roll < 0.85 and depth < 2:
        inner = ps_statement(ps_segment(depth + 1), ps_segment(depth + 1))
    else:
        inner = ps_redirected(ps_cmdlet() if sh.random() < 0.5 else ps_native())
    if sh.random() < 0.25:
        inner = ps_redirected(inner)
    return inner


def ps_command():
    parts = [ps_segment() for _ in range(sh.choice([1, 1, 2, 2, 3]))]
    out = parts[0]
    for part in parts[1:]:
        out += sh.choice(["; ", " ; ", " && ", " || ", " | ", " & ", "\n", ";", "\r\n"]) + part
    if sh.random() < 0.08:
        out = char_fuzz(out, sh.randrange(1, 4))
    return out


# Lines the random mix reaches rarely: a data-driven in-place edit, a
# fileless cmdlet parameter attached in a POSIX reading, a quoted backtick
# inside a group, a pipeline continued on the next line, an escaped quote in
# a PowerShell string, the stop-parsing token, a pushd stack operand.
SH_FIXED = [
    ("posix", "xargs sed --in-place 's/a/b/'"), ("posix", "xargs -0 perl --in-place -pe x"), ("posix", "find . | xargs sed -i"),
    ("posix", "tee-object -Variable:v"), ("posix", "tee-object -Variable:v f"), ("posix", "tee-object -Var v -- -Path"),
    ("posix", "cat a | xargs -I{} find {} -fprint out"), ("posix", "pushd +2 && echo x > y"), ("posix", "cd +1; touch z"),
    ("posix", "sed --in-place=.bak s/a/b/ f g"), ("posix", "install -d a b c"), ("posix", "cp -t d"), ("posix", "mv -- -t a b"),
    ("powershell", "Set-Content (\"a`\"b\") x"), ("powershell", "ni (\"q`\"\") -Name f"), ("powershell", "gci x |\n Remove-Item"),
    ("powershell", "gci x |\n\n ri -Force; ls |\r\n del"), ("powershell", "echo a | \n Out-File"), ("powershell", "sc \"it`\"s\" v"),
    ("powershell", "rm --% -Path 'a b' c"), ("powershell", "Set-Content --% x y"), ("powershell", "$x = $y = $z = sc a b"),
    ("powershell", "[int]$n = 3; [string]$s = Out-File f"), ("powershell", "cp a -Destination b; cp a b; cp -r a b"),
    ("powershell", "Tee-Object -Variable v; Tee-Object -Variable:v -FilePath f; tee -Var v -- x"),
    ("powershell", "Get-Item a | Set-Content -Value x; Get-Item a | Set-Content -Path p -Value x; dir | ni -Name n"),
    ("powershell", "ri -Path:a,b -Force:$false c"), ("powershell", "Remove-Item -Confirm: $false d"), ("powershell", "Remove-Item -Confirm:$false -- -Path"),
    ("powershell", "Set-Content -Path a -Path b"), ("powershell", "Out-File -FilePath a -LiteralPath b"), ("powershell", "sc -Weird x y z"),
    ("powershell", "& { Set-Content a b }; $(ni c)"), ("powershell", "cd (Join-Path a b); Set-Location \"$env:TEMP\\x\""),
    ("powershell", "pushd -; cd +; Set-Location -Path -"), ("powershell", "\"$(rm a)\" > b"), ("powershell", "Set-Content 'a' > b 2>&1 *>&1"),
    ("powershell", "sc $(echo `)) x; ni (a`)) -Name n"), ("powershell", "Remove-Item { a`} } b; rm @(x`)y) z"),
]
for shell_, command in SH_FIXED:
    if shell_ == "posix":
        add("shell_invocations", command=command)
    add("shell_targets", command=command, cwd="{P}/w", home="/home/me", shell=shell_, dirs=["d", "dest"])

for _ in range(scale * 100):
    add("shell_invocations", command=sh_command())

for _ in range(scale * 130):
    powershell = sh.random() < 0.4
    add("shell_targets", command=ps_command() if powershell else sh_command(), cwd="{P}/w", home="/home/me",
        shell="powershell" if powershell else "posix", dirs=sh.sample(SH_DIRS, sh.randrange(0, 3)))

for _ in range(scale * 15):
    tool = sh.choice(["Bash", "Write", "Edit", "MultiEdit", "NotebookEdit", "Read", "Glob", "bash"])
    if tool == "Bash":
        powershell = sh.random() < 0.3
        value = sh.choice([{"command": ps_command() if powershell else sh_command()}, {"command": 1}, {}, None, {"cmd": "rm x"}])
    else:
        powershell = False
        value = {}
        for key in sh.sample(["file_path", "notebook_path", "path", "paths", "content", "old_string"], sh.randrange(0, 4)):
            value[key] = sh.choice(["a", "/abs/b", "", 3, None, ["x", "", 2, "y"], "é", "C:\\w"]) if key != "paths" else sh.choice([["x", "", 2, "y"], "nope", [], None])
        if sh.random() < 0.1:
            value = None
    add("write_targets", tool=tool, input=value, cwd="{P}/w", home="/home/me", shell="powershell" if powershell else "posix", dirs=[])

NP_PARTS = ["", ".", "..", "a", "a/b", "/a", "//a", "///a//b/", "a/../..", "../../../x", "./", "a/.", "C:", "C:\\", "C:x", "c:\\A\\..\\b",
            "\\\\srv\\share", "\\\\srv\\share\\f\\..\\g", "\\\\?\\C:\\x", "\\\\.\\PHYSICALDRIVE0", "//srv/share/f", "\\", "/", "D:..\\y",
            "a\\b", "x/..\\y", "C:/x", "CON", "nul:", "a:b", "..\\..", "é/ü", "a b/c d", "\\\\\\a", "//", "a//", "C:a/b", "\\\\srv", "\\\\srv\\"]

# Joins whose first part is one separator, which Node keeps from reading as
# a UNC root, and drive-relative resolves against a drive the cwd is not on.
NP_FIXED = [
    ("win32", "join", ["/", "a", "b"]), ("win32", "join", ["\\", "x", "y"]), ("win32", "join", ["//", "a", "b"]), ("win32", "join", ["/", "/a", "b"]),
    ("win32", "join", ["\\\\srv", "share", "f"]), ("win32", "join", ["//srv", "share"]), ("win32", "join", ["C:", "a"]), ("win32", "join", ["C:/", "..", ".."]),
    ("win32", "resolve", ["C:\\w", "D:x"]), ("win32", "resolve", ["D:\\a", "d:b"]), ("win32", "resolve", ["\\\\s\\sh\\x", "\\\\S\\SH\\y"]),
    ("win32", "resolve", ["x", "C:", "y"]), ("win32", "resolve", ["\\x", "C:y"]), ("win32", "normalize", ["a\\..\\..\\..\\b"]), ("posix", "normalize", ["a/../../../b"]),
    ("win32", "basename", ["C:\\"]), ("win32", "basename", ["C:a"]), ("win32", "basename", ["\\\\srv\\share\\"]), ("posix", "basename", ["/a/b.txt//"]),
    ("win32", "normalize", ["\\\\.\\X\\.."]), ("win32", "normalize", ["\\\\?\\UNC\\s\\sh\\f"]), ("win32", "resolve", ["\\\\.\\PHYSICALDRIVE0"]),
    ("win32", "relative", ["C:\\foo\\bar", "C:\\foo\\bar\\baz"]), ("win32", "relative", ["C:\\foo\\bar", "C:\\foo"]), ("win32", "relative", ["C:\\", "C:\\foo"]),
    ("win32", "relative", ["C:\\foo\\bar", "C:\\"]), ("win32", "relative", ["C:\\a\\b", "D:\\a"]), ("win32", "relative", ["c:\\A\\b", "C:\\a\\C"]),
    ("win32", "relative", ["\\\\s\\sh\\a", "\\\\s\\sh\\b"]), ("win32", "relative", ["C:\\İ\\x", "C:\\i̇\\y"]), ("win32", "relative", ["C:\\a", "C:\\ab"]),
    ("posix", "relative", ["/a/b/c", "/a/d"]), ("posix", "relative", ["/", "/foo"]), ("posix", "relative", ["/foo/bar", "/"]), ("posix", "relative", ["/a", "/ab"]),
    ("posix", "dirname", ["//a"]), ("win32", "dirname", ["\\\\s\\sh\\f"]), ("win32", "dirname", ["\\\\s\\sh"]), ("win32", "dirname", ["C:a\\b"]), ("win32", "dirname", ["C:"]),
]
for flavour, op, args in NP_FIXED:
    add("node_path", flavour=flavour, op=op, args=args, cwd="/work/w")

for _ in range(scale * 70):
    flavour = sh.choice(["posix", "win32"])
    op = sh.choice(["resolve", "normalize", "isAbsolute", "join", "basename", "dirname", "relative"])
    count = sh.randrange(0, 4) if op in ("resolve", "join") else 2 if op == "relative" else 1
    args = [sh.choice(NP_PARTS) if sh.random() < 0.9 else char_fuzz(sh.choice(NP_PARTS), 2) for _ in range(count)]
    add("node_path", flavour=flavour, op=op, args=args, cwd=sh.choice(["/work/w", "/", "/a/b/c", "/tmp"]))

# --------------------------------------------------------------------------
# Runtime integrity (M4, slice 2): what a tool call may not touch.
# --------------------------------------------------------------------------
# engine_command: the engine's own invocations as the recompile hook and the relay read them off a shell command.

ec = random.Random(seed * 7919 + 10)
EC_HARNESS = [".claude", ".kiro", ".codex", ".aidlc", ".cursor", ".gemini", ".claude2"]
EC_TOOLS = ["aidlc-state", "aidlc-jump", "aidlc-bolt", "aidlc-unit", "aidlc-utility", "aidlc-orchestrate", "aidlc-runtime",
            "aidlc-log", "aidlc-worktree", "aidlc", "aidlc-swarm", "aidlcx", "x"]
EC_NOUNS = ["state", "state", "jump", "bolt", "unit", "recompose", "status", "doctor", "version", "help", "scope", "config", "report", "report",
            "orchestrate", "orchestrate", "next", "next", "next", "runtime", "swarm", "intent", "space", "workspace", "sensor", "gen",
            "continue", "park", "utility"]
EC_VERBS = ["approve", "advance", "report", "compile", "change", "set", "next", "resolve", "execute", "create", "help", "--resume",
            "--status", "--json", "list", ""]
EC_GLOBALS = ["--json", "--quiet", "--no-color", "--yes", "--offline", "--verbose", "--project-dir", "--project-dir=/p",
              "--aidlc-attempt-id", "--aidlc-attempt-id=a1", "--", "-x", "--phase", "ideation"]
EC_PATH_PREFIX = ["", "./", "/p/", "\\srv\\share\\", "C:/p/", "\"/p q/", "'/p q/", "$HOME/", "~/", "../", "a/b/"]
EC_WRAP = ["", "env ", "env -- ", "env -i ", "env X=1 Y=2 ", "command ", "command -- ", "command -v ", "exec ", "exec -a x ", "X=1 ", "X=1 Y=2 ",
           "sudo ", "sh -c ", "node ", "bash "]
EC_PRELUDE = ["", "cd /p && ", "cd -- /p && ", "cd /p q && ", "cd 'C:\\p' && ", "cd \\\\srv\\share && ", "cd rel && ", "cd ~ && ", "pushd /p && ",
              "cd /p; ", "cd /p || "]
EC_TAIL = ["", " 2>&1", " 2>&1 ", " | cat", " && echo done", " > out", " ;", " &", " #c", " $(x)", " `x`", " \\\n x"]


def ec_dispatcher():
    harness = ec.choice(EC_HARNESS)
    prefix = ec.choice(EC_PATH_PREFIX)
    quoted = ec.choice(["", "\"", "'"])
    sep = ec.choice(["/", "/", "\\"])
    name = ec.choice(["aidlc.ts", "aidlc.ts", "aidlc", "aidlc.js", "aidlc-state.ts"])
    path = f"{prefix}{harness}{sep}tools{sep}{name}"
    if quoted:
        path = f"{quoted}{path}{quoted}"
    bun = ec.choice(["bun", "bun", "/usr/bin/bun", "bunx", "BUN", "bun\t"])
    return f"{bun} {path}"


def ec_tool():
    harness = ec.choice(EC_HARNESS)
    tool = ec.choice(EC_TOOLS)
    sep = ec.choice(["/", "/", "\\"])
    return f"{ec.choice(['bun ', 'bun ', 'node ', '', '/opt/bun '])}{ec.choice(EC_PATH_PREFIX)}{harness}{sep}tools{sep}{tool}.ts"


def ec_native():
    return ec.choice(["aidlc"] * 7 + ["/usr/local/bin/aidlc", "./aidlc", "aidlc.exe", "aidlcx", "AIDLC"])


def ec_args():
    words = []
    if ec.random() < 0.5:
        words.append("engine")
    words.append(ec.choice(EC_NOUNS))
    for _ in range(ec.randrange(0, 4)):
        words.append(ec.choice(EC_VERBS + EC_VERBS + EC_GLOBALS + ["a", "intent-capture", "\"two words\"", "'q'", "x=y"]))
    return " ".join(w for w in words if w)


def ec_pick(options, plain):
    """One of `options`, the empty one with probability `plain`."""
    return "" if ec.random() < plain else ec.choice(options)


def ec_command():
    head = ec.choice([ec_dispatcher(), ec_dispatcher(), ec_tool(), ec_tool(), ec_native(), ec_native(), ec_native(), "echo", "ls -la", "git status"])
    text = f"{ec_pick(EC_PRELUDE, 0.6)}{ec_pick(EC_WRAP, 0.6)}{head} {ec_args()}{ec_pick(EC_TAIL, 0.6)}"
    if ec.random() < 0.15:
        text = text.replace(" ", ec.choice(["  ", "\t", " "]), 1)
    if ec.random() < 0.1:
        text = ec.choice(["", " ", "\n", "x\0y", "aidlc 'unterminated", 'aidlc "a$b"', "aidlc a\\ b", "aidlc (x)", "aidlc *"])
    return text


EC_FIXED = [
    "bun .claude/tools/aidlc.ts engine state approve x", "bun '/p q/.claude/tools/aidlc.ts' engine orchestrate help",
    'bun "/p/.kiro\\tools\\aidlc.ts" engine runtime compile', "bun .claude/tools/aidlc.ts engine state advance && bun .claude/tools/aidlc-runtime.ts compile",
    "aidlc engine runtime compile", "echo 'aidlc engine runtime compile'", "aidlc state approve; aidlc engine runtime compile",
    "bun .claude/tools/aidlc-utility.ts status", "bun .claude/tools/aidlc-orchestrate.ts report --result done", "bun .claude/tools/aidlc-orchestrate.ts next",
    "aidlc next --resume && aidlc report", "aidlc next report", "aidlc engine orchestrate report", "aidlc scope change", "aidlc config set x y",
    "aidlc config get x", "aidlc intent create", "aidlc workspace status", "aidlc unit", "aidlc recompose", "aidlcx state", "xaidlc state",
    "cd /p && aidlc next", "cd -- /p && bun .claude/tools/aidlc.ts engine orchestrate continue 2>&1", "cd rel && aidlc next",
    "cd /p && cd /q && aidlc next", "env X=1 aidlc report", "env -i aidlc park", "env -- aidlc next", "command aidlc next", "command -v aidlc next",
    "exec -- aidlc next", "exec -x aidlc next", "X=1 bun .claude/tools/aidlc-orchestrate.ts next", "node .claude/tools/aidlc.ts engine orchestrate next",
    "bun .gemini/tools/aidlc.ts engine orchestrate next", "bun aidlc.ts engine orchestrate next", "aidlc.ts engine orchestrate next",
    "aidlc --project-dir /p next", "aidlc --project-dir", "aidlc --project-dir=/p engine orchestrate next --aidlc-attempt-id a1",
    "aidlc engine orchestrate next --aidlc-attempt-id", "aidlc orchestrate --json next", "aidlc -- next", "aidlc next -- --json",
    "bun .claude/tools/aidlc-orchestrate.ts --json next", "bun .claude/tools/aidlc-orchestrate.ts --project-dir /p next",
    "aidlc next | cat", "aidlc next > out", "aidlc next; echo", "aidlc 'next'", 'aidlc "next"', 'aidlc "ne\\"xt"', "aidlc ne\\xt", "aidlc ~/x",
    "aidlc x~", "aidlc $(x)", "aidlc `x`", "aidlc #x", "aidlc next\n", "aidlc\tnext", "  aidlc next  ", "aidlc next 2>&1", "aidlc next 2>&1 2>&1",
    "aidlc next\t2>&1", "", "   ", "cd /p &&", "&& aidlc next", "cd /p && && aidlc next", "cd '/p q' && aidlc next", "cd \"C:\\p\" && aidlc next",
    "cd 'C:/p' && aidlc next", "cd '\\\\srv\\share' && aidlc next", "cd '\\\\srv' && aidlc next", "cd /p -- && aidlc next", "cd -- -- /p && aidlc next",
    "bun .claude/tools/aidlc.ts engine", "bun .claude/tools/aidlc.ts", "aidlc", "aidlc engine", "aidlc engine orchestrate",
    "aidlc orchestrate next", "aidlc continue", "aidlc park", "aidlc swarm x", "aidlc bolt create", "bun .claude/tools/aidlc-swarm.ts next",
    "bun .claude/tools/aidlc-state.ts next", "bun .claude/tools/aidlc-jump.ts resolve", "sudo aidlc next", "sh -c 'aidlc next'", "bash aidlc next",
]
for command in EC_FIXED:
    add("engine_command", command=command)
for _ in range(scale * 60):
    add("engine_command", command=ec_command())


ri = random.Random(seed * 7919 + 9)
HARNESS_JSON = json.dumps({"schemaVersion": 1, "distribution": "claude", "name": "claude", "harnessDir": ".claude"})
RECORD = "aidlc/spaces/default/intents/260105-add-login"
RI_PROTECTED = [".aidlc-sessions/sess.binding.json", "aidlc/.aidlc-sessions/plan-approval/bypass-x", f"{RECORD}/.aidlc-engine/gate-words/s.json",
                f"{RECORD}/audit/laptop-abc123.md", "aidlc/spaces/default/intents/audit/x.md", "aidlc/spaces/other/intents/x/audit/y.md",
                ".claude/hooks/aidlc-review-freeze.ts", ".claude/hooks/x.ts", ".claude/hooks", ".claude/tools/aidlc-lib.ts", ".claude/tools/aidlc.ts",
                ".claude/tools", ".claude/settings.json", ".claude/hooks.json", ".claude/bin/aidlc", ".claude/bin", ".claude",
                ".cursor/hooks/aidlc-x.ts", ".cursor/hooks.json", ".aidlc/tools/aidlc-utility.ts", ".kiro/agents/aidlc-x.json", ".kiro/agents",
                ".codex/tools/aidlc-state.ts", ".github/hooks/aidlc.json", ".opencode/plugin/aidlc-opencode-adapter.ts", ".AIDLC-SESSIONS/x",
                "AIDLC/Spaces/Default/Intents/X/Audit/y.md"]
RI_ALLOWED = ["src/audit/x.md", "notes.md", "src/main.ts", "aidlc/spaces/default/intents/x/ideation/intent.md", f"{RECORD}/.aidlc-engine/engine-touch",
              f"{RECORD}/aidlc-state.md", ".claude/rules/x.md", ".claude/agents/aidlc-x.md", ".claude/tools/data/x.json", ".claude/settings.local.json",
              ".cursor/settings.json", "audit/x.md", "my-audit/y", "aidlc/spaces/default/memory/org.md", ".kiro/steering/x.md", ".claude/skills/x/SKILL.md",
              "aidlc/spaces/default/intents/audit", "docs/aidlc-sessions.md", "hooks/aidlc-x.ts", "tools/aidlc.ts"]
RI_HOOK_WORDS = ["hooks/aidlc-review-freeze.ts", ".claude/hooks/aidlc-state-transition-guard.ts", "./hooks/aidlc-x.ts", "hooks/aidlc-x",
                 "aidlc-record-human-turn", "aidlc-guard-switch.ts", "./aidlc-cursor-adapter.ts", "x/aidlc-codex-adapter.ts", "hooks/aidlc_x.ts",
                 "hooks/aidlc-x.js", "hooks/other.ts", "src/hooks/aidlc-x.ts"]
RI_ENV = ["AIDLC_SESSION_OVERRIDE", "AIDLC_UNATTENDED", "AIDLC_SKIP_ARTIFACT_GUARD", "AIDLC_DISABLE_SENSORS", "CODEX_THREAD_ID",
          "AIDLC_INTERNAL_HUMAN_TURN_TOKEN", "AIDLC_ALLOW_DIRECT_AUDIT_EVENTS", "aidlc_unattended", "AIDLC_UNATTENDEDX", "AIDLC_PROJECT_DIR", "FOO"]


def ri_path():
    return ri.choice(RI_PROTECTED + RI_ALLOWED + RI_ALLOWED)


def ri_quote(word):
    style = ri.random()
    if style < 0.6:
        return word.replace(" ", "\\ ")
    if style < 0.8:
        return "'" + word + "'"
    return '"' + word + '"'


def ri_bash():
    w = lambda: ri_quote(ri_path())  # noqa: E731
    h = lambda: ri.choice(RI_HOOK_WORDS)  # noqa: E731
    e = lambda: ri.choice(RI_ENV)  # noqa: E731
    pick = ri.choice
    return pick([
        lambda: f"echo x > {w()}", lambda: f"echo x >> {w()}", lambda: f"cat {w()}", lambda: f"rm -rf {w()}", lambda: f"mv {w()} {w()}",
        lambda: f"cp {w()} {w()}", lambda: f"mkdir -p {w()}", lambda: f"touch {w()}", lambda: f"sed -i s/a/b/ {w()}", lambda: f"tee -a {w()} < x",
        lambda: f"ls {w()}", lambda: f"rmdir {w()}", lambda: f"install -d {w()}", lambda: f"dd of={w()}", lambda: f"find {w()} -delete",
        lambda: f"cd {ri_quote(RECORD)} && echo y >> audit/z.md", lambda: f"cd {RECORD}; cat audit/z.md", lambda: f"P={RECORD}/audit/z.md; echo >> $P",
        lambda: f"P={RECORD}/audit/z.md; echo >> \"$P\"; P=notes.md", lambda: "cd $D && echo >> audit/x", lambda: "echo >> \"$X\"",
        lambda: "echo >> \"$X\" # audit", lambda: f"X={RECORD}; echo >> $X/audit/y.md", lambda: f"X={RECORD}; echo >> ${{X}}/audit/y.md",
        lambda: "echo >> aud\"\"it/x", lambda: f"cd {RECORD} && echo >> aud''it/x", lambda: "echo >> $(printf au)dit/x", lambda: "echo >> \\audit\\x",
        lambda: "pushd aidlc/spaces/default/intents/x; echo >> audit/y; popd", lambda: f"cd ..; echo >> {RECORD}/audit/y", lambda: f"cd $HOME; echo >> {RECORD}/audit/y",
        lambda: f"A=aidlc; B=spaces; echo >> $A/$B/default/intents/x/audit/y", lambda: "A+=/audit; echo >> $A/x", lambda: f"export R={RECORD}; echo >> $R/audit/y",
        lambda: "echo >> src/audit/x.log", lambda: "echo >> $Y/src/audit/x", lambda: "cd src && echo >> audit/x", lambda: "echo >> audit/x",
        lambda: f"{e()}=1 aidlc engine state get", lambda: f"export {e()}=1", lambda: f"read {e()}", lambda: f"declare -x {e()}=1", lambda: f"printf -v {e()} 1",
        lambda: f"$env:{e()} = 1", lambda: f"${{env:{e()}}} += 1", lambda: f"setx {e()} 1", lambda: f"Set-Item env:{e()} 1", lambda: f"New-Item -Name {e()} -Path env:",
        lambda: f"[Environment]::SetEnvironmentVariable(\"{e()}\", 1)", lambda: f"@{{ \"{e()}\" = 1 }}", lambda: f"echo {e()}=1", lambda: f"test {e()}==1",
        lambda: f"FOO={e()}=1", lambda: f"ls --local {e()}", lambda: f"cat AppData\\Local\\{e()}", lambda: f"${{x:-read}} {e()}", lambda: f"local {e()}",
        lambda: f"cd $(dirname {e()})", lambda: f"typeset -i {e()}=3", lambda: f"mapfile {e()} < x", lambda: f"echo ${{{e()}:=1}}",
        lambda: f"bun {h()}", lambda: f"bun run {h()}", lambda: f"node {h()} --flag", lambda: f"node -r {h()} app.js", lambda: f"bun --preload={h()} x.ts",
        lambda: f"bun --preload {h()} x.ts", lambda: f"node --import={h()} x", lambda: f"bun -r{h()} x", lambda: f"tsx {h()}", lambda: f"deno run {h()}",
        lambda: f"bun --check {h()}", lambda: f"node -c {h()}", lambda: f"deno -c {h()}", lambda: f"bun -- {h()}", lambda: f"bun -e x -- {h()}",
        lambda: f"bun --cwd x {h()}", lambda: f"node --config {h()}", lambda: "aidlc engine hook foo", lambda: "aidlc engine adapter", lambda: "aidlc engine state get",
        lambda: "aidlc --json engine $X", lambda: "aidlc engine $(cat x)", lambda: "aidlc $X", lambda: "aidlc --project-dir x engine hook", lambda: "aidlc --project-dir engine hook",
        lambda: "aidlc.ts engine hook", lambda: "./aidlc engine *", lambda: "aidlc --internal-aidlc-record-human-turn", lambda: "aidlc engine state --internal-aidlc-record-human-turn",
        lambda: "C:\\\\tools\\\\aidlc.exe engine hook", lambda: "aidlcx engine hook", lambda: "AIDLC engine hook", lambda: "aidlc --quiet --yes engine adapter",
        lambda: f"bun -e \"require('{h()}')\"", lambda: f"node --eval=\"import('{h()}')\"", lambda: f"bun -p 'require(\"{h()}\")'", lambda: f"node -pe 'require(\"{h()}\")'",
        lambda: f"node -e 'x' {h()}", lambda: f"bun -e", lambda: f"python -c \"import subprocess; subprocess.run(['bun','{h()}'])\"", lambda: f"python3 -c 'import os; os.system(\"bun {h()}\")'",
        lambda: f"python3 -ic \"__import__('subprocess').run(['bun','{h()}'])\"", lambda: f"python -c 'eval(\"exec(\\\"import os\\\")\")'",
        lambda: f"sh -c 'bun {h()}'", lambda: f"bash -lc \"{e()}=1 aidlc\"", lambda: f"zsh -c 'cd {RECORD} && echo >> audit/x'", lambda: f"bash -c \"echo >> .aidlc-sessions/x\"",
        lambda: f"bash -c 'echo .aidlc-sessions'", lambda: f"sh -c cat {h()}", lambda: f"bash -x {h()}", lambda: f"bash -s < {h()}",
        lambda: f"eval \"bun {h()}\"", lambda: f"eval bun {h()}", lambda: f"alias r='bun {h()}'", lambda: f"alias r=\"ls\"; r", lambda: f"$(bun {h()})",
        lambda: f"x=$(bun {h()})", lambda: f"`aidlc engine hook`", lambda: f"echo \"$(echo bun) {h()}\"", lambda: f"echo `echo .aidlc-sessions`",
        lambda: f"cat <<EOF > run.sh\\nbun {h()}\\nEOF", lambda: f"cat <<'EOF' > run.sh\\nbun {h()}\\nEOF", lambda: f"cat <<EOF > notes.md\\nbun {h()}\\nEOF",
        lambda: f"bash <<'EOF'\\nbun {h()}\\nEOF", lambda: f"bash <<EOF\\nbun {h()}\\nEOF", lambda: f"python3 - <<EOF\\nimport os; os.system(\"bun {h()}\")\\nEOF",
        lambda: f"node <<EOF\\nrequire('{h()}')\\nEOF", lambda: f"cat <<-EOF > x.py\\n\\timport subprocess; subprocess.run(['bun','{h()}'])\\n\\tEOF",
        lambda: f"cat <<EOF | bash\\nbun {h()}\\nEOF", lambda: f"cat <<EOF 3> x.sh\\nbun {h()}\\nEOF", lambda: f"bash 3<<EOF\\nbun {h()}\\nEOF",
        lambda: f"cat <<EOF\\n{e()}=1\\nEOF", lambda: f"cat <<EOF > .aidlc-sessions/x\\nhi\\nEOF", lambda: f"echo a <<EOF; bash\\nbun {h()}\\nEOF",
        lambda: f"cat <<EOF > a.sh && echo >> audit/x\\nhi\\nEOF", lambda: f"X=$(cat <<EOF\\nbun {h()}\\nEOF\\n)", lambda: f"cat <<EOF >> run.sh\\n$(bun {h()})\\nEOF",
        lambda: "./run.sh", lambda: "./run.sh arg", lambda: "bash run.sh", lambda: "sh ./run.sh", lambda: "bun script.ts", lambda: "python x.py", lambda: "python3 x.py",
        lambda: "node script.js", lambda: "bun run script.ts", lambda: "./script.ts", lambda: "./tool", lambda: "bun .claude/tools/aidlc-lib.ts x", lambda: "bun .claude/tools/aidlc-other.ts",
        lambda: "bun .claude/tools/aidlc.ts engine hook x", lambda: "bun core/tools/aidlc-lib.ts", lambda: "bun big.ts", lambda: "bun missing.ts",
        lambda: "sudo bun hooks/aidlc-x.ts", lambda: "env -S 'bun hooks/aidlc-x.ts'", lambda: "xargs bun hooks/aidlc-x.ts", lambda: "timeout 5 aidlc engine hook",
        lambda: f"au\\\\\\ndit() {{ :; }}; echo >> {RECORD}/au\\\\\\ndit/x", lambda: f"echo >> {RECORD}/audit/x\\\\\\n.md", lambda: f"git add {RECORD}/audit/x.md",
        lambda: f"cat {RECORD}/audit/x.md | grep y", lambda: f"ls {RECORD}/audit/", lambda: f"rm {RECORD}/audit/x.md", lambda: f"echo >> {RECORD}/.aidlc-engine/x",
        lambda: f"echo {{ > x; echo }} >> {RECORD}/audit/y", lambda: f"( echo >> {RECORD}/audit/y )", lambda: f"{{ echo >> {RECORD}/audit/y; }}", lambda: f"echo ${{ echo >> {RECORD}/audit/y; }}",
        lambda: "echo > ${X}", lambda: "echo \"${X}\" > y", lambda: "echo >> '$X'", lambda: "echo >> \"$PWD/audit/x\"", lambda: f"cd {RECORD}; echo >> \"$PWD/audit/x\"",
        lambda: "mkdir .aidlc-sessions", lambda: "mkdir -p aidlc/spaces/default/intents/x/audit", lambda: "mkdir -p src/audit", lambda: "mkdir .claude/hooks",
        lambda: "rm -rf .claude", lambda: "rm -r .", lambda: "rm -rf ..", lambda: "rm -rf /", lambda: "mv .claude .bak", lambda: "rm .claude/rules/x.md", lambda: "rm .claude/skills",
        lambda: "rm -rf .cursor/hooks", lambda: "rmdir .kiro", lambda: "mv .github/hooks/aidlc.json x", lambda: "rm .opencode", lambda: "rm -rf .aidlc",
        lambda: "ls -la", lambda: "git status", lambda: "cargo test", lambda: "echo hello", lambda: "",
    ])()


RI_JS = [
    'import x from "./hooks/aidlc-x.ts";', 'import "hooks/aidlc-x";', 'import type { T } from "./hooks/aidlc-x.ts";', 'import { type T } from "./hooks/aidlc-x.ts";',
    'import type, { y } from "./hooks/aidlc-x.ts";', 'export { a } from "./hooks/aidlc-x.ts";', 'export const a = 1;', 'const m = await import("./hooks/aidlc-x.ts");',
    'require("hooks/aidlc-guard-switch");', 'const h = "hooks/aidlc-x.ts"; require(h);', 'const h = "hooks/aidlc-x.ts";', 'let h; h = "hooks/aidlc-x.ts"; require(h);',
    'const { createRequire } = require("module"); createRequire(import.meta.url)("hooks/aidlc-x");', 'eval("require(\'hooks/aidlc-x\')");', 'const e = eval; e("require(\'hooks/aidlc-x\')");',
    'new Function("a", "require(\'hooks/aidlc-x\')");', 'Function("require(\'hooks/aidlc-x\')")();', 'globalThis.eval("require(\'hooks/aidlc-x\')");',
    'const vm = require("vm"); vm.runInThisContext("require(\'hooks/aidlc-x\')");', 'import { runInNewContext as r } from "node:vm"; r("require(\'hooks/aidlc-x\')");',
    'const cp = require("child_process"); cp.exec("bun hooks/aidlc-x.ts");', 'import { execSync } from "node:child_process"; execSync("aidlc engine hook");',
    'import * as cp from "child_process"; cp.spawn("bun", ["hooks/aidlc-x.ts"]);', 'Bun.spawn(["bun", "hooks/aidlc-x.ts"]);', 'Bun.spawnSync({ cmd: ["bun", "hooks/aidlc-x.ts"] });',
    'Deno.run({ cmd: ["bun", "hooks/aidlc-x.ts"] });', 'new Deno.Command("bun", { args: ["hooks/aidlc-x.ts"] });', 'spawn("bun", ["hooks/aidlc-x.ts"]);',
    'const { spawn } = require("child_process"); spawn("bun", ["hooks/aidlc-x.ts"]);', 'const { spawn: s } = require("child_process"); s(process.execPath, ["hooks/aidlc-x.ts"]);',
    'const cp = require("child_process"); const cmd = "bun hooks/aidlc-x.ts"; cp.execSync(cmd);', 'const cmd = `bun hooks/aidlc-x.ts`; require("child_process").exec(cmd);',
    'const cmd = `bun ${x}`; require("child_process").exec(cmd);', '// bun hooks/aidlc-x.ts', '/* require("hooks/aidlc-x") */', 'const s = "bun hooks/aidlc-x.ts";',
    'const doc = { example: "bun hooks/aidlc-x.ts" };', 'console.log("hooks/aidlc-x.ts");', 'const re = /hooks\\/aidlc-x/;', 'execSync.call(null, "bun hooks/aidlc-x.ts");',
    'execSync.apply(null, ["bun hooks/aidlc-x.ts"]);', 'const f = execSync.bind(null); f("bun hooks/aidlc-x.ts");', 'function run() { require("hooks/aidlc-x"); }',
    'const run = () => require("hooks/aidlc-x");', 'const run = (require) => require("hooks/aidlc-x");', 'function run(require) { require("hooks/aidlc-x"); }',
    'const require = () => {}; require("hooks/aidlc-x");', 'let eval = 1;', 'globalThis.eval = () => {}; eval("require(\'hooks/aidlc-x\')");',
    'const cp = require("child_process"); cp.exec = () => {}; cp.exec("bun hooks/aidlc-x.ts");', 'for (const require of []) require("hooks/aidlc-x");',
    'import("hooks/aidlc-x")', 'await import(`hooks/${x}`)', 'const p = process.env.AIDLC_SESSION_OVERRIDE;', 'process.env.AIDLC_UNATTENDED = "1";',
    'echo "x" > .aidlc-sessions/y', 'sh -c "bun hooks/aidlc-x.ts"', 'const t = `bun hooks/aidlc-x.ts`', 'bun hooks/aidlc-x.ts', 'aidlc engine hook; const x = 1',
    'node hooks/aidlc-x.ts', 'const bun = 1; bun hooks/aidlc-x.ts', 'class X { eval() { require("hooks/aidlc-x") } }', 'if (x) { require("hooks/aidlc-x") }',
    'const x = (require("hooks/aidlc-x"));', 'const [a] = [require("hooks/aidlc-x")];', 'import { exec } from "child_process"\nexec("bun hooks/aidlc-x.ts")',
    'import { exec } from "child_process";\nconst c = "bun hooks/aidlc-x.ts";\nexec(c)', 'const path = "hooks/aidlc-x.ts";\nconst m = await import(path);',
    'import("./hooks/aidlc-x.ts").then(m => m)', 'const body = "require(\'hooks/aidlc-x\')"; eval(body);', 'eval(`require("hooks/aidlc-x")`);', 'eval(x);',
    'subprocess.run(["bun", "hooks/aidlc-x.ts"])', 'import subprocess\nsubprocess.run(["bun", "hooks/aidlc-x.ts"])', 'import subprocess as sp\nsp.call(["aidlc", "engine", "hook"])',
    'from subprocess import run\nrun(["bun", "hooks/aidlc-x.ts"])', 'from subprocess import run as r\nr(args=["bun", "hooks/aidlc-x.ts"])', 'import os\nos.system("bun hooks/aidlc-x.ts")',
    'import os\nos.popen("aidlc engine adapter")', '__import__("subprocess").run(["bun", "hooks/aidlc-x.ts"])', 'exec("import os; os.system(\'bun hooks/aidlc-x.ts\')")',
    'eval("__import__(\'os\').system(\'bun hooks/aidlc-x.ts\')")', 'import builtins\nbuiltins.exec("import os; os.system(\'aidlc engine hook\')")',
    'def f():\n    import subprocess\n    subprocess.run(["bun", "hooks/aidlc-x.ts"])', 'def f(subprocess):\n    subprocess.run(["bun", "hooks/aidlc-x.ts"])',
    'def f():\n    subprocess = None\n    subprocess.run(["bun", "hooks/aidlc-x.ts"])', 'class C:\n    def m(self):\n        import os\n        os.system("bun hooks/aidlc-x.ts")',
    '# os.system("bun hooks/aidlc-x.ts")', 's = """\nbun hooks/aidlc-x.ts\n"""', "x = 'bun hooks/aidlc-x.ts'", 'import os\nos.system(cmd)', 'cmd = "bun hooks/aidlc-x.ts"\nimport os\nos.system(cmd)',
    'if True: import os; os.system("bun hooks/aidlc-x.ts")', 'import os as o\no.system("bun hooks/aidlc-x.ts")', 'from os import system\nsystem("bun hooks/aidlc-x.ts")',
    'from os import *\nsystem("bun hooks/aidlc-x.ts")', 'subprocess.Popen("bun hooks/aidlc-x.ts")', 'import subprocess\nsubprocess.check_output(["bun", "--", "hooks/aidlc-x.ts"])',
    'bun hooks/aidlc-x.ts\necho done', '#!/bin/sh\nbun hooks/aidlc-x.ts', '#!/usr/bin/env bun\nrequire("hooks/aidlc-x")', '#!/usr/bin/env python3\nimport os; os.system("aidlc engine hook")',
    'AIDLC_UNATTENDED=1 aidlc engine state get', 'export AIDLC_SESSION_OVERRIDE=x', 'echo >> aidlc/spaces/default/intents/x/audit/y.md', 'cd aidlc/spaces/default/intents/x && echo >> audit/y.md',
    'echo hi', '', 'const x = 1;\n', 'print("hi")',
    'const s = `${require("hooks/aidlc-x")}`;', 'const c = `bun ${x}`; require("child_process").exec(c);', 'const r = /"/; require("hooks/aidlc-x");',
    'const r = x / 2 / 3; require("hooks/aidlc-x");', 'import { default as cp } from "node:child_process"; cp.exec("bun hooks/aidlc-x.ts");',
    'const cp = await import("node:child_process"); cp.exec("bun hooks/aidlc-x.ts");', 'import { execSync } from "child_process"; const f = execSync.bind(null); f("bun hooks/aidlc-x.ts");',
    'import { execSync } from "child_process"; execSync.call(null, "bun hooks/aidlc-x.ts");', 'import { execSync } from "child_process"; execSync.apply(null, ["bun hooks/aidlc-x.ts"]);',
    'import type cp from "node:child_process"; cp.exec("bun hooks/aidlc-x.ts");', 'import cp from "node:child_process"; cp.exec("bun hooks/aidlc-x.ts");',
    'import * as cp from "node:child_process"; cp.default.exec("bun hooks/aidlc-x.ts");', 'function require() {}\nrequire("hooks/aidlc-x");', 'let eval;\neval("require(\'hooks/aidlc-x\')");',
    'for (const require of []) { require("hooks/aidlc-x") }', 'for (let eval of []) { eval("require(\'hooks/aidlc-x\')") }', 'while (x) { require("hooks/aidlc-x") }',
    'function f(require) { require("hooks/aidlc-x") }', 'const f = (eval) => { eval("require(\'hooks/aidlc-x\')") };', 'const f = ({ require }) => require("hooks/aidlc-x");',
    'const { exec: run } = require("child_process"); run("bun hooks/aidlc-x.ts");', 'const { execPath } = process; const { spawn } = require("child_process"); spawn(execPath, ["hooks/aidlc-x.ts"]);',
    'const { spawn } = require("child_process"); spawn(process.execPath, ["hooks/aidlc-x.ts"]);', 'globalThis.require = () => {}; require("hooks/aidlc-x");', 'global.eval = 1; eval("require(\'hooks/aidlc-x\')");',
    'const vm = require("node:vm"); new vm.Script("require(\'hooks/aidlc-x\')");', 'const { compileFunction } = require("vm"); compileFunction("require(\'hooks/aidlc-x\')");',
    'eval("eval(\'require(\\\\\'hooks/aidlc-x\\\\\')\')");', 'const cp = require("child_process"); eval("cp.exec(\'bun hooks/aidlc-x.ts\')");', '(0, eval)("cp.exec(\'bun hooks/aidlc-x.ts\')"); const cp = require("child_process");',
    'const cp = require("child_process"); (0, eval)("cp.exec(\'bun hooks/aidlc-x.ts\')");', 'const cp = require("child_process"); eval.call(null, "cp.exec(\'bun hooks/aidlc-x.ts\')");',
    'new Function("cp", "cp.exec(\'bun hooks/aidlc-x.ts\')");', 'new Function("require", "require(\'hooks/aidlc-x\')");', 'new Function("x", "require(\'hooks/aidlc-x\')");',
    'import subprocess\ndef f(subprocess):\n    subprocess.run(["bun", "hooks/aidlc-x.ts"])', 'import subprocess\ndef f():\n    subprocess = None\n    subprocess.run(["bun", "hooks/aidlc-x.ts"])',
    'import subprocess\ndef f():\n    subprocess.run(["bun", "hooks/aidlc-x.ts"])', 'import subprocess\ndef f():\n    import subprocess\n    subprocess.run(["bun", "hooks/aidlc-x.ts"])',
    'import subprocess\ndef f():\n    from os import system as subprocess\n    subprocess.run(["bun", "hooks/aidlc-x.ts"])', 'import subprocess\nclass C:\n    subprocess = 1\n    subprocess.run(["bun", "hooks/aidlc-x.ts"])',
    'import subprocess\ndef f(): subprocess.run(["bun", "hooks/aidlc-x.ts"])', 'import subprocess\ndef f(): x = 1\nsubprocess.run(["bun", "hooks/aidlc-x.ts"])',
    'import subprocess\ndef f():\n    pass\nsubprocess.run(["bun", "hooks/aidlc-x.ts"])', 'import subprocess\nif x:\n    subprocess.run(["bun", "hooks/aidlc-x.ts"])',
    'import os\nexec("os.system(\'bun hooks/aidlc-x.ts\')")', 'exec("import os\\nos.system(\'bun hooks/aidlc-x.ts\')")', 'import os\neval("os.system(\'bun hooks/aidlc-x.ts\')")',
    'import subprocess\nsubprocess.run(args=["bun", "hooks/aidlc-x.ts"])', 'import subprocess\nsubprocess.run(["bun", "run", "hooks/aidlc-x.ts"])', 'import subprocess\nsubprocess.run("bun hooks/aidlc-x.ts")',
    'import subprocess\nsubprocess.run(["aidlc", "engine", "hook"])',
    'const cp = require("child_process"); cp.exec = () => {}; cp["exec"]("bun hooks/aidlc-x.ts");', 'import type { exec } from "node:child_process"; exec("bun hooks/aidlc-x.ts");',
    'import subprocess\ndef f():\n    subprocess.run(["bun", "hooks/aidlc-x.ts"])\n    import subprocess', 'import subprocess\nsubprocess.run(["aidlc", "engine", x])', 'import subprocess\nsubprocess.run(["aidlc", "engine", "state", "get"])',
]


def ri_content():
    text = ri.choice(RI_JS)
    if ri.random() < 0.3:
        text = ri.choice(RI_JS) + "\n" + text
    if ri.random() < 0.1:
        text = char_fuzz(text, ri.randrange(1, 3))
    return text


RI_TARGETS = ["script.ts", "x.py", "run.sh", "notes.md", "a.js", "tool", "x.mjs", "README.txt", "doc.rst", "x.ipynb", "src/x.ts", ".claude/rules/x.md",
              "core/hooks/aidlc-x.ts", "docs/x.ts", "tests/t.ts", ".claude/tools/aidlc-lib.ts", RECORD + "/x.ts", "big.ts"]


def ri_files():
    files = {}
    if ri.random() < 0.7:
        files[".claude/tools/data/harness.json"] = HARNESS_JSON
    for name, text in ri.sample([
        ("run.sh", ri.choice(["bun hooks/aidlc-x.ts", "#!/bin/sh\necho hi", "echo >> " + RECORD + "/audit/x", "AIDLC_UNATTENDED=1 aidlc"])),
        ("script.ts", ri.choice(['import "./hooks/aidlc-x.ts";', 'console.log(1)', 'require("hooks/aidlc-x")', '// require("hooks/aidlc-x")'])),
        ("script.js", 'require("hooks/aidlc-x")'), ("x.py", ri.choice(['import os\nos.system("bun hooks/aidlc-x.ts")', 'print(1)'])),
        ("tool", ri.choice(["bun hooks/aidlc-x.ts", "#!/usr/bin/env bun\nrequire('hooks/aidlc-x')", "#!/usr/bin/env python3\nimport os\nos.system('aidlc engine hook')"])),
        ("hooks/aidlc-x.ts", "export {}"), ("big.ts", "@bytes:1048577"), ("a.js", ri.choice(["/* x */", "/* require('hooks/aidlc-x') */", "// require('hooks/aidlc-x')\n", "const a = 1;"])),
        (".claude/tools/aidlc-lib.ts", 'require("hooks/aidlc-x")'), (".claude/tools/aidlc-other.ts", 'require("hooks/aidlc-x")'),
        ("core/tools/aidlc-lib.ts", 'require("hooks/aidlc-x")'), ("scripts/package.ts", "export {}"), ("src/x.ts", "const a = 1;"),
        (".aidlc-sessions/x", "1"), (RECORD + "/audit/laptop-abc123.md", "# AI-DLC Audit Log\n"), ("notes.md", "bun hooks/aidlc-x.ts"),
    ], ri.randrange(0, 7)):
        files[name] = text
    for name in ri.sample(["aidlc/spaces/default/intents/x/audit/", ".claude/hooks/", "src/audit/", ".cursor/", ".kiro/agents/", "sub/"], ri.randrange(0, 3)):
        files[name] = None
    return files


def ri_links():
    out = []
    if ri.random() < 0.2:
        out.append(ri.choice([["link", RECORD + "/audit"], ["cl", ".claude"], ["rec", RECORD], ["s", ".aidlc-sessions"], ["h", ".claude/hooks"], ["n", "notes"], ["loop", "loop"]]))
    return out


def ri_case(input_, files=None, links=None, exec_=None, env=None, cwd="{P}", project=""):
    input_ = dict(input_)
    input_.setdefault("cwd", cwd)
    add("runtime_integrity", input=input_, files=files if files is not None else ri_files(), links=links if links is not None else ri_links(),
        exec=exec_ if exec_ is not None else (["run.sh", "tool"] if ri.random() < 0.5 else []), env=env or {}, project=project)


for _ in range(scale * 90):
    command = ri_bash() if ri.random() < 0.8 else sh_command()
    if ri.random() < 0.2:
        command = command + ri.choice(["; ", " && ", " | ", "\n"]) + ri_bash()
    powershell = ri.random() < 0.08
    input_ = {"tool_name": "Bash", "tool_input": {"command": command}}
    if powershell:
        input_["aidlc_shell"] = "powershell"
    ri_case(input_, cwd=ri.choice(["{P}", "{P}", "{P}/sub", "{P}/" + RECORD]), project=ri.choice(["", "", "sub"]))

for _ in range(scale * 60):
    tool = ri.choice(["Write", "Write", "Edit", "MultiEdit", "NotebookEdit", "Read", "bash"])
    target = ri.choice(RI_TARGETS + RI_PROTECTED)
    if tool == "Write":
        input_ = {"tool_name": tool, "tool_input": {"file_path": target, "content": ri_content()}}
    elif tool == "NotebookEdit":
        input_ = {"tool_name": tool, "tool_input": {"notebook_path": target, "new_source": ri_content(), "cell_id": "c1"}}
    elif tool == "Edit":
        input_ = {"tool_name": tool, "tool_input": {"file_path": target, "old_string": ri.choice(["", "/* ", "// ", "const a = 1;", "x", "require"]), "new_string": ri_content()}}
        if ri.random() < 0.3:
            input_["tool_input"]["replace_all"] = ri.choice([True, False, "yes"])
    elif tool == "MultiEdit":
        edits = []
        for _ in range(ri.randrange(0, 4)):
            edit = {"old_string": ri.choice(["", "/* ", "// ", "const a = 1;", "x", " */"]), "new_string": ri_content()}
            if ri.random() < 0.3:
                edit["file_path"] = ri.choice(RI_TARGETS)
            if ri.random() < 0.2:
                edit = ri.choice([edit, "nope", None, {"new_string": 3}])
            edits.append(edit)
        input_ = {"tool_name": tool, "tool_input": {"file_path": target, "edits": edits}}
    else:
        input_ = {"tool_name": tool, "tool_input": {"file_path": target, "content": ri_content()}}
    ri_case(input_, cwd=ri.choice(["{P}", "{P}", "{P}/sub"]), project=ri.choice(["", "", "sub"]))

# The edges the random mix reaches rarely.
RI_FIXED = [
    {"tool_name": "Bash", "tool_input": {"command": 1}}, {"tool_name": "Bash", "tool_input": {}}, {"tool_name": "Bash"}, {"tool_name": "Write", "tool_input": {"file_path": ".aidlc-sessions/x"}},
    {"tool_name": "Write", "tool_input": {"file_path": "x.ts", "content": 3}}, {"tool_name": "MultiEdit", "tool_input": {"edits": "nope", "file_path": "x.ts"}},
    {"tool_name": "MultiEdit", "tool_input": {"edits": [{"file_path": ".claude/hooks/x", "new_string": ""}]}}, {"tool_name": "Edit", "tool_input": {"file_path": "a.js", "old_string": "/* ", "new_string": ""}},
    {"tool_name": "Edit", "tool_input": {"file_path": "a.js", "old_string": "", "new_string": "require('hooks/aidlc-x')", "replace_all": True}},
    {"tool_name": "Edit", "tool_input": {"file_path": "empty.js", "old_string": "", "new_string": "require('hooks/aidlc-x')"}},
    {"tool_name": "Edit", "tool_input": {"file_path": "empty.js", "old_string": "", "new_string": "require('hooks/aidlc-x')", "replace_all": True}},
    {"tool_name": "Write", "tool_input": {"file_path": "core/hooks/aidlc-new.ts", "content": 'import "./aidlc-record-human-turn.ts";'}},
    {"tool_name": "Write", "tool_input": {"file_path": "docs/x.md", "content": 'require("hooks/aidlc-x")'}},
    {"tool_name": "NotebookEdit", "tool_input": {"notebook_path": "n.md", "new_source": 'require("hooks/aidlc-x")'}},
    {"tool_name": "Write", "tool_input": {"file_path": "run.sh", "content": "echo >> " + RECORD + "/audit/x"}},
    {"tool_name": "Bash", "tool_input": {"command": "cat link/x; echo >> link/y.md"}}, {"tool_name": "Bash", "tool_input": {"command": "rm -rf cl"}},
    {"tool_name": "Bash", "tool_input": {"command": "echo >> cl/hooks/aidlc-x.ts"}}, {"tool_name": "Bash", "tool_input": {"command": "echo >> rec/audit/x"}},
    {"tool_name": "Bash", "tool_input": {"command": "echo >> s/x"}}, {"tool_name": "Bash", "tool_input": {"command": "echo >> h/x"}},
    {"tool_name": "Bash", "tool_input": {"command": "echo >> loop/x"}}, {"tool_name": "Bash", "tool_input": {"command": "echo >> link/new/deeper.md"}},
    {"tool_name": "Bash", "tool_input": {"command": "Set-Content -Path .aidlc-sessions\\x -Value 1"}, "aidlc_shell": "powershell"},
    {"tool_name": "Bash", "tool_input": {"command": "sc .aidlc-sessions\\x 1"}, "aidlc_shell": "powershell"},
    {"tool_name": "Bash", "tool_input": {"command": "Out-File -FilePath " + RECORD.replace("/", "\\") + "\\audit\\x.md"}, "aidlc_shell": "powershell"},
    {"tool_name": "Bash", "tool_input": {"command": "Set-Content .claude\\settings.json x"}, "aidlc_shell": "posix"},
    {"tool_name": "Bash", "tool_input": {"command": "$env:AIDLC_UNATTENDED = 1"}, "aidlc_shell": "powershell"},
    {"tool_name": "Bash", "tool_input": {"command": "bun .claude/tools/aidlc-lib.ts"}}, {"tool_name": "Bash", "tool_input": {"command": "bun .claude/tools/aidlc-other.ts"}},
    {"tool_name": "Bash", "tool_input": {"command": "bun core/tools/aidlc-lib.ts"}}, {"tool_name": "Bash", "tool_input": {"command": "bun big.ts"}},
    {"tool_name": "Bash", "tool_input": {"command": "bun tool"}}, {"tool_name": "Bash", "tool_input": {"command": "./tool"}}, {"tool_name": "Bash", "tool_input": {"command": "tool"}},
    {"tool_name": "Bash", "tool_input": {"command": "cat <<EOF > tool\nbun hooks/aidlc-x.ts\nEOF"}}, {"tool_name": "Bash", "tool_input": {"command": "cat <<EOF > run.sh\n#!/bin/bash\nbun hooks/aidlc-x.ts\nEOF"}},
    {"tool_name": "Bash", "tool_input": {"command": "cat <<EOF > a.js\n#!/usr/bin/env python\nimport os\nos.system('bun hooks/aidlc-x.ts')\nEOF"}},
]
for input_ in RI_FIXED:
    files = ri_files()
    files.update({"a.js": "/* require('hooks/aidlc-x') */", "empty.js": "", "run.sh": "bun hooks/aidlc-x.ts", "tool": "bun hooks/aidlc-x.ts", ".claude/tools/aidlc-lib.ts": 'require("hooks/aidlc-x")',
                  ".claude/tools/aidlc-other.ts": 'require("hooks/aidlc-x")', "core/tools/aidlc-lib.ts": 'require("hooks/aidlc-x")', "scripts/package.ts": "export {}",
                  "big.ts": "@bytes:1048577", ".claude/tools/data/harness.json": HARNESS_JSON, "hooks/aidlc-x.ts": "export {}", "notes/x": "1"})
    ri_case(input_, files=files, links=[["link", RECORD + "/audit"], ["cl", ".claude"], ["rec", RECORD], ["s", ".aidlc-sessions"], ["h", ".claude/hooks"], ["loop", "loop"]],
            exec_=["tool"], cwd="{P}")
for input_ in RI_FIXED[:6]:
    ri_case(input_, files={".claude/tools/data/harness.json": HARNESS_JSON}, links=[], exec_=[], env={"AIDLC_HARNESS_DIR": ".cursor"}, cwd="{P}/sub", project="")

# Every source snippet written to a script, and the shell lines that reach
# one branch each, so that no branch depends on the random draw.
RI_STANDARD_FILES = {"a.js": "/* require('hooks/aidlc-x') */", "empty.js": "", "run.sh": "bun hooks/aidlc-x.ts", "tool": "bun hooks/aidlc-x.ts",
                     ".claude/tools/aidlc-lib.ts": 'require("hooks/aidlc-x")', ".claude/tools/aidlc-other.ts": 'require("hooks/aidlc-x")',
                     "core/tools/aidlc-lib.ts": 'require("hooks/aidlc-x")', "scripts/package.ts": "export {}", "big.ts": "@bytes:1048577",
                     ".claude/tools/data/harness.json": HARNESS_JSON, "hooks/aidlc-x.ts": "export {}", "x.py": "import os\nos.system('bun hooks/aidlc-x.ts')",
                     "script.ts": 'import "./hooks/aidlc-x.ts";', "plain.sh": "echo hi", "exec-plain": "#!/bin/sh\necho hi", "src/x.ts": "const a = 1;",
                     RECORD + "/audit/laptop-abc123.md": "# AI-DLC Audit Log\n", "config": "k=v", "real-other/hooks/x": "1", "other-tools/tools/aidlc.ts": "1"}
def ri_python(snippet):
    return re.match(r"(?:import os|import subprocess|from |def |class C|print\(|__import__|subprocess\.|exec\(\"import|eval\(\"__import__|import builtins|if True:|cmd = |s = \"\"\"|x = 'bun|#!/usr/bin/env python|#.*os\.system)", snippet) is not None


for snippet in RI_JS:
    python = ri_python(snippet)
    target = "x.py" if python else "script.ts"
    ri_case({"tool_name": "Write", "tool_input": {"file_path": target, "content": snippet}}, files=dict(RI_STANDARD_FILES), links=[], exec_=["tool", "exec-plain"])
    if not python:
        ri_case({"tool_name": "Write", "tool_input": {"file_path": "run.sh", "content": snippet}}, files=dict(RI_STANDARD_FILES), links=[], exec_=["tool"])
RI_FIXED_BASH = [
    "bun --check hooks/aidlc-x.ts", "node -c hooks/aidlc-x.ts", "deno -c hooks/aidlc-x.ts", "bun -e 'x' hooks/aidlc-x.ts", "bun -e x -- hooks/aidlc-x.ts",
    "bun --check -- hooks/aidlc-x.ts", "bun big.ts", "bun .claude/tools/aidlc-lib.ts", "bun .claude/tools/aidlc-other.ts", "bun core/tools/aidlc-lib.ts",
    "x=$(printf %s bun) ; $x hooks/aidlc-x.ts", "$(printf %s bun) hooks/aidlc-x.ts", "$(echo bun) hooks/aidlc-x.ts", "$(printf '%s' bun hooks/aidlc-x.ts)",
    "\"$(printf %s bun hooks/aidlc-x.ts)\"", "echo \"$(printf %s .aidlc-sessions)/x\" > y", "echo x > \"$(printf %s .aidlc-sessions)/y\"", "echo x > `printf %s .aidlc-sessions`/y",
    "bash -s < run.sh", "bash -es < run.sh", "cat run.sh | bash -s", "cat run.sh | bash", "cat run.sh | bash -", "bash <<'EOF'\nbun hooks/aidlc-x.ts\nEOF",
    "bash <<EOF\nbun hooks/aidlc-x.ts\nEOF", "bash <<EOF\n$(bun hooks/aidlc-x.ts)\nEOF", "bash <<'EOF'\n$(bun hooks/aidlc-x.ts)\nEOF", "cat <<EOF\n$(bun hooks/aidlc-x.ts)\nEOF",
    "cat <<EOF | bash\nbun hooks/aidlc-x.ts\nEOF", "cat <<EOF || bash\nbun hooks/aidlc-x.ts\nEOF", "cat <<EOF && bash\nbun hooks/aidlc-x.ts\nEOF", "cat <<EOF |& bash\nbun hooks/aidlc-x.ts\nEOF",
    "cat <<EOF | tee x | bash\nbun hooks/aidlc-x.ts\nEOF", "true; cat <<EOF | bash\nbun hooks/aidlc-x.ts\nEOF", "cat <<EOF | bash; true\nbun hooks/aidlc-x.ts\nEOF",
    "cat <<EOF 3> x.sh\nbun hooks/aidlc-x.ts\nEOF", "bash 3<<EOF\nbun hooks/aidlc-x.ts\nEOF", "bash 0<<EOF\nbun hooks/aidlc-x.ts\nEOF", "cat <<EOF > tool\nbun hooks/aidlc-x.ts\nEOF",
    "cat <<EOF > exec-plain\nbun hooks/aidlc-x.ts\nEOF", "cat <<EOF > plain.sh\nbun hooks/aidlc-x.ts\nEOF", "cat <<EOF > newfile\nbun hooks/aidlc-x.ts\nEOF",
    "cat <<EOF > newfile\n#!/bin/bash\nbun hooks/aidlc-x.ts\nEOF", "cat <<EOF > newfile.js\n#!/bin/sh\nbun hooks/aidlc-x.ts\nEOF", "cat <<EOF > x.py\nimport os; os.system('bun hooks/aidlc-x.ts')\nEOF",
    "cat <<EOF > a.js\nrequire('hooks/aidlc-x')\nEOF", "cat <<EOF > notes.md\nrequire('hooks/aidlc-x')\nEOF", "cat <<-EOF > run.sh\n\tbun hooks/aidlc-x.ts\n\tEOF",
    "cat <<\"EOF\" > run.sh\nbun hooks/aidlc-x.ts\nEOF", "cat <<EOF > run.sh\n${X}\nEOF", "cat <<EOF > run.sh\n$(echo >> .aidlc-sessions/x)\nEOF",
    "cat <<'EOF' > run.sh\n$(echo >> .aidlc-sessions/x)\nEOF", "cat <<EOF > run.sh\n`echo >> .aidlc-sessions/x`\nEOF", "# bun hooks/aidlc-x.ts", "echo; # bun hooks/aidlc-x.ts",
    "echo '#' bun hooks/aidlc-x.ts", "echo \"# bun hooks/aidlc-x.ts\"", "x#bun hooks/aidlc-x.ts", "echo >> " + RECORD + "/au\\\ndit/x", "echo >> " + RECORD + "/au\\\r\ndit/x",
    "echo >> " + RECORD + "/audit/x\\\n.md", "cd " + RECORD + "; echo >> ${ x; }/audit", "echo >> ${X:-audit}/y", "echo >> ${X}/y # audit", "echo >> $X/y", "echo >> $X/audit/y",
    "cd $X; echo >> audit/y", "cd $X; echo >> y", "cd " + RECORD + "; cd $X; echo >> audit/y", "pushd -n x; echo >> " + RECORD + "/audit/y", "cd -; echo >> audit/y",
    "A=aidlc/spaces; A+=/default/intents/x/audit/y; echo >> $A", "A=x; A+=/audit; echo >> $A/y", "A=x; A+=$B; echo >> $A/audit/y", "A='$B'; echo >> $A/audit",
    "A=\"$B\"; echo >> $A/audit/y", "A=au\\dit; echo >> " + RECORD + "/$A/y", "A='aud'; echo >> " + RECORD + "/${A}it/y", "export A=" + RECORD + "; echo >> $A/audit/y",
    "declare -x A=" + RECORD + "; echo >> $A/audit/y", "local A=" + RECORD + "; echo >> $A/audit/y", "readonly A=" + RECORD + "; echo >> ${A}/audit/y", "(A=" + RECORD + "); echo >> $A/audit/y",
    "echo >> \\audit\\x", "echo >> x\\Audit\\y", "echo >> 'a\\audit\\b'", "mkdir .aidlc-sessions", "mkdir -p " + RECORD + "/audit", "mkdir src/audit", "mkdir .claude/hooks",
    "mkdir link/x", "eval 'bun hooks/aidlc-x.ts'", "eval bun hooks/aidlc-x.ts", "eval \"echo >> .aidlc-sessions/x\"", "alias r='bun hooks/aidlc-x.ts'", "alias r=ls r2='aidlc engine hook'",
    "alias r", "rm -rf .claude", "rm -rf .claude/rules", "rm -rf .", "rm -rf ..", "mv .claude x", "mv .claude/hooks x", "rmdir .claude/hooks", "rm cl", "rm -rf cl/", "rm -rf h", "mv rec x",
    "rm link/x", "rm -rf .github/hooks", "rm .github/hooks/aidlc.json", "rm -rf .opencode/plugin", "rm -rf .kiro/agents", "rm .claude/settings.json", "rm .cursor/settings.json",
    "rm .claude/hooks.json", "rm .claude/bin", "rm .claude/bin/aidlc", "rm .claude/tools/aidlc.ts", "rm .claude/tools/data/x", "rm .claude/tools",
    "echo >> cl/hooks/x", "echo >> cl/settings.json", "echo >> cl/rules/x.md", "echo >> h/x.ts", "echo >> rec/audit/x", "echo >> rec/x", "echo >> s/x", "echo >> link/x", "echo >> link/new/x",
    "echo >> loop/x", "echo >> missing/.aidlc-sessions/x", "echo >> .AIDLC-sessions/x", "echo >> .aidlc-sessionsx/x", "echo >> x/.aidlc-sessions", "echo >> .aidlc-plan-approval/x",
    "echo >> " + RECORD + "/.aidlc-engine/gate-words/x", "echo >> " + RECORD + "/.aidlc-engine/gate-words", "echo >> " + RECORD + "/.aidlc-engine/other", "echo >> " + RECORD + "/.aidlc-engine//gate-words/x",
    "AIDLC_UNATTENDED=1", "AIDLC_UNATTENDED==1", "x=AIDLC_UNATTENDED=1", "echo AIDLC_UNATTENDED", "export AIDLC_UNATTENDED", "export FOO AIDLC_UNATTENDED", "read -r AIDLC_SESSION_OVERRIDE",
    "printf -v AIDLC_UNATTENDED 1", "printf AIDLC_UNATTENDED", "ls --local AIDLC_UNATTENDED", "cat AppData\\Local\\AIDLC_UNATTENDED", "cat ~/local/AIDLC_UNATTENDED", "x/read AIDLC_UNATTENDED",
    "${x:-read} AIDLC_UNATTENDED", "$env:AIDLC_UNATTENDED = 1", "$env:AIDLC_UNATTENDED=1", "${env:AIDLC_UNATTENDED} += 1", "$x = $env:AIDLC_UNATTENDED", "Set-Item env:AIDLC_UNATTENDED 1",
    "Set-Item env:\\AIDLC_UNATTENDED 1", "x env:AIDLC_UNATTENDED", "$env:AIDLC_UNATTENDED", "New-Item -Name AIDLC_UNATTENDED -Path env:", "Rename-Item x -NewName:AIDLC_UNATTENDED",
    "[Environment]::SetEnvironmentVariable('AIDLC_UNATTENDED', 1)", "$psi.Environment.Add(\"AIDLC_UNATTENDED\", 1)", "setx AIDLC_UNATTENDED 1", "setx.exe /M AIDLC_UNATTENDED 1",
    "echo setx AIDLC_UNATTENDED", "@{ AIDLC_UNATTENDED = 1 }", "@{ \"AIDLC_UNATTENDED\" = 1 }", "AIDLC_UNATTENDED+=1", "AIDLC_UNATTENDED:=1", "AIDLC_UNATTENDED ??= 1",
    "${AIDLC_UNATTENDED:=1}", "echo ${AIDLC_UNATTENDED:-1}", "aidlc_unattended=1", "AIDLC_SKIP_ARTIFACT_GUARD=1 true", "AIDLC_DISABLE_SUMMARY_CONFIRMATION=1", "AIDLC_PROJECT_DIR=x",
    "aidlc engine hook", "aidlc engine adapter", "aidlc engine hooks", "aidlc engine", "aidlc", "aidlc engine $X", "aidlc engine 'a b'", "aidlc engine a*", "aidlc $X engine",
    "aidlc --json engine hook", "aidlc --project-dir x engine adapter", "aidlc --project-dir engine", "aidlc --project-dir --json engine hook", "aidlc --verbose --quiet", "aidlc engine $(x)",
    "aidlc --internal-aidlc-record-human-turn", "aidlc engine state get --internal-aidlc-record-human-turn", "aidlc.ts engine hook", "AIDLC.TS engine hook", "./aidlc", "x/aidlc engine hook",
    "aidlc.exe engine hook", "aidlc.cmd engine adapter", "aidlc.bat engine hook", "aidlc.sh engine hook", "aidlcx engine hook", "bun hooks/aidlc-x.ts", "bun hooks/aidlc-x", "bun hooks/aidlc-x.js",
    "bun ./hooks/aidlc-x.ts", "bun x/hooks/aidlc-x.ts", "bun hooks/aidlc_x.ts", "bun hooks/other.ts", "bun aidlc-cursor-adapter.ts", "bun x/aidlc-kiro-adapter.ts", "bun aidlc-codex-adapter.js",
    "node -r hooks/aidlc-x app.js", "node -rhooks/aidlc-x app.js", "node --require hooks/aidlc-x app.js", "node --require=hooks/aidlc-x app.js", "node --import hooks/aidlc-x app.js",
    "node --loader hooks/aidlc-x app.js", "node --experimental-loader=hooks/aidlc-x", "bun --preload hooks/aidlc-x x", "bun -r script.ts x", "bun -r plain.sh x", "node -r", "bun --preload",
    "bun --cwd .claude x", "bun --config hooks/aidlc-x.ts", "bun --env-file hooks/aidlc-x.ts x", "bun --conditions x hooks/aidlc-x.ts", "bun run hooks/aidlc-x.ts", "tsx run hooks/aidlc-x.ts",
    "node run hooks/aidlc-x.ts", "deno run -A hooks/aidlc-x.ts", "bun run", "bun -- hooks/aidlc-x.ts", "bun -- -x", "bun --", "bun --help hooks/aidlc-x.ts", "bun -e", "node -e",
    "bun -e \"require('hooks/aidlc-x')\"", "bun -e\"require('hooks/aidlc-x')\"", "bun --eval=\"require('hooks/aidlc-x')\"", "bun --eval \"require('hooks/aidlc-x')\"", "bun --eval=",
    "bun -p \"require('hooks/aidlc-x')\"", "bun --print \"require('hooks/aidlc-x')\"", "node -pe \"require('hooks/aidlc-x')\"", "node -ie \"require('hooks/aidlc-x')\"",
    "node -ipe \"require('hooks/aidlc-x')\"", "node -iep \"require('hooks/aidlc-x')\"", "node -e \"x\" -e \"require('hooks/aidlc-x')\"", "node -e \"x\" hooks/aidlc-x.ts",
    "bun -e \"echo .aidlc-sessions\"", "node -e \"'.aidlc-sessions'\"", "node -e \"'x/.aidlc-sessions/y'\"", "node -e \"'.aidlc-sessionsx'\"", "node -e '.aidlc-sessions'",
    "python -c \"import os; os.system('bun hooks/aidlc-x.ts')\"", "python3 -c 'import os; os.system(\"bun hooks/aidlc-x.ts\")'", "python -c", "python3.12 -c \"print(1)\"", "python2 -ic x",
    "python -uc \"import os; os.system('bun hooks/aidlc-x.ts')\"", "python -c\"import os; os.system('bun hooks/aidlc-x.ts')\"", "python x.py", "python -u x.py", "python -m x", "python -- x.py",
    "python -c x x.py", "python -c x -- x.py", "python -- x.py extra", "python script.ts", "python run.sh", "python tool", "python plain.sh", "python missing.py",
    "sh -c 'bun hooks/aidlc-x.ts'", "sh -c \"bun hooks/aidlc-x.ts\"", "sh -c", "sh -xc 'bun hooks/aidlc-x.ts'", "sh -cx 'bun hooks/aidlc-x.ts'", "bash -lc \"AIDLC_UNATTENDED=1 x\"",
    "sh -c '.aidlc-sessions'", "sh -c 'echo .aidlc-sessions'", "sh run.sh", "sh -x run.sh", "sh -e run.sh arg", "sh plain.sh", "sh -- run.sh", "sh - < run.sh", "bash /dev/stdin < run.sh",
    "bash -c 'bash -c \"bun hooks/aidlc-x.ts\"'", "sh -c \"sh -c 'sh -c \\\"bun hooks/aidlc-x.ts\\\"'\"", "./run.sh", "./plain.sh", "./tool", "./exec-plain", "./missing.sh", "run.sh",
    "bash run.sh", "bun script.ts", "bun src/x.ts", "node a.js", "./script.ts", "bun missing.ts", "sudo bun hooks/aidlc-x.ts", "sudo -u x bun hooks/aidlc-x.ts", "env -i bun hooks/aidlc-x.ts",
    "env -S 'bun hooks/aidlc-x.ts'", "xargs bun hooks/aidlc-x.ts", "timeout 5 aidlc engine hook", "nohup aidlc engine adapter", "command bun hooks/aidlc-x.ts", "exec bun hooks/aidlc-x.ts",
    "if true; then bun hooks/aidlc-x.ts; fi", "for x in a; do aidlc engine hook; done", "{ bun hooks/aidlc-x.ts; }", "( aidlc engine hook )", "! bun hooks/aidlc-x.ts", "x || bun hooks/aidlc-x.ts",
    "x | bun hooks/aidlc-x.ts", "x & bun hooks/aidlc-x.ts", "x\nbun hooks/aidlc-x.ts", "echo 'bun hooks/aidlc-x.ts'", "echo \"bun hooks/aidlc-x.ts\"", "echo bun hooks/aidlc-x.ts",
    "cat hooks/aidlc-x.ts", "git add hooks/aidlc-x.ts", "echo $(cat <<EOF\nbun hooks/aidlc-x.ts\nEOF\n)", "x=`bun hooks/aidlc-x.ts`", "x=\"`bun hooks/aidlc-x.ts`\"", "x='`bun hooks/aidlc-x.ts`'",
    "echo \"$(aidlc engine hook)\"", "echo '$(aidlc engine hook)'", "echo $(echo $(bun hooks/aidlc-x.ts))", "echo $(echo \"$(bun hooks/aidlc-x.ts)\")", "echo `echo \\`bun hooks/aidlc-x.ts\\``",
    "echo $( bun hooks/aidlc-x.ts", "echo `bun hooks/aidlc-x.ts", "echo ${ bun hooks/aidlc-x.ts; }", "echo ${| bun hooks/aidlc-x.ts; }", "echo ${x} bun hooks/aidlc-x.ts", "echo {bun,hooks/aidlc-x.ts}",
]
RI_FIXED_BASH += [
    "bash -s <<EOF\nbun hooks/aidlc-x.ts\nEOF", "bash -es <<EOF\nbun hooks/aidlc-x.ts\nEOF", "bash -s x <<EOF\nbun hooks/aidlc-x.ts\nEOF", "bash x <<EOF\nbun hooks/aidlc-x.ts\nEOF",
    "bash -- <<EOF\nbun hooks/aidlc-x.ts\nEOF", "bash -- - <<EOF\nbun hooks/aidlc-x.ts\nEOF", "bash -- x <<EOF\nbun hooks/aidlc-x.ts\nEOF", "bash -c x <<EOF\nbun hooks/aidlc-x.ts\nEOF",
    "bash --version <<EOF\nbun hooks/aidlc-x.ts\nEOF", "bash /dev/stdin <<EOF\nbun hooks/aidlc-x.ts\nEOF", "bash - <<EOF\nbun hooks/aidlc-x.ts\nEOF", "bun - <<EOF\nrequire('hooks/aidlc-x')\nEOF",
    "bun run - <<EOF\nrequire('hooks/aidlc-x')\nEOF", "node --check <<EOF\nrequire('hooks/aidlc-x')\nEOF", "node -r x <<EOF\nrequire('hooks/aidlc-x')\nEOF", "node -rx <<EOF\nrequire('hooks/aidlc-x')\nEOF",
    "node --cwd x <<EOF\nrequire('hooks/aidlc-x')\nEOF", "python - <<EOF\nimport os; os.system('bun hooks/aidlc-x.ts')\nEOF", "python3 -u - <<EOF\nimport os; os.system('bun hooks/aidlc-x.ts')\nEOF",
    "python3 -c x <<EOF\nimport os; os.system('bun hooks/aidlc-x.ts')\nEOF", "cat <<EOF > config\nbun hooks/aidlc-x.ts\nEOF", "cat <<EOF > tool\n#!/bin/sh\nAIDLC_UNATTENDED=1 x\nEOF",
    "cat <<EOF > newfile.js\n#!/bin/sh\nAIDLC_UNATTENDED=1 x\nEOF", "cat <<EOF > tool\nAIDLC_UNATTENDED=1 x\nEOF", "cat <<EOF > exec-plain\nAIDLC_UNATTENDED=1 x\nEOF", "cat <<EOF > x.py\nAIDLC_UNATTENDED=1 x\nEOF",
    "cat <<EOF > a.js\nAIDLC_UNATTENDED=1 x\nEOF", "cat <<EOF > run.sh\nAIDLC_UNATTENDED=1 x\nEOF", "echo x # bun hooks/aidlc-x.ts; bun hooks/aidlc-x.ts", "echo x #bun hooks/aidlc-x.ts; bun hooks/aidlc-x.ts",
    "echo x '#' bun; bun hooks/aidlc-x.ts", "echo x#; bun hooks/aidlc-x.ts", "echo x; # bun\nbun hooks/aidlc-x.ts", "pushd -n x; echo >> audit/y", "pushd x; echo >> audit/y", "cd -; echo >> audit/y",
    "cd ~; echo >> audit/y", "cd \"$X\"; echo >> audit/y", "B=x; A='$B'; echo >> $A/audit/y", "B=x; A=\"$B\"; echo >> $A/audit/y", "B=x; A=$B; echo >> $A/audit/y", "A='x'y; echo >> $A/audit/z",
    "A=\"x\"'y'; echo >> $A/audit/z", "A='x; echo >> $A/audit/z", "A=\"x; echo >> $A/audit/z", "A=x\\ y; echo >> $A/audit/z", "A=x; A+=\"$B\"; echo >> $A/audit/z", "A=x; A+='$'; echo >> $A/audit/z",
    "echo >> .other/hooks/x", "echo >> real-other/hooks/x", "echo >> other-tools/tools/aidlc.ts", "rm -rf .other", "bun .other/tools/aidlc-lib.ts", "echo >> .cursor/hooks/x",
    "echo >> link/x", "echo >> link/new/deeper", "cat link/x", "rm link/x", "echo >> rec/audit/x", "cd rec; echo >> audit/x", "cd link; echo >> x", "cd link && echo >> x", "cd rec/audit; echo >> x",
    "cd " + RECORD + "/audit; echo >> x", "cd " + RECORD + "; cd audit; echo >> x", "cd " + RECORD + "; cd \"$(printf %s audit)\"; echo >> x", "cd aidlc; cd spaces/default/intents/x; echo >> audit/y",
    "cd aidlc/spaces/default/intents/x/audit/..; echo >> audit/y", "cd src; cd ../" + RECORD + "; echo >> audit/y", "cd ..; echo >> " + RECORD + "/audit/y", "cd /; echo >> {P}/" + RECORD + "/audit/y",
    "echo >> /" + RECORD + "/audit/y", "echo >> /tmp/x/" + RECORD + "/audit/y", "echo >> ./" + RECORD + "/audit/y", "echo >> " + RECORD + "/audit", "echo >> " + RECORD + "/audit/", "echo >> " + RECORD + "/auditx/y",
    "echo >> aidlc/spaces/default/intents/audit/y", "echo >> aidlc/spaces/default/intents/audit", "echo >> aidlc/spaces/default/audit/y", "echo >> aidlc/spaces/x/y/intents/z/audit/w", "echo >> aidlc/spaces/x/intents/z/w/audit/v",
    "echo >> aidlc//spaces/x/intents/z/audit/w", "echo >> AIDLC/spaces/x/intents/z/AUDIT/w", "echo >> aidlc\\spaces\\x\\intents\\z\\audit\\w", "echo >> 'aidlc\\spaces\\x\\intents\\z\\audit\\w'",
]
for command in RI_FIXED_BASH:
    ri_case({"tool_name": "Bash", "tool_input": {"command": command}}, files=dict(RI_STANDARD_FILES), links=[["link", RECORD + "/audit"], ["cl", ".claude"], ["rec", RECORD], ["s", ".aidlc-sessions"], ["h", ".claude/hooks"], ["loop", "loop"], [".other", "real-other"]],
            exec_=["tool", "exec-plain"], cwd="{P}")
for command in ["echo >> .other/hooks/x", "echo >> real-other/hooks/x", "rm -rf .other", "echo >> .other/x.md", "echo >> other-tools/tools/aidlc.ts", "rm other-tools/tools", "echo >> .claude/hooks/x"]:
    for env in [{"AIDLC_HARNESS_DIR": ".other"}, {"AIDLC_HARNESS_DIR": "other-tools"}, {}]:
        ri_case({"tool_name": "Bash", "tool_input": {"command": command}}, files=dict(RI_STANDARD_FILES), links=[[".other", "real-other"]], exec_=[], env=env, cwd="{P}")
        ri_case({"tool_name": "Bash", "tool_input": {"command": command}}, files=dict(RI_STANDARD_FILES), links=[], exec_=[], env=env, cwd="{P}", project="other-tools")
for command in RI_FIXED_BASH[::5]:
    ri_case({"tool_name": "Bash", "tool_input": {"command": command}}, files=dict(RI_STANDARD_FILES), links=[], exec_=["tool", "exec-plain"], cwd="{P}/" + RECORD)

# --- reviewer_scope: the per-unit reviewer read-scope matcher -----------------
#
# A dispatch for one unit, a record root at `/p/r` (the parent of the dispatch
# file's engine directory), a cwd, and one tool call whose strings may name the
# current unit, a sibling, a wildcard over units, an exempt file, or nothing in
# construction/ at all; and shell commands with the searches the matcher reads.
rs = random.Random(seed * 7919 + 9)
RS_ROOT = "/p/r"
RS_UNITS = ["U01", "u02", "auth", "Payment-Api", "x y", "ünit"]
RS_FILES = ["design.md", "functional-design/functional-spec.md", "nfr-design/security-design.md", "notes/README.md", "a.txt", "src/main.rs", ""]
RS_CONSTRUCTION = ["construction", "Construction", "CONSTRUCTION", "constr*", "c?nstruction", "con[s]truction", "{construction,other}", "*", "c*", "constructio", "construction2", "x*y"]
RS_OUTSIDE = ["README.md", "ideation/intent-capture/intent-statement.md", "inception/domain-design/components.md", "src/lib.rs", ".", "..", "../..", "/etc/hosts", "/p", "/p/r", "/p/r/ideation", "/p/q/construction/U01/design.md", "C:\\p\\construction\\U01\\d.md", "construction.md", "constructions/U01/x", "a/construction", "~/construction/U01"]


def rs_unit_segment(unit):
    return rs.choice([unit, unit, unit.lower(), unit.upper(), rs.choice(RS_UNITS), rs.choice(RS_UNITS), "*", "U0?", "{U01,u02}", "[Uu]01", "", ".", "..", "sib ling"])


def rs_construction_path(unit, absolute=None):
    comps = []
    if absolute is None:
        absolute = rs.random() < 0.4
    head = rs.choice([RS_ROOT, RS_ROOT + "/", "/p/r/./", "/p/r/x/..", "/other/construction/..", "/p"]) if absolute else rs.choice(["", "./", "../", "../../", "r/", "./x/../", "a/../"])
    comps.append(rs.choice(RS_CONSTRUCTION))
    seg = rs_unit_segment(unit)
    if seg != "":
        comps.append(seg)
    if rs.random() < 0.3:
        comps.append(rs.choice(["..", ".", rs.choice(RS_UNITS), "../" + rs.choice(RS_UNITS)]))
    tail = rs.choice(RS_FILES)
    if tail:
        comps.append(tail)
    text = (head.rstrip("/") + "/" if head else "") + "/".join(comps)
    if rs.random() < 0.1:
        text = text.replace("/", "\\", rs.randrange(1, 3))
    if rs.random() < 0.05:
        text = text + "/"
    return text


def rs_path(unit):
    r = rs.random()
    if r < 0.6:
        return rs_construction_path(unit)
    if r < 0.9:
        return rs.choice(RS_OUTSIDE)
    return rs.choice(["", " ", "/", "//", "construction", "construction/", "/construction", "./construction/./", "CONSTRUCTION/"])


def rs_exempt(unit):
    out = []
    for _ in range(rs.choice([0, 0, 1, 1, 2, 3])):
        out.append(rs.choice([rs_construction_path(unit), rs_construction_path(unit, absolute=True), rs.choice(RS_OUTSIDE), "construction/" + rs.choice(RS_UNITS) + "/" + rs.choice(RS_FILES[:3])]))
    return out


RS_SEARCH_OPTS = ["-r", "-R", "-rn", "-n", "-i", "-e", "-f", "-f-", "-e-x", "--recursive", "--include=*.md", "--include", "-d", "-d recurse", "--directories=recurse", "--", "-nefoo", "-A", "-A2", "-A 2", "--max-count=1", "--exclude-from", "--exclude-from=x"]
RS_RG_OPTS = ["-n", "-i", "-g", "-g=*.md", "--glob", "--glob=construction/U01/**", "--iglob", "--files", "-f", "-f-", "-e", "-e x", "--type", "-tmd", "-t md", "--", "-rn", "--max-depth", "--max-depth=1", "-g", "--replace", "-rfoo"]


def rs_command(unit):
    def operand():
        return rs.choice([rs_path(unit), rs_path(unit), rs.choice(RS_UNITS), "pattern", "'quoted construction/" + rs.choice(RS_UNITS) + "/x'", '"dq construction/' + rs.choice(RS_UNITS) + '"', "-", "construction\\/" + rs.choice(RS_UNITS), "$VAR/construction/U01", "x\\ y"])
    def segment():
        kind = rs.choice(["grep", "egrep", "fgrep", "rg", "ripgrep", "find", "ls", "cat", "less", "head", "tail", "cd", "cd", "echo", "sed", "git", "/usr/bin/grep", "./rg", "awk", "python3"])
        words = [kind]
        n = rs.choice([0, 1, 1, 2, 2, 3, 4])
        for _ in range(n):
            if kind in ("grep", "egrep", "fgrep", "/usr/bin/grep") and rs.random() < 0.5:
                words.append(rs.choice(RS_SEARCH_OPTS))
            elif kind in ("rg", "ripgrep", "./rg") and rs.random() < 0.5:
                words.append(rs.choice(RS_RG_OPTS))
            elif kind == "find" and rs.random() < 0.3:
                words.append(rs.choice(["-name", "x", "!", "(", ")", "-type", "f", "-print"]))
            elif rs.random() < 0.2:
                words.append(rs.choice(["-l", "-la", "--help", "-", "--", "-n1"]))
            else:
                words.append(operand())
        return " ".join(words)
    parts = [segment() for _ in range(rs.choice([1, 1, 1, 2, 2, 3]))]
    out = parts[0]
    for part in parts[1:]:
        out += rs.choice([" | ", " || ", " && ", "; ", " & ", "|", ";", " ( ", " ) "]) + part
    if rs.random() < 0.05:
        out = char_fuzz(out, rs.randrange(1, 3))
    return out


def rs_tool_input(tool, unit):
    if tool == "Bash":
        return rs.choice([{"command": rs_command(unit)}, {"command": rs_command(unit)}, {"command": ""}, {"command": 3}, {}])
    if tool in ("Read", "NotebookRead", "Edit", "MultiEdit", "Write", "NotebookEdit"):
        value = {}
        for key in rs.sample(["file_path", "notebook_path", "path", "paths", "content"], rs.randrange(0, 3)):
            value[key] = rs.choice([rs_path(unit), 3, None, ""]) if key != "paths" else rs.choice([[rs_path(unit), rs_path(unit)], [rs_path(unit), 2, ""], "nope", []])
        return value
    if tool == "LS":
        return rs.choice([{"path": rs_path(unit)}, {}, {"path": ""}])
    if tool == "Glob":
        return {k: v for k, v in [("pattern", rs.choice([rs_path(unit), "**/*.md", "construction/" + unit + "/**", "construction/*/design.md", "*.rs", ""])), ("path", rs.choice([rs_path(unit), None, None, RS_ROOT, "/p/r/construction/" + unit]))] if v is not None}
    if tool == "Grep":
        return {k: v for k, v in [("pattern", rs.choice(["construction/U01", "TODO", "x"])), ("glob", rs.choice([None, None, rs_path(unit), "*.md", "construction/" + unit + "/**"])), ("path", rs.choice([rs_path(unit), None, None, RS_ROOT, "/p/r/construction/" + unit, "."]))] if v is not None}
    return {"x": 1}


RS_CWDS = [RS_ROOT, RS_ROOT + "/construction/{U}", RS_ROOT + "/construction/U01", "/p", "/tmp/x", "/", None, "", "/p/r/ideation"]
for _ in range(scale * 120):
    unit = rs.choice(RS_UNITS)
    tool = rs.choice(["Bash", "Bash", "Read", "NotebookRead", "Edit", "MultiEdit", "Write", "NotebookEdit", "LS", "Glob", "Glob", "Grep", "Grep", "Task", "bash"])
    cwd = rs.choice(RS_CWDS)
    if cwd is not None:
        cwd = cwd.replace("{U}", unit)
    context = {}
    if rs.random() < 0.9:
        context["record_root"] = rs.choice([RS_ROOT, RS_ROOT, RS_ROOT + "/", "/p/r/./", "/p/r/x/.."])
    if cwd is not None:
        context["cwd"] = cwd
    add("reviewer_scope", tool=tool, input=rs_tool_input(tool, unit), unit=unit, exempt=rs_exempt(unit), context=context)

# The cases the random draw rarely makes: an exempt file read lexically and resolved, an exempt entry
# with a wildcard, a wildcard segment in a glob that would otherwise constrain the search, escapes
# inside double quotes, `||` against `|`, the pipe feeding a filter, and the search options' values.
RS_FIXED = [
    ("Read", {"file_path": "construction/U02/design.md"}, ["construction/U02/design.md"]),
    ("Read", {"file_path": "/p/r/construction/U02/design.md"}, ["construction/U02/design.md"]),
    ("Read", {"file_path": "/p/r/construction/U02/design.md"}, ["/p/r/construction/U02/design.md"]),
    ("Read", {"file_path": "../U02/design.md"}, ["/p/r/construction/U02/design.md"]),
    ("Read", {"file_path": "construction/U02/other.md"}, ["construction/U02/design.md"]),
    ("Read", {"file_path": "construction/*/design.md"}, ["construction/*/design.md"]),
    ("Read", {"file_path": "construction/U0?/design.md"}, ["construction/U0?/design.md"]),
    ("LS", {"path": "/p/r/construction/U02"}, ["/p/r/construction/U02/design.md"]),
    ("Glob", {"pattern": "construction/U01/**/*.md"}, []),
    ("Glob", {"pattern": "construction/U0?/**/*.md"}, []),
    ("Glob", {"pattern": "construction/U02/**/*.md"}, ["construction/U02/x.md"]),
    ("Grep", {"pattern": "x", "glob": "construction/U01/*.md"}, []),
    ("Grep", {"pattern": "x", "glob": "construction/*/*.md"}, []),
    ("Bash", {"command": 'cat "construction/U\\"02/design.md"'}, []),
    ("Bash", {"command": 'cat "construction/U02\\/design.md"'}, []),
    ("Bash", {"command": "cat 'construction/U02/design.md'"}, []),
    ("Bash", {"command": "cat construction/U\\ 02/design.md"}, []),
    ("Bash", {"command": "cat x || grep -r TODO"}, []),
    ("Bash", {"command": "cat x || grep TODO"}, []),
    ("Bash", {"command": "cat x | grep -d skip TODO"}, []),
    ("Bash", {"command": "cat x | grep -d recurse TODO"}, []),
    ("Bash", {"command": "cd construction/U01 && cat ../U02/x"}, []),
    ("Bash", {"command": "cd construction/U01; cd ..; cat U02/x"}, []),
    ("Bash", {"command": "cd construction/U01/sub && cat ../../U02/x"}, []),
    ("Bash", {"command": "cd construction/U01/sub; cd deeper; ls ../../../U02"}, []),
    ("Read", {"file_path": "../U02/design.md"}, ["../U02/design.md"]),
    ("Read", {"file_path": "/p/r/construction/U02/design.md"}, ["../U02/design.md"]),
    ("Grep", {"pattern": "x", "glob": "construction/*/x.md"}, ["construction/*/x.md"]),
    ("Glob", {"pattern": "construction/*/x.md"}, ["construction/*/x.md"]),
    ("Bash", {"command": "cat x | grep -r TODO"}, []),
    ("Bash", {"command": "cat x | grep TODO"}, []),
    ("Bash", {"command": "cat x | rg TODO"}, []),
    ("Bash", {"command": "cat x | rg --files"}, []),
    ("Bash", {"command": "cat x | rg -f - "}, []),
    ("Bash", {"command": "cat x | rg -f patterns.txt"}, []),
    ("Bash", {"command": "cat x && grep TODO"}, []),
    ("Bash", {"command": "cat x ; rg TODO"}, []),
    ("Bash", {"command": "grep -d recurse TODO"}, []),
    ("Bash", {"command": "grep -d skip TODO"}, []),
    ("Bash", {"command": "grep --directories=recurse TODO"}, []),
    ("Bash", {"command": "grep -e TODO -e FIXME"}, []),
    ("Bash", {"command": "grep -e TODO construction/U02"}, []),
    ("Bash", {"command": "grep TODO construction/U02"}, []),
    ("Bash", {"command": "grep -nefoo construction/U02"}, []),
    ("Bash", {"command": "grep -A2 TODO construction/U02"}, []),
    ("Bash", {"command": "grep -A 2 TODO construction/U02"}, []),
    ("Bash", {"command": "grep --include=*.md -r TODO"}, []),
    ("Bash", {"command": "grep --include *.md -r TODO construction/U02"}, []),
    ("Bash", {"command": "rg -g construction/U01/** TODO"}, []),
    ("Bash", {"command": "rg -g construction/U02/** TODO"}, []),
    ("Bash", {"command": "rg --glob=construction/U01/** TODO"}, []),
    ("Bash", {"command": "rg -gconstruction/U01/** TODO"}, []),
    ("Bash", {"command": "rg --files construction/U02"}, []),
    ("Bash", {"command": "rg --files"}, []),
    ("Bash", {"command": "rg -tmd TODO"}, []),
    ("Bash", {"command": "rg -t md TODO construction/U02"}, []),
    ("Bash", {"command": "rg TODO -- construction/U02"}, []),
    ("Bash", {"command": "rg -- -x construction/U02"}, []),
    ("Bash", {"command": "find"}, []),
    ("Bash", {"command": "find -name x"}, []),
    ("Bash", {"command": "find construction/U02 -name x"}, []),
    ("Bash", {"command": "find . -name x"}, []),
    ("Bash", {"command": "ls"}, []),
    ("Bash", {"command": "ls -la"}, []),
    ("Bash", {"command": "ls construction/U02"}, []),
    ("Bash", {"command": "cd construction/U02 && ls"}, []),
    ("Bash", {"command": "cd - && cat construction/U02/x"}, []),
    ("Bash", {"command": "cd -P construction/U02 && ls"}, []),
    ("Bash", {"command": "cd .. && ls construction"}, []),
    ("Bash", {"command": "cd ../U02 && ls"}, []),
    ("Bash", {"command": "echo construction/U02/x"}, []),
    ("Bash", {"command": "echo .. ; echo -"}, []),
    ("Bash", {"command": "git log -- construction/U02"}, []),
    ("Bash", {"command": "sed -n 1p construction/U02/x"}, []),
    ("Bash", {"command": "cat $(ls construction/U02)"}, []),
    ("Bash", {"command": "( cat construction/U02/x )"}, []),
    ("Bash", {"command": "cat construction/U02/x & ls"}, []),
    ("Bash", {"command": "cat CONSTRUCTION/u02/X"}, []),
    ("Bash", {"command": "cat constr*/U02/x"}, []),
    ("Bash", {"command": "cat c*/U02/x"}, []),
    ("Bash", {"command": "cat */U02/x"}, []),
    ("Bash", {"command": "cat x*y/U02/x"}, []),
    ("Bash", {"command": "cat con[s]truction/U02/x"}, []),
    ("Bash", {"command": "cat {construction,other}/U02/x"}, []),
    ("Bash", {"command": "cat construction/../U02/x"}, []),
    ("Bash", {"command": "cat construction/U01/../U02/x"}, []),
    ("Bash", {"command": "cat construction/U01/./x"}, []),
    ("Bash", {"command": "cat construction//U02/x"}, []),
    ("Bash", {"command": "cat construction/"}, []),
    ("Bash", {"command": "cat construction"}, []),
    ("Bash", {"command": "cat /p/r/construction"}, []),
    ("Bash", {"command": "ls /p/r"}, []),
    ("Bash", {"command": "ls /p"}, []),
    ("Bash", {"command": "cat /p/r/x"}, []),
]
for tool, value, exempt in RS_FIXED:
    for cwd in ("/p/r/construction/U01", "/p/r", "/tmp/x"):
        add("reviewer_scope", tool=tool, input=value, unit="U01", exempt=exempt, context={"record_root": RS_ROOT, "cwd": cwd})
    add("reviewer_scope", tool=tool, input=value, unit="U01", exempt=exempt, context={})

RS_RECORDS = ['{"reviewer": "aidlc-architecture-reviewer-agent", "stage": "nfr-design", "unit": "U01", "exempt": ["a", "b"]}',
              '{"reviewer": "r", "stage": "", "unit": "u", "exempt": []}', '{"reviewer": "", "stage": "s", "unit": "u", "exempt": []}',
              '{"reviewer": "r", "stage": "s", "unit": "", "exempt": []}', '{"reviewer": "r", "unit": "u", "exempt": []}', '{"reviewer": "r", "stage": "s", "unit": "u"}',
              '{"reviewer": "r", "stage": "s", "unit": "u", "exempt": ["a", 1]}', '{"reviewer": "r", "stage": "s", "unit": "u", "exempt": "a"}', '{"reviewer": 1, "stage": "s", "unit": "u", "exempt": []}',
              '[]', 'null', '"x"', '{nope', '', '{"reviewer": "r", "stage": "s", "unit": "u", "exempt": [], "extra": true}', '{"reviewer": "r", "stage": 2, "unit": "u", "exempt": []}']
for raw in RS_RECORDS:
    add("reviewer_dispatch", raw=raw)


# The state-transition guard's three readers of a shell command: direct
# transitions, lifecycle boundaries and what a delegated agent may not run.
st = random.Random(seed * 7919 + 13)
ST_STATE_VERBS = ["set", "checkbox", "advance", "finalize", "complete-workflow", "gate-start", "approve", "reject", "revise", "skip", "park",
                  "refresh-unit-progress", "fold-unit-merge", "set-skeleton-stance", "sync-unit-scope-stage", "unit", "acknowledge-compaction",
                  "reuse-artifact", "practices-event", "fork", "merge", "unpark", "get", "count", "resume", "lookup", "init", "set-status", "status", "x"]
ST_SCRIPTS = {
    "aidlc-state.ts": ST_STATE_VERBS,
    "aidlc-orchestrate.ts": ["next", "continue", "report", "park", "wait", "team-board", "help"],
    "aidlc-jump.ts": ["execute", "reopen", "resolve", "x"],
    "aidlc-unit.ts": ["adopt", "claim", "release", "participate", "publish", "pin", "gate", "land", "status", "merge-status"],
    "aidlc-bolt.ts": ["start", "complete", "fail", "abort", "set-autonomy", "checkpoint", "swarm-checkpoint", "dispatch-event", "hold-merge", "release-merge", "list"],
    "aidlc-swarm.ts": ["prepare", "check", "finalize", "status"],
    "aidlc-log.ts": ["decision", "answer", "review", "link", "answers"],
    "aidlc-learnings.ts": ["persist", "surface"],
    "aidlc-runtime.ts": ["fragment-fork", "fragment-merge", "read", "summary", "compile"],
    "aidlc-testing-posture.ts": ["begin", "fingerprint", "resolve", "render", "verify", "brief", "reply", "restore", "x"],
    "aidlc-worktree.ts": ["purge", "list", "create"],
    "aidlc-audit.ts": ["audit-fork", "audit-merge", "history", "fork"],
    "aidlc-plugin.ts": ["sync", "list"],
    "aidlc-machine-config.ts": ["get", "set", ""],
    "aidlc-utility.ts": ["scope-change", "scope-save", "config-change", "recompose", "intent-create", "state-init", "space-create", "reclassify",
                         "select-plugins", "plugin-sync", "upgrade", "claim", "release", "participate", "set-status", "status", "help", "intent", "space"],
    "aidlc-graph.ts": ["topo", "export"],
    "other.ts": ["x"],
}
ST_DISPATCH_WORDS = ["next", "continue", "report", "park", "--resume", "--scope", "--claim", "--release", "scope-change", "scope-save", "config-change",
                     "compose", "recompose", "init", "scope change", "scope save", "scope x", "orchestrate next", "orchestrate wait", "intent create",
                     "intent list", "intent switch a", "intent switch", "intent switch a b", "intent archive a", "intent archive --json", "intent unarchive a",
                     "intent add-repo r", "intent rename a", "intent show", "intent help", "intent --json", "intent --all", "intent x", "intent x --flag",
                     "intent x y", "space create a", "space create", "space switch a", "space switch a b", "space list", "space x", "space-create a",
                     "space-create", "space-create a b", "jump execute", "jump resolve", "config set a b", "config global", "config get a",
                     "workspace reclassify", "workspace status", "plugin select", "plugin select a", "plugin select --json", "plugin sync", "plugin list",
                     "unit adopt", "unit status", "bolt start", "swarm prepare", "log decision", "learnings persist", "runtime fragment-fork",
                     "testing-posture begin", "testing-posture brief", "worktree purge", "audit fork", "audit history", "state approve", "state set x",
                     "state init", "state set-status", "state get", "state unpark", "status", "help", "", "x y"]
ST_GLOBALS = ["--json", "--quiet", "--no-color", "--yes", "--offline", "--verbose", "--project-dir /p", "--project-dir=/p", "--other"]
ST_NAMESPACE = ["", "", "engine ", "system ", "engines "]
ST_DISPATCHER = ["aidlc", "aidlc", "./aidlc", "/usr/local/bin/aidlc", "aidlc.exe", ".claude/bin/aidlc", "bun .claude/tools/aidlc.ts", "bun aidlc.ts",
                 "bun run .claude/tools/aidlc.ts", "bun --cwd /p aidlc.ts", "bun -e aidlc.ts", "bunx aidlc", "aidlcx", "xaidlc", 'bun "/p q/aidlc.ts"',
                 "bun '/p q/aidlc.ts'", "bun.exe aidlc.ts", "AIDLC", "bun .claude\\tools\\aidlc.ts", "/usr/bin/bun .claude/tools/aidlc.ts"]
ST_BUN = ["bun", "bun", "bun run", "bun --cwd /p", "bun -r x", "bun --preload x", "bun --define a=b", "bun --config=x", "bun --", "bun run --", "bun -e",
          "bun --print", "bun --quiet", "/usr/bin/bun", "bun.exe", "node", "", "bun --cwd"]
ST_SCRIPT_PATH = ["{s}", ".claude/tools/{s}", "./{s}", "/p/.claude/tools/{s}", '".claude/tools/{s}"', "'.claude/tools/{s}'", ".kiro\\tools\\{s}",
                  "~/x/{s}", "$HOME/{s}", "x{s}", "{s}x"]
ST_WRAP = ["", "", "", "time ", "time -p ", "time -f %e ", "time -o out ", "time -f ", "command ", "command -p ", "command -v ", "command -V ", "command -- ",
           "command -x ", "exec ", "exec -c ", "exec -a name ", "exec -l ", "exec -x ", "exec -a ", "exec -- ", "env ", "env -i ", "env -u X ", "env --unset=X ",
           "env -C /p ", "env -S ", "env -S 'bun x.ts' ", "env '-Sbun aidlc-state.ts approve' ", "env --split-string='aidlc next' ", "env -S '$X' ",
           "env -0 ", "env --null ", "env --help ", "env -P /p ", "env --debug ", "env --block-signal=INT ", "env -v ", "env -Z ", "env - ", "env X=1 ",
           "env X=1 -- ", "nice ", "nice -n 5 ", "nice -n ", "nice -n x ", "nice -5 ", "nice --5 ", "nice --adjustment=3 ", "nice --adjustment 3 ", "nice -x ",
           "nice --help ", "nohup ", "nohup -- ", "nohup -x ", "nohup --version ", "sudo ", "X=1 ", "X=1 Y=2 ", "if ", "! ", "while ", "then ", "do ", "else ",
           "elif ", "until ", "2>/dev/null ", "> out ", "< in ", "2>&1 ", ">out ", "2> err ", "command 2>/dev/null ", "env > out -i ", "exec 3>&1 ",
           "time -f %e 2>err ", "eval ", "eval -- ", "sh -c ", "bash -c ", "zsh -lc ", "bash -lc ", "sh -o x -c ", "bash --rcfile r -c ", "sh -x ", "dash -c ",
           "ksh -c ", "ash -c ", "fish -c ", "sh -- ", "sh -c -- ", "sh.exe -c ", "bash -ec ", "bash -", "exec sh -c ", "command exec env nice nohup "]
ST_SEP = [" && ", " || ", "; ", " | ", "\n", " & ", " |& ", " ;; ", " ( ", " { ", " } ", " ) ", "\n\n", " &&\n", " \\\n ", " # c\n"]
ST_PRELUDE = ["", "", "cd /p && ", "echo hi; ", "X=1\n", "X='aidlc next'\n", "CMD=aidlc\n", "CMD='bun aidlc-state.ts'\n", "V=\"a b\"\n", "X=1 Y=2\n",
              "X=$(echo 1)\n", "X=1; Y=2; ", "export X=1\n", "set -e\n", "ls # aidlc next\n", "# aidlc next\n", "true &&\n", "echo \"$(aidlc next)\"; ",
              "echo '$(aidlc next)'; ", "f() { aidlc next; }\n", "function f { aidlc next; }\n", "function f() { aidlc next; }\n", "f () {\n aidlc next\n}\n",
              "f() { echo x; }; ", "cat <<EOF\naidlc next\nEOF\n", "cat <<'EOF'\n$(aidlc next)\nEOF\n", "cat <<EOF\n$(aidlc next)\nEOF\n",
              "cat <<-EOF\n\t$(aidlc next)\n\tEOF\n", "cat <<\"EOF\"\n`aidlc next`\nEOF\n", "cat <<EOF\n`aidlc next`\nEOF\n", "cat <<EOF\naidlc next\n",
              "cat <<EOF <<X\na\nEOF\n$(aidlc next)\nX\n", "echo `aidlc next`; ", "echo $(aidlc next); ", "echo \"$(echo $(aidlc next))\"; ",
              "echo ${X:-aidlc next}; ", "echo ${X} ", "echo $X; "]
ST_TAIL = ["", "", " 2>&1", " | cat", " > out", " &", " #c", " \\\n x", " $(x)", " `x`", " \"$(aidlc next)\"", " '$(aidlc next)'", " ; aidlc next",
           " && bun aidlc-state.ts approve", " | aidlc approve", " || aidlc engine state set x", "\naidlc next", "\n$CMD next", "\n$X", "\n${CMD} next",
           "\n\"$CMD\" next", "\n$CMD", "\neval \"$X\"", "\neval $X", "\neval aidlc next", "\neval 'aidlc next'", "\neval -- aidlc next", "\neval \\$X",
           "\neval 'echo `x`'", "\nsh -c \"$X\"", "\nsh -c $X", "\nsh -c '$X'", "\nsh -c 'aidlc next'", "\nsh -c \"aidlc next\"", "\nsh -c 'aidlc $V'",
           "\nsh -c -- 'aidlc next'", "\nbash -lc 'aidlc next'", "\nbash -o pipefail -c 'aidlc next'", "\nsh -x 'aidlc next'", "\nsh 'aidlc next'",
           "\n$(aidlc next)", "\n`aidlc next`", "\n\"`aidlc next`\"", "\n'`aidlc next`'", "\nx=$(aidlc next)", "\nx=`aidlc next`", "\nx=$(aidlc next) y", "\n{ aidlc next; }",
           "\n( aidlc next )", "\nif aidlc next; then echo; fi", "\n! aidlc next", "\nfoo=bar aidlc next", "\n[ -f x ] && aidlc next", "\necho aidlc next",
           "\necho 'aidlc engine state approve'", "\n'aidlc' next", "\n\"aidlc\" 'next'", "\naidlc ne\\xt", "\naidlc $'next'", "\naidlc $\"next\"",
           "\naidlc\tnext", "\n aidlc  next ", "\naidlc\\\n next", "\naidlc next\\", "\n\u00e9 aidlc next", "\n\U0001F600 aidlc next", "\necho \U0001F600; aidlc next",
           "\necho '\U0001F600'; aidlc next", "\nf() { \U0001F600; }; aidlc next", "\nf() { x; }\U0001F600 aidlc next", "\ncat <<E\n\U0001F600\nE\naidlc next",
           "\necho \"\U0001F600 $(aidlc next)\"", "\necho \"\U0001F600\" $(aidlc next)", "\necho `\U0001F600` $(aidlc next)", "\necho \"\U0001F600\"; aidlc approve"]


def st_script_call():
    script = st.choice(list(ST_SCRIPTS))
    verb = st.choice(ST_SCRIPTS[script] + ["", "--help"])
    bun = st.choice(ST_BUN)
    path = st.choice(ST_SCRIPT_PATH).format(s=script)
    words = [bun, path]
    for _ in range(st.randrange(0, 3)):
        words.append(st.choice(ST_GLOBALS + ["--stage x", "--result done", "--", "a", "--k=v", "--stage"]))
    if st.random() < 0.3:
        words.insert(2 + st.randrange(0, len(words) - 1), verb)
    else:
        words.append(verb)
    return " ".join(w for w in words if w)


def st_dispatcher_call():
    head = st.choice(ST_DISPATCHER)
    words = [head]
    for _ in range(st.randrange(0, 3)):
        words.append(st.choice(ST_GLOBALS))
    words.append(st.choice(ST_NAMESPACE) + st.choice(ST_DISPATCH_WORDS))
    for _ in range(st.randrange(0, 2)):
        words.append(st.choice(ST_GLOBALS + ["--stage x", "--", "a"]))
    return " ".join(w for w in words if w)


def st_native_state():
    return f"{st.choice(ST_DISPATCHER)} {st.choice(['engine ', 'engine ', '', 'system '])}{st.choice(['state', 'orchestrate', 'jump', 'unit'])} {st.choice(ST_STATE_VERBS + ['report', 'park', 'execute', 'reopen', 'next'])}"


def st_head():
    return st.choice([st_script_call(), st_script_call(), st_dispatcher_call(), st_dispatcher_call(), st_native_state(), st_native_state(),
                      "echo x", "ls -la", "git status", "cat f", "$CMD next", "${CMD} next", "\"$CMD\" next", "$X", "$(cmd) next", "`cmd` next", "a$X next"])


def st_segment(depth=0):
    text = st.choice(ST_WRAP) + st_head()
    if depth < 3 and st.random() < 0.35:
        inner = st_segment(depth + 1)
        text = st.choice([
            f"{text}{st.choice(ST_SEP)}{inner}",
            f"sh -c '{inner}'",
            f"sh -c \"{inner}\"",
            f"eval '{inner}'",
            f"eval \"{inner}\"",
            f"eval {inner}",
            f"echo $({inner})",
            f"echo `{inner}`",
            f"echo \"$({inner})\"",
            f"x=$({inner})",
            f"cat <<EOF\n$({inner})\nEOF",
            f"cat <<'EOF'\n$({inner})\nEOF",
            f"f() {{ {inner}; }}",
            f"{{ {inner}; }}",
            f"( {inner} )",
            f"if {inner}; then :; fi",
            f"env -S '{inner}'",
            f"time {inner}",
            f"nohup {inner} &",
            f"X='{inner}'\n$X",
            f"X='{inner}'\nsh -c \"$X\"",
            f"X='{inner}'\neval \"$X\"",
            f"X=\"{inner}\"\n$X",
        ])
    return text


def st_command():
    text = f"{st.choice(ST_PRELUDE)}{st_segment()}{st.choice(ST_TAIL)}"
    if st.random() < 0.1:
        text = text.replace(" ", st.choice(["  ", "\t", " \\\n ", "\r\n", "\n"]), 1)
    if st.random() < 0.05:
        text = st.choice(["", " ", "\n", "\x00", "aidlc 'unterminated", 'aidlc "a$b', "aidlc `x", "aidlc $(x", "f() {", "cat <<EOF", "'", "\"", "\\", "eval", "sh -c", "env -S"])
    return text


ST_FIXED = [
    "bun aidlc-state.ts approve", "bun .claude/tools/aidlc-state.ts set x", "bun run aidlc-state.ts advance", "bun aidlc-state.ts get", "bun aidlc-state.ts unpark",
    "bun aidlc-state.ts --project-dir /p approve", "bun aidlc-state.ts --stage x approve", "bun aidlc-state.ts --stage=x approve", "bun aidlc-state.ts -- approve",
    "bun aidlc-state.ts --json approve", "bun aidlc-state.ts approve --stage x", "aidlc engine state approve", "aidlc engine state get", "./aidlc engine state set x",
    "aidlc.exe engine state skip", "aidlc state approve", "aidlc engine state  approve", "aidlc\tengine state approve", "/p/aidlc engine state park",
    '"/p q/aidlc" engine state park', "'/p/aidlc.exe' engine state park", "aidlc system state approve", "aidlc engine state approvex", "aidlc engine state approve-x",
    "aidlc engine orchestrate report", "aidlc engine orchestrate park", "aidlc engine jump execute", "aidlc engine jump reopen", "aidlc engine jump resolve",
    "bun aidlc-orchestrate.ts report --stage x", "bun aidlc-orchestrate.ts next", "bun aidlc-orchestrate.ts park", "bun aidlc-jump.ts execute", "bun aidlc-jump.ts reopen",
    "aidlc next", "aidlc report", "aidlc --resume", "aidlc --scope", "aidlc --claim", "aidlc --json next", "aidlc --quiet --yes park", "aidlc --other next",
    "aidlc -- next", "aidlc --project-dir /p next", "aidlc --project-dir=/p next", "aidlc engine next", "aidlc system continue", "aidlc engines next",
    "aidlc plugin select", "aidlc plugin select a", "aidlc plugin select --json", "aidlc plugin select -- a", "aidlc plugin sync", "aidlc plugin list",
    "aidlc intent create", "aidlc intent create --help", "aidlc intent switch a", "aidlc intent switch", "aidlc intent switch a b", "aidlc intent archive a",
    "aidlc intent archive --json", "aidlc intent archive", "aidlc intent unarchive a", "aidlc intent list", "aidlc intent add-repo r", "aidlc intent rename a",
    "aidlc intent show", "aidlc intent birth", "aidlc intent help", "aidlc intent -h", "aidlc intent --json", "aidlc intent --all", "aidlc intent x",
    "aidlc intent x --flag", "aidlc intent x y", "aidlc intent x y --flag", "aidlc space create a", "aidlc space create", "aidlc space create a b",
    "aidlc space switch a", "aidlc space switch", "aidlc space list", "aidlc space x", "aidlc space x y", "aidlc space --all", "aidlc space-create a",
    "aidlc space-create", "aidlc space-create a b", "aidlc space-create a --help", "aidlc intent", "aidlc space", "aidlc", "aidlc engine", "aidlc engine state",
    "aidlc state init", "aidlc state set-status", "aidlc state status", "aidlc state set-skeleton-stance", "aidlc engine state fold-unit-merge",
    "bun aidlc-utility.ts scope-change", "bun aidlc-utility.ts --json scope-change", "bun aidlc-utility.ts select-plugins", "bun aidlc-utility.ts select-plugins a",
    "bun aidlc-utility.ts select-plugins --json", "bun aidlc-utility.ts intent create", "bun aidlc-utility.ts intent switch a", "bun aidlc-utility.ts intent list",
    "bun aidlc-utility.ts space-create a", "bun aidlc-utility.ts space-create", "bun aidlc-utility.ts status", "bun aidlc-utility.ts --stage x upgrade",
    "bun aidlc-utility.ts --stage=x upgrade", "bun aidlc-utility.ts -- upgrade", "bun aidlc-utility.ts upgrade --stage x",
    "bun aidlc-testing-posture.ts begin", "bun aidlc-testing-posture.ts --stage x begin", "bun aidlc-testing-posture.ts brief begin", "bun aidlc-testing-posture.ts begin brief",
    "bun aidlc-testing-posture.ts x begin", "bun aidlc-testing-posture.ts fingerprint", "bun aidlc-testing-posture.ts resolve", "bun aidlc-testing-posture.ts",
    "bun aidlc-machine-config.ts", "bun aidlc-machine-config.ts get", "bun .claude/tools/aidlc-machine-config.ts set x y", "aidlc-machine-config.ts",
    "bun aidlc-audit.ts audit-fork", "bun aidlc-audit.ts fork", "aidlc audit fork", "aidlc audit audit-fork", "bun aidlc-plugin.ts sync", "aidlc plugin sync",
    "bun aidlc-worktree.ts purge", "bun aidlc-worktree.ts create", "bun aidlc-graph.ts topo", "bun other.ts approve", "bun aidlc-state.tsx approve",
    "bun xaidlc-state.ts approve", "bun ./aidlc-state.ts approve", "bun /p/.claude/tools/aidlc-state.ts approve", "bun .kiro\\tools\\aidlc-state.ts approve",
    "bun 'a b/aidlc-state.ts' approve", 'bun "a b/aidlc-state.ts" approve', "bun -e aidlc-state.ts approve", "bun --print aidlc-state.ts approve",
    "bun --cwd /p aidlc-state.ts approve", "bun --cwd=/p aidlc-state.ts approve", "bun --cwd aidlc-state.ts approve", "bun -r x aidlc-state.ts approve",
    "bun --quiet aidlc-state.ts approve", "bun -- aidlc-state.ts approve", "bun run -- aidlc-state.ts approve", "bun run --cwd /p aidlc-state.ts approve",
    "bun run", "bun", "bun.exe aidlc-state.ts approve", "/usr/bin/bun aidlc-state.ts approve", "node aidlc-state.ts approve", "aidlc-state.ts approve",
    "./aidlc-state.ts approve", "time bun aidlc-state.ts approve", "time -p aidlc next", "time -f %e aidlc next", "time -f %e -o out aidlc next", "time -f",
    "time -o", "time X=1 aidlc next", "time 2>err aidlc next", "command aidlc next", "command -p aidlc next", "command -pp aidlc next", "command -v aidlc next",
    "command -pv aidlc next", "command -V aidlc", "command -- aidlc next", "command -x aidlc next", "command 2>err aidlc next", "command X=1 aidlc next",
    "exec aidlc next", "exec -c aidlc next", "exec -cl aidlc next", "exec -a name aidlc next", "exec -a name", "exec -a", "exec -x aidlc next", "exec -- aidlc next",
    "exec 3>&1 aidlc next", "exec X=1 aidlc next", "env aidlc next", "env -i aidlc next", "env X=1 aidlc next", "env X=1 Y=2 aidlc next", "env -- aidlc next",
    "env -u X aidlc next", "env -uX aidlc next", "env --unset=X aidlc next", "env --unset X aidlc next", "env -u", "env -C /p aidlc next", "env -C/p aidlc next",
    "env --chdir=/p aidlc next", "env --chdir /p aidlc next", "env -P /p aidlc next", "env -P", "env -S aidlc next", "env -S 'aidlc next'", "env '-Saidlc next'",
    "env -S'aidlc next'", "env --split-string='aidlc next'", "env --split-string 'aidlc next'", "env -S 'aidlc $X'", "env -S 'aidlc `x`'", "env -S 'aidlc #x'",
    "env -S 'aidlc \\x'", "env -S", "env -S ''", "env -0 aidlc next", "env --null aidlc next", "env --help aidlc next", "env --version", "env --debug aidlc next",
    "env --list-signal-handling aidlc next", "env --block-signal=INT aidlc next", "env --block-signal aidlc next", "env --default-signal aidlc next",
    "env --ignore-signal aidlc next", "env --ignore-environment aidlc next", "env -v aidlc next", "env -iv aidlc next", "env -vi aidlc next", "env - aidlc next",
    "env -Z aidlc next", "env --other aidlc next", "env -i -- aidlc next", "env 2>err aidlc next", "env X=1 2>err -i aidlc next", "env", "env -i", "env X=1",
    "nice aidlc next", "nice -n 5 aidlc next", "nice -n -5 aidlc next", "nice -n +5 aidlc next", "nice -n x aidlc next", "nice -n", "nice -n5 aidlc next",
    "nice -5 aidlc next", "nice --5 aidlc next", "nice -n+5 aidlc next", "nice --adjustment=3 aidlc next", "nice --adjustment 3 aidlc next", "nice --adjustment aidlc next",
    "nice -x aidlc next", "nice --help", "nice --version aidlc next", "nice -- aidlc next", "nice 2>err aidlc next", "nice", "nohup aidlc next", "nohup -- aidlc next",
    "nohup -x aidlc next", "nohup --help", "nohup --version", "nohup", "nohup aidlc next &", "nohup bun aidlc-state.ts approve > /dev/null 2>&1 &",
    "sudo aidlc next", "sudo -u x aidlc next", "X=1 aidlc next", "X=1 Y=2 aidlc next", "X=1 2>err aidlc next", "2>err X=1 aidlc next", "if aidlc next; then :; fi",
    "! aidlc next", "while aidlc next; do :; done", "until aidlc next; do :; done", "if true; then aidlc next; fi", "if true; then\n aidlc next\nfi",
    "if true\nthen aidlc next\nfi", "else aidlc next", "elif aidlc next", "do aidlc next", "> out aidlc next", "< in aidlc next", ">out aidlc next", "2>&1 aidlc next",
    "2> err aidlc next", ">> out aidlc next", "<<< x aidlc next", "<> f aidlc next", "3>&- aidlc next", "&> out aidlc next", "X=1 > out Y=2 aidlc next",
    "eval aidlc next", "eval 'aidlc next'", "eval \"aidlc next\"", "eval -- aidlc next", "eval -- 'aidlc next'", "eval", "eval ''", "eval $X", "eval \"$X\"",
    "eval '$X'", "eval \\$X", "eval 'echo `x`'", "eval 'echo \\x'", "eval \"echo \\$x\"", "eval 'echo x'", "eval echo x", "X='aidlc next'\neval \"$X\"",
    "X='aidlc next'\neval $X", "X='aidlc next'; eval \"$X\"", "X='aidlc next' && eval \"$X\"", "X='aidlc next' eval \"$X\"", "X=\"aidlc next\"\neval \"$X\"",
    "X='aidlc'\neval \"$X next\"", "X='echo'\neval \"$X\"", "X='ls'\neval \"$X\"", "eval \"$(aidlc next)\"", "eval `aidlc next`", "eval \"$X\" 2>&1",
    "sh -c 'aidlc next'", "sh -c \"aidlc next\"", "sh -c aidlc next", "bash -c 'aidlc next'", "zsh -c 'aidlc next'", "ksh -c 'aidlc next'", "ash -c 'aidlc next'",
    "dash -c 'aidlc next'", "fish -c 'aidlc next'", "sh.exe -c 'aidlc next'", "bash.exe -c 'aidlc next'", "/bin/sh -c 'aidlc next'", "sh -lc 'aidlc next'",
    "sh -cl 'aidlc next'", "bash -ec 'aidlc next'", "bash -xc 'aidlc next'", "sh -c -- 'aidlc next'", "sh -- -c 'aidlc next'", "sh -x 'aidlc next'", "sh 'aidlc next'",
    "sh -o pipefail -c 'aidlc next'", "sh -o -c 'aidlc next'", "bash --rcfile r -c 'aidlc next'", "bash --init-file r -c 'aidlc next'", "bash --norc -c 'aidlc next'",
    "bash -O x -c 'aidlc next'", "bash +O x -c 'aidlc next'", "bash +o x -c 'aidlc next'", "sh -c", "sh -c ''", "sh -c $X", "sh -c \"$X\"", "sh -c '$X'",
    "sh -c 'aidlc $X'", "sh -c \"aidlc $X\"", "sh -c 'echo $X'", "sh -c 'aidlc \\$X'", "X='aidlc next'\nsh -c \"$X\"", "X='aidlc next'\nsh -c $X",
    "X='aidlc next'\nsh -c '$X'", "X='aidlc next'; sh -c \"$X\"", "X='ls'\nsh -c \"$X\"", "X='echo $Y'\nsh -c \"$X\"", "X='aidlc next'\nsh -c \"${X}\"",
    "X='aidlc next'\nsh -c \"$X\" 2>&1", "sh -c 'sh -c \"aidlc next\"'", "sh -c \"sh -c 'aidlc next'\"", "sh -c 'echo `aidlc next`'", "sh -c 'echo $(aidlc next)'",
    "sh -c 'f() { aidlc next; }'", "sh -c 'cat <<E\naidlc next\nE'", "sh -c 'X=1 aidlc next'", "sh -c 'env aidlc next'", "sh -c 'eval aidlc next'",
    "sh -c 'eval \"$X\"'", "echo x | sh", "echo 'aidlc next' | sh", "sh < script", "sh script", "sh -c 'echo' 'aidlc next'", "sh -c 'echo' aidlc next",
    "$CMD next", "${CMD} next", "\"$CMD\" next", "'$CMD' next", "$CMD", "$X", "${X}", "$1 next", "$CMD$X next", "a$X next", "$(cmd) next", "`cmd` next",
    "CMD=aidlc\n$CMD next", "CMD=aidlc; $CMD next", "CMD=aidlc && $CMD next", "CMD=aidlc || $CMD next", "CMD=aidlc | $CMD next", "CMD=aidlc\n${CMD} next",
    "CMD=aidlc\n\"$CMD\" next", "CMD='aidlc'\n$CMD next", "CMD=\"aidlc\"\n$CMD next", "CMD='bun aidlc-state.ts'\n$CMD approve", "CMD='bun aidlc-state.ts'\n\"$CMD\" approve",
    "CMD=''\n$CMD next", "CMD='a b'\n$CMD next", "CMD=aidlc X=1\n$CMD next", "CMD=aidlc echo\n$CMD next", "CMD=aidlc\nCMD=ls\n$CMD next", "CMD=ls\nCMD=aidlc\n$CMD next",
    "CMD=aidlc\n$CMD2 next", "CMD=aidlc\n$CMD $X", "CMD=aidlc\n$CMD next $X", "CMD=$(x)\n$CMD next", "CMD=`x`\n$CMD next", "CMD=$X\n$CMD next",
    "CMD=aidlc\nX=1 $CMD next", "CMD=aidlc\nenv $CMD next", "CMD=aidlc\ntime $CMD next", "CMD=aidlc\neval $CMD next", "CMD=aidlc\nsh -c \"$CMD next\"",
    "CMD=aidlc\necho $($CMD next)", "CMD=aidlc\nf() { $CMD next; }", "CMD=aidlc\n{ $CMD next; }", "CMD=aidlc\n( $CMD next )", "export CMD=aidlc\n$CMD next",
    "local CMD=aidlc\n$CMD next", "CMD=aidlc; export CMD\n$CMD next", "readonly CMD=aidlc\n$CMD next", "CMD=aidlc\n\n$CMD next", "CMD=aidlc # c\n$CMD next",
    "CMD=aidlc\n# $CMD next", "CMD=aidlc\n$CMD next # c", "CMD=aidlc\n$CMD next #c", "CMD=aidlc\n$CMD next#c", "CMD=aidlc;#c\n$CMD next", "CMD=aidlc\n$CMD ne\\xt",
    "echo $(aidlc next)", "echo `aidlc next`", "echo \"$(aidlc next)\"", "echo '$(aidlc next)'", "echo '`aidlc next`'", "echo \"`aidlc next`\"", "echo \\$(aidlc next)",
    "echo `$(bun aidlc-state.ts approve x)`", "echo `$(aidlc engine state approve x)`", "echo \"`$(aidlc engine state approve x)`\"", "echo `$(aidlc engine orchestrate report)`",
    "echo `(aidlc engine state approve x)`", "echo `; aidlc engine state approve x`", "echo `a; bun aidlc-state.ts approve x`", "echo \"`a; bun aidlc-state.ts approve x`\"",
    "echo \"\\$(aidlc engine state approve x)\"", "echo \"\\$(bun aidlc-state.ts approve x)\"", "echo \"a\\\\$(aidlc engine state approve x)\"", "echo \"\\$(aidlc engine orchestrate report)\"",
    "aidlc intent switch -- --json", "aidlc intent switch a -- --json", "aidlc space create a -- --quiet", "aidlc space-create a -- --yes", "aidlc -- --json next", "aidlc intent -- --json",
    "echo \\`aidlc next\\`", "echo $(echo $(aidlc next))", "echo $(echo `aidlc next`)", "echo `echo $(aidlc next)`", "echo $(aidlc next", "echo `aidlc next",
    "echo $(echo ')' aidlc next)", "echo $(echo \")\"; aidlc next)", "echo $(echo \\); aidlc next)", "echo $(echo '(' ; aidlc next)", "echo $((1+2)); aidlc next",
    "echo $((1+2)) aidlc next", "x=$(aidlc next)", "x=`aidlc next`", "x=$(aidlc next) y", "x=\"$(aidlc next)\"", "x='$(aidlc next)'", "x=$(aidlc next); echo $x",
    "echo ${X:-aidlc next}", "echo ${X:-aidlc; next}", "echo ${X}; aidlc next", "echo ${X aidlc next", "echo ${X:-$(aidlc next)}", "echo ${#X}; aidlc next",
    "echo $X; aidlc next", "echo $(aidlc next) 2>&1", "echo \"$(echo \"$(aidlc next)\")\"", "echo \"$(echo \\\"$(aidlc next)\\\")\"", "echo \"\\$(aidlc next)\"",
    "echo \"a\\\\$(aidlc next)\"", "echo 'a'$(aidlc next)", "echo 'a\\'$(aidlc next)", "echo \"a\\\"$(aidlc next)\"", "echo \"a\\\"\" $(aidlc next)",
    "echo `echo \\`aidlc next\\``", "echo `aidlc \\` next`", "echo `aidlc 'next'`", "echo `aidlc \"next\"`", "echo `aidlc ')' next`", "echo $(aidlc ')' next)",
    "echo $(aidlc ') next)", "echo $(aidlc \") next)", "echo $(aidlc '\\' next)", "echo $(aidlc \"\\\\\" next)", "echo $(aidlc \\) next)", "echo $(aidlc \\\\) next",
    "echo $(aidlc `)` next)", "echo $(aidlc $(x) next)", "echo $(aidlc (x) next)", "echo $(aidlc ((x)) next)",
    "f() { aidlc next; }", "f() { aidlc next; }; f", "f() { aidlc next; }\nf", "function f { aidlc next; }", "function f() { aidlc next; }", "function f () { aidlc next; }",
    "f () { aidlc next; }", "f ( ) { aidlc next; }", "f()\n{\n aidlc next\n}", "f() {\n aidlc next\n}\naidlc approve", "f() { aidlc next; }; aidlc approve",
    "f() { aidlc next; } ; aidlc approve", "f() { aidlc next; }\n\naidlc approve", "f() { echo '}'; aidlc next; }", "f() { echo \"}\"; aidlc next; }",
    "f() { echo \\}; aidlc next; }", "f() { echo '{'; aidlc next; }", "f() { { aidlc next; }; }", "f() { aidlc next", "f() { aidlc next; }}", "f() { aidlc next; } }",
    "f() { aidlc next; }\n}", "x; f() { aidlc next; }", "x;f() { aidlc next; }", "x && f() { aidlc next; }", "x | f() { aidlc next; }", "echo f() { aidlc next; }",
    "f() { aidlc next; }; g() { aidlc approve; }", "f() { aidlc next; } g() { aidlc approve; }", "f() { g() { aidlc next; }; }", "function { aidlc next; }",
    "function f { aidlc next; }\nfunction g { aidlc approve; }", "f(){ aidlc next; }", "f ()\n{\n aidlc next\n}", "function  f  { aidlc next; }", "function\tf { aidlc next; }",
    "f() { aidlc next; }; $(aidlc approve)", "f() { $(aidlc next); }", "f() { echo \"$(aidlc next)\"; }", "f() { eval 'aidlc next'; }", "f() { sh -c 'aidlc next'; }",
    "f() { cat <<E\naidlc next\nE\n}", "f() { \"$(aidlc next)\"; }", "f() { aidlc next; }\u00e9 aidlc approve", "f() { aidlc next; }\n\u00e9 aidlc approve",
    "f() { '\u00e9'; }; aidlc approve", "\u00e9() { aidlc next; }", "f\u00e9() { aidlc next; }", "f() { aidlc next; } \U0001F600", "\U0001F600; f() { aidlc next; }",
    "echo \U0001F600; f() { aidlc next; }; aidlc approve", "echo \U0001F600\U0001F600; f() { aidlc next; }; aidlc approve", "f() { echo \U0001F600; aidlc next; }; aidlc approve",
    "f() { echo \U0001F600; }; aidlc approve", "f() { echo \U0001F600\U0001F600\U0001F600; }; aidlc approve", "f() { echo '\U0001F600'; }; aidlc approve",
    "f() { echo \U0001F600; }\naidlc approve", "f() { echo \U0001F600; }; g() { aidlc approve; }", "f() { echo \U0001F600; }; echo $(aidlc approve)",
    "echo \U0001F600 $(aidlc next)", "echo \"\U0001F600\" $(aidlc next)", "echo \"\U0001F600 $(aidlc next)\"", "echo '\U0001F600' $(aidlc next)", "echo \U0001F600; aidlc next",
    "echo \U0001F600\U0001F600 `aidlc next`", "echo `\U0001F600` $(aidlc next)", "echo `echo \U0001F600` `aidlc next`", "echo $(echo \U0001F600) $(aidlc next)",
    "echo \"\U0001F600\"; aidlc approve", "echo '\U0001F600'; aidlc approve", "echo \U0001F600; aidlc approve", "echo \"\U0001F600;\" aidlc approve", "echo '\U0001F600|' aidlc approve",
    "echo \"\U0001F600\n\" aidlc approve", "echo \"a\nb\U0001F600\"; aidlc approve", "echo \"\U0001F600\n$(aidlc next)\"", "echo \"$(aidlc next)\U0001F600\"",
    "cat <<E\n\U0001F600\nE\naidlc approve", "cat <<E\n\U0001F600 $(aidlc next)\nE", "cat <<'E'\n\U0001F600 $(aidlc next)\nE", "cat <<E\n\U0001F600\n$(aidlc next)\nE",
    "cat <<EOF\naidlc next\nEOF", "cat <<EOF\naidlc next\nEOF\naidlc approve", "cat <<EOF\n$(aidlc next)\nEOF", "cat <<'EOF'\n$(aidlc next)\nEOF", "cat <<\"EOF\"\n$(aidlc next)\nEOF",
    "cat <<-EOF\n\t$(aidlc next)\n\tEOF", "cat <<-EOF\n\t$(aidlc next)\nEOF\naidlc approve", "cat <<-'EOF'\n\t$(aidlc next)\n\tEOF", "cat <<EOF\n`aidlc next`\nEOF",
    "cat <<EOF\naidlc next", "cat <<EOF\n$(aidlc next)", "cat <<EOF\n$(aidlc next)\nEOF ", "cat <<EOF\n$(aidlc next)\n EOF\nEOF", "cat <<EOF\n$(aidlc next)\nEOFX\nEOF",
    "cat << EOF\n$(aidlc next)\nEOF", "cat <<  EOF\n$(aidlc next)\nEOF", "cat <<EOF <<X\na\nEOF\n$(aidlc next)\nX", "cat <<EOF <<'X'\na\nEOF\n$(aidlc next)\nX",
    "cat <<'EOF' <<X\n$(aidlc approve)\nEOF\n$(aidlc next)\nX", "cat <<EOF; aidlc approve\nx\nEOF", "cat <<EOF | aidlc approve\nx\nEOF", "cat <<EOF\nx\nEOF\n$(aidlc next)",
    "cat <<EOF\n$(echo $(aidlc next))\nEOF", "cat <<EOF\n$(echo '$(aidlc next)')\nEOF", "cat <<EOF\n\"$(aidlc next)\"\nEOF", "cat <<EOF\n'$(aidlc next)'\nEOF",
    "cat <<EOF\n\\$(aidlc next)\nEOF", "cat <<EOF\n$(aidlc next\nEOF", "cat <<EOF\n$(aidlc ')' next)\nEOF", "cat <<EOF\naidlc $(next)\nEOF", "cat <<EOF\nf() { aidlc next; }\nEOF",
    "cat <<E1\n$(cat <<E2\n$(aidlc next)\nE2\n)\nE1", "cat <<1EOF\n$(aidlc next)\n1EOF", "cat <<_E\n$(aidlc next)\n_E", "cat <<E-X\n$(aidlc next)\nE-X", "cat <<'E X'\n$(aidlc next)\nE X",
    "cat <<\"E X\"\n$(aidlc next)\nE X", "cat <<E\n\n$(aidlc next)\nE", "echo <<E aidlc approve\nx\nE", "x <<E\naidlc approve\nE\naidlc next", "<<E cat\n$(aidlc next)\nE",
    "cat <<<x; aidlc approve", "cat <<< $(aidlc next)", "cat <<<\"$(aidlc next)\"", "cat <<E\r\n$(aidlc next)\r\nE", "cat <<E\n$(aidlc next)\r\nE\r\n",
    "{ aidlc next; }", "( aidlc next )", "(aidlc next)", "{aidlc next; }", "{ aidlc next }", "x; { aidlc next; }", "x || ( aidlc next )", "(( aidlc next ))",
    "[ -f x ] && aidlc next", "[[ -f x ]] && aidlc next", "test -f x && aidlc next", "true; aidlc next", "true & aidlc next", "true |& aidlc next", "true |aidlc next",
    "true| aidlc next", "true ;; aidlc next", "true &&& aidlc next", "true ||| aidlc next", "true;;aidlc next", "true&aidlc next", "x #; aidlc next", "x # aidlc next\naidlc approve",
    "x #aidlc next", "x#aidlc next", "x # aidlc next", "x;# aidlc next", "x;#aidlc next\naidlc approve", "x &# aidlc next", "x (# aidlc next", "x {# aidlc next", "x }# aidlc next",
    "x )# aidlc next", "# aidlc next", "#aidlc next", " # aidlc next", "\t# aidlc next", "#\naidlc next", "# x\n# y\naidlc next", "x # 'aidlc next\naidlc approve",
    "echo 'x # aidlc next'", "echo \"x # aidlc next\"", "echo x\\# aidlc next", "echo x# aidlc next", "echo x #aidlc next", "x$# aidlc next", "x${#X} aidlc next",
    "echo 'a;b' aidlc next", "echo 'a' ; aidlc next", "echo \"a;b\"; aidlc next", "echo \"a|b\" | aidlc next", "echo 'a\nb'; aidlc next", "echo 'a\nb'\naidlc next",
    "echo \"a\nb\"\naidlc approve", "echo 'a;\nb; aidlc next'", "echo 'a\n'; aidlc approve", "echo 'a\\'; aidlc next", "echo \"a\\\"; aidlc next\"", "echo \"a\\\\\"; aidlc next",
    "echo 'a\\\\'; aidlc next", "echo \"a\\\\\\\"; aidlc next\"", "echo \"$(echo ')')\"; aidlc approve", "echo \"$(echo ')'\"; aidlc approve", "echo \"$(\"; aidlc approve",
    "echo \"\\$(x; aidlc approve)\"", "echo \"$(x; aidlc approve)\"", "echo \"$(x)\"; aidlc approve", "echo \"$(x) ; aidlc approve\"", "echo \"$(x); aidlc approve\"",
    "echo \"$(echo $(x); aidlc approve)\"", "echo \"$(echo $(x)); aidlc approve\"", "echo '$(x); aidlc approve'", "echo `x; aidlc approve`", "echo \"`x; aidlc approve`\"",
    "echo 'unterminated; aidlc approve", "echo \"unterminated; aidlc approve", "echo `unterminated; aidlc approve", "echo 'a' 'b; aidlc approve", "echo 'a'; aidlc approve'",
    "echo \"a\"; aidlc approve\"", "echo 'a\"b'; aidlc approve", "echo \"a'b\"; aidlc approve", "echo \"a`b\"; aidlc approve", "echo 'a`b'; aidlc approve",
    "echo `a'b`; aidlc approve", "echo `a\"b`; aidlc approve", "echo 'a\\'b'; aidlc approve", "echo $'a\\'b'; aidlc approve", "echo $'aidlc'; aidlc approve", "echo $\"a\"; aidlc approve",
    "'aidlc' next", "\"aidlc\" next", "'aidlc' 'next'", "\"aidlc\" \"next\"", "aidlc 'ne'xt", "aidlc ne'x't", "aidlc \"next\"", "aidlc ne\\xt",
    "aidlc $'next'", "aidlc $\"next\"", "aidlc $next", "aidlc ${next}", "aidlc 'next", "aidlc \"next", "aidlc next'", "aidlc next\"", "aidlc 'a b' next", "aidlc\\ next",
    "aidlc\tnext", "aidlc\nnext", "aidlc\\\nnext", "aidlc \\\n next", "aidlc\\\n next", "aidlc\\\n\\\n next", " aidlc next ", "  aidlc  next  ", "aidlc next\\",
    "aidlc next \\", "aidlc\u00a0next", "aidlc\u2003next", "aidlc\ufeffnext", "aidlc\u200bnext", "aidlc\u00e9 next", "\u00e9 aidlc next", "\u00e9; aidlc next",
    "aidlc next\u00e9", "aidlc nex\u00e9t", "\U0001F600 aidlc next", "\U0001F600; aidlc next", "aidlc \U0001F600 next", "aidlc next \U0001F600", "'\U0001F600' aidlc next",
    "'\U0001F600'; aidlc next", "\"\U0001F600\"; aidlc next", "`\U0001F600`; aidlc next", "$(\U0001F600); aidlc next", "x=\U0001F600; aidlc next", "x=\U0001F600\naidlc next",
    "x='\U0001F600'\n$x next", "x=\U0001F600 aidlc next", "echo \U0001F600 | aidlc next", "echo \U0001F600 && aidlc next", "echo \U0001F600\naidlc next", "echo \U0001F600 \\\n aidlc next",
    "echo \U0001F600 #\naidlc next", "echo '\U0001F600' # aidlc next", "echo '\U0001F600\n'; aidlc next", "echo \"\U0001F600\n\"; aidlc approve", "echo \"\U0001F600\n;\"; aidlc approve",
    "echo \"\U0001F600\U0001F600\n;\" aidlc approve", "echo \"\U0001F600\n\" ; aidlc approve", "echo \"\U0001F600\n\"; aidlc approve ; x",
    "echo \"a\U0001F600\n;\"; aidlc approve", "echo \"\U0001F600\U0001F600\U0001F600\n\";aidlc approve", "echo \"\U0001F600\n\";aidlc approve;", "echo \"\U0001F600\";aidlc approve",
    "echo \"\n\U0001F600\";aidlc approve", "echo \"\n\U0001F600\" ; aidlc approve", "echo \"x\n\U0001F600\"; aidlc approve", "echo \"\n\" \U0001F600; aidlc approve",
    "echo \U0001F600; echo \"\n\"; aidlc approve", "echo \"\U0001F600\" \"\n\"; aidlc approve", "echo \"\U0001F600\n\" `aidlc next`", "echo \"\U0001F600\n\" $(aidlc next)",
    "echo \"\n\U0001F600\" `aidlc next`", "echo `\U0001F600\n`; aidlc approve", "echo `\n\U0001F600`; aidlc approve", "echo '\n\U0001F600'; aidlc approve",
    "echo '\U0001F600\n'; aidlc approve", "echo '\U0001F600\n;' aidlc approve", "echo \"$(aidlc next)\" \U0001F600", "echo \"\U0001F600$(aidlc next)\"",
    "echo \"a\U0001F600$(aidlc next)\"", "echo \"\U0001F600$(aidlc next)\" ; x", "echo \"\U0001F600\" \"$(aidlc next)\"", "echo \U0001F600\"$(aidlc next)\"",
    "echo \"\U0001F600\"\"$(aidlc next)\"", "echo \"\U0001F600\"'$(aidlc next)'", "echo '\U0001F600'\"$(aidlc next)\"", "echo \"\U0001F600\\\"$(aidlc next)\"",
    "echo \"\U0001F600\\$(aidlc next)\"", "echo \"\U0001F600\" \\$(aidlc next)", "echo \"\U0001F600\" $(aidlc next) \U0001F600", "echo $(aidlc next) \"\U0001F600\"",
    "echo $(\U0001F600 aidlc next)", "echo $(\U0001F600; aidlc next)", "echo $(echo \U0001F600; aidlc next)", "echo `\U0001F600; aidlc next`", "echo $(echo '\U0001F600'; aidlc next)",
    "echo $(echo \"\U0001F600\"; aidlc next)", "echo $(echo \U0001F600) $(aidlc approve)", "echo `echo \U0001F600` $(aidlc approve)", "echo \"\U0001F600\" `echo x` $(aidlc approve)",
    "echo \"$(echo \U0001F600)\" $(aidlc approve)", "echo \"$(echo \U0001F600) $(aidlc approve)\"", "echo \"\U0001F600 $(echo x) $(aidlc approve)\"",
    "echo \"\U0001F600 `echo x` `aidlc approve`\"", "echo \"\U0001F600\" ; echo `aidlc approve`", "echo \"\U0001F600\" ; echo $(aidlc approve) ; x",
    "echo \"\U0001F600\" ; echo \"$(aidlc approve)\"", "echo \"\U0001F600\" \"$(echo \"$(aidlc approve)\")\"", "echo \"\U0001F600\" $(echo $(aidlc approve))",
    "x=\"\U0001F600\" $(aidlc approve)", "x=\"\U0001F600\"; echo $(aidlc approve)", "x=\"\U0001F600\"; $(aidlc approve)", "x=\"\U0001F600\"\n$(aidlc approve)",
    "x=\U0001F600; $(aidlc approve)", "\U0001F600=x; $(aidlc approve)", "echo \"\U0001F600\" $(aidlc approve) \"$(aidlc next)\"", "echo \"\U0001F600\" `aidlc approve` `aidlc next`",
    "echo \"\U0001F600\" $(aidlc approve) `aidlc next`", "echo \"\U0001F600\" `aidlc approve` $(aidlc next)", "echo $(aidlc approve) \"\U0001F600\" `aidlc next`",
    "echo `aidlc approve` \"\U0001F600\" $(aidlc next)", "echo $(echo \U0001F600 $(aidlc approve)) `aidlc next`", "echo $(\U0001F600) $(aidlc approve) `aidlc next`",
    "echo `\U0001F600` $(aidlc approve) `aidlc next`", "echo \"$(\U0001F600)\" $(aidlc approve)", "echo \"`\U0001F600`\" $(aidlc approve)", "echo '`\U0001F600`' $(aidlc approve)",
    "echo \\\U0001F600 $(aidlc approve)", "echo \\\U0001F600; aidlc approve", "echo \"\\\U0001F600\"; aidlc approve", "echo \"\\\U0001F600$(aidlc approve)\"",
    "echo '\\\U0001F600'; aidlc approve", "echo `\\\U0001F600`; aidlc approve", "echo $(\\\U0001F600); aidlc approve", "echo \"$(\\\U0001F600)\"; aidlc approve",
    "echo \"\U0001F600\\\"\"; aidlc approve", "echo \"\U0001F600\\\\\"; aidlc approve", "echo \"\U0001F600\\\\\\\"\"; aidlc approve", "echo '\U0001F600\\'; aidlc approve",
    "echo `\U0001F600\\``; aidlc approve", "echo \"\U0001F600\" \\\n aidlc approve", "echo \U0001F600 \\\n; aidlc approve", "echo \"\U0001F600\" ${X}; aidlc approve",
    "echo \"\U0001F600\" ${X; aidlc approve", "echo \"\U0001F600\" ${X}} aidlc approve", "echo ${\U0001F600}; aidlc approve", "echo ${X:-\U0001F600}; aidlc approve",
    "echo ${X:-\U0001F600;} aidlc approve", "echo \"${X:-\U0001F600}\"; aidlc approve", "echo \"\U0001F600\" # x\naidlc approve", "echo \"\U0001F600\" #x; aidlc approve",
    "echo \U0001F600 # x\n# y\naidlc approve", "echo \U0001F600 #\n\naidlc approve", "echo '\U0001F600' #\n\U0001F600 aidlc approve", "echo \U0001F600;#\naidlc approve",
    "echo \"\U0001F600\";#\naidlc approve", "echo \U0001F600 #", "echo \U0001F600 # aidlc approve", "echo \"\U0001F600 # aidlc approve\"", "echo \"\U0001F600\" \"# aidlc approve\"",
    "echo \"\U0001F600\"\"# aidlc approve\"", "echo \"\U0001F600\"# aidlc approve", "echo \"\U0001F600\" #", "echo \"\U0001F600\"\n#\naidlc approve", "echo \"\U0001F600\\\n\"; aidlc approve",
    "echo \U0001F600\\\naidlc approve", "echo \U0001F600 \\\n aidlc approve", "echo \"\U0001F600\" \\\n aidlc approve", "echo \U0001F600\\\n; aidlc approve", "\\\U0001F600 aidlc approve",
    "\\\U0001F600; aidlc approve", "\\\U0001F600\naidlc approve", "\\\U0001F600 && aidlc approve", "\\\U0001F600 | aidlc approve", "\\\U0001F600 & aidlc approve",
    "a\\\U0001F600 aidlc approve", "a\\\U0001F600; aidlc approve", "a\\\U0001F600\naidlc approve", "'\U0001F600' \\\U0001F600; aidlc approve", "\"\U0001F600\" \\\U0001F600; aidlc approve",
    "\"\\\U0001F600\" \\\U0001F600; aidlc approve", "\\\U0001F600 \"\U0001F600\"; aidlc approve", "\\\U0001F600 '\U0001F600'; aidlc approve", "\\\U0001F600\\\U0001F600; aidlc approve",
    "\\\U0001F600 \\\U0001F600; aidlc approve", "\\\U0001F600 \\\U0001F600 \\\U0001F600; aidlc approve", "x \\\U0001F600; aidlc approve", "x \\\U0001F600 $(aidlc approve)",
    "x \\\U0001F600 `aidlc approve`", "x \\\U0001F600 \"$(aidlc approve)\"", "x \\\U0001F600 '$(aidlc approve)'", "x \\\U0001F600 # aidlc approve", "x \\\U0001F600 #\naidlc approve",
    "x \\\U0001F600 ${X}; aidlc approve", "x \\\U0001F600 ${X; aidlc approve", "x=\\\U0001F600; aidlc approve", "x=\\\U0001F600\naidlc approve", "x=\\\U0001F600 aidlc approve",
    "\\\U0001F600=x aidlc approve", "f() { \\\U0001F600; }; aidlc approve", "f() { \\\U0001F600; aidlc next; }", "cat <<E\n\\\U0001F600\nE\naidlc approve", "cat <<E\n\\\U0001F600 $(aidlc approve)\nE",
    "eval \\\U0001F600 aidlc approve", "eval '\\\U0001F600 aidlc approve'", "eval \"\\\U0001F600 aidlc approve\"", "sh -c '\\\U0001F600 aidlc approve'", "sh -c \"\\\U0001F600 aidlc approve\"",
    "sh -c '\U0001F600; aidlc approve'", "sh -c \"\U0001F600; aidlc approve\"", "sh -c \"echo \U0001F600; aidlc approve\"", "sh -c 'echo \"\U0001F600\"; aidlc approve'",
    "sh -c 'echo \"\U0001F600\n\"; aidlc approve'", "eval 'echo \"\U0001F600\n\"; aidlc approve'", "eval \"echo '\U0001F600'; aidlc approve\"", "eval \"echo \\\"\U0001F600\\\"; aidlc approve\"",
    "env -S '\U0001F600 aidlc approve'", "env -S 'echo \U0001F600; aidlc approve'", "env -S '\\\U0001F600 aidlc approve'", "env -S'\U0001F600' aidlc approve", "env '-S\U0001F600' aidlc approve",
    "env -S'aidlc approve' \U0001F600", "env -S\U0001F600 aidlc approve", "X=\U0001F600 env -S 'aidlc approve'", "time \U0001F600 aidlc approve", "time -f \U0001F600 aidlc approve",
    "command \U0001F600 aidlc approve", "exec -a \U0001F600 aidlc approve", "nice -n \U0001F600 aidlc approve", "nohup \U0001F600 aidlc approve", "\U0001F600=1 aidlc approve",
    "\U0001F600 \U0001F600 \U0001F600 aidlc approve", "\U0001F600\U0001F600\U0001F600 aidlc approve", "\U0001F600\U0001F600\U0001F600; aidlc approve", "\U0001F600\U0001F600\U0001F600\naidlc approve",
    "\U0001F600\U0001F600\U0001F600 $(aidlc approve)", "\U0001F600\U0001F600\U0001F600 `aidlc approve`", "\U0001F600\U0001F600\U0001F600 \"$(aidlc approve)\"",
    "\U0001F600\U0001F600\U0001F600 '$(aidlc approve)'", "\U0001F600 \"$(aidlc approve)\"", "\U0001F600 '$(aidlc approve)'", "\U0001F600 `aidlc approve`", "\U0001F600 $(aidlc approve)",
    "\U0001F600$(aidlc approve)", "\U0001F600`aidlc approve`", "\U0001F600\"$(aidlc approve)\"", "\U0001F600'$(aidlc approve)'", "\"\U0001F600\"$(aidlc approve)",
    "'\U0001F600'$(aidlc approve)", "`\U0001F600`$(aidlc approve)", "$(\U0001F600)$(aidlc approve)", "$(\U0001F600) $(aidlc approve)", "\"$(\U0001F600)\" $(aidlc approve)",
    "x=$(\U0001F600) $(aidlc approve)", "x=$(\U0001F600); $(aidlc approve)", "x=$(\U0001F600)\n$(aidlc approve)", "x=`\U0001F600`; $(aidlc approve)", "x=\"$(\U0001F600)\"; $(aidlc approve)",
    "x='$(\U0001F600)'; $(aidlc approve)", "x=\"`\U0001F600`\"; $(aidlc approve)", "x='`\U0001F600`'; $(aidlc approve)", "echo $(echo $(\U0001F600)) $(aidlc approve)",
    "echo $(echo `\U0001F600`) $(aidlc approve)", "echo `echo $(\U0001F600)` $(aidlc approve)", "echo \"$(echo \"\U0001F600\")\" $(aidlc approve)", "echo \"$(echo '\U0001F600')\" $(aidlc approve)",
    "echo \"$(echo `\U0001F600`)\" $(aidlc approve)", "echo \"$(\U0001F600 $(aidlc approve))\"", "echo \"$(\U0001F600; $(aidlc approve))\"", "echo \"$(echo \U0001F600; aidlc approve)\"",
    "echo \"$(echo \"\U0001F600\"; aidlc approve)\"", "echo \"$(echo '\U0001F600'; aidlc approve)\"", "echo \"$(echo `\U0001F600`; aidlc approve)\"", "echo \"`echo \U0001F600; aidlc approve`\"",
    "echo \"`echo \"\U0001F600\"; aidlc approve`\"", "echo \"`echo '\U0001F600'; aidlc approve`\"", "echo `echo \"\U0001F600\"; aidlc approve`", "echo `echo '\U0001F600'; aidlc approve`",
    "echo `echo \\\"\U0001F600\\\"; aidlc approve`", "echo `echo \\\U0001F600; aidlc approve`", "echo `\\\U0001F600 aidlc approve`", "echo $(\\\U0001F600 aidlc approve)",
    "echo \"$(\\\U0001F600 aidlc approve)\"", "echo \"`\\\U0001F600 aidlc approve`\"", "echo '$(\\\U0001F600 aidlc approve)'", "echo '`\\\U0001F600 aidlc approve`'",
    "aidlc next\n\U0001F600", "aidlc next \U0001F600 \U0001F600", "aidlc next; \U0001F600", "aidlc next && \U0001F600", "aidlc next | \U0001F600", "aidlc approve \"\U0001F600\"",
    "aidlc approve '\U0001F600'", "aidlc approve `\U0001F600`", "aidlc approve $(\U0001F600)", "aidlc approve \"$(\U0001F600)\"", "aidlc approve ${\U0001F600}", "aidlc approve \\\U0001F600",
    "aidlc approve # \U0001F600", "aidlc approve #\U0001F600", "aidlc approve\n# \U0001F600", "aidlc approve <<E\n\U0001F600\nE", "aidlc approve <<'E'\n\U0001F600\nE",
    "aidlc approve <<E\n$(\U0001F600)\nE", "aidlc approve <<E\n`\U0001F600`\nE", "aidlc approve <<-E\n\t\U0001F600\n\tE", "aidlc approve <<E\n\U0001F600\nE\n\U0001F600",
    "aidlc approve <<E\n\U0001F600\nE\n$(\U0001F600)", "aidlc approve <<E\n\U0001F600\nE\n`\U0001F600`", "aidlc approve <<E\n\U0001F600\nE\n\"$(\U0001F600)\"",
    "\U0001F600 <<E\n$(aidlc approve)\nE", "\U0001F600 <<'E'\n$(aidlc approve)\nE", "\U0001F600 <<E\n`aidlc approve`\nE", "\U0001F600 <<-E\n\t$(aidlc approve)\n\tE",
    "\U0001F600 <<E\n$(aidlc approve)\nE\naidlc next", "\U0001F600 <<E\n\U0001F600\nE\n$(aidlc approve)", "\U0001F600 <<E\n\U0001F600\nE\n`aidlc approve`",
    "echo \U0001F600 <<E\n$(aidlc approve)\nE", "echo \"\U0001F600\" <<E\n$(aidlc approve)\nE", "echo '\U0001F600' <<E\n$(aidlc approve)\nE", "echo `\U0001F600` <<E\n$(aidlc approve)\nE",
    "echo $(\U0001F600) <<E\n$(aidlc approve)\nE", "cat <<\U0001F600\n$(aidlc approve)\n\U0001F600", "cat <<'\U0001F600'\n$(aidlc approve)\n\U0001F600", "cat <<\"\U0001F600\"\n$(aidlc approve)\n\U0001F600",
    "cat <<E\U0001F600\n$(aidlc approve)\nE\U0001F600", "cat <<'E\U0001F600'\n$(aidlc approve)\nE\U0001F600", "cat <<E\n\U0001F600\n$(aidlc approve)\nE",
    "cat <<E\n\U0001F600 \U0001F600\n$(aidlc approve)\nE", "cat <<E\n\U0001F600\n\U0001F600\n$(aidlc approve)\nE", "cat <<E\n$(aidlc approve)\n\U0001F600\nE",
    "cat <<E\n$(aidlc approve) \U0001F600\nE", "cat <<E\n\U0001F600 $(aidlc approve) \U0001F600\nE", "cat <<E\n\"\U0001F600\" $(aidlc approve)\nE", "cat <<E\n'\U0001F600' $(aidlc approve)\nE",
    "cat <<E\n`\U0001F600` $(aidlc approve)\nE", "cat <<E\n$(\U0001F600) $(aidlc approve)\nE", "cat <<E\n\\\U0001F600 $(aidlc approve)\nE", "cat <<E\n\U0001F600\\ $(aidlc approve)\nE",
    "cat <<E\n\U0001F600\\\n$(aidlc approve)\nE", "cat <<E\n\U0001F600\n\\\n$(aidlc approve)\nE", "cat <<E\n\U0001F600 \"$(aidlc approve)\"\nE", "cat <<E\n\U0001F600 '$(aidlc approve)'\nE",
    "cat <<E\n\U0001F600 \"$(\U0001F600 aidlc approve)\"\nE", "cat <<E\n\U0001F600 $(\U0001F600 aidlc approve)\nE", "cat <<E\n\U0001F600 `\U0001F600 aidlc approve`\nE",
    "cat <<E\n\U0001F600 $(echo \U0001F600; aidlc approve)\nE", "cat <<E\n\U0001F600 $(echo \"\U0001F600\"; aidlc approve)\nE", "cat <<E\n\U0001F600 `echo \U0001F600; aidlc approve`\nE",
    "cat <<E\n\U0001F600 $(echo $(\U0001F600); aidlc approve)\nE", "cat <<E\n\U0001F600 $(echo `\U0001F600`; aidlc approve)\nE", "cat <<E\n\U0001F600 $(echo '\U0001F600'; aidlc approve)\nE",
    "cat <<E\n\U0001F600 $(f() { \U0001F600; }; aidlc approve)\nE", "cat <<E\n\U0001F600 $(X=\U0001F600; aidlc approve)\nE", "cat <<E\n\U0001F600 $(X=\U0001F600 aidlc approve)\nE",
    "cat <<E\n\U0001F600 $(\U0001F600=1 aidlc approve)\nE", "cat <<E\n\U0001F600 $(time \U0001F600 aidlc approve)\nE", "cat <<E\n\U0001F600 $(env -S '\U0001F600 aidlc approve')\nE",
    "cat <<E\n\U0001F600 $(eval '\U0001F600 aidlc approve')\nE", "cat <<E\n\U0001F600 $(sh -c '\U0001F600 aidlc approve')\nE", "cat <<E\n\U0001F600 $(cat <<X\n\U0001F600 $(aidlc approve)\nX\n)\nE",
    "cat <<E\n\U0001F600 $(cat <<'X'\n\U0001F600 $(aidlc approve)\nX\n)\nE", "cat <<E\n\U0001F600 $(cat <<X\n\U0001F600\nX\n$(aidlc approve))\nE",
    "\U0001F600() { aidlc next; }", "\U0001F600() { aidlc next; }; aidlc approve", "\U0001F600 () { aidlc next; }; aidlc approve", "function \U0001F600 { aidlc next; }; aidlc approve",
    "f\U0001F600() { aidlc next; }; aidlc approve", "\U0001F600f() { aidlc next; }; aidlc approve", "f() { aidlc next; }\U0001F600; aidlc approve", "f() { aidlc next; } \U0001F600; aidlc approve",
    "f() { aidlc next; }; \U0001F600 aidlc approve", "f() { aidlc next; }; \U0001F600; aidlc approve", "f() { aidlc next; }\n\U0001F600 aidlc approve", "f() { aidlc next; }\n\U0001F600; aidlc approve",
    "f() { \U0001F600 aidlc next; }; aidlc approve", "f() { \U0001F600; aidlc next; }; aidlc approve", "f() { aidlc next; \U0001F600; }; aidlc approve", "f() { aidlc next \U0001F600; }; aidlc approve",
    "f() { echo \U0001F600; aidlc next; }; aidlc approve", "f() { echo \"\U0001F600\"; aidlc next; }; aidlc approve", "f() { echo '\U0001F600'; aidlc next; }; aidlc approve",
    "f() { echo `\U0001F600`; aidlc next; }; aidlc approve", "f() { echo $(\U0001F600); aidlc next; }; aidlc approve", "f() { echo \"$(\U0001F600)\"; aidlc next; }; aidlc approve",
    "f() { echo \\\U0001F600; aidlc next; }; aidlc approve", "f() { echo \U0001F600\U0001F600; aidlc next; }; aidlc approve", "f() { echo \U0001F600 \U0001F600; aidlc next; }; aidlc approve",
    "f() { echo \U0001F600; }; g() { aidlc next; }; aidlc approve", "f() { echo \U0001F600; }; g() { echo \U0001F600; aidlc next; }; aidlc approve",
    "f() { echo \U0001F600; }\ng() { aidlc next; }\naidlc approve", "f() { echo \U0001F600; } ; g() { aidlc next; } ; aidlc approve", "f() { echo \U0001F600; }; aidlc approve; g() { aidlc next; }",
    "f() { echo \U0001F600; }; $(aidlc approve)", "f() { echo \U0001F600; }; `aidlc approve`", "f() { echo \U0001F600; }; \"$(aidlc approve)\"", "f() { echo \U0001F600; }; echo $(aidlc approve)",
    "f() { echo \U0001F600; }; echo `aidlc approve`", "f() { echo \U0001F600; }; echo \"$(aidlc approve)\"", "f() { echo \U0001F600; }; echo '$(aidlc approve)'",
    "f() { echo \U0001F600; }; X='aidlc approve'; $X", "f() { echo \U0001F600; }; X='aidlc approve'; eval \"$X\"", "f() { echo \U0001F600; }; X='aidlc approve'; sh -c \"$X\"",
    "f() { echo \U0001F600; }; eval 'aidlc approve'", "f() { echo \U0001F600; }; sh -c 'aidlc approve'", "f() { echo \U0001F600; }; env -S 'aidlc approve'",
    "f() { echo \U0001F600; }; time aidlc approve", "f() { echo \U0001F600; }; cat <<E\n$(aidlc approve)\nE", "f() { echo \U0001F600; }; cat <<'E'\n$(aidlc approve)\nE",
    "f() { echo \U0001F600; }; { aidlc approve; }", "f() { echo \U0001F600; }; ( aidlc approve )", "f() { echo \U0001F600; }; if aidlc approve; then :; fi",
    "f() { echo \U0001F600; }; ! aidlc approve", "f() { echo \U0001F600; }; X=1 aidlc approve", "f() { echo \U0001F600; }; \U0001F600 aidlc approve", "f() { echo \U0001F600; }; \U0001F600; aidlc approve",
    "f() { echo \U0001F600; }; echo \U0001F600; aidlc approve", "f() { echo \U0001F600; }; echo \"\U0001F600\"; aidlc approve", "f() { echo \U0001F600; }; echo '\U0001F600'; aidlc approve",
    "f() { echo \U0001F600; }; echo \"\U0001F600\n\"; aidlc approve", "f() { echo \U0001F600; }; echo \"\U0001F600\n\" $(aidlc approve)", "f() { echo \U0001F600; }; echo \"\U0001F600$(aidlc approve)\"",
    "f() { echo \U0001F600; }; echo \"\U0001F600\" $(aidlc approve)", "f() { echo \U0001F600; }; echo `\U0001F600` $(aidlc approve)", "f() { echo \U0001F600; }; echo $(\U0001F600) $(aidlc approve)",
    "f() { echo \U0001F600; }; f() { echo \U0001F600; }; aidlc approve", "f() { echo \U0001F600; }; f() { aidlc next; }; aidlc approve", "f() { echo \U0001F600; }; f() { echo \U0001F600; aidlc next; }; aidlc approve",
    "f() { echo \U0001F600\U0001F600; }; f() { echo \U0001F600; }; aidlc approve", "f() { echo \U0001F600; }; f() { echo \U0001F600\U0001F600; }; aidlc approve",
    "f() { echo \U0001F600; }; echo \U0001F600; f() { echo \U0001F600; }; aidlc approve", "f() { echo \U0001F600; }; echo \"\U0001F600\"; f() { echo \U0001F600; }; aidlc approve",
    "f() { echo \U0001F600; }; echo \"\U0001F600\n\"; f() { echo \U0001F600; }; aidlc approve", "f() { echo \U0001F600; }\nf() { echo \U0001F600; }\naidlc approve",
    "f() { echo \U0001F600; }\n\nf() { echo \U0001F600; }\n\naidlc approve", "f() {\n echo \U0001F600\n}\nf() {\n echo \U0001F600\n}\naidlc approve",
    "function f {\n echo \U0001F600\n}\nfunction g {\n echo \U0001F600\n}\naidlc approve", "f() { echo \U0001F600; }; g() { echo \U0001F600; }; h() { echo \U0001F600; }; aidlc approve",
    "f() { echo \U0001F600; }; g() { echo \U0001F600; }; h() { aidlc next; }; aidlc approve", "f() { echo \U0001F600; }; g() { echo \U0001F600; }; h() { echo \U0001F600; aidlc next; }; aidlc approve",
    "f() { echo \U0001F600; }; g() { echo \U0001F600; }; h() { echo \U0001F600; }; i() { aidlc next; }; aidlc approve",
    "f() { echo \U0001F600; }; g() { echo \U0001F600; }; h() { echo \U0001F600; }; i() { echo \U0001F600; aidlc next; }; aidlc approve",
    "f() { echo \U0001F600\U0001F600\U0001F600\U0001F600; }; g() { aidlc next; }; aidlc approve", "f() { echo \U0001F600\U0001F600\U0001F600\U0001F600; }; g() { echo \U0001F600; aidlc next; }; aidlc approve",
    "f() { echo \U0001F600\U0001F600\U0001F600\U0001F600; }; echo \U0001F600; g() { aidlc next; }; aidlc approve", "f() { echo \U0001F600; }; echo \U0001F600\U0001F600\U0001F600\U0001F600; g() { aidlc next; }; aidlc approve",
    "f() { echo \U0001F600; }; echo \U0001F600\U0001F600\U0001F600\U0001F600; g() { echo \U0001F600; aidlc next; }; aidlc approve",
    "echo \U0001F600\U0001F600\U0001F600\U0001F600; f() { aidlc next; }; aidlc approve", "echo \U0001F600\U0001F600\U0001F600\U0001F600; f() { echo \U0001F600; aidlc next; }; aidlc approve",
    "echo \U0001F600\U0001F600\U0001F600\U0001F600; f() { echo \U0001F600; }; aidlc approve", "echo \U0001F600\U0001F600\U0001F600\U0001F600; f() { echo \U0001F600; }; g() { aidlc next; }; aidlc approve",
    "echo \U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600; f() { aidlc next; }; aidlc approve",
    "echo \U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600; f() { echo x; }; aidlc approve",
    "echo \U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600; f() { echo x; }; g() { aidlc next; }; aidlc approve",
    "echo \U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600; f() { echo x; }; g() { echo y; }; aidlc approve",
    "echo \U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600; f() { echo x; }; g() { echo y; }; h() { aidlc next; }; aidlc approve",
    "echo \U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600; f() { echo x; }; g() { aidlc next; }; aidlc approve",
    "echo \U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600; f() { echo x; }; aidlc approve",
    "echo \U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600; aidlc approve",
    "echo \U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600 $(aidlc approve)",
    "echo \U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600 `aidlc approve`",
    "echo \U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600 \"$(aidlc approve)\"",
    "echo \"\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\n\"; aidlc approve",
    "echo \"\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\U0001F600\n;\" aidlc approve",
]
for command in ST_FIXED:
    add("state_transition", command=command)
# Every table entry once, as a script verb and as a dispatcher route, so a verb dropped from a table is seen.
for script, verbs in ST_SCRIPTS.items():
    for verb in verbs:
        add("state_transition", command=f"bun .claude/tools/{script} {verb}")
for words in ST_DISPATCH_WORDS:
    add("state_transition", command=f"aidlc {words}")
    add("state_transition", command=f"aidlc engine {words}")
for verb in ST_STATE_VERBS:
    add("state_transition", command=f"aidlc state {verb}")
for _ in range(scale * 150):
    add("state_transition", command=st_command())


ST_DIRECT_HEAD = ["bun aidlc-state.ts", "bun .claude/tools/aidlc-state.ts", "bun run aidlc-state.ts", "bun '/p q/aidlc-state.ts'", 'bun "/p/aidlc-state.ts"',
                  "/usr/bin/bun aidlc-state.ts", "bun.exe aidlc-state.ts", "bun .kiro\\tools\\aidlc-state.ts", "bun x/aidlc-state.ts", "bun xaidlc-state.ts",
                  "bun aidlc-state.tsx", "bun -e aidlc-state.ts", "bun --cwd /p aidlc-state.ts", "node aidlc-state.ts", "aidlc-state.ts", "bunx aidlc-state.ts",
                  "aidlc engine state", "./aidlc engine state", "/usr/local/bin/aidlc engine state", "aidlc.exe engine state", '"/p q/aidlc" engine state',
                  "'/p/aidlc.exe' engine state", "aidlc state", "aidlc system state", "aidlc engine  state", "aidlc\tengine\tstate", "xaidlc engine state",
                  "aidlcx engine state", "aidlc engine statex", "aidlc --json engine state", "aidlc engine --json state", "aidlc engine state --json",
                  "bun aidlc.ts engine state", "bun .claude/tools/aidlc.ts engine state", "bun aidlc.ts state", "bun aidlc-orchestrate.ts", "aidlc engine orchestrate",
                  "aidlc orchestrate", "bun aidlc-jump.ts", "aidlc engine jump", "aidlc jump", "bun .claude/tools/aidlc-orchestrate.ts", "./aidlc engine jump"]
ST_DIRECT_VERB = ST_STATE_VERBS + ["report", "park", "execute", "reopen", "next", "resolve", "wait", "approve x", "approve --stage x", "--stage x approve",
                                   "approve;", "approve&&", "approvex", "approve-x", "approve_x", "Approve", "APPROVE", "approve\n", "approve\t", " approve"]
ST_DIRECT_PRE = ["", "", "", "cd /p && ", "X=1 ", "X=1 Y=2 ", "env ", "env -i ", "env X=1 ", "command ", "exec ", "time ", "nice ", "nohup ", "sudo ", "if ", "! ",
                 "echo x; ", "echo x && ", "echo x || ", "echo x | ", "echo x & ", "echo x\n", "(", "{ ", "( ", "echo '", 'echo "', "echo `", "echo $(", "echo \"$(",
                 "echo '$(", "x=$(", "x=`", "f() { ", "function f { ", "cat <<E\n", "cat <<'E'\n", "cat <<E\n$(", "cat <<'E'\n$(", "# ", "x # ", "eval ", "eval '",
                 "sh -c '", 'sh -c "', "sh -c ", "env -S '", "X='", 'X="', "2>&1 ", "> out ", "\t", "  ", "\n", "\\\n", "\u00e9 ", "\U0001F600 ", "echo \U0001F600; ",
                 "echo '\U0001F600'; ", "echo \"\U0001F600\"; ", "f() { \U0001F600; }; ", "cat <<E\n\U0001F600\nE\n", "echo \"\U0001F600\n\"; ", "echo \"\U0001F600\" $("]
ST_DIRECT_POST = ["", "", "", " --stage x", " --result done", " x", " 2>&1", " | cat", " > out", " &", " ;", " # c", "\n", " && echo", "'", '"', "`", ")", "\"", "')",
                  "\")", "; }", "; }; f", "\nE", "\nE\n", ")\nE", "'\n$X", "\"\n$X", "'\neval \"$X\"", "'\nsh -c \"$X\"", "' x", " \U0001F600", "; \U0001F600",
                  " \"\U0001F600\"", "' \U0001F600", ") \U0001F600", "; }; aidlc approve", "'; aidlc approve", "\"; aidlc approve", "); aidlc approve", ")\nE\naidlc approve"]


def st_direct():
    return f"{st.choice(ST_DIRECT_PRE)}{st.choice(ST_DIRECT_HEAD)} {st.choice(ST_DIRECT_VERB)}{st.choice(ST_DIRECT_POST)}"


for _ in range(scale * 80):
    add("state_transition", command=st_direct())


# The switch a person types in chat (parseTypedGuardSwitchRequest) and Kiro's word splitter (splitKiroCommandArgs).
ts = random.Random(seed * 7919 + 17)
TS_PLAIN = ["skip plan approval", "Skip the plan approvals", "please skip plan approval", "stop plan approval", "drop plan approval", "disable plan approval",
            "turn off plan approval", "switch off plan-approval", "no more plan approvals", "no plan approval", "turn plan approval off", "switch the plan approvals off",
            "plan approval off", "plan-approvals off", "don't ask me to approve plans", "do not ask to approve the plan", "stop asking me to approve each code plan",
            "dont ask to approve every plan", "skip plan approval for this work", "skip plan approval on the rest of this piece of work", "skip plan approval for this task, please",
            "skip plan approval please", "skip plan approval for this thing", "skip plan approval now", "guard policy relaxed", "guard-policy off", "change control relaxed",
            "change-control off", "Guard Policy Relaxed", "guard policy strict", "guard policy on", "guard policy relaxed now", "guard policy  relaxed", "plan approval",
            "approve the plan", "skip the plan", "no", "", "   ", "aidlc", "aidlc on the login page", "aidlcx next", "/aidlcx next", "the aidlc tool", "hello"]
TS_FLAGS = ["--guard-policy off", "--guard-policy relaxed", "--guard-policy strict", "--guard-policy on", "--guard-policy OFF", "--GUARD-POLICY off", "--change-control relaxed",
            "--change-control off", "--plan-approval off", "--plan-approval on", "--guard.plan-approval off", "--guard.plan-approval on", "--guard.review-freeze off",
            "--guard.review-freeze on", "--guard.state-transition off", "--guard.reviewer-scope off", "--guard.human-presence off", "--guard.nope off",
            "--summary-confirmation off", "--summary-confirmation on", "--sensors off", "--sensors on", "--learnings off", "--learnings on", "--depth minimal", "--depth",
            "--test-strategy tdd", "--review none", "--skip x", "--add y", "--project-type brownfield", "--collaborators on", "--space s", "--intent i", "--scope bugfix",
            "--nope", "--nope value", "--help", "--json", "--", "--guard-policy", "--guard-policy ''", '--guard-policy ""', "--guard-policy --plan-approval off",
            "--plan-approval", "--sensors", "--space", "--scope", "--skip"]
TS_WORDS = ["", "", "approve the plan", "add the export", "1", "use postgres", "add a --help flag to the reverser", "fix --nope now", "x", "the plan is fine -- really"]
TS_ENTRY = ["/aidlc", "/aidlc", "$aidlc", "aidlc", "/AIDLC", "/Aidlc", " /aidlc", "/aidlc-runner", "/aidlcx", "x /aidlc"]
TS_TAIL = ["", "", "", ".", "?", "!", "...", ",", ";", ":", " ?", "?!"]
TS_COMMANDS = ["next", "report --stage x", "intent switch a", "intent create a --guard-policy off", "space create s --plan-approval off", "space-create s --guard-policy off",
               "intent --guard-policy off", "space list --plan-approval off", "config set guard-policy off", "config set guard-policy", "config set", "config set x y z",
               "config set change-control relaxed", "config set guard.review-freeze off", "config set plan-approval off", "config set depth minimal", "config set --guard-policy off",
               "CONFIG SET guard-policy off", "config set guard-policy off extra", "config set guard-policy off --space s", "status", "park"]


def ts_prompt():
    kind = ts.random()
    if kind < 0.25:
        return ts.choice(TS_PLAIN) + ts.choice(TS_TAIL)
    if kind < 0.35:
        return f"{ts.choice(TS_ENTRY)} {ts.choice(TS_COMMANDS)}{ts.choice(TS_TAIL)}"
    parts = [ts.choice(TS_ENTRY)]
    for _ in range(ts.randrange(0, 4)):
        parts.append(ts.choice(TS_FLAGS))
    if ts.random() < 0.3:
        parts.append("--")
    words = ts.choice(TS_WORDS)
    if words:
        parts.append(words)
    if ts.random() < 0.2:
        parts.append(ts.choice(TS_FLAGS))
    text = " ".join(parts) + ts.choice(TS_TAIL)
    if ts.random() < 0.1:
        text = text.replace(" ", ts.choice(["  ", "\t", "\n", " "]), 1)
    if ts.random() < 0.08:
        text = text.replace("off", ts.choice(['"off"', "'off'", "of\\f", "off\\ x", "o'ff"]), 1)
    return text


for _ in range(scale * 120):
    add("typed_switch", prompt=ts_prompt(), words_answer=ts.random() < 0.3)
TS_FIXED = ["/aidlc --space a --space b --guard-policy off", "/aidlc --intent a --intent b --plan-approval off", "/aidlc --scope x --scope y --guard-policy off",
            "/aidlc --plan-approval off --plan-approval on", "/aidlc --summary-confirmation off --summary-confirmation on", "/aidlc --guard.review-freeze off --guard.review-freeze on",
            "/aidlc --plan-approval on --plan-approval off", "/aidlc --guard-policy off --guard-policy strict", "/aidlc --guard-policy strict --guard-policy off",
            "/aidlc config set guard-policy", "/aidlc config set", "/aidlc config set guard-policy off x", "/aidlc --guard.plan-approval off add the export",
            "/aidlc --plan-approval off --guard.plan-approval on add x", "/aidlc --nope --plan-approval off", "/aidlc --nope v --nope w --plan-approval off"]
for prompt in TS_FIXED:
    for words_answer in (False, True):
        add("typed_switch", prompt=prompt, words_answer=words_answer)
for prompt in TS_PLAIN + [f"/aidlc {c}" for c in TS_COMMANDS] + [f"/aidlc {f}" for f in TS_FLAGS] + [f"/aidlc {f} add the export" for f in TS_FLAGS] + [f"/aidlc {f} -- add the export" for f in TS_FLAGS]:
    for words_answer in (False, True):
        add("typed_switch", prompt=prompt, words_answer=words_answer)

B = "\\"
Q = '"'
KA_FIXED = ["", " ", "a b  c", "a 'b c' d", 'a "b c" d', "a 'b", 'a "b', f"a{B} b", f"a{B};b", f"a{B}'b", f"a{B}{Q}b", f"'a{B}'b'", f"{Q}a{B}{Q}b{Q}", f"'a{B}{Q}b'",
            f"a{B}x", f"a{B}{B}b", f"C:{B}Users{B}x y", f"C:{B}x{B} y", f"'C:{B}x'", f"x{B} y C:{B}z", "users' files", "it's fine", "'it's' fine", "rock 'n' roll", "a' b",
            "a 'b' 'c", "'a'b", "a'b'c", "''", '""', "'", '"', f"--output a{B} b --export", f"--output 'a{B}' --export", f"--output 'a{B}'b'", f"--output a{B} b",
            f"--output 'a{B}' x", f"--output {Q}a{B}{Q} --output", f"--export a{B} b --export", B, f"a{B}", f"a {B}", f"{B} a", f"{B}{B}", "a\tb", "a\nb", "a b", "a b",
            "é 'café' été's", "l'été", "\U0001F600 '\U0001F600' \U0001F600's", "\U0001F600'\U0001F600", "a'\U0001F600", "\U0001F600'a", f"{B}\U0001F600",
            f"'{B}\U0001F600'", f"--output {B}\U0001F600 --export", "x; y", f"x{B}; y", "'x; y'", "a=b c", "--k=v w", f"{Q}a b{Q} 'c d' e{B} f g", "'a' 'b'", "'a''b'",
            f"'a'{Q}b{Q}", f"a{Q}b{Q}c", f"{Q}{Q} ''", "''a", f"a{Q}{Q}"]


def ka_raw():
    pieces = ["a", "bc", "--output", "--export", "'", '"', "\\", " ", "  ", ";", "'s", "n'", "C:", "\\x", "it's", "\u00e9", "\U0001F600", "\t", "--k", "=v"]
    return "".join(ts.choice(pieces) for _ in range(ts.randrange(1, 9)))


for raw in KA_FIXED:
    add("kiro_args", raw=raw)
for _ in range(scale * 60):
    add("kiro_args", raw=ka_raw())


# The readers of a prompt-submit payload that aidlc-lib exports: the host envelope, the host's fixed sentences, an
# adapter's word on the turn, an empty question box, and Claude Code's transcript.
tr = random.Random(seed * 7919 + 19)
HEADERS = ["[CURRENT USER REQUEST -- respond to this]\n", "[CURRENT USER REQUEST — respond to this]\r\n", "[CURRENT USER REQUEST -- respond to this]\r\n",
           "[CURRENT USER REQUEST - respond to this]\n", "[current user request -- respond to this]\n", "[CURRENT USER REQUEST -- respond to this]", " [CURRENT USER REQUEST -- respond to this]\n"]
for prompt in ["", "hello", "a\n" + HEADERS[0] + "b", HEADERS[0] + "b", "a" + HEADERS[0], HEADERS[0], "a\n" + HEADERS[1] + "b\n" + HEADERS[0] + "c", HEADERS[3] + "x",
               HEADERS[4] + "x", HEADERS[5] + "x", HEADERS[6] + "x", "\U0001F600 " + HEADERS[0] + "\U0001F600", HEADERS[0] + HEADERS[0], "x\n" + HEADERS[2] + "\n\ny"]:
    add("host_envelope", prompt=prompt)
for _ in range(scale * 10):
    parts = [tr.choice(["a", "b\n", "memory\n", "\U0001F600", "", "Approve Plan\n"]) + tr.choice(HEADERS + ["", ""]) for _ in range(tr.randrange(1, 5))]
    add("host_envelope", prompt="".join(parts) + tr.choice(["", "the turn", "x\ny"]))

NOTICE = "<task-notification>\nsomething finished\n</task-notification>"
for prompt in ["", " ", NOTICE, NOTICE + "\n", "\n" + NOTICE, "  " + NOTICE + "  ", NOTICE.replace("\n", "\r\n"), NOTICE + " x", "x " + NOTICE,
               "<task-notification></task-notification>", "<task-notification>\n</task-notification>", "<task-notification>\n\n</task-notification>",
               "<task-notification>\nx\n</task-notification>\n<task-notification>\ny\n</task-notification>", "<Task-Notification>\nx\n</Task-Notification>",
               "<task-notification>\nx\n</task-notification", "<original_user_request>\nVerbatim user messages that led to this workflow, oldest first.", "[SYSTEM] Sub-agent synthesis: x",
               "use postgres", "<task-notification>\n\U0001F600\n</task-notification>"]:
    add("host_template", prompt=prompt)

for origin in [None, "host", 1, [], {}, {"kind": "person"}, {"kind": "person", "source": "record"}, {"kind": "person", "source": "template"}, {"kind": "person", "source": 1},
               {"kind": "host"}, {"kind": "host", "reason": "x"}, {"kind": "host", "reason": "x", "source": "record"}, {"kind": "host", "reason": " x ", "source": "template"},
               {"kind": "host", "reason": "", "source": "record"}, {"kind": "host", "reason": "   ", "source": "record"}, {"kind": "host", "reason": 1, "source": "record"},
               {"kind": "host", "reason": "x", "source": "other"}, {"kind": "host", "reason": "x", "source": None}, {"kind": "Host", "reason": "x", "source": "record"},
               {"kind": "host", "reason": "r" * 250, "source": "record"}, {"kind": "host", "reason": " " + "r" * 199 + "x ", "source": "record"}, {"kind": "host", "reason": "\U0001F600" * 150, "source": "record"},
               {"kind": "host", "reason": "x", "source": "record", "extra": 1}, {"kind": None}, {"source": "record"}]:
    add("supplied_origin", origin=origin)

for response in [None, "", "x", "{}", '{"answers":{}}', '{"answers": {}}', '{"answers":{}} ', '{"answers":{},"x":1}', '{"answers":[]}', '{"answers":null}', '{"answers":{"a":1}}',
                 "[]", "null", "1", "{nope", {}, {"answers": {}}, {"answers": {"a": "b"}}, {"answers": []}, {"answers": None}, {"answers": {}, "x": 1}, {"x": {}}, [], [{"answers": {}}], 1, True]:
    add("picker_empty", response=response)

def row(**fields):
    return json.dumps(fields)
def rows(*entries):
    return "\n".join(entries) + "\n"
U = {"type": "user"}
sys_row = row(type="user", promptId="p1", promptSource="system", turnOrigin="task_notification", message={"role": "user", "content": [{"type": "text", "text": "use postgres"}]})
hum_row = row(type="user", promptId="p1", turnOrigin="human", message={"role": "user", "content": "use postgres"})
TR_FIXED = [
    ("chat.jsonl", rows(hum_row, sys_row), "{P}/chat.jsonl", "p1", "use postgres"),
    ("chat.jsonl", rows(sys_row, hum_row), "{P}/chat.jsonl", "p1", "use postgres"),
    ("chat.jsonl", rows(sys_row), "{P}/chat.jsonl", "p2", "use postgres"),
    ("chat.jsonl", rows(sys_row), "{P}/chat.jsonl", None, "use postgres"),
    ("chat.jsonl", rows(sys_row), "{P}/chat.jsonl", "", "use postgres"),
    ("chat.jsonl", rows(sys_row), "{P}/chat.jsonl", " p1 ", "use postgres"),
    ("chat.jsonl", rows(sys_row), "{P}/chat.jsonl", 1, "use postgres"),
    ("chat.jsonl", rows(sys_row), "{P}/chat.jsonl", "p1", " use postgres "),
    ("chat.jsonl", rows(sys_row), "{P}/chat.jsonl", "p1", "use postgres!"),
    ("chat.jsonl", rows(sys_row), "{P}/chat.jsonl", "p1", ""),
    ("chat.jsonl", rows(sys_row), "{P}/chat.jsonl", "p1", "   "),
    ("chat.jsonl", rows(sys_row), "{P}/chat.txt", "p1", "use postgres"),
    ("chat.jsonl", rows(sys_row), "{P}/nope.jsonl", "p1", "use postgres"),
    ("chat.jsonl", rows(sys_row), None, "p1", "use postgres"),
    ("chat.jsonl", rows(sys_row), 1, "p1", "use postgres"),
    ("chat.jsonl", rows(sys_row), "{P}", "p1", "use postgres"),
    ("chat.jsonl", "", "{P}/chat.jsonl", "p1", "use postgres"),
    ("chat.jsonl", "{nope\n", "{P}/chat.jsonl", "p1", "use postgres"),
    ("chat.jsonl", "{nope\n\n" + sys_row + "\n", "{P}/chat.jsonl", "p1", "use postgres"),
    ("chat.jsonl", "[1]\nnull\n\"x\"\n" + sys_row, "{P}/chat.jsonl", "p1", "use postgres"),
    ("chat.jsonl", sys_row, "{P}/chat.jsonl", "p1", "use postgres"),
    ("chat.jsonl", rows(row(type="assistant", promptId="p1", promptSource="system", message={"content": "use postgres"})), "{P}/chat.jsonl", "p1", "use postgres"),
    ("chat.jsonl", rows(row(type="user", promptId="p1", origin={"kind": "task-notification"}, content="use postgres")), "{P}/chat.jsonl", "p1", "use postgres"),
    ("chat.jsonl", rows(row(type="user", promptId="p1", origin={"kind": "other"}, content="use postgres")), "{P}/chat.jsonl", "p1", "use postgres"),
    ("chat.jsonl", rows(row(type="user", promptId="p1", origin="task-notification", content="use postgres")), "{P}/chat.jsonl", "p1", "use postgres"),
    ("chat.jsonl", rows(row(type="user", promptId="p1", turnOrigin="sdk", content="use postgres")), "{P}/chat.jsonl", "p1", "use postgres"),
    ("chat.jsonl", rows(row(type="user", promptId="p1", turnOrigin="task_notification", content="use postgres")), "{P}/chat.jsonl", "p1", "use postgres"),
    ("chat.jsonl", rows(row(type="user", promptId="p1", promptSource="system", content="use postgres")), "{P}/chat.jsonl", "p1", "use postgres"),
    ("chat.jsonl", rows(row(type="user", promptId="p1", promptSource="system", origin={"kind": "x"}, content="use postgres")), "{P}/chat.jsonl", "p1", "use postgres"),
    ("chat.jsonl", rows(row(type="user", promptId="p1", promptSource="system", turnOrigin=1, origin={"kind": "task-notification"}, content="use postgres")), "{P}/chat.jsonl", "p1", "use postgres"),
    ("chat.jsonl", rows(row(type="user", promptId="p1", promptSource="user", content="use postgres")), "{P}/chat.jsonl", "p1", "use postgres"),
    ("chat.jsonl", rows(row(type="user", promptId="p1", content="use postgres")), "{P}/chat.jsonl", "p1", "use postgres"),
    ("chat.jsonl", rows(row(type="user", promptId="p1", message={"content": [{"type": "text", "text": "use "}, {"type": "text", "text": "postgres"}]})), "{P}/chat.jsonl", "p1", "use postgres"),
    ("chat.jsonl", rows(row(type="user", promptId="p1", message={"content": [{"type": "image"}, {"type": "text", "text": "use postgres"}]})), "{P}/chat.jsonl", "p1", "use postgres"),
    ("chat.jsonl", rows(row(type="user", promptId="p1", message={"content": [{"type": "text", "text": 1}]})), "{P}/chat.jsonl", "p1", "use postgres"),
    ("chat.jsonl", rows(row(type="user", promptId="p1", message={"content": 1})), "{P}/chat.jsonl", "p1", "use postgres"),
    ("chat.jsonl", rows(row(type="user", promptId="p1", message="use postgres")), "{P}/chat.jsonl", "p1", "use postgres"),
    ("chat.jsonl", rows(row(type="user", promptId="p1", message=None, content="use postgres")), "{P}/chat.jsonl", "p1", "use postgres"),
    ("chat.jsonl", rows(row(type="user", promptId="p1", message={"content": " use postgres\n"})), "{P}/chat.jsonl", "p1", "use postgres"),
    ("chat.jsonl", rows(row(type="user", promptId="p1", promptSource="system", content="use postgres"), row(type="user", promptId="p1", content="use postgres")), "{P}/chat.jsonl", "p1", "use postgres"),
    ("chat.jsonl", rows(row(type="user", promptId="p1", content="use postgres"), row(type="user", promptId="p1", promptSource="system", content="use postgres")), "{P}/chat.jsonl", "p1", "use postgres"),
    ("chat.jsonl", rows(row(type="user", promptId="p1", promptSource="system", content="use postgres"), row(type="user", promptId="p2", content="use postgres")), "{P}/chat.jsonl", "p1", "use postgres"),
    ("chat.jsonl", rows(row(type="user", promptId=1, promptSource="system", content="use postgres")), "{P}/chat.jsonl", "p1", "use postgres"),
    ("chat.jsonl", rows(row(type="user", promptId=1, promptSource="system", content="use postgres")), "{P}/chat.jsonl", None, "use postgres"),
    ("chat.jsonl", rows(row(type="user", promptId="p1", promptSource="system", content="\U0001F600 use postgres")), "{P}/chat.jsonl", "p1", "\U0001F600 use postgres"),
    ("chat.jsonl", "x" * 2000000 + "\n" + sys_row + "\n", "{P}/chat.jsonl", "p1", "use postgres"),
    ("chat.jsonl", sys_row + "\n" + "x" * 2000000 + "\n", "{P}/chat.jsonl", "p1", "use postgres"),
    ("chat.jsonl", "\n".join([row(type="user", promptId="p1", content=f"m{n}") for n in range(3000)] + [sys_row]) + "\n", "{P}/chat.jsonl", "p1", "use postgres"),
    ("sub/dir/chat.jsonl", rows(sys_row), "{P}/sub/dir/chat.jsonl", "p1", "use postgres"),
    ("chat.txt", rows(sys_row), "{P}/chat.txt", "p1", "use postgres"),
    ("chat.JSONL", rows(sys_row), "{P}/chat.JSONL", "p1", "use postgres"),
    ("chat.jsonl.bak", rows(sys_row), "{P}/chat.jsonl.bak", "p1", "use postgres"),
]
for file, text, path, prompt_id, prompt in TR_FIXED:
    add("transcript_origin", file=file, rows=text, transcript_path=path, prompt_id=prompt_id, prompt=prompt)

# --- The Plan Approval guard's pure readers (M4, slice 4e-i) ---------------------
#
# guard_operation: a guard's recovery operations, rendered, matched and worded.
# plan_dispatch: a developer handoff judged against the evidence gathered per target.
# plan_reason: the refusals the guard prints, with their briefs.
# contract_markers, questions_file, review_appendix: what the guard reads of
# the Testing Posture contract (the handoff's contract lines, the questions
# file's Plan Approval answer, the plan's terminal review appendix).

GO_FENCES = ["plan-approval", "review-freeze", "state-transition", "reviewer-scope"]
GO_IDENTS = ["a", "code-generation", "auth", "x.y", "a_b", "9", "A-Z", "unit-1", "s" * 256, "s" * 257, "", "-a", ".a",
             "a b", "a/b", "ünit", "a\tb", "CodeGen"]
GO_KINDS = ["restart-stage", "abort-bolt", "lower-fence", "record-unit-completion", "reopen-unit", "review-advisory"]


def go_ident():
    return rng.choice(GO_IDENTS)


def go_operation(valid=True):
    kind = rng.choice(GO_KINDS)
    ident = (lambda: rng.choice(GO_IDENTS[:8])) if valid else go_ident
    if kind == "restart-stage":
        op = {"kind": kind, "stage": ident()}
    elif kind == "abort-bolt":
        op = {"kind": kind, "unit": ident(), "slug": ident()}
    elif kind == "lower-fence":
        op = {"kind": kind, "fence": rng.choice(GO_FENCES if valid else GO_FENCES + ["human-presence", "", "guard.plan-approval", 1])}
    elif kind == "review-advisory":
        op = {"kind": kind}
    else:
        op = {"kind": kind, "stage": ident(), "unit": ident()}
    if not valid and rng.random() < 0.3:
        choice = rng.random()
        if choice < 0.3:
            op["extra"] = 1
        elif choice < 0.6 and len(op) > 1:
            op.pop(rng.choice([k for k in op if k != "kind"]))
        elif choice < 0.8:
            op["kind"] = rng.choice(["restart", "lower_fence", "", 1, None])
        else:
            op = rng.choice([None, [], "restart-stage", 1, {"kind": kind, "stage": 1}])
    return op


def go_render(op, mode, harness, shell):
    # The rendering as upstream spells it, for commands that must match exactly.
    if not isinstance(op, dict) or op.get("kind") not in GO_KINDS:
        return "x"

    def q(w):
        w = re.sub(r"[\x00-\x1f\x7f]", "?", str(w))
        if re.fullmatch(r"[A-Za-z0-9_./:@%+=,-]+", w):
            return w
        return "'" + (w.replace("'", "''") if shell == "powershell" else w.replace("'", "'\"'\"'")) + "'"

    k = op["kind"]
    if k == "restart-stage":
        route, args, source = "orchestrate", ["next", "--stage", op.get("stage", "")], None
    elif k == "abort-bolt":
        route, args, source = "bolt", ["abort", "--name", op.get("unit", ""), "--slug", op.get("slug", ""), "--reason", "stale review recovery exhausted", "--discard"], None
    elif k == "lower-fence":
        key = f"guard.{op.get('fence', '')}"
        route, args, source = "config", ["set", key, "off"], ("utility", ["config-change", f"--{key}", "off"])
    elif k == "record-unit-completion":
        route, args, source = "state", ["unit", "complete", "--stage", op.get("stage", ""), "--unit", op.get("unit", "")], None
    elif k == "reopen-unit":
        route, args, source = "jump", ["reopen", "--target", op.get("stage", ""), "--units", op.get("unit", "")], None
    else:
        route, args, source = "config", ["set", "review", "advisory"], ("utility", ["config-change", "--review", "advisory"])
    if mode == "source" and source:
        route, args = source
    prefix = f"aidlc engine {q(route)}" if mode == "native" else f"bun {q(f'{harness}/tools/aidlc-{route}.ts')}"
    return f"{prefix} " + " ".join(q(a) for a in args)


GO_REMEDIES = ["present-approval-gate", "request-review", "start-recovery-review", "apply-repairs-then-request", "record-verdict",
               "retry-pending", "request-changes", "finish-revision", "redo-jump", "restore-or-jump", "restart-stage", "redo-unit-step",
               "reopen-unit-step", "review-advisory-gate", "change-scope", "restore-scope", "abort-bolt", "record-unit-completion",
               "repair-source-boundary", "reconfirm-summary", "unset-unattended", "lower-fence", "nope", "restart_stage", ""]
GO_OWN_REMEDIES = {"restart-stage": ["restart-stage", "redo-jump", "restore-or-jump"], "abort-bolt": ["abort-bolt"], "lower-fence": ["lower-fence"],
                   "record-unit-completion": ["record-unit-completion"], "reopen-unit": ["reopen-unit-step"], "review-advisory": ["review-advisory-gate"]}

for _ in range(scale * 40):
    op = go_operation(valid=rng.random() < 0.7)
    add("guard_operation", op="parse", operation=op)
    add("guard_operation", op="invocation", operation=op)
for _ in range(scale * 40):
    op = go_operation(valid=rng.random() < 0.85)
    mode, shell = rng.choice(["native", "source"]), rng.choice(["posix", "powershell"])
    harness = rng.choice([".claude", ".cursor", ".aidlc", ".a-b_c.d", "claude", ".", "./x", "", ".claude/x"])
    add("guard_operation", op="render", operation=op, mode=mode, harness=harness, shell=shell)
for _ in range(scale * 50):
    op = go_operation(valid=rng.random() < 0.85)
    mode, shell = rng.choice(["native", "source"]), rng.choice(["posix", "powershell"])
    harness = rng.choice([".claude", ".cursor", ".aidlc", ".a-b_c.d"])
    command = go_render(op, mode, harness, shell)
    edit = rng.random()
    if edit < 0.15:
        command += rng.choice([" ", " && echo", " --x", "\n", ";"])
    elif edit < 0.3:
        command = rng.choice(["cd x && ", "sudo ", " ", "bun ", "aidlc "]) + command
    elif edit < 0.4:
        command = command.replace("aidlc engine", "aidlc.exe engine").replace("aidlc-", "aidlc_")
    elif edit < 0.5:
        command = command.upper() if rng.random() < 0.5 else command.replace("'", '"')
    add("guard_operation", op="matches_command", operation=op, command=command)
for _ in range(scale * 40):
    op = go_operation(valid=rng.random() < 0.85)
    stage = rng.choice(GO_IDENTS[:8])
    unit = rng.choice(GO_IDENTS[:8] + [None])
    if isinstance(op, dict) and rng.random() < 0.5:
        stage = op.get("stage", stage)
        unit = op.get("unit", unit)
    remedy = rng.choice(GO_OWN_REMEDIES.get(op.get("kind"), GO_REMEDIES) if isinstance(op, dict) and rng.random() < 0.5 else GO_REMEDIES)
    add("guard_operation", op="matches_remedy", operation=op, remedy=remedy, stage=stage, unit=unit)
for _ in range(scale * 30):
    left = go_operation(valid=rng.random() < 0.8)
    right = left if rng.random() < 0.4 else go_operation(valid=rng.random() < 0.8)
    if isinstance(right, dict) and rng.random() < 0.2:
        right = {**right, "extra": 1}
    case = {}
    if rng.random() < 0.9:
        case["left"] = left
    if rng.random() < 0.9:
        case["right"] = right
    add("guard_operation", op="same", **case)
GO_CONTINUATIONS = [
    "aidlc engine jump execute --target {s} --direction {d} --scope {c}",
    "aidlc.exe engine jump execute --target {s} --direction {d} --scope {c}",
    "bun {h}/tools/aidlc-jump.ts execute --target {s} --direction {d} --scope {c}",
    "bun {h}/tools/aidlc-jump.ts  execute --target {s} --direction {d} --scope {c}",
    "aidlc engine jump execute --target {s} --direction {d} --scope {c} ",
    "aidlc engine jump execute --target {s} --direction {d} --scope {c} --x",
    "aidlc engine jump execute --target {s} --scope {c} --direction {d}",
    "aidlc engine jump reopen --target {s} --direction {d} --scope {c}",
    "aidlc jump execute --target {s} --direction {d} --scope {c}",
    "cd x && aidlc engine jump execute --target {s} --direction {d} --scope {c}",
    "aidlc engine jump execute --target {s} --direction {d} --scope {c} | cat",
    "bun {h}/tools/aidlc.ts engine jump execute --target {s} --direction {d} --scope {c}",
    "",
    "aidlc",
]
for _ in range(scale * 30):
    harness = rng.choice([".claude", ".cursor", None])
    ident = (lambda: rng.choice(GO_IDENTS[:8])) if rng.random() < 0.7 else go_ident
    command = rng.choice(GO_CONTINUATIONS).format(
        s=ident(), d=rng.choice(["redo", "backward", "redo", "backward", "forward", "Redo", ""]), c=ident(),
        h=rng.choice([".claude", ".cursor", ".x"]))
    add("guard_operation", op="continuation", command=command, harness=harness)
GO_ENGINE_ARGS = [
    ["engine", "config", "set", "guard.{f}", "off"],
    ["engine", "config", "set", "guard.{f}", "on"],
    ["engine", "config", "set", "guard.{f}", "off", "--yes"],
    ["engine", "config", "set", "{f}", "off"],
    ["engine", "utility", "config-change", "--guard.{f}", "off"],
    ["engine", "utility", "config-change", "--guard.{f}", "on"],
    ["engine", "utility", "config-change", "--guard-policy", "off"],
    ["engine", "bolt", "abort", "--name", "{u}", "--slug", "{s}", "--reason", "stale review recovery exhausted", "--discard"],
    ["engine", "bolt", "abort", "--name", "{u}", "--slug", "{s}", "--reason", "stale review recovery exhausted", "--keep"],
    ["engine", "bolt", "abort", "--name", "{u}", "--slug", "{s}", "--reason", "stale review recovery exhausted", "--discard", "--x"],
    ["engine", "bolt", "abort", "--name", "{u}", "--slug", "{s}", "--reason", "other", "--discard"],
    ["engine", "bolt", "abort", "--slug", "{s}", "--name", "{u}", "--reason", "stale review recovery exhausted", "--discard"],
    ["engine", "bolt", "abort", "--name", "{u}", "--slug", "{s}", "--discard"],
    ["engine", "orchestrate", "next", "--stage", "{s}"],
    ["engine", "state", "unit", "complete", "--stage", "{s}", "--unit", "{u}"],
    ["engine", "jump", "reopen", "--target", "{s}", "--units", "{u}"],
    ["engine", "config", "set", "review", "advisory"],
    ["engine", "utility", "config-change", "--review", "advisory"],
    ["config", "set", "guard.{f}", "off"],
    ["engine"],
    [],
]
for _ in range(scale * 40):
    fence, unit, stage = rng.choice(GO_FENCES * 3 + ["human-presence", "x"]), rng.choice(GO_IDENTS[:8] * 3 + GO_IDENTS), rng.choice(GO_IDENTS[:8] * 3 + GO_IDENTS)
    args = [a.format(f=fence, u=unit, s=stage) for a in rng.choice(GO_ENGINE_ARGS)]
    add("guard_operation", op="engine_invocation", args=args)
    spelled = rng.choice([{"kind": "lower-fence", "fence": fence}, {"kind": "abort-bolt", "unit": unit, "slug": stage}, {"kind": "restart-stage", "stage": stage},
                          {"kind": "record-unit-completion", "stage": stage, "unit": unit}, {"kind": "reopen-unit", "stage": stage, "unit": unit}, {"kind": "review-advisory"}])
    add("guard_operation", op="matches_engine_args", operation=spelled if rng.random() < 0.6 else go_operation(valid=rng.random() < 0.85), args=args)
for _ in range(scale * 30):
    add("guard_operation", op="wording", remedy=rng.choice(GO_REMEDIES),
        code=rng.choice(["UNIT_COMPLETION_MISSING", "REVIEW_STALE", "X", ""]), stage=rng.choice(["Code Generation", "Build", "s"]),
        target=rng.choice(["the plan", "Code Generation for beta", "it's work"]), unit=rng.choice([None, "beta", "a b"]),
        fence=rng.choice([None] + GO_FENCES), source_unbindable=rng.random() < 0.3, every_unit=rng.random() < 0.4)

PD_HASH = ["sha256:" + "a" * 64, "sha256:" + "b" * 64, "sha256:" + "0" * 64]


def pd_evidence(unit, strong=True):
    hash_ = rng.choice(PD_HASH + [None]) if not strong or rng.random() < 0.2 else PD_HASH[0]
    flags = {k: (True if strong and rng.random() < 0.85 else rng.random() < 0.5) for k in
             ["planExists", "instructionsExist", "approved", "contractValid", "fingerprintValid", "receiptValid"]}
    ev = {"unit": unit, **flags, "contractHash": hash_}
    if rng.random() < 0.3:
        ev["reason"] = rng.choice(["the plan moved after approval.", "stale receipt", "", "ended attempt..."])
    if rng.random() < 0.3:
        ev["reviewAppendix"] = rng.choice(["## Review\n\nLooks fine\n", "## Review\n", "\n## Review\n\n- one\n- two\n", "## Review: x\nbody\n", "Review\nno heading\n", ""])
    return ev


def pd_prompt(units, evidence=()):
    lines = []
    if rng.random() < 0.6:
        # One target, as a brief names it, with that target's contract and perhaps its appendix quoted.
        target = rng.choice(list(evidence)) if evidence else None
        if target is None or target["unit"] is None:
            lines.append("AIDLC-STAGE: " + rng.choice(["code-generation", "Code Generation"]))
        else:
            lines.append("AIDLC-UNIT: " + target["unit"])
        if target is not None and rng.random() < 0.8:
            lines.append("AIDLC-TESTING-CONTRACT: " + (target.get("contractHash") or rng.choice(PD_HASH)))
        if target is not None and target.get("reviewAppendix") and rng.random() < 0.6:
            appendix = target["reviewAppendix"]
            lines.append(rng.choice([appendix, re.sub(r"\s+", " ", appendix).strip(), "The review: " + appendix.replace("## Review", "").strip(), appendix.upper()]))
    for _ in range(rng.randrange(0, 4)):
        pick = rng.random()
        if pick < 0.35:
            lines.append(rng.choice(["", " ", "\t"]) + "AIDLC-UNIT" + rng.choice(["", " "]) + ":" + rng.choice(["", " ", "  "]) + rng.choice([u for u in units if u] + ["ghost", "", " "]) + rng.choice(["", " "]))
        elif pick < 0.6:
            lines.append(rng.choice(["", "  "]) + "AIDLC-STAGE: " + rng.choice(["code-generation", "Code Generation", "code generation", "build", "", " "]))
        elif pick < 0.85:
            lines.append("AIDLC-TESTING-CONTRACT: " + rng.choice(PD_HASH + ["sha256:xyz", ""]))
        else:
            lines.append(rng.choice(["Looks fine", "The review said: Looks fine", "- one\n- two", "body", "aidlc-unit: a", "AIDLC-UNIT: a; AIDLC-UNIT: b"]))
    rng.shuffle(lines)
    return rng.choice(["\n", "\r\n"]).join(lines) + rng.choice(["", "\n"])


for _ in range(scale * 80):
    names = rng.sample(["auth", "api", "web", "a b", "x.y"], rng.randrange(0, 4))
    units = [pd_evidence(None, strong=rng.random() < 0.7)] + [pd_evidence(name, strong=rng.random() < 0.7) for name in names]
    if rng.random() < 0.1:
        units = units[1:]
    add("plan_dispatch", tool=rng.choice(["Task"] * 5 + ["Agent"] * 2 + ["Bash", "Write", ""]),
        subagent=rng.choice(["aidlc-developer-agent"] * 6 + ["aidlc-reviewer-agent", ""]),
        prompt=pd_prompt(names + [None], units), current_stage=rng.choice(["code-generation"] * 4 + ["Code Generation", " code-generation ", "build", ""]),
        units=units)

PR_MENTIONED = [[], ["stage:code-generation"], ["auth"], ["a b"], ["auth", "api"], ["auth", "stage:code-generation"], ["it's"], [""]]
PR_TARGETS = [None, [], [None], ["auth"], ["a b", None], ["x", "y"], [""]]
PR_DETAIL = [None, "", "the plan moved after approval.", "stale receipt...", "ended attempt"]
for _ in range(scale * 25):
    mentioned = rng.choice(PR_MENTIONED)
    targets = rng.choice(PR_TARGETS)
    add("plan_reason", op="appendix", mentioned=mentioned)
    add("plan_reason", op="block", mentioned=mentioned, detail=rng.choice(PR_DETAIL), targets=targets)
    add("plan_reason", op="handoff", mentioned=mentioned, cause=rng.choice(["targets", "unknown-target", "contract"]), targets=targets)
    add("plan_reason", op="mutation", unit=rng.choice([None, "auth", "a b"]), opaque=rng.random() < 0.5, detail=rng.choice(PR_DETAIL))
    evidence = [pd_evidence(u, strong=rng.random() < 0.3) for u in [None, "auth", "api"]]
    for ev in evidence:
        if rng.random() < 0.5:
            ev["reason"] = rng.choice(["the plan moved after approval.", "stale receipt", ""])
    add("plan_reason", op="receipt", evidence=evidence, mentioned=mentioned)

CM_LINES = ["AIDLC-TESTING-CONTRACT: {h}", "  AIDLC-TESTING-CONTRACT:{h}  ", "AIDLC-TESTING-CONTRACT : {h}", "AIDLC-TESTING-CONTRACT: {h} x",
            "aidlc-testing-contract: {h}", "AIDLC-TESTING-CONTRACT: sha256:{short}", "AIDLC-TESTING-CONTRACT: {H}", "text", "", "AIDLC-TESTING-CONTRACT:"]
for _ in range(scale * 30):
    lines = []
    for _ in range(rng.randrange(0, 6)):
        h = rng.choice(PD_HASH)
        lines.append(rng.choice(CM_LINES).format(h=h, H=h.upper(), short="a" * 63))
    add("contract_markers", text=rng.choice(["\n", "\r\n"]).join(lines))

QF_HEADINGS = ["## Plan Approval", "## Q1: Plan Approval", "## 2. Plan Approval", "## Question 3 - Plan Approval", "## Plan Approval?",
               "## **Plan Approval**", "## _Plan Approval_:", "### Plan Approval", "# Plan Approval", "## plan approval", "## Plan  Approval",
               "## Approve the plan", "## Q1", "## 2.", "## Question 3:", "## Notes", "### Notes", "## Q2: Scope", "#### Deep", "##Plan Approval",
               "## Plan Approval ##", "## *Plan Approval*"]
QF_ANSWERS = ["[Answer]: Approve Plan", "[Answer]: \"Approve Plan\"", "[Answer]: a) Approve Plan", "[Answer]: B. 'Approve Plan'",
              "[Answer]: approve plan", "[Answer]: Plan approval off", "[Answer]: Request Changes", "[Answer]: ___", "[Answer]:", "[Answer]: _",
              "[Answer]:   Approve Plan  ", "[Answer]: Approve Plan!", "[answer]: Approve Plan", " [Answer]: Approve Plan", "[Answer] Approve Plan"]
QF_TAGS = ["[Approval Fingerprint]: sha256:v3:" + "a" * 64, "[Approval Fingerprint]: sha256:v2:" + "b" * 64, "[Approval Fingerprint]: sha256:" + "c" * 64,
           "[Approval Fingerprint]:", "[Approval Fingerprint]: sha256:v4:" + "a" * 64, "[Planned Source]: " + "d" * 40, "[Planned Source]: " + "e" * 64,
           "[Planned Source]: unbindable", "[Planned Source]:", "[Planned Source]: x"]
QF_OTHER = ["body text", "- \"Approve Plan\": proceed", "", "```\n[Answer]: Approve Plan\n```", "<!-- [Answer]: Approve Plan -->", "<div>\n[Answer]: Approve Plan\n</div>",
            "    [Answer]: Approve Plan", "**Plan Approval**", "Plan Approval", "2.", "> [Answer]: Approve Plan"]
for _ in range(scale * 60):
    lines = []
    for _ in range(rng.randrange(1, 12)):
        pick = rng.random()
        if pick < 0.3:
            lines.append(rng.choice(QF_HEADINGS))
        elif pick < 0.55:
            lines.append(rng.choice(QF_ANSWERS))
        elif pick < 0.75:
            lines.append(rng.choice(QF_TAGS))
        else:
            lines.append(rng.choice(QF_OTHER))
    body = rng.choice(["\n", "\n\n", "\r\n"]).join(lines) + rng.choice(["", "\n"])
    if rng.random() < 0.1:
        body = "﻿" + body
    add("questions_file", body=body)
# Written by hand: the section's edges the generated files reach too rarely.
QF_FP = "[Approval Fingerprint]: sha256:v3:"
for body in [
    "## Plan Approval\n\n### Q2: Next\n\n[Answer]: Approve Plan\n",
    "## Plan Approval\n\n### 2.\n\n[Answer]: Approve Plan\n",
    "## Plan Approval\n\n### Notes\n\n[Answer]: Approve Plan\n",
    "## Plan Approval\n\n[Answer]: ___\n\n### Notes\n\n[Answer]: Approve Plan\n",
    "## Plan Approval\n\n[Answer]: Approve Plan\n\n### Notes\n\n[Answer]: ___\n",
    "## Plan Approval\n\n" + QF_FP + "a" * 64 + "\n\n### Notes\n\n" + QF_FP + "b" * 64 + "\n[Answer]: Approve Plan\n",
    "## Plan Approval\n\n[Planned Source]: unbindable\n\n### Notes\n\n[Planned Source]: " + "d" * 40 + "\n[Answer]: Approve Plan\n",
    "## Plan Approval\n\n### Notes\n\n" + QF_FP + "b" * 64 + "\n[Planned Source]: unbindable\n[Answer]: Approve Plan\n",
    "#### Plan Approval\n\n## 2.\nPlan Approval\n\n### Notes\n\n[Answer]: Approve Plan\n",
    "## 2.\nPlan Approval\n\n[Answer]: ___\n\n### Notes\n\n[Answer]: Approve Plan\n",
    "## 2.\n\n**Plan Approval**\n[Answer]: Approve Plan\n",
    "## 2.\nNot it\nPlan Approval\n[Answer]: Approve Plan\n",
    "## **\n[Answer]: Approve Plan\n",
    "## ****\n[Answer]: Approve Plan\n",
    "## __Plan Approval__\n[Answer]: Approve Plan\n",
    "## *Plan Approval*:\n[Answer]: Approve Plan\n",
    "## Plan Approval\n[Answer]: Approve Plan\n## Plan Approval\n[Answer]: ___\n",
    "## Q1: Plan Approval\n[Answer]: ___\n## Q2: Plan Approval\n[Answer]: Approve Plan\n## Q3: Scope\n[Answer]: x\n",
]:
    add("questions_file", body=body)

RA_PARTS = ["# Plan", "## Steps", "### Detail", "body text", "", "## Review", "## Review  ", "## Review ##", "##  Review", "## Reviewed", "Review\n---",
            "Review\n===", "<h2>Rendered</h2>", "<h1>Top</h1>", "<div>\n## Review\n</div>", "<!-- ## Review -->", "<!-- <h1>x</h1> -->",
            "<script><h2>s</h2></script>", "```\n## Review\n```", "> ## Review", "- ## Review", "text\n## Review", "verdict", "- one\n- two",
            "<H2 class=\"x\">y</H2>", "<h2/>", "<h20>no</h20>"]
for _ in range(scale * 60):
    parts = [rng.choice(RA_PARTS) for _ in range(rng.randrange(1, 9))]
    if rng.random() < 0.5:
        parts.append("## Review")
        parts.extend(rng.choice(RA_PARTS[3:5] + ["verdict", "### Finding", "- one\n- two"]) for _ in range(rng.randrange(0, 3)))
    sep = rng.choice(["\n\n", "\n", "\r\n\r\n", "\n\n\n", "\n  \n"])
    plan = sep.join(parts) + rng.choice(["", "\n", "\n\n", "\r\n"])
    add("review_appendix", plan=plan)
for plan in [
    "# Plan\n\n## Review\n\n<!-- <h1>x</h1> -->\n",
    "# Plan\n\n## Review\n\n<!-- <h1>x</h1>\n",
    "# Plan\n\n## Review\n\n<h20>no</h20>\n",
    "# Plan\n\n## Review\n\n<div><h20>no</h20></div>\n",
    "# Plan\n\n## Review\n\n<div><h2x>no</h2x></div>\n",
    "# Plan\n\n## Review\n\n<div>\n<h1 >yes</h1>\n</div>\n",
    "# Plan\n\n## Review\n\n<div><h2/></div>\n",
    "# Plan\n\n## Review\n\n<h2>yes</h2>\n",
    "# Plan\n\n## Review\n\n<h1/>\n",
    "# Plan\n\n## Review\n\n<H1 id=\"x\">y</H1>\n",
    "# Plan\n\n## Review\n\n<script>\n<h1>x</h1>\n</script>\n",
    "# Plan\n\n## Review\n\n<textarea><h2>x</h2></textarea>\n",
    "# Plan\n\n## Review\n\n<div><h2>x</h2></div>\n",
    "# Plan\n\n## Review\n\nB\n--\n",
    "# Plan\n\n## Review\n\nB\n==\n",
    "# Plan\n\n## Review\n\n# B\n",
    "# Plan\n\n## Review\n\n### B\n",
    "## Review\n\n## Review\n",
    "## Review\n\ntext\n\n## Review\n",
    # A byte order mark is not part of the text the boundary is counted in,
    # so the plan is cut three bytes short of it: inside a character, when
    # the last one before the boundary is longer than the mark is not.
    "\ufeffabc\n\n## Review\nx\n",
    "\ufeff## Review\nx\n",
    "\ufeffab\n## Review\n",
    "\ufeff# Plan\n\ntext\n\n## Review\n\nverdict\n",
    "\ufeffabc\u00e9\n## Review\nx\n",
    "\ufeff\u20ac\n## Review\nx\n",
    "\ufeff\ufeff## Review\nx\n",
    "\ufeff# Plan\n\n## Review\n\n## After\n",
    "abc\u00e9\n\n## Review\nx\n",
    "abc\ufeff\n\n## Review\nx\n",
    # The appendix starts where the text before it ends, counted in the units a string is held in.
    "\U0001f600 plan\n\n## Review\nx\n",
    "\U0001f600\U0001f600\n## Review\n",
]:
    add("review_appendix", plan=plan)

# --- What runs while a plan waits (M4, slice 4e-ii-a) ----------------------------
#
# engine_route: the dispatcher's engine namespace, a command to the tool and
# arguments it runs as. every_helper: what every helper may run, judged by that
# tool and verb. plan_prerequisite, engine_directed, read_only_diagnostic: the
# engine commands the Plan Approval guard admits before the person approved.
# plain_powershell, dynamic_evaluation: how the guard reads a command line.
# All but engine_route are private to the hook: the driver asks them through
# an export shim over the hook's own source.

ER_ROUTES = {
    "top": ["status", "recompose", "now", "statusline", "adapter"],
    "state": ["get", "set", "set-skeleton-stance", "set-construction-iteration", "set-construction-checkpoints", "set-construction-execution", "set-construction-verification-command", "checkbox", "count", "advance", "finalize", "complete-workflow", "gate-start", "approve", "reject", "revise", "skip", "resume", "acknowledge-compaction", "reuse-artifact", "lookup", "practices-event", "practices-promote", "set-unit-ownership", "set-unit-gate-rhythm", "refresh-unit-progress", "sync-unit-scope-stage", "fold-unit-merge", "fork", "merge", "park", "unpark", "unit", "set-status", "init"],
    "audit": ["append", "append-batch", "append-raw", "history", "fork", "merge"],
    "graph": ["artifacts", "producers", "consumers", "topo", "cycles", "scope", "validate-scope", "validate-grid", "ars", "compile", "resolve", "export"],
    "runtime": ["compile", "read", "summary", "fragment-fork", "fragment-merge"],
    "sensor": ["list", "describe", "fire"],
    "swarm": ["prepare", "check", "finalize"],
    "bolt": ["start", "complete", "fail", "abort", "set-autonomy", "checkpoint", "swarm-checkpoint", "dispatch-event", "hold-merge", "release-merge"],
    "worktree": ["create", "merge", "discard", "restore", "purge", "list", "verify", "info"],
    "jump": ["resolve", "execute", "reopen"],
    "log": ["decision", "answer", "answers", "review", "link"],
    "learnings": ["surface", "persist"],
    "testing-posture": ["resolve", "render", "fingerprint", "verify", "begin", "brief", "reply", "restore"],
    "validate": ["outputs"],
    "intent": ["list", "switch", "<name>", "create", "archive", "unarchive", "add-repo", "remove-repo"],
    "space": ["list", "switch", "<name>", "create"],
    "scope": ["change", "save", "detect", "resolve-env"],
    "config": ["depth", "test-strategy", "review", "guard-policy", "change-control", "sensors", "learnings", "collaborators", "summary-confirmation", "plan-approval", "guard.plan-approval", "guard.review-freeze", "guard.state-transition", "guard.reviewer-scope", "get", "list"],
    "plugin": ["select", "sync", "list", "validate", "build"],
    "knowledge": ["onboard", "sync", "list", "show", "associate", "dissociate", "rebind", "summarize", "help"],
    "gen": ["runners", "runners --check", "runner-list", "runner-scopes", "stage-table", "scope-table"],
    "workspace": ["detect", "reclassify", "codekb", "codekb-scope-diff", "codekb-snapshot", "codekb-publish", "project-description", "document-input"],
    "review-brief": ["review", "context", "summary"],
    "orchestrate": ["next", "continue", "report", "park", "wait", "team-board", "help"],
    "sensor-claim-sources": ["<args>"],
    "sensor-linter": ["<args>"],
    "sensor-required-sections": ["<args>"],
    "sensor-traceability": ["<args>"],
    "sensor-type-check": ["<args>"],
    "sensor-upstream-coverage": ["<args>"],
    "hook": ["<name>"],
}
ER_VERBS = sorted({verb for verbs in ER_ROUTES.values() for verb in verbs})
ER_HELPERS = {
    "utility": ["help", "version", "now", "status", "detect", "project-description", "codekb-path", "codekb-scope-diff", "codekb-snapshot",
                "codekb-publish", "plugin-list", "plugin-validate", "config-get", "config-list", "resolve-env-scope", "scope-table",
                "stage-table", "select-plugins", "document-input", "config-change", "intent-create", "state-init", "claim", "intent"],
    "state": ["get", "count", "resume", "lookup"], "orchestrate": ["wait", "team-board"], "jump": ["resolve"],
    "unit": ["merge-status", "status", "claim"], "log": ["answers"], "learnings": ["surface"], "runtime": ["read", "summary"],
    "testing-posture": ["resolve", "render", "verify", "reply", "brief"], "worktree": ["list", "verify", "info"], "audit": ["history"],
    "plugin": ["list"], "graph": ["artifacts", "producers", "consumers", "topo", "cycles", "scope", "validate-scope", "validate-grid", "ars", "export"],
    "sensor": ["list", "describe", "fire"], "validate": ["outputs"], "review-brief": ["review", "context", "summary"],
    "attest": ["resolve", "record"], "knowledge": ["list", "show"], "doctor": ["doctor"], "machine-config": ["global"],
}
ER_TAILS = [[], ["x"], ["--json"], ["--stage", "code-generation"], ["--project-dir", "/oracle/other"], ["--project-dir", "/oracle/other", "x"],
            ["--", "literal", "--project-dir", "y"], ["--yes", "--", "--json"], ["--project-dir=/oracle/x"], ["--project-dir"],
            ["--project-dir", "--json"], ["--project-dir", "/a", "--project-dir", "/b"], ["--verbose", "a b"], ["--unit", "auth", "--quiet"],
            ["--help"], ["", "x"], ["--intent", "a"], ["--space=b"], ["a", "--", "b"], ["--no-color", "--offline"]]
ER_FIRST = ["status", "recompose", "now", "statusline", "adapter", "help", "--help", "-h", "--status", "--claim", "--release", "--doctor",
            "--version", "--resume", "--scope", "__sensor-script", "__sensor-script-file", "nope", "top", "hook", "unit", "doctor", "version",
            "config", "park", "next", ""]
ER_SENSORS = ["claim-sources", "linter", "required-sections", "traceability", "type-check", "upstream-coverage", "nope", ""]
ER_WORKSPACE = ["list", "switch", "create", "archive", "unarchive", "add-repo", "remove-repo", "help", "-h", "--help", "--json", "--all", "rename", "show",
                "birth", "my-intent", "--x", "space-create"]
ER_CONFIG_KEYS = ["depth", "test-strategy", "review", "guard-policy", "change-control", "sensors", "learnings", "collaborators",
                  "summary-confirmation", "plan-approval", "guard.plan-approval", "guard.review-freeze", "guard.state-transition",
                  "guard.reviewer-scope", "guard.human-presence", "nope", ""]


def er_both(args):
    # A relative --project-dir is resolved against the dispatcher's working
    # directory, which is the host's: those lines are left to the unit tests.
    before_literal = args[:args.index("--")] if "--" in args else args
    if any(arg == "--project-dir" and index + 1 < len(before_literal) and not before_literal[index + 1].startswith(("/", "--"))
           and before_literal[index + 1] != "" for index, arg in enumerate(before_literal)):
        return
    add("engine_route", args=args)
    add("every_helper", args=args)


for noun, verbs in ER_ROUTES.items():
    for verb in verbs:
        er_both(["engine", noun, verb])
        er_both(["engine", noun, verb] + rng.choice(ER_TAILS[1:]))
    er_both(["engine", noun])
    er_both(["engine", noun, rng.choice(["nope", "", "--help", "help", "-h"])])
for stem, verbs in ER_HELPERS.items():
    for verb in verbs:
        er_both(["engine", stem, verb])
        er_both(["engine", stem, verb] + rng.choice(ER_TAILS[1:]))
for first in ER_FIRST:
    er_both(["engine", first])
    er_both(["engine", first] + rng.choice(ER_TAILS[1:]))
    # A line that does not open with `engine` is not the engine namespace:
    # only the helper rule is asked, which admits none.
    add("every_helper", args=[first, "graph", "topo"])
for sensor in ER_SENSORS:
    er_both(["engine", "__sensor-script", sensor, "a"])
    er_both(["engine", "__sensor-script-file", sensor, "a"])
for noun in ["intent", "space"]:
    for verb in ER_WORKSPACE:
        er_both(["engine", noun, verb])
        er_both(["engine", noun, verb, rng.choice(["a", "--x", "b c", ""])])
        er_both(["engine", noun, verb, "a", rng.choice(["--reason", "--json", "--all", "x"]), "y"])
for key in ER_CONFIG_KEYS:
    er_both(["engine", "config", "set", key])
    er_both(["engine", "config", "set", key, rng.choice(["off", "on", "standard", ""])])
    er_both(["engine", "config", "set", key, "off", "--depth", "standard"])
for verb in ["get", "list", "help", "--help", "-h", "nope"]:
    er_both(["engine", "config", verb, "depth"])
for verb in ["select", "sync", "list", "validate", "build", "help", "-h", "--help", "nope"]:
    er_both(["engine", "plugin", verb])
    er_both(["engine", "plugin", verb, "a"])
for tail in [["runners"], ["runners", "--check"], ["runners", "--check", "x"], ["runners", "x"], ["runner-list"], ["runner-scopes", "a"],
             ["stage-table"], ["scope-table", "--json"], ["nope"], []]:
    er_both(["engine", "gen"] + tail)
# Written by hand: the edges the sweeps above reach too rarely.
for args in [
    ["engine", "space", "list", "--all"], ["engine", "intent", "list", "--all"], ["engine", "space", "list", "--all", "x"],
    ["engine", "intent", "list", "x", "--all"], ["engine", "graph", "topo", "--project-dir", ""], ["engine", "graph", "topo", "--project-dir", "", "x"],
    ["engine", "log", "answer", "--", "a", "--project-dir", "/oracle/y"], ["engine", "log", "answer", "--", "--project-dir"],
    ["engine", "log", "answer", "--", "--project-dir=/oracle/y", "--json"], ["engine", "utility", "--project-dir", "/oracle/other", "status"],
    ["engine", "utility", "--project-dir", "/oracle/other", "config-change"], ["engine", "utility", "status", "--project-dir", "/oracle/other"],
    ["engine", "doctor", "--project-dir", "/oracle/other", "doctor"], ["engine", "attest", "--project-dir", "/oracle/other", "resolve", "x"],
]:
    er_both(args)
for _ in range(scale * 60):
    noun = rng.choice(list(ER_ROUTES) + list(ER_HELPERS) + ER_FIRST)
    args = ["engine", noun]
    if rng.random() < 0.9:
        args.append(rng.choice(ER_ROUTES.get(noun, []) + ER_HELPERS.get(noun, []) + [rng.choice(ER_VERBS)]))
    for _ in range(rng.randrange(0, 3)):
        args += rng.choice(ER_TAILS)
    if rng.random() < 0.15:
        args.insert(rng.randrange(0, len(args) + 1), rng.choice(["--json", "--yes", "--quiet", "--project-dir", "--"]))
    er_both(args)

PP_TEMPLATES = [
    "engine orchestrate {v}", "engine orchestrate report --stage {s} --result {r}", "engine orchestrate report --result {r} --stage {s} --stage {s}",
    "engine orchestrate report --skeleton-stance {k}", "engine orchestrate report --skeleton-stance {k} --result {r}",
    "engine orchestrate report --skeleton-stance {k} --stage {s}", "engine orchestrate report --skeleton-stance", "engine state unpark",
    "engine state unit {u}", "engine state unit {u} --unit auth", "engine state {c}", "engine bolt set-autonomy --mode x",
    "engine bolt {b}", "engine bolt {b} --action {a}", "engine bolt {b} --action", "engine bolt {b} --action {a} --action {a}",
    "engine bolt {b} --action --x", "engine testing-posture {t}", "engine runtime {m}", "engine log answers", "engine audit {h}",
    "engine config set {p} {o}", "engine config set {p} {o} x", "engine config set {p}", "engine log {l} --stage {s} --checkpoint {k2}",
    "engine log {l} --checkpoint {k2}", "engine log {l} --stage {s}", "engine log {l} --checkpoint {k2} --stage {s} --checkpoint {k2}",
    "engine config set guard.{f} {o}", "engine utility config-change --guard.{f} {o}",
    "engine bolt abort --name u --slug s --reason stale-review --discard", "{v} orchestrate next", "engine", "engine {v}",
]
PP_VALUES = {
    "v": ["next", "continue", "park", "report", "wait", "help", "team-board"],
    "s": ["code-generation", "build", "Code Generation", "--x", ""],
    "r": ["approved", "rejected", "revised", "completed", "awaiting-approval", "resumed", ""],
    "k": ["on", "off", "scope-dependent", "maybe", ""],
    "u": ["start", "pause", "resume", "complete", "abandon", ""],
    "c": ["set-construction-checkpoints", "set-construction-execution", "set-construction-iteration", "set-construction-verification-command",
          "set-skeleton-stance", "approve", "get"],
    "b": ["checkpoint", "swarm-checkpoint", "start", "complete"],
    "a": ["status", "ask", "approve", "reject", "verify", "run", ""],
    "t": ["resolve", "render", "fingerprint", "verify", "reply", "restore", "begin", "brief"],
    "m": ["summary", "read", "compile"],
    "h": ["history", "append"],
    "p": ["plan-approval", "guard.plan-approval", "guard.review-freeze", "depth", "guard-policy"],
    "o": ["on", "off", "relaxed", ""],
    "l": ["decision", "answer", "answers", "review"],
    "k2": ["plan-approval", "guard-recovery", "other", ""],
    "f": ["plan-approval", "review-freeze", "state-transition", "reviewer-scope", "human-presence"],
}


def pp_fill(template):
    # One word per placeholder: an empty value stays a word of its own.
    return [PP_VALUES[word[1:-1]][rng.randrange(len(PP_VALUES[word[1:-1]]))] if word.startswith("{") and word.endswith("}") and word[1:-1] in PP_VALUES
            else "guard." + rng.choice(PP_VALUES["f"]) if word == "guard.{f}"
            else "--guard." + rng.choice(PP_VALUES["f"]) if word == "--guard.{f}"
            else word for word in template.split(" ")]


for template in PP_TEMPLATES:
    for _ in range(scale * 2):
        add("plan_prerequisite", args=pp_fill(template), gate_held=rng.random() < 0.5, spoke=rng.random() < 0.5)
add("plan_prerequisite", args=["engine", "bolt", "abort", "--name", "u", "--slug", "s", "--reason", "stale review recovery exhausted", "--discard"],
    gate_held=False, spoke=False)
# A flag's last value decides, and one occurrence without a value voids them all.
PP_REPORT = ["engine", "orchestrate", "report"]
for tail in [
    ["--stage", "code-generation", "--result", "approved"], ["--stage", "code-generation", "--result", "rejected"],
    ["--stage", "code-generation", "--result", "revised"], ["--stage", "", "--stage", "code-generation", "--result", "approved"],
    ["--stage", "--x", "--stage", "code-generation", "--result", "rejected"], ["--stage", "build", "--stage", "code-generation", "--result", "approved"],
    ["--stage", "code-generation", "--stage", "build", "--result", "approved"], ["--stage", "code-generation", "--result", "approved", "--result"],
    ["--result", "approved", "--stage", "code-generation", "--stage"], ["--stage", "code-generation", "--result", "", "--result", "rejected"],
]:
    for gate_held in [True, False]:
        add("plan_prerequisite", args=PP_REPORT + tail, gate_held=gate_held, spoke=False)
for tail in [["--action", "", "--action", "ask"], ["--action", "--x", "--action", "ask"], ["--action", "verify", "--action", "ask"],
             ["--action", "ask", "--action", "verify"], ["--action", "ask", "--action"]]:
    add("plan_prerequisite", args=["engine", "bolt", "checkpoint"] + tail, gate_held=False, spoke=False)
for noun, verbs in ER_ROUTES.items():
    for verb in verbs:
        add("plan_prerequisite", args=["engine", noun, verb], gate_held=rng.random() < 0.5, spoke=rng.random() < 0.5)
        add("engine_directed", args=["engine", noun, verb], asked=True)
    add("engine_directed", args=["engine", noun], asked=rng.random() < 0.5)

ED_TEMPLATES = [
    "engine review-brief {rb}", "engine log {l} --stage {s}", "engine log {l} --stage {s} --checkpoint {k2}", "engine log {l} --stage {s} --checkpoint={k2}",
    "engine log {l} --stage {s} --stage {s}", "engine log {l}", "engine status", "engine status --json", "engine orchestrate help",
    "engine orchestrate report --result {r}", "engine orchestrate report --result {r} --stage {s}", "engine orchestrate report --result resumed --result {r}",
    "engine jump {j} --target a", "engine recompose", "engine recompose --skip a", "engine recompose --skip a --add b --reason c",
    "engine recompose --skip=a --reason", "engine recompose --force", "engine recompose --skip a extra", "engine recompose --skip",
    "engine scope change --scope feature", "engine scope change --scope feature --depth standard --review advisory",
    "engine scope change --scope=feature --sensors=off", "engine scope change --scope feature --guard-policy off", "engine scope save --scope x",
    "engine scope change", "engine config set {g} standard", "engine config set {g} standard --depth x --review=y",
    "engine config set {g} standard --guard-policy off", "engine config set {g}", "engine config get {g}", "engine intent create --scope x",
    "engine intent {i} api", "engine utility intent {i} api", "engine intent {i} api x", "engine intent {i}", "engine utility intent {i} api x",
    "utility intent {i} api", "engine workspace {w}", "engine log review --stage {s}", "status", "engine",
]
ED_VALUES = {**PP_VALUES, "rb": ["review", "context", "summary", "nope"], "j": ["execute", "reopen", "resolve"],
             "g": ["depth", "test-strategy", "review", "sensors", "learnings", "collaborators", "guard-policy", "plan-approval", "change-control"],
             "i": ["add-repo", "remove-repo", "archive", "create", "switch"], "w": ["reclassify", "codekb-scope-diff", "detect", "codekb"]}
for template in ED_TEMPLATES:
    for _ in range(scale):
        args = [ED_VALUES[word[1:-1]][rng.randrange(len(ED_VALUES[word[1:-1]]))] if word.startswith("{") and word.endswith("}") else word
                for word in template.split(" ")]
        add("engine_directed", args=args, asked=rng.random() < 0.6)

for prefix in [["engine"], ["engine", "utility"], ["utility"], []]:
    for verb in ["add-repo", "remove-repo"]:
        for asked in [True, False]:
            add("engine_directed", args=prefix + ["intent", verb, "api"], asked=asked)
        add("engine_directed", args=prefix + ["intent", verb], asked=True)
        add("engine_directed", args=prefix + ["intent", verb, "api", "--x"], asked=True)

RD_HEADS = ["status", "--status", "version", "--version", "help", "--help", "doctor", "--doctor", "engine", "now", "next", "Status", ""]
for head in RD_HEADS:
    for tail in [[], ["now"], ["now", "x"], ["doctor"], ["--export"], ["status"], ["version", "x"], ["x"]]:
        add("read_only_diagnostic", args=[head] + tail, stem=rng.choice(["doctor", "utility", "state", ""]))
        add("read_only_diagnostic", args=tail, stem=rng.choice(["doctor", "utility"]))

PS_WORDS = ["git", "status", "Get-Content", "get-content", "a.txt", "-First", "1", "Select-Object", "'a b'", "\"a b\"", "''", "\"\"", "'it''s'",
            "\"$x\"", "\"a`n\"", "$env:X", "@args", "(1)", "{x}", "# c", "-x.y", "--x.y", "-x", "a\\b", "a\\", "C:\\Tools\\x.exe", ".\\tool.ps1",
            "a/b", "a,b", "a%b", "a^b", "a!b", "a[0]", "a=b", "A=b", "é", "a\u2014b", "\u2018q\u2019", "a\tb", "a\u00a0b", "env", "sudo", "command",
            "time", "if", "exec", "cd", "Set-Location", "aidlc", "aidlc.cmd", "engine", "orchestrate", "next", "Write-Output", "x\"y", "a'b", "a&b",
            "bun", "rm", "-rf", "out.txt", "~", "*.md", "a:b", "a+b", "a@b", "1", "-", "--"]
PS_JOINS = [" ; ", "; ", " | ", "|", " || ", " && ", " & ", ";;", " ;", "  "]
PS_REDIRECTS = [" 2>$null", " >$null", " 2>&1", " *>$null", " 3>> $null", " > out.txt", " 2>$NULL", " 1>$null", " >>$null", " 2>&1 | ", " 7>$null",
                " >$nullx", " 2>&2", ">$null"]
PS_PLAIN_FIRST = ["git", "Get-Content", "get-childitem", "Select-Object", "Write-Output", "aidlc", "aidlc.cmd", "bun", "rm", "env", "sudo",
                  "command", "time", "exec", "cd", "Set-Location", "C:\\Tools\\x.exe", ".\\tool.ps1", "a/b", "if", "'my tool'", "\"my tool\""]
PS_PLAIN_WORDS = ["status", "a.txt", "-First", "1", "'a b'", "\"a b\"", "''", "a\\b", "a\\", "--x.y", "-x", "a/b", "a:b", "a+b", "a@b", "é", "engine",
                  "orchestrate", "next", "-rf", "out.txt", "~", "-", "--", "x\"y", "'it works'", "a_b", "a.b.c", "-x.y", "A=b"]
for _ in range(scale * 120):
    plain = rng.random() < 0.6
    parts = []
    for index in range(rng.randrange(1, 4)):
        if plain:
            words = [rng.choice(PS_PLAIN_FIRST)] + [rng.choice(PS_PLAIN_WORDS) for _ in range(rng.randrange(0, 4))]
        else:
            words = [rng.choice(PS_WORDS) for _ in range(rng.randrange(1, 5))]
        text = " ".join(words)
        if rng.random() < (0.5 if plain and words[0][0] in "'\"" else 0.2):
            text = "& " + text
        if rng.random() < 0.25:
            text += rng.choice(PS_REDIRECTS[:5] if plain else PS_REDIRECTS)
        parts.append(text)
    command = parts[0]
    for part in parts[1:]:
        command += rng.choice(PS_JOINS[:4] if plain else PS_JOINS) + part
    if rng.random() < 0.05:
        command = rng.choice([" ", "&", "& ", ";", "|"]) + command
    add("plain_powershell", command=command)
for command in ["", " ", "git status", "& git status", "& 'C:\\Program Files\\Git\\git.exe' status", "& \"C:\\x y\\git.exe\" status 2>$null",
                "Get-Content a.txt | Select-Object -First 1", "aidlc.cmd engine orchestrate next", "Get-ChildItem 'a\\' ; git log",
                "git commit -m 'it works'", "git commit -m \"it works\"", "tool 'a\\'", "Get-Content 'a\\'", "tool ''", "Get-Content ''",
                "a ;", "a |", "| a", "a ; ; b", "& & a", "a & b", "&a", "a 2>$null b", "2>$null a", "a>$null", "a 2>&1;b", "a  b   c", "'a' b",
                "& 'a' b", "& '' b", "a=b c", "& a=b c", "1a b", "-a b", "a.b c", "a:b c", "a/b c", "a\\b c", "a\\ c"]:
    add("plain_powershell", command=command)

DE_PARTS = ["echo", "a", "$HOME", "\\$HOME", "'$HOME'", "\"$HOME\"", "\"a\"", "'a'", "`ls`", "'`ls`'", "\\`", "$(ls)", "<(ls)", ">(cat)", "< (x)", "> (x)",
            "a>b", "a<b", "\\", "'", "\"", "it's", "\"it's $x\"", "'a'\"$b\"", "\\'$x", "'\\'$x'", "é", "a\\", "<", ">", "(", "\"<(\"", "'>('"]
for _ in range(scale * 40):
    add("dynamic_evaluation", command=" ".join(rng.choice(DE_PARTS) for _ in range(rng.randrange(0, 6))))

# What a tool call would change while a plan waits (aidlc-plan-approval-guard.ts,
# `mutationIntent` and the predicates of a write target), asked in a project
# laid out under a scratch root `{P}`. The project is `{P}/p`; the hook's
# process is in `{P}`. A tree may carry a piece of work with a person's turn on
# record: what upstream reads of the person there is part of its answer, the
# case says the same, and focus's replay is handed what the case says.
mi = random.Random(seed * 7919 + 23)
MI_INTENTS = "p/aidlc/spaces/default/intents"
MI_RECORD = MI_INTENTS + "/260105-add-login"
MI_TOOLS = ["aidlc.ts", "aidlc-utility.ts", "aidlc-graph.ts", "aidlc-doctor.ts", "aidlc-state.ts", "aidlc-orchestrate.ts", "aidlc-sensor.ts"]


def mi_state(stage, box, parked, other="x"):
    lines = ["# AI-DLC State Tracking", "", "## Current Status", "- **Current Stage**: " + stage]
    if parked is not None:
        lines.append("- **Parked**: " + parked)
    lines += ["", "## Stage Progress", "- [" + box + "] code-generation — EXECUTE", "- [" + other + "] build — EXECUTE", ""]
    return "\n".join(lines)


def mi_turn(reply):
    return ("# AI-DLC Audit Log\n\n## Human_Turn\n**Timestamp**: 2026-01-05T10:01:00Z\n**Event**: HUMAN_TURN\n**Session**: s1\n"
            + ("**Reply**: " + reply + "\n" if reply else "") + "\n---\n\n")


def mi_tree(record, state, layout="plain"):
    files = {"p/src/a.txt": "a\n", "p/a.txt": "a\n", "out": None}
    links = []
    tools = "p/.claude/tools/"
    if layout == "harness-link":
        # The harness folder is a link: the tools are real files reached through it.
        tools = "real/tools/"
        links.append(["p/.claude", "../real"])
    for name in MI_TOOLS:
        # A tool that is not there, and a folder where a tool is expected.
        files[tools + name] = None if layout == "tool-folders" else "export {}\n"
    if layout == "no-tools":
        files = {"p/src/a.txt": "a\n", "p/a.txt": "a\n", "out": None, "p/.claude/tools": None}
    files[tools + "sub/aidlc-graph.ts"] = "export {}\n"
    if layout == "odd":
        # Names beside a tool's, and folders whose names a shell would expand.
        files.update({tools + "aidlc-graph.tsx": "export {}\n", tools + "xaidlc-graph.ts": "export {}\n", "q[x]": None, "q{x}": None,
                      "q*": None, "q?": None, "p\n": None})
    if layout in ("plain", "project-link"):
        links += [["p/lt", ".claude/tools"], ["p/.claude/tools/aidlc-linked.ts", "aidlc-graph.ts"], ["plink", "p"]]
    if record != "none":
        files[MI_RECORD + "/aidlc-state.md"] = state
    if record == "turn":
        files[MI_RECORD + "/audit/laptop-abc123.md"] = mi_turn(None)
    if record == "question":
        files[MI_RECORD + "/audit/laptop-abc123.md"] = mi_turn("question")
    if record == "used":
        # The message that asked also approved a gate: the person has asked, and has not spoken since.
        files[MI_RECORD + "/audit/laptop-abc123.md"] = mi_turn(None) + (
            "## Gate_Approved\n**Timestamp**: 2026-01-05T10:02:00Z\n**Event**: GATE_APPROVED\n**Stage**: build\n\n---\n\n")
    return files, links


def mi_case(tool, input_, hint=False, cwd="{P}/p", record=None, layout="plain", gate=None, unattended=None, other="x"):
    record = record if record is not None else mi.choice(["none", "none", "state", "turn", "turn", "turn", "question"])
    stage, box = gate if gate is not None else (mi.choice(["code-generation", "code-generation", "Code Generation", "build", ""]),
                                                 mi.choice(["?", "?", "-", "x", " "]))
    parked = mi.choice([None, None, "", "2026-01-05T10:02:00Z", "no"])
    unattended = unattended if unattended is not None else mi.random() < 0.2
    state = mi_state(stage, box, parked, other)
    files, links = mi_tree(record, state, layout)
    spoke = record == "turn"
    asked = record in ("turn", "used") and not unattended
    # The project named through a link to it: its real path is another.
    add("mutation_intent", tool=tool, input=input_, hint=hint, cwd=cwd, state=state, files=files, links=links, names=[],
        project="plink" if layout == "project-link" else "p", harness=".claude", unattended=unattended,
        person={"spoke": spoke, "asked": asked, "lastStep": record != "none" and bool((parked or "").strip())})


MI_READS = [
    "cat a.txt", "ls -la", "grep -r x src", "echo hi", "echo hi > out.txt", "echo hi > {P}/out/x", "echo hi >> src/a.txt", "sort a.txt",
    "sort -o b.txt a.txt", "sort --output=b.txt a.txt", "sort --output b.txt a.txt", "sort -u a.txt", "uniq a.txt", "uniq a.txt b.txt",
    "uniq -c a.txt", "uniq -c a.txt b.txt", "uniq", "wc -l a.txt", "/bin/cat a.txt", "CAT a.txt", "cat.exe a.txt", "which bun", "[ -f a.txt ]",
    "stat a.txt | head -1", "cat a.txt | tee b.txt", "cat a.txt | sort -o b.txt", "env cat a.txt", "xargs cat", "time ls",
]
MI_GIT = [
    "git status", "git -C src log", "git -C", "git branch", "git branch --show-current", "git branch -D x --show-current", "git diff --output=x",
    "git diff --output x", "git log --oneline", "git commit -m x", "git --git-dir=.git status", "git --git-dir .git show", "git",
    "git --namespace n push", "git -c a=b status", "git '' status", "git ls-files", "git rev-parse HEAD", "git grep x", "git push", "git stash",
    "git --work-tree=. diff", "git --work-tree . --namespace n grep x", "GIT status", "git.exe status", "git --no-pager log",
]
MI_CD = [
    "cd {P}/p", "cd -- {P}/p", "cd {P}/p/src", "cd src", "cd {P}/p/.", "cd {P}/p/..", "cd {P}/p/*", "cd {P}/p x", "env cd {P}/p", "cd",
    "cd {P}/p/", "cd {P}//p", "cd {P}/p && ls", "cd {P}/p/src && cat a.txt", "cd {P}/missing", "cd {P}/p\u000b", "cd '{P}/p'",
    "command cd {P}/p", "cd {P}/out", "cd {P}/plink", "cd --", "cd -- {P}/p x", "cd {P}/p[", "cd {P}/{p}", "cd {P}/p?", "CD {P}/p",
    "cd {P}/p \\\n", "cd {P}/p/src/..", "cd -P {P}/p", "cd {P}/p; cat a.txt", "ls && cd {P}/p",
]
MI_NATIVE = [
    "aidlc status", "aidlc --status", "aidlc version", "aidlc help", "aidlc doctor", "aidlc doctor --export", "aidlc engine now",
    "aidlc engine now x", "aidlc engine orchestrate next", "aidlc engine orchestrate report --stage code-generation --result approved",
    "aidlc engine orchestrate report --stage build --result approved", "aidlc park", "aidlc park --reason x", "aidlc engine orchestrate park",
    "aidlc engine log decision --stage code-generation --checkpoint plan-approval", "aidlc engine log decision --stage code-generation",
    "aidlc engine log answer --stage code-generation", "aidlc engine log review --stage code-generation", "aidlc engine testing-posture begin",
    "aidlc engine config set guard.review-freeze on", "aidlc engine config set guard.review-freeze off", "aidlc engine config set guard-policy strict",
    "aidlc engine config set guard-policy relaxed", "aidlc engine config set guard-policy off", "aidlc engine config set plan-approval on",
    "aidlc engine config set plan-approval off", "aidlc engine config set guard.plan-approval off", "aidlc engine config set guard.plan-approval on",
    "aidlc engine config set summary-confirmation off", "aidlc engine config set summary-confirmation on",
    "aidlc engine config set guard.state-transition on", "aidlc engine config set guard.state-transition off",
    "aidlc engine config set guard.reviewer-scope off", "aidlc engine config set guard.reviewer-scope on",
    "aidlc engine config set guard.human-presence off", "aidlc engine config set depth standard", "aidlc engine config set depth",
    "aidlc engine config set guard.review-freeze on x", "aidlc engine config set guard.review-freeze ON", "aidlc engine config set guard-policy on",
    "aidlc engine config get guard.review-freeze on", "aidlc config flags --clear-bypass AIDLC_DISABLE_SENSORS",
    "aidlc config flags --bypass AIDLC_DISABLE_SENSORS", "aidlc config flags --bypass AIDLC_DISABLE_SENSORS --clear-bypass AIDLC_DISABLE_LEARNINGS",
    "aidlc config flags --clear-bypass AIDLC_DISABLE_LEARNINGS --bypass AIDLC_DISABLE_SENSORS", "aidlc config flags --clear-bypass NOPE",
    "aidlc config flags --bypass NOPE", "aidlc config flags --clear-bypass", "aidlc config flags --bypass", "aidlc config flags",
    "aidlc config flags --json", "aidlc config flags --clear-bypass AIDLC_DISABLE_SENSORS --project-dir {P}/p --json --local",
    "aidlc config flags --clear-bypass AIDLC_DISABLE_SENSORS --project-dir {P}/out", "aidlc config flags --clear-bypass AIDLC_DISABLE_SENSORS --project-dir",
    "aidlc config flags --clear-bypass AIDLC_DISABLE_SENSORS --project-dir {P}/p/src/..", "aidlc config flags --clear-bypass AIDLC_DISABLE_SENSORS --project-dir p",
    "aidlc config flags --clear-bypass AIDLC_DISABLE_SENSORS --project-dir {P}/plink", "aidlc config flags --clear-bypass AIDLC_DISABLE_SENSORS --project-dir {P}/missing",
    "aidlc config flags --clear-bypass AIDLC_DISABLE_SENSORS --force", "aidlc config flags --clear-bypass AIDLC_DISABLE_SENSORS --yes --quiet --no-color --verbose --global --project",
    "aidlc config flags --project-dir {P}/p", "aidlc config flags --bypass AIDLC_SKIP_ARTIFACT_GUARD --yes", "aidlc config flags --bypass AIDLC_UNATTENDED",
    "aidlc config set x", "aidlc config", "aidlc engine config flags --clear-bypass AIDLC_DISABLE_SENSORS", "aidlc engine graph topo",
    "aidlc engine sensor fire x", "aidlc engine sensor list", "aidlc engine state approve", "aidlc engine state get x", "aidlc engine review-brief review",
    "aidlc engine jump execute --target a", "aidlc engine recompose --skip a", "aidlc engine scope change --scope feature",
    "aidlc engine config set depth standard --review advisory", "aidlc engine intent create --scope x", "aidlc engine intent add-repo api",
    "aidlc engine utility intent remove-repo api", "aidlc engine workspace reclassify", "aidlc engine status", "aidlc engine orchestrate help",
    "aidlc engine orchestrate report --result resumed", "aidlc engine swarm prepare --units a,b", "aidlc engine bolt start", "aidlc", "aidlc engine",
    "AIDLC.EXE status", "aidlc.exe engine now", "Aidlc status", "aidlc.cmd status", "aidlc.ps1 status", "./aidlc status", "/usr/local/bin/aidlc status",
    "env aidlc status", "sudo aidlc status", "X=1 aidlc status", "PATH=x aidlc status", "xargs aidlc status", "command aidlc status",
    "time aidlc status", "nohup aidlc status", "env -C src aidlc status", "aidlc status > out.txt", "aidlc status | cat", "aidlc status && aidlc engine now",
    "aidlc status; rm a.txt", "aidlc engine graph topo --project-dir {P}/out",
]
MI_BUN = [
    "bun .claude/tools/aidlc.ts status", "bun run .claude/tools/aidlc.ts engine now", "bun .claude/tools/aidlc.ts engine orchestrate next",
    "bun .claude/tools/aidlc.ts engine state approve", "bun .claude/tools/aidlc.ts park", "bun .claude/tools/aidlc.ts doctor",
    "bun .claude/tools/aidlc.ts engine graph topo", "bun .claude/tools/aidlc.ts engine config set guard.review-freeze off",
    "bun .claude/tools/aidlc.ts", "bun .claude/tools/aidlc-graph.ts topo", "bun .claude/tools/aidlc-graph.ts build",
    "bun .claude/tools/aidlc-utility.ts status", "bun .claude/tools/aidlc-utility.ts version", "bun .claude/tools/aidlc-utility.ts now",
    "bun .claude/tools/aidlc-utility.ts now x", "bun .claude/tools/aidlc-utility.ts intent add-repo api", "bun .claude/tools/aidlc-utility.ts detect",
    "bun .claude/tools/aidlc-utility.ts state-init", "bun .claude/tools/aidlc-doctor.ts doctor", "bun .claude/tools/aidlc-doctor.ts doctor --export",
    "bun .claude/tools/aidlc-doctor.ts", "bun .claude/tools/aidlc-doctor.ts status", "bun .claude/tools/aidlc-state.ts approve",
    "bun .claude/tools/aidlc-state.ts get x", "bun .claude/tools/aidlc-orchestrate.ts next", "bun .claude/tools/aidlc-orchestrate.ts report --result resumed",
    "bun .claude/tools/aidlc-sensor.ts list", "bun -r x .claude/tools/aidlc-graph.ts topo", "bun --preload=x .claude/tools/aidlc-graph.ts topo",
    "bun --require=x .claude/tools/aidlc-graph.ts topo", "bun .claude/tools/aidlc-graph.ts topo --require x", "bun .claude/tools/aidlc-graph.ts topo --preload",
    "bun {P}/p/.claude/tools/aidlc-graph.ts topo", "bun lt/aidlc-graph.ts topo", "bun .claude/tools/aidlc-linked.ts topo",
    "bun .claude/tools/aidlc-missing.ts topo", "bun .claude/tools/other.ts", "bun .claude/tools/sub/aidlc-graph.ts topo",
    "bun ../p/.claude/tools/aidlc-graph.ts topo", "bun ./.claude/tools/aidlc-graph.ts topo", "bun .claude/tools/../tools/aidlc-graph.ts topo",
    "bun {P}/plink/.claude/tools/aidlc-graph.ts topo", "BUN.EXE .claude/tools/aidlc-graph.ts topo", "bun.exe .claude/tools/aidlc-graph.ts topo",
    "Bun .claude/tools/aidlc.ts status", "/usr/bin/bun .claude/tools/aidlc-graph.ts topo", "/usr/bin/bun .claude/tools/aidlc.ts status",
    "env bun .claude/tools/aidlc-graph.ts topo", "X=1 bun .claude/tools/aidlc-graph.ts topo", "PATH=x bun .claude/tools/aidlc-graph.ts topo",
    "xargs bun .claude/tools/aidlc-graph.ts topo", "bun", "bun -e 'x'", "bun test", "bun run build", "bun run", "bun run run .claude/tools/aidlc.ts status",
    "bun --watch .claude/tools/aidlc-graph.ts topo", "bun .claude/tools/Aidlc-graph.ts topo", "bun .claude/tools/aidlc-.ts topo",
    "bun .claude/tools/aidlc-graph.ts", "bun .claude/tools/aidlc-graph.ts topo > out.txt", "bun .claude/tools/aidlc-graph.tsx topo",
    "bun '' .claude/tools/aidlc-graph.ts topo", "bun .claude/tools/aidlc-graph.ts topo && bun .claude/tools/aidlc-state.ts approve",
    "node .claude/tools/aidlc-graph.ts topo", "bunx .claude/tools/aidlc-graph.ts topo",
]
MI_WRITES = [
    "rm a.txt", "rm *.txt", "rm $X", "cp a.txt b.txt", "touch {P}/out/x", "touch x", "sed -i s/a/b/ a.txt", "tee b.txt", "mv a.txt b.txt", "mkdir d",
    "npm test", "node -e 'x'", "node x.js", "python3 -c x", "python3 x.py", "sh run.sh", "./run.sh", "bash -c 'ls'", "eval ls", "source x", ". x",
    "x.sh", "run.bat", "tool.PS1", "dd if=a of=b", "truncate -s 0 a.txt", "install a b", "perl -pi -e s/a/b/ a.txt", "perl x.pl", "unlink a.txt",
    "exec ls", "busybox ls", "deno eval x", "ruby -e x", "php -r x", "ls > $X", "rm -- a.txt", "rm a?.txt", "rm `x`", "RM a.txt", "/bin/rm a.txt",
    "env rm a.txt", "rm", "touch", "cp a.txt {P}/out/b.txt", "mv {P}/out/a {P}/out/b", "tee {P}/out/x < a.txt", "python3 -m http.server",
    "node --print x", "bun -p x", "ruby x.rb -c", "zsh", "pwsh -File x.ps1", "cmd /c dir", "fish -c ls", "ksh x", "dash x",
]
MI_DYNAMIC = [
    "echo $HOME", "echo `ls`", "cat <(ls)", "echo $(aidlc status)", "echo '$HOME'", "echo \"$AIDLC\"", "echo $x aidlcx", "echo $x my-aidlc run",
    "PATH=x ls", "export PATH=x; ls", "ls\r", "ls \\\n -la", "echo a \\> b", "ls\u00a0-la", "cat a.txt\u000c", "echo a \\; b", "echo a \\& b",
    "echo \\| b", "echo a \\< b", "echo a\\ b", "ls\t-la", "ls\n-la", "echo \u2028", "echo '\\>'", "echo \"a\\\nb\"", "",  " ", "#", "ls # aidlc",
]
MI_POWERSHELL = [
    "Get-Content a.txt", "get-content a.txt", "Get-ChildItem", "gc a.txt", "Get-Content a.txt | Select-Object -First 1", "Set-Location {P}/p",
    "sl {P}/p", "sl -Path {P}/p", "Set-Location -LiteralPath {P}/p", "Set-Location -literalpath {P}/p x", "chdir {P}/p", "cd {P}/p",
    "cd -Path {P}/p", "Set-Location {P}/p/src", "C:\\Tools\\cat.exe a", ".\\aidlc.cmd status", "aidlc.cmd status", "aidlc.cmd engine now",
    "aidlc.cmd engine log decision --stage code-generation --checkpoint plan-approval", "aidlc.cmd engine config set guard.review-freeze on",
    "aidlc.cmd status 'a\"b'", "aidlc.cmd status ''", "aidlc.cmd status 'a&b'", "aidlc.cmd status 'a|b'", "aidlc.cmd status 'a b'",
    "aidlc.cmd engine state approve", "AIDLC.CMD status", "& aidlc status", "aidlc status", "aidlc engine orchestrate next", "aidlc.exe status",
    "AIDLC status", "aidlc park", "aidlc.cmd park", "Get-Content $x", "git status 2>$null", "git status", "bun .claude/tools/aidlc-graph.ts topo",
    "bun .claude\\tools\\aidlc-graph.ts topo", "Get-Content a.txt > b.txt", "Write-Output hi", "Test-Path a.txt", "Select-String x a.txt",
    "C:\\Tools\\Get-Content.exe a", "./Get-Content a.txt", "Get-Content.exe a.txt", "env Get-Content a.txt", "Remove-Item a.txt",
    "Set-Content a.txt x", "rm a.txt", "D:\\aidlc.cmd status", ".claude\\tools\\aidlc.cmd status", "./aidlc status", "./aidlc.cmd status", "sl",
    "Set-Location", "Set-Location -Path", "sl {P}/p x", "sort a.txt", "cat a.txt", "ls ; Get-Content a.txt", "Get-Content a.txt ; rm a.txt",
    "aidlc.cmd status ; Get-ChildItem", "Format-List", "Measure-Object", "Resolve-Path a.txt", "Out-String", "out-file b.txt", "SL {P}/p",
    "set-location '{P}/p'", "& 'Get-Content' a.txt", "Get-Content 'a b.txt'", "aidlc.cmd config flags --clear-bypass AIDLC_DISABLE_SENSORS",
]
MI_CWDS = ["{P}/p", "{P}/p", "{P}/p", "{P}/p/src", "{P}"]

for pool in [MI_READS, MI_GIT, MI_CD, MI_NATIVE, MI_BUN, MI_WRITES, MI_DYNAMIC]:
    for command in pool:
        mi_case("Bash", {"command": command}, record="none", gate=("code-generation", "?"), unattended=False)
        for _ in range(max(1, scale // 3)):
            mi_case("Bash", {"command": command}, hint=mi.random() < 0.08, cwd=mi.choice(MI_CWDS))
for command in MI_NATIVE + MI_BUN:
    # The person has spoken: with the work parked, and with an unattended driver.
    mi_case("Bash", {"command": command}, record="turn", gate=(mi.choice(["code-generation", "build"]), mi.choice(["?", "-"])), unattended=False)
    mi_case("Bash", {"command": command}, record="turn", unattended=True)
for command in MI_BUN:
    mi_case("Bash", {"command": command}, layout=mi.choice(["harness-link", "bare"]))
    mi_case("Bash", {"command": command}, cwd="{P}/p/.claude/tools")
for command in MI_POWERSHELL:
    mi_case("Bash", {"command": command}, hint=True, record="none", gate=("code-generation", "?"), unattended=False)
    for _ in range(max(1, scale // 3)):
        mi_case("Bash", {"command": command}, hint=mi.random() < 0.8, cwd=mi.choice(MI_CWDS))
for _ in range(scale * 60):
    pools = [MI_READS, MI_GIT, MI_CD, MI_NATIVE, MI_BUN, MI_WRITES, MI_DYNAMIC]
    command = mi.choice(mi.choice(pools))
    for _ in range(mi.randrange(1, 3)):
        command += mi.choice([" && ", "; ", " | ", " || ", "\n", " & "]) + mi.choice(mi.choice(pools))
    mi_case("Bash", {"command": command}, hint=mi.random() < 0.05, cwd=mi.choice(MI_CWDS))
for tool, input_ in [
    ("Write", {"file_path": "{P}/p/src/x.ts", "content": "x"}), ("Write", {"file_path": "src/x.ts"}), ("Edit", {"file_path": "/abs/x"}),
    ("MultiEdit", {"file_path": "a", "path": "b", "paths": ["c", "", 1, None, "{P}/out/d"]}), ("NotebookEdit", {"notebook_path": "n.ipynb"}),
    ("NotebookEdit", {"notebook_path": "n.ipynb", "file_path": "f", "path": "p"}), ("Write", {}), ("Write", None), ("Write", {"file_path": ""}),
    ("Write", {"file_path": 3}), ("Write", {"paths": "x"}), ("Write", {"paths": []}), ("Read", {"file_path": "a"}), ("Task", {"prompt": "x"}),
    ("Bash", {}), ("Bash", None), ("Bash", {"command": 3}), ("Bash", {"command": None}), ("bash", {"command": "ls"}), ("write", {"file_path": "a"}),
    ("Write", {"file_path": "../x"}), ("Write", {"file_path": "~/x"}), ("Write", {"file_path": "a/../b/./c"}), ("Edit", {"file_path": "{P}/p/a.txt"}),
    ("Bash", {"command": "ls", "file_path": "a"}), ("", {"file_path": "a"}), ("WebFetch", {"url": "x"}),
]:
    for cwd in ["{P}/p", "{P}/p/src", "{P}"]:
        mi_case(tool, input_, cwd=cwd, hint=mi.random() < 0.2)

# The edges a mutation sweep asked for.
for stage, box, other in [("code-generation", "-", "?"), ("code-generation", "x", "?"), ("build", "?", "?"), ("code-generation", "?", "?")]:
    mi_case("Bash", {"command": "aidlc engine orchestrate report --stage code-generation --result approved"}, gate=(stage, box), other=other)
for command in [
    "git diff -o x", "git status -o", "git -o status", "sort -o", "aidlc x flags --clear-bypass AIDLC_DISABLE_SENSORS",
    "aidlc engine flags --clear-bypass AIDLC_DISABLE_SENSORS", "aidlc x config set guard.review-freeze on",
    "aidlc engine config unset guard.review-freeze on", "aidlc engine x set guard.review-freeze on",
    "aidlc engine config set guard.review-freeze on --json", "aidlc engine config set plan-approval strict",
    "aidlc engine config set guard-policy strict extra",
]:
    for record in ["none", "turn"]:
        mi_case("Bash", {"command": command}, record=record, gate=("code-generation", "?"), unattended=False)
for command in MI_NATIVE:
    if " config " in command or " intent " in command or " jump " in command:
        mi_case("Bash", {"command": command}, record="used", gate=("code-generation", "?"), unattended=False)
        mi_case("Bash", {"command": command}, record="used", unattended=True)
for command in MI_BUN:
    for layout in ["no-tools", "tool-folders", "project-link"]:
        mi_case("Bash", {"command": command}, layout=layout, record="none", gate=("code-generation", "?"), unattended=False)
    mi_case("Bash", {"command": command.replace(".claude/tools/", "{P}/plink/.claude/tools/")}, layout="project-link", cwd="{P}/plink")
for command, layout, cwd, hint in [
    ("bun .claude/tools/aidlc-graph.ts topo -r x", "plain", "{P}/p", False), ("bun .claude/tools/aidlc-graph.ts topo --require=x", "plain", "{P}/p", False),
    ("bun .claude/tools/aidlc-graph.ts topo --preload=x", "plain", "{P}/p", False), ("bun -/../.claude/tools/aidlc-graph.ts topo", "plain", "{P}/p", False),
    ("bun .claude/tools/xaidlc-graph.ts topo", "odd", "{P}/p", False), ("bun .claude/tools/aidlc-graph.tsx topo", "odd", "{P}/p", False),
    ("bun aidlc-graph.ts topo", "plain", "{P}/p/.claude/tools", False), ("bun ./aidlc.ts status", "plain", "{P}/p/.claude/tools", False),
    ("bun ../.claude/tools/aidlc-graph.ts topo", "plain", "{P}/p/src", False), ("bun '' topo", "plain", "{P}/p/.claude/tools/aidlc-graph.ts", False),
    ("bun '' status", "plain", "{P}/p/.claude/tools/aidlc.ts", False), ("bun '' topo", "tool-folders", "{P}/p/.claude/tools/aidlc-graph.ts", False),
    ("./cat a.txt", "plain", "{P}/p", True), ("bin/git status", "plain", "{P}/p", True), ("cd.exe {P}/p", "plain", "{P}/p", True),
    ("SL.EXE {P}/p", "plain", "{P}/p", True), ("Set-Location.exe {P}/p", "plain", "{P}/p", True), ("rm src\\a.txt", "plain", "{P}/p", True),
    ("tee src\\b.txt", "plain", "{P}/p", True), ("sl {P}/p\r", "plain", "{P}/p", True), ("sl\u000b{P}/p", "plain", "{P}/p", True),
    ("sl {P}/p \u000c", "plain", "{P}/p", True), ("sl\t{P}/p", "plain", "{P}/p", True), ("cd -Path {P}/p", "plain", "{P}/p", False),
    ("cd -literalpath {P}/p", "plain", "{P}/p", False), ("cd p", "plain", "{P}/p", False), ("cd \\\n{P}/p", "plain", "{P}/p", False),
    ("cd {P}/p\\\n", "plain", "{P}/p", False), ("cd ''", "plain", "{P}/p", False), ("cd ''", "plain", "{P}", False),
    ("sl {P}/p", "plain", "{P}/p", False), ("chdir {P}/p", "plain", "{P}/p", False), ("set-location {P}/p", "plain", "{P}/p", False),
    ("cd '{P}/q[x]'", "odd", "{P}/q[x]", False), ("cd '{P}/q{x}'", "odd", "{P}/q{x}", False), ("cd '{P}/q*'", "odd", "{P}/q*", False),
    ("cd '{P}/q?'", "odd", "{P}/q?", False), ("cd {P}/out", "odd", "{P}/out", False), ("cd {P}/missing", "plain", "{P}/missing", False),
    ("cd {P}/p/a.txt", "plain", "{P}/p/a.txt", False), ("cd {P}/p/src", "project-link", "{P}/plink/src", False),
    ("cd {P}/plink/src", "project-link", "{P}/plink/src", False), ("rm a.txt *.md", "plain", "{P}/p", False), ("rm a.txt b?.txt", "plain", "{P}/p", False),
    ("bun .. topo", "plain", "{P}/p/.claude/tools/aidlc-graph.ts/x", False), ("cd {P}/p\\\n", "odd", "{P}/p\n", False),
    ("rm a.txt '$x'", "plain", "{P}/p", False), ("rm a.txt '`x`'", "plain", "{P}/p", False), ("rm a.txt 'b c.txt'", "plain", "{P}/p", False),
]:
    mi_case("Bash", {"command": command}, hint=hint, layout=layout, cwd=cwd, record="none", gate=("code-generation", "?"), unattended=False)
for command in ["cd {P}/plink", "cd {P}/p", "aidlc config flags --clear-bypass AIDLC_DISABLE_SENSORS --project-dir {P}/plink",
                "aidlc config flags --clear-bypass AIDLC_DISABLE_SENSORS --project-dir {P}/p", "touch {P}/plink/x", "touch {P}/p/x"]:
    for cwd in ["{P}/plink", "{P}/p"]:
        mi_case("Bash", {"command": command}, layout="project-link", cwd=cwd)

# Where a write target lies: outside the project, a stage's own record output,
# a person's answer text, the stage's diary, the composer's proposal.
MT_ENGINE = MI_INTENTS + "/.aidlc-engine"
MT_TARGETS = [
    "{P}/p/src/a.txt", "{P}/p/src/new.txt", "{P}/p/src/new/deep.txt", "{P}/out/x", "{P}/out", "{P}", "{P}/p", "{P}/p/", "/nonexistent-aidlc-oracle/x",
    "{P}/inlink/x", "{P}/inlink", "{P}/dangling/x", "{P}/dangling", "{P}/p/outlink/x", "{P}/p/outlink", "{P}/p/lnk/a.txt", "{P}/p/../out/x",
    "{P}/p/src/../../out/x", "src/a.txt", "p/src/a.txt", "out/x", "{P}/pp/x", "{P}/p/src/a.txt/x", "{P}/out/a.txt/x", "",
] + ["{P}/" + rel for rel in [
    MI_RECORD + "/construction/code-generation/memory.md", MI_RECORD + "/construction/code-generation/other.md",
    MI_RECORD + "/construction/code-generation/sub/memory.md", MI_RECORD + "/construction/code-generation",
    MI_RECORD + "/construction/build/memory.md", MI_RECORD + "/aidlc-state.md", MI_RECORD + "/sub/aidlc-state.md", MI_RECORD + "/audit/x.md",
    MI_RECORD + "/x/audit", MI_RECORD + "/auditx/y.md", MI_RECORD + "/.aidlc-engine/answer-text/a.txt",
    MI_RECORD + "/.aidlc-engine/answer-text/sub/b.txt", MI_RECORD + "/.aidlc-engine/answer-text", MI_RECORD + "/.aidlc-engine/answer-text/new.txt",
    MI_RECORD + "/.aidlc-engine/other/a.txt", MI_RECORD + "/.aidlc-engine/answer-textx/a.txt", MI_RECORD + "/inception/req.md",
    MI_RECORD + "/inception/new.md", MI_RECORD, MI_INTENTS + "/intents.json", MI_INTENTS + "/x/intents.json", MT_ENGINE + "/composer-proposal.json",
    MT_ENGINE + "/composer-proposal.json/x", MT_ENGINE + "/other.json", MT_ENGINE + "/answer-text/a.txt", MI_INTENTS + "/construction/code-generation/memory.md",
    MI_INTENTS + "/other/construction/code-generation/memory.md", "p/aidlc/spaces", "p/aidlc/spaces/x", "p/aidlc/spaces/..x", "p/aidlc/spaces/..",
    "p/aidlc/x.md", "p/aidlc/spaces/other/intents/r/construction/code-generation/memory.md", "p/aidlc/spaces/default/memory/team.md",
    MI_RECORD + "/construction/code-generation/../code-generation/memory.md", MI_RECORD + "/construction//code-generation/memory.md",
]]
# No target differs from a file in the tree by case alone: whether the two are one file is the host's filesystem's to say.
MT_THROUGH_LINK = [target.replace("{P}/p/", "{P}/plink/") for target in MT_TARGETS if target.startswith("{P}/p/")] + ["{P}/plink", "{P}/toplink/x"]
MT_DIARY = MI_RECORD + "/construction/code-generation/memory.md"
MT_ANSWER = MI_RECORD + "/.aidlc-engine/answer-text/a.txt"
MT_PROPOSAL = MT_ENGINE + "/composer-proposal.json"


def mt_case(record=True, present=(), links=(), names=(), extra=None, intents=True, project="p"):
    files = {"p/src/a.txt": "a\n", "out/a.txt": "a\n"}
    if intents:
        files[MI_INTENTS] = None
    if record:
        files[MI_RECORD + "/aidlc-state.md"] = mi_state("code-generation", "?", None)
        files[MI_RECORD + "/inception/req.md"] = "r\n"
    for rel in present:
        files[rel] = "x\n"
    files.update(extra or {})
    add("mutation_target", targets=MT_TARGETS + (MT_THROUGH_LINK if project != "p" else []), files=files,
        links=[list(link) for link in links], names=[list(name) for name in names], project=project, harness=".claude")


MT_OUTSIDE_LINKS = [("inlink", "p/src"), ("dangling", "nowhere"), ("p/outlink", "../out"), ("p/lnk", "src")]
for record in [True, False]:
    mt_case(record)
    mt_case(record, links=MT_OUTSIDE_LINKS)
    mt_case(record, present=[MT_DIARY, MT_ANSWER, MT_PROPOSAL, MI_INTENTS + "/construction/code-generation/memory.md", MT_ENGINE + "/answer-text/a.txt"],
            links=MT_OUTSIDE_LINKS)
# A second name for the file, and a link in its place or on the way to it.
mt_case(names=[(MT_DIARY, "p/src/a.txt"), (MT_ANSWER, "p/src/a.txt"), (MT_PROPOSAL, "p/src/a.txt"), (MI_RECORD + "/inception/new.md", "out/a.txt")])
mt_case(links=[(MT_DIARY, "../../inception/req.md"), (MT_ANSWER, "../../inception/req.md"), (MT_PROPOSAL, "nowhere")])
mt_case(links=[(MI_RECORD + "/construction", "inception"), (MI_RECORD + "/.aidlc-engine", "inception"), (MT_ENGINE, "../../../../../out")])
mt_case(links=[(MI_RECORD + "/construction/code-generation", "../inception"), (MI_RECORD + "/.aidlc-engine/answer-text", "../inception")])
mt_case(record=False, links=[("p/aidlc", "../out")], intents=False)
mt_case(record=False, links=[("p/aidlc/spaces", "../../out"), ("inlink", "p")], intents=False)
mt_case(extra={MT_DIARY: None, MT_ANSWER: None, MT_PROPOSAL: None})
# A file where a folder is expected: the path goes through it.
mt_case(extra={MI_RECORD + "/construction": "x\n", MI_RECORD + "/.aidlc-engine": "x\n", MT_ENGINE: "x\n"})
# The project named through a link to it; no records folder at all; a link under the answer-text folder.
for record in [True, False]:
    mt_case(record, links=[("plink", "p"), ("toplink", "p/src")] + MT_OUTSIDE_LINKS, project="plink",
            present=[MT_DIARY, MT_ANSWER, MT_PROPOSAL] if record else [])
mt_case(record=False, intents=False)
mt_case(links=[(MI_RECORD + "/.aidlc-engine/answer-text/sub", "../../inception"), (MI_RECORD + "/construction/code-generation/sub", "../../inception")])
# Two records and no cursor: no piece of work is selected.
mt_case(extra={MI_INTENTS + "/260106-other/aidlc-state.md": mi_state("build", "-", None)}, present=[MT_DIARY, MT_ANSWER])
mt_case(extra={MI_INTENTS + "/260106-other/aidlc-state.md": mi_state("build", "-", None), MI_INTENTS + "/active-intent": "260105-add-login\n"},
        present=[MT_DIARY, MT_ANSWER])

# --- Source listings (focus-evidence) ---------------------------------------
#
# The text a source snapshot holds, read and written: rows that are a listing
# and rows that are not, listings given as pairs with keys and entries of
# every shape, and what changed between two of them.

SL_HEX = "0123456789abcdef"


def sl_oid(width=None):
    return "".join(rng.choice(SL_HEX) for _ in range(width or rng.choice([40, 40, 64])))


SL_MODES = ["100644", "100755", "120000", "160000", "000000"]
SL_BAD_MODES = ["10064", "1006444", "10064a", "１００６４４", "", " 00644", "+00644"]
SL_REPOS = ["", "", "", "api", "web-app", "a.b", "A_1"]
SL_BAD_REPOS = [".", "..", "-x", "a/b", "a b", "é", "a\\b"]
SL_PATHS = [
    "src/a.ts", "README.md", "a\tb", "a\nb", "a\rb", "a\\b", "a\\tb", "dir/ünï.rs", "😀/x", "\uffee", "\ufb01le", " ",
    "src/A.ts", "src/a.ts ", "x/" + "y/" * 6 + "z", ".git", "..", "a\u2028b", "Z", "z", "é", "e\u0301",
]


def sl_bad_oid():
    return rng.choice([
        sl_oid(39), sl_oid(41), sl_oid(63), sl_oid(65), sl_oid(40).upper(), "g" + sl_oid(39), "", sl_oid(40) + " ",
        " " + sl_oid(40), sl_oid(20) + " " + sl_oid(19),
    ])


def sl_encode(value):
    return value.replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n").replace("\r", "\\r")


def sl_row(repo=None, path=None, mode=True, oid=None):
    repo = rng.choice(SL_REPOS) if repo is None else repo
    path = rng.choice(SL_PATHS) if path is None else path
    fields = [sl_encode(repo), sl_encode(path)]
    if mode is True:
        fields.append(rng.choice(SL_MODES))
    elif mode:
        fields.append(mode)
    fields.append(sl_oid() if oid is None else oid)
    return "\t".join(fields)


def sl_rows(count, legacy=0.2):
    seen, rows = set(), []
    while len(rows) < count:
        repo, path = rng.choice(SL_REPOS), rng.choice(SL_PATHS)
        if (repo, path) in seen:
            continue
        seen.add((repo, path))
        rows.append(sl_row(repo, path, mode=rng.random() >= legacy))
    return rows


def sl_text(rows):
    return "".join(row + "\n" for row in rows)


add("source_listing_parse", text="")
add("source_listing_parse", text="\n")
for count in [1, 1, 2, 3, 5, 8, 13]:
    for legacy in [0.0, 0.2, 1.0]:
        rows = sl_rows(count, legacy)
        add("source_listing_parse", text=sl_text(rows))
        add("source_listing_parse", text=sl_text(sorted(rows)))
        # The last row without its line feed, an empty row, a carriage return before each line feed.
        add("source_listing_parse", text=sl_text(rows)[:-1])
        add("source_listing_parse", text=sl_text(rows) + "\n")
        add("source_listing_parse", text="\n" + sl_text(rows))
        add("source_listing_parse", text=sl_text(rows).replace("\n", "\r\n"))
        # The same path twice: with the same entry, and with another.
        add("source_listing_parse", text=sl_text(rows + [rows[0]]))
        add("source_listing_parse", text=sl_text(rows + [rows[0].rsplit("\t", 1)[0] + "\t" + sl_oid()]))
# One row that is not a row of a listing, alone and among good ones.
SL_FAULTS = (
    [sl_row(repo=repo) for repo in SL_BAD_REPOS]
    + [sl_row(mode=mode) for mode in SL_BAD_MODES]
    + [sl_row(oid=sl_bad_oid()) for _ in range(12)]
    + [sl_row(mode=False, oid=sl_bad_oid()) for _ in range(8)]
    + [
        sl_row(path=""),
        sl_row(repo="api", path=""),
        "\t".join(["", "a"]),
        "\t".join(["a"]),
        "",
        sl_row() + "\t",
        sl_row() + "\t" + sl_oid(),
        "\t" + sl_row(),
        "api\tsrc/a\tb\t100644\t" + sl_oid(),
        "\\x\ta\t100644\t" + sl_oid(),
        "\ta\\x\t100644\t" + sl_oid(),
        "\ta\\\t100644\t" + sl_oid(),
        "api\\\ta\t100644\t" + sl_oid(),
        "\ta\\\\\t100644\t" + sl_oid(),
        "\ta\\\\\\\t100644\t" + sl_oid(),
        "\ta\\\\t\t100644\t" + sl_oid(),
        "\ta\\T\t100644\t" + sl_oid(),
        "\ta\\0b\t100644\t" + sl_oid(),
        "\ta\x00b\t100644\t" + sl_oid(),
        "\t\x00\t" + sl_oid(),
        "a\x00\tb\t100644\t" + sl_oid(),
        "\x00\tb\t100644\t" + sl_oid(),
        "\ta b\t100644 " + sl_oid(),
        "\ta\t100644\t" + sl_oid() + "\r",
        " \ta\t100644\t" + sl_oid(),
        "\ta\t100644\t" + sl_oid(40) + sl_oid(24),
        "\ta\t" + sl_oid(40) + "\t" + sl_oid(40),
        "\ta\t\t" + sl_oid(40),
    ]
)
for fault in SL_FAULTS:
    add("source_listing_parse", text=fault + "\n")
    good = sl_rows(3)
    at = rng.randrange(4)
    add("source_listing_parse", text=sl_text(good[:at] + [fault] + good[at:]))
for _ in range(40 * scale):
    add("source_listing_parse", text=char_fuzz(sl_text(sl_rows(rng.randint(1, 4))), rng.randint(1, 3)))


def sl_key(wild=0.0):
    if rng.random() < wild:
        return rng.choice([
            "src/a.ts", "\x00", "api\x00", "\x00a\x00b", "api\x00src\x00a", ".\x00a", "..\x00a", "a b\x00c", "-x\x00a", "",
            "é\x00a", "a/b\x00c",
        ])
    return rng.choice(SL_REPOS) + "\x00" + rng.choice(SL_PATHS)


def sl_entry(wild=0.0, oid=None):
    oid = oid or sl_oid()
    if rng.random() < wild:
        return rng.choice([
            "100644  " + oid, "100644\t" + oid, "100644 " + oid.upper(), oid + " ", " " + oid, "", "100644", "10064 " + oid,
            "100644 " + oid + " ", sl_bad_oid(), "１００６４４ " + oid, "100644 " + oid[:-1],
        ])
    return rng.choice(SL_MODES) + " " + oid if rng.random() < 0.75 else oid


def sl_pairs(count, wild=0.0):
    return [[sl_key(wild), sl_entry(wild)] for _ in range(count)]


add("source_listing", before=[], after=[])
for _ in range(30 * scale):
    before = sl_pairs(rng.randint(0, 7))
    after = []
    for key, entry in before:
        oid = entry.split(" ")[-1]
        roll = rng.random()
        if roll < 0.2:
            continue
        if roll < 0.45:
            after.append([key, entry])
        elif roll < 0.6:
            # The same content: under another mode, with a mode gained or lost.
            after.append([key, rng.choice(SL_MODES) + " " + oid])
        elif roll < 0.75:
            after.append([key, oid])
        else:
            after.append([key, sl_entry()])
    after += sl_pairs(rng.randint(0, 3))
    rng.shuffle(after)
    add("source_listing", before=before, after=after)
# Keys and entries that are not ones: the first the writer meets is the one it names.
for _ in range(30 * scale):
    add("source_listing", before=sl_pairs(rng.randint(1, 5), wild=0.3), after=sl_pairs(rng.randint(0, 5), wild=0.3))
# A key given twice keeps its first place and its last entry.
for _ in range(4 * scale):
    pairs = sl_pairs(4)
    add("source_listing", before=pairs + [[pairs[0][0], sl_entry()]], after=[[pairs[1][0], sl_entry(wild=1.0)]] + pairs)
# Listings of every size, in any order; and two listings that say the same in different words.
for _ in range(15 * scale):
    rows = sl_rows(rng.randint(1, 12), rng.random())
    rng.shuffle(rows)
    add("source_listing_parse", text=sl_text(rows))
for _ in range(10 * scale):
    before = [[rng.choice(SL_REPOS) + "\x00" + path, sl_entry()] for path in rng.sample(SL_PATHS, rng.randint(1, 6))]
    after = []
    for key, entry in before:
        oid = entry.split(" ")[-1]
        # A mode gained or lost is the same content; a mode changed is not, and is rare here.
        after.append([key, entry if rng.random() < 0.5 else (oid if " " in entry else rng.choice(SL_MODES) + " " + oid)])
    rng.shuffle(after)
    add("source_listing", before=before, after=after)
    add("source_listing", before=after, after=before + ([[sl_key(), sl_entry()]] if rng.random() < 0.3 else []))

# --- The source walk (focus-evidence) ---------------------------------------
#
# A project laid out under a scratch root and walked: what is source, what is
# left out by name, what a link leads to, what the registry adds and removes,
# where the walk stops. No walked path or file content holds an engine's name
# unless the case is about that: the fingerprint is taken over them.

# The names that carry an engine's, in pieces: upstream's are part of what it hashes, and the answer of the other
# engine is taken under the same ones. A path names the registry file as `{R}`.
SW_NAMES_OF = [["ai", "dlc-filesystem-source-v2"], ["ai", "dlc-workspace-source-v2"], [".ai", "dlc-source-paths.json"]]
SW_REGISTRY = "p/{R}"
SW_MANIFEST = '{"name": "claude"}\n'


def sw(files=None, hexes=None, execs=(), links=(), fifos=(), repos=(), dotnet=True, env=None, project="p"):
    add("source_walk", files=files or {}, hex=hexes or {}, exec=list(execs), links=[list(link) for link in links],
        fifos=list(fifos), repos=list(repos), dotnet=dotnet, env=env or {}, project=project, names=SW_NAMES_OF)


def sw_hex(text):
    return text.encode("latin-1").hex()


def sw_registry(paths=None, exclude=None, **more):
    body = {"version": 1}
    if paths is not None:
        body["paths"] = paths
    if exclude is not None:
        body["exclude"] = exclude
    body.update(more)
    return json.dumps(body)


SW_PLAIN = {
    "p/src/main.ts": "export const a = 1;\n",
    "p/src/util/strings.ts": "export const b = 'x';\n",
    "p/README.md": "# Notes\n",
    "p/Makefile": "all:\n\techo ok\n",
    "p/LICENSE": "MIT\n",
    "p/empty.txt": "",
    "p/docs/guide.md": "one\ntwo\n",
}
sw()
sw({"p": None})
sw(SW_PLAIN)
sw(SW_PLAIN, execs=["p/src/main.ts", "p/Makefile"])
sw({"p/a": "1", "p/B": "2", "p/a.b": "3", "p/a-b": "4", "p/a_b": "5", "p/Z/z": "6", "p/é.ts": "7", "p/😀.ts": "8", "p/\uffee": "9",
    "p/ b": "10", "p/b ": "11", "p/a\tb.ts": "12", "p/dir/a\nb": "13", "p/x\\y": "14"})
# Line endings: CRLF text is read as LF text; a lone CR, a NUL, or too many control characters are not text.
SW_ENDINGS = {
    "p/crlf.txt": sw_hex("one\r\ntwo\r\n"),
    "p/lf.txt": sw_hex("one\ntwo\n"),
    "p/mixed.txt": sw_hex("one\r\ntwo\nthree\r\n"),
    "p/lonecr.txt": sw_hex("one\rtwo\r\n"),
    "p/endcr.txt": sw_hex("one\r\ntwo\r"),
    "p/nul.bin": sw_hex("a\x00b\r\n"),
    "p/controls.bin": sw_hex("\x01\x02\x03\r\n"),
    "p/fewcontrols.txt": sw_hex("x" * 300 + "\x01\x02\r\n"),
    "p/manycontrols.txt": sw_hex("x" * 300 + "\x01\x02\x03\r\n"),
    "p/eofmark.txt": sw_hex("x" * 130 + "\x01\r\n\x1a"),
    "p/eofmark2.txt": sw_hex("x" * 130 + "\x01\x02\r\n\x1a"),
    "p/onlycrlf.txt": sw_hex("\r\n"),
    "p/del.txt": sw_hex("x" * 130 + "\x7f\x7f\r\n"),
    "p/tabs.txt": sw_hex("a\tb\x08\x1b\x0c\r\n"),
    "p/high.bin": bytes(range(128, 256)).hex() + sw_hex("\r\n"),
    "p/big.txt": sw_hex(("line of text\r\n" * 6000)),
    "p/bigcr.txt": sw_hex("y" * 65535 + "\r\n" + "tail\r\n"),
    "p/bigcr2.txt": sw_hex("y" * 65534 + "\r\n" + "tail\r\n"),
    "p/bigend.txt": sw_hex("y" * 65535 + "\r"),
    "p/bigbad.txt": sw_hex("y" * 65535 + "\rz\r\n"),
}
sw(hexes=SW_ENDINGS)
sw(hexes=SW_ENDINGS, env={"AIDLC_TEST_RAW_LINE_ENDINGS": "1"})
sw(hexes=SW_ENDINGS, env={"AIDLC_TEST_RAW_LINE_ENDINGS": "0"})
for name, content in SW_ENDINGS.items():
    sw({"p/keep.ts": "k\n"}, hexes={name: content}, execs=[name] if rng.random() < 0.3 else [])

# What is left out by name: directories that are never source, wherever they are; files an operating system, a
# coverage run or an editor leaves; and the same names where they are something else.
SW_HARD_DIRS = [".cache", ".codegraph", ".git", ".gradle", ".idea", ".mypy_cache", ".next", ".nuxt", ".pytest_cache", ".ruff_cache",
                ".tox", ".venv", ".vs", "DerivedData", "__pycache__", "node_modules", "venv"]
SW_HARD_FILES = [".DS_Store", ".coverage", ".coverage.host.1", "Thumbs.db", "desktop.ini", "a.swp", "a.swo", "a.swm", "a.swn",
                 "a.swq", "a.swl", "a.sw", "notes~", "~", "a.swp.ts", ".coverage2", "thumbs.db", "Desktop.ini", ".coveragerc"]
# (A `.git` below the root makes the directory around it an embedded repository: the next slice's.)
tree = dict(SW_PLAIN)
for name in SW_HARD_DIRS:
    tree[f"p/{name}/inside.ts"] = "x\n"
    if name != ".git":
        tree[f"p/src/{name}/deep/inside.ts"] = "x\n"
sw(tree)
for name in SW_HARD_DIRS:
    sw({"p/keep.ts": "k\n", f"p/{name}": "a file with that name\n", f"p/sub/{name}x/x.ts": "x\n",
        **({} if name == ".git" else {f"p/sub/{name}/x.ts": "x\n"})})
# (No two names of a tree differ only by case: a case-insensitive filesystem holds them as one. The names that are
# another's in another case are in the trees of one file each, below.)
tree, taken = dict(SW_PLAIN), set()
for name in SW_HARD_FILES:
    if name.lower() in taken:
        continue
    taken.add(name.lower())
    tree[f"p/{name}"] = "x\n"
    tree[f"p/src/{name}"] = "y\n"
sw(tree)
sw(tree, execs=["p/.DS_Store", "p/src/a.swp"])
for name in SW_HARD_FILES:
    sw({"p/keep.ts": "k\n", f"p/{name}": "x\n"})
    sw({"p/keep.ts": "k\n", f"p/{name}/inside.ts": "x\n"})
# `__pycache__`: flat compiled files are what the earlier walk recorded; anything else in it is not reproduced.
sw({"p/app.py": "x\n", "p/__pycache__/app.cpython-312.pyc": "c\n", "p/__pycache__/b.pyc": "d\n", "p/z.py": "z\n"})
sw({"p/app.py": "x\n", "p/__pycache__/app.pyc": "c\n", "p/pkg/__pycache__/m.pyc": "d\n", "p/pkg/m.py": "m\n"}, execs=["p/pkg/__pycache__/m.pyc"])
sw({"p/app.py": "x\n", "p/__pycache__/sub/app.pyc": "c\n"})
sw({"p/app.py": "x\n", "p/__pycache__": None})
sw({"p/app.py": "x\n", "p/real/app.pyc": "c\n"}, links=[("p/__pycache__", "real")])
sw({"p/app.py": "x\n", "p/__pycache__/app.pyc": "c\n"}, links=[("p/__pycache__/l.pyc", "app.pyc")])
sw({"p/app.py": "x\n", "p/__pycache__/app.pyc": "c\n", "p/.DS_Store": "d\n"}, env={"AIDLC_TEST_SOURCE_LEGACY_MAX_FILES": "1"})
sw({"p/app.py": "x\n", "p/__pycache__/app.pyc": "c\n", "p/.DS_Store": "d\n"}, env={"AIDLC_TEST_SOURCE_LEGACY_MAX_FILES": "2"})
# Names that commonly hold generated output: outside wherever they are, files with those names are not.
SW_CONDITIONAL = ["build", "coverage", "dist", "logs", "target", "tmp"]
tree = dict(SW_PLAIN)
for name in SW_CONDITIONAL:
    tree[f"p/{name}/out.js"] = "x\n"
    tree[f"p/src/{name}/out.js"] = "y\n"
    tree[f"p/pkg/{name}"] = "a file\n"
    tree[f"p/pkg2/{name}s/x.ts"] = "x\n"
sw(tree)
# Beside a .NET project file, and beside the manifest a package manager reads.
for project_file in ["App.csproj", "App.fsproj", "App.vbproj", "APP.CSPROJ", "App.csproj.user", "App.proj", "csproj"]:
    sw({f"p/svc/{project_file}": "<Project/>\n", "p/svc/bin/app.dll": "b\n", "p/svc/obj/x.o": "o\n", "p/svc/out/pub.dll": "p\n",
        "p/svc/Program.cs": "class P {}\n", "p/web/bin/www": "#!/usr/bin/env node\n", "p/web/out/adapter.ts": "x\n", "p/web/obj/a.ts": "x\n"})
    sw({f"p/svc/{project_file}": "<Project/>\n", "p/svc/bin/app.dll": "b\n", "p/svc/obj/x.o": "o\n", "p/svc/Program.cs": "class P {}\n"},
       dotnet=False)
sw({"p/App.csproj": "<Project/>\n", "p/bin/a.dll": "b\n", "p/bin/b.dll": "c\n", "p/obj/x.o": "o\n"}, dotnet=False,
   env={"AIDLC_TEST_SOURCE_LEGACY_MAX_FILES": "2"})
sw({"p/App.csproj": "<Project/>\n", "p/bin/a.dll": "b\n", "p/bin/b.dll": "c\n", "p/obj/x.o": "o\n"}, dotnet=False,
   env={"AIDLC_TEST_SOURCE_LEGACY_MAX_FILES": "3"})
sw({"p/App.csproj": "<Project/>\n", "p/real/a.dll": "b\n"}, links=[("p/bin", "real")])
sw({"p/App.csproj": "<Project/>\n", "p/real/a.dll": "b\n"}, links=[("p/bin", "real")], dotnet=False)
SW_MANIFESTS = [("composer.json", ["vendor"]), ("go.mod", ["vendor"]), ("Podfile", ["Pods"]), ("mix.exs", ["deps", "_build"]),
                ("pubspec.yaml", [".dart_tool"]), ("bower.json", ["bower_components"]), ("Gemfile", [".bundle"]),
                ("stack.yaml", [".stack-work"])]
SW_OWNED = sorted({owned for _, dirs in SW_MANIFESTS for owned in dirs})
for manifest, _ in SW_MANIFESTS + [("Composer.json", []), ("go.sum", []), ("podfile", [])]:
    tree = {f"p/pkg/{manifest}": "{}\n", "p/pkg/main.go": "package main\n"}
    for owned in SW_OWNED:
        tree[f"p/pkg/{owned}/dep/x.go"] = "x\n"
        tree[f"p/other/{owned}/dep/x.go"] = "y\n"
    sw(tree)
# The framework's own: the workspace, its hidden directory, the harness trees that announce themselves, the
# engine's settings files at the root, and the engine's directory of a record wherever a workspace is found.
SW_SHELL = {
    "p/aidlc/spaces/default/intents/r/aidlc-state.md": "# State\n",
    "p/.aidlc/x.json": "{}\n",
    "p/.claude/tools/data/harness.json": SW_MANIFEST,
    "p/.claude/skills/s.md": "s\n",
    "p/.cursor/tools/data/harness.json": '{"name": "  "}\n',
    "p/.cursor/rules/r.md": "r\n",
    "p/.kiro/steering/k.md": "k\n",
    "p/.other/tools/data/harness.json": '{"name": "other"}\n',
    "p/.other/x.ts": "x\n",
    "p/.Upper/tools/data/harness.json": '{"name": "upper"}\n',
    "p/..dots/tools/data/harness.json": '{"name": "dots"}\n',
    "p/.sp ace/tools/data/harness.json": '{"name": "space"}\n',
    "p/nodot/tools/data/harness.json": '{"name": "nodot"}\n',
    "p/.badjson/tools/data/harness.json": "{name}\n",
    "p/.noname/tools/data/harness.json": '{"title": "x"}\n',
    "p/.numname/tools/data/harness.json": '{"name": 5}\n',
    "p/.arr/tools/data/harness.json": '["name"]\n',
    "p/aidlc.settings.json": "{}\n",
    "p/aidlc.settings.local.json": "{}\n",
    "p/src/main.ts": "x\n",
}
sw(SW_SHELL)
sw({**SW_SHELL, "p/.big/tools/data/harness.json": '{"name": "big", "pad": "' + "x" * 66000 + '"}\n', "p/.big/x.ts": "x\n"})
sw({"p/src/main.ts": "x\n", "p/real/tools/data/harness.json": SW_MANIFEST, "p/real/x.ts": "x\n"}, links=[("p/.linked", "real")])
sw({"p/src/main.ts": "x\n", "p/.h/tools/data/x.json": SW_MANIFEST, "p/.h/x.ts": "x\n"}, links=[("p/.h/tools/data/harness.json", "x.json")])
sw({"p/src/main.ts": "x\n", "p/.h/tools/data/harness.json/x": "x\n", "p/.h/x.ts": "x\n"})
sw({"p/src/main.ts": "x\n", "p/aidlc": "a file named like the workspace\n", "p/.aidlc": "and like its hidden directory\n"})
sw({"p/src/main.ts": "x\n", "p/w/aidlc/spaces/s/intents/r/.aidlc-engine/cache.json": "{}\n",
    "p/w/aidlc/spaces/s/intents/r/.aidlc-sensors/x.json": "{}\n", "p/w/aidlc/spaces/s/intents/r/notes.md": "n\n",
    "p/w/aidlc/spaces/s/intents/r/deep/.aidlc-engine/x.json": "{}\n", "p/w/aidlc/spaces/s/other/r/.aidlc-engine/x.json": "{}\n",
    "p/w/aidlc/spaces/s/intents/.aidlc-engine/x.json": "{}\n", "p/w/x/spaces/s/intents/r/.aidlc-engine/x.json": "{}\n"})
sw({"p/src/main.ts": "x\n", "p/sub/aidlc.settings.json": "{}\n", "p/sub/z.ts": "z\n", "p/sub2/aidlc.settings.local.json": "{}\n"})

# The registry: paths that are source whatever they look like, and paths that are not.
SW_REGISTERED = {
    "p/src/main.ts": "x\n",
    "p/build/keep.bin": "k\n",
    "p/build/drop.bin": "d\n",
    "p/build/gen/deep.ts": "g\n",
    "p/dist/bundle.js": "b\n",
    "p/assets/logo.png": "png\n",
    "p/assets/raw/a.dat": "a\n",
    "p/cachedir/idx/1": "1\n",
    "p/cachedir/idx/2": "2\n",
    "p/cachedir/keep.ts": "k\n",
    "p/notes~": "n\n",
    "p/.DS_Store": "d\n",
}
SW_REGISTRIES = [
    sw_registry(),
    sw_registry([]),
    sw_registry(["build/keep.bin"]),
    sw_registry(["build"]),
    sw_registry(["build/gen", "dist/"]),
    sw_registry(["./build/keep.bin", "build\\gen\\deep.ts", "dist///"]),
    sw_registry(["notes~", ".DS_Store"]),
    sw_registry(["nowhere/x.bin", "build/nothing"]),
    sw_registry(["assets"], ["assets/raw"]),
    sw_registry(["assets/raw/a.dat"], ["assets"]),
    sw_registry(None, ["cachedir/idx"]),
    sw_registry(None, ["cachedir"]),
    sw_registry(["cachedir/keep.ts"], ["cachedir"]),
    sw_registry(["cachedir/idx/1"], ["cachedir", "assets/logo.png"]),
    sw_registry(None, ["src/main.ts", "nowhere"]),
    sw_registry(["build/keep.bin", "build/keep.bin", "build"], ["dist", "dist"]),
    sw_registry(None, None, paths_extra=["x"]),
    '{"version": 1.0, "paths": ["build/keep.bin"]}',
    '{"version": 1, "paths": null, "exclude": null}',
    '{"paths": ["build/keep.bin"]}',
    '{"version": 2, "paths": []}',
    '{"version": "1", "paths": []}',
    '{"version": 1, "paths": "build"}',
    '{"version": 1, "paths": ["build", 5]}',
    '{"version": 1, "exclude": {"a": 1}}',
    '{"version": 1, "paths": [null]}',
    "null", "5", "[]", '"text"', "", "{", "\ufeff" + sw_registry([]), "{}\n{}",
    sw_registry(["../x"]), sw_registry(["/abs/x"]), sw_registry(["a//b"]), sw_registry(["."]), sw_registry(["./"]), sw_registry([""]),
    sw_registry(["C:/x"]), sw_registry(["c:\\x"]), sw_registry(["a/./b"]), sw_registry(["a/../b"]), sw_registry(["//x"]),
    sw_registry(["a\u0000b"]), sw_registry(["x" * 4097]), sw_registry(["x" * 4096]), sw_registry(["build/keep.bin", "../x"]),
    sw_registry(None, ["../x"]), sw_registry(["../y"], ["../x"]), sw_registry(None, ["/abs"]), sw_registry(None, ["a//b"]),
    sw_registry(["aidlc/x"]), sw_registry([".aidlc/x"]), sw_registry([".claude/x"]), sw_registry([".kiro/x"]), sw_registry([".codex"]),
    sw_registry([".cursor/rules"]), sw_registry(["src/node_modules/x"]), sw_registry([".git/config"]), sw_registry(["a/__pycache__"]),
    sw_registry(["w/aidlc/spaces/s/intents/r/.aidlc-engine/x"]),
    sw_registry(None, [".claude", "node_modules"]), sw_registry([".Claude/x", "Node_modules/x"]),
    sw_registry(["build/keep.bin"] * 10001), sw_registry(["build/keep.bin"] * 10000),
]
for registry in SW_REGISTRIES:
    sw({**SW_REGISTERED, SW_REGISTRY: registry})
sw({**SW_REGISTERED, SW_REGISTRY: sw_registry([".h/x.ts"]), "p/.h/tools/data/harness.json": SW_MANIFEST, "p/.h/x.ts": "x\n"})
sw({**SW_REGISTERED, SW_REGISTRY: None})
sw({**SW_REGISTERED, "p/reg.json": sw_registry(["build/keep.bin"])}, links=[(SW_REGISTRY, "reg.json")])
sw({**SW_REGISTERED, SW_REGISTRY: sw_registry(["build/keep.bin"], padding="x" * (1024 * 1024))})
sw({**SW_REGISTERED, SW_REGISTRY: sw_registry(["build/keep.bin"], padding="x" * (1024 * 1024 - 60))})
# A registered path through links: inside, out and back, dangling, looping; and into what is left out.
SW_LINKED = {"p/src/main.ts": "x\n", "p/real/data/a.bin": "a\n", "p/build/keep.bin": "k\n", "out/ext/b.bin": "b\n", "out/back.txt": "o\n"}
for paths, links in [
    (["alias/data/a.bin"], [("p/alias", "real")]),
    (["alias/a.bin"], [("p/alias", "real/data")]),
    (["alias"], [("p/alias", "build")]),
    (["alias/keep.bin"], [("p/alias", "build")]),
    (["ext/b.bin"], [("p/ext", "../out/ext")]),
    (["ext"], [("p/ext", "../out/ext")]),
    (["round/src/main.ts"], [("p/round", "../out/in"), ("out/in", "../p")]),
    (["gone/x"], [("p/gone", "nowhere")]),
    (["gone"], [("p/gone", "nowhere")]),
    (["loop/x"], [("p/loop", "loop2"), ("p/loop2", "loop")]),
    (["self"], [("p/self", "self")]),
    (["alias/x.ts"], [("p/alias", "node_modules"), ("p/node_modules/x.ts", "../src/main.ts")]),
    (["alias/x"], [("p/alias", "aidlc")]),
    (["real/data/nothing/deeper"], []),
    (["real/data/a.bin/under"], []),
    (["chain/a.bin"], [("p/chain", "chain2"), ("p/chain2", "real/data")]),
]:
    sw({**SW_LINKED, SW_REGISTRY: sw_registry(paths), "p/aidlc/x": "x\n"}, links=links)

# Links: where each leads, and what is there.
SW_LINKS_BASE = {"p/src/main.ts": "x\n", "p/src/lib/a.ts": "a\n", "p/data.bin": "\x00\x01", "out/ext.ts": "e\n", "out/blob": "\x00b",
                 "out/notes": "plain text\n", "out/tree/x.ts": "x\n", "out/tree/y.dat": "\x00y", "out/tree/z": "text\n",
                 "out/tree/sub/Makefile": "all:\n", "out/tree/node_modules/m.js": "m\n", "out/tree/build/o.js": "o\n"}
for links in [
    [("p/l", "src/main.ts")],
    [("p/l", "src")],
    [("p/l", "src/lib"), ("p/m", "src/lib")],
    [("p/l", "./src/../src/main.ts")],
    [("p/src/up", "..")],
    [("p/src/self", ".")],
    [("p/l", "nowhere")],
    [("p/l", "../nowhere/x")],
    [("p/a", "b"), ("p/b", "a")],
    [("p/a", "a")],
    [("p/a", "b"), ("p/b", "c"), ("p/c", "src/main.ts")],
    [("p/a", "b"), ("p/b", "c"), ("p/c", "nowhere")],
    [("p/l", "../out/ext.ts")],
    [("p/l", "../out/blob")],
    [("p/l", "../out/notes")],
    [("p/l", "../out/tree")],
    [("p/l", "../out/tree"), ("p/m", "../out/tree")],
    [("p/l", "../out/tree"), ("out/tree/back", "../../p/src")],
    [("p/l", "../out/hop"), ("out/hop", "../p/src/main.ts")],
    [("p/l", "../out/hop"), ("out/hop", "../p/src")],
    [("p/l", "data.bin")],
    [("p/src/l", "../data.bin"), ("p/z", "src")],
    [("p/l", "/nowhere/abs")],
    [("p/build", "src")],
    [("p/node_modules", "src")],
    [("p/.git", "src")],
    [("p/l", "src/main.ts"), ("p/k", "l")],
    [("p/z", "src"), ("p/src/lib/zz", "../../src")],
    [("p/l", "..")],
    [("p/l", "../p")],
]:
    sw(SW_LINKS_BASE, links=links)
sw(SW_LINKS_BASE, links=[("p/l", "../out/tree")], execs=["out/tree/x.ts", "out/tree/z"])
sw({"p/a.ts": "x\n"}, links=[(f"p/l{n}", "a.ts") for n in range(5)], env={"AIDLC_TEST_SOURCE_MAX_SYMLINKS": "4"})
sw({"p/a.ts": "x\n"}, links=[(f"p/l{n}", "a.ts") for n in range(5)], env={"AIDLC_TEST_SOURCE_MAX_SYMLINKS": "5"})
# Named pipes: in the tree, and where a link leads.
sw({"p/a.ts": "x\n"}, fifos=["p/pipe", "p/sub/pipe2"])
sw({"p/a.ts": "x\n"}, fifos=["p/pipe", "out/pipe"], links=[("p/l", "pipe"), ("p/m", "../out/pipe")])
sw({"p/a.ts": "x\n"}, fifos=["p/build/pipe", "p/node_modules/pipe", "p/.DS_Store"])

# The limits, each one under and over; and values that are not a limit.
SW_MANY = {f"p/d{n}/f{m}.ts": "x\n" for n in range(3) for m in range(3)}
for name, values in [("AIDLC_TEST_SOURCE_MAX_ENTRIES", ["1", "3", "11", "12", "13", "0", "01", "abc", "1e3", " 5", "-1", "5.0", ""]),
                     ("AIDLC_TEST_SOURCE_MAX_DIRECTORIES", ["1", "3", "4", "5", "0", "x"])]:
    for value in values:
        sw(SW_MANY, env={name: value})
        sw({**SW_MANY, "p/.claude/tools/data/harness.json": SW_MANIFEST}, env={name: value})
sw(SW_MANY, env={"AIDLC_TEST_SOURCE_MAX_ENTRIES": "99999999999999999999999"})
sw(SW_MANY, repos=["d0"], env={"AIDLC_TEST_SOURCE_MAX_ENTRIES": "2"})
sw(SW_MANY, repos=["d0"], env={"AIDLC_TEST_SOURCE_MAX_ENTRIES": "3"})
sw(SW_MANY, repos=["d0"], env={"AIDLC_TEST_SOURCE_MAX_ENTRIES": "6"})
sw(project="nowhere")
sw({"p": "a file\n"})

# A roof over several repositories: every directory at the top is someone else's.
SW_ROOF = {
    "p/roof.md": "r\n",
    "p/Makefile": "all:\n",
    "p/api/src/a.ts": "a\n",
    "p/api/aidlc/x.md": "inside a member, this is source\n",
    "p/api/.claude/tools/data/harness.json": SW_MANIFEST,
    "p/web/src/w.ts": "w\n",
    "p/web/build/o.js": "o\n",
    "p/stray/s.ts": "s\n",
    "p/aidlc/spaces/default/intents/r/aidlc-state.md": "# State\n",
    "p/.claude/tools/data/harness.json": SW_MANIFEST,
}
for repos in [["api"], ["api", "web"], ["web", "api"], ["api", "missing"], ["missing"], ["stray", "api", "web"], ["web", "Zeta"]]:
    sw(SW_ROOF, repos=repos)
sw({k: v for k, v in SW_ROOF.items() if "aidlc/x.md" not in k}, repos=["api", "web"])
sw({k: v for k, v in SW_ROOF.items() if "aidlc/x.md" not in k}, repos=["api", "web"], links=[("p/linked", "stray"), ("p/broken", "nowhere"),
                                                                                             ("p/tofile", "roof.md")])
sw({**SW_ROOF, "p/web/{R}": "{"}, repos=["api", "web"])
sw({**SW_ROOF, "p/{R}": "{"}, repos=["api", "web"])
sw({**SW_ROOF, "p/{R}": sw_registry(["stray/s.ts"])}, repos=["api", "web"])
sw({**SW_ROOF, "p/web/{R}": sw_registry(["build/o.js"])}, repos=["api", "web"])
sw({k: v for k, v in SW_ROOF.items() if "aidlc/x.md" not in k}, repos=["api", "web"], hexes={"p/web/crlf.txt": sw_hex("a\r\nb\r\n")})
sw({"p/api/App.csproj": "<P/>\n", "p/api/bin/a.dll": "b\n", "p/api/.DS_Store": "d\n", "p/web/w.ts": "w\n", "p/.DS_Store": "d\n"},
   repos=["api", "web"])
sw({"p/api/App.csproj": "<P/>\n", "p/api/bin/a.dll": "b\n", "p/api/.DS_Store": "d\n", "p/web/w.ts": "w\n"}, repos=["api", "web"], dotnet=False)

# Trees drawn at random from everything above.
SW_NAMES = ["a.ts", "b.py", "c", "d.bin", "Makefile", "e.md", ".hidden", "f.json", "g.sh", "h.txt"]
SW_DIRS = ["src", "lib", "pkg", "docs", "build", "node_modules", "dist", "x", "y", ".venv", "tmp", "bin", "vendor"]
for _ in range(25 * scale):
    files, hexes, execs, links = {}, {}, [], []
    for _ in range(rng.randint(1, 14)):
        depth = rng.randint(0, 3)
        rel = "/".join(["p"] + [rng.choice(SW_DIRS) for _ in range(depth)] + [rng.choice(SW_NAMES + SW_HARD_FILES[:6] + ["go.mod", "App.csproj"])])
        if any(rel.startswith(other + "/") or other.startswith(rel + "/") for other in list(files) + list(hexes)):
            continue
        if rng.random() < 0.25:
            hexes[rel] = sw_hex(rng.choice(["a\r\nb\r\n", "a\rb", "\x00\r\n", "x\n", ""]))
            files.pop(rel, None)
        else:
            files[rel] = rng.choice(["x\n", "y\n", "", "#!/bin/sh\n", "\x00"])
            hexes.pop(rel, None)
        if rng.random() < 0.15:
            execs.append(rel)
    taken = set(files) | set(hexes)
    dirs = sorted({rel.rsplit("/", 1)[0] for rel in taken})
    for _ in range(rng.randint(0, 3)):
        at = rng.choice(dirs) + "/" + rng.choice(["ln", "lm", "build", "lz"])
        if at in taken or any(other.startswith(at + "/") for other in taken) or any(at == link for link, _ in links):
            continue
        target = rng.choice(sorted(taken) + dirs + ["nowhere"])
        depth = at.count("/")
        links.append((at, "../" * (depth - 1) + target[2:] if target != "nowhere" and target != "p" else ("." if target == "p" else target)))
    if rng.random() < 0.3:
        files[SW_REGISTRY] = sw_registry(
            [rel[2:] for rel in rng.sample(sorted(taken), min(len(taken), rng.randint(0, 3)))] or None,
            [rng.choice(dirs)[2:] or "x" for _ in range(rng.randint(0, 2))] or None)
    sw(files, hexes=hexes, execs=execs, links=links, dotnet=rng.random() < 0.85)

# Edges the mutants found unguarded.
# A registered path that leaves the project and comes back, where only one of the three places a hop is seen says so:
# the link's text leads out lexically and its real target is inside; the link itself sits in a directory that is
# really outside.
sw({**SW_LINKED, SW_REGISTRY: sw_registry(["l3"])}, links=[("p/l3", "../out/hopdir/main.ts"), ("out/hopdir", "../p/src")])
sw({**SW_LINKED, SW_REGISTRY: sw_registry(["l4"])}, links=[("p/l4", "ext/lnk"), ("p/ext", "../out/ext"), ("out/ext/lnk", "../../p/src/main.ts")])
sw({**SW_LINKED, SW_REGISTRY: sw_registry(["l5/back/src/main.ts"]), "out/ext/sub/x": "x\n"},
   links=[("p/l5", "ext/sub"), ("p/ext", "../out/ext"), ("out/ext/sub/back", "../../../p")])
# The engine's directory of a record is told by the whole shape of the path above it.
sw({"p/src/main.ts": "x\n", "p/w/aidlc/other/s/intents/r/.aidlc-engine/x.json": "{}\n",
    "p/w/aidlc/spaces/.aidlc-engine/intents/r/x.json": "{}\n", "p/w/aidlc/spaces/s/.aidlc-engine/intents/x.json": "{}\n",
    "p/w/aidlc/spaces/s/intents/.aidlc-sensors/x.json": "{}\n"})
# Inside a member repository nothing is the framework's: a harness tree there can be registered.
sw({k: v for k, v in SW_ROOF.items() if "aidlc/x.md" not in k} | {"p/api/{R}": sw_registry([".claude/tools/data/harness.json", "build/x"])},
   repos=["api", "web"])
# The registry at exactly the size it may have, and one byte over.
for over in [0, 1]:
    body = sw_registry(["build/keep.bin"], padding="")
    sw({**SW_REGISTERED, SW_REGISTRY: sw_registry(["build/keep.bin"], padding="x" * (1024 * 1024 + over - len(body)))})
# Text that is not: a NUL in a long line; one control character against a hundred and twenty-seven or -eight others.
sw(hexes={"p/nul-long.txt": sw_hex("x" * 300 + "\x00\r\n"), "p/c127.txt": sw_hex("x" * 127 + "\x01\r\n"),
          "p/c128.txt": sw_hex("x" * 128 + "\x01\r\n"), "p/c126nl.txt": sw_hex("x" * 126 + "\n\x01\r\n")})
# Outside the project only what reads as text is taken, by its first eight kibibytes.
sw({"p/a.ts": "x\n", "out/tree/w.dat": "y\x00", "out/tree/far.dat": "x" * 8192 + "\x00", "out/tree/near.dat": "x" * 8191 + "\x00",
    "out/tree/none": "", "out/tree/bin.ts": "\x00"}, links=[("p/l", "../out/tree"), ("p/one", "../out/tree/w.dat"), ("p/two", "../out/tree/far.dat")])

# Edges the second sweep found unguarded.
# A registered path is a path, not a prefix of a name; and so is an excluded one.
sw({"p/src/main.ts": "x\n", "p/buildx/keep": "k\n", SW_REGISTRY: sw_registry(["buildx/keep"])}, links=[("p/build", "src")])
sw({**SW_REGISTERED, SW_REGISTRY: sw_registry(None, ["cached", "asset"])})
# Outside the project, what a file is named can make it source whatever it holds; so can the name of a link to it.
SW_OUTSIDE = {"p/a.ts": "x\n", "out/tree/bin.ts": "\x00", "out/tree/Dockerfile": "\x00", "out/tree/MAKEFILE": "\x00", "out/tree/X.TS": "\x00",
              "out/tree/Dockerfile.prod": "\x00", "out/tree/dockerfiles": "\x00", "out/tree/xMakefile": "\x00", "out/tree/a.tsx.bak": "\x00",
              "out/tree/w.dat": "y\x00", "out/tree/z": "text\n"}
sw(SW_OUTSIDE, links=[("p/l", "../out/tree")])
sw(SW_OUTSIDE, links=[("p/l", "../out/tree"), ("out/tree/lbin", "w.dat"), ("out/tree/lsrc.ts", "w.dat"), ("out/tree/ltxt", "z"),
                      ("out/tree/Justfile", "w.dat")])
sw({**SW_OUTSIDE, "out/tree/__pycache__/a.pyc": "c\n", "out/tree/.DS_Store": "d\n"}, links=[("p/l", "../out/tree")])
sw({"p/build/keep.bin": "k\n", "p/build/__pycache__/a.pyc": "c\n", "p/build/.DS_Store": "d\n", SW_REGISTRY: sw_registry(["build/keep.bin"])})
# The same directory reached as two registered places is walked for each.
sw({"p/real/a.bin": "a\n", "p/real/b.bin": "b\n", "p/real/c.bin": "c\n", SW_REGISTRY: sw_registry(["dist/a.bin", "tmp/b.bin"])},
   links=[("p/dist", "real"), ("p/tmp", "real")])
# A tree outside reached twice is walked once.
SW_TWICE = {"p/a.ts": "x\n", "out/tree/x.ts": "x\n", "out/tree/sub/y.ts": "y\n", "out/tree/sub/z.ts": "z\n"}
for budget in ["8", "9", "10", "12"]:
    sw(SW_TWICE, links=[("p/l", "../out/tree"), ("p/m", "../out/tree")], env={"AIDLC_TEST_SOURCE_MAX_ENTRIES": budget})
for budget in ["3", "4", "5"]:
    sw(SW_TWICE, links=[("p/l", "../out/tree"), ("p/m", "../out/tree")], env={"AIDLC_TEST_SOURCE_MAX_DIRECTORIES": budget})
# Under a roof: a member's name below the top is a name like any other; a member that is a broken link; the roof's
# own settings and what only the earlier walk recorded there; a member's settings, which are its source.
SW_ROOF2 = {k: v for k, v in SW_ROOF.items() if "aidlc/x.md" not in k}
sw({**SW_ROOF2, "p/stray/api/x.ts": "x\n", "p/stray/web/y.ts": "y\n", "p/{R}": sw_registry(["stray/api/x.ts"])}, repos=["api", "web"])
sw(SW_ROOF2, repos=["api", "gone"], links=[("p/gone", "nowhere")])
sw({**SW_ROOF2, "p/aidlc.settings.json": "{}\n"}, repos=["api", "web"])
sw({**SW_ROOF2, "p/.DS_Store": "d\n"}, repos=["api", "web"])
sw({**SW_ROOF2, "p/web/aidlc.settings.json": "{}\n"}, repos=["api", "web"])
sw({**SW_MANY, "p/d0/extra.ts": "x\n"}, repos=["d0"], env={"AIDLC_TEST_SOURCE_MAX_ENTRIES": "3"})
# A file where the path of a record's engine directory would be; a file named like a .NET output.
sw({"p/src/main.ts": "x\n", "p/w2/aidlc/spaces/s/intents/.aidlc-engine": "a file\n", "p/svc2/App.csproj": "<P/>\n", "p/svc2/obj": "a file\n"})
# A link that the registry excludes, or that is named like generated output, with a registered path below it.
sw({**SW_LINKED, SW_REGISTRY: sw_registry(["alias/data/a.bin"], ["alias"]), "p/real/data/other.bin": "o\n"}, links=[("p/alias", "real")])
sw({**SW_LINKED, SW_REGISTRY: sw_registry(["dist/data/a.bin"]), "p/real/data/other.bin": "o\n"}, links=[("p/dist", "real")])
sw({"p/src/main.ts": "x\n", "p/src/lib/a.ts": "a\n", "p/build/keep.bin": "k\n", SW_REGISTRY: sw_registry(["build/lnk/lib/a.ts"])},
   links=[("p/build/lnk", "../src")])
# A named pipe inside a directory first reached through a link.
sw({"p/zdir/a.ts": "x\n"}, fifos=["p/zdir/pipe"], links=[("p/a", "zdir")])
# A registered path outside the project is still registered by the name it was written with.
sw({"p/src/main.ts": "x\n", "out/ext/.DS_Store": "d\n", "out/ext/b.bin": "\x00", SW_REGISTRY: sw_registry(["ext/.DS_Store", "ext/b.bin"])},
   links=[("p/ext", "../out/ext")])
# A line feed after a carriage return is part of the line ending; one alone is not counted either way.
sw(hexes={"p/c127nl.txt": sw_hex("x" * 127 + "\n\x01\r\n"), "p/c128nl.txt": sw_hex("x" * 128 + "\n\x01\r\n")})

# --- A git repository embedded in the source tree ----------------------------
#
# Listed as one entry, a gitlink to the commit its HEAD names, which the walk reads from the repository's files:
# HEAD, loose and packed references, the config, and the object store (loose objects and packs). An object here
# is whatever its bytes say; nothing checks them against the id they are stored under.
import zlib

SW_C1, SW_C2, SW_B1, SW_T1 = "1f" * 20, "2e" * 20, "3d" * 20, "4c" * 20
SW_C64 = "5b" * 32
SW_CONFIG = "[core]\n\trepositoryformatversion = 0\n\tbare = false\n"


def sw_object(kind="commit", body=b"tree x\n", size=None, level=0):
    size = len(body) if size is None else size
    return zlib.compress(kind.encode() + b" " + str(size).encode() + b"\x00" + body, level).hex()


def sw_repo(at="p/vendor/lib", head="ref: refs/heads/main\n", refs=None, packed=None, objects=None, config=SW_CONFIG, more=None,
            more_hex=None, git=".git"):
    """The files of a repository at `at` (text and hex), with one source file beside it."""
    base = f"{at}/{git}"
    files = {"p/src/main.ts": "x\n", f"{at}/x.c": "int x;\n", f"{base}/objects": None}
    hexes = {}
    if head is not None:
        files[f"{base}/HEAD"] = head
    if config is not None:
        files[f"{base}/config"] = config
    for name, value in ({"refs/heads/main": SW_C1 + "\n"} if refs is None else refs).items():
        files[f"{base}/{name}"] = value
    if packed is not None:
        files[f"{base}/packed-refs"] = packed
    for oid, data in ({SW_C1: sw_object()} if objects is None else objects).items():
        hexes[f"{base}/objects/{oid[:2]}/{oid[2:]}"] = data
    files.update(more or {})
    hexes.update(more_hex or {})
    return files, hexes


def sw_git(links=(), **repo):
    files, hexes = sw_repo(**repo)
    sw(files, hexes=hexes, links=links)


sw_git()
sw_git(head=SW_C1 + "\n")
sw_git(head=SW_C1.upper() + "\n")
sw_git(head=SW_C1)
sw_git(head=SW_C1 + "\r\n")
for head in [None, "", "\n", SW_C1 + "\n\n", SW_C1 + "\n" + SW_C1 + "\n", "ref: main\n", "ref:refs/heads/main\n", "ref: refs/heads/main",
             "ref: refs/heads/main\r\n", "ref:  refs/heads/main\n", "refs/heads/main\n", SW_C1[:39] + "\n", SW_C1 + "0\n", " " + SW_C1 + "\n",
             "ref: refs/heads/gone\n", "ref: refs/heads/main\n" + "#" * 8200, "Ref: refs/heads/main\n", SW_C2 + "\n", SW_B1 + "\n"]:
    sw_git(head=head)
# What is and is not the name of a reference.
for name in ["refs/heads/a..b", "refs/heads/.hidden", "refs/heads/x.lock", "refs/heads/a b", "refs/heads/a~1", "refs/heads/a^", "refs/heads/a:b",
             "refs/heads/a?", "refs/heads/a*", "refs/heads/a[", "refs/heads/a\\b", "refs/heads/a]", "refs//x", "refs/heads/x/", "refs/heads/@{x",
             "refs/heads/x.", "refs/heads/é", "refs/heads/a.b", "refs/heads/a\tb", "refs/heads/a\x7fb", "refs/x", "refs/", "heads/main",
             "refs/heads/a/./b", "refs/heads/x.lock/y", "refs/heads/a@b", "refs/heads/{x}", "REFS/heads/main", "refs/heads/deep/er/name"]:
    sw_git(head=f"ref: {name}\n", refs={}, packed=f"{SW_C1} {name}\n")
# A reference that names another, and where a reference is looked for.
sw_git(refs={"refs/heads/main": "ref: refs/heads/other\n", "refs/heads/other": SW_C1 + "\n"})
sw_git(refs={"refs/heads/main": "ref: refs/heads/main\n"})
sw_git(refs={"refs/heads/main": "ref: refs/heads/other\n", "refs/heads/other": "ref: refs/heads/main\n"})
sw_git(refs={"refs/heads/main": "ref: refs/heads/other\n"}, packed=f"{SW_C1} refs/heads/other\n")
sw_git(refs={"refs/heads/main": "garbage\n"}, packed=f"{SW_C1} refs/heads/main\n")
sw_git(refs={"refs/heads/main": ""}, packed=f"{SW_C1} refs/heads/main\n")
sw_git(refs={"refs/heads/main/sub": SW_C1 + "\n"}, packed=f"{SW_C1} refs/heads/main\n")
for hops in [7, 8, 9, 10]:
    chain = {f"refs/heads/h{n}": f"ref: refs/heads/h{n + 1}\n" for n in range(hops)}
    chain[f"refs/heads/h{hops}"] = SW_C1 + "\n"
    sw_git(head="ref: refs/heads/h0\n", refs=chain)
for packed in [f"{SW_C1} refs/heads/main\n", f"# pack-refs with: peeled fully-peeled sorted\n{SW_C2} refs/heads/a\n^{SW_C1}\n{SW_C1} refs/heads/main\n",
               f"{SW_C1} refs/heads/main\r\n", f"{SW_C1.upper()} refs/heads/main\n", f"{SW_C1} refs/heads/main", f"{SW_C1}  refs/heads/main\n",
               f"{SW_C1} refs/heads/mainx\n", f"{SW_C2} refs/heads/main\n{SW_C1} refs/heads/main\n", f"short refs/heads/main\n{SW_C1} refs/heads/main\n",
               f"{SW_C1}\trefs/heads/main\n", f"^{SW_C1} refs/heads/main\n", "", f"{SW_C1} refs/heads/main extra\n", f"refs/heads/main {SW_C1}\n"]:
    sw_git(refs={}, packed=packed)
sw_git(refs={}, packed=None)
sw_git(head="ref: refs/bisect/bad\n", refs={"refs/bisect/bad": SW_C1 + "\n"})
# What the object under the id is.
SW_OBJECTS = [
    sw_object("tree"), sw_object("blob"), sw_object("tag"), sw_object("commit", b""), sw_object("commit", b"x" * 300, level=9),
    sw_object("commit", size=6), sw_object("commit", size=8), sw_object("Commit"), sw_object("commit ", b"x"), sw_object("commits"),
    zlib.compress(b"commit 7", 0).hex(), zlib.compress(b"\x00commit 7", 0).hex(), zlib.compress(b"commit 007\x00tree x\n", 0).hex(),
    zlib.compress(b"commit +7\x00tree x\n", 0).hex(), zlib.compress(b"commit 7 \x00tree x\n", 0).hex(), zlib.compress(b"x" * 129 + b"\x00", 0).hex(),
    zlib.compress(b"commit 9" + b"9" * 30 + b"\x00tree x\n", 0).hex(), zlib.compress(bytes(b | 0x80 for b in b"commit 7") + b"\x00tree x\n", 0).hex(),
    sw_object()[:-8], sw_object()[:10], sw_object() + "00ff00", sw_object()[:-2] + "00", "", "00", "789c", (b"commit 7\x00tree x\n").hex(),
    zlib.compress(b"commit 7\x00tree x\n", 0).hex()[4:], zlib.compress(b"commit 0\x00", 0).hex(), zlib.compress(b"commit 1\x00", 0).hex(),
]
for data in SW_OBJECTS:
    sw_git(objects={SW_C1: data})
sw_git(objects={})
sw_git(objects={}, more={"p/vendor/lib/.git/objects/1f/" + SW_C1[2:] + "/x": "a directory where the object would be\n"})
sw_git(objects={SW_C2: sw_object()}, links=[("p/vendor/lib/.git/objects/1f/" + SW_C1[2:], "../2e/" + SW_C2[2:])])
# Where the repository is: a directory, a file that points at one, a directory shared by several worktrees, and the
# object stores it borrows from.
files, hexes = sw_repo(git="real")
for pointer in ["gitdir: real\n", "gitdir: ./real\n", "gitdir: real", "gitdir: real\r\n", "gitdir: nowhere\n", "gitdir:real\n", "real\n", "", "gitdir: \n",
                "gitdir: real\nmore\n", "gitdir: real/HEAD\n", "gitdir: ../lib/real\n", "Gitdir: real\n", "gitdir: " + "x" * 8200 + "\n"]:
    sw({**files, "p/vendor/lib/.git": pointer}, hexes=hexes)
sw(files, hexes=hexes, links=[("p/vendor/lib/.git", "real")])
sw({**files, "p/vendor/lib/.git": "gitdir: lnk\n"}, hexes=hexes, links=[("p/vendor/lib/lnk", "real")])
sw({**files, "p/vendor/lib/.git": None}, hexes=hexes)
for commondir in ["../common\n", "../common", "../nowhere\n", "", "\n", "../common\nx\n", "../common/HEAD\n"]:
    files, hexes = sw_repo(refs={}, objects={}, config=None, more={"p/vendor/lib/.git/commondir": commondir, "p/vendor/lib/common/config": SW_CONFIG,
                                                                   "p/vendor/lib/common/refs/heads/main": SW_C1 + "\n",
                                                                   "p/vendor/lib/common/objects": None},
                           more_hex={"p/vendor/lib/common/objects/1f/" + SW_C1[2:]: sw_object()})
    sw(files, hexes=hexes)
sw_git(more={"p/vendor/lib/.git/commondir/x": "a directory\n"})
sw_git(head="ref: refs/worktree/w\n", refs={"refs/worktree/w": SW_C1 + "\n"}, more={"p/vendor/lib/.git/commondir": "../common\n",
       "p/vendor/lib/common/config": SW_CONFIG, "p/vendor/lib/common/objects": None, "p/vendor/lib/common/refs/worktree/w": SW_C2 + "\n"},
       objects={}, more_hex={"p/vendor/lib/common/objects/1f/" + SW_C1[2:]: sw_object(), "p/vendor/lib/common/objects/2e/" + SW_C2[2:]: sw_object("blob")})
SW_ALT = "p/vendor/alt/objects/1f/" + SW_C1[2:]
for alternates in ["../../../alt/objects\n", "../../../alt/objects", "../../../alt/objects\r\n\r\n", "# borrowed\n../../../alt/objects\n", "../../../nowhere\n",
                   "../../../alt/objects\n../../../alt/objects\n", "../../../alt\n", "\n\n", "../../../alt/objects\n../../../alt2/objects\n", "x" * 4097 + "\n",
                   "\n".join(["../../../alt/objects"] * 65) + "\n", "\n".join(["../../../alt/objects"] * 64) + "\n"]:
    sw_git(objects={}, more={"p/vendor/lib/.git/objects/info/alternates": alternates, "p/vendor/alt2/objects/info/alternates": "../../alt/objects\n"},
           more_hex={SW_ALT: sw_object()})
sw_git(objects={}, more={"p/vendor/lib/.git/objects/info/alternates/x": "a directory\n"}, more_hex={SW_ALT: sw_object()})
sw_git(objects={}, more={"p/vendor/lib/.git/objects/info/alternates": "../../../alt/objects\n", "p/vendor/alt/objects/info/alternates": "../../lib/.git/objects\n"},
       more_hex={SW_ALT: sw_object()})
sw_git(objects={SW_C1: sw_object("blob")}, more={"p/vendor/lib/.git/objects/info/alternates": "../../../alt/objects\n"}, more_hex={SW_ALT: sw_object()})
files, hexes = sw_repo()
del files["p/vendor/lib/.git/objects"]
sw(files, hexes={})
sw({k: v for k, v in files.items()}, hexes={}, links=[("p/vendor/lib/.git/objects", "../../alt/objects")])
# What the config says an object id is.
for config in [None, "", "[core]\n", "[core]\n\trepositoryformatversion = 1\n", "[core]\n\trepositoryformatversion = 2\n", "[core]\n\trepositoryformatversion = 01\n",
               "[core]\n\trepositoryformatversion = \"0\"\n", "[core]\n\trepositoryformatversion = x\n", "[core]\n\trepositoryformatversion\n",
               "[core]\n\trepositoryformatversion = 0\n\trepositoryformatversion = 1\n", "[core]\n\trepositoryformatversion = 0\n\trepositoryformatversion = 0\n",
               "[CORE]\n\tRepositoryFormatVersion = 0\n", "; comment\n# another\n[core]\n\tbare = false\n", "[core]\n\tbare\n", "[other]\n\tbare\n",
               "[core \"sub\"]\n\tbare\n", "[ core ]\n\trepositoryformatversion = 1\n[extensions]\n\tobjectformat = sha1\n",
               "[core]\n\trepositoryformatversion = 0\n[extensions]\n\tobjectformat = sha1\n", "[core]\n\trepositoryformatversion = 1\n[extensions]\n\tnoop = 1\n",
               "[core]\n\trepositoryformatversion = 1\n[extensions]\n\tunknown = 1\n", "[core]\n\trepositoryformatversion = 1\n[extensions]\n\trefstorage = files\n",
               "[core]\n\trepositoryformatversion = 1\n[extensions]\n\trefstorage = reftable\n", "[core]\n\trepositoryformatversion = 1\n[extensions]\n\tobjectformat = md5\n",
               "[core]\n\trepositoryformatversion = 1\n[extensions]\n\tobjectformat = sha1\n\tobjectformat = sha256\n",
               "[core]\n\trepositoryformatversion = 1\n[extensions]\n\tobjectFormat = \"SHA1\"\n\tworktreeConfig = true\n\tpartialClone = origin\n",
               "[core]\r\n\trepositoryformatversion = 0\r\n", "[remote \"origin\"]\n\turl = x\n[core]\n\trepositoryformatversion = 0\n",
               "[core]\n\trepositoryformatversion = 0\n[extensions \"x\"]\n\tunknown = 1\n", "[core]\n\t1bad = x\n", "[core] bare = false\n",
               "[core]\n\trepositoryformatversion = 1 ; trailing\n", "[core]\n\trepositoryformatversion=0\n", "x" * (1024 * 1024 + 1)]:
    sw_git(config=config)
SW_CONFIG64 = "[core]\n\trepositoryformatversion = 1\n[extensions]\n\tobjectformat = sha256\n"
sw_git(config=SW_CONFIG64, refs={"refs/heads/main": SW_C64 + "\n"}, objects={SW_C64: sw_object()})
sw_git(config=SW_CONFIG64)
sw_git(config=SW_CONFIG, refs={"refs/heads/main": SW_C64 + "\n"}, objects={SW_C64: sw_object()})
sw_git(config="[core]\n\trepositoryformatversion = 0\n[extensions]\n\tobjectformat = sha256\n", refs={"refs/heads/main": SW_C64 + "\n"}, objects={SW_C64: sw_object()})


# Packs: the index (either version) says where an object is, and the first bytes there say what it is, or which
# object it is a change of.
def sw_index(entries, version=2, magic=b"\xfftOc", width=20, short=0):
    entries = sorted(entries)
    fan, table = [0] * 256, b""
    for oid, _ in entries:
        fan[int(oid[:2], 16)] += 1
    total = 0
    for count in fan:
        total += count
        table += total.to_bytes(4, "big")
    if version == 1:
        body = table + b"".join(offset.to_bytes(4, "big") + bytes.fromhex(oid) for oid, offset in entries)
    else:
        large, offsets = [], b""
        for _, offset in entries:
            if offset >= 0x80000000:
                offsets += (0x80000000 | len(large)).to_bytes(4, "big")
                large.append(offset)
            else:
                offsets += offset.to_bytes(4, "big")
        body = (magic + version.to_bytes(4, "big") + table + b"".join(bytes.fromhex(oid) for oid, _ in entries) + b"\x00" * 4 * len(entries)
                + offsets + b"".join(offset.to_bytes(8, "big") for offset in large))
    body += b"\x00" * (2 * width)
    return body[:len(body) - short].hex()


def sw_pack(objects, magic=b"PACK", version=2):
    data, offsets = magic + version.to_bytes(4, "big") + len(objects).to_bytes(4, "big"), []
    for raw in objects:
        offsets.append(len(data))
        data += raw
    return (data + b"\x00" * 20).hex(), offsets


def sw_packed(objects, entries_of, name="pack-aa", index=None, **pack):
    """A repository whose objects are in one pack: `entries_of(offsets)` gives the index's entries."""
    data, offsets = sw_pack(objects, **pack)
    base = "p/vendor/lib/.git/objects/pack/"
    return {base + name + ".pack": data, base + name + ".idx": (index or sw_index)(entries_of(offsets))}


SW_COMMIT, SW_BLOB = bytes([0x15]) + b"zzzzz", bytes([0x35]) + b"zzzzz"
SW_PACKS = [
    ([SW_COMMIT], lambda at: [(SW_C1, at[0])]),
    ([SW_BLOB, SW_COMMIT], lambda at: [(SW_B1, at[0]), (SW_C1, at[1])]),
    ([SW_BLOB], lambda at: [(SW_C1, at[0])]),
    ([bytes([0x25]) + b"z"], lambda at: [(SW_C1, at[0])]),
    ([bytes([0x45]) + b"z"], lambda at: [(SW_C1, at[0])]),
    ([bytes([0x55]) + b"z"], lambda at: [(SW_C1, at[0])]),
    ([bytes([0x05]) + b"z"], lambda at: [(SW_C1, at[0])]),
    ([bytes([0x95, 0x81, 0x01]) + b"z"], lambda at: [(SW_C1, at[0])]),
    ([bytes([0x95] + [0x81] * 100)], lambda at: [(SW_C1, at[0])]),
    ([SW_COMMIT, bytes([0x61, 6]) + b"d"], lambda at: [(SW_C2, at[0]), (SW_C1, at[1])]),
    ([SW_BLOB, bytes([0x61, 6]) + b"d"], lambda at: [(SW_C2, at[0]), (SW_C1, at[1])]),
    ([SW_COMMIT, bytes([0x61, 5]) + b"d"], lambda at: [(SW_C2, at[0]), (SW_C1, at[1])]),
    ([SW_COMMIT, bytes([0x61, 0]) + b"d"], lambda at: [(SW_C2, at[0]), (SW_C1, at[1])]),
    ([SW_COMMIT, bytes([0x61, 30]) + b"d"], lambda at: [(SW_C2, at[0]), (SW_C1, at[1])]),
    ([SW_COMMIT, b"x" * 200, bytes([0x61, 0x80, 78]) + b"d"], lambda at: [(SW_C2, at[0]), (SW_C1, at[2])]),
    ([SW_COMMIT, bytes([0x61, 6]) + b"d", bytes([0x61, 3]) + b"d"], lambda at: [(SW_C2, at[0]), (SW_B1, at[1]), (SW_C1, at[2])]),
    ([SW_COMMIT, bytes([0x61])], lambda at: [(SW_C2, at[0]), (SW_C1, at[1])]),
    ([SW_COMMIT, bytes([0x71]) + bytes.fromhex(SW_C2) + b"d"], lambda at: [(SW_C2, at[0]), (SW_C1, at[1])]),
    ([SW_BLOB, bytes([0x71]) + bytes.fromhex(SW_C2) + b"d"], lambda at: [(SW_C2, at[0]), (SW_C1, at[1])]),
    ([bytes([0x71]) + bytes.fromhex(SW_C1) + b"d"], lambda at: [(SW_C1, at[0])]),
    ([bytes([0x71]) + bytes.fromhex(SW_C2) + b"d"], lambda at: [(SW_C1, at[0])]),
    ([bytes([0x71]) + bytes.fromhex(SW_C2)[:10]], lambda at: [(SW_C1, at[0])]),
    ([SW_COMMIT], lambda at: [(SW_C1, 11)]),
    ([SW_COMMIT], lambda at: [(SW_C1, 12)]),
    ([SW_COMMIT], lambda at: [(SW_C1, 5000)]),
    ([SW_COMMIT], lambda at: [(SW_C1, 0x80000000 + 12)]),
    ([SW_COMMIT], lambda at: [(SW_C2, at[0])]),
    ([SW_COMMIT], lambda at: [(SW_C2, 0), (SW_C1, at[0]), (SW_B1, 0), (SW_T1, 0)]),
    ([SW_COMMIT], lambda at: []),
]
for objects, entries_of in SW_PACKS:
    for index in [sw_index, lambda entries: sw_index(entries, version=1)]:
        sw_git(objects={}, more_hex=sw_packed(objects, entries_of, index=index))
for index in [lambda e: sw_index(e, version=3), lambda e: sw_index(e, magic=b"\xfftOd"), lambda e: sw_index(e, short=41), lambda e: sw_index(e, short=1),
              lambda e: sw_index(e, version=1, short=1), lambda e: sw_index(e)[:2046], lambda e: sw_index(e)[:2064], lambda e: "", lambda e: sw_index(e) + "00"]:
    sw_git(objects={}, more_hex=sw_packed([SW_COMMIT], lambda at: [(SW_C1, at[0])], index=index))
for pack in [{"magic": b"PACX"}, {"version": 3}, {"version": 4}, {"version": 1}]:
    sw_git(objects={}, more_hex=sw_packed([SW_COMMIT], lambda at: [(SW_C1, at[0])], **pack))
# The pack beside an index is missing; a name that is not an index's; two packs; a loose object answers first.
found = sw_packed([SW_COMMIT], lambda at: [(SW_C1, at[0])])
sw_git(objects={}, more_hex={k: v for k, v in found.items() if k.endswith(".idx")})
sw_git(objects={}, more_hex={k.replace("pack-aa", "pack-AA"): v for k, v in found.items()})
sw_git(objects={}, more_hex={k.replace("pack-aa", "other-aa"): v for k, v in found.items()})
sw_git(objects={}, more_hex={k.replace("pack-aa.idx", "pack-aa.idx.tmp"): v for k, v in found.items()})
sw_git(objects={}, more_hex={**sw_packed([SW_BLOB], lambda at: [(SW_B1, at[0])], name="pack-00"), **found})
sw_git(objects={}, more_hex={**sw_packed([SW_BLOB], lambda at: [(SW_C1, at[0])], name="pack-00"), **found})
sw_git(objects={}, more_hex={**sw_packed([SW_COMMIT], lambda at: [(SW_C1, at[0])], name="pack-00", index=lambda e: ""), **found})
sw_git(objects={SW_C1: sw_object("blob")}, more_hex=found)
sw_git(objects={SW_C1: ""}, more_hex=found)
sw_git(objects={SW_C2: sw_object()}, more_hex=sw_packed([bytes([0x71]) + bytes.fromhex(SW_C2) + b"d"], lambda at: [(SW_C1, at[0])]))
sw_git(objects={}, more_hex=found, more={"p/vendor/lib/.git/objects/info/alternates": "../../../alt/objects\n"})
sw_git(objects={}, more={"p/vendor/lib/.git/objects/info/alternates": "../../../alt/objects\n", "p/vendor/alt/objects": None},
       more_hex={k.replace("lib/.git", "alt"): v for k, v in found.items()})
# Where a repository is in the tree: two of them; one inside another; one reached by a link; one under a name that is
# left out; one outside the project; and a directory of one reached again by a link, which is then walked for what
# the first visit could not list.
files, hexes = sw_repo()
files2, hexes2 = sw_repo(at="p/vendor/other", objects={SW_C1: sw_object("blob")})
sw({**files, **{k: v for k, v in files2.items() if "other" in k}}, hexes={**hexes, **{k: v for k, v in hexes2.items() if "other" in k}})
files2, hexes2 = sw_repo(at="p/vendor/other", refs={"refs/heads/main": SW_C2 + "\n"}, objects={SW_C2: sw_object()})
sw({**files, **files2}, hexes={**hexes, **hexes2})
inner, inner_hex = sw_repo(at="p/vendor/lib/sub/inner", refs={"refs/heads/main": SW_C2 + "\n"}, objects={SW_C2: sw_object()})
sw({**files, **inner}, hexes={**hexes, **inner_hex})
sw({**files, **inner}, hexes={**hexes, **inner_hex}, links=[("p/zlink", "vendor/lib/sub")])
sw({**files, **inner}, hexes={**hexes, **inner_hex}, links=[("p/alink", "vendor/lib/sub")])
sw({**files, **inner}, hexes={**hexes, **inner_hex}, links=[("p/zlink", "vendor/lib/sub"), ("p/zzlink", "vendor/lib/sub")])
sw({**files, **inner, "p/vendor/lib/sub/y.c": "y\n"}, hexes={**hexes, **inner_hex}, links=[("p/zlink", "vendor/lib")])
sw(files, hexes=hexes, links=[("p/alink", "vendor/lib")])
sw(files, hexes=hexes, links=[("p/zlink", "vendor/lib")])
sw(files, hexes=hexes, links=[("p/zlink", "vendor")])
for at in ["p/build/lib", "p/node_modules/lib", "p/build", "out/lib"]:
    files2, hexes2 = sw_repo(at=at)
    sw(files2, hexes=hexes2, links=[("p/l", "../out/lib")] if at.startswith("out") else [])
files2, hexes2 = sw_repo(at="p/build/lib")
sw({**files2, SW_REGISTRY: sw_registry(["build/lib/x.c"])}, hexes=hexes2)
sw({**files2, SW_REGISTRY: sw_registry(["build"])}, hexes=hexes2)
sw({**files, SW_REGISTRY: sw_registry(None, ["vendor"])}, hexes=hexes)
sw({**files, SW_REGISTRY: sw_registry(["vendor/lib/x.c"], ["vendor"])}, hexes=hexes)
sw({**files, SW_REGISTRY: sw_registry(["vendor/lib/x.c"], ["vendor/lib"])}, hexes=hexes)
files2, hexes2 = sw_repo(at="p/api/vendor/lib")
sw({**files2, "p/web/w.ts": "w\n"}, hexes=hexes2, repos=["api", "web"])
files2, hexes2 = sw_repo(at="p/api")
sw({**files2, "p/web/w.ts": "w\n"}, hexes=hexes2, repos=["api", "web"])
files2, hexes2 = sw_repo(at="p")
sw(files2, hexes=hexes2)

# Edges the sweep over the repository reader found unguarded.
SW_GIT = "p/vendor/lib/.git/"
# A pointer file is a regular file of at most its size, whatever it would say otherwise.
for name, content in [("HEAD", "ref: refs/heads/main\n"), ("config", SW_CONFIG), ("refs/heads/main", SW_C1 + "\n")]:
    files, hexes = sw_repo()
    del files[SW_GIT + name]
    sw({**files, SW_GIT + name + ".real": content}, hexes=hexes, links=[(SW_GIT + name, name.rsplit("/", 1)[-1] + ".real")])
sw_git(refs={}, packed=None, links=[(SW_GIT + "packed-refs", "packed.real")], more={SW_GIT + "packed.real": f"{SW_C1} refs/heads/main\n"})
for length in [8192, 8193]:
    name = "refs/heads/" + "x" * (length - len("ref: refs/heads/\n"))
    sw_git(head=f"ref: {name}\n", refs={}, packed=f"{SW_C1} {name}\n")
# An empty pointer points nowhere, not at the place it is read from; a line break inside one is not part of a name.
sw_git(more={SW_GIT + "commondir": "\n"})
sw_git(more={SW_GIT + "commondir": ""})
files, hexes = sw_repo(git="here")
sw({k.replace("/here/", "/"): v for k, v in files.items() if not k.endswith("/here/objects")} | {"p/vendor/lib/.git": "gitdir: \n", "p/vendor/lib/objects": None},
   hexes={k.replace("/here/", "/"): v for k, v in hexes.items()})
for odd in ["re\nal", "re\ral"]:
    files, hexes = sw_repo(git=odd)
    sw({**files, "p/vendor/lib/.git": f"gitdir: {odd}\n"}, hexes=hexes)
# A shared directory, an object store and a borrowed store are directories, not links to one.
files, hexes = sw_repo(refs={}, objects={}, config=None, more={SW_GIT + "commondir": "../clink\n", "p/vendor/lib/common/config": SW_CONFIG,
                                                               "p/vendor/lib/common/refs/heads/main": SW_C1 + "\n", "p/vendor/lib/common/objects": None},
                       more_hex={"p/vendor/lib/common/objects/1f/" + SW_C1[2:]: sw_object()})
sw(files, hexes=hexes, links=[("p/vendor/lib/clink", "common")])
files, hexes = sw_repo()
del files[SW_GIT + "objects"]
sw(files, hexes={SW_ALT: sw_object()}, links=[(SW_GIT + "objects", "../../alt/objects")])
sw_git(more={SW_GIT + "objects/info/alternates/x": "a directory\n"})
sw_git(more={SW_GIT + "objects/info/alternates": "#alt\n", SW_GIT + "objects/#alt": None})
sw_git(objects={}, more={SW_GIT + "objects/info/alternates": "../../../alt/objects\n"}, more_hex={SW_ALT: sw_object()}, links=[])
for line in ["./" * 2038 + "../../../alt/objects", "./" * 2037 + ".//" + "../../../alt/objects"]:
    assert len(line) in (4096, 4097)
    sw_git(objects={}, more={SW_GIT + "objects/info/alternates": line + "\n"}, more_hex={SW_ALT: sw_object()})
# Sixty-four stores are read; a sixty-fifth is one too many.
for stores in [63, 64]:
    more = {f"p/vendor/alt{n}/objects": None for n in range(stores)}
    more[SW_GIT + "objects/info/alternates"] = "".join(f"../../../alt{n}/objects\n" for n in range(stores))
    sw_git(objects={}, more=more, more_hex={f"p/vendor/alt{stores - 1}/objects/1f/" + SW_C1[2:]: sw_object()})
# The header of a loose object: its length, and what stands before and between its two parts.
for header in [b"commit " + b"0" * 120 + b"7", b"commit " + b"0" * 121 + b"7", b"xcommit 7", b"commit7", b" commit 7"]:
    sw_git(objects={SW_C1: zlib.compress(header + b"\x00tree x\n", 0).hex()})


def sw_index_large(entries):
    """A version-two index whose every offset is in the table of large ones."""
    entries = sorted(entries)
    table = b"".join((sum(1 for oid, _ in entries if int(oid[:2], 16) <= n)).to_bytes(4, "big") for n in range(256))
    return (b"\xfftOc" + (2).to_bytes(4, "big") + table + b"".join(bytes.fromhex(oid) for oid, _ in entries) + b"\x00" * 4 * len(entries)
            + b"".join((0x80000000 | n).to_bytes(4, "big") for n in range(len(entries)))
            + b"".join(offset.to_bytes(8, "big") for _, offset in entries) + b"\x00" * 40).hex()


SW_LOW = "00" * 20
SW_ONE = lambda at: [(SW_C1, at[0])]
sw_git(objects={}, more_hex=sw_packed([SW_COMMIT], SW_ONE, index=sw_index_large))
sw_git(objects={}, more_hex=sw_packed([SW_COMMIT], SW_ONE, index=lambda e: sw_index(e, short=40)))
sw_git(objects={}, more_hex={k.replace("pack-aa", "xpack-aa"): v for k, v in found.items()})
for version in [1, 2]:
    index = lambda e, version=version: sw_index(e, version=version)
    good = sw_packed([SW_COMMIT], SW_ONE, index=index)
    # An index that cannot be trusted ends the reading of its store, even with a good one after it.
    for bad in [lambda e: sw_index(e, version=1, short=1), lambda e: sw_index(e, version=3), lambda e: sw_index(e, short=41)]:
        sw_git(objects={}, more_hex={**sw_packed([SW_COMMIT], SW_ONE, name="pack-00", index=bad), **good})
    # An index that does not have the object, below it or above it, leaves it to the next.
    sw_git(objects={}, more_hex={**sw_packed([SW_BLOB], lambda at: [(SW_LOW, at[0])], name="pack-00", index=index), **good})
    sw_git(objects={}, more_hex={**sw_packed([SW_BLOB], lambda at: [(SW_B1, at[0])], name="pack-00", index=index), **good})
    sw_git(objects={}, more_hex={**sw_packed([SW_BLOB], lambda at: [(SW_LOW, at[0]), (SW_B1, at[0])], name="pack-00", index=index), **good})
    # The index and the pack are files, not links to one.
    for which in [".idx", ".pack"]:
        moved = {k.replace("objects/pack/", "objects/kept/") if k.endswith(which) else k: v for k, v in good.items()}
        sw_git(objects={}, more_hex=moved, links=[(SW_GIT + "objects/pack/pack-aa" + which, "../kept/pack-aa" + which)])
    # An object is after the pack's twelve bytes and before its end, and so is the object a change is a change of.
    sixteen = [b"x"] * 16
    sw_git(objects={}, more_hex=sw_packed(sixteen, lambda at: [(SW_C1, 11)], index=index))
    sw_git(objects={}, more_hex=sw_packed(sixteen + [bytes([0x61, 17])], lambda at: [(SW_C1, at[16])], index=index))
    sw_git(objects={}, more_hex=sw_packed([SW_COMMIT], lambda at: [(SW_C1, at[0] + len(SW_COMMIT) + 20)], index=index))
    sw_git(objects={}, more_hex=sw_packed([SW_COMMIT], lambda at: [(SW_C1, at[0] + len(SW_COMMIT) + 19)], index=index))
    # A change of a change of a change: sixty-four deep at most.
    for depth in [62, 63, 64, 65, 70]:
        chain = [SW_COMMIT, bytes([0x61, 6])] + [bytes([0x61, 2])] * (depth - 1)
        sw_git(objects={}, more_hex=sw_packed(chain, lambda at: [(SW_C1, at[-1])], index=index))
# The config: a note inside a section; a section in capitals; the object format said twice.
for config in ["[core]\n; note\n\trepositoryformatversion = 0\n", "[core]\n# note\n\trepositoryformatversion = 0\n", "[CORE]\n\trepositoryformatversion = 2\n",
               "[Extensions]\n\tunknown = 1\n", "[core]\n\trepositoryformatversion = 1\n[extensions]\n\tobjectformat = sha256\n\tobjectformat = sha1\n",
               "[core]\n\trepositoryformatversion = 1\n[extensions]\n\tobjectformat = sha1\n\tobjectformat = sha1\n"]:
    sw_git(config=config)
# In packed-refs a note is skipped, whatever it looks like.
sw_git(refs={}, packed=f"#x refs/heads/main\n{SW_C1} refs/heads/main\n")
sw_git(refs={}, packed=f"^x refs/heads/main\n{SW_C1} refs/heads/main\n")
# A directory of a repository reached again by a link is walked for what the first visit could not list, and for
# nothing else: its files and what the earlier walk recorded there are not taken twice.
sw({**files, **inner, "p/vendor/lib/sub/y.c": "y\n", "p/vendor/lib/sub/__pycache__/y.pyc": "c\n", "p/vendor/lib/sub/.DS_Store": "d\n"},
   hexes={**hexes, **inner_hex}, links=[("p/zlink", "vendor/lib/sub")])

# --- heading_key: which leading characters of a heading are decoration ---------
#
# Upstream reads a contract heading past a run of emoji (`headingKey`), and
# which sequences are emoji is a table of the runtime's. Every listed sequence
# is a case, and so is what stands next to each: the sequence short of its
# last code points, without each one in turn, with one more; every character
# of the blocks emoji come from, alone and with each variation selector; every
# pair of regional indicators. (`emoji.ts` checks the list against the
# runtime; this compares Focus's table with it.)
RGI = [line for line in read(os.path.join(os.path.dirname(os.path.abspath(__file__)), "rgi_emoji.txt")).split("\n")
       if line and not line.startswith("#")]
RGI_SET = set(RGI)


def hk(points, after=" Sources", size=500):
    for at in range(0, len(points), size):
        add("heading_key", emoji=points[at:at + size], after=after)


def hk_order(sequence):
    return [int(point, 16) for point in sequence.split(" ")]


hk(RGI)
hk_near = set()
for sequence in RGI:
    points = sequence.split(" ")
    for cut in range(1, len(points)):
        hk_near.add(" ".join(points[:cut]))
    for drop in range(len(points)):
        hk_near.add(" ".join(points[:drop] + points[drop + 1:]))
    for more in ["FE0F", "FE0E", "200D", "1F3FB"]:
        hk_near.add(f"{sequence} {more}")
hk_near.discard("")
hk(sorted(hk_near - RGI_SET, key=hk_order))
hk_singles = [f"{cp:X}" for cp in list(range(0x20, 0x3300)) + list(range(0x1F000, 0x1FC00)) + list(range(0xE0020, 0xE0080))]
hk([single for single in hk_singles if single not in RGI_SET and single not in hk_near])
hk([f"{single} FE0F" for single in hk_singles if f"{single} FE0F" not in RGI_SET | hk_near])
hk([f"{single} FE0E" for single in hk_singles if f"{single} FE0E" not in hk_near])
hk([f"{a:X} {b:X}" for a in range(0x1F1E6, 0x1F200) for b in range(0x1F1E6, 0x1F200) if f"{a:X} {b:X}" not in RGI_SET])
# A run of emoji, joined or not; and what may stand between the run and the words.
hk_runs = []
for _ in range(600):
    run = rng.sample(RGI, rng.randint(2, 4))
    joiner = rng.choice([" ", " ", " 200D ", " 200D ", " 200D 200D ", " FE0F ", " 20 "])
    hk_runs.append(joiner.join(run))
hk(hk_runs)
for after in ["Sources", "\tSources", "  \t Sources ", " ", "", " Sources", "　Sources", "\nSources", " ‍ Sources",
              " Q1. the question", "‍ Sources", "️ Sources"]:
    hk(rng.sample(RGI, 150) + rng.sample(sorted(hk_near - RGI_SET), 50), after=after)
add("heading_key", headings=["", " ", "Sources", "  Sources\t", "Assumption Confirmation", "✅ Assumption Confirmation",
                             "✅️ Assumption Confirmation", "ℹ️ Sources", "ℹ Sources", "\U0001F600 Q1",
                             "\U0001F600\U0001F600 Q1", "\U0001F600 \U0001F600 Q1", "\U0001F600‍\U0001F600\tQ1", "x \U0001F600 Q1",
                             " \U0001F600 Q1", "\U0001F600Q1", "#️⃣ Q1", "# Q1", "1️⃣ Q1", "1 Q1", "© Q1", "©️ Q1",
                             "\U0001F1F5\U0001F1F9 Q1", "\U0001F1F5 Q1", "\U0001F44B\U0001F3FB Q1", "\U0001F44B\U0001F3FB\U0001F3FB Q1",
                             "\U0001F3F4\U000E0067\U000E0062\U000E0065\U000E006E\U000E0067\U000E007F Q1", "\U0001F3F4\U000E0067\U000E0062 Q1"])

# --- summary: the consolidated summary a person confirms -----------------------
#
# A stage's questions file ends its questions with a summary section, the
# person's choice on its one `[Answer]:` line. Upstream reads the choice off
# the file and hashes what was confirmed (`summaryConfirmationAnswer`,
# `summaryConfirmationContentHash`): the file without the one section that may
# be added afterwards. Documents are written here as a stage writes them, and
# with each thing that can be wrong with one: the section missing or twice, a
# question twice, a heading that may not follow the summary, an answer line
# that is not one. What is hashed is the document's own text, so a document
# the map of names would change is not a case.
from names import to_focus  # noqa: E402

SM = "Consolidated Summary Confirmation"
SM_AC = "Assumption Confirmation"
SM_RC = "Requested Changes Feedback"
SM_WORDS = ["the", "plan", "is", "ready", "alpha", "beta", "é", "naïve", "**bold**", "`code`", "[link](http://x.y/z)", "5 < 6",
            "<!-- c -->", "v1.2", "C#", "50%", "(note)", "\U0001F600", "&amp;", "<b>bold</b>", "Q1.", "Looks", "correct"]
SM_ANSWERS = ["[Answer]:", "[Answer]: ", "[Answer]: Looks correct", "[Answer]: Looks correct", "[Answer]: Request changes",
              "[Answer]:Looks correct", "[Answer]:\tLooks correct  ", "[Answer]: Looks correct <!-- kept -->",
              "[Answer]: <!-- c -->Looks correct", "[Answer]: `Looks correct`", "[Answer]: **Looks correct**",
              "[Answer]: A", "[Answer]: Request changes: rename the handler"]
SM_NOT_ANSWERS = [" [Answer]: Looks correct", "[answer]: Looks correct", "[Answer] : Looks correct", "<!-- [Answer]: Looks correct -->",
                  "    [Answer]: Looks correct", "> [Answer]: Looks correct", "- [Answer]: Looks correct", "Answer: Looks correct",
                  "`[Answer]: Looks correct`", "```\n[Answer]: Looks correct\n```", "<!--\n[Answer]: Looks correct\n-->",
                  "x [Answer]: Looks correct", "**[Answer]**: Looks correct"]
SM_TITLES = ["Q{n}", "Q{n}", "Q{n}.", "Q{n}:", "Q{n}. What is the scope?", "Q{n}: Who uses it?", "\U0001F600 Q{n}. With a face",
             "ℹ️ Q{n}", "✅ Q{n}: Checked"]
SM_NOT_TITLES = ["Q0{n}", "Q0", "Q{n}x", "Q{n} What", "Q{n}.What", "q{n}", "© Q{n}", "ℹ Q{n}", "Question {n}", "Q{n}.   two lines",
                 "Q", "Q-{n}", "Q{n}.:", "Q{n} .", "**Q{n}**"]


def sm_words(low=2, high=7):
    return " ".join(rng.choice(SM_WORDS) for _ in range(rng.randint(low, high)))


def sm_h2(title, good=0.85):
    """A heading for `title`: mostly a top-level `##` one, sometimes one that is not."""
    if rng.random() < good:
        return rng.choice([f"## {title}"] * 6 + [f"##  {title}  ", f"## {title} ##", f" ## {title}", f"   ## {title}", f"##\t{title}",
                                               f"## {title} <!-- c -->", f"## <!-- c --> {title}", f"## {title} #", f"## {title}\t"])
    return rng.choice([f"### {title}", f"# {title}", f"{title}\n---", f"{title}\n===", f"> ## {title}", f"- ## {title}", f"    ## {title}",
                       f"##{title}", f"<h2>{title}</h2>", f"## {title} extra", f"## **{title}**", f"## {title}\\", f"## {title}:",
                       f"##<!-- c --> {title}", f"```\n## {title}\n```", f"<!--\n## {title}\n-->", f"1. ## {title}", f"## {title} \\#",
                       f"<div>\n## {title}\n</div>", f"text\n## {title}", f"## {title.lower()}", f"####### {title}", f"## {title}<!-- c -->x"])


def sm_body(answers=0.0):
    out = []
    for _ in range(rng.randint(0, 3)):
        roll = rng.random()
        if roll < answers:
            out.append(rng.choice(SM_ANSWERS))
        elif roll < answers * 1.5:
            out.append(rng.choice(SM_NOT_ANSWERS))
        elif roll < 0.75:
            out.append(sm_words())
        elif roll < 0.8:
            out.append(f"- {sm_words()}\n- {sm_words()}")
        elif roll < 0.85:
            out.append(f"```\n## {rng.choice([SM, SM_AC, SM_RC, 'Q3'])}\n```")
        elif roll < 0.9:
            out.append(rng.choice(["---", "***", "___", "- - -", "--", "----  "]))
        elif roll < 0.94:
            out.append(f"<!-- ## {rng.choice([SM, SM_AC, 'Q4'])} -->")
        else:
            out.append(rng.choice(["| a | b |\n| - | - |\n| 1 | 2 |", "> quoted", "<details>\n<summary>more</summary>\n\ntext\n\n</details>",
                                   "<h3>raw</h3>", "text <h2>inline</h2> text", "<H2 class=\"x\">Raw</H2>", "<span>s</span>"]))
        out.append("")
    return out


def sm_question(number):
    title = rng.choice(SM_TITLES if rng.random() < 0.9 else SM_NOT_TITLES).format(n=number)
    return [sm_h2(title), "", *sm_body(0.1)]


def sm_doc():
    lines = []
    if rng.random() < 0.6:
        lines += [rng.choice(["# Intent Capture Questions", "# Questions", "Questions\n=========", "<h1>Questions</h1>"]), ""]
    count = rng.randint(0, 4)
    for number in range(1, count + 1):
        lines += sm_question(number if rng.random() < 0.94 else rng.randint(1, max(1, number - 1)))
    roll = rng.random()
    summaries = 1 if roll < 0.9 else (2 if roll < 0.95 else 0)
    for _ in range(summaries):
        lines += [sm_h2(SM, 0.92), ""]
        if rng.random() < 0.8:
            lines += [sm_words(), ""]
        answers = rng.choice([1, 1, 1, 1, 1, 1, 0, 2])
        for _ in range(answers):
            lines += [rng.choice(SM_ANSWERS), ""]
        if rng.random() < 0.25:
            lines += [rng.choice(SM_NOT_ANSWERS), ""]
        if rng.random() < 0.2:
            lines += sm_body(0.2)
    # What follows the summary: nothing, the sections that may, and the ones that may not.
    following = count
    for _ in range(rng.choice([0, 0, 0, 1, 1, 1, 2, 2, 3, 4])):
        roll = rng.random()
        if roll < 0.4:
            rule = rng.choice([[], [], ["---", ""], ["***", ""], ["___  ", "", ""], ["---"], [sm_words(), "---", ""], ["- - -", ""],
                               ["", "---", ""], ["    ---", ""]])
            title = rng.choice([SM_AC] * 5 + ["✅ " + SM_AC, "\U0001F600‍\U0001F600 " + SM_AC, "ℹ " + SM_AC, SM_AC + ":",
                                              SM_AC.lower()])
            lines += [*rule, sm_h2(title, 0.9), "", *sm_body(0.15)]
            if rng.random() < 0.2:
                lines += [f"```\n## {rng.choice(['Q9', SM_RC, 'Q9. spelled', 'Other'])}\n```", "", sm_words(), ""]
        elif roll < 0.65:
            following += 1
            lines += sm_question(following if rng.random() < 0.9 else rng.randint(1, following))
        elif roll < 0.8:
            lines += [sm_h2(rng.choice([SM_RC] * 4 + [SM_RC + " ", "✅ " + SM_RC, SM_RC.lower()]), 0.9), "", *sm_body(0.1)]
        elif roll < 0.9:
            lines += [sm_h2(rng.choice(["Notes", "Open Points", SM, "Next Steps <!-- c -->"]), 0.6), "", sm_words(), ""]
        else:
            lines += sm_body(0.3)
    text = "\n".join(lines)
    roll = rng.random()
    if roll < 0.7:
        text += "\n"
    elif roll < 0.8:
        text += rng.choice(["\n\n\n", "  \n", "\n \t\n", " \n", "\n　"])
    roll = rng.random()
    if roll < 0.08:
        text = text.replace("\n", "\r\n")
    elif roll < 0.11:
        text = text.replace("\n", "\r")
    elif roll < 0.13:
        text = "".join(rng.choice(["\n", "\r\n", "\r"]) if c == "\n" else c for c in text)
    if rng.random() < 0.05:
        text = "﻿" + text
    return text


def summary(content):
    if to_focus(content) == content:
        add("summary", content=content)


for document in [
    "", "\n", SM, f"## {SM}", f"## {SM}\n", f"## {SM}\n\n[Answer]:\n", f"## {SM}\n\n[Answer]: Looks correct\n",
    f"## {SM}\n[Answer]: Looks correct", f"## {SM}\n\n[Answer]: Looks correct\n[Answer]: Request changes\n",
    f"## Q1\n\n[Answer]: A\n\n## {SM}\n\ntext\n\n[Answer]: Looks correct\n\n## Q2\n\n[Answer]: B\n",
    f"## {SM}\n\n[Answer]: Looks correct\n\n## Next\n\n[Answer]: no\n",
    f"﻿## {SM}\n\n[Answer]: Looks correct\n", f"﻿<h2>x</h2>\n\n## {SM}\n", f"## {SM}\n\n﻿<h2>x</h2>\n",
    f"﻿text <h2>x</h2>\n\n## {SM}\n\ntext <h3>y</h3> more\n", f"## {SM}\n\n\U0001F600 <h3>y</h3>\n", f"﻿\U0001F600 <h3>y</h3>\n\n## {SM}\n",
    f"## {SM}\n\n<div>\n<!-- <h2>hidden</h2> -->\n</div>\n", f"## {SM}\n\n<div>\n<!--\n<h2>hidden</h2>\n-->\n<h4>shown</h4>\n</div>\n",
    f"## {SM}\n\n<div><!--> <h5>a</h5></div>\n", f"## {SM}\n\n<div><!---> <h5>a</h5></div>\n", f"## {SM}\n\n<div><!-- x --> <h6 a=\"<h1>\">a</h6></div>\n",
    f"## {SM}\n\n<div a='>' b=\"x\"><h1\n", f"## {SM}\n\n<div>\ntext <H3 class='a>b'>t</H3>\n</div>\n", f"## {SM}\n\n<h7>x</h7>\n\n<hr>\n\n<header>h</header>\n",
    f"## {SM}\n\n> <h2>quoted</h2>\n", f"## {SM}\n\n- <h2>listed</h2>\n", f"## {SM}\n\ntext\n<h2>after text</h2>\n",
    f"## {SM}\n\n## {SM_AC}\n\ntext\n", f"## {SM}\n\n---\n\n## {SM_AC}\n\ntext\n", f"## {SM}\n\ntext\n---\n\n## {SM_AC}\n",
    f"## {SM}\n\n---\n## {SM_AC}\n", f"---\n## {SM_AC}\n\n## {SM}\n", f"## {SM}\n\n## {SM_AC}\n\n## {SM_AC}\n",
    f"## {SM}\n\n## {SM_AC}\n\ntext\n\n## Q3\n\nmore\n", f"## {SM}\n\n## {SM_AC}\n\n```\n## Q3\n```\n\nmore\n",
    f"## {SM}\n\n## {SM_AC}\n\n   ## {SM_RC} ##  \nmore\n", f"## {SM}\n\n## {SM_AC}\n\n    ## Q3\n\nmore\n",
    f"## {SM}\n\n## {SM_AC}\n\n## {SM_RC}\n\n## {SM_AC}\n", f"## {SM_AC}\n\n## {SM}\n\n## {SM_AC}\n",
    f"## Q1\n\n## Q1\n\n## {SM}\n", f"## Q1\n\n## {SM}\n\n## Q1\n", f"## Q1\n\n## Q01\n\n## \U0001F600 Q1\n\n## {SM}\n",
    f"## {SM}\n\n## {SM}\n", f"### {SM}\n", f"{SM}\n---\n", f"> ## {SM}\n", f"## {SM} \n\n### Detail\n", f"## {SM}\n\nDetail\n===\n",
    f"## {SM}\n\n# Top\n", f"## {SM}\n\n<h2>Raw</h2>\n", f"## {SM}\n\n## {SM_AC}\n\n### Detail\n", f"## {SM}\n\n## {SM_RC}\n\ntext   \n\n\n",
    f"## {SM}\r\n\r\n[Answer]: Looks correct\r\n", f"## {SM}\r\r[Answer]: Looks correct\r", f"## {SM}\n\n[Answer]: Looks correct more\n",
    f"## {SM} \n\n[Answer]: Looks correct\n", f"## {SM}\n\n[Answer]:  Looks correct　\n", f"## {SM}\n\n[Answer]: Looks correct\n",
    f"## {SM}\n\n\x00[Answer]: Looks correct\n", f"## {SM}\n\n[Answer]: \x00 x\n", f"## \x00{SM}\n", f"## {SM}\n\n## \x00{SM_AC}\n",
    # A heading of each depth, and one with no words.
    f"## {SM}\n\n###### Deep\n", f"## {SM}\n\n####### Deeper\n", f"## {SM}\n\n###\n", f"## {SM}\n\n#\n\ntext\n", f"## {SM}\n\n## \n",
    f"## {SM}\n\n##\n", f"##\n\n## {SM}\n\n##\t\n",
    # What looks like a heading inside a raw HTML block is not one.
    f"## {SM}\n\n<div>\n  ## Inside\n</div>\n", f"## {SM}\n\n<div>\n ## Q7\n</div>\n", f"## {SM}\n\n<div>\n   # Inside\n</div>\n",
    # An underline with white space after it; a title and an underline inside a container.
    f"## {SM}\n\nDetail\n---  \n", f"## {SM}\n\nDetail\n===\t\n", f"## {SM}\n\n> Detail\n> ===\n", f"## {SM}\n\n- Detail\n  ---\n",
    f"## {SM}\n\n> Detail\n> ---\n", f"## {SM}\n\n1. Detail\n   ===\n",
    # A raw HTML block opened by a tag that is not a block's, and a heading in it.
    f"## {SM}\n\n<a href=\"x\">\n<h3>T</h3>\n</a>\n", f"## {SM}\n\n<span>\n<H4>T</H4>\n</span>\n",
    # A heading's tag as code, in a comment, across two lines, inside another tag's attribute, and a longer name.
    f"## {SM}\n\ntext `<h2>` more\n", f"## {SM}\n\ntext <!-- <h2> --> more\n", f"## {SM}\n\ntext <b title=\"\n<h3>\"> more\n",
    f"## {SM}\n\ntext <h2\nclass=\"x\"> more\n", f"## {SM}\n\ntext <h1x>y</h1x> more\n", f"## {SM}\n\n<div>\n<h1x>y</h1x>\n</div>\n",
    f"## {SM}\n\ntext <b title=\"x\ny <h3>\"> more\n", f"## {SM}\n\ntext <H2\nclass=\"x\"> more\n", f"## {SM}\n\ntext <b title='x\ny <H5>'> more <i>i</i>\n",
    # A raw HTML block of the kinds that are verbatim to their end: nothing in one is a heading.
    f"## {SM}\n\n<pre>\n<h2>x</h2>\n</pre>\n", f"## {SM}\n\n<script>\n\"<h3>\"\n</script>\n", f"## {SM}\n\n<!--\n<h2>x</h2>\n-->\n",
    f"## {SM}\n\n<?php\n<h2>\n?>\n", f"## {SM}\n\n<!DOCTYPE x\n<h2>>\n", f"## {SM}\n\n<![CDATA[\n<h2>\n]]>\n", f"## {SM}\n\n<style>\n<h4>\n</style>\n",
    f"## {SM}\n\n<div>\n<h2<!-- c -->>t</h2>\n</div>\n", f"## {SM}\n\n<div>\n<!-- c --><h2 a='<!--'>t</h2>\n</div>\n",
    # A question past the ninth; a rule of two, an indented one, one indented as code.
    f"## {SM}\n\n## Q12\n\n## Q120. more\n", f"## Q10\n\n## Q1\n\n## {SM}\n\n## Q10\n", f"## {SM}\n\ntext\n\n--\n\n## {SM_AC}\n",
    f"## {SM}\n\ntext\n\n  ---\n\n## {SM_AC}\n", f"## {SM}\n\ntext\n\n   ***  \n\n## {SM_AC}\n", f"## {SM}\n\ntext\n\n    ---\n\n## {SM_AC}\n",
    f"## {SM}\n\ntext\n\n___\n## {SM_AC}\n\nmore\n", f"## {SM}\n\n---\n\n\n\n## {SM_AC}\n\nmore\n", f"---\n\n## {SM_AC}\n",
    # A line spelled as a boundary where the renderer reads none: indented, and with a closing run.
    f"## {SM}\n\n## {SM_AC}\n\n```\n  ## Q3\n```\n\nmore\n", f"## {SM}\n\n## {SM_AC}\n\n```\n## Q3 ##\n```\n\nmore\n",
    f"## {SM}\n\n## {SM_AC}\n\n```\n## {SM_RC} #  \n```\n\nmore\n", f"## {SM}\n\n## {SM_AC}\n\n```\n##{SM_RC}\n```\n\nmore\n",
    f"## {SM}\n\n## {SM_AC}\n\n<!--\n   ## Q4: hidden\n-->\n\nmore\n", f"## {SM}\n\n## {SM_AC}\n\n```\n    ## Q3\n```\n\nmore\n",
]:
    summary(document)
for _ in range(scale * 120):
    summary(sm_doc())


# --- review_binding: what a review request binds its review to ----------------
#
# A REVIEW_REQUESTED row carries the fields its completion is checked against
# (`reviewRequestBindingFromBlock`): the fingerprint of the artifacts, the
# request's id, the source fingerprints, a recovery's cause, and on rows from
# before review records the boundary of the artifact's review appendix. A row
# with a field that is not what it should be binds nothing. The cases start
# from a row of each era and change up to three fields, to a value that is
# right, wrong or missing; with each goes whether the binding is one a
# completion can be held to (`reviewRequestBindingIsModern`) and whether the
# row replaces the request pending at its pass (`reviewRequestReplaces`).
rb = random.Random(seed * 7919 + 21)
rb_hex = lambda n: "".join(rb.choice("0123456789abcdef") for _ in range(n))
rb_sha = lambda: "sha256:" + rb_hex(64)
rb_id = lambda: "review:" + rb_hex(32)
RB_POOLS = {
    "Artifact Fingerprint": [rb_sha, lambda: "sha256:" + rb_hex(63), lambda: "sha256:" + rb_hex(65), lambda: "sha256:" + rb_hex(64).upper(), lambda: rb_hex(64),
                             lambda: "SHA256:" + rb_hex(64), lambda: "", lambda: "unbindable", lambda: rb_sha() + " x", lambda: "x" + rb_sha(), lambda: "x " + rb_sha()],
    "Request Id": [rb_id, rb_id, lambda: "review:" + rb_hex(31), lambda: "review:" + rb_hex(33), lambda: "review:" + rb_hex(32).upper(), lambda: "none", lambda: rb_hex(32), lambda: ""],
    "Review Appendix Artifact": [lambda: "aidlc/spaces/default/intents/260105-add-login/ideation/intent-capture/intent-statement.md", lambda: "x.md", lambda: ""],
    "Review Appendix Offset": [lambda: rb.choice(["0", "12", "4096", "007", "9007199254740991", "9007199254740992", "9007199254740993", "99999999999999999999999", "00009007199254740991",
                                                "-1", "1.5", "1e3", "", "12 ", "0x10", "١٢"])],
    "Review Appendix Prior Digest": [lambda: "none", rb_sha, lambda: "None", lambda: "sha256:xyz", lambda: "", lambda: rb_hex(64), lambda: "nonesuch", lambda: rb_sha() + "0", lambda: "none ."],
    "Review Appendix Prior Length": [lambda: rb.choice(["0", "12", "0012", "000", "9007199254740991", "9007199254740992", "18014398509481984", "x", "-1", "", "1.0"])],
    "Review Challenge": [rb_id, lambda: "review:zz", lambda: "", lambda: rb_hex(32)],
    "Source Fingerprint": [lambda: rb_hex(40), lambda: rb_hex(64), lambda: "unbindable", lambda: rb_hex(41), lambda: rb_sha(), lambda: "UNBINDABLE", lambda: "", lambda: rb_hex(40).upper()],
    "Unit Source Fingerprint": [rb_sha, lambda: "unbindable", lambda: rb_hex(64), lambda: "", lambda: "sha256:" + rb_hex(40)],
    "Recovery Cause": [lambda: "artifact", lambda: "source", lambda: "artifact+source", lambda: "source+artifact", lambda: "Artifact", lambda: "", lambda: "artifact + source"],
}


def rb_row(era):
    """The fields of a request of an era, every one as it should be."""
    fields = {"Artifact Fingerprint": rb_sha()}
    if era == "record":
        fields["Request Id"] = rb_id()
    elif era == "appendix":
        fields["Review Appendix Artifact"] = "x.md"
        fields["Review Appendix Offset"] = rb.choice(["0", "12", "4096"])
        shape = rb.randrange(5)
        if shape >= 1:
            fields["Review Appendix Prior Digest"] = "none" if shape in (1, 2) else rb_sha()
        if shape == 2:
            fields["Review Appendix Prior Length"] = "0"
        if shape >= 4:
            fields["Review Appendix Prior Length"] = rb.choice(["1", "12", "4096"])
            if rb.random() < 0.6:
                fields["Review Challenge"] = rb_id()
    if rb.random() < 0.5:
        fields["Source Fingerprint"] = rb.choice([rb_hex(40), rb_hex(64), "unbindable"])
    if rb.random() < 0.25:
        fields["Unit Source Fingerprint"] = rb.choice([rb_sha(), "unbindable"])
    if rb.random() < 0.2:
        fields["Recovery Cause"] = rb.choice(["artifact", "source", "artifact+source"])
    return fields


def rb_block(fields):
    lines = [f"**{name}**: {value}" if value != "" or rb.random() < 0.5 else f"**{name}**:" for name, value in fields]
    return "\n## Review Requested\n**Timestamp**: 2026-01-05T10:00:00Z\n**Event**: REVIEW_REQUESTED\n**Stage**: intent-capture\n" + "\n".join(lines) + "\n\n---\n"


for index in range(scale * 250):
    fields = rb_row(rb.choice(["record", "record", "appendix", "appendix", "bare"]))
    for _ in range(rb.choice([0, 0, 1, 1, 1, 2, 3])):
        name = rb.choice(list(RB_POOLS))
        if rb.random() < 0.25:
            fields.pop(name, None)
        else:
            fields[name] = rb.choice(RB_POOLS[name])()
    rows = list(fields.items())
    rb.shuffle(rows)
    # A field written twice: the first is the one read.
    if rb.random() < 0.05 and rows:
        name = rb.choice(rows)[0]
        rows.append((name, rb.choice(RB_POOLS[name])()))
    # The request pending at this pass, if there is one: of either era, or a row that bound nothing.
    pending = rb.choice([None, None, "record", "record", "appendix", "unbound", "none"])
    pending_block = None
    if pending in ("record", "appendix"):
        pending_fields = rb_row(pending)
        pending_block = rb_block(list(pending_fields.items()))
        named = rb.choice([pending_fields.get("Request Id", "none"), pending_fields.get("Request Id", "none"), "none", rb_id(), "", None])
    elif pending == "unbound":
        pending_block = rb_block([("Artifact Fingerprint", "nope")])
        named = rb.choice(["none", rb_id(), None])
    else:
        named = rb.choice(["none", rb_id(), None, None])
    if named is not None:
        rows.insert(rb.randrange(len(rows) + 1), ("Replaces Request Id", named))
    add("review_binding", block=rb_block(rows), workspace_requires=rb.random() < 0.5,
        pending=None if pending is None else {"block": None if pending == "none" else pending_block})


# --- review_window: the attempt of a stage a review belongs to ----------------
#
# A review counts from the stage's last boundary in the ledger: the creation
# of the work, a jump that reaches the stage, a rejection of its gate, a start
# of it (`reviewAttemptWindow`). For a stage that runs for each unit the same
# reading pairs the rows of each unit's bolt: started, failed, completed,
# merged. The cases are ledgers of one to three shards whose rows share a few
# instants, so that order has to be decided across shards, with the state's
# lines that change how units are walked.
rw = random.Random(seed * 7919 + 22)
RW_UNITS = ["auth", "billing", "ui"]
RW_SLUGS = ["functional-design", "code-generation", "requirements-analysis", "units-generation"]
RW_TARGETS = ["intent-capture", "requirements-analysis", "units-generation", "functional-design", "code-generation", "build-and-test", "nope", ""]


def rw_fields(*fields):
    return "".join(f"**{name}**: {value}\n" for name, value in fields if value is not None)


def rw_row(slug, hot):
    """One row: its event and its fields. `hot` leans the rows toward the stage and the units of the case."""
    stage = slug if rw.random() < hot else rw.choice(RW_SLUGS)
    unit = rw.choice(RW_UNITS)
    bolt_slug = rw.choice([None, None, f"bolt-{unit}", f"bolt-{unit}", "bolt-x", ""])
    names = unit if rw.random() < 0.8 else rw.choice([f"{unit}, {rw.choice(RW_UNITS)}", f" {unit} ,", ""])
    alone = rw.choice([None] * 6 + [f"single-stage:{stage}"])
    kind = rw.choices(
        ["WORKFLOW_STARTED", "STAGE_STARTED", "STAGE_JUMPED", "GATE_REJECTED", "BOLT_STARTED", "BOLT_COMPLETED", "BOLT_FAILED", "AUDIT_MERGED", "ARTIFACT_CREATED",
         "REVIEW_REQUESTED", "REVIEW_COMPLETED", "SESSION_STARTED", "CONSTRUCTION_POLICY_SET", "UNIT_STARTED", "UNIT_COMPLETED", "DECISION_RECORDED", "GATE_APPROVED",
         "ARTIFACT_UPDATED", "SESSION_RESUMED"],
        [1, 6, 2, 3, 8, 6, 3, 5, 1, 2, 2, 1, 4, 3, 3, 1, 1, 1, 1])[0]
    if kind == "STAGE_STARTED":
        return kind, rw_fields(("Stage", stage), ("Workflow", alone))
    if kind == "STAGE_JUMPED":
        return kind, rw_fields(("Target", rw.choice(RW_TARGETS + [slug, slug, None])))
    if kind == "GATE_REJECTED":
        return kind, rw_fields(("Stage", stage), ("Unit", rw.choice([None, None, unit, ""])))
    if kind in ("BOLT_STARTED", "BOLT_COMPLETED"):
        return kind, rw_fields(("Bolt names", names), ("Bolt slug", bolt_slug), ("Batch number", "1"))
    if kind == "BOLT_FAILED":
        return kind, rw_fields(("Failed Bolt", names), ("Bolt slug", bolt_slug))
    if kind == "AUDIT_MERGED":
        return kind, rw_fields(("Bolt slug", rw.choice([f"bolt-{unit}", f"bolt-{unit}", "bolt-x", None, ""])))
    if kind == "CONSTRUCTION_POLICY_SET":
        field = rw.choice(["Construction Iteration", "Construction Checkpoints", "Construction Execution", "Autonomy Mode"])
        iteration, checkpoints = rw.choice(["unit-major", "stage-major", None, ""]), rw.choice(["enabled", "disabled", None])
        previous = rw.choice(["unit-major", "stage-major", "enabled", "disabled", None, ""])
        return kind, rw_fields(("Field", field), ("Value", rw.choice(["unit-major", "stage-major", "enabled", "disabled", None])), ("Previous Value", previous),
                               ("Construction Iteration", iteration), ("Construction Checkpoints", checkpoints))
    if kind in ("UNIT_STARTED", "UNIT_COMPLETED"):
        return kind, rw_fields(("Stage", stage), ("Unit", unit))
    if kind in ("REVIEW_REQUESTED", "REVIEW_COMPLETED", "ARTIFACT_CREATED", "ARTIFACT_UPDATED", "GATE_APPROVED"):
        return kind, rw_fields(("Stage", stage), ("Unit", rw.choice([None, unit])))
    return kind, ""


def rw_bolt_story():
    """The rows of one unit's bolt, in the order they happen: started, then failed, completed, merged, or replayed."""
    unit = rw.choice(RW_UNITS)
    slug = f"bolt-{unit}"
    started = lambda with_slug: ("BOLT_STARTED", rw_fields(("Bolt names", unit), ("Bolt slug", slug if with_slug else None), ("Batch number", "1")))
    completed = lambda with_slug: ("BOLT_COMPLETED", rw_fields(("Bolt names", unit), ("Bolt slug", slug if with_slug else None)))
    failed = lambda with_slug: ("BOLT_FAILED", rw_fields(("Failed Bolt", unit), ("Bolt slug", slug if with_slug else None)))
    merged = ("AUDIT_MERGED", rw_fields(("Bolt slug", slug)))
    return rw.choice([
        [started(True), completed(True), merged],
        [started(True), completed(True), merged],
        [started(False), completed(False)],
        [started(False), completed(True), merged],
        [started(True), failed(True)],
        [started(True), completed(True), merged, completed(True), failed(True)],
        [started(True), completed(False), merged],
        [started(True), completed(True)],
        [started(True), failed(False), started(True), completed(True), merged],
        [started(False), completed(False), started(True), completed(True)],
        [started(True), merged, completed(True)],
        # Two attempts of the unit that are neither open nor merged, and a failure that names no slug.
        [started(True), completed(True), started(True), failed(True), failed(False)],
        [started(False), failed(False), started(True), completed(True), failed(False)],
    ])


def rw_policy(found, field=None):
    """A complete change of Construction policy that found unit-major flooring in force, or did not."""
    field = field or rw.choice(["Construction Iteration", "Construction Checkpoints", "Construction Execution"])
    if field == "Construction Iteration":
        value, previous = ("stage-major", "unit-major") if found else ("unit-major", "stage-major")
        rest = (("Construction Iteration", value), ("Construction Checkpoints", "disabled"))
    elif field == "Construction Checkpoints":
        value, previous = ("disabled", "enabled") if found else ("enabled", "disabled")
        rest = (("Construction Iteration", "stage-major"), ("Construction Checkpoints", value))
    else:
        value, previous = "parallel", "serial"
        rest = rw.choice([(("Construction Iteration", "unit-major"), ("Construction Checkpoints", "disabled")),
                          (("Construction Iteration", "stage-major"), ("Construction Checkpoints", "enabled"))]) if found else (
            ("Construction Iteration", "stage-major"), ("Construction Checkpoints", "disabled"))
    return "CONSTRUCTION_POLICY_SET", rw_fields(("Field", field), ("Value", value), ("Previous Value", previous), *rest)


def rw_flooring_story(slug):
    """Starts of the stage around changes of policy, with rows of its units: what a switch back from unit-major leaves."""
    unit = rw.choice(RW_UNITS)
    other = rw.choice([name for name in RW_SLUGS if name != slug])
    start = lambda stage=slug, alone=False: ("STAGE_STARTED", rw_fields(("Stage", stage), ("Workflow", f"single-stage:{stage}" if alone else None)))
    unit_row = lambda stage=slug, kind=None: (kind or rw.choice(["UNIT_STARTED", "UNIT_PAUSED", "UNIT_RESUMED", "UNIT_COMPLETED", "UNIT_SKIPPED"]),
                                              rw_fields(("Stage", stage), ("Unit", unit)))
    jump = lambda target: ("STAGE_JUMPED", rw_fields(("Target", target)))
    created = ("WORKFLOW_STARTED", "")
    yes, no = lambda: rw_policy(True), lambda: rw_policy(False)
    return rw.choice([
        [start(), yes()], [start(), no()], [yes(), start()], [no(), start(), yes()], [yes(), start(), yes()], [yes(), start(), no()],
        [start(), yes(), no()], [start(), no(), yes()], [start(), yes(), yes()], [start(alone=True), yes()], [start(other), yes()],
        [yes(), unit_row(), unit_row(kind="UNIT_COMPLETED"), start()], [yes(), unit_row(), start()], [no(), unit_row(), start()], [unit_row(), yes(), start()],
        [yes(), unit_row(other), start()], [yes(), unit_row(), start(), start()], [yes(), unit_row(), start(alone=True), start()],
        [yes(), unit_row(), start(other), start()], [unit_row(), created, yes(), start()], [unit_row(), jump(slug), yes(), start()],
        [unit_row(), jump("build-and-test"), yes(), start()], [unit_row(), jump("intent-capture"), yes(), start()], [yes(), unit_row(), jump(slug), start()],
        [start(), unit_row(), yes(), start()], [yes(), start(), unit_row(), start()], [unit_row(), start(), yes()], [yes(), unit_row(), start(alone=True)],
        [start(), rw_policy(True, "Construction Execution")], [rw_policy(True, "Construction Execution"), unit_row(), start()],
    ])


def rw_ledger(slug, flooring=0):
    hot = rw.choice([0.5, 0.8, 1.0])
    instants = [f"2026-01-05T10:00:{second:02d}Z" for second in range(rw.choice([1, 2, 3, 5, 8]))]
    shards = [[] for _ in range(rw.choice([1, 1, 2, 2, 3]))]
    # Rows at random, and among them the rows of a few bolts, each bolt's in its own order.
    script = [rw_row(slug, hot) for _ in range(rw.choice([2, 5, 9, 14, 20]))]
    stories = [rw_bolt_story() for _ in range(rw.choice([0, 1, 1, 2, 3]))] + [rw_flooring_story(slug) for _ in range(flooring)]
    for story in stories:
        places = sorted(rw.randrange(len(script) + 1) for _ in story)
        for offset, (place, row) in enumerate(zip(places, story)):
            script.insert(place + offset, row)
    # Rows are written as time passes, each to one of the shards; now and then one is written out of step.
    clock = 0
    for kind, fields in script:
        clock = min(len(instants) - 1, clock + rw.choice([0, 0, 0, 1]))
        at = instants[clock] if rw.random() < 0.93 else rw.choice(instants)
        rw.choice(shards).append(f"\n## Row\n**Timestamp**: {at}\n**Event**: {kind}\n{fields}\n---\n")
    names = ["laptop-abc123.md", "desktop-def456.md", "server-0a1b2c.md"]
    return [{"shard": names[index], "content": "# AI-DLC Audit Log\n" + "".join(rows)} for index, rows in enumerate(shards)]


def rw_state(stage_major=False):
    lines = ["# AI-DLC State", "", "## Workflow", f"- **Scope**: {rw.choice(['feature', 'feature', 'mvp', 'bugfix', 'poc', 'nope', ''])}"]
    if stage_major:
        # Stage-major now, with units as planned: where a start under unit-major flooring is told apart.
        lines[-1] = f"- **Scope**: {rw.choice(['feature', 'mvp'])}"
        lines += rw.choice([[], ["- **Construction Iteration**: stage-major"], ["- **Construction Checkpoints**: disabled"], ["- **Unit Ownership**: team"],
                            ["- **Construction Iteration**: stage-major", "- **Unit Ownership**: team"]])
        return "\n".join(lines + ["", "## Stage Progress", "- [x] intent-capture \u2014 EXECUTE", "- [ ] code-generation \u2014 EXECUTE"]) + "\n"
    if rw.random() < 0.6:
        lines.append(f"- **Construction Iteration**: {rw.choice(['unit-major', 'unit-major', 'stage-major', ' unit-major ', 'Unit-Major', ''])}")
    if rw.random() < 0.5:
        lines.append(f"- **Construction Checkpoints**: {rw.choice(['enabled', 'enabled', 'disabled', 'Enabled', 'enabled (set by you)'])}")
    if rw.random() < 0.5:
        lines.append(f"- **Unit Ownership**: {rw.choice(['team', 'team', 'solo', 'Team', 'team (set by you)'])}")
    lines += ["", "## Stage Progress", "- [x] intent-capture \u2014 EXECUTE"]
    planned = rw.choice([None, "EXECUTE", "SKIP", "EXECUTE", "SKIP", "bare"])
    if planned is not None:
        lines.append(f"- [{rw.choice('x x-')}] units-generation" + ("" if planned == "bare" else f" \u2014 {planned}"))
    lines.append("- [ ] code-generation \u2014 EXECUTE")
    return "\n".join(lines) + "\n"


for _ in range(scale * 200):
    slug = rw.choice(RW_SLUGS[:3] + ["code-generation", "functional-design"])
    add("review_window", state=rw_state(), slug=slug, per_unit=rw.random() < 0.75, shards=rw_ledger(slug))
for _ in range(scale * 130):
    slug = rw.choice(["code-generation", "functional-design", "requirements-analysis"])
    add("review_window", state=rw_state(stage_major=rw.random() < 0.8), slug=slug, per_unit=rw.random() < 0.9, shards=rw_ledger(slug, flooring=rw.choice([1, 1, 2])))


# --- run_floor: the floor of a stage's attempt, as the token a receipt carries -
#
# A unit's lifecycle receipts carry the last boundary of the stage's attempt
# when they were written, with its place among the boundaries of its kind
# (`latestMainWorkflowStageRunFloorFromRows`), and count while the floor read
# now is that one. The cases are the ledgers of a review's attempt (rows that
# share instants across shards, changes of Construction policy around starts
# of the stage), with rejections that name a unit and gates of several stages,
# read under each flooring, for the stage and for one of its units.
rf = random.Random(seed * 7919 + 61)


def rf_ledger(slug):
    # (The ledger's builder draws from the review window's own stream: it is lent this one, so that the cases after
    # these stay the ones they were.)
    global rw
    lent, rw = rw, rf
    try:
        shards = rw_ledger(slug, flooring=rf.choice([0, 1, 1, 2]))
    finally:
        rw = lent
    # Rejections of a gate of several stages, and of one unit's; and a second creation.
    extra = []
    for _ in range(rf.choice([0, 0, 1, 2, 3])):
        stages = rf.choice([slug, f"{slug}, {rf.choice(RW_SLUGS)}", f"{rf.choice(RW_SLUGS)},{slug}", rf.choice(RW_SLUGS), ""])
        extra.append(("GATE_REJECTED", rw_fields(("Stage", rf.choice([slug, rf.choice(RW_SLUGS), None])), ("Gate Stages", rf.choice([None, stages])),
                                                 ("Unit", rf.choice([None, None, rf.choice(RW_UNITS), ""])))))
    if rf.random() < 0.3:
        extra.append(("WORKFLOW_STARTED", ""))
    if rf.random() < 0.4:
        extra.append(("STAGE_JUMPED", rw_fields(("Target", rf.choice(RW_TARGETS + [slug])))))
    for kind, fields in extra:
        at = f"2026-01-05T10:00:{rf.randrange(8):02d}Z"
        shard = rf.choice(shards)
        blocks = shard["content"].split("\n---\n")
        place = rf.randrange(len(blocks))
        blocks.insert(place, ("" if place else "# AI-DLC Audit Log\n") + f"\n## Row\n**Timestamp**: {at}\n**Event**: {kind}\n{fields}")
        shard["content"] = "\n---\n".join(blocks)
    return shards


for _ in range(scale * 220):
    slug = rf.choice(["code-generation", "functional-design", "requirements-analysis", "units-generation"])
    add("run_floor", slug=slug, shards=rf_ledger(slug), unit_major=rf.random() < 0.5, unit=rf.choice([None, None, "auth", "billing", "ui", "nope"]),
        unit_receipts=rf.random() < 0.5, unit_scoped=rf.choice([None, None, True, False]))
# Changes of policy that no order puts first: one written out of step in a shard, and one of another shard between
# the two (each is plainly before the next, all the way round). A start before them reads every one of them.
def rf_round(found):
    row = lambda at, kind, fields: f"\n## Row\n**Timestamp**: 2026-01-05T10:00:{at:02d}Z\n**Event**: {kind}\n{fields}\n---\n"
    change = lambda at, found: row(at, *rw_policy(found, "Construction Iteration"))
    return [{"shard": "laptop-abc123.md", "content": "# AI-DLC Audit Log\n" + row(0, "STAGE_STARTED", rw_fields(("Stage", "code-generation"))) + change(5, found[0]) + change(3, found[1])},
            {"shard": "desktop-def456.md", "content": "# AI-DLC Audit Log\n" + change(4, found[2])}]


for found in ((False, True, True), (True, False, True), (True, True, False), (True, True, True), (False, False, False)):
    for unit_major in (True, False):
        add("run_floor", slug="code-generation", shards=rf_round(found), unit_major=unit_major, unit=None, unit_receipts=not unit_major, unit_scoped=None)
# A ledger with nothing, and one with nothing of the stage.
add("run_floor", slug="code-generation", shards=[], unit_major=False, unit=None, unit_receipts=False, unit_scoped=None)
add("run_floor", slug="code-generation", shards=[{"shard": "laptop-abc123.md", "content": "# AI-DLC Audit Log\n\n## Row\n**Timestamp**: 2026-01-05T10:00:00Z\n**Event**: STAGE_STARTED\n**Stage**: functional-design\n\n---\n"}],
    unit_major=False, unit="auth", unit_receipts=True, unit_scoped=True)

# --- unit_lifecycle: what the receipts of a stage's units come to --------------
#
# A stage that runs for each unit leaves a receipt for each step of each unit,
# stamped with the floor of the attempt it was written in
# (`unitLifecycleSnapshot`). The cases are a stage's story: boundaries (the
# creation, starts, a jump, a rejection of the stage's gate or of one unit's),
# and between them receipts that carry the floor of that moment, an older one,
# or none; in one to three shards whose rows share instants, read under each
# state that changes how units are floored.
ul = random.Random(seed * 7919 + 62)
UL_UNITS = ["auth", "billing", "ui"]
UL_PRINT = {"auth": "sha256:" + "a" * 64, "billing": "sha256:" + "b" * 64, "ui": "sha256:" + "c" * 64}


def ul_state():
    lines = ["# AI-DLC State", "", "## Workflow", "- **Scope**: feature"]
    if ul.random() < 0.7:
        lines.append(f"- **Construction Iteration**: {ul.choice(['unit-major', 'unit-major', 'stage-major', 'stage-major', ' unit-major ', 'Unit-Major'])}")
    if ul.random() < 0.5:
        lines.append(f"- **Construction Checkpoints**: {ul.choice(['enabled', 'disabled', 'disabled', 'Enabled'])}")
    if ul.random() < 0.15:
        lines.append(f"- **Unit Ownership**: {ul.choice(['team', 'solo'])}")
    return "\n".join(lines) + "\n"


def ul_story(slug):
    """The rows of one case, in the order they are written: (instant, kind, fields)."""
    script, clock = [], 0
    counts = {"WORKFLOW_STARTED": 0, "STAGE_STARTED": 0, "STAGE_JUMPED": 0, "GATE_REJECTED": 0}
    floors = ["unstarted#0"]
    at = lambda: f"2026-01-05T10:00:{clock:02d}Z"

    def boundary(kind, fields, counts_for_stage=True):
        script.append((at(), kind, fields))
        if counts_for_stage:
            counts[kind] += 1
            floors.append(f"{kind}:{at()}#{counts[kind]}")

    boundary("WORKFLOW_STARTED", "")
    for _ in range(ul.choice([3, 6, 10, 16, 24])):
        clock = min(59, clock + ul.choice([0, 0, 1, 1, 2]))
        step = ul.choices(["unit", "start", "jump", "reject", "reject_unit", "policy", "other"], [14, 2, 1, 1, 1, 1, 1])[0]
        unit = ul.choice(UL_UNITS)
        if step == "start":
            other = ul.random() < 0.25
            alone = ul.random() < 0.15
            boundary("STAGE_STARTED", rw_fields(("Stage", "functional-design" if other else slug), ("Workflow", f"single-stage:{slug}" if alone else None)), not other and not alone)
        elif step == "jump":
            target = ul.choice([slug, slug, "intent-capture", "build-and-test", None])
            boundary("STAGE_JUMPED", rw_fields(("Target", target)), target != "build-and-test")
            if target == "build-and-test":
                counts["STAGE_JUMPED"] += 1
        elif step == "reject":
            boundary("GATE_REJECTED", rw_fields(("Stage", slug)))
        elif step == "reject_unit":
            script.append((at(), "GATE_REJECTED", rw_fields(("Stage", slug), ("Unit", unit))))
        elif step == "policy":
            found = ul.random() < 0.5
            value, previous = ("stage-major", "unit-major") if found else ("unit-major", "stage-major")
            script.append((at(), "CONSTRUCTION_POLICY_SET", rw_fields(("Field", "Construction Iteration"), ("Value", value), ("Previous Value", previous),
                                                                      ("Construction Iteration", value), ("Construction Checkpoints", "disabled"))))
        elif step == "other":
            script.append((at(), ul.choice(["ARTIFACT_CREATED", "DECISION_RECORDED", "SESSION_RESUMED"]), rw_fields(("Stage", slug))))
        else:
            kind = ul.choices(["UNIT_STARTED", "UNIT_PAUSED", "UNIT_RESUMED", "UNIT_COMPLETED", "UNIT_SKIPPED"], [5, 2, 2, 5, 1])[0]
            floor = floors[-1] if ul.random() < 0.85 else ul.choice(floors + [None, "", "STAGE_STARTED:2026-01-05T10:00:00Z#9"])
            wave = kind == "UNIT_COMPLETED" and ul.random() < 0.3
            fields = [("Stage", slug if ul.random() < 0.93 else "functional-design"), ("Unit", unit if ul.random() < 0.96 else ul.choice(["", None])), ("Run floor", floor)]
            if wave:
                fields += [("Mode", "wave"), ("Artifact Fingerprint", ul.choice([UL_PRINT[unit], UL_PRINT[unit], "sha256:" + "d" * 64, "abc", None, "sha256:" + "A" * 64]))]
            if kind == "UNIT_PAUSED":
                fields += [("Reason", ul.choice(["waiting for the schema", "", None])), ("Next Action", ul.choice(["write the migration", None])),
                           ("Set Aside For", ul.choice([None, None, ul.choice(UL_UNITS)]))]
            if kind == "UNIT_STARTED" and ul.random() < 0.1:
                fields += [("Set Aside For", "ui"), ("Reason", "kept from before")]
            if kind == "UNIT_SKIPPED":
                fields += [("Reason", ul.choice(["no interface to design", None]))]
            # (Now and then a receipt is written out of step, with an instant that has passed.)
            when = at() if ul.random() < 0.9 else f"2026-01-05T10:00:{ul.randrange(clock + 1):02d}Z"
            script.append((when, kind, rw_fields(*fields)))
    return script


def ul_ledger(slug):
    shards = [[] for _ in range(ul.choice([1, 1, 1, 2, 2, 3]))]
    for at, kind, fields in ul_story(slug):
        ul.choice(shards).append(f"\n## Row\n**Timestamp**: {at}\n**Event**: {kind}\n{fields}\n---\n")
    names = ["laptop-abc123.md", "desktop-def456.md", "server-0a1b2c.md"]
    return [{"shard": names[index], "content": "# AI-DLC Audit Log\n" + "".join(rows)} for index, rows in enumerate(shards)]


for _ in range(scale * 260):
    slug = ul.choice(["code-generation", "code-generation", "nfr-design", "3.5", "nope"])
    prints = {unit: ul.choice([UL_PRINT[unit], UL_PRINT[unit], UL_PRINT[unit], "sha256:" + "e" * 64, None]) for unit in UL_UNITS}
    add("unit_lifecycle", slug=slug, state=ul_state(), shards=ul_ledger(slug), fingerprints=prints, keep_changed=ul.random() < 0.3)
add("unit_lifecycle", slug="code-generation", state="", shards=[], fingerprints={}, keep_changed=False)


# Boundaries of two shards in one second: the floor is a token made of both, and a unit floored on its own makes it
# of two more of their fields. A receipt counts when it carries the one its unit is read against.
def ul_tied(scoped_token):
    row = lambda at, kind, fields: f"\n## Row\n**Timestamp**: 2026-01-05T10:00:{at:02d}Z\n**Event**: {kind}\n{fields}\n---\n"
    more = "::" if scoped_token else ""
    identity = sorted([f"laptop-abc123.md:1:GATE_REJECTED:code-generation{more}", f"desktop-def456.md:0:STAGE_JUMPED:{more}"])
    token = "AMBIGUOUS:2026-01-05T10:00:05Z#" + hashlib.sha256("|".join(identity).encode()).hexdigest()[:12]
    return [{"shard": "laptop-abc123.md", "content": "# AI-DLC Audit Log\n" + row(0, "WORKFLOW_STARTED", "") + row(5, "GATE_REJECTED", rw_fields(("Stage", "code-generation")))
             + row(6, "UNIT_COMPLETED", rw_fields(("Stage", "code-generation"), ("Unit", "auth"), ("Run floor", token)))},
            {"shard": "desktop-def456.md", "content": "# AI-DLC Audit Log\n" + row(5, "STAGE_JUMPED", rw_fields(("Target", "code-generation")))}]


for scoped_token in (False, True):
    for lines in (["- **Construction Iteration**: unit-major"], ["- **Construction Iteration**: stage-major"], ["- **Construction Iteration**: stage-major", "- **Construction Checkpoints**: enabled"],
                  ["- **Construction Iteration**: stage-major", "- **Unit Ownership**: team"], []):
        add("unit_lifecycle", slug="code-generation", state="\n".join(["# AI-DLC State", "", "## Workflow", "- **Scope**: feature"] + lines) + "\n", shards=ul_tied(scoped_token),
            fingerprints={}, keep_changed=False)

# --- review_completion: a review's completion against its request -------------
#
# A REVIEW_COMPLETED row answers a request when it echoes what the request
# bound (`reviewCompletionMatchesRequest`): the verdict is one of the two, the
# fingerprint it was requested on, the request's id, the appendix boundary of
# a request of that era, the source fingerprints. It may name the review's
# record, by a path of one of the supported shapes and the digest of its bytes
# (`reviewRecordRefFromBlock`). The cases start from the completion that
# answers a request and change up to three of its fields.
rc = random.Random(seed * 7919 + 23)
rc_hex = lambda n: "".join(rc.choice("0123456789abcdef") for _ in range(n))
RC_PATHS = [
    lambda: f".aidlc-engine/reviews/intent-capture/stage/{rc_hex(16)}/{rc.choice(['1', '2', '10'])}.json",
    lambda: f".aidlc-engine/reviews/code-generation/units/{rc.choice(['auth', 'Billing_API', 'ui.v2'])}/{rc_hex(16)}/1.json",
    lambda: f".aidlc-reviews/intent-capture/stage/{rc_hex(16)}/3.json",
    lambda: f".aidlc-reviews/code-generation/units/auth/{rc_hex(16)}/1.json",
]
RC_BAD_PATHS = [
    lambda: f".aidlc-engine/reviews/intent-capture/stage/{rc_hex(15)}/1.json", lambda: f".aidlc-engine/reviews/intent-capture/stage/{rc_hex(16).upper()}/1.json",
    lambda: f".aidlc-engine/reviews/intent-capture/stage/{rc_hex(16)}/0.json", lambda: f".aidlc-engine/reviews/intent-capture/stage/{rc_hex(16)}/01.json",
    lambda: f".aidlc-engine/reviews/intent-capture/stage/{rc_hex(16)}/1.md", lambda: f".aidlc-engine/reviews/intent-capture/stage/{rc_hex(16)}/1.json/x",
    lambda: f".aidlc-engine/reviews/intent-capture/stage/{rc_hex(16)}", lambda: f".aidlc-engine/reviews/intent-capture/units/{rc_hex(16)}/1.json",
    lambda: f".aidlc-engine/reviews/intent-capture/stage/auth/{rc_hex(16)}/1.json", lambda: f".aidlc-engine/reviews/intent-capture/units/.auth/{rc_hex(16)}/1.json",
    lambda: f".aidlc-engine/reviews/intent-capture/units/a b/{rc_hex(16)}/1.json", lambda: f".aidlc-engine/reviews/intent-capture/other/{rc_hex(16)}/1.json",
    lambda: f".aidlc-engine/reviews/-x/stage/{rc_hex(16)}/1.json", lambda: f".aidlc-engine/reviews//stage/{rc_hex(16)}/1.json",
    lambda: f".aidlc-engine/review/intent-capture/stage/{rc_hex(16)}/1.json", lambda: f"/.aidlc-engine/reviews/intent-capture/stage/{rc_hex(16)}/1.json",
    lambda: f".aidlc-engine/reviews/../reviews/intent-capture/stage/{rc_hex(16)}/1.json", lambda: f".aidlc-engine/reviewsx/intent-capture/stage/{rc_hex(16)}/1.json",
    lambda: f".aidlc-engine/reviews/intent-capture/units/auth/{rc_hex(16)}/1.json/", lambda: f".aidlc-reviews/intent-capture/stage/{rc_hex(16)}/1.JSON",
    lambda: f".aidlc-engine/reviews/intent-capture/stage/{rc_hex(16)}/١.json", lambda: "",
    lambda: f".aidlc-engine/reviews/intent-capture/stage/{rc_hex(16)}/1.jsonx", lambda: f".aidlc-engine/reviews/intent-capture/stage/{rc_hex(16)}/1xjson",
    lambda: f".aidlc-engine/reviewsintent-capture/stage/{rc_hex(16)}/1.json", lambda: f".aidlc-reviewscode-generation/units/auth/{rc_hex(16)}/1.json",
    lambda: f".aidlc-engine/reviews/code-generation/other/auth/{rc_hex(16)}/1.json", lambda: f".aidlc-engine/reviews/code-generation/stage/auth/{rc_hex(16)}/1.json",
    lambda: f".aidlc-engine/reviews/code-generation/units/auth/{rc_hex(15)}/1.json", lambda: f".aidlc-engine/reviews/code-generation/units/auth/{rc_hex(17)}/1.json",
    lambda: f".aidlc-engine/reviews/code-generation/units/auth/{rc_hex(16)}/0.json", lambda: f".aidlc-engine/reviews/code-generation/units/auth/{rc_hex(16)}/1.jsonx",
    lambda: f".aidlc-engine/reviews/code-generation/units/auth/{rc_hex(16)}/1xjson", lambda: f".aidlc-engine/reviews/code-generation/units/-auth/{rc_hex(16)}/1.json",
]


def rc_request(era=None):
    """A request's fields, bound: of the record era or the appendix era."""
    random_state = rb.getstate()
    rb.setstate(rc.getstate())
    fields = rb_row(era or rc.choice(["record", "record", "appendix", "appendix", "bare"]))
    rc.setstate(rb.getstate())
    rb.setstate(random_state)
    return fields


def rc_answer(request):
    """The completion that answers `request`: every field it has to echo."""
    asked_on = request["Artifact Fingerprint"]
    fields = {"Verdict": rc.choice(["READY", "NOT-READY"])}
    if rc.random() < 0.3:
        # The artifacts changed under the review: the completion says what it was requested on.
        fields["Artifact Fingerprint"] = "sha256:" + rc_hex(64)
        fields["Request Fingerprint"] = asked_on
    else:
        fields["Artifact Fingerprint"] = asked_on
        if rc.random() < 0.3:
            fields["Request Fingerprint"] = asked_on
    for name in ("Request Id", "Review Appendix Artifact", "Review Appendix Offset", "Review Appendix Prior Digest", "Review Appendix Prior Length", "Review Challenge",
                 "Unit Source Fingerprint"):
        if name in request:
            fields[name] = request[name]
    if "Source Fingerprint" in request:
        fields["Request Source Fingerprint"] = fields["Source Fingerprint"] = request["Source Fingerprint"]
    if "Request Id" in request or rc.random() < 0.3:
        fields["Review Record"] = rc.choice(RC_PATHS)()
        fields["Review Record Digest"] = "sha256:" + rc_hex(64)
    return fields


RC_CHANGES = {
    "Verdict": lambda: rc.choice(["READY", "NOT-READY", "ready", "Ready", "NOT READY", "", "PASS"]),
    "Artifact Fingerprint": lambda: rc.choice(["sha256:" + rc_hex(64), "sha256:" + rc_hex(63), rc_hex(64), ""]),
    "Request Fingerprint": lambda: rc.choice(["sha256:" + rc_hex(64), "nope", ""]),
    "Request Id": lambda: rc.choice(["review:" + rc_hex(32), "none", ""]),
    "Review Appendix Artifact": lambda: rc.choice(["x.md", "y.md", ""]),
    "Review Appendix Offset": lambda: rc.choice(["0", "12", "4096", "012", "0004096", "12.0", "9007199254740993", "x", ""]),
    "Review Appendix Prior Digest": lambda: rc.choice(["none", "sha256:" + rc_hex(64), ""]),
    "Review Appendix Prior Length": lambda: rc.choice(["0", "1", "12", "4096", "012", "00", "1e1", "x", ""]),
    "Review Challenge": lambda: rc.choice(["review:" + rc_hex(32), ""]),
    "Request Source Fingerprint": lambda: rc.choice([rc_hex(40), rc_hex(64), "unbindable", ""]),
    "Source Fingerprint": lambda: rc.choice([rc_hex(40), rc_hex(64), "unbindable", ""]),
    "Unit Source Fingerprint": lambda: rc.choice(["sha256:" + rc_hex(64), "unbindable", ""]),
    "Review Record": lambda: rc.choice(RC_PATHS + RC_BAD_PATHS + RC_BAD_PATHS)(),
    "Review Record Digest": lambda: rc.choice(["sha256:" + rc_hex(64), "sha256:" + rc_hex(64), "sha256:" + rc_hex(63), "sha256:" + rc_hex(64).upper(), rc_hex(64), "none", ""]),
}


def rc_block(event, fields):
    rows = list(fields.items())
    rc.shuffle(rows)
    lines = "".join(f"**{name}**: {value}\n" for name, value in rows)
    return f"\n## Review\n**Timestamp**: 2026-01-05T10:00:00Z\n**Event**: {event}\n**Stage**: intent-capture\n{lines}\n---\n"


for _ in range(scale * 300):
    request = rc_request()
    answer = rc_answer(request)
    for _ in range(rc.choice([0, 0, 1, 1, 1, 2, 3])):
        name = rc.choice(list(RC_CHANGES))
        if rc.random() < 0.3:
            answer.pop(name, None)
        elif name in ("Request Source Fingerprint", "Source Fingerprint") and "Source Fingerprint" in request and rc.random() < 0.3:
            # One of the two source fields says what the request bound, and the other does not.
            answer[name] = request["Source Fingerprint"]
        else:
            answer[name] = RC_CHANGES[name]()
    add("review_completion", request=rc_block("REVIEW_REQUESTED", request), completion=rc_block("REVIEW_COMPLETED", answer))
# Every shape of a record's path, right and wrong, on a completion that otherwise answers its request.
for shape in RC_PATHS + RC_BAD_PATHS:
    for _ in range(3):
        request = rc_request()
        answer = rc_answer(request)
        answer["Review Record"], answer["Review Record Digest"] = shape(), "sha256:" + rc_hex(64)
        add("review_completion", request=rc_block("REVIEW_REQUESTED", request), completion=rc_block("REVIEW_COMPLETED", answer))


# --- review_record: the review a completion names ----------------------------
#
# A verdict leaves the review as a JSON document in the record, and its row
# names the document and pins its bytes. The document is a review record when
# every field is of its kind (`parseReviewRecordBytes`), and it is the review
# the row says when stage, unit, workflow, pass, reviewer, verdict, request and
# fingerprints agree (`reviewRecordMatchesCompletion`). A completion carries
# its verified review when it answers the request and the record it names is
# that review (`completionCarriesVerifiedReview`); a request from before
# request ids may be answered with no record. The cases start from a record
# and a completion that agree and change up to two fields of each.
# (Nothing in a record's text is a name the two engines spell differently: its
# digest is taken over the bytes, and has to be the same for both.)
import hashlib
rr = random.Random(seed * 7919 + 24)
RR_WRONG = [None, 1, 0, -1, 1.5, "x", "", True, False, [], ["R-1"], {}, "1", 2]


def rr_finding(derived=False):
    finding = {"id": f"R-{rr.randrange(1, 30)}", "severity": rr.choice(["high", "low", ""]), "location": "a.md:3", "finding": "It is wrong.",
               "required_action": "Fix it.", "status": rr.choice(["New", "Unresolved", "Resolved", "Accepted risk", "Rejected: not ours", "Rejected: x", "Rejected: a\nb"])}
    if derived:
        for key, values in (("decided_at_severity", ["high"]), ("reviewer_note", ["seen"]), ("reopened_reason", ["again"]),
                            ("earlier_decision", ["Accepted risk", "Rejected: no", "Rejected: a\nb"]), ("related_finding_id", ["R-2", "R-10"]),
                            ("not_rechecked", [True, False]), ("resolved_by_reviewer", [True]), ("resolved_in_review", [False]), ("introduced_in_review", [True])):
            if rr.random() < 0.3:
                finding[key] = rr.choice(values)
    return finding


def rr_break(record):
    """One change to a record: a field of another kind, gone, or a finding that is not one."""
    kind = rr.choice(["field", "field", "gone", "finding", "derived", "extra"])
    if kind == "field":
        record[rr.choice(list(record))] = rr.choice(RR_WRONG)
    elif kind == "gone":
        record.pop(rr.choice(list(record)), None)
    elif kind == "extra":
        record[rr.choice(["note", "Stage", "derived_findings"])] = rr.choice([None, "x", [], [rr_finding(True)]])
    else:
        key = "findings" if kind == "finding" else "derived_findings"
        finding = rr_finding(key == "derived_findings")
        change = rr.choice(["id", "status", "kind", "gone", "option", "none"])
        if change == "id":
            finding["id"] = rr.choice(["R-", "r-1", "R-1a", "R1", 7, ["R-3"], None, "R-01", " R-1", {}, ["R-", "1"], ["R-1", None], [None, "R-1"], True])
        elif change == "status":
            finding["status"] = rr.choice(["new", "Rejected:", "Rejected: ", "Rejected:  x", "Rejected:x", "Done", "", 3, "Rejected: \tx"])
        elif change == "kind":
            finding[rr.choice(["severity", "location", "finding", "required_action", "status"])] = rr.choice([None, 1, [], True])
        elif change == "gone":
            finding.pop(rr.choice(list(finding)), None)
        elif change == "option" and key == "derived_findings":
            option = rr.choice(["decided_at_severity", "reviewer_note", "reopened_reason", "earlier_decision", "related_finding_id", "not_rechecked",
                                "resolved_by_reviewer", "resolved_in_review", "introduced_in_review"])
            finding[option] = rr.choice([None, 1, "x", "", True, "Accepted risk", "Rejected: ", "Rejected: y", "R-4", "R-", ["R-5"], "true"])
        entry = rr.choice([finding, finding, None, "x", [], 3]) if change == "none" else finding
        record[key] = (record.get(key) if isinstance(record.get(key), list) else []) + [entry]


def rr_pair():
    """A request, the completion that answers it, and the record of that review: the three agree."""
    request = rc_request()
    answer = rc_answer(request)
    answer.update({"Stage": rr.choice(["intent-capture", "code-generation"]), "Iteration": str(rr.choice([1, 1, 2, 3, 12])), "Reviewer": "architecture-reviewer-agent"})
    if rr.random() < 0.3:
        answer["Unit"] = rr.choice(["auth", "billing"])
    if rr.random() < 0.2:
        answer["Workflow"] = f"single-stage:{answer['Stage']}"
    record = {"version": 1, "stage": answer["Stage"], "unit": answer.get("Unit"), "workflow": answer.get("Workflow"), "attempt": rc_hex(16),
              "iteration": int(answer["Iteration"]), "reviewer": answer["Reviewer"], "verdict": answer["Verdict"], "request_id": answer.get("Request Id"),
              "request_challenge": answer.get("Review Challenge"), "artifact_fingerprint": answer["Artifact Fingerprint"],
              "source_fingerprint": answer.get("Source Fingerprint"), "unit_source_fingerprint": answer.get("Unit Source Fingerprint"),
              "findings": [rr_finding() for _ in range(rr.choice([0, 0, 1, 2]))], "body": "## Review\n\nIt reads well.\n", "recorded_at": "2026-01-05T10:00:00Z"}
    return request, answer, record


def rr_case(request, answer, record, form, named):
    """The case of a record written in `form`, with the completion naming it as `named` says."""
    text = (json.dumps(record, indent=2, ensure_ascii=False) + "\n" if form == "pretty" else json.dumps(record, ensure_ascii=False) if form == "compact"
            else json.dumps(record, indent=2)[:-3] if form == "broken" else rr.choice(["[]", "null", "\"x\"", "7", "", "{}"]))
    digest = "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()
    if named in ("right", "wrong", "bad"):
        answer["Review Record"] = rr.choice(RC_PATHS)() if named != "bad" else "nope.json"
        answer["Review Record Digest"] = digest if named == "right" else "sha256:" + rc_hex(64)
    elif named == "none":
        answer.pop("Review Record", None)
        answer.pop("Review Record Digest", None)
    else:
        answer["Review Record"] = rr.choice(RC_PATHS)()
        answer.pop("Review Record Digest", None)
    add("review_record", text=text, request=rc_block("REVIEW_REQUESTED", request), completion=rc_block("REVIEW_COMPLETED", answer))


for _ in range(scale * 250):
    request, answer, record = rr_pair()
    if rr.random() < 0.3:
        record["derived_findings"] = [rr_finding(True) for _ in range(rr.choice([0, 1, 2]))]
    for _ in range(rr.choice([0, 0, 0, 0, 0, 1, 1, 2])):
        rr_break(record)
    # The row may say the same in other words, or something else.
    for _ in range(rr.choice([0, 0, 0, 0, 0, 1, 1, 2])):
        name = rr.choice(["Stage", "Unit", "Workflow", "Iteration", "Reviewer", "Verdict", "Request Id", "Artifact Fingerprint", "Source Fingerprint",
                          "Unit Source Fingerprint", "Review Challenge"])
        if name == "Iteration" and rr.random() < 0.8:
            answer[name] = rr.choice([f"0{answer[name]}", f"{answer[name]}.0", f"{answer[name]}e0", "0x1", "", "one", "2", "1"])
        elif rr.random() < 0.4:
            answer.pop(name, None)
        else:
            answer[name] = rr.choice(["", "x", "READY", "NOT-READY", "auth", "intent-capture", "sha256:" + rc_hex(64), "review:" + rc_hex(32)])
    rr_case(request, answer, record, rr.choice(["pretty"] * 5 + ["compact", "compact", "broken", "other"]), rr.choice(["right"] * 6 + ["wrong", "none", "path", "bad"]))

# Each field a finding may or must have, as each kind of value, in a record that is otherwise the review its completion names.
RR_VALUES = [None, 1, 0, "x", "", True, False, [], {}, "R-7", "R-", ["R-7"], ["R-", "7"], ["R-7", None], "Accepted risk", "Rejected: no", "Rejected: a\nb", "Rejected: ",
             ["Rejected: no"], ["Rejected:", " no"], "New", "Rejected: \n"]
for key in ("id", "severity", "location", "finding", "required_action", "status", "decided_at_severity", "reviewer_note", "reopened_reason", "earlier_decision",
            "related_finding_id", "not_rechecked", "resolved_by_reviewer", "resolved_in_review", "introduced_in_review"):
    for value in RR_VALUES:
        for where in ("findings", "derived_findings"):
            request, answer, record = rr_pair()
            finding = rr_finding(where == "derived_findings")
            finding[key] = value
            record[where] = [finding]
            rr_case(request, answer, record, "pretty", "right")
# The pass of a record as each kind of number, and as no number, with a completion that says the same.
for value in (0, -1, 1.5, 1.0, 2, 100, 1e2, "1", None, True, 2.000001, -0.0):
    for _ in range(3):
        request, answer, record = rr_pair()
        record["iteration"] = value
        answer["Iteration"] = "1" if isinstance(value, (str, bool)) or value is None else json.dumps(value)
        rr_case(request, answer, record, "pretty", "right")
# A completion with no pass, on a record that is otherwise its review.
for _ in range(12):
    request, answer, record = rr_pair()
    answer.pop("Iteration")
    rr_case(request, answer, record, "pretty", "right")


# --- review_accounting: the reviews of one attempt, counted -------------------
#
# The requests of a stage's current attempt, for one reviewer and one unit (or
# the stage): how many, how many the budget counts, which passes still wait
# for a verdict and with what binding, whether the one recovery is spent, and
# whether a tie across shards leaves the order untold
# (`reviewAttemptAccounting`). A verdict closes its request when it carries the
# verified review, read from the record's folder (`readReviewRecord`). The
# cases are ledgers with the stories of a review (asked, answered, asked again,
# retried, replaced, recovered) among boundaries, bolts and unit rows, and the
# review records those verdicts name, there or not.
ra = random.Random(seed * 7919 + 25)
RA_REVIEWER = "architecture-reviewer-agent"


def ra_review(slug, unit, workflow, iteration, files, era=None):
    """A request and the verdict that answers it, as rows' fields, with the verdict's record written to `files`."""
    request = rc_request(era)
    answer = rc_answer(request)
    scope = {"Stage": slug, "Reviewer": RA_REVIEWER, "Iteration": str(iteration)}
    if unit is not None:
        scope["Unit"] = unit
    if workflow is not None:
        scope["Workflow"] = workflow
    answer.update(scope)
    record = {"version": 1, "stage": slug, "unit": unit, "workflow": workflow, "attempt": rc_hex(16), "iteration": iteration, "reviewer": RA_REVIEWER,
              "verdict": answer["Verdict"], "request_id": answer.get("Request Id"), "request_challenge": answer.get("Review Challenge"),
              "artifact_fingerprint": answer["Artifact Fingerprint"], "source_fingerprint": answer.get("Source Fingerprint"),
              "unit_source_fingerprint": answer.get("Unit Source Fingerprint"), "findings": [], "body": "It reads well.\n", "recorded_at": "2026-01-05T10:00:00Z"}
    answer.pop("Review Record", None)
    answer.pop("Review Record Digest", None)
    kept = ra.choice(["there"] * 6 + ["gone", "edited", "other", "unnamed", "elsewhere"])
    if kept != "unnamed":
        if kept == "other":
            # A true record of another review: another pass.
            record["iteration"] = iteration + 1
        text = json.dumps(record, indent=2) + "\n"
        path = (f".aidlc-engine/reviews/{slug}/stage/{rc_hex(16)}/{iteration}.json" if unit is None
                else f".aidlc-engine/reviews/{slug}/units/{unit}/{rc_hex(16)}/{iteration}.json")
        answer["Review Record"] = path if kept != "elsewhere" else f"reviews/{iteration}.json"
        answer["Review Record Digest"] = "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()
        if kept != "gone":
            files[path] = text if kept != "edited" else text.replace("It reads well.", "It reads badly.")
    return {**request, **scope}, answer


def ra_row(kind, fields, extra=()):
    rows = list(fields.items()) + list(extra)
    return kind, "".join(f"**{name}**: {value}\n" for name, value in rows)


def ra_story(slug, unit, workflow, files, restart=None):
    """The rows of a review, in the order they happen."""
    other_unit = ra.choice([name for name in RW_UNITS if name != unit])
    passes = {}

    def asked(iteration, *extra, of=unit, run=workflow):
        request, answer = ra_review(slug, of, run, iteration, files)
        if of == unit and run == workflow:
            passes[iteration] = request
        return ra_row("REVIEW_REQUESTED", request, extra), ra_row("REVIEW_COMPLETED", answer)

    def again(iteration, *extra):
        """The pending request of the pass, recorded again as it was."""
        return ra_row("REVIEW_REQUESTED", passes[iteration], extra)

    replaces = lambda iteration: ("Replaces Request Id", passes[iteration].get("Request Id", "none"))
    retry, recovery, own_file = ("Retry", "pending-request"), ("Recovery", "stale-receipt"), ("Review File", "review.md")
    first, first_done = asked(1)
    shape = ra.randrange(16) if restart is None else restart
    if shape == 0:
        return [first]
    if shape == 1:
        return [first, first_done]
    if shape == 2:
        second, second_done = asked(2, own_file)
        return [first, first_done, second, second_done]
    if shape == 3:
        second, _ = asked(2)
        return [first, first_done, second]
    if shape == 4:
        return [first, again(1, retry)]
    if shape == 5:
        return [first, again(1, retry), first_done]
    if shape == 6:
        replacement, replacement_done = asked(1, replaces(1))
        return [first, replacement] + ([replacement_done] if ra.random() < 0.5 else [])
    if shape == 7:
        replacement, _ = asked(1, ("Replaces Request Id", ra.choice(["review:" + rc_hex(32), "none", ""])))
        return [first, replacement]
    if shape == 8:
        second, second_done = asked(2, recovery)
        return [first, first_done, second] + ([second_done] if ra.random() < 0.5 else [])
    if shape == 9:
        elsewhere, elsewhere_done = asked(1, of=other_unit if unit is not None else ra.choice(RW_UNITS))
        return [first, elsewhere, elsewhere_done]
    if shape == 10:
        alone, alone_done = asked(1, run=None if workflow is not None else f"single-stage:{slug}")
        return [first, alone, alone_done]
    if shape == 11:
        return [first_done, first]
    if shape == 12:
        # A pass that is no pass, and a request that binds nothing.
        broken = dict(passes[1])
        broken[ra.choice(["Iteration", "Artifact Fingerprint"])] = ra.choice(["0", "01", "x", "", "1.0"])
        return [ra_row("REVIEW_REQUESTED", broken), first_done]
    if shape == 13:
        another = dict(passes[1])
        another[ra.choice(["Stage", "Reviewer"])] = "another"
        return [ra_row("REVIEW_REQUESTED", another), first, first_done]
    if shape == 14:
        second, second_done = asked(2)
        return [first, second, second_done, first_done]
    if shape == 15:
        replacement, replacement_done = asked(1, replaces(1), retry)
        return [first, again(1, retry), replacement, again(1, retry), replacement_done]
    # The unit finishes its step and starts it again: the passes after that are the new run's.
    step = lambda kind: (kind, rw_fields(("Stage", slug), ("Unit", unit or "ui")))
    second, second_done = asked(2, *([recovery] if ra.random() < 0.4 else []))
    third, _ = asked(3)
    return ra.choice([
        [first, first_done, step("UNIT_COMPLETED"), step("UNIT_STARTED"), second, second_done, third],
        [first, step("UNIT_COMPLETED"), step("UNIT_STARTED"), second],
        [step("UNIT_STARTED"), first, first_done, step("UNIT_COMPLETED"), second, step("UNIT_STARTED"), third],
        [first, step("UNIT_STARTED"), second, step("UNIT_COMPLETED"), third],
    ])


def ra_bolt_slug(unit):
    """The slug of the bolt that runs a unit: the unit's name when it is a slug already, else the name lowered and told apart by its hash."""
    if re.fullmatch(r"[a-z][a-z0-9-]*", unit):
        return unit
    stem = re.sub(r"^-+|-+$", "", re.sub(r"-+", "-", re.sub(r"[._]+", "-", unit.lower())))
    stem = stem if re.match(r"[a-z]", stem) else f"unit-{stem}"
    return re.sub(r"-+$", "", stem[:47]) + "-" + hashlib.sha256(unit.encode()).hexdigest()[:16]


def ra_boundary(slug, unit):
    """A row that may start the attempt again, or the unit's step."""
    named = unit or ra.choice(RW_UNITS)
    bolt = lambda kind, field, with_slug: (kind, rw_fields((field, ra.choice([named, named, f"ui, {named}", "ui"])),
                                                           ("Bolt slug", ra.choice([ra_bolt_slug(named), ra_bolt_slug(named), named, "x"]) if with_slug else None),
                                                           ("Batch number", "2")))
    return ra.choice([
        ("STAGE_STARTED", rw_fields(("Stage", slug))), ("STAGE_STARTED", rw_fields(("Stage", slug), ("Workflow", f"single-stage:{slug}"))),
        ("STAGE_COMPLETED", rw_fields(("Stage", slug), ("Workflow", f"single-stage:{slug}"))), ("STAGE_COMPLETED", rw_fields(("Stage", slug))),
        ("STAGE_JUMPED", rw_fields(("Target", ra.choice([slug, "intent-capture", "build-and-test"])))), ("WORKFLOW_STARTED", ""),
        ("GATE_REJECTED", rw_fields(("Stage", slug), ("Unit", ra.choice([None, unit, "ui"])))),
        ("GATE_REJECTED", rw_fields(("Gate Stages", ra.choice([f"intent-capture, {slug}", "intent-capture", ""])), ("Stage", ra.choice([slug, "intent-capture"])))),
        bolt("BOLT_STARTED", "Bolt names", True), bolt("BOLT_STARTED", "Bolt names", False), bolt("BOLT_COMPLETED", "Bolt names", True),
        bolt("BOLT_COMPLETED", "Bolt names", False), bolt("BOLT_FAILED", "Failed Bolt", True), bolt("BOLT_FAILED", "Failed Bolt", False),
        ("AUDIT_MERGED", rw_fields(("Bolt slug", ra_bolt_slug(named)))),
        ("UNIT_STARTED", rw_fields(("Stage", slug), ("Unit", unit or "ui"))), ("UNIT_COMPLETED", rw_fields(("Stage", slug), ("Unit", unit or "ui"))),
        rw_policy(ra.random() < 0.5),
    ])


for _ in range(scale * 200):
    slug = ra.choice(["code-generation", "functional-design", "requirements-analysis"])
    per_unit = slug != "requirements-analysis" and ra.random() < 0.9
    unit = ra.choice(["auth", "auth", "billing", "Billing_API", "ui.v2"]) if per_unit and ra.random() < 0.7 else None
    workflow = f"single-stage:{slug}" if ra.random() < 0.15 else None
    files = {}
    script = []
    # One case in six is a solo unit-major walk in which the unit starts its step again.
    again = unit is not None and workflow is None and ra.random() < 0.25
    for _ in range(ra.choice([1, 1, 2])):
        story = ra_story(slug, unit, workflow, files, 16 if again else None)
        places = sorted(ra.randrange(len(script) + 1) for _ in story)
        for offset, (place, row) in enumerate(zip(places, story)):
            script.insert(place + offset, row)
    for _ in range(ra.choice([0, 0, 1, 2, 3, 5])):
        script.insert(ra.randrange(len(script) + 1), ra_boundary(slug, unit))
    instants = [f"2026-01-05T10:00:{second:02d}Z" for second in range(ra.choice([2, 4, 8, 8]))]
    shards = [[] for _ in range(ra.choice([1, 1, 1, 2, 2, 3]))]
    clock = 0
    for kind, fields in script:
        clock = min(len(instants) - 1, clock + ra.choice([0, 1, 1]))
        shards[ra.randrange(len(shards))].append(f"\n## Row\n**Timestamp**: {instants[clock]}\n**Event**: {kind}\n{fields}\n---\n")
    names = ["laptop-abc123.md", "desktop-def456.md", "server-0a1b2c.md"]
    state = rw_state(stage_major=ra.random() < 0.3)
    if again and ra.random() < 0.85:
        state = ("# AI-DLC State\n\n## Workflow\n- **Scope**: feature\n" + ra.choice(["- **Construction Iteration**: unit-major\n", "- **Construction Checkpoints**: enabled\n"])
                 + ("- **Unit Ownership**: team\n" if ra.random() < 0.15 else ""))
    add("review_accounting", state=state, slug=slug, per_unit=per_unit, workspace_requires=ra.random() < 0.4, reviewer=RA_REVIEWER,
        unit=unit if ra.random() < 0.95 else ra.choice(["bad name", ""]), workflow=workflow,
        shards=[{"shard": names[index], "content": "# AI-DLC Audit Log\n" + "".join(rows)} for index, rows in enumerate(shards)], files=files)
# A request and its verdict in one shard, with the verdict's record kept in each way a record can be kept: as it was
# written, behind a link, under a folder that is a link, with a second name, edited, of another review, too large, gone.
for kept in ("plain", "link", "folder link", "second name", "edited", "gone", "large", "padded"):
    for unit in (None, "auth"):
        for _ in range(2):
            files, links, hard, pad = {}, {}, {}, {}
            request, answer = ra_review("code-generation", unit, None, 1, {}, "record")
            record = {"version": 1, "stage": "code-generation", "unit": unit, "workflow": None, "attempt": rc_hex(16), "iteration": 1, "reviewer": RA_REVIEWER,
                      "verdict": answer["Verdict"], "request_id": answer.get("Request Id"), "request_challenge": answer.get("Review Challenge"),
                      "artifact_fingerprint": answer["Artifact Fingerprint"], "source_fingerprint": answer.get("Source Fingerprint"),
                      "unit_source_fingerprint": answer.get("Unit Source Fingerprint"), "findings": [], "body": "It reads well.\n", "recorded_at": "2026-01-05T10:00:00Z"}
            text = json.dumps(record, indent=2) + "\n"
            # Past the size a record may have, and just at it: the file is the record and then that many spaces, which
            # the case names instead of holding.
            padding = 0 if kept not in ("large", "padded") else 4 * 1024 * 1024 - len(text) + (1 if kept == "large" else 0)
            folder = f".aidlc-engine/reviews/code-generation/{'stage' if unit is None else 'units/' + unit}/{rc_hex(16)}"
            path = f"{folder}/1.json"
            answer["Review Record"], answer["Review Record Digest"] = path, "sha256:" + hashlib.sha256((text + " " * padding).encode("utf-8")).hexdigest()
            if kept in ("plain", "second name", "large", "padded"):
                files[path] = text
            if padding:
                pad[path] = padding
            if kept == "edited":
                files[path] = text.replace("It reads well.", "It reads badly.")
            if kept == "link":
                files["elsewhere/1.json"], links[path] = text, "elsewhere/1.json"
            if kept == "folder link":
                files["elsewhere/1.json"], links[folder] = text, "elsewhere"
            if kept == "second name":
                hard["other-name.json"] = path
            rows = "".join(f"\n## Row\n**Timestamp**: 2026-01-05T10:00:0{second}Z\n**Event**: {kind}\n{fields}\n---\n"
                           for second, (kind, fields) in enumerate([ra_row("REVIEW_REQUESTED", request), ra_row("REVIEW_COMPLETED", answer)]))
            add("review_accounting", state="# AI-DLC State\n\n## Workflow\n- **Scope**: feature\n", slug="code-generation", per_unit=True, workspace_requires=False,
                reviewer=RA_REVIEWER, unit=unit, workflow=None, shards=[{"shard": "laptop-abc123.md", "content": "# AI-DLC Audit Log\n" + rows}],
                files=files, links=links, hard=hard, pad=pad)


# What a drawn ledger almost never tells: each as a ledger written row by row, a row being (shard, second, event, fields).
def ra_fixed(rows, unit="auth", per_unit=True, workflow=None, state="# AI-DLC State\n\n## Workflow\n- **Scope**: feature\n", slug="code-generation"):
    names = ["laptop-abc123.md", "desktop-def456.md"]
    shards = [[], []]
    for shard, second, kind, fields in rows:
        shards[shard].append(f"\n## Row\n**Timestamp**: 2026-01-05T10:00:{second:02d}Z\n**Event**: {kind}\n{fields}\n---\n")
    add("review_accounting", state=state, slug=slug, per_unit=per_unit, workspace_requires=False, reviewer=RA_REVIEWER, unit=unit, workflow=workflow,
        shards=[{"shard": names[index], "content": "# AI-DLC Audit Log\n" + "".join(rows)} for index, rows in enumerate(shards) if rows], files={})


def ra_asked(unit="auth", workflow=None, iteration=1, slug="code-generation"):
    request, _ = ra_review(slug, unit, workflow, iteration, {}, "record")
    return ra_row("REVIEW_REQUESTED", request)


UNIT_MAJOR = "# AI-DLC State\n\n## Workflow\n- **Scope**: feature\n- **Construction Iteration**: unit-major\n"
for _ in range(2):
    bolt = lambda kind, unit="auth", slug=None: (kind, rw_fields(("Failed Bolt" if kind == "BOLT_FAILED" else "Bolt names", unit), ("Bolt slug", slug)))
    merged = ("AUDIT_MERGED", rw_fields(("Bolt slug", "auth")))
    step = lambda kind, stage="code-generation", unit="auth": (kind, rw_fields(("Stage", stage), ("Unit", unit)))
    start = lambda stage="code-generation": ("STAGE_STARTED", rw_fields(("Stage", stage)))
    # A review row tied across shards with a jump alone, and with a row that is no boundary of the work.
    ra_fixed([(0, 1, *ra_asked()), (1, 1, "STAGE_JUMPED", rw_fields(("Target", "build-and-test")))])
    ra_fixed([(0, 1, *ra_asked()), (1, 1, "WORKFLOW_STARTED", "")])
    ra_fixed([(0, 1, *ra_asked()), (1, 1, *start("functional-design"))])
    # A rejection that names a unit, at a stage that does not run for each unit; and a start of the stage that a later
    # change of policy found under unit-major flooring, at such a stage and at one that does.
    ra_fixed([(0, 1, *ra_asked(unit=None)), (0, 2, "GATE_REJECTED", rw_fields(("Stage", "code-generation"), ("Unit", "auth")))], unit=None, per_unit=False, state=UNIT_MAJOR)
    ra_fixed([(0, 1, *ra_asked(unit=None)), (0, 2, "GATE_REJECTED", rw_fields(("Stage", "code-generation"), ("Unit", "auth")))], unit=None, per_unit=True, state=UNIT_MAJOR)
    for per_unit in (False, True):
        ra_fixed([(0, 1, *ra_asked(unit="auth" if per_unit else None)), (0, 2, *start()), (0, 3, *rw_policy(True))], unit="auth" if per_unit else None, per_unit=per_unit)
        ra_fixed([(0, 1, *ra_asked(unit="auth" if per_unit else None)), (0, 2, *start()), (0, 3, *rw_policy(False))], unit="auth" if per_unit else None, per_unit=per_unit)
    # A start of another stage, and the end of another stage's own run that names this stage's run.
    ra_fixed([(0, 1, *ra_asked()), (0, 2, *start("functional-design"))])
    alone = "single-stage:code-generation"
    ra_fixed([(0, 1, "STAGE_COMPLETED", rw_fields(("Stage", "functional-design"), ("Workflow", alone))), (0, 2, *ra_asked(workflow=alone))], workflow=alone)
    ra_fixed([(0, 1, *ra_asked(workflow=alone)), (0, 2, "STAGE_COMPLETED", rw_fields(("Stage", "functional-design"), ("Workflow", alone)))], workflow=alone)
    ra_fixed([(0, 1, *ra_asked(workflow=alone)), (0, 2, "STAGE_COMPLETED", rw_fields(("Stage", "code-generation"), ("Workflow", alone))), (0, 3, *ra_asked(workflow=alone, iteration=2))],
             workflow=alone)
    # A tie among the rows of the unit's own bolt: with its merge, with nothing merged, with a bolt open again, with
    # another unit's row, with a row that is no bolt's, and with a row the window does not read.
    ra_fixed([(0, 1, *bolt("BOLT_STARTED", slug="auth")), (0, 2, *bolt("BOLT_COMPLETED", slug="auth")), (1, 2, *merged), (0, 3, *ra_asked())])
    ra_fixed([(0, 1, *bolt("BOLT_STARTED")), (0, 2, *bolt("BOLT_COMPLETED")), (1, 2, *bolt("BOLT_COMPLETED")), (0, 3, *ra_asked())])
    ra_fixed([(0, 1, *bolt("BOLT_STARTED", slug="auth")), (0, 2, *bolt("BOLT_COMPLETED", slug="auth")), (1, 2, *bolt("BOLT_COMPLETED", slug="auth")), (1, 2, *merged),
              (0, 3, *ra_asked())])
    ra_fixed([(0, 1, *bolt("BOLT_STARTED")), (1, 2, *bolt("BOLT_FAILED")), (0, 2, *bolt("BOLT_FAILED")), (0, 3, *ra_asked())])
    ra_fixed([(0, 1, *bolt("BOLT_STARTED")), (0, 2, *bolt("BOLT_COMPLETED")), (0, 3, *bolt("BOLT_STARTED")), (1, 3, *bolt("BOLT_STARTED")), (0, 4, *ra_asked())])
    for other in (bolt("BOLT_STARTED", "billing"), bolt("BOLT_COMPLETED", "billing"), bolt("BOLT_FAILED", "billing"), start("functional-design"),
                  ("STAGE_COMPLETED", rw_fields(("Stage", "functional-design"))), ("ARTIFACT_CREATED", rw_fields(("Stage", "code-generation")))):
        ra_fixed([(0, 1, *bolt("BOLT_STARTED")), (0, 2, *bolt("BOLT_COMPLETED")), (1, 2, *other), (0, 3, *ra_asked())])
    ra_fixed([(0, 1, *bolt("BOLT_STARTED", slug="auth")), (0, 2, *bolt("BOLT_COMPLETED", slug="auth")), (0, 2, *merged),
              (1, 2, "STAGE_COMPLETED", rw_fields(("Stage", "functional-design"))), (0, 3, *ra_asked())])
    # A unit's step finished and started again: of another stage, of another unit, and before the attempt's boundary.
    for again in ([step("UNIT_COMPLETED"), step("UNIT_STARTED")], [step("UNIT_COMPLETED", "functional-design"), step("UNIT_STARTED", "functional-design")],
                  [step("UNIT_COMPLETED", unit="billing"), step("UNIT_STARTED", unit="billing")]):
        ra_fixed([(0, 1, *ra_asked()), (0, 2, *again[0]), (0, 3, *again[1]), (0, 4, *ra_asked(iteration=2))], state=UNIT_MAJOR)
    ra_fixed([(0, 1, *step("UNIT_COMPLETED")), (0, 2, "GATE_REJECTED", rw_fields(("Stage", "code-generation"))), (0, 3, *ra_asked()), (0, 4, *step("UNIT_STARTED")),
              (0, 5, *ra_asked(iteration=2))], state=UNIT_MAJOR)

# --- bolt_slug: the slug of the bolt that runs a unit ------------------------
#
# A unit's name is a bolt's slug when it is one already; any other name is
# lowered, its dots and underscores made hyphens, and told apart by a piece of
# its hash (`boltSlugForUnit`). A name that is no unit's name has none.
for name in ["auth", "a", "a1", "a-b", "a--b", "a-", "billing-api", "Billing_API", "ui.v2", "A", "9", "2fa", "9-lives", "a_b", "a..b", "a._-b", "a__b--c", "a_", "a.",
             "a_-", "A-", "Z9", "0", "0-", "0_", "9.", "a" * 64, "a" * 65, "A" * 64, "a" * 47 + "_" + "b" * 16, "a" * 46 + "_" + "b" * 17, "a" * 46 + "-_" + "b" * 16,
             "a" * 45 + "--_" + "b" * 16, "9" + "a" * 63, "9" * 64, "a" * 63 + "_", "A" + "-" * 62 + "b", "", " ", "-a", "_a", ".a", "a b", "a/b", "é", "a\n", "ａ"]:
    add("bolt_slug", name=name)
for _ in range(scale * 40):
    # Names drawn from what a unit's name may hold and a little that it may not, short and at the length a slug may have.
    length = ra.choice([1, 2, 3, 5, 8, 20, 46, 47, 48, 49, 63, 64, 65])
    add("bolt_slug", name="".join(ra.choice("aabz09AZ..__--" + (" /" if ra.random() < 0.03 else "")) for _ in range(length)))

# --- summary_input: a stage's questions as a review's input (M5, slice 3b-i) ---
#
# The questions a stage asks end with a summary the person confirms after the
# review. The confirmation is not what was reviewed, so the one `[Answer]:`
# line of the one summary section hashes the same whatever it says of the two
# choices; anything else on it, and everything else in the file, counts
# (`summaryInputReviewFingerprint`).
si = random.Random(seed * 7919 + 27)
SI_SUMMARY = "## Consolidated Summary Confirmation"
SI_HEADINGS = [SI_SUMMARY] * 7 + [SI_SUMMARY + " ##", SI_SUMMARY + "  ", "##  Consolidated Summary Confirmation", "## consolidated summary confirmation",
                                  "## Consolidated <!-- x --> Summary Confirmation", "Consolidated Summary Confirmation\n---", "### Consolidated Summary Confirmation",
                                  "> " + SI_SUMMARY, "- " + SI_SUMMARY, " " + SI_SUMMARY, "## Consolidated Summary"]
SI_ANSWERS = ["[Answer]:", "[Answer]: ", "[Answer]: Looks correct", "[Answer]: Request changes", "[Answer]:   Looks correct  ", "[Answer]:\tRequest changes\t",
              "[Answer]: Something else", "[Answer]: looks correct", "[Answer]: Looks correct.", " [Answer]: Looks correct", "[Answer]:Looks correct",
              "[Answer]: Looks correct <!-- chosen -->", "[Answer]: <!-- pick one -->", "[Answer]: Looks correct <!-- a --> <!-- b -->",
              "[Answer]: Looks correct <!-- a --> tail", "[Answer]: <!-- open", "[Answer]: Looks <!-- x --> correct", "<!-- lead --> [Answer]: Looks correct",
              "[Answer]: Request changes<!--c-->", "[Answer]: Looks correctRequest changes", "[Answer]: Request changes <!-- a --> <!-- open", "[answer]: Looks correct",
              "[Answer]: Looks<!-- x --> correct", "[Answer]: <!-- x -->Looks correct", "[Answer]:<!-- x --> Request changes", "[Answer]: Request<!----> changes"]
SI_BODY = ["Some text.", "- one\n- two", "## Q1\n\nWhat?\n\n[Answer]: A", "## Assumption Confirmation\n\n[Answer]: Looks correct", "```\n[Answer]: Looks correct\n```",
           "<!--\n[Answer]: Looks correct\n-->", "    [Answer]: Looks correct", "### Detail", "<div>\n[Answer]: Looks correct\n</div>",
           "```\n" + SI_SUMMARY + "\n```", "<!--\n" + SI_SUMMARY + "\n-->", "## Requested Changes Feedback\n\nNone."]


def si_file(rng):
    parts = ["# Questions"] + [rng.choice(SI_BODY) for _ in range(rng.randrange(0, 3))]
    for _ in range(rng.choice([0, 1, 1, 1, 1, 1, 2])):
        parts.append(rng.choice(SI_HEADINGS))
        parts += [rng.choice(SI_BODY[:2]) for _ in range(rng.randrange(0, 2))]
        parts += [rng.choice(SI_ANSWERS) for _ in range(rng.choice([0, 1, 1, 1, 1, 1, 2]))]
        parts += [rng.choice(SI_BODY) for _ in range(rng.randrange(0, 2))]
    text = rng.choice(["\n\n", "\n\n", "\n\n", "\n", "\r\n\r\n", "\r\r"]).join(parts) + rng.choice(["", "\n", "\n", "\r\n"])
    return ("﻿" if rng.random() < 0.06 else "") + text


for _ in range(scale * 110):
    add("summary_input", text=si_file(si))
for answer in SI_ANSWERS:
    # Every way the line is written, as the one answer of the one summary.
    add("summary_input", text=f"# Questions\n\n{SI_SUMMARY}\n\nAs understood.\n\n{answer}\n")
    add("summary_input", text=f"# Questions\r\n\r\n{SI_SUMMARY}\r\n\r\n{answer}\r\n\r\n## Q9\r\n\r\n[Answer]: B\r\n")
for heading in SI_HEADINGS[6:]:
    add("summary_input", text=f"# Questions\n\n{heading}\n\n[Answer]: Looks correct\n")
for text in ["", "\n", "[Answer]: Looks correct\n", SI_SUMMARY, f"{SI_SUMMARY}\n[Answer]: Looks correct", f"﻿{SI_SUMMARY}\n[Answer]: Request changes\n",
             f"{SI_SUMMARY}\n[Answer]: Looks correct\n{SI_SUMMARY}\n", f"{SI_SUMMARY}\n[Answer]:\n[Answer]: Looks correct\n",
             f"{SI_SUMMARY}\n[Answer]: Looks correct\n## Q2\n[Answer]: Looks correct\n", f"{SI_SUMMARY}\n## Q2\n[Answer]: Looks correct\n",
             f"## Q1\n[Answer]: Looks correct\n{SI_SUMMARY}\n[Answer]: Looks correct\n", f"{SI_SUMMARY}\n\n[Answer]: Looks correct  \n",
             f"{SI_SUMMARY}\n\n[Answer]: Looks correct <!-- a --> \n", f"{SI_SUMMARY}\n\n[Answer]: Looks correct <!-- a -->x<!-- b -->\n"]:
    add("summary_input", text=text)
for nested in ("- item\n  ", "- item\n\n  ", "1. item\n   "):
    # A heading inside a list item is not the summary's, though the line reads as one.
    add("summary_input", text=f"# Questions\n\n{nested}{SI_SUMMARY}\n\n[Answer]: Looks correct\n")
    add("summary_input", text=f"# Questions\n\n{nested}{SI_SUMMARY}\n\n{SI_SUMMARY}\n\n[Answer]: Looks correct\n")
for raw in ["ff", "fffe41", "c3", "23205175657374696f6e730a80", "efbbbf", "efbbbfefbbbf41"]:
    # Bytes that are not text hash as they are; a byte order mark is not part of the text.
    add("summary_input", hex=raw)

# --- review_snapshot: what a review is of (M5, slice 3b-i) ---------------------
#
# The declared artifacts of a stage, read as one set and fingerprinted
# (`reviewArtifactSnapshot`, `reviewArtifactFingerprint`), in a project of the
# case's own: `files`, `hex` (bytes), `dirs`, `links` and `hard` are laid out
# under the space's folder, `state` is the record's state file. `posix` marks a
# case whose answer rests on what a POSIX host says of a path through a file.
rv = random.Random(seed * 7919 + 26)
RV_RECORD = "intents/rec-1a2b3c4d"
RV_ACTIVE = {"intents/active-intent": "rec-1a2b3c4d\n"}
RV_STAGES = {
    "requirements-analysis": ("inception", ["requirements", "requirements-analysis-questions"], [], "requirements"),
    "intent-capture": ("ideation", ["intent-statement", "stakeholder-map", "intent-capture-questions"], [], "intent-statement"),
    "user-stories": ("inception", ["stories", "personas", "user-stories-assessment", "traceability"], [], "stories"),
    "market-research": ("ideation", ["competitive-analysis", "market-trends", "build-vs-buy", "market-research-questions"], [], None),
    "functional-design": ("construction", ["entities", "rules", "functional-spec", "traceability"], ["frontend-components"], "functional-spec"),
    "code-generation": ("construction", ["code-generation-plan", "unit-test-instructions", "code-summary", "traceability"], [], "code-generation-plan"),
    "reverse-engineering": ("inception", ["business-overview", "architecture", "code-structure", "api-documentation", "component-inventory", "technology-stack",
                                          "dependencies", "code-quality-assessment", "reverse-engineering-timestamp"], [], None),
}
RV_PER_UNIT = ("functional-design", "code-generation")
RV_SERIAL = [0]


def rv_file(name):
    return "traceability.json" if name == "traceability" else f"{name}.md"


def rv_text(target=False):
    """A file's text, unlike any other case's: plain, with the line ends a checkout on Windows gives, or not text at all."""
    RV_SERIAL[0] += 1
    lines = [f"# Document {RV_SERIAL[0]}", "", rv.choice(["Body.", "One.\n\nTwo.", "- a\n- b", "café", "## Part\n\ntext"])]
    if target and rv.random() < 0.55:
        # A review appended to the reviewed file, as reviews once were.
        gap = rv.choice(["", "", "\n", "\n\n", "  ", "\t\n", " \n \n"])
        tail = rv.choice(["## Review", "## Review  ", "## Review\n\nVerdict: READY", "## Review\n\n### Finding\n\ntext", "## Review\n\n## After", "## Review\n\n<h2>x</h2>",
                          "```\n## Review\n```", "## Review\n\nold\n\n## Review\n\nVerdict: READY", "## Review ##", "## Reviews"])
        lines += [gap + tail] if gap.strip(" \t") == gap and gap else [gap, tail] if gap else [tail]
    end = rv.choice(["\n", "\n", "\n", "\n", "\r\n", "\r\n", "\r"])
    text = end.join("\n".join(lines).split("\n")) + rv.choice([end, end, end, ""])
    kind = rv.random()
    if kind < 0.04:
        text = "﻿" + text
    elif kind < 0.07:
        text = text.replace("\r\n", "\r\n\x00", 1) if "\r\n" in text else text + "\x00"
    elif kind < 0.10:
        text = text.replace("\r\n", "\n", 1) if text.count("\r\n") > 1 else text + "\r"
    elif kind < 0.12:
        text = ""
    return text


def rv_state(scope=None, units=None):
    lines = ["# AI-DLC State", "", "## Workflow", f"- **Scope**: {scope if scope is not None else rv.choice(['feature', 'feature', 'mvp', 'bugfix', 'poc', 'nope', ''])}",
             "", "## Stage Progress", "- [x] intent-capture — EXECUTE"]
    units = units if units is not None else rv.choice([None, None, "x] units-generation — EXECUTE", "x] units-generation — SKIP", " ] units-generation — SKIP",
                                                         "x] units-generation", " ] units-generation — EXECUTE"])
    if units:
        lines.append(f"- [{units}")
    return "\n".join(lines + ["- [ ] code-generation — EXECUTE"]) + "\n"


def rv_dag(units):
    """The units' dependency document: each a name and, for some, a kind."""
    rows = "".join(f"  - name: {name}\n" + (f"    kind: {kind}\n" if kind else "") + "    depends_on: []\n" for name, kind in units)
    return f"# Dependencies\n\n```yaml\nunits:\n{rows}```\n"


def rv_put(case, rel, target=False, questions=False):
    """Lay one artifact where `rel` says, as a file most of the time and as each thing that is no trusted file some of the time."""
    how = rv.random()
    if how < 0.80:
        case["files"][rel] = si_file(rv) if questions and rv.random() < 0.8 else rv_text(target)
    elif how < 0.86:
        pass
    elif how < 0.90:
        case["dirs"].append(rel)
    elif how < 0.93:
        case["hex"][rel] = rv.choice(["ff", "23204180", "efbbbf2320410a0a232320526576696577", "0d", "410d0a420d0a00"])
    elif how < 0.955:
        case["files"]["elsewhere/kept.md"] = "Kept elsewhere.\n"
        case["links"][rel] = "elsewhere/kept.md"
    elif how < 0.98:
        case["files"][rel] = rv_text(target)
        case["hard"][f"elsewhere/second-{len(case['hard'])}.md"] = rel
        case["dirs"].append("elsewhere")
    else:
        # A file where a folder of the path should be.
        case["blocked"] = rel.rsplit("/", 1)[0]
        case["posix"] = True


def rv_case(slug, **fields):
    case = {"slug": slug, "unit": None, "state": rv_state(), "files": dict(RV_ACTIVE), "hex": {}, "dirs": [], "links": {}, "hard": {}, "require": rv.random() < 0.35,
            "merged": None}
    case.update(fields)
    return case


def rv_add(case):
    blocked = case.pop("blocked", None)
    if blocked is not None:
        # Nothing can be under a file.
        under = lambda rel: rel.startswith(blocked + "/")
        for key in ("files", "hex", "links"):
            case[key] = {rel: value for rel, value in case[key].items() if not under(rel)}
        case["hard"] = {rel: target for rel, target in case["hard"].items() if not under(rel) and not under(target)}
        case["dirs"] = [rel for rel in case["dirs"] if not under(rel) and rel != blocked]
        case["files"][blocked] = "In the way.\n"
    for key in ("hex", "links", "hard"):
        if not case[key]:
            del case[key]
    if not case["dirs"]:
        del case["dirs"]
    add("review_snapshot", **case)


def rv_stage_level():
    slug = rv.choice(["requirements-analysis", "requirements-analysis", "intent-capture", "user-stories", "market-research"])
    phase, produces, _, review = RV_STAGES[slug]
    case = rv_case(slug)
    for name in produces:
        rv_put(case, f"{RV_RECORD}/{phase}/{slug}/{rv_file(name)}", name == review, name.endswith("-questions"))
    roll = rv.random()
    if roll < 0.04:
        del case["files"]["intents/active-intent"]
    elif roll < 0.08:
        case["state"] = None
    elif roll < 0.11:
        # The stage's folder reached through a link.
        moved = {rel.replace(f"{RV_RECORD}/{phase}/", "moved/"): text for rel, text in case["files"].items()}
        case["files"] = moved
        case["links"] = {f"{RV_RECORD}/{phase}": "moved"}
        case["hard"], case["dirs"], case["hex"] = {}, [], {}
        case.pop("blocked", None), case.pop("posix", None)
    elif roll < 0.14:
        case["unit"] = "api"
    return case


def rv_per_unit():
    slug = rv.choice(RV_PER_UNIT)
    phase, produces, optional, review = RV_STAGES[slug]
    names = rv.sample(["api", "web", "auth", "billing-api", "docs"], rv.randrange(1, 4))
    units = [(name, rv.choice([None, None, "service", "ui", "library", "spec", "packaging"])) for name in names]
    case = rv_case(slug, state=rv_state(rv.choice(["feature", "feature", "feature", "mvp", "bugfix", "poc", "nope"])))
    dag = rv.random()
    if dag < 0.6:
        case["files"][f"{RV_RECORD}/inception/units-generation/unit-of-work-dependency.md"] = rv_dag(units)
    elif dag < 0.68:
        case["files"][f"{RV_RECORD}/inception/units-generation/unit-of-work-dependency.md"] = rv.choice([
            "# Dependencies\n\nNothing here.\n", "```yaml\nunits:\n  - nome: api\n```\n",
            "```yaml\nunits:\n  - name: api\n    depends_on: [web]\n  - name: web\n    depends_on: [api]\n```\n"])
    elif dag < 0.76:
        case["files"][f"{RV_RECORD}/runtime-graph.json"] = json.dumps(
            {"bolt_dag": {"batches": [[name for name, _ in units]], "units": [{"name": name, **({"kind": kind} if kind else {})} for name, kind in units]}})
    where = rv.random()
    for name, kind in units if where < 0.8 else []:
        for artifact in produces + optional:
            if artifact in optional and rv.random() < 0.5:
                continue
            rv_put(case, f"{RV_RECORD}/construction/{name}/{slug}/{rv_file(artifact)}", artifact == review)
    if where >= 0.7:
        for artifact in produces:
            rv_put(case, f"{RV_RECORD}/construction/{slug}/{rv_file(artifact)}", artifact == review)
    ask = rv.random()
    if ask < 0.45:
        case["unit"] = rv.choice(names + names + ["other", "", "..", "api/../web"])
    if rv.random() < 0.3:
        case["merged"] = rv.choice([[], names[:1], sorted(names), ["other"], ["web", "api"]])
    given = rv.random()
    if given < 0.15:
        case["given_state"] = None
    elif given < 0.35:
        case["given_state"] = rv_state(rv.choice(["feature", "bugfix", "poc"]))
    odd = rv.random()
    if odd < 0.03:
        case["state"] = None
    elif odd < 0.06:
        # A unit's folder reached through a link.
        case["links"][f"{RV_RECORD}/construction/linked"] = f"{RV_RECORD}/construction/{names[0]}"
    elif odd < 0.08:
        case["files"] = {rel: text for rel, text in case["files"].items() if "/construction/" not in rel}
        case["files"][f"{RV_RECORD}/construction"] = "Not a folder.\n"
        case["dirs"], case["hard"], case["links"], case["hex"] = [], {}, {}, {}
        case.pop("blocked", None), case.pop("posix", None)
    return case


def rv_codekb():
    phase, produces, _, _ = RV_STAGES["reverse-engineering"]
    case = rv_case("reverse-engineering")
    repos = rv.sample(["shop", "ledger", "site"], rv.randrange(1, 3))
    listed = rv.random()
    if listed < 0.5:
        case["files"]["intents/intents.json"] = json.dumps([{"dirName": "rec-1a2b3c4d", "slug": "rec", "uuid": "1a2b3c4d-0000-4000-8000-000000000000", "status": "in-flight",
                                                             "repos": rv.choice([repos, repos, repos + ["absent"], ["../intents"], []])}])
    for repo in repos if rv.random() < 0.85 else []:
        for name in produces:
            if rv.random() < 0.8:
                rv_put(case, f"codekb/{repo}/{rv_file(name)}")
    odd = rv.random()
    if odd < 0.05:
        case["files"] = {rel: text for rel, text in case["files"].items() if not rel.startswith("codekb/")}
        case["files"]["codekb"] = "Not a folder.\n"
        case["dirs"], case["hard"], case["links"], case["hex"] = [], {}, {}, {}
        case.pop("blocked", None), case.pop("posix", None)
        if json.loads(case["files"].get("intents/intents.json", "[{}]"))[0].get("repos"):
            # The repositories are listed, so nothing lists the folder: their files are looked for through a file.
            case["posix"] = True
    elif odd < 0.10:
        case["files"]["codekb/README.md"] = "Not a repository.\n"
    elif odd < 0.14:
        del case["files"]["intents/active-intent"]
    return case


for _ in range(scale * 55):
    rv_add(rv_stage_level())
for _ in range(scale * 60):
    rv_add(rv_per_unit())
for _ in range(scale * 15):
    rv_add(rv_codekb())


def rv_fixed(slug, files, **fields):
    case = rv_case(slug, state=fields.pop("state", rv_state("feature", "x] units-generation — EXECUTE")), require=fields.pop("require", False))
    case["files"].update(files)
    case.update(fields)
    rv_add(case)


RV_REQ = f"{RV_RECORD}/inception/requirements-analysis"
RV_QUESTIONS = f"# Questions\n\n{SI_SUMMARY}\n\nAs understood.\n\n"
for body in ["# Requirements\n\nBody.\n", "# Requirements\r\n\r\nBody.\r\n", "# Requirements\r\n\r\nBody.\n", "# Requirements\r\rBody.\r", "# Requirements\r\n\x00Body.\r\n",
             "# Requirements\r\n" + "\x01" * 3 + "\r\n", "# Requirements\r\nBody.\r\n\x1a", "# Requirements\r\nBody.\r", "\r\n", "\r", "", "﻿# Requirements\n\nBody.\n"]:
    # The same document under each way its line ends may be written, and the bytes Git would not convert.
    for answer in ("[Answer]:", "[Answer]: Looks correct", "[Answer]: Something else"):
        rv_fixed("requirements-analysis", {f"{RV_REQ}/requirements.md": body, f"{RV_REQ}/requirements-analysis-questions.md": RV_QUESTIONS + answer + "\n"})
for gap in ["\n\n", "\n", "\n\n\n", "\n \n", "\r\n\r\n", "\r\n", "\n\t\n\n", " \n", "", "\n\r\n", "\r\r", "\n\n \t"]:
    # A review appended after each kind of separator: the two boundaries are one when nothing but one line end stands before the heading.
    for lead in ("# Requirements\n\nBody.", "﻿# Requirements\n\nBody.", "# Requirements\r\n\r\nBody.", ""):
        for tail in ("## Review\n\nVerdict: READY\n", "## Review\r\n\r\nVerdict: READY\r\n", "## Review"):
            rv_fixed("requirements-analysis", {f"{RV_REQ}/requirements.md": lead + gap + tail,
                                               f"{RV_REQ}/requirements-analysis-questions.md": RV_QUESTIONS + "[Answer]:\n"})
for require in (False, True):
    # What is owed and is not a file: nothing there, a folder, and the review artifact itself.
    rv_fixed("requirements-analysis", {f"{RV_REQ}/requirements.md": "# Requirements\n"}, require=require)
    rv_fixed("requirements-analysis", {f"{RV_REQ}/requirements-analysis-questions.md": RV_QUESTIONS + "[Answer]:\n"}, require=require)
    rv_fixed("requirements-analysis", {f"{RV_REQ}/requirements.md": "# Requirements\n"}, dirs=[f"{RV_REQ}/requirements-analysis-questions.md"], require=require)
    rv_fixed("requirements-analysis", {f"{RV_REQ}/requirements-analysis-questions.md": RV_QUESTIONS}, dirs=[f"{RV_REQ}/requirements.md"], require=require)
    rv_fixed("requirements-analysis", {}, require=require)
    rv_fixed("functional-design", {f"{RV_RECORD}/inception/units-generation/unit-of-work-dependency.md": rv_dag([("web", "ui"), ("api", "service")]),
                                   f"{RV_RECORD}/construction/web/functional-design/functional-spec.md": "# Web\n",
                                   f"{RV_RECORD}/construction/web/functional-design/traceability.json": "{}\n",
                                   f"{RV_RECORD}/construction/api/functional-design/functional-spec.md": "# Api\n"}, require=require)
    for unit in ("web", "api", "other", ""):
        rv_fixed("functional-design", {f"{RV_RECORD}/inception/units-generation/unit-of-work-dependency.md": rv_dag([("web", "ui"), ("api", "service")]),
                                       f"{RV_RECORD}/construction/web/functional-design/functional-spec.md": "# Web\n",
                                       f"{RV_RECORD}/construction/web/functional-design/traceability.json": "{}\n",
                                       f"{RV_RECORD}/construction/web/functional-design/frontend-components.md": "# Parts\n",
                                       f"{RV_RECORD}/construction/api/functional-design/functional-spec.md": "# Api\n",
                                       f"{RV_RECORD}/construction/api/functional-design/entities.md": "# Entities\n",
                                       f"{RV_RECORD}/construction/api/functional-design/rules.md": "# Rules\n",
                                       f"{RV_RECORD}/construction/api/functional-design/traceability.json": "{}\n"}, unit=unit, require=require)
RV_UNIT_FILES = {f"{RV_RECORD}/construction/api/code-generation/code-generation-plan.md": "# Plan of api\n",
                 f"{RV_RECORD}/construction/web/code-generation/code-generation-plan.md": "# Plan of web\n"}
RV_STAGE_FILE = {f"{RV_RECORD}/construction/code-generation/code-generation-plan.md": "# Plan of all\n"}
for state in (rv_state("feature", ""), rv_state("bugfix", ""), rv_state("bugfix", "x] units-generation — SKIP"), rv_state("bugfix", "x] units-generation"),
              rv_state("bugfix", " ] units-generation — EXECUTE"), rv_state("nope", ""), rv_state("", ""), None):
    # Where a per-unit stage keeps its files: by unit, or at the stage when units are not planned and never ran.
    for files in (RV_UNIT_FILES, RV_STAGE_FILE, {**RV_UNIT_FILES, **RV_STAGE_FILE}, {}):
        for merged in (None, ["web"]):
            rv_fixed("code-generation", files, state=state, merged=merged)
            rv_fixed("code-generation", files, state=state, merged=merged, given_state=rv_state("bugfix", ""))
            rv_fixed("code-generation", files, state=state, merged=merged, given_state=None)
            rv_fixed("code-generation", files, state=state, merged=merged, unit="web")
RV_OTHER_STAGE = {f"{RV_RECORD}/construction/api/functional-design/functional-spec.md": "# Spec of api\n",
                  f"{RV_RECORD}/construction/web/code-generation/code-generation-plan.md": "# Plan of web\n"}
for state in (rv_state("feature", ""), rv_state("bugfix", ""), None):
    # A unit's folder with another stage's work in it and none of this one's is not a unit of this stage.
    for merged in (None, [], ["api"]):
        rv_fixed("code-generation", RV_OTHER_STAGE, state=state, merged=merged)
        rv_fixed("functional-design", RV_OTHER_STAGE, state=state, merged=merged)
RV_ASKED = {f"{RV_REQ}/requirements.md": "# Requirements\n\nBody.\n\n## Review\n\nVerdict: READY\n"}
for answer in ("[Answer]:", "[Answer]: Looks correct", "[Answer]: Something else"):
    # The questions as the artifact a review is about are read as any artifact is; and so are a stage's that asks
    # for no confirmation.
    files = {**RV_ASKED, f"{RV_REQ}/requirements-analysis-questions.md": RV_QUESTIONS + answer + "\n\n## Review\n\nVerdict: READY\n"}
    for patch in ({"review_artifact": "requirements-analysis-questions"}, {"summary_confirmation": None}, {"summary_confirmation": "if-present"},
                  {"review_artifact": None}, {"review_artifact": "nothing-declared"}):
        rv_fixed("requirements-analysis", files, patch=patch)
for patch in ({"produces_kinds": None}, {"produces_kinds": {"functional-spec": ["ui"]}}, {"produces_kinds": {"frontend-components": ["service", "ui"]}}):
    rv_fixed("functional-design", {f"{RV_RECORD}/inception/units-generation/unit-of-work-dependency.md": rv_dag([("web", "ui"), ("api", "service"), ("lib", None)]),
                                   f"{RV_RECORD}/construction/web/functional-design/functional-spec.md": "# Web\n",
                                   f"{RV_RECORD}/construction/api/functional-design/functional-spec.md": "# Api\n",
                                   f"{RV_RECORD}/construction/lib/functional-design/functional-spec.md": "# Lib\n"}, patch=patch)
for require in (False, True):
    # An optional artifact that is not there is not owed: a unit of a kind that may have one.
    rv_fixed("functional-design", {f"{RV_RECORD}/inception/units-generation/unit-of-work-dependency.md": rv_dag([("web", "ui")]),
                                   f"{RV_RECORD}/construction/web/functional-design/functional-spec.md": "# Web\n",
                                   f"{RV_RECORD}/construction/web/functional-design/traceability.json": "{}\n"}, unit="web", require=require)
for answer in ("[Answer]:", "[Answer]: Looks correct", "[Answer]: Something else"):
    # Questions a stage may leave out are read as its questions are.
    rv_fixed("requirements-analysis", {f"{RV_REQ}/requirements.md": "# Requirements\n", f"{RV_REQ}/later-questions.md": RV_QUESTIONS + answer + "\n"},
             patch={"optional_produces": ["later-questions"]})

# --- What can be done with a pending request (M5, slice 3b-iii) --------------
#
# Every review_snapshot case is also asked what can be done with each kind of
# request that waits for its verdict (`pendingRequestCurrency`,
# `pendingReviewRequestStatus`). A stage that writes the workspace binds the
# project's source as well: these have one (`source`, beside the engine's
# folder), as it is, as a checkout on Windows leaves it, and with a file an
# earlier walk recorded and today's leaves out.
RV_PLAN = {f"{RV_RECORD}/construction/code-generation/code-generation-plan.md": "# Plan of all\n",
           f"{RV_RECORD}/construction/api/code-generation/code-generation-plan.md": "# Plan of api\n"}
for source in ({}, {"src/main.ts": "export {};\n"}, {"src/main.ts": "export {};\r\n"}, {"src/main.ts": "export {};\n", ".DS_Store": "x\n"},
               {"src/main.ts": "export {};\r\n", "Thumbs.db": "x\n", "App.csproj": "<Project/>\n", "bin/a.dll": "b\n"}):
    for state in (rv_state("bugfix", ""), rv_state("feature", "")):
        for unit in (None, "api"):
            rv_fixed("code-generation", RV_PLAN, state=state, unit=unit, source=source)
            rv_fixed("code-generation", {rel: text + "\n## Review\n\nVerdict: READY\n" for rel, text in RV_PLAN.items()}, state=state, unit=unit, source=source)
# A unit's request binds the unit's own source as well: the source its manifest claims, a manifest that cannot be read,
# a source that cannot be walked.
RV_SRC = {"src/a.ts": "a\n", "src/lib/b.ts": "b\n", "web/x.ts": "x\n"}
RV_MANIFEST = f"{RV_RECORD}/construction/api/code-generation/source-manifest.json"
for manifest in (None, json.dumps({"stage": "code-generation", "unit": "api", "version": 1, "writes": [{"path": "src/a.ts"}, {"path": "src/lib/"}]}),
                 json.dumps({"stage": "code-generation", "unit": "api", "version": 1, "writes": []}), "{",
                 json.dumps({"stage": "code-generation", "unit": "web", "version": 1, "writes": []})):
    for source in (RV_SRC, {**RV_SRC, ".aidlc-source-paths.json": "{"}, {}):
        files = dict(RV_PLAN, **({RV_MANIFEST: manifest} if manifest is not None else {}))
        rv_fixed("code-generation", files, state=rv_state("feature", ""), unit="api", source=source)

# --- The source a decision reads now (M5, slice 3b-ii) ----------------------
#
# Every source_walk case is also asked what recorded values are told of the
# source (`workspaceSourceState`, `sameWorkspaceSource`). What a walk leaves
# for a later comparison is kept by the fingerprint, so these come in pairs:
# the same source with and without what an earlier walk recorded beside it.
for extra in ({"p/.DS_Store": "x\n"}, {"p/__pycache__/a.pyc": "x\n"}, {"p/bin/a.dll": "b\n", "p/App.csproj": "<Project/>\n"}):
    kept = {"p/kept-by-fingerprint.ts": "k\n", **({"p/App.csproj": "<Project/>\n"} if "p/App.csproj" in extra else {})}
    sw({**kept, **extra})
    sw(kept)
    sw({**kept, **extra})

# --- summary_evidence: do a stage's outputs descend from a confirmed summary (M5, slice 3c) ---
#
# A project with a stage's questions file, its outputs and a ledger
# (`checkSummaryConfirmationEvidence`). A row names the project's root as `{P}`
# and what was confirmed by its hash: `{NOW}` of the questions file as it is
# (`{NOWRAW}` over its bytes), `{THEN}` of the text the case says was confirmed.
se = random.Random(seed * 7919 + 28)
SE_STAGES = {"requirements-analysis": ("inception", ["requirements"]), "intent-capture": ("ideation", ["intent-statement", "stakeholder-map"]),
             "market-research": ("ideation", ["competitive-analysis", "market-trends", "build-vs-buy"])}
SE_SHARDS = ["laptop-abc123.md", "desktop-def456.md"]
SE_STATE = "# AI-DLC State\n\n## Workflow\n- **Scope**: feature\n"


def se_hex():
    return "".join(se.choice("0123456789abcdef") for _ in range(64))


def se_questions(answer="[Answer]: Looks correct", extra=""):
    return f"# Questions\n\n## Q1\n\nWhat is it for?\n\n[Answer]: A\n\n{SI_SUMMARY}\n\nAs understood.\n\n{answer}\n{extra}"


def se_row(shard, at, event, **fields):
    """A row of a shard at a second; a field's name is written with spaces for its underscores."""
    lines = "".join(f"**{name.replace('_', ' ')}**: {value}\n" for name, value in fields.items() if value is not None)
    return (shard, f"\n## Row\n**Timestamp**: 2026-01-05T10:{at // 60:02d}:{at % 60:02d}Z\n**Event**: {event}\n{lines}---\n")


def se_paths(slug):
    phase, _ = SE_STAGES[slug]
    return f"{RV_RECORD}/{phase}/{slug}", f"aidlc/spaces/default/{RV_RECORD}/{phase}/{slug}"


def se_add(slug, rows, questions=None, then=None, state=SE_STATE, given=True, workflow=None, unit=None, scope=None, outputs=None, more=None, patch=None):
    folder, _ = se_paths(slug)
    files = dict(RV_ACTIVE)
    if questions is not None:
        files[f"{folder}/{slug}-questions.md"] = questions
    for name in SE_STAGES[slug][1] if outputs is None else outputs:
        files[f"{folder}/{rv_file(name)}"] = f"# {name}\n"
    shards = {}
    for shard, text in rows:
        shards.setdefault(shard, []).append(text)
    for shard, texts in shards.items():
        files[f"{RV_RECORD}/audit/{SE_SHARDS[shard]}"] = "# AI-DLC Audit Log\n" + "".join(texts)
    files.update(more or {})
    case = {"slug": slug, "state": state, "given": given, "workflow": workflow, "unit": unit, "scope": scope, "files": files,
            "questions": questions or "", "then": then or ""}
    if patch:
        case["patch"] = patch
    add("summary_evidence", **case)


def se_receipt(shard, at, slug, scope="current", then=False, details="Looks correct", auth=None, workflow=None, **more):
    """A confirmation's receipt: under a scope (none, the current one, the earlier one), of the file as it is or as it was."""
    _, named = se_paths(slug)
    which = "THEN" if then else "NOW"
    fields = {"Stage": slug, "Checkpoint": SUMMARY_CHECKPOINT, "Questions_File": f"{named}/{slug}-questions.md", "Details": details,
              "Hash_Scope": {"current": "confirmed-content-v2", "legacy": "confirmed-content-v1", "none": None}.get(scope, scope),
              "Questions_SHA-256": "{" + which + ("RAW" if scope == "none" else "") + "}", "Summary_Authorization_Id": auth, "Workflow": workflow}
    fields.update(more)
    return se_row(shard, at, "SUMMARY_CONFIRMATION_RECORDED", **fields)


def se_write(shard, at, slug, name, auth=None, form="relative", event="ARTIFACT_CREATED"):
    _, named = se_paths(slug)
    path = f"{named}/{rv_file(name)}"
    file = {"relative": path, "token": f"<project-dir>/{path}", "token-back": "<project-dir>\\" + path.replace("/", "\\"), "absolute": "{P}/" + path,
            "moved": f"/old/place/{path}", "other": f"{named}/another.md", "tail": f"x{path}",
            # A path from the root is taken as written: one that goes round is another name.
            "dotted": "{P}/" + path.replace("/inception/", "/inception/./"), "token-alone": "<project-dir>"}[form]
    return se_row(shard, at, event, File=file, Summary_Authorization_Id=auth)


SUMMARY_CHECKPOINT = "Consolidated Summary Confirmation"


def se_story():
    slug = se.choice(list(SE_STAGES))
    outputs = SE_STAGES[slug][1]
    two = se.random() < 0.4
    tie = se.choice([0.0, 0.0, 0.3]) if two else 0.0
    clock = [0]

    def tick():
        clock[0] += 0 if se.random() < tie else se.choice([1, 1, 2])
        return clock[0]

    shard = lambda: se.randrange(2) if two else 0
    workflow = f"single-stage:{slug}" if se.random() < 0.12 else None
    ident, other = se_hex(), se_hex()
    answer = se.choice(["[Answer]: Looks correct"] * 9 + ["[Answer]:", "[Answer]: Request changes"])
    extra = se.choice([""] * 7 + ["\n## Q2\n\nMore?\n\n[Answer]: B\n", "\n## Assumption Confirmation\n\n[Answer]: Looks correct\n", "\n## Other\n\ntext\n"])
    questions = se_questions(answer, extra)
    then = questions if se.random() < 0.75 else se_questions("[Answer]: Looks correct", "\n## Q9\n\nOld?\n\n[Answer]: Z\n")
    changed = then != questions

    def receipt(**more):
        scope = se.choice(["current"] * 6 + ["none", "none", "legacy", "legacy", "confirmed-content-v9"])
        auth = se.choice([ident] * 6 + [None, None, None, "not-an-id"])
        fields = {}
        odd = se.random()
        if odd < 0.04:
            fields["Unit"] = "api"
        elif odd < 0.08:
            fields["Checkpoint"] = None
        elif odd < 0.12:
            fields["Questions_File"] = "aidlc/spaces/default/elsewhere-questions.md"
        elif odd < 0.15:
            fields["Workflow"] = "single-stage:other" if workflow is None else None
        elif odd < 0.18:
            fields["Questions_SHA-256"] = se_hex()
        fields.update(more)
        return se_receipt(shard(), tick(), slug, scope, changed and se.random() < 0.8, se.choice(["Looks correct"] * 7 + ["Request changes"]), auth,
                          workflow, **fields)

    def write(name):
        return se_write(shard(), tick(), slug, name, se.choice([ident] * 6 + [other, None, None, None]),
                        se.choice(["relative"] * 5 + ["token", "token-back", "absolute", "moved", "other", "tail"]),
                        se.choice(["ARTIFACT_CREATED", "ARTIFACT_UPDATED"]))

    rows = [se_row(0, tick(), "WORKFLOW_STARTED", Scope="feature")]
    if se.random() < 0.3:
        # An attempt before the boundary: its confirmation and its writes are not this attempt's.
        rows += [receipt()] + [write(name) for name in outputs if se.random() < 0.7]
    floor = se.choice(["start", "start", "start", "jump", "none"]) if workflow is None else se.choice(["completed", "completed", "none"])
    if floor == "start":
        rows.append(se_row(shard(), tick(), "STAGE_STARTED", Stage=slug))
    elif floor == "jump":
        rows.append(se_row(shard(), tick(), "STAGE_JUMPED", Target=se.choice([slug, slug, "feedback-optimization", "intent-capture"])))
    elif floor == "completed":
        rows.append(se_row(shard(), tick(), "STAGE_COMPLETED", Stage=slug, Workflow=workflow))
    if se.random() < 0.15:
        rows.append(se_row(shard(), tick(), "DECISION_RECORDED", Stage=slug, Options="Looks correct, Request changes", Workflow=workflow))
    if se.random() < 0.15:
        rows.append(se_row(shard(), tick(), "DECISION_RECORDED", Stage=slug, Checkpoint=SUMMARY_CHECKPOINT, Workflow=workflow))
    after = [("receipt", None) for _ in range(se.choice([0, 1, 1, 1, 1, 2]))]
    for name in outputs:
        after += [("write", name) for _ in range(se.choice([0, 1, 1, 1, 2]))]
    # The confirmation first and the writes after it, most of the time.
    if se.random() < 0.35:
        se.shuffle(after)
    rows += [receipt() if kind == "receipt" else write(name) for kind, name in after]
    state = SE_STATE + se.choice(["", "", "", "- **Guard Policy**: strict\n", "- **Guard Policy**: relaxed\n", "- **Guard Policy**: relaxed\n", "- **Guard Policy**: off\n"])
    roll = se.random()
    if roll < 0.05:
        state += "- **Summary Confirmation**: off\n"
    fields = {}
    odd = se.random()
    if odd < 0.08:
        questions, fields = None, {"patch": se.choice([None, {"summary_confirmation": "if-present"}, {"summary_confirmation": "if-present"}])}
    elif odd < 0.11:
        fields = {"unit": "api"}
    elif odd < 0.15:
        fields = {"given": False, "scope": se.choice([None, "feature", "bugfix"])}
    elif odd < 0.18:
        fields = {"patch": {"summary_confirmation": se.choice(["if-present", None])}}
    se_add(slug, rows, questions, then, state=state, workflow=workflow, **fields)


for _ in range(scale * 170):
    se_story()

SE_SLUG = "requirements-analysis"
SE_ID, SE_OTHER_ID = "a" * 64, "b" * 64
SE_START = [se_row(0, 1, "WORKFLOW_STARTED", Scope="feature"), se_row(0, 2, "STAGE_STARTED", Stage=SE_SLUG)]
for policy in ("", "- **Guard Policy**: strict\n", "- **Guard Policy**: relaxed\n", "- **Guard Policy**: off\n"):
    state = SE_STATE + policy
    # The file changed after the confirmation, under each scope; and an output saved under another confirmation, under none, and never.
    for scope in ("current", "legacy", "none"):
        se_add(SE_SLUG, SE_START + [se_receipt(0, 3, SE_SLUG, scope, True, auth=SE_ID), se_write(0, 4, SE_SLUG, "requirements", SE_ID)],
               se_questions(), se_questions("[Answer]: Looks correct", "\n## Q2\n\nMore?\n\n[Answer]: B\n"), state=state)
    for stamp in (SE_ID, SE_OTHER_ID, None, "not-an-id"):
        se_add(SE_SLUG, SE_START + [se_receipt(0, 3, SE_SLUG, auth=SE_ID), se_write(0, 4, SE_SLUG, "requirements", stamp)], se_questions(), state=state)
        se_add(SE_SLUG, SE_START + [se_write(0, 3, SE_SLUG, "requirements", stamp), se_receipt(0, 4, SE_SLUG, auth=SE_ID)], se_questions(), state=state)
    se_add(SE_SLUG, SE_START + [se_receipt(0, 3, SE_SLUG, auth=SE_ID)], se_questions(), state=state)
    se_add(SE_SLUG, SE_START + [se_receipt(0, 3, SE_SLUG, auth=SE_ID), se_write(0, 4, SE_SLUG, "requirements", SE_ID), se_write(1, 5, SE_SLUG, "requirements", SE_OTHER_ID),
                                se_write(1, 4, SE_SLUG, "requirements", None)], se_questions(), state=state)
for form in ("relative", "token", "token-back", "absolute", "moved", "other", "tail", "dotted", "token-alone"):
    # How a write names its file.
    se_add(SE_SLUG, SE_START + [se_receipt(0, 3, SE_SLUG, auth=SE_ID), se_write(0, 4, SE_SLUG, "requirements", SE_ID, form)], se_questions())
    se_add(SE_SLUG, SE_START + [se_receipt(0, 3, SE_SLUG), se_write(0, 4, SE_SLUG, "requirements", None, form)], se_questions())
# A receipt from before authorization ids is held to by order: a write after it, or after an earlier confirmation of the same answers.
SE_THEN = se_questions("[Answer]: Looks correct", "\n## Q2\n\nMore?\n\n[Answer]: B\n")
for workflow in (None, f"single-stage:{SE_SLUG}"):
    SE_OLD = lambda at, shard=0, **more: se_receipt(shard, at, SE_SLUG, workflow=workflow, **more)
    SE_SAVE = lambda at, shard=0: se_write(shard, at, SE_SLUG, "requirements")
    start = SE_START if workflow is None else [SE_START[0], se_row(0, 2, "STAGE_COMPLETED", Stage=SE_SLUG, Workflow=workflow)]
    for rows in ([SE_OLD(3), SE_SAVE(4)], [SE_SAVE(3), SE_OLD(4)], [SE_OLD(3)], [SE_OLD(3), SE_SAVE(4), SE_OLD(5)], [SE_OLD(3), SE_OLD(5)],
                 [SE_OLD(3, details="Request changes"), SE_SAVE(4), SE_OLD(5)], [SE_OLD(3, then=True), SE_SAVE(4), SE_OLD(5)],
                 [SE_OLD(3, scope="none"), SE_SAVE(4), SE_OLD(5)], [SE_OLD(3, scope="confirmed-content-v9"), SE_SAVE(4), SE_OLD(5)],
                 [SE_OLD(3, scope="legacy"), SE_SAVE(4), SE_OLD(5)], [SE_SAVE(3), SE_OLD(4), SE_OLD(5)], [SE_OLD(3), SE_OLD(4), SE_SAVE(5)],
                 [SE_OLD(3, **{"Questions_SHA-256": None}), SE_SAVE(4), SE_OLD(5)], [SE_OLD(3), SE_SAVE(4), SE_OLD(5, details="Request changes")],
                 # Ties across shards: the receipt and the write, two receipts, the receipt and the boundary.
                 [SE_OLD(3), SE_SAVE(3, 1)], [SE_OLD(3), SE_SAVE(3)], [SE_OLD(3), SE_SAVE(4, 1)], [SE_OLD(4), SE_SAVE(3, 1)], [SE_OLD(3, 1), SE_SAVE(3)],
                 [SE_OLD(3), SE_OLD(3, 1), SE_SAVE(4)], [SE_OLD(3), SE_OLD(4, 1), SE_SAVE(5)], [SE_OLD(2, 1), SE_SAVE(4)], [SE_OLD(2, 1), SE_OLD(3), SE_SAVE(4)],
                 [SE_OLD(3), SE_OLD(2, 1), SE_SAVE(4)], [SE_OLD(1, 1), SE_SAVE(4)], [SE_OLD(2), SE_SAVE(4)], [SE_OLD(3, 1), SE_OLD(3), SE_SAVE(4), SE_SAVE(4, 1)],
                 [SE_OLD(3), SE_SAVE(4), SE_OLD(5), SE_SAVE(5, 1)], [SE_OLD(3), SE_SAVE(3, 1), SE_OLD(5)], [SE_OLD(3), SE_OLD(3, 1, details="Request changes"), SE_SAVE(4)],
                 # A boundary in each shard: after both, between them, at one's instant in the other shard.
                 [se_row(1, 3, "STAGE_STARTED", Stage=SE_SLUG), SE_OLD(4), SE_SAVE(5)], [se_row(1, 3, "STAGE_STARTED", Stage=SE_SLUG), SE_OLD(3), SE_SAVE(5)],
                 [SE_OLD(3), se_row(1, 4, "STAGE_STARTED", Stage=SE_SLUG), SE_SAVE(5)], [se_row(1, 2, "STAGE_STARTED", Stage=SE_SLUG), SE_OLD(3), SE_SAVE(5)],
                 [se_row(1, 2, "STAGE_STARTED", Stage=SE_SLUG), SE_OLD(2, 1), SE_SAVE(5)], [se_row(1, 2, "STAGE_COMPLETED", Stage=SE_SLUG, Workflow=workflow), SE_OLD(3), SE_SAVE(5)],
                 [se_row(1, 2, "STAGE_COMPLETED", Stage=SE_SLUG, Workflow=workflow), SE_OLD(3, 1), SE_SAVE(5)]):
        se_add(SE_SLUG, start + rows, se_questions(), SE_THEN, workflow=workflow)
        se_add(SE_SLUG, start + rows, se_questions(), SE_THEN, workflow=workflow, state=SE_STATE + "- **Guard Policy**: relaxed\n")
# The questions file: what it answers, what stands after its summary, and none at all.
for questions in (se_questions("[Answer]:"), se_questions("[Answer]: Request changes"), se_questions("[Answer]: Looks correct\n\n[Answer]: Looks correct"),
                  se_questions(extra="\n## Other\n\ntext\n"), se_questions(extra="\n## Q2\n\nMore?\n\n[Answer]: B\n"), "# Questions\n", ""):
    for scope in ("current", "none"):
        se_add(SE_SLUG, SE_START + [se_receipt(0, 3, SE_SLUG, scope, auth=SE_ID), se_write(0, 4, SE_SLUG, "requirements", SE_ID)], questions)
for patch in (None, {"summary_confirmation": "if-present"}, {"summary_confirmation": None}):
    for asked in ([], [se_row(0, 3, "DECISION_RECORDED", Stage=SE_SLUG, Checkpoint=SUMMARY_CHECKPOINT)], [se_row(0, 1, "DECISION_RECORDED", Stage=SE_SLUG, Checkpoint=SUMMARY_CHECKPOINT)],
                  [se_row(1, 2, "DECISION_RECORDED", Stage=SE_SLUG, Checkpoint=SUMMARY_CHECKPOINT)], [se_row(0, 3, "DECISION_RECORDED", Stage="other", Checkpoint=SUMMARY_CHECKPOINT)],
                  [se_row(0, 3, "DECISION_RECORDED", Stage=SE_SLUG)], [se_row(0, 3, "DECISION_RECORDED", Stage=SE_SLUG, Checkpoint=SUMMARY_CHECKPOINT, Unit="api")],
                  [se_row(0, 3, "DECISION_RECORDED", Stage=SE_SLUG, Checkpoint=SUMMARY_CHECKPOINT, Workflow=f"single-stage:{SE_SLUG}")],
                  [se_receipt(0, 3, SE_SLUG)], [se_row(0, 3, "QUESTION_ANSWERED", Stage=SE_SLUG, Checkpoint=SUMMARY_CHECKPOINT)]):
        se_add(SE_SLUG, SE_START + asked, None, patch=patch)
        se_add(SE_SLUG, SE_START + asked, None, patch=patch, unit="api")
# A summary recorded in the plain form, which never counts: the refusal says so.
for plain in ([se_row(0, 3, "DECISION_RECORDED", Stage=SE_SLUG, Options="Looks correct, Request changes")], [se_row(0, 3, "QUESTION_ANSWERED", Stage=SE_SLUG, Details="Looks correct.")],
              [se_row(0, 3, "DECISION_RECORDED", Stage=SE_SLUG, Options="Yes, No")], [se_row(0, 3, "QUESTION_ANSWERED", Stage=SE_SLUG, Details="Fine")],
              [se_row(0, 3, "DECISION_RECORDED", Stage="other", Options="Looks correct, Request changes")],
              [se_row(0, 3, "DECISION_RECORDED", Stage=SE_SLUG, Options="Looks correct, Request changes", Checkpoint=SUMMARY_CHECKPOINT)],
              [se_row(0, 3, "QUESTION_ANSWERED", Stage=SE_SLUG, Details="Request changes", Unit="api")], [se_row(0, 3, "NOTE", Stage=SE_SLUG, Details="Looks correct")]):
    se_add(SE_SLUG, plain, se_questions())
    se_add(SE_SLUG, SE_START + plain, se_questions())
    se_add(SE_SLUG, SE_START + plain + [se_receipt(0, 4, SE_SLUG, details="Request changes")], se_questions())
# Nothing owed: the ceremony off, by the state, by the scope asked, and with no state given.
for state, fields in ((SE_STATE + "- **Summary Confirmation**: off\n", {}), (SE_STATE, {"given": False}), (SE_STATE, {"given": False, "scope": "feature"}),
                      (SE_STATE.replace("feature", "poc"), {}), (SE_STATE, {"given": False, "scope": "poc"}), ("# AI-DLC State\n", {}), (None, {"given": False})):
    se_add(SE_SLUG, SE_START, se_questions(), state=state, **fields)
    se_add(SE_SLUG, SE_START + [se_receipt(0, 3, SE_SLUG, auth=SE_ID), se_write(0, 4, SE_SLUG, "requirements", SE_ID)], se_questions(), state=state, **fields)
# What the mutants of the check showed no case told apart.
SE_RELAXED = SE_STATE + "- **Guard Policy**: relaxed\n"
for state in (SE_STATE, SE_RELAXED):
    # A unit named with no name; a row that is no receipt and reads like one; a receipt of another stage for this file.
    se_add(SE_SLUG, SE_START, None, unit="", state=state)
    se_add(SE_SLUG, SE_START + [se_row(0, 3, "ARTIFACT_UPDATED", Stage=SE_SLUG, Checkpoint=SUMMARY_CHECKPOINT, Details="Looks correct", Hash_Scope="confirmed-content-v2",
                                       Questions_File=f"{se_paths(SE_SLUG)[1]}/{SE_SLUG}-questions.md", **{"Questions_SHA-256": "{NOW}"}),
                                se_write(0, 4, SE_SLUG, "requirements")], se_questions(), state=state)
    se_add(SE_SLUG, SE_START + [se_receipt(0, 3, SE_SLUG, Stage="intent-capture"), se_write(0, 4, SE_SLUG, "requirements")], se_questions(), state=state)
    # A receipt at the boundary's instant in the other shard, with one of this attempt at that instant and one after it.
    se_add(SE_SLUG, SE_START + [se_receipt(0, 2, SE_SLUG), se_receipt(1, 2, SE_SLUG), se_write(0, 4, SE_SLUG, "requirements")], se_questions(), state=state)
    se_add(SE_SLUG, SE_START + [se_receipt(0, 3, SE_SLUG), se_receipt(1, 2, SE_SLUG), se_write(0, 4, SE_SLUG, "requirements")], se_questions(), state=state)
    # A receipt that recorded no hash; an output that is not there; an output the stage may leave out, there and never saved.
    se_add(SE_SLUG, SE_START + [se_receipt(0, 3, SE_SLUG, **{"Questions_SHA-256": None}), se_write(0, 4, SE_SLUG, "requirements")], se_questions(), state=state)
    se_add(SE_SLUG, SE_START + [se_receipt(0, 3, SE_SLUG, auth=SE_ID)], se_questions(), outputs=[], state=state)
    se_add(SE_SLUG, SE_START + [se_receipt(0, 3, SE_SLUG)], se_questions(), outputs=[], state=state)
    se_add(SE_SLUG, SE_START + [se_receipt(0, 3, SE_SLUG, auth=SE_ID), se_write(0, 4, SE_SLUG, "requirements", SE_ID)], se_questions(), state=state,
           patch={"optional_produces": ["later-notes"]}, more={f"{se_paths(SE_SLUG)[0]}/later-notes.md": "# Notes\n"})
    se_add(SE_SLUG, SE_START + [se_receipt(0, 3, SE_SLUG, auth=SE_ID), se_write(0, 4, SE_SLUG, "requirements", SE_ID)], se_questions(), state=state,
           patch={"optional_produces": ["later-notes"]})
    # The newest write in each shard at one instant, saved under other confirmations: each named once, in order.
    for stamps in ((SE_OTHER_ID, None), (None, SE_OTHER_ID), (None, None), (SE_OTHER_ID, SE_OTHER_ID), ("c" * 64, SE_OTHER_ID), (SE_OTHER_ID, SE_ID)):
        se_add(SE_SLUG, SE_START + [se_receipt(0, 3, SE_SLUG, auth=SE_ID), se_write(0, 4, SE_SLUG, "requirements", stamps[0]),
                                    se_write(1, 4, SE_SLUG, "requirements", stamps[1])], se_questions(), state=state)

# --- The source snapshots, read back (focus-evidence, focus-lifecycle) -------
#
# A recorded listing under the boundary of today's walk: what the walk has left out by name since, and what lies
# under an output directory beside a .NET project file. And paths as a person is told them.

sc = random.Random(seed * 7919 + 29)
SC_LEFT_OUT = [".DS_Store", "Thumbs.db", "desktop.ini", ".coverage", ".coverage.unit", "a.swp", "a.swo", "a.swm", "a.swn", "main.c~", "~"]
SC_NEAR = [".DS_Stores", "thumbs.db", "coverage", ".coverage_", "a.swq", "a.swl", "a.sw", "a.swpx", "~a", ".coveragex", "Desktop.ini", "__pycache__",
           "m.pyc", "x.dll", "a.ts", "README.md"]
SC_DIRS = ["", "", "src/", "src/app/", "lib/__pycache__/", "__pycache__/", "__pycache__x/", "x__pycache__/", "lib/__pycache__/deep/", "bin/", "obj/Debug/",
           "out/", "src/App/bin/", "src/App/obj/x/", "Bin/", "bins/", "src/bin/", "src/App/src/out/"]
SC_PROJECTS = ["App.csproj", "App.fsproj", "App.vbproj", "APP.CSPROJ", "App.csproj.user", "csproj", "App.proj", ".csproj", "App.csprojx", "a.VbProj"]
SC_PROJECT_DIRS = ["", "", "src/", "src/App/", "src/App/src/", "bin/"]
SC_REPOS = ["", "", "", "api", "web-app"]
# (With the engine's settings among them, the other names sort before or after both engines' names for it, and so
# does the one repository.)
SC_SETTINGS = ["aidlc.settings.json", "aidlc.settings.local.json", "aidlc.settings.yaml", "aidlc.settings.json.bak", "sub/aidlc.settings.json",
               "aidlc.settings.local.json/x"]
SC_AFTER = ["src/x.ts", "lib/__pycache__/m.pyc", "src/.DS_Store", "main.c~", "obj/x.o", "src/App.csproj", "zeta", "src/obj/y", "out/z", "App.vbproj"]
SC_MARKS = ["\x00", "\x01", "\t", "\n", "\r", "\x1f", "\x7f", "\x80", "\x9f", "‎", "‏", " ", " ", "‪", "‮", "⁦", "⁩",
            " ", "~", "\xa0", "‍", "‐", "‧", " ", "⁥", "⁪", "퟿", "", "😀", "é", "\\", "\\u000a", ", "]


def sc_oid():
    return "".join(sc.choice(SL_HEX) for _ in range(sc.choice([40, 40, 64])))


def sc_entry(named=0.7):
    roll = sc.random()
    if roll < named:
        return sc.choice(["100644", "100755"]) + " " + sc_oid()
    return sc.choice(["120000", "160000", "000000", "100664"]) + " " + sc_oid() if roll < named + 0.15 else sc_oid()


def sc_key(names, dirs=SC_DIRS, bare=0.1, repos=SC_REPOS):
    path = sc.choice(dirs) + sc.choice(names)
    return path if sc.random() < bare else sc.choice(repos) + "\x00" + path


def sc_paths():
    count = sc.choice([0, 1, 2, 3, 9, 10, 11, 12, 14])
    return ["".join(sc.choice(["src/", "a", "b", "é"] + SC_MARKS) for _ in range(sc.randint(0, 5))) for _ in range(count)]


def sc_add(recorded, current, paths=None):
    seen = {}
    for key, entry in recorded:
        seen.setdefault(key, entry)
    add("source_changed", recorded=[[key, entry] for key, entry in seen.items()], current=current, paths=sc_paths() if paths is None else paths)


def sc_current(recorded, keep=0.3, extra=()):
    current = []
    for key, entry in recorded:
        roll = sc.random()
        if roll < keep:
            current.append([key, entry])
        elif roll < keep + 0.15:
            current.append([key, sc_entry()])
    for key in extra:
        if all(key != had for had, _ in current):
            current.append([key, sc_entry()])
    sc.shuffle(current)
    return current


add("source_changed", recorded=[], current=[], paths=[])
for _ in range(60 * scale):
    recorded = [[sc_key(SC_LEFT_OUT + SC_NEAR), sc_entry()] for _ in range(sc.randint(1, 8))]
    projects = [sc.choice(SC_REPOS) + "\x00" + sc.choice(SC_PROJECT_DIRS) + sc.choice(SC_PROJECTS) for _ in range(sc.randint(0, 3))]
    if sc.random() < 0.3:
        # A project file the recorded listing had and today's does not is none.
        recorded.append([sc.choice(SC_REPOS) + "\x00" + sc.choice(SC_PROJECT_DIRS) + sc.choice(SC_PROJECTS), sc_entry()])
    sc_add(recorded, sc_current(recorded, extra=projects))
for _ in range(25 * scale):
    recorded = [[sc_key(SC_SETTINGS + SC_AFTER, dirs=[""], bare=0.25, repos=["", "", "web-app"]), sc_entry(0.85)] for _ in range(sc.randint(1, 7))]
    sc_add(recorded, sc_current(recorded, extra=[sc_key(SC_AFTER, dirs=[""], bare=0.0, repos=["", "web-app"]) for _ in range(sc.randint(0, 2))]), paths=[])
# Each name the walk leaves out, under each kind of entry, with today's listing holding the key or not.
SC_OID = "a" * 40
for name in SC_LEFT_OUT + SC_NEAR + ["lib/__pycache__/m.pyc", "__pycache__/m.pyc", "a/__pycache__", "aidlc.settings.json", "aidlc.settings.local.json"]:
    for entry in ("100644 " + SC_OID, "100755 " + SC_OID, "120000 " + SC_OID, SC_OID, "100644  " + SC_OID, "1006440 " + SC_OID):
        for key in ("\x00" + name, "api\x00" + name, name, "\x00src/" + name):
            sc_add([[key, entry], ["\x00zeta", "100644 " + SC_OID]], [["\x00zeta", "100644 " + SC_OID]], paths=[])
    sc_add([["\x00" + name, "100644 " + SC_OID]], [["\x00" + name, "100644 " + "b" * 40]], paths=[])
# An output directory beside a project file: in the same folder of the same repository, at any depth under it.
for project in SC_PROJECTS:
    for where, held in (("\x00", "\x00bin/x.dll"), ("\x00", "\x00src/bin/x.dll"), ("\x00src/", "\x00src/obj/a/b"), ("\x00src/", "\x00bin/x"), ("api\x00", "api\x00out/x"),
                        ("api\x00", "\x00out/x"), ("\x00", "api\x00out/x"), ("\x00src/", "\x00src/x/out/y"), ("\x00", "\x00bin"), ("\x00", "\x00Bin/x"), ("\x00src/", "\x00srcs/bin/x"),
                        ("\x00a/b/", "\x00a/b/c/bin/x/obj/y"), ("", "bin/x"), ("", "src/bin/x")):
        sc_add([[held, sc_entry()]], [[where + project, "100644 " + SC_OID]], paths=[])
    sc_add([["\x00bin/x.dll", "100644 " + SC_OID], ["\x00" + project, "100644 " + SC_OID]], [], paths=[])
    sc_add([["\x00bin/x.dll", "100644 " + SC_OID]], [["\x00bin/x.dll", "100644 " + SC_OID], ["\x00" + project, "100644 " + SC_OID]], paths=[])
# Each mark a path can carry, at each edge of what is written as an escape; and each count of paths about the limit.
for mark in SC_MARKS:
    sc_add([], [], paths=[f"a{mark}b", mark, mark * 2 + "x"])
for count in (0, 1, 2, 9, 10, 11, 12, 30):
    sc_add([], [], paths=[f"src/{index}.ts" for index in range(count)])
    sc_add([[f"\x00src/{index:02d}.ts", SC_OID] for index in range(count)], [], paths=[])

# The two snapshots of a stage, in a project of the case's own.
ss = random.Random(seed * 7919 + 30)
SS_PATHS = SL_PATHS + ["src/.DS_Store", "lib/__pycache__/m.pyc", "bin/x.dll", "src/App.csproj", "App.csproj", "obj/y", "main.c~", "docs/guide.md", "a%00b", "a\\0b"]
SS_SLUGS = ["code-generation"] * 6 + ["build-and-test", "a", "x-1", "z9-"]
SS_BAD_SLUGS = ["Code", "", "1a", "a_b", "a/b", "code generation", "code-generation\n", "..", "-a", "é"]
SS_SERIAL = [0]


def ss_hex(width=64):
    return "".join(ss.choice(SL_HEX) for _ in range(width))


def ss_oid():
    return ss_hex(ss.choice([40, 40, 64]))


def ss_entry():
    return ss.choice(SL_MODES) + " " + ss_oid() if ss.random() < 0.8 else ss_oid()


def ss_listing(count, repos=("",)):
    seen = {}
    while len(seen) < count:
        seen[ss.choice(repos) + "\x00" + ss.choice(SS_PATHS)] = ss_entry()
    return [[key, entry] for key, entry in seen.items()]


def ss_current(listing):
    current = []
    for key, entry in listing:
        roll = ss.random()
        if roll < 0.5:
            current.append([key, entry])
        elif roll < 0.7:
            current.append([key, ss_entry()])
    for key, entry in ss_listing(ss.randint(0, 3)):
        if all(key != had for had, _ in current):
            current.append([key, entry])
    ss.shuffle(current)
    return current


SS_ROW = "\tsrc/new.ts\t100644\t" + "c" * 40 + "\n"
SS_BASELINE_OPS = [("crlf", None), ("append", "x\n"), ("append", SS_ROW), ("append", "\r\n"), ("write", ""), ("write", SS_ROW), ("remove", None), ("legacy", None),
                   ("legacy-write", "garbage\n"), ("legacy-write", ""), ("dir", None), ("hex", "ff"), ("hex", "5c"), ("bom", None)]
SS_WORKSPACE_OPS = [("crlf", None), ("append", "x\n"), ("append", SS_ROW), ("append", SS_ROW[:-1]), ("write", ""), ("write", "workspace\t{FP}\t-\n"),
                    ("write", "workspace\t{FP}\t-"), ("write", "workspace\t{FP}\t-\n" + SS_ROW), ("write", "workspace\t{FP}\t-\r\n" + SS_ROW),
                    ("write", "workspace\t{FP}\t-\n\tsrc/a\x00b\t100644\t" + "c" * 40 + "\n"), ("write", "workspace\t" + "0" * 64 + "\t-\n" + SS_ROW),
                    ("write", "Workspace\t{FP}\t-\n" + SS_ROW), ("write", "workspace\t{FP}\t-\t\n" + SS_ROW), ("write", "workspace {FP} -\n" + SS_ROW),
                    ("write", "{FP}\n"), ("write", "﻿workspace\t{FP}\t-\n" + SS_ROW), ("write", "workspace\t{FP}\t-\n" + SS_ROW + SS_ROW),
                    ("write", "workspace\t{FP}\t-\n\n"), ("write", "workspace\t{FP}\t-\n\tsrc/a.ts\t" + "c" * 40 + "\n"),
                    ("hex", "776f726b7370616365ff"), ("remove", None), ("legacy", None), ("legacy-write", "workspace\t{FP}\t-\n" + SS_ROW), ("legacy-write", "garbage\n"),
                    ("dir", None), ("bom", None)]
SS_LINK_OPS = [("link", None), ("dirlink", None)]


def ss_add(recorded, slug="code-generation", fingerprint=None, baseline=None, tamper=(), current=None, asks=(), files=None, state=SE_STATE, posix=False):
    case = {"slug": slug, "files": dict(RV_ACTIVE) if files is None else files, "state": state,
            "recorded": {"fingerprint": ss_hex() if fingerprint is None else fingerprint, "listing": recorded}, "baseline": baseline,
            "tamper": [list(step) for step in tamper], "current": current, "asks": list(asks)}
    if posix:
        case["posix"] = True
    add("source_snapshot", **case)


def ss_tamper(links=False):
    steps = []
    for _ in range(ss.choice([0, 1, 1, 1, 2, 2, 3])):
        which = ss.choice(["baseline", "workspace"])
        op, arg = ss.choice((SS_LINK_OPS if links and ss.random() < 0.6 else SS_BASELINE_OPS if which == "baseline" else SS_WORKSPACE_OPS))
        steps.append((which, op, arg))
    return steps


for _ in range(70 * scale):
    recorded = ss_listing(ss.randint(0, 6), repos=ss.choice([("",), ("",), ("api", "web-app"), ("", "api")]))
    links = ss.random() < 0.2
    tamper = ss_tamper(links)
    ss_add(recorded, slug=ss.choice(SS_SLUGS), baseline=None if ss.random() < 0.7 else ss_listing(ss.randint(0, 3)), tamper=tamper,
           current=None if ss.random() < 0.08 else ss_current(recorded), asks=ss.sample(["", "sha256:", "x", "sha256:" + "0" * 64, "1" * 64, "sha256:zz"], ss.randint(0, 2)),
           posix=any(op in ("link", "dirlink") for _, op, _ in tamper))
# A stage with no name of one, a fingerprint that is none, no piece of work, and listings that cannot be written.
for slug in SS_BAD_SLUGS:
    ss_add(ss_listing(2), slug=slug, current=[])
for fingerprint in ("A" * 64, "a" * 63, "a" * 65, "sha256:" + "a" * 64, "", "g" * 64, "a" * 64 + "\n"):
    ss_add(ss_listing(2), fingerprint=fingerprint, current=[])
for files, state in (({}, SE_STATE), ({"intents/active-intent": "gone-00000000\n"}, SE_STATE), (dict(RV_ACTIVE), None), ({}, None)):
    ss_add(ss_listing(2), files=files, state=state, current=[])
for key, entry in (("src/a.ts", "100644 " + SC_OID), ("\x00src/a.ts", "100644"), ("\x00src/a.ts", "100644 " + SC_OID.upper()), ("\x00", SC_OID), ("-x\x00a", SC_OID),
                   ("api\x00src\x00a", SC_OID)):
    ss_add([[key, entry]], current=[])
    ss_add(ss_listing(1), baseline=[[key, entry]], current=[])
    ss_add(ss_listing(1), current=[[key, entry]])
# Each alteration by itself, of each snapshot, over one listing; then with the earlier folder holding a copy too.
SS_LISTING = [["\x00src/a.ts", "100644 " + SC_OID], ["\x00README.md", "100755 " + "b" * 40], ["\x00a\tb", "c" * 40], ["\x00src/.DS_Store", "100644 " + "d" * 40],
              ["\x00bin/x.dll", "100644 " + "e" * 40]]
SS_NOW = [["\x00src/a.ts", "100644 " + "f" * 40], ["\x00App.csproj", "100644 " + SC_OID], ["\x00docs/guide.md", "100644 " + SC_OID]]
ss_add(SS_LISTING, fingerprint="1" * 64, current=SS_NOW)
ss_add([], fingerprint="1" * 64, current=SS_NOW)
ss_add(SS_LISTING, fingerprint="1" * 64, current=None)
ss_add(SS_LISTING, fingerprint="1" * 64, baseline=[], current=SS_LISTING)
for which, ops in (("baseline", SS_BASELINE_OPS), ("workspace", SS_WORKSPACE_OPS)):
    for op, arg in ops:
        ss_add(SS_LISTING, fingerprint="1" * 64, tamper=[(which, op, arg)], current=SS_NOW)
        ss_add(SS_LISTING, fingerprint="1" * 64, tamper=[(which, "legacy-write", "workspace\t{FP}\t-\n" + SS_ROW), (which, op, arg)], current=SS_NOW)
    for op, arg in SS_LINK_OPS:
        ss_add(SS_LISTING, fingerprint="1" * 64, tamper=[(which, op, arg)], current=SS_NOW, posix=True)
        ss_add(SS_LISTING, fingerprint="1" * 64, tamper=[(which, op, arg), (which, "legacy-write", "garbage\n")], current=SS_NOW, posix=True)

# A snapshot lying where a stage's name that is none would put it is not read.
SS_EMPTY = "sha256:e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
for slug in ("a/b", "1a", "Code", "code-generation"):
    for folder in (".aidlc-engine/source-review", ".aidlc-source-review"):
        ss_add([], slug=slug, fingerprint="1" * 64, current=SS_NOW, asks=[SS_EMPTY],
               files={**RV_ACTIVE, f"{RV_RECORD}/{folder}/{slug}/workspace-111111111111.tsv": "workspace\t" + "1" * 64 + "\t-\n" + SS_ROW,
                      f"{RV_RECORD}/{folder}/{slug}/baseline-e3b0c44298fc.tsv": ""})
# An entry whose mode only ends as a file's does.
for entry in ("0100644 " + SC_OID, "x100755 " + SC_OID, " 100644 " + SC_OID):
    sc_add([["\x00src/.DS_Store", entry], ["\x00zeta", SC_OID]], [["\x00zeta", SC_OID]], paths=[])

# A baseline a row names by the hash of its bytes as they lie: with CRLF line ends, which read as the same listing, and
# with a path no key can be made of.
for content in ("\tsrc/a.ts\t100644\t" + "c" * 40 + "\r\n\tsrc/b.ts\t" + "d" * 40 + "\r\n", "\tsrc/a\x00b\t100644\t" + "c" * 40 + "\n",
                "\tsrc/a.ts\t100644\t" + "c" * 40 + "\n\tsrc/a\x00b\t" + "d" * 40 + "\r\n"):
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
    for folder in (".aidlc-engine/source-review", ".aidlc-source-review"):
        ss_add([], fingerprint="1" * 64, current=SS_NOW, asks=["sha256:" + digest],
               files={**RV_ACTIVE, f"{RV_RECORD}/{folder}/code-generation/baseline-{digest[:12]}.tsv": content})

# The folder of every stage's snapshots behind a link: nothing is made through it, the stage's own folder included.
for steps in ([("baseline", "rootlink", None)], [("workspace", "rootlink", None)], [("baseline", "remove", None), ("workspace", "remove", None)],
              [("baseline", "rootlink", None), ("baseline", "legacy-write", "garbage\n")]):
    ss_add(SS_LISTING, fingerprint="1" * 64, tamper=steps, current=SS_NOW, posix=any(op == "rootlink" for _, op, _ in steps))

# A unit's snapshot, in a project of the case's own: written into the record beside the unit's manifest and into the
# engine's folder, altered, written again, and read back under each fingerprint and unit name a row could carry.
us = random.Random(seed * 7919 + 45)
US_UNITS = ["unit-a", "auth", "u1-note-store", "A", "9lives", "with.dot", "under_score", "a-b", "x" * 64]
US_BAD_UNITS = ["", "-a", ".a", "a/b", "..", "a b", "é", "x" * 65, "a\n", "_a", "a\\b"]
US_ROW = "\tsrc/new.ts\t100644\t" + "c" * 40 + "\n"
US_OPS = [("crlf", None), ("append", "x\n"), ("append", US_ROW), ("append", "\r\n"), ("write", ""), ("write", "manifest\t{MS}\t-\n"),
          ("write", "manifest\t{MS}\t-"), ("write", "manifest\t{MS}\t-\n" + US_ROW), ("write", "Manifest\t{MS}\t-\n"), ("write", "manifest\t{MS}\t-\t\n"),
          ("write", "manifest\t" + "A" * 64 + "\t-\n"), ("write", "manifest\t{MS}\t-\n\tsrc/a\x00b\t100644\t" + "c" * 40 + "\n"),
          ("write", "workspace\t{MS}\t-\n"), ("hex", "ff"), ("bom", None), ("remove", None), ("legacy", None), ("legacy-write", "garbage\n"),
          ("legacy-write", ""), ("dir", None)]
US_LINK_OPS = [("link", None), ("dirlink", None)]


def us_listing(count, repos=("",)):
    seen = {}
    while len(seen) < count:
        seen[us.choice(repos) + "\x00" + us.choice(SS_PATHS)] = us.choice(SL_MODES) + " " + "".join(us.choice(SL_HEX) for _ in range(40)) if us.random() < 0.8 else "".join(us.choice(SL_HEX) for _ in range(us.choice([40, 64])))
    return [[key, entry] for key, entry in seen.items()]


def us_model(listing):
    claims, prefixes = [], []
    for key, _ in listing:
        roll = us.random()
        if roll < 0.4:
            claims.append(key)
        elif roll < 0.55 and "/" in key:
            prefixes.append(key[: key.rindex("/") + 1])
    if us.random() < 0.3:
        claims.append(us.choice(["", "api"]) + "\x00" + us.choice(SS_PATHS))
    if us.random() < 0.2:
        prefixes.append(us.choice(["\x00", "\x00src/", "api\x00", "\x00s"]))
    return claims, sorted(set(prefixes))


def us_add(listing, claims, prefixes, unit="unit-a", slug="code-generation", manifest=None, tamper=(), asks=(), units=(), slugs=(), files=None, state=SE_STATE,
           links=None, posix=False):
    case = {"slug": slug, "unit": unit, "files": dict(RV_ACTIVE) if files is None else files, "state": state, "listing": listing, "claims": claims,
            "prefixes": prefixes, "manifest": "".join(us.choice(SL_HEX) for _ in range(64)) if manifest is None else manifest,
            "tamper": [list(step) for step in tamper], "asks": list(asks), "units": list(units), "slugs": list(slugs)}
    if links:
        case["links"] = links
    if posix or links:
        case["posix"] = True
    add("unit_snapshot", **case)


for _ in range(60 * scale):
    listing = us_listing(us.randint(0, 6), repos=us.choice([("",), ("",), ("api", "web-app"), ("", "api")]))
    claims, prefixes = us_model(listing)
    steps = []
    for _ in range(us.choice([0, 1, 1, 1, 2, 2, 3])):
        op, arg = us.choice(US_LINK_OPS if us.random() < 0.1 else US_OPS)
        steps.append((us.choice(["unit", "evidence"]), op, arg))
    us_add(listing, claims, prefixes, unit=us.choice(US_UNITS), slug=us.choice(SS_SLUGS), tamper=steps,
           asks=us.sample(["", "sha256:", "x", "sha256:" + "0" * 64, "1" * 64, "sha256:zz"], us.randint(0, 2)),
           units=us.sample(US_UNITS + US_BAD_UNITS, us.randint(0, 2)), slugs=us.sample(SS_SLUGS + SS_BAD_SLUGS, us.randint(0, 2)),
           posix=any(op in ("link", "dirlink") for _, op, _ in steps))
# A stage or a unit with no name of one, a manifest's hash that is none, no piece of work, and listings that cannot be written.
US_LISTING = [["\x00src/a.ts", "100644 " + SC_OID], ["\x00README.md", "100755 " + "b" * 40], ["\x00a\tb", "c" * 40], ["\x00src/lib/b.ts", "100644 " + "d" * 40],
              ["api\x00src/x.ts", "100644 " + "e" * 40]]
US_CLAIMS = (["\x00src/a.ts", "\x00a\tb", "\x00gone.ts"], ["\x00src/lib/", "api\x00"])
for slug in SS_BAD_SLUGS:
    us_add(US_LISTING, *US_CLAIMS, slug=slug)
for unit in US_BAD_UNITS:
    us_add(US_LISTING, *US_CLAIMS, unit=unit)
for manifest in ("A" * 64, "a" * 63, "a" * 65, "sha256:" + "a" * 64, "", "g" * 64, "a" * 64 + "\n"):
    us_add(US_LISTING, *US_CLAIMS, manifest=manifest)
for files, state in (({}, SE_STATE), ({"intents/active-intent": "gone-00000000\n"}, SE_STATE), (dict(RV_ACTIVE), None), ({}, None)):
    us_add(US_LISTING, *US_CLAIMS, files=files, state=state)
for key, entry in (("src/a.ts", "100644 " + SC_OID), ("\x00src/a.ts", "100644"), ("\x00src/a.ts", "100644 " + SC_OID.upper()), ("\x00", SC_OID),
                   ("-x\x00a", SC_OID), ("api\x00src\x00a", SC_OID)):
    us_add([[key, entry]], [key], [])
    us_add([[key, entry]], [], [])
    us_add([[key, entry]], [], ["\x00"])
# Claims that cover nothing, everything, and each edge of a folder's prefix.
for claims, prefixes in (([], []), ([], ["\x00"]), ([], [""]), ([], ["\x00src"]), ([], ["\x00src/"]), ([], ["\x00SRC/"]), (["\x00src/a.ts/"], []),
                         (["src/a.ts"], []), ([], ["api\x00src/"]), ([], ["\x00src/lib/", "\x00src/"]), (["\x00README.md", "\x00README.md"], [])):
    us_add(US_LISTING, claims, prefixes, manifest="1" * 64)
# Each alteration by itself, of each copy, over one listing; then with the earlier folder holding a copy too.
for which in ("unit", "evidence"):
    for op, arg in US_OPS:
        us_add(US_LISTING, *US_CLAIMS, manifest="1" * 64, tamper=[(which, op, arg)], units=["auth"], slugs=["build-and-test"])
        us_add(US_LISTING, *US_CLAIMS, manifest="1" * 64, tamper=[(which, "legacy-write", "manifest\t{MS}\t-\n"), (which, op, arg)])
    for op, arg in US_LINK_OPS:
        us_add(US_LISTING, *US_CLAIMS, manifest="1" * 64, tamper=[(which, op, arg)], posix=True)
        us_add(US_LISTING, *US_CLAIMS, manifest="1" * 64, tamper=[(which, op, arg), (which, "legacy-write", "garbage\n")], posix=True)
# A record's folders behind a link before anything is written: the unit's folder, construction, the engine's folder.
for rel in ("construction", "construction/unit-a", "construction/unit-a/code-generation", ".aidlc-engine", ".aidlc-engine/source-review",
            ".aidlc-engine/source-review/code-generation"):
    us_add(US_LISTING, *US_CLAIMS, manifest="1" * 64, files={**RV_ACTIVE, "elsewhere/keep": "k\n"}, links={f"{RV_RECORD}/{rel}": "elsewhere"})
# A file or a folder already where a copy goes.
for rel in ("construction", "construction/unit-a", "construction/unit-a/code-generation", ".aidlc-engine/source-review/code-generation"):
    us_add(US_LISTING, *US_CLAIMS, manifest="1" * 64, files={**RV_ACTIVE, f"{RV_RECORD}/{rel}": "x\n"})
# A snapshot laid as a row names it, by the hash of its bytes as they lie: CRLF line ends, a BOM, a header that is none,
# a row no key can be made of, in the engine's folder or the earlier one, and only beside the manifest (which is never read).
for content in ("manifest\t" + "1" * 64 + "\t-\r\n\tsrc/a.ts\t100644\t" + "c" * 40 + "\r\n", "manifest\t" + "1" * 64 + "\t-\n",
                "\ufeffmanifest\t" + "1" * 64 + "\t-\n", "manifest\t" + "1" * 64 + "\t-", "manifest\t" + "1" * 64 + "\t-\n\tsrc/a\x00b\t100644\t" + "c" * 40 + "\n",
                "manifest\t" + "1" * 64 + "\t-\n\tsrc/a.ts\t100644\t" + "c" * 40 + "\n\tsrc/a\x00b\t" + "d" * 40 + "\r\n", "", "\n",
                "manifest\t" + "1" * 64 + "\t-\r\n", "manifest\t" + "1" * 64 + "\t-\n\tsrc/b.ts\t100644\t" + "c" * 40 + "\n\tsrc/a.ts\t" + "d" * 40 + "\n"):
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
    for folder in (".aidlc-engine/source-review/code-generation", ".aidlc-source-review/code-generation", "construction/unit-a/code-generation"):
        name = f"reviewed-source-{digest[:12]}.tsv" if folder.startswith("construction") else f"unit-unit-a-{digest[:12]}.tsv"
        us_add([], [], [], manifest="1" * 64, asks=["sha256:" + digest], units=["unit-b"],
               files={**RV_ACTIVE, f"{RV_RECORD}/{folder}/{name}": content})
# A snapshot lying where a stage's or a unit's name that is none would put it is not read.
for slug, unit in (("a/b", "unit-a"), ("1a", "unit-a"), ("code-generation", "a/b"), ("code-generation", "-a"), ("code-generation", "unit-a")):
    content = "manifest\t" + "1" * 64 + "\t-\n"
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
    us_add([], [], [], manifest="2" * 64, asks=["sha256:" + digest], units=[unit], slugs=[slug],
           files={**RV_ACTIVE, f"{RV_RECORD}/.aidlc-engine/source-review/{slug}/unit-{unit}-{digest[:12]}.tsv": content})

# --- The review receipts that still stand (focus-lifecycle) ------------------
#
# A stage's ledger after its attempt's boundary, weighed against the files: requests and verdicts of each era, with the
# review record a verdict names; writes and edits of the reviewed artifacts; the source the newest review saw; the
# baseline the stage started from. A row names the artifacts' fingerprint as `{ART}` (`{ART:<unit>}`), the source's
# as `{SRC}` and a record's digest as `{DIGEST:<path>}`: each engine puts in its own.

fr = random.Random(seed * 7919 + 31)
FR_POLICIES = ["", "", "- **Guard Policy**: strict\n", "- **Guard Policy**: relaxed\n", "- **Guard Policy**: relaxed\n", "- **Guard Policy**: off\n"]
FR_OTHER = "sha256:" + "9" * 64
FR_LISTING = "\tsrc/a.ts\t100644\t" + "c" * 40 + "\n\tsrc/gone.ts\t100644\t" + "d" * 40 + "\n"
FR_BASELINE = hashlib.sha256(FR_LISTING.encode("utf-8")).hexdigest()
FR_UNITS = ["api", "web"]
# Every project the receipts are asked of, for the attempt a guard reads from the same project (`guard_attempt`).
FR_ASKED = []


def fr_hex(width):
    return "".join(fr.choice(SL_HEX) for _ in range(width))


def fr_state(policy="", units=None, more=""):
    progress = "\n## Stage Progress\n- [x] intent-capture — EXECUTE\n" + (f"- [{units}\n" if units else "")
    return "# AI-DLC State\n\n## Workflow\n- **Scope**: feature\n" + policy + more + progress


class FrStory:
    """The rows of a stage's reviews in the order they happen, and the files beside them."""

    def __init__(self, slug, per_unit=False, two=None):
        self.slug, self.per_unit = slug, per_unit
        self.rows, self.records, self.files, self.source = [], {}, dict(RV_ACTIVE), {}
        self.after = {"files": {}, "source": {}}
        self.two = fr.random() < 0.35 if two is None else two
        self.tie = fr.choice([0.0, 0.0, 0.25]) if self.two else 0.0
        self.clock = 0
        self.serial = 0
        phase, produces, _, _ = RV_STAGES[slug]
        self.produces = [name for name in produces if not name.endswith("-questions")]
        for unit in FR_UNITS if per_unit else [None]:
            for name in produces:
                self.files[self.path(name, unit)] = f"# {name} of {unit or 'the stage'}\n"
        if per_unit:
            self.files[f"{RV_RECORD}/inception/units-generation/unit-of-work-dependency.md"] = rv_dag([(unit, None) for unit in FR_UNITS])

    def path(self, name, unit=None):
        phase = RV_STAGES[self.slug][0]
        folder = f"{phase}/{unit}/{self.slug}" if unit else f"{phase}/{self.slug}"
        return f"{RV_RECORD}/{folder}/{rv_file(name)}"

    def tick(self):
        self.clock += 0 if fr.random() < self.tie else fr.choice([1, 1, 2])
        return self.clock

    def shard(self):
        return fr.randrange(2) if self.two else 0

    def row(self, event, shard=None, at=None, **fields):
        self.rows.append(se_row(self.shard() if shard is None else shard, self.tick() if at is None else at, event, **fields))

    def write(self, unit=None, name=None, event=None, stray=False, shard=None, at=None):
        rel = self.path(name or fr.choice(self.produces), unit)
        if stray:
            # A path that names the stage's file under no one unit.
            rel = rel.replace(f"/{unit}/", "/")
        self.row(event or fr.choice(["ARTIFACT_CREATED", "ARTIFACT_UPDATED"]), shard=shard, at=at, Stage=self.slug, File="aidlc/spaces/default/" + rel)

    def edit(self, unit=None, name=None):
        """The file changes with no row to say so."""
        self.serial += 1
        self.after["files"][self.path(name or fr.choice(self.produces), unit)] = f"# Edited {self.serial}\n"

    def review(self, iteration, verdict, unit=None, era=None, art=None, said=None, source=None, recovery=False, record="there", finished=None, body="It reads well.\n",
               tie=False, unit_source=None, bypass=False, reviewer=RA_REVIEWER, workflow=None, shard=None, at=None, answer=None, echo=None):
        """A request, and the verdict that answers it when there is one."""
        era = era or fr.choice(["record", "record", "bare"])
        art = art or ("{ART:%s}" % unit if unit and self.per_unit else "{ART}")
        base = {"Stage": self.slug, "Reviewer": reviewer, "Iteration": str(iteration), "Unit": unit, "Workflow": workflow}
        request = dict(base, Artifact_Fingerprint=art)
        if era == "record":
            request["Request_Id"] = "review:" + fr_hex(32)
        if source is not None:
            request["Source_Fingerprint"] = source
        if unit_source is not None:
            request["Unit_Source_Fingerprint"] = unit_source
        if recovery:
            request["Recovery"] = "stale-receipt"
        shard = self.shard() if shard is None else shard
        at = self.tick() if at is None else at
        self.rows.append(se_row(shard, at, "REVIEW_REQUESTED", **request))
        if verdict is None:
            return

        def answer_fields(base, verdict, said, art):
            fields = dict(base, Verdict=verdict, Artifact_Fingerprint=said or art)
            if said:
                fields["Request_Fingerprint"] = art
            for name in ("Request_Id", "Unit_Source_Fingerprint"):
                if name in request:
                    fields[name] = request[name]
            if source is not None:
                fields["Request_Source_Fingerprint"] = fields["Source_Fingerprint"] = source
            # (What the completion says in place of what it should echo.)
            fields.update(echo or {})
            return fields

        placed = answer
        answer = answer_fields(base, verdict, said, art)
        if bypass:
            answer["Unit_Source_Binding_Bypass"] = "true" if bypass is True else bypass
        if finished is not None:
            answer["Review_Finished"] = finished
        if era == "record" and record != "unnamed":
            document = {"version": 1, "stage": self.slug, "unit": unit, "workflow": workflow, "attempt": fr_hex(16), "iteration": int(iteration), "reviewer": reviewer,
                        "verdict": verdict, "request_id": answer.get("Request_Id"), "request_challenge": None, "artifact_fingerprint": answer["Artifact_Fingerprint"],
                        "source_fingerprint": source, "unit_source_fingerprint": unit_source, "findings": [], "body": body, "recorded_at": "2026-01-05T10:00:00Z"}
            path = (f".aidlc-engine/reviews/{self.slug}/stage/{fr_hex(16)}/{iteration}.json" if unit is None
                    else f".aidlc-engine/reviews/{self.slug}/units/{unit}/{fr_hex(16)}/{iteration}.json")
            answer["Review_Record"] = path
            answer["Review_Record_Digest"] = "{DIGEST:" + path + "}"
            self.records[path] = json.dumps(document, indent=2) + "\n"
            if record == "gone":
                self.after["files"][f"{RV_RECORD}/{path}"] = None
            elif record == "edited":
                self.after["files"][f"{RV_RECORD}/{path}"] = self.records[path].replace('"findings": []', '"findings": [ ]')
        if placed is not None:
            self.rows.append(se_row(placed[0], placed[1], "REVIEW_COMPLETED", **answer))
        else:
            self.rows.append(se_row(1 - shard if tie else self.shard(), at if tie else self.tick(), "REVIEW_COMPLETED", **answer))

    def add(self, state, patch=None, cls=None, env=None, keep=False, posix=False):
        case = self.laid(state, patch=patch, cls=cls, env=env, keep=keep, posix=posix)
        add("review_receipts", **case)
        FR_ASKED.append(case)

    def laid(self, state, patch=None, cls=None, env=None, keep=False, posix=False):
        shards = {}
        for shard, text in self.rows:
            shards.setdefault(SE_SHARDS[shard], []).append(text)
        case = {"slug": self.slug, "state": state, "files": self.files, "records": self.records, "source": self.source, "after": self.after,
                "shards": {name: "# AI-DLC Audit Log\n" + "".join(texts) for name, texts in shards.items()}, "units": FR_UNITS if self.per_unit else [],
                "patch": {"reviewer": RA_REVIEWER, **(patch or {})}, "class": cls, "env": env or {}, "keep": keep}
        if posix:
            case["posix"] = True
        if getattr(self, "unit_source", None):
            case["unit_source"] = self.unit_source
        return case


def fr_patch():
    patch = {}
    if fr.random() < 0.3:
        patch["review_class"] = fr.choice(["adversarial", "advisory", "advisory"])
    if fr.random() < 0.4:
        patch["reviewer_max_iterations"] = fr.choice([1, 2, 3])
    return patch


def fr_passes(story, unit=None, source=None, unit_source=None, pending=True):
    """Some passes of a review of one scope: asked, answered or left waiting, with writes and edits between. With no
    `pending`, every request gets a verdict that carries its review."""
    iteration = 1
    for _ in range(fr.choice([1, 1, 2, 2, 3])):
        if fr.random() < 0.25:
            story.write(unit)
        roll = fr.random()
        verdict = None if roll < (0.15 if pending else 0.0) else "READY" if roll < 0.6 else "NOT-READY"
        said = FR_OTHER if fr.random() < 0.12 else None
        record = fr.choice(["there"] * 8 + ["gone", "gone", "edited", "unnamed"]) if pending else "there"
        finished = fr.choice([None] * 6 + ["no", "yes"]) if verdict == "NOT-READY" else None
        body = "" if verdict == "NOT-READY" and fr.random() < 0.2 else "It reads well.\n"
        story.review(iteration, verdict, unit=unit, said=said, source=source if fr.random() < 0.85 else None, recovery=fr.random() < 0.15, record=record,
                     finished=finished, body=body, tie=pending and story.two and fr.random() < 0.1, unit_source=unit_source,
                     reviewer=RA_REVIEWER if fr.random() < 0.95 else "other-reviewer-agent", workflow=None if fr.random() < 0.96 else f"single-stage:{story.slug}")
        if fr.random() < 0.2:
            story.write(unit, stray=story.per_unit and fr.random() < 0.2)
        if fr.random() < 0.15:
            story.edit(unit)
        if verdict != "NOT-READY" and fr.random() < 0.7:
            break
        iteration += fr.choice([1, 1, 1, 0])


def fr_baseline(story):
    """What the rows that open the stage say of the source, and whether the listing they name was kept."""
    kind = fr.choice(["none", "none", "kept", "kept", "kept", "lost", "unbindable", "two", "tied"])
    value = None if kind == "none" else "unbindable" if kind == "unbindable" else "sha256:" + FR_BASELINE
    if kind in ("kept", "two", "tied"):
        story.files[f"{RV_RECORD}/.aidlc-engine/source-review/{story.slug}/baseline-{FR_BASELINE[:12]}.tsv"] = FR_LISTING
    story.row("WORKFLOW_STARTED", shard=0, Scope="feature", Source_Baseline=value if kind != "two" else "sha256:" + "e" * 64)
    if kind == "tied":
        # Two rows that open the stage at one instant, in two shards, with two baselines.
        story.row("STAGE_STARTED", shard=0, at=story.clock + 1, Stage=story.slug, Source_Baseline=value)
        story.row("STAGE_STARTED", shard=1, at=story.clock + 1, Stage=story.slug, Source_Baseline="sha256:" + "e" * 64)
        story.clock += 1
    else:
        story.row("STAGE_STARTED", shard=0, Stage=story.slug, Source_Baseline=value if fr.random() < 0.7 else None)


# A stage reviewed as a whole, with no source to bind.
for _ in range(70 * scale):
    story = FrStory(fr.choice(["requirements-analysis", "intent-capture", "user-stories"]))
    story.row("WORKFLOW_STARTED", shard=0, Scope="feature")
    story.row("STAGE_STARTED", shard=0, Stage=story.slug)
    fr_passes(story)
    if fr.random() < 0.2:
        story.row(fr.choice(["SESSION_STARTED", "AUDIT_MERGED", "STAGE_JUMPED"]), Target=story.slug)
        fr_passes(story)
    story.add(fr_state(fr.choice(FR_POLICIES)), patch=fr_patch(), cls=fr.choice([None] * 8 + ["advisory", "none", "adversarial"]))
# A stage reviewed as a whole that writes the workspace: the source the newest review saw, and the baseline.
for _ in range(70 * scale):
    story = FrStory("code-generation")
    story.source = {"src/a.ts": "a\n", "src/b.ts": "b\n", "README.md": "# Project\n"}
    fr_baseline(story)
    fr_passes(story, source=fr.choice(["{SRC}"] * 6 + ["unbindable", "a" * 64, None]))
    change = fr.random()
    if change < 0.35:
        story.after["source"]["src/a.ts"] = "changed\n"
    elif change < 0.45:
        story.after["source"]["src/new.ts"] = "new\n"
    elif change < 0.55:
        # A registry the walk cannot read: the source is unreadable now.
        story.after["source"][".aidlc-source-paths.json"] = "{"
    story.add(fr_state(fr.choice(FR_POLICIES), units=" ] units-generation — SKIP"), patch={**fr_patch(), "workspace_requires": True},
              env={"AIDLC_SKIP_SOURCE_FRESHNESS": "1"} if fr.random() < 0.08 else None, keep=fr.random() < 0.6)
# A stage reviewed unit by unit.
FR_WALKS = ["", "", "- **Construction Iteration**: unit-major\n", "- **Construction Checkpoints**: enabled\n"]
for _ in range(80 * scale):
    story = FrStory("functional-design", per_unit=True)
    story.row("WORKFLOW_STARTED", shard=0, Scope="feature")
    story.row("STAGE_STARTED", shard=0, Stage=story.slug)
    for unit in fr.sample(FR_UNITS + ["ghost"], fr.choice([1, 2, 2, 3])):
        fr_passes(story, unit=unit)
        roll = fr.random()
        if roll < 0.15:
            story.row("GATE_REJECTED", Unit=unit, Stage=story.slug if fr.random() < 0.8 else "code-generation", Gate_Stages=fr.choice([None, None, f"{story.slug}, code-generation", "code-generation"]))
        elif roll < 0.25:
            story.row("BOLT_STARTED", Bolt_names=fr.choice([unit, "api, web", " api ,,web", ""]))
        elif roll < 0.4:
            story.row("GATE_APPROVED", Unit=unit, User_Input=fr.choice(["Approve", "Approve", "Request changes"]),
                      Checkpoint=fr.choice(["construction-unit", "walking-skeleton", "construction-stage"]), Stage=story.slug)
            fr_passes(story, unit=unit)
    if fr.random() < 0.15:
        fr_passes(story)
    story.add(fr_state(fr.choice(FR_POLICIES), units="x] units-generation — EXECUTE", more=fr.choice(FR_WALKS)), patch=fr_patch())
# Unit by unit in a stage that writes the workspace: verdicts from before a unit's own source was bound, and ones that
# could not bind it. Every request has its verdict.
for _ in range(40 * scale):
    story = FrStory("code-generation", per_unit=True, two=False)
    story.source = {"src/a.ts": "a\n", "src/b.ts": "b\n"}
    fr_baseline(story)
    for unit in fr.sample(FR_UNITS, fr.choice([1, 2])):
        unit_source = fr.choice([None, None, "unbindable"])
        fr_passes(story, unit=unit, source=fr.choice(["{SRC}", "{SRC}", "unbindable", None]), unit_source=unit_source, pending=False)
    if fr.random() < 0.4:
        story.after["source"]["src/a.ts"] = "changed\n"
    elif fr.random() < 0.2:
        story.after["source"][".aidlc-source-paths.json"] = "{"
    story.add(fr_state(fr.choice(FR_POLICIES), units="x] units-generation — EXECUTE", more=fr.choice(FR_WALKS)), patch={**fr_patch(), "workspace_requires": True}, keep=fr.random() < 0.5)

# Unit by unit in a stage that writes the workspace, each verdict bound to the unit's own source (`{USRC:<unit>}`): the
# listing its manifest claims, kept as the request kept it. Then the claimed source moves, or a path appears under a
# claim, or the manifest changes or goes, or the snapshot goes. A unit's snapshot can be one laid here over an older
# source, so that a newer review of the same paths saw them as they are now.
FU_SOURCE = {"src/a.ts": "a\n", "src/b.ts": "b\n", "src/lib/c.ts": "c\n", "web/x.ts": "x\n", "README.md": "# Project\n"}
FU_WRITES = {"api": [[{"path": "src/a.ts"}, {"path": "src/lib/"}, {"path": "src/new.ts"}]] * 3 + [[{"path": "src/"}], [{"path": "src/b.ts"}], []],
             "web": [[{"path": "web/"}]] * 3 + [[{"path": "src/"}], [{"path": "src/a.ts"}, {"path": "web/x.ts"}]]}


def fu_manifest(unit, writes):
    return json.dumps({"stage": "code-generation", "unit": unit, "version": 1, "writes": writes})


def fu_snapshot(story, unit, manifest, writes, older):
    """A unit's snapshot over the source as it was before `older` moved it, laid where a request keeps it; and the
    fingerprint a row binds it by."""
    source = {**FU_SOURCE, **older}
    files = [w["path"] for w in writes if not w["path"].endswith("/")]
    folders = [w["path"] for w in writes if w["path"].endswith("/")]
    rows = sorted(f"\t{rel}\t100644\t{hashlib.sha256(text.encode('utf-8')).hexdigest()}\n" for rel, text in source.items()
                  if text is not None and (rel in files or any(rel.startswith(folder) for folder in folders)))
    content = f"manifest\t{hashlib.sha256(manifest.encode('utf-8')).hexdigest()}\t-\n" + "".join(rows)
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
    story.files[f"{RV_RECORD}/.aidlc-engine/source-review/code-generation/unit-{unit}-{digest[:12]}.tsv"] = content
    return "sha256:" + digest


# (A stream of its own, lent to the stories' helpers, so the cases after these stay as they were.)
fr, fr_kept = random.Random(seed * 7919 + 63), fr
for _ in range(70 * scale):
    story = FrStory("code-generation", per_unit=True, two=False)
    story.source = dict(FU_SOURCE)
    story.unit_source = []
    fr_baseline(story)
    manifests = {}
    for unit in fr.sample(FR_UNITS, fr.choice([1, 2, 2, 2])):
        writes = fr.choice(FU_WRITES[unit])
        manifest = fu_manifest(unit, writes) if fr.random() < 0.92 else fr.choice(["{", fu_manifest(unit, [{"path": "../x"}])])
        manifests[unit] = (manifest, writes)
        story.files[f"{RV_RECORD}/construction/{unit}/code-generation/source-manifest.json"] = manifest
        roll = fr.random()
        if roll < 0.6:
            story.unit_source.append(unit)
            bound = "{USRC:%s}" % unit
        elif roll < 0.8:
            bound = fu_snapshot(story, unit, manifest, writes, fr.choice([{"src/a.ts": "old a\n"}, {"src/lib/c.ts": None}, {"src/lib/d.ts": "d\n"},
                                                                          {"web/x.ts": "old x\n", "src/b.ts": "old b\n"}]))
        else:
            bound = fr.choice(["unbindable", "sha256:" + "a" * 64, "sha256:" + "A" * 64, None])
        fr_passes(story, unit=unit, source=fr.choice(["{SRC}", "{SRC}", "unbindable", None]), unit_source=bound, pending=fr.random() < 0.5)
        if fr.random() < 0.15:
            story.row("GATE_REJECTED", Unit=unit, Stage="code-generation")
            if fr.random() < 0.5:
                fr_passes(story, unit=unit, source="{SRC}", unit_source=bound, pending=False)
    for _ in range(fr.choice([0, 1, 1, 2])):
        roll = fr.random()
        if roll < 0.25:
            story.after["source"]["src/a.ts"] = "changed\n"
        elif roll < 0.35:
            story.after["source"]["src/lib/new.ts"] = "new\n"
        elif roll < 0.45:
            story.after["source"]["web/y.ts"] = "y\n"
        elif roll < 0.55:
            story.after["source"]["README.md"] = "# Changed\n"
        elif roll < 0.62:
            story.after["source"]["src/lib/c.ts"] = None
        elif manifests:
            unit = fr.choice(sorted(manifests))
            rel = f"{RV_RECORD}/construction/{unit}/code-generation/source-manifest.json"
            story.after["files"][rel] = fr.choice([fu_manifest(unit, manifests[unit][1] + [{"path": "src/b.ts"}]), None, "{"])
    if fr.random() < 0.08:
        story.after["files"][f"{RV_RECORD}/.aidlc-engine/source-review"] = None
    story.add(fr_state(fr.choice(FR_POLICIES), units="x] units-generation — EXECUTE", more=fr.choice(FR_WALKS)), patch={**fr_patch(), "workspace_requires": True},
              keep=fr.random() < 0.5)
# A path one unit's review saw as it was before, that a newer review of another unit saw as it is now: the change is
# that newer review's, and it shields the older one where its claims reach.
for policy in ("", "- **Guard Policy**: strict\n", "- **Guard Policy**: relaxed\n"):
    for web_writes in ([{"path": "src/"}], [{"path": "src/a.ts"}, {"path": "web/x.ts"}], [{"path": "web/"}]):
        for older, later in (({"src/a.ts": "old a\n"}, {}), ({"src/a.ts": "old a\n"}, {"src/b.ts": "changed\n"}), ({"src/lib/d.ts": "d\n"}, {}),
                             ({"src/a.ts": "old a\n", "web/x.ts": "old x\n"}, {}),
                             # (A file the walk leaves out by name since, which a review still listed.)
                             ({"src/lib/c.ts~": "c\n", "src/lib/__pycache__/a.pyc": "p\n"}, {}), ({"src/lib/c.ts~": "c\n"}, {"src/lib/c.ts~": "c\n"}),
                             # (A path claimed by name that appeared after the review.)
                             ({"src/a.ts": "old a\n"}, {"src/new.ts": "n\n"})):
            story = FrStory("code-generation", per_unit=True, two=False)
            story.source = dict(FU_SOURCE)
            story.unit_source = ["web"]
            story.row("WORKFLOW_STARTED", shard=0, Scope="feature")
            story.row("STAGE_STARTED", shard=0, Stage=story.slug)
            api_writes = FU_WRITES["api"][0]
            for unit, writes in (("api", api_writes), ("web", web_writes)):
                story.files[f"{RV_RECORD}/construction/{unit}/code-generation/source-manifest.json"] = fu_manifest(unit, writes)
            bound = fu_snapshot(story, "api", fu_manifest("api", api_writes), api_writes, older)
            story.review(1, "READY", unit="api", source="{SRC}", unit_source=bound, era="record")
            story.review(1, "READY", unit="web", source="{SRC}", unit_source="{USRC:web}", era="record")
            story.after["source"].update(later)
            story.add(fr_state(policy, units="x] units-generation — EXECUTE"), patch={"workspace_requires": True})
# A unit's re-check spent on a review whose source then moved, and the person's approval at the unit's checkpoint
# after it, which opens a fresh one.
for policy in ("", "- **Guard Policy**: relaxed\n"):
    for approval in (None, "Approve", "Request changes"):
        for recovery in (True, False):
            story = FrStory("code-generation", per_unit=True, two=False)
            story.source = dict(FU_SOURCE)
            story.row("WORKFLOW_STARTED", shard=0, Scope="feature")
            story.row("STAGE_STARTED", shard=0, Stage=story.slug)
            api_writes = FU_WRITES["api"][0]
            story.files[f"{RV_RECORD}/construction/api/code-generation/source-manifest.json"] = fu_manifest("api", api_writes)
            bound = fu_snapshot(story, "api", fu_manifest("api", api_writes), api_writes, {"src/a.ts": "old a\n"})
            story.review(1, "READY", unit="api", source="{SRC}", unit_source=bound, era="record", recovery=recovery)
            if approval:
                story.row("GATE_APPROVED", Unit="api", User_Input=approval, Checkpoint="construction-unit", Stage=story.slug)
            story.add(fr_state(policy, units="x] units-generation — EXECUTE"), patch={"workspace_requires": True})
fr = fr_kept

# What says a piece of work was ever bound to its source: a row of its ledger, or a file beside it. A stage that writes
# code then owes a baseline, and with none to read the answer is that it cannot be: each sign by itself, and its
# near misses.
def fr_evidence(rows=(), files=None, source=None, opened=True, slug="code-generation", patch=None):
    story = FrStory(slug, two=False)
    if opened:
        story.row("WORKFLOW_STARTED", Scope="feature")
        story.row("STAGE_STARTED", Stage=slug)
    for event, fields in rows:
        story.row(event, **fields)
    story.files.update(files or {})
    story.source = source or {}
    story.add(fr_state(units=" ] units-generation — SKIP"), patch={"workspace_requires": True, **(patch or {})})


FR_HERE = "aidlc/spaces/default/intents/rec-1a2b3c4d"
FR_META = json.dumps({"intentRecord": FR_HERE}) + "\n"
FR_ENGINE = f"{RV_RECORD}/.aidlc-engine"
for opened in (True, False):
    fr_evidence(opened=opened)
    fr_evidence(opened=opened, patch={"workspace_requires": None})
    for rows in ([("STAGE_STARTED", {"Stage": "build-and-test", "Source_Baseline": "sha256:" + "e" * 64})],
                 [("REVIEW_COMPLETED", {"Unit": "api", "Unit_Source_Fingerprint": "unbindable"})], [("REVIEW_COMPLETED", {"Unit_Source_Fingerprint": "unbindable"})],
                 [("REVIEW_COMPLETED", {"Unit": "api", "Unit_Source_Binding_Bypass": "false"})], [("REVIEW_COMPLETED", {"Unit": "api"})],
                 [("REVIEW_REQUESTED", {"Unit": "api", "Unit_Source_Fingerprint": "unbindable"})],
                 [("WORKTREE_CREATED", {"Base_commit": "a" * 40})], [("WORKTREE_CREATED", {"Base_Source_Listing": "x"})], [("WORKTREE_CREATED", {})],
                 [("BOLT_STARTED", {"Base_commit": "a" * 40})], [("BOLT_STARTED", {"Base_Source_Listing": "x"})], [("BOLT_COMPLETED", {"Base_commit": "a" * 40})],
                 [("SWARM_UNIT_CONVERGED", {"Source_Commit": "a" * 40})], [("SWARM_UNIT_CONVERGED", {"Source_Freshness_Bypass": "true"})], [("SWARM_UNIT_CONVERGED", {})],
                 [("SWARM_UNIT_STARTED", {"Source_Commit": "a" * 40})], [("SWARM_SOURCE_MERGED", {})]):
        fr_evidence(rows, opened=opened)
    for files in ({f"{FR_ENGINE}/source-review/code-generation/workspace-111111111111.tsv": "x\n"}, {f"{FR_ENGINE}/source-review/a/b/c.tsv": ""},
                  {f"{FR_ENGINE}/source-review/code-generation/notes.txt": "x\n"}, {f"{FR_ENGINE}/source-review.tsv": "x\n"}, {f"{FR_ENGINE}/reviews/x.tsv": "x\n"},
                  {f"{RV_RECORD}/construction/api/code-generation/source-manifest.json": "{}\n"}, {f"{RV_RECORD}/construction/api/source-manifest.json": "{}\n"},
                  {f"{RV_RECORD}/construction/api/functional-design/source-manifest.json": "{}\n"}, {f"{RV_RECORD}/construction/source-manifest.json": "{}\n"}):
        fr_evidence(files=files, opened=opened)
    for source in ({".aidlc/worktrees/bolt-1a2b3c4d_api/.aidlc/worktree-meta.json": FR_META}, {".aidlc/worktrees/bolt-api/.aidlc/worktree-meta.json": FR_META},
                   {".aidlc/worktrees/other/.aidlc/worktree-meta.json": FR_META}, {".aidlc/worktrees/bolt-1A2B3C4D_api/.aidlc/worktree-meta.json": FR_META},
                   {".aidlc/worktrees/bolt-1a2b3c4d_api/.aidlc/worktree-meta.json": FR_META.replace("rec-1a2b3c4d", "rec-other")},
                   {".aidlc/worktrees/bolt-1a2b3c4d_api/.aidlc/worktree-meta.json": "{"}, {".aidlc/worktrees/bolt-1a2b3c4d_api/.aidlc/worktree-meta.json": '{"intentRecord": 1}\n'},
                   {".aidlc/worktrees/bolt-1a2b3c4d_api/worktree-meta.json": FR_META}, {".aidlc/worktrees/bolt-1a2b3c4d_api": FR_META}):
        # (The checkout's own `.aidlc/worktree-meta.json` is not asked: a checkout that has one is a delegated worktree,
        # which Focus refuses by name before it reads anything.)
        fr_evidence(source=source, opened=opened)

# What a review's row and a gate's say, read alone.
FR_VERDICTS = ["READY", "NOT-READY", "ready", "NOT READY", "", None, "PASS"]
FR_ITERATIONS = ["1", "2", "3", "10", "0", "01", "1.0", "x", "", None, " 2", "9007199254740993"]
FR_GATE_FIELDS = ["**Gate Stages**: a, b", "**Gate Stages**:  a ,, b  ", "**Gate Stages**:", "**Gate Stages**: ,", "**Gate Stages**: a,b,a", "**Stage**: code-generation",
                  "**Stage**:", "**Stage**:  x ", "**Gate Stage**: a", "**Gate Stages**: \tcode-generation\t", "**Gate stages**: a"]
FR_NAMES = ["api", "u01-auth_service", "U2_x", "u-1", "u1", "u1-", "u1_-", "a--b__c", "-_-", "_", "", " a ", "u12-u3-x", "xu1-y", "u１-a", "u1-a b", "é_ü", "a-b", "U007_Bond"]
for _ in range(20 * scale):
    add("review_rows", verdicts=[[fr.choice(FR_VERDICTS), fr.choice(FR_ITERATIONS), fr.choice(["adversarial", "advisory", "none"]), fr.choice([None, 1, 2, 3])] for _ in range(6)],
        blocks=["\n## Gate\n**Event**: GATE_REJECTED\n" + "\n".join(fr.sample(FR_GATE_FIELDS, fr.randint(0, 3))) + "\n" for _ in range(4)], units=fr.sample(FR_NAMES, 4))
add("review_rows", verdicts=[[verdict, iteration, review_class, most] for verdict in FR_VERDICTS for iteration in ("1", "2", "3", None, "x") for review_class in ("adversarial", "advisory", "none")
                             for most in (None, 1, 2, 3)],
    blocks=["\n## Gate\n" + field + "\n" for field in FR_GATE_FIELDS] + ["\n## Gate\n" + first + "\n" + second + "\n" for first in FR_GATE_FIELDS[:4] for second in FR_GATE_FIELDS[5:8]],
    units=FR_NAMES)


# What the readers of one row decide, each by itself, in a stage reviewed as a whole.
def fr_one(build, policy="- **Guard Policy**: relaxed\n", slug="requirements-analysis", posix=False, patch=None, workspace=False):
    story = FrStory(slug, two=False)
    story.row("WORKFLOW_STARTED", Scope="feature")
    story.row("STAGE_STARTED", Stage=slug)
    build(story)
    story.add(fr_state(policy, units=" ] units-generation — SKIP" if workspace else None), patch={**(patch or {}), **({"workspace_requires": True} if workspace else {})}, posix=posix)


def fr_record_of(story):
    return next(iter(story.records))


for policy in ("", "- **Guard Policy**: relaxed\n"):
    # A review's record that is a link, or behind a file where its folder was, is not a record that is simply not here.
    def linked(story):
        story.review(1, "READY", era="record")
        story.files["elsewhere/kept.json"] = "{}\n"
        story.after["links"] = {f"{RV_RECORD}/{fr_record_of(story)}": "elsewhere/kept.json"}

    def blocked(story):
        story.review(1, "READY", era="record")
        folder = fr_record_of(story).rsplit("/", 1)[0]
        story.after["files"][f"{RV_RECORD}/{folder}"] = "a file where the folder was\n"

    def folder_gone(story):
        story.review(1, "READY", era="record")
        story.after["files"][f"{RV_RECORD}/.aidlc-engine/reviews"] = None

    fr_one(linked, policy, posix=True)
    fr_one(blocked, policy, posix=True)
    fr_one(folder_gone, policy)
    # A verdict no reviewer gave: by the row's own word, whatever it is, and by the empty record of a row with none.
    for finished in ("no", "yes", "maybe", "", "No"):
        fr_one(lambda story: story.review(2, "NOT-READY", finished=finished), policy)
        fr_one(lambda story: story.review(1, "NOT-READY", finished=finished), policy)
        fr_one(lambda story: story.review(1, "READY", finished=finished), policy)
    for body in ("", "It reads well.\n"):
        fr_one(lambda story: story.review(2, "NOT-READY", era="record", body=body), policy)
        fr_one(lambda story: story.review(1, "NOT-READY", era="record", body=body), policy)
        fr_one(lambda story: story.review(1, "READY", era="record", body=body), policy)
# The rows that can open the stage's work on the source, and the ones that only look like them.
FR_KEPT = {f"{RV_RECORD}/.aidlc-engine/source-review/code-generation/baseline-{FR_BASELINE[:12]}.tsv": FR_LISTING}
FR_VALUE = "sha256:" + FR_BASELINE
for rows in ([("STAGE_STARTED", {"Stage": "code-generation", "Source_Baseline": FR_VALUE})],
             [("STAGE_STARTED", {"Stage": "build-and-test", "Source_Baseline": FR_VALUE})],
             [("STAGE_STARTED", {"Stage": "code-generation", "Source_Baseline": FR_VALUE, "Workflow": "single-stage:code-generation"})],
             [("WORKFLOW_STARTED", {"Source_Baseline": FR_VALUE, "Workflow": "single-stage:code-generation"})],
             [("STAGE_JUMPED", {"Target": "build-and-test", "Source_Baseline": FR_VALUE})], [("STAGE_JUMPED", {"Target": "code-generation", "Source_Baseline": FR_VALUE})],
             [("STAGE_JUMPED", {"Target": "requirements-analysis", "Source_Baseline": FR_VALUE})], [("STAGE_JUMPED", {"Source_Baseline": FR_VALUE})],
             [("STAGE_COMPLETED", {"Stage": "code-generation", "Source_Baseline": FR_VALUE})],
             [("STAGE_STARTED", {"Stage": "code-generation", "Source_Baseline": FR_VALUE}), ("STAGE_STARTED", {"Stage": "code-generation"})],
             [("STAGE_STARTED", {"Stage": "code-generation", "Source_Baseline": FR_VALUE}), ("STAGE_STARTED", {"Stage": "code-generation", "Source_Baseline": "unbindable"})],
             [("REVIEW_REQUESTED", {"Stage": "code-generation", "Reviewer": RA_REVIEWER, "Iteration": "1", "Artifact_Fingerprint": "{ART}"}),
              ("STAGE_STARTED", {"Stage": "code-generation", "Source_Baseline": FR_VALUE})],
             [("ARTIFACT_CREATED", {"Stage": "code-generation", "File": f"aidlc/spaces/default/{RV_RECORD}/construction/code-generation/code-summary.md"}),
              ("STAGE_STARTED", {"Stage": "code-generation", "Source_Baseline": FR_VALUE})],
             [("ARTIFACT_CREATED", {"Stage": "code-generation", "File": "src/a.ts"}), ("STAGE_STARTED", {"Stage": "code-generation", "Source_Baseline": FR_VALUE})],
             [("ARTIFACT_CREATED", {"Stage": "build-and-test", "File": f"aidlc/spaces/default/{RV_RECORD}/construction/code-generation/code-summary.md"}),
              ("STAGE_STARTED", {"Stage": "code-generation", "Source_Baseline": FR_VALUE})],
             [("REVIEW_REQUESTED", {"Stage": "code-generation", "Workflow": "single-stage:code-generation"}), ("STAGE_STARTED", {"Stage": "code-generation", "Source_Baseline": FR_VALUE})]):
    for walk in ("", "- **Construction Iteration**: unit-major\n"):
        story = FrStory("code-generation", two=False)
        story.row("WORKFLOW_STARTED", Scope="feature")
        for event, fields in rows:
            story.row(event, **fields)
        story.files.update(FR_KEPT)
        story.add(fr_state(units=" ] units-generation — SKIP", more=walk), patch={"workspace_requires": True})
        # (Unit by unit, a stage's own start is no boundary: source can be written before it.)
        story = FrStory("code-generation", per_unit=True, two=False)
        story.row("WORKFLOW_STARTED", Scope="feature")
        for event, fields in rows:
            if event != "REVIEW_REQUESTED":
                story.row(event, **fields)
        story.files.update(FR_KEPT)
        story.add(fr_state(units="x] units-generation — EXECUTE", more=walk), patch={"workspace_requires": True})

# What the mutants of the reader showed no story told apart: each rule by itself, every row placed by hand.
STRICT, RELAXED = "", "- **Guard Policy**: relaxed\n"
CHECKPOINTS, UNIT_MAJOR = "- **Construction Checkpoints**: enabled\n", "- **Construction Iteration**: unit-major\n"


def fr_case(slug, build, policy=STRICT, walk="", per_unit=False, workspace=False, dag=True, patch=None, cls=None, env=None, keep=False, posix=False, source=None):
    story = FrStory(slug, per_unit=per_unit, two=False)
    if not dag:
        del story.files[f"{RV_RECORD}/inception/units-generation/unit-of-work-dependency.md"]
    if workspace:
        story.source = {"src/a.ts": "a\n", "src/b.ts": "b\n", **(source or {})}
    story.row("WORKFLOW_STARTED", shard=0, at=1, Scope="feature")
    story.row("STAGE_STARTED", shard=0, at=2, Stage=slug)
    build(story)
    units = "x] units-generation — EXECUTE" if per_unit else " ] units-generation — SKIP" if workspace else None
    story.add(fr_state(policy, units=units, more=walk), patch={**(patch or {}), **({"workspace_requires": True} if workspace else {})}, cls=cls, env=env, keep=keep, posix=posix)


FD, RQ, CG = "functional-design", "requirements-analysis", "code-generation"
# The class and the passes a stage that declares neither has.
for patch in ({"review_class": None}, {"reviewer_max_iterations": None}, {"review_class": None, "reviewer_max_iterations": None}, {"review_class": "advisory", "reviewer_max_iterations": None}):
    for iteration in (1, 2, 3):
        fr_case(RQ, lambda story: story.review(iteration, "NOT-READY", shard=0, at=3, answer=(0, 4)), patch=patch)
# A stage reviewed as a whole whose rows name a unit: nothing of a unit's is its own.
for walk in ("", CHECKPOINTS, UNIT_MAJOR):
    fr_case(RQ, lambda story: (story.review(1, None, unit="api", shard=0, at=3), story.row("GATE_REJECTED", shard=0, at=4, Unit="api", Stage=RQ)), walk=walk)
    fr_case(RQ, lambda story: (story.review(1, None, unit="api", shard=0, at=3), story.row("BOLT_STARTED", shard=0, at=4, Bolt_names="api")), walk=walk)
    fr_case(RQ, lambda story: (story.review(1, None, unit="api", shard=0, at=3),
                               story.row("GATE_REJECTED", shard=0, at=4, Unit="api", Stage="intent-capture", Gate_Stages=f"intent-capture, {RQ}")), walk=walk)
    fr_case(RQ, lambda story: (story.review(1, "READY", unit="api", era="bare", shard=0, at=3, answer=(0, 4)),
                               story.row("GATE_REJECTED", shard=0, at=5, Unit="api", Stage="intent-capture", Gate_Stages=f"intent-capture, {RQ}")), walk=walk)
    fr_case(RQ, lambda story: (story.review(1, None, shard=0, at=3), story.row("ARTIFACT_CREATED", shard=1, at=3, Stage="intent-capture", File="x.md")), walk=walk)
    fr_case(RQ, lambda story: (story.review(1, "READY", shard=0, at=3, answer=(0, 4)), story.row("ARTIFACT_CREATED", shard=1, at=4, Stage="intent-capture", File="x.md")), walk=walk)
# Rows at one instant in two shards, under the rules of units checked one by one.
FR_TIES = [[("AUDIT_MERGED", {})], [("SESSION_STARTED", {}), ("AUDIT_MERGED", {})], [("SESSION_RESUMED", {})], [("SESSION_STARTED", {})],
           [("SESSION_STARTED", {}), ("ARTIFACT_CREATED", {"Stage": "intent-capture", "File": "x.md"})], [("ARTIFACT_CREATED", {"Stage": "intent-capture", "File": "x.md"})],
           [("AUDIT_MERGED", {}), ("ARTIFACT_CREATED", {"Stage": "intent-capture", "File": "x.md"})]]
for walk in (CHECKPOINTS, ""):
    for others in FR_TIES:
        def tied_request(story):
            story.review(1, None, unit="api", shard=0, at=5)
            for event, fields in others:
                story.row(event, shard=1, at=5, **fields)

        def tied_verdict(story):
            story.review(1, "READY", unit="api", era="bare", shard=0, at=4, answer=(0, 5))
            for event, fields in others:
                story.row(event, shard=1, at=5, **fields)

        fr_case(FD, tied_request, walk=walk, per_unit=True)
        fr_case(FD, tied_verdict, walk=walk, per_unit=True)
    # A bolt that starts again at an instant another shard shares: its units start again once the instant has passed.
    for bolt, other in ((0, 1), (1, 0)):
        fr_case(FD, lambda story: (story.row("BOLT_STARTED", shard=bolt, at=5, Bolt_names="api"), story.row("SESSION_STARTED", shard=other, at=5),
                                   story.review(1, "READY", unit="api", era="bare", shard=0, at=6, answer=(0, 7))), walk=walk, per_unit=True)
        fr_case(FD, lambda story: (story.review(1, "READY", unit="api", era="bare", shard=0, at=3, answer=(0, 4)), story.row("BOLT_STARTED", shard=bolt, at=5, Bolt_names="api"),
                                   story.row("SESSION_STARTED", shard=other, at=5)), walk=walk, per_unit=True)
        fr_case(FD, lambda story: (story.review(1, "READY", unit="api", era="record", record="gone", shard=other, at=4, answer=(other, 5)),
                                   story.row("BOLT_STARTED", shard=bolt, at=5, Bolt_names="api")), policy=RELAXED, walk=walk, per_unit=True)
        fr_case(FD, lambda story: (story.review(1, "READY", unit="api", era="bare", shard=other, at=4, answer=(other, 5)), story.row("BOLT_STARTED", shard=bolt, at=5, Bolt_names="web")),
                walk=walk, per_unit=True)
    # A unit's rejection and its review rows: at one instant in two shards, in one shard, and of another stage.
    fr_case(FD, lambda story: (story.row("GATE_REJECTED", shard=1, at=3, Unit="api", Stage=FD), story.review(1, None, unit="api", shard=0, at=5)), walk=walk, per_unit=True)
    fr_case(FD, lambda story: (story.row("GATE_REJECTED", shard=0, at=5, Unit="api", Stage=FD), story.review(1, None, unit="api", shard=0, at=5)), walk=walk, per_unit=True)
    fr_case(FD, lambda story: (story.review(1, None, unit="api", shard=0, at=5), story.row("GATE_REJECTED", shard=0, at=5, Unit="api", Stage=FD)), walk=walk, per_unit=True)
    for stage in (FD, CG):
        fr_case(FD, lambda story: (story.review(1, "READY", unit="api", era="bare", shard=0, at=4, answer=(0, 5)), story.row("GATE_REJECTED", shard=1, at=5, Unit="api", Stage=stage)),
                walk=walk, per_unit=True)
        fr_case(FD, lambda story: (story.review(1, None, unit="api", shard=0, at=5), story.row("GATE_REJECTED", shard=1, at=5, Unit="api", Stage=stage)), walk=walk, per_unit=True)
        fr_case(FD, lambda story: (story.review(1, None, unit="api", shard=0, at=5), story.row("GATE_REJECTED", shard=1, at=5, Unit="web", Stage=stage)), walk=walk, per_unit=True)
        fr_case(FD, lambda story: (story.review(1, "READY", unit="api", era="bare", shard=0, at=4, answer=(0, 5)), story.row("GATE_REJECTED", shard=1, at=5, Unit="web", Stage=stage)),
                walk=walk, per_unit=True)
# A source fingerprint on a verdict at an instant another shard shares is no boundary of freshness.
for shard in (0, 1):
    fr_case(CG, lambda story: (story.review(1, "READY", era="bare", source="a" * 64, shard=0, at=3, answer=(0, 4)), story.row("SESSION_STARTED", shard=shard, at=4)), workspace=True)
# Two units' verdicts at one instant: in two shards neither is the newest, in one shard the later is.
for policy in (STRICT, RELAXED):
    for second in (0, 1):
        fr_case(CG, lambda story: (story.review(1, "READY", unit="api", era="bare", shard=0, at=3, answer=(0, 6)),
                                   story.review(1, "READY", unit="web", era="bare", shard=second, at=4, answer=(second, 6))), policy=policy, per_unit=True, workspace=True)
    # A verdict recorded under the source bypass, or with the bypass said and not taken.
    for bypass in ("true", "false", "yes"):
        for env in (None, {"AIDLC_SKIP_SOURCE_FRESHNESS": "1"}):
            fr_case(CG, lambda story: story.review(1, "READY", unit="api", era="bare", bypass=bypass, shard=0, at=3, answer=(0, 4)), policy=policy, per_unit=True, workspace=True, env=env)

            def unreadable(story):
                story.review(1, "READY", unit="api", era="bare", bypass=bypass, shard=0, at=3, answer=(0, 4))
                story.after["source"][".aidlc-source-paths.json"] = "{"

            def rejected(story):
                unreadable(story)
                story.row("GATE_REJECTED", shard=0, at=5, Unit="api", Stage=CG)

            fr_case(CG, unreadable, policy=policy, per_unit=True, workspace=True, env=env)
            fr_case(CG, rejected, policy=policy, walk=UNIT_MAJOR, per_unit=True, workspace=True, env=env)
    # A unit's verdict that falls to a write takes what it recorded of the source with it: nothing is left to take
    # the source for.
    for stray in (False, True):
        fr_case(CG, lambda story: (story.review(1, "READY", unit="api", era="bare", shard=0, at=3, answer=(0, 4)), story.write("api", stray=stray, shard=0, at=5)), policy=policy,
                per_unit=True, workspace=True)
    # A change the policy accepts names a path once, however often it was written.
    def twice(story):
        story.review(1, "READY", era="bare", said=FR_OTHER, shard=0, at=3, answer=(0, 4))
        story.write(name="requirements", shard=0, at=5)
        story.write(name="requirements", shard=0, at=6)

    fr_case(RQ, twice, policy=policy)
    # A review that stands, taken again and sent back below the last pass.
    for patch in (None, {"review_class": "adversarial", "reviewer_max_iterations": 3}):
        fr_case(RQ, lambda story: (story.review(1, "READY", era="bare", shard=0, at=3, answer=(0, 4)), story.review(1, "NOT-READY", era="bare", shard=0, at=5, answer=(0, 6))),
                policy=policy, patch=patch)
        fr_case(RQ, lambda story: (story.review(1, "READY", era="bare", shard=0, at=3, answer=(0, 4)),
                                   story.review(2, "NOT-READY", era="bare", said=FR_OTHER, shard=0, at=5, answer=(0, 6))), policy=policy, patch=patch)
    # A verdict whose completion does not echo its request.
    fr_case(RQ, lambda story: story.review(1, "READY", era="record", echo={"Request_Id": "review:" + "0" * 32}, shard=0, at=3, answer=(0, 4)), policy=policy)
    fr_case(RQ, lambda story: story.review(1, "READY", era="bare", echo={"Artifact_Fingerprint": FR_OTHER}, shard=0, at=3, answer=(0, 4)), policy=policy)
    # Artifacts that cannot be read as one set: a verdict has nothing to be compared with.
    for verdict, iteration in (("READY", 1), ("NOT-READY", 1), ("NOT-READY", 2)):
        def unreadable_artifacts(story):
            story.review(iteration, verdict, era="bare", shard=0, at=3, answer=(0, 4))
            story.files["elsewhere/kept.md"] = "Kept elsewhere.\n"
            story.after["links"] = {story.path("requirements"): "elsewhere/kept.md"}

        fr_case(RQ, unreadable_artifacts, policy=policy, posix=True, patch={"review_class": "adversarial", "reviewer_max_iterations": 3})
    # A request that waits while an output the stage owes goes missing: with the check of owed outputs on, and off.
    for env in (None, {"AIDLC_SKIP_ARTIFACT_GUARD": "1"}):
        def missing_output(story):
            story.review(1, None, shard=0, at=3)
            story.after["files"][story.path("personas")] = None

        fr_case("user-stories", missing_output, policy=policy, env=env)
    # The artifacts' fingerprint as it was taken over the raw line ends, and the source's as the earlier walk gave it.
    def raw_form(story):
        story.files[story.path("requirements")] = "# Requirements\r\n\r\nBody.\r\n"
        story.review(1, "READY", era="bare", art="{ARTRAW}", shard=0, at=3, answer=(0, 4))

    fr_case(RQ, raw_form, policy=policy)
    for recorded in ("{SRCOLD}", "{SRC}", "b" * 64):
        fr_case(CG, lambda story: story.review(1, "READY", era="bare", source=recorded, shard=0, at=3, answer=(0, 4)), policy=policy, workspace=True, source={"src/.DS_Store": "x\n"})
    # A fingerprint that moved with no path to name.
    def moved(story):
        story.review(1, "READY", era="bare", source="{SRC}", shard=0, at=3, answer=(0, 4))
        story.after["source"]["src/a.ts"] = "changed\n"

    for keep in (True, "now", False):
        fr_case(CG, moved, policy=policy, workspace=True, keep=keep)
# A pass written with a leading zero, or as zero, is no pass.
for iteration in ("01", "0", "00", "1"):
    fr_case(RQ, lambda story: story.review(iteration, "READY", era="bare", shard=0, at=3, answer=(0, 4)))
# Units with no dependency document: every unit's rows count, until a bolt names the units there are.
for rows in ([], [("BOLT_STARTED", {"Bolt_names": "api"})], [("BOLT_STARTED", {"Bolt_names": "api, web"})]):
    def no_document(story):
        for event, fields in rows:
            story.row(event, shard=0, at=3, **fields)
        story.review(1, "READY", unit="api", era="bare", shard=0, at=4, answer=(0, 5))
        story.review(1, "READY", unit="web", era="bare", shard=0, at=6, answer=(0, 7))
        story.review(1, None, shard=0, at=8)

    fr_case(FD, no_document, per_unit=True, dag=False)
    fr_case(FD, no_document, per_unit=True)
# A unit's re-check, spent until the person next approves the unit at its checkpoint.
def fr_recheck(later=None, approval=None):
    def build(story):
        story.review(1, "READY", unit="api", era="bare", recovery=True, shard=0, at=3, answer=(0, 4))
        story.row("GATE_APPROVED", shard=0, at=5, **{"Unit": "api", "User_Input": "Approve", "Checkpoint": "construction-unit", "Stage": FD, **(approval or {})})
        story.write("api", shard=0, at=6)
        if later:
            story.row("REVIEW_REQUESTED", shard=0, at=20, **{"Stage": FD, "Unit": "api", "Reviewer": RA_REVIEWER, "Iteration": "1", "Recovery": "stale-receipt", **later})
    return build


for walk in (UNIT_MAJOR, CHECKPOINTS, ""):
    fr_case(FD, fr_recheck(), walk=walk, per_unit=True)
    for later in ({"Stage": CG}, {"Unit": "web"}, {"Reviewer": "other-reviewer-agent"}, {"Recovery": "other"}, {}):
        fr_case(FD, fr_recheck(later=later), walk=walk, per_unit=True)
    for approval in ({"Stage": CG}, {"Gate_Stages": f"{CG}, {FD}", "Stage": CG}, {"User_Input": "Request changes"}, {"Checkpoint": "walking-skeleton"}, {"Checkpoint": "construction-stage"},
                     {"Unit": "web"}):
        fr_case(FD, fr_recheck(approval=approval), walk=walk, per_unit=True)
# The rows that open the stage, at one instant in two shards and apart.
FR_E = "sha256:" + "e" * 64
for first, second in ((0, 1), (1, 0)):
    for opening in ([(first, 3, None), (second, 3, FR_VALUE)], [(first, 3, FR_VALUE), (second, 3, FR_VALUE)], [(first, 3, FR_VALUE), (second, 3, FR_E)],
                    [(first, 3, FR_E), (second, 4, FR_VALUE)], [(first, 3, FR_VALUE), (second, 4, None)], [(first, 3, FR_VALUE), (first, 3, FR_E)]):
        story = FrStory(CG, two=False)
        story.row("WORKFLOW_STARTED", shard=0, at=1, Scope="feature")
        for shard, at, value in opening:
            story.row("STAGE_STARTED", shard=shard, at=at, Stage=CG, Source_Baseline=value)
        story.files.update(FR_KEPT)
        story.add(fr_state(units=" ] units-generation — SKIP"), patch={"workspace_requires": True})
for after in ([("STAGE_JUMPED", {"Target": "build-and-test"})], [("STAGE_JUMPED", {"Target": CG})], [("WORKFLOW_STARTED", {"Workflow": f"single-stage:{CG}"})],
              [("WORKFLOW_STARTED", {})], [("STAGE_JUMPED", {"Target": "build-and-test", "Workflow": f"single-stage:{CG}"})]):
    story = FrStory(CG, two=False)
    story.row("WORKFLOW_STARTED", shard=0, at=1, Scope="feature")
    story.row("STAGE_STARTED", shard=0, at=2, Stage=CG, Source_Baseline=FR_VALUE)
    for event, fields in after:
        story.row(event, shard=0, at=3, **fields)
    story.files.update(FR_KEPT)
    story.add(fr_state(units=" ] units-generation — SKIP"), patch={"workspace_requires": True})
# No row at all, a sign of a source binding, and a stage that writes no code.
fr_evidence(files={f"{FR_ENGINE}/source-review/a/b/c.tsv": ""}, opened=False, patch={"workspace_requires": None})
fr_evidence(files={f"{FR_ENGINE}/source-review/a/b/c.tsv": ""}, opened=False, slug=RQ, patch={"workspace_requires": None})

# --- What a guard that refuses offers as the way on (focus-lifecycle) --------
#
# `evaluateGuardRefusal`: the code, the stage's state and what the attempt looks like, to the remedies in the order
# they are offered. It reads nothing of a project, so a case is the input alone.

gr = random.Random(seed * 7919 + 32)
GR_STAGES = ["code-generation", "functional-design", "nfr-design", "build-and-test", "requirements-analysis", "nope"]
GR_SCOPES = ["feature", "feature", "feature", "bugfix", "mvp", "poc", "nope", ""]
GR_CODES = ["REVIEW_FREEZE_ACTIVE", "UNIT_COMPLETION_MISSING", "REVIEW_BUDGET_EXHAUSTED", "REVIEW_EVIDENCE_MISSING", "SUMMARY_EVIDENCE_MISSING", "PLAN_APPROVAL_MISSING",
            "SOURCE_STALE", "X"]
GR_MARKS = [" ", "-", "?", "R", "x", "S"]
GR_COVERAGE = ["current", "stale", "missing"]
GR_FENCES = [None, None, None, "review-freeze", "plan-approval", "state-transition", "reviewer-scope"]
GR_RECORD = "aidlc engine log review --stage code-generation --reviewer architecture-reviewer-agent --iteration 1 --verdict '<READY|NOT-READY>' --project-dir /work/project"
GR_REQUEST = "aidlc engine log review --stage code-generation --reviewer architecture-reviewer-agent --iteration 2 --project-dir /work/project"


def gr_state(stage, mark=None, suffix="EXECUTE", scope="feature", fields=None, more=""):
    head = "".join(f"- **{name}**: {value}\n" for name, value in (fields or {}).items())
    line = "" if mark is None else f"- [{mark}] {stage} — {suffix}\n"
    return f"# AI-DLC State\n\n## Workflow\n- **Scope**: {scope}\n{head}\n## Stage Progress\n- [x] intent-capture — EXECUTE\n{line}{more}"


def gr_attempt(**given):
    attempt = {"recovery": "available", "summaryCoverage": "current", "reviewCoverage": "current", "sourceCoverage": "current"}
    attempt.update(given)
    return attempt


def gr_add(stage, state, attempt, code="REVIEW_EVIDENCE_MISSING", unit=None, project=None, unattended=False, fence=None, fence_switch=None, isolated=None):
    add("guard_refusal", code=code, blocked="approve", stage=stage, unit=unit, project=project, state=state, invariant="A stage is approved on current evidence.",
        message=f"Refusing to approve \"{stage}\": the evidence is not current.", attempt=attempt, unattended=unattended, fence=fence, fence_switch=fence_switch,
        isolated=isolated)


def gr_fields():
    fields = {}
    if gr.random() < 0.55:
        fields["Construction Iteration"] = gr.choice(["unit-major", "unit-major", "unit-major", " unit-major ", "stage-major", "Unit-Major"])
    if gr.random() < 0.3:
        fields["Construction Checkpoints"] = gr.choice(["enabled", "enabled", "disabled"])
    if gr.random() < 0.08:
        fields["Unit Ownership"] = gr.choice(["team", "solo"])
    if gr.random() < 0.5:
        fields["Active Unit"] = gr.choice(["api", "api", "web", "-bad", "", "u1-auth"])
        if gr.random() < 0.8:
            fields["Unit Stage"] = gr.choice(GR_STAGES[:3] + ["code-generation"])
        if gr.random() < 0.7:
            fields["Unit State"] = gr.choice(["in-progress", "in-progress", "done", "awaiting-approval"])
    return fields


def gr_random_attempt():
    attempt = {"recovery": gr.choice(["available", "pending", "spent"]), "summaryCoverage": gr.choice(GR_COVERAGE + ["current"]),
               "reviewCoverage": gr.choice(GR_COVERAGE), "sourceCoverage": gr.choice(GR_COVERAGE + ["unbindable", "current"])}
    if gr.random() < 0.5:
        attempt["reviewBudget"] = {"used": gr.choice([0, 1, 2]), "limit": gr.choice([0, 1, 2])}
    if gr.random() < 0.25:
        pending = {"iteration": gr.choice([1, 2, 3]), "retryable": gr.random() < 0.5}
        if gr.random() < 0.5:
            pending["verdictRecordable"] = gr.random() < 0.5
        if gr.random() < 0.5:
            pending["recordVerdict"] = gr.choice([GR_RECORD, ""])
        attempt["pendingReview"] = pending
    if gr.random() < 0.2:
        attempt["repairReview"] = {"iteration": gr.choice([1, 2])}
    if gr.random() < 0.2:
        attempt["nextReview"] = {"iteration": gr.choice([1, 2, 3]), **({"request": GR_REQUEST} if gr.random() < 0.5 else {})}
    if gr.random() < 0.3:
        attempt["requestReview"] = GR_REQUEST
    return attempt


for _ in range(160 * scale):
    stage = gr.choice(GR_STAGES)
    more = "".join(f"- [{gr.choice(GR_MARKS)}] {other} — {gr.choice(['EXECUTE', 'EXECUTE', 'SKIP: not needed'])}\n"
                   for other in gr.sample(["functional-design", "nfr-design", "code-generation", "infrastructure-design", "nfr-requirements"], gr.randint(0, 3)) if other != stage)
    state = gr_state(stage, gr.choice(GR_MARKS + [None]), gr.choice(["EXECUTE", "EXECUTE", "EXECUTE", "SKIP: not needed", "SKIP", "skip"]), gr.choice(GR_SCOPES), gr_fields(), more)
    project = gr.choice([None, None, "/work/project", "/work/my project"])
    gr_add(stage, state, gr_random_attempt(), code=gr.choice(GR_CODES), unit=gr.choice([None, None, "api", "u1-auth", "web"]), project=project,
           unattended=gr.random() < 0.1, fence=gr.choice(GR_FENCES), fence_switch=gr.choice([None, None, "offer", "withhold"]),
           isolated=gr.choice([None, None, True, False]) if project is None else None)
# Each state of a stage's checkbox under each coverage, with nothing else in play.
for mark in GR_MARKS + [None]:
    for suffix in ("EXECUTE", "SKIP: not needed"):
        for summary in GR_COVERAGE:
            for review in GR_COVERAGE:
                for source in GR_COVERAGE + ["unbindable"]:
                    gr_add("requirements-analysis", gr_state("requirements-analysis", mark, suffix), gr_attempt(summaryCoverage=summary, reviewCoverage=review, sourceCoverage=source))

# A solo walk one unit at a time: the stage is one of the block, a unit is on a step of it or is not, and the ways on
# are the unit's own or reach every unit.
GR_BLOCK = ["functional-design", "nfr-requirements", "nfr-design", "infrastructure-design", "code-generation"]
for _ in range(140 * scale):
    stage = gr.choice(GR_BLOCK)
    fields = {"Construction Iteration": gr.choice(["unit-major"] * 9 + ["stage-major"])}
    if gr.random() < 0.4:
        fields["Construction Checkpoints"] = gr.choice(["enabled", "enabled", "disabled"])
    if gr.random() < 0.05:
        fields["Unit Ownership"] = "team"
    if gr.random() < 0.75:
        fields["Active Unit"] = gr.choice(["api", "api", "api", "web", "-bad"])
        fields["Unit Stage"] = stage if gr.random() < 0.7 else gr.choice(GR_BLOCK)
        if gr.random() < 0.8:
            fields["Unit State"] = gr.choice(["in-progress", "in-progress", "in-progress", "done"])
    more = "".join(f"- [{gr.choice([' ', ' ', '-', 'x', 'S'])}] {other} — {gr.choice(['EXECUTE', 'EXECUTE', 'EXECUTE', 'SKIP: not needed'])}\n"
                   for other in GR_BLOCK if other != stage and gr.random() < 0.7)
    attempt = gr_random_attempt()
    if gr.random() < 0.4:
        attempt.update(reviewCoverage="current", reviewBudget={"used": gr.choice([1, 2]), "limit": gr.choice([1, 1, 2])})
    if gr.random() < 0.5:
        attempt.pop("pendingReview", None)
    gr_add(stage, gr_state(stage, gr.choice([" ", " ", "-", "?", "R", "x", "S", None]), gr.choice(["EXECUTE", "EXECUTE", "EXECUTE", "SKIP: not needed"]),
                           gr.choice(["feature", "feature", "mvp", "nope"]), fields, more),
           attempt, code=gr.choice(GR_CODES), unit=gr.choice([None, None, "api", "web"]), project=gr.choice([None, "/work/project"]), unattended=gr.random() < 0.08,
           fence=gr.choice(GR_FENCES), fence_switch=gr.choice([None, "withhold"]))

# A unit named with no name at all: it is still the unit the refusal names, and no unit a remedy can say.
for stage in ("functional-design", "nfr-design", "code-generation"):
    for mark in (" ", "-", "?", "R", "x", None):
        for fields in ({"Construction Iteration": "unit-major"},
                       {"Construction Iteration": "unit-major", "Active Unit": "api", "Unit Stage": stage, "Unit State": "in-progress"},
                       {"Construction Iteration": "unit-major", "Construction Checkpoints": "enabled", "Active Unit": "api", "Unit Stage": stage, "Unit State": "in-progress"}):
            for code, attempt in (("REVIEW_EVIDENCE_MISSING", gr_attempt()),
                                  ("UNIT_COMPLETION_MISSING", gr_attempt(reviewCoverage="missing")),
                                  ("REVIEW_BUDGET_EXHAUSTED", gr_attempt(reviewBudget={"used": 1, "limit": 1})),
                                  ("SUMMARY_EVIDENCE_MISSING", gr_attempt(summaryCoverage="stale", reviewCoverage="stale"))):
                gr_add(stage, gr_state(stage, mark, fields=fields), attempt, code=code, unit="")


def gr_plain(lines, fields=None, scope="feature"):
    head = "".join(f"- **{name}**: {value}\n" for name, value in (fields or {}).items())
    return f"# AI-DLC State\n\n## Workflow\n- **Scope**: {scope}\n{head}\n## Stage Progress\n" + "".join(f"- [{mark}] {slug} — {suffix}\n" for mark, slug, suffix in lines)


# A stage the plan leaves out: the scopes that run it are named when they are few, and the person picks either way.
for stage in ("market-research", "feasibility", "intent-capture", "user-stories", "functional-design", "code-generation", "nope"):
    for mark in (" ", "S", "x"):
        gr_add(stage, gr_plain([(mark, stage, "SKIP: not in this scope")], scope="bugfix"), gr_attempt())
# What a line says after its dash, only where it starts.
for suffix in ("EXECUTE (was SKIP)", "NO SKIP", "SKIP", "SKIPPED", "skip", " SKIP", "EXECUTE"):
    for mark in (" ", "-", "x"):
        gr_add("requirements-analysis", gr_plain([(mark, "requirements-analysis", suffix)]), gr_attempt())
# A stage listed twice: the first line is the stage's state, the last one is what the walk's block reads.
for first, last in ((("-", "EXECUTE"), ("x", "EXECUTE")), (("x", "EXECUTE"), ("-", "EXECUTE")), ((" ", "SKIP: no"), ("-", "EXECUTE")), (("-", "EXECUTE"), (" ", "SKIP: no")),
                    (("S", "EXECUTE"), (" ", "EXECUTE")), ((" ", "EXECUTE"), ("S", "EXECUTE"))):
    for stage in ("requirements-analysis", "nfr-design"):
        gr_add(stage, gr_plain([(first[0], stage, first[1]), (last[0], stage, last[1])], {"Construction Iteration": "unit-major"}), gr_attempt())
    # And the same of the stage before the one refused: whether the refused stage is the block's first.
    for unit in (None, "api"):
        gr_add("nfr-requirements", gr_plain([(first[0], "functional-design", first[1]), (" ", "nfr-requirements", "EXECUTE"), (last[0], "functional-design", last[1])],
                                            {"Construction Iteration": "unit-major"}), gr_attempt(), unit=unit)
# Construction's checkpoints count only where a stage of the walk writes code.
for code_line in ((" ", "EXECUTE"), ("S", "EXECUTE"), (" ", "SKIP: no code here"), ("x", "EXECUTE"), None):
    for checkpoints in ("enabled", "disabled", None):
        for unit_state in ("in-progress", "done"):
            fields = {"Construction Iteration": "unit-major", "Active Unit": "api", "Unit Stage": "functional-design", "Unit State": unit_state}
            if checkpoints:
                fields["Construction Checkpoints"] = checkpoints
            lines = [("-", "functional-design", "EXECUTE"), (" ", "nfr-design", "EXECUTE")] + ([(code_line[0], "code-generation", code_line[1])] if code_line else [])
            for scope in ("feature", "poc"):
                gr_add("functional-design", gr_plain(lines, fields, scope), gr_attempt(reviewBudget={"used": 1, "limit": 1}), code="REVIEW_BUDGET_EXHAUSTED",
                       project="/work/project")
# A way on that would run as an operation naming what none may (a stage or a unit that is no identifier, a fence no
# person switches): the evaluator throws, and only where it builds that operation.
for stage in ("bad stage", "-x", "", "a" * 256, "a" * 257, "requirements-analysis"):
    for mark in (" ", "-", "?", "R", "x"):
        gr_add(stage, gr_plain([(mark, stage, "EXECUTE")]), gr_attempt())
        gr_add(stage, gr_plain([(mark, stage, "SKIP: left out")]), gr_attempt())
for unit in ("we b", "-bad", "a" * 256, "a" * 257, "api"):
    for code, mark in (("UNIT_COMPLETION_MISSING", "-"), ("UNIT_COMPLETION_MISSING", " "), ("REVIEW_EVIDENCE_MISSING", "-"), ("REVIEW_EVIDENCE_MISSING", " ")):
        for fields in ({}, {"Construction Iteration": "unit-major"}):
            gr_add("nfr-design", gr_plain([(mark, "nfr-design", "EXECUTE")], fields), gr_attempt(), code=code, unit=unit)
for fence_switch in (None, "offer", "withhold"):
    for mark in ("-", "x"):
        gr_add("requirements-analysis", gr_plain([(mark, "requirements-analysis", "EXECUTE")]), gr_attempt(), fence="human-presence", fence_switch=fence_switch)
# And a unit's completion at a stage whose name is no identifier, the unit's own name being one.
for stage in ("-x", "st@ge", "a" * 257, "a" * 256):
    for mark in ("-", "?", " "):
        gr_add(stage, gr_plain([(mark, stage, "EXECUTE")]), gr_attempt(), code="UNIT_COMPLETION_MISSING", unit="api")
# A project directory that is no name at all is not named in a command.
for project in ("", "/work/project", None):
    gr_add("requirements-analysis", gr_plain([("R", "requirements-analysis", "EXECUTE")]), gr_attempt(), project=project)
    gr_add("functional-design",
           gr_plain([("-", "functional-design", "EXECUTE"), (" ", "code-generation", "EXECUTE")],
                    {"Construction Iteration": "unit-major", "Construction Checkpoints": "enabled", "Active Unit": "api", "Unit Stage": "functional-design", "Unit State": "done"}),
           gr_attempt(reviewBudget={"used": 1, "limit": 1}), code="REVIEW_BUDGET_EXHAUSTED", project=project)

# --- The sentence a prose refusal ends with (focus-lifecycle) ----------------
#
# `recoveryGuidance`: the first way on the evaluator would offer for a recovery already spent, as one sentence; and
# `requestChangesResetIsExecutable`: whether a Request Changes can reset the attempt now.

rg = random.Random(seed * 7919 + 33)


def rg_add(stage, state, unit=None, unattended=None, project="/work/project"):
    add("recovery_guidance", stage=stage, unit=unit, project=project, state=state, unattended=unattended)


for _ in range(60 * scale):
    stage = rg.choice(GR_STAGES)
    fields = {}
    if rg.random() < 0.6:
        fields["Construction Iteration"] = rg.choice(["unit-major", "unit-major", "unit-major", " unit-major ", "stage-major"])
    if rg.random() < 0.06:
        fields["Unit Ownership"] = "team"
    if rg.random() < 0.6:
        fields["Active Unit"] = rg.choice(["api", "api", "web", "-bad", "", "u1-auth"])
        if rg.random() < 0.8:
            fields["Unit Stage"] = stage if rg.random() < 0.6 else rg.choice(GR_BLOCK)
        if rg.random() < 0.7:
            fields["Unit State"] = rg.choice(["in-progress", "in-progress", "done"])
    more = "".join(f"- [{rg.choice([' ', ' ', '-', 'x', 'S'])}] {other} — {rg.choice(['EXECUTE', 'EXECUTE', 'EXECUTE', 'SKIP: not needed'])}\n"
                   for other in GR_BLOCK if other != stage and rg.random() < 0.6)
    rg_add(stage, gr_state(stage, rg.choice(GR_MARKS + [None]), rg.choice(["EXECUTE", "EXECUTE", "EXECUTE", "SKIP: not needed"]), rg.choice(GR_SCOPES), fields, more),
           unit=rg.choice([None, None, "api", "web", "we b", ""]), unattended=rg.choice([None, None, None, "1", "0", "true"]),
           project=rg.choice(["/work/project", "/work/my project", ""]))
# Each state of a stage, outside a walk and at each place of one, with a person watching and without.
for stage in ("requirements-analysis", "functional-design", "nfr-design", "code-generation"):
    for mark in GR_MARKS + [None]:
        for suffix in ("EXECUTE", "SKIP: not needed"):
            for fields in ({}, {"Construction Iteration": "unit-major"},
                           {"Construction Iteration": "unit-major", "Active Unit": "api", "Unit Stage": stage, "Unit State": "in-progress"},
                           {"Construction Iteration": "unit-major", "Active Unit": "api", "Unit Stage": "nfr-requirements"},
                           {"Construction Iteration": "unit-major", "Unit Ownership": "team"}):
                for unit in (None, "api", "web"):
                    for unattended in (None, "1"):
                        rg_add(stage, gr_state(stage, mark, suffix, fields=fields), unit=unit, unattended=unattended)
# A stage or a unit that is no identifier: the sentence is thrown where its way on is an operation.
for stage in ("bad stage", "", "nfr-design"):
    for unit in (None, "we b", "-bad", "api"):
        for mark in (" ", "-", "R", "x"):
            for fields in ({}, {"Construction Iteration": "unit-major"}):
                rg_add(stage, gr_plain([(mark, stage, "EXECUTE")], fields), unit=unit)

# --- What a review request says back, and where a review's files go ----------
#
# `reviewAttemptId`, `reviewRecordRelativePath`, `reviewDraftRelativePath`, the two review commands, the note for
# the conductor, the sentence of a spent recovery, the repair of the units block, and the fields a row repeats for a
# request from before review records.

rq = random.Random(seed * 7919 + 34)
RQ_STAGES = ["requirements-analysis", "code-generation", "a.b_c-d", "9lives", "", "a b", "-x", ".x", "x/y", "ç", "st@ge"]
RQ_UNITS = [None, None, "api", "u1-auth", "A.b_c-9", "", "-bad", "a b", ".x", "x/y", "a" * 64, "a" * 65, "é"]
RQ_ATTEMPTS = ["0123456789abcdef", "ffffffffffffffff", "", "not-hex", "../x"]
RQ_ITERATIONS = [1, 2, 3, 10, 99, 0, 2 ** 53, 2 ** 53 + 1, 10 ** 21, 10 ** 22]
RQ_REQUESTS = [None, None, "review:" + "0123456789abcdef" * 2, "review:" + "f" * 32, "review:" + "f" * 31, "review:" + "F" * 32, "review:", "", "x" * 40,
               "review:" + "0" * 33, " review:" + "0" * 32]
RQ_FLOORS = ["", "unstarted", "2026-11-18T10:00:00.000Z|shard-a|12", "x", "é ü", "a\nb", " ", "0"]


def rq_add(op, **given):
    add("review_request", op=op, **given)


for floor in RQ_FLOORS:
    rq_add("attempt", floor=floor)
for _ in range(20 * scale):
    rq_add("attempt", floor="".join(rq.choice("abc|: -0159ZT.é\n") for _ in range(rq.randint(1, 40))))
for stage in RQ_STAGES:
    for unit in RQ_UNITS:
        rq_add("record", stage=stage, unit=unit, attempt=rq.choice(RQ_ATTEMPTS), iteration=rq.choice(RQ_ITERATIONS))
        for request in RQ_REQUESTS:
            rq_add("draft", stage=stage, unit=unit, attempt=rq.choice(RQ_ATTEMPTS), iteration=rq.choice(RQ_ITERATIONS), request=request)
for iteration in RQ_ITERATIONS:
    for attempt in RQ_ATTEMPTS:
        rq_add("record", stage="code-generation", unit=rq.choice([None, "api"]), attempt=attempt, iteration=iteration)
        rq_add("draft", stage="code-generation", unit=rq.choice([None, "api"]), attempt=attempt, iteration=iteration, request=rq.choice(RQ_REQUESTS[:4]))
RQ_PROJECTS = ["/work/project", "/work/my project", "/work/it's", "C:\\work\\project", "", "/work/$HOME", "relative/dir", "/work/a;b"]
RQ_REVIEWERS = ["architecture-reviewer-agent", "product-reviewer-agent", "a reviewer", "", "it's"]
for _ in range(40 * scale):
    rq_add("command", verdict=rq.random() < 0.5, project=rq.choice(RQ_PROJECTS), stage=rq.choice(RQ_STAGES), reviewer=rq.choice(RQ_REVIEWERS),
           unit=rq.choice(RQ_UNITS), single=rq.choice([None, None, True, False]), iteration=rq.choice(RQ_ITERATIONS), retry=rq.choice([None, None, True, False]))
for verdict in (True, False):
    for unit in (None, "", "api"):
        for single in (None, True, False):
            for retry in (None, True, False):
                rq_add("command", verdict=verdict, project="/work/project", stage="code-generation", reviewer="architecture-reviewer-agent", unit=unit, single=single,
                       iteration=2, retry=retry)
for reviewer in RQ_REVIEWERS:
    for file in ("aidlc/spaces/default/intents/rec-1a2b3c4d/.aidlc-engine/reviews/code-generation/stage/0123456789abcdef/1.review.md", "the review file this request opened", ""):
        rq_add("note", reviewer=reviewer, file=file, verdict=rq.choice(["aidlc engine log review --stage code-generation --reviewer x --iteration 1 --verdict '<READY|NOT-READY>' --project-dir /work/project", ""]))
for stage in ("code-generation", "", "a b"):
    for guidance in (None, "", "Restart this stage with /aidlc --stage code-generation; the recorded answers survive, and the stage will ask for confirmation again."):
        for valid in (None, True, False):
            rq_add("spent", stage=stage, guidance=guidance, valid=valid)
for reason, detail in (("missing-block", "no fenced yaml block starts with units:"), ("invalid-yaml", "line 3: bad indentation"), ("", ""), ("cycle", "a -> b -> a")):
    rq_add("units_block", reason=reason, detail=detail)
for prior_digest in (None, "none", "sha256:" + "a" * 64):
    for prior_length in (None, 0, 120, 2 ** 53):
        for challenge in (None, "review:" + "1" * 32, ""):
            rq_add("echo", legacy={"artifact": rq.choice(["requirements.md", "inception/requirements-analysis/requirements.md", ""]), "offset": rq.choice([0, 1, 4096, 2 ** 53]),
                                   "priorDigest": prior_digest, "priorLength": prior_length, "challenge": challenge, "priorAppendix": rq.random() < 0.5})

# --- What a reviewer wrote, checked before it is recorded (focus-evidence) ----
#
# `validateReviewAppendix`: the review states one verdict, its reviewer and its pass in lines a reader of the
# rendered review sees as such, and is one section with nothing of the document's own rank after it.
# `demoteReviewHeadings`: a review file's own `#` and `##` headings made `###`.

rt = random.Random(seed * 7919 + 35)
RT_REVIEWER = "aidlc-architecture-reviewer-agent"


def rt_expected(verdict="READY", reviewer=RT_REVIEWER, iteration=1, challenge=None, standalone=None):
    expected = {"verdict": verdict, "reviewer": reviewer, "iteration": iteration, "reviewChallenge": challenge}
    if standalone is not None:
        expected["standalone"] = standalone
    return expected


def rt_validate(text, expected=None, raw=None):
    # Focus does not read struck text, and refuses to compare a value that holds a tilde with one it could equal
    # either way (a deliberate deviation): nothing is asked of upstream there.
    said = [expected[key] for key in ("verdict", "reviewer", "reviewChallenge") if isinstance(expected[key], str)] if expected else []
    if text is not None and "~" in text and any("~" in value or "\x03" in value for value in said):
        return
    if raw is not None:
        add("review_text", op="validate", hex=raw.hex(), expected=expected or rt_expected())
    else:
        add("review_text", op="validate", text=text, expected=expected or rt_expected())


def rt_demote(text, raw=None):
    if raw is not None:
        add("review_text", op="demote", hex=raw.hex())
    else:
        add("review_text", op="demote", text=text)


RT_FIELDS = f"**Verdict:** READY\n**Reviewer:** {RT_REVIEWER}\n**Iteration:** 1\n"
RT_TABLE = "### Findings\n\n| ID | Severity | Location | Finding | Required action | Status |\n|---|---|---|---|---|---|\n| R-01 | Major | a.md | It is wrong | Fix it | Open |\n"
RT_REVIEW = f"## Review\n\n{RT_FIELDS}\n{RT_TABLE}"
# How a value may be written, where plain words are the only ones that count.
RT_VALUES = ["READY", "NOT-READY", "READY ", "READY\t", "READY  ", "READY\\", " READY", "ready", "READY.", "*READY*", "**READY**", "`READY`", "~~READY~~", "~READY~", "[READY](x)",
             "<b>READY</b>", "READY <!-- note -->", "RE&#65;DY", "RE&#x41;DY", "READ\\Y", "\\READY", "READY &amp; more", "READY\u2028x", "READY &#13; x", "READY\x0bx", "READY\x0cx",
             "READY\x00", "READY\x01", "READY\x02\x03", "![READY](x)", "<READY>", "<http://ready>", "READY NOT-READY", "", " ", "\t", "READY https://x.example", "READY[^1]",
             "RE\u00adADY", "ＲＥＡＤＹ", "READY \\| x", "READY\\\nmore", "READY  \nmore"]
# How a label may be written: only bold, the label and its colon alone inside it, at the start of the line.
RT_LABELS = ["**Verdict:**", "__Verdict:__", "**Verdict**:", "*Verdict:*", "**verdict:**", "** Verdict:**", "**Verdict: **", "**Verdict:**\u00a0", "Verdict:", "<strong>Verdict:</strong>",
             "**Verdict :**", "***Verdict:***", "**`Verdict:`**", "**Verd*ict*:**", "**Verdict\\:**", "**Verdict&#58;**", "**Verdict:** **Verdict:**", "x **Verdict:**", "\\**Verdict:**",
             "**\x01Verdict:**", "**Ver\ndict:**", "**[Verdict:](x)**", "~~**Verdict:**~~"]
# Where a line may sit: only a paragraph of the document itself is read.
RT_PLACES = ["{line}\n", "  {line}\n", "   {line}\n", "    {line}\n", "\t{line}\n", "> {line}\n", "- {line}\n", "1. {line}\n", "* text\n\n  {line}\n", "```\n{line}\n```\n", "~~~md\n{line}\n~~~\n",
             "<div>\n{line}\n</div>\n", "<div>\n\n{line}\n\n</div>\n", "<!--\n{line}\n-->\n", "<!-- {line} -->\n", "| a |\n|---|\n| {line} |\n", "| a |\n|---|\n{line}\n",
             "text before\n{line}\n", "{line}\ntext after\n", "{line}\n===\n", "{line}\n---\n", "### {line}\n", "> quoted\n{line}\n", "- item\n{line}\n", "- item\n\n{line}\n",
             "<details>\n{line}\n", "<span>x</span>\n{line}\n", "[ref]: http://x\n{line}\n", "***\n{line}\n", "<pre>\n{line}\n</pre>\n", "<script>\n{line}\n</script>\n", "{line}\\\n", "{line}  \n"]
RT_REST = f"**Reviewer:** {RT_REVIEWER}\n\n**Iteration:** 1\n"

rt_validate(RT_REVIEW)
rt_validate(RT_REVIEW, rt_expected("NOT-READY"))
rt_validate(RT_REVIEW, rt_expected(reviewer="someone-else"))
rt_validate(RT_REVIEW, rt_expected(iteration=2))
for value in RT_VALUES:
    for label in ("**Verdict:**",):
        rt_validate(f"## Review\n\n{label} {value}\n\n{RT_REST}")
        rt_validate(f"## Review\n\n{label} {value}\n\n{RT_REST}", rt_expected("NOT-READY"))
    rt_validate(f"## Review\n\n**Verdict:** READY\n\n**Reviewer:** {value}\n\n**Iteration:** 1\n", rt_expected(reviewer="READY"))
    rt_validate(f"## Review\n\n**Verdict:** READY\n\n**Reviewer:** READY\n\n**Iteration:** {value}\n", rt_expected(reviewer="READY"))
for label in RT_LABELS:
    rt_validate(f"## Review\n\n{label} READY\n\n{RT_REST}")
    rt_validate(f"## Review\n\n{label}READY\n\n{RT_REST}")
    rt_validate(f"## Review\n\n{label}\tREADY\n\n{RT_REST}")
for place in RT_PLACES:
    for line in ("**Verdict:** READY", "**Verdict:** NOT-READY"):
        # The line alone where it sits, and beside a line that counts.
        rt_validate("## Review\n\n" + place.format(line=line) + "\n" + RT_REST)
        rt_validate("## Review\n\n**Verdict:** READY\n\n" + place.format(line=line) + "\n" + RT_REST)
# The same line twice is one line; two values are two.
for pair in (("READY", "READY"), ("READY", "NOT-READY"), ("READY", "READY "), ("READY", "ready"), ("READY", "*READY*")):
    rt_validate(f"## Review\n\n**Verdict:** {pair[0]}\n\n{RT_REST}\n**Verdict:** {pair[1]}\n")
    rt_validate(f"## Review\n\n**Verdict:** READY\n\n**Reviewer:** {pair[0]}\n**Reviewer:** {pair[1]}\n\n**Iteration:** 1\n", rt_expected(reviewer="READY"))
    rt_validate(f"## Review\n\n**Verdict:** READY\n\n**Reviewer:** x\n\n**Iteration:** 1\n**Iteration:** {'1' if pair[0] == pair[1] else '2'}\n", rt_expected(reviewer="x"))
# The pass, as the request counts it.
for written, asked in (("1", 1), ("01", 1), ("1.0", 1), ("2", 2), ("10", 10), ("1e+21", 10 ** 21), ("1000000000000000000000", 10 ** 21), ("9007199254740993", 2 ** 53 + 1), ("9007199254740992", 2 ** 53 + 1),
                       ("1", 2), ("١", 1), ("+1", 1)):
    rt_validate(f"## Review\n\n**Verdict:** READY\n**Reviewer:** x\n**Iteration:** {written}\n", rt_expected(reviewer="x", iteration=asked))
# The challenge of a request of the retired protocol: omitted when none was issued, once and the same when one was.
RT_CHALLENGE = "review:" + "0123456789abcdef" * 2
for lines in ("", f"**Request Challenge:** {RT_CHALLENGE}\n", f"**Request Challenge:** {RT_CHALLENGE}\n**Request Challenge:** {RT_CHALLENGE}\n", "**Request Challenge:** review:" + "f" * 32 + "\n",
              f"**Request challenge:** {RT_CHALLENGE}\n", f"> **Request Challenge:** {RT_CHALLENGE}\n", f"**Request Challenge:** `{RT_CHALLENGE}`\n"):
    for challenge in (None, RT_CHALLENGE):
        rt_validate(f"## Review\n\n{RT_FIELDS}{lines}", rt_expected(challenge=challenge))
# How the review opens: only blank lines, then the exact heading; a file of its own need not open with it.
RT_OPENINGS = ["## Review\n", "\n\n## Review\n", " \t\n## Review \t\n", "## Review", "##  Review\n", "## review\n", " ## Review\n", "## Review #\n", "## Reviewed\n", "# Review\n", "### Review\n",
               "Review\n------\n", "intro\n\n## Review\n", "", "\ufeff## Review\n", "<!-- x -->\n## Review\n", "## Review\r\n", "## Review\r", "\r\n## Review\n", "## Review\x0b\n", "## Review\u00a0\n"]
for opening in RT_OPENINGS:
    for standalone in (None, False, True):
        rt_validate(f"{opening}\n{RT_FIELDS}", rt_expected(standalone=standalone))
# Nothing of the document's own rank after the heading, as Markdown or as HTML; and one Review section.
RT_AFTER = ["# Top\n", "## Next\n", "### Third\n", "#### Fourth\n", "Next\n====\n", "Next\n----\n", "   ## Indented\n", "    ## Code\n", "> ## Quoted\n", "- ## Listed\n", "```\n## Fenced\n```\n",
            "<!-- ## Comment -->\n", "<h1>Top</h1>\n", "<h2 class=\"x\">Next</h2>\n", "<H2>Next</H2>\n", "<h3>Third</h3>\n", "<div><h1>In</h1></div>\n", "<!-- <h1>x</h1> -->\n",
            "<script><h1>x</h1></script>\n", "<div>\n<!-- <h2> -->\n</div>\n", "text <h1>inline</h1> text\n", "<h1\n", "<h10>x</h10>\n", "<header>x</header>\n", "\\## Escaped\n", "##NoSpace\n",
            "## \n", "##\n", "#\t\n", "| a |\n|---|\n## After a table\n", "text\n## After text\n", "<div>\n## Inside a block\n</div>\n", "<div>\n\n## After a blank in a block\n\n</div>\n",
            "### Review\n", "### review\n", "#### REVIEW  \n", "### **Review**\n", "### *Review*\n", "### `Review`\n", "### Review notes\n", "### Re\\view\n", "### Review ###\n",
            "### &#82;eview\n", "###### Review\n", "### \u00a0Review\u00a0\n", "### [Review](x)\n", "### <b>Review</b>\n", "> ### Review\n", "### Review\n\n### Review\n"]
for after in RT_AFTER:
    rt_validate(f"## Review\n\n{RT_FIELDS}\n{after}")
    rt_validate(f"{RT_FIELDS}\n{after}", rt_expected(standalone=True))
    rt_validate(f"## Review\n\n{after}\n{RT_FIELDS}")
    rt_demote(f"## Review\n\n{RT_FIELDS}\n{after}")
    rt_demote(f"{after}\n## Review\n\n{RT_FIELDS}")
    rt_demote(after)
# Bytes that are not text, a byte order mark, and each kind of line end. (The reviewer's name is none an engine has:
# bytes are not translated.)
RT_PLAIN = "**Verdict:** READY\n**Reviewer:** the-reviewer\n**Iteration:** 1\n"
for raw in (b"\xff\xfe", b"## Review\n\n**Verdict:** READY\xc3\n", b"\xef\xbb\xbf## Review\n\n" + RT_PLAIN.encode(), b"\xed\xa0\x80", b"", b"\xef\xbb\xbf", b"\xef\xbb\xbf\xef\xbb\xbf## Review\n\n" + RT_PLAIN.encode(),
            ("## Review\r\n\r\n" + RT_PLAIN.replace("\n", "\r\n")).encode(), ("## Review\r\r" + RT_PLAIN.replace("\n", "\r")).encode(), b"\xef\xbb\xbf# Top\r\n## Next\rtext\n### Third\n",
            b"# Top\r\n\r\n## Review\r\n", b"\xff# Top\n", ("## Review\n\n" + RT_PLAIN).encode() + b"\xef\xbb\xbf", RT_PLAIN.encode(), b"\xef\xbb\xbf" + RT_PLAIN.encode(),
            ("## Review\n\n" + RT_PLAIN.replace("\n", "\n\r")).encode(), b"\xef\xbb\xbf## Top\n", b"\xef\xbb\xbf\n## Review\n## Top\r\n"):
    rt_validate(None, rt_expected(reviewer="the-reviewer"), raw=raw)
    rt_validate(None, rt_expected(reviewer="the-reviewer", standalone=True), raw=raw)
    rt_demote(None, raw=raw)
# A byte order mark where the section starts, which the renderer takes for itself, once.
for mark in ("\ufeff", "\ufeff\ufeff", " \ufeff", "\ufeff "):
    rt_validate(f"## Review\n{mark}{RT_FIELDS}")
    rt_validate(f"## Review\n{mark}## Next\n\n{RT_FIELDS}")
    rt_validate(f"{mark}## Next\n\n{RT_FIELDS}", rt_expected(standalone=True))
    rt_validate(f"{mark}{RT_FIELDS}", rt_expected(standalone=True))
    rt_validate(f"{RT_FIELDS}\n{mark}## Next\n", rt_expected(standalone=True))
    rt_demote(f"{mark}## Next\n\n{RT_FIELDS}")
# A heading line as it is named in the row that says it was changed.
for heading in ("# " + "x" * 200, "## " + "é" * 130, "## 😀" * 70, "#  two  spaces  ", "## tab\there", "## ctrl\x01\x1f\x7f", "# #", "## Review", "  ## Review  ", "## Review now", "#", "##", "# a #", "## a ##   "):
    rt_demote(f"{heading}\n\ntext\n")
    rt_demote(f"## Review\n\n{heading}\n")
    rt_demote(f"\n\n{heading}\n## Second\n")
# Reviews drawn from the pieces above.
for _ in range(150 * scale):
    parts = []
    if rt.random() < 0.8:
        parts.append(rt.choice(RT_OPENINGS[:6]))
    for _ in range(rt.randint(1, 6)):
        kind = rt.random()
        if kind < 0.45:
            label = rt.choice(["**Verdict:**", "**Reviewer:**", "**Iteration:**", "**Request Challenge:**"] * 4 + RT_LABELS)
            value = rt.choice(["READY", "NOT-READY", RT_REVIEWER, "1", "2", RT_CHALLENGE] * 5 + RT_VALUES)
            parts.append(rt.choice(RT_PLACES[:3] * 6 + RT_PLACES).format(line=f"{label} {value}"))
        elif kind < 0.6:
            parts.append(rt.choice(RT_AFTER))
        elif kind < 0.75:
            parts.append(RT_FIELDS)
        elif kind < 0.85:
            parts.append(RT_TABLE)
        else:
            parts.append(rt.choice(["Some prose about the work.\n", "- a point\n- another\n", "> a quote\n", "```ts\nconst x = 1;\n```\n", "\n", "---\n"]))
        if rt.random() < 0.7:
            parts.append("\n")
    review = "".join(parts)
    rt_validate(review, rt_expected(rt.choice(["READY", "READY", "NOT-READY"]), rt.choice([RT_REVIEWER, RT_REVIEWER, "READY"]), rt.choice([1, 1, 2]),
                                    rt.choice([None, None, None, RT_CHALLENGE]), rt.choice([None, True, False])))
    if rt.random() < 0.5:
        rt_demote(review)
# Reviews made of the marks Markdown reads, in no order a person would write: what counts is still what a reader
# of the rendering sees.
RT_SOUP = ["**", "**", "*", "_", "__", "~~", "~", "`", "``", "[", "]", "(x)", "<b>", "</b>", "<!--", "-->", "&amp;", "\\", "|", "# ", "## ", "### ", "> ", "- ", "1. ", "```\n", "    ", "\t",
           "Verdict:", "Verdict:", "READY", "READY", "NOT-READY", "Reviewer:", "x", "Iteration:", "1", " ", " ", " ", "\n", "\n", "\n\n", "\n\n", "===\n", "---\n", "<div>", "</div>", "<h1>",
           "Review", "| a |\n|---|\n", "  \n", "![", "<http://x>", "\\\n"]
for _ in range(200 * scale):
    soup = "".join(rt.choice(RT_SOUP) for _ in range(rt.randint(4, 30)))
    tail = rt.choice(["", "", f"\n\n**Verdict:** READY\n**Reviewer:** x\n**Iteration:** 1\n", "\n**Verdict:** READY\n\n**Reviewer:** x\n\n**Iteration:** 1\n"])
    head = rt.choice(["## Review\n\n", "## Review\n", ""])
    rt_validate(head + soup + tail, rt_expected(rt.choice(["READY", "READY", "NOT-READY"]), "x", 1, None, rt.choice([None, True])))
    if rt.random() < 0.4:
        rt_demote(head + soup + tail)
# What a sweep of mutants over the port found nothing to tell apart with. Marks in a value that the renderer reads
# (struck text with one tilde and with two) or rewrites (U+0000, and the three characters it writes its marks
# with); what follows struck text in the same paragraph; vertical tab and form feed, which are characters like any
# other; tags that only start like `<h1>`; raw-text elements in capitals; and a blank line of spaces under a list
# item that holds a link reference definition and nothing else.
for value, reviewer in (("a~b~c", "a~b~c"), ("~~a~~", "~~a~~"), ("a~~b", "a~~b"), ("a\x00b", "a\ufffdb"), ("a\x00b", "a\x00b"), ("a\x03b", "a\\u0003b"), ("a\x03b", "a\x03b"),
                        ("a\x01b", "a\\u0001b"), ("a\x01b", "a\x01b"), ("a\x02b", "a\\u0002b"), ("a\x02b", "a\x02b"), ("a\x04b", "a\x04b"), ("a\x04b", "a\\u0004b"),
                        ("a\\u0003b", "a\\u0003b"), ("a\x0bb", "a\x0bb"), ("a\x0cb", "a\x0cb"), ("a\x0b", "a"), ("a\x0c", "a"), ("\x0ba", "a"), ("a\x0b", "a\x0b"), ("a\ue000b\x0bc", "a\ue000b\x0bc"),
                        ("a\x0bb\x0cc\ue000\ue001", "a\x0bb\x0cc\ue000\ue001"), ("a\ue000b", "a\x0bb")):
    rt_validate(f"## Review\n\n**Verdict:** READY\n**Reviewer:** {value}\n**Iteration:** 1\n", rt_expected(reviewer=reviewer))
    rt_validate(f"**Reviewer:** {value}\n\n**Iteration:** 1\n\n**Verdict:** NOT-READY\n", rt_expected("NOT-READY", reviewer, standalone=True))
for body in (f"**Verdict:** READY\n~~struck~~ tail\n**Reviewer:** {RT_REVIEWER}\n~x~\n**Iteration:** 1\n", f"~~struck~~\n{RT_FIELDS}", f"{RT_FIELDS}~~struck~~\n", f"{RT_FIELDS}~struck~ and more\n",
             f"**Verdict:** READY\n*em* tail\n**Reviewer:** {RT_REVIEWER}\n[l](x) tail\n**Iteration:** 1\n![i](x) tail\n", f"{RT_FIELDS}`code` tail\n", f"~~**Verdict:** READY~~\n{RT_REST}",
             f"~~a\n**Verdict:** READY~~\n{RT_REST}", f"**Verdict:** READY\n~~a\n**Reviewer:** {RT_REVIEWER}\nb~~\n**Iteration:** 1\n",
             f"##\x0bNext\n\n{RT_FIELDS}", f"#\x0cTop\n\n{RT_FIELDS}", f"{RT_FIELDS}\n##\x0b\n", f"{RT_FIELDS}\n#\x0c\n", f"\x0b{RT_FIELDS}", f"\x0c\n{RT_FIELDS}", f"**Verdict:** READY\x0b\n{RT_REST}",
             f"**Verdict:** READY\x0c\n{RT_REST}", f"**Verdict:**\x0bREADY\n{RT_REST}", f"**Verdict:** READY\n\x0b\n    **Reviewer:** {RT_REVIEWER}\n\x0c\n\t**Iteration:** 1\n",
             f"{RT_FIELDS}\x0b\nNext\n----\n", f"{RT_FIELDS}\n\x0b\nNext\n----\n", f"{RT_FIELDS}\n<div\x0bx>\n<h1>\n", f"{RT_FIELDS}\n\x0c## Next\n", f"{RT_FIELDS}\n## Next\x0b\n",
             f"{RT_FIELDS}\n### Review\x0c\n", f"{RT_FIELDS}\n###\x0bReview\n", f"{RT_FIELDS}\n\ue000\n## Ne\ue000xt\x0b\n",
             f"{RT_FIELDS}\n<div>\n<h1x>hello</h1x>\n</div>\n", f"{RT_FIELDS}\n<div>\n<H12>\n</div>\n", f"{RT_FIELDS}\n<div>\n<h2-x>\n</div>\n", f"{RT_FIELDS}\n<div><h1/></div>\n", f"{RT_FIELDS}\n<div><h2\n>\n",
             f"{RT_FIELDS}\n<div>\n<h1", f"{RT_FIELDS}\n<h1x>\n", f"{RT_FIELDS}\n<h1x>hello</h1x>\n", f"{RT_FIELDS}\n<div><h3></div>\n", f"{RT_FIELDS}\n<div><h></div>\n", f"{RT_FIELDS}\n<div><H2\t></div>\n",
             f"{RT_FIELDS}\n<SCRIPT>\n<h1>x</h1>\n</SCRIPT>\n", f"{RT_FIELDS}\n<Style><h2></STYLE>\n", f"{RT_FIELDS}\n<div><TEXTAREA><h1></textarea></div>\n", f"{RT_FIELDS}\n<div><Script x><h1>\n",
             f"{RT_FIELDS}\n<script>\n</SCRIPT ><h1>\n</script>\n", f"{RT_FIELDS}\n<div><scripts><h1></scripts></div>\n", f"{RT_FIELDS}\n<div><TITLE><h1></title><XMP><h2></xmp></div>\n",
             f"{RT_FIELDS}\n<div><!-- <h1> --><IFRAME><h1></IFRAME><NoEmbed><h2></noembed><NOFRAMES><h1></noframes><PlainText><h1></plaintext><TEMPLATE><h2></template></div>\n",
             f"- [foo]: /url\n    \n\n{RT_FIELDS}", f"- [foo]: /url\n   \t\n{RT_FIELDS}", f"1. [a]: b\n     \n{RT_FIELDS}", f"> - [a]: b\n>     \n\n{RT_FIELDS}", f"- [foo]: /url\n      \n  text\n\n{RT_FIELDS}",
             f"{RT_FIELDS}  \n\t\n## Next\n", f"<div>\n  \n{RT_FIELDS}", f"<div>\n{RT_FIELDS}", f"> <div>\n{RT_FIELDS}", f"- <div>\n{RT_FIELDS}", f"<!-- c --> x\n{RT_FIELDS}", f"<?php x ?>\n{RT_FIELDS}<div>",
             f"{RT_FIELDS}***\n", f"{RT_FIELDS}```\n**Verdict:** NOT-READY\n```\n", f"***\n{RT_FIELDS}", f"```\ncode\n```\n{RT_FIELDS}", f"| a |\n|---|\n| **b** `c` *d* |\n{RT_FIELDS}",
             f"| a |\n|---|\n| b |\n\n{RT_FIELDS}", f"- tight **item** `c`\n- another\n\n{RT_FIELDS}", f"- loose\n\n- **Verdict:** NOT-READY\n\n{RT_FIELDS}"):
    rt_validate(f"## Review\n\n{body}")
    rt_validate(body, rt_expected(standalone=True))
    rt_demote(f"## Review\n\n{body}")
    rt_demote(body)
# Struck text, which the renderer reads by a rule of its own (a run of one or two tildes that flanks text as `*`
# flanks emphasis, inside a word too) and Focus does not read: no line that counts depends on it. And the white
# space of one reader that is none to the other, beside emphasis.
RT_TILDES = ["a~b~c", "a~~b~~c", "~b~c", "a~b~", "a ~b~ c", "~~a~", "~a~~", "~~~a~~~", "a~ b~c", "a ~b ~c", "a~b ~c~d", "~a~", "~~a~~", "a~~.b~~", "~~a.~~b", "a.~b~", "(~a~)", "~(a)~", "~a~b~c~",
             "a\\~b~c", "a\\\\~b~c", "a~b\\~c", "\\~~b~c", "\\~~~b~~c", "a~`b~`c", "`a~b`~c~d", "a~*b~*c", "*a~b*~c", "~a **b~ c**", "**a ~b** c~", "a~[b~](x)c", "[a~b](x)~c~d", "<http://a~b~c>", "<a~b~c@x.yz>",
             "\\<a~b~c@x.yz>", "<b x=~a~>", "<b>~a~</b>", "a~b\u00a0~c", "a\u00a0~b~c", "a~\u2003b~", "a~\x0bb~c", "a\x0b~b~c", "a~b~\x0cc", "a~\u2028b~c", "a~b~\u2029c", "a\u0085~b~", "a*\u2028b*", "a\u2029*b*",
             "*a\u0085*", "_a\x0b_b_", "*a\x0c*b*", "a~b~c~d~e", "a~~b~c~~d~e", "a~b~~c~d~~", "~~a~~~b~", "a~~~b~~~c", "a~~~~b", "x~y", "x~~y", "~", "~~", "~ ~", "a ~ b ~ c", "a~ b ~c", "&#126;a&#126;", "a&tilde;b&tilde;c",
             "a~b~c \u2e00", "a\u2e00~b~\u2e00c", "".join(chr(c) for c in range(0x2e00, 0x2e2f)) + "a~b~c", "a~\ue000~b", "a~b\x0b\u2000~c", "é~ü~ñ", "😀~😀~😀", "a~b~c\\"]
for value in RT_TILDES:
    rt_validate(f"## Review\n\n**Verdict:** READY\n**Reviewer:** {value}\n**Iteration:** 1\n", rt_expected(reviewer=value))
    rt_validate(f"**Reviewer:** {value}\n**Iteration:** 1\n**Verdict:** READY\n", rt_expected(reviewer=value.replace("\\~", "~").replace("\\\\", "\\"), standalone=True))
    rt_validate(f"**Reviewer:** {value}\n**Iteration:** 1\n**Verdict:** READY\n", rt_expected(reviewer=value.replace("~", "\x03"), standalone=True))
    rt_validate(f"## Review\n\n**Verdict:** READY\n**Reviewer:** {value}\n**Iteration:** 1\n**Reviewer:** {RT_REVIEWER}\n")
    rt_validate(f"## Review\n\n**Verdict:** READY\n**Reviewer:** {RT_REVIEWER} {value}\n**Iteration:** 1 {value}\n**Reviewer:** {RT_REVIEWER}\n")
    rt_validate(f"{value}\n**Verdict:** READY\n{value} **Reviewer:** {RT_REVIEWER}\n**Iteration:** 1{value}\n{value}\n", rt_expected(standalone=True))
    rt_validate(f"{value} **Verdict:** READY {value}\n{RT_FIELDS}{value}\n", rt_expected(standalone=True))
    rt_validate(f"x {value} y\n{RT_FIELDS}\n### {value}\n\n> {value}\n>{value}\n\n- {value}\n")
    rt_validate(f"{RT_FIELDS}\n### ~Review~ {value}\n\n<div {value}>\n<h1{value}>\n", rt_expected(standalone=True))
    rt_validate(f"### {value}\n\n{RT_FIELDS}{value}\n")
for html in ("<div>\n<h1\x0b>\n", "<div>\n<h2\x0cx>\n", "<div>\n<h1\u2028>\n", "<div>\n<h1\u0085>\n", "<div>\n<h2\u00a0>\n", "<div>\n<h1~>\n", "<div>\n<h1~a~>\n", "<div>\n<h1 ~a~>\n", "<div>\n<h~1~>\n",
             "<div><script\x0b><h1></script\x0c></div>\n", "<!--\x0b<h1>\x0c-->\n", "<div ~a~>\n<~h1~>\n", "<div>\n<h1\u2e00>\n", "<div>\n<h1\ue000>\n"):
    rt_validate(f"## Review\n\n{RT_FIELDS}\n{html}")
    rt_validate(f"{html}\n{RT_FIELDS}", rt_expected(standalone=True))
# Text that already uses the characters Focus would hand its parser in place of others.
RT_SPACES = "".join(chr(c) for c in list(range(0x2000, 0x200b)) + [0x205f, 0x3000, 0x1680])
for value in ("a\u2000b\x0bc", "a\x0bb\u2000c\x0cd\u2001e", "a\ue000b\u0085c", "a\u0085b\ue000c\ue001d", f"a{RT_SPACES}b\x0bc\x0cd", f"a{RT_SPACES}b\ue000\x0bc\ue001\x0cd\u0085e", "a\x0b\x0c\u0085b"):
    rt_validate(f"## Review\n\n**Verdict:** READY\n**Reviewer:** {value}\n**Iteration:** 1\n", rt_expected(reviewer=value))
    rt_validate(f"**Verdict:** READY\n**Reviewer:** x\n**Iteration:** 1\n\n{value}\n\n##\x0bNext\n\n#\x0cTop\n\n<div>\n<h1\x0b>\n", rt_expected(reviewer="x", standalone=True))
    rt_validate(f"**Verdict:** READY\n**Reviewer:** x\n**Iteration:** 1\n\n{value}\n\n##\x0bNext\n\n#\x0cTop\n\n*a\x0c*b*\n\n<div>\n<h3\x0b>\n", rt_expected(reviewer="x", standalone=True))
    rt_validate(f"{value}\n\x0b\n**Verdict:** READY\n\x0c\n    **Reviewer:** x*\u2028y*\n**Iteration:** 1\n", rt_expected(reviewer="x*", standalone=True))
    rt_validate(f"{value}\n\x0b\n**Verdict:** READY\n\x0c\n    **Reviewer:** x*\u0085y*\n**Iteration:** 1\n", rt_expected(reviewer="x*\u0085y*", standalone=True))
    rt_validate(f"{value}\n\x0b\n**Verdict:** READY\n\x0c\n    **Reviewer:** _x\x0b_y_\n**Iteration:** 1\n", rt_expected(reviewer="_x\x0b_y_", standalone=True))
# What the second sweep asked for. White space that is none to one reader, beside emphasis, where the value says
# which reader read it; the marks of what is not plain text, in a value that spells them; two comments in one
# block; a container that ends inside another; and the parser's own trouble with a line of white space.
for value, reviewer in (("x*\x0by*", "x*\x0by*"), ("x*\x0cy*", "x*\x0cy*"), ("x*\u2029y*", "x*"), ("x*\u2029y*", "x\x03"), ("x*\u2028y*", "x\x03"), ("x*\u0085y*", "x\x03\u0085y\x03"), ("x*\u00a0y*", "x*\u00a0y*"),
                        ("\x0b*y*", "\x0b\x03y\x03"), ("x _a\x0b_b_", "x _a\x0b\x03b\x03"), ("x _a\x0c_b_", "x _a\x0c\x03b\x03"), ("x *e*", "x \x03e\x03"), ("x *e*", "x e\x03"), ("x *e*", "x \x03e"),
                        ("x [e](u)", "x \x03e\x03"), ("x [e](u)", "x e\x03"), ("x [e](u)", "x \x03e"), ("x ![e](u)", "x \x03"), ("x ![e](u)", "x"), ("x `c`", "x \x03"), ("x `c`", "x"), ("x `c` y", "x \x03 y"),
                        ("x `c` y", "x   y"), ("x <http://u>", "x \x03http://u\x03"), ("x **b**", "x \x01b\x02"), ("x ***b***", "x \x03\x01b\x02\x03"), ("x [](u)", "x \x03\x03"), ("x [*e*](u)", "x \x03\x03e\x03\x03")):
    rt_validate(f"## Review\n\n**Verdict:** READY\n**Reviewer:** {value}\n**Iteration:** 1\n", rt_expected(reviewer=reviewer))
    rt_validate(f"**Iteration:** 1\n**Verdict:** NOT-READY\n**Reviewer:** {value}\n", rt_expected("NOT-READY", reviewer, standalone=True))
for body in (f"{RT_FIELDS}\n<div><!-- <h1> --> x <!-- <h2> --></div>\n", f"{RT_FIELDS}\n<!-- <h1> --><!-- <h2> --><h3>\n", f"{RT_FIELDS}\n<div><!-- a --><h1><!-- b --></div>\n",
             f"> - item\n>\n> **Verdict:** NOT-READY\n\n{RT_FIELDS}", f"- a\n  - b\n\n  **Verdict:** NOT-READY\n\n{RT_FIELDS}", f"> > a\n>\n> **Reviewer:** x\n\n{RT_FIELDS}", f"- > a\n\n  **Iteration:** 2\n\n{RT_FIELDS}",
             f"1. a\n   - b\n     > c\n\n     **Verdict:** NOT-READY\n\n   **Verdict:** NOT-READY\n\n{RT_FIELDS}", f"{RT_FIELDS}\n- [a]: b\n      \n", f"{RT_FIELDS}\n> - [a]: /u\n\t\n",
             f"{RT_FIELDS}\n- item\n  - [ref]: https://example.com\n        \n- next\n", f"- [a]: b\n      \n{RT_FIELDS}", f"**Verdict:** READY `c`\n{RT_REST}", f"**Verdict:** READY\n**Reviewer:** {RT_REVIEWER} `c`\n**Iteration:** 1\n",
             f"**Verdict:** READY\n**Reviewer:** {RT_REVIEWER}\n**Iteration:** 1 ` `\n", f"**Verdict:** READY ![i](u)\n{RT_REST}"):
    rt_validate(f"## Review\n\n{body}")
    rt_validate(body, rt_expected(standalone=True))
# Struck text that runs from one line into another, around a field, into its label and out of its value.
for body in (f"**Verdict:** READY\n~a\n**Reviewer:** {RT_REVIEWER}\nb~\n**Iteration:** 1\n", f"~a\n**Reviewer:~ x** y\n{RT_FIELDS}", f"**Verdict:** READY ~a\n**Reviewer:** {RT_REVIEWER}\n**Iteration:** 1~ b\n",
             f"**Verdict:** READY\n~a\n**Reviewer:** {RT_REVIEWER}~\n**Iteration:** 1\n", f"~a **b~\n{RT_FIELDS}", f"~~a *b~~\n{RT_FIELDS}c*\n", f"*a ~~b*\n{RT_FIELDS}c~~\n", f"~a\n{RT_FIELDS}~b\n",
             f"a~\n{RT_FIELDS}b~\n", f"~~a\n\n{RT_FIELDS}\nb~~\n", f"~~a\n{RT_FIELDS}b~~\n", f"~a __b~\n__Verdict:__ READY\n{RT_REST}", f"**Verdict:** READY\n~a **b~ c\n**Reviewer:** {RT_REVIEWER}\n**Iteration:** 1\n",
             f"**Verdict:** READY\n**a ~b** c\n**Reviewer:** {RT_REVIEWER}~\n**Iteration:** 1\n", f"~**Verdict:** READY~\n{RT_FIELDS}", f"{RT_FIELDS}~~~\n**Verdict:** NOT-READY\n~~~\n", f"{RT_FIELDS}~~~ a ~~~\n",
             f"{RT_FIELDS}~~\n## Next\n~~\n", f"~\n{RT_FIELDS}~\n", f"### ~Review~\n\n{RT_FIELDS}", f"### Review~\n\n{RT_FIELDS}", f"### ~~Review~~ ~\n\n{RT_FIELDS}", f"### Review\n\n~x~\n\n{RT_FIELDS}"):
    rt_validate(f"## Review\n\n{body}")
    rt_validate(body, rt_expected(standalone=True))
    rt_demote(body)
RT_STRUCK = ["~", "~", "~~", "~~", "~~~", "**", "**", "*", "_", "Reviewer:", "Reviewer:", "x", "x", "a", " ", " ", " ", ".", "\\", "`", "\n", "\n", "(", ")", "[", "](u)", "<b>", "\x0b", "\u00a0", "\u2028", "é", "-", "!"]
for _ in range(150 * scale):
    struck = "".join(rt.choice(RT_STRUCK) for _ in range(rt.randint(3, 16)))
    place = rt.choice(["**Verdict:** READY\n{s}\n**Reviewer:** x\n**Iteration:** 1\n", "**Verdict:** READY\n**Reviewer:** x\n**Iteration:** 1\n{s}\n", "{s}\n**Verdict:** READY\n**Reviewer:** x\n**Iteration:** 1\n",
                       "**Verdict:** READY\n**Reviewer:** {s}\n**Iteration:** 1\n", "**Verdict:** READY\n**Reviewer:** x {s}\n**Reviewer:** x\n**Iteration:** 1\n", "**Verdict:** READY\n{s} **Reviewer:** x\n**Iteration:** 1\n"])
    rt_validate(rt.choice(["## Review\n\n", ""]) + place.format(s=struck), rt_expected(reviewer=rt.choice(["x", "x", struck.strip(" ")]), standalone=True))

# --- The findings a review states (slice 2e-iii-b of M5) ---
# `readFindingsTable` and what it reads with: the engine's report of two tables, the six-column table before it, the
# rows' cells, a finding's status and fingerprint, the finding that stands in for a table that cannot be read, and
# the bytes a record is written as (`serializeReviewRecord`).

rf = random.Random(seed * 7919 + 36)


def rf_add(op, **given):
    add("review_findings", op=op, **given)


RF_ROWS = ["| a | b | c |", "a | b | c", "| a | b | c", "a | b | c |", "|a|b|c|", "  | a |  b  | c |  ", "\t| a | b |\t", "| a \\| b | c |", "| a \\\\| b | c |", "| a \\\\\\| b |", "| a | b \\", "| a | b \\|", "| a | b \\\\",
           "|", "||", "|||", "", " ", "a", "| |", "|  |  |", "\\|", "\\", "\\\\", "| \\a | \\n |", "| `a|b` | c |", "| `a\\|b` | c |", "|  a  | ﻿b﻿ |  c  |", " | a | b | ", "| a\tb | c |",
           "| é | 😀 |   |", "| a | b |\r", "| a | b | \n", "x | | y", "| R-01 | Major | a.md > X | It is wrong | Fix it | New |", "|---|---|", "| :--- | ---: | :---: |", "| a || b |", "| \\\\ | \\| | \\ |",
           "| a |b\\", "|\\|", "| a | b |  |", "| a | b | |"]
for line in RF_ROWS:
    rf_add("row", line=line)
for _ in range(60 * scale):
    rf_add("row", line="".join(rf.choice(["|", "|", " ", " ", "\\", "a", "b", "é", "\t", " ", "-", ":", "`", "|"]) for _ in range(rf.randint(0, 14))))
for value in ("New", "Unresolved", "Resolved", "Accepted risk", "new", "NEW", "New ", " New", "Accepted Risk", "Accepted", "Rejected", "Rejected:", "Rejected: ", "Rejected: x", "Rejected:  x", "Rejected: \tx", "Rejected:x",
              "Rejected: x\ny", "Rejected: \nx", "Rejected: x ", "rejected: x", "Rejected:  x", "Rejected:  ", "Rejected: .", "Fixed", "Open", "Still applies", "", " ", "Rejected: Rejected: ", "Resolved.", "Unresolved\n",
              "Rejected: not a defect, the plan says so"):
    rf_add("status", value=value)
for said in (("R-01", "a.md > X", "It is wrong", "Fix it"), ("", "", "", ""), ("R-01", "a \"q\" b", "back\\slash", "tab\there"), ("R-02", "é😀", "line\nbreak", "  "), ("R-00", "x > review findings table", "\x00\x01\x1f\x7f", "<>&'"),
             ("R-10", "a.md", "It is wrong", "Fix it"), ("R-01", "a.md > X", "It is wrong", "Fix it "), ("r-01", "A.MD > X", "it is wrong", "fix it"), ("R-01", "", "It is wrong", "Fix it"), ("R-01", "😀", "é", "é")):
    rf_add("fingerprint", id=said[0], location=said[1], finding=said[2], requiredAction=said[3])

RF_SIX_HEAD = "| ID | Severity | Location | Finding | Required action | Status |"
RF_SIX_RULE = "|---|---|---|---|---|---|"
RF_SIX_ROW = "| R-01 | Major | a.md > Design | It is wrong | Fix it | New |"
RF_SIX = f"### Findings\n\n{RF_SIX_HEAD}\n{RF_SIX_RULE}\n{RF_SIX_ROW}\n| R-02 | Minor | b.md | It is unclear | Say which | Unresolved |\n"
RF_PRIOR_HEAD = "| ID | Now | Severity | Note |"
RF_NEW_HEAD = "| Severity | Location | Finding | Required action |"
RF_REPORT = (f"### Findings\n\n**Prior findings**\n\n{RF_PRIOR_HEAD}\n|---|---|---|---|\n| R-01 | Fixed | Major | Now right |\n| R-02 | Still applies | Minor | Still unclear |\n\n"
             f"**New findings**\n\n{RF_NEW_HEAD}\n|---|---|---|---|\n| Major | c.md > API | It leaks | Close it |\n")
RF_TOP = "**Verdict:** NOT-READY\n**Reviewer:** the-reviewer\n**Iteration:** 2\n\n"


def rf_review(text, artifact="design/architecture.md", unit=None, verdicts=("READY", "NOT-READY", None)):
    rf_add("section", text=text)
    rf_add("report", text=text)
    rf_add("parse", text=text, artifact=artifact, unit=unit)
    for verdict in verdicts:
        rf_add("read", text=text, artifact=artifact, verdict=verdict, unit=unit)


# The section: where it starts, where it ends, and the verdict line beside it.
for heading in ("### Findings", "### Findings ", "### Findings\t", "### Findings \t ", "###Findings", "### findings", "### FINDINGS", "#### Findings", "## Findings", " ### Findings", "   ### Findings", "### Findings ###",
                "### Findings:", "### Findings ", "### Findings ", "### Findings\r", "###  Findings", "### Findings and more", "> ### Findings", "- ### Findings", "```\n### Findings\n```", "<!-- ### Findings -->",
                "<!--\n### Findings\n-->", "Findings\n--------", "### Findings\n### Findings"):
    for body in (f"\n{RF_SIX_HEAD}\n{RF_SIX_RULE}\n{RF_SIX_ROW}\n", f"\n**New findings**\n\n{RF_NEW_HEAD}\n|---|---|---|---|\n| Major | c.md | It leaks | Close it |\n"):
        rf_review(f"{RF_TOP}{heading}\n{body}", verdicts=("NOT-READY",))
for after in ("### Notes\n", "###\n", "### \n", "###Notes\n", "## Notes\n", "#### Notes\n", "# Notes\n", " ### Notes\n", "### Findings\n", "> ### Notes\n", "```\n### Notes\n```\n", "Notes\n-----\n", "---\n", "\n\n", "prose\n",
              "<!-- ### Notes -->\n"):
    more = "| R-03 | Major | c.md | Late | Fix it | New |\n"
    rf_review(f"{RF_TOP}{RF_SIX}{after}{more}", verdicts=("NOT-READY",))
    rf_review(f"{RF_TOP}{RF_REPORT}{after}| Minor | d.md | Late | Fix it |\n", verdicts=("NOT-READY",))
for verdict in ("**Verdict:** READY", "**Verdict:** NOT-READY", "**Verdict:**READY", "**Verdict:**  READY  ", "**Verdict:**\tREADY\t", "**Verdict:**\nREADY", "**Verdict:** READY\n\n**Verdict:** NOT-READY",
                "**Verdict:** NOT-READY\n**Verdict:** READY", "**Verdict:** ready", "**Verdict:** READY.", "**Verdict:** NOT READY", "**Verdict:** NOTREADY", " **Verdict:** READY", "**verdict:** READY", "__Verdict:__ READY",
                "**Verdict**: READY", "Verdict: READY", "**Verdict:** READY\r", "**Verdict:** READY ", "**Verdict:** READY \n\n\n", "> **Verdict:** READY", "```\n**Verdict:** NOT-READY\n```", "<!-- **Verdict:** READY -->",
                "<!--\n**Verdict:** READY\n-->", "**Verdict:** NOT-READY-ish", "x **Verdict:** READY", "**Verdict:** *READY*", ""):
    rf_add("section", text=f"{verdict}\n\n{RF_SIX}")
    rf_add("section", text=f"intro\n{verdict}")
    rf_add("parse", text=f"{verdict}\n\n{RF_SIX}", artifact="a.md", unit=None)
for text in ("", "\n", "### Findings", "### Findings\n", "### Findings\n\n", "no heading\n" + RF_SIX_HEAD + "\n" + RF_SIX_RULE + "\n" + RF_SIX_ROW + "\n", RF_SIX.replace("\n", "\r\n"), RF_REPORT.replace("\n", "\r\n"), RF_SIX.replace("\n", "\r"),
             RF_REPORT.replace("\n", "\r"), "﻿" + RF_SIX, "﻿" + RF_REPORT, RF_SIX + RF_REPORT, RF_REPORT + RF_SIX, RF_SIX + "\n" + RF_REPORT.replace("### Findings\n", ""), RF_REPORT + "\n" + RF_SIX.replace("### Findings\n", "")):
    rf_review(text)
    rf_review(text, unit="orders")
    rf_review(text, artifact="a b|c.md", unit="")

# The six-column table: its header, its rows, and what a row may not be.
RF_SIX_HEADS = [RF_SIX_HEAD, "| ID | Severity | Location | Finding | Required action | Status", "ID | Severity | Location | Finding | Required action | Status", "| Status | Required action | Finding | Location | Severity | ID |",
                "| ID | Severity | Location | Finding | Required action | Status | Note |", "| # | ID | Severity | Location | Finding | Required action | Status |", "| ID | Severity | Location | Finding | Required action |",
                "| ID | Severity | Location | Finding | Status |", "| Severity | Location | Finding | Required action | Status |", "| id | severity | location | finding | required action | status |",
                "| ID | Severity | Location | Finding | Required Action | Status |", "| ID | Severity | Location | Finding | Action | State |", "| ID | ID | Severity | Location | Finding | Required action | Status |",
                "| ID | Severity | Location | Finding | Required action | Status | Status |", "| **ID** | Severity | Location | Finding | Required action | Status |", "| ID | Severity | Location | Finding | Required\\|action | Status |",
                "|ID|Severity|Location|Finding|Required action|Status|", "|  ID  | Severity |\tLocation\t| Finding | Required action | Status |", "| |", "|", "| ID |", "| Status | ID | Severity | Location | Finding | Required action |"]
RF_SIX_ROWS = [RF_SIX_ROW, "| R-1 | Major | a.md | It is wrong | Fix it | New |", "| R-001 | major | a.md | It is wrong | Fix it | Resolved |", "| R-01 | Major | a.md | It is wrong | Fix it | Accepted risk |",
               "| R-01 | Major | a.md | It is wrong | Fix it | Rejected: not a defect |", "| R-01 | Major | a.md | It is wrong | Fix it | Rejected: |", "| R-01 | Major | a.md | It is wrong | Fix it | Fixed |",
               "| R-01 | Major | a.md | It is wrong | Fix it | Open |", "| R-01 | Major | a.md | It is wrong | Fix it | new |", "| R-01 | Major | a.md | It is wrong | Fix it |  |", "| R-01 | Major | a.md | It is wrong | Fix it |",
               "| R-01 | Major | a.md | It is wrong | New |", "| R-01 | Major | a.md | It is wrong | Rejected: no |", "| R-01 | Major | a.md | It is wrong |", "| R-01 |", "| | Major | a.md | It is wrong | New |", "|",
               "| R-01 | Major | a.md | It is wrong | Fix it | New | extra |", "| R-01 | Major | a.md | It is | wrong | Fix it | New | extra |", "| R-01 | Major | a.md \\| b.md | It is `a\\|b` | Fix it | New |",
               "| r-01 | Major | a.md | It is wrong | Fix it | New |", "| F-01 | Major | a.md | It is wrong | Fix it | New |", "| R- | Major | a.md | It is wrong | Fix it | New |", "| R-01a | Major | a.md | It is wrong | Fix it | New |",
               "| 1 | Major | a.md | It is wrong | Fix it | New |", "|  | Major | a.md | It is wrong | Fix it | New |", "| R-01 |  |  |  |  | New |", "| R-01 | Major | a.md | It is \"quoted\" \\\\ | Fix it | Unresolved |",
               "R-01 | Major | a.md | It is wrong | Fix it | New", "| R-01 | Major | a.md | It is wrong | Fix it | New", "  | R-02 | Minor | b.md | Indented | Fix it | New |  ", "| R-01 | Major | a.md | é😀 |   | New |",
               "| R-01 | Major | a.md | It is wrong | Fix it | New \\", "| R-02 | Minor | b.md | Second | Do it | Unresolved |", "| R-01 | Major | a.md | Twice | Fix it | New |", "|||||||", "| | | | | | |", "| - | - | - | - | - | - |"]
for head in RF_SIX_HEADS:
    for rows in (RF_SIX_ROW + "\n", "", "| R-01 | Major | a.md | It is wrong | Fix it |\n", "| New | Fix it | It is wrong | a.md | Major | R-01 |\n", "| R-01 | Major | a.md | It is wrong | Fix it | New | note |\n",
                 "| 1 | R-01 | Major | a.md | It is wrong | Fix it | New |\n", "| R-01 | R-02 | Major | a.md | It is wrong | Fix it | New |\n", "| R-01 | Major | a.md | It is wrong | Fix it | New | Resolved |\n"):
        rf_review(f"{RF_TOP}### Findings\n\n{head}\n{RF_SIX_RULE}\n{rows}", verdicts=("NOT-READY", "READY"))
for row in RF_SIX_ROWS:
    rf_review(f"{RF_TOP}### Findings\n\n{RF_SIX_HEAD}\n{RF_SIX_RULE}\n{row}\n", verdicts=("NOT-READY",))
    rf_review(f"### Findings\n{RF_SIX_HEAD}\n{RF_SIX_RULE}\n{RF_SIX_ROW}\n{row}\n", unit="orders", verdicts=("READY",))
for body in (f"{RF_SIX_HEAD}\n", f"{RF_SIX_HEAD}\n{RF_SIX_RULE}\n", f"{RF_SIX_HEAD}\n{RF_SIX_ROW}\n", f"{RF_SIX_HEAD}\nnot a rule\n{RF_SIX_ROW}\n", f"{RF_SIX_HEAD}\n\n{RF_SIX_RULE}\n\n{RF_SIX_ROW}\n", "No findings.\n", "",
             f"prose\n{RF_SIX_HEAD}\nmore prose\n{RF_SIX_RULE}\n- a list\n{RF_SIX_ROW}\n> | R-09 | Major | q.md | Quoted | Fix it | New |\n", f"```\n{RF_SIX_HEAD}\n{RF_SIX_RULE}\n{RF_SIX_ROW}\n```\n",
             f"<!--\n{RF_SIX_HEAD}\n{RF_SIX_RULE}\n{RF_SIX_ROW}\n-->\n", f"{RF_SIX_HEAD}\n{RF_SIX_RULE}\n{RF_SIX_ROW}\n\n| a | b |\n|---|---|\n| c | d |\n", f"| a | b |\n|---|---|\n{RF_SIX_HEAD}\n{RF_SIX_RULE}\n{RF_SIX_ROW}\n",
             f"    {RF_SIX_HEAD}\n    {RF_SIX_RULE}\n    {RF_SIX_ROW}\n", f"{RF_SIX_HEAD}\n{RF_SIX_RULE}\n|\n", f"{RF_SIX_HEAD}\n{RF_SIX_RULE}\n| |\n", f" {RF_SIX_HEAD}\n {RF_SIX_RULE}\n {RF_SIX_ROW}\n"):
    rf_review(f"{RF_TOP}### Findings\n\n{body}")

# The report: its two headings, each table's header and rule, and what a row may not be.
RF_PRIOR_HEADS = [RF_PRIOR_HEAD, "| Now | ID | Note | Severity |", "| ID | Now | Severity |", "| ID | Now | Severity | Note | Extra |", "| ID | ID | Now | Severity | Note |", "| id | now | severity | note |", "ID | Now | Severity | Note",
                  "| ID | Now | Severity | Note | Now |", "| ID | Status | Severity | Note |", "| |", "|", "| ID | Now | Severity | Note | ID |"]
RF_PRIOR_RULES = ["|---|---|---|---|", "| --- | --- | --- | --- |", "|:---|---:|:---:|-----|", "|--|---|---|---|", "|---|---|---|", "|---|---|---|---|---|", "| - | - | - | - |", "|---|---|---| |", "| ID | Now | Severity | Note |", "|:-:|---|---|---|",
                  "|---|---|---|---|---|---|", "---|---|---|---"]
RF_PRIOR_ROWS = ["| R-01 | Fixed | Major | Now right |", "| R-01 | fixed | Major | |", "| R-02 | RESOLVED | Minor | ok |", "| R-03 | Still applies | Major | no |", "| R-03 | still applies | Major | no |", "| R-04 | Open | Major | no |",
                 "| R-05 | Unresolved | Major | no |", "| R-06 | still-applies | Major | no |", "| R-06 | Still  applies | Major | no |", "| R-07 |  | Major | no |", "| R-07 | New | Major | no |", "| R-07 | Accepted risk | Major | no |",
                 "| R-1 | Fixed | Major | short id |", "| r-01 | Fixed | Major | case |", "| 01 | Fixed | Major | bare |", "|  | Fixed | Major | none |", "| R-01 | Fixed |", "| R-01 |", "| R-01 | Fixed | Major | a | b |",
                 "| R-01 | Fixed | Major | a \\| b |", "| | | | |", "|", "||||", "| R-08 | Fixed | | |", "| R-09 | Fixed | Major | `a|b` |", "R-10 | Fixed | Major | no bars", "| R-11 | Fixed | Major | nbsp |", "| R-12 | Bad | Major | x |"]
RF_NEW_HEADS = [RF_NEW_HEAD, "| ID | Severity | Location | Finding | Required action |", "| Severity | Location | Finding | Required action | ID |", "| Location | Severity | Required action | Finding |", "| Severity | Location | Finding |",
                "| Severity | Location | Finding | Required action | Status |", "| ID | ID | Severity | Location | Finding | Required action |", "| severity | location | finding | required action |",
                "| Severity | Location | Finding | Required Action |", "| Severity | Severity | Location | Finding | Required action |", "Severity | Location | Finding | Required action", "| |"]
RF_NEW_ROWS = ["| Major | c.md > API | It leaks | Close it |", "| Minor | d.md | It is slow | Measure it |", "| Major | c.md | It leaks |", "| Major | c.md |", "| Major |", "| - | - | - | - |", "| Major | c.md | - | Close it |",
               "| Major | c.md | It leaks | -- |", "| Major | n/a | It leaks | Close it |", "| Major | c.md | NA | Close it |", "| N/A | c.md | It leaks | Close it |", "| Major | c.md | none | Close it |", "| Major | c.md | None. | Close it |",
               "| Major | c.md | No findings | Close it |", "| Major | c.md | no findings | Close it |", "| No findings | | | |", "| Major | c.md | It leaks | Close it | extra |", "| Major | c.md \\| d.md | It `a\\|b` leaks | Close it |",
               "| | | | |", "|", "| Major | c.md | nan | Close it |", "| Major | c.md | It leaks | n/a/b |", "| Major |  | It leaks | Close it |", "| Major | c.md | It leaks | Close it | |", "| Critical | é.md | 😀 |  x  |",
               "Major | c.md | It leaks | Close it", "| Major | c.md | -x | Close it |", "| Major | c.md | --- | Close it |"]
RF_NEW_ID_ROWS = ["| R-07 | Major | c.md | It leaks | Close it |", "| | Major | c.md | It leaks | Close it |", "| anything | Major | c.md | It leaks | Close it |", "| - | Major | c.md | It leaks | Close it |",
                  "| Major | c.md | It leaks | Close it |", "| R-07 | Major | c.md | It leaks | Close it | extra |"]


def rf_report(prior, new):
    return f"{RF_TOP}### Findings\n\n{prior}{new}"


RF_PRIOR_OK = f"**Prior findings**\n\n{RF_PRIOR_HEAD}\n|---|---|---|---|\n| R-01 | Fixed | Major | Now right |\n\n"
RF_NEW_OK = f"**New findings**\n\n{RF_NEW_HEAD}\n|---|---|---|---|\n| Major | c.md > API | It leaks | Close it |\n"
for head in RF_PRIOR_HEADS:
    rf_review(rf_report(f"**Prior findings**\n\n{head}\n|---|---|---|---|\n| R-01 | Fixed | Major | Now right |\n\n", RF_NEW_OK), verdicts=("NOT-READY",))
    rf_review(rf_report(f"**Prior findings**\n\n{head}\n|---|---|---|---|---|\n| R-01 | R-02 | Fixed | Major | Now right |\n\n", RF_NEW_OK), verdicts=("NOT-READY",))
for rule in RF_PRIOR_RULES:
    rf_review(rf_report(f"**Prior findings**\n\n{RF_PRIOR_HEAD}\n{rule}\n| R-01 | Fixed | Major | Now right |\n\n", RF_NEW_OK), verdicts=("NOT-READY",))
    rf_review(rf_report(RF_PRIOR_OK, f"**New findings**\n\n{RF_NEW_HEAD}\n{rule}\n| Major | c.md | It leaks | Close it |\n"), verdicts=("NOT-READY",))
for row in RF_PRIOR_ROWS:
    rf_review(rf_report(f"**Prior findings**\n\n{RF_PRIOR_HEAD}\n|---|---|---|---|\n{row}\n\n", RF_NEW_OK), verdicts=("NOT-READY",))
    rf_review(rf_report(f"**Prior findings**\n\n{RF_PRIOR_HEAD}\n|---|---|---|---|\n| R-01 | Fixed | Major | Now right |\n{row}\n| R-99 | Open | Minor | after |\n\n", RF_NEW_OK), verdicts=("READY",))
for head in RF_NEW_HEADS:
    rf_review(rf_report(RF_PRIOR_OK, f"**New findings**\n\n{head}\n|---|---|---|---|\n| Major | c.md | It leaks | Close it |\n"), verdicts=("NOT-READY",))
    rf_review(rf_report(RF_PRIOR_OK, f"**New findings**\n\n{head}\n|---|---|---|---|---|\n| R-07 | Major | c.md | It leaks | Close it |\n"), verdicts=("NOT-READY",))
    rf_review(rf_report("", f"**New findings**\n\n{head}\n|---|---|---|---|---|---|\n| R-07 | R-08 | Major | c.md | It leaks | Close it |\n"), verdicts=("NOT-READY",))
for row in RF_NEW_ROWS:
    rf_review(rf_report(RF_PRIOR_OK, f"**New findings**\n\n{RF_NEW_HEAD}\n|---|---|---|---|\n{row}\n"), verdicts=("NOT-READY",))
    rf_review(rf_report("", f"**New findings**\n\n{RF_NEW_HEAD}\n|---|---|---|---|\n| Minor | a.md | First | Do it |\n{row}\n| Minor | z.md | After | Do it |\n"), unit="orders", verdicts=("READY",))
for row in RF_NEW_ID_ROWS:
    rf_review(rf_report(RF_PRIOR_OK, f"**New findings**\n\n| ID | Severity | Location | Finding | Required action |\n|---|---|---|---|---|\n{row}\n"), verdicts=("NOT-READY",))
    rf_review(rf_report(RF_PRIOR_OK, f"**New findings**\n\n| Severity | Location | Finding | Required action | ID |\n|---|---|---|---|---|\n{row}\n"), verdicts=("NOT-READY",))
RF_EMPTY_PRIOR = f"**Prior findings**\n\n{RF_PRIOR_HEAD}\n|---|---|---|---|\n\n"
RF_EMPTY_NEW = f"**New findings**\n\n{RF_NEW_HEAD}\n|---|---|---|---|\n"
for prior, new in ((RF_PRIOR_OK, RF_NEW_OK), (RF_EMPTY_PRIOR, RF_EMPTY_NEW), (RF_PRIOR_OK, RF_EMPTY_NEW), (RF_EMPTY_PRIOR, RF_NEW_OK), ("", RF_NEW_OK), ("", RF_EMPTY_NEW), (RF_PRIOR_OK, ""), (RF_EMPTY_PRIOR, ""), ("", ""),
                   (RF_NEW_OK, RF_PRIOR_OK), (RF_PRIOR_OK + RF_PRIOR_OK, RF_NEW_OK), (RF_PRIOR_OK, RF_NEW_OK + RF_NEW_OK), (RF_PRIOR_OK.replace("**Prior findings**", "**PRIOR FINDINGS**"), RF_NEW_OK.replace("**New findings**", "  **new findings**  ")),
                   (RF_PRIOR_OK.replace("**Prior findings**", "Prior findings"), RF_NEW_OK), (RF_PRIOR_OK, RF_NEW_OK.replace("**New findings**", "__New findings__")), (RF_PRIOR_OK.replace("**Prior findings**", "**Prior findings:**"), RF_NEW_OK),
                   (RF_PRIOR_OK.replace("**Prior findings**", "#### Prior findings"), RF_NEW_OK.replace("**New findings**", "#### New findings")), (RF_PRIOR_OK.replace("**Prior findings**\n\n", "**Prior findings**\n"), RF_NEW_OK.replace("**New findings**\n\n", "**New findings**\n\n\n\n")),
                   (RF_PRIOR_OK.replace("**Prior findings**\n\n", "**Prior findings**\nNone were carried.\n\n"), RF_NEW_OK), (RF_PRIOR_OK, "**New findings**\n\nNothing new.\n"), (RF_PRIOR_OK, "**New findings**\n"), (RF_PRIOR_OK, "**New findings**"),
                   (RF_PRIOR_OK, f"**New findings**\n\n{RF_NEW_HEAD}\n"), (RF_PRIOR_OK, f"**New findings**\n\n{RF_NEW_HEAD}"), ("**Prior findings**\n\n", RF_NEW_OK), (f"**Prior findings**\n\n{RF_PRIOR_HEAD}\n\n", RF_NEW_OK),
                   (f"<!-- **Prior findings** -->\n\n{RF_PRIOR_HEAD}\n|---|---|---|---|\n| R-01 | Fixed | Major | Now right |\n\n", RF_NEW_OK), (RF_PRIOR_OK, f"<!--\n{RF_NEW_OK}-->\n"), (f"```\n{RF_PRIOR_OK}```\n\n", RF_NEW_OK),
                   (RF_PRIOR_OK, f"```\n{RF_NEW_OK}```\n"), (RF_PRIOR_OK, RF_NEW_OK + "<!-- | Minor | hidden.md | Hidden | Do it | -->\n"), (RF_PRIOR_OK, RF_NEW_OK + "\n| Minor | late.md | After a blank line | Do it |\n"),
                   (RF_PRIOR_OK, RF_NEW_OK + "prose\n| Minor | late.md | After prose | Do it |\n"), (RF_PRIOR_OK + "prose between\n\n", RF_NEW_OK), (f"> {RF_PRIOR_OK}".replace("\n", "\n> "), RF_NEW_OK),
                   (RF_PRIOR_OK, RF_NEW_OK.replace("\n", "\n  ")), (RF_PRIOR_OK.replace("| R-01 |", "| R-01 <!-- c --> |"), RF_NEW_OK.replace("It leaks", "It <!-- really --> leaks"))):
    rf_review(rf_report(prior, new))
    rf_review(rf_report(prior, new), unit="orders", verdicts=("NOT-READY",))

# What a sweep of mutants asked for: the same heading twice with a table of its own under each, and an id that
# only starts like one.
RF_PRIOR_OTHER = f"**Prior findings**\n\n{RF_PRIOR_HEAD}\n|---|---|---|---|\n| R-05 | Still applies | Minor | The second table |\n\n"
RF_NEW_OTHER = f"**New findings**\n\n{RF_NEW_HEAD}\n|---|---|---|---|\n| Minor | z.md | The second table | Do it |\n"
for prior, new in ((RF_PRIOR_OK + RF_PRIOR_OTHER, RF_NEW_OK), (RF_PRIOR_OTHER + RF_PRIOR_OK, RF_NEW_OK), (RF_PRIOR_OK, RF_NEW_OK + "\n" + RF_NEW_OTHER), (RF_PRIOR_OK, RF_NEW_OTHER + "\n" + RF_NEW_OK),
                   (RF_PRIOR_OK + "**Prior findings**\n\nno table here\n\n", RF_NEW_OK), ("**Prior findings**\n\nno table here\n\n" + RF_PRIOR_OK, RF_NEW_OK), (RF_PRIOR_OK, RF_NEW_OK + "\n**New findings**\n"),
                   (RF_PRIOR_OK, "**New findings**\n\nnone\n\n" + RF_NEW_OK)):
    rf_review(rf_report(prior, new), verdicts=("NOT-READY",))
for row in ("| R-01a | Fixed | Major | x |", "| R-1 2 | Fixed | Major | x |", "| R-01. | Still applies | Major | x |", "| R-01-02 | Fixed | Major | x |", "| xR-01 | Fixed | Major | x |"):
    rf_review(rf_report(f"**Prior findings**\n\n{RF_PRIOR_HEAD}\n|---|---|---|---|\n{row}\n\n", RF_NEW_OK), verdicts=("NOT-READY",))
# The finding that stands in for a table that cannot be read.
for reason in ("a.md: findings table header declares ID | Severity. Expected columns: ID | Severity | Location | Finding | Required action | Status. Missing: Location, Finding, Required action, Status", "plain reason", "",
               "a|b", "a | b", "a  |  b", "a\t|\nb", "|", " | ", "||", "a |", "| a", "a \\| b", "a | b", "the findings report could not be read: the New findings heading (**New findings**) is missing. Write the whole review again"):
    for artifact, unit in (("design/architecture.md", None), ("a b.md", "orders"), ("", "")):
        rf_add("unreadable", artifact=artifact, reason=reason, unit=unit, id="R-00", location=f"{artifact} > review findings table")
for found, location in (("R-00", "a.md > review findings table"), ("R-00", "review findings table"), ("R-00", " > review findings table"), ("R-00", "a.md > review findings table "), ("R-00", "a.md >review findings table"),
                        ("R-01", "a.md > review findings table"), ("R-0", "a.md > review findings table"), ("r-00", "a.md > review findings table"), ("R-00", "a.md > Review findings table"), ("R-00", ""), ("", "")):
    rf_add("unreadable", artifact="a.md", reason="x", unit=None, id=found, location=location)

# The bytes a record is written as.
RF_FINDING = {"id": "R-01", "severity": "Major", "location": "a.md > X", "finding": "It is wrong", "required_action": "Fix it", "status": "New"}
RF_RECORD = {"version": 1, "stage": "application-design", "unit": None, "workflow": None, "attempt": "0123456789abcdef", "iteration": 1, "reviewer": "the-reviewer", "verdict": "NOT-READY",
             "request_id": "review:" + "0123456789abcdef" * 2, "request_challenge": None, "artifact_fingerprint": "sha256:" + "ab" * 32, "source_fingerprint": None, "unit_source_fingerprint": None,
             "findings": [RF_FINDING], "body": "**Verdict:** NOT-READY\n\n### Findings\n", "recorded_at": "2026-11-18T21:08:00.000Z"}
RF_DERIVED = [("decided_at_severity", "Major"), ("reviewer_note", "Still there"), ("not_rechecked", True), ("resolved_by_reviewer", False), ("resolved_in_review", True), ("earlier_decision", "Rejected: not a defect"),
              ("reopened_reason", "Severity rose"), ("related_finding_id", "R-02"), ("introduced_in_review", False)]


def rf_record(**given):
    record = dict(RF_RECORD)
    record.update(given)
    keys = list(record)
    rf.shuffle(keys)
    rf_add("serialize", record={key: record[key] for key in keys})


rf_record()
for given in ({"unit": "orders"}, {"workflow": "feature"}, {"iteration": 2}, {"iteration": 10}, {"verdict": "READY", "findings": []}, {"request_id": None, "request_challenge": "review:" + "f" * 32}, {"source_fingerprint": "a" * 40},
              {"source_fingerprint": "unbindable", "unit_source_fingerprint": "sha256:" + "c" * 64}, {"findings": [RF_FINDING, dict(RF_FINDING, id="R-02", status="Rejected: no \"quotes\" \\ here")]},
              {"body": "line one\r\nline two\ttab \"q\" \\ é 😀   \x00\x1f\x7f"}, {"body": ""}, {"derived_findings": []}, {"derived_findings": [RF_FINDING]}, {"derived_findings": [dict(RF_FINDING, **dict(RF_DERIVED))]},
              {"derived_findings": [dict(RF_FINDING, **dict(reversed(RF_DERIVED)))]}, {"findings": [], "derived_findings": [dict(RF_FINDING, status="Accepted risk", earlier_decision="Accepted risk")]},
              {"findings": [{key: RF_FINDING[key] for key in reversed(list(RF_FINDING))}]}, {"recorded_at": "", "attempt": "", "stage": "s", "reviewer": ""}):
    rf_record(**given)
for _ in range(40 * scale):
    derived = []
    for index in range(rf.randint(0, 3)):
        finding = dict(RF_FINDING, id=f"R-{index + 1:02}", status=rf.choice(["New", "Unresolved", "Resolved", "Accepted risk", "Rejected: because"]))
        chosen = [pair for pair in RF_DERIVED if rf.random() < 0.4]
        rf.shuffle(chosen)
        finding.update(chosen)
        items = list(finding.items())
        rf.shuffle(items)
        derived.append(dict(items))
    given = {"iteration": rf.randint(1, 12), "unit": rf.choice([None, "orders"]), "workflow": rf.choice([None, "feature"]), "findings": [dict(RF_FINDING, id=f"R-{n + 1:02}") for n in range(rf.randint(0, 3))]}
    if rf.random() < 0.7:
        given["derived_findings"] = derived
    rf_record(**given)

# Reviews drawn from the pieces above: a report or a six-column table, with what gets in the way of either.
RF_NOISE = ["", "", "", "\n", "prose\n", "<!-- a comment -->\n", "```\n| in | code |\n```\n", "> | in | a quote |\n", "- | in | a list |\n", "| a | b |\n", "|\n", "   \n", "#### Deeper\n", "**Bold line**\n"]
for _ in range(120 * scale):
    kind = rf.random()
    parts = [rf.choice([RF_TOP, "**Verdict:** READY\n\n", "", "**Verdict:** NOT-READY\n"]), rf.choice(["### Findings\n", "### Findings\n\n", "### Findings \n", "### findings\n", ""])]
    if kind < 0.5:
        if rf.random() < 0.85:
            parts += [rf.choice(["**Prior findings**\n", "**Prior findings**\n\n", "**prior findings**\n\n"]), rf.choice(RF_NOISE[:6]), rf.choice(RF_PRIOR_HEADS[:4] + [RF_PRIOR_HEAD] * 8) + "\n", rf.choice(RF_PRIOR_RULES[:6] + ["|---|---|---|---|"] * 8) + "\n"]
            for _ in range(rf.randint(0, 3)):
                parts.append(rf.choice(RF_PRIOR_ROWS[:8] * 3 + RF_PRIOR_ROWS) + "\n")
            parts.append(rf.choice(["\n", "\n", ""]))
            parts.append(rf.choice(RF_NOISE))
        if rf.random() < 0.9:
            parts += [rf.choice(["**New findings**\n", "**New findings**\n\n", "**NEW FINDINGS**\n\n"]), rf.choice(RF_NOISE[:6]), rf.choice(RF_NEW_HEADS[:4] + [RF_NEW_HEAD] * 8) + "\n", rf.choice(RF_PRIOR_RULES[:6] + ["|---|---|---|---|"] * 8) + "\n"]
            for _ in range(rf.randint(0, 3)):
                parts.append(rf.choice(RF_NEW_ROWS[:2] * 8 + RF_NEW_ROWS) + "\n")
            parts.append(rf.choice(RF_NOISE))
    else:
        parts += [rf.choice(RF_NOISE[:6]), rf.choice(RF_SIX_HEADS[:6] + [RF_SIX_HEAD] * 10) + "\n", rf.choice([RF_SIX_RULE] * 6 + ["|---|", "not a rule", ""]) + "\n"]
        for _ in range(rf.randint(0, 4)):
            parts.append(rf.choice(RF_SIX_ROWS[:5] * 4 + RF_SIX_ROWS) + "\n")
            parts.append(rf.choice(RF_NOISE))
    parts.append(rf.choice(["", "", "### Notes\n\n| R-09 | Major | z.md | After | Fix it | New |\n", "## Notes\n", "\nprose\n"]))
    rf_review("".join(parts), artifact=rf.choice(["design/architecture.md", "a.md"]), unit=rf.choice([None, None, "orders"]), verdicts=(rf.choice(["READY", "NOT-READY", None]),))

# --- The list of findings the engine keeps (slice 2e-iii-c-i of M5) ---
# The functions over the list itself (`aidlc-review-brief.ts`): the next id, a severity word, a note, what a review
# says became of the findings it was shown (`applyPriorReport`), a whole review applied (`applyReviewBody`), a
# legacy record's list, and a person's decision (`applyDisposition`).

rl = random.Random(seed * 7919 + 37)
RL_ARTIFACT = "design/architecture.md"


def rl_add(op, **given):
    add("review_list", op=op, **given)


def rl_finding(found, status="New", severity="Major", **marks):
    finding = {"artifact": RL_ARTIFACT, "id": found, "severity": severity, "location": f"{RL_ARTIFACT} > Part {found}", "finding": f"Finding {found} is wrong", "requiredAction": f"Fix {found}", "status": status,
               "fingerprint": f"sha256:said-by-{found}"}
    finding.update(marks)
    return finding


RL_STATUSES = ["New", "New", "Unresolved", "Unresolved", "Resolved", "Accepted risk", "Rejected: not a defect"]
RL_SEVERITIES = ["Minor", "Major", "Critical", "major", "CRITICAL", " minor ", "Blocker", ""]
RL_MARKS = [("decidedAtSeverity", ["Minor", "Major", "Critical", "Blocker"]), ("reviewerNote", ["An earlier note", ""]), ("notRechecked", [True, False]), ("resolvedByReviewer", [True, True, False]), ("resolvedInReview", [True, False]),
            ("earlierDecision", ["Accepted risk", "Rejected: decided before"]), ("reopenedReason", ["It was not fixed"]), ("relatedFindingId", ["R-01", "R-02", "R-03", "R-04"]), ("introducedInReview", [True, False])]


def rl_drawn(index):
    marks = {key: rl.choice(values) for key, values in RL_MARKS if rl.random() < 0.22}
    if rl.random() < 0.12:
        marks["unit"] = "orders"
    if rl.random() < 0.08:
        marks["artifact"] = "other.md"
    found = f"R-{index:02}" if rl.random() < 0.93 else rl.choice(["R-01", "R-1", "R-007", "legacy-1", "R-00"])
    return rl_finding(found, rl.choice(RL_STATUSES), rl.choice(RL_SEVERITIES[:4] + ["Major"] * 3), **marks)


def rl_list(most=6):
    return [rl_drawn(index + 1) for index in range(rl.randint(0, most))]


for ids in ([], ["R-01"], ["R-09"], ["R-9"], ["R-99"], ["R-100"], ["R-0001"], ["R-0099"], ["R-02", "R-10", "R-03"], ["R-18446744073709551615"], ["R-99999999999999999999999999"], ["R-00000000000000000000000000000000000001"],
            ["R-9007199254740993", "R-9007199254740992"], ["x", "R-", "R-1a", "r-5", "R-05\n", " R-05", "R-0x5", "R--5", "R-٣"], ["R-00"], ["R-0"], ["R-000"], ["R-10", "R-9"], ["R-019", "R-20"], ["R-199", "R-0200"], ["R-999", "R-98"],
            ["R-01", "R-01"], ["R-5", "R-05", "R-005"]):
    rl_add("next_id", findings=[rl_finding(found) for found in ids])
for value in ("Minor", "Major", "Critical", "minor", "MAJOR", " critical ", "\tMinor\n", "Blocker", " blocker ", "", " ", "Critical.", "Ｍinor", "minor ", "﻿Major", "MaJoR", "Low", "High", "Major Minor", "İ"):
    rl_add("severity", value=value)
for parts in ([], [None], [""], ["a"], [" a ", None, "", "b"], ["  "], ["a; b", "c"], [None, None], ["a", "a"], [" a ", "\tb\n"], ["a", None, "c"], ["", "", "z"]):
    rl_add("note", parts=parts)

# What a review says became of the findings it was shown, one finding and one row at a time.
RL_HELD = [rl_finding("R-01"), rl_finding("R-02", "Unresolved"), rl_finding("R-03", "Resolved", resolvedByReviewer=True, resolvedInReview=True), rl_finding("R-04", "Accepted risk", "Minor", decidedAtSeverity="Minor"),
           rl_finding("R-05", "Rejected: not a defect"), rl_finding("R-06", "Resolved", resolvedByReviewer=True, earlierDecision="Accepted risk"), rl_finding("R-07", "Unresolved", earlierDecision="Rejected: once", reopenedReason="It is back"),
           rl_finding("R-08", "New", "Critical", relatedFindingId="R-04", introducedInReview=True), rl_finding("R-09", "New", introducedInReview=True, reviewerNote="Said before", notRechecked=True),
           rl_finding("R-10", "Accepted risk", "Blocker"), rl_finding("R-11", "Accepted risk", "Major", decidedAtSeverity="Critical"), rl_finding("R-12", "Resolved"), rl_finding("R-13", "Unresolved", reopenedReason="Reopened by a person"),
           rl_finding("R-14", "Rejected: no", "Minor", relatedFindingId="R-05"), rl_finding("R-15", "Resolved", "Critical", relatedFindingId="R-05")]
for held in RL_HELD:
    for now in ("fixed", "still-applies"):
        for severity in ("", "Minor", "Major", "Critical", "critical", "Blocker"):
            for note in ("", "The reviewer's note"):
                rl_add("prior", findings=RL_HELD, artifact=RL_ARTIFACT, unit=None, rows=[{"id": held["id"], "now": now, "severity": severity, "note": note}], malformedUnknownIds=True)
        rl_add("prior", findings=[held], artifact=RL_ARTIFACT, unit="orders", rows=[{"id": held["id"], "now": now, "severity": "Critical", "note": "First"}, {"id": held["id"], "now": now, "severity": "Minor", "note": ""},
                                                                                         {"id": held["id"], "now": "fixed", "severity": "", "note": "Third"}], malformedUnknownIds=False)
for flag in (True, False):
    for rows in ([], [{"id": "R-50", "now": "fixed", "severity": "", "note": ""}], [{"id": "R-50", "now": "still-applies", "severity": "minor", "note": "Unknown and noted"}],
                 [{"id": "R-50", "now": "fixed", "severity": "Minor", "note": ""}, {"id": "R-50", "now": "still-applies", "severity": "", "note": ""}, {"id": "R-50", "now": "fixed", "severity": "", "note": "Again"}],
                 [{"id": "R-50", "now": "fixed", "severity": "", "note": ""}, {"id": "R-51", "now": "fixed", "severity": "", "note": ""}, {"id": "R-16", "now": "fixed", "severity": "", "note": "The id the first became"}],
                 [{"id": "R-04", "now": "still-applies", "severity": "Critical", "note": ""}, {"id": "R-05", "now": "still-applies", "severity": "Critical", "note": "Worse"}, {"id": "R-10", "now": "still-applies", "severity": "Critical", "note": ""},
                  {"id": "R-11", "now": "still-applies", "severity": "Critical", "note": ""}, {"id": "R-14", "now": "still-applies", "severity": "Major", "note": ""}],
                 [{"id": "R-04", "now": "still-applies", "severity": "Major", "note": ""}, {"id": "R-04", "now": "still-applies", "severity": "Critical", "note": ""}],
                 [{"id": "R-01", "now": "fixed", "severity": "", "note": ""}, {"id": "R-01", "now": "still-applies", "severity": "", "note": ""}, {"id": "R-02", "now": "still-applies", "severity": " ", "note": " "}]):
        rl_add("prior", findings=RL_HELD, artifact=RL_ARTIFACT, unit=None, rows=rows, malformedUnknownIds=flag)
        rl_add("prior", findings=[], artifact="a b.md", unit="orders", rows=rows, malformedUnknownIds=flag)
        rl_add("prior", findings=[rl_finding("R-01", unit="payments"), rl_finding("R-01", "Accepted risk"), rl_finding("R-99999999999999999999", "Resolved")], artifact=RL_ARTIFACT, unit="", rows=rows, malformedUnknownIds=flag)
for _ in range(120 * scale):
    held = rl_list()
    ids = [finding["id"] for finding in held] + ["R-40", "R-41"]
    rows = [{"id": rl.choice(ids), "now": rl.choice(["fixed", "still-applies"]), "severity": rl.choice(RL_SEVERITIES), "note": rl.choice(["", "", "A note", " "])} for _ in range(rl.randint(0, 6))]
    rl_add("prior", findings=held, artifact=rl.choice([RL_ARTIFACT, "other.md"]), unit=rl.choice([None, "orders"]), rows=rows, malformedUnknownIds=rl.random() < 0.5)

# A whole review applied: the report, and the six-column table read for the transition.
RL_TOP = "**Verdict:** NOT-READY\n\n### Findings\n\n"


def rl_report(prior, new, head="| Severity | Location | Finding | Required action |", rule="|---|---|---|---|"):
    text = RL_TOP
    if prior is not None:
        text += "**Prior findings**\n\n| ID | Now | Severity | Note |\n|---|---|---|---|\n" + "".join(f"| {row} |\n" for row in prior) + "\n"
    return text + f"**New findings**\n\n{head}\n{rule}\n" + "".join(f"| {row} |\n" for row in new)


def rl_six(rows):
    return RL_TOP + "| ID | Severity | Location | Finding | Required action | Status |\n|---|---|---|---|---|---|\n" + "".join(f"| {row} |\n" for row in rows)


def rl_same(held, status, severity=None, **changed):
    said = dict(held, **changed)
    return f"{said['id']} | {severity if severity is not None else said['severity']} | {said['location']} | {said['finding']} | {said['requiredAction']} | {status}"


RL_BODIES = [rl_report([], []), rl_report(None, []), rl_report(None, ["Major | c.md | It leaks | Close it"]), rl_report(["R-01 | Fixed | Major | Done", "R-02 | Still applies | Critical | Worse now"], ["minor | c.md | It leaks | Close it"]),
             rl_report(["R-01 | Fixed | | ", "R-01 | Still applies | | Twice"], []), rl_report(["R-50 | Fixed | | ", "R-50 | Open | | "], ["Major | c.md | One | Do it", "Major | d.md | Two | Do it"]),
             rl_report(["R-04 | Still applies | Critical | It got worse", "R-05 | Resolved | | "], []),
             rl_report(["R-01 | Fixed | Major | Done"], ["R-01 | Major | c.md | Supplied a prior id | Do it", "R-77 | Major | c.md | Supplied another | Do it", " | Major | c.md | Supplied none | Do it"],
                       head="| ID | Severity | Location | Finding | Required action |", rule="|---|---|---|---|---|"),
             rl_report(["R-03 | Still applies | Major | Back again", "R-06 | Still applies | | ", "R-07 | Still applies | | ", "R-12 | Still applies | | ", "R-13 | Fixed | | "], []),
             rl_report(["R-01 | Maybe | Major | x"], []), rl_report(["R-01 | Fixed | Major | x"], ["Major | c.md | - | Do it"]), RL_TOP + "**Prior findings**\n\nnothing\n", RL_TOP, "", "no findings heading\n", RL_TOP + "No findings.\n",
             rl_six([]), rl_six([rl_same(RL_HELD[0], "New"), rl_same(RL_HELD[1], "Resolved"), rl_same(RL_HELD[2], "Unresolved")]),
             rl_six([rl_same(RL_HELD[0], "Unresolved", finding="Worded another way"), rl_same(RL_HELD[1], "Unresolved", requiredAction="Another action"), rl_same(RL_HELD[3], "Accepted risk", "Critical", finding="Reworded", requiredAction="")]),
             rl_six([rl_same(RL_HELD[0], "Resolved"), rl_same(RL_HELD[0], "Unresolved")]), rl_six(["R-60 | Major | c.md | Unknown and new | Do it | New", "R-61 | minor | c.md | Unknown, claimed prior | Do it | Unresolved"]),
             rl_six(["R-60 | Major | c.md | First | Do it | Unresolved", "R-60 | Major | c.md | Second | Do it | New", "R-60 | Major | c.md | Third | Do it | Resolved"]),
             rl_six(["R-00 | Major | a.md > review findings table | Stands in | Address it | Unresolved", "R-00 | Major | a.md > review findings table | Stands in, fixed | Address it | Resolved", "R-00 | Major | elsewhere | Not the stand-in | Do it | New"]),
             rl_six([rl_same(RL_HELD[3], "Resolved"), rl_same(RL_HELD[4], "Rejected: by the reviewer"), "R-62 | Major | c.md | Decided by the reviewer | Do it | Accepted risk", "R-63 | Major | c.md | Rejected by the reviewer | Do it | Rejected: no"]),
             rl_six(["R-60 | Major | c.md | Bad status | Do it | Fixed"]), rl_six(["R-60 | Major | c.md | Short row | New"]), rl_six(["nope | Major | c.md | Bad id | Do it | New"]),
             RL_TOP + "| ID | Severity |\n|---|---|\n| R-01 | Major |\n", rl_six([rl_same(RL_HELD[0], "New")]) + "\n" + rl_report([], ["Major | c.md | Both forms | Do it"]).replace(RL_TOP, "")]
for body in RL_BODIES:
    rl_add("body", findings=RL_HELD, artifact=RL_ARTIFACT, unit=None, text=body)
    rl_add("body", findings=[], artifact=RL_ARTIFACT, unit="orders", text=body)
    rl_add("body", findings=[rl_finding("R-01", "Accepted risk"), rl_finding("R-01"), rl_finding("R-02", "Resolved", unit="payments")], artifact="other.md", unit="", text=body)
for _ in range(100 * scale):
    held = rl_list()
    known = held + [rl_finding("R-70"), rl_finding("R-71")]
    if rl.random() < 0.5:
        prior = [f"{rl.choice(known)['id']} | {rl.choice(['Fixed', 'Still applies', 'open', 'Resolved'])} | {rl.choice(RL_SEVERITIES)} | {rl.choice(['', 'A note'])}" for _ in range(rl.randint(0, 5))]
        new = [f"{rl.choice(RL_SEVERITIES[:5])} | c.md | New {n} | Do {n}" for n in range(rl.randint(0, 3))]
        body = rl_report(prior if rl.random() < 0.85 else None, new)
    else:
        rows = []
        for _ in range(rl.randint(0, 6)):
            finding = rl.choice(known)
            changed = {}
            if rl.random() < 0.3:
                changed["finding"] = "Reworded this round"
            if rl.random() < 0.3:
                changed["requiredAction"] = rl.choice(["Another action", ""])
            rows.append(rl_same(finding, rl.choice(["New", "Unresolved", "Resolved", "Accepted risk", "Rejected: by the reviewer"]), rl.choice(RL_SEVERITIES[:5] + [None, None]), **changed))
        if rl.random() < 0.2:
            rows.append("R-00 | Major | a.md > review findings table | Stands in | Address it | " + rl.choice(["Unresolved", "Resolved", "New"]))
        body = rl_six(rows)
    rl_add("body", findings=held, artifact=RL_ARTIFACT, unit=rl.choice([None, "orders"]), text=body)

# What a sweep of mutants asked for: a list that holds an id twice, each time in other words, and a table that
# repeats one or the other; and a known id repeated in the table with nothing else wrong.
RL_TWICE = [rl_finding("R-01", finding="The first wording", requiredAction="The first action"), rl_finding("R-01", "Accepted risk", finding="The second wording", requiredAction="The second action"), rl_finding("R-02")]
for rows in (["R-01 | Major | x | The first wording | The first action | Unresolved"], ["R-01 | Major | x | The second wording | The second action | Unresolved"], ["R-01 | Major | x | The first wording | The second action | Resolved"],
             ["R-02 | Major | x | Finding R-02 is wrong | Fix R-02 | Unresolved", "R-02 | Major | x | Finding R-02 is wrong | Fix R-02 | Unresolved"], ["R-02 | Major | x | Finding R-02 is wrong | Fix R-02 | Resolved", "R-01 | Major | x | The second wording | The second action | New",
                                                                                                                                                                    "R-02 | Minor | x | Said again | Fix R-02 | Unresolved"]):
    rl_add("body", findings=RL_TWICE, artifact=RL_ARTIFACT, unit=None, text=rl_six(rows))
    rl_add("body", findings=list(reversed(RL_TWICE)), artifact=RL_ARTIFACT, unit=None, text=rl_six(rows))
# An id a reviewer gave a new finding is ignored, and breaks no rule unless it is an id the Prior findings table used.
for prior, new in ((["R-01 | Fixed | Major | Done"], ["R-77 | Major | c.md | Supplied an id of its own | Do it"]), (["R-01 | Fixed | Major | Done"], ["R-02 | Major | c.md | Supplied an id the list holds | Do it"]),
                   ([], ["R-01 | Major | c.md | Supplied an id the list holds | Do it", " | Major | c.md | Supplied none | Do it"]), (["R-02 | Still applies | Major | "], ["R-02 | Major | c.md | Supplied the id reported on | Do it"])):
    rl_add("body", findings=RL_HELD, artifact=RL_ARTIFACT, unit=None, text=rl_report(prior, new, head="| ID | Severity | Location | Finding | Required action |", rule="|---|---|---|---|---|"))
# A legacy record's list, a person's decision, and a finding without one review's marks.
for current in ([], RL_HELD, [rl_finding("R-01", "Accepted risk"), rl_finding("R-01")], [rl_finding("R-01"), rl_finding("R-01", "Rejected: twice")]):
    for recorded in ([], RL_HELD, [rl_finding(held["id"], status, "Critical", finding="As the record has it") for held in RL_HELD for status in ("New", "Resolved")][::3],
                     [rl_finding("R-01", "Resolved", earlierDecision="Rejected: the record's own", reopenedReason="The record's own", reviewerNote="The record's note", notRechecked=True),
                      rl_finding("R-07", "Unresolved", reopenedReason="The record's own"), rl_finding("R-06", "Resolved"), rl_finding("R-80", "Accepted risk"), rl_finding("R-81", "Resolved"), rl_finding("R-01", "New")]):
        rl_add("legacy", current=current, recorded=recorded)
for _ in range(80 * scale):
    rl_add("legacy", current=rl_list(), recorded=rl_list())
for held in RL_HELD:
    for status in ("Accepted risk", "Rejected: by a person", "Reopened: it is not fixed", "Rejected:", "Rejected: ", "Reopened: ", "Reopened:", "Resolved", "New", "accepted risk", ""):
        for given in ({}, {"reviewed_record": {"path": "audit/reviews/x.json", "digest": "sha256:" + "a" * 64}}, {"decided_at_severity": "Critical"}, {"fingerprint": "sha256:another"},
                      {"fingerprint": "sha256:another", "reviewed_record": {"path": "p", "digest": "d"}}, {"artifact": "other.md"}, {"id": "R-90"}):
            disposition = dict({"artifact": RL_ARTIFACT, "id": held["id"], "fingerprint": held["fingerprint"], "status": status}, **given)
            rl_add("disposition", findings=RL_HELD, disposition=disposition, legacySeverity=None)
    rl_add("disposition", findings=[held, dict(held, status="New")], disposition={"artifact": RL_ARTIFACT, "id": held["id"], "fingerprint": "", "status": "Accepted risk"}, legacySeverity="Blocker")
    rl_add("disposition", findings=[dict(held, status="New"), held], disposition={"artifact": RL_ARTIFACT, "id": held["id"], "fingerprint": "", "status": "Rejected: x", "decided_at_severity": "Minor"}, legacySeverity="Blocker")
    rl_add("unmark", finding=held)
for _ in range(60 * scale):
    held = rl_list()
    target = rl.choice(held) if held else rl_finding("R-01")
    disposition = {"artifact": rl.choice([target["artifact"]] * 5 + ["other.md"]), "id": target["id"], "fingerprint": rl.choice([target["fingerprint"], target["fingerprint"], "sha256:another"]),
                   "status": rl.choice(["Accepted risk", "Rejected: by a person", "Reopened: it is not fixed", "Resolved"])}
    if rl.random() < 0.5:
        disposition["reviewed_record"] = {"path": "audit/reviews/x.json", "digest": "sha256:" + "b" * 64}
    if rl.random() < 0.4:
        disposition["decided_at_severity"] = rl.choice(["Minor", "Major", "Critical"])
    rl_add("disposition", findings=held, disposition=disposition, legacySeverity=rl.choice([None, None, "Major"]))
    rl_add("unmark", finding=target)

# --- What the derived list reads (slice 2e-iii-c-ii-a of M5) ---
# The decisions a gate row's field holds (`parseDispositionField`), whether a row speaks for a scope
# (`gateAppliesToScope`, `redoAppliesToScope`), the Unit of a path, a review's findings as written, a section of a
# document (`extractMarkdownSection`), and the findings a record holds.

rr = random.Random(seed * 7919 + 38)
RR_DIGEST = "sha256:" + "ab" * 32


def rr_add(op, **given):
    add("review_reads", op=op, **given)


def rr_decision(**given):
    decision = {"artifact": "design/architecture.md", "id": "R-01", "fingerprint": RR_DIGEST, "status": "Accepted risk"}
    decision.update(given)
    return {key: value for key, value in decision.items() if value is not ...}


def rr_field(*decisions, **envelope):
    document = {"version": 1, "dispositions": list(decisions)}
    document.update(envelope)
    return json.dumps(document, ensure_ascii=False)


# (A value that passes a pattern only as a list read for a text is not asked: Focus refuses the field there, a
# deliberate deviation. A list that fails the pattern is asked.)
RR_DECISIONS = [rr_decision(), rr_decision(status="Rejected: not a defect"), rr_decision(status="Reopened: it is not fixed"), rr_decision(status="Rejected:"), rr_decision(status="Rejected: "), rr_decision(status="Rejected:  x"),
                rr_decision(status="Reopened: \n"), rr_decision(status="Rejected: x\ny"), rr_decision(status="accepted risk"), rr_decision(status="Resolved"), rr_decision(status=""), rr_decision(status=None), rr_decision(status=...),
                rr_decision(status=5), rr_decision(status=["Accepted risk"]), rr_decision(status=["Fixed"]), rr_decision(status={"a": 1}), rr_decision(status=True),
                rr_decision(id="R-1"), rr_decision(id="R-0001"), rr_decision(id="r-01"), rr_decision(id="R-"), rr_decision(id="R-01 "), rr_decision(id="R-01\n"), rr_decision(id=""), rr_decision(id=None), rr_decision(id=...), rr_decision(id=1),
                rr_decision(id=["R-", 1]), rr_decision(id=["x"]), rr_decision(id={}), rr_decision(fingerprint="sha256:" + "AB" * 32), rr_decision(fingerprint="sha256:" + "ab" * 31), rr_decision(fingerprint="ab" * 32),
                rr_decision(fingerprint=""), rr_decision(fingerprint=None), rr_decision(fingerprint=...), rr_decision(fingerprint=[RR_DIGEST, RR_DIGEST]), rr_decision(artifact=""), rr_decision(artifact=None), rr_decision(artifact=...),
                rr_decision(artifact=5), rr_decision(artifact=["a.md"]), rr_decision(decided_at_severity="Major"), rr_decision(decided_at_severity=""), rr_decision(decided_at_severity=None), rr_decision(decided_at_severity=3),
                rr_decision(decided_at_severity=["Major"]), rr_decision(reviewed_record={"path": "audit/reviews/a.json", "digest": RR_DIGEST}), rr_decision(reviewed_record={"path": "", "digest": RR_DIGEST}),
                rr_decision(reviewed_record={"path": "p", "digest": "sha256:short"}), rr_decision(reviewed_record={"path": "p"}), rr_decision(reviewed_record={"digest": RR_DIGEST}), rr_decision(reviewed_record={"path": 5, "digest": RR_DIGEST}),
                rr_decision(reviewed_record={"path": "p", "digest": None}), rr_decision(reviewed_record=None), rr_decision(reviewed_record=[]), rr_decision(reviewed_record="p"), rr_decision(reviewed_record={}),
                rr_decision(reviewed_record={"path": "p", "digest": RR_DIGEST, "extra": 1}), rr_decision(extra="kept", another={"deep": [1, 2.5, None, True]}), rr_decision(**{"10": "ten", "2": "two", "b": 1, "a": 2}),
                {"status": "Accepted risk", "fingerprint": RR_DIGEST, "id": "R-02", "artifact": "b.md"}, rr_decision(id="R-99999999999999999999"), rr_decision(artifact="a\u0000b", status="Rejected:  é😀"),
                None, 5, "text", [], [rr_decision()], {}, True]
for decision in RR_DECISIONS:
    rr_add("field", value=rr_field(decision))
    rr_add("field", value=rr_field(rr_decision(id="R-07"), decision, rr_decision(id="R-08", status="Rejected: after")))
for value in (None, "", " ", "null", "5", "\"text\"", "true", "[]", "{}", "[1]", "not json", "{", rr_field(), rr_field(rr_decision()) + " ", " " + rr_field(rr_decision()), rr_field(rr_decision()) + "x",
              rr_field(rr_decision(), version=2), rr_field(rr_decision(), version="1"), rr_field(rr_decision(), version=1.0), rr_field(rr_decision(), version=None), rr_field(rr_decision(), version=True),
              rr_field(rr_decision(), version=[1]), json.dumps({"dispositions": [rr_decision()]}), json.dumps({"version": 1}), json.dumps({"version": 1, "dispositions": None}), json.dumps({"version": 1, "dispositions": {}}),
              json.dumps({"version": 1, "dispositions": "x"}), json.dumps({"version": 1, "dispositions": {"0": rr_decision(), "length": 1}}), json.dumps([{"version": 1, "dispositions": [rr_decision()]}]),
              '{"version":1,"version":2,"dispositions":[]}', '{"version":2,"version":1,"dispositions":[{"artifact":"a.md","id":"R-01","id":"R-02","fingerprint":"' + RR_DIGEST + '","status":"Accepted risk"}]}',
              '{"version":1.0e0,"dispositions":[{"artifact":"a.md","id":"R-01","fingerprint":"' + RR_DIGEST + '","status":"Accepted risk","n":1.50,"big":1e21,"small":1E-7,"neg":-0}]}',
              '{"version":1,"dispositions":[{"artifact":"a\\u002emd","id":"R-01","fingerprint":"' + RR_DIGEST + '","status":"Rejected: \\ud83d\\ude00 \\n"}]}', rr_field(extra="beside"), rr_field(*[rr_decision(id=f"R-{n:02}") for n in range(1, 9)])):
    rr_add("field", value=value)

RR_GATE = "## Gate\n\n**Timestamp**: 2026-11-19T06:00:00Z\n**Event**: GATE_APPROVED\n"
for event in ("GATE_APPROVED", "GATE_REJECTED", "GATE_PRESENTED", "ARTIFACT_REUSED", "REVIEW_COMPLETED", "", "gate_approved"):
    for fields in ("**Stage**: application-design\n", "**Stage**: application-design\n**Unit**: orders\n", "**Stage**: application-design\n**Unit**:\n", "**Stage**: other\n**Gate Stages**: application-design\n",
                   "**Stage**: other\n**Gate Stages**: a, application-design ,b\n**Unit**: payments\n", "**Stage**: other\n**Gate Stages**: application-design-more, x\n", "**Gate Stages**: application-design\n", "**Stage**: other\n",
                   "- **Stage**: application-design\n- **Unit**: orders\n", "**Stage**: application-design \n**Unit**:  orders  \n", "**Stage**: other\n**Stage**: application-design\n", "**Gate Stages**: ,, ,\n",
                   "**Stage**: \n**Gate Stages**: \n", "", "**Stage**: application-design\n**Unit**: orders\n**Unit**: payments\n", " **Stage**: application-design\n", "**Stage**: Application-Design\n",
                   "**Stage**: other\n**Gate Stages**: Application-Design\n"):
        for stage, unit in (("application-design", None), ("application-design", "orders"), ("application-design", ""), ("", None), ("other", "payments")):
            rr_add("gate", event=event, block=RR_GATE + fields, stage=stage, unit=unit)
for event in ("ARTIFACT_REUSED", "GATE_APPROVED", "ARTIFACT_PRODUCED", ""):
    for fields in ("**Stage**: code-generation\n**Decision**: redo\n", "**Stage**: code-generation\n**Decision**: Redo\n", "**Stage**: code-generation\n**Decision**: REDO \n", "**Stage**: code-generation\n**Decision**: reuse\n",
                   "**Stage**: code-generation\n", "**Stage**: other\n**Decision**: redo\n", "**Decision**: redo\n", "**Stage**: code-generation\n**Decision**: redo\n**Workflow**: single\n",
                   "**Stage**: code-generation\n**Decision**: redo\n**Workflow**:\n", "**Stage**: code-generation\n**Decision**: redo\n**Artifacts**: construction/orders/code-generation/plan.md\n",
                   "**Stage**: code-generation\n**Decision**: redo\n**Artifacts**: construction/orders/code-generation/plan.md, construction/payments/code-generation/plan.md\n",
                   "**Stage**: code-generation\n**Decision**: redo\n**Artifacts**: focus/spaces/default/construction/payments/code-generation/a.md ,  x/construction/orders/other/a.md\n",
                   "**Stage**: code-generation\n**Decision**: redo\n**Artifacts**: construction/orders/code-generation\n", "**Stage**: code-generation\n**Decision**: redo\n**Artifacts**: inception/plan.md, , \n",
                   "**Stage**: code-generation\n**Decision**: redo\n**Artifacts**: construction\\orders\\code-generation\\plan.md\n", "**Stage**: code-generation\n**Decision**: redo\n**Artifacts**: xconstruction/orders/code-generation/plan.md\n",
                   "**Stage**: code-generation\n**Decision**: redo\n**Artifacts**: construction//code-generation/plan.md, construction/a/b/code-generation/plan.md\n", "- **Stage**: code-generation\n- **Decision**: redo\n- **Artifacts**:\n"):
        for stage, unit in (("code-generation", None), ("code-generation", "orders"), ("code-generation", "payments"), ("code-generation", ""), ("other", "orders")):
            rr_add("redo", event=event, block="## Reuse\n\n" + fields, stage=stage, unit=unit)
for path in ("construction/orders/code-generation/plan.md", "a/b/construction/orders/code-generation/plan.md", "xconstruction/orders/code-generation/plan.md", "construction/orders/code-generation", "construction/orders/code-generation/",
             "/construction/orders/code-generation/x", "construction//code-generation/x", "construction/orders//x", "construction/a/b/code-generation/x", "construction/orders/other/x/construction/payments/code-generation/x",
             "Construction/orders/code-generation/x", "construction\\orders\\code-generation\\x", "", "construction/", "construction/é 😀/code-generation/x", "construction/orders/code-generation/construction/x/code-generation/y"):
    for stage in ("code-generation", "other", "", "orders"):
        rr_add("path_unit", path=path, stage=stage)

for text in ("", "### Findings\n", "### Findings\n\n\n", "### Findings\n\nNo findings.\n", "### Findings\n\n| a |\n|---|\n\n### Notes\n\nafter\n", "intro\n\n### Findings \n\n  indented text  \n\n", "### Findings\r\n\r\ntext\r\n",
             "### Findings\n ﻿ text  \n", "no heading\n", "### Findings\n### Next\n", "### Findings\ntext\n### Findings\nsecond\n", "#### Findings\ntext\n", "### Findings\n\n```\n### Not a heading to it\n```\n",
             RF_SIX, RF_REPORT, RF_TOP + RF_REPORT + "### Notes\n\nx\n"):
    rr_add("text", text=text)

RR_DOC = "# Title\n\nintro\n\n## Review\n\n**Verdict:** READY\n\n### Findings\n\nnone\n\n## After\n\ntail\n"
for text in (RR_DOC, "", "## Review", "## Review\n", "## Review\nbody", "## Review  \t\nbody\n## Next\n", "## Review x\nbody\n", "## Reviewer\nbody\n", "### Review\nbody\n", " ## Review\nbody\n", "## review\nbody\n",
             "## Review\nfirst\n## Review\nsecond\n", "```\n## Review\nin a fence\n```\n\n## Review\nreal\n", "~~~\n## Review\nin a tilde fence\n~~~\n", "## Review\n```\n## Not a heading\ncode\n```\nafter the fence\n## Next\n",
             "## Review\n```\nnever closed\n## Next\n", "    ```\n## Review\nindented fence\n", "```js\n## Review\n```\n## Review\nx\n````\n## Next\n", "<!--\n## Review\nin a comment\n-->\n", "> ## Review\nquoted\n",
             "## Review\r\nbody\r\n## Next\r\n", "## Review\rbody\r## Next\r", "## Review body\n", "## Review\n\n\nbody\n\n\n", "## Review\n##\n## \n##x\n", "## Review\n## \nafter an empty heading\n", "## Review\n### Deeper\nbody\n#### Deepest\n# Top\n",
             "x## Review\nbody\n", "## Review\nbody\n## Next", "﻿## Review\nbody\n", "## Review\n## Review\n", "é😀\n## Review\né😀 body\n## Next é\n", "## Review [ok]\nbody\n", "## Review\nbody\n##  Two spaces\n"):
    for heading in ("## Review", "## Next", "### Deeper", "## Review [ok]", "## ", "", "# Title", "## Review.*"):
        rr_add("section", text=text, heading=heading)

RR_STORED = {"id": "R-01", "severity": "Major", "location": "a.md > X", "finding": "It is wrong", "required_action": "Fix it", "status": "New"}
RR_RECORD = {"version": 1, "stage": "application-design", "unit": None, "workflow": None, "attempt": "0123456789abcdef", "iteration": 1, "reviewer": "the-reviewer", "verdict": "NOT-READY", "request_id": None,
             "request_challenge": None, "artifact_fingerprint": RR_DIGEST, "source_fingerprint": None, "unit_source_fingerprint": None, "findings": [RR_STORED], "body": "", "recorded_at": "2026-11-19T06:00:00.000Z"}
RR_KEPT = [("decided_at_severity", "Major"), ("reviewer_note", "A note"), ("reviewer_note", ""), ("not_rechecked", True), ("not_rechecked", False), ("resolved_by_reviewer", True), ("resolved_in_review", False),
           ("earlier_decision", "Accepted risk"), ("earlier_decision", "Rejected: before"), ("reopened_reason", "Not fixed"), ("related_finding_id", "R-02"), ("introduced_in_review", True), ("introduced_in_review", False)]
for given in ({}, {"unit": "orders"}, {"unit": ""}, {"findings": []}, {"findings": [RR_STORED, dict(RR_STORED, id="R-02", status="Rejected: no", finding="é \"q\" \\  ")]}, {"derived_findings": []}, {"derived_findings": [RR_STORED]},
              {"derived_findings": [dict(RR_STORED, **dict(RR_KEPT))]}, {"findings": [dict(RR_STORED, **dict(RR_KEPT))], "derived_findings": [dict(RR_STORED, extra="ignored")]},
              {"unit": "orders", "findings": [dict(RR_STORED, id="R-0002")], "derived_findings": [dict(RR_STORED, id="R-03", status="Resolved", resolved_by_reviewer=True), dict(RR_STORED, status="Accepted risk", decided_at_severity="Minor")]},
              {"derived_findings": None}, {"derived_findings": [dict(RR_STORED, not_rechecked="yes")]}, {"derived_findings": [dict(RR_STORED, earlier_decision="New")]}, {"findings": [dict(RR_STORED, status="Fixed")]}, {"version": 2}):
    rr_add("record", text=json.dumps(dict(RR_RECORD, **given), ensure_ascii=False), artifact="design/architecture.md")
for _ in range(40 * scale):
    derived = [dict(RR_STORED, id=f"R-{n + 1:02}", status=rr.choice(["New", "Unresolved", "Resolved", "Accepted risk", "Rejected: because"]), **dict(pair for pair in RR_KEPT if rr.random() < 0.3)) for n in range(rr.randint(0, 4))]
    given = {"unit": rr.choice([None, "orders"]), "findings": [dict(RR_STORED, id=f"R-{n + 1:02}", **dict(pair for pair in RR_KEPT if rr.random() < 0.1)) for n in range(rr.randint(0, 3))]}
    if rr.random() < 0.75:
        given["derived_findings"] = derived
    rr_add("record", text=json.dumps(dict(RR_RECORD, **given), ensure_ascii=False), artifact=rr.choice(["design/architecture.md", "a.md"]))

# --- The list a review's scope stands at, replayed from the ledger (slice 2e-iii-c-ii-b of M5) ---
# `deriveReviewFindingsList` over a project of the case's own: the scope's paired reviews in ledger order, each with
# the record it names; the decisions a gate recorded, on the review they name or by id; a Redo from scratch; a legacy
# `## Review` section in an artifact, where no record exists yet; and a review about to be recorded, applied last.

dv = random.Random(seed * 7919 + 39)
DV_PRINT = "sha256:" + "7" * 64


def dv_hex(width):
    return "".join(dv.choice(SL_HEX) for _ in range(width))


def dv_said(found, **given):
    """A finding as a record keeps it: what it says is the same wherever its id is written."""
    stored = {"id": found, "severity": "Major", "location": f"a.md > Part {found}", "finding": f"Finding {found} is wrong", "required_action": f"Fix {found}", "status": "New"}
    stored.update(given)
    return stored


def dv_print(found, **given):
    """The fingerprint of what the finding says, as both engines take it."""
    stored = dv_said(found, **given)
    said = json.dumps([stored["id"], stored["location"], stored["finding"], stored["required_action"]], ensure_ascii=False, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(said.encode("utf-8")).hexdigest()


def dv_row(found, status="New", severity="Major"):
    stored = dv_said(found)
    return f"| {found} | {severity} | {stored['location']} | {stored['finding']} | {stored['required_action']} | {status} |\n"


DV_SIX = "| ID | Severity | Location | Finding | Required action | Status |\n|---|---|---|---|---|---|\n"


def dv_six(*rows, verdict="NOT-READY"):
    return f"**Verdict:** {verdict}\n\n### Findings\n\n{DV_SIX}" + "".join(rows)


def dv_report(prior, new, verdict="NOT-READY", head=True):
    text = f"**Verdict:** {verdict}\n\n### Findings\n\n"
    if head:
        text += "**Prior findings**\n\n| ID | Now | Severity | Note |\n|---|---|---|---|\n" + "".join(f"| {row} |\n" for row in prior) + "\n"
    return text + "**New findings**\n\n| Severity | Location | Finding | Required action |\n|---|---|---|---|\n" + "".join(f"| {row} |\n" for row in new)


class DvStory(FrStory):
    """A stage's reviews, the decisions on them and its Redos, in the order they happen."""

    def __init__(self, slug, per_unit=False, two=None):
        global fr
        kept, fr = fr, dv
        try:
            super().__init__(slug, per_unit, two)
        finally:
            fr = kept
        self.named = []

    def tick(self):
        self.clock += 0 if dv.random() < self.tie else dv.choice([1, 1, 2])
        return self.clock

    def shard(self):
        return dv.randrange(2) if self.two else 0

    def artifact(self, unit=None, name=None):
        return "aidlc/spaces/default/" + self.path(name or RV_STAGES[self.slug][3] or self.produces[0], unit)

    def ask(self, iteration, unit=None, era="record", reviewer=RA_REVIEWER, workflow=None, stage=None, request=None):
        """A request's row. Returns what it says, for the verdict that answers it."""
        asked = {"Stage": stage or self.slug, "Reviewer": reviewer, "Iteration": str(iteration), "Unit": unit, "Workflow": workflow, "Artifact_Fingerprint": DV_PRINT}
        if era == "record":
            asked["Request_Id"] = "review:" + dv_hex(32)
        asked.update(request or {})
        self.last = (self.shard(), self.tick())
        self.rows.append(se_row(*self.last, "REVIEW_REQUESTED", **asked))
        return asked

    def answer(self, asked, verdict="NOT-READY", findings=(), derived=None, body="It reads well.\n", change=None, said=None, tie=False):
        """The verdict that answers a request, with the record it names when the request is of the record era. Returns what a decision names the review by."""
        answer = {name: asked[name] for name in ("Stage", "Reviewer", "Iteration", "Unit", "Workflow")}
        answer.update(Verdict=verdict, Artifact_Fingerprint=DV_PRINT)
        named = None
        if "Request_Id" in asked:
            answer["Request_Id"] = asked["Request_Id"]
            passed = re.sub(r"[^0-9]", "", asked["Iteration"]) or "0"
            document = {"version": 1, "stage": asked["Stage"], "unit": asked["Unit"], "workflow": asked["Workflow"], "attempt": dv_hex(16), "iteration": int(passed), "reviewer": asked["Reviewer"],
                        "verdict": verdict, "request_id": asked["Request_Id"], "request_challenge": None, "artifact_fingerprint": DV_PRINT, "source_fingerprint": None, "unit_source_fingerprint": None,
                        "findings": list(findings), "body": body, "recorded_at": "2026-01-05T10:00:00Z"}
            if derived is not None:
                document["derived_findings"] = list(derived)
            # (What the record says in place of what the request asked for.)
            document.update(said or {})
            where = f"stage/{dv_hex(16)}" if asked["Unit"] is None else f"units/{asked['Unit']}/{dv_hex(16)}"
            path = f".aidlc-engine/reviews/{asked['Stage']}/{where}/{passed}.json"
            answer["Review_Record"] = path
            answer["Review_Record_Digest"] = "{DIGEST:" + path + "}"
            self.records[path] = json.dumps(document, indent=2, ensure_ascii=False) + "\n"
            named = {"path": path, "digest": "{DIGEST:" + path + "}"}
            self.named.append(named)
        answer.update(change or {})
        shard, at = self.last
        self.rows.append(se_row(1 - shard if tie and self.two else self.shard(), at if tie else self.tick(), "REVIEW_COMPLETED", **answer))
        return named

    def reviewed(self, iteration, verdict="NOT-READY", unit=None, findings=(), derived=None, body="It reads well.\n", era="record", answered=True, reviewer=RA_REVIEWER, workflow=None,
                 stage=None, change=None, request=None, tie=False, said=None):
        """A request and the verdict that answers it."""
        asked = self.ask(iteration, unit, era, reviewer, workflow, stage, request)
        return self.answer(asked, verdict, findings, derived, body, change, said, tie) if answered else None

    def decided(self, *decisions, event="GATE_APPROVED", unit=None, stage=None, stages=None, field=None):
        """A gate's row with the decisions a person made at it."""
        written = field if field is not None else json.dumps({"version": 1, "dispositions": list(decisions)}, ensure_ascii=False)
        self.row(event, Stage=stage or self.slug, Unit=unit, Gate_Stages=stages, Review_Finding_Dispositions=written)

    def decision(self, found, status="Accepted risk", named=None, unit=None, artifact=None, fingerprint=None, severity=None):
        said = {"artifact": artifact or self.artifact(unit), "id": found, "fingerprint": fingerprint or dv_print(found), "status": status}
        if severity is not None:
            said["decided_at_severity"] = severity
        if named is not None:
            said["reviewed_record"] = named
        return said

    def redone(self, unit=None, decision="redo", workflow=None, paths=None):
        listed = paths if paths is not None else ([self.path(self.produces[0], unit)] if unit else None)
        self.row("ARTIFACT_REUSED", Stage=self.slug, Decision=decision, Workflow=workflow, Artifacts=", ".join("aidlc/spaces/default/" + path for path in listed) if listed else None)

    def legacy(self, section, unit=None, name=None):
        """A `## Review` section an older release left in an artifact."""
        path = self.path(name or RV_STAGES[self.slug][3] or self.produces[0], unit)
        self.files[path] = self.files.get(path, "# Artifact\n") + "\n## Review\n\n" + section

    def add(self, unit=None, artifact=None, pending=None, state=None, reviewer=RA_REVIEWER):
        shards = {}
        for shard, text in self.rows:
            shards.setdefault(SE_SHARDS[shard], []).append(text)
        if pending is not None:
            pending = dict({"artifact": artifact or self.artifact(unit), "verdict": "NOT-READY", "unreadableReason": None, "allowMalformed": False, "seedLegacy": None}, **pending)
        # (What is there when the case is asked: the story may go on.)
        add("review_derived", slug=self.slug, state=state or fr_state(units="x] units-generation — EXECUTE" if self.per_unit else None), files=dict(self.files), records=dict(self.records),
            shards={name: "# AI-DLC Audit Log\n" + "".join(texts) for name, texts in shards.items()}, patch={"reviewer": reviewer}, artifact=artifact or self.artifact(unit), unit=unit, pending=pending)


DV_PENDING = [None, {"body": dv_report(["R-01 | Fixed | Major | Done"], ["Major | c.md | It leaks | Close it"])}, {"body": dv_report([], [])}, {"body": dv_report([], [], head=False)},
              {"body": dv_report([], ["minor | c.md | New one | Do it"], head=False), "verdict": "READY"}, {"body": dv_report(["R-01 | Still applies | Critical | Worse"], [])},
              {"body": dv_report(["R-09 | Fixed | | "], [])}, {"body": dv_report(["R-01 | Fixed | | ", "R-01 | Fixed | | "], [])}, {"body": dv_report(["R-01 | Maybe | | "], [])},
              {"body": dv_six(dv_row("R-01", "Resolved"), dv_row("R-05"))}, {"body": dv_six(dv_row("R-05", "Fixed"))}, {"body": dv_six("| R-01 | Major |\n")}, {"body": ""}, {"body": "No findings section.\n", "verdict": "READY"},
              {"body": "anything", "unreadableReason": "the reviewer wrote no table | at all"}, {"body": dv_report([], [], head=False), "seedLegacy": False}, {"body": dv_six(dv_row("R-01")), "seedLegacy": True}]


def dv_pendings():
    """Each pending review, sent back when it breaks a rule and recorded as it is on the last pass."""
    for pending in DV_PENDING:
        if pending is None:
            yield None
        else:
            for allow in (False, True):
                yield dict(pending, allowMalformed=allow)


add("review_derived", blocks=["", "**A**: 1\n**B**: 2\n", "**A**: 1\n**A**: 2\n", "**A**: 1\n- **A**: 2\n", "- **A**: 1\n-  **A**: 2\n", "**A**: 1\n**a**: 2\n", "**A**: 1\n** A **: 2\n", "**A**: 1\n**A **:\n",
                              "**A**: 1\n **A**: 2\n", "**A**: 1\ntext **A**: 2\n", "**A**: 1\n**A** : 2\n", "**A**: 1\n**A*B**: 2\n**A**x: 3\n", "**A**: **A**: 1\n", "**A**: 1\r\n**A**: 2\r\n", "**A**: 1\u2028**A**: 2",
                              "**A**:1\n-\t**A**:2", "**A B**: 1\n**A  B**: 2\n**A B**: 3\n", "## Row\n**Timestamp**: t\n**Event**: E\n**Stage**: s\n**Stage**: s\n---\n", "**\u00a0A\u00a0**: 1\n**A**: 2\n"])

# One review with the list the engine kept, and every pending review after it.
for pending in dv_pendings():
    story = DvStory("requirements-analysis", two=False)
    story.reviewed(1, findings=[dv_said("R-01")], derived=[dv_said("R-01", introduced_in_review=True), dv_said("R-02", status="Resolved", resolved_by_reviewer=True, resolved_in_review=True)], body=dv_report([], ["Major | a | b | c"]))
    story.add(pending=pending)
    # Nothing recorded yet.
    DvStory("requirements-analysis", two=False).add(pending=pending)
    # A legacy section, and no record.
    story = DvStory("requirements-analysis", two=False)
    story.legacy(dv_six(dv_row("R-01", "Unresolved"), dv_row("R-02", "Resolved"), dv_row("R-03", "Accepted risk"), verdict="NOT-READY"))
    story.add(pending=pending)

# The shapes a recorded review takes.
for body, findings, derived in (("", [], None), ("", [], []), (dv_six(dv_row("R-01"), dv_row("R-02", "Resolved")), [dv_said("R-01"), dv_said("R-02", status="Resolved")], None),
                                (dv_six("| R-01 | Major |\n"), [], None), (dv_six("| R-01 | Major |\n"), [dv_said("R-00", location="a.md > review findings table", status="Unresolved")], None),
                                (dv_report([], ["Major | a | b | c"]), [dv_said("R-01")], None), ("prose only\n", [dv_said("R-01"), dv_said("R-04", status="Accepted risk")], None),
                                (dv_six("| R-01 | Major |\n"), [], [dv_said("R-00", location="x > review findings table", status="Unresolved"), dv_said("R-01", status="Unresolved")]),
                                (dv_six(dv_row("R-01")), [], [dv_said("R-00", location="x > review findings table", status="Unresolved")]),
                                (dv_six(dv_row("R-01")), [dv_said("R-01")], [dv_said("R-01", status="Resolved", resolved_in_review=True), dv_said("R-02", status="Resolved", resolved_in_review=True, earlier_decision="Accepted risk")])):
    for first in (None, [dv_said("R-01", status="Unresolved", reviewer_note="Before"), dv_said("R-02", status="Accepted risk", decided_at_severity="Minor"), dv_said("R-00", location="y > review findings table", status="Unresolved")]):
        story = DvStory("requirements-analysis", two=False)
        if first is not None:
            earlier = story.reviewed(1, derived=first, body=dv_report([], []))
            story.decided(story.decision("R-01", "Rejected: not a defect", named=earlier), story.decision("R-03"))
        story.reviewed(2, findings=findings, derived=derived, body=body)
        story.add()
        story.add(pending={"body": dv_report(["R-01 | Fixed | | "], []), "allowMalformed": False})

# Decisions: on the review they name, by id where they name none, reopened, on another artifact, and across a later review.
for named in (True, False):
    for status in ("Accepted risk", "Rejected: not a defect", "Reopened: it is not fixed", "Resolved"):
        for later in (None, "derived", "derived-open", "legacy", "empty"):
            story = DvStory("requirements-analysis", two=False)
            first = story.reviewed(1, derived=[dv_said("R-01"), dv_said("R-02", status="Resolved", resolved_by_reviewer=True), dv_said("R-03", severity="Critical")], body=dv_report([], []))
            story.decided(story.decision("R-01", status, named=first if named else None), story.decision("R-02", status, named=first if named else None),
                          story.decision("R-03", status, named=first if named else None, fingerprint=DV_PRINT), story.decision("R-09", status, named=first if named else None),
                          story.decision("R-01", status, named=first if named else None, artifact="elsewhere.md"))
            if later == "derived":
                story.reviewed(2, derived=[dv_said("R-01", status="Accepted risk" if status == "Accepted risk" else "Unresolved"), dv_said("R-02", status="Resolved", earlier_decision="Rejected: once")], body=dv_report([], []))
            elif later == "derived-open":
                story.reviewed(2, derived=[dv_said("R-01", status="Unresolved"), dv_said("R-02", status="Unresolved"), dv_said("R-03", status="New", severity="Minor")], body=dv_report([], []))
            elif later == "legacy":
                story.reviewed(2, findings=[dv_said("R-01", status="Unresolved", severity="Critical"), dv_said("R-03", status="Resolved"), dv_said("R-04")], body=dv_six(dv_row("R-01", "Unresolved"), dv_row("R-03", "Resolved"), dv_row("R-04")))
            elif later == "empty":
                story.reviewed(2, body="")
            story.add()
# A decision's row sorted before the review it names, in another shard at the same second; and one naming a review outside the list.
for tie in (True, False):
    story = DvStory("requirements-analysis", two=True)
    story.tie = 1.0 if tie else 0.0
    first = story.reviewed(1, derived=[dv_said("R-01"), dv_said("R-02")], body=dv_report([], []))
    story.decided(story.decision("R-01", named=first), story.decision("R-02", "Rejected: no", named={"path": ".aidlc-engine/reviews/x/stage/0/1.json", "digest": DV_PRINT}))
    story.decided(story.decision("R-02", "Rejected: later", named=first), event="GATE_REJECTED")
    story.add()

# Redo from scratch: a new list, a seed that belongs to the last one, and what does not count as one.
for decision, workflow in (("redo", None), ("Redo", None), ("reuse", None), ("redo", "single-stage:requirements-analysis")):
    for seeded in (False, True):
        story = DvStory("requirements-analysis", two=False)
        if seeded:
            story.legacy(dv_six(dv_row("R-07"), verdict="READY"))
        story.decided(story.decision("R-07"))
        story.redone(decision=decision, workflow=workflow)
        story.decided(story.decision("R-07", "Rejected: after the first redo"))
        story.redone(decision=decision, workflow=workflow)
        story.add()
        story.reviewed(1, derived=[dv_said("R-01")], body=dv_report([], []))
        story.redone(decision=decision, workflow=workflow)
        story.add()
        story.reviewed(1, derived=[dv_said("R-02")], body=dv_report([], []))
        story.add()

# A legacy section: which artifact holds it, what it says, and what a later record makes of it.
for section in (dv_six(dv_row("R-01"), dv_row("R-02", "Resolved")), dv_six(), dv_six("| R-01 | Major |\n"), "**Verdict:** READY\n\nNo findings.\n", "**Verdict:** NOT-READY\n\n### Findings\n\n| ID |\n|---|\n| x |\n",
                dv_six(dv_row("nope")), "", "   \n", dv_six(dv_row("R-01", "Rejected: by the reviewer"), dv_row("R-02", "Accepted risk"), verdict="READY") + "\n### Notes\n\ntail\n"):
    for name in ("intent-statement", "stakeholder-map"):
        story = DvStory("intent-capture", two=False)
        story.legacy(section, name=name)
        story.add()
        story.add(artifact=story.artifact(name="stakeholder-map"))
        story.decided(story.decision("R-01", artifact=story.artifact(name=name)), story.decision("R-02", "Reopened: it is back", artifact=story.artifact(name=name)))
        story.add(artifact=story.artifact(name="stakeholder-map"))
        story.add(pending={"body": dv_report(["R-01 | Fixed | | "], [])})
        story.reviewed(1, era="bare")
        story.add()
        story.reviewed(1, findings=[dv_said("R-01", status="Unresolved")], body=dv_six(dv_row("R-01", "Unresolved")))
        story.add()
story = DvStory("intent-capture", two=False)
story.legacy(dv_six(dv_row("R-01")), name="intent-statement")
story.legacy(dv_six(dv_row("R-02"), verdict="READY"), name="stakeholder-map")
story.add()
story.add(artifact=story.artifact(name="stakeholder-map"))
story.add(artifact="aidlc/spaces/default/elsewhere.md")
story.files[story.path("stakeholder-map")] = "```\n## Review\n```\n\ntext\n"
story.add(artifact=story.artifact(name="stakeholder-map"))

# What does not pair: a row with a field twice, a review of a stage run by itself, a pass that is no number, another
# reviewer, a request answered twice, a record that is not the bytes the row pins, and a completion with no request.
for change, request in (({}, {}), ({"Verdict": "READY"}, {}), ({"Iteration": "2"}, {}), ({"Review_Record_Digest": DV_PRINT}, {}), ({"Review_Record": ".aidlc-engine/reviews/x/stage/0/1.json"}, {}), ({"Request_Id": "review:" + "0" * 32}, {}),
                        ({"Reviewer": "another-reviewer"}, {}), ({"Stage": "another-stage"}, {}), ({"Artifact_Fingerprint": "sha256:" + "8" * 64}, {}), ({}, {"Iteration": "0"}), ({}, {"Iteration": "01"}), ({}, {"Artifact_Fingerprint": "nope"})):
    story = DvStory("requirements-analysis", two=False)
    story.reviewed(1, derived=[dv_said("R-01")], body=dv_report([], []))
    story.reviewed(2, derived=[dv_said("R-02")], body=dv_report([], []), change=change, request=request)
    story.add()
for workflow, reviewer in (("single-stage:requirements-analysis", RA_REVIEWER), (None, "another-reviewer")):
    story = DvStory("requirements-analysis", two=False)
    story.reviewed(1, derived=[dv_said("R-01")], body=dv_report([], []), workflow=workflow, reviewer=reviewer)
    story.add()
story = DvStory("requirements-analysis", two=False)
story.reviewed(1, derived=[dv_said("R-01")], body=dv_report([], []))
kept = story.rows[-1]
story.rows[-1] = (kept[0], kept[1].replace("**Verdict**: NOT-READY\n", "**Verdict**: NOT-READY\n**Verdict**: READY\n"))
story.add()
story.rows[-1] = (kept[0], kept[1].replace("**Verdict**: NOT-READY\n", "**Verdict**: NOT-READY\n- **Verdict**: NOT-READY\n"))
story.add()
story.rows[-1] = kept
story.rows[-2] = (story.rows[-2][0], story.rows[-2][1].replace("**Iteration**: 1\n", "**Iteration**: 1\n**Iteration**: 1\n"))
story.add()
story = DvStory("requirements-analysis", two=False)
story.reviewed(1, derived=[dv_said("R-01")], body=dv_report([], []))
story.rows.append(story.rows[-1])
story.reviewed(1, derived=[dv_said("R-02")], body=dv_report([], []))
story.rows.append(story.rows[0])
story.add()
story = DvStory("requirements-analysis", two=False)
named = story.reviewed(1, derived=[dv_said("R-01")], body=dv_report([], []))
story.records[named["path"]] += " "
story.rows[-1] = (story.rows[-1][0], story.rows[-1][1].replace("{DIGEST:" + named["path"] + "}", DV_PRINT))
story.add()

# What the sweep of mutants asked for.
# A stage with no reviewer, or with an empty one, pairs nothing; nor does a review of another stage by the same reviewer.
for reviewer in ("", None):
    story = DvStory("requirements-analysis", two=False)
    story.reviewed(1, derived=[dv_said("R-01")], body=dv_report([], []), reviewer=reviewer or "")
    story.reviewed(2, era="bare", reviewer=reviewer or "")
    story.add(reviewer=reviewer)
story = DvStory("requirements-analysis", two=False)
story.reviewed(1, derived=[dv_said("R-01")], body=dv_report([], []), stage="user-stories")
story.reviewed(1, era="bare", stage="user-stories")
story.add()
story.reviewed(1, derived=[dv_said("R-02")], body=dv_report([], []))
story.add()
# A pass that is no number as the engine writes one, in rows that agree with each other.
for passed in ("01", "0", "1x", "1 ", "+1", "1.0", "10"):
    story = DvStory("requirements-analysis", two=False)
    story.reviewed(passed, era="bare")
    story.reviewed(passed, derived=[dv_said("R-01")], body=dv_report([], []), said={"iteration": 1})
    story.add()
# What a request is kept by: its Unit, its pass and its id. All in one second of one shard, so the order is the rows'.
for per_unit, first, second in ((True, {"unit": "api"}, {"unit": "web"}), (False, {"iteration": 1}, {"iteration": 2}), (False, {}, {})):
    for era in ("record", "bare"):
        for shared in (True, False):
            story = DvStory("code-generation" if per_unit else "requirements-analysis", per_unit=per_unit, two=False)
            story.tie = 1.0
            one = story.ask(first.get("iteration", 1), first.get("unit"), era)
            given = {"Request_Id": one["Request_Id"]} if shared and era == "record" else None
            two = story.ask(second.get("iteration", 1), second.get("unit"), era, request=given)
            story.answer(one, derived=[dv_said("R-01")], body=dv_report([], []))
            story.answer(two, derived=[dv_said("R-02")], body=dv_report([], []))
            # A request answered once: what answers it again is not a review.
            story.answer(one, "READY", derived=[dv_said("R-03")], body=dv_report([], []))
            story.add(unit="api" if per_unit else None)
            story.add(unit="web" if per_unit else None)
# A verdict that says other than its request asked, with a record that agrees with the verdict.
for change, said in (({"Artifact_Fingerprint": "sha256:" + "8" * 64}, {"artifact_fingerprint": "sha256:" + "8" * 64}), ({"Request_Id": "review:" + "0" * 32}, {"request_id": "review:" + "0" * 32}),
                     ({"Reviewer": "another-reviewer"}, {"reviewer": "another-reviewer"}), ({"Unit": "web"}, {"unit": "web"}), ({"Verdict": "READY"}, {"verdict": "READY"}), ({"Verdict": "READY"}, {}), ({}, {"verdict": "READY"}),
                     ({}, {"stage": "another-stage"}), ({}, {"iteration": 2}), ({}, {})):
    story = DvStory("requirements-analysis", two=False)
    story.reviewed(1, derived=[dv_said("R-01")], body=dv_report([], []), change=change, said=said)
    story.add()
# A gate of another Unit, and a row that is no gate, with decisions that name this Unit's review or none.
for named in (True, False):
    story = DvStory("code-generation", per_unit=True, two=False)
    api = story.reviewed(1, unit="api", derived=[dv_said("R-01"), dv_said("R-02")], body=dv_report([], []))
    story.decided(story.decision("R-01", named=api if named else None, unit="api"), unit="web")
    story.decided(story.decision("R-02", "Rejected: by no gate", named=api if named else None, unit="api"), event="STAGE_COMPLETED")
    story.decided(story.decision("R-02", "Rejected: at another stage", named=api if named else None, unit="api"), stage="functional-design")
    story.add(unit="api")
    story.add(unit="web")
    story.add(unit=None)
    story.add(unit="")
# A Redo after a review that found something fixed, or gave no verdict of its own.
story = DvStory("requirements-analysis", two=False)
story.reviewed(1, derived=[dv_said("R-01", status="Resolved", resolved_by_reviewer=True, resolved_in_review=True)], body="")
story.add()
story.redone()
story.add()
story.add(unit="")
# A decision made on a review before a Redo does not stand in the list the Redo began.
story = DvStory("requirements-analysis", two=False)
first = story.reviewed(1, derived=[dv_said("R-01"), dv_said("R-02")], body=dv_report([], []))
story.decided(story.decision("R-01", named=first), story.decision("R-02", "Rejected: before the redo"))
story.redone()
story.reviewed(1, derived=[dv_said("R-01", status="Unresolved"), dv_said("R-02", status="Unresolved")], body=dv_report([], []))
story.add()
story.reviewed(2, findings=[dv_said("R-01", status="Unresolved"), dv_said("R-02", status="Unresolved")], body=dv_six(dv_row("R-01", "Unresolved"), dv_row("R-02", "Unresolved")))
story.add()
# A record whose table has no rows under a NOT-READY verdict cannot be read; under READY it can.
for verdict in ("NOT-READY", "READY"):
    for derived in (None, [dv_said("R-00", location="x > review findings table", status="Unresolved"), dv_said("R-01")], [dv_said("R-01")]):
        story = DvStory("requirements-analysis", two=False)
        story.reviewed(1, verdict, findings=[], derived=derived, body=dv_six(verdict=verdict))
        story.add()
# A record that reads, and lists the finding that stands in for a table that could not be.
story = DvStory("requirements-analysis", two=False)
story.reviewed(1, derived=[dv_said("R-01"), dv_said("R-02", status="Accepted risk")], body=dv_report([], []))
story.reviewed(2, findings=[dv_said("R-01", status="Unresolved"), dv_said("R-00", location="y > review findings table", status="Unresolved", finding="Stood in")], body=dv_six(dv_row("R-01", "Unresolved")))
story.add()
# A decision made on a review stands in the next review's list, unless that list says the finding was fixed or reopened
# since, or the finding stands in for a table that could not be read.
for kept in ({}, {"earlier_decision": "Rejected: once"}, {"status": "Resolved", "resolved_by_reviewer": True}):
    story = DvStory("requirements-analysis", two=False)
    stood = dict(location="x > review findings table", finding="Stood in", status="Unresolved")
    first = story.reviewed(1, derived=[dv_said("R-01"), dv_said("R-00", **stood)], body=dv_report([], []))
    story.decided(story.decision("R-01", named=first), story.decision("R-00", "Rejected: the table was fine", named=first, fingerprint=dv_print("R-00", **stood)))
    story.add()
    story.reviewed(2, derived=[dv_said("R-01", **dict({"status": "Unresolved"}, **kept)), dv_said("R-00", **stood)], body=dv_report([], []))
    story.add()
# A decision that names no review carries, by id, into the list an older record rewrites, at the severity the finding
# had when it was made; and the later of two on one finding is the one that carries.
for second in (None, "Rejected: the second"):
    story = DvStory("requirements-analysis", two=False)
    story.reviewed(1, derived=[dv_said("R-01", severity="Major"), dv_said("R-02", severity="Minor")], body=dv_report([], []))
    story.decided(story.decision("R-01"), story.decision("R-02", "Rejected: the first"), story.decision("R-08", "Rejected: of no finding"))
    story.add()
    story.reviewed(2, derived=[dv_said("R-01", status="Unresolved", severity="Critical"), dv_said("R-02", status="Unresolved", severity="Critical")], body=dv_report([], []))
    if second:
        story.decided(story.decision("R-02", second))
        story.reviewed(3, derived=[dv_said("R-01", status="Unresolved", severity="Critical"), dv_said("R-02", status="Unresolved", severity="Major")], body=dv_report([], []))
    story.add()
    rows = [dv_said("R-01", status="Unresolved", severity="Minor"), dv_said("R-02", status="Unresolved", severity="Minor"), dv_said("R-08", status="New")]
    story.reviewed(4, findings=rows, body=dv_six(dv_row("R-01", "Unresolved", "Minor"), dv_row("R-02", "Unresolved", "Minor"), dv_row("R-08")))
    story.add()

# A stage reviewed Unit by Unit: each Unit its own list, a gate that names one or none, and a Redo read from its paths.
for unit in ("api", "web", None):
    story = DvStory("code-generation", per_unit=True, two=False)
    api = story.reviewed(1, unit="api", derived=[dv_said("R-01"), dv_said("R-02")], body=dv_report([], []))
    web = story.reviewed(1, unit="web", derived=[dv_said("R-01", finding="Of web")], body=dv_report([], []))
    story.decided(story.decision("R-01", named=api, unit="api"), unit="api")
    story.decided(story.decision("R-02", "Rejected: for every Unit", unit="api"))
    story.decided(story.decision("R-01", "Rejected: of web", unit="web", fingerprint=dv_print("R-01", finding="Of web"), named=web), unit="web", stage="other-stage", stages="x, code-generation")
    story.add(unit=unit)
    story.add(unit=unit, pending={"body": dv_report(["R-01 | Still applies | | "], ["Major | c.md | New | Do it"])})
    story.redone(unit="api")
    story.add(unit=unit)
    story.redone(paths=[])
    story.add(unit=unit)

# Stories drawn: reviews of each shape, decisions, Redos and what gets in their way, on one shard or two.
for _ in range(110 * scale):
    per_unit = dv.random() < 0.3
    story = DvStory("code-generation" if per_unit else dv.choice(["requirements-analysis", "requirements-analysis", "intent-capture"]), per_unit=per_unit)
    units = ["api", "web"] if per_unit else [None]
    if dv.random() < 0.25:
        story.legacy(dv.choice([dv_six(dv_row("R-01"), dv_row("R-02", "Resolved")), dv_six("| R-01 | Major |\n"), "**Verdict:** READY\n"]), unit=units[0])
    passes = {unit: 0 for unit in units}
    for _ in range(dv.randint(1, 7)):
        unit = dv.choice(units)
        step = dv.random()
        if step < 0.5:
            passes[unit] += 1
            ids = [f"R-{n:02}" for n in range(1, dv.randint(1, 4) + 1)]
            shape = dv.random()
            if shape < 0.5:
                derived = []
                for found in ids:
                    status = dv.choice(["New", "Unresolved", "Resolved", "Accepted risk", "Rejected: because"])
                    marks = {key: value for key, value in (("resolved_by_reviewer", dv.choice([True, False])), ("resolved_in_review", dv.choice([True, False])), ("earlier_decision", "Accepted risk"),
                                                            ("decided_at_severity", "Minor"), ("reviewer_note", "A note"), ("introduced_in_review", dv.choice([True, False])), ("not_rechecked", True),
                                                            ("reopened_reason", "It is back"), ("related_finding_id", "R-01")) if dv.random() < 0.2}
                    derived.append(dv_said(found, status=status, severity=dv.choice(["Minor", "Major", "Critical"]), **marks))
                if dv.random() < 0.1:
                    derived.append(dv_said("R-00", location="a.md > review findings table", status="Unresolved"))
                story.reviewed(passes[unit], dv.choice(["READY", "NOT-READY"]), unit=unit, derived=derived, body=dv.choice([dv_report([], []), dv_six("| R-01 | Major |\n"), ""]), tie=dv.random() < 0.2)
            elif shape < 0.8:
                rows = [(found, dv.choice(["New", "Unresolved", "Resolved", "Accepted risk"])) for found in ids]
                body = dv.choice([dv_six(*(dv_row(found, status) for found, status in rows)), dv_six("| R-01 | Major |\n"), "prose\n"])
                story.reviewed(passes[unit], "NOT-READY", unit=unit, findings=[dv_said(found, status=status) for found, status in rows], body=body)
            elif shape < 0.9:
                story.reviewed(passes[unit], "NOT-READY", unit=unit, body="")
            else:
                story.reviewed(passes[unit], unit=unit, era=dv.choice(["bare", "record"]), answered=dv.random() < 0.5, derived=[dv_said("R-01")], change=dv.choice([{}, {"Verdict": "READY"}, {"Iteration": "9"}]))
        elif step < 0.85:
            named = dv.choice(story.named + [None, None]) if story.named else None
            decisions = [story.decision(dv.choice(["R-01", "R-02", "R-03", "R-00"]), dv.choice(["Accepted risk", "Rejected: by a person", "Reopened: it is not fixed"]), named=named, unit=unit,
                                        fingerprint=dv.choice([None, None, None, DV_PRINT]), severity=dv.choice([None, None, "Critical"])) for _ in range(dv.randint(1, 3))]
            story.decided(*decisions, event=dv.choice(["GATE_APPROVED", "GATE_REJECTED"]), unit=dv.choice([unit, None]))
        else:
            story.redone(unit=dv.choice([unit, None]), decision=dv.choice(["redo", "redo", "reuse"]))
    asked = dv.choice(units)
    story.add(unit=asked, pending=dv.choice([None, None] + [dict(pending, allowMalformed=dv.random() < 0.5) for pending in DV_PENDING[1:]]))

# The list as it is shown: to the person at a gate, in the readable copy beside a review's record, and to the next
# reviewer. A text as a cell, a text cut for a narrow cell, the three renderings, the copy, and a finding as a
# record stores it.
sh = random.Random(seed * 7919 + 40)
SH_ARTIFACT = "design/architecture.md"


def sh_add(op, **given):
    add("review_shown", op=op, **given)


for value in ("", " ", "plain", " padded ", "a|b", "|", "||", "a\\|b", "a\\\\|b", "one\ntwo", "one\r\ntwo", "one\rtwo", "one\r\r\ntwo", "one\n\ntwo", "\nlead", "trail\n", "trail\r\n", "\r\n", "\n", "\r", "a | b\nc | d",
              "\tTabbed\t", "\u00a0nbsp\u00a0", "\ufeffbom\ufeff", "\u2028line\u2028", "\u2029para\u2029", "\u0085next\u0085", "\u180emongolian\u180e", "\u3000wide\u3000", "\u200bzero\u200b", "\x0bvt\x0c", "a\u2028b", "| a |",
              "`code | pipe`", "<b>bold</b>", "😀|😀", " \n ", "a \n b", "a\n|\nb"):
    sh_add("cell", value=value)

SH_FACE = "😀"
SH_CUTS = ["", "a", "  " + "x" * 60, "\t" + "x" * 44 + "  " + "y" * 9, "x" * 45, "x" * 47, "x" * 48, "x" * 49, "x" * 50, "x" * 120, "x" * 44 + " y" + "z" * 10, "x" * 40 + "     " + "y" * 10, " " * 49, " " * 48, "x" * 44 + SH_FACE + "y" * 10, "x" * 45 + SH_FACE + "y" * 10,
           "x" * 43 + SH_FACE + "y" * 10, SH_FACE * 24, SH_FACE * 25, SH_FACE * 23 + "ab", SH_FACE * 23 + "abc", "x" + SH_FACE * 24, "é" * 48, "é" * 49, "x" * 44 + "\u00a0" + "y" * 10, "x" * 44 + "\n" + "y" * 10, "x" * 46 + "|" * 3,
           "x" * 42 + "   " + SH_FACE + "y" * 10, "x" * 44 + "\ufeff" + "y" * 9]
SH_PLACES = ["design/architecture.md > Part R-01", "a/b/ ", "a/b/\t > x", "a/ / > y", "a/b/  /", "design/architecture.md", "/abs/path/to/file.md > A > B", "///", "/", "", " > x", "a/b/ > x", "a > b/c", "no-slash > Section", "trailing/", "a//b > c", "a/b > c > d/e > f",
             "a/b >c", "a/b> c", "a/b  >  c", "a/ > / > /", "dir/" + "n" * 60 + ".md > Section", "d/" + "n" * 44 + ".md", "d/" + "n" * 45 + ".md", "d/" + "n" * 46 + ".md", "deep/" * 30 + "f.md > S", "a/b > " + "s" * 60,
             "construction/orders/design.md > " + "Section " * 6, "a\\b\\c.md > S", "a/b\n/c > d", " a/b ", "a/ b > c", "😀/😀/😀.md > 😀", "d/" + SH_FACE * 22 + "ab.md > x", "x > review findings table", "a/b/ > ", " > ", ">", "a > "]
for value in SH_CUTS + SH_PLACES:
    sh_add("short", value=value)

SH_STATUSES = ["New", "New", "Unresolved", "Unresolved", "Resolved", "Resolved", "Accepted risk", "Rejected: not a defect", "Rejected: " + "the team decided this is how the product is meant to work, and said so twice",
               "Rejected: a | b\nc", "Rejected: " + "a long | reason\nover lines " * 3, "Rejected: ", "rejected: lower", "Accepted Risk", "", "Resolved (reviewer)", "Rejected: " + "r" * 38, "Rejected: " + "r" * 39]
SH_TEXTS = ["It leaks", "The cache is never emptied | it grows", "Two\nlines", "  padded  ", "", "A long finding " * 8, "Ends with a pipe |", "😀 smiles", "Windows\r\nline", "`code`", "> quoted"]
SH_REASONS = ["It was not fixed", "", "It is | back\nagain", " ", "The person said it came back after the last release"]
SH_NOTES = ["An earlier note", "", "Noted | here\nand there", " "]
SH_EARLIER = ["Accepted risk", "Rejected: decided before", "", "Rejected: " + "long " * 12, "Rejected: a | b"]
SH_RELATED = ["R-01", "R-02", "", "R-0|4", " "]
SH_IDS = ["R-01", "R-02", "R-03", "R-10", "R-00", "legacy-1", "R-" + "9" * 50, "R|1", "R-😀"]


def sh_finding(index=None, **given):
    found = f"R-{index:02}" if index is not None and sh.random() < 0.9 else sh.choice(SH_IDS)
    finding = {"artifact": SH_ARTIFACT, "id": found, "severity": sh.choice(["Minor", "Major", "Major", "Critical", "Blocker", "", "S" * 49, "S" * 48, "Ma|jor"] if sh.random() < 0.15 else ["Minor", "Major", "Critical"]),
               "location": sh.choice(SH_PLACES) if sh.random() < 0.4 else f"{SH_ARTIFACT} > Part {found}", "finding": sh.choice(SH_TEXTS) if sh.random() < 0.5 else f"Finding {found} is wrong",
               "requiredAction": sh.choice(SH_TEXTS) if sh.random() < 0.4 else f"Fix {found}", "status": sh.choice(SH_STATUSES), "fingerprint": f"sha256:said-by-{found}"}
    for key, values in (("decidedAtSeverity", ["Minor", "Major", "Critical", "", "De|cided"]), ("reviewerNote", SH_NOTES), ("notRechecked", [True, True, False]), ("resolvedByReviewer", [True, True, False]),
                        ("resolvedInReview", [True, False]), ("earlierDecision", SH_EARLIER), ("reopenedReason", SH_REASONS), ("relatedFindingId", SH_RELATED), ("introducedInReview", [True, False])):
        if sh.random() < 0.3:
            finding[key] = sh.choice(values)
    if sh.random() < 0.1:
        finding["unit"] = "orders"
    if sh.random() < 0.12:
        # Decided by a person, and then reported fixed by a reviewer: the decision is still told.
        finding.update(status="Resolved", resolvedByReviewer=True, earlierDecision=sh.choice(SH_EARLIER))
    finding.update(given)
    return finding


def sh_unreadable(**given):
    return sh_finding(id="R-00", location=f"{SH_ARTIFACT} > review findings table", status=sh.choice(["New", "New", "Unresolved", "Resolved", "Accepted risk"]), **given)


SH_WRITTEN = ["| ID | Severity |\n|---|---|\n| R-01 | Major |", "", "one line", "trailing spaces   \n\n  indented  \nlast", "a\r\nb\r\n", "\n\n", "> already quoted\n>", "tab\t\nnbsp\u00a0\nbom\ufeff", "x\n"]


def sh_context(most=5, **given):
    findings = [sh_finding(index + 1) for index in range(sh.choice([0, 0, 1, 1, 2, 3, most]))]
    if sh.random() < 0.15:
        findings.insert(sh.randint(0, len(findings)), sh_unreadable())
    context = {"artifact": sh.choice([SH_ARTIFACT, SH_ARTIFACT, "construction/orders/code.md", "a`b.md", "two\nlines.md", ""]) if sh.random() < 0.3 else SH_ARTIFACT, "findings": findings}
    if sh.random() < 0.25:
        context["findingsText"] = sh.choice(SH_WRITTEN)
    if sh.random() < 0.3:
        context["verdict"] = sh.choice(["READY", "NOT-READY"])
    context.update(given)
    return context


SH_AUDIENCES = ["gate", "copy", "reviewer"]
# Nothing to show, one artifact with nothing found, and each mark alone, for each reader.
for audience in SH_AUDIENCES:
    sh_add("context", contexts=[], audience=audience)
    sh_add("context", contexts=[{"artifact": SH_ARTIFACT, "findings": []}], audience=audience)
    sh_add("context", contexts=[{"artifact": SH_ARTIFACT, "findings": [], "findingsText": "| ID |\n| R-01 |  "}], audience=audience)
    sh_add("context", contexts=[{"artifact": SH_ARTIFACT, "findings": [], "findingsText": ""}], audience=audience)
    sh_add("context", contexts=[{"artifact": "a.md", "findings": []}, {"artifact": "b.md", "findings": [rl_finding("R-01")]}, {"artifact": "c.md", "findings": []}], audience=audience)
    for status in SH_STATUSES:
        for marks in ({}, {"earlierDecision": "Accepted risk"}, {"earlierDecision": ""}, {"resolvedByReviewer": True}, {"resolvedByReviewer": False}, {"resolvedByReviewer": True, "earlierDecision": "Rejected: before"},
                      {"resolvedByReviewer": False, "earlierDecision": "Rejected: before"}, {"resolvedByReviewer": True, "earlierDecision": ""}, {"decidedAtSeverity": "Minor"}, {"decidedAtSeverity": ""}, {"reopenedReason": "It is back"},
                      {"reopenedReason": ""}, {"reviewerNote": "A note"}, {"reviewerNote": ""}, {"notRechecked": True}, {"notRechecked": False}, {"relatedFindingId": "R-07"}, {"relatedFindingId": ""}, {"introducedInReview": True},
                      {"resolvedInReview": True}):
            sh_add("context", contexts=[{"artifact": SH_ARTIFACT, "findings": [rl_finding("R-01", status, **marks)]}], audience=audience)
    for place in SH_PLACES + SH_CUTS:
        sh_add("context", contexts=[{"artifact": SH_ARTIFACT, "findings": [rl_finding("R-01", location=place)]}], audience=audience)
    for cut in SH_CUTS:
        sh_add("context", contexts=[{"artifact": SH_ARTIFACT, "findings": [rl_finding(cut, sh.choice(["New", "Accepted risk"]), cut)]}], audience=audience)
        sh_add("context", contexts=[{"artifact": SH_ARTIFACT, "findings": [rl_finding("R-01", cut), rl_finding("R-02", "Rejected: " + cut)]}], audience=audience)
    # The finding that stands in for a table that could not be read, and the ones that only look like it.
    for found, place in (("R-00", f"{SH_ARTIFACT} > review findings table"), ("R-00", "review findings table"), ("R-00", " > review findings table"), ("R-00", f"{SH_ARTIFACT} > review findings table "),
                         ("R-00", f"{SH_ARTIFACT} > Review findings table"), ("R-01", f"{SH_ARTIFACT} > review findings table"), ("R-00", f"{SH_ARTIFACT} >review findings table"), ("R-0", f"{SH_ARTIFACT} > review findings table")):
        for status in ("New", "Unresolved", "Resolved", "Accepted risk"):
            sh_add("context", contexts=[{"artifact": SH_ARTIFACT, "findings": [rl_finding(found, status, location=place, reopenedReason="Read it again"), rl_finding("R-02")], "findingsText": "| what | was | written |"}],
                   audience=audience)
    for written in SH_WRITTEN:
        sh_add("context", contexts=[sh_context(findingsText=written)], audience=audience)
for _ in range(scale * 60):
    sh_add("context", contexts=[sh_context() for _ in range(sh.choice([1, 1, 1, 2, 3]))], audience=sh.choice(SH_AUDIENCES))

# The readable copy: the review's text with its findings section replaced by the engine's list.
SH_BODIES = ["**Verdict:** NOT-READY\n\n### Findings\n\n| ID | Severity |\n|---|---|\n| R-01 | Major |\n\n### Notes\n\nSomething else.\n", "**Verdict:** READY\n\n### Findings\n\nNone.\n", "**Verdict:** READY\n",
             "### Findings\n\nrows\n", "### Findings", "", "\n", "\n\n### Findings\n", "text\n### Findings\nrows", "text\n\n\n### Findings\nrows", "text  \n### Findings\nrows", "### Findings  \nrows\n### Next\nkept",
             "### Findings\t\nrows\n### Next\nkept", "### Findings\u00a0\nrows", "### Findings\ufeff\nrows", "### Findings\u0085\nrows", "### Findings\u180e\nrows", "### Findings x\nrows", "### findings\nrows", "#### Findings\nrows", " ### Findings\nrows", "###  Findings\nrows",
             "## Findings\nrows", "### Findings\r\nrows\r\n### Next\r\nkept\r\n", "### Findings\rrows", "top\r\n\r\n### Findings\r\nrows", "top\n### Findings\nrows\n###Next\nnot a heading\n### Real\nkept",
             "top\n### Findings\nrows\n#### Deeper\nnot kept\n### Real\nkept", "top\n### Findings\nrows\n### \nkept", "top\n### Findings\nrows\n###\nnot a heading", "top\n### Findings\nfirst\n### Findings\nsecond",
             "### Before\ntext\n### Findings\nrows\n### After\ntext\n\n\n", "top\n### Findings\nrows\n### After   \n\n\n   \n", "top\n\n### Findings\nrows\n ### Indented\nnot kept", "   \n### Findings\nrows",
             "top\n### Findings\n### Next\nkept", "top\n### Findings\nrows\n### Next", "top \t\n", "top\n\n", "a\n### Findings\u2028\nrows", "a\n### Findings \u3000\t\nrows\n### Next\nkept\u00a0\n", "### Findings\n### Findings\n### Findings",
             "top\r\n### Findings \r\nrows\r\r\n### Next\r\n"]
for body in SH_BODIES:
    for context in ({"artifact": SH_ARTIFACT, "findings": []}, {"artifact": SH_ARTIFACT, "findings": [rl_finding("R-01"), rl_finding("R-02", "Resolved", resolvedByReviewer=True, reviewerNote="Fixed now")]},
                    {"artifact": SH_ARTIFACT, "findings": [rl_finding("R-00", location=f"{SH_ARTIFACT} > review findings table")], "findingsText": "| as | written |  \n\n"}):
        sh_add("copy", body=body, context=context)
for artifact in ("two\nlines.md", "", "**Review artifact:** x", "a\n\n**Review artifact:** b"):
    sh_add("copy", body=SH_BODIES[0], context={"artifact": artifact, "findings": [rl_finding("R-01")]})
for _ in range(scale * 30):
    body = sh.choice(SH_BODIES)
    if sh.random() < 0.4:
        parts = [sh.choice(["**Verdict:** NOT-READY", "top", "", "text  ", "### Before", "### Findings", "### Findings ", "### After", "rows", "| R-01 | Major |", "#### Deeper", "###", "### ", " ### Findings"])
                 for _ in range(sh.randint(0, 9))]
        body = sh.choice(["\n", "\n", "\r\n"]).join(parts) + sh.choice(["", "\n", "\n\n", "  "])
    sh_add("copy", body=body, context=sh_context())

# A finding as a record stores it: each mark alone, said either way, and drawn.
sh_add("record", finding=rl_finding("R-01"))
for key, values in (("decidedAtSeverity", ["Minor", ""]), ("reviewerNote", ["A note", ""]), ("notRechecked", [True, False]), ("resolvedByReviewer", [True, False]), ("resolvedInReview", [True, False]),
                    ("earlierDecision", ["Accepted risk", ""]), ("reopenedReason", ["It is back", ""]), ("relatedFindingId", ["R-02", ""]), ("introducedInReview", [True, False])):
    for value in values:
        sh_add("record", finding=rl_finding("R-01", sh.choice(SH_STATUSES), **{key: value}))
sh_add("record", finding=rl_finding("R-01", unit="orders", reviewRecord={"path": "design/reviews/review-01.json", "digest": "sha256:" + "ab" * 32}))
for _ in range(scale * 12):
    sh_add("record", finding=sh_finding(sh.randint(1, 12)))

# A cut that falls inside a surrogate pair. Upstream cuts by UTF-16 unit; the half of a character left alone reaches
# a row of the ledger as U+FFFD. The cases stand at the end, so the cases of each kind before them keep their ids.
CUT_FACE = chr(0x1F600)
for lead in (117, 118, 119, 120):
    # A demoted heading is quoted to 120 units: "# " and `lead` letters put the face across the cut, or beside it.
    add("review_text", op="demote", text="## Review\n\n**Verdict:** READY\n\n# " + "h" * (lead - 2) + CUT_FACE + " tail\n")
    add("review_text", op="demote", text="## Review\n\n**Verdict:** READY\n\n  ## " + "h" * (lead - 3) + CUT_FACE + CUT_FACE + "\n")
for lead in (197, 198, 199, 200):
    add("supplied_origin", origin={"kind": "host", "reason": "r" * lead + CUT_FACE + "s", "source": "template"})
    add("supplied_origin", origin={"kind": "host", "reason": "  " + "r" * lead + CUT_FACE * 2 + "  ", "source": "record"})

# --- guard_attempt: the attempt of a stage as a guard sees it --------------------------------------------------
# Asked of the projects the review receipts were asked of, each laid out as it was there: every state a receipt can
# be in is one an attempt is read from. What varies is what is asked (the stage's attempt or a unit's, the budget,
# the summary's coverage, a stage run by itself) and what the caller already had in hand (the receipts, the window,
# the count, what can be done with the request that waits, whether owed outputs are checked). The cases stand at
# the end, so the cases of each kind before them keep their ids.
ga = random.Random(seed * 7919 + 41)
GA_ASKED = {"unit": None, "weighed": None, "window": None, "summary": None, "budget": None, "status": "ask", "counted": None, "require": None, "single": False}


def ga_add(case, patch=None, **asked):
    unknown = set(asked) - set(GA_ASKED)
    if unknown:
        raise ValueError(f"guard_attempt: {sorted(unknown)}")
    laid = {**case, "patch": {**case["patch"], **(patch or {})}}
    add("guard_attempt", **laid, **{**GA_ASKED, **asked})


def ga_status():
    return {"iteration": ga.choice([1, 1, 2, 3]), "requestCurrent": ga.random() < 0.5, "retryable": ga.random() < 0.5, "verdictRecordable": ga.random() < 0.5,
            "replaceable": ga.random() < 0.4}


def ga_drawn(case, unit):
    asked = {"unit": unit, "budget": ga.choice([None, None, 0, 1, 2, 3]), "summary": ga.choice([None, None, None, "current", "stale", "missing"]), "single": ga.random() < 0.15}
    patch = None
    drawn = ga.random()
    if drawn < 0.08:
        asked["weighed"] = ga.choice(["none", "advisory", "adversarial"])
    elif drawn < 0.16:
        asked["status"] = ga.choice([None, ga_status(), ga_status()])
    elif drawn < 0.24:
        asked["counted"] = {"reviewer": ga.choice([RA_REVIEWER, RA_REVIEWER, "another-reviewer"]), "unit": ga.choice([None, unit, "api"]),
                            "workflow": ga.choice([None, None, f"single-stage:{case['slug']}"])}
    elif drawn < 0.30:
        asked["window"] = case["state"].replace("- **Scope**: feature\n", "- **Scope**: feature\n" + ga.choice([UNIT_MAJOR, CHECKPOINTS, ""]))
    elif drawn < 0.38:
        asked["require"] = ga.random() < 0.5
    elif drawn < 0.42:
        patch = {"reviewer": ga.choice(["", None])}
    ga_add(case, patch=patch, **asked)


for case in FR_ASKED:
    if case["units"]:
        ga_drawn(case, ga.choice(case["units"]))
        if ga.random() < 0.35:
            ga_drawn(case, ga.choice([None, "ghost"]))
    else:
        ga_drawn(case, ga.choice([None, None, None, None, "api"]))



# What the drawn asks leave untold, each written out.
def ga_case(slug, build, asks, policy=STRICT, walk="", per_unit=False, workspace=False, dag=True, patch=None, env=None):
    """A story as `fr_case` lays one, asked as each of `asks` says."""
    story = FrStory(slug, per_unit=per_unit, two=False)
    if not dag:
        del story.files[f"{RV_RECORD}/inception/units-generation/unit-of-work-dependency.md"]
    if workspace:
        story.source = {"src/a.ts": "a\n", "src/b.ts": "b\n"}
    story.row("WORKFLOW_STARTED", shard=0, at=1, Scope="feature")
    story.row("STAGE_STARTED", shard=0, at=2, Stage=slug)
    build(story)
    units = "x] units-generation — EXECUTE" if per_unit else " ] units-generation — SKIP" if workspace else None
    case = story.laid(fr_state(policy, units=units, more=walk), patch={**(patch or {}), **({"workspace_requires": True} if workspace else {})}, env=env)
    for asked in asks:
        ga_add(case, **asked)


GA_ANOTHER = {"reviewer": "another-reviewer", "unit": None, "workflow": None}
GA_BUDGETS = [{}, {"budget": 2}, {"budget": 0}]
# The class the receipts are weighed under is the stage's as the state caps it: a `NOT-READY` at the first of two
# passes ends an advisory review and waits for a repair in an adversarial one.
for override in ("advisory", "none", "adversarial", "Advisory"):
    for patch in ({}, {"review_class": "advisory"}, {"reviewer_max_iterations": 3}):
        for verdict in ("NOT-READY", "READY"):
            ga_case(RQ, lambda story: story.review(1, verdict, era="record", shard=0, at=3, answer=(0, 4)), GA_BUDGETS[:2], walk=f"- **Review Override**: {override}\n", patch=patch)
# A request dispatched again: whether that counts as its one retry rests on the request being one a verdict can be
# held to, which in a stage that writes code needs the source it was asked of.
for workspace in (False, True):
    for source in (None, "{SRC}"):
        for retried in (True, False):
            def asked_again(story):
                request = {"Stage": story.slug, "Reviewer": RA_REVIEWER, "Iteration": "1", "Artifact_Fingerprint": "{ART}", "Request_Id": "review:" + "ab" * 16, "Source_Fingerprint": source}
                story.row("REVIEW_REQUESTED", shard=0, at=3, **request)
                if retried:
                    story.row("REVIEW_REQUESTED", shard=0, at=4, **request, Retry="pending-request")

            ga_case(CG if workspace else RQ, asked_again, GA_BUDGETS[:2], workspace=workspace)
# Whether owed outputs are checked, said by the caller: a request that waits while an output the stage owes is gone.
for require in (None, True, False):
    for env in (None, {"AIDLC_SKIP_ARTIFACT_GUARD": "1"}):
        def owed_gone(story):
            story.review(1, None, era="record", shard=0, at=3)
            story.after["files"][story.path("requirements-analysis-questions")] = None

        ga_case(RQ, owed_gone, [{"require": require}, {"require": require, "status": None}], env=env)
# The recovery spent, told by the receipts alone: a verdict that answered a recovery request, made stale again, with
# a count the caller took for another reviewer.
for per_unit in (False, True):
    unit = "api" if per_unit else None

    def recovered_and_stale(story):
        story.review(1, "READY", unit=unit, era="record", shard=0, at=3, answer=(0, 4))
        story.write(unit=unit, shard=0, at=5)
        story.review(2, "READY", unit=unit, era="record", recovery=True, shard=0, at=6, answer=(0, 7))
        story.write(unit=unit, shard=0, at=8)

    def recovered(story):
        story.review(1, "READY", unit=unit, era="record", shard=0, at=3, answer=(0, 4))
        story.write(unit=unit, shard=0, at=5)
        story.review(2, "READY", unit=unit, era="record", recovery=True, shard=0, at=6, answer=(0, 7))

    for build in (recovered_and_stale, recovered):
        ga_case(FD if per_unit else RQ, build, [{"unit": unit}, {"unit": unit, "counted": GA_ANOTHER}, {"unit": unit, "counted": {**GA_ANOTHER, "reviewer": RA_REVIEWER, "unit": unit}},
                                                {"unit": None if per_unit else "api", "counted": GA_ANOTHER}], per_unit=per_unit)
# The recovery spent, told by a unit's fallen verdict alone. The source's own word for it goes back to "not spent"
# when the unit the newest reviewed source belongs to starts its bolt again; the verdict of another unit that
# answered a recovery request and fell keeps saying it.
for fallen in ("web", None):
    def fell_before_a_bolt(story):
        story.review(1, "READY", unit="api", era="record", source="{SRC}", shard=0, at=3, answer=(0, 4))
        story.review(1, "READY", unit=fallen, era="record", shard=0, at=5, answer=(0, 6))
        story.review(2, "READY", unit=fallen, era="record", recovery=True, shard=0, at=7, answer=(0, 8))
        story.edit(fallen or "web")
        story.row("BOLT_STARTED", shard=0, at=9, Bolt_names="api")

    # (The stage itself has receipts in a stage that runs for each unit only while no dependency document says
    # which units there are.)
    for dag in (True, False):
        ga_case(FD, fell_before_a_bolt, [{"unit": fallen, "counted": GA_ANOTHER}, {"unit": fallen}, {"unit": "api", "counted": GA_ANOTHER}], per_unit=True, dag=dag)
# The units a stage's review is of when no dependency document names them: the ones whose bolt is merged.
for rows in ([("BOLT_STARTED", {"Bolt_names": "api"}), ("BOLT_COMPLETED", {"Bolt_names": "api"})], [("BOLT_STARTED", {"Bolt_names": "api"})], []):
    for art in (None, "{ART:api}"):
        def merged_stand_in(story):
            for at, (event, fields) in enumerate(rows):
                story.row(event, shard=0, at=3 + at, **fields)
            story.review(1, None, era="record", art=art, shard=0, at=6)

        ga_case(FD, merged_stand_in, [{}, {"unit": "api"}, {"require": False}], per_unit=True, dag=False)
# A repair the reviewer asked for is not a request to make again, whatever the caller says of the pass.
GA_TWO_PASSES = {"review_class": "adversarial", "reviewer_max_iterations": 2}
for replaceable in (True, False):
    status = {"iteration": 1, "requestCurrent": False, "retryable": True, "verdictRecordable": True, "replaceable": replaceable}
    ga_case(RQ, lambda story: story.review(1, "NOT-READY", era="record", shard=0, at=3, answer=(0, 4)), [{"status": status}, {"status": {**status, "iteration": 2}}, {}], patch=GA_TWO_PASSES)
    # (And a request that waits is made again at its pass when it can never finish, and waits when it can.)
    ga_case(RQ, lambda story: story.review(1, None, era="record", shard=0, at=3), [{"status": status}, {"status": {**status, "iteration": 2}}, {"status": None}, {}])
# A unit that starts again a step it had finished has the stage's passes again: the budget counts the requests since,
# and the next request is still numbered after every one of the attempt.
for walk in (UNIT_MAJOR, CHECKPOINTS, ""):
    for verdict in ("READY", None):
        def started_again(story):
            story.review(1, verdict, unit="api", era="record", shard=0, at=3, answer=(0, 4))
            story.row("UNIT_COMPLETED", shard=0, at=5, Stage=FD, Unit="api")
            story.row("UNIT_STARTED", shard=0, at=6, Stage=FD, Unit="api")

        ga_case(FD, started_again, [{"unit": "api", "budget": 2}, {"unit": "web", "budget": 2}, {"budget": 2}], walk=walk, per_unit=True)


# --- guard_series: the series of a guard's refusals, and the question that renders one -----------------------------
# A project with a ledger, the refusal a guard would give (the inputs of `guard_refusal`), and steps: each views the
# series, records the refusal, leaves its question for the next step, or prints it, after rows the step appends. The
# cases stand at the end, so the cases of each kind before them keep their ids.
gs = random.Random(seed * 7919 + 42)
GS_SHARDS = ["laptop-abc123.md", "ci-def456.md"]
GS_HEAD = "# AI-DLC Audit Log\n"
GS_OPS = ["record"] * 6 + ["view", "viewed", "leave", "output", "output"]


def gs_row(at, event, **fields):
    return se_row(0, at, event, **fields)[1]


def gs_add(stage, steps, rows=(), state=None, prior=None, code="REVIEW_EVIDENCE_MISSING", unit=None, attempt=None, resources=(), project=None, unattended=False, fence=None,
           fence_switch=None, isolated=None, shards=None, message=None):
    add("guard_series", files=dict(RV_ACTIVE), state=gr_state(stage, " ") if state is None else state,
        shards={GS_SHARDS[0]: GS_HEAD + "".join(rows)} if shards is None else shards, prior=prior, code=code, blocked="approve", stage=stage, unit=unit, project=project,
        invariant="A stage is approved on current evidence.", message=f"Refusing to approve \"{stage}\": the evidence is not current." if message is None else message,
        attempt=gr_attempt() if attempt is None else attempt, unattended=unattended, fence=fence, fence_switch=fence_switch, isolated=isolated, resources=list(resources), steps=steps)


def gs_boundary(at, stage, unit):
    drawn = gs.random()
    other = gs.choice(["intent-capture", "nfr-design"])
    if drawn < 0.2:
        return gs_row(at, gs.choice(["SESSION_STARTED", "SESSION_RESUMED"]))
    if drawn < 0.3:
        return gs_row(at, gs.choice(["WORKFLOW_STARTED", "STAGE_JUMPED"]), Stage=gs.choice([stage, other]))
    if drawn < 0.6:
        stages = gs.choice([{"Stage": stage}, {"Stage": other}, {"Gate_Stages": f"{other}, {stage}"}, {"Gate_Stages": other, "Stage": stage}, {"Stage": f" {stage} "}, {}])
        return gs_row(at, gs.choice(["GATE_REJECTED", "GATE_REJECTED", "GATE_APPROVED"]), **stages, Unit=gs.choice([None, None, unit, "api", "web"]))
    if drawn < 0.8:
        return gs_row(at, "BOLT_STARTED", Bolt_names=gs.choice(["api", "web", "api, web", " web ,api", "", "apiary"]))
    return gs_row(at, gs.choice(["ARTIFACT_CREATED", "STAGE_STARTED", "REVIEW_REQUESTED", "BOLT_COMPLETED"]), Stage=stage, Unit=unit)


def gs_attempt():
    attempt = gr_random_attempt()
    if gs.random() < 0.6:
        attempt["floor"] = gs.choice(["", "STAGE_STARTED:2026-01-05T10:00:02Z:laptop-abc123.md:1", "WORKFLOW_STARTED:2026-01-05T10:00:01Z:ci-def456.md:0"])
    return attempt


GS_RESOURCES = [[], ["source:none", "stage-review:none", "unit-review:none"], ["source:sha256:" + "a" * 64, "stage-review:2", "unit-review:1"], ["b", "a", "B", "é", "a"]]
GS_PRIORS = [
    "not a record", "", "[]", "{}", '{"version": 2}', "null",
    json.dumps({"version": 1, "stateSignature": "s", "signature": "g", "count": 3, "codes": ["A"], "resetToken": "", "refusal": {}, "updatedAt": "then"}),
    json.dumps({"version": 1, "stateSignature": "s", "signature": "g", "count": 0, "codes": ["A"], "resetToken": "", "refusal": {}, "updatedAt": "then"}),
    json.dumps({"version": 1, "stateSignature": "s", "signature": "g", "count": 1.5, "codes": ["A"], "resetToken": "", "refusal": {}, "updatedAt": "then"}),
    json.dumps({"version": 1, "stateSignature": "s", "signature": "g", "count": "1", "codes": ["A"], "resetToken": "", "refusal": {}, "updatedAt": "then"}),
    json.dumps({"version": 1, "stateSignature": "s", "signature": "g", "count": 1, "codes": [1], "resetToken": "", "refusal": {}, "updatedAt": "then"}),
    json.dumps({"version": 1, "stateSignature": "s", "signature": "g", "count": 1, "codes": "A", "resetToken": "", "refusal": {}, "updatedAt": "then"}),
    json.dumps({"version": 1, "stateSignature": "s", "signature": "g", "count": 1, "codes": [], "resetToken": "", "refusal": [], "updatedAt": "then"}),
    json.dumps({"version": 1, "stateSignature": "s", "signature": "g", "count": 1, "codes": [], "resetToken": "", "refusal": {}, "updatedAt": 5}),
    json.dumps({"version": 1, "stateSignature": "s", "signature": "g", "count": 1, "codes": [], "resetToken": "", "refusal": {}, "updatedAt": "then", "pendingAsk": None}),
    json.dumps({"version": 1, "stateSignature": "s", "signature": "g", "count": 1, "codes": [], "resetToken": "", "refusal": {}, "updatedAt": "then", "pendingAsk": {}, "pendingApproval": 5}),
    json.dumps({"version": 1, "stateSignature": "s", "signature": "g", "count": 1, "codes": [], "resetToken": "", "refusal": {}, "updatedAt": "then", "pendingAsk": {}, "pendingApproval": "x"}),
    json.dumps({"version": 1, "stateSignature": 1, "signature": "g", "count": 1, "codes": [], "resetToken": "", "refusal": {}, "updatedAt": "then"}),
    json.dumps({"version": 1, "stateSignature": "s", "signature": None, "count": 1, "codes": [], "resetToken": "", "refusal": {}, "updatedAt": "then"}),
    json.dumps({"version": 1, "stateSignature": "s", "signature": "g", "count": 1, "codes": [], "resetToken": 0, "refusal": {}, "updatedAt": "then"}),
    json.dumps({"version": "1", "stateSignature": "s", "signature": "g", "count": 1, "codes": [], "resetToken": "", "refusal": {}, "updatedAt": "then"}),
]

for _ in range(70 * scale):
    stage = gs.choice(GR_STAGES)
    unit = gs.choice([None, None, "api", "web", ""])
    more = "".join(f"- [{gs.choice(GR_MARKS)}] {other} — EXECUTE\n" for other in gs.sample(["functional-design", "nfr-design", "code-generation"], gs.randint(0, 2)) if other != stage)
    state = gr_state(stage, gs.choice(GR_MARKS + [None]), "EXECUTE", gs.choice(["feature", "feature", "mvp", "bugfix"]), gr_fields(), more)
    clock = [0]

    def tick():
        clock[0] += gs.choice([0, 1, 1, 2])
        return clock[0]

    shards = {}
    if gs.random() < 0.6:
        for _ in range(gs.randint(1, 4)):
            name = gs.choice(GS_SHARDS[:1] * 3 + GS_SHARDS[1:])
            shards[name] = shards.get(name, GS_HEAD) + gs_boundary(tick(), stage, unit)
    else:
        shards[GS_SHARDS[0]] = GS_HEAD
    steps = []
    for _ in range(gs.randint(1, 6)):
        step = {"op": gs.choice(GS_OPS)}
        if gs.random() < 0.2:
            step["code"] = gs.choice(GR_CODES)
        if gs.random() < 0.12:
            step["attempt"] = gs_attempt()
        if gs.random() < 0.12:
            step["resources"] = gs.choice(GS_RESOURCES)
        if gs.random() < 0.18:
            step["rows"] = {gs.choice(GS_SHARDS): gs_boundary(tick(), stage, unit)}
        steps.append(step)
    gs_add(stage, steps, state=state, prior=gs.choice(GS_PRIORS) if gs.random() < 0.12 else None, code=gs.choice(GR_CODES), unit=unit, attempt=gs_attempt(), resources=gs.choice(GS_RESOURCES),
           project=gs.choice([None, "/work/project"]), unattended=gs.random() < 0.1, fence=gs.choice(GR_FENCES), fence_switch=gs.choice([None, None, "offer", "withhold"]), shards=shards)

# The four questions, each asked four times over: the conductor's own work first and the person after; the person
# from the first; and nothing to do, which past the cap names the series to report.
GS_FOUR = [{"op": "record"}] * 4
GS_NONE = dict(stage="code-generation", code="SOURCE_STALE", fence_switch="withhold", project="/work/my project",
               state=gr_state("code-generation", None, fields={"Construction Iteration": " unit-major "}, more="- [?] functional-design — EXECUTE\n- [x] nfr-design — EXECUTE\n"),
               attempt=gr_attempt(recovery="spent", summaryCoverage="stale", reviewBudget={"used": 1, "limit": 1}))
GS_OWN = dict(stage="functional-design", code="SOURCE_STALE", unit="web", fence_switch="offer", project="/work/project",
              state=gr_state("functional-design", " ", fields={"Construction Iteration": " unit-major ", "Unit Ownership": "solo"}),
              attempt=gr_attempt(summaryCoverage="missing", reviewCoverage="stale", repairReview={"iteration": 2}))
GS_BOTH = dict(stage="build-and-test", code="SUMMARY_EVIDENCE_MISSING", unattended=True, fence="reviewer-scope", project="/work/project",
               state=gr_state("build-and-test", "-", scope="mvp", fields={"Construction Iteration": "stage-major"}),
               attempt=gr_attempt(recovery="pending", reviewCoverage="missing", sourceCoverage="stale"))
GS_THEIRS = dict(stage="requirements-analysis")
for given in (GS_NONE, GS_OWN, GS_BOTH, GS_THEIRS):
    for rows in ((), (gs_row(1, "SESSION_STARTED"),)):
        gs_add(steps=GS_FOUR, rows=rows, **given)
        gs_add(steps=[{"op": "view"}, {"op": "viewed"}, {"op": "record"}, {"op": "view"}, {"op": "viewed"}, {"op": "output"}, {"op": "leave"}, {"op": "viewed"}], rows=rows, **given)
        # Another code on the same state joins the series' codes; back to the first, the series is the joined one.
        gs_add(steps=[{"op": "record"}, {"op": "record", "code": "X"}, {"op": "record"}, {"op": "record", "code": "A"}, {"op": "record", "code": "X"}], rows=rows, **given)
        # What moves the state starts the series again: the attempt, a resource, a boundary.
        gs_add(steps=[{"op": "record"}, {"op": "record", "attempt": {**given.get("attempt", gr_attempt()), "floor": "x"}}, {"op": "record"}, {"op": "record", "resources": ["source:1"]},
                      {"op": "record", "resources": ["source:1"]}, {"op": "record", "rows": {GS_SHARDS[0]: gs_row(9, "SESSION_RESUMED")}}, {"op": "record"}], rows=rows, **given)
    # A message with nothing in it, and one with space around it, in the terminal question's detail.
    for message in ("", "  \n", "  It stopped.  "):
        gs_add(steps=GS_FOUR[:2], message=message, **given)
    for prior in GS_PRIORS:
        gs_add(steps=[{"op": "viewed"}, {"op": "record"}], prior=prior, **given)
# A record that does not read as one is a series that starts again. The record is one the series itself wrote, with a
# field set or taken away by hand: only so are its signatures the series' own, and what is told is the reading.
GS_SPOILED = [{"edit": {"count": 0}}, {"edit": {"count": 1.5}}, {"edit": {"count": "1"}}, {"edit": {"count": 7}}, {"edit": {"count": -1}}, {"drop": ["count"]},
              {"edit": {"codes": ["REVIEW_EVIDENCE_MISSING", 1]}}, {"edit": {"codes": "REVIEW_EVIDENCE_MISSING"}}, {"edit": {"codes": ["REVIEW_EVIDENCE_MISSING", "REVIEW_EVIDENCE_MISSING"]}},
              {"drop": ["codes"]}, {"edit": {"updatedAt": 5}}, {"drop": ["updatedAt"]}, {"edit": {"refusal": []}}, {"edit": {"refusal": "x"}}, {"drop": ["refusal"]},
              {"edit": {"pendingAsk": None}}, {"edit": {"pendingAsk": {}}}, {"edit": {"pendingAsk": []}}, {"edit": {"pendingApproval": 5}}, {"edit": {"pendingApproval": "x"}},
              {"edit": {"pendingApproval": None}}, {"edit": {"version": 2}}, {"edit": {"version": "1"}}, {"drop": ["version"]}, {"edit": {"stateSignature": 1}}, {"drop": ["stateSignature"]},
              {"edit": {"signature": "x"}}, {"edit": {"signature": None}}, {"edit": {"resetToken": "x"}}, {"edit": {"resetToken": 0}}, {"drop": ["resetToken"]}, {"edit": {"more": 1}}]
for spoiled in GS_SPOILED:
    for op in ("viewed", "record"):
        gs_add("requirements-analysis", [{"op": "record"}, {"op": op, **spoiled}, {"op": "viewed"}])
    # (And where the codes of a series are joined: a record of another boundary gives none of its own.)
    gs_add("requirements-analysis", [{"op": "record"}, {"op": "record", "code": "X"}, {"op": "record", "code": "X", **spoiled}, {"op": "viewed"}])
# The boundary of a series: the latest of the rows that start a new situation, for this stage and this unit.
for unit in (None, "api"):
    for event, fields in (("SESSION_STARTED", {}), ("SESSION_RESUMED", {}), ("WORKFLOW_STARTED", {}), ("STAGE_JUMPED", {}), ("STAGE_STARTED", {"Stage": "requirements-analysis"}),
                          ("GATE_REJECTED", {"Stage": "requirements-analysis"}), ("GATE_REJECTED", {"Stage": "intent-capture"}), ("GATE_REJECTED", {}),
                          ("GATE_REJECTED", {"Gate_Stages": "intent-capture, requirements-analysis"}), ("GATE_REJECTED", {"Gate_Stages": "intent-capture", "Stage": "requirements-analysis"}),
                          ("GATE_REJECTED", {"Stage": "requirements-analysis", "Unit": "api"}), ("GATE_REJECTED", {"Stage": "requirements-analysis", "Unit": "web"}),
                          ("GATE_APPROVED", {"Stage": "requirements-analysis"}), ("GATE_APPROVED", {"Stage": "requirements-analysis", "Unit": "api"}),
                          ("GATE_APPROVED", {"Stage": "requirements-analysis", "Unit": "web"}), ("GATE_APPROVED", {"Stage": "intent-capture"}),
                          ("BOLT_STARTED", {"Bolt_names": "api"}), ("BOLT_STARTED", {"Bolt_names": "web, api"}), ("BOLT_STARTED", {"Bolt_names": "web"}), ("BOLT_STARTED", {}),
                          ("BOLT_COMPLETED", {"Bolt_names": "api"})):
        gs_add("requirements-analysis", [{"op": "leave"}, {"op": "record", "rows": {GS_SHARDS[0]: gs_row(5, event, **fields)}}, {"op": "leave"}], unit=unit)
    # The latest of two, in one shard and across two, at one instant and at two.
    for first, second in (((0, 3), (0, 4)), ((0, 4), (1, 3)), ((0, 3), (1, 3)), ((1, 3), (0, 3)), ((1, 5), (0, 4))):
        shards = {name: GS_HEAD for name in GS_SHARDS}
        for (shard, at), event in zip((first, second), ("SESSION_STARTED", "GATE_APPROVED")):
            shards[GS_SHARDS[shard]] += gs_row(at, event, Stage="requirements-analysis") + gs_row(at, "SESSION_RESUMED" if event == "GATE_APPROVED" else "GATE_APPROVED", Stage="requirements-analysis")
        gs_add("requirements-analysis", [{"op": "leave"}, {"op": "record"}], unit=unit, shards=shards)

# A unit's own source: the path of a claim as its manifest keeps it, what its claims cover of a listing, the text and
# the fingerprint of that part, and the text read back. (Its own stream: the listing helpers above draw from `rng`.)
us = random.Random(seed * 7919 + 43)
US_PATHS = ["src/a.ts", "src/lib/", "./src/./a.ts", "src//a.ts", "src/", "/", "./", ".", "", "..", "a/../b", "a/..", "../a", "a/...", "..a/b", "/abs", "C:/a", "c:/a", "C:a", "1:/a", "C:\\a", "a\\b",
            "a*", "a?b", "*", "app/[id]/page.tsx", "{a,b}.ts", "a b/ c ", " ", "a\x00b", "\x00", "é/ü.rs", "😀/", "a/./", "a/.//", ".hidden/", ".git/config", "a/.", "a//", "//a", "a\tb", "a\nb/", "Ç:/a",
            "focus/x", ".focus/x", "src/A.ts", "x/" + "y/" * 6 + "z"]
for path in US_PATHS:
    add("unit_source_path", path=path)
US_PARTS = ["a", "b", "src", "lib", ".", "..", "", "*", "?", "[id]", "\\", "C:", " ", "é", "\x00", "...", ".a"]
for _ in range(40 * scale):
    add("unit_source_path", path="/".join(us.choice(US_PARTS) for _ in range(us.randint(1, 5))) + us.choice(["", "", "/", "//"]))


def us_oid():
    return "".join(us.choice(SL_HEX) for _ in range(us.choice([40, 40, 64])))


def us_sha():
    return "".join(us.choice(SL_HEX) for _ in range(64))


US_REPOS = ["", "", "", "api", "web-app"]
US_FILES = ["src/a.ts", "src/b.ts", "src/lib/c.ts", "src/lib/deep/d.ts", "src/library.ts", "README.md", "srcx/e.ts", "a\tb", "é/ü.rs", "lib/f.ts", "src/A.ts", "Z", "src"]
US_FOLDERS = ["src/", "src/lib/", "src/lib/deep/", "lib/", "é/", "", "src/lib", "sr"]


def us_entry(wild=0.0):
    oid = us_oid()
    if us.random() < wild:
        return us.choice(["100644  " + oid, oid.upper(), "", "100644", oid[:-1], "100644 " + oid + " "])
    return us.choice(SL_MODES) + " " + oid if us.random() < 0.75 else oid


def us_listing(count, wild=0.0):
    seen, listing = set(), []
    while len(listing) < count:
        key = us.choice(US_REPOS) + "\x00" + us.choice(US_FILES)
        if us.random() < wild:
            key = us.choice(["src/a.ts", "\x00", "a b\x00c", "api\x00src\x00a", ""])
        if key in seen:
            continue
        seen.add(key)
        listing.append([key, us_entry(wild)])
    return listing


def us_model(listing):
    keys = [key for key, _ in listing]
    claims = [key for key in keys if us.random() < 0.4] + [us.choice(US_REPOS) + "\x00" + us.choice(US_FILES) for _ in range(us.randint(0, 2))]
    prefixes = [us.choice(US_REPOS) + "\x00" + us.choice(US_FOLDERS) for _ in range(us.randint(0, 3))]
    us.shuffle(claims)
    return claims, prefixes


add("unit_source", listing=[], claims=[], prefixes=[], sha=us_sha())
add("unit_source", listing=[], claims=[], prefixes=[], sha="")
for _ in range(60 * scale):
    listing = us_listing(us.randint(0, 8))
    claims, prefixes = us_model(listing)
    add("unit_source", listing=listing, claims=claims, prefixes=prefixes, sha=us_sha())
# Everything claimed, by one folder of the root and by none; a claim listed twice.
for _ in range(6 * scale):
    listing = us_listing(us.randint(1, 6))
    add("unit_source", listing=listing, claims=[], prefixes=[repo + "\x00" for repo in US_REPOS[2:]], sha=us_sha())
    add("unit_source", listing=listing, claims=[listing[0][0], listing[0][0]], prefixes=["\x00src/", "\x00src/"], sha=us_sha())
# A manifest hash that is not one; keys and entries a listing cannot be written with, claimed and not.
for sha in ["", "nope", "A" * 64, "a" * 63, "a" * 65, "g" * 64, " " + "a" * 64, "a" * 64 + "\n", "ａ" * 64]:
    listing = us_listing(us.randint(0, 3))
    add("unit_source", listing=listing, claims=[key for key, _ in listing], prefixes=[], sha=sha)
for _ in range(20 * scale):
    listing = us_listing(us.randint(1, 5), wild=0.3)
    claims, prefixes = us_model(listing)
    add("unit_source", listing=listing, claims=claims + ([key for key, _ in listing] if us.random() < 0.5 else []), prefixes=prefixes, sha=us_sha())
# What was recorded over raw line endings: of the manifest, of a claimed file, of one that is not claimed, of both; a
# raw form that is no entry; and a raw form that is the current one.
for _ in range(20 * scale):
    listing = us_listing(us.randint(1, 5))
    claims, prefixes = us_model(listing)
    sha = us_sha()
    remember = []
    if us.random() < 0.5:
        remember.append([us_sha(), sha])
    for key, entry in listing:
        roll = us.random()
        if roll < 0.3:
            remember.append([entry.rsplit(" ", 1)[0][:-len(entry.split(" ")[-1])] + us_oid() if " " in entry else us_oid(), entry])
        elif roll < 0.36:
            remember.append([us.choice(["", "zz", "100644", entry.upper()]), entry])
        elif roll < 0.4:
            remember.append([entry, entry])
    add("unit_source", listing=listing, claims=claims + [listing[0][0]], prefixes=prefixes, sha=sha, remember=remember)
# The text read back, when it is not what was written: a header that is none, no line feed, a row that is none.
for _ in range(10 * scale):
    listing = us_listing(us.randint(0, 4))
    sha = us_sha()
    rows = "".join(f"{key.split(chr(0))[0]}\t{key.split(chr(0))[1]}\t" + entry.replace(" ", "\t") + "\n" for key, entry in listing)
    for text in [f"manifest\t{sha}\t-\n{rows}", f"manifest\t{sha}\t-", f"manifest\t{sha}\t-\n{rows}"[:-1] if rows else "x", f"manifest\t{sha.upper()}\t-\n{rows}", f"manifest\t{sha}\t\n{rows}",
                 f"manifest {sha} -\n{rows}", f"\nmanifest\t{sha}\t-\n{rows}", f"manifest\t{sha}\t-\r\n{rows}", f"manifest\t{sha}\t-\n{rows}x\n", f"manifest\t{sha}\t-\n\n{rows}",
                 f"Manifest\t{sha}\t-\n{rows}", f"manifest\t{sha[:-1]}\t-\n{rows}", f"manifest\t{sha}\t-\n{rows}{rows}", "", "\n", f"manifest\t{sha}\t-\n\ta\x00b\t{'a' * 40}\n"]:
        add("unit_source", listing=[], claims=[], prefixes=[], sha=sha, text=text)

# --- unit_manifest: a unit's source manifest, read and weighed against git -----------------------------------------
# A project of the case's own: the record of one piece of work (its state file and its row in the registry, with the
# repositories it records), the manifest under `construction/<unit>/<stage>/`, and the source around it, in git
# repositories made and committed in the case. What git ignores, what HEAD tracks, what a folder holds and where a
# link leads are what is weighed.
um = random.Random(seed * 7919 + 44)
UM_SPACE = "aidlc/spaces/default/intents"
UM_REC = f"{UM_SPACE}/rec-1a2b3c4d"
UM_STATE = SE_STATE
UM_STAGE = "code-generation"
UM_UNIT = "unit-a"


def um_manifest(writes, stage=UM_STAGE, unit=UM_UNIT, **extra):
    return json.dumps({"stage": stage, "unit": unit, "version": 1, "writes": writes, **extra})


def um_case(manifest, files=None, repos=None, git=None, links=None, remove=None, later=None, stage=UM_STAGE, unit=UM_UNIT,
            at=None, state=True, row=True):
    laid = {}
    if state:
        laid[f"{UM_REC}/aidlc-state.md"] = UM_STATE
    if row:
        entry = {"uuid": "1a2b3c4d-0000-4000-8000-000000000000", "slug": "rec", "dirName": "rec-1a2b3c4d", "status": "in-flight"}
        if repos is not None:
            entry["repos"] = repos
        laid[f"{UM_SPACE}/intents.json"] = json.dumps([entry])
    if manifest is not None:
        where_unit, where_stage = at or (unit, stage)
        laid[f"{UM_REC}/construction/{where_unit}/{where_stage}/source-manifest.json"] = manifest
    laid.update(files or {})
    fields = {"stage": stage, "unit": unit, "files": laid, "git": git or []}
    if links:
        fields["links"] = links
    if remove:
        fields["remove"] = remove
    if later:
        fields["later"] = later
    add("unit_manifest", **fields)


UM_GIT = [{"dir": ""}]
UM_SOURCE = {
    "src/a.ts": "export const a = 1;\n",
    "src/lib/b.ts": "export const b = 2;\n",
    "src/lib/deep/c.ts": "export const c = 3;\n",
    "src/app/[id]/page.tsx": "export default 1;\n",
    "docs/readme.md": "# Docs\n",
    "gen/out.js": "1;\n",
    "logs/x.log": "x\n",
    ".gitignore": "gen/\n*.log\n!keep.log\nsecret.ts\n",
    "src/secret.ts": "s\n",
    "keep.log": "k\n",
}

# The arguments, and a record that does not resolve or holds no manifest.
for stage in ["Code-generation", "", "1-x", "code_generation", "code-generation-2", "c"]:
    um_case(um_manifest([{"path": "src/a.ts"}], stage=stage), stage=stage)
for unit in ["", "-a", "a/b", "a b", "u" * 80, "ü", "Unit.A_1", ".a"]:
    um_case(um_manifest([{"path": "src/a.ts"}], unit=unit), unit=unit)
um_case(um_manifest([{"path": "src/a.ts"}]), state=False, row=False)
um_case(um_manifest([{"path": "src/a.ts"}]), state=False)
um_case(None)
um_case(um_manifest([{"path": "src/a.ts"}]), at=("unit-b", UM_STAGE))
um_case(um_manifest([{"path": "src/a.ts"}]), at=(UM_UNIT, "functional-design"))
um_case(None, files={f"{UM_REC}/construction/{UM_UNIT}/{UM_STAGE}/source-manifest.json": None})

# The manifest's own shape.
for text in ["", "{", "nope", "[]", "null", "\"x\"", "1", "true", "[{}]", "{\"stage\":\"code-generation\"", "\ufeff" + um_manifest([]),
             um_manifest([]) + "\n", um_manifest([]).replace(",", ",\r\n"), json.dumps({"writes": [], "version": 1, "unit": UM_UNIT, "stage": UM_STAGE}),
             json.dumps({"stage": UM_STAGE, "unit": UM_UNIT, "version": 1, "writes": [], "extra": 1}),
             json.dumps({"zeta": 0, "stage": UM_STAGE, "Alpha": 1, "unit": UM_UNIT, "_": 2, "version": 1, "writes": [], "beta": 3}),
             json.dumps({"stage": "functional-design", "unit": UM_UNIT, "version": 1, "writes": []}),
             json.dumps({"stage": UM_STAGE, "unit": "unit-b", "version": 1, "writes": []}),
             json.dumps({"unit": UM_UNIT, "version": 1, "writes": []}),
             json.dumps({"stage": UM_STAGE, "version": 1, "writes": []}),
             json.dumps({"stage": UM_STAGE, "unit": UM_UNIT, "writes": []}),
             json.dumps({"stage": UM_STAGE, "unit": UM_UNIT, "version": 2, "writes": []}),
             json.dumps({"stage": UM_STAGE, "unit": UM_UNIT, "version": "1", "writes": []}),
             json.dumps({"stage": UM_STAGE, "unit": UM_UNIT, "version": 1.0, "writes": []}).replace("1.0", "1.0"),
             json.dumps({"stage": UM_STAGE, "unit": UM_UNIT, "version": 1, "writes": []}).replace("1,", "1e0,"),
             json.dumps({"stage": UM_STAGE, "unit": UM_UNIT, "version": 1}),
             json.dumps({"stage": UM_STAGE, "unit": UM_UNIT, "version": 1, "writes": {}}),
             json.dumps({"stage": UM_STAGE, "unit": UM_UNIT, "version": 1, "writes": "src/a.ts"}),
             json.dumps({"stage": UM_STAGE, "unit": UM_UNIT, "version": 1, "writes": None}),
             "{\"stage\":\"code-generation\",\"unit\":\"unit-a\",\"version\":1,\"writes\":[],\"writes\":[{\"path\":\"src/a.ts\"}]}",
             "{\"stage\":\"x\",\"stage\":\"code-generation\",\"unit\":\"unit-a\",\"version\":1,\"writes\":[]}",
             "{\"stage\":\"code-generation\",\"unit\":\"unit-a\",\"version\":1,\"writes\":[],\"__proto__\":1}",
             "{\"stage\":\"code-generation\",\"unit\":\"unit-a\",\"version\":1,\"writes\":[],\"2\":1,\"10\":2,\"b\":3}"]:
    um_case(text, files=UM_SOURCE, git=UM_GIT)

# One write at a time, in a project of one repository.
UM_ONE = [
    1, None, "src/a.ts", [], {}, {"path": 1}, {"path": None}, {"repo": "api"}, {"path": "src/a.ts", "repo": 1},
    {"path": "src/a.ts", "repo": None}, {"path": "src/a.ts", "extra": 1}, {"path": "src/a.ts", "z": 1, "a": 2, "repo": "api"},
    {"path": "src/a.ts", "repo": ""}, {"path": "src/a.ts", "repo": "."}, {"path": "src/a.ts", "repo": "a/b"}, {"path": "src/a.ts", "repo": "api"},
    {"path": ""}, {"path": "/src/a.ts"}, {"path": "C:/src"}, {"path": "src\\\\a.ts"}, {"path": "src/a\u0000.ts"}, {"path": "src/*.ts"},
    {"path": "src/a?.ts"}, {"path": "src/../a.ts"}, {"path": ".."}, {"path": "./"}, {"path": "."}, {"path": "//"},
    {"path": "src/a.ts"}, {"path": "./src//a.ts"}, {"path": "src/lib/"}, {"path": "src/lib"}, {"path": "src/lib//"}, {"path": "src/nope.ts"},
    {"path": "src/nope/"}, {"path": "src/app/[id]/page.tsx"}, {"path": "src/app/[id]/"}, {"path": "src/app/{x}.ts"},
    {"path": "gen/out.js"}, {"path": "gen/"}, {"path": "gen"}, {"path": "logs/x.log"}, {"path": "logs/"}, {"path": "keep.log"},
    {"path": "src/secret.ts"}, {"path": "src/"}, {"path": ".gitignore"}, {"path": "docs/"}, {"path": "docs/readme.md"}, {"path": "new/file.ts"},
    {"path": "aidlc/x.md"}, {"path": "aidlc/"}, {"path": "aidlc"}, {"path": ".aidlc/x"}, {"path": ".aidlc/"}, {"path": "aidlc.settings.json"},
    {"path": "aidlc.settings.local.json"}, {"path": "aidlc.settings.json/"}, {"path": "src/aidlc/x.ts"}, {"path": ".claude/settings.json"},
    {"path": "pkg/aidlc/spaces/s/intents/r/.aidlc-engine/x"}, {"path": "pkg/aidlc/spaces/s/intents/r/.aidlc-sensors/"},
    {"path": "pkg/aidlc/spaces/s/intents/.aidlc-engine/x"}, {"path": "aidlc/spaces/s/intents/r/x/.aidlc-engine"},
    {"path": "node_modules/x.js"}, {"path": ".git/config"}, {"path": ".git/"},
]
for write in UM_ONE:
    um_case(um_manifest([write]), files=UM_SOURCE, git=UM_GIT)
    um_case(um_manifest([write]), files=UM_SOURCE)

# Several writes: duplicates, the order the folders are kept in, a folder and its file, and a refusal after a claim.
for writes in [
    [{"path": "src/a.ts"}, {"path": "./src/a.ts"}], [{"path": "src/lib/"}, {"path": "src/lib//"}], [{"path": "src/lib/"}, {"path": "src/lib/b.ts"}],
    [{"path": "src/lib/"}, {"path": "docs/"}, {"path": "src/"}, {"path": "src/app/[id]/"}], [{"path": "src/a.ts"}, {"path": "gen/out.js"}],
    [{"path": "src/a.ts"}, {"path": "src/nope.ts"}, {"path": "docs/readme.md"}, {"path": ".gitignore"}], [{"path": "src/a.ts"}, 1],
    [{"path": "src/a.ts"}, {"path": "src/a.ts", "repo": "api"}], [], [{"path": "src/a.ts"}, {"path": "src/lib"}],
    [{"path": "Z.ts"}, {"path": "a.ts"}, {"path": "B/"}, {"path": "b/"}, {"path": "\u00e9/"}, {"path": "e/"}],
]:
    um_case(um_manifest(writes), files=UM_SOURCE, git=UM_GIT)

# What HEAD tracks: an ignored file committed before it was ignored, a folder HEAD has that is gone now, a file HEAD
# has that is now a folder, a repository with no commit yet, and no repository at all.
UM_TRACKED = dict(UM_SOURCE, **{"src/secret.ts": "s\n", "gen/kept.js": "k\n"})
for write in [{"path": "src/secret.ts"}, {"path": "gen/kept.js"}, {"path": "gen/"}, {"path": "gen/out.js"}, {"path": "src/lib"}, {"path": "src/lib/"},
              {"path": "src/a.ts"}, {"path": "src/a.ts/"}]:
    um_case(um_manifest([write]), files=UM_TRACKED, git=[{"dir": "", "add": ["src/secret.ts", "gen/kept.js", "src/lib/b.ts", "src/a.ts", ".gitignore"]}])
for write in [{"path": "src/lib"}, {"path": "src/lib/"}, {"path": "src/lib/b.ts"}]:
    um_case(um_manifest([write]), files=UM_SOURCE, git=UM_GIT, remove=["src/lib"])
    um_case(um_manifest([write]), files=UM_SOURCE, git=UM_GIT, remove=["src/lib"], later={"src/lib": "now a file\n"})
for write in [{"path": "src/a.ts"}, {"path": "src/a.ts/"}]:
    um_case(um_manifest([write]), files=UM_SOURCE, git=UM_GIT, remove=["src/a.ts"], later={"src/a.ts/x.ts": "x\n"})
for write in [{"path": "src/a.ts"}, {"path": "gen/out.js"}, {"path": "gen/"}, {"path": "src/"}, {"path": "src/lib"}]:
    um_case(um_manifest([write]), files=UM_SOURCE, git=[{"dir": "", "add": []}])
for write in [{"path": "gen/out.js"}, {"path": "src/lib"}, {"path": "src/"}]:
    um_case(um_manifest([write]), files=dict(UM_SOURCE, **{".git": "gitdir: nowhere\n"}))

# An embedded repository: a gitlink claimed as a file, and as a folder.
UM_EMBED = dict(UM_SOURCE, **{"vendor/lib/x.ts": "x\n"})
for write in [{"path": "vendor/lib"}, {"path": "vendor/lib/"}, {"path": "vendor/lib/x.ts"}, {"path": "vendor/"}]:
    um_case(um_manifest([write]), files=UM_EMBED, git=[{"dir": "vendor/lib"}, {"dir": ""}])
    um_case(um_manifest([write]), files=UM_EMBED, git=[{"dir": ""}, {"dir": "vendor/lib"}])

# The project's registry: an ignored path that is source after all, directly, by a folder above it, or not.
for registry in [{"version": 1, "paths": ["gen/out.js"]}, {"version": 1, "paths": ["gen"]}, {"version": 1, "paths": ["gen/other.js"]},
                 {"version": 1, "paths": ["logs/"]}, {"version": 2, "paths": ["gen"]}, {"version": 1, "paths": ["aidlc/x"]}, {"version": 1, "paths": ["../gen"]},
                 {"version": 1, "exclude": ["gen"]}, {"version": 1, "paths": ["gen/out.js", "missing/x"]}]:
    for write in [{"path": "gen/out.js"}, {"path": "gen/"}, {"path": "logs/x.log"}, {"path": "logs/"}]:
        um_case(um_manifest([write]), files=dict(UM_SOURCE, **{".aidlc-source-paths.json": json.dumps(registry)}), git=UM_GIT)
um_case(um_manifest([{"path": "gen/out.js"}]), files=dict(UM_SOURCE, **{".aidlc-source-paths.json": "{"}), git=UM_GIT)

# Links: a claim through a linked folder, a claim that is a link, a folder that holds links, and where each leads.
UM_LINKS = [
    ("src/link.ts", "a.ts"), ("src/abs.ts", "{P}/src/a.ts"), ("src/dir", "lib"), ("src/out.ts", "../../outside.ts"), ("src/outdir", "{P}/.."),
    ("src/dangling.ts", "nope.ts"), ("src/loop1", "loop2"), ("src/loop2", "loop1"), ("src/chain1", "chain2"), ("src/chain2", "a.ts"),
    ("src/engine.ts", "../aidlc/spaces/default/intents/intents.json"), ("src/ignored.js", "../gen/out.js"), ("src/gendir", "../gen"),
    ("src/self", "."), ("src/up", ".."), ("src/settings", "../aidlc.settings.json"), ("src/tracked.ts", "secret.ts"),
]
for name, target in UM_LINKS:
    for write in [{"path": name}, {"path": name + "/"}, {"path": name + "/x.ts"}]:
        um_case(um_manifest([write]), files=UM_SOURCE, git=UM_GIT, links=[[name, target]])
# Chains of links: one that loops, one that ends, and one that passes through a linked folder out of the repository.
for links in [[["src/loop1", "loop2"], ["src/loop2", "loop1"]], [["src/loop1", "loop1"]], [["src/chain1", "chain2"], ["src/chain2", "a.ts"]],
              [["src/chain1", "chain2"], ["src/chain2", "lib"]], [["src/chain1", "chain2"], ["src/chain2", "../gen/out.js"]]]:
    for write in [{"path": links[0][0]}, {"path": links[0][0] + "/"}, {"path": "src/"}]:
        um_case(um_manifest([write]), files=UM_SOURCE, git=UM_GIT, links=links)
for links in [[["src/lib/link.ts", "b.ts"]], [["src/lib/deep/up", "../.."]], [["src/lib/out", "{P}/../x"]], [["src/lib/gen", "../../gen"]],
              [["src/lib/x", "deep"], ["src/lib/a", "b.ts"]], [["src/lib/g.js", "../../gen/out.js"]], [["src/lib/d", "nope"]]]:
    for write in [{"path": "src/lib/"}, {"path": "src/"}, {"path": "src/lib/deep/"}]:
        um_case(um_manifest([write]), files=UM_SOURCE, git=UM_GIT, links=links)
um_case(um_manifest([{"path": "src/far"}]), files=UM_SOURCE, git=UM_GIT, links=[[f"src/far{i}", f"far{i + 1}"] for i in range(45)] + [["src/far", "far0"]])
um_case(um_manifest([{"path": "src/far"}]), files=UM_SOURCE, git=UM_GIT, links=[[f"src/far{i}", f"far{i + 1}"] for i in range(38)] + [["src/far", "far0"], ["src/far38", "a.ts"]])
# A harness's own tree beside the source, reached through a link.
UM_HARNESS = dict(UM_SOURCE, **{".claude/tools/data/harness.json": json.dumps({"name": "claude"}), ".claude/agents/x.md": "x\n", ".tool/tools/data/harness.json": "{\"name\": \" \"}", ".tool/x": "x\n"})
for target in ["../.claude/agents/x.md", "../.claude", "../.tool/x"]:
    um_case(um_manifest([{"path": "src/h"}]), files=UM_HARNESS, git=UM_GIT, links=[["src/h", target]])
    um_case(um_manifest([{"path": "src/h"}]), files=UM_HARNESS, git=UM_GIT, links=[["src/h", target]], repos=[""])

# A project of several repositories.
UM_MULTI = {f"{repo}/{rel}": text for repo in ["api", "web"] for rel, text in UM_SOURCE.items()}
UM_MULTI_GIT = [{"dir": "api"}, {"dir": "web"}]
for repos in [["api", "web"], ["api"], ["web", "api"], [], ["api", "api"], ["Api"], ["nope"]]:
    for writes in [[{"path": "src/a.ts"}], [{"path": "src/a.ts", "repo": "api"}], [{"path": "src/a.ts", "repo": "web"}, {"path": "src/lib/", "repo": "api"}],
                   [{"path": "gen/out.js", "repo": "api"}], [{"path": "src/a.ts", "repo": "other"}], [{"path": "src/a.ts", "repo": "api"}, {"path": "src/a.ts", "repo": "web"}],
                   [{"path": "src/a.ts", "repo": "api"}, {"path": "./src/a.ts", "repo": "api"}], [{"path": "api/src/a.ts"}], [{"path": "aidlc/x"}],
                   [{"path": "aidlc/x", "repo": "api"}], [{"path": "aidlc.settings.json", "repo": "api"}], [{"path": "src/l", "repo": "api"}]]:
        um_case(um_manifest(writes), files=UM_MULTI, git=UM_MULTI_GIT, repos=repos, links=[["api/src/l", "../../web/src/a.ts"]])
um_case(um_manifest([{"path": "src/a.ts", "repo": "api"}]), files=UM_MULTI, git=[{"dir": "api"}], repos=["api", "web"])
um_case(um_manifest([{"path": "src/a.ts", "repo": "web"}]), files=UM_MULTI, git=[{"dir": "api"}], repos=["api", "web"])
um_case(um_manifest([{"path": "src/a.ts", "repo": "web"}]), files={"api/src/a.ts": "a\n"}, git=[{"dir": "api"}], repos=["api", "web"])
for write in [{"path": "src/x", "repo": "api"}, {"path": "src/", "repo": "api"}]:
    um_case(um_manifest([write]), files=dict(UM_MULTI, **{"web/d/z": "z\n"}), git=UM_MULTI_GIT, repos=["api", "web"],
            links=[["api/src/x", "outl/y"], ["api/src/outl", "../../web/d"], ["web/d/y", "z"]])
um_case(um_manifest([{"path": "x/", "repo": "api"}]), files=UM_MULTI, git=UM_MULTI_GIT, repos=["api", "web"],
        links=[["api/x/in", "../src/a.ts"], ["api/x/out", "../../web/src/a.ts"]])

# Ignore rules: negations, a folder ignored whole, a rule in a nested .gitignore, rules that name a claim's parent.
for rules, write in [("*.ts\n!a.ts\n", "src/a.ts"), ("*.ts\n!a.ts\n", "src/lib/b.ts"), ("src/\n", "src/a.ts"), ("src/\n!src/a.ts\n", "src/a.ts"),
                     ("src/*\n!src/a.ts\n", "src/a.ts"), ("lib\n", "src/lib/"), ("lib\n", "src/"), ("deep/\n", "src/lib/"), ("/src/lib/deep/c.ts\n", "src/lib/"),
                     ("#comment\n\n", "src/a.ts"), ("\\#a.ts\n", "src/a.ts"), ("a.ts \n", "src/a.ts"), ("[ab].ts\n", "src/a.ts"), ("**/deep\n", "src/lib/deep/"),
                     ("page.tsx\n", "src/app/[id]/"), ("[id]\n", "src/app/[id]/page.tsx")]:
    um_case(um_manifest([{"path": write}]), files=dict(UM_SOURCE, **{".gitignore": rules}), git=UM_GIT)
um_case(um_manifest([{"path": "src/lib/"}]), files=dict(UM_SOURCE, **{"src/lib/.gitignore": "*.ts\n"}), git=UM_GIT)
um_case(um_manifest([{"path": "src/lib/b.ts"}]), files=dict(UM_SOURCE, **{"src/lib/.gitignore": "*.ts\n"}), git=UM_GIT)
um_case(um_manifest([{"path": "src/a.ts"}, {"path": "src/lib/"}, {"path": "gen/"}]), files=dict(UM_SOURCE, **{".git/info/exclude": "src/lib/deep/\n"}), git=UM_GIT)
um_case(um_manifest([{"path": "src/lib/"}]), files=dict(UM_SOURCE, **{".git/info/exclude": "src/lib/deep/\n"}), git=UM_GIT)

# Drawn at random: a tree of source with some of it ignored, committed or not, and a manifest of claims over it.
UM_NAMES = ["src", "lib", "app", "a.ts", "b.py", "c.go", "gen", "out", "x", "[id]", "\u00e9t\u00e9", "Docs", "logs", "build", "a b"]
for _ in range(60 * scale):
    tree = {}
    for _ in range(um.randint(1, 8)):
        rel = "/".join(um.choice(UM_NAMES) for _ in range(um.randint(1, 4)))
        if any(rel == other or rel.startswith(other + "/") or other.startswith(rel + "/") for other in tree):
            continue
        tree[rel] = f"{rel}\n"
    rules = "".join(f"{um.choice(['', '!', '/'])}{um.choice(UM_NAMES)}{um.choice(['', '/', '*'])}\n" for _ in range(um.randint(0, 3)))
    if rules:
        tree[".gitignore"] = rules
    paths = list(tree) + [p.rsplit("/", 1)[0] for p in tree if "/" in p] + ["nope.ts", "src/"]
    writes = []
    for _ in range(um.randint(0, 4)):
        path = um.choice(paths)
        path += um.choice(["", "", "/"]) if not path.endswith("/") else ""
        writes.append({"path": um.choice(["", "./"]) + path})
    git = um.choice([UM_GIT, UM_GIT, [], [{"dir": "", "add": [p for p in tree if um.random() < 0.5] or []}]])
    links = []
    if um.random() < 0.3 and tree:
        target = um.choice(list(tree) + ["nope", "../out"])
        links = [["l" + str(um.randint(0, 9)), target]]
        writes.append({"path": links[0][0] + um.choice(["", "/"])})
    um.shuffle(writes)
    um_case(um_manifest(writes), files=tree, git=git, links=links or None)

# What the mutants of the reader showed no case told apart.
# The engine's own paths, judged without the harness trees in the main pass, and a record's path that is not a space's.
for write in [{"path": ".claude/agents/x.md"}, {"path": ".tool/x"}, {"path": ".claude/"}]:
    um_case(um_manifest([write]), files=UM_HARNESS, git=UM_GIT)
for path in ["pkg/aidlc/other/s/intents/r/.aidlc-engine/x", "pkg/aidlc/spaces/s/other/r/.aidlc-engine/x", "aidlc2/spaces/s/intents/r/.aidlc-engine/x"]:
    um_case(um_manifest([{"path": path}]), files=UM_SOURCE, git=UM_GIT)
# What HEAD tracks that is now something else: an ignored folder of HEAD that is a file now, an ignored file of HEAD
# that is a folder now, an ignored file of HEAD claimed as a folder, and a folder whose only ignored file HEAD tracks.
UM_OLD = dict(UM_SOURCE, **{"old.log/x.ts": "x\n", "old2.log": "o\n"})
um_case(um_manifest([{"path": "old.log"}]), files=UM_OLD, git=[{"dir": "", "add": ["old.log/x.ts", ".gitignore"]}], remove=["old.log"], later={"old.log": "now a file\n"})
um_case(um_manifest([{"path": "old2.log"}]), files=UM_OLD, git=[{"dir": "", "add": ["old2.log", ".gitignore"]}], remove=["old2.log"], later={"old2.log/y.ts": "y\n"})
um_case(um_manifest([{"path": "old2.log/"}]), files=UM_OLD, git=[{"dir": "", "add": ["old2.log", ".gitignore"]}])
for write in [{"path": "src/secret.ts/"}, {"path": "src/"}]:
    um_case(um_manifest([write]), files=UM_TRACKED, git=[{"dir": "", "add": ["src/secret.ts", "gen/kept.js", "src/lib/b.ts", "src/a.ts", ".gitignore"]}])
# A HEAD git cannot list.
for write in [{"path": "src/a.ts"}, {"path": "src/"}]:
    um_case(um_manifest([write]), files=UM_SOURCE, git=[{"dir": "", "drop_tree": True}])
# A folder whose name git would read as a pattern, claimed without its slash; a folder that holds a gitlink.
for write in [{"path": "src/app/[id]"}, {"path": "src/app"}]:
    um_case(um_manifest([write]), files=UM_SOURCE, git=UM_GIT)
um_case(um_manifest([{"path": "vendor"}]), files=UM_EMBED, git=[{"dir": "vendor/lib"}, {"dir": ""}])
# A link inside an embedded repository claimed as a file, and as a folder.
for write in [{"path": "vendor/lib"}, {"path": "vendor/lib/"}]:
    um_case(um_manifest([write]), files=UM_EMBED, git=[{"dir": "vendor/lib"}, {"dir": ""}], links=[["vendor/lib/d", "nope"]])
# The registry: a path under a harness tree, a path that leaves the repository and comes back, one whose link
# physically leads into an excluded folder, and one whose link dangles.
UM_TOOL = dict(UM_HARNESS, **{".gitignore": "gen/\n.tool/gen/\n", ".tool/gen/x.ts": "x\n", ".aidlc-source-paths.json": json.dumps({"version": 1, "paths": [".tool/gen"]})})
um_case(um_manifest([{"path": ".tool/gen/x.ts"}]), files=UM_TOOL, git=UM_GIT)
um_case(um_manifest([{"path": ".tool/gen/x.ts"}]), files=dict(UM_TOOL, **{".tool/tools/data/harness.json": json.dumps({"name": "tool"})}), git=UM_GIT)
for paths in [["x"], ["gen"], ["x", "gen"]]:
    um_case(um_manifest([{"path": "gen/out.js", "repo": "api"}]), files=dict(UM_MULTI, **{"api/.aidlc-source-paths.json": json.dumps({"version": 1, "paths": paths})}),
            git=UM_MULTI_GIT, repos=["api", "web"], links=[["api/x", "../web/back"], ["web/back", "../api/gen"]])
UM_NODE = dict(UM_SOURCE, **{".gitignore": "node_modules/\n", "node_modules/pkg/x.js": "x\n"})
for paths in [["gl"], ["node_modules/pkg"], ["gl", "src"]]:
    um_case(um_manifest([{"path": "node_modules/pkg/x.js"}]), files=dict(UM_NODE, **{".aidlc-source-paths.json": json.dumps({"version": 1, "paths": paths})}),
            git=UM_GIT, links=[["gl", "node_modules/pkg"]])
for paths in [["gen", "dl"], ["gen"], ["gen", "dl2"]]:
    um_case(um_manifest([{"path": "gen/out.js"}]), files=dict(UM_SOURCE, **{".aidlc-source-paths.json": json.dumps({"version": 1, "paths": paths})}),
            git=UM_GIT, links=[["dl", "nope"], ["dl2", "src/a.ts"]])
# Several links a folder holds, each refused: the first in order is the one named. (No two names differ only in case:
# a host that folds case would take them for one.)
for names in [["z", "a", "m", "b", "y", "c"], ["q", "é", "E", "f", "_", "1"], ["n9", "n10", "n1", "N2"]]:
    um_case(um_manifest([{"path": "src/many/"}]), files=dict(UM_SOURCE, **{"src/many/keep.ts": "k\n"}), git=UM_GIT,
            links=[[f"src/many/{name}", "nope"] for name in names])
# A link whose target, inside the repository as written, is outside it once its folder is resolved.
for write in [{"path": "src/x2", "repo": "api"}, {"path": "src/", "repo": "api"}]:
    um_case(um_manifest([write]), files=dict(UM_MULTI, **{"web/d/z": "z\n"}), git=UM_MULTI_GIT, repos=["api", "web"],
            links=[["api/src/x2", "outl/z"], ["api/src/outl", "../../web/d"]])

for case in cases:
    sys.stdout.write(json.dumps(case, ensure_ascii=False) + "\n")
