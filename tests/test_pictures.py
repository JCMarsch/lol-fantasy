"""Champion art, photos and logos: which picture is shown, who may see it, and how the files get there."""

import os
import zipfile

import pytest
from flask import g, render_template_string

import cards
import pictures
from database import connection as db
from database import users
from scripts import fetch_champions
from services import picture_files
from tests.website import sign_in

WEBP = b"RIFF\x00\x00\x00\x00WEBPVP8 a picture, more or less"
PNG = b"\x89PNG\r\n\x1a\n a picture"
JPG = b"\xff\xd8\xff\xe0 a picture"


@pytest.fixture
def art_folder(tmp_path, monkeypatch):
    folder = tmp_path / "art"
    monkeypatch.setenv("ART_FOLDER", str(folder))
    return folder


def put(folder, *names):
    for name in names:
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(WEBP)


def player_item(name):
    return "player", db.one("SELECT id FROM players WHERE name = ?", (name,))["id"]


@pytest.fixture
def on_a_page(season_app):
    """Runs what is inside it as a page of league 2 that Alex opened."""
    with season_app.test_request_context("/l/2/"):
        g.user = users.get(2)
        g.league = db.one("SELECT * FROM leagues WHERE id = 2")
        yield


# ── Which picture ────────────────────────────────────────────────────────────

def test_the_head_of_a_page_shows_a_champion_whom_we_have(on_a_page, art_folder):
    played = [look["champion"] for look in pictures.looks().values() if look["champion"]]          # a pro team plays none
    most, other = sorted(set(played), key=lambda champion: (-played.count(champion), champion))[:2]
    put(art_folder, *(f"champions/{pictures.champ_key(champion)}.jpg" for champion in (most, other)))
    assert [pictures.popular(place) for place in range(3)] == [most, other, most]
    head = "{% import '_shared/ui.html' as ui with context %}{{ ui.strip('Rules', champion=champion) }}"
    assert f"/art/champions/{pictures.champ_key(most)}.jpg" in render_template_string(head, champion=most)
    assert "/art/" not in render_template_string(head, champion="Nobody we know")          # the badge is there instead


def test_without_art_the_head_of_a_page_has_the_badge(on_a_page, art_folder):
    assert pictures.popular() == "" and pictures.popular(3) == ""


def test_a_player_stands_before_the_champion_they_play_most(on_a_page, art_folder):
    faker = player_item("Faker")
    champion = pictures.champ_key(pictures.looks()[faker]["champion"])
    most = db.query("""SELECT champion, COUNT(*) AS games FROM player_games WHERE player_id = ?
                       GROUP BY champion ORDER BY games DESC""", (faker[1],))
    assert champion in [pictures.champ_key(row["champion"]) for row in most if row["games"] == most[0]["games"]]
    put(art_folder, f"champions/{champion}.jpg", f"champions/{champion}-small.webp", "players/faker.webp")
    shown = pictures.pic(faker)
    assert f"/art/champions/{champion}-small.webp" in shown and "/art/players/faker.webp" in shown
    assert "no-photo" not in shown and 'aria-hidden="true"' in shown


def test_a_pro_team_is_its_logo(on_a_page, art_folder):
    gen = "team", db.one("SELECT id FROM pro_teams WHERE name = 'Gen.G'")["id"]
    put(art_folder, "teams/gen.webp")
    assert "/art/teams/gen.webp" in pictures.pic(gen)


def test_what_is_missing_is_left_out(on_a_page, art_folder):
    faker, team = player_item("Faker"), ("team", 1)
    letters = pictures.pic(faker)                                    # nothing there: the pro team's letters
    assert "<img" not in letters and "<b class=\"code\">T1</b>" in letters
    assert "<img" not in pictures.pic(team) and "--team:#" in pictures.pic(team)
    assert "<img" not in pictures.pic(("player", 999999))            # somebody we do not know


def test_a_champion_alone_and_a_photo_alone(on_a_page, art_folder):
    faker = player_item("Faker")
    champion = pictures.champ_key(pictures.looks()[faker]["champion"])
    put(art_folder, f"champions/{champion}.webp")
    assert "no-photo" in pictures.pic(faker) and pictures.pic(faker).count("<img") == 1
    g.pop("pictures")
    (art_folder / "champions" / f"{champion}.webp").unlink()
    put(art_folder, "players/faker.webp")
    assert "no-photo" not in pictures.pic(faker) and pictures.pic(faker).count("<img") == 1


def test_two_players_with_one_name_never_get_each_others_photo(on_a_page, art_folder):
    one, other = player_item("Faker"), player_item("Chovy")
    db.query("UPDATE players SET name = 'Faker' WHERE id = ?", (other[1],))
    team = pictures.looks()[one]["pro_team"].lower()
    put(art_folder, "players/faker.webp", f"players/faker-{team}.webp")
    assert f"faker-{team}.webp" in pictures.pic(one)
    assert "/art/players/" not in pictures.pic(other)


def test_switched_off_there_is_no_picture_at_all(on_a_page, art_folder):
    put(art_folder, "players/faker.webp", "teams/t1.webp")
    db.query("INSERT OR REPLACE INTO site_settings (key, value) VALUES ('show_art', '0')")
    assert "<img" not in pictures.pic(player_item("Faker"))


def test_a_page_without_a_user_gets_no_photo(on_a_page, art_folder):
    put(art_folder, "players/faker.webp")
    g.user = None
    assert "<img" not in pictures.pic(player_item("Faker"))


def test_the_sign_in_page_shows_champions_only(season_app, art_folder):
    put(art_folder, "champions/Jhin.jpg", "champions/Ezreal.jpg", "players/faker.webp", "teams/t1.webp")
    page = season_app.test_client().get("/login").text
    assert "/art/champions/Jhin.jpg" in page and "/art/champions/Ezreal.jpg" in page
    assert "/art/players/" not in page and "/art/teams/" not in page
    assert "js/base.js" in page                                      # it puts the faces in their places


def test_every_champion_of_the_data_file_has_a_place_in_the_picture():
    assert pictures.FACES.keys() == cards.MOODS.keys() and len(pictures.FACES) == 173
    assert all(0 < face["x"] < 100 and 0 < face["y"] < 100 and 0 < face["s"] < 1 for face in pictures.FACES.values())
    windows = [face["win"] for face in pictures.FACES.values() if "win" in face]          # the same for a card, as shares
    assert all(len(window) == 3 and all(0 < share < 1 for share in window) for window in windows)
    assert all(1 < head["iw"] < 4 and 0 < head["cx"] < head["iw"] for head in pictures.HEADS.values())


# ── The zip file ─────────────────────────────────────────────────────────────

def make_zip(tmp_path, files):
    path = tmp_path / "pictures.zip"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return path


def files_in(folder):
    return sorted(os.path.relpath(os.path.join(where, name), folder) for where, _, names in os.walk(folder) for name in names)


def test_pictures_of_a_zip_are_saved_under_our_own_names(season, art_folder, tmp_path):
    zip_path = make_zip(tmp_path, {"my pictures/players/FAKER.png": WEBP, "teams/T1.webp": PNG,
                                   "champions/Lee Sin.jpg": JPG, "champions/Jhin-small.webp": WEBP,
                                   "__MACOSX/players/._FAKER.png": b"rubbish"})
    saved, refused = picture_files.import_zip(zip_path, str(art_folder))
    assert refused == []
    assert files_in(art_folder) == ["champions/Jhin-small.webp", "champions/LeeSin.jpg", "players/faker.webp", "teams/t1.png"]
    assert sorted(saved) == files_in(art_folder)


def test_a_new_picture_replaces_the_old_one(season, art_folder, tmp_path):
    put(art_folder, "teams/t1.webp")
    picture_files.import_zip(make_zip(tmp_path, {"teams/T1.png": PNG}), str(art_folder))
    assert files_in(art_folder) == ["teams/t1.png"]


@pytest.mark.parametrize("name", ["../../outside.webp", "players/../../../outside.webp", "/etc/players/../outside.webp",
                                  "..\\..\\outside.webp", "outside.webp", "secrets/faker.webp"])
def test_no_file_gets_out_of_the_folder(season, art_folder, tmp_path, name):
    before = files_in(tmp_path)
    saved, refused = picture_files.import_zip(make_zip(tmp_path, {name: WEBP}), str(art_folder))
    assert saved == [] and len(refused) == 1
    assert files_in(tmp_path) == sorted(before + ["pictures.zip"])


def test_only_pictures_are_taken(season, art_folder, tmp_path):
    files = {"players/faker.webp": b"<script>alert(1)</script>", "teams/t1.svg": b"<svg onload='x()'/>",
             "players/zeus.webp": b"", "players/nobody at all.webp": WEBP, "teams/xyz.webp": WEBP}
    saved, refused = picture_files.import_zip(make_zip(tmp_path, files), str(art_folder))
    assert saved == [] and len(refused) == 5 and files_in(tmp_path / "art") == []


def test_a_name_that_two_players_have_needs_the_team(season, art_folder, tmp_path):
    db.query("UPDATE players SET name = 'Faker' WHERE name = 'Zeus'")
    files = {"players/faker.webp": WEBP, "players/faker-T1.webp": WEBP}
    saved, refused = picture_files.import_zip(make_zip(tmp_path, files), str(art_folder))
    assert saved == ["players/faker-t1.webp"] and "Several players" in refused[0][1]


def test_limits(season, art_folder, tmp_path, monkeypatch):
    monkeypatch.setattr(picture_files, "MAX_FILE", 1000)
    saved, refused = picture_files.import_zip(make_zip(tmp_path, {"teams/t1.webp": WEBP + b"0" * 5_000_000}), str(art_folder))
    assert saved == [] and "larger than" in refused[0][1]
    monkeypatch.setattr(picture_files, "MAX_TOTAL", 60)
    with pytest.raises(picture_files.PictureError, match="Unpacked"):
        picture_files.import_zip(make_zip(tmp_path, {"teams/t1.webp": WEBP, "teams/gen.webp": WEBP}), str(art_folder))
    monkeypatch.setattr(picture_files, "MAX_FILES", 1)
    with pytest.raises(picture_files.PictureError, match="limit"):
        picture_files.import_zip(make_zip(tmp_path, {"teams/t1.webp": WEBP, "teams/gen.webp": WEBP}), str(art_folder))


def test_no_zip_and_no_folder(season, art_folder, tmp_path):
    (tmp_path / "x.zip").write_bytes(b"not a zip")
    with pytest.raises(picture_files.PictureError, match="not a zip"):
        picture_files.import_zip(tmp_path / "x.zip", str(art_folder))
    with pytest.raises(picture_files.PictureError, match="ART_FOLDER"):
        picture_files.import_zip(tmp_path / "x.zip", "")


# ── Champion art from Data Dragon ────────────────────────────────────────────

def test_missing_champions_are_fetched_and_the_rest_is_left_alone(tmp_path, monkeypatch):
    asked = []

    class Answer:
        content = JPG

    def fake_get(address):
        asked.append(address)
        if "Broken" in address:
            raise fetch_champions.requests.HTTPError("404")
        return Answer()

    monkeypatch.setattr(fetch_champions, "get", fake_get)
    monkeypatch.setattr(fetch_champions, "Image", None)              # Rifty's own server has no Pillow
    monkeypatch.setattr(fetch_champions.time, "sleep", lambda seconds: None)
    (tmp_path / "Ahri.jpg").write_bytes(b"old")
    assert fetch_champions.fetch(["Ahri", "Broken", "Jhin"], str(tmp_path)) == (1, ["Broken"])
    assert asked == ["/cdn/img/champion/splash/Broken_0.jpg", "/cdn/img/champion/splash/Jhin_0.jpg"]
    assert files_in(tmp_path) == ["Ahri.jpg", "Jhin.jpg"] and (tmp_path / "Ahri.jpg").read_bytes() == b"old"


# ── The notices ──────────────────────────────────────────────────────────────

RIOT = ("Rifty isn't endorsed by Riot Games and doesn't reflect the views or opinions of Riot Games or anyone officially "
        "involved in producing or managing Riot Games properties. Riot Games and all associated properties are trademarks "
        "or registered trademarks of Riot Games, Inc.")


@pytest.mark.parametrize("user_id", [None, 91, 90, 3, 2, 92, 1])     # outsiders, members, managers, commissioners, admin
def test_everybody_can_read_the_notices(season_app, user_id):
    client = season_app.test_client()
    if user_id:
        sign_in(client, user_id)
    page = client.get("/credits")
    assert page.status_code == 200 and RIOT in page.text.replace("&#39;", "'")
    assert "Leaguepedia" in page.text and "CC BY-SA" in page.text and "Oracle's Elixir" in page.text


def test_every_page_links_to_the_notices(season_app):
    client = season_app.test_client()
    assert 'href="/credits"' in client.get("/login").text
    assert 'href="/credits"' in client.get("/no/such/page").text
    sign_in(client, 2)
    assert 'href="/credits"' in client.get("/me").text


def test_the_notices_need_no_database(season_app, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", "/nowhere/at/all.db")
    assert season_app.test_client().get("/credits").status_code == 200


@pytest.mark.parametrize("league_id, user_id", [(1, 2), (2, 2), (3, 92)])
def test_pictures_in_a_finished_a_running_and_an_empty_league(season_app, art_folder, league_id, user_id):
    with season_app.test_request_context():
        g.user, g.league = users.get(user_id), db.one("SELECT * FROM leagues WHERE id = ?", (league_id,))
        assert all("<span" in pictures.pic(item) for item in pictures.looks())
        assert len(pictures.looks()) > 0 or league_id == 3


def test_the_logo_of_a_pro_team(on_a_page, art_folder):
    team = db.one("SELECT id, short_name FROM pro_teams WHERE short_name = 'T1'")
    put(art_folder, "teams/t1.webp")
    assert "/art/teams/t1.webp" in pictures.pic(("team", team["id"]))
