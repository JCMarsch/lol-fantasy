"""The crests that managers choose: who may, what is taken, what is stored and who sees it.
crests.py, services/team_crests.py, services/crest_pictures.py and blueprints/crests.py. How the page works in a
browser is in tests/browser/test_crests.py."""

import base64
import io
import json
import re
import struct
import zlib

import pytest

import crests
import helpers
from database import connection as db
from database import users
from services import crest_pictures, team_crests
from services.leagues import LeagueError
from tests.helpers import NOW
from tests.website import (COMMISSIONER, MANAGER, OTHER_MANAGER, SITE_ADMIN, STRANGER, WATCHER, sign_in)

OWN = "/l/2/your-team/crest"
GOOD = {"do": "build", "frame": "ring", "sign": "wolf", "letters": "", "colour1": "gold", "colour2": "navy", "colour3": "white"}
RECIPE = {"frame": "ring", "sign": "wolf", "letters": "", "colours": ["gold", "navy", "white"]}

# A red picture of 16 by 8, with "SECRETPHONE" and a place in its notes, as a phone writes them
JPEG = base64.b64decode(
    "/9j/4AAQSkZJRgABAQAAAQABAAD/4QBMRXhpZgAATU0AKgAAAAgAAgEPAAIAAAAMAAAAJoglAAQAAAABAAAAMgAAAABTRUNSRVRQSE9ORQAAAQABAAIAAAACTgAAAAAA"
    "AAD//gAMU0VDUkVUTk9URf/bAEMAGxIUFxQRGxcWFx4cGyAoQisoJSUoUTo9MEJgVWVkX1VdW2p4mYFqcZBzW12FtYaQnqOrratngLzJuqbHmairpP/bAEMBHB4eKCMo"
    "TisrTqRuXW6kpKSkpKSkpKSkpKSkpKSkpKSkpKSkpKSkpKSkpKSkpKSkpKSkpKSkpKSkpKSkpKSkpP/AABEIAAgAEAMBIgACEQEDEQH/xAAfAAABBQEBAQEBAQAAAAAA"
    "AAAAAQIDBAUGBwgJCgv/xAC1EAACAQMDAgQDBQUEBAAAAX0BAgMABBEFEiExQQYTUWEHInEUMoGRoQgjQrHBFVLR8CQzYnKCCQoWFxgZGiUmJygpKjQ1Njc4OTpDREVG"
    "R0hJSlNUVVZXWFlaY2RlZmdoaWpzdHV2d3h5eoOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4eLj5OXm5+jp6vHy8/T1"
    "9vf4+fr/xAAfAQADAQEBAQEBAQEBAAAAAAAAAQIDBAUGBwgJCgv/xAC1EQACAQIEBAMEBwUEBAABAncAAQIDEQQFITEGEkFRB2FxEyIygQgUQpGhscEJIzNS8BVictEK"
    "FiQ04SXxFxgZGiYnKCkqNTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqCg4SFhoeIiYqSk5SVlpeYmZqio6Slpqeoqaqys7S1tre4ubrCw8TFxsfI"
    "ycrS09TV1tfY2dri4+Tl5ufo6ery8/T19vf4+fr/2gAMAwEAAhEDEQA/AKdFFFcx65//2Q==")
WEBP = base64.b64decode(
    "UklGRpIAAABXRUJQVlA4WAoAAAAIAAAADwAABwAAVlA4ICgAAACQAQCdASoQAAgABABoJaACdLoAA5gA/ug4vXeLSjX/xDnQ50OagAAARVhJRkQAAABNTQAqAAAACAACAQ8A"
    "AgAAAAwAAAAmiCUABAAAAAEAAAAyAAAAAFNFQ1JFVFBIT05FAAABAAEAAgAAAAJOAAAAAAAAAA==")


def part(kind, inside):
    return struct.pack(">I", len(inside)) + kind + inside + struct.pack(">I", zlib.crc32(kind + inside))


def png(width=8, height=8, dot=b"\xc8\x28\x1e", extra=b"", pixels=None):
    if pixels is None:
        pixels = zlib.compress((b"\0" + dot * width) * height)
    return (b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)) + extra
            + part(b"IDAT", pixels) + part(b"IEND", b""))


def upload(client, data, path=OWN, name="crest.png"):
    return client.post(path, data={"do": "upload", "picture": (io.BytesIO(data), name)}, content_type="multipart/form-data")


def team(team_id, league_id=2):
    return next(one for one in users.teams_in(league_id) if one["id"] == team_id)


def picture_address(team_id, league_id=2):
    return crests.chosen_by(team(team_id, league_id))["picture"]


@pytest.fixture
def manager(client):
    sign_in(client, MANAGER)                             # of team 201
    return client


@pytest.fixture
def commissioner(client):
    sign_in(client, COMMISSIONER)
    return client


# ── The pieces ───────────────────────────────────────────────────────────────

def test_the_drawing_has_every_piece_that_can_be_chosen_and_no_colour_of_its_own():
    with open("static/img/crests.svg", encoding="utf-8") as file:
        drawing = file.read()
    there = re.findall(r'<symbol id="([^"]+)" viewBox="0 0 100 100"', drawing)
    wanted = ([f"frame-{name}" for name in crests.FRAMES] + [f"sign-{name}" for name in crests.SIGNS]
              + [f"{cut}-{letter}{end}" for cut, sizes in crests.PIECES["sizes"].items() for letter in sizes for end in ("", "-edge", "-block")])
    assert sorted(there) == sorted(wanted)
    assert set(re.findall(r'fill="([^"]*)"', drawing)) <= {"var(--c1)", "var(--c2)", "var(--c3)", "none"}
    assert not re.search(r"style=|<style|<script|<image|\son\w+=", drawing)
    assert "".join(crests.LETTERS) == "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def test_the_lists_fit_together():
    pieces = crests.PIECES
    assert set(crests.WAYS) < set(crests.FRAMES)
    for sign in crests.SIGNS.values():
        assert sign["frames"] and all(crests.FRAMES[frame]["sign"] for frame in sign["frames"]), sign["name"]
    assert all(len(one[side]) == 20 for sizes in pieces["sizes"].values() for one in sizes.values() for side in ("left", "right"))
    assert set(pieces["faint"]) < set(pieces["good"])
    for colours in pieces["good"]:
        assert crests.check({**RECIPE, "colours": colours.split()})
    for _, recipe in crests.ready_made("Smite Club"):
        assert " ".join(recipe["colours"]) in pieces["good"]


@pytest.mark.parametrize("word", ["I", "WWW", "SMC", "7", "10", "K9"])
def test_letters_stay_in_their_box(word):
    """However wide they are. If they are wide together, they take the narrow cut."""
    slim = word in ("WWW", "SMC")
    for frame in crests.WAYS:
        drawn = str(crests._letters({"frame": frame, "letters": word}, "crests.svg"))
        assert ("#slim-" in drawn) == slim and ("#letter-I-alone" in drawn) == (word == "I")
        scale, _, _, _, left, _ = map(float, re.search(r"matrix\((?!1 )([^)]+)\)", drawn)[1].split())
        spots, wide = crests._spaced(["I-alone"] if word == "I" else word, "slim" if slim else "letter", 7.5 if slim else 8.5)
        assert left > -5 and left + wide * 0.74 * scale < 105, frame


def test_a_small_sign_stands_alone_and_letters_keep_their_frame(client):
    with client.application.test_request_context():
        assert "frame-ring" in crests.drawing(RECIPE, 40) and "frame-ring" not in crests.drawing(RECIPE, 28)
        assert "frame-fold" in crests.drawing({**RECIPE, "sign": "", "letters": "SC", "frame": "fold"}, 24)


def test_every_ready_made_one_can_be_saved_and_is_different():
    ready = crests.ready_made("Smite Club")
    assert len(ready) >= 6 and all(crests.check(recipe) == recipe for _, recipe in ready)
    assert len({json.dumps(recipe) for _, recipe in ready}) == len({name for name, _ in ready}) == len(ready)
    assert any(recipe["letters"] == "SC" for _, recipe in ready)
    nameless = crests.ready_made("?? !")
    assert nameless and all(crests.check(recipe) for _, recipe in nameless)      # nothing to take letters from


def test_the_colours_come_in_a_file_of_their_own(client):
    answer = client.get("/crests/colours.css")
    assert answer.status_code == 200 and answer.mimetype == "text/css"
    assert ".c1-navy{--c1:#0b1f4a}" in answer.text and ".c3-white{--c3:#ffffff}" in answer.text


@pytest.mark.parametrize("name, letters", [("Smite Club", "SC"), ("Rumblers", "R"), ("The Big Bad Wolves", "TBB"), ("0/10 Powerspike", "0P"),
                                           ("Émile's Élite", "EE"), ("", ""), ("ß 7", "S7")])
def test_the_first_letters_of_a_name(name, letters):
    assert crests.initials(name) == letters


# ── Building one ─────────────────────────────────────────────────────────────

def test_a_manager_builds_a_crest_and_it_is_on_the_pages(manager):
    assert manager.post(OWN, data=GOOD).location == OWN
    assert crests.stored_recipe(team(201)) == RECIPE
    for path in (OWN, "/l/2/", "/l/2/table", "/l/2/your-team", "/l/2/team", "/l/2/fixtures"):
        page = manager.get(path).get_data(as_text=True)
        assert "crests.svg#sign-wolf" in page and "c1-gold c2-navy c3-white" in page, path
    assert helpers.kit_at(1)[2:] == () and team(200)["crest_recipe"] is None     # nobody else's has changed


@pytest.mark.parametrize("change, says", [
    ({"frame": "cloud"}, "Choose a frame"), ({"frame": ""}, "Choose a frame"), ({"sign": "teapot"}, "That sign"),
    ({"letters": "ABCD"}, "Up to 3 letters"), ({"letters": "<b>"}, "Up to 3 letters"), ({"letters": "Ä"}, "Up to 3 letters"),
    ({"frame": "strike"}, "suit this sign"), ({"letters": "SC", "frame": "hexagon"}, "suit letters"),
    ({"sign": "", "letters": " "}, "Choose a sign or type a letter"),
    ({"colour2": "#ff0000"}, "Choose three colours"), ({"colour3": ""}, "Choose three colours"),
    ({"colour1": "navy"}, "Choose three colours"), ({"do": "build", "colour2": "sand"}, "Choose three colours"), ({"do": "ready-99"}, "any more")])
def test_what_is_not_on_the_lists_is_refused(manager, change, says):
    answer = manager.post(OWN, data={**GOOD, **change})
    assert answer.status_code == 400 and says in answer.get_data(as_text=True)
    assert db.one("SELECT COUNT(*) FROM team_crests -- all leagues")[0] == 0


@pytest.mark.parametrize("what", ["", "nonsense"])
def test_a_form_without_a_wish_is_refused(manager, what):
    assert manager.post(OWN, data={"do": what}).status_code == 400


def test_ready_made_and_back_to_the_first_one(manager):
    assert manager.post(OWN, data={"do": "ready-0"}).status_code == 302
    assert crests.stored_recipe(team(201)) == crests.ready_made(team(201)["name"])[0][1]
    assert manager.post(OWN, data={"do": "usual"}).status_code == 302
    assert crests.chosen_by(team(201)) is None and manager.post(OWN, data={"do": "usual"}).status_code == 302


def test_a_piece_that_is_not_drawn_any_more_gives_the_first_crest(manager):
    db.query("INSERT INTO team_crests (league_id, fantasy_team_id, recipe) VALUES (2, 201, ?)", (json.dumps({**RECIPE, "sign": "unicorn"}),))
    assert crests.chosen_by(team(201)) is None
    assert "sign-unicorn" not in manager.get("/l/2/table").text and manager.get(OWN).status_code == 200


# ── Uploading ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("data, kind", [(png(), "image/png"), (JPEG, "image/jpeg"), (WEBP, "image/webp")])
def test_a_picture_is_stored_and_shown(manager, data, kind):
    assert upload(manager, data).status_code == 302
    address = picture_address(201)
    assert f'<image href="{address}"' in manager.get("/l/2/table").text
    answer = manager.get(address)
    assert answer.status_code == 200 and answer.mimetype == kind
    assert answer.headers["X-Content-Type-Options"] == "nosniff"
    assert answer.headers["Cache-Control"] == "private, max-age=31536000, immutable"
    assert "sandbox" in answer.headers["Content-Security-Policy"]
    assert b"SECRET" not in answer.data and b"Exif" not in answer.data and answer.data == crest_pictures.clean(data)[0]
    assert crest_pictures.clean(answer.data)[0] == answer.data                   # what is kept is a whole picture again


def test_another_picture_has_another_address_and_the_old_one_is_gone(manager):
    upload(manager, png())
    first = picture_address(201)
    upload(manager, png(dot=b"\0\0\0"))
    assert picture_address(201) != first
    assert manager.get(first).status_code == 404 and manager.get(picture_address(201)).status_code == 200


def test_taking_the_picture_off_gives_back_what_was_there(manager):
    upload(manager, png())
    manager.post(OWN, data={"do": "remove"})
    assert crests.chosen_by(team(201)) is None
    manager.post(OWN, data=GOOD)
    upload(manager, png())
    assert "picture" in crests.chosen_by(team(201))
    manager.post(OWN, data={"do": "remove"})
    assert crests.chosen_by(team(201)) == RECIPE
    manager.post(OWN, data={"do": "remove"})             # sent twice
    assert crests.chosen_by(team(201)) == RECIPE


HUGE = struct.pack(">HH", 9000, 16)                      # height and width
BAD_FILES = {
    "nothing": (b"", "Choose a picture first"),
    "svg": (b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>', "PNG, a JPEG or a WebP"),
    "html": (b"<!doctype html><script>alert(1)</script>", "PNG, a JPEG or a WebP"),
    "gif": (b"GIF89a" + bytes(40), "PNG, a JPEG or a WebP"),
    "too large": (png() + bytes(200 * 1024), "KB is the most"),
    "huge header png": (png(30000, 30000, pixels=zlib.compress(b"\0")), "1024 by 1024 is the most"),
    "just over": (png(1025, 1), "1024 by 1024 is the most"),
    "huge header jpeg": (JPEG.replace(b"\x08\x00\x08\x00\x10\x03", b"\x08" + HUGE + b"\x03"), "1024 by 1024 is the most"),
    "bomb": (png(8, 8, pixels=zlib.compress(bytes(150_000_000), 9)), "broken"),
    "too few pixels": (png(8, 8, pixels=zlib.compress(bytes(20))), "broken"),
    "half a png": (png()[:-20], "broken"),
    "half a jpeg": (JPEG[:400], "broken"),
    "half a webp": (WEBP[:60], "broken"),
    "only the first bytes": (b"\x89PNG\r\n\x1a\n", "broken"),
    "changed on the way": (png().replace(b"IDAT", b"IDAT", 1)[:-30] + b"\1" + png()[-29:], "broken"),
    "a moving png": (png(extra=part(b"acTL", bytes(8))), "moves"),
    "a moving webp": (b"RIFF" + struct.pack("<I", 22) + b"WEBPVP8X" + struct.pack("<I", 10) + b"\x02" + bytes(9), "moves"),
}


@pytest.mark.parametrize("name", BAD_FILES)
def test_a_bad_file_is_refused_with_a_reason_and_changes_nothing(manager, name):
    data, says = BAD_FILES[name]
    manager.post(OWN, data=GOOD)
    answer = upload(manager, data)                       # they are all called crest.png
    assert answer.status_code == 400 and says in answer.get_data(as_text=True)
    assert crests.chosen_by(team(201)) == RECIPE


def test_the_bomb_is_small_enough_to_be_looked_at():
    """Otherwise the test above would only show that large files are refused."""
    assert len(BAD_FILES["bomb"][0]) < crest_pictures.MOST_BYTES


def test_notes_and_hidden_things_are_cut_out():
    dirty = png(extra=part(b"tEXt", b"SECRET") + part(b"eXIf", b"SECRET")) + b"SECRET <script>"
    assert crest_pictures.clean(dirty) == (png(), "png")
    assert b"SECRET" in JPEG and b"SECRET" in WEBP
    assert b"SECRET" not in crest_pictures.clean(JPEG + b"SECRET")[0] and b"SECRET" not in crest_pictures.clean(WEBP + b"SECRET")[0]


def test_the_database_takes_no_large_picture_either(site):
    with pytest.raises(Exception, match="CHECK"):
        db.query("INSERT INTO team_crests (league_id, fantasy_team_id, picture, file_name) VALUES (2, 201, ?, 'x.png')", (bytes(204801),))


# ── Who may do what ──────────────────────────────────────────────────────────

def test_only_people_in_the_league_see_the_picture(client):
    sign_in(client, MANAGER)
    upload(client, png())
    address = picture_address(201)
    for user_id, status in ((COMMISSIONER, 200), (WATCHER, 200), (OTHER_MANAGER, 404), (STRANGER, 404), (SITE_ADMIN, 404)):
        sign_in(client, user_id)
        assert client.get(address).status_code == status, user_id
    sign_in(client, OTHER_MANAGER)                       # the same team number under the door of their own league
    assert client.get(address.replace("/l/2/", "/l/3/")).status_code == 404
    fresh = client.application.test_client()
    assert fresh.get(address).status_code in (302, 404)


@pytest.mark.parametrize("user_id, own, of_team", [(MANAGER, 302, 403), (WATCHER, 403, 403), (STRANGER, 404, 404), (SITE_ADMIN, 404, 404),
                                                   (OTHER_MANAGER, 404, 404), (COMMISSIONER, 302, 302)])
def test_who_may_change_a_crest(client, user_id, own, of_team):
    sign_in(client, user_id)
    assert client.post(OWN, data=GOOD).status_code == own
    assert client.post("/l/2/manage/teams/201/crest", data=GOOD).status_code == of_team


def test_the_admin_takes_a_picture_off_and_it_is_known(client):
    sign_in(client, MANAGER)
    upload(client, png())
    before = db.one("SELECT COUNT(*) FROM league_log WHERE league_id = 2")[0]
    sign_in(client, COMMISSIONER)
    page = client.get("/l/2/manage/teams/201/crest").text
    assert "Take the picture off" in page and team(201)["name"] in page
    assert client.post("/l/2/manage/teams/201/crest", data={"do": "remove"}).status_code == 302
    assert crests.chosen_by(team(201)) is None
    line = db.one("SELECT * FROM league_log WHERE league_id = 2 ORDER BY id DESC")
    assert line["message"] == f"Took the picture off the crest of {team(201)['name']}." and line["user_id"] == COMMISSIONER
    assert db.one("SELECT COUNT(*) FROM league_log WHERE league_id = 2")[0] == before + 1
    assert "took the picture off" in db.one("SELECT message FROM notifications WHERE user_id = ? ORDER BY id DESC", (MANAGER,))[0]
    assert "Took the picture off" in client.get("/l/2/history").text


def test_a_managers_own_choice_is_not_in_the_history(client):
    for user_id, path in ((MANAGER, OWN), (COMMISSIONER, "/l/2/manage/teams/200/crest")):        # 200 is the admin's own team
        sign_in(client, user_id)
        assert client.post(path, data=GOOD).status_code == 302
    assert db.one("SELECT COUNT(*) FROM league_log WHERE action = 'crest' -- all leagues")[0] == 0


def test_teams_of_another_league_are_out_of_reach(commissioner):
    assert commissioner.get("/l/2/manage/teams/301/crest").status_code == 404
    assert commissioner.post("/l/2/manage/teams/301/crest", data=GOOD).status_code == 404
    with pytest.raises(LeagueError):
        team_crests.save_recipe(2, 301, RECIPE, NOW)
    assert db.one("SELECT COUNT(*) FROM team_crests -- all leagues")[0] == 0


def test_a_finished_league_keeps_its_crests(client):
    sign_in(client, MANAGER)
    client.post(OWN, data=GOOD)
    db.query("UPDATE leagues SET status = 'complete', completed_at = ? WHERE id = 2", (NOW,))
    assert client.post(OWN, data={"do": "usual"}).status_code == 409 and upload(client, png()).status_code == 409
    page = client.get(OWN)
    assert page.status_code == 200 and "This season is over" in page.text and 'name="do"' not in page.text
    with pytest.raises(LeagueError):
        team_crests.back_to_usual(2, 201, NOW)
    for sql in ("DELETE FROM team_crests WHERE league_id = 2", "UPDATE team_crests SET recipe = '{}' WHERE league_id = 2",
                "INSERT INTO team_crests (league_id, fantasy_team_id, recipe) VALUES (2, 200, '{}')"):
        with pytest.raises(Exception, match="league is complete"):
            db.query(sql)


def test_an_invited_person_sees_the_teams_without_their_pictures(client):
    """They are not in the league yet, so the address would only give them a hole."""
    from tests.website import invite_token
    sign_in(client, MANAGER)
    upload(client, png())
    sign_in(client, STRANGER)
    page = client.get(f"/join/{invite_token(2)}")
    assert page.status_code == 200 and "/crests/201/" not in page.text


def test_a_team_can_still_be_deleted(client):
    sign_in(client, 92)                                  # who runs the empty league 4
    db.query("INSERT INTO fantasy_teams (league_id, name) VALUES (4, 'New')")
    new = users.teams_in(4)[0]
    team_crests.save_recipe(4, new["id"], RECIPE, NOW)
    client.post(f"/l/4/manage/teams/{new['id']}/delete")
    assert users.teams_in(4) == [] and db.one("SELECT COUNT(*) FROM team_crests WHERE league_id = 4")[0] == 0


# ── The ways to the page ─────────────────────────────────────────────────────

def test_the_ways_to_the_page(client):
    sign_in(client, MANAGER)
    assert OWN in client.get("/l/2/team").text and OWN in client.get("/l/2/your-team").text
    db.query("UPDATE leagues SET status = 'setup' WHERE id = 2")
    assert "Give your team a crest" in client.get("/l/2/").text
    sign_in(client, COMMISSIONER)
    page = client.get("/l/2/").text                      # whoever sets the league up needs the other panel first
    assert page.index("Add a team") < page.index("Give your team a crest")
    sign_in(client, MANAGER)
    client.post(OWN, data=GOOD)
    assert "Your crest" in client.get("/l/2/").text
    sign_in(client, WATCHER)
    assert OWN not in client.get("/l/2/").text
    sign_in(client, COMMISSIONER)
    assert "/l/2/manage/teams/201/crest" in client.get("/l/2/manage/teams").text
