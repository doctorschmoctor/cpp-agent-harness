import os
import subprocess

import pytest
import treeops


@pytest.mark.parametrize("pattern,path,expected", [
    ("src/parse/**", "src/parse/csv_parser.cpp", True),
    ("src/parse/**", "src/parse/sub/x.cpp", True),
    ("src/parse/**", "src/parser.cpp", False),
    ("src/parse/**", "src/parsex/a.cpp", False),
    ("include/streambench/parse.hpp", "include/streambench/parse.hpp", True),
    ("include/streambench/parse.hpp", "include/streambench/parse.hppx", False),
    ("src/*.cpp", "src/a.cpp", True),
    ("src/*.cpp", "src/x/a.cpp", False),
    ("**/CMakeLists.txt", "CMakeLists.txt", True),
    ("**/CMakeLists.txt", "a/b/CMakeLists.txt", True),
    ("src/?.cpp", "src/a.cpp", True),
    ("src/?.cpp", "src/ab.cpp", False),
])
def test_glob(pattern, path, expected):
    assert bool(treeops.glob_regex(pattern).match(path)) is expected


def test_protection_rules():
    rules = treeops.PathRules(["src/parse/**", "src/parse/CMakeLists.txt"])
    assert rules.is_protected("tests/test_parse.cpp")
    assert rules.is_protected("bench/bench_main.cpp")
    assert rules.is_protected("cmake/StreambenchFlags.cmake")
    assert rules.is_protected("tools/gen/streambench_gen.cpp")
    assert rules.is_protected("CMakeLists.txt")
    assert not rules.is_protected("src/parse/CMakeLists.txt")  # explicitly allowed
    assert rules.is_protected("src/parse/fixture.csv")          # data fixture
    assert rules.is_editable("src/parse/new_file.cpp")
    assert not rules.is_editable("src/filter/filter.cpp")


def _write(root, rel, text="x"):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def test_snapshot_ignores(tmp_path):
    for rel in [".git/HEAD", "sub/.git/x", "build/a.o", "build-asan/b.o", "build.sh", ".cpph/state.json",
                "NOTES.md", "docs/superpowers/s.md", "docs/FORMAT.md", "src/a.cpp"]:
        _write(tmp_path, rel)
    snap = treeops.snapshot(tmp_path, (".cpph", "NOTES.md", "docs/superpowers"))  # a directory, a file, a nested dir
    assert sorted(snap.files) == ["build.sh", "docs/FORMAT.md", "src/a.cpp"]
    snap_all = treeops.snapshot(tmp_path)
    assert "NOTES.md" in snap_all.files and ".cpph/state.json" in snap_all.files


def test_integrity_and_assemble(tmp_path):
    base, cand, out = tmp_path / "base", tmp_path / "cand", tmp_path / "out"
    for rel, text in {"src/parse/p.cpp": "base", "src/parse/gone.cpp": "g", "src/filter/f.cpp": "f",
                      "tests/t.cpp": "t", "CMakeLists.txt": "c"}.items():
        _write(base, rel, text)
    for rel, text in {"src/parse/p.cpp": "new", "src/parse/added.cpp": "a", "src/filter/f.cpp": "changed",
                      "tests/t.cpp": "tampered", "CMakeLists.txt": "c", "src/other/new.cpp": "n"}.items():
        _write(cand, rel, text)
    rules = treeops.PathRules(["src/parse/**"])
    b, c = treeops.snapshot(base), treeops.snapshot(cand)
    result = treeops.integrity(b, c, rules)
    assert result["changed_paths"] == ["src/filter/f.cpp", "src/other/new.cpp", "src/parse/added.cpp",
                                       "src/parse/gone.cpp", "src/parse/p.cpp", "tests/t.cpp"]
    assert result["disallowed_paths"] == ["src/filter/f.cpp", "src/other/new.cpp", "tests/t.cpp"]
    assert result["protected_touched"] == ["tests/t.cpp"]
    assert result["pass"] is False

    treeops.assemble(b, c, rules, out)
    assert (out / "src/parse/p.cpp").read_text() == "new"
    assert (out / "src/parse/added.cpp").read_text() == "a"
    assert not (out / "src/parse/gone.cpp").exists()
    assert (out / "src/filter/f.cpp").read_text() == "f"
    assert (out / "tests/t.cpp").read_text() == "t"
    assert not (out / "src/other/new.cpp").exists()


def test_symlink_is_disallowed(tmp_path):
    base, cand = tmp_path / "base", tmp_path / "cand"
    _write(base, "src/parse/p.cpp")
    _write(cand, "src/parse/p.cpp")
    os.symlink("/etc/hosts", cand / "src/parse/link.cpp")
    rules = treeops.PathRules(["src/parse/**"])
    result = treeops.integrity(treeops.snapshot(base), treeops.snapshot(cand), rules)
    assert result["disallowed_paths"] == ["src/parse/link.cpp"] and not result["pass"]


def test_tree_hash_is_content_and_path_sensitive():
    a = treeops.tree_sha256({"a": "1" * 64, "b": "2" * 64})
    assert a == treeops.tree_sha256({"b": "2" * 64, "a": "1" * 64})
    assert a != treeops.tree_sha256({"a": "1" * 64, "c": "2" * 64})
    assert a != treeops.tree_sha256({"a": "1" * 64, "b": "3" * 64})


def test_git_tree_hash_matches_git(tmp_path):
    repo = tmp_path / "repo"
    for rel, text in {"d/a.txt": "a", "d/sub/b.txt": "b", "d/z-c": "c", "d/sub-x/e": "e", "other.txt": "o"}.items():
        _write(repo, rel, text)
    os.chmod(repo / "d/z-c", 0o755)
    git = ["git", "-c", "user.email=t@t", "-c", "user.name=t", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(git + ["add", "-A"], cwd=repo, check=True)
    subprocess.run(git + ["commit", "-qm", "x"], cwd=repo, check=True)
    expected = subprocess.run(["git", "rev-parse", "HEAD:d"], cwd=repo, capture_output=True, text=True,
                              check=True).stdout.strip()
    assert treeops.git_tree_hash(repo, "d") == expected
