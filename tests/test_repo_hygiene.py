"""Repository health checks (task 1): Makefile consistency, CI workflow, .gitignore."""
import os
import re

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def test_makefile_declares_phony_once_and_every_target_exists():
    text = read("Makefile")
    phony = re.findall(r"^\.PHONY:(.*)$", text, re.M)
    assert len(phony) == 1, ".PHONY must be declared exactly once"
    declared = set(phony[0].split())
    targets = set(re.findall(r"^([A-Za-z][\w-]*):", text, re.M)) - {".PHONY"}
    assert declared == targets, (declared ^ targets)
    assert {"topo", "controller", "adaptive", "adaptive-dev", "monitor", "dashboard",
            "experiment", "test", "clean", "help"} <= declared


def test_makefile_only_mentions_files_that_exist():
    text = read("Makefile")
    for path in set(re.findall(r"\b((?:controller|topology|dashboard|experiments|monitoring)/[\w./]+\.py)", text)):
        assert os.path.exists(os.path.join(ROOT, path)), path
    assert "baseline_controller" not in text and "diamond_topo" not in text


def test_makefile_commands_use_the_recipe_prefix():
    """.RECIPEPREFIX is '>', so a recipe line starting with a Tab would break make."""
    for number, line in enumerate(read("Makefile").splitlines(), 1):
        assert not line.startswith("\t"), "line %d starts with a tab" % number


def test_old_hardcoded_diamond_controller_files_are_gone():
    for name in ("flow_plan.py", "baseline_controller.py", "test_adaptive_logic.py"):
        assert not os.path.exists(os.path.join(ROOT, "controller", name)), name
    src = "".join(read("controller", f) for f in os.listdir(os.path.join(ROOT, "controller"))
                  if f.endswith(".py"))
    assert not re.search(r"^(SWITCH_PORTS|MIDDLE|PATH_NODES|HOSTS)\s*=|^def plan_for|flow_plan|"
                         r"baseline_controller", src, re.M), "hardcoded diamond tables are back"


def test_ci_runs_pytest_on_pull_requests():
    text = read(".github", "workflows", "tests.yml")
    assert "pull_request" in text and "pytest" in text and "tests" in text


def test_gitignore_covers_caches_backups_and_environments():
    text = read(".gitignore")
    for pattern in ("__pycache__/", ".pytest_cache/", "*.bak", "venv/"):
        assert pattern in text.splitlines(), pattern
