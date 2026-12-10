"""Regra de consolidação do status final de uma execução (função pura, testada isoladamente)."""

from __future__ import annotations

from app.models.execucao import StatusExecucao


def consolidar_status(sucesso: int, falha: int, ignorado: int, erro_fatal: bool = False) -> StatusExecucao:
    """
    - erro fatal (fila ilegível, navegador não abre…)  → FALHA
    - fila vazia (nada a fazer)                         → SUCESSO
    - todos com sucesso                                 → SUCESSO
    - nenhum sucesso                                    → FALHA
    - sucessos + (falhas ou ignorados)                  → SUCESSO_PARCIAL
    """
    if erro_fatal and sucesso == 0:
        return StatusExecucao.FALHA
    total = sucesso + falha + ignorado
    if total == 0:
        return StatusExecucao.FALHA if erro_fatal else StatusExecucao.SUCESSO
    if sucesso == total:
        return StatusExecucao.SUCESSO
    if sucesso == 0:
        return StatusExecucao.FALHA
    return StatusExecucao.SUCESSO_PARCIAL
