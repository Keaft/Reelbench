@echo off
rem Start Reelbench on Windows.  Usage: run.bat [--port 9000] [--no-browser]
rem Needs Python 3.10+, ffmpeg and (for lossless joins/cuts) MKVToolNix on PATH.
cd /d "%~dp0"
where python >nul 2>&1 || (echo Python 3.10+ is required: https://www.python.org/downloads/ & exit /b 1)
where ffmpeg >nul 2>&1 || echo Note: ffmpeg not found on PATH - install it, e.g. "winget install Gyan.FFmpeg"
where mkvmerge >nul 2>&1 || echo Note: mkvmerge not found - install MKVToolNix, e.g. "winget install MoritzBunkus.MKVToolNix"
if "%~1"=="" (python reelbench.py serve) else (
  echo %~1| findstr /b /c:"-" >nul && (python reelbench.py serve %*) || (python reelbench.py %*)
)
