import difflib
import json
import os
import re
import unicodedata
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
RAW_DIR = DATA_DIR / "raw"
SNAPSHOT_FILE = DATA_DIR / "snapshot.json"
JOURNAL_FILE = DATA_DIR / "journal.json"
PLATINOS_FILE = DATA_DIR / "platinos.json"
CSV_FILE = DATA_DIR / "journal_resumen.csv"
RAW_STATE_FILE = RAW_DIR / "state.json"

ROMANOS = {
    "ii": "2", "iii": "3", "iv": "4", "v": "5",
    "vi": "6", "vii": "7", "viii": "8", "ix": "9", "x": "10",
}


def formatear_tiempo(minutos: int) -> str:
    horas, mins = divmod(int(minutos), 60)
    if horas == 0:
        return f"{mins} min"
    if mins == 0:
        return f"{horas} hrs"
    return f"{horas} hrs {mins} min"


def normalizar_nombre(texto: str) -> str:
    sin_acentos = "".join(
        c for c in unicodedata.normalize("NFKD", texto.lower())
        if not unicodedata.combining(c)
    )
    palabras = re.findall(r"[a-z0-9]+", sin_acentos)
    palabras = [ROMANOS.get(p, p) for p in palabras]
    return "".join(palabras)


def normalizar_plataforma(plat: str) -> str:
    p = plat.upper()
    if "PS5" in p:
        return "PS5"
    if "PS4" in p:
        return "PS4"
    if "PS3" in p:
        return "PS3"
    if "VITA" in p:
        return "PSVITA"
    return p


def buscar_stat_match(nombre_titulo: str, plat_norm: str, stats_por_plat: dict, stats_por_nombre: dict):
    key_nombre = normalizar_nombre(nombre_titulo)
    key_plat = (key_nombre, plat_norm)

    if key_plat in stats_por_plat:
        return stats_por_plat[key_plat]

    if key_nombre in stats_por_nombre:
        return stats_por_nombre[key_nombre]

    nums_objetivo = re.findall(r"\d+", key_nombre)
    mejor_match = None
    mejor_score = 0.0

    for (cand_nombre, cand_plat), stat in stats_por_plat.items():
        if cand_plat != plat_norm:
            continue
        if re.findall(r"\d+", cand_nombre) != nums_objetivo:
            continue

        if min(len(key_nombre), len(cand_nombre)) >= 8 and (
            key_nombre.startswith(cand_nombre) or cand_nombre.startswith(key_nombre)
        ):
            return stat

        score = difflib.SequenceMatcher(None, key_nombre, cand_nombre).ratio()
        if score > mejor_score:
            mejor_score = score
            mejor_match = stat

    if mejor_score >= 0.78:
        return mejor_match

    return None


def cargar_json(ruta: Path, default):
    if ruta.exists():
        with open(ruta, "r", encoding="utf-8") as f:
            return json.load(f)
    return default


def guardar_json(ruta: Path, contenido):
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with open(ruta, "w", encoding="utf-8") as f:
        json.dump(contenido, f, ensure_ascii=False, indent=2)


def append_jsonl(ruta: Path, registro: dict):
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with open(ruta, "a", encoding="utf-8") as f:
        f.write(json.dumps(registro, ensure_ascii=False) + "\n")


def dt_to_iso(dt) -> str | None:
    if not dt:
        return None
    try:
        return dt.astimezone(TZ).isoformat()
    except Exception:
        return str(dt)


def fecha_gamer(dt: datetime) -> str:
    dt_local = dt.astimezone(TZ)
    if dt_local.hour < 5:
        return (dt_local - timedelta(days=1)).strftime("%Y-%m-%d")
    return dt_local.strftime("%Y-%m-%d")


def obtener_trofeos_de_hoy(client, fecha_hoy_str: str) -> tuple[dict, dict]:
    """Devuelve (trofeos_por_juego, progreso_por_juego) de títulos actualizados hoy."""
    trofeos_hoy = {}
    progreso_hoy = {}
    try:
        for titulo in client.trophy_titles(limit=20):
            ultima_act = getattr(titulo, "last_updated_datetime", None) or getattr(
                titulo, "last_updated_date_time", None
            )
            if not ultima_act:
                continue
            if fecha_gamer(ultima_act) != fecha_hoy_str:
                continue

            key_norm = normalizar_nombre(titulo.title_name)
            earned_counts = getattr(titulo, "earned_trophies", None)
            defined_counts = getattr(titulo, "defined_trophies", None)
            progreso_hoy[key_norm] = {
                "progreso_pct": getattr(titulo, "progress", None),
                "earned": {
                    "bronze": getattr(earned_counts, "bronze", 0),
                    "silver": getattr(earned_counts, "silver", 0),
                    "gold": getattr(earned_counts, "gold", 0),
                    "platinum": getattr(earned_counts, "platinum", 0),
                } if earned_counts else None,
                "defined": {
                    "bronze": getattr(defined_counts, "bronze", 0),
                    "silver": getattr(defined_counts, "silver", 0),
                    "gold": getattr(defined_counts, "gold", 0),
                    "platinum": getattr(defined_counts, "platinum", 0),
                } if defined_counts else None,
            }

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
                                "rareza": getattr(t, "trophy_earn_rate", None),
                                "earned_at": dt_local.isoformat(),
                            }
                        )
            if lista_trofeos:
                trofeos_hoy[key_norm] = lista_trofeos
    except Exception as e:
        print(f"⚠️ Aviso al leer trofeos: {e}")
    return trofeos_hoy, progreso_hoy


def registrar_perfil_diario(client, fecha_hoy: str, ahora: datetime, total_juegos: int, state: dict):
    """Guarda 1 foto diaria del perfil de trofeos en data/raw/profile_YYYY.jsonl."""
    if state.get("last_profile_date") == fecha_hoy:
        return

    try:
        summary = client.trophy_summary()
        earned = getattr(summary, "earned_trophies", None)
        foto = {
            "fecha": fecha_hoy,
            "ts": ahora.isoformat(),
            "trophy_level": getattr(summary, "trophy_level", None),
            "level_progress": getattr(summary, "progress", None),
            "tier": getattr(summary, "tier", None),
            "total_juegos_biblioteca": total_juegos,
            "trofeos": {
                "bronze": getattr(earned, "bronze", 0),
                "silver": getattr(earned, "silver", 0),
                "gold": getattr(earned, "gold", 0),
                "platinum": getattr(earned, "platinum", 0),
            } if earned else {},
        }
        profile_file = RAW_DIR / f"profile_{ahora.year}.jsonl"
        append_jsonl(profile_file, foto)
        state["last_profile_date"] = fecha_hoy
        print(f"📊 Foto diaria de perfil guardada en {profile_file.name}")
    except Exception as e:
        print(f"⚠️ Aviso al guardar foto diaria de perfil: {e}")


def registrar_eventos_crudos(
    sesiones_hoy: list,
    trofeos_hoy: dict,
    progreso_hoy: dict,
    nuevo_snapshot: dict,
    ahora: datetime,
    fecha_hoy: str,
    state: dict,
):
    """Agrega 1 línea por juego con actividad en data/raw/events_YYYY.jsonl."""
    if not sesiones_hoy:
        return

    try:
        last_run_iso = state.get("last_run_iso")
        last_run_dt = datetime.fromisoformat(last_run_iso) if last_run_iso else None
        events_file = RAW_DIR / f"events_{ahora.year}.jsonl"

        for s in sesiones_hoy:
            key_norm = normalizar_nombre(s["juego"])
            trofeos_del_dia = trofeos_hoy.get(key_norm, [])

            # Solo incluimos trofeos nuevos desde la corrida anterior (para no duplicar)
            trofeos_nuevos = []
            for t in trofeos_del_dia:
                earned_at = t.get("earned_at")
                if not last_run_dt or not earned_at:
                    trofeos_nuevos.append(t)
                else:
                    try:
                        if datetime.fromisoformat(earned_at) > last_run_dt:
                            trofeos_nuevos.append(t)
                    except Exception:
                        trofeos_nuevos.append(t)

            prog = progreso_hoy.get(key_norm)
            evento = {
                "ts": ahora.isoformat(),
                "fecha_gamer": fecha_hoy,
                "title_id": s["title_id"],
                "juego": s["juego"],
                "plataforma": s["plataforma"],
                "delta_mins": s["minutos_sesion"],
                "mins_totales": s["minutos_totales"],
                "delta_plays": s["play_count_sesion"],
                "play_count_total": s["play_count_total"],
                "last_played": nuevo_snapshot.get(s["title_id"], {}).get("last_played"),
                "progreso_pct": prog["progreso_pct"] if prog else None,
                "trofeos_conteo": prog["earned"] if prog else None,
                "trofeos_nuevos": [
                    {
                        "nombre": t["nombre"],
                        "tipo": t["tipo"],
                        "rareza_en_momento": t.get("rareza"),
                        "earned_at": t.get("earned_at"),
                    }
                    for t in trofeos_nuevos
                ],
            }
            append_jsonl(events_file, evento)

        print(f"🗄️ {len(sesiones_hoy)} evento(s) crudo(s) registrado(s) en {events_file.name}")
    except Exception as e:
        print(f"⚠️ Aviso al guardar eventos crudos: {e}")


def actualizar_platinos(client, nuevo_snapshot: dict):
    platinos_guardados = cargar_json(PLATINOS_FILE, [])
    por_id = {p["np_communication_id"]: p for p in platinos_guardados}

    stats_por_plat = {}
    stats_por_nombre = {}
    for v in nuevo_snapshot.values():
        key_nombre = normalizar_nombre(v["nombre"])
        key_plat = (key_nombre, normalizar_plataforma(v["plataforma"]))

        if key_plat not in stats_por_plat or v["minutos_totales"] > stats_por_plat[key_plat]["minutos_totales"]:
            stats_por_plat[key_plat] = v
        if key_nombre not in stats_por_nombre or v["minutos_totales"] > stats_por_nombre[key_nombre]["minutos_totales"]:
            stats_por_nombre[key_nombre] = v

    hubo_cambios = False

    try:
        for titulo in client.trophy_titles(limit=None):
            earned = getattr(titulo, "earned_trophies", None)
            if not earned or getattr(earned, "platinum", 0) < 1:
                continue

            np_id = titulo.np_communication_id
            plataforma = next(iter(titulo.title_platform))
            plat_norm = normalizar_plataforma(plataforma.name)
            stat_match = buscar_stat_match(
                titulo.title_name, plat_norm, stats_por_plat, stats_por_nombre
            )

            if not stat_match:
                print(f"ℹ️ Sin horas en snapshot para: {titulo.title_name} ({plat_norm})")

            if np_id in por_id:
                if stat_match and por_id[np_id].get("minutos_totales") != stat_match["minutos_totales"]:
                    por_id[np_id]["minutos_totales"] = stat_match["minutos_totales"]
                    por_id[np_id]["tiempo_total"] = stat_match["tiempo_total"]
                    if stat_match.get("imagen"):
                        por_id[np_id]["portada"] = stat_match["imagen"]
                    hubo_cambios = True
                continue

            platino_info = None
            for t in client.trophies(
                np_communication_id=np_id,
                platform=plataforma,
                include_progress=True,
            ):
                if t.earned and t.trophy_type.name.lower() == "platinum":
                    fecha_trofeo = getattr(t, "earned_date_time", None) or getattr(
                        t, "earned_datetime", None
                    )
                    dt_local = fecha_trofeo.astimezone(TZ) if fecha_trofeo else None
                    platino_info = {
                        "np_communication_id": np_id,
                        "juego": titulo.title_name,
                        "plataforma": plataforma.name,
                        "portada": stat_match["imagen"] if stat_match and stat_match.get("imagen") else titulo.title_icon_url,
                        "icono_platino": t.trophy_icon_url,
                        "nombre_platino": t.trophy_name,
                        "descripcion": getattr(t, "trophy_detail", "") or "",
                        "rareza": getattr(t, "trophy_earn_rate", None),
                        "fecha": dt_local.strftime("%Y-%m-%d") if dt_local else "",
                        "fecha_iso": dt_local.isoformat() if dt_local else "",
                        "minutos_totales": stat_match["minutos_totales"] if stat_match else None,
                        "tiempo_total": stat_match["tiempo_total"] if stat_match else None,
                    }
                    break

            if platino_info:
                por_id[np_id] = platino_info
                hubo_cambios = True
                print(f"🏆 Platino registrado: {platino_info['juego']} ({platino_info['fecha']})")

        if hubo_cambios or not PLATINOS_FILE.exists():
            lista = sorted(por_id.values(), key=lambda x: x.get("fecha_iso") or "")
            for idx, p in enumerate(lista, start=1):
                p["numero"] = idx
            lista.reverse()
            guardar_json(PLATINOS_FILE, lista)
            print(f"✨ Vitrina actualizada: {len(lista)} Platino(s) en total.")
    except Exception as e:
        print(f"⚠️ Aviso al actualizar platinos: {e}")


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
    fecha_hoy = fecha_gamer(ahora)

    snapshot_anterior = cargar_json(SNAPSHOT_FILE, {})
    es_primera_vez = len(snapshot_anterior) == 0
    raw_state = cargar_json(RAW_STATE_FILE, {})

    nuevo_snapshot = {}
    sesiones_hoy = []

    for stat in client.title_stats():
        if stat.category == PlatformCategory.UNKNOWN:
            continue

        minutos_totales = int(stat.play_duration.total_seconds() // 60)
        play_count_total = stat.play_count
        tid = stat.title_id
        plataforma_str = stat.category.name
        first_played = dt_to_iso(getattr(stat, "first_played_date_time", None))
        last_played = dt_to_iso(getattr(stat, "last_played_date_time", None))

        if not es_primera_vez:
            prev_data = snapshot_anterior.get(tid, {})
            mins_previos = prev_data.get("minutos_totales", 0)
            plays_previos = prev_data.get("play_count_total", 0)

            delta_mins = minutos_totales - mins_previos
            delta_plays = max(0, play_count_total - plays_previos)

            # Congelamos play_count si aún no caen minutos para que el +1 caiga junto con las horas
            play_count_snapshot = play_count_total if delta_mins >= 1 else plays_previos
        else:
            delta_mins = 0
            delta_plays = 0
            play_count_snapshot = play_count_total

        nuevo_snapshot[tid] = {
            "nombre": stat.name,
            "plataforma": plataforma_str,
            "minutos_totales": minutos_totales,
            "tiempo_total": formatear_tiempo(minutos_totales),
            "play_count_total": play_count_snapshot,
            "imagen": stat.image_url,
            "first_played": first_played,
            "last_played": last_played,
        }

        if not es_primera_vez and delta_mins >= 1:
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
    actualizar_platinos(client, nuevo_snapshot)
    registrar_perfil_diario(client, fecha_hoy, ahora, len(nuevo_snapshot), raw_state)

    if es_primera_vez:
        guardar_json(JOURNAL_FILE, [])
        raw_state["last_run_iso"] = ahora.isoformat()
        guardar_json(RAW_STATE_FILE, raw_state)
        print(f"📸 Snapshot inicial guardado con {len(nuevo_snapshot)} juegos.")
        return

    if not sesiones_hoy:
        raw_state["last_run_iso"] = ahora.isoformat()
        guardar_json(RAW_STATE_FILE, raw_state)
        print(f"📅 [{fecha_hoy}] Snapshot actualizado. Sin minutos nuevos aún.")
        return

    trofeos_hoy, progreso_hoy = obtener_trofeos_de_hoy(client, fecha_hoy)
    registrar_eventos_crudos(
        sesiones_hoy, trofeos_hoy, progreso_hoy, nuevo_snapshot, ahora, fecha_hoy, raw_state
    )

    for sesion in sesiones_hoy:
        nombre_key = normalizar_nombre(sesion["juego"])
        if nombre_key in trofeos_hoy:
            sesion["logros"] = [
                {
                    "nombre": t["nombre"],
                    "tipo": t["tipo"],
                    "hora": t["hora"],
                    "icono": t["icono"],
                }
                for t in trofeos_hoy[nombre_key]
            ]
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

    raw_state["last_run_iso"] = ahora.isoformat()
    guardar_json(RAW_STATE_FILE, raw_state)

    print(f"✅ [{fecha_hoy}] Registro actualizado ({len(sesiones_hoy)} juego(s)):")
    for s in sesiones_hoy:
        print(
            f"  • {s['juego']} ({s['plataforma']}): +{s['tiempo_sesion']} "
            f"(total: {s['tiempo_total']}) | +{s['play_count_sesion']} inicio(s) | {s['tipo']}"
        )


if __name__ == "__main__":
    ejecutar_tracker()
