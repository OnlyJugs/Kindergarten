@echo off
cd /d "%~dp0"
echo Die App ist danach fuer alle Geraete im selben Netz erreichbar (verschluesselt).
python app.py --host 0.0.0.0 --https %*
pause
