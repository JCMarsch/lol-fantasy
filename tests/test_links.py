"""Follows the links on the real pages, as each kind of person: no link may lead to a page that they cannot open.

test_guard.py calls every page by its address. This starts at the front page and only goes where somebody
who clicks could go, so it also finds a link that is shown to the wrong person.
"""

import re
from html import unescape
from urllib.parse import urljoin, urlsplit

import pytest

from tests import website

SITE_ADMIN, ALEX, PRIYA, WATCHER, STRANGER, NEWCOMER = 1, 2, 3, 90, 91, 92
OF_ONE_KIND = 2                                          # so many trades, matches or players are opened, not all of them

LINK = re.compile(r'<a\b[^>]*?\bhref="([^"]*)"')
FORM = re.compile(r"<form\b[^>]*>")
MARK = re.compile(r'\bid="([^"]+)"')


def kind_of(address):
    """/l/2/trades/7?get=player-4 and /l/2/trades/9?get=player-5 are of one kind."""
    parts = urlsplit(address)
    return re.sub(r"\d+", "7", parts.path), tuple(sorted(pair.split("=")[0] for pair in parts.query.split("&")))


def follow(app, user_id, start):
    """Opens the pages that can be reached from these. Returns (addresses that were opened, what is wrong)."""
    browser = app.test_client()
    if user_id:
        website.sign_in(browser, user_id)
    waiting, opened, seen, wrong = [(address, "the start") for address in start], {}, {}, []
    while waiting:
        address, came_from = waiting.pop(0)
        page, _, mark = address.partition("#")
        if page not in opened:
            if seen.get(kind_of(page), 0) >= OF_ONE_KIND:
                continue
            seen[kind_of(page)] = seen.get(kind_of(page), 0) + 1
            answer = browser.get(page, follow_redirects=True)
            opened[page] = answer.text if answer.mimetype == "text/html" else ""
            if answer.status_code >= 400:
                wrong.append(f"{came_from} links to {page}: {answer.status_code}")
                continue
            here = answer.request.path                  # after a redirect it is another page
            for link in LINK.findall(opened[page]):
                link = urljoin(page if link.startswith("#") else here, unescape(link))
                if not urlsplit(link).netloc and not link.startswith(("mailto:", "/logout", "/static")):
                    waiting.append((link, page))
            wrong += [f"{page} has a form that goes nowhere: {path}" for path in forms_to_nowhere(app, opened[page], here)]
        if mark and opened[page] and mark not in MARK.findall(opened[page]):
            wrong.append(f"{came_from} links to {address}, and there is no such place on it")
    return opened, wrong


def forms_to_nowhere(app, page, here):
    """The addresses of the forms on a page that no function answers."""
    roads, lost = app.url_map.bind("localhost"), []
    for tag in FORM.findall(page):
        action = re.search(r'\baction="([^"]*)"', tag)
        path = urlsplit(urljoin(here, unescape(action[1]))).path if action else here
        method = "POST" if 'method="post"' in tag.lower() else "GET"
        if 'method="dialog"' not in tag and not roads.test(path, method):
            lost.append(f"{method} {path}")
    return lost


@pytest.mark.parametrize("user_id, start, reaches", [
    (None, ["/"], "/credits"),
    (STRANGER, ["/"], "/me"),
    (WATCHER, ["/", "/l/1/", "/l/2/"], "/l/2/players"),
    (PRIYA, ["/", "/l/1/", "/l/2/"], "/l/2/moves"),
    (ALEX, ["/", "/l/1/", "/l/2/"], "/l/2/manage/"),
    (NEWCOMER, ["/", "/l/3/"], "/l/3/manage/"),
    (SITE_ADMIN, ["/", "/site/"], "/site/jobs"),
])
def test_every_link_leads_somewhere(season_app, user_id, start, reaches):
    opened, wrong = follow(season_app, user_id, start)
    assert wrong == []
    assert any(page.startswith(reaches) for page in opened), sorted(opened)


def test_every_link_leads_somewhere_while_rosters_are_open(season_app, season_tuesday):
    for user_id in (ALEX, PRIYA):
        assert follow(season_app, user_id, ["/l/2/"])[1] == []


def test_the_search_for_dead_links_finds_them(season_app):
    """If follow() stops noticing one of these, this fails."""
    pages = {"a": '<a href="/l/2/">fine</a><a href="/nowhere">?</a><a href="#here">?</a><form method="post" action="/l/2/rules">',
             "b": '<p id="here">'}
    season_app.add_url_rule("/try/a", "try_a", lambda: pages["a"])
    wrong = follow(season_app, None, ["/try/a"])[1]
    assert len(wrong) == 3 and "/nowhere: 404" in " ".join(wrong) and "POST /l/2/rules" in wrong[0] and "no such place" in " ".join(wrong)
