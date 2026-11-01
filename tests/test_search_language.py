from services.search.providers import _search_language


def test_search_language():
    assert _search_language("przepis na zakwas żytni") == "pl"
    assert _search_language("pogoda w Rabce") == "pl"
    assert _search_language("jak kupić bilet") == "pl"
    assert _search_language("Odyssey Honda") == "en"
    assert _search_language("Canada latest news") == "en"
