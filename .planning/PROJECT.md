# Hexa Saúde RPA — Teste Técnico Desenvolvedor RPA (Kogui)

## What This Is

Robô RPA (Python + Selenium) que agenda consultas na plataforma `https://hexasaude.kogui.com.br`
a partir da fila de pacientes do protocolo do candidato, orquestrado por uma API FastAPI,
executado a cada 30 minutos via APScheduler e com cada RUN/item persistido em PostgreSQL.

## Core Value

Cada paciente da fila termina **agendado com os dados exatos da fila** e **removido da fila só depois
da confirmação na tela** — sem duplicidade entre execuções e sem que a falha de um paciente pare os demais.

## Context

- Entrega: repositório público `https://github.com/JonasaAugusto/testekogui` até 14/12/2026.
- Protocolo do candidato: configurado via `.env` (nunca no código).
- Plataforma (mapeada em 2026-12-10):
  - Landing `/`: botão `#btn-agendar-consulta` (`[data-abrir-protocolo]`) abre `#modal-protocolo`;
    input `#input-protocolo`; submit `#btn-validar-protocolo` → `POST /acesso` → 303 `/agendamento`
    (cookie `hexa_sessao`). Protocolo inválido → `/#agendar?erro=protocolo` + `#erro-protocolo`.
  - `/agendamento`: `#paciente`, `#data` (type=date), `#hora` (type=time, 07:00–19:59, step 5min),
    combobox `#medico` → `#lista-medico li[data-valor=CRM]` → hidden `#medico-crm`;
    combobox `#tipo-consulta` → `#lista-tipo-consulta li[data-valor=Id]` → hidden `#tipo-consulta-id`;
    `#btn-agendar` → popup `#modal-confirmacao.aberto` com resumo `#resumo-*` → `#btn-confirmar`
    → POST do form → recarrega a página: sucesso = toast `#toast.mostrar` "✓ ...";
    erro = `#erro-formulario`. Lista lateral `#tabela-agendamentos tbody tr[data-id]` + `#total-agendamentos`.
  - Não existe API pública de agendamentos: a confirmação é obrigatoriamente pela tela.
- API da plataforma: GET fila, PUT remover/{ordem} (409 se já removido), PUT resetar
  (`manter_agendamentos=false` por padrão apaga agendamentos). Erros `{"Mensagem": ...}`;
  422 traz `{"Mensagem","Erros":[{"Campo","Mensagem"}]}`.

## Requirements

### Validated

(None yet — ship to validate)

### Active

- [ ] RF01 Robô Selenium ponta a ponta com validação na tela e remoção só após confirmação
- [ ] RF02 API FastAPI (POST/GET execuções, métricas) em PascalCase com Swagger
- [ ] RF03 Job APScheduler a cada 30 min, origens MANUAL/AGENDADA, bloqueio de concorrência
- [ ] RF04 Persistência Execucao/ExecucaoItem (PostgreSQL) conforme UML seção 06
- [ ] D1–D4 Docker + compose, PostgreSQL dockerizado, evidências + retentativa, testes

### Out of Scope

- UI própria (dashboard) — não pedida; Swagger cobre a operação
- Autenticação na API de orquestração — não pedida; documentar como premissa
- Múltiplas réplicas da API — scheduler e recuperação de órfãs assumem instância única

## Constraints

- Stack obrigatória: Python, Selenium, FastAPI, APScheduler, PostgreSQL.
- Sem `time.sleep` para sincronização de UI; esperas explícitas (`WebDriverWait`).
- Sem segredo/protocolo no código; validação de config no startup.

## Key Decisions

| Decision | Rationale | Outcome |
|----------|-----------|---------|
| Lock de concorrência via índice único parcial (`Status='EM_ANDAMENTO'`) no banco | Atômico, sobrevive a múltiplos workers, sem race entre API e job | — Pending |
| Idempotência por checagem da lista "Consultas agendadas" antes de preencher | Se o PUT remover falhou numa RUN anterior, a próxima não duplica o agendamento | — Pending |
| SQLAlchemy síncrono + robô em thread dedicada | Selenium é bloqueante; async não traria ganho | — Pending |
| Data/hora via setter nativo + leitura de volta | `input[type=date]` com send_keys depende do locale do Chrome | — Pending |
| Tabela extra `ExecucaoRecusada` | Registrar (persistido) recusas 409 e disparos agendados ignorados | — Pending |

## Evolution

This document evolves at phase transitions and milestone boundaries.

---
*Last updated: 2026-12-10 after initialization*
