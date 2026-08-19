# Script de setup para natura-promos (correr una sola vez)
pip install -r requirements.txt
playwright install chromium
Write-Host ""
Write-Host "Setup listo. Antes de correr 'python main.py', define tu API key de Anthropic:"
Write-Host '  $env:ANTHROPIC_API_KEY = "tu-api-key-aqui"'
