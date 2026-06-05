@echo off
setlocal
cd /d "%~dp0"
set "BUNDLED_PY=C:\Users\Administrator\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if exist "%BUNDLED_PY%" (
  set "PY=%BUNDLED_PY%"
) else (
  set "PY=python"
)
echo [1/3] Rebuilding demo data...
"%PY%" scripts\setup_demo_data.py
if errorlevel 1 exit /b %errorlevel%
echo [2/3] Running basic validation...
"%PY%" src\run_precheck.py --step basic --input data\sample_bank_statement.xlsx --output output\basic_issues.xlsx
echo [3/3] Running history comparison...
"%PY%" src\run_precheck.py --step history --input data\sample_bank_statement.xlsx --db data\precheck_rules.db --output output\history_issues.xlsx
echo.
echo Done. Review output\basic_issues.xlsx and output\history_issues.xlsx.
pause
