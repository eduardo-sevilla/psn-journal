import json
import os
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import pandas as pd
from psnawp_api import PSNAWP
from psnawp_api.models.title_stats import PlatformCategory

# --- CONFIGURACIÓN ---
NPSSO = os.environ.get("PSN_NPSSO")
if not NPSSO:
    raise ValueError("Falta la variable de entorno PSN_NPSSO en GitHub Secrets.")

TZ = ZoneInfo("America/Mexico_City")
DATA_DIR = Path("data")
SNAPSHOT_FILE = DATA_DIR / "snapshot.json"
JOURNAL_FILE = DATA_DIR / "journal.json"
CSV_FILE = DATA_DIR / "journal_resumen.csv"


def formatear_tiempo(minutos: int) -> str:
    horas, mins = divmod(int(minutos), 60)
    if horas == 0:
        return f"{mins} min"
    if mins == 0:
        return f"{horas} hrs"
    return f"{horas} hrs {mins} min"


def cargar_json(ruta: Path, default):
    if ruta.exists():
        with open(ruta, "r", encoding="utf-8") as f:
            return json.load(f)
    return default


def guardar_json(ruta: Path, contenido):
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with open(ruta, "w", encoding="utf-8") as f:
        json.dump(contenido, f, ensure_ascii=False, indent=2)

def fecha_gamer(dt: datetime) -> str:
    dt_local = dt.astimezone(TZ)
    if dt_local.hour < 6:
        return (dt_local - timedelta(days=1)).strftime("%Y-%m-%d")
    return dt_local.strftime("%Y-%m-%d")

def fecha_gamer(dt: datetime) -> str:
    dt_local = dt.astimezone(TZ)
    if dt_local.hour < 6:
        return (dt_local - timedelta(days=1)).strftime("%Y-%m-%d")
    return dt_local.strftime("%Y-%m-%d")


def obtener_trofeos_de_hoy(client, fecha_hoy_str: str) -> dict:
    trofeos_hoy = {}
    try:
        for titulo in client.trophy_titles(limit=20):
            ultima_act = getattr(titulo, "last_updated_datetime", None) or getattr(
                titulo, "last_updated_date_time", None
            )
            if not ultima_act:
                continue
            if fecha_gamer(ultima_act) != fecha_hoy_str:
                continue

            plataforma = next(iter(titulo.title_platform))
            lista_trofeos = []
            for t in client.trophies(
                np_communication_id=titulo.np_communication_id,
                platform=plataforma,
                include_progress=True,
            ):
                fecha_trofeo = getattr(t, "earned_date_time", None) or getattr(
                    t, "earned_datetime", None
                )
                if t.earned and fecha_trofeo:
                    dt_local = fecha_trofeo.astimezone(TZ)
                    if fecha_gamer(dt_local) == fecha_hoy_str:
                        lista_trofeos.append(
                            {
                                "nombre": t.trophy_name,
                                "tipo": t.trophy_type.name.capitalize(),
                                "hora": dt_local.strftime("%H:%M"),
                                "icono": t.trophy_icon_url,
                            }
                        )
            if lista_trofeos:
                trofeos_hoy[titulo.title_name.lower()] = lista_trofeos
    except Exception as e:
        print(f"⚠️ Aviso al leer trofeos: {e}")
    return trofeos_hoy

def exportar_csv(journal: list):
    filas = []
    for dia in journal:
        for s in dia["sesiones"]:
            filas.append(
                {
                    "fecha": dia["fecha"],
                    "juego": s["juego"],
                    "plataforma": s["plataforma"],
                    "tiempo_sesion": s["tiempo_sesion"],
                    "tiempo_total": s["tiempo_total"],
                    "minutos_sesion": s["minutos_sesion"],
                    "minutos_totales": s["minutos_totales"],
                    "play_count_sesion": s.get("play_count_sesion", 0),
                    "play_count_total": s.get("play_count_total", 0),
                    "tipo": s["tipo"],
                    "num_logros": len(s["logros"]),
                    "logros_detalle": " | ".join(
                        f"[{l['tipo']}] {l['nombre']} ({l['hora']})" for l in s["logros"]
                    ),
                }
            )
    if filas:
        pd.DataFrame(filas).to_csv(CSV_FILE, index=False, encoding="utf-8-sig")


def ejecutar_tracker():
    psnawp = PSNAWP(NPSSO)
    client = psnawp.me()

    ahora = datetime.now(TZ)
    # Si corre antes de las 6:00 AM (cron de madrugada o desvelada), cierra el día anterior (t-1)
    if ahora.hour < 6:
        fecha_hoy = (ahora - timedelta(days=1)).strftime("%Y-%m-%d")
    else:
        fecha_hoy = ahora.strftime("%Y-%m-%d")


    snapshot_anterior = cargar_json(SNAPSHOT_FILE, {})
    es_primera_vez = len(snapshot_anterior) == 0

    nuevo_snapshot = {}
    sesiones_hoy = []

    for stat in client.title_stats():
        if stat.category == PlatformCategory.UNKNOWN:
            continue

        minutos_totales = int(stat.play_duration.total_seconds() // 60)
        play_count_total = stat.play_count
        tid = stat.title_id
        plataforma_str = stat.category.name

        nuevo_snapshot[tid] = {
            "nombre": stat.name,
            "plataforma": plataforma_str,
            "minutos_totales": minutos_totales,
            "tiempo_total": formatear_tiempo(minutos_totales),
            "play_count_total": play_count_total,
            "imagen": stat.image_url,
        }

        if not es_primera_vez:
            prev_data = snapshot_anterior.get(tid, {})
            mins_previos = prev_data.get("minutos_totales", 0)
            plays_previos = prev_data.get("play_count_total", play_count_total)

            delta_mins = minutos_totales - mins_previos
            delta_plays = max(0, play_count_total - plays_previos)

            if delta_mins >= 1:
                sesiones_hoy.append(
                    {
                        "title_id": tid,
                        "juego": stat.name,
                        "plataforma": plataforma_str,
                        "imagen": stat.image_url,
                        "minutos_sesion": delta_mins,
                        "tiempo_sesion": formatear_tiempo(delta_mins),
                        "minutos_totales": minutos_totales,
                        "tiempo_total": formatear_tiempo(minutos_totales),
                        "play_count_sesion": delta_plays,
                        "play_count_total": play_count_total,
                        "tipo": "Sesión Normal",
                        "logros": [],
                    }
                )

    guardar_json(SNAPSHOT_FILE, nuevo_snapshot)

    if es_primera_vez:
        guardar_json(JOURNAL_FILE, [])
        print(f"📸 Snapshot inicial guardado con {len(nuevo_snapshot)} juegos.")
        return

    if not sesiones_hoy:
        print(f"📅 [{fecha_hoy}] Snapshot actualizado. Sin minutos nuevos aún.")
        return

    trofeos_hoy = obtener_trofeos_de_hoy(client, fecha_hoy)
    for sesion in sesiones_hoy:
        nombre_key = sesion["juego"].lower()
        if nombre_key in trofeos_hoy:
            sesion["logros"] = trofeos_hoy[nombre_key]
            sesion["tipo"] = "Logros desbloqueados"

    journal = cargar_json(JOURNAL_FILE, [])
    entrada_hoy = next((d for d in journal if d["fecha"] == fecha_hoy), None)

    if entrada_hoy:
        existentes = {s["title_id"]: s for s in entrada_hoy["sesiones"]}
        for nueva in sesiones_hoy:
            if nueva["title_id"] in existentes:
                prev = existentes[nueva["title_id"]]
                prev["minutos_sesion"] += nueva["minutos_sesion"]
                prev["tiempo_sesion"] = formatear_tiempo(prev["minutos_sesion"])
                prev["minutos_totales"] = nueva["minutos_totales"]
                prev["tiempo_total"] = nueva["tiempo_total"]
                prev["play_count_sesion"] = prev.get("play_count_sesion", 0) + nueva["play_count_sesion"]
                prev["play_count_total"] = nueva["play_count_total"]
                if nueva["logros"]:
                    prev["logros"] = nueva["logros"]
                    prev["tipo"] = "Logros desbloqueados"
            else:
                entrada_hoy["sesiones"].append(nueva)
    else:
        journal.insert(0, {"fecha": fecha_hoy, "sesiones": sesiones_hoy})

    guardar_json(JOURNAL_FILE, journal)
    exportar_csv(journal)

    print(f"✅ [{fecha_hoy}] Registro actualizado ({len(sesiones_hoy)} juego(s)):")
    for s in sesiones_hoy:
        print(
            f"  • {s['juego']} ({s['plataforma']}): +{s['tiempo_sesion']} "
            f"(total: {s['tiempo_total']}) | +{s['play_count_sesion']} inicio(s) | {s['tipo']}"
        )


if __name__ == "__main__":
    ejecutar_tracker()
