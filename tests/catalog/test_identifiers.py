from app.catalog.identifiers import strong_identifiers


def test_ean13_and_gtin14_normalize_to_same_value():
    assert strong_identifiers({"ean": "7891234567895"}) == {"gtin": "07891234567895"}
    assert strong_identifiers({"gtin": "07891234567895"}) == {"gtin": "07891234567895"}


def test_upc12_and_ean8_are_accepted():
    assert strong_identifiers({"gtin": "036000291452"}) == {"gtin": "00036000291452"}
    assert strong_identifiers({"ean": "96385074"}) == {"gtin": "00000096385074"}


def test_separators_are_stripped():
    assert strong_identifiers({"ean": "789-1234-56789-5"}) == {"gtin": "07891234567895"}


def test_invalid_check_digit_is_dropped():
    assert strong_identifiers({"ean": "7891234567890"}) == {}


def test_non_digit_or_bad_length_dropped():
    assert strong_identifiers({"ean": "78912345678"}) == {}
    assert strong_identifiers({"gtin": "ABC1234567895"}) == {}
    assert strong_identifiers({"gtin": "00000000000000"}) == {}


def test_asin_uppercased_and_validated():
    assert strong_identifiers({"asin": " b0cmockgpu1 "}) == {}
    assert strong_identifiers({"asin": " b0cmockgp1 "}) == {"asin": "B0CMOCKGP1"}
    assert strong_identifiers({"asin": "B0-MOCK-01"}) == {}


def test_mpn_requires_brand():
    assert strong_identifiers({"mpn": "RTX4070-O12G"}) == {}


def test_mpn_with_brand_is_namespaced():
    ids = {"mpn": " RTX4070-O12G ", "brand": "ASUS"}
    assert strong_identifiers(ids) == {"mpn": "asus|rtx4070-o12g"}
    assert strong_identifiers({"mpn": "X  1"}, brand="Kingston  Fury") == {
        "mpn": "kingston fury|x 1"
    }


def test_weak_identifiers_ignored():
    ids = {"shopee_item": "1", "ae_product": "2", "mlb_catalog": "MLB3", "sku": "4"}
    assert strong_identifiers(ids) == {}
