# -*- coding: utf-8 -*-
"""
Pembuka asisten.py: menjalankan  .venv\\Scripts\\python.exe asisten.py
Taruh file ini di folder yang sama dengan asisten.py dan folder .venv, lalu double-click.
Jendela tidak menutup sendiri, jadi error tetap bisa dibaca.
"""
import os
import subprocess
import traceback

FOLDER = os.path.dirname(os.path.abspath(__file__))
PYTHON_VENV = os.path.join(FOLDER, ".venv", "Scripts", "python.exe")
SKRIP = os.path.join(FOLDER, "vo_zeta.py")


def main():
    if not os.path.exists(PYTHON_VENV):
        print("Python di .venv tidak ketemu:", PYTHON_VENV)
        print("Buat dulu dengan:  py -3.10 -m venv .venv")
        return
    if not os.path.exists(SKRIP):
        print("asisten.py tidak ketemu di:", FOLDER)
        return

    # cwd diset ke folder ini supaya model, claude_keys.txt, riwayat.json, dan cache/ selalu ketemu
    kode = subprocess.call([PYTHON_VENV, SKRIP], cwd=FOLDER)
    print(f"\nasisten.py berhenti (kode keluar {kode}).")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nDihentikan.")
    except Exception:
        traceback.print_exc()
    finally:
        input("\nTekan Enter untuk menutup jendela ini...")