# Requirements — v1

## Configuração / Fundação
- [ ] **CFG-01**: Toda configuração (protocolo, URLs, banco, timeouts, retentativas, headless, intervalo) vem de variáveis de ambiente validadas no startup
- [ ] **DB-01**: Tabelas `Execucao`, `ExecucaoItem` e enums `OrigemExecucao`, `StatusExecucao`, `StatusItem` em PascalCase criadas por migration Alembic
- [ ] **DB-02**: No máximo uma `Execucao` `EM_ANDAMENTO` garantida pelo banco (índice único parcial)

## Robô (RF01)
- [ ] **RPA-01**: Robô lê a fila via `GET /api/listagem-paciente-candidato/{protocolo}`
- [ ] **RPA-02**: Para cada paciente: landing → Agendar Consulta → protocolo → preencher Paciente/Data/Hora/Médico (filtro CRM)/Tipo (filtro descrição) → Agendar → conferir resumo do popup → Confirmar
- [ ] **RPA-03**: Sucesso validado pela tela (toast ✓ + linha correspondente na lista de consultas agendadas)
- [ ] **RPA-04**: `PUT .../remover/{ordem}` só após confirmação na tela; 409 tratado como alvo atingido
- [ ] **RPA-05**: Falha de um paciente não interrompe os demais; erro do item registrado
- [ ] **RPA-06**: Esperas explícitas, seletores em módulo dedicado com fallback logado
- [ ] **RPA-07**: Retentativa configurável por item, screenshot por falha (`EvidenciaCaminho`)
- [ ] **RPA-08**: Não duplicar agendamento já existente na tela (idempotência entre RUNs)

## API (RF02)
- [ ] **API-01**: `POST /execucoes` assíncrono retorna `IDExecucao` (202) ou 409 se em andamento
- [ ] **API-02**: `GET /execucoes` (histórico) e `GET /execucoes/{IDExecucao}` (detalhe + itens, 404)
- [ ] **API-03**: `GET /metricas` com totais, taxa de sucesso, duração média, última e próxima execução
- [ ] **API-04**: Contratos PascalCase, erros `{"Mensagem"}`, Swagger exposto

## Scheduler (RF03)
- [ ] **SCH-01**: Job a cada 30 min iniciado no lifespan da API, Origem AGENDADA
- [ ] **SCH-02**: Disparo agendado com execução em andamento é ignorado e registrado

## Observabilidade / Entrega
- [ ] **OBS-01**: Logs estruturados com IDExecucao, Origem, Ordem, Paciente
- [ ] **OPS-01**: Dockerfile + docker-compose (API+Chromium headless+PostgreSQL)
- [ ] **TST-01**: Testes unitários e de integração (API, serviço, cliente HTTP, robô contra página fake)
- [ ] **DOC-01**: README com setup, execução, endpoints, evidências, decisões e premissas

## Traceability

| Requirement | Phase |
|-------------|-------|
| CFG-01, DB-01, DB-02 | 1 |
| RPA-01..RPA-08 | 2 |
| API-01..API-04, SCH-01, SCH-02, OBS-01 | 3 |
| OPS-01, TST-01, DOC-01 | 4 |
