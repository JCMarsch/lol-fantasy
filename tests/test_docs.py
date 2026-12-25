"""README.md, CLAUDE.md and .env.example name files, settings and addresses. This checks that they exist."""

import re
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parents[1]
DOCS = ["README.md", "CLAUDE.md"]

# Left out on purpose: DATA_DIR is read by a module of the 2026 app only, and the others are not for people.
NOT_FOR_PEOPLE = {"DATA_DIR", "DISABLE_DRAFT_CLOCK", "WERKZEUG_RUN_MAIN"}


def read(name):
    return (PROJECT / name).read_text(encoding="utf-8")


def in_code_signs(text):
    """Everything between `these`, and every line of the ``` blocks."""
    blocks = re.findall(r"```\w*\n(.*?)```", text, re.S)
    return re.findall(r"`([^`\n]+)`", re.sub(r"```.*?```", "", text, flags=re.S)) + "\n".join(blocks).splitlines()


@pytest.mark.parametrize("name", DOCS)
def test_the_files_they_name_are_there(name):
    ours = re.compile(r"(?<![\w/.-])(?:(?:blueprints|database|services|integrations|scripts|templates|static|data|tests)/[\w./*-]*"
                      r"|[\w]+\.(?:py|md|txt)\b|Procfile)")
    found = {path for piece in in_code_signs(read(name)) for path in ours.findall(piece)}
    # Files in blueprints/ and so on are sometimes named without their folder in a table about that folder.
    missing = [path for path in found if not list(PROJECT.glob(path)) and not list(PROJECT.glob(f"*/{path}"))]
    assert found and missing == []


@pytest.mark.parametrize("name", DOCS)
def test_the_links_lead_somewhere(name):
    text = read(name)
    headings = {re.sub(r"[^\w -]", "", line.lstrip("# ").lower()).replace(" ", "-") for line in text.splitlines() if line.startswith("#")}
    for target in re.findall(r"\]\(([^)]+)\)", text):
        assert target[1:] in headings if target.startswith("#") else (PROJECT / target).exists(), target


def test_the_addresses_they_name_exist(app):
    roads = app.url_map.bind("localhost")
    for name in DOCS:
        for address in re.findall(r"`(/(?:site|leagues|healthz)[\w/]*)`", read(name)):
            roads.match(address)                         # raises an error if there is no such page


def test_every_setting_is_explained():
    """A new os.environ.get("SOMETHING") has to be in the README and in .env.example."""
    code = "".join(path.read_text(encoding="utf-8") for folder in ("", "blueprints", "database", "services", "integrations", "scripts")
                   for path in (PROJECT / folder).glob("*.py"))
    used = set(re.findall(r"""environ(?:\.get\(|\[)["'](\w+)["']""", code)) - NOT_FOR_PEOPLE
    assert "SECRET_KEY" in used
    explained = set(re.findall(r"^#? ?([A-Z_]+)=", read(".env.example"), re.M))
    assert used == explained
    assert [name for name in used if f"`{name}`" not in read("README.md")] == []


def test_no_long_dashes_in_the_docs():
    for name in [*DOCS, ".env.example"]:
        assert not re.search("[\u2013\u2014]", read(name)), name
