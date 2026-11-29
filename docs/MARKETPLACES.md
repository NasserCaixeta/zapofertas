# Conectores de afiliados e validação inicial

O MVP usa Shopee e AliExpress como conectores reais. As flags vêm desativadas.
Amazon e Mercado Livre usam apenas mocks fora de produção. O Redis limita
requisições e aplica o circuit breaker do cliente HTTP existente.

| Provedor | Variáveis da operação real | Operações |
|---|---|---|
| Shopee | `SHOPEE_ENABLED`, `SHOPEE_APP_ID`, `SHOPEE_APP_SECRET` | `productOfferV2` para busca e consulta por item. `generateShortLink` envia os sub-IDs do canal, campanha e oferta. |
| AliExpress | `ALIEXPRESS_ENABLED`, `ALIEXPRESS_APP_KEY`, `ALIEXPRESS_APP_SECRET`, `ALIEXPRESS_TRACKING_ID` | `aliexpress.affiliate.hotproduct.query`, `productdetail.get` e `link.generate`. O Tracking ID é configurado no programa e compartilhado pelos links deste ambiente. |

As duas integrações usam uma página de até 50 resultados por categoria e o
primeiro termo não vazio em `config.keywords`. A Shopee assina o corpo GraphQL
com SHA-256. O AliExpress envia os parâmetros assinados com HMAC-SHA256 ao
gateway `/sync`, pedindo preços em BRL para o Brasil. Métodos e envelopes foram
comparados com referências oficiais, com testes locais sintéticos. A aceitação
de credenciais e a forma exata do payload para a conta brasileira dependem da
primeira consulta autenticada. [Explorer Shopee Brasil](https://open-api.affiliate.shopee.com.br/explorer/v2)
· [Explorer Shopee Indonésia](https://open-api.affiliate.shopee.co.id/explorer/v2)
· [AliExpress, ofertas](https://open.alitrip.com/doc2/apiDetail.htm?apiId=45794)
· [AliExpress, detalhes](https://open.alitrip.com/docs/api.htm?apiId=48595)
· [AliExpress, links](https://open.alitrip.com/doc2/apiDetail.htm?apiId=45804)
· [AliExpress, assinatura](https://open.alitrip.com/docs/doc.htm?articleId=120693&docType=1&treeId=727)

O parser conserva o preço como decimal. A Shopee registra o menor preço
exibido para a oferta. O AliExpress exige preço com moeda BRL explícita e
trata as ofertas como internacionais na fase de calibração. A resposta de
afiliados não confirma disponibilidade por variação, frete ao CEP nem valor
exato do checkout. Ambos registram `available=false` enquanto a disponibilidade
não puder ser confirmada. Preço, frete, tributos e estoque são critérios
pendentes para publicar automaticamente dados desses conectores.

## Primeiro uso com credenciais

1. Configure as credenciais no `.env` local. Habilite só o marketplace que
   será verificado. Mantenha `DRY_RUN=true` e a publicação real desligada.
2. Com Redis no ar, faça uma consulta pequena. O CLI exibe contagens, moeda e
   confirmação de estoque, sem persistir ofertas ou gerar links.

   ```bash
   uv run python -m app.connectors.validate shopee placas-de-video
   uv run python -m app.connectors.validate aliexpress placas-de-video --item ID
   ```

3. Confirme a semântica de preço por variação, moeda, disponibilidade, frete e
   tributos em itens reais e compare com o checkout brasileiro. Se necessário,
   registre uma amostra anonimizada como fixture de contrato, retirando
   credenciais, assinaturas e identificadores privados.
4. Para persistir coletas reais no shadow, use um banco separado da
   demonstração. O schema mantém a origem do anúncio imutável por marketplace
   e ID externo.
5. Antes do envio real, confira no painel do programa os canais permitidos,
   as regras de automação, a divulgação de comissão, a validade do link, o uso
   de imagens e as condições para armazenar o histórico de preços.
