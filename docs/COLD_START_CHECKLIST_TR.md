# Cold Start Checklist (RunPod)

RunPod veya sunucu yeniden başlatıldığında bu sırayı izleyin.

## 1. Ollama

```bash
systemctl start ollama
curl -sf http://127.0.0.1:11434/api/tags >/dev/null && echo "Ollama OK"
```

## 2. Docker stack

```bash
cd /opt/hackathon-factory
docker compose up -d
sleep 120
docker compose ps
```

## 3. Smoke test

```bash
chmod +x scripts/smoke_test.sh scripts/backup_factory.sh
FACTORY_UI_PASSWORD=your_password ./scripts/smoke_test.sh
```

## 4. Dry-run (LLM olmadan)

```bash
./scripts/smoke_test.sh --skip-llm
```

## Stale job davranışı

`factory_ui` yeniden başladığında `running` durumundaki görevler otomatik **`interrupted`** olarak işaretlenir. Panelden logları kontrol edin; gerekirse görevi yeniden başlatın.

## Hızlı sorun giderme

| Belirti | Komut / çözüm |
|---------|----------------|
| Panel açılmıyor | `docker compose logs factory_ui --tail 50` |
| Ollama kapalı | `systemctl restart ollama` |
| GPU OOM | `ollama ps` — yalnızca 1 model olmalı |
| RAG boş | `ls data/knowledge data/uploads` |
| Job yarım kaldı | Geçmiş görevler → durum `Kesildi` |

## Yedekleme

```bash
./scripts/backup_factory.sh
```

Detaylı kullanım: [DEPLOY_GUIDE_TR.md](../DEPLOY_GUIDE_TR.md)
