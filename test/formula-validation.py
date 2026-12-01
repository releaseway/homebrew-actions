"""Verify hosted tap isolation and cleanup without changing the host's Homebrew."""
import json
import os
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "internal/scripts/validate-formula.sh"

BREW = r'''#!/usr/bin/env python3
import json, os, shutil, sys
from pathlib import Path
root = Path(os.environ["FAKE_BREW_ROOT"])
args = sys.argv[1:]
with (root / "calls.jsonl").open("a") as log:
    log.write(json.dumps(args) + "\n")
def tap_path(name):
    owner, repo = name.split("/")
    return root / "Library/Taps" / owner / ("homebrew-" + repo)
if args[0] == "--repository":
    print(tap_path(args[1]) if len(args) > 1 else root)
elif args[0] == "--cellar":
    print(root / "Cellar")
elif args[0] == "tap":
    if len(args) == 1:
        for path in sorted((root / "Library/Taps").glob("*/*")):
            print(path.parent.name + "/" + path.name.removeprefix("homebrew-"))
    else:
        shutil.copytree(args[2], tap_path(args[1]))
        if os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted":
            print("::error::Failed to import: unrelated runner tap", file=sys.stderr)
elif args[0] == "ruby":
    # Homebrew strips arbitrary environment variables before running Ruby.
    assert "FORMULA_REFERENCE" not in os.environ
    assert args[-1].endswith("/example") and args[-2] == "--"
    print("vendor/tools\nhomebrew/core")
    sys.exit(int(os.environ.get("FAIL_QUERY", "0")))
elif args[0] in ("audit", "install", "test"):
    assert tap_path("vendor/tools").is_dir(), "dependency tap was hidden"
    assert tap_path("homebrew/core").is_dir(), "core tap was hidden"
    assert tap_path("homebrew/cask").is_dir(), "cask tap was hidden"
    hosted = os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
    if hosted:
        assert not tap_path("aws/tap").exists(), "unrelated AWS tap was evaluated"
        assert not tap_path("hashicorp/tap").exists(), "broken Vagrant tap was evaluated"
        assert os.environ.get("HOMEBREW_NO_AUTO_UPDATE") == "1"
        assert os.environ.get("HOMEBREW_NO_INSTALL_CLEANUP") == "1"
    else:
        assert tap_path("aws/tap").is_dir(), "local tap was moved"
    sys.exit(int(os.environ.get("FAIL_" + args[0].upper(), "0")))
elif args[0] == "untap":
    shutil.rmtree(tap_path(args[-1]))
elif args[0] not in ("trust", "untrust"):
    raise AssertionError(args)
'''


def check(*, hosted=True, mode="release", failure=None, installed=False):
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        brew_root = root / "brew"
        bin_dir = root / "bin"
        bin_dir.mkdir()
        (bin_dir / "brew").write_text(BREW)
        (bin_dir / "brew").chmod(0o755)
        originals = {}
        for name in ["aws/tap", "hashicorp/tap", "vendor/tools", "homebrew/core", "homebrew/cask"]:
            owner, repo = name.split("/")
            path = brew_root / "Library/Taps" / owner / ("homebrew-" + repo) / "marker"
            path.parent.mkdir(parents=True)
            path.write_text(name)
            originals[path] = path.read_bytes()
        tap = root / "tap"
        (tap / "Formula").mkdir(parents=True)
        (tap / "Formula/example.rb").write_text("class Example < Formula\nend\n")
        temp = root / "temp"
        temp.mkdir()
        env = dict(os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}", FAKE_BREW_ROOT=str(brew_root),
                   TAP_PATH=str(tap), FORMULA="example", VALIDATION_MODE=mode,
                   GITHUB_ACTIONS="true", RUNNER_ENVIRONMENT="github-hosted" if hosted else "self-hosted",
                   TMPDIR=str(temp), GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1",
                   VALIDATION_INVOCATION_ID="11111111-1111-4111-8111-111111111111",
                   GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="commit.gpgsign", GIT_CONFIG_VALUE_0="true")
        if installed:
            (brew_root / "Cellar/example/1.0.0").mkdir(parents=True)
        if failure:
            env["FAIL_" + failure.upper()] = "7"
        result = subprocess.run(["bash", str(SCRIPT)], env=env, text=True, capture_output=True)
        if installed:
            assert result.returncode != 0 and "requires an uninstalled Formula" in result.stderr
            assert (brew_root / "Cellar/example/1.0.0").is_dir()
            assert (brew_root / "calls.jsonl").read_text().splitlines() == ['["--cellar"]']
            assert not list(temp.iterdir())
            return
        assert result.returncode == (7 if failure else 0), result.stderr
        for path, content in originals.items():
            assert path.read_bytes() == content, f"original tap not restored: {path}"
        assert not list(temp.iterdir()), "temporary validation checkout was leaked"
        assert not list((brew_root / "Library/Taps/releaseway").glob("*"))
        calls = [json.loads(line) for line in (brew_root / "calls.jsonl").read_text().splitlines()]
        commands = [args[0] for args in calls]
        if hosted:
            assert "::error::" not in result.stderr, result.stderr
        assert commands[-2:] == ["untap", "untrust"]
        if not hosted:
            assert "ruby" not in commands
            assert "--repository" not in commands
            assert next(args[1] for args in calls if args[0] == "tap") == "releaseway/validation-" + env["VALIDATION_INVOCATION_ID"]
        if mode == "spec":
            assert "install" not in commands and "test" not in commands


check()
check(mode="spec")
check(hosted=False)
check(hosted=False, installed=True)
for command in ["query", "audit", "install", "test"]:
    check(failure=command)
print("Formula validation isolation passed")
