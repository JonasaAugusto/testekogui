"""Utilitários de linha de comando para operar a fila do protocolo configurado no .env.

python -m app.cli fila                 # mostra pendentes/removidos
python -m app.cli resetar              # devolve os 10 itens e apaga os agendamentos (testes)
python -m app.cli resetar --manter-agendamentos
"""

from __future__ import annotations

import argparse
import json
import sys

from app.core.config import get_settings
from app.services.plataforma_client import ErroPlataforma, PlataformaClient


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.cli", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="comando", required=True)
    sub.add_parser("fila", help="Lista a fila do protocolo (pendentes)")
    resetar = sub.add_parser("resetar", help="PUT .../resetar: devolve os itens à fila")
    resetar.add_argument(
        "--manter-agendamentos", action="store_true", help="Não apaga os agendamentos já feitos na plataforma"
    )
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # acentos no console do Windows

    cfg = get_settings()
    with PlataformaClient(
        cfg.api_url,
        cfg.protocolo,
        cfg.HEXA_API_TIMEOUT_SEGUNDOS,
        cfg.HEXA_API_MAX_TENTATIVAS,
        cfg.HEXA_API_BACKOFF_SEGUNDOS,
    ) as cliente:
        try:
            if args.comando == "fila":
                listagem = cliente.listar_pendentes()
                print(
                    f"Candidato: {listagem.Candidato.Nome} | Total={listagem.Total} "
                    f"Pendentes={listagem.Pendentes} Removidos={listagem.Removidos}"
                )
                for item in listagem.Itens:
                    print(
                        f"  #{item.Ordem:>2} {item.Paciente:<32} {item.Data} {item.Hora} "
                        f"{item.CrmMedico:<10} {item.Medico:<26} {item.TipoConsulta}"
                    )
            else:
                resposta = cliente.resetar(manter_agendamentos=args.manter_agendamentos)
                resumo = {k: resposta.get(k) for k in ("Total", "Pendentes", "Removidos")}
                print("Fila resetada:", json.dumps(resumo, ensure_ascii=False))
        except ErroPlataforma as exc:
            print(f"Erro da plataforma (HTTP {exc.status_http}): {exc.mensagem}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
