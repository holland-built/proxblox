#!/usr/bin/env python3
"""Custom lists on the stub Portal only."""
import json
import os
import sys

from harness import report
from portal_helpers import json_lines, niosx, no_key, portal, same, states, test

ARGS = ("--name", "practice", "--action", "block", "--domains")
FIRST = "one.example.com, ONE.example.com."
SECOND = "one.example.com two.example.com"


def call(ws, cmd, *args, ok=True, **env):
    rc, out = niosx(ws, "lists", cmd, *args, "--json", **env)
    no_key(ws, out)
    same(rc == 0, ok, cmd + " success")
    return json_lines(out, ok)[1]


def create(ws, domains=FIRST):
    check = call(ws, "plan", *ARGS, domains)["check"]
    return call(ws, "apply", *ARGS, domains, "--check", check)["run"]


def alter(ws, fn):
    path = os.path.join(ws.dir, "portal.json")
    with open(path) as f:
        data = json.load(f)
    fn(data.setdefault("lists", {}))
    with open(path, "w") as f:
        json.dump(data, f)


def current(ws):
    row, = portal(ws, "lists").values()
    return [i["item"] for i in row["items_described"]]


@test("create, extend and undo without deleting any other run's sites")
def lifecycle(ws):
    first = create(ws)
    same(current(ws), ["one.example.com"], "deduplicated")
    second = create(ws, SECOND)
    same(len(states(ws, "lists")), 2, "open runs")
    same(niosx(ws, "runs", "--json")[1].count('"job": "lists"'), 2, "undo history")
    call(ws, "clear", "--run", first, ok=False)
    call(ws, "clear", "--run", second, "--dry-run")
    same(current(ws), ["one.example.com", "two.example.com"], "dry run")
    call(ws, "clear", "--run", second)
    same(current(ws), ["one.example.com"], "original left")
    call(ws, "clear", "--run", first)
    same(portal(ws, "lists"), {}, "list removed")
    same(states(ws, "lists"), [], "nothing left")


@test("a matching owner prefix and copied description are insufficient")
def foreign(ws):
    first = create(ws)
    alter(ws, lambda rows: rows.update({"9999": dict(rows.pop(next(iter(rows))), id=9999)}))
    call(ws, "plan", *ARGS, SECOND, ok=False)
    call(ws, "clear", "--run", first)
    same(current(ws), ["one.example.com"], "replacement untouched")


@test("a stale or used list check cannot be applied")
def stale(ws):
    check = call(ws, "plan", *ARGS, FIRST)["check"]
    call(ws, "apply", *ARGS, SECOND, "--check", check, ok=False)
    call(ws, "apply", *ARGS, FIRST, "--check", check, ok=False)
    create(ws)
    check = call(ws, "plan", *ARGS, SECOND)["check"]
    create(ws, "three.example.com")
    call(ws, "apply", *ARGS, SECOND, "--check", check, ok=False)
    same(current(ws), ["one.example.com", "three.example.com"], "stale plan")


@test("clear rechecks the account, owner and list description")
def guards(ws):
    first = create(ws)
    call(ws, "clear", "--run", first, STUB_ACCOUNT="other", ok=False)
    with open(ws.config, "a") as f:
        f.write("OWNER=other\n")
    call(ws, "clear", "--run", first, ok=False)
    with open(ws.config, "a") as f:
        f.write("OWNER=tester\n")
    alter(ws, lambda rows: next(iter(rows.values())).update(description="another owner"))
    call(ws, "clear", "--run", first, ok=False)
    call(ws, "plan", *ARGS, SECOND, ok=False)
    same(current(ws), ["one.example.com"], "unchanged")


@test("allow list agrees with the plan and cannot be reused as a block list")
def allow(ws):
    args = ("--name", "practice", "--action", "allow", "--domains", FIRST)
    check = call(ws, "plan", *args)["check"]
    call(ws, "apply", *args, "--check", check)
    call(ws, "plan", *ARGS, SECOND, ok=False)
    call(ws, "plan", *ARGS, "https://example.com", ok=False)
    same(current(ws), ["one.example.com"], "allow list")
    assert "security_policies" not in ws.read(ws.log)


@test("a lost reply keeps enough evidence to undo only this run")
def interrupted(ws):
    check = call(ws, "plan", *ARGS, FIRST)["check"]
    run = call(ws, "apply", *ARGS, FIRST, "--check", check, ok=False,
               STUB_PORTAL_FAIL="lost POST /api/atcfw/v1/named_lists")["run"]
    same(current(ws), ["one.example.com"], "write landed")
    call(ws, "clear", "--run", run, "--forget", run, ok=False)
    call(ws, "clear", "--run", run)
    same(portal(ws, "lists"), {}, "recovered by marker")


@test("a domain re-added by someone else survives both clears")
def changed(ws):
    first = create(ws)
    second = create(ws, SECOND)
    alter(ws, lambda rows: next(iter(rows.values()))["items_described"][1].update(description="other"))
    call(ws, "clear", "--run", second)
    call(ws, "clear", "--run", first, ok=False)
    same(current(ws), ["one.example.com", "two.example.com"], "replacement retained")


@test("a shorter first page cannot hide a foreign list")
def paged(ws):
    create(ws)
    alter(ws, lambda rows: rows.update({"2": dict(id=2, name="tester-other", type="custom_list")}))
    call(ws, "plan", *ARGS, FIRST, "--name", "other", STUB_PAGE_CAP="1", ok=False)


@test("missing policy information or a linked policy prevents deletion")
def policies(ws):
    first = create(ws)
    alter(ws, lambda rows: next(iter(rows.values())).pop("policies"))
    call(ws, "clear", "--run", first, ok=False)
    alter(ws, lambda rows: next(iter(rows.values())).update(policies=[1]))
    call(ws, "clear", "--run", first, ok=False)
    same(current(ws), ["one.example.com"], "retained")


@test("forget only drops an unconfirmed list change that could not be found")
def forget(ws):
    check = call(ws, "plan", *ARGS, FIRST)["check"]
    run = call(ws, "apply", *ARGS, FIRST, "--check", check, ok=False,
               STUB_PORTAL_FAIL="500 POST /api/atcfw/v1/named_lists")["run"]
    call(ws, "clear", "--run", run, ok=False)
    call(ws, "clear", "--run", run, "--forget", run, "--dry-run")
    same(len(states(ws, "lists")), 1, "dry run")
    call(ws, "clear", "--run", run, "--forget", run)
    same(states(ws, "lists"), [], "forgotten")


sys.exit(report())
