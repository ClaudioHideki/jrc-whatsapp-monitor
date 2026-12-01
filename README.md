# JRC Monitor WhatsApp v2

Versão atualizada do monitor local.

## O que mudou no dashboard

- continua atualizando automaticamente a cada 60 segundos;
- continua usando somente GET nas Evolution APIs;
- separa visualmente cada fonte/API;
- agrupa as instâncias por cliente dentro de cada API;
- cada cliente pode ser expandido/recolhido;
- junta Caixa / Instância;
- junta Número / Perfil WhatsApp;
- junta Status / Código;
- mantém Última desconexão;
- adiciona uma legenda completa para 🟢 🟡 🔴 ⚫ ⚪;
- explica que um código 401 pode ser apenas histórico;
- mantém pesquisa e filtros.

## Rodar no Windows

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Preencha o `.env` com login, senha, SECRET_KEY e as chaves das APIs ativas.

Depois:

```powershell
.\.venv\Scripts\python.exe app.py
```

Abra:

```text
http://127.0.0.1:5000
```

## Segurança

A aplicação consulta as Evolution usando exclusivamente:

```text
GET /instance/fetchInstances
```

As chaves ficam apenas no backend e não são enviadas ao navegador.


## v3 visual
- identidade azul institucional JRC
- cabeçalho azul-marinho
- fundo azul-claro no tema claro
- tema escuro azul profundo
- seletor Claro/Escuro com preferência salva no navegador
- colunas padronizadas entre todos os clientes
- seta para expandir/recolher
- imagem institucional na tela de login
- lógica de consulta GET preservada


## Ajustes v4 sobre a base
- KPIs clicáveis com filtro por status.
- Removida a seção visual "Fontes Evolution" do corpo da página.
- Clientes recolhidos por padrão.
- Bolinhas de status por cliente são clicáveis.
- Clicar em uma bolinha abre o cliente e mostra apenas aquele status.
- Clicar novamente na mesma bolinha remove o filtro local.
- Legenda movida para o final e recolhível.
- Atualização automática de 60 segundos preservada.
- Consultas Evolution continuam somente GET.

## Pausar o monitoramento de um WhatsApp

Expanda o cliente e clique em **Pausar monitoramento** na instância desejada.
A pausa vale para todo o painel e retira a instância dos totais e do modo TV.
Use **Monitoramento pausado → Reativar** para voltar a acompanhá-la. O monitor
continua consultando a lista da API Evolution e a conexão de WhatsApp segue ativa
ou desconectada conforme o estado na origem.

As pausas são gravadas no SQLite de `PABX_CONFIG_DB`, ou em
`.pabx/config.sqlite3` por padrão. No Docker Compose, mantenha o diretório
desse arquivo em um volume persistente para conservar as escolhas quando
trocar a imagem. Se o volume do PABX já está montado, as pausas usam o mesmo banco.

## Monitoramento PABX

A aba **Monitoramento PABX** usa o mesmo login do painel WhatsApp. A conta
configurada em `LOGIN_USER` é a administradora desta instalação. A tela
**Configuração** abre para essa conta e permite testar, salvar, ativar e desativar
a integração. A versão atual monitora um PABX por instalação. O banco associa a
configuração criptografada a um ID, e cada coletor mantém seu próprio token,
estado operacional e cache CDR. Uma futura instalação multiempresa precisará
associar usuários aos IDs e iniciar um coletor por perfil autorizado.

### Configurar e executar

1. Instale as dependências e copie `.env.example` conforme a seção para Windows.
   Defina uma senha do monitor exclusiva e uma `SECRET_KEY` aleatória com pelo
   menos 32 caracteres. Mantenha esses valores no ambiente ou no `.env` local.
   O login do painel fica indisponível enquanto a senha ou a chave de sessão
   estiver ausente ou com um dos valores iniciais do projeto.
2. Gere uma chave separada para criptografar a configuração.

   ```powershell
   .\.venv\Scripts\python.exe -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
   ```

   Guarde a saída em `PABX_CONFIG_KEY` no servidor. Preserve a chave entre
   reinícios e armazene-a separadamente do backup do SQLite. Para Docker, monte
   um volume persistente e aponte `PABX_CONFIG_DB` para um arquivo nele.
3. Rode `app.py` ou o contêiner do projeto. A configuração `gunicorn.conf.py`
   exige um worker com quatro threads e sem preload. Cada banco permite um
   único processo coletor, inclusive durante a troca de workers. Em produção,
   sirva o monitor atrás de HTTPS e defina
   `SESSION_COOKIE_SECURE=1`. A coleta reinicia com o servidor em execução
   quando a configuração persistida está ativa. Configure 15 segundos para a
   cadência homologada. A pausa começa depois de cada ciclo. Um ciclo faz
   quatro GETs quando as duas listagens cabem em uma página cada. O histórico,
   a exportação e as gravações são consultados sob demanda.
4. Em **Monitoramento PABX → Configuração**, informe a empresa, a origem HTTPS
   do PABX, login de leitura, senha, intervalo e `accountcode`. Para uma CA
   privada, monte o arquivo PEM e informe o caminho em `PABX_CA_BUNDLE`. O
   navegador envia as credenciais ao servidor do monitor no cadastro. O
   SQLite guarda a configuração com criptografia autenticada Fernet, e o
   servidor não preenche novamente login ou senha no formulário.
5. Use **Testar conexão** para validar o login e uma consulta ao painel de
   ramais. Confirme com o fornecedor o escopo das quatro rotas operacionais,
   marque a confirmação e **Ativar monitoramento**, depois salve. O token
   fica em memória, é reaproveitado entre rotas e renovado por novo login
   conforme a validade informada ou após um 401. Um 403 sinaliza falta de
   permissão. A coleta usa o timeout configurável `PABX_TIMEOUT_SECONDS`.
6. Para habilitar o histórico, confirme separadamente a segregação de
   `relatorio-cdr/search` pelo fornecedor e informe o `cliente_id` autorizado.
   O CDR usa o contrato observado no notebook, com filtros de período no JSON
   e a página na URL da consulta. A aplicação valida o `cliente_id` de cada
   linha e rejeita a resposta se houver registro de outro cliente ou sem ID.

A tela de operação informa o horário da última coleta e mantém a última
leitura durante uma falha de comunicação. Se houver rejeição de credenciais,
permissão ou escopo, os dados operacionais são retirados da tela e o horário
da última coleta permanece visível. O estado de um ramal e a pausa do agente
em uma fila são exibidos em colunas distintas.

O CDR apresenta uma linha por registro, inclusive quando o `uniqueid` se
repete. Gráficos, filtros e exportação CSV usam essa unidade de contagem.
Origem e destino são mascarados. As gravações elegíveis da mesma origem
podem ser ouvidas ou baixadas. **Somente com gravação** filtra os registros já
consultados e se aplica ao CSV. O áudio é solicitado por GET somente ao clicar
em **Ouvir gravação** ou **Baixar gravação**. O servidor converte WAV para MP3
em trânsito, inclusive para WAV com áudio GSM. A URL original
fica no servidor. A homologação precisa
confirmar a consolidação de chamadas, a semântica das durações, o fuso do
relatório e a validade e renovação do token. A consulta aceita períodos
de até 31 dias e até 100 páginas. Se o limite for excedido, reduza o período.

**Baixar gravações (ZIP)** inclui os áudios elegíveis dos resultados filtrados
em todas as páginas. O botão solicita os arquivos por GET somente no clique, e
o servidor envia o ZIP em fluxo contínuo. Referências iguais entram uma única
vez. Cada ZIP aceita até 1.000 referências e 256 MiB de áudio, mais os
cabeçalhos do arquivo. O servidor aceita um ZIP por vez e até dois fluxos
de áudio simultâneos, contando o ZIP. Se uma gravação falhar ou o limite for
atingido, `resultado.txt` identifica arquivos omitidos ou incompletos.
Os nomes usam a data e a hora do CDR e o ramal identificado no cadastro da
conta, como `gravacao-2026-11-05_09-00-00_ramal-101.mp3`. Quando o ramal
não pode ser identificado, o nome termina em `ramal-nao-identificado`.

### Coleta local de ramais e filas via HTTP

Na execução restrita ao computador local, `PABX_LOCAL_HTTP_ORIGIN` pode
autorizar uma única origem HTTP exata, formada pelo esquema, endereço e porta
do PABX. Use esse ajuste somente quando o tráfego sem criptografia até o PABX
for aceito para o ambiente. O formulário aceita essa origem em uma sessão
local. O servidor de desenvolvimento escuta em loopback com essa opção ativa.
O Gunicorn ignora essa variável. Guarde a origem na configuração persistente
do servidor local para retomar a coleta após reiniciar.

Nesse modo, a coleta automática usa POST para obter ou renovar o token e
GET para as listas e os dashboards de ramais e filas.
O dashboard informa o total de chamadas ativas e identifica os ramais em
ligação pelo campo `extensionsInCall` da resposta do escopo autorizado.
Com o cliente CDR confirmado, **Consultar** e **Exportar CSV** usam o POST
de pesquisa do CDR. O servidor valida o `cliente_id` em todas as páginas.

### Origem HTTP fixa no Dokploy

Por padrão, o Dokploy usa HTTPS para o PABX. Para autorizar uma única origem
HTTP no Dokploy, configure estas variáveis no ambiente do serviço:

```env
PABX_DOKPLOY_HTTP_ORIGIN=http://pabx.example.invalid:8080
PABX_DOKPLOY_ACCOUNTCODE=conta-autorizada
PABX_DOKPLOY_CDR_CUSTOMER=cliente-autorizado
```

A última variável é opcional e só deve ser preenchida com o ID confirmado
no CDR. O formulário mostra os dados fixos da JRC, incluindo o intervalo de
15 segundos, e permite digitar o login e a senha. As confirmações dos escopos
e a ativação continuam sob controle do administrador. Uma configuração já
salva que divergir da origem ou do escopo fixo precisa ser recadastrada.

Nesse modo, o painel pode continuar em HTTPS. O tráfego do servidor do monitor
até a origem HTTP, incluindo as credenciais e o token, segue sem criptografia.

### Testes locais

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Os testes usam respostas sanitizadas e exercitam as rotas Flask, a coleta
automática, os controles de acesso, o CDR e o monitor de WhatsApp.

### Visão geral do PABX

A visão geral em `/monitoramento-pabx` usa a sessão do monitor e o mesmo
snapshot autenticado de `GET /api/pabx/status` que as abas Equipe e Filas.
A pesquisa por pessoa ou ramal e o filtro de fila trabalham sobre os
ramais da coleta. O seletor de empresa identifica a configuração única da
instalação. A integração não retorna equipes nem permite alternar empresas.

Em ligação, Disponíveis, Tocando e Desconectados usam os indicadores de
ramais do snapshot. Desconectados corresponde ao registro explicitamente
negativo. Quando a coleta não é válida, a visão geral suprime os valores
operacionais e mostra a falha separadamente. O cabeçalho mantém a data da
última coleta válida.

O painel de filas usa membros, pausa, situação e presença no painel
operacional. A integração atual não fornece espera, maior espera,
alertas de espera, duração do estado ou chamada atual de cada ramal.

Quando o CDR está habilitado, o rodapé consulta o dia de Brasília no
`POST /api/pabx/cdr`. Recebidas e Atendidas contam registros de entrada
reconhecidos. A série horária usa o horário registrado pelo PABX.
O relatório usa os registros retornados, com a mesma política de
identificadores repetidos do histórico. Abandono e espera média ficam
indisponíveis. O rodapé consulta ao abrir a visão geral e pode ser
atualizado pelo botão. A atualização automática dos ramais continua
com o intervalo já configurado no monitor.

### Visão geral no Modo TV

O botão **Modo TV** abre `/tv/pabx?visao=geral` pela autenticação
existente. Site e TV compartilham o template e o polling da visão geral.
As telas de TV anteriores e o fallback para navegadores antigos continuam
disponíveis. A Visão geral da TV abre no filtro Ativos, ordenando ramais
em ligação, tocando, disponíveis, ocupados e registrados (estado de chamada
não confirmado). Todos os ramais desse recorte e todas as filas selecionadas
são renderizados sem rotação; Todos inclui desconectados e estados indefinidos.
Os nomes das filas têm os sufixos de telefones abreviados na TV, com o nome
completo acessível no título. Em telas menores ou listas muito grandes pode
ser necessário rolar verticalmente; nenhum item é suprimido para caber na tela.
Nenhum dado de cliente ou número de CDR é renderizado no painel. O resultado exibe
somente os totais de registros e a série.

Fila delimita os indicadores e as tabelas operacionais. Busca textual
restringe somente a tabela de ramais. Como o CDR atual é geral, o rodapé
omite os resultados quando uma fila está selecionada.

#### Publicação autorizada e rollback

O workflow `build-ghcr.yml` recebe o SHA completo da branch em
`source_sha`. Para uma futura publicação autorizada, valide primeiro
com `publish=false` e, após o sucesso, execute com `publish=true`.
O workflow informa a tag por número de execução e verifica o digest
publicado. Em um rollback, use a tag ou o digest da imagem anterior
confirmada e preserve o mesmo volume SQLite e a chave do monitor.

Na Visão geral, o seletor de filas oferece caixas de seleção. Quando há
mais de uma fila selecionada, a equipe é a união dos ramais pertencentes
a essas filas e um ramal presente em várias aparece uma única vez.
A seleção acompanha o link entre site e TV. Uma fila indisponível no
snapshot invalida os totais no recorte até ser removida da seleção.
O nome da empresa exibido junto ao ramal vem da configuração atual do
monitor. Os vínculos de equipe do CRM não fazem parte desse snapshot.

### Atualização candidata TV / CDR 2026-12-01

- TV: sem rodízio na visão geral, cache de ativos versionado, identificação visual `20261201-2`, membros por fila, filtros e cards compactos, gráficos horários separados de CDR e TME. Em telas menores as listas podem precisar de rolagem, sem remover registros.
- Consultas somente leitura `dashboard-queue/search`, `relatorio-fila/search` (`vc`, `vcab`, `ted`, `teh`), usando a autenticação e escopo existentes. Métricas desconhecidas permanecem `—`, sem assumir zero, unidade, maior espera positiva ou agregação de filas sobrepostas. TME somente no formato confirmado HH:MM:SS. Relatório diário para todas ou uma fila; subconjunto de várias filas não é agregado sem contrato.
- Histórico: filtros por pessoa/ramal/final de número, situação, direção, período, gravação e fila **atual** do ramal (não representa fila histórica). Equipe permanece indisponível sem vínculo confiável. Duração total exibida quando em HH:MM:SS, sem presumir unidade de números. CSV segue consulta; dados externos mascarados; sem deduplicar IDs CDR; player nativo e links existentes autorizados.
- Homologação necessária com dados reais: resposta de `waitingCalls`, formatos de TME/TTE, contagem de abandono, maior espera positiva, duração, gravações, escopo por fila e layout na resolução da TV. Esta candidata não implica deploy nem mudança de credenciais/configurações.


### Modo TV compatível (20261201-5)

`/tv/pabx?visao=geral` entrega a visão geral completa pelo servidor, com atualização a cada 15 segundos, filtros por múltiplas filas e ramais, tema claro/escuro e indicadores confirmados. Não depende de JavaScript moderno. O relatório diário é consultado em tarefa limitada por monitor, sem bloquear a página ou substituir o cache das gravações. `/tv/pabx?visao=geral&modo=moderno` preserva o painel interativo anterior; navegadores incompatíveis retornam à visão geral compatível, não à grade de ramais. A tela legada de ramais permanece em `/tv/pabx?visao=ramais`.


### Indicadores de telefonia (20261201-7)

Na visão geral, os nove cartões permanecem visíveis, com origem identificada e — para valores não confirmados. TMA/TTA gerais usam registros CDR de entrada atendidos (não chamadas únicas); em 30/11 e 01/12 a soma de tempo_atendimento foi confirmada pelo total_segundos do CDR filtrado. Filtros por fila usam o relatório de filas para atendimento. TME/TTE de fila podem usar `all` paginado somente quando escopo, período, eventos finais, unicidade e contagem do `vc` forem consistentes. Relatórios detalhado, volume e abandonos vazios permitem TTE zero, mas não uma média zero. Se o detalhado não reconciliar, são consultados ted/teh, sem substituir a espera geral por espera apenas dos abandonos. O gráfico derivado de eventos usa o horário informado em tempo. A divergência observada de sete registros de volume versus seis detalhados em 30/11 não foi considerada um total homologado.
