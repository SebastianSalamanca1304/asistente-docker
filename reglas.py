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


# ---------- 1B. Orientador inteligente de proyectos Docker (nuevo) ----------

# Catálogo breve y ampliable de recomendaciones. El texto es educativo; Python solo
# selecciona las recomendaciones pertinentes. No se consulta Gemini en esta etapa.
_CATALOGO_ORIENTADOR = {
    "proyecto_existente": (
        "Prioriza adaptar el proyecto existente. No cambies de lenguaje ni framework "
        "sin una necesidad concreta. Identifica su punto de entrada y su archivo real de dependencias."
    ),
    "proyecto_nuevo": (
        "Antes de construir la imagen, desarrolla una aplicación mínima que pueda arrancar. "
        "Docker empaqueta la aplicación; no sustituye su código fuente."
    ),
    "python": (
        "Para Python, utiliza el archivo de dependencias que corresponda al proyecto "
        "(por ejemplo, requirements.txt o pyproject.toml) y confirma cuál es el módulo o archivo de inicio."
    ),
    "framework_api": ("Si el proyecto es una API nueva y no hay tecnología definida, Python con FastAPI es una opción inicial razonable: permite definir rutas y validar datos sin necesitar una interfaz web completa. Es una recomendación provisional, no una obligación; si ya existe código, conserva su tecnología."),
    "framework_datos": ("Si el objetivo principal es explorar datos o presentar indicadores, Python con Streamlit puede simplificar la primera versión. Si se necesita una API independiente, considera FastAPI. La elección depende de la interacción que realmente necesite la aplicación."),
    "framework_web": ("Para una aplicación web nueva, primero distingue si necesitas un tablero de datos, una API o una interfaz web completa. Streamlit puede simplificar tableros; FastAPI o Flask sirven para backend/API; Node.js puede ser adecuado si el proyecto requiere JavaScript en servidor."),
    "node": (
        "Para Node.js, conserva package.json y el archivo de bloqueo existente (package-lock.json, "
        "yarn.lock o pnpm-lock.yaml); instala dependencias antes de copiar el resto del código."
    ),
    "java": (
        "Para Java, identifica el sistema de construcción y el artefacto ejecutable real "
        "(por ejemplo, Maven/Gradle y el JAR); el Dockerfile debe corresponder a ese proceso."
    ),
    "base_datos": (
        "Si la aplicación necesita conservar información estructurada, evalúa una base de datos. "
        "La aplicación y la base de datos pueden ser servicios separados; las credenciales deben "
        "inyectarse mediante variables de entorno y los datos persistentes requieren almacenamiento adecuado."
    ),
    "sin_base_datos": (
        "No agregues una base de datos solo por usar Docker. Si la aplicación no necesita guardar "
        "información entre ejecuciones, comienza sin un servicio de base de datos."
    ),
    "persistencia": (
        "Si hay archivos o datos que deben sobrevivir al reemplazo del contenedor, define dónde "
        "se almacenarán y evalúa un volumen o almacenamiento externo. El sistema de archivos del contenedor es efímero."
    ),
    "secretos": (
        "No incluyas claves, tokens ni contraseñas en el código, Dockerfile o repositorio. "
        "Usa variables de entorno y un archivo .env local excluido mediante .dockerignore."
    ),
    "puerto": (
        "En una aplicación web, identifica el puerto en el que escucha el proceso y asegúrate "
        "de que escuche en 0.0.0.0. La publicación del puerto del contenedor debe corresponder al puerto real."
    ),
    "compose": (
        "Usa Docker Compose cuando la aplicación necesite coordinar dos o más servicios, "
        "por ejemplo una API y una base de datos. Para una aplicación independiente, no es necesario agregar servicios."
    ),
    "local": (
        "Conviene validar primero la construcción y el arranque local con Docker antes de considerar "
        "la configuración específica de una plataforma."
    ),
    "plataforma": (
        "Adapta el arranque y la configuración del contenedor a la plataforma elegida. "
        "No supongas que el puerto, las variables o el comando de inicio son iguales en todos los entornos."
    ),
}




def orientar_proyecto(descripcion, estado="No sé", tipo="No sé",
                      tecnologia="No sé", destino="No sé"):
    """
    Analiza el proyecto y recomienda una arquitectura inicial para Docker.

    Utiliza reglas determinísticas. No consulta Gemini ni inspecciona archivos.
    Distingue información explícita, inferencias y aspectos pendientes.
    """

    import re

    texto = (descripcion or "").strip()
    if not texto:
        return "Escribe una descripción del proyecto para poder analizarlo."

    t = texto.lower()
    identificada = []
    inferencias = []
    recomendaciones = []
    pendientes = []

    def agregar(lista, elemento):
        if elemento not in lista:
            lista.append(elemento)

    def contiene(*terminos):
        return any(x in t for x in terminos)

    # ---------------------------------------------------------
    # 1. Estado del proyecto
    # ---------------------------------------------------------

    if estado == "Ya tengo el código":
        agregar(identificada, "El usuario indica que ya dispone del código fuente.")
        agregar(pendientes, "Verificar el archivo principal, las dependencias y la estructura real del proyecto.")

    elif estado == "Tengo parte del código":
        agregar(identificada, "El proyecto tiene código parcialmente desarrollado.")
        agregar(pendientes, "Identificar los módulos y archivos que todavía faltan.")

    elif estado == "Estoy empezando":
        agregar(identificada, "El proyecto se encuentra en etapa inicial.")
        agregar(inferencias, "Será necesario disponer de una aplicación mínima antes de construir la imagen Docker.")

    else:
        agregar(pendientes, "El estado del código no está confirmado. Verificar si existe una aplicación ejecutable.")

    # ---------------------------------------------------------
    # 2. Reconocimiento de lenguaje y framework
    # ---------------------------------------------------------

    frameworks = [
        ("Streamlit", ["streamlit"]),
        ("FastAPI", ["fastapi"]),
        ("Flask", ["flask"]),
        ("Django", ["django"]),
        ("Gradio", ["gradio"]),
        ("Shiny", ["shiny"]),
        ("Express", ["express"]),
        ("Next.js", ["next.js", "nextjs"]),
        ("React", ["react"]),
        ("Spring Boot", ["spring boot", "springboot"]),
        ("Laravel", ["laravel"]),
    ]

    framework = None

    for nombre, palabras in frameworks:
        if contiene(*palabras):
            framework = nombre
            agregar(identificada, f"Framework identificado: {nombre}.")
            break

    tech = tecnologia

    if tech == "No sé":
        if framework in ["Streamlit", "FastAPI", "Flask", "Django", "Gradio", "Shiny"]:
            tech = "Python"
        elif framework in ["Express", "Next.js", "React"]:
            tech = "Node.js"
        elif framework == "Spring Boot":
            tech = "Java"
        elif framework == "Laravel":
            tech = "PHP"
        elif contiene("python", ".py", "pandas", "numpy"):
            tech = "Python"
        elif contiene("node.js", "nodejs", "javascript", "typescript"):
            tech = "Node.js"
        elif contiene("java", "maven", "gradle"):
            tech = "Java"
        elif contiene("php"):
            tech = "PHP"
        elif contiene("lenguaje r", "shiny", "archivo .r", "rscript"):
            tech = "R"

    if tech not in ("No sé", "Otra tecnología"):
        agregar(identificada, f"Tecnología identificada o seleccionada: {tech}.")
    elif tecnologia == "Otra tecnología":
        agregar(identificada, "El usuario indicó que utiliza otra tecnología.")
        agregar(pendientes, "Precisar el lenguaje, su versión y su sistema de dependencias.")
    else:
        agregar(inferencias, "No se ha podido identificar con suficiente certeza el lenguaje.")
        agregar(pendientes, "Confirmar el lenguaje antes de elegir la imagen base de Docker.")

    # ---------------------------------------------------------
    # 3. Identificación del propósito funcional
    # ---------------------------------------------------------

    if framework == "Streamlit" or contiene(
        "dashboard", "tablero", "panel de indicadores", "tablero web"
    ):
        proposito = "Aplicación de visualización o análisis de datos"
        agregar(identificada, f"Propósito: {proposito}.")

    elif framework in ["FastAPI", "Flask", "Django", "Express", "Spring Boot"]:
        proposito = "API o aplicación backend"
        agregar(identificada, f"Propósito: {proposito}.")

    elif framework in ["Gradio", "Shiny"]:
        proposito = "Aplicación web interactiva"
        agregar(identificada, f"Propósito: {proposito}.")

    elif contiene("api", "endpoint", "servicio rest", "consulta servicios"):
        proposito = "API o servicio backend"
        agregar(identificada, f"Propósito: {proposito}.")

    elif contiene("procesar datos", "analizar datos", "limpiar datos",
                  "transformar datos", "etl", "procesamiento de datos"):
        proposito = "Procesamiento de datos"
        agregar(identificada, f"Propósito: {proposito}.")

    elif contiene("automatizar", "automatización", "automatizacion",
                  "tarea programada", "proceso automático"):
        proposito = "Automatización o proceso ejecutable"
        agregar(identificada, f"Propósito: {proposito}.")

    elif contiene("aplicación web", "app web", "página web", "sitio web"):
        proposito = "Aplicación web"
        agregar(identificada, f"Propósito: {proposito}.")

    else:
        proposito = "No determinado con suficiente precisión"
        agregar(pendientes, "Precisar qué tarea principal debe realizar la aplicación.")

    # ---------------------------------------------------------
    # 4. Reconocimiento de archivos y datos
    # ---------------------------------------------------------

    archivos = re.findall(
        r"[\w./-]+\.(?:csv|xlsx|xls|json|xml|txt|parquet|pkl|joblib|db|sqlite)",
        texto,
        flags=re.IGNORECASE
    )

    if archivos:
        for archivo in dict.fromkeys(archivos):
            agregar(identificada, f"Archivo mencionado: {archivo}.")
    else:
        if contiene("archivo", "datos", "dataset", "base de datos"):
            agregar(pendientes, "Identificar los archivos o fuentes de datos que utilizará la aplicación.")

    if any(x.lower().endswith(".csv") for x in archivos):
        agregar(inferencias, "El proyecto necesita una estrategia de lectura y acceso al archivo CSV.")

        if contiene("subir", "cargar archivo", "carga de archivos", "usuario carga"):
            agregar(inferencias, "El archivo podría ser proporcionado por el usuario durante la ejecución.")
            agregar(recomendaciones,
                    "Si los usuarios cargan archivos, implementar la carga en la aplicación y decidir si deben conservarse.")
        elif contiene("actualiza", "actualización periódica", "diariamente", "cada día"):
            agregar(inferencias, "El archivo podría actualizarse periódicamente.")
            agregar(recomendaciones,
                    "Si el CSV cambia periódicamente, evitar depender de una copia antigua incluida en la imagen. Evaluar un volumen o almacenamiento externo.")
        else:
            agregar(inferencias, "Se puede tratar como un archivo de entrada fijo si forma parte del proyecto.")
            agregar(recomendaciones,
                    "Incluir el CSV en la imagen únicamente si es un archivo fijo, no sensible y necesario para ejecutar la aplicación.")

        agregar(pendientes, "Verificar las columnas, los tipos de datos, la codificación y el separador del CSV.")

    # ---------------------------------------------------------
    # 5. Reglas específicas por framework
    # ---------------------------------------------------------

    if framework == "Streamlit":
        agregar(recomendaciones,
                "Streamlit incorpora su propio servidor web. Para este caso no se necesita agregar FastAPI, Flask ni otro backend independiente.")
        agregar(recomendaciones,
                "Usar el puerto interno 8501 por defecto y configurar el servidor para escuchar en 0.0.0.0.")
        agregar(recomendaciones,
                "El comando habitual es streamlit run <archivo_principal>. El nombre del archivo debe verificarse.")
        agregar(pendientes, "Confirmar el nombre del archivo principal de Streamlit.")

        if contiene(".csv", "excel", "dataset", "datos"):
            agregar(recomendaciones,
                    "Pandas es una opción adecuada para leer y transformar datos tabulares.")
        if contiene("gráfico", "grafico", "gráficos", "graficos", "visualización", "visualizacion"):
            agregar(inferencias,
                    "Plotly es una opción inicial para gráficos interactivos; Matplotlib puede ser suficiente para gráficos estáticos.")
            agregar(pendientes,
                    "Confirmar si se requieren gráficos interactivos y cómo se calcula el indicador de ventas.")

    elif framework == "FastAPI":
        agregar(recomendaciones,
                "FastAPI requiere un servidor ASGI, normalmente Uvicorn. El comando de inicio debe identificar el módulo y el objeto de aplicación reales.")
        agregar(recomendaciones,
                "Configurar el servidor para escuchar en 0.0.0.0 y utilizar un puerto coherente con el entorno.")
        agregar(pendientes, "Confirmar el módulo, el objeto ASGI y el puerto de la API.")

    elif framework == "Flask":
        agregar(recomendaciones,
                "Para producción, utilizar un servidor WSGI apropiado, por ejemplo Gunicorn, en lugar del servidor de desarrollo de Flask.")
        agregar(pendientes, "Confirmar el módulo Flask, el objeto de aplicación y el comando de inicio.")

    elif framework == "Django":
        agregar(recomendaciones,
                "Identificar el módulo WSGI o ASGI, las migraciones y la configuración de archivos estáticos que requiera el proyecto.")
        agregar(pendientes, "Confirmar el módulo de configuración y el comando de producción.")

    elif framework == "Gradio":
        agregar(recomendaciones,
                "Gradio incorpora un servidor web. Configurar la aplicación para escuchar en 0.0.0.0 y utilizar el puerto correspondiente.")
        agregar(pendientes, "Confirmar el archivo principal y el puerto de ejecución.")

    elif framework in ["Express", "Next.js", "React"]:
        agregar(recomendaciones,
                "Conservar package.json y el archivo de bloqueo real. Diferenciar las etapas de construcción y ejecución cuando corresponda.")
        agregar(pendientes, "Confirmar los scripts de construcción y de inicio definidos en package.json.")

    elif framework == "Spring Boot":
        agregar(recomendaciones,
                "Identificar el sistema de construcción y generar o utilizar el artefacto JAR real antes de definir el comando de inicio.")
        agregar(pendientes, "Confirmar Maven o Gradle y la ruta del JAR.")

    # ---------------------------------------------------------
    # 6. Dependencias
    # ---------------------------------------------------------

    if tech == "Python":
        agregar(recomendaciones,
                "Utilizar el archivo real de dependencias del proyecto, como requirements.txt o pyproject.toml. No instalar bibliotecas que no se utilicen.")
        if not contiene("requirements.txt", "pyproject.toml", "pipfile"):
            agregar(pendientes, "Definir y verificar el archivo de dependencias de Python.")

    elif tech == "Node.js":
        agregar(recomendaciones,
                "Conservar package.json y el archivo de bloqueo existente para instalar dependencias reproducibles.")

    elif tech == "Java":
        agregar(recomendaciones,
                "Utilizar el sistema de construcción real del proyecto, como Maven o Gradle.")

    # ---------------------------------------------------------
    # 7. Base de datos y persistencia
    # ---------------------------------------------------------

    menciona_db = contiene(
        "postgres", "postgresql", "mysql", "mariadb", "mongodb",
        "redis", "base de datos", "database"
    )

    niega_db = contiene("sin base de datos", "sin bd", "no necesita base de datos")

    if menciona_db and not niega_db:
        agregar(identificada, "Se menciona explícitamente una base de datos o servicio de almacenamiento.")
        agregar(recomendaciones,
                "Separar la aplicación y la base de datos cuando corresponda. Configurar conexión mediante variables de entorno y persistencia de datos.")
        agregar(recomendaciones,
                "Utilizar Docker Compose si es necesario coordinar varios servicios.")
        agregar(pendientes, "Confirmar motor, versión, credenciales externas y necesidades de persistencia.")

    else:
        agregar(recomendaciones,
                "No agregar una base de datos por defecto. Incorporarla solamente si existe una necesidad real de persistencia.")

    if contiene("subir archivos", "archivos generados", "guardar archivos",
                "guardar imágenes", "guardar imagenes", "documentos"):
        agregar(recomendaciones,
                "Determinar si los archivos deben conservarse después de reemplazar el contenedor. Evaluar volúmenes o almacenamiento externo.")
        agregar(pendientes, "Definir qué archivos deben persistir y durante cuánto tiempo.")

    # ---------------------------------------------------------
    # 8. Seguridad y red
    # ---------------------------------------------------------

    agregar(recomendaciones,
            "No incluir claves, tokens ni contraseñas en el código o en la imagen. Utilizar variables de entorno y excluir .env mediante .dockerignore.")

    if framework:
        agregar(recomendaciones,
                "Comprobar que el puerto declarado en Docker corresponda al puerto real del servidor y que el proceso escuche en 0.0.0.0.")

    agregar(recomendaciones,
            "Utilizar una imagen base oficial con versión fija, instalar dependencias antes de copiar el resto del código y ejecutar con un usuario sin privilegios.")

    # ---------------------------------------------------------
    # 9. Docker Compose y destino
    # ---------------------------------------------------------

    if menciona_db and not niega_db:
        agregar(recomendaciones,
                "Compose puede coordinar la aplicación y la base de datos, incluyendo dependencias, redes y volúmenes.")
    else:
        agregar(recomendaciones,
                "Para una aplicación independiente, un Dockerfile puede ser suficiente. No es obligatorio agregar Docker Compose.")

    if destino == "Docker Desktop local":
        agregar(identificada, "Entorno de ejecución seleccionado: Docker Desktop local.")
    elif destino not in ("No sé", "Sin definir"):
        agregar(identificada, f"Entorno de ejecución seleccionado: {destino}.")
        agregar(recomendaciones,
                "Adaptar las variables, el puerto y el comando de inicio a los requisitos reales de la plataforma.")
    else:
        agregar(inferencias,
                "Se recomienda validar primero la construcción y ejecución local antes de configurar una plataforma específica.")

    # ---------------------------------------------------------
    # 10. Presentación de resultados
    # ---------------------------------------------------------

    lineas = ["## Análisis del proyecto", ""]

    lineas.append("### Información identificada")
    for elemento in identificada:
        lineas.append(f"- {elemento}")

    if inferencias:
        lineas.append("\n### Inferencias y supuestos razonables")
        for elemento in inferencias:
            lineas.append(f"- {elemento}")

    lineas.append("\n### Arquitectura y recomendaciones para Docker")
    for elemento in recomendaciones:
        lineas.append(f"- {elemento}")

    lineas.append("\n### Información pendiente o por verificar")
    if pendientes:
        for elemento in dict.fromkeys(pendientes):
            lineas.append(f"- {elemento}")
    else:
        lineas.append("- No se identificaron pendientes adicionales a partir de la descripción.")

    lineas.append(
        "\n### Alcance del análisis\n"
        "El Orientador aplica reglas sobre la descripción y las opciones seleccionadas. "
        "No inspecciona el código, no comprueba que los archivos existan ni ejecuta Docker. "
        "Las inferencias son recomendaciones provisionales y deben verificarse antes de desplegar."
    )

    return "\n".join(lineas)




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
