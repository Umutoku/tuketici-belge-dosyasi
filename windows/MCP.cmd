@echo off
setlocal
set "PATH=%~dp0runtime\node;%SystemRoot%\System32;%SystemRoot%"
set "NODE_PATH="
"%~dp0runtime\python\python.exe" -B -s -X utf8 "%~dp0app\mcp_server.py" %*
exit /b %errorlevel%
