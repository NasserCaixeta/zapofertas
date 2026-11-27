# Investigação técnica — ZapOfertas

> Pesquisa realizada em **2026-11-27**. Legenda de confiabilidade:
> - ✅ **Verificado** — fonte oficial consultada.
> - 🟡 **Indício** — fontes de terceiros (SDKs, blogs, vendors) consistentes entre si, sem doc oficial lida.
> - ❓ **Hipótese** — depende de validação prática com credenciais ou leitura dos termos dentro do painel.
>
> Nada aqui deve ser tratado como contrato de API até ser validado com credenciais reais.

---

## 1. Amazon (Associados Brasil)

| Item | Status | Achado |
|---|---|---|
| API oficial | ✅ | **PA-API 5.0 foi descontinuada** e substituída pela **Creators API** (REST, OAuth 2.0, credenciais emitidas no Associates Central). A doc da PA-API cita 15/05/2026 como data de desativação; fontes divergem (30/04 vs 15/05). Em nov/2026, **PA-API não deve ser usada**. |
| Elegibilidade | ✅ | Doc da Creators API: conta de Associado aceita **+ ≥10 vendas qualificadas nos últimos 30 dias**. Perde acesso após 30 dias consecutivos sem vendas; volta ~2 dias após novas vendas enviadas. |
| Consequência | — | **Problema do ovo e da galinha**: sem vendas não há API; sem API não há automação. Conta nova começa obrigatoriamente com links manuais. A regra de "3 vendas em 180 dias" que circula em blogs é de outra coisa (aprovação da conta), não da API. |
| Link de afiliado | 🟡 | Parâmetro `tag=<seu-tag>-20` na URL canônica do produto (`/dp/<ASIN>`) é o formato clássico gerado pelo SiteStripe. ❓ Validar se a política BR permite construí-lo programaticamente sem a API (hipótese: sim, é o mesmo link do SiteStripe). |
| Preços sem API | ❓ | A licença da PA-API historicamente exigia que preços exibidos viessem da API e fossem atualizados em ≤24h. Assumir o mesmo para Creators API até ler os termos. **Exibir preço da Amazon obtido por scraping é proibido** — não faremos. |
| Canais | 🟡/❓ | Blogs BR dizem que WhatsApp/Telegram são aceitos **se declarados** no cadastro; um artigo do México diz o oposto para aquele marketplace. **Precisa ler os Termos do Programa BR no painel.** |
| Libs | ✅ | Oficial: `amazon-creatorsapi-python-sdk` (PyPI). Comunidade: `python-amazon-paapi` 6.x (sergioteula) já tem módulo `amazon_creatorsapi`, com cliente async. |

**Viabilidade:** baixa no início, alta depois de atingir 10 vendas/30 dias. Amazon entra como **conector "link-only" manual/semiautomático** até a API liberar.

---

## 2. Mercado Livre

| Item | Status | Achado |
|---|---|---|
| API de afiliados | ✅ (ausência) | Não há endpoint documentado para gerar link de afiliado. Geração oficial: **Central de Afiliados → Compartilhar** ou **Ferramentas → Gerador de link** (manual). Links resultantes: `mercadolivre.com/sec/...` ou `mercadolivre.com.br/social/...` (🟡). |
| Páginas sem link | 🟡 | Não é possível gerar link para home, ofertas do dia, buscas e categorias — só produto. |
| API de catálogo | ✅/🟡 | A doc oficial ainda lista `/sites/MLB/search`, mas há relatos de que a busca pública foi fechada; 403 pode vir de escopo/token. Para itens individuais, exige app (`client_id`/`secret`) + OAuth. ❓ Validar com app real se `/items/{id}` e `/products/{id}` retornam preço com token de app. |
| Canais | 🟡 | WhatsApp citado como canal permitido (grupos, listas). Proibido: anunciar link de afiliado em buscadores. Automação de envio: **sem confirmação nos termos**. |
| Scraping de páginas ML | — | Não recomendado (ToS + anti-bot). Fora do escopo. |

**Viabilidade:** descoberta e validação de preço parcialmente viáveis via API oficial (a validar); **geração de link de afiliado não é automatizável oficialmente**. É o principal bloqueio técnico do projeto.

---

## 3. Shopee (Afiliados Brasil)

| Item | Status | Achado |
|---|---|---|
| API oficial | 🟡 (forte) | **Shopee Affiliate Open API**, GraphQL em `https://open-api.affiliate.shopee.com.br/graphql`. Auth por App ID + App Secret com assinatura SHA256 (timestamp + payload). |
| Acesso | 🟡 | Solicitação no painel `affiliate.shopee.com.br` → aprovação manual (relatos: 5–15 dias). |
| Operações | 🟡 | `productOfferV2` (busca/listagem de ofertas com `offerLink` já rastreado, comissão, preço, vendas, avaliação), `shopOfferV2`, `generateShortLink` (com `subIds` para rastrear canal/campanha), `conversionReport` (conciliação). |
| Rate limit | 🟡 | Erro `10030` = rate limit; valor numérico não publicado. Implementar backoff + limitador conservador. |
| Canais | 🟡 | Programa foi lançado no BR citando divulgação via WhatsApp. ❓ Ler termos sobre automação. |
| Libs | 🟡 | Wrappers pequenos e pouco mantidos (ex.: `gregojoao/shopee-affiliate`). **Recomendação: cliente próprio com HTTPX** — é uma única rota GraphQL com assinatura simples. |

**Viabilidade:** **alta** — a melhor integração do conjunto (descoberta + link + subIds + conciliação no mesmo canal oficial).

---

## 4. AliExpress (Portals / Open Platform)

| Item | Status | Achado |
|---|---|---|
| API oficial | 🟡 (forte) | Família `aliexpress.affiliate.*` no gateway `api-sg.aliexpress.com` (protocolo estilo TOP: `app_key`, `sign_method`, `timestamp`, `sign`). |
| Métodos | 🟡 | `aliexpress.affiliate.product.query` (busca), `aliexpress.affiliate.hotproduct.query` (produtos em alta), `aliexpress.affiliate.featuredpromo.get` / `.products.get` (campanhas), `aliexpress.affiliate.productdetail.get`, `aliexpress.affiliate.link.generate` (link com `tracking_id`), `aliexpress.affiliate.order.list` (conciliação). |
| Acesso | 🟡 | App Key/Secret após aprovação no Open Platform + **tracking ID** criado no Portals (são coisas distintas; ambos necessários). Uma fonte cita limite de 5000 req (unidade a confirmar). |
| Assinatura | ❓ | MD5 ou HMAC-SHA256 variam por versão — validar com credencial. |
| Libs | 🟡 | `python-aliexpress-api` (sergioteula) — mesmo autor do wrapper Amazon; avaliar se ainda mantido. Alternativa: cliente próprio. |
| Impostos | ✅ (imprensa) | Desde **13/05/2026** (MP 1.357/2026, convertida em lei em set/2026): **II = 0% até US$ 50** em plataformas do Remessa Conforme; **ICMS 17–20%** continua. Acima de US$ 50: II 60% com dedução fixa (fontes divergem: US$ 20 vs 30). CBS sobre importações prevista para 2027. |

**Viabilidade:** **alta** para descoberta e link. Atenção ao cálculo de **preço final** (ICMS, frete, se o preço exibido já inclui tributos — ❓ validar no payload).

---

## 5. Agregadores de promoções

| Fonte | robots.txt (genérico) | Termos | RSS | Veredito |
|---|---|---|---|---|
| **Promobit** | Permite, com disallows (`/api/*`, `/buscar*`) | **Proíbe explicitamente** "crawlers, bots, mecanismos para obtenção... de conteúdo" (cl. 2.3) e cópia sem autorização (cl. 2.2) | não encontrado | ❌ **Excluir.** |
| **Pelando** | `Allow: /` (bloqueia bots SEO específicos) | Não cita scraping; proíbe "uso não autorizado de qualquer conteúdo" (cl. 9) | não encontrado | ⚠️ Zona cinzenta. Só como **sinal** (extrair URL do marketplace), sem reutilizar texto — e só com sua aprovação explícita. |
| **Gatry** | Permite, bloqueia `/busca`, `/*?` | não lido | não verificado | ⚠️ Avaliar termos antes. |
| **HardMob** | Allow + Content-Signal `use=reference`, reserva de direitos (Dir. UE 2019/790) | não lido | RSS respondeu **403** | ❌ Excluir no MVP. |
| **Adrenaline** | `Allow: /`, sitemaps de notícias | não lido | não verificado | Site de notícias, baixo valor como fonte de ofertas. |

**Conclusão:** agregadores são juridicamente frágeis e operacionalmente instáveis. A própria Shopee/AliExpress já expõem "hot products" e campanhas via API — **sinal de descoberta oficial e gratuito**. Recomendo agregadores **fora do MVP**; o design mantém uma interface `DiscoverySource` para encaixá-los depois, um a um, com aprovação de termos.

---

## 6. WhatsApp

| Opção | Grupos? | Oficial? | Custo | Risco | Notas |
|---|---|---|---|---|---|
| **Cloud API (Meta) — Groups API** | ✅ mas **máx. 8 participantes** por grupo | ✅ | por mensagem | baixo | ✅ Doc oficial (atualizada jun/2026). Exige Official Business Account. **Inviável para grupos de ofertas.** Channels/Communities **não têm API de publicação**. |
| **WAHA** (devlike.pro) | ✅ | ❌ (WhatsApp Web) | **grátis** — desde 2026.6.1 todos os recursos do antigo Plus estão no Core (Apache-2.0) | ban | Engines: WEBJS (browser), NOWEB (Baileys-like), **GOWS** (Go, sem browser, sucessor do NOWEB). Uma imagem Docker, REST + webhooks. |
| **Evolution API** | ✅ | ❌ (Baileys) | grátis | ban + **licença** | Apache-2.0 **com condições adicionais** (preservar logo, notificar uso). **v2.4.0 (mai/2026): toda instância precisa ser ativada no servidor de licenças da Evolution Foundation; sem ativação, 503.** Dependência externa nova e ponto único de falha. |
| **Baileys** direto | ✅ | ❌ | grátis | ban | Lib Node.js; exigiria um sidecar Node próprio. Mais manutenção para nós. |
| BSPs comerciais (Z-API, etc.) | ✅ | ❌ (mesma base não oficial) | R$ 100+/mês | ban | Paga-se pela hospedagem, o risco de ToS é o mesmo. |

**Riscos comuns às não oficiais:** violam os Termos do WhatsApp; relatos (vendors, não independentes) de banimento em semanas quando há envio em volume. Mitigações: número dedicado (chip próprio, não o pessoal), aquecimento, cadência humana, só grupos próprios onde o número é admin, nada de DMs não solicitadas, volume baixo.

**Telegram** (Bot API) é oficial, gratuito, suporta canais ilimitados e não tem risco de ban por automação. Recomendo como **canal paralelo desde o MVP**, usando a mesma abstração `Publisher`.

---

## 7. Projetos open source avaliados

| Projeto | Uso | Avaliação |
|---|---|---|
| `amazon-creatorsapi-python-sdk` (oficial) | Conector Amazon | Usar quando a API liberar. |
| `python-amazon-paapi` 6.x | Alternativa ao SDK oficial | Mantido, MIT, async. Boa opção. |
| `python-aliexpress-api` | Conector AliExpress | Avaliar manutenção antes; cliente próprio é ~150 linhas. |
| Wrappers Shopee (`gregojoao/shopee-affiliate`, `snja/shopee-affiliate-openapi`) | Referência de assinatura | Pequenos/pouco mantidos → só referência. |
| WAHA | Gateway WhatsApp | Recomendado (ver §6). |
| Bots de ofertas prontos (DivulgaNinja e similares) | — | SaaS fechados; nada reaproveitável. |

---

## 8. Legal / compliance (Brasil)

- **CONAR / CDC:** identificação publicitária clara ("Publicidade", "link de afiliado") — já previsto no template.
- **LGPD:** grupos expõem telefones de membros; não coletar/armazenar dados de membros além do necessário (IDs de grupo apenas).
- **Preço anunciado:** CDC exige informação correta; mensagens só com preço validado na fonte oficial e com horário da verificação.

---

## Fontes

- Amazon: [PA-API v5 deprecation](https://affiliate-program.amazon.com/creatorsapi/docs/en-us/paapiv5-deprecation) · [PA-API docs](https://webservices.amazon.com/paapi5/documentation/) · [Creators API](https://affiliate-program.amazon.com/creatorsapi/docs/) · [Register for Creators API](https://affiliate-program.amazon.com/creatorsapi/docs/en-us/onboarding/register-for-creators-api) · [API rates](https://affiliate-program.amazon.com/creatorsapi/docs/en-us/concepts/api-rates) · [Using SDK](https://affiliate-program.amazon.com/creatorsapi/docs/en-us/get-started/using-sdk) · [dev.to: PA-API shutdown](https://dev.to/th3nate/amazon-pa-api-v5-is-shutting-down-april-30-2026-here-is-what-changes-at-the-auth-layer-22ek) · [python-amazon-paapi](https://python-amazon-paapi.readthedocs.io/) · [amazon-creatorsapi-python-sdk](https://pypi.org/project/amazon-creatorsapi-python-sdk) · [AffiliateX (3 vendas/180d)](https://affiliatexblocks.com/docs/amazon-creators-api/) · [DivulgaNinja Amazon WhatsApp](https://www.divulganinja.com.br/blog/programa-associados-amazon-guia-afiliados-whatsapp-telegram/) · [marketing4ecommerce MX](https://marketing4ecommerce.mx/preguntas-frecuentes-sobre-el-programa-de-amazon-afiliados/)
- Mercado Livre: [Gerar link (oficial)](https://www.mercadolivre.com.br/l/afiliados-gerar-link) · [Programa de afiliados](https://mercadolivre.com.br/l/afiliados-home) · [Items & Searches](https://developers.mercadolivre.com.br/en_us/items-and-searches) · [Erro 403](https://developers.mercadolivre.com.br/pt-br/erro-403) · [mercadolibre-mcp README](https://cdn.jsdelivr.net/gh/lumile/mercadolibre-mcp@main/README.md) · [DivulgaNinja passo a passo](https://www.divulganinja.com.br/blog/como-criar-link-afiliado-mercado-livre) · [Tactus](https://tactus.com.br/como-vender-como-afiliado-no-mercado-livre/amp/)
- Shopee: [shopee-affiliate (gregojoao)](https://github.com/gregojoao/shopee-affiliate) · [shopee-affiliate-openapi](https://github.com/snja/shopee-affiliate-openapi) · [Apify Shopee Affiliate](https://apify.com/viralanalyzer/shopee-affiliate-products) · [Tecnoblog lançamento BR](https://tecnoblog.net/477797/exclusivo-shopee-lanca-programa-de-afiliados-no-brasil-com-comissoes-de-ate-14/)
- AliExpress: [opentaobao aecreatives (Go)](https://beta.pkg.go.dev/github.com/bububa/opentaobao@v1.2.1/api/aecreatives) · [Zuplo guide](https://zuplo.com/blog/2024/10/02/aliexpress-api-guide) · [Rapidevelopers](https://www.rapidevelopers.com/md/bubble-integrations/aliexpress-api) · [Jentic](https://www.jentic.com/apis/aliexpress) · [Elfsight](https://elfsight.com/blog/how-to-get-and-use-aliexpress-api-key)
- Impostos: [Câmara: fim da taxa é lei](https://camara.leg.br/noticias/1304183-fim-da-taxa-das-blusinhas-para-compras-ate-us-50-agora-e-lei) · [InfoMoney](https://www.infomoney.com.br/minhas-financas/fim-da-taxa-das-blusinhas-veja-o-que-muda-nas-compras-internacionais/) · [Forbes](https://forbes.com.br/geral/2026/09/taxa-das-blusinhas-veja-como-ficam-as-compras-internacionais/)
- Agregadores (lidos diretamente em 2026-11-27): pelando.com.br/robots.txt · pelando.com.br/sobre/termos-de-uso · promobit.com.br/robots.txt · promobit.com.br/institucional/termos/ · gatry.com/robots.txt · hardmob.com.br/robots.txt · adrenaline.com.br/robots.txt
- WhatsApp: [Meta Groups API](https://developers.facebook.com/documentation/business-messaging/whatsapp/groups/) · [Thread: 8 participantes](https://developers.facebook.com/community/threads/1084199161066371/) · [WAHA engines](https://waha.devlike.pro/docs/how-to/engines) · [WAHA Plus → Core](https://waha.devlike.pro/docs/how-to/waha-plus) · [WAHA Community blog](https://waha.devlike.pro/blog/waha-community) · [Evolution API README](https://raw.githubusercontent.com/evolution-foundation/evolution-api/main/README.md) · [Evolution 2.4.0 release](https://newreleases.io/project/github/evolution-foundation/evolution-api/release/2.4.0-rc1) · [pistack comparativo](https://www.pistack.xyz/posts/2026-10-28-self-hosted-whatsapp-api-waha-evolution-wppconnect/) · [Hora de Codar](https://horadecodar.com.br/evolution-api-vs-baileys-vs-venom/)
