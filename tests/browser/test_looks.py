"""Words that have to fit where they stand, measured in a real browser: nothing cut off, nothing under something else."""

import pytest

from tests import season_2027
from tests.browser.browsers import Website

ALEX = 2


@pytest.fixture
def season_site(tmp_path, monkeypatch, browsers):
    """season_site("make_season") starts the season of tests/season_2027.py at the moment that server.py says."""
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "season.db"))
    monkeypatch.setenv("DISABLE_DRAFT_CLOCK", "1")
    season_2027.build(tmp_path / "season.db", "friday")
    started = []

    def make(made_by):
        started.append(Website(tmp_path, made_by, league_id=2))
        started[0].start()
        return started[0]
    yield make
    browsers.order("close_all")
    for site in started:
        site.stop()


def test_the_matches_on_a_card_take_one_line_each(season_site, enter):
    """Also the one that is so far away that it needs a date, and also with seven cards in a row."""
    site = season_site("make_season")
    too_long = """[...document.querySelectorAll('.card-note > .full')].filter(line => {
        const words = document.createRange();
        words.selectNodeContents(line);
        const place = words.getBoundingClientRect(), arrows = line.closest('li').querySelector('.swapb i').getBoundingClientRect();
        return place.height > 1.5 * parseFloat(getComputedStyle(line).lineHeight) || place.right > arrows.left;
    }).map(line => line.textContent)"""
    for width in (768, 1180, 1440):
        page = enter(site, ALEX, name=f"wide{width}", path="/team", phone=False, width=width)
        page.run("document.fonts.ready.then(() => true)")
        assert "23 May 11:00 v BRO" in page.sees(".hand")
        assert page.run(too_long) == [], width
        page.run("document.querySelector('.hand').classList.add('seven')")
        page.run("document.querySelector('.hand').append(document.querySelector('.hand li:nth-child(4)').cloneNode(true))")
        page.wait_for("document.getAnimations().length === 0")      # the letters take a moment to change their width
        assert page.run(too_long) == [], width
    phone = enter(site, ALEX, name="phone", path="/team")
    assert "v HLE, BRO" in phone.sees(".hand") and "23 May" not in phone.sees(".hand")


def test_the_season_list_has_room_for_the_names_on_a_tablet(season_site, enter):
    page = enter(season_site("make_season"), ALEX, path="/team", phone=False, width=768)
    assert page.run("Math.max(...[...document.querySelectorAll('.run b')].map(name => name.getBoundingClientRect().height))") < 30


def test_no_name_is_cut_off_on_a_phone(season_site, enter):
    """ShowMaker and deokdam are among them, on the side of the row that has the least room too."""
    site = season_site("make_season_friday")
    page = enter(site, ALEX, name="find", path="/week/7")
    matchups = [address.removeprefix("/l/2") for week in (6, 7) for address in page.run(
        f"fetch('/l/2/week/{week}').then(answer => answer.text()).then(text => [...new Set(text.match(/\\/l\\/2\\/week\\/{week}\\/\\d+/g))])")]
    assert len(matchups) >= 6
    for width in (360, 390):
        phone = enter(site, ALEX, name=f"phone{width}", path="/week/7", width=width, still=True)
        seen = ""
        for push in (6, -6):
            for path in matchups:
                phone.order("go", address=site.address(path))
                phone.run(f"document.querySelectorAll('.pair').forEach(row => row.style.setProperty('--p', {push}))")
                phone.run("document.fonts.ready.then(() => true)")
                seen += phone.sees(".lu")
                phone.wait_for("document.getAnimations().length === 0")
                assert phone.run("[...document.querySelectorAll('.hf .name')].filter(name => name.scrollWidth > name.clientWidth)"
                                 ".map(name => name.textContent)") == [], (width, path, push)
        assert "ShowMaker" in seen and "deokdam" in seen


def test_the_chip_with_the_role_covers_no_words_however_far_the_line_leans(season_site, enter):
    """The chip is a slanted box, so its lower corner comes out further than its middle."""
    site = season_site("make_season_friday")
    touching = """(() => {
        const found = [];
        document.querySelectorAll('.pair').forEach(row => {
            const chip = row.querySelector('.slt'), box = chip.getBoundingClientRect();
            const slant = Math.abs(new DOMMatrix(getComputedStyle(chip, '::before').transform).c) * box.height / 2;
            row.querySelectorAll('.nx').forEach(line => {
                const words = document.createRange();
                words.selectNodeContents(line);
                const place = words.getBoundingClientRect();
                const beside = place.right < box.left - slant || place.left > box.right + slant;
                const under = place.top > box.bottom + 3;
                if (!beside && !under) found.push(line.textContent);
            });
        });
        return found; })()"""
    for width in (1180, 1440):
        page = enter(site, ALEX, name=f"wide{width}", path="/week/7", phone=False, width=width)
        for lean, push in ((15, 6), (15, -6), (-15, 6), (-15, -6)):
            page.run("document.fonts.ready.then(() => true)")
            page.run(f"document.querySelector('.arena').style.setProperty('--ln', {lean});"
                     f"document.querySelectorAll('.pair').forEach(row => row.style.setProperty('--p', {push}))")
            page.wait_for("document.getAnimations().length === 0")
            assert page.run(touching) == [], (width, lean, push)


def test_after_the_two_sides_have_come_together_no_head_covers_the_words_above_it(season_site, enter):
    """A row that still belongs to an animation is a layer of its own, and then the head of the next row lies on it."""
    page = enter(season_site("make_season_friday"), ALEX, path="/week/7", phone=False, still=False)
    page.wait_for("document.getAnimations().every(one => one.playState === 'finished')")
    assert page.run("document.getAnimations().filter(one => one.effect.target.matches('.hf')).length") == 0


def test_the_crest_in_the_table_stands_beside_the_player_and_not_on_him(season_site, enter):
    """--X says where the middle of his face is. There are no photos here, so nothing else can be measured."""
    site = season_site("make_season")
    for width in (360, 768, 1440):
        page = enter(site, ALEX, name=f"table{width}", path="/table", phone=width < 740, width=width)
        room = page.run("""[...document.querySelectorAll('.band .pics')].map(cell => {
            const picture = cell.querySelector('.run'), crest = cell.querySelector('.crest').getBoundingClientRect();
            const face = picture.getBoundingClientRect().left + parseFloat(getComputedStyle(picture).getPropertyValue('--X'));
            return crest.width >= 30 && crest.right <= face; })""")
        assert len(room) == 8 and all(room), (width, room)
