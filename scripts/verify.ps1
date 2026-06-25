@echo off
REM Windows bootstrap helper. Run from repo root: scripts\bootstrap.bat
setlocal enabledelayedexpansion

echo.
echo === Checking environment ===
if not exist .env copy .env.example .env

echo.
echo === Backend: install + test ===
pushd apps\api
if not exist .venv (
    python -m venv .venv
)
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip -q
pip install -e ".[dev]" -q
pytest -q
popd

echo.
echo === Frontend: install + type-check ===
pushd apps\web
if not exist node_modules npm install --no-audit --no-fund
call npm run type-check
popd

echo.
echo === Done. Run:  docker compose up --build ===
