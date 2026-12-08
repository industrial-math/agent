"""scripts/signoff/request.py in dry-run mode: the SIGNOFF.toml change and the pull request description it writes
with the installed aisignoff (no GitHub calls)."""

import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SIGNOFF = ('version = 4\n\n[history]\nenabled = true\n\n[[annotations]]\npath = "**"\nAI-Generation = "G0"\n'
           'Human-Review = "H0"\nReviewed-by = ["Pascal"]\n')


def form(**fields):
    labels = {"kind": "What should be recorded?", "paths": "Files, folders or globs", "commit": "Commit",
              "gen": "How much of it did AI write?", "models": "Which AI tools and models wrote parts of it?",
              "human": "How did a human check it?", "responsible": "Responsible person",
              "ai": "Did an AI review it?", "notes": "Notes for the reviewer"}
    body = "\n\n".join(f"### {labels[k]}\n\n{v}" for k, v in fields.items())
    return body + "\n\n### Confirmation\n\n- [X] Asked for by @pascal.\n"


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                          check=True, capture_output=True, text=True).stdout


def make_clone(tmp_path, template=None):
    origin = tmp_path / "origin"
    origin.mkdir()
    git(origin, "init", "-q", "-b", "main")
    files = {"SIGNOFF.toml": SIGNOFF, "src/a.py": "x = 1\n"}
    if template is not None:
        files[".github/pull_request_template.md"] = template
    for rel, text in files.items():
        (origin / rel).parent.mkdir(parents=True, exist_ok=True)
        (origin / rel).write_text(text)
    git(origin, "add", "-A")
    git(origin, "commit", "-q", "-m", "init")
    subprocess.run(["git", "clone", "-q", str(origin), str(tmp_path / "clone")], check=True)
    return tmp_path / "clone"


@pytest.fixture
def clone(tmp_path):
    return make_clone(tmp_path)


def run_request(clone, tmp_path, request):
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"issue": {"number": 5, "user": {"login": "pascal", "id": 1}, "body": ""},
                                 "repository": {"default_branch": "main"}}))
    out = tmp_path / "out.txt"
    env = {**os.environ, "GITHUB_EVENT_PATH": str(event), "GITHUB_REPOSITORY": "o/r", "SIGNOFF_DRY_RUN": "1",
           "SIGNOFF_DRY_RUN_OUT": str(out), "SIGNOFF_REQUEST": request, "SIGNOFF_REQUESTER": "pascal",
           "SIGNOFF_ASSISTANT": "Claude Sonnet 5.5 (Anthropic)", "SIGNOFF_ASSISTANT_EFFORT": "medium",
           "SIGNOFF_ASSISTANT_COMMAND": "@IMGAgent signoff",
           "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}"}
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "signoff" / "request.py")], cwd=clone, env=env,
                       capture_output=True, text=True)
    return r, out.read_text() if out.is_file() else ""


def test_annotate_without_ai_review_and_key_value_lines(clone, tmp_path):
    r, out = run_request(clone, tmp_path, form(kind="Declare files: how they were made and reviewed (an annotation)",
                                               paths="src/", gen="G2: AI wrote substantial parts",
                                               models="Claude Opus 5.5 (Anthropic)", human="H1: ran it",
                                               responsible="Pascal J"))
    assert r.returncode == 0, r.stdout + r.stderr
    data = tomllib.loads(git(clone, "show", "HEAD:SIGNOFF.toml"))
    added = data["annotations"][-1]
    assert added["AI-Generation"] == "G2" and added["Human-Review"] == "H1" and "AI-Review" not in added
    # no template: "Key: value" lines, Reviewed-by names the responsible person's login (aisignoff >= 0.35)
    assert "Assisted-by: Claude Sonnet 5.5 (Anthropic) [effort=medium]" in out
    assert "Reviewed-by: @pascal" in out and "Responsible person: @pascal" in out


def test_template_box_names_the_version_and_effort(tmp_path):
    from imgagent import jobs
    template = "## What does this PR change?\n\nCloses #\n\n" + jobs.DECLARATION.replace(
        "Responsible person: @{actor}\n", "").format(g0=" ", g3=" ").replace("- [x] **A0**", "- [ ] **A0**")
    clone = make_clone(tmp_path, template)
    r, out = run_request(clone, tmp_path, form(kind="Raise the review of files I checked as they are now",
                                               paths="src/a.py", human="H2: read every line",
                                               responsible="Pascal J"))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "- [x] **Claude Sonnet 5.5** (Anthropic) [effort=medium]" in out
    assert "- [x] **G1**" in out and "- [x] **A0**" in out and "Closes #5" in out
    assert "\nResponsible person: @pascal\n" in out


def test_refuses_an_ai_review(clone, tmp_path):
    r, out = run_request(clone, tmp_path, form(kind="Declare files: how they were made and reviewed (an annotation)",
                                               paths="src/", gen="G0: nothing", human="H1: ran it",
                                               responsible="Pascal J", ai="A1: a new AI session"))
    assert r.returncode == 1 and "recorded by the reviewer in the review folder" in out


def test_commit_hash_needs_seven_digits(clone, tmp_path):
    r, out = run_request(clone, tmp_path, form(kind="Correct the declaration of a commit ([[commits]], needs [history])",
                                               commit="abcd", human="H1: ran it", responsible="Pascal J"))
    assert r.returncode == 1 and "at least 7 hex digits" in out
