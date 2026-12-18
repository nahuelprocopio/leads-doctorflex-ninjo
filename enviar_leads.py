"""
Lee los leads del panel de DoctorFlex y manda los nuevos al bot de Ninjo.

Variables de entorno (en GitHub van como "secrets"):
  PANEL_EMAIL      usuario admin del panel creado para esta automatizacion
  PANEL_PASSWORD   su contrasena
  NINJO_TOKEN      token de la API de Ninjo (solo el valor, sin "Bearer ")

Guarda en enviados.json los numeros de lead ya mandados, para no repetirlos.
"""

import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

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
            raise SystemExit("No se pudo iniciar sesion en el panel (revisar PANEL_EMAIL / PANEL_PASSWORD).")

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
    print(f"Ninjo respondio {r.status_code}: {r.text[:500]}")
    r.raise_for_status()

    try:
        resultados = r.json().get("results", [])
    except ValueError:
        resultados = []
    if not resultados:
        return {l["numero"] for l in leads}
    aceptados = {str(x.get("externalLeadId")) for x in resultados if x.get("result") == "accepted"}
    return {l["numero"] for l in leads if l["id"] in aceptados}


# ---------- main ----------

def main() -> None:
    email = os.environ["PANEL_EMAIL"]
    password = os.environ["PANEL_PASSWORD"]
    token = os.environ["NINJO_TOKEN"]

    enviados = cargar_estado()
    leads = leer_leads(email, password)
    nuevos = sorted((l for l in leads if l["numero"] not in enviados and l["phone_number"]),
                    key=lambda l: l["numero"])

    print(f"Leads en el panel: {len(leads)} | nuevos: {len(nuevos)}")
    if not nuevos:
        return

    for i in range(0, len(nuevos), 100):
        lote = nuevos[i:i + 100]
        ok = enviar_a_ninjo(lote, token)
        enviados |= ok
        guardar_estado(enviados)
        fallidos = [l["numero"] for l in lote if l["numero"] not in ok]
        print(f"Enviados: {sorted(ok)}" + (f" | rechazados: {fallidos}" if fallidos else ""))
        if fallidos:
            sys.exit(1)  # marca la corrida en rojo; se reintentan en la proxima


if __name__ == "__main__":
    main()
