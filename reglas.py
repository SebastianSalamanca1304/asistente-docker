"""
Reglas fijas de la app (sin inteligencia artificial).

- Oculta claves y tokens antes de enviar un texto a Gemini.
- Lee un Dockerfile y revisa ocho buenas prácticas.
- Lee un docker-compose.yml para dibujarlo.
- Busca en los registros (logs) de Docker o de Render las señales de error más comunes
  y averigua hasta qué etapa llegó el despliegue.

Estas reglas siempre dan el mismo resultado: sirven para comprobar lo que dice Gemini.
"""
import re

import pandas as pd
import yaml

# ---------- 1. Claves y tokens ----------

_PATRONES_SECRETOS = [
    r"AIza[0-9A-Za-z_\-]{20,}",            # claves antiguas de Google
    r"AQ\.[0-9A-Za-z_\-\.]{20,}",          # claves nuevas de Google AI Studio
    r"github_pat_[0-9A-Za-z_]{20,}",       # tokens de grano fino de GitHub
    r"gh[pousr]_[0-9A-Za-z]{20,}",         # otros tokens de GitHub
    r"hf_[0-9A-Za-z]{20,}",                # Hugging Face
    r"sk-[0-9A-Za-z_\-]{20,}",             # OpenAI y similares
]
_ASIGNACION_SECRETA = re.compile(
    r"((?:ENV|ARG)\s+\w*(?:KEY|TOKEN|SECRET|PASSWORD|PASS)\w*\s*[= ]\s*)(\S+)", re.IGNORECASE)


def ocultar_secretos(texto):
    """Reemplaza claves y valores secretos por *** y cuenta cuántos encontró."""
    encontrados = 0
    for patron in _PATRONES_SECRETOS:
        texto, n = re.subn(patron, "***", texto)
        encontrados += n
    nuevos = []                        # valores asignados a variables secretas que aún no se ocultaron
    def _tapar(m):
        if m.group(2) != "***":
            nuevos.append(m.group(2))
        return m.group(1) + "***"
    texto = _ASIGNACION_SECRETA.sub(_tapar, texto)
    return texto, encontrados + len(nuevos)


# ---------- 2. Dockerfile ----------

def leer_instrucciones(dockerfile):
    """Convierte el Dockerfile en pares (INSTRUCCIÓN, resto); une líneas cortadas con «\\»."""
    texto = re.sub(r"\\\s*\n", " ", dockerfile or "")
    pares = []
    for linea in texto.splitlines():
        linea = linea.strip()
        if not linea or linea.startswith("#"):
            continue
        palabra, _, resto = linea.partition(" ")
        pares.append((palabra.upper(), " ".join(resto.split())))
    return pares


def revisar_practicas(dockerfile):
    """
    Revisa ocho buenas prácticas. Devuelve una lista de (práctica, estado),
    con estado ✅ (cumple), ❌ (no cumple) o ➖ (no aplica).
    """
    pares = leer_instrucciones(dockerfile)
    if not pares:
        return []
    desde = [r for p, r in pares if p == "FROM"]
    base = desde[-1].split()[0] if desde else ""
    copias = [r for p, r in pares if p in ("COPY", "ADD")]
    pip = [r for p, r in pares if p == "RUN" and "pip install" in r]
    usuarios = [r for p, r in pares if p == "USER"]
    arranque = [r for p, r in pares if p in ("CMD", "ENTRYPOINT")]
    secretos = [r for p, r in pares if p in ("ENV", "ARG")
                and re.search(r"(KEY|TOKEN|SECRET|PASSWORD|PASS)\w*\s*[= ]\s*\S+", r, re.IGNORECASE)]

    def marca(condicion):
        return "✅" if condicion else "❌"

    # ¿Se copian las dependencias antes que todo el código?
    pos_todo = next((i for i, c in enumerate(copias) if c.split()[0] in (".", "./")), None)
    pos_dep = next((i for i, c in enumerate(copias)
                    if re.search(r"requirements|package(-lock)?\.json|pyproject|Pipfile", c)), None)
    orden = "➖" if pos_todo is None else marca(pos_dep is not None and pos_dep < pos_todo)

    return [
        ("Imagen base con versión fija (no :latest)", marca(":" in base and not base.endswith(":latest"))),
        ("Imagen base liviana (slim, alpine o distroless)", marca(re.search(r"slim|alpine|distroless", base))),
        ("Dependencias antes que el código (caché de capas)", orden),
        ("pip sin caché (--no-cache-dir)", "➖" if not pip else marca(all("--no-cache-dir" in r for r in pip))),
        ("Usuario sin privilegios (USER distinto de root)", marca(usuarios and usuarios[-1] not in ("root", "0"))),
        ("Sin claves ni contraseñas escritas en el archivo", marca(not secretos)),
        ("Puerto declarado con EXPOSE", marca(any(p == "EXPOSE" for p, _ in pares))),
        ("Arranque en forma exec (CMD con corchetes)", marca(arranque and arranque[-1].startswith("["))),
    ]


def puntaje(practicas):
    """Cuántas prácticas se cumplen, sin contar las que no aplican: «6 de 8»."""
    aplican = [e for _, e in practicas if e != "➖"]
    return f"{sum(e == '✅' for e in aplican)} de {len(aplican)}"


def tabla_practicas(propuesto, original=None):
    """Semáforo de buenas prácticas; si hay Dockerfile original, lo compara con el propuesto."""
    nuevo = revisar_practicas(propuesto)
    if not nuevo:
        return pd.DataFrame()
    tabla = pd.DataFrame({"Práctica": [p for p, _ in nuevo], "Versión propuesta": [e for _, e in nuevo]})
    if original:
        viejo = dict(revisar_practicas(original))
        tabla.insert(1, "Su Dockerfile", [viejo.get(p, "➖") for p, _ in nuevo])
    return tabla


# ---------- 3. docker-compose.yml ----------

def leer_compose(texto):
    """Extrae nombre, origen, puertos y dependencias de cada servicio del compose."""
    try:
        datos = yaml.safe_load(texto) or {}
        servicios = []
        for nombre, conf in (datos.get("services") or {}).items():
            conf = conf or {}
            origen = conf.get("image") or "build: " + str(conf.get("build", "."))
            depende = conf.get("depends_on") or []
            if isinstance(depende, dict):          # forma larga: depends_on: {db: {condition: ...}}
                depende = list(depende)
            servicios.append({"nombre": str(nombre), "origen": str(origen),
                              "puertos": [str(p) for p in conf.get("ports", [])],
                              "depende_de": [str(d) for d in depende]})
        return servicios
    except Exception:
        return []              # si el YAML no se puede leer, simplemente no se dibuja


# ---------- 4. Registros (logs) de Docker y de Render ----------

ETAPAS = ["Construcción", "Imagen lista", "Arranque", "App escuchando", "En línea"]

# Marcas de avance: si aparecen, el despliegue llegó por lo menos a esa etapa
_AVANCE = [
    (1, r"pushing layers|exporting to image|naming to|Uploading build|Build successful"),
    (2, r"==> Deploying|Deploying\.\.\.|==> Running|Starting service"),
    (3, r"Running on local URL|Uvicorn running|Listening on|Serving Flask|Booting worker|Started server"),
    (4, r"Your service is live|Available at your primary URL"),
]

# (patrón, etapa donde falla, qué significa)
SENALES = [
    (r"failed to read dockerfile|Dockerfile: no such file|open Dockerfile",
     0, "Render no encontró el Dockerfile: revisar que se llame exactamente «Dockerfile», sin extensión."),
    (r"No matching distribution found for (\S+)|Could not find a version that satisfies",
     0, "pip no encontró una librería o la versión pedida: revisar requirements.txt."),
    (r"ResolutionImpossible|conflicting dependencies",
     0, "Las versiones de requirements.txt chocan entre sí."),
    (r"COPY failed|failed to compute cache key|\"/[^\"]+\": not found",
     0, "El Dockerfile intenta copiar un archivo que no está en el repositorio."),
    (r"ModuleNotFoundError: No module named '([^']+)'",
     2, "Python no encuentra un módulo: falta un archivo .py en el repositorio o una librería en requirements.txt."),
    (r"SyntaxError|IndentationError",
     2, "Un archivo .py tiene un error de escritura (se copió incompleto o con sangría equivocada)."),
    (r"Falta la variable de entorno (\w+)|KeyError: '(\w+)'",
     2, "Falta una variable de entorno en Render (Environment)."),
    (r"Exited with status (\d+)",
     2, "El programa se cerró al arrancar; el error suele estar unas líneas más arriba."),
    (r"Permission denied",
     2, "El usuario del contenedor no tiene permiso sobre un archivo o carpeta."),
    (r"No open ports detected",
     3, "La app todavía no abre el puerto que Render espera (si dura más de unos minutos, es un problema)."),
    (r"Port scan timeout",
     3, "La app nunca abrió el puerto: debe escuchar en 0.0.0.0 y en el puerto de la variable PORT."),
    (r"Out of memory|used over 512|OOMKilled",
     3, "La app usó más de los 512 MB de memoria del plan gratuito."),
    (r"RESOURCE_EXHAUSTED|429 Too Many Requests|límite de consultas",
     4, "Gemini respondió que se alcanzó el límite de consultas: esperar un minuto."),
]


def analizar_registro(registro):
    """
    Busca las señales conocidas en el registro.
    Devuelve (tabla de señales, etapa alcanzada, etapa con falla o None).
    """
    lineas = (registro or "").splitlines()
    alcanzada = 0
    for etapa, patron in _AVANCE:
        if re.search(patron, registro or "", re.IGNORECASE):
            alcanzada = max(alcanzada, etapa)
    filas, falla = [], None
    for patron, etapa, significado in SENALES:
        for linea in lineas:
            if re.search(patron, linea, re.IGNORECASE):
                filas.append({"Etapa": ETAPAS[etapa], "Línea del registro": linea.strip()[:160],
                              "Qué significa": significado})
                if etapa < 4 and (falla is None or etapa < falla):
                    falla = etapa
                break                      # basta con la primera línea de cada señal
    if alcanzada == 4:
        falla = None                       # el servicio quedó en línea
    elif falla is not None:
        alcanzada = min(alcanzada, falla)
    tabla = pd.DataFrame(filas, columns=["Etapa", "Línea del registro", "Qué significa"])
    return tabla, alcanzada, falla
