"""
Funciones de dibujo: convierten los datos en imágenes PNG con Matplotlib.

Regla de diseño de la app: Gemini describe y la app dibuja.
"""
import tempfile
import textwrap

import matplotlib
matplotlib.use("Agg")                 # dibuja sin pantalla (servidor)
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch

COLORES = ["#17877B", "#4F5FB8", "#F2A93B", "#6B7A89", "#C8443F", "#2E8B57", "#0E2A3A"]
CREAN_CAPA = {"FROM": "#0E2A3A", "RUN": "#4F5FB8", "COPY": "#17877B", "ADD": "#17877B"}


def _guardar(fig):
    """Guarda la figura en un PNG temporal y devuelve su ruta."""
    archivo = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
    fig.savefig(archivo.name, dpi=150, bbox_inches="tight", pad_inches=0.4)   # margen para la etiqueta de Gradio
    plt.close(fig)
    return archivo.name


def capas_docker(instrucciones):
    """
    Dibuja la imagen como una pila de capas: abajo la imagen base, arriba lo último.
    instrucciones: lista de pares (palabra, resto), por ejemplo ("RUN", "pip install ...").
    FROM, RUN, COPY y ADD crean capas; las demás solo configuran la imagen.
    """
    capas = [(p, r) for p, r in instrucciones if p in CREAN_CAPA]
    ajustes = [(p, r) for p, r in instrucciones if p not in CREAN_CAPA]
    alto = max(len(capas), len(ajustes) * 0.55, 3)
    fig, ax = plt.subplots(figsize=(10, 0.75 * alto + 1.3))
    ax.set_xlim(0, 10)
    ax.set_ylim(-0.3, alto + 0.6)
    ax.axis("off")
    for i, (palabra, resto) in enumerate(capas):          # i = 0 es la capa de abajo
        ax.add_patch(FancyBboxPatch((0.1, i + 0.08), 5.9, 0.82, boxstyle="round,pad=0.01,rounding_size=0.08",
                                    fc=CREAN_CAPA[palabra], ec="white", lw=1.5))
        etiqueta = textwrap.shorten(f"{palabra} {resto}", 52, placeholder=" …")
        ax.text(0.3, i + 0.49, f"{i + 1}. {etiqueta}", va="center", color="white", fontsize=9.5,
                fontweight="bold", family="monospace")
    ax.text(3.05, len(capas) + 0.2, "Capas de la imagen (de abajo hacia arriba)", ha="center",
            fontsize=11, fontweight="bold")
    ax.text(6.5, alto + 0.2, "Configuración (no crea capa)", fontsize=11, fontweight="bold")
    for j, (palabra, resto) in enumerate(ajustes):
        y = alto - 0.35 - j * 0.55
        ax.text(6.5, y, textwrap.shorten(f"{palabra} {resto}", 34, placeholder=" …"),
                fontsize=9, family="monospace", color="#0E2A3A",
                bbox=dict(boxstyle="round,pad=0.3", fc="#F2F4F6", ec="#C9D1D8"))
    return _guardar(fig)


def diagrama_compose(servicios):
    """
    Dibuja los servicios de docker-compose.yml como cajas.
    Flechas grises: del navegador a los servicios con puertos publicados.
    Flechas rojas: de cada servicio a los que necesita para arrancar (depends_on).
    """
    n = max(len(servicios), 1)
    fig, ax = plt.subplots(figsize=(max(3.2 * n + 2.5, 7), 3.6))
    ax.set_xlim(0, 3.2 * n + 2.4)
    ax.set_ylim(0, 3.6)
    ax.axis("off")
    ax.add_patch(FancyBboxPatch((0.1, 1.2), 1.6, 1.0, boxstyle="round,pad=0.02,rounding_size=0.12",
                                fc="#F2F4F6", ec="#6B7A89"))
    ax.text(0.9, 1.7, "Navegador\n(usuario)", ha="center", va="center", fontsize=9.5)
    posiciones = {}
    for i, s in enumerate(servicios):
        x = 2.4 + i * 3.2
        posiciones[s["nombre"]] = x
        ax.add_patch(FancyBboxPatch((x, 1.0), 2.6, 1.4, boxstyle="round,pad=0.02,rounding_size=0.15",
                                    fc=COLORES[i % len(COLORES)], ec="none"))
        texto = f"{s['nombre']}\n{textwrap.shorten(s['origen'], 24, placeholder='…')}"
        ax.text(x + 1.3, 1.7, texto, ha="center", va="center", color="white", fontsize=9.5,
                fontweight="bold")
        if s["puertos"]:
            ax.text(x + 1.3, 0.7, "puertos: " + ", ".join(s["puertos"]), ha="center", fontsize=8.5,
                    family="monospace")
            ax.annotate("", xy=(x, 1.7), xytext=(1.7, 1.7),
                        arrowprops=dict(arrowstyle="-|>", color="#B0B8C0", lw=1.2,
                                        connectionstyle=f"arc3,rad={-0.25 if i else 0}"))
    for s in servicios:
        for destino in s["depende_de"]:
            if destino in posiciones and destino != s["nombre"]:
                x1, x2 = posiciones[s["nombre"]] + 1.3, posiciones[destino] + 1.3
                ax.annotate("", xy=(x2, 2.45), xytext=(x1, 2.45),
                            arrowprops=dict(arrowstyle="-|>", color="#C8443F", lw=1.6,
                                            connectionstyle="arc3,rad=-0.4"))
    ax.text(0.1, 3.3, "docker-compose.yml · servicios y conexiones", fontsize=11, fontweight="bold")
    return _guardar(fig)


def linea_despliegue(etapas, alcanzada, falla):
    """
    Dibuja las etapas de un despliegue: verde las superadas, rojo donde falló
    y gris las que no se alcanzaron o no aparecen en el registro.
    """
    fig, ax = plt.subplots(figsize=(11, 2.3))
    ax.set_xlim(0, 11)
    ax.set_ylim(0, 2.3)
    ax.axis("off")
    hasta = falla if falla is not None else alcanzada + 1
    for i, nombre in enumerate(etapas):
        if i == falla:
            color, marca = "#C8443F", "✗"
        elif i < hasta:
            color, marca = "#17877B", "✓"
        else:
            color, marca = "#C9D1D8", "·"
        x = 0.2 + i * 2.2
        ax.add_patch(FancyBboxPatch((x, 0.6), 1.85, 1.0, boxstyle="round,pad=0.02,rounding_size=0.15",
                                    fc=color, ec="none"))
        ax.text(x + 0.925, 1.1, f"{marca}\n{nombre}", ha="center", va="center",
                color="white" if color != "#C9D1D8" else "#4A5560", fontsize=10, fontweight="bold")
        if i < len(etapas) - 1:
            ax.annotate("", xy=(x + 2.18, 1.1), xytext=(x + 1.88, 1.1),
                        arrowprops=dict(arrowstyle="-|>", color="#6B7A89", lw=1.5))
    titulo = ("El despliegue llegó a «En línea»" if falla is None and alcanzada == len(etapas) - 1
              else f"Falla en la etapa «{etapas[falla]}»" if falla is not None
              else "El registro no muestra una falla conocida; el despliegue puede seguir en curso")
    ax.text(0.2, 2.0, titulo, fontsize=11.5, fontweight="bold", color="#0E2A3A")
    return _guardar(fig)
