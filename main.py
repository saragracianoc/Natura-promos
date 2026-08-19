"""
Orquestador del pipeline de promociones de Natura. Funciona en dos pasos
para que puedas elegir a mano que productos destacar en el estado:

    python main.py             -> solo scrapea la tienda y guarda el CSV.
                                   Revisa/edita productos_promo.csv (borra las
                                   filas de los productos que NO quieres usar)
                                   y despues corre el paso 2.

    python main.py --generar   -> NO vuelve a scrapear. Toma el CSV tal como
                                   quedo (ya editado por ti) y genera una
                                   SESION ROTADA: imagenes de estado + copies
                                   para una seleccion al azar de productos
                                   que no se hayan usado en sesiones
                                   anteriores del ciclo actual.

    python main.py --cantidad 12   -> igual que --generar, pero eligiendo 12
                                       productos en vez del default (20).
                                       No hace falta escribir --generar.

    python main.py --todos         -> genera TODOS los productos del CSV de
                                       una vez (sin rotacion). Util al inicio
                                       de una campana para revisar el
                                       catalogo completo. No consume el
                                       ciclo de rotacion (no cuenta como
                                       sesion usada).

Rotacion de productos (historial.json en la raiz del proyecto):
    Cada sesion (--generar / --cantidad) elige productos al azar entre los
    que NO se han usado en el ciclo actual. Cuando ya se usaron todos los
    productos del CSV, el ciclo se reinicia solo y vuelve a haber "cupo"
    completo. --todos no afecta el historial.

Si quieres el flujo viejo (todo de una sola corrida: scraper + sesion
rotada, sin pausa para editar el CSV a mano), usa:

    python main.py --todo

Todo lo que se genera (imagenes de estado, copies.txt) se guarda en
OUTPUT_ROOT, la carpeta de Google Drive sincronizada.
"""

import argparse
import csv
import json
import os
import random
import time
from datetime import date, datetime

from dotenv import load_dotenv

from copies import generar_copies
from imagen import generar_imagenes
from scraper import scrape_promociones, CSV_PATH

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(SCRIPT_DIR, ".env"))

OUTPUT_ROOT = r"G:\Mi unidad\2. Natura_ventas"
HISTORIAL_PATH = os.path.join(SCRIPT_DIR, "historial.json")
CANTIDAD_DEFAULT = 20


def _fmt_seconds(seconds: float) -> str:
    minutes, secs = divmod(int(seconds), 60)
    return f"{minutes}m {secs}s" if minutes else f"{secs}s"


def _check_api_key() -> bool:
    if not os.environ.get("ANTHROPIC_API_KEY"):
        print(
            "ERROR: falta la variable de entorno ANTHROPIC_API_KEY "
            "(se necesita para generar los copies con Claude).\n"
            'Definela primero, por ejemplo:\n'
            '  $env:ANTHROPIC_API_KEY = "tu-api-key"   (PowerShell)'
        )
        return False
    return True


# ---------------------------------------------------------------------------
# Rotacion de productos (historial.json)
# ---------------------------------------------------------------------------

def _cargar_productos_csv() -> list[dict]:
    if not os.path.exists(CSV_PATH):
        return []
    with open(CSV_PATH, newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def _cargar_historial() -> dict:
    if not os.path.exists(HISTORIAL_PATH):
        return {"usados": []}
    try:
        with open(HISTORIAL_PATH, encoding="utf-8") as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError):
        return {"usados": []}
    data.setdefault("usados", [])
    return data


def _guardar_historial(historial: dict) -> None:
    """Escritura atomica (temp + reemplazo) para no dejar el historial a
    medias si algo falla a mitad de la escritura."""
    tmp_path = HISTORIAL_PATH + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(historial, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, HISTORIAL_PATH)


def seleccionar_sesion(cantidad: int, todos: bool) -> tuple[list[dict], int, bool]:
    """Elige los productos de la sesion actual.

    Devuelve (productos_seleccionados, productos_restantes_tras_la_sesion,
    ciclo_reiniciado).

    - Si `todos` es True: selecciona TODOS los productos del CSV y no toca
      el historial (no cuenta como sesion consumida del ciclo).
    - Si no: selecciona `cantidad` productos al azar entre los disponibles
      (los que no aparecen en historial["usados"]). Si no queda ninguno
      disponible, reinicia el ciclo automaticamente antes de elegir.
    """
    productos = _cargar_productos_csv()
    if not productos:
        return [], 0, False

    historial = _cargar_historial()
    usados = set(historial.get("usados", []))
    disponibles = [p for p in productos if p["link_producto"] not in usados]

    ciclo_reiniciado = False
    if not disponibles:
        usados = set()
        disponibles = list(productos)
        ciclo_reiniciado = True

    if todos:
        # Corrida de revision de catalogo: no consume el ciclo de rotacion.
        return list(productos), len(disponibles), ciclo_reiniciado

    n = min(cantidad, len(disponibles))
    seleccionados = random.sample(disponibles, n)

    nuevos_usados = usados | {p["link_producto"] for p in seleccionados}
    historial["usados"] = sorted(nuevos_usados)
    historial["ultima_actualizacion"] = datetime.now().isoformat(timespec="seconds")
    _guardar_historial(historial)

    restantes = len(productos) - len(nuevos_usados)
    return seleccionados, restantes, ciclo_reiniciado


def _imprimir_resumen_rotacion(seleccionados: list[dict], restantes: int, ciclo_reiniciado: bool, todos: bool) -> None:
    if todos:
        print(
            f"Se generaron TODOS los productos del catalogo ({len(seleccionados)}). "
            "Este modo no afecta el ciclo de rotacion."
        )
        return

    if ciclo_reiniciado:
        print("Se agotaron todos los productos del ciclo anterior: el historial se reinicio solo.")

    print(
        f"Sesion generada: {len(seleccionados)} productos. "
        f"Quedan {restantes} productos disponibles para proximas sesiones. "
        "Cuando se agoten, el ciclo se reinicia automaticamente."
    )


# ---------------------------------------------------------------------------
# Pasos del pipeline
# ---------------------------------------------------------------------------

def paso_scraper() -> None:
    print("=" * 60)
    print("Extrayendo productos en promocion de la tienda")
    print("=" * 60)
    t_step = time.time()
    productos = scrape_promociones()
    t_scraper = time.time() - t_step

    if not productos:
        # scrape_promociones() ya imprime la advertencia y NO toca el CSV
        # ni las imagenes existentes cuando no encuentra nada.
        print(f"\nTiempo scraper: {_fmt_seconds(t_scraper)}")
        return

    print("\n" + "#" * 60)
    print(f"{len(productos)} productos guardados en: {CSV_PATH}")
    print("#" * 60)
    print(
        "\nAhora puedes abrir ese CSV (en Excel, Google Sheets, etc.) y "
        "borrar las filas de los productos que NO quieres destacar en el "
        "estado de esta semana.\n"
        "Cuando lo dejes listo, corre:\n\n"
        "    python main.py --generar\n"
    )
    print(f"Tiempo scraper: {_fmt_seconds(t_scraper)}")


def paso_generar(cantidad: int, todos: bool) -> None:
    if not _check_api_key():
        return
    if not os.path.exists(CSV_PATH):
        print(
            f"ERROR: no existe {CSV_PATH}. Corre primero 'python main.py' "
            "(sin flags) para scrapear la tienda."
        )
        return

    t0 = time.time()

    seleccionados, restantes, ciclo_reiniciado = seleccionar_sesion(cantidad, todos)
    if not seleccionados:
        print("No hay productos en el CSV para generar.")
        return

    print("=" * 60)
    print("PASO 1/2 - Generando imagenes para estados de WhatsApp")
    print("=" * 60)
    t_step = time.time()
    imagenes = generar_imagenes(productos=seleccionados)
    t_imagen = time.time() - t_step

    print("\n" + "=" * 60)
    print("PASO 2/2 - Generando copies con Claude")
    print("=" * 60)
    t_step = time.time()
    copies = generar_copies(productos=seleccionados)
    t_copies = time.time() - t_step

    t_total = time.time() - t0
    output_folder = os.path.join(OUTPUT_ROOT, date.today().isoformat())

    print("\n" + "#" * 60)
    print("RESUMEN")
    print("#" * 60)
    print(f"Imagenes generadas: {len(imagenes)}")
    print(f"Copies generados:   {len(copies)}")
    print()
    print(f"Todo el contenido: {output_folder}")
    print()
    print(f"Tiempo imagenes: {_fmt_seconds(t_imagen)}")
    print(f"Tiempo copies:   {_fmt_seconds(t_copies)}")
    print(f"Tiempo total:    {_fmt_seconds(t_total)}")
    print("#" * 60)
    print()
    _imprimir_resumen_rotacion(seleccionados, restantes, ciclo_reiniciado, todos)


def paso_todo(cantidad: int, todos: bool) -> None:
    if not _check_api_key():
        return

    t0 = time.time()

    print("=" * 60)
    print("PASO 1/3 - Extrayendo productos en promocion de la tienda")
    print("=" * 60)
    t_step = time.time()
    productos_scrapeados = scrape_promociones()
    t_scraper = time.time() - t_step

    if not productos_scrapeados:
        print("\nNo se encontraron productos en promocion. Deteniendo el pipeline.")
        return

    seleccionados, restantes, ciclo_reiniciado = seleccionar_sesion(cantidad, todos)
    if not seleccionados:
        print("No hay productos en el CSV para generar.")
        return

    print("\n" + "=" * 60)
    print("PASO 2/3 - Generando imagenes para estados de WhatsApp")
    print("=" * 60)
    t_step = time.time()
    imagenes = generar_imagenes(productos=seleccionados)
    t_imagen = time.time() - t_step

    print("\n" + "=" * 60)
    print("PASO 3/3 - Generando copies con Claude")
    print("=" * 60)
    t_step = time.time()
    copies = generar_copies(productos=seleccionados)
    t_copies = time.time() - t_step

    t_total = time.time() - t0
    output_folder = os.path.join(OUTPUT_ROOT, date.today().isoformat())

    print("\n" + "#" * 60)
    print("RESUMEN")
    print("#" * 60)
    print(f"Productos en promocion encontrados: {len(productos_scrapeados)}")
    print(f"Imagenes generadas:                 {len(imagenes)}")
    print(f"Copies generados:                   {len(copies)}")
    print()
    print(f"CSV de productos: {CSV_PATH}")
    print(f"Imagenes descargadas (originales): {os.path.join(SCRIPT_DIR, 'images')}")
    print(f"Todo el contenido final:            {output_folder}")
    print()
    print(f"Tiempo scraper: {_fmt_seconds(t_scraper)}")
    print(f"Tiempo imagenes: {_fmt_seconds(t_imagen)}")
    print(f"Tiempo copies:   {_fmt_seconds(t_copies)}")
    print(f"Tiempo total:    {_fmt_seconds(t_total)}")
    print("#" * 60)
    print()
    _imprimir_resumen_rotacion(seleccionados, restantes, ciclo_reiniciado, todos)


def main() -> None:
    parser = argparse.ArgumentParser(description="Pipeline de promociones Natura")
    parser.add_argument(
        "--generar",
        action="store_true",
        help="Omite el scraper y genera una sesion rotada (imagenes + copies) a partir del CSV existente.",
    )
    parser.add_argument(
        "--todo",
        action="store_true",
        help="Corre el pipeline completo de una sola vez (scraper + sesion rotada), sin pausa para editar el CSV.",
    )
    parser.add_argument(
        "--cantidad",
        type=int,
        default=None,
        help=f"Cantidad de productos a rotar por sesion (default {CANTIDAD_DEFAULT}). Implica --generar si no se paso --generar/--todo.",
    )
    parser.add_argument(
        "--todos",
        action="store_true",
        help="Genera TODOS los productos del CSV de una vez, sin rotacion (no consume el ciclo). Implica --generar si no se paso --generar/--todo.",
    )
    args = parser.parse_args()

    if args.generar and args.todo:
        print("Usa --generar o --todo, no ambos a la vez.")
        return

    cantidad = args.cantidad if args.cantidad is not None else CANTIDAD_DEFAULT

    # --cantidad y --todos implican el paso de generar si no se especifico
    # --generar ni --todo explicitamente (asi funcionan tal cual como
    # "python main.py --cantidad 12" o "python main.py --todos").
    modo_generar_implicito = (
        (args.cantidad is not None or args.todos) and not args.generar and not args.todo
    )

    if args.todo:
        paso_todo(cantidad=cantidad, todos=args.todos)
    elif args.generar or modo_generar_implicito:
        paso_generar(cantidad=cantidad, todos=args.todos)
    else:
        paso_scraper()


if __name__ == "__main__":
    main()
