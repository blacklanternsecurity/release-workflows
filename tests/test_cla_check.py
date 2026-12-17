"""The exemption step of cla-reusable.yml, run with a stub `gh` in place of the GitHub API.

Signing means the CLA sign-phrase comment; commit signatures play no part. On a pull request opened by an
org member or a named bot, other members and named bots are exempt. On one opened by anyone else, the
opener and every commit author must sign, members included: a commit's author is only an email, so there
no author can be trusted to be a member.
"""

import os
import stat
import subprocess
from pathlib import Path

import pytest
import yaml

WORKFLOW = Path(__file__).parent.parent / ".github" / "workflows" / "cla-reusable.yml"
STEP = next(s for s in yaml.safe_load(WORKFLOW.read_text())["jobs"]["CLAAssistant"]["steps"] if s.get("id") == "cla-check")["run"]

GH_STUB = """#!/bin/bash
case "$2" in
  orgs/blacklanternsecurity/members/*)
    [ "$MEMBERS" = FAIL ] && exit 1
    case " $MEMBERS " in *" ${2##*/} "*) exit 0 ;; esac
    exit 1 ;;
  repos/o/r/pulls/7) printf '{"user":{"login":"%s"},"commits":%s,"base":{"sha":"b0"},"head":{"sha":"h0"}}\\n' "$OPENER" "$N_COMMITS" ;;
  repos/o/r/pulls/7/commits*) [ -n "$COMMITS_FAIL" ] && { echo "HTTP 502" >&2; exit 1; }; echo "pulls" >> "$CALLS"; cat "$COMMITS_FILE" ;;
  repos/o/r/compare/b0...h0*) [ -n "$COMMITS_FAIL" ] && { echo "HTTP 502" >&2; exit 1; }; echo "compare" >> "$CALLS"; cat "$COMMITS_FILE" ;;
  repos/blacklanternsecurity/CLA/contents/signatures/version1/cla.json*)
    [ -n "$SIGS_FAIL" ] && { echo "HTTP 404" >&2; exit 1; }
    printf '%s' "$SIGNED" | jq -R 'split(" ") | map(select(. != "") | {name: "x", id: tonumber})' \\
      | jq -c '{signedContributors: .}' | base64 | tr -d '\\n'; echo ;;
  *) echo "unexpected: gh $*" >&2; exit 2 ;;
esac
"""


def uid(login):
    """A stable fake GitHub user id per login; "null" stays null, as for a commit with no account."""
    return "null" if login == "null" else str(1000 + sum(map(ord, login)))


def run_step(tmp_path, opener, members, commits, n_commits=None, commits_fail=False, signed=(), sigs_fail=False):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    gh = bin_dir / "gh"
    gh.write_text(GH_STUB)
    gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
    commits_file = tmp_path / "commits.tsv"
    commits_file.write_text("".join(f"{c} {uid(c)}\n" for c in commits))
    output = tmp_path / "out"
    env = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "GITHUB_OUTPUT": str(output),
        "REPO": "o/r",
        "PR_NUM": "7",
        "GH_TOKEN": "app",
        "PR_TOKEN": "pr",
        "OPENER": opener,
        "MEMBERS": members,
        "N_COMMITS": str(len(commits) if n_commits is None else n_commits),
        "COMMITS_FILE": str(commits_file),
        "COMMITS_FAIL": "1" if commits_fail else "",
        "SIGNED": " ".join(uid(x) for x in signed),
        "SIGS_FAIL": "1" if sigs_fail else "",
        "CALLS": str(tmp_path / "calls"),
    }
    result = subprocess.run(["bash", "-c", STEP], cwd=tmp_path, env=env, capture_output=True, text=True)
    outputs = dict(line.split("=", 1) for line in output.read_text().splitlines()) if output.exists() else {}
    required = sorted(line.removesuffix(": CLA required") for line in result.stdout.splitlines() if line.endswith(": CLA required"))
    return result, outputs, required


CASES = [
    # (name, opener, members, commit authors, all_exempt, allowlist, required)
    ("member opens PR with own commits: exempt", "m1", "m1", ["m1"], "true", "m1", []),
    ("member commits on another member's PR: exempt", "m1", "m1 m2", ["m1", "m2"], "true", "m1,m2", []),
    ("member PR with dependabot commit: exempt", "m1", "m1", ["m1", "dependabot[bot]"], "true", "dependabot[bot],m1", []),
    ("dependabot PR: exempt", "dependabot[bot]", "m1", ["dependabot[bot]"], "true", "dependabot[bot]", []),
    ("external commit on a member's PR: external signs", "m1", "m1", ["m1", "ext"], "false", "m1", ["ext"]),
    ("external opens PR with own commits: external signs", "ext", "m1", ["ext"], "false", "", ["ext"]),
    ("another external's commit on an external's PR: both sign", "ext", "m1", ["ext", "ext2"], "false", "", ["ext", "ext2"]),
    ("member commit on an external's PR: member signs too", "ext", "m1", ["ext", "m1"], "false", "", ["ext", "m1"]),
    ("external's PR with a commit claiming dependabot: must sign", "ext", "m1", ["ext", "dependabot[bot]"], "false", "", ["dependabot[bot]", "ext"]),
    ("membership lookup fails: not a member", "m1", "FAIL", ["m1"], "false", "", ["m1"]),
]


@pytest.mark.parametrize("name,opener,members,commits,all_exempt,allowlist,required", CASES, ids=[c[0] for c in CASES])
def test_exemption(tmp_path, name, opener, members, commits, all_exempt, allowlist, required):
    result, outputs, got_required = run_step(tmp_path, opener, members, commits)
    assert result.returncode == 0, result.stdout + result.stderr
    assert outputs == {"all_exempt": all_exempt, "presigned": "false", "allowlist": allowlist, "head_sha": "h0"}
    assert got_required == required


# Over 100 commits (RCA bbot#3734, P1 + P4): every commit is read, and every author who must sign is checked
# against the signature file by user id, because the CLA action itself reads only the first 100.


def release(n, late_author):
    """A dev -> stable release pull request: n commits by members, the last (past commit 100) by late_author."""
    commits = ["m1"] * n
    commits[-1] = late_author
    return commits


@pytest.mark.parametrize("n", [101, 251])
def test_release_by_members_over_100_is_exempt(tmp_path, n):
    result, outputs, required = run_step(tmp_path, "m1", "m1 m2", release(n, "m2"))
    assert result.returncode == 0, result.stdout + result.stderr
    assert outputs["all_exempt"] == "true" and outputs["presigned"] == "false"
    assert required == []


@pytest.mark.parametrize("n", [101, 251])
def test_unsigned_author_past_100_fails_on_the_author(tmp_path, n):
    result, outputs, _ = run_step(tmp_path, "m1", "m1", release(n, "ext"), signed=["other"])
    assert result.returncode != 0
    assert "these authors can't sign here: ext." in result.stdout
    assert f"has {n} commits" in result.stdout
    assert outputs == {}


@pytest.mark.parametrize("n", [101, 251])
def test_signed_author_past_100_passes(tmp_path, n):
    result, outputs, required = run_step(tmp_path, "m1", "m1", release(n, "ext"), signed=["ext"])
    assert result.returncode == 0, result.stdout + result.stderr
    assert outputs["presigned"] == "true" and outputs["all_exempt"] == "false"
    assert required == ["ext"]


def test_only_unsigned_authors_are_named(tmp_path):
    commits = release(120, "ext")
    commits[10] = "ext2"
    result, _, _ = run_step(tmp_path, "m1", "m1", commits, signed=["ext2"])
    assert result.returncode != 0
    assert "can't sign here: ext." in result.stdout


def test_signature_check_is_by_id_not_login(tmp_path):
    # A login whose id is not on file has not signed, even if another account once used that name.
    result, _, _ = run_step(tmp_path, "m1", "m1", release(101, "ext"), signed=["ext-renamed"])
    assert result.returncode != 0


def test_unreadable_signatures_fail(tmp_path):
    result, outputs, _ = run_step(tmp_path, "m1", "m1", release(101, "ext"), sigs_fail=True)
    assert result.returncode != 0
    assert outputs == {}


def test_100_or_fewer_leaves_signing_to_the_action(tmp_path):
    # The signature file is not read at 100 commits: the action handles signing, as before.
    result, outputs, required = run_step(tmp_path, "m1", "m1", release(100, "ext"), sigs_fail=True)
    assert result.returncode == 0, result.stdout + result.stderr
    assert outputs["presigned"] == "false" and outputs["all_exempt"] == "false"
    assert required == ["ext"]


@pytest.mark.parametrize("n,endpoint", [(250, "pulls"), (251, "compare")])
def test_commits_endpoint_by_size(tmp_path, n, endpoint):
    run_step(tmp_path, "m1", "m1", ["m1"] * n)
    assert (tmp_path / "calls").read_text().split() == [endpoint]


def test_bracketed_login_is_not_a_glob(tmp_path):
    (tmp_path / "dependabotb").write_text("")
    _, outputs, required = run_step(tmp_path, "ext", "m1", ["ext", "dependabot[bot]"])
    assert required == ["dependabot[bot]", "ext"]
    assert outputs["allowlist"] == ""


def test_external_opener_without_a_commit_fails(tmp_path):
    result, outputs, _ = run_step(tmp_path, "ext", "m1", ["m1"])
    assert result.returncode != 0
    assert "The opener (ext) must sign the CLA" in result.stdout
    assert outputs == {}


@pytest.mark.parametrize("commits", [["null"], ["null", "m1"], ["m1", "null"], ["ext", "null"]], ids=str)
@pytest.mark.parametrize("opener", ["m1", "ext"])
def test_commit_without_a_github_login_fails(tmp_path, opener, commits):
    # The action would credit the commit to its committer, who may be allowlisted or may have signed.
    result, outputs, _ = run_step(tmp_path, opener, "m1", commits)
    assert result.returncode != 0
    assert "not linked to a GitHub account" in result.stdout
    assert outputs == {}


def test_failed_commits_read_fails(tmp_path):
    result, outputs, _ = run_step(tmp_path, "m1", "m1", ["m1"], commits_fail=True)
    assert result.returncode != 0
    assert outputs == {}


def test_commit_count_mismatch_fails(tmp_path):
    result, outputs, _ = run_step(tmp_path, "m1", "m1", ["m1"], n_commits=2)
    assert result.returncode != 0
    assert "Read 1 commit authors, but this pull request has 2 commits" in result.stdout
    assert outputs == {}


def test_empty_commit_list_fails(tmp_path):
    result, outputs, _ = run_step(tmp_path, "m1", "m1", [], n_commits=1)
    assert result.returncode != 0
    assert "Read 0 commit authors" in result.stdout
    assert outputs == {}


@pytest.mark.parametrize("n_commits", ["null", "0"])
def test_unreadable_commit_count_fails(tmp_path, n_commits):
    result, outputs, _ = run_step(tmp_path, "m1", "m1", ["m1"], n_commits=n_commits)
    assert result.returncode != 0
    assert "Could not read this pull request's commit count" in result.stdout
    assert outputs == {}
