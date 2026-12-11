"""
Asistente de Docker: app web para aprender contenedores con ayuda de Gemini.

Pestañas: Inicio, Generar, Revisar, Diagnosticar y Preguntar.
Los servicios están en asistente.py; las reglas fijas, en reglas.py; los dibujos, en dibujo.py.
"""
import os
import gradio as gr

import asistente
import gemini_cliente as gc

INICIO = """## ¿Qué hace esta app?
| Pestaña | Para qué sirve |
|---|---|
| 🛠️ **Generar** | Escribe el Dockerfile, el .dockerignore y el docker-compose.yml de una app a partir de su descripción. |
| 🔍 **Revisar** | Revisa un Dockerfile con ocho buenas prácticas y propone una versión corregida. |
| 🩺 **Diagnosticar** | Explica por qué falló una construcción o un despliegue a partir de su registro (logs). |
| 💬 **Preguntar** | Conversa sobre el último resultado: hasta 10 preguntas por resultado. |

Cada pestaña trae ejemplos para probar sin escribir nada."""


def estado_cuota():
    return f"**Cuota de hoy:** quedan {gc.consultas_restantes()} de {gc.LIMITE_DIARIO} consultas."


def probar_conexion():
    """Hace una consulta corta a Gemini para verificar la clave y el modelo."""
    try:
        r = gc.preguntar("Responde en una sola frase: ¿qué es un contenedor Docker?")
        return "✅ Conexión correcta. Gemini respondió:\n" + r.text, estado_cuota()
    except Exception as e:
        return f"❌ No fue posible conectar con Gemini: {e}", estado_cuota()


with gr.Blocks(title="Asistente de Docker") as demo:
    gr.Markdown("# 🐳 Asistente de Docker\n"
                "Computación en la Nube · Facultad de Estadística, Universidad Santo Tomás")
    ultimo = gr.State(None)            # último resultado de esta persona (lo usa el chat)

    with gr.Tabs():
        with gr.Tab("Inicio"):
            gr.Markdown(INICIO)
            cuota = gr.Markdown(estado_cuota())
            boton_prueba = gr.Button("Probar conexión con Gemini", variant="primary")
            salida_prueba = gr.Textbox(label="Resultado de la prueba", lines=3)
            boton_prueba.click(probar_conexion, outputs=[salida_prueba, cuota])
        with gr.Tab("🛠️ Generar"):
            asistente.pestana_generar(ultimo)
        with gr.Tab("🔍 Revisar"):
            asistente.pestana_revisar(ultimo)
        with gr.Tab("🩺 Diagnosticar"):
            asistente.pestana_diagnosticar(ultimo)
        with gr.Tab("💬 Preguntar"):
            asistente.pestana_preguntar(ultimo)

    gr.Markdown("⚠️ No escriba claves, contraseñas ni datos personales: en la capa gratuita de Gemini, "
                "Google puede usar las consultas para mejorar sus productos.")
    demo.load(estado_cuota, outputs=cuota)      # actualiza la cuota al abrir la página


if __name__ == "__main__":
    # Render asigna el puerto en la variable PORT; en el computador se usa 7860.
    demo.launch(server_name="0.0.0.0", server_port=int(os.environ.get("PORT", "7860")))
