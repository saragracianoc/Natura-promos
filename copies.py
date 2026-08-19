"""
Generador de copies para acompanar los estados de WhatsApp, usando la API
de Anthropic (Claude).

Para cada producto del CSV genera 2 variaciones de texto:
  - "beneficio": orientado a resultado/beneficio para la piel/cabello/etc.
  - "urgencia": orientado a urgencia/escasez ("solo por esta semana...")

Requiere la variable de entorno ANTHROPIC_API_KEY. Se puede definir en el
entorno del sistema o en un archivo .env en la raiz del proyecto (formato
ANTHROPIC_API_KEY=tu-key, sin comillas ni "$env:").
Guarda todo en <OUTPUT_ROOT>/YYYY-MM-DD/copies.txt organizado por producto.

OUTPUT_ROOT apunta a la carpeta de Google Drive sincronizada, para que los
copies queden disponibles automaticamente desde el celular.
"""

import csv
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date

import anthropic
from dotenv import load_dotenv

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
CSV_PATH = os.path.join(SCRIPT_DIR, "productos_promo.csv")
OUTPUT_ROOT = r"G:\Mi unidad\2. Natura_ventas"

# Carga ANTHROPIC_API_KEY desde .env si existe (no pisa una variable de
# entorno que ya este definida en el sistema).
load_dotenv(os.path.join(SCRIPT_DIR, ".env"))

MODEL = "claude-sonnet-4-6"
TIENDA_URL = "www.natura.com.co/consultoria/saragraciano"
MAX_WORKERS = 6  # llamadas concurrentes a la API para no tardar horas con muchos productos

SYSTEM_PROMPT = f"""Eres la asistente de contenido de una consultora de Natura en Colombia.
Escribes los textos que ella pega junto a la imagen de un producto en sus
estados de WhatsApp para promocionar descuentos.

Reglas para CADA copy que generes:
- Maximo 3 lineas (los estados se leen en segundos, nadie lee parrafos).
- 1 a 2 emojis relevantes, nunca mas. Nada de exceso de emojis.
- Menciona el porcentaje de descuento del producto.
- Cierra con una invitacion clara a comprar en la tienda online, mencionando
  el link: {TIENDA_URL}
- Tono cercano, como si le escribieras a una amiga. Espanol colombiano,
  tuteo (usa "tu", nunca "vos" ni "usted").
- Nada de lenguaje corporativo ni de "estimado cliente".

Debes producir DOS variaciones distintas para el mismo producto:
1. "beneficio": enfocada en el resultado o beneficio que le da el producto
   a quien lo usa (ej: "tu piel te va a agradecer este precio").
2. "urgencia": enfocada en la urgencia o escasez de la promocion (ej: "solo
   por esta semana, aprovecha").

Responde solo con los dos textos solicitados, sin explicaciones adicionales."""


def _load_products(csv_path: str) -> list[dict]:
    if not os.path.exists(csv_path):
        raise FileNotFoundError(
            f"No se encontro {csv_path}. Corre primero scraper.py."
        )
    with open(csv_path, newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def _build_user_message(product: dict) -> str:
    return (
        f"Producto: {product.get('nombre', '').strip()}\n"
        f"Precio original: {product.get('precio_original', '').strip()}\n"
        f"Precio con descuento: {product.get('precio_descuento', '').strip()}\n"
        f"Porcentaje de descuento: {product.get('porcentaje_descuento', '').strip()}\n"
    )


def _output_schema() -> dict:
    return {
        "type": "json_schema",
        "schema": {
            "type": "object",
            "properties": {
                "beneficio": {
                    "type": "string",
                    "description": "Copy orientado a beneficio/resultado, maximo 3 lineas",
                },
                "urgencia": {
                    "type": "string",
                    "description": "Copy orientado a urgencia/escasez, maximo 3 lineas",
                },
            },
            "required": ["beneficio", "urgencia"],
            "additionalProperties": False,
        },
    }


def _generate_copy_for_product(client: anthropic.Anthropic, product: dict) -> dict:
    response = client.messages.create(
        model=MODEL,
        max_tokens=500,
        system=SYSTEM_PROMPT,
        thinking={"type": "disabled"},
        output_config={"effort": "low", "format": _output_schema()},
        messages=[{"role": "user", "content": _build_user_message(product)}],
    )

    import json

    text_block = next(b for b in response.content if b.type == "text")
    data = json.loads(text_block.text)
    return {
        "nombre": product.get("nombre", "").strip(),
        "beneficio": data["beneficio"].strip(),
        "urgencia": data["urgencia"].strip(),
    }


def generar_copies(
    limit: int | None = None, productos: list[dict] | None = None
) -> list[dict]:
    """Si se pasa `productos`, se usa esa lista tal cual (por ejemplo, la
    seleccion de rotacion que arma main.py) en lugar de leer el CSV completo."""
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        raise RuntimeError(
            "No se encontro la variable de entorno ANTHROPIC_API_KEY. "
            "Definela antes de correr este script, por ejemplo:\n"
            '  $env:ANTHROPIC_API_KEY = "tu-api-key"   (PowerShell)'
        )

    products = productos if productos is not None else _load_products(CSV_PATH)
    if limit:
        products = products[:limit]

    if not products:
        print("No hay productos en el CSV.")
        return []

    client = anthropic.Anthropic(api_key=api_key)

    results: list[dict] = [None] * len(products)  # type: ignore
    print(f"Generando copies para {len(products)} productos (hasta {MAX_WORKERS} en paralelo)...")

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        future_to_index = {
            executor.submit(_generate_copy_for_product, client, product): idx
            for idx, product in enumerate(products)
        }
        done_count = 0
        for future in as_completed(future_to_index):
            idx = future_to_index[future]
            try:
                results[idx] = future.result()
            except Exception as exc:  # noqa: BLE001
                nombre = products[idx].get("nombre", f"producto {idx + 1}")
                print(f"  ADVERTENCIA: fallo el copy de '{nombre}': {exc}")
                results[idx] = {
                    "nombre": products[idx].get("nombre", "").strip(),
                    "beneficio": "",
                    "urgencia": "",
                }
            done_count += 1
            if done_count % 20 == 0 or done_count == len(products):
                print(f"  {done_count}/{len(products)} copies generados")

    today_folder = os.path.join(OUTPUT_ROOT, date.today().isoformat())
    os.makedirs(today_folder, exist_ok=True)
    copies_path = os.path.join(today_folder, "copies.txt")

    with open(copies_path, "w", encoding="utf-8") as f:
        for idx, result in enumerate(results, start=1):
            f.write("=" * 66 + "\n")
            f.write(f"Producto {idx:02d}: {result['nombre']}\n")
            f.write(f"Imagen: output/{date.today().isoformat()}/promo_{idx:02d}.png\n")
            f.write("-" * 66 + "\n")
            f.write("[Beneficio]\n")
            f.write((result["beneficio"] or "(no generado)") + "\n\n")
            f.write("[Urgencia]\n")
            f.write((result["urgencia"] or "(no generado)") + "\n")
            f.write("=" * 66 + "\n\n")

    print(f"\nCopies guardados en: {copies_path}")
    return results


if __name__ == "__main__":
    generar_copies()
