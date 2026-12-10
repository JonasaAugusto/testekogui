# Roadmap

### Phase 1: Fundação — configuração, modelo de dados e concorrência
**Goal:** Config validada por ambiente, modelos PascalCase, migration Alembic e lock de execução no banco.
**Mode:** mvp
**Requirements:** CFG-01, DB-01, DB-02
**Success Criteria**:
1. App falha no startup com mensagem clara se `HEXA_PROTOCOLO` ausente/inválido
2. `alembic upgrade head` cria as tabelas em PostgreSQL e SQLite
3. Segunda `Execucao` EM_ANDAMENTO é rejeitada pelo banco

### Phase 2: Robô Selenium
**Goal:** Robô agenda a fila real com validação na tela, remoção pós-confirmação, retentativa e evidências.
**Mode:** mvp
**Requirements:** RPA-01..RPA-08
**Success Criteria**:
1. Fila real do protocolo zera com os 10 agendamentos corretos na plataforma
2. Falha forçada gera screenshot e não remove o item
3. Re-executar após falha de remoção não duplica agendamento

### Phase 3: Orquestração — serviço, API, scheduler, logs
**Goal:** FastAPI + APScheduler disparando o robô com origens, 409, histórico e métricas.
**Mode:** mvp
**Requirements:** API-01..API-04, SCH-01, SCH-02, OBS-01
**Success Criteria**:
1. `POST /execucoes` retorna 202 + IDExecucao; segundo POST simultâneo retorna 409
2. `/metricas` mostra próxima execução agendada
3. Logs JSON rastreiam cada paciente por IDExecucao/Ordem

### Phase 4: Entrega — Docker, testes, README
**Goal:** Projeto sobe com `docker compose up`, testes verdes, README completo.
**Mode:** mvp
**Requirements:** OPS-01, TST-01, DOC-01
**Success Criteria**:
1. `docker compose up --build` sobe API + Postgres e executa robô headless
2. `pytest` verde
3. README cobre setup, endpoints, evidências, decisões e checklist de validação
