from tests.db.conftest import _alembic_config


def test_alembic_config_accepts_url_with_percent_encoding():
    url = "postgresql+psycopg://zap:p%40ss%25w@localhost:5432/zapofertas_test"
    assert _alembic_config(url).get_main_option("sqlalchemy.url") == url
