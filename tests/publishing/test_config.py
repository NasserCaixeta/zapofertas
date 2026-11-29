"""Config de publicação (`config/publishing.yaml`)."""

from decimal import Decimal
from pathlib import Path

import pytest
import yaml

from app.publishing.config import (
    DEFAULT_PUBLISHING_PATH,
    PublishingConfigError,
    load_publishing_config,
)


def _write(tmp_path: Path, data: dict) -> Path:
    path = tmp_path / "publishing.yaml"
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    return path


def _base() -> dict:
    return yaml.safe_load(DEFAULT_PUBLISHING_PATH.read_text(encoding="utf-8"))


def test_default_file_loads():
    cfg = load_publishing_config()
    assert cfg.version
    assert cfg.timezone == "America/Sao_Paulo"
    r = cfg.rules
    assert r.min_republish_hours == 24
    assert r.republish_price_drop_pct == Decimal("0.05")
    assert r.product_window_hours == 12
    assert r.snapshot_max_age_minutes == 60
    assert r.reaper_sending_timeout_minutes == 10
    assert r.max_attempts == 3
    assert {"default", "telegram"} <= set(cfg.templates)
    assert set(cfg.channel_templates) == {"whatsapp_group", "telegram_channel", "dry_run"}
    assert cfg.template_for("telegram_channel").format == "telegram_html"
    assert cfg.template_for("dry_run").format == "whatsapp"
    assert cfg.affiliate.mock_host == "mock.zapofertas.invalid"
    assert "shopee.com.br" in cfg.affiliate.allowed_hosts["shopee"]


def test_float_rejected(tmp_path):
    data = _base()
    data["rules"]["republish_price_drop_pct"] = 0.05
    with pytest.raises(PublishingConfigError, match="float"):
        load_publishing_config(_write(tmp_path, data))


@pytest.mark.parametrize("line", ["{title.upper}", "{nope}", "{title!r}", "{title[0]}"])
def test_unknown_field_in_template_rejected(tmp_path, line):
    data = _base()
    data["templates"]["default"]["lines"].append(line)
    with pytest.raises(PublishingConfigError):
        load_publishing_config(_write(tmp_path, data))


def test_template_requires_affiliate_link(tmp_path):
    data = _base()
    data["templates"]["default"]["lines"] = ["{title}"]
    with pytest.raises(PublishingConfigError, match="affiliate_link"):
        load_publishing_config(_write(tmp_path, data))


def test_channel_template_must_exist(tmp_path):
    data = _base()
    data["channel_templates"]["dry_run"] = "inexistente"
    with pytest.raises(PublishingConfigError, match="inexistente"):
        load_publishing_config(_write(tmp_path, data))


def test_bad_timezone_rejected(tmp_path):
    data = _base()
    data["timezone"] = "Mars/Olympus"
    with pytest.raises(PublishingConfigError):
        load_publishing_config(_write(tmp_path, data))


def test_unknown_key_rejected(tmp_path):
    data = _base()
    data["rules"]["foo"] = 1
    with pytest.raises(PublishingConfigError):
        load_publishing_config(_write(tmp_path, data))


def test_missing_file(tmp_path):
    with pytest.raises(PublishingConfigError, match="não encontrado"):
        load_publishing_config(tmp_path / "x.yaml")


def test_settings_defaults(base_env):
    from app.core.config import Settings

    s = Settings()
    assert s.publishing_config_path == DEFAULT_PUBLISHING_PATH
    assert s.publishing_enqueue_interval_s == 300
    assert s.publishing_dispatch_interval_s == 30
    assert s.publishing_reap_interval_s == 300


def test_link_cannot_depend_on_optional_field(tmp_path):
    data = _base()
    data["templates"]["default"]["lines"] = ["{affiliate_link} {coupon_code}"]
    with pytest.raises(PublishingConfigError, match="affiliate_link"):
        load_publishing_config(_write(tmp_path, data))
