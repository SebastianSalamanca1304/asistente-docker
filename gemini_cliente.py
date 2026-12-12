"""
Cliente de Gemini de la app Asistente de Docker.

- Lee la clave de la variable de entorno GEMINI_API_KEY (nunca va en el código).
- Usa el modelo gratuito gemini-3.5-flash-lite (se puede cambiar con GEMINI_MODELO).
- Lleva un contador diario de consultas para no agotar la capa gratuita.
- Si Gemini está saturado (error 500 o 503), espera unos segundos y lo intenta una vez más.
"""
import os
import datetime
import threading
import time

from google import genai
from google.genai import errors, types

MODELO = os.environ.get("GEMINI_MODELO", "gemini-3.5-flash-lite")
LIMITE_DIARIO = int(os.environ.get("LIMITE_DIARIO", "50"))   # consultas por día para toda la app

_cliente = None                        # se crea la primera vez que se usa
_bloqueo = threading.Lock()            # evita errores si dos personas consultan a la vez
_contador = {"fecha": None, "usadas": 0}


def _obtener_cliente():
    """Crea el cliente de Gemini una sola vez, con la clave del entorno."""
    global _cliente
    if _cliente is None:
        clave = os.environ.get("d_GEMINI_API_KEY")
        if not clave:
            raise RuntimeError("Falta la variable de entorno GEMINI_API_KEY.")
        _cliente = genai.Client(api_key=clave)
    return _cliente


def _reiniciar_si_cambio_el_dia():
    hoy = datetime.date.today()
    if _contador["fecha"] != hoy:
        _contador["fecha"] = hoy
        _contador["usadas"] = 0


def consultas_restantes():
    """Cuántas consultas le quedan hoy a la app."""
    with _bloqueo:
        _reiniciar_si_cambio_el_dia()
        return max(LIMITE_DIARIO - _contador["usadas"], 0)


def preguntar(contenido, esquema=None, instrucciones=None):
    """
    Envía una consulta a Gemini y devuelve la respuesta completa.

    contenido:      texto del mensaje, o una lista de mensajes (conversación).
    esquema:        clase de Pydantic; si se da, Gemini responde un JSON con esos campos.
    instrucciones:  rol y reglas del servicio; van como system_instruction, que Gemini
                    respeta mejor que si van dentro del mensaje.
    """
    with _bloqueo:
        _reiniciar_si_cambio_el_dia()
        if _contador["usadas"] >= LIMITE_DIARIO:
            raise RuntimeError("Se agotó la cuota diaria de la app. Intenta de nuevo mañana.")
        _contador["usadas"] += 1

    opciones = {}
    if instrucciones:
        opciones["system_instruction"] = instrucciones
    if esquema is not None:
        opciones["response_mime_type"] = "application/json"
        opciones["response_schema"] = esquema
    configuracion = types.GenerateContentConfig(**opciones) if opciones else None

    for intento in (1, 2):
        try:
            return _obtener_cliente().models.generate_content(
                model=MODELO, contents=contenido, config=configuracion
            )
        except errors.ServerError:
            if intento == 2:            # segundo fallo seguido: se avisa al usuario
                raise RuntimeError("Gemini está saturado en este momento. Intenta de nuevo en un minuto.")
            time.sleep(4)               # error 500 o 503: se espera y se reintenta una vez
        except errors.ClientError as e:
            if e.code == 429:
                raise RuntimeError("Se alcanzó el límite de consultas por minuto de Gemini. "
                                   "Espera un minuto e intenta de nuevo.")
            raise
