<div align="center">

<img src="assets/chronocut_logo.png" alt="ChronoCut" width="140">

# ChronoCut

**CS2 600–900 FPS Clip Studio**

Turn CS2 match demos into smooth, motion-blurred highlight clips.<br>
CS2 maç demolarını akıcı, motion blur'lu kliplere dönüştürür.

[**Download / İndir (ZIP)**](https://github.com/cmthermis/ChronoCut/releases/latest/download/ChronoCut.zip)

[English](#english) · [Türkçe](#türkçe)

</div>

---

## English

ChronoCut is a Windows desktop app that reads your CS2 `.dem` files, finds the kills worth keeping, records them from the player's view at 600–900 FPS and blends them down to a 60 or 120 FPS video with natural motion blur.

### Features

- **Demo reader:** finds your Steam CS2 replay folder. You can also add FACEIT, Premier or downloaded demos by drag and drop.
- **Highlight finder:** pick a player and filter by multi-kill, ACE, headshot, AWP, pistol, wallbang, noscope or through smoke. One button selects the best 5 moments.
- **Automatic recording:** opens CS2 through HLAE, captures the selected kills with game sound, then closes the game. Each finished take is encoded and its raw frames are deleted right away to save disk space.
- **Works on normal videos too:** adds motion blur to an existing OBS or ShadowPlay recording without opening CS2. The in-between frames are calculated, not recorded, so fast motion can leave ghost trails. Recording from a demo looks cleaner.
- **Motion blur control:** 300–900 virtual FPS, shutter angle from 90° to 720° and a choice of blur curve. The app shows the blur length in milliseconds. Optional optical flow for normal videos: motion is calculated at 240 FPS, then blended up to the chosen FPS. It is very slow, about 1.5 minutes per second of 1080p video on a 16-thread CPU.
- **Music sync:** import your own MP3 or WAV. BPM and the drop are detected, and the drop can be lined up with the first kill of the best clip.
- **Looks and effects:** color presets, transitions, punch-zoom, camera shake, bloom, RGB split, vignette and a clean killfeed-only HUD.
- **Formats:** 16:9, 4:3, 9:16 (TikTok, Reels, Shorts) and 21:9.
- **Film look:** a fast FFmpeg version that does not need Blender, or real AgX and Fog Glow through the Blender compositor (slower).
- **Fast export:** NVIDIA NVENC, AMD AMF, Intel QuickSync or CPU x264. Only encoders that pass a real test on your PC are offered.
- **3D tools:** exports a kill to a Blender scene with a clay version of the CS2 map and simple moving figures for the players (not the real CS2 character models), and writes a shot sheet for Source 2 Filmmaker.

### Install

1. [Download the ZIP](https://github.com/cmthermis/ChronoCut/releases/latest/download/ChronoCut.zip) and **extract it** to a folder, for example `C:\ChronoCut`.
2. Double-click `KURULUM.bat` (setup). It installs Python and FFmpeg if they are missing, downloads the libraries and adds a desktop shortcut.
   If Python was just installed, close the window and run `KURULUM.bat` once more.
3. In the app, open tab **6. Araçlar & Kurulum** (Tools & Setup) and click **Eksik Tüm Araçları Otomatik Kur** (install all missing tools).

### Make a clip

1. **Demolar** (Demos): open a match demo.
2. **Oyuncular & Anlar** (Players & Moments): choose a player and select the kills.
3. **Müzik Stüdyosu** (Music Studio): add a song if you want one.
4. **FX & 600–900 FPS**: choose blur, look and format, then start the render.
5. **Kuyruk & Çıktı** (Queue & Output): watch or save the finished video.

### Requirements

- Windows 10 or 11, with `winget` for the automatic setup
- Counter-Strike 2, needed for recording from demos and for the map in 3D scenes
- Blender, only for the 3D scene and the real AgX look
- Free disk space for recording: raw frames can take tens of GB for a moment. You can choose the output folder in **Ayarlar** (Settings).
- A dedicated graphics card is recommended

### Good to know

- The interface is in Turkish.
- Close CS2 before you start a recording. ChronoCut only closes the game it opened itself.
- A CS2 update can break HLAE until HLAE is updated too. If recording stops working, update HLAE first.
- HLAE hooks into CS2 to record. ChronoCut starts the game with `-insecure`, so that session cannot join VAC-secured servers. Do not remove that option, and restart CS2 normally before you play online.
- Your demos are analyzed on your own computer.
- No music is included. Use tracks you have the right to publish.

---

## Türkçe

ChronoCut, CS2 `.dem` dosyalarını okuyan bir Windows uygulamasıdır. Klip olmaya değer killeri bulur, oyuncunun gözünden 600–900 FPS ile kaydeder ve doğal motion blur'lu 60 ya da 120 FPS videoya çevirir.

### Özellikler

- **Demo okuyucu:** Steam'deki CS2 tekrar klasörünü kendisi bulur. FACEIT, Premier ya da indirdiğin demoları sürükleyip bırakabilirsin.
- **An bulucu:** oyuncuyu seç; multi-kill, ACE, headshot, AWP, pistol, wallbang, noscope ya da smoke arkası killere göre süz. Tek düğmeyle en iyi 5 anı seçer.
- **Otomatik kayıt:** CS2'yi HLAE ile açar, seçtiğin killeri oyun sesiyle kaydeder, bitince oyunu kapatır. Biten her kayıt hemen videoya çevrilir ve ham kareleri silinir, diskte daha az yer tutar.
- **Normal videolarla da çalışır:** elindeki OBS ya da ShadowPlay kaydına CS2'yi hiç açmadan motion blur ekler. Ara kareler kaydedilmez, hesaplanır; hızlı harekette hayalet iz kalabilir. Demodan kayıt daha temiz görünür.
- **Motion blur ayarı:** 300–900 sanal FPS, 90°–720° shutter açısı ve blur eğrisi. Program blur süresini milisaniye olarak gösterir. Normal videolar için isteğe bağlı optical flow: hareket 240 FPS'te hesaplanır, sonra seçilen FPS'e karıştırılır. Çok yavaştır, 16 iş parçacıklı işlemcide 1080p videonun 1 saniyesi yaklaşık 1,5 dakika sürer.
- **Müzik uyumu:** kendi MP3 ya da WAV dosyanı ekle. BPM ve drop noktası bulunur, istersen drop en iyi klibin ilk kill anına hizalanır.
- **Görünüm ve efektler:** renk stilleri, geçişler, punch-zoom, kamera sarsıntısı, bloom, RGB split, vignette ve yalnız killfeed gösteren temiz HUD.
- **Biçimler:** 16:9, 4:3, 9:16 (TikTok, Reels, Shorts) ve 21:9.
- **Film görünümü:** Blender gerektirmeyen hızlı FFmpeg sürümü ya da Blender compositor ile gerçek AgX ve Fog Glow (daha yavaş).
- **Hızlı çıktı:** NVIDIA NVENC, AMD AMF, Intel QuickSync ya da CPU x264. Yalnız bilgisayarında gerçekten çalışan kodlayıcılar sunulur.
- **3D araçlar:** bir killi, CS2 haritasının kil modeli ve oyuncuların basit hareketli figürleriyle (gerçek CS2 karakter modelleri değil) Blender sahnesine aktarır, Source 2 Filmmaker için sahne rehberi yazar.

### Kurulum

1. [ZIP'i indir](https://github.com/cmthermis/ChronoCut/releases/latest/download/ChronoCut.zip) ve bir klasöre **çıkart**, örneğin `C:\ChronoCut`.
2. `KURULUM.bat` dosyasına çift tıkla. Eksikse Python ve FFmpeg'i kurar, kütüphaneleri indirir, masaüstüne kısayol ekler.
   Python yeni kurulduysa pencereyi kapatıp `KURULUM.bat` dosyasını bir kez daha çalıştır.
3. Programda **6. Araçlar & Kurulum** sekmesini aç ve **Eksik Tüm Araçları Otomatik Kur** düğmesine bas.

### Klip çıkarma

1. **Demolar:** bir maç demosu aç.
2. **Oyuncular & Anlar:** oyuncuyu ve killeri seç.
3. **Müzik Stüdyosu:** istersen müzik ekle.
4. **FX & 600–900 FPS:** blur, görünüm ve biçimi seç, render'ı başlat.
5. **Kuyruk & Çıktı:** biten videoyu izle ya da kaydet.

### Gereksinimler

- Windows 10 ya da 11, otomatik kurulum için `winget`
- Counter-Strike 2, demodan kayıt ve 3D sahnedeki harita için gerekli
- Blender, yalnız 3D sahne ve gerçek AgX görünümü için
- Kayıt için boş disk alanı: ham kareler geçici olarak onlarca GB tutabilir. Çıktı klasörünü **Ayarlar**'dan seçebilirsin.
- Harici ekran kartı önerilir

### Bilmen gerekenler

- Kayda başlamadan önce CS2'yi kapat. ChronoCut yalnız kendi açtığı oyunu kapatır.
- Bir CS2 güncellemesi, HLAE de güncellenene kadar kaydı bozabilir. Kayıt çalışmazsa önce HLAE'yi güncelle.
- HLAE, kayıt için CS2'ye bağlanır. ChronoCut oyunu `-insecure` ile açar, bu oturum VAC korumalı sunuculara giremez. Bu seçeneği kaldırma, çevrimiçi oynamadan önce CS2'yi normal şekilde yeniden başlat.
- Demoların kendi bilgisayarında analiz edilir.
- Programla birlikte müzik gelmez. Yayınlama hakkın olan parçaları kullan.

---

## Credits / Teşekkürler

**Contributors / Katkıda bulunanlar:** [cmthermis](https://github.com/cmthermis) · [ugurhn](https://github.com/ugurhn)

[HLAE (advancedfx)](https://github.com/advancedfx/advancedfx) · [demoparser2](https://github.com/LaihoE/demoparser) · [FFmpeg](https://ffmpeg.org) · [Blender](https://www.blender.org) · [Source 2 Viewer](https://github.com/ValveResourceFormat/ValveResourceFormat) · [SourceIO](https://github.com/REDxEYE/SourceIO)

ChronoCut is a fan project and is not affiliated with Valve. / ChronoCut bir hayran projesidir, Valve ile bağlantısı yoktur.
