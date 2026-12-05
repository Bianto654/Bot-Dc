# Bot Discord Wordle Matkul 1v1

Bot Discord berbasis **Python (`discord.py`)** untuk **duel 1v1 adu cepat menebak istilah mata kuliah ala Wordle**, **Wordle Harian bersama**, bank soal JSON yang bisa dikelola langsung dari Discord, dan **leaderboard** (poin, Win/Loss, waktu tercepat per matkul, & streak harian).

## Fitur Utama

- **⚔️ Duel 1v1 Real-Time — 1 Ronde, Best of 3, & Best of 5 (`/duel`)**
  - Tantang member lain dengan pilihan matkul tertentu atau acak, serta format **1 Ronde**, **Best of 3 (2 menang)**, atau **Best of 5 (3 menang)** lengkap dengan skor seri langsung dan **anti-repeat soal otomatis**.
  - Tebakan tiap pemain bersifat **rahasia (ephemeral)** dengan pelacak huruf keyboard, sementara papan publik menampilkan progres kotak warna (`🟩🟨⬛`) secara live tanpa membocorkan hurufnya.
- **🔁 Tombol Rematch Instan (`Main Lagi`)**
  - Selesai duel, tombol **🔁 Main Lagi** langsung muncul di hasil pertandingan — kedua pemain cukup klik sekali untuk mulai rematch dengan pengaturan sama dan soal baru.
- **📢 Lobby Duel Terbuka (`/cari-lawan`)**
  - Buka tantangan terbuka di channel agar siapa pun yang online bisa langsung klik **⚔️ Gabung Duel** tanpa harus mention lawan tertentu.
- **💡 Tombol Hint Opsional**
  - Tersedia di duel 1v1, latihan, dan Wordle harian: terbuka setelah minimal **3 tebakan** untuk membocorkan 1 huruf yang belum tertebak (penalti `-25 poin` di duel 1v1).
- **📅 Wordle Matkul Harian (`/harian` & `/harian-klasemen`)**
  - 1 soal yang sama untuk seluruh server setiap hari (reset tengah malam WIB / `BOT_TIMEZONE_OFFSET`), dengan tombol **📢 Bagikan Hasil ke Channel** (grid `🟩🟨⬛` bebas spoiler) dan pelacakan **🔥 Daily Streak**.
- **🧠 Mode Latihan Solo (`/latihan`)**
  - Main sendiri untuk latihan atau tes bot tanpa memengaruhi leaderboard 1v1.
- **📚 Bank Soal Matkul JSON + Slash Commands**
  - Sudah termasuk **40 soal starter** dari 6 matkul (`Struktur Data`, `Basis Data`, `Jaringan Komputer`, `Sistem Operasi`, `Kalkulus & Aljabar`, `Keamanan Siber`) di `data/questions.json`.
- **🏆 Leaderboard & Statistik SQLite (`/leaderboard`, `/statistik`)**
  - Klasemen server berdasarkan **Total Poin**, **Win/Loss/Draw**, dan **Waktu Tercepat** (bisa difilter per matkul), plus tampilan streak harian di `/statistik`.

## Daftar Slash Command

| Command | Deskripsi |
| --- | --- |
| `/duel lawan [matkul] [ronde] [waktu]` | Tantang teman duel 1v1 (1 Ronde / Best of 3 / Best of 5, default 120 detik/ronde). |
| `/cari-lawan [matkul] [ronde] [waktu]` | Buka lobby duel terbuka di channel agar siapa saja bisa klik **Gabung Duel**. |
| `/harian` | Mainkan Wordle Matkul Harian bersama satu server + share grid bebas spoiler & streak. |
| `/harian-klasemen` | Lihat hasil Wordle Harian hari ini & top streak harian server. |
| `/latihan [matkul]` | Latihan Wordle solo (ephemeral, tidak masuk leaderboard). |
| `/leaderboard [matkul] [jumlah]` | Lihat klasemen poin, W/L, dan waktu tercepat (bisa filter per matkul). |
| `/statistik [user] [matkul]` | Lihat peringkat, win rate, waktu tercepat, rata-rata percobaan, & streak harian. |
| `/tambahsoal matkul jawaban clue [penjelasan]` | Tambah soal baru ke `data/questions.json` secara rahasia (tidak spoiler di chat). |
| `/daftarsoal [matkul] [tampilkan_jawaban]` | Lihat daftar matkul & soal yang tersedia (jawaban disembunyikan untuk member). |
| `/hapussoal soal_id` | Hapus soal berdasarkan ID (oleh pembuat soal atau admin). |
| `/reloadsoal` | Muat ulang `data/questions.json` tanpa restart bot (khusus admin). |
| `/bantuan` | Panduan singkat cara bermain & sistem skor. |
| `/ping`, `/hello`, `/serverinfo` | Utilitas dasar bot & server. |

## Sistem Skor

- **Menang Ronde (tebak benar duluan):** `100` poin dasar + bonus efisiensi `(6 - percobaan) × 15` + bonus kecepatan (hingga `+50` poin) − penalti hint (`25` poin jika memakai Hint, minimal `50` poin).
- **Bonus Juara Seri:** `+50` poin untuk juara **Best of 3**, `+100` poin untuk juara **Best of 5**.
- **Menang (lawan menyerah):** `+75` poin (+ bonus seri jika di Best of 3/5).
- **Seri (waktu habis / sama-sama kehabisan percobaan):** `+25` poin (jika sudah melakukan minimal 1 tebakan).
- **Kalah:** `0` poin.

## Struktur Proyek

```text
discord-bot/
├── bot.py                  # Entry point bot, loader cog, & slash-command sync
├── game/
│   ├── wordle.py           # Evaluasi Wordle 2-pass, hint, pelacak huruf, & rumus skor
│   └── duel.py             # State machine duel 1v1, Best-of-N series, & progres pemain
├── storage/
│   ├── questions.py        # Manajemen bank soal JSON + anti-repeat picker
│   └── database.py         # Penyimpanan riwayat duel, leaderboard, & daily streaks SQLite
├── cogs/
│   ├── duel.py             # /duel, /cari-lawan, /latihan, Rematch, Hint, & Modal UI
│   ├── daily.py            # /harian, /harian-klasemen, share grid bebas spoiler
│   ├── questions.py        # /tambahsoal, /daftarsoal, /hapussoal, /reloadsoal
│   ├── leaderboard.py      # /leaderboard & /statistik
│   └── general.py          # /bantuan, /ping, /hello, /serverinfo
├── data/
│   └── questions.json      # Bank soal matkul (bisa diedit langsung atau lewat Discord)
├── tests/
│   └── test_wordle.py      # Unit test untuk engine, hint, Bo3/5, daily streaks, & DB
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

Jalankan unit test untuk memverifikasi seluruh logika Wordle, hint, Best-of-3/5, daily streak, dan database:

```powershell
python -m unittest discover -s tests -v
```
