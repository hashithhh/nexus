@echo off
REM Windows bootstrap helper. Run from repo root: scripts\bootstrap.bat
setlocal enabledelayedexpansion

echo.
echo === Checking environment ===
if not exist .env (
    copy .env.example .env >nul || goto :failed
    REM Replace the published example secret with a random one for this checkout.
    python -c "import re,secrets,pathlib; p=pathlib.Path('.env'); p.write_text(re.sub(r'(?m)^JWT_SECRET=.*$', 'JWT_SECRET='+secrets.token_urlsafe(48), p.read_text()))" || goto :failed
)

echo.
echo === Backend: install + test ===
pushd apps\api
if not exist .venv (
    python -m venv .venv || goto :failed
)
call .venv\Scripts\activate.bat || goto :failed
python -m pip install --upgrade pip -q || goto :failed
pip install -c requirements.lock.txt -e ".[dev]" -q || goto :failed
pytest -q || goto :failed
popd

echo.
echo === Frontend: install + type-check ===
pushd apps\web
if not exist node_modules (
    call npm install --no-audit --no-fund || goto :failed
)
call npm run type-check || goto :failed
popd

echo.
echo === Done. Run:  docker compose up --build ===
exit /b 0

:failed
echo.
echo === Bootstrap failed. See the output above. ===
exit /b 1
