@echo off
cd /d "%~dp0"
python -m venv .venv || goto :fail
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
pip install -r requirements.txt pyinstaller || goto :fail
pyinstaller --noconfirm --onefile --windowed --collect-data ezdxf --name PixelLEDStudioPro pixelled_studio.py || goto :fail
echo.
echo Done: dist\PixelLEDStudioPro.exe
pause
exit /b 0
:fail
echo.
echo Build failed. Copy the error shown above.
pause
exit /b 1
