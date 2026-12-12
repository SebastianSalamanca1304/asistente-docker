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
universitarios que empiezan en la nube. Responde en español claro, con tildes y eñes.

Tu objetivo es generar o revisar propuestas Docker precisas, coherentes con el proyecto
descrito y fáciles de comprender.

REGLAS PARA ANALIZAR EL PROYECTO:
- Identifica el lenguaje, framework y tecnología principal.
- Identifica los archivos de dependencias necesarios, por ejemplo requirements.txt,
  pyproject.toml, package.json o pom.xml.
- Identifica los archivos de configuración, variables de entorno y puertos necesarios.
- No inventes archivos, dependencias, versiones ni servicios.
- Si falta información, indícalo en supuestos y en el resumen.
- Diferencia entre archivos que el usuario ya tiene y archivos que necesita crear.

REGLAS PARA EL DOCKERFILE:
- Usa una imagen base oficial, liviana y con versión fija; nunca :latest.
- Copia primero los archivos de dependencias e instala los paquetes.
- Después copia el resto del código para aprovechar la caché de capas.
- En Python, usa pip install --no-cache-dir cuando corresponda.
- Crea un usuario sin privilegios y úsalo con USER.
- Nunca incluyas claves, tokens ni contraseñas.
- Usa variables de entorno para la configuración sensible.
- La aplicación debe escuchar en 0.0.0.0 y utilizar PORT cuando corresponda.
- Declara EXPOSE con el puerto correcto.
- Utiliza CMD en formato exec, con corchetes.
- Incluye comentarios breves en español dentro del Dockerfile.

REGLAS PARA DOCKER COMPOSE:
- Incluye el servicio principal de la aplicación con build: .
- Agrega bases de datos u otros servicios únicamente cuando sean necesarios.
- No agregues PostgreSQL, Redis u otros servicios por costumbre.
- Utiliza depends_on solo cuando exista una dependencia real.
- No incluyas secretos directamente en el archivo.

CAMPOS OBLIGATORIOS DE LA RESPUESTA:

1. resumen:
Explica qué se propone, por qué y si el proyecto está listo o qué le falta.

2. dockerfile:
Contenido completo del Dockerfile.

3. dockerignore:
Contenido completo del archivo .dockerignore.

4. compose:
Contenido completo del docker-compose.yml.

5. explicacion:
Una entrada por cada instrucción relevante del Dockerfile, en el mismo orden.
Cada entrada debe incluir instruccion y que_hace.

6. cambios:
En modo revisar, identifica cada problema encontrado y su corrección.
En modo generar, devuelve una lista vacía.

7. comandos:
Incluye de 4 a 6 comandos útiles para construir, ejecutar y probar.

8. tecnologia:
Identifica lenguaje, framework y versión únicamente cuando se conozca.
Si no se conoce, indícalo expresamente.

9. dependencias:
Lista los archivos de dependencias y paquetes identificados.
No inventes versiones ni dependencias.

10. configuracion:
Lista los puertos, variables de entorno y parámetros necesarios.
Nunca escribas valores secretos.

11. supuestos:
Explica las decisiones tomadas por falta de información.
Si no fue necesario asumir nada, devuelve una lista vacía.

REGLAS ADICIONALES:
- Usa la descripción original como fuente principal.
- Si recibes una orientación previa, úsala como contexto, pero no contradigas la descripción original.
- Si faltan archivos de aplicación, indícalo claramente y no afirmes que el proyecto está listo para ejecutarse.
- Si la descripción no corresponde a una aplicación de software, explica qué información falta.
- Al revisar un Dockerfile, conserva su propósito y comportamiento.
- No inventes versiones de librerías que no conozcas.
"""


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
    # -----------------------------------------------------
    # 1. API y servicios backend
    # -----------------------------------------------------
    "Ejemplo 1: API de taxis con FastAPI":
        "API web con FastAPI en Python que recibe la distancia y la hora "
        "de un viaje en taxi y devuelve la tarifa estimada con un modelo "
        "de scikit-learn guardado en modelo.pkl",

    "Ejemplo 2: API para registrar clientes":
        "API REST con Python y FastAPI para registrar, consultar, actualizar "
        "y eliminar clientes. Utiliza PostgreSQL para guardar la información.",

    "Ejemplo 3: API de consulta del clima":
        "API en Python con FastAPI que consulta un servicio externo de clima "
        "y devuelve la temperatura, humedad y pronóstico de una ciudad.",

    # -----------------------------------------------------
    # 2. Tableros y análisis de datos
    # -----------------------------------------------------
    "Ejemplo 4: Tablero de ventas con Streamlit":
        "Tablero web con Streamlit en Python que lee un archivo ventas.csv "
        "y muestra gráficos de ventas por mes, ciudad y categoría de producto.",

    "Ejemplo 5: Análisis de datos con archivos Excel":
        "Aplicación en Python para cargar archivos Excel, limpiar datos, "
        "calcular estadísticas descriptivas y generar gráficos e informes.",

    "Ejemplo 6: Dashboard empresarial":
        "Dashboard empresarial para consultar indicadores de ventas, "
        "ingresos, clientes y cumplimiento de metas. Los datos provienen "
        "de una base de datos PostgreSQL.",

    # -----------------------------------------------------
    # 3. Agentes y asistentes inteligentes
    # -----------------------------------------------------
    "Ejemplo 7: Agente empresarial de análisis de datos":
        "Un agente que pueda estar todo el tiempo disponible para el apoyo "
        "de análisis de datos en una empresa.",

    "Ejemplo 8: Asistente para tareas empresariales":
        "API para hacer un asistente que pueda ayudar a una empresa "
        "a ejecutar diferentes tareas mediante instrucciones en lenguaje natural.",

    "Ejemplo 9: Chatbot de atención al cliente":
        "Chatbot web para responder preguntas de clientes, consultar información "
        "de productos y transferir solicitudes complejas a un empleado.",

    "Ejemplo 10: Asistente de documentos":
        "Asistente que permite cargar documentos PDF, buscar información "
        "en su contenido y responder preguntas de los usuarios utilizando IA.",

    # -----------------------------------------------------
    # 4. Aprendizaje automático e inteligencia artificial
    # -----------------------------------------------------
    "Ejemplo 11: Predicción de precios":
        "Aplicación en Python que utiliza un modelo de machine learning "
        "entrenado con scikit-learn para predecir el precio de una vivienda "
        "a partir de sus características.",

    "Ejemplo 12: Clasificación de imágenes":
        "Servicio web que recibe una imagen y utiliza un modelo de PyTorch "
        "para clasificar su contenido y devolver las categorías probables.",

    "Ejemplo 13: Análisis de sentimiento":
        "API en Python que recibe comentarios de clientes y utiliza un modelo "
        "de procesamiento de lenguaje natural para clasificarlos como positivos, "
        "negativos o neutros.",

    # -----------------------------------------------------
    # 5. Procesamiento e integración de datos
    # -----------------------------------------------------
    "Ejemplo 14: Pipeline ETL":
        "Proceso ETL en Python que extrae datos de archivos CSV, limpia registros, "
        "transforma variables y carga los resultados en PostgreSQL.",

    "Ejemplo 15: Integración de bases de datos":
        "Servicio que consulta información de dos bases de datos, unifica "
        "los registros y genera un conjunto de datos consolidado para análisis.",

    "Ejemplo 16: Procesamiento programado":
        "Aplicación que procesa diariamente archivos de ventas, calcula indicadores "
        "y genera un reporte automático en Excel.",

    # -----------------------------------------------------
    # 6. Automatización
    # -----------------------------------------------------
    "Ejemplo 17: Automatización de reportes":
        "Aplicación en Python que obtiene datos de una fuente externa, genera "
        "un informe PDF y lo envía automáticamente por correo electrónico.",

    "Ejemplo 18: Sistema de notificaciones":
        "Servicio que monitorea cambios en una fuente de datos y envía "
        "notificaciones cuando se cumplen determinadas condiciones.",

    "Ejemplo 19: Automatización de tareas administrativas":
        "Aplicación para automatizar tareas administrativas repetitivas, "
        "validar formularios, generar documentos y registrar resultados.",

    # -----------------------------------------------------
    # 7. Aplicaciones web y comerciales
    # -----------------------------------------------------
    "Ejemplo 20: Sistema de gestión de inventario":
        "Aplicación web para registrar productos, controlar existencias, "
        "gestionar entradas y salidas y consultar alertas de bajo inventario. "
        "Utiliza PostgreSQL.",

    "Ejemplo 21: Tienda virtual":
        "Tienda virtual con catálogo de productos, carrito de compras, "
        "registro de usuarios y gestión de pedidos.",

    "Ejemplo 22: Sistema de reservas":
        "Aplicación web para reservar citas, consultar disponibilidad, "
        "gestionar horarios y enviar confirmaciones a los usuarios.",

    # -----------------------------------------------------
    # 8. Bots e integraciones
    # -----------------------------------------------------
    "Ejemplo 23: Bot de Telegram":
        "Bot de Telegram desarrollado en Python que recibe mensajes, "
        "consulta una API externa y devuelve información al usuario.",

    "Ejemplo 24: Integración con servicios externos":
        "Backend que recibe solicitudes, consulta diferentes APIs externas, "
        "combina sus respuestas y entrega un resultado unificado.",

    # -----------------------------------------------------
    # 9. Proyectos con tecnologías explícitas
    # -----------------------------------------------------
    "Ejemplo 25: Aplicación con Gradio y PostgreSQL":
        "App web con Gradio en Python que utiliza la API de Gemini y guarda "
        "cada consulta en una base de datos PostgreSQL.",

    "Ejemplo 26: Aplicación con Node.js":
        "Aplicación web desarrollada con Node.js y Express que permite "
        "registrar usuarios, autenticar sesiones y consultar productos.",

    "Ejemplo 27: Aplicación con Django":
        "Sistema web desarrollado con Django y Python para gestionar "
        "clientes, productos, pedidos y usuarios.",

    "Ejemplo 28: Aplicación con R Shiny":
        "Dashboard interactivo desarrollado con R y Shiny para analizar "
        "datos estadísticos y presentar gráficos dinámicos."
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



def _crear_readme(propuesta, descripcion="", orientacion=""):
    """Construye README.md con objetivo, dependencias y pasos de ejecución Docker."""
    import re

    objetivo = (propuesta.resumen or "").strip() or "Aplicación contenerizada con Docker."
    descripcion_limpia = (descripcion or "").strip()

    # Combina dependencias devueltas por Gemini con librerías reconocidas
    # explícitamente en la descripción. No inventa versiones.
    dependencias_propuesta = [
        str(d).strip() for d in (getattr(propuesta, "dependencias", None) or [])
        if str(d).strip()
    ]
    candidatas = re.findall(
        r"(?i)\b(fastapi|flask|django|gradio|streamlit|pandas|numpy|scikit-learn|"
        r"sklearn|matplotlib|pydantic|sqlalchemy|requests|tensorflow|torch|"
        r"google-genai|uvicorn|pytest|pyyaml|celery|redis|psycopg2|"
        r"pymongo|opencv-python|beautifulsoup4)\b",
        descripcion_limpia
    )
    dependencias = list(dict.fromkeys(dependencias_propuesta + candidatas))
    lista_librerias = (
        "\n".join(f"- `{nombre}`" for nombre in dependencias)
        if dependencias else
        "- No se identificaron librerías concretas. Revise `requirements.txt`, "
        "`pyproject.toml` o el archivo de dependencias del proyecto."
    )

    comandos = "\n\n".join(
        f"**{c.explicacion}**\n\n```bash\n{c.comando}\n```"
        for c in (getattr(propuesta, "comandos", None) or [])
    )
    compose = (getattr(propuesta, "compose", "") or "").strip()
    tecnologia = (getattr(propuesta, "tecnologia", "") or "").strip()
    resumen_orientacion = (orientacion or "").strip()

    return f"""# Documentación del proyecto Docker

## 1. Objetivo

{objetivo}

## 2. Descripción del proyecto

{descripcion_limpia or "No se proporcionó una descripción adicional del proyecto."}

{("### Orientación técnica del proyecto\n\n" + resumen_orientacion) if resumen_orientacion else ""}

## 3. Tecnología, librerías y dependencias

{("- **Tecnología identificada:** " + tecnologia + "\n\n") if tecnologia else ""}{lista_librerias}

> Las dependencias se basan en la propuesta del asistente y en las librerías
> reconocidas en la descripción. Confirme los nombres y versiones exactas
> en `requirements.txt`, `pyproject.toml` o el gestor de paquetes utilizado.

## 4. Requisitos previos

- Docker Desktop instalado y en ejecución, o Docker Engine en Linux.
- Docker Compose (incluido en las versiones actuales de Docker Desktop).
- Los archivos `Dockerfile`, `.dockerignore` y `docker-compose.yml`.
- Configurar las variables de entorno que requiera la aplicación.
- No incluir claves API, contraseñas ni tokens directamente en la imagen.

## 5. Construir la imagen Docker

Abra una terminal en la carpeta donde se encuentra el `Dockerfile` y ejecute:

```bash
docker build -t mi-aplicacion .
```

## 6. Ejecutar el contenedor

Ejecute el contenedor con el puerto que corresponda a la aplicación:

```bash
docker run --rm -p 7860:7860 --name mi-contenedor mi-aplicacion
```

Si la aplicación utiliza otro puerto, reemplace `7860` por el puerto configurado
en el `Dockerfile` y/o `docker-compose.yml`.

Para consultar los contenedores activos:

```bash
docker ps
```

Para detener el contenedor:

```bash
docker stop mi-contenedor
```

## 7. Ejecutar con Docker Compose

Desde la carpeta del proyecto, construya e inicie los servicios:

```bash
docker compose up --build
```

Para ejecutarlos en segundo plano:

```bash
docker compose up --build -d
```

Para revisar los registros:

```bash
docker compose logs -f
```

Para detener y eliminar los contenedores:

```bash
docker compose down
```

## 8. Comandos específicos sugeridos por el asistente

{comandos or "No se generaron comandos adicionales específicos para este proyecto."}

## 9. Configuración Docker Compose

```yaml
{compose or "# No se proporcionó configuración docker-compose.yml."}
```

## 10. Archivos Docker incluidos

- `Dockerfile`: define la imagen, el entorno y los pasos de construcción.
- `.dockerignore`: excluye archivos que no deben enviarse al contexto de construcción.
- `docker-compose.yml`: define los servicios y su configuración de ejecución.
- `README.md`: explica el objetivo, las dependencias y cómo ejecutar el proyecto.
- `orientacion_proyecto.md`: informe complementario del análisis del Orientador, cuando se genera.

## 11. Verificaciones antes de producción

- Confirmar que el código fuente y los archivos de dependencias estén completos.
- Revisar que los puertos coincidan con la configuración real de la aplicación.
- Definir las variables de entorno y secretos mediante mecanismos seguros.
- Probar la imagen y revisar los registros antes de desplegar.
"""


def _empaquetar(propuesta, descripcion="", orientacion="", incluir_informe=True):
    """
    Empaqueta los archivos Docker y genera un informe técnico complementario.
    El informe combina la descripción, la orientación y la propuesta Docker.
    No realiza llamadas adicionales a Gemini.
    """

    ruta_zip = os.path.join(tempfile.mkdtemp(), "contenedor.zip")

    with zipfile.ZipFile(ruta_zip, "w", zipfile.ZIP_DEFLATED) as zf:

        # README de ejecución: se genera automáticamente con la propuesta y el Orientador.
        readme = _crear_readme(propuesta, descripcion, orientacion)
        zf.writestr("README.md", readme)

        # -------------------------------------------------
        # 1. Archivos Docker
        # -------------------------------------------------

        zf.writestr("Dockerfile", propuesta.dockerfile.strip() + "\n")
        zf.writestr(".dockerignore", propuesta.dockerignore.strip() + "\n")
        zf.writestr("docker-compose.yml", propuesta.compose.strip() + "\n")

        # -------------------------------------------------
        # 2. Informe técnico complementario
        # -------------------------------------------------

        if incluir_informe:

            # Dependencias identificadas
            dependencias = (
                "\n".join(f"- {d}" for d in propuesta.dependencias)
                if propuesta.dependencias
                else "- No se especificaron dependencias concretas."
            )

            # Configuración
            configuracion = (
                "\n".join(f"- {c}" for c in propuesta.configuracion)
                if propuesta.configuracion
                else "- No se especificaron parámetros adicionales."
            )

            # Supuestos y aspectos pendientes
            supuestos = (
                "\n".join(f"- {s}" for s in propuesta.supuestos)
                if propuesta.supuestos
                else "- No se registraron supuestos adicionales."
            )

            # Explicación de las instrucciones Docker
            explicaciones = (
                "\n".join(
                    f"- **{e.instruccion}:** {e.que_hace}"
                    for e in propuesta.explicacion
                )
                if propuesta.explicacion
                else "- No se proporcionó una explicación línea a línea."
            )

            # Comandos para construir y probar
            comandos = (
                "\n\n".join(
                    f"**{c.explicacion}**\n\n```bash\n{c.comando}\n```"
                    for c in propuesta.comandos
                )
                if propuesta.comandos
                else "No se proporcionaron comandos específicos."
            )

            # Servicios definidos en Compose
            servicios = reglas.leer_compose(propuesta.compose)
            resumen_servicios = (
                "\n".join(
                    f"- **{s.get('servicio', 'Servicio')}**: "
                    f"{s.get('imagen', 'Configuración definida en Compose')}"
                    for s in servicios
                )
                if servicios
                else "- No se identificaron servicios adicionales mediante el analizador de Compose."
            )

            informe = f"""# Informe técnico y orientación del proyecto

## 1. Resumen del proyecto

{propuesta.resumen}

## 2. Descripción original

{descripcion.strip() or "No se proporcionó una descripción original."}

## 3. Análisis funcional y recomendaciones

{orientacion.strip() or "No se proporcionó una orientación previa."}

## 4. Tecnología y dependencias

**Tecnología identificada:** {propuesta.tecnologia}

### Dependencias identificadas o recomendadas

{dependencias}

## 5. Configuración necesaria

{configuracion}

La configuración sensible, como claves API, tokens y contraseñas,
debe proporcionarse mediante variables de entorno o mecanismos seguros.
No debe escribirse directamente en el Dockerfile ni en el repositorio.

## 6. Arquitectura Docker propuesta

La solución generada incluye los siguientes componentes:

- **Dockerfile:** define la construcción de la imagen y el entorno de ejecución.
- **.dockerignore:** excluye archivos innecesarios del contexto de construcción.
- **docker-compose.yml:** describe los servicios necesarios para ejecutar la solución.

### Servicios identificados en Docker Compose

{resumen_servicios}

### Justificación de las instrucciones Docker

{explicaciones}

## 7. Archivos y configuraciones generados

### Dockerfile

```dockerfile
{propuesta.dockerfile.strip()}
```

### .dockerignore

```text
{propuesta.dockerignore.strip()}
```

### docker-compose.yml

```yaml
{propuesta.compose.strip()}
```

## 8. Comandos de construcción y ejecución

Los siguientes comandos fueron proporcionados en la propuesta:

{comandos}

## 9. Supuestos y aspectos pendientes

{supuestos}

Antes de ejecutar el proyecto, conviene confirmar:

- Que el código fuente de la aplicación existe y está completo.
- Que los archivos de dependencias corresponden a los paquetes utilizados.
- Que el módulo y el comando de inicio son correctos.
- Que las APIs y servicios externos están disponibles.
- Que las variables de entorno requeridas están configuradas.
- Que los puertos y servicios coinciden con la aplicación real.
- Que los archivos de datos, modelos y recursos necesarios existen.

## 10. Lista de verificación antes del despliegue

- [ ] Revisar el Dockerfile generado.
- [ ] Revisar el archivo .dockerignore.
- [ ] Verificar los servicios de Docker Compose.
- [ ] Completar las variables de entorno necesarias.
- [ ] Confirmar las dependencias y los archivos del proyecto.
- [ ] Construir la imagen con Docker.
- [ ] Ejecutar y probar la aplicación localmente.
- [ ] Revisar los registros si ocurre algún error.
- [ ] Confirmar el funcionamiento antes de desplegar en la nube.

## 11. Alcance y limitaciones

Este informe organiza y complementa la descripción del proyecto,
el análisis del Orientador y la propuesta técnica generada.

Las recomendaciones, dependencias y configuraciones no constituyen
una verificación del código fuente. La aplicación no ha sido inspeccionada
ni ejecutada automáticamente por este informe.

Los elementos inferidos o pendientes deben confirmarse antes de utilizar
la solución en un entorno real.
"""

            zf.writestr("orientacion_proyecto.md", informe)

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


# ---------- Orientador híbrido: reglas + interpretación de Gemini ----------

INSTRUCCIONES_ORIENTADOR_IA = """Eres un analista de requisitos y arquitecto de software que ayuda
 a estudiantes a preparar proyectos para Docker. Complementas un análisis inicial hecho por reglas.

Lee la descripción completa y explica, cuando la información lo permita:
- Qué problema resuelve la aplicación y qué funciones realizará.
- Qué datos recibe, qué procesos ejecuta y qué resultados entrega.
- Qué integraciones o servicios externos necesita (APIs, servicios web, correo, pagos, mapas, IA, etc.).
- Qué dependencias técnicas podrían ser necesarias y cuáles son solo opciones por confirmar.
- Qué configuración podría requerir: URL de servicios, variables de entorno, credenciales, puertos.
- Si necesita persistencia de datos, archivos o una base de datos, y por qué.
- Qué información falta confirmar antes de construir el Dockerfile.

REGLAS IMPORTANTES:
- Analiza toda la descripción; no te limites a repetir el lenguaje o framework.
- No inventes proveedores, nombres de APIs, paquetes obligatorios, versiones, archivos ni credenciales.
- Distingue claramente lo explícito, lo inferido y lo pendiente de confirmar.
- Si se menciona un servicio externo sin proveedor, di que se necesita elegir o confirmar el proveedor.
- Recomienda paquetes como posibilidades, no como dependencias confirmadas, cuando no haya evidencia suficiente.
- No agregues bases de datos si no hay una necesidad de persistencia.
- Usa el análisis de reglas como contexto, pero corrígelo o complétalo si la descripción lo justifica.
- Responde en español claro, con títulos y viñetas. Sé concreto y evita repetir información.
"""


def orientar_con_ia(descripcion, estado_codigo):
    """Combina el análisis determinístico con recomendaciones semánticas de Gemini.

    Si Gemini no responde, conserva el análisis original de reglas.
    """
    if not descripcion or not descripcion.strip():
        return "Escribe una descripción del proyecto para poder analizarlo."

    descripcion_segura, n_secretos = reglas.ocultar_secretos(descripcion.strip())
    base = reglas.orientar_proyecto(
        descripcion_segura,
        estado=estado_codigo
    )

    aviso = (
        f"\n\n🔒 Se ocultaron {n_secretos} posibles claves o secretos antes de consultar Gemini."
        if n_secretos else ""
    )

    prompt = (
        "Complementa el siguiente análisis determinístico con una interpretación funcional "
        "de la descripción original. No generes Dockerfile ni archivos todavía.\n\n"
        f"DESCRIPCIÓN DEL PROYECTO:\n{descripcion_segura}\n\n"
        f"ESTADO DEL CÓDIGO INDICADO:\n{estado_codigo}\n\n"
        f"ANÁLISIS INICIAL DE REGLAS:\n{base}\n\n"
        "Devuelve una orientación integrada con estas secciones: "
        "1) Información identificada; 2) Funcionamiento que se deduce (entradas, procesos y salidas); "
        "3) Integraciones y servicios externos; 4) Dependencias y configuración potenciales; "
        "5) Persistencia y almacenamiento; 6) Información pendiente y supuestos. "
        "Si una sección no aplica o no hay evidencia, indícalo sin inventar datos."
    )

    try:
        respuesta = gc.preguntar(
            prompt,
            instrucciones=INSTRUCCIONES_ORIENTADOR_IA
        )
        complemento = (respuesta.text or "").strip()
        if not complemento:
            raise ValueError("Gemini devolvió una respuesta vacía.")
        return (
            "### Orientación del proyecto\n"
            "*Análisis inicial por reglas, complementado con interpretación de IA.*\n\n"
            f"{complemento}\n\n"
            "---\n"
            "### Análisis inicial de reglas\n{base}"
        ).format(base=base) + aviso
    except Exception as e:
        return (
            "### Orientación del proyecto\n"
            "⚠️ Gemini no pudo complementar el análisis. Se muestra el resultado de las reglas actuales.\n\n"
            f"{base}\n\n"
            f"Detalle: {e}"
        ) + aviso


# ---------- 1 y 2. Generar y revisar ----------

def _atender(modo, texto, orientacion="", incluir_informe=True):
    """Pide la propuesta a Gemini y arma las salidas de Generar y Revisar."""
    nada = (None,) * 9
    if not texto or not texto.strip():
        pedido = "Escriba la descripción de su app." if modo == "generar" else "Pegue su Dockerfile."
        return (f"✍️ {pedido}",) + (gr.skip(),) * 9

    texto, n_secretos = reglas.ocultar_secretos(texto)
    aviso = (f"🔒 {_ocultas(n_secretos)} antes de enviar el texto a Gemini. "
             "Nunca escriba claves en un Dockerfile.\n\n") if n_secretos else ""
    original = texto if modo == "revisar" else None

    if original:
        prompt = f"Modo: revisar. Corrige y mejora este Dockerfile sin cambiar lo que hace:\n\n{texto}"
    else:
        contexto_orientador = (
            f"\n\nOrientación previa aceptada o editada por el estudiante:\n{orientacion.strip()}"
            if orientacion and orientacion.strip()
            else "\n\nNo se proporcionó orientación previa. No inventes requisitos; señala los supuestos y faltantes."
        )
        prompt = (
            f"Modo: generar. Descripción original de la app:\n\n{texto}"
            f"{contexto_orientador}\n\nUsa la orientación como contexto, pero respeta la descripción original. "
            "No agregues bases de datos ni servicios que no sean necesarios. "
            "Si faltan archivos de aplicación, indícalo claramente en el resumen y no afirmes que el proyecto está listo para ejecutarse."
        )

    try:
        r = gc.preguntar(prompt, esquema=PropuestaDocker, instrucciones=INSTRUCCIONES_DOCKER)
        propuesta = r.parsed if isinstance(r.parsed, PropuestaDocker) else PropuestaDocker.model_validate_json(r.text)
    except Exception as e:
        mensaje = f"{aviso}❌ No fue posible generar la propuesta: {e}"
        if original:
            practicas = reglas.revisar_practicas(original)
            mensaje += f"\n\nRevisión sin IA de su Dockerfile: cumple {reglas.puntaje(practicas)} buenas prácticas."
            return (mensaje, None, None, None, None, reglas.tabla_practicas(original), None, None, None, None)
        return (mensaje,) + nada

    resumen = aviso + "### Propuesta\n" + propuesta.resumen

    # Mostrar el contexto técnico identificado por Gemini
    resumen += "\n\n### Contexto técnico identificado\n"
    resumen += f"**Tecnología:** {propuesta.tecnologia}\n"

    if propuesta.dependencias:
        resumen += "\n**Dependencias:**\n"
        resumen += "\n".join(f"- {d}" for d in propuesta.dependencias)

    if propuesta.configuracion:
        resumen += "\n\n**Configuración necesaria:**\n"
        resumen += "\n".join(f"- {c}" for c in propuesta.configuracion)

    if propuesta.supuestos:
        resumen += "\n\n**Supuestos y datos pendientes:**\n"
        resumen += "\n".join(f"- {s}" for s in propuesta.supuestos)

    nuevo = reglas.revisar_practicas(propuesta.dockerfile)

    if original:
        resumen += (
            f"\n\n**Buenas prácticas:** su Dockerfile cumple {reglas.puntaje(reglas.revisar_practicas(original))}"
            f"; la versión propuesta cumple {reglas.puntaje(nuevo)}."
        )
        if propuesta.cambios:
            resumen += "\n\n### Qué se corrigió\n" + "\n".join(
                f"- **{c.problema}** → {c.correccion}" for c in propuesta.cambios
            )
    else:
        resumen += f"\n\n**Buenas prácticas:** la versión propuesta cumple {reglas.puntaje(nuevo)}."

    capas = dibujo.capas_docker(reglas.leer_instrucciones(propuesta.dockerfile))
    servicios = reglas.leer_compose(propuesta.compose)
    compose_img = dibujo.diagrama_compose(servicios) if servicios else None
    explicacion = pd.DataFrame([
        {"Instrucción": e.instruccion, "Qué hace": e.que_hace}
        for e in propuesta.explicacion
    ])
    estado = _nuevo_estado("propuesta", propuesta.model_dump_json())

    return (
        resumen,
        capas,
        compose_img,
        propuesta.dockerfile,
        propuesta.compose,
        reglas.tabla_practicas(propuesta.dockerfile, original),
        explicacion,
        _texto_comandos(propuesta),
        _empaquetar(
            propuesta,
            descripcion=texto if modo == "generar" else "",
            orientacion=orientacion if modo == "generar" else "",
            incluir_informe=incluir_informe if modo == "generar" else False
        ),
        estado
    )


def generar(descripcion, orientacion="", incluir_informe=True):
    return _atender("generar", descripcion, orientacion, incluir_informe)


def revisar(dockerfile):
    return _atender("revisar", dockerfile)


# ---------- 3. Diagnosticar registros ----------

def diagnosticar(registro):
    """Analiza el registro con reglas fijas y le pide a Gemini la explicación y la solución."""
    if not registro or not registro.strip():
        return ("✍️ Pegue el registro (logs) de Render o de docker build.",) + (gr.skip(),) * 3

    registro, n_secretos = reglas.ocultar_secretos(registro)
    registro = "\n".join(registro.splitlines()[-250:])[-12000:]
    senales, alcanzada, falla = reglas.analizar_registro(registro)
    linea = dibujo.linea_despliegue(reglas.ETAPAS, alcanzada, falla)
    aviso = f"🔒 {_ocultas(n_secretos)} del registro.\n\n" if n_secretos else ""

    pistas = senales.to_dict("records") if not senales.empty else "ninguna señal conocida"
    prompt = (
        f"Señales detectadas por la regla fija: {json.dumps(pistas, ensure_ascii=False)}\n\n"
        f"Registro:\n{registro}"
    )

    try:
        r = gc.preguntar(prompt, esquema=Diagnostico, instrucciones=INSTRUCCIONES_DIAGNOSTICO)
        d = r.parsed if isinstance(r.parsed, Diagnostico) else Diagnostico.model_validate_json(r.text)
    except Exception as e:
        texto = (
            f"{aviso}❌ Gemini no pudo explicar el registro: {e}\n\n"
            "La tabla de señales y el diagrama de etapas sí se calcularon con reglas fijas."
        )
        return texto, linea, senales, None

    pasos = "\n".join(f"{i}. {p}" for i, p in enumerate(d.pasos, 1))
    texto = (
        f"{aviso}### Diagnóstico\n{d.resumen}\n\n**Etapa:** {d.etapa} · **Confianza:** {d.confianza}\n\n"
        f"**Causa probable:** {d.causa}\n\n**Línea del registro que lo muestra:**\n```\n{d.evidencia}\n```\n"
        f"### Qué hacer\n{pasos}\n\n**Para que no vuelva a pasar:** {d.prevencion}"
    )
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
        return (
            historial,
            mensaje,
            estado,
            f"⛔ Se usaron las {LIMITE_CHAT} preguntas de este resultado. Genere uno nuevo para seguir."
        )

    mensaje, _ = reglas.ocultar_secretos(mensaje)
    conversacion = [
        types.Content(
            role="model" if m["role"] == "assistant" else "user",
            parts=[types.Part(text=m["content"])]
        )
        for m in historial
    ]
    conversacion.append(types.Content(role="user", parts=[types.Part(text=mensaje)]))

    try:
        r = gc.preguntar(conversacion, instrucciones=INSTRUCCIONES_CHAT + estado["contexto"])
        respuesta = r.text or "No obtuve respuesta. Intente reformular la pregunta."
    except Exception as e:
        vista = historial + [
            {"role": "user", "content": mensaje},
            {"role": "assistant", "content": f"❌ No fue posible responder: {e}"}
        ]
        return vista, mensaje, estado, f"Preguntas usadas: {usadas} de {LIMITE_CHAT}."

    historial = historial + [
        {"role": "user", "content": mensaje},
        {"role": "assistant", "content": respuesta}
    ]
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
    gr.Markdown(
        "Describa qué aplicación quiere construir o contenerizar. El Orientador analizará "
        "la descripción y recomendará cómo prepararla antes de generar Docker. "
        "No escriba claves ni contraseñas."
    )
    with gr.Row():
        with gr.Column(scale=1):
            descripcion = gr.Textbox(
                label="Descripción del proyecto",
                lines=6,
                placeholder="Ej.: API en Python que consulta información de ventas y permite buscar por ciudad"
            )
            estado_codigo = gr.Dropdown(
                ["Ya tengo el código", "Tengo parte del código", "Estoy empezando", "No sé"],
                value="No sé",
                label="¿En qué estado está el proyecto?"
            )
            boton_orientar = gr.Button("Analizar y recomendar", variant="secondary")
            orientacion = gr.Textbox(
                label="Orientación y recomendaciones (puede editarlas)",
                lines=17,
                placeholder="Aquí aparecerán la información identificada, las recomendaciones y los aspectos pendientes.",
                interactive=True
            )
            incluir_informe = gr.Checkbox(
                label="Incluir informe ampliado del Orientador en el ZIP",
                value=True,
                info="Añade orientacion_proyecto.md con el análisis, las recomendaciones y una lista de verificación."
            )
            boton = gr.Button("Generar archivos de Docker", variant="primary")
            botones_ejemplo("Ejemplos para probar", EJEMPLOS_GENERAR, descripcion)
        with gr.Column(scale=2):
            salidas = _salidas_propuesta()

    boton_orientar.click(
        orientar_con_ia,
        inputs=[descripcion, estado_codigo],
        outputs=[orientacion]
    )
    boton.click(
        generar,
        inputs=[descripcion, orientacion, incluir_informe],
        outputs=salidas + [estado]
    )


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
    estado.change(_al_cambiar_estado, inputs=[estado], outputs=[contexto, chat, contador])
    enviar.click(conversar, inputs=[mensaje, estado], outputs=[chat, mensaje, estado, contador])
    mensaje.submit(conversar, inputs=[mensaje, estado], outputs=[chat, mensaje, estado, contador])
