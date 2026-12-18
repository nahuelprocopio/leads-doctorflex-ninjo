"""
Lee los leads del panel de DoctorFlex y manda los nuevos al bot de Ninjo.

Variables de entorno (en GitHub van como "secrets"):
  PANEL_EMAIL      usuario admin del panel
  PANEL_PASSWORD   su contrasena
  NINJO_TOKEN      token de la API de Ninjo (solo el valor, sin "Bearer ")
  SHEET_WEBHOOK    (opcional) URL del Apps Script que escribe en la planilla

Modos (variable MODO):
  normal     manda a Ninjo todos los leads nuevos y los anota en la planilla
  simulacro  solo lee el panel y muestra que mandaria; no manda ni anota nada
  prueba     manda a Ninjo UN lead (NUMERO_PRUEBA) aunque ya se haya enviado;
             no toca enviados.json y lo anota en la planilla como PRUEBA

Guarda en enviados.json los numeros de lead ya mandados, para no repetirlos.
Los logs de GitHub de un repo publico son publicos: nunca se imprimen nombres,
emails ni telefonos completos.
"""

import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from playwright.sync_api import sync_playwright

PANEL = "https://doctorflex.com.ar"
NINJO_URL = "https://app.ninjo.ai/api/n8n/meta-leads"
FORM_ID = "doctorflex-landing"
FORM_NAME = "DoctorFlex Landing"  # confirmar con Ninjo para que salga por la linea de Cuota Cero
ESTADO = Path(__file__).with_name("enviados.json")


# ---------- utilidades ----------

def normalizar_telefono(texto: str) -> str:
    d = re.sub(r"\D", "", texto or "")
    if not d:
        return ""
    if not d.startswith("54"):
        d = "549" + d.lstrip("0")
    return "+" + d


def fecha_iso(texto: str) -> str:
    """'18/12/2026, 01:03 p. m.' -> '2026-12-18T13:03:00-03:00'"""
    m = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4}),?\s*(\d{1,2}):(\d{2})\s*([ap])\.?\s*m", texto or "", re.I)
    if not m:
        return datetime.now().strftime("%Y-%m-%dT%H:%M:00-03:00")
    dia, mes, anio, h, mi, ampm = m.groups()
    h = int(h) % 12 + (12 if ampm.lower() == "p" else 0)
    return f"{anio}-{int(mes):02d}-{int(dia):02d}T{h:02d}:{mi}:00-03:00"


def parsear_fila(celdas: list[str]) -> dict | None:
    """celdas = textos de FECHA, NOMBRE, CONTACTO, ORIGEN, ESTADO, ..."""
    if len(celdas) < 4:
        return None
    fecha_txt = celdas[0]
    m = re.search(r"#(\d+)", fecha_txt)
    if not m:
        return None
    numero = int(m.group(1))
    lineas_contacto = [l.strip() for l in celdas[2].splitlines() if l.strip()]
    telefono = next((l for l in lineas_contacto if re.search(r"\d{6,}", re.sub(r"\D", "", l))), "")
    email = next((l for l in lineas_contacto if "@" in l), "")
    origen = " · ".join(l.strip() for l in celdas[3].splitlines() if l.strip())
    return {
        "numero": numero,
        "id": f"doctorflex-{numero}",
        "form_id": FORM_ID,
        "created_time": fecha_iso(fecha_txt),
        "full_name": celdas[1].strip(),
        "phone_number": normalizar_telefono(telefono),
        "form_name": FORM_NAME,
        "email": email,
        "origen": origen,
    }


def cargar_estado() -> set[int]:
    if ESTADO.exists():
        return set(json.loads(ESTADO.read_text())["enviados"])
    return set()


def guardar_estado(enviados: set[int]) -> None:
    ESTADO.write_text(json.dumps({"enviados": sorted(enviados)}, indent=2) + "\n")


# ---------- panel ----------

def leer_leads(email: str, password: str) -> list[dict]:
    with sync_playwright() as p:
        nav = p.chromium.launch()
        pag = nav.new_page()
        pag.goto(f"{PANEL}/auth", wait_until="networkidle")
        pag.fill('input[type="email"]', email)
        pag.fill('input[type="password"]', password)
        pag.click('button:has-text("Ingresar")')
        try:
            pag.wait_for_url(re.compile(r"/dashboard"), timeout=30000)
        except Exception:
            # Solo se muestra el mensaje del panel (ej. "credenciales invalidas") y la ruta, sin datos personales.
            aviso = ""
            try:
                aviso = pag.locator(".text-red-600").first.inner_text(timeout=2000).strip()[:150]
            except Exception:
                pass
            ruta = re.sub(r"\?.*", "", pag.url.replace(PANEL, ""))
            raise SystemExit(
                "No se pudo iniciar sesion en el panel (revisar PANEL_EMAIL / PANEL_PASSWORD). "
                f"Pagina: {ruta or '/'} | Mensaje del panel: {aviso or '(ninguno)'}"
            )

        pag.goto(f"{PANEL}/dashboard/leads", wait_until="networkidle")
        pag.wait_for_selector("table tbody tr", timeout=30000)
        filas = pag.eval_on_selector_all(
            "table tbody tr",
            "rows => rows.map(r => [...r.querySelectorAll('td')].map(td => td.innerText))",
        )
        nav.close()

    leads = [l for l in (parsear_fila(f) for f in filas) if l]
    if filas and not leads:
        raise SystemExit("La tabla de Leads cambio de formato: no se pudo leer ninguna fila.")
    return leads


# ---------- ninjo ----------

def enviar_a_ninjo(leads: list[dict], token: str) -> set[int]:
    payload = [{k: v for k, v in l.items() if k != "numero"} for l in leads]
    r = requests.post(
        NINJO_URL,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        json=payload,
        timeout=60,
    )
    print(f"Ninjo respondio {r.status_code}")  # sin el cuerpo: los logs del repo son publicos
    r.raise_for_status()

    try:
        resultados = r.json().get("results", [])
    except ValueError:
        resultados = []
    if not resultados:
        return {l["numero"] for l in leads}
    aceptados = {str(x.get("externalLeadId")) for x in resultados if x.get("result") == "accepted"}
    return {l["numero"] for l in leads if l["id"] in aceptados}


# ---------- planilla ----------

def anotar_en_planilla(leads: list[dict], estado_por_numero: dict[int, str]) -> None:
    url = os.environ.get("SHEET_WEBHOOK", "").strip()
    if not url or not leads:
        return
    filas = [{**{k: v for k, v in l.items() if k != "numero"},
              "enviado_a_ninjo": estado_por_numero.get(l["numero"], "")} for l in leads]
    try:
        r = requests.post(url, json={"filas": filas}, timeout=60)
        print(f"Planilla: {r.status_code}")
    except Exception as e:  # la planilla no debe frenar el envio a Ninjo
        print(f"No se pudo anotar en la planilla: {type(e).__name__}")


def ahora() -> str:
    return datetime.now(ZoneInfo("America/Argentina/Buenos_Aires")).strftime("%d/%m/%Y %H:%M")


# ---------- main ----------

def main() -> None:
    email = os.environ["PANEL_EMAIL"]
    password = os.environ["PANEL_PASSWORD"]
    token = os.environ["NINJO_TOKEN"]
    modo = os.environ.get("MODO", "normal").strip().lower()

    enviados = cargar_estado()
    leads = leer_leads(email, password)
    print(f"Modo: {modo} | leads en el panel: {len(leads)}")

    if modo == "simulacro":
        for l in sorted(leads, key=lambda l: l["numero"]):
            marca = "ya enviado" if l["numero"] in enviados else "SE ENVIARIA"
            print(f"  #{l['numero']} tel ...{l['phone_number'][-3:]} {l['created_time'][:16]} [{marca}]")
        print("Simulacro: no se mando nada a Ninjo ni a la planilla.")
        return

    if modo == "prueba":
        n = int(os.environ.get("NUMERO_PRUEBA", "5"))
        lead = next((l for l in leads if l["numero"] == n), None)
        if not lead:
            raise SystemExit(f"No encontre el lead #{n} en la primera pagina del panel.")
        print(f"Prueba: mando el lead #{n} (tel ...{lead['phone_number'][-3:]})")
        ok = enviar_a_ninjo([lead], token)
        estado = f"PRUEBA OK {ahora()}" if ok else f"PRUEBA ERROR {ahora()}"
        anotar_en_planilla([lead], {n: estado})
        print(estado)
        if not ok:
            sys.exit(1)
        return

    nuevos = sorted((l for l in leads if l["numero"] not in enviados and l["phone_number"]),
                    key=lambda l: l["numero"])
    print(f"Nuevos: {len(nuevos)}")
    if not nuevos:
        return

    for i in range(0, len(nuevos), 100):
        lote = nuevos[i:i + 100]
        ok = enviar_a_ninjo(lote, token)
        enviados |= ok
        guardar_estado(enviados)
        anotar_en_planilla(lote, {l["numero"]: (f"OK {ahora()}" if l["numero"] in ok else f"ERROR {ahora()}")
                                  for l in lote})
        fallidos = [l["numero"] for l in lote if l["numero"] not in ok]
        print(f"Enviados: {sorted(ok)}" + (f" | rechazados: {fallidos}" if fallidos else ""))
        if fallidos:
            sys.exit(1)  # marca la corrida en rojo; se reintentan en la proxima


if __name__ == "__main__":
    main()
