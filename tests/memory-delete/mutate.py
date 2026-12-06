#!/usr/bin/env -S python3 -I
"""Breaks each check of bin/memory-delete in a scratch copy and runs the tests named for it, which must fail.

Usage: tests/memory-delete/mutate.py [--workers N] [MUTANT ...]

Each mutant replaces text that must occur exactly once in the tool. Before its tests run, the mutant must compile
and import in a fresh interpreter; one that does not is reported invalid and fails the run, never counted as caught.
Two deliberately broken mutants check that this is so. The tests run at low priority (nice 10), N at a time
(default 4). Exit 0 only when every mutant is caught and only the two broken ones are invalid.
"""
import concurrent.futures
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(os.path.dirname(os.path.dirname(HERE)), "bin", "memory-delete")
TEST = os.path.join(HERE, "test.py")

# name: ([(old, new), ...], [tests], model seeds)
MUTANTS = {
    "contract: any key set": ([("set(reply) != set(REPLY_KEYS)", "not set(REPLY_KEYS) <= set(reply)")],
                              ["Contract.test_generated_replies"], 0),
    "contract: any checkout": ([('or reply["kaizen"] != {"dir": args.kaizen, "commit": args.commit}', "")],
                               ["Contract.test_generated_replies", "Contract.test_contradictory_acts_end_to_end"], 0),
    "contract: always-null keys": ([("if any(reply[k] is not None for k in ALWAYS_NULL):", "if False:")],
                                   ["Contract.test_generated_replies"], 0),
    "contract: act with a receipt (P0)": ([(
        '"holds": null, "unsettled": null, "receipt": null, "conflict": null}),\n    "found"',
        '"holds": null, "unsettled": null, "receipt": lambda v: True, "conflict": null}),\n    "found"')],
        ["Contract.test_generated_replies", "Contract.test_contradictory_acts_end_to_end"], 0),
    "contract: found without a receipt": ([('"receipt": receipt_, "conflict": null', '"receipt": lambda v: True, '
                                                                                     '"conflict": null')],
                                          ["Contract.test_generated_replies", "Contract.test_contradictory_acts_end_to_end"], 0),
    "contract: found with another receipt": ([('if name == "found" and found is not None and reply["receipt"] != found:',
                                               "if False:")],
                                             ["Contract.test_found_with_another_receipt_than_the_one_passed"], 0),
    "contract: act with a receipt in hand": ([("if found is not None and name not in (", "if False and name not in (")],
                                             ["Contract.test_generated_replies",
                                              "Receipt.test_an_act_with_a_receipt_in_hand_is_an_error"], 0),
    "contract: loose types": ([("return lambda v: type(v) is type(want) and v == want", "return lambda v: v == want")],
                              ["Contract.test_generated_replies"], 0),
    "contract: act for a note not as judged": ([("if path is None or head_blob != blob or found is not None:", "if False:")],
                                               ["Contract.test_an_act_for_a_note_the_head_does_not_hold_as_judged"], 0),
    "push: no lease": ([('f"--force-with-lease={ref}:{tip}", ', "")],
                       ["Push.test_the_branch_removed_before_the_push_is_not_recreated",
                        "Push.test_the_branch_rewound_before_the_push_is_judged_again"], 0),
    "push: tags followed": ([('"-c", "push.followTags=false", ', ""), ('"--porcelain", "--no-follow-tags",',
                                                                    '"--porcelain", "--follow-tags",')],
                            ["Push.test_tags_are_never_pushed"], 0),
    "push: forced report accepted": ([('if flag == "+":\n        raise Stop("error", 6, "push-forced")', "")],
                                     ["Push.test_a_push_reported_as_forced_is_an_error"], 0),
    "push: no read-back": ([("if code == 0 and heads == [[commit, ref]]:", "if True:")],
                           ["Receipt.test_a_push_reported_done_is_read_back_before_it_counts"], 0),
    "tree: a non-file read as the note": ([(
        'if entry[1] != "blob" or entry[0] not in REGULAR:\n                raise Stop("error", 2, "note-path-not-a-file")',
        "pass")], ["Tree.test_a_directory_at_the_note_path", "Tree.test_a_symlink_at_the_note_path"], 0),
    "tree: a non-tree on the path read as absence": ([(
        'if entry[1] != "tree" or entry[0] != "040000":\n            raise Stop("error", 2, "note-path-not-a-file")',
        'if entry[1] != "tree" or entry[0] != "040000":\n            return None')],
        ["Tree.test_a_folder_on_the_path_that_is_a_file", "Tree.test_a_folder_of_the_other_layout_that_is_a_file"], 0),
    "tree: both paths": ([("if len(found) > 1:", "if False:")], ["Tree.test_a_note_at_both_paths"], 0),
    "tree: a notes entry that is not a file": ([('if kind != "blob" or mode not in REGULAR:', "if False:")],
                                               ["Tree.test_a_note_entry_that_is_a_symlink_elsewhere"], 0),
    "related: escapes trusted": ([('if b"\\\\" not in region and not TAG.search(region) and', "if not TAG.search(region) and")],
                                 ["Related.test_generated_forms"], 0),
    "related: tags trusted": ([("not TAG.search(region) and note_id", "note_id")], ["Related.test_generated_forms"], 0),
    "related: items after the field": ([(
        'if k < len(lines) and not PLAIN_KEY.match(lines[k][1]):\n            raise Unknown("lines after relatedTo that may still be its items")',
        "pass")], ["Related.test_generated_forms"], 0),
    "related: a key given twice": ([('if name in seen:\n            raise Unknown("a key given twice")', "pass")],
                                   ["Related.test_generated_forms"], 0),
    "related: other top-level lines": ([(
        'if not m:\n            raise Unknown("a top-level line that is not a plain key")',
        "if not m:\n            i += 1\n            continue")], ["Related.test_generated_forms"], 0),
    "related: the key line not exact": ([('if line != b"relatedTo:":', "if False:")], ["Related.test_generated_forms"], 0),
    "related: loose items": ([('ITEM_ID = re.compile(rb"  - id: ([a-z0-9][a-z0-9-]*)")',
                               'ITEM_ID = re.compile(rb"\\s*-\\s*id:\\s*[\'\\"]?([a-z0-9][a-z0-9-]*)[\'\\"]?\\s*")')],
                             ["Related.test_generated_forms"], 0),
    "related: loose vaultPath": ([('ITEM_VAULT = re.compile(rb"    vaultPath: /[A-Za-z0-9/._~+@=-]*")',
                                   'ITEM_VAULT = re.compile(rb"    vaultPath: .*")')], ["Related.test_generated_forms"], 0),
    "related: an emptied field kept": ([("if len(spans) == count:", "if False:")],
                                       ["Deletes.test_vault_path_entries_and_every_position"], 0),
    "pending: status bits trusted": ([("if not (head.get(p) == index.get(p) == work.get(p)):", "if False:")],
                                     ["Pending.test_unpublished_and_uncommitted_work"], 0),
    "pending: index against HEAD ignored": ([("if not (head.get(p) == index.get(p) == work.get(p)):",
                                              "if not (index.get(p) == work.get(p)):")],
                                            ["Pending.test_unpublished_and_uncommitted_work"], 0),
    "pending: an unreadable version trusted": ([("any(names(v, note_id) is not False for v in versions)",
                                                 "any(names(v, note_id) is True for v in versions)")],
                                               ["Pending.test_unpublished_and_uncommitted_work"], 0),
    "count: notified below three": ([('and not (state["notified"] and state["count"] < 3)', "")],
                                    ["Count.test_a_damaged_count_is_reset_and_never_holds_back_a_notice"], 0),
    "count: no reset": ([("if not valid:", "if False:")],
                        ["Count.test_a_damaged_count_is_reset_and_never_holds_back_a_notice"], 0),
    "diagnostics: the guard's output in the reply": ([(
        'raise Stop("error", 3, "guard-reply-outside-contract")\n    return',
        'raise Stop("error", 3, "guard-reply-outside-contract", detail=proc.stdout.decode("utf-8", "replace"))\n    return')],
        ["Diagnostics.test_a_marker_in_every_source_reaches_no_output"], 0),
    "notice: the note id": ([("Note {note_key(key)}.", "Note {key}.")],
                            ["Count.test_three_counted_refusals_send_one_notice"], 0),
    "step 7: disabled": ([('reply["store-update"] = bring_up(store, tip, target) if target else {"state": "skipped"}',
                           'reply["store-update"] = {"state": "skipped"}')], ["Model.test_histories"], 20),
    "step 7: not after a found": ([("target=tip if found else None)", "target=None)")], ["Model.test_histories"], 20),
    # Two broken on purpose: each must be reported invalid, never caught
    "broken: syntax": ([("def count(key, reply, counted):", "def count(key, reply, counted)")], [], 0),
    "broken: import": ([("import fcntl\n", "import fcntl_no_such_module\n")], [], 0),
}
BROKEN = {"broken: syntax", "broken: import"}


def check(path):
    """Whether the mutant compiles and imports in a fresh interpreter."""
    code = ("import importlib.machinery,importlib.util,sys\n"
            "l=importlib.machinery.SourceFileLoader('m',sys.argv[1]);s=importlib.util.spec_from_loader('m',l)\n"
            "l.exec_module(importlib.util.module_from_spec(s))")
    return subprocess.run([sys.executable, "-I", "-c", code, path], capture_output=True).returncode == 0


def run(name, folder):
    replacements, tests, seeds = MUTANTS[name]
    with open(TOOL) as handle:
        source = handle.read()
    for old, new in replacements:
        if source.count(old) != 1:
            return name, "invalid", f"the text to replace occurs {source.count(old)} times"
        source = source.replace(old, new)
    path = os.path.join(folder, f"mutant-{abs(hash(name))}")
    with open(path, "w") as handle:
        handle.write(source)
    os.chmod(path, 0o755)
    if not check(path):
        return name, "invalid", "does not compile and import"
    env = dict(os.environ, MEMORY_DELETE_TOOL=path, MEMORY_DELETE_MODEL_SEEDS=str(seeds))
    proc = subprocess.run(["nice", "-n", "10", sys.executable, "-I", TEST, *tests], capture_output=True, env=env,
                          timeout=3600)
    return name, "caught" if proc.returncode != 0 else "SURVIVED", ""


def main(argv):
    workers = 4
    if argv[:1] == ["--workers"]:
        workers, argv = int(argv[1]), argv[2:]
    names = argv or list(MUTANTS)
    folder = tempfile.mkdtemp(prefix="memory-delete-mutants.")
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(lambda n: run(n, folder), names))
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    bad = 0
    for name, outcome, why in results:
        ok = outcome == ("invalid" if name in BROKEN else "caught")
        bad += not ok
        print(f"{'ok  ' if ok else 'FAIL'} {outcome:8} {name}{': ' + why if why else ''}")
    print(f"{len(results)} mutants, {sum(r[1] == 'caught' for r in results)} caught, "
          f"{sum(r[1] == 'invalid' for r in results)} invalid, {sum(r[1] == 'SURVIVED' for r in results)} survived")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
