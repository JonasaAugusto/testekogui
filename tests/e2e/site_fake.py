"""Réplica mínima e local do CONTRATO DE DOM da plataforma (ids, roles, fluxo POST/redirect).

Não copia o site: reproduz só o que o robô usa (landing → modal de protocolo → /agendamento com
combos filtráveis → popup → POST → toast + lista), para testar o robô com Chrome real sem tocar
a fila verdadeira. Paciente contendo "RECUSAR" faz o servidor devolver erro de negócio.
"""

from __future__ import annotations

import html
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

PROTOCOLO_VALIDO = "11111111-2222-3333-4444-555555555555"
MEDICOS = [
    {"Crm": "123456-SP", "Nome": "Dra. Helena Martins"},
    {"Crm": "123457-SP", "Nome": "Dr. Outro Médico"},
    {"Crm": "445566-RJ", "Nome": "Dra. Vanessa Rocha"},
]
TIPOS = [
    {"Id": 1, "Descricao": "Primeira Consulta"},
    {"Id": 2, "Descricao": "Retorno"},
    {"Id": 6, "Descricao": "Consulta de Urgência"},
]

LANDING = """<!DOCTYPE html><html><head><meta charset="utf-8"><style>
.modal{display:none}.modal.aberto{display:block}</style></head><body>
<button id="btn-agendar-consulta" data-abrir-protocolo>Agendar Consulta</button>
<div class="modal" id="modal-protocolo" role="dialog">
 <form id="form-protocolo" method="post" action="/acesso">
  <label for="input-protocolo">Protocolo</label><input id="input-protocolo" name="Protocolo">
  <div id="erro-protocolo" role="alert">%(erro)s</div>
  <button type="submit" id="btn-validar-protocolo">Acessar agendamento</button>
 </form></div>
<script>
document.querySelectorAll('[data-abrir-protocolo]').forEach(b=>b.addEventListener('click',()=>{
  setTimeout(()=>document.getElementById('modal-protocolo').classList.add('aberto'),150);}));
if(location.hash==='#agendar'){document.getElementById('modal-protocolo').classList.add('aberto');}
</script></body></html>"""

AGENDAMENTO = """<!DOCTYPE html><html><head><meta charset="utf-8"><style>
.modal{display:none}.modal.aberto{display:block}.combo-lista{display:none}.combo.aberto .combo-lista{display:block}
.toast{opacity:0}.toast.mostrar{opacity:1}</style></head><body>
<form id="form-agendamento" method="post" action="/agendamento">
 <input id="paciente" name="Paciente"><div class="msg-erro" data-erro-de="paciente"></div>
 <input id="data" name="Data" type="date"><div class="msg-erro" data-erro-de="data"></div>
 <input id="hora" name="Hora" type="time"><div class="msg-erro" data-erro-de="hora"></div>
 <div class="combo" id="combo-medico"><input id="medico" role="combobox" aria-controls="lista-medico">
  <ul class="combo-lista" id="lista-medico" role="listbox"></ul></div>
 <input type="hidden" id="medico-crm" name="CrmMedico"><div class="msg-erro" data-erro-de="medico"></div>
 <div class="combo" id="combo-tipo"><input id="tipo-consulta" role="combobox" aria-controls="lista-tipo-consulta">
  <ul class="combo-lista" id="lista-tipo-consulta" role="listbox"></ul></div>
 <input type="hidden" id="tipo-consulta-id" name="TipoConsultaId"><div class="msg-erro" data-erro-de="tipo-consulta"></div>
 <button type="submit" id="btn-agendar">Agendar</button>
</form>
<table id="tabela-agendamentos"><tbody>%(linhas)s</tbody></table>
<div class="modal" id="modal-confirmacao" role="dialog"><ul id="resumo-agendamento"></ul>
 <button type="button" id="btn-cancelar">Cancelar</button><button type="button" id="btn-confirmar">Confirmar</button></div>
<div class="toast" id="toast" role="status"></div>
<script id="estado" type="application/json">%(estado)s</script>
<script>
const E=JSON.parse(document.getElementById('estado').textContent), el=id=>document.getElementById(id);
function combo(inputId, listaId, hiddenId, itens, chave, rotulo, filtrar){
  const inp=el(inputId), lista=el(listaId), hid=el(hiddenId), box=inp.parentElement;
  function desenhar(){const t=inp.value.trim().toLowerCase();const v=itens.filter(i=>filtrar(i,t));
    lista.innerHTML=v.length?v.map(i=>`<li role="option" data-valor="${chave(i)}"><b>${rotulo(i)}</b></li>`).join(''):'<li class="vazio">Nenhum</li>';
    box.classList.add('aberto');}
  inp.addEventListener('focus',desenhar); inp.addEventListener('input',()=>{hid.value='';desenhar();});
  lista.addEventListener('mousedown',e=>{const li=e.target.closest('li[data-valor]');if(!li)return;e.preventDefault();
    const it=itens.find(i=>String(chave(i))===li.dataset.valor);hid.value=chave(it);inp.value=rotulo(it);box.classList.remove('aberto');});
}
combo('medico','lista-medico','medico-crm',E.Medicos,m=>m.Crm,m=>m.Nome,(m,t)=>!t||m.Crm.toLowerCase().includes(t)||m.Nome.toLowerCase().includes(t));
combo('tipo-consulta','lista-tipo-consulta','tipo-consulta-id',E.Tipos,t=>t.Id,t=>t.Descricao,(x,t)=>!t||x.Descricao.toLowerCase().includes(t));
el('form-agendamento').addEventListener('submit',e=>{e.preventDefault();let ok=true;
  [['paciente','Informe o nome do paciente.'],['data','Informe a data.'],['hora','Informe a hora.'],['medico-crm','Selecione um médico da lista.','medico'],['tipo-consulta-id','Selecione um tipo.','tipo-consulta']]
  .forEach(([id,msg,alvo])=>{const vazio=!el(id).value;document.querySelector(`[data-erro-de="${alvo||id}"]`).textContent=vazio?msg:'';ok=ok&&!vazio;});
  if(!ok)return; const m=E.Medicos.find(x=>x.Crm===el('medico-crm').value), t=E.Tipos.find(x=>String(x.Id)===el('tipo-consulta-id').value);
  const [a,me,d]=el('data').value.split('-');
  el('resumo-agendamento').innerHTML=`<li><b id="resumo-paciente">${el('paciente').value.trim()}</b></li><li><b id="resumo-data">${d}/${me}/${a}</b></li>
   <li><b id="resumo-hora">${el('hora').value}</b></li><li><b id="resumo-medico">${m.Nome}<br><small>CRM ${m.Crm}</small></b></li><li><b id="resumo-tipo">${t.Descricao}</b></li>`;
  setTimeout(()=>el('modal-confirmacao').classList.add('aberto'),200);});
el('btn-cancelar').addEventListener('click',()=>el('modal-confirmacao').classList.remove('aberto'));
el('btn-confirmar').addEventListener('click',()=>setTimeout(()=>el('form-agendamento').submit(),300));
if(E.Resultado&&E.Resultado.Tipo==='ok'){const t=el('toast');t.textContent='✓ '+E.Resultado.Mensagem;t.classList.add('mostrar');}
else if(E.Resultado){const a=document.createElement('div');a.id='erro-formulario';a.className='alerta erro';a.setAttribute('role','alert');
  a.textContent=E.Resultado.Mensagem;el('form-agendamento').prepend(a);}
</script></body></html>"""


class SiteFake:
    def __init__(self) -> None:
        self.agendamentos: list[dict[str, str]] = []
        self.resultado: dict[str, str] | None = None
        self.posts_agendamento = 0
        self._servidor = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.url = f"http://127.0.0.1:{self._servidor.server_address[1]}"
        self._thread = threading.Thread(target=self._servidor.serve_forever, daemon=True)

    def __enter__(self) -> SiteFake:
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._servidor.shutdown()
        self._servidor.server_close()

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        site = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args: object) -> None:
                pass

            def _html(self, corpo: str) -> None:
                dados = corpo.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(dados)))
                self.end_headers()
                self.wfile.write(dados)

            def _redirecionar(self, destino: str) -> None:
                self.send_response(303)
                self.send_header("Location", destino)
                self.end_headers()

            def do_GET(self) -> None:  # noqa: N802
                caminho = urlparse(self.path)
                if caminho.path == "/":
                    erro = "Protocolo não encontrado." if "erro=protocolo" in caminho.query else ""
                    self._html(LANDING % {"erro": erro})
                elif caminho.path == "/agendamento":
                    linhas = "".join(
                        f'<tr data-id="{a["Id"]}"><td>{a["Id"]}</td>'
                        f"<td>{html.escape(a['Paciente'])}<small>{html.escape(a['TipoConsulta'])}</small></td>"
                        f"<td>{a['Quando']}<small>{html.escape(a['Medico'])}</small></td></tr>"
                        for a in reversed(site.agendamentos)
                    )
                    estado = json.dumps({"Medicos": MEDICOS, "Tipos": TIPOS, "Resultado": site.resultado})
                    site.resultado = None
                    self._html(AGENDAMENTO % {"linhas": linhas, "estado": estado})
                else:
                    self.send_error(404)

            def do_POST(self) -> None:  # noqa: N802
                tamanho = int(self.headers.get("Content-Length", 0))
                dados = {k: v[0] for k, v in parse_qs(self.rfile.read(tamanho).decode("utf-8")).items()}
                if self.path == "/acesso":
                    valido = dados.get("Protocolo") == PROTOCOLO_VALIDO
                    self._redirecionar("/agendamento" if valido else "/?erro=protocolo#agendar")
                elif self.path == "/agendamento":
                    site.posts_agendamento += 1
                    if "RECUSAR" in dados.get("Paciente", ""):
                        site.resultado = {"Tipo": "erro", "Mensagem": "Horário indisponível para o médico."}
                    else:
                        medico = next(m for m in MEDICOS if m["Crm"] == dados["CrmMedico"])
                        tipo = next(t for t in TIPOS if str(t["Id"]) == dados["TipoConsultaId"])
                        a, m, d = dados["Data"].split("-")
                        novo = {
                            "Id": str(len(site.agendamentos) + 1),
                            "Paciente": dados["Paciente"],
                            "TipoConsulta": tipo["Descricao"],
                            "Quando": f"{d}/{m}/{a} {dados['Hora']}",
                            "Medico": medico["Nome"],
                        }
                        site.agendamentos.append(novo)
                        site.resultado = {"Tipo": "ok", "Mensagem": f"Consulta nº {novo['Id']} agendada."}
                    self._redirecionar("/agendamento")
                else:
                    self.send_error(404)

        return Handler
