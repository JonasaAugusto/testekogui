"""Erros do robô, classificados por possibilidade de retentativa.

A classificação é o que decide se vale a pena tentar de novo o mesmo paciente:
- transitórios (timeout, elemento não pronto, página não carregou) → retentar;
- de negócio (a plataforma recusou os dados, dado da fila não existe na tela) → não adianta
  repetir: falha o item imediatamente, com a mensagem da tela.
"""

from __future__ import annotations


class ErroRobo(Exception):
    retentavel: bool = True

    def __init__(self, mensagem: str) -> None:
        super().__init__(mensagem)
        self.mensagem = mensagem


class ErroTelaTransitorio(ErroRobo):
    """Timeout de espera, elemento ausente/obstruído, página não carregou."""

    retentavel = True


class ErroDivergenciaTela(ErroRobo):
    """O que está na tela não bate com o que foi preenchido (ex.: resumo do popup diferente)."""

    retentavel = True


class ErroValidacaoTela(ErroRobo):
    """A plataforma recusou o agendamento (validação de campo ou mensagem de erro do servidor)."""

    retentavel = False


class ErroDadoInexistente(ErroRobo):
    """Médico/tipo de consulta da fila não existe na lista da tela, ou nome não confere com o CRM."""

    retentavel = False


class ErroProtocoloInvalido(ErroRobo):
    """A plataforma não aceitou o protocolo configurado."""

    retentavel = False
