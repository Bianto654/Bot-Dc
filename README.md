# Bot Discord Wordle Matkul 1v1

Bot Discord berbasis **Python (`discord.py`)** untuk **duel 1v1 adu cepat menebak istilah mata kuliah ala Wordle**, lengkap dengan bank soal JSON yang bisa dikelola langsung dari Discord dan **leaderboard** (poin, Win/Loss, serta waktu tercepat per matkul).

## Fitur Utama

- **⚔️ Duel 1v1 Real-Time (`/duel`)**
  - Tantang member lain dengan pilihan matkul tertentu atau acak.
  - Clue soal matkul + jumlah huruf muncul di channel, lalu kedua pemain adu cepat menebak lewat tombol **Tebak Kata** (Discord Modal).
  - Tebakan tiap pemain bersifat **rahasia (ephemeral)** lengkap dengan pelacak huruf keyboard, sementara papan publik di channel menampilkan progres kotak warna (`🟩🟨⬛`) secara langsung tanpa membocorkan hurufnya.
  - Pemain pertama yang menebak benar langsung menang dan mendapat poin berdasarkan kecepatan & jumlah percobaan!
- **🧠 Mode Latihan Solo (`/latihan`)**
  - Main sendiri untuk latihan atau tes bot tanpa memengaruhi leaderboard 1v1.
- **📚 Bank Soal Matkul JSON + Slash Commands**
  - Sudah termasuk **40 soal starter** dari 6 matkul (`Struktur Data`, `Basis Data`, `Jaringan Komputer`, `Sistem Operasi`, `Kalkulus & Aljabar`, `Keamanan Siber`) di `data/questions.json`.
  - Tambah, lihat, hapus, atau reload soal langsung dari Discord (`/tambahsoal`, `/daftarsoal`, `/hapussoal`, `/reloadsoal`).
- **🏆 Leaderboard & Statistik SQLite (`/leaderboard`, `/statistik`)**
  - Klasemen server berdasarkan **Total Poin**, **Win/Loss/Draw**, dan **Waktu Tercepat**, bisa difilter untuk semua matkul atau per matkul tertentu.

## Daftar Slash Command

| Command | Deskripsi |
| --- | --- |
| `/duel lawan [matkul] [waktu]` | Tantang teman duel 1v1 Wordle adu cepat (default batas waktu 120 detik). |
| `/latihan [matkul]` | Latihan Wordle solo (ephemeral, tidak masuk leaderboard). |
| `/leaderboard [matkul] [jumlah]` | Lihat klasemen poin, W/L, dan waktu tercepat (bisa filter per matkul). |
| `/statistik [user] [matkul]` | Lihat peringkat, win rate, waktu tercepat, rata-rata percobaan, & matkul andalan. |
| `/tambahsoal matkul jawaban clue [penjelasan]` | Tambah soal baru ke `data/questions.json` secara rahasia (tidak spoiler di chat). |
| `/daftarsoal [matkul] [tampilkan_jawaban]` | Lihat daftar matkul & soal yang tersedia (jawaban disembunyikan untuk member). |
| `/hapussoal soal_id` | Hapus soal berdasarkan ID (oleh pembuat soal atau admin). |
| `/reloadsoal` | Muat ulang `data/questions.json` tanpa restart bot (khusus admin). |
| `/bantuan` | Panduan singkat cara bermain & sistem skor. |
| `/ping`, `/hello`, `/serverinfo` | Utilitas dasar bot & server. |

## Sistem Skor

- **Menang (tebak benar duluan):** `100` poin dasar + bonus efisiensi `(6 - percobaan) × 15` + bonus kecepatan (hingga `+50` poin).
- **Menang (lawan menyerah):** `+75` poin.
- **Seri (waktu habis / sama-sama kehabisan percobaan):** `+25` poin (jika sudah melakukan minimal 1 tebakan).
- **Kalah:** `0` poin.

## Struktur Proyek

```text
discord-bot/
├── bot.py                  # Entry point bot, loader cog, & slash-command sync
├── game/
│   ├── wordle.py           # Evaluasi Wordle 2-pass, pelacak huruf, & rumus skor
│   └── duel.py             # State machine duel 1v1 & progres pemain
├── storage/
│   ├── questions.py        # Manajemen bank soal JSON (atomic write)
│   └── database.py         # Penyimpanan riwayat duel & leaderboard SQLite
├── cogs/
│   ├── duel.py             # /duel, /latihan, Button, & Modal UI
│   ├── questions.py        # /tambahsoal, /daftarsoal, /hapussoal, /reloadsoal
│   ├── leaderboard.py      # /leaderboard & /statistik
│   └── general.py          # /bantuan, /ping, /hello, /serverinfo
├── data/
│   └── questions.json      # Bank soal matkul (bisa diedit langsung atau lewat Discord)
├── tests/
│   └── test_wordle.py      # Unit test untuk engine, bank soal, dan leaderboard DB
├── requirements.txt
├── .env.example
├── .gitignore
└── README.md
```

## Cara Setup & Menjalankan

### 1. Buat Bot di Discord Developer Portal

1. Buka [Discord Developer Portal](https://discord.com/developers/applications) lalu klik **New Application**.
2. Buka tab **Bot** di sidebar kiri → klik **Reset Token** lalu salin token botnya.
3. Buka **OAuth2 → URL Generator**:
   - **Scopes:** centang `bot` dan `applications.commands`.
   - **Bot Permissions:** centang `Send Messages` dan `Embed Links`.
4. Buka **Generated URL** di browser untuk mengundang bot ke server kamu.

### 2. Jalankan di Komputer Lokal

Membutuhkan **Python 3.10+** (unduh di [python.org](https://www.python.org/downloads/), pastikan mencentang **Add python.exe to PATH**).

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

Buka `.env` dan isi `DISCORD_TOKEN` dengan token bot kamu. *(Opsional: isi `GUILD_ID` dengan ID server tes kamu agar semua slash command langsung muncul tanpa menunggu sync global).*

Jalankan bot:

```powershell
python bot.py
```

Jalankan unit test untuk memverifikasi logika Wordle, soal, dan database:

```powershell
python -m unittest discover -s tests -v
```

## Menambah Soal Manual Lewat JSON / GitHub

Selain memakai `/tambahsoal` di Discord, kamu juga bisa mengedit `data/questions.json` langsung di repo GitHub. Pastikan `answer` adalah **1 kata huruf A–Z (3–12 huruf)** tanpa spasi, dan set `"guild_id": null` agar tersedia di semua server tempat bot berada. Setelah memperbarui file, jalankan `/reloadsoal` di Discord atau restart bot.

## Push ke Repository GitHub

`.gitignore` sudah dikonfigurasi untuk mengabaikan `.env`, `.venv/`, dan database runtime (`data/*.db`), sementara `data/questions.json` tetap ikut tersimpan di repo.

```powershell
git init
git add .
git status   # Pastikan ".env" dan "data/leaderboard.db" TIDAK muncul!
git commit -m "Build 1v1 Matkul Wordle Discord bot"
git branch -M main
git remote add origin https://github.com/<username>/<nama-repo>.git
git push -u origin main
```

> **Keamanan:** Jangan pernah menaruh token bot langsung di kode atau meng-commit `.env`. Jika token tidak sengaja tersebar, segera tekan **Reset Token** di Discord Developer Portal.
