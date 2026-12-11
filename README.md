# ZonaCero

Gestión de donaciones, entregas y emergencias. Flask + Postgres. El plan de trabajo está en [docs/BACKLOG.md](docs/BACKLOG.md).

## Desarrollo local

Requiere Python 3.12+ y Docker.

```powershell
docker compose up -d --wait
docker compose exec db createdb -U zonacero zonacero_test   # solo la primera vez
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m flask --app app migrar
.venv\Scripts\python -m flask --app app datos-demo          # usuarios y datos de ejemplo
.venv\Scripts\python -m flask --app app run --debug
```

Abre http://127.0.0.1:5000. Usuarios de ejemplo: `admin@demo.co`, `bodega@demo.co`, `coordinador@demo.co`, `voluntario@demo.co` y `ciudadano@demo.co`, con la contraseña `zonacero-demo`.

Pruebas: `.venv\Scripts\python -m pytest`

## Producción (Render + Supabase)

1. En Supabase crea un proyecto y copia la cadena **Connect > Session pooler** (la conexión directa no sirve desde Render).
2. En Render pégala en la variable `DATABASE_URL`. Al desplegar, las tablas se crean solas.
3. Crea el primer administrador desde tu computador:

```powershell
$env:DATABASE_URL = Read-Host "Cadena de Supabase"
.venv\Scripts\python -m flask --app app crear-admin
Remove-Item Env:DATABASE_URL
```
