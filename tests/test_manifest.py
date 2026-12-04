import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent.parent / "scripts" / "manifest.py"


def run(root, *args):
    return subprocess.run([sys.executable, SCRIPT, "--root", root, *args], capture_output=True, text=True)


def outputs(result):
    assert result.returncode == 0, result.stderr
    return dict(line.split("=", 1) for line in result.stdout.splitlines())


@pytest.fixture
def repo(tmp_path):
    def make(pyproject, files=None):
        (tmp_path / "pyproject.toml").write_text(pyproject)
        for name, body in (files or {}).items():
            path = tmp_path / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body)
        return tmp_path

    return make


def test_matrix_follows_requires_python(repo):
    root = repo('[project]\nname = "x"\nversion = "1.0.0"\nrequires-python = ">=3.10,<3.13"\n')
    out = outputs(run(root, "matrix"))
    assert json.loads(out["versions"]) == ["3.10", "3.11", "3.12"]
    assert out["maturin"] == "false"


def test_matrix_keeps_a_minor_whose_floor_names_a_patch(repo):
    root = repo('[project]\nname = "x"\nversion = "1.0.0"\nrequires-python = ">=3.11.5,<3.13"\n')
    assert json.loads(outputs(run(root, "matrix"))["versions"]) == ["3.11", "3.12"]


def test_matrix_drops_a_minor_whose_newest_patch_is_excluded(repo):
    root = repo('[project]\nname = "x"\nversion = "1.0.0"\nrequires-python = ">=3.10,<3.11.5"\n')
    assert json.loads(outputs(run(root, "matrix"))["versions"]) == ["3.10"]


def test_matrix_reads_poetry_python(repo):
    root = repo('[tool.poetry]\nversion = "0.1.0"\n[tool.poetry.dependencies]\npython = "^3.11"\n')
    assert json.loads(outputs(run(root, "matrix"))["versions"])[0] == "3.11"


def test_maturin_version_comes_from_cargo(repo):
    root = repo(
        '[build-system]\nbuild-backend = "maturin"\n[project]\nname = "x"\ndynamic = ["version"]\nrequires-python = ">=3.12"\n',
        {"Cargo.toml": '[package]\nname = "x"\nversion = "2.0.0"\n'},
    )
    assert outputs(run(root, "matrix"))["maturin"] == "true"
    assert outputs(run(root, "release"))["version"] == "2.0.0"


def test_hatch_version_path(repo):
    root = repo(
        '[build-system]\nbuild-backend = "hatchling.build"\n[project]\nname = "x"\ndynamic = ["version"]\n[tool.hatch.version]\npath = "x/__version__.py"\n',
        {"x/__version__.py": '__version__ = "1.2.3"\n'},
    )
    assert outputs(run(root, "release"))["version"] == "1.2.3"


def test_notes_extracts_one_section(tmp_path):
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text("# Changelog\n\n## [1.1.0]\n- new\n\n## [1.0.0]\n- old\n")
    result = run(tmp_path, "notes", str(changelog), "1.1.0")
    assert result.stdout.strip() == "- new"
    assert run(tmp_path, "notes", str(changelog), "9.9.9").returncode != 0


def test_chart_under_nested_package_is_not_ours(repo):
    root = repo(
        '[project]\nname = "x"\nversion = "1.2.3"\n',
        {"server/pyproject.toml": '[project]\nname = "s"\nversion = "0.3.1"\n', "server/helm/Chart.yaml": "version: 0.3.1\n"},
    )
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "add", "."], cwd=root, check=True)
    assert outputs(run(root, "release"))["version"] == "1.2.3"


def test_images_from_tracked_root_dockerfiles(repo):
    root = repo(
        '[project]\nname = "x"\nversion = "1.0.0"\n', {"Dockerfile": "FROM scratch\n", "Dockerfile.full": "FROM scratch\n", "sub/Dockerfile": "FROM scratch\n"}
    )
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "add", "."], cwd=root, check=True)
    out = outputs(run(root, "images", "org/x", "1.0.0"))
    assert json.loads(out["images"]) == ["org/x:1.0.0", "org/x:1.0.0-full"]
    assert [b["file"] for b in json.loads(out["builds"])] == ["Dockerfile", "Dockerfile.full"]


def test_release_reads_the_manifest_version(repo):
    root = repo('[project]\nname = "x"\nversion = "1.2.3"\n', {"helm/Chart.yaml": 'name: x\nversion: 1.2.3\nappVersion: "1.2.3"\n'})
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "add", "."], cwd=root, check=True)
    assert outputs(run(root, "release")) == {
        "version": "1.2.3",
        "tag": "v1.2.3",
        "major": "1",
        "minor": "2",
        "pypi_name": "x",
        "crate_name": "",
    }


def test_release_names_the_crate(repo):
    root = repo(
        '[build-system]\nbuild-backend = "maturin"\n[project]\nname = "x-py"\ndynamic = ["version"]\n',
        {"Cargo.toml": '[package]\nname = "x"\nversion = "1.0.0"\n'},
    )
    out = outputs(run(root, "release"))
    assert (out["pypi_name"], out["crate_name"]) == ("x-py", "x")


def test_release_refuses_a_chart_behind_the_manifest(repo):
    root = repo('[project]\nname = "x"\nversion = "1.2.3"\n', {"helm/Chart.yaml": 'name: x\nversion: 1.2.3\nappVersion: "1.2.2"\n'})
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "add", "."], cwd=root, check=True)
    result = run(root, "release")
    assert result.returncode != 0 and "appVersion" in result.stderr


@pytest.mark.parametrize(
    "declared",
    ["1.2.3rc4", "1.2.3.dev1", "1.2.3-beta.1", "1.2", "1.2.3.4", "1.2.3.post1", "1!1.2.3", "1.2.3+local", "01.2.3"],
)
def test_release_refuses_a_prerelease_version(repo, declared):
    result = run(repo(f'[project]\nname = "x"\nversion = "{declared}"\n'), "release")
    assert result.returncode != 0 and "MAJOR.MINOR.PATCH" in result.stderr


@pytest.mark.parametrize(
    "pyproject",
    [
        '[project]\nname = "x"\nversion = "1.0.0"\ndependencies = ["radixtarget @ git+https://github.com/blacklanternsecurity/radixtarget@dev"]\n',
        '[project]\nname = "x"\nversion = "1.0.0"\n[tool.uv.sources]\nradixtarget = { git = "https://github.com/blacklanternsecurity/radixtarget", branch = "dev" }\n',
        '[tool.poetry]\nname = "x"\nversion = "1.0.0"\n[tool.poetry.dependencies]\nradixtarget = { git = "https://github.com/blacklanternsecurity/radixtarget.git", branch = "dev" }\n',
        '[project]\nname = "x"\nversion = "1.0.0"\n[tool.uv.sources]\nradixtarget = [{ git = "https://github.com/blacklanternsecurity/radixtarget", marker = "sys_platform == \'linux\'" }, { index = "pypi" }]\n',
        '[project]\nname = "x"\nversion = "1.0.0"\ndependencies = ["radixtarget @ https://github.com/blacklanternsecurity/radixtarget/archive/dev.zip"]\n',
        '[project]\nname = "x"\nversion = "1.0.0"\n[tool.uv.sources]\nradixtarget = { url = "https://github.com/blacklanternsecurity/radixtarget/archive/dev.zip" }\n',
    ],
)
def test_release_refuses_git_dependencies(repo, pyproject):
    result = run(repo(pyproject), "release")
    assert result.returncode != 0 and "radixtarget" in result.stderr


@pytest.mark.parametrize(
    "cargo",
    [
        '[package]\nname = "x"\nversion = "1.0.0"\n[dependencies]\nblastdns = { git = "https://github.com/blacklanternsecurity/blastdns" }\n',
        '[package]\nname = "x"\nversion = "1.0.0"\n[target.\'cfg(unix)\'.dependencies]\nblastdns = { git = "https://github.com/blacklanternsecurity/blastdns" }\n',
        '[package]\nname = "x"\nversion = "1.0.0"\n[dependencies]\nblastdns = { workspace = true }\n[workspace.dependencies]\nblastdns = { git = "https://github.com/blacklanternsecurity/blastdns" }\n',
    ],
)
def test_release_refuses_git_crates(repo, cargo):
    root = repo(
        '[build-system]\nbuild-backend = "maturin"\n[project]\nname = "x"\ndynamic = ["version"]\n',
        {"Cargo.toml": cargo},
    )
    result = run(root, "release")
    assert result.returncode != 0 and "blastdns" in result.stderr


SHA = "ca822b48e698aac21fda13b91967bef5f78bbdc2"
UV_GIT = '[project]\nname = "x"\nversion = "1.0.0"\n[tool.uv.sources]\nswarm = {{ git = "https://github.com/blacklanternsecurity/bbot-swarm.git", subdirectory = "swarm_common", {pin} }}\n'


def test_release_allows_a_commit_pinned_git_source_when_asked(repo):
    root = repo(UV_GIT.format(pin=f'rev = "{SHA}"'))
    assert run(root, "release", "--allow-commit-pinned-git").returncode == 0


@pytest.mark.parametrize(
    "pin",
    ['rev = "ca822b4"', 'rev = "CA822B48E698AAC21FDA13B91967BEF5F78BBDC2"', 'branch = "stable"', 'tag = "v1.0.0"', f'rev = "{SHA}", branch = "stable"', ""],
)
def test_release_refuses_git_sources_not_pinned_to_a_full_commit(repo, pin):
    result = run(repo(UV_GIT.format(pin=pin).replace(",  }", " }")), "release", "--allow-commit-pinned-git")
    assert result.returncode != 0 and "swarm" in result.stderr


@pytest.mark.parametrize(
    "build",
    ['[build-system]\nrequires = ["hatchling"]\nbuild-backend = "hatchling.build"\n', '[build-system]\nbuild-backend = "maturin"\n'],
)
def test_the_opt_in_is_refused_for_a_project_that_builds_a_package(repo, build):
    result = run(repo(build + UV_GIT.format(pin=f'rev = "{SHA}"')), "release", "--allow-commit-pinned-git")
    assert result.returncode != 0 and "publish no Python package" in result.stderr


def test_the_opt_in_is_refused_when_tool_uv_package_is_true_without_a_build_system(repo):
    result = run(repo(UV_GIT.format(pin=f'rev = "{SHA}"') + "[tool.uv]\npackage = true\n"), "release", "--allow-commit-pinned-git")
    assert result.returncode != 0 and "publish no Python package" in result.stderr


def test_the_opt_in_is_allowed_when_uv_builds_no_package(repo):
    pyproject = (
        '[build-system]\nrequires = ["hatchling"]\nbuild-backend = "hatchling.build"\n' + UV_GIT.format(pin=f'rev = "{SHA}"') + "[tool.uv]\npackage = false\n"
    )
    assert run(repo(pyproject), "release", "--allow-commit-pinned-git").returncode == 0


def test_release_refuses_a_commit_pinned_git_source_without_the_opt_in(repo):
    result = run(repo(UV_GIT.format(pin=f'rev = "{SHA}"')), "release")
    assert result.returncode != 0 and "swarm" in result.stderr


@pytest.mark.parametrize(
    "pyproject",
    [
        '[project]\nname = "x"\nversion = "1.0.0"\n[tool.uv.sources]\nradixtarget = { url = "https://github.com/blacklanternsecurity/radixtarget/archive/dev.zip" }\n',
        f'[project]\nname = "x"\nversion = "1.0.0"\ndependencies = ["radixtarget @ git+https://github.com/blacklanternsecurity/radixtarget@{SHA}"]\n',
        f'[project]\nname = "x"\nversion = "1.0.0"\n[tool.uv.sources]\nradixtarget = [{{ git = "https://github.com/blacklanternsecurity/radixtarget", rev = "{SHA}" }}, {{ url = "https://example.invalid/r.zip" }}]\n',
    ],
)
def test_the_opt_in_covers_only_uv_git_sources(repo, pyproject):
    result = run(repo(pyproject), "release", "--allow-commit-pinned-git")
    assert result.returncode != 0 and "radixtarget" in result.stderr


def test_release_allows_registry_dependencies_with_markers(repo):
    root = repo('[project]\nname = "x"\nversion = "1.0.0"\ndependencies = ["radixtarget>=3; python_version >= \'3.11\'", "y[extra]~=1.0"]\n')
    assert run(root, "release").returncode == 0


def bare(tmp_path, files):
    for name, body in files.items():
        (tmp_path / name).write_text(body)
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    return tmp_path


def test_release_reads_a_version_file_without_a_package_manifest(tmp_path):
    root = bare(tmp_path, {"VERSION": "1.7.2\n", "go.mod": "module example.com/x\n"})
    assert outputs(run(root, "release")) == {
        "version": "1.7.2",
        "tag": "v1.7.2",
        "major": "1",
        "minor": "7",
        "pypi_name": "",
        "crate_name": "",
    }


def test_release_refuses_a_prerelease_version_file(tmp_path):
    result = run(bare(tmp_path, {"VERSION": "1.7.2-rc1\n"}), "release")
    assert result.returncode != 0 and "MAJOR.MINOR.PATCH" in result.stderr


def test_release_refuses_a_version_file_that_disagrees_with_the_manifest(repo):
    result = run(repo('[project]\nname = "x"\nversion = "1.2.3"\n', {"VERSION": "1.2.4\n"}), "release")
    assert result.returncode != 0 and "does not match manifest version 1.2.3" in result.stderr


def test_release_accepts_a_version_file_that_matches_the_manifest(repo):
    root = repo('[project]\nname = "x"\nversion = "1.2.3"\n', {"VERSION": "1.2.3\n"})
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    assert outputs(run(root, "release"))["version"] == "1.2.3"


def test_release_names_the_missing_version_source(tmp_path):
    result = run(bare(tmp_path, {"go.mod": "module example.com/x\n"}), "release")
    assert result.returncode != 0 and "add a VERSION file" in result.stderr
