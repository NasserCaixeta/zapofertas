import json
from types import SimpleNamespace

from app.connectors.validate import main


def test_validate_summarizes_sample_without_db_or_affiliate(gpu_category, capsys):
    item = SimpleNamespace(available=False, currency="BRL", data_origin="real")

    class Connector:
        data_origin = "real"

        def discover(self, category, limit):
            assert category == gpu_category and limit == 3
            return [item]

        def get_item(self, external_id):
            assert external_id == "123"
            return item

    assert (
        main(
            ["shopee", gpu_category.slug, "--item", "123"],
            registry={"shopee": Connector()},
            categories=[gpu_category],
        )
        == 0
    )
    result = json.loads(capsys.readouterr().out)
    assert result["amostra"] == 1 and result["estoque_confirmado"] == 0
    assert result["item_encontrado"] is True
    assert result["moedas"] == ["BRL"]


def test_validate_rejects_mock_without_making_calls(gpu_category, capsys):
    result = main(
        ["shopee", gpu_category.slug],
        registry={"shopee": SimpleNamespace(data_origin="mock")},
        categories=[gpu_category],
    )
    assert result == 2
    assert "conector real" in capsys.readouterr().err


def test_validate_empty_sample_is_inconclusive(gpu_category, capsys):
    result = main(
        ["shopee", gpu_category.slug],
        registry={"shopee": SimpleNamespace(data_origin="real", discover=lambda *_: [])},
        categories=[gpu_category],
    )
    assert result == 1
    assert json.loads(capsys.readouterr().out)["amostra"] == 0
