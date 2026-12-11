# Hexa Saúde RPA — Automação de Agendamentos Médicos

Robô RPA em **Python + Selenium** que agenda as consultas da fila de pacientes do candidato na
plataforma [`hexasaude.kogui.com.br`](https://hexasaude.kogui.com.br), orquestrado por uma API
**FastAPI**, executado automaticamente a cada **30 minutos** pelo **APScheduler** e com cada
execução e cada paciente registrados em **PostgreSQL**.

| Requisito | Onde está |
|---|---|
| RF01 Robô (Selenium) | `app/rpa/` (fluxo em `agendamento_bot.py`, seletores em `seletores.py`) |
| RF02 API (FastAPI) | `app/api/rotas.py`, `app/main.py`, contratos em `app/schemas/execucao.py` |
| RF03 Agendador (APScheduler) | `app/scheduler/agendador.py` + lock em `app/services/gerenciador.py` |
| RF04 Persistência | `app/models/execucao.py`, `app/repositories/`, `migrations/` |
| D1/D2 Docker + PostgreSQL | `Dockerfile`, `docker-compose.yml` |
| D3 Evidências + retentativa | `app/services/processamento.py` (`RPA_MAX_TENTATIVAS`, pasta `evidencias/`) |
| D4 Testes | `tests/` (58 testes: unitários, integração da API e E2E do robô com Chrome real) |

---

## Início rápido (do zero, só com Docker)

```bash
# 1. Baixar o projeto
git clone https://github.com/JonasaAugusto/testekogui.git
cd testekogui

# 2. Configurar: copiar o modelo e preencher HEXA_PROTOCOLO (o resto já vem pronto)
cp .env.example .env            # Windows (cmd): copy .env.example .env

# 3. Subir PostgreSQL + API + robô (Chromium headless). As migrations rodam sozinhas.
docker compose up -d --build
curl http://localhost:8000/saude        # {"Status":"OK"}
# Swagger: http://localhost:8000/docs   | o job de 30 min já está ativo

# 4. (Opcional) A fila do protocolo foi entregue VAZIA (todos já agendados).
#    Para ver o robô agendar de novo, devolva os 10 itens à fila:
docker compose exec api python -m app.cli resetar

# 5. Disparar uma execução manual (202) — disparar de novo em seguida devolve 409
curl -X POST http://localhost:8000/execucoes

# 6. Acompanhar e conferir
docker compose logs -f api                      # logs por paciente (IDExecucao, Ordem, Paciente)
curl http://localhost:8000/execucoes/1          # Status, totais e Itens (troque 1 pelo IDExecucao retornado)
curl http://localhost:8000/metricas
docker compose exec api python -m app.cli fila  # ao final: Pendentes=0 Removidos=10

# 7. Desligar
docker compose down             # "down -v" apaga também o banco local de execuções
```

Uma execução completa com 10 pacientes leva cerca de 35 s. Os detalhes de cada passo estão
nas seções abaixo.

## 1. Pré-requisitos

- **Docker** + Docker Compose (caminho recomendado), **ou**
- **Python 3.12+** e **Google Chrome** instalado (execução local; o Selenium Manager baixa o
  chromedriver compatível automaticamente) + um PostgreSQL (o do compose serve).

## 2. Configuração (`.env`)

```bash
cp .env.example .env
# edite HEXA_PROTOCOLO com o protocolo (GUID) recebido por e-mail
```

| Variável | Padrão | Descrição |
|---|---|---|
| `HEXA_PROTOCOLO` | — (obrigatória) | Protocolo GUID do candidato. Validado como UUID no startup. |
| `HEXA_SITE_URL` | — (obrigatória) | Landing da plataforma (`https://hexasaude.kogui.com.br`). |
| `HEXA_API_URL` | — (obrigatória) | Base da API da fila (mesmo host). |
| `DATABASE_URL` | — (obrigatória) | URL SQLAlchemy. No compose é sobrescrita para o serviço `db`. |
| `HEXA_API_TIMEOUT_SEGUNDOS` / `HEXA_API_MAX_TENTATIVAS` / `HEXA_API_BACKOFF_SEGUNDOS` | 15 / 3 / 1 | Timeout e retentativa (rede/5xx) da API da plataforma. |
| `RPA_HEADLESS` | `true` | Navegador sem janela (sempre `true` no container). |
| `RPA_TIMEOUT_SEGUNDOS` | 15 | Limite de cada espera explícita. |
| `RPA_TIMEOUT_CARREGAMENTO_SEGUNDOS` | 30 | Page load timeout. |
| `RPA_MAX_TENTATIVAS` | 3 | Tentativas por paciente (apenas para erros transitórios). |
| `RPA_EVIDENCIAS_DIR` | `evidencias` | Onde ficam screenshots/HTML de falha. |
| `SCHEDULER_HABILITADO` / `SCHEDULER_INTERVALO_MINUTOS` / `SCHEDULER_EXECUTAR_AO_INICIAR` | `true` / 30 / `false` | Job recorrente. |
| `LOG_NIVEL` / `LOG_FORMATO` / `LOG_ARQUIVO` | `INFO` / `json` / `logs/robo.log` | Logs (`texto` = chave=valor no terminal; arquivo sempre JSON). |

Nada de protocolo, URL ou senha no código: se uma variável obrigatória faltar ou estiver
malformada, a aplicação **não sobe** e diz qual é.

## 3. Como subir

### Docker Compose (recomendado — API + Chromium headless + PostgreSQL)

```bash
docker compose up -d --build
docker compose logs -f api        # logs JSON do robô
```

O container aplica as migrations (`alembic upgrade head`) e sobe a API em `http://localhost:8000`.
Swagger: **http://localhost:8000/docs**. Portas configuráveis: `API_PORTA_HOST`, `POSTGRES_PORTA_HOST`.

### Local (sem container para a API)

```bash
python -m venv .venv && .venv/Scripts/activate      # Linux/macOS: source .venv/bin/activate
pip install -e ".[dev]"
docker compose up -d db                              # ou outro PostgreSQL apontado em DATABASE_URL
alembic upgrade head
uvicorn app.main:create_app --factory --port 8000
```

`RPA_HEADLESS=false` no `.env` abre o Chrome visível para acompanhar o robô.

## 4. Uso da API

| Método | Rota | Resposta |
|---|---|---|
| `POST` | `/execucoes` | **202** `{IDExecucao, Origem: "MANUAL", Status: "EM_ANDAMENTO", ...}` — o robô roda em background. **409** `{Mensagem, IDExecucaoEmAndamento}` se já houver execução. |
| `GET` | `/execucoes?Limite=50&Deslocamento=0` | Histórico (mais recentes primeiro). |
| `GET` | `/execucoes/{IDExecucao}` | Detalhe + `Itens` (um por paciente). **404** `{Mensagem}`. |
| `GET` | `/metricas` | Totais, status, origem, taxa de sucesso, duração média, última e próxima execução. |
| `GET` | `/saude` | Healthcheck (API + banco). |

```bash
curl -X POST http://localhost:8000/execucoes
curl http://localhost:8000/execucoes/1
curl http://localhost:8000/metricas
```

Exemplo de `/metricas` (execução real):

```json
{
  "TotalExecucoes": 2,
  "ExecucoesPorStatus": {"EM_ANDAMENTO": 0, "SUCESSO": 2, "SUCESSO_PARCIAL": 0, "FALHA": 0},
  "ExecucoesPorOrigem": {"MANUAL": 2, "AGENDADA": 0},
  "TotalItensSucesso": 10, "TotalItensFalha": 0, "TaxaSucessoPercentual": 100.0,
  "DuracaoMediaSegundos": 16.502,
  "UltimaExecucao": {"IDExecucao": 3, "Status": "SUCESSO", "TotalItens": 0, "...": "..."},
  "ProximaExecucaoAgendada": "2026-12-10T20:10:32.507770Z",
  "IDExecucaoEmAndamento": null,
  "TotalExecucoesRecusadas": 1
}
```

Operação da fila (usa o protocolo do `.env`):

```bash
python -m app.cli fila                      # pendentes/removidos
python -m app.cli resetar                   # PUT .../resetar (devolve os 10 itens e apaga agendamentos)
# no container: docker compose exec api python -m app.cli fila
```

## 5. Como o robô trabalha (RF01)

Para cada paciente pendente (`GET /api/listagem-paciente-candidato/{protocolo}`, ordenado por `Ordem`):

1. Abre a landing → **Agendar Consulta** → informa o **Protocolo** → **Acessar agendamento** (`/agendamento`).
2. **Idempotência:** se a lista "Consultas agendadas" da tela já tem este paciente com a mesma
   data, hora, médico e tipo, não agenda de novo (cobre RUN anterior que agendou mas não removeu).
3. Preenche **Paciente**, **Data**, **Hora**, **Médico** (filtra pelo CRM e confere que o nome
   bate com a fila) e **Tipo de Consulta** (filtra e escolhe a descrição *exata*). Cada campo é
   relido da tela após o preenchimento.
4. **Agendar** → confere o **resumo do popup** contra a fila → **Confirmar**.
5. **Valida pela tela:** toast "✓ Consulta nº N agendada…" **e** a linha correspondente na lista.
6. Só então `PUT .../remover/{ordem}`. `409` (já removido) = estado final atingido → SUCESSO.

Falha em um paciente vira `ExecucaoItem` com `Status=FALHA`, `MensagemErro`, `Tentativas` e
`EvidenciaCaminho`, e o robô segue para o próximo.

## 6. Evidências e logs

- **Screenshots:** `evidencias/execucao_{IDExecucao}/ordem_{NN}_tentativa_{N}_{timestamp}.png`
  (+ `.html` com o DOM no momento da falha). Caminho gravado em `ExecucaoItem.EvidenciaCaminho`.
  No compose a pasta é montada no host (`./evidencias`).
- **Logs:** stdout + `logs/robo.log` (JSON, rotativo). Toda linha emitida durante uma execução
  carrega `IDExecucao`, `Origem` e, durante um paciente, `Ordem` e `Paciente`:
  ```bash
  docker compose logs api | grep '"IDExecucao": 1' | grep '"Ordem": 3'
  ```

## 7. Decisões técnicas

| Decisão | Por quê |
|---|---|
| **Selenium** + `WebDriverWait` em toda sincronização; nenhum `time.sleep` no robô | A espera termina assim que a condição (visível, clicável, staleness do form, toast) é satisfeita; timeout gera erro com o nome do que não apareceu. |
| **Seletores em `app/rpa/seletores.py`**, em camadas: `id` → atributo semântico → texto | Mudança de layout se corrige em um arquivo; o uso de fallback é logado como aviso. |
| Data/hora via setter nativo do `value` + eventos `input`/`change`, com releitura | `send_keys` em `input[type=date]` depende do locale do Chrome (dd/mm vs mm/dd) — causa clássica de datas trocadas. |
| Validação pela **lista** da tela, não só pelo toast | O toast some em 4,5 s e não prova os dados gravados; a linha da lista prova paciente/data/hora/médico/tipo. |
| **Erros classificados** (`app/rpa/exceptions.py`) | Timeout/elemento não pronto → retenta; recusa da plataforma ou dado inexistente → falha direto (repetir não muda o resultado). |
| **Lock no banco**: índice único parcial `UX_Execucao_EmAndamento` (`Status = 'EM_ANDAMENTO'`) | Atômico, sem janela entre "verificar" e "inserir", vale com vários workers. API e job passam pelo mesmo `GerenciadorExecucoes.disparar`. |
| Robô em `ThreadPoolExecutor(max_workers=1)`; job do `BackgroundScheduler` só dispara | Selenium é bloqueante: fica fora do event loop; o job retorna em milissegundos. `max_instances=1`, `coalesce=True`. |
| **SQLAlchemy 2.0 síncrono** | O gargalo é o navegador; async não traria ganho e complicaria a thread do robô. |
| **Recuperação de órfãs** no startup | Se o processo morrer no meio de uma RUN, ela vira `FALHA` ("aplicação reiniciada") e o lock é liberado. |
| Desligamento gracioso | Ao parar a API, itens ainda não iniciados viram `IGNORADO` e a RUN é finalizada. |
| Backoff da API da plataforma via `threading.Event.wait` | Retentativa de rede/5xx com backoff exponencial, interrompível no desligamento (não é sincronização de UI). |
| PostgreSQL no compose; SQLite nos testes | Mesmo modelo e migration (Alembic) nos dois; testes rodam sem Docker. |

### Bibliotecas auxiliares (justificativa)

Além da stack obrigatória (Python, Selenium, FastAPI, APScheduler):

| Biblioteca | Por quê |
|---|---|
| `uvicorn` | Servidor ASGI padrão para rodar o FastAPI. |
| `SQLAlchemy 2.0` | ORM tipado; o mesmo modelo serve PostgreSQL (produção) e SQLite (testes). |
| `alembic` | Migrations versionadas — atende "estrutura criada por migrations" (seção 05). |
| `psycopg[binary]` | Driver PostgreSQL (psycopg 3) usado pelo SQLAlchemy. |
| `pydantic-settings` | Lê e **valida** as variáveis de ambiente na inicialização (GUID, URLs, números); falha cedo com mensagem clara. |
| `httpx` | Cliente HTTP da API da fila com timeout e *transport* injetável (testes sem rede). Já é dependência do `TestClient` do FastAPI. |
| `pytest`, `ruff` (dev) | Testes automatizados (D4) e lint/format. |

### Extensões ao modelo da seção 06

- **`ExecucaoRecusada`** (`IDExecucaoRecusada`, `Origem`, `RecusadoEm`, `IDExecucaoEmAndamento`,
  `Motivo`): registro persistido de cada disparo recusado (409) ou ignorado pelo job (RF03
  "com registro"). Exposto em `/metricas.TotalExecucoesRecusadas`.
- Índice único parcial `UX_Execucao_EmAndamento` (lock) e unicidade `(IDExecucao, Ordem)` em `ExecucaoItem`.
- Nenhum campo do UML foi alterado ou removido.

### Premissas assumidas

- **Status da execução:** fila vazia → `SUCESSO` (nada a fazer); todos ok → `SUCESSO`; nenhum ok
  → `FALHA`; misto (ou interrompida com sucessos) → `SUCESSO_PARCIAL`; fila inacessível → `FALHA`
  com `MensagemErro`.
- **`IGNORADO`:** paciente não tentado porque a execução foi interrompida (desligamento da API).
- **`TaxaSucessoPercentual`** = SUCESSO / (SUCESSO + FALHA) × 100 (ignorados não foram tentados).
- **`409` na remoção** = item já fora da fila → objetivo atingido → item `SUCESSO` (logado como aviso).
- **Agendamento ok + remoção falhou** → item `FALHA` com mensagem explicando; continua na fila e a
  próxima RUN o encontra na lista da tela e só o remove (sem duplicar).
- O job **não** roda ao iniciar a API (primeira execução agendada em +30 min); `SCHEDULER_EXECUTAR_AO_INICIAR=true` muda isso.
- **Instância única** da API: o scheduler e a recuperação de órfãs pressupõem um processo (com
  réplicas, usaria um job store compartilhado/lock distribuído para o scheduler).
- A API de orquestração não tem autenticação (não pedida); em produção ficaria atrás de auth/rede interna.

## 8. Testes

```bash
pytest                 # 58 testes (inclui E2E com Chrome headless; pulados se não houver Chrome)
pytest -m "not e2e"    # só unitários/integração (~3 s)
```

- `tests/test_processamento.py` — remoção só após confirmação (ordem dos eventos), falha isolada,
  retentativa, navegador travado, 409/5xx na remoção, fila 404, interrupção.
- `tests/test_concorrencia.py` — índice único, 8 disparos simultâneos → 1 execução, job ignorado e registrado, órfãs.
- `tests/test_api.py` — 202/409/404/422 em PascalCase, histórico, métricas, Swagger, desligamento gracioso.
- `tests/test_plataforma_client.py` — 404/409/422 explícitos, retentativa com backoff, contrato.
- `tests/e2e/` — o robô real (Selenium + Chrome headless) contra uma réplica local do contrato de
  DOM da plataforma, com atrasos propositais na UI para provar as esperas explícitas.

## 9. Validação final contra a plataforma

```bash
docker compose up -d --build
docker compose exec api python -m app.cli resetar         # 10 itens de volta à fila
curl -X POST http://localhost:8000/execucoes              # 202 + IDExecucao
curl -X POST http://localhost:8000/execucoes              # 409 enquanto a primeira roda
curl http://localhost:8000/execucoes/<IDExecucao>         # aguarde Status != EM_ANDAMENTO
curl http://localhost:8000/metricas
docker compose exec api python -m app.cli fila            # Pendentes=0 Removidos=10
```

Depois, confira no site (`/agendamento` com o protocolo) a lista **Consultas agendadas** com os 10 pacientes.

## Estrutura

```
app/
  core/          config.py (env), logging.py (JSON + contexto), tempo.py (UTC)
  db/            session.py (engine, sessões, unidade de trabalho)
  models/        execucao.py (Execucao, ExecucaoItem, ExecucaoRecusada, enums)
  repositories/  execucao_repository.py (consultas, lock, métricas)
  rpa/           seletores.py, navegador.py (esperas), driver.py, agendamento_bot.py, exceptions.py
  services/      plataforma_client.py (API da fila), processamento.py (RUN), gerenciador.py (lock + thread),
                 consolidacao.py (status final)
  scheduler/     agendador.py (APScheduler)
  schemas/       execucao.py (contratos PascalCase)
  api/           rotas.py
  main.py        create_app (lifespan: logs → banco → órfãs → scheduler)
  cli.py         fila / resetar
migrations/      Alembic
tests/           unitários, integração e e2e
```
