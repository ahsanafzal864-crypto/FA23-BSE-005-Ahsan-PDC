@echo off
pip install -r requirements.txt
pyinstaller --noconfirm --onefile --windowed --name LANShare app.py
echo.
echo Done! EXE: dist\LANShare.exe
pause
