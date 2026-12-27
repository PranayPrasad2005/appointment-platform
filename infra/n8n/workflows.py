"""The committed n8n workflows: tidy an export, and check what may be in them.

    python infra/n8n/workflows.py tidy <export file>    into infra/n8n/workflows (export.ps1 does this)
    python infra/n8n/workflows.py check                 also run by pytest, so by CI

Only the standard library, so it runs without the venv.
"""
import json
import re
import sys
from pathlib import Path

FOLDER = Path(__file__).parent / "workflows"
API = "http://internal-api:8001/internal/automation/"
CREDENTIAL = {"httpBearerAuth": {"id": "autoInternalApi1", "name": "internal-api"}}

SEND, ALERT = "autoSendDue00001", "autoOpAlert00001"
# Workflow id: (kind, minutes between polls). Migration 0016 allows a silence of 30 and 60 minutes.
SCHEDULED = {
    "autoReminder0001": ("reminder", 5),
    "autoReview000001": ("review_request", 15),
    "autoNoShow000001": ("no_show", 15),
    "autoSummary00001": ("daily_summary", 15),
}
FILES = {
    "send-due-messages.json": SEND,
    "operator-alert.json": ALERT,
    "reminder.json": "autoReminder0001",
    "review-request.json": "autoReview000001",
    "no-show.json": "autoNoShow000001",
    "daily-summary.json": "autoSummary00001",
}
# The same list as NODES_INCLUDE in docker-compose.yml.
NODE_TYPES = {
    "n8n-nodes-base." + name
    for name in (
        "scheduleTrigger", "executeWorkflow", "executeWorkflowTrigger", "errorTrigger", "httpRequest", "set",
        "switch", "splitOut", "splitInBatches", "wait", "stopAndError",
    )
}
# Everything else in an export is n8n's bookkeeping (dates, versions, owner) or could hold
# data of a run (pinData, staticData).
KEEP = ("id", "name", "nodes", "connections", "settings")
SECRET = re.compile(r"[A-Za-z0-9_\-+/=]{32,}")  # our token has 43 of these
UUID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")


def tidied(workflow: dict) -> dict:
    return {key: workflow[key] for key in KEEP}


def as_text(workflow: dict) -> str:
    return json.dumps(workflow, indent=2, ensure_ascii=False) + "\n"


def tidy(source: Path) -> None:
    """source: what `n8n export:workflow --all` writes, one list."""
    exported = {workflow["id"]: tidied(workflow) for workflow in json.loads(source.read_text(encoding="utf-8"))}
    for name, workflow_id in FILES.items():
        if workflow_id not in exported:
            sys.exit(f"the export has no workflow {workflow_id} ({name}): nothing was written")
    for name, workflow_id in FILES.items():
        (FOLDER / name).write_text(as_text(exported[workflow_id]), encoding="utf-8", newline="\n")
        print(f"wrote {name}")
    for extra in exported.keys() - set(FILES.values()):
        print(f"not ours, left out: {extra} ({exported[extra]['name']})")


def _strings(value):
    if isinstance(value, dict):
        for key, inner in value.items():
            yield key
            yield from _strings(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from _strings(inner)
    elif isinstance(value, str):
        yield value


def problems(name: str, workflow: dict) -> list[str]:
    """Why this file may not be committed; empty if it may."""
    found = []
    if workflow.get("id") != FILES.get(name):
        found.append(f"id {workflow.get('id')!r}, expected {FILES.get(name)!r}")
    if extra := set(workflow) - set(KEEP):
        found.append(f"has {sorted(extra)}: run export.ps1, which removes them")
    for node in workflow["nodes"]:
        where, parameters = node["name"], node["parameters"]
        if node["type"] not in NODE_TYPES:
            found.append(f"{where}: node type {node['type']} is not allowed")
        if "pinData" in node or "notes" in node:
            found.append(f"{where}: pinned data or notes")
        if node["type"].endswith(".httpRequest"):
            # The host is plain text, never an expression: "=" may only start what follows it.
            if not parameters.get("url", "").removeprefix("=").startswith(API):
                found.append(f"{where}: calls {parameters.get('url')!r}, not {API}")
            if node.get("credentials") != CREDENTIAL:
                found.append(f"{where}: must use the credential {CREDENTIAL}, by id and name only")
            if parameters.get("sendHeaders") or "proxy" in parameters.get("options", {}):
                found.append(f"{where}: own headers or a proxy")
        elif node.get("credentials"):
            found.append(f"{where}: has credentials")
    for value in _strings(workflow):
        if re.search(r"\w+://", value.removeprefix("=").removeprefix(API)):
            found.append(f"another address: {value[:80]!r}")
        if SECRET.search(UUID.sub("", value.replace(API, ""))):
            found.append("a string that looks like a secret")
    if workflow.get("id") in SCHEDULED:
        found += _scheduled_problems(workflow)
    return found


def _scheduled_problems(workflow: dict) -> list[str]:
    found = []
    kind, minutes = SCHEDULED[workflow["id"]]
    nodes = {node["type"].split(".")[-1]: node for node in workflow["nodes"]}
    if set(nodes) != {"scheduleTrigger", "executeWorkflow"} or len(workflow["nodes"]) != 2:
        return ["must be a schedule and a call of the shared workflow, nothing else"]
    if nodes["scheduleTrigger"]["parameters"] != {"rule": {"interval": [{"field": "minutes", "minutesInterval": minutes}]}}:
        found.append(f"must run every {minutes} minutes")
    call = nodes["executeWorkflow"]["parameters"]
    if call["workflowId"]["value"] != SEND or call["workflowInputs"]["value"] != {"kind": kind}:
        found.append(f"must call {SEND} with kind {kind}")
    if workflow["settings"].get("errorWorkflow") != ALERT:
        found.append(f"error workflow must be {ALERT}, or nobody hears of a failure")
    return found


def check(folder: Path = FOLDER) -> list[str]:
    names = {path.name for path in folder.glob("*")}
    found = [f"{name}: missing" for name in FILES.keys() - names] + [f"{name}: unknown file" for name in names - FILES.keys()]
    for name in sorted(names & FILES.keys()):
        found += [f"{name}: {p}" for p in problems(name, json.loads((folder / name).read_text(encoding="utf-8")))]
    return found


if __name__ == "__main__":
    if sys.argv[1:] == ["check"]:
        sys.exit("\n".join(check()) or print("workflows: ok"))
    elif len(sys.argv) == 3 and sys.argv[1] == "tidy":
        tidy(Path(sys.argv[2]))
        sys.exit("\n".join(check()) or 0)
    else:
        sys.exit(__doc__)
