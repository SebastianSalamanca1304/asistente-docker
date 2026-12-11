"""
Servicios de la app Asistente de Docker.

1. Generar:      a partir de la descripción de una app, propone Dockerfile, .dockerignore
                 y docker-compose.yml.
2. Revisar:      corrige el Dockerfile de la persona y explica cada cambio.
3. Diagnosticar: lee un registro (log) de Docker o de Render y explica por qué falló.
4. Preguntar:    chat sobre el último resultado, con un máximo de preguntas.

Regla de la app: Gemini propone y explica; las reglas fijas (reglas.py) revisan y la app dibuja.
"""
import json
import os
import tempfile
import zipfile

import gradio as gr
import pandas as pd
from google.genai import types

import dibujo
import gemini_cliente as gc
import reglas
from esquemas import Diagnostico, PropuestaDocker

LIMITE_CHAT = 10                       # preguntas por resultado, para cuidar la cuota gratuita

# ---------- Instrucciones para Gemini (van como system_instruction) ----------

INSTRUCCIONES_DOCKER = """Eres un ingeniero de software experto en Docker que enseña a estudiantes
universitarios que empiezan en la nube. Responde en español claro, con la ortografía completa
del español (tildes y eñes).

Reglas para el Dockerfile que propongas:
- Imagen base oficial, liviana y con versión fija (por ejemplo python:3.11-slim); nunca :latest.
- Copia primero el archivo de dependencias, instálalas y después copia el resto del código
  (así Docker aprovecha la caché de capas).
- pip install con --no-cache-dir.
- Crea un usuario sin privilegios y úsalo con USER.
- Nunca escribas claves, tokens ni contraseñas en el Dockerfile ni en el compose: se pasan como
  variables de entorno al ejecutar (en compose, con env_file: .env).
- La app debe escuchar en 0.0.0.0 y en el puerto de la variable PORT cuando exista; declara EXPOSE.
- CMD en forma exec, con corchetes.
- Comentarios breves en español dentro del Dockerfile, uno por bloque.

docker-compose.yml: incluye el servicio de la app (build: .) y solo agrega otros servicios
(por ejemplo una base de datos) si la descripción los necesita; en ese caso usa depends_on.
explicacion: una entrada por cada instrucción del Dockerfile propuesto, en el mismo orden.
cambios: al revisar, cada problema del Dockerfile original y su corrección; al generar, lista vacía.
comandos: de 4 a 6 comandos para construir, ejecutar y probar (docker build, docker run con -p
y --env-file, docker compose up, docker ps o docker logs).
Si la descripción no es de una aplicación de software, explica en el resumen qué información
falta y propone un Dockerfile mínimo de ejemplo en Python.
No inventes versiones de librerías que no conozcas."""

INSTRUCCIONES_DIAGNOSTICO = """Eres un ingeniero de soporte que ayuda a estudiantes que empiezan a
desplegar contenedores Docker en Render (plataforma como servicio). Responde en español claro,
con la ortografía completa del español (tildes y eñes).

Recibes un registro (log) de construcción o de despliegue y una lista de señales que una regla
fija ya detectó. Con eso:
- resumen: qué pasó, en una o dos frases sin tecnicismos.
- etapa: una de estas palabras: construcción, arranque, puerto, memoria, configuración o sin error.
- causa: la causa más probable, explicada para alguien que empieza.
- evidencia: la línea del registro que lo demuestra, copiada tal cual.
- pasos: de 3 a 6 pasos concretos y en orden para resolverlo (qué archivo abrir, qué cambiar,
  cómo volver a desplegar en Render con «Manual Deploy» → «Deploy latest commit»).
- prevencion: cómo evitar que vuelva a pasar.
- confianza: alta, media o baja, según qué tan claro es el registro.
Si el registro termina en «Your service is live», no hay error: dilo y usa la etapa «sin error».
Si el registro no alcanza para saber la causa, dilo, pide las últimas 30 líneas y usa confianza baja.
No inventes mensajes de error que no estén en el registro."""

INSTRUCCIONES_CHAT = """Eres el mismo asistente de Docker. La persona ya recibió el resultado que
aparece al final (un Dockerfile propuesto o un diagnóstico) y ahora te hace preguntas sobre él.
Responde en español, con la ortografía completa (tildes y eñes), en máximo tres párrafos o una lista corta.
- Basa tus respuestas en el resultado; si propones un cambio, muestra solo las líneas que cambian.
- Si te piden un archivo, entrega un solo bloque de código completo y comentado en español.
- Si la pregunta no tiene relación con Docker, contenedores, despliegue o la nube, responde
  en una frase que solo puedes ayudar con esos temas.
- No inventes mensajes de error, versiones ni datos.

Resultado (JSON):
"""

# ---------- Ejemplos para probar sin escribir nada ----------

EJEMPLOS_GENERAR = {
    "Ejemplo 1: API de taxis con FastAPI":
        "API web con FastAPI en Python que recibe la distancia y la hora de un viaje en taxi y "
        "devuelve la tarifa estimada con un modelo de scikit-learn guardado en modelo.pkl",
    "Ejemplo 2: tablero con Streamlit":
        "Tablero web con Streamlit en Python que lee un archivo ventas.csv y muestra gráficos "
        "de ventas por mes y por ciudad",
    "Ejemplo 3: Gradio con PostgreSQL":
        "App web con Gradio en Python que usa la API de Gemini y guarda cada consulta "
        "en una base de datos PostgreSQL",
}

DOCKERFILE_CON_ERRORES = """FROM python:latest
WORKDIR /app
COPY . .
RUN pip install -r requirements.txt
ENV GEMINI_API_KEY=clave-escrita-en-el-archivo
CMD python app.py"""

REGISTROS_EJEMPLO = {
    "Falta un archivo .py": """==> Building...
#12 pushing layers 4.1s done
#12 DONE 6.3s
==> Deploying...
Traceback (most recent call last):
  File "/app/app.py", line 14, in <module>
    import asesor
ModuleNotFoundError: No module named 'asesor'
==> Exited with status 1""",
    "La app no abre el puerto": """==> Building...
#12 pushing layers 3.8s done
==> Deploying...
==> No open ports detected, continuing to scan...
==> No open ports detected, continuing to scan...
==> Port scan timeout reached, failed to detect open port 10000 from PORT environment variable.""",
    "Versión de librería inexistente": """==> Building...
#9 [4/6] RUN pip install --no-cache-dir -r requirements.txt
#9 2.31 ERROR: Could not find a version that satisfies the requirement gradio==99.0.0
#9 2.31 ERROR: No matching distribution found for gradio==99.0.0
error: failed to solve: process "/bin/sh -c pip install --no-cache-dir -r requirements.txt" did not complete successfully: exit code: 1""",
}

# Dónde correr el mismo contenedor en cada nube (verificado en noviembre de 2026)
TABLA_NUBES = """### ¿Dónde se despliega este contenedor?
| Necesidad | En el curso | Google Cloud | AWS | Azure |
|---|---|---|---|---|
| Contenedor sin administrar servidores | Render (Web Service) | Cloud Run | Amazon ECS Express Mode | Azure Container Apps |
| Guardar las imágenes | Render construye desde GitHub | Artifact Registry | Amazon ECR | Azure Container Registry |
| Orquestar muchos contenedores | — | GKE | Amazon EKS | AKS |"""


# ---------- Ayudas ----------

def _crear_readme(propuesta, descripcion=""):
    """Construye un README.md con el objetivo, dependencias conocidas y pasos de Docker."""
    import re

    objetivo = propuesta.resumen.strip() or "Aplicación contenerizada con Docker."
    # Extrae nombres de librerías mencionadas explícitamente en la descripción.
    candidatas = re.findall(
        r"(?i)\b(fastapi|flask|django|gradio|streamlit|pandas|numpy|scikit-learn|"
        r"sklearn|matplotlib|pydantic|sqlalchemy|requests|tensorflow|torch|"
        r"google-genai|uvicorn|pytest)\b", descripcion
    )
    librerias = list(dict.fromkeys(candidatas))
    lista_librerias = (
        "\n".join(f"- `{nombre}`" for nombre in librerias)
        if librerias else
        "- No se identificaron librerías concretas en la descripción. "
        "Revise `requirements.txt` o los archivos de dependencias del proyecto."
    )
    comandos = "\n\n".join(
        f"**{c.explicacion}**\n\n```bash\n{c.comando}\n```"
        for c in propuesta.comandos
    )
    compose = propuesta.compose.strip()
    return f"""# Proyecto Docker

## Objetivo

{objetivo}

## Descripción

Este proyecto se ejecuta dentro de un contenedor Docker para mantener un entorno
reproducible y facilitar su ejecución en otros equipos.

## Librerías y dependencias

{lista_librerias}

> La lista anterior incluye únicamente librerías reconocidas en la descripción
> proporcionada. Confirme las dependencias y sus versiones en el archivo
> `requirements.txt`, `pyproject.toml` o equivalente.

## Requisitos previos

- Docker Desktop instalado y en ejecución.
- Los archivos `Dockerfile` y `docker-compose.yml` incluidos en este paquete.
- Si la aplicación requiere variables de entorno, configurar sus valores antes
  de iniciar el contenedor. No incluir contraseñas ni claves directamente en la imagen.

## Ejecución con Docker

1. Descomprima el paquete.
2. Abra una terminal en la carpeta que contiene el `Dockerfile`.
3. Construya la imagen:

   ```bash
   docker build -t mi-aplicacion .
   ```
4. Ejecute el contenedor. Ajuste el puerto y las variables de entorno según la aplicación:

   ```bash
   docker run --rm -p 7860:7860 --name mi-contenedor mi-aplicacion
   ```
5. Abra `http://localhost:7860` si la aplicación expone una interfaz web en ese puerto.

## Ejecución con Docker Compose

Desde la carpeta del proyecto ejecute:

```bash
docker compose up --build
```

Para ejecutarlo en segundo plano:

```bash
docker compose up --build -d
```

Para detener y retirar los contenedores:

```bash
docker compose down
```

## Comandos adicionales

{comandos or "Consulte los comandos anteriores para construir y ejecutar el contenedor."}

## Configuración Docker Compose

```yaml
{compose or "# No se proporcionó configuración docker-compose.yml."}
```

## Archivos incluidos

- `Dockerfile`: instrucciones para construir la imagen.
- `.dockerignore`: archivos excluidos del contexto de construcción.
- `docker-compose.yml`: configuración para ejecutar los servicios.
- `README.md`: documentación de propósito, dependencias y ejecución.
"""


def _empaquetar(propuesta, descripcion=""):
    """Escribe los archivos Docker y README.md y los comprime en un .zip."""
    ruta_zip = os.path.join(tempfile.mkdtemp(), "contenedor.zip")
    readme = _crear_readme(propuesta, descripcion)
    with zipfile.ZipFile(ruta_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("Dockerfile", propuesta.dockerfile.strip() + "\n")
        zf.writestr(".dockerignore", propuesta.dockerignore.strip() + "\n")
        zf.writestr("docker-compose.yml", propuesta.compose.strip() + "\n")
        zf.writestr("README.md", readme)
    return ruta_zip


def _texto_comandos(propuesta):
    lineas = ["### Comandos para probarlo en un computador con Docker Desktop"]
    for c in propuesta.comandos:
        lineas += [f"**{c.explicacion}**", f"```bash\n{c.comando}\n```"]
    return "\n".join(lineas) + "\n\n" + TABLA_NUBES


def _ocultas(n):
    return "Se ocultó 1 posible clave" if n == 1 else f"Se ocultaron {n} posibles claves"


def _nuevo_estado(tipo, contenido_json):
    """Memoria del chat: el último resultado y una conversación vacía."""
    return {"tipo": tipo, "contexto": contenido_json, "historial": []}


# ---------- 1 y 2. Generar y revisar ----------

def _atender(modo, texto):
    """Pide la propuesta a Gemini y arma las 10 salidas de las pestañas Generar y Revisar."""
    nada = (None,) * 9
    if not texto or not texto.strip():
        pedido = "Escriba la descripción de su app." if modo == "generar" else "Pegue su Dockerfile."
        return (f"✍️ {pedido}",) + (gr.skip(),) * 9          # no se borra lo que ya había

    texto, n_secretos = reglas.ocultar_secretos(texto)
    aviso = (f"🔒 {_ocultas(n_secretos)} antes de enviar el texto a Gemini. "
             "Nunca escriba claves en un Dockerfile.\n\n") if n_secretos else ""
    original = texto if modo == "revisar" else None
    if original:
        prompt = f"Modo: revisar. Corrige y mejora este Dockerfile sin cambiar lo que hace:\n\n{texto}"
    else:
        prompt = f"Modo: generar. Descripción de la app:\n\n{texto}"

    try:
        r = gc.preguntar(prompt, esquema=PropuestaDocker, instrucciones=INSTRUCCIONES_DOCKER)
        propuesta = r.parsed if isinstance(r.parsed, PropuestaDocker) else PropuestaDocker.model_validate_json(r.text)
    except Exception as e:
        mensaje = f"{aviso}❌ No fue posible generar la propuesta: {e}"
        if original:                   # las reglas fijas funcionan aunque Gemini no responda
            practicas = reglas.revisar_practicas(original)
            mensaje += f"\n\nRevisión sin IA de su Dockerfile: cumple {reglas.puntaje(practicas)} buenas prácticas."
            return (mensaje, None, None, None, None, reglas.tabla_practicas(original), None, None, None, None)
        return (mensaje,) + nada

    resumen = aviso + "### Propuesta\n" + propuesta.resumen
    nuevo = reglas.revisar_practicas(propuesta.dockerfile)
    if original:
        resumen += (f"\n\n**Buenas prácticas:** su Dockerfile cumple {reglas.puntaje(reglas.revisar_practicas(original))}"
                    f"; la versión propuesta cumple {reglas.puntaje(nuevo)}.")
        if propuesta.cambios:
            resumen += "\n\n### Qué se corrigió\n" + "\n".join(
                f"- **{c.problema}** → {c.correccion}" for c in propuesta.cambios)
    else:
        resumen += f"\n\n**Buenas prácticas:** la versión propuesta cumple {reglas.puntaje(nuevo)}."

    capas = dibujo.capas_docker(reglas.leer_instrucciones(propuesta.dockerfile))
    servicios = reglas.leer_compose(propuesta.compose)
    compose_img = dibujo.diagrama_compose(servicios) if servicios else None
    explicacion = pd.DataFrame([{"Instrucción": e.instruccion, "Qué hace": e.que_hace}
                                for e in propuesta.explicacion])
    estado = _nuevo_estado("propuesta", propuesta.model_dump_json())
    return (resumen, capas, compose_img, propuesta.dockerfile, propuesta.compose,
            reglas.tabla_practicas(propuesta.dockerfile, original), explicacion,
            _texto_comandos(propuesta), _empaquetar(propuesta, texto), estado)


def generar(descripcion):
    return _atender("generar", descripcion)


def revisar(dockerfile):
    return _atender("revisar", dockerfile)


# ---------- 3. Diagnosticar registros ----------

def diagnosticar(registro):
    """Analiza el registro con reglas fijas y le pide a Gemini la explicación y la solución."""
    if not registro or not registro.strip():
        return ("✍️ Pegue el registro (logs) de Render o de docker build.",) + (gr.skip(),) * 3
    registro, n_secretos = reglas.ocultar_secretos(registro)
    registro = "\n".join(registro.splitlines()[-250:])[-12000:]     # solo el final del registro
    senales, alcanzada, falla = reglas.analizar_registro(registro)
    linea = dibujo.linea_despliegue(reglas.ETAPAS, alcanzada, falla)
    aviso = f"🔒 {_ocultas(n_secretos)} del registro.\n\n" if n_secretos else ""

    pistas = senales.to_dict("records") if not senales.empty else "ninguna señal conocida"
    prompt = (f"Señales detectadas por la regla fija: {json.dumps(pistas, ensure_ascii=False)}\n\n"
              f"Registro:\n{registro}")
    try:
        r = gc.preguntar(prompt, esquema=Diagnostico, instrucciones=INSTRUCCIONES_DIAGNOSTICO)
        d = r.parsed if isinstance(r.parsed, Diagnostico) else Diagnostico.model_validate_json(r.text)
    except Exception as e:
        texto = (f"{aviso}❌ Gemini no pudo explicar el registro: {e}\n\n"
                 "La tabla de señales y el diagrama de etapas sí se calcularon con reglas fijas.")
        return texto, linea, senales, None

    pasos = "\n".join(f"{i}. {p}" for i, p in enumerate(d.pasos, 1))
    texto = (f"{aviso}### Diagnóstico\n{d.resumen}\n\n**Etapa:** {d.etapa} · **Confianza:** {d.confianza}\n\n"
             f"**Causa probable:** {d.causa}\n\n**Línea del registro que lo muestra:**\n```\n{d.evidencia}\n```\n"
             f"### Qué hacer\n{pasos}\n\n**Para que no vuelva a pasar:** {d.prevencion}")
    return texto, linea, senales, _nuevo_estado("diagnostico", d.model_dump_json())


# ---------- 4. Preguntar sobre el último resultado ----------

def conversar(mensaje, estado):
    """Responde una pregunta sobre el último resultado, con la conversación anterior como contexto."""
    if not estado:
        aviso = [{"role": "assistant", "content": "Primero use Generar, Revisar o Diagnosticar."}]
        return aviso, mensaje, estado, ""
    historial = estado["historial"]
    usadas = sum(1 for m in historial if m["role"] == "user")
    if not mensaje or not mensaje.strip():
        return historial, "", estado, f"Preguntas usadas: {usadas} de {LIMITE_CHAT}."
    if usadas >= LIMITE_CHAT:
        return (historial, mensaje, estado,
                f"⛔ Se usaron las {LIMITE_CHAT} preguntas de este resultado. Genere uno nuevo para seguir.")

    mensaje, _ = reglas.ocultar_secretos(mensaje)
    # La conversación se envía completa: Gemini no recuerda nada entre una consulta y otra
    conversacion = [types.Content(role="model" if m["role"] == "assistant" else "user",
                                  parts=[types.Part(text=m["content"])]) for m in historial]
    conversacion.append(types.Content(role="user", parts=[types.Part(text=mensaje)]))
    try:
        r = gc.preguntar(conversacion, instrucciones=INSTRUCCIONES_CHAT + estado["contexto"])
        respuesta = r.text or "No obtuve respuesta. Intente reformular la pregunta."
    except Exception as e:
        vista = historial + [{"role": "user", "content": mensaje},
                             {"role": "assistant", "content": f"❌ No fue posible responder: {e}"}]
        return vista, mensaje, estado, f"Preguntas usadas: {usadas} de {LIMITE_CHAT}."

    historial = historial + [{"role": "user", "content": mensaje}, {"role": "assistant", "content": respuesta}]
    estado = {**estado, "historial": historial}
    return historial, "", estado, f"Preguntas usadas: {usadas + 1} de {LIMITE_CHAT}."


def contexto_actual(estado):
    """Texto que dice sobre qué resultado se está conversando."""
    if not estado:
        return "Todavía no hay un resultado. Use primero Generar, Revisar o Diagnosticar."
    nombre = "el Dockerfile propuesto" if estado["tipo"] == "propuesta" else "el diagnóstico del registro"
    return f"Conversando sobre **{nombre}** más reciente. Máximo {LIMITE_CHAT} preguntas."


def _al_cambiar_estado(estado):
    """Actualiza el contexto, la conversación y el contador cuando cambia el último resultado."""
    if not estado:
        return contexto_actual(None), [], ""
    usadas = sum(1 for m in estado["historial"] if m["role"] == "user")
    return contexto_actual(estado), estado["historial"], f"Preguntas usadas: {usadas} de {LIMITE_CHAT}."


# ---------- Pestañas ----------

def botones_ejemplo(titulo, ejemplos, caja):
    """Un botón por ejemplo; al hacer clic, el navegador llena la caja sin pasar por el servidor."""
    gr.Markdown(f"**{titulo}** (clic para llenar la caja)")
    for etiqueta, texto in ejemplos.items():
        gr.Button(etiqueta, size="sm").click(None, None, caja, js=f"() => {json.dumps(texto)}")

def _salidas_propuesta():
    """Componentes de resultado comunes a Generar y Revisar."""
    resumen = gr.Markdown()
    capas = gr.Image(label="Capas de la imagen", type="filepath")
    compose_img = gr.Image(label="Servicios de docker-compose", type="filepath")
    with gr.Tabs():
        with gr.Tab("Archivos"):
            dockerfile = gr.Code(label="Dockerfile", language="dockerfile", interactive=False)
            compose = gr.Code(label="docker-compose.yml", language="yaml", interactive=False)
            archivos = gr.File(label="Dockerfile + .dockerignore + docker-compose.yml (.zip)")
        with gr.Tab("Buenas prácticas"):
            practicas = gr.Dataframe(label="Semáforo revisado por reglas fijas (sin IA)", wrap=True)
        with gr.Tab("Línea a línea"):
            explicacion = gr.Dataframe(label="Qué hace cada instrucción", wrap=True,
                                       column_widths=["45%", "55%"])
        with gr.Tab("Comandos y nube"):
            comandos = gr.Markdown()
    return [resumen, capas, compose_img, dockerfile, compose, practicas, explicacion, comandos, archivos]


def pestana_generar(estado):
    gr.Markdown("Describa su app (lenguaje, librerías, qué hace y si usa base de datos) y reciba "
                "sus archivos de Docker. **No escriba claves ni contraseñas.**")
    with gr.Row():
        with gr.Column(scale=1):
            descripcion = gr.Textbox(label="Descripción de la app", lines=8,
                                     placeholder="Ej.: API con FastAPI en Python que devuelve la tarifa de un taxi")
            boton = gr.Button("Generar archivos de Docker", variant="primary")
            botones_ejemplo("Ejemplos para probar", EJEMPLOS_GENERAR, descripcion)
        with gr.Column(scale=2):
            salidas = _salidas_propuesta()
    boton.click(generar, inputs=[descripcion], outputs=salidas + [estado])


def pestana_revisar(estado):
    gr.Markdown("Pegue su Dockerfile: la app revisa ocho buenas prácticas con reglas fijas y Gemini "
                "propone una versión corregida. Las claves que encuentre se ocultan antes de enviarlas.")
    with gr.Row():
        with gr.Column(scale=1):
            dockerfile = gr.Code(label="Su Dockerfile", language="dockerfile", lines=14, interactive=True)
            boton = gr.Button("Revisar Dockerfile", variant="primary")
            botones_ejemplo("Ejemplo para probar", {"Dockerfile con errores": DOCKERFILE_CON_ERRORES}, dockerfile)
        with gr.Column(scale=2):
            salidas = _salidas_propuesta()
    boton.click(revisar, inputs=[dockerfile], outputs=salidas + [estado])


def pestana_diagnosticar(estado):
    gr.Markdown("Pegue el registro (logs) de Render o de `docker build`: las últimas 30 líneas suelen "
                "bastar. Las reglas fijas marcan las señales conocidas y Gemini explica la causa y la solución.")
    with gr.Row():
        with gr.Column(scale=1):
            registro = gr.Textbox(label="Registro (logs)", lines=14,
                                  placeholder="Copie aquí las líneas del registro de Render")
            boton = gr.Button("Diagnosticar", variant="primary")
            botones_ejemplo("Registros de ejemplo", REGISTROS_EJEMPLO, registro)
        with gr.Column(scale=2):
            texto = gr.Markdown()
            linea = gr.Image(label="Hasta dónde llegó el despliegue", type="filepath")
            senales = gr.Dataframe(label="Señales encontradas por reglas fijas (sin IA)", wrap=True,
                                   column_widths=["16%", "44%", "40%"])
    boton.click(diagnosticar, inputs=[registro], outputs=[texto, linea, senales, estado])


def pestana_preguntar(estado):
    contexto = gr.Markdown(contexto_actual(None))
    chat = gr.Chatbot(label="Conversación con el asistente", height=420)
    with gr.Row():
        mensaje = gr.Textbox(show_label=False, scale=4, placeholder="Escriba su pregunta y presione Enter")
        enviar = gr.Button("Enviar", scale=1)
    contador = gr.Markdown()
    gr.Markdown("Ejemplos: «¿Por qué se copia primero requirements.txt?», "
                "«¿Cómo pruebo este contenedor en mi computador?», «¿Qué cambio si uso Cloud Run?».")
    # Cada resultado nuevo empieza una conversación nueva (y cada respuesta actualiza la vista)
    estado.change(_al_cambiar_estado, inputs=[estado], outputs=[contexto, chat, contador])
    enviar.click(conversar, inputs=[mensaje, estado], outputs=[chat, mensaje, estado, contador])
    mensaje.submit(conversar, inputs=[mensaje, estado], outputs=[chat, mensaje, estado, contador])
