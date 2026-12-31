@echo off
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0.." || exit /b 1
set "PYTHONUTF8=1"
set "TVPY=outputs\television\bin\windows-x64\python\python.exe"
if exist "%TVPY%" goto run
set "TVPY=py -3"
py -3 -c "import sys; sys.exit(sys.version_info < (3,9))" >nul 2>&1 && goto run
set "TVPY=python"
python -c "import sys; sys.exit(sys.version_info < (3,9))" >nul 2>&1 && goto run
echo SparkLabTV needs Python 3.9 or later on PATH ^(py -3 or python^).
set "RC=1"
goto done

:run
if not exist "%SystemRoot%\System32\msvcp140.dll" echo For local AI, check the optional Microsoft Visual C++ x64 redistributable.
if not "%~1"=="" goto args
%TVPY% -B -X utf8 "tv_demo\__main__.py" tv --desktop
goto status
:args
%TVPY% -B -X utf8 "tv_demo\__main__.py" tv %*
:status
set "RC=%ERRORLEVEL%"
:done
popd
if not "%RC%"=="0" if "%~1"=="" pause
exit /b %RC%
