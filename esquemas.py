
"""
Esquemas de respuesta (Pydantic) que se le piden a Gemini.

Gemini no responde texto libre: llena estos campos en formato JSON.
Así la app puede dibujar, armar tablas y crear archivos sin adivinar.
"""

from pydantic import BaseModel, Field


class Explicacion(BaseModel):
    instruccion: str
    que_hace: str


class Cambio(BaseModel):
    problema: str
    correccion: str


class Comando(BaseModel):
    comando: str
    explicacion: str


class PropuestaDocker(BaseModel):
    """Respuesta estructurada de los modos «Generar» y «Revisar»."""

    # Descripción general de la solución
    resumen: str

    # Archivos Docker
    dockerfile: str
    dockerignore: str
    compose: str

    # Explicación y revisión
    explicacion: list[Explicacion]
    cambios: list[Cambio]
    comandos: list[Comando]

    # Contexto técnico identificado
    tecnologia: str = "No especificada"
    dependencias: list[str] = Field(default_factory=list)
    configuracion: list[str] = Field(default_factory=list)
    supuestos: list[str] = Field(default_factory=list)


class Diagnostico(BaseModel):
    """Respuesta del modo «Diagnosticar registros»."""

    resumen: str
    etapa: str
    causa: str
    evidencia: str
    pasos: list[str]
    prevencion: str
    confianza: str
