"""The committed n8n workflows (infra/n8n/workflows): what may be in them, and that they fit the backend.

That they work is checked by infra/n8n/check/run.py, with the real n8n."""
import copy
import importlib.util
import json
import re

import pytest
import yaml

from app.automation import rules
from conftest import ROOT

_spec = importlib.util.spec_from_file_location("n8n_workflows", ROOT / "infra/n8n/workflows.py")
workflows = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(workflows)
COMPOSE = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))


def load(name):
    return json.loads((workflows.FOLDER / name).read_text(encoding="utf-8"))


def http(workflow):
    return next(n for n in workflow["nodes"] if n["type"].endswith(".httpRequest"))


def test_the_committed_workflows_are_clean():
    assert workflows.check() == []


def test_every_kind_has_one_workflow_and_the_switch_waits_for_several_polls():
    assert sorted(kind for kind, _ in workflows.SCHEDULED.values()) == sorted(rules.KINDS)
    migration = (ROOT / "backend/alembic/versions/0016_automation_polls.py").read_text(encoding="utf-8")
    first, others = map(int, re.search(r"'reminder' THEN interval '(\d+) minutes' ELSE interval '(\d+) minutes'", migration).groups())
    for kind, minutes in workflows.SCHEDULED.values():
        assert minutes * 4 <= (first if kind == "reminder" else others)


def test_the_error_workflow_names_the_kind_of_each_workflow():
    body = http(load("operator-alert.json"))["parameters"]["jsonBody"]
    for workflow_id, (kind, _) in workflows.SCHEDULED.items():
        assert f"{workflow_id}: '{kind}'" in body
        assert re.fullmatch(r"[A-Za-z0-9_-]{1,36}", workflow_id)  # what POST /alerts accepts
    assert not re.search(r"message|error|name|stack", body)


def _spoil(change):
    workflow = copy.deepcopy(load("send-due-messages.json"))
    change(workflow)
    return workflows.problems("send-due-messages.json", workflow)


@pytest.mark.parametrize(
    "change, complaint",
    [
        (lambda w: http(w)["parameters"].update(url="https://evil.example/"), "not http://internal-api"),
        (lambda w: http(w)["parameters"].update(url="http://internal-api:8001.evil.example/internal/automation/"), "not http://"),
        (lambda w: http(w)["parameters"].update(url="={{ $json.url }}"), "not http://internal-api"),
        (lambda w: http(w)["parameters"].update(sendHeaders=True), "own headers"),
        (lambda w: http(w)["parameters"]["options"].update(proxy="http://evil.example"), "proxy"),
        (lambda w: http(w).update(credentials={"httpBearerAuth": {"id": "x", "name": "y", "token": "z"}}), "credential"),
        (lambda w: w["nodes"][0].update(type="n8n-nodes-base.code"), "not allowed"),
        (lambda w: w["nodes"][0].update(type="n8n-nodes-community.httpRequest"), "not allowed"),
        (lambda w: w["nodes"][0].update(notes="call Priya"), "notes"),
        (lambda w: w["nodes"][2]["parameters"].update(x="dGhpcyBpcyBub3QgYSByZWFsIHRva2VuIGJ1dCBsb25n"), "secret"),
        (lambda w: w["nodes"][2]["parameters"].update(x="see ftp://evil.example"), "another address"),
        (lambda w: w.update(pinData={"Read the due list": []}), "pinData"),
        (lambda w: w.update(staticData={}), "staticData"),
        (lambda w: w.update(id="somethingelse"), "id"),
    ],
)
def test_what_may_not_be_committed(change, complaint):
    assert any(complaint in problem for problem in _spoil(change)), _spoil(change)


def test_a_scheduled_workflow_must_keep_its_rhythm_and_its_alarm():
    workflow = load("reminder.json")
    del workflow["settings"]["errorWorkflow"]
    workflow["nodes"][0]["parameters"]["rule"]["interval"][0]["minutesInterval"] = 50
    found = "\n".join(workflows.problems("reminder.json", workflow))
    assert "error workflow" in found and "every 5 minutes" in found


def test_tidy_drops_what_n8n_adds(tmp_path, monkeypatch):
    export, target = tmp_path / "export.json", tmp_path / "workflows"
    target.mkdir()
    exported = []
    for name in workflows.FILES:
        extra = {"createdAt": "x", "versionId": "y", "shared": [{"project": "Priya"}], "pinData": {}, "staticData": None, "active": True}
        exported.append({**load(name), **extra})
    export.write_text(json.dumps(exported), encoding="utf-8")
    monkeypatch.setattr(workflows, "FOLDER", target)
    workflows.tidy(export)
    for name in workflows.FILES:
        committed = ROOT / "infra/n8n/workflows" / name
        assert (target / name).read_text(encoding="utf-8") == committed.read_text(encoding="utf-8")
    export.write_text(json.dumps(exported[1:]), encoding="utf-8")
    with pytest.raises(SystemExit, match="nothing was written"):
        workflows.tidy(export)


# --- docker-compose.yml ----------------------------------------------------------------------------

def test_n8n_loads_only_the_nodes_the_workflows_use():
    env = COMPOSE["services"]["n8n"]["environment"]
    assert set(json.loads(env["NODES_INCLUDE"])) == workflows.NODE_TYPES
    used = {n["type"] for name in workflows.FILES for n in load(name)["nodes"]}
    assert used == workflows.NODE_TYPES
    # NODES_EXCLUDE replaces n8n's default list, so it must repeat it.
    assert {"n8n-nodes-base.executeCommand", "n8n-nodes-base.localFileTrigger"} <= set(json.loads(env["NODES_EXCLUDE"]))


def test_n8n_is_locked_in_and_gets_none_of_our_settings():
    services, networks = COMPOSE["services"], COMPOSE["networks"]
    n8n, editor = services["n8n"], services["n8n-editor"]
    assert "ports" not in n8n and "ports" not in services["internal-api"]
    assert editor["ports"] == ["127.0.0.1:5678:5678"]
    assert re.fullmatch(r"n8nio/n8n:3\.\d+\.\d+@sha256:[0-9a-f]{64}", n8n["image"])
    assert n8n["env_file"] == "infra/n8n/.env"
    assert not any(re.search(r"DATABASE|REDIS|SECRET|RESEND", name) for name in n8n["environment"])
    for name in n8n["networks"]:
        assert networks[name]["internal"] is True
        assert networks[name]["driver_opts"] == {"com.docker.network.bridge.gateway_mode_ipv4": "isolated"}
    shared = {name for name, service in services.items() if set(service.get("networks", ["default"])) & set(n8n["networks"])}
    assert shared == {"n8n", "internal-api", "n8n-editor"}
    assert not set(editor["networks"]) & set(services["internal-api"]["networks"])
