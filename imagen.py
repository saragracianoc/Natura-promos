"""
Generador de imagenes para estados de WhatsApp (1080x1920 px) a partir del
CSV de productos en promocion.

Usa una plantilla HTML+CSS (template/estado.html) renderizada con Playwright
(Chromium headless) para tener control visual total sobre el diseno. Cada
producto genera un archivo PNG en <OUTPUT_ROOT>/YYYY-MM-DD/promo_NN.png.

OUTPUT_ROOT apunta a la carpeta de Google Drive sincronizada, para que las
imagenes queden disponibles automaticamente desde el celular.
"""

import csv
import html
import os
import re
from datetime import date
from pathlib import Path

from playwright.sync_api import sync_playwright

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
TEMPLATE_PATH = os.path.join(SCRIPT_DIR, "template", "estado.html")
CSV_PATH = os.path.join(SCRIPT_DIR, "productos_promo.csv")
OUTPUT_ROOT = r"G:\Mi unidad\2. Natura_ventas"

TIENDA_URL = "www.natura.com.co/consultoria/saragraciano"

CANVAS_WIDTH = 1080
CANVAS_HEIGHT = 1920


def _load_products(csv_path: str) -> list[dict]:
    if not os.path.exists(csv_path):
        raise FileNotFoundError(
            f"No se encontro {csv_path}. Corre primero scraper.py."
        )
    with open(csv_path, newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def _extract_pct_number(pct_text: str) -> str:
    """'-39%' -> '39'"""
    match = re.search(r"(\d+)", pct_text or "")
    return match.group(1) if match else "0"


def _render_html(template: str, product: dict) -> str:
    image_path = product.get("imagen_local", "").strip()
    if image_path and os.path.exists(image_path):
        image_uri = Path(image_path).resolve().as_uri()
    else:
        # sin imagen local descargada: usar la URL remota como respaldo
        image_uri = product.get("imagen_url", "")

    values = {
        "__NOMBRE__": html.escape(product.get("nombre", "").strip()),
        "__PRECIO_ORIGINAL__": html.escape(product.get("precio_original", "").strip()),
        "__PRECIO_DESCUENTO__": html.escape(product.get("precio_descuento", "").strip()),
        "__PORCENTAJE_NUM__": _extract_pct_number(product.get("porcentaje_descuento", "")),
        "__IMAGEN_PATH__": image_uri,
        "__TIENDA_URL__": TIENDA_URL,
    }

    rendered = template
    for placeholder, value in values.items():
        rendered = rendered.replace(placeholder, value)
    return rendered


def generar_imagenes(
    limit: int | None = None, productos: list[dict] | None = None
) -> list[str]:
    """Si se pasa `productos`, se usa esa lista tal cual (por ejemplo, la
    seleccion de rotacion que arma main.py) en lugar de leer el CSV completo."""
    products = productos if productos is not None else _load_products(CSV_PATH)
    if limit:
        products = products[:limit]

    if not products:
        print("No hay productos en el CSV.")
        return []

    template = open(TEMPLATE_PATH, encoding="utf-8").read()

    today_folder = os.path.join(OUTPUT_ROOT, date.today().isoformat())
    os.makedirs(today_folder, exist_ok=True)

    # Limpia los promo_NN.png de una corrida anterior del mismo dia para que
    # no queden imagenes viejas si hoy hay menos productos que antes.
    for entry in os.scandir(today_folder):
        if entry.is_file() and re.fullmatch(r"promo_\d+\.png", entry.name):
            os.remove(entry.path)

    tmp_html_path = os.path.join(SCRIPT_DIR, "template", "_render_tmp.html")

    generated_paths: list[str] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": CANVAS_WIDTH, "height": CANVAS_HEIGHT})

        for idx, product in enumerate(products, start=1):
            rendered_html = _render_html(template, product)
            # Se escribe a un archivo temporal y se navega con file:// para que
            # las imagenes locales (file://) carguen sin restricciones de origen
            # (page.set_content() usa about:blank como origen y las bloquea).
            with open(tmp_html_path, "w", encoding="utf-8") as f:
                f.write(rendered_html)
            page.goto(Path(tmp_html_path).resolve().as_uri(), wait_until="networkidle")
            # dar tiempo a que cargue la Google Font y la imagen del producto
            page.wait_for_timeout(300)

            filename = f"promo_{idx:02d}.png"
            filepath = os.path.join(today_folder, filename)
            page.screenshot(path=filepath)
            generated_paths.append(filepath)
            print(f"  Generada: {filename}  ({product.get('nombre', '')[:60]})")

        browser.close()

    if os.path.exists(tmp_html_path):
        os.remove(tmp_html_path)

    print(f"\n{len(generated_paths)} imagenes generadas en: {today_folder}")
    return generated_paths


if __name__ == "__main__":
    generar_imagenes()
