@echo off
rem Start the Book Narrator processing engine.
rem
rem The desktop app is only an interface; this is the thing that does the
rem work. It serves the app on 127.0.0.1:8765 and the phone on 8766.
rem
rem It is not bundled into the installer because it is a Python stack with
rem three separate virtualenvs - the engine's own, .venv-pocket and
rem .venv-cbmaster - since Kokoro, Pocket TTS and Chatterbox Nano cannot
rem share a numpy. Several gigabytes, models included.
rem
rem Leave this window open while you use the app. Ctrl+C stops it.

setlocal
cd /d "%~dp0"

if not exist "engine\.venv\Scripts\python.exe" (
    echo.
    echo   The engine's virtualenv is missing:
    echo     engine\.venv\Scripts\python.exe
    echo.
    echo   Build it with:   cd engine ^&^& uv sync
    echo.
    pause
    exit /b 1
)

echo.
echo   Book Narrator engine
echo   --------------------
echo   Desktop app : http://127.0.0.1:8765
echo   Phone sync  : port 8766
echo.
echo   Leave this window open. Ctrl+C to stop.
echo.

engine\.venv\Scripts\python.exe -m book_narrator_engine.cli engine %*

rem A crash should leave the message on screen rather than closing instantly.
if errorlevel 1 (
    echo.
    echo   The engine stopped with an error. The lines above say why.
    pause
)
endlocal
