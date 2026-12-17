from flask import Flask, render_template, request
from flask_socketio import SocketIO, emit, join_room, leave_room
import threading
import time
import random

app = Flask(__name__)
app.config['SECRET_KEY'] = 'otto_navidad_2026'
socketio = SocketIO(app, cors_allowed_origins="*")

ESTACIONES_BASE = ["piernas", "brazos", "cabeza", "inspeccion"]
GRUPOS = ["Grupo 1", "Grupo 2", "Grupo 3", "Grupo 4"]
MAX_POR_GRUPO = 5
MAX_ESTACIONES_EXTRA = 2
MAX_ESTRATEGIAS = 2
DURACION_TURNO_SEG = 300  # 5 minutos
CLAVE_ADMIN = "USIL2027"

# Definición oficial de las 4 estrategias de operaciones
ESTRATEGIAS_DEF = {
    "poka_yoke": {
        "nombre": "Poka-Yoke",
        "delta_tiempo_pct": 0.0,
        "delta_calidad_pct": 5.0   # 90% -> 95%
    },
    "standard_work": {
        "nombre": "Standard Work",
        "delta_tiempo_pct": -0.20, # -20% tiempo ciclo
        "delta_calidad_pct": -3.0  # -3% calidad
    },
    "5s": {
        "nombre": "5S",
        "delta_tiempo_pct": -0.10, # -10% tiempo ciclo
        "delta_calidad_pct": -5.0  # -5% calidad
    },
    "slp": {
        "nombre": "System Layout Planning",
        "delta_tiempo_pct": -0.10, # -10% tiempo ciclo
        "delta_calidad_pct": -2.0  # -2% calidad
    }
}

# Configuración editable por el Administrador (en segundos)
config_admin = {
    "tiempos_seg": {
        "piernas": 12,      # Tronco + 2 piernas (izq. y der.)
        "brazos": 10,       # Agregar 2 brazos
        "cabeza": 10,       # Agregar cabeza
        "inspeccion": 8     # Inspección final (QC)
    },
    "tasa_llegada_seg": 5   # Llega 1 lote completo cada N segundos
}

colores_operarios = ["#38bdf8", "#f472b6", "#4ade80", "#facc15", "#c084fc"]

def calcular_calidad_efectiva(estrategias_activas):
    calidad = 90.0
    for key in estrategias_activas:
        if key in ESTRATEGIAS_DEF:
            calidad += ESTRATEGIAS_DEF[key]["delta_calidad_pct"]
    return max(50.0, min(99.0, round(calidad, 1)))

def calcular_factor_tiempo(estrategias_activas):
    reduccion = 0.0
    for key in estrategias_activas:
        if key in ESTRATEGIAS_DEF:
            reduccion += ESTRATEGIAS_DEF[key]["delta_tiempo_pct"]
    return max(0.4, round(1.0 + reduccion, 2))

def calcular_ipg(sala):
    transcurrido_seg = max(1, DURACION_TURNO_SEG - sala["restante"])
    minutos = transcurrido_seg / 60.0
    estaciones_activas = 4 + len(sala["estaciones_extra"])
    return round(sala["terminados"] / (minutos * estaciones_activas), 2)

def crear_estado_grupo(nombre, conservar_jugadores=None):
    return {
        "nombre": nombre,
        "jugadores": conservar_jugadores if conservar_jugadores is not None else {},
        "wip": {
            "piernas": 6,
            "brazos": 0,
            "cabeza": 0,
            "inspeccion": 0
        },
        "progreso_est": {e: 0 for e in ESTACIONES_BASE},
        "maquina_activa": {e: False for e in ESTACIONES_BASE},
        "estaciones_extra": [],
        "estrategias": [],  # Lista de claves activas (máx. 2)
        "calidad_pct": 90.0,
        "terminados": 0,
        "defectos": 0,
        "restante": DURACION_TURNO_SEG,
        "ipg": 0.0,
        "corriendo": False,
        "ultimo_evento": "Esperando inicio de turno..."
    }

salas = {g: crear_estado_grupo(g) for g in GRUPOS}

def obtener_resumen_global():
    grupos_data = {}
    for g, s in salas.items():
        s["calidad_pct"] = calcular_calidad_efectiva(s["estrategias"])
        s["ipg"] = calcular_ipg(s) if (s["corriendo"] or s["terminados"] > 0) else 0.0
        grupos_data[g] = {
            "nombre": g,
            "jugadores": s["jugadores"],
            "jugadores_count": len(s["jugadores"]),
            "max_jugadores": MAX_POR_GRUPO,
            "terminados": s["terminados"],
            "defectos": s["defectos"],
            "restante": s["restante"],
            "ipg": s["ipg"],
            "calidad_pct": s["calidad_pct"],
            "corriendo": s["corriendo"],
            "wip": s["wip"],
            "progreso_est": s["progreso_est"],
            "maquina_activa": s["maquina_activa"],
            "estaciones_extra": s["estaciones_extra"],
            "estrategias": s["estrategias"],
            "ultimo_evento": s["ultimo_evento"]
        }
    return {
        "config": config_admin,
        "estrategias_def": ESTRATEGIAS_DEF,
        "grupos": grupos_data
    }

def emitir_actualizacion(grupo):
    socketio.emit("estado_sala", salas[grupo], to=grupo)
    socketio.emit("resumen_global", obtener_resumen_global(), to="lobby")
    socketio.emit("resumen_global", obtener_resumen_global(), to="admin")

def bucle_reloj(nombre_grupo):
    sala = salas[nombre_grupo]
    contador_llegada = 0
    while sala["corriendo"] and sala["restante"] > 0:
        time.sleep(1)
        if not sala["corriendo"]:
            break
        sala["restante"] -= 1
        contador_llegada += 1

        if contador_llegada >= config_admin["tasa_llegada_seg"]:
            contador_llegada = 0
            sala["wip"]["piernas"] += 1

        for e in ESTACIONES_BASE:
            sala["maquina_activa"][e] = False

        sala["ipg"] = calcular_ipg(sala)
        emitir_actualizacion(nombre_grupo)

    if sala["restante"] <= 0:
        sala["corriendo"] = False
        sala["ipg"] = calcular_ipg(sala)
        sala["ultimo_evento"] = f"¡Turno finalizado! IPG: {sala['ipg']} uds/min·est"
        emitir_actualizacion(nombre_grupo)

@app.route("/")
def index():
    return render_template("index.html")

@socketio.on("entrar_lobby")
def on_entrar_lobby():
    join_room("lobby")
    emit("resumen_global", obtener_resumen_global())

@socketio.on("admin_login")
def on_admin_login(data):
    clave = str(data.get("clave", "")).strip()
    if clave == CLAVE_ADMIN:
        join_room("admin")
        emit("admin_login_ok", obtener_resumen_global())
    else:
        emit("admin_login_error", {"msg": "Clave incorrecta."})

@socketio.on("admin_salir")
def on_admin_salir():
    leave_room("admin")

@socketio.on("unirse_grupo")
def on_unirse_grupo(data):
    grupo = data.get("grupo")
    nombre = data.get("nombre", "Operario").strip() or "Operario"
    if grupo not in salas:
        return
    sala = salas[grupo]

    if len(sala["jugadores"]) >= MAX_POR_GRUPO and request.sid not in sala["jugadores"]:
        emit("error_msg", {"msg": f"{grupo} ya está lleno (máx. {MAX_POR_GRUPO} usuarios)."})
        return

    leave_room("lobby")
    join_room(grupo)

    idx = len(sala["jugadores"]) % len(colores_operarios)
    sala["jugadores"][request.sid] = {
        "nombre": nombre,
        "color": colores_operarios[idx],
        "x": 420 + (idx * 25),
        "y": 240 + (idx % 2) * 35,
        "acciones": 0
    }

    emit("unido_grupo_ok", {"sid": request.sid, "grupo": grupo, "estrategias_def": ESTRATEGIAS_DEF})
    emitir_actualizacion(grupo)

@socketio.on("volver_lobby")
def on_volver_lobby(data):
    grupo = data.get("grupo")
    if grupo in salas and request.sid in salas[grupo]["jugadores"]:
        del salas[grupo]["jugadores"][request.sid]
        leave_room(grupo)
        emitir_actualizacion(grupo)
    join_room("lobby")
    emit("resumen_global", obtener_resumen_global(), to="lobby")

@socketio.on("admin_actualizar_tiempo")
def on_admin_tiempo(data):
    est = data.get("estacion")
    seg = int(data.get("segundos", 10))
    if est in config_admin["tiempos_seg"]:
        config_admin["tiempos_seg"][est] = max(2, min(60, seg))
        socketio.emit("resumen_global", obtener_resumen_global(), broadcast=True)

@socketio.on("admin_actualizar_llegada")
def on_admin_llegada(data):
    seg = int(data.get("segundos", 5))
    config_admin["tasa_llegada_seg"] = max(2, min(30, seg))
    socketio.emit("resumen_global", obtener_resumen_global(), broadcast=True)

@socketio.on("admin_iniciar_todos")
def on_admin_iniciar_todos():
    for g in GRUPOS:
        iniciar_sala(g)

@socketio.on("admin_reset_todos")
def on_admin_reset_todos():
    for g in GRUPOS:
        jugadores = salas[g]["jugadores"]
        for j in jugadores.values():
            j["acciones"] = 0
        salas[g] = crear_estado_grupo(g, conservar_jugadores=jugadores)
        salas[g]["ultimo_evento"] = "🔄 Simulación reiniciada por el Administrador."
        emitir_actualizacion(g)

@socketio.on("iniciar_turno")
def on_iniciar_turno(data):
    grupo = data.get("grupo")
    if grupo in salas:
        iniciar_sala(grupo)

def iniciar_sala(grupo):
    sala = salas[grupo]
    if not sala["corriendo"]:
        sala["wip"] = {"piernas": 6, "brazos": 0, "cabeza": 0, "inspeccion": 0}
        sala["progreso_est"] = {e: 0 for e in ESTACIONES_BASE}
        sala["terminados"] = 0
        sala["defectos"] = 0
        sala["restante"] = DURACION_TURNO_SEG
        sala["ipg"] = 0.0
        sala["corriendo"] = True
        sala["ultimo_evento"] = "¡Línea en marcha! Ensambla los Robots Otto."
        t = threading.Thread(target=bucle_reloj, args=(grupo,), daemon=True)
        t.start()
        emitir_actualizacion(grupo)

@socketio.on("mover_jugador")
def on_mover(data):
    grupo = data.get("grupo")
    if grupo in salas and request.sid in salas[grupo]["jugadores"]:
        j = salas[grupo]["jugadores"][request.sid]
        j["x"] = max(60, min(900, data["x"]))
        j["y"] = max(60, min(480, data["y"]))
        socketio.emit("estado_sala", salas[grupo], to=grupo)
        socketio.emit("resumen_global", obtener_resumen_global(), to="admin")

@socketio.on("agregar_estacion_extra")
def on_agregar_estacion(data):
    grupo = data.get("grupo")
    est = data.get("estacion")
    if grupo not in salas or est not in ESTACIONES_BASE:
        return
    sala = salas[grupo]
    if len(sala["estaciones_extra"]) >= MAX_ESTACIONES_EXTRA:
        sala["ultimo_evento"] = "⚠️ Límite: máximo 2 estaciones extra por grupo."
        emitir_actualizacion(grupo)
        return
    sala["estaciones_extra"].append(est)
    sala["ultimo_evento"] = f"🏭 Estación paralela agregada en {est.upper()}."
    sala["ipg"] = calcular_ipg(sala)
    emitir_actualizacion(grupo)

@socketio.on("quitar_estacion_extra")
def on_quitar_estacion(data):
    grupo = data.get("grupo")
    est = data.get("estacion")
    if grupo not in salas or est not in ESTACIONES_BASE:
        return
    sala = salas[grupo]
    if est in sala["estaciones_extra"]:
        sala["estaciones_extra"].remove(est)
        sala["ultimo_evento"] = f"➖ Estación paralela quitada de {est.upper()}."
        sala["ipg"] = calcular_ipg(sala)
        emitir_actualizacion(grupo)

@socketio.on("toggle_estrategia")
def on_toggle_estrategia(data):
    grupo = data.get("grupo")
    key = data.get("estrategia")
    if grupo not in salas or key not in ESTRATEGIAS_DEF:
        return
    sala = salas[grupo]
    if key in sala["estrategias"]:
        sala["estrategias"].remove(key)
        sala["ultimo_evento"] = f"Estrategia desactivada: {ESTRATEGIAS_DEF[key]['nombre']}."
    else:
        if len(sala["estrategias"]) >= MAX_ESTRATEGIAS:
            sala["ultimo_evento"] = "⚠️ Solo puedes tener 2 estrategias activas a la vez."
            emitir_actualizacion(grupo)
            return
        sala["estrategias"].append(key)
        sala["ultimo_evento"] = f"⚡ Estrategia activada: {ESTRATEGIAS_DEF[key]['nombre']}."
    sala["calidad_pct"] = calcular_calidad_efectiva(sala["estrategias"])
    emitir_actualizacion(grupo)

@socketio.on("operar_estacion")
def on_operar(data):
    grupo = data.get("grupo")
    est = data.get("estacion")
    if grupo not in salas or est not in ESTACIONES_BASE:
        return
    sala = salas[grupo]
    if not sala["corriendo"] or request.sid not in sala["jugadores"]:
        return
    if sala["wip"][est] <= 0:
        sala["ultimo_evento"] = f"Sin material en {est.upper()}."
        emitir_actualizacion(grupo)
        return

    # Tiempo efectivo aplicando estrategias activas
    factor_tiempo = calcular_factor_tiempo(sala["estrategias"])
    tiempo_seg = config_admin["tiempos_seg"][est] * factor_tiempo
    extras = sala["estaciones_extra"].count(est)
    avance_base = 340.0 / max(2.0, tiempo_seg)
    avance = avance_base * (1 + extras * 0.75)

    sala["maquina_activa"][est] = True
    sala["progreso_est"][est] += avance
    sala["jugadores"][request.sid]["acciones"] += 1

    if sala["progreso_est"][est] >= 100:
        sala["progreso_est"][est] = 0
        sala["wip"][est] -= 1
        if est == "piernas":
            sala["wip"]["brazos"] += 1
            sala["ultimo_evento"] = "Tronco + 2 piernas → BRAZOS."
        elif est == "brazos":
            sala["wip"]["cabeza"] += 1
            sala["ultimo_evento"] = "Otto con brazos → CABEZA."
        elif est == "cabeza":
            sala["wip"]["inspeccion"] += 1
            sala["ultimo_evento"] = "Otto armado → INSPECCIÓN."
        elif est == "inspeccion":
            calidad = calcular_calidad_efectiva(sala["estrategias"])
            if random.uniform(0, 100) <= calidad:
                sala["terminados"] += 1
                sala["ultimo_evento"] = f"✅ ¡Robot Otto aprobado! (Calidad {calidad}%)"
            else:
                sala["defectos"] += 1
                sala["ultimo_evento"] = f"⚠️ Defecto en QC (Calidad {calidad}%)"
        socketio.emit("flujo_pieza", {"desde": est}, to=grupo)

    sala["ipg"] = calcular_ipg(sala)
    emitir_actualizacion(grupo)

@socketio.on("disconnect")
def on_disconnect():
    for g, sala in salas.items():
        if request.sid in sala["jugadores"]:
            del sala["jugadores"][request.sid]
            emitir_actualizacion(g)

if __name__ == "__main__":
    socketio.run(app, host="0.0.0.0", port=5000, debug=True, allow_unsafe_werkzeug=True)