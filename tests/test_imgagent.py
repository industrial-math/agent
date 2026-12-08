"""Run with: python -m pytest tests (no network, no GitHub App needed)."""

import hashlib
import hmac
import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from imgagent import commands, jobs, server

C = "IMGAgent"


def comment(body, sender_type="User", pr=False, state="open", issue_body="text"):
    issue = {"number": 7, "state": state, "body": issue_body, "title": "t"}
    if pr:
        issue["pull_request"] = {"url": "x"}
    return {"action": "created", "comment": {"body": body, "id": 1}, "issue": issue,
            "sender": {"login": "pascal", "type": sender_type}}


def T(targets, context=(), **text):
    return {"targets": list(targets), "context": list(context), **text}


@pytest.mark.parametrize("body,kind,args", [
    ("@IMGAgent ask docs How do I add a host?", "ask", T(["docs"], question="How do I add a host?")),
    ("@imgagent  ASK src/ what does\n route do?", "ask", T(["src"], question="what does\n route do?")),
    ("@IMGAgent ask ./src/pkg why?", "ask", T(["src/pkg"], question="why?")),
    ("@IMGAgent ask .github what runs?", "ask", T([".github"], question="what runs?")),
    ("@IMGAgent ask docs,src\nHow does routing work?", "ask", T(["docs", "src"], question="How does routing work?")),
    ("@IMGAgent ask docs , src/ ,docs how?", "ask", T(["docs", "src"], question="how?")),
    ("@IMGAgent ask docs with src how?", "ask", T(["docs"], ["src"], question="how?")),
    ("@IMGAgent ask docs\nwith what tool?", "ask", T(["docs"], question="with what tool?")),
    ("@IMGAgent make docs", "make", T(["docs"], hint="")),
    ("@IMGAgent make docs/ focus on deployment\nand ops", "make", T(["docs"], hint="focus on deployment\nand ops")),
    ("@IMGAgent make docs with src, examples\nshort pages", "make", T(["docs"], ["src", "examples"], hint="short pages")),
    ("@IMGAgent update src require Python 3.13\nalso in CI", "update", T(["src"], task="require Python 3.13\nalso in CI")),
    ("@IMGAgent update docs WITH src,docs\nfix what is outdated", "update", T(["docs"], ["src"], task="fix what is outdated")),
    ("@IMGAgent update docs,tests with src", "update", T(["docs", "tests"], ["src"], task="")),
    ("@IMGAgent change docs with src\nadd a page on deployment", "change", T(["docs"], ["src"], task="add a page on deployment")),
    ("@IMGAgent Change examples drop the old ones", "change", T(["examples"], task="drop the old ones")),
    ("@IMGAgent review docs with src", "review", T(["docs"], ["src"], focus="")),
    ("@IMGAgent review docs,README.md check the install steps", "review", T(["docs", "README.md"], focus="check the install steps")),
    ("@IMGAgent help", "help", {"problem": ""}),
    ("@IMGAgent", "help", {"problem": ""}),
    ("@IMGAgent deploy now", "help", {"problem": "I don't know `deploy now`."}),
    ("@IMGAgent signoff I wrote results/ with Claude", "signoff", {}),
    ("Thanks! @IMGAgent signoff: and I checked it", "signoff", {}),
])
def test_routes_comments(body, kind, args):
    job = commands.route("issue_comment", comment(body), C)
    assert job is not None and job.kind == kind and job.args == args


@pytest.mark.parametrize("body,problem", [
    ("@IMGAgent ask", "needs a folder"),
    ("@IMGAgent ask\ndocs how?", "needs a folder"),
    ("@IMGAgent update ../etc fix", "`../etc` is not a path"),
    ("@IMGAgent ask /etc what?", "not a path"),
    ("@IMGAgent ask src/../.. what?", "not a path"),
    ("@IMGAgent update docs with .git/hooks x", "`.git/hooks` is not a path"),
    ("@IMGAgent ask docs,src/* what?", "`src/*` is not a path"),
    ("@IMGAgent make src", "only knows `docs`"),
    ("@IMGAgent make docs,src", "only knows `docs`"),
    ("@IMGAgent make src", "use `change src`"),
    ("@IMGAgent change", "`change` needs a folder"),
    ("@IMGAgent change ../x add", "not a path"),
    ("@IMGAgent docs change x", "`@IMGAgent change docs ...`"),
    ("@IMGAgent docs ask how?", "action then target: `@IMGAgent ask docs ...`"),
    ("@IMGAgent docs make", "`@IMGAgent make docs ...`"),
    ("@IMGAgent review", "`review` needs a folder"),
    ("@IMGAgent review ../x", "not a path"),
])
def test_bad_targets_get_help(body, problem):
    job = commands.route("issue_comment", comment(body), C)
    assert job.kind == "help" and problem in job.args["problem"]


@pytest.mark.parametrize("raw,clean", [
    ("docs", "docs"), ("docs/", "docs"), ("./src//", "src"), ("src/pkg/", "src/pkg"), ("`src`", "src"),
    ("..", None), (".", None), ("a/./b", None), (".git", None), ("x/.GIT/y", None), ("~", None),
    ("pyproject.toml", "pyproject.toml"), ("a\\b", None),
])
def test_clean_target(raw, clean):
    assert commands.clean_target(raw) == clean


@pytest.mark.parametrize("payload", [
    comment("@IMGAgent make docs", sender_type="Bot"),          # never bots
    comment("just text"),
    comment("mail me at x@IMGAgent signoff"),                   # part of a word
    comment("`@IMGAgent signoff`"),                             # in code
    comment("@IMGAgent signoff", pr=True),                      # signoff is for issues
    comment("@IMGAgent signoff", state="closed"),
    comment("@IMGAgent signoff", issue_body="### What should be recorded?\n\nDeclare files"),
    comment("@IMGAgentX make docs"),
])
def test_ignores(payload):
    assert commands.route("issue_comment", payload, C) is None


def issue_event(action, title="t", body="b", changes=None):
    p = {"action": action, "issue": {"number": 3, "state": "open", "title": title, "body": body},
         "sender": {"login": "pascal", "type": "User"}}
    if changes is not None:
        p["changes"] = changes
    return p


def test_routes_issues():
    j = commands.route("issues", issue_event("opened", "@IMGAgent ask docs install?", "on arm64"), C)
    assert j.kind == "ask" and j.args == T(["docs"], question="install?\n\non arm64")
    j = commands.route("issues", issue_event("opened", "How does routing work?", "@IMGAgent ask src please"), C)
    assert j.args == T(["src"], question="How does routing work?\n\nplease")
    j = commands.route("issues", issue_event("opened", "@IMGAgent ask docs,src with tests", "why?"), C)
    assert j.args == T(["docs", "src"], ["tests"], question="why?")
    assert commands.route("issues", issue_event("opened", "@IMGAgent ask ../x y"), C) is None
    assert commands.route("issues", issue_event("opened", body="@IMGAgent signoff I wrote x"), C).kind == "signoff"
    form = "### What should be recorded?\n\nDeclare files"
    assert commands.route("issues", issue_event("opened", body=form), C).kind == "signoff-form"
    assert commands.route("issues", issue_event("edited", body=form, changes={"body": {}}), C).kind == "signoff-form"
    assert commands.route("issues", issue_event("edited", body=form, changes={"title": {}}), C) is None
    assert commands.route("issues", issue_event("opened", body=form), C, signoff_form=False) is None


def test_job_keys():
    assert commands.Job("make").key("o/r", 7) == "o/r#write"
    assert commands.Job("update").key("o/r", 8) == "o/r#write"
    assert commands.Job("change").key("o/r", 8) == "o/r#write"
    assert commands.Job("review").key("o/r", 8) == "o/r#write"
    assert commands.Job("ask").key("o/r", 7) == "o/r#7"
    assert commands.Job("signoff").key("o/r", 7) == "o/r#7"


def test_signature():
    body = b'{"a": 1}'
    sig = "sha256=" + hmac.new(b"s3cret", body, hashlib.sha256).hexdigest()
    assert server.verify(b"s3cret", body, sig)
    assert not server.verify(b"other", body, sig)
    assert not server.verify(b"s3cret", body, None)
    assert not server.verify(b"s3cret", body, "sha1=abc")


def test_read_outputs(tmp_path):
    f = tmp_path / "out"
    f.write_text("a=1\nrequest<<EOF_x\n### Q\n\nanswer\nEOF_x\nrequester<<EOF_y\npascal\nEOF_y\n")
    assert jobs._read_outputs(f) == {"a": "1", "request": "### Q\n\nanswer", "requester": "pascal"}
    assert jobs._read_outputs(tmp_path / "missing") == {}


def test_pr_body_ticks_the_model():
    body = jobs.pr_body("pascal", "https://x", "@IMGAgent make docs", "Rebuilt.", "claude-opus-5-5", "Review it.",
                        "medium")
    assert "- [x] **Claude Opus 5.5** (Anthropic) [effort=medium]" in body and "- [ ] **Claude Sonnet 5** (Anthropic) [effort=]" in body
    assert "Responsible person: @pascal" in body and "- [x] **G3**" in body and "- [x] **A0**" in body


@pytest.fixture
def running(monkeypatch):
    ran = []
    monkeypatch.setattr(jobs, "run", lambda ctx, job: ran.append((ctx.repo, job.kind)))
    d = server.Dispatcher(None, jobs.Config(), {"industrial-math"}, 1, True)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(b"s3cret", d))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address[1], ran, d
    httpd.shutdown()


def post(port, payload, event="issue_comment", secret=b"s3cret", delivery="d1"):
    body = json.dumps(payload).encode()
    req = urllib.request.Request(f"http://127.0.0.1:{port}/webhook", data=body, method="POST", headers={
        "X-GitHub-Event": event, "X-GitHub-Delivery": delivery, "Content-Type": "application/json",
        "X-Hub-Signature-256": "sha256=" + hmac.new(secret, body, hashlib.sha256).hexdigest()})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, r.read().decode().strip()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode().strip()


def full(payload, owner="industrial-math"):
    return {**payload, "installation": {"id": 1},
            "repository": {"full_name": f"{owner}/agent-sandbox", "name": "agent-sandbox",
                           "owner": {"login": owner}, "default_branch": "main"}}


def test_server_end_to_end(running):
    port, ran, d = running
    assert post(port, {"zen": "hi"}, event="ping", delivery="p") == (200, "pong")
    assert post(port, full(comment("@IMGAgent make docs")), secret=b"wrong") == (401, "bad signature")
    assert post(port, full(comment("@IMGAgent make docs")), delivery="a") == (202, "queued make")
    assert post(port, full(comment("@IMGAgent make docs")), delivery="a") == (200, "already handled")
    assert post(port, full(comment("@IMGAgent make docs"), owner="stranger"), delivery="b")[1] == \
        "ignored: owner stranger is not in IMGAGENT_ALLOWED_OWNERS"
    assert post(port, full(comment("hello")), delivery="c") == (202, "ignored: issue_comment.created by pascal: no @IMGAgent in 'hello'")
    d.pool.shutdown(wait=True)
    assert ran == [("industrial-math/agent-sandbox", "make")]
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz") as r:
        assert r.read() == b"ok\n"


class FakeApp:
    def installation_token(self, installation, repo=None):
        return "tok"

    def identity(self, token=None):
        return "imgagent", 42


def fake_context(monkeypatch, tmp_path, payload, origin):
    """A Context whose clones come from a local repository and whose API calls are recorded."""
    calls = []
    monkeypatch.setattr(jobs.github, "clone", lambda repo, token, dest, **kw: __import__("subprocess").run(
        ["git", "clone", "-q", str(origin), str(dest)], check=True))
    monkeypatch.setattr(jobs.github, "set_token", lambda *a: None)
    ctx = jobs.Context(FakeApp(), jobs.Config(anthropic_api_key="k"), "issue_comment", full(payload))

    def api(method, path, body=None, ok404=False):
        calls.append((method, path, body))
        if path.endswith("/permission"):
            return {"permission": "write"}
        if path.endswith("/pulls"):
            return {"number": 9, "html_url": "https://github.com/o/r/pull/9"}
        return {}
    monkeypatch.setattr(ctx, "api", api)
    return ctx, calls


def make_origin(tmp_path, files):
    import subprocess
    origin = tmp_path / "origin"
    work = tmp_path / "work"
    subprocess.run(["git", "init", "-q", "-b", "main", str(work)], check=True)
    for rel, text in files.items():
        (work / rel).parent.mkdir(parents=True, exist_ok=True)
        (work / rel).write_text(text)
    g = ["git", "-C", str(work), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run(g + ["add", "-A"], check=True)
    subprocess.run(g + ["commit", "-qm", "init"], check=True)
    subprocess.run(["git", "clone", "-q", "--bare", str(work), str(origin)], check=True)
    return origin


def fake_script(tmp_path, monkeypatch, rel, code):
    path = tmp_path / "scripts" / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("import os, sys, pathlib\nroot = pathlib.Path(os.environ['REPO_ROOT'])\n" + code)
    monkeypatch.setattr(jobs, "SCRIPTS", tmp_path / "scripts")


def branch_files(origin, prefix):
    import subprocess
    git = lambda *a: subprocess.run(["git", "-C", str(origin), *a], capture_output=True, text=True).stdout
    branches = git("branch", "--list", prefix + "*").split()
    assert len(branches) == 1
    return branches[0], git("diff", "--name-status", "main", branches[0]).split("\n")


def test_make_docs_opens_a_pull_request(monkeypatch, tmp_path):
    import subprocess
    origin = make_origin(tmp_path, {"docs/index.md": "# Home\n", "zensical.toml": '[project]\nnav = [\n  "index.md",\n]\n'})
    fake_script(tmp_path, monkeypatch, "docs/write_docs.py",
                "(root / 'docs' / 'new.md').write_text('# New\\n')\n"
                "pathlib.Path(os.environ['SUMMARY_FILE']).write_text(f'{sys.argv[1]}: added docs/new.md\\n')\n")
    payload = comment("@IMGAgent make docs")
    payload["comment"]["html_url"] = "https://github.com/o/r/issues/7#c1"
    ctx, calls = fake_context(monkeypatch, tmp_path, payload, origin)
    jobs.do_make(ctx, commands.Job("make", T(["docs"], hint="")))

    branch, changed = branch_files(origin, "imgagent/make-docs-")
    assert changed[0] == "A\tdocs/new.md"
    author = subprocess.run(["git", "-C", str(origin), "log", "-1", "--format=%an <%ae>", branch],
                            capture_output=True, text=True).stdout.strip()
    assert author == "imgagent[bot] <42+imgagent[bot]@users.noreply.github.com>"
    pr = next(b for m, p, b in calls if p.endswith("/pulls"))
    assert pr["head"] == branch and pr["base"] == "main" and "make: added docs/new.md" in pr["body"]
    assert calls[-1][2]["body"].endswith("`make docs` is ready for review: https://github.com/o/r/pull/9")


def test_update_only_commits_edits_in_scope(monkeypatch, tmp_path):
    origin = make_origin(tmp_path, {"src/a.py": "V = 1\n", "lib/b.py": "V = 1\n", "pyproject.toml": "py = 3.12\n",
                                    ".github/workflows/ci.yml": "py: 3.12\n", "src/gone.py": "x\n",
                                    "tests/t.py": "V = 1\n"})
    fake_script(tmp_path, monkeypatch, "repo/update.py",
                "assert os.environ['TARGETS'] == 'src,tests' and os.environ['CONTEXT'] == 'lib'\n"
                "assert os.environ['TASK'] == 'bump'\n"
                "for rel in ('src/a.py', 'tests/t.py', 'lib/b.py', 'pyproject.toml', '.github/workflows/ci.yml'):\n"
                "    (root / rel).write_text('changed\\n')\n"
                "(root / 'src' / 'new.py').write_text('new\\n')\n"
                "(root / 'src' / 'gone.py').unlink()\n"
                "pathlib.Path(os.environ['SUMMARY_FILE']).write_text('- bumped\\n')\n")
    payload = comment("@IMGAgent update src,tests with lib bump")
    payload["comment"]["html_url"] = "https://github.com/o/r/issues/7#c1"
    ctx, calls = fake_context(monkeypatch, tmp_path, payload, origin)
    jobs.do_update(ctx, commands.Job("update", T(["src", "tests"], ["lib"], task="bump")))

    branch, changed = branch_files(origin, "imgagent/update-src-tests-")
    assert sorted(c for c in changed if c) == ["M\tpyproject.toml", "M\tsrc/a.py", "M\ttests/t.py"]
    pr = next(b for m, p, b in calls if p.endswith("/pulls"))
    assert "`update src,tests with lib` is ready" in calls[-1][2]["body"]
    assert pr["title"] == "src, tests: bump" and "Task: bump" in pr["body"] and "- bumped" in pr["body"]


def test_change_commits_added_and_deleted_files_only_in_the_targets(monkeypatch, tmp_path):
    origin = make_origin(tmp_path, {"docs/a.md": "# A\n", "docs/old.md": "# Old\n", "src/x.py": "x = 1\n",
                                    "zensical.toml": 'nav = ["a.md", "old.md"]\n', "top.md": "top\n",
                                    ".github/workflows/ci.yml": "ci\n"})
    fake_script(tmp_path, monkeypatch, "repo/update.py",
                "assert os.environ['MODE'] == 'change' and os.environ['TARGETS'] == 'docs'\n"
                "assert os.environ['CONTEXT'] == 'src' and os.environ['TASK'] == 'replace old with new'\n"
                "(root / 'docs' / 'a.md').write_text('# A, see new\\n')\n"
                "(root / 'docs' / 'old.md').unlink()\n"
                "(root / 'docs' / 'guide').mkdir()\n"
                "(root / 'docs' / 'guide' / 'new.md').write_text('# New\\n')\n"
                "(root / 'zensical.toml').write_text('nav = [\"a.md\", \"guide/new.md\"]\\n')\n"
                "(root / 'top.md').unlink()\n"                       # top-level files are only edited
                "(root / 'extra.md').write_text('no\\n')\n"
                "(root / 'src' / 'x.py').unlink()\n"                  # context: never
                "(root / 'src' / 'y.py').write_text('no\\n')\n"
                "(root / '.github' / 'workflows' / 'new.yml').write_text('no\\n')\n"
                "pathlib.Path(os.environ['SUMMARY_FILE']).write_text('- replaced\\n')\n")
    payload = comment("@IMGAgent change docs with src replace old with new")
    payload["comment"]["html_url"] = "https://github.com/o/r/issues/7#c1"
    ctx, calls = fake_context(monkeypatch, tmp_path, payload, origin)
    jobs.do_change(ctx, commands.Job("change", T(["docs"], ["src"], task="replace old with new")))

    branch, changed = branch_files(origin, "imgagent/change-docs-")
    assert sorted(c for c in changed if c) == ["A\tdocs/guide/new.md", "D\tdocs/old.md", "M\tdocs/a.md",
                                               "M\tzensical.toml"]
    pr = next(b for m, p, b in calls if p.endswith("/pulls"))
    assert pr["title"] == "docs: replace old with new" and "- replaced" in pr["body"]
    assert "add or delete files in `docs`" in pr["body"]
    assert "`change docs with src` is ready" in calls[-1][2]["body"]


def test_change_asks_for_a_task(monkeypatch, tmp_path):
    origin = make_origin(tmp_path, {"docs/a.md": "# A\n"})
    ctx, calls = fake_context(monkeypatch, tmp_path, comment("@IMGAgent change docs"), origin)
    jobs.do_change(ctx, commands.Job("change", T(["docs"], task="")))
    assert "write what to do after `@IMGAgent change docs`" in calls[-1][2]["body"]
    jobs.do_change(ctx, commands.Job("change", T(["nope"], task="x")))
    assert "there is no `nope`" in calls[-1][2]["body"]


def test_update_and_ask_check_the_target(monkeypatch, tmp_path):
    origin = make_origin(tmp_path, {"src/a.py": "V = 1\n"})
    ctx, calls = fake_context(monkeypatch, tmp_path, comment("@IMGAgent update lib x"), origin)
    jobs.do_update(ctx, commands.Job("update", T(["src"], ["lib", "doc"], task="x")))
    assert "there is no `lib`, `doc` in this repository" in calls[-1][2]["body"]
    jobs.do_update(ctx, commands.Job("update", T(["src"], task="")))
    assert "write what to do after `@IMGAgent update src`" in calls[-1][2]["body"]
    jobs.do_ask(ctx, commands.Job("ask", T(["src", "nope"], question="why?")))
    assert "there is no `nope`" in calls[-1][2]["body"]
    jobs.do_make(ctx, commands.Job("make", T(["docs"], ["nope"], hint="")))
    assert "there is no `nope`" in calls[-1][2]["body"]


def test_find_target_and_scope(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "out").symlink_to("/etc")
    assert jobs.find_target(tmp_path, "src") == tmp_path / "src"
    assert jobs.find_target(tmp_path, "out") is None and jobs.find_target(tmp_path, "nope") is None
    assert jobs.in_scope("src/a.py", ["src"]) and jobs.in_scope("pyproject.toml", ["src"])
    assert jobs.in_scope("tests/t.py", ["src", "tests"])
    assert not jobs.in_scope("srcx/a.py", ["src"]) and not jobs.in_scope("lib/a.py", ["src"])
    assert not jobs.in_scope(".github/workflows/ci.yml", [".github"])
    assert not jobs.in_scope("pyproject.toml", ["src"], top_level=False) and jobs.in_scope("src/a.py", ["src"], False)


def test_describe_says_why_nothing_happened():
    d = server.describe
    assert "no @IMGAgent" in d("issue_comment", comment("thanks"), C)
    assert "found but no command" in d("issue_comment", comment("ping @IMGAgent make docs"), C)
    assert "sent by the bot" in d("issue_comment", {**comment("x"), "sender": {"login": "b[bot]", "type": "Bot"}}, C)
    assert "doesn't use push" in d("push", {"sender": {"login": "p", "type": "User"}}, C)


def test_identity_never_sends_the_jwt_to_users(monkeypatch):
    from imgagent import github
    seen = []

    def fake(method, path, token, body=None, **kw):
        seen.append((path, token))
        return {"slug": "img-agent"} if path == "/app" else {"id": 7}
    monkeypatch.setattr(github, "request", fake)
    app = github.App("1", "key")
    monkeypatch.setattr(app, "jwt", lambda: "JWT")
    assert app.identity("INST") == ("img-agent", 7)
    assert seen == [("/app", "JWT"), ("/users/img-agent%5Bbot%5D", "INST")]
    assert app.identity() == ("img-agent", 7) and len(seen) == 2   # cached


@pytest.mark.parametrize("body,args", [
    ("@IMGAgent ask docs how?", T(["docs"], question="how?")),               # non-breaking space
    ("﻿​@IMGAgent ask docs how?", T(["docs"], question="how?")),        # invisible characters
    ("Hi!\n\n@IMGAgent ask docs how?", T(["docs"], question="Hi!\n\nhow?")),      # not on the first line
    ("Could you @IMGAgent update docs with src fix links", T(["docs"], ["src"], task="Could you\n\nfix links")),
    ("@IMGAgent: ask docs how?", T(["docs"], question="how?")),
    ("**@IMGAgent** ask docs how?", T(["docs"], question="how?")),
    ("@IMGAgent[bot] ask docs how?", T(["docs"], question="how?")),
    ("@IMGAgent ask docs\r\nhow?", T(["docs"], question="how?")),
])
def test_finds_commands_people_actually_write(body, args):
    job = commands.route("issue_comment", comment(body), C)
    assert job.kind in ("ask", "update") and job.args == args


@pytest.mark.parametrize("body", [
    "> @IMGAgent ask docs how?\n\nthanks",                     # a quote
    "Use\n```\n@IMGAgent ask docs how?\n```",                  # a code block
    "Write `@IMGAgent ask docs` to ask",                       # inline code
    "thanks @IMGAgent",                                        # a mention, no command
])
def test_mentions_in_code_or_quotes_are_not_commands(body):
    assert commands.route("issue_comment", comment(body), C) is None


def test_new_issues_take_every_command():
    j = commands.route("issues", issue_event("opened", "@IMGAgent update docs with src", "fix the links"), C)
    assert j.kind == "update" and j.args == T(["docs"], ["src"], task="fix the links")
    j = commands.route("issues", issue_event("opened", "Docs", "@IMGAgent make docs\nshort pages"), C)
    assert j.kind == "make" and j.args == T(["docs"], hint="Docs\n\nshort pages")


def test_editing_a_comment_into_a_command_runs_it_once():
    def edited(new, old):
        return {**comment(new), "action": "edited", "changes": {"body": {"from": old}}}
    assert commands.route("issue_comment", edited("@IMGAgent ask docs how?", "@IMGAgent aks docs how?"), C).kind == "ask"
    assert commands.route("issue_comment", edited("@IMGAgent ask docs how?", "how?"), C).kind == "ask"
    assert commands.route("issue_comment", edited("@IMGAgent ask docs why?", "@IMGAgent ask docs how?"), C) is None
    assert commands.route("issue_comment", edited("@IMGAgent aks docs", "x"), C) is None
    assert commands.route("issue_comment", {**comment("@IMGAgent ask docs x"), "action": "edited"}, C) is None


def test_update_from_a_new_issue_links_the_issue(monkeypatch, tmp_path):
    origin = make_origin(tmp_path, {"src/a.py": "V = 1\n"})
    fake_script(tmp_path, monkeypatch, "repo/update.py",
                "(root / 'src' / 'a.py').write_text('V = 2\\n')\n"
                "pathlib.Path(os.environ['SUMMARY_FILE']).write_text('- bumped\\n')\n")
    payload = issue_event("opened", "@IMGAgent update src", "bump")
    payload["issue"]["html_url"] = "https://github.com/o/r/issues/3"
    ctx, calls = fake_context(monkeypatch, tmp_path, payload, origin)
    jobs.do_update(ctx, commands.Job("update", T(["src"], task="bump")))
    pr = next(b for m, p, b in calls if p.endswith("/pulls"))
    assert "in https://github.com/o/r/issues/3" in pr["body"]


def test_editing_or_reopening_an_issue_runs_its_command_if_still_unanswered():
    body = "@IMGAgent ask src How exactly is the grid moved?"
    j = commands.route("issues", issue_event("edited", body=body, changes={"body": {"from": body}}), C)
    assert j.kind == "ask" and j.args["unanswered_only"] and j.args["targets"] == ["src"]
    assert commands.route("issues", issue_event("edited", body=body, changes={"title": {"from": "x"}}), C).kind == "ask"
    assert commands.route("issues", issue_event("reopened", body=body), C).kind == "ask"
    assert commands.route("issues", issue_event("edited", body=body, changes={}), C) is None    # e.g. labels
    assert commands.route("issues", issue_event("edited", body="no command", changes={"body": {}}), C) is None
    closed = issue_event("edited", body=body, changes={"body": {}})
    closed["issue"]["state"] = "closed"
    assert commands.route("issues", closed, C) is None
    assert "unanswered_only" not in commands.route("issues", issue_event("opened", body=body), C).args


@pytest.mark.parametrize("comments,runs", [
    ([], True),
    ([{"user": {"login": "pascal"}}], True),
    ([{"user": {"login": "imgagent[bot]"}}], False),
])
def test_unanswered_only_checks_for_a_bot_comment(monkeypatch, tmp_path, comments, runs):
    ran = []
    ctx = jobs.Context(FakeApp(), jobs.Config(), "issues", full(issue_event("edited", body="@IMGAgent ask src x")))
    seen = []

    def api(method, path, body=None, ok404=False):
        seen.append(path)
        return comments
    monkeypatch.setattr(ctx, "api", api)
    monkeypatch.setitem(jobs.HANDLERS, "ask", lambda ctx, job: ran.append(job))
    jobs.run(ctx, commands.Job("ask", {**T(["src"], question="x"), "unanswered_only": True}))
    assert bool(ran) == runs and seen == ["/repos/industrial-math/agent-sandbox/issues/3/comments?per_page=100"]
    ran.clear()
    jobs.run(ctx, commands.Job("ask", T(["src"], question="x")))   # a new comment always runs
    assert ran


SIGNOFF = 'version = 4\n\n[history]\nenabled = true\n\n[[annotations]]\npath = "**"\nAI-Generation = "G0"\nHuman-Review = "H0"\nReviewed-by = ["Pascal"]\n'
REVIEW_SCRIPT = ("import json\n"
                 "assert os.environ['TARGETS'] == 'docs' and os.environ['CONTEXT'] == 'src'\n"
                 "assert os.environ['REVIEW_MODEL'] == 'claude-sonnet-5-5' and os.environ['FOCUS'] == 'install'\n"
                 "pathlib.Path(os.environ['REVIEW_FILE']).write_text(json.dumps({'findings': 'minor', "
                 "'files': ['docs/a.md', 'docs/b.md', 'docs/c.md'], "
                 "'per_file': {'docs/a.md': 'minor', 'docs/b.md': 'none', 'docs/c.md': 'none'}, "
                 "'markdown': 'Mostly fine.\\n\\n- **minor** `docs/a.md`: typo'}))\n")


def test_review_records_an_a1_attestation(monkeypatch, tmp_path):
    import tomllib
    origin = make_origin(tmp_path, {"docs/a.md": "# A\n", "docs/b.md": "# B\n", "docs/c.md": "# C\n",
                                    "src/x.py": "x = 1\n", "SIGNOFF.toml": SIGNOFF})
    fake_script(tmp_path, monkeypatch, "repo/review.py", REVIEW_SCRIPT)
    payload = comment("@IMGAgent review docs with src install")
    payload["comment"]["html_url"] = "https://github.com/o/r/issues/7#c1"
    ctx, calls = fake_context(monkeypatch, tmp_path, payload, origin)
    jobs.do_review(ctx, commands.Job("review", T(["docs"], ["src"], focus="install")))

    branch, changed = branch_files(origin, "imgagent/review-docs-")
    [record] = [c.split("\t")[1] for c in changed if c]
    assert changed[0].startswith("A\treviews/") and record.endswith(".toml")
    import subprocess
    text = subprocess.run(["git", "-C", str(origin), "show", f"{branch}:{record}"], capture_output=True, text=True).stdout
    atts = tomllib.loads(text)["attestations"]   # one record file, each file with its own findings
    assert {a["path"]: a["AI-Review-Findings"] for a in atts} == {"docs/a.md": "minor", "docs/b.md": "none",
                                                                   "docs/c.md": "none"}
    assert text.count("# An independent AI review") == 1 and all(a["AI-Review"] == "A1" for a in atts)
    assert tomllib.loads(text)["version"] == 1   # the record format of aisignoff >= 0.34, once
    att = atts[0]
    assert att["AI-Reviewed-by"] == ["Claude Sonnet 5.5 (Anthropic) [effort=low], new session without the generating conversation, "
                                     "quick review requested in https://github.com/o/r/issues/7#c1"]
    pr = next(b for m, p, b in calls if p.endswith("/pulls"))
    assert pr["title"] == "Record a quick review of docs (A1, highest finding: minor)"
    assert "- **F1** (minor): `docs/a.md`\n- **F0** (none): `docs/b.md`, `docs/c.md`" in pr["body"]
    assert "needs no AI declaration" in pr["body"] and "## AI declaration" not in pr["body"]
    says = [b["body"] for m, p, b in calls if p.endswith("/comments")]
    assert len(says) == 1   # one answer: the review, the lines to copy and the pull request
    assert "highest finding **minor**" in says[0] and "AI-Review: A1\n" in says[0] and "AI-Review-Findings: minor" in says[0]
    assert "https://github.com/o/r/pull/9" in says[0] and "- **F0** (none): `docs/b.md`, `docs/c.md`" in says[0]


def test_review_without_signoff_only_answers(monkeypatch, tmp_path):
    origin = make_origin(tmp_path, {"docs/a.md": "# A\n", "src/x.py": "x = 1\n"})
    fake_script(tmp_path, monkeypatch, "repo/review.py", REVIEW_SCRIPT)
    payload = comment("@IMGAgent review docs with src install")
    payload["comment"]["html_url"] = "https://github.com/o/r/issues/7#c1"
    ctx, calls = fake_context(monkeypatch, tmp_path, payload, origin)
    jobs.do_review(ctx, commands.Job("review", T(["docs"], ["src"], focus="install")))
    assert not any(p.endswith("/pulls") for m, p, b in calls)
    assert "no `SIGNOFF.toml`" in calls[-1][2]["body"] and "AI-Review-Findings: minor" in calls[-1][2]["body"]
    jobs.do_review(ctx, commands.Job("review", T(["nope"])))
    assert "there is no `nope`" in calls[-1][2]["body"]


TOKEN = "ghs_5762720_eyJhbGciOiJFUzI1NiJ9.secret-part_x"


@pytest.fixture
def fake_github(tmp_path, monkeypatch):
    """https://github.com/<owner>/<name>.git served from tmp_path/remotes, through git's insteadOf."""
    import subprocess
    remotes = tmp_path / "remotes"
    (remotes / "o").mkdir(parents=True)
    cfg = tmp_path / "gitconfig"
    cfg.write_text(f'[url "{remotes.as_uri()}/"]\n\tinsteadOf = https://github.com/\n'
                   "[user]\n\tname = t\n\temail = t@example.org\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(cfg))
    work = tmp_path / "work"
    subprocess.run(["git", "init", "-q", "-b", "main", str(work)], check=True)
    (work / "a.txt").write_text("a\n")
    subprocess.run(["git", "-C", str(work), "add", "."], check=True)
    subprocess.run(["git", "-C", str(work), "commit", "-qm", "a"], check=True)
    subprocess.run(["git", "clone", "-q", "--bare", str(work), str(remotes / "o" / "full.git")], check=True)
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remotes / "o" / "empty.git")], check=True)
    return tmp_path


def test_clone_keeps_the_token_out_of_the_remote_url(fake_github):
    import subprocess
    from imgagent import github
    dest = fake_github / "c"
    github.clone("o/full", TOKEN, dest, ref="main")
    assert (dest / "a.txt").read_text() == "a\n"
    url = subprocess.run(["git", "-C", str(dest), "config", "remote.origin.url"], capture_output=True,
                         text=True).stdout.strip()
    assert url == "https://github.com/o/full.git"
    header = subprocess.run(["git", "-C", str(dest), "config", github.HEADER_KEY], capture_output=True,
                            text=True).stdout.strip()
    assert header == github._auth_header(TOKEN)   # so the scripts can still push
    github.set_token(dest, "o/full", "ghs_fresh")
    assert subprocess.run(["git", "-C", str(dest), "config", "--get-all", github.HEADER_KEY], capture_output=True,
                          text=True).stdout.strip() == github._auth_header("ghs_fresh")


@pytest.mark.parametrize("repo", ["o/empty", "o/full"])
def test_clone_of_a_missing_branch_says_so(fake_github, repo):
    from imgagent import github
    with pytest.raises(github.MissingBranch) as e:
        github.clone(repo, TOKEN, fake_github / "c", ref="main" if repo == "o/empty" else "dev")
    assert "not found in upstream" in str(e.value) and TOKEN not in str(e.value)


def test_clone_failures_carry_gits_message_and_no_token(fake_github):
    from imgagent import github
    with pytest.raises(github.GitError) as e:
        github.clone("o/gone", TOKEN, fake_github / "c", ref="main")
    assert not isinstance(e.value, github.MissingBranch)
    assert "fatal:" in str(e.value) and "o/gone" in str(e.value) and TOKEN not in repr(e.value)


def test_logs_never_show_tokens():
    import base64
    import io
    import logging
    from imgagent import github
    basic = base64.b64encode(f"x-access-token:{TOKEN}".encode()).decode()
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.addFilter(github.RedactingFilter())
    log = logging.getLogger("test-redaction")
    log.addHandler(handler)
    try:
        try:
            raise RuntimeError(f"git clone https://x-access-token:{TOKEN}@github.com/o/r.git")
        except RuntimeError:
            log.exception("failed with %s and AUTHORIZATION: basic %s", TOKEN, basic)
    finally:
        log.removeHandler(handler)
    out = stream.getvalue()
    assert TOKEN not in out and basic not in out and "secret-part" not in out
    assert "x-access-token:***@github.com/o/r.git" in out and "RuntimeError" in out
