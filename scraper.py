"""
Scraper de productos en promocion de la tienda online de Natura.

Estrategia:
1. Intenta requests + BeautifulSoup (rapido, sin navegador).
2. Si el sitio bloquea la peticion o no trae los precios en el HTML estatico,
   usa Playwright (Chromium) para renderizar la pagina como un navegador real.

Nota tecnica: el sitio de Natura Colombia esta protegido por Akamai. Bloquea
tanto `requests` (403 Access Denied) como Chromium en modo headless (corta la
conexion HTTP2). Por eso este scraper corre Chromium en modo "headed"
(ventana visible) cuando necesita usar Playwright - es la unica forma
confirmada de pasar la proteccion. La ventana se abre y se cierra sola.
"""

import csv
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

STORE_URL = "https://www.natura.com.co/consultoria/saragraciano"
CONSULTORIA = "saragraciano"
BASE_DOMAIN = "https://www.natura.com.co"
PROMO_PATH = "/c/promociones"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
IMAGES_DIR = os.path.join(SCRIPT_DIR, "images")
CSV_PATH = os.path.join(SCRIPT_DIR, "productos_promo.csv")

MAX_PAGES = 25  # limite de seguridad para no quedar en loop infinito
IMAGE_WIDTH_ATTEMPTS = [1200, 800, 600]  # tamanos a intentar, de mayor a menor
# 1200px es de sobra para el canvas de 1080px de ancho que usa imagen.py

# Depuracion automatica: productos cuyo nombre contenga alguna de estas
# palabras/frases (sin importar mayusculas) se excluyen del CSV antes de
# guardarlo. Editar esta lista para ajustar el filtro.
EXCLUIR_PALABRAS_CLAVE = [
    "labial",
    "corrector",
    "polvo compacto",
    "pulsera",
    "shampoo infantil",
    "antiseñales",
    "base",
    "repuesto",
    "pestañina",
    "lápiz",
]


def _promo_url(page: int) -> str:
    if page <= 1:
        return f"{BASE_DOMAIN}{PROMO_PATH}?consultoria={CONSULTORIA}"
    return f"{BASE_DOMAIN}{PROMO_PATH}?consultoria={CONSULTORIA}&page={page}"


def _try_requests_static() -> str | None:
    """Intenta traer el HTML estatico con requests. Devuelve None si falla
    o si el HTML no trae los datos de precio (bloqueado / requiere JS)."""
    headers = {
        "User-Agent": USER_AGENT,
        "Accept-Language": "es-CO,es;q=0.9",
    }
    try:
        resp = requests.get(_promo_url(1), headers=headers, timeout=20)
    except requests.RequestException as exc:
        print(f"  requests fallo: {exc}")
        return None

    if resp.status_code != 200:
        print(f"  requests devolvio status {resp.status_code} (bloqueado)")
        return None

    if 'data-testid="product-card-price"' not in resp.text:
        print("  requests trajo HTML pero sin precios (probablemente cargan por JS)")
        return None

    return resp.text


def _fetch_pages_with_playwright() -> list[str]:
    """Usa Playwright (Chromium, modo visible) para traer el HTML de cada
    pagina de resultados de /c/promociones, siguiendo la paginacion."""
    from playwright.sync_api import sync_playwright

    html_pages: list[str] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=False,
            args=["--disable-blink-features=AutomationControlled"],
        )
        context = browser.new_context(
            user_agent=USER_AGENT,
            viewport={"width": 1366, "height": 900},
            locale="es-CO",
        )
        page = context.new_page()

        for page_num in range(1, MAX_PAGES + 1):
            url = _promo_url(page_num)
            print(f"  Cargando pagina {page_num}: {url}")

            resp = None
            for attempt in range(3):
                try:
                    resp = page.goto(url, wait_until="domcontentloaded", timeout=45000)
                    break
                except Exception as exc:  # noqa: BLE001
                    print(f"    intento {attempt + 1} fallo: {exc}")
                    time.sleep(2)

            if resp is None or resp.status != 200:
                print(f"    no se pudo cargar la pagina {page_num}, deteniendo paginacion")
                break

            page.wait_for_timeout(3000)
            for _ in range(4):
                page.mouse.wheel(0, 2000)
                page.wait_for_timeout(400)

            html = page.content()
            soup = BeautifulSoup(html, "html.parser")
            cards = soup.select('article[data-testid^="product-card-"]')

            if not cards and page_num == 1:
                # En la pagina 1 no deberia haber 0 productos; casi siempre es
                # un problema de timing (la pagina no termino de hidratar).
                # Se reintenta una vez con una espera mas larga antes de
                # concluir que no hay promociones.
                print("    pagina 1 sin productos, reintentando con espera mas larga...")
                page.wait_for_timeout(5000)
                html = page.content()
                soup = BeautifulSoup(html, "html.parser")
                cards = soup.select('article[data-testid^="product-card-"]')

            if not cards:
                print(f"    pagina {page_num} sin productos, fin de la paginacion")
                break

            html_pages.append(html)

            has_next = soup.select_one('[data-testid="plp-load-more-button"]') is not None
            if not has_next:
                print(f"    pagina {page_num} es la ultima (sin boton 'explorar mas')")
                break

        browser.close()

    return html_pages


def _clean_price(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _extract_products_from_html(html: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    cards = soup.select('article[data-testid^="product-card-"]')

    products = []
    for card in cards:
        price_original_el = card.select_one("#product-price-de")
        price_discount_el = card.select_one("#product-price-por")
        discount_pct_el = card.select_one("#product-price-desconto span[aria-hidden='true']")

        # Solo nos interesan productos que SI tienen descuento activo
        if not (price_original_el and price_discount_el and discount_pct_el):
            continue

        title_el = card.select_one('[data-testid="product-card-title"]')
        link_el = card.select_one('a[href*="/p/"]')
        img_el = card.select_one("img")

        if not (title_el and link_el and img_el):
            continue

        name = title_el.get_text(strip=True)
        price_original = _clean_price(price_original_el.get_text())
        price_discount = _clean_price(price_discount_el.get_text())
        discount_pct = _clean_price(discount_pct_el.get_text())

        relative_link = link_el["href"].split("?")[0]
        product_link = f"{BASE_DOMAIN}{relative_link}?consultoria={CONSULTORIA}"

        if not name:
            # A veces el titulo llega vacio en el HTML renderizado; se
            # reconstruye a partir del slug de la URL como respaldo.
            slug_part = relative_link.split("/p/")[-1].split("/")[0]
            name = slug_part.replace("-", " ").strip().title()

        img_src = img_el.get("src", "")
        img_src = urljoin(BASE_DOMAIN, img_src)

        products.append(
            {
                "nombre": name,
                "precio_original": price_original,
                "precio_descuento": price_discount,
                "porcentaje_descuento": discount_pct,
                "imagen_url": img_src,
                "link_producto": product_link,
            }
        )

    return products


def _dedupe(products: list[dict]) -> list[dict]:
    seen = set()
    unique = []
    for prod in products:
        key = prod["link_producto"]
        if key in seen:
            continue
        seen.add(key)
        unique.append(prod)
    return unique


def _filtrar_excluidos(products: list[dict]) -> list[dict]:
    """Depuracion automatica: descarta productos cuyo nombre contenga alguna
    palabra/frase de EXCLUIR_PALABRAS_CLAVE (ver arriba).

    "repuesto" es un caso especial: solo excluye si el nombre EMPIEZA con
    esa palabra (el producto ES un repuesto), no si aparece en cualquier
    parte del nombre. Esto evita excluir kits/combos que simplemente
    incluyen un repuesto como parte del contenido (ej: "Kit Hidratante
    Corporal con Repuesto Tododia...")."""
    incluidos = []
    excluidos = []
    for prod in products:
        nombre_lower = prod["nombre"].lower()
        excluir = False
        for palabra in EXCLUIR_PALABRAS_CLAVE:
            if palabra == "repuesto":
                if nombre_lower.startswith("repuesto"):
                    excluir = True
                    break
            elif palabra in nombre_lower:
                excluir = True
                break
        if excluir:
            excluidos.append(prod["nombre"])
        else:
            incluidos.append(prod)

    if excluidos:
        print(f"\nDepuracion automatica: {len(excluidos)} productos excluidos por tipo:")
        for nombre in excluidos:
            print(f"  - {nombre}")

    return incluidos


def _slugify(name: str, fallback: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", name.lower()).strip("-")
    slug = slug[:60] if slug else fallback
    return slug or fallback


def _largest_image_url(img_url: str) -> str:
    """Reescribe la URL de imagen del CDN de Natura para pedir la version
    mas grande disponible (parametro sw= del dynamic imaging service)."""
    base = img_url.split("?")[0]
    for width in IMAGE_WIDTH_ATTEMPTS:
        yield f"{base}?sw={width}&q=90"
    yield img_url  # ultimo recurso: la URL original tal cual vino


def _download_one_image(idx: int, prod: dict) -> tuple[int, str, str]:
    headers = {"User-Agent": USER_AGENT}
    slug = _slugify(prod["nombre"], fallback=f"producto-{idx}")
    filename = f"{idx:02d}_{slug}.jpg"
    filepath = os.path.join(IMAGES_DIR, filename)

    for candidate_url in _largest_image_url(prod["imagen_url"]):
        try:
            resp = requests.get(candidate_url, headers=headers, timeout=20)
        except requests.RequestException:
            continue
        if resp.status_code == 200 and resp.content:
            with open(filepath, "wb") as f:
                f.write(resp.content)
            return idx, filepath, filename

    return idx, "", ""


def _clear_images_dir() -> None:
    """Borra las imagenes de una corrida anterior para que no queden
    archivos sueltos que ya no corresponden al CSV actual (el numero de
    productos en promocion cambia de una corrida a otra)."""
    if not os.path.isdir(IMAGES_DIR):
        return
    for entry in os.scandir(IMAGES_DIR):
        if entry.is_file():
            os.remove(entry.path)


def _download_images(products: list[dict], max_workers: int = 8) -> None:
    os.makedirs(IMAGES_DIR, exist_ok=True)
    _clear_images_dir()

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {
            executor.submit(_download_one_image, idx, prod): idx
            for idx, prod in enumerate(products, start=1)
        }
        done = 0
        for future in as_completed(futures):
            idx, filepath, filename = future.result()
            prod = products[idx - 1]
            if filepath:
                prod["imagen_local"] = filepath
            else:
                prod["imagen_local"] = ""
                print(f"  ADVERTENCIA: no se pudo descargar la imagen de '{prod['nombre']}'")
            done += 1
            if done % 25 == 0 or done == len(products):
                print(f"  {done}/{len(products)} imagenes descargadas")


def _save_csv(products: list[dict]) -> None:
    """Escritura atomica: se escribe primero a un archivo temporal y solo se
    reemplaza el CSV real si la escritura termino sin errores. Asi, si algo
    falla a mitad de camino (o el archivo esta bloqueado por Excel), el CSV
    existente nunca queda truncado ni corrupto."""
    fieldnames = [
        "nombre",
        "precio_original",
        "precio_descuento",
        "porcentaje_descuento",
        "imagen_url",
        "imagen_local",
        "link_producto",
    ]
    tmp_path = CSV_PATH + ".tmp"
    with open(tmp_path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for prod in products:
            writer.writerow(prod)
    os.replace(tmp_path, CSV_PATH)


def scrape_promociones() -> list[dict]:
    print("Paso 1: intentando requests + BeautifulSoup...")
    static_html = _try_requests_static()

    html_pages: list[str]
    if static_html is not None:
        print("  Exito con requests estatico (sin necesidad de navegador).")
        html_pages = [static_html]
    else:
        print("Paso 2: usando Playwright (Chromium visible) para renderizar el sitio...")
        html_pages = _fetch_pages_with_playwright()

    all_products: list[dict] = []
    for html in html_pages:
        all_products.extend(_extract_products_from_html(html))

    all_products = _dedupe(all_products)
    print(f"\nTotal de productos en promocion encontrados: {len(all_products)}")

    if not all_products:
        print(
            "\nADVERTENCIA: no se encontro ningun producto en promocion. Esto "
            "casi siempre pasa por un bloqueo temporal del sitio o un problema "
            "de carga de la pagina, no porque no haya promociones activas.\n"
            "NO se modifico productos_promo.csv ni la carpeta images/: se "
            "conserva lo que haya de la corrida anterior. Intenta de nuevo en "
            "unos minutos."
        )
        return []

    all_products = _filtrar_excluidos(all_products)
    print(f"Total despues de la depuracion automatica: {len(all_products)}")

    if not all_products:
        print(
            "\nTodos los productos encontrados quedaron excluidos por la "
            "depuracion automatica. NO se modifico productos_promo.csv ni "
            "images/."
        )
        return []

    print("\nDescargando imagenes...")
    _download_images(all_products)

    print("\nGuardando CSV...")
    _save_csv(all_products)
    print(f"CSV guardado en: {CSV_PATH}")

    return all_products


if __name__ == "__main__":
    productos = scrape_promociones()
    print("\n--- Resumen ---")
    for p in productos[:10]:
        print(
            f"- {p['nombre']} | {p['precio_original']} -> {p['precio_descuento']} "
            f"({p['porcentaje_descuento']})"
        )
    if len(productos) > 10:
        print(f"... y {len(productos) - 10} mas.")
