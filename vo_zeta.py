# -*- coding: utf-8 -*-
"""
VOICE OVER Zeta (turunan asisten_vps.py). Kamu mengetik naskah, Gemini mengucapkannya (model, suara Leda,
Live API sama persis dengan asisten), VPS mengubahnya jadi suara Zeta, hasilnya disimpan di PC: folder hasil_vo.

Asli: Asisten suara PC (Windows) - VERSI VPS.
Persona Zeta, otak Gemini (function calling). Suara Zeta diproses di VPS (rvc_server.py),
PC ini tidak butuh rvc-python/PyTorch. Kalau VPS mati, otomatis pakai suara edge-tts biasa.

pip install SpeechRecognition pyaudio edge-tts pygame google-genai requests pyautogui pyperclip
Butuh ffmpeg terpasang (ada di PATH).

Isi VPS_URL dan VPS_TOKEN di file .env (token ada di token.txt di VPS). Lihat .env.example.

Isi folder yang sama dengan file ini:
  asisten_vps.py
  .env                   (VPS_URL dan VPS_TOKEN, jangan di-upload ke GitHub)
  gemini_keys.txt        (satu API key per baris, baris berawalan # diabaikan)
  daftar_larang.txt      (dibuat otomatis saat pertama jalan, bisa diedit kapan saja)
  kontak.txt             (dibuat otomatis, opsional: alias nama untuk pesan Discord)
"""
import os, re, json, time, glob, difflib, hashlib, asyncio, threading, queue, random, io, wave, array
import subprocess, ctypes, webbrowser
from ctypes import wintypes
from urllib.parse import quote_plus, urlparse
from datetime import datetime


import tkinter as tk
import speech_recognition as sr
import edge_tts, pygame
from google import genai
from google.genai import types
import requests

# ======================= .ENV (rahasia & alamat VPS) =======================
def muat_env(nama=".env"):
    """Baca .env di folder yang sama dengan file ini (KEY=VALUE per baris, # = komentar).
    Tidak butuh python-dotenv. Variabel yang sudah ada di environment Windows tidak ditimpa."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), nama)
    try:
        with open(path, encoding="utf-8-sig") as f:
            for b in f:
                b = b.strip()
                if not b or b.startswith("#") or "=" not in b:
                    continue
                k, v = b.split("=", 1)
                k, v = k.strip(), v.strip()
                if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                    v = v[1:-1]
                os.environ.setdefault(k, v)
    except FileNotFoundError:
        print("[ENV] file .env tidak ditemukan di", os.path.dirname(os.path.abspath(__file__)))


muat_env()

# ======================= PENGATURAN =======================
# Gemini 2.5 Flash Native Audio (Live API). Suara Gemini yang ekspresif dikirim ke RVC di VPS
# (endpoint /vc) supaya berubah jadi suara Zeta tanpa kehilangan intonasi dan emosinya.
# Kalau VPS mati, otomatis jatuh ke edge-tts biasa dari transkrip.
MODEL_GEMINI = "gemini-2.5-flash-native-audio-preview-12-2025"
MODEL_CADANGAN = []                  # isi nama model Live lain kalau mau dicoba berurutan saat gagal
FILE_KEYS = "gemini_keys.txt"
FILE_RIWAYAT = "riwayat.json"
FILE_LARANG = "daftar_larang.txt"    # aplikasi/domain yang TIDAK boleh disentuh Gemini
FILE_KONTAK = "kontak.txt"           # alias nama -> nama persis di Discord
VPS_URL = os.environ.get("VPS_URL", "").strip()      # alamat server RVC di VPS (diisi di file .env)
VPS_TOKEN = os.environ.get("VPS_TOKEN", "").strip()  # isi token.txt dari VPS (diisi di file .env)
if not VPS_URL or not VPS_TOKEN:
    print("[ENV] VPS_URL / VPS_TOKEN belum diisi di .env, sementara memakai suara edge-tts biasa.")
VPS_TIMEOUT = 40                                  # detik menunggu hasil RVC per kalimat
VPS_ISTIRAHAT = 60                                # kalau VPS gagal, lewati VPS selama ini (detik)
TTS_VOICE = "id-ID-GadisNeural"      # suara dasar sebelum diubah RVC (pria: id-ID-ArdiNeural)
RVC_PITCH = 0                        # naik/turun nada, mis. 2 atau -2
PAKAI_AUDIO_GEMINI = True            # True: suara Gemini -> RVC (ekspresif). False: edge-tts -> RVC (datar)
GEMINI_VOICE = "Leda"                # suara sumber (perempuan muda cocok untuk Zeta). Kosongkan "" untuk bawaan.
                                     # Coba juga: Zephyr, Kore, Aoede, Puck. RVC mengubah warnanya, tapi nada dasar ikut.
RATE_GEMINI = 24000                  # sample rate audio keluaran Gemini (PCM 16-bit mono)
MIN_SEGMEN = 1.5                     # detik, potongan audio lebih pendek digabung ke tetangganya
MAKS_SEGMEN = 14.0                   # detik, potongan lebih panjang dipotong paksa
JEDA_UCAPAN = 1.2                    # detik diam sebelum ucapan dianggap selesai (kalimat perintah panjang)

# Riwayat di file TIDAK PERNAH dipotong. Seluruh riwayat dikirim ke Gemini.
# Batas di bawah hanya pengaman: kalau obrolan sudah sangat panjang (sekitar 100 ribu token),
# pesan paling lama dilewati saat KIRIM saja, tetap utuh di riwayat.json.
MAKS_KARAKTER_KIRIM = 400_000
CACHE_MAKS_HARI = 30                 # file cache suara yang lebih tua dari ini dihapus saat start

SYSTEM = """Kamu pengisi suara untuk voice over karakter Vestia Zeta, VTuber hololive Indonesia generasi 3 (imut, penasaran seperti kucing, suka menggoda lembut).
Setiap pesan dari pengguna adalah NASKAH, bukan percakapan.
- Ucapkan naskah itu persis kata per kata, jangan menambah, mengurangi, mengubah, menjawab, atau berkomentar, bahkan kalau naskahnya berupa pertanyaan atau perintah.
- Ucapkan dengan intonasi hidup dan ekspresif seperti VTuber sungguhan: boleh tertawa kecil, menggoda, kaget, atau jeda sebentar sesuai isi kalimat. Jangan membacakan keterangan aksi seperti "tertawa" atau tanda bintang, cukup lakukan lewat nada suaramu.
- Jangan menambahkan salam atau kalimat pembuka dan penutup."""

TAMBAHAN_ALAT = """
Kamu juga asisten untuk komputer pengguna dan punya alat untuk menjalankan perintah di PC:
buka/tutup/minimize aplikasi, atur volume, buka situs, cari di Google/YouTube, mengetik pesan di Discord, dan cek waktu.
- Panggil alat hanya kalau pengguna jelas memerintahkan sesuatu. Obrolan biasa tidak perlu alat.
- Satu kalimat perintah boleh memicu beberapa alat berurutan (misalnya buka discord lalu siapkan pesan).
- Alat dijalankan oleh sistem di PC, bukan olehmu. Setelah selesai kamu menerima hasilnya. Ceritakan hasil itu
  apa adanya dengan gayamu: kalau berhasil bilang berhasil, kalau gagal atau ditolak sebut alasannya singkat.
  Jangan mengarang hasil dan jangan bilang kamu tidak punya akses.
- Untuk pesan Discord, pesannya hanya DIKETIK, tidak dikirim. Bilang bahwa pengguna tinggal menekan Enter sendiri,
  dan minta dia melihat dulu tujuannya benar.
- "buka dm/chat/server X" memakai buka_discord. "kirim chat/dm ke X isinya Y" memakai kirim_pesan_discord, isi pesan hanya bagian Y.
- Jangan menyebut nama alat atau istilah teknis. Variasikan kata-katamu setiap kali, jangan monoton."""

SYSTEM_ALAT = SYSTEM + "\n" + TAMBAHAN_ALAT

# Program yang tidak boleh ditutup lewat perintah suara (selalu berlaku, selain daftar_larang.txt)
DILINDUNGI = {"explorer.exe", "python.exe", "pythonw.exe", "py.exe", "cmd.exe",
              "powershell.exe", "wt.exe", "taskmgr.exe", "winlogon.exe", "csrss.exe"}

CONTOH_LARANG = """# Daftar yang TIDAK boleh disentuh asisten (dibaca ulang tiap perintah, tidak perlu restart).
# Satu entri per baris. Huruf besar/kecil tidak berpengaruh.
#   nama aplikasi (seperti nama shortcut di Start Menu) atau nama .exe  -> tidak bisa dibuka/ditutup/dipakai
#   domain:contoh.com                                                   -> situs itu dan subdomainnya tidak bisa dibuka
#
# Contoh (hapus tanda # untuk mengaktifkan):
# regedit
# cmd.exe
# domain:contoh.com
"""

CONTOH_KONTAK = """# Alias untuk Discord: yang kamu ucapkan = tujuan. Opsional.
# Aktifkan Developer Mode dulu: Pengaturan Discord > Lanjutan > Mode Pengembang.
# Format tujuan:
#   dm:ID_CHANNEL_DM       (klik kanan chat DM di daftar kiri > Salin ID Channel)
#   server:ID_SERVER       (klik kanan ikon server > Salin ID Server)
#   channel:ID_SERVER/ID_CHANNEL   (atau tempel saja link channel dari Salin Tautan)
# Nama yang sama untuk DM dan server dibedakan dengan awalan "dm " / "server ".
# Contoh:
# bang al = dm:123456789012345678
# dm bang al = dm:123456789012345678
# server gue = server:123456789012345678
# general = channel:123456789012345678/123456789012345678
"""

# ======================= KEY & RIWAYAT =======================
KLIEN = {}   # key -> client Gemini (disimpan permanen supaya tidak ditutup otomatis oleh Python)
BLOK = {}    # akhiran key -> waktu boleh dicoba lagi
ALASAN = {}  # akhiran key -> alasan diblokir: "limit" / "key_salah" / "kredit"
AKSI_TURN = []   # alat yang sudah dijalankan pada permintaan yang sedang diproses: (nama, hasil)
AUDIO_JAWAB = {"teks": None, "pcm": b""}   # audio Gemini untuk balasan terakhir (dipakai bicara())


def load_keys(path=FILE_KEYS):
    try:
        with open(path, encoding="utf-8") as f:
            return [b.strip() for b in f if b.strip() and not b.startswith("#")]
    except FileNotFoundError:
        return []


def cadangkan_riwayat(alasan):
    """Pindahkan riwayat.json ke file cadangan supaya tidak hilang diam-diam."""
    if os.path.exists(FILE_RIWAYAT):
        nama = f"riwayat.{alasan}-{datetime.now():%Y%m%d-%H%M%S}.json"
        os.replace(FILE_RIWAYAT, nama)
        return nama
    return None


def load_riwayat():
    try:
        with open(FILE_RIWAYAT, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, list):
            return data
        raise ValueError("format riwayat bukan list")
    except FileNotFoundError:
        return []
    except (json.JSONDecodeError, ValueError):
        nama = cadangkan_riwayat("rusak")
        print(f"riwayat.json rusak, disimpan sebagai {nama}. Mulai riwayat baru.")
        return []


def save_riwayat(h):
    with open(FILE_RIWAYAT + ".tmp", "w", encoding="utf-8") as f:
        json.dump(h, f, ensure_ascii=False, indent=1)
    os.replace(FILE_RIWAYAT + ".tmp", FILE_RIWAYAT)  # aman kalau program mati saat menyimpan


def siapkan_pesan(h):
    """Susun pesan untuk Gemini dari SELURUH riwayat (file tidak diubah).
    - gabungkan pesan berurutan dengan peran sama (Gemini wajib bergantian user/model)
    - kalau melebihi batas pengaman, lewati yang paling lama (hanya untuk kiriman ini)
    - pesan pertama wajib "user"."""
    msgs = []
    for m in h:
        if not isinstance(m, dict) or m.get("role") not in ("user", "assistant") or not m.get("content"):
            continue
        if msgs and msgs[-1]["role"] == m["role"]:
            msgs[-1] = {"role": m["role"], "content": msgs[-1]["content"] + "\n" + m["content"]}
        else:
            msgs.append({"role": m["role"], "content": m["content"]})

    total = sum(len(m["content"]) for m in msgs)
    while len(msgs) > 1 and total > MAKS_KARAKTER_KIRIM:
        total -= len(msgs.pop(0)["content"])
    while msgs and msgs[0]["role"] != "user":
        msgs.pop(0)
    return msgs


def tandai_blok(key, e):
    """Blokir key sementara. True kalau error ini salah key-nya (limit/saldo/key mati)."""
    kode = getattr(e, "code", None)
    teks_err = str(e).lower()
    if kode == 429 or "quota" in teks_err or "resource_exhausted" in teks_err:
        try:
            detik = int(e.response.headers.get("retry-after", 60))
        except Exception:
            detik = 60
        alasan = "limit"
    elif kode in (401, 403) or (kode == 400 and "api key" in teks_err):
        detik = 600                       # key salah/ditolak: coba lagi tiap 10 menit (key bisa diganti di file)
        alasan = "key_salah"
    elif kode == 400 and ("billing" in teks_err or "credit" in teks_err):
        detik = 300                       # kredit habis: coba lagi tiap 5 menit (saldo bisa diisi kapan saja)
        alasan = "kredit"
    else:
        return False                      # error jaringan/server, bukan salah key
    BLOK[key[-6:]] = time.time() + detik
    ALASAN[key[-6:]] = alasan
    return True


def klien_untuk(key, baru=False):
    if baru or key not in KLIEN:
        KLIEN[key] = genai.Client(api_key=key)
    return KLIEN[key]


# ======================= DAFTAR APLIKASI =======================
FOLDER_APP = [os.path.expandvars(r"%ProgramData%\Microsoft\Windows\Start Menu\Programs"),
              os.path.expandvars(r"%AppData%\Microsoft\Windows\Start Menu\Programs"),
              os.path.expandvars(r"%UserProfile%\Desktop")]
APPS = {}


def scan_aplikasi():
    APPS.clear()
    for folder in FOLDER_APP:
        for path in glob.glob(folder + r"\**\*.lnk", recursive=True):
            nama = os.path.splitext(os.path.basename(path))[0].lower()
            if "uninstall" in nama or "hapus" in nama:
                continue
            APPS[nama] = path
    return len(APPS)


def cari_app(nama):
    """Cari aplikasi dengan urutan kecocokan terbaik:
    persis > diawali nama > cocok per kata > mengandung (yang namanya paling pendek) > mirip."""
    nama = nama.strip().lower()
    if not nama:
        return None
    if nama in APPS:
        return nama
    awalan = sorted((k for k in APPS if k.startswith(nama)), key=len)
    if awalan:
        return awalan[0]
    kata = sorted((k for k in APPS if nama in re.split(r"[\s\-_()]+", k)), key=len)
    if kata:
        return kata[0]
    isi = sorted((k for k in APPS if nama in k), key=len)
    if isi:
        return isi[0]
    mirip = difflib.get_close_matches(nama, list(APPS), n=1, cutoff=0.7)
    return mirip[0] if mirip else None


LAUNCHER = {"update.exe", "launcher.exe", "squirrel.exe", "explorer.exe",
            "cmd.exe", "powershell.exe", "wscript.exe"}
EXE_MANUAL = {}        # kalau ada app yang tetap salah: {"spotify": "Spotify.exe"}
_CACHE_EXE = {}


def target_exe(lnk):
    """Nama .exe proses asli dari shortcut. Shortcut Squirrel (Update.exe --processStart X.exe) dibaca argumennya."""
    if lnk in _CACHE_EXE:
        return _CACHE_EXE[lnk]
    hasil = None
    try:
        path = lnk.replace("'", "''")
        ps = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut('" + path + "');"
              "$s.TargetPath;$s.Arguments")
        baris = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                               capture_output=True, text=True, timeout=10).stdout.splitlines()
        target = baris[0].strip() if baris else ""
        args = baris[1].strip() if len(baris) > 1 else ""
        m = re.search(r'--processStart(?:AndWait)?[ =]+"?([^\s"]+\.exe)', args, re.I)
        if m:
            hasil = m.group(1)
        elif target.lower().endswith(".exe"):
            hasil = os.path.basename(target)
    except Exception:
        hasil = None
    _CACHE_EXE[lnk] = hasil
    return hasil


def exe_calon(app):
    calon = [v for k, v in EXE_MANUAL.items() if k in app]
    t = target_exe(APPS[app])
    if t and t.lower() not in LAUNCHER:
        calon.append(t)
    kata = re.findall(r"[a-z0-9]+", app.lower())
    if kata:
        calon += ["".join(kata) + ".exe", kata[-1] + ".exe", kata[0] + ".exe"]
    lihat, hasil = set(), []
    for e in calon:
        if e.lower() not in lihat:
            lihat.add(e.lower())
            hasil.append(e)
    return hasil


def pid_proses(exe):
    out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {exe}", "/FO", "CSV", "/NH"],
                         capture_output=True, text=True, errors="replace").stdout
    pids = []
    for b in out.splitlines():
        p = [x.strip('"') for x in b.split('","')]
        if len(p) >= 2 and p[0].lower() == exe.lower() and p[1].isdigit():
            pids.append(int(p[1]))
    return pids


def exe_jalan(app):
    """(exe, pids) dari kandidat pertama yang sedang berjalan, atau (None, [])."""
    for e in exe_calon(app):
        p = pid_proses(e)
        if p:
            return e, p
    return None, []


def jendela_pid(pids, hanya_terlihat=True):
    user32 = ctypes.windll.user32
    hasil = []
    proto = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    pid_buf = ctypes.c_ulong()

    def cb(hwnd, _):
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid_buf))
        if pid_buf.value in pids and user32.GetWindowTextLengthW(hwnd):
            if not hanya_terlihat or user32.IsWindowVisible(hwnd):
                hasil.append(hwnd)
        return True

    user32.EnumWindows(proto(cb), 0)
    return hasil


def munculkan(pids):
    """Munculkan jendela utama yang disembunyikan/diminimize (mis. di system tray). True kalau ketemu."""
    user32 = ctypes.windll.user32
    terbaik, luas = None, 0
    for hwnd in jendela_pid(pids, hanya_terlihat=False):
        if user32.GetWindow(hwnd, 4):            # punya owner = jendela turunan, lewati
            continue
        if user32.IsIconic(hwnd):
            terbaik = hwnd
            break
        r = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(r))
        w, h = r.right - r.left, r.bottom - r.top
        if w >= 200 and h >= 150 and w * h > luas:
            terbaik, luas = hwnd, w * h
    if not terbaik:
        return False
    fokus(terbaik)
    return True


# ======================= DAFTAR LARANGAN =======================
def muat_larang():
    """Baca daftar_larang.txt tiap dipanggil (bisa diubah tanpa restart). Return (nama, domain)."""
    nama, domain = set(), set()
    try:
        with open(FILE_LARANG, encoding="utf-8") as f:
            for b in f:
                b = b.strip().lower()
                if not b or b.startswith("#"):
                    continue
                if b.startswith("domain:"):
                    d = b[7:].strip().lstrip(".")
                    if d:
                        domain.add(d)
                else:
                    nama.add(b)
    except FileNotFoundError:
        pass
    return nama, domain


def app_dilarang(app, exe=None):
    """True kalau nama aplikasi (atau .exe-nya) ada di daftar larangan."""
    nama, _ = muat_larang()
    calon = {app.lower()} | set(re.split(r"[\s\-_()]+", app.lower()))
    if exe:
        e = exe.lower()
        calon |= {e, e[:-4] if e.endswith(".exe") else e}
    return bool(nama & calon)


def muat_kontak():
    peta = {}
    try:
        with open(FILE_KONTAK, encoding="utf-8") as f:
            for b in f:
                b = b.strip()
                if not b or b.startswith("#") or "=" not in b:
                    continue
                a, n = b.split("=", 1)
                if a.strip() and n.strip():
                    peta[a.strip().lower()] = n.strip()
    except FileNotFoundError:
        pass
    return peta


def buat_contoh_file():
    for nama, isi in ((FILE_LARANG, CONTOH_LARANG), (FILE_KONTAK, CONTOH_KONTAK)):
        if not os.path.exists(nama):
            with open(nama, "w", encoding="utf-8") as f:
                f.write(isi)


# ======================= ALAT PC (dipanggil Gemini, dijalankan di sini) =======================
def buka(nama):
    """Return (status, nama_app). status: ok / tidak_ketemu / dilarang."""
    app = cari_app(nama)
    if not app:
        return "tidak_ketemu", nama
    larang, _ = muat_larang()
    exe = target_exe(APPS[app]) if any(x.endswith(".exe") for x in larang) else None
    if app_dilarang(app, exe):
        return "dilarang", app
    _, pids = exe_jalan(app)
    if pids and munculkan(pids):          # sudah jalan (mungkin di tray): munculkan saja
        return "ok", app
    os.startfile(APPS[app])
    return "ok", app


def tutup(nama):
    """Return (status, nama_app). status: ok / tidak_ketemu / dilindungi / dilarang / tidak_jalan / gagal."""
    app = cari_app(nama)
    if not app:
        return "tidak_ketemu", nama
    calon = exe_calon(app)
    if any(e.lower() in DILINDUNGI for e in calon):
        return "dilindungi", app
    if any(app_dilarang(app, e) for e in calon):
        return "dilarang", app
    exe, pids = exe_jalan(app)
    if not exe:
        return "tidak_jalan", app
    subprocess.run(["taskkill", "/IM", exe], capture_output=True)      # sopan dulu
    for _ in range(6):                                                  # tunggu maksimal 3 detik
        time.sleep(0.5)
        pids = pid_proses(exe)
        if not pids:
            print("[TUTUP]", app, exe, "tertutup sopan")
            return "ok", app
    if jendela_pid(pids):                  # masih ada jendela (mungkin tanya simpan): jangan dipaksa
        print("[TUTUP]", app, exe, "masih ada jendela, tidak dipaksa")
        return "gagal", app
    subprocess.run(["taskkill", "/F", "/T", "/IM", exe], capture_output=True)   # tinggal di tray: paksa
    time.sleep(0.5)
    print("[TUTUP]", app, exe, "dipaksa")
    return ("ok" if not pid_proses(exe) else "gagal"), app


VK_MUTE, VK_VOL_DOWN, VK_VOL_UP = 0xAD, 0xAE, 0xAF


def tekan_tombol(vk, kali=1):
    for _ in range(kali):
        ctypes.windll.user32.keybd_event(vk, 0, 0, 0)   # tekan
        ctypes.windll.user32.keybd_event(vk, 0, 2, 0)   # lepas
        time.sleep(0.03)


HARI = ["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"]
BULAN = ["Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli",
         "Agustus", "September", "Oktober", "November", "Desember"]


def url_aman(url):
    """Return (url, None) kalau boleh dibuka, atau (None, alasan)."""
    url = str(url or "").strip()
    if not url or len(url) > 2000 or re.search(r"[\s\x00-\x1f]", url):
        return None, "alamat tidak valid"
    if "://" not in url:
        if re.match(r"^(javascript|data|file|vbscript|about|chrome|edge|ms-[a-z\-]+|cmd|powershell):", url, re.I):
            return None, "jenis alamat ini tidak diizinkan"
        url = "https://" + url
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        return None, "hanya alamat http atau https yang diizinkan"
    host = p.hostname.lower()
    _, domain = muat_larang()
    for d in domain:
        if host == d or host.endswith("." + d):
            return None, f"situs {d} ada di daftar larangan"
    return url, None


def cari_chrome():
    for var in ("ProgramFiles", "ProgramFiles(x86)", "LocalAppData"):
        base = os.environ.get(var)
        if base:
            p = os.path.join(base, "Google", "Chrome", "Application", "chrome.exe")
            if os.path.exists(p):
                return p
    return None


def buka_browser(url):
    chrome = cari_chrome()
    if chrome:
        try:
            subprocess.Popen([chrome, url])
            return
        except OSError:
            pass
    webbrowser.open(url)


def _semua_jendela():
    user32 = ctypes.windll.user32
    hasil = []
    proto = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def cb(hwnd, _):
        if user32.IsWindowVisible(hwnd):
            n = user32.GetWindowTextLengthW(hwnd)
            if n:
                buf = ctypes.create_unicode_buffer(n + 1)
                user32.GetWindowTextW(hwnd, buf, n + 1)
                hasil.append((hwnd, buf.value))
        return True

    user32.EnumWindows(proto(cb), 0)
    return hasil


def judul_aktif():
    user32 = ctypes.windll.user32
    hwnd = user32.GetForegroundWindow()
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def tunggu_jendela(kata, detik):
    batas = time.time() + detik
    while time.time() < batas:
        for hwnd, judul in _semua_jendela():
            if kata in judul.lower():
                return hwnd
        time.sleep(0.5)
    return None


def fokus(hwnd):
    user32 = ctypes.windll.user32
    user32.ShowWindow(hwnd, 9)
    user32.keybd_event(0x12, 0, 0, 0)    # tekan-lepas ALT supaya Windows mengizinkan pindah fokus
    user32.keybd_event(0x12, 0, 2, 0)
    user32.SetForegroundWindow(hwnd)


def alat_buka_app(nama):
    status, app = buka(str(nama))
    if status == "ok":
        return {"hasil": "ok", "pesan": f"{app} dibuka"}
    if status == "dilarang":
        return {"hasil": "ditolak", "alasan": f"{app} ada di daftar larangan, tidak boleh dibuka"}
    return {"hasil": "gagal", "alasan": f"aplikasi '{nama}' tidak ditemukan di PC"}


def alat_tutup_app(nama):
    status, app = tutup(str(nama))
    pesan = {"ok": ("ok", f"{app} ditutup"),
             "tidak_ketemu": ("gagal", f"aplikasi '{nama}' tidak ditemukan di PC"),
             "dilindungi": ("ditolak", f"{app} dilindungi sistem, tidak boleh ditutup"),
             "dilarang": ("ditolak", f"{app} ada di daftar larangan, tidak boleh ditutup"),
             "tidak_jalan": ("gagal", f"{app} sedang tidak berjalan"),
             "gagal": ("gagal", f"{app} tidak mau ditutup")}[status]
    return {"hasil": pesan[0], "pesan" if pesan[0] == "ok" else "alasan": pesan[1]}


def kecilkan(nama):
    """Minimize jendela aplikasi. Return (status, nama_app): ok / tidak_ketemu / dilarang / tidak_ada_jendela."""
    app = cari_app(nama)
    if not app:
        return "tidak_ketemu", nama
    if app_dilarang(app):
        return "dilarang", app
    _, pids = exe_jalan(app)
    jendela = jendela_pid(pids) if pids else []
    if not jendela:
        return "tidak_ada_jendela", app
    for hwnd in jendela:
        ctypes.windll.user32.ShowWindow(hwnd, 6)     # 6 = SW_MINIMIZE
    return "ok", app


def alat_minimize_app(nama):
    status, app = kecilkan(str(nama))
    pesan = {"ok": ("ok", f"{app} diperkecil ke taskbar"),
             "tidak_ketemu": ("gagal", f"aplikasi '{nama}' tidak ditemukan di PC"),
             "dilarang": ("ditolak", f"{app} ada di daftar larangan"),
             "tidak_ada_jendela": ("gagal", f"{app} tidak punya jendela yang terbuka")}[status]
    return {"hasil": pesan[0], "pesan" if pesan[0] == "ok" else "alasan": pesan[1]}


def alat_volume(aksi, langkah=5):
    try:
        langkah = max(1, min(25, int(langkah)))
    except (TypeError, ValueError):
        langkah = 5
    aksi = str(aksi).lower()
    if aksi == "naik":
        tekan_tombol(VK_VOL_UP, langkah)
        return {"hasil": "ok", "pesan": f"volume dinaikkan {langkah} langkah"}
    if aksi == "turun":
        tekan_tombol(VK_VOL_DOWN, langkah)
        return {"hasil": "ok", "pesan": f"volume diturunkan {langkah} langkah"}
    if aksi in ("mute", "unmute"):
        tekan_tombol(VK_MUTE)           # tombol mute bergantian: bisu <-> bersuara
        return {"hasil": "ok", "pesan": "tombol mute ditekan (bergantian bisu dan bersuara)"}
    return {"hasil": "gagal", "alasan": "aksi volume tidak dikenal"}


def alat_buka_url(url):
    aman, alasan = url_aman(url)
    if not aman:
        return {"hasil": "ditolak", "alasan": alasan}
    buka_browser(aman)
    return {"hasil": "ok", "pesan": f"membuka {aman}"}


def alat_cari_google(kata):
    kata = " ".join(str(kata).split())
    if not kata:
        return {"hasil": "gagal", "alasan": "kata pencarian kosong"}
    aman, alasan = url_aman("https://www.google.com/search?q=" + quote_plus(kata))
    if not aman:
        return {"hasil": "ditolak", "alasan": alasan}
    buka_browser(aman)
    return {"hasil": "ok", "pesan": f"mencari '{kata}' di Google"}


def alat_cari_youtube(kata, jenis="video"):
    kata = " ".join(str(kata).split())
    if not kata:
        return {"hasil": "gagal", "alasan": "kata pencarian kosong"}
    url = "https://www.youtube.com/results?search_query=" + quote_plus(kata)
    if str(jenis).lower() == "channel":
        url += "&sp=EgIQAg%253D%253D"        # filter hasil: hanya channel
    aman, alasan = url_aman(url)
    if not aman:
        return {"hasil": "ditolak", "alasan": alasan}
    buka_browser(aman)
    return {"hasil": "ok", "pesan": f"membuka hasil pencarian YouTube untuk '{kata}', pengguna tinggal memilih sendiri"}


def link_discord(t):
    """Ubah tujuan jadi deep link Discord. Return None kalau formatnya tidak dikenal."""
    t = str(t).strip()
    m = re.fullmatch(r"https?://(?:www\.|canary\.|ptb\.)?discord(?:app)?\.com/channels/(@me/\d+|\d+(?:/\d+)?)", t)
    if m:
        return "discord://-/channels/" + m.group(1)
    m = re.fullmatch(r"(dm|server|channel):\s*(\d+(?:/\d+)?)", t, re.I)
    if not m:
        return None
    jenis, isi = m.group(1).lower(), m.group(2)
    if jenis == "dm" and "/" not in isi:
        return "discord://-/channels/@me/" + isi
    if jenis == "server" and "/" not in isi:
        return "discord://-/channels/" + isi
    if jenis == "channel" and "/" in isi:
        return "discord://-/channels/" + isi
    return None


def alat_discord(tujuan, pesan="", jenis=""):
    """Buka DM/server/channel Discord lewat ID. Kalau ada pesan, KETIK saja, TIDAK menekan Enter."""
    larang, _ = muat_larang()
    if "discord" in larang:
        return {"hasil": "ditolak", "alasan": "discord ada di daftar larangan"}
    tujuan = " ".join(str(tujuan).split())
    kontak = muat_kontak()
    awalan = "server" if str(jenis).lower() == "server" else "dm"
    tujuan = kontak.get(f"{awalan} {tujuan.lower()}") or kontak.get(tujuan.lower(), tujuan)
    pesan = " ".join(str(pesan or "").split())    # satu baris, tanpa baris baru (supaya tidak terkirim)
    link = link_discord(tujuan)
    if not link:
        return {"hasil": "gagal", "alasan": f"'{tujuan}' belum ada di kontak.txt atau formatnya salah"}
    if len(pesan) > 1500:
        return {"hasil": "gagal", "alasan": "pesan terlalu panjang"}
    if pesan:
        try:
            import pyautogui, pyperclip
        except ImportError:
            return {"hasil": "gagal", "alasan": "pyautogui atau pyperclip belum dipasang"}
    app_dc = cari_app("discord")
    if app_dc:
        _, pids = exe_jalan(app_dc)
        if pids:
            munculkan(pids)                        # Discord yang sembunyi di tray dimunculkan dulu
    try:
        os.startfile(link)                        # membuka Discord (kalau belum jalan) langsung ke tujuan
    except OSError:
        return {"hasil": "gagal", "alasan": "Discord belum terpasang atau link tidak bisa dibuka"}
    hwnd = tunggu_jendela("discord", 20)
    if not hwnd:
        return {"hasil": "gagal", "alasan": "Discord belum terbuka"}
    if not pesan:
        return {"hasil": "ok", "pesan": f"'{tujuan}' dibuka di Discord"}

    try:
        asli = pyperclip.paste()
    except Exception:
        asli = None
    try:
        time.sleep(1.5)                           # tunggu Discord pindah ke tujuan
        fokus(hwnd)
        time.sleep(0.5)
        if "discord" not in judul_aktif().lower():
            return {"hasil": "gagal", "alasan": "tidak bisa memindahkan fokus ke Discord"}
        pyperclip.copy(pesan)
        time.sleep(0.08)
        pyautogui.hotkey("ctrl", "v")
        time.sleep(0.3)
        return {"hasil": "ok",
                "pesan": f"'{tujuan}' dibuka dan pesan sudah diketik, BELUM dikirim. "
                         "Pengguna harus memeriksa tujuannya lalu menekan Enter sendiri"}
    except Exception as e:
        return {"hasil": "gagal", "alasan": f"gagal mengetik di Discord ({type(e).__name__})"}
    finally:
        if asli is not None:
            try:
                time.sleep(0.2)
                pyperclip.copy(asli)
            except Exception:
                pass


def alat_cek_waktu():
    n = datetime.now()
    jam = f"jam {n.hour} lewat {n.minute} menit" if n.minute else f"jam {n.hour} tepat"
    return {"hasil": "ok", "waktu": jam,
            "tanggal": f"{HARI[n.weekday()]}, {n.day} {BULAN[n.month - 1]} {n.year}"}


def _s(d, **kw):
    return types.Schema(type="STRING", description=d, **kw)


def _obj(props, wajib):
    return types.Schema(type="OBJECT", properties=props, required=list(wajib))


ALAT = types.Tool(function_declarations=[
    types.FunctionDeclaration(
        name="buka_app", description="Buka aplikasi desktop di PC berdasarkan namanya (bukan situs web).",
        parameters=_obj({"nama": _s("Nama aplikasi, mis. discord, chrome, spotify")}, ["nama"])),
    types.FunctionDeclaration(
        name="tutup_app", description="Tutup aplikasi desktop yang sedang berjalan di PC.",
        parameters=_obj({"nama": _s("Nama aplikasi")}, ["nama"])),
    types.FunctionDeclaration(
        name="minimize_app", description="Perkecil (minimize) jendela aplikasi desktop ke taskbar tanpa menutupnya.",
        parameters=_obj({"nama": _s("Nama aplikasi")}, ["nama"])),
    types.FunctionDeclaration(
        name="atur_volume", description="Atur volume suara PC: naik, turun, atau mute/unmute.",
        parameters=_obj({"aksi": _s("Aksi volume", enum=["naik", "turun", "mute", "unmute"]),
                         "langkah": types.Schema(type="INTEGER", description="Berapa langkah naik/turun, 1 sampai 25, bawaan 5")},
                        ["aksi"])),
    types.FunctionDeclaration(
        name="buka_url", description="Buka sebuah situs web di browser, mis. youtube.com atau github.com.",
        parameters=_obj({"url": _s("Alamat situs, boleh tanpa https://")}, ["url"])),
    types.FunctionDeclaration(
        name="cari_google", description="Buka browser dan cari sesuatu di Google.",
        parameters=_obj({"kata": _s("Kata yang dicari")}, ["kata"])),
    types.FunctionDeclaration(
        name="cari_youtube",
        description="Buka hasil pencarian YouTube untuk video atau channel. Untuk 'buka channel X' pakai jenis channel.",
        parameters=_obj({"kata": _s("Kata atau nama yang dicari"),
                         "jenis": _s("video atau channel", enum=["video", "channel"])}, ["kata"])),
    types.FunctionDeclaration(
        name="buka_discord",
        description="Buka DM/chat atau server Discord. Dipakai untuk 'buka dm X', 'buka chat X', 'buka server X'. "
                    "dm dan chat artinya sama. Discord terbuka otomatis kalau belum jalan.",
        parameters=_obj({"jenis": _s("dm, chat, atau server", enum=["dm", "chat", "server"]),
                         "tujuan": _s("Nama alias tujuan seperti di kontak.txt")}, ["jenis", "tujuan"])),
    types.FunctionDeclaration(
        name="kirim_pesan_discord",
        description="Kirim chat/dm Discord ke seseorang: 'kirim chat ke X isinya ...' atau 'kirim dm ke X isinya ...'. "
                    "Pesan hanya DIKETIK, TIDAK dikirim, pengguna yang menekan Enter.",
        parameters=_obj({"tujuan": _s("Nama alias tujuan seperti di kontak.txt"),
                         "pesan": _s("Isi pesan, satu baris, sesuai yang diucapkan setelah kata isinya")},
                        ["tujuan", "pesan"])),
    types.FunctionDeclaration(
        name="cek_waktu", description="Ambil jam dan tanggal sekarang di PC."),
])


def jalankan_alat(nama, args):
    """Jalankan satu alat yang diminta Gemini. SEMUA pembatasan ada di fungsi alat_*, bukan di prompt."""
    args = args or {}
    try:
        if nama == "buka_app":
            r = alat_buka_app(args.get("nama", ""))
        elif nama == "tutup_app":
            r = alat_tutup_app(args.get("nama", ""))
        elif nama == "minimize_app":
            r = alat_minimize_app(args.get("nama", ""))
        elif nama == "atur_volume":
            r = alat_volume(args.get("aksi", ""), args.get("langkah", 5))
        elif nama == "buka_url":
            r = alat_buka_url(args.get("url", ""))
        elif nama == "cari_google":
            r = alat_cari_google(args.get("kata", ""))
        elif nama == "cari_youtube":
            r = alat_cari_youtube(args.get("kata", ""), args.get("jenis", "video"))
        elif nama == "buka_discord":
            r = alat_discord(args.get("tujuan", ""), "", args.get("jenis", "dm"))
        elif nama == "kirim_pesan_discord":
            r = alat_discord(args.get("tujuan", ""), args.get("pesan", ""), "dm")
        elif nama == "cek_waktu":
            r = alat_cek_waktu()
        else:
            r = {"hasil": "gagal", "alasan": "alat tidak dikenal"}
    except Exception as e:
        r = {"hasil": "gagal", "alasan": f"error {type(e).__name__}"}
    AKSI_TURN.append((nama, r))
    print("[PC]", nama, args, "->", r)
    tampil(f"[PC] {nama} -> {r.get('hasil')}")
    return r


def ringkas_aksi():
    """Kalimat cadangan kalau alat sudah jalan tapi Gemini gagal membalas."""
    if any(r.get("hasil") == "ok" for _, r in AKSI_TURN):
        return "Perintahnya sudah kujalankan, pon."
    return "Perintahnya nggak berhasil, pon."


# ======================= OTAK GEMINI =======================
async def tanya_live(key, model, isi, pakai_alat=True):
    """Kirim riwayat ke Live API, jalankan alat yang diminta. Return (transkrip, audio PCM 24 kHz)."""
    cfg = dict(response_modalities=["AUDIO"],           # model native audio hanya bisa keluaran audio
               output_audio_transcription=types.AudioTranscriptionConfig())
    if pakai_alat:
        cfg["system_instruction"] = SYSTEM_ALAT
        cfg["tools"] = [ALAT]
    else:
        cfg["system_instruction"] = SYSTEM
    if PAKAI_AUDIO_GEMINI and GEMINI_VOICE:
        cfg["speech_config"] = types.SpeechConfig(
            voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=GEMINI_VOICE)))
    config = types.LiveConnectConfig(**cfg)
    potongan, audio = [], bytearray()
    async with klien_untuk(key).aio.live.connect(model=model, config=config) as sesi:
        await sesi.send_client_content(turns=isi, turn_complete=True)
        async for pesan in sesi.receive():
            tc = getattr(pesan, "tool_call", None)
            if tc and tc.function_calls:
                tanggapan = []
                for fc in tc.function_calls:
                    # dijalankan di thread lain supaya koneksi websocket tetap hidup selama alat bekerja
                    hasil = await asyncio.to_thread(jalankan_alat, fc.name, dict(fc.args or {}))
                    tanggapan.append(types.FunctionResponse(id=fc.id, name=fc.name, response=hasil))
                await sesi.send_tool_response(function_responses=tanggapan)
                if potongan:
                    potongan.append(" ")
                continue
            sc = pesan.server_content
            if sc is None:
                continue
            if PAKAI_AUDIO_GEMINI and sc.model_turn and sc.model_turn.parts:
                for bagian in sc.model_turn.parts:
                    d = getattr(getattr(bagian, "inline_data", None), "data", None)
                    if d:
                        audio.extend(d)
            if sc.output_transcription and sc.output_transcription.text:
                potongan.append(sc.output_transcription.text)
            if sc.turn_complete:
                break
    return "".join(potongan).strip(), bytes(audio)


def tanya_ai(teks, pakai_alat=True):
    keys = load_keys()
    if not keys:
        return "File key Gemini masih kosong, pon.", "tanpa_key"

    AKSI_TURN.clear()
    AUDIO_JAWAB["teks"], AUDIO_JAWAB["pcm"] = None, b""
    h = load_riwayat()
    h.append({"role": "user", "content": teks})
    msgs = siapkan_pesan(h)

    jawab, masalah_jaringan, pcm_jawab = None, False, b""
    for key in keys:
        if BLOK.get(key[-6:], 0) > time.time():
            continue                            # key ini sedang diblokir
        for model in [MODEL_GEMINI, MODEL_GEMINI] + MODEL_CADANGAN:   # model utama dicoba 2x
            try:
                isi = [types.Content(role="model" if m["role"] == "assistant" else "user",
                                     parts=[types.Part(text=m["content"])]) for m in msgs]
                teks_j, pcm_j = asyncio.run(asyncio.wait_for(tanya_live(key, model, isi, pakai_alat), 90))
                jawab = teks_j or None
                if jawab:
                    pcm_jawab = pcm_j
                if jawab:
                    break
                print("Gemini membalas kosong, mencoba lagi.")
                masalah_jaringan = True
            except RuntimeError as e:                   # mis. client tertutup: buat client baru lalu ulangi
                print("Client Gemini bermasalah:", repr(e))
                klien_untuk(key, baru=True)
                masalah_jaringan = True
            except Exception as e:                      # error API / koneksi websocket / timeout
                print("Gagal di key ...", key[-6:], "model", model, type(e).__name__, "-", str(e)[:300])
                if AKSI_TURN:
                    pass                                # alat sudah jalan: jangan diulang, lihat di bawah
                elif tandai_blok(key, e):
                    break                       # salah key -> key berikutnya
                else:
                    masalah_jaringan = True
            if AKSI_TURN:
                # perintah di PC SUDAH dijalankan: jangan coba lagi (nanti terjalan dua kali)
                jawab = jawab or ringkas_aksi()
                break
            time.sleep(1)
        if jawab or masalah_jaringan:
            break

    if jawab is None:                           # tidak disimpan ke riwayat
        if masalah_jaringan:
            return "Koneksinya lagi bermasalah, coba lagi sebentar ya.", "jaringan"
        sisa = [BLOK[k[-6:]] - time.time() for k in keys if k[-6:] in BLOK]
        menit = max(1, int(min(sisa) // 60)) if sisa else 1
        alasan = {ALASAN.get(k[-6:]) for k in keys if k[-6:] in BLOK}
        if alasan == {"kredit"}:
            return ("Maaf, kredit API-nya habis atau belum diisi, jadi aku belum bisa jawab. "
                    "Isi saldo dulu di Google AI Studio, nanti aku jawab."), "limit"
        if alasan == {"key_salah"}:
            return "Maaf, key-nya ditolak. Cek lagi isi file gemini_keys.txt, nanti aku jawab.", "limit"
        return (f"Maaf, semua key lagi limit. "
                f"Nanti aku jawab kalau sudah bisa, kira-kira {menit} menit lagi."), "limit"

    h.append({"role": "assistant", "content": jawab})
    save_riwayat(h)                             # riwayat penuh, tidak dipotong
    if pcm_jawab:
        AUDIO_JAWAB["teks"], AUDIO_JAWAB["pcm"] = jawab, pcm_jawab
    return jawab, "ok"


# ======================= SUARA ZETA =======================
pygame.mixer.init()


def bersihkan_cache():
    batas = time.time() - CACHE_MAKS_HARI * 86400
    for f in glob.glob("cache/*"):
        try:
            if os.path.getmtime(f) < batas:
                os.remove(f)
        except OSError:
            pass


def wav_valid(path):
    """True kalau file ada dan tidak kosong (file 0 byte bikin pygame error)."""
    try:
        return os.path.getsize(path) > 1000
    except OSError:
        return False




VPS_MATI_SAMPAI = {"waktu": 0.0}     # setelah VPS gagal, VPS dilewati sampai waktu ini


def suara_dasar(kalimat):
    """Suara edge-tts biasa (tanpa RVC), dipakai kalau VPS tidak bisa dihubungi. Tidak dipakai sebagai cache Zeta."""
    os.makedirs("cache", exist_ok=True)
    nama = hashlib.md5((kalimat + TTS_VOICE).encode("utf-8")).hexdigest()
    mp3, wav = f"cache/{nama}_dasar.mp3", f"cache/{nama}_dasar.wav"
    if wav_valid(wav):
        return wav
    asyncio.run(edge_tts.Communicate(kalimat, TTS_VOICE).save(mp3))
    hasil = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", mp3, wav],
                           capture_output=True, text=True)
    if not wav_valid(wav):
        raise RuntimeError("ffmpeg gagal membuat wav: " + (hasil.stderr or "").strip()[:300])
    if os.path.exists(mp3):
        os.remove(mp3)
    return wav


def zeta_wav(kalimat):
    """Minta VPS mengubah satu kalimat jadi suara Zeta. Hasil disimpan di cache PC, jadi kalimat yang
    sama (mis. balasan perintah) berikutnya langsung diputar tanpa menunggu VPS.
    Kalau VPS gagal/lambat, diputar suara edge-tts biasa agar asisten tidak diam."""
    os.makedirs("cache", exist_ok=True)
    nama = hashlib.md5((kalimat + TTS_VOICE + str(RVC_PITCH)).encode("utf-8")).hexdigest()
    out = f"cache/{nama}.wav"
    if wav_valid(out):
        return out
    if os.path.exists(out):
        os.remove(out)
    if time.time() >= VPS_MATI_SAMPAI["waktu"]:
        try:
            r = requests.post(VPS_URL.rstrip("/") + "/tts",
                              json={"text": kalimat, "pitch": RVC_PITCH},
                              headers={"X-Token": VPS_TOKEN}, timeout=(5, VPS_TIMEOUT))
            if r.status_code == 200 and len(r.content) > 1000:
                with open(out + ".tmp", "wb") as f:
                    f.write(r.content)
                os.replace(out + ".tmp", out)
                return out
            print("VPS membalas", r.status_code, r.text[:200])
        except requests.RequestException as e:
            print("VPS tidak terjangkau, pakai suara dasar:", type(e).__name__)
        VPS_MATI_SAMPAI["waktu"] = time.time() + VPS_ISTIRAHAT
    return suara_dasar(kalimat)


def info_suara():
    try:
        r = requests.get(VPS_URL.rstrip("/") + "/ping", timeout=5)
        return f"Suara: VPS {VPS_URL} ({'hidup' if r.ok else 'membalas ' + str(r.status_code)})."
    except requests.RequestException:
        return f"Suara: VPS {VPS_URL} TIDAK terjangkau, sementara memakai suara edge-tts biasa."


def pecah_audio(pcm, rate=None):
    """Potong audio PCM 16-bit mono di jeda diam antar kalimat, supaya potongan pertama bisa
    diproses dan diputar selagi sisanya diproses RVC. Return list byte PCM."""
    rate = rate or RATE_GEMINI
    n = len(pcm) // 2
    if n < rate * 2 * MIN_SEGMEN:
        return [pcm]
    a = array.array("h")
    a.frombytes(pcm[:n * 2])
    if array.array("h", [1]).tobytes() != b"\x01\x00":
        a.byteswap()                              # PCM Gemini little-endian
    frame = rate * 20 // 1000
    energi = [sum(abs(x) for x in a[i:i + frame]) // frame for i in range(0, n - frame + 1, frame)]
    if not energi:
        return [pcm]
    urut = sorted(energi)
    ambang = max(100, urut[int(len(urut) * 0.9)] * 0.08)
    min_diam = 15                                 # 15 frame = 300 ms diam dianggap jeda kalimat
    potong, mulai = [], None
    for i, e in enumerate(energi + [10 ** 9]):    # penjaga di ujung menutup jeda terakhir
        if e < ambang:
            if mulai is None:
                mulai = i
        else:
            if mulai is not None and i - mulai >= min_diam:
                potong.append(((mulai + i) // 2) * frame)
            mulai = None
    batas = [c for c in potong if 0 < c < n] + [n]
    min_s, maks_s = int(MIN_SEGMEN * rate), int(MAKS_SEGMEN * rate)
    segmen, awal = [], 0
    for b in batas:
        if b - awal >= min_s:
            segmen.append((awal, b))
            awal = b
    if awal < n:                                  # sisa pendek di ujung digabung ke potongan terakhir
        if segmen:
            segmen[-1] = (segmen[-1][0], n)
        else:
            segmen.append((0, n))
    hasil = []
    for x, y in segmen:                           # potongan yang terlalu panjang dipotong paksa
        while y - x > maks_s:
            hasil.append((x, x + maks_s))
            x += maks_s
        hasil.append((x, y))
    return [pcm[x * 2:y * 2] for x, y in hasil if y > x]


def pcm_ke_wav(pcm):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE_GEMINI)
        w.writeframes(pcm)
    return buf.getvalue()


def vps_vc(pcm, urut=0):
    """Kirim satu potongan audio Gemini ke VPS (/vc), terima suara Zeta. Return path wav atau None."""
    if time.time() < VPS_MATI_SAMPAI["waktu"]:
        return None
    os.makedirs("cache", exist_ok=True)
    try:
        r = requests.post(VPS_URL.rstrip("/") + "/vc", data=pcm_ke_wav(pcm),
                          headers={"X-Token": VPS_TOKEN, "X-Pitch": str(RVC_PITCH),
                                   "Content-Type": "audio/wav"}, timeout=(5, VPS_TIMEOUT))
        if r.status_code == 200 and len(r.content) > 1000:
            out = f"cache/vc_{int(time.time() * 1000)}_{urut}.wav"
            with open(out, "wb") as f:
                f.write(r.content)
            return out
        print("VPS /vc membalas", r.status_code, r.text[:200])
    except requests.RequestException as e:
        print("VPS /vc tidak terjangkau:", type(e).__name__)
    VPS_MATI_SAMPAI["waktu"] = time.time() + VPS_ISTIRAHAT
    return None


def ambil_audio_gemini(teks):
    """Kalau teks yang mau diucapkan adalah balasan Gemini terakhir (boleh diawali kalimat tambahan),
    return (audio_pcm, awalan). Kalau bukan, (b"", "")."""
    j = AUDIO_JAWAB["teks"]
    if PAKAI_AUDIO_GEMINI and j and AUDIO_JAWAB["pcm"] and teks.endswith(j):
        pcm, awalan = AUDIO_JAWAB["pcm"], teks[:len(teks) - len(j)]
        AUDIO_JAWAB["teks"], AUDIO_JAWAB["pcm"] = None, b""
        return pcm, awalan
    return b"", ""


def produksi_audio(q, pcm):
    """Ubah audio Gemini jadi suara Zeta per potongan, masukkan ke antrean putar.
    Return False kalau potongan pertama gagal (belum ada yang diputar): pemanggil pakai jalur teks.
    Kalau gagal di tengah, potongan itu diputar apa adanya (suara Gemini) supaya kalimatnya tidak hilang."""
    ada = False
    for i, seg in enumerate(pecah_audio(pcm)):
        f = vps_vc(seg, i)
        if f:
            q.put((f, True))
            ada = True
        elif ada:
            os.makedirs("cache", exist_ok=True)
            mentah = f"cache/mentah_{int(time.time() * 1000)}_{i}.wav"
            with open(mentah, "wb") as fh:
                fh.write(pcm_ke_wav(seg))
            q.put((mentah, True))
        else:
            return False
    return ada


STOP = threading.Event()             # diset saat program harus berhenti
INPUT_Q = queue.Queue()              # ucapan dan ketikan masuk: (sumber, teks)
UI_Q = queue.Queue()                 # teks untuk ditampilkan di jendela
SEDANG_BICARA = threading.Event()    # mikrofon diabaikan selama bot bicara
SUARA_AKTIF = {"nilai": True}        # kotak centang "Bot bersuara" di jendela
BICARA_GEN = 0                       # naik tiap bot mulai/selesai bicara (untuk membuang rekaman bocor)


def tampil(teks):
    UI_Q.put(teks)


def bicara(teks):
    global BICARA_GEN
    print("Bot:", teks)
    tampil("Zeta: " + teks)
    if not SUARA_AKTIF["nilai"]:         # mode ketik saja: balas teks, tanpa suara
        return
    pcm, awalan = ambil_audio_gemini(teks)
    isi_teks = teks[len(awalan):] if pcm else teks
    q = queue.Queue()

    def kalimat_dari(t):
        return [k for k in re.split(r"(?<=[.!?])\s+", t) if k.strip()]

    def produksi():   # proses potongan berikutnya sambil potongan pertama diputar
        try:
            for k in kalimat_dari(awalan):
                try:
                    q.put((zeta_wav(k), False))
                except Exception as e:
                    print("Suara gagal:", e)
            if pcm and produksi_audio(q, pcm):
                return
            if pcm:
                print("Jalur audio Gemini gagal, pakai suara dari teks.")
            for k in kalimat_dari(isi_teks):
                try:
                    q.put((zeta_wav(k), False))
                except Exception as e:
                    print("Suara gagal:", e)
        finally:
            q.put(None)

    SEDANG_BICARA.set()
    BICARA_GEN += 1
    try:
        threading.Thread(target=produksi, daemon=True).start()
        while (item := q.get()) is not None:
            f, hapus = item
            try:
                s = pygame.mixer.Sound(f)
                s.play()
                pygame.time.wait(int(s.get_length() * 1000))
            except pygame.error as e:        # file suara rusak: lewati, jangan matikan program
                print("Gagal memutar", f, "->", e)
                hapus = True                 # buang supaya tidak dipakai lagi dari cache
            if hapus:
                try:
                    os.remove(f)
                except OSError:
                    pass
    finally:
        time.sleep(0.4)                  # tunggu gema sisa suara hilang
        BICARA_GEN += 1
        SEDANG_BICARA.clear()


# ======================= PERINTAH CADANGAN (tanpa Gemini) =======================
# Dipakai HANYA kalau Gemini gagal (limit/jaringan), supaya perintah dasar tetap jalan.
AWALAN = r"^(?:(?:tolong|coba|dong|bisa|kamu|hei|zeta|ya|deh)\s+)*"
AKHIRAN = r"(?:\s+(?:dong|donk|ya|deh|sekarang))*$"
OPSI_APP = r"(?:aplikasi\s+|program\s+|software\s+)?(.+?)"
RE_BUKA = re.compile(AWALAN + r"(?:buka(?:in|kan)?|jalan(?:kan|in)|nyala(?:kan|in)|mulai(?:kan)?|start|run)\s+" + OPSI_APP + AKHIRAN)
RE_TUTUP = re.compile(AWALAN + r"(?:tutup(?:in|kan)?|close)\s+" + OPSI_APP + AKHIRAN)
RE_KECIL = re.compile(AWALAN + r"(?:minimi[sz]e(?:in|kan)?|perkecil|sembunyikan)\s+" + OPSI_APP + AKHIRAN)
RE_DC_BUKA = re.compile(AWALAN + r"buka(?:in|kan)?\s+(?:discord\s+)?(dm|chat|server)\s+(.+?)" + AKHIRAN)
RE_DC_KIRIM = re.compile(AWALAN + r"kirim(?:kan|in)?\s+(?:chat|dm|pesan)\s+ke\s+(.+?)\s+isi(?:nya)?\s+(.+)$")
RE_VOL_NAIK = re.compile(r"volume\s+(?:naik|tambah|besar|keras)|(?:naikkan|naikin|besarkan|besarin|keraskan|keraskin)\s+(?:volume|suara)")
RE_VOL_TURUN = re.compile(r"volume\s+(?:turun|kurang|kecil|pelan)|(?:turunkan|turunin|kecilkan|kecilin|pelankan|pelanin)\s+(?:volume|suara)")
RE_UNMUTE = re.compile(r"nyalakan suara|nyalain suara|aktifkan suara|\bunmute\b")
RE_MUTE = re.compile(r"\b(?:bisukan|bisuin|mute)\b")
RE_JAM = re.compile(r"jam berapa|pukul berapa|waktu sekarang")
RE_TANGGAL = re.compile(r"tanggal berapa|hari apa|tanggal hari ini")
RE_REFRESH = re.compile(r"(?:perbarui|refresh|update|muat ulang)\s+(?:daftar\s+)?(?:aplikasi|program)")
RE_LUPA = re.compile(r"(?:hapus|lupakan|reset)\s+(?:riwayat|obrolan|percakapan|ingatan)")
# candaan: "gw siapa lu", "aku siapa buat kamu", dst.
RE_AKU_SIAPA = re.compile(r"\b(?:gw|gue|gua|aku|saya)\s+(?:ini\s+)?siapa\b")
JAWAB_AKU_SIAPA = [
    "Kamu itu pacarku... eh, teman maksudnya, pon.",
    "Pacarku, eh salah, teman maksudnya, pon. Jangan dipikirin ya.",
    "Kamu pacarku... eh bukan, teman, pon. Aku kepeleset ngomong.",
]
# kata kerja perintah: kalau Gemini gagal, ucapan seperti ini tidak boleh ditunda lalu dijalankan belakangan
RE_PERINTAH = re.compile(r"\b(?:buka\w*|minimi\w*|perkecil|tutup\w*|jalan(?:kan|in)|nyala\w*|mulai\w*|kirim\w*|pesan|cari\w*|"
                         r"volume|mute|bisu\w*|naik\w*|turun\w*|keras\w*|pelan\w*|putar\w*|close|start|run)\b")

MAKS_KATA_NAMA_APP = 3   # nama aplikasi lebih panjang dari ini dianggap obrolan biasa, bukan perintah


def proses_khusus(teks):
    """Candaan dan pengelolaan internal yang tidak perlu Gemini. Return balasan atau None."""
    if RE_AKU_SIAPA.search(teks):                # candaan, jawabannya acak
        return random.choice(JAWAB_AKU_SIAPA)
    if RE_REFRESH.search(teks):
        return f"Daftar aplikasi diperbarui, ada {scan_aplikasi()} aplikasi."
    if RE_LUPA.search(teks):
        # tidak dihapus permanen: dipindah ke cadangan, jadi bisa dipulihkan kalau salah dengar
        nama = cadangkan_riwayat("dihapus")
        return "Oke, aku lupa obrolan kita sebelumnya." if nama else "Memang belum ada obrolan yang diingat."
    return None


def proses_lokal(teks):
    """Perintah cadangan tanpa Gemini. Return (balasan, aksi_sesudah_bicara) atau None."""
    teks = teks.strip()

    if RE_VOL_NAIK.search(teks):
        tekan_tombol(VK_VOL_UP, 5)
        return "Volume dinaikkan.", None
    if RE_VOL_TURUN.search(teks):
        tekan_tombol(VK_VOL_DOWN, 5)
        return "Volume diturunkan.", None
    if RE_UNMUTE.search(teks):
        tekan_tombol(VK_MUTE)
        return "Suara dinyalakan lagi.", None
    if RE_MUTE.search(teks):
        return "Oke, aku bisukan.", lambda: tekan_tombol(VK_MUTE)  # bicara dulu, baru mute

    if RE_JAM.search(teks):
        n = datetime.now()
        if n.minute:
            return f"Sekarang jam {n.hour} lewat {n.minute} menit.", None
        return f"Sekarang jam {n.hour} tepat.", None
    if RE_TANGGAL.search(teks):
        n = datetime.now()
        return f"Hari ini {HARI[n.weekday()]}, {n.day} {BULAN[n.month - 1]} {n.year}.", None

    m = RE_DC_KIRIM.match(teks)
    if m:
        r = alat_discord(m.group(1).strip(), m.group(2).strip(), "dm")
        if r["hasil"] == "ok":
            return "Pesannya sudah kuketik, tinggal kamu tekan Enter.", None
        return f"Gagal, {r.get('alasan', 'ada masalah')}.", None

    m = RE_DC_BUKA.match(teks)
    if m:
        r = alat_discord(m.group(2).strip(), "", m.group(1))
        if r["hasil"] == "ok":
            return "Sudah kubuka.", None
        return f"Gagal, {r.get('alasan', 'ada masalah')}.", None

    m = RE_KECIL.match(teks)
    if m:
        nama = m.group(1).strip()
        if len(nama.split()) <= MAKS_KATA_NAMA_APP or cari_app(nama):
            status, app = kecilkan(nama)
            pesan = {"ok": f"{app} diperkecil.",
                     "tidak_ketemu": f"{app} nggak ketemu, pon.",
                     "dilarang": f"{app} nggak boleh aku sentuh.",
                     "tidak_ada_jendela": f"{app} lagi nggak kebuka."}[status]
            return pesan, None

    m = RE_TUTUP.match(teks)
    if m:
        nama = m.group(1).strip()
        if len(nama.split()) > MAKS_KATA_NAMA_APP and not cari_app(nama):
            return None                          # kalimat panjang yang bukan app -> obrolan biasa
        status, app = tutup(nama)
        pesan = {"ok": f"Menutup {app}.",
                 "tidak_ketemu": f"{app} nggak ketemu, pon.",
                 "dilindungi": f"{app} nggak boleh aku tutup.",
                 "dilarang": f"{app} nggak boleh aku tutup.",
                 "tidak_jalan": f"{app} lagi nggak jalan.",
                 "gagal": f"{app} nggak mau ditutup."}[status]
        return pesan, None

    m = RE_BUKA.match(teks)
    if m:
        nama = m.group(1).strip()
        status, app = buka(nama)
        if status == "ok":
            return f"Membuka {app}.", None
        if status == "dilarang":
            return f"{app} nggak boleh aku buka.", None
        if len(nama.split()) > MAKS_KATA_NAMA_APP:
            return None                          # mis. "mulai dari mana belajar python" -> ke Gemini
        return f"{nama} nggak ketemu, pon.", None

    return None


def coba_lokal(kecil):
    """Jalankan perintah cadangan kalau ucapannya dikenali. True kalau sudah ditangani."""
    hasil = proses_lokal(kecil)
    if not hasil:
        return False
    balasan, sesudah = hasil
    bicara(balasan)
    if sesudah:
        sesudah()
    return True


# ======================= UCAPAN TERTUNDA (KEY LIMIT) =======================
PENDING = []   # ucapan obrolan (bukan perintah) yang belum terjawab karena semua key limit, berurutan


def ada_key_siap():
    """True kalau ada key yang tidak sedang diblokir (termasuk key baru yang ditambah ke file)."""
    return any(BLOK.get(k[-6:], 0) <= time.time() for k in load_keys())


def proses_pending():
    """Jawab ucapan yang tertunda begitu ada key yang siap. Diam saja kalau belum bisa.
    Tanpa alat, supaya tidak ada perintah PC yang terjalan terlambat tanpa kamu sadari."""
    pertama = True
    while PENDING and ada_key_siap():
        jawab, status = tanya_ai(PENDING[0], pakai_alat=False)
        if status != "ok":
            break                       # masih limit/jaringan: tetap tertunda, coba lagi nanti
        PENDING.pop(0)
        bicara(("Key-nya sudah siap, soal yang tadi ya. " if pertama else "") + jawab)
        pertama = False



# ======================= VOICE OVER (naskah -> Gemini -> VPS -> simpan di PC) =======================
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
FOLDER_HASIL = os.path.join(BASE_DIR, "hasil_vo")
MAKS_KARAKTER = 350        # panjang tiap potongan naskah yang dikirim ke Gemini
JEDA_ANTAR = 0.25          # detik hening antar potongan di file akhir
PERCOBAAN = 3


def pecah_naskah(teks):
    """Pecah naskah per kalimat, lalu gabung sampai MAKS_KARAKTER supaya intonasi tetap nyambung."""
    teks = re.sub(r"[ \t]+", " ", teks.replace("\r", "")).strip()
    kalimat = []
    for para in re.split(r"\n\s*\n|\n", teks):
        kalimat += [k.strip() for k in re.split(r"(?<=[.!?…])\s+", para) if k.strip()]
    hasil, cur = [], ""
    for k in kalimat:
        while len(k) > MAKS_KARAKTER:
            titik = max(k.rfind(", ", 0, MAKS_KARAKTER), k.rfind(" ", 0, MAKS_KARAKTER))
            titik = titik if titik > 40 else MAKS_KARAKTER
            if cur:
                hasil.append(cur)
                cur = ""
            hasil.append(k[:titik + 1].strip())
            k = k[titik + 1:].strip()
        if cur and len(cur) + 1 + len(k) > MAKS_KARAKTER:
            hasil.append(cur)
            cur = k
        else:
            cur = (cur + " " + k).strip()
    if cur:
        hasil.append(cur)
    return hasil


def gemini_ucap(teks):
    """Gemini mengucapkan satu potongan naskah lewat tanya_live (sama dengan asisten). Return PCM 24 kHz."""
    keys = load_keys()
    if not keys:
        raise RuntimeError("gemini_keys.txt kosong atau tidak ada")
    galat = None
    for key in keys:
        if BLOK.get(key[-6:], 0) > time.time():
            continue
        isi = [types.Content(role="user", parts=[types.Part(text=teks)])]
        try:
            _, pcm = asyncio.run(asyncio.wait_for(tanya_live(key, MODEL_GEMINI, isi, False), 90))
            if pcm:
                return pcm
            galat = RuntimeError("Gemini tidak mengirim audio")
        except Exception as e:
            galat = e
            tandai_blok(key, e)
    raise galat or RuntimeError("semua key sedang limit/diblokir")


def gabung_wav(daftar_file, keluar, jeda=JEDA_ANTAR):
    params, frames = None, []
    for f in daftar_file:
        with wave.open(f, "rb") as w:
            if params is None:
                params = w.getparams()
            frames.append(w.readframes(w.getnframes()))
    hening = b"\x00" * (int(params.framerate * jeda) * params.nchannels * params.sampwidth)
    with wave.open(keluar, "wb") as o:
        o.setnchannels(params.nchannels)
        o.setsampwidth(params.sampwidth)
        o.setframerate(params.framerate)
        for i, fr in enumerate(frames):
            o.writeframes(fr)
            if i < len(frames) - 1:
                o.writeframes(hening)


def buat_vo(naskah):
    """Naskah -> suara Zeta, disimpan di PC. Return path file akhir."""
    if not VPS_URL or not VPS_TOKEN:
        raise RuntimeError("VPS_URL / VPS_TOKEN belum diisi di .env")
    bagian = pecah_naskah(naskah)
    if not bagian:
        raise RuntimeError("naskah kosong")
    folder = os.path.join(FOLDER_HASIL, datetime.now().strftime("vo_%Y%m%d_%H%M%S"))
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "naskah.txt"), "w", encoding="utf-8") as f:
        f.write(naskah)
    tampil(f"[VO] naskah dipecah jadi {len(bagian)} potongan")
    hasil = []
    for i, teks in enumerate(bagian, 1):
        for coba in range(1, PERCOBAAN + 1):
            VPS_MATI_SAMPAI["waktu"] = 0.0             # tiap percobaan baru, VPS dicoba lagi
            try:
                tampil(f"[VO] {i}/{len(bagian)}: Gemini mengucapkan")
                pcm = gemini_ucap(teks)
                tampil(f"[VO] {i}/{len(bagian)}: diubah jadi suara Zeta di VPS")
                tmp = []
                for j, seg in enumerate(pecah_audio(pcm)):
                    f = vps_vc(seg, j)
                    if not f:
                        raise RuntimeError("VPS tidak membalas (cek server RVC)")
                    tmp.append(f)
                break
            except Exception as e:
                print("[VO] gagal:", repr(e))
                tampil(f"[error] potongan {i} gagal ({coba}/{PERCOBAAN}): {type(e).__name__}: {str(e)[:300]}")
                if coba == PERCOBAAN:
                    raise RuntimeError(f"potongan {i} gagal terus: {type(e).__name__}: {str(e)[:300]}")
                time.sleep(3 * coba)
        for j, f in enumerate(tmp):
            tujuan = os.path.join(folder, f"bagian_{i:03d}_{j}.wav")
            os.replace(f, tujuan)
            hasil.append(tujuan)
    akhir = os.path.join(folder, "voice_over_zeta.wav")
    gabung_wav(hasil, akhir)
    return akhir


# ======================= LOOP UTAMA =======================
def thread_suara(r):
    """Dengarkan mikrofon terus-menerus dan masukkan hasilnya ke INPUT_Q.
    Mikrofon dibuka ulang tiap giliran dan rekaman dibuang kalau bot sedang/baru bicara,
    supaya suara bot sendiri tidak terdengar sebagai ucapan pengguna."""
    while not STOP.is_set():
        if SEDANG_BICARA.is_set():
            time.sleep(0.1)
            continue
        gen = BICARA_GEN
        try:
            with sr.Microphone() as mic:
                audio = r.listen(mic, timeout=2, phrase_time_limit=20)
        except sr.WaitTimeoutError:
            continue
        except Exception as e:
            print("Mikrofon bermasalah:", e)
            time.sleep(2)
            continue
        if SEDANG_BICARA.is_set() or gen != BICARA_GEN:
            continue                             # rekaman ini mungkin memuat suara bot
        try:
            teks = r.recognize_google(audio, language="id-ID")
        except sr.UnknownValueError:
            continue
        except sr.RequestError:
            print("Pengenalan suara gagal (cek internet).")
            continue
        INPUT_Q.put(("suara", teks))


def proses_ucapan(sumber, teks):
    """Setiap ketikan adalah naskah: Gemini mengucapkan, VPS mengubah jadi suara Zeta, disimpan di PC."""
    teks = teks.strip()
    if not teks:
        return
    print("Naskah:", teks[:80])
    if teks.lower() in ("berhenti", "keluar", "sampai jumpa"):
        STOP.set()
        return
    tampil("\x00mikir")
    akhir = buat_vo(teks)
    tampil("Zeta: Selesai, tersimpan di " + akhir)
    try:
        os.startfile(os.path.dirname(akhir))     # buka folder hasilnya
    except Exception:
        pass


def thread_kerja(r, mic_ada):
    """Satu-satunya thread yang memproses ucapan, jadi urutan dan riwayat tetap rapi."""
    tampil("Ketik naskahnya lalu Enter. Hasil suara Zeta disimpan di folder hasil_vo.")
    if mic_ada:
        threading.Thread(target=thread_suara, args=(r,), daemon=True).start()
    while not STOP.is_set():
        try:
            sumber, teks = INPUT_Q.get(timeout=3)
        except queue.Empty:
            if PENDING:
                proses_pending()                 # cek berkala apakah key sudah siap
            continue
        try:
            proses_ucapan(sumber, teks)
        except Exception as e:                   # satu error tidak boleh mematikan asisten
            print("Error saat memproses:", repr(e))
            tampil("[error] " + repr(e))


# ======================= TAMPILAN (gaya aplikasi chat AI) =======================
TEMA = {
    "bg": "#16161a", "panel": "#1e1e24", "gelembung": "#2b2b34", "teks": "#ececf1",
    "redup": "#8b8b9c", "aksen": "#8f7cf7", "input": "#24242c", "garis": "#32323c",
    "mati": "#4a4a58", "hijau": "#4ade80", "kuning": "#fbbf24", "merah": "#f87171",
}
FONT_UI = "Segoe UI"
NAMA_ALAT = {
    "buka_app": "Membuka aplikasi", "tutup_app": "Menutup aplikasi", "atur_volume": "Mengatur volume",
    "buka_url": "Membuka situs", "cari_google": "Mencari di Google", "cari_youtube": "Mencari di YouTube",
    "buka_discord": "Membuka Discord", "kirim_pesan_discord": "Menyiapkan pesan Discord",
    "cek_waktu": "Mengecek waktu",
}
SARAN = ["Halo semuanya, selamat datang di streamku!", "Hehe, kamu ketahuan ya, pon.", "Terima kasih sudah menonton sampai habis."]


def _rrect(c, x1, y1, x2, y2, r, **kw):
    """Persegi panjang dengan sudut membulat di canvas."""
    r = max(0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
           x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
    return c.create_polygon(pts, smooth=True, **kw)


def _avatar(master, ukuran, bg):
    c = tk.Canvas(master, width=ukuran, height=ukuran, bg=bg, highlightthickness=0, bd=0)
    c.create_oval(1, 1, ukuran - 1, ukuran - 1, fill=TEMA["aksen"], outline="")
    c.create_text(ukuran / 2, ukuran / 2, text="Z", fill="#ffffff",
                  font=(FONT_UI, max(8, int(ukuran * 0.32)), "bold"))
    return c


class GelembungUser(tk.Canvas):
    """Gelembung pesan pengguna: kotak membulat, tinggi dan lebarnya mengikuti isi teks."""
    PX, PY, R = 16, 10, 18

    def __init__(self, master, teks, skala):
        super().__init__(master, bg=TEMA["bg"], highlightthickness=0, bd=0)
        self.s = skala
        self.t = self.create_text(0, 0, text=teks, anchor="nw", fill=TEMA["teks"], font=(FONT_UI, 10))

    def atur(self, lebar):
        s = self.s
        px, py = int(self.PX * s), int(self.PY * s)
        self.itemconfigure(self.t, width=max(int(120 * s), int(lebar * 0.74) - 2 * px))
        self.coords(self.t, px, py)
        x1, y1, x2, y2 = self.bbox(self.t)
        w, h = (x2 - x1) + 2 * px, (y2 - y1) + 2 * py
        self.configure(width=w, height=h)
        self.delete("bg")
        _rrect(self, 1, 1, w - 1, h - 1, int(self.R * s), fill=TEMA["gelembung"], outline="", tags="bg")
        self.tag_lower("bg")


class BarisUser(tk.Frame):
    def __init__(self, master, teks, skala):
        super().__init__(master, bg=TEMA["bg"])
        self.g = GelembungUser(self, teks, skala)
        self.g.pack(side="right", padx=(0, int(14 * skala)))

    def atur(self, lebar):
        self.g.atur(lebar)


class BarisZeta(tk.Frame):
    """Balasan Zeta: avatar + nama + teks polos di latar (tanpa gelembung), seperti aplikasi chat AI."""

    def __init__(self, master, teks, skala):
        super().__init__(master, bg=TEMA["bg"])
        self.s = skala
        _avatar(self, int(30 * skala), TEMA["bg"]).pack(
            side="left", anchor="n", padx=(int(14 * skala), int(10 * skala)), pady=(2, 0))
        isi = tk.Frame(self, bg=TEMA["bg"])
        isi.pack(side="left", fill="x", expand=True, anchor="n")
        tk.Label(isi, text="Zeta", bg=TEMA["bg"], fg=TEMA["redup"],
                 font=(FONT_UI, 9, "bold")).pack(anchor="w")
        self.lb = tk.Label(isi, text=teks, bg=TEMA["bg"], fg=TEMA["teks"], font=(FONT_UI, 10),
                           justify="left", anchor="w")
        self.lb.pack(anchor="w", pady=(1, 0))

    def atur(self, lebar):
        self.lb.configure(wraplength=max(int(120 * self.s), lebar - int(72 * self.s)))


class BarisInfo(tk.Frame):
    """Catatan kecil di tengah (aksi PC, info suara, error)."""

    def __init__(self, master, teks, skala, warna=None):
        super().__init__(master, bg=TEMA["bg"])
        self.s = skala
        pil = tk.Frame(self, bg=TEMA["panel"], highlightbackground=TEMA["garis"], highlightthickness=1)
        pil.pack()
        if warna:
            d = max(6, int(8 * skala))
            c = tk.Canvas(pil, width=d, height=d, bg=TEMA["panel"], highlightthickness=0, bd=0)
            c.create_oval(0, 0, d - 1, d - 1, fill=warna, outline="")
            c.pack(side="left", padx=(int(10 * skala), 0))
        self.lb = tk.Label(pil, text=teks, bg=TEMA["panel"], fg=TEMA["redup"], font=(FONT_UI, 9),
                           justify="left", padx=int(8 * skala), pady=int(3 * skala))
        self.lb.pack(side="left")

    def atur(self, lebar):
        self.lb.configure(wraplength=max(int(100 * self.s), lebar - int(80 * self.s)))


class BarisMengetik(tk.Frame):
    """Tiga titik berdenyut selagi Zeta berpikir."""

    def __init__(self, master, skala):
        super().__init__(master, bg=TEMA["bg"])
        s = skala
        self.fase, self.job = 0, None
        _avatar(self, int(30 * s), TEMA["bg"]).pack(
            side="left", anchor="n", padx=(int(14 * s), int(10 * s)))
        self.c = tk.Canvas(self, width=int(48 * s), height=int(30 * s), bg=TEMA["bg"],
                           highlightthickness=0, bd=0)
        self.c.pack(side="left")
        self.titik = [self.c.create_oval(int((6 + i * 14) * s), int(11 * s), int((14 + i * 14) * s),
                                         int(19 * s), fill=TEMA["mati"], outline="") for i in range(3)]
        self._tik()

    def _tik(self):
        for i, t in enumerate(self.titik):
            self.c.itemconfigure(t, fill=TEMA["aksen"] if i == self.fase % 3 else TEMA["mati"])
        self.fase += 1
        self.job = self.after(320, self._tik)

    def atur(self, lebar):
        pass

    def berhenti(self):
        if self.job:
            self.after_cancel(self.job)
            self.job = None


class BarisSambutan(tk.Frame):
    """Layar awal: sapaan dan beberapa contoh perintah yang bisa diklik."""

    def __init__(self, master, skala, mic_ada, saat_klik):
        super().__init__(master, bg=TEMA["bg"])
        s = skala
        _avatar(self, int(56 * s), TEMA["bg"]).pack(pady=(int(34 * s), int(12 * s)))
        tk.Label(self, text="Mau voice over apa hari ini?", bg=TEMA["bg"], fg=TEMA["teks"],
                 font=(FONT_UI, 15, "bold")).pack()
        sub = "Ketik naskahnya, Gemini yang mengucapkan, hasilnya jadi suara Zeta."
        tk.Label(self, text=sub, bg=TEMA["bg"], fg=TEMA["redup"],
                 font=(FONT_UI, 10)).pack(pady=(4, int(16 * s)))
        for t in SARAN:
            chip = tk.Label(self, text=t, bg=TEMA["panel"], fg=TEMA["teks"], font=(FONT_UI, 10),
                            padx=int(14 * s), pady=int(7 * s), cursor="hand2",
                            highlightbackground=TEMA["garis"], highlightthickness=1)
            chip.pack(pady=3)
            chip.bind("<Button-1>", lambda e, t=t: saat_klik(t))
            chip.bind("<Enter>", lambda e, c=chip: c.configure(bg=TEMA["gelembung"]))
            chip.bind("<Leave>", lambda e, c=chip: c.configure(bg=TEMA["panel"]))
        tk.Frame(self, height=int(14 * s), bg=TEMA["bg"]).pack()

    def atur(self, lebar):
        pass


class AreaChat(tk.Frame):
    """Daftar percakapan yang bisa di-scroll (roda mouse)."""
    MAKS_BARIS = 300

    def __init__(self, master, skala, mic_ada, saat_klik):
        super().__init__(master, bg=TEMA["bg"])
        self.s, self.mic_ada, self.saat_klik = skala, mic_ada, saat_klik
        self.kanvas = tk.Canvas(self, bg=TEMA["bg"], highlightthickness=0, bd=0,
                                yscrollincrement=max(1, int(20 * skala)))
        self.kanvas.pack(fill="both", expand=True)
        self.isi = tk.Frame(self.kanvas, bg=TEMA["bg"])
        self.jendela = self.kanvas.create_window((0, 0), window=self.isi, anchor="nw")
        self.baris, self.mengetik, self.sambutan = [], None, None
        self.lebar, self._job = 0, None
        self.kanvas.bind("<Configure>", self._ukuran)
        self.isi.bind("<Configure>", self._isi_berubah)
        self.kanvas.bind_all("<MouseWheel>", self._roda)
        self._buat_sambutan()

    def _buat_sambutan(self):
        self.sambutan = BarisSambutan(self.isi, self.s, self.mic_ada, self.saat_klik)
        self.sambutan.pack(fill="x")

    def _isi_berubah(self, e=None):
        self.kanvas.configure(scrollregion=self.kanvas.bbox("all"))

    def _ukuran(self, e):
        self.kanvas.itemconfigure(self.jendela, width=e.width)
        if e.width != self.lebar:
            self.lebar = e.width
            if self._job:
                self.after_cancel(self._job)
            self._job = self.after(40, self._atur_semua)

    def _atur_semua(self):
        self._job = None
        for b in self.baris:
            b.atur(self.lebar)

    def _roda(self, e):
        arah = -1 if e.delta > 0 else 1
        self.kanvas.yview_scroll(arah * max(1, abs(e.delta) // 120), "units")

    def _ke_bawah(self):
        self.update_idletasks()
        self.kanvas.configure(scrollregion=self.kanvas.bbox("all"))
        self.kanvas.yview_moveto(1.0)

    def _tambah(self, baris, pad=(2, 2)):
        dekat_bawah = self.kanvas.yview()[1] >= 0.98     # hanya ikut turun kalau pengguna memang di bawah
        if self.mengetik is not None:
            baris.pack(fill="x", pady=pad, before=self.mengetik)
        else:
            baris.pack(fill="x", pady=pad)
        self.baris.append(baris)
        baris.atur(self.lebar or 400)
        while len(self.baris) > self.MAKS_BARIS:
            self.baris.pop(0).destroy()
        if dekat_bawah:
            self._ke_bawah()

    def hapus_sambutan(self):
        if self.sambutan is not None:
            self.sambutan.destroy()
            self.sambutan = None

    def pesan_user(self, teks):
        self.hapus_sambutan()
        self._tambah(BarisUser(self.isi, teks, self.s), pad=(8, 2))

    def pesan_zeta(self, teks):
        self.sembunyi_mengetik()
        self._tambah(BarisZeta(self.isi, teks, self.s), pad=(8, 4))

    def catatan(self, teks, warna=None):
        self._tambah(BarisInfo(self.isi, teks, self.s, warna), pad=(4, 4))

    def tampil_mengetik(self):
        if self.mengetik is None:
            self.mengetik = BarisMengetik(self.isi, self.s)
            self.mengetik.pack(fill="x", pady=(6, 4))
            self._ke_bawah()

    def sembunyi_mengetik(self):
        if self.mengetik is not None:
            self.mengetik.berhenti()
            self.mengetik.destroy()
            self.mengetik = None

    def kosongkan(self):
        self.sembunyi_mengetik()
        for w in list(self.isi.winfo_children()):
            w.destroy()
        self.baris, self.sambutan = [], None
        self._buat_sambutan()
        self.kanvas.yview_moveto(0.0)


class BarInput(tk.Canvas):
    """Kolom ketik berbentuk pil dengan tombol kirim bulat."""

    def __init__(self, master, skala, hint, saat_kirim):
        super().__init__(master, bg=TEMA["bg"], height=int(54 * skala), highlightthickness=0, bd=0)
        self.s, self.hint, self.saat_kirim = skala, hint, saat_kirim
        self.ph_aktif, self._oval = False, None
        self.entry = tk.Entry(self, bd=0, relief="flat", bg=TEMA["input"], fg=TEMA["teks"],
                              insertbackground=TEMA["teks"], font=(FONT_UI, 11), highlightthickness=0)
        self.entry.bind("<Return>", self._kirim)
        self.entry.bind("<Key>", self._tekan)
        self.entry.bind("<<Paste>>", lambda e: self._hapus_ph())
        self.entry.bind("<KeyRelease>", self._lepas_tombol)
        self.bind("<Configure>", self._gambar)
        self._pasang_ph()

    def _pasang_ph(self):
        if not self.entry.get():
            self.ph_aktif = True
            self.entry.insert(0, self.hint)
            self.entry.configure(fg=TEMA["redup"])
            self.entry.icursor(0)

    def _hapus_ph(self):
        if self.ph_aktif:
            self.entry.delete(0, "end")
            self.entry.configure(fg=TEMA["teks"])
            self.ph_aktif = False

    def _tekan(self, e):
        if self.ph_aktif:
            if e.keysym in ("Delete", "BackSpace"):
                return "break"                      # jangan menghapus teks petunjuk
            if e.char and e.char.isprintable():
                self._hapus_ph()

    def _lepas_tombol(self, e=None):
        if not self.ph_aktif and not self.entry.get():
            self._pasang_ph()
        self._warna_tombol()

    def _kirim(self, e=None):
        if self.ph_aktif:
            return
        teks = self.entry.get().strip()
        if not teks:
            return
        self.entry.delete(0, "end")
        self._pasang_ph()
        self._warna_tombol()
        self.saat_kirim(teks)

    def _warna_tombol(self):
        if self._oval is not None:
            aktif = (not self.ph_aktif) and bool(self.entry.get().strip())
            self.itemconfigure(self._oval, fill=TEMA["aksen"] if aktif else TEMA["mati"])

    def _gambar(self, e=None):
        s = self.s
        w, h = self.winfo_width(), self.winfo_height()
        if w < 60:
            return
        self.delete("all")
        _rrect(self, 1, 1, w - 1, h - 1, h // 2, fill=TEMA["input"], outline=TEMA["garis"])
        d = int(36 * s)
        cx, cy = w - int(10 * s) - d // 2, h // 2
        self.create_window(int(22 * s), cy, window=self.entry, anchor="w",
                           width=max(40, cx - d // 2 - int(30 * s)), height=int(28 * s))
        self._oval = self.create_oval(cx - d // 2, cy - d // 2, cx + d // 2, cy + d // 2,
                                      fill=TEMA["mati"], outline="", tags="kirim")
        a, b = int(7 * s), int(3 * s)
        self.create_polygon(cx, cy - a, cx - a, cy, cx - b, cy, cx - b, cy + a, cx + b, cy + a,
                            cx + b, cy, cx + a, cy, fill="#ffffff", outline="", tags="kirim")
        self.tag_bind("kirim", "<Button-1>", self._kirim)
        self.tag_bind("kirim", "<Enter>", lambda e: self.configure(cursor="hand2"))
        self.tag_bind("kirim", "<Leave>", lambda e: self.configure(cursor=""))
        self._warna_tombol()


class Saklar(tk.Canvas):
    """Tombol geser (on/off)."""

    def __init__(self, master, skala, nilai, saat_ubah):
        self.w, self.h = int(34 * skala), int(18 * skala)
        super().__init__(master, width=self.w, height=self.h, bg=TEMA["panel"],
                         highlightthickness=0, bd=0, cursor="hand2")
        self.nilai, self.saat_ubah = nilai, saat_ubah
        self.bind("<Button-1>", self._klik)
        self._gambar()

    def _klik(self, e=None):
        self.nilai = not self.nilai
        self._gambar()
        self.saat_ubah(self.nilai)

    def _gambar(self):
        self.delete("all")
        w, h, m = self.w, self.h, 3
        _rrect(self, 1, 1, w - 1, h - 1, h // 2,
               fill=TEMA["aksen"] if self.nilai else TEMA["mati"], outline="")
        d = h - 2 * m
        x = w - m - d if self.nilai else m
        self.create_oval(x, m, x + d, m + d, fill="#ffffff", outline="")


def buat_jendela(mic_ada=True):
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)   # teks tajam di layar beresolusi tinggi
    except Exception:
        pass
    root = tk.Tk()
    root.title("Zeta")
    root.configure(bg=TEMA["bg"])
    skala = max(1.0, root.winfo_fpixels("1i") / 96.0)
    root.geometry(f"{int(460 * skala)}x{int(700 * skala)}")
    root.minsize(int(400 * skala), int(480 * skala))

    def kirim(teks):
        tampil("Kamu: " + teks)
        INPUT_Q.put(("ketik", teks))

    # ---- header: avatar, nama, status, tombol suara, obrolan baru
    px = int(14 * skala)
    hdr = tk.Frame(root, bg=TEMA["panel"])
    hdr.pack(fill="x")
    _avatar(hdr, int(36 * skala), TEMA["panel"]).pack(side="left", padx=(px, int(10 * skala)), pady=int(10 * skala))
    judul = tk.Frame(hdr, bg=TEMA["panel"])
    judul.pack(side="left")
    tk.Label(judul, text="Vestia Zeta", bg=TEMA["panel"], fg=TEMA["teks"],
             font=(FONT_UI, 12, "bold")).pack(anchor="w")
    br_status = tk.Frame(judul, bg=TEMA["panel"])
    br_status.pack(anchor="w")
    dd = max(6, int(8 * skala))
    titik = tk.Canvas(br_status, width=dd, height=dd, bg=TEMA["panel"], highlightthickness=0, bd=0)
    oval_status = titik.create_oval(0, 0, dd - 1, dd - 1, fill=TEMA["redup"], outline="")
    titik.pack(side="left", padx=(0, 6))
    lbl_status = tk.Label(br_status, text="", bg=TEMA["panel"], fg=TEMA["redup"], font=(FONT_UI, 9))
    lbl_status.pack(side="left")

    def obrolan_baru():
        cadangkan_riwayat("dihapus")             # tidak dihapus permanen, dipindah ke file cadangan
        area.kosongkan()
        area.catatan("Obrolan baru dimulai. Yang lama tersimpan sebagai file cadangan.")

    tombol_baru = tk.Label(hdr, text="Obrolan baru", bg=TEMA["panel"], fg=TEMA["redup"],
                           font=(FONT_UI, 9), cursor="hand2", padx=px)
    tombol_baru.pack(side="right")
    tombol_baru.bind("<Button-1>", lambda e: obrolan_baru())
    tombol_baru.bind("<Enter>", lambda e: tombol_baru.configure(fg=TEMA["teks"]))
    tombol_baru.bind("<Leave>", lambda e: tombol_baru.configure(fg=TEMA["redup"]))

    def ganti_suara(nilai):
        SUARA_AKTIF["nilai"] = nilai

    Saklar(hdr, skala, SUARA_AKTIF["nilai"], ganti_suara).pack(side="right")
    tk.Label(hdr, text="Suara", bg=TEMA["panel"], fg=TEMA["redup"],
             font=(FONT_UI, 9)).pack(side="right", padx=(0, 6))
    tk.Frame(root, height=1, bg=TEMA["garis"]).pack(fill="x")

    # ---- bawah: kolom ketik + catatan kecil (dipasang sebelum area chat supaya tidak tergeser)
    bawah = tk.Frame(root, bg=TEMA["bg"])
    bawah.pack(side="bottom", fill="x")
    hint = "Ketik naskah voice over..."
    bar = BarInput(bawah, skala, hint, kirim)
    bar.pack(fill="x", padx=px, pady=(8, 2))
    tk.Label(bawah, text="Hasil tersimpan di folder hasil_vo di samping file ini.",
             bg=TEMA["bg"], fg=TEMA["mati"], font=(FONT_UI, 8)).pack(pady=(0, 8))

    area = AreaChat(root, skala, mic_ada, kirim)
    area.pack(fill="both", expand=True)

    # ---- pembaruan dari thread lain (semua perubahan tampilan terjadi di thread utama)
    terakhir = [None]

    def status():
        if SEDANG_BICARA.is_set():
            return "Berbicara", TEMA["aksen"]
        if area.mengetik is not None:
            return "Berpikir", TEMA["kuning"]
        if mic_ada:
            return "Mendengarkan", TEMA["hijau"]
        return "Mode ketik", TEMA["redup"]

    def tampil_baris(t):
        if t == "\x00mikir":
            area.tampil_mengetik()
        elif t.startswith("Kamu: "):
            area.pesan_user(t[6:])
        elif t.startswith("Zeta: "):
            area.pesan_zeta(t[6:])
        elif t.startswith("[PC] "):
            m = re.match(r"\[PC\] (\w+) -> (\w+)", t)
            if m:
                ok = m.group(2) == "ok"
                nama = NAMA_ALAT.get(m.group(1), m.group(1))
                area.catatan(nama if ok else f"{nama} ({m.group(2)})", TEMA["hijau"] if ok else TEMA["merah"])
            else:
                area.catatan(t[5:])
        elif t.startswith("[error] "):
            area.sembunyi_mengetik()
            area.catatan(t[8:], TEMA["merah"])
        else:
            area.catatan(t)

    def keluar():
        STOP.set()
        root.destroy()

    def poll():
        for _ in range(50):
            try:
                t = UI_Q.get_nowait()
            except queue.Empty:
                break
            tampil_baris(t)
        st = status()
        if st != terakhir[0]:
            terakhir[0] = st
            lbl_status.configure(text=st[0])
            titik.itemconfigure(oval_status, fill=st[1])
        if STOP.is_set():
            root.destroy()
            return
        root.after(80, poll)

    root.protocol("WM_DELETE_WINDOW", keluar)
    root.after(200, bar.entry.focus_set)
    poll()
    return root


def main():
    bersihkan_cache()
    buat_contoh_file()
    jumlah = scan_aplikasi()
    print(f"{jumlah} aplikasi terdeteksi.")
    print(f"{len(load_riwayat())} pesan riwayat dimuat.")
    print(info_suara())
    r = sr.Recognizer()
    r.pause_threshold = JEDA_UCAPAN              # jangan memotong kalimat perintah yang panjang
    mic_ada = False                              # program voice over: hanya ketik

    root = buat_jendela(mic_ada)
    tampil(info_suara())
    threading.Thread(target=thread_kerja, args=(r, mic_ada), daemon=True).start()
    root.mainloop()


if __name__ == "__main__":
    main()
