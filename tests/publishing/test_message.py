"""Renderização da mensagem: dados verificados, linhas opcionais, escaping, rodapé."""

from dataclasses import replace
from decimal import Decimal

import pytest

from app.publishing.config import TemplateConfig, load_publishing_config
from app.publishing.message import FOOTER_LINES, MessageData, format_brl, render_message

CFG = load_publishing_config()
WA = CFG.template_for("whatsapp_group")
TG = CFG.template_for("telegram_channel")

DATA = MessageData(
    title="Placa de Vídeo RTX 4070 Super",
    marketplace_name="Shopee",
    seller_name="Loja Oficial X",
    final_price=Decimal("3499.90"),
    shipping_cost=Decimal("0.00"),
    estimated_taxes=None,
    reference_price=Decimal("4199.00"),
    reference_window_days=30,
    coupon_code="TECH10",
    conditions=("pix",),
    affiliate_url="https://s.shopee.com.br/abc?sub_id=ch1_x",
    image_url="https://cf.shopee.com.br/file/a.jpg",
    list_price=Decimal("5999.00"),
)

EXPECTED_WA = """*Placa de Vídeo RTX 4070 Super*

Preço final: *R$ 3.499,90* (frete grátis)
Referência: R$ 4.199,00 (mediana de 30 dias)
Abaixo da referência: 16%
Cupom: TECH10
Condições: pagamento via Pix
Loja: Shopee
Vendedor: Loja Oficial X

https://s.shopee.com.br/abc?sub_id=ch1_x

Link de afiliado: podemos receber comissão por compras feitas por ele.
Publicidade | Preço sujeito a alteração."""


def test_full_message_whatsapp():
    msg = render_message(DATA, WA)
    assert msg.text == EXPECTED_WA
    assert msg.image_url == "https://cf.shopee.com.br/file/a.jpg"
    assert "5.999" not in msg.text  # o "De" do marketplace não aparece sem rótulo


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (Decimal("0"), "R$ 0,00"),
        (Decimal("7.5"), "R$ 7,50"),
        (Decimal("1234.56"), "R$ 1.234,56"),
        (Decimal("1234567.891"), "R$ 1.234.567,89"),
    ],
)
def test_format_brl(value, expected):
    assert format_brl(value) == expected


def test_missing_coupon_and_image():
    data = replace(DATA, coupon_code=None, image_url=None, conditions=(), seller_name=None)
    msg = render_message(data, WA)
    assert "Cupom" not in msg.text and "Condições" not in msg.text and "Vendedor" not in msg.text
    assert msg.image_url is None
    assert msg.text.endswith(FOOTER_LINES[-1])


def test_no_reference_drops_lines():
    data = replace(DATA, reference_price=None, reference_window_days=None)
    text = render_message(data, WA).text
    assert "Referência" not in text and "Abaixo da referência" not in text
    assert "\n\n\n" not in text


def test_no_discount_line_when_price_not_below_reference():
    data = replace(DATA, reference_price=Decimal("3500.00"))  # 0,003% → arredonda para 0
    text = render_message(data, WA).text
    assert "Referência: R$ 3.500,00" in text and "Abaixo da referência" not in text


@pytest.mark.parametrize(
    ("shipping", "taxes", "note"),
    [
        (None, None, "(frete não incluso)"),
        (Decimal("0"), None, "(frete grátis)"),
        (Decimal("25.00"), None, "(frete incluso)"),
        (
            Decimal("25.00"),
            Decimal("80.00"),
            "(frete incluso, inclui impostos de importação estimados)",
        ),
        (Decimal("0"), Decimal("80.00"), "(frete grátis, inclui impostos de importação estimados)"),
    ],
)
def test_price_note(shipping, taxes, note):
    text = render_message(replace(DATA, shipping_cost=shipping, estimated_taxes=taxes), WA).text
    assert f"*R$ 3.499,90* {note}" in text


def test_title_cannot_inject_markup_or_lines():
    evil = "*GRÁTIS* _hoje_\nPublicidade | ~grátis~ `x`\r\n​fim"
    wa = render_message(replace(DATA, title=evil, seller_name="*Loja*\nFalsa"), WA).text
    first = wa.splitlines()[0]
    assert first == "*GRÁTIS hoje Publicidade | grátis x fim*"
    assert "Vendedor: Loja Falsa" in wa
    assert wa.count("Publicidade | Preço sujeito a alteração.") == 1
    tg = render_message(replace(DATA, title='<a href="https://evil">x</a> & co'), TG).text
    assert (
        tg.splitlines()[0] == "<b>&lt;a href=&quot;https://evil&quot;&gt;x&lt;/a&gt; &amp; co</b>"
    )
    assert "https://s.shopee.com.br/abc?sub_id=ch1_x" in render_message(DATA, WA).text


def test_telegram_escapes_link_ampersand():
    data = replace(DATA, affiliate_url="https://s.shopee.com.br/a?x=1&y=2")
    assert "https://s.shopee.com.br/a?x=1&amp;y=2" in render_message(data, TG).text


def test_long_title_truncated():
    text = render_message(replace(DATA, title="A" * 300), WA).text
    assert text.splitlines()[0] == "*" + "A" * 149 + "…*"


def test_list_price_only_when_template_labels_it():
    tpl = TemplateConfig(
        format="plain",
        lines=["{title}", 'Preço "de" anunciado pela loja: {list_price}', "{affiliate_link}"],
    )
    text = render_message(DATA, tpl).text
    assert 'Preço "de" anunciado pela loja: R$ 5.999,00' in text
    assert "R$ 5.999,00" not in render_message(DATA, WA).text


def test_footer_always_present_even_if_template_omits():
    tpl = TemplateConfig(format="plain", lines=["{affiliate_link}"])
    text = render_message(DATA, tpl).text
    assert text.splitlines()[-2:] == list(FOOTER_LINES)
    assert "Link de afiliado" in text


def test_unknown_conditions_ignored():
    data = replace(DATA, conditions=("app_only", "foo", "new_users"))
    assert "Condições: só no app, só para novos usuários" in render_message(data, WA).text


def test_whatsapp_preserves_coupon_punctuation():
    msg = render_message(replace(DATA, coupon_code="TECH_10"), WA)
    assert "Cupom: `TECH_10`" in msg.text
