<div align="center">

# ⛏️ GEOVIA Surpac MCP

**Kendalikan GEOVIA Surpac dengan bahasa sehari-hari lewat Claude**

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
![Platform: Windows](https://img.shields.io/badge/Platform-Windows-0078D6.svg)
[![MCP](https://img.shields.io/badge/MCP-server-purple.svg)](https://modelcontextprotocol.io)

[English](README.en.md) · **Bahasa Indonesia**

</div>

## Apa ini?

Server [MCP](https://modelcontextprotocol.io) yang menghubungkan Claude dengan **GEOVIA Surpac**. Anda menulis tugas dengan kata-kata biasa, lalu Claude menjalankannya di Surpac yang sedang terbuka.

> **Anda:** Buka `C:/data/pit1.str`, hitung luas semua string tertutup, lalu tampilkan di layar.

## Fitur

- Membuka dan menyimpan file string `.str` dan surface `.dtm`
- Menghitung luas, panjang, dan extent
- Menjalankan fungsi menu Surpac: DTM, volume, edit string, dan lainnya
- Membuat pit konseptual (toe dan crest per bench) beserta volumenya, dengan atau tanpa ramp spiral dan topografi
- Membuat waste dump konseptual beserta volume dan kapasitasnya
- Memvalidasi data bor (CSV) dan membuat komposit
- Menghitung statistik dan variogram per domain, dengan usulan model
- Mengestimasi kadar blok dengan Ordinary Kriging beserta validasinya
- Menjalankan Python di dalam Surpac
- Mencari di manual Surpac yang terpasang di komputer Anda
- Berpindah antar beberapa Surpac yang terbuka

## Cara kerja

```mermaid
flowchart LR
    U["Anda"] --> C["Claude"]
    C -- "MCP (stdio)" --> S["server.py"]
    S -- "SCL/Tcl via TCP 127.0.0.1" --> P["GEOVIA Surpac"]
    P --> S --> C --> U
```

Surpac punya fitur bawaan **Remote Control** yang menerima script lewat port TCP lokal (lihat *Remote Control Guide* di manual Surpac). Server ini menemukan Surpac yang sedang berjalan secara otomatis. Tidak ada yang perlu dipasang di dalam Surpac.

## Kebutuhan

- Windows 10 / 11
- GEOVIA Surpac (proyek asal melaporkan sudah diuji pada 7.9.2 dan 8.0 / 2027)
- Python 3.10+ dengan Tcl/Tk (bawaan installer python.org, dipakai oleh tes)
- Claude Desktop atau Claude Code
- Surpac Python Runtime, hanya untuk menjalankan Python di dalam Surpac

## Instalasi langkah demi langkah

Semua langkah dilakukan di **komputer Windows yang menjalankan Surpac**. Server terhubung lewat `127.0.0.1`, jadi Claude dan Surpac harus berada di komputer yang sama.

### Langkah 1: Siapkan aplikasi

1. **GEOVIA Surpac** sudah terpasang dan bisa dibuka. Jika ingin menjalankan Python di dalam Surpac, pastikan **Surpac Python Runtime** ikut terpasang.
2. **Python 3.10 atau lebih baru** dari [python.org](https://www.python.org/downloads/). Saat instalasi, centang **Add python.exe to PATH** dan biarkan opsi **tcl/tk** tetap aktif.
3. **[Claude Desktop](https://claude.ai/download)** atau **Claude Code**. Pasang dan login dulu.

Cek Python di PowerShell:

```powershell
python --version
```

Jika yang muncul Microsoft Store atau "command not found", pasang ulang Python dan centang opsi PATH.

### Langkah 2: Unduh proyek

Dengan git:

```powershell
git clone https://github.com/novskidev/geovia-surpac-mcp.git C:\geovia-surpac-mcp
```

Tanpa git: klik **Code → Download ZIP** di GitHub, lalu ekstrak ke `C:\geovia-surpac-mcp`.

Simpan di folder yang tetap. Jika folder dipindahkan, jalankan installer lagi karena Claude menyimpan lokasi `server.py`.

### Langkah 3: Jalankan installer

```powershell
cd C:\geovia-surpac-mcp
powershell -ExecutionPolicy Bypass -File install.ps1
```

Installer akan:

1. memeriksa versi Python,
2. memasang paket `mcp` dan `shapely`,
3. menjalankan tes (tidak butuh Surpac),
4. mendaftarkan server `geovia-surpac` di Claude Desktop (file konfigurasi lama disalin ke `.bak`),
5. mendaftarkan server di Claude Code, jika terpasang.

Berhasil jika di akhir muncul **"Selesai!"**.

### Langkah 4: Restart Claude

Tutup Claude Desktop sepenuhnya (klik kanan ikon di system tray → **Quit**), lalu buka lagi. Untuk Claude Code, mulai sesi baru dan cek dengan:

```powershell
claude mcp list
```

`geovia-surpac` harus ada di daftar.

### Langkah 5: Cek koneksi

1. Jalankan **Surpac**.
2. Di Claude, tulis: *"Cek koneksi ke Surpac"*.
3. Izinkan tool `surpac_status` saat diminta.

Jika berhasil, Claude menampilkan versi Surpac dan port yang merespons.

### Instalasi manual (jika installer gagal)

```powershell
cd C:\geovia-surpac-mcp
python -m pip install -r requirements.txt
```

**Claude Code:**

```powershell
claude mcp add geovia-surpac --scope user -e PYTHONUTF8=1 -- python "C:\geovia-surpac-mcp\server.py"
```

**Claude Desktop:** buka **Settings → Developer → Edit Config**, tambahkan isi berikut, simpan, lalu restart Claude. Jika sudah ada `mcpServers`, cukup tambahkan bagian `geovia-surpac` di dalamnya.

```json
{
  "mcpServers": {
    "geovia-surpac": {
      "command": "python",
      "args": ["C:\\geovia-surpac-mcp\\server.py"],
      "env": { "PYTHONUTF8": "1" }
    }
  }
}
```

## Cara pemakaian

### Alur dasar

1. Buka Surpac, lalu buka Claude.
2. Minta Claude mengecek koneksi.
3. Tulis tugas dengan bahasa biasa. Sebutkan **path lengkap file**, satuan, dan nomor string bila relevan.
4. Baca permintaan izin sebelum menyetujui, terutama jika menyangkut menulis atau menghapus file.
5. Periksa hasilnya di Surpac.

### Contoh perintah

| Kebutuhan | Tulis ke Claude |
|---|---|
| Buka data | "Buka `C:/data/topo.str` di Surpac lalu zoom all" |
| Hitung luas | "Hitung luas dan panjang semua string tertutup di `C:/data/pit1.str`" |
| Buat string | "Buat `C:/data/kotak.str` berisi persegi 100 x 80 m, sudut kiri bawah X=1000 Y=5000 Z=100" |
| Buat DTM | "Buat DTM dari `C:/data/topo.str`, cari dulu caranya di manual Surpac" |
| Python di Surpac | "Dengan Python di Surpac, hitung min, max, dan rata-rata Z dari `C:/data/topo.str`" |
| Manual | "Cari di manual Surpac cara memakai SclSwaOpenFile" |
| Banyak Surpac | "Tampilkan semua Surpac yang berjalan, lalu pindah ke versi 7.9" |

`surpac_read_string_file` dan `surpac_write_string_file` bisa dipakai tanpa Surpac berjalan.

### Membuat pit konseptual

Contoh: *"Buat pit di `C:/data/pit.str` dari poligon dasar `C:/data/base.str`, 5 bench setinggi 10 m, batter 70 derajat, berm 5 m, densitas 2.5"*.

Hasilnya string crest (nomor 1) dan toe (nomor 2), volume per bench, dan sudut lereng overall.

Untuk menambah ramp, sebutkan lebar, gradien, titik awal di dasar pit, dan arahnya: *"...tambahkan ramp lebar 25 m, gradien 10%, mulai dari X=1000 Y=5000, naik searah jarum jam"*. Tepi dalam ramp menjadi string 3 dan tepi luar string 4. Ada landing datar di setiap bench (default otomatis, minimal selebar ramp). Ramp hanya didukung untuk dasar pit **cembung (convex)**. Gradien diukur di garis tengah, jadi sisi dalam tikungan lebih curam. Radius putar truk, tanggul pengaman, dan drainase tidak diperiksa.

Untuk memakai topografi, sebutkan file `.str` berisi kontur atau titik elevasi: *"...pakai topografi `C:/data/topo.str`"*. Volume, string, dan ramp lalu berhenti di permukaan tanah, dan garis daylight menjadi string 5. Jumlah bench harus cukup untuk melewati tanah tertinggi, dan survei harus mencakup seluruh pit. Permukaan dibuat dengan triangulasi biasa **tanpa breakline**, jadi hasilnya bisa berbeda dari DTM Surpac. File `.dtm` belum bisa dibaca.

Tool ini **belum mencakup** pemisahan ore/waste, dan analisis kestabilan lereng. Tanpa topografi, volume dihitung dengan asumsi permukaan datar di elevasi crest teratas. Parameter lereng harus berasal dari kajian geoteknik dan desain perlu diperiksa mine engineer.

### Membuat waste dump konseptual

Contoh: *"Buat dump di `C:/data/dump.str` dari platform atas `C:/data/top.str`, 4 lift setinggi 10 m, sudut lereng 37 derajat, berm 8 m, swell 30%, topografi `C:/data/topo.str`. Apakah muat 2 juta bcm waste?"*.

Dump dibentuk dari **platform atas ke bawah** sampai bertemu permukaan tanah. Lift dihitung dari atas. Hasilnya crest (string 1), toe (string 2), batas dump di tanah (string 5), volume per lift, dan kapasitas dalam bcm. Swell adalah nilai bersih setelah pemadatan. Ramp opsional: sebutkan lebar, gradien, dan titik di tepi platform tempat ramp tiba (string 3 dan 4, platform harus cembung). Tanpa topografi, tanah dianggap datar di toe lift terbawah. Kestabilan, pondasi, drainase, dan reklamasi **tidak diperiksa**.

### Validasi database bor dan komposit

Contoh: *"Validasi data bor `C:/data/collar.csv`, `C:/data/survey.csv`, `C:/data/assay.csv`"*, lalu *"Buat komposit 2 m ke `C:/data/komposit.csv`"*.

- **Kolom:** nama umum dikenali otomatis (misalnya `HoleID`, `Easting`, `Northing`, `RL`, `EOH`, `Depth`, `Azimuth`, `Dip`, `From`, `To`). Nama lain bisa disebutkan ke Claude. Periksa `columns_used` di hasil validasi.
- **Dip:** default `-90` berarti lurus ke bawah. Sebutkan jika data Anda memakai `90`.
- **Di bawah batas deteksi:** `<0.01` dan `-0.01` dihitung setengahnya secara default; bisa diganti nol atau kosong. `-99`, `-999`, dan sejenisnya dianggap kosong.
- **Komposit:** panjang tetap dihitung dari collar, dibobot panjang, dengan koordinat minimum curvature. Bagian yang tersampel kurang dari 50% dibuang (bisa diubah).
- **Data bermasalah:** komposit ditolak sampai kesalahan diperbaiki, atau lubang yang salah dilewati atas persetujuan Anda.
- **Output `.str`:** string 1, D1 lubang, D2 from, D3 to, lalu domain (jika dipakai) dan kadar.

**Domain geologi (disarankan):** sebutkan file geologi berisi lubang, from, to, dan domain (*"...pakai geologi `C:/data/geology.csv`"*), atau kolom domain di file assay. Komposit lalu dimulai ulang di setiap kontak dan tidak pernah mencampur domain. Zona yang lebih tipis dari setengah panjang komposit ikut terbuang; periksa `sampled_length_kept_pct` per domain di laporan. Tanpa domain, komposit bisa mencampur ore dan waste.

Tidak ada top-cut maupun pembobotan densitas. Azimuth dianggap terhadap utara grid.

### Statistik, top-cut, dan variogram

Contoh: *"Tampilkan statistik Au per domain dari `C:/data/komposit.csv`"*, lalu *"Buat variogram Au untuk domain ORE, arah azimuth 90 dan 0, simpan grafiknya di `C:/data/vario.svg`"*.

1. Tanpa menyebut domain, hasilnya statistik dan kandidat top-cut per domain.
2. Dengan satu domain, hasilnya variogram downhole, omnidirectional, dan per arah, plus **usulan** model spherical (nugget, sill, range per arah).
3. Mulai dengan arah default, lalu ulangi dengan arah yang mengikuti geologi (strike, dip, tegak lurus).
4. Jika range antar arah jauh berbeda, ulangi dengan toleransi sudut 5 sampai 10 derajat. Toleransi default 22,5 derajat cenderung membuat range terpanjang terbaca terlalu pendek (sekitar 25% di uji simulasi).
5. Buka file `.svg` di browser untuk memeriksa kecocokan model. Titik kosong berarti pasangan datanya kurang dari 30.

Model ini hasil fitting otomatis dan **harus disetujui geologis atau ahli geostatistik** sebelum dipakai untuk estimasi. Hanya satu struktur spherical, dengan nugget dan sill yang sama di semua arah. Statistik tidak di-decluster.

### Estimasi kadar blok

Contoh: *"Estimasi Au domain ORE dari `C:/data/komposit.csv` ke `C:/data/blok.csv`, blok 12,5 x 12,5 x 4 m, nugget 0,25, partial sill 0,75, range 100/60/20 m, arah major azimuth 90 dip 0, semi azimuth 0 dip 0, batas `C:/data/batas.str`, simpan swath plot di `C:/data/swath.svg`"*.

- **Metode:** Ordinary Kriging blok. IDW dan nearest neighbour dihitung dari sampel yang sama sebagai pembanding.
- **Model variogram** harus sudah Anda setujui. Arah major dan semi harus tegak lurus.
- **Validasi di laporan:** selisih rata-rata terhadap nearest neighbour, slope of regression, cross-validation (tiap komposit diestimasi tanpa lubangnya sendiri), dan swath plot.
- **Batas:** string tertutup di denah (`.str`) serta elevasi minimum dan maksimum. Solid 3D belum didukung.
- **Output:** satu baris per titik tengah blok, dengan kadar, varians kriging, slope, jumlah sampel dan lubang, serta pass pencarian.

Blok tidak dirotasi dan tidak ada sub-block. Hasilnya **bukan resource yang terklasifikasi**, dan tonase tidak dihitung. Klasifikasi dan pelaporan (KCMI, JORC) memerlukan Competent Person.

### Menjalankan fungsi menu lewat macro

Jika Claude belum tahu parameter sebuah fungsi menu:

1. Di Surpac, mulai perekaman: **MACRO RECORD START**, beri nama file, misalnya `C:/data/rekam.tcl`.
2. Lakukan operasinya seperti biasa dan isi form.
3. Hentikan: **MACRO RECORD END**.
4. Tulis ke Claude: *"Baca `C:/data/rekam.tcl`, lalu ulangi operasi itu untuk `C:/data/pit2.str`"*.

### Hal yang perlu diperhatikan

- **Cadangkan data** sebelum meminta Claude mengubahnya.
- Tool penulisan `.str` menolak menimpa file yang sudah ada sampai Claude memanggilnya lagi dengan tanda `!`. Pastikan Claude bertanya dulu kepada Anda.
- Python di dalam Surpac tidak bisa memanggil SCL secara langsung; pertukaran data dilakukan lewat file.
- Di path Tcl gunakan `/`, misalnya `C:/data/pit1.str`.

## Pemecahan masalah

| Gejala | Solusi |
|---|---|
| Tool Surpac tidak muncul di Claude | Quit Claude sepenuhnya lalu buka lagi; jalankan installer ulang |
| "Python 3.10+ not found" | Pasang Python dari python.org dan centang *Add python.exe to PATH* |
| `running scripts is disabled` | Jalankan installer dengan `-ExecutionPolicy Bypass` seperti di Langkah 3 |
| "self-test failed" | Jalankan `python tests\test_offline.py` untuk melihat error lengkap |
| Surpac tidak ditemukan | Pastikan proses `surpac2.exe` berjalan di komputer dan akun Windows yang sama |
| Surpac ditemukan tapi tidak merespons | Tutup dialog atau form yang terbuka di Surpac; bila masih gagal, set `SURPAC_PORT` |
| Manual tidak ditemukan | Set `SURPAC_HOME` ke folder versi Surpac |
| `UnicodeEncodeError` saat menulis `.str` | Set `SURPAC_STR_ENCODING` sesuai codepage Windows, misalnya `cp1252` |

Variabel lingkungan (lihat [Konfigurasi](#konfigurasi)) ditambahkan di blok `"env"` pada konfigurasi Claude Desktop, atau dengan `-e NAMA=nilai` pada `claude mcp add`. Menjalankan installer ulang akan menimpa blok `"env"` tersebut.

## Update dan uninstall

**Update** (instalasi via git):

```powershell
cd C:\geovia-surpac-mcp
git pull
powershell -ExecutionPolicy Bypass -File install.ps1
```

**Uninstall:**

1. Claude Code: `claude mcp remove geovia-surpac -s user`
2. Claude Desktop: hapus bagian `geovia-surpac` dari file konfigurasi, lalu restart.
3. Hapus folder `C:\geovia-surpac-mcp`.

## Tools

| Tool | Fungsi |
|---|---|
| `surpac_status` | mencari Surpac yang berjalan dan mengecek koneksi |
| `surpac_select` | memilih instance Surpac |
| `surpac_run_tcl` | menjalankan script SCL/Tcl |
| `surpac_run_function` | menjalankan fungsi menu (`SclFunction`) |
| `surpac_run_python` | menjalankan Python di dalam Surpac |
| `surpac_docs_search` / `surpac_docs_read` | mencari dan membaca manual Surpac |
| `surpac_design_pit` | membuat string pit konseptual dan laporan volume, tanpa Surpac |
| `surpac_design_dump` | membuat string waste dump konseptual, volume, dan kapasitas, tanpa Surpac |
| `surpac_validate_drillholes` | memeriksa CSV collar, survey, dan assay, tanpa Surpac |
| `surpac_composite_drillholes` | membuat komposit dengan koordinat XYZ ke `.csv` atau `.str`, tanpa Surpac |
| `surpac_variogram` | statistik, kandidat top-cut, variogram, dan usulan model dari CSV komposit, tanpa Surpac |
| `surpac_estimate_blocks` | estimasi kadar blok (kriging, IDW, nearest neighbour) dan validasinya, tanpa Surpac |
| `surpac_read_string_file` / `surpac_write_string_file` | membaca dan menulis `.str` tanpa Surpac |

**Tips:** untuk fungsi menu yang parameternya belum diketahui, rekam sekali dengan `MACRO RECORD START` ... `END`, lalu berikan file `.tcl`-nya ke Claude.

## Konfigurasi

| Variable | Kegunaan |
|---|---|
| `SURPAC_PORT` | port Remote Control manual |
| `SURPAC_PID` | hubungkan ke proses Surpac tertentu |
| `SURPAC_HOME` | folder versi Surpac untuk manual, mis. `C:\Program Files\GEOVIA\Surpac\80_x64` |
| `SURPAC_ROOT` | root instalasi Surpac jika bukan lokasi default |
| `SURPAC_STR_ENCODING` | encoding file `.str`; default `cp1251` (Sirilik). Untuk Windows berbahasa Latin gunakan `cp1252` |

Koma dan baris baru tidak diizinkan di field `.str` (deskripsi, nama, purpose) karena format ini tidak mengenal tanda kutip.

## Keamanan

Server terhubung ke Surpac hanya lewat `127.0.0.1`. Namun Claude dapat menjalankan script apa pun di Surpac, termasuk yang menghapus file. Instruksi untuk bertanya sebelum tindakan destruktif bukan pengaman teknis, jadi atur izin di aplikasi Claude dan baca sebelum menyetujui.

## Tes

```powershell
python tests\test_offline.py
```

Tidak memerlukan Surpac: protokol diuji dengan emulator berbasis Tcl asli. Tes pencarian manual dilewati jika manual Surpac tidak ada.

## Lisensi dan kredit

[MIT](LICENSE). Dikembangkan dari [surpac-mcp](https://github.com/Nurmuhammad0808/surpac-mcp) karya Nurmuhammad Ermatov.

<sub>Proyek ini tidak berafiliasi dengan Dassault Systèmes. GEOVIA dan Surpac adalah merek dagang Dassault Systèmes.</sub>
