# Hackathon Factory — Türkçe Deploy Rehberi

Bu rehber, sistemi RunPod üzerinde sıfırdan kurup **Web Panel** üzerinden kullanmanız için hazırlanmıştır.

---

## 1. Gereksinimler

| Bileşen | Minimum |
|---------|---------|
| GPU | NVIDIA RTX 4090 24GB (veya A100 80GB) |
| Disk | 200 GB kalıcı volume |
| OS | Ubuntu 22.04 + CUDA 12.x |
| Ağ | Aşağıdaki portların dışarı açılması |

**RunPod'da açılacak portlar:**

| Port | Servis | Kullanım |
|------|--------|----------|
| **8888** | **Web Panel** | **Ana kullanım arayüzü — buradan yönetin** |
| 80 | Dify | Gelişmiş workflow düzenleme (opsiyonel) |
| 3000 | Langfuse | Agent izleme & trace |
| 22 | SSH | Kurulum / bakım |

---

## 2. Tek Komutla Kurulum

RunPod terminalinde:

```bash
# Projeyi kopyalayın
git clone <repo-url> /opt/hackathon-factory
cd /opt/hackathon-factory

# Bootstrap (30–90 dk — model indirmeleri dahil)
chmod +x setup_hackathon_factory_v3.sh
sudo FACTORY_ROOT=/opt/hackathon-factory bash setup_hackathon_factory_v3.sh 2>&1 | tee logs/bootstrap.log
```

Kurulum bitince terminalde şunu göreceksiniz:

```
Web Panel : http://<IP>:8888  ← ANA KULLANIM ARAYÜZÜ
```

---

## 3. RunPod Public URL Ayarı

RunPod panelinde **TCP Port Mapping** bölümünden `8888` portunu public URL'e bağlayın.

Örnek: `https://xxxxx-8888.proxy.runpod.net`

`.env` dosyasını güncelleyin (RunPod public IP/URL ile):

```bash
nano /opt/hackathon-factory/.env
```

```env
PUBLIC_LANGFUSE_URL=https://xxxxx-3000.proxy.runpod.net
PUBLIC_DIFY_URL=https://xxxxx-80.proxy.runpod.net
FACTORY_UI_PASSWORD=GucluParola123!
```

Değişiklikten sonra stack'i yeniden başlatın:

```bash
cd /opt/hackathon-factory
docker compose up -d
```

---

## 4. Web Panel Kullanımı

Tarayıcıda **http://\<RunPod-IP\>:8888** adresini açın.

### 4.1 Sistem Durumu

Üst kartta 5 servisin durumu görünür:
- **Ollama** — AI modelleri
- **Dify** — Workflow platformu
- **MCP Gateway** — Dosya/GitHub erişimi
- **Langfuse** — İzleme
- **Qdrant** — RAG bellek

Hepsi **Çevrimiçi** olmalı. Biri kapalıysa:

```bash
docker compose ps
docker compose logs factory_ui --tail 50
systemctl status ollama
```

### 4.2 Yeni Görev Başlatma

1. **Görev Başlığı** — örn. "Q1 Bankacılık Vaka Yarışması"
2. **Görev Tipi**
   - *Hackathon / Vaka Yarışması* — tam 6-agent pipeline (Strateji → Persona → Kod → Vision → Rapor → Jüri)
   - *Kurumsal İş Akışı* — Persona ve Jüri atlanır (~%30 daha hızlı): Strateji → Kod → Vision → Rapor
3. **Şablonlar** — "Hackathon şablonu" / "Kurumsal şablon" butonları brief alanını doldurur
4. **Görev Açıklaması (Brief)** — yarışma metni, değerlendirme kriterleri, teslim formatları
5. **Dosya Yükle** — PDF, CSV, XLSX, TXT, MD (max 50 MB/dosya; RAG'e otomatik eklenir)
6. **Panel Parolası** — `.env` içindeki `FACTORY_UI_PASSWORD`
7. **Görevi Başlat** butonuna tıklayın

> Aynı anda yalnızca **1 görev** GPU'da çalışır. Ek görevler **Kuyrukta** bekler (FIFO).

### 4.3 İlerleme Takibi

Sağ panelde:
- SSE ile anlık ilerleme (`GET /api/jobs/{id}/stream`)
- İlerleme çubuğu (%0 → %100)
- Aşama listesi (moda göre 4 veya 7 aşama)
- Canlı log akışı
- **İptal Et** — çalışan görevi durdurur (`POST /api/jobs/{id}/cancel`)

Tipik süre: **45–120 dakika** (4090, hackathon modu, ilk çalıştırma).

### 4.4 Çıktıları İndirme ve Önizleme

Görev **Tamamlandı** olunca:
- **Kalite Özeti** — vision, critic, arama modu durumu
- **Önizleme** — Markdown render + PNG galeri + **PPTX İndir** linki
- **ZIP İndir** — tüm çıktılar (rapor, sunum, JSON, PNG)
- **Langfuse Trace** — agent performans detayı

ZIP içeriği:
```
01_strategy.json
02_persona_matrix.json
05_proje_teslim_raporu.md      ← Türkçe akademik rapor
06_juri_savunma.md              ← 10 jüri sorusu + savunma
slides/hackathon_presentation.pptx
png/slide_*.png
python/*.py
pipeline_manifest.json
```

---

## 5. API Güvenliği ve Uç Noktalar

Tüm `/api/*` uç noktaları `FACTORY_UI_PASSWORD` ile korunur:

| Yöntem | Header / parametre |
|--------|-------------------|
| REST | `X-Factory-Password: <parola>` |
| SSE stream | `?password=<parola>` query veya header |
| Form POST (görev oluştur) | `password` form alanı |

Önemli uç noktalar:

| Uç nokta | Açıklama |
|----------|----------|
| `POST /api/jobs` | Yeni görev (kuyruğa alınır) |
| `POST /api/jobs/{id}/cancel` | Çalışan görevi iptal |
| `GET /api/jobs/{id}/stream` | SSE ilerleme |
| `GET /api/jobs/{id}/preview` | MD render + PNG + PPTX önizleme |
| `GET /api/jobs/{id}/download` | ZIP indirme |
| `GET /api/rag/status` | RAG indeks istatistikleri |

---

## 6. İlk Çalıştırma Sonrası (Opsiyonel Dify Ayarı)

Web Panel pipeline'ı doğrudan orchestrator üzerinden çalıştırır — **Dify zorunlu değildir**. Dify'yı ayrıca özelleştirmek isterseniz:

1. `http://<IP>:80` — Dify admin
2. **Settings → Model Provider → Ollama**
   - URL: `http://host.docker.internal:11434`
3. **Tools → Import OpenAPI**
   - `workflows/search_tool_openapi.json`
   - `workflows/mcp_gateway_openapi.json`

---

## 7. Langfuse İzleme

`http://<IP>:3000`

- Email: `admin@hackathon.local`
- Parola: `.env` → `LANGFUSE_INIT_USER_PASSWORD` (varsayılan: `LangfuseAdmin2026!`)

Her görevde token kullanımı, gecikme ve sandbox hatalarını buradan inceleyin.

---

## 8. Günlük Kurumsal Kullanım Örneği

Web Panel'de brief alanına:

```
GÖREV: Q3 2026 satış verilerini analiz et.
TESLİMAT:
- 1 sayfa executive summary (Türkçe)
- 12 slaytlık yönetim kurulu sunumu
- Veri temizleme + segment analizi Python kodu
MARKA: Lacivert #003366, Mavi #0066CC, Yeşil #00A651
```

CSV dosyanızı yükleyin → **Kurumsal İş Akışı** seçin → Başlat.

---

## 9. Sorun Giderme

### Web Panel açılmıyor

```bash
docker compose logs factory_ui --tail 100
curl http://127.0.0.1:8888/api/health
```

### Ollama kapalı görünüyor

```bash
systemctl restart ollama
curl http://127.0.0.1:11434/api/tags
```

### GPU Out of Memory

```bash
ollama ps                    # yalnızca 1 model olmalı
watch nvidia-smi             # VRAM izle
```

Pipeline otomatik olarak modeller arası VRAM temizliği yapar. Manuel temizlik:

```bash
curl http://127.0.0.1:11434/api/ps
# Her model için:
curl http://127.0.0.1:11434/api/generate -d '{"model":"MODEL_ADI","prompt":"","keep_alive":0}'
```

### Görev başarısız oldu

Kalite kapıları nedeniyle görev **failed** olabilir:
- **Vision gate** — slayt PNG yok veya vision denetimi geçemedi (rapor üretilmez)
- **JSON schema** — agent çıktısı şemaya uymadı (1 otomatik retry sonrası)
- **İptal** — kullanıcı "İptal Et" ile durdurdu

Container yeniden başlatıldığında yarım kalan görevler **Kesildi (interrupted)** olarak işaretlenir.

```bash
cat /opt/hackathon-factory/data/jobs/<JOB_ID>.log
docker compose logs sandbox --tail 50
```

Web Panel → Geçmiş Görevler → **İzle** → log kutusunu kontrol edin.

### RunPod yeniden başlatıldı

```bash
systemctl start ollama
cd /opt/hackathon-factory && docker compose up -d
# 2-3 dk bekleyin, sonra Web Panel'i açın
```

---

## 10. Yedekleme

```bash
chmod +x scripts/backup_factory.sh
./scripts/backup_factory.sh
# Geri yükleme (onay ister):
./scripts/backup_factory.sh --restore backups/factory_YYYYMMDD_HHMMSS.tar.gz
```

Manuel arşiv:

```bash
tar czf yedek_$(date +%Y%m%d).tar.gz \
  /opt/hackathon-factory/data/outputs/ \
  /opt/hackathon-factory/data/uploads/ \
  /opt/hackathon-factory/data/jobs/ \
  /opt/hackathon-factory/.env
```

---

## 11. Mimari Özet

```
┌─────────────────────────────────────────────┐
│  SİZ  →  Web Panel (:8888)                  │
│           ↓ görev başlat / dosya yükle       │
│  Pipeline Orchestrator (6 AI Agent)          │
│           ↓                                  │
│  Ollama (GPU) ←→ Sandbox ←→ MCP Gateway      │
│           ↓                                  │
│  Çıktılar: rapor + sunum + jüri savunması    │
└─────────────────────────────────────────────┘
```

**Ana kullanım adresi:** `http://<IP>:8888`

Teknik detaylar:
- `docs/SANDBOX_DEBUG_LOOP.md` — kod düzeltme döngüsü
- `docs/VRAM_ORCHESTRATION.md` — GPU yönetimi
- `DEPLOYMENT_CHECKLIST.md` — İngilizce teknik checklist

---

## 12. Hızlı Referans Komutları

Cold start: [docs/COLD_START_CHECKLIST_TR.md](docs/COLD_START_CHECKLIST_TR.md)

Model profili (`.env`):

```env
MODEL_PROFILE=4090-fast    # critic kapalı, hızlı
MODEL_PROFILE=4090-quality # varsayılan
MODEL_PROFILE=a100-full    # llama3.3:70b copywriter
```

```bash
# Durum kontrol
docker compose ps
curl -s http://127.0.0.1:8888/api/health | jq .

# Loglar
docker compose logs -f factory_ui

# Stack yeniden başlat
cd /opt/hackathon-factory && docker compose restart

# Tam yeniden kurulum (modeller korunur)
docker compose down && docker compose up -d

# Deploy sonrası smoke test
chmod +x scripts/smoke_test.sh
FACTORY_UI_PASSWORD=GucluParola123! ./scripts/smoke_test.sh
./scripts/smoke_test.sh --golden
./scripts/smoke_test.sh --skip-llm
```

---

**Kurulum tamamlandıktan sonra tek yapmanız gereken:** tarayıcıda `:8888` panelini açmak, brief yazmak, dosya yüklemek ve **Görevi Başlat**'a tıklamak.
