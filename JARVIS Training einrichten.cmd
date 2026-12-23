@echo off
rem Einmalig: Trainings-Umgebung fuer das Selbsttraining (PyTorch + CUDA, ca. 5 GB). Einfach doppelklicken.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0deploy\windows\jarvis-train-setup.ps1" %*
