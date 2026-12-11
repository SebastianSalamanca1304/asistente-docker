"""
Esquemas de respuesta (Pydantic) que se le piden a Gemini.

Gemini no responde texto libre: llena estos campos en formato JSON.
Así la app puede dibujar, armar tablas y crear archivos sin adivinar.
"""
from pydantic import BaseModel


class Explicacion(BaseModel):
    instruccion: str      # línea del Dockerfile propuesto, por ejemplo «RUN pip install ...»
    que_hace: str         # qué hace y por qué está ahí, en una frase


class Cambio(BaseModel):
    problema: str         # qué estaba mal en el Dockerfile original
    correccion: str       # cómo quedó resuelto en la versión propuesta


class Comando(BaseModel):
    comando: str          # comando de terminal (docker build, docker run, docker compose up…)
    explicacion: str      # para qué sirve, en una frase


class PropuestaDocker(BaseModel):
    """Respuesta de los modos «Generar» y «Revisar»."""
    resumen: str                     # 2 o 3 frases: qué contenedor se propone y por qué
    dockerfile: str                  # Dockerfile completo
    dockerignore: str                # contenido del .dockerignore
    compose: str                     # docker-compose.yml completo
    explicacion: list[Explicacion]   # una entrada por instrucción del Dockerfile, en orden
    cambios: list[Cambio]            # solo al revisar; vacío al generar
    comandos: list[Comando]          # de 4 a 6 comandos para construir y probar


class Diagnostico(BaseModel):
    """Respuesta del modo «Diagnosticar registros»."""
    resumen: str          # qué pasó, en una o dos frases sencillas
    etapa: str            # construcción, arranque, puerto, memoria, configuración o sin error
    causa: str            # causa más probable, explicada para alguien que empieza
    evidencia: str        # la línea del registro que lo muestra, copiada tal cual
    pasos: list[str]      # pasos concretos para resolverlo, en orden
    prevencion: str       # cómo evitar que vuelva a pasar
    confianza: str        # alta, media o baja
