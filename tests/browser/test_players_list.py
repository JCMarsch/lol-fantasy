"""The buttons of the Players list that change your list for the draft, in a real browser."""

from services import draft, moves
from services.draft_board import get_list


def saved():
    """What the server has, as codes: ["player-3", ...]"""
    return [moves.item_code(item) for item in get_list(1, draft.real_draft(1)["id"], 2)]


def press(page, what, *codes):
    """Presses these buttons one after another without waiting for anything."""
    page.run("for (const code of %s) { for (const form of document.querySelectorAll('form')) {"
             " if (form.elements.do?.value === '%s' && form.querySelector('[name=item]').value === code) { form.querySelector('button').click(); break; } } }"
             % (list(codes), what))


def test_quick_presses_are_all_saved_in_their_order(website, enter):
    """On a slow connection the next press comes while the one before is still on its way."""
    page = enter(website(), 2, path="/players?who=all")
    page.network({"path": "/players/list", "what": "delay", "ms": 700, "times": 9})
    press(page, "add", "player-7", "player-3", "player-12")
    page.wait_to_see("Saving your list")
    page.wait_to_see("Your list is saved.", seconds=15)
    assert saved() == ["player-7", "player-3", "player-12"]
    assert page.sees().count("Your list is saved.") == 1
    press(page, "earlier", "player-12", "player-12")         # two places up
    press(page, "remove", "player-3")
    page.wait_for("document.querySelectorAll('.wish li').length === 2", seconds=15)
    assert saved() == ["player-12", "player-7"]


def test_without_a_connection_nothing_is_claimed(website, enter):
    page = enter(website(), 2, path="/players?who=all")
    page.order("offline", on=True)
    press(page, "add", "player-7", "player-3")
    page.wait_to_see("No connection. Your last change was not saved.")
    page.order("offline", on=False)
    press(page, "add", "player-3")
    page.wait_to_see("Your list is saved.", seconds=15)
    assert saved() == ["player-3"]


def test_a_list_that_changed_on_another_device_is_not_undone(website, enter):
    site = website()
    page = enter(site, 2, path="/players?who=all")
    phone = page.other_tab("phone")
    phone.order("go", address=site.address("/players?who=all"))
    press(phone, "add", "player-9")
    phone.wait_to_see("Your list is saved.", seconds=15)
    press(page, "add", "player-7", "player-3")
    page.wait_for("document.querySelectorAll('.wish li').length === 1", seconds=15)
    assert saved() == ["player-9"] and "Your list is saved." not in page.sees()


def test_on_a_phone_a_link_at_the_top_leads_to_your_list(website, enter):
    """There the list stands below all the players. On a wide screen it stands beside them and needs no link."""
    site = website()
    page = enter(site, 2, path="/players?who=all")
    in_sight = "(() => { const box = document.querySelector('%s').getBoundingClientRect(); return box.height > 0 && box.top >= 0 && box.bottom <= innerHeight; })()"
    assert page.run(in_sight % ".to-list a") and not page.run(in_sight % "#your-list h2")
    assert page.sees(".to-list") == "Your list for the draft: nobody yet"
    page.tap(".to-list a")
    page.wait_for(in_sight % "#your-list h2")
    press(page, "add", "player-7")
    page.wait_to_see("Your list for the draft: 1 player", seconds=15, where=".to-list")
    wide = enter(site, 3, path="/players?who=all", phone=False)
    assert wide.run(in_sight % "#your-list h2") and not wide.run(in_sight % ".to-list a")
