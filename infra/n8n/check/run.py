"""Does the pinned n8n, with the committed workflows, do what we rely on?

    python infra/n8n/check/run.py            about two minutes; needs Docker, nothing else
    python infra/n8n/check/run.py --keep     leave the containers running afterwards

Its own Compose project (n8n-check) with its own databases in memory and its own n8n
volume: development data, and the n8n you use, are not touched. The workflows are the
committed ones; only the time between two runs is shortened, from minutes to seconds.
gate.py stands between n8n and the internal API and injects the faults listed there.
"""
import copy
import io
import json
import subprocess
import sys
import tarfile
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE.parent))
sys.dont_write_bytecode = True
import workflows  # noqa: E402

PROJECT = "n8n-check"
COMPOSE = ["docker", "compose", "-p", PROJECT, "-f", "docker-compose.yml", "-f", "infra/n8n/check/compose.yml"]
# Seconds between two runs. no_show: shorter than the gate's 8 s delay, so runs overlap.
EVERY = {"reminder": 20, "review_request": 18, "no_show": 6, "daily_summary": 30}
PAUSE = 5  # between two tries, in the workflow
DEADLINE = 120  # seconds after publishing
ID = {kind: workflow_id for workflow_id, (kind, _) in workflows.SCHEDULED.items()}


def sh(command: list[str], data: bytes | None = None, check: bool = True, timeout: int = 120) -> str:
    result = subprocess.run(command, cwd=ROOT, input=data, capture_output=True, timeout=timeout)
    if check and result.returncode:
        raise RuntimeError(f"{' '.join(command[:12])} ...: exit {result.returncode}\n{(result.stdout + result.stderr).decode(errors='replace')[-3000:]}")
    return result.stdout.decode("utf-8", errors="replace")


def compose(*args: str, **kw) -> str:
    return sh([*COMPOSE, *args], **kw)


def n8n(*args: str) -> str:
    return compose("exec", "-T", "n8n", "n8n", *args, check=False)


def gate(action: str = "requests") -> list[dict]:
    code = f"import urllib.request as u; print(u.urlopen('http://127.0.0.1:8002/{action}').read().decode())"
    return json.loads(compose("exec", "-T", "internal-api", "python", "-c", code))


def emails() -> list[dict]:
    code = (
        "import json; from app.queue import redis_client as r; "
        "print(json.dumps([json.loads(m) for k in r().scan_iter('test:outbox:*') for m in r().lrange(k, 0, -1)]))"
    )
    return json.loads(compose("exec", "-T", "email-worker", "python", "-c", code))


def sql(statement: str) -> None:
    compose("exec", "-T", "postgres", "psql", "-U", "owner", "-d", "platform", "-v", "ON_ERROR_STOP=1", "-c", statement)


# --- preparing ---------------------------------------------------------------------------------

def shortened() -> dict[str, dict]:
    """The committed workflows with seconds for minutes, and proof that nothing else changed."""
    out = {}
    for name in workflows.FILES:
        committed = json.loads((workflows.FOLDER / name).read_text(encoding="utf-8"))
        workflow = copy.deepcopy(committed)
        if committed["id"] in workflows.SCHEDULED:
            trigger = next(n for n in workflow["nodes"] if n["type"].endswith(".scheduleTrigger"))
            original = trigger["parameters"]
            trigger["parameters"] = {"rule": {"interval": [
                {"field": "seconds", "secondsInterval": EVERY[workflows.SCHEDULED[committed["id"]][0]]}
            ]}}
            undone = copy.deepcopy(workflow)
            next(n for n in undone["nodes"] if n["type"].endswith(".scheduleTrigger"))["parameters"] = original
            assert undone == committed
        else:
            assert workflow == committed
        out[name] = workflow
    return out


def other_hosts() -> dict:
    """A workflow of the check's own, for two limits that n8n itself must keep.

    Plain: calls n8n-editor, which is on n8n's network, so only its SSRF settings can stop it.
    With credential: calls internal-api, which those settings allow, with a credential that is
    limited to a different host. That shows the limit works as credential.ps1 writes it."""
    def node(name, kind, version, parameters, **more):
        return {"name": name, "id": name, "type": f"n8n-nodes-base.{kind}", "typeVersion": version,
                "position": [0, 0], "parameters": parameters, **more}

    other = {"url": "http://n8n-editor:5678/healthz", "options": {"timeout": 5000}}
    limited = {"url": "http://internal-api:8001/health/ready", "options": {},
               "authentication": "genericCredentialType", "genericAuthType": "httpBearerAuth"}
    report = "={{ JSON.stringify({ plain: $('Plain').last().json, with_credential: $('With credential').last().json }) }}"
    chain = ["Start", "Plain", "With credential", "Report"]
    return {
        "id": "checkOtherHost01", "name": "Check: other hosts", "settings": {"executionOrder": "v1"},
        "nodes": [
            node("Start", "scheduleTrigger", 1.4, {"rule": {"interval": [{"field": "seconds", "secondsInterval": 10}]}}),
            node("Plain", "httpRequest", 4.5, other, onError="continueRegularOutput"),
            node("With credential", "httpRequest", 4.5, limited, onError="continueRegularOutput",
                 credentials={"httpBearerAuth": {"id": "checkElsewhere01", "name": "elsewhere"}}),
            node("Report", "httpRequest", 4.5, {
                "method": "POST", "url": workflows.API + "check-report", "sendBody": True, "specifyBody": "json",
                "jsonBody": report, "options": {}}),
        ],
        "connections": {a: {"main": [[{"node": b, "type": "main", "index": 0}]]} for a, b in zip(chain, chain[1:])},
    }


def code_node() -> dict:
    return {
        "id": "checkCodeNode001", "name": "Check: code node", "settings": {"executionOrder": "v1"},
        "nodes": [
            {"name": "Start", "id": "a", "type": "n8n-nodes-base.scheduleTrigger", "typeVersion": 1.4, "position": [0, 0],
             "parameters": {"rule": {"interval": [{"field": "hours"}]}}},
            {"name": "Code", "id": "b", "type": "n8n-nodes-base.code", "typeVersion": 2, "position": [200, 0],
             "parameters": {"jsCode": "return []"}},
        ],
        "connections": {"Start": {"main": [[{"node": "Code", "type": "main", "index": 0}]]}},
    }


def start_backend() -> tuple[dict, str]:
    compose("up", "-d", "--wait", "postgres", "redis")
    compose("run", "--rm", "-T", "api", "alembic", "upgrade", "head")
    seeded = compose("run", "--rm", "-T", "-e", "PYTHONPATH=/srv", "-v", f"{HERE.as_posix()}:/check:ro", "api", "python", "/check/seed.py")
    token = compose("run", "--rm", "-T", "api", "python", "-m", "app.automation.credential", "create").strip()
    compose("up", "-d", "api", "backend-internal", "email-worker", "outbox-publisher")
    return json.loads(seeded), token


def start_n8n() -> None:
    compose("up", "-d", "--no-deps", "--wait", "internal-api", "n8n", "n8n-editor")


def load(token: str) -> None:
    # As credential.ps1 does it, and one more, for other_hosts().
    credential = [
        {"id": credential_id, "name": host, "type": "httpBearerAuth",
         "data": {"token": token, "allowedHttpRequestDomains": "domains", "allowedDomains": host}}
        for credential_id, host in ((workflows.CREDENTIAL["httpBearerAuth"]["id"], "internal-api"), ("checkElsewhere01", "elsewhere.example"))
    ]
    files = {**shortened(), "other-hosts.json": other_hosts(), "code-node.json": code_node()}
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        for name, content in {"credential": credential, **{f"flows/{n}": w for n, w in files.items()}}.items():
            data = json.dumps(content).encode()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    compose("exec", "-T", "n8n", "tar", "-xf", "-", "-C", "/tmp", data=buffer.getvalue())
    for text, wanted in (
        (n8n("import:credentials", "--input=/tmp/credential"), "Successfully imported 2 credentials"),
        (n8n("import:workflow", "--separate", "--input=/tmp/flows"), f"Successfully imported {len(files)} workflows"),
    ):
        if wanted not in text:
            raise RuntimeError(f"import: expected {wanted!r}, got:\n{text}")
    compose("exec", "-T", "n8n", "rm", "/tmp/credential")


def isolation() -> list[tuple[bool, str]]:
    addresses = []
    for service, port in (("postgres", 5432), ("redis", 6379), ("api", 8000)):
        container = compose("ps", "-q", service).strip()
        networks = json.loads(sh(["docker", "inspect", container]))[0]["NetworkSettings"]["Networks"]
        addresses += [f"{network['IPAddress']}:{port}" for network in networks.values()]
    script = (HERE.parent / "isolation.mjs").read_bytes()
    out = compose("exec", "-T", "n8n", "node", "--input-type=module", "-", *addresses, data=script, check=False)
    lines = [line for line in out.splitlines() if line.strip()]
    return [(line.startswith("ok"), f"isolation: {line[6:]}") for line in lines] or [(False, "isolation: no answer")]


# --- judging -------------------------------------------------------------------------------------

class Run:
    """Everything the gate saw and the mailbox got, up to now."""

    def __init__(self, expected: dict, seen: list[dict], mail: list[dict]):
        self.expected, self.seen, self.mail = expected, seen, mail

    def calls(self, kind: str, what: str) -> list[dict]:
        return [r for r in self.seen if r["kind"] == kind and r["what"] == what]

    def got(self, kind: str) -> Counter:
        wanted = set(self.expected[kind])
        return Counter(m["to"] for m in self.mail if m["to"] in wanted)

    def once_each(self, kind: str, but: int = 0) -> bool:
        got = self.got(kind)
        return len(got) == len(self.expected[kind]) - but and set(got.values()) == {1}

    def operator(self, subject: str, words: str) -> int:
        return sum(m["subject"] == subject and words in m["text"] for m in self.mail)


def tries(calls: list[dict]) -> Counter:
    return Counter(c["item"] for c in calls)


def reminders(run: Run) -> list[tuple[bool, str]]:
    lists, sent = run.calls("reminder", "due"), run.calls("reminder", "messages")
    spoiled = next((c for c in sent if c["status"] == 503), None)
    again = [c for c in sent if spoiled and c["item"] == spoiled["item"] and c is not spoiled]
    return [
        (len(lists) >= 2 and [r.get("answer") for r in lists[:2]] == [100, 5] and lists[0]["query"] != lists[1]["query"],
         "reminder: both pages of the due list are read, 100 and 5 items"),
        (len(tries(sent)) == 105, "reminder: all 105 items are sent back"),
        (sum(c.get("answer") == ["refused", "no_email_address"] for c in sent) == 1, "reminder: one is refused, once, and that is no failure"),
        (spoiled is not None and len(again) == 1 and again[0]["status"] == 200 and again[0]["at"] - spoiled["at"] >= PAUSE,
         "reminder: a 503 is tried again after a pause, and succeeds"),
        (run.once_each("reminder"), "reminder: 104 people get one email each"),
        (not run.calls("reminder", "alerts"), "reminder: the run does not count as failed"),
    ]


def review_requests(run: Run) -> list[tuple[bool, str]]:
    lists, sent = run.calls("review_request", "due"), run.calls("review_request", "messages")
    first = [c for c in sent if len(lists) > 1 and c["at"] < lists[1]["at"]]
    bad = [c for c in first if c["status"] == 500]
    alerts = run.calls("review_request", "alerts")
    return [
        (len(bad) == 3 and len(tries(bad)) == 1, "review request: an item that fails every time is tried 3 times"),
        (sum(c["status"] == 200 for c in first) == 3, "review request: it does not stop the other three"),
        (run.once_each("review_request", but=1), "review request: they get one email each"),
        (len(alerts) >= 2 and [a.get("answer") for a in alerts[:2]] == [["queued", None], ["limited", None]]
         and all(a["workflow"] == ID["review_request"] for a in alerts),
         "review request: every failed run is reported, and only the first makes an email"),
        (run.operator("An automatic email workflow failed", ID["review_request"]) == 1, "review request: the operator gets one email"),
    ]


def daily_summaries(run: Run) -> list[tuple[bool, str]]:
    lists, sent = run.calls("daily_summary", "due"), run.calls("daily_summary", "messages")
    first = [c for c in sent if len(lists) > 1 and c["at"] < lists[1]["at"]]
    return [
        ([c["status"] for c in first] == ["timeout"] + ["closed"] * 4 and len(tries(first)) == 2,
         "daily summary: 5 requests in a row without an answer stop the run"),
        (any(a["workflow"] == ID["daily_summary"] for a in run.calls("daily_summary", "alerts")), "daily summary: that run counts as failed"),
        (run.once_each("daily_summary"), "daily summary: the next run sends all four, once"),
    ]


def missed_visits(run: Run) -> list[tuple[bool, str]]:
    lists, sent = run.calls("no_show", "due"), run.calls("no_show", "messages")
    return [
        (len(lists) >= 2 and lists[1]["at"] - lists[0]["at"] < 8 and [r.get("answer") for r in lists[:2]] == [4, 4],
         "no-show: two runs at once hold the same four items"),
        (len(tries(sent)) == 4 and set(tries(sent).values()) == {2}, "no-show: both send every item back"),
        (run.once_each("no_show"), "no-show: each person gets one email"),
    ]


def limits(run: Run) -> list[tuple[bool, str]]:
    reports = [r["body"] for r in run.seen if r["what"] == "check-report"]
    report = reports[0] if reports else {}
    return [
        ("restricted" in json.dumps(report.get("plain", "")), "limits: a workflow cannot call another host"),
        ("omain not allowed" in json.dumps(report.get("with_credential", "")) and "status" not in report.get("with_credential", {}),
         "limits: a credential is not sent to a host it is not meant for"),
    ]


def wait_for(judge, expected: dict, until: float) -> list[tuple[bool, str]]:
    while True:
        with ThreadPoolExecutor() as pool:
            seen, mail = pool.submit(gate), pool.submit(emails)
            verdict = judge(Run(expected, seen.result(), mail.result()))
        if all(ok for ok, _ in verdict) or time.time() > until:
            return verdict
        time.sleep(2)


def credential_and_silence(expected: dict, until: float) -> list[tuple[bool, str]]:
    """Once the overlap has been seen, no_show calls with a wrong credential, and later the right one."""
    first = wait_for(missed_visits, expected, until)
    before = len(gate("wrong-credential/no_show"))

    def refused(run: Run) -> list[tuple[bool, str]]:
        # The runs that already had their list when the credential changed are done after 8 s.
        calls = [r for r in run.seen[before:] if r["kind"] == "no_show"]
        lists = [r for r in calls if r["what"] == "due"]
        gaps = [b["at"] - a["at"] for a, b in zip(lists, lists[1:])]
        return [
            (len(lists) >= 3 and {r["status"] for r in lists} == {401} and all(g > EVERY["no_show"] - 2 for g in gaps),
             "wrong credential: one request per run, never repeated"),
            (not any(r["what"] == "messages" and r["status"] == 200 for r in calls), "wrong credential: nothing is accepted"),
            (any(r["what"] == "alerts" for r in calls) and {r["status"] for r in calls if r["what"] == "alerts"} == {401},
             "wrong credential: the first alarm cannot get through (the known limit)"),
            (run.operator("Automatic emails have stopped", "no_show") == 1, "wrong credential: the dead man's switch tells the operator, once"),
        ]

    # Over an hour of silence, without waiting for it.
    sql("UPDATE automation_polls SET last_ok_at = now() - interval '61 minutes' WHERE kind = 'no_show'")
    second = wait_for(refused, expected, until)
    gate("right-credential/no_show")
    third = wait_for(
        lambda run: [(run.operator("Automatic emails are running again", "no_show") == 1, "right credential again: the operator hears that it is over, once")],
        expected, until,
    )
    return first + second + third


# --- the whole thing ----------------------------------------------------------------------------------

def main() -> int:
    keep, started = "--keep" in sys.argv, time.time()

    def say(line: str) -> None:
        print(f"[{time.time() - started:4.0f} s] {line}", flush=True)

    if found := workflows.check():
        print("\n".join(found))
        return 1
    compose("down", "-v", "--remove-orphans")
    verdict: list[tuple[bool, str]] = []
    try:
        say("building the backend image")
        sh(["docker", "build", "-q", "-t", "n8n-check-backend", "backend"], timeout=600)
        say("starting n8n and the backend")
        with ThreadPoolExecutor() as pool:
            backend, ours = pool.submit(start_backend), pool.submit(start_n8n)
            (expected, token), _ = backend.result(), ours.result()
        say("importing and publishing")
        with ThreadPoolExecutor() as pool:
            isolated = pool.submit(isolation)
            load(token)
            # The called ones first: a workflow cannot be published before what it calls.
            list(pool.map(lambda i: n8n("publish:workflow", f"--id={i}"), [workflows.SEND, workflows.ALERT]))
            others = [*workflows.SCHEDULED, "checkOtherHost01", "checkCodeNode001"]
            answers = dict(zip(others, pool.map(lambda i: n8n("publish:workflow", f"--id={i}"), others)))
            verdict += isolated.result()
        verdict.append(("applies this change shortly" not in answers["checkCodeNode001"], "limits: a workflow with a Code node cannot be published"))
        for workflow_id in workflows.SCHEDULED:
            verdict.append(("applies this change shortly" in answers[workflow_id], f"published: {workflow_id}"))
        say("watching the runs")
        until = time.time() + DEADLINE
        with ThreadPoolExecutor() as pool:
            jobs = [pool.submit(wait_for, judge, expected, until) for judge in (reminders, review_requests, daily_summaries, limits)]
            jobs.append(pool.submit(credential_and_silence, expected, until))
            for job in jobs:
                verdict += job.result()
        # Nobody got a second email from a later run.
        seen, mail = gate(), emails()
        run = Run(expected, seen, mail)
        verdict.append((all(set(run.got(k).values()) == {1} for k in expected), "at the end: still nobody has two emails"))
    finally:
        for ok, line in verdict:
            print(f"{'ok  ' if ok else 'FAIL'}  {line}")
        failed = not verdict or not all(ok for ok, _ in verdict) or sys.exc_info()[0] is not None
        if failed:
            logs = ROOT / "n8n-check.log"
            logs.write_text(compose("logs", "--no-color", check=False), encoding="utf-8")
            try:
                logs.with_suffix(".json").write_text(json.dumps(gate(), indent=1), encoding="utf-8")
            except RuntimeError:
                pass
            print(f"\nthe containers' output: {logs}")
        if not keep:
            compose("down", "-v", "--remove-orphans")
    say("failed" if failed else "all good")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
