import pytest

from routes.chat_routes import _BROWSER_INTENT_RE


@pytest.mark.parametrize("text", [
    "Wejdź na books.toscrape.com, otwórz kategorię Travel i podaj 3 najtańsze książki",
    "otwórz stronę sephora", "kliknij Zaloguj", "zrób zrzut ekranu", "zaloguj się na quotes.toscrape.com",
    "wejdz na https://example.com", "Na the-internet.herokuapp.com wypełnij formularz logowania",
    "open the site", "click the button",
])
def test_browser_requests_get_browser_tools(text):
    assert _BROWSER_INTENT_RE.search(text.lower())


@pytest.mark.parametrize("text", [
    "otwórz notatkę z EPE", "wejdź w szczegóły", "jakie mamy linki podglądu", "pokaż kartę przedmiotu EPE",
    "dopisz do notatki, że kolokwium jest na Delcie",
])
def test_note_and_link_requests_do_not(text):
    assert not _BROWSER_INTENT_RE.search(text.lower())
