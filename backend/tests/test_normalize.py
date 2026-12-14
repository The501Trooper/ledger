import pytest

from ledger.normalize import normalize_description


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("FRESH MART #5001 555-555-0101 IL           10/07", "FRESH MART"),
        ("FRESH MART #0080 SPRINGFIELD IL               10/04", "FRESH MART SPRINGFIELD"),
        ("TACO SHACK 12005 OLO 555-555-0102 IL             10/07", "TACO SHACK OLO"),
        (
            "ORIG CO NAME:CITY POWER-GAS CO ENTRY DESCR:CITYPOWER SEC:TEL "
            "IND ID:00000000001     ORIG ID:0000000002",
            "CITY POWER-GAS",
        ),
        (
            "POS DEBIT                CSP*Puzzle Escape Rooms   SPRINGFIEL      IL",
            "CSP*PUZZLE ESCAPE ROOMS SPRINGFIEL",
        ),
        (
            "Online Transfer to  CHK ...8104 transaction#: 12345678901 10/05",
            "ONLINE TRANSFER TO CHK",
        ),
        ("Zelle payment to Pat JPM99abc0xyz", "ZELLE PAYMENT TO PAT"),
        ("AMAZON MKTPL*7Q1234X Amzn.com/bill WA        08/17", "AMAZON MKTPL"),
        ("CACM062 ACME NORT PAYROLL                    PPD ID: 9990001111", "ACME NORT PAYROLL"),
        ("PIZZA HUT  004862 https://ipcha IL           10/05", "PIZZA HUT"),
        ("Payment to Chase card ending in 8103 09/08", "PAYMENT TO CHASE CARD ENDING"),
        ("SMOKEY BAR-B-Q SHELBYVILLE MO                     08/16", "SMOKEY BAR-B-Q SHELBYVILLE"),
        ("WL *STEAM PURCHASE", "WL STEAM PURCHASE"),
        ("MONTHLY SERVICE FEE", "MONTHLY SERVICE FEE"),
        ("7-ELEVEN 35512 SHELBYVILLE IL", "7-ELEVEN SHELBYVILLE"),
        ("PHILLIPS 66 SPRINGFIELD IL", "PHILLIPS 66 SPRINGFIELD"),
        ("STEAMGAMES.COM 4259522 425-8899642 WA        08/15", "STEAMGAMES"),
        ("STREAMSITE.COM", "STREAMSITE"),
        ("AMAZON.COM*RT4KD0Z53 AMZN.COM/BILL WA", "AMAZON"),
        ("OTT VIDEOCO VIDEOCO.TV", "OTT VIDEOCO VIDEOCO.TV"),
        ("CO", "CO"),
        ("   ", ""),
    ],
)
def test_normalize_description(raw: str, expected: str) -> None:
    assert normalize_description(raw) == expected


def test_normalize_is_idempotent() -> None:
    once = normalize_description("FRESH MART #5001 555-555-0101 IL 10/07")
    assert normalize_description(once) == once
