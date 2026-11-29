# Fase 9 · operação em shadow e calibração

O shadow usa credenciais reais para formar histórico, avaliar ofertas e medir a coleta
sem enfileirar ou despachar publicações de ofertas. A decisão de ativar depende da
revisão dos números e de uma amostra de ofertas com o responsável pela operação.

## Iniciar a coleta

1. Em um ambiente separado para a validação, configure o Postgres, o Redis e as
   credenciais dos marketplaces que serão avaliados. Siga o roteiro de verificação
   das APIs em [MARKETPLACES.md](MARKETPLACES.md).
2. Configure `SHADOW_MODE=true`, `DRY_RUN=true` e `MOCK_CONNECTORS=false`.
   Habilite apenas as flags dos conectores que serão acompanhados e registre a data
   de início em UTC para delimitar a primeira janela do relatório.
3. Aplique as migrations e o seed do catálogo. Execute uma descoberta via CLI
   e confirme a coleta real antes de deixar o worker e o beat rodarem por uma a
   duas semanas. A curadoria exige pelo menos sete dias de histórico para aprovar,
   por isso é esperado que a primeira semana tenha poucas aprovações em um banco novo.

## Comparar janelas completas

```bash
uv run python -m app.shadow.report --days 7
uv run python -m app.shadow.report --days 7 --compare
uv run python -m app.shadow.report --days 7 --until 2026-12-15 --marketplace shopee
```

O relatório usa dias UTC completos e exclui a data final. Por padrão, termina no
início do dia UTC atual. `--compare` acrescenta a janela anterior do mesmo tamanho.
Escolha uma data final que encaixe as janelas no período efetivamente observado.

- **Coletas reais.** Verifique a cobertura de dias por marketplace, as coletas
  parciais ou falhas, o volume de itens e os erros. Lacunas podem explicar mudanças
  na taxa de aprovação. Investigue a causa antes de ajustar limiares.
- **Decisões reais por versão.** Verifique o volume aprovado, em revisão e
  rejeitado. A taxa considera somente decisões classificadas. Ofertas legadas
  expiradas sem a decisão no breakdown aparecem como desconhecidas.
- **Motivos.** Investigue os motivos frequentes por marketplace e versão.
  Histórico insuficiente pede mais tempo de coleta. Preço, frete e categoria
  inconsistentes pedem correção do dado ou do conector.

O relatório conta snapshots avaliados. O mesmo anúncio pode entrar várias vezes, e o
breakdown guarda a última avaliação de cada snapshot. A origem mock, que inclui
histórico sintético, fica fora dos totais.

## Revisar e calibrar

1. Faça uma amostra manual de aprovações e revisões, incluindo marketplaces
   e categorias representativos. Confira o anúncio, a variante, o vendedor, a
   disponibilidade, o preço final, o frete e as condições do cupom no destino.
   Registre o identificador do deal, divergências e a versão do scoring.
2. Compare ofertas de mesma versão entre janelas para avaliar a estabilidade.
   Se houver ajuste justificado, altere `config/scoring.yaml`, incremente
   `version` e reexecute os testes de curadoria. Observe a nova versão em outra
   janela completa e compare com a anterior, considerando mudanças no catálogo e
   na cobertura.
3. Revise os termos aplicáveis aos marketplaces e os resultados dos envios em
   destinos privados cadastrados. Apresente o relatório e a amostra ao responsável
   pela operação antes da decisão de ativar. Só após a decisão, configure
   `SHADOW_MODE=false`, `DRY_RUN=false` e `LIVE_TEST_ONLY=false` para os canais
   de produção autorizados. O relatório apenas consulta o banco.

Para examinar a amostra aprovada mais recente de uma versão, use uma sessão SQL
de leitura com as tabelas migradas. Substitua o valor da versão pelo exibido no
relatório.

```sql
SELECT DISTINCT ON (m.code, l.id)
       d.id, m.code, c.slug, d.evaluated_at, d.score, d.confidence,
       p.final_price, p.shipping_cost, p.coupon_code, l.canonical_url
FROM deal d
JOIN deal_score ds ON ds.deal_id = d.id
JOIN price_snapshot p ON p.id = d.snapshot_id
JOIN listing l ON l.id = d.listing_id
JOIN marketplace m ON m.id = l.marketplace_id
LEFT JOIN category c ON c.id = l.category_id
WHERE d.data_origin = 'real'
  AND ds.components ->> 'decision' = 'approved'
  AND d.scoring_version = '2026-11-28.3'
  AND d.evaluated_at >= now() - interval '7 days'
ORDER BY m.code, l.id, d.evaluated_at DESC, d.id DESC;
```

Em caso de divergência após uma futura ativação, ligue o kill switch, volte ao
shadow e consulte a outbox. Confira no canal os envios com estado `unknown`.
