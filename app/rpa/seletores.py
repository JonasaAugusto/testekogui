"""Todos os seletores da plataforma Hexa Saúde, em um único lugar.

Estratégia em camadas: cada ``Alvo`` lista localizadores do mais estável para o mais frágil.
1. ``id`` (contrato mais estável da página);
2. atributo semântico (``name``, ``role``, ``data-*``, ``aria-*``);
3. texto visível (XPath por texto) — último recurso.

``app.rpa.navegador.Navegador.localizar`` testa as camadas em ordem a cada ciclo de polling da
espera explícita e registra em log quando precisou usar um fallback (sinal de que a tela mudou
e este arquivo merece revisão). Se a interface mudar, só este módulo precisa ser ajustado.
"""

from __future__ import annotations

from dataclasses import dataclass

from selenium.webdriver.common.by import By

Localizador = tuple[str, str]


@dataclass(frozen=True)
class Alvo:
    nome: str
    localizadores: tuple[Localizador, ...]


# ------------------------------------------------------------------ landing (/)
BOTAO_AGENDAR_CONSULTA = Alvo(
    "Botão 'Agendar Consulta'",
    (
        (By.ID, "btn-agendar-consulta"),
        (By.CSS_SELECTOR, "[data-abrir-protocolo]"),
        (By.XPATH, "//button[contains(normalize-space(.), 'Agendar Consulta')]"),
    ),
)
INPUT_PROTOCOLO = Alvo(
    "Campo Protocolo",
    (
        (By.ID, "input-protocolo"),
        (By.CSS_SELECTOR, "#modal-protocolo input[name='Protocolo']"),
        (By.XPATH, "//label[contains(., 'Protocolo')]/following::input[1]"),
    ),
)
BOTAO_ACESSAR_AGENDAMENTO = Alvo(
    "Botão 'Acessar agendamento'",
    (
        (By.ID, "btn-validar-protocolo"),
        (By.CSS_SELECTOR, "#form-protocolo button[type='submit']"),
        (By.XPATH, "//button[contains(normalize-space(.), 'Acessar agendamento')]"),
    ),
)
ERRO_PROTOCOLO = Alvo(
    "Mensagem de erro do protocolo",
    ((By.ID, "erro-protocolo"), (By.CSS_SELECTOR, "#modal-protocolo [role='alert']")),
)

# ------------------------------------------------------------------ tela /agendamento
FORMULARIO_AGENDAMENTO = Alvo(
    "Formulário de agendamento",
    ((By.ID, "form-agendamento"), (By.CSS_SELECTOR, "form[action='/agendamento']")),
)
INPUT_PACIENTE = Alvo(
    "Campo Paciente",
    ((By.ID, "paciente"), (By.CSS_SELECTOR, "input[name='Paciente']")),
)
INPUT_DATA = Alvo(
    "Campo Data",
    ((By.ID, "data"), (By.CSS_SELECTOR, "input[name='Data'][type='date']")),
)
INPUT_HORA = Alvo(
    "Campo Hora",
    ((By.ID, "hora"), (By.CSS_SELECTOR, "input[name='Hora'][type='time']")),
)
INPUT_MEDICO = Alvo(
    "Combo Médico",
    (
        (By.ID, "medico"),
        (By.CSS_SELECTOR, "input[role='combobox'][aria-controls='lista-medico']"),
    ),
)
LISTA_MEDICO_ID = "lista-medico"
HIDDEN_MEDICO_CRM = Alvo(
    "Valor selecionado (CRM)",
    ((By.ID, "medico-crm"), (By.CSS_SELECTOR, "input[name='CrmMedico']")),
)
INPUT_TIPO_CONSULTA = Alvo(
    "Combo Tipo de consulta",
    (
        (By.ID, "tipo-consulta"),
        (By.CSS_SELECTOR, "input[role='combobox'][aria-controls='lista-tipo-consulta']"),
    ),
)
LISTA_TIPO_CONSULTA_ID = "lista-tipo-consulta"
HIDDEN_TIPO_CONSULTA_ID = Alvo(
    "Valor selecionado (tipo)",
    ((By.ID, "tipo-consulta-id"), (By.CSS_SELECTOR, "input[name='TipoConsultaId']")),
)
BOTAO_AGENDAR = Alvo(
    "Botão 'Agendar'",
    (
        (By.ID, "btn-agendar"),
        (By.CSS_SELECTOR, "#form-agendamento button[type='submit']"),
        (By.XPATH, "//form//button[normalize-space(.)='Agendar']"),
    ),
)
# Mensagens de validação por campo (preenchidas pelo JS da página quando algo está inválido).
MENSAGENS_ERRO_CAMPO_CSS = ".msg-erro[data-erro-de]"

# ------------------------------------------------------------------ popup de confirmação
BOTAO_CONFIRMAR = Alvo(
    "Botão 'Confirmar' do popup",
    (
        (By.ID, "btn-confirmar"),
        (By.CSS_SELECTOR, "#modal-confirmacao .modal-acoes .btn-primary"),
        (By.XPATH, "//div[@role='dialog']//button[normalize-space(.)='Confirmar']"),
    ),
)
BOTAO_CANCELAR_POPUP = Alvo(
    "Botão 'Cancelar' do popup",
    ((By.ID, "btn-cancelar"), (By.XPATH, "//div[@role='dialog']//button[normalize-space(.)='Cancelar']")),
)
RESUMO_PACIENTE = Alvo("Resumo: paciente", ((By.ID, "resumo-paciente"),))
RESUMO_DATA = Alvo("Resumo: data", ((By.ID, "resumo-data"),))
RESUMO_HORA = Alvo("Resumo: hora", ((By.ID, "resumo-hora"),))
RESUMO_MEDICO = Alvo("Resumo: médico", ((By.ID, "resumo-medico"),))
RESUMO_TIPO = Alvo("Resumo: tipo", ((By.ID, "resumo-tipo"),))

# ------------------------------------------------------------------ resultado após confirmar
TOAST = Alvo("Toast de status", ((By.ID, "toast"), (By.CSS_SELECTOR, "[role='status'].toast")))
ERRO_FORMULARIO = Alvo(
    "Erro devolvido pelo servidor",
    ((By.ID, "erro-formulario"), (By.CSS_SELECTOR, "#form-agendamento .alerta.erro[role='alert']")),
)
LINHAS_AGENDAMENTOS_CSS = "#tabela-agendamentos tbody tr"
