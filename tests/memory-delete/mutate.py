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
    "contract: repeated members read": ([("raise Duplicate(name)", "pass")],
                                        ["Contract.test_a_reply_that_could_be_read_two_ways_is_not_read",
                                         "Count.test_a_damaged_count_is_reset_and_never_holds_back_a_notice"], 0),
    "contract: NaN read": ([("        raise ValueError(name)\n", "        return 0\n")],
                           ["Contract.test_a_reply_that_could_be_read_two_ways_is_not_read",
                            "Count.test_a_damaged_count_is_reset_and_never_holds_back_a_notice"], 0),
    "contract: any held key": ([("all(type(x) is str and rule.search(x) is not None for x in v)",
                                 "all(type(x) is str for x in v)")], ["Contract.test_the_key_grammar_is_the_commits"], 0),
    "contract: a copied key rule": ([("        pr_key = pull_request_key_rule(args)\n",
                                      "        pr_key = re.compile(r\"pull-request/[a-z0-9][a-z0-9._/-]*/[1-9]\\d*\")\n")],
                                    ["Contract.test_held_keys_the_records_allow"], 0),
    "contract: loose types": ([("return lambda v: type(v) is type(want) and v == want", "return lambda v: v == want")],
                              ["Contract.test_generated_replies"], 0),
    "contract: act for a note not as judged": ([("if path is None or head_blob != blob or found is not None:", "if False:")],
                                               ["Contract.test_an_act_for_a_note_the_head_does_not_hold_as_judged"], 0),
    "push: no lease": ([('f"--force-with-lease={ref}:{tip}", ', "")],
                       ["Push.test_the_branch_removed_before_the_push_is_not_recreated",
                        "Push.test_the_branch_rewound_before_the_push_is_judged_again"], 0),
    "push: a lease without its commit": ([('f"--force-with-lease={ref}:{tip}"', 'f"--force-with-lease={ref}"')],
                                          ["Push.test_the_lease_names_the_head_the_guard_judged"], 0),
    "push: push URLs not checked": ([("if code_fetch or code_push or len(fetch_urls) != 1 or push_urls != fetch_urls:",
                                      "if code_fetch or len(fetch_urls) != 1:")],
                                    ["Push.test_a_remote_whose_push_url_differs_is_not_pushed_from"], 0),
    "push: a report for another ref accepted": ([(
        'if len(lines) > 1 or any(not line.split("\\t")[1] == f"{commit}:{ref}" for line in lines):',
        "if len(lines) > 1:")], ["Push.test_a_push_report_for_another_ref_is_an_error"], 0),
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
    "related: any top-level line": ([(
        'if not m:\n            raise Unknown("a line that is not one of mnemonic\'s")',
        "if not m:\n            i += 1\n            continue")], ["Mnemonic.test_whole_documents", "Related.test_generated_forms"], 0),
    "related: a key given twice": ([('if name in seen:\n            raise Unknown("a key given twice")', "pass")],
                                   ["Related.test_generated_forms"], 0),
    "related: the key line not exact": ([('if value is not None:\n                raise Unknown("relatedTo is not a block list")',
                                          "pass")], ["Related.test_generated_forms", "Mnemonic.test_whole_documents"], 0),
    "related: values not checked": ([("elif not one_line_scalar(value):", "elif False:")],
                                    ["Mnemonic.test_whole_documents"], 0),
    "related: list items not checked": ([("if not one_line_scalar(lines[j][1][4:]):", "if False:")],
                                        ["Mnemonic.test_whole_documents"], 0),
    "related: a colon in a plain value": ([('b": " not in value and ', "")], ["Mnemonic.test_whole_documents"], 0),
    "related: an empty list refused": ([('or value in (b"[]", b"{}")', "")],
                                       ["Mnemonic.test_every_note_mnemonic_writes_is_read_and_edited_as_mnemonic_would_write_it"], 0),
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
    "pending: modes ignored": ([('head[name.decode("utf-8", "surrogateescape")] = (mode, oid)',
                                 'head[name.decode("utf-8", "surrogateescape")] = ("", oid)'),
                                ('index[name] = (mode, oid) if stage', 'index[name] = ("", oid) if stage'),
                                ("work[p] = (mode, oid)", 'work[p] = ("", oid)')],
                               ["Pending.test_unpublished_and_uncommitted_work"], 0),
    "pending: not read again before the push": ([(
        "        commit = build(store, tip, note_id, path, title, edits, args.key, run)\n"
        "        waiting = pending(store, tip, note_id, touched)\n",
        "        commit = build(store, tip, note_id, path, title, edits, args.key, run)\n        waiting = []\n")],
        ["Pending.test_an_edit_made_while_the_commit_is_built"], 0),
    "lock: the store before the lock": ([(
        "        fd = lock()\n        store = Store(args.store or discover(args.branch), args.branch, args.key)",
        "        store = Store(args.store or discover(args.branch), args.branch, args.key)\n        fd = lock()")],
        ["Refusals.test_a_run_that_never_gets_the_lock_touches_nothing"], 0),
    "step 7: a moved mirror reported updated": ([('return {"state": "updated" if moved else "branch-moved"}',
                                                  'return {"state": "updated"}')],
                                                ["Deletes.test_mirror_branch_moved_before_step_7"], 0),
    "step 7: a mirror at the head reported moved": ([("            moved = True\n", "            moved = False\n")],
                                                    ["Deletes.test_mirror_store", "Deletes.test_mirror_already_at_the_new_head"], 0),
    "count: a guard timeout not counted": ([('raise Stop("recoverable", 3, "guard-timeout")',
                                             'raise Stop("recoverable", 3, "guard-timeout", counted=False)')],
                                           ["Count.test_a_guard_that_does_not_answer_in_time_adds_one"], 0),
    "count: a failed notice retried only when counted": ([('if state["count"] >= 3 and not state["notified"]:',
                                                           'if counted and state["count"] >= 3 and not state["notified"]:')],
                                                         ["Count.test_a_failed_notice_is_tried_again_on_a_neutral_reply"], 0),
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
    "related: characters a reader may break at": ([(
        '    readable(data[(3 if data.startswith(b"\\xef\\xbb\\xbf") else 0) + 3:end])',
        "    pass")], ["Related.test_a_character_a_reader_may_break_at_is_a_refusal",
                      "Related.test_the_round_3_reproduction_end_to_end", "Mnemonic.test_whole_documents"], 0),
    "related: only a carriage return refused": ([(
        'FORBIDDEN = re.compile("[\\x00-\\x08\\x0b-\\x1f\\x7f-\\x9f\\u2028\\u2029\\ufeff\\ufffe\\uffff\\ud800-\\udfff]")',
        'FORBIDDEN = re.compile("[\\r]")')], ["Related.test_a_character_a_reader_may_break_at_is_a_refusal"], 0),
    "related: an unknown type names the note": ([("items.append((ident if kind in TYPES else None,", "items.append((ident,")],
                                                ["Related.test_an_item_of_a_type_mnemonic_skips_names_nothing"], 0),
    "related: nested files read as notes": ([(
        "        for name, (mode, kind, oid) in children(store, entry[2]).items():",
        "        for name, (mode, kind, oid) in {r.split(b\"\\t\", 1)[1]: tuple(r.split(b\"\\t\", 1)[0].decode().split())"
        " for r in git(store.path, \"ls-tree\", \"-r\", \"-z\", \"--full-tree\", entry[2])[1].split(b\"\\0\") if r}.items():")],
        ["Related.test_a_file_below_a_notes_folder_is_not_a_note"], 0),
    "store: URL rewriting not checked": ([('raise Stop("error", None, "store-url-rewritten")', "pass")],
                                         ["Push.test_a_url_rewriting_rule_in_any_scope_refuses_the_store"], 0),
    "env: the caller's git variables kept": ([(
        'env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") or k in GIT_KEPT}',
        "env = dict(os.environ)")], ["Refusals.test_the_callers_git_variables_reach_no_git_call"], 0),
    "push: any head read back": ([("if code == 0 and heads == [[commit, ref]]:", "if code == 0:")],
                                 ["Push.test_a_push_reported_done_but_not_on_the_branch_is_not_a_delete"], 0),
    "pending: the disk's mode with core.fileMode false": ([("        if file_mode:\n", "        if True:\n")],
                                                          ["Pending.test_a_mode_git_does_not_track"], 0),
    "contract: unsettled items with any keys": ([('type(x) is dict and set(x) == {"lesson", "why"}',
                                                  'type(x) is dict and {"lesson", "why"} <= set(x)')],
                                                ["Contract.test_generated_replies"], 0),
    "related: the type related-to not kept": ([('TYPES = frozenset({"related-to", "explains", "example-of", "supersedes", "derives-from", "follows"})', 'TYPES = frozenset({"explains", "example-of", "supersedes", "derives-from", "follows"})')],
                                       ["Related.test_every_relation_type_mnemonic_keeps"], 0),
    "related: the type explains not kept": ([('TYPES = frozenset({"related-to", "explains", "example-of", "supersedes", "derives-from", "follows"})', 'TYPES = frozenset({"related-to", "example-of", "supersedes", "derives-from", "follows"})')],
                                       ["Related.test_every_relation_type_mnemonic_keeps"], 0),
    "related: the type example-of not kept": ([('TYPES = frozenset({"related-to", "explains", "example-of", "supersedes", "derives-from", "follows"})', 'TYPES = frozenset({"related-to", "explains", "supersedes", "derives-from", "follows"})')],
                                       ["Related.test_every_relation_type_mnemonic_keeps"], 0),
    "related: the type supersedes not kept": ([('TYPES = frozenset({"related-to", "explains", "example-of", "supersedes", "derives-from", "follows"})', 'TYPES = frozenset({"related-to", "explains", "example-of", "derives-from", "follows"})')],
                                       ["Related.test_every_relation_type_mnemonic_keeps"], 0),
    "related: the type derives-from not kept": ([('TYPES = frozenset({"related-to", "explains", "example-of", "supersedes", "derives-from", "follows"})', 'TYPES = frozenset({"related-to", "explains", "example-of", "supersedes", "follows"})')],
                                       ["Related.test_every_relation_type_mnemonic_keeps"], 0),
    "related: the type follows not kept": ([('TYPES = frozenset({"related-to", "explains", "example-of", "supersedes", "derives-from", "follows"})', 'TYPES = frozenset({"related-to", "explains", "example-of", "supersedes", "derives-from"})')],
                                       ["Related.test_every_relation_type_mnemonic_keeps"], 0),
    "related: C0 0x10 to 0x1a allowed": ([('FORBIDDEN = re.compile("[\\x00-\\x08\\x0b-\\x1f\\x7f-\\x9f\\u2028\\u2029\\ufeff\\ufffe\\uffff\\ud800-\\udfff]")', 'FORBIDDEN = re.compile("[\\x00-\\x08\\x0b-\\x0f\\x1b-\\x1f\\x7f-\\x9f\\u2028\\u2029\\ufeff\\ufffe\\uffff\\ud800-\\udfff]")')],
                                         ["Related.test_every_character_of_the_set_and_bytes_that_are_not_utf8"], 0),
    "related: U+FFFE and U+FFFF allowed": ([('FORBIDDEN = re.compile("[\\x00-\\x08\\x0b-\\x1f\\x7f-\\x9f\\u2028\\u2029\\ufeff\\ufffe\\uffff\\ud800-\\udfff]")', 'FORBIDDEN = re.compile("[\\x00-\\x08\\x0b-\\x1f\\x7f-\\x9f\\u2028\\u2029\\ufeff\\ud800-\\udfff]")')],
                                           ["Related.test_every_character_of_the_set_and_bytes_that_are_not_utf8"], 0),
    "related: the opening line not checked": ([('    readable(data[(3 if data.startswith(b"\\xef\\xbb\\xbf") else 0) + 3:end])',
                                                "    readable(data[start:end])")],
                                              ["Related.test_every_character_of_the_set_and_bytes_that_are_not_utf8"], 0),
    "related: bytes that are not UTF-8 decoded with replacement": ([('text = raw.decode("utf-8")',
                                                                     'text = raw.decode("utf-8", "replace")')],
        ["Related.test_every_character_of_the_set_and_bytes_that_are_not_utf8"], 0),
    "related: the deleted note's title read whatever it holds": ([(
        '            readable(data[(3 if data.startswith(b"\\xef\\xbb\\xbf") else 0) + 3:span[1]])', "            pass")],
        ["Related.test_the_deleted_notes_own_title_is_read_only_when_readable"], 0),
    "store: only pushInsteadOf rules read": ([('r"^url\\..*\\.(insteadof|pushinsteadof)$"', 'r"^url\\..*\\.(pushinsteadof)$"')],
                                             ["Push.test_a_url_rewriting_rule_in_any_scope_refuses_the_store"], 0),
    "store: a rule matched only as the whole URL": ([("if any(url.startswith(prefix) for url in configured):",
                                                     "if any(url == prefix for url in configured):")],
                                                   ["Push.test_a_url_rewriting_rule_in_any_scope_refuses_the_store"], 0),
    "store: a rule matched the wrong way round": ([("if any(url.startswith(prefix) for url in configured):",
                                                   "if any(prefix.startswith(url) for url in configured):")],
                                                 ["Push.test_a_url_rewriting_rule_in_any_scope_refuses_the_store"], 0),
    "store: other checkouts of the branch not read": ([("if holders != ([] if self.bare else [os.path.realpath(path)]):",
                                                        "if False:")],
                                                      ["Deletes.test_a_store_whose_branch_is_checked_out_elsewhere"], 0),
    "env: the guard given the caller's git variables": ([("                              env=clean_environment())",
                                                          "                              env=dict(os.environ))")],
                                                        ["Refusals.test_the_callers_git_variables_reach_no_git_call"], 0),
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
    # The mutants' folder, like the tests' folders, under MEMORY_DELETE_TEST_ROOT when it is set
    root = os.environ.get("MEMORY_DELETE_TEST_ROOT")
    if root:
        os.makedirs(root, exist_ok=True)
    folder = tempfile.mkdtemp(prefix="memory-delete-mutants.", dir=root or None)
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
